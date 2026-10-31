"""コースの起伏(高低差と坂の区間)の表示用の文 (reports/phase167_course_elevation_design.md)。

- 数値は公式の本文の表と説明だけ(config/course_elevation.json、取得記録 reports/phase167_logs/elevation_source.md)。
- 断面図は使っていないので、場所ごとの高さの曲線は持たない。区間は本文の説明を言い換えた物。
- 表示だけ。確率・判定・買い目には使わない。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ELEVATION_PATH = Path(__file__).resolve().parents[2] / "config" / "course_elevation.json"
VARIANT_LABEL = {"inner": "内回り", "outer": "外回り"}


def load(path: Path = ELEVATION_PATH) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _surface_key(surface: str | None) -> str | None:
    if not surface:
        return None
    if surface.startswith("芝"):
        return "turf"
    if surface.startswith("ダ"):
        return "dirt"
    return None


def _variant_from_distance(track_code: str, distance: int | None, master: dict | None) -> str | None:
    """内外のある場で、距離が片方の発走距離の表にだけあればその回り(course_master は読むだけ)。"""
    if master is None or distance is None:
        return None
    turf = ((master.get("tracks") or {}).get(track_code) or {}).get("turf") or {}
    hits = [v for v in ("inner", "outer") if distance in (turf.get(v) or {}).get("distances", [])]
    return hits[0] if len(hits) == 1 else None


def entries(data: dict | None, region: str, track_code: str | None, surface: str | None,
            variant: str | None = None, distance: int | None = None, master: dict | None = None) -> list[tuple[str | None, dict]]:
    """[(回りの名前 or None, 記録)]。回りが決まらない内外のある場は両方を返す。無ければ空。"""
    key = _surface_key(surface)
    if data is None or key is None or not track_code:
        return []
    track = (data.get(region) or {}).get(track_code)
    if not track or key not in track:
        return []
    ent = track[key]
    if region == "nar" or key == "dirt":
        return [(None, ent)]
    if "single" in ent:
        return [(None, ent["single"])]
    if variant in ("inner", "outer"):
        v = variant
    elif variant in ("straight", "dirt"):
        return []
    else:
        v = _variant_from_distance(track_code, distance, master)
    if v in ent:
        return [(VARIANT_LABEL[v], ent[v])]
    found = [(VARIANT_LABEL[x], ent[x]) for x in ("inner", "outer") if x in ent]
    if len(found) == 2 and found[0][1].get("rise_m") == found[1][1].get("rise_m") \
            and found[0][1].get("profile") == found[1][1].get("profile"):
        return [(None, found[0][1])]  # 内外で同じ(中山)
    return found


def _num(x: float) -> str:
    return f"{x:g}"


def segment_text(seg: dict) -> str:
    where = seg.get("where") or ""
    fg = seg.get("from_goal")
    if fg and fg[0] is not None and fg[1] is not None and where in ("直線", "ゴール前"):
        where = f"{where}(残り{fg[0]}〜{fg[1]}m)"
    out = f"{where} {seg.get('slope') or ''}".strip()
    if seg.get("m") is not None:
        out += f" {'約' if seg.get('approx') else ''}{_num(seg['m'])}m"
    return out


def summary(ent: dict) -> str:
    """「高低差 2.7m。1角〜向正面の半ば 長い下り 1.9m → …」"""
    if ent.get("flat"):
        head = "高低差 平坦(公式の表)"
    elif ent.get("rise_m") is not None:
        head = f"高低差 {_num(ent['rise_m'])}m"
    else:
        head = "高低差 確認できない"
    prof = ent.get("profile") or []
    body = " → ".join(segment_text(s) for s in prof)
    return head + (f"。{body}" if body else "") + (f"({ent['profile_note']})" if ent.get("profile_note") else "")


def lines(region: str, track_code: str | None, surface: str | None, variant: str | None = None,
          distance: int | None = None, data: dict | None = None, master: dict | None = None) -> list[str]:
    """表示の文(回りが決まらないときは 1 行ずつ)。データが無ければ空。"""
    data = load() if data is None else data
    return [(f"{label}: " if label else "") + summary(ent)
            for label, ent in entries(data, region, track_code, surface, variant, distance, master)]


# --- 近似図の上の坂の帯(phase172 設計 付録 A)。位置は 1 周の中の「ゴールまでの残り距離」(m) ---

def _regions(lap: float, s: float) -> dict[str, tuple[float, float]]:
    """近似図(course_map: 直線 S の楕円、ゴールの直後が 1 角)の範囲 (大, 小)。"""
    t = (lap - 2 * s) / 2
    return {"1角": (lap, 2 * s + 1.5 * t), "2角": (2 * s + 1.5 * t, 2 * s + t), "向正面": (2 * s + t, s + t),
            "3角": (s + t, s + 0.5 * t), "4角": (s + 0.5 * t, s), "直線": (s, 0.0)}


_PREV = {"1角": "直線", "2角": "1角", "向正面": "2角", "3角": "向正面", "4角": "3角", "直線": "4角"}
_CORNERS = ("1角", "2角", "3角", "4角")


def _norm(tok: str) -> str:
    tok = tok.strip()
    return tok + "角" if tok in ("1", "2", "3", "4") else tok


def _point(tok: str, reg: dict, lap: float, start: bool) -> float | None:
    """区間の端の言葉 → 残り距離。start は「X〜Y」の X の側。"""
    tok = _norm(tok)
    m = re.fullmatch(r"残り(\d+)m", tok)
    if m:
        return float(m.group(1))
    if tok == "ゴール":
        return lap if start else 0.0
    m = re.fullmatch(r"(向正面|直線)の(半ば|入口)", tok)
    if m:
        hi, lo = reg[m.group(1)]
        return (hi + lo) / 2 if m.group(2) == "半ば" else hi
    if tok in reg:
        hi, lo = reg[tok]
        if tok in _CORNERS:
            return (hi + lo) / 2  # コーナーは端に使うとき真ん中(「〜3角」「3角〜」が重ならずにつながる)
        return hi if start else (hi + lo) / 2  # 終わりが向正面・直線ならその半ば
    return None


def _span(where: str, reg: dict, lap: float, s: float) -> tuple[float, float] | None:
    where = where.strip()
    if where == "全体":
        return lap, 0.0
    if where == "ゴール前":
        return s / 3, 0.0
    if where == "直線に入ってすぐ":
        return s, 0.75 * s
    m = re.fullmatch(r"残り(\d+)m付近", where)
    if m:
        v = float(m.group(1))
        return v + 50, max(0.0, v - 50)
    m = re.fullmatch(r"(.+)の手前", where)
    if m and _norm(m.group(1)) in _PREV:
        hi, lo = reg[_PREV[_norm(m.group(1))]]
        return lo + (hi - lo) / 4, lo
    if "〜" in where:
        a, b = where.split("〜", 1)
        hi, lo = _point(a, reg, lap, True), _point(b, reg, lap, False)
        return None if hi is None or lo is None else (hi, lo)
    tok = _norm(where)
    return reg.get(tok)


def slope_kind(slope: str | None) -> str:
    s = slope or ""
    if "上り" in s:
        return "up"
    if "下り" in s:
        return "down"
    if "平坦" in s:
        return "flat"
    return "other"


def bands(ent: dict | None, lap: float | None, straight: float | None) -> list[dict]:
    """[{"hi", "lo", "kind": up/down/other, "label", "approx"}]。平坦・置けない区間は出さない。
    from_goal の数値がある端はそれを使い、言葉から置いた端があれば approx。"""
    if not ent or not lap or not straight or lap - 2 * straight <= 0:
        return []
    reg = _regions(float(lap), float(straight))
    out = []
    for seg in ent.get("profile") or []:
        kind = slope_kind(seg.get("slope"))
        if kind == "flat":
            continue
        span = _span(seg.get("where") or "", reg, float(lap), float(straight))
        fg = seg.get("from_goal") or [None, None]
        if span is None and (fg[0] is None or fg[1] is None):
            continue
        hi, lo = span if span is not None else (None, None)
        exact = [False, False]
        if fg[0] is not None:
            hi, exact[0] = float(fg[0]), True
        if fg[1] is not None:
            lo, exact[1] = float(fg[1]), True
        hi, lo = min(float(lap), hi), max(0.0, lo)
        if hi <= lo:
            continue
        label = re.sub(r"[(（].*?[)）]", "", seg.get("slope") or "").strip() or "起伏"  # 括弧の補足を外す
        if kind == "other":
            label = "起伏"
        if seg.get("m") is not None:
            label += f" {'約' if seg.get('approx') else ''}{_num(seg['m'])}m"
        out.append({"hi": round(hi, 1), "lo": round(lo, 1), "kind": kind, "label": label, "where": seg.get("where"),
                    "approx": not all(exact)})
    return out
