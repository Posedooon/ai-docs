"""phase231 のテスト: 群の割り当て、履歴が今回より前だけで作られること、前年までの集計がその年を含まないこと、
条件の中の差が手計算と一致、C の外が C と重ならないこと、counts は着順で作る群を数えないこと、HTML。"""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase231_cond_info as q  # noqa: E402


def test_bands():
    assert q.prev_fin_band(None) == "なし" and q.prev_fin_band({"fin": None}) == "なし"
    assert [q.prev_fin_band({"fin": f}) for f in (3, 9, 10)] == ["1-3", "4-9", "10+"]
    assert [q.prev_days_band(d) for d in (None, 28, 29, 90, 91)] == ["なし", "≤28", "29-90", "29-90", "91+"]
    assert [q.prev_cls_band("3勝", c) for c in ("2勝", "3勝", "OP", "重賞", None, "other")] == ["昇級", "同じ", "格下げ", "格下げ", "なし", "なし"]
    assert [q.runs_in_cls_band(n) for n in (1, 2, 3, 4)] == ["1", "2-3", "2-3", "4+"]
    assert [q.career_band(n) for n in (1, 2, 3, 4, 6, 7)] == ["初出走", "2-3", "2-3", "4-6", "4-6", "7+"]
    assert [q.sale_tier(b) for b in (None, "Q1", "Q2", "Q3", "Q4", "Q5", "foreign", "none_jp")] == ["none", "low", "low", "mid", "high", "high", "foreign", "none"]
    assert [q.agg_band(n, v) for n, v in ((50, 3.0), (100, None), (100, -1.0), (100, 1.0), (100, 0.5))] == ["少ない", "少ない", "低い", "高い", "中"]
    assert [q.t1_band(z, (-1.0, -0.3)) for z in (None, -1.0, -0.5, -0.3, 0.0)] == ["なし", "速い", "中", "中", "遅い"]
    assert q.t1_band(0.0, None) == "なし"
    assert [q.same_track_band(r, t) for r, t in ((0, 0), (2, 0), (2, 1))] == ["なし", "あり 3着内なし", "あり 3着内あり"]
    assert [q.post_band(x) for x in (None, 1, 3, 4, 6, 7, 8, 9)] == [None, "1-3", "1-3", "4-6", "4-6", "7-8", "7-8", None]
    assert q.turf_north_band(0) == "なし" and q.turf_north_band(1) == "あり"


def _race(rid, date, track, runners):
    r = p.Race(rid, date, "15:00", 1, track)
    for n, (ab, fin) in runners.items():
        r.runners[n] = {"ab": ab, "fin": fin}
    return r


def test_history_before_only():
    races = [_race("r1", "2020-03-01", "05", {1: (None, 1)}), _race("r2", "2020-06-01", "06", {3: (None, 5)}),
             _race("r3", "2021-09-01", "06", {2: ("取消", None)}), _race("r4", "2021-10-01", "06", {4: (None, 2)})]
    ent = {("r1", 1): {"hid": "h"}, ("r2", 3): {"hid": "h"}, ("r3", 2): {"hid": "h"}, ("r4", 4): {"hid": "h"}}
    cls = {"r1": "2勝", "r2": "3勝", "r3": "3勝", "r4": "3勝"}
    hist = q.build_history(races, ent, cls)
    assert [h["rid"] for h in hist["h"]["runs"]] == ["r1", "r2", "r4"]  # 取消は履歴に入らない
    prior = q.before(hist["h"], "2021-10-01")
    assert [h["rid"] for h in prior] == ["r1", "r2"]  # 今回(r4)は入らない
    info = q.horse_info(prior, "2021-10-01", "3勝", "06")
    assert info["prev"] is None and info["days"] is None  # 直前の r2 から 365 日を超える
    assert info["runs_in_cls"] == 2 and info["career"] == 3 and info["same_runs"] == 1 and info["same_top3"] == 0 and info["north"] == 0
    info2 = q.horse_info(q.before(hist["h"], "2020-06-01"), "2020-06-01", "3勝", "05")
    assert info2["prev"]["rid"] == "r1" and info2["days"] == 92 and info2["prev_cls"] == "2勝"
    assert info2["same_runs"] == 1 and info2["same_top3"] == 1 and info2["career"] == 2
    assert q.before(None, "2021-01-01") == []


