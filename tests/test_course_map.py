"""コース全体の近似図(phase10)のテスト。"""

import json
import math
import re
from pathlib import Path

import pytest

from keiba_ai import course_map as cm

ROOT = Path(__file__).resolve().parents[1]


def _master():
    return cm.load_master()


def test_master_values_appear_in_source_record():
    """course_master.json の全数値が、取得記録の表の該当場の行に文字列として現れる(転記ミスの検出、M5)。"""
    record = (ROOT / "reports" / "phase10_logs" / "jra_course_source.md").read_text(encoding="utf-8")
    rows = {m.group(1): m.group(0) for m in re.finditer(r"^\| \S+ (\d{2}) \|.*$", record, re.M)}
    master = _master()
    assert set(master["tracks"]) == set(rows) == {f"{i:02d}" for i in range(1, 11)}

    def fmt(v):
        s = f"{v:,.1f}" if isinstance(v, float) and v != int(v) else f"{int(v):,}"
        return s

    for code, t in master["tracks"].items():
        row = rows[code].replace(" ", "")
        nums = [t["dirt"]["lap"], t["dirt"]["straight"], *t["dirt"]["distances"]]
        for spec in t["turf"].values():
            if isinstance(spec, dict) and "lap" in spec:
                nums += list(spec["lap"].values()) + list(spec["straight"].values()) + spec["distances"]
        for v in nums:
            cands = {fmt(v), str(v), f"{v:.1f}" if isinstance(v, float) else str(v), fmt(v).replace(",", "")}
            assert any(c in row for c in cands), (code, v)


def test_parse_annotation_variants():
    a = cm.parse_annotation("15:40発走 / 芝1800m (右 外 A) / 天候:晴")
    assert (a["surface"], a["distance"], a["outer"], a["letter"], a["direction"]) == ("芝", 1800, True, "A", "右")
    a = cm.parse_annotation("芝1400m (右&nbsp;A)")
    assert not a["outer"] and a["letter"] == "A"
    assert cm.parse_annotation("芝3600m (右 内2周 A)")["two_laps"]
    d = cm.parse_annotation("ダ1200m (右)")
    assert d["surface"] == "ダート" and d["letter"] is None
    s = cm.parse_annotation("芝1000m (直線 A)")
    assert s["straight"]
    assert cm.parse_annotation("障芝3000m (芝 外)") is None
    # 2026-10-31 からの括弧なしの表記
    n = cm.parse_annotation(cm.racedata01_from_html(
        '<div class="RaceData01">\n14:55発走 /<!-- <span class="Turf"> --><span> 芝1600m</span> 右 外 B\n\n'
        '/ <span>予報</span><span class="Item03"> 良</span>\n</div>'))
    assert (n["surface"], n["distance"], n["outer"], n["letter"], n["direction"]) == ("芝", 1600, True, "B", "右")
    assert cm.parse_annotation("芝1000m 直線 A / 予報 良")["straight"]
    assert cm.parse_annotation("ダ1200m 右 / 予報 良")["letter"] is None


