"""H032: タイム指数(fig)の集計の改良(phase71、探索・Stage 1)。

- fig の 4 特徴(直近 3 走)を、V1 同じ芝ダ・V2 同じ芝ダかつ距離差 ≤ 400m・V3 直近 5 走の新しさの重み、の 4 特徴に置き換える。
- 履歴は model_v2.HorseHistoryV2 を継承し、各走の芝/ダを横に記録するだけ(凍結のコードは変えない)。
- 市場の項・学び方・指標は M003(scripts/m003_group_compare.py)と同じ。読み込みは 2020-01-01〜2024-12-31。

使い方:
  python scripts/m006_time_index.py --check   base の行列が m2.build_dataset と完全に一致するか(成績を見ない)
  python scripts/m006_time_index.py --run     本番(1回だけ)
"""
from __future__ import annotations

import hashlib
import json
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
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

OUT_DIR = ROOT / "reports" / "m006_logs"
VARS = ("V1", "V2", "V3")
DIST_NEAR = 400
FIG_COLS = [mg.FEATS.index(f) for f in m2.FIG_FEATURES]   # fig_last・best3・mean3・missing の順
POP_BANDS = ((1, 3), (4, 6), (7, 9), (10, 99))
CODE_FILES = (Path(__file__).resolve(), ROOT / "scripts" / "m003_group_compare.py", ROOT / "scripts" / "db_window.py")


class HistoryWithSurface(m2.HorseHistoryV2):
    """各走の芝/ダを runs と同じ並びで ext に記録する(他は HorseHistoryV2 のまま)。"""

    def __init__(self) -> None:
        super().__init__()
        self.ext: dict[str, list[str | None]] = defaultdict(list)

    def update_race(self, race, entries, keys, figs=None, extra=None) -> None:
        before = {k: len(self.runs.get(k, [])) for k in keys}
        super().update_race(race, entries, keys, figs, extra)
        for k in keys:
            added = len(self.runs.get(k, [])) - before[k]
            self.ext[k].extend([race.get("surface")] * added)


def _agg3(figs: list[float]) -> list[float]:
    """直近 3 つの fig(古い → 新しい)から last・best3・mean3・missing。"""
    f = [m2.soft_clip(x) for x in figs[-3:]]
    if not f:
        return [0.0, 0.0, 0.0, 1.0]
    return [f[-1], max(f), sum(f) / len(f), 0.0]


def _ewm5(figs: list[float]) -> list[float]:
    f = [m2.soft_clip(x) for x in figs[-5:]]
    if not f:
        return [0.0, 0.0, 0.0, 1.0]
    w = np.array([0.5 ** i for i in range(len(f))])[::-1]   # 前走が重み 1
    return [f[-1], max(f), float(np.dot(w, f) / w.sum()), 0.0]


def new_features(runs, surfaces, race: dict) -> dict[str, list[float]]:
    """その馬の過去走(今回より前の日付だけ)から V1〜V3 の 4 特徴。"""
    d, surf, dist = race.get("date"), race.get("surface"), race.get("distance_m")
    past = [(r, s) for r, s in zip(runs, surfaces) if d is None or r.date < d]
    same = [r.fig for r, s in past if s == surf and r.fig is not None]
    near = [r.fig for r, s in past if s == surf and r.fig is not None and dist and r.distance_m
            and abs(r.distance_m - dist) <= DIST_NEAR]
    allf = [r.fig for r, _ in past if r.fig is not None]
    return {"V1": _agg3(same), "V2": _agg3(near), "V3": _ewm5(allf)}


def build(conn) -> list:
    """m2.build_dataset と同じ手順(写し)。各行に new(版 → (頭数, 4))を足す。"""
    score_a1 = HorseRaceAdvisor().score
    history = HistoryWithSurface()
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
            nf = [new_features(history.runs.get(k, []), history.ext.get(k, []), race) for k in keys]
            row = m2.RaceRow(
                race_id=rid, date=d, keys=keys,
                X=np.array([[f[name] for name in m2.FEATURE_NAMES] for f in feats], dtype=float),
                finish=dict(zip(keys, finish)), horse_numbers={k: e["horse_number"] for k, e in zip(keys, entries)},
                win_odds={k: e.get("win_odds") for k, e in zip(keys, entries)},
                conditions=race.get("conditions"), race_name=race.get("race_name"),
                no_history_share=sum(f["no_history"] for f in feats) / len(feats),
                a1_scores=[score_a1({n: f[n] for n in m2.A1_FEATURES}) for f in feats])
            rows.append((row, {v: np.array([x[v] for x in nf], dtype=float) for v in VARS}))
        history.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
    bad = [k for k, rs in history.runs.items() if len(history.ext.get(k, [])) != len(rs)]
    if bad:
        raise RuntimeError(f"芝/ダの横の記録と履歴の長さが違う馬が {len(bad)} 頭")
    return rows


