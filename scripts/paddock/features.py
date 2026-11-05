"""phase201 段 2: パドックの動画から関節の位置を出し、歩き方の数値にする(設計 4 章)。通信は pin だけ。

別の環境で動かす(本体の依存を変えない):
  uv run --project tools/paddock_env python scripts/paddock/features.py pin
  uv run --project tools/paddock_env python scripts/paddock/features.py pose --date 2026-11-01 [--limit 10 --labeled]
  ... pose --targets reports/phase201_logs/targets_3a.json / feat --targets ...(段 3a: 夜だけ、置き場は D、
      数値は data/paddock/features/3a.jsonl に足していく)
動画と関節の置き場は guard.day_dir(C にある日はそのまま、無い日は D:/keiba_paddock)。11/01 の分も 11/05 に D へ移した(phase216)。

重みは DeepLabCut の SuperAnimal-Quadruped(公式の配布、版を固定)。sha256 を tools/paddock_env/models.lock.json に
固定し、使う前に照らす。pickle 形式なので torch.load(weights_only=True) で開けること(安全な型だけ)を確かめてから渡す。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import guard  # noqa: E402

DATA = ROOT / "data" / "paddock"
LOCK = ROOT / "tools" / "paddock_env" / "models.lock.json"
os.environ.setdefault("HF_HOME", str(DATA / "hf"))
os.environ.setdefault("TORCH_HOME", str(DATA / "torch"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

REPO = "mwmathis/DeepLabCutModelZoo-SuperAnimal-Quadruped"
REVISION = "1ad30fb80cd666f1e5c91578d1cf63bccfa84f80"  # 2026-11-03 に確認した版
POSE_FILE = "superanimal_quadruped_hrnet_w32.pt"
DET_FILE = "superanimal_quadruped_fasterrcnn_resnet50_fpn_v2.pt"


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _coco_weights():
    from torchvision.models.detection import FasterRCNN_ResNet50_FPN_V2_Weights

    w = FasterRCNN_ResNet50_FPN_V2_Weights.COCO_V1
    return w, DATA / "torch" / Path(w.url).name


def cmd_pin(_args) -> int:
    """重みを取り、安全な型だけで開けるかを確かめて sha256 を固定する。固定済みの物は照らすだけ(上書きしない)。"""
    import torch
    from huggingface_hub import hf_hub_download

    lock = json.loads(LOCK.read_text(encoding="utf-8")) if LOCK.exists() else {"repo": REPO, "revision": REVISION,
                                                                                   "files": {}}
    found = {name: Path(hf_hub_download(REPO, name, revision=REVISION)) for name in (POSE_FILE, DET_FILE)}
    w, p = _coco_weights()  # 人と馬(COCO)。引く人の数を数える。URL は torchvision が持つ公式の物
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        torch.hub.download_url_to_file(w.url, str(p), hash_prefix=p.stem.rsplit("-", 1)[-1])
    found["coco:" + p.name] = p
    for name, path in found.items():
        torch.load(path, map_location="cpu", weights_only=True)  # 安全な型だけで開けなければここで落ちる
        sha = _sha256(path)
        if name in lock["files"] and lock["files"][name] != sha:
            raise SystemExit(f"{name} の sha256 が固定と違う")
        lock["files"][name] = sha
        print(name, sha, flush=True)
    lock["coco_url"] = w.url
    LOCK.write_text(json.dumps(lock, indent=1), encoding="utf-8")
    return 0


def checkpoints() -> tuple[Path, Path]:
    """固定した重みの場所。sha256 が違えば止める。"""
    from huggingface_hub import hf_hub_download

    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    out = []
    for name in (POSE_FILE, DET_FILE):
        p = Path(hf_hub_download(lock["repo"], name, revision=lock["revision"]))
        if _sha256(p) != lock["files"][name]:
            raise SystemExit(f"{name} の sha256 が固定と違う")
        out.append(p)
    return out[0], out[1]


def clips(d: str, limit: int | None) -> list[Path]:
    fs = sorted(guard.day_dir("raw", d, guard.ops(), DATA).glob("*.mp4"))  # 11/01 の動画も D に移した(phase216 D4)
    if limit:
        step = max(1, len(fs) // limit)  # レースが偏らないように間を空けて選ぶ
        fs = fs[::step][:limit]
    return fs


def targets_by_date(path: str) -> dict[str, list[str]]:
    """段 3a の対象を日付ごとの動画の名前(race_id_馬番)に。"""
    out: dict[str, list[str]] = {}
    for t in json.loads(Path(path).read_text(encoding="utf-8"))["clips"]:
        out.setdefault(t["pid"][:8], []).append(f"{t['pid']}_{t['nn']}")
    return out


def _fps_dur(f: Path) -> tuple[float, float]:
    import cv2

    cap = cv2.VideoCapture(str(f))
    fps = cap.get(cv2.CAP_PROP_FPS) or 29.97
    dur = cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps
    cap.release()
    return fps, dur


def cmd_pose(args) -> int:
    import deeplabcut

    cfg = None
    if args.targets:  # 段 3a: 取れた動画のうち関節の位置がまだ無い物。夜だけ・確約と空きで止まる
        cfg = guard.ops()
        guard.lower_priority()
        jobs = []
        for d, stems in sorted(targets_by_date(args.targets).items()):
            raw, out = guard.day_dir("raw", d, cfg), guard.day_dir("pose", d, cfg)
            jobs += [(raw / f"{s}.mp4", out) for s in stems
                     if (raw / f"{s}.mp4").exists() and not list(out.glob(f"{s}_*.h5"))]
    else:
        d = args.date.replace("-", "")
        out = guard.day_dir("pose", d, guard.ops(), DATA)
        jobs = [(f, out) for f in clips(d, args.limit) if not list(out.glob(f"{f.stem}*.h5"))]
    if not jobs:
        print("関節の位置を出す動画は無い", flush=True)
        return 0
    pose_ckpt, det_ckpt = checkpoints()
    t0, done = time.monotonic(), 0
    for out in dict.fromkeys(o for _, o in jobs):
        todo = [f for f, o in jobs if o == out]
        out.mkdir(parents=True, exist_ok=True)
        for i in range(0, len(todo), 20):  # まとめて渡してモデルの読み直しを減らす。20 本ごとに止めても続きから
            if cfg is not None:
                try:
                    guard.check(cfg)
                except guard.Stop as e:
                    print(f"止めた: {e}({done}/{len(jobs)} 本済み)", flush=True)
                    return 0
            chunk = todo[i:i + 20]
            deeplabcut.video_inference_superanimal(
                [str(f) for f in chunk], "superanimal_quadruped", model_name="hrnet_w32",
                detector_name="fasterrcnn_resnet50_fpn_v2", dest_folder=str(out), max_individuals=3,
                customized_pose_checkpoint=str(pose_ckpt), customized_detector_checkpoint=str(det_ckpt),
                batch_size=16, detector_batch_size=8, create_labeled_video=args.labeled, plot_bboxes=args.labeled,
            )
            done += len(chunk)
            free = f" 確約の残り {guard.commit_free_gb():.1f}GB" if cfg is not None else ""
            print(f"{done}/{len(jobs)} {time.monotonic() - t0:.0f}s{free}", flush=True)
    return 0


# ---- 引く人の数(COCO の人と馬の検出) ----
# 一番大きく写った馬に対して、足元が馬の脚の高さにあり(柵の向こうの観客は足が隠れて外れる)、横の位置が重なる人を数える。
# 10 コマに 1 コマだけ見て、コマごとの人数の中央値をその馬の人数にする。

PEOPLE_EVERY = 10
PEOPLE_SCORE = 0.5


def _coco_model(device):
    import torch
    from torchvision.models.detection import fasterrcnn_resnet50_fpn_v2

    w, p = _coco_weights()
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if _sha256(p) != lock["files"]["coco:" + p.name]:
        raise SystemExit(f"{p.name} の sha256 が固定と違う")
    m = fasterrcnn_resnet50_fpn_v2(weights=None, weights_backbone=None, num_classes=len(w.meta["categories"]))
    m.load_state_dict(torch.load(p, map_location="cpu", weights_only=True))
    return m.eval().to(device), list(w.meta["categories"])


def _inside(a, b) -> float:
    """枠 a のうち枠 b の中にある割合。"""
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return w * h / area if area > 0 else 0.0


def near_people(boxes, labels, scores, cats, head_left: bool | None = None) -> tuple[list | None, list]:
    """一番大きい馬の枠と、その馬を引いていると見られる人の枠。

    v2(11/04、11/01 の 42 頭を目で見て直した): 二重の枠をまとめ、頭の側にいて、足元が蹄の高さで、
    背丈が馬と同じくらいの人だけを数える(隣の馬の人・後ろを歩く係員・遠くの関係者を外す)。
    """
    import numpy as np

    hs = boxes[(labels == cats.index("horse")) & (scores >= PEOPLE_SCORE)]
    if not len(hs):
        return None, []
    h = hs[np.argmax((hs[:, 2] - hs[:, 0]) * (hs[:, 3] - hs[:, 1]))]
    hw, hh = h[2] - h[0], h[3] - h[1]
    ps = boxes[(labels == cats.index("person")) & (scores >= PEOPLE_SCORE)]
    ps = sorted(ps, key=lambda p: -(p[2] - p[0]) * (p[3] - p[1]))
    keep: list = []
    for p in ps:
        if not any(_inside(p, q) >= 0.7 for q in keep):  # 大きい枠の中にほぼ収まる枠は二重とみる
            keep.append(p)
    if head_left is True:
        lo, hi = h[0] - 0.15 * hw, h[0] + 0.45 * hw
    elif head_left is False:
        lo, hi = h[2] - 0.45 * hw, h[2] + 0.15 * hw
    else:
        lo, hi = h[0] - 0.15 * hw, h[2] + 0.15 * hw
    near = [p for p in keep
            if lo <= (p[0] + p[2]) / 2 <= hi  # 頭の側(向きが分からなければ馬の幅)
            and abs(p[3] - h[3]) <= 0.2 * hh  # 足元が蹄の高さ
            and p[3] - p[1] >= 0.6 * hh]  # 背丈が馬と同じくらい(遠くの人は小さい)
    return h.tolist(), [p.tolist() for p in near]


def cmd_people(args) -> int:
    import cv2
    import numpy as np
    import torch

    d = args.date.replace("-", "")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, cats = _coco_model(device)
    out = DATA / "people"
    out.mkdir(parents=True, exist_ok=True)
    dst = out / f"{d}.jsonl"
    done = {json.loads(x)["clip"] for x in dst.read_text(encoding="utf-8").splitlines()} if dst.exists() else set()
    feat_p = DATA / "features" / f"{d}.jsonl"  # 頭の向き(関節の位置から)。無ければ向きなしで数える
    head = {}
    if feat_p.exists():
        for x in feat_p.read_text(encoding="utf-8").splitlines():
            q = json.loads(x)
            head[q["clip"]] = q.get("head_left")
    t0 = time.monotonic()
    for f in clips(d, args.limit):
        if f.stem in done:
            continue
        cap = cv2.VideoCapture(str(f))
        frames, i = [], 0
        while True:
            ok, fr = cap.read()
            if not ok:
                break
            if i % PEOPLE_EVERY == 0:
                frames.append((i, np.ascontiguousarray(fr[:, :, ::-1])))
            i += 1
        cap.release()
        counts, best = [], None
        with torch.inference_mode():
            for k in range(0, len(frames), 8):
                part = frames[k:k + 8]
                batch = [torch.from_numpy(fr).permute(2, 0, 1).float().div(255).to(device) for _, fr in part]
                for (idx, _), o in zip(part, model(batch)):
                    h, near = near_people(o["boxes"].cpu().numpy(), o["labels"].cpu().numpy(),
                                          o["scores"].cpu().numpy(), cats, head.get(f.stem))
                    if h is None:
                        continue
                    counts.append(len(near))
                    if best is None or len(near) > len(best["near"]):
                        best = {"frame": idx, "horse": [round(v) for v in h],
                                "near": [[round(v) for v in p] for p in near]}
        row = {"clip": f.stem, "v": 2, "head_left": head.get(f.stem), "det_frames": len(counts)}
        if counts:
            c = np.array(counts)
            row.update(handlers=int(np.round(np.median(c))), handlers_max=int(c.max()),
                       two_frac=round(float(np.mean(c >= 2)), 3), sample=best)
        with open(dst, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{f.stem} {row.get('handlers')} {time.monotonic() - t0:.0f}s", flush=True)
    return 0


# ---- 関節の位置 → 歩き方の数値 ----
# 長さは「尻尾の付け根 → 首の付け根」を 1 とした体の座標(頭の向きを右にそろえる)。左右の脚は取り違えやすいので、
# 左右を入れ替えても変わらない量だけを使う(両後脚の開き・前に出た方の脚の位置)。

LIK = 0.4  # これより確からしさの低い点は使わない
GAP = 6  # これ以下のコマの抜けは直線で埋める(0.2 秒)
MIN_RUN_S = 2.0  # 横から写る続きのコマがこれより短ければ測らない
STEP_LAG_S = (0.3, 1.0)  # 片側の後脚が 1 歩出る間隔の探す幅(常歩の 1 完歩 0.7〜1.3 回/秒を含む)


def _main_animal(df):
    """コマごとに、確からしい点が 8 つ以上ある個体のうち、尻尾〜首の横の幅が一番大きい個体を選ぶ。"""
    import numpy as np

    inds = list(dict.fromkeys(df.columns.get_level_values("individuals")))
    n = len(df)
    best = np.full(n, -1)
    span = np.zeros(n)
    for k, ind in enumerate(inds):
        a = df.xs(ind, axis=1, level="individuals")
        lik = a.xs("likelihood", axis=1, level="coords").to_numpy()
        good = (lik >= LIK).sum(axis=1)
        tx = a.xs(("tail_base", "x"), axis=1, level=("bodyparts", "coords")).to_numpy().ravel()
        nx = a.xs(("neck_base", "x"), axis=1, level=("bodyparts", "coords")).to_numpy().ravel()
        s = np.where(good >= 8, np.abs(nx - tx), 0.0)
        s = np.nan_to_num(s)
        take = s > span
        best[take], span[take] = k, s[take]
    return inds, best


def _fill(v, gap=GAP):
    """短い抜けだけを直線で埋める。"""
    import numpy as np

    v = v.copy()
    idx = np.flatnonzero(~np.isnan(v))
    if len(idx) < 2:
        return v
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= gap + 1:
            v[a:b + 1] = np.linspace(v[a], v[b], b - a + 1)
    return v


def _longest_run(mask):
    best, cur, start, bs = 0, 0, 0, 0
    for i, m in enumerate(mask):
        if m:
            if cur == 0:
                start = i
            cur += 1
            if cur > best:
                best, bs = cur, start
        else:
            cur = 0
    return bs, bs + best


def _step_freq(s, fps: float) -> float | None:
    """両後脚の開きの周期(1 歩ごと)から、1 秒あたりの完歩数を出す。自己相関の山の位置で測る。"""
    import numpy as np

    x = s - s.mean()
    if len(x) < 2 or not np.any(x):
        return None
    ac = np.correlate(x, x, "full")[len(x) - 1:] / np.arange(len(x), 0, -1)
    ac = ac / ac[0]
    lo, hi = int(STEP_LAG_S[0] * fps), min(int(STEP_LAG_S[1] * fps), len(ac) - 2)
    peaks = [k for k in range(max(lo, 1), hi + 1) if ac[k] >= ac[k - 1] and ac[k] >= ac[k + 1] and ac[k] > 0.2]
    if not peaks:
        return None
    top = max(ac[j] for j in peaks)
    k = min(j for j in peaks if ac[j] >= 0.7 * top)  # 2 倍の間隔の山を拾わない(11/03、京都 3R の 5 番)
    a, b, c = ac[k - 1], ac[k], ac[k + 1]
    lag = k + (0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0.0)
    return fps / lag / 2  # 開きは 1 完歩で 2 回山になる


def clip_features(h5: Path, fps: float) -> dict:
    import numpy as np
    import pandas as pd

    df = pd.read_hdf(h5)
    df.columns = df.columns.droplevel("scorer")
    df = df.sort_index(axis=1)
    inds, best = _main_animal(df)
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
        bad = ~(ls >= LIK)
        xs[bad] = ys[bad] = np.nan
        return xs, ys

    tx, ty = part("tail_base")
    nx, ny = part("neck_base")
    body = nx - tx
    blen = np.abs(body)
    side = blen >= 0.7 * np.nanmedian(blen) if np.isfinite(blen).any() else np.zeros(n, bool)
    dirn = np.sign(body)

    def bx(p):
        x, y = part(p)
        return dirn * (x - tx) / blen, (y - ty) / blen

    hl, _ = bx("back_left_paw")
    hr, _ = bx("back_right_paw")
    fl, _ = bx("front_left_paw")
    fr, _ = bx("front_right_paw")
    _, nosey = bx("nose")
    hs = _fill(np.where(side, np.abs(hl - hr), np.nan))
    a, b = _longest_run(~np.isnan(hs))
    out = {"frames": n, "fps": round(fps, 2), "side_frac": round(float(np.mean(side)), 3),
           "run_s": round((b - a) / fps, 2), "head_left": bool(np.nanmedian(dirn[side]) < 0) if side.any() else None}
    if (b - a) / fps < MIN_RUN_S:
        out["fail"] = "横から写る続きのコマが 2 秒未満"
        return out
    seg = hs[a:b]
    cad = _step_freq(seg, fps)
    if cad is None:
        out["fail"] = "歩く周期の山が無い"
        return out
    h = (b - a) // 2
    c1, c2 = _step_freq(seg[:h], fps), _step_freq(seg[h:], fps)

    def vals(lo: int, hi: int) -> dict:
        w = slice(lo, hi)
        with warnings.catch_warnings():  # 半分のどれかが全部抜けのときは値なし
            warnings.simplefilter("ignore", RuntimeWarning)
            v = {
                "hind_spread": np.nanpercentile(hs[w], 90),
                "hind_reach": np.nanpercentile(np.fmax(hl[w], hr[w]), 90),
                "fore_reach": np.nanpercentile(np.fmax(fl[w], fr[w]), 90),
                "fore_spread": np.nanpercentile(np.abs(fl[w] - fr[w]), 90),
                "head_height": -np.nanmedian(nosey[w]),
                "head_bob": np.nanpercentile(nosey[w], 90) - np.nanpercentile(nosey[w], 10),
            }
        return {k: round(float(x), 3) if np.isfinite(x) else None for k, x in v.items()}

    out.update({
        "cadence": round(cad, 3),
        "cadence_h1": None if c1 is None else round(c1, 3),
        "cadence_h2": None if c2 is None else round(c2, 3),
        **vals(a, b),  # 段 2 と同じ値
        **{f"{k}_h1": x for k, x in vals(a, a + h).items()},  # 段 3a: 同じ映像の前半と後半(測りの精度)
        **{f"{k}_h2": x for k, x in vals(a + h, b).items()},
    })
    return out


def feat_targets(path: str, cfg: dict, data: Path = DATA) -> dict:
    """段 3a: 関節の位置が出た対象の数値を features/3a.jsonl に足す(済んだ物は計算し直さない)。"""
    dst = data / "features" / "3a.jsonl"
    dst.parent.mkdir(parents=True, exist_ok=True)
    have = {json.loads(x)["clip"] for x in dst.read_text(encoding="utf-8").splitlines()} if dst.exists() else set()
    added = 0
    with open(dst, "a", encoding="utf-8") as fh:
        for d, stems in sorted(targets_by_date(path).items()):
            raw, pose = guard.day_dir("raw", d, cfg, data), guard.day_dir("pose", d, cfg, data)
            for s in stems:
                h5 = next(pose.glob(f"{s}_*.h5"), None) if s not in have else None
                if h5 is None:
                    continue
                fps, dur = _fps_dur(raw / f"{s}.mp4")
                r = {"clip": s, "dur_s": round(dur, 2), "short": dur < 5, **clip_features(h5, fps)}
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                added += 1
    return {"added": added, "total": len(have) + added}


def cmd_feat(args) -> int:
    import numpy as np

    if args.targets:
        cfg = guard.ops()
        guard.lower_priority()
        try:
            guard.check(cfg)
        except guard.Stop as e:
            print(f"止めた: {e}", flush=True)
            return 0
        print(json.dumps(feat_targets(args.targets, cfg), ensure_ascii=False), flush=True)
        return 0
    d = args.date.replace("-", "")
    people_p = DATA / "people" / f"{d}.jsonl"
    people = {}
    if people_p.exists():
        for x in people_p.read_text(encoding="utf-8").splitlines():
            q = json.loads(x)
            people[q["clip"]] = q
    rows = []
    raw_dir, pose_dir = guard.day_dir("raw", d, guard.ops(), DATA), guard.day_dir("pose", d, guard.ops(), DATA)
    for f in sorted(raw_dir.glob("*.mp4")):
        h5 = next(pose_dir.glob(f"{f.stem}_*.h5"), None)
        fps, dur = _fps_dur(f)
        r = {"clip": f.stem, "dur_s": round(dur, 2), "short": dur < 5}
        r.update(clip_features(h5, fps) if h5 else {"fail": "関節の位置が無い"})
        q = people.get(f.stem, {})
        if "handlers" in q:
            r.update(handlers=q["handlers"], handlers_two_frac=q["two_frac"])
        rows.append(r)
    out = DATA / "features"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{d}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    ok = [r for r in rows if "cadence" in r]
    cad = np.array([r["cadence"] for r in ok])
    halves = [r for r in ok if r.get("cadence_h1") and r.get("cadence_h2")]
    agree = [abs(r["cadence_h1"] - r["cadence_h2"]) / r["cadence"] <= 0.15 for r in halves]
    fails: dict[str, int] = {}
    for r in rows:
        if "fail" in r:
            fails[r["fail"]] = fails.get(r["fail"], 0) + 1
    res = {
        "date": d, "clips": len(rows), "measured": len(ok), "measured_rate": round(len(ok) / len(rows), 3),
        "fails": fails, "short_measured": f"{sum(r['short'] for r in ok)}/{sum(r['short'] for r in rows)}",
        "cadence": {q: round(float(np.percentile(cad, p)), 3) for q, p in
                    (("p5", 5), ("p25", 25), ("p50", 50), ("p75", 75), ("p95", 95))} if len(cad) else None,
        "cadence_in_range": round(float(np.mean((cad >= 0.7) & (cad <= 1.3))), 3) if len(cad) else 0.0,
        "halves_measured": len(halves), "halves_agree_15pct": round(float(np.mean(agree)), 3) if agree else 0.0,
        "handlers": {str(k): sum(r.get("handlers") == k for r in rows)
                     for k in sorted({r["handlers"] for r in rows if "handlers" in r})},
    }
    res["pass"] = {"measured_90": res["measured_rate"] >= 0.9, "cadence_range": res["cadence_in_range"] >= 0.9,
                   "halves_80": res["halves_agree_15pct"] >= 0.8}
    logs = ROOT / "reports" / "phase201_logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"stage2_check_{d}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pin")
    sp = sub.add_parser("pose")
    gp = sp.add_mutually_exclusive_group(required=True)
    gp.add_argument("--date")
    gp.add_argument("--targets")
    sp.add_argument("--limit", type=int)
    sp.add_argument("--labeled", action="store_true")
    sf = sub.add_parser("feat")
    gf = sf.add_mutually_exclusive_group(required=True)
    gf.add_argument("--date")
    gf.add_argument("--targets")
    sq = sub.add_parser("people")
    sq.add_argument("--date", required=True)
    sq.add_argument("--limit", type=int)
    args = ap.parse_args(argv)
    return {"pin": cmd_pin, "pose": cmd_pose, "feat": cmd_feat, "people": cmd_people}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
