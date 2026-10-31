"""phase167 コースの起伏: 書き写しの二重確認・回りの選び方・表示の文。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import course_elevation as ce  # noqa: E402
from keiba_ai.course_map import load_master  # noqa: E402

DATA = ce.load()
MASTER = load_master()
RECORD = (ROOT / "reports" / "phase167_logs" / "elevation_source.md").read_text(encoding="utf-8")


def _values(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("rise_m", "m") and v is not None:
                yield v
            else:
                yield from _values(v)
    elif isinstance(node, list):
        for v in node:
            yield from _values(v)


def test_all_tracks_present():
    assert set(DATA["jra"]) == {f"{i:02d}" for i in range(1, 11)}
    assert set(DATA["nar"]) == {"30", "35", "36", "42", "43", "44", "45", "46", "47", "48", "50", "51", "54", "55"}


def test_every_number_is_in_the_record():
    """json の高低差の数値は全部、取得記録の表か本文の数値の節に文字として現れる(転記の二重確認)。"""
    for region in ("jra", "nar"):
        for code, track in DATA[region].items():
            for v in _values(track):
                s = f"{v:g}"
                assert s in RECORD, (region, code, s)


def test_representative_values():
    j = DATA["jra"]
    assert j["05"]["turf"]["single"]["rise_m"] == 2.7 and j["05"]["dirt"]["rise_m"] == 2.5
    assert j["06"]["turf"]["inner"]["rise_m"] == j["06"]["turf"]["outer"]["rise_m"] == 5.3
    assert j["08"]["turf"]["outer"]["rise_m"] == 4.3 and j["09"]["dirt"]["rise_m"] == 1.6
    assert DATA["nar"]["35"]["turf"]["rise_m"] == 4.6 and DATA["nar"]["44"]["dirt"]["flat"] is True


def test_entries_variant_choice():
    # 単一の芝
    assert [x for x, _ in ce.entries(DATA, "jra", "05", "芝", distance=2400, master=MASTER)] == [None]
    # 中山は内外で同じなので 1 行
    assert len(ce.entries(DATA, "jra", "06", "芝", distance=2000, master=MASTER)) == 1
    # 京都 芝1800 は外回りの表にだけある → 外回り
    assert [x for x, _ in ce.entries(DATA, "jra", "08", "芝", distance=1800, master=MASTER)] == ["外回り"]
    # 京都 芝1600 は両方にある・表記なし → 両方を出す
    assert [x for x, _ in ce.entries(DATA, "jra", "08", "芝", distance=1600, master=MASTER)] == ["内回り", "外回り"]
    # コース図の判定があればそれを使う
    assert [x for x, _ in ce.entries(DATA, "jra", "08", "芝", "inner", 1600, MASTER)] == ["内回り"]
    # 新潟の直線コース・障害(芝ダ不明)・表に無い場は出さない
    assert ce.entries(DATA, "jra", "04", "芝", "straight", 1000, MASTER) == []
    assert ce.entries(DATA, "jra", "05", None) == []
    assert ce.entries(DATA, "jra", "99", "芝") == []
    assert ce.entries(DATA, "nar", "44", "ダート")[0][1]["flat"] is True
    assert ce.entries(DATA, "nar", "44", "芝") == []


def test_summary_text():
    t = ce.lines("jra", "05", "芝", distance=2400, data=DATA, master=MASTER)
    assert len(t) == 1 and t[0].startswith("高低差 2.7m。") and "直線(残り460〜300m) 上り 約2m" in t[0]
    n = ce.lines("jra", "06", "芝", distance=2500, data=DATA, master=MASTER)[0]
    assert "ゴール前(残り180〜70m) 急な上り 2.2m" in n
    assert ce.lines("nar", "42", "ダート", data=DATA) == ["高低差 平坦(公式の表)"]
    assert ce.lines("nar", "54", "ダート", data=DATA) == ["高低差 1.58m"]
    two = ce.lines("jra", "08", "芝", distance=2000, data=DATA, master=MASTER)
    assert two[0].startswith("内回り: 高低差 3.1m") and two[1].startswith("外回り: 高低差 4.3m")


def test_site_section():
    import build_site as bs
    assert bs.elevation_section("jra", "05", None) == ""
    s = bs.elevation_section("jra", "09", "ダート", distance=1800)
    assert "<h4>コースの起伏</h4>" in s and "高低差 1.6m" in s and "JRA のコース紹介" in s
    assert "地方競馬情報サイト" in bs.elevation_section("nar", "47", "ダート")
