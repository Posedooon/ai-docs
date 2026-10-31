"""コース全体の展開図(近似コース図)のデータ (reports/phase10_course_map_design.md v1.1)。

- コースの数値は JRA 公式「コース紹介」の一周距離・直線距離のみ(config/course_master.json)。
- 形は「両側の直線が同じ長さのスタジアム形」の近似。ゴールはホームストレッチの終わり。
- 内外・A〜Dコースは RaceData01 の括弧内の表記から判定(DB は変更しない)。判定できなければ図は出さない。
- 位置は「ゴールまでの残り距離 rem(m)」で表す。rem=0 がゴール。走る向きに rem は減る。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

COURSE_MASTER_PATH = Path(__file__).resolve().parents[2] / "config" / "course_master.json"
LENGTH_M = 2.4  # 1馬身の一般的な目安(m)
CORNER_FRACS = {"1": 0.25, "2": 0.75, "3": 0.25, "4": 0.75}  # 半円のうちの位置(目安)
# 括弧つき "芝1800m (右 外 A)"、または 2026-10-31 からの括弧なし "芝1600m 左 B /"(次の / まで)
_ANNOTATION = re.compile(r"(芝|ダート|ダ)(\d+)m\s*(?:\(([^)]*)\)|([^/(]*))")


def load_master(path: Path = COURSE_MASTER_PATH) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def parse_annotation(racedata01_text: str | None) -> dict | None:
    """RaceData01 の文字列から 芝/ダ・距離・括弧内(回り・外・A〜D・内2周・直線)を取り出す。"""
    if not racedata01_text:
        return None
    text = racedata01_text.replace("&nbsp;", " ").replace("\xa0", " ")
    if "障" in text.split("m")[0]:
        return None
    m = _ANNOTATION.search(text)
    if m is None:
        return None
    inner = re.sub(r"\s+", " ", m.group(3) if m.group(3) is not None else m.group(4)).strip()
    tokens = inner.split(" ")
    letter = next((t for t in tokens if t in ("A", "B", "C", "D")), None)
    return {
        "surface": "芝" if m.group(1) == "芝" else "ダート",
        "distance": int(m.group(2)),
        "raw": inner,
        "outer": "外" in tokens,
        "mixed": any(("-" in t or "→" in t) for t in tokens),
        "straight": tokens[0].startswith("直") if tokens else False,
        "two_laps": any("2周" in t for t in tokens),
        "letter": letter,
        "direction": "右" if tokens and tokens[0].startswith("右") else ("左" if tokens and tokens[0].startswith("左") else None),
    }


def racedata01_from_html(html: str | None) -> str | None:
    if not html:
        return None
    m = re.search(r'class="RaceData01"[^>]*>(.*?)</div>', html, re.S)
    return re.sub(r"<[^>]+>", " ", m.group(1)) if m else None


def select_layout(track_code: str | None, ann: dict | None, master: dict | None, jump: bool = False) -> tuple[dict | None, str | None]:
    """(レイアウト, 図を出さない理由)。レイアウト: {"kind": "loop"|"straight", "lap", "straight", "dir", "variant", "letter", ...}"""
    if master is None:
        return None, "コースデータ(config/course_master.json)がありません"
    if jump:
        return None, "障害レースはコース図の対象外"
    if ann is None:
        return None, "コースの表記(内外・A〜D)を確認できない"
    track = master["tracks"].get(track_code or "")
    if track is None:
        return None, "JRA の10場以外はコース図の対象外"
    if ann["mixed"]:
        return None, "内回りと外回りの両方を使うレースはコース図の対象外"
    dist = ann["distance"]
    notes = []
    if ann["surface"] == "ダート":
        d = track["dirt"]
        lap, straight, variant, letter = d["lap"], d["straight"], "dirt", None
        if dist not in d["distances"]:
            return None, f"{track['name']}ダート{dist}m は JRA の発走距離の表にありません"
        if ann["direction"] is None:
            return None, "回り(右/左)を確認できない"
    else:
        turf = track["turf"]
        if ann["straight"]:
            sc = turf.get("straight_course")
            if sc is None or dist not in sc["distances"]:
                return None, "直線コースの表記が JRA の表と一致しない"
            return {"kind": "straight", "length": float(dist), "dir": None, "variant": "straight", "letter": ann["letter"],
                    "track": track["name"], "notes": []}, None
        if dist in turf.get("mixed_distances", []):
            return None, "内回りと外回りの両方を使う距離はコース図の対象外"
        if "single" in turf:
            variant = "single"
        elif ann["outer"]:
            variant = "outer"
        else:
            in_inner = dist in turf["inner"]["distances"]
            in_outer = dist in turf["outer"]["distances"]
            if in_inner and not in_outer:
                variant = "inner"
            elif in_inner and in_outer and track_code in master.get("verified_inner_default", []):
                variant = "inner"
            else:
                return None, f"{track['name']}芝{dist}m の内回り/外回りを確認できない"
        spec = turf[variant]
        if dist not in spec["distances"]:
            return None, f"{track['name']}芝{dist}m({variant})は JRA の発走距離の表にありません"
        letter = ann["letter"] if ann["letter"] in spec["lap"] else None
        if letter is None:
            letter = "A"
            notes.append("コース(A〜D)を確認できないため、Aコースの数値で作図(JRA: 芝の距離はAコースの数値を用いる)")
        lap = spec["lap"][letter]
        straight = spec["straight"].get(letter, spec["straight"].get("*"))
        if straight is None:
            return None, "直線距離を確認できない"
        if ann["direction"] is None:
            return None, "回り(右/左)を確認できない"
    if lap - 2 * straight <= 0:
        return None, "一周距離と直線距離の組み合わせが不正(作図できない)"
    if track_code == "06" and ann["surface"] == "芝" and dist == 2500:
        notes.append("中山芝2500mは内回りですが、発走地点は外回り上にあります(図では内回りの周回路上に置いています)")
    return {"kind": "loop", "lap": float(lap), "straight": float(straight), "dir": ann["direction"], "variant": variant,
            "letter": letter, "track": track["name"], "notes": notes}, None


def corner_rems(layout: dict) -> dict[str, float]:
    """1周の中での各コーナーの残り距離(ゴール手前から逆にたどった距離)。"""
    s, lap = layout["straight"], layout["lap"]
    turn = (lap - 2 * s) / 2  # 半円1つの長さ
    return {
        "1": lap - CORNER_FRACS["1"] * turn, "2": lap - CORNER_FRACS["2"] * turn,
        "3": s + turn - CORNER_FRACS["3"] * turn, "4": s + turn - CORNER_FRACS["4"] * turn,
    }


def corner_passes(layout: dict, distance: float) -> list[tuple[str, float]]:
    """スタートからゴールまでに通るコーナー(名前, 残り距離)を通る順に。"""
    passes = []
    lap = layout["lap"]
    for name, rem in corner_rems(layout).items():
        k = 0
        while rem + k * lap < distance:
            passes.append((name, rem + k * lap))
            k += 1
    return sorted(passes, key=lambda p: -p[1])


def build_course_data(layout: dict, distance: int, corner_count: int, start_gaps_zero: bool,
                      gap_series: list[dict] | None = None) -> tuple[dict | None, str | None]:
    """アニメーション用のコース図データ。gap_series: 地点ごとの {馬: 差(馬身)}(スタートを除く、コーナー…ゴール)。"""
    if layout["kind"] == "straight":
        if corner_count != 0:
            return None, "直線コースなのにコーナーの記録がある(対応を決められない)"
        rems = [float(distance), 0.0]
        names = ["スタート", "ゴール"]
    else:
        passes = corner_passes(layout, distance)
        if len(passes) < corner_count:
            return None, "記録されたコーナー数と道のりが合わない(対応を決められない)"
        last = passes[len(passes) - corner_count:] if corner_count else []
        rems = [float(distance)] + [r for _n, r in last] + [0.0]
        names = ["スタート"] + [f"{n}コーナー" for n, _r in last] + ["ゴール"]
    notes = []
    show_start = start_gaps_zero
    if gap_series is not None and show_start and len(rems) >= 3:
        first = gap_series[0]
        if (rems[0] - rems[1]) < max(first.values(), default=0.0) * LENGTH_M:
            show_start = False
            notes.append("スタートから最初の記録地点までが短いため、スタート地点は描かず最初のコーナーから表示しています")
    if gap_series is not None:
        series = ([{k: 0.0 for k in gap_series[0]}] if show_start else []) + gap_series
        seg_rems = rems if show_start else rems[1:]
        for a, b, ra, rb in zip(series, series[1:], seg_rems, seg_rems[1:]):
            if any((b[k] - a[k]) * LENGTH_M > (ra - rb) + 1e-6 for k in a if k in b):
                notes.append("一部の区間で、後ろへ下がって見える馬がいます(地点の間は補間のため)")
                break
    return {
        "kind": layout["kind"], "lap": layout.get("lap"), "straight": layout.get("straight"),
        "length": layout.get("length"), "dir": layout.get("dir"), "track": layout["track"],
        "variant": layout["variant"], "letter": layout.get("letter"), "distance": distance,
        "checkpoint_rems": rems if show_start else rems[1:], "checkpoint_names": names if show_start else names[1:],
        "show_start": show_start, "corner_rems": corner_rems(layout) if layout["kind"] == "loop" else {},
        "length_m": LENGTH_M, "notes": layout.get("notes", []) + notes,
    }, None
