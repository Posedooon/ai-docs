"""phase44 counts の安定性 0.45(父の主効果)と 0.035(道悪の差)の算出根拠の確認(記述だけ。検定ではない)。
読み取りのみ・ネットワークなし。data/cache/phase44_rows_2024-12-31_fit.pkl(h004_pedigree_going.build の結果)を使う。

1. 行の単位(counts と同じ): Dev の重・不良のレースの出走馬 22,532 行で、奇数日・偶数日の履歴で作った特徴どうしの Pearson。
   区間は「父(sire_id)で束ねたブートストラップ」(父をまとめて引き直す、2,000 回)。Spearman も。
2. 父の単位: 2020-01〜2023-12 の騎乗を、開催日の番号の奇数・偶数に分け、(親, 芝ダ) ごとに中心化した超過の平均(縮小しない)を
   半分ずつ出して相関。最低の騎乗数(両方の半分で)50・100・200 の3通り。区間は (親, 芝ダ) を引き直すブートストラップ(2,000 回)。

使い方: python scripts/h012_stability_detail.py   → reports/phase44_logs/stability_detail.json
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h004_pedigree_going as hg  # noqa: E402
from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

N_BOOT = 2000
OUT = ROOT / "reports" / "phase44_logs" / "stability_detail.json"


def spearman(a, b) -> float:
    ra = np.argsort(np.argsort(a)).astype(float)
    rb = np.argsort(np.argsort(b)).astype(float)
    return float(np.corrcoef(ra, rb)[0, 1])


def cluster_boot(a, b, cl, fn, n=N_BOOT, seed=0) -> list[float]:
    """cl の値(父)ごとにまとめて引き直す。"""
    rng = np.random.default_rng(seed)
    ids = np.unique(cl)
    pos = {c: np.where(cl == c)[0] for c in ids}
    out = []
    for _ in range(n):
        pick = rng.choice(ids, size=len(ids), replace=True)
        ix = np.concatenate([pos[c] for c in pick])
        out.append(fn(a[ix], b[ix]))
    return [float(np.quantile(out, 0.025)), float(np.quantile(out, 0.975))]


def pearson(a, b) -> float:
    return float(np.corrcoef(a, b)[0, 1])


def row_level(races, k) -> dict:
    rs = [r for r in races if r.going == "重" and hg.DEV[0] <= r.date <= hg.DEV[1]]
    fo = [hg.features(r, k, "odd") for r in rs]
    fe = [hg.features(r, k, "even") for r in rs]
    cl = np.array([s or f"none{i}" for i, (r) in enumerate(rs) for s in r.sire])
    out = {"rows": int(sum(len(r.keys) for r in rs)), "distinct_sires_in_rows": int(len(set(x for r in rs for x in r.sire if x)))}
    for nm in ("main", "ped_wet"):
        a = np.concatenate([f[nm] for f in fo])
        b = np.concatenate([f[nm] for f in fe])
        ok = np.ones(len(a), bool) if nm == "main" else ((np.abs(a) > 0) | (np.abs(b) > 0))  # counts と同じ除外
        a, b, c = a[ok], b[ok], cl[ok]
        out[nm] = {"rows_used": int(ok.sum()), "pearson": pearson(a, b), "pearson_ci95_sire_cluster": cluster_boot(a, b, c, pearson),
                   "spearman": spearman(a, b), "spearman_ci95_sire_cluster": cluster_boot(a, b, c, spearman)}
    # 1頭の父の行数の偏り(行の単位の相関が大きな父に引っ張られていないか)
    cnt = defaultdict(int)
    for r in rs:
        for s in r.sire:
            if s:
                cnt[s] += 1
    v = np.array(sorted(cnt.values(), reverse=True))
    out["rows_per_sire"] = {"top10_share": float(v[:10].sum() / v.sum()), "median": float(np.median(v)), "max": int(v.max())}
    return out


def sire_level(k_rides) -> dict:
    conn = materialize(end=hg.DEV[1])
    days = [d for d, _ in m2._races_by_date(conn)]
    parity = {d: i % 2 for i, d in enumerate(days)}  # build と同じ開催日の番号(奇数 = 1 → so、偶数 = 0 → se)
    agg = defaultdict(lambda: np.zeros((2, 6)))  # (親, 芝ダ) → 半分ごと [n全, Σ全, n良, Σ良, n重, Σ重]
    for d, p, sf, g, ec in k_rides:
        h = parity[d]
        a = agg[(p, sf)][h]
        a[0] += 1
        a[1] += ec
        if g == "良":
            a[2] += 1
            a[3] += ec
        elif g == "重":
            a[4] += 1
            a[5] += ec
    out = {}
    for th in (50, 100, 200):
        mo, me, do, de = [], [], [], []
        for key, a in agg.items():
            if a[0, 0] >= th and a[1, 0] >= th:
                mo.append(a[1, 1] / a[1, 0])  # 奇数日の半分
                me.append(a[0, 1] / a[0, 0])
            if min(a[0, 2], a[1, 2]) >= th and min(a[0, 4], a[1, 4]) >= th / 5:
                do.append(a[1, 5] / a[1, 4] - a[1, 3] / a[1, 2])
                de.append(a[0, 5] / a[0, 4] - a[0, 3] / a[0, 2])
        res = {}
        for nm, x, y in (("main(産駒全体の平均の超過)", mo, me), ("d(重・不良 − 良)", do, de)):
            x, y = np.array(x), np.array(y)
            if len(x) < 10:
                res[nm] = {"parents": int(len(x)), "note": "件数不足"}
                continue
            ids = np.arange(len(x))
            res[nm] = {"parents": int(len(x)), "pearson": pearson(x, y), "pearson_ci95": cluster_boot(x, y, ids, pearson),
                       "spearman": spearman(x, y), "spearman_ci95": cluster_boot(x, y, ids, spearman)}
        out[f"両方の半分で {th} 騎乗以上(d は良 {th}・重 {th // 5} 以上)"] = res
    return out


def main():
    races, k_rides = hg.build(hg.DEV[1])
    cnt = json.loads((hg.OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    k = hg.window_ks(cnt["k"])[-1]
    out = {"k_used": {"d": k["d"]["k"], "main": k["main"]["k"]}, "row_level(counts と同じ)": row_level(races, k),
           "sire_level(2020-01〜2023-12、縮小なし)": sire_level(k_rides),
           "note": "記述だけ。行の単位は counts の 0.45・0.035 の再現。父の単位は親(sire_id・dam_sire_id を区別しない)×芝ダ。"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1, default=float))


if __name__ == "__main__":
    main()
