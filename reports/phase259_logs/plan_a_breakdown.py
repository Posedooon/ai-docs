"""phase259 の続き: 打ち切りの時点の記述に出た「買い目 A の払戻 ÷ 買った点数」(A1 85.2%・v2 101.2%)の内訳(記述)。

- 読むだけ(keiba.db は mode=ro)。期間・レース・予想の行は打ち切りの評価(confirm_report --early-stop)と同じ。
  使う行の一覧の sha256 と、合計(レース数・払戻 ÷ 点数・的中率)が early_stop_a1.md と一致しなければ止まる。
- 出す物(実行の前に固定): 合計 / 券種ごと / 払戻の大きいレース上位 5 / 一番大きい 1・3 レースを除いた値 /
  レース単位と開催日ブロックの入れ替えの 95% 区間 / 月・週ごと / 判定ごと / 同じレースを人気順で同じ形に買った値(対照)。
- 判定ではない。検定の根拠に使わない(修正 3)。

使い方: uv run python reports/phase259_logs/plan_a_breakdown.py  → reports/phase259_logs/plan_a_breakdown.md
"""
from __future__ import annotations

import json
import random
import sqlite3
import statistics
import sys
from datetime import date
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import confirm_report as cr  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.tracking import _honmei, evaluate_predictions, select_predictions  # noqa: E402

OUT = Path(__file__).with_name("plan_a_breakdown.md")
EXPECT = {"a1:general": ("e5ceecf8b23cc631", 384, "85.2%", "34.6%"), "v2": ("ead276bc703edec7", 384, "101.2%", "35.2%")}
N_BOOT = 10000


