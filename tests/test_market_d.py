"""phase131 中央の市場土台モデル D(src/keiba_ai/market_d.py・scripts/market_d_explore.py)のテスト。合成データだけ(実 DB は読まない)。"""
import copy
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402
from hist_recheck import TABLES  # noqa: E402
from jvodds import db as jdb  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

JST = md.JST


def _cfg():
    cfg, _sha = mde.load_config()
    return copy.deepcopy(cfg)


# ---- 節は log q の分位点(v4 の誤りの回帰)--------------------------------------------------------
def _qs(rng, n_races=50, n=10):
    out = []
    for _ in range(n_races):
        q = rng.dirichlet(np.full(n, 0.7))
        q = np.clip(q, 1e-3, None)
        out.append(q / q.sum())
    return out


def test_knots_are_quantiles_of_log_q():
    rng = np.random.default_rng(0)
    qs = _qs(rng)
    lqs = [np.log(q) for q in qs]
    k = md.knots_of(lqs)
    assert np.allclose(k, np.quantile(np.concatenate(lqs), md.KNOT_Q))
    assert (k < 0).all()
    cols = md.market_cols(lqs[0], 10, 1, k)
    assert cols.shape == (10, 4 + 2)
    nonlin = np.vstack([md.market_cols(lq, 10, 0, k) for lq in lqs])[:, 1:4]
    assert (nonlin.std(axis=0) > 0).all()  # 非線形の列が生きている


def test_knots_from_q_are_rejected():
    rng = np.random.default_rng(1)
    qs = _qs(rng)
    with pytest.raises(ValueError):
        md.knots_of(qs)  # q そのもの(正)は拒む
    k_bad = np.quantile(np.concatenate(qs), md.KNOT_Q)  # v4 の誤り: 節が q
    lq = np.log(qs[0])
    assert np.allclose(md.rcs_basis(lq, k_bad)[:, 1:], 0.0)  # 入力が log q だと非線形の列が全部 0 になる(誤りの中身)
    with pytest.raises(ValueError):
        md.market_cols(lq, 10, 0, k_bad)
    with pytest.raises(ValueError):
        md.market_cols(qs[0], 10, 0, md.knots_of([lq]))  # 入力が q なら拒む


def test_rcs_matches_m003():
    import m003_group_compare as m3

    rng = np.random.default_rng(2)
    x = np.log(rng.dirichlet(np.full(12, 0.6)) + 1e-4)
    k = np.quantile(x, md.KNOT_Q)
    assert np.allclose(md.rcs_basis(x, k), m3.rcs_basis(x, k))
    assert np.allclose(md.market_cols(x, 12, 1, k), m3.market_cols(x, 12, 1, k))


