import sqlite3

import numpy as np
import pytest

from paddock import looks as K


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


def test_visible_drops_person_shape_overlay_and_label():
    person = np.zeros((720, 1280), bool)
    person[100:500, 600:700] = True
    vis = K.visible((720, 1280), (0, 0), (1280, 720), person, L=100)
    assert not vis[300, 650] and not vis[300, 599]  # 人の形と、少し太らせた所
    assert vis[300, 598] and vis[300, 800]
    assert not vis[700, 800]  # 画面の下の字幕
    assert not vis[50, 100] and vis[50, 600]  # 左上の場名だけ
    assert K.visible((720, 1280), (0, 0), (1280, 720), None, L=100)[300, 650]


def test_near_points():
    m = K.near_points((50, 60), [(10, 10), (50, 40)], 5)
    assert m[10, 10] and m[10, 14] and not m[10, 16]
    assert m[40, 50] and not m[25, 30]
    assert not K.near_points((50, 60), [], 5).any()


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
    """胴は行 100〜180・列 100〜300(L 200)。列 100〜150 は腹の後ろが上がって腹の線が 160、列 236〜244 に脚(行 260 まで)。"""
    mask = np.zeros((300, 400), bool)
    mask[100:181, 100:301] = True
    mask[161:181, 100:151] = False
    mask[100:261, 236:245] = True
    return mask


def test_col_lines_top_belly_and_leg():
    mask = synthetic_horse()
    xs = np.arange(0, 400, 2)
    top, bot = K.col_lines(mask, np.ones_like(mask), xs, L=200)
    at = {int(x): (t, b) for x, t, b in zip(xs, top, bot)}
    assert at[200] == (100, 180) and at[120] == (100, 160)
    assert at[240][1] == 260  # 脚の列は深く出る
    assert np.isnan(at[50][0]) and np.isnan(at[50][1])


def test_col_lines_ignores_leg_crossing_under_belly():
    mask = synthetic_horse()
    mask[220:291, 190:211] = True  # 腹の下を横切る前脚(腹とは離れている)
    xs = np.array([200])
    top, bot = K.col_lines(mask, np.ones_like(mask), xs, L=200)
    assert top[0] == 100 and bot[0] == 180


def test_col_lines_nan_when_line_hidden_or_no_background():
    mask = synthetic_horse()
    xs = np.array([200])
    vis = np.ones_like(mask)
    vis[175:190, 190:210] = False  # 腹の線が人の形の中
    top, bot = K.col_lines(mask, vis, xs, L=200)
    assert top[0] == 100 and np.isnan(bot[0])
    full = np.zeros_like(mask)
    full[100:, 150:250] = True  # 下まで馬(背景が無い)
    assert np.isnan(K.col_lines(full, np.ones_like(mask), xs, L=200)[1][0])


def test_shape_windows_from_thighs():
    mid, flank = K.shape_windows(130, 290, L=200)
    assert np.allclose(mid, (196, 224)) and np.allclose(flank, (130, 210))
    _, flank_r = K.shape_windows(290, 130, L=200)  # 頭が左でも腹の後ろは後ろの腿〜真ん中
    assert np.allclose(flank_r, (210, 290))
    assert K.shape_windows(None, 290, L=200) is None and K.shape_windows(130, 170, L=200) is None


def test_shape_vals_depth_and_rise():
    mask = synthetic_horse()
    xs = np.arange(0, 400, 2)
    top, bot = K.col_lines(mask, np.ones_like(mask), xs, L=200)
    depth, rise = K.shape_vals(top, bot, xs, K.shape_windows(130, 290, L=200), L=200)
    assert abs(depth - 0.4) < 1e-9 and abs(rise - 0.25) < 1e-9  # (180 − 160) / 80
    assert K.shape_vals(top, bot, xs, None, L=200) == (None, None)
    nan = np.full(len(xs), np.nan)
    assert K.shape_vals(nan, nan, xs, K.shape_windows(130, 290, L=200), L=200) == (None, None)


def test_pick_masks_horse_with_most_points_and_people():
    cats = ["__background__", "person", "horse"]
    a = np.zeros((100, 200), bool)
    a[20:60, 20:100] = True  # 体の点が入る馬
    b = np.zeros((100, 200), bool)
    b[0:100, 110:200] = True  # 大きいが点の入らない隣の馬
    p = np.zeros((100, 200), bool)
    p[10:90, 60:80] = True
    pts = {"tail_base": (90, 30), "neck_base": (30, 30), "back_middle": (60, 25), "nose": (5, 5)}
    horse, person = K.pick_masks([2, 2, 1, 1], [0.9, 0.99, 0.95, 0.5], [a, b, p, b], cats, pts)
    assert horse is a and person.sum() == p.sum()  # 確からしさの低い人は入れない
    horse, person = K.pick_masks([2], [0.9], [b], cats, pts)
    assert horse is None and person is None
    horse, person = K.pick_masks([2], [0.9], [a], cats, pts)
    assert horse is a and not person.any()


def test_lead_offset_nose_ahead_of_handler_is_positive():
    cats = ["__background__", "person", "horse"]
    horse = np.zeros((300, 600), bool)
    horse[100:250, 200:450] = True  # 頭は左(首の付け根が尾の付け根より左)
    pts = {"tail_base": (440, 150), "neck_base": (260, 140), "nose": (210, 200)}
    boxes = np.array([[230, 120, 290, 250],  # 頭の側の引く人(真ん中 260)
                      [500, 0, 540, 100],  # 柵の向こうの人
                      [190, 90, 460, 260]], float)  # 馬の枠(使わない。形から作る)
    labels = np.array([1, 1, 2])
    scores = np.array([0.9, 0.9, 0.9])
    got = K.lead_offset(boxes, labels, scores, cats, horse, pts)
    assert got == pytest.approx((260 - 210) / 180)  # 鼻が人より進む向き(左)に 50 画素 = 体の長さ 180 の 0.28
    mirrored = {"tail_base": (600 - 440, 150), "neck_base": (600 - 260, 140), "nose": (600 - 210, 200)}
    mb = np.array([[600 - 290, 120, 600 - 230, 250], [60, 0, 100, 100], [140, 90, 410, 260]], float)
    assert K.lead_offset(mb, labels, scores, cats, horse[:, ::-1], mirrored) == pytest.approx(got)
    assert K.lead_offset(boxes[1:], labels[1:], scores[1:], cats, horse, pts) is None  # 引く人がいない
    assert K.lead_offset(boxes, labels, scores, cats, horse, {"nose": (210, 200)}) is None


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
