"""phase234 的中率・期待値ページ(表示だけ)。11/08 の決定 案 1(過去の実際・太字・朝のオッズ・発走済み)を含む。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402
import site_ev as ev  # noqa: E402

JST = timezone(timedelta(hours=9))
CFG = {"bands": [(0.0, 0.05), (0.05, 0.10), (0.10, 0.20), (0.20, 0.35), (0.35, 1.01)], "min_n": 3, "unit_yen": 100,
       "ev_bands": [(0, 60), (60, 80), (80, 100), (100, 130), (130, 200), (200, None)], "ev_min_n": 2, "odds_max_age_min": 60}
BAD_WORDS = ("校正", "EV", "A1", "土台", "nar_v", "calib")


def _main(s: str) -> str:
    return s.split("<main")[1].split("</main>")[0]


def test_band_of_and_labels():
    assert ev.band_of(0.0, CFG["bands"]) == "〜5%"
    assert ev.band_of(0.05, CFG["bands"]) == "5〜10%"
    assert ev.band_of(0.199, CFG["bands"]) == "10〜20%"
    assert ev.band_of(0.5, CFG["bands"]) == "35%〜"
    assert ev.band_of(None, CFG["bands"]) is None
    assert ev.ev_band_of(59.9, CFG["ev_bands"]) == "〜60円" and ev.ev_band_of(60, CFG["ev_bands"]) == "60〜80円"
    assert ev.ev_band_of(250, CFG["ev_bands"]) == "200円〜" and ev.ev_band_of(None, CFG["ev_bands"]) is None
    real = ev.load_config()  # 本物の設定
    assert real["min_n"] == 30 and real["ev_min_n"] == 100 and real["odds_max_age_min"] == 60 and real["ev_bands"][-1] == (200, None)


def _race(region, fin=None, pays=None):
    wins = {1: 0.30, 2: 0.25, 3: 0.12, 4: 0.08, 5: 0.03}
    horses = [{"key": f"h{i}", "num": i, "win": wins[i], "top3": 0.60 - 0.1 * i} for i in range(1, 6)]
    return ev.records_from_race(region, horses, fin or {1: 1, 2: 2, 3: 3, 4: 4, 5: None},
                                pays or {("単勝", "1"): 250, ("複勝", "1"): 120, ("複勝", "2"): 300, ("複勝", "3"): 180})


def test_records_marks_hits_and_pays():
    recs = _race("jra")
    assert [r["mark"] for r in recs] == ["◎", "○", "▲", "△", "☆"]
    assert [r["win_hit"] for r in recs] == [True, False, False, False, False]
    assert [r["top3_hit"] for r in recs] == [True, True, True, False, False]
    assert [r["win_pay"] for r in recs] == [250, 0, 0, 0, 0] and [r["top3_pay"] for r in recs] == [120, 300, 180, 0, 0]
    assert ev.pay_of({("単勝", "7"): 500}, "単勝", "07") == 500  # 組番の先頭の 0 は無視


def test_hit_tables_and_factors():
    recs = _race("jra") * 3 + _race("nar")
    t = ev.hit_tables(recs, CFG)
    b = t[("jra", "win")]["bands"]
    assert b["20〜35%"]["n"] == 6 and b["20〜35%"]["hits"] == 3  # 0.30・0.25 の馬 × 3 レース、勝ったのは 0.30 の馬
    f = ev.calib_factors(t, CFG)
    assert abs(f[("jra", "win")]["20〜35%"] - 3 / (0.30 * 3 + 0.25 * 3)) < 1e-9
    assert f[("nar", "win")]["20〜35%"] is None  # 2 頭 < min_n → 直さない
    assert t[("jra", "top3")]["marks"]["◎"]["hits"] == 3


def test_ev_rows_market_adjust_and_order():
    horses = [{"key": "b", "num": 2, "name": "B", "win": 0.10, "top3": 0.3, "win_odds": None, "place_low": None},
              {"key": "a", "num": 1, "name": "A", "win": 0.25, "top3": 0.5, "win_odds": 4.0, "place_low": 1.5}]
    factors = {("jra", "win"): {"20〜35%": 0.8}, ("jra", "top3"): {}}
    rows = ev.ev_rows("jra", horses, factors, CFG)
    a = next(r for r in rows if r["num"] == 1)
    assert a["win_adj"] and abs(a["win_p"] - 0.20) < 1e-9 and abs(a["win_ev"] - 80.0) < 1e-9 and a["win_band"] == "80〜100円"
    assert not a["top3_adj"] and abs(a["place_ev"] - 75.0) < 1e-9 and a["place_band"] == "60〜80円"
    assert abs(a["mkt_p"] - 1.0) < 1e-9  # オッズのある馬が 1 頭なら市場は 100%
    b = next(r for r in rows if r["num"] == 2)
    assert b["win_ev"] is None and b["mkt_p"] is None and b["diff"] is None and b["win_past"] is None
    assert [r["num"] for r in rows] == [1, 2]  # 過去の実際が無ければ馬番の順
    # 過去の実際があれば、その高い順
    past = {("jra", "win"): {"80〜100円": {"n": 5, "hits": 1, "pay": 300}}}
    rows2 = ev.ev_rows("jra", horses, factors, CFG, past)
    assert rows2[0]["num"] == 1 and abs(rows2[0]["win_past"] - 60.0) < 1e-9


def test_past_table_and_values():
    h = [{"key": 1, "num": 1, "name": None, "win": 0.5, "top3": 0.8, "win_odds": 3.0, "place_low": 1.4},
         {"key": 2, "num": 2, "name": None, "win": 0.05, "top3": 0.2, "win_odds": 10.0, "place_low": 2.0}]
    races = [{"region": "jra", "horses": h, "finish": {1: 1, 2: 2}, "pays": {("単勝", "1"): 310, ("複勝", "1"): 140, ("複勝", "2"): 700}},
             {"region": "jra", "horses": h, "finish": {1: 4, 2: 5}, "pays": {("単勝", "3"): 900}}]
    t = ev.past_table(races, {}, CFG)
    assert t[("jra", "win")]["130〜200円"] == {"n": 2, "hits": 1, "pay": 310}  # 1 番: 0.5 × 3.0 = 150 円
    assert t[("jra", "win")]["〜60円"] == {"n": 2, "hits": 0, "pay": 0}  # 2 番: 0.05 × 10 = 50 円
    assert t[("jra", "place")]["100〜130円"] == {"n": 2, "hits": 1, "pay": 140}  # 1 番: 0.8 × 1.4 = 112 円
    assert t[("jra", "place")]["〜60円"] == {"n": 2, "hits": 1, "pay": 700}  # 2 番: 0.2 × 2.0 = 40 円
    assert abs(ev.past_value(t, "jra", "win", "130〜200円", CFG) - 155.0) < 1e-9
    assert ev.past_value(t, "jra", "win", "130〜200円", {**CFG, "ev_min_n": 3}) is None  # 頭数が足りない → 出さない
    assert ev.past_value(t, "nar", "win", "130〜200円", CFG) is None


def test_pages_words_bold_and_columns():
    t = ev.hit_tables(_race("jra") * 2, CFG)  # 1 頭ずつの帯は 2 < min_n → まだ少ない
    h = ev.hit_page(build_site.page, t, CFG, {"jra": 2, "nar": 0})
    assert "的中率" in h and "まだ少ない" in h and "まだ結果の出たレースがありません" in h
    horse = {"key": "a", "num": 1, "name": "A", "win": 0.5, "top3": 0.8, "win_odds": 3.0, "place_low": 1.4}
    race = {"region": "jra", "rid": "202605050110", "label": "東京 10R", "href": "race_202605050110.html", "post": "14:50", "odds_at": "14:40",
            "horses": [horse]}
    # 過去の実際が無い: 見込みが 100 円を超えても太字にしない
    p = ev.ev_page(build_site.page, [race], {}, CFG)
    assert "150円" in p and "112円" in p and "<b>150円</b>" not in p and "※" in p and "過去の答え合わせ" in p and "まだ記録がありません" in p
    # 過去の実際が 100 円以上のときだけ太字(行も目立たせる)
    past = {("jra", "win"): {"130〜200円": {"n": 4, "hits": 1, "pay": 500}}, ("jra", "place"): {"100〜130円": {"n": 4, "hits": 2, "pay": 260}}}
    p2 = ev.ev_page(build_site.page, [race], {}, CFG, past)
    assert "<b>125円</b>" in p2 and "65円" in p2 and "class='ev-hi'" in p2 and "過去の実際" in p2 and "実際に返した額" in p2
    # 地方も複勝の列がある。オッズが無ければオッズ待ち
    nar = {**race, "region": "nar", "horses": [{**horse, "win_odds": None, "place_low": None}]}
    p3 = ev.ev_page(build_site.page, [nar], {}, CFG)
    assert "オッズ待ち" in p3
    nar2 = {**race, "region": "nar", "horses": [{**horse, "win_odds": None, "place_low": 1.2}]}
    assert "下限" in ev.ev_page(build_site.page, [nar2], {}, CFG) and "オッズ待ち" not in _main(ev.ev_page(build_site.page, [nar2], {}, CFG))
    assert "今日の発走前のレースはありません" in ev.ev_page(build_site.page, [], {}, CFG)
    for s in (h, p, p2, p3):
        assert all(w not in _main(s) for w in BAD_WORDS), s
        assert s.count("mine-sw") == 1 and "hit.html" in s and "ev.html" in s and "mybets.html" in s


def _pred(probs, odds, as_of, fetched=None):
    return {"probs_json": json.dumps(probs), "odds_json": json.dumps(odds) if odds is not None else None, "odds_as_of": as_of,
            "odds_fetched_at": fetched}


NONE = (lambda rid: ({}, None))


PROBS = {"h1": {"name": "A", "win": 0.3, "top3": 0.6}, "h2": {"name": "B", "win": 0.1, "top3": 0.3}, "h3": {"name": "C", "win": 0.05, "top3": 0.2}}
BY_ID = {"h1": {"num": 1, "finish": 1, "scratched": False}, "h2": {"num": 2, "finish": 4, "scratched": False}, "h3": {"num": 3, "finish": None, "scratched": True}}


def test_jra_records_and_past():
    # netkeiba の値の時点は 70 分前でも、取得が発走 20 分前なら使う(中間オッズは時点が遅れる、11/08 に確かめた)
    pred = _pred(PROBS, {"A": 2.5, "B": 9.0}, "2026-11-08T11:00:00+09:00", "2026-11-08T11:50:00+09:00")
    done = {"rid": "r1", "a1": (pred, "auto"), "post_hoc": False, "track": "東京", "r": 1, "post_time": "2026-11-08T12:10:00+09:00",
            "res": {"done": True, "by_id": BY_ID, "pay_keys": {("単勝", "1"): 250, ("複勝", "1"): 110}}, "meta": {"horses": {}}}
    recs, n = ev.jra_records([done, {**done, "a1": (pred, "batch")}, {**done, "post_hoc": True}, {**done, "res": {"done": False, "by_id": BY_ID}}])
    assert n == 1 and len(recs) == 2 and recs[0]["win_pay"] == 250  # 取消は数えない、一括・発走後・結果待ちは外す
    past = ev.jra_past([done], NONE, CFG)
    assert len(past) == 1 and {h["num"]: h["win_odds"] for h in past[0]["horses"]} == {1: 2.5, 2: 9.0}
    # 10 分前の JRA 公式があればそちら(単勝・複勝の下限とも)
    t10 = ({1: {"win": 2.2, "place_low": 1.3}, 2: {"win": 11.0, "place_low": 3.0}}, "2026-11-08T12:00:00+09:00")
    past_t = ev.jra_past([done], lambda rid: t10, CFG)
    assert {h["num"]: (h["win_odds"], h["place_low"]) for h in past_t[0]["horses"]} == {1: (2.2, 1.3), 2: (11.0, 3.0)}
    # 朝の版(取得が発走の 60 分より前)で 10 分前も無い → 使わない
    old = {**done, "a1": (_pred(PROBS, {"A": 2.5, "B": 9.0}, "2026-11-08T06:40:00+09:00", "2026-11-08T07:30:00+09:00"), "auto")}
    assert ev.jra_past([old], NONE, CFG) == []
    # 朝の版でも複勝の下限だけあれば、複勝だけ使う
    past2 = ev.jra_past([old], lambda rid: ({1: {"win": None, "place_low": 1.3}}, "2026-11-08T12:00:00+09:00"), CFG)
    assert all(h["win_odds"] is None for h in past2[0]["horses"]) and past2[0]["horses"][0]["place_low"] == 1.3


def test_jra_today_fresh_odds_and_meta_numbers():
    meta = {"horses": {"A": {"num": 1}, "B": {"num": 2}, "C": {"num": 3}}}
    base = {"rid": "r1", "post_hoc": False, "track": "東京", "r": 11, "post_time": "2026-11-08T15:40:00+09:00", "meta": meta,
            "res": {"done": False, "by_id": {}}}
    odds = {"A": 2.5, "B": 9.0, "C": 20.0}
    fresh_row = {**base, "a1": (_pred(PROBS, odds, "2026-11-08T14:30:00+09:00", "2026-11-08T15:20:00+09:00"), "auto")}
    morning = {**base, "rid": "r2", "a1": (_pred(PROBS, odds, "2026-11-08T06:40:00+09:00", "2026-11-08T07:30:00+09:00"), "auto")}
    batch = {**base, "rid": "r3", "a1": (_pred(PROBS, None, None), "batch")}
    t10 = {"r1": ({1: {"win": None, "place_low": 1.3}}, "2026-11-08T15:29:00+09:00"),
           "r3": ({1: {"win": 2.0, "place_low": 1.2}, 2: {"win": 7.0, "place_low": 2.5}, 3: {"win": 30.0, "place_low": 6.0}},
                  "2026-11-08T15:29:00+09:00")}
    out = ev.jra_today([fresh_row, morning, batch], lambda rid: t10.get(rid, ({}, None)), CFG)
    by = {r["rid"]: r for r in out}
    h1 = {h["num"]: h for h in by["r1"]["horses"]}
    assert set(h1) == {1, 2, 3} and h1[1]["win_odds"] == 2.5 and h1[1]["place_low"] == 1.3 and by["r1"]["odds_at"] == "14:30"
    assert all(h["win_odds"] is None for h in by["r2"]["horses"]) and by["r2"]["odds_at"] is None  # 朝のオッズは使わない
    h3 = {h["num"]: h["win_odds"] for h in by["r3"]["horses"]}
    assert h3 == {1: 2.0, 2: 7.0, 3: 30.0} and by["r3"]["odds_at"] == "15:29"  # 一括の予想だけでも 10 分前の JRA 公式があれば使う
    # 発走済みのレースは出さない(発走の分からないレースは残す)
    now = datetime(2026, 11, 8, 15, 45, tzinfo=JST)
    later = {**by["r1"], "rid": "r9", "sort": "2026-11-08T16:00:00+09:00"}
    unknown = {**by["r1"], "rid": "r8", "sort": ""}
    assert [r["rid"] for r in ev.upcoming([later, by["r1"], unknown], now)] == ["r8", "r9"]


def test_nar_material(monkeypatch):
    import site_nar
    import site_signals
    horses = [{"horse_number": 1, "horse_name": "A", "win": 0.3, "top3": 0.6}, {"horse_number": 2, "horse_name": "B", "win": 0.1, "top3": 0.3},
              {"horse_number": 3, "horse_name": "C", "win": 0.0, "top3": 0.0, "scratched": True}]
    base = {"status": "ok", "post_hoc": False, "race_id": "n1", "race_date": "2026-11-01", "track": "大井", "race_number": 5,
            "post_time": "2026-11-01T15:00:00+09:00", "horses": horses, "signals": {"odds": {1: 2.0, 2: 8.0}, "pop_at": "2026-11-01T14:30:00+09:00"}}
    results = {"n1": {"source": "official", "cancelled": False, "full": True, "finish": {1: 2, 2: 1}, "pays": [("単勝", "02", 800, 2), ("複勝", "1", 110, 1)]},
               "n2": None}
    monkeypatch.setattr(site_nar, "race_result", lambda conn, rid, d, today=None: results.get(rid))
    monkeypatch.setattr(site_signals, "nar_pre_odds", lambda conn, rid, pt: ({1: {"win": 2.1, "place_low": 1.2, "place_high": 1.5}}, "2026-11-08T14:35:00+09:00")
                        if rid == "n2" else ({}, None))
    rows = [base, {**base, "race_id": "n2", "race_date": "2026-11-08", "signals": {}}, {**base, "race_id": "n2", "post_hoc": True}]
    m = site_nar.ev_material(rows, None, "2026-11-08")
    assert m["n"] == 1 and len(m["records"]) == 2 and m["records"][1]["win_pay"] == 800 and m["records"][0]["top3_pay"] == 110
    assert len(m["past"]) == 1 and m["past"][0]["horses"][0]["win_odds"] == 2.0 and m["past"][0]["horses"][0]["place_low"] is None
    assert len(m["today"]) == 1 and m["today"][0]["label"] == "大井 5R" and m["today"][0]["odds_at"] == "14:35"
    t = {h["num"]: h for h in m["today"][0]["horses"]}
    assert t[1]["place_low"] == 1.2 and t[2]["place_low"] is None and 3 not in t


def test_write_ev_pages(tmp_path, monkeypatch):
    monkeypatch.setattr(build_site, "PREV", {"dir": None, "linked": 0, "written": 0})
    build_site.write_ev_pages(tmp_path, [], [], {"records": [], "n": 0, "today": [], "past": []}, tmp_path / "none.db",
                              datetime(2026, 11, 8, 12, 0, tzinfo=JST))
    assert (tmp_path / "hit.html").exists()
    s = (tmp_path / "ev.html").read_text(encoding="utf-8")
    assert "期待値" in s and "過去の答え合わせ" in s and "作れませんでした" not in s
    assert len(build_site.MINE_PAGES) == 4
