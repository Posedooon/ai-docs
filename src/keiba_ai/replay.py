"""レース結果リプレイ(隊列アニメーション)の HTML を生成する(試作)。

データ: entries.passing_order(各コーナーの通過順位)、finish_position、margin(着差)。
- コーナー地点: 通過順位(実データ)。馬同士の間隔は順位から作った目安(通過順位に馬身差のデータが無いため)。
- ゴール地点: 着差(ハナ/アタマ/クビ/馬身)を累積した馬身差。
- 地点の間の動きは補間で、実際の走行位置ではない。
ネットワークアクセスはしない(DB の読み取りのみ)。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from keiba_ai import storage

# 着差の表記 → 馬身(一般的な目安)
_MARGIN_WORDS = {"ハナ": 0.1, "アタマ": 0.2, "クビ": 0.3, "同着": 0.0, "大": 10.0}
CORNER_SPACING = 0.8  # コーナー地点で順位1つあたりに置く目安の間隔(馬身)
_CORNER_LABELS = {1: ["4コーナー"], 2: ["3コーナー", "4コーナー"], 3: ["2コーナー", "3コーナー", "4コーナー"],
                  4: ["1コーナー", "2コーナー", "3コーナー", "4コーナー"]}


def margin_to_lengths(text: str | None) -> float | None:
    """着差の表記を馬身に換算する(例: '1.1/4' → 1.25、'クビ' → 0.3)。解釈できなければ None。"""
    if text is None:
        return None
    t = text.strip()
    if t in _MARGIN_WORDS:
        return _MARGIN_WORDS[t]
    m = re.fullmatch(r"(?:(\d+)\.)?(?:(\d+)/(\d+))?|(\d+)", t)
    if not m or not t:
        return None
    if m.group(4):
        return float(m.group(4))
    whole = float(m.group(1)) if m.group(1) else 0.0
    frac = float(m.group(2)) / float(m.group(3)) if m.group(2) else 0.0
    return whole + frac


def build_replay_data(conn: sqlite3.Connection, race_id: str) -> dict:
    race = storage.get_race(conn, race_id)
    if race is None:
        raise ValueError(f"race_id {race_id} が DB にありません")
    entries = storage.get_entries_for_race(conn, race_id)
    finishers = sorted((e for e in entries if e.get("finish_position")), key=lambda e: e["finish_position"])
    if not finishers:
        raise ValueError("確定着順のある出走馬がいません")

    # ゴール: 着差の累積(同着は同じ位置)
    gap, prev_pos, finish_gap = 0.0, None, {}
    for e in finishers:
        pos = e["finish_position"]
        if prev_pos is not None and pos != prev_pos:
            add = margin_to_lengths(e.get("margin"))
            gap += add if add is not None else 0.5
        finish_gap[e["horse_number"]] = round(gap, 2)
        prev_pos = pos

    n_corners = max((len((e.get("passing_order") or "").split("-")) for e in finishers if e.get("passing_order")), default=0)
    labels = _CORNER_LABELS.get(min(n_corners, 4), [])
    horses = []
    for e in sorted(entries, key=lambda e: e.get("horse_number") or 0):
        corners = []
        po = e.get("passing_order")
        if po:
            vals = [int(v) for v in po.split("-") if v.isdigit()][-len(labels):] if labels else []
            corners = vals if len(vals) == len(labels) else []
        horses.append({
            "num": e.get("horse_number"), "frame": e.get("post_position"), "name": e.get("horse_name"),
            "jockey": e.get("jockey_name"), "finish": e.get("finish_position"), "margin": e.get("margin"),
            "time": e.get("time"), "last3f": e.get("final_3f"), "pop": e.get("popularity"), "odds": e.get("win_odds"),
            "corners": corners, "finish_gap": finish_gap.get(e.get("horse_number")),
        })
    return {
        "race": {
            "id": race_id, "name": race.get("race_name"), "date": race.get("date"),
            "course": f"{race.get('surface') or ''}{race.get('distance_m') or ''}m", "direction": race.get("direction"),
            "going": race.get("track_condition"), "weather": race.get("weather"), "conditions": race.get("conditions"),
            "head_count": len(entries),
        },
        "corner_labels": labels,
        "corner_spacing": CORNER_SPACING,
        "horses": horses,
    }


def render_html(data: dict) -> str:
    template = (Path(__file__).with_name("replay_template.html")).read_text(encoding="utf-8")
    title = f"{data['race']['name']} 隊列リプレイ"
    return template.replace("__TITLE__", title).replace("__DATA__", json.dumps(data, ensure_ascii=False))


def write_replay(conn: sqlite3.Connection, race_id: str, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(build_replay_data(conn, race_id)), encoding="utf-8")
    return out
