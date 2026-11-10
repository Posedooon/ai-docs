"""phase256 6 章 展開図の上がりやすい矢印と今日のここまでの前残り・差し(site_corner)のテスト。"""
import json
import random
import sqlite3
from collections import defaultdict, deque

import numpy as np

import horse_aptitude as ha
import phase87_front_bias as p87
import phase254_corner_bias as p254
import phase256_up_arrows as p256
import site_corner as sc
import site_shape

REG = {"region": "jra", "cut_weak": 0.05, "cut_strong": 0.09, "base": {}, "market": sc.load_config()["regions"]["jra"]["market"]}


def _db():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE races (race_id TEXT PRIMARY KEY, date TEXT, track_code TEXT, surface TEXT, distance_m INTEGER, "
              "conditions TEXT, race_name TEXT, direction TEXT, track_condition TEXT)")
    c.execute("CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL, "
              "passing_order TEXT, time REAL, final_3f REAL, margin TEXT, popularity INTEGER, post_position INTEGER)")
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER)")
    c.execute("CREATE TABLE page_cache (cache_key TEXT PRIMARY KEY, content TEXT)")
    return c


def _add(c, rid, date, rows, surface="ダート", cond="3歳以上1勝クラス", name="", direction="右", dist=1400, track=None):
    c.execute("INSERT INTO races VALUES (?,?,?,?,?,?,?,?,?)", (rid, date, track or rid[4:6], surface, dist, cond, name, direction, "良"))
    for hid, num, fin, odds, pas in rows:
        c.execute("INSERT INTO entries (race_id, horse_id, horse_number, finish_position, win_odds, passing_order) VALUES (?,?,?,?,?,?)",
                  (rid, hid, num, fin, odds, pas))


def test_arrows_same_as_phase256():
    rnd = random.Random(1)
    for _ in range(300):
        n = rnd.randint(1, 18)
        scores = {i: (None if rnd.random() < 0.2 else rnd.uniform(-0.5, 0.5)) for i in range(1, n + 1)}
        assert sc.arrows(scores, n) == p256.arrows(scores, n)
    assert sc.score([9, 9, 1, 1, 1, 1, 1]) == p256.score([9, 9, 1, 1, 1, 1, 1])


def test_past_values_same_as_load_races():
    """ランダムな DB で、site_corner の近走の値と phase256(ha.load_races → run_values → 5 走)の値が同じ。"""
    rnd = random.Random(7)
    c = _db()
    horses = [f"h{i}" for i in range(30)]
    dates = [f"2024-01-{d:02d}" for d in range(1, 21)]
    k = 0
    for d in dates:
        for _ in range(3):
            k += 1
            rid = f"20240{k:03d}01{k % 12 + 1:02d}"
            ids = rnd.sample(horses, rnd.randint(4, 10))
            n = len(ids)
            fins = list(range(1, n + 1))
            rnd.shuffle(fins)
            rows = []
            for num, (h, f) in enumerate(zip(ids, fins), start=1):
                odds = 0.0 if rnd.random() < 0.05 else rnd.uniform(1.5, 80)
                fin = None if rnd.random() < 0.05 else f
                pas = "" if rnd.random() < 0.05 else f"{rnd.randint(1, n)}-{rnd.randint(1, n)}"
                rows.append((h, num, fin, odds, pas))
            kind = rnd.random()
            _add(c, rid, d, rows, surface="障害" if kind < 0.05 else "ダート", cond="2歳新馬" if 0.05 <= kind < 0.12 else "1勝クラス")
    D = "2024-01-15"
    got = sc.past_values(c, horses, D)
    hist = defaultdict(lambda: deque(maxlen=5))
    for r in ha.load_races(c, end="2099-12-31"):
        if r.date >= D:
            break
        vals = p256.run_values(r, None)
        for x in r.runners:
            if vals[x.number]["rank"] is not None:
                hist[x.horse_id].append(vals[x.number]["rank"])
    for h in horses:
        exp = p256.score(hist[h]) if h in hist else None
        g = sc.score(got.get(h) or [])
        assert (exp is None and g is None) or abs(exp - g) < 1e-12, h


