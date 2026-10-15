"""UI 仕様 v1 5.4 の印の買い目と回収率・的中率(reports/phase62_site_ui_spec_v1_design.md 2章)。表示・集計だけ。

- 指数順位 = A1 の 3着内率の高い順(サイトの印 ◎○▲△☆ と同じ)。予想・判定・モデルは変えない(記録の値を読むだけ)。
- 買い目は1点100円。同順位・頭数不足・返還などは推測で補わず、集計から外して状態ごとに数える。
- 中央を数える。地方も同じ規則で参考として数える(phase74 で phase51 12章 中2 を変更。site_nar.stats_record、中央と合計しない)。

手計算との照合用: python scripts/site_stats.py <race_id> [--source batch|shown]  (keiba.db を読み取りだけで開く)
"""

from __future__ import annotations

import json
import sys
from itertools import combinations, permutations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.payouts import combination_key  # noqa: E402

UNIT = 100
TYPES = ("単勝", "複勝", "馬連", "3連複", "3連単")
BASIC = ("単勝", "複勝", "馬連")  # 総合(基本)に入れる券種
TOTAL = "総合"
# 券種ごとに要る順位の数と、同じ値だとそのレースを外す境目(b と b+1 位。役割の違う馬の境目だけ)
NEED = {"単勝": 2, "複勝": 1, ("馬連", "jra"): 5, ("馬連", "nar"): 4, "3連複": 5, "3連単": 4}
BOUNDS = {"単勝": (2,), "複勝": (1,), ("馬連", "jra"): (2, 5), ("馬連", "nar"): (1, 4), "3連複": (1, 5), "3連単": (2, 4)}
# 集計から外す状態(判定の順)。「対象」だけを数える
EXCLUDED = ("指数を確認できない", "組めない", "同順位", "結果待ち", "結果未取得", "払戻の行なし", "照合できない", "◎取消", "返還")
OK = "対象"


def _key(bet_type: str, region: str):
    return (bet_type, region) if bet_type == "馬連" else bet_type


def ranked(probs: dict) -> list[str]:
    """3着内率の高い順(サイトの印と同じ並び。None は後ろ)。"""
    return sorted(probs, key=lambda k: -(probs[k].get("top3") if probs[k].get("top3") is not None else -1.0))


def make_bets(probs: dict, bet_type: str, region: str = "jra") -> tuple[str, list[tuple[str, ...]]]:
    """(状態, 買い目)。状態は OK / 指数を確認できない / 組めない / 同順位。買い目は馬キーの組(3連単は着順どおり)。"""
    r = ranked(probs)
    need = NEED[_key(bet_type, region)]
    if len(r) < need:
        return "組めない", []
    vals = [probs[k].get("top3") for k in r]
    if any(v is None for v in vals):  # 値の無い馬の順位は決められない(後ろに回して暗黙に決めない)
        return "指数を確認できない", []
    for b in BOUNDS[_key(bet_type, region)]:
        if b < len(vals) and vals[b - 1] == vals[b]:
            return "同順位", []
    if bet_type == "単勝":
        bets = [(r[0],), (r[1],)]
    elif bet_type == "複勝":
        bets = [(r[0],)]
    elif bet_type == "馬連" and region == "nar":
        bets = [(r[0], x) for x in r[1:4]]
    elif bet_type == "馬連":
        bets = [(r[0], r[1])] + [(a, x) for a in r[:2] for x in r[2:5]]
    elif bet_type == "3連複":
        bets = [(r[0],) + c for c in combinations(r[1:5], 2)]
    elif bet_type == "3連単":
        bets = list(permutations((r[0], r[1], r[2]))) + list(permutations((r[0], r[1], r[3])))
    else:
        raise ValueError(bet_type)
    return OK, bets


def evaluate(probs: dict, bet_type: str, lookup, done: bool, pending: bool, pay_keys: dict, region: str = "jra") -> dict:
    """1レース・1券種の判定。lookup(馬キー) → {"num": 馬番, "scratched": bool} または None(entries に無い)。
    done = 結果がある、pending = 結果が無く開催日が今日以後(結果待ち)。pay_keys = {(券種, 組番): 払戻}。"""
    status, bets = make_bets(probs, bet_type, region)
    out = {"status": status, "points": len(bets), "stake": len(bets) * UNIT, "payout": 0, "hit": False, "bets": []}
    if status != OK:
        return out
    if not done:
        out["status"] = "結果待ち" if pending else "結果未取得"
        return out
    if not any(bt == bet_type for bt, _ in pay_keys):
        out["status"] = "払戻の行なし"
        return out
    horses = {h for b in bets for h in b}
    ent = {h: lookup(h) for h in horses}
    if any(v is None or not v.get("num") for v in ent.values()):
        out["status"] = "照合できない"
        return out
    if ent[ranked(probs)[0]]["scratched"]:
        out["status"] = "◎取消"
        return out
    if any(v["scratched"] for v in ent.values()):
        out["status"] = "返還"  # 一部返還もその券種をまるごと外す(仕様 5.3 の別途定義の前)
        return out
    for b in bets:
        nums = [int(ent[h]["num"]) for h in b]
        yen = pay_keys.get((bet_type, combination_key(nums, bet_type)), 0) or 0
        out["bets"].append({"horses": b, "nums": nums, "payout": yen})
        out["payout"] += yen
    out["hit"] = out["payout"] > 0
    return out


