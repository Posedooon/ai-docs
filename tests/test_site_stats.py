"""UI 仕様 v1 5.4 の印の買い目と回収率・的中率(scripts/site_stats.py、reports/phase62 2章)のテスト。値はテスト専用の合成値。"""

import sqlite3
import sys
from pathlib import Path

import pytest

from keiba_ai import storage
from keiba_ai.tracking import record_prediction

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import site_stats as ss  # noqa: E402


def _probs(vals):
    """vals: 3着内率の並び(h1, h2, ...)。"""
    return {f"h{i}": {"name": f"馬h{i}", "win": 0.1, "top2": 0.2, "top3": v} for i, v in enumerate(vals, start=1)}


P8 = _probs([0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2])  # 印: ◎h1 ○h2 ▲h3 △h4 ☆h5


def _num(k):
    return {"num": int(k[1:]), "scratched": False}


@pytest.mark.parametrize("bt,region,points", [("単勝", "jra", 2), ("複勝", "jra", 1), ("馬連", "jra", 7), ("馬連", "nar", 3),
                                              ("3連複", "jra", 6), ("3連単", "jra", 12)])
def test_points_and_stake(bt, region, points):
    status, bets = ss.make_bets(P8, bt, region)
    assert status == ss.OK and len(bets) == points and len(set(bets)) == points
    assert ss.evaluate(P8, bt, _num, True, False, {(bt, "x"): 0}, region)["stake"] == points * 100


def test_bet_composition():
    def s(bt, region="jra"):
        return {tuple(int(h[1:]) for h in b) for b in ss.make_bets(P8, bt, region)[1]}
    assert s("単勝") == {(1,), (2,)} and s("複勝") == {(1,)}
    assert {frozenset(b) for b in s("馬連")} == {frozenset(x) for x in ((1, 2), (1, 3), (1, 4), (1, 5), (2, 3), (2, 4), (2, 5))}
    assert s("馬連", "nar") == {(1, 2), (1, 3), (1, 4)}
    assert {frozenset(b) for b in s("3連複")} == {frozenset((1,) + c) for c in ((2, 3), (2, 4), (2, 5), (3, 4), (3, 5), (4, 5))}
    tan3 = s("3連単")
    assert len(tan3) == 12 and {frozenset(b) for b in tan3} == {frozenset((1, 2, 3)), frozenset((1, 2, 4))}


def test_ties_follow_shown_marks_and_short_fields():
    import build_site as bs
    tie_23 = _probs([0.7, 0.9, 0.7, 0.6, 0.5, 0.4])  # h1 と h3 が同じ値(○ と ▲ の境目)
    assert ss.ranked(tie_23) == [k for k, _ in bs.ordered_probs(tie_23)]  # 印の並びと同じ
    status, bets = ss.make_bets(tie_23, "単勝")
    assert status == ss.OK and bets == [("h2",), ("h1",)]  # 同じ値は元の並び(h1 が ○)
    tie_56 = _probs([0.9, 0.8, 0.7, 0.6, 0.5, 0.5])  # ☆ と 6位が同じ値
    assert ss.make_bets(tie_56, "馬連")[0] == ss.OK and all("h6" not in b for b in ss.make_bets(tie_56, "馬連")[1])
    assert "同順位" not in ss.EXCLUDED
    assert ss.make_bets(_probs([0.9, 0.8, 0.7, 0.6]), "馬連")[0] == "組めない"  # 4頭では ☆ がいない
    assert ss.make_bets(_probs([0.9, 0.8, 0.7, 0.6]), "馬連", "nar")[0] == ss.OK
    assert ss.make_bets(_probs([0.9, 0.8, 0.7, None]), "単勝")[0] == "指数を確認できない"  # 値の無い馬は後ろに回さない