def test_race_r_same_as_phase254():
    rnd = np.random.default_rng(3)
    for lam in (0.0, 0.75):
        for _ in range(50):
            n = int(rnd.integers(5, 17))
            p = rnd.uniform(0.02, 0.9, n)
            top = np.zeros(n, bool)
            top[rnd.choice(n, 3, replace=False)] = True
            ranks = list(rnd.permutation(n) + 1)
            exp = p254.wslope(top.astype(float) - p, p87.centered_rank(ranks), p254.weights(p, lam))
            assert abs(sc.race_r(list(top), list(p), ranks, lam) - exp) < 1e-12
    assert sc.race_r([True, True, False, False, False], [0.3] * 5, [1, 2, 3, 4, 5], 0.0) is None  # 3着内が 2 頭
    assert sc.race_r([True, True, True, False, False], [0.3] * 5, [1, 2, None, 4, 5], 0.0) is None  # 位置の欠け


def test_lean_levels():
    assert sc.lean(None, 0, REG) is None
    assert sc.lean(0.1, 3, REG) == {"b": 0.1, "n": 3, "side": "差し寄り", "level": "強め"}
    assert sc.lean(-0.06, 2, REG)["side"] == "前残り" and sc.lean(-0.06, 2, REG)["level"] == "弱め"
    assert sc.lean(0.01, 4, REG) == {"b": 0.01, "n": 4, "side": None, "level": "はっきりしない"}


def _race_rows(order_front_wins: bool, n=8):
    """先頭から順に 1〜n 番(通過順 = 馬番)。前が勝つか、後ろが勝つか。"""
    rows = []
    for num in range(1, n + 1):
        fin = num if order_front_wins else n + 1 - num
        rows.append((f"x{num}", num, fin, 3.0 + num, f"{num}-{num}"))
    return rows


def test_day_lean_uses_only_prior_races_same_track_surface():
    c = _db()
    D = "2026-11-14"
    _add(c, "202605050101", D, _race_rows(True))   # 東京 1R ダ 前が来た
    _add(c, "202605050102", D, _race_rows(True))   # 東京 2R ダ 前が来た
    _add(c, "202605050104", D, _race_rows(False))  # 東京 4R ダ(3R より後なので数えない)
    _add(c, "202605050103", D, _race_rows(False), surface="芝")  # 東京 3R 芝(芝ダが違う)
    _add(c, "202608050101", D, _race_rows(False))  # 京都 1R(場が違う)
    recs = sc.add_r(sc.day_recs_db(c, D, "jra"), REG)
    rs = {x["race_id"]: x["r"] for x in recs}
    assert rs["202605050101"] < 0 and rs["202605050104"] > 0
    ln = sc.lean_for(recs, "05", "ダート", 3, REG)
    assert ln["n"] == 2 and ln["races"] == ["202605050101", "202605050102"]
    assert abs(ln["b"] - round((rs["202605050101"] + rs["202605050102"]) / 4, 4)) < 1e-9
    assert ln["side"] == "前残り"
    assert sc.lean_for(recs, "05", "ダート", 1, REG) is None  # 前のレースが無い


def test_jra_reads_corner_table_when_passing_is_empty():
    c = _db()
    D = "2026-11-14"
    rows = [(h, num, fin, odds, "") for h, num, fin, odds, _p in _race_rows(False, 6)]
    _add(c, "202605050101", D, rows)
    html = ("<table class=\"Corner_Num\"><tr><th>3コーナー</th><td>6,5-4(3,2)1</td></tr>"
            "<tr><th>4コーナー</th><td>6,5,4,3,2,1</td></tr></table>")
    c.execute("INSERT INTO page_cache VALUES (?, ?)", ("https://race.netkeiba.com/race/result.html?race_id=202605050101", html))
    recs = sc.day_recs_db(c, D, "jra")
    assert recs[0]["ranks"] == {6: 1, 5: 2, 4: 3, 3: 4, 2: 4, 1: 6}
    assert sc.add_r(recs, REG)[0]["r"] < 0  # 3角で前の 6・5・4 が 1〜3着 → 前が来た


