"""サイトを UI 仕様 v1 に合わせる(reports/phase62)のテスト。データはテスト専用の合成値。ネットワークにはアクセスしない。"""

import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from keiba_ai import storage
from keiba_ai.pipeline import RacePrediction
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import Bet, BetPlan, SkipDecision
from keiba_ai.tracking import record_prediction

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site  # noqa: E402
import site_nar  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 10, 11, 12, 0, tzinfo=JST)


@pytest.fixture(autouse=True)
def _no_real_logs(tmp_path, monkeypatch):
    """実際の logs/(発走時刻・開催の確認)を読まない。"""
    monkeypatch.setattr(build_site, "JRA_LIVE_DIR", tmp_path / "jra_live")
    monkeypatch.setattr(build_site, "LAUNCHER_DIR", tmp_path / "launcher")


def _pred(rid, top, n=6, bets=(("ワイド", ("h1", "h2")),), verdict="買い"):
    probs = {f"h{i}": 0.05 + 0.01 * i for i in range(1, n + 1)}
    probs[top] = 0.6
    s = sum(probs.values())
    p = RacePrediction(race_id=rid, horse_scores=[])
    p.finish = compute_finish_probabilities({k: v / s for k, v in probs.items()})
    p.horse_names = {k: f"馬{k}" for k in probs}
    p.plan_a = BetPlan("A", "既定", [Bet(t, hs, 0.3) for t, hs in bets], 0.3, "default")
    p.skip_decision = SkipDecision(verdict, [], [], 0.6, "A")
    return p


def _db(tmp_path, name="k.db"):
    path = tmp_path / name
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    return path, conn


def _entries(conn, rid, rows):
    """rows: [(horse_id, 着順, 単勝オッズ)]。馬番は並びの順。"""
    for num, (h, pos, odds) in enumerate(rows, start=1):
        storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_name": f"馬{h}", "horse_number": num, "post_position": num,
                                    "finish_position": pos, "win_odds": odds})


def _row(html: str, href: str) -> str:
    """トップのレース一覧の1行(href のレース)。"""
    import re

    m = re.search(r"<a class='race' href='" + re.escape(href) + r"'.*?</a>", html, re.S)
    assert m, href
    return m.group(0)


def _build(path, tmp_path, now=NOW):
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path, now=now)
    return out


def test_refund_and_unmatched_are_not_miss(tmp_path):
    """取消・除外の馬を含む点は「返還」、結果の表に無い馬を含む点は「照合できない」。どちらも外れ・不的中にしない。"""
    path, conn = _db(tmp_path)
    for rid, bets in (("202605040101", (("ワイド", ("h1", "h2")),)), ("202605040102", (("ワイド", ("h1", "h9")),))):
        storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "R", "surface": "芝", "head_count": 6})
        record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, _pred(rid, "h1", bets=bets), "a1:general", True, flag="before")
        _entries(conn, rid, [("h1", 1, 2.0), ("h2", None, None), ("h3", 2, 4.0), ("h4", 3, 5.0), ("h5", 4, 6.0), ("h6", 5, 7.0)])
        storage.insert_payout(conn, {"race_id": rid, "bet_type": "ワイド", "combination": "1-3", "payout_yen": 200, "popularity_rank": 1})
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    refund = (out / "race_202605040101.html").read_text(encoding="utf-8")
    assert "↺ 返還" in refund and "外れ" not in refund and "買い目A 不的中" not in refund
    unmatched = (out / "race_202605040102.html").read_text(encoding="utf-8")
    assert "照合できない" in unmatched and "外れ" not in unmatched and "払戻を確認できない" in unmatched  # 結果状態は確認できない


def test_states_hit_miss_scratched_honmei_and_pending(tmp_path):
    path, conn = _db(tmp_path)
    cases = {"202605040101": ([("h1", 1, 2.0), ("h2", 2, 3.0)], "1-2", "✓ 買い目A 的中"),
             "202605040102": ([("h1", 1, 2.0), ("h2", 5, 3.0)], "1-3", "✗ 買い目A 不的中"),
             "202605040103": ([("h1", None, None), ("h2", 1, 3.0)], "2-3", "⊘ ◎取消")}
    for rid, (head, comb, _) in cases.items():
        storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "R", "surface": "芝", "head_count": 6})
        record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, _pred(rid, "h1"), "a1:general", True, flag="before")
        _entries(conn, rid, head + [("h3", 3, 5.0), ("h4", 4, 6.0), ("h5", 6, 7.0), ("h6", 7, 8.0)])
        storage.insert_payout(conn, {"race_id": rid, "bet_type": "ワイド", "combination": comb, "payout_yen": 300, "popularity_rank": 1})
    for rid, d in (("202605040201", "2026-10-11"), ("202605040202", "2026-10-05")):  # 結果なし: 今日 → 結果待ち、過去 → 結果未取得
        record_prediction(conn, {"race_id": rid, "date": d}, _pred(rid, "h1"), "a1:general", True, flag="before")
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    for rid, (_, _, label) in cases.items():
        assert label in (out / f"race_{rid}.html").read_text(encoding="utf-8"), rid
    assert "… 結果待ち" in (out / "race_202605040201.html").read_text(encoding="utf-8")
    assert "? 結果未取得" in (out / "race_202605040202.html").read_text(encoding="utf-8")


