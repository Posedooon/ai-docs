"""地方の当日の内外の偏りを参考表示する(reports/phase52_nar_bias_design.md v2、6章を優先)。**表示だけ・未検証**。

使い方: python scripts/nar_bias_live.py [--date 今日] [--tracks 44,45]
- その日の地方の予想(nar_predictions)があるレースだけを対象にする。予想が無い日は実行しない。
- 各場で、発走時刻を過ぎたレースの結果のページを R の順に確かめ(各場 1 回 4 ページまで、1日 200 ページまで、3 秒間隔)、
  確定・中止なら nar_live_results に保存する(keiba_nar.db の races・entries には入れない。正式な取り込みは翌日の nar_predict)。
- 当日の偏り b_day を計算して nar_bias_live に追記する。表示の段階は nar_bias_check.display_stage(準確認の結果で事前に固定):
  summary = 「3着内の馬は内寄り/外寄り」の要約だけ / full = 馬ごとの側と Δ / hidden = 計算しない。
- 確率・本命・保存済みの予想は変えない。
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import time
import zlib
from collections import defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import corner_gaps as cg  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import nar_predict as npd  # noqa: E402
import track_bias_check as tb  # noqa: E402
import track_bias_live as tbl  # noqa: E402
from keiba_ai import nar  # noqa: E402
from keiba_ai.payouts import parse_payouts  # noqa: E402

JST = npd.JST
LOCK = ROOT / "logs" / "nar_bias_live.lock"
LOCK_STALE_SEC = 2 * 3600
CACHE_DIR = ROOT / "logs" / "nar_bias_live"
PER_TRACK_PAGES = 4
DAILY_PAGES = 200
DEF_VERSION = "phase52-v2"
BASE_PERIODS = (("2023-10-01", "2026-06-30"), ("2026-10-01", None))  # 2026-07〜09 は外す(中3)

SCHEMA = """
CREATE TABLE IF NOT EXISTS nar_live_results (race_id TEXT PRIMARY KEY, date TEXT NOT NULL, fetched_at TEXT NOT NULL, status TEXT NOT NULL,
                                             sha256 TEXT NOT NULL, html_zlib BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS nar_bias_live (race_id TEXT NOT NULL, computed_at TEXT NOT NULL, date TEXT NOT NULL, track TEXT, surface TEXT,
  post_time TEXT, stage TEXT NOT NULL, b_day REAL, n_prior INTEGER, prior_race_ids TEXT, lean TEXT, strong INTEGER, excluded TEXT,
  gamma REAL, horses_json TEXT, def_version TEXT, code_commit TEXT, PRIMARY KEY (race_id, computed_at));
"""


class Budget:
    def __init__(self, day: str, limit: int = DAILY_PAGES, cache_dir: Path = CACHE_DIR):
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.path = cache_dir / f"budget_{day}.json"
        self.limit = limit
        self.used = json.loads(self.path.read_text(encoding="utf-8")).get("pages", 0) if self.path.exists() else 0

    def take(self) -> None:
        if self.used >= self.limit:
            raise RuntimeError(f"1日の取得の上限({self.limit} ページ)に達しました")
        self.used += 1
        self.path.write_text(json.dumps({"pages": self.used}), encoding="utf-8")


def acquire_lock(path: Path = LOCK, now: float | None = None) -> bool:
    """PID と時刻を書く。PID が無く 2 時間より古い lock は取り直す(6章 中5)。"""
    now = now or time.time()
    path.parent.mkdir(exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "at": now}))
        return True
    except FileExistsError:
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        alive = _pid_alive(info.get("pid"))
        if not alive and now - float(info.get("at", 0)) > LOCK_STALE_SEC:
            print(f"古い lock を取り直します({path}、{info})")
            path.unlink(missing_ok=True)
            return acquire_lock(path, now)
        return False


def _pid_alive(pid) -> bool:
    if not pid:
        return False
    try:
        import subprocess
        out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"], capture_output=True, text=True, timeout=30).stdout
        return str(int(pid)) in out
    except Exception:  # noqa: BLE001 - 確かめられなければ生きているとみなす(取り直さない)
        return True


# ---- 結果のページの判定 ----------------------------------------------------------------------
PARTIAL_AFTER = timedelta(minutes=60)  # 発走からこれを過ぎても全頭が載らなければ partial で保存して先へ進む
_HEADS = re.compile(r"(\d+)頭")


def page_status(html: str, race_id: str) -> str:
    """confirmed(着順3頭以上・単勝と複勝の払戻・全頭の行)/ cancelled(中止)/ pending。

    発走直後の「速報」のページは上位3頭の行と払戻しか載らない(2026-10-11 に確認)。条件文の「N頭」より行が少なければ pending。
    過去の地方の結果ページ 3000 件では行数と「N頭」は全て一致した(取消・中止の行も entries に入る)。「N頭」が読めなければ pending。"""
    res = nar.parse_nar_race_result(html, race_id)
    ents = res["entries"]
    if ents and nar.is_cancelled_page(html, ents):
        return "cancelled"
    n_fin = sum(1 for e in ents if e.get("finish_position") is not None)
    kinds = {p["bet_type"] if isinstance(p, dict) else p[1] for p in parse_payouts(html, race_id)}
    m = _HEADS.search(res["race"].get("conditions") or "")
    full = m is not None and len(ents) >= int(m.group(1))
    return "confirmed" if n_fin >= 3 and {"単勝", "複勝"} <= kinds and full else "pending"


def targets(conn, day: str, tracks: set[str] | None) -> dict[str, list[dict]]:
    """その日の予想があるレース(場ごと、R の順)。"""
    out = defaultdict(list)
    for r in npd.latest_rows(conn, day):
        if r["status"] not in ("ok", "ok_stale") or (tracks and r["track_code"] not in tracks):
            continue
        out[r["track_code"]].append({"race_id": r["race_id"], "post_time": r["post_time"], "R": r["race_number"]})
    for v in out.values():
        v.sort(key=lambda x: x["R"])
    return out


def fetch_results(conn, day: str, tg: dict, runner, budget: Budget, now: datetime) -> dict:
    """各場で、発走時刻を過ぎた未確定のレースを R の順に確かめる。中止は飛ばして進む(中4)。確定していなければその場は終わり。
    発走から PARTIAL_AFTER を過ぎても確定しないページは status='partial' で保存して先へ進む(計算には使わない、取り直さない)。"""
    done = {r[0] for r in conn.execute("SELECT race_id FROM nar_live_results WHERE date=?", (day,))}
    log = {}
    for track, races in tg.items():
        used = 0
        for x in races:
            if x["race_id"] in done:
                continue
            if x["post_time"] and now.isoformat(timespec="seconds") < x["post_time"]:
                break  # 発走前は取りに行かない
            if used >= PER_TRACK_PAGES:
                break
            budget.take()
            used += 1
            html = runner.get(nar.NAR_RESULT_URL.format(race_id=x["race_id"]), cache=False)
            st = page_status(html, x["race_id"])
            if st == "pending":
                if not (x["post_time"] and now > datetime.fromisoformat(x["post_time"]) + PARTIAL_AFTER):
                    break
                st = "partial"
            conn.execute("INSERT INTO nar_live_results (race_id, date, fetched_at, status, sha256, html_zlib) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT DO NOTHING", (x["race_id"], day, npd.now_iso(), st, npd.sha256_bytes(html.encode("utf-8")),
                                                    zlib.compress(html.encode("utf-8"))))
            conn.commit()
        log[track] = used
    return log


# ---- 取り直し(phase262: 確定のページにコーナー通過順位の表がまだ無いレース) ------------------------------------
REFETCH_DIR = ROOT / "data" / "corner_live" / "refetch"  # 取り直したページの置き場(site_corner.live_memo が読む)
REFETCH_MARK = REFETCH_DIR / "latest.json"  # 置いた合図(live_launcher の SITE_INPUTS が見て、次の刻みでサイトを作り直す)
REFETCH_WAIT = timedelta(minutes=25)  # 前の取得からこれだけ空ける(発走から 45 分を過ぎたページは全部に表があった)
REFETCH_TRIES = 2  # 1 レースの取り直しの回数。それで無ければ翌日の正式な取り込みに任せる
REFETCH_PER_RUN = 4  # 1 回の実行の取り直しのページ数
REFETCH_DAILY = 40  # 1 日の取り直しのページ数(1 日 DAILY_PAGES の内枠。上限は上げない)
REFETCH_RESERVE = 20  # 1 日の上限の残りがこれを切ったら取り直さない(本処理の分を残す)


def has_corner4(html: str) -> bool:
    """4 コーナーの通過順位の行があるか。表示(site_corner._parse_live)と同じ読み方。"""
    return 4 in cg.corner_strings(cg.table_rows(html))


def _order_key(html: str, race_id: str) -> list:
    """馬番と着順の並び(頭数も入る)。取り直したページが元と同じ結果かを比べる。"""
    ents = nar.parse_nar_race_result(html, race_id)["entries"]
    return sorted((e.get("horse_number") or 0, e.get("finish_position") or 0) for e in ents)


def refetch_reject(html: str, race_id: str, orig: str) -> str | None:
    """取り直したページを使わない理由(使えるなら None)。確定のまま・4 コーナーの行あり・馬番と着順と頭数が元と同じ、のときだけ使う。"""
    try:
        if page_status(html, race_id) != "confirmed":
            return "確定でない"
        if not has_corner4(html):
            return "表がまだ無い"
        if _order_key(html, race_id) != _order_key(orig, race_id):
            return "馬番・着順が元と違う"
    except Exception as exc:  # noqa: BLE001 - 読めないページはそのレースだけ飛ばす(回数には数えてある)
        return f"読めない: {type(exc).__name__}"
    return None


def _write_atomic(path: Path, data: bytes) -> None:
    """一時ファイルに書いてから置き換える(途中で落ちても半端なファイルを残さない)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def refetch_targets(conn, day: str, races: dict, now: datetime) -> list[tuple[str, str]]:
    """取り直す (race_id, 元のページ)。確定・ばんえい以外・4 コーナーの行が無い・前の取得から REFETCH_WAIT 以上・REFETCH_TRIES 回まで。
    最初に取った時刻の古い順。"""
    out = []
    for rid, at, blob in conn.execute("SELECT race_id, fetched_at, html_zlib FROM nar_live_results WHERE date=? AND status='confirmed' "
                                      "ORDER BY fetched_at, race_id", (day,)).fetchall():
        s = races.get(rid) or {}
        if rid[4:6] == "65" or s.get("got") or s.get("tries", 0) >= REFETCH_TRIES:
            continue
        if now < datetime.fromisoformat(s.get("last") or at) + REFETCH_WAIT:
            continue
        html = zlib.decompress(blob).decode("utf-8")
        if not has_corner4(html):
            out.append((rid, html))
    return out


def refetch_corners(conn, day: str, runner, budget: Budget, now: datetime, cache_dir: Path = CACHE_DIR,
                    out_dir: Path = REFETCH_DIR) -> dict:
    """確定のページに 4 コーナーの通過順位がまだ無いレースを、後から取り直す(reports/phase262_corner_refetch_design.md)。

    nar_live_results と偏りの記録は変えない。使えるページだけ out_dir/<race_id>.html.gz に置き、合図 latest.json を書く。
    回数は取る前に cache_dir/refetch_<日>.json に書く(途中で落ちても同じページを何度も取らない)。この記録が読めない日は取り直さない。"""
    path = cache_dir / f"refetch_{day}.json"
    pages, races = 0, {}
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            pages, races = int(state["pages"]), dict(state["races"])
        except (OSError, ValueError, KeyError, TypeError):
            return {"skip": "回数の記録が読めない"}

    def save() -> None:
        _write_atomic(path, json.dumps({"pages": pages, "races": races}, ensure_ascii=False).encode("utf-8"))

    log = {"tried": 0, "got": 0}
    for rid, orig in refetch_targets(conn, day, races, now):
        if log["tried"] >= REFETCH_PER_RUN or pages >= REFETCH_DAILY or budget.used + REFETCH_RESERVE >= budget.limit:
            break
        s = races.setdefault(rid, {"tries": 0})
        s["tries"], s["last"] = s["tries"] + 1, now.isoformat(timespec="seconds")
        pages += 1
        save()  # 取る前に書く
        budget.take()
        log["tried"] += 1
        html = runner.get(nar.NAR_RESULT_URL.format(race_id=rid), cache=False)
        why = refetch_reject(html, rid, orig)
        if why is None:
            _write_atomic(out_dir / f"{rid}.html.gz", gzip.compress(html.encode("utf-8")))
            _write_atomic(out_dir / REFETCH_MARK.name, json.dumps({"at": npd.now_iso(), "race_id": rid}).encode("utf-8"))
            s["got"] = True
            log["got"] += 1
        else:
            s["why"] = why
        save()
    log["pages_day"] = pages
    return log


# ---- 計算 ----------------------------------------------------------------------------------
def race_rec_from_html(html: str, race_id: str, day: str):
    """結果のページ → horse_aptitude.RaceRec(load_races と同じ絞り込み: 芝・ダート、新馬を除く、オッズのある馬 5 頭以上)。"""
    res = nar.parse_nar_race_result(html, race_id)
    race = res["race"]
    if race.get("surface") not in ("芝", "ダート") or "新馬" in (race.get("conditions") or "") or "新馬" in (race.get("race_name") or ""):
        return None
    runners = [ha.Runner(e["horse_id"], int(e["horse_number"]), e.get("finish_position"), e.get("time"), e.get("final_3f"), None,
                         float(e["win_odds"])) for e in res["entries"]
               if e.get("win_odds") and e["win_odds"] > 0 and e.get("horse_id") and e.get("horse_number")]
    ids = [x.horse_id for x in runners]
    if len(runners) < 5 or len(set(ids)) != len(ids):
        return None
    return ha.RaceRec(race_id, day, race_id[4:6], race["surface"], race.get("distance_m"), race.get("track_condition"), runners)


def baseline(day: str, market: dict, db: Path = npd.NAR_DB, cache_dir: Path = CACHE_DIR) -> tbl.PastBaseline:
    """前日までの普段の差(2026-07〜09 を除く)。日ごとにキャッシュする。"""
    path = cache_dir / f"baseline_{day}.json"
    pb = tbl.PastBaseline()
    if path.exists():
        for k, (s, n) in json.loads(path.read_text(encoding="utf-8")).items():
            key = tuple(json.loads(k))
            pb.sum[key], pb.n[key] = s, n
        return pb
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    prev = (_date.fromisoformat(day) - timedelta(days=1)).isoformat()
    races = [r for r in ha.load_races(conn, end=prev) if r.surface == "ダート" and r.track != "65"
             and any(lo <= r.date <= (hi or prev) for lo, hi in BASE_PERIODS)]
    ha.market(races, fixed=market)
    for r in races:
        rr = tbl.race_r(r, False)
        if rr is not None:
            pb.add(tbl.course_key(r), rr)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({json.dumps(list(k)): [pb.sum[k], pb.n[k]] for k in pb.n}, ensure_ascii=False), encoding="utf-8")
    return pb


