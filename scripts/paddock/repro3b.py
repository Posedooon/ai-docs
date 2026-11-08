"""phase201 段 3b: 2024 年のパドックの数値と、発走 10 分前のオッズの市場の見込み(M-a)とのずれ(設計 reports/phase201_stage3b_design.md 2 章)。

  uv run python scripts/paddock/repro3b.py counts     件数・進み・5 分位の境(着順・オッズ・払戻は読まない)
  uv run python scripts/paddock/repro3b.py check-a    段 3a2 の「同じデータの 2 回目」の数値の、2024 年の映像の A(結果を読まない)
  uv run python scripts/paddock/repro3b.py hashes     開始の行に書く sha256
  uv run python scripts/paddock/repro3b.py run        1 回だけ(ここで初めて着順・T−10 の単勝・払戻を読む)

市場の見込み・T−10・払戻・開催日のブートストラップは phase214・221・222 の道具をそのまま使う。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import repro  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase201_logs"
SPEC = ROOT / "config" / "paddock_stage3b.json"
TARGETS = LOGS / "targets_3b.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
A_RES, A2_RES = LOGS / "stage3a_repro.json", LOGS / "stage3a2_repro.json"
A2_SPEC = ROOT / "config" / "paddock_stage3a2.json"
COUNTS, CHECK_A, OUT = LOGS / "stage3b_counts.json", LOGS / "stage3b_check_a.json", LOGS / "stage3b_run.json"
DATA = ROOT / "data" / "paddock"
FEAT, GAIT, LOOKS = DATA / "features" / "3b.jsonl", DATA / "features" / "3b_gait.jsonl", DATA / "looks" / "3b.jsonl"
CODE = {k: ROOT / "scripts" / p for k, p in (
    ("repro3b", "paddock/repro3b.py"), ("stage3b", "paddock/stage3b.py"), ("gait", "paddock/gait.py"),
    ("features", "paddock/features.py"), ("looks", "paddock/looks.py"), ("repro", "paddock/repro.py"),
    ("phase214", "phase214_sale_price.py"),
    ("phase221", "phase221_pool_depth.py"), ("phase222", "phase222_class_split.py"))}
START_MARK = "phase201 段 3b 市場とのずれの run の開始の行"
RESULT_MARK = "phase201 段 3b 市場とのずれの結果"
INVALID_MARK = "phase201 段 3b の開始の行を無効にする"
GAIT_KEYS = {"cadence_robust", "step_cv", "step_asym", "trot_frac", "head_jerk", "tail_swish", "stand_frac", "neck_angle",
             "belly_depth"}
LOOKS_KEYS = {"lather", "lather_neck", "gloss_hi", "gloss_peak", "depth_mid", "tuck_rise", "lead_ahead"}


def sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def all_shas() -> dict[str, str]:
    files = {"spec": SPEC, "targets": TARGETS, "a_result": A_RES, "a2_result": A2_RES, "a2_spec": A2_SPEC, **CODE}
    return {k: sha256(p) for k, p in files.items()}


def read_rows(p: Path) -> dict[str, dict]:
    if not p.exists():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["clip"]] = r
    return out


def clip_of(t: dict) -> str:
    return f"{t['pid']}_{t['nn']}"


# ---- 使う数値(規則は 1 章) ----

def selected(spec: dict, a_res: dict, a2_res: dict, a2_spec: dict) -> list[dict]:
    """段 3a・3a2 で「馬の性質」か「その日の状態の候補」になった数値。馬と引き手の組の数値(3a2 の pair_label、引き綱の
    前後)は振り分けにかかわらず使わない(設計 1 章。3a2 は両方の基準を越えたときだけ組の名前を付ける作り)。"""
    pair = set(a2_spec.get("pair_label", {}))
    out = []
    for src, res in (("3a", a_res), ("3a2", a2_res)):
        for f, r in res["features"].items():
            if r["class"] in spec["use_classes"] and not (src == "3a2" and f in pair):
                out.append({"name": f, "class": r["class"], "source": src,
                            "second_look": src == "3a2" and f in a2_spec.get("second_look_ref", {})})
    return out


def values(names: list[str], feat: dict, gait: dict, looks: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in names:
        src = gait if f in GAIT_KEYS else looks if f in LOOKS_KEYS else feat
        for c, r in src.items():
            for tag in ("", "_h1", "_h2"):
                if r.get(f + tag) is not None:
                    out.setdefault(c, {})[f + tag] = r[f + tag]
    return out


# ---- 値の形(結果を読まない) ----

def race_rel(cen: dict[str, float], starters: dict[str, set], min_cover: float, min_n: int = 2) -> dict[str, float]:
    """同じレース(clip の先頭 12 桁)の平均を引いた値。その値を持つ馬が出走の min_cover 未満のレースは外す。"""
    by: dict[str, list[str]] = {}
    for c in cen:
        by.setdefault(c[:12], []).append(c)
    out = {}
    for race, cs in by.items():
        st = starters.get(race)
        if not st:
            continue
        cs = [c for c in cs if c in st]
        if len(cs) < min_n or len(cs) / len(st) < min_cover:
            continue
        m = float(np.mean([cen[c] for c in cs]))
        out.update({c: cen[c] - m for c in cs})
    return out


def prev_diff(cen: dict[str, float], horse_of: dict[str, str], max_days: int) -> dict[str, float]:
    """同じ馬の前の走(対象の中で値がある物、間 max_days 日以内)との差(場×日の平均を引いた値どうし)。"""
    by: dict[str, list[str]] = {}
    for c in cen:
        if c in horse_of:
            by.setdefault(horse_of[c], []).append(c)
    out = {}
    for cs in by.values():
        cs.sort()
        for a, b in zip(cs[:-1], cs[1:]):
            gap = (date(int(b[:4]), int(b[4:6]), int(b[6:8])) - date(int(a[:4]), int(a[4:6]), int(a[6:8]))).days
            if 0 < gap <= max_days:
                out[b] = cen[b] - cen[a]
    return out


def forms(sel: list[dict], vals: dict[str, dict], starters: dict[str, set], horse_of: dict[str, str], spec: dict) -> dict[str, dict]:
    """(数値, 形) → clip → レースの中の値。形は level(その走の値)と diff(前の走との差、状態の候補だけ)。"""
    out = {}
    for s in sel:
        cen = repro.centered(vals, s["name"])
        out[f"{s['name']}:level"] = race_rel(cen, starters, spec["min_cover"])
        if s["class"] in spec["diff_for"]:
            d = prev_diff(cen, horse_of, spec["prev_max_days"])
            out[f"{s['name']}:diff"] = race_rel(d, starters, 0.0, spec["min_diff_horses"])
    return out


def borders(x: dict[str, float], qs) -> list[float]:
    return [round(float(v), 6) for v in np.quantile(np.array(list(x.values()), float), qs)] if x else []


def quintile(v: float, b: list[float]) -> int:
    return 1 + sum(v > t for t in b)


# ---- 結果との突き合わせ(run だけ) ----

def adjust(rows: list[dict]) -> None:
    """人気帯 × クラスの層ごとに、3着内のずれ(実際 − 見込み)と複勝の払戻から層の平均を引く。"""
    by: dict[tuple, list[dict]] = {}
    for r in rows:
        by.setdefault((r["popg"], r["cls"]), []).append(r)
    for rs in by.values():
        m3 = float(np.mean([r["top3"] - r["exp3"] for r in rs]))
        mp = float(np.mean([r["place_ret"] for r in rs]))
        for r in rs:
            r["adj3"] = (r["top3"] - r["exp3"]) - m3
            r["adjp"] = r["place_ret"] - mp


def table(rows: list[dict], b: list[float], boot_cls, halves, n_boot: int, seed: int) -> dict:
    """5 分位ごとの量と、Q5 − Q1(主: 層を引いた 3着内のずれ、副: 層を引いた複勝の払戻)。"""
    for r in rows:
        r["q"] = quintile(r["x"], b)
    adjust(rows)
    boot = boot_cls([r["date"] for r in rows], n_boot, seed)
    di = np.array([boot.pos[r["date"]] for r in rows])
    q = np.array([r["q"] for r in rows])
    one = np.ones(len(rows))
    col = {k: np.array([float(r[k]) for r in rows]) for k in ("top3", "exp3", "win", "expw", "win_ret", "place_ret", "adj3", "adjp")}
    groups = {}
    for g in range(1, len(b) + 2):
        m = q == g
        n = int(m.sum())
        groups[f"Q{g}"] = None if n == 0 else {
            "n": n, "top3_minus_exp_pt": round(float((col["top3"][m] - col["exp3"][m]).mean() * 100), 2),
            "adj3_pt": round(float(col["adj3"][m].mean() * 100), 2),
            "win_over_exp": round(float(col["win"][m].sum() / col["expw"][m].sum()), 3) if col["expw"][m].sum() > 0 else None,
            "win_roi": round(float(col["win_ret"][m].mean()), 3), "place_roi": round(float(col["place_ret"][m].mean()), 3),
            "adjp_pt": round(float(col["adjp"][m].mean() * 100), 2)}
    top, bot = q == len(b) + 1, q == 1
    out = {"groups": groups,
           "main_q5_minus_q1_adj3_pt": boot.diff(di, top, bot, col["adj3"], one, 100.0),
           "sub_q5_minus_q1_adjp_pt": boot.diff(di, top, bot, col["adjp"], one, 100.0),
           "raw_q5_minus_q1_top3_minus_exp_pt": boot.diff(di, top, bot, col["top3"] - col["exp3"], one, 100.0)}
    halves_out = {}
    for name, (d0, d1) in halves.items():
        h = np.array([d0 <= r["date"] <= d1 for r in rows])
        a, z = (top & h), (bot & h)
        halves_out[name] = (round(float((col["adj3"][a].mean() - col["adj3"][z].mean()) * 100), 2)
                            if a.any() and z.any() else None)
    out["main_by_half_pt"] = halves_out
    ci = (out["main_q5_minus_q1_adj3_pt"] or {}).get("ci95")
    signs = {math.copysign(1, v) for v in halves_out.values() if v}
    out["promising_rule"] = bool(ci and (ci[0] > 0 or ci[1] < 0) and len(signs) == 1 and None not in halves_out.values())
    return out


def ledger_problem(text: str, shas: dict[str, str]) -> str | None:
    lines = text.splitlines()
    if any(RESULT_MARK in x for x in lines):
        return "台帳に結果の行がもうある(1 回だけ)"
    idx = [i for i, x in enumerate(lines) if START_MARK in x]
    if not idx:
        return "台帳に開始の行が無い"
    last = lines[idx[-1]]
    missing = [k for k, v in shas.items() if v not in last]
    if missing:
        return f"開始の行の sha256 が今と違う: {', '.join(missing)}"
    if any(INVALID_MARK in x for x in lines[idx[-1] + 1:]):
        return "開始の行の後に無効の行がある"
    return None


# ---- 読み込み(本体の環境の DB。counts は着順・オッズを読まない) ----

def _p221():
    import phase221_pool_depth as p

    s = json.loads(SPEC.read_text(encoding="utf-8"))
    p.WINDOW = tuple(s["period"])  # 2024 年だけ読む
    return p


def starters_by_race(races) -> dict[str, set]:
    """レース → 出走した馬の clip(取消・除外は除く)。clip は対象の作りと同じ(年月日 + 場 + race_id の末尾 2 桁)。"""
    p = _p221()
    out = {}
    for r in races:
        key = r.date.replace("-", "") + r.track + r.rid[-2:]
        out[key] = {f"{key}_{n:02d}" for n in p.starters(r)}
    return out


def progress(spec: dict, targets: list[dict], manifest: dict, feat: dict, gait: dict, looks: dict | None) -> dict:
    out = {}
    for name, (d0, d1) in spec["halves"].items():
        lo, hi = d0.replace("-", ""), d1.replace("-", "")
        cs = [clip_of(t) for t in targets if lo <= t["pid"][:8] <= hi]
        ok = [c for c in cs if manifest.get(c, {}).get("status") == "ok"]
        done = [c for c in ok if c in feat and c in gait and (looks is None or c in looks)]
        left = [c for c in cs if c not in manifest]
        out[name] = {"targets": len(cs), "ok": len(ok), "processed": len(done), "not_fetched": len(left),
                     "rate": round(len(done) / len(ok), 3) if ok else 0.0}
    return out


def code_problems(ok: list[str], feat: dict, gait: dict, looks: dict | None, shas: dict[str, str]) -> dict[str, int]:
    """数値の行の code が今のコードと違う本数(夜ごとに足す行に、途中で直したコードの行が混ざっていないか)。"""
    out = {"features": sum(1 for c in ok if c in feat and feat[c].get("code") != shas["features"]),
           "gait": sum(1 for c in ok if c in gait and gait[c].get("code") != shas["gait"])}
    if looks is not None:
        out["looks"] = sum(1 for c in ok if c in looks and looks[c].get("code") != shas["looks"])
    return out


def ok_clips(targets: list[dict], manifest: dict) -> list[str]:
    return [clip_of(t) for t in targets if manifest.get(clip_of(t), {}).get("status") == "ok"]


def _common(spec: dict):
    from paddock import stage3b

    tj = json.loads(TARGETS.read_text(encoding="utf-8"))
    targets = tj["clips"]
    manifest = stage3b.read_manifest()
    feat, gait = read_rows(FEAT), read_rows(GAIT)
    looks = read_rows(LOOKS) if spec.get("looks") else None
    sel = selected(spec, json.loads(A_RES.read_text(encoding="utf-8")), json.loads(A2_RES.read_text(encoding="utf-8")),
                   json.loads(A2_SPEC.read_text(encoding="utf-8")))
    return targets, manifest, feat, gait, looks, sel


def cmd_counts(_args) -> int:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    targets, manifest, feat, gait, looks, sel = _common(spec)
    p = _p221()
    races, meta, _ = p.load_races(results=False)  # 着順・払戻は読まない(出走の印だけ)
    starters = starters_by_race(races)
    vals = values([s["name"] for s in sel], feat, gait, looks or {})
    fm = forms(sel, vals, starters, {clip_of(t): t["horse_id"] for t in targets}, spec)
    res = {"db": meta, "selected": sel, "progress": progress(spec, targets, manifest, feat, gait, looks),
           "code_mismatch": code_problems(ok_clips(targets, manifest), feat, gait, looks, all_shas()),
           "forms": {k: {"n": len(v), "borders": borders(v, spec["quantiles"])} for k, v in fm.items()}}
    COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("progress", "code_mismatch", "forms")}, ensure_ascii=False, indent=1))
    return 0


def cmd_check_a(_args) -> int:
    """「同じデータの 2 回目」の数値は、2024 年の映像の A(前半と後半)が段 3a の基準を越えたときだけ使う。"""
    import pandas as pd

    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    _, _, feat, gait, looks, sel = _common(spec)
    th = spec["check_a"]
    rng = np.random.default_rng(th["seed"])
    res = {}
    for s in [s for s in sel if s["second_look"]]:
        vals = values([s["name"]], feat, gait, looks or {})
        h1, h2 = repro.centered(vals, s["name"] + "_h1"), repro.centered(vals, s["name"] + "_h2")
        cs = [c for c in h1 if c in h2]
        x = np.array([[h1[c], h2[c]] for c in cs], float)
        rk = np.column_stack([pd.Series(x[:, 0]).rank().to_numpy(), pd.Series(x[:, 1]).rank().to_numpy()]) if len(x) else x
        r0 = {"n": len(x), "icc": round(repro.icc1(x), 3), "ci": repro.boot_ci(x, th["bootstrap"], rng)}
        r1 = {"icc": round(repro.icc1(rk), 3), "ci": repro.boot_ci(rk, th["bootstrap"], rng)}
        ok = all(r["icc"] >= th["A_halves"]["point"] and r["ci"][0] >= th["A_halves"]["lower"] for r in (r0, r1))
        res[s["name"]] = {"raw": r0, "rank": r1, "pass": bool(ok)}
    CHECK_A.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_hashes(_args) -> int:
    print(json.dumps(all_shas(), ensure_ascii=False, indent=1))
    return 0


def cmd_run(_args) -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ。やり直すなら設計を直して台帳に書く)")
    shas = all_shas()
    why = ledger_problem(LEDGER.read_text(encoding="utf-8"), shas)
    if why:
        raise SystemExit(why)
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    targets, manifest, feat, gait, looks, sel = _common(spec)
    prog = progress(spec, targets, manifest, feat, gait, looks)
    bad = {k: v for k, v in prog.items() if v["not_fetched"] or v["rate"] < spec["min_processed"]}
    if bad:
        raise SystemExit(f"そろっていない(取得の残り・数値の割合 {spec['min_processed']} 未満): {bad}")
    mism = code_problems(ok_clips(targets, manifest), feat, gait, looks, shas)
    if any(mism.values()):
        raise SystemExit(f"数値の行の code が今のコードと違う: {mism}")
    if any(s["second_look"] for s in sel):
        if not CHECK_A.exists():
            raise SystemExit("同じデータの 2 回目の数値があるので、先に check-a")
        ca = json.loads(CHECK_A.read_text(encoding="utf-8"))
        sel = [s for s in sel if not s["second_look"] or ca.get(s["name"], {}).get("pass")]
    counts = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    p = _p221()
    import phase222_class_split as p222
    from phase214_sale_price import Boot, P37_MARKET, VALID_FINISH, market_probs, ranks_of

    races, meta, _ = p.load_races(results=True)  # ここで初めて着順と払戻を読む
    starters = starters_by_race(races)
    vals = values([s["name"] for s in sel], feat, gait, looks or {})
    fm = forms(sel, vals, starters, {clip_of(t): t["horse_id"] for t in targets}, spec)
    if counts is None or any(counts["forms"].get(k, {}).get("borders") != borders(v, spec["quantiles"]) for k, v in fm.items()):
        raise SystemExit("counts が無いか、5 分位の境が counts と合わない(先に counts を取り直す)")
    ok, why_t10 = p.attach_t10(races)
    p222.p.WINDOW = p.WINDOW
    cls = p222.load_classes()
    fixed = json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"]
    base = []
    for r in ok:
        if not r.has_pay:
            continue
        key = r.date.replace("-", "") + r.track + r.rid[-2:]
        mk, rk = market_probs(r.t10, fixed), ranks_of(r.t10)
        for n, (_, ew, e3) in mk.items():
            x = r.runners[n]
            f = x["fin"] if (x["ab"] in VALID_FINISH and x["fin"] and x["fin"] > 0) else None
            base.append({"clip": f"{key}_{n:02d}", "date": r.date, "popg": p._group(rk[n], p.POP_GROUPS),
                         "cls": cls.get(r.rid, "other"), "exp3": e3, "expw": ew, "win": f == 1, "top3": f is not None and f <= 3,
                         "win_ret": r.win_pay.get(n, 0) / 100.0, "place_ret": r.place_pay.get(n, 0) / 100.0})
    res = {"shas": shas, "db": meta, "t10": dict(why_t10), "progress": prog, "selected": sel, "n_tried": len(fm), "forms": {}}
    for k, xs in fm.items():
        rows = [{**b, "x": xs[b["clip"]]} for b in base if b["clip"] in xs]
        res["forms"][k] = {"rows": len(rows), **table(rows, counts["forms"][k]["borders"], Boot, spec["halves"],
                                                       spec["bootstrap"], spec["seed"])}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: (v["main_q5_minus_q1_adj3_pt"], v["promising_rule"]) for k, v in res["forms"].items()},
                     ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("counts", "check-a", "hashes", "run"):
        sub.add_parser(name)
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "check-a": cmd_check_a, "hashes": cmd_hashes, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
