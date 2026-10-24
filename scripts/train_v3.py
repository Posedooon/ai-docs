"""中央モデル v3 の学習・調整・最終の検証(reports/phase29_v3_draft.md 7〜9章)。凍結の対象は編集しない。

- データ: keiba_hist.db + keiba.db(読み取り専用の結合)、血統は keiba_extra.db。
- 特徴量: v2 の 41 個(長い履歴で作り直す)+騎手の経験則(46 項目と合計点)+血統(8)。
- 期間: 学習 2020-07〜2024-12(2020-01〜06 は model_v2 の慣らし)、調整 2025-01〜12、最終の検証 2026-01-01〜09-27(1回だけ)。
- 形: 条件付きロジット(上位3着の重み 1.0/0.5/0.25)。案(全部入り・経験則なし・経験則は合計点だけ)を調整期間で比べる。

使い方:
  python scripts/train_v3.py build    … キャッシュの作り直し(血統・馬場の群を含む。phase103)
  python scripts/train_v3.py tune     … 調整期間で案と L2 を選ぶ(reports/phase29_logs/tune_v2.json。1 回だけ)
  python scripts/train_v3.py final    … 選んだ案を学習+調整で当てはめ直し、最終の検証を1回(final.json)。config/model_v3.json に保存
"""

from __future__ import annotations

import json
import math
import pickle
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import hist_recheck  # noqa: E402
import v3_features as v3f  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

JST = timezone(timedelta(hours=9))
TRAIN = ("2020-07-01", "2024-12-31")
TUNE = ("2025-01-01", "2025-12-31")
FINAL = ("2026-01-01", "2026-09-27")
L2_GRID = (0.0001, 0.0003, 0.001, 0.003, 0.01, 0.03, 0.1)  # 試しの調整で 0.001 が端だったため小さい側を足した
STAGE = (1.0, 0.5, 0.25)
CACHE = ROOT / "data" / "cache" / "v3_rows.pkl"
LOG_DIR = ROOT / "reports" / "phase29_logs"
MODEL_PATH = ROOT / "config" / "model_v3.json"
N_BOOT = 10_000
V2N = list(m2.FEATURE_NAMES)
GOING = list(v3f.GOING_FEATURES)
BASE_NAMES = V2N + list(v3f.LORE_FEATURES) + list(v3f.PED_FEATURES)
ALL_NAMES = BASE_NAMES + GOING
VARIANTS = {
    "full": BASE_NAMES,
    "no_lore": V2N + list(v3f.PED_FEATURES),
    "lore_score": V2N + ["lore_score"] + list(v3f.PED_FEATURES),
    "v2_features_long": V2N,  # 参考: 長い履歴だけの効果
    "full_going": ALL_NAMES,  # phase103: 馬場の群を足す
    "no_lore_going": V2N + list(v3f.PED_FEATURES) + GOING,
}
EXPECTED_ROWS = {"train": 14905, "tune": 3330}  # 10/14 の tune.json と同じ件数(phase103 4章の守り)


def build_rows(refresh: bool = False) -> list:
    if CACHE.exists() and not refresh:
        return pickle.loads(CACHE.read_bytes())
    conn = hist_recheck.union_connection()
    rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    rows = [r for r in rows if r.date <= FINAL[1]]
    lore = v3f.lore_flags(conn, FINAL[1])
    pedigree = v3f.load_pedigree()
    ped = v3f.pedigree_features(conn, FINAL[1], pedigree)
    figs = v3f.collect_figs(conn, FINAL[1])
    going = v3f.going_features(conn, FINAL[1], pedigree, figs)
    going_first = v3f.going_features(conn, FINAL[1], pedigree, figs, proxy="first")
    conds = dict(conn.execute("SELECT race_id, track_condition FROM races").fetchall())
    nl, npd = len(v3f.LORE_FEATURES), len(v3f.PED_FEATURES)
    for r in rows:
        extra = [np.concatenate([lore.get((r.race_id, k), np.zeros(nl)), ped.get((r.race_id, k), np.r_[np.zeros(npd - 1), 1.0]),
                                 going.get((r.race_id, k), v3f.GOING_DEFAULT)]) for k in r.keys]
        r.X = np.hstack([r.X, np.array(extra)])
        r.going_first = np.array([going_first.get((r.race_id, k), v3f.GOING_DEFAULT) for k in r.keys])  # 参考の版(R1)
        r.track_condition = conds.get(r.race_id)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_bytes(pickle.dumps(rows))
    return rows


