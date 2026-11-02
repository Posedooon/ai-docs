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
    # コース全体の近似図(phase10): 結果ページのキャッシュの RaceData01 から内外・A〜Dを読む(DB は変更しない)
    from keiba_ai.cli import NETKEIBA_RESULT_URL

    try:
        row = conn.execute("SELECT content FROM page_cache WHERE cache_key = ?", (NETKEIBA_RESULT_URL.format(race_id=race_id),)).fetchone()
    except sqlite3.OperationalError:  # キャッシュの表がない DB
        row = None
    gap_series = [{h["num"]: (h["corners"][ci] - 1) * CORNER_SPACING for h in horses if h["corners"]} for ci in range(len(labels))]
    gap_series.append({h["num"]: h["finish_gap"] for h in horses if h["finish_gap"] is not None})
    course, course_reason = course_view(race_id[4:6], row[0] if row else None, race.get("conditions"), race.get("surface"),
                                        len(labels), gap_series, missing_reason="結果ページのキャッシュがありません")
    return {
        "race": {
            "id": race_id, "name": race.get("race_name"), "date": race.get("date"),
            "course": _course_text(race), "direction": race.get("direction"),
            "going": race.get("track_condition"), "weather": race.get("weather"), "conditions": race.get("conditions"),
            "head_count": len(entries),
        },
        "corner_labels": labels,
        "corner_spacing": CORNER_SPACING,
        "horses": horses,
        "course": course,
        "course_reason": course_reason,
    }


def course_view(track_code, page_html, conditions, surface, corner_count, gap_series, missing_reason, show_start=True):
    """(コース図データ, 出せない理由)。"""
    from keiba_ai.course_map import build_course_data, load_master, parse_annotation, racedata01_from_html, select_layout
    from keiba_ai.model_v2 import is_jump_race

    if not page_html:
        return None, missing_reason
    ann = parse_annotation(racedata01_from_html(page_html))
    layout, reason = select_layout(track_code, ann, load_master(), jump=is_jump_race(conditions, surface))
    if layout is None:
        return None, reason
    return build_course_data(layout, ann["distance"], corner_count, show_start, gap_series)


def relative_gaps(values: dict, n: int) -> dict:
    """予想位置(0=先頭〜1=最後方)→ 先頭からの相対位置(目安の馬身、phase9 H1)。

    地点ごとに min-max で正規化し、全体の幅を常に (頭数−1)×CORNER_SPACING に固定する
    (馬群の長さ=ペースを予想しているように見せないため)。全馬が同じ値なら全員0(同位置)。
    """
    lo, hi = min(values.values()), max(values.values())
    width = (n - 1) * CORNER_SPACING
    if hi - lo < 1e-12:
        return {k: 0.0 for k in values}
    return {k: round((v - lo) / (hi - lo) * width, 3) for k, v in values.items()}


def _course_text(race: dict) -> str:
    """"芝1600m" など。距離が読めないときは空(以前は "m" だけになり、サイトが別の出所で補えなかった)。"""
    return f"{race.get('surface') or ''}{race['distance_m']}m" if race.get("distance_m") else ""


