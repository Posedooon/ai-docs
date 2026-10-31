"""生のファイル(.txt)を gzip にして場所を空ける(2026-10-31、phase163 の 0B41 backfill の前の容量の確保)。

使い方: python scripts/jvodds/gz_raw.py DIR [--min-age-min 60] [--dry]
 - DIR の下(再帰)の *.txt を *.txt.gz にし、gz を読み戻して sha256 が元と一致したら元を消す(fetch_o2.gzip_raw と同じ守り)。
 - 更新時刻が min-age より新しい物は飛ばす(取得中のファイルを触らない)。既に .gz がある物は読み戻しの sha が一致すれば元を消すだけ。
 - 一致しなければ、作った gz は消してそこで止まる(元は残る)。内容は変えないので DB の src_sha256(本文の sha)はそのまま使える。
 - *.summary.json 等は触らない。要約(件数・バイト数だけ)を reports/phase163_logs/gz_raw_<stamp>.json に書く。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG = ROOT / "reports" / "phase163_logs"
CHUNK = 1 << 20


def sha_of(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def sha_of_gz(gz: Path) -> str:
    h = hashlib.sha256()
    with gzip.open(gz, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def gz_one(txt: Path) -> tuple[str, int, int]:
    """1 本を gz にして元を消す。戻り値 (状態, 元のバイト数, gz のバイト数)。一致しなければ ValueError(元は残す)。"""
    gz = txt.with_name(txt.name + ".gz")
    before = txt.stat().st_size
    sha = sha_of(txt)
    if not gz.exists():
        tmp = gz.with_name(gz.name + ".part")
        with txt.open("rb") as src, gzip.open(tmp, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, CHUNK)
        if sha_of_gz(tmp) != sha:
            tmp.unlink()
            raise ValueError(f"gz の読み戻しが元と違う: {txt}")
        tmp.replace(gz)
        state = "gzipped"
    else:
        if sha_of_gz(gz) != sha:
            raise ValueError(f"既にある gz が元と違う(消さない): {txt}")
        state = "already_gz"
    txt.unlink()
    return state, before, gz.stat().st_size


def run(d: Path, min_age_min: float = 60.0, dry: bool = False, now=time.time) -> dict:
    if not d.is_dir():
        raise SystemExit(f"フォルダが無い: {d}")
    cutoff = now() - min_age_min * 60
    st = {"dir": str(d), "min_age_min": min_age_min, "dry": dry, "files": 0, "gzipped": 0, "already_gz": 0, "skipped_young": 0,
          "bytes_before": 0, "bytes_after": 0, "error": None, "started": datetime.now().astimezone().isoformat(timespec="seconds")}
    for txt in sorted(d.rglob("*.txt")):
        st["files"] += 1
        if txt.stat().st_mtime > cutoff:
            st["skipped_young"] += 1
            continue
        if dry:
            st["bytes_before"] += txt.stat().st_size
            continue
        try:
            state, b, a = gz_one(txt)
        except ValueError as e:
            st["error"] = str(e)
            break
        st[state] += 1
        st["bytes_before"] += b
        st["bytes_after"] += a
    st["ended"] = datetime.now().astimezone().isoformat(timespec="seconds")
    st["mb_before"] = round(st["bytes_before"] / 1e6, 1)
    st["mb_after"] = round(st["bytes_after"] / 1e6, 1)
    return st


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dir")
    ap.add_argument("--min-age-min", type=float, default=60.0)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    d = Path(a.dir) if Path(a.dir).is_absolute() else ROOT / a.dir
    out = run(d, a.min_age_min, a.dry)
    LOG.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    (LOG / f"gz_raw_{stamp}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if out["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