def test_skip_race_has_no_amount_and_buy_race_has_amount(tmp_path):
    path, conn = _db(tmp_path)
    for rid, verdict in (("202605040101", "買い"), ("202605040102", "見送り")):
        bets = (("ワイド", ("h1", "h2")), ("ワイド", ("h1", "h3")), ("馬連", ("h1", "h2")))
        record_prediction(conn, {"race_id": rid, "date": "2026-10-11"}, _pred(rid, "h1", bets=bets, verdict=verdict), "a1:general", True,
                          flag="same_day")
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    buy = (out / "race_202605040101.html").read_text(encoding="utf-8")
    assert "ワイド 2点・馬連 1点 / 計 3点・購入想定額 300円(1点100円)" in buy
    skip = (out / "race_202605040102.html").read_text(encoding="utf-8")
    assert "見送りのため参考" in skip and "購入想定額" not in skip


def test_first_and_final_prediction_and_recommendation(tmp_path):
    """最終 = pick_shown が選ぶ予想。最初の予想も出す。一括の予想だけのレースはおすすめにしない。"""
    path, conn = _db(tmp_path)
    rid = "202605040111"
    race = {"race_id": rid, "date": "2026-10-11"}
    storage.insert_race(conn, {**race, "race_name": "最初最終特別", "surface": "芝"})
    record_prediction(conn, race, _pred(rid, "h2"), "a1:general", True, flag="same_day")
    record_prediction(conn, race, _pred(rid, "h3"), "a1:general", True, flag="auto")
    conn.execute("update predictions set predicted_at='2026-10-11T09:00:00+09:00' where pre_race_flag='same_day'")
    conn.execute("update predictions set predicted_at='2026-10-11T10:00:00+09:00' where pre_race_flag='auto'")
    other = "202605040112"
    record_prediction(conn, {"race_id": other, "date": "2026-10-11"}, _pred(other, "h1"), "a1:general", True, flag="batch")
    conn.commit()
    shown = build_site.pick_shown(*(next(iter(build_site.select_predictions(conn, "a1:general", None, s)), None)
                                    for s in ("pre_race", "auto", "batch")))
    hist = build_site.pre_race_history(conn, "a1:general")[rid]
    assert hist[-1]["prediction_id"] == shown[0]["prediction_id"] and hist[0]["pre_race_flag"] == "same_day"
    conn.close()
    out = _build(path, tmp_path)
    race_html = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "最初 10/11 09:00(発走前): ◎馬h2" in race_html and "最終 10/11 10:00(自動): ◎馬h3" in race_html and "◎○▲が変わった" in race_html
    idx = (out / "index.html").read_text(encoding="utf-8")
    assert _row(idx, f"race_{rid}.html").count("data-rec='1'") == 1  # 発走前の買い → おすすめ
    assert _row(idx, f"race_{other}.html").count("data-rec='0'") == 1  # 一括の予想はおすすめにしない(一覧には残す)
    assert f"class='btn' href='race_{rid}.html'" in idx and f"class='btn' href='race_{other}.html'" not in idx  # 右の欄も同じ


def test_prediction_after_post_time_is_marked_and_not_recommended(tmp_path):
    path, conn = _db(tmp_path)
    rid = "202605040111"
    record_prediction(conn, {"race_id": rid, "date": "2026-10-11"}, _pred(rid, "h1"), "a1:general", True, flag="same_day")
    conn.execute("update predictions set predicted_at='2026-10-11T15:50:00+09:00'")
    conn.commit()
    conn.close()
    logs = tmp_path / "jra_live"
    logs.mkdir()
    (logs / "posts_2026-10-11.json").write_text(json.dumps({rid: "2026-10-11T15:40:00+09:00"}), encoding="utf-8")
    (logs / "2026-10-11.jsonl").write_text('{"race_id": "x", "post_time": ""}\n{broken\n', encoding="utf-8")  # 壊れた行・空の値は飛ばす
    out = _build(path, tmp_path)
    race_html = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "15:40 発走" in race_html and "発走時刻より後に作った" in race_html
    assert "data-rec='0'" in _row((out / "index.html").read_text(encoding="utf-8"), f"race_{rid}.html")