def test_nar_live_memo_parses_each_page_once(tmp_path, monkeypatch):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE nar_live_results (race_id TEXT PRIMARY KEY, date TEXT, fetched_at TEXT, status TEXT, sha256 TEXT, html_zlib BLOB)")
    import zlib
    c.execute("INSERT INTO nar_live_results VALUES (?,?,?,?,?,?)", ("202644111001", "2026-11-10", "t", "confirmed", "s1", zlib.compress(b"x")))
    calls = []

    def fake(html, rid):
        calls.append(rid)
        return {"v": sc.MEMO_V, "track": "44", "surface": "ダート", "distance": 1200, "conditions": "C1", "race_name": "",
                "direction": "右", "ents": [[f"h{i}", i, i, 2.0 + i, None, i, 1] for i in range(1, 7)],
                "strs": {"4": "6,5-4,3,2,1"}}
    monkeypatch.setattr(sc, "_parse_live", fake)
    a = sc.day_recs_nar_live(c, "2026-11-10", set(), tmp_path)
    b = sc.day_recs_nar_live(c, "2026-11-10", set(), tmp_path)
    assert calls == ["202644111001"] and a == b and a[0]["R"] == 1
    assert a[0]["ranks"] == {1: 6, 2: 5, 3: 4, 4: 3, 5: 2, 6: 1}
    assert sc.day_recs_nar_live(c, "2026-11-10", {"202644111001"}, tmp_path) == []  # 正式な取り込みがあるレースは読まない
    inp = sc.result_inputs(_db(), "nar", "202644111001", sc.live_memo(c, "2026-11-10", tmp_path))
    assert inp[0] == {4: "6,5-4,3,2,1"} and inp[1][0] == (1, 1, None, 1, 1, 3.0)  # 正式な結果が無いので控えから


def test_attach_sets_arrows_and_lean():
    c = _db()
    _add(c, "202605040101", "2026-11-08", [(f"h{i}", i, 9 - i, 3.0, f"{i}-{i}") for i in range(1, 9)])  # 後ろから来た馬が上位
    D = "2026-11-14"
    _add(c, "202605050101", D, _race_rows(True))
    rows = [{"rid": "202605050102", "date": D}, {"rid": "202605050103", "date": "2026-10-01"}]

    def get(row):
        return {"date": row["date"], "track": "05", "surface": "ダート", "R": int(row["rid"][10:12]),
                "horses": [(i, f"h{i}") for i in range(1, 9)]}
    sc.attach(rows, c, "jra", D, get, cfg={"regions": {"jra": {k: v for k, v in REG.items() if k != "region"}}})
    assert rows[0]["up_arrows"][8] == "3" and rows[0]["up_arrows"][1] == "0"  # 8 番は 4角 8 番手 → 1着
    assert rows[0]["lean"]["n"] == 1
    assert rows[0]["lean_day"][("05", "ダート")]["n"] == 1
    assert rows[1]["up_arrows"] is None and rows[1]["lean"] is None and rows[1]["lean_day"] is None  # 7 日より前は計算しない


def test_diagram_arrows_and_header():
    nums = [1, 2, 3, 4]
    plain = site_shape.bias_diagram(nums, {}, {1: 1, 2: 2, 3: 3, 4: 4}, 4, [], None, False)
    assert plain == site_shape.bias_diagram(nums, {}, {1: 1, 2: 2, 3: 3, 4: 4}, 4, [], None, False, arrows={1: "0", 2: "none"})
    assert "›" not in plain
    out = site_shape.bias_diagram(nums, {}, {1: 1, 2: 2, 3: 3, 4: 4}, 4, [], None, False, arrows={3: "3", 4: "1"}, header="<div>H</div>")
    assert out.count(">›››<") == 1 and out.count(">›<") == 1
    assert out.index("<div>H</div>") < out.index("<svg")


def test_banner_and_line():
    e = lambda s: s  # noqa: E731
    b = sc.banner_html({"b": 0.12, "n": 5, "side": "差し寄り", "level": "強め"}, "nar", True, e)
    assert "今日のここまで" in b and "差し寄り・強め" in b and "5 レースから" in b and "bb back strong" in b and "後のレース" in b
    assert "後のレース" not in sc.banner_html({"b": 0.12, "n": 5, "side": "差し寄り", "level": "強め"}, "jra", True, e)
    assert "はっきりしない" in sc.banner_html({"b": 0.0, "n": 2, "side": None, "level": "はっきりしない"}, "jra", False, e)
    assert sc.banner_html(None, "jra", True, e) == ""
    line = sc.arrows_line({4: "2", 6: "3", 1: "1", 2: "0", 3: "none"}, {}, lambda n, f: f"[{n}]")
    assert line.index("[6]") < line.index("[4]") < line.index("[1]") and "[2]" not in line
    assert sc.arrows_line({2: "0"}, {}, lambda n, f: f"[{n}]") == ""


