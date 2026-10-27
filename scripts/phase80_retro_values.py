"""phase80 1.3: 地方の買い・見送りの判断の遡及評価の値(設計 1.1 の定義で固定)。1 回だけ。

- 対象: 1.2 の件数と同じ期間(2026-10-11〜2026-10-21、478R)。サイトと同じ行(site_nar._load)と判定(site_nar.judgement、発走後に作った行は除く)。
- 当たり = 当時保存された買い目A のどれか 1 点が的中(build_site.plan_status と同じ)。全点返還(refund)・照合できない(unknown)・結果なしは分母から外して数を出す。
- 指標: (1) 買いで外した率、(2) 見送りで当たっていた率、(3) 回避成功率 = 1 − (2)。区分: 判定のランク(S〜C、見送り = D)、買い目の規則(rule_key)。回収率は別の欄(混ぜない)。
- 使い方: uv run python scripts/phase80_retro_values.py [--counts] → reports/phase80_logs/retro_values.json(あれば止まる)
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "reports" / "phase80_logs" / "retro_values.json"
PERIOD = ("2026-10-11", "2026-10-21")
COUNTS_EXPECTED = {"買い": 299, "見送り": 179}  # 1.2(retro_counts.json、2026-10-22)


def wilson(h: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = h / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - w, c + w)


def records(nar_db: Path, today: str) -> list[dict]:
    import build_site as bs
    import site_nar as sn

    rows, conn = sn._load(nar_db)
    out = []
    for r in rows:
        if not (PERIOD[0] <= r["race_date"] <= PERIOD[1]):
            continue
        if r["status"] not in ("ok", "ok_stale"):
            continue
        jd = sn.judgement(r)
        if jd is None:
            continue
        res = sn.race_result(conn, r["race_id"], r["race_date"], today)
        done = bool(res and not res["cancelled"] and res.get("full"))
        jb = sn.judged_bets(jd, res) if done else []
        v = jd["verdict"]
        out.append({"race_id": r["race_id"], "date": r["race_date"], "group": "見送り" if v == "見送り" else "買い",
                    "verdict": v, "grade": bs.grade_key(v, jd.get("grade")), "rule": jd.get("rule_key") or "none",
                    "status": bs.plan_status(jb, done, False), "points": len(jd.get("bets") or []),
                    "yen": sum((b.get("yen") or 0) for b in jb if b.get("hit"))})
    if conn is not None:
        conn.close()
    return out


def counts(recs: list[dict]) -> dict:
    c: dict = defaultdict(int)
    for r in recs:
        c[r["group"]] += 1
    return {"races": len(recs), "by_group": dict(c), "dates": sorted({r["date"] for r in recs}),
            "matches_1_2": all(c.get(k) == v for k, v in COUNTS_EXPECTED.items())}


def cell(rs: list[dict], group: str) -> dict:
    judged = [r for r in rs if r["status"] in ("hit", "miss")]
    n, hit = len(judged), sum(r["status"] == "hit" for r in judged)
    excl = defaultdict(int)
    for r in rs:
        if r["status"] not in ("hit", "miss"):
            excl[r["status"]] += 1
    out = {"races": len(rs), "judged": n, "hit": hit, "excluded": dict(excl)}
    if n:
        if group == "買い":
            out["miss_rate"] = (n - hit) / n
            out["miss_rate_ci95"] = wilson(n - hit, n)
        else:
            out["hit_rate"] = hit / n
            out["hit_rate_ci95"] = wilson(hit, n)
            out["avoid_success"] = 1 - hit / n
    pts = sum(r["points"] for r in judged)
    out["roi_ref"] = (sum(r["yen"] for r in judged) / (pts * 100)) if pts else None
    return out


def summarize(recs: list[dict]) -> dict:
    out = {}
    for group in ("買い", "見送り"):
        rs = [r for r in recs if r["group"] == group]
        o = {"all": cell(rs, group), "by_grade": {}, "by_rule": {}}
        for g in sorted({r["grade"] for r in rs}):
            o["by_grade"][g] = cell([r for r in rs if r["grade"] == g], group)
        for k in sorted({r["rule"] for r in rs}):
            o["by_rule"][k] = cell([r for r in rs if r["rule"] == k], group)
        out[group] = o
    return out


def pct(x) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def fmt(name: str, o: dict, group: str) -> str:
    key = "miss_rate" if group == "買い" else "hit_rate"
    lab = "外した率" if group == "買い" else "当たっていた率"
    ci = o.get(f"{key}_ci95")
    cis = f"{pct(ci[0])}〜{pct(ci[1])}" if ci else "—"
    return f"| {name} | {o['races']} | {o['judged']} | {o['hit']} | {pct(o.get(key))} | {cis} | {pct(o.get('roi_ref'))} |"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", action="store_true", help="件数だけ(結果は読むが値は出さない)")
    ap.add_argument("--db", type=Path, default=ROOT / "keiba_nar.db")
    ap.add_argument("--today", default=date.today().isoformat())
    a = ap.parse_args()
    recs = records(a.db, a.today)
    c = counts(recs)
    if a.counts:
        print(json.dumps(c, ensure_ascii=False, indent=1))
        return
    if OUT.exists():
        sys.exit(f"{OUT} があります。1 回だけの出力なので止めます")
    if not c["matches_1_2"]:
        sys.exit(f"1.2 の件数と合いません: {c['by_group']}(期待 {COUNTS_EXPECTED})")
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    summ = summarize(recs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"commit": head, "today": a.today, "period": PERIOD, "counts": c, "summary": summ},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    for group, o in summ.items():
        lab = "外した率" if group == "買い" else "当たっていた率"
        print(f"\n## {group}({o['all']['races']}R、判定できた {o['all']['judged']})\n")
        print(f"| 行 | レース | 判定できた | 当たり | {lab} | 95% 区間 | 回収率(参考) |\n|---|---|---|---|---|---|---|")
        print(fmt("全体", o["all"], group))
        for g, v in o["by_grade"].items():
            print(fmt(f"判定 {g}", v, group))
        for k, v in o["by_rule"].items():
            print(fmt(f"規則 {k}", v, group))
        print(f"\n除外: {o['all']['excluded']}")
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()
