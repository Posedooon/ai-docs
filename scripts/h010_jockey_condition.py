"""H010 騎手 × 条件の得意は、市場と現行モデル A1 に追加の情報を持つか(reports/phase43_h010_jockey_condition_design.md v2、13章を優先)。
読み取りのみ・ネットワークなし。GitHub issue: Posedooon/ai-docs #10。

- 層 G(主): 騎手全体 jc_all と条件別 jc_comp(D1〜D8 の jc_D の平均)を、市場(+ A1)の条件付きロジットに足す。
  水準の主効果(8 列)は全モデルに共通。G-A(M3 vs M1)→ G-B(M4 vs M2)→ G-C(M4 vs M2 + jc_all)の固定の順序。
- 層 C(副): 騎手 300 騎乗以上 × 水準 200 騎乗以上のセルの超過、全セルで BH 5%。
- jc は前の日までの騎乗だけ(日の終わりにまとめて更新)。超過 e は水準ごとに中心化。縮小の強さ k は 2020 年(慣らし)で決める。

使い方:
  python scripts/h010_jockey_condition.py --counts   件数・k・安定性(まとめの値だけ)・検出力 → 検定できるか
  python scripts/h010_jockey_condition.py --dev      開発期間(1回だけ)
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
G_TRAIN = ("2021-01-01", "2023-12-31")
G_EVAL = ("2024-01-01", "2024-12-31")
Y_TRAIN = ("2021-01-01", "2022-12-31")  # 年ごとの向きの確かめ
Y_EVAL = ("2023-01-01", "2023-12-31")
BURN = ("2020-01-01", "2020-12-31")
LAST_ALLOWED = "2025-12-31"
OUT_DIR = ROOT / "reports" / "phase43_logs"
CACHE_DIR = ROOT / "data" / "cache"
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"

DIMS = ("D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8")
DIM_NAMES = {"D1": "競馬場", "D2": "芝ダ", "D3": "距離帯", "D4": "脚質", "D5": "馬場", "D6": "人気帯", "D7": "競馬場×芝ダ", "D8": "芝ダ×距離帯"}
K_LVL = 100.0
K_DEFAULT = 1000.0
K_MIN_CELL = 50
MIN_JOCKEY = 300
MIN_CELL = 200
MIN_EXP = 30.0
MIN_JOCKEYS_DIM = 10
MIN_HALF = 50
MIN_STAB_CELLS = 100
REL_MIN = 0.2
POWER_MIN = 0.5
N_BOOT = 10_000
N_NULL = 200
N_INJECT = 100
TRACK = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}


# ---- 部品(テストあり) -------------------------------------------------------------
def dist_band(d: int | None) -> str:
    if d is None:
        return "?"
    return "<=1200" if d <= 1200 else ("1300-1600" if d <= 1600 else ("1700-2000" if d <= 2000 else ">=2100"))


def going(c: str | None) -> str:
    return {"良": "良", "稍重": "稍重"}.get(c or "", "重・不良")


def pop_band(rank: int) -> str:
    return "1-3" if rank <= 3 else ("4-6" if rank <= 6 else "7+")


def style_levels(pos3: np.ndarray) -> list[str]:
    """レース内の予想3角位置の順位で 前 / 中 / 後(同じ値は平均の順位)。"""
    n = len(pos3)
    ranks = np.argsort(np.argsort(pos3, kind="stable"), kind="stable").astype(float)
    # 同じ値は平均の順位
    for v in np.unique(pos3):
        idx = np.where(pos3 == v)[0]
        ranks[idx] = ranks[idx].mean()
    r = ranks / max(1, n - 1)
    return ["前" if x < 1 / 3 else ("中" if x <= 2 / 3 else "後") for x in r]


def levels_of(track, surface, distance, cond, pop_rank, style) -> tuple:
    db = dist_band(distance)
    return (track, surface, db, style, going(cond), pop_band(pop_rank), f"{track}|{surface}", f"{surface}|{db}")


# phase24 の 49 経験則と重なるセル(13.2)。"ALL" はその騎手の全セル。
KNOWN: dict[str, object] = {
    "01216": "ALL", "01117": "ALL", "01109": "ALL", "01213": "ALL", "00660": "ALL",
    "05203": {"D6": {"1-3", "7+"}},
    "01174": {"D6": {"1-3"}, "D1": {"09", "08", "07"}},
    "01184": {"D2": {"ダート"}, "D6": {"7+"}},
    "01171": {"D7": {"08|芝"}, "D1": {"08"}, "D2": {"芝"}},
    "01217": {"D6": {"7+"}},
    "01150": {"D7": {"06|芝"}, "D1": {"06"}, "D2": {"芝"}},
    "01162": {"D2": {"ダート"}, "D6": {"7+"}}, "01153": {"D2": {"ダート"}, "D6": {"7+"}}, "01167": {"D2": {"ダート"}, "D6": {"7+"}},
    "01034": {"D4": {"前"}},
    "01179": {"D1": {"06", "05", "08"}},
    "01186": {"D2": {"ダート"}},
    "01220": {"D6": "ALL"}, "01126": {"D6": "ALL"}, "01091": {"D6": "ALL"}, "01115": {"D6": "ALL"}, "01157": {"D6": "ALL"},
    "01088": {"D6": "ALL"},
    "01122": {"D2": {"芝", "ダート"}, "D6": {"1-3"}},
    "05339": {"D2": {"芝"}},
    "01160": {"D1": {"04", "06", "05"}},
    "01163": {"D4": "ALL", "D2": {"ダート"}, "D6": {"7+"}},
    "00666": {"D3": {"<=1200"}, "D1": {"02"}, "D2": {"芝", "ダート"}, "D8": {"芝|1700-2000", "芝|>=2100"}, "D6": "ALL"},
    "01154": {"D6": {"7+"}},
    "01170": {"D1": {"06"}, "D4": "ALL"},
    "01140": {"D2": {"ダート"}, "D1": {"02"}},
}


def is_known(jid: str, dim: str, level: str) -> bool:
    k = KNOWN.get(jid)
    if k is None:
        return False
    if k == "ALL":
        return True

    def hit(d, lv):
        s = k.get(d)
        return s == "ALL" or (s is not None and lv in s)
    if hit(dim, level):
        return True
    if dim == "D7":
        tr, sf = level.split("|")
        return hit("D1", tr) or hit("D2", sf)
    if dim == "D8":
        sf, db = level.split("|")
        return hit("D2", sf) or hit("D3", db)
    return False


class JCState:
    """騎手 × 水準の超過の累積(前の日まで)。update_day は日の終わりにだけ呼ぶ。"""

    def __init__(self):
        self.k = {d: K_DEFAULT for d in DIMS} | {"all": K_DEFAULT}
        self.tot = [0, 0.0]
        self.lvl = defaultdict(lambda: [0, 0.0])  # (D, 水準) → [n, Σe]
        self.j_all = defaultdict(lambda: [0, 0.0])  # 騎手 → [n, Σ(e − 全体の平均)]
        self.j_d = defaultdict(lambda: [0, 0.0])  # (騎手, D) → [n, Σ e_c]
        self.cell = defaultdict(lambda: [0, 0.0])  # (騎手, D, 水準) → [n, Σ e_c]

    def overall(self) -> float:
        return self.tot[1] / self.tot[0] if self.tot[0] else 0.0

    def level_mean(self, d, lv) -> float:
        n, s = self.lvl.get((d, lv), (0, 0.0))
        return s / n if n else self.overall()

    def main_effect(self, d, lv) -> float:
        n, s = self.lvl.get((d, lv), (0, 0.0))
        return (s - n * self.overall()) / (n + K_LVL)

    def features(self, jid: str, levels: tuple) -> np.ndarray:
        """[jc_all, jc_comp, jc_D1..D8]。"""
        n, s = self.j_all.get(jid, (0, 0.0))
        jc_all = s / (n + self.k["all"]) if n else 0.0
        out = []
        for d, lv in zip(DIMS, levels):
            nj, sj = self.j_d.get((jid, d), (0, 0.0))
            nc, sc = self.cell.get((jid, d, lv), (0, 0.0))
            out.append(0.0 if (nc == 0 or nj == 0) else (sc / nc - sj / nj) * nc / (nc + self.k[d]))
        return np.array([jc_all, float(np.mean(out)), *out])

    def update_day(self, rides: list[tuple]) -> None:
        """rides: [(騎手, 水準のタプル, e)]。中心化はその日より前の平均で。"""
        o = self.overall()
        means = {(d, lv): self.level_mean(d, lv) for _, levels, _ in rides for d, lv in zip(DIMS, levels)}
        for jid, levels, e in rides:
            self.j_all[jid][0] += 1
            self.j_all[jid][1] += e - o
            for d, lv in zip(DIMS, levels):
                ec = e - means[(d, lv)]
                self.j_d[(jid, d)][0] += 1
                self.j_d[(jid, d)][1] += ec
                self.cell[(jid, d, lv)][0] += 1
                self.cell[(jid, d, lv)][1] += ec
        for jid, levels, e in rides:
            self.tot[0] += 1
            self.tot[1] += e
            for d, lv in zip(DIMS, levels):
                self.lvl[(d, lv)][0] += 1
                self.lvl[(d, lv)][1] += e


def estimate_k(rides: list[tuple]) -> dict:
    """2020 年の騎乗 [(騎手, 水準, e)] で次元ごとに k = σ²/τ²(13.1)。"""
    out = {}
    e_all = np.array([r[2] for r in rides])
    if len(e_all) == 0:
        return {d: {"k": K_DEFAULT, "tau2": None} for d in (*DIMS, "all")}
    o = e_all.mean()
    # 騎手全体
    by_j = defaultdict(list)
    for jid, _, e in rides:
        by_j[jid].append(e - o)
    out["all"] = _k_from_groups([v for v in by_j.values() if len(v) >= K_MIN_CELL])
    for i, d in enumerate(DIMS):
        lvl = defaultdict(list)
        for _, levels, e in rides:
            lvl[levels[i]].append(e)
        lm = {k: float(np.mean(v)) for k, v in lvl.items()}
        jm = defaultdict(list)
        cells = defaultdict(list)
        for jid, levels, e in rides:
            ec = e - lm[levels[i]]
            jm[jid].append(ec)
            cells[(jid, levels[i])].append(ec)
        groups, offs = [], []
        for (jid, lv), v in cells.items():
            if len(v) >= K_MIN_CELL:
                groups.append(v)
                offs.append(float(np.mean(jm[jid])))
        out[d] = _k_from_groups(groups, offs)
    return out


def _k_from_groups(groups, offs=None) -> dict:
    """groups: セルごとの値のリスト、offs: セルごとに引く値(騎手全体の平均。条件別のとき)。"""
    if len(groups) < 5:
        return {"k": K_DEFAULT, "tau2": None, "cells": len(groups), "note": "セルが少ない"}
    means = np.array([np.mean(g) for g in groups])
    if offs is not None:
        means = means - np.array(offs)
    ns = np.array([len(g) for g in groups], float)
    ss = sum(((np.array(g) - np.mean(g)) ** 2).sum() for g in groups)
    sigma2 = ss / max(1.0, ns.sum() - len(groups))
    tau2 = float(np.var(means) - np.mean(sigma2 / ns))
    k = sigma2 / tau2 if tau2 > 0 else K_DEFAULT
    return {"k": float(k), "tau2": tau2, "sigma2": float(sigma2), "cells": len(groups),
            "note": None if tau2 > 0 else "本当のばらつきを確認できない(τ² ≤ 0)"}


# ---- データを作る -------------------------------------------------------------------
class Race:
    __slots__ = ("race_id", "date", "keys", "finish", "horse_numbers", "X", "a1", "exp3", "qwin", "top3", "jid", "levels",
                 "jc", "L", "jc_odd", "jc_even", "surface", "distance")


def build(end: str, market_fit: tuple | None = None, refresh: bool = False) -> tuple[list[Race], dict, list]:
    """(Dev 以降のレース, 2020 年で決めた k, 2021 以降の騎乗 [(日付, 騎手, 水準, e, exp3)])。"""
    if end > LAST_ALLOWED:
        raise RuntimeError("2026 は読まない(v3 の最終の検証の期間)")
    tag = "fixed" if market_fit is None else f"fit{market_fit[0][:4]}_{market_fit[1][:4]}"
    cache = CACHE_DIR / f"phase43_rows_{end}_{tag}.pkl"
    if cache.exists() and not refresh:
        return pickle.loads(cache.read_bytes())
    conn = materialize(end=end)
    hr = ha.load_races(conn, end=end)
    if market_fit is None:
        ha.market(hr, fit_period=DEV, fixed=json.loads(P37.read_text(encoding="utf-8"))["market"])
    else:
        ha.market(hr, fit_period=market_fit)
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    meta = {rid: (tr, sf, dist, cond, conds, name) for rid, tr, sf, dist, cond, conds, name in conn.execute(
        "SELECT race_id, track_code, surface, distance_m, track_condition, conditions, race_name FROM races")}
    jid_of = {(rid, hid): j for rid, hid, j in conn.execute("SELECT race_id, horse_id, jockey_id FROM entries")}
    score = HorseRaceAdvisor().score  # 本番の既定(cli.py の feature_weights="general")
    hist = m2.HorseHistoryV2()
    jc, jo, je = JCState(), JCState(), JCState()
    burn_rides, dev_rides = [], []
    k_info = None
    out: list[Race] = []
    for di, (d, race_ids) in enumerate(m2._races_by_date(conn)):
        if d >= DEV[0] and k_info is None:
            k_info = estimate_k(burn_rides)
            for st in (jc, jo, je):
                st.k = {kk: v["k"] for kk, v in k_info.items()}
        loaded, day_rides = [], []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
            tr, sf, dist, cond, conds, name = meta[rid]
            if m2.is_jump_race(conds) or m2.is_debut_race(conds) or "新馬" in (name or "") or sf not in ("芝", "ダート"):
                continue
            runners, _ = m2.split_runners(entries)
            rkeys = [k for k, e in zip(keys, entries) if e in runners]
            m = mk.get(rid)
            if m is None or set(m) != set(rkeys) or len(rkeys) < 5 or len(set(rkeys)) != len(rkeys) \
                    or not all(e.get("horse_number") for e in runners):
                continue
            finish = [e.get("finish_position") or m2.DNF_POSITION for e in runners]
            feats = hist.features_for_race(race, runners, rkeys)
            pos3 = np.array([f["pos3_pred"] for f in feats])
            styles = style_levels(pos3)
            qwin = np.array([m[k][1] for k in rkeys])
            prank = np.argsort(np.argsort(-qwin, kind="stable"), kind="stable") + 1
            exp3 = np.array([m[k][0] for k in rkeys])
            top3 = np.array([1.0 if f <= 3 else 0.0 for f in finish])
            jids = [str(jid_of.get((rid, k)) or "") for k in rkeys]
            lv = [levels_of(tr, sf, dist, cond, int(pr), st) for pr, st in zip(prank, styles)]
            for j, L, y, ex in zip(jids, lv, top3, exp3):
                if j:
                    day_rides.append((j, L, float(y - ex)))
                    if BURN[0] <= d <= BURN[1]:
                        burn_rides.append((j, L, float(y - ex)))
                    elif d >= DEV[0]:
                        dev_rides.append((d, j, L, float(y - ex), float(ex)))
            if d < DEV[0] or finish.count(1) != 1:
                continue
            r = Race()
            r.race_id, r.date, r.keys = rid, d, rkeys
            r.finish = dict(zip(rkeys, finish))
            r.horse_numbers = {k: e["horse_number"] for k, e in zip(rkeys, runners)}
            r.X = np.array([[f[nm] for nm in hp.V2N] for f in feats], dtype=float)
            r.a1 = np.array([score({n: f[n] for n in m2.A1_FEATURES}) for f in feats])
            r.exp3, r.qwin, r.top3, r.jid, r.levels = exp3, qwin, top3, jids, lv
            r.jc = np.array([jc.features(j, L) for j, L in zip(jids, lv)])
            r.L = np.array([[jc.main_effect(dd, x) for dd, x in zip(DIMS, L)] for L in lv])
            r.jc_odd = np.array([jo.features(j, L)[:2] for j, L in zip(jids, lv)])
            r.jc_even = np.array([je.features(j, L)[:2] for j, L in zip(jids, lv)])
            r.surface, r.distance = sf, dist
            out.append(r)
        hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
        jc.update_day(day_rides)
        (jo if di % 2 else je).update_day(day_rides)
    res = (out, k_info or {}, dev_rides)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(res))
    return res


# ---- 層 G のモデル -------------------------------------------------------------------
def model_X(r: Race, kind: str, use_L: bool = True) -> np.ndarray:
    cols = [hp.mkt_cols(r)]
    if use_L:
        cols.append(r.L)
    if kind in ("M2", "M4", "M2a", "M4_8"):
        cols.append(r.a1[:, None])
    if kind in ("V2", "V4"):
        cols.append(r.X)
    if kind in ("M3", "M4", "V4"):
        cols.append(r.jc[:, :2])
    if kind == "M2a":
        cols.append(r.jc[:, :1])
    if kind == "M4_8":
        cols.append(np.hstack([r.jc[:, :1], r.jc[:, 2:]]))
    return np.hstack(cols)


def period(races, p):
    return [r for r in races if p[0] <= r.date <= p[1]]


def fit_kind(train, kind, use_L=True, finishes=None, w0=None):
    Xs = [model_X(r, kind, use_L) for r in train]
    return hp.fit_cl(hp.stack(train, Xs, finishes), w0=w0)


def eval_ll(model, ev, kind, ys=None, use_L=True):
    ys = ys if ys is not None else [r.top3 for r in ev]
    ps = hp.top3_probs(model, [model_X(r, kind, use_L) for r in ev])
    return np.array([hp.binary_ll(p, y).sum() for p, y in zip(ps, ys)]), ps


def gain(ll_a, ll_b, ev, rows=None, n_boot=N_BOOT) -> dict:
    """a → b で損失がどれだけ減るか(1頭あたり ×1000、正 = b が良い)。"""
    sel = np.arange(len(ev)) if rows is None else rows
    den = np.array([len(ev[i].keys) for i in sel], float)
    bb, nb = hp.day_blocks([ev[i].date for i in sel])
    r = hp.ratio_ci((ll_a - ll_b)[sel] * 1000, den, bb, nb, 0, n_boot)
    return {"gain_x1000": r["est"], "ci95": r["ci95"], "ci90": r["ci90"], "p_two_sided": r["p_two_sided"],
            "races": int(len(sel)), "horses": int(den.sum())}


# ---- 層 C のセル --------------------------------------------------------------------
def cells_of(rides: list[tuple]) -> dict:
    """rides: [(日付, 騎手, 水準, e, exp3)] → {(騎手, D, 水準): [行の番号]}(基準を満たすセルだけ)。"""
    jn = defaultdict(int)
    for _, j, _, _, _ in rides:
        jn[j] += 1
    idx = defaultdict(list)
    for i, (_, j, L, _, _) in enumerate(rides):
        if jn[j] < MIN_JOCKEY:
            continue
        for d, lv in zip(DIMS, L):
            idx[(j, d, lv)].append(i)
    ex = np.array([r[4] for r in rides])
    return {k: v for k, v in idx.items() if len(v) >= MIN_CELL and ex[v].sum() >= MIN_EXP}


def wcorr(a, b, w) -> float | None:
    a, b, w = np.asarray(a, float), np.asarray(b, float), np.asarray(w, float)
    if len(a) < 3:
        return None
    ma, mb = np.average(a, weights=w), np.average(b, weights=w)
    cov = np.average((a - ma) * (b - mb), weights=w)
    va, vb = np.average((a - ma) ** 2, weights=w), np.average((b - mb) ** 2, weights=w)
    return float(cov / math.sqrt(va * vb)) if va > 0 and vb > 0 else None


def cell_stability(rides, cells) -> dict:
    """前半/後半・奇数日/偶数日の相関(まとめの値だけを返す。セルごとの値は返さない)。"""
    e = np.array([r[3] for r in rides])
    dates = [r[0] for r in rides]
    days = sorted(set(dates))
    dpos = {d: i for i, d in enumerate(days)}
    j_all = defaultdict(list)
    for i, r in enumerate(rides):
        j_all[r[1]].append(i)
    out = {}
    for nm, split in (("前半(2021〜22)/後半(2023〜24)", lambda i: dates[i] <= "2022-12-31"),
                      ("奇数日/偶数日", lambda i: dpos[dates[i]] % 2 == 1)):
        a, b, w, ia, ib = [], [], [], [], []
        for (j, d, lv), ix in cells.items():
            h1 = [i for i in ix if split(i)]
            h2 = [i for i in ix if not split(i)]
            if len(h1) < MIN_HALF or len(h2) < MIN_HALF:
                continue
            ja1 = [i for i in j_all[j] if split(i)]
            ja2 = [i for i in j_all[j] if not split(i)]
            a.append(e[h1].mean())
            b.append(e[h2].mean())
            ia.append(e[h1].mean() - e[ja1].mean())
            ib.append(e[h2].mean() - e[ja2].mean())
            w.append(min(len(h1), len(h2)))
        if len(a) < MIN_STAB_CELLS:
            out[nm] = {"cells": len(a), "r_excess": None, "r_interaction": None, "note": "件数不足"}
        else:
            out[nm] = {"cells": len(a), "r_excess": wcorr(a, b, w), "r_interaction": wcorr(ia, ib, w)}
    return out


def cell_tests(rides, cells, n_boot=N_BOOT) -> list[dict]:
    e = np.array([r[3] for r in rides])
    blocks, nb = hp.day_blocks([r[0] for r in rides])
    keys = list(cells)
    S = np.zeros((nb, len(keys)))
    N = np.zeros((nb, len(keys)))
    for c, k in enumerate(keys):
        ix = np.array(cells[k])
        np.add.at(S[:, c], blocks[ix], e[ix])
        np.add.at(N[:, c], blocks[ix], 1.0)
    rng = np.random.default_rng(0)
    bs = []
    for cnt in hp.boot_counts(nb, rng, n_boot):
        bs.append((cnt @ S) / np.clip(cnt @ N, 1e-9, None))
    bs = np.vstack(bs)
    est = S.sum(0) / N.sum(0)
    res = []
    for c, (j, d, lv) in enumerate(keys):
        v = bs[:, c]
        res.append({"jockey_id": j, "dim": d, "level": lv, "n": int(N[:, c].sum()), "excess_pt": float(est[c] * 100),
                    "ci95_pt": [float(np.quantile(v, 0.025) * 100), float(np.quantile(v, 0.975) * 100)],
                    "p_two_sided": float(min(1.0, 2 * min((v <= 0).mean(), (v >= 0).mean()))),
                    "known": is_known(j, d, lv)})
    return res


# ---- 検出力 -------------------------------------------------------------------------
def power_sims(races) -> dict:
    tr, ev = period(races, G_TRAIN), period(races, G_EVAL)
    allr = tr + ev
    base = fit_kind(tr, "M2")
    S_all = np.concatenate([hp.scores(base, model_X(r, "M2")) for r in allr])
    sizes = np.array([len(r.keys) for r in allr])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    race_of = np.repeat(np.arange(len(allr)), sizes)
    z = np.concatenate([r.jc[:, 1] for r in allr])
    z = (z - z.mean()) / (z.std() or 1.0)
    ntr = len(tr)
    bev, nbev = hp.day_blocks([r.date for r in ev])
    X4tr = [model_X(r, "M4") for r in tr]
    Xatr = [model_X(r, "M2a") for r in tr]
    X2tr = [model_X(r, "M2") for r in tr]
    X2ev, X4ev, Xaev = [model_X(r, "M2") for r in ev], [model_X(r, "M4") for r in ev], [model_X(r, "M2a") for r in ev]
    w4 = np.concatenate([base["coef"], np.zeros(X4tr[0].shape[1] - len(base["coef"]))])
    wa = np.concatenate([base["coef"], np.zeros(Xatr[0].shape[1] - len(base["coef"]))])
    m4s, mas = np.vstack(X4tr), np.vstack(Xatr)
    mean4, std4, meana, stda = m4s.mean(0), m4s.std(0), mas.mean(0), mas.std(0)

    # 効果の大きさ: 評価年の Δp の上位・下位 10% の平均が ±1pt になる delta(決定的に計算)
    ev_off = starts[ntr]

    def mean_abs_tail(delta):
        dps = []
        for i, r in enumerate(ev):
            s0 = S_all[starts[ntr + i]:starts[ntr + i] + sizes[ntr + i]]
            zz = z[starts[ntr + i]:starts[ntr + i] + sizes[ntr + i]]
            p0 = hp.harville_top3(np.exp(s0 - s0.max()) / np.exp(s0 - s0.max()).sum())
            s1 = s0 + delta * zz
            p1 = hp.harville_top3(np.exp(s1 - s1.max()) / np.exp(s1 - s1.max()).sum())
            dps.append(p1 - p0)
        dp = np.concatenate(dps)
        hi, lo = dp >= np.quantile(dp, 0.9), dp <= np.quantile(dp, 0.1)
        return (dp[hi].mean() - dp[lo].mean()) / 2
    a0 = mean_abs_tail(0.1)
    delta = 0.1 * 0.01 / a0 if a0 > 1e-9 else 0.1

    def one(rng, dl):
        fin = hp.sample_top3(S_all + dl * z, race_of, starts, rng)
        ftr, fev = fin[:ntr], fin[ntr:]
        m2_ = hp.fit_cl(hp.stack(tr, X2tr, ftr), w0=base["coef"])
        m4_ = hp.fit_cl(hp.stack(tr, X4tr, ftr), w0=w4, mean=mean4, std=std4)
        ma_ = hp.fit_cl(hp.stack(tr, Xatr, ftr), w0=wa, mean=meana, std=stda)
        ys = hp.top3_from_finishes(ev, fev)
        p2, p4, pa = hp.top3_probs(m2_, X2ev), hp.top3_probs(m4_, X4ev), hp.top3_probs(ma_, Xaev)
        l2 = np.array([hp.binary_ll(p, y).sum() for p, y in zip(p2, ys)])
        l4 = np.array([hp.binary_ll(p, y).sum() for p, y in zip(p4, ys)])
        la = np.array([hp.binary_ll(p, y).sum() for p, y in zip(pa, ys)])
        den = np.array([len(y) for y in ys], float)
        gb, sb = hp._quick_se(l2 - l4, den, bev, nbev)
        gc, sc = hp._quick_se(la - l4, den, bev, nbev)
        return gb * 1000, sb * 1000, gc * 1000, sc * 1000

    def many(rng, dl, n, label):
        res = []
        for i in range(n):
            res.append(one(rng, dl))
            if (i + 1) % 10 == 0:
                print(f"[sim] {label} {i + 1}/{n}", file=sys.stderr, flush=True)
        return np.array(res)

    rng = np.random.default_rng(0)
    null = many(rng, 0.0, N_NULL, "null")
    inj = many(rng, delta, N_INJECT, "inject")
    return {"delta": float(delta), "null_GB_mean_x1000": float(null[:, 0].mean()), "null_GB_sd_x1000": float(null[:, 0].std()),
            "GB_mde_x1000": float(2.8 * null[:, 0].std()), "null_GB_false_pass": float((null[:, 0] - 1.96 * null[:, 1] > 0).mean()),
            "null_GC_sd_x1000": float(null[:, 2].std()), "GC_mde_x1000": float(2.8 * null[:, 2].std()),
            "inject_GB_gain_mean_x1000": float(inj[:, 0].mean()), "inject_GC_gain_mean_x1000": float(inj[:, 2].mean()),
            "GB_power": float((inj[:, 0] - 1.96 * inj[:, 1] > 0).mean()), "GC_power": float((inj[:, 2] - 1.96 * inj[:, 3] > 0).mean()),
            "n_null": N_NULL, "n_inject": N_INJECT, "note": "効果は jc_comp に入れた(評価年の Δp の上位・下位 10% で ±1pt)"}


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


# ---- --counts -----------------------------------------------------------------------
def run_counts() -> dict:
    races, k_info, rides = build(DEV[1])
    cells = cells_of(rides)
    by_dim = defaultdict(list)
    for (j, d, lv) in cells:
        by_dim[d].append(j)
    dims = {d: {"name": DIM_NAMES[d], "cells": len(by_dim[d]), "jockeys": len(set(by_dim[d])),
                "known_cells": sum(1 for (j, dd, lv) in cells if dd == d and is_known(j, dd, lv)),
                "status": "検定する" if len(set(by_dim[d])) >= MIN_JOCKEYS_DIM else "判定不能(騎手が 10 人未満)"} for d in DIMS}
    stab = cell_stability(rides, cells)
    rr = [r for r in races if DEV[0] <= r.date <= DEV[1]]
    jo = np.concatenate([r.jc_odd for r in rr])
    je = np.concatenate([r.jc_even for r in rr])
    rel = {"jc_all": float(np.corrcoef(jo[:, 0], je[:, 0])[0, 1]), "jc_comp": float(np.corrcoef(jo[:, 1], je[:, 1])[0, 1])}
    split = stab["奇数日/偶数日"]
    layer_c = "検定する" if (split.get("r_excess") is not None and split["r_excess"] >= REL_MIN) else \
        ("判定不能(件数不足)" if split.get("r_excess") is None else "探索(折半の相関が 0.2 未満。BH の結果を OOS に送らない)")
    out = {"commit": ml.git_head(), "rides_dev": len(rides), "races_dev": len(rr), "horses_dev": int(sum(len(r.keys) for r in rr)),
           "jockeys_ge300": len({j for (j, d, lv) in cells}), "k": k_info, "dims": dims, "cells_total": len(cells),
           "cells_known": sum(1 for c in cells if is_known(*c)), "layer_C_stability(まとめの値だけ)": stab, "layer_C_status": layer_c,
           "layer_G_reliability": rel,
           "GA_GB_status": "検定する" if rel["jc_all"] >= REL_MIN else "探索(jc_all の信頼性が 0.2 未満)",
           "GC_status": "検定する" if rel["jc_comp"] >= REL_MIN else "探索(jc_comp の信頼性が 0.2 未満)"}
    out["power"] = power_sims(races)
    out["layer_G_test_allowed"] = out["power"]["GB_power"] >= POWER_MIN
    out["power_note"] = "80% 未満は判定不能になり得る" if out["power"]["GB_power"] < 0.8 else None
    _write("counts.json", out)
    return out


# ---- --dev --------------------------------------------------------------------------
def practical(p0, p1, y) -> dict:
    dp = p1 - p0
    hi, lo = dp >= np.quantile(dp, 0.9), dp <= np.quantile(dp, 0.1)
    out = {"mean_abs_dp_pt": float(np.abs(dp).mean() * 100)}
    for nm, sel in (("上げた側", hi), ("下げた側", lo)):
        mdp = float(dp[sel].mean())
        real = y[sel] - p0[sel]
        se = float(real.std() / math.sqrt(sel.sum()))
        out[nm] = {"n": int(sel.sum()), "mean_dp_pt": mdp * 100, "realized_pt": float(real.mean() * 100),
                   "realized_ci95_pt": [float((real.mean() - 1.96 * se) * 100), float((real.mean() + 1.96 * se) * 100)],
                   "i_ok": abs(mdp) >= 0.01, "ii_ok": bool(real.mean() * np.sign(mdp) >= 0.5 * abs(mdp))}
    return out


def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    races, k_info, rides = build(DEV[1])
    tr, ev = period(races, G_TRAIN), period(races, G_EVAL)
    kinds = ("M1", "M2", "M3", "M4", "M2a", "M4_8", "V2", "V4")
    ll, pr = {}, {}
    for k in kinds:
        ll[k], pr[k] = eval_ll(fit_kind(tr, k), ev, k)
    for k in ("M1", "M3"):
        ll[k + "_noL"], _ = eval_ll(fit_kind(tr, k, use_L=False), ev, k, use_L=False)
    GA, GB, GC = gain(ll["M1"], ll["M3"], ev), gain(ll["M2"], ll["M4"], ev), gain(ll["M2a"], ll["M4"], ev)
    seq = {"G-A": GA, "G-B": GB, "G-C": GC}
    gates = {"G-A": cnt["GA_GB_status"] == "検定する" and cnt["layer_G_test_allowed"],
             "G-B": cnt["GA_GB_status"] == "検定する" and cnt["layer_G_test_allowed"],
             "G-C": cnt["GC_status"] == "検定する" and cnt["layer_G_test_allowed"]}
    alive = True
    for nm in ("G-A", "G-B", "G-C"):
        g = seq[nm]
        if not gates[nm]:
            g["status"] = "探索(counts の決まり。検定しない)"
            g["pass"] = None
            alive = False
            continue
        if not alive:
            g["status"] = "前の段が通らないため検定しない(数値は参考)"
            g["pass"] = None
            continue
        g["pass"] = bool(g["p_two_sided"] < 0.05 and g["gain_x1000"] > 0)
        g["status"] = "検定した"
        alive = g["pass"]
    y = np.concatenate([r.top3 for r in ev])
    p2, p4 = np.concatenate(pr["M2"]), np.concatenate(pr["M4"])
    prac = practical(p2, p4, y)
    cs2, cs4 = hp.calib_slope(p2, y), hp.calib_slope(p4, y)
    calib = {"slope_M2": cs2, "slope_M4": cs4, "worsening": abs(1 - cs4) - abs(1 - cs2)}
    # 年ごとの向き(学習 2021〜22 → 評価 2023)
    tr_y, ev_y = period(races, Y_TRAIN), period(races, Y_EVAL)
    l2y, _ = eval_ll(fit_kind(tr_y, "M2"), ev_y, "M2")
    l4y, _ = eval_ll(fit_kind(tr_y, "M4"), ev_y, "M4")
    year = gain(l2y, l4y, ev_y, n_boot=1000)
    ref = {"M2_vs_M1(A1 の増分)": gain(ll["M1"], ll["M2"], ev), "V2_vs_M1(v2 の 41 特徴の増分)": gain(ll["M1"], ll["V2"], ev),
           "V4_vs_V2(v2 の 41 特徴に対する騎手条件)": gain(ll["V2"], ll["V4"], ev),
           "M4_8_vs_M2a(8 列版の条件別)": gain(ll["M2a"], ll["M4_8"], ev),
           "M2a_vs_M2(騎手全体だけ)": gain(ll["M2"], ll["M2a"], ev),
           "M3_vs_M1_主効果なし": gain(ll["M1_noL"], ll["M3_noL"], ev),
           "ll_per_horse": {k: float(v.sum() / sum(len(r.keys) for r in ev)) for k, v in ll.items()}}
    # 既知の騎手の騎乗を除いた参考は OOS で出す(Dev の層 G は全騎乗)
    # 市場の物差しを 2020〜2023 で推定し直した感度
    races_s, _, _ = build(DEV[1], market_fit=("2020-01-01", "2023-12-31"))
    trs, evs = period(races_s, G_TRAIN), period(races_s, G_EVAL)
    l2s, _ = eval_ll(fit_kind(trs, "M2"), evs, "M2")
    l4s, _ = eval_ll(fit_kind(trs, "M4"), evs, "M4")
    sens_market = gain(l2s, l4s, evs, n_boot=1000)
    # 層 C
    cells = cells_of(rides)
    tests = cell_tests(rides, cells)
    adj = ml.bh({i: t["p_two_sided"] for i, t in enumerate(tests)})
    for i, t in enumerate(tests):
        t["p_bh"] = adj[i]
    passed = [t for t in tests if t["p_bh"] < 0.05]
    send = cnt["layer_C_status"] == "検定する"
    # 通ったセルの交互作用(記述だけ)
    e = np.array([r[3] for r in rides])
    jidx = defaultdict(list)
    for i, r in enumerate(rides):
        jidx[r[1]].append(i)
    for t in passed:
        t["interaction_pt(記述)"] = float((e[cells[(t["jockey_id"], t["dim"], t["level"])]].mean() - e[jidx[t["jockey_id"]]].mean()) * 100)
    layer_c = {"cells": len(tests), "bh_pass": len(passed), "bh_pass_unknown": sum(1 for t in passed if not t["known"]),
               "status": cnt["layer_C_status"], "send_to_oos": bool(send and passed),
               "passed_cells": passed,
               "excess_dist_pt": [float(x) for x in np.quantile([t["excess_pt"] for t in tests], [0.05, 0.5, 0.95])],
               "min_p": float(min(t["p_two_sided"] for t in tests))}
    if not passed:
        layer_c["verdict"] = "探索(BH 後に残るセルなし。1セル単位では確認できない)"
    elif not send:
        layer_c["verdict"] = "探索(安定性の決まりにより OOS に送らない)"
    else:
        layer_c["verdict"] = "BH で残ったセルを固定(OOS で確認、ユーザーの確認の後)"
    # 層 G の判定
    crit = {"G-A": GA.get("pass"), "G-B": GB.get("pass"), "G-C": GC.get("pass"),
            "実用(i)": prac["上げた側"]["i_ok"] and prac["下げた側"]["i_ok"],
            "実用(ii)": prac["上げた側"]["ii_ok"] and prac["下げた側"]["ii_ok"],
            "実用(iii)校正": calib["worsening"] <= 0.05, "年ごとの向き(2023)": year["gain_x1000"] > 0}
    if GA.get("pass") is None and gates["G-A"] is False:
        verdict = "探索(counts の決まり)"
    elif not GA.get("pass"):
        verdict = "今回のデータからは、騎手の情報が市場に対して追加の情報を持つことを確認できない"
    elif not GB.get("pass"):
        verdict = "市場に対しては情報を持つが、A1 に対する追加は確認できない"
    elif not GC.get("pass"):
        verdict = "騎手全体としての超過は情報を持つが、条件別の得意は確認できない(H10 としては不採用。騎手全体は別の仮説として記録)"
    elif all(v for v in crit.values()):
        verdict = "Dev を通過(OOS 2025 はユーザーの確認の後)"
    else:
        verdict = "G-A〜G-C は通ったが、実用・年ごとの向きの基準を満たさない(不採用。理由は criteria)"
    out = {"commit": ml.git_head(), "k": k_info, "G": seq, "practical": prac, "calibration": calib, "year_check_2023": year,
           "reference": ref, "sensitivity_market_2020_2023": sens_market, "criteria_layer_G": crit, "verdict_layer_G": verdict,
           "layer_C": layer_c,
           "note": "層 G: 学習 2021〜2023 → 評価 2024、3着内の対数損失(1頭あたり ×1000、正 = 改善)。層 C: Dev 2021〜2024 の超過(pt)、"
                   "全セルで BH。A1 は本番の既定の重み(general)。"}
    _write("dev.json", out)
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    elif "--build" in argv:
        rs, k, rides = build(DEV[1], refresh=True)
        res = {"races": len(rs), "rides": len(rides), "k": k}
    else:
        print(__doc__)
        return
    print(json.dumps(res, ensure_ascii=False, indent=1, default=float)[:15000])


if __name__ == "__main__":
    import h010_jockey_condition as _mod  # キャッシュ(pickle)のクラスをモジュール名で保存するため

    _mod.main(sys.argv[1:])