def load() -> tuple[list[dict], dict]:
    """mg.load_races と同じ絞り込み(2021〜2024、全馬に確定単勝オッズ)。"""
    conn = dw.load_window(*mg.LOAD)
    info = dw.describe(conn, *mg.LOAD)
    meta = {rid: (s, d, tc) for rid, s, d, tc in conn.execute("SELECT race_id, surface, distance_m, track_condition FROM races")}
    built = build(conn)
    conn.close()
    races = []
    for row, new in built:
        y = row.date[:4]
        if y not in mg.YEARS:
            continue
        odds = np.array([row.win_odds.get(k) or 0.0 for k in row.keys], dtype=float)
        if not (odds > 0).all():
            continue
        inv = 1.0 / odds
        surface, dist, going = meta.get(row.race_id, (None, None, None))
        races.append({"row": row, "new": new, "year": y, "date": row.date, "odds": odds, "logq": np.log(inv / inv.sum()),
                      "pop": np.argsort(np.argsort(odds, kind="stable"), kind="stable") + 1,
                      "n": len(row.keys), "dirt": int(surface == "ダート"), "surface": surface,
                      "y": np.array([1.0 if row.finish[k] <= 3 else 0.0 for k in row.keys]),
                      "y_win": np.array([1.0 if row.finish[k] == 1 else 0.0 for k in row.keys])})
    return races, {"window": info, "built_rows": len(built)}


def design(race: dict, spec, knots) -> np.ndarray:
    """spec = (True, 版)。base = 市場 + 41 特徴。V = fig の 4 列を置き換え。add_V = 41 特徴 + V の 4 列。"""
    ver = spec[1]
    X = race["row"].X
    if ver.startswith("add_"):
        X = np.hstack([X, race["new"][ver[4:]]])
    elif ver != "base":
        X = X.copy()
        X[:, FIG_COLS] = race["new"][ver]
    return np.hstack([mg.market_cols(race["logq"], race["n"], race["dirt"], knots), X])


def code_hashes() -> dict:
    return {p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in CODE_FILES}


def run_check() -> dict:
    conn = dw.load_window(*mg.LOAD)
    ref = m2.build_dataset(conn, HorseRaceAdvisor().score)
    mine = build(conn)
    conn.close()
    same_ids = [r.race_id for r in ref] == [r.race_id for r, _ in mine]
    mism = sum(int(not np.array_equal(a.X, b.X)) for a, (b, _) in zip(ref, mine)) if same_ids else None
    sel = [(r, n) for r, n in mine if r.date[:4] in mg.YEARS]
    miss = {v: float(np.mean(np.concatenate([n[v][:, 3] for _, n in sel]))) for v in VARS}
    miss["base"] = float(np.mean(np.concatenate([r.X[:, FIG_COLS[3]] for r, _ in sel])))
    out = {"at": mg.now_iso(), "commit": mg.git_head(), "code_sha256": code_hashes(), "rows_ref": len(ref),
           "rows_mine": len(mine), "same_race_ids": same_ids, "x_mismatch_rows": mism,
           "missing_share_2021_2024": miss, "passed": bool(same_ids and mism == 0),
           "freeze_mismatch": mg.freeze_mismatches()}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def pop_band(pop):
    out = np.zeros(len(pop), dtype=int)
    for i, (lo, hi) in enumerate(POP_BANDS):
        out[(pop >= lo) & (pop <= hi)] = i
    return out


