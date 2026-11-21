"""phase266 中央の画面の替え(印は予想2・判定と買い目A は予想1 のタブの中だけ)。テスト専用の合成値。ネットワーク・本物の data は触らない。"""

import json
import re
import sqlite3
from datetime import datetime

import pytest

from keiba_ai import storage
from keiba_ai.pipeline import RacePrediction
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import Bet, BetPlan, SkipDecision
from keiba_ai.tracking import record_prediction

import build_site
import site_base
import site_gauge


def _pred(race_id, top):
    probs = {"h1": 0.1, "h2": 0.1, "h3": 0.1, "h4": 0.1}
    probs[top] = 0.7
    s = sum(probs.values())
    fp = compute_finish_probabilities({k: v / s for k, v in probs.items()})
    p = RacePrediction(race_id=race_id, horse_scores=[])
    p.finish = fp
    p.horse_names = {k: f"馬{k}" for k in probs}
    p.plan_a = BetPlan("A", "既定", [Bet("ワイド", (top, "h2" if top != "h2" else "h3"), 0.3)], 0.3, "default")
    p.skip_decision = SkipDecision("買い", [], [], 0.6, "A")
    return p


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(site_gauge, "LOG_DIR", tmp_path / "gauge")
    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    race = {"race_id": "202605040107", "date": "2026-10-03"}
    storage.insert_race(conn, {**race, "race_name": "テスト特別", "surface": "芝", "distance_m": 1400, "head_count": 4,
                               "conditions": "サラ系3歳以上 ３勝クラス 定量"})
    record_prediction(conn, race, _pred("202605040107", "h1"), "a1:general", True, flag="same_day")  # 予想1 の ◎ h1
    record_prediction(conn, race, _pred("202605040107", "h3"), "v2", False, flag="same_day")  # 予想2 の ◎ h3
    record_prediction(conn, race, _pred("202605040107", "h2"), "a1:general", True, flag="batch")
    for num, (h, pos, odds) in enumerate([("h1", 1, 2.0), ("h2", 4, 1.5), ("h3", 2, 9.0), ("h4", 3, 20.0)], start=1):
        storage.insert_entry(conn, {"race_id": "202605040107", "horse_id": h, "horse_name": f"馬{h}", "horse_number": num,
                                    "finish_position": pos, "win_odds": odds})
    for comb in ("1", "3", "4"):
        storage.insert_payout(conn, {"race_id": "202605040107", "bet_type": "複勝", "combination": comb, "payout_yen": 150, "popularity_rank": 1})
    conn.commit()
    conn.close()
    return path


def _text(s):
    return re.sub(r"<[^>]+>", "", s)


def test_before_switch_is_unchanged_form(db, tmp_path, monkeypatch):
    monkeypatch.setattr(site_base, "MAIN_SWITCH", "9999-12-31")
    out = tmp_path / "site"
    build_site.build(db, out, tmp_path)
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "予想1 A1(本命)" in race and "このレースの目安" not in race and "<h3>外す候補</h3>" not in race
    assert "show('a1')" in race
    day = (out / "day_20261003.html").read_text(encoding="utf-8")
    assert "本命の予想は予想1 = A1" in day and "予想2(v2)の本命" in day


