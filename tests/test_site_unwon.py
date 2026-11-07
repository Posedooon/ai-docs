"""phase233 のテスト: 定義(セリの帯・初出走・坂路の帯・札の判定)、坂路の読み込み(版・時点の固定)、札の HTML、記録(発走前だけ・結果なし)、
counts が着順・払戻を読まないこと、look の主が手計算と一致すること。"""

import json
import sqlite3
import sys
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase214_sale_price as s14  # noqa: E402
import phase233_unwon_fade as p233  # noqa: E402
import site_unwon as su  # noqa: E402

JST = timezone(timedelta(hours=9))
TH = {"2024": [100.0, 200.0, 300.0, 400.0]}
EDGES = [-0.96, -0.48]
CFG = {"min_pop": 8, "sale": {"thresholds": TH}, "t1": {"edges": EDGES}, "first": {"from": "2020-01-01"}, "_sha256": "cfgsha"}


def _sale(hid, price, end="2025-07-15", by=2024):
    return s14.Sale(hid, by, end, 1, price, "市場")


def test_definitions():
    assert su.is_maiden("サラ系２歳 未勝利 馬齢", "2歳未勝利", "ダート")
    assert not su.is_maiden("サラ系２歳 未勝利", "2歳新馬", "芝") and not su.is_maiden("障害３歳以上 未勝利", "x", "障害") and not su.is_maiden("1勝クラス", "x", "芝")
    assert su.birth_year("2024104567") == 2024 and su.birth_year("abc") is None and su.birth_year(None) is None
    assert [su.t1_band(z, EDGES) for z in (None, -1.0, -0.96, -0.5, -0.48, -0.47, 2.0)] == ["なし", "速い", "速い", "中", "中", "遅い", "遅い"]
    j = su.judge("low", True, "遅い", 12, 8)
    assert j["n_bad"] == 3 and j["show"] and j["words"] == ["セリ安い", "初出走", "坂路遅い"]
    assert not su.judge("low", True, "遅い", 7, 8)["show"] and not su.judge("high", False, "中", 15, 8)["show"]
    assert su.judge("none", False, "遅い", 8, 8)["words"] == ["坂路遅い"]


def test_sale_tier():
    by = {"a": [_sale("a", 150)], "b": [_sale("b", 250)], "c": [_sale("c", 350)], "d": [_sale("d", 100)], "e": [_sale("e", 150, end="2026-11-08")],
          "f": [_sale("f", 150, by=2025)], "g": [_sale("g", 500, end="2024-07-15"), _sale("g", 150, end="2025-07-15")]}
    d = "2026-11-08"
    assert su.sale_tier("a", d, None, by, TH) == "low" and su.sale_tier("b", d, None, by, TH) == "mid" and su.sale_tier("c", d, None, by, TH) == "high"
    assert su.sale_tier("d", d, None, by, TH) == "low"  # 境と同じ値は下の帯
    assert su.sale_tier("e", d, "日高町", by, TH) == "none"  # その日より前に終わっていない取引は無い扱い
    assert su.sale_tier("f", d, "日高町", by, TH) == "none"  # 境の無い生年(2025)は中立
    assert su.sale_tier("g", d, None, by, TH) == "low"  # 最後の取引
    assert su.sale_tier("zz", d, "米", by, TH) == "foreign" and su.sale_tier("zz", d, "新ひだか町", by, TH) == "none" and su.sale_tier(None, d, None, by, TH) == "none"


def _mk_jv(path):
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, race_name TEXT, conditions TEXT);"
                    "CREATE TABLE entries_jv (race_id TEXT, horse_id TEXT, abnormal TEXT);"
                    "CREATE TABLE horses_jv (horse_id TEXT, origin TEXT);")
    c.executemany("INSERT INTO races VALUES (?,?,?,?,?)", [("202605040101", "2026-10-01", "芝", "x", "未勝利"), ("202605040102", "2026-11-15", "芝", "x", "未勝利"),
                                                           ("201905040101", "2019-12-01", "芝", "x", "未勝利"), ("202605040103", "2026-10-01", "障害", "x", "未勝利")])
    c.executemany("INSERT INTO entries_jv VALUES (?,?,?)", [("202605040101", "A", None), ("202605040101", "B", "取消"), ("202605040102", "C", None),
                                                            ("201905040101", "E", None), ("202605040103", "F", None), ("202605040101", "I", "中止")])
    c.executemany("INSERT INTO horses_jv VALUES (?,?)", [("A", "日高町"), ("Z", "米")])
    c.commit()
    c.close()


