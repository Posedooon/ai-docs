"""地方競馬の予想(phase51)のテスト。合成の DB・合成の HTML を使う。ネットワークにはアクセスしない。"""

import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

from keiba_ai import nar
from keiba_ai import nar_model as nm
from keiba_ai import storage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backfill_nar as bf  # noqa: E402
import build_site  # noqa: E402
import nar_predict as npd  # noqa: E402
import site_nar  # noqa: E402
import train_nar as tn  # noqa: E402

NOW = npd.datetime(2026, 10, 11, 8, 0, tzinfo=npd.JST)
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nar_shutuba_sample.html"


def _row(frame, num, hid, name, age, kg, jid, trainer, odds="12.3", cls="HorseList", extra=""):
    return (f'<tr class="{cls}" id="tr_{num}"><td class="Waku{frame}">{frame}</td><td class="Umaban{frame}">{num}</td>'
            f'<td class="CheckMark"></td><td class="HorseInfo"><div><span class="HorseName">'
            f'<a href="https://db.netkeiba.com/horse/{hid}" title="{name}">{name}</a></span></div></td>'
            f'<td><span class="Age">{age}</span></td><td class="Txt_C">{kg}</td>'
            f'<td class="Jockey"><span class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/{jid}">騎手{num}</a></span>{extra}</td>'
            f'<td class="Trainer"><span class="LabelGray">大井</span><a href="https://db.netkeiba.com/trainer/result/recent/t{num}">{trainer}</a></td>'
            f'<td class="Weight"></td><td class="Popular Txt_R">{odds}</td><td class="Popular Txt_C"><span>{num}</span></td></tr>')


def _html(rows, date_text="2026年10月11日", post="20:10"):
    return (f"<html><head><title>C1 出馬表 | {date_text} 大井1R 地方競馬レース情報 - netkeiba</title></head><body>"
            f'<div class="RaceList_Item02"><div class="RaceName">C1</div><div class="RaceData01">{post}発走 /<span> ダ1200m</span> (右)'
            '<span class="Item04">/ 馬場:−</span></div><div class="RaceData02"><span>9回</span><span>大井</span><span>3日目</span>'
            '<span>サラ系一般 C1</span><span>4頭</span><br><span>本賞金:50.0、17.5万円</span></div></div>'
            '<table class="RaceTable01 ShutubaTable">' + "".join(rows) + "</table></body></html>")


def _four(odds="12.3", scratch_last=False):
    rows = [_row(1, 1, "2022100001", "アア", "牡4", "56.0", "a06c0", "山田太郎", odds),
            _row(2, 2, "2022100002", "イイ", "牝3", "54.0", "05119", "鈴木一", odds),
            _row(3, 3, "2022100003", "ウウ", "セ5", "56.0", "05120", "佐藤二", odds),
            _row(4, 4, "2022100004", "エエ", "牡6", "57.0", "05121", "高橋三", odds,
                 cls="HorseList Cancel" if scratch_last else "HorseList", extra="取消" if scratch_last else "")]
    return _html(rows)


# ---- 出馬表の解析 ----
def test_parse_nar_shutuba_fields():
    p = nar.parse_nar_shutuba(_four(), "202644101101")
    assert p["post_time"] == "20:10" and p["race"]["distance_m"] == 1200 and p["race"]["date"] == "2026-10-11"
    assert "本賞金:50.0" in p["race"]["conditions"]
    e = p["entries"][0]
    assert (e["post_position"], e["horse_number"], e["horse_id"], e["horse_name"]) == (1, 1, "2022100001", "アア")
    assert (e["sex_age"], e["weight_carried"], e["jockey_id"], e["trainer_name"], e["affiliation"]) == ("牡4", 56.0, "a06c0", "山田太郎", "大井")
    assert not any(x["scratched"] for x in p["entries"]) and p["has_chushi"] is False


def test_parse_scratch_and_frames_validated_without_scratched():
    p = nar.parse_nar_shutuba(_four(scratch_last=True), "202644101101")
    assert [x["scratched"] for x in p["entries"]] == [False, False, False, True]
    assert [x["post_position"] for x in p["entries"][:3]] == [1, 2, 3]  # 取消の馬があっても他の馬の枠は消えない