def test_status_order_and_payouts():
    pays = {("単勝", "1"): 300, ("単勝", "2"): 500}  # 同着で2頭に払戻
    hit = ss.evaluate(P8, "単勝", _num, True, False, pays)
    assert hit["status"] == ss.OK and hit["payout"] == 800 and hit["hit"] and hit["stake"] == 200
    assert ss.evaluate(P8, "単勝", _num, False, True, pays)["status"] == "結果待ち"
    assert ss.evaluate(P8, "単勝", _num, False, False, pays)["status"] == "結果未取得"
    assert ss.evaluate(P8, "複勝", _num, True, False, pays)["status"] == "払戻の行なし"  # 複勝の行が無い → 不的中にしない
    missing = ss.evaluate(P8, "単勝", lambda k: None if k == "h2" else _num(k), True, False, pays)
    assert missing["status"] == "照合できない" and missing["payout"] == 0
    scr = {"num": 1, "scratched": True}
    assert ss.evaluate(P8, "単勝", lambda k: scr if k == "h1" else _num(k), True, False, pays)["status"] == "◎取消"
    assert ss.evaluate(P8, "単勝", lambda k: {"num": 2, "scratched": True} if k == "h2" else _num(k), True, False, pays)["status"] == "返還"
    miss = ss.evaluate(P8, "3連単", _num, True, False, {("3連単", "2-1-3"): 9000, ("3連単", "5-1-2"): 1})
    assert miss["payout"] == 9000 and miss["hit"]  # 着順どおりの組で照合する(☆ の 5-1-2 は買っていない)


def _rec(types):
    full = {bt: {"status": ss.OK, "points": 0, "stake": 0, "payout": 0, "hit": False} for bt in ss.TYPES}
    for bt, (status, stake, payout) in types.items():
        full[bt] = {"status": status, "points": stake // 100, "stake": stake, "payout": payout, "hit": payout > 0}
    return {"types": full}


def test_aggregate_sums_not_averages_hand_computed():
    a = _rec({"単勝": (ss.OK, 200, 450), "複勝": (ss.OK, 100, 0), "馬連": (ss.OK, 700, 0)})
    b = _rec({"単勝": (ss.OK, 200, 0), "複勝": (ss.OK, 100, 150), "馬連": (ss.OK, 700, 1520)})
    c = _rec({"単勝": (ss.OK, 200, 0), "複勝": (ss.OK, 100, 0), "馬連": ("組めない", 0, 0)})
    d = _rec({"単勝": ("返還", 0, 0), "複勝": ("結果未取得", 0, 0), "馬連": ("結果未取得", 0, 0)})
    agg = ss.aggregate([a, b, c, d])
    tot = agg[ss.TOTAL]
    # 総合 = 3券種とも対象の a・b だけ: 払戻 (450+0+0)+(0+150+1520) = 2120、購入 2000 → 106.0%(平均ではない)
    assert (tot["races"], tot["stake"], tot["payout"], tot["hits"]) == (2, 2000, 2120, 2)
    assert tot["roi"] == pytest.approx(1.06) and tot["hit_rate"] == 1.0
    assert tot["excluded"] == {"組めない": 1, "結果未取得": 1}  # d は判定の順で最初の理由(結果未取得 < 返還)
    tan = agg["単勝"]
    assert (tan["races"], tan["stake"], tan["payout"], tan["hits"]) == (3, 600, 450, 1) and tan["excluded"] == {"返還": 1}
    assert tan["roi"] == pytest.approx(0.75) and tan["hit_rate"] == pytest.approx(1 / 3)
    avg = (agg["単勝"]["roi"] + agg["複勝"]["roi"] + 1520 / 1400) / 3
    assert tot["roi"] != pytest.approx(avg)


def test_empty_aggregate_has_no_rates():
    agg = ss.aggregate([])
    assert agg[ss.TOTAL]["roi"] is None and agg[ss.TOTAL]["hit_rate"] is None


# ---- サイトと CLI ----------------------------------------------------------------------------------


@pytest.fixture()
def site_db(tmp_path, monkeypatch):
    import build_site
    from test_site_ui_spec_v1 import _entries, _pred

    monkeypatch.setattr(build_site, "JRA_LIVE_DIR", tmp_path / "jra_live")
    monkeypatch.setattr(build_site, "LAUNCHER_DIR", tmp_path / "launcher")
    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    rid = "202605040101"
    storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "S", "surface": "芝", "head_count": 6})
    record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, _pred(rid, "h1"), "a1:general", True, flag="batch")
    _entries(conn, rid, [(f"h{i}", i, 2.0 + i) for i in range(1, 7)])
    # 印: ◎h1(1番)、○h6、▲h5、△h4、☆h3(_pred は h1 以外を番号の大きい順に高くする)
    for bt, comb, yen in (("単勝", "1", 300), ("複勝", "1", 120), ("複勝", "2", 200), ("複勝", "3", 250), ("馬連", "1-2", 900)):
        storage.insert_payout(conn, {"race_id": rid, "bet_type": bt, "combination": comb, "payout_yen": yen, "popularity_rank": 1})
    conn.commit()
    conn.close()
    return path, rid


