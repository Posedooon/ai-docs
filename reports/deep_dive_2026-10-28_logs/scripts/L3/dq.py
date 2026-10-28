# L3: データの質(取消・同着・特払い・複勝の払い方・オッズの和・人気の定義)。keiba_hist 2020-01-05〜2023-09-30、読み取り専用。
# 着順は「着順の有無」(取消・除外・中止の判定)にだけ使う。結果と特徴を組み合わせた検定はしない。
import sqlite3, json, statistics
from collections import Counter, defaultdict

P = r"C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L3/dq_out.json"
con = sqlite3.connect("file:" + P + "?mode=ro", uri=True)
races = {r[0]: (r[1], r[2], r[3]) for r in con.execute(
    "select race_id, date, head_count, surface from races where date between '2020-01-01' and '2023-09-30'")}
ent = defaultdict(list)
for rid, hn, fp, wo, pop, mg in con.execute("select race_id, horse_number, finish_position, win_odds, popularity, margin from entries"):
    if rid in races:
        ent[rid].append((hn, fp, wo, pop, mg))
pay = defaultdict(lambda: defaultdict(list))
for rid, bt, comb, yen, pr in con.execute("select race_id, bet_type, combination, payout_yen, popularity_rank from payouts"):
    if rid in races:
        pay[rid][bt].append((comb, yen, pr))
con.close()
R = {"races": len(races), "races_with_entries": len(ent), "races_with_payouts": len(pay)}

# A. 取消・除外 / 中止 / 番兵
n_all = n_scr = n_dnf = n_popsent = 0
scr_per_race = Counter()
mg_scr, mg_dnf = Counter(), Counter()
for rid, rows in ent.items():
    k = 0
    for hn, fp, wo, pop, mg in rows:
        n_all += 1
        if fp is None and wo is None:
            n_scr += 1; k += 1; mg_scr[str(mg)[:6]] += 1
        elif fp is None:
            n_dnf += 1; mg_dnf[str(mg)[:6]] += 1
        if pop is not None and pop >= 99:
            n_popsent += 1
    scr_per_race[min(k, 3)] += 1
R["A_scratch"] = {"entries": n_all, "scratched_fpNone_oddsNone": n_scr, "dnf_fpNone_oddsPresent": n_dnf,
                  "pop_sentinel_ge99": n_popsent, "races_by_n_scratched(3=3+)": dict(sorted(scr_per_race.items())),
                  "share_races_with_scratch": round(1 - scr_per_race[0] / len(ent), 4),
                  "margin_text_scratched_top": mg_scr.most_common(6), "margin_text_dnf_top": mg_dnf.most_common(6)}

# B. head_count と entries の数・走った頭数
hc_mis = Counter()
for rid, rows in ent.items():
    hc = races[rid][1]
    runners = sum(1 for r in rows if not (r[1] is None and r[2] is None))
    hc_mis["hc==entries" if hc == len(rows) else ("hc==runners" if hc == runners else "neither")] += 1
R["B_headcount"] = dict(hc_mis)

# C. 複勝の払戻の行数 と 走った頭数(≥8 → 3、5〜7 → 2、≤4 → 0)。8→7 をまたいだ取消
c_cnt = Counter(); cross87 = cross87_fav_scr = 0; cross_list = []
for rid, rows in ent.items():
    runners = [r for r in rows if not (r[1] is None and r[2] is None)]
    n_run, n_ent = len(runners), len(rows)
    exp = 3 if n_run >= 8 else (2 if n_run >= 5 else 0)
    got = len(pay[rid].get("複勝", []))
    c_cnt["eq" if got == exp else ("more(同着)" if got > exp else "fewer")] += 1
    if n_ent >= 8 and n_run <= 7:
        cross87 += 1
R["C_place_rows"] = dict(c_cnt)
R["C_entries_ge8_runners_le7"] = cross87

# D. 同着(券種ごとに行が普通より多い)
same = Counter()
for rid, bts in pay.items():
    if len(bts.get("単勝", [])) > 1: same["単勝2行以上"] += 1
    if len(bts.get("馬連", [])) > 1: same["馬連2行以上"] += 1
    if len(bts.get("3連単", [])) > 1: same["3連単2行以上"] += 1
    if len(bts.get("ワイド", [])) > 3: same["ワイド4行以上"] += 1
R["D_deadheat"] = dict(same)

# E. 特払い・元返し(100 円未満・100 円ちょうど)
lt100, eq100 = Counter(), Counter()
for rid, bts in pay.items():
    for bt, rows in bts.items():
        for comb, yen, pr in rows:
            if yen is None: lt100[bt + ":None"] += 1
            elif yen < 100: lt100[bt] += 1
            elif yen == 100: eq100[bt] += 1
R["E_payout_lt100"] = dict(lt100); R["E_payout_eq100(元返し)"] = dict(eq100)

# F. 単勝オッズの和(走った馬で、オッズのある馬)
ov = []; low = []; runner_no_odds = 0
for rid, rows in ent.items():
    runners = [r for r in rows if r[1] is not None and r[1] > 0]
    no_odds = [r for r in runners if not r[2]]
    runner_no_odds += len(no_odds)
    s = sum(1.0 / r[2] for r in runners if r[2])
    if runners:
        ov.append(s)
        if s < 1.05:
            low.append((rid, round(s, 3), len(runners), len(no_odds)))
ov.sort()
q = lambda p: round(ov[int(p * (len(ov) - 1))], 4)
R["F_overround"] = {"n": len(ov), "p01": q(0.01), "p05": q(0.05), "p50": q(0.5), "p95": q(0.95), "p99": q(0.99),
                    "lt_1.05": len(low), "lt_1.05_with_runner_missing_odds": sum(1 for x in low if x[3] > 0),
                    "finishers_without_odds": runner_no_odds, "examples_lt_1.05": low[:5]}

# G. 勝ち馬の単勝オッズ × 100 と 単勝の払戻
g = Counter(); g_ex = []
for rid, rows in ent.items():
    w = pay[rid].get("単勝", [])
    if len(w) != 1:
        g["skip(単勝の行≠1)"] += 1; continue
    comb, yen, pr = w[0]
    win = [r for r in rows if str(r[0]) == comb]
    if not win or not win[0][2] or yen is None:
        g["no_match"] += 1; continue
    d = yen - round(win[0][2] * 100)
    g["eq" if d == 0 else ("abs<=10" if abs(d) <= 10 else "abs>10")] += 1
    if abs(d) > 10 and len(g_ex) < 5:
        g_ex.append((rid, win[0][2], yen))
R["G_winodds_vs_payout"] = dict(g); R["G_examples"] = g_ex

# H. 人気の定義: entries.popularity と オッズの順位(同じオッズは同じ順位)の食い違い、1 番人気の同オッズ
h = Counter()
for rid, rows in ent.items():
    st = [r for r in rows if r[2] and r[3] is not None and r[3] < 99]
    if len(st) < 2:
        continue
    odds = sorted(r[2] for r in st)
    if odds[0] == odds[1]:
        h["races_fav_tie"] += 1
    for r in st:
        rank = 1 + sum(1 for o in odds if o < r[2])
        h["horses"] += 1
        if rank != r[3]:
            h["pop_ne_oddsrank"] += 1
    by_pop = min(st, key=lambda r: (r[3], r[0]))[0]
    by_odds = min(st, key=lambda r: (r[2], r[0]))[0]
    h["races"] += 1
    if by_pop != by_odds:
        h["fav_by_pop_ne_fav_by_odds"] += 1
R["H_popularity_def"] = dict(h)

json.dump(R, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(R, ensure_ascii=False, indent=1))
