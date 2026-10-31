"""位置の流れの見込み(phase168、表示だけ)。各馬が 3 角・4 角で前・中・後になる確率と、ハナ争いの分類。

- 土台はハナのモデル(phase137、hana.py)と同じ履歴(前日までの 365 日の直近 5 走)。3 角は exp3(Run.third の平均)、
  4 角は exp_last(Run.last の平均)。履歴の無い馬は 0.5・nohist。
- 3 角: 先頭をハナのモデルの確率で 1 頭引き、残りを得点 s = −exp/τ + b·nohist の Plackett–Luce で並べる(2 段)。
  4 角: 1 段。3 角と 4 角は独立に引く(仮定)。Plackett–Luce の抽選は Gumbel-max(得点 + Gumbel の大きい順)。
- 区分は scripts/build_site.pos_group と同じ(頭数の 3 等分)。確率・判定・買い目には使わない。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import numpy as np

from keiba_ai import hana

CONFIG = Path(__file__).resolve().parents[2] / "config" / "formation_prob.json"
N_DRAWS = 2000  # サイトの計算の回数
CONTEST_FLOOR = 0.15  # ハナ争い: この確率以上の頭数で分ける(設計 1 章、先に固定)
GROUPS = ("前", "中", "後")
POINTS = ("p3", "p4")
POINT_LABELS = {"p3": "3角", "p4": "4角"}


def race_seed(race_id: str) -> int:
    return int(hashlib.sha256(f"phase168:{race_id}".encode()).hexdigest()[:8], 16)


def group_index(rank: int, n: int) -> int:
    """順位(1 = 先頭)→ 0 前 / 1 中 / 2 後(build_site.pos_group と同じ境)。"""
    k = max(1, round(n / 3))
    return 0 if rank <= k else 2 if rank > n - k else 1


def group_bounds(n: int) -> tuple[int, int]:
    """(前の最後の順位, 後の最初の順位)。"""
    k = max(1, round(n / 3))
    return k, n - k + 1


def base_values(past: list[hana.Run]) -> tuple[float, float, float]:
    """(exp3, exp_last, nohist)。past は hana.recent の結果。"""
    if not past:
        return 0.5, 0.5, 1.0
    return sum(r.third for r in past) / len(past), sum(r.last for r in past) / len(past), 0.0


def scores(exp: np.ndarray, nohist: np.ndarray, tau: float, b: float) -> np.ndarray:
    return -exp / tau + b * nohist


def noise_scale(exp: np.ndarray, delta: float) -> np.ndarray:
    """ぶれの幅 κ_i = exp(δ·(0.5 − exp))(phase170)。δ > 0 で前寄りの馬ほどぶれが大きく、後寄りの馬ほど小さい。δ = 0 で一律 1。
    得点の位置は変えず、Gumbel のノイズに掛ける(得点の τ を馬ごとに変えると位置が動いてしまう)。"""
    return np.exp(delta * (0.5 - exp))


def sample_ranks(s: np.ndarray, n_draws: int, rng, leader_p: np.ndarray | None = None,
                 scale: np.ndarray | None = None) -> np.ndarray:
    """(n_draws, 頭数) の順位(1 = 先頭)。leader_p があれば先頭をその確率で引いてから残りを並べる。
    scale(馬ごとのぶれの幅)があれば Gumbel のノイズに掛ける。"""
    h = len(s)
    g = rng.gumbel(size=(n_draws, h))
    z = s[None, :] + (g * scale[None, :] if scale is not None else g)
    if leader_p is not None:
        lead = rng.choice(h, size=n_draws, p=leader_p / leader_p.sum())
        z[np.arange(n_draws), lead] = np.inf
    order = np.argsort(-z, axis=1, kind="stable")
    ranks = np.empty_like(order)
    ranks[np.arange(n_draws)[:, None], order] = np.arange(1, h + 1)[None, :]
    return ranks


def group_probs(ranks: np.ndarray) -> np.ndarray:
    """(頭数, 3) の 前・中・後 の確率。"""
    n = ranks.shape[1]
    k_front, k_back = group_bounds(n)
    front = (ranks <= k_front).mean(axis=0)
    back = (ranks >= k_back).mean(axis=0)
    return np.column_stack([front, 1.0 - front - back, back])


def contest_label(hana_p: dict[int, float], floor: float = CONTEST_FLOOR) -> tuple[str, list[int]]:
    """ハナ争いの分類。(文, 該当の馬番)。"""
    nums = sorted((n for n, p in hana_p.items() if p >= floor), key=lambda n: (-hana_p[n], n))
    if len(nums) == 1:
        return "単騎の見込み", nums
    if len(nums) >= 2:
        return f"{len(nums)} 頭で争う", nums
    return "混戦", nums


def load_config(path: Path = CONFIG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def race_point_probs(exp: np.ndarray, nohist: np.ndarray, part: dict, point: str, rng,
                     leader_p: np.ndarray | None, n_draws: int = N_DRAWS) -> np.ndarray | None:
    """1 レース・1 地点の (頭数, 3)。その地点を表示しない設定なら None。"""
    p = (part or {}).get(point)
    if not p or not p.get("show"):
        return None
    s = scores(exp, nohist, float(p["tau"]), float(p["b"]))
    return group_probs(sample_ranks(s, n_draws, rng, leader_p if point == "p3" else None,
                                    noise_scale(exp, float(p.get("delta", 0.0)))))


def point_params(exp: np.ndarray, nohist: np.ndarray, part: dict, point: str) -> tuple[np.ndarray, np.ndarray] | None:
    """1 地点の (得点 s, ぶれの幅 κ)。その地点を表示しない設定なら None(phase172 のシミュレーションの材料)。"""
    p = (part or {}).get(point)
    if not p or not p.get("show"):
        return None
    return scores(exp, nohist, float(p["tau"]), float(p["b"])), noise_scale(exp, float(p.get("delta", 0.0)))


def day_probs(conn: sqlite3.Connection, races: dict[str, dict], date: str, nar: bool,
              cfg: dict | None = None, hana_cfg: dict | None = None, n_draws: int = N_DRAWS,
              params_out: dict | None = None) -> dict[str, dict]:
    """同じ日のレースをまとめて(履歴は 1 回だけ読む)。races は hana.day_probs と同じ形。
    返り値 {race_id: {"hana": {馬番: 確率}, "p3": {馬番: (前, 中, 後)}, "p4": {...}}}。ハナの係数が無い系は空。
    params_out があれば {race_id: {馬番: {"hana", "s3", "k3", "s4", "k4"}}} を入れる(phase172、3 角・4 角とも表示する系だけ)。
    確率の値と乱数の使い方は変えない。"""
    hana_cfg = hana_cfg if hana_cfg is not None else hana.load_config()
    hpart = (hana_cfg or {}).get("nar" if nar else "jra")
    if not hpart or not hpart.get("show"):
        return {}
    cfg = cfg if cfg is not None else load_config()
    fpart = (cfg or {}).get("nar" if nar else "jra") or {}
    todo = {rid: [h for h in r.get("horses") or [] if h.get("horse_number")] for rid, r in races.items()}
    todo = {rid: hs for rid, hs in todo.items() if len(hs) >= 2}
    if not todo:
        return {}
    allh = [h for hs in todo.values() for h in hs]
    runs, jst = hana.load_history(conn, [h.get("horse_id") for h in allh], [h.get("jockey_id") for h in allh], date, nar)
    out = {}
    for rid, hs in todo.items():
        rows, e3, el, nh = [], [], [], []
        for h in hs:
            past = hana.recent(runs.get(h.get("horse_id"), []), date)
            rides, leads = jst.get(h.get("jockey_id"), (0, 0))
            rows.append(hana.horse_features(past, int(h["horse_number"]), len(hs), races[rid].get("dist"),
                                            hana.jockey_rate(rides, leads, hpart["p0"])))
            a, b, c = base_values(past)
            e3.append(a)
            el.append(b)
            nh.append(c)
        hp = hana.softmax_probs(rows, hpart["coef"])
        nums = [int(h["horse_number"]) for h in hs]
        res = {"hana": dict(zip(nums, hp))}
        if params_out is not None:
            p3 = point_params(np.array(e3), np.array(nh), fpart, "p3")
            p4 = point_params(np.array(el), np.array(nh), fpart, "p4")
            if p3 is not None and p4 is not None:
                params_out[rid] = {n: {"hana": float(hp[i]), "s3": float(p3[0][i]), "k3": float(p3[1][i]),
                                       "s4": float(p4[0][i]), "k4": float(p4[1][i])} for i, n in enumerate(nums)}
        rng = np.random.default_rng(race_seed(rid))
        for point, exp in (("p3", np.array(e3)), ("p4", np.array(el))):
            g = race_point_probs(exp, np.array(nh), fpart, point, rng, np.array(hp), n_draws)
            if g is not None:
                res[point] = {n: tuple(float(x) for x in row) for n, row in zip(nums, g)}
        out[rid] = res
    return out


def note(nar: bool, cfg: dict | None = None) -> str:
    part = ((cfg if cfg is not None else load_config()) or {}).get("nar" if nar else "jra") or {}
    fit = part.get("fit") or ["?", "?"]
    return (f"位置の流れの見込み(phase168、表示だけ): 直近 5 走の位置を土台に、先頭をハナの確率で引いてから残りを並べる"
            f"抽選 {N_DRAWS} 回で、前・中・後(頭数の 3 等分)になる割合。{fit[0]}〜{fit[1]} で当てはめ。"
            "3 角と 4 角は別々に引いた周辺の確率。確率・判定・買い目には入っていない。"
            f"ハナ争いは、ハナの確率 {CONTEST_FLOOR:.0%} 以上の頭数で分けた呼び名(実際に離して逃げるかは分からない)。")