@pytest.mark.skipif(not FIXTURE.exists(), reason="実ページのテストデータが無い")
def test_parse_real_page_fixture():
    """保存した実ページ(私的利用、外部に出さない)。parser の非公開関数の変更で地方が黙って壊れないことを守る(12章 軽微10)。"""
    html = FIXTURE.read_text(encoding="utf-8")
    meta = json.loads((FIXTURE.with_suffix(".json")).read_text(encoding="utf-8"))
    p = nar.parse_nar_shutuba(html, meta["race_id"])
    assert len(p["entries"]) == meta["n"] and p["race"]["distance_m"] == meta["distance_m"]
    assert all(e["horse_id"] and e["jockey_id"] and e["horse_number"] and e["trainer_name"] for e in p["entries"] if not e["scratched"])


def test_input_sha_ignores_odds_and_tracks_numbers():
    a = nar.parse_nar_shutuba(_four(odds="12.3"), "202644101101")
    b = nar.parse_nar_shutuba(_four(odds="99.9"), "202644101101")
    assert npd.input_sha(a["race"], a["entries"]) == npd.input_sha(b["race"], b["entries"])
    b["entries"][0]["horse_number"] = 9
    assert npd.input_sha(a["race"], a["entries"]) != npd.input_sha(b["race"], b["entries"])


# ---- 日付・取得 ----
def test_check_date():
    assert npd.check_date("2026-10-10", "2026-10-11", "2026-10-09")  # 過去
    assert npd.check_date("2026-08-01", "2026-07-01", None)  # 判定の期間
    assert npd.check_date("2026-10-11", "2026-10-11", "2026-10-11")  # DB に結果がある日
    assert npd.check_date("2026-10-11", "2026-10-11", "2026-10-10") is None


def test_live_runner_does_not_pause_in_jra_hours(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "PAUSE_FILE", tmp_path / "p")
    monkeypatch.setattr(bf, "STOP_FILE", tmp_path / "s")
    r = npd.LiveRunner(sqlite3.connect(":memory:"))
    r.jra_days = {bf.datetime.now(bf.JST).strftime("%Y%m%d")}  # 今日が JRA の開催日でも
    r.wait_if_paused()  # 止まらずに戻る(JRA のカレンダーも取らない)
    assert r.fetcher._rate_limiter._min_interval >= 3.0


def test_run_all_without_days_returns_zero(monkeypatch):
    class R:
        def nar_days(self, s, e):
            return []
    assert bf.run_all(R(), "2026-10-02", "2026-10-01") == 0


# ---- 履歴(学習と同じ計算) ----
def _make_db(path, races):
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d, ents in races:
        storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": rid[4:6], "distance_m": 1400, "track_condition": "良",
                                   "conditions": "サラ系一般 C1 本賞金:50.0、17.5万円"})
        for i, (hid, fin, jid) in enumerate(ents, start=1):
            storage.insert_entry(conn, {"race_id": rid, "horse_id": hid, "horse_number": i, "post_position": i, "jockey_id": jid,
                                        "finish_position": fin, "win_odds": 2.0 + i, "popularity": i, "passing_order": f"{i}-{i}",
                                        "weight_carried": 55.0, "sex_age": "牡4", "time": 90.0 + i, "trainer_name": f"t{i}"})
    conn.commit()
    conn.close()


def _days():
    a = [("h1", 1, "j1"), ("h2", 2, "j2"), ("h3", 3, "j3"), ("h4", 4, "j4")]
    b = [("h2", 1, "j2"), ("h1", 2, "j1"), ("h4", 3, "j3"), ("h3", 4, "j4")]
    return [("202544010101", "2025-10-01", a), ("202544010201", "2025-10-02", b), ("202544010301", "2025-10-03", a),
            ("202544010302", "2025-10-03", b)]


def test_build_history_matches_build_dataset(tmp_path):
    db = tmp_path / "n.db"
    _make_db(db, _days())
    rows = nm.build_dataset("2025-10-03", nar_db=db, jra_dbs=())
    target = [r for r in rows if r.date == "2025-10-03"]
    hist, info = nm.build_history("2025-10-03", nar_db=db, jra_dbs=(), db_start="2025-10-01")
    assert info["history_through"] == "2025-10-02" and info["history_races"] == 2  # その日のレースは使わない
    conn = sqlite3.connect(db)
    for r in target:
        ents = [dict(zip(nm.ENTRY_COLS, x)) for x in conn.execute(f"SELECT {','.join(nm.ENTRY_COLS)} FROM entries WHERE race_id=?", (r.race_id,))]
        race = {"race_id": r.race_id, "date": r.date, "track_code": "44", "distance_m": 1400, "track_condition": "良",
                "conditions": "サラ系一般 C1 本賞金:50.0、17.5万円", "race_name": None}
        X = np.array([[f[n] for n in nm.FEATURES] for f in hist.features_for_race(race, ents)])
        assert np.allclose(X, r.X)


