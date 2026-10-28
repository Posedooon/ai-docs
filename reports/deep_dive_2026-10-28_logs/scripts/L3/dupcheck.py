# L3: 0B41 の生のファイル(2020 年の 2 レース、オッズだけ。DB は開かない)で、同じ発表時刻の中間が 2 回あるときに中身が同じかを確かめる。
import sys, json
from collections import defaultdict
sys.path.insert(0, r"C:/Users/kudou/競馬AI/scripts")
from jvodds import o1  # 純粋関数だけ

FILES = [r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts/20200106/202008010204_20261027124841.txt",
         r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts/20200106/202008010210_20261027124907.txt"]
out = {}
for f in FILES:
    recs = []
    with open(f, encoding="cp932") as fh:
        for line in fh:
            body = line.split("\t", 1)[-1]
            if body.startswith("O1"):
                recs.append(o1.parse_o1(body))
    by_at = defaultdict(list)
    for i, r in enumerate(recs):
        if r.data_kind == "1":
            by_at[r.announced_at].append(i)
    dups = {at: ix for at, ix in by_at.items() if len(ix) > 1}
    info = []
    for at, ix in dups.items():
        a, b = recs[ix[0]], recs[ix[1]]
        same_win = [(x[0], x[1].value) for x in a.win] == [(x[0], x[1].value) for x in b.win]
        diffs = [(x[0], x[1].value, y[1].value) for x, y in zip(a.win, b.win) if x[1].value != y[1].value]
        info.append({"announced_at": at, "positions": ix, "same_win_odds": same_win, "win_sold": (a.win_sold, b.win_sold),
                     "n_runners": (a.n_runners, b.n_runners), "n_diff_horses": len(diffs), "diff_examples": diffs[:4]})
    ats = sorted(by_at)
    out[f.rsplit("/", 1)[1]] = {"records": len(recs), "intermediate_points": len(ats), "first": ats[0], "last": ats[-1],
                                 "last5": ats[-5:], "dups": info,
                                 "order_monotonic": all(recs[i].announced_at <= recs[j].announced_at for i, j in zip(range(len(recs)-1), range(1, len(recs))) if recs[i].data_kind == "1" and recs[j].data_kind == "1")}
print(json.dumps(out, ensure_ascii=False, indent=1))
