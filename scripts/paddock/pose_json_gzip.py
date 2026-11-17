"""関節の調整前の JSON(D のパドックの pose/<日>/*_before_adapt.json)を gzip で縮める(ユーザー 11/14「何かで使うの?
使わないなら圧縮して良い」。STATUS 5 章・メモリ disk-usage-2026-11-13)。11/17 に 1 回目、3b が終わる 12 月中ごろにもう 1 回。

  python scripts/paddock/pose_json_gzip.py pack [--until 21:00]   縮めて読み戻しで確かめる(元は消さない)。1 本ごとに sha を記録
  python scripts/paddock/pose_json_gzip.py drop [--until 21:00]   元と gz を読み直して確かめてから元を消す(ユーザーの OK の後だけ)
  python scripts/paddock/pose_json_gzip.py status

- 記録 logs/paddock/pose_gzip.jsonl(追記だけ): pack = {path, size, sha256, gz_size, gz_sha256}、drop = {path, sha256}。
- 守り: 動画がまだ raw に残っている分(夜の処理の途中)は触らない。夜のパドックの処理(21:30〜)の前の --until で止まる。
  D の空きが MIN_FREE_GB を切ったら止まる。gz は一時のファイルに書いて読み戻し、元と同じ中身のときだけ置き換える。
- この JSON を読むコードは無い(11/14・11/17 に scripts・src・tools を grep。取得の続きの見分けは h5 だけ)。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PADDOCK = Path(r"D:\keiba_paddock")
POSE, RAW = PADDOCK / "pose", PADDOCK / "raw"
LOG = ROOT / "logs" / "paddock" / "pose_gzip.jsonl"
SUFFIX = "_before_adapt.json"
MIN_FREE_GB = 20.0


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def stem_of(p: Path) -> str:
    return p.name[:p.name.index("_superanimal")] if "_superanimal" in p.name else p.name[: -len(SUFFIX)]


def video_left(p: Path) -> bool:
    """同じ名前の動画がまだ raw に残っているか(夜の処理の途中 = 触らない)。"""
    return (RAW / p.parent.name / f"{stem_of(p)}.mp4").exists()


def log_rows(log: Path = LOG) -> list[dict]:
    if not log.exists():
        return []
    out = []
    for ln in log.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def append(row: dict, log: Path = LOG) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _late(until: str) -> bool:
    hh, mm = map(int, until.split(":"))
    t = datetime.now()
    return (t.hour, t.minute) >= (hh, mm)


def _free_gb() -> float:
    return shutil.disk_usage(str(PADDOCK)).free / 1024 ** 3


def pack(until: str = "21:00") -> dict:
    done = {r["path"] for r in log_rows() if r.get("op") == "pack"}
    c = {"packed": 0, "skip_video": 0, "skip_done": 0, "bytes": 0, "gz_bytes": 0, "stop": None}
    for p in sorted(POSE.rglob(f"*{SUFFIX}")):
        rel = p.relative_to(PADDOCK).as_posix()
        gz = p.with_name(p.name + ".gz")
        if rel in done and gz.exists():
            c["skip_done"] += 1
            continue
        if video_left(p):
            c["skip_video"] += 1
            continue
        if _late(until):
            c["stop"] = f"{until} になった"
            break
        if _free_gb() < MIN_FREE_GB:
            c["stop"] = f"D の空きが {MIN_FREE_GB} GB を切った"
            break
        data = p.read_bytes()
        comp = gzip.compress(data, compresslevel=6, mtime=0)
        tmp = gz.with_name(gz.name + ".tmp")
        tmp.write_bytes(comp)
        back = tmp.read_bytes()
        if sha(gzip.decompress(back)) != sha(data) or sha(back) != sha(comp):
            tmp.unlink(missing_ok=True)
            c["stop"] = f"読み戻しが違う: {rel}"
            break
        os.replace(tmp, gz)
        append({"op": "pack", "path": rel, "size": len(data), "sha256": sha(data), "gz_size": len(comp), "gz_sha256": sha(comp),
                "at": datetime.now().isoformat(timespec="seconds")})
        c["packed"] += 1
        c["bytes"] += len(data)
        c["gz_bytes"] += len(comp)
    return c


def drop(until: str = "21:00") -> dict:
    """pack の行のある元を、元の sha と gz の中身を読み直して確かめてから消す。"""
    rows = log_rows()
    dropped = {r["path"] for r in rows if r.get("op") == "drop"}
    c = {"dropped": 0, "skip_video": 0, "missing": 0, "mismatch": 0, "freed": 0, "stop": None}
    for r in (r for r in rows if r.get("op") == "pack" and r["path"] not in dropped):
        p = PADDOCK / r["path"]
        gz = p.with_name(p.name + ".gz")
        if not p.exists() or not gz.exists():
            c["missing"] += 1
            continue
        if video_left(p):
            c["skip_video"] += 1
            continue
        if _late(until):
            c["stop"] = f"{until} になった"
            break
        data, comp = p.read_bytes(), gz.read_bytes()
        if sha(data) != r["sha256"] or sha(comp) != r["gz_sha256"] or sha(gzip.decompress(comp)) != r["sha256"]:
            c["mismatch"] += 1
            continue
        p.unlink()
        append({"op": "drop", "path": r["path"], "sha256": r["sha256"], "at": datetime.now().isoformat(timespec="seconds")})
        c["dropped"] += 1
        c["freed"] += len(data)
    return c


def status() -> dict:
    rows = log_rows()
    js = list(POSE.rglob(f"*{SUFFIX}"))
    gzs = list(POSE.rglob(f"*{SUFFIX}.gz"))
    packs = [r for r in rows if r.get("op") == "pack"]
    return {"json": len(js), "json_gb": round(sum(p.stat().st_size for p in js) / 1024 ** 3, 2), "gz": len(gzs),
            "gz_gb": round(sum(p.stat().st_size for p in gzs) / 1024 ** 3, 2), "packed_rows": len(packs),
            "dropped_rows": sum(1 for r in rows if r.get("op") == "drop"), "video_left": sum(1 for p in js if video_left(p)),
            "free_gb": round(_free_gb(), 1)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="関節の調整前の JSON を gzip で縮める")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("pack", "drop"):
        sub.add_parser(name).add_argument("--until", default="21:00")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    out = {"pack": lambda: pack(a.until), "drop": lambda: drop(a.until), "status": status}[a.cmd]()
    if a.cmd != "status":
        out["gb"] = round(out.get("bytes", out.get("freed", 0)) / 1024 ** 3, 2)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