def test_day_summary_and_longshots():
    """場・芝ダごとに、その日の全部のレースで前残り・差しを出し、有利だった側から来た人気薄を拾う。"""
    def rec(rid, back_wins):
        # 9 頭。位置(3角)= 馬番。単勝は馬番が大きいほど高い(9 番 = 9 番人気)
        runners = [(f"h{n}", n, (10 - n if back_wins else n), 2.0 + n) for n in range(1, 10)]
        return {"race_id": rid, "track": "05", "surface": "ダート", "distance": 1400, "R": int(rid[10:12]),
                "runners": runners, "ranks": {n: n for n in range(1, 10)}}
    recs = sc.add_r([rec("202605050101", True), rec("202605050102", True)], REG)
    summ = sc.day_summary(recs, REG)
    ln = summ[("05", "ダート")]
    assert ln["n"] == 2 and ln["side"] == "差し寄り"
    assert ln["longshots"] == [(1, 7, 7, 3), (1, 8, 8, 2), (1, 9, 9, 1), (2, 7, 7, 3), (2, 8, 8, 2), (2, 9, 9, 1)]  # 後ろ 1/3 の 7〜9 番
    html = sc.day_lines_html(summ, "05", "jra", lambda s: s)
    assert "いつもより" in html and "差し寄り・" in html and "2 レースから" in html
    assert "人気薄で後ろから来た馬 6 頭(1R ⑦ 7番人気 3着、1R ⑧ 8番人気 2着、1R ⑨ 9番人気 1着 など)" in html
    assert sc.day_lines_html(summ, "08", "jra", lambda s: s) == ""  # その場の記録が無い
    assert sc.longshots(recs, "05", "ダート", None) == []  # はっきりしない日は例を出さない


def test_margin_len():
    assert [sc.margin_len(s) for s in ("ハナ", "クビ", "1/2", "1.1/4", "3", "大", "同着", None, "?")] == \
        [0.1, 0.3, 0.5, 1.25, 3.0, 12.0, 0.0, None, None]


def _shape():
    strs = {3: "1,2-3(4,5)=6", 4: "2,3-1-4,5=6"}
    # (馬番, 着順, 着差, 人気, 枠, 単勝)。3 番は 1 番人気で 4角 2 番手 → 4着
    ents = [(1, 2, "クビ", 2, 1, 3.0), (2, 1, None, 3, 2, 4.0), (3, 4, "2", 1, 3, 2.0), (4, 3, "1.1/2", 5, 4, 9.0),
            (5, 5, "1", 4, 5, 6.0), (6, 6, "大", 6, 6, 30.0)]
    return sc.result_shape(strs, ents)


def test_result_shape():
    sh = _shape()
    t = {x["num"]: x for x in sh["top"]}
    assert [x["num"] for x in sh["top"]] == [2, 1, 4]
    assert (t[2]["r3"], t[2]["l3"], t[2]["r4"], t[2]["goal_text"]) == (2, 1.5, 1, "1着")
    assert t[1]["goal_text"] == "クビ差" and abs(t[4]["goal"] - 1.8) < 1e-9 and t[4]["goal_text"] == "約2馬身差"
    assert sh["shape"] == "前と後ろが混ざった" and sh["fallen"] == [(3, 1, 4)]
    assert sc.result_shape({3: "1,2"}, []) is None  # 4角の表が無い


def test_result_html():
    html = sc.result_html(_shape(), lambda n, f: f"[{n}]", lambda s: s)
    assert "実際の位置(4角の図と 3着内の動き)" in html and "aria-label='4角の位置'" in html
    assert html.count(">1着</text>") == 1 and html.count(">3着</text>") == 1 and "polyline" not in html  # 線でつながない(案 2)
    assert "<b>1着</b>[2]<span class='note'>3番人気</span>" in html and "3角 2番手 1.5馬身 → 4角 先頭 → 1着" in html
    assert "3角 4番手 5.5馬身 → 4角 4番手 8.5馬身 → 約2馬身差" in html
    assert "このレースの形</b>: 前と後ろが混ざった" in html and "③ 1番人気 → 4着" in html
    assert sc.result_html(None, None, None) == ""


def test_corner4_badges_do_not_overlap():
    """3着内の 2 頭が札の幅(約 50)より近ければ上下にずらす(11/10 ユーザー「1着の四角が被ってる」)。"""
    import re
    sh = {"L": {4: {1: 0.0, 2: 1.0, 3: 6.0, 4: 2.0}}, "frames": {},
          "top": [{"num": 1, "fin": 1, "frame": 1}, {"num": 2, "fin": 2, "frame": 2}, {"num": 3, "fin": 3, "frame": 3}]}
    svg = sc.corner4_svg(sh)  # 1 と 2 は 1 馬身差(縮尺 8 馬身で約 28)
    cy = {int(m.group(2)): float(m.group(1)) for m in re.finditer(r"r='9' fill='[^']+' stroke='#ffffff80'/><text x='[\d.]+' y='([\d.]+)'[^>]*>(\d+)<", svg)}
    assert cy[1] != cy[2]  # 近い 2 頭は上下にずれる
    assert cy[3] == 52 + 3.6  # 離れた 3 番は真ん中のまま


