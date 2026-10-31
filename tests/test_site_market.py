"""phase145 「土台」と物差し(site_market・market_band_roi)のテスト。合成のデータだけ(表のファイルは読まない物を主に)。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import market_band_roi as mb  # noqa: E402
import phase145_diag  # noqa: E402
import site_market  # noqa: E402
import site_stats  # noqa: E402
import site_weekly  # noqa: E402

TABLE = {"regions": {"jra": {"win": {"1": {"roi": 0.798}, "10+": {"roi": 0.639}}, "place": {"1": {"roi": 0.842}, "10+": {"roi": 0.645}}}}}


def test_band_and_base_text():
    assert [site_market.band(p) for p in (1, 2, 3, 4, 5, 6, 9, 10, 18)] == ["1", "2", "3", "4-5", "4-5", "6-9", "6-9", "10+", "10+"]
    assert site_market.band(None) is None and site_market.band(0) is None
    assert site_market.base_text(1, "jra", TABLE) == "◎1番人気の回収率 単80%・複84%"
    assert site_market.base_text(12, "jra", TABLE) == "◎12番人気の回収率 単64%・複64%"
    assert site_market.base_text(4, "jra", TABLE) == "◎4番人気の回収率 単—・複—"  # 帯が表に無い
    assert site_market.base_text(None, "jra", TABLE) == site_market.NO_POP
    assert site_market.base_text(None, "nar", TABLE) == site_market.NO_POP + "(直前の出馬表なし)"
    assert site_market.base_text(2, "nar", TABLE) == "◎2番人気(表なし)"


def test_s1_text_and_standout():
    t = {"regions": {"nar": {"s1": {"exacta_234": {"roi": 0.773}, "place": {"roi": 0.953}}}}}
    assert site_market.s1_text("nar", t) == "土台 馬単 抜けた馬→2〜4番人気 77%・抜けた馬の複勝 95%"
    assert site_market.s1_text("jra", t) == "土台 表なし"
    # phase171: 中央だけ T−10 の馬連 3 点を足す。表が無い・値が無いときは今のまま
    tj = {"regions": {"jra": {"s1": {"exacta_234": {"roi": 0.886}, "place": {"roi": 0.961}}}}}
    u = {"s1": {"umaren_3": {"roi": 0.802}}}
    assert site_market.s1_text("jra", tj, u) == "土台 馬単 抜けた馬→2〜4番人気 89%・抜けた馬の複勝 96%・馬連 抜けた馬−2〜4番人気(T−10)80%"
    assert site_market.s1_text("jra", tj, {}) == "土台 馬単 抜けた馬→2〜4番人気 89%・抜けた馬の複勝 96%"
    assert site_market.s1_text("nar", t, u) == "土台 馬単 抜けた馬→2〜4番人気 77%・抜けた馬の複勝 95%"
    # 地方(馬番がキー): 同じオッズは馬番の小さい順、相手は次の 3 頭、オッズの無い馬は数えない
    assert site_market.standout({7: 1.4, 3: 1.4, 1: 5.0, 2: 3.0, 9: 20.0, 4: None}) == (3, [7, 2, 1])
    assert site_market.standout({7: 1.5, 3: 2.0}) is None and site_market.standout({}) is None
    assert site_market.standout({7: 1.2, 3: 2.0}) == (7, [3])  # 相手が 3 頭に満たなくても出す
    # 中央(名前がキー): num_of で馬番を渡す
    nums = {"アア": 5, "イイ": 2, "ウウ": 8}
    assert site_market.standout({"アア": 1.3, "イイ": 1.3, "ウウ": 4.0}, num_of=lambda k: nums[k]) == ("イイ", ["アア", "ウウ"])


def test_table_file_matches_roi_issues():
    """作った表の中央の値が roi_issues_2026-10-28 の計算(roi_out.txt)と一致する。"""
    t = site_market.load()
    assert t is not None and t["regions"]["jra"]["period"]["to"] == "2023-09-30" and t["regions"]["nar"]["period"]["to"] == "2026-06-30"
    j = t["regions"]["jra"]
    assert round(j["place"]["1"]["roi"] * 100, 1) == 84.2 and round(j["win"]["1"]["roi"] * 100, 1) == 79.8
    assert round(j["place"]["10+"]["roi"] * 100, 1) == 64.5 and round(j["wide12"]["roi"] * 100, 1) == 80.2
    assert j["races_used"] == 12866
    # phase157: S1 の行。地方は phase156 の F3 77.3%・F4 95.3%(ダートだけ)と同じ値
    n = t["regions"]["nar"]["s1"]
    assert n["odds_lt"] == 1.5 and round(n["exacta_234"]["roi"] * 100, 1) == 77.3 and round(n["place"]["roi"] * 100, 1) == 95.3
    assert round(j["s1"]["place"]["roi"] * 100, 1) == 96.1 and j["s1"]["races"] == 514


def test_favorite_and_fav_place():
    assert site_market.favorite({"3": 2, "7": 1, "5": 1}) == "5"  # 同じ人気は馬番の小さい順
    assert site_market.favorite({"3": 2}) is None
    look = lambda k: {"num": int(k), "scratched": k == "9"}  # noqa: E731
    pays = {("複勝", "5"): 130, ("複勝", "2"): 300, ("単勝", "5"): 210}
    x = site_market.fav_place({"5": 1, "2": 2}, look, True, False, pays)
    assert x["status"] == site_stats.OK and x["stake"] == 100 and x["payout"] == 130 and x["hit"]
    assert site_market.fav_place({"2": 2}, look, True, False, pays)["status"] == site_market.NO_POP
    assert site_market.fav_place({"9": 1}, look, True, False, pays)["status"] == "◎取消"  # 1 番人気の取消は外す
    assert site_market.fav_place({"5": 1}, look, False, True, pays)["status"] == "結果待ち"


def test_race_contrib_and_months():
    rows = [(1, 1, 2.0, 1), (2, 2, 4.0, 2), (3, 3, 6.0, 3), (4, 4, 10.0, 4), (5, 5, 20.0, 5), (6, 0, 50.0, 6)]  # 6 番は着順 0(外す)
    pay = {"単勝": {"1": 200}, "複勝": {"1": 110, "2": 150, "3": 220}, "ワイド": {"1-2": 250}}
    c = mb.race_contrib(rows, pay)
    assert c["bands"]["1"] == [1, 200, 1, 110, 1] and c["bands"]["4-5"] == [2, 0, 0, 0, 0] and "6-9" not in c["bands"]
    assert c["fav_place"] == 110 and c["wide12"] == 250
    assert c["s1_place"] is None and c["s1_exacta_234"] is None  # 1 番人気 2.0 倍は抜けた馬でない
    s1 = [(1, 1, 1.4, 1), *rows[1:]]
    ex = {"1-2": 300, "1-5": 900}
    c1 = mb.race_contrib(s1, {**pay, "馬単": ex})
    assert c1["s1_place"] == 110 and c1["s1_exacta_234"] == 300  # 1→2 だけ的中(1→5 は 4 番人気でない)
    assert mb.race_contrib(s1, pay)["s1_exacta_234"] is None and mb.race_contrib(s1, pay)["s1_place"] == 110  # 馬単の行なし
    assert mb.race_contrib(rows[:4], pay) is None  # 5 頭未満
    assert mb.race_contrib(rows, {"単勝": {}}) is None  # 複勝の払戻なし
    assert mb.race_contrib(rows, {"単勝": {}, "複勝": {}})["wide12"] is None  # ワイドの行なし
    assert list(mb.months("2024-01-15", "2024-03-10")) == [("2024-01-15", "2024-01-31"), ("2024-02-01", "2024-02-29"), ("2024-03-01", "2024-03-10")]


def test_check_window_stops_outside_dev_period():
    mb.check_window("jra", mb.REGIONS["jra"])
    mb.check_window("nar", mb.REGIONS["nar"])
    for region, to in (("jra", "2024-01-31"), ("nar", "2026-07-01")):
        try:
            mb.check_window(region, {**mb.REGIONS[region], "to": to})
        except SystemExit:
            continue
        raise AssertionError(f"{region} {to} で止まらない")


def test_diag_rows_counts_without_results():
    probs = {f"h{i}": {"name": f"n{i}", "top3": 0.9 - 0.1 * i} for i in range(6)}  # 印 = h0 ◎・h1 ○・h2〜h4
    odds = {"n0": 25.0, "n1": 3.0, "n2": 4.0, "n3": 5.0, "n4": 30.0, "n5": 2.0}  # ◎ は 5 番人気
    d = phase145_diag.diag_rows([{"probs": probs, "odds": odds, "verdict": "買い", "grade": "A"},
                                 {"probs": probs, "odds": {**odds, "n0": 1.5}, "verdict": "見送り", "grade": "C"}])
    assert d["races"] == 2 and d["top_popularity_band"]["4-5"]["n"] == 1 and d["top_popularity_band"]["1"]["n"] == 1
    assert d["verdict"] == {"買い": 1, "見送り": 1} and d["grade_of_buy"] == {"A": 1}
    w, q = d["bets_with_20x_or_more"]["単勝"], d["bets_with_20x_or_more"]["馬連"]
    assert w["points"] == 4 and w["long"] == 1  # 1 レース目の ◎(25 倍)だけ
    # 馬連 7 点 × 2。1 レース目は ◎ を含む 4 点 + ○-☆(☆ 30 倍)、2 レース目は ◎-☆・○-☆
    assert q["points"] == 14 and q["long"] == 5 + 2 and q["share_long"] == 0.5


def _rec(d, mkt_pay=None, mkt_status=site_stats.OK, quin=site_stats.OK):
    t = {"status": site_stats.OK, "points": 1, "stake": 100, "payout": 0, "hit": False}
    rec = {"date": d, "types": {bt: dict(t) for bt in site_stats.TYPES}}
    rec["types"]["馬連"]["status"] = quin
    if mkt_pay is not None:
        rec["market"] = {"status": mkt_status, "stake": 100, "payout": mkt_pay, "hit": mkt_pay > 0}
    return rec


def test_weekly_market_column():
    recs = [_rec("2026-10-20", 150), _rec("2026-10-21", 0), _rec("2026-10-22", 900, "返還"), _rec("2026-10-27", 120), _rec("2026-10-28"),
            _rec("2026-10-23", 500, quin="返還")]  # 馬連が返還で総合から外れたレースは物差しにも入れない
    rows = site_weekly.weekly_rows(recs)
    assert rows[1]["mkt"] == {"races": 2, "stake": 200, "payout": 150, "roi": 0.75}  # 物差しの返還も外す
    assert rows[0]["mkt"]["races"] == 1 and rows[0]["mkt_cum_roi"] == (150 + 120) / 300
    html = site_weekly.weekly_table(recs, market=True)
    assert "物差し 1番人気の複勝" in html and "75.0%" in html and "(2R)" in html and "物差しの累積" in html
    assert "物差し" not in site_weekly.weekly_table(recs)  # 中央(既定)は出さない
