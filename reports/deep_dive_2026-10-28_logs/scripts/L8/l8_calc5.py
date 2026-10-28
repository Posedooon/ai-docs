# L8 part 5: year stability of favourite-longshot pattern (place & win), JRA 2020-01..2023-09, read-only.
import sqlite3, collections
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
races = {}
for rid, date in con.execute("select race_id, date from races where date between '2020-01-01' and '2023-09-30'"):
    races[rid] = dict(y=date[:4], h=[], pay=collections.defaultdict(dict))
for rid, hn, odds, pop, fp in con.execute("select e.race_id, e.horse_number, e.win_odds, e.popularity, e.finish_position from entries e join races r on r.race_id=e.race_id where r.date between '2020-01-01' and '2023-09-30'"):
    if rid in races: races[rid]["h"].append((hn, odds, pop, fp))
for rid, bt, comb, pay in con.execute("select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r on r.race_id=p.race_id where r.date between '2020-01-01' and '2023-09-30'"):
    if rid in races: races[rid]["pay"][bt][comb] = pay
A = collections.defaultdict(lambda: [0, 0, 0])  # n, place pay, win pay
for rid, r in races.items():
    st = [h for h in r["h"] if h[1] and h[1] > 0 and h[2] and h[2] < 99 and h[3] is not None]
    if len(st) < 5 or not r["pay"].get("複勝") or not r["pay"].get("単勝"): continue
    if sum(1/h[1] for h in st) < 1.05: continue
    for hn, o, pop, fp in st:
        b = "pop1" if pop == 1 else ("pop2-3" if pop <= 3 else ("pop4-9" if pop <= 9 else "pop10+"))
        for key in ((r["y"], b), ("all", b)):
            a = A[key]; a[0] += 1; a[1] += r["pay"]["複勝"].get(str(hn), 0); a[2] += r["pay"]["単勝"].get(str(hn), 0)
        if pop == 1 and o <= 1.45:
            a = A[(r["y"], "pop1_odds<=1.4")]; a[0] += 1; a[1] += r["pay"]["複勝"].get(str(hn), 0); a[2] += r["pay"]["単勝"].get(str(hn), 0)
for y in ["2020", "2021", "2022", "2023", "all"]:
    line = [y]
    for b in ["pop1", "pop2-3", "pop4-9", "pop10+", "pop1_odds<=1.4"]:
        n, pp, wp = A[(y, b)]
        if n: line.append(f"{b}: n={n} place={pp/n:.1f} win={wp/n:.1f}")
    print(" | ".join(line))
