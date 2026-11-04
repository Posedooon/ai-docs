"""phase201 見た目の調べ: 発汗・体の形・毛艶(設計 reports/phase201_looks_design.md)。通信なし・重みの取得なし。

  uv run --project tools/paddock_env python scripts/paddock/looks.py run --date 2026-11-01 [--limit 10]
  uv run --project tools/paddock_env python scripts/paddock/looks.py sheet --date 2026-11-01
  uv run python scripts/paddock/looks.py summary --date 2026-11-01    (本体の環境。repro の ICC を使う)

着順・オッズ・払戻・人気は読まない。手元から読むのは馬番・性齢・馬体重と増減・毛色だけ(keiba_jv.db)。
馬の切り抜きは OpenCV の GrabCut を関節の点で種にする。人の枠は段 2 の COCO の重み(features.py と同じ固定)。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

DATA = ROOT / "data" / "paddock"
OUT = DATA / "looks"
LOG = ROOT / "reports" / "phase201_logs"
JV_DB = ROOT / "keiba_jv.db"

N_FRAMES = 8  # 横から写る一番長い続きから等間隔に(前半 4・後半 4)
PERSON_SCORE = 0.7
OVERLAY_Y = 0.78  # 画面の下の字幕(馬名・馬体重・騎手)
LABEL_BOX = (0.36, 0.14)  # 左上の場名と R
SADDLE_U = (0.42, 0.95)  # ゼッケンと鞍の帯
LEG_V = 0.5  # これより下は脚
# u の下・上、v の下・上。泡はトモの下〜後脚の間(股)だけで数える。トモの上は日なたの照り返し、
# 前は色付きゼッケンの白い文字が泡に見える(11/04)。ゼッケンの後ろの縁は u 0.4 前後
LATHER = (0.0, 0.32, 0.22, LEG_V)
GLOSS = (0.02, 0.35, 0.0, 0.3)  # トモの面
MID_U, FLANK_U = (0.5, 0.65), (0.2, 0.5)  # 腿の点が無いときの窓。ふだんは腿の点から決める(shape_windows)
FLANK_Q = 10  # 腹の後ろは一番上がった所(後脚に当たる列は深く出るので自然に外れる)
DEPTH_Q = 30  # 腹の線の深さは浅い方の分位(脚が重なる列を除く)
WHITE_S, WHITE_V, WHITE_REL = 40, 170, 60  # 白い泡: 彩度 ≤ 40・明るさ ≥ 170・毛の中央値 + 60 以上(0〜255)
OPEN_FRAC = 0.012  # 細い光の筋を除く形の大きさ(体の長さに対して)
GC_SIDE = 400  # GrabCut の長い辺(速さのため縮める)
MIN_PX = {"lather": 1500, "gloss": 1500}
SKIP_COATS = {"芦毛", "白毛"}
BODY = ["neck_base", "back_base", "back_middle", "back_end", "tail_base", "body_middle_right", "body_middle_left",
        "belly_bottom", "front_left_thai", "front_right_thai", "back_left_thai", "back_right_thai"]
# GrabCut の「確かに馬」の種は毛の上に置く(背の中ほどの点はゼッケンの白に乗り、白を馬と覚えてしまう。11/04 栗毛で確認)
COAT_SEEDS = [(0.12, 0.12), (0.22, 0.06), (0.32, 0.22)]  # (u, v): トモ・腰・腹の後ろ
MEASURES = ["lather", "gloss_hi", "gloss_peak", "depth_mid", "depth_flank", "tuck"]


# ---- 形と色の計算(numpy だけ。本体の環境のテストで確かめる) ----

def body_frame(tail, neck):
    """尾の付け根 → 首の付け根を u(長さ 1)、腹の側を v にする座標。(原点, u の向き, v の向き, 長さ L)。"""
    import numpy as np

    t, n = np.asarray(tail, float), np.asarray(neck, float)
    d = n - t
    L = float(np.hypot(*d))
    eu = d / L
    ev = np.array([-eu[1], eu[0]])
    if ev[1] < 0:  # 画面の下(腹の側)を正に
        ev = -ev
    return t, eu, ev, L


def uv_grid(shape, origin, eu, ev, L, offset=(0, 0)):
    """切り抜きの画素ごとの (u, v)。offset は切り抜きの左上の、元の画面での位置。"""
    import numpy as np

    h, w = shape
    ys, xs = np.mgrid[0:h, 0:w]
    px, py = xs + offset[0] - origin[0], ys + offset[1] - origin[1]
    return (px * eu[0] + py * eu[1]) / L, (px * ev[0] + py * ev[1]) / L


def visible(shape, offset, frame_wh, persons, L):
    """測りに使ってよい画素: 人の枠(少し広げる)・画面の下の字幕・左上の場名を除く。"""
    import numpy as np

    h, w = shape
    W, H = frame_wh
    ys, xs = np.mgrid[0:h, 0:w]
    gx, gy = xs + offset[0], ys + offset[1]
    keep = (gy < OVERLAY_Y * H) & ~((gx < LABEL_BOX[0] * W) & (gy < LABEL_BOX[1] * H))
    pad = 0.03 * L
    for x0, y0, x1, y1 in persons:
        keep &= ~((gx >= x0 - pad) & (gx <= x1 + pad) & (gy >= y0 - pad) & (gy <= y1 + pad))
    return keep


def box_region(u, v, box):
    u0, u1, v0, v1 = box
    return (u >= u0) & (u <= u1) & (v >= v0) & (v <= v1)


def disk(k: int):
    import numpy as np

    r = (k - 1) / 2
    yy, xx = np.mgrid[0:k, 0:k]
    return (xx - r) ** 2 + (yy - r) ** 2 <= r * r + 0.5


def lather_mask(sat, val, region, L):
    """白い泡の画素: 彩度が低く明るく、その場所の毛の中央値より十分に明るい。細い光の筋は形(開き)で除く。"""
    import numpy as np
    from scipy import ndimage

    if not region.any():
        return np.zeros_like(region)
    med = float(np.median(val[region]))
    white = region & (sat <= WHITE_S) & (val >= max(WHITE_V, med + WHITE_REL))
    k = max(3, int(round(OPEN_FRAC * L)) | 1)
    return ndimage.binary_opening(white, structure=disk(k))


def gloss_vals(val, region):
    """トモの面の光り方: 中央値と白の中間より明るい画素の割合と、(98% 点 − 中央値) / (255 − 中央値)。"""
    import numpy as np

    x = val[region].astype(float)
    if x.size < MIN_PX["gloss"]:
        return None, None
    m = float(np.median(x))
    hi = float(np.mean(x >= m + 0.5 * (255 - m)))
    peak = float((np.percentile(x, 98) - m) / max(255 - m, 1.0))
    return hi, peak


UNDER_STEP, UNDER_FG, UNDER_BG = 0.005, 10, 4  # 腹の線: 下から見て背景 4 点の後に馬が 10 点(0.05)続く所


def underline_depth(mask, vis, origin, eu, ev, L, us, offset=(0, 0)):
    """u ごとに、尾〜首の線から腹の線までの深さ(L が 1)。下(v = 0.8)から上へ見て、背景の後に馬の画素が
    0.05 続けて始まる所を腹の線とする(ゼッケンの白が切り抜きから抜けても、その下で測れる)。脚が重なる列は
    深く出るので、まとめるときに浅い方の分位を使う。腹の線が人の枠・字幕にあるか、線が切り抜きの外に出れば NaN。"""
    import numpy as np

    ts = np.arange(0.8, 0.0, -UNDER_STEP)
    out = np.full(len(us), np.nan)
    h, w = mask.shape
    for i, u0 in enumerate(us):
        xi = np.round(origin[0] + u0 * L * eu[0] + ts * L * ev[0] - offset[0]).astype(int)
        yi = np.round(origin[1] + u0 * L * eu[1] + ts * L * ev[1] - offset[1]).astype(int)
        if (xi < 0).any() or (xi >= w).any() or (yi < 0).any() or (yi >= h).any():
            continue
        m = mask[yi, xi].astype(bool)
        bg = 0
        for j in range(len(m) - UNDER_FG + 1):
            if not m[j]:
                bg += 1
                continue
            if bg >= UNDER_BG and m[j:j + UNDER_FG].all():
                if vis[yi[j], xi[j]]:
                    out[i] = ts[j]
                break
            bg = 0
    return out


def shape_windows(u_stifle: float | None, u_elbow: float | None) -> tuple:
    """中ほど = 前後の腿の点の真ん中 ±0.07、腹の後ろ = 後ろの腿の点から真ん中まで。点が無ければ決まった窓。"""
    if u_stifle is None or u_elbow is None or u_elbow - u_stifle < 0.3:
        return MID_U, FLANK_U
    c = (u_stifle + u_elbow) / 2
    return (c - 0.07, c + 0.07), (u_stifle, c)


def shape_vals(depth, us, mid_win=MID_U, flank_win=FLANK_U):
    """腹の中ほどの深さ(浅い方の分位)と、腹の後ろの一番上がった所の深さ、その比(巻き上がり。小さいほど上がる)。"""
    import numpy as np

    def q(lo, hi, pct):
        x = depth[(us >= lo) & (us <= hi)]
        x = x[np.isfinite(x)]
        return float(np.percentile(x, pct)) if len(x) >= 3 else None

    mid, flank = q(*mid_win, DEPTH_Q), q(*flank_win, FLANK_Q)
    tuck = flank / mid if mid and flank is not None else None
    return mid, flank, tuck


# ---- 動画 → 数値(paddock の環境) ----

def plan_frames(h5: Path):
    """横から写る一番長い続きから等間隔に N_FRAMES コマ。返すのは [(コマ, {点: (x, y)})]。"""
    import numpy as np
    import pandas as pd
    from paddock import features as F

    df = pd.read_hdf(h5)
    df.columns = df.columns.droplevel("scorer")
    df = df.sort_index(axis=1)
    inds, best = F._main_animal(df)

    def pts(fi):
        a = df.xs(inds[best[fi]], axis=1, level="individuals")
        out = {}
        for p in dict.fromkeys(a.columns.get_level_values("bodyparts")):
            x, y, lk = a[(p, "x")].iloc[fi], a[(p, "y")].iloc[fi], a[(p, "likelihood")].iloc[fi]
            if np.isfinite(x) and lk >= F.LIK:
                out[p] = (float(x), float(y))
        return out

    n = len(df)
    span = np.full(n, np.nan)
    ok = np.zeros(n, bool)
    cache = {}
    for fi in np.flatnonzero(best >= 0):
        p = pts(fi)
        if "tail_base" in p and "neck_base" in p:
            span[fi] = abs(p["neck_base"][0] - p["tail_base"][0])
            cache[fi] = p
    if np.isfinite(span).any():
        ok = np.nan_to_num(span) >= 0.7 * np.nanmedian(span)
    a, b = F._longest_run(ok)
    if b - a < N_FRAMES:
        return []
    idx = np.linspace(a, b - 1, N_FRAMES).round().astype(int)
    return [(int(i), cache[int(i)]) for i in idx]


def read_frames(mp4: Path, want: list[int]) -> dict:
    import cv2

    cap = cv2.VideoCapture(str(mp4))
    got, i, need = {}, 0, set(want)
    while need:
        ok, fr = cap.read()
        if not ok:
            break
        if i in need:
            got[i] = fr
            need.discard(i)
        i += 1
    cap.release()
    return got


def horse_mask(img, pts: dict, L: float, persons: list | None = None):
    """関節の点を種にした GrabCut。体の点の凸包は「たぶん馬」、人の枠は「たぶん背景」、トモの毛の上は「確かに馬」。
    返すのは切り抜きの左上 (x0, y0) と、切り抜きの大きさの馬の画素。"""
    import cv2
    import numpy as np

    origin, eu, ev, _ = body_frame(pts["tail_base"], pts["neck_base"])
    H, W = img.shape[:2]
    allp = np.array(list(pts.values()))
    x0, y0 = np.maximum(allp.min(0) - 0.25 * L, 0).astype(int)
    x1, y1 = np.minimum(allp.max(0) + 0.25 * L, [W, H]).astype(int)
    crop = img[y0:y1, x0:x1]
    s = min(1.0, GC_SIDE / max(crop.shape[:2]))
    small = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    m = np.full(small.shape[:2], cv2.GC_PR_BGD, np.uint8)
    m[:2, :] = m[-2:, :] = cv2.GC_BGD
    m[:, :2] = m[:, -2:] = cv2.GC_BGD
    body = [((x - x0) * s, (y - y0) * s) for p, (x, y) in pts.items() if p in BODY]
    if len(body) >= 3:
        cv2.fillConvexPoly(m, cv2.convexHull(np.array(body, np.int32)), cv2.GC_PR_FGD)
    for bx0, by0, bx1, by1 in persons or []:
        m[max(int((by0 - y0) * s), 0):max(int((by1 - y0) * s), 0),
          max(int((bx0 - x0) * s), 0):max(int((bx1 - x0) * s), 0)] = cv2.GC_PR_BGD
    r = max(2, int(0.035 * L * s))
    for su, sv in COAT_SEEDS:
        x, y = origin + L * (su * eu + sv * ev)
        if any(bx0 <= x <= bx1 and by0 <= y <= by1 for bx0, by0, bx1, by1 in persons or []):
            continue
        cv2.circle(m, (int((x - x0) * s), int((y - y0) * s)), r, cv2.GC_FGD, -1)
    if not np.isin(m, (cv2.GC_FGD, cv2.GC_PR_FGD)).any():  # 体の点が少なく、種がみな人の枠の中(11/04 に 1 本で落ちた)
        return (int(x0), int(y0)), np.zeros((y1 - y0, x1 - x0), bool)
    bg, fg = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(small, m, None, bg, fg, 5, cv2.GC_INIT_WITH_MASK)
    mask = np.isin(m, (cv2.GC_FGD, cv2.GC_PR_FGD)).astype(np.uint8)
    mask = cv2.resize(mask, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
    return (int(x0), int(y0)), mask.astype(bool)


def frame_vals(img, pts: dict, persons: list) -> dict:
    """1 コマの数値と、絵に使う中間の物。"""
    import cv2
    import numpy as np

    if "tail_base" not in pts or "neck_base" not in pts:
        return {"fail": "尾か首の点が無い"}
    origin, eu, ev, L = body_frame(pts["tail_base"], pts["neck_base"])
    (x0, y0), mask = horse_mask(img, pts, L, persons)
    crop = img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    sat, val = hsv[..., 1].astype(int), hsv[..., 2].astype(int)
    H, W = img.shape[:2]
    u, v = uv_grid(mask.shape, origin, eu, ev, L, (x0, y0))
    vis = visible(mask.shape, (x0, y0), (W, H), persons, L)
    out = {"L": L}
    lr = mask & vis & box_region(u, v, LATHER)
    lm = lather_mask(sat, val, lr, L) if lr.sum() >= MIN_PX["lather"] else None
    out["lather"] = float(lm.sum() / lr.sum()) if lm is not None else None
    gl = mask & vis & box_region(u, v, GLOSS)
    if lm is not None:
        gl &= ~lm
    out["gloss_hi"], out["gloss_peak"] = gloss_vals(val, gl)
    us = np.round(np.arange(0.1, 0.951, 0.01), 3)
    depth = underline_depth(mask, vis, origin, eu, ev, L, us, (x0, y0))

    def u_of(names):
        xs = [float(np.dot(np.subtract(pts[p], origin), eu) / L) for p in names if p in pts]
        return float(np.mean(xs)) if xs else None

    wins = shape_windows(u_of(["back_left_thai", "back_right_thai"]), u_of(["front_left_thai", "front_right_thai"]))
    out["depth_mid"], out["depth_flank"], out["tuck"] = shape_vals(depth, us, *wins)
    out["px"] = {"lather": int(lr.sum()), "gloss": int(gl.sum())}
    out["_draw"] = {"x0": x0, "y0": y0, "mask": mask, "lather": lm, "gloss": gl,
                    "depth": depth, "us": us, "frame": (origin, eu, ev, L), "val": val}
    return out


def clip_vals(rows: list[dict]) -> dict:
    """8 コマを前半 4・後半 4 と全部の中央値にまとめる。"""
    import numpy as np

    out = {}
    h = len(rows) // 2
    for k in MEASURES:
        for tag, part in (("", rows), ("_h1", rows[:h]), ("_h2", rows[h:])):
            x = [r[k] for r in part if r.get(k) is not None]
            out[k + tag] = round(float(np.median(x)), 4) if x else None
    out["n_frames"] = len(rows)
    out["L_px"] = round(float(np.median([r["L"] for r in rows])), 1)
    out["px"] = {k: int(np.median([r["px"][k] for r in rows])) for k in ("lather", "gloss")}
    return out


def thumb(img, fv: dict, pts: dict) -> tuple:
    """並べた絵に使う切り抜き(そのまま、と印つき)。印: 白い泡の縁は赤、光った点は黄、腹の線は水色。"""
    import cv2
    import numpy as np

    d = fv["_draw"]
    x0, y0, mask = d["x0"], d["y0"], d["mask"]
    crop = img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]].copy()
    mark = crop.copy()
    lm = d["lather"]
    if lm is not None and lm.any():
        cs, _ = cv2.findContours(lm.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(mark, cs, -1, (0, 0, 255), 2)
    g = d["gloss"]
    if g.any():
        m = float(np.median(d["val"][g]))
        hi = g & (d["val"] >= m + 0.5 * (255 - m))
        mark[hi] = (0, 230, 255)
    origin, eu, ev, L = d["frame"]
    for u0, t in zip(d["us"], d["depth"]):
        if np.isfinite(t):
            px = origin + u0 * L * eu + t * L * ev - (x0, y0)
            cv2.circle(mark, (int(px[0]), int(px[1])), 2, (255, 255, 0), -1)
    return crop, mark


def cmd_run(args) -> int:
    import cv2
    import numpy as np
    import torch
    from paddock import features as F
    from paddock import guard

    d = args.date.replace("-", "")
    guard.lower_priority()
    cfg = guard.ops()
    raw_dir, pose_dir = guard.day_dir("raw", d, cfg), guard.day_dir("pose", d, cfg)  # 段 3a の日は D の置き場
    fs = sorted(raw_dir.glob("*.mp4"))
    if args.limit:
        fs = fs[::max(1, len(fs) // args.limit)][:args.limit]  # レースが偏らないように(features.clips と同じ)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, cats = F._coco_model(device)
    (OUT / "thumbs" / d).mkdir(parents=True, exist_ok=True)
    dst = OUT / f"{d}.jsonl"
    done = {json.loads(x)["clip"] for x in dst.read_text(encoding="utf-8").splitlines()} if dst.exists() else set()
    t0 = time.monotonic()
    for f in fs:
        if f.stem in done:
            continue
        row = {"clip": f.stem, "v": 1}
        h5 = next(pose_dir.glob(f"{f.stem}_*fasterrcnn_resnet50_fpn_v2.h5"), None)
        plan = plan_frames(h5) if h5 else []
        if not plan:
            row["fail"] = "関節の続きが短い・無い"
        else:
            frames = read_frames(f, [i for i, _ in plan])
            rows, rep = [], None
            with torch.inference_mode():
                batch = [torch.from_numpy(np.ascontiguousarray(frames[i][:, :, ::-1])).permute(2, 0, 1).float()
                         .div(255).to(device) for i, _ in plan if i in frames]
                dets = model(batch) if batch else []
            for (i, pts), o in zip([p for p in plan if p[0] in frames], dets):
                keep = (o["labels"] == cats.index("person")) & (o["scores"] >= PERSON_SCORE)
                persons = o["boxes"][keep].cpu().numpy().tolist()
                fv = frame_vals(frames[i], pts, persons)
                if "fail" in fv:
                    continue
                rows.append(fv)
                score = fv["_draw"]["gloss"].sum()
                if rep is None or score > rep[0]:
                    rep = (score, i, fv, pts)
            if len(rows) < N_FRAMES // 2:
                row["fail"] = "数値の出たコマが半分未満"
            else:
                row.update(clip_vals(rows))
                _, i, fv, pts = rep
                crop, mark = thumb(frames[i], fv, pts)
                for tag, im in (("plain", crop), ("mark", mark)):  # imwrite は日本語のパスに書けない
                    cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tofile(
                        OUT / "thumbs" / d / f"{f.stem}_{tag}.jpg")
                row["thumb_frame"] = i
        with open(dst, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{f.stem} {row.get('fail', 'ok')} {time.monotonic() - t0:.0f}s", flush=True)
    return 0


# ---- 手元の DB(馬番・性齢・馬体重・毛色だけ)----

def meta(d: str, db: Path = JV_DB) -> dict[str, dict]:
    """clip(年月日 + 場 + R + _馬番)ごとの、発走前の情報だけ。着順・オッズの列は読まない。"""
    iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = ("SELECT r.track_code, r.race_number, e.horse_number, e.horse_id, e.sex_age, e.body_weight, "
             "e.body_weight_diff, h.coat FROM races r JOIN entries e ON e.race_id = r.race_id "
             "LEFT JOIN horses_jv h ON h.horse_id = e.horse_id WHERE r.date = ?")
        out = {}
        for tc, rn, hn, hid, sa, bw, bwd, coat in c.execute(q, (iso,)):
            out[f"{d}{tc}{int(rn):02d}_{int(hn):02d}"] = {"horse_id": hid, "sex_age": sa, "body_weight": bw,
                                                          "body_weight_diff": bwd, "coat": coat}
        return out
    finally:
        c.close()


def load_rows(d: str) -> list[dict]:
    p = OUT / f"{d}.jsonl"
    m = meta(d)
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    for r in rows:
        r.update(m.get(r["clip"], {}))
        r["race_no"] = int(r["clip"][10:12])  # 時刻の代わり(日が高い・傾く)
        if r.get("coat") in SKIP_COATS:  # 芦毛・白毛は白さで泡と見分けられない
            for tag in ("", "_h1", "_h2"):
                r["lather" + tag] = None
    return rows


def race_centered(rows: list[dict], key: str) -> None:
    """同じレースの中央値を引いた値(key_rel)。光の条件(晴れ・曇り・時刻)をそろえるため。"""
    import statistics

    by: dict[str, list] = {}
    for r in rows:
        if r.get(key) is not None:
            by.setdefault(r["clip"][:12], []).append(r)
    for rs in by.values():
        m = statistics.median(r[key] for r in rs)
        for r in rs:
            r[key + "_rel"] = r[key] - m


# ---- 並べた絵(paddock の環境)----

# (数値, 題, 毛色を絞るなら, 小さい側の見出し, 大きい側の見出し)
SHEETS = [("lather", "発汗(トモの下〜後脚の間の白い泡の割合)", None, "泡なし・少ない", "泡が多い"),
          ("tuck", "体の形(腹の後ろの深さ ÷ 中ほどの深さ)", None, "腹の後ろが上がっている(巻き上がり)",
           "腹の線が平ら"),
          ("depth_mid", "体の形(腹の中ほどの深さ ÷ 体の長さ)", None, "腹が浅い", "腹が深い"),
          ("gloss_peak_rel", "毛艶(トモの光り方 − 同じレースの中央値、鹿毛・黒鹿毛・青鹿毛・青毛)",
           {"鹿毛", "黒鹿毛", "青鹿毛", "青毛"}, "光りが弱い", "光りが強い")]


def cmd_sheet(args) -> int:
    from PIL import Image, ImageDraw, ImageFont

    d = args.date.replace("-", "")
    rows = load_rows(d)
    race_centered(rows, "gloss_peak")
    font = ImageFont.truetype(r"C:\Windows\Fonts\meiryo.ttc", 18)
    small = ImageFont.truetype(r"C:\Windows\Fonts\meiryo.ttc", 15)
    tw, th, n = 300, 200, args.n
    for key, title, coats, lo_label, hi_label in SHEETS:
        rs = [r for r in rows if r.get(key) is not None and (coats is None or r.get("coat") in coats)]
        rs.sort(key=lambda r: r[key])
        picks = [(lo_label, rs[:n]), (hi_label, rs[::-1][:n])]
        for tag in ("plain", "mark"):
            sheet = Image.new("RGB", (tw * n, 40 + 2 * (th + 44)), "white")
            dr = ImageDraw.Draw(sheet)
            dr.text((8, 6), f"{title}  {len(rs)} 頭  ({tag})", fill="black", font=font)
            for row_i, (label, part) in enumerate(picks):
                y = 40 + row_i * (th + 44)
                dr.text((8, y), label, fill="black", font=small)
                for j, r in enumerate(part):
                    p = OUT / "thumbs" / d / f"{r['clip']}_{tag}.jpg"
                    if not p.exists():
                        continue
                    im = Image.open(p)
                    w, h = im.size
                    s = min(tw / w, th / h)
                    im = im.resize((int(w * s), int(h * s)))
                    sheet.paste(im, (j * tw, y + 22))
                    rn = int(r["clip"][10:12])
                    trk = {"05": "東京", "08": "京都"}.get(r["clip"][8:10], r["clip"][8:10])
                    dr.text((j * tw + 4, y + 22 + th), f"{trk}{rn}R {int(r['clip'][-2:])}番 {r.get('coat') or ''} "
                            f"{r[key]:.3f}", fill="black", font=small)
            sheet.save(OUT / f"sheet_{d}_{key}_{tag}.jpg", quality=88)
    print(json.dumps({"sheets": len(SHEETS) * 2}, ensure_ascii=False))
    return 0


# ---- 精度と関係(本体の環境)----

def cmd_summary(args) -> int:
    import numpy as np
    from paddock import repro

    d = args.date.replace("-", "")
    rows = load_rows(d)
    rng = np.random.default_rng(201)
    res: dict = {"date": d, "clips": len(rows), "ok": sum("fail" not in r for r in rows),
                 "fail": {}, "note": "記述だけ。着順・オッズ・払戻・人気は読んでいない"}
    for r in rows:
        if "fail" in r:
            res["fail"][r["fail"]] = res["fail"].get(r["fail"], 0) + 1
    res["coats"] = {}
    for r in rows:
        res["coats"][r.get("coat") or "不明"] = res["coats"].get(r.get("coat") or "不明", 0) + 1
    res["measures"] = {}
    for k in MEASURES:
        x = np.array([[r[k + "_h1"], r[k + "_h2"]] for r in rows
                      if r.get(k + "_h1") is not None and r.get(k + "_h2") is not None], float)
        allv = np.array([r[k] for r in rows if r.get(k) is not None], float)
        res["measures"][k] = {
            "n": int(len(allv)), "p10_50_90": [round(float(np.percentile(allv, q)), 4) for q in (10, 50, 90)]
            if len(allv) else None, "zero_frac": round(float(np.mean(allv == 0)), 3) if len(allv) else None,
            "icc_half": round(repro.icc1(x), 3) if len(x) >= 3 else None,
            "icc_half_ci": repro.boot_ci(x, 2000, rng) if len(x) >= 3 else None, "n_pairs": int(len(x))}

    def rel(a: str, b: str, filt=None) -> dict:
        pr = [(r[a], r[b]) for r in rows if r.get(a) is not None and r.get(b) is not None and (filt is None or filt(r))]
        if len(pr) < 10:
            return {"n": len(pr)}
        aa, bb = np.array(pr, float).T
        return {"n": len(pr), "spearman": round(repro.spearman(aa, bb), 3)}

    res["relations"] = {
        "depth_mid~body_weight": rel("depth_mid", "body_weight"),
        "tuck~body_weight": rel("tuck", "body_weight"),
        "depth_mid~body_weight_diff": rel("depth_mid", "body_weight_diff"),
        "tuck~body_weight_diff": rel("tuck", "body_weight_diff"),
        "gloss_hi~gloss_peak": rel("gloss_hi", "gloss_peak"),
        "lather~race_no": rel("lather", "race_no"),
        "gloss_peak~race_no": rel("gloss_peak", "race_no"),
    }
    race_centered(rows, "gloss_peak")

    def by(key: str, group) -> dict:
        g: dict = {}
        for r in rows:
            if r.get(key) is not None and group(r):
                g.setdefault(group(r), []).append(r[key])
        return {k: {"n": len(v), "median": round(float(np.median(v)), 3)} for k, v in sorted(g.items())}

    res["gloss_peak_rel_by_coat"] = by("gloss_peak_rel", lambda r: r.get("coat") or "不明")
    res["gloss_peak_by_race"] = by("gloss_peak", lambda r: r["clip"][:12])
    res["depth_mid_by_age"] = by("depth_mid", lambda r: (r.get("sex_age") or "")[-1:] + "歳" if r.get("sex_age") else None)
    res["depth_mid_by_sex"] = by("depth_mid", lambda r: (r.get("sex_age") or "")[:1] or None)
    res["tuck_by_sex"] = by("tuck", lambda r: (r.get("sex_age") or "")[:1] or None)
    res["lather_pos"] = {"n_pos": sum(1 for r in rows if (r.get("lather") or 0) > 0),
                         "n": sum(1 for r in rows if r.get("lather") is not None),
                         "pos_any_half": sum(1 for r in rows if (r.get("lather_h1") or 0) > 0 or (r.get("lather_h2") or 0) > 0)}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"looks_{d}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--date", required=True)
    p.add_argument("--limit", type=int)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("sheet")
    p.add_argument("--date", required=True)
    p.add_argument("--n", type=int, default=8)
    p.set_defaults(func=cmd_sheet)
    p = sub.add_parser("summary")
    p.add_argument("--date", required=True)
    p.set_defaults(func=cmd_summary)
    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
