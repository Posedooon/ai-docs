"""コースの起伏(高低差と坂の区間)の表示用の文 (reports/phase167_course_elevation_design.md)。

- 数値は公式の本文の表と説明だけ(config/course_elevation.json、取得記録 reports/phase167_logs/elevation_source.md)。
- 断面図は使っていないので、場所ごとの高さの曲線は持たない。区間は本文の説明を言い換えた物。
- 表示だけ。確率・判定・買い目には使わない。
"""

from __future__ import annotations

import json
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
