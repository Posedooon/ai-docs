"""phase252 調教が坂路だけ・ウッドだけの札の前向きの表(設計 reports/phase252_train_kind_tag_design.md 1.3)。読むだけ・ネットワークなし。

使い方:
  uv run python scripts/train_kind.py counts    発走前の記録の件数(月ごと、札・unknown・形)。着順・払戻は読まない
  uv run python scripts/train_kind.py report    中間(札の馬 300 頭)と最後(600 頭)の表を各 1 回だけ作る(実行を data/train_kind/report_runs.jsonl に)

- 時点: 各レースの最後の発走前の記録の行(record は発走前の pre・auto だけを書く)。人気 1〜3・守りが ok の馬だけ(unknown は全部の群から除く)。
- 切り方(v1.2): 発走前の記録の札の馬を日付順に数え、N 頭に届いた開催日 D* までの全レースで表を作る(結果の有無で D* は動かない)。
  D* までのレースに結果(払戻と着順)がそろうまで動かさない。D* の wait_days 日後からは、欠けたレースを表に書いて進める。
- 見込み: 同じ行の人気 1〜3 で札の無い馬(両方・記録なし)の、表示の人気の順位ごとの 3着内率。ブートストラップの各回で作り直す。
- 主: 札の馬(坂路だけ + ウッドだけ)の 3着内率 − 見込み。開催日のまとまりのブートストラップ。
  中間(両側 99%): 下 > 0 → 外す、それ以外 → 続ける(残すは出さない)。続けるときは段・頭数・読みだけを返し、表はファイルに置いて最後まで開かない。
  最後(両側 95%): 上 < 0 → 残す、0 を含む → 判断せず(今回のデータからは差を確認できない。ユーザーが決める)、下 > 0 → 外す。
  期限までに最後の頭数に届かなければ、期限の後に期限の日までのレースで最後を 1 回(中間に届いていなければどちらも動かない)。
- 副(読まない、両側 95%): 札 − 両方 の 3着内率・複勝の回収率の差、既存の消しの札(site_fade の消し・ハンデ増)が無い札の馬の主と同じ量。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_train_kind as stk  # noqa: E402

JST = timezone(timedelta(hours=9))
BASE = stk.LOG_DIR
LOGS = ROOT / "reports" / "phase252_logs"
DB = ROOT / "keiba.db"
GROUPS = ("坂路だけ", "ウッドだけ", "札(合わせて)", "両方", "記録なし", "人気1〜3の全体", "札(既存の消しなし)")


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
    return sorted(p for p in base.glob("*.jsonl") if p.name != "report_runs.jsonl")


def last_rows(base: Path, cfg: dict) -> dict[str, dict]:
    """{race_id: 最後の発走前の記録の行}(count_from 以降のレース)。"""
    out: dict[str, dict] = {}
    for p in record_files(base):
        for r in read_jsonl(p):
            if r.get("race_id") and str(r.get("date") or "") >= str(cfg["count_from"]):
                out[r["race_id"]] = r
    return out


def horses(view: dict[str, dict], cfg: dict) -> tuple[list[dict], int]:
    """(人気 1〜3・守り ok の馬, 人気 1〜3 で unknown の頭数)。"""
    p0, p1 = (int(x) for x in cfg["pop"])
    out, unknown = [], 0
    for rid, r in view.items():
        for k, h in (r.get("horses") or {}).items():
            pop = h.get("pop")
            if not isinstance(pop, (int, float)) or not p0 <= pop <= p1:
                continue
            if h.get("guard") != "ok":
                unknown += 1
                continue
            out.append({"race_id": rid, "date": r["date"], "key": k, "num": h.get("num"), "pop": int(pop), "kind": h.get("kind"),
                        "show": bool(h.get("show")), "other": bool(h.get("fade")) or bool(h.get("handicap"))})
    return out, unknown


def counts(base: Path = BASE, cfg: dict | None = None) -> dict:
    """月ごとのレース・人気 1〜3 の頭数・札・unknown・形の数(結果は読まない)。"""
    cfg = cfg or stk.load_config()
    view = last_rows(base, cfg)
    months: dict = {}
    for rid, r in view.items():
        m = months.setdefault(str(r["date"])[:7], {"races": 0, "pop13": 0, "show": 0, "unknown": 0, "kinds": {}})
        m["races"] += 1
        hs, unk = horses({rid: r}, cfg)
        m["unknown"] += unk
        m["pop13"] += len(hs) + unk
        for h in hs:
            m["show"] += h["show"]
            m["kinds"][h["kind"]] = m["kinds"].get(h["kind"], 0) + 1
    tot = {k: sum(m[k] for m in months.values()) for k in ("races", "pop13", "show", "unknown")}
    return {"count_from": cfg["count_from"], "n_interim": cfg["n_interim"], "n_final": cfg["n_final"], "months": dict(sorted(months.items())), "total": tot,
            "unknown_share": round(tot["unknown"] / tot["pop13"], 4) if tot["pop13"] else None}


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
    if not rids or not db.exists():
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


def members(h: dict, g: str) -> bool:
    return {"坂路だけ": h["kind"] == "坂路だけ", "ウッドだけ": h["kind"] == "ウッドだけ", "札(合わせて)": h["kind"] in stk.KINDS,
            "両方": h["kind"] == "両方", "記録なし": h["kind"] == "記録なし", "人気1〜3の全体": True,
            "札(既存の消しなし)": h["kind"] in stk.KINDS and not h["other"]}[g]


def tables(rs: list[dict], cfg: dict, level: float = 95.0) -> dict:
    """群ごとの量と、主(両側 level%)・副(両側 95%)の区間(開催日のまとまりのブートストラップ)。"""
    days = sorted({h["date"] for h in rs})
    idx = {d: i for i, d in enumerate(days)}
    k = len(days)
    C = np.random.default_rng(int(cfg["seed"])).multinomial(k, np.full(k, 1.0 / k), size=int(cfg["n_boot"])).astype(float)
    pops = sorted({h["pop"] for h in rs})

    def arr(sel, key=None) -> np.ndarray:
        a = np.zeros(k)
        for h in rs:
            if sel(h):
                a[idx[h["date"]]] += 1 if key is None else h[key]
        return a

    base = {p: (arr(lambda h, p=p: h["pop"] == p and h["kind"] in ("両方", "記録なし")),
                arr(lambda h, p=p: h["pop"] == p and h["kind"] in ("両方", "記録なし"), "t3")) for p in pops}
    one = np.ones(k)

    def exp_diff(g: str, w: np.ndarray) -> np.ndarray:
        obs = exp = n = 0.0
        for p in pops:
            tn = arr(lambda h, p=p: h["pop"] == p and members(h, g))
            tt = arr(lambda h, p=p: h["pop"] == p and members(h, g), "t3")
            bn, bt = w @ base[p][0], w @ base[p][1]
            with np.errstate(divide="ignore", invalid="ignore"):
                rate = np.where(bn > 0, bt / bn, np.nan)
            exp = exp + (w @ tn) * rate
            obs = obs + w @ tt
            n = n + w @ tn
        with np.errstate(divide="ignore", invalid="ignore"):
            return 100 * (obs - exp) / n

    def q95(v: np.ndarray, lv: float = 95.0) -> list:
        v = v[np.isfinite(v)]
        a = (100.0 - lv) / 2
        return [round(float(x), 2) for x in np.percentile(v, [a, 100.0 - a])] if v.size else [None, None]

    out: dict = {"days": k, "groups": {}}
    for g in GROUPS:
        sub = [h for h in rs if members(h, g)]
        n = len(sub)
        ed = exp_diff(g, one)
        out["groups"][g] = {"n": n, "win": round(100 * sum(h["win"] for h in sub) / n, 2) if n else None,
                            "top3": round(100 * sum(h["t3"] for h in sub) / n, 2) if n else None,
                            "exp_diff": round(float(ed), 2) if n and np.isfinite(ed) else None,
                            "win_roi": round(sum(h["wp"] for h in sub) / n, 1) if n else None,
                            "place_roi": round(sum(h["pp"] for h in sub) / n, 1) if n else None}
    main = exp_diff("札(合わせて)", C)
    out["main"] = {"name": "札(合わせて)の 3着内率 − 見込み(pt)", "pt": out["groups"]["札(合わせて)"]["exp_diff"],
                   "level": level, "ci": q95(main, level)}
    tn, tt, tp = arr(lambda h: members(h, "札(合わせて)")), arr(lambda h: members(h, "札(合わせて)"), "t3"), arr(lambda h: members(h, "札(合わせて)"), "pp")
    rn, rt, rp = arr(lambda h: h["kind"] == "両方"), arr(lambda h: h["kind"] == "両方", "t3"), arr(lambda h: h["kind"] == "両方", "pp")
    with np.errstate(divide="ignore", invalid="ignore"):
        d3 = 100 * ((C @ tt) / (C @ tn) - (C @ rt) / (C @ rn))
        dp = (C @ tp) / (C @ tn) - (C @ rp) / (C @ rn)
    g0, g1 = out["groups"]["札(合わせて)"], out["groups"]["両方"]
    out["sub"] = {"札 − 両方 の 3着内率(pt)": {"pt": round(g0["top3"] - g1["top3"], 2) if g0["n"] and g1["n"] else None, "ci": q95(d3)},
                  "札 − 両方 の複勝の回収率(pt)": {"pt": round(g0["place_roi"] - g1["place_roi"], 1) if g0["n"] and g1["n"] else None, "ci": q95(dp)},
                  "札(既存の消しなし)の 3着内率 − 見込み(pt)": {"pt": out["groups"]["札(既存の消しなし)"]["exp_diff"],
                                                         "ci": q95(exp_diff("札(既存の消しなし)", C))}}
    return out


STAGES = (("interim", "n_interim", 99.0), ("final", "n_final", 95.0))


def reading(stage: str, ci: list) -> str:
    """先に固定した読み方(設計 1.3)。中間は外すか続けるだけ、最後は残す・判断せず・外す。"""
    lo, hi = ci
    if stage == "interim":
        return "外す" if lo is not None and lo > 0 else "続ける"
    return "判断せず" if lo is None else "残す" if hi < 0 else "外す" if lo > 0 else "判断せず"


def cut_date(hs: list[dict], n: int) -> str | None:
    """発走前の記録の札の馬(人気 1〜3・守り ok)を日付順に数え、n 頭に届いた開催日。届かなければ None。"""
    c = 0
    for d in sorted({h["date"] for h in hs}):
        c += sum(1 for h in hs if h["date"] == d and h["kind"] in stk.KINDS)
        if c >= n:
            return d
    return None


def _run_stage(stage: str, n: int, level: float, d: str, by_deadline: bool, view: dict, cfg: dict, db: Path,
               base: Path, logs: Path, now) -> dict:
    """D* までのレースで表を作ってファイルに置き、実行を記録する。結果がそろわなければ {"wait": 理由}。"""
    sub_view = {rid: r for rid, r in view.items() if str(r["date"]) <= d}
    hs, unknown = horses(sub_view, cfg)
    rs, complete = with_results(hs, db)
    rids = sorted(sub_view)
    miss = [rid for rid in rids if rid not in complete]
    if miss and (now().date() - datetime.fromisoformat(d).date()).days < int(cfg["wait_days"]):
        return {"wait": f"{stage}: {d} までの {len(miss)} レースの結果がまだ({cfg['wait_days']} 日後からは欠けとして進める)"}
    tab = tables(rs, cfg, level)
    out = {"stage": stage, "n_target": n, "cut_date": d, "by_deadline": by_deadline, "at": now().isoformat(timespec="seconds"),
           "tag_records": sum(1 for h in hs if h["kind"] in stk.KINDS), "show_with_results": sum(1 for h in rs if h["kind"] in stk.KINDS),
           "races": len(rids), "missing_races": miss, "unknown_pop13": unknown, "config_sha": cfg["_sha256"],
           "records": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in record_files(base)}, **tab,
           "note": "時点は各レースの最後の発走前の記録。見込みは同じ行の人気 1〜3 の札の無い馬(両方・記録なし)の人気の順位ごとの 3着内率。"
                   "配当は確定。検定ではない(phase252 設計 1.3)"}
    out["main"]["reading"] = reading(stage, out["main"]["ci"])
    logs.mkdir(parents=True, exist_ok=True)
    name = f"report_{stage}_{n}.json"
    raw = json.dumps(out, ensure_ascii=False, indent=1).encode("utf-8")
    (logs / name).write_bytes(raw)
    base.mkdir(parents=True, exist_ok=True)
    run = {"at": out["at"], "stage": stage, "n_target": n, "cut_date": d, "by_deadline": by_deadline, "tag_records": out["tag_records"],
           "missing_races": len(miss), "file": f"reports/phase252_logs/{name}", "file_sha256": hashlib.sha256(raw).hexdigest(),
           "reading": out["main"]["reading"]}
    with (base / "report_runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(run, ensure_ascii=False) + "\n")
    if stage == "interim" and run["reading"] == "続ける":
        # 中間で続けるときは表を開かない(段・頭数・読みだけ。表は最後か外すときに開く)
        return {"shown": {k: run[k] for k in ("stage", "n_target", "cut_date", "tag_records", "missing_races", "reading", "file")}
                | {"note": "表は最後まで開かない(ファイルの sha256 は report_runs.jsonl)"}, "reading": run["reading"]}
    return {"shown": out, "reading": run["reading"]}


def report(base: Path = BASE, cfg: dict | None = None, db: Path = DB, logs: Path = LOGS, now=lambda: datetime.now(JST)) -> dict:
    """中間(n_interim)と最後(n_final)の表を各 1 回だけ作る。届かない・結果がそろわないときは理由だけ。"""
    cfg = cfg or stk.load_config()
    done = {r.get("stage"): r for r in read_jsonl(base / "report_runs.jsonl")}
    view = last_rows(base, cfg)
    hs, _unknown = horses(view, cfg)
    n_tag = sum(1 for h in hs if h["kind"] in stk.KINDS)
    today, deadline = now().date().isoformat(), str(cfg["deadline"])
    shown = []
    for stage, key, level in STAGES:
        if stage in done:
            if done[stage].get("reading") == "外す":
                return {"ran": bool(shown), "why": f"{stage} で外した(この後の段は動かない)", "stages": shown, "tag_records": n_tag}
            continue
        n = int(cfg[key])
        d, by_deadline = cut_date(hs, n), False
        if d is None or d > deadline:
            past = [h["date"] for h in hs if h["date"] <= deadline]
            if stage == "final" and today > deadline and past:
                d, by_deadline = max(past), True  # 期限の日までのレースで最後を 1 回
            else:
                why = (f"{stage}: 期限 {deadline} までに {n} 頭に届かなかった(件数だけ)" if today > deadline
                       else f"{stage}: 札の馬 {n_tag} 頭 < {n}")
                return {"ran": bool(shown), "why": why, "stages": shown, "tag_records": n_tag}
        res = _run_stage(stage, n, level, d, by_deadline, view, cfg, db, base, logs, now)
        if "wait" in res:
            return {"ran": bool(shown), "why": res["wait"], "stages": shown, "tag_records": n_tag}
        if stage == "final":  # 最後のときは中間の表も開いてよい(ファイルの場所と sha256)
            res["shown"]["interim_run"] = done.get("interim") or (shown[0] if shown else None)
        shown.append(res["shown"])
        if res["reading"] == "外す":
            return {"ran": True, "why": f"{stage} で外す", "stages": shown, "tag_records": n_tag}
    return {"ran": bool(shown), "why": "全部の段を作った" if shown else "もう全部の段を作った", "stages": shown, "tag_records": n_tag}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase252 調教が坂路だけ・ウッドだけの札の前向きの表")
    ap.add_argument("cmd", choices=("counts", "report"))
    a = ap.parse_args(argv)
    res = counts() if a.cmd == "counts" else report()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
