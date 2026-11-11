"""phase268 予想3 の当日の部品(site_yosou3)と、レース詳細の 3 つ目のタブ。合成値だけ(本物の DB・data は触らない)。"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from keiba_ai import storage
from keiba_ai.tracking import record_prediction

import build_site
import h014_training_explore as h14
import site_base
import site_gauge
import site_yosou3 as sy
import yosou3_features as yf

JST = timezone(timedelta(hours=9))
RID = "202605050611"
D = "2026-11-21"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(sy, "_FEAT", {})
    monkeypatch.setattr(sy, "_LAST", {})
    monkeypatch.setattr(sy, "LOG_DIR", tmp_path / "yosou3")
    monkeypatch.setattr(sy, "JV_LOCK", tmp_path / "no.lock")


def _cfg(start="2026-11-14"):
    c = dict(sy.load_config())
    c.update({"start": start, "_sha256": "test"})
    return c


def _feat(n=8):
    horses, nums = {}, {}
    for i in range(1, n + 1):
        hid = f"20220{i:05d}"
        st = yf.static_features(D, "3歳以上1勝クラス", 1600, {"sex_age": "牡4", "w": 56.0}, [], None, None, None, None)
        st["T1"] = float(i - 4)
        horses[hid] = {k: sy._enc(v) for k, v in st.items()}
        nums[str(i)] = hid
    return {"date": D, "guard": None, "horses": horses, "races": {RID: {"dirt": 0, "dist": 1600, "nums": nums}}, "_sha256": "feat"}


def _row(feat, odds_at="2026-11-21T13:50:00+09:00", post="2026-11-21T15:00:00+09:00", src="pre", scratched=None, date=D):
    nums = feat["races"][RID]["nums"]
    probs = {hid: {"name": f"馬{n}", "win": 0.1, "top2": 0.2, "top3": 0.3} for n, hid in nums.items()}
    odds = {f"馬{n}": 1.5 + int(n) for n in nums}
    pred = {"odds_json": json.dumps(odds, ensure_ascii=False), "probs_json": json.dumps(probs, ensure_ascii=False), "odds_as_of": odds_at,
            "scratched_json": json.dumps(scratched or [], ensure_ascii=False), "predicted_at": "2026-11-21T14:30:00+09:00"}
    return {"rid": RID, "date": date, "main_v2": True, "surface": "芝", "post_time": post, "a1": (pred, src), "v2": None, "res": {}, "meta": {}}


# ---- 計算 -------------------------------------------------------------------------------------------
def test_compute_ok_sums_to_three():
    feat = _feat()
    res = sy.compute(_row(feat), cfg=_cfg(), feat=feat)
    assert res["ok"] and len(res["horses"]) == 8 and len(res["marks"]) == 3 and res["age_min"] == 70.0
    assert sum(v["p"] for v in res["horses"].values()) == pytest.approx(3.0, abs=1e-4)
    assert sum(v["p_mkt"] for v in res["horses"].values()) == pytest.approx(3.0, abs=1e-4)
    assert {v["label"] for v in res["horses"].values()} <= {-1, 0, 1}
    assert [v["pop"] for _n, v in sorted(res["horses"].items())] == list(range(1, 9))   # オッズの低い順(馬番 1 が 2.5 倍)
    assert res["marks"][0] == max(res["horses"], key=lambda n: res["horses"][n]["p"])


def test_compute_wait_and_gates():
    feat = _feat()
    assert sy.compute(_row(feat, odds_at="2026-11-21T12:59:00+09:00"), cfg=_cfg(), feat=feat)["wait"]   # 発走の 121 分前は古い
    assert sy.compute(_row(feat, odds_at="2026-11-21T13:00:00+09:00"), cfg=_cfg(), feat=feat)["ok"]     # 120 分前ちょうどは使う
    r = _row(feat)
    r["a1"] = (r["a1"][0], "batch")
    assert sy.compute(r, cfg=_cfg(), feat=feat)["wait"]   # 発走前の予想でなければオッズ待ち
    assert sy.compute(_row(feat), cfg=_cfg(start="2026-11-28"), feat=feat) is None   # 始める日より前
    r = _row(feat)
    r["main_v2"] = False
    assert sy.compute(r, cfg=_cfg(), feat=feat) is None
    r = _row(feat)
    r["surface"] = "障害"
    assert sy.compute(r, cfg=_cfg(), feat=feat) is None
    g = sy.compute(_row(feat), cfg=_cfg(), feat={**feat, "guard": "調教の取得が済んでいない(x)"})
    assert not g["ok"] and not g["wait"] and "調教" in g["why"]
    p = sy.compute(_row(feat), cfg=_cfg(), feat={**feat, "guard": "まだ作っていない(計算の時間の外)", "pending": True})
    assert p["wait"] and not p["ok"]   # 作る前は「オッズ待ち」


def test_compute_without_features_by_day(monkeypatch):
    feat = _feat()
    monkeypatch.setattr(sy, "features_for", lambda D_, cfg=None, now=None, **kw: None)
    before = sy.compute(_row(feat), cfg=_cfg(), now=datetime(2026, 11, 20, 21, 0, tzinfo=JST))   # 前の晩
    assert before["wait"] and before["why"] == sy.load_config()["wait"]
    after = sy.compute(_row(feat), cfg=_cfg(), now=datetime(2026, 11, 23, 9, 0, tzinfo=JST))   # 後の日で材料が無い
    assert not after["wait"] and after["why"] == "材料が無い"


def test_compute_scratched_and_mapping():
    feat = _feat()
    res = sy.compute(_row(feat, scratched=["馬8"]), cfg=_cfg(), feat=feat)
    assert res["ok"] and 8 not in res["horses"] and sum(v["p"] for v in res["horses"].values()) == pytest.approx(3.0, abs=1e-4)
    broken = {**feat, "horses": {k: v for k, v in feat["horses"].items() if not k.endswith("00003")}}
    bad = sy.compute(_row(feat), cfg=_cfg(), feat=broken)
    assert not bad["ok"] and "対応" in bad["why"]


# ---- 記録 -------------------------------------------------------------------------------------------
def test_record_once_and_gates(tmp_path):
    feat = _feat()
    row = _row(feat)
    res = sy.compute(row, cfg=_cfg(), feat=feat)
    now = datetime(2026, 11, 21, 14, 40, tzinfo=JST)
    assert sy.record(row, res, now=now, log_dir=tmp_path)
    assert not sy.record(row, res, now=now + timedelta(minutes=1), log_dir=tmp_path)   # 同じ中身は書かない
    assert not sy.record(row, res, now=datetime(2026, 11, 21, 15, 0, tzinfo=JST), log_dir=tmp_path)   # 発走の後は書かない
    assert not sy.record({**row, "post_hoc": True}, res, now=now, log_dir=tmp_path)
    lines = (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()
    x = json.loads(lines[0])
    assert len(lines) == 1 and set(x["horses"]["1"]) == {"hid", "pop", "odds", "p_mkt", "p", "label"} and "finish" not in json.dumps(x)


def test_records_counts_only(tmp_path):
    import yosou3_records as yr
    feat = _feat()
    row = _row(feat)
    res = sy.compute(row, cfg=_cfg(), feat=feat)
    sy.record(row, res, now=datetime(2026, 11, 21, 14, 40, tzinfo=JST), log_dir=tmp_path)
    (tmp_path / "feat_2026-11-21.json").write_text("{}", encoding="utf-8")
    c = yr.counts(tmp_path)
    assert c["races"] == 1 and c["days"] == 1 and c["horses"] == 8 and c["feat_files"] == 1 and c["age_band"] == {"60-90": 1}
    assert sum(c["labels"].values()) == 8
    from pathlib import Path
    assert "import sqlite3" not in Path(yr.__file__).read_text(encoding="utf-8")   # 記録だけを読む(DB を開かない)


# ---- 日ごとの材料 --------------------------------------------------------------------------------------
def _sources_ok(D_):
    card = {RID: {"conditions": "3歳以上1勝クラス", "dist": 1600, "dirt": 0,
                  "horses": {i: {"hid": f"H{i}", "name": f"馬{i}", "sex_age": "牡4", "w": 56.0} for i in range(1, 6)}}}
    return {"card": card, "hist_rows": [], "train": {}, "sales": {}, "origins": {},
            "levels": {"day_guard": None, "horses": {f"H{i}": {"guard": "ok", "K": 0, "s": None} for i in range(1, 6)}}, "fetch_why": None}


def test_features_for_saves_once(tmp_path):
    cfg = _cfg()
    now = datetime(2026, 11, 21, 6, 0, tzinfo=JST)
    f = sy.features_for(D, cfg, now=now, log_dir=tmp_path, sources=_sources_ok)
    assert f["guard"] is None and len(f["horses"]) == 5 and (tmp_path / f"feat_{D}.json").exists() and f["_sha256"]
    sy._FEAT.clear()
    g = sy.features_for(D, cfg, now=now, log_dir=tmp_path, sources=lambda d: (_ for _ in ()).throw(AssertionError("読み直さない")))
    assert g["_sha256"] == f["_sha256"]
    assert sy.features_for("2026-11-22", cfg, now=now, log_dir=tmp_path, sources=_sources_ok) is None   # 今日でない日は作らない


def test_features_for_guard_and_hours(tmp_path):
    cfg = _cfg()
    bad = lambda d: {**_sources_ok(d), "fetch_why": "毎日の取得が止まっている"}  # noqa: E731
    f = sy.features_for(D, cfg, now=datetime(2026, 11, 21, 6, 0, tzinfo=JST), log_dir=tmp_path, sources=bad)
    assert "調教の取得" in f["guard"] and not (tmp_path / f"feat_{D}.json").exists() and (tmp_path / f"feat_{D}.try").exists()
    sy._FEAT.clear()
    h = sy.features_for(D, cfg, now=datetime(2026, 11, 21, 6, 10, tzinfo=JST), log_dir=tmp_path, sources=_sources_ok)
    assert "まだ作っていない" in h["guard"]   # 失敗の後 30 分は作らない
    sy._FEAT.clear()
    assert "計算の時間の外" in sy.features_for(D, cfg, now=datetime(2026, 11, 21, 4, 0, tzinfo=JST), log_dir=tmp_path, sources=_sources_ok)["guard"]


def test_build_day_guards():
    s = _sources_ok(D)
    assert sy.build_day(D, **{**s, "card": {}})["guard"] == "出馬表が無い"
    assert "前走の相手" in sy.build_day(D, **{**s, "levels": {"day_guard": "前の開催日の結果がそろっていない"}})["guard"]
    ok = sy.build_day(D, **s)
    assert ok["guard"] is None and ok["races"][RID]["nums"]["1"] == "H1" and ok["horses"]["H1"]["lv_k"] == 0.0


def _train_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE training_versions (kind TEXT, center INTEGER, date TEXT, time TEXT, horse_id TEXT, made TEXT, first_fetched_at TEXT, body TEXT)")
    c.execute("CREATE TABLE training_slope (date TEXT, center INTEGER, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL)")
    c.execute("CREATE TABLE training_wood (date TEXT, center INTEGER, course TEXT, direction TEXT, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL)")
    rng = np.random.default_rng(0)
    for d in ("2024-05-20", "2024-05-27"):
        for ce in (0, 1):
            for i in range(12):
                c.execute("INSERT INTO training_slope VALUES (?,?,?,?,?,?)", (d, ce, f"07{i:02d}", f"H{ce}{i}", 52 + rng.normal(), 12.5 + rng.normal() / 3))
    for i in range(12):
        c.execute("INSERT INTO training_wood VALUES (?,?,?,?,?,?,?,?)", ("2024-05-22", 1, "C", "右", f"08{i:02d}", f"H1{i}", 66 + rng.normal(), 11.8 + rng.normal() / 3))
    c.commit()
    c.close()


def test_load_training_day_matches_h014_without_daily_rows(tmp_path):
    db = tmp_path / "t.db"
    _train_db(db)
    a = sy.load_training_day("2024-05-01", "2024-05-31", db)
    b = h14.load_training(db, last="2024-05-31")
    assert a.keys() == b.keys() and all(a[k] == b[k] for k in a)


# ---- レース詳細のタブ -------------------------------------------------------------------------------------
def _pred(race_id, top):
    from keiba_ai.pipeline import RacePrediction
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.recommend import Bet, BetPlan, SkipDecision
    probs = {"h1": 0.1, "h2": 0.1, "h3": 0.1, "h4": 0.1}
    probs[top] = 0.7
    s = sum(probs.values())
    p = RacePrediction(race_id=race_id, horse_scores=[])
    p.finish = compute_finish_probabilities({k: v / s for k, v in probs.items()})
    p.horse_names = {k: f"馬{k}" for k in probs}
    p.plan_a = BetPlan("A", "既定", [Bet("ワイド", (top, "h2" if top != "h2" else "h3"), 0.3)], 0.3, "default")
    p.skip_decision = SkipDecision("買い", [], [], 0.6, "A")
    return p


@pytest.fixture()
def site_db(tmp_path, monkeypatch):
    monkeypatch.setattr(site_gauge, "LOG_DIR", tmp_path / "gauge")
    monkeypatch.setattr(site_base, "MAIN_SWITCH", "2026-10-03")
    path = tmp_path / "k.db"
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    race = {"race_id": "202605040107", "date": "2026-10-03"}
    storage.insert_race(conn, {**race, "race_name": "テスト特別", "surface": "芝", "distance_m": 1400, "head_count": 4,
                               "conditions": "サラ系3歳以上 ３勝クラス 定量"})
    record_prediction(conn, race, _pred("202605040107", "h1"), "a1:general", True, flag="same_day")
    record_prediction(conn, race, _pred("202605040107", "h3"), "v2", False, flag="same_day")
    for num, (h, pos, odds) in enumerate([("h1", 1, 2.0), ("h2", 4, 1.5), ("h3", 2, 9.0), ("h4", 3, 20.0)], start=1):
        storage.insert_entry(conn, {"race_id": "202605040107", "horse_id": h, "horse_name": f"馬{h}", "horse_number": num,
                                    "finish_position": pos, "win_odds": odds})
    conn.commit()
    conn.close()
    return path


def _fixed_res(row):
    hs = {1: ("h1", 0.62, 0.70, 0), 2: ("h2", 0.80, 0.72, 1), 3: ("h3", 0.30, 0.40, -1), 4: ("h4", 0.28, 0.18, 1)}
    return {"rid": row["rid"], "ok": True, "wait": False, "why": None, "config_sha": "x", "src": "a1", "odds_src": "pre",
            "odds_at": "2026-10-03T13:50", "age_min": 70.0, "model_sha": "m", "feat_sha": "f", "marks": [2, 1, 3],
            "horses": {n: {"hid": h, "name": f"馬{h}", "pop": n, "odds": 2.0 + n, "p_mkt": pm, "p": p, "label": lab}
                       for n, (h, p, pm, lab) in hs.items()}}


def test_race_page_third_tab(site_db, tmp_path, monkeypatch):
    monkeypatch.setattr(sy, "compute", lambda row, **kw: _fixed_res(row))
    out = tmp_path / "site"
    build_site.build(site_db, out, tmp_path)
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "予想2(印)" in race and "予想1(前の本命・買い目A)" in race and "show('v2')" in race   # 前の 2 つのタブはそのまま
    assert "data-model-tab='p3'>予想3(人気との差)</button>" in race
    assert race.count("data-model='p3'") == 2   # 上の欄と全頭の一覧
    assert race.index("data-model='v2'") < race.index("data-model='a1'") < race.index("data-model='p3'")
    text = re.sub(r"<[^>]+>", "", race)
    assert "人気より来そう" in text and "人気より来にくい" in text and "人気から 72.0%" in text and "3着内の見込み" in text
    css = sorted(p.name for p in out.glob("style-*.css"))
    assert len(css) == 1   # CSS は足していない(ファイル名は 1 つ)


def test_race_page_without_yosou3_is_unchanged(site_db, tmp_path, monkeypatch):
    monkeypatch.setattr(sy, "compute", lambda row, **kw: None)
    out = tmp_path / "site"
    build_site.build(site_db, out, tmp_path)
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "data-model='p3'" not in race and "予想3" not in race and "aria-label='予想2・予想1'" in race


def test_race_page_wait_message(site_db, tmp_path, monkeypatch):
    monkeypatch.setattr(sy, "compute", lambda row, **kw: {"rid": row["rid"], "ok": False, "wait": True, "why": "オッズ待ち(発走の30分前ごろに出ます)"})
    out = tmp_path / "site"
    build_site.build(site_db, out, tmp_path)
    race = (out / "race_202605040107.html").read_text(encoding="utf-8")
    assert "オッズ待ち(発走の30分前ごろに出ます)" in race and race.count("data-model='p3'") == 2
