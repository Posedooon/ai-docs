import pickle
import numpy as np

BASE = "C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1/"


def load(flat_only=True):
    rs = pickle.load(open(BASE + "races.pkl", "rb"))
    if flat_only:
        rs = [r for r in rs if r["surf"] in ("芝", "ダート")]
    for r in rs:
        inv = 1.0 / r["odds"]
        r["q"] = inv / inv.sum()
    return rs


def harville_top(p, lam2=1.0, lam3=1.0):
    """top2, top3 (λ つき Harville, probabilities.compute_finish_probabilities と同じ式)。"""
    p = np.asarray(p, float)
    n = len(p)
    q = np.power(np.clip(p, 1e-12, None), lam2); q /= q.sum()
    pair = p[:, None] * q[None, :] / np.clip(1.0 - q[:, None], 1e-12, None)
    np.fill_diagonal(pair, 0.0)
    top2 = p + pair.sum(axis=0)
    r = np.power(np.clip(p, 1e-12, None), lam3); r /= r.sum()
    denom = np.clip(1.0 - r[:, None] - r[None, :], 1e-12, None)
    tri = pair[:, :, None] * r[None, None, :] / denom[:, :, None]
    idx = np.arange(n)
    tri[idx, :, idx] = 0.0
    tri[:, idx, idx] = 0.0
    tri[idx, idx, :] = 0.0
    top3 = top2 + tri.sum(axis=(0, 1))
    return top2, top3, pair


def odds_band(o):
    return "1-5" if o < 5 else ("5-20" if o < 20 else "20+")


def ratio_band(x):
    for lo, hi, lab in [(0, 0.7, "<0.7"), (0.7, 0.9, "0.7-0.9"), (0.9, 1.1, "0.9-1.1"), (1.1, 1.3, "1.1-1.3"), (1.3, 1.6, "1.3-1.6"), (1.6, 1e9, ">=1.6")]:
        if lo <= x < hi:
            return lab


RATIO_BANDS = ["<0.7", "0.7-0.9", "0.9-1.1", "1.1-1.3", "1.3-1.6", ">=1.6"]


def pop_band(k):
    if k <= 3:
        return str(k)
    if k <= 5:
        return "4-5"
    if k <= 9:
        return "6-9"
    return "10+"


POP_BANDS = ["1", "2", "3", "4-5", "6-9", "10+"]