def subset(rows, names, proxy_first: bool = False):
    idx = [ALL_NAMES.index(n) for n in names]
    g0 = ALL_NAMES.index(GOING[0])
    fields = m2.RaceRow.__dataclass_fields__
    out = []
    for r in rows:
        c = m2.RaceRow(**{k: v for k, v in r.__dict__.items() if k in fields})
        X = r.X
        if proxy_first:
            X = X.copy()
            X[:, g0:g0 + len(GOING)] = r.going_first
        c.X = X[:, idx]
        out.append(c)
    return out


def check_rows(tr, tu) -> float:
    """作り直したキャッシュの守り: 件数が前と同じで、血統が入っていること(phase103 4章)。"""
    got = {"train": len(tr), "tune": len(tu)}
    if got != EXPECTED_ROWS:
        raise SystemExit(f"件数が前と違う: {got} != {EXPECTED_ROWS}")
    cov = float(np.mean([r.X[:, ALL_NAMES.index("ped_missing")].mean() < 0.5 for r in tu]))
    if not cov > 0:
        raise SystemExit("血統が入っていない(pedigree_coverage = 0)。キャッシュを作り直す")
    return cov


def period(rows, p):
    return [r for r in rows if p[0] <= r.date <= p[1]]


def ll_per_race(model, rows) -> np.ndarray:
    out = []
    for r in rows:
        p = model.win_probabilities(r.X)
        w = next(i for i, k in enumerate(r.keys) if r.finish[k] == 1)
        out.append(-math.log(max(float(p[w]), 1e-12)))
    return np.array(out)


def tune() -> dict:
    out_path = LOG_DIR / "tune_v2.json"
    if out_path.exists():
        raise SystemExit(f"{out_path.name} があるので止める(調整は 1 回だけ。phase103)")
    rows = build_rows()
    tr, tu = period(rows, TRAIN), period(rows, TUNE)
    cov = check_rows(tr, tu)
    wet = np.array([r.track_condition in v3f.WET for r in tu])
    res = {}
    for name, names in VARIANTS.items():
        best = None
        for l2 in L2_GRID:
            mdl = m2.fit_conditional_logit(subset(tr, names), l2, feature_names=names, stage_weights=STAGE)
            ll = ll_per_race(mdl, subset(tu, names))
            res.setdefault(name, {})[str(l2)] = float(ll.mean())
            if best is None or ll.mean() < best[1]:
                best = (l2, float(ll.mean()), float(ll[wet].mean()), mdl)
        res[name]["best"] = {"l2": best[0], "logloss": best[1], "logloss_wet_races(参考)": best[2]}
        if name in ("full_going", "no_lore_going"):  # 参考: 今日の馬場を朝の代わり(その日の最初のレース)にした版(R1)
            mdl = m2.fit_conditional_logit(subset(tr, names, True), best[0], feature_names=names, stage_weights=STAGE)
            res[name]["best"]["logloss_proxy_first(参考)"] = float(ll_per_race(mdl, subset(tu, names, True)).mean())
        if name == "full_going":
            res[name]["coef_going"] = {n: float(w) for n, w in zip(names, best[3].coef) if n in GOING}
    res["rows"] = {"train": len(tr), "tune": len(tu), "tune_wet_races": int(wet.sum())}
    res["pedigree_coverage"] = cov
    res["note"] = "phase103。tune.json(2026-10-14)は血統なしのキャッシュで作られ無効。選び方: 最も良い案、差 0.001 未満なら特徴量の少ない方"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv):
    mode = argv[0] if argv else "tune"
    if mode == "tune":
        print(json.dumps(tune(), ensure_ascii=False, indent=1))
    elif mode == "build":
        rows = build_rows(refresh=True)
        print(len(rows), rows[0].date, rows[-1].date, rows[0].X.shape)
    else:
        raise SystemExit("final は血統の取得と調整の後に実装・実行する(ユーザーの確認後)")


if __name__ == "__main__":
    main(sys.argv[1:])