def compute(conn, day: str, tg: dict, stage: dict, pb: tbl.PastBaseline, now: datetime) -> list[dict]:
    today = []
    for rid, html_z in conn.execute("SELECT race_id, html_zlib FROM nar_live_results WHERE date=? AND status='confirmed'", (day,)):
        rec = race_rec_from_html(zlib.decompress(html_z).decode("utf-8"), rid, day)
        if rec is not None:
            today.append(rec)
    ha.market(today, fixed=stage["market"])
    groups = defaultdict(list)
    for r in today:
        rr = tbl.race_r(r, False)
        if rr is not None:
            groups[(r.track, r.surface)].append((tb.rnum(r.race_id), rr, pb.base(tbl.course_key(r)), r.race_id))
    out = []
    for track, races in tg.items():
        for x in races:
            if x["post_time"] and now.isoformat(timespec="seconds") >= x["post_time"]:
                continue  # 発走後のレースは計算しない
            sh = conn.execute("SELECT body FROM nar_shutuba WHERE race_id=? ORDER BY fetched_at DESC LIMIT 1", (x["race_id"],)).fetchone()
            if sh is None:
                continue
            p = nar.parse_nar_shutuba(zlib.decompress(sh[0]).decode("utf-8"), x["race_id"])
            nums = sorted(e["horse_number"] for e in p["entries"] if not e["scratched"] and e.get("horse_number"))
            surface = p["race"].get("surface")
            reason = tbl.eligible_target(p["race"].get("race_name"), p["race"].get("conditions"), len(nums), False, surface)
            if reason is None and surface != "ダート":
                reason = "芝(検定していない)"
            prior = sorted(g for g in groups.get((track, surface), []) if g[0] < x["R"])
            b = tbl.b_day([(g[1], g[2]) for g in prior])
            full = stage["stage"] == "full" and b is not None and not reason and stage.get("gamma") is not None
            out.append({"race_id": x["race_id"], "date": day, "track": track, "surface": surface, "post_time": x["post_time"],
                        "stage": stage["stage"], "b_day": b, "n_prior": len(prior), "prior_race_ids": [g[3] for g in prior],
                        "lean": None if b is None or b == 0 else ("内" if b < 0 else "外"),
                        "strong": (abs(b) >= stage["strong_abs_b"]) if (b is not None and stage.get("strong_abs_b")) else None,
                        "excluded": reason, "gamma": stage.get("gamma") if full else None,
                        "horses": tbl.sides(nums, b, stage["gamma"]) if full else None})
    return out


