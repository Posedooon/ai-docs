"""phase72: V1(同じ芝ダの指数の集計)の深掘り。E1・E2 の記述と、H033 斤量補正・H034 ペース補正(探索・Stage 1)。

- 補正した過去走の指数: 斤量 fig + c×(w − w̄)、ペース fig + γ×pace_z(1000m あたり秒。距離は掛けない)。soft_clip の前に足す。
- 候補の値は各折の学習の最後の年で選ぶ(評価の年は使わない)。同点は |値| の小さい方、次に正の方。
- 履歴・市場の項・学び方は phase71(m006)と M003 のまま。凍結のコードは変えない。

使い方:
  python scripts/m007_fig_correction.py --check   成績を見ない確かめ(base の行列・V1 の一致・横の記録)
  python scripts/m007_fig_correction.py --repro   H032 の base・V1 の損失の再現(既に見た値だけ、1 頭あたり 1e-9 以内)
  python scripts/m007_fig_correction.py --e12     E1・E2(1回だけ)
  python scripts/m007_fig_correction.py --h033    斤量補正(1回だけ)
  python scripts/m007_fig_correction.py --h034    ペース補正(1回だけ)
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import m003_group_compare as mg  # noqa: E402
import m006_time_index as m6  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.probabilities import compute_finish_probabilities  # noqa: E402

OUT_DIR = ROOT / "reports" / "m007_logs"
CANDS = {"h033": ("c", (0.0, 0.05, 0.1, 0.2)), "h034": ("g", (-0.2, -0.1, 0.0, 0.1, 0.2))}
TIE_EPS = 1e-9
CODE_FILES = (Path(__file__).resolve(), ROOT / "scripts" / "m006_time_index.py",
              ROOT / "scripts" / "m003_group_compare.py", ROOT / "scripts" / "db_window.py")


# ---- 履歴(芝ダに加えて斤量の偏差を横に記録) ------------------------------------------------
def weight_devs(entries: list[dict]) -> list[float | None]:
    """そのレースの出走した馬(取消・除外を除く)の斤量の平均との差。他のレースの情報は使わない。"""
    ws = [e.get("weight_carried") for e in entries]
    valid = [w for w in ws if w is not None]
    if not valid:
        return [None] * len(entries)
    mean = sum(valid) / len(valid)
    return [None if w is None else w - mean for w in ws]


class HistoryWithWeight(m6.HistoryWithSurface):
    def __init__(self) -> None:
        super().__init__()
        self.wdev: dict[str, list[float | None]] = defaultdict(list)

    def update_race(self, race, entries, keys, figs=None, extra=None) -> None:
        before = {k: len(self.runs.get(k, [])) for k in keys}
        runners, _ = m2.split_runners(entries)
        dev = dict(zip([k for k, e in zip(keys, entries) if e in runners], weight_devs(runners)))
        super().update_race(race, entries, keys, figs, extra)
        for k in keys:
            added = len(self.runs.get(k, [])) - before[k]
            self.wdev[k].extend([dev.get(k)] * added)


def trip(runs, surfaces, wdevs, race: dict) -> np.ndarray:
    """V1 の対象の走り(今回と同じ芝ダ・fig あり・今回より前)の直近 3 つ。(3, 3) = [fig, w − w̄, pace_z]、古い → 新しい、前を NaN で埋める。"""
    d, surf = race.get("date"), race.get("surface")
    sel = [(r.fig, wd, r.pace_z) for r, s, wd in zip(runs, surfaces, wdevs)
           if (d is None or r.date < d) and s == surf and r.fig is not None][-3:]
    out = np.full((3, 3), np.nan)
    for i, (f, wd, z) in enumerate(sel):
        out[3 - len(sel) + i] = [f, np.nan if wd is None else wd, np.nan if z is None else z]
    return out


def v1_features(tr: np.ndarray, kind: str | None = None, val: float = 0.0) -> np.ndarray:
    """trip の配列 (頭数, 3, 3) から V1 の 4 特徴(last・best3・mean3・missing)。補正の値が無い走りは補正 0。"""
    fig = tr[:, :, 0].copy()
    if kind == "c" and val:
        fig = fig + val * np.nan_to_num(tr[:, :, 1], nan=0.0)
    elif kind == "g" and val:
        fig = fig + val * np.nan_to_num(tr[:, :, 2], nan=0.0)
    f = 2.0 * np.tanh(fig / 2.0)   # soft_clip(NaN はそのまま)
    have = ~np.isnan(f)
    cnt = have.sum(axis=1)
    out = np.zeros((len(f), 4))
    ok = cnt > 0
    out[ok, 0] = f[ok, 2]
    out[ok, 1] = np.nanmax(f[ok], axis=1)
    out[ok, 2] = np.nanmean(f[ok], axis=1)
    out[~ok, 3] = 1.0
    return out


def choose(values, losses) -> float:
    """損失が最小の値。差 ≤ TIE_EPS の同点は |値| の小さい方、次に正の方。"""
    best = min(losses)
    tied = [v for v, l in zip(values, losses) if l - best <= TIE_EPS]
    return sorted(tied, key=lambda v: (abs(v), -v))[0]


# ---- データ ------------------------------------------------------------------------------
def build(conn):
    score_a1 = HorseRaceAdvisor().score
    history = HistoryWithWeight()
    dated = m2._races_by_date(conn)
    start = _date.fromisoformat(dated[0][0])
    rows = []
    for d, race_ids in dated:
        loaded = []
        for rid in race_ids:
            race = storage.get_race(conn, rid) or {}
            entries = storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
        in_window = (_date.fromisoformat(d) - start).days >= m2.WARMUP_DAYS
        for rid, race, all_entries, all_keys in loaded:
            if not in_window or m2.is_jump_race(race.get("conditions"), race.get("surface")):
                continue
            runners, _ = m2.split_runners(all_entries)
            keys = [k for k, e in zip(all_keys, all_entries) if e in runners]
            entries = runners
            if len(entries) < 3:
                continue
            finish = [e.get("finish_position") or m2.DNF_POSITION for e in entries]
            if len(set(keys)) != len(keys) or finish.count(1) != 1:
                continue
            if not all(e.get("horse_number") for e in entries):
                continue
            feats = history.features_for_race(race, entries, keys)
            tr = np.array([trip(history.runs.get(k, []), history.ext.get(k, []), history.wdev.get(k, []), race) for k in keys])
            v1_ref = np.array([m6.new_features(history.runs.get(k, []), history.ext.get(k, []), race)["V1"] for k in keys])
            last3 = [[r for r in history.runs.get(k, []) if r.date < d][-3:] for k in keys]
            past_none = np.array([[len(l), sum(1 for r in l if r.fig is None)] for l in last3], dtype=float)
            row = m2.RaceRow(
                race_id=rid, date=d, keys=keys,
                X=np.array([[f[name] for name in m2.FEATURE_NAMES] for f in feats], dtype=float),
                finish=dict(zip(keys, finish)), horse_numbers={k: e["horse_number"] for k, e in zip(keys, entries)},
                win_odds={k: e.get("win_odds") for k, e in zip(keys, entries)},
                conditions=race.get("conditions"), race_name=race.get("race_name"),
                no_history_share=sum(f["no_history"] for f in feats) / len(feats),
                a1_scores=[score_a1({n: f[n] for n in m2.A1_FEATURES}) for f in feats])
            rows.append((row, tr, v1_ref, past_none))
        history.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
    bad = [k for k, rs in history.runs.items()
           if len(history.ext.get(k, [])) != len(rs) or len(history.wdev.get(k, [])) != len(rs)]
    if bad:
        raise RuntimeError(f"横の記録と履歴の長さが違う馬が {len(bad)} 頭")
    return rows


def load() -> tuple[list[dict], dict]:
    conn = dw.load_window(*mg.LOAD)
    info = dw.describe(conn, *mg.LOAD)
    meta = {rid: s for rid, s in conn.execute("SELECT race_id, surface FROM races")}
    built = build(conn)
    conn.close()
    races = []
    for row, tr, v1_ref, past_none in built:
        y = row.date[:4]
        if y not in mg.YEARS:
            continue
        odds = np.array([row.win_odds.get(k) or 0.0 for k in row.keys], dtype=float)
        if not (odds > 0).all():
            continue
        inv = 1.0 / odds
        surface = meta.get(row.race_id)
        races.append({"row": row, "trip": tr, "v1_ref": v1_ref, "past_none": past_none, "year": y, "date": row.date,
                      "odds": odds, "logq": np.log(inv / inv.sum()), "pop": np.argsort(np.argsort(odds, kind="stable"), kind="stable") + 1,
                      "n": len(row.keys), "dirt": int(surface == "ダート"), "surface": surface,
                      "y": np.array([1.0 if row.finish[k] <= 3 else 0.0 for k in row.keys]),
                      "y_win": np.array([1.0 if row.finish[k] == 1 else 0.0 for k in row.keys])})
    return races, {"window": info, "built_rows": len(built)}


def design(race: dict, spec, knots) -> np.ndarray:
    """spec = (True, "base" | "V1" | ("c" | "g", 値))。V1 系は fig の 4 列を置き換える。"""
    ver = spec[1]
    X = race["row"].X
    if ver == "V1":   # 補正なしの V1 は phase71 と同じ関数の値(H032 の再現を浮動小数まで一致させる、案 A)
        X = X.copy()
        X[:, m6.FIG_COLS] = race["v1_ref"]
    elif ver != "base":
        X = X.copy()
        X[:, m6.FIG_COLS] = v1_features(race["trip"], *ver)
    return np.hstack([mg.market_cols(race["logq"], race["n"], race["dirt"], knots), X])


def code_hashes() -> dict:
    return {p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in CODE_FILES}


# ---- --check ---------------------------------------------------------------------------------
def run_check() -> dict:
    conn = dw.load_window(*mg.LOAD)
    ref = m2.build_dataset(conn, HorseRaceAdvisor().score)
    mine = build(conn)
    conn.close()
    same_ids = [r.race_id for r in ref] == [x[0].race_id for x in mine]
    x_mism = sum(int(not np.array_equal(a.X, b[0].X)) for a, b in zip(ref, mine)) if same_ids else None
    v1_mism = sum(int(not np.allclose(v1_features(tr), v1_ref, atol=1e-12, rtol=0)) for _, tr, v1_ref, _ in mine)
    sel = [x for x in mine if x[0].date[:4] in mg.YEARS]
    tr_all = np.concatenate([x[1] for x in sel]).reshape(-1, 3)
    used = ~np.isnan(tr_all[:, 0])
    out = {"at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(), "rows_ref": len(ref),
           "rows_mine": len(mine), "same_race_ids": same_ids, "x_mismatch_rows": x_mism, "v1_mismatch_rows": v1_mism,
           "v1_runs_used_2021_2024": int(used.sum()),
           "wdev_missing_share": float(np.isnan(tr_all[used, 1]).mean()),
           "pace_z_missing_share": float(np.isnan(tr_all[used, 2]).mean()),
           "wdev_quantiles": [float(np.nanquantile(tr_all[used, 1], q)) for q in (0.05, 0.5, 0.95)],
           "pace_z_quantiles": [float(np.nanquantile(tr_all[used, 2], q)) for q in (0.05, 0.5, 0.95)],
           "passed": bool(same_ids and x_mism == 0 and v1_mism == 0), "freeze_mismatch": mg.freeze_mismatches()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 共通の守り ------------------------------------------------------------------------------
def guard(name: str) -> float:
    chk = OUT_DIR / "check.json"
    if not chk.exists() or not json.loads(chk.read_text(encoding="utf-8"))["passed"]:
        raise RuntimeError("check.json が無いか不合格(先に --check)")
    if json.loads(chk.read_text(encoding="utf-8"))["code_sha256"] != code_hashes():
        raise RuntimeError("コードが check の時点と違う")
    if (OUT_DIR / f"{name}_started.json").exists() or (OUT_DIR / f"{name}.json").exists():
        raise RuntimeError(f"{name}_started.json か {name}.json が既にあります(1回だけ)")
    if _date.today() > _date(2026, 10, 31):
        raise RuntimeError("期限 2026-10-31 を過ぎています")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    (OUT_DIR / f"{name}_started.json").write_text(json.dumps({"at": mg.now_iso(), "commit": mg.git_head()}), encoding="utf-8")
    return float(json.loads((mg.OUT_DIR / "counts.json").read_text(encoding="utf-8"))["M"]["M"])


def write(name: str, out: dict) -> None:
    out["freeze_mismatch_after"] = mg.freeze_mismatches()
    out["finished_at"] = mg.now_iso()
    (OUT_DIR / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def horse_arrays(races_ev):
    dates = [r["date"] for r in races_ev for _ in range(r["n"])]
    return {"y": np.concatenate([r["y"] for r in races_ev]), "dates": dates, "years": np.array([d[:4] for d in dates]),
            "band": m6.pop_band(np.concatenate([r["pop"] for r in races_ev])),
            "surf": np.concatenate([np.full(r["n"], r["surface"] or "") for r in races_ev])}


def boot95(d, mask, dates):
    if not mask.any():
        return None
    bl, nb = mg.day_blocks([x for x, m in zip(dates, mask) if m])
    b = mg.boot_ratio(d[mask], np.ones(int(mask.sum())), bl, nb, bonf_m=1)
    return {"est_x1000": b["est"] * 1000, "ci95_x1000": [x * 1000 for x in b["ci95"]], "horses": int(mask.sum())}


def win_ll(pw_list, races_ev, mask_r=None) -> float:
    v = [-math.log(max(float(pw[np.argmax(r["y_win"])]), 1e-12)) for pw, r in zip(pw_list, races_ev)]
    v = np.array(v)
    return float(v[mask_r].mean() if mask_r is not None else v.mean())


# ---- 再現の確かめ(H032 で既に見た値だけ。新しい量は計算しない) ------------------------------------
def run_repro() -> dict:
    t0 = time.monotonic()
    races, _ = load()
    ll = {}
    for n in ("base", "V1"):
        p3, ys = [], []
        for ev_year in mg.YEARS:
            train = [r for r in races if r["year"] != ev_year]
            ev = [r for r in races if r["year"] == ev_year]
            p3 += mg.fit_version(train, ev, (True, n), design)["p3"]
            ys += [r["y"] for r in ev]
        ll[n] = float(mg.binary_ll(np.concatenate(p3), np.concatenate(ys)).mean() * 1000)
    h032 = json.loads((ROOT / "reports" / "m006_logs" / "run.json").read_text(encoding="utf-8"))["summary"]["ll_x1000"]
    out = {"at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(),
           "reproduce": {n: {"now": ll[n], "h032": h032[n], "diff_x1000": ll[n] - h032[n]} for n in ll},
           "tolerance_per_horse": 1e-9, "elapsed_sec": round(time.monotonic() - t0, 1)}
    out["passed"] = all(abs(v["diff_x1000"]) <= 1e-6 for v in out["reproduce"].values())
    (OUT_DIR / "repro.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- E1・E2 ----------------------------------------------------------------------------------
def run_e12() -> dict:
    guard("e12")
    t0 = time.monotonic()
    races, info = load()
    preds = {n: {"p3": [], "pw": []} for n in ("base", "V1")}
    ev_all = []
    for ev_year in mg.YEARS:
        train = [r for r in races if r["year"] != ev_year]
        ev = [r for r in races if r["year"] == ev_year]
        ev_all += ev
        for n in preds:
            res = mg.fit_version(train, ev, (True, n), design)
            preds[n]["p3"] += res["p3"]
            preds[n]["pw"] += res["pw"]
    h = horse_arrays(ev_all)
    y = h["y"]
    ll = {n: mg.binary_ll(np.concatenate(p["p3"]), y) for n, p in preds.items()}
    h032 = json.loads((ROOT / "reports" / "m006_logs" / "run.json").read_text(encoding="utf-8"))["summary"]["ll_x1000"]
    repro = {n: {"now": float(ll[n].mean() * 1000), "h032": h032[n]} for n in ("base", "V1")}
    if any(abs(v["now"] - v["h032"]) > 1e-6 for v in repro.values()):
        write("e12", {"reproduce": repro, "stopped": "H032 の値と一致しない"})
        raise RuntimeError(f"H032 の再現が一致しない: {repro}")
    d = ll["base"] - ll["V1"]
    dirt, turf = h["surf"] == "ダート", h["surf"] == "芝"
    base_fig = np.concatenate([r["row"].X[:, m6.FIG_COLS] for r in ev_all])
    v1 = np.concatenate([r["v1_ref"] for r in ev_all])
    differ = np.any(np.abs(base_fig - v1) > 1e-12, axis=1)
    pn = np.concatenate([r["past_none"] for r in ev_all])
    race_dirt = np.array([r["surface"] == "ダート" for r in ev_all])
    e1 = {"dirt_year_x_band_x1000": {yy: {"{}-{}".format(*m6.POP_BANDS[i]): float(d[dirt & (h["years"] == yy) & (h["band"] == i)].mean() * 1000)
                                          for i in range(len(m6.POP_BANDS))} for yy in mg.YEARS},
          "dirt": boot95(d, dirt, h["dates"]), "turf": boot95(d, turf, h["dates"]),
          "win_ll": {s: {n: win_ll(preds[n]["pw"], ev_all, m) for n in preds} for s, m in (("ダート", race_dirt), ("芝", ~race_dirt))},
          "differ_by_year": {yy: boot95(d, differ & (h["years"] == yy), h["dates"]) for yy in mg.YEARS}}
    e2 = {}
    for yy in mg.YEARS:
        m = h["years"] == yy
        e2[yy] = {"differ_share": float(differ[m].mean()),
                  "delta_per_differ_horse": boot95(d, differ & m, h["dates"]),
                  "delta_all_x1000": float(d[m].mean() * 1000),
                  "differ_share_dirt": float(differ[m & dirt].mean()), "differ_share_turf": float(differ[m & turf].mean()),
                  "fig_missing_share_eval_rows": float(base_fig[m, 3].mean()),
                  "past_last3_fig_none_share": float(pn[m, 1].sum() / max(pn[m, 0].sum(), 1))}
    out = {"commit": mg.git_head(), "code_sha256": code_hashes(), "load": info, "reproduce": repro,
           "n_races": len(ev_all), "n_horses": int(len(y)), "E1": e1, "E2": e2, "elapsed_sec": round(time.monotonic() - t0, 1)}
    write("e12", out)
    return out


# ---- H033・H034 ------------------------------------------------------------------------------
def select_value(train, kind, values) -> tuple[float, dict]:
    """学習の最後の年で選ぶ(他の 2 年で学ぶ)。損失 = 3着内の二値の対数損失(τ = 1、λ2 = λ3 = 1 の Harville)。"""
    years = sorted({r["year"] for r in train})
    hold = [r for r in train if r["year"] == years[-1]]
    inner = [r for r in train if r["year"] != years[-1]]
    k_in = mg.knots_of(inner)
    y = np.concatenate([r["y"] for r in hold])
    losses = {}
    for v in values:
        spec = (True, "V1" if v == 0 else (kind, v))
        model = mg.fit(inner, spec, k_in, design)
        p3 = []
        for r in hold:
            fp = compute_finish_probabilities(mg.raw_win(model, r, spec, k_in, design), 1.0, 1.0)
            p3.append(np.array([fp.top3[k] for k in r["row"].keys]))
        losses[v] = float(mg.binary_ll(np.concatenate(p3), y).mean())
    return choose(list(values), [losses[v] for v in values]), {"select_year": years[-1], "inner_years": years[:-1],
                                                              "loss_by_value": {str(v): l for v, l in losses.items()}}


def run_corr(name: str) -> dict:
    M = guard(name)
    kind, values = CANDS[name]
    t0 = time.monotonic()
    races, info = load()
    p_v1 = {"p3": [], "pw": []}
    p_c = {"p3": [], "pw": []}
    ev_all, chosen = [], {}
    for ev_year in mg.YEARS:
        train = [r for r in races if r["year"] != ev_year]
        ev = [r for r in races if r["year"] == ev_year]
        ev_all += ev
        v, sel = select_value(train, kind, values)
        chosen[ev_year] = {"chosen": v, **sel}
        r1 = mg.fit_version(train, ev, (True, "V1"), design)
        r2 = r1 if v == 0 else mg.fit_version(train, ev, (True, (kind, v)), design)
        for p, r in ((p_v1, r1), (p_c, r2)):
            p["p3"] += r["p3"]
            p["pw"] += r["pw"]
        print(f"{name} 評価 {ev_year} 済み(選んだ値 {v}、{round(time.monotonic() - t0)} 秒)", flush=True)
    out = {"commit": mg.git_head(), "code_sha256": code_hashes(), "load": info, "M": M, "M_x1000": M * 1000,
           "kind": kind, "values": list(values), "chosen_by_fold": chosen, "n_races": len(ev_all)}
    if all(c["chosen"] == 0 for c in chosen.values()):
        out["verdict"] = "判定しない(全折で 0 が選ばれた。V1 と同じ)"
    else:
        h = horse_arrays(ev_all)
        y = h["y"]
        d = mg.binary_ll(np.concatenate(p_v1["p3"]), y) - mg.binary_ll(np.concatenate(p_c["p3"]), y)
        bh, nbh = mg.day_blocks(h["dates"])
        b = mg.boot_ratio(d, np.ones(len(y)), bh, nbh, bonf_m=2)
        b.update(mg.axes(b["ci_bonf"], M))
        b["by_year_x1000"] = {yy: float(d[h["years"] == yy].mean() * 1000) for yy in mg.YEARS}
        b["by_pop_band_x1000"] = {"{}-{}".format(*bd): float(d[h["band"] == i].mean() * 1000) for i, bd in enumerate(m6.POP_BANDS)}
        contrib = {i: float(d[h["band"] == i].sum()) for i in range(len(m6.POP_BANDS))}
        top = max(contrib, key=contrib.get)
        keep = h["band"] != top
        bh2, nbh2 = mg.day_blocks([x for x, k in zip(h["dates"], keep) if k])
        b["drop_top_band"] = {"band": "{}-{}".format(*m6.POP_BANDS[top]),
                              **mg.boot_ratio(d[keep], np.ones(int(keep.sum())), bh2, nbh2, bonf_m=2)}
        b["dirt"] = boot95(d, h["surf"] == "ダート", h["dates"])
        b["turf"] = boot95(d, h["surf"] == "芝", h["dates"])
        b["win_ll"] = {"V1": win_ll(p_v1["pw"], ev_all), "corrected": win_ll(p_c["pw"], ev_all)}
        b["ll_x1000"] = {"V1": float(mg.binary_ll(np.concatenate(p_v1["p3"]), y).mean() * 1000),
                         "corrected": float(mg.binary_ll(np.concatenate(p_c["p3"]), y).mean() * 1000)}
        b["design_rule_without_power"] = bool(b["ci_bonf"][0] > 0 and b["est"] >= M
                                              and all(b["by_year_x1000"][yy] > 0 for yy in mg.YEARS)
                                              and b["drop_top_band"]["ci_bonf"][0] > 0)
        out["primary"] = b
    out["elapsed_sec"] = round(time.monotonic() - t0, 1)
    write(name, out)
    return out


if __name__ == "__main__":
    arg = sys.argv[1:]
    if arg == ["--check"]:
        o = run_check()
        print(json.dumps({k: o[k] for k in ("rows_ref", "rows_mine", "same_race_ids", "x_mismatch_rows", "v1_mismatch_rows",
                                            "wdev_missing_share", "pace_z_missing_share", "wdev_quantiles",
                                            "pace_z_quantiles", "passed")}, ensure_ascii=False, indent=1))
    elif arg == ["--repro"]:
        o = run_repro()
        print(json.dumps({"reproduce": o["reproduce"], "passed": o["passed"]}, ensure_ascii=False, indent=1))
    elif arg == ["--e12"]:
        print(f"e12.json を書いた({run_e12()['elapsed_sec']} 秒)")
    elif arg in (["--h033"], ["--h034"]):
        o = run_corr(arg[0][2:])
        print(f"{arg[0][2:]}.json を書いた({o['elapsed_sec']} 秒)")
    else:
        print(__doc__)
