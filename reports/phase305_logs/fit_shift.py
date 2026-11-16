"""phase305 1・2 章: 地方の場の特徴の量(phase303 の a_pt)を、オッズ比を一定にずらす形 b に写す(2026-11-17)。

設計書: reports/phase305_nar_venue_shift_design.md v1.0 の 1・2 章。
- 対象 12 個: N01・N02・N03・N04・N06(枠)の A(外)・B(内)、N08・N09(この場の経験)の B(初めて)。
- 各(id, 側)で、phase303 が数えたのと同じ行(数える期間・予想と結べた馬・その側)の「予想の 3着内率 p」を集め、
  mean(σ(logit(p_c) + b) − p) = a_pt / 100 となる b を二分法で解く(p_c = clip(p, 1e-6, 1 − 1e-6))。
  頭数が venue_gap.json の heads.target と違えば止まる。
- **着順(3着内・勝ち)と市場の見込み(exp3)は使わない**。phase303 の Frame・H の行には入っているが、この道具は読まない・
  集計しない。phase303 の量を形だけ写した物で、新しい成績の読みではない(何回動かしても登録には触れない)。
- 読み込みは reports/phase303_logs/venue_gap.py(vg)の region_pass の地方の枝を写した物(関数は vg の物を呼ぶ。vg は変えない)。
- 食い違いの数も予想の数字だけ: b を当てた後の 3着内率で、一番高い馬・上位 5 頭の順が替わるレース数(順は vg.pick と同じ
  3着内率 → 勝つ見込み → 馬番の小さい方。勝つ見込みは p'/p で動かす)。動かすのは phase303 の行で側に入り予想と結べた馬だけ。

使い方(本体のフォルダで):
  uv run python -B reports/phase305_logs/fit_shift.py selftest   DB を使わない(作り物の p で b を解く)
  uv run python -B reports/phase305_logs/fit_shift.py run        → shift_fit.json・shift_fit.md(DB を読む前に vg.resource_guard(False))
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent  # reports/phase305_logs
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "phase303_logs"))

VG_JSON = ROOT / "reports" / "phase303_logs" / "venue_gap.json"
NAR_MODEL = ROOT / "config" / "nar_model.json"
OUT, REPORT = HERE / "shift_fit.json", HERE / "shift_fit.md"
DESIGN = "reports/phase305_nar_venue_shift_design.md v1.0 1・2章"
HEAD_LINE = "phase303 の量を形だけ写した物で、着順は読んでいない"
FIT = [("N01", "A"), ("N01", "B"), ("N02", "A"), ("N02", "B"), ("N03", "A"), ("N03", "B"), ("N04", "A"), ("N04", "B"),
       ("N06", "A"), ("N06", "B"), ("N08", "B"), ("N09", "B")]
SIDE_JP = {"gate": {"A": "外", "B": "内"}, "exp": {"A": "巧者", "B": "初めて"}}
P_CLIP = 1e-6
P_GRID = (0.02, 0.05, 0.10, 0.20, 0.30, 0.50, 0.70)
TOL = 1e-9
OVERLAP_PERIOD = ("2024-07-01", "2026-06-30")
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


def shifted(p3: np.ndarray, pw: np.ndarray, shift: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """shift ≠ 0 の馬の 3着内率を σ(logit + shift) に、勝つ見込みを同じ割合(p'/p)で動かす。"""
    p3n, pwn = p3.astype(float).copy(), pw.astype(float).copy()
    m = shift != 0
    if m.any():
        p3n[m] = sigmoid(logit(p3[m]) + shift[m])
        pwn[m] = np.where(p3[m] > 0, pw[m] * p3n[m] / np.where(p3[m] > 0, p3[m], 1.0), pw[m])
    return p3n, pwn


def order_of(p3, pw, nums) -> list:
    """vg.pick と同じ規則の並び(3着内率 → 勝つ見込み → 馬番の小さい方)。"""
    return sorted(range(len(p3)), key=lambda i: (-p3[i], -pw[i], nums[i]))


# ---- 読み込み(vg の region_pass の地方の枝の写し) ------------------------------------------------------
def load_nar(vg, ids: set) -> tuple:
    """(frames, preds, pmeta, targets{id: t}, phase299 の counts, 窓)。関数は vg の物を呼ぶ。着順・exp3 は Frame に入るが読まない。"""
    targets = {t["id"]: t for t in vg.load_targets()["targets"] if t["id"] in ids}
    tg = list(targets.values())
    preds, pmeta = vg.load_preds("nar")
    conn, src, base, skip0, window, prep = vg.experience.read_region("nar", "all")
    try:
        tc = dict(conn.execute("SELECT race_id, track_condition FROM races"))
        races = vg.ha.load_races(conn, end=vg.cf.PERIOD["nar"][1])
    finally:
        conn.close()
    races = [r for r in races if r.surface == "ダート" and r.track != "65"]
    vg.ha.market(races, fit_period=vg.le.NAR_FIT)  # Frame を作るのに要る(exp3 は読まない)
    sel, skip_sel = vg.market.select(races, base)
    del races
    gc.collect()
    if skip_sel["出走馬が base と違う"] or skip_sel["base にあり load_races に無い"]:
        raise SystemExit(f"nar: base と load_races の食い違い {dict(skip_sel)}")
    frames = {}
    for kind in sorted({t["kind"] for t in tg}):
        names = {n for t in tg if t["kind"] == kind for n in vg.scope_names(t)}
        if kind == "gate":
            scopes = {s_.name: s_ for s_ in vg.gate.make_scopes("nar", vg.gate.infos_from_base(base, tc), "all")}
            frames[kind] = vg.build_gate_frame(sel, tc, scopes, names, preds)
        else:
            frames[kind] = vg.build_exp_frame("nar", kind, sel, prep, names, preds)
    del sel, prep, tc
    gc.collect()
    src_counts = {k: json.loads(p.read_text(encoding="utf-8")) for k, p in vg.SRC_COUNTS.items()}
    return frames, preds, pmeta, targets, src_counts, window


def side_map(vg, t: dict, fr) -> dict:
    """{race_id: {馬番: 側(0/1)}}: 範囲の数える期間のレースで、側 A・B に入り予想と結べた馬(target_part の rt・side・linked と同じ)。"""
    tname, _ = vg.scope_names(t)
    s, e = vg.period_of(t)
    rt = fr.masks[tname] & (fr.date >= s) & (fr.date <= e) & fr.used
    smap = vg.SIDE_CODE[fr.kind]
    out = {}
    for i in np.flatnonzero(rt):
        d = {}
        for h in fr.horses_of(int(i)):
            sd = smap.get(int(fr.grp[h]), -1)
            if sd >= 0 and np.isfinite(fr.p3[h]) and np.isfinite(fr.pw[h]):
                d[int(fr.num[h])] = sd
        out[fr.rid[i]] = (str(fr.date[i]), d)
    return out


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def r2(x):
    return None if x is None else round(float(x), 2)


def run() -> dict:
    import venue_gap as vg  # noqa: E402
    guard = vg.resource_guard(False)  # DB を読む前(平日 07:30〜21:30・確約の残り 6GB 以上)
    vgd = json.loads(VG_JSON.read_text(encoding="utf-8"))["targets"]
    ids = {i for i, _ in FIT}
    frames, preds, pmeta, targets, src_counts, window = load_nar(vg, ids)
    parts, fits, smaps = {}, [], {}
    for tid in sorted(ids):
        t = targets[tid]
        fr = frames[t["kind"]]
        part, H, _ = vg.target_part(t, fr, preds, src_counts, window)
        parts[tid] = vg._norm(part)
        smaps[tid] = side_map(vg, t, fr)
        rec = vgd[tid]
        if list(part["period"]) != list(rec["period"]):
            raise SystemExit(f"{tid}: 期間が venue_gap.json と違う {part['period']} {rec['period']}")
        for lab, s in (("A", 0), ("B", 1)):
            if (tid, lab) not in FIT:
                continue
            m = H["tgt"] & (H["side"] == s)
            p = np.asarray(H["p3"][m], dtype=float)  # 予想の 3着内率だけを読む(top3・exp3 は読まない)
            n_sm = sum(1 for _, d in smaps[tid].values() for v in d.values() if v == s)
            if len(p) != rec["heads"]["target"][lab] or n_sm != len(p):
                raise SystemExit(f"{tid} {lab}: 頭数が合わない fit {len(p)} / 写し {n_sm} / venue_gap {rec['heads']['target'][lab]}")
            a_pt = rec["a_pt"][lab]
            a = a_pt / 100.0
            b = solve_b(p, a)
            mv = mean_move(p, b)
            act = (sigmoid(logit(p) + b) - p) * 100
            grid = {f"{int(round(q * 100))}%": r2((sigmoid(logit(q) + b) - q) * 100) for q in P_GRID}
            fits.append({"id": tid, "side": lab, "side_jp": SIDE_JP[t["kind"]][lab], "kind": t["kind"],
                         "scope_299": rec["scope_299"], "period": rec["period"], "n": int(len(p)), "a_pt": a_pt,
                         "b": round(b, 6), "odds_ratio": round(float(np.exp(b)), 4),
                         "mean_move_ok": abs(mv - a) < TOL, "mean_move_diff": abs(mv - a),
                         "p_mean": round(float(p.mean()), 4), "p_median": round(float(np.median(p)), 4),
                         "move_at_p_pt": grid,
                         "move_actual_pt": {"min": r2(act.min()), "median": r2(np.median(act)), "max": r2(act.max())}})
    for tid in ids:
        if parts[tid].get("orig_299") is None:
            raise SystemExit(f"{tid}: phase299 との照合が無い")
    vg.orig_guard(parts)
    vg.link_guard(parts)
    if not all(f["mean_move_ok"] for f in fits):
        raise SystemExit("平均の動きが a と合わない物がある")
    B = {(f["id"], f["side"]): f["b"] for f in fits}
    del frames
    gc.collect()

    # 重なり: 園田 820m の外/内 × 園田が初めて(2024-07-01〜2026-06-30)
    o0, o1 = OVERLAP_PERIOD
    first = {(rid, num) for rid, (d, mp) in smaps["N08"].items() for num, s in mp.items() if s == 1 and o0 <= d <= o1}
    gate_in = {(rid, num, s) for rid, (d, mp) in smaps["N01"].items() if o0 <= d <= o1 for num, s in mp.items()}
    overlap = {"period": list(OVERLAP_PERIOD), "key": "(race_id, 馬番)",
               "外 × 初めて": sum(1 for rid, num, s in gate_in if s == 0 and (rid, num) in first),
               "内 × 初めて": sum(1 for rid, num, s in gate_in if s == 1 and (rid, num) in first),
               "外 全頭": sum(1 for *_, s in gate_in if s == 0), "内 全頭": sum(1 for *_, s in gate_in if s == 1)}

    # 食い違いの数(予想の数字だけ)
    def disagree(name: str, layers: list, rids: list) -> dict:
        top1 = top5 = n = 0
        for rid in rids:
            p = preds.get(rid)
            if p is None:
                continue
            pos, p3, pw, nums = p
            sh = np.zeros(len(nums))
            for tid, sides in layers:
                mp = smaps[tid].get(rid)
                if mp is None:
                    continue
                for num, s in mp[1].items():
                    lab = "A" if s == 0 else "B"
                    if lab in sides:
                        sh[pos[num]] += B[(tid, lab)]
            o0_, o1_ = order_of(p3, pw, nums), order_of(*shifted(p3, pw, sh), nums)
            n += 1
            top1 += int(o0_[0] != o1_[0])
            top5 += int(o0_[:TOPK] != o1_[:TOPK])
        return {"scope": name, "races": n, "top1_changed": top1, "top5_order_changed": top5,
                "range_races": len(rids)}

    def rids_of(tid, d0="0000", d1="9999"):
        return [rid for rid, (d, _) in smaps[tid].items() if d0 <= d <= d1]

    dis = [disagree("園田 820m(枠だけ・全期間)", [("N01", "AB")], rids_of("N01")),
           disagree("園田 820m(枠 + 初めて・2024-07〜)", [("N01", "AB"), ("N08", "B")], rids_of("N01", o0, o1)),
           disagree("名古屋 920m", [("N02", "AB")], rids_of("N02")),
           disagree("門別 1200m", [("N03", "AB")], rids_of("N03")),
           disagree("川崎", [("N04", "AB")], rids_of("N04")),
           disagree("姫路", [("N06", "AB")], rids_of("N06")),
           disagree("園田の全距離(初めてだけ)", [("N08", "B")], rids_of("N08")),
           disagree("高知(初めてだけ)", [("N09", "B")], rids_of("N09"))]
    combo_missing = sum(1 for rid in rids_of("N01", o0, o1) if rid not in smaps["N08"])
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    res = {"head_line": HEAD_LINE, "design": DESIGN,
           "source": {"venue_gap_json_sha256": sha(VG_JSON), "nar_model_json_sha256": sha(NAR_MODEL),
                      "iso_from": pmeta.get("iso_from"), "iso_model_same": pmeta.get("iso_model_same"),
                      "pred_period": pmeta.get("period"), "periods": {f["id"]: f["period"] for f in fits},
                      "commit": head, "made_at": datetime.now().isoformat(timespec="seconds"), "guard": vg._norm(guard)},
           "rule": {"form": "p' = σ(logit(clip(p, 1e-6, 1-1e-6)) + b)、mean(p' − p) = a_pt/100 を二分法",
                    "win": "勝つ見込みは p'/p で動かす", "order": "3着内率 → 勝つ見込み → 馬番の小さい方(vg.pick と同じ)",
                    "not_read": "着順(3着内・勝ち)と市場の見込みは読まない"},
           "fits": fits, "overlap": overlap, "disagree": dis,
           "disagree_note": {"combo_races_without_exp_info": combo_missing}}
    return res


def report(res: dict) -> str:
    L = [f"# {res['head_line']}", "",
         f"- 設計: {res['design']}。HEAD {res['source']['commit']}・{res['source']['made_at']}。",
         f"- venue_gap.json sha256 {res['source']['venue_gap_json_sha256'][:12]}・nar_model.json sha256 "
         f"{res['source']['nar_model_json_sha256'][:12]}・表示の補正の版 {res['source']['iso_from']}。", "",
         "## b(オッズ比を一定にずらす量)", "",
         "| id | 場と範囲 | 側 | 頭数 | 量 pt | b | オッズ比 | p=10% の動き | p=30% | p=50% |", "|---|---|---|---|---|---|---|---|---|---|"]
    for f in res["fits"]:
        g = f["move_at_p_pt"]
        L.append(f"| {f['id']} | {f['scope_299']}({f['period'][0]}〜{f['period'][1]}) | {f['side_jp']} | {f['n']:,} | "
                 f"{f['a_pt']:+.2f} | {f['b']:+.4f} | {f['odds_ratio']:.3f} | {g['10%']:+.2f} | {g['30%']:+.2f} | {g['50%']:+.2f} |")
    o = res["overlap"]
    L += ["", f"## 重なり(園田 820m の枠 × 園田が初めて、{o['period'][0]}〜{o['period'][1]})", "",
          f"- 外 × 初めて {o['外 × 初めて']} 頭(外 全頭 {o['外 全頭']:,})・内 × 初めて {o['内 × 初めて']} 頭(内 全頭 {o['内 全頭']:,})。", "",
          "## 食い違いの数(予想の数字だけ。b を当てた後の 3着内率の順)", "",
          "| 範囲 | レース数 | 一番高い馬が替わる | 上位 5 頭の順が替わる |", "|---|---|---|---|"]
    for d in res["disagree"]:
        L.append(f"| {d['scope']} | {d['races']:,} | {d['top1_changed']:,} | {d['top5_order_changed']:,} |")
    return "\n".join(L) + "\n"


def selftest() -> None:
    rng = np.random.default_rng(305)
    p = np.clip(rng.beta(1.2, 3.5, size=3000), 0, 1)
    for a in (0.0327, -0.0377):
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
