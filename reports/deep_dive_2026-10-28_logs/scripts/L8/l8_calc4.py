# L8 part 4: market pseudo-R2 (Bolton-Chapman style) of normalised final win odds, JRA 2020-01..2023-09, read-only.
import sqlite3, math, collections
p = r"C:/Users/kudou/競馬AI/keiba_hist.db"
con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
races = collections.defaultdict(list)
for rid, fp, odds in con.execute("select e.race_id, e.finish_position, e.win_odds from entries e join races r on r.race_id=e.race_id where r.date between '2020-01-01' and '2023-09-30'"):
    races[rid].append((fp, odds))
ll = ln = 0.0; n = 0
for rid, hs in races.items():
    st = [h for h in hs if h[0] is not None and h[1] and h[1] > 0]
    if len(st) < 5: continue
    S = sum(1/h[1] for h in st)
    if S < 1.05: continue
    w = [h for h in st if h[0] == 1]
    if len(w) != 1: continue
    q = (1/w[0][1]) / S
    ll += -math.log(q); ln += math.log(len(st)); n += 1
print("races", n, "mean logloss(market, winner) %.4f" % (ll/n), "mean log(n) %.4f" % (ln/n), "pseudo-R2 %.4f" % (1 - ll/ln))
