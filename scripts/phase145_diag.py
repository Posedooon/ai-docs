"""phase145: 結果を使わない診断(中央)。表示した発走前の予想の発売中オッズから、◎の人気の分布、固定ルールの買い目の馬で
20 倍以上の割合、判定ごとの件数を数える。結果・払戻は読まない(A1 の確認の途中見にならない)。

- 予想 = サイトと同じ選び方(build_site.pick_shown: 発走前の手・自動の最新)。発売中オッズ(odds_json)の無い予想は数えない。
- 印 = site_stats.ranked(3着内率の順)。買い目 = site_stats.make_bets(UI 仕様 5.4 の固定ルール)。人気 = results_rules.popularity。
- 地方は予想の記録にオッズが無いので数えない(成績ページの週ごとの表の物差しの列で比べる)。

使い方: uv run python scripts/phase145_diag.py [--since 2026-10-03] [--out reports/phase145_logs/diag.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import site_market  # noqa: E402
import site_stats  # noqa: E402
from keiba_ai.results_rules import popularity  # noqa: E402
from keiba_ai.tracking import select_predictions  # noqa: E402

LONG = 20.0  # 「20 倍以上」(roi_issues 2章: 単勝 20 倍以上の市場の回収率 65.8%)


def diag_rows(preds: list[dict]) -> dict:
    """preds = [{race_id, probs, odds, verdict, grade}]。発売中オッズのある予想だけを渡す。"""
    top_band, verdicts, grades = Counter(), Counter(), Counter()
    legs = {bt: Counter() for bt in ("単勝", "複勝", "馬連")}  # 点数・20 倍以上の馬を含む点数
    for p in preds:
        probs, odds = p["probs"], p["odds"]
        pop = popularity(odds)
        name_of = {k: v.get("name") for k, v in probs.items()}
        r = site_stats.ranked(probs)
        if r:
            top_band[site_market.band(pop.get(name_of[r[0]])) or "不明"] += 1
        verdicts[p.get("verdict") or "不明"] += 1
        if p.get("verdict") in ("買い", "少額"):
            grades[p.get("grade") or "不明"] += 1
        for bt in legs:
            st, bets = site_stats.make_bets(probs, bt, "jra")
            if st != site_stats.OK:
                continue
            for b in bets:
                legs[bt]["points"] += 1
                o = [odds.get(name_of[h]) for h in b]
                if any(x is None for x in o):
                    legs[bt]["no_odds"] += 1
                elif any(x >= LONG for x in o):
                    legs[bt]["long"] += 1
    n = sum(top_band.values())
    return {"races": len(preds),
            "top_popularity_band": {b: {"n": top_band[b], "share": round(top_band[b] / n, 4) if n else None}
                                    for b in ("1", "2", "3", "4-5", "6-9", "10+", "不明") if top_band[b]},
            "verdict": dict(verdicts), "grade_of_buy": dict(grades),
            "bets_with_20x_or_more": {bt: {"points": c["points"], "long": c["long"], "no_odds": c["no_odds"],
                                            "share_long": round(c["long"] / c["points"], 4) if c["points"] else None}
                                       for bt, c in legs.items()}}


def load(db: Path, since: str) -> list[dict]:
    import build_site
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=5)
    pre = {r["race_id"]: r for r in select_predictions(conn, "a1:general", since, "pre_race")}
    auto = {r["race_id"]: r for r in select_predictions(conn, "a1:general", since, "auto")}
    conn.close()
    out = []
    for rid in sorted(set(pre) | set(auto)):
        p, _src = build_site.pick_shown(pre.get(rid), auto.get(rid), None)
        if p is None or not p["odds_json"] or not p["probs_json"]:
            continue
        odds = {k: v for k, v in json.loads(p["odds_json"]).items() if isinstance(v, (int, float)) and v > 0}
        if not odds:
            continue
        out.append({"race_id": rid, "race_date": p["race_date"], "probs": json.loads(p["probs_json"]), "odds": odds,
                    "verdict": p["verdict"], "grade": p["grade"]})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase145 結果を使わない診断(中央)")
    ap.add_argument("--db", default=str(ROOT / "keiba.db"))
    ap.add_argument("--since", default="2026-10-03")
    ap.add_argument("--out", default=str(ROOT / "reports" / "phase145_logs" / "diag.json"))
    a = ap.parse_args(argv)
    preds = load(Path(a.db), a.since)
    res = {"phase": "phase145", "made_at": datetime.now().isoformat(timespec="seconds"), "since": a.since,
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "race_dates": [min((p["race_date"] or "" for p in preds), default=None), max((p["race_date"] or "" for p in preds), default=None)],
           "note": "結果・払戻は読んでいない。人気は予想の時点の発売中オッズ", **diag_rows(preds)}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k not in ("script_sha256",)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
