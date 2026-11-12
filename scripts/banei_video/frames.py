"""phase269 一歩目: 取った過去映像からコマを切り出して目で見る・短い区間だけ関節の絵を作る(設計 4 章)。通信はしない。

tools/paddock_env で動かす(opencv・DeepLabCut はそちらにある):
  uv run --project tools/paddock_env python scripts/banei_video/frames.py sheet --file D:/keiba_banei/video/20251019_obihiro_01_2000k.ts
      1 秒ごとのコマを 5×4 の一覧(1 枚 20 秒、時刻つき)にして D:/keiba_banei/video/look/ に置く
  ... frames.py still --file ... --start 95 --dur 6 --every 0.5     その区間の元の大きさのコマ
  ... frames.py pose --file ... --start 95                            その 1 秒(約 30 コマ)だけ関節の絵(CPU。平日の昼に)

v1.1(設計 4 章、枠は COCO・関節は枠ごとに SuperAnimal。どれも CPU・優先度を下げる・1 本ずつ続きから):
  ... frames.py segment --file ...     1 秒ごとの上下 2 分割の有無と H(坂を正面から映す場面の始まり)
  ... frames.py track --file ...       区間の寄りの画面で COCO の馬の枠 → 二重の整理 → 追跡 → 追跡ごとの切り出し動画と馬番を読む切り出し
  ... frames.py measure --file ...     追跡ごとに SuperAnimal → 角度 3 つ → reports/phase269_logs/v11_<名前>.json(数だけ)
  ... frames.py sheet-ids --file ...   馬番を読む一覧(1 追跡 2 枚)
動かす時刻は 09:00〜20:30(--allow-night はユーザーの了承でパドックを止めた夜だけ)。パドックが GPU を使っている間・
確約の余裕が 3GB 未満のときは始めない・途中でも止まる。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOOK = Path(r"D:\keiba_banei\video\look")
LOGS = ROOT / "reports" / "phase269_logs"
SEGMENTS = LOGS / "climb_segments.json"  # 登りを横から映す区間(目で決めて track の前にコミット。設計 4 章 段 1b のやり直し)
SLOPE_SAMPLE = 40
SLOPE_SEED = 269
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pose_math as pm  # noqa: E402

MIN_COMMIT_GB = 3.0
HOURS = ("09:00", "20:30")
SPLIT_BAND = (200, 260)  # 上下 2 分割の境の線を探す行(1280×720)
SPLIT_FRAC = 0.9
CUT_DIFF = 40.0  # 縮めた白黒の画面の平均の差がこれを越えたらカメラの切り替えとみなして追跡を切る
CROP_SIZE = (512, 256)  # 追跡ごとの切り出し動画の大きさ(横 × 縦)。枠を 1.2 倍に広げて縦横比を保って収める
DET_STEP_FPS = 10


def _cap(f: Path):
    import cv2

    cap = cv2.VideoCapture(str(f))
    if not cap.isOpened():
        raise SystemExit(f"{f} を開けない")
    fps = cap.get(cv2.CAP_PROP_FPS) or 29.97
    return cap, fps


def _grab(cap, fps: float, t: float):
    import cv2

    cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(t * fps)))
    ok, img = cap.read()
    return img if ok else None


def cmd_sheet(a) -> int:
    import cv2
    import numpy as np

    f = Path(a.file)
    cap, fps = _cap(f)
    dur = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
    out = LOOK / f.stem
    out.mkdir(parents=True, exist_ok=True)
    w, h, cols, rows = 256, 144, 5, 4
    n = 0
    t = 0.0
    while t < dur:
        tiles = []
        for k in range(cols * rows):
            img = _grab(cap, fps, t + k)
            tile = np.zeros((h, w, 3), np.uint8) if img is None else cv2.resize(img, (w, h))
            cv2.putText(tile, f"{int(t + k)}s", (4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
            tiles.append(tile)
        grid = np.vstack([np.hstack(tiles[r * cols:(r + 1) * cols]) for r in range(rows)])
        cv2.imwrite(str(out / f"sheet_{int(t):03d}.jpg"), grid, [cv2.IMWRITE_JPEG_QUALITY, 80])
        n += 1
        t += cols * rows
    print(f"{n} 枚 {out}(長さ {dur:.0f} 秒・{fps:.2f} fps)")
    return 0


def cmd_still(a) -> int:
    import cv2

    f = Path(a.file)
    cap, fps = _cap(f)
    out = LOOK / f.stem / "still"
    out.mkdir(parents=True, exist_ok=True)
    t, n = a.start, 0
    while t < a.start + a.dur:
        img = _grab(cap, fps, t)
        if img is not None:
            cv2.imwrite(str(out / f"t{t:06.1f}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            n += 1
        t += a.every
    print(f"{n} 枚 {out}")
    return 0


def _cut(f: Path, start: float, dur: float, dst: Path, top: int = 0) -> Path:
    """start から dur 秒を切り出す。top > 0 なら上から top px を落とす(上下 2 分割の上の全景を除き、寄りだけにする)。"""
    import cv2

    cap, fps = _cap(f)
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(start * fps)))
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    vw = cv2.VideoWriter(str(dst), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h - top))
    for _ in range(int(round(dur * fps))):
        ok, img = cap.read()
        if not ok:
            break
        vw.write(img[top:])
    vw.release()
    return dst


def cmd_pose(a) -> int:
    # 計算は CPU(device="cpu")。GPU を隠すと GPU で保存された重みが読めない(11/12 に確かめた)ので隠さない
    os.environ["HF_HUB_OFFLINE"] = "1"  # 重みは手元の写し(パドックと同じ版・sha256)だけ。取りに行かない・環境を変えない
    sys.path.insert(0, str(ROOT / "scripts"))
    from paddock import guard
    from paddock.features import checkpoints  # 重みの sha256 の照らしごと使う

    guard.lower_priority()
    import deeplabcut

    f = Path(a.file)
    tag = "" if a.bbox_threshold is None else f"_t{a.bbox_threshold:g}"
    out = LOOK / f.stem / f"pose_{int(a.start):03d}{tag}"
    out.mkdir(parents=True, exist_ok=True)
    clip = _cut(f, a.start, a.dur, out / "clip.mp4", top=a.top)
    pose_ckpt, det_ckpt = checkpoints()
    extra = {} if a.bbox_threshold is None else {"bbox_threshold": a.bbox_threshold}
    deeplabcut.video_inference_superanimal(
        [str(clip)], "superanimal_quadruped", model_name="hrnet_w32",
        detector_name="fasterrcnn_resnet50_fpn_v2", dest_folder=str(out), max_individuals=10,
        customized_pose_checkpoint=str(pose_ckpt), customized_detector_checkpoint=str(det_ckpt),
        batch_size=4, detector_batch_size=2, create_labeled_video=True, plot_bboxes=True, device="cpu", **extra,
    )
    print(f"関節の絵 {out}")
    return 0


DETECT_SCORES = (0.3, 0.5, 0.7)


def cmd_detect(a) -> int:
    """一般の物体認識(COCO、パドックの人の数えと同じ固定の重み)で、寄りの部分の「馬」を何頭見つけるかを数える。CPU。"""
    import cv2
    import torch

    sys.path.insert(0, str(ROOT / "scripts"))
    from paddock import guard
    from paddock.features import _coco_model

    guard.lower_priority()
    f = Path(a.file)
    cap, fps = _cap(f)
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(a.start * fps)))
    model, cats = _coco_model("cpu")
    horse = cats.index("horse")
    out = LOOK / f.stem / f"detect_{int(a.start):03d}"
    out.mkdir(parents=True, exist_ok=True)
    counts = {s: [] for s in DETECT_SCORES}
    n = int(round(a.dur * fps))
    for k in range(n):
        ok, img = cap.read()
        if not ok:
            break
        if k % a.step:
            continue
        crop = img[a.top:]
        t = torch.from_numpy(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)).permute(2, 0, 1).float() / 255
        with torch.no_grad():
            r = model([t])[0]
        sel = r["labels"] == horse
        sc, bx = r["scores"][sel], r["boxes"][sel]
        for s in DETECT_SCORES:
            counts[s].append(int((sc >= s).sum()))
        if k == 0:
            for b, s in zip(bx.tolist(), sc.tolist()):
                if s >= min(DETECT_SCORES):
                    x0, y0, x1, y1 = map(int, b)
                    cv2.rectangle(crop, (x0, y0), (x1, y1), (0, 0, 255), 2)
                    cv2.putText(crop, f"{s:.2f}", (x0, max(15, y0 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
            cv2.imwrite(str(out / "boxes_00.jpg"), crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    import statistics

    print({f"score>={s}": {"min": min(v), "median": statistics.median(v), "max": max(v), "frames": len(v)}
           for s, v in counts.items() if v}, out)
    return 0


# ---- v1.1 ----

class Halt(Exception):
    """資源・時刻の見張りで止める(続きから再開できる)。"""


def _guard(allow_night: bool) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from paddock import guard

    now = datetime.now().strftime("%H:%M")
    if not allow_night and not (HOURS[0] <= now < HOURS[1]):
        raise Halt(f"{now} は動かす時刻(09:00〜20:30)の外")
    lock = ROOT / "data" / "paddock" / "gpu.lock"
    if lock.exists():
        try:
            pid = int(lock.read_text(encoding="utf-8").split()[0])
        except (ValueError, IndexError, OSError):
            pid = None
        if pid is not None and guard.pid_alive(pid):
            raise Halt(f"パドックの処理が GPU を使っている(pid {pid})")
    free = guard.commit_free_gb()
    if free < MIN_COMMIT_GB:
        raise Halt(f"確約の余裕 {free:.1f}GB < {MIN_COMMIT_GB}GB")


def _v11_dir(f: Path) -> Path:
    d = LOOK / f.stem / "v11"
    d.mkdir(parents=True, exist_ok=True)
    return d


def split_present(img) -> bool:
    """上下 2 分割の境の線(同じ色の帯が横幅の 9 割以上)があるか。"""
    import cv2
    import numpy as np

    hsv = cv2.cvtColor(img[SPLIT_BAND[0]:SPLIT_BAND[1]], cv2.COLOR_BGR2HSV)
    for row in hsv:
        vivid = (row[:, 1] > 80) & (row[:, 2] > 80)
        if vivid.mean() < SPLIT_FRAC:
            continue
        h = row[vivid, 0].astype(int)
        med = int(np.median(h))
        d = np.minimum(np.abs(h - med), 180 - np.abs(h - med))
        if (d < 10).mean() * vivid.mean() >= SPLIT_FRAC:
            return True
    return False


def segment(f: Path) -> dict:
    import cv2

    out = _v11_dir(f) / "segment.json"
    if out.exists():
        return json.loads(out.read_text(encoding="utf-8"))
    cap, fps = _cap(f)
    dur = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps)
    split = []
    for i in range(dur):
        img = _grab(cap, fps, i + 0.5)
        split.append(bool(img is not None and split_present(img)))
    h = pm.find_h(split)
    res = {"file": f.name, "fps": fps, "dur": dur, "split": split, "h": h,
           "window": None if h is None else [max(0, h + pm.WINDOW[0]), min(dur, h + pm.WINDOW[1])]}
    out.write_text(json.dumps(res), encoding="utf-8")
    return res


def cmd_segment(a) -> int:
    s = segment(Path(a.file))
    print(json.dumps({k: s[k] for k in ("file", "dur", "h", "window")}, ensure_ascii=False))
    return 0


def _expand(b, w: int, h: int, k: float = 1.2) -> list[int]:
    cx, cy, bw, bh = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, (b[2] - b[0]) * k, (b[3] - b[1]) * k
    return [max(0, int(cx - bw / 2)), max(0, int(cy - bh / 2)), min(w, int(cx + bw / 2)), min(h, int(cy + bh / 2))]


def _letterbox(img, size=CROP_SIZE):
    import cv2
    import numpy as np

    W, H = size
    h, w = img.shape[:2]
    s = min(W / w, H / h)
    r = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))))
    canvas = np.zeros((H, W, 3), np.uint8)
    canvas[:r.shape[0], :r.shape[1]] = r
    return canvas


def cmd_track(a) -> int:
    import cv2
    import numpy as np
    import torch

    sys.path.insert(0, str(ROOT / "scripts"))
    from paddock import guard
    from paddock.features import _coco_model

    f = Path(a.file)
    d = _v11_dir(f)
    if (d / "tracks.json").exists():
        print("tracks.json がある(済み)")
        return 0
    segs = json.loads(SEGMENTS.read_text(encoding="utf-8")).get(f.stem)
    if not segs:
        print(json.dumps({"error": f"{SEGMENTS.name} に {f.stem} の区間が無い(目で決めてコミットしてから動かす)"}, ensure_ascii=False))
        return 1
    _guard(a.allow_night)
    guard.lower_priority()
    lo, hi = min(s[0] for s in segs), max(s[1] for s in segs)
    ok_secs = {i for s in segs for i in range(s[0], s[1])}
    seg = {"h": None, "window": [lo, hi], "segments": segs}
    cap, fps = _cap(f)
    step = max(1, round(fps / DET_STEP_FPS))
    model, cats = _coco_model("cpu")
    horse = cats.index("horse")
    tr = pm.Tracker()
    prev = None
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(lo * fps))
    idx = int(lo * fps)
    end = int(hi * fps)
    n = 0
    while idx < end:
        ok, img = cap.read()
        if not ok:
            break
        cur, idx = idx, idx + 1
        if (cur - int(lo * fps)) % step:
            continue
        t = round(cur / fps, 3)
        if int(t) not in ok_secs:
            tr.cut()
            prev = None
            continue
        crop = img[a.top:]
        small = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (64, 24)).astype(float)
        if prev is not None and float(np.abs(small - prev).mean()) > CUT_DIFF:
            tr.cut()
        prev = small
        x = torch.from_numpy(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)).permute(2, 0, 1).float() / 255
        with torch.no_grad():
            r = model([x])[0]
        sel = (r["labels"] == horse) & (r["scores"] >= pm.BOX_SCORE)
        boxes, scores = r["boxes"][sel].tolist(), r["scores"][sel].tolist()
        keep = pm.dedupe(boxes, scores)
        tr.update(t, [[round(v, 1) for v in boxes[k]] for k in keep])
        n += 1
        if n % 50 == 0:
            free = guard.commit_free_gb()
            if free < MIN_COMMIT_GB:
                print(json.dumps({"halt": f"確約の余裕 {free:.1f}GB(途中で止めた。もう一度動かせば最初から)"}, ensure_ascii=False))
                return 2
    tracks = {str(k): v for k, v in tr.tracks().items()}
    # 追跡ごとの切り出し動画と、馬番を読む 2 枚(前半・後半で枠の一番大きいコマ)
    by_t: dict[float, list] = {}
    for tid, v in tracks.items():
        for t, b in v:
            by_t.setdefault(t, []).append((tid, b))
    pick = {}
    for tid, v in tracks.items():
        half = len(v) // 2
        pa = max(v[:half] or v, key=lambda e: (e[1][2] - e[1][0]) * (e[1][3] - e[1][1]))[0]
        pb = max(v[half:] or v, key=lambda e: (e[1][2] - e[1][0]) * (e[1][3] - e[1][1]))[0]
        pick[tid] = {pa: "a", pb: "b"}
    (d / "trk").mkdir(exist_ok=True)
    (d / "ids").mkdir(exist_ok=True)
    writers = {}
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(lo * fps))
    idx = int(lo * fps)
    while idx < end:
        ok, img = cap.read()
        if not ok:
            break
        cur, idx = idx, idx + 1
        t = round(cur / fps, 3)
        if t not in by_t:
            continue
        crop = img[a.top:]
        H, W = crop.shape[:2]
        for tid, b in by_t[t]:
            x0, y0, x1, y1 = _expand(b, W, H)
            piece = crop[y0:y1, x0:x1]
            if tid not in writers:
                writers[tid] = cv2.VideoWriter(str(d / "trk" / f"trk_{int(tid):03d}.mp4"), cv2.VideoWriter_fourcc(*"mp4v"),
                                               DET_STEP_FPS, CROP_SIZE)
            writers[tid].write(_letterbox(piece))
            if t in pick[tid]:
                cv2.imwrite(str(d / "ids" / f"trk_{int(tid):03d}_{pick[tid][t]}.jpg"), piece, [cv2.IMWRITE_JPEG_QUALITY, 90])
    for w in writers.values():
        w.release()
    (d / "tracks.json").write_text(json.dumps({"file": f.name, "segments": seg["segments"], "window": seg["window"],
                                               "top": a.top, "frames_detected": n, "tracks": tracks}), encoding="utf-8")
    print(json.dumps({"file": f.name, "segments": seg["segments"], "frames": n, "tracks": len(tracks)}, ensure_ascii=False))
    return 0


def cmd_sheet_ids(a) -> int:
    """馬番を読む一覧(1 行 = 1 追跡、前半・後半の 2 枚)。8 追跡で 1 枚。"""
    import cv2
    import numpy as np

    d = _v11_dir(Path(a.file))
    tids = sorted({p.stem.split("_")[1] for p in (d / "ids").glob("trk_*_a.jpg")})
    rows = []
    for tid in tids:
        cells = [np.full((160, 120, 3), 255, np.uint8)]
        cv2.putText(cells[0], tid, (8, 90), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)
        for s in ("a", "b"):
            im = cv2.imread(str(d / "ids" / f"trk_{tid}_{s}.jpg"))
            if im is None:
                im = np.zeros((160, 240, 3), np.uint8)
            h, w = im.shape[:2]
            im = cv2.resize(im, (max(1, int(w * 160 / h)), 160))
            cells.append(im)
        row = np.hstack(cells)
        rows.append(row)
    if not rows:
        print("追跡が無い")
        return 1
    width = max(r.shape[1] for r in rows)
    rows = [np.hstack([r, np.full((160, width - r.shape[1], 3), 255, np.uint8)]) for r in rows]
    for k in range(0, len(rows), 8):
        cv2.imwrite(str(d / f"ids_sheet_{k // 8:02d}.jpg"), np.vstack(rows[k:k + 8]), [cv2.IMWRITE_JPEG_QUALITY, 85])
    print(f"{(len(rows) + 7) // 8} 枚 {d}")
    return 0


USED_PARTS = ("neck_base", "nose", "tail_base", "back_left_thai", "back_left_paw", "back_right_thai", "back_right_paw")


def cmd_measure(a) -> int:
    import numpy as np
    import pandas as pd

    f = Path(a.file)
    d = _v11_dir(f)
    out = LOGS / f"v11_{f.stem}.json"
    if out.exists():
        print(f"{out} がある(済み)")
        return 0
    tj = json.loads((d / "tracks.json").read_text(encoding="utf-8"))
    vids = sorted((d / "trk").glob("trk_*.mp4"))
    pose_dir = d / "pose"
    pose_dir.mkdir(exist_ok=True)
    todo = [v for v in vids if not list(pose_dir.glob(f"{v.stem}_*.h5"))]
    if todo:
        _guard(a.allow_night)
        os.environ["HF_HUB_OFFLINE"] = "1"
        sys.path.insert(0, str(ROOT / "scripts"))
        from paddock import guard
        from paddock.features import checkpoints

        guard.lower_priority()
        import deeplabcut

        pose_ckpt, det_ckpt = checkpoints()
        for k in range(0, len(todo), 10):  # 10 本ごとに余裕を見て、止めても続きから
            if guard.commit_free_gb() < MIN_COMMIT_GB:
                print(json.dumps({"halt": "確約の余裕が 3GB 未満(続きから再開できる)"}, ensure_ascii=False))
                return 2
            deeplabcut.video_inference_superanimal(
                [str(v) for v in todo[k:k + 10]], "superanimal_quadruped", model_name="hrnet_w32",
                detector_name="fasterrcnn_resnet50_fpn_v2", dest_folder=str(pose_dir), max_individuals=1,
                customized_pose_checkpoint=str(pose_ckpt), customized_detector_checkpoint=str(det_ckpt),
                batch_size=8, detector_batch_size=4, create_labeled_video=a.labeled, plot_bboxes=False, device="cpu",
            )
    rows = {}
    for v in vids:
        tid = str(int(v.stem.split("_")[1]))
        h5 = next(iter(pose_dir.glob(f"{v.stem}_*.h5")), None)
        entries = tj["tracks"].get(tid)
        if h5 is None or entries is None:
            continue
        df = pd.read_hdf(h5)
        ind = df.columns.get_level_values("individuals").unique()[0]
        sub = df.xs(ind, axis=1, level="individuals")
        n = min(len(sub), len(entries))
        frames = []
        for i in range(n):
            r = sub.iloc[i]
            kp = {}
            for col in sub.columns:
                scorer, bp, c = col
                if c == "x":
                    kp[bp] = (float(r[(scorer, bp, "x")]), float(r[(scorer, bp, "y")]), float(r[(scorer, bp, "likelihood")]))
            m = pm.measures(kp)
            t, b = entries[i]
            conf = {p: kp[p][2] for p in USED_PARTS if p in kp}
            frames.append({"t": t, "i": i, "box_h": b[3] - b[1], "cy": (b[1] + b[3]) / 2, **m, "slope": pm.on_slope(m),
                           "conf": conf})
        rows[tid] = frames
    summary = {}
    for tid, frames in rows.items():
        on = [x for x in frames if x["slope"]]  # 数値は「坂の上」のコマだけ(蹄の線 5 度以上)
        s = {"frames": len(frames), "slope_frames": len(on),
             "t0": frames[0]["t"] if frames else None, "t1": frames[-1]["t"] if frames else None,
             "box_h": float(np.median([x["box_h"] for x in on])) if on else None,
             "cy": float(np.median([x["cy"] for x in on])) if on else None,
             "conf_median": {p: round(float(np.median([x["conf"][p] for x in frames if p in x["conf"]])), 3)
                             for p in USED_PARTS if any(p in x["conf"] for x in frames)}}
        for q in ("neck_drop", "back_vs_ground", "hind_reach"):
            vals = [x[q] for x in on if x[q] is not None]
            s[q] = {"n": len(vals), "median": round(float(np.median(vals)), 2) if vals else None,
                    "half1": round(float(np.median(vals[:len(vals) // 2])), 2) if len(vals) >= 4 else None,
                    "half2": round(float(np.median(vals[len(vals) // 2:])), 2) if len(vals) >= 4 else None}
        summary[tid] = s
    # 規則の確かめ (v) 用に、コマごとの蹄の線の角度も残す(数だけ、data/banei_video。画像なし)
    DATA_BV = ROOT / "data" / "banei_video"
    DATA_BV.mkdir(parents=True, exist_ok=True)
    (DATA_BV / f"frames_{f.stem}.json").write_text(json.dumps(
        {tid: [{"i": x["i"], "t": x["t"], "ground_tilt": x["ground_tilt"], "slope": x["slope"]} for x in fr]
         for tid, fr in rows.items()}), encoding="utf-8")
    LOGS.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"file": f.name, "segments": tj.get("segments"), "slope_min_deg": pm.SLOPE_MIN_DEG,
                               "tracks": summary,
                               "created_at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(json.dumps({"file": f.name, "tracks": len(summary), "out": str(out)}, ensure_ascii=False))
    return 0


SAMPLE_DIR = LOOK / "slope_sample"
SAMPLE_KEY = ROOT / "data" / "banei_video" / "slope_sample_key.json"
SLOPE_LABELS = LOGS / "slope_labels.json"  # Claude が切り出しだけを見て付ける(規則の値を見る前にコミット)


def cmd_sample_slope(a) -> int:
    """規則の確かめ (v): 追跡のコマから 40 を無作為に選び、切り出しを並べる(規則の値は出さない)。"""
    import random

    import cv2
    import numpy as np

    pool = []
    for fp in a.files:
        f = Path(fp)
        tj = json.loads((_v11_dir(f) / "tracks.json").read_text(encoding="utf-8"))
        for tid, v in tj["tracks"].items():
            pool += [(f.stem, tid, i) for i in range(len(v))]
    if SAMPLE_KEY.exists():
        print(f"{SAMPLE_KEY} がある(選び直さない)")
        return 1
    rng = random.Random(SLOPE_SEED)
    pick = rng.sample(pool, min(SLOPE_SAMPLE, len(pool)))
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    key, tiles = {}, []
    for k, (stem, tid, i) in enumerate(pick):
        sid = f"s{k:02d}"
        cap = cv2.VideoCapture(str(LOOK / stem / "v11" / "trk" / f"trk_{int(tid):03d}.mp4"))
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, img = cap.read()
        img = img if ok else np.zeros((CROP_SIZE[1], CROP_SIZE[0], 3), np.uint8)
        cv2.putText(img, sid, (6, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
        tiles.append(img)
        key[sid] = {"stem": stem, "tid": tid, "i": i}
    SAMPLE_KEY.parent.mkdir(parents=True, exist_ok=True)
    SAMPLE_KEY.write_text(json.dumps(key, indent=1), encoding="utf-8")
    while len(tiles) % 8:
        tiles.append(np.zeros((CROP_SIZE[1], CROP_SIZE[0], 3), np.uint8))
    for s in range(0, len(tiles), 8):
        g = np.vstack([np.hstack(tiles[k:k + 2]) for k in range(s, s + 8, 2)])
        cv2.imwrite(str(SAMPLE_DIR / f"sheet_{s // 8}.jpg"), g, [cv2.IMWRITE_JPEG_QUALITY, 85])
    print(f"{len(pick)} コマ(母数 {len(pool)})→ {SAMPLE_DIR}")
    return 0


def cmd_slope_agree(_a) -> int:
    """規則の確かめ (v): 目の札(坂の上・平ら・分からない)と規則(蹄の線 5 度以上)の一致。「分からない」は除く。"""
    key = json.loads(SAMPLE_KEY.read_text(encoding="utf-8"))
    lab = json.loads(SLOPE_LABELS.read_text(encoding="utf-8"))
    frames = {}
    hit = n = unk = 0
    rows = []
    for sid, k in key.items():
        if k["stem"] not in frames:
            frames[k["stem"]] = json.loads((ROOT / "data" / "banei_video" / f"frames_{k['stem']}.json").read_text(encoding="utf-8"))
        fr = next((x for x in frames[k["stem"]].get(k["tid"], []) if x["i"] == k["i"]), None)
        rule = bool(fr and fr["slope"])
        eye = lab.get(sid)
        if eye not in ("slope", "flat"):
            unk += 1
            continue
        n += 1
        hit += int(rule == (eye == "slope"))
        rows.append({"sid": sid, "eye": eye, "rule": rule, "ground_tilt": fr and fr["ground_tilt"]})
    res = {"labeled": n, "unknown": unk, "agree": hit, "rate": round(hit / n, 3) if n else None, "line": 0.85, "rows": rows}
    (LOGS / "slope_agree.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("labeled", "unknown", "agree", "rate", "line")}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet")
    s.add_argument("--file", required=True)
    for name in ("still", "pose", "detect"):
        p = sub.add_parser(name)
        p.add_argument("--file", required=True)
        p.add_argument("--start", type=float, required=True)
        p.add_argument("--dur", type=float, default=6.0 if name == "still" else 1.0)  # pose は 1 秒 = 約 30 コマ(設計 4 章)
        if name == "still":
            p.add_argument("--every", type=float, default=0.5)
        else:
            p.add_argument("--top", type=int, default=240)  # 2025-10-19 の境の線は y 約 233(1280×720)。寄りだけを渡す
        if name == "pose":
            p.add_argument("--bbox-threshold", type=float, default=None)  # 馬の枠の確信度の下限(None = DeepLabCut の既定)
        if name == "detect":
            p.add_argument("--step", type=int, default=3)  # 3 コマに 1 コマ(1 秒で 10 コマ)
    for name in ("segment", "track", "measure", "sheet-ids"):
        p = sub.add_parser(name)
        p.add_argument("--file", required=True)
        if name == "track":
            p.add_argument("--top", type=int, default=240)
        if name in ("track", "measure"):
            p.add_argument("--allow-night", action="store_true")  # ユーザーの了承でパドックを止めた夜だけ
        if name == "measure":
            p.add_argument("--labeled", action="store_true")  # 段 1b の絵 10 枚の確かめ用に関節の絵の動画も作る
    p = sub.add_parser("sample-slope")
    p.add_argument("--files", nargs="+", required=True)
    sub.add_parser("slope-agree")
    a = ap.parse_args(argv)
    try:
        return {"sheet": cmd_sheet, "still": cmd_still, "pose": cmd_pose, "detect": cmd_detect, "segment": cmd_segment,
                "track": cmd_track, "measure": cmd_measure, "sheet-ids": cmd_sheet_ids,
                "sample-slope": cmd_sample_slope, "slope-agree": cmd_slope_agree}[a.cmd](a)
    except Halt as e:
        print(json.dumps({"halt": str(e)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