def _mk_nk(path):
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, race_name TEXT, conditions TEXT);"
                    "CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL, popularity INTEGER);"
                    "CREATE TABLE horses (horse_id TEXT, origin TEXT);")
    c.executemany("INSERT INTO races VALUES (?,?,?,?,?)", [("202605040104", "2026-10-20", "ダート", "x", "未勝利"), ("202631040104", "2026-10-20", "ダート", "x", "未勝利")])
    c.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?)", [("202605040104", "G", 1, 5, 12.3, 4), ("202605040104", "H", 2, None, None, None), ("202631040104", "J", 1, 3, 2.0, 1)])
    c.commit()
    c.close()


def test_prior_starts(tmp_path):
    _mk_jv(tmp_path / "jv.db")
    _mk_nk(tmp_path / "nk.db")
    conns = su.open_conns(tmp_path / "jv.db", tmp_path / "nk.db", tmp_path / "none.db")
    try:
        got = su.prior_starts(list("ABCEFGHIJ"), "2026-11-08", conns)
        assert got == {"A", "G", "I"}  # 取消 B・後の走 C・2020 より前 E・障害 F・走っていない H・場コード 31 の J は入らない。中止 I は走った
        assert su.horse_origins(["A", "Z", "Q"], conns) == {"A": "日高町", "Z": "米"}
    finally:
        su.close_conns(conns)


def _hc(center, ymd, hhmm, hid, f4):
    f3, f2, l1 = f4 - 130, f4 - 260, 125
    return f"{center}{ymd}{hhmm}{hid}{f4:04d}{130:03d}{f3:04d}{130:03d}{f2:04d}{f2 - l1:03d}{l1:03d}"


