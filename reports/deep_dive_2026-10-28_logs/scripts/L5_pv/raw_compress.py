import lzma, zlib, random
from pathlib import Path

base = Path(r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts")
files = [p for p in base.rglob("*.txt") if p.stat().st_size > 0]
random.seed(1)
sample = random.sample(files, 60)
tot = z = x = 0
for p in sample:
    b = p.read_bytes()
    tot += len(b); z += len(zlib.compress(b, 6)); x += len(lzma.compress(b, preset=6))
alls = sum(p.stat().st_size for p in files)
print("files", len(files), "MiB", round(alls / 2**20, 1), "sample", len(sample), "zlib", round(z / tot, 3), "lzma", round(x / tot, 3),
      "proj lzma MiB", round(alls * x / tot / 2**20))
