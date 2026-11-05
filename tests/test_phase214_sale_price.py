"""phase214 セリの価格と初出走の馬の市場(記述)の部品のテスト。"""
import sqlite3

import numpy as np

import phase214_sale_price as m

FIXED = {"lam2": 0.8383539627105687, "lam3": 0.7090808716789938,
         "calib_top3": [0.00814174454213093, 1.007419996282006], "calib_win": [0.090630241648061, 1.0468553911063134]}


def _hs_line(hid="2020100030", by="2020", end="20210827", age="1", price=6_600_000) -> bytes:
    org = "日高軽種馬農業協同組合".encode("cp932").ljust(40, b" ")
    market = "北海道サマーセール".encode("cp932").ljust(80, b" ")
    b = (b"HS1" + b"20210831" + hid.encode() + b"1120002445" + b"1220055076" + by.encode() + b"001002" + org + market
         + b"20210823" + end.encode() + age.encode() + f"{price:010d}".encode())
    assert len(b) == m.HS_LEN
    return b


def test_parse_hs_line():
    s = m.parse_hs_line(_hs_line())
    assert s == m.Sale("2020100030", 2020, "2021-08-27", 1, 6_600_000, "北海道サマーセール")


def test_parse_hs_line_bad():
    assert m.parse_hs_line(_hs_line()[:-1]) is None
    assert m.parse_hs_line(b"XX" + _hs_line()[2:]) is None


def test_quintile_boundaries():
    th = [10.0, 20.0, 30.0, 40.0]
    assert [m.quintile(p, th) for p in (5, 10, 11, 20, 40, 41)] == ["Q1", "Q1", "Q2", "Q2", "Q4", "Q5"]


def test_crop_thresholds_needs_50():
    sales = [m.Sale(f"h{i}", 2020, "2021-08-27", 1, 1000 * (i + 1), "x") for i in range(60)]
    sales += [m.Sale(f"g{i}", 2019, "2020-08-27", 1, 1000, "x") for i in range(10)]
    th = m.crop_thresholds(sales)
    assert set(th) == {2020} and th[2020] == sorted(th[2020])


def test_last_sale_before_is_strict():
    a = m.Sale("h", 2020, "2021-08-27", 1, 5_000_000, "1 歳")
    b = m.Sale("h", 2020, "2022-05-01", 2, 9_000_000, "2 歳")
    assert m.last_sale_before([a, b], "2022-05-01") == a  # 当日に終わったセリは使わない
    assert m.last_sale_before([a, b], "2022-06-01") == b
    assert m.last_sale_before([a, b], "2021-08-27") is None


def test_is_foreign_and_band_of():
    assert m.is_foreign("米") and m.is_foreign("愛")
    assert not any(m.is_foreign(o) for o in ("新ひだか町", "北海道", "青森県", "千歳市", None, ""))
    th = {2020: [10.0, 20.0, 30.0, 40.0]}
    assert m.band_of(None, th, "米") == "foreign"
    assert m.band_of(None, th, "浦河町") == "none_jp"
    assert m.band_of(m.Sale("h", 2020, "2021-08-27", 1, 35, "x"), th, "米") == "Q4"
    assert m.band_of(m.Sale("h", 2018, "2019-08-27", 1, 35, "x"), th, None) is None


def test_first_started_skips_scratch_and_after_until():
    rows = [("h1", "2020-06-01", "取消"), ("h1", "2020-06-14", None), ("h2", "2019-12-01", None), ("h3", "2025-01-05", None)]
    first = m.first_started(rows, "2024-12-31")
    assert first == {"h1": "2020-06-14", "h2": "2019-12-01"}
    assert m.is_debut("h1", "2020-06-14", first)
    assert not m.is_debut("h2", "2020-01-05", first)
    assert not m.is_debut("h3", "2025-01-05", first)


def test_market_probs_sums():
    mk = m.market_probs({1: 2.0, 2: 4.0, 3: 8.0, 4: 10.0, 5: 20.0}, FIXED)
    q = np.array([v[0] for v in mk.values()])
    ew = np.array([v[1] for v in mk.values()])
    e3 = np.array([v[2] for v in mk.values()])
    assert abs(q.sum() - 1) < 1e-9 and abs(ew.sum() - 1) < 1e-9
    assert abs(e3.sum() - 3) < 1e-6
    assert (e3 >= ew).all() and q[0] > q[-1]


