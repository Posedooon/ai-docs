"""phase286 馬場で予想2 の成績を分け、馬場の材料を足し直す(中央 2021〜24、記述と探索)。
設計 reports/phase286_going_design.md(v1.3)。測るだけで、モデル・画面・cli.py・model_v2.json は変えない。

- 主 1(記述): 凍結の予想2(config/model_v2.json の重み・tau・lam2・lam3。読むだけ)を build_dataset の行に当てる。
  期間は 2021-01-01〜2024-03-29(重みの当てはめ 2024-03-30〜 より前)。◎ = 3着内の見込みが最大(同じなら勝つ見込みの高い方、
  それも同じなら馬番の小さい方)。d = [◎ が 3着内] − [1 番人気(確定単勝オッズ最小、同じなら馬番の小さい方)が 3着内]。
  D = 芝ダ × 暦の月の層の中の(道悪の d の平均 − 良の d の平均)を、層の道悪のレース数で重み付けした平均(道悪か良が無い層は外す)。
  区間は開催日ブロック 10,000 回・seed 0 の 95%(層の外し方と重みは引き直しごとに当て直す)。致命的の線 L は l.json から読む。
- 主 2(探索): (0v) = 予想2 の 41(市場の項なし)。Δv = LL(0v) − LL(0v + 馬場の群 9 個)(3着内の二値の対数損失、1 頭あたり)。
  主の切り口は道悪の行(DB の馬場で決めた 1 つの印を全部の版に使う)。副 a proxy="first"・副 b 市場あり・副 c 雨の項。
  当てはめ・折・区間・守りは phase284 と同じ。2025 以降と取り置きは読まない。

  uv run python scripts/phase286_going.py --counts       件数・構成・突き合わせ・R²・M・D の幅の見込み(成績は出さない。1 回だけ)
  uv run python scripts/phase286_going.py --set-l <pt>   致命的の線 L(pt)を固定(counts の後・台帳の開始の行の前。1 回だけ)
  uv run python scripts/phase286_going.py --dev          主 1・主 2 を 1 回だけ(counts.json と l.json が要る)
  --counts・--dev の後ろに --off-hours を付けると、土日・21:30〜07:30 でも動かす(ユーザーの指示のときだけ。夜はパドックの
  夜の処理を先に data/paddock/STOP で止めておく。確約の残り 6GB は同じく見る。使ったことは出力の guard に残る)。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import m003_group_compare as mg  # noqa: E402
import phase283_web_ideas as g283  # noqa: E402
import v3_features as v3f  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.probabilities import apply_temperature, compute_finish_probabilities  # noqa: E402

THIS = Path(__file__).resolve()
LOAD = ("2020-01-01", "2024-12-31")
MAIN1 = ("2021-01-01", "2024-03-29")  # 予想2 の重みの当てはめ(2024-03-30〜)より前だけ
BASE_P = ("2021-01-01", "2022-12-31")
EVAL_YEARS = ("2023", "2024")
OUT_DIR = ROOT / "reports" / "phase286_logs"
PADDOCK_STOP = ROOT / "data" / "paddock" / "STOP"
CODE_FILES =(THIS, ROOT / "scripts" / "m003_group_compare.py", ROOT / "scripts" / "db_window.py",
              ROOT / "scripts" / "hist_recheck.py", ROOT / "scripts" / "phase283_web_ideas.py",
              ROOT / "scripts" / "v3_features.py")

SURFACES = ("芝", "ダート")
GOOD = "良"
WET = v3f.WET  # 稍重・重・不良
RAIN = ("雨", "小雨")
GROUPS = ("良", "稍重", "重不良")
G_NAMES = tuple(f"g_{n}" for n in v3f.GOING_FEATURES)
GF_NAMES = tuple(f"gf_{n}" for n in v3f.GOING_FEATURES)
WDT = v3f.GOING_FEATURES.index("wet_diff_today")
FEATS = tuple(mg.FEATS)
VERSIONS = {"v0": (False, FEATS, ()), "v0_going": (False, FEATS, G_NAMES), "v0_going_first": (False, FEATS, GF_NAMES),
            "m0": (True, FEATS, ()), "m0_going": (True, FEATS, G_NAMES),
            "v0_going_rain": (False, FEATS, G_NAMES + ("rain",))}
COMPARE = {"main2": ("v0", "v0_going"), "sub_a_first": ("v0", "v0_going_first"),
           "sub_b_market": ("m0", "m0_going"), "sub_c_rain": ("v0_going", "v0_going_rain")}  # (比べる相手, 版)
SLICES = ("道悪", "良", "全体", "雨")
FOLDS = (("eval_2023", ["2021", "2022", "2024"], "2023"), ("eval_2024", ["2021", "2022", "2023"], "2024"),
         ("sens_2021_22_to_2023", ["2021", "2022"], "2023"), ("sens_2022_23_to_2024", ["2022", "2023"], "2024"))  # phase284 と同じ
EVAL_OF = {name: ev for name, _, ev in FOLDS}
N_CHECK_DATES, N_CHECK_PER_DATE = 4, 5
RENAME_SHARE = 0.10
NAME_MAIN1 = "凍結の予想2"
NAME_MAIN1_ALT = "予想2 の材料と重みで作り直した予想"
SIM_SEEDS = (0, 1, 2)
NEXT = {  # 設計 2 章「読みと次の手」(run の前に固定)
    ("致命的な崩れ", "P-有望"): "予想2 に馬場の群を足した表示用の版の設計。画面を替えるかはユーザーの決定(研究方針 15.5 の形)。当日の馬場の取り方も",
    ("致命的な崩れ", "それ以外"): "崩れているが、この材料では直らない → 別の形を相談",
    ("致命的な崩れは無い", "P-有望"): "表示用の版を作るかを相談",
    ("致命的な崩れは無い", "それ以外"): "今回のデータからは、道悪で予想2 が大きく崩れているとは言えず、馬場の材料で良くなる分も確認できない"
                                     " → 画面に馬場別の成績を出すか(表示だけ)を聞く",
    ("判定できない", "P-有望"): "区間の幅と並べて相談(前向きに数えるかを含む)",
    ("判定できない", "それ以外"): "区間の幅と並べて相談",
}


# ---- 群と層(結果は使わない)--------------------------------------------------------------------

def is_wet(going: str | None) -> bool:
    return going in WET


def going_group(going: str | None) -> str | None:
    """馬場の群。欠け・想定外の表記は None(群の集計から外し、全体には入れる)。"""
    if going == GOOD:
        return "良"
    if going == "稍重":
        return "稍重"
    if going in ("重", "不良"):
        return "重不良"
    return None


def group_keys(surface: str | None, going: str | None) -> list[str]:
    """そのレースが入る集計の名前。全体には必ず入り、道悪・良と芝ダ × 群は馬場と芝ダが分かるときだけ。"""
    g = going_group(going)
    if g is None or surface not in SURFACES:
        return ["全体"]
    return ["全体", "道悪" if is_wet(going) else "良", f"{surface}・{g}"]


def tally(surfaces, goings, weights=None) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for i, (s, g) in enumerate(zip(surfaces, goings)):
        for k in group_keys(s, g):
            out[k] += 1 if weights is None else int(weights[i])
    return dict(out)


def group_masks(rows: list[dict]) -> dict[str, np.ndarray]:
    names = ["全体", "道悪", "良"] + [f"{s}・{g}" for s in SURFACES for g in GROUPS]
    keys = [set(group_keys(r["surface"], r["going"])) for r in rows]
    return {n: np.array([n in k for k in keys], dtype=bool) for n in names}


def stratum_of(surface: str | None, date: str) -> tuple | None:
    """層 = 芝ダ × 暦の月(1〜12、年をまたいでまとめる)。"""
    return (surface, int(date[5:7])) if surface in SURFACES else None


def rain_term(wet_diff_today: float, going: str | None, weather: str | None) -> float:
    """雨の項 = 天候が雨・小雨のときだけ「道悪の平均 − 良の平均」(wet_diff_today の向きを外した値)、ほかは 0。
    wet_diff_today は今日の馬場が道悪なら +1・良なら −1 を掛けた値なので、それで割り戻す。今日の馬場が欠けると向きが 0 で
    戻せないので 0(counts で数える)。"""
    if weather not in RAIN:
        return 0.0
    if is_wet(going):
        return float(wet_diff_today)
    if going == GOOD:
        return -float(wet_diff_today)
    return 0.0


def main1_rows(races: list[dict]) -> list[dict]:
    """主 1 の行: 予想2 の重みを当てはめた期間より前(MAIN1)のレースだけ。"""
    return [r for r in races if MAIN1[0] <= r["date"] <= MAIN1[1]]


# ---- 主 1 の量 ----------------------------------------------------------------------------------

def cells(strata, goings, values, blocks=None, nb: int = 1) -> tuple[np.ndarray, list]:
    """層 × (道悪・良) の値の和と件数。形は (4, ブロック, 層) = [道悪の和, 道悪の数, 良の和, 良の数]。層や馬場の欠けは入れない。"""
    keys = sorted({s for s in strata if s is not None})
    pos = {s: i for i, s in enumerate(keys)}
    out = np.zeros((4, nb, len(keys)))
    b = np.zeros(len(values), dtype=int) if blocks is None else blocks
    for i, (s, g, v) in enumerate(zip(strata, goings, values)):
        if s is None:
            continue
        k = 0 if is_wet(g) else 2 if g == GOOD else None
        if k is None:
            continue
        out[k, b[i], pos[s]] += float(v)
        out[k + 1, b[i], pos[s]] += 1.0
    return out, keys


def d_stat(sw, nw, sg, ng):
    """層ごとの和と件数(最後の軸が層)から D。道悪か良が無い層は外し、重みは層の道悪のレース数。"""
    ok = (nw > 0) & (ng > 0)
    w = np.where(ok, nw, 0.0)
    diff = np.where(ok, sw / np.where(ok, nw, 1.0) - sg / np.where(ok, ng, 1.0), 0.0)
    tot = w.sum(axis=-1)
    return np.where(tot > 0, (w * diff).sum(axis=-1) / np.where(tot > 0, tot, 1.0), np.nan)


def stratified_d(surfaces, dates, goings, values) -> float:
    c, _ = cells([stratum_of(s, d) for s, d in zip(surfaces, dates)], goings, values)
    return float(d_stat(*c.sum(axis=1)))


def boot_stratified(strata, goings, values, blocks, nb: int, n_boot: int = mg.N_BOOT, seed: int = mg.SEED) -> dict:
    """D の開催日ブロックのブートストラップ(分位点)。層の外し方と重みは引き直しごとに当て直す。"""
    c, keys = cells(strata, goings, values, blocks, nb)
    tot = c.sum(axis=1)
    ok = (tot[1] > 0) & (tot[3] > 0)
    rng = np.random.default_rng(seed)
    stats = np.empty(n_boot)
    done = 0
    while done < n_boot:
        k = min(1000, n_boot - done)
        cnt = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=k).astype(float)
        stats[done:done + k] = d_stat(*(cnt @ c[j] for j in range(4)))
        done += k
    fin = stats[np.isfinite(stats)]
    return {"est": float(d_stat(*tot)), "ci95": [float(np.quantile(fin, 0.025)), float(np.quantile(fin, 0.975))],
            "strata_used": int(ok.sum()), "strata_all": len(keys), "wet_races_used": int(tot[1][ok].sum()),
            "good_races_used": int(tot[3][ok].sum()), "strata_dropped": [list(keys[i]) if isinstance(keys[i], tuple) else keys[i]
                                                                         for i in np.flatnonzero(~ok)],
            "boot_nan": int((~np.isfinite(stats)).sum())}


def read_main1(est: float, ci: list[float], L_pt: float) -> str:
    """設計 2 章の 3 段。L は pt(D は割合なので 100 で割る)。"""
    L = L_pt / 100
    if ci[0] > -L:
        return "致命的な崩れは無い"
    if ci[1] < 0 and est <= -L:
        return "致命的な崩れ"
    return "判定できない"


def main2_label(fold_wet: list[float], pooled_wet: dict, M: float, fold_all: list[float], sub_a_wet: float) -> dict:
    """P-有望 = 道悪の行の Δv が 2 折とも正・まとめた点 ≥ M・区間の下端 > 0。当たったときだけ歯止め
    (全体の Δv が 2 折とも負でない、かつ副 a の道悪の行の Δv が正)を見て、外れたら P-待機。"""
    promising = all(v is not None and v > 0 for v in fold_wet) and pooled_wet["est"] >= M and pooled_wet["ci95"][0] > 0
    if not promising:
        return {"label": "それ以外", "promising_rule": False, "brake_ok": None}
    brake = all(v is not None and v >= 0 for v in fold_all) and sub_a_wet > 0
    return {"label": "P-有望" if brake else "P-待機", "promising_rule": True, "brake_ok": bool(brake)}


def next_step(main1: str, label2: str) -> str:
    if label2 == "P-待機":
        return "表示用の版を作るかを相談(歯止めを外れた)"
    return NEXT[(main1, label2)]


# ---- データ ------------------------------------------------------------------------------------

def frozen_v2():
    """凍結の予想2(読むだけ)。主 1 の終わりが重みの当てはめの始めより前か、特徴量の名前が 41 と合うかを確かめる。"""
    art = m2.load_artifact()
    if art is None:
        raise RuntimeError("config/model_v2.json を読めない")
    if not MAIN1[1] < art.train_period[0]:
        raise RuntimeError(f"主 1 の終わり {MAIN1[1]} が予想2 の重みの当てはめの始め {art.train_period[0]} より前でない")
    model = m2.model_from_artifact(art)
    names = list(m2.FEATURE_NAMES)
    if sorted(model.feature_names) != sorted(names) or len(set(model.feature_names)) != len(names):
        raise RuntimeError("予想2 の特徴量の名前が build_dataset の 41 と合わない")
    idx = [names.index(n) for n in model.feature_names]  # cli.py と同じく、モデルに保存した並びで入力を作る
    return model, idx, dict(art.calibration), {"train_period": list(art.train_period), "fitted_at": art.fitted_at}


def v2_probs(r: dict, model, idx: list[int], cal: dict) -> tuple[np.ndarray, np.ndarray]:
    """本番(cli.predict_race)と同じ順: 勝つ見込み → 温度 → 1・2・3着の見込み。"""
    row = r["row"]
    raw = dict(zip(row.keys, model.win_probabilities(row.X[:, idx]).tolist()))
    fp = compute_finish_probabilities(apply_temperature(raw, cal.get("tau", 1.0)), cal.get("lam2", 1.0), cal.get("lam3", 1.0))
    return np.array([fp.win[k] for k in row.keys]), np.array([fp.top3[k] for k in row.keys])


def pick_honmei(p3, pw, nums) -> int:
    return min(range(len(p3)), key=lambda i: (-p3[i], -pw[i], nums[i]))


def pick_favorite(odds, nums) -> int:
    return min(range(len(odds)), key=lambda i: (odds[i], nums[i]))


def first_goings(conn) -> dict:
    """同じ日・場・芝ダの最初のレースの馬場。v3_features.going_features の first と同じ作り(障害も含めて date・race_id の順)。"""
    first: dict = {}
    for rid, d, tc, surf, cond in conn.execute("SELECT race_id, date, track_code, surface, track_condition FROM races "
                                               "WHERE date IS NOT NULL AND date <= ? ORDER BY date, race_id", (LOAD[1],)):
        first.setdefault((d, tc or rid[4:6], surf), cond)
    return first


def attach(races: list[dict], meta: dict, first: dict, going: dict, going_f: dict) -> None:
    for r in races:
        row = r["row"]
        rid = row.race_id
        tc, tn, w = meta.get(rid, (None, None, None))
        r["track"], r["weather"] = tn or tc or rid[4:6], w
        r["first_going"] = first.get((r["date"], tc or rid[4:6], r["surface"]))
        G = np.array([going.get((rid, k), v3f.GOING_DEFAULT) for k in row.keys], dtype=float)
        GF = np.array([going_f.get((rid, k), v3f.GOING_DEFAULT) for k in row.keys], dtype=float)
        ext = {n: G[:, i] for i, n in enumerate(G_NAMES)}
        ext.update({n: GF[:, i] for i, n in enumerate(GF_NAMES)})
        ext["rain"] = np.array([rain_term(G[j, WDT], r["going"], w) for j in range(r["n"])])
        r["ext"] = ext
        r["going_default"] = sum(1 for k in row.keys if (rid, k) not in going)


def attach_main1(races: list[dict], model, idx: list[int], cal: dict) -> None:
    for r in main1_rows(races):
        pw, p3 = v2_probs(r, model, idx, cal)
        nums = [int(r["row"].horse_numbers[k]) for k in r["row"].keys]
        r["v2_pw"], r["v2_p3"] = pw, p3
        r["hon"], r["fav"] = pick_honmei(p3, pw, nums), pick_favorite(r["odds"], nums)


def place_payouts(conn, races: list[dict]) -> None:
    """主 1 の行の ◎ の複勝の払戻(円、1 点 100 円)を r["place_hon"] に入れる(--dev の副だけ)。"""
    rows = main1_rows(races)
    want = {r["row"].race_id for r in rows}
    pay: dict = defaultdict(float)
    for rid, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type = '複勝'"):
        if rid in want and str(comb).strip().isdigit():
            pay[(rid, int(comb))] += float(yen or 0)
    for r in rows:
        k = r["row"].keys[r["hon"]]
        r["place_hon"] = pay.get((r["row"].race_id, int(r["row"].horse_numbers[k])), 0.0)


def path_check(conn, races: list[dict]) -> dict:
    """突き合わせ: 2023 の 4 日 × 5 レース(seed 0)で、build_dataset の行の 41 の値と本番の経路(build_history →
    features_for_race)の値が合うか。同じ窓の写しの上で経路の違いだけを見る。合わない馬が 1 割を超えたら主 1 の呼び名を替える。"""
    rows23 = [r for r in races if r["year"] == "2023"]
    dates = sorted({r["date"] for r in rows23})
    rng = np.random.default_rng(mg.SEED)
    pick = sorted(dates[int(i)] for i in rng.choice(len(dates), size=min(N_CHECK_DATES, len(dates)), replace=False))
    names = list(m2.FEATURE_NAMES)
    n_h = n_bad = n_nokey = 0
    bad: Counter = Counter()
    secs, chosen = [], []
    for d in pick:
        day = sorted((r for r in rows23 if r["date"] == d), key=lambda r: r["row"].race_id)
        rr = [day[int(i)] for i in sorted(rng.choice(len(day), size=min(N_CHECK_PER_DATE, len(day)), replace=False))]
        t0 = time.monotonic()
        hist = m2.build_history(conn, d, exclude_race_ids=frozenset(r["row"].race_id for r in rr))
        secs.append(round(time.monotonic() - t0, 1))
        for r in rr:
            row = r["row"]
            chosen.append(row.race_id)
            race = storage.get_race(conn, row.race_id) or {}
            runners, _ = m2.split_runners(storage.get_entries_for_race(conn, row.race_id))
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in runners]
            feats = dict(zip(keys, hist.features_for_race(race, runners, keys)))
            for j, k in enumerate(row.keys):
                n_h += 1
                f = feats.get(k)
                if f is None:
                    n_bad += 1
                    n_nokey += 1
                    continue
                x = np.array([f[n] for n in names], dtype=float)
                diff = ~np.isclose(x, row.X[j], rtol=1e-9, atol=1e-12, equal_nan=True)
                if diff.any():
                    n_bad += 1
                    bad.update(names[i] for i in np.flatnonzero(diff))
    share = n_bad / max(n_h, 1)
    return {"dates": pick, "race_ids": chosen, "horses": n_h, "mismatch_horses": n_bad, "missing_key": n_nokey,
            "mismatch_share": share, "mismatch_features": bad.most_common(10), "history_sec": secs,
            "name_main1": NAME_MAIN1 if share <= RENAME_SHARE else NAME_MAIN1_ALT}


def prepare(with_payouts: bool, with_check: bool) -> tuple[list[dict], dict, dict | None]:
    model, idx, cal, art = frozen_v2()
    t0 = time.monotonic()
    races, info = mg.load_races()
    t_rows = round(time.monotonic() - t0, 1)
    conn = dw.load_window(*LOAD)
    try:
        meta = {rid: (tc, tn, w) for rid, tc, tn, w in conn.execute("SELECT race_id, track_code, track_name, weather FROM races")}
        first = first_goings(conn)
        ped = v3f.load_pedigree()
        if not ped:
            raise RuntimeError("keiba_extra.db の血統(pedigree)を読めない")
        figs = v3f.collect_figs(conn, LOAD[1])
        going = v3f.going_features(conn, LOAD[1], ped, figs)
        going_f = v3f.going_features(conn, LOAD[1], ped, figs, proxy="first")
        t_going = round(time.monotonic() - t0 - t_rows, 1)
        attach(races, meta, first, going, going_f)
        attach_main1(races, model, idx, cal)
        if with_payouts:
            place_payouts(conn, races)
        check = path_check(conn, races) if with_check else None
    finally:
        conn.close()
    return races, {"load": info, "v2": {**art, "calibration": cal}, "pedigree_horses": len(ped), "fig_runs": len(figs),
                   "going_keys": len(going), "rows_sec": t_rows, "going_sec": t_going}, check


def going_sha(races: list[dict]) -> str:
    """馬場の群・proxy="first"・雨の項の値の sha256(keiba_extra.db の血統は窓のハッシュに入らないので、値で見る)。"""
    h = hashlib.sha256()
    for r in races:
        for n in G_NAMES + GF_NAMES + ("rain",):
            h.update(np.ascontiguousarray(r["ext"][n], dtype=np.float64).tobytes())
    return h.hexdigest()


def main1_sha(rows: list[dict]) -> str:
    """主 1 の ◎・1 番人気・3着内の見込みの sha256。"""
    h = hashlib.sha256()
    for r in rows:
        h.update(f'{r["row"].race_id}:{r["hon"]}:{r["fav"]};'.encode())
        h.update(np.ascontiguousarray(r["v2_p3"], dtype=np.float64).tobytes())
    return h.hexdigest()


# ---- --counts(成績は出さない)---------------------------------------------------------------------

def year_group(rows: list[dict]) -> dict:
    out = {}
    for y in sorted({r["year"] for r in rows}):
        rr = [r for r in rows if r["year"] == y]
        s, g = [r["surface"] for r in rr], [r["going"] for r in rr]
        out[y] = {"races": tally(s, g), "horses": tally(s, g, [r["n"] for r in rr])}
    return out


def _share(vals) -> dict:
    c = Counter(vals)
    n = sum(c.values())
    return {str(k): round(v / n, 4) for k, v in sorted(c.items(), key=lambda kv: str(kv[0]))} if n else {}


def composition(rows: list[dict]) -> dict:
    """道悪・良と芝ダ × 群ごとの、芝ダ・暦の月・クラス・場の割合。"""
    out = {}
    for name, sel in group_masks(rows).items():
        rr = [r for r, s in zip(rows, sel) if s]
        out[name] = {"races": len(rr), "surface": _share(r["surface"] for r in rr), "month": _share(int(r["date"][5:7]) for r in rr),
                     "class": _share(m2.class_bucket(r["row"].conditions) for r in rr), "track": _share(r["track"] for r in rr)}
    return out


def first_diff(rows: list[dict]) -> dict:
    """同じ日・場・芝ダの最初のレースと馬場が違うレースの数と割合(朝の馬場との違いの目安。版は作らない)。"""
    out = {}
    for name, sel in group_masks(rows).items():
        rr = [r for r, s in zip(rows, sel) if s]
        n = sum(1 for r in rr if r["going"] != r["first_going"])
        out[name] = {"races": len(rr), "differs": n, "share": n / len(rr) if rr else None}
    return out


def weather_table(rows: list[dict]) -> dict:
    kinds = Counter(r["weather"] or "欠け" for r in rows)
    cross: dict = defaultdict(int)
    for r in rows:
        cross[f'{"雨・小雨" if r["weather"] in RAIN else "それ以外"} × {going_group(r["going"]) or "馬場の欠け"}'] += 1
    return {"races": len(rows), "kinds": dict(sorted(kinds.items())), "rain_x_going": dict(sorted(cross.items())),
            "rain_term_zero_by_missing_going": sum(1 for r in rows if r["weather"] in RAIN and going_group(r["going"]) is None)}


def honmei_fav_share(rows: list[dict]) -> dict:
    same = np.array([r["hon"] == r["fav"] for r in rows], dtype=float)
    return {name: (float(same[sel].mean()) if sel.any() else None) for name, sel in group_masks(rows).items()}


def r2_on_v2(races: list[dict]) -> dict:
    """馬場の群(と雨の項)を v2 の 41(+ 切片)に最小二乗で回帰した R²(2021〜22 の行。結果は使わない)。"""
    rr = [r for r in races if BASE_P[0] <= r["date"] <= BASE_P[1]]
    X = np.vstack([r["row"].X for r in rr])
    A = np.column_stack([np.ones(len(X)), X])
    out = {}
    for n in G_NAMES + ("rain",):
        v = np.concatenate([r["ext"][n] for r in rr])
        if v.var() <= 0:
            out[n] = {"r2": None, "n": int(len(v))}
            continue
        coef, *_ = np.linalg.lstsq(A, v, rcond=None)
        out[n] = {"r2": float(1 - (v - A @ coef).var() / v.var()), "n": int(len(v))}
    return out


def m_wet(races: list[dict]) -> dict:
    """M = phase284 の作り方(市場だけの版の 3着内の見込み、評価 2023・2024 の 2 折)を道悪の行の馬だけに当てる。"""
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    ps = []
    for _name, tr_years, ev in FOLDS[:2]:
        res = mg.fit_version([r for r in races if r["year"] in tr_years], by_year[ev], (True, ()))
        ps += [p for p, r in zip(res["p3"], by_year[ev]) if is_wet(r["going"])]
    out = mg.m_threshold(np.concatenate(ps))
    out["M_x1000"] = out["M"] * 1000
    return out


def sim_width(rows: list[dict]) -> dict:
    """D の区間の幅の見込み。予想2 の勝つ見込み(温度の後)で 1〜3 着を引き直した結果に、本番と同じ D と開催日ブロックの区間を
    当てる(実際の着順は使わない。◎ が 1 番人気なら d は 0)。同じ日のレースの相関を入れていないので幅は小さめ(目安の下限)。"""
    strata = [stratum_of(r["surface"], r["date"]) for r in rows]
    goings = [r["going"] for r in rows]
    blocks, nb = mg.day_blocks([r["date"] for r in rows])
    widths = []
    for s in SIM_SEEDS:
        rng = np.random.default_rng(s)
        d = np.empty(len(rows))
        for i, r in enumerate(rows):
            top = set(np.argsort(-(np.log(np.clip(r["v2_pw"], 1e-300, None)) + rng.gumbel(size=r["n"])))[:3].tolist())
            d[i] = float(r["hon"] in top) - float(r["fav"] in top)
        b = boot_stratified(strata, goings, d, blocks, nb)
        widths.append((b["ci95"][1] - b["ci95"][0]) * 100)
    return {"widths_pt": widths, "mean_width_pt": float(np.mean(widths)), "mean_half_width_pt": float(np.mean(widths)) / 2,
            "seeds": list(SIM_SEEDS)}


def code_hashes() -> dict:
    return {p.name: mg._sha(p) for p in CODE_FILES}


def git_dirty() -> bool:
    try:
        paths = ["src", "config"] + [str(p.relative_to(ROOT)) for p in CODE_FILES]
        out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return bool(out.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def _write(name: str, obj) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def resource_guard(off_hours: bool, now: datetime | None = None) -> dict:
    """phase283 の guard_resources(土日・21:30〜07:30・確約の残り 6GB 未満で止まる)。off_hours はユーザーの指示のときだけで、
    土日と夜の止めを外す代わりに、夜はパドックの夜の処理が STOP で止めてあることを求める。確約の残りは同じく見る。"""
    if not off_hours:
        return g283.guard_resources(now)
    now = now or datetime.now(g283.p.JST)
    night = not (g283.QUIET_FROM <= now.time() < g283.QUIET_TO)
    if night and not PADDOCK_STOP.exists():
        raise SystemExit("夜に動かすときは、先にパドックの夜の処理を data/paddock/STOP で止める")
    free = g283.commit_free_gb()
    if free is not None and free < g283.MIN_COMMIT_GB:
        raise SystemExit(f"確約の残りが {free}GB(< {g283.MIN_COMMIT_GB}GB)。他の重い処理が終わってから")
    return {"checked_at": now.isoformat(timespec="seconds"), "commit_free_gb": free, "off_hours": True,
            "weekend": now.weekday() >= 5, "night": night, "paddock_stop": PADDOCK_STOP.exists()}


def _guards(off_hours: bool = False) -> dict:
    if git_dirty():
        raise RuntimeError("使うコード(src・config・この道具・M003・db_window・hist_recheck・phase283・v3_features)に未コミットの変更があります")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    return resource_guard(off_hours)


def run_counts(off_hours: bool = False) -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(固定した M・突き合わせを変えないため 1 回だけ)")
    guard = _guards(off_hours)
    t0 = time.monotonic()
    races, info, check = prepare(with_payouts=False, with_check=True)
    rows1 = main1_rows(races)
    out = {"started_at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(), "guard": guard, **info,
           "prepare_sec": round(time.monotonic() - t0, 1),
           "races_by_year_group": {"main1": year_group(rows1), "all_2021_2024": year_group(races)},
           "composition_main1": composition(rows1), "first_race_going_differs_main1": first_diff(rows1),
           "weather_main1": weather_table(rows1), "weather_all_2021_2024": weather_table(races),
           "going_missing_share": {"main1": float(np.mean([going_group(r["going"]) is None for r in rows1])),
                                   "all_2021_2024": float(np.mean([going_group(r["going"]) is None for r in races]))},
           "going_default_horses": int(sum(r["going_default"] for r in races)),
           "honmei_is_favorite_share_main1": honmei_fav_share(rows1),
           "path_check": check, "name_main1": check["name_main1"], "r2_on_v2": r2_on_v2(races)}
    out["M_wet"] = m_wet(races)
    out["d_width_sim"] = sim_width(rows1)
    out["going_sha256"], out["main1_sha256"] = going_sha(races), main1_sha(rows1)
    out["elapsed_sec"] = round(time.monotonic() - t0, 1)
    out["memory"] = g283.peak_mb()
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    _write("counts.json", out)
    return out


def run_set_l(value: str) -> dict:
    cpath, lpath = OUT_DIR / "counts.json", OUT_DIR / "l.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if lpath.exists():
        raise RuntimeError("l.json が既にあります(1 回だけ)")
    if (OUT_DIR / "dev_started.json").exists() or (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev を始めた後には L を決められない")
    L = float(value)
    if not 0 < L < 100:
        raise RuntimeError(f"L は 0 より大きく 100 より小さい pt で: {value}")
    out = {"L_pt": L, "fixed_at": mg.now_iso(), "commit": mg.git_head(), "counts_sha256": mg._sha(cpath)}
    _write("l.json", out)
    return out


# ---- --dev ------------------------------------------------------------------------------------

def analyse_main1(rows: list[dict], L_pt: float) -> dict:
    d = np.array([r["y"][r["hon"]] - r["y"][r["fav"]] for r in rows], dtype=float)
    strata = [stratum_of(r["surface"], r["date"]) for r in rows]
    goings = [r["going"] for r in rows]
    blocks, nb = mg.day_blocks([r["date"] for r in rows])
    D = boot_stratified(strata, goings, d, blocks, nb)
    pooled = boot_stratified(["all" if s is not None else None for s in strata], goings, d, blocks, nb)  # 副: 層なし
    hon_y = np.array([r["y"][r["hon"]] for r in rows])
    fav_y = np.array([r["y"][r["fav"]] for r in rows])
    hon_p = np.array([r["v2_p3"][r["hon"]] for r in rows])
    place = np.array([r.get("place_hon", np.nan) for r in rows], dtype=float)
    same = np.array([r["hon"] == r["fav"] for r in rows])
    groups = {}
    for name, sel in group_masks(rows).items():
        if not sel.any():
            groups[name] = {"races": 0}
            continue
        m = sel.astype(float)
        groups[name] = {"races": int(sel.sum()), "d": mg.boot_ratio(d * m, m, blocks, nb, bonf_m=1),
                        "hon_top3": float(hon_y[sel].mean()), "fav_top3": float(fav_y[sel].mean()),
                        "hon_actual_over_expected": float(hon_y[sel].sum() / hon_p[sel].sum()),
                        "hon_place_roi_pct": float(place[sel].sum() / sel.sum()), "same_as_favorite": float(same[sel].mean())}
    return {"D": D, "D_pt": {"est": D["est"] * 100, "ci95": [c * 100 for c in D["ci95"]]}, "L_pt": L_pt,
            "reading": read_main1(D["est"], D["ci95"], L_pt), "pooled_no_strata": pooled, "groups": groups}


def slice_masks(rr: list[dict]) -> dict[str, np.ndarray]:
    """馬ごとの印(DB の馬場・天候で決め、全部の版で同じ物を使う)。"""
    def per(f):
        return np.concatenate([np.full(r["n"], bool(f(r))) for r in rr]) if rr else np.zeros(0, dtype=bool)
    return {"道悪": per(lambda r: is_wet(r["going"])), "良": per(lambda r: r["going"] == GOOD),
            "全体": per(lambda r: True), "雨": per(lambda r: r["weather"] in RAIN)}


def design(race: dict, spec, knots) -> np.ndarray:  # phase284 と同じ
    use_mkt, feats, extras = spec
    X = mg.design(race, (use_mkt, feats), knots)
    if extras:
        X = np.hstack([X, np.column_stack([race["ext"][e] for e in extras])])
    return X


def _masked_mean(x: np.ndarray, m: np.ndarray) -> float | None:
    return float(x[m].mean()) if m.any() else None


def _boot_slice(diff: np.ndarray, mask: np.ndarray, blocks: np.ndarray, nb: int) -> dict | None:
    """印の中の馬の平均の区間。分母を印にして評価の全部の開催日で引き直す。"""
    if not mask.any():
        return None
    m = mask.astype(float)
    out = mg.boot_ratio(diff * m, m, blocks, nb, bonf_m=1)
    out["n_horses"] = int(mask.sum())
    out["x1000"] = {"est": out["est"] * 1000, "ci95": [c * 1000 for c in out["ci95"]]}
    return out


def analyse_main2(races: list[dict], M: float, log=print) -> dict:
    by_year = {y: [r for r in races if r["year"] == y] for y in mg.YEARS}
    t0 = time.monotonic()
    fold_preds = {}
    for name, tr_years, ev in FOLDS:
        train = [r for r in races if r["year"] in tr_years]
        fold_preds[name] = {v: mg.fit_version(train, by_year[ev], spec, design_fn=design) for v, spec in VERSIONS.items()}
        log(f"{name} 済み({round(time.monotonic() - t0)} 秒)")
    per_fold = {}
    for f, preds in fold_preds.items():
        rr = by_year[EVAL_OF[f]]
        yy = np.concatenate([r["y"] for r in rr])
        masks = slice_masks(rr)
        ll = {v: mg.binary_ll(np.concatenate(preds[v]["p3"]), yy) for v in VERSIONS}
        per_fold[f] = {c: {s: _masked_mean(ll[b] - ll[w], masks[s]) for s in SLICES} for c, (b, w) in COMPARE.items()}
    races_ev = by_year["2023"] + by_year["2024"]
    yy = np.concatenate([r["y"] for r in races_ev])
    masks = slice_masks(races_ev)
    bh, nbh = mg.day_blocks([r["date"] for r in races_ev for _ in range(r["n"])])
    ll = {v: mg.binary_ll(np.concatenate(fold_preds["eval_2023"][v]["p3"] + fold_preds["eval_2024"][v]["p3"]), yy)
          for v in VERSIONS}
    pooled = {c: {s: _boot_slice(ll[b] - ll[w], masks[s], bh, nbh) for s in SLICES} for c, (b, w) in COMPARE.items()}
    wet = pooled["main2"]["道悪"]
    rule = main2_label([per_fold["eval_2023"]["main2"]["道悪"], per_fold["eval_2024"]["main2"]["道悪"]], wet, M,
                       [per_fold["eval_2023"]["main2"]["全体"], per_fold["eval_2024"]["main2"]["全体"]],
                       pooled["sub_a_first"]["道悪"]["est"])
    lo, hi = wet["ci95"]
    axis = "予想2 の材料を越える分は確認できない" if lo <= 0 <= hi else ("0 より良いと区別できる" if lo > 0 else "0 より悪いと区別できる")
    return {"n_races": len(races_ev), "n_horses": int(len(yy)),
            "ll_x1000": {v: {s: (_masked_mean(ll[v], masks[s]) or 0.0) * 1000 for s in SLICES} for v in VERSIONS},
            "pooled_2023_2024": pooled, "per_fold": per_fold, "M": M, "M_x1000": M * 1000, **rule, "axis_wet": axis,
            "calib_by_fold": {f: {v: fold_preds[f][v]["calib"] for v in VERSIONS} for f in fold_preds},
            "fit_sec": round(time.monotonic() - t0, 1)}


def run_dev(off_hours: bool = False) -> dict:
    cpath, lpath = OUT_DIR / "counts.json", OUT_DIR / "l.json"
    started, result = OUT_DIR / "dev_started.json", OUT_DIR / "dev.json"
    if not cpath.exists():
        raise RuntimeError("counts.json がありません(先に --counts)")
    if not lpath.exists():
        raise RuntimeError("l.json がありません(counts の後にユーザーと決めた L を --set-l で)")
    if started.exists() or result.exists():
        raise RuntimeError("dev_started.json か dev.json が既にあります(1 回だけ)")
    guard = _guards(off_hours)
    counts = json.loads(cpath.read_text(encoding="utf-8"))
    lfix = json.loads(lpath.read_text(encoding="utf-8"))
    if counts.get("code_sha256") != code_hashes():
        raise RuntimeError("コードが counts.json の時点と違う")
    if lfix.get("counts_sha256") != mg._sha(cpath):
        raise RuntimeError("l.json が今の counts.json と結びついていない")
    t0 = time.monotonic()
    races, info, _ = prepare(with_payouts=True, with_check=False)
    if info["load"]["window"]["race_id_sha256"] != counts["load"]["window"]["race_id_sha256"]:
        raise RuntimeError("race_id の集合が counts.json と違う")
    if going_sha(races) != counts["going_sha256"]:
        raise RuntimeError("馬場の群の値が counts.json と違う")
    rows1 = main1_rows(races)
    if main1_sha(rows1) != counts["main1_sha256"]:
        raise RuntimeError("主 1 の ◎・1 番人気・見込みが counts.json と違う")
    _write("dev_started.json", {"started_at": mg.now_iso(), "commit": mg.git_head(), "guard": guard, "L": lfix,
                                "prepare_sec": round(time.monotonic() - t0, 1)})  # 結果を計算する前
    res1 = analyse_main1(rows1, float(lfix["L_pt"]))
    res1["name"] = counts["name_main1"]
    res2 = analyse_main2(races, float(counts["M_wet"]["M"]), log=lambda s: print(s, flush=True))
    out = {"started_at": json.loads(started.read_text(encoding="utf-8"))["started_at"], "commit": mg.git_head(),
           "main1": res1, "main2": res2,
           "reading": {"main1": res1["reading"], "main2": res2["label"], "next": next_step(res1["reading"], res2["label"])},
           "elapsed_sec": round(time.monotonic() - t0, 1), "memory": g283.peak_mb(),
           "freeze_mismatch_after": mg.freeze_mismatches(), "finished_at": mg.now_iso()}
    _write("dev.json", out)
    return out


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    off_hours = "--off-hours" in argv[2:]
    if argv[1:] in (["--counts"], ["--counts", "--off-hours"]):
        out = run_counts(off_hours)
        keys = ("name_main1", "going_missing_share", "M_wet", "d_width_sim", "r2_on_v2", "prepare_sec", "elapsed_sec", "memory")
        print(json.dumps({k: out[k] for k in keys}, ensure_ascii=False, indent=1, default=float))
        print(json.dumps({k: out["path_check"][k] for k in ("horses", "mismatch_horses", "mismatch_share", "history_sec")},
                         ensure_ascii=False))
        return 0
    if len(argv) == 3 and argv[1] == "--set-l":
        print(json.dumps(run_set_l(argv[2]), ensure_ascii=False))
        return 0
    if argv[1:] in (["--dev"], ["--dev", "--off-hours"]):
        out = run_dev(off_hours)
        r1, r2 = out["main1"], out["main2"]
        print(json.dumps({"reading": out["reading"], "D_pt": r1["D_pt"], "L_pt": r1["L_pt"],
                          "main2_wet_x1000": r2["pooled_2023_2024"]["main2"]["道悪"]["x1000"], "M_x1000": r2["M_x1000"]},
                         ensure_ascii=False, indent=1))
        print(f"dev.json を書いた({out['elapsed_sec']} 秒)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
