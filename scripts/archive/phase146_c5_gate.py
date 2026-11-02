"""phase146 の補い: catalog #5「最終レースの穴への票の寄り」の門(結果を読まない、2026-10-29)。

その日の全場で予定の発走が最後の 3 レースと、それより前のレースを、同じクラス × 頭数の帯の中で比べる。
量 = T−10(発走予定 − 10 分の as_of、窓 5 分)の暗黙の勝率のうち、10 番人気以下の合計(穴の票)と 1 番人気の割合(本命の値段)。
読む物は phase146_retro と同じ(odds_ts の区分 1・races の条件の列・post_times.json)。着順・払戻・entries は読まない。
門: 穴の票の差(最後 − 前)の開催日ブロックのブートストラップ 95% 区間が 0 を含まず正なら「通る」(結果を使う確かめは別の期間で)。
出力 reports/phase146_logs/c5_gate.json(1 回)。
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402

OUT = pr.LOGS / "c5_gate.json"
LAST_K = 3
CLASS_RULES = (("新馬", "新馬"), ("未勝利", "未勝利"), ("1勝", "1勝"), ("１勝", "1勝"), ("500万", "1勝"), ("2勝", "2勝"), ("２勝", "2勝"),
               ("1000万", "2勝"), ("3勝", "3勝"), ("３勝", "3勝"), ("1600万", "3勝"))


def race_class(r: pr.Race) -> str:
    text = f"{r.race_name} {r.conditions}"
    for key, label in CLASS_RULES:
        if key in text:
            return label
    if re.search(r"G[1-3]|ＧＩ|Ｇ[１-３]|重賞", text):
        return "重賞"
    return "OP"


def head_band(n: int) -> str:
    return "10-12" if n <= 12 else ("13-15" if n <= 15 else "16-18")


def main() -> int:
    if OUT.exists():
        raise SystemExit("c5_gate.json が既にある(1 回だけ)")
    races, _hist, jv = pr.load_window(with_tstar=False)
    by_day = defaultdict(list)
    for r in races.values():
        if r.main_pop() and len(r.t10) >= 10:
            by_day[r.date].append(r)
    rows = []  # (日, 最後か, 層, 穴の票, 1 番人気の割合)
    for d, lst in by_day.items():
        lst.sort(key=lambda r: (r.post, r.rid))
        last_ids = {r.rid for r in lst[-LAST_K:]}
        for r in lst:
            q = pr.normalize(r.t10)
            order = sorted(q, key=lambda n: (-q[n], n))
            ls = sum(q[n] for n in order[9:])
            rows.append((d, r.rid in last_ids, f"{race_class(r)}|{head_band(len(q))}", ls, q[order[0]]))
    days = sorted({x[0] for x in rows})
    strata = sorted({x[2] for x in rows})
    rng = np.random.default_rng(pr.SEED)

    def diff_stat(sample_days: list[str], col: int) -> float:
        cnt = defaultdict(int)
        for dd in sample_days:
            cnt[dd] += 1
        acc = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # 層 → [最後の和, 最後の数, 前の和, 前の数]
        for dd, is_last, st, ls, fav in rows:
            w = cnt.get(dd, 0)
            if not w:
                continue
            v = ls if col == 3 else fav
            a = acc[st]
            if is_last:
                a[0] += w * v; a[1] += w
            else:
                a[2] += w * v; a[3] += w
        num = den = 0.0
        for a in acc.values():
            if a[1] > 0 and a[3] > 0:
                num += a[1] * (a[0] / a[1] - a[2] / a[3])
                den += a[1]
        return num / den if den else float("nan")

    res = {}
    for col, name in ((3, "longshot_share_rank10plus"), (4, "favorite_share")):
        point = diff_stat(days, col)
        boots = [diff_stat(list(rng.choice(days, size=len(days), replace=True)), col) for _ in range(500)]
        lo, hi = np.quantile(boots, [0.025, 0.975])
        res[name] = {"last_minus_earlier_pt": round(point * 100, 3), "ci95_pt": [round(lo * 100, 3), round(hi * 100, 3)]}
    n_last = sum(1 for x in rows if x[1])
    gate = res["longshot_share_rank10plus"]["ci95_pt"][0] > 0
    pr.write(OUT, {"meta": pr.meta({"fingerprints": pr.fingerprints(jv, _hist, races)}), "races": len(rows), "last_races": n_last,
                   "days": len(days), "strata": len(strata), "result": res, "gate_pass": bool(gate),
                   "note": "結果(着順・払戻)は読んでいない。門を通っても、回収率の確かめは別の期間で(試した本数に数える)"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