def test_build_history_updates_last_day(tmp_path):
    db = tmp_path / "n.db"
    _make_db(db, _days()[:2])
    hist, info = nm.build_history("2025-10-03", nar_db=db, jra_dbs=())
    assert info["history_through"] == "2025-10-02" and len(hist.runs["h1"]) == 2  # 最終日(10-02)も履歴に入る


def test_apply_tau_matches_train_nar():
    class M:
        def win_probabilities(self, X):
            return np.array([0.5, 0.3, 0.2])

    class R:
        X = None
    assert np.allclose(tn.probs_of(M(), [R()], 1.3)[0], nm.apply_tau(np.array([0.5, 0.3, 0.2]), 1.3))
    old = np.power(np.clip(np.array([0.5, 0.3, 0.2]), 1e-12, None), 1.3)
    assert np.allclose(nm.apply_tau(np.array([0.5, 0.3, 0.2]), 1.3), old / old.sum())


# ---- 予想と保存 ----
def _minfo(tmp_path):
    k = len(nm.FEATURES)
    art = nm.NarArtifact(model={"coef": [0.1] * k, "mean": [0.0] * k, "std": [1.0] * k, "feature_names": list(nm.FEATURES), "l2": 0.001},
                         calibration={"tau": 1.1, "method": nm.METHOD_LAMBDA, "lam2": 0.8, "lam3": 0.7},
                         periods={"warmup": ["2025-10-01", "2025-10-31"]}, fitted_at="2026-10-05T00:00:00+09:00")
    path = tmp_path / "m.json"
    nm.save_artifact(art, path)
    return npd.model_info(path, tmp_path / "nofreeze.json", tmp_path / "nojudge.json")


def _predict(tmp_path, html, day="2026-10-11", stale=False):
    db = tmp_path / "n.db"
    if not db.exists():
        _make_db(db, _days())
    hist, hinfo = nm.build_history(day, nar_db=db, jra_dbs=())
    p = nar.parse_nar_shutuba(html, "202644101101")
    return npd.predict_one(p, day, hist, hinfo, _minfo(tmp_path), "codesha", "abc", 0, "2026-10-11T08:00:00+09:00", "s", stale)


def test_predict_one_probabilities(tmp_path):
    row = _predict(tmp_path, _four(scratch_last=True))
    assert row["status"] == "ok" and row["model_status"] == "provisional"
    hs = json.loads(row["horses_json"])
    act = [h for h in hs if not h["scratched"]]
    assert len(act) == 3 and hs[3]["win"] is None  # 取消の馬は確率なし
    assert sum(h["win"] for h in act) == pytest.approx(1.0)
    assert sum(h["top3"] for h in act) == pytest.approx(3.0)  # 3頭立ては全馬 1
    assert all(h["win"] <= h["top2"] + 1e-12 <= h["top3"] + 2e-12 for h in act)
    assert sum(h["top3_max"] for h in act) == 1


def test_predict_one_rejects_missing_and_small(tmp_path):
    two = _html([_row(1, 1, "2022100001", "アア", "牡4", "56.0", "a06c0", "山田"), _row(2, 2, "2022100002", "イイ", "牝3", "54.0", "05119", "鈴木")])
    assert _predict(tmp_path, two)["status"] == "no_entries"
    noid = _four().replace("/horse/2022100002", "/horse/")
    r = _predict(tmp_path, noid)
    assert r["status"] == "failed" and "馬の ID" in r["reason"]
    bad_date = _four().replace("2026年10月11日", "2026年10月12日")
    assert _predict(tmp_path, bad_date)["status"] == "failed"


def test_post_hoc_flag(tmp_path):
    early = _html([_row(i, i, f"20221000{i:02d}", f"馬{i}", "牡4", "56.0", f"0511{i}", f"t{i}") for i in range(1, 5)],
                  date_text="2026年10月10日", post="00:01")
    assert _predict(tmp_path, early, day="2026-10-10")["post_hoc"] == 1  # 発走後に作った予想


