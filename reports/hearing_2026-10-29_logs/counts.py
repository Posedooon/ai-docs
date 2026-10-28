"""ヒアリング 2026-10-29 の件数だけの確認(地方、仮説の番号なし)。対象のレースの着順・払戻は集計しない。

- 窓: 対象のレース 2024-01-01〜2026-06-30(ばんえい 65・芝を除く)。前走の参照は 2023-10-01 から。
- 読み込み: scripts/db_window_nar.load_window_nar(races・entries だけ。payouts は写さない)。
- 抜けた馬: S1 = 確定単勝 < 1.5、S2 = 前走(地方 DB の中の直前の出走)が 1 着で 2 着との差 ≥ 3 馬身、
  S3 = 同じ馬で S1 かつ S2。前走の着順・着差は過去走として読む(対象のレースの行も別の馬の前走として読まれ得る)。
- 3 人: 笹川翼 05524・矢野貴之 05380・御神本訓 05404 が同じレースに乗る(確定の人気がある馬)。笹川の馬が 5 番人気以内の数も。
出力: 同じフォルダの counts.json(件数だけ)。実行は 1 回。
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from db_window import TABLES, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai.replay import margin_to_lengths  # noqa: E402

HIST_FROM, START, END = "2023-10-01", "2024-01-01", "2026-06-30"
BANEI = "65"
HEAVY = ("重", "不良")
ODDS_MAX = 1.5
MARGIN_MIN = 3.0
SASAKAWA, YANO, OMIKAMOTO = "05524", "05380", "05404"
POP_MAX = 5
OUT = Path(__file__).resolve().parent / "counts.json"


def lengths(text: str | None) -> float | None:
    """着差の表記 → 馬身。「大差」など「大」で始まる表記は 10。"""
    t = (text or "").strip()
    return 10.0 if t.startswith("大") else margin_to_lengths(t)


def main() -> None:
    tables = {k: TABLES[k] for k in ("races", "entries")}
    conn = load_window_nar(HIST_FROM, END, tables=tables)
    info = describe(conn, HIST_FROM, END, tables)
    races = {rid: (d, tc, surf, cond, tn) for rid, d, tc, surf, cond, tn in conn.execute(
        "SELECT race_id, date, track_code, surface, track_condition, track_name FROM races")}

    # 前走の大差勝ち: 1 着が 1 頭だけで、2 着の馬の着差 ≥ MARGIN_MIN のレース
    firsts, second_margin = defaultdict(list), {}
    runs = defaultdict(list)  # horse_id → [(date, race_id)](実際に走った出走だけ)
    for rid, hid, pos, mg in conn.execute(
            "SELECT race_id, horse_id, finish_position, margin FROM entries WHERE finish_position IS NOT NULL"):
        if pos == 1:
            firsts[rid].append(hid)
        elif pos == 2:
            second_margin[rid] = lengths(mg)
        if hid:
            runs[hid].append((races[rid][0], rid))
    big_win = {rid: hs[0] for rid, hs in firsts.items()
               if len(hs) == 1 and (second_margin.get(rid) or 0.0) >= MARGIN_MIN}
    for v in runs.values():
        v.sort()

    def prev_big_win(hid: str | None, date: str) -> bool:
        prev = [rid for d, rid in runs.get(hid, []) if d < date]
        return bool(prev) and big_win.get(prev[-1]) == hid

    by_race = defaultdict(list)
    for rid, hid, jid, odds, pop in conn.execute(
            "SELECT race_id, horse_id, jockey_id, win_odds, popularity FROM entries WHERE popularity IS NOT NULL"):
        by_race[rid].append((hid, jid, odds, pop))

    c = Counter()
    trio_track = Counter()
    for rid, (d, tc, surf, cond, tn) in races.items():
        if d < START or tc == BANEI or surf != "ダート":
            continue
        y = d[:4]
        heavy = cond in HEAVY
        c[f"{y}|dirt_races"] += 1
        c[f"{y}|heavy_races"] += heavy
        ents = by_race.get(rid, [])
        s1 = [h for h, _, o, _ in ents if o is not None and o < ODDS_MAX]
        s2 = [h for h, _, _, _ in ents if prev_big_win(h, d)]
        s3 = set(s1) & set(s2)
        for key, hit in (("s1", s1), ("s2", s2), ("s3", s3)):
            c[f"{y}|{key}_all"] += bool(hit)
            c[f"{y}|{key}_heavy"] += bool(hit) and heavy
        jids = {j: p for _, j, _, p in ents}
        if {SASAKAWA, YANO, OMIKAMOTO} <= jids.keys():
            c[f"{y}|trio_races"] += 1
            c[f"{y}|trio_heavy"] += heavy
            c[f"{y}|trio_sasakawa_pop_le5"] += jids[SASAKAWA] <= POP_MAX
            trio_track[tn] += 1

    years = sorted({k.split("|")[0] for k in c})
    keys = sorted({k.split("|")[1] for k in c})
    table = {y: {k: c[f"{y}|{k}"] for k in keys} for y in years}
    table["total"] = {k: sum(c[f"{y}|{k}"] for y in years) for k in keys}
    out = {"window": {"target": [START, END], "history_from": HIST_FROM, "describe": info},
           "definitions": {"heavy": HEAVY, "s1_odds_lt": ODDS_MAX, "s2_prev_win_margin_ge": MARGIN_MIN,
                           "trio": [SASAKAWA, YANO, OMIKAMOTO], "sasakawa_pop_le": POP_MAX},
           "months": 30, "counts": table, "trio_by_track": dict(trio_track.most_common())}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