def test_after_switch_v2_marks_and_a1_verdict_tag(db, tmp_path, monkeypatch):
    monkeypatch.setattr(site_base, "MAIN_SWITCH", "2026-10-03")
    out = tmp_path / "site"
    build_site.build(db, out, tmp_path, now=datetime(2026, 10, 3, 18, 0, tzinfo=build_site.JST))  # トップ(今日だけ)にもこの日を出す
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    head = race.split("data-model-tab", 1)[0]
    # 見出しの横に、予想1 の発走前の判定を出す(11/14)。札に「予想1」は付けない(11/21 ユーザー)
    assert "買い判定" in _text(head) and "予想1 買い判定" not in _text(head)
    assert "予想2(印)" in race and "予想1(前の本命・買い目A)" in race and "show('v2')" in race
    assert race.index("data-model='v2'") < race.index("data-model='a1'")  # 予想2 のタブが先
    assert "本線の買い目(買い目A)" in race  # 予想1 のタブの中に今のまま残す(ユーザー 11/11)
    assert "人気馬が来にくい条件: 3勝クラス" in race and "<h3>外す候補</h3>" in race
    assert "予想の履歴(予想1)" in race
    day = (out / "day_20261003.html").read_text(encoding="utf-8")
    dt = _text(day)
    assert "印は予想2" in day and "この日の「買い」「少額」" not in day and "予想1 の本命 馬h1" in dt
    # カードの ◎ は予想2(h3 = 2 着)。着順は結果の行で見る(重ねて出していた状態の札は 11/21 に消した、06c85200)
    assert re.search(r"◎\d+ 馬h3", dt) and "◎2着" in dt
    assert "3勝クラス(人気馬が来にくい)" in day
    assert "画面の印が予想2" in (out / "results.html").read_text(encoding="utf-8")
    arc = (out / "archive.html").read_text(encoding="utf-8")
    assert "◎ が 3着内 1" in arc and "的中・不的中は本線の買い目" not in arc  # 直近の振り返りは ◎(予想2 = h3、2 着)で数える
    idx = (out / "index.html").read_text(encoding="utf-8")
    assert "地方の買い判定" in idx  # 上の集計の言葉を地方に替えるスクリプト(替えの後の日だけ載る)


def test_after_switch_not_recommended_and_state(db, tmp_path, monkeypatch):
    monkeypatch.setattr(site_base, "MAIN_SWITCH", "2026-10-03")
    row = {"date": "2026-10-03", "main_v2": True, "a1": ({"verdict": "買い"}, "pre")}
    assert site_base.is_recommended(row) is False
    assert site_base.main_v2({"date": "2026-10-03"}) and not site_base.main_v2({"date": "2026-10-02"})
    assert not site_base.main_v2({"date": "日付不明"})
    assert site_base._main_switch(tmp_path / "none.json") == "9999-12-31"  # 読めなければ今までの形


def test_stale_tag_compares_animation_with_a1_after_switch():
    """照らす相手を画面の主(予想2)に戻すと、展開のアニメーション(凍結の本予想 = 予想1 が書く)のあるページすべてに
    「別の時点の予想」の札が出る壊れ方(11/14 は 35/35・11/15 は 34/34)で落ちる。"""
    data = json.dumps({"race": {"name": "x"}, "horses": [{"num": 1, "name": "馬h1"}, {"num": 3, "name": "馬h3"}]}, ensure_ascii=False)
    meta = {"replay_html": f"<script>const DATA = {data};\n</script>", "replay": "../predict_x.html",
            "data_top3": {"馬h1": 0.6, "馬h3": 0.3}}
    p1 = {"h1|馬h1": {"name": "馬h1", "win": 0.3, "top2": 0.45, "top3": 0.6}, "h3|馬h3": {"name": "馬h3", "win": 0.1, "top2": 0.2, "top3": 0.3}}
    p2 = {"h1|馬h1": {"name": "馬h1", "win": 0.2, "top2": 0.3, "top3": 0.4}, "h3|馬h3": {"name": "馬h3", "win": 0.4, "top2": 0.6, "top3": 0.7}}
    row = {"meta": meta, "res": {}, "date": "2026-10-03", "main_v2": True, "a1": ({"probs_json": json.dumps(p1)}, "auto")}
    assert "別の時点の予想" not in build_site.pace_bias_section(row, p2, None)  # 予想1 と同じ回のアニメーション
    meta["data_top3"]["馬h1"] = 0.5  # 別の回の予想1 のアニメーション
    assert "別の時点の予想" in build_site.pace_bias_section(row, p2, None)
