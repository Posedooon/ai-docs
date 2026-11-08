"""phase201 段 3a2: 関節の h5 から歩き方の新しい数値を作る(設計 reports/phase201_stage3a2_design.md 2 章)。

  uv run --project tools/paddock_env python scripts/paddock/gait.py run --targets reports/phase201_logs/targets_3a.json
  uv run --project tools/paddock_env python scripts/paddock/gait.py run --date 2026-11-01 --out <file>   (開発用)

計算(step_peaks・gait_values など)は numpy だけで、本体の環境のテストで確かめる。h5 は paddock の環境で読む。
定義の値は config/paddock_stage3a2.json の gait。行ごとにこのファイルの sha256 を書く(repro3a2 が照らす)。
横から写る一番長い続き・体の座標・点の足切りは段 3a(features.clip_features)と同じ。着順・オッズは読まない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import guard  # noqa: E402

THIS = Path(__file__).resolve()
DATA = ROOT / "data" / "paddock"
SPEC = ROOT / "config" / "paddock_stage3a2.json"
OUT = DATA / "features" / "3a2_gait.jsonl"
FEATURES = ("cadence_robust", "step_cv", "step_asym", "trot_frac", "head_jerk", "tail_swish", "stand_frac",
            "neck_angle", "belly_depth")
POINTS = ("nose", "neck_base", "neck_end", "tail_end", "back_middle", "belly_bottom")


def code_sha(p: Path = THIS) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def gait_cfg(spec: Path = SPEC) -> dict:
    return json.loads(spec.read_text(encoding="utf-8"))["gait"]


# ---- 計算(numpy だけ) ----

def step_marks(seg, fps: float, cad: float | None, r_frac: float, prom_frac: float):
    """1 歩の区切り = 両後脚の開きの谷(後脚どうしがすれ違う所)の位置(コマ、小数)。

    谷はとがっていて、丸い山より時刻がぶれにくい(山は少しの揺れで位置が動き、合成の歩で間隔が ±8% ぶれた。11/08)。
    谷どうしは 1 歩(fps ÷ 2 ÷ テンポ)の r_frac 以上離れ、前後半歩の山の低い方より開きの幅(90%−10% 点)の
    prom_frac 以上低い。平らな谷は最初のコマ。位置は谷の両側の直線の交わり(V の当てはめ)でコマの間まで出す。"""
    import numpy as np

    x = np.asarray(seg, float)
    n = len(x)
    if n < 3 or cad is None or not np.isfinite(cad) or cad <= 0 or not np.isfinite(x).all():
        return np.array([], float)
    step = fps / (2.0 * cad)
    r = max(1, int(round(r_frac * step)))
    half = max(1, int(round(0.5 * step)))
    width = float(np.percentile(x, 90) - np.percentile(x, 10))
    if width <= 0:
        return np.array([], float)
    marks: list[int] = []
    for i in range(n):
        lo, hi = max(0, i - r), min(n, i + r + 1)
        if x[i] > x[lo:hi].min() or np.any(x[lo:i] == x[i]):
            continue
        top = min(x[max(0, i - half):i + 1].max(), x[i:min(n, i + half + 1)].max())
        if top - x[i] < prom_frac * width:
            continue
        if marks and i - marks[-1] < r:
            continue
        marks.append(i)
    out = []
    for i in marks:
        off = 0.0
        if 0 < i < n - 1:
            a, b, c = x[i - 1], x[i], x[i + 1]
            d = max(a, c) - b
            if d > 0:
                off = max(-0.5, min(0.5, (a - c) / (2.0 * d)))
        out.append(i + off)
    return np.array(out, float)


def interval_stats(iv, trot_s: float, min_iv: int, min_cad: int) -> dict:
    """歩の間隔(秒)から テンポ(中央値)・むら・左右差・短い間隔の割合。"""
    import numpy as np

    iv = np.asarray(iv, float)
    out = dict.fromkeys(("cadence_robust", "step_cv", "step_asym", "trot_frac"))
    if len(iv) >= max(min_cad, 1):
        out["cadence_robust"] = 1.0 / (2.0 * float(np.median(iv)))
    if len(iv) >= max(min_iv, 2):
        m = float(np.mean(iv))
        out["step_cv"] = float(np.std(iv, ddof=1)) / m
        out["step_asym"] = abs(float(np.mean(iv[0::2])) - float(np.mean(iv[1::2]))) / m
        out["trot_frac"] = float(np.mean(iv < trot_s))
    return out


def nan_median_filter(x, k: int):
    """抜けを含む移動中央値(幅 k)。窓の中で使える点が半分より少ないコマは抜けのまま。"""
    import numpy as np

    x = np.asarray(x, float)
    h = k // 2
    out = np.full(len(x), np.nan)
    for i in range(len(x)):
        w = x[max(0, i - h):i + h + 1]
        w = w[np.isfinite(w)]
        if len(w) >= h + 1:
            out[i] = float(np.median(w))
    return out


def angle_deg(du, dv):
    """体の座標の向き(度)。v は下向きなので、上向きを正にする。"""
    import numpy as np

    return np.degrees(np.arctan2(-np.asarray(dv, float), np.asarray(du, float)))


def angular_speed_p95(theta, fps: float, k: int, min_valid: float) -> float | None:
    """角度(度)をならしてから、コマの間の角速度(度/秒)の 95% 点。"""
    import numpy as np

    th = nan_median_filter(theta, k)
    if len(th) < 3 or float(np.mean(np.isfinite(th))) < min_valid:
        return None
    d = np.diff(th)
    d = (d + 180.0) % 360.0 - 180.0
    sp = np.abs(d[np.isfinite(d)]) * fps
    return float(np.percentile(sp, 95)) if len(sp) >= 3 else None


def spread_9010(x, min_valid: float) -> float | None:
    import numpy as np

    x = np.asarray(x, float)
    if len(x) == 0 or float(np.mean(np.isfinite(x))) < min_valid:
        return None
    v = x[np.isfinite(x)]
    return float(np.percentile(v, 90) - np.percentile(v, 10))


def median_valid(x, min_valid: float) -> float | None:
    import numpy as np

    x = np.asarray(x, float)
    if len(x) == 0 or float(np.mean(np.isfinite(x))) < min_valid:
        return None
    return float(np.median(x[np.isfinite(x)]))


def stand_fraction(seg, fps: float, win_s: float, step_s: float, thr: float) -> float | None:
    """win_s 秒の窓(step_s 秒ずつずらす)で、両後脚の開きの幅(90%−10% 点)が thr 未満の窓の割合。"""
    import numpy as np

    seg = np.asarray(seg, float)
    w, st = int(round(win_s * fps)), max(1, int(round(step_s * fps)))
    if w < 2 or len(seg) < w:
        return None
    flags = []
    for i in range(0, len(seg) - w + 1, st):
        x = seg[i:i + w]
        x = x[np.isfinite(x)]
        if len(x) >= 2:
            flags.append(float(np.percentile(x, 90) - np.percentile(x, 10)) < thr)
    return float(np.mean(flags)) if flags else None


def gait_values(seg, fps: float, cad: float | None, pts: dict, cfg: dict) -> dict:
    """seg は横から写る続きの両後脚の開き(短い抜けは埋めた後)、pts は同じコマの点 → (u, v) の配列。
    全体・前半(_h1)・後半(_h2)の 9 つ。歩の間隔は始まりのコマで前半と後半に振り分ける。"""
    import numpy as np

    seg = np.asarray(seg, float)
    n = len(seg)
    h = n // 2
    peaks = step_marks(seg, fps, cad, cfg["peak_r_frac"], cfg["prom_frac"])
    iv = np.diff(peaks) / fps if len(peaks) >= 2 else np.array([])
    starts = peaks[:-1] if len(peaks) >= 2 else np.array([], float)

    def u(p):
        return np.asarray(pts[p][0], float)

    def v(p):
        return np.asarray(pts[p][1], float)

    with np.errstate(invalid="ignore"):
        head = angle_deg(u("nose") - u("neck_base"), v("nose") - v("neck_base"))
        tail = np.degrees(np.arctan2(v("tail_end"), -u("tail_end")))  # 尾の付け根が原点。真後ろが 0、下向きが正
        neck = angle_deg(u("neck_end") - u("neck_base"), v("neck_end") - v("neck_base"))
        belly = np.hypot(u("belly_bottom") - u("back_middle"), v("belly_bottom") - v("back_middle"))
    mv = cfg["min_valid"]
    out: dict = {"n_steps": int(len(peaks))}
    for tag, (lo, hi) in (("", (0, n)), ("_h1", (0, h)), ("_h2", (h, n))):
        sel = (starts >= lo) & (starts < hi)
        vals = {**interval_stats(iv[sel], cfg["trot_step_s"], cfg["min_iv_half"] if tag else cfg["min_iv"],
                                 cfg["min_iv_cadence"]),
                "head_jerk": angular_speed_p95(head[lo:hi], fps, cfg["smooth_k"], mv),
                "tail_swish": spread_9010(tail[lo:hi], mv),
                "stand_frac": stand_fraction(seg[lo:hi], fps, cfg["stand_win_s"], cfg["stand_step_s"], cfg["stand_range"]),
                "neck_angle": median_valid(neck[lo:hi], mv),
                "belly_depth": median_valid(belly[lo:hi], mv)}
        for k, x in vals.items():
            out[k + tag] = None if x is None or not np.isfinite(x) else round(float(x), 4)
    return out


# ---- h5 → 数値(paddock の環境) ----

def load_run(h5: Path, fps: float) -> dict:
    """段 3a の clip_features と同じ選び方で、横から写る一番長い続きの両後脚の開きと点(体の座標)。"""
    import numpy as np
    import pandas as pd
    from paddock import features as F

    df = pd.read_hdf(h5)
    df.columns = df.columns.droplevel("scorer")
    df = df.sort_index(axis=1)
    inds, best = F._main_animal(df)
    n = len(df)
    if (best >= 0).sum() == 0:
        return {"fail": "馬が見つからない"}

    def part(p):
        xs, ys, ls = (np.full(n, np.nan) for _ in range(3))
        for k, ind in enumerate(inds):
            m = best == k
            if m.any():
                a = df[(ind, p)]
                xs[m], ys[m], ls[m] = a["x"].to_numpy()[m], a["y"].to_numpy()[m], a["likelihood"].to_numpy()[m]
        bad = ~(ls >= F.LIK)
        xs[bad] = ys[bad] = np.nan
        return xs, ys

    with np.errstate(divide="ignore", invalid="ignore"):
        tx, ty = part("tail_base")
        nx, _ = part("neck_base")
        body = nx - tx
        blen = np.abs(body)
        side = blen >= 0.7 * np.nanmedian(blen) if np.isfinite(blen).any() else np.zeros(n, bool)
        dirn = np.sign(body)

        def bx(p):
            x, y = part(p)
            return dirn * (x - tx) / blen, (y - ty) / blen

        hl, _ = bx("back_left_paw")
        hr, _ = bx("back_right_paw")
        hs = F._fill(np.where(side, np.abs(hl - hr), np.nan))
        a, b = F._longest_run(~np.isnan(hs))
        run_s = round((b - a) / fps, 2)
        if (b - a) / fps < F.MIN_RUN_S:
            return {"fail": "横から写る続きのコマが 2 秒未満", "run_s": run_s}
        seg = hs[a:b]
        cad = F._step_freq(seg, fps)
        if cad is None:
            return {"fail": "歩く周期の山が無い", "run_s": run_s}
        pts = {}
        for p in POINTS:
            uu, vv = bx(p)
            pts[p] = (F._fill(np.where(side, uu, np.nan))[a:b], F._fill(np.where(side, vv, np.nan))[a:b])
    return {"seg": seg, "cad": cad, "pts": pts, "run_s": run_s}


def jobs_for(args, ops: dict) -> tuple[list[tuple[str, Path, Path]], Path]:
    from paddock import features as F

    if args.targets:
        jobs = []
        for d, stems in sorted(F.targets_by_date(args.targets).items()):
            jobs += [(s, guard.day_dir("raw", d, ops), guard.day_dir("pose", d, ops)) for s in stems]
        return jobs, Path(args.out) if args.out else OUT
    if not args.out:
        raise SystemExit("--date のときは --out を付ける(開発用。段 3a2 の本番の行と混ぜない)")
    d = args.date.replace("-", "")
    raw, pose = guard.day_dir("raw", d, ops), guard.day_dir("pose", d, ops)
    return [(f.stem, raw, pose) for f in sorted(raw.glob("*.mp4"))], Path(args.out)


def cmd_run(args) -> int:
    from paddock import features as F

    ops = guard.ops()
    guard.lower_priority()
    cfg = gait_cfg()
    sha = code_sha()
    jobs, out = jobs_for(args, ops)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = ({json.loads(x)["clip"] for x in out.read_text(encoding="utf-8").splitlines() if x.strip()}
            if out.exists() else set())
    t0, added = time.monotonic(), 0
    with open(out, "a", encoding="utf-8") as fh:
        for s, raw, pose in jobs:
            if s in done:
                continue
            if added % 50 == 0:
                try:
                    guard.check(ops, window=False)  # STOP・空き・確約(待って止まる)。手元の計算なので時間帯は見ない
                except guard.Stop as e:
                    print(f"止めた: {e}({added} 本済み)", flush=True)
                    return 0
            mp4 = raw / f"{s}.mp4"
            h5 = next(pose.glob(f"{s}_*fasterrcnn_resnet50_fpn_v2.h5"), None)
            row: dict = {"clip": s, "code": sha}
            if h5 is None or not mp4.exists():
                row["fail"] = "関節の位置か動画が無い"
            else:
                fps, _ = F._fps_dur(mp4)
                r = load_run(h5, fps)
                if "fail" in r:
                    row.update(fail=r["fail"], run_s=r.get("run_s"))
                else:
                    row.update(fps=round(fps, 2), run_s=r["run_s"], **gait_values(r["seg"], fps, r["cad"], r["pts"], cfg))
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            added += 1
    print(json.dumps({"added": added, "total": len(done) + added, "sec": round(time.monotonic() - t0)},
                     ensure_ascii=False), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--targets")
    g.add_argument("--date")
    p.add_argument("--out")
    a = ap.parse_args(argv)
    return {"run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
