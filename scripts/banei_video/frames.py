"""phase269 一歩目: 取った過去映像からコマを切り出して目で見る・短い区間だけ関節の絵を作る(設計 4 章)。通信はしない。

tools/paddock_env で動かす(opencv・DeepLabCut はそちらにある):
  uv run --project tools/paddock_env python scripts/banei_video/frames.py sheet --file D:/keiba_banei/video/20251019_obihiro_01_2000k.ts
      1 秒ごとのコマを 5×4 の一覧(1 枚 20 秒、時刻つき)にして D:/keiba_banei/video/look/ に置く
  ... frames.py still --file ... --start 95 --dur 6 --every 0.5     その区間の元の大きさのコマ
  ... frames.py pose --file ... --start 95                            その 1 秒(約 30 コマ)だけ関節の絵(CPU。平日の昼に)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOOK = Path(r"D:\keiba_banei\video\look")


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
    out = LOOK / f.stem / f"pose_{int(a.start):03d}"
    out.mkdir(parents=True, exist_ok=True)
    clip = _cut(f, a.start, a.dur, out / "clip.mp4", top=a.top)
    pose_ckpt, det_ckpt = checkpoints()
    deeplabcut.video_inference_superanimal(
        [str(clip)], "superanimal_quadruped", model_name="hrnet_w32",
        detector_name="fasterrcnn_resnet50_fpn_v2", dest_folder=str(out), max_individuals=10,
        customized_pose_checkpoint=str(pose_ckpt), customized_detector_checkpoint=str(det_ckpt),
        batch_size=4, detector_batch_size=2, create_labeled_video=True, plot_bboxes=True, device="cpu",
    )
    print(f"関節の絵 {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet")
    s.add_argument("--file", required=True)
    for name in ("still", "pose"):
        p = sub.add_parser(name)
        p.add_argument("--file", required=True)
        p.add_argument("--start", type=float, required=True)
        p.add_argument("--dur", type=float, default=6.0 if name == "still" else 1.0)  # pose は 1 秒 = 約 30 コマ(設計 4 章)
        if name == "still":
            p.add_argument("--every", type=float, default=0.5)
        else:
            p.add_argument("--top", type=int, default=240)  # 2025-10-19 の境の線は y 約 233(1280×720)。寄りだけを渡す
    a = ap.parse_args(argv)
    return {"sheet": cmd_sheet, "still": cmd_still, "pose": cmd_pose}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
