"""phase282 当日の中央の出馬表(朝の予想の記録 + jra_live の meta、設計 reports/phase282_today_card_design.md 6 章)のテスト 5 本。"""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

import site_handicap as sh
import site_race_level as srl
import site_three_views as stv
import site_today_card as stc
import site_yosou3 as sy
from keiba_ai import storage

ROOT = Path(__file__).resolve().parents[1]
JST = stc.JST
D = "2026-11-21"
R1, R2, R3 = "202605050101", "202605050102", "202605050103"
COND = "3歳以上1勝クラス"


def _cfg(name):
    cfg = json.loads((ROOT / "config" / name).read_text(encoding="utf-8"))
    cfg["_sha256"] = "test"
    return cfg


def _clear_all():
    for m in (stc._CARD, srl._LEVELS, sy._FEAT, stv._FEAT):
        m.clear()


@pytest.fixture(autouse=True)
def _clear(tmp_path, monkeypatch):
    _clear_all()
    monkeypatch.setattr(sy, "JV_LOCK", tmp_path / "no.lock")
    monkeypatch.setattr(stv, "JV_LOCK", tmp_path / "no.lock")
    yield
    _clear_all()


def _horse(num, name, w=56.0):
    return {"name": name, "num": num, "sex_age": "牡4", "weight": w}


def _world(tmp_path, monkeypatch, races, preds, db_rows=()):
    """races: {rid: (芝ダ, 条件, [馬]) か壊れた meta の文字}、preds: {rid: {hid: 名前}}(朝の予想の記録)。db_rows: keiba.db に入れる行。"""
    live = tmp_path / "live"
    (live / "meta").mkdir(parents=True)
    (live / f"races_{D}.json").write_text(json.dumps(list(races)), encoding="utf-8")
    for rid, x in races.items():
        p = live / "meta" / f"{rid}.json"
        if isinstance(x, str):
            p.write_text(x, encoding="utf-8")
            continue
        sf, cond, horses = x
        race = {"surface": sf, "distance_m": 1600, "direction": "左", "conditions": cond, "date": D, "head_count": len(horses)}
        p.write_text(json.dumps({"race_id": rid, "race": race, "horses": horses}, ensure_ascii=False), encoding="utf-8")
    nk = tmp_path / "keiba.db"
    c = sqlite3.connect(nk)
    storage.init_db(c)
    for rid, hp in preds.items():
        c.execute("INSERT INTO predictions (race_id, race_date, predicted_at, model_kind, is_primary, probs_json, pre_race_flag) "
                  "VALUES (?, ?, '2026-11-21T07:30:00+09:00', 'a1', 1, ?, 'pre')",
                  (rid, D, json.dumps({h: {"name": n} for h, n in hp.items()}, ensure_ascii=False)))
    for sql, args in db_rows:
        c.execute(sql, args)
    c.commit()
    c.close()
    monkeypatch.setattr(stc, "LIVE_DIR", live)
    monkeypatch.setattr(stc, "CARD_DIR", tmp_path / "card")
    monkeypatch.setattr(stc, "NK_DB", nk)
    return nk


def test_saved_card_feeds_levels_and_feat(tmp_path, monkeypatch):
    """出馬表の元を keiba.db の当日の行に戻す(0 頭)か、保存した card を読まない(sha がずれる)と落ちる: 当日の行が DB に無い朝に、
    card が保存され、levels と feat の馬が card の平地の hid と同じで、同じ card_sha を持つ。"""
    _world(tmp_path, monkeypatch,
           {R1: ("芝", COND, [_horse(1, "アイ"), _horse(2, "ビー")]), R2: ("障害", "障害3歳以上未勝利", [_horse(1, "シー")])},
           {R1: {"h1": "アイ", "h2": "ビー"}, R2: {"h3": "シー"}})
    now = datetime(2026, 11, 21, 7, 50, tzinfo=JST)
    c = stc.card(D, now=now)
    assert c["saved"] and (tmp_path / "card" / f"card_{D}.json").exists()
    flat = {"h1", "h2"}
    monkeypatch.setattr(srl, "fetch_rows", lambda *a, **k: {"jv": [], "nk": [("X", "2026-11-16", "zz", 1, 1, 2.0)], "open_sec": {}})
    lv = srl.levels_for(D, _cfg("race_level.json"), now=now, log_dir=tmp_path / "lv", lock=tmp_path / "no.lock")
    assert lv["day_guard"] is None and set(lv["horses"]) == flat and lv["card_sha"] == c["_sha256"]
    rest = {"hist_rows": [], "train": {}, "sales": {}, "origins": {}, "levels": lv, "fetch_why": None}
    f = sy.features_for(D, _cfg("yosou3.json"), now=now, log_dir=tmp_path / "y3", sources=lambda d: {**sy.card_sources(d), **rest})
    assert f["guard"] is None and set(f["horses"]) == flat and f["card_sha"] == c["_sha256"]
    tv = stv.card_sources(D)
    assert {h for r in tv["card"].values() for h in r["horses"].values()} == flat and tv["card_sha"] == c["_sha256"]


