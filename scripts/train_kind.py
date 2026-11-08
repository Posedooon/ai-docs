"""phase252 調教が坂路だけ・ウッドだけの札の前向きの表(設計 reports/phase252_train_kind_tag_design.md 1.3)。読むだけ・ネットワークなし。

使い方:
  uv run python scripts/train_kind.py counts    発走前の記録の件数(月ごと、札・unknown・形)。着順・払戻は読まない
  uv run python scripts/train_kind.py report    結果つきの札の馬が 300 頭に届いたときの 1 回だけ表を作る(実行を data/train_kind/report_runs.jsonl に)

- 時点: 各レースの最後の発走前の記録の行(record は発走前の pre・auto だけを書く)。人気 1〜3・守りが ok の馬だけ(unknown は全部の群から除く)。
- 見込み: 同じ行の人気 1〜3 で札の無い馬(両方・記録なし)の、表示の人気の順位ごとの 3着内率。ブートストラップの各回で作り直す。
- 主: 札の馬(坂路だけ + ウッドだけ)の 3着内率 − 見込み。開催日のまとまりのブートストラップ 両側 95%。
  読み方: 上 < 0 → 残す、0 を含む → 判断せず(今回のデータからは差を確認できない。2027-10 の棚卸しで決める)、下 > 0 → 外す。
- 副(読まない): 札 − 両方 の 3着内率・複勝の回収率の差、既存の消しの札(site_fade の消し・ハンデ増)が無い札の馬の主と同じ量。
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
    return {"count_from": cfg["count_from"], "n_report": cfg["n_report"], "months": dict(sorted(months.items())), "total": tot,
            "unknown_share": round(tot["unknown"] / tot["pop13"], 4) if tot["pop13"] else None}


def _results(rids: list[str], db: Path) -> tuple[set, dict, dict]:
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = ",".join("?" * len(rids))
        have = {r[0] for r in conn.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q})", rids)}
        fin = {(rid, int(n)): (f, o) for rid, n, f, o in conn.execute(
            f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", rids)}
        pays: dict = {}
        for rid, bt, c, y in conn.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                          "AND bet_type IN ('単勝','複勝')", rids):
            if str(c).strip().isdigit():
                pays[(rid, bt, int(c))] = pays.get((rid, bt, int(c)), 0) + (y or 0)
    finally:
        conn.close()
    return have, fin, pays


def with_results(hs: list[dict], db: Path) -> list[dict]:
    """結果のあるレースの馬に着順・払戻を付ける。取消・除外(着順も単勝も無い)は数えない、競走中止は外れ。"""
    rids = sorted({h["race_id"] for h in hs})
    if not rids or not db.exists():
        return []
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
    return out


def members(h: dict, g: str) -> bool:
    return {"坂路だけ": h["kind"] == "坂路だけ", "ウッドだけ": h["kind"] == "ウッドだけ", "札(合わせて)": h["kind"] in stk.KINDS,
            "両方": h["kind"] == "両方", "記録なし": h["kind"] == "記録なし", "人気1〜3の全体": True,
            "札(既存の消しなし)": h["kind"] in stk.KINDS and not h["other"]}[g]


def tables(rs: list[dict], cfg: dict) -> dict:
    """群ごとの量と、主・副の区間(開催日のまとまりのブートストラップ)。"""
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

    def q95(v: np.ndarray) -> list:
        v = v[np.isfinite(v)]
        return [round(float(x), 2) for x in np.percentile(v, [2.5, 97.5])] if v.size else [None, None]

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
    ci = q95(main)
    out["main"] = {"name": "札(合わせて)の 3着内率 − 見込み(pt)", "pt": out["groups"]["札(合わせて)"]["exp_diff"], "ci": ci,
                   "reading": ("判断せず" if ci[0] is None else "残す" if ci[1] < 0 else "外す" if ci[0] > 0 else "判断せず")}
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


def report(base: Path = BASE, cfg: dict | None = None, db: Path = DB, logs: Path = LOGS, now=lambda: datetime.now(JST)) -> dict:
    """結果つきの札の馬が n_report に届いたときの 1 回だけ表を作り、実行を記録する。届かなければ頭数だけ。"""
    cfg = cfg or stk.load_config()
    runs_p = base / "report_runs.jsonl"
    done = read_jsonl(runs_p)
    hs, unknown = horses(last_rows(base, cfg), cfg)
    rs = with_results(hs, db)
    n_show = sum(1 for h in rs if h["kind"] in stk.KINDS)
    if done:
        return {"ran": False, "why": "もう 1 回作った", "show_with_results": n_show, "runs": done}
    if now().date().isoformat() > str(cfg["deadline"]):
        return {"ran": False, "why": f"期限 {cfg['deadline']} を過ぎた(棚卸しで件数だけ)", "show_with_results": n_show}
    if n_show < int(cfg["n_report"]):
        return {"ran": False, "why": f"札の馬 {n_show} 頭 < {cfg['n_report']}", "show_with_results": n_show}
    out = {"at": now().isoformat(timespec="seconds"), "show_with_results": n_show, "unknown_pop13": unknown, "config_sha": cfg["_sha256"],
           "records": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in record_files(base)},
           **tables(rs, cfg),
           "note": "時点は各レースの最後の発走前の記録。見込みは同じ行の人気 1〜3 の札の無い馬(両方・記録なし)の人気の順位ごとの 3着内率。"
                   "配当は確定。検定ではない(phase252 設計 1.3)"}
    logs.mkdir(parents=True, exist_ok=True)
    name = f"report_{cfg['n_report']}.json"
    (logs / name).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    base.mkdir(parents=True, exist_ok=True)
    with runs_p.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": out["at"], "show_with_results": n_show, "file": f"reports/phase252_logs/{name}",
                            "reading": out["main"]["reading"]}, ensure_ascii=False) + "\n")
    return {"ran": True, **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase252 調教が坂路だけ・ウッドだけの札の前向きの表")
    ap.add_argument("cmd", choices=("counts", "report"))
    a = ap.parse_args(argv)
    res = counts() if a.cmd == "counts" else report()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
