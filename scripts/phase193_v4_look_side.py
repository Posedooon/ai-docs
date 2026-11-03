"""phase193 地方 v4 の look の副の比べ(reports/phase193_v4_look_side_design.md)。記述だけ・読み取りのみ・ネットワークなし。

  python scripts/phase193_v4_look_side.py register      登録(look 1 の前に 1 回): このスクリプトと M0* の sha256 を書く
  python scripts/phase193_v4_look_side.py verify        登録の対象が変わっていないか(空なら一致)
  python scripts/phase193_v4_look_side.py side --k N    phase122 の look N の直後に 1 回。S0〜S3

S0 = 登録の M0 − M0*、S1 = M0* − v4、S2 = 素の q − v4、S3 = M0* − v4τ(勝ちの対数損失の平均の差。正なら右側の方が良い)。
D(主)= 登録の M0 − v4 = S0 + S1。主の合否・境界は nar_v4_forward.py のまま(このスクリプトは変えない・読まない)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_market_base as nmb  # noqa: E402
import nar_v4_forward as fw  # noqa: E402

LOG = ROOT / "reports" / "phase193_logs"
REG_PATH = LOG / "registration.json"
M0STAR = ROOT / "config" / "nar_market_base.json"
M0STAR_SHA = "5961332b8736ce3f62e49133d8ee8570c49ac951529358508bcd2c846449af9e"  # commit add44e5(phase190)
MODULES = ("scripts/phase193_v4_look_side.py", "config/nar_market_base.json", "scripts/nar_market_base.py")
D_TOL = 1e-9  # look の D と計算し直した D の許す差
MIN_RUNNERS_M0STAR = 5  # M0* を作ったレースの頭数の下限(3〜4 頭は外挿)
SPEC = {
    "S": {"S0": "登録の M0 − M0*", "S1": "M0* − v4(τ なし、主と同じ)", "S2": "素の q − v4(q = 写しの単勝の 1/オッズをレースで合計 1)",
          "S3": "M0* − v4τ(config/nar_v4_model.json の tau、10/26 に固定)"},
    "races": "look k と同じ期間・同じ collect / to_row の全レース(主と同じ)。5 頭以上だけの S1 も並べて書く(記述)",
    "interval": "主と同じ開催日のブロックのブートストラップ(nar_v4_registration の n_boot・seed)、95%",
    "reading": "主の合否・影への昇格の流れは変えない。S1 か S2 の点が 0 以下なら、look の報告の最初に「作り直した見立て・素のオッズと比べると v4 の上積みは見えない"
               "(古い見立ての癖の分かもしれない)」と書く。S0〜S3 で続ける・止めるを決めない。「確認できた」「有意」とは書かない",
    "rerun": "_started の後に落ちたら、ユーザーの承認で _started を消して 1 回だけやり直す(台帳に 1 行)",
}


def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def register(path: Path | None = None, now=datetime.now) -> dict:
    path = path or REG_PATH
    if path.exists():
        raise SystemExit(f"{path.name} があるので止める(登録は 1 回)")
    if sha(M0STAR) != M0STAR_SHA:
        raise SystemExit("config/nar_market_base.json が phase190 の版と違う")
    reg = {"registered_at": now(fw.JST).isoformat(timespec="seconds"), "head": head(),
           "modules": {m: sha(ROOT / m) for m in MODULES}, "v4_registration_sha256": sha(fw.REG_PATH), "spec": SPEC,
           "note": "phase193 地方 v4 の look の副(記述)。主の合否は変えない。設計 reports/phase193_v4_look_side_design.md"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def verify(path: Path | None = None) -> list[str]:
    path = path or REG_PATH
    if not path.exists():
        return [f"{path.name} が無い"]
    reg = json.loads(path.read_text(encoding="utf-8"))
    bad = [m for m, h in reg["modules"].items() if sha(ROOT / m) != h]
    if reg.get("v4_registration_sha256") != sha(fw.REG_PATH):
        bad.append(str(fw.REG_PATH.relative_to(ROOT)))
    return bad


def apply_tau(p: np.ndarray, tau: float) -> np.ndarray:
    """keiba_ai.nar_model.apply_tau の写し(下限 1e-12 → べき乗 → 正規化)。写すのは、あちらの変更で S3 が動かないため。"""
    p = np.asarray(p, dtype=float)
    if tau == 1.0:
        return p
    p = np.power(np.clip(p, 1e-12, None), tau)
    return p / p.sum()


def winner_losses(rows, art: dict, cfg: dict) -> dict[str, np.ndarray]:
    """レースごとの勝ち馬の −log p(m0・star・q・v4・v4t)と頭数。"""
    m0, mv4, knots, groups = fw.load_models(art)
    out = {k: [] for k in ("m0", "star", "q", "v4", "v4t", "n")}
    for r in rows:
        q, p0, p4 = fw.probs(r, m0, mv4, knots, groups)
        i = next(j for j, k in enumerate(r.keys) if r.finish[k] == 1)
        for key, p in (("m0", p0), ("star", nmb.race_win_probs(cfg, q)), ("q", q), ("v4", p4), ("v4t", apply_tau(p4, art["tau"]))):
            out[key].append(-np.log(max(float(p[i]), 1e-12)))
        out["n"].append(len(r.keys))
    return {k: np.array(v) for k, v in out.items()}


def diffs(ll: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {"S0": ll["m0"] - ll["star"], "S1": ll["star"] - ll["v4"], "S2": ll["q"] - ll["v4"], "S3": ll["star"] - ll["v4t"]}


def summary(values: np.ndarray, dates: list[str], n_boot: int, seed: int) -> dict:
    if not len(values):
        return {"races": 0, "point": None, "ci95": None}
    boot = fw.block_boot(values, dates, n_boot, seed)
    return {"races": int(len(values)), "point": float(values.mean()), "ci95": [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))]}


def run_side(k: int, now=datetime.now) -> dict:
    bad = verify() + [f"v4: {b}" for b in fw.verify()]
    if bad:
        raise SystemExit(f"登録の対象が変わっている: {bad}")
    look_path = fw.LOG / f"look_{k}.json"
    if not look_path.exists():
        raise SystemExit(f"look {k} がまだ(副は look の直後に 1 回)")
    outp, started = LOG / f"side_look_{k}.json", LOG / f"side_look_{k}_started.json"
    if outp.exists() or started.exists():
        raise SystemExit(f"look {k} の副はすでに始めている(1 回。落ちたときのやり直しは設計の守りの節)")
    look = json.loads(look_path.read_text(encoding="utf-8"))
    period = tuple(look["period"])
    spec = json.loads(fw.REG_PATH.read_text(encoding="utf-8"))["spec"]
    art = json.loads(fw.MODEL_PATH.read_text(encoding="utf-8"))
    cfg = json.loads(M0STAR.read_text(encoding="utf-8"))
    conn = fw._conn()
    try:
        recs, _reasons = fw.collect(conn, period)
    finally:
        conn.close()
    snaps = hashlib.sha256("".join(sorted(r["sha"] for r in recs)).encode()).hexdigest()
    rows = [fw.to_row(r) for r in recs]
    ll = winner_losses(rows, art, cfg)
    d_main = ll["m0"] - ll["v4"]
    # look と同じレース・同じ D でなければ何も書かずに止める(S0 + S1 = D が成り立たないまま 1 回を使わない)
    same = (len(rows) == look["races"] and snaps == look["hash"]["snapshots"]
            and len(rows) > 0 and abs(float(d_main.mean()) - look["D"]["point"]) <= D_TOL)
    if not same:
        raise SystemExit(f"look {k} と食い違う(レース {len(rows)} 対 {look['races']}、写しの sha の一致 {snaps == look['hash']['snapshots']})。何も書かずに止める")
    LOG.mkdir(parents=True, exist_ok=True)
    started.write_text(json.dumps({"at": now(fw.JST).isoformat(timespec="seconds"), "head": head()}), encoding="utf-8")
    dates = [r.date for r in rows]
    S = diffs(ll)
    big = ll["n"] >= MIN_RUNNERS_M0STAR
    by_month: dict[str, list[float]] = {}
    for v, d in zip(S["S1"], dates):
        by_month.setdefault(d[:7], []).append(float(v))
    res = {name: summary(v, dates, spec["n_boot"], spec["seed"]) for name, v in S.items()}
    s1_le0, s2_le0 = res["S1"]["point"] <= 0, res["S2"]["point"] <= 0
    out = {"made_at": now(fw.JST).isoformat(timespec="seconds"), "head": head(), "k": k, "period": list(period), "races": len(rows),
           "D_recomputed": float(d_main.mean()), "D_look": look["D"]["point"], "decision_look": look["decision"], "S": res,
           "S1_5plus": summary(S["S1"][big], [d for d, b in zip(dates, big) if b], spec["n_boot"], spec["seed"]),
           "under5_races": int((~big).sum()), "S1_by_month": {m: float(np.mean(v)) for m, v in sorted(by_month.items())},
           "flags": {"S1_le_0": bool(s1_le0), "S2_le_0": bool(s2_le0)},
           "first_line": ("作り直した見立て・素のオッズと比べると v4 の上積みは見えない(古い見立ての癖の分かもしれない)" if s1_le0 or s2_le0 else None),
           "hash": {"snapshots": snaps, "m0star": sha(M0STAR), "model": sha(fw.MODEL_PATH), "script": sha(Path(__file__))},
           "reading": SPEC["reading"]}
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("register", "verify", "side"))
    ap.add_argument("--k", type=int, choices=(1, 2, 3))
    a = ap.parse_args(argv)
    if a.mode == "register":
        reg = register()
        print(json.dumps({"registered_at": reg["registered_at"], "head": reg["head"][:12], "modules": reg["modules"]}, ensure_ascii=False, indent=1))
    elif a.mode == "verify":
        bad = verify()
        print(json.dumps({"ok": not bad, "changed": bad}, ensure_ascii=False))
        return 1 if bad else 0
    else:
        if a.k is None:
            ap.error("side には --k が要る")
        out = run_side(a.k)
        print(json.dumps({"k": out["k"], "races": out["races"], "flags": out["flags"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
