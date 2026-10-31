"""phase173 ペースの見込み: 読むファイルの守り・区分の確率・標準の寄せ・手掛かり・過去走は前日まで。"""
from __future__ import annotations

import gzip
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai import hana  # noqa: E402
from keiba_ai import pace_prob as pp  # noqa: E402
import phase173_pace_fit as fit  # noqa: E402


def ra_line(race_id: str, f3: str = "345", kind: str = "7", track: str = "17") -> bytes:
    """RA の 1 行(ファイル名<TAB>レコード)。使う位置だけ埋める。"""
    rec = bytearray(b" " * 1270)
    rec[0:3] = b"RA" + kind.encode()
    rec[3:11] = b"20250101"
    rec[11:15] = race_id[:4].encode()
    rec[15:19] = b"0601"
    rec[19:27] = race_id[4:].encode()
    rec[616:618] = b"11"
    rec[697:701] = b"1600"
    rec[705:707] = track.encode()
    rec[969:972] = f3.encode()
    return b"RA_x.txt\t" + bytes(rec) + b"\r\n"


def write_gz(path: Path, lines: list[bytes]) -> None:
    with gzip.open(path, "wb") as f:
        f.write(b"".join(lines))


def test_read_first3f_only_dev_files(tmp_path):
    with pytest.raises(fit.GuardError):
        fit.read_first3f(("main_target_2015.txt.gz",), tmp_path)
    assert all(n.startswith("dev_target_") for n in fit.RA_FILES)
    assert not any("main_target" in n for n in fit.RA_FILES)


def test_read_first3f_year_guard_and_values(tmp_path):
    write_gz(tmp_path / "dev_target_2021.txt.gz", [ra_line("202105010101"), ra_line("202105010102", f3="000"),
                                                    ra_line("202105010103", track="51"), ra_line("202105010104", kind="2")])
    assert fit.read_first3f(("dev_target_2021.txt.gz",), tmp_path) == {"202105010101": 34.5}
    write_gz(tmp_path / "dev_target_2022.txt.gz", [ra_line("201505010101")])
    with pytest.raises(fit.GuardError):
        fit.read_first3f(("dev_target_2022.txt.gz",), tmp_path)


def test_group_probs_sum_and_direction():
    for eh in (-2.0, 0.0, 0.7):
        p = pp.group_probs(eh, 1.0, -0.4, 0.4)
        assert abs(sum(p) - 1) < 1e-12 and all(x >= 0 for x in p)
    assert pp.group_probs(-1.0, 1.0, -0.4, 0.4)[0] > pp.group_probs(1.0, 1.0, -0.4, 0.4)[0]


def test_class_and_going():
    assert pp.race_class("3歳未勝利", "サラ系３歳 未勝利") == "未勝利"
    assert pp.race_class("若潮S", "サラ系４歳以上 ３勝クラス") == "3勝"
    assert pp.race_class("有馬記念", "サラ系３歳以上 オープン") == "OP"
    assert pp.going(None) == "良" and pp.going("稍重") == "稍重"


def _row(tc, sf, dist, heads=12, going="良", cls="3歳未勝利"):
    return {"track_code": tc, "surface": sf, "dist": dist, "heads": heads, "going": going, "race_name": cls, "conditions": ""}


def test_standard_falls_back_to_band():
    rows = [_row("05", "芝", 1600) for _ in range(25)] + [_row("06", "芝", 1600)] * 3
    y = [35.0] * 25 + [36.0] * 3
    std = pp.fit_standard(rows, y)
    assert "05|芝|1600" in std["levels"] and "06|芝|1600" not in std["levels"] and "band|芝|1600" in std["levels"]
    assert abs(pp.standard_value(_row("05", "芝", 1600), std) - 35.0) < 1e-6
    assert abs(pp.standard_value(_row("06", "芝", 1600), std) - 36.0) < 1e-6
    assert pp.standard_value(_row("05", "ダ", 1200), std) is None  # 帯も無ければ出さない