def test_results_page_and_race_page(site_db, tmp_path):
    import build_site
    from test_site_ui_spec_v1 import NOW

    path, rid = site_db
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path, now=NOW)
    res = (out / "results.html").read_text(encoding="utf-8")
    # 回収率の既定は表示した予想(発走前)。一括の予想の欄も選べるように残る(2026-11-04)
    assert "<div data-view='shown|rec|all'><div" in res and "data-view='batch|rec|all' hidden" in res
    assert res.index("<option value='shown'>") < res.index("<option value='batch'>")
    view = res.split("data-view='batch|rec|all'")[1].split("data-view=")[0]
    # 単勝 ◎h1(1着 300円)+○h6 = 200円で 300円。複勝 ◎ = 100円で 120円。馬連 ◎○→☆ の 7点に 1-2 は無い(2番 h2 は印なし)= 0円
    assert "<td>単勝</td><td class='num'><b>1</b></td><td class='num'>2</td><td class='num'>200円</td><td class='num'>300円</td>" in view
    assert "<td class='num'>1,000円</td><td class='num'>420円</td><td class='num'><b>42.0%</b>" in view  # 総合 = 420 / 1000
    assert "地方の回収率・的中率(参考)" in res and "確認期間の途中経過" in res  # 地方は別の欄で参考(phase74 で phase51 12章 中2 を変更)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "印の買い目の答え合わせ" in race and "一括の予想(レース後に作成" in race
    # 2026-10-18: 表をやめて券種ごとのカード。組は 1 点ずつ枠(.bk)で、的中の組は .bk.hit
    assert "<div class='bc-h'><b>3連複</b><span class='note'>集計から外す(払戻の行なし)</span></div>" in race
    assert "<span class='bk hit' title='的中 300円'>1 ✓</span>" in race                   # 単勝 ◎h1(1着 300円)


def test_cli_prints_bets(site_db, capsys):
    path, rid = site_db
    assert ss.main([rid, "--db", str(path)]) == 0
    out = capsys.readouterr().out
    assert "単勝: 対象 2点 購入想定額 200円 払戻 300円" in out and "馬連: 対象 7点 購入想定額 700円 払戻 0円" in out
    assert "◎ 1番 馬h1" in out


def test_top_summary_roi_switch(site_db, tmp_path):
    """トップの要約は既定で回収率・的中率を出す(phase74 9.1 Q2。phase62 3章では出さなかった)。出さない設定なら件数だけ。"""
    import build_site
    from test_site_ui_spec_v1 import NOW

    path, _ = site_db
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path, now=NOW)
    idx = (out / "archive.html").read_text(encoding="utf-8")  # 過去成績のタイルはホームから過去予想のページへ(Issue #17)
    assert "回収率(中央・参考)" in idx and "的中率" in idx and "対象 1レース" in idx  # 見出しを回収率に(2026-10-26)
    assert "回収率(中央・参考)" not in (out / "index.html").read_text(encoding="utf-8")
    hidden = build_site.top_summary([], show_roi=False)
    assert "<span style='font-size:14px'> レース</span>" in hidden and "確認期間の途中のため" in hidden
    pays = {("単勝", "1"): 300, ("複勝", "1"): 120, ("馬連", "1-2"): 900}
    rows = [{"stats": {"batch": {"verdict": "買い", "types": ss.race_record(P8, _num, True, False, pays)}}},
            {"stats": {"batch": {"verdict": "見送り", "types": ss.race_record(P8, _num, True, False, pays)}}}]
    shown = build_site.top_summary(rows, show_roi=True)
    # 買い・少額の1レースだけ: (300 + 120 + 900) ÷ (200 + 100 + 700) = 132.0%
    assert "<strong>132.0%</strong>" in shown and "的中率 100.0%" in shown and "対象 1レース" in shown
