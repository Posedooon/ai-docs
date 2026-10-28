"""phase145: 「土台」(◎の人気帯の市場の平均の回収率)と物差し(1 番人気の複勝)。表示・参考の集計だけ。

表は config/market_band_roi.json(scripts/market_band_roi.py が作る。開発期間・確定オッズの市場の平均)。
買い目の回収率でも見込みでもない。予想・確率・判定・買い目には入れない。
"""
from __future__ import annotations

import json
from pathlib import Path

import site_stats

TABLE = Path(__file__).resolve().parents[1] / "config" / "market_band_roi.json"
NO_POP = "人気を確認できない"
_cache: dict = {}


def load(path: Path = TABLE) -> dict | None:
    """表(読めなければ None)。サイトを 1 回作る間は読み直さない。"""
    key = str(path)
    if key not in _cache:
        try:
            _cache[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache[key] = None
    return _cache[key]


def band(pop: int | None) -> str | None:
    if not isinstance(pop, int) or pop < 1:
        return None
    return "1" if pop == 1 else "2" if pop == 2 else "3" if pop == 3 else "4-5" if pop <= 5 else "6-9" if pop <= 9 else "10+"


def _pct(x) -> str:
    return "—" if x is None else f"{x * 100:.0f}%"


def base_text(pop: int | None, region: str, table: dict | None = None) -> str:
    """直前の画面・3 行サマリの「土台」の行の文字(HTML を含まない)。"""
    t = table if table is not None else load()
    r = ((t or {}).get("regions") or {}).get(region)
    b = band(pop)
    if b is None:
        return NO_POP + ("(直前の出馬表なし)" if region == "nar" else "")
    if not r:
        return f"◎{pop}番人気(表なし)"
    w, p = (r.get("win") or {}).get(b) or {}, (r.get("place") or {}).get(b) or {}
    return f"◎{pop}番人気の回収率 単{_pct(w.get('roi'))}・複{_pct(p.get('roi'))}"  # 375px で 1 行(約 18 字)。市場の平均・確定であることは注記に


def favorite(pop_by_key: dict) -> str | None:
    """1 番人気の馬キー。同じ人気が複数なら馬番(キー)の小さい順の先頭。人気が無ければ None。"""
    ones = [k for k, v in pop_by_key.items() if v == 1]
    if not ones:
        return None
    return min(ones, key=lambda k: (int(k) if str(k).isdigit() else 10**9, str(k)))


def fav_place(pop_by_key: dict, lookup, done: bool, pending: bool, pays: dict, region: str = "nar") -> dict:
    """物差し: 1 番人気の複勝 1 点の 1 レース分(site_stats.evaluate と同じ判定。取消・返還・照合できないは外す)。"""
    k = favorite(pop_by_key)
    if k is None:
        return {"status": NO_POP, "points": 0, "stake": 0, "payout": 0, "hit": False, "bets": []}
    return site_stats.evaluate({k: {"top3": 1.0}}, "複勝", lookup, done, pending, pays, region)