def test_save_row_idempotent_and_append_only(tmp_path):
    conn = sqlite3.connect(":memory:")
    npd.ensure_schema(conn)
    row = _predict(tmp_path, _four())
    assert npd.save_row(conn, row) == "inserted"
    assert npd.save_row(conn, dict(row, predicted_at="later")) == "duplicate"  # 同じ入力は増やさない
    changed = dict(row, features_sha256="other", predicted_at="later2")
    assert npd.save_row(conn, changed) == "inserted"
    assert conn.execute("SELECT count(*) FROM nar_predictions").fetchone()[0] == 2  # 古い行は残る
    fail = npd.failed_row("202644101102", "2026-10-11", "x", _minfo(tmp_path), "c", None, None)
    npd.save_row(conn, fail)
    npd.save_row(conn, dict(fail))
    assert conn.execute("SELECT count(*) FROM nar_predictions WHERE status='failed'").fetchone()[0] == 2  # 失敗は記録として残る
    with pytest.raises(sqlite3.IntegrityError):
        npd.save_row(conn, dict(row, race_date=None, features_sha256="z"))  # NOT NULL 違反は黙って飛ばさない


def test_latest_rows_prefers_pre_race_ok(tmp_path, monkeypatch):
    monkeypatch.setattr(npd, "now_iso", lambda: NOW.isoformat(timespec="seconds"))  # 発走(10/11 20:10)の前に固定。実時刻だと発走後扱いになる
    conn = sqlite3.connect(":memory:")
    npd.ensure_schema(conn)
    row = _predict(tmp_path, _four())
    npd.save_row(conn, row)
    npd.save_row(conn, dict(row, features_sha256="b", post_hoc=1))
    npd.save_row(conn, npd.failed_row(row["race_id"], row["race_date"], "x", _minfo(tmp_path), "c", None, None))
    best = npd.latest_rows(conn, row["race_date"])
    assert len(best) == 1 and best[0]["status"] == "ok" and best[0]["post_hoc"] == 0


class _FakeRunner:
    def __init__(self, conn, pages=None):
        self.pages = pages or {}

    def get(self, url, cache):
        return self.pages.get(url, "")

    def nar_days(self, s, e):
        return []


def test_run_no_model_and_no_races(tmp_path, monkeypatch):
    mi = _minfo(tmp_path)
    monkeypatch.setattr(npd, "model_info", lambda: None)
    assert npd.run("2026-10-11", None, True, False, db_path=tmp_path / "x.db", today="2026-10-11", jra_dbs=(), now=NOW)[0] == npd.EXIT_NO_MODEL
    monkeypatch.setattr(npd, "model_info", lambda: mi)
    db = tmp_path / "n.db"
    _make_db(db, _days())
    code, s = npd.run("2026-10-11", None, True, True, db_path=db, runner_factory=_FakeRunner, today="2026-10-11", jra_dbs=(), now=NOW)
    assert code == npd.EXIT_OK and s["note"] == "予想の対象なし"
    assert npd.run("2025-10-02", None, True, True, db_path=db, runner_factory=_FakeRunner, today="2026-10-11", jra_dbs=(), now=NOW)[0] == npd.EXIT_DATE


def test_run_stale_history_stops(tmp_path, monkeypatch):
    mi = _minfo(tmp_path)
    monkeypatch.setattr(npd, "model_info", lambda: mi)
    db = tmp_path / "n.db"
    _make_db(db, _days())

    class R(_FakeRunner):
        def nar_days(self, s, e):
            return ["20251005"]
    code, s = npd.run("2026-10-11", None, True, False, db_path=db, runner_factory=R, today="2026-10-11", jra_dbs=(), now=NOW)
    assert code == npd.EXIT_STALE and s["history_gaps"] == ["2025-10-05"]


def test_run_end_to_end_with_fake_pages(tmp_path, monkeypatch):
    mi = _minfo(tmp_path)
    monkeypatch.setattr(npd, "model_info", lambda: mi)
    monkeypatch.setattr(npd, "history_gaps", lambda runner, conn, day, now=None: [])
    db = tmp_path / "n.db"
    _make_db(db, _days())
    rid = "202644101101"
    pages = {nar.NAR_RACE_LIST_URL.format(date="20261011"): f"<a href='?race_id={rid}'></a><a href='?race_id=202665101101'></a>",
             nar.NAR_SHUTUBA_URL.format(race_id=rid): _four()}
    code, s = npd.run("2026-10-11", None, True, False, db_path=db, runner_factory=lambda c: _FakeRunner(c, pages), today="2026-10-11", jra_dbs=(), now=NOW)
    assert code == npd.EXIT_OK and s["races"] == 1 and s["inserted"] == 1  # 帯広は除く
    code, s = npd.run("2026-10-11", None, True, False, db_path=db, runner_factory=lambda c: _FakeRunner(c, pages), today="2026-10-11", jra_dbs=(), now=NOW)
    assert s["duplicate"] == 1 and s["inserted"] == 0  # 再実行で重複しない
    st = npd.status("2026-10-11", db)
    assert st["races"] == 1 and st["by_status"] == {"ok": 1}