def race_record(probs: dict, lookup, done: bool, pending: bool, pay_keys: dict, region: str = "jra") -> dict:
    """1レースの全券種の判定。"""
    return {bt: evaluate(probs, bt, lookup, done, pending, pay_keys, region) for bt in TYPES}


def _new():
    return {"races": 0, "points": 0, "stake": 0, "payout": 0, "hits": 0, "excluded": {}}


def aggregate(records: list[dict]) -> dict:
    """券種ごと・総合の合計。records は race_record の結果(を "types" に持つ dict)。
    総合 = 単勝・複勝・馬連の3つとも「対象」のレースだけで、払戻と購入想定額を合算する(券種の回収率を平均しない)。
    的中 = 払戻のある組が1つ以上(総合は3券種のどれか)。回収率 = 払戻 ÷ 購入想定額、的中率 = 的中レース ÷ 対象レース。"""
    agg = {bt: _new() for bt in (*TYPES, TOTAL)}
    for rec in records:
        t = rec["types"]
        for bt in TYPES:
            a, x = agg[bt], t[bt]
            if x["status"] == OK:
                a["races"] += 1
                a["points"] += x["points"]
                a["stake"] += x["stake"]
                a["payout"] += x["payout"]
                a["hits"] += int(x["hit"])
            else:
                a["excluded"][x["status"]] = a["excluded"].get(x["status"], 0) + 1
        a = agg[TOTAL]
        bad = [t[bt]["status"] for bt in BASIC if t[bt]["status"] != OK]
        if bad:
            first = min(bad, key=EXCLUDED.index)  # 外した理由は判定の順で最初のもの
            a["excluded"][first] = a["excluded"].get(first, 0) + 1
            continue
        a["races"] += 1
        a["points"] += sum(t[bt]["points"] for bt in BASIC)
        a["stake"] += sum(t[bt]["stake"] for bt in BASIC)
        a["payout"] += sum(t[bt]["payout"] for bt in BASIC)
        a["hits"] += int(any(t[bt]["hit"] for bt in BASIC))
    for a in agg.values():
        a["roi"] = a["payout"] / a["stake"] if a["stake"] else None
        a["hit_rate"] = a["hits"] / a["races"] if a["races"] else None
    return agg


# ---- 手計算との照合用(keiba.db を読み取りだけ) --------------------------------------------------------


def main(argv: list[str]) -> int:
    import argparse
    import sqlite3

    ap = argparse.ArgumentParser(description="5.4 の印の買い目・購入想定額・払戻・判定を1レース分出す(手計算との照合用)")
    ap.add_argument("race_id")
    ap.add_argument("--source", choices=("batch", "shown"), default="batch", help="batch = 一括の予想 / shown = 表示した予想(発走前)")
    ap.add_argument("--db", default=str(ROOT / "keiba.db"))
    a = ap.parse_args(argv)
    sys.path.insert(0, str(ROOT / "scripts"))
    from keiba_ai.tracking import select_predictions

    import build_site
    conn = sqlite3.connect(f"file:{Path(a.db).as_posix()}?mode=ro", uri=True)
    if a.source == "batch":
        p = next((r for r in select_predictions(conn, "a1:general", None, "batch") if r["race_id"] == a.race_id), None)
    else:
        pre = next((r for r in select_predictions(conn, "a1:general", None, "pre_race") if r["race_id"] == a.race_id), None)
        auto = next((r for r in select_predictions(conn, "a1:general", None, "auto") if r["race_id"] == a.race_id), None)
        p = build_site.pick_shown(pre, auto, None)[0]
    if p is None:
        print("予想の記録なし")
        return 1
    probs = json.loads(p["probs_json"])
    res = build_site.results(conn, a.race_id)

    def lookup(k):
        v = build_site.finish_of(res, k, probs.get(k, {}).get("name"))
        return {"num": v["num"], "scratched": v["scratched"]} if v else None
    print(f"予想: {p['predicted_at']}({p['pre_race_flag']})判定 {p['verdict']} / 結果 {'あり' if res['done'] else 'なし'}")
    for i, k in enumerate(ranked(probs)[:5]):
        v = lookup(k)
        print(f"  {'◎○▲△☆'[i]} {(v or {}).get('num') or '?'}番 {probs[k]['name']} 3着内率 {probs[k]['top3']}")
    from datetime import datetime

    pending = (p["race_date"] or "") >= datetime.now(build_site.JST).date().isoformat()
    rec = race_record(probs, lookup, res["done"], pending, res["pay_keys"])
    for bt in TYPES:
        x = rec[bt]
        print(f"{bt}: {x['status']} {x['points']}点 購入想定額 {x['stake']}円 払戻 {x['payout']}円")
        for b in x["bets"]:
            print(f"    {'-'.join(map(str, b['nums']))}: {b['payout']}円")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
