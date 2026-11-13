"""phase269 段 1b のやり直し: 合格の線 (ii)(iii) の数と、(iv) の 10 コマの切り出し(1 回だけの調べ)。

読み方は reports/phase269_history.md「動かす前に決めた読み方」(9069028 で track の前に固定)。線・しきい値はここで変えない。
読むのは数(v11_*.json・labels_*.json)と関節の出力だけ。着順・オッズ・払戻・通過順位は読まない。

  uv run --project tools/paddock_env python reports/phase269_logs/stage1b_judge.py iv-sample
  uv run --project tools/paddock_env python reports/phase269_logs/stage1b_judge.py judge
"""

from __future__ import annotations

import json
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOGS = ROOT / "reports" / "phase269_logs"
DATA = ROOT / "data" / "banei_video"
LOOK = Path(r"D:\keiba_banei\video\look")
STEMS = {"1R": "20251019_obihiro_01_2000k", "11R": "20251019_obihiro_11_2000k"}
CONF_LINE = 0.5
HORSES_LINE = 8
IV_SEED = 269
IV_N = 10
TAGS = {"nose": "N", "neck_base": "NB", "tail_base": "TB", "back_left_thai": "LT", "back_left_paw": "LP",
        "back_right_thai": "RT", "back_right_paw": "RP", "front_left_paw": "FL", "front_right_paw": "FR"}


def hind(conf: dict) -> float | None:
    """後ろ脚: 左右それぞれで thai と paw の低い方を取り、その高い側(よく見えている側の脚)。"""
    sides = [min(conf[f"back_{s}_thai"], conf[f"back_{s}_paw"]) for s in ("left", "right")
             if f"back_{s}_thai" in conf and f"back_{s}_paw" in conf]
    return max(sides) if sides else None


def judge() -> dict:
    res = {}
    for race, stem in STEMS.items():
        tracks = json.loads((LOGS / f"v11_{stem}.json").read_text(encoding="utf-8"))["tracks"]
        labels = json.loads((DATA / f"labels_{stem}.json").read_text(encoding="utf-8"))
        horses: dict[int, dict] = {}
        for tid, s in tracks.items():
            n = labels.get(tid)
            if n is None:
                continue
            h = horses.setdefault(int(n), {"tracks": 0, "frames": 0, "slope_frames": 0})
            h["tracks"] += 1
            h["frames"] += s["frames"]
            h["slope_frames"] += s["slope_frames"]
        groups: dict[str, list] = {"neck_base": [], "nose": [], "tail_base": [], "hind": []}
        pooled: list[float] = []
        for s in tracks.values():
            c = s["conf_median"]
            for p in ("neck_base", "nose", "tail_base"):
                if p in c:
                    groups[p].append(c[p])
            hv = hind(c)
            if hv is not None:
                groups["hind"].append(hv)
            pooled += list(c.values())
        kou = {g: (round(statistics.median(v), 3) if v else None) for g, v in groups.items()}
        otsu = round(statistics.median(pooled), 3) if pooled else None
        res[race] = {
            "tracks": len(tracks),
            "tracks_labeled": sum(1 for t in tracks if labels.get(t) is not None),
            "ii_horses": len(horses),
            "ii_pass": len(horses) >= HORSES_LINE,
            "horses": {str(k): horses[k] for k in sorted(horses)},
            "horses_slope10": sum(1 for h in horses.values() if h["slope_frames"] >= 10),
            "iii_kou": kou,
            "iii_kou_pass": all(v is not None and v >= CONF_LINE for v in kou.values()),
            "iii_otsu": otsu,
            "iii_otsu_pass": otsu is not None and otsu >= CONF_LINE,
        }
    (LOGS / "stage1b_judge.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def iv_sample() -> int:
    """関節の絵の動画(追跡ごと)を名前順に並べ、種 269 で 10 追跡 → 各 1 コマ。上 = DeepLabCut の絵、下 = 使う点に名前を付けた絵。"""
    import cv2
    import numpy as np
    import pandas as pd

    out = LOOK / "iv_sample"
    if (out / "key.json").exists():
        print("key.json がある(選び直さない)")
        return 1
    vids = []
    for stem in sorted(STEMS.values()):
        vids += sorted((LOOK / stem / "v11" / "pose").glob("*labeled*.mp4"), key=lambda p: p.name)
    rng = random.Random(IV_SEED)
    pick = rng.sample(vids, min(IV_N, len(vids)))
    while vids and len(pick) < IV_N:  # 10 追跡に満たなければ 2 巡目
        pick.append(rng.choice(vids))
    out.mkdir(parents=True, exist_ok=True)
    key = {}
    for k, v in enumerate(pick):
        stem = v.parent.parent.parent.name
        trk = "_".join(v.name.split("_")[:2])  # trk_NNN
        cap = cv2.VideoCapture(str(v))
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        i = rng.randrange(max(1, n))
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, top = cap.read()
        raw_cap = cv2.VideoCapture(str(v.parent.parent / "trk" / f"{trk}.mp4"))
        raw_cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok2, raw = raw_cap.read()
        if not ok or not ok2:
            key[f"iv{k:02d}"] = {"stem": stem, "trk": trk, "frame": i, "frames": n, "error": "コマを読めない"}
            continue
        h5 = next(iter(v.parent.glob(f"{trk}_*.h5")), None)
        pts = {}
        if h5 is not None:
            df = pd.read_hdf(h5)
            ind = df.columns.get_level_values("individuals").unique()[0]
            sub = df.xs(ind, axis=1, level="individuals")
            if i < len(sub):
                r = sub.iloc[i]
                for col in sub.columns:
                    scorer, bp, c = col
                    if c == "x" and bp in TAGS:
                        pts[bp] = (float(r[(scorer, bp, "x")]), float(r[(scorer, bp, "y")]), float(r[(scorer, bp, "likelihood")]))
        z = 2
        top = cv2.resize(top, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC)
        raw = cv2.resize(raw, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC)
        for bp, (x, y, c) in pts.items():
            if not (np.isfinite(x) and np.isfinite(y)):
                continue
            col = (0, 255, 0) if c >= CONF_LINE else (160, 160, 160)  # 緑 = 確信度 0.5 以上(数値に使う)、灰 = 0.5 未満(使わない)
            cv2.circle(raw, (int(x * z), int(y * z)), 5, col, -1 if c >= CONF_LINE else 1)
            cv2.putText(raw, TAGS[bp], (int(x * z) + 6, int(y * z) - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1, cv2.LINE_AA)
        img = np.vstack([top, raw])
        cv2.putText(img, f"iv{k:02d}", (8, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
        cv2.imwrite(str(out / f"iv{k:02d}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        key[f"iv{k:02d}"] = {"stem": stem, "trk": trk, "frame": i, "frames": n,
                             "conf": {TAGS[b]: round(p[2], 2) for b, p in pts.items()}}
    (out / "key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"n": len(key), "out": str(out)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    cmd = (argv or sys.argv[1:] or [""])[0]
    if cmd == "iv-sample":
        return iv_sample()
    if cmd == "judge":
        print(json.dumps(judge(), ensure_ascii=False, indent=1))
        return 0
    print("iv-sample か judge を指定する")
    return 1


if __name__ == "__main__":
    sys.exit(main())
