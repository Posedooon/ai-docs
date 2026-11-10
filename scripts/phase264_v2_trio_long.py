"""phase264 予想2(v2)の 3連複 6 点(軸 1 頭 + 相手 4 頭)を、学習より前の中央 2021〜2023 で数える(記述。仮説の検定ではない)。
設計 reports/phase264_v2_trio_long_design.md。

- 読み込みは db_window.load_window(2020-01-05〜2023-12-31。期間の外の行は読まない)。特徴量は model_v2.build_dataset。
- 予想2 の計算は運用(cli.py)と同じ順: config/model_v2.json の係数 → τ → 2・3 着の λ → build_plan_a
  (betting_rules_v2.json の無効化)→ decide_skip。学習し直さない。凍結のファイルは読むだけ。
- 精算は確定の払戻、1 点 100 円。対照は同じレースを確定の単勝の人気順で同じ形(1 番人気を軸、2 番人気から同じ頭数)。
- 「一番大きい 1 レースを除く」は、そのレースを点数ごと外した値(phase259 の内訳と同じ決め)。
- 読み取りだけ・ネットワークなし。
- --counts は件数と守りだけ(払戻の額は読まない。何度でも)。作りの確かめ(keiba.db の 10/03〜11/08 の記録済みの買い目と
  形・馬が合うか。払戻は読まない)もここで行う。
- v1.1(設計 2.7): 運用は出馬表の騎手名(ルメール)で成績を引き、DB の名前(ルメー)と合わない騎手は引けていない。
  主 = DB の名前の版(学習どおり)。参考 = MISMATCH の騎手を引けない扱いにした版(今の運用の姿、セル ref_*)。
  作りの確かめの相手は参考の作り方(運用の再現)。DB の名前のままの一致も記録する。
- --run は 1 回だけ(出力があれば止まる。counts と件数・並び・道具が違えば止まる)。
使い方:
  uv run python scripts/phase264_v2_trio_long.py --counts
  uv run python scripts/phase264_v2_trio_long.py --run
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.payouts import ORDERED_BET_TYPES, combination_key  # noqa: E402
from keiba_ai.probabilities import (  # noqa: E402
    ProbabilityCheckError, apply_temperature, compute_finish_probabilities, validate_finish_probabilities)
from keiba_ai.recommend import build_plan_a, decide_skip, load_rules  # noqa: E402

LOG = ROOT / "reports" / "phase264_logs"
OUT, COUNTS = LOG / "explore.json", LOG / "counts.json"
MODEL_PATH, RULES_PATH = ROOT / "config" / "model_v2.json", ROOT / "config" / "betting_rules_v2.json"
FREEZE = ROOT / "reports" / "model_freeze.json"
LOAD = ("2020-01-05", "2023-12-31")    # 読む期間(2020 は過去走と慣らしだけ)
PERIOD = ("2021-01-01", "2023-12-31")  # 数える期間(予想2 の学習 2024-03-30〜 より前)
YEARS = ("2021", "2022", "2023")
LIVE = ("2026-10-03", "2026-11-08")    # 作りの確かめ(G4)に使う、記録済みの予想の期間
JST = timezone(timedelta(hours=9))
STAKE = 100
RULES = ("trio", "default", "exacta")  # 無効化(quinella・place_wide)の後に出る形
VERDICTS = ("買い", "少額", "見送り")
TRIO, WIDE = "3連複", "ワイド"
KEY_TYPES = (TRIO, WIDE, "馬単", "馬連")
SPLIT_TYPES = ("馬単", "馬連")  # 形 exacta の中の券種ごと(3連複 = trio、ワイド = default と同じなので別には持たない)
MKT_RULES = ("trio", "default")
G_ROWS, G_KEY, G_LIVE, G_LIVE_COVER = 0.95, 0.99, 0.95, 0.90
READ_A = {"roi": 1.00, "ex1": 0.90, "year": 0.85, "years": 3}
READ_C = {"roi": 0.85, "hi": 1.00}
SEED, N_BOOT = 0, 2000
MAINS = (("1 3連複 6 点(軸 1 頭 + 相手 4 頭)の形のレース", "trio"), ("2 予想2 の買い目 A の全部", "all"))
REFS = (("参考 1 今の運用の姿(一部の騎手の成績を引けない)の 3連複 6 点の形のレース", "ref_trio"),
        ("参考 2 今の運用の姿の買い目 A の全部", "ref_all"))
DIFFS = (("trio", "mkt_trio"), ("default", "mkt_default"), ("ref_trio", "ref_mkt_trio"))
SAME_KEYS = ("window", "config_sha256", "stages", "cells", "n_cells", "input_sha256", "code_sha256",
             "mismatch", "ref")  # counts と run で同じでなければ止まる
# 出馬表の名前が DB の名前(結果のページの 3 文字まで)と合わないとみなす騎手(設計 2.7)。騎手 ID → [DB の名前, 正式な名前]。
# 05339・05473 は出馬表の実物で確かめた。ほかは騎手マスタの正式な名前の形からの見立て(当時の出馬表は確認できない)。
MISMATCH = {
    "05339": ["ルメー", "Ｃ．ルメール"], "05212": ["Ｍデム", "Ｍ．デムーロ"], "05473": ["Ｃデム", "Ｃ．デムーロ"],
    "05626": ["マーカ", "Ｔ．マーカンド"], "05627": ["ムルザ", "Ｂ．ムルザバエフ"], "05625": ["Ｈドイ", "Ｈ．ドイル"],
    "05517": ["ミナリ", "Ｆ．ミナリク"], "05509": ["モレイ", "Ｊ．モレイラ"], "05596": ["ヒュー", "Ｌ．ヒューイットソン"],
    "05620": ["イーガ", "Ｄ．イーガン"], "05621": ["バシュ", "Ｔ．バシュロ"], "05531": ["フォー", "Ｓ．フォーリー"],
    "05115": ["シュタ", "Ａ．シュタルケ"], "05575": ["マーフ", "Ｏ．マーフィー"], "05495": ["ビュイ", "Ｗ．ビュイック"],
    "05472": ["リスポ", "Ｕ．リスポリ"], "05464": ["ギュイ", "Ｍ．ギュイヨン"], "05416": ["ウィリ", "Ｃ．ウィリアムズ"],
    "05622": ["グラハ", "Ｊ．グラハム"], "05642": ["Ｍヴェ", "Ｍ．ヴェロン"], "05678": ["プーシ", "Ａ．プーシャン"],
    "05586": ["ミシェ", "Ｍ．ミシェル"],
}
MASK_SUFFIX = "(出馬表の名前)"  # 成績の表に無い名前にするための印


# ---- 予想2 の計算(運用と同じ順) ------------------------------------------------------------------

class V2:
    """凍結の予想2(係数・τ・λ・買い目の決まり)。読むだけ。"""

    def __init__(self, model_path: Path = MODEL_PATH, rules_path: Path = RULES_PATH):
        art, rules = m2.load_artifact(model_path), load_rules(rules_path)
        if art is None or rules is None:
            raise SystemExit("予想2 のモデルか買い目の決まりを読めない。止める")
        self.model = m2.model_from_artifact(art)
        missing = [n for n in self.model.feature_names if n not in m2.FEATURE_NAMES]
        if missing:
            raise SystemExit(f"モデルの特徴量が今の特徴量に無い: {missing}")
        self.cols = [m2.FEATURE_NAMES.index(n) for n in self.model.feature_names]  # 学習時の並び(cli.py と同じ)
        cal = art.calibration
        self.tau, self.lam2, self.lam3 = cal.get("tau", 1.0), cal.get("lam2", 1.0), cal.get("lam3", 1.0)
        self.rules = rules
        self.info = {"train_period": list(art.train_period), "test_period": list(art.test_period), "fitted_at": art.fitted_at,
                     "n_features": len(self.cols), "tau": self.tau, "lam2": self.lam2, "lam3": self.lam3,
                     "skip_cutoff": rules.skip_cutoff, "disabled_rules": list(rules.disabled_rules)}

    def plan(self, row) -> dict | None:
        """1 レースの買い目 A(馬のキー)と判定。確率の整合が取れない・頭数が足りないレースは None。"""
        raw = dict(zip(row.keys, self.model.win_probabilities(row.X[:, self.cols]).tolist()))
        fp = compute_finish_probabilities(apply_temperature(raw, self.tau), self.lam2, self.lam3)
        try:
            validate_finish_probabilities(fp)
        except ProbabilityCheckError:
            return None
        plan = build_plan_a(fp, self.rules.disabled_rules)
        if plan is None:
            return None
        skip = decide_skip(fp, conditions=row.conditions, race_name=row.race_name, race_date_known=True, missing_id_rows=0,
                           no_history_share=row.no_history_share, rules=self.rules)
        return {"rule": plan.rule_key, "verdict": skip.verdict, "bets": [(b.bet_type, tuple(b.horses)) for b in plan.bets]}


# ---- 決め(テストあり。払戻の額は使わない) --------------------------------------------------------

def to_numbers(bets: list[tuple[str, tuple]], numbers: dict[str, int]) -> list[tuple[str, tuple[int, ...]]]:
    return [(bt, tuple(numbers[k] for k in hs)) for bt, hs in bets]


def market_order(odds: dict[int, float | None]) -> list[int] | None:
    """確定の単勝の低い順の馬番(同じなら馬番の小さい方)。単勝の無い馬がいれば None。"""
    if any(not o or o <= 0 for o in odds.values()):
        return None
    return sorted(odds, key=lambda n: (odds[n], n))


def market_bets(rule: str, order: list[int] | None) -> list[tuple[str, tuple[int, ...]]] | None:
    """人気順で同じ形: 3連複 は 1 番人気を軸に 2〜5 番人気の 6 点、ワイドは 1 番人気から 2・3 番人気の 2 点。"""
    if order is None:
        return None
    if rule == "trio" and len(order) >= 5:
        return [(TRIO, (order[0], a, b)) for a, b in combinations(order[1:5], 2)]
    if rule == "default" and len(order) >= 3:
        return [(WIDE, (order[0], order[1])), (WIDE, (order[0], order[2]))]
    return None


def pay_key(bt: str, nums) -> tuple[str, str]:
    return bt, combination_key(list(nums), bt)


def key_checks(finish: dict[int, int], keys: set[tuple[str, str]]) -> dict[str, bool]:
    """払戻の組番が着順の馬番と同じ書き方か(その券種の行があるレースだけ。同着で決まらないレースは入れない)。"""
    by: dict[int, list[int]] = defaultdict(list)
    for num, pos in finish.items():
        if pos in (1, 2, 3):
            by[pos].append(num)
    have = {bt for bt, _c in keys}
    out = {}
    if all(len(by[k]) == 1 for k in (1, 2)):
        first2 = (by[1][0], by[2][0])
        for bt in (WIDE, "馬単", "馬連"):
            if bt in have:
                out[bt] = pay_key(bt, first2) in keys
        if len(by[3]) == 1 and TRIO in have:
            out[TRIO] = pay_key(TRIO, (*first2, by[3][0])) in keys
    return out


def cells_for(rule: str, verdict: str, year: str) -> list[str]:
    out = ["all", f"all@{year}"]
    if rule == "trio":
        out += ["trio", f"trio@{year}", f"trio:{verdict}"]
    else:
        out.append(rule)
    return out


def ref_cells_for(rule: str, year: str) -> list[str]:
    """参考の版(今の運用の姿)のセル。主 1・主 2 と同じ物だけ。"""
    return ["ref_all", f"ref_all@{year}", *(["ref_trio", f"ref_trio@{year}"] if rule == "trio" else [])]


def cell_names() -> list[str]:
    return ["trio", *[f"trio@{y}" for y in YEARS], "all", *[f"all@{y}" for y in YEARS], *[f"trio:{v}" for v in VERDICTS],
            "default", "exacta", *[f"type:{bt}" for bt in SPLIT_TYPES], *[f"mkt_{r}" for r in MKT_RULES],
            "ref_trio", *[f"ref_trio@{y}" for y in YEARS], "ref_all", *[f"ref_all@{y}" for y in YEARS], "ref_mkt_trio"]


def mask_names(entries: list[dict], ids) -> list[dict]:
    """ids の騎手の名前を、成績の表に無い名前に替えた写し(出馬表の名前が DB の名前と合わない = 引けない、の再現)。"""
    return [dict(e, jockey_name=f"{e.get('jockey_name') or ''}{MASK_SUFFIX}") if str(e.get("jockey_id") or "") in ids else e
            for e in entries]


def rebuild(conn, base: dict, ids, lo: str, hi: str) -> tuple[dict, dict, dict]:
    """base(build_dataset の行。race_id → 行)と同じレースの特徴量を、ids の騎手を引けない扱いにして作り直す。

    輪は model_v2.build_dataset と同じ順(日付ごと・その日の全レースの後に更新)。過去走の表の更新は DB の名前のまま
    (運用も結果のページの名前で貯める)。名前を替えないときの値が base と同じかも数える(G4b)。着順・払戻は使わない。
    返す行は X だけを入れ替えた写し(a1_scores は元のまま。買い目の計算には使わない)。
    """
    def matrix(feats) -> np.ndarray:
        return np.array([[f[name] for name in m2.FEATURE_NAMES] for f in feats], dtype=float)

    rows: dict = {}
    st: Counter = Counter()
    rides: Counter = Counter()
    history = m2.HorseHistoryV2()
    for d, race_ids in m2._races_by_date(conn):
        if d > hi:
            break
        loaded = []
        for rid in race_ids:
            race = storage.get_race(conn, rid) or {}
            entries = storage.get_entries_for_race(conn, rid)
            loaded.append((rid, race, entries, [e.get("horse_id") or str(e.get("horse_number")) for e in entries]))
        if d >= lo:
            for rid, race, all_entries, all_keys in loaded:
                b = base.get(rid)
                if b is None:
                    continue
                runners, _scratched = m2.split_runners(all_entries)
                keys = [k for k, e in zip(all_keys, all_entries) if e in runners]
                st["rebuild_races"] += 1
                same = keys == b.keys and np.array_equal(matrix(history.features_for_race(race, runners, keys)), b.X, equal_nan=True)
                st["rebuild_same"] += int(same)
                hit = [str(e.get("jockey_id")) for e in runners if str(e.get("jockey_id") or "") in ids]
                rides.update(hit)
                st["races_with_masked"] += int(bool(hit))
                X = matrix(history.features_for_race(race, mask_names(runners, ids), keys)) if hit and same else b.X
                rows[rid] = replace(b, X=X)
        history.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
    return rows, dict(st), dict(sorted(rides.items()))


def plan_diff(decided: list[dict], ref: list[dict]) -> dict:
    """主と参考で、形・買い目が同じレースの数(額は使わない)。"""
    main = {d["rid"]: d for d in decided}
    c: Counter = Counter()
    for d in ref:
        m = main.get(d["rid"])
        if m is None:
            c["only_ref"] += 1
            continue
        same_rule = m["rule"] == d["rule"]
        c["both"] += 1
        c["same_rule"] += int(same_rule)
        c["same_bets"] += int(same_rule and norm_bets(m["bets"]) == norm_bets(d["bets"]))
        c["trio_both"] += int(same_rule and d["rule"] == "trio")
    c["only_main"] = len(main) - c["both"]
    return dict(c)


def decide(rows: list, v2, keys_by_race: dict[str, set]) -> tuple[list[dict], dict]:
    """レースごとの決め(形・判定・買い目の馬番・人気順の買い目)と段ごとの件数。払戻の額は読まない。"""
    out: list[dict] = []
    st: Counter = Counter()
    for r in rows:
        st["dataset"] += 1
        if not (PERIOD[0] <= r.date <= PERIOD[1]):
            st["outside_period"] += 1  # 2020 年の後半(過去走の材料。予想は作らない)
            continue
        st["in_period"] += 1
        p = v2.plan(r)
        if p is None:
            st["no_plan"] += 1
            continue
        if p["rule"] not in RULES or p["verdict"] not in VERDICTS:
            raise SystemExit(f"{r.race_id}: 想定の外の形か判定({p['rule']}・{p['verdict']})。止める")
        st["planned"] += 1
        st[f"rule:{p['rule']}"] += 1
        keys = keys_by_race.get(r.race_id, set())
        have = {bt for bt, _c in keys}
        for bt in KEY_TYPES:
            st[f"rows:{bt}"] += int(bt in have)
        for bt, ok in key_checks({r.horse_numbers[k]: r.finish[k] for k in r.keys}, keys).items():
            st[f"key_checked:{bt}"] += 1
            st[f"key_ok:{bt}"] += int(ok)
        bets = to_numbers(p["bets"], r.horse_numbers)
        if {bt for bt, _n in bets} - have:  # 買う券種の払戻の行が無いレースは数えない(件数を出す)
            st[f"no_pay_rows:{p['rule']}"] += 1
            continue
        mkt = market_bets(p["rule"], market_order({r.horse_numbers[k]: r.win_odds.get(k) for k in r.keys}))
        if p["rule"] in MKT_RULES and mkt is None:
            st[f"mkt_missing:{p['rule']}"] += 1
        st["counted"] += 1
        st[f"verdict:{p['verdict']}"] += 1
        out.append({"rid": r.race_id, "date": r.date, "rule": p["rule"], "verdict": p["verdict"], "bets": bets, "mkt": mkt})
    return out, dict(st)


def input_hash(decided: list[dict], ref: list[dict] | None = None) -> str:
    """数えるレースの並び(主。ref があれば参考の版も続けて入れる)のハッシュ。"""
    def lines(ds):
        return [[d["rid"], d["date"], d["rule"], d["verdict"], d["bets"], d["mkt"]] for d in ds]
    body = json.dumps(lines(decided) if ref is None else [lines(decided), lines(ref)], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def reading(roi: float | None, hi: float | None, roi_ex1: float | None, year_rois: list[float | None]) -> str:
    """読み方(設計 2.3)。C を先に判定する。A は 3 年とも 85% 以上。"""
    if roi is None or hi is None:
        return "数えられない"
    if roi < READ_C["roi"] or hi < READ_C["hi"]:
        return "C"
    ok_years = sum(1 for v in year_rois if v is not None and v >= READ_A["year"])
    if roi >= READ_A["roi"] and roi_ex1 is not None and roi_ex1 >= READ_A["ex1"] and ok_years >= READ_A["years"]:
        return "A"
    return "B"


def norm_bets(bets) -> list[tuple]:
    """買い目の並びによらない比べ方(馬単だけ順を保つ)。"""
    return sorted((bt, tuple(hs) if bt in ORDERED_BET_TYPES else tuple(sorted(hs))) for bt, hs in bets)


def compare_live(preds: list[dict], rows: dict, v2) -> dict:
    """記録済みの予想2 の買い目(形と馬)と、この道具の計算が合う件数。払戻・着順は使わない。"""
    c: Counter = Counter()
    for p in preds:
        c["preds"] += 1
        if not p["plan_json"]:
            c["pred_without_plan"] += 1
            continue
        c["with_plan"] += 1
        row = rows.get(p["race_id"])
        mine = v2.plan(row) if row is not None else None
        if mine is None:
            c["not_in_dataset" if row is None else "no_plan"] += 1
            continue
        plan = json.loads(p["plan_json"])
        same_rule = plan.get("rule") == mine["rule"]
        same_bets = norm_bets((b["type"], b["horses"]) for b in plan["bets"]) == norm_bets(mine["bets"])
        c["compared"] += 1
        c["rule_match"] += int(same_rule)
        c["match"] += int(same_rule and same_bets)
        c["verdict_match"] += int((p["verdict"] or "") == mine["verdict"])
    return dict(c)


# ---- 精算と集計 ------------------------------------------------------------------------------------

def settle(bets: list[tuple[str, tuple[int, ...]]], pay: dict[tuple[str, str], int]) -> int:
    return sum(pay.get(pay_key(bt, nums), 0) or 0 for bt, nums in bets)


class Cell:
    """開催日 → [購入, 払戻]、レース数、当たったレース(払戻の合計・日・race_id・購入)。"""

    def __init__(self):
        self.stake: dict[str, float] = defaultdict(float)
        self.ret: dict[str, float] = defaultdict(float)
        self.n = 0
        self.hits: list[tuple[int, str, str, int]] = []

    def put(self, d: str, rid: str, stake: int, yen: int | None):
        """yen = None は件数だけ(払戻の額に触れない)。"""
        self.n += 1
        if yen is None:
            return
        self.stake[d] += stake
        self.ret[d] += yen
        if yen > 0:
            self.hits.append((yen, d, rid, stake))

    def out(self) -> dict:
        stake, ret = sum(self.stake.values()), sum(self.ret.values())
        res = {"n": self.n, "stake": int(stake), "ret": int(ret), "hit_races": len(self.hits), "roi": None}
        if not stake:
            return res
        b = p116.boot_ratio(self.ret, self.stake, np.random.default_rng(SEED), N_BOOT)
        hs = sorted(self.hits, reverse=True)

        def without(k: int) -> float | None:  # 払戻の大きい k レースを点数ごと外す
            s = stake - sum(h[3] for h in hs[:k])
            return (ret - sum(h[0] for h in hs[:k])) / s if s else None

        res.update({"roi": ret / stake, "lo": b["ci95"][0], "hi": b["ci95"][1], "n_days": b["n_days"], "hit_rate": len(hs) / self.n,
                    "max_hit": hs[0][0] if hs else 0, "max_hit_share": (hs[0][0] / ret) if hs and ret else None,
                    "roi_ex1": without(1), "roi_ex3": without(3),
                    "hit_median": int(np.median([h[0] for h in hs])) if hs else None, "top3": [list(h[:3]) for h in hs[:3]]})
        return res


def tally(decided: list[dict], pays: dict[str, dict] | None, ref: list[dict] | None = None) -> dict[str, Cell]:
    """セルに振り分ける。pays = None は件数だけ。ref は参考の版(今の運用の姿)の決め。"""
    cells = {nm: Cell() for nm in cell_names()}
    for d in ref or ():
        pay = pays.get(d["rid"], {}) if pays is not None else None
        day, rid = d["date"], d["rid"]
        yen = settle(d["bets"], pay) if pay is not None else None
        for nm in ref_cells_for(d["rule"], day[:4]):
            cells[nm].put(day, rid, STAKE * len(d["bets"]), yen)
        if d["rule"] == "trio" and d["mkt"]:
            cells["ref_mkt_trio"].put(day, rid, STAKE * len(d["mkt"]), settle(d["mkt"], pay) if pay is not None else None)
    for d in decided:
        pay = pays.get(d["rid"], {}) if pays is not None else None
        day, rid = d["date"], d["rid"]
        yen = settle(d["bets"], pay) if pay is not None else None
        for nm in cells_for(d["rule"], d["verdict"], day[:4]):
            cells[nm].put(day, rid, STAKE * len(d["bets"]), yen)
        if d["rule"] == "exacta":
            for bt, nums in d["bets"]:
                cells[f"type:{bt}"].put(day, rid, STAKE, settle([(bt, nums)], pay) if pay is not None else None)
        if d["mkt"]:
            cells[f"mkt_{d['rule']}"].put(day, rid, STAKE * len(d["mkt"]), settle(d["mkt"], pay) if pay is not None else None)
    return cells


def main_readings(outs: dict[str, dict], which: tuple = MAINS) -> dict:
    """主(which = REFS なら参考の版)の値と、設計 2.3 の決まりで機械的に付けた読み。結論の読みは主で言う。"""
    res = {}
    for label, nm in which:
        c = outs[nm]
        years = {y: outs[f"{nm}@{y}"].get("roi") for y in YEARS}
        res[label] = {"cell": nm, "n": c["n"], "stake": c["stake"], "hit_races": c["hit_races"], "roi": c.get("roi"), "lo": c.get("lo"),
                      "hi": c.get("hi"), "roi_ex1": c.get("roi_ex1"), "roi_ex3": c.get("roi_ex3"), "max_hit": c.get("max_hit"),
                      "max_hit_share": c.get("max_hit_share"), "years": years,
                      "reading": reading(c.get("roi"), c.get("hi"), c.get("roi_ex1"), list(years.values()))}
    return res


# ---- 守り・読み込み・実行 --------------------------------------------------------------------------

def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def config_check() -> dict:
    """G2: 凍結の 2 つのファイルの sha256 が model_freeze.json の値と同じか。"""
    frozen = json.loads(FREEZE.read_text(encoding="utf-8"))["main"]["config_sha256"]
    got = {p.name: sha_of(p) for p in (MODEL_PATH, RULES_PATH)}
    return {"sha256": got, "same_as_freeze": all(frozen.get(k) == v for k, v in got.items())}


def shares(st: dict) -> dict:
    def sh(a: str, b: str) -> float:
        return st.get(a, 0) / st[b] if st.get(b) else 0.0
    out = {"trio_rows": sh(f"rows:{TRIO}", "planned")}
    out.update({f"key:{bt}": sh(f"key_ok:{bt}", f"key_checked:{bt}") for bt in KEY_TYPES})
    return out


def guards(window: dict, decided: list[dict], st: dict, cfg: dict, live: dict) -> dict:
    dates = [d["date"] for d in decided]
    sh = shares(st)
    compared, with_plan = live.get("compared", 0), live.get("with_plan", 0)
    return {"G1 読んだ日付・数えた日付": bool(dates and window["min_date"] and LOAD[0] <= window["min_date"] and window["max_date"] <= LOAD[1]
                                  and PERIOD[0] <= min(dates) and max(dates) <= PERIOD[1]),
            "G2 凍結のファイルの sha256": cfg["same_as_freeze"],
            "G3 3連複 の払戻の行・組番の書き方": sh["trio_rows"] >= G_ROWS and all(sh[f"key:{bt}"] >= G_KEY for bt in KEY_TYPES),
            "G4 記録済みの買い目と一致": bool(with_plan and compared / with_plan >= G_LIVE_COVER and live.get("match", 0) / compared >= G_LIVE),
            "G4b 作り直しの特徴量が元と同じ": bool(st.get("ref:rebuild_races") and st.get("ref:rebuild_same") == st["ref:rebuild_races"]
                                       and live.get("rebuild_races") and live.get("rebuild_same") == live["rebuild_races"])}


def code_hash() -> str:
    return sha_of(Path(__file__))


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip() or None
    except OSError:
        return None


def load(v2, with_yen: bool) -> tuple[dict, list[dict], dict, dict | None, list[dict], dict]:
    """過去の DB から数えるレースの決め(主と参考の版)を作る。with_yen = False は払戻の額の列を読まない。"""
    conn = dw.load_window(*LOAD)
    try:
        window = dw.describe(conn, *LOAD)
        rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
        keys: dict[str, set] = defaultdict(set)
        for rid, bt, comb in conn.execute("SELECT race_id, bet_type, combination FROM payouts"):
            keys[rid].add((bt, comb))
        decided, st = decide(rows, v2, keys)
        base = {r.race_id: r for r in rows if PERIOD[0] <= r.date <= PERIOD[1]}
        ref_rows, rb, rides = rebuild(conn, base, set(MISMATCH), *PERIOD)
        if not rides:
            raise SystemExit("該当の騎手の騎乗が 0。騎手 ID の形を確かめる。止める")
        ref_decided, ref_st = decide([ref_rows[r.race_id] for r in rows if r.race_id in ref_rows], v2, keys)
        st.update({f"ref:{k}": v for k, v in {**ref_st, **rb}.items()})
        ref_info = {"rides": rides, "plan_diff": plan_diff(decided, ref_decided)}
        pays = None
        if with_yen:
            pays = defaultdict(dict)
            want = {d["rid"] for d in decided} | {d["rid"] for d in ref_decided}
            for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts"):
                if rid in want:
                    pays[rid][(bt, comb)] = yen
    finally:
        conn.close()
    return window, decided, st, pays, ref_decided, ref_info


def live_check(v2) -> dict:
    """G4: 同じ計算を keiba.db(読み取り専用)に当て、10/03〜11/08 の記録済みの予想2 の買い目と比べる。払戻は読まない。

    比べる相手は MISMATCH の騎手を引けない扱いにした作り直し(運用の再現)。DB の名前のままの一致は db_names に並べる。
    """
    import confirm_report as cr
    from keiba_ai.tracking import select_predictions

    conn = sqlite3.connect(f"file:{dw.MAIN_DB.as_posix()}?mode=ro", uri=True)
    try:
        base = {r.race_id: r for r in m2.build_dataset(conn, HorseRaceAdvisor().score) if LIVE[0] <= r.date <= LIVE[1]}
        ref_rows, rb, rides = rebuild(conn, base, set(MISMATCH), *LIVE)
        cr.cap_predictions(conn, LIVE[1])
        preds = [dict(p) for p in select_predictions(conn, "v2", LIVE[0], "batch")]
    finally:
        conn.close()
    return {"period": list(LIVE), "dataset_races": len(base), **compare_live(preds, ref_rows, v2), **rb, "rides": rides,
            "db_names": compare_live(preds, base, v2)}


def counts_of(v2, window: dict, decided: list[dict], st: dict, cfg: dict, live: dict, ref_decided: list[dict], ref_info: dict) -> dict:
    return {"load": list(LOAD), "period": list(PERIOD), "window": window, "model": v2.info, "config_sha256": cfg["sha256"],
            "stages": st, "shares": shares(st), "live": live, "guards": guards(window, decided, st, cfg, live),
            "mismatch": MISMATCH, "ref": ref_info,
            "n_cells": len(cell_names()), "n_diffs": len(DIFFS), "cells": {nm: c.n for nm, c in tally(decided, None, ref_decided).items()},
            "input_sha256": input_hash(decided, ref_decided), "code_sha256": code_hash()}


def brief_counts(cnt: dict) -> list[str]:
    c, lv = cnt["cells"], cnt["live"]

    def names(rides: dict) -> str:
        return " ".join(f"{MISMATCH[j][0]} {n}" for j, n in sorted(rides.items(), key=lambda x: -x[1]))
    lines = [f"読んだ日付 {cnt['window']['min_date']}〜{cnt['window']['max_date']}・行 {cnt['window']['rows']}", f"段 {cnt['stages']}",
             "割合 " + " ".join(f"{k} {v:.4f}" for k, v in cnt["shares"].items()),
             f"記録済みの買い目との比べ(運用の再現){ {k: v for k, v in lv.items() if k not in ('rides', 'db_names')} }",
             f"  DB の名前のままの一致 {lv['db_names']}", f"  10/03〜11/08 の該当の騎乗 {names(lv['rides'])}"]
    lines += [f"{'OK ' if ok else 'NG '}{k}" for k, ok in cnt["guards"].items()]
    lines.append(f"数えるレース {c['all']}・3連複 6 点の形 {c['trio']}({' '.join(str(c[f'trio@{y}']) for y in YEARS)})"
                 f"・ワイド 2 点 {c['default']}・馬単と馬連 {c['exacta']}・人気順 3連複 {c['mkt_trio']}・ワイド {c['mkt_default']}")
    lines.append(f"参考(今の運用の姿) 数えるレース {c['ref_all']}・3連複 6 点の形 {c['ref_trio']}"
                 f"({' '.join(str(c[f'ref_trio@{y}']) for y in YEARS)})・人気順 3連複 {c['ref_mkt_trio']}・主との比べ {cnt['ref']['plan_diff']}")
    lines.append(f"  2021〜2023 の該当の騎乗 {names(cnt['ref']['rides'])}")
    lines.append(f"セル {cnt['n_cells']} + 差 {cnt['n_diffs']}・並び {cnt['input_sha256'][:12]}・道具 {cnt['code_sha256'][:12]}")
    return lines


def brief(res: dict) -> list[str]:
    def pct(v) -> str:
        return "—" if v is None else f"{v * 100:.1f}%"
    lines = []
    for label, m in {**res["main"], **res["ref_main"]}.items():
        ys = " ".join(f"{y} {pct(r)}" for y, r in m["years"].items())
        lines.append(f"{label}: {pct(m['roi'])} [{pct(m['lo'])}, {pct(m['hi'])}] {m['n']}R・当たり {m['hit_races']}R・最大 {m['max_hit']} 円"
                     f"・1 レース除く {pct(m['roi_ex1'])}・3 レース除く {pct(m['roi_ex3'])}・年 {ys} → 読み {m['reading']}")
    for nm, c in res["cells"].items():
        if "@" not in nm and nm not in ("trio", "all", "ref_trio", "ref_all"):
            lines.append(f"  {nm}: {pct(c.get('roi'))} [{pct(c.get('lo'))}, {pct(c.get('hi'))}] {c['n']}・当たり {c['hit_races']}"
                         f"・1 レース除く {pct(c.get('roi_ex1'))}")
    for k, x in res["diffs"].items():
        if "point" in x:
            lines.append(f"差 {k}: {x['point'] * 100:+.1f}pt [{x['ci95'][0] * 100:+.1f}, {x['ci95'][1] * 100:+.1f}]")
    return lines


def run(counts_only: bool) -> int:
    LOG.mkdir(parents=True, exist_ok=True)
    prev = None
    if not counts_only:
        if OUT.exists():
            raise SystemExit(f"{OUT} があるので止める(1 回だけ)")
        if not COUNTS.exists():
            raise SystemExit("先に --counts を回す")
        prev = json.loads(COUNTS.read_text(encoding="utf-8"))
        if not all(prev["guards"].values()):
            raise SystemExit("counts の守りが外れている。--run はしない")
        if prev["code_sha256"] != code_hash():
            raise SystemExit("counts の後に道具が変わった。--counts からやり直す")
    cfg = config_check()
    v2 = V2()
    window, decided, st, pays, ref_decided, ref_info = load(v2, with_yen=not counts_only)
    live = live_check(v2) if counts_only else prev["live"]  # 作りの確かめは counts のときだけ(道具が同じなら結果も同じ)
    cnt = counts_of(v2, window, decided, st, cfg, live, ref_decided, ref_info)
    meta = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "git_head": git_head()}
    if counts_only:
        COUNTS.write_text(json.dumps({**meta, **cnt}, ensure_ascii=False, indent=1), encoding="utf-8")
        for ln in brief_counts(cnt):
            print(ln)
        return 0 if all(cnt["guards"].values()) else 1
    differ = [k for k in SAME_KEYS if cnt[k] != prev[k]]
    if differ or not all(cnt["guards"].values()):
        raise SystemExit(f"counts と一致しない({differ})か守りが外れた。結果は書かない")
    cells = tally(decided, pays, ref_decided)
    for nm, c in cells.items():
        if c.n != cnt["cells"][nm]:
            raise SystemExit(f"{nm}: 精算の件数が counts と違う。結果は書かない")
    outs = {nm: c.out() for nm, c in cells.items()}
    diffs = {f"{a} - {b}": p116.boot_diff(cells[a].ret, cells[a].stake, cells[b].ret, cells[b].stake, np.random.default_rng(SEED), N_BOOT)
             for a, b in DIFFS}
    res = {**meta, **cnt, "counts_made_at": prev["made_at"], "seed": SEED, "n_boot": N_BOOT,
           "note": "記述(仮説の検定ではない)。良さそうな値は、セル n_cells + 差 n_diffs 本の中の 1 本。「除く」はそのレースを点数ごと外した値。"
                   "結論の読みは main(DB の名前の版)。ref_main は今の運用の姿(MISMATCH の騎手の成績を引けない)の参考で、"
                   "当時の出馬表の書き方は確認できない(名前の形からの見立て)。",
           "main": main_readings(outs), "ref_main": main_readings(outs, REFS), "diffs": diffs, "cells": outs}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for ln in brief(res):
        print(ln)
    return 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(errors="replace")
    if "--counts" in sys.argv:
        raise SystemExit(run(True))
    if "--run" in sys.argv:
        raise SystemExit(run(False))
    print(__doc__)