# ---- サイト ----
def _central_db(tmp_path):
    db = tmp_path / "k.db"
    conn = sqlite3.connect(db)
    storage.init_db(conn)
    conn.close()
    return db


def test_site_without_nar_db(tmp_path):
    out = tmp_path / "site"
    stats = build_site.build(_central_db(tmp_path), out, tmp_path, nar_db=None)
    assert (out / "index.html").exists() and "nar_index.html" in (out / "index.html").read_text(encoding="utf-8")
    assert "まだありません" in (out / "nar_index.html").read_text(encoding="utf-8")
    assert stats["nar"] == {"races": 0, "days": 0}
    stats = build_site.build(_central_db(tmp_path), out, tmp_path, nar_db=tmp_path / "missing.db")
    assert "まだありません" in (out / "nar_index.html").read_text(encoding="utf-8")


def test_site_with_nar_predictions(tmp_path, monkeypatch):
    mi = _minfo(tmp_path)
    monkeypatch.setattr(npd, "model_info", lambda: mi)
    monkeypatch.setattr(npd, "history_gaps", lambda runner, conn, day, now=None: [])
    db = tmp_path / "n.db"
    _make_db(db, _days())
    rid = "202644101101"
    pages = {nar.NAR_RACE_LIST_URL.format(date="20261011"): f"?race_id={rid}", nar.NAR_SHUTUBA_URL.format(race_id=rid): _four(scratch_last=True)}
    npd.run("2026-10-11", None, True, False, db_path=db, runner_factory=lambda c: _FakeRunner(c, pages), today="2026-10-11", jra_dbs=(), now=NOW)
    out = tmp_path / "site"
    build_site.build(_central_db(tmp_path), out, tmp_path, nar_db=db)
    race = (out / f"nar_race_{rid}.html").read_text(encoding="utf-8")
    assert "暫定版" in race and "勝率" in race and "3着内率" in race and "取消・除外" in race and "連対率" in race
    assert "大井" in (out / "nar_day_20261011.html").read_text(encoding="utf-8")
    assert "地方の見方" in race and "nar_guide.html" in race
    assert (out / "nar_guide.html").exists()


def test_site_nar_error_does_not_break_central(tmp_path, monkeypatch):
    # phase62 で build_nar に today(キーワード)を足した。意図(地方の例外で中央を止めない)は同じ
    monkeypatch.setattr(site_nar, "build_nar", lambda nar_db, out, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    out = tmp_path / "site"
    stats = build_site.build(_central_db(tmp_path), out, tmp_path, nar_db=None)
    assert (out / "index.html").exists() and "boom" in stats["nar"]["error"]
    assert "作れませんでした" in (out / "nar_index.html").read_text(encoding="utf-8")


def test_history_end_and_partial_today(tmp_path):
    assert npd.history_end("2026-10-12", npd.datetime(2026, 10, 11, 20, 0, tzinfo=npd.JST)) == "2026-10-10"  # 今日のレースは途中
    assert npd.history_end("2026-10-12", npd.datetime(2026, 10, 11, 23, 30, tzinfo=npd.JST)) == "2026-10-11"
    db = tmp_path / "n.db"
    _make_db(db, _days())
    conn = sqlite3.connect(db)
    conn.execute("UPDATE races SET date='2026-10-11' WHERE race_id='202544010302'")
    gaps = npd.history_gaps(_FakeRunner(conn), conn, "2026-10-12", npd.datetime(2026, 10, 11, 20, 0, tzinfo=npd.JST))
    assert gaps == ["2026-10-11(今日のレースが終わっていない)"]  # 途中までの取り込みを「そろった」と数えない

def test_git_state_reads_utf8_paths(monkeypatch):
    """日本語名のファイル(使い方.md)が変更中でも git status を UTF-8 で読んで落ちない(2026-10-26)。"""
    import subprocess as sp

    def fake_run(args, **kw):
        assert kw.get("encoding") == "utf-8" and kw.get("errors") == "replace"
        out = "abc1234\n" if "rev-parse" in args else " M 使い方.md\n"
        return sp.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(npd.subprocess, "run", fake_run)
    assert npd.git_state() == ("abc1234", 1)
