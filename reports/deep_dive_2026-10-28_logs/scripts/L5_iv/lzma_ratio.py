"""読むだけ: 0B41 の生のファイルの無作為 300 本(.txt)と 300 本(.json)を lzma で固めたときの比(メモリの中だけ。書き出さない)。"""
import lzma
import random
from pathlib import Path

BASE = Path(r"C:\Users\kudou\競馬AI\data\raw\jravan\odds_ts")
txt = [p for p in BASE.rglob("*.txt")]
js = [p for p in BASE.rglob("*.json")]
random.seed(0)
for name, pool in (("txt", txt), ("json", js)):
    s = random.sample(pool, min(300, len(pool)))
    raw = b"".join(p.read_bytes() for p in s)
    comp = lzma.compress(raw, preset=6)
    tot = sum(p.stat().st_size for p in pool)
    print(name, "files", len(pool), "total_MiB", round(tot / 2**20, 1), "sample_MiB", round(len(raw) / 2**20, 2),
          "ratio", round(len(comp) / len(raw), 4), "est_total_MiB", round(tot * len(comp) / len(raw) / 2**20, 1))
