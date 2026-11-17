"""ばんえい(帯広)の当日の結果ページの取得(reports/phase304_banei_result_live_design.md v1.2)。nar_bias_live.run の最後から呼ぶ。

- 対象: ばんえいの計画 logs/banei_odds/plan_<日>.json の場コード 65 のレースを R の順に。発走時刻(post)の無いレースは取らずに次へ。
- 発走から 10 分を過ぎ、控え(keiba_nar.db の nar_live_results)にまだ無いレースの結果ページを取る。確定・中止は保存して次へ。
  まだなら保存せず、この刻みの帯広は終わり。発走から 60 分を過ぎてもまだなら partial で保存して次へ(平地と同じ)。
  読めないページも「まだ」と同じに扱う(60 分を過ぎたら partial で次へ。同じレースで後ろのレースをその日ずっと止めない)。
- 量: 地方の 1 日 200 ページの枠(nar_bias_live.Budget)の内枠で、1 日 36・1 回 4 ページまで。枠の残りが 40 を切るなら取らない
  (取り直しと同じ書き方。取った後も残りが 40 以上)。回数は取る前に cache_dir/banei_<日>.json に書く(読めない日は取らない)。
- 始め方・止め方: config/banei_result_live.json の start(読めなければ取らない)。停止ファイル logs/banei_odds.stop があれば取らない。
- 取得の停止(Stop)はそのまま上へ投げる。全体に返すか飲み込むかは呼び手の nar_bias_live.run が決める(決定 6)。
- nar_bias_live は import しない(本番ではスクリプトとして起きるので、import すると写しが 2 つになる)。page_status は引数で受ける。
- 置き場の既定は関数の中で定数を読む(テストが定数を一時の置き場へ向けられるように。def の既定値にしない)。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import zlib
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import nar  # noqa: E402

JST = timezone(timedelta(hours=9))
CONFIG = ROOT / "config" / "banei_result_live.json"
PLAN_DIR = ROOT / "logs" / "banei_odds"  # banei_odds.LOG_DIR(計画は banei_odds.py plan が書く)
STOP_FILE = ROOT / "logs" / "banei_odds.stop"  # banei_odds.STOP_FILE(ばんえいの記録の停止ファイル)
TRACK = "65"
WAIT = timedelta(minutes=10)  # 発走からこれを過ぎたら取る(平地の確定のページ 660 枚は発走から 10 分未満が 0 枚)
PARTIAL_AFTER = timedelta(minutes=60)  # 発走からこれを過ぎてもまだなら partial で保存して次へ(平地の PARTIAL_AFTER と同じ)
DAILY = 36  # 1 日のページ数
PER_RUN = 4  # 1 回の実行のページ数
RESERVE = 40  # 地方の 1 日の枠の残りがこれを切るなら取らない(平地の取得は上限に当たるとその日の偏りの記録が落ちるので残す)
NET_MAX_WAIT = 60.0  # 帯広の間だけの通信の不調の待ちの上限(秒、本処理は 300)。常駐は子を 1 つずつ動かすので後ろの子を待たせない
_POST = re.compile(r"(\d{1,2}):(\d{2})")


def _write_atomic(path: Path, data: bytes) -> None:
    """一時ファイルに書いてから置き換える(途中で落ちても半端なファイルを残さない。nar_bias_live._write_atomic と同じ)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def not_started(config: Path, day: str) -> str | None:
    """取ってよい日なら None、取らないなら理由。start(YYYY-MM-DD)が読めなければ取らない。"""
    try:
        start = _date.fromisoformat(json.loads(config.read_text(encoding="utf-8"))["start"]).isoformat()
    except (OSError, ValueError, KeyError, TypeError):
        return "設定が読めない"
    return "start の前" if day < start else None


def post_at(day: str, post) -> datetime | None:
    """計画の発走時刻(HH:MM)→ その日の時刻。無い・読めなければ None(そのレースは取らない)。"""
    m = _POST.fullmatch(post) if isinstance(post, str) else None
    if m is None or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    d = _date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, int(m.group(1)), int(m.group(2)), tzinfo=JST)