def test_analysis_marks_none_and_unjudged(tmp_path):
    path, conn = _db(tmp_path)
    for rid, cond in (("202605040101", "3歳以上1勝クラス"), ("202605040102", "2歳新馬")):
        storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "M", "surface": "芝", "conditions": cond})
        record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, _pred(rid, "h1"), "a1:general", True, flag="batch")
        _entries(conn, rid, [(f"h{i}", i, 2.0 + i) for i in range(1, 7)])
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    plain = (out / "race_202605040101.html").read_text(encoding="utf-8")
    assert "<h3>危険な人気馬</h3><p><b>該当なし</b> (1〜5番人気のうち 5頭は前走を確認できない)</p>" in plain
    assert "騎手補正</h3><p><b>該当なし</b>(または計算できず)" in plain
    newcomer = (out / "race_202605040102.html").read_text(encoding="utf-8")
    assert "<h3>危険な人気馬</h3><p>判定できない(新馬戦は対象外)</p>" in newcomer


def test_race_page_order_waku_and_nav_edges(tmp_path):
    path, conn = _db(tmp_path)
    for r in (1, 3):
        rid = f"2026050401{r:02d}"
        record_prediction(conn, {"race_id": rid, "date": "2026-10-11"}, _pred(rid, "h1"), "a1:general", True, flag="same_day")
        _entries(conn, rid, [(f"h{i}", None, None) for i in range(1, 7)])  # 発走前(着順・オッズなし)
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    first = (out / "race_202605040101.html").read_text(encoding="utf-8")
    last = (out / "race_202605040103.html").read_text(encoding="utf-8")
    assert "'off'>最初<" in first and "race_202605040103.html'>3R →" in first  # R が飛んでも次の予想のあるレースへ
    assert "'off'>最後<" in last and "← 1R" in last
    # UI 仕様 4.1 の順(2026-10-26 に買い目を先頭へ): 本線の買い目 → 本命・注目馬 → 分析マーク → 予想の根拠 → 全頭(オッズ)→ 補足 → 予想の履歴
    order = [first.index(s) for s in ("本線の買い目", "本命・注目馬", "分析マーク", "予想の根拠", "全頭の予測一覧", "<h3>補足", "予想の履歴")]
    assert order == sorted(order)
    assert "<th data-k='1'>枠</th><th class='l' data-k='2'>馬番 / 馬名</th>" in first and "title='1枠'" in first
    assert "◎" in first and "☆" in first


def test_race_page_model_tabs(tmp_path):
    """予想1(A1)・予想2(v2)の比べの行と切り替え(2026-10-31)。v2 が無いレースは今までどおり。"""
    path, conn = _db(tmp_path)
    rid, solo_rid = "202605040101", "202605040102"
    record_prediction(conn, {"race_id": rid, "date": "2026-10-11"}, _pred(rid, "h1"), "a1:general", True, flag="same_day")
    record_prediction(conn, {"race_id": rid, "date": "2026-10-11"},
                      _pred(rid, "h3", bets=(("馬連", ("h3", "h5")),), verdict="見送り"), "v2", False, flag="same_day")
    record_prediction(conn, {"race_id": solo_rid, "date": "2026-10-11"}, _pred(solo_rid, "h2"), "a1:general", True, flag="same_day")
    for r in (rid, solo_rid):
        _entries(conn, r, [(f"h{i}", None, None) for i in range(1, 7)])
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    page = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "data-model-tab='a1'" in page and "data-model-tab='v2'" in page and "class='info cmpline'" in page
    assert "判定(A1)" in page and "判定(v2)" in page and "予想2 3着内率" in page
    order = [page.index(s) for s in ("class='info cmpline'", "本線の買い目", "本命・注目馬", "分析マーク", "予想の根拠", "全頭の予測一覧")]
    assert order == sorted(order)
    assert page.index("<div data-model='a1'") < page.index("<div data-model='v2'") < page.index("全頭の予測一覧")
    # 全頭の予測一覧もタブで入れ替える(予想1 の順と予想2 の順の 2 つ。スクリプトは一覧の後)
    assert page.count("全頭の予測一覧") == 2 and "推定3着内率(予想1)の順" in page and "推定3着内率(予想2)の順" in page
    assert "予想1(A1) 3着内率" in page
    assert page.rindex("<div data-model='v2'") < page.index("推定3着内率(予想2)の順")
    assert page.rindex("全頭の予測一覧") < page.index("<script>\n(function(){var bs=document.querySelectorAll('.filter[data-model-tab]')")
    solo = (out / f"race_{solo_rid}.html").read_text(encoding="utf-8")
    assert "data-model-tab='" not in solo and "class='info cmpline'" not in solo and "本線の買い目" in solo
    assert solo.count("全頭の予測一覧") == 1 and "推定3着内率(予想1)の順" in solo


