"""phase313 2 章: 「今日の馬場での実績」の側ごとの量(±0.30pt)を、オッズ比を一定にずらす形 b に写す(2026-11-19)。

設計書: reports/phase313_nar_going_record_shift_design.md v0.3 の 1・2 章。
- 行: phase308 の評価の行(2024-10-01〜2026-06-30・ダート・5 頭以上、23,425 レース)。読み込みは phase308 の _prepare をそのまま呼ぶ。
- 側: phase308 の g_own(phase306 の GoingHistory と同じ式。前日までの 365 日・縮小 k = 3・DNF は 1.0)を、そのレースの
  正式の馬場の群で作り、今日の群で 1 走以上ある馬のうち g ≤ 境の下 = 良い側、g ≥ 境の上 = 悪い側(phase308 の counts の境)。
- 各側で「予想の 3着内率 p」(nar_v1 + 表示の補正の最新版。phase308 の model_p3)を集め、
  mean(σ(logit(p_c) + b) − p) = ±0.0030 となる b を二分法で解く(p_c = clip(p, 1e-6, 1 − 1e-6))。
- **着順(data.fin・3着内)と市場の見込みは読まない**。phase308 の Data には入っているが、この道具は読まない・集計しない。
  phase308 の量を形だけ写した物で、新しい成績の読みではない(何回動かしても登録には触れない)。
- 守り: 行の指紋・枠組みの指紋・境・レース数・予想と表示の補正のファイルの sha256 が phase308 の counts と同じ、
  2 つの側の頭数の合計が 141,692(設計 4 章)。違えば止まる。DB を読む前に phase306 の resource_guard(False)。
- 食い違いの数も予想の数字だけ: b を当てた後の 3着内率の順(3着内率 → 勝率 → 馬番の小さい方)で、一番高い馬・上位 5 頭の
  順が替わるレース数(phase305 と同じ数え方。勝率は p'/p で動かす)。

使い方(本体のフォルダで):
  uv run python -B reports/phase313_logs/fit_shift.py selftest   DB を使わない(作り物の p で b を解く)
  uv run python -B reports/phase313_logs/fit_shift.py run        → shift_fit.json・shift_fit.md
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent  # reports/phase313_logs
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

P308_COUNTS = ROOT / "reports" / "phase308_logs" / "counts.json"
OUT, REPORT = HERE / "shift_fit.json", HERE / "shift_fit.md"
DESIGN = "reports/phase313_nar_going_record_shift_design.md v0.3 1・2章"
HEAD_LINE = "phase308 の量を形だけ写した物で、着順は読んでいない"
A_PT = {"良い側": 0.30, "悪い側": -0.30}  # 設計 2 章(ユーザーの決め 11/18「1」= 半分。+1.354 − 0.162 = 1.19pt の半分を左右に同じだけ)
EXPECT_RACES = 23425
EXPECT_HEADS = 141692  # 設計 4 章(2 つの側の合計)
CONF_FILES = ("config/nar_model.json", "config/nar_top3_display.json")
P_CLIP = 1e-6
P_GRID = (0.02, 0.05, 0.10, 0.20, 0.30, 0.50, 0.70)
TOL = 1e-9
TOPK = 5


# ---- 形(純粋) ------------------------------------------------------------------------------------------
def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def logit(p):
    pc = np.clip(np.asarray(p, dtype=float), P_CLIP, 1 - P_CLIP)
    return np.log(pc / (1 - pc))


def mean_move(p: np.ndarray, b: float) -> float:
    return float(np.mean(sigmoid(logit(p) + b) - p))


def solve_b(p: np.ndarray, a: float) -> float:
    """mean(σ(logit(p_c) + b) − p) = a の b(二分法。b について単調に増える)。"""
    p = np.asarray(p, dtype=float)
    lo, hi = -30.0, 30.0
    if not (mean_move(p, lo) < a < mean_move(p, hi)):
        raise SystemExit(f"a = {a} が解ける幅の外")
    for _ in range(300):
        mid = 0.5 * (lo + hi)
        if mean_move(p, mid) < a:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-15:
            break
    return 0.5 * (lo + hi)


def order_of(p3, pw, nums) -> list:
    """画面の並びと同じ規則(3着内率 → 勝率 → 馬番の小さい方)。"""
    return sorted(range(len(p3)), key=lambda i: (-p3[i], -pw[i], nums[i]))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def r2(x):
    return None if x is None else round(float(x), 2)


# ---- run ------------------------------------------------------------------------------------------------
def run() -> dict:
    import phase306_nar_going as p
    import phase308_nar_going_elements as q
    from keiba_ai import nar_model as nm

    c308 = json.loads(P308_COUNTS.read_text(encoding="utf-8"))
    for f in CONF_FILES:  # 予想と表示の補正が phase308 の数えの時点と同じ(違えば p が phase308 の行の数字にならない)
        if sha(ROOT / f) != c308["code_sha256"].get(f):
            raise SystemExit(f"{f} が phase308 の counts の時点と違う")
    guard = p.resource_guard(False)  # DB を読む前(平日 07:30〜21:30・確約の残り 6GB 以上)
    art, data, prod, fr = q._prepare(nm.NAR_DB, nm.JRA_DBS)
    fr.t_lo, fr.t_hi = q.own_thresholds(fr)
    now = {**p.data_hashes(data), **q.frame_hashes(fr)}
    for key in ("race_id_sha256", "block_counts", "frame_sha256"):
        if now[key] != c308[key]:
            raise SystemExit(f"phase308 の counts の時点と違う: {key}")
    if [fr.t_lo, fr.t_hi] != list(c308["own_thresholds"]):
        raise SystemExit(f"境が phase308 の counts と違う: {[fr.t_lo, fr.t_hi]} / {c308['own_thresholds']}")
    if len(fr.ev) != EXPECT_RACES:
        raise SystemExit(f"評価の行のレース数が {len(fr.ev)}(期待 {EXPECT_RACES})")
    good, bad = fr.own_flags(q.GRP_OF_RAW[fr.shuffle.raw_all])  # 実際の(正式の)馬場の群で作った g_own の側
    if int(good.sum() + bad.sum()) != EXPECT_HEADS or (good & bad).any():
        raise SystemExit(f"2 つの側の頭数が {int(good.sum())} + {int(bad.sum())}(期待の合計 {EXPECT_HEADS})")
    p3_all = q.model_p3(data, art, p.latest_iso())  # 予想の 3着内率だけを読む(着順・市場の見込みは読まない)
    i, j = fr.ev[fr.ent_race], fr.ent_slot
    p3 = p3_all[i, j]
    pw = prod["win"][i, j]
    if not (np.isfinite(p3[good | bad]).all() and np.isfinite(pw[good | bad]).all()):
        raise SystemExit("側に入る馬に予想の数字の無い馬がいる")
    fits, B = [], {}
    for name, m in (("良い側", good), ("悪い側", bad)):
        pp = p3[m]
        a = A_PT[name] / 100.0
        b = solve_b(pp, a)
        mv = mean_move(pp, b)
        act = (sigmoid(logit(pp) + b) - pp) * 100
        B[name] = b
        fits.append({"side": name, "n": int(m.sum()), "races": int(len(np.unique(fr.ent_race[m]))), "a_pt": A_PT[name],
                     "b": round(b, 6), "b_full": b, "odds_ratio": round(float(np.exp(b)), 4),
                     "mean_move_ok": abs(mv - a) < TOL, "mean_move_diff": abs(mv - a),
                     "p_mean": round(float(pp.mean()), 4), "p_median": round(float(np.median(pp)), 4),
                     "move_at_p_pt": {f"{int(round(x * 100))}%": r2((sigmoid(logit(x) + b) - x) * 100) for x in P_GRID},
                     "move_actual_pt": {"min": r2(act.min()), "median": r2(np.median(act)), "max": r2(act.max()),
                                        "share_ge_1pt": round(float((np.abs(act) >= 1.0).mean()), 4)}})
    if not all(f["mean_move_ok"] for f in fits):
        raise SystemExit("平均の動きが a と合わない側がある")

    # 食い違いの数(予想の数字だけ): b を当てた後の 3着内率の順
    shift = np.where(good, B["良い側"], np.where(bad, B["悪い側"], 0.0))
    top1 = top5 = hit_races = 0
    starts = np.concatenate([[0], np.cumsum(fr.n)])
    for k in range(len(fr.ev)):
        sl = slice(starts[k], starts[k + 1])
        sh = shift[sl]
        if not (sh != 0).any():
            continue
        hit_races += 1
        a3, aw, nums = p3[sl], pw[sl], fr.num[sl]
        b3 = np.where(sh != 0, sigmoid(logit(a3) + sh), a3)
        bw = np.where((sh != 0) & (a3 > 0), aw * b3 / np.where(a3 > 0, a3, 1.0), aw)
        o0, o1 = order_of(a3, aw, nums), order_of(b3, bw, nums)
        top1 += int(o0[0] != o1[0])
        top5 += int(o0[:TOPK] != o1[:TOPK])
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return {"head_line": HEAD_LINE, "design": DESIGN,
            "source": {"phase308_counts_sha256": sha(P308_COUNTS), **{f: sha(ROOT / f) for f in CONF_FILES},
                       "race_id_sha256": now["race_id_sha256"], "frame_sha256": now["frame_sha256"],
                       "thresholds": [fr.t_lo, fr.t_hi], "races": int(len(fr.ev)), "entries": int(len(fr.ent_race)),
                       "commit": head, "made_at": datetime.now().isoformat(timespec="seconds"), "guard": guard},
            "rule": {"form": "p' = σ(logit(clip(p, 1e-6, 1-1e-6)) + b)、mean(p' − p) = a_pt/100 を二分法",
                     "sides": "今日の群で 1 走以上ある馬のうち g_own ≤ 境の下 = 良い側・≥ 境の上 = 悪い側(phase308 の own_flags)",
                     "win": "勝率は p'/p で動かす", "order": "3着内率 → 勝率 → 馬番の小さい方",
                     "not_read": "着順(3着内)と市場の見込みは読まない"},
            "fits": fits,
            "disagree": {"races_with_shift": hit_races, "top1_changed": top1, "top5_order_changed": top5,
                         "races": int(len(fr.ev))}}


def report(res: dict) -> str:
    s = res["source"]
    L = [f"# {res['head_line']}", "",
         f"- 設計: {res['design']}。HEAD {s['commit']}・{s['made_at']}。",
         f"- 行: phase308 の評価の行 {s['races']:,} レース・{s['entries']:,} 頭。境 {s['thresholds'][0]:.6f}・{s['thresholds'][1]:.6f}"
         f"(phase308 の counts と同じ)。nar_model.json {s['config/nar_model.json'][:12]}・表示の補正 {s['config/nar_top3_display.json'][:12]}。",
         "", "## b(オッズ比を一定にずらす量)", "",
         "| 側 | 頭数 | レース | 量 pt | b | オッズ比 | p の平均 | p=10% の動き | p=30% | p=50% | 1pt 以上動く割合 |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for f in res["fits"]:
        g = f["move_at_p_pt"]
        L.append(f"| {f['side']} | {f['n']:,} | {f['races']:,} | {f['a_pt']:+.2f} | {f['b']:+.6f} | {f['odds_ratio']:.4f} | "
                 f"{f['p_mean']:.3f} | {g['10%']:+.2f} | {g['30%']:+.2f} | {g['50%']:+.2f} | {f['move_actual_pt']['share_ge_1pt']:.1%} |")
    d = res["disagree"]
    L += ["", "## 食い違いの数(予想の数字だけ。b を当てた後の 3着内率の順)", "",
          f"- 足し引きの当たるレース {d['races_with_shift']:,} / {d['races']:,}。一番高い馬が替わる {d['top1_changed']:,}・"
          f"上位 5 頭の順が替わる {d['top5_order_changed']:,}。"]
    return "\n".join(L) + "\n"


def selftest() -> None:
    rng = np.random.default_rng(313)
    p = np.clip(rng.beta(1.2, 3.5, size=3000), 0, 1)
    for a in (0.0030, -0.0030):
        b = solve_b(p, a)
        if abs(mean_move(p, b) - a) >= TOL:
            raise SystemExit(f"selftest: 平均の動きが a にならない a={a} b={b}")
        if np.sign(b) != np.sign(a):
            raise SystemExit(f"selftest: a と b の符号が違う a={a} b={b}")
        print(f"ok a={a:+.4f} b={b:+.6f} 平均の動き={mean_move(p, b):+.10f}")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "run"])
    cmd = ap.parse_args().cmd
    if cmd == "selftest":
        selftest()
        return
    res = run()
    md = report(res)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    REPORT.write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