def test_attach_marks_live_result_without_corner_table(tmp_path, monkeypatch):
    """地方の当日の結果ページに表がまだ無いレースは「まだ載っていない」の印(11/10 金沢 1R は何も出ていなかった)。"""
    import zlib
    c = _db()
    c.execute("CREATE TABLE nar_live_results (race_id TEXT PRIMARY KEY, date TEXT, fetched_at TEXT, status TEXT, sha256 TEXT, html_zlib BLOB)")
    c.execute("INSERT INTO nar_live_results VALUES (?,?,?,?,?,?)", ("202646111001", "2026-11-10", "t", "confirmed", "s1", zlib.compress(b"x")))
    monkeypatch.setattr(sc, "_parse_live", lambda html, rid: {
        "v": sc.MEMO_V, "track": "46", "surface": "ダート", "distance": 1400, "conditions": "C1", "race_name": "", "direction": "右",
        "ents": [[f"h{i}", i, i, 2.0 + i, None if i == 1 else "1", i, 1] for i in range(1, 7)], "strs": {}})
    rows = [{"rid": "202646111001"}]
    sc.attach(rows, c, "nar", "2026-11-10", lambda r: {"date": "2026-11-10", "track": "46", "surface": "ダート", "R": 1,
                                                        "horses": [], "race_id": r["rid"]}, memo_dir=tmp_path)
    assert rows[0]["result_shape"] == {"missing": "live"}


def test_result_missing_corner_table_note():
    html = sc.result_html({"missing": "live"}, None, lambda s: s)
    assert "まだ載っていない" in html and "翌日" in html
    assert "翌日" not in sc.result_html({"missing": "table"}, None, lambda s: s)


def test_result_inputs_from_db_and_page():
    c = _db()
    _add(c, "202605050111", "2026-11-08", [("a", 1, 1, 2.0, "1-1"), ("b", 2, 2, 3.0, "2-2")])
    html = "<table class=\"Corner_Num\"><tr><th>4コーナー</th><td>1,2</td></tr></table>"
    c.execute("INSERT INTO page_cache VALUES (?, ?)", ("https://race.netkeiba.com/race/result.html?race_id=202605050111", html))
    strs, ents, rk = sc.result_inputs(c, "jra", "202605050111")
    assert strs == {4: "1,2"} and [e[:2] for e in ents] == [(1, 1), (2, 2)] and rk == {3: {1: 1, 2: 2}, 4: {1: 1, 2: 2}}
    assert sc.result_inputs(c, "jra", "202605050199") is None  # 結果なし


def test_result_without_corner_table_uses_db_ranks():
    """結果ページにコーナー通過順位の表が無いレース(中央で時々ある)は、DB の通過順で順位だけ。図は描かない。"""
    ents = [(1, 2, "クビ", 2, 1, 3.0), (2, 1, None, 3, 2, 4.0), (3, 4, "2", 1, 3, 2.0), (4, 3, "1.1/2", 5, 4, 9.0)]
    rk = {3: {1: 3, 2: 1, 3: 2, 4: 4}, 4: {1: 2, 2: 1, 3: 3, 4: 4}}
    sh = sc.result_shape({}, ents, rk)
    assert [(t["num"], t["r4"], t["l4"]) for t in sh["top"]] == [(2, 1, None), (1, 2, None), (4, 4, None)]
    html = sc.result_html(sh, lambda n, f: f"[{n}]", lambda s: s)
    assert "<svg" not in html and "表が取れていない" in html and "3角 3番手 → 4角 2番手 → クビ差" in html
    assert sc.result_shape({}, ents, {}) is None


def test_config_cuts_close_to_phase254():
    cfg = sc.load_config()
    assert abs(cfg["regions"]["jra"]["cut_strong"] - 0.0897) < 0.01 and abs(cfg["regions"]["nar"]["cut_strong"] - 0.1150) < 0.01
    assert json.loads(next(iter(cfg["regions"]["jra"]["base"])))[1] in ("芝", "ダート")
