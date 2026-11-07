"""phase234 的中率・期待値ページ(表示だけ)。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402
import site_ev as ev  # noqa: E402

CFG = {"bands": [(0.0, 0.05), (0.05, 0.10), (0.10, 0.20), (0.20, 0.35), (0.35, 1.01)], "min_n": 3, "unit_yen": 100}
BAD_WORDS = ("校正", "EV", "A1", "土台", "nar_v", "calib")


def test_band_of_and_labels():
    assert ev.band_of(0.0, CFG["bands"]) == "〜5%"
    assert ev.band_of(0.05, CFG["bands"]) == "5〜10%"
    assert ev.band_of(0.199, CFG["bands"]) == "10〜20%"
    assert ev.band_of(0.5, CFG["bands"]) == "35%〜"
    assert ev.band_of(None, CFG["bands"]) is None
    assert ev.load_config()["min_n"] == 30  # 本物の設定


def _race(region, n=5, fin=None, pays=None):
    wins = {1: 0.30, 2: 0.25, 3: 0.12, 4: 0.08, 5: 0.03}
    horses = [{"key": f"h{i}", "num": i, "win": wins[i], "top3": 0.60 - 0.1 * i} for i in range(1, n + 1)]
    return ev.records_from_race(region, horses, fin or {1: 1, 2: 2, 3: 3, 4: 4, 5: None}, pays or {("単勝", "1"): 250, ("複勝", "1"): 120, ("複勝", "2"): 300, ("複勝", "3"): 180})


def test_records_marks_hits_and_pays():
    recs = _race("jra")
    assert [r["mark"] for r in recs] == ["◎", "○", "▲", "△", "☆"]
    assert [r["win_hit"] for r in recs] == [True, False, False, False, False]
    assert [r["top3_hit"] for r in recs] == [True, True, True, False, False]
    assert [r["win_pay"] for r in recs] == [250, 0, 0, 0, 0] and [r["top3_pay"] for r in recs] == [120, 300, 180, 0, 0]
    # 組番の先頭の 0 は無視
    assert ev.pay_of({("単勝", "7"): 500}, "単勝", "07") == 500


def test_hit_tables_and_factors():
    recs = _race("jra") * 3 + _race("nar")
    t = ev.hit_tables(recs, CFG)
    b = t[("jra", "win")]["bands"]
    assert b["20〜35%"]["n"] == 6 and b["20〜35%"]["hits"] == 3  # 0.30・0.25 の馬 × 3 レース、勝ったのは 0.30 の馬
    f = ev.calib_factors(t, CFG)
    assert abs(f[("jra", "win")]["20〜35%"] - 3 / (0.30 * 3 + 0.25 * 3)) < 1e-9
    assert f[("nar", "win")]["20〜35%"] is None  # 2 頭 < min_n → 直さない
    assert t[("jra", "top3")]["marks"]["◎"]["hits"] == 3


def test_ev_rows_market_and_adjust():
    horses = [{"key": "a", "num": 1, "name": "A", "win": 0.25, "top3": 0.5, "win_odds": 4.0, "place_low": 1.5},
              {"key": "b", "num": 2, "name": "B", "win": 0.10, "top3": 0.3, "win_odds": None, "place_low": None}]
    factors = {("jra", "win"): {"20〜35%": 0.8}, ("jra", "top3"): {}}
    rows = ev.ev_rows("jra", horses, factors, CFG)
    a = next(r for r in rows if r["num"] == 1)
    assert a["win_adj"] and abs(a["win_p"] - 0.20) < 1e-9 and abs(a["win_ev"] - 80.0) < 1e-9
    assert not a["top3_adj"] and abs(a["place_ev"] - 75.0) < 1e-9
    assert abs(a["mkt_p"] - 1.0) < 1e-9  # オッズのある馬が 1 頭なら市場は 100%
    b = next(r for r in rows if r["num"] == 2)
    assert b["win_ev"] is None and b["mkt_p"] is None and b["diff"] is None
    assert rows[0]["num"] == 1  # 戻りの高い順


def test_pages_words_and_switch():
    t = ev.hit_tables(_race("jra") * 2, CFG)  # 1 頭ずつの帯は 2 < min_n → まだ少ない
    h = ev.hit_page(build_site.page, t, CFG, {"jra": 2, "nar": 0})
    assert "的中率" in h and "まだ少ない" in h and "まだ結果の出たレースがありません" in h
    race = {"region": "jra", "rid": "202605050110", "label": "東京 10R", "href": "race_202605050110.html", "post": "14:50", "odds_at": "14:40",
            "horses": [{"key": "a", "num": 1, "name": "A", "win": 0.5, "top3": 0.8, "win_odds": 3.0, "place_low": 1.4}]}
    p = ev.ev_page(build_site.page, [race], {}, CFG)
    assert "<b>150円</b>" in p and "112円" in p and "※" in p and "複勝(下限)" in p
    nar = {**race, "region": "nar", "horses": [{**race["horses"][0], "win_odds": None, "place_low": None}]}
    p2 = ev.ev_page(build_site.page, [nar], {}, CFG)
    assert "オッズ待ち" in p2 and "複勝(下限)" not in p2
    assert "今日の発走前のレースはありません" in ev.ev_page(build_site.page, [], {}, CFG)
    for s in (h, p, p2):
        assert all(w not in s.split("<main")[1].split("</main>")[0] for w in BAD_WORDS), s
        assert s.count("mine-sw") == 1 and "hit.html" in s and "ev.html" in s and "mybets.html" in s


def test_jra_records_and_today():
    probs = {"h1": {"name": "A", "win": 0.3, "top3": 0.6}, "h2": {"name": "B", "win": 0.1, "top3": 0.3}, "h3": {"name": "C", "win": 0.05, "top3": 0.2}}
    pred = {"probs_json": json.dumps(probs), "odds_json": json.dumps({"A": 2.5, "B": 9.0}), "odds_as_of": "2026-11-08T12:00:00+09:00"}
    by_id = {"h1": {"num": 1, "finish": 1, "scratched": False}, "h2": {"num": 2, "finish": 4, "scratched": False}, "h3": {"num": 3, "finish": None, "scratched": True}}
    done = {"rid": "r1", "a1": (pred, "auto"), "post_hoc": False, "track": "東京", "r": 1, "post_time": "2026-11-08T12:10:00+09:00",
            "res": {"done": True, "by_id": by_id, "pay_keys": {("単勝", "1"): 250, ("複勝", "1"): 110}}}
    recs, n = ev.jra_records([done, {**done, "a1": (pred, "batch")}, {**done, "post_hoc": True}, {**done, "res": {"done": False, "by_id": by_id}}])
    assert n == 1 and len(recs) == 2 and recs[0]["win_pay"] == 250  # 取消は数えない、一括・発走後・結果待ちは外す
    today = ev.jra_today([{**done, "res": {"done": False, "by_id": by_id}}, done], lambda rid: {1: 1.3})
    assert len(today) == 1 and today[0]["post"] == "12:10" and today[0]["odds_at"] == "12:00"
    hs = {h["num"]: h for h in today[0]["horses"]}
    assert hs[1]["win_odds"] == 2.5 and hs[1]["place_low"] == 1.3 and hs[2]["place_low"] is None and 3 not in hs


def test_nar_material(monkeypatch):
    import site_nar
    horses = [{"horse_number": 1, "horse_name": "A", "win": 0.3, "top3": 0.6}, {"horse_number": 2, "horse_name": "B", "win": 0.1, "top3": 0.3},
              {"horse_number": 3, "horse_name": "C", "win": 0.0, "top3": 0.0, "scratched": True}]
    base = {"status": "ok", "post_hoc": False, "race_id": "n1", "race_date": "2026-11-01", "track": "大井", "race_number": 5,
            "post_time": "2026-11-01T15:00:00+09:00", "horses": horses, "signals": {"odds": {1: 2.0, 2: 8.0}, "pop_at": "2026-11-01T14:30:00+09:00"}}
    results = {"n1": {"source": "official", "cancelled": False, "full": True, "finish": {1: 2, 2: 1}, "pays": [("単勝", "02", 800, 2), ("複勝", "1", 110, 1)]},
               "n2": None}
    monkeypatch.setattr(site_nar, "race_result", lambda conn, rid, d, today=None: results.get(rid))
    rows = [base, {**base, "race_id": "n2", "race_date": "2026-11-08"}, {**base, "race_id": "n2", "post_hoc": True}]
    m = site_nar.ev_material(rows, None, "2026-11-08")
    assert m["n"] == 1 and len(m["records"]) == 2 and m["records"][1]["win_pay"] == 800 and m["records"][0]["top3_pay"] == 110
    assert len(m["today"]) == 1 and m["today"][0]["label"] == "大井 5R" and m["today"][0]["horses"][0]["win_odds"] == 2.0
    assert all(h["place_low"] is None for h in m["today"][0]["horses"])


def test_write_ev_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(build_site, "PREV", {"dir": None, "linked": 0, "written": 0})
    build_site.write_ev_pages(tmp_path, [], [], {"records": [], "n": 0, "today": []}, tmp_path / "none.db")
    assert (tmp_path / "hit.html").exists() and "期待値" in (tmp_path / "ev.html").read_text(encoding="utf-8")
    assert len(build_site.MINE_PAGES) == 4
