"""展開のシミュレーションの 1 回分の引き方(phase172、表示だけ)。設計 reports/phase172_race_sim_design.md。

- 各地点の周辺は今の見込みのまま: ハナ(phase137)、3 角・4 角(phase170 の得点 s と ぶれの幅 κ)、ゴール(勝率の Plackett–Luce)。
- 地点の間のつながりは、各馬の Gumbel を正規のコピュラでつなぐ(z_3 → z_4 は ρ_c、z_4 → z_F は ρ_f。z_H は独立)。
  U = Φ(z)、G = −ln(−ln U) なので、各地点の Gumbel の周辺は変わらない。
- 3 角の先頭(ハナの馬)は確率 keep_lead で 4 角でも先頭(phase175、reports/phase175_sim_lead_keep_design.md)。
- サイトの引き方は replay_template.html の simDraw(同じ式)。確率・判定・買い目には使わない。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy.special import ndtr

CONFIG = Path(__file__).resolve().parents[2] / "config" / "race_sim.json"
U_EPS = 1e-12


def load_config(path: Path = CONFIG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def linked_gumbels(n_draws: int, h: int, rho_c: float, rho_f: float, rng) -> tuple[np.ndarray, ...]:
    """(G_H, G_3, G_4, G_F) それぞれ (n_draws, 頭数) の標準 Gumbel。地点の間だけ相関がある(馬どうしは独立)。
    z_H と z_3 は独立(3 角はハナの馬を先頭に置くので、つなぐと 3 角の周辺が変わる)。4 角へは z_3 から ρ_c でつなぐ
    (v1.1。v1 の (z_H + z_3)/√2 では 3 角, 4 角の順位の似かたが実際に届かなかった)。z_4・z_F は馬ごとに独立の標準正規なので、
    4 角・ゴールの周辺は変わらない。"""
    def step(z, rho):
        return rho * z + np.sqrt(1.0 - rho * rho) * rng.standard_normal(z.shape)

    zh = rng.standard_normal((n_draws, h))
    z3 = rng.standard_normal((n_draws, h))
    z4 = step(z3, rho_c)
    zf = step(z4, rho_f)
    return tuple(-np.log(-np.log(np.clip(ndtr(z), U_EPS, 1.0 - U_EPS))) for z in (zh, z3, z4, zf))


def _ranks(z: np.ndarray) -> np.ndarray:
    order = np.argsort(-z, axis=1, kind="stable")
    ranks = np.empty_like(order)
    ranks[np.arange(z.shape[0])[:, None], order] = np.arange(1, z.shape[1] + 1)[None, :]
    return ranks


def sample(hana_p: np.ndarray, s3: np.ndarray, k3: np.ndarray, s4: np.ndarray, k4: np.ndarray, s_fin: np.ndarray,
           rho_c: float, rho_f: float, n_draws: int, rng, keep_lead: float = 0.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(3 角, 4 角, ゴール) の順位 (n_draws, 頭数)(1 = 先頭)。s_fin は ln(勝率) など、Plackett–Luce の得点。
    keep_lead(phase175): 3 角の先頭の馬を、その確率で 4 角でも先頭に置く。順位の置き換えだけなので z_4 → z_F は変わらず、
    ゴールの周辺はそのまま。抽選は他の乱数の後に引く(0 のときは引かず、今までの乱数の並びと同じ)。"""
    h = len(s3)
    gh, g3, g4, gf = linked_gumbels(n_draws, h, rho_c, rho_f, rng)
    lead = np.argmax(np.log(np.maximum(hana_p, 1e-300))[None, :] + gh, axis=1)
    z3 = s3[None, :] + k3[None, :] * g3
    z3[np.arange(n_draws), lead] = np.inf
    z4 = s4[None, :] + k4[None, :] * g4
    if keep_lead > 0:
        keep = rng.random(n_draws) < keep_lead
        z4[np.arange(n_draws)[keep], lead[keep]] = np.inf
    return _ranks(z3), _ranks(z4), _ranks(s_fin[None, :] + gf)


def avg_ranks(x: np.ndarray) -> np.ndarray:
    """同着は平均の順位。"""
    order = np.argsort(x, kind="stable")
    r = np.empty(len(x))
    r[order] = np.arange(1, len(x) + 1)
    for v in np.unique(x):
        m = x == v
        if m.sum() > 1:
            r[m] = r[m].mean()
    return r


def spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    ra, rb = avg_ranks(np.asarray(a, float)), avg_ranks(np.asarray(b, float))
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def spearman_rows(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """同着の無い順位の行ごとの Spearman((n_draws,) )。"""
    a = a - a.mean(axis=1, keepdims=True)
    b = b - b.mean(axis=1, keepdims=True)
    return (a * b).sum(axis=1) / np.sqrt((a * a).sum(axis=1) * (b * b).sum(axis=1))
