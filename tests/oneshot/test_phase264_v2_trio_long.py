"""phase264 の道具の決め(買い目の馬番・人気順の同じ形・セルの振り分け・「除く」・読み方・記録との比べ)。実データは読まない。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import phase264_v2_trio_long as q  # noqa: E402
from keiba_ai.probabilities import apply_temperature, compute_finish_probabilities  # noqa: E402
from keiba_ai.recommend import build_plan_a, decide_skip, load_rules  # noqa: E402


def row(rid="202101010101", date="2021-01-05", n=8, finish=None, odds=None):
    keys = [f"h{i}" for i in range(1, n + 1)]
    return SimpleNamespace(race_id=rid, date=date, keys=keys, horse_numbers={k: i for i, k in enumerate(keys, 1)},
                           finish=finish or {k: i for i, k in enumerate(keys, 1)},
                           win_odds=odds or {k: float(i + 1) for i, k in enumerate(keys, 1)},
                           conditions="芝1600m", race_name="テスト", no_history_share=0.0, X=np.zeros((n, 2)))


class FakeV2:
    """形・判定・買い目を決め打ちで返す(decide・compare_live の確かめ用)。"""

    def __init__(self, plans):
        self.plans = plans

    def plan(self, r):
        return self.plans.get(r.race_id)


TRIO_BETS = [(q.TRIO, ("h1", a, b)) for a, b in (("h2", "h3"), ("h2", "h4"), ("h2", "h5"), ("h3", "h4"), ("h3", "h5"), ("h4", "h5"))]


def all_keys(r):
    """1〜3 着が馬番 1・2・3 のレースの払戻の組番(4 つの券種)。"""
    return {(q.TRIO, "1-2-3"), (q.WIDE, "1-2"), (q.WIDE, "1-3"), (q.WIDE, "2-3"), ("馬単", "1-2"), ("馬連", "1-2")}


def test_to_numbers_and_pay_key():
    assert q.to_numbers([("馬単", ("h3", "h1"))], {"h1": 7, "h3": 2}) == [("馬単", (2, 7))]
    assert q.pay_key("馬単", (7, 2)) == ("馬単", "7-2")  # 馬単は着順のまま
    assert q.pay_key(q.TRIO, (7, 2, 5)) == (q.TRIO, "2-5-7")
    assert q.pay_key(q.WIDE, (7, 2)) == (q.WIDE, "2-7")


def test_market_order_and_bets():
    order = q.market_order({1: 5.0, 2: 2.0, 3: 2.0, 4: 9.0, 5: 12.0, 6: 30.0})
    assert order == [2, 3, 1, 4, 5, 6]  # 同じ単勝は馬番の小さい方
    assert q.market_order({1: 5.0, 2: None}) is None and q.market_order({1: 0.0, 2: 3.0}) is None
    trio = q.market_bets("trio", order)
    assert len(trio) == 6 and all(bt == q.TRIO and nums[0] == 2 for bt, nums in trio)
    assert {frozenset(nums[1:]) for _bt, nums in trio} == {frozenset(p) for p in ((3, 1), (3, 4), (3, 5), (1, 4), (1, 5), (4, 5))}
    assert q.market_bets("default", order) == [(q.WIDE, (2, 3)), (q.WIDE, (2, 1))]
    assert q.market_bets("exacta", order) is None and q.market_bets("trio", order[:4]) is None and q.market_bets("trio", None) is None


def test_key_checks():
    fin = {1: 1, 2: 2, 3: 3, 4: 4}
    ok = q.key_checks(fin, {(q.TRIO, "1-2-3"), (q.WIDE, "1-2"), ("馬単", "1-2"), ("馬連", "1-2")})
    assert ok == {q.TRIO: True, q.WIDE: True, "馬単": True, "馬連": True}
    assert q.key_checks(fin, {(q.TRIO, "01-02-03"), ("馬単", "2-1")}) == {q.TRIO: False, "馬単": False}  # 行の無い券種は入れない
    assert q.key_checks({1: 1, 2: 1, 3: 3}, {(q.TRIO, "1-2-3")}) == {}  # 1 着が同着
    assert q.key_checks({1: 1, 2: 2, 3: 3, 4: 3}, {(q.TRIO, "1-2-3"), ("馬連", "1-2")}) == {"馬連": True}  # 3 着が同着


def test_cells():
    names = q.cell_names()
    assert len(names) == len(set(names)) == 26
    for rule in q.RULES:
        for v in q.VERDICTS:
            for y in q.YEARS:
                assert set(q.cells_for(rule, v, y)) <= set(names)
        for y in q.YEARS:
            assert set(q.ref_cells_for(rule, y)) <= set(names)
    assert q.ref_cells_for("trio", "2022") == ["ref_all", "ref_all@2022", "ref_trio", "ref_trio@2022"]
    assert q.ref_cells_for("exacta", "2021") == ["ref_all", "ref_all@2021"]
    for _label, nm in q.REFS:
        assert all(f"{nm}@{y}" in names for y in q.YEARS)
    assert q.cells_for("trio", "少額", "2022") == ["all", "all@2022", "trio", "trio@2022", "trio:少額"]
    assert q.cells_for("default", "買い", "2021") == ["all", "all@2021", "default"]
    for a, b in q.DIFFS:
        assert a in names and b in names
    for _label, nm in q.MAINS:
        assert all(f"{nm}@{y}" in names for y in q.YEARS)


def test_reading():
    ys = [0.9, 0.9, 0.9]
    assert q.reading(1.05, 1.30, 0.95, ys) == "A"
    assert q.reading(1.05, 1.30, 0.95, [0.9, 0.9, 0.84]) == "B"  # 3 年とも 85% 以上でなければ A でない
    assert q.reading(1.05, 1.30, 0.89, ys) == "B"
    assert q.reading(0.95, 1.10, 0.90, ys) == "B"
    assert q.reading(0.84, 1.20, 0.80, ys) == "C"
    assert q.reading(0.90, 0.99, 0.88, ys) == "C"  # 区間の上端が 100% 未満
    assert q.reading(None, None, None, ys) == "数えられない"


def test_cell_out_drops_whole_race():
    c = q.Cell()
    c.put("2021-01-05", "a", 600, 0)
    c.put("2021-01-05", "b", 600, 3000)
    c.put("2021-01-06", "c", 600, 900)
    c.put("2021-01-06", "d", 200, 0)
    o = c.out()
    assert (o["n"], o["stake"], o["ret"], o["hit_races"]) == (4, 2000, 3900, 2)
    assert o["roi"] == pytest.approx(3900 / 2000) and o["max_hit"] == 3000 and o["max_hit_share"] == pytest.approx(3000 / 3900)
    assert o["roi_ex1"] == pytest.approx(900 / 1400)  # 当たったレースを点数ごと外す
    assert o["roi_ex3"] == pytest.approx(0 / 800)
    assert o["hit_rate"] == pytest.approx(0.5) and o["top3"][0] == [3000, "2021-01-05", "b"]
    e = q.Cell()
    e.put("2021-01-05", "a", 600, None)
    assert e.out() == {"n": 1, "stake": 0, "ret": 0, "hit_races": 0, "roi": None}


def test_settle():
    pay = {(q.TRIO, "1-2-3"): 1500, (q.WIDE, "1-2"): 300, ("馬単", "1-2"): 800}
    assert q.settle([(q.TRIO, (3, 1, 2)), (q.TRIO, (1, 2, 4))], pay) == 1500
    assert q.settle([("馬単", (2, 1))], pay) == 0 and q.settle([("馬単", (1, 2))], pay) == 800
    assert q.settle([(q.WIDE, (2, 1)), (q.WIDE, (1, 3))], pay) == 300


def test_decide_stages_and_tally():
    rows = [row("r2020", "2020-08-01"), row("r_trio"), row("r_def", "2022-03-01"), row("r_exa", "2023-12-31"),
            row("r_none"), row("r_nopay"), row("r_nomkt", odds={f"h{i}": (None if i == 8 else 2.0 + i) for i in range(1, 9)})]
    plans = {"r_trio": {"rule": "trio", "verdict": "買い", "bets": TRIO_BETS},
             "r_def": {"rule": "default", "verdict": "見送り", "bets": [(q.WIDE, ("h1", "h2")), (q.WIDE, ("h1", "h4"))]},
             "r_exa": {"rule": "exacta", "verdict": "少額", "bets": [("馬単", ("h2", "h1")), ("馬連", ("h2", "h1"))]},
             "r_nopay": {"rule": "trio", "verdict": "買い", "bets": TRIO_BETS},
             "r_nomkt": {"rule": "trio", "verdict": "少額", "bets": TRIO_BETS}}
    keys = {r.race_id: all_keys(r) for r in rows}
    keys["r_nopay"] = {(q.WIDE, "1-2")}
    decided, st = q.decide(rows, FakeV2(plans), keys)
    assert [d["rid"] for d in decided] == ["r_trio", "r_def", "r_exa", "r_nomkt"]
    assert (st["dataset"], st["outside_period"], st["in_period"], st["no_plan"], st["planned"], st["counted"]) == (7, 1, 6, 1, 5, 4)
    assert st["no_pay_rows:trio"] == 1 and st["mkt_missing:trio"] == 1 and st["rule:trio"] == 3
    assert st[f"rows:{q.TRIO}"] == 4 and st[f"key_ok:{q.TRIO}"] == st[f"key_checked:{q.TRIO}"] == 4
    assert decided[0]["bets"][0] == (q.TRIO, (1, 2, 3)) and decided[0]["mkt"][0] == (q.TRIO, (1, 2, 3))
    assert decided[2]["mkt"] is None and decided[3]["mkt"] is None

    n_only = q.tally(decided, None)
    assert {nm: c.n for nm, c in n_only.items() if c.n} == {
        "trio": 2, "trio@2021": 2, "all": 4, "all@2021": 2, "all@2022": 1, "all@2023": 1, "trio:買い": 1, "trio:少額": 1,
        "default": 1, "exacta": 1, "type:馬単": 1, "type:馬連": 1, "mkt_trio": 1, "mkt_default": 1}
    assert all(not c.stake for c in n_only.values())  # 件数だけのときは額に触れない

    pays = {rid: {(q.TRIO, "1-2-3"): 2000, (q.WIDE, "1-2"): 250, ("馬単", "1-2"): 900, ("馬連", "1-2"): 400} for rid in keys}
    cells = q.tally(decided, pays)
    assert {nm: c.n for nm, c in cells.items()} == {nm: c.n for nm, c in n_only.items()}
    assert sum(cells["trio"].stake.values()) == 1200 and sum(cells["trio"].ret.values()) == 4000
    assert sum(cells["default"].ret.values()) == 250 and sum(cells["mkt_default"].ret.values()) == 250
    assert sum(cells["type:馬単"].ret.values()) == 0 and sum(cells["type:馬連"].ret.values()) == 400  # 馬単 2→1 は外れ
    assert sum(cells["exacta"].stake.values()) == 200 and sum(cells["all"].stake.values()) == 600 * 2 + 200 + 200
    outs = {nm: c.out() for nm, c in cells.items()}
    main = q.main_readings(outs)
    assert [m["cell"] for m in main.values()] == ["trio", "all"] and set(main[q.MAINS[0][0]]["years"]) == set(q.YEARS)

    # 参考の版(今の運用の姿): 主 1・主 2 と同じ物と、同じレースの人気順の 3連複 だけ
    ref = [dict(decided[0], bets=[(q.TRIO, (1, 2, 4)), *decided[0]["bets"][1:]]), decided[2]]
    with_ref = q.tally(decided, pays, ref)
    assert {nm: c.n for nm, c in with_ref.items() if nm.startswith("ref_") and c.n} == {
        "ref_trio": 1, "ref_trio@2021": 1, "ref_all": 2, "ref_all@2021": 1, "ref_all@2023": 1, "ref_mkt_trio": 1}
    assert sum(with_ref["ref_trio"].ret.values()) == 0 and sum(with_ref["ref_mkt_trio"].ret.values()) == 2000
    assert sum(with_ref["trio"].ret.values()) == 4000  # 主のセルは変わらない
    assert all(not c.n for nm, c in cells.items() if nm.startswith("ref_"))
    ref_main = q.main_readings({nm: c.out() for nm, c in with_ref.items()}, q.REFS)
    assert [m["cell"] for m in ref_main.values()] == ["ref_trio", "ref_all"]
    assert q.plan_diff(decided, ref) == {"both": 2, "same_rule": 2, "same_bets": 1, "trio_both": 1, "only_main": 2}
    assert q.plan_diff(decided[:1], [dict(decided[1])]) == {"only_ref": 1, "only_main": 1}

    h1 = q.input_hash(decided)
    assert q.input_hash(decided, ref) != h1 and q.input_hash(decided, []) != h1
    assert q.input_hash(decided, ref) != q.input_hash(decided, ref[:1])
    decided[0]["bets"][0] = (q.TRIO, (1, 2, 6))
    assert q.input_hash(decided) != h1


def test_decide_stops_on_unknown_rule():
    r = row("r_x")
    with pytest.raises(SystemExit):
        q.decide([r], FakeV2({"r_x": {"rule": "quinella", "verdict": "買い", "bets": []}}), {"r_x": all_keys(r)})


def test_norm_bets_and_compare_live():
    assert q.norm_bets([(q.TRIO, ["c", "a", "b"]), ("馬単", ["b", "a"])]) == q.norm_bets([("馬単", ("b", "a")), (q.TRIO, ("a", "b", "c"))])
    assert q.norm_bets([("馬単", ("b", "a"))]) != q.norm_bets([("馬単", ("a", "b"))])

    def pred(rid, rule, bets, verdict="買い"):
        return {"race_id": rid, "verdict": verdict,
                "plan_json": json.dumps({"rule": rule, "bets": [{"type": bt, "horses": list(hs), "p": 0.1} for bt, hs in bets]})}

    rows = {rid: row(rid) for rid in ("a", "b", "c", "d")}
    mine = {"a": {"rule": "trio", "verdict": "買い", "bets": TRIO_BETS},
            "b": {"rule": "trio", "verdict": "少額", "bets": TRIO_BETS},
            "c": {"rule": "default", "verdict": "買い", "bets": [(q.WIDE, ("h1", "h2")), (q.WIDE, ("h1", "h3"))]}}
    preds = [pred("a", "trio", list(reversed(TRIO_BETS))),                                  # 並びが違うだけ → 一致
             pred("b", "trio", [(q.TRIO, ("h1", "h2", "h6")), *TRIO_BETS[1:]]),              # 馬が 1 頭違う
             pred("c", "exacta", [(q.WIDE, ("h2", "h1")), (q.WIDE, ("h3", "h1"))]),          # 形が違う
             pred("d", "trio", TRIO_BETS),                                                   # こちらは買い目なし
             pred("e", "trio", TRIO_BETS),                                                   # データセットに無い
             {"race_id": "f", "verdict": None, "plan_json": None}]
    c = q.compare_live(preds, rows, FakeV2(mine))
    assert (c["preds"], c["with_plan"], c["compared"], c["match"], c["rule_match"]) == (6, 5, 3, 1, 2)
    assert (c["no_plan"], c["not_in_dataset"], c["pred_without_plan"], c["verdict_match"]) == (1, 1, 1, 2)


def test_guards():
    window = {"min_date": "2020-01-05", "max_date": "2023-12-28"}
    decided = [{"date": "2021-01-05"}, {"date": "2023-12-28"}]
    st = {"planned": 100, f"rows:{q.TRIO}": 99, **{f"key_checked:{bt}": 90 for bt in q.KEY_TYPES}, **{f"key_ok:{bt}": 90 for bt in q.KEY_TYPES},
          "ref:rebuild_races": 50, "ref:rebuild_same": 50}
    live = {"with_plan": 100, "compared": 95, "match": 91, "rebuild_races": 20, "rebuild_same": 20}
    g = q.guards(window, decided, st, {"same_as_freeze": True}, live)
    assert all(g.values()) and len(g) == 5
    gb = "G4b 作り直しの特徴量が元と同じ"
    assert not q.guards(window, decided, {**st, "ref:rebuild_same": 49}, {"same_as_freeze": True}, live)[gb]
    assert not q.guards(window, decided, st, {"same_as_freeze": True}, {**live, "rebuild_same": 19})[gb]
    assert not q.guards(window, decided, {k: v for k, v in st.items() if not k.startswith("ref:")}, {"same_as_freeze": True}, live)[gb]
    assert not q.guards({**window, "max_date": "2024-01-06"}, decided, st, {"same_as_freeze": True}, live)["G1 読んだ日付・数えた日付"]
    assert not q.guards(window, [{"date": "2020-12-27"}], st, {"same_as_freeze": True}, live)["G1 読んだ日付・数えた日付"]
    assert not q.guards(window, decided, st, {"same_as_freeze": False}, live)["G2 凍結のファイルの sha256"]
    assert not q.guards(window, decided, {**st, "key_ok:馬単": 80}, {"same_as_freeze": True}, live)["G3 3連複 の払戻の行・組番の書き方"]
    for bad in ({"with_plan": 100, "compared": 95, "match": 90}, {"with_plan": 100, "compared": 89, "match": 89}, {}):
        assert not q.guards(window, decided, st, {"same_as_freeze": True}, bad)["G4 記録済みの買い目と一致"]


def test_mismatch_list():
    assert len(q.MISMATCH) == 22 and all(len(k) == 5 and k.isdigit() for k in q.MISMATCH)
    for db_name, full in q.MISMATCH.values():
        call = full.replace("．", "")           # 正式な名前から「．」を除いた呼び名
        if not db_name.startswith(full[0]):      # DB の名前が頭文字で始まらない騎手は姓だけ
            call = full.split("．", 1)[1]
        assert len(call) >= 4 and call.startswith(db_name) and len(db_name) == 3  # DB は 3 文字で切れている
    for short in ("レーン", "ムーア", "ホー", "モリス", "パコー", "バデル", "キング", "ブノワ"):  # 3 文字以内は合う扱い
        assert short not in {v[0] for v in q.MISMATCH.values()}


def test_mask_names():
    es = [{"jockey_id": "05339", "jockey_name": "ルメー", "x": 1}, {"jockey_id": "01234", "jockey_name": "武豊"},
          {"jockey_id": None, "jockey_name": "ルメー"}, {"jockey_id": 5339, "jockey_name": "別"}]
    out = q.mask_names(es, {"05339"})
    assert out[0] == {"jockey_id": "05339", "jockey_name": "ルメー" + q.MASK_SUFFIX, "x": 1}
    assert es[0]["jockey_name"] == "ルメー"  # 元は変えない
    assert out[1] is es[1] and out[2] is es[2] and out[3] is es[3]
    assert q.mask_names(es, set()) == es


def test_rebuild(monkeypatch):
    """作り直しは build_dataset と同じ順で、該当の騎手だけ引けない扱い。過去走の表は DB の名前で貯める。"""
    n_feat = len(q.m2.FEATURE_NAMES)

    class FakeHistory:
        made: list = []

        def __init__(self):
            self.rides: dict = {}
            self.updated: list = []
            FakeHistory.made.append(self)

        def features_for_race(self, race, entries, keys):
            return [{nm: float(self.rides.get(e["jockey_name"], -1)) for nm in q.m2.FEATURE_NAMES} for e in entries]

        def update_day(self, day):
            for race, entries, _keys in day:
                self.updated.append(race["race_id"])
                for e in entries:
                    self.rides[e["jockey_name"]] = self.rides.get(e["jockey_name"], 0) + 1

    def ent(num, jid, name, scratched=False):
        return {"horse_id": f"h{num}", "horse_number": num, "jockey_id": jid, "jockey_name": name,
                "finish_position": None if scratched else num, "win_odds": None if scratched else 2.0 + num}

    races = {"a": [ent(1, "05339", "ルメー"), ent(2, "01", "武豊"), ent(3, "02", "川田")],                       # 期間の前(貯めるだけ)
             "b": [ent(1, "05339", "ルメー"), ent(2, "01", "武豊"), ent(3, "02", "川田"), ent(4, "03", "取消", True)],
             "c": [ent(1, "01", "武豊"), ent(2, "02", "川田"), ent(3, "03", "戸崎")],                              # 該当の騎手なし
             "skip": [ent(1, "05339", "ルメー"), ent(2, "01", "武豊")],                                           # base に無い
             "late": [ent(1, "05339", "ルメー"), ent(2, "01", "武豊"), ent(3, "02", "川田")]}                      # 期間の後
    days = [("2020-06-01", ["a"]), ("2021-01-05", ["b", "skip"]), ("2021-01-06", ["c"]), ("2024-01-06", ["late"])]
    monkeypatch.setattr(q.m2, "HorseHistoryV2", FakeHistory)
    monkeypatch.setattr(q.m2, "_races_by_date", lambda conn: days)
    monkeypatch.setattr(q.storage, "get_race", lambda conn, rid: {"race_id": rid})
    monkeypatch.setattr(q.storage, "get_entries_for_race", lambda conn, rid: races[rid])

    def base_row(rid, date, vals):
        keys = [f"h{i}" for i in range(1, len(vals) + 1)]
        return q.m2.RaceRow(race_id=rid, date=date, keys=keys, X=np.array([[v] * n_feat for v in vals], dtype=float), finish={},
                            horse_numbers={}, win_odds={}, conditions=None, race_name=None, no_history_share=0.0, a1_scores=[])

    base = {"b": base_row("b", "2021-01-05", [1, 1, 1]), "c": base_row("c", "2021-01-06", [3, 2, -1])}
    rows, st, rides = q.rebuild(None, base, {"05339"}, "2021-01-01", "2023-12-31")
    assert st == {"rebuild_races": 2, "rebuild_same": 2, "races_with_masked": 1} and rides == {"05339": 1}
    assert rows["b"].X[:, 0].tolist() == [-1.0, 1.0, 1.0]   # 該当の騎手だけ引けない。取消の馬は入らない
    assert rows["b"].keys == ["h1", "h2", "h3"] and rows["c"].X is base["c"].X
    assert base["b"].X[:, 0].tolist() == [1.0, 1.0, 1.0]     # 元の行は変えない
    hist = FakeHistory.made[-1]
    assert hist.updated == ["a", "b", "skip", "c"]            # 期間の後は読まない。貯めるのは全部のレース
    assert hist.rides["ルメー"] == 3 and not any(q.MASK_SUFFIX in k for k in hist.rides)  # 貯めるのは DB の名前

    base["c"] = base_row("c", "2021-01-06", [3, 2, 0])        # 元と違う値 → 同じでないと数える(G4b が外れる)
    _rows, st2, _r = q.rebuild(None, base, {"05339"}, "2021-01-01", "2023-12-31")
    assert st2["rebuild_same"] == 1


def test_v2_plan_follows_live_order():
    """V2.plan は 運用と同じ順(学習時の列の並び → τ → λ → build_plan_a → decide_skip)で、馬のキーの買い目を返す。"""
    rules = load_rules(q.RULES_PATH)
    assert rules is not None and set(rules.disabled_rules) == {"quinella", "place_wide"}

    class FakeModel:
        def win_probabilities(self, X):
            w = np.exp(X[:, 0])  # 0 列目だけを使う(列の並び替えが効いていなければ結果が変わる)
            return w / w.sum()

    v2 = object.__new__(q.V2)
    v2.model, v2.cols, v2.tau, v2.lam2, v2.lam3, v2.rules = FakeModel(), [1, 0], 1.1, 0.9, 0.8, rules
    r = row(n=10)
    r.X = np.column_stack([np.zeros(10), np.linspace(2.0, 0.0, 10)])  # 1 列目(= モデルの 0 列目)が強さ
    got = v2.plan(r)
    w = np.exp(np.linspace(2.0, 0.0, 10))
    fp = compute_finish_probabilities(apply_temperature(dict(zip(r.keys, (w / w.sum()).tolist())), 1.1), 0.9, 0.8)
    plan = build_plan_a(fp, rules.disabled_rules)
    skip = decide_skip(fp, conditions=r.conditions, race_name=r.race_name, race_date_known=True, missing_id_rows=0,
                       no_history_share=0.0, rules=rules)
    assert got == {"rule": plan.rule_key, "verdict": skip.verdict, "bets": [(b.bet_type, tuple(b.horses)) for b in plan.bets]}
    assert got["rule"] in q.RULES and got["verdict"] in q.VERDICTS
    assert got["bets"][0][1][0] == "h1"  # 一番強い馬が軸
