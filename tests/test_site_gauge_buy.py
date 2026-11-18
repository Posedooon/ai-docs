"""phase279 中央の「目安の買い」の札。テスト専用の合成値。ネットワーク・本物の data は触らない。"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import site_gauge as g  # noqa: E402
import site_gauge_buy as gb  # noqa: E402
import site_hour_move as shm  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 14, 9, 0, tzinfo=JST)
CFG = {"version": 3, "start": "2026-11-14", "easy": ["maiden", "small"], "hard": ["class3"], "pop_max": 3, "unk_ver_min": 3,
       "label": "目安の買い", "bet": "複勝", "note": ""}
EASY = {"maiden": True, "small": False, "class3": False}
RID = "202603030301"


def _pick(hits, ok, horses, ver=g.UNK_VER):
    """今の見分けの版の目安・行に決まりを当てる。"""
    return gb.pick(hits, ok, horses, CFG, ver)


@pytest.fixture(autouse=True)
def _no_real_hour_move(monkeypatch):
    """「1時間で急に売れた」の記録(data/hour_move)を読まない。既定は「まだ呼んでいない」。"""
    monkeypatch.setattr(shm, "day_rows", lambda day, base=None: {})


def _horses(counts, unk=None):
    """人気 1.. の順に根拠の数を並べる(馬番 = 人気 + 10)。unk = {人気: [札]}(既定は材料あり)。"""
    return {f"h{i}": {"num": i + 10, "pop": i, "count": c, "unk": (unk or {}).get(i, []), "wait": []}
            for i, c in enumerate(counts, start=1)}


def _row(cond="2回 福島 5日目 サラ系2歳 未勝利 馬齢 12頭", n=12, distance=1200, **extra):
    keys = [f"h{i}" for i in range(1, n + 1)]
    odds = {f"nh{i}": float(i) for i in range(1, n + 1)}
    pred = {"probs_json": json.dumps({k: {"name": f"n{k}", "win": 0.1, "top2": 0.2, "top3": 0.3} for k in keys}),
            "odds_json": json.dumps(odds), "scratched_json": None, "predicted_at": "2026-11-14T07:10:00+09:00"}
    row = {"rid": RID, "date": "2026-11-14", "post_time": "2026-11-14T10:05:00+09:00", "surface": "芝", "distance": distance,
           "meta": {"name": "テスト", "conditions": cond, "head_count": n, "horses": {f"nh{i}": {"num": i} for i in range(1, n + 1)}},
           "res": {"by_name": {}, "done": False}, "a1": (pred, "pre"), "v2": (pred, "pre"),
           "signals": {"info": {f"h{i}": {"num": i, "pop": i} for i in range(1, n + 1)}},
           "fade": {"h2": {"fade": True}},  # 2 番人気に来にくい根拠 1 個
           "race_level": {"by_key": {k: {"guard": "ok"} for k in keys}}}  # 前走の相手の札は計算済み
    row.update(extra)
    row["gauge"] = g.central(row)
    return row


def test_unknown_is_not_buy():
    """「確認できない」(札の材料なし・3勝クラスの当たりが読めない・材料が取れなかった札・版 1 の形の行・見分けの版が古い行)を
    0 個・当たらないと扱うように変えたら落ちる。まだ来ていない札だけの馬を外すように変えても落ちる。"""
    assert _pick(EASY, False, _horses([0, 0, 0])) == []
    assert _pick({**EASY, "class3": None}, True, _horses([0, 0, 0])) == []
    assert _pick(EASY, True, _horses([None, None, None])) == []
    assert _pick(EASY, True, _horses([0, 0, 0], unk={1: ["weak_win"]})) == [12, 13]
    old = {k: {f: v[f] for f in ("num", "pop", "count")} for k, v in _horses([0, 0, 0]).items()}  # 版 1 の形(unk の欄なし)
    assert _pick(EASY, True, old) == []
    assert _pick(EASY, True, _horses([0, 0, 0]), ver=2) == [] and _pick(EASY, True, _horses([0, 0, 0]), ver=None) == []  # 版 2 の見分けの行・欄なし
    waiting = _horses([0, 0, 0])
    waiting["h1"]["wait"] = ["hour_move"]
    assert _pick(EASY, True, waiting) == [11, 12, 13]


def test_only_pop1_3_with_zero_reasons_and_not_hard_race():
    """根拠のある馬・4 番人気以下を札に入れたら、また 3勝クラスや来やすい条件なしのレースに札を出したら落ちる。"""
    assert _pick(EASY, True, _horses([0, 1, 0, 0])) == [11, 13]
    assert _pick({"maiden": False, "small": True, "class3": True}, True, _horses([0, 0, 0])) == []
    assert _pick({"maiden": False, "small": False, "class3": False}, True, _horses([0, 0, 0])) == []


def test_gate_same_as_record(tmp_path):
    """記録に残らないレース(始める日より前・発走前の予想なし・発走の後で行なし)に札を出したら落ちる。"""
    r = _row()
    assert gb.shown(r, NOW, CFG, tmp_path) == [1, 3]
    assert gb.shown(r, NOW, {**CFG, "start": "2026-11-15"}, tmp_path) == []
    assert gb.shown({**r, "a1": (r["a1"][0], "batch"), "v2": None}, NOW, CFG, tmp_path) == []
    assert gb.shown({**r, "post_hoc": True}, NOW, CFG, tmp_path) == []
    assert gb.shown(r, NOW + timedelta(hours=2), CFG, tmp_path) == []  # 発走の後で記録の行が無い


def test_screen_tag_equals_tag_rebuilt_from_record(tmp_path):
    """記録の行の形か決まりの読み方を変えて、画面の札と記録から作り直した札が食い違ったら落ちる(材料なしの札の欄・見分けの版も記録に残る)。
    発走の後に材料が変わっても(人気が入れ替わっても)、札は発走前の最後の行のまま。"""
    g._LAST.clear()
    gb._ROWS.clear()
    r = _row(race_level={"by_key": {"h1": {"guard": "ok"}, "h2": {"guard": "ok"}, "h3": {"guard": "unknown"}}})
    assert g.record(r, r["gauge"], now=NOW, log_dir=tmp_path, switch="2026-11-14") is True
    before = gb.shown(r, NOW, CFG, tmp_path)
    line = json.loads((tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert before == gb.from_record(line, CFG) == [1]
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


def test_material_unknown_per_tag(monkeypatch):
    """5 つの札それぞれで、材料が取れなかった馬を見分け損ねたら、また材料なしにしない物(定義上当たらない・まだ・8 頭未満)を
    材料なしにしたら落ちる(設計 11 章の表)。1時間で急に売れたは、行が無いまま札の部品の線を過ぎた(呼ぶ係が止まった日)・
    札の対象なのに当たりが無い、を材料なしにし損ねたら、線の前の待ちを材料なしにしたら落ちる(12 章、指摘 10・11)。"""
    def unk(r, i=1):
        return r["gauge"]["horse"]["horses"][f"h{i}"]["unk"]

    def wait(r, i=1):
        return r["gauge"]["horse"]["horses"][f"h{i}"]["wait"]

    base = _row()
    assert unk(base) == [] and wait(base) == ["hour_move"]  # 新馬のように前走の材料が無いのは定義上
    assert base["gauge"]["horse"]["horses"]["h5"]["unk"] is None  # 4 番人気以下は見分けない
    # 1時間で急に売れた: 行が無いまま、札の部品が「確認できない」を出す線(config の missing_after_sec)の前と後
    post = datetime.fromisoformat(base["post_time"])
    off = int(shm.load_config()["missing_after_sec"])
    after = shm.central(base, now=post + timedelta(seconds=off + 1))
    before = shm.central(base, now=post + timedelta(seconds=off - 60))
    assert unk(_row(hour_move=after)) == ["hour_move"] and wait(_row(hour_move=after)) == []
    assert unk(_row(hour_move=before)) == [] and wait(_row(hour_move=before)) == ["hour_move"]
    assert unk(_row(n=7, hour_move=after)) == []  # 8 頭未満は線を過ぎても対象外
    # 人気ほど来ない: 札の行が無い / 前走のある馬がいるのに隊列の予想が全頭で無い
    assert unk(_row(fade=None)) == ["fade"]
    assert unk(_row(fade={"h1": {"fade": False, "R": {"R4": False}}})) == ["fade"]
    # 1時間で急に売れた: 結果が失敗 / 8 頭以上なのに 60 分前の値が少ない / 有効でもその馬の値が無い / 8 頭未満は対象外
    monkeypatch.setattr(shm, "day_rows", lambda day, base=None: {RID: (None, {"class": "ok", "invalid_why": "10 分前の発表が無い"})})
    assert unk(_row()) == ["hour_move"]
    monkeypatch.setattr(shm, "day_rows", lambda day, base=None: {RID: (None, {"class": "ok", "invalid_why": "60 分前の値が 8 頭未満"})})
    assert unk(_row()) == ["hour_move"]
    assert unk(_row(n=7)) == [] and _row(n=7)["gauge"]["horse"]["horses"]["h1"]["wait"] == []
    monkeypatch.setattr(shm, "day_rows", lambda day, base=None: {RID: ({"horses": {"1": {}, "3": {}}}, None)})
    assert unk(_row(), 1) == [] and unk(_row(), 2) == ["hour_move"]
    monkeypatch.setattr(shm, "day_rows", lambda day, base=None: {RID: ({"horses": {"1": {"show": True}}}, None)})
    assert unk(_row(hour_move=None), 1) == ["hour_move"]  # 札の対象なのに当たりが無い(部品の例外・行の読み飛ばし)
    monkeypatch.setattr(shm, "day_rows", lambda day, base=None: {})
    # 前走は弱い相手に勝っただけ: 対象のレースなのに札の行が無い / その馬が unknown
    assert unk(_row(race_level=None)) == ["weak_win"]
    assert unk(_row(race_level={"by_key": {"h1": {"guard": "unknown"}}}), 1) == ["weak_win"]
    # 調教が片方だけ: 対象の距離なのに札の行が無い / その馬が unknown / 対象外の距離は見ない
    assert unk(_row(distance=1600)) == ["train_kind"]
    assert unk(_row(distance=1600, train_kind={"by_key": {"h1": {"guard": "unknown"}, "h2": {"guard": "ok"}}}), 2) == []
    assert unk(_row(distance=1600, train_kind={"by_key": {"h1": {"guard": "unknown"}}}), 1) == ["train_kind"]
    # ハンデ増: ハンデ戦なのに札の行が無い / 前走もハンデ戦なのに斤量が無い / 前走がハンデ戦でなければ斤量が無くても見ない
    hcond = "2回 福島 5日目 サラ系3歳以上 1勝クラス ハンデ 12頭"
    assert unk(_row(cond=hcond)) == ["handicap_up"]
    hu = {"by_key": {"h1": {"prev_handicap": True, "w_now": None, "w_prev": 55.0},
                     "h2": {"prev_handicap": False, "w_now": None, "w_prev": None}}}
    assert unk(_row(cond=hcond, handicap_up=hu), 1) == ["handicap_up"] and unk(_row(cond=hcond, handicap_up=hu), 2) == []
