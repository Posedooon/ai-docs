"""gap3: 5.4 の印の買い目(総合)の「ぶれの幅」を市場の型で測る(keiba_hist.db 読み取り専用、中央 2020-01〜2023-09)。
印 = 確定の人気(1..5 番人気を ◎○▲△☆)。平地・2 歳戦と新馬戦と障害を除く・5 頭以上(見送りの規則の構造の部分だけ写す)。
C1 中央の形(単◎○2・複◎1・馬連 7 = 10 点)、C2 地方の形(単2・複1・馬連3 = 6 点)の ROI と 1R あたりの SD。
C3 無作為の N レースの ROI の分布(ブートストラップ)と、暦の 28 日のかたまりの ROI の分布。
C4 ◎ を k 番人気に置いたときの総合の ROI(○▲△☆ は残りの人気順)。
"""
import math
import random
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import date

P = "C:/Users/kudou/競馬AI/keiba_hist.db"
OUT = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/gap3/noise_out.txt"
con = sqlite3.connect(f"file:{P}?mode=ro", uri=True, timeout=5)
cur = con.cursor()
races = {}
for rid, d, cond, name in cur.execute("select race_id, date, conditions, race_name from races where date between '2020-01-01' and '2023-09-30'"):
    t = unicodedata.normalize("NFKC", f"{cond or ''} {name or ''}")
    if "2歳" in t or "新馬" in t or "障害" in t:
        continue
    races[rid] = d
ent = defaultdict(list)
for rid, hn, wo, pop in cur.execute("select race_id, horse_number, win_odds, popularity from entries"):
    if rid in races and hn is not None and wo and pop is not None and 0 < pop < 99:
        ent[rid].append((pop, hn, wo))
pay = defaultdict(lambda: defaultdict(dict))
for rid, bt, comb, yen in cur.execute("select race_id, bet_type, combination, payout_yen from payouts"):
    if rid in races:
        pay[rid][bt][comb] = pay[rid][bt].get(comb, 0) + (yen or 0)
con.close()

out = open(OUT, "w", encoding="utf-8")


def W(*a):
    print(*a, file=out)


k2 = lambda a, b: "-".join(str(x) for x in sorted((a, b)))


def mix(m, pr, region):
    """m = 印の馬番 [◎,○,▲,△,☆]。(stake, payout, 単, 複, 馬連 の払戻)"""
    Wn, F, Q = pr.get("単勝", {}), pr.get("複勝", {}), pr.get("馬連", {})
    win = sum(Wn.get(str(h), 0) for h in m[:2])
    plc = F.get(str(m[0]), 0)
    if region == "jra":
        qs = {k2(a, b) for a in m[:2] for b in m[:5] if a != b}
    else:
        qs = {k2(m[0], b) for b in m[1:4]}
    qq = sum(Q.get(k, 0) for k in qs)
    return 300 + 100 * len(qs), win + plc + qq, win, plc, qq


recs = {"jra": [], "nar": []}
by_k = defaultdict(lambda: [0, 0, 0])
for rid, rows in ent.items():
    if len(rows) < 5:
        continue
    if sum(1 / r[2] for r in rows) < 1.05:
        continue
    pr = pay.get(rid)
    if not pr or not pr.get("単勝") or not pr.get("複勝") or not pr.get("馬連"):
        continue
    rows.sort()
    m = [r[1] for r in rows]
    for reg in ("jra", "nar"):
        s, p_, w, pl, q = mix(m[:5], pr, reg)
        recs[reg].append((races[rid], s, p_, w, pl, q))
    for k in range(1, 9):  # C4
        if k > len(m):
            continue
        hon = m[k - 1]
        rest = [x for x in m if x != hon][:4]
        if len(rest) < 4:
            continue
        s, p_, *_ = mix([hon] + rest, pr, "jra")
        a = by_k[k]
        a[0] += s
        a[1] += p_
        a[2] += 1

