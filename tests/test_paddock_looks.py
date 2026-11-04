import sqlite3
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import looks as K  # noqa: E402


def test_body_frame_points_belly_down_both_directions():
    o, eu, ev, L = K.body_frame((300, 100), (100, 100))  # 頭が左
    assert L == 200 and np.allclose(eu, [-1, 0]) and np.allclose(ev, [0, 1])
    _, eu, ev, _ = K.body_frame((100, 100), (300, 100))  # 頭が右
    assert np.allclose(eu, [1, 0]) and np.allclose(ev, [0, 1])


def test_uv_grid_with_offset():
    o, eu, ev, L = K.body_frame((300, 100), (100, 100))
    u, v = K.uv_grid((200, 300), o, eu, ev, L, offset=(50, 20))
    x, y = o + L * (0.5 * eu + 0.2 * ev)  # (200, 140) → 切り抜きでは (150, 120)
    assert np.isclose(u[int(y) - 20, int(x) - 50], 0.5) and np.isclose(v[int(y) - 20, int(x) - 50], 0.2)


def test_visible_drops_person_overlay_and_label():
    vis = K.visible((720, 1280), (0, 0), (1280, 720), [[600, 100, 700, 500]], L=100)
    assert not vis[300, 650] and not vis[300, 598]  # 人の枠と、少し広げた所
    assert vis[300, 800]
    assert not vis[700, 800]  # 画面の下の字幕
    assert not vis[50, 100] and vis[50, 600]  # 左上の場名だけ


def test_lather_keeps_blob_drops_thin_streak_and_dim_white():
    sat = np.full((100, 100), 150)
    val = np.full((100, 100), 60)
    sat[20:32, 20:32], val[20:32, 20:32] = 10, 240  # 白い泡(12 画素四方)
    sat[60, 10:90], val[60, 10:90] = 10, 250  # 細い光の筋(1 画素)
    sat[70:82, 70:82], val[70:82, 70:82] = 10, 110  # 彩度は低いが暗い(泡ではない)
    m = K.lather_mask(sat, val, np.ones((100, 100), bool), L=300)
    assert m[26, 26] and m.sum() >= 100
    assert not m[60].any() and not m[76, 76]
    assert not K.lather_mask(sat, val, np.zeros((100, 100), bool), L=300).any()


def test_gloss_vals_flat_and_highlights():
    val = np.full((100, 100), 100)
    region = np.ones((100, 100), bool)
    assert K.gloss_vals(val, region) == (0.0, 0.0)
    val[:5, :] = 250  # 5% が光る
    hi, peak = K.gloss_vals(val, region)
    assert abs(hi - 0.05) < 1e-9 and peak > 0.9
    assert K.gloss_vals(val, np.zeros((100, 100), bool)) == (None, None)


def synthetic_horse():
    """頭が左。T (300, 100)・N (100, 100)・L 200。胴は v 0〜0.4(y 100〜180)、u 0.3 の列に脚(y 230 まで)。"""
    mask = np.zeros((300, 400), bool)
    mask[100:181, 100:301] = True
    mask[100:231, 236:245] = True  # u = 0.3 前後の脚
    o, eu, ev, L = K.body_frame((300, 100), (100, 100))
    return mask, o, eu, ev, L


def test_underline_from_below_skips_leg_by_quantile():
    mask, o, eu, ev, L = synthetic_horse()
    us = np.round(np.arange(0.1, 0.951, 0.01), 3)
    d = K.underline_depth(mask, np.ones_like(mask), o, eu, ev, L, us)
    assert abs(d[np.isclose(us, 0.5)][0] - 0.4) < 0.011
    assert d[np.isclose(us, 0.3)][0] > 0.6  # 脚の列は深く出る
    mid, flank, tuck = K.shape_vals(d, us, (0.25, 0.6), (0.2, 0.6))
    assert abs(mid - 0.4) < 0.011 and abs(flank - 0.4) < 0.011 and abs(tuck - 1.0) < 0.05


def test_underline_nan_when_edge_hidden_or_no_background():
    mask, o, eu, ev, L = synthetic_horse()
    us = np.array([0.5])
    vis = np.ones_like(mask)
    vis[175:190, 180:220] = False  # 腹の線が人の枠の中
    assert np.isnan(K.underline_depth(mask, vis, o, eu, ev, L, us)[0])
    full = np.ones_like(mask)  # 下まで馬(背景が無い)
    assert np.isnan(K.underline_depth(full, np.ones_like(mask), o, eu, ev, L, us)[0])


def test_shape_windows_from_thighs_and_fallback():
    mid, flank = K.shape_windows(0.2, 1.0)
    assert np.allclose(mid, (0.53, 0.67)) and np.allclose(flank, (0.2, 0.6))
    assert K.shape_windows(None, 1.0) == (K.MID_U, K.FLANK_U)
    assert K.shape_windows(0.5, 0.6) == (K.MID_U, K.FLANK_U)


def test_shape_vals_flank_is_highest_point():
    us = np.round(np.arange(0.1, 0.951, 0.01), 3)
    d = np.full(len(us), 0.45)
    d[(us >= 0.3) & (us <= 0.35)] = 0.3  # 腹の後ろが上がっている
    mid, flank, tuck = K.shape_vals(d, us, (0.5, 0.65), (0.2, 0.6))
    assert mid == 0.45 and abs(flank - 0.3) < 1e-9 and abs(tuck - 0.3 / 0.45) < 1e-9
    assert K.shape_vals(np.full(len(us), np.nan), us) == (None, None, None)


def test_race_centered():
    rows = [{"clip": "202611010501_01", "g": 0.2}, {"clip": "202611010501_02", "g": 0.5},
            {"clip": "202611010501_03", "g": 0.1}, {"clip": "202611010502_01", "g": 0.9},
            {"clip": "202611010502_02", "g": None}]
    K.race_centered(rows, "g")
    assert [round(r.get("g_rel", -9), 6) for r in rows] == [0.0, 0.3, -0.1, 0.0, -9]


def test_meta_key_and_pre_race_columns_only(tmp_path):
    db = tmp_path / "jv.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE races (race_id TEXT, date TEXT, track_code TEXT, race_number INTEGER)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, sex_age TEXT, body_weight "
              "INTEGER, body_weight_diff INTEGER, finish_position INTEGER, win_odds REAL)")
    c.execute("CREATE TABLE horses_jv (horse_id TEXT, coat TEXT)")
    c.execute("INSERT INTO races VALUES ('202605041101', '2026-11-01', '05', 1)")
    c.execute("INSERT INTO entries VALUES ('202605041101', 'H1', 6, '牡2', 478, -6, 1, 2.5)")
    c.execute("INSERT INTO horses_jv VALUES ('H1', '栗毛')")
    c.commit()
    c.close()
    m = K.meta("20261101", db)
    assert list(m) == ["202611010501_06"]
    assert m["202611010501_06"] == {"horse_id": "H1", "sex_age": "牡2", "body_weight": 478, "body_weight_diff": -6,
                                    "coat": "栗毛"}