def test_external_urls_only_on_race_pages(tmp_path):
    from keiba_ai import cli, nar

    assert build_site.NETKEIBA_JRA["shutuba"] == cli.NETKEIBA_SHUTUBA_URL and build_site.NETKEIBA_JRA["result"] == cli.NETKEIBA_RESULT_URL
    assert build_site.NETKEIBA_NAR["shutuba"] == nar.NAR_SHUTUBA_URL and build_site.NETKEIBA_NAR["result"] == nar.NAR_RESULT_URL
    path, conn = _db(tmp_path)
    for rid, done in (("202605040101", True), ("202605040102", False)):
        record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, _pred(rid, "h1"), "a1:general", True, flag="batch")
        if done:
            _entries(conn, rid, [(f"h{i}", i, 2.0 + i) for i in range(1, 7)])
            storage.insert_payout(conn, {"race_id": rid, "bet_type": "ワイド", "combination": "1-2", "payout_yen": 150, "popularity_rank": 1})
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    for f in out.glob("*.html"):
        text = f.read_text(encoding="utf-8")
        if f.name.startswith("race_"):
            assert text.count("://") == 1 and "netkeiba.com" in text and "noopener noreferrer" in text
        else:
            assert "://" not in text, f.name
    assert "race/result.html?race_id=202605040101" in (out / "race_202605040101.html").read_text(encoding="utf-8")
    assert "race/shutuba.html?race_id=202605040102" in (out / "race_202605040102.html").read_text(encoding="utf-8")


def test_top_empty_states_by_schedule(tmp_path):
    """「開催なし」「開催あり・予想なし」「確認できない」と、今日の予想が無いときの「本日の予想なし」。"""
    path, conn = _db(tmp_path)
    record_prediction(conn, {"race_id": "202605040101", "date": "2026-10-10"}, _pred("202605040101", "h1"), "a1:general", True,
                      flag="batch")
    conn.commit()
    conn.close()
    launcher = tmp_path / "launcher"
    launcher.mkdir()
    (launcher / "state_2026-10-11.json").write_text(json.dumps({"jra_races": 0}), encoding="utf-8")
    idx = (_build(path, tmp_path) / "index.html").read_text(encoding="utf-8")
    assert "この日は中央の開催なし" in idx and "本日の予想なし" in idx and "地方の予想なし" in idx
    (launcher / "state_2026-10-11.json").write_text(json.dumps({"jra_races": 24}), encoding="utf-8")
    assert "中央は開催あり(24レース)・予想なし" in (_build(path, tmp_path) / "index.html").read_text(encoding="utf-8")
    (launcher / "state_2026-10-11.json").write_text(json.dumps({"jra_races": None}), encoding="utf-8")
    idx = (_build(path, tmp_path) / "index.html").read_text(encoding="utf-8")
    assert "中央の予想なし(開催の有無は確認できない)" in idx
    assert "data-built='2026-10-11'" in idx and "id='stale'" in idx  # 見る側の今日が後なら古いと出す
    assert "直近の振り返り" not in idx  # 過去の振り返りは過去予想のページへ(Issue #17)
    assert "直近の振り返り" in (tmp_path / "site" / "archive.html").read_text(encoding="utf-8")


