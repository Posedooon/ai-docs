"""phase255 前走の相手のその後の札 2 つの前向きの表と確かめ(設計 reports/phase255_race_level_tags_design.md 1.3・3 章)。読むだけ・ネットワークなし。

使い方:
  uv run python scripts/race_level_tag.py counts                       発走前の記録の件数(月ごと、札・unknown・測れない・レベル)。着順・払戻は読まない
  uv run python scripts/race_level_tag.py check                        levels ファイルを keiba_jv.db だけで作り直して比べる(週次の更新の後、日ごとに 1 回)
  uv run python scripts/race_level_tag.py sources --from D1 --to D2    期間の開催日で keiba_jv.db だけと keiba.db だけの s を比べる(始める前の確かめ)
  uv run python scripts/race_level_tag.py report                       札ごとに中間(300 頭)と最後(600 頭)の表を各 1 回だけ

- 時点: 各レースの最後の発走前の記録の行。守りが ok で人気のある馬だけ(unknown は全部の群から除く)。
- 主: 札 1(weak_win)は「人気 1〜3・前走 1 着・レベル中か強い」、札 2(strong_opp)は「人気 4〜7・レベル弱いか中」の、札の無い馬との
  3着内率の差。人気の順位ごとの率を札の馬の順位の分け方で重みづけ。開催日のまとまりのブートストラップ(各回で比べる側も作り直す)。
- 読み方(先に固定、向きは札ごと): 中間(両側 99%)は札 1 は下 > 0・札 2 は上 < 0 → 外す、それ以外 → 続ける(表は開かない)。
  最後(両側 95%)は札 1 は上 < 0・札 2 は下 > 0 → 残す、0 を含む → 判断せず、逆の向きで 0 を外れる → 外す。
- 副(読まない): 同じ人気帯で札の無い全部の馬との差、複勝の回収率の差、既存の消しの札(site_fade の消し・ハンデ増)が無い札の馬の主。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_race_level as srl  # noqa: E402

JST = timezone(timedelta(hours=9))
BASE = srl.LOG_DIR
LOGS = ROOT / "reports" / "phase255_logs"
DB = ROOT / "keiba.db"
STAGES = (("interim", "n_interim", 99.0), ("final", "n_final", 95.0))
DIRECTION = {"weak_win": -1, "strong_opp": 1}  # 札の向き(札 1 は少なく来る、札 2 は多く来る)


def read_jsonl(p: Path) -> list[dict]:
    out = []
    if not p.exists():
        return out
    with p.open(encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def record_files(base: Path) -> list[Path]:
    return sorted(p for p in Path(base).glob("*.jsonl") if p.name != "report_runs.jsonl")


def last_rows(base: Path, cfg: dict) -> dict[str, dict]:
    """{race_id: 最後の発走前の記録の行}(count_from 以降のレース)。"""
    out: dict[str, dict] = {}
    for p in record_files(base):
        for r in read_jsonl(p):
            if r.get("race_id") and str(r.get("date") or "") >= str(cfg["count_from"]):
                out[r["race_id"]] = r
    return out


def horses(view: dict[str, dict]) -> tuple[list[dict], int]:
    """(守りが ok で人気のある馬, 人気のある unknown の頭数)。"""
    out, unknown = [], 0
    for rid, r in view.items():
        for k, h in (r.get("horses") or {}).items():
            pop = h.get("pop")
            if not isinstance(pop, (int, float)):
                continue
            if h.get("guard") != "ok":
                unknown += 1
                continue
            out.append({"race_id": rid, "date": r["date"], "key": k, "num": h.get("num"), "pop": int(pop), "level": h.get("level"),
                        "prev_fin": h.get("prev_fin"), "tag": h.get("tag"), "other": bool(h.get("fade")) or bool(h.get("handicap"))})
    return out, unknown


def in_band(h: dict, cfg: dict, tag: str) -> bool:
    lo, hi = (int(x) for x in cfg["pop"][tag])
    return lo <= h["pop"] <= hi


def members(h: dict, g: str, tag: str, cfg: dict) -> bool:
    """群: 札・比べる馬(主)・札の無い全部(副)・札(既存の消しなし)。測れない馬はどの群にも入れない(設計 1.3)。"""
    if h.get("level") not in srl.LEVELS:
        return False
    if g == "札":
        return h["tag"] == tag
    if g == "札(既存の消しなし)":
        return h["tag"] == tag and not h["other"]
    if not in_band(h, cfg, tag) or h["tag"] == tag:
        return False
    if g == "札の無い全部":
        return True
    if tag == "weak_win":
        return h["prev_fin"] == 1 and h["level"] in ("中", "強い")
    return h["level"] in ("弱い", "中")


def counts(base: Path = BASE, cfg: dict | None = None) -> dict:
    """月ごとのレース・人気のある馬・札・unknown・測れない・レベルの数(結果は読まない)。"""
    cfg = cfg or srl.load_config()
    view = last_rows(base, cfg)
    months: dict = {}
    for rid, r in view.items():
        m = months.setdefault(str(r["date"])[:7], {"races": 0, "horses": 0, "weak_win": 0, "strong_opp": 0, "unknown": 0, "na": 0,
                                                   "levels": {lv: 0 for lv in srl.LEVELS}})
        m["races"] += 1
        hs, unk = horses({rid: r})
        m["unknown"] += unk
        m["horses"] += len(hs) + unk
        for h in hs:
            if h["tag"] in srl.TAGS:
                m[h["tag"]] += 1
            if h["level"] in srl.LEVELS:
                m["levels"][h["level"]] += 1
            else:
                m["na"] += 1
    tot = {k: sum(m[k] for m in months.values()) for k in ("races", "horses", "weak_win", "strong_opp", "unknown", "na")}
    return {"count_from": cfg["count_from"], "n_interim": cfg["n_interim"], "n_final": cfg["n_final"], "months": dict(sorted(months.items())),
            "total": tot, "unknown_share": round(tot["unknown"] / tot["horses"], 4) if tot["horses"] else None}


# ---- 研究とのずれの見張り(reviewer 2) ---------------------------------------------------------------
def _jv_max(jv: Path = srl.JV_DB) -> str | None:
    c = srl.ro(jv)
    try:
        return c.execute("SELECT max(date) FROM races").fetchone()[0]
    finally:
        c.close()


def compare_levels(a: dict, b: dict) -> dict:
    """2 つの levels の horses を、両方にある馬で比べる(レベル・K・T・前走・守り)。"""
    keys = sorted(set(a) & set(b))
    same = {f: sum(1 for k in keys if a[k].get(f) == b[k].get(f)) for f in ("level", "K", "T", "prev_rid", "guard")}
    diffs = [{"key": k, "a": {f: a[k].get(f) for f in ("prev_rid", "K", "T", "s", "level", "guard")},
              "b": {f: b[k].get(f) for f in ("prev_rid", "K", "T", "s", "level", "guard")}} for k in keys if a[k].get("level") != b[k].get("level")]
    n = len(keys)
    return {"n": n, "same": same, "same_share": {f: round(v / n, 4) if n else None for f, v in same.items()}, "level_diffs": diffs[:20],
            "level_diff_n": len(diffs)}


def shares(hs: dict) -> dict:
    """測れる割合と、日数の層ごとのレベルの割合(守りが ok の馬)。"""
    ok = [h for h in hs.values() if h.get("guard") == "ok"]
    with_prev = [h for h in ok if h.get("prev_rid")]
    meas = [h for h in with_prev if h.get("level") in srl.LEVELS]
    by_gap = {}
    for g, _lo, _hi in srl.GAPS:
        sub = [h for h in meas if h.get("gap") == g]
        by_gap[g] = {"n": len(sub), **{lv: round(sum(1 for h in sub if h["level"] == lv) / len(sub), 3) if sub else None for lv in srl.LEVELS}}
    return {"horses": len(hs), "ok": len(ok), "with_prev": len(with_prev), "measurable": len(meas),
            "measurable_share": round(len(meas) / len(with_prev), 4) if with_prev else None, "by_gap": by_gap}


def race_days(d0: str, d1: str, nk: Path = srl.NK_DB) -> list[str]:
    c = srl.ro(nk)
    try:
        return [r[0] for r in c.execute("SELECT DISTINCT date FROM races WHERE date BETWEEN ? AND ? AND substr(race_id, 5, 2) BETWEEN '01' AND '10' "
                                        "ORDER BY date", (d0, d1)).fetchall()]
    finally:
        c.close()


def sources(d0: str, d1: str, cfg: dict | None = None, logs: Path = LOGS, jv: Path = srl.JV_DB, nk: Path = srl.NK_DB) -> dict:
    """期間の開催日ごとに、keiba_jv.db だけ・keiba.db だけの行で同じ馬(keiba.db の出馬表)の s を作って比べる。札の対象のレースの着順は読まない。"""
    cfg = cfg or srl.load_config()
    if srl.JV_LOCK.exists():
        raise SystemExit("jvlink.lock がある(取得中は読まない)")
    jmax = _jv_max(jv)
    out = {"from": d0, "to": d1, "jv_max": jmax, "made_at": datetime.now(JST).isoformat(timespec="seconds"), "config_sha": cfg["_sha256"], "days": {}}
    tot = {"n": 0, "same": {f: 0 for f in ("level", "K", "T", "prev_rid", "guard")}}
    merged_all: dict = {}
    for D in race_days(d0, d1, nk):
        lo = (_date.fromisoformat(D) - timedelta(days=int(cfg["max_days"]))).isoformat()
        rows_nk = srl.fetch_rows(D, lo, ("nk",), jv=jv, nk=nk)
        cards = srl.build(rows_nk, D)["cards"]
        b_nk = srl.compute(D, rows_nk, cfg, cards=cards)
        rows_jv = srl.fetch_rows(D, lo, ("jv",), jv=jv, nk=nk)
        b_jv = srl.compute(D, rows_jv, cfg, cards=cards)
        if b_jv["last_day"] is None or (jmax or "") < b_jv["last_day"] or b_jv["last_day"] != b_nk["last_day"]:
            out["days"][D] = {"skip": f"keiba_jv.db が前の開催日まで届いていない(jv {b_jv['last_day']} / nk {b_nk['last_day']})"}
            continue
        cmp = compare_levels(b_jv["horses"], b_nk["horses"])
        out["days"][D] = {**cmp, "open_sec": {**rows_nk["open_sec"], **rows_jv["open_sec"]}, "day_guard": [b_jv["day_guard"], b_nk["day_guard"]]}
        tot["n"] += cmp["n"]
        for f in tot["same"]:
            tot["same"][f] += cmp["same"][f]
        merged_all.update({f"{D}/{k}": v for k, v in b_nk["horses"].items()})
    out["total"] = {**tot, "same_share": {f: round(v / tot["n"], 4) if tot["n"] else None for f, v in tot["same"].items()}}
    out["shares_nk"] = shares(merged_all)
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"sources_{d0}_{d1}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return {k: out[k] for k in ("from", "to", "jv_max", "total", "shares_nk")} | {"days": {d: (v.get("skip") or v["same_share"]) for d, v in out["days"].items()}}


def check(base: Path = BASE, cfg: dict | None = None, logs: Path = LOGS, jv: Path = srl.JV_DB, nk: Path = srl.NK_DB) -> dict:
    """保存した levels(3 つの DB を合わせた物)を、keiba_jv.db が前の開催日まで届いた日だけ keiba_jv.db だけで作り直して比べる(日ごとに 1 回)。"""
    cfg = cfg or srl.load_config()
    if srl.JV_LOCK.exists():
        return {"ran": False, "why": "jvlink.lock がある(取得中は読まない)"}
    path = logs / "check.jsonl"
    done = {r.get("date") for r in read_jsonl(path)}
    jmax = _jv_max(jv)
    ran, waiting = [], []
    for p in sorted(Path(base).glob("levels_*.json")):
        lv = json.loads(p.read_text(encoding="utf-8"))
        D = lv.get("date")
        if not D or D in done:
            continue
        if not lv.get("last_day") or (jmax or "") < lv["last_day"]:
            waiting.append(D)
            continue
        lo = (_date.fromisoformat(D) - timedelta(days=int(cfg["max_days"]))).isoformat()
        b = srl.compute(D, srl.fetch_rows(D, lo, ("jv",), jv=jv, nk=nk), cfg, cards=list(lv["horses"]))
        cmp = compare_levels(lv["horses"], b["horses"])
        row = {"date": D, "at": datetime.now(JST).isoformat(timespec="seconds"), "jv_max": jmax, **cmp,
               "levels_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
               "alert": cmp["n"] > 0 and (cmp["level_diff_n"] / cmp["n"]) > float(cfg.get("check_alert_share", 0.02))}
        logs.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        ran.append({k: row[k] for k in ("date", "n", "level_diff_n", "alert")})
    return {"ran": ran, "waiting": waiting, "jv_max": jmax}


# ---- 前向きの表 --------------------------------------------------------------------------------------
def _results(rids: list[str], db: Path) -> tuple[set, dict, dict]:
    """(払戻と着順がそろったレース, 着順, 単複の払戻)。"""
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = ",".join("?" * len(rids))
        have = {r[0] for r in conn.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q})", rids)}
        fin = {(rid, int(n)): (f, o) for rid, n, f, o in conn.execute(
            f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", rids)}
        have &= {rid for (rid, _n), (f, _o) in fin.items() if f is not None}
        pays: dict = {}
        for rid, bt, c, y in conn.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                          "AND bet_type IN ('単勝','複勝')", rids):
            if str(c).strip().isdigit():
                pays[(rid, bt, int(c))] = pays.get((rid, bt, int(c)), 0) + (y or 0)
    finally:
        conn.close()
    return have, fin, pays


def with_results(hs: list[dict], db: Path) -> tuple[list[dict], set]:
    """(結果のあるレースの馬に着順・払戻を付けた物, 結果がそろったレース)。取消・除外(着順も単勝も無い)は数えない、競走中止は外れ。"""
    rids = sorted({h["race_id"] for h in hs})
    if not rids or not Path(db).exists():
        return [], set()
    have, fin, pays = _results(rids, db)
    out = []
    for h in hs:
        if h["race_id"] not in have or h["num"] is None:
            continue
        f, o = fin.get((h["race_id"], int(h["num"])), (None, None))
        if f is None and o is None:
            continue
        f = int(f) if f is not None else None
        out.append({**h, "win": f == 1, "t3": f is not None and f <= 3,
                    "wp": pays.get((h["race_id"], "単勝", int(h["num"])), 0) if f == 1 else 0,
                    "pp": pays.get((h["race_id"], "複勝", int(h["num"])), 0) if (f is not None and f <= 3) else 0})
    return out, have


GROUPS = ("札", "比べる馬", "札の無い全部", "札(既存の消しなし)")


def tables(rs: list[dict], tag: str, cfg: dict, level: float = 95.0) -> dict:
    """群ごとの量と、主(両側 level%)・副(両側 95%)の区間(開催日のまとまりのブートストラップ)。"""
    days = sorted({h["date"] for h in rs})
    idx = {d: i for i, d in enumerate(days)}
    k = len(days)
    C = np.random.default_rng(int(cfg["seed"])).multinomial(k, np.full(k, 1.0 / k), size=int(cfg["n_boot"])).astype(float)
    pops = sorted({h["pop"] for h in rs if members(h, "札", tag, cfg)})

    def arr(sel, key=None) -> np.ndarray:
        a = np.zeros(k)
        for h in rs:
            if sel(h):
                a[idx[h["date"]]] += 1 if key is None else h[key]
        return a

    def std_diff(g: str, comp: str, w: np.ndarray) -> np.ndarray:
        """群 g の 3着内率 − 比べる側の人気の順位ごとの率を g の順位の分け方で重みづけた率(pt)。"""
        obs = exp = n = 0.0
        for p in pops:
            tn = arr(lambda h, p=p: h["pop"] == p and members(h, g, tag, cfg))
            tt = arr(lambda h, p=p: h["pop"] == p and members(h, g, tag, cfg), "t3")
            bn = w @ arr(lambda h, p=p: h["pop"] == p and members(h, comp, tag, cfg))
            bt = w @ arr(lambda h, p=p: h["pop"] == p and members(h, comp, tag, cfg), "t3")
            with np.errstate(divide="ignore", invalid="ignore"):
                rate = np.where(bn > 0, bt / bn, np.nan)
            exp = exp + (w @ tn) * rate
            obs = obs + w @ tt
            n = n + w @ tn
        with np.errstate(divide="ignore", invalid="ignore"):
            return 100 * (obs - exp) / n

    def ci(v: np.ndarray, lv: float = 95.0) -> list:
        v = np.atleast_1d(v)
        v = v[np.isfinite(v)]
        a = (100.0 - lv) / 2
        return [round(float(x), 2) for x in np.percentile(v, [a, 100.0 - a])] if v.size else [None, None]

    one = np.ones(k)
    out: dict = {"tag": tag, "days": k, "groups": {}}
    for g in GROUPS:
        sub = [h for h in rs if members(h, g, tag, cfg)]
        n = len(sub)
        out["groups"][g] = {"n": n, "win": round(100 * sum(h["win"] for h in sub) / n, 2) if n else None,
                            "top3": round(100 * sum(h["t3"] for h in sub) / n, 2) if n else None,
                            "win_roi": round(sum(h["wp"] for h in sub) / n, 1) if n else None,
                            "place_roi": round(sum(h["pp"] for h in sub) / n, 1) if n else None}

    def pt(v) -> float | None:
        v = float(np.atleast_1d(v)[0])
        return round(v, 2) if np.isfinite(v) else None

    out["main"] = {"name": "札 − 比べる馬(人気の順位をそろえた 3着内率の差、pt)", "pt": pt(std_diff("札", "比べる馬", one)),
                   "level": level, "ci": ci(std_diff("札", "比べる馬", C), level)}
    tn, tp = arr(lambda h: members(h, "札", tag, cfg)), arr(lambda h: members(h, "札", tag, cfg), "pp")
    rn, rp = arr(lambda h: members(h, "比べる馬", tag, cfg)), arr(lambda h: members(h, "比べる馬", tag, cfg), "pp")
    with np.errstate(divide="ignore", invalid="ignore"):
        dp = (C @ tp) / (C @ tn) - (C @ rp) / (C @ rn)
    g0, g1 = out["groups"]["札"], out["groups"]["比べる馬"]
    out["sub"] = {"札 − 札の無い全部(順位をそろえた 3着内率の差、pt)": {"pt": pt(std_diff("札", "札の無い全部", one)), "ci": ci(std_diff("札", "札の無い全部", C))},
                  "札 − 比べる馬 の複勝の回収率(pt)": {"pt": round(g0["place_roi"] - g1["place_roi"], 1) if g0["n"] and g1["n"] else None, "ci": ci(dp)},
                  "札(既存の消しなし) − 比べる馬(pt)": {"pt": pt(std_diff("札(既存の消しなし)", "比べる馬", one)),
                                                   "ci": ci(std_diff("札(既存の消しなし)", "比べる馬", C))}}
    return out


def reading(tag: str, stage: str, ci: list) -> str:
    """先に固定した読み方(設計 1.3)。向きは札ごと(札 1 は負、札 2 は正が札どおり)。"""
    lo, hi = ci
    if lo is None:
        return "続ける" if stage == "interim" else "判断せず"
    good, bad = (hi < 0, lo > 0) if DIRECTION[tag] < 0 else (lo > 0, hi < 0)
    if stage == "interim":
        return "外す" if bad else "続ける"
    return "残す" if good else "外す" if bad else "判断せず"


def cut_date(hs: list[dict], tag: str, n: int) -> str | None:
    """発走前の記録の札の馬を日付順に数え、n 頭に届いた開催日。届かなければ None。"""
    c = 0
    for d in sorted({h["date"] for h in hs}):
        c += sum(1 for h in hs if h["date"] == d and h["tag"] == tag)
        if c >= n:
            return d
    return None


def _run_stage(tag: str, stage: str, n: int, level: float, d: str, by_deadline: bool, view: dict, cfg: dict, db: Path,
               base: Path, logs: Path, now) -> dict:
    """D* までのレースで表を作ってファイルに置き、実行を記録する。結果がそろわなければ {"wait": 理由}。"""
    sub_view = {rid: r for rid, r in view.items() if str(r["date"]) <= d}
    hs, unknown = horses(sub_view)
    rs, complete = with_results(hs, db)
    rids = sorted(sub_view)
    miss = [rid for rid in rids if rid not in complete]
    if miss and (now().date() - datetime.fromisoformat(d).date()).days < int(cfg["wait_days"]):
        return {"wait": f"{tag} {stage}: {d} までの {len(miss)} レースの結果がまだ({cfg['wait_days']} 日後からは欠けとして進める)"}
    tab = tables(rs, tag, cfg, level)
    out = {"tag": tag, "label": cfg["labels"][tag], "stage": stage, "n_target": n, "cut_date": d, "by_deadline": by_deadline,
           "at": now().isoformat(timespec="seconds"), "tag_records": sum(1 for h in hs if h["tag"] == tag),
           "tag_with_results": sum(1 for h in rs if h["tag"] == tag), "races": len(rids), "missing_races": miss, "unknown": unknown,
           "config_sha": cfg["_sha256"], "records": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in record_files(base)}, **tab,
           "note": "時点は各レースの最後の発走前の記録。主は比べる馬(札 1: 人気 1〜3・前走 1 着・レベル中か強い、札 2: 人気 4〜7・弱いか中)との"
                   "人気の順位をそろえた 3着内率の差。配当は確定。検定ではない(phase255 設計 1.3)"}
    out["main"]["reading"] = reading(tag, stage, out["main"]["ci"])
    logs.mkdir(parents=True, exist_ok=True)
    name = f"report_{tag}_{stage}_{n}.json"
    raw = json.dumps(out, ensure_ascii=False, indent=1).encode("utf-8")
    (logs / name).write_bytes(raw)
    base.mkdir(parents=True, exist_ok=True)
    run = {"at": out["at"], "tag": tag, "stage": stage, "n_target": n, "cut_date": d, "by_deadline": by_deadline, "tag_records": out["tag_records"],
           "missing_races": len(miss), "file": f"reports/phase255_logs/{name}", "file_sha256": hashlib.sha256(raw).hexdigest(),
           "reading": out["main"]["reading"]}
    with (base / "report_runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(run, ensure_ascii=False) + "\n")
    if stage == "interim" and run["reading"] == "続ける":
        # 中間で続けるときは表を開かない(段・頭数・読みだけ。表は最後か外すときに開く)
        return {"shown": {k: run[k] for k in ("tag", "stage", "n_target", "cut_date", "tag_records", "missing_races", "reading", "file")}
                | {"note": "表は最後まで開かない(ファイルの sha256 は report_runs.jsonl)"}, "reading": run["reading"]}
    return {"shown": out, "reading": run["reading"]}


def report_tag(tag: str, view: dict, hs: list[dict], done: dict, cfg: dict, db: Path, base: Path, logs: Path, now) -> dict:
    n_tag = sum(1 for h in hs if h["tag"] == tag)
    today, deadline = now().date().isoformat(), str(cfg["deadline"])
    shown = []
    for stage, key, level in STAGES:
        if stage in done:
            if done[stage].get("reading") == "外す":
                return {"ran": bool(shown), "why": f"{stage} で外した(この後の段は動かない)", "stages": shown, "tag_records": n_tag}
            continue
        n = int(cfg[key])
        d, by_deadline = cut_date(hs, tag, n), False
        if d is None or d > deadline:
            past = [h["date"] for h in hs if h["date"] <= deadline and h["tag"] == tag]
            if stage == "final" and today > deadline and past and "interim" in done:
                d, by_deadline = max(past), True  # 期限の日までのレースで最後を 1 回
            else:
                why = (f"{stage}: 期限 {deadline} までに {n} 頭に届かなかった(件数だけ)" if today > deadline
                       else f"{stage}: 札の馬 {n_tag} 頭 < {n}")
                return {"ran": bool(shown), "why": why, "stages": shown, "tag_records": n_tag}
        res = _run_stage(tag, stage, n, level, d, by_deadline, view, cfg, db, base, logs, now)
        if "wait" in res:
            return {"ran": bool(shown), "why": res["wait"], "stages": shown, "tag_records": n_tag}
        if stage == "final":  # 最後のときは中間の表も開いてよい(ファイルの場所と sha256)
            res["shown"]["interim_run"] = done.get("interim") or (shown[0] if shown else None)
        shown.append(res["shown"])
        done[stage] = {"reading": res["reading"]}
        if res["reading"] == "外す":
            return {"ran": True, "why": f"{stage} で外す", "stages": shown, "tag_records": n_tag}
    return {"ran": bool(shown), "why": "全部の段を作った" if shown else "もう全部の段を作った", "stages": shown, "tag_records": n_tag}


def report(base: Path = BASE, cfg: dict | None = None, db: Path = DB, logs: Path = LOGS, now=lambda: datetime.now(JST)) -> dict:
    """札ごとに中間(n_interim)と最後(n_final)の表を各 1 回だけ作る。届かない・結果がそろわないときは理由だけ。"""
    cfg = cfg or srl.load_config()
    runs = read_jsonl(Path(base) / "report_runs.jsonl")
    view = last_rows(base, cfg)
    hs, _unknown = horses(view)
    out = {}
    for tag in srl.TAGS:
        done = {r.get("stage"): r for r in runs if r.get("tag") == tag}
        out[tag] = report_tag(tag, view, hs, done, cfg, db, base, logs, now)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase255 前走の相手のその後の札の前向きの表と確かめ")
    ap.add_argument("cmd", choices=("counts", "check", "sources", "report"))
    ap.add_argument("--from", dest="d0")
    ap.add_argument("--to", dest="d1")
    a = ap.parse_args(argv)
    if a.cmd == "sources":
        if not a.d0 or not a.d1:
            ap.error("sources は --from と --to が要る")
        res = sources(a.d0, a.d1)
    else:
        res = {"counts": counts, "check": check, "report": report}[a.cmd]()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
