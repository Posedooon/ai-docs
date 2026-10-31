"""phase165: 人気馬(T−10 の単勝 < 5 倍)に絞った「複勝の傾き」(H110 の印)を中央 2023-10〜2024-12 で見る(記述、検定なし)。

    uv run python scripts/phase165_drz_fav.py counts   # 結果を読まない。件数と入力の指紋(reports/phase165_logs/counts.json)
    uv run python scripts/phase165_drz_fav.py run      # 1 回だけ。コミット済み・台帳に sha256・counts と同じ入力のとき

定義は phase152 v1.2 と同じで、変えるのは期間だけ(keiba.db の 2023-10-01〜2024-12-31)。読み方は設計 2 章で固定。
設計 reports/phase165_drz_fav_design.md。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402
import phase152_drz_place as dz  # noqa: E402

LOGS = ROOT / "reports" / "phase165_logs"
THIS = Path(__file__).resolve()
MAIN_DB = ROOT / "keiba.db"
WINDOW = ("2023-10-01", "2024-12-31")
SEED = 165
FAV_BAND = 0  # pr.BANDS3 の単勝 < 5 倍
LIFT = 0.05  # 読み方 ①: 主の点が (a) より 5pt 以上高い
TOP_VBANDS = (3, 4)  # 読み方 ②: v の帯 0.9〜1.0・≥1.0


# ---- 読む(上限 2024-12-31 を越えない) ------------------------------------------------------
def load_races_window(conn) -> dict[str, pr.Race]:
    out = {}
    for rid, d, surf, name, cond in conn.execute(
            "SELECT race_id, date, surface, race_name, conditions FROM races WHERE date BETWEEN ? AND ?", WINDOW):
        if len(rid) == 12 and rid[4:6] in pr.JRA_TRACKS:
            out[rid] = pr.Race(rid, d, surf or "", cond or "", name or "")
    check_dates(out)
    return out


def check_dates(races: dict[str, pr.Race]) -> None:
    ds = [r.date for r in races.values()]
    if ds and (min(ds) < WINDOW[0] or max(ds) > WINDOW[1]):
        raise SystemExit(f"期間の外を読んだ: {min(ds)}〜{max(ds)}")


def attach_results_window(conn, races: dict[str, pr.Race]) -> None:
    """pr.attach_results と同じ値を、期間の中の行だけ SQL で絞って読む。"""
    for rid, hid, num, fin, odds, pop, passing in conn.execute(
            "SELECT e.race_id, e.horse_id, e.horse_number, e.finish_position, e.win_odds, e.popularity, e.passing_order "
            "FROM entries e JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", WINDOW):
        r = races.get(rid)
        if r is not None and num:
            r.runners[int(num)] = pr.Runner(int(num), hid, fin, odds, pop, passing)
    for rid, bt, comb, yen in conn.execute(
            "SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
            "WHERE r.date BETWEEN ? AND ?", WINDOW):
        r = races.get(rid)
        if r is not None:
            r.pay.setdefault(bt, {})[str(comb)] = yen or 0


def build(with_results: bool):
    pr.check_jv_free()  # 取得中(jvlink.lock)なら開かずに止まる
    main, jv = pr.ro(MAIN_DB), pr.jdb.connect_ro()
    races = load_races_window(main)
    pr.attach_post(races)
    pr.attach_odds(jv, races, with_tstar=False)
    if with_results:
        attach_results_window(main, races)
    pop = [r for r in races.values() if r.main_pop()]
    par = json.loads(dz.CANDS.read_text(encoding="utf-8"))["ma_2020"]
    e3s = {r.rid: dz.e3_fixed(r, par) for r in pop}
    vs = {r.rid: dz.v_values(r, e3s[r.rid]) for r in pop}
    return races, main, jv, pop, e3s, vs


# ---- 群(テストあり。結果の列は使わない) ----------------------------------------------------
def fav_horses(r: pr.Race, v: dict[int, float]) -> list[int]:
    """単勝 < 5 倍で複勝の値段のある馬。"""
    return [n for n in v if pr.band_of(r.t10[n]) == FAV_BAND]


def judge(main_roi: float | None, a_roi: float | None, vband_roi: dict[int, float | None], b_roi: float | None) -> dict:
    """設計 2 章の読み方。① 主 ≥ (a) + 5pt、② v の帯 0.9〜1.0・≥1.0 の両方が (a) より高い、③ 主 > (b)。
    (a) = 単勝 < 5 倍で印でない馬、(b) = 重み付けた対照。通っても効き目の証拠とは扱わない。"""
    if main_roi is None or a_roi is None:
        return {"lift": False, "top_bands": False, "over_weighted": False, "go": False}
    lift = main_roi >= a_roi + LIFT
    top = all(vband_roi.get(b) is not None and vband_roi[b] > a_roi for b in TOP_VBANDS)
    over = b_roi is not None and main_roi > b_roi
    return {"lift": bool(lift), "top_bands": bool(top), "over_weighted": bool(over), "go": bool(lift and top and over)}


# ---- 段 ---------------------------------------------------------------------------------
def meta(extra: dict | None = None) -> dict:
    m = {"made_at": pr.datetime.now(pr.JST).isoformat(timespec="seconds"), "head": pr.git("rev-parse", "HEAD"),
         "script_sha256": pr.sha256_file(THIS), "window": list(WINDOW),
         "phase146_retro_sha256": pr.sha256_file(ROOT / "scripts" / "phase146_retro.py"),
         "phase152_sha256": pr.sha256_file(ROOT / "scripts" / "phase152_drz_place.py"),
         "candidates_sha256": pr.sha256_file(dz.CANDS), "post_times_sha256": pr.sha256_file(pr.POST_TABLE)}
    m.update(extra or {})
    return m


def fingerprints(races, pop) -> dict:
    return {"races_in_window": len(races), "pop_races": len(pop), "input_sha256": pr.input_fingerprint(races),
            "place_sha256": dz.place_fingerprint(pop), "max_date_read": max((r.date for r in races.values()), default=None)}


def write(out: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps(obj, ensure_ascii=False, indent=1, default=float)[:6000])


def cmd_counts() -> int:
    out = LOGS / "counts.json"
    if out.exists():
        raise SystemExit("counts.json が既にある")
    races, _main, _jv, pop, e3s, vs = build(with_results=False)
    with_post = sum(1 for r in races.values() if r.post is not None and r.post_n == 1 and r.surface in ("芝", "ダート"))
    no_t10 = sum(1 for r in races.values() if r.post is not None and r.post_n == 1 and r.surface in ("芝", "ダート") and r.t10 is None)
    fav, fav_marks, all_marks, vband = 0, 0, 0, Counter()
    for r in pop:
        for n in fav_horses(r, vs[r.rid]):
            fav += 1
            fav_marks += vs[r.rid][n] >= dz.V_MAIN
            vband[dz.v_band(vs[r.rid][n])] += 1
        all_marks += sum(1 for n, x in vs[r.rid].items() if x >= dz.V_MAIN and r.t10[n] < dz.MAX_WIN_ODDS)
    write(out, {"meta": meta(), "fingerprints": {**fingerprints(races, pop), "fav_horses_with_price": fav, "fav_marks": fav_marks},
                "flat_races_with_post": with_post, "flat_races_without_t10": no_t10, "all_marks_lt50": all_marks,
                "fav_v_bands": {f"band{k}": c for k, c in sorted(vband.items())}})
    return 0


def guard_run(out: Path) -> dict:
    if out.exists():
        raise SystemExit("run.json が既にある(1 回だけ)")
    for p in (THIS, ROOT / "scripts" / "phase146_retro.py", ROOT / "scripts" / "phase152_drz_place.py", dz.CANDS):
        if not pr.committed_clean(p):
            raise SystemExit(f"{p.relative_to(ROOT).as_posix()} がコミットされていないか変更がある")
    prefix = pr.sha256_file(THIS)[:16]
    if prefix not in pr.LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger にスクリプトの sha256 の先頭 {prefix} を書いた開始の行が無い")
    cpath = LOGS / "counts.json"
    if not cpath.exists():
        raise SystemExit("counts.json が無い(先に counts)")
    return json.loads(cpath.read_text(encoding="utf-8"))["fingerprints"]


def cmd_run() -> int:
    out = LOGS / "run.json"
    ref = guard_run(out)
    races, _main, _jv, pop, e3s, vs = build(with_results=True)
    fp = fingerprints(races, pop)
    fp["fav_horses_with_price"] = sum(len(fav_horses(r, vs[r.rid])) for r in pop)
    fp["fav_marks"] = sum(1 for r in pop for n in fav_horses(r, vs[r.rid]) if vs[r.rid][n] >= dz.V_MAIN)
    for k in ("input_sha256", "place_sha256", "pop_races", "fav_horses_with_price", "fav_marks"):
        if fp[k] != ref[k]:
            raise SystemExit(f"入力が counts と違う: {k}")
    pays, runners = {}, {}
    for r in pop:
        pays[r.rid], runners[r.rid] = dz.real_pays(r)
    rng = np.random.default_rng(SEED)
    main_rows, rest_rows, all_rows, vb = [], [], [], defaultdict(list)
    for r in pop:
        if runners.get(r.rid, 0) < dz.MIN_RUNNERS:
            continue
        for n in fav_horses(r, vs[r.rid]):
            p = pays[r.rid].get(n)
            if p is None:
                continue
            row = (r.date, p, 100.0)
            all_rows.append(row)
            vb[dz.v_band(vs[r.rid][n])].append(row)
            (main_rows if vs[r.rid][n] >= dz.V_MAIN else rest_rows).append(row)
    main = pr.ratio_ci(main_rows, rng)
    fav_rest = pr.ratio_ci(rest_rows, rng)
    fav_all = pr.ratio_ci(all_rows, rng)
    vbands = {k: pr.ratio_ci(rows, rng) for k, rows in sorted(vb.items())}
    groups, _c = dz.make_groups(pop, e3s, vs, dz.V_MAIN)
    fav_groups = [g for g in groups if g.band == FAV_BAND]
    weighted = dz.stats(fav_groups, e3s, pays, rng, runners)
    h110_all = dz.stats(groups, e3s, pays, rng, runners)
    outcomes = {r.rid: pr.real_outcome(r) for r in pop}
    r3 = {k: pr.ratio_ci(rows, rng) for k, rows in zip(("mark", "control"), dz.r3_rows(fav_groups, e3s, outcomes, "e3", runners))}
    verdict = judge(main.get("R"), fav_rest.get("R"), {k: v.get("R") for k, v in vbands.items()}, weighted["control_weighted"].get("R"))
    write(out, {"meta": meta({"fingerprints": fp}),
                "summary": {"fav_marks_place_roi": main, "a_fav_not_marked_place_roi": fav_rest, "verdict": verdict,
                            "ref_fav_all_place_roi": fav_all,
                            "fav_marks_over_weighted_control": weighted["mark_over_control"],
                            "fav_weighted_control_roi": weighted["control_weighted"]},
                "detail": {"fav_v_bands": {f"band{k}": v for k, v in vbands.items()}, "h110_all_bands": h110_all,
                           "fav_top3_R": r3, "fav_roi_without_max": weighted["roi_without_max"]}})
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["counts", "run"])
    a = ap.parse_args(argv)
    return cmd_counts() if a.cmd == "counts" else cmd_run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