def summarize(races_ev, preds, M) -> dict:
    y = np.concatenate([r["y"] for r in races_ev])
    dates = [r["date"] for r in races_ev for _ in range(r["n"])]
    bh, nbh = mg.day_blocks(dates)
    years = np.array([d[:4] for d in dates])
    band = pop_band(np.concatenate([r["pop"] for r in races_ev]))
    surf = np.concatenate([np.full(r["n"], r["surface"] or "") for r in races_ev])
    ll = {k: mg.binary_ll(np.concatenate(p["p3"]), y) for k, p in preds.items()}
    wl = {k: float(np.mean([-np.log(max(float(pw[np.argmax(r["y_win"])]), 1e-12)) for pw, r in zip(p["pw"], races_ev)]))
          for k, p in preds.items()}
    out = {"ll_x1000": {k: float(v.mean() * 1000) for k, v in ll.items()}, "win_ll": wl,
           "base_vs_mkt": mg.boot_ratio(ll["mkt"] - ll["base"], np.ones(len(y)), bh, nbh, bonf_m=1)}
    for v in VARS:
        d = ll["base"] - ll[v]
        b = mg.boot_ratio(d, np.ones(len(y)), bh, nbh, bonf_m=3)
        b.update(mg.axes(b["ci_bonf"], M))
        b["by_year_x1000"] = {yy: float(d[years == yy].mean() * 1000) for yy in mg.YEARS}
        b["by_pop_band_x1000"] = {f"{lo}-{hi}": float(d[band == i].mean() * 1000) for i, (lo, hi) in enumerate(POP_BANDS)}
        b["by_surface_x1000"] = {s: float(d[surf == s].mean() * 1000) for s in ("芝", "ダート")}
        contrib = {i: float(d[band == i].sum()) for i in range(len(POP_BANDS))}
        top = max(contrib, key=contrib.get)
        keep = band != top
        bh2, nbh2 = mg.day_blocks([x for x, k in zip(dates, keep) if k])
        b["drop_top_band"] = {"band": "{}-{}".format(*POP_BANDS[top]),
                              **mg.boot_ratio(d[keep], np.ones(int(keep.sum())), bh2, nbh2, bonf_m=3)}
        b["p_promising_rule"] = bool(b["ci_bonf"][0] > 0 and b["est"] >= M
                                     and all(b["by_year_x1000"][yy] > 0 for yy in mg.YEARS)
                                     and b["drop_top_band"]["ci_bonf"][0] > 0)
        b["add_version"] = mg.boot_ratio(ll["base"] - ll[f"add_{v}"], np.ones(len(y)), bh, nbh, bonf_m=3)
        out[v] = b
    return out


def run() -> dict:
    chk, started, result = OUT_DIR / "check.json", OUT_DIR / "run_started.json", OUT_DIR / "run.json"
    if not chk.exists() or not json.loads(chk.read_text(encoding="utf-8"))["passed"]:
        raise RuntimeError("check.json が無いか不合格(先に --check)")
    if started.exists() or result.exists():
        raise RuntimeError("run_started.json か run.json が既にあります(1回だけ)")
    if json.loads(chk.read_text(encoding="utf-8"))["code_sha256"] != code_hashes():
        raise RuntimeError("コードが check の時点と違う")
    bad = mg.freeze_mismatches()
    if bad:
        raise RuntimeError(f"凍結のハッシュが違う: {bad}")
    M = float(json.loads((mg.OUT_DIR / "counts.json").read_text(encoding="utf-8"))["M"]["M"])
    started.write_text(json.dumps({"at": mg.now_iso(), "commit": mg.git_head()}), encoding="utf-8")
    t0 = time.monotonic()
    races, info = load()
    names = ["mkt", "base"] + list(VARS) + [f"add_{v}" for v in VARS]
    preds = {n: {"p3": [], "pw": []} for n in names}
    races_ev, meta = [], {}
    for ev_year in mg.YEARS:
        train = [r for r in races if r["year"] != ev_year]
        ev = [r for r in races if r["year"] == ev_year]
        races_ev += ev
        meta[ev_year] = {}
        for n in names:
            res = mg.fit_version(train, ev, (True, None)) if n == "mkt" else mg.fit_version(train, ev, (True, n), design)
            preds[n]["p3"] += res["p3"]
            preds[n]["pw"] += res["pw"]
            meta[ev_year][n] = res["calib"]
        print(f"評価 {ev_year} 済み({round(time.monotonic() - t0)} 秒)", flush=True)
    out = {"commit": mg.git_head(), "code_sha256": code_hashes(), "M": M, "M_x1000": M * 1000, "load": info,
           "n_races": len(races_ev), "n_horses": int(sum(r["n"] for r in races_ev)),
           "summary": summarize(races_ev, preds, M), "fold_meta": meta,
           "elapsed_sec": round(time.monotonic() - t0, 1), "freeze_mismatch_after": mg.freeze_mismatches(),
           "finished_at": mg.now_iso()}
    result.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        o = run_check()
        print(json.dumps({k: o[k] for k in ("rows_ref", "rows_mine", "same_race_ids", "x_mismatch_rows",
                                            "missing_share_2021_2024", "passed")}, ensure_ascii=False, indent=1))
    elif sys.argv[1:] == ["--run"]:
        print(f"run.json を書いた({run()['elapsed_sec']} 秒)")
    else:
        print(__doc__)