for reg, rs in recs.items():
    n = len(rs)
    S = sum(r[1] for r in rs)
    Pp = sum(r[2] for r in rs)
    roi = Pp / S
    st = rs[0][1]
    sd = math.sqrt(sum((r[2] - roi * r[1]) ** 2 for r in rs) / (n - 1)) / st  # 1R あたりの ROI の SD
    W(f"[C1/C2] {reg} 形 races={n} stake/R={st} ROI={roi*100:.1f}% 1RのSD={sd:.3f}")
    W("   券種ごと: 単 {:.1f}% 複 {:.1f}% 馬連 {:.1f}%  (stake 比 単{:.0f}% 複{:.0f}% 馬連{:.0f}%)".format(
        sum(r[3] for r in rs) / (200 * n) * 100, sum(r[4] for r in rs) / (100 * n) * 100,
        sum(r[5] for r in rs) / ((st - 300) * n) * 100, 200 / st * 100, 100 / st * 100, (st - 300) / st * 100))
    # 馬連部分の寄与(分散の分解)
    mean_t = Pp / n
    var_tot = sum((r[2] - mean_t) ** 2 for r in rs) / (n - 1)
    mq = sum(r[5] for r in rs) / n
    var_q = sum((r[5] - mq) ** 2 for r in rs) / (n - 1)
    W(f"   総合の払戻の分散のうち馬連だけの分散の割合 = {var_q/var_tot*100:.0f}%")
    for N in (50, 100, 200, 300, 400, 800):
        hw = 1.96 * sd / math.sqrt(N)
        W(f"   N={N}: 95% の半幅 ±{hw*100:.1f}pt(独立を置いた正規近似)")
    # C3 ブートストラップ(無作為の N レース)
    random.seed(20261028)
    pays = [r[2] for r in rs]
    for N in (100, 200, 300, 400):
        vals = []
        for _ in range(4000):
            smp = random.choices(pays, k=N)
            vals.append(sum(smp) / (st * N))
        vals.sort()
        q = lambda f: vals[int(f * (len(vals) - 1))] * 100
        le70 = sum(v <= 0.70 for v in vals) / len(vals)
        le65 = sum(v <= 0.65 for v in vals) / len(vals)
        le60 = sum(v <= 0.60 for v in vals) / len(vals)
        W(f"   [C3 boot] N={N}: 5%={q(.05):.1f} 中央値={q(.5):.1f} 95%={q(.95):.1f}  P(≤70%)={le70:.3f} P(≤65%)={le65:.3f} P(≤60%)={le60:.3f}")
    # C3 暦の 28 日のかたまり
    d0 = date.fromisoformat(min(r[0] for r in rs))
    blk = defaultdict(lambda: [0, 0, 0])
    for r in rs:
        b = (date.fromisoformat(r[0]) - d0).days // 28
        blk[b][0] += r[1]
        blk[b][1] += r[2]
        blk[b][2] += 1
    br = sorted(v[1] / v[0] for v in blk.values() if v[2] >= 100)
    ns = sorted(v[2] for v in blk.values() if v[2] >= 100)
    W(f"   [C3 暦28日] かたまり={len(br)} 1かたまりのR 中央値={ns[len(ns)//2]} ROI 最小={br[0]*100:.1f} 10%={br[len(br)//10]*100:.1f} "
      f"中央値={br[len(br)//2]*100:.1f} 90%={br[len(br)*9//10]*100:.1f} 最大={br[-1]*100:.1f} ≤70% の数={sum(x<=0.70 for x in br)}")

W("[C4] 中央の形で ◎ を k 番人気に置いた総合の ROI(○▲△☆ = 残りの人気上位 4 頭)")
for k in sorted(by_k):
    s, p_, n = by_k[k]
    W(f"   ◎={k}番人気: races={n} ROI={p_/s*100:.1f}%")
out.close()
print(open(OUT, encoding="utf-8").read())