# ---- as_of の片側の窓 5 分 ---------------------------------------------------------------------
def _jv_db(path: Path, rows):
    conn = jdb.connect(path)
    for rid, kind, at, num, odds, flag, sold in rows:
        conn.execute("INSERT INTO odds_ts (race_id, data_kind, announced_at, fetched_at, horse_number, win_odds, win_flag, win_pop, "
                     "n_entries, n_runners, win_sold, place_sold, src_file, src_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (rid, kind, at, "2026-10-28T00:00:00+09:00", num, odds, flag, None, 3, 3, sold, None, "x", "y"))
    conn.close()


def _at(hhmm, date="2021-01-05"):
    return md.post_iso(date, hhmm)


def test_as_of_one_sided_window(tmp_path):
    p = tmp_path / "jv.db"
    rows = []
    for rid, times in (("202105010101", ["15:03", "15:12"]), ("202105010102", ["15:05"]), ("202105010103", ["15:08", "15:12"])):
        for t in times:
            for num, o in ((1, 2.0), (2, 4.0), (3, 8.0)):
                rows.append((rid, "1", _at(t), num, o if t != "15:12" else 50.0, "ok", 1000))
    rows += [("202105010104", "4", _at("15:00"), 1, 2.0, "ok", 1000)]  # 確定(区分 4)しか無い
    _jv_db(p, rows)
    conn = jdb.connect_ro(p)
    t10 = md.shift(_at("15:20"), -10)  # 発走 15:20 → T−10 = 15:10、T−15 = 15:05
    got = {rid: md.pick(md.to_snapshot(jdb.as_of(conn, rid, t10)), t10, 5) for rid in
           ("202105010101", "202105010102", "202105010103", "202105010104")}
    conn.close()
    assert got["202105010101"][1] == "stale"  # 15:03 は T−15 より古い。15:12(T−10 の後)は使わない
    assert got["202105010102"][1] == "ok"  # ちょうど T−15 は使う
    s, why = got["202105010103"]
    assert why == "ok" and s.at == _at("15:08") and md.alive_odds(s)[1] == 2.0  # T−10 の後の 50.0 倍は入らない
    assert got["202105010104"][1] == "no_odds"  # 区分 4 は as_of が返さない


def test_load_odds_reasons_and_lock(tmp_path):
    p = tmp_path / "jv.db"
    rows = [("202105010101", "1", _at(t), n, 3.0, "ok", 500) for t in ("14:30", "14:45", "15:09", "15:19") for n in (1, 2, 3, 4)]
    _jv_db(p, rows)
    meta = {"202105010101": {"date": "2021-01-05"}, "202105010102": {"date": "2021-01-05"}}
    posts = {"202105010101": _at("15:20"), "202105010102": None}
    cfg = _cfg()
    odds, info = mde.load_odds(meta, posts, cfg, db_path=p, lock=tmp_path / "jvlink.lock")
    o = odds["202105010101"]
    assert o.main_reason == "ok" and o.main.at == _at("15:09") and o.n_ann == 4 and o.last_at == _at("15:19")
    assert o.star_reason == "few_announcements"  # 中間が 5 回未満は T* の版を欠けにする
    assert odds["202105010102"].main_reason == "no_post_time"  # 表に無い発走予定は T* で埋めない
    assert info["max_announced_at"] == _at("15:19")
    (tmp_path / "jvlink.lock").write_text("x")
    with pytest.raises(SystemExit):
        mde.load_odds(meta, posts, cfg, db_path=p, lock=tmp_path / "jvlink.lock")


# ---- late_start(v6.1)-----------------------------------------------------------------------
def test_late_flags_month_median_plus_3():
    delays = {"a": ("2021-01", 1.0), "b": ("2021-01", 1.0), "c": ("2021-01", 2.0), "d": ("2021-01", 6.0), "e": ("2021-01", 4.5),
              "f": ("2021-02", 10.0), "g": ("2021-02", 10.0)}
    flags, med = md.late_flags(delays, 3.0)
    assert med["2021-01"] == 2.0 and med["2021-02"] == 10.0
    assert flags == {"a": False, "b": False, "c": False, "d": True, "e": False, "f": False, "g": False}  # 2 + 3 = 5 を超える物だけ


def test_post_table_only(tmp_path, monkeypatch):
    table = {"meta": {}, "races": {"202105010101": {"date": "2021-01-05", "post": "10:05", "n": 1, "changed": False, "src": "hist"},
                                   "202105010102": {"date": "2021-01-05", "post": None, "n": 0, "changed": False, "src": "hist"},
                                   "202105010103": {"date": "2021-01-06", "post": "10:35", "n": 1, "changed": False, "src": "hist"}}}
    (tmp_path / "pt.json").write_text(json.dumps(table), encoding="utf-8")
    monkeypatch.setattr(mde, "ROOT", tmp_path)
    monkeypatch.setattr(mde, "committed_clean", lambda p: True)
    cfg = _cfg()
    cfg["time_point"]["post_table"] = "pt.json"
    meta = {"202105010101": {"date": "2021-01-05"}, "202105010102": {"date": "2021-01-05"}, "202105010103": {"date": "2021-01-05"},
            "202105010104": {"date": "2021-01-05"}}
    posts, info = mde.load_post_table(cfg, meta)
    assert posts["202105010101"] == md.post_iso("2021-01-05", "10:05")
    assert posts["202105010102"] is None and posts["202105010103"] is None and posts["202105010104"] is None
    assert info["counts"] == {"ok": 1, "changed_word": 0, "post_null": 1, "date_mismatch": 1, "not_in_table": 1}


# ---- 取消の正規化 -------------------------------------------------------------------------------
def test_scratch_normalization_and_later_scratch_kept():
    snap = md.Snapshot(_at("15:09"), {1: (2.0, "ok"), 2: (None, "scratched_before"), 3: (None, "scratched_after"), 4: (None, "no_vote"),
                                      5: (None, "blank"), 6: (999.9, "cap"), 7: (5.0, "ok"), 8: (0.0, "ok")}, 1000)
    alive = md.alive_odds(snap)
    assert alive == {1: 2.0, 6: 999.9, 7: 5.0}
    assert md.flag_counts(snap) == {"alive": 3, "scratched_before": 1, "scratched_after": 1, "no_odds": 3}
    q = md.market_q(alive, sorted(alive))
    assert abs(q.sum() - 1) < 1e-12 and q[0] > q[2] > q[1]
    # T−10 で生きていて後で取消(確定のオッズが空)の馬 7 は入れたまま、本物の y では着外
    horses = {n: mde.Horse(f"h{n}", n, np.zeros(4), np.zeros(5), None, (None if n == 7 else 3.0), finish=(None if n == 7 else n),
                           has_result=True) for n in (1, 6, 7)}
    horses[1].finish = 1
    b = mde.RaceBase("202105010101", "2021-01-05", "05", "芝", 1, 1600, "左", "", "", horses, {"main": None}, {}, {"main": None})
    o = mde.RaceOdds(3, _at("15:19"), _at("15:10"), snap, "ok", None, None, "no_odds")
    dr, why = mde.assemble(b, o, "main", 3)
    assert why == "ok" and dr.nums == [1, 6, 7]
    y, why = mde.real_y(b, dr)
    assert why == "ok" and y == {"h1": 1, "h6": 6, "h7": md.DNF}
    fin, why = mde.assemble(b, o, "final", 3)
    assert why == "few_alive"  # 確定の版は確定のオッズのある馬だけ(2 頭)


# ---- 読む日付の上限 2024-12-31 ---------------------------------------------------------------------
def test_date_cap(tmp_path):
    md.check_date_cap("2024-12-31")
    for d in ("2025-01-01", "2026-03-01T10:00:00+09:00"):
        with pytest.raises(ValueError):
            md.check_date_cap(d)
    raw = json.loads((ROOT / "config" / "market_d_model.json").read_text(encoding="utf-8"))
    assert raw["periods"]["load"][1] == "2024-12-31" and raw["date_cap"] == md.DATE_CAP
    bad = copy.deepcopy(raw)
    bad["periods"]["valid_b"] = ["2024-01-01", "2025-03-31"]
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        mde.load_config(p)
    conn = sqlite3.connect(":memory:")
    conn.execute(f"CREATE TABLE races ({TABLES['races']})")
    conn.execute("INSERT INTO races (race_id, date, track_code, surface) VALUES ('202606010101', '2026-03-01', '06', '芝')")
    with pytest.raises(ValueError):
        mde.race_meta(conn)  # 取り置き(2026-01〜09)の日付が窓に入っていたら止まる
    snap_rows = [("202412280611", "1", "2025-01-01T10:00:00+09:00", 1, 2.0, "ok", 10)]
    _jv_db(tmp_path / "jv.db", snap_rows)
    with pytest.raises(ValueError):
        mde.load_odds({"202412280611": {"date": "2024-12-28"}}, {"202412280611": None}, _cfg(), db_path=tmp_path / "jv.db",
                      lock=tmp_path / "nolock")


def test_open_window_has_no_payouts_and_counts_has_no_finish(monkeypatch):
    seen = {}

    def fake_load_window(lo, hi, tables):
        seen["tables"], seen["hi"] = tables, hi
        conn = sqlite3.connect(":memory:")
        for t, cols in tables.items():
            conn.execute(f"CREATE TABLE {t} ({cols})")
        return conn

    monkeypatch.setattr(mde.dw, "load_window", fake_load_window)
    monkeypatch.setattr(mde.dw, "describe", lambda conn, lo, hi, tables: {"max_date": None, "race_id_sha256": "x"})
    cfg = _cfg()
    conn, _info = mde.open_window(cfg, with_results=False)
    assert "payouts" not in seen["tables"] and "finish_position" not in seen["tables"]["entries"] and seen["hi"] == "2024-12-31"
    assert conn.execute("SELECT count(*) FROM payouts").fetchone()[0] == 0  # 空の表だけ
    conn, _info = mde.open_window(cfg, with_results=True)
    assert "payouts" not in seen["tables"] and "finish_position" in seen["tables"]["entries"]


# ---- GB・GM・GC の定義 -----------------------------------------------------------------------------
def test_b_day_r_minus_2_and_post_plus_20():
    post = {r: md.post_iso("2021-01-05", f"{9 + r // 2:02d}:{(r % 2) * 30:02d}") for r in range(1, 13)}
    priors = [(r, post[r], 0.1 * r) for r in range(1, 12)]
    cutoff = md.shift(post[8], -10)  # 8R の T−10
    b, n = md.b_day(priors, 8, cutoff)
    use = [0.1 * r for r in range(1, 7) if datetime.fromisoformat(post[r]) + timedelta(minutes=20) <= datetime.fromisoformat(cutoff)]
    assert n == len(use) and abs(b - sum(use) / (len(use) + 2.0)) < 1e-12 and n <= 6  # R ≤ 6 だけ
    # 7R(R−1)と後のレースの値を変えても変わらない
    priors2 = [(r, p, (99.0 if r >= 7 else v)) for r, p, v in priors]
    assert md.b_day(priors2, 8, cutoff) == (b, n)
    late_post = [(r, md.shift(cutoff, -15) if r == 6 else p, v) for r, p, v in priors]  # 予定 + 20 分が T−10 を越える前のレース
    assert md.b_day(late_post, 8, cutoff)[1] == n - 1
    assert md.b_day([], 8, cutoff) == (None, 0)
    g = md.gb_cols(None, [3, 1, 2])
    assert (g[:, 0] == 0).all() and (g[:, 1] == 1).all()
    g = md.gb_cols(0.5, [3, 1, 2])
    assert np.allclose(g[:, 0], 0.5 * np.array([0.5, -0.5, 0.0]))


def test_gm_matches_v4_and_vote_ratio():
    from keiba_ai import nar_v4 as v4

    odds = [2.0, 4.0, 4.0, 10.0, 30.0]
    nums = [3, 2, 1, 4, 5]
    q = md.market_q(dict(zip(nums, odds)), nums)
    keys = [f"h{i}" for i in range(5)]
    row = m2.RaceRow(race_id="r", date="2021-01-05", keys=keys, X=np.zeros((5, 1)), finish={k: i + 1 for i, k in enumerate(keys)},
                     horse_numbers=dict(zip(keys, nums)), win_odds=dict(zip(keys, odds)), conditions=None, race_name=None,
                     no_history_share=0.0, a1_scores=[])
    g = md.gm_cols(q, nums, 0.3)
    assert np.allclose(g[:, :3], v4.g4_cols(row, v4.market_q(row)))
    assert np.allclose(g[:, 3], np.log(q) * 0.3) and (g[:, 4] == 0).all()
    g = md.gm_cols(q, nums, None)
    assert (g[:, 3] == 0).all() and np.allclose(g[:, 4], np.log(q))
    days = ["2021-01-02", "2021-01-03", "2021-01-09", "2021-01-10", "2021-01-16", "2021-01-17"]
    assert md.prev_days(days, "2021-01-16") == ["2021-01-02", "2021-01-03", "2021-01-09", "2021-01-10"]
    assert md.prev_days(days, "2021-01-17") == ["2021-01-03", "2021-01-09", "2021-01-10", "2021-01-16"]  # 同じ日は入れない
    assert md.vote_ratio(300, [100, 200, 300, 0]) == 1.5 and md.vote_ratio(300, []) is None and md.vote_ratio(None, [1]) is None


def test_gc_matches_phase109_and_phase144():
    import phase109_prev_decompose as p109
    import site_fade as sf

    rng = np.random.default_rng(3)
    for _ in range(50):
        ents = [{"horse_id": f"h{i}", "finish_position": (None if rng.random() < 0.1 else int(rng.integers(1, 15))),
                 "final_3f": (None if rng.random() < 0.1 else float(np.round(rng.normal(35, 1), 1)))} for i in range(12)]
        assert md.l3f_ranks(ents) == p109.l3f_ranks(ents)
    for fin in (None, 0, 1, 2, 3, 4, 12, "3", "x"):
        assert md.fin_band(fin) == p109.fin_band(fin)
        for rank in (None, 1, 3, 4, 9):
            assert md.up_good(fin, rank) == sf.up_good(fin, rank)
    assert md.gc_cols([True, False, None]).tolist() == [[1.0, 0.0], [0.0, 0.0], [0.0, 1.0]]


# ---- 特徴は馬の集合に依らない・dry-run は着順を入れない ------------------------------------------------------
def _ent(hid, num, fin, t, f3, odds, pop):
    return {"race_id": None, "horse_id": hid, "post_position": (num + 1) // 2, "horse_number": num, "horse_name": hid, "sex_age": "牡3",
            "weight_carried": 56.0, "jockey_name": f"j{num}", "jockey_id": None, "trainer_name": f"t{num}", "affiliation": None,
            "body_weight": 480, "body_weight_diff": 0, "finish_position": fin, "time": t, "margin": None,
            "passing_order": (f"{num}-{num}" if fin else None), "final_3f": f3, "win_odds": odds, "popularity": pop}


def _window_db():
    """3 日 × 2 レース × 6 頭の窓(races・entries は TABLES の列)。2021-01-06 の 1R は 6 番が T−10 の後に取消(確定オッズ空)。"""
    conn = sqlite3.connect(":memory:")
    conn.execute(f"CREATE TABLE races ({TABLES['races']})")
    conn.execute(f"CREATE TABLE entries ({TABLES['entries']})")
    days = ("2020-12-26", "2021-01-05", "2021-01-06")
    for di, d in enumerate(days):
        for r in (1, 2):
            rid = f"{d[:4]}0501{di + 1:02d}{r:02d}"
            conn.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, direction, track_condition, conditions, race_name, "
                         "head_count) VALUES (?,?,?,?,?,?,?,?,?,?)", (rid, d, "05", "芝", 1600, "左", "良", "3歳以上1勝クラス", "x", 6))
            for n in range(1, 7):
                hid = f"H{r}{n}"
                fin = n if not (di == 2 and r == 1 and n == 6) else None
                odds = float(n * 2) if fin else None
                e = _ent(hid, n, fin, (96.0 + n * 0.2) if fin else None, (35.0 + (7 - n) * 0.1 if n != 2 else 33.0) if fin else None, odds, n)
                cols = TABLES["entries"].replace(" ", "").split(",")
                e["race_id"] = rid
                conn.execute(f"INSERT INTO entries ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [e[c] for c in cols])
    return conn


def test_build_bases_no_finish_in_dry_and_gc():
    conn = _window_db()
    meta = mde.race_meta(conn)
    odds = {}
    scr_race, gc_race = "202105010301", "202105010201"  # 2021-01-06 の 1R(6 番が T−10 の後に取消)、2021-01-05 の 1R
    for rid, m in meta.items():
        post = md.post_iso(m["date"], "10:00" if rid.endswith("01") else "10:30")
        rows = {n: (float(n * 2), "ok") for n in range(1, 7)}
        if rid == scr_race:
            rows[5] = (None, "scratched_before")  # T−10 の時点で取消の印
        snap = md.Snapshot(md.shift(post, -12), rows, 1000)
        odds[rid] = mde.RaceOdds(10, md.shift(post, -1), md.shift(post, -10), snap, "ok", None, None, "no_odds")
    cfg = _cfg()
    bases, info = mde.build_bases(conn, meta, odds, cfg, store_finish=False)
    assert info["bases"] == 4 and all(b.date >= "2021-01-01" for b in bases)
    assert all(not h.has_result and h.finish is None for b in bases for h in b.horses.values())
    b = next(x for x in bases if x.race_id == scr_race)
    assert 6 in b.horses and b.horses[6].final_odds is None  # T−10 で生きていて後で取消の馬も特徴を作る
    assert 5 in b.horses  # 確定の出走馬(確定オッズあり)も入る(確定の版のため)
    b5 = next(x for x in bases if x.race_id == gc_race)  # 前走は 2020-12-26 の 1R
    assert b5.horses[2].up is True  # 前走 2着・上がり 1 位
    assert b5.horses[1].up is False  # 前走 1着・上がり 6 位
    assert b5.horses[4].up is None  # 前走 4着以下
    dr, _ = mde.assemble(b5, odds[b5.race_id], "main", 3)
    with pytest.raises(RuntimeError):
        mde.real_y(b5, dr)  # 着順を読んでいない行で本物の y は作れない
    bases_r, _ = mde.build_bases(_window_db(), meta, odds, cfg, store_finish=True)
    br = next(x for x in bases_r if x.race_id == scr_race)
    dr, _ = mde.assemble(br, odds[br.race_id], "main", 3)
    y, why = mde.real_y(br, dr)
    assert why == "ok" and dr.nums == [1, 2, 3, 4, 6] and y[br.horses[6].key] == md.DNF and y[br.horses[1].key] == 1


def test_features_independent_of_entry_set():
    hist = m2.HorseHistoryV2()
    for di, d in enumerate(("2021-01-02", "2021-01-09", "2021-01-16")):
        race = {"race_id": f"r{di}", "date": d, "track_code": "05", "surface": "芝", "distance_m": 1600, "conditions": "1勝クラス",
                "direction": "左", "track_condition": "良"}
        ents = [_ent(f"H{n}", n, ((n + di) % 6) + 1, 96.0 + n * 0.1, 35.0 - n * 0.1, float(n + 1), n) for n in range(1, 7)]
        hist.update_day([(race, ents, [e["horse_id"] for e in ents])])
    race = {"race_id": "r9", "date": "2021-01-23", "track_code": "05", "surface": "芝", "distance_m": 1600, "conditions": "1勝クラス",
            "direction": "左", "track_condition": "良"}
    full = [_ent(f"H{n}", n, None, None, None, None, None) for n in range(1, 7)]
    sub = [full[i] for i in (0, 2, 5)]
    fa = hist.features_for_race(race, full, [e["horse_id"] for e in full])
    fs = hist.features_for_race(race, sub, [e["horse_id"] for e in sub])
    for e, f in zip(sub, fs):
        g = fa[[x["horse_id"] for x in full].index(e["horse_id"])]
        for name in md.G3_FEATURES + md.G2_FEATURES:
            assert f[name] == g[name], name
    assert any(f["finish_mean5"] != 0.5 for f in fa)  # 履歴が効いている


# ---- dry-run: 帰無で D ≈ 0、陽性の対照、y は乱数だけ -----------------------------------------------------------
def _synthetic_samples(seed=7, sizes=(("2021", 300), ("2023", 150), ("2024", 150)), n=8):
    rng = np.random.default_rng(seed)
    out = []
    for year, m in sizes:
        for i in range(m):
            d = (datetime.fromisoformat(f"{year}-01-02") + timedelta(days=7 * (i // 6))).date().isoformat()
            q = np.clip(rng.dirichlet(np.full(n, 0.9)), 0.004, None)
            q = q / q.sum()
            fig = rng.normal(0, 1, n)
            miss = rng.random(n) < 0.1
            g3 = np.column_stack([np.where(miss, 0, fig), np.where(miss, 0, rng.normal(0, 1, n)), np.where(miss, 0, rng.normal(0, 1, n)),
                                  miss.astype(float)])
            g2 = rng.random((n, 5))
            rid = f"{year}{i:08d}"
            up = [rng.choice([True, False, None]) for _ in range(n)]
            dr = md.DRace(rid, d, list(range(1, n + 1)), [f"{rid}-{j}" for j in range(n)], q, int(rng.random() < 0.5), g3, g2,
                          (None if rng.random() < 0.2 else float(rng.normal(0, 0.1))), float(rng.normal(0, 0.4)), up,
                          f"{d}T10:00:00+09:00", {"surface": "芝", "late": bool(rng.random() < 0.1)})
            out.append(dr)
    return out


def test_dry_core_null_and_positive(monkeypatch):
    def no_real(*a, **k):
        raise AssertionError("dry-run が本物の着順(real_y)を読んだ")

    monkeypatch.setattr(mde, "real_y", no_real)
    cfg = _cfg()
    cfg["fit"]["l2_grid"] = [0.003, 0.03]
    cfg["dry_run"]["seeds_null"] = [11, 12, 13]
    cfg["dry_run"]["positive_control"]["beta"] = 0.6
    main = _synthetic_samples()
    samples = {"main": main, "star": list(main), "final": list(main)}
    core = mde.dry_core(samples, cfg)
    for name, r in core["runs"].items():
        assert r["effect_b_within"], name  # 帰無で valid_b の D が 0 から 2SE 以内
        assert r["null_all_groups_b"]["mean"] < 2 * r["null_all_groups_b"]["se"] + 1e-12  # 全部の群でも正に大きく出ない(漏れなし)
    v = core["verdict"]
    assert v["positive_selected"] and v["positive_coef_ok"], v  # 植えた群が選ばれ、係数が ±50% に戻る
    assert core["positive_control"]["effect_b"]["mean"] > 0
    first = core["pipeline_check_seed0"]
    assert set(first["secondary"]) == {"exclude_late_v61", "t_star_minus_10", "final_odds"}
    assert first["describe_b"]["top3"]["races"] > 0 and "ratio_tails" in first["describe_b"]


def test_simulate_order_is_plackett_luce():
    rng = np.random.default_rng(5)
    q = np.array([0.5, 0.3, 0.2])
    wins = np.zeros(3)
    for _ in range(20000):
        pos = md.simulate_order(np.log(q), rng)
        assert sorted(pos.tolist()) == [1, 2, 3]
        wins[pos == 1] += 1
    assert np.allclose(wins / wins.sum(), q, atol=0.015)


# ---- 守り --------------------------------------------------------------------------------------
def test_quiet_window():
    cfg = _cfg()
    ok = lambda *a: mde.quiet_window(datetime(*a, tzinfo=JST), cfg)[0]  # noqa: E731
    assert ok(2026, 10, 29, 1, 30)  # 木曜の未明(水曜の夜)
    assert ok(2026, 10, 30, 19, 0)  # 金曜の夜
    assert not ok(2026, 10, 29, 12, 0)  # 平日の昼
    assert not ok(2026, 10, 31, 20, 0)  # 土曜の夜
    assert not ok(2026, 11, 2, 1, 0)  # 月曜の未明 = 日曜の夜


def test_guard_run_refuses(tmp_path, monkeypatch):
    cfg, sha = mde.load_config()
    monkeypatch.setattr(mde, "STARTED", tmp_path / "run_started.json")
    monkeypatch.setattr(mde, "OUT", tmp_path / "explore.json")
    (tmp_path / "run_started.json").write_text("{}")
    with pytest.raises(SystemExit):
        mde.guard_run(cfg, sha)  # 始めた印があれば 2 回目は止まる
    (tmp_path / "run_started.json").unlink()
    monkeypatch.setattr(mde, "git_state", lambda: ("abc", True))
    with pytest.raises(SystemExit):
        mde.guard_run(cfg, sha)  # 未コミットの変更


def test_config_matches_code():
    cfg, sha = mde.load_config()
    assert tuple(cfg["groups_order"]) == md.GROUPS and len(sha) == 64
    assert cfg["fit"]["stage_weights"] == [1.0, 0.5, 0.25] and cfg["fit"]["l2_grid"] == [0.001, 0.003, 0.01, 0.03, 0.1]
    assert cfg["selection"]["keep_if_ci95_lower_above"] == 0.0 and cfg["missing_max_share"] == 0.2
    assert cfg["time_point"]["main"]["window_min"] == 5 and cfg["time_point"]["late"]["margin_min"] == 3
    d = cfg["dry_run"]
    assert len(d["seeds_null"]) == 10 and {k: d["positive_control"][k] for k in ("group", "feature", "beta")} == \
        {"group": "G3", "feature": "fig_last", "beta": 0.6}
    assert d["positive_control_small"] == {**d["positive_control_small"], "beta": 0.3, "gating": False}
    assert sum(md.GROUP_WIDTH[g] for g in md.GROUPS) + 6 == len(md.column_names(md.GROUPS))