def test_race_features():
    rows = [[0.1, 0, 0, 0.8, 0, 0, 0, 0, 0, 0], [0.2, 0, 0, 0.5, 0, 0, 0, 0, 0, 0], [0.6, 0, 0, 0.0, 0, 0, 0, 0, 0, 0],
            [0.9, 0, 0, 0.0, 0, 0, 0, 0, 0, 0]]
    f = pp.race_features(rows, [0.5, 0.3, 0.15, 0.05], [-1.0, None, 0.5, 2.0], 1.0)
    assert f[0] == 3 and f[1] == 0.5
    assert abs(f[2] - (1 - 0.3)) < 1e-9 and abs(f[3] - 1.3) < 1e-9
    assert abs(f[4] - (-0.25)) < 1e-9  # 上位 3 頭のうち z のある 2 頭の平均
    assert abs(f[5] - f[2]) < 1e-9
    assert pp.race_features(rows, [0.5, 0.3, 0.15, 0.05], [None] * 4, 0.0)[4:] == [0.0, 0.0]


def test_horse_pace_uses_only_before_date():
    zs = [("2023-01-01", 9.0), ("2024-05-01", 1.0), ("2024-05-02", 3.0), ("2024-06-01", 100.0)]
    assert pp.horse_pace(zs, "2024-06-01") == 2.0  # 当日と 365 日より前は使わない
    assert pp.horse_pace([], "2024-06-01") is None


def test_pace_z_fallback():
    stats = pp.pace_stats([("05", "芝", 1600, float(v)) for v in range(40)])
    z = pp.pace_z(19.5, "05", "芝", 1600, stats)
    assert abs(z) < 1e-9
    assert pp.pace_z(19.5, "06", "芝", 1600, stats) is not None  # 帯の 1600 に寄せる
    assert pp.pace_z(None, "05", "芝", 1600, stats) is None


def test_collect_uses_previous_days_only():
    days = {
        "2024-01-01": {"r1": {"track_code": "05", "surface": "芝", "dist": 1600, "heads": 6, "going": "良", "race_name": "",
                              "conditions": "", "raw": 1.0,
                              "ents": [(f"h{i}", "j", i, "1-1" if i == 1 else f"{i}-{i}", True) for i in range(1, 7)]}},
        "2024-01-02": {"r2": {"track_code": "05", "surface": "芝", "dist": 1600, "heads": 6, "going": "良", "race_name": "",
                              "conditions": "", "raw": 2.0,
                              "ents": [(f"h{i}", "j", i, f"{i}-{i}", True) for i in range(1, 7)]}},
    }
    hpart = {"p0": 0.1, "coef": {n: 0.0 for n in hana.NAMES}}
    stats = {"05|芝|1600": (0.0, 1.0, 100)}
    out, _ = fit.collect(days, "2024-01-01", "2024-01-02", hpart, stats, {})
    first, second = out
    assert first["feats"][4] == 0.0  # 初日は過去走が無い
    assert second["feats"][4] == 1.0  # 前日のレースの z(1.0)だけ。当日の 2.0 は使わない
    assert first["feats"][3] == 0.0 and second["feats"][3] == 1.0  # 前日の逃げ(h1)の割合


def test_day_probs_hidden_when_show_false():
    conn = sqlite3.connect(":memory:")
    assert pp.day_probs(conn, {"x": {"horses": []}}, "2026-11-01", {"jra": {"show": False}}, {"jra": {}}) == {}


def test_line_text():
    assert pp.line_text((0.45, 0.35, 0.2)) == "速め 45% · 平均 35% · 遅め 20%"


def test_site_pace_line():
    import build_site as bs

    assert bs.pace_line(None) == ""
    html = bs.pace_line((0.45, 0.35, 0.2))
    assert "<b>ペース</b>" in html and "速め 45%" in html and "いつもと比べて" in html
    g = bs.formation_groups({1: 1, 2: 2, 3: 3}, 3, {}, [], pace_p=(0.2, 0.5, 0.3))
    assert "遅め 30%" in g