def test_select_layout_rules():
    m = _master()
    lay, _ = cm.select_layout("05", cm.parse_annotation("芝2400m (左 B)"), m)
    assert lay["lap"] == 2101.9 and lay["straight"] == 525.9 and lay["variant"] == "single"
    lay, _ = cm.select_layout("06", cm.parse_annotation("芝1600m (右 外 C)"), m)
    assert lay["variant"] == "outer" and lay["lap"] == 1877.3
    lay, _ = cm.select_layout("08", cm.parse_annotation("芝2000m (右 A)"), m)  # 集計で裏づけた場: 表記なし=内
    assert lay["variant"] == "inner"
    lay, _ = cm.select_layout("04", cm.parse_annotation("芝2000m (左 A)"), m)  # 新潟は拡充後の集計で裏づけ済み
    assert lay["variant"] == "inner"
    unverified = {**m, "verified_inner_default": ["06", "08", "09"]}
    lay, reason = cm.select_layout("04", cm.parse_annotation("芝2000m (左 A)"), unverified)  # 未検証の場で内外両方ある距離
    assert lay is None and "確認できない" in reason
    lay, _ = cm.select_layout("04", cm.parse_annotation("芝1000m (直線 A)"), m)
    assert lay["kind"] == "straight"
    lay, _ = cm.select_layout("06", cm.parse_annotation("ダ1200m (右)"), m)  # ダートは場だけで決まる
    assert lay["lap"] == 1493 and lay["letter"] is None
    assert cm.select_layout("06", cm.parse_annotation("芝3200m (右 外 A)"), m)[0] is None  # 外・内の両方を使う距離
    assert cm.select_layout("05", cm.parse_annotation("芝1600m (左 A)"), m, jump=True)[0] is None
    assert cm.select_layout("30", cm.parse_annotation("ダ1400m (左)"), m)[0] is None  # 10場以外
    lay, _ = cm.select_layout("05", cm.parse_annotation("芝1600m (左)"), m)  # 文字なし → A と注記
    assert lay["letter"] == "A" and lay["notes"]


def test_invalid_geometry_guard():
    m = json.loads(json.dumps(_master()))
    m["tracks"]["05"]["turf"]["single"]["straight"] = {"*": 1100.0}
    assert cm.select_layout("05", cm.parse_annotation("芝1600m (左 A)"), m)[0] is None


def test_corner_mapping_last_k():
    m = _master()
    lay, _ = cm.select_layout("06", cm.parse_annotation("芝2500m (右 A)"), m)  # 有馬記念
    passes = cm.corner_passes(lay, 2500)
    assert len(passes) >= 4  # 通過数 ≧ 記録数(M3: 数は固定しない)
    data, _ = cm.build_course_data(lay, 2500, 4, True)
    assert data["checkpoint_names"][1:-1] == ["1コーナー", "2コーナー", "3コーナー", "4コーナー"]
    rems = data["checkpoint_rems"]
    assert rems[0] == 2500 and rems[-1] == 0 and all(a > b for a, b in zip(rems, rems[1:]))
    # 短距離(1200m)は3・4コーナーのみ。記録が多すぎる場合は図を出さない
    lay2, _ = cm.select_layout("06", cm.parse_annotation("ダ1200m (右)"), m)
    d2, _ = cm.build_course_data(lay2, 1200, 2, True)
    assert d2["checkpoint_names"][1:-1] == ["3コーナー", "4コーナー"]
    assert cm.build_course_data(lay2, 1200, 4, True)[0] is None


def test_geometry_lengths():
    m = _master()
    lay, _ = cm.select_layout("05", cm.parse_annotation("芝2400m (左 A)"), m)
    s, lap = lay["straight"], lay["lap"]
    r = (lap - 2 * s) / (2 * math.pi)
    assert 2 * s + 2 * math.pi * r == pytest.approx(lap)
    cr = cm.corner_rems(lay)
    assert lap > cr["1"] > cr["2"] > cr["3"] > cr["4"] > s


def test_start_dropped_when_too_close():
    m = _master()
    lay, _ = cm.select_layout("05", cm.parse_annotation("ダ1300m (左)"), m)
    passes = cm.corner_passes(lay, 1300)
    first_gap = (1300 - passes[-2][1]) / cm.LENGTH_M + 1  # 最初のコーナーまでの距離より大きな差
    data, _ = cm.build_course_data(lay, 1300, 2, True, [{1: 0.0, 2: first_gap}, {1: 0.0, 2: 1.0}, {1: 0.0, 2: 0.5}])
    assert not data["show_start"] and data["notes"]
    data2, _ = cm.build_course_data(lay, 1300, 2, True, [{1: 0.0, 2: 1.0}, {1: 0.0, 2: 1.0}, {1: 0.0, 2: 0.5}])
    assert data2["show_start"]
