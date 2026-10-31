"""個人用サイトの生成(phase20)のテスト。データはテスト専用の合成値。ネットワークにはアクセスしない。"""

import re
import sqlite3
import sys
from pathlib import Path

import pytest

from keiba_ai import storage
from keiba_ai.pipeline import RacePrediction
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import Bet, BetPlan, SkipDecision
from keiba_ai.tracking import record_prediction

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_site  # noqa: E402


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
def db(tmp_path):
    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    race = {"race_id": "202605040107", "date": "2026-10-03"}
    storage.insert_race(conn, {**race, "race_name": "テスト特別", "surface": "芝", "distance_m": 1400, "head_count": 4})
    record_prediction(conn, race, _pred("202605040107", "h1"), "a1:general", True, flag="same_day")  # 表示される発走前
    record_prediction(conn, race, _pred("202605040107", "h3"), "a1:general", True, flag="after")  # 表示しない
    record_prediction(conn, race, _pred("202605040107", "h2"), "a1:general", True, flag="batch")  # 成績の数え方に使う
    record_prediction(conn, race, _pred("202605040107", "h1"), "v2", False, flag="batch")
    for num, (h, pos, odds) in enumerate([("h1", 1, 2.0), ("h2", 4, 1.5), ("h3", 2, 9.0), ("h4", 3, 20.0)], start=1):
        storage.insert_entry(conn, {"race_id": "202605040107", "horse_id": h, "horse_name": f"馬{h}", "horse_number": num,
                                    "finish_position": pos, "win_odds": odds})
    for comb in ("1", "3", "4"):
        storage.insert_payout(conn, {"race_id": "202605040107", "bet_type": "複勝", "combination": comb, "payout_yen": 150, "popularity_rank": 1})
    # 結果未取得の翌日のレース(一括の予想なし)
    record_prediction(conn, {"race_id": "202605040207", "date": "2026-10-04"}, _pred("202605040207", "h4"), "a1:general", True, flag="before")
    conn.commit()
    conn.close()
    return path


def test_build_pages_and_selection(db, tmp_path):
    out = tmp_path / "site"
    stats = build_site.build(db, out, tmp_path)
    assert stats["races"] == 2 and stats["days"] == 2
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "発走前か確認できない" in race  # same_day の注記(短くしても「確認できない」は残す)
    assert "<footer" not in race and "20歳" not in race and "保証ではありません" not in race  # 細かい注記は消した(phase34)
    day = (out / "day_20261003.html").read_text(encoding="utf-8")
    day_text = re.sub(r"<[^>]+>", "", day)  # ◎の後ろは馬番の箱(phase74 のカード)なのでタグを除いて確かめる
    assert re.search(r"◎\d+ 馬h1", day_text) and not re.search(r"◎\d+ 馬h3", day_text)  # 'after' の予想は表示しない
    assert "◎1着" in day  # 表示している本命(h1)の結果
    assert "本命 0/1" in day  # 日別の的中は一括の予想(h2 = 4着)で数える(開催日ページに移した)
    idx = (out / "index.html").read_text(encoding="utf-8")
    assert "archive.html" in idx and "本命 0/1" not in idx  # トップは今日だけ。過去の日は過去予想へ(Issue #17)
    assert "結果 0/1" in (out / "archive.html").read_text(encoding="utf-8")  # 取り込み状況は過去予想のページに
    assert 'name="robots" content="noindex,nofollow"' in idx and "http" not in idx.replace("http-equiv", "")


def test_final_odds_prediction_not_shown(db, tmp_path):
    conn = sqlite3.connect(db)
    conn.execute("update predictions set odds_status='final' where pre_race_flag='same_day'")
    conn.commit()
    conn.close()
    out = tmp_path / "site"
    build_site.build(db, out, tmp_path)
    day = (out / "day_20261003.html").read_text(encoding="utf-8")
    assert re.search(r"◎\d+ 馬h2", re.sub(r"<[^>]+>", "", day))  # 確定オッズの予想は選ばず、一括の予想を表示


def test_db_is_not_modified(db, tmp_path):
    before = db.read_bytes()
    build_site.build(db, tmp_path / "site", tmp_path)
    assert db.read_bytes() == before


def test_refuses_unexpected_output_dir(db, tmp_path):
    other = tmp_path / "important"
    other.mkdir()
    with pytest.raises(RuntimeError):
        build_site.build(db, other, tmp_path)
    assert other.exists()


def test_replay_is_embedded_when_available(db, tmp_path):
    data = '{"race": {"name": "埋め込み特別", "course": "芝1400m", "direction": "左", "conditions": "3歳以上1勝クラス", "head_count": 4}, "horses": [{"name": "馬h1", "num": 1, "frame": 1, "jockey": "騎手A"}]}'
    (tmp_path / "predict_202605040107.html").write_text(f"<html><script>const DATA = {data};\n</script></html>", encoding="utf-8")
    out = tmp_path / "site"
    build_site.build(db, out, tmp_path)
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "<iframe" in race and "srcdoc=" in race and "埋め込み特別" in race and "騎手A" in race
    assert "predict_202605040107.html" not in race and "別のページで大きく開く" not in race  # 別ページのリンクは外した(10/31)
    assert "ResizeObserver" in race and "ontoggle=" in race  # 高さは中身に合わせ続ける(閉じたまま読まれて潰れない)


