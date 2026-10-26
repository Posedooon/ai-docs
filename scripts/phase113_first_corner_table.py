"""phase113 最初のコーナーまでの距離の推定の表(reports/phase113_first_corner_design.md 1 章、読み取りの記録は
reports/phase113_logs/diagram_notes.md)。読み取りのみ・ネットワークなし。成績の列は読まない。

公式の一周 L・直線 s(4角からゴールまで)と、ゴールから 1角の入口までの g(地方は公式、中央は図からの推定)で、
スタジアム形の近似から発走の地点を置き、最初のコーナーの入口までの距離を出す(方法 a)。
コーナーの途中に合流するポケットなどは図で測った値(方法 b)。図で確かめられない組は対象外。
使い方: python scripts/phase113_first_corner_table.py → config/first_corner_est.json(あれば止まる)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.course_map import load_master, parse_annotation, racedata01_from_html, select_layout  # noqa: E402

OUT = ROOT / "config" / "first_corner_est.json"
JRA_PERIOD = ("2021-01-01", "2024-12-31")
NAR_PERIOD = ("2024-01-01", "2026-06-30")
JRA_URL = "https://race.netkeiba.com/race/result.html?race_id={}"
CALIB_LIMIT = 0.15  # 方法 b を主に残す縮尺の合わせの誤差の上限(設計 1 章、推定の前に固定)

# コースの数値: L 一周、s 直線(ゴールまで)、g ゴールから 1角の入口、back 向正面(無ければ H = s + g)、t12 1〜2角の長さ(外回りの形)
# calib: 方法 b の縮尺の合わせの誤差(図の一周 ÷ 公式 − 1 の絶対値。None = 点検していない → 方法 b は主から外す)
JRA = {
    ("01", "芝", "single"): {"L": 1640.9, "s": 266.1, "g": 122}, ("01", "ダ", "dirt"): {"L": 1487, "s": 264.3, "g": 113},
    ("02", "芝", "single"): {"L": 1626.6, "s": 262.1, "g": 139}, ("02", "ダ", "dirt"): {"L": 1475.8, "s": 260.3, "g": 133},
    ("03", "芝", "single"): {"L": 1600, "s": 292.0, "g": 71}, ("03", "ダ", "dirt"): {"L": 1444.6, "s": 295.7, "g": 59},
    ("04", "芝", "inner"): {"L": 1623, "s": 358.7, "g": 77},
    ("04", "芝", "outer"): {"L": 2223, "s": 658.7, "g": 77, "back": 627, "t12": 375.5}, ("04", "ダ", "dirt"): {"L": 1472.5, "s": 353.9, "g": 68},
    ("05", "芝", "single"): {"L": 2083.1, "s": 525.9, "g": 123, "calib": 0.21}, ("05", "ダ", "dirt"): {"L": 1899, "s": 501.6, "g": 100},
    ("06", "芝", "inner"): {"L": 1667.1, "s": 310, "g": 150},
    ("06", "芝", "outer"): {"L": 1839.7, "s": 310, "g": 150}, ("06", "ダ", "dirt"): {"L": 1493, "s": 308, "g": 131},
    ("07", "芝", "single"): {"L": 1705.9, "s": 412.5, "g": 101}, ("07", "ダ", "dirt"): {"L": 1530, "s": 410.7, "g": 74},
    ("08", "芝", "inner"): {"L": 1782.8, "s": 328.4, "g": 160},
    ("08", "芝", "outer"): {"L": 1894.3, "s": 403.7, "g": 160, "back": 488.4, "t12": 403}, ("08", "ダ", "dirt"): {"L": 1607.6, "s": 329.1, "g": 146},
    ("09", "芝", "inner"): {"L": 1689, "s": 356.5, "g": 120},
    ("09", "芝", "outer"): {"L": 2089, "s": 473.6, "g": 120, "back": 476.5, "t12": 368}, ("09", "ダ", "dirt"): {"L": 1517.6, "s": 352.7, "g": 102},
    ("10", "芝", "single"): {"L": 1615.1, "s": 293, "g": 117}, ("10", "ダ", "dirt"): {"L": 1445.4, "s": 291.3, "g": 108},
}
NAR = {
    ("30", "外"): {"L": 1600, "s": 330, "g": 70}, ("30", "内"): {"L": 1376, "s": 218, "g": 70},
    ("35", "外"): {"L": 1600, "s": 300, "g": 100}, ("36", "外"): {"L": 1200, "s": 245, "g": 72},
    ("42", "外"): {"L": 1200, "s": 220, "g": 80}, ("43", "外"): {"L": 1400, "s": 308, "g": 54},
    ("44", "外"): {"L": 1600, "s": 386, "g": 100}, ("44", "内"): {"L": 1400, "s": 286, "g": 100},
    ("44", "左外"): {"L": 1600, "s": 300, "g": 186}, ("45", "外"): {"L": 1200, "s": 300, "g": 100},
    ("46", "外"): {"L": 1200, "s": 236, "g": 50, "calib": 0.155}, ("47", "外"): {"L": 1100, "s": 201, "g": 37, "back": 251, "calib": 0.20},
    ("48", "外"): {"L": 1180, "s": 240, "g": 60, "calib": 0.076}, ("50", "外"): {"L": 1051, "s": 213, "g": 28, "back": 246},
    ("51", "外"): {"L": 1200, "s": 230, "g": 120}, ("54", "外"): {"L": 1100, "s": 200, "g": 30},
    ("55", "外"): {"L": 1100, "s": 200, "g": 50},
}
# 地方の内外(図のラベル)。無い組は外。None = 内外を分けられない(対象外)
NAR_COURSE = {("30", 1500): "内", ("30", 1600): "内", ("44", 1500): "内", ("44", 1600): "内", ("43", 1500): None}
NAR_CONF = {("30", 1600): "中(図のラベルは外だが外では発走がゴールの位置になり合わない)"}
# 図で決めた例外: ("b", 値) = 方法 b、("1",) / ("3",) = 最初のコーナーを図で決めた、None = 対象外
OVERRIDE = {
    ("jra", "05", "芝", "single", 1800): ("b", 150), ("jra", "05", "芝", "single", 2000): ("b", 170),
    ("jra", "06", "芝", "outer", 1200): ("b", 395), ("jra", "06", "芝", "outer", 1600): ("b", 170),
    ("jra", "06", "芝", "outer", 2600): ("b", 80), ("jra", "06", "芝", "outer", 2200): ("1",), ("jra", "06", "芝", "outer", 4000): ("1",),
    ("jra", "04", "芝", "inner", 2400): ("1",),  # 外回りの長い直線から(図)
    ("jra", "08", "芝", "outer", 1800): ("3",),  # 向正面の左上の長い引き込み線から(図。近似では地点がゴールの先に入る)
    ("nar", "42", "外", None, 1600): ("b", 60), ("nar", "46", "外", None, 1700): ("b", 70),
    ("nar", "47", "外", None, 1580): ("b", 70), ("nar", "47", "外", None, 1600): ("b", 70),
    ("nar", "48", "外", None, 1700): ("b", 65), ("nar", "54", "外", None, 1600): ("b", 60),
}


# ---- 計算(テストあり) ----------------------------------------------------------------------
def entries(p: dict) -> tuple[float, float, float]:
    """(E1, E3, t34): 1角の入口・3角の入口の残り距離(1 周目)と 3〜4角の長さ。"""
    L, s, g = p["L"], p["s"], p["g"]
    H = s + g
    back = p.get("back", H)
    if "t12" in p:
        t12 = p["t12"]
        t34 = L - H - back - t12
    else:
        t34 = t12 = (L - H - back) / 2
    return L - g, s + t34, t34


def segment(p: dict, D: float) -> str:
    """発走の地点(残り距離 D の 1 周の中の位置)の区間。"""
    L, s = p["L"], p["s"]
    E1, E3, _t34 = entries(p)
    back = p.get("back", s + p["g"])
    pos = D % L
    if pos <= s or pos >= E1:
        return "home"
    if pos < E3:
        return "turn34"  # ホームの延長の引き込み線(最初は 1角)
    if pos <= E3 + back:
        return "back"
    return "turn12"  # 2角の先の引き込み線(最初は 3角)


def dist_to(p: dict, D: float, corner: str) -> float:
    E1, E3, _ = entries(p)
    e = E1 if corner == "1" else E3
    L = p["L"]
    k = int(np.floor((D - e) / L))
    return D - (e + k * L)


def estimate(p: dict, D: float, ov=None) -> dict:
    if ov is not None and ov[0] == "b":
        c = p.get("calib")
        return {"m": float(ov[1]), "method": "b", "segment": "pocket", "calib": c,
                "main": c is not None and c <= CALIB_LIMIT}
    seg = segment(p, D)
    corner = ov[0] if ov is not None else ("1" if seg in ("home", "turn34") else "3")
    return {"m": round(dist_to(p, D, corner), 1), "method": "a", "segment": seg, "first": corner + "角", "main": True}


# ---- レースの組 ------------------------------------------------------------------------------
def jra_variant(conn, rid: str, track: str, surface: str, master: dict) -> str | None:
    if surface.startswith("ダ"):
        return "dirt"
    if track not in ("04", "06", "08", "09"):
        return "single"
    row = conn.execute("SELECT content FROM page_cache WHERE cache_key = ?", (JRA_URL.format(rid),)).fetchone()
    ann = parse_annotation(racedata01_from_html(row[0] if row else None))
    if ann is None or ann["straight"] or ann["mixed"]:
        return None
    layout, _reason = select_layout(track, ann, master)
    return layout["variant"] if layout else None


def race_keys() -> list[dict]:
    """開発期間のレースごとの推定の表のキー(成績の列は読まない)。"""
    master = load_master()
    out, seen = [], set()
    for db in ("keiba_hist.db", "keiba.db"):
        conn = sqlite3.connect(f"file:{(ROOT / db).as_posix()}?mode=ro", uri=True)
        for rid, date, tc, surf, d, dr in conn.execute(
                "SELECT race_id, date, track_code, surface, distance_m, direction FROM races WHERE date BETWEEN ? AND ? "
                "AND surface NOT LIKE '%障%'", JRA_PERIOD):
            if rid in seen:
                continue
            seen.add(rid)
            sf = "芝" if surf.startswith("芝") else "ダ"
            v = None if dr == "直" else jra_variant(conn, rid, tc, surf, master)
            out.append({"race_id": rid, "region": "jra", "key": ("jra", tc, sf, v, d) if v else None, "date": date})
        conn.close()
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
    for rid, date, tc, d, dr in conn.execute(
            "SELECT DISTINCT race_id, date, track_code, distance_m, direction FROM races WHERE date BETWEEN ? AND ? "
            "AND surface LIKE 'ダ%'", NAR_PERIOD):
        course = "左外" if (tc == "44" and dr == "左") else NAR_COURSE.get((tc, d), "外")
        out.append({"race_id": rid, "region": "nar", "key": ("nar", tc, course, None, d) if course else None, "date": date})
    conn.close()
    return out


def key_str(k: tuple) -> str:
    return "|".join("" if v is None else str(v) for v in k)


def build() -> dict:
    races = race_keys()
    cnt = Counter(r["key"] for r in races)
    table = {}
    for k, n in cnt.items():
        if k is None:
            continue
        region, tc, a, b, d = k
        p = JRA.get((tc, a, b)) if region == "jra" else NAR.get((tc, a))
        if p is None:
            table[key_str(k)] = {"races": n, "m": None, "reason": "コースの数値が無い"}
            continue
        e = estimate(p, float(d), OVERRIDE.get(k))
        if region == "nar" and (tc, d) in NAR_CONF:
            e["conf"] = NAR_CONF[(tc, d)]
        table[key_str(k)] = {"races": n, **e}
    excluded = sum(n for k, n in cnt.items() if k is None)
    edges = {}
    for region in ("jra", "nar"):
        vals = [table[key_str(r["key"])]["m"] for r in races
                if r["region"] == region and r["key"] is not None and table[key_str(r["key"])].get("main") and table[key_str(r["key"])]["m"] is not None]
        edges[region] = [float(v) for v in np.quantile(vals, [1 / 3, 2 / 3])]
    return {"note": "図からの推定(公式の一周・直線・ゴールまでの距離を物差しに、スタジアム形の近似)。誤差は数十 m ありうる。"
                    "分析では地域ごとの 3 分位(短・中・長)の粗い分け方だけに使う。方法 b は図で測った値で、縮尺の合わせの誤差が"
                    f" {CALIB_LIMIT:.0%} を超えるか点検していない場の組は主から外す(main=false)。",
            "source": {"jra": "https://www.jra.go.jp/facilities/race/<場>/course/(コース紹介の平面図、2026-10-26〜27 に表示)",
                       "nar": "https://www.keiba.go.jp/guide/course/(本文の数値と各場の図、2026-10-26 に表示)",
                       "notes": "reports/phase113_logs/diagram_notes.md"},
            "periods": {"jra": JRA_PERIOD, "nar": NAR_PERIOD},
            "races_excluded_no_key": excluded,
            "tertile_edges_m": edges,
            "table": dict(sorted(table.items()))}


if __name__ == "__main__":
    if OUT.exists():
        raise SystemExit("first_corner_est.json がある(作り直すときは消してから)")
    out = build()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ok", OUT, hashlib.sha256(OUT.read_bytes()).hexdigest()[:12], out["tertile_edges_m"], "excluded", out["races_excluded_no_key"])