def test_waits_before_9_then_saves_partial(tmp_path, monkeypatch):
    """9:00 の締め切りの規則か、壊れた meta の例外の守りを外すと落ちる: 予想の記録の無いレースと meta の壊れたレースがあると、
    9:00 の前は card・levels・feat を保存せず .try も書かず、9:00 を過ぎるとその 2 レースを missing に入れて保存する。"""
    _world(tmp_path, monkeypatch,
           {R1: ("芝", COND, [_horse(1, "アイ")]), R2: ("芝", COND, [_horse(1, "ビー")]), R3: '{"race_id": "2026050501'},
           {R1: {"h1": "アイ"}, R3: {"h3": "シー"}})
    before = datetime(2026, 11, 21, 8, 59, tzinfo=JST)
    assert stc.card(D, now=before)["saved"] is False
    lv = srl.levels_for(D, _cfg("race_level.json"), now=before, log_dir=tmp_path / "lv", lock=tmp_path / "no.lock")
    f = sy.features_for(D, _cfg("yosou3.json"), now=before, log_dir=tmp_path / "y3")
    g = stv.features_for(D, now=before, log_dir=tmp_path / "tv")
    assert "当日の出馬表がそろっていない" in lv["day_guard"] and f["pending"] and g["pending"]
    assert not [p for d in ("card", "lv", "y3", "tv") for p in (tmp_path / d).rglob("*") if p.is_file()]
    _clear_all()  # 次の作り直し(別の process)
    c = stc.card(D, now=datetime(2026, 11, 21, 9, 1, tzinfo=JST))
    assert c["saved"] and set(c["races"]) == {R1} and c["missing"] == [R2, R3]


def test_card_ignores_partial_results_in_db(tmp_path, monkeypatch):
    """当日の出馬表を keiba.db の当日の races・entries から読むと落ちる: 1R の結果だけが DB に入っていても、card は 2 レースとも
    予想の記録と meta から作る(斤量も meta の値)。"""
    rows = [("INSERT INTO races (race_id, date, surface, distance_m, conditions, head_count) VALUES (?, ?, '芝', 1600, ?, 1)", (R1, D, COND)),
            ("INSERT INTO entries (race_id, horse_id, horse_number, horse_name, sex_age, weight_carried, finish_position, win_odds) "
             "VALUES (?, 'h1', 1, 'アイ', '牡4', 57.0, 1, 2.0)", (R1,))]
    _world(tmp_path, monkeypatch, {R1: ("芝", COND, [_horse(1, "アイ", 56.0)]), R2: ("芝", COND, [_horse(1, "ビー")])},
           {R1: {"h1": "アイ"}, R2: {"h2": "ビー"}}, rows)
    c = stc.card(D, now=datetime(2026, 11, 21, 12, 0, tzinfo=JST))
    assert c["complete"] and set(c["races"]) == {R1, R2} and c["races"][R1]["horses"]["1"]["w"] == 56.0


def test_name_match_is_one_to_one(tmp_path, monkeypatch):
    """名前の合わせを緩めると落ちる: NFKC と空白の除去で 1 対 1 に合う馬だけ hid。予想の記録か meta のどちらかで名前が重なる馬と、
    合わない馬は hid なしで、他の馬の hid を付けない。"""
    horses = [_horse(1, "ｱ　ｲ"), _horse(2, "ビー"), _horse(3, "シー"), _horse(4, "ディー"), _horse(5, "ディー")]
    _world(tmp_path, monkeypatch, {R1: ("芝", COND, horses)}, {R1: {"h1": "アイ", "h2": "ビー", "h2b": "ビー", "h4": "ディー"}})
    c = stc.card(D, now=datetime(2026, 11, 21, 7, 50, tzinfo=JST))
    assert {n: h["hid"] for n, h in c["races"][R1]["horses"].items()} == {"1": "h1", "2": None, "3": None, "4": None, "5": None}
    assert c["counts"]["no_hid"] == 4


def test_handicap_weight_from_card(tmp_path, monkeypatch):
    """当日の斤量を keiba.db だけから読むと落ちる: ハンデ戦で、当日の斤量が card から入り、前走(ハンデ戦)より重い 1 番人気に札。"""
    rows = [("INSERT INTO races (race_id, date, surface, distance_m, conditions) VALUES ('202605040811', '2026-10-25', '芝', 1600, ?)",
             ("3歳以上2勝クラス ハンデ",)),
            ("INSERT INTO entries (race_id, horse_id, horse_number, horse_name, weight_carried, finish_position, win_odds) "
             "VALUES ('202605040811', 'h1', 3, 'アイ', 55.0, 2, 3.1)", ())]
    cond = "3歳以上2勝クラス ハンデ"
    nk = _world(tmp_path, monkeypatch, {R1: ("芝", cond, [_horse(1, "アイ", 57.0), _horse(2, "ビー", 54.0)])},
                {R1: {"h1": "アイ", "h2": "ビー"}}, rows)
    row = {"rid": R1, "date": D, "surface": "芝", "meta": {"conditions": cond}, "a1": None,
           "signals": {"info": {"h1": {"pop": 1, "num": 1}, "h2": {"pop": 5, "num": 2}}, "src": "pre"}}
    cfg = {"enabled": True, "min_pop": 1, "max_pop": 3, "max_days": 365, "label": "ハンデ +{d}kg", "note": "", "_sha256": "t"}
    conn = sqlite3.connect(nk)
    try:
        res = sh.central(row, cfg, conns={"jv": None, "nk": [conn]}, now=datetime(2026, 11, 21, 8, 0, tzinfo=JST))
    finally:
        conn.close()
    h1 = res["by_key"]["h1"]
    assert (h1["w_now"], h1["w_prev"], h1["show"]) == (57.0, 55.0, True)
