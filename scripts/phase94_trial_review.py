"""phase94 5 章: 地方の買い目A の馬単の規則のお試し(10/24〜10/28)の見直しの材料(10/29)。読み取りのみ・ネットワークなし。

- 記録した地方の予想(keiba_nar.db の nar_predictions、発走前の行だけ)から、判定・買い目A をサイトと同じ部品で作り直す。
  同じレースを「馬単の規則あり」「馬単の規則なし(exacta を止める)」の 2 通りで評価し、期間ごと(お試しの前 / お試し / その後)に、
  規則ごとの件数・見込み・実際・差・回収率(参考)と、馬単の見込みの帯(設計 1 章の表)を出す。
- 判定(買い・見送り)・確率・記録した予想は変えない。評価の α は使わない(運用の判断の材料。研究の判定ではない)。
- 使い方: python scripts/phase94_trial_review.py --counts(件数だけ)/ --run → reports/phase94_logs/trial_review.json(あれば止まる)
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import nar_display as nd  # noqa: E402

OUT = ROOT / "reports" / "phase94_logs" / "trial_review.json"
TRIAL = ("2026-10-24", "2026-10-28")
BANDS = ((0, .10, "<10%"), (.10, .15, "10-15%"), (.15, .20, "15-20%"), (.20, .25, "20-25%"), (.25, 1.01, "25%+"))
SETTINGS = {"with_exacta": (), "without_exacta": ("exacta",)}


def period_of(d: str) -> str:
    if d < TRIAL[0]:
        return "before"
    if d <= TRIAL[1]:
        return "trial"
    return "after"


def evaluate_with(row: dict, disabled: tuple[str, ...]) -> dict | None:
    """サイトの判定(nd.evaluate)を、お試しの設定ファイルの代わりに disabled で評価する。"""
    orig = nd.load_plan_trial
    nd.load_plan_trial = lambda race_date, path=None: disabled
    try:
        return nd.evaluate(row)
    finally:
        nd.load_plan_trial = orig


def records(nar_db: Path, today: str) -> list[dict]:
    import build_site as bs
    import site_nar as sn

    rows, conn = sn._load(nar_db)
    out = []
    for r in rows:
        if r["status"] not in ("ok", "ok_stale") or r.get("post_hoc"):
            continue
        res = sn.race_result(conn, r["race_id"], r["race_date"], today)
        done = bool(res and not res["cancelled"] and res.get("full"))
        rec = {"race_id": r["race_id"], "date": r["race_date"], "period": period_of(r["race_date"]), "done": done}
        for name, dis in SETTINGS.items():
            jd = evaluate_with(r, dis)
            if jd is None:
                rec[name] = None
                continue
            jb = sn.judged_bets(jd, res) if done else []
            rec[name] = {"verdict": jd["verdict"], "rule": jd.get("rule_key"), "hit_p": jd.get("hit_probability"),
                         "status": bs.plan_status(jb, done, False), "points": len(jd.get("bets") or []),
                         "yen": sum((b.get("yen") or 0) for b in jb if b.get("hit")),
                         "bets": [(b["type"], tuple(b["nums"])) for b in jd.get("bets") or []]}
        out.append(rec)
    if conn is not None:
        conn.close()
    return out


def table(recs: list[dict], name: str, key) -> dict:
    """key(rec の設定の辞書 → 行の名前)ごとの 件数・見込み・実際・差・回収率。判定できたレース(hit/miss)だけ。"""
    acc: dict = defaultdict(lambda: [0, 0, 0.0, 0, 0])
    for r in recs:
        p = r.get(name)
        if not p or p["status"] not in ("hit", "miss") or p["hit_p"] is None:
            continue
        k = key(p)
        if k is None:
            continue
        a = acc[k]
        a[0] += 1
        a[1] += p["status"] == "hit"
        a[2] += p["hit_p"]
        a[3] += p["points"]
        a[4] += p["yen"]
    return {k: {"n": n, "hit": h, "expected": sp / n, "actual": h / n, "diff_pt": (h / n - sp / n) * 100,
                "roi": (yen / (pts * 100)) if pts else None} for k, (n, h, sp, pts, yen) in sorted(acc.items())}


def band_of(p: dict) -> str | None:
    if p["rule"] != "exacta":
        return None
    return next((lab for lo, hi, lab in BANDS if lo <= p["hit_p"] < hi), None)


def summarize(recs: list[dict]) -> dict:
    out = {}
    for period in ("before", "trial", "after", "all"):
        rs = recs if period == "all" else [r for r in recs if r["period"] == period]
        if not rs:
            continue
        o = {"races": len(rs), "done": sum(r["done"] for r in rs), "dates": sorted({r["date"] for r in rs})}
        for name in SETTINGS:
            o[name] = {"by_rule": table(rs, name, lambda p: p["rule"] or "none"),
                       "by_verdict": table(rs, name, lambda p: p["verdict"]),
                       "exacta_band": table(rs, name, band_of)}
        moved = [r for r in rs if r["with_exacta"] and r["without_exacta"]
                 and r["with_exacta"]["rule"] == "exacta"]
        cnt: dict = defaultdict(int)
        for r in moved:
            cnt[r["without_exacta"]["rule"] or "none"] += 1
        o["moved_from_exacta"] = {"races": len(moved), "to_rule": dict(sorted(cnt.items())),
                                  "verdict_changed": sum(r["with_exacta"]["verdict"] != r["without_exacta"]["verdict"] for r in moved)}
        # 馬単 → 馬連に移ったレースだけの、2 通りの的中・払戻の対比(同じレース)
        o["moved_from_exacta"]["paired"] = {name: table(moved, name, lambda p: "moved") for name in SETTINGS}
        out[period] = o
    return out


def counts(recs: list[dict]) -> dict:
    out = {}
    for period in ("before", "trial", "after"):
        rs = [r for r in recs if r["period"] == period]
        out[period] = {"races": len(rs), "done": sum(r["done"] for r in rs), "dates": sorted({r["date"] for r in rs}),
                       "exacta_rule_with": sum(1 for r in rs if r["with_exacta"] and r["with_exacta"]["rule"] == "exacta"),
                       "verdict_changed": sum(1 for r in rs if r["with_exacta"] and r["without_exacta"]
                                              and r["with_exacta"]["verdict"] != r["without_exacta"]["verdict"])}
    return out


def fmt(t: dict) -> str:
    lines = ["| 行 | レース | 見込み | 実際 | 差 | 回収率(参考) |", "|---|---|---|---|---|---|"]
    for k, v in t.items():
        roi = f"{v['roi'] * 100:.1f}%" if v["roi"] is not None else "—"
        lines.append(f"| {k} | {v['n']} | {v['expected'] * 100:.1f}% | {v['actual'] * 100:.1f}% | {v['diff_pt']:+.1f}pt | {roi} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", action="store_true", help="期間ごとの件数だけ(見込み・実際は出さない)")
    ap.add_argument("--run", action="store_true", help="見直しの材料を出す(1 回。出力があれば止まる)")
    ap.add_argument("--db", type=Path, default=ROOT / "keiba_nar.db")
    ap.add_argument("--today", default=date.today().isoformat())
    a = ap.parse_args()
    recs = records(a.db, a.today)
    if a.counts or not a.run:
        print(json.dumps(counts(recs), ensure_ascii=False, indent=1))
        return
    if OUT.exists():
        sys.exit(f"{OUT} があります。1 回だけの出力なので止めます")
    summ = summarize(recs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"today": a.today, "trial": TRIAL, "summary": summ}, ensure_ascii=False, indent=1), encoding="utf-8")
    for period, o in summ.items():
        print(f"\n## {period}: {o['races']}R(結果あり {o['done']})、{o['dates'][0]}〜{o['dates'][-1]}")
        for name in SETTINGS:
            print(f"\n### {name} 規則ごと\n{fmt(o[name]['by_rule'])}")
            if o[name]["exacta_band"]:
                print(f"\n### {name} 馬単の見込みの帯\n{fmt(o[name]['exacta_band'])}")
        m = o["moved_from_exacta"]
        print(f"\n### 馬単の規則だったレース {m['races']}R → 止めたときの規則 {m['to_rule']}、判定の変化 {m['verdict_changed']}")
        for name in SETTINGS:
            print(f"{name}: {fmt(m['paired'][name])}")
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()