def _mk_train(path):
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE training_versions (kind TEXT, center INTEGER, date TEXT, time TEXT, horse_id TEXT, div TEXT, made TEXT, body TEXT, jv_file TEXT, first_fetched_at TEXT, raw_file TEXT);"
                    "CREATE TABLE training_slope (center INTEGER, date TEXT, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL);")
    rows = []
    for i in range(12):
        hid = f"20241000{i:02d}"
        f4 = 520 + (i % 5)  # 52.0〜52.4
        if i == 0:
            f4 = 600  # 遅い
        if i == 1:
            f4 = 480  # 速い
        rows.append(("HC", 0, "2026-11-01", f"{i:02d}30", hid, "1", "20261101", _hc(0, "20261101", f"{i:02d}30", hid, f4), "f1", "2026-11-01T18:00:00+09:00", "r1"))
    # 同じ鍵の新しい版(馬 2 の f4 を遅くする)。前日 23:30 より後に取れた版
    rows.append(("HC", 0, "2026-11-01", "0230", "2024100002", "1", "20261103", _hc(0, "20261101", "0230", "2024100002", 650), "f2", "2026-11-05T08:00:00.123+09:00", "r2"))
    c.executemany("INSERT INTO training_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    # TARGET の表: 11/01 の行(毎日の取得がある日なので使わない)と 10/20 の行(無い日なので使う。馬 0 だけ遅い)
    slope = [(0, "2026-11-01", "0930", "2024100099", 40.0, 12.0)] + [(0, "2026-10-20", f"{i:02d}30", f"20241000{i:02d}", 52.0 + (i % 3) * 0.3, 12.5) for i in range(1, 13)]
    slope.append((0, "2026-10-20", "2030", "2024100000", 70.0, 12.5))
    c.executemany("INSERT INTO training_slope VALUES (?,?,?,?,?,?)", slope)
    c.commit()
    c.close()


def test_load_training_and_t1(tmp_path):
    db = tmp_path / "train.db"
    _mk_train(db)
    recs = su.load_training("2026-10-01", "2026-11-07", db)
    assert "2024100099" not in recs  # 毎日の取得がある日は TARGET の行を使わない
    D = _date(2026, 11, 5)
    slow, fast, mid, med = (su.t1_of(recs[h], D) for h in ("2024100000", "2024100001", "2024100006", "2024100003"))
    assert slow > EDGES[1] and fast <= EDGES[0] and EDGES[0] < mid <= EDGES[1]
    assert med > EDGES[1]  # z = 0 前後(その日の真ん中)でも「最速が速くない」ので遅い(phase231 の境は週の最速の分布の三分位)
    assert su.t1_band(slow, EDGES) == "遅い" and su.t1_band(fast, EDGES) == "速い"
    assert su.t1_of(recs["2024100002"], D) > EDGES[1]  # 最新の版(遅い方)
    # 前日 23:30 までに取れた版だけ → 馬 2 は古い版(その日の真ん中 = z 0)
    recs2 = su.load_training("2026-10-01", "2026-11-07", db, cutoff="2026-11-04T23:30:00+09:00")
    assert su.t1_of(recs2["2024100002"], D) == pytest.approx(0.0) and su.t1_of(recs2["2024100002"], D) < su.t1_of(recs["2024100002"], D)
    # 直前週に坂路が無い日付 → None(10/20 の行は D−7〜D−1 の外)
    assert su.t1_of(recs["2024100003"], _date(2026, 11, 20)) is None
    assert su.t1_of(recs["2024100000"], _date(2026, 10, 25)) > EDGES[1]  # TARGET の行で補った日


def _row(rid="202605050101", date="2026-11-08", src="pre", post_hoc=False, cond="サラ系２歳 未勝利 馬齢", eligible=True):
    names = {"2024100001": "馬A", "2024100002": "馬B", "2024100003": "馬C"}
    probs = {k: {"name": v, "top3": 0.1} for k, v in names.items()}
    odds = {"馬A": 86.4, "馬B": 2.1, "馬C": 41.0}
    pred = {"probs_json": json.dumps(probs, ensure_ascii=False), "odds_json": json.dumps(odds, ensure_ascii=False) if src != "batch" else None,
            "predicted_at": "2026-11-08T09:00:00+09:00", "odds_as_of": "2026-11-08T08:50:00+09:00"}
    return {"rid": rid, "date": date, "eligible": eligible, "surface": "ダート", "meta": {"conditions": cond, "name": "2歳未勝利"},
            "signals": {"src": src, "info": {"2024100001": {"num": 1, "pop": 12}, "2024100002": {"num": 2, "pop": 1}, "2024100003": {"num": 3, "pop": 9}}},
            "a1": (pred, src), "post_time": "2026-11-08T10:05:00+09:00", "post_hoc": post_hoc}


def test_central_tag_and_record(tmp_path):
    conns = {"jv": None, "nk": []}
    sales_by = {"2024100001": [_sale("2024100001", 150)], "2024100002": [_sale("2024100002", 150)]}
    res = su.central(_row(), CFG, conns, train={}, sales_by=sales_by)
    bk = res["by_key"]
    assert bk["2024100001"]["show"] and bk["2024100001"]["words"] == ["セリ安い", "初出走"] and bk["2024100001"]["t1"] == "なし" and bk["2024100001"]["odds"] == 86.4
    assert not bk["2024100002"]["show"] and bk["2024100002"]["n_bad"] == 2  # 1 番人気には出さない
    assert bk["2024100003"]["show"] and bk["2024100003"]["words"] == ["初出走"] and bk["2024100003"]["by"] == 2024
    assert su.central(_row(cond="サラ系２歳 1勝クラス"), CFG, conns, train={}, sales_by=sales_by) is None
    assert su.central(_row(eligible=False), CFG, conns, train={}, sales_by=sales_by) is None
    esc = lambda s: s.replace("'", "&#39;")  # noqa: E731
    html = su.tag_html(bk["2024100001"], esc)
    assert "来にくい人気薄: セリ安い・初出走" in html and "tag warn" in html and su.NOTE[:10] in html
    assert su.tag_html(bk["2024100002"], esc) == "" and su.tag_html(None, esc) == ""
    log = tmp_path / "rec"
    before = datetime(2026, 11, 8, 9, 30, tzinfo=JST)
    assert su.record(_row(), res, before, log) is True
    assert su.record(_row(), res, before + timedelta(minutes=5), log) is False  # 同じ内容は書かない
    assert su.record(_row(), res, datetime(2026, 11, 8, 10, 6, tzinfo=JST), log) is False  # 発走の後
    assert su.record(_row(post_hoc=True), res, before, log) is False
    assert su.record(_row(src="batch"), res, before, log) is False
    lines = (log / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    x = json.loads(lines[0])
    assert x["horses"]["2024100001"]["show"] and x["config_sha"] == "cfgsha" and "finish" not in lines[0] and "payout" not in lines[0]
    rows = su.read_last_rows(log, "2026-11-01", "2026-11-30")
    assert list(rows) == ["202605050101"] and rows["202605050101"]["hash"] == x["hash"]


def _records(log, days):
    """2 日 × 2 レース。各レース 8 以下の 4 頭: 札あり 2(馬番 1・2)・札なし 2(馬番 3・4)、1 番人気 1 頭(馬番 5、来ない 1)。"""
    log.mkdir(parents=True, exist_ok=True)
    for di, d in enumerate(days):
        for r in (1, 2):
            rid = f"2026050{di + 1}01{r:02d}"
            hs = {}
            for num, pop, n_bad, by in ((1, 9, 1, 2024), (2, 12, 2, 2024), (3, 10, 0, 2024), (4, 8, 0, 2024), (5, 1, 1, 2024), (6, 11, 1, 2025)):
                hs[f"{by}10{num:04d}"] = {"num": num, "pop": pop, "odds": 10.0 * num, "by": by, "sale": "low" if n_bad else "high", "first": n_bad >= 2,
                                          "t1_z": None, "t1": "なし", "n_bad": n_bad, "show": pop >= 8 and n_bad >= 1}
            body = {"race_id": rid, "date": d, "post_time": f"{d}T10:00:00+09:00", "predicted_at": f"{d}T09:00:00+09:00", "odds_as_of": None, "src": "auto",
                    "config_sha": "x", "min_pop": 8, "horses": hs, "built_at": f"{d}T09:30:00+09:00", "hash": rid}
            with (log / f"{d[:7]}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(body, ensure_ascii=False) + "\n")


def _mk_main(path, days):
    """払戻: 1 日目は馬番 3 だけ複勝 300 円、2 日目は馬番 1 が 200 円・馬番 4 が 150 円(各レース同じ)。"""
    c = sqlite3.connect(path)
    c.executescript("CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, race_name TEXT, conditions TEXT);"
                    "CREATE TABLE entries (race_id TEXT, horse_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL, popularity INTEGER);"
                    "CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER);")
    for di, d in enumerate(days):
        for r in (1, 2):
            rid = f"2026050{di + 1}01{r:02d}"
            c.execute("INSERT INTO races VALUES (?,?,?,?,?)", (rid, d, "ダート", "2歳未勝利", "サラ系２歳 未勝利"))
            for num in range(1, 7):
                c.execute("INSERT INTO entries VALUES (?,?,?,?,?,?)", (rid, f"h{num}", num, num if num <= 3 else num + 3, 5.0 * num, num))
            pays = [("3", 300)] if di == 0 else [("1", 200), ("4", 150)]
            for comb, yen in pays:
                c.execute("INSERT INTO payouts VALUES (?,?,?,?,?)", (rid, "複勝", comb, yen, 1))
    c.execute("INSERT INTO races VALUES (?,?,?,?,?)", ("202605010103", days[0], "ダート", "2歳未勝利", "サラ系２歳 未勝利"))  # 記録の無い未勝利戦
    c.commit()
    c.close()


def test_counts_and_look_main(tmp_path, monkeypatch):
    days = ("2026-11-08", "2026-11-14")
    log = tmp_path / "unwon_fade"
    _records(log, days)
    _mk_main(tmp_path / "keiba.db", days)
    monkeypatch.setattr(su, "LOG_DIR", log)
    monkeypatch.setattr(su, "NK_DB", tmp_path / "keiba.db")
    monkeypatch.setattr(p233, "LOG", tmp_path / "logs")
    monkeypatch.setattr(p233, "REG_PATH", tmp_path / "logs" / "registration.json")
    monkeypatch.setattr(p233, "COUNTS", tmp_path / "logs" / "counts.json")
    monkeypatch.setattr(p233, "MANIFEST", tmp_path / "logs" / "manifest.json")
    spec = {**p233.SPEC, "n_target": 6}
    monkeypatch.setattr(p233, "SPEC", spec)
    now = lambda: datetime(2026, 12, 3, 10, 0, tzinfo=JST)  # noqa: E731
    cnt = p233.run_counts(now)
    m = cnt["months"]["2026-11"]
    assert m["races"] == 5 and m["with_record"] == 4 and m["missing_share"] == 0.2 and m["main_pool"] == 16 and m["tagged"] == 8 and m["untagged"] == 8
    assert m["by_n_bad"] == {"0": 8, "1": 4, "2": 4, "3": 0} and cnt["tagged_total"] == 8 and cnt["reached_date"] == "2026-11-14"  # 4 → 8 で 6 に届く
    assert (tmp_path / "logs" / "manifest.json").exists()
    # 主の手計算: 札あり 8 頭(800 円)の払戻 = 2 日目の馬番 1 × 2R = 400 円 → 50%。札なし 8 頭 = 1 日目 馬番 3 × 2R 600 + 2 日目 馬番 4 × 2R 300 = 900 円 → 112.5%
    import h113_forward as h113
    monkeypatch.setattr(h113, "MAIN_DB", tmp_path / "keiba.db")
    rows = su.read_last_rows(log, spec["start"], "2026-11-30")
    st = p233.main_stats(rows, spec, n_boot=200, seed=0)
    assert st["n_mark"] == 8 and st["n_ctrl"] == 8 and st["roi_mark"] == pytest.approx(0.5) and st["roi_ctrl"] == pytest.approx(1.125)
    assert st["diff"] == pytest.approx(-0.625) and st["reading"] in ("残す", "今回のデータからは差を確認できない")
    assert p233.reading_of({"diff_q": [-0.3, -0.25, -0.1, -0.05, -0.01]}, spec) == "残す"
    assert p233.reading_of({"diff_q": [0.01, 0.02, 0.1, 0.2, 0.3]}, spec) == "札を外す"
    assert p233.reading_of({"diff_q": [-0.1, -0.05, 0.0, 0.05, 0.1]}, spec) == "今回のデータからは差を確認できない"
    # 2025 年生まれ(馬番 6)は主に入らない
    assert all(h["by"] <= 2024 for r in p233._recs(rows, lambda h: p233.eligible(h, spec), spec) for n in r["marks"] for h in [r["horses"][f"202410{n:04d}"]])
    # 3着内: 札あり = 馬番 1・2(着順 1・2)→ 100%、札なし = 馬番 3(3 着)・4(7 着)→ 50%
    tag = p233._recs(rows, lambda h: p233.eligible(h, spec) and h.get("show"), spec)
    rate, dev = p233.top3_rows(tag, None)
    assert len(rate) == 8 and sum(r[3] for r in rate) == 8 and dev == []


def test_counts_does_not_read_results(tmp_path, monkeypatch):
    """counts は races と記録だけ(entries・payouts が無い DB でも動く)。"""
    days = ("2026-11-08",)
    log = tmp_path / "unwon_fade"
    _records(log, days)
    c = sqlite3.connect(tmp_path / "races_only.db")
    c.executescript("CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, race_name TEXT, conditions TEXT);")
    c.execute("INSERT INTO races VALUES (?,?,?,?,?)", ("202605010101", days[0], "ダート", "2歳未勝利", "サラ系２歳 未勝利"))
    c.commit()
    c.close()
    monkeypatch.setattr(su, "LOG_DIR", log)
    monkeypatch.setattr(su, "NK_DB", tmp_path / "races_only.db")
    monkeypatch.setattr(p233, "REG_PATH", tmp_path / "none.json")
    cnt = p233.run_counts(lambda: datetime(2026, 11, 10, tzinfo=JST), write=False)
    assert cnt["months"]["2026-11"]["tagged"] == 4 and cnt["reached_date"] is None and "着順" not in json.dumps(cnt)