def collect(conn, kind: str) -> list[dict]:
    """evaluate_predictions と同じ選び方・同じ除外で、レースごとの買い目 A の点数と払戻を並べる。"""
    out = []
    for p in select_predictions(conn, kind, cr.CONFIRM_FROM, "batch"):
        entries = conn.execute("SELECT horse_id, horse_number, finish_position, win_odds FROM entries WHERE race_id=?",
                               (p["race_id"],)).fetchall()
        payouts = {(b, c): y for b, c, y in conn.execute(
            "SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (p["race_id"],))}
        if not entries or not payouts:
            continue
        by_key = {(e[0] or str(e[1])): e for e in entries}
        num = {k: e[1] for k, e in by_key.items()}
        probs = json.loads(p["probs_json"])
        if not probs:
            continue
        he = by_key.get(_honmei(probs))
        if he is None or (he[2] is None and not he[3]):
            continue
        rec = {"race_id": p["race_id"], "date": p["race_date"], "verdict": p["verdict"] or "不明", "points": 0, "pay": 0.0,
               "types": {}, "rule": None, "shape": None, "ctrl_points": 0, "ctrl_pay": 0.0}
        if p["plan_json"]:
            plan = json.loads(p["plan_json"])
            rec["rule"] = plan.get("rule")
            bets = plan["bets"]
            for b in bets:
                t = rec["types"].setdefault(b["type"], {"points": 0, "pay": 0.0, "hits": 0})
                t["points"] += 1
                if all(h in num for h in b["horses"]):
                    y = payouts.get((b["type"], combination_key([num[h] for h in b["horses"]], b["type"])), 0) / 100.0
                    t["pay"] += y
                    t["hits"] += int(y > 0)
                    rec["pay"] += y
            rec["points"] = len(bets)
            # 対照: 1 つの券種(3連複 か ワイド)で 1 頭が全部の点に入る形(軸 1 頭 + 相手 k 頭)なら、同じ形を確定の単勝の人気順で買う
            kinds = {b["type"] for b in bets}
            if len(bets) > 1 and len(kinds) == 1 and kinds <= {"3連複", "ワイド"}:
                bt = bets[0]["type"]
                common = set(bets[0]["horses"]).intersection(*[set(b["horses"]) for b in bets[1:]])
                k = len({h for b in bets for h in b["horses"]}) - 1
                size = 2 if bt == "3連複" else 1  # 軸の他に 1 点に入る相手の頭数
                n_expected = k * (k - 1) // 2 if size == 2 else k
                if len(common) == 1 and len(bets) == n_expected:
                    rec["shape"] = f"{bt} 軸1頭+相手{k}頭"
                    runners = sorted((e for e in entries if e[3]), key=lambda e: (e[3], e[1] or 99))
                    if len(runners) >= k + 1:
                        axis, partners = runners[0][1], [e[1] for e in runners[1:k + 1]]
                        for combo in combinations(partners, size):
                            rec["ctrl_points"] += 1
                            rec["ctrl_pay"] += payouts.get((bt, combination_key([axis, *combo], bt)), 0) / 100.0
        out.append(rec)
    return out


def roi(recs, key_p="points", key_y="pay"):
    pts = sum(r[key_p] for r in recs)
    return (sum(r[key_y] for r in recs) / pts) if pts else None


def pct(x):
    return "確認できない" if x is None else f"{x:.1%}"


def boot(recs, seed=0):
    rng = random.Random(seed)
    n = len(recs)
    vals = []
    for _ in range(N_BOOT):
        s = [recs[rng.randrange(n)] for _ in range(n)]
        v = roi(s)
        if v is not None:
            vals.append(v)
    vals.sort()
    by_day: dict[str, list] = {}
    for r in recs:
        by_day.setdefault(r["date"], []).append(r)
    days = list(by_day.values())
    dvals = []
    for _ in range(N_BOOT):
        s = [r for _ in range(len(days)) for r in days[rng.randrange(len(days))]]
        v = roi(s)
        if v is not None:
            dvals.append(v)
    dvals.sort()
    q = lambda xs: (xs[int(0.025 * len(xs))], xs[int(0.975 * len(xs)) - 1])  # noqa: E731
    return q(vals), q(dvals)


def race_label(conn, r) -> str:
    row = conn.execute("SELECT track_name, race_number, race_name, head_count FROM races WHERE race_id=?", (r["race_id"],)).fetchone()
    ents = conn.execute("SELECT horse_number, finish_position, win_odds FROM entries WHERE race_id=?", (r["race_id"],)).fetchall()
    order = sorted((e for e in ents if e[2]), key=lambda e: (e[2], e[0] or 99))
    pop = {e[0]: i + 1 for i, e in enumerate(order)}
    top3 = sorted((e for e in ents if e[1] in (1, 2, 3)), key=lambda e: e[1])
    pops = "-".join(str(pop.get(e[0], "?")) for e in top3)
    name = (row[2] or "") if row else ""
    name = f"{name}[{r['race_id']}]"  # races の場名・レース番号は空の行があるので race_id を添える
    return f"{r['date']} {name}(1〜3 着の人気 {pops})"


def block(conn, kind: str, label: str) -> list[str]:
    recs = collect(conn, kind)
    ev = evaluate_predictions(conn, kind, cr.CONFIRM_FROM, source="batch")
    sha, n_exp, roi_exp, hit_exp = EXPECT[kind]
    planned = [r for r in recs if r["points"]]
    hits = [r for r in planned if r["pay"] > 0]
    total_roi, hit_rate = roi(recs), len(hits) / len(recs)
    if len(recs) != n_exp or pct(total_roi) != roi_exp or pct(hit_rate) != hit_exp or pct(ev["plan_roi(参考)"]) != roi_exp:
        raise SystemExit(f"{label}: 合計が打ち切りの出力と合わないので止める({len(recs)}R・{pct(total_roi)}・{pct(hit_rate)})")
    pts, pay = sum(r["points"] for r in recs), sum(r["pay"] for r in recs)
    L = [f"## {label}", "",
         f"- 合計(打ち切りの出力と一致): {len(recs)}R・買い目のあるレース {len(planned)}・{pts} 点(1 点 100 円で {pts * 100:,} 円)・"
         f"払戻 {pay * 100:,.0f} 円・払戻 ÷ 点数 {pct(total_roi)}・当たったレース {len(hits)}({pct(hit_rate)})",
         f"- 当たったレースの払戻(1 レースの合計)の中央値 {statistics.median(r['pay'] for r in hits) * 100:,.0f} 円・"
         f"最大 {max(r['pay'] for r in hits) * 100:,.0f} 円"]
    (lo, hi), (dlo, dhi) = boot(recs)
    L.append(f"- 入れ替えの 95% 区間({N_BOOT:,} 回): レース単位 {pct(lo)} 〜 {pct(hi)}・開催日ブロック {pct(dlo)} 〜 {pct(dhi)}")
    L += ["", "| 一番大きいレースを除く | レース数 | 払戻 ÷ 点数 |", "|---|---|---|"]
    ranked = sorted(recs, key=lambda r: -r["pay"])
    for k in (0, 1, 3, 5):
        L.append(f"| 上位 {k} レースを除く | {len(recs) - k} | {pct(roi(ranked[k:]))} |")
    L += ["", "| 払戻の大きいレース | 払戻(円) | 払戻の全体に占める割合 | 判定 |", "|---|---|---|---|"]
    for r in ranked[:5]:
        L.append(f"| {race_label(conn, r)} | {r['pay'] * 100:,.0f} | {pct(r['pay'] / pay)} | {r['verdict']} |")
    types: dict[str, dict] = {}
    for r in recs:
        for t, v in r["types"].items():
            a = types.setdefault(t, {"points": 0, "pay": 0.0, "hits": 0})
            for k2 in a:
                a[k2] += v[k2]
    L += ["", "| 券種 | 点数 | 当たった点 | 払戻 ÷ 点数 |", "|---|---|---|---|"]
    for t, v in sorted(types.items(), key=lambda kv: -kv[1]["points"]):
        L.append(f"| {t} | {v['points']} | {v['hits']} | {pct(v['pay'] / v['points'])} |")

    def table(title, keyf):
        groups: dict[str, list] = {}
        for r in recs:
            groups.setdefault(keyf(r), []).append(r)
        rows = ["", f"| {title} | レース数 | 点数 | 当たったレース | 払戻 ÷ 点数 |", "|---|---|---|---|---|"]
        for g in sorted(groups):
            rs = groups[g]
            rows.append(f"| {g} | {len(rs)} | {sum(r['points'] for r in rs)} | {sum(1 for r in rs if r['pay'] > 0)} | {pct(roi(rs))} |")
        return rows

    L += table("月", lambda r: r["date"][:7])
    L += table("週(月曜始まり)", lambda r: "%d-W%02d" % date.fromisoformat(r["date"]).isocalendar()[:2])
    L += table("判定", lambda r: r["verdict"])
    shaped = [r for r in recs if r["ctrl_points"]]
    shapes: dict[str, int] = {}
    for r in planned:
        shapes[r["shape"] or f"その他({r['rule']})"] = shapes.get(r["shape"] or f"その他({r['rule']})", 0) + 1
    L += ["", f"- 買い目の形: {'・'.join(f'{k} {v}R' for k, v in sorted(shapes.items(), key=lambda kv: -kv[1]))}"]
    for bt in ("ワイド", "3連複", None):
        sub = [r for r in shaped if bt is None or (r["shape"] or "").startswith(bt)]
        if not sub:
            continue
        L.append(f"- 対照({'形が合う全部' if bt is None else bt}・同じレース {len(sub)}R を、確定の単勝の 1 番人気を軸・2 番人気から順に同じ頭数を相手に同じ券種で): "
                 f"予想の買い目 {pct(roi(sub))}・人気順 {pct(roi(sub, 'ctrl_points', 'ctrl_pay'))}"
                 f"(当たったレース {sum(1 for r in sub if r['pay'] > 0)} 対 {sum(1 for r in sub if r['ctrl_pay'] > 0)})")
        (slo, shi), _ = boot(sub)
        L.append(f"  - 予想の買い目の入れ替えの 95% 区間(レース単位): {pct(slo)} 〜 {pct(shi)}")
        top = max(sub, key=lambda r: r["pay"])
        rest = [r for r in sub if r is not top]
        L.append(f"  - 予想の側の一番大きい 1 レースを両方から除くと: 予想の買い目 {pct(roi(rest))}・人気順 {pct(roi(rest, 'ctrl_points', 'ctrl_pay'))}")
    L.append("")
    return L


def main() -> int:
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    cr.cap_predictions(conn, cr.EARLY_STOP_TO)
    c = cr.batch_counts(conn)
    for kind, label in cr.KINDS:
        if not c[kind]["rows_sha"].startswith(EXPECT[kind][0]) or c[kind]["races"] != EXPECT[kind][1]:
            raise SystemExit(f"{label}: 使う行の一覧が打ち切りの評価と違うので止める({c[kind]['races']}R・{c[kind]['rows_sha'][:16]})")
    lines = ["# 買い目 A の払戻 ÷ 点数の内訳(phase259 の続き、記述)", "",
             f"- 期間 {cr.CONFIRM_FROM}〜{cr.EARLY_STOP_TO}・一括の予想・384R。使う行と合計は `reports/confirm/early_stop_a1.md` と一致を確かめた。",
             "- **判定ではない。検定の根拠に使わない**(事前登録の修正 3)。払戻は確定の払戻、1 点 100 円、見送りのレースも含む全レース。",
             "- 「除く」はそのレースを点数ごと外した値。", ""]
    for kind, label in cr.KINDS:
        lines += block(conn, kind, label)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