def test_odds_band_and_ranks():
    assert [m.odds_band(x) for x in (1.5, 5.0, 29.9, 30.0, 250.0)] == ["<5", "5-9.9", "10-29.9", "30+", "30+"]
    assert m.ranks_of({3: 2.0, 1: 2.0, 2: 1.5}) == {2: 1, 1: 2, 3: 3}


def test_boot_ratio_constant_and_diff():
    days = ["2020-01-05", "2020-01-06", "2020-01-12"]
    b = m.Boot(days, n_boot=200)
    d = np.array([0, 1, 2, 0, 1, 2])
    mask = np.array([True] * 3 + [False] * 3)
    num, den = np.array([1.0, 1, 1, 0, 0, 0]), np.ones(6)
    r = b.ratio(d, mask, num, den, 100.0)
    assert r == {"v": 100.0, "ci95": [100.0, 100.0]}
    df = b.diff(d, mask, ~mask, num, den, 100.0)
    assert df["v"] == 100.0 and df["ci95"] == [100.0, 100.0]
    assert b.ratio(d, np.zeros(6, bool), num, den) is None


def test_race_rows_payouts_and_debut():
    runners = {1: {"hid": "a", "ab": None, "fin": 1, "odds": 2.0}, 2: {"hid": "b", "ab": None, "fin": 3, "odds": 4.0},
               3: {"hid": "c", "ab": "中止", "fin": 0, "odds": 8.0}, 4: {"hid": "d", "ab": None, "fin": 2, "odds": 10.0},
               5: {"hid": "e", "ab": None, "fin": 4, "odds": 20.0}, 6: {"hid": "f", "ab": "取消", "fin": None, "odds": None}}
    r = m.Race("202001010101", "2020-07-25", "09:55", True, runners, {1: 200}, {1: 110, 4: 160, 2: 130}, True)
    st = m.starters(r)
    assert 6 not in st
    odds = {n: x["odds"] for n, x in st.items()}
    sale = m.Sale("a", 2018, "2019-07-10", 1, 30_000_000, "x")
    rows = m.race_rows(r, odds, {1: {"band": "Q5", "sale": sale, "by": 2018}}, FIXED)
    by = {row["odds"]: row for row in rows}
    assert by[2.0]["debut"] and by[2.0]["band"] == "Q5" and by[2.0]["win"] and by[2.0]["win_ret"] == 2.0 and by[2.0]["price"] == 30_000_000
    assert by[4.0]["band"] == "experienced" and by[4.0]["top3"] and by[4.0]["place_ret"] == 1.3
    assert not by[8.0]["top3"] and by[8.0]["place_ret"] == 0  # 中止は着外
    assert by[20.0]["pop"] == 5


def test_counts_reads_no_results(tmp_path, monkeypatch):
    """counts(results=False)は着順・単勝・払戻を読まない。"""
    p = tmp_path / "hist.db"
    c = sqlite3.connect(p)
    c.executescript("""
    CREATE TABLE races (race_id TEXT, date TEXT, kind TEXT, post_time TEXT, cond_code TEXT, is_jump INTEGER, surface TEXT);
    CREATE TABLE runs (race_id TEXT, horse_id TEXT, date TEXT, horse_number INTEGER, abnormal TEXT, finish INTEGER, win_odds REAL);
    CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER);
    INSERT INTO races VALUES ('201505010101', '2015-01-04', '7', '10:00', '701', 0, '芝');
    INSERT INTO runs VALUES ('201505010101', 'h1', '2015-01-04', 1, NULL, 1, 2.5);
    INSERT INTO payouts VALUES ('201505010101', '単勝', '1', 250);
    """)
    c.commit()
    c.close()
    monkeypatch.setattr(m, "HIST_DB", p)
    races, meta = m.load_window("P", results=False)
    assert meta["races"] == 1 and races[0].newcomer
    assert races[0].runners[1] == {"hid": "h1", "ab": None, "fin": None, "odds": None}
    assert not races[0].has_pay and not races[0].win_pay
    races, _ = m.load_window("P", results=True)
    assert races[0].runners[1]["fin"] == 1 and races[0].win_pay == {1: 250}
