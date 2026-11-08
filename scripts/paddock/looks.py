"""phase201 見た目の調べ: 発汗・体の形・毛艶(設計 reports/phase201_looks_design.md v1.2)。

  uv run --project tools/paddock_env python scripts/paddock/looks.py pin     切り抜きの重みを取って固定(1 回)
  uv run --project tools/paddock_env python scripts/paddock/looks.py run --date 2026-11-01 [--limit 10]
  uv run --project tools/paddock_env python scripts/paddock/looks.py sheet --date 2026-11-01
  uv run python scripts/paddock/looks.py summary --date 2026-11-01    (本体の環境。repro の ICC を使う)
  ... run --targets reports/phase201_logs/targets_3a.json     段 3a2: 3a の対象を D の置き場から、data/paddock/looks/3a.jsonl
  ... run --date 2026-11-01 --out <file> --no-thumbs           開発用(今の行と比べる)

着順・オッズ・払戻・人気は読まない。手元から読むのは馬番・性齢・馬体重と増減・毛色だけ(keiba_jv.db)。
馬と人の切り抜きは torchvision 公式の Mask R-CNN(重みの取得はユーザーの許可 11/04、sha256 は models.lock.json)。
v1.1(GrabCut)の数値と絵は data/paddock/looks_v1/ と reports/phase201_logs/looks_20261101_v1.json に残してある。
v3(段 3a2、設計 reports/phase201_stage3a2_design.md): v1.2 の測りはそのままに、引き綱の前後(lead_ahead)を足した。
行ごとにこのファイルの sha256(code)を書く。GPU は guard.gpu_lock で 1 つずつ。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

THIS = Path(__file__).resolve()
DATA = ROOT / "data" / "paddock"
OUT = DATA / "looks"
LOG = ROOT / "reports" / "phase201_logs"
JV_DB = ROOT / "keiba_jv.db"
VERSION = 3

N_FRAMES = 16  # 横から写る一番長い続きから等間隔に(前半 8・後半 8。v1.2 で 8 から増やした)
HORSE_SCORE, PERSON_SCORE = 0.5, 0.7
BATCH = 4  # Mask R-CNN に一度に渡すコマ(GPU のメモリ)
EDGE_PX = 3  # 馬の形が画面の左右の端からこれ以内に触れたら、頭かトモが切れているとして使わない
OVERLAY_Y = 0.78  # 画面の下の字幕(馬名・馬体重・騎手)
LABEL_BOX = (0.36, 0.14)  # 左上の場名と R
PERSON_PAD = 0.02  # 人の形を太らせる幅(体の長さに対して)
# 泡と毛艶は馬の縁から EDGE_IN 内側だけ(たてがみの縁・腿の付け根の照りを泡と数えた、11/04)、頭の点から
# HEAD_R 以内は首に入れない(顔の白い流星を泡と数えた、11/04)
EDGE_IN, HEAD_R = 0.03, 0.2
HEAD = ["nose", "upper_jaw", "lower_jaw", "mouth_end_right", "mouth_end_left", "right_eye", "left_eye",
        "right_earbase", "left_earbase", "right_earend", "left_earend"]
LEG_V = 0.5  # これより下は脚
# (u の下・上、v の下・上)。泡は股と首だけで数える。トモの上は日なたの照り返し、前は色付きゼッケンの白い文字が
# 泡に見える(11/04)。ゼッケンの後ろの縁は u 0.4 前後。首は N の前で、頭は u 1.35 より先
LATHER = (0.0, 0.32, 0.22, LEG_V)
NECK = (1.0, 1.35, -0.35, 0.1)
GLOSS = (0.02, 0.35, 0.0, 0.3)  # トモの面
MID_HALF = 0.07  # 腹の中ほどの窓の半分の幅(体の長さに対して)
DEPTH_Q, FLANK_Q = 30, 10  # 腹の線: 中ほどは浅い方の 30% 点(脚の列を除く)、腹の後ろは一番上がった所
TOP_RUN, UNDER_GAP = 0.03, 0.02  # 上の線とみなす馬の続き、腹の下とみなす背景の続き(体の長さに対して)
WHITE_S, WHITE_V, WHITE_REL = 40, 170, 60  # 白い泡: 彩度 ≤ 40・明るさ ≥ 170・毛の中央値 + 60 以上(0〜255)
OPEN_FRAC = 0.012  # 細い光の筋を除く形の大きさ(体の長さに対して)
MIN_PX = {"lather": 1500, "lather_neck": 1500, "gloss": 1500}
SKIP_COATS = {"芦毛", "白毛"}
BODY = ["neck_base", "back_base", "back_middle", "back_end", "tail_base", "body_middle_right", "body_middle_left",
        "belly_bottom", "front_left_thai", "front_right_thai", "back_left_thai", "back_right_thai"]
MEASURES = ["lather", "lather_neck", "gloss_hi", "gloss_peak", "depth_mid", "tuck_rise", "lead_ahead"]


# ---- 形と色の計算(numpy と scipy だけ。本体の環境のテストで確かめる) ----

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


def disk(k: int):
    import numpy as np

    r = (k - 1) / 2
    yy, xx = np.mgrid[0:k, 0:k]
    return (xx - r) ** 2 + (yy - r) ** 2 <= r * r + 0.5


def visible(shape, offset, frame_wh, person, L):
    """測りに使ってよい画素: 人の形(少し太らせる)・画面の下の字幕・左上の場名を除く。person は切り抜きの大きさ。"""
    import numpy as np
    from scipy import ndimage

    h, w = shape
    W, H = frame_wh
    ys, xs = np.mgrid[0:h, 0:w]
    gx, gy = xs + offset[0], ys + offset[1]
    keep = (gy < OVERLAY_Y * H) & ~((gx < LABEL_BOX[0] * W) & (gy < LABEL_BOX[1] * H))
    if person is not None and person.any():
        keep &= ~ndimage.binary_dilation(person, structure=disk(max(3, int(round(PERSON_PAD * L)) | 1)))
    return keep


def box_region(u, v, box):
    u0, u1, v0, v1 = box
    return (u >= u0) & (u <= u1) & (v >= v0) & (v <= v1)


def near_points(shape, points, r):
    """点のどれかから半径 r 以内の画素。"""
    import numpy as np

    yy, xx = np.ogrid[0:shape[0], 0:shape[1]]
    out = np.zeros(shape, bool)
    for x, y in points:
        out |= (xx - x) ** 2 + (yy - y) ** 2 <= r * r
    return out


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


def col_lines(mask, vis, xs, L):
    """列 x ごとの馬の上の線と腹の線(画面の y)。上の線は上から見て馬が TOP_RUN 続く所(鞍を含む)、腹の線は上の線
    から下へ見て背景が UNDER_GAP 続く手前。Mask R-CNN はゼッケンも馬に含めるので上から探せる(下から探すと、
    腹の下に伸びた前脚の蹄や、腹の前に立つ引く人の所を腹と数えた。11/04 の 315 本)。脚の付け根の列は蹄まで続いて
    深く出る(まとめるときに浅い方の分位で外す)。線や腹の下の背景が人・字幕に当たる列は NaN。"""
    import numpy as np

    top, bot = np.full(len(xs), np.nan), np.full(len(xs), np.nan)
    rt, rg = max(2, int(TOP_RUN * L)), max(2, int(UNDER_GAP * L))
    for i, x in enumerate(xs):
        if not 0 <= x < mask.shape[1]:
            continue
        c = mask[:, x].astype(bool)
        run = np.convolve(c.astype(int), np.ones(rt, int), "valid")
        t = np.flatnonzero(run == rt)
        if not len(t) or not vis[t[0], x]:
            continue
        top[i] = t[0]
        gap = np.convolve((~c[t[0]:]).astype(int), np.ones(rg, int), "valid")
        g = np.flatnonzero(gap == rg)
        if not len(g):
            continue
        y = t[0] + g[0] - 1  # 背景の手前の、最後の馬の画素
        if vis[y, x] and vis[y + 1, x]:
            bot[i] = y
    return top, bot


def shape_windows(x_stifle: float | None, x_elbow: float | None, L: float):
    """前後の腿の点(画面の x)から、腹の中ほどの窓(真ん中 ±0.07 L)と腹の後ろの窓(後ろの腿〜真ん中)。
    点が無い・近すぎれば None。"""
    if x_stifle is None or x_elbow is None or abs(x_elbow - x_stifle) < 0.3 * L:
        return None
    c = (x_stifle + x_elbow) / 2
    return (c - MID_HALF * L, c + MID_HALF * L), (min(x_stifle, c), max(x_stifle, c))


def shape_vals(top, bot, xs, wins, L):
    """胴の深さ(中ほどの上の線〜腹の線の浅い方 30% 点 ÷ L)と、巻き上がり((中ほどの腹の線 − 腹の後ろの一番
    上がった所) ÷ 中ほどの胴の高さ。大きいほど腹の後ろが上がる)。首の付け根の点の高さに頼らない。"""
    import numpy as np

    if wins is None:
        return None, None
    (m0, m1), (f0, f1) = wins
    mid, fl = (xs >= m0) & (xs <= m1), (xs >= f0) & (xs <= f1)
    h = (bot - top)[mid]
    h = h[np.isfinite(h)]
    bm, bf = bot[mid][np.isfinite(bot[mid])], bot[fl][np.isfinite(bot[fl])]
    if len(h) < 3 or len(bm) < 3:
        return None, None
    hm = float(np.percentile(h, DEPTH_Q))
    if hm <= 0:
        return None, None
    if len(bf) < 3:
        return hm / L, None
    return hm / L, (float(np.percentile(bm, DEPTH_Q)) - float(np.percentile(bf, FLANK_Q))) / hm


def pick_masks(labels, scores, masks, cats, pts):
    """1 コマの Mask R-CNN の出力(numpy)から、体の点が一番多く入る馬の形と、人の形をまとめた 1 枚。
    馬の形に体の点が 3 つ未満なら (None, None)。"""
    import numpy as np

    body = [pts[p] for p in BODY if p in pts]
    best, best_key, person = None, (0, 0), None
    for lb, sc, m in zip(labels, scores, masks):
        if lb == cats.index("horse") and sc >= HORSE_SCORE:
            h, w = m.shape
            n = sum(1 for x, y in body if 0 <= int(y) < h and 0 <= int(x) < w and m[int(y), int(x)])
            if (n, int(m.sum())) > best_key:
                best, best_key = m, (n, int(m.sum()))
        elif lb == cats.index("person") and sc >= PERSON_SCORE:
            person = m.copy() if person is None else person | m
    if best is None or best_key[0] < 3:
        return None, None
    return best, person if person is not None else np.zeros_like(best)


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


def _mask_weights():
    from torchvision.models.detection import MaskRCNN_ResNet50_FPN_V2_Weights

    w = MaskRCNN_ResNet50_FPN_V2_Weights.COCO_V1
    return w, DATA / "torch" / Path(w.url).name


def cmd_pin(_args) -> int:
    """切り抜きの重み(torchvision 公式の Mask R-CNN)を取り、URL の頭の hash で照らし、安全な型だけで開けるかを
    確かめて sha256 を固定する(ユーザーの許可 11/04)。固定済みの物は照らすだけ(上書きしない)。"""
    import torch
    from paddock import features as F

    w, p = _mask_weights()
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        torch.hub.download_url_to_file(w.url, str(p), hash_prefix=p.stem.rsplit("-", 1)[-1])
    torch.load(p, map_location="cpu", weights_only=True)  # 安全な型だけで開けなければここで落ちる
    sha = F._sha256(p)
    lock = json.loads(F.LOCK.read_text(encoding="utf-8"))
    key = "coco_mask:" + p.name
    if key in lock["files"] and lock["files"][key] != sha:
        raise SystemExit(f"{p.name} の sha256 が固定と違う")
    lock["files"][key] = sha
    lock["coco_mask_url"] = w.url
    F.LOCK.write_text(json.dumps(lock, indent=1), encoding="utf-8")
    print(key, sha, round(p.stat().st_size / 1e6, 1), "MB", flush=True)
    return 0


def _mask_model(device):
    import torch
    from torchvision.models.detection import maskrcnn_resnet50_fpn_v2
    from paddock import features as F

    w, p = _mask_weights()
    lock = json.loads(F.LOCK.read_text(encoding="utf-8"))
    if not p.exists() or F._sha256(p) != lock["files"].get("coco_mask:" + p.name):
        raise SystemExit(f"{p.name} が無いか sha256 が固定と違う(looks.py pin)")
    m = maskrcnn_resnet50_fpn_v2(weights=None, weights_backbone=None, num_classes=len(w.meta["categories"]),
                                 box_score_thresh=HORSE_SCORE)  # 低い検出の形まで作らない(GPU のメモリ)
    m.load_state_dict(torch.load(p, map_location="cpu", weights_only=True))
    return m.eval().to(device), list(w.meta["categories"])


def frame_vals(img, pts: dict, horse, person) -> dict:
    """1 コマの数値と、絵に使う中間の物。horse・person は画面の大きさの形。"""
    import cv2
    import numpy as np
    from scipy import ndimage

    if "tail_base" not in pts or "neck_base" not in pts:
        return {"fail": "尾か首の点が無い"}
    H, W = img.shape[:2]
    if horse[:, :EDGE_PX].any() or horse[:, -EDGE_PX:].any():
        return {"fail": "馬が画面の端で切れている"}
    origin, eu, ev, L = body_frame(pts["tail_base"], pts["neck_base"])
    ys, xs_ = np.nonzero(horse)
    pad = int(0.05 * L)
    x0, y0 = max(int(xs_.min()) - pad, 0), max(int(ys.min()) - pad, 0)
    x1, y1 = min(int(xs_.max()) + pad + 1, W), min(int(ys.max()) + pad + 1, H)
    mask, pm, crop = horse[y0:y1, x0:x1], person[y0:y1, x0:x1], img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    sat, val = hsv[..., 1].astype(int), hsv[..., 2].astype(int)
    u, v = uv_grid(mask.shape, origin, eu, ev, L, (x0, y0))
    vis = visible(mask.shape, (x0, y0), (W, H), pm, L)
    inner = ndimage.binary_erosion(mask, structure=disk(max(3, int(round(EDGE_IN * L)) | 1))) & vis
    head = near_points(mask.shape, [(pts[p][0] - x0, pts[p][1] - y0) for p in HEAD if p in pts], HEAD_R * L)
    out, lm, px = {"L": L}, {}, {}
    for key, box in (("lather", LATHER), ("lather_neck", NECK)):
        r = inner & ~head & box_region(u, v, box)
        px[key] = int(r.sum())
        lm[key] = lather_mask(sat, val, r, L) if px[key] >= MIN_PX[key] else None
        out[key] = float(lm[key].sum() / px[key]) if lm[key] is not None else None
    gl = inner & box_region(u, v, GLOSS)
    if lm["lather"] is not None:
        gl &= ~lm["lather"]
    px["gloss"] = int(gl.sum())
    out["gloss_hi"], out["gloss_peak"] = gloss_vals(val, gl)

    def x_of(names):
        x = [pts[p][0] - x0 for p in names if p in pts]
        return float(np.mean(x)) if x else None

    wins = shape_windows(x_of(["back_left_thai", "back_right_thai"]), x_of(["front_left_thai", "front_right_thai"]), L)
    cols = np.arange(0, mask.shape[1], max(1, int(0.01 * L)))
    top, bot = col_lines(mask, vis, cols, L)
    out["depth_mid"], out["tuck_rise"] = shape_vals(top, bot, cols, wins, L)
    out["px"] = px
    out["_draw"] = {"x0": x0, "y0": y0, "mask": mask, "lather": lm, "gloss": gl, "val": val,
                    "cols": cols, "top": top, "bot": bot, "wins": wins}
    return out


def lead_offset(boxes, labels, scores, cats, horse, pts: dict) -> float | None:
    """引き綱の前後(人2): 段 2 の規則(features.near_people)で選んだ引く人のうち鼻に一番近い 1 人に対する、
    鼻の横の位置 − 人の枠の真ん中。進む向き(尾の付け根 → 首の付け根)が正、体の長さ(横)= 1。"""
    import numpy as np
    from paddock import features as F

    if horse is None or not horse.any() or not all(p in pts for p in ("nose", "tail_base", "neck_base")):
        return None
    tail_x, neck_x = pts["tail_base"][0], pts["neck_base"][0]
    length = abs(neck_x - tail_x)
    if length <= 0:
        return None
    ys, xs = np.nonzero(horse)
    hb = np.array([[xs.min(), ys.min(), xs.max(), ys.max()]], float)
    is_p = labels == cats.index("person")
    pb = np.asarray(boxes, float)[is_p]
    b = np.vstack([hb, pb]) if len(pb) else hb
    lb = np.array([cats.index("horse")] + [cats.index("person")] * len(pb))
    sc = np.concatenate([[1.0], np.asarray(scores, float)[is_p]])
    head_left = neck_x < tail_x
    _, near = F.near_people(b, lb, sc, cats, head_left)
    if not near:
        return None
    nose_x = pts["nose"][0]
    c = min(((p[0] + p[2]) / 2 for p in near), key=lambda x: abs(x - nose_x))
    return float((-1.0 if head_left else 1.0) * (nose_x - c) / length)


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
    out["px"] = {k: int(np.median([r["px"][k] for r in rows])) for k in ("lather", "lather_neck", "gloss")}
    return out


def thumb(img, fv: dict) -> tuple:
    """並べた絵に使う切り抜き(そのまま、と印つき)。印: 切り抜きの縁は緑、白い泡の縁は赤、光った点は黄、
    上の線と腹の線は水色(窓の中だけ)。"""
    import cv2
    import numpy as np

    d = fv["_draw"]
    x0, y0, mask = d["x0"], d["y0"], d["mask"]
    crop = img[y0:y0 + mask.shape[0], x0:x0 + mask.shape[1]].copy()
    mark = crop.copy()
    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(mark, cs, -1, (0, 200, 0), 1)
    for lm in d["lather"].values():
        if lm is not None and lm.any():
            cs, _ = cv2.findContours(lm.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(mark, cs, -1, (0, 0, 255), 2)
    g = d["gloss"]
    if g.any():
        m = float(np.median(d["val"][g]))
        mark[g & (d["val"] >= m + 0.5 * (255 - m))] = (0, 230, 255)
    if d["wins"] is not None:
        lo, hi = min(d["wins"][0][0], d["wins"][1][0]), max(d["wins"][0][1], d["wins"][1][1])
        for x, t, b in zip(d["cols"], d["top"], d["bot"]):
            if lo <= x <= hi:
                for y in (t, b):
                    if np.isfinite(y):
                        cv2.circle(mark, (int(x), int(y)), 2, (255, 255, 0), -1)
    return crop, mark


def clip_row(f: Path, pose_dir: Path, model, cats, device, thumbs: Path | None, sha: str) -> dict:
    """1 本の動画の見た目と引き綱の前後(全体・前半・後半)。"""
    import cv2
    import numpy as np
    import torch

    row = {"clip": f.stem, "v": VERSION, "code": sha}
    if not f.exists():
        row["fail"] = "動画が無い"
        return row
    h5 = next(pose_dir.glob(f"{f.stem}_*fasterrcnn_resnet50_fpn_v2.h5"), None)
    plan = plan_frames(h5) if h5 else []
    frames = read_frames(f, [i for i, _ in plan]) if plan else {}
    plan = [p for p in plan if p[0] in frames]
    rows, rep, fails = [], None, {}
    for k in range(0, len(plan), BATCH):
        part = plan[k:k + BATCH]
        with torch.inference_mode():
            outs = model([torch.from_numpy(np.ascontiguousarray(frames[i][:, :, ::-1])).permute(2, 0, 1).float()
                          .div(255).to(device) for i, _ in part])
        for (i, pts), o in zip(part, outs):
            labels, scores = o["labels"].cpu().numpy(), o["scores"].cpu().numpy()
            horse, person = pick_masks(labels, scores, (o["masks"][:, 0] > 0.5).cpu().numpy(), cats, pts)
            fv = frame_vals(frames[i], pts, horse, person) if horse is not None else {"fail": "馬の形が無い"}
            if "fail" in fv:
                fails[fv["fail"]] = fails.get(fv["fail"], 0) + 1
                continue
            fv["lead_ahead"] = lead_offset(o["boxes"].cpu().numpy(), labels, scores, cats, horse, pts)
            rows.append(fv)
            if rep is None or fv["px"]["gloss"] > rep[0]:
                rep = (fv["px"]["gloss"], i, fv)
    if not plan:
        row["fail"] = "関節の続きが短い・無い"
    elif len(rows) < N_FRAMES // 2:
        row["fail"] = "数値の出たコマが半分未満"
    else:
        row.update(clip_vals(rows))
        if thumbs is not None:
            _, i, fv = rep
            thumbs.mkdir(parents=True, exist_ok=True)
            for tag, im in zip(("plain", "mark"), thumb(frames[i], fv)):  # imwrite は日本語のパスに書けない
                cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tofile(thumbs / f"{f.stem}_{tag}.jpg")
            row["thumb_frame"] = i
    if fails:
        row["frame_fails"] = fails
    return row


def cmd_run(args) -> int:
    import torch
    from paddock import features as F
    from paddock import guard

    guard.lower_priority()
    cfg = guard.ops()
    if args.targets:  # 段 3a2: 3a の対象(日ごとの D の置き場)
        jobs = []
        for d, stems in sorted(F.targets_by_date(args.targets).items()):
            raw_dir, pose_dir = guard.day_dir("raw", d, cfg), guard.day_dir("pose", d, cfg)
            jobs += [(raw_dir / f"{s}.mp4", pose_dir, d) for s in stems]
        dst = Path(args.out) if args.out else OUT / "3a.jsonl"
    else:
        d = args.date.replace("-", "")
        raw_dir, pose_dir = guard.day_dir("raw", d, cfg), guard.day_dir("pose", d, cfg)  # 段 3a の日は D の置き場
        fs = sorted(raw_dir.glob("*.mp4"))
        if args.limit:
            fs = fs[::max(1, len(fs) // args.limit)][:args.limit]  # レースが偏らないように(features.clips と同じ)
        jobs = [(f, pose_dir, d) for f in fs]
        dst = Path(args.out) if args.out else OUT / f"{d}.jsonl"
    dst.parent.mkdir(parents=True, exist_ok=True)
    done = ({json.loads(x)["clip"] for x in dst.read_text(encoding="utf-8").splitlines() if x.strip()}
            if dst.exists() else set())
    todo = [j for j in jobs if j[0].stem not in done]
    if not todo:
        print("見た目を出す動画は無い", flush=True)
        return 0
    sha = hashlib.sha256(THIS.read_bytes()).hexdigest()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    t0 = time.monotonic()
    try:
        with guard.gpu_lock():
            model, cats = _mask_model(device)
            for n, (f, pose_dir, d) in enumerate(todo):
                if n % 20 == 0:
                    guard.check(cfg, window=False)  # STOP・空き・確約(待って止まる)。手元の計算なので時間帯は見ない
                thumbs = None if args.no_thumbs else OUT / "thumbs" / d
                row = clip_row(f, pose_dir, model, cats, device, thumbs, sha)
                with open(dst, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                print(f"{f.stem} {row.get('fail', 'ok')} {n + 1}/{len(todo)} {time.monotonic() - t0:.0f}s", flush=True)
    except guard.Stop as e:
        print(f"止めた: {e}", flush=True)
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
            for k in ("lather", "lather_neck"):
                for tag in ("", "_h1", "_h2"):
                    r[k + tag] = None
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
SHEETS = [("lather", "発汗(股: トモの下〜後脚の間の白い泡の割合)", None, "泡なし・少ない", "泡が多い"),
          ("lather_neck", "発汗(首の白い泡の割合)", None, "泡なし・少ない", "泡が多い"),
          ("tuck_rise", "体の形(腹の後ろの上がり方 ÷ 胴の高さ)", None, "腹の線が平ら",
           "腹の後ろが上がっている(巻き上がり)"),
          ("depth_mid", "体の形(胴の深さ: 鞍の上〜腹の線 ÷ 体の長さ)", None, "胴が浅い", "胴が深い"),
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
    res: dict = {"date": d, "version": VERSION, "clips": len(rows), "ok": sum("fail" not in r for r in rows),
                 "fail": {}, "frame_fails": {}, "note": "記述だけ。着順・オッズ・払戻・人気は読んでいない"}
    for r in rows:
        if "fail" in r:
            res["fail"][r["fail"]] = res["fail"].get(r["fail"], 0) + 1
        for k, n in r.get("frame_fails", {}).items():
            res["frame_fails"][k] = res["frame_fails"].get(k, 0) + n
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

    def rel(a: str, b: str) -> dict:
        pr = [(r[a], r[b]) for r in rows if r.get(a) is not None and r.get(b) is not None]
        if len(pr) < 10:
            return {"n": len(pr)}
        aa, bb = np.array(pr, float).T
        return {"n": len(pr), "spearman": round(repro.spearman(aa, bb), 3)}

    res["relations"] = {
        "depth_mid~body_weight": rel("depth_mid", "body_weight"),
        "tuck_rise~body_weight": rel("tuck_rise", "body_weight"),
        "depth_mid~body_weight_diff": rel("depth_mid", "body_weight_diff"),
        "tuck_rise~body_weight_diff": rel("tuck_rise", "body_weight_diff"),
        "depth_mid~tuck_rise": rel("depth_mid", "tuck_rise"),
        "gloss_hi~gloss_peak": rel("gloss_hi", "gloss_peak"),
        "lather~lather_neck": rel("lather", "lather_neck"),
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
    res["tuck_rise_by_age"] = by("tuck_rise", lambda r: (r.get("sex_age") or "")[-1:] + "歳" if r.get("sex_age") else None)
    res["tuck_rise_by_sex"] = by("tuck_rise", lambda r: (r.get("sex_age") or "")[:1] or None)
    res["lather_pos"] = {k: {"n_pos": sum(1 for r in rows if (r.get(k) or 0) > 0),
                             "n": sum(1 for r in rows if r.get(k) is not None)} for k in ("lather", "lather_neck")}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"looks_{d}_v{VERSION}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pin").set_defaults(func=cmd_pin)
    p = sub.add_parser("run")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--date")
    g.add_argument("--targets")
    p.add_argument("--limit", type=int)
    p.add_argument("--out")
    p.add_argument("--no-thumbs", action="store_true")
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
