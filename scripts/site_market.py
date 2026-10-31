"""phase145: 「土台」(◎の人気帯の市場の平均の回収率)と物差し(1 番人気の複勝)。表示・参考の集計だけ。

表は config/market_band_roi.json(scripts/market_band_roi.py が作る。開発期間・確定オッズの市場の平均)。
買い目の回収率でも見込みでもない。予想・確率・判定・買い目には入れない。
"""
from __future__ import annotations

import json
from pathlib import Path

import site_stats

TABLE = Path(__file__).resolve().parents[1] / "config" / "market_band_roi.json"
UMAREN_TABLE = TABLE.with_name("market_umaren_roi.json")  # phase171(scripts/umaren_band_roi.py、T−10 の馬連・中央だけ)
NO_POP = "人気を確認できない"
S1_ODDS = 1.5  # phase157: 抜けた馬 = 最も低い単勝がこれ未満(market_band_roi.S1_ODDS と同じ値)
S1_RIVALS = 3  # 相手 = 次にオッズの低い 3 頭(2・3・4 番人気)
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


def s1_text(region: str, table: dict | None = None, umaren: dict | None = None) -> str:
    """抜けた馬のレースの土台の行(phase157)。中央は T−10 の馬連 3 点の土台(phase171、表があるときだけ)を足す。"""
    t = table if table is not None else load()
    s = (((t or {}).get("regions") or {}).get(region) or {}).get("s1") or {}
    if not s:
        return "土台 表なし"
    out = f"土台 馬単 抜けた馬→2〜4番人気 {_pct((s.get('exacta_234') or {}).get('roi'))}・抜けた馬の複勝 {_pct((s.get('place') or {}).get('roi'))}"
    u = umaren if umaren is not None else load(UMAREN_TABLE)
    roi = (((u or {}).get("s1") or {}).get("umaren_3") or {}).get("roi") if region == "jra" else None
    return out + (f"・馬連 抜けた馬−2〜4番人気(T−10){_pct(roi)}" if roi is not None else "")


def standout(odds: dict, num_of=None) -> tuple | None:
    """抜けた馬(phase157): odds = {キー: 単勝}。最も低いオッズが S1_ODDS 未満なら (キー, [相手のキー …S1_RIVALS 頭])、無ければ None。
    同じオッズは馬番(num_of(キー)、無ければキー)の小さい順。オッズの無い馬は数えない。"""
    num_of = num_of or (lambda k: int(k) if str(k).isdigit() else 10**9)
    ks = sorted((k for k, v in odds.items() if isinstance(v, (int, float)) and v > 0), key=lambda k: (odds[k], num_of(k), str(k)))
    if not ks or odds[ks[0]] >= S1_ODDS:
        return None
    return ks[0], ks[1:1 + S1_RIVALS]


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
