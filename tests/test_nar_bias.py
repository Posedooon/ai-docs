"""地方の連番・当日の偏りの検証と参考表示(phase52)のテスト。合成の DB を使う。ネットワークにはアクセスしない。"""

import json
import sqlite3
import sys
import time
import zlib
from datetime import datetime
from pathlib import Path

import pytest

from keiba_ai import storage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import horse_aptitude as ha  # noqa: E402
import nar_bias_check as nbc  # noqa: E402
import nar_bias_live as nbl  # noqa: E402
import nar_predict as npd  # noqa: E402
import site_nar  # noqa: E402

JST = npd.JST


def _db(path, races):
    """races = [(race_id, date, surface, conditions, n_runners)]。馬番 i の馬は i 着、オッズ 2+i。"""
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d, surf, conds, n in races:
        storage.insert_race(conn, {"race_id": rid, "date": d, "track_code": rid[4:6], "surface": surf, "distance_m": 1400,
                                   "track_condition": "良", "conditions": conds, "direction": "右"})
        for i in range(1, n + 1):
            storage.insert_entry(conn, {"race_id": rid, "horse_id": f"h{rid}{i}", "horse_number": i, "finish_position": i,
                                        "win_odds": 2.0 + i, "popularity": i})
    conn.commit()
    conn.close()


# ---- 検証 ----
def test_load_refuses_holdout_and_filters(tmp_path):
    db = tmp_path / "n.db"
    _db(db, [("202544010101", "2025-01-01", "ダート", "C1", 8), ("202544010102", "2025-01-01", "芝", "C1", 8),
             ("202565010101", "2025-01-01", None, "ばんえい", 8), ("202544010103", "2025-01-01", "ダート", "2歳新馬", 8),
             ("202544010104", "2025-01-01", "ダート", "C1", 4)])
    with pytest.raises(RuntimeError):
        nbc.load("2026-07-01", db)
    _, races, _, _ = nbc.load("2025-06-30", db)
    assert [r.race_id for r in races] == ["202544010101"]  # 芝・帯広・新馬・5頭未満は外れる


def test_guard_once(tmp_path, monkeypatch):
    monkeypatch.setattr(nbc, "OUT_DIR", tmp_path)
    nbc._guard("dev")
    assert (tmp_path / "dev.started").exists()
    with pytest.raises(RuntimeError):
        nbc._guard("dev")  # 途中で落ちても2回目は止まる