def test_review_fixes_reason_skip_bet_odds_date_and_hits(tmp_path):
    import json as _json

    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    rid = "202605040201"
    storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "2歳未勝利", "conditions": "サラ系２歳 未勝利"})
    p = _pred(rid, "h1")
    p.skip_decision = SkipDecision("見送り", [], [], 0.7, "D")
    record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, p, "a1:general", True, flag="before")
    conn.execute("update predictions set odds_json=?, odds_as_of=?, odds_source='netkeiba'",
                 (_json.dumps({"馬h1": 2.0, "馬h2": 5.0}), "2026-10-03T16:40:00+09:00"))
    for num, (h, pos, odds) in enumerate([("h1", 1, 2.0), ("h2", 2, 5.0), ("h3", 3, 9.0), ("h4", 4, 20.0)], start=1):
        storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_name": f"馬{h}", "horse_number": num, "post_position": num,
                                    "jockey_name": f"騎手{num}", "finish_position": pos, "win_odds": odds})
    storage.insert_payout(conn, {"race_id": rid, "bet_type": "複勝", "combination": "1", "payout_yen": 110, "popularity_rank": 1})
    storage.insert_payout(conn, {"race_id": rid, "bet_type": "ワイド", "combination": "1-2", "payout_yen": 300, "popularity_rank": 1})
    conn.commit()
    conn.close()
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "見送りの理由: 2歳戦" in race  # 全角の「２歳」でも判定できる
    assert "見送りのため参考" in race  # 見送りのレースの買い目は対象外と明記
    assert "10/03 16:40(前日)" in race  # 前日のオッズに日付と「前日」
    assert "的中 300円(3.0倍)" in race and "1 - 2" in re.sub(r"<[^>]+>", "", race) and "1 馬h1 - 2" not in re.sub(r"<[^>]+>", "", race)  # 馬番は枠色の箱(phase63)なのでタグを除いて確かめる  # 買い目に馬番、答え合わせの印と払戻額
    assert "100円あたり" not in race and "中間オッズ" not in race  # 決まり文句の注記は消した(phase34)
    assert "騎手1" in race  # 展開アニメーションがなくても entries から騎手を補う


def test_hit_tag_amount_and_unknown():
    assert "的中 1,050円(10.5倍)" in build_site.hit_tag({"hit": True, "yen": 1050})
    assert "1.0倍" in build_site.hit_tag({"hit": True, "yen": 105})  # 切り捨てで桁を固定
    assert build_site.hit_tag({"hit": True, "yen": None}) == "<span class='tag hit'>的中</span>"  # 金額は作らない
    assert "外れ" in build_site.hit_tag({"hit": False, "yen": None})
    assert "確認できない" in build_site.hit_tag({"hit": None, "yen": None, "unknown": True})


def test_plan_b_section(tmp_path):
    from keiba_ai.plan_b import build_plan_b

    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    rid = "202605040301"
    storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "B特別", "head_count": 4})
    p = _pred(rid, "h1")
    p.plan_b = build_plan_b(p.finish)
    record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, p, "a1:general", True, flag="before")
    old = "202605040302"  # 買い目B を作る前の予想
    record_prediction(conn, {"race_id": old, "date": "2026-10-04"}, _pred(old, "h1"), "a1:general", True, flag="before")
    for num, (h, pos) in enumerate([("h1", 1), ("h2", 2), ("h3", 3), ("h4", 4)], start=1):
        storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_name": f"馬{h}", "horse_number": num, "finish_position": pos, "win_odds": 2.0 * num})
    storage.insert_payout(conn, {"race_id": rid, "bet_type": "馬連", "combination": "1-2", "payout_yen": 560, "popularity_rank": 1})
    storage.insert_payout(conn, {"race_id": rid, "bet_type": "単勝", "combination": "1", "payout_yen": 200, "popularity_rank": 1})
    conn.commit()
    conn.close()
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "買い目B(連系・参考)" in race and "<details>" in race
    assert "的中 560円(5.6倍)" in race and "1 - 2" in re.sub(r"<[^>]+>", "", race) and "1 馬h1 - 2" not in re.sub(r"<[^>]+>", "", race)  # 馬番は枠色の箱(phase63)
    assert "1 → " in re.sub(r"<[^>]+>", "", race)  # 着順どおりの券種は矢印(馬番は枠色の箱なのでタグを除く、phase63)
    assert "払戻を確認できない" in race  # 3連単などの払戻が無い券種は外れと決めない
    day = (out / "day_20261004.html").read_text(encoding="utf-8")
    assert "買い目B" not in day  # 開催日ページには出さない
    assert "買い目B(連系・参考)</b> <span class='note'>なし" in (out / f"race_{old}.html").read_text(encoding="utf-8")


