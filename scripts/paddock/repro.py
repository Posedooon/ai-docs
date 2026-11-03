"""phase201 段 3a: 対象(同じ馬の最初の 2 走)を作り、測りの精度と 2 走の再現性を出す(設計 reports/phase201_stage3a_design.md)。

本体の環境で動かす。通信なし。
  uv run python scripts/paddock/repro.py targets   対象を reports/phase201_logs/targets_3a.json に書く
                                                   (手元の DB は race_id・日付・場・馬の ID・馬番・馬名だけ読む)
  uv run python scripts/paddock/repro.py hashes    台帳の開始の行に書く sha256(物差しと対象)と件数
  uv run python scripts/paddock/repro.py run       1 回だけ。台帳の開始の行と全件がそろうまで動かない
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import fetch  # noqa: E402

SPEC = ROOT / "config" / "paddock_stage3a.json"
TARGETS = ROOT / "reports" / "phase201_logs" / "targets_3a.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
OUT = ROOT / "reports" / "phase201_logs" / "stage3a_repro.json"
FEATS = ROOT / "data" / "paddock" / "features" / "3a.jsonl"
START_MARK = "phase201 段 3a 再現性の run の開始の行"


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build_targets(db: Path, period: list[str]) -> dict:
    """期間に 2 回以上出馬表に載った馬の、日付順の最初の 2 走。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = c.execute(
            "SELECT r.race_id, r.date, r.track_code, e.horse_id, e.horse_number, e.horse_name "
            "FROM entries e JOIN races r USING(race_id) WHERE r.date BETWEEN ? AND ? "
            "ORDER BY e.horse_id, r.date, r.race_id", period).fetchall()
    finally:
        c.close()
    runs: dict[str, list[dict]] = {}
    for race_id, date, track, hid, num, name in rows:
        if hid is None or num is None:
            continue
        runs.setdefault(hid, []).append({"pid": date.replace("-", "") + track + race_id[-2:],
                                         "nn": f"{int(num):02d}", "horse_id": hid, "name": name})
    clips = [{**r, "run": k} for _, rs in sorted(runs.items()) if len(rs) >= 2 for k, r in enumerate(rs[:2], 1)]
    return {"period": period, "db": db.name, "horses": len(clips) // 2, "clips": clips}


def icc1(x: np.ndarray) -> float:
    """一元配置の ICC(1)。x は (群の数, 2)。組が 3 つ未満(空を含む)なら値なし。"""
    if x.ndim != 2 or len(x) < 3:
        return float("nan")
    n, k = x.shape
    means = x.mean(axis=1)
    msb = k * ((means - x.mean()) ** 2).sum() / (n - 1)
    msw = ((x - means[:, None]) ** 2).sum() / (n * (k - 1))
    den = msb + (k - 1) * msw
    return float((msb - msw) / den) if den > 0 else float("nan")


def spearman(a: np.ndarray, b: np.ndarray) -> float:
    import pandas as pd

    return float(pd.Series(a).rank().corr(pd.Series(b).rank()))


def boot_ci(x: np.ndarray, n: int, rng) -> list[float]:
    """群(馬・動画)で引き直す 95% 区間。"""
    if len(x) < 3:
        return [float("nan"), float("nan")]
    vals = np.array([icc1(x[rng.integers(0, len(x), len(x))]) for _ in range(n)])
    return [round(float(np.nanpercentile(vals, 2.5)), 3), round(float(np.nanpercentile(vals, 97.5)), 3)]


def centered(feats: dict[str, dict], key: str) -> dict[str, float]:
    """場×日(race_id の先頭 10 桁)の平均を引いた値。"""
    groups: dict[str, list[float]] = {}
    for clip, r in feats.items():
        if r.get(key) is not None:
            groups.setdefault(clip[:10], []).append(r[key])
    mean = {g: float(np.mean(v)) for g, v in groups.items()}
    return {clip: r[key] - mean[clip[:10]] for clip, r in feats.items() if r.get(key) is not None}


def analyze(targets: list[dict], feats: dict[str, dict], spec: dict) -> dict:
    rng = np.random.default_rng(spec["seed"])
    nb = spec["bootstrap"]
    pairs: dict[str, dict[int, str]] = {}
    for t in targets:
        pairs.setdefault(t["horse_id"], {})[t["run"]] = f"{t['pid']}_{t['nn']}"
    pairs = {h: p for h, p in pairs.items() if 1 in p and 2 in p}
    measured = {c for c, r in feats.items() if r.get("cadence") is not None}
    complete = [(p[1], p[2]) for p in pairs.values() if p[1] in measured and p[2] in measured]
    by_venue: dict[str, list[int]] = {}
    for p in pairs.values():
        v = p[1][8:10]
        by_venue.setdefault(v, [0, 0])
        by_venue[v][1] += 1
        by_venue[v][0] += p[1] in measured and p[2] in measured
    out = {"pairs": len(pairs), "complete": len(complete),
           "complete_rate": round(len(complete) / len(pairs), 3) if pairs else 0.0,
           "complete_by_venue": {v: f"{a}/{b}" for v, (a, b) in sorted(by_venue.items())}, "features": {}}
    for f in spec["features"]:
        c_full = centered(feats, f)
        raw = {c: r[f] for c, r in feats.items() if r.get(f) is not None}
        # A 測りの精度: 同じ映像の前半と後半(それぞれ場×日の平均を引く)
        h1, h2 = centered(feats, f"{f}_h1"), centered(feats, f"{f}_h2")
        a_x = np.array([[h1[c], h2[c]] for c in h1 if c in h2])
        # B 2 走の再現性
        b_pairs = [(c1, c2) for c1, c2 in complete if c1 in c_full and c2 in c_full]
        b_x = np.array([[c_full[c1], c_full[c2]] for c1, c2 in b_pairs])
        # 対照: 2 走目を同じ場・日の別の馬に差し替える
        pool: dict[str, list[str]] = {}
        for c in c_full:
            pool.setdefault(c[:10], []).append(c)
        horse_of = {c: h for h, p in pairs.items() for c in p.values()}
        ctrl = []
        for c1, c2 in b_pairs:
            cand = [c for c in pool.get(c2[:10], []) if horse_of.get(c) != horse_of.get(c1) and c != c2]
            if cand:
                ctrl.append((c1, cand[int(rng.integers(0, len(cand)))]))
        ctrl_c = np.array([[c_full[a], c_full[b]] for a, b in ctrl])
        ctrl_r = np.array([[raw[a], raw[b]] for a, b in ctrl])
        diff = [(c1, c2) for c1, c2 in b_pairs if c1[8:10] != c2[8:10]]
        diff_x = np.array([[c_full[a], c_full[b]] for a, b in diff])
        res = {
            "A_halves": {"n": len(a_x), "icc": round(icc1(a_x), 3), "ci": boot_ci(a_x, nb, rng)},
            "B_pairs": {"n": len(b_x), "icc": round(icc1(b_x), 3), "ci": boot_ci(b_x, nb, rng),
                        "spearman": round(spearman(b_x[:, 0], b_x[:, 1]), 3) if len(b_x) > 2 else None},
            "control_centered": {"n": len(ctrl_c), "icc": round(icc1(ctrl_c), 3), "ci": boot_ci(ctrl_c, nb, rng)},
            "control_raw": {"n": len(ctrl_r), "icc": round(icc1(ctrl_r), 3)},
            "different_venue": {"n": len(diff_x), "icc": round(icc1(diff_x), 3)},
        }
        a_ok = res["A_halves"]["icc"] >= spec["A_halves"]["point"] and res["A_halves"]["ci"][0] >= spec["A_halves"]["lower"]
        b_ok = res["B_pairs"]["icc"] >= spec["B_pairs"]["point"] and res["B_pairs"]["ci"][0] >= spec["B_pairs"]["lower"]
        lo, hi = res["control_centered"]["ci"]
        ctrl_ok = lo <= 0 <= hi
        res["class"] = ("判定しない(対照が 0 を含まない)" if not ctrl_ok else
                        "馬の性質" if a_ok and b_ok else "その日の状態の候補" if a_ok else "使わない(測りの誤差)")
        out["features"][f] = res
    if out["complete_rate"] < spec["min_complete"]:
        out["note"] = f"組がそろった割合 {out['complete_rate']} が {spec['min_complete']} 未満: 判定しないで相談"
    return out


def cmd_targets(_args) -> int:
    from keiba_ai.sources import central_db

    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    db = central_db("research", until=spec["period"][1]).path
    t = build_targets(db, spec["period"])
    TARGETS.parent.mkdir(parents=True, exist_ok=True)
    TARGETS.write_text(json.dumps(t, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"馬 {t['horses']} 頭・動画 {len(t['clips'])} 本 → {TARGETS.relative_to(ROOT)}")
    return 0


def cmd_hashes(_args) -> int:
    t = json.loads(TARGETS.read_text(encoding="utf-8"))
    print(json.dumps({"spec_sha256": sha256(SPEC), "targets_sha256": sha256(TARGETS), "horses": t["horses"],
                      "clips": len(t["clips"])}, ensure_ascii=False, indent=1))
    return 0


def cmd_run(_args) -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ。やり直すなら設計を直して台帳に書く)")
    ledger = LEDGER.read_text(encoding="utf-8")
    if not any(START_MARK in line and sha256(SPEC) in line and sha256(TARGETS) in line for line in ledger.splitlines()):
        raise SystemExit("台帳に開始の行(物差しと対象の sha256 つき)が無い")
    targets = json.loads(TARGETS.read_text(encoding="utf-8"))["clips"]
    done = fetch.load_manifest()
    left = [t for t in targets if not ((t["pid"], t["nn"]) in done and fetch._final(done[(t["pid"], t["nn"])]))]
    feats = {}
    if FEATS.exists():
        for line in FEATS.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            feats[r["clip"]] = r
    ok = [f"{t['pid']}_{t['nn']}" for t in targets if done.get((t["pid"], t["nn"]), {}).get("status") == "ok"]
    no_feat = [c for c in ok if c not in feats]
    if left or no_feat:
        raise SystemExit(f"まだそろっていない: 取得の残り {len(left)} 本・数値の残り {len(no_feat)} 本")
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    res = {"spec_sha256": sha256(SPEC), "targets_sha256": sha256(TARGETS), **analyze(targets, feats, spec)}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("targets", "hashes", "run"):
        sub.add_parser(name)
    args = ap.parse_args(argv)
    return {"targets": cmd_targets, "hashes": cmd_hashes, "run": cmd_run}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