def test_confirm_requires_dev_pass_and_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(nbc, "OUT_DIR", tmp_path)
    (tmp_path / "dev.json").write_text(json.dumps({"verdict": {"N-H6": "超過なし(開発)", "N-H6a": "超過なし(開発)"}}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="開発で通った"):
        nbc.run_confirm(True)
    (tmp_path / "dev.json").write_text(json.dumps({"verdict": {"N-H6": "超過なし(開発)", "N-H6a": "開発で通過(準確認へ)"}}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="--confirmed"):
        nbc.run_confirm(False)


def _dev(tmp_path, h6a_pass=True):
    (tmp_path / "dev.json").write_text(json.dumps({
        "verdict": {"N-H6": "超過なし(開発)", "N-H6a": "開発で通過(準確認へ)" if h6a_pass else "超過なし(開発)"},
        "market": {"lam2": 0.8, "lam3": 0.7, "calib_top3": [0.0, 1.0], "calib_win": [0.0, 1.0]},
        "sensitivity": {"N-H6a": {"past_only(表示の定義)": {"gamma": 0.12, "strong_abs_b": 0.05}}}}), encoding="utf-8")


def test_display_stage_rules(tmp_path):
    assert nbc.display_stage(tmp_path)["stage"] == "summary"  # 何も無い
    _dev(tmp_path, h6a_pass=False)
    s = nbc.display_stage(tmp_path)
    assert s["stage"] == "summary" and "確認できていない" in s["note"] and s["gamma"] == 0.12
    _dev(tmp_path)
    assert nbc.display_stage(tmp_path)["stage"] == "summary"  # 開発で通っただけでは Δ を出さない
    (tmp_path / "confirm.json").write_text(json.dumps({"results": {"N-H6a": {"pass": True}}}), encoding="utf-8")
    assert nbc.display_stage(tmp_path)["stage"] == "full"
    (tmp_path / "confirm.json").write_text(json.dumps({"results": {"N-H6a": {"pass": False}}}), encoding="utf-8")
    assert nbc.display_stage(tmp_path)["stage"] == "hidden"


def test_past_only_does_not_use_future_days(tmp_path):
    db = tmp_path / "n.db"
    rows = [(f"202444{m:02d}{d:02d}{r:02d}", f"2024-{m:02d}-{d:02d}", "ダート", "C1", 8) for m in (1, 2) for d in (1, 2) for r in (1, 2, 3)]
    _db(db, rows)
    mk = {"lam2": 1.0, "lam3": 1.0, "calib_top3": [0.0, 1.0], "calib_win": [0.0, 1.0]}
    _, races, _, _ = nbc.load("2025-06-30", db)
    ha.market(races, fixed=mk)
    a = nbc.past_only(races, ("2024-01-01", "2024-01-31"), warmup_end="2023-12-31")
    conn = sqlite3.connect(db)  # 2月の結果を逆にしても、1月の値は変わらない(過去だけ)
    conn.execute("UPDATE entries SET finish_position = 9 - finish_position WHERE race_id LIKE '20244402%'")
    conn.commit()
    _, races2, _, _ = nbc.load("2025-06-30", db)
    ha.market(races2, fixed=mk)
    assert nbc.past_only(races2, ("2024-01-01", "2024-01-31"), warmup_end="2023-12-31") == a and a["n_races"] > 0


# ---- 参考表示: 取得 ----
def _live_db(tmp_path, post_times):
    db = tmp_path / "n.db"
    conn = sqlite3.connect(db)
    npd.ensure_schema(conn)
    conn.executescript(nbl.SCHEMA)
    for i, pt in enumerate(post_times, start=1):
        rid = f"2026441010{i:02d}"
        conn.execute("INSERT INTO nar_predictions (race_id, race_date, track_code, race_number, post_time, predicted_at, status, post_hoc,"
                     " model_sha256, model_status, code_sha256, features_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (rid, "2026-10-10", "44", i, pt, "2026-10-10T08:00:00+09:00", "ok", 0, "m", "provisional", "c", f"f{i}"))
    conn.commit()
    return conn


class _Runner:
    def __init__(self):
        self.urls = []

    def get(self, url, cache):
        self.urls.append(url)
        return url


def test_fetch_results_rules(tmp_path, monkeypatch):
    conn = _live_db(tmp_path, ["2026-10-10T15:00:00+09:00", "2026-10-10T15:30:00+09:00", "2026-10-10T16:00:00+09:00",
                               "2026-10-10T20:00:00+09:00"])
    status = {"01": "confirmed", "02": "cancelled", "03": "pending"}
    monkeypatch.setattr(nbl, "page_status", lambda html, rid: status[rid[-2:]])
    r = _Runner()
    tg = nbl.targets(conn, "2026-10-10", None)
    nbl.fetch_results(conn, "2026-10-10", tg, r, nbl.Budget("2026-10-10", cache_dir=tmp_path), datetime(2026, 10, 10, 17, 0, tzinfo=JST))
    assert len(r.urls) == 3  # 中止は飛ばして進み、未確定で止まる。発走前(20:00)は取りに行かない
    got = dict(conn.execute("SELECT race_id, status FROM nar_live_results"))
    assert got == {"202644101001": "confirmed", "202644101002": "cancelled"}
    r2 = _Runner()
    nbl.fetch_results(conn, "2026-10-10", tg, r2, nbl.Budget("2026-10-10", cache_dir=tmp_path), datetime(2026, 10, 10, 17, 0, tzinfo=JST))
    assert len(r2.urls) == 1  # 保存済みは取り直さない


FIX = Path(__file__).resolve().parent / "fixtures"


def test_page_status_real_pages():
    """2026-10-11 に実際に取得した結果ページ(テスト専用の fixture)。速報(上位3頭の行だけ)は pending、全頭は confirmed。"""
    sok = (FIX / "nar_result_sokuhou_202646101101.html").read_text(encoding="utf-8")
    full = (FIX / "nar_result_full_202635101101.html").read_text(encoding="utf-8")
    assert nbl.page_status(sok, "202646101101") == "pending"
    assert nbl.page_status(full, "202635101101") == "confirmed"


def _fake_result(monkeypatch, n_rows, conditions):
    """テスト専用の合成: 行数と条件文だけを変えた結果(着順・払戻はそろっている)。"""
    ents = [{"finish_position": i, "horse_number": i} for i in range(1, n_rows + 1)]
    monkeypatch.setattr(nbl.nar, "parse_nar_race_result", lambda html, rid: {"race": {"conditions": conditions}, "entries": ents})
    monkeypatch.setattr(nbl.nar, "is_cancelled_page", lambda html, ents: False)
    monkeypatch.setattr(nbl, "parse_payouts", lambda html, rid: [{"bet_type": "単勝"}, {"bet_type": "複勝"}])


@pytest.mark.parametrize("n_rows, conditions, want", [
    (4, "サラ系一般 C2 8頭", "pending"),     # 3着同着の速報(4行)は全頭ではない
    (8, "サラ系一般 C2 8頭", "confirmed"),
    (3, "サラ系一般 3頭", "confirmed"),      # 頭数3以下はその頭数で足りる
    (8, "サラ系一般 C2", "pending"),         # 「N頭」が読めなければ確定にしない
])
def test_page_status_requires_all_rows(monkeypatch, n_rows, conditions, want):
    _fake_result(monkeypatch, n_rows, conditions)
    assert nbl.page_status("x", "202646101101") == want


def test_fetch_results_partial_after_timeout(tmp_path, monkeypatch):
    conn = _live_db(tmp_path, ["2026-10-10T15:00:00+09:00", "2026-10-10T15:30:00+09:00", "2026-10-10T20:00:00+09:00"])
    status = {"01": "pending", "02": "confirmed"}
    monkeypatch.setattr(nbl, "page_status", lambda html, rid: status[rid[-2:]])
    tg = nbl.targets(conn, "2026-10-10", None)
    b = nbl.Budget("2026-10-10", cache_dir=tmp_path)
    nbl.fetch_results(conn, "2026-10-10", tg, _Runner(), b, datetime(2026, 10, 10, 15, 50, tzinfo=JST))
    assert dict(conn.execute("SELECT race_id, status FROM nar_live_results")) == {}  # 発走から60分以内は待つ
    nbl.fetch_results(conn, "2026-10-10", tg, _Runner(), b, datetime(2026, 10, 10, 16, 5, tzinfo=JST))
    got = dict(conn.execute("SELECT race_id, status FROM nar_live_results"))
    assert got == {"202644101001": "partial", "202644101002": "confirmed"}  # 60分を過ぎたら partial で先へ進む
    r = _Runner()
    nbl.fetch_results(conn, "2026-10-10", tg, r, b, datetime(2026, 10, 10, 16, 20, tzinfo=JST))
    assert r.urls == []  # partial は取り直さない


def test_budget_limit(tmp_path):
    b = nbl.Budget("2026-10-10", limit=2, cache_dir=tmp_path)
    b.take()
    b.take()
    with pytest.raises(RuntimeError):
        b.take()
    assert nbl.Budget("2026-10-10", limit=2, cache_dir=tmp_path).used == 2  # 日をまたがず数え続ける


def test_lock_stale_and_fresh(tmp_path, monkeypatch):
    p = tmp_path / "x.lock"
    p.write_text(json.dumps({"pid": 999999, "at": time.time() - 3 * 3600}), encoding="utf-8")
    monkeypatch.setattr(nbl, "_pid_alive", lambda pid: False)
    assert nbl.acquire_lock(p)  # PID が無く古い lock は取り直す
    assert not nbl.acquire_lock(p)  # 新しい lock があれば取れない


def test_run_guards(tmp_path):
    now = datetime(2026, 10, 10, 17, 0, tzinfo=JST)
    assert nbl.run("2026-10-11", None, now=now)[0] == 11
    assert nbl.run("2026-10-10", None, now=now, stage={"stage": "hidden"})[1]["note"].startswith("表示しない")
    assert nbl.run("2026-10-10", None, now=now, stage={"stage": "summary", "market": None})[0] == 10
    db = tmp_path / "empty.db"
    st = {"stage": "summary", "market": {"lam2": 0.8, "lam3": 0.7, "calib_top3": [0, 1], "calib_win": [0, 1]}}
    assert "予想が無い" in nbl.run("2026-10-10", None, db=db, now=now, stage=st)[1]["note"]


# ---- 参考表示: 計算 ----
def _shutuba(conn, rid, n=8, name="C1"):
    rows = "".join(f'<tr class="HorseList"><td class="Waku{min(i, 8)}">{min(i, 8)}</td><td class="Umaban{min(i, 8)}">{i}</td>'
                   f'<td class="HorseInfo"><span class="HorseName"><a href="https://db.netkeiba.com/horse/20221000{i:02d}">馬{i}</a></span></td>'
                   f'<td><span class="Age">牡4</span></td><td>56.0</td><td class="Jockey"><a href="/jockey/result/recent/0510{i}">j</a></td>'
                   f'<td class="Trainer"><a href="/trainer/result/recent/t{i}">t</a></td></tr>' for i in range(1, n + 1))
    html = (f"<html><head><title>{name} 出馬表 | 2026年10月10日 大井1R</title></head><body><div class='RaceName'>{name}</div>"
            f"<div class='RaceData01'>20:00発走 /<span> ダ1200m</span> (右)</div><div class='RaceData02'><span>{name}</span></div>"
            f"<table class='ShutubaTable'>{rows}</table></body></html>")
    conn.execute("INSERT INTO nar_shutuba VALUES (?,?,?,?)", (rid, "2026-10-10T08:00:00+09:00", rid, zlib.compress(html.encode())))


def _rec(rid, inner_wins: bool):
    nums = list(range(1, 9))
    order = nums if inner_wins else nums[::-1]
    return ha.RaceRec(rid, "2026-10-10", "44", "ダート", 1200, "良",
                      [ha.Runner(f"h{rid}{n}", n, order.index(n) + 1, None, None, None, 5.0) for n in nums])


def test_compute_stages(tmp_path, monkeypatch):
    conn = _live_db(tmp_path, ["2026-10-10T15:00:00+09:00", "2026-10-10T20:00:00+09:00"])
    conn.execute("INSERT INTO nar_live_results VALUES ('202644101001','2026-10-10','x','confirmed','s',?)", (zlib.compress(b"x"),))
    _shutuba(conn, "202644101002")
    monkeypatch.setattr(nbl, "race_rec_from_html", lambda html, rid, day: _rec(rid, inner_wins=True))
    tg = nbl.targets(conn, "2026-10-10", None)
    pb = nbl.tbl.PastBaseline()
    mk = {"lam2": 1.0, "lam3": 1.0, "calib_top3": [0.0, 1.0], "calib_win": [0.0, 1.0]}
    now = datetime(2026, 10, 10, 17, 0, tzinfo=JST)
    s = nbl.compute(conn, "2026-10-10", tg, {"stage": "summary", "market": mk, "gamma": 0.1, "strong_abs_b": 0.01}, pb, now)
    assert len(s) == 1 and s[0]["race_id"] == "202644101002" and s[0]["lean"] == "内" and s[0]["horses"] is None  # 要約だけ
    f = nbl.compute(conn, "2026-10-10", tg, {"stage": "full", "market": mk, "gamma": 0.1, "strong_abs_b": 0.01}, pb, now)
    hs = f[0]["horses"]
    assert hs and hs[0]["side"] == "有利" and hs[0]["delta_pt"] > 0 and hs[-1]["delta_pt"] < 0  # 内が来ていれば内の馬がプラス


def test_compute_excludes_newcomer(tmp_path, monkeypatch):
    conn = _live_db(tmp_path, ["2026-10-10T20:00:00+09:00"])
    _shutuba(conn, "202644101001", name="2歳新馬")
    tg = nbl.targets(conn, "2026-10-10", None)
    out = nbl.compute(conn, "2026-10-10", tg, {"stage": "summary", "market": {"lam2": 1, "lam3": 1, "calib_top3": [0, 1], "calib_win": [0, 1]}},
                      nbl.tbl.PastBaseline(), datetime(2026, 10, 10, 17, 0, tzinfo=JST))
    assert out[0]["excluded"] and "新馬" in out[0]["excluded"]


# ---- サイト ----
def test_bias_section_by_stage():
    base = {"computed_at": "2026-10-10T17:00:00+09:00", "b_day": -0.05, "n_prior": 3, "lean": "内", "strong": 1, "excluded": None}
    s = site_nar.bias_section({**base, "stage": "summary", "horses_json": None})
    # phase161: 文は札「内有利」(ユーザーの要望 10/30)。説明は隠すだけで残す(class ex)
    assert "bb in strong" in s and "内有利" in s and "3R から" in s and "+0.05" not in s and "-0.050" not in s
    assert "class='note ex'>中央では" in s and "確率(勝率・3着内率)には入れていない" in s
    f = site_nar.bias_section({**base, "stage": "full", "horses_json": json.dumps([{"number": 1, "side": "有利", "delta_pt": 1.2}])})
    assert "有利" in f and "+1.2pt" in f
    assert site_nar.bias_section({**base, "stage": "hidden"}) == "" and site_nar.bias_section(None) == ""
