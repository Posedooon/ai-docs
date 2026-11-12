"""phase272 印の重なりの記録の突き合わせ(scripts/signal_join.py・signal_join_db.py)のテスト。設計 5 章 4・6.1 の 5 本だけ。

記録(data/signals)・結果の DB・台帳・登録・freeze は一時フォルダの作り物(本物の記録・DB・台帳は読まない)。道具の設定は本物を写して使う。
"""

import json
import shutil
import sqlite3

import pytest

import signal_join as sj

M, P = sj.MINUS, sj.PLUS
T_RUN = "2027-04-02"


def sig(code: str, sign: str, family: str | None = None) -> dict:
    return {"code": code, "label": code, "sign": sign, "family": family}


def rec(kind: str, rid: str, d: str, horses: list[dict]) -> dict:
    """記録の 1 行(horses = [{num, pop, grp, signals}])。"""
    return {"kind": kind, "race_id": rid, "date": d, "post_time": f"{d}T15:00:00+09:00", "predicted_at": None, "built_at": f"{d}T14:00:00+09:00",
            "hash": f"h-{rid}", "horses": {str(h["num"]): {"num": h["num"], "pop": h.get("pop"), "grp": h.get("grp"), "prev4": None, "top3": 0.5,
                                                         "signals": h.get("signals", [])} for h in horses}}


def res_of(rows: list[tuple]) -> dict:
    """[(馬番, 着順, 単勝オッズ, 単勝の払戻, 複勝の払戻)] → signal_join_db.results の 1 レースの形。"""
    fin = {n: (f, o) for n, f, o, _w, _p in rows}
    pay = {}
    for n, _f, _o, w, p in rows:
        if w:
            pay[("単勝", n)] = w
        if p:
            pay[("複勝", n)] = p
    return {"fin": fin, "pay": pay}


def cfg():
    return sj.load_cfg(sj.Paths())