def test_yearly_agg_excludes_current_year():
    rows = [{"cls": "未勝利", "trainer": "t", "sire": "s", "surface": "芝", "year": "2020", "top3": True, "exp3": 0.2},
            {"cls": "未勝利", "trainer": "t", "sire": "s", "surface": "芝", "year": "2021", "top3": False, "exp3": 0.2},
            {"cls": "1勝", "trainer": "t", "sire": "s", "surface": "ダート", "year": "2020", "top3": True, "exp3": 0.5}]
    tr, si = q.yearly_agg(rows)
    assert q.agg_value(tr["t"], "2020") == (0, None)
    n, pt = q.agg_value(tr["t"], "2021")
    assert n == 1 and pt == pytest.approx(0.8 / (1 + q.SHRINK) * 100)
    n2, pt2 = q.agg_value(si[("s", "芝")], "2022")
    assert n2 == 2 and pt2 == pytest.approx(0.6 / (2 + q.SHRINK) * 100)
    assert q.agg_value(si.get(("s", "ダート")), "2020") == (0, None)
    q.attach_agg(rows)
    assert rows[0]["trainer_agg"] == "少ない" and rows[1]["trainer_agg"] == "少ない"


def test_attach_t1_tertiles():
    rows = [{"cls": "未勝利", "t1_z": float(v), "train_t1": "n/a"} for v in range(-50, 51)]
    rows += [{"cls": "未勝利", "t1_z": None, "train_t1": "n/a"}, {"cls": "1勝", "t1_z": -99.0, "train_t1": "n/a"}]
    edges = q.attach_t1(rows)
    assert edges is not None and edges[0] < 0 < edges[1]
    bands = [r["train_t1"] for r in rows]
    assert bands[0] == "速い" and bands[50] == "中" and bands[100] == "遅い" and bands[101] == "なし" and bands[102] == "n/a"
    assert abs(bands[:101].count("速い") - bands[:101].count("遅い")) <= 1  # 三分位なので速い・遅いはほぼ同数
    assert q.attach_t1([{"cls": "未勝利", "t1_z": 0.0, "train_t1": "n/a"}]) is None  # 行が少ないと境を作らない


def _rows():
    """2 日 × 条件(3勝 / 1勝)× 群(prev_fin 1-3 / 4-9 = 基準)× 4 頭。3着内は 1-3 が 1/4、4-9 が 2/4。"""
    rows, i = [], 0
    for date in ("2021-01-05", "2021-01-06"):
        for cls in ("3勝", "1勝"):
            for g, top3s in (("1-3", (True, False, False, False)), ("4-9", (True, True, False, False))):
                for t in top3s:
                    rows.append({"date": date, "year": date[:4], "race": i, "cls": cls, "track_code": "05", "popg": "1-3", "top3": t, "exp3": 0.4,
                                 "win_ret": 0.0, "place_ret": 1.5 if t else 0.0, **{k: "x" for k in q.INFO}, "prev_fin": g})
            i += 1
    return rows


def test_table_study_diff_matches_hand():
    rows = _rows()
    t = q.Table(rows, p.Boot2([r["date"] for r in rows], n_boot=20))
    st = {"key": "3勝クラス", "col": "cls", "in": ("3勝",), "main_pop": "1-3", "infos": ("prev_fin",)}
    c, nc = t.cond_masks(st)
    assert not np.any(c & nc) and int(c.sum()) == 16 and int(nc.sum()) == 16  # C の外は C と重ならない
    s = t.study(st)
    cell = s["info"]["prev_fin"]["pop"]["1-3"]["1-3"]
    assert cell["n"] == 8 and cell["vs_base"]["top3_pt"]["v"] == pytest.approx(-25.0)  # 2/8 − 4/8(exp3 は共通)
    assert cell["vs_base"]["place_roi"]["v"] == pytest.approx((2 * 1.5 / 8 - 4 * 1.5 / 8) * 100)
    assert cell["out"]["n"] == [8, 8] and cell["interaction"]["top3_pt"]["v"] == pytest.approx(0.0)  # C の外も同じ差
    assert cell["halves"]["top3_pt"] == [pytest.approx(-25.0), None]  # 後半の行は無い
    assert "vs_base" not in s["info"]["prev_fin"]["pop"]["1-3"]["4-9"]  # 基準の群
    assert s["info"]["prev_fin"]["pop"]["8+"]["1-3"]["n"] == 0
    rep = t.report()
    assert rep["candidates"]["n_cells"] == 1 and rep["candidates"]["list"] == []  # 後半が無いので候補にならない
    html = q.build_html({"report": rep, "rows": len(rows), "made_at": "x", "head": "y"})
    assert "3勝クラス" in html and "条件を満たす組なし" in html


def test_counts_body_skips_result_groups():
    body = q.counts_body(_rows())
    assert body["3勝クラス"]["n"] == 16 and body["3勝クラス"]["pop"] == {"1-3": 16, "8+": 0}
    assert set(body["3勝クラス"]["info"]) == {"prev_days", "prev_cls", "runs_in_cls"}  # 着順で作る prev_fin は数えない
    assert sum(body["3勝クラス"]["info"]["prev_days"].values()) == 0  # 群の名前に無い値("x")は数えない