def test_jockey_adj_section(tmp_path):
    from keiba_ai.jockey_adj import apply_jockey_adj

    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    rid = "202605040303"
    storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "race_name": "J特別", "head_count": 4})
    p = _pred(rid, "h1")
    p.jockey_adj = apply_jockey_adj(p.finish, {"surface": "ダート", "track_code": "05"},
                                    {"h1": None, "h2": "01122", "h3": None, "h4": None}, {"h1": 1, "h2": 2, "h3": 3, "h4": 4}, p.horse_names)
    record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, p, "a1:general", True, flag="before")
    conn.commit()
    conn.close()
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "騎手補正(参考・買い目/判定には使っていない)" in race and "馬h2" in race
    assert "過去では確認できない" in race  # phase25 の決まり(短いタグで残す)
    assert "騎手補正</span>" in race  # 全馬の表の印


def _danger_db(tmp_path, odds_json=True, flag="before"):
    """前走のレース(過去)と今回のレース。h1: 前走 芝→今回 ダートで1番人気、h5: 替わりだが6番人気、h2: 前走が新馬だけ、
    h3: 前走が同じ日、h4: 前走が取消(オッズなし)。"""
    import json as _json

    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    past = [("202605010101", "2026-09-01", "芝", "3歳以上1勝クラス", ["h1", "h5", "x1", "x2", "x3"]),
            ("202605010102", "2026-09-01", "芝", "2歳新馬", ["h2", "y1", "y2", "y3", "y4"]),
            ("202605040101", "2026-10-04", "芝", "3歳以上1勝クラス", ["h3", "z1", "z2", "z3", "z4"])]
    for rid, d, surf, cond, horses in past:
        storage.insert_race(conn, {"race_id": rid, "date": d, "surface": surf, "conditions": cond, "race_name": "x"})
        for n, h in enumerate(horses, start=1):
            storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_name": h, "horse_number": n, "win_odds": 3.0 + n,
                                        "finish_position": n})
    storage.insert_race(conn, {"race_id": "202605010103", "date": "2026-09-01", "surface": "芝", "conditions": "1勝", "race_name": "x"})
    storage.insert_entry(conn, {"race_id": "202605010103", "horse_id": "h4", "horse_name": "h4", "horse_number": 1, "win_odds": None})
    rid = "202605040111"
    storage.insert_race(conn, {"race_id": rid, "date": "2026-10-04", "surface": "ダート", "conditions": "3歳以上1勝クラス", "race_name": "D特別"})
    probs = {f"h{i}": 0.1 for i in range(1, 7)}
    s = sum(probs.values())
    p = RacePrediction(race_id=rid, horse_scores=[])
    p.finish = compute_finish_probabilities({k: v / s for k, v in probs.items()})
    p.horse_names = {k: k for k in probs}
    p.skip_decision = SkipDecision("買い", [], [], 0.6, "A")
    record_prediction(conn, {"race_id": rid, "date": "2026-10-04"}, p, "a1:general", True, flag=flag)
    odds = {"h1": 2.0, "h2": 3.0, "h3": 4.0, "h4": 5.0, "h6": 6.0, "h5": 7.0}
    if odds_json:
        conn.execute("update predictions set odds_json=?, odds_as_of='2026-10-04T09:30:00+09:00'", (_json.dumps(odds),))
    for n, h in enumerate(probs, start=1):
        storage.insert_entry(conn, {"race_id": rid, "horse_id": h, "horse_name": h, "horse_number": n, "win_odds": odds[h]})
    conn.commit()
    conn.close()
    return path, rid


def test_danger_popular_horse(tmp_path):
    path, rid = _danger_db(tmp_path)
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "危険な人気馬(参考・買い目/判定には使っていない): 1番 h1(前走 芝→ダート)" in race
    for h in ("h2", "h3", "h4", "h5"):
        assert f"{h}(前走" not in race  # 新馬だけ・同じ日・取消・6番人気は対象外
    assert race.count("危険な人気馬</span>") == 2  # 全頭の行と並べ替えの表(phase74)のタグも h1 だけ
    assert "人気(10/04 09:30)" in race  # オッズの時刻は表の見出しに


def test_danger_not_judged_without_pre_race_odds(tmp_path):
    path, rid = _danger_db(tmp_path, odds_json=False)
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "危険な人気馬(参考" not in race  # 発走前でオッズが無い → 確定オッズに落とさず判定しない


def test_danger_batch_uses_final_odds(tmp_path):
    path, rid = _danger_db(tmp_path, odds_json=False, flag="batch")
    out = tmp_path / "site"
    build_site.build(path, out, tmp_path)
    race = (out / f"race_{rid}.html").read_text(encoding="utf-8")
    assert "危険な人気馬(参考・買い目/判定には使っていない・確定オッズの人気): 1番 h1" in race


def test_popularity_ties_share_rank():
    assert build_site.popularity({"a": 2.0, "b": 3.0, "c": 3.0, "d": 4.0}) == {"a": 1, "b": 2, "c": 2, "d": 4}


def test_missing_bet_type_is_not_miss(db, tmp_path):
    out = tmp_path / "site"
    build_site.build(db, out, tmp_path)  # fixture には複勝の払戻しかない(ワイドの行なし)
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "払戻を確認できない" in race and "外れ" not in race
