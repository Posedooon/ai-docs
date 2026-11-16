"""phase278 手順 1: ばんえいの坂の時刻を、画面の上の全景から目で読むための絵の道具(設計 3 章)。
通信なし・GPU なし・CPU の軽い処理だけ。馬を追う処理・関節の処理は使わない。

tools/paddock_env の python を借りる(env は変えない。--no-sync で同期もしない):
  uv run --project tools/paddock_env --no-sync python scripts/banei_video/wide.py coarse --race 11R
      粗い絵: 窓の中の 1 秒ごとのコマの上の全景を 4 段で 1 枚 → D:/keiba_banei/video/look/<名前>/wide/coarse/
  ... wide.py fine --race 11R --reader <読み手> --t0 60 --t1 64 [--step 0.25] [--region top|full|x0,y0,x1,y1] [--scale 2]
      細かい絵 → wide/fine_<読み手>/(指定は同じフォルダの log.jsonl に 1 行ずつ残す)
  ... wide.py check --file data/banei_video/read_<読み手>_<名前>.json
      読みのファイルの形だけを確かめる(OK か、直す所の一覧)

コマは毎回、動画の頭から順に読む(時刻で飛ばない)。読みながら、コマ番号が 1 ずつ進み、コマの時刻がコマ番号 ÷ fps と
合うことを確かめ、出す絵どうしが同じ絵でないことを確かめる(同じ絵が続くと「止まった」と読めてしまう。設計 7 章)。
どれかが崩れたら絵を出さずに止まる。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIDEO_DIR = Path(r"D:\keiba_banei\video")
LOOK = VIDEO_DIR / "look"

# 窓 = 上下 2 分割が続く間(phase269 の履歴に記録済み。始まりの秒以上・終わりの秒未満。目で選び直さない)
RACES = {
    "11R": {"stem": "20251019_obihiro_11_2000k", "window": (29, 106), "sheets": 20},
    "1R": {"stem": "20251019_obihiro_01_2000k", "window": (42, 142), "sheets": 25},
}
TOP_H = 226  # 境の線は y 226〜241(1280×720、2 本とも 11/17 に確かめた)。全景はその上の y 0〜225
ROWS_PER_SHEET = 4
GRID = 0.25  # 細かい絵のきざみの最小
LABEL_H = 18
MAX_PIXELS = 1_150_000  # 1 枚の絵の上限(読み手に縮められずに届く大きさ)。粗い絵は 4 段の決めを優先して少し越える
MAX_SIDE = 1568
MAX_FINE_FRAMES = 64
SCALES = (1.0, 1.5, 2.0, 3.0, 4.0)
MS_TOL = 1.5  # コマの時刻とコマ番号 ÷ fps の差の許し(ms)

FIELDS = ("arrive", "climb_start", "stops", "over")
TIME_FIELDS = ("arrive", "climb_start", "over")
NULL_REASONS = ("画面の外", "重なって見えない", "誰か分からない", "窓の前後")
IDENTS = ("高", "低")
READER_RE = re.compile(r"^[a-z][a-z0-9_]{0,15}$")


class Stop(Exception):
    """絵を出さずに止める。"""


def frame_index(t: float, fps: float) -> int:
    """時刻 → コマ番号。決まった丸め(切り捨て)。0.25 秒は 30 fps で 7.5 コマなので、.25・.75 の絵は少し前のコマになる。
    絵には本当のコマの時刻(コマ番号 ÷ fps)を書く。"""
    return math.floor(t * fps + 1e-6)


def on_grid(x: float, g: float) -> bool:
    return abs(x / g - round(x / g)) < 1e-9


def wide_dir(race: str) -> Path:
    return LOOK / RACES[race]["stem"] / "wide"


def video_path(race: str) -> Path:
    return VIDEO_DIR / f"{RACES[race]['stem']}.ts"


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ---- コマを順に読む ------------------------------------------------------------------------------------------------
def read_frames(video: Path, times: list[float], keep) -> tuple[float, list[dict]]:
    """動画の頭から順に読み、times の各時刻のコマを keep(img) にかけて返す。時刻で飛ばない。

    確かめ(崩れたら Stop): コマの時刻が増え続け、コマ番号 ÷ fps と MS_TOL 以内・欲しいコマが全部ある・
    出す絵(コマ全体)の sha256 がどれも違う・時刻の順にコマ番号が増える。
    """
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise Stop(f"{video} を開けない")
    fps = cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0:
        raise Stop("fps が読めない")
    ks = [frame_index(t, fps) for t in times]
    if any(b <= a for a, b in zip(ks, ks[1:])):
        raise Stop("時刻の順にコマ番号が増えない(時刻の並びかきざみが細かすぎる)")
    want = {k: i for i, k in enumerate(ks)}
    last = ks[-1]
    got: dict[int, dict] = {}
    k, prev_ms = 0, -1.0
    try:
        while k <= last:
            if not cap.grab():
                break
            ms = cap.get(cv2.CAP_PROP_POS_MSEC)
            if ms <= prev_ms or abs(ms - k * 1000.0 / fps) > MS_TOL:
                raise Stop(f"コマ {k} の時刻 {ms:.1f}ms がコマ番号 ÷ fps({k * 1000.0 / fps:.1f}ms)と合わない")
            prev_ms = ms
            if k in want:
                ok, img = cap.retrieve()
                if not ok or img is None:
                    raise Stop(f"コマ {k} を取り出せない")
                got[k] = {"t": times[want[k]], "k": k, "t_real": round(k / fps, 3),
                          "sha": hashlib.sha256(img.tobytes()).hexdigest(), "shape": list(img.shape), **keep(img)}
            k += 1
    finally:
        cap.release()
    miss = [x for x in ks if x not in got]
    if miss:
        raise Stop(f"動画の終わりまでに出てこないコマがある({len(miss)} 個、最初 {miss[0]})")
    out = [got[x] for x in ks]
    shas = [x["sha"] for x in out]
    if len(set(shas)) != len(shas):
        dup = [out[i]["t"] for i in range(len(out)) if shas.count(shas[i]) > 1]
        raise Stop(f"同じ絵のコマがある(時刻 {dup[:6]})。この範囲は絵にしない")
    return fps, out


_SPLIT = []


def split_line(img) -> bool:
    """上下 2 分割の境の線があるか(phase269 の窓と同じ決め。frames.split_present)。"""
    if not _SPLIT:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from frames import split_present

        _SPLIT.append(split_present)
    return bool(_SPLIT[0](img))


def video_size(video: Path) -> tuple[int, int]:
    import cv2

    cap = cv2.VideoCapture(str(video))
    try:
        if not cap.isOpened():
            raise Stop(f"{video} を開けない")
        return int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        cap.release()


# ---- 絵を組む ------------------------------------------------------------------------------------------------------
def labeled(img, text: str):
    import cv2
    import numpy as np

    strip = np.zeros((LABEL_H, img.shape[1], 3), np.uint8)
    cv2.putText(strip, text, (4, LABEL_H - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1, cv2.LINE_AA)
    return np.vstack([strip, img])


def tile_text(x: dict) -> str:
    return f"{x['t_real']:.2f}s" + ("" if x.get("line", True) else "  NO SPLIT LINE")


def write_png(path: Path, img) -> None:
    import cv2

    if not cv2.imwrite(str(path), img):
        raise Stop(f"{path} を書けない")


def cmd_coarse(a) -> int:
    import numpy as np

    r = RACES[a.race]
    s, e = r["window"]
    secs = [float(t) for t in range(s, e)]
    n_sheets = math.ceil(len(secs) / ROWS_PER_SHEET)
    if n_sheets != r["sheets"]:
        raise Stop(f"粗い絵の枚数が {n_sheets} 枚で、設計の {r['sheets']} 枚と違う")
    out = wide_dir(a.race) / "coarse"
    if out.exists() and any(out.iterdir()):
        raise Stop(f"{out} に絵がある(作り直さない)")
    fps, fr = read_frames(video_path(a.race), secs, lambda img: {"crop": img[:TOP_H].copy(), "line": split_line(img)})
    out.mkdir(parents=True, exist_ok=True)
    blank = np.zeros((LABEL_H + TOP_H, fr[0]["crop"].shape[1], 3), np.uint8)
    files = []
    for i in range(n_sheets):
        part = fr[i * ROWS_PER_SHEET:(i + 1) * ROWS_PER_SHEET]
        rows = [labeled(x["crop"], tile_text(x)) for x in part]
        rows += [blank] * (ROWS_PER_SHEET - len(rows))
        name = f"coarse_{i:02d}_{part[0]['t_real']:06.2f}-{part[-1]['t_real']:06.2f}.png"
        write_png(out / name, np.vstack(rows))
        files.append(name)
    made = sorted(p.name for p in out.glob("coarse_*.png"))
    if len(made) != r["sheets"]:
        raise Stop(f"できた粗い絵が {len(made)} 枚で、設計の {r['sheets']} 枚と違う")
    manifest = {"race": a.race, "video": video_path(a.race).name, "video_sha256": sha_file(video_path(a.race)),
                "fps": fps, "window": [s, e], "top_h": TOP_H, "frame_rule": "floor(t*fps)・頭から順に読む",
                "wide_py_sha256": sha_file(Path(__file__)), "created_at": datetime.now().isoformat(timespec="seconds"),
                "frames": [{k: x[k] for k in ("t", "k", "t_real", "sha", "line")} for x in fr],
                "no_line": [x["t_real"] for x in fr if not x["line"]],
                "files": {n: sha_file(out / n) for n in files}}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"race": a.race, "sheets": len(files), "frames": len(fr), "no_line": manifest["no_line"],
                      "out": str(out), "manifest_sha256": sha_file(out / "manifest.json")}, ensure_ascii=False))
    return 0


def parse_region(text: str, w: int, h: int) -> tuple[int, int, int, int]:
    if text == "top":
        return 0, 0, w, TOP_H
    if text == "full":
        return 0, 0, w, h
    try:
        x0, y0, x1, y1 = (int(v) for v in text.split(","))
    except ValueError:
        raise Stop("--region は top・full・x0,y0,x1,y1(整数)のどれか")
    if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
        raise Stop(f"--region が画面({w}×{h})の外か、大きさが 0")
    return x0, y0, x1, y1


def fine_times(t0: float, t1: float, step: float, window: tuple[int, int]) -> list[float]:
    s, e = window
    if not (on_grid(t0, GRID) and on_grid(t1, GRID) and on_grid(step, GRID)) or step < GRID:
        raise Stop(f"--t0・--t1・--step は {GRID} 秒きざみ(step は {GRID} 以上)")
    if not (s <= t0 <= t1 < e):
        raise Stop(f"時刻は窓 {s}〜{e} 秒(終わりの秒は含まない)の中で、t0 ≦ t1")
    n = int(round((t1 - t0) / step)) + 1
    if n > MAX_FINE_FRAMES:
        raise Stop(f"1 回の絵は {MAX_FINE_FRAMES} コマまで({n} コマになる)。範囲を分けるか step を大きく")
    return [round(t0 + i * step, 2) for i in range(n) if t0 + i * step <= t1 + 1e-9]


def layout(tile_w: int, tile_h: int, n: int) -> tuple[int, int]:
    """1 枚あたりの列と行。1 枚が MAX_SIDE・MAX_PIXELS に収まるように。"""
    if tile_w > MAX_SIDE or tile_h > MAX_SIDE or tile_w * tile_h > MAX_PIXELS:
        raise Stop(f"1 コマの絵が {tile_w}×{tile_h} で大きすぎる。--scale を下げるか --region を狭く")
    cols = max(1, min(n, MAX_SIDE // tile_w, MAX_PIXELS // (tile_w * tile_h)))
    rows = max(1, min(math.ceil(n / cols), MAX_SIDE // tile_h, MAX_PIXELS // (tile_w * tile_h * cols)))
    return cols, rows


def cmd_fine(a) -> int:
    import cv2
    import numpy as np

    if not READER_RE.match(a.reader):
        raise Stop("--reader は英小文字で始まる短い名前(英小文字・数字・_)")
    if a.scale not in SCALES:
        raise Stop(f"--scale は {SCALES} のどれか")
    r = RACES[a.race]
    times = fine_times(a.t0, a.t1, a.step, r["window"])
    x0, y0, x1, y1 = parse_region(a.region, *video_size(video_path(a.race)))
    tw, th = int(round((x1 - x0) * a.scale)), int(round((y1 - y0) * a.scale))
    cols, rows = layout(tw, th + LABEL_H, len(times))  # 大きすぎる指定は読む前に断る

    def keep(img):
        crop = img[y0:y1, x0:x1]
        if a.scale != 1.0:
            crop = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_CUBIC)
        return {"crop": crop, "line": split_line(img)}

    _fps, fr = read_frames(video_path(a.race), times, keep)
    tiles = [labeled(x["crop"], tile_text(x)) for x in fr]
    out = wide_dir(a.race) / f"fine_{a.reader}"
    out.mkdir(parents=True, exist_ok=True)
    log = out / "log.jsonl"
    n_req = (sum(1 for _ in log.open(encoding="utf-8")) if log.exists() else 0) + 1
    per = cols * rows
    files = []
    for p in range(math.ceil(len(tiles) / per)):
        part = tiles[p * per:(p + 1) * per]
        part += [np.zeros_like(tiles[0])] * (math.ceil(len(part) / cols) * cols - len(part))
        grid = np.vstack([np.hstack(part[i:i + cols]) for i in range(0, len(part), cols)])
        name = f"{n_req:03d}_{fr[0]['t_real']:06.2f}-{fr[-1]['t_real']:06.2f}_p{p + 1}.png"
        write_png(out / name, grid)
        files.append(name)
    entry ={"n": n_req, "at": datetime.now().isoformat(timespec="seconds"), "race": a.race, "reader": a.reader,
             "t0": a.t0, "t1": a.t1, "step": a.step, "region": [x0, y0, x1, y1], "region_arg": a.region, "scale": a.scale,
             "frames": [{k: x[k] for k in ("t", "k", "t_real")} for x in fr], "files": files,
             "wide_py_sha256": sha_file(Path(__file__))}
    with log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps({"n": n_req, "frames": len(fr), "files": [str(out / f) for f in files]}, ensure_ascii=False))
    return 0


# ---- 読みのファイルの形(線は持たない) -------------------------------------------------------------------------------
def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_read(obj, race: str | None = None, reader: str | None = None) -> list[str]:
    """読みのファイルの形の問題の一覧(空なら OK)。線・頭数は見ない。"""
    bad: list[str] = []
    if not isinstance(obj, dict):
        return ["一番外が {} でない"]
    rc, rd = obj.get("race"), obj.get("reader")
    if rc not in RACES:
        return [f"race は {list(RACES)} のどれか"]
    if race is not None and rc != race:
        bad.append(f"race が {race} でない")
    if not isinstance(rd, str) or not READER_RE.match(rd):
        bad.append("reader は英小文字で始まる短い名前")
    elif reader is not None and rd != reader:
        bad.append(f"reader が {reader} でない")
    horses = obj.get("horses")
    if not isinstance(horses, list):
        return bad + ["horses が [] でない"]
    s, e = RACES[rc]["window"]
    seen: set[int] = set()
    for i, h in enumerate(horses):
        at = f"horses[{i}]"
        if not isinstance(h, dict):
            bad.append(f"{at} が {{}} でない")
            continue
        num, ident = h.get("horse_number"), h.get("ident")
        if num is not None and not (isinstance(num, int) and not isinstance(num, bool) and 1 <= num <= 18):
            bad.append(f"{at} horse_number は 1〜18 の整数か null")
            num = None
        if ident not in IDENTS:
            bad.append(f"{at} ident は 高 か 低")
        if h.get("horse_number") is None and ident == "高":
            bad.append(f"{at} 馬番が null なら ident は 低")
        if num is not None:
            if num in seen:
                bad.append(f"{at} 馬番 {num} が 2 回出る")
            seen.add(num)
        for f in TIME_FIELDS:
            v = h.get(f, "missing")
            if v == "missing":
                bad.append(f"{at} {f} が無い(読めないなら null)")
            elif v is not None and not (_is_num(v) and on_grid(v, 0.5) and s <= v < e):
                bad.append(f"{at} {f} は 0.5 秒きざみで窓 {s}〜{e} 秒の中か null")
        st, ss = h.get("stops", "missing"), h.get("stop_seconds", "missing")
        if st == "missing" or ss == "missing":
            bad.append(f"{at} stops・stop_seconds が無い(読めないなら null)")
        elif st is None:
            if ss is not None:
                bad.append(f"{at} stops が null なら stop_seconds も null")
        elif not (isinstance(st, int) and not isinstance(st, bool) and st >= 0):
            bad.append(f"{at} stops は 0 以上の整数か null")
        elif not (_is_num(ss) and on_grid(ss, 0.5)):
            bad.append(f"{at} stop_seconds は 0.5 秒きざみ")
        elif st == 0 and ss != 0:
            bad.append(f"{at} stops が 0 なら stop_seconds は 0")
        elif st > 0 and ss < 2 * st:
            bad.append(f"{at} 1 回の止まりは 2 秒以上なので stop_seconds ≧ 2 × stops")
        ar, cs, ov = (h.get(f) if _is_num(h.get(f)) else None for f in TIME_FIELDS)
        if ar is not None and cs is not None and ar > cs:
            bad.append(f"{at} 着いた時刻が登り始めた時刻より後")
        if cs is not None and ov is not None and cs >= ov:
            bad.append(f"{at} 越えた時刻が登り始めた時刻より後でない")
        if (cs is not None and ov is not None and isinstance(st, int) and st > 0 and _is_num(ss)
                and ss > ov - cs):
            bad.append(f"{at} stop_seconds が 越えた − 登り始めた より長い")
        why = h.get("why_null", {})
        if not isinstance(why, dict):
            bad.append(f"{at} why_null が {{}} でない")
            why = {}
        for f in FIELDS:
            v = h.get(f)
            if v is None and why.get(f) not in NULL_REASONS:
                bad.append(f"{at} {f} が null なのに why_null の理由が無い({'・'.join(NULL_REASONS)} のどれか)")
            if v is not None and f in why:
                bad.append(f"{at} {f} は読めているのに why_null に理由がある")
        extra = set(why) - set(FIELDS)
        if extra:
            bad.append(f"{at} why_null の項目は {FIELDS} だけ")
    return bad


def cmd_check(a) -> int:
    p = Path(a.file)
    hit = [(k, p.name[len("read_"):-len(f"_{v['stem']}.json")]) for k, v in RACES.items()
           if p.name.startswith("read_") and p.name.endswith(f"_{v['stem']}.json")]
    if not hit or not READER_RE.match(hit[0][1]):
        print(json.dumps({"ok": False, "problems": ["ファイル名は read_<読み手>_<名前>.json(名前は動画の名前)"]},
                         ensure_ascii=False))
        return 1
    race, reader = hit[0]
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as ex:
        print(json.dumps({"ok": False, "problems": [f"JSON として読めない({type(ex).__name__})"]}, ensure_ascii=False))
        return 1
    bad = validate_read(obj, race=race, reader=reader)
    print(json.dumps({"ok": not bad, "problems": bad, "sha256": sha_file(p) if not bad else None}, ensure_ascii=False,
                     indent=1))
    return 0 if not bad else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase278 の絵の道具(設計 3 章)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("coarse")
    p.add_argument("--race", required=True, choices=list(RACES))
    p = sub.add_parser("fine")
    p.add_argument("--race", required=True, choices=list(RACES))
    p.add_argument("--reader", required=True)
    p.add_argument("--t0", type=float, required=True)
    p.add_argument("--t1", type=float, required=True)
    p.add_argument("--step", type=float, default=GRID)
    p.add_argument("--region", default="top")
    p.add_argument("--scale", type=float, default=2.0)
    p = sub.add_parser("check")
    p.add_argument("--file", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd in ("coarse", "fine"):
            sys.path.insert(0, str(ROOT / "scripts"))
            from paddock import guard

            guard.lower_priority()
        return {"coarse": cmd_coarse, "fine": cmd_fine, "check": cmd_check}[a.cmd](a)
    except Stop as ex:
        print(json.dumps({"stop": str(ex)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
