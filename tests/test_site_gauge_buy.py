"""phase279 中央の「目安の買い」の札。テスト専用の合成値。ネットワーク・本物の data は触らない。"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import site_gauge as g  # noqa: E402
import site_gauge_buy as gb  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 14, 9, 0, tzinfo=JST)
CFG = {"start": "2026-11-14", "easy": ["maiden", "small"], "hard": ["class3"], "pop_max": 3, "label": "目安の買い", "bet": "複勝", "note": ""}
EASY = {"maiden": True, "small": False, "class3": False}


def _horses(counts):
    """人気 1.. の順に根拠の数を並べる(馬番 = 人気 + 10)。"""
    return {f"h{i}": {"num": i + 10, "pop": i, "count": c} for i, c in enumerate(counts, start=1)}


def _row(cond="2回 福島 5日目 サラ系2歳 未勝利 馬齢 12頭", n=12):
    keys = [f"h{i}" for i in range(1, n + 1)]
    odds = {f"nh{i}": float(i) for i in range(1, n + 1)}
    pred = {"probs_json": json.dumps({k: {"name": f"n{k}", "win": 0.1, "top2": 0.2, "top3": 0.3} for k in keys}),
            "odds_json": json.dumps(odds), "scratched_json": None, "predicted_at": "2026-11-14T07:10:00+09:00"}
    row = {"rid": "202603030301", "date": "2026-11-14", "post_time": "2026-11-14T10:05:00+09:00", "surface": "芝",
           "meta": {"name": "テスト", "conditions": cond, "head_count": n, "horses": {f"nh{i}": {"num": i} for i in range(1, n + 1)}},
           "res": {"by_name": {}, "done": False}, "a1": (pred, "pre"), "v2": (pred, "pre"),
           "signals": {"info": {f"h{i}": {"num": i, "pop": i} for i in range(1, n + 1)}},
           "fade": {"h2": {"fade": True}}}  # 2 番人気に来にくい根拠 1 個
    row["gauge"] = g.central(row)
    return row


def test_unknown_is_not_buy():
    """「確認できない」(札の材料なし・3勝クラスの当たりが読めない)を 0 個・当たらないと扱うように変えたら落ちる。"""
    assert gb.pick(EASY, False, _horses([0, 0, 0]), CFG) == []
    assert gb.pick({**EASY, "class3": None}, True, _horses([0, 0, 0]), CFG) == []
    assert gb.pick(EASY, True, _horses([None, None, None]), CFG) == []


def test_only_pop1_3_with_zero_reasons_and_not_hard_race():
    """根拠のある馬・4 番人気以下を札に入れたら、また 3勝クラスや来やすい条件なしのレースに札を出したら落ちる。"""
    assert gb.pick(EASY, True, _horses([0, 1, 0, 0]), CFG) == [11, 13]
    assert gb.pick({"maiden": False, "small": True, "class3": True}, True, _horses([0, 0, 0]), CFG) == []
    assert gb.pick({"maiden": False, "small": False, "class3": False}, True, _horses([0, 0, 0]), CFG) == []


def test_gate_same_as_record(tmp_path):
    """記録に残らないレース(始める日より前・発走前の予想なし・発走の後で行なし)に札を出したら落ちる。"""
    r = _row()
    assert gb.shown(r, NOW, CFG, tmp_path) == [1, 3]
    assert gb.shown(r, NOW, {**CFG, "start": "2026-11-15"}, tmp_path) == []
    assert gb.shown({**r, "a1": (r["a1"][0], "batch"), "v2": None}, NOW, CFG, tmp_path) == []
    assert gb.shown({**r, "post_hoc": True}, NOW, CFG, tmp_path) == []
    assert gb.shown(r, NOW + timedelta(hours=2), CFG, tmp_path) == []  # 発走の後で記録の行が無い


def test_screen_tag_equals_tag_rebuilt_from_record(tmp_path):
    """記録の行の形か決まりの読み方を変えて、画面の札と記録から作り直した札が食い違ったら落ちる。
    発走の後に材料が変わっても(人気が入れ替わっても)、札は発走前の最後の行のまま。"""
    g._LAST.clear()
    gb._ROWS.clear()
    r = _row()
    assert g.record(r, r["gauge"], now=NOW, log_dir=tmp_path, switch="2026-11-14") is True
    before = gb.shown(r, NOW, CFG, tmp_path)
    line = json.loads((tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert before == gb.from_record(line, CFG) == [1, 3]
    later = {**r, "gauge": None}  # 発走の後の作り直しで目安が変わった・作れなかった
    assert gb.shown(later, NOW + timedelta(hours=2), CFG, tmp_path) == before


def test_display_only_no_results_no_buyers():
    """部品が結果・払戻を読むようにしたら、また自動購入・通知の道具がこの札を読むようにしたら落ちる。"""
    src = (ROOT / "scripts" / "site_gauge_buy.py").read_text(encoding="utf-8")
    for word in ("import sqlite3", "keiba.db", "payout", "finish_position"):
        assert word not in src
    for name in ("plan_up_wide.py", "ipat_auto.py", "late_drop.py", "ipat_period.py", "notify.py"):
        p = ROOT / "scripts" / name
        if p.exists():
            assert "gauge_buy" not in p.read_text(encoding="utf-8"), name