def make_db(path, races: list[tuple], entries: list[tuple], payouts: list[tuple]) -> None:
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE races (race_id TEXT, date TEXT, surface TEXT, conditions TEXT, race_name TEXT);
                       CREATE TABLE entries (race_id TEXT, horse_number INTEGER, finish_position INTEGER, win_odds REAL);
                       CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER);""")
    c.executemany("INSERT INTO races VALUES (?, ?, ?, ?, ?)", races)
    c.executemany("INSERT INTO entries VALUES (?, ?, ?, ?)", entries)
    c.executemany("INSERT INTO payouts VALUES (?, ?, ?, ?)", payouts)
    c.commit()
    c.close()


@pytest.fixture
def world(tmp_path):
    """一時フォルダの root: 道具・設定の写しと登録、窓の 6 か月の記録(11 月に中央 15・地方 15 レース)、結果の DB、part a の前提のファイル。"""
    for rel in sj.TOOL_FILES + (sj.CFG_REL,):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sj.ROOT / rel, tmp_path / rel)
    paths = sj.Paths(tmp_path)
    paths.logs.mkdir(parents=True)
    paths.reg.write_text(json.dumps(sj.registration_dict(paths, "test", "2026-11-12T00:00:00+09:00")), encoding="utf-8")
    paths.signals.mkdir(parents=True)
    lines, dbs = [], {"jra": ([], [], []), "nar": ([], [], [])}
    for i in range(15):
        d = f"2026-11-{1 + i // 5:02d}"
        for kind, rid in (("jra", f"20260501{i:04d}"), ("nar", f"20263011{i:04d}")):
            hs = [{"num": n, "pop": n, "grp": "前" if n <= 2 else "後",
                   "signals": [sig("P34", M)] if (kind == "jra" and n == 1) else ([sig("H044", M)] if n == 1 else [])} for n in range(1, 7)]
            lines.append(rec(kind, rid, d, hs))
            races, ents, pays = dbs[kind]
            races.append((rid, d, "ダート", "3歳以上1勝クラス", "一般"))
            ents += [(rid, n, n, float(n * 2)) for n in range(1, 7)]
            pays += [(rid, "単勝", "1", 200)] + [(rid, "複勝", str(n), 110 * n) for n in (1, 2, 3)]
    for m in sj.months(cfg()["window"]):
        body = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines if x["date"][:7] == m)
        (paths.signals / f"{m}.jsonl").write_text(body, encoding="utf-8")
    for kind, (races, ents, pays) in dbs.items():
        make_db(tmp_path / sj.sdb.DBS[kind], races, ents, pays)
    for rel in sj.PART_FILES["a"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("{}", encoding="utf-8")
    return paths


def ready(paths, monkeypatch) -> tuple[str, list]:
    """freeze を作り、台帳に part a の正しい開始の行を置き、順番の表の前提を通し、結果の値を読む関数を見張る。"""
    from datetime import date
    sj.freeze(paths, today=date.fromisoformat("2027-04-01"))
    good = f"| 2027-04-02 | {sj.MARK.format(part='a')}(freeze {sj.sha_file(paths.freeze)[:12]}) |\n"
    paths.ledger.write_text(good, encoding="utf-8")
    monkeypatch.setattr(sj, "table_problems", lambda p, part, t: [])
    calls = []
    real = sj.sdb.results

    def spy(root, market, rids):
        assert (paths.logs / "join_a.started.json").is_file()  # 成績の値を読む直前に開始のファイルがある
        calls.append(market)
        return real(root, market, rids)

    monkeypatch.setattr(sj.sdb, "results", spy)
    return good, calls


def _run(paths, part="a"):
    from datetime import date
    return sj.run(part, paths, today=date.fromisoformat(T_RUN))


# ---- テスト ------------------------------------------------------------------------------------------
def test_parts_hold_only_their_signals_and_d_counts_family_once():
    """印の part の振り分けか印の数え方を変えて、前走逃げ勝ちの系統・予想で前が a・c の表に、偏りが a・b の表に出る、または同じ系統を 2 つに数えたら落ちる。"""
    every = [sig("P34", M), sig("H075", P), sig("P78:x", P), sig("P78:y", M), sig("H066:z", P), sig("H066:w", M), sig("H003", M, "前の買いかぶり"),
             sig("H069", M, "前の買いかぶり"), sig("H006", P), sig("H006", M), sig("H044", M), sig("H044", P), sig("H070", M, "前の買いかぶり")]
    hs = {mk: sj.horse_rows(rec(mk, "202605010101", "2026-11-01", [{"num": 1, "pop": 1, "grp": "前", "signals": every}])) for mk in ("jra", "nar")}
    keys = {p: {(r.market, r.kind, r.key) for r in sj.rows_for(p, hs)} for p in sj.PARTS}
    front = {("jra", "fam", "H003"), ("jra", "fam", "H069"), ("nar", "fam", "H070"), ("jra", "grp", "前"), ("nar", "grp", "前")}
    bias = {("jra", "fam", "H006")}
    assert not keys["a"] & (front | bias) and not keys["c"] & front and not keys["b"] & bias
    assert keys["b"] == front and keys["c"] == bias and {("nar", "fam", "H044")} < keys["a"]
    assert {r.name for r in sj.rows_for("a", hs) if r.key == "H044"} == {"H044 −", "H044 +"}  # + が出たら別の行(D4)
    h = sj.horse_rows(rec("jra", "r", "2026-11-01", [{"num": 1, "pop": 1, "signals": [sig("H003", M, "前の買いかぶり"), sig("H069", M, "前の買いかぶり"),
                                                                                        sig("P34", M), sig("H006", P)]}]))[0]
    rows = {r.key: r for r in sj.rows_for("d", {"jra": [h]}) if r.market == "jra"}
    assert (h["plus"], h["minus"]) == (1, 2) and sj.is_sig(rows["−2+"], h) and not sj.is_sig(rows["−1"], h) and sj.is_sig(rows["+1+"], h)


def test_run_stops_before_reading_values(world, monkeypatch):
    """run の前の守り(出力・開始のファイル・登録の sha・開始の行の sha・順番の表・道具の定数の前提(a・d・m)・結果の欠け 1%)を外すか、
    開始のファイルを値の後に書くように変えたら落ちる。"""
    paths = world
    good, calls = ready(paths, monkeypatch)

    def stops(part="a", started_before=False):
        with pytest.raises(SystemExit):
            _run(paths, part)
        assert not calls and (paths.logs / f"join_{part}.started.json").is_file() == started_before

    paths.ledger.write_text(good.replace(sj.sha_file(paths.freeze)[:12], "0" * 12), encoding="utf-8")
    stops()
    paths.ledger.write_text(good, encoding="utf-8")
    monkeypatch.setattr(sj, "table_problems", lambda p, part, t: ["done:stage_b"])
    stops()
    monkeypatch.setattr(sj, "table_problems", lambda p, part, t: [])
    (paths.root / sj.PART_FILES["a"][0]).unlink()  # 道具の定数の前提(段 B の出力)
    stops()
    (paths.root / sj.PART_FILES["a"][0]).write_text("{}", encoding="utf-8")
    for part in ("d", "m"):  # 順番の表が通っても、道具の定数(先の part の出力・H113・phase233 の look)で止まる
        paths.ledger.write_text(good + good.replace("join a", f"join {part}"), encoding="utf-8")
        stops(part)
    paths.ledger.write_text(good, encoding="utf-8")
    raw = paths.cfg.read_bytes()
    paths.cfg.write_bytes(raw + b" ")
    stops()
    paths.cfg.write_bytes(raw)
    c = sqlite3.connect(paths.root / "keiba.db")
    c.execute("DELETE FROM payouts WHERE race_id = '202605010003'")  # 中央 15 レースのうち 1 つ(6.7%)の払戻の行が無い
    c.commit()
    stops()
    c.execute("INSERT INTO payouts VALUES ('202605010003', '単勝', '1', 200)")
    c.commit()
    c.close()
    (paths.logs / "join_a.json").write_text("{}", encoding="utf-8")
    stops()
    (paths.logs / "join_a.json").unlink()
    (paths.logs / "join_a.started.json").write_text("{}", encoding="utf-8")
    stops(started_before=True)
    (paths.logs / "join_a.started.json").unlink()
    out = _run(paths)
    assert calls == ["jra", "nar"] and out["n_rows"] == 7 and (paths.logs / "join_a.json").is_file()


def test_changed_record_after_freeze_stops(world, monkeypatch):
    """freeze の後の記録の照合を外して、写した後に変わった記録の行で突き合わせが動くようになったら落ちる。"""
    paths = world
    _good, calls = ready(paths, monkeypatch)
    f = paths.signals / "2026-11.jsonl"
    raw = f.read_text(encoding="utf-8")
    f.write_text(raw.replace('"pop": 6', '"pop": 5', 1), encoding="utf-8")
    with pytest.raises(SystemExit):
        _run(paths)
    assert not calls and not (paths.logs / "join_a.started.json").exists()


def test_maiden_horses_left_out_on_both_sides_newcomer_kept(tmp_path):
    """未勝利戦の判定か外し方を変えて、未勝利戦の馬が a〜d の印の側・比べる側に残る、新馬戦の馬が外れる、または m に未勝利戦の外の馬が入ったら落ちる。"""
    races = [("r_mai", "2026-11-01", "芝", "3歳未勝利", "3歳未勝利"), ("r_new", "2026-11-01", "芝", "2歳新馬", "2歳新馬"),
             ("r_oth", "2026-11-02", "ダート", "3歳以上1勝クラス", "一般")]
    make_db(tmp_path / "keiba.db", races, [], [])
    recs = [rec("jra", rid, d, [{"num": 1, "pop": 1, "signals": [sig("P34", M)]}, {"num": 2, "pop": 1}, {"num": 3, "pop": 2}])
            for rid, d, *_ in races]
    maiden = sj.maiden_map(sj.Paths(tmp_path), recs)
    assert maiden == {"r_mai": True, "r_new": False, "r_oth": False}
    res = {"jra": {rid: res_of([(1, 2, 3.0, 0, 120), (2, 1, 2.0, 300, 110), (3, 4, 5.0, 0, 0)]) for rid, *_ in races}}
    a, _ex, _rows = sj.tables("a", {"jra": recs}, res, maiden, cfg())
    p34 = next(r for r in a["中央"] if r["row"] == "P34 −")
    assert (p34["horses"], p34["races"], p34["comparison_horses"]) == (2, 2, 4)  # 新馬戦と 1勝クラスだけ
    assert p34["maiden_excluded"] == {"signal": 1, "comparison": 2}
    m, _ex, _rows = sj.tables("m", {"jra": recs}, res, maiden, cfg())
    p34m = next(r for r in m["中央"] if r["row"] == "P34 −")
    assert (p34m["horses"], p34m["races"], p34m["comparison_horses"]) == (1, 1, 2) and "地方" not in m


def test_main_quantity_matches_hand_calculation():
    """主の式(比べる馬は印のレースの中だけ・人気の帯でそろえる・+ と − を両方持つ馬は両方の行・取消は数えず中止は着外・人気なしと比べる馬なしは外す)か、
    複勝の回収率の差のそろえ方(主と同じ馬・人気の帯・点と区間を同じ式から)を変えたら落ちる。"""
    r1 = rec("jra", "r1", "2026-11-01", [
        {"num": 1, "pop": 1, "signals": [sig("P34", M)]},  # A 印・1 番人気・4 着
        {"num": 2, "pop": 2}, {"num": 3, "pop": 4}, {"num": 4, "pop": 9},  # B 1 着・C 2 着・D 3 着
        {"num": 5, "pop": 3, "signals": [sig("P34", M)]},  # E 印・取消(数えない)
        {"num": 6, "pop": 2},  # F 競走中止(着外)
        {"num": 7, "pop": None, "signals": [sig("P34", M)]}])  # L 印・人気なし(主から外す)
    r2 = rec("jra", "r2", "2026-11-02", [
        {"num": 1, "pop": 2, "signals": [sig("P34", M)]},  # G 印・2 着
        {"num": 2, "pop": 1}, {"num": 3, "pop": 2},  # H 1 着・I 5 着
        {"num": 4, "pop": 9, "signals": [sig("P78:x", P), sig("P78:y", M)]}])  # K + と − の両方・6 着
    r3 = rec("jra", "r3", "2026-11-02", [{"num": 1, "pop": 1}, {"num": 2, "pop": 2}])  # 印の無いレース(比べる馬に入らない)
    res = {"jra": {"r1": res_of([(1, 4, 2.0, 0, 0), (2, 1, 4.0, 400, 150), (3, 2, 6.0, 0, 200), (4, 3, 30.0, 0, 500),
                                 (5, None, None, 0, 0), (6, None, 8.0, 0, 0), (7, 5, 50.0, 0, 0)]),
                   "r2": res_of([(1, 2, 3.0, 0, 150), (2, 1, 2.0, 200, 110), (3, 5, 9.0, 0, 0), (4, 6, 40.0, 0, 0)]),
                   "r3": res_of([(1, 5, 1.5, 0, 0), (2, 1, 3.0, 300, 120)])}}
    a, _ex, _rows = sj.tables("a", {"jra": [r1, r2, r3]}, res, {"r1": False, "r2": False, "r3": False}, cfg())
    rows = {r["row"]: r for r in a["中央"]}
    p34 = rows["P34 −"]
    # 帯 1 番人気: 比べる馬 H(1 着)= 1.0、帯 2 番人気: B(1 着)・I(5 着)・F(中止)= 1/3。主 = ((0 − 1) + (1 − 1/3)) ÷ 2 = −16.67pt
    assert p34["main"]["pt"] == -16.67 and p34["main"]["horses"] == 2
    assert (p34["horses"], p34["races"], p34["comparison_horses"]) == (3, 2, 7)
    assert p34["main_excluded"] == {"no_pop": 1, "no_comparison": 0} and p34["top3_rate"] == 33.33 and p34["place_roi"] == 50.0
    assert p34["reading"] == "件数が足りない"  # 主の頭数 2 < 100
    # 複勝の回収率の差(主と同じ A・G、人気の帯でそろえる): 帯 1 番人気 0 − 110(H)、帯 2 番人気 150 − (150 + 0 + 0) ÷ 3(B・I・F)
    # → (−110 + 100) ÷ 2 = −5.0。そろえない引き算(印の馬 3 頭の 50.0 − 比べる馬 7 頭の 960 ÷ 7 = −87.1)とは違う
    d = p34["place_roi_diff"]
    assert d["pt"] == -5.0 and d["pt"] != round(p34["place_roi"] - 960 / 7, 1) and d["horses"] == p34["main"]["horses"] == 2
    # 区間も同じ式から: 日の引き直しは 両日 −5.0・2 日目だけ (300 − 0) ÷ 2 = 150.0・1 日目だけ(印の帯に比べる馬なし)は外れる。
    # 前のそろえない式の区間 [−212.5, 113.33] だと点を含んでも落ちる
    assert d["ci95"] == [-5.0, 150.0] and d["ci95"][0] <= d["pt"] <= d["ci95"][1]
    for name in ("P78 +", "P78 −"):  # K は両方の行。9 番人気以下の比べる馬が r2 にいないので主から外れる
        assert rows[name]["horses"] == 1 and rows[name]["main_excluded"]["no_comparison"] == 1 and rows[name]["main"]["pt"] is None