def test_top_lists_only_today(tmp_path):
    """ホームは今日だけ(Issue #17)。過去の日は過去予想のページから。"""
    path, conn = _db(tmp_path)
    for i in range(10):
        d = f"2026-10-{i + 1:02d}"
        rid = f"2026050401{i + 1:02d}"
        record_prediction(conn, {"race_id": rid, "date": d}, _pred(rid, "h1"), "a1:general", True, flag="batch")
    conn.commit()
    conn.close()
    out = _build(path, tmp_path)
    idx = (out / "index.html").read_text(encoding="utf-8")
    assert "href='race_202605040110.html'" not in idx and "f-date" not in idx
    # phase106 2: 今日が空なら、前の開催日の 1 日だけへのリンク(一覧は出さない)
    assert idx.count("day_2026") == 1 and "day_20261010.html" in idx
    assert "href='archive.html'" in idx and "本日の予想なし" in idx
    arc = (out / "archive.html").read_text(encoding="utf-8")
    assert "day_20261010.html" in arc and "day_20261001.html" in arc


# ---- 地方 ----------------------------------------------------------------------------------------


def _nar_db(tmp_path, rows):
    import nar_predict

    path = tmp_path / "nar.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    conn.executescript(nar_predict.SCHEMA)
    for i, (rid, day, num, predicted_at, top, post_hoc) in enumerate(rows):
        horses = [{"horse_number": n, "horse_name": f"地方{n}", "post_position": n, "jockey": "J", "sex_age": "牡3",
                   "weight_carried": 56, "scratched": False, "win": 0.2, "top2": 0.4, "top3": 0.6 if n == top else 0.3,
                   "top3_max": n == top} for n in range(1, 6)]
        race = {"race_name": f"地方{num}R", "conditions": "1回 大井 2日目 サラ系", "distance_m": 1200, "post_time_text": f"1{num}:00"}
        conn.execute("INSERT INTO nar_predictions (race_id, race_date, race_number, predicted_at, status, post_hoc, model_sha256, model_status, "
                     "code_sha256, features_sha256, race_json, horses_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (rid, day, num, predicted_at, "ok", post_hoc, "m", "pending", "c", f"f{i}", json.dumps(race, ensure_ascii=False),
                      json.dumps(horses, ensure_ascii=False)))
    conn.commit()
    conn.close()
    return path


def test_nar_top_cards_history_and_nav(tmp_path):
    nar_path = _nar_db(tmp_path, [("202644101101", "2026-10-11", 1, "2026-10-11T08:00:00+09:00", 2, 0),
                                  ("202644101101", "2026-10-11", 1, "2026-10-11T10:30:00+09:00", 3, 0),
                                  ("202644101102", "2026-10-11", 2, "2026-10-11T08:00:00+09:00", 1, 0)])
    path, conn = _db(tmp_path)
    conn.close()
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path, nar_db=nar_path, now=NOW)
    idx = (out / "index.html").read_text(encoding="utf-8")
    nar_row = _row(idx, "nar_race_202644101101.html")
    # phase68: 地方も判定・おすすめを出す(ユーザーの決定)。表記は「◎ + 馬番の箱」(中央と同じ、phase74 のカード)
    assert "◎3 地方3" in re.sub(r"<[^>]+>", "", nar_row) and "本命" not in nar_row and "… 結果待ち" in nar_row
    # phase68: 地方も判定を出す(地方の暫定の基準)。注意はホームの下で折りたたみ(phase74 9.1 Q1)
    assert "地方の暫定の基準" in nar_row and "<details class='more race-note'" in idx and "未承認モデル" in idx
    race = (out / "nar_race_202644101101.html").read_text(encoding="utf-8")
    assert "最初 10/11 08:00: 3着内率が最大 2 地方2" in race and "3着内率が最大の馬が変わった" in race
    assert "'off'>最初<" in race and "nar_race_202644101102.html'>2R →" in race
    assert "nar.netkeiba.com/race/shutuba.html?race_id=202644101101" in race
    assert "本線の買い目(買い目A)" in race and "分析マーク(危険な人気馬・騎手補正)は地方では出さない" in race  # phase68: 地方も買い目・的中/外れを出す(ユーザーの決定)。危険な人気馬は基準なし


def test_nar_state_waits_until_next_day():
    r = {"race_date": "2026-10-10", "horses": []}
    assert site_nar.nar_state(r, None, today="2026-10-11")["key"] == "結果待ち"
    assert site_nar.nar_state(r, None, today="2026-10-12")["key"] == "結果未取得"
    assert site_nar.nar_state(r, {"cancelled": True, "source": "live"}, today="2026-10-12")["key"] == "中止"
    live = site_nar.nar_state(r, {"cancelled": False, "source": "live", "finish": {}, "full": True, "pays": []}, today="2026-10-12")
    assert live["label"] == "■ 結果あり(速報)"  # phase68: 速報は全頭そろったときだけ結果として扱う(full)