def build_prediction_replay_data(result: dict, prediction) -> dict:
    """予想モード: 予想隊列(3角・4角)と予想着順(勝率の順)のアニメーション用データ(phase7 6章)。

    間隔はすべて順位から作った目安。予想であり、実測の精度を注記として添える。
    """
    view = prediction.pace_view
    fp = prediction.finish
    if view is None or fp is None:
        raise ValueError("展開予想がありません(障害レース、または情報不足)")
    race = result["race"]
    by_key = {(e.get("horse_id") or str(e.get("horse_number"))): (i, e) for i, e in enumerate(result["entries"])}
    keys = list(fp.win)
    rank3 = {k: i + 1 for i, k in enumerate(view["order3"])}
    rank4 = {k: i + 1 for i, k in enumerate(view["order4"])}
    finish_order = sorted(keys, key=lambda k: fp.win[k], reverse=True)
    numbers_known = all(by_key[k][1].get("horse_number") for k in keys)
    gaps3 = relative_gaps({k: view["pos3"][k] for k in keys}, len(keys)) if view.get("pos3") else None
    gaps4 = relative_gaps({k: view["pos4"][k] for k in keys}, len(keys)) if view.get("pos4") else None
    no_position = set(view.get("no_history") or [])
    horses = []
    for k in keys:
        idx, e = by_key[k]
        rank = finish_order.index(k) + 1
        horses.append({
            "num": e.get("horse_number") if numbers_known else idx + 1,
            "frame": e.get("post_position"), "name": e.get("horse_name"), "jockey": e.get("jockey_name"),
            "finish": rank, "margin": None, "time": None, "last3f": None,
            "pop": prediction.popularity.get(k), "odds": None,
            "corners": [rank3[k], rank4[k]], "finish_gap": round((rank - 1) * CORNER_SPACING, 2),
            "win": fp.win[k], "top3": fp.top3[k] if fp.top3 is not None else None, "style": view["styles"].get(k),
            "corner_gaps": [gaps3[k], gaps4[k]] if gaps3 is not None and gaps4 is not None else None,
            "no_position": k in no_position,
        })
    acc = view.get("accuracy")
    acc_text = (f"3角の順位相関 {acc['rho3']:.2f}、4角 {acc['rho4']:.2f}、先頭の的中 {acc['lead']:.0%}({acc.get('basis', '')})"
                if acc else "未測定")
    as_of = getattr(prediction, "odds_as_of", None)
    notes = [
        *([(f"人気は中間オッズ(JRA 公式 {as_of[11:16]} 現在、締切の前後は判別できない)の単勝オッズの順です。"
            if getattr(prediction, "odds_source", None) == "jra" else
            f"人気は中間オッズ(netkeiba の最終更新 {as_of[11:16]} 時点、最大約1時間遅れ・締切の前後は判別できない)の単勝オッズの順です。")]
          if as_of and prediction.popularity else []),
        "<strong>これは予想です</strong>: 各馬の過去の位置取り(3角・4角の通過順位)の平均に、騎手の前付け傾向と枠の傾向を加えて並べています。",
        f"<strong>予想の精度(実測)</strong>: {acc_text}。順位相関は1が完全一致、0が無関係です。",
        "想定ペース: 確認できない(自動予想は実際のペースとの相関 0.08 で精度不足のため行いません)。上のボタンで選んだペース・馬場のときの予想を確認できます。",
        "隊列(3角・4角)はペース・馬場では変わりません。変わるのはゴールの順番と確率です。通常予想の印・推奨買い目・見送り判断は、ボタンの選択に関係なく固定です。",
        "<strong>コーナーでの前後の位置</strong>: 各馬の予想位置の差から作った相対位置(目安)です。詰まっている・離れているの関係だけを表し、"
        "馬群全体の長さは常に同じ幅にしています(馬群の長さ=ペースは予想していません)。間隔の精度は未検証です(実測は順位の相関のみ)。"
        "同じ位置の馬は、上下にずらして重なりを避けています(内・外の進路ではありません)。再生中の小さな上下の揺れは装飾で、"
        "地点の間は一定の速さで補間した動きです(速さ・追い抜きのタイミングの予想ではありません)。",
        "コース図の3コーナー・4コーナー・ゴールの位置は模式的なもので、実際の距離の比率ではありません。左から右へ進む向きは、右回り・左回りとは関係ありません。",
        "ゴールの順番は勝率の高い順で、ゴール地点の間隔は順位から作った目安です。",
    ]
    if no_position:
        notes.append("過去の位置取りデータがない馬は中団に仮置きしています(一覧に「位置データなし」と表示)。")
    if not numbers_known:
        notes.append("馬番が未確定のため、丸の中の番号は出馬表の掲載順です(馬番ではありません)。")
    if not any(by_key[k][1].get("post_position") for k in keys):
        notes.append("枠番が未確定のため、丸はすべて灰色です。")
    scn = getattr(prediction, "scenarios", None)
    scenarios = None
    if scn:
        num_of = {k: (by_key[k][1].get("horse_number") if numbers_known else by_key[k][0] + 1) for k in keys}
        scenarios = {
            "goings": scn["goings"], "announced_going": scn["announced_going"], "used_going": scn["used_going"],
            "paces": scn["paces"], "pace_enabled": scn["pace_enabled"], "pace_reason": scn["pace_reason"],
            "provisional": scn["provisional"], "going_change": scn["going_change"], "pace_change": scn["pace_change"],
            "honmei": num_of[scn["honmei"]], "honmei_min_top3": scn["honmei_min_top3"],
            "probs": {key: {"win": {num_of[k]: v for k, v in p["win"].items()},
                            "top3": {num_of[k]: v for k, v in p["top3"].items()}} for key, p in scn["probs"].items()},
            "runs_by_going": {g: {num_of[k]: v for k, v in runs.items()} for g, runs in scn["runs_by_going"].items()},
        }
    simv = getattr(prediction, "simulation", None)
    simulation = None
    if simv:
        nk2 = {k: (by_key[k][1].get("horse_number") if numbers_known else by_key[k][0] + 1) for k in keys}
        if not simv.get("available"):
            simulation = {"available": False, "reason": simv.get("reason")}
        else:
            s = simv["summary"]
            simulation = {
                "available": True, "provisional": simv.get("provisional"), "pace_note": simv.get("pace_note"),
                "lead": nk2[s["lead"]], "hana_share": s["hana_share"], "n": s["n"],
                "overall": {nk2[k]: v for k, v in s["overall"].items()},
                "types": [{"name": r["name"], "share": r["share"], "count": r["count"],
                           "pace": r.get("pace"), "hana": r.get("hana"),
                           **({"win": {nk2[k]: v for k, v in r["win"].items()},
                               "example": {"pos3": {nk2[k]: v for k, v in r["example"]["pos3"].items()},
                                           "p_sim": {nk2[k]: v for k, v in r["example"]["p_sim"].items()}}} if "win" in r else {})}
                          for r in s["types"]],
                "best_worst": {nk2[k]: v for k, v in simv["best_worst"].items()},
            }
    course, course_reason = None, "展開予想の隊列データがありません"
    if gaps3 is not None and gaps4 is not None:
        nk = {k: h["num"] for k, h in zip(keys, horses)}
        finish_gaps = {h["num"]: h["finish_gap"] for h in horses}
        course, course_reason = course_view(
            str(race.get("race_id") or "")[4:6], getattr(prediction, "shutuba_html", None), race.get("conditions"),
            race.get("surface"), 2, [{nk[k]: gaps3[k] for k in keys}, {nk[k]: gaps4[k] for k in keys}, finish_gaps],
            missing_reason="出馬表の HTML がありません", show_start=numbers_known,  # 馬番(ゲート順)が不明ならスタートは描かない
        )
    return {
        "mode": "prediction",
        "eyebrow": "展開予想 · 試作",
        "race": {"id": race.get("race_id"), "name": race.get("race_name"), "date": race.get("date"),
                 "course": _course_text(race), "direction": race.get("direction"),
                 "going": race.get("track_condition"), "weather": race.get("weather"), "conditions": race.get("conditions"),
                 "head_count": len(keys)},
        "corner_labels": ["3コーナー(予想)", "4コーナー(予想)"],
        "corner_note": "予想隊列 · 間隔は予想位置の差から作った相対位置(目安)",
        "finish_label": "ゴール(予想)",
        "finish_note": "勝率の高い順 · 間隔は目安",
        "corner_spacing": CORNER_SPACING,
        "horses": horses,
        "notes": notes,
        "scenarios": scenarios,
        "simulation": simulation,
        "course": course,
        "course_reason": course_reason,
    }


def render_html(data: dict) -> str:
    template = (Path(__file__).with_name("replay_template.html")).read_text(encoding="utf-8")
    title = f"{data['race']['name']} {'展開予想' if data.get('mode') == 'prediction' else '隊列リプレイ'}"
    return template.replace("__TITLE__", title).replace("__DATA__", json.dumps(data, ensure_ascii=False))


def write_replay(conn: sqlite3.Connection, race_id: str, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(build_replay_data(conn, race_id)), encoding="utf-8")
    return out