def record(conn, rows: list[dict], commit: str | None) -> int:
    now = npd.now_iso()
    for r in rows:
        conn.execute("INSERT INTO nar_bias_live VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                     (r["race_id"], now, r["date"], r["track"], r["surface"], r["post_time"], r["stage"], r["b_day"], r["n_prior"],
                      json.dumps(r["prior_race_ids"]), r["lean"], None if r["strong"] is None else int(r["strong"]), r["excluded"],
                      r["gamma"], json.dumps(r["horses"], ensure_ascii=False) if r["horses"] is not None else None, DEF_VERSION, commit))
    conn.commit()
    return len(rows)


def run(day: str, tracks: set[str] | None, db: Path = npd.NAR_DB, runner_factory=npd.LiveRunner, now: datetime | None = None,
        stage: dict | None = None, budget: Budget | None = None, refetch_dir: Path = REFETCH_DIR,
        banei: dict | None = None) -> tuple[int, dict]:
    """banei: 帯広の当日の結果(phase304、banei_result_live.fetch の置き場の差し替え)。None なら帯広を取らない(既定)。
    本物の設定・計画・停止ファイルで動かすのは main だけ({} = 差し替えなし)。"""
    now = now or datetime.now(JST)
    if day != now.date().isoformat():
        return 11, {"error": "当日だけ実行する(発走直前の参考表示のため)"}
    stage = stage or nbc.display_stage()
    if stage["stage"] == "hidden":
        return 0, {"note": "表示しない段階(準確認で再現しなかった)"}
    if not stage.get("market"):
        return 10, {"error": "地方の開発の結果(reports/phase52_logs/dev.json)が無いので市場の期待を固定できない"}
    conn = sqlite3.connect(db, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    npd.ensure_schema(conn)
    conn.executescript(SCHEMA)
    tg = targets(conn, day, tracks)
    if not tg:
        return 0, {"note": "その日の地方の予想が無い(nar_predict を先に実行する)"}
    budget = budget or Budget(day)
    try:
        runner = runner_factory(conn)
        runner.net_max_wait = npd.bf.LIVE_NET_MAX_WAIT  # 通信の不調は 5 分で諦め、次の刻みで取り直す(回数に数えない。phase225)
        fetched = fetch_results(conn, day, tg, runner, budget, now)
    except npd.bf.Stop as stop:
        return npd.EXIT_STOP_BASE + stop.code, {"error": f"取得の停止: {stop}"}
    pb = baseline(day, stage["market"], db)
    rows = compute(conn, day, tg, stage, pb, now)
    n = record(conn, rows, npd.git_state()[0])
    code, out = 0, {"stage": stage["stage"], "result_pages": fetched, "rows": n,
                    "with_b": sum(1 for r in rows if r["b_day"] is not None)}
    try:  # phase262: 偏りの記録が済んだ後に、コーナーの表が無いページを取り直す
        out["refetch"] = refetch_corners(conn, day, runner, budget, now, cache_dir=budget.path.parent, out_dir=refetch_dir)
    except npd.bf.Stop as stop:  # 記録は済んでいるが、常駐には本処理と同じコードで知らせる(待ちの共有・全体の停止を今と同じに)
        code, out["error"] = npd.EXIT_STOP_BASE + stop.code, f"取り直しの中の取得の停止: {stop}"
    except Exception as exc:  # noqa: BLE001 - 取り直しの失敗で偏りの記録の実行を失敗にしない
        out["refetch"] = {"error": f"{type(exc).__name__}: {exc}"}
    if banei is not None and code == 0:  # phase304: 帯広の当日の結果(記録の後)。取り直しが停止で終わった刻みは取らない
        try:
            import banei_result_live as brl
            out["banei"] = brl.fetch(conn, day, runner, budget, now, page_status, cache_dir=budget.path.parent, **banei)
        except npd.bf.Stop as stop:  # 本処理と同じコードで返すのは停止ファイル 0・Bot 対策と 403 の 2・HTTP 5・サイトの不調 7 だけ
            if stop.code in (0, 2, 5, 7):  # 上限 4・404 の 6・通信の不調 8 は帯広だけ次の刻みへ(設計 決定 6)
                code, out["error"] = npd.EXIT_STOP_BASE + stop.code, f"帯広の中の取得の停止: {stop}"
            out["banei"] = {"stop": stop.code, "error": str(stop)}
        except Exception as exc:  # noqa: BLE001 - 帯広の失敗で偏りの記録の実行を失敗にしない
            out["banei"] = {"error": f"{type(exc).__name__}: {exc}"}
    conn.close()
    return code, out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="地方の当日の内外の偏り(参考・未検証)")
    ap.add_argument("--date", default=None)
    ap.add_argument("--tracks", default=None)
    a = ap.parse_args(argv)
    day = a.date or datetime.now(JST).date().isoformat()
    if not acquire_lock():
        print(f"別の nar_bias_live が動いています({LOCK})")
        return 13
    try:
        code, out = run(day, set(a.tracks.split(",")) if a.tracks else None, banei={})  # phase304: 帯広は本物の設定・計画・停止ファイルで
    finally:
        LOCK.unlink(missing_ok=True)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