def plan_races(path: Path, day: str) -> list[dict] | None:
    """計画の帯広のレース [{"race_id", "R", "post"}](R の順。post は datetime か None)。読めなければ None。"""
    try:
        items = list(json.loads(path.read_text(encoding="utf-8"))["races"].items())
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    out = []
    for rid, r in items:
        if len(rid) != 12 or not rid.isdigit() or rid[4:6] != TRACK:
            continue
        out.append({"race_id": rid, "R": int(rid[10:12]), "post": post_at(day, r.get("post") if isinstance(r, dict) else None)})
    return sorted(out, key=lambda x: (x["R"], x["race_id"]))


def save_page(conn, rid: str, day: str, status: str, html: str) -> None:
    """控え(nar_live_results)に今の列のまま 1 行。nar_bias_live.fetch_results と同じ形(キャッシュには入れない・あれば何もしない)。"""
    b = html.encode("utf-8")
    conn.execute("INSERT INTO nar_live_results (race_id, date, fetched_at, status, sha256, html_zlib) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT DO NOTHING", (rid, day, datetime.now(JST).isoformat(timespec="seconds"), status,
                                            hashlib.sha256(b).hexdigest(), zlib.compress(b)))
    conn.commit()


def fetch(conn, day: str, runner, budget, now: datetime, page_status, cache_dir: Path, config: Path | None = None,
          plan_dir: Path | None = None, stop_file: Path | None = None) -> dict:
    """帯広の当日の結果ページを取って控えに保存する。要約(JSON にできる値だけ)を返す。

    budget は nar_bias_live.Budget(地方の 1 日の枠。used・limit・take)。page_status(html, race_id) は
    nar_bias_live.page_status(confirmed / cancelled / pending)。取得の停止(Stop)は回数を書いた後にそのまま上へ投げる。"""
    config, plan_dir, stop_file = config or CONFIG, plan_dir or PLAN_DIR, stop_file or STOP_FILE
    why = not_started(config, day)
    if why:
        return {"skip": why}
    if stop_file.exists():
        return {"skip": "停止ファイル"}
    plan = plan_dir / f"plan_{day}.json"
    if not plan.exists():
        return {"skip": "計画が無い"}
    tg = plan_races(plan, day)
    if tg is None:
        return {"skip": "計画が読めない"}
    if not tg:
        return {"skip": "計画が空"}
    path = cache_dir / f"banei_{day}.json"
    pages, races = 0, {}
    if path.exists():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            pages, races = int(state["pages"]), dict(state["races"])
        except (OSError, ValueError, KeyError, TypeError):
            return {"skip": "回数の記録が読めない"}

    def save() -> None:
        _write_atomic(path, json.dumps({"pages": pages, "races": races}, ensure_ascii=False).encode("utf-8"))

    done = {r[0] for r in conn.execute("SELECT race_id FROM nar_live_results WHERE date=?", (day,))}
    log = {"tried": 0, "saved": 0}
    old_wait = runner.net_max_wait
    runner.net_max_wait = NET_MAX_WAIT  # 帯広の間だけ(決定 7)
    try:
        for x in tg:
            rid, post = x["race_id"], x["post"]
            if rid in done or post is None or now < post + WAIT:
                continue  # 保存済み・発走時刻なし・発走から 10 分たっていないレースは取らない
            cap = (f"1 回 {PER_RUN}" if log["tried"] >= PER_RUN else f"1 日 {DAILY}" if pages >= DAILY
                   else f"枠の残り {RESERVE}" if budget.used + RESERVE >= budget.limit else None)
            if cap:
                log["cap"] = cap
                break
            s = races.setdefault(rid, {"tries": 0})
            s["tries"], s["last"] = s.get("tries", 0) + 1, now.isoformat(timespec="seconds")
            pages += 1
            save()  # 取る前に書く(途中で落ちても同じページを何度も取らない)
            budget.take()
            log["tried"] += 1
            html = runner.get(nar.NAR_RESULT_URL.format(race_id=rid), cache=False)
            try:
                st = page_status(html, rid)
            except Exception as exc:  # noqa: BLE001 - 読めないページは「まだ」と同じ(要約とレースの記録に理由を残す)
                st = "pending"
                s["why"] = log["why"] = f"読めない: {type(exc).__name__}"
            if st == "pending" and now > post + PARTIAL_AFTER:
                st = "partial"
            s["result"] = st
            if st == "pending":
                save()
                log["wait"] = rid  # まだのページは保存せず、この刻みの帯広は終わり
                break
            save_page(conn, rid, day, st, html)
            log["saved"] += 1
            save()
    finally:
        runner.net_max_wait = old_wait
    log["pages_day"] = pages
    return log
