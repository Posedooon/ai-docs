"""phase201 段 3a2: 新しい数値の測りの精度と 2 走の再現性(設計 reports/phase201_stage3a2_design.md)。本体の環境。通信なし。

  uv run python scripts/paddock/repro3a2.py devcheck --gait <jsonl> --looks <jsonl>   11/01 の値の出る割合・0 の割合・分布
  uv run python scripts/paddock/repro3a2.py hashes    開始の行に書く sha256
  uv run python scripts/paddock/repro3a2.py counts    作った行の数と値なしの理由だけ(値は見ない)
  uv run python scripts/paddock/repro3a2.py run       1 回だけ

着順・オッズ・払戻・人気は読まない。手元の DB から読むのは毛色だけ。集計は段 3a の repro.analyze をそのまま使い、
組の門・順位に直した値・A の対照・毛艶のレースの引き算・毛色の中の B を足す(設計 1 章)。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import fetch, repro  # noqa: E402

THIS = Path(__file__).resolve()
SPEC = ROOT / "config" / "paddock_stage3a2.json"
TARGETS = ROOT / "reports" / "phase201_logs" / "targets_3a.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
OUT = ROOT / "reports" / "phase201_logs" / "stage3a2_repro.json"
BASE = ROOT / "data" / "paddock" / "features" / "3a.jsonl"
GAIT = ROOT / "data" / "paddock" / "features" / "3a2_gait.jsonl"
LOOKS = ROOT / "data" / "paddock" / "looks" / "3a.jsonl"
CODE = {"gait": ROOT / "scripts" / "paddock" / "gait.py", "features": ROOT / "scripts" / "paddock" / "features.py",
        "looks": ROOT / "scripts" / "paddock" / "looks.py", "repro3a2": THIS, "repro": ROOT / "scripts" / "paddock" / "repro.py"}
START_MARK = "phase201 段 3a2 新しい数値の run の開始の行"
RESULT_MARK = "phase201 段 3a2 新しい数値の結果"
INVALID_MARK = "phase201 段 3a2 の開始の行を無効にする"
SKIP_COATS = {"芦毛", "白毛"}
TAGS = ("", "_h1", "_h2")


def sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def all_shas(spec=SPEC, targets=TARGETS, base=BASE, code=None) -> dict[str, str]:
    code = CODE if code is None else code
    return {"spec": sha256(spec), "targets": sha256(targets), "base": sha256(base), **{k: sha256(p) for k, p in code.items()}}


def read_rows(p: Path) -> dict[str, dict]:
    if not p.exists():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["clip"]] = r
    return out


def ledger_problem(text: str, shas: dict[str, str]) -> str | None:
    """1 回だけの守り(設計 3 章 4)。問題が無ければ None。"""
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


def clip_id(t: dict) -> str:
    return f"{t['pid']}_{t['nn']}"


def race_center(feats: dict[str, dict], keys) -> None:
    """keys の全体・前半・後半を、同じレース(clip の先頭 12 桁)の平均を引いた値に置き換える(光の条件)。"""
    for k in keys:
        for tag in TAGS:
            key = k + tag
            by: dict[str, list[str]] = {}
            for c, r in feats.items():
                if r.get(key) is not None:
                    by.setdefault(c[:12], []).append(c)
            for cs in by.values():
                m = float(np.mean([feats[c][key] for c in cs]))
                for c in cs:
                    feats[c][key] = feats[c][key] - m


def merge(targets: list[dict], base: dict, gait: dict, looks: dict, coat_of: dict, spec: dict) -> dict[str, dict]:
    """組の土台(段 3a のテンポ)と新しい数値を 1 本ずつ並べる。芦毛・白毛は発汗を値なしに。"""
    feats = {}
    for t in targets:
        c = clip_id(t)
        r = {"cadence": base.get(c, {}).get("cadence")}
        for src in (gait.get(c, {}), looks.get(c, {})):
            for k in spec["candidates"]:
                for tag in TAGS:
                    if src.get(k + tag) is not None:
                        r[k + tag] = src[k + tag]
        if coat_of.get(t["horse_id"]) in SKIP_COATS:
            for k in spec["skip_coats_for"]:
                for tag in TAGS:
                    r.pop(k + tag, None)
        feats[c] = r
    race_center(feats, spec["race_center"])
    return feats


def ranked(feats: dict[str, dict], keys) -> dict[str, dict]:
    """場×日の平均を引いた後の値を、数値ごとに 0〜1 の順位に直した写し(同じ値は平均の順位)。"""
    import pandas as pd

    out = {c: {"cadence": r.get("cadence")} for c, r in feats.items()}
    for k in keys:
        for tag in TAGS:
            cen = repro.centered(feats, k + tag)
            if not cen:
                continue
            cs = list(cen)
            rk = pd.Series([cen[c] for c in cs]).rank(method="average").to_numpy() / (len(cs) + 1)
            for c, x in zip(cs, rk):
                out[c][k + tag] = float(x)
    return out


def complete_pairs(targets: list[dict], feats: dict[str, dict]) -> list[tuple[str, str]]:
    pairs: dict[str, dict[int, str]] = {}
    for t in targets:
        pairs.setdefault(t["horse_id"], {})[t["run"]] = clip_id(t)
    measured = {c for c, r in feats.items() if r.get("cadence") is not None}
    return [(p[1], p[2]) for p in pairs.values() if 1 in p and 2 in p and p[1] in measured and p[2] in measured]


def pair_gate(complete: list[tuple[str, str]], feats: dict[str, dict], key: str, min_rate: float) -> dict:
    """B の組 ÷ 土台の組が、全体と場ごと(1 走目の場)で min_rate 以上か。"""
    has = {c for c, r in feats.items() if r.get(key) is not None}
    by: dict[str, list[int]] = {}
    for a, b in complete:
        x = by.setdefault(a[8:10], [0, 0])
        x[0] += a in has and b in has
        x[1] += 1
    n = sum(v[0] for v in by.values())
    rate = n / len(complete) if complete else 0.0
    ok = bool(complete) and rate >= min_rate and all(v[0] / v[1] >= min_rate for v in by.values() if v[1])
    return {"rate": round(rate, 3), "by_venue": {k: f"{a}/{b}" for k, (a, b) in sorted(by.items())}, "ok": ok}


def a_control(feats: dict[str, dict], key: str, rng, nb: int) -> dict:
    """A の対照: 前半はその馬、後半は同じレースの別の馬(場×日の平均を引いた後)。"""
    h1, h2 = repro.centered(feats, key + "_h1"), repro.centered(feats, key + "_h2")
    by: dict[str, list[str]] = {}
    for c in sorted(h2):
        by.setdefault(c[:12], []).append(c)
    pairs = []
    for c in sorted(h1):
        cand = [d for d in by.get(c[:12], []) if d != c]
        if cand:
            pairs.append((h1[c], h2[cand[int(rng.integers(0, len(cand)))]]))
    x = np.array(pairs, float) if pairs else np.zeros((0, 2))
    return {"n": len(x), "icc": round(repro.icc1(x), 3) if len(x) >= 3 else None, "ci": repro.boot_ci(x, nb, rng)}


def coat_b(feats: dict[str, dict], complete, key: str, coat_by_clip: dict[str, str], rng, nb: int) -> dict:
    """毛艶の感度: 毛色の中で平均を引いた値の B(振り分けには使わない)。"""
    cen = repro.centered(feats, key)
    by: dict[str, list[float]] = {}
    for c, x in cen.items():
        by.setdefault(coat_by_clip.get(c) or "不明", []).append(x)
    mean = {k: float(np.mean(v)) for k, v in by.items()}
    adj = {c: x - mean[coat_by_clip.get(c) or "不明"] for c, x in cen.items()}
    x = np.array([[adj[a], adj[b]] for a, b in complete if a in adj and b in adj], float)
    return {"n": len(x), "icc": round(repro.icc1(x), 3) if len(x) >= 3 else None,
            "ci": repro.boot_ci(x, nb, rng) if len(x) >= 3 else None}


def _between(ci) -> bool:
    return ci is not None and all(v is not None and math.isfinite(v) for v in ci) and ci[0] <= 0 <= ci[1]


def classify(f: str, raw: dict, rk: dict, actl: dict, gate: dict, spec: dict) -> str:
    if not gate["ok"]:
        return "判定しない(組が足りない)"
    if not (_between(raw["control_centered"]["ci"]) and _between(rk["control_centered"]["ci"]) and _between(actl["ci"])):
        return "判定しない(対照が 0 を含まない)"

    def meets(res: dict, part: str) -> bool:
        icc, lo = res[part]["icc"], res[part]["ci"][0]
        th = spec[part]
        return all(v is not None and math.isfinite(v) for v in (icc, lo)) and icc >= th["point"] and lo >= th["lower"]

    a_ok = meets(raw, "A_halves") and meets(rk, "A_halves")
    b_ok = meets(raw, "B_pairs") and meets(rk, "B_pairs")
    if a_ok and b_ok:
        return spec["pair_label"].get(f, "馬の性質")
    return "その日の状態の候補" if a_ok else "使わない(測りの誤差)"


def evaluate(targets: list[dict], feats: dict[str, dict], base: dict, coat_by_clip: dict[str, str], spec: dict) -> dict:
    """merge の後の値から、数値ごとの A・B・対照・門・振り分け(設計 1 章)。"""
    keys = spec["features"]
    raw = repro.analyze(targets, feats, {**spec, "features": keys})
    rk = repro.analyze(targets, ranked(feats, keys), {**spec, "features": keys})
    complete = complete_pairs(targets, feats)
    rng = np.random.default_rng(spec["seed"] + 1)
    out = {k: raw[k] for k in ("pairs", "complete", "complete_rate", "complete_by_venue")}
    out["features"] = {}
    for f in keys:
        r0, r1 = raw["features"][f], rk["features"][f]
        actl = a_control(feats, f, rng, spec["bootstrap"])
        gate = pair_gate(complete, feats, f, spec["min_feature_pairs"])
        vals = [r[f] for r in feats.values() if r.get(f) is not None]
        res = {"raw": {k: v for k, v in r0.items() if k != "class"},
               "rank": {k: r1[k] for k in ("A_halves", "B_pairs", "control_centered")},
               "a_control": actl, "gate": gate,
               "zero_frac": round(float(np.mean(np.array(vals) == 0)), 3) if vals else None,
               "class": classify(f, r0, r1, actl, gate, spec)}
        ref = spec["second_look_ref"].get(f)
        if ref:
            pr = [(feats[c][f], base[c][ref]) for c in feats if feats[c].get(f) is not None and base.get(c, {}).get(ref) is not None]
            res["second_look"] = {"ref": ref, "n": len(pr), "spearman": round(repro.spearman(
                np.array([a for a, _ in pr]), np.array([b for _, b in pr])), 3) if len(pr) > 2 else None}
        if f in spec["coat_sensitivity"]:
            res["coat_b"] = coat_b(feats, complete, f, coat_by_clip, rng, spec["bootstrap"])
        out["features"][f] = res
    if out["complete_rate"] < spec["min_complete"]:
        out["note"] = f"組がそろった割合 {out['complete_rate']} が {spec['min_complete']} 未満: 判定しないで相談"
    return out


def coats_for(horse_ids) -> dict[str, str]:
    from keiba_ai.sources import central_db

    db = central_db("research", until="2025-11-30").path
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        ids = set(horse_ids)
        return {h: coat for h, coat in c.execute("SELECT horse_id, coat FROM horses_jv").fetchall() if h in ids}
    finally:
        c.close()


def _clean(x):
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    return x


def cmd_hashes(_args) -> int:
    print(json.dumps(all_shas(), ensure_ascii=False, indent=1))
    return 0


def cmd_counts(_args) -> int:
    targets = json.loads(TARGETS.read_text(encoding="utf-8"))["clips"]
    done = fetch.load_manifest()
    ok = [clip_id(t) for t in targets if done.get((t["pid"], t["nn"]), {}).get("status") == "ok"]
    res = {"ok_clips": len(ok)}
    for name, p, key in (("gait", GAIT, "gait"), ("looks", LOOKS, "looks")):
        rows = read_rows(p)
        sha = sha256(CODE[key])
        fails: dict[str, int] = {}
        for c in ok:
            if c in rows and "fail" in rows[c]:
                fails[rows[c]["fail"]] = fails.get(rows[c]["fail"], 0) + 1
        res[name] = {"rows": sum(c in rows for c in ok), "left": sum(c not in rows for c in ok), "fails": fails,
                     "code_mismatch": sum(1 for c in ok if c in rows and rows[c].get("code") != sha)}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_devcheck(args) -> int:
    """11/01(開発用)の値の出る割合・0 の割合・分布だけ。ICC は出さない(設計 3 章 1)。v1.2 の 6 つは今の行と比べる。"""
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    rows = {**{c: dict(r) for c, r in read_rows(Path(args.gait)).items()}}
    for c, r in read_rows(Path(args.looks)).items():
        rows.setdefault(c, {}).update(r)
    res: dict = {"clips": len(rows), "features": {}}
    for f in spec["candidates"]:
        for tag in TAGS:
            v = np.array([r[f + tag] for r in rows.values() if r.get(f + tag) is not None], float)
            res["features"][f + tag] = {"n": int(len(v)), "rate": round(len(v) / len(rows), 3) if rows else None,
                                        "zero_frac": round(float(np.mean(v == 0)), 3) if len(v) else None,
                                        "p10_50_90": [round(float(np.percentile(v, q)), 4) for q in (10, 50, 90)] if len(v) else None}
    if args.old:
        old, new = read_rows(Path(args.old)), read_rows(Path(args.looks))
        cmp = {}
        for k in ("lather", "lather_neck", "gloss_hi", "gloss_peak", "depth_mid", "tuck_rise"):
            both = [(old[c].get(k), new[c].get(k)) for c in old if c in new]
            diff = [abs(a - b) for a, b in both if a is not None and b is not None]
            cmp[k] = {"pairs": len(both), "both_values": len(diff), "max_abs_diff": max(diff) if diff else None,
                      "none_mismatch": sum((a is None) != (b is None) for a, b in both)}
        res["v12_compare"] = cmp
    print(json.dumps(_clean(res), ensure_ascii=False, indent=1))
    return 0


def cmd_run(_args) -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ。やり直すなら設計を直して台帳に書く)")
    shas = all_shas()
    why = ledger_problem(LEDGER.read_text(encoding="utf-8"), shas)
    if why:
        raise SystemExit(why)
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    targets = json.loads(TARGETS.read_text(encoding="utf-8"))["clips"]
    done = fetch.load_manifest()
    ok = [clip_id(t) for t in targets if done.get((t["pid"], t["nn"]), {}).get("status") == "ok"]
    base, gait, looks = read_rows(BASE), read_rows(GAIT), read_rows(LOOKS)
    if len(ok) != spec["expect"]["ok_clips"]:
        raise SystemExit(f"取得できた本数 {len(ok)} が {spec['expect']['ok_clips']} と違う")
    for name, rows, key in (("歩き方", gait, "gait"), ("見た目", looks, "looks")):
        left = [c for c in ok if c not in rows]
        bad = [c for c in ok if c in rows and rows[c].get("code") != shas[key]]
        if left or bad:
            raise SystemExit(f"{name}の行がそろっていない: 残り {len(left)} 本・code の違う行 {len(bad)} 本")
    coat_of = coats_for({t["horse_id"] for t in targets})
    feats = merge(targets, base, gait, looks, coat_of, spec)
    if len(complete_pairs(targets, feats)) != spec["expect"]["complete_pairs"]:
        raise SystemExit("組の土台が段 3a の 2,102 組と合わない")
    coat_by_clip = {clip_id(t): coat_of.get(t["horse_id"]) for t in targets}
    res = {"shas": shas, "n_tried": len(spec["candidates"]), "excluded_zero": spec["excluded_zero"],
           **evaluate(targets, feats, base, coat_by_clip, spec)}
    res = _clean(res)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({f: r["class"] for f, r in res["features"].items()}, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("hashes", "counts", "run"):
        sub.add_parser(name)
    p = sub.add_parser("devcheck")
    p.add_argument("--gait", required=True)
    p.add_argument("--looks", required=True)
    p.add_argument("--old")
    a = ap.parse_args(argv)
    return {"hashes": cmd_hashes, "counts": cmd_counts, "run": cmd_run, "devcheck": cmd_devcheck}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
