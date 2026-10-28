"""phase131 中央の市場土台モデル D の部品(reports/phase131_central_market_base_design.md §1〜§7・§11 v6・v6.1)。

純粋関数だけ(DB の読み書き・ネットワークなし)。DB を読むのは scripts/market_d_explore.py。

- 時点(v6・v6.1): 主 T−10 = as_of(発走予定 − 10 分)。発走予定は reports/phase146_logs/post_times.json だけから読む
  (表に無い・post が null は欠け。T* で埋めない)。片側の窓 5 分(T−15 より古い行しか無ければ欠け)。
  副 T*−10 = as_of(最後の中間の発表 + 1 分 − 10 分)、同じ窓(中間が 5 回未満は欠け。v5 §2 の T* の定義)。
- 遅れ(v6.1): 主から除かない。副の感度で「(最後の中間の発表 − 発走予定)がその月の中央値 + 3 分を超える」レースを除く。
- 市場の確率 q: その時点の行で "----"(発売前取消)・"****"(発売後取消)・オッズ無しの馬を除き、1÷単勝オッズを正規化。
  後で取消になった馬も、その時点の行で生きていれば入れたまま(§4 v4-1 (i))。
- M0 = log q の制限つき 3 次スプライン + log q × 頭数 + log q × ダート(M003 の market_cols と同じ形)。
  節は学習の期間の **log q** の 5・27.5・50・72.5・95% 点。v4 の誤り(節が q・入力が log q で非線形の列が 0)を
  knots_of・market_cols が拒む(log q は 0 以下なので、正の値が来たら止める)。
- 群(§2 の表の順で固定): G3 速さ → G2 近走 → GB 当日の偏り → GM 市場の形 → GC 上がり。列はすべて馬ごと
  (レースで一定の量は条件付きロジットで消えるので log q などの馬ごとの量との積にする。nar_v4 と同じ)。
  判定できない値は 0 にして「欠けの印」の列を別に持つ(nar_v4 と同じ)。
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np

JST = timezone(timedelta(hours=9))
DATE_CAP = "2024-12-31"  # 読む日付の上限(§4 v3: 2025 は使い切り、取り置き 2026-01〜09 は読まない)
KNOT_Q = (0.05, 0.275, 0.5, 0.725, 0.95)  # M003・train_nar_market と同じ分位点
GROUPS = ("G3", "G2", "GB", "GM", "GC")  # 前進選択の固定の順序(§2 の表の順)
G3_FEATURES = ("fig_last", "fig_best3", "fig_mean3", "fig_missing")  # v2 の fig 系(M003 G3 の +0.367)
G2_FEATURES = ("finish_mean5", "finish_best5", "margin_mean3", "l3f_rank_mean3", "dnf_rate5")  # M003 G2 の +0.206
GROUP_WIDTH = {"G3": 4, "G2": 5, "GB": 2, "GM": 5, "GC": 2}
ALIVE_FLAGS = frozenset({"ok", "cap"})  # jvodds.o1.parse_odds の印。cap = 999.9 倍以上(値は 999.9)
DNF = 99  # model_v2.DNF_POSITION と同じ(競走中止・T−10 の後の取消は着外)
UP_TOP = 3  # phase109.UP_TOP(上がり 3 位以内)
POP_BANDS = ((1, 1), (2, 2), (3, 7), (8, 10), (11, 99))  # 人気の帯(phase116 1 章・nar_v4.POP_BANDS)


# ---- 日付・時刻 ----------------------------------------------------------------------------
def check_date_cap(d: str | None, cap: str = DATE_CAP) -> None:
    """読む日付の上限を越えたら止める(2025 以降・取り置きを読まない)。"""
    if d is not None and str(d)[:10] > cap:
        raise ValueError(f"日付の上限 {cap} を越えて読もうとした: {d}")


def post_iso(date: str, hhmm: str) -> str:
    """発走予定(日付 + HH:MM、JST)→ ISO(odds_ts の announced_at と同じ形 "YYYY-MM-DDTHH:MM:00+09:00")。"""
    return datetime.fromisoformat(f"{date}T{hhmm}:00").replace(tzinfo=JST).isoformat()


def shift(iso: str, minutes: float) -> str:
    return (datetime.fromisoformat(iso) + timedelta(minutes=minutes)).isoformat()


def minutes_between(a: str, b: str) -> float:
    """b − a(分)。"""
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60.0


# ---- その時点の行(jvodds.db.as_of の戻り値)-------------------------------------------------
@dataclass
class Snapshot:
    at: str  # 発表時刻
    rows: dict[int, tuple[float | None, str | None]]  # 馬番 → (単勝オッズ, 印)
    win_sold: int | None  # 単勝の票数の合計(百円)


def to_snapshot(res) -> Snapshot | None:
    """jvodds.db.as_of(conn, race_id, t) の戻り値 (発表時刻, {馬番: {...}}) → Snapshot。"""
    if res is None:
        return None
    at, horses = res
    sold = [h.get("win_sold") for h in horses.values() if h.get("win_sold")]
    return Snapshot(at, {int(n): (h.get("win"), h.get("win_flag")) for n, h in horses.items()}, max(sold) if sold else None)


def pick(snap: Snapshot | None, t: str, window_min: float) -> tuple[Snapshot | None, str]:
    """片側の窓: as_of(t) の行が t − window より古ければ欠け。(使う行, 理由 ok / no_odds / stale)。"""
    if snap is None:
        return None, "no_odds"
    at, tt = datetime.fromisoformat(snap.at), datetime.fromisoformat(t)
    if at > tt:
        raise ValueError(f"as_of が判断の時点より後の行を返した: {snap.at} > {t}")
    if at < tt - timedelta(minutes=window_min):
        return None, "stale"
    return snap, "ok"


def alive_odds(snap: Snapshot) -> dict[int, float]:
    """その時点で生きている馬 → 単勝オッズ。"----"・"****"・オッズ無し(無投票・空白)・0 以下を外す。"""
    return {n: float(o) for n, (o, f) in snap.rows.items() if f in ALIVE_FLAGS and o is not None and o > 0}


def flag_counts(snap: Snapshot) -> dict[str, int]:
    out = {"alive": 0, "scratched_before": 0, "scratched_after": 0, "no_odds": 0}
    for _n, (o, f) in snap.rows.items():
        if f in ALIVE_FLAGS and o is not None and o > 0:
            out["alive"] += 1
        elif f in ("scratched_before", "scratched_after"):
            out[f] += 1
        else:
            out["no_odds"] += 1
    return out


def t_star(last_at: str | None, plus_min: float = 1.0) -> str | None:
    """T* = 最後の中間の発表 + 1 分(10/25 の実測 δ。§2 v5)。"""
    return shift(last_at, plus_min) if last_at else None


def late_flags(delays: dict[str, tuple[str, float]], margin_min: float = 3.0) -> tuple[dict[str, bool], dict[str, float]]:
    """v6.1 の遅れの印。delays = {race_id: (年月 YYYY-MM, 最後の中間の発表 − 発走予定(分))}。
    遅れ = その月の中央値 + margin を超える。戻り値 (印, 月ごとの中央値)。"""
    by_m: dict[str, list[float]] = defaultdict(list)
    for m, v in delays.values():
        by_m[m].append(v)
    med = {m: float(np.median(v)) for m, v in by_m.items()}
    return {rid: v > med[m] + margin_min for rid, (m, v) in delays.items()}, med


def market_q(odds: dict[int, float], nums: list[int]) -> np.ndarray:
    inv = np.array([1.0 / odds[n] for n in nums], dtype=float)
    return inv / inv.sum()


# ---- 市場の項 M0 ---------------------------------------------------------------------------
def rcs_basis(x: np.ndarray, knots: np.ndarray) -> np.ndarray:
    """制限つき 3 次スプライン(Harrell の形)。scripts/m003_group_compare.rcs_basis と同じ(テストで照合)。"""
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


def knots_of(logqs, qs=KNOT_Q) -> np.ndarray:
    """節 = 学習の期間の log q の分位点。正の値(q そのもの)を渡したら止める(v4 の誤りの回帰を防ぐ)。"""
    x = np.concatenate([np.asarray(a, dtype=float).ravel() for a in logqs]) if len(logqs) else np.array([])
    if x.size == 0 or not np.all(np.isfinite(x)):
        raise ValueError("節を作る log q が空か有限でない")
    if (x > 1e-12).any():
        raise ValueError("節は log q(0 以下)の分位点で作る。q そのものが渡された")
    k = np.quantile(x, qs)
    if not np.all(np.diff(k) > 0):
        raise ValueError(f"節が狭義に増えない: {k}")
    return k


def market_cols(logq: np.ndarray, n: int, dirt: int, knots: np.ndarray) -> np.ndarray:
    """M0 の列 = rcs(log q) + log q × 頭数 + log q × ダート(頭数・芝ダの単独はレースで一定なので入れない。M003)。"""
    logq = np.asarray(logq, dtype=float)
    if (np.asarray(knots) >= 0).any():
        raise ValueError("節が log q の尺度でない(0 以上の節がある)")
    if (logq > 1e-12).any():
        raise ValueError("入力が log q でない(正の値がある)")
    return np.hstack([rcs_basis(logq, knots), (logq * n)[:, None], (logq * dirt)[:, None]])


# ---- GB 当日の偏り(phase38/39 の b_day × c)--------------------------------------------------
def positions(nums: list[int]) -> np.ndarray:
    """track_bias_check.positions と同じ: その時点で生きている馬の中の馬番の順位から c = u − 0.5。"""
    n = len(nums)
    order = np.argsort(np.argsort(nums))
    return order / (n - 1) - 0.5 if n > 1 else np.zeros(n)


def b_day(priors: list[tuple[int, str | None, float]], target_r: int, cutoff: str,
          k: float = 2.0, r_gap: int = 2, after_min: float = 20.0) -> tuple[float | None, int]:
    """b_day = Σ(r − 普段の差)/(数 + k)(phase39 の運用の形)。
    priors = 同じ日・同じ場・同じ芝ダの前のレース [(R, 発走予定 ISO, r − 普段の差)]。使うのは
    R ≤ 今の R − r_gap(§2「R−2 以前」)かつ 発走予定 + after_min ≤ cutoff(今のレースの判断の時点 T−10。§4 (ii)・v6)。"""
    lim = datetime.fromisoformat(cutoff)
    use = [res for r, post, res in priors
           if r <= target_r - r_gap and post is not None and datetime.fromisoformat(post) + timedelta(minutes=after_min) <= lim]
    if not use:
        return None, 0
    return float(sum(use) / (len(use) + k)), len(use)


def gb_cols(b: float | None, nums: list[int]) -> np.ndarray:
    """[b_day × c, b_day が作れない印](nar_v4.g6_cols と同じ形)。"""
    c = positions(nums)
    if b is None:
        return np.column_stack([np.zeros(len(c)), np.ones(len(c))])
    return np.column_stack([b * c, np.zeros(len(c))])


# ---- GM 市場の形(v4 の G4 + 市場の厚さ)-------------------------------------------------------
def pop_ranks(q: np.ndarray, nums: list[int]) -> np.ndarray:
    """人気順位(1 始まり)。同じ q は馬番の小さい方を上(nar_v4.pop_ranks と同じ)。"""
    order = sorted(range(len(q)), key=lambda i: (-q[i], nums[i]))
    rank = np.empty(len(q), dtype=int)
    for pos, i in enumerate(order):
        rank[i] = pos + 1
    return rank


def gm_cols(q: np.ndarray, nums: list[int], log_ratio: float | None) -> np.ndarray:
    """[log q × 正規化したエントロピー, 1 番人気の印 × 1〜2 番人気の log オッズの差, 2 番人気の印 × 同じ差](nar_v4.g4_cols と同じ)
    + [log q × log(票数の比), log q × 比が作れない印]。比 = その時点の単勝の票数 ÷ 前の 4 開催日の全レースの同じ時点の票数の中央値。"""
    n = len(q)
    ent = float(-(q * np.log(q)).sum() / math.log(n)) if n > 1 else 0.0
    rank = pop_ranks(q, nums)
    s = np.sort(q)[::-1]
    gap = float(math.log(s[0]) - math.log(s[1])) if n > 1 else 0.0
    lq = np.log(q)
    lr, miss = (0.0, 1.0) if log_ratio is None else (float(log_ratio), 0.0)
    return np.column_stack([lq * ent, (rank == 1) * gap, (rank == 2) * gap, lq * lr, lq * miss])


def vote_ratio(w: int | None, prev: list[int]) -> float | None:
    """票数 ÷ 前の 4 開催日の全レースの票数の中央値(点検 D5・レビュー v4-2。同じ日の値は使わない)。"""
    vals = [v for v in prev if v and v > 0]
    if not w or w <= 0 or not vals:
        return None
    return float(w / np.median(vals))


def prev_days(days_sorted: list[str], d: str, n: int = 4) -> list[str]:
    """d より前の直近 n 開催日(days_sorted は中央の開催日の昇順)。"""
    import bisect

    i = bisect.bisect_left(days_sorted, d)
    return days_sorted[max(0, i - n):i]


# ---- GC 上がり(H103 = phase109 C3、phase144 の表示と同じ定義)---------------------------------
def fin_band(fin) -> str | None:
    """phase109_prev_decompose.fin_band と同じ(テストで照合)。"""
    try:
        f = int(fin)
    except (TypeError, ValueError):
        return None
    if f < 1:
        return None
    return "1" if f == 1 else ("2-3" if f <= 3 else "4+")


def l3f_ranks(ents: list[dict]) -> dict[str, int]:
    """phase109_prev_decompose.l3f_ranks と同じ: 着順のある馬のうち final_3f のある馬の中の上がりの順位(同タイムは小さい方)。"""
    vals = [(x["horse_id"], float(x["final_3f"])) for x in ents
            if x.get("horse_id") and x.get("final_3f") is not None and fin_band(x.get("finish_position")) is not None]
    return {h: 1 + sum(1 for _h, w in vals if w < v) for h, v in vals}


def up_good(fin, l3f_rank: int | None, up_top: int = UP_TOP) -> bool | None:
    """site_fade.up_good と同じ(H103): 前走 3着内で上がり 3 位以内 → True、3着内で 4 位以下 → False、それ以外 → None。"""
    fb = fin_band(fin)
    if fb is None or fb == "4+" or l3f_rank is None:
        return None
    return l3f_rank <= up_top


def gc_cols(flags: list[bool | None]) -> np.ndarray:
    """[H103 が True, 判定できない(前走が 4着以下・前走なし・上がりなし)の印]。基準 = 前走 3着内で上がり 4 位以下(C3 の対照)。"""
    return np.array([[1.0 if f is True else 0.0, 1.0 if f is None else 0.0] for f in flags], dtype=float)


# ---- レースの行と設計行列 -----------------------------------------------------------------------
@dataclass
class DRace:
    """1 レース・1 つの時点の版(主 T−10・副 T*−10・確定)。着順(y)は別に持つ(dry-run では乱数だけ)。"""
    race_id: str
    date: str
    nums: list[int]
    keys: list[str]
    q: np.ndarray
    dirt: int
    g3: np.ndarray  # (頭数, 4)
    g2: np.ndarray  # (頭数, 5)
    b: float | None
    log_ratio: float | None
    up: list
    at: str | None = None  # 使った行の発表時刻
    extra: dict = field(default_factory=dict)

    @property
    def n(self) -> int:
        return len(self.nums)


def group_cols(dr: DRace, g: str) -> np.ndarray:
    if g == "G3":
        return dr.g3
    if g == "G2":
        return dr.g2
    if g == "GB":
        return gb_cols(dr.b, dr.nums)
    if g == "GM":
        return gm_cols(dr.q, dr.nums, dr.log_ratio)
    if g == "GC":
        return gc_cols(dr.up)
    raise ValueError(g)


def blocks(dr: DRace, knots: np.ndarray) -> dict[str, np.ndarray]:
    """市場の項と各群の列(設計行列の部品)。"""
    out = {"M0": market_cols(np.log(dr.q), dr.n, dr.dirt, knots)}
    for g in GROUPS:
        out[g] = group_cols(dr, g)
    return out


def design(dr: DRace, groups: tuple[str, ...], knots: np.ndarray) -> np.ndarray:
    b = blocks(dr, knots)
    return np.hstack([b["M0"]] + [b[g] for g in groups])


def column_names(groups: tuple[str, ...], n_knots: int = len(KNOT_Q)) -> list[str]:
    names = ["logq"] + [f"rcs{j}" for j in range(n_knots - 2)] + ["logq_x_n", "logq_x_dirt"]
    per = {"G3": list(G3_FEATURES), "G2": list(G2_FEATURES), "GB": ["bday_x_c", "bday_missing"],
           "GM": ["logq_x_entropy", "fav1_x_gap12", "fav2_x_gap12", "logq_x_log_vote_ratio", "logq_x_vote_ratio_missing"],
           "GC": ["h103_true", "h103_missing"]}
    for g in groups:
        names += per[g]
    return names


# ---- 乱数の着順(dry-run)--------------------------------------------------------------------
def simulate_order(logit: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Plackett–Luce(順に exp(logit) に比例して残りから引く = λ=1 の Harville)の全着順。戻り値は着順(1 始まり)。
    Gumbel の最大の形(logit + Gumbel の降順)。"""
    g = rng.gumbel(size=len(logit))
    order = np.argsort(-(np.asarray(logit, dtype=float) + g), kind="stable")
    pos = np.empty(len(logit), dtype=int)
    pos[order] = np.arange(1, len(logit) + 1)
    return pos


