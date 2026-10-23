"""判定ごとの買い目A の的中率(2026-10-23 ユーザーの依頼、phase80 1.1 の定義)のテスト。"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site as bs  # noqa: E402


def test_plan_status_order():
    assert bs.plan_status([], False, True) == "pending" and bs.plan_status([], False, False) == "no_result"
    assert bs.plan_status([], True, False) == "no_bets"
    assert bs.plan_status([{"hit": False, "refund": True}, {"hit": True}], True, False) == "hit"
    assert bs.plan_status([{"hit": None, "refund": True}], True, False) == "refund"
    assert bs.plan_status([{"hit": None, "unknown": True}, {"hit": False}], True, False) == "unknown"
    assert bs.plan_status([{"hit": False}, {"hit": False, "refund": True}], True, False) == "miss"  # 一部返還は残りで判定


def test_grade_key():
    assert bs.grade_key("見送り", "D") == "D" and bs.grade_key("買い", "S") == "S" and bs.grade_key("少額", "B") == "B"
    assert bs.grade_key("買い", None) == "不明"


def test_calib_table():
    recs = [{"rule": "quinella", "status": "hit", "hit_p": 0.4, "points": 2, "yen": 900},
            {"rule": "quinella", "status": "miss", "hit_p": 0.2, "points": 2, "yen": 0},
            {"rule": "default", "status": "pending", "hit_p": 0.3, "points": 2, "yen": 0}]
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", bs.calib_table(recs, "rule", list(bs.RULE_LABEL), lambda k: bs.RULE_LABEL.get(k, k))))
    assert "馬連・ワイド" in t and "ワイド(既定)" not in t  # 結果待ちだけの規則は出さない
    assert re.search(r"2 30\.0% 50\.0% \+20\.0pt 225\.0%", t)  # 見込み 30%・実際 50%・回収率 900/(4×100)


def test_grade_hit_table_counts():
    recs = [{"grade": "S", "status": "hit"}, {"grade": "S", "status": "miss"}, {"grade": "S", "status": "refund"},
            {"grade": "D", "status": "hit"}, {"grade": "A", "status": "pending"}]
    html = bs.grade_hit_table(recs)
    t = re.sub(r"<[^>]+>", " ", html)
    assert re.search(r"S\s+2\s+1\s+50\.0%\s+1", t)  # 判定 2・的中 1・50%・除外 1(返還)
    assert "見送り(D)" in t and "<td class='l'>A</td>" not in html  # 結果待ちだけの A は行を出さない
