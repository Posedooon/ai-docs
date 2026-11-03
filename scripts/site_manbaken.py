"""万馬券の見込み(phase179、万馬券見つける君。表示だけ。サイトの表示名は「高配当期待」)。

単勝のオッズだけから、3連複の払戻が 1 万円以上になる確率を出し、画面には大・中・小だけを出す(11/01 のユーザーの決定。
% と 3連単・普段の割合は出さない)。
1/オッズを和 1 に直して Harville で組の確率 → 推定の配当 100 ×(1 − 控除)÷ 組の確率が線を超える度合いで重みをつけた
組の確率の和 S(score)→ config/manbaken.json の係数で校正(p = σ(a + b·logit S + c·log 頭数))→ 当てはめの期間を 3 等分した
境 cuts_fit で小・中・大。表に cuts_live があればそちらを使う(地方、11/03: サイトの入力は発走前のオッズで確定より平らなため、
発走前のオッズで並べた境。大 = 上位 15%・小 = 下半分)。係数・scale・境は scripts/manbaken_fit.py が作る。
買い目・判定・集計には使わない。
"""
from __future__ import annotations

import html
import json
import math
from itertools import combinations
from pathlib import Path

import numpy as np

TABLE = Path(__file__).resolve().parents[1] / "config" / "manbaken.json"
BET_TYPES = ("3連複",)
KEEP = {"3連複": 0.75}  # 推定の配当に使う払戻率(1 − 控除)。固定の定数で、ずれは校正が吸収する
LINE_YEN = {"jra": 10000, "nar": 10000}  # 100 円あたりの線(11/01 ユーザーの決定「3連複配当 1 万以上」)
MIN_HORSES = 5
LABEL = "高配当期待"  # 11/01 ユーザーの決定(「万馬券」から変えた)
LEVELS = ("小", "中", "大")
TITLE = "3連複の払戻が 1 万円以上になる見込みを、単勝のオッズだけから計算して大・中・小に分けた目安。買い目ではない"
_cache: dict = {}


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def load(path: Path = TABLE) -> dict | None:
    """係数の表(読めなければ None)。サイトを 1 回作る間は読み直さない。"""
    key = str(path)
    if key not in _cache:
        try:
            _cache[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache[key] = None
    return _cache[key]


def tri_probs(p: np.ndarray) -> np.ndarray:
    """Harville の 3 着までの順の確率 t[i, j, k](同じ馬を含む所は 0)。"""
    n = len(p)
    pi, pj, pk = p[:, None, None], p[None, :, None], p[None, None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = pi * pj / (1 - pi) * pk / (1 - pi - pj)
    i = np.arange(n)
    ok = (i[:, None, None] != i[None, :, None]) & (i[:, None, None] != i[None, None, :]) & (i[None, :, None] != i[None, None, :])
    return np.where(ok, np.nan_to_num(t), 0.0)


def combo_probs(odds: list[float]) -> dict | None:
    """券種ごとの組の確率の並び(Harville)。オッズのある馬が MIN_HORSES 頭未満なら None。"""
    o = np.array([float(x) for x in odds if isinstance(x, (int, float)) and x > 0])
    if len(o) < MIN_HORSES:
        return None
    p = (1 / o) / (1 / o).sum()
    t = tri_probs(p)
    box = sum(t.transpose(ax) for ax in ((0, 1, 2), (0, 2, 1), (1, 0, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)))
    c = np.array(list(combinations(range(len(p)), 3)))
    return {"3連複": box[c[:, 0], c[:, 1], c[:, 2]], "n": len(o)}


def score(v: np.ndarray, bt: str, line_yen: int, scale: float) -> float:
    """S = Σ 組の確率 × (推定の配当が線を超える度合い)。scale = 0 は線で切る、> 0 は log(推定の配当 ÷ 線) ÷ scale の
    ロジスティックでなだらかに(実際の配当は推定の前後にばらつくため。横並びのレースで線の手前の組を 0 と数えない)。"""
    est = 100 * KEEP[bt] / v
    if scale <= 0:
        return float(v[est >= line_yen].sum())
    z = np.clip(np.log(est / line_yen) / scale, -50, 50)
    return float((v / (1 + np.exp(-z))).sum())


def raw_scores(odds: list[float], line_yen: int, scales: dict | None = None) -> dict | None:
    """券種ごとの S(scales = {券種: scale}、無ければ線で切る)。オッズのある馬が MIN_HORSES 頭未満なら None。"""
    cp = combo_probs(odds)
    if cp is None:
        return None
    sc = scales or {}
    return {**{bt: score(cp[bt], bt, line_yen, sc.get(bt, 0.0)) for bt in BET_TYPES}, "n": cp["n"]}


def features(s: float, n: int) -> tuple[float, float]:
    s = min(max(s, 1e-4), 1 - 1e-4)
    return math.log(s / (1 - s)), math.log(n)


def calibrate(w: list[float], s: float, n: int) -> float:
    x1, x2 = features(s, n)
    return 1 / (1 + math.exp(-(w[0] + w[1] * x1 + w[2] * x2)))


def chance(odds: list[float], region: str, table: dict | None = None) -> dict | None:
    """見込み {"3連複": p, "level": 小・中・大, "cuts": 境, "line": 円, "hot": 大か, "how": 境の説明}。表が無い・出さない・5 頭未満・
    表の券種か境が無いときは None。画面に出すのは level だけ。"""
    tab = table if table is not None else load()
    reg = ((tab or {}).get("regions") or {}).get(region)
    bt = BET_TYPES[0]
    if not tab or not tab.get("show") or not reg or "cuts_fit" not in (reg.get(bt) or {}):
        return None
    raw = raw_scores(odds, reg["line_yen"], {bt: reg[bt].get("scale", 0.0)})
    if raw is None:
        return None
    p = calibrate(reg[bt]["w"], raw[bt], raw["n"])
    live = reg[bt].get("cuts_live")
    cuts = live or reg[bt]["cuts_fit"]
    level = LEVELS[sum(p >= c for c in cuts)]
    return {bt: p, "level": level, "cuts": cuts, "line": reg["line_yen"], "hot": level == LEVELS[-1],
            "how": how_text(cuts, (reg[bt].get("live") or {}).get("q") if live else None)}


def how_text(cuts: list[float], q: list[float] | None = None) -> str:
    """境の説明(title)。q があれば発走前のオッズで並べた分位の境(見込みの % は確定オッズの尺度と違うので出さない)。"""
    if q:
        return f"発走前のオッズで計算した最近のレースの上位 {round(100 * (1 - q[1]))}% を大・下 {round(100 * q[0])}% を小"
    return f"大 {pct(cuts[1])} 以上・小 {pct(cuts[0])} 未満"


def yen_text(y: int) -> str:
    return f"{y // 10000}万円" if y % 10000 == 0 else f"{y:,}円"


def pct(x: float) -> str:
    return f"{round(100 * x)}%"


def line_html(mb: dict | None) -> str:
    """「大」「中」「小」だけ(title に境)。mb が無ければ空。"""
    if not mb:
        return ""
    return f"<span title='{e(TITLE)}({e(mb.get('how') or how_text(mb['cuts']))})'><b>{e(mb['level'])}</b></span>"


def section_html(items: list[dict], table: dict | None = None) -> str:
    """直前の画面の節「高配当期待のレース」。items = これから発走するレース(発走順)。表が無い・出さないなら空。"""
    tab = table if table is not None else load()
    if not tab or not tab.get("show"):
        return ""
    rows = [it for it in items if (it.get("mb") or {}).get("hot")]
    body = "".join(f"<a class='s1row' href='{e(it['href'])}' data-post='{e(it['post_time'] or '')}'><b class='soon-t'>{e((it['post_time'] or '')[11:16] or '—')}</b> "
                   f"<b>{e(it['track'])} {it['r']}R</b> {line_html(it['mb'])}</a>" for it in rows)
    head = f"<b>{LABEL}のレース</b><span class='note'>{LABEL}が「{LEVELS[-1]}」のレース</span>"
    return (f"<div class='card s1'><div class='s1-h'>{head}</div>{body}"
            + ("" if rows else "<p class='empty'>該当なし</p>")
            + f"<p class='note ex'>{e(TITLE)}。</p></div>")
