"""M003(H025)特徴量の群の比較(探索、Stage 1。P-有望は付けない)。

設計: reports/phase55_feature_group_comparison_design.md(9章)・phase56(7章)・phase57(11章)・phase58(5章・8章・9章)。
- 9 群(G1〜G9、v2 の 41 特徴をすべて1つずつ)。版は 30:
    モデルだけ: 全部・各群を除く(10) / 市場 + モデル: 市場だけ・市場 + 全部・市場 + 各群を除く(11) / 市場 + 各群だけ(9)
- 主: 市場 + モデルで群を除く比較 Δ_g = LL(市場 + 群 g を除く) − LL(市場 + 全部)(正 = 市場 + 他の群に無い、その群の独自の情報)。
  副: 群を足す比較 Δ+_g = LL(市場だけ) − LL(市場 + 群 g)(正 = 市場に対する追加の情報)。モデルだけの系は記述だけ。
  「織り込み済み」は差の差 Δ(モデルだけ) − Δ(市場 + モデル) の区間が 0 を含まないときだけ書く。
- LL は1頭あたりの3着内の二値の対数損失(報告は ×1000)。勝率の対数損失(1レースあたり)は別に出す(片方の結果を他方に当てはめない)。
- 市場の項: q = 確定単勝オッズの逆数の正規化。log q の制限つき3次スプライン(節 5 つ、学習の側の分位点)+ log q × 頭数 + log q × ダート。
- 学習: model_v2.fit_conditional_logit(着の重み (1, 0.5, 0.25)、L2 0.001)。τ・λ2・λ3 は各版・各折の学習の側で当てはめ直す:
  学習の年の最後の年を取り分け、残りの年で学習 → 取り分けた年で τ(勝ち馬)→ λ2・λ3(τ の後)。その後、学習の年の全部で学習し直す。
- 折: 年を1つずつ残す 4 折(2021〜2024)。主の評価は 2021〜2023 の3折をまとめた物、2024 は参考(群の選定と重なる)。
  感度: 2021〜22 で学習 → 2023 で評価(時点の順を守る)。評価の折が 2,000R 未満なら結論に使わない。
- 評価の行: build_dataset の行で 2021-01-01〜2024-12-31、出走した全馬に確定単勝オッズがあるレースだけ(全版で共通)。
- 区間: 開催日ブロックのブートストラップ(10,000 回、seed 0、分位点)。95% と、主の 9 本の Bonferroni(α/9)の区間。
  Holm は参考だけ(α は使わない)。順位は主だけで決める。
- M: `--counts` で、市場だけの版の3着内の確率 p(評価の行の着順は使わない。λ は学習の側の着順で推定)から、
  p が 0.05〜0.8 の馬で、上げた側 10%・下げた側 10% が Δp = 0.01 動いたときの厳密なベルヌーイの KL の平均として固定する。
- 読み込みは scripts/db_window.load_window("2020-01-01", "2024-12-31")(2025 年以降は読まない)。v3 と双方向で流用しない。
- 凍結の対象(src/keiba_ai・config)は変えない。train_and_evaluate は呼ばない。前後で model_freeze のハッシュを照合する。

使い方:
  python scripts/m003_group_compare.py --counts   件数・M の固定・所要時間(性能は出さない)
  python scripts/m003_group_compare.py --run      本番(1回だけ。counts.json が必要)
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.probabilities import apply_temperature, compute_finish_probabilities, fit_place_lambdas, fit_temperature  # noqa: E402

LOAD = ("2020-01-01", "2024-12-31")
YEARS = ("2021", "2022", "2023", "2024")
PRIMARY = ("2021", "2022", "2023")
SENS = (("2021", "2022"), "2023")
L2 = 0.001
STAGE = (1.0, 0.5, 0.25)
N_BOOT = 10_000
SEED = 0
KNOT_Q = (0.05, 0.275, 0.5, 0.725, 0.95)
MIN_FOLD_RACES = 2000
M_P_RANGE = (0.05, 0.8)
M_DP = 0.01
M_F = 0.10
MOVE_PT = 0.01
MOVE_SHARE = 0.10
ODDS_BANDS = ((1.0, 5.0), (5.0, 20.0), (20.0, math.inf))
OUT_DIR = ROOT / "reports" / "m003_logs"
FREEZE = ROOT / "reports" / "model_freeze.json"

GROUPS = {
    "G1": ("mkt_log_mean3", "pop_norm_mean3", "mkt_missing"),
    "G2": ("margin_mean3", "margin_missing", "l3f_rank_mean3", "finish_mean5", "finish_best5", "dnf_rate5", "recent_form"),
    "G3": ("time_index", "fig_last", "fig_best3", "fig_mean3", "fig_missing"),
    "G4": ("jockey_top3", "trainer_top3", "jockey_score"),
    "G5": ("pos3_pred", "pos4_pred", "pace_x_pos", "lone_speed", "course_style_adv", "style_fit", "pace_style"),
    "G6": ("track_score", "course_aptitude", "track_condition_aptitude"),
    "G7": ("prize_log", "prize_diff", "runs_365_log", "days_since_log", "dist_change_km"),
    "G8": ("weight_dev", "is_female", "age", "weight_burden", "umaban_rel", "umaban_missing"),
    "G9": ("no_history", "no_history_outside_db"),
}
GROUP_NAMES = {"G1": "過去の市場の評価", "G2": "近走の着順・着差・上がり", "G3": "速さ", "G4": "騎手・調教師",
               "G5": "展開・脚質", "G6": "適性(コース・馬場)", "G7": "格・ローテ", "G8": "馬体・斤量・枠", "G9": "履歴の有無"}
FEATS = list(m2.FEATURE_NAMES)


def check_groups() -> None:
    flat = [f for g in GROUPS.values() for f in g]
    if sorted(flat) != sorted(FEATS) or len(flat) != len(set(flat)):
        raise RuntimeError("群の割り当てが 41 特徴と一致しない")


def versions() -> dict[str, tuple[bool, tuple[str, ...]]]:
    """版の名前 → (市場の項を使うか, 使う特徴)。30 版。"""
    out: dict[str, tuple[bool, tuple[str, ...]]] = {"full": (False, tuple(FEATS))}
    for g, fs in GROUPS.items():
        out[f"drop_{g}"] = (False, tuple(f for f in FEATS if f not in fs))
    out["mkt"] = (True, ())
    out["mkt_full"] = (True, tuple(FEATS))
    for g, fs in GROUPS.items():
        out[f"mkt_drop_{g}"] = (True, tuple(f for f in FEATS if f not in fs))
    for g, fs in GROUPS.items():
        out[f"mkt_add_{g}"] = (True, tuple(fs))
    return out


# ---- 市場の項 -----------------------------------------------------------------------------
def rcs_basis(x: np.ndarray, knots: np.ndarray) -> np.ndarray:
    """制限つき3次スプライン(Harrell の形)。列は x と k−2 個の非線形の項。両端の外は線形。"""
    t = np.asarray(knots, dtype=float)
    k = len(t)
    scale = (t[-1] - t[0]) ** 2
    cols = [x]
    for j in range(k - 2):
        c = (np.clip(x - t[j], 0, None) ** 3
             - np.clip(x - t[-2], 0, None) ** 3 * (t[-1] - t[j]) / (t[-1] - t[-2])
             + np.clip(x - t[-1], 0, None) ** 3 * (t[-2] - t[j]) / (t[-1] - t[-2]))
        cols.append(c / scale)
    return np.column_stack(cols)


def market_cols(logq: np.ndarray, n: int, dirt: int, knots: np.ndarray) -> np.ndarray:
    """1レースの市場の列(頭数・ダート単独はレースの中で一定なので、log q との交互作用だけ入れる)。"""
    return np.hstack([rcs_basis(logq, knots), (logq * n)[:, None], (logq * dirt)[:, None]])


def knots_of(races: list[dict]) -> np.ndarray:
    x = np.concatenate([r["logq"] for r in races])
    return np.quantile(x, KNOT_Q)


# ---- データ ------------------------------------------------------------------------------
def load_races() -> tuple[list[dict], dict]:
    """評価の行(全馬に確定単勝オッズがあるレース、2021〜2024)。結果の列は y・y_win・finish だけ持つ。"""
    conn = dw.load_window(*LOAD)
    info = dw.describe(conn, *LOAD)
    meta = {rid: (s, d, tc) for rid, s, d, tc in conn.execute("SELECT race_id, surface, distance_m, track_condition FROM races")}
    rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    conn.close()
    races, excluded = [], {y: 0 for y in YEARS}
    for r in rows:
        y = r.date[:4]
        if y not in YEARS:
            continue
        odds = np.array([r.win_odds.get(k) or 0.0 for k in r.keys], dtype=float)
        if not (odds > 0).all():
            excluded[y] += 1
            continue
        inv = 1.0 / odds
        surface, dist, going = meta.get(r.race_id, (None, None, None))
        races.append({"row": r, "year": y, "date": r.date, "odds": odds, "logq": np.log(inv / inv.sum()),
                      "n": len(r.keys), "dirt": int(surface == "ダート"), "surface": surface, "distance": dist,
                      "going": going, "y": np.array([1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys]),
                      "y_win": np.array([1.0 if r.finish[k] == 1 else 0.0 for k in r.keys])})
    return races, {"window": info, "excluded_no_full_odds": excluded, "rows_all": len(rows),
                   "first_row_date": rows[0].date if rows else None, "last_row_date": rows[-1].date if rows else None}


def design(race: dict, spec: tuple[bool, tuple[str, ...]], knots: np.ndarray) -> np.ndarray:
    use_mkt, feats = spec
    parts = []
    if use_mkt:
        parts.append(market_cols(race["logq"], race["n"], race["dirt"], knots))
    if feats:
        idx = [FEATS.index(f) for f in feats]
        parts.append(race["row"].X[:, idx])
    return np.hstack(parts)


# ---- 学習と予測 ----------------------------------------------------------------------------
def fit(races: list[dict], spec, knots, design_fn=None) -> m2.ConditionalLogit:
    design_fn = design_fn or design
    rows = [dataclasses.replace(r["row"], X=design_fn(r, spec, knots)) for r in races]
    return m2.fit_conditional_logit(rows, L2, [f"c{i}" for i in range(rows[0].X.shape[1])], STAGE)


def raw_win(model: m2.ConditionalLogit, race: dict, spec, knots, design_fn=None) -> dict[str, float]:
    return dict(zip(race["row"].keys, model.win_probabilities((design_fn or design)(race, spec, knots)).tolist()))


def _winner(r: dict) -> str:
    row = r["row"]
    return next(k for k in row.keys if row.finish[k] == 1)


def _top3(r: dict) -> list[str]:
    row = r["row"]
    return sorted(row.keys, key=lambda k: row.finish[k])[:3]


def fit_version(train: list[dict], evals: list[dict], spec, design_fn=None) -> dict:
    """学習の年の最後の年で τ・λ を当て、学習の年の全部で学び直して評価の行を予測する。
    design_fn で特徴の行列の作り方を差し替えられる(H016 など。既定は design)。"""
    years = sorted({r["year"] for r in train})
    hold = [r for r in train if r["year"] == years[-1]]
    inner = [r for r in train if r["year"] != years[-1]]
    k_in = knots_of(inner)
    m_in = fit(inner, spec, k_in, design_fn)
    raw_h = [(r, raw_win(m_in, r, spec, k_in, design_fn)) for r in hold]
    tau = fit_temperature([(p, _winner(r)) for r, p in raw_h])
    lam2, lam3 = fit_place_lambdas([(apply_temperature(p, tau), _top3(r)) for r, p in raw_h])
    k_all = knots_of(train)
    model = fit(train, spec, k_all, design_fn)
    p3, pw = [], []
    for r in evals:
        fp = compute_finish_probabilities(apply_temperature(raw_win(model, r, spec, k_all, design_fn), tau), lam2, lam3)
        p3.append(np.array([fp.top3[k] for k in r["row"].keys]))
        pw.append(np.array([fp.win[k] for k in r["row"].keys]))
    return {"p3": p3, "pw": pw, "calib": {"tau": tau, "lam2": lam2, "lam3": lam3},
            "inner_years": years[:-1], "hold_year": years[-1], "knots": k_all.tolist()}


# ---- 指標 -------------------------------------------------------------------------------
def binary_ll(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def kl_bern(q: np.ndarray, p: np.ndarray) -> np.ndarray:
    """KL(Bern(q) || Bern(p)) = 真の確率 q のとき、予測 p の期待の対数損失 − 予測 q の期待の対数損失。"""
    return q * np.log(q / p) + (1 - q) * np.log((1 - q) / (1 - p))


def m_threshold(p: np.ndarray) -> dict:
    """M = 上げた側の割合 × 平均 KL(p + Δp || p) + 下げた側の割合 × 平均 KL(p − Δp || p)(p が範囲の中の馬)。"""
    # f は全馬に対する割合(phase58 5章「対象の馬の割合 f を掛ける」)。Δ も全馬の平均なので同じ尺度。
    # 動く馬は範囲の中から選ぶので、範囲の中の馬が全馬の 2f 以上いることを確かめる。
    sel = p[(p >= M_P_RANGE[0]) & (p <= M_P_RANGE[1])]
    share = sel.size / max(p.size, 1)
    if share < 2 * M_F:
        raise RuntimeError(f"p が範囲の中の馬の割合 {share:.3f} が {2 * M_F} 未満")
    up = float(kl_bern(sel + M_DP, sel).mean())
    down = float(kl_bern(sel - M_DP, sel).mean())
    return {"M": M_F * up + M_F * down, "kl_up_mean": up, "kl_down_mean": down, "n_in_range": int(sel.size),
            "n_all": int(p.size), "share_in_range": share, "p_range": list(M_P_RANGE), "dp": M_DP,
            "f_each_side_of_all_horses": M_F}


def day_blocks(dates: list[str]) -> tuple[np.ndarray, int]:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    return np.array([pos[d] for d in dates]), len(ud)


def boot_ratio(num: np.ndarray, den: np.ndarray, blocks: np.ndarray, nb: int, n_boot: int | None = None,
               seed: int = SEED, bonf_m: int = 9) -> dict:
    """Σnum / Σden の開催日ブロックのブートストラップ(分位点)。両側 p は 0 との関係の近似(Holm の参考用)。"""
    n_boot = N_BOOT if n_boot is None else n_boot
    sn = np.bincount(blocks, weights=num, minlength=nb)
    sd = np.bincount(blocks, weights=den, minlength=nb)
    rng = np.random.default_rng(seed)
    stats = np.empty(n_boot)
    done = 0
    while done < n_boot:
        k = min(1000, n_boot - done)
        c = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=k).astype(float)
        stats[done:done + k] = (c @ sn) / (c @ sd)
        done += k
    a = 0.05 / bonf_m
    est = float(sn.sum() / sd.sum())
    p_two = float(min(1.0, 2 * min((stats <= 0).mean(), (stats >= 0).mean())))
    return {"est": est, "ci95": [float(np.quantile(stats, 0.025)), float(np.quantile(stats, 0.975))],
            "ci_bonf": [float(np.quantile(stats, a / 2)), float(np.quantile(stats, 1 - a / 2))], "p_two": p_two}


def holm(pvals: dict[str, float]) -> dict[str, float]:
    order = sorted(pvals, key=pvals.get)
    out, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(order) - i) * pvals[k]))
        out[k] = run
    return out


def axes(ci: list[float], M: float) -> dict:
    lo, hi = ci
    a1 = "0 より良いと区別できる" if lo > 0 else ("0 より悪いと区別できる" if hi < 0 else "0 と区別できない")
    a2 = "M 以上を確認" if lo > M else ("M 以上を排除" if hi < M else "M との関係は区別できない")
    return {"axis1": a1, "axis2": a2}


def movement(p_with: np.ndarray, p_base: np.ndarray, y: np.ndarray) -> dict:
    """H009 4.4 の形: Δp(群あり − 群なし)の上位・下位 10% で、Δp の平均の絶対値 ≥ 1pt、かつ実際の超過
    (実際 − 群なしの予想)がその Δp の平均の 50% 以上で同じ向き。"""
    d = p_with - p_base
    n = max(1, int(len(d) * MOVE_SHARE))
    order = np.argsort(d)
    out = {}
    for side, idx in (("up", order[-n:]), ("down", order[:n])):
        md = float(d[idx].mean())
        ex = float((y[idx] - p_base[idx]).mean())
        out[side] = {"mean_dp": md, "mean_excess": ex, "n": int(n),
                     "ok": bool(abs(md) >= MOVE_PT and ex * md > 0 and abs(ex) >= 0.5 * abs(md))}
    out["ok_both"] = out["up"]["ok"] and out["down"]["ok"]
    return out


# ---- 守り -------------------------------------------------------------------------------
def git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def git_dirty() -> bool:
    try:
        # M003 が使うコードだけを見る(他の作業の scripts の変更では止めない)
        paths = ["src", "config"] + [str(p.relative_to(ROOT)) for p in CODE_FILES]
        out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
        return bool(out.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def _sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def _sha_lf(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() if p.exists() else None


def _freeze_check() -> tuple[list[str], list[str]]:
    """(中身が違うファイル, 改行コード(CRLF/LF)だけが違うファイル)。"""
    rec = json.loads(FREEZE.read_text(encoding="utf-8"))
    bad, eol = [], []
    for part in ("main", "display"):
        sec = rec[part]
        items = ([(ROOT / "config" / n, h) for n, h in sec.get("config_sha256", {}).items()]
                 + [(ROOT / "src" / "keiba_ai" / n, h) for n, h in sec.get("code_sha256", {}).items()]
                 + [(ROOT / "scripts" / n, h) for n, h in sec.get("scripts_sha256", {}).items()]
                 + [(ROOT / rel, h) for rel, h in sec.get("regression_snapshot_sha256", {}).items()])
        for p, h in items:
            if _sha(p) == h:
                continue
            (eol if _sha_lf(p) == h else bad).append(p.relative_to(ROOT).as_posix())
    return bad, eol


def freeze_mismatches() -> list[str]:
    """model_freeze.json に記録したハッシュと中身が違うファイル(空なら一致)。改行コードだけの違いは含めない(freeze_eol_only)。"""
    return _freeze_check()[0]


def freeze_eol_only() -> list[str]:
    return _freeze_check()[1]


CODE_FILES = (Path(__file__).resolve(), ROOT / "scripts" / "db_window.py", ROOT / "scripts" / "hist_recheck.py")


def code_hashes() -> dict[str, str | None]:
    return {p.name: _sha(p) for p in CODE_FILES}


def now_iso() -> str:
    return datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def folds() -> list[tuple[str, list[str], str]]:
    """(名前, 学習の年, 評価の年)。"""
    out = [(f"eval_{y}", [x for x in YEARS if x != y], y) for y in YEARS]
    out.append(("sens_2021_22_to_2023", list(SENS[0]), SENS[1]))
    return out


# ---- --counts -------------------------------------------------------------------------------
def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(1回だけ)")
    if git_dirty():
        raise RuntimeError("src・config・scripts に未コミットの変更があります")
    check_groups()
    bad = freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    t0 = time.monotonic()
    races, info = load_races()
    out = {"started_at": now_iso(), "commit": git_head(), "code_sha256": code_hashes(), "load": info,
           "load_sec": round(time.monotonic() - t0, 1)}
    by_year = {y: [r for r in races if r["year"] == y] for y in YEARS}
    out["eval_rows"] = {y: {"races": len(v), "horses": int(sum(r["n"] for r in v)),
                            "surface_none": int(sum(1 for r in v if r["surface"] is None)),
                            "fold_ok": len(v) >= MIN_FOLD_RACES} for y, v in by_year.items()}
    out["groups"] = {g: {"name": GROUP_NAMES[g], "n_features": len(fs), "features": list(fs)} for g, fs in GROUPS.items()}
    out["versions"] = len(versions())
    # M: 主の評価の3折で、市場だけの版の3着内の確率(評価の行の着順は使わない)
    spec = versions()["mkt"]
    ps, timing, calib = [], {}, {}
    for name, tr_years, ev_year in folds()[:3]:
        train = [r for r in races if r["year"] in tr_years]
        t1 = time.monotonic()
        res = fit_version(train, by_year[ev_year], spec)
        timing[name] = round(time.monotonic() - t1, 1)
        calib[name] = res["calib"]
        ps.append(np.concatenate(res["p3"]))
    p = np.concatenate(ps)
    out["M"] = m_threshold(p)
    out["M"]["M_x1000"] = out["M"]["M"] * 1000
    out["mkt_p3_quantiles"] = {str(q): float(np.quantile(p, q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}
    out["mkt_calib_by_fold"] = calib
    out["timing_mkt_only_sec"] = timing
    # 所要時間: 市場 + 全部 の 1 版 × 1 折(学習だけ。評価の行の予測・性能は計算しない)
    train = [r for r in races if r["year"] in folds()[0][1]]
    t1 = time.monotonic()
    fit(train, versions()["mkt_full"], knots_of(train))
    out["timing_one_fit_mkt_full_sec"] = round(time.monotonic() - t1, 1)
    out["timing_run_estimate_min"] = round(out["timing_one_fit_mkt_full_sec"] * len(versions()) * len(folds()) * 2 / 60, 1)
    out["freeze_mismatch_after"] = freeze_mismatches()
    out["freeze_eol_only"] = freeze_eol_only()
    out["finished_at"] = now_iso()
    _write("counts.json", out)
    return out


# ---- --run ---------------------------------------------------------------------------------
def summarize(races_ev: list[dict], preds: dict[str, dict], M: float) -> dict:
    """主の評価(2021〜2023 をまとめた物)の Δ と区間。preds[版] = {"p3": 馬の配列, "pw": …}(races_ev と同じ順)。"""
    y = np.concatenate([r["y"] for r in races_ev])
    dates_h = [r["date"] for r in races_ev for _ in range(r["n"])]
    bh, nbh = day_blocks(dates_h)
    one_h = np.ones(len(y))
    ll = {v: binary_ll(np.concatenate(preds[v]["p3"]), y) for v in preds}
    # 勝率の対数損失(1レースあたり)
    wl = {v: np.array([-math.log(max(float(p[np.argmax(r["y_win"])]), 1e-12)) for p, r in zip(preds[v]["pw"], races_ev)])
          for v in preds}
    br, nbr = day_blocks([r["date"] for r in races_ev])
    one_r = np.ones(len(races_ev))
    out = {"n_races": len(races_ev), "n_horses": int(len(y)), "n_days": nbh,
           "ll_x1000": {v: float(ll[v].mean() * 1000) for v in ll},
           "win_ll": {v: float(wl[v].mean()) for v in wl},
           "brier_top3": {v: float(((np.concatenate(preds[v]["p3"]) - y) ** 2).mean()) for v in preds}}
    prim, sec, mo, dd, win_prim = {}, {}, {}, {}, {}
    for g in GROUPS:
        prim[g] = boot_ratio(ll[f"mkt_drop_{g}"] - ll["mkt_full"], one_h, bh, nbh)
        sec[g] = boot_ratio(ll["mkt"] - ll[f"mkt_add_{g}"], one_h, bh, nbh)
        mo[g] = boot_ratio(ll[f"drop_{g}"] - ll["full"], one_h, bh, nbh)
        dd[g] = boot_ratio((ll[f"drop_{g}"] - ll["full"]) - (ll[f"mkt_drop_{g}"] - ll["mkt_full"]), one_h, bh, nbh)
        win_prim[g] = boot_ratio(wl[f"mkt_drop_{g}"] - wl["mkt_full"], one_r, br, nbr)
        prim[g].update(axes(prim[g]["ci_bonf"], M))
        prim[g]["movement"] = movement(np.concatenate(preds["mkt_full"]["p3"]),
                                       np.concatenate(preds[f"mkt_drop_{g}"]["p3"]), y)
        sec[g]["movement"] = movement(np.concatenate(preds[f"mkt_add_{g}"]["p3"]), np.concatenate(preds["mkt"]["p3"]), y)
        dd[g]["priced_in"] = bool(dd[g]["ci_bonf"][0] > 0)  # 主と同じ α/9 の区間で判定(95% は参考)
    hp = holm({g: prim[g]["p_two"] for g in GROUPS})
    for g in GROUPS:
        prim[g]["holm_p_ref"] = hp[g]
    out["primary_drop_one"] = prim
    out["secondary_add_one"] = sec
    out["model_only_drop_one"] = mo
    out["diff_of_diff"] = dd
    out["win_ll_primary_drop_one"] = win_prim
    out["mkt_full_vs_mkt"] = boot_ratio(ll["mkt"] - ll["mkt_full"], one_h, bh, nbh)
    out["rank_by_primary"] = sorted(GROUPS, key=lambda g: -prim[g]["est"])
    return out


def calib_bands(races_ev: list[dict], preds: dict[str, dict], names=("mkt", "mkt_full", "full")) -> dict:
    """確定単勝オッズの帯ごとの 3着内の予測の合計 ÷ 実際の合計(参考)。"""
    odds = np.concatenate([r["odds"] for r in races_ev])
    y = np.concatenate([r["y"] for r in races_ev])
    out = {}
    for v in names:
        p = np.concatenate(preds[v]["p3"])
        out[v] = {}
        for lo, hi in ODDS_BANDS:
            m = (odds >= lo) & (odds < hi)
            out[v][f"{lo:g}-{hi:g}"] = {"pred_over_actual": float(p[m].sum() / max(y[m].sum(), 1e-9)), "horses": int(m.sum())}
    return out


def by_condition(races_ev: list[dict], preds: dict[str, dict]) -> dict:
    """条件別の主の Δ の点推定(記述だけ、検定しない)。"""
    y = np.concatenate([r["y"] for r in races_ev])
    ll_full = binary_ll(np.concatenate(preds["mkt_full"]["p3"]), y)
    odds = np.concatenate([r["odds"] for r in races_ev])

    def per_horse(f):
        return np.concatenate([np.full(r["n"], f(r)) for r in races_ev])
    conds = {
        "芝": per_horse(lambda r: r["surface"] == "芝"), "ダート": per_horse(lambda r: r["surface"] == "ダート"),
        "〜1400": per_horse(lambda r: (r["distance"] or 0) <= 1400),
        "1401〜2000": per_horse(lambda r: 1400 < (r["distance"] or 0) <= 2000),
        "2001〜": per_horse(lambda r: (r["distance"] or 0) > 2000),
        "良": per_horse(lambda r: r["going"] == "良"), "稍重以下": per_horse(lambda r: r["going"] in ("稍重", "重", "不良")),
    }
    for lo, hi in ODDS_BANDS:
        conds[f"オッズ{lo:g}-{hi:g}(参考)"] = (odds >= lo) & (odds < hi)
    out = {}
    for c, m in conds.items():
        m = m.astype(bool)
        out[c] = {"horses": int(m.sum())}
        for g in GROUPS:
            d = binary_ll(np.concatenate(preds[f"mkt_drop_{g}"]["p3"]), y) - ll_full
            out[c][g] = float(d[m].mean() * 1000) if m.any() else None
    return out


def per_fold_delta(races_ev: list[dict], preds: dict[str, dict]) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    full = binary_ll(np.concatenate(preds["mkt_full"]["p3"]), y)
    mkt = binary_ll(np.concatenate(preds["mkt"]["p3"]), y)
    out = {"n_races": len(races_ev), "mkt_full_vs_mkt_x1000": float((mkt - full).mean() * 1000)}
    for g in GROUPS:
        out[g] = {"drop_x1000": float((binary_ll(np.concatenate(preds[f"mkt_drop_{g}"]["p3"]), y) - full).mean() * 1000),
                  "add_x1000": float((mkt - binary_ll(np.concatenate(preds[f"mkt_add_{g}"]["p3"]), y)).mean() * 1000)}
    return out


def sens_summary(races_ev: list[dict], preds: dict[str, dict]) -> dict:
    """感度(時点の順を守った版)。記述だけ: 主の Δ の区間(95%)と、主の向きとの比べは報告の側で書く。"""
    y = np.concatenate([r["y"] for r in races_ev])
    bh, nbh = day_blocks([r["date"] for r in races_ev for _ in range(r["n"])])
    full = binary_ll(np.concatenate(preds["mkt_full"]["p3"]), y)
    return {g: boot_ratio(binary_ll(np.concatenate(preds[f"mkt_drop_{g}"]["p3"]), y) - full, np.ones(len(y)), bh, nbh)
            for g in GROUPS}


def run_main() -> dict:
    cpath, started, result = OUT_DIR / "counts.json", OUT_DIR / "run_started.json", OUT_DIR / "run.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if started.exists() or result.exists():
        raise RuntimeError("run_started.json か run.json が既にあります(1回だけ)")
    if git_dirty():
        raise RuntimeError("src・config・scripts に未コミットの変更があります")
    check_groups()
    bad = freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    counts = json.loads(cpath.read_text(encoding="utf-8"))
    if counts.get("code_sha256") != code_hashes():
        raise RuntimeError("m003_group_compare.py・db_window.py・hist_recheck.py が counts.json の時点と違う")
    M = float(counts["M"]["M"])
    _write("run_started.json", {"started_at": now_iso(), "commit": git_head(), "M": M})
    t0 = time.monotonic()
    races, info = load_races()
    if info["window"]["race_id_sha256"] != counts["load"]["window"]["race_id_sha256"]:
        raise RuntimeError("読み込んだ race_id の集合が counts.json と違う")
    by_year = {y: [r for r in races if r["year"] == y] for y in YEARS}
    vers = versions()
    fold_preds, fold_meta = {}, {}
    for name, tr_years, ev_year in folds():
        train = [r for r in races if r["year"] in tr_years]
        fold_preds[name], fold_meta[name] = {}, {"train_years": tr_years, "eval_year": ev_year,
                                                 "eval_races": len(by_year[ev_year]), "calib": {}}
        for v, spec in vers.items():
            res = fit_version(train, by_year[ev_year], spec)
            fold_preds[name][v] = {"p3": res["p3"], "pw": res["pw"]}
            fold_meta[name]["calib"][v] = res["calib"]
        print(f"{name} 済み({round(time.monotonic() - t0)} 秒)", flush=True)
    ok_primary = [f"eval_{y}" for y in PRIMARY if len(by_year[y]) >= MIN_FOLD_RACES]
    races_ev = [r for f in ok_primary for r in by_year[fold_meta[f]["eval_year"]]]
    pooled = {v: {"p3": [p for f in ok_primary for p in fold_preds[f][v]["p3"]],
                  "pw": [p for f in ok_primary for p in fold_preds[f][v]["pw"]]} for v in vers}
    out = {"started_at": json.loads(started.read_text(encoding="utf-8"))["started_at"], "commit": git_head(),
           "M": M, "M_x1000": M * 1000, "load": info, "primary_folds_used": ok_primary,
           "primary_pooled": summarize(races_ev, pooled, M),
           "calib_bands_primary": calib_bands(races_ev, pooled),
           "by_condition_primary_x1000": by_condition(races_ev, pooled),
           "per_fold": {f: per_fold_delta(by_year[fold_meta[f]["eval_year"]], fold_preds[f]) for f in fold_preds},
           "sensitivity_2021_22_to_2023": sens_summary(by_year[SENS[1]], fold_preds["sens_2021_22_to_2023"]),
           "fold_meta": fold_meta,
           "elapsed_sec": round(time.monotonic() - t0, 1)}
    out["freeze_mismatch_after"] = freeze_mismatches()
    out["freeze_eol_only"] = freeze_eol_only()
    out["finished_at"] = now_iso()
    _write("run.json", out)
    return out


def main(argv: list[str]) -> int:
    if argv[1:] == ["--counts"]:
        out = run_counts()
        print(json.dumps({k: out[k] for k in ("eval_rows", "M", "timing_one_fit_mkt_full_sec")}, ensure_ascii=False, indent=1))
        return 0
    if argv[1:] == ["--run"]:
        out = run_main()
        print(f"run.json を書いた({out['elapsed_sec']} 秒)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