# ---- 検出力 ------------------------------------------------------------------------------------
def power_forward(point: float, ci95: list[float], n_now: int, n_forward: int, z: float = 1.959963984540054) -> dict:
    """nar_v4_explore.power_forward と同じ: 区間から SE を逆算し、Forward の件数での検出力(片側 0.025)。
    効果は点推定の半分と区間の 0 に近い側。"""
    from scipy.stats import norm

    se_now = (ci95[1] - ci95[0]) / (2 * z)
    se_fw = se_now * math.sqrt(n_now / n_forward) if n_now and n_forward else float("nan")
    effects = {"half": point / 2, "ci_near_zero": max(min(ci95[0], ci95[1]), 0.0) if point > 0 else min(max(ci95[0], ci95[1]), 0.0)}
    out = {"n_forward": n_forward, "se_now": se_now, "se_forward": se_fw, "mde_80": 2.80 * se_fw, "mde_50": z * se_fw, "power": {}}
    for k, e in effects.items():
        out["power"][k] = {"effect": e, "power": float(norm.cdf(e / se_fw - z)) if se_fw > 0 else None}
    return out


def races_needed(se_now: float, n_now: int, effect: float, power: float, z: float = 1.959963984540054) -> float | None:
    """片側 0.025 で効果 effect を検出力 power で見るのに要るレース数(SE ∝ 1/√n)。effect ≤ 0 なら None。"""
    from scipy.stats import norm

    if effect <= 0 or se_now <= 0:
        return None
    return float(n_now * (se_now * (z + norm.ppf(power)) / effect) ** 2)


def sha256_lines(lines) -> str:
    h = hashlib.sha256()
    for s in lines:
        h.update(s.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()
