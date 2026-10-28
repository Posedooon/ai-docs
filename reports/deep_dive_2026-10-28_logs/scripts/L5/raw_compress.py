"""0B41 の生のファイル(読むだけ)を 300 件抜き出して zlib/lzma で圧縮した大きさの比を見る(backup の大きさの見込み)。中身は出さない。"""
import os, glob, random, zlib, lzma, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
BASE = r"C:/Users/kudou/競馬AI/data/raw/jravan/odds_ts"
files = [f for f in glob.glob(os.path.join(BASE, "*", "*.txt"))]
random.seed(0)
sample = random.sample(files, min(300, len(files)))
raw = b"".join(open(f, "rb").read() for f in sample)
z = zlib.compress(raw, 9)
x = lzma.compress(raw, preset=6)
print("txt files total", len(files), "sample", len(sample), "raw MB", round(len(raw) / 2**20, 2),
      "zlib ratio", round(len(z) / len(raw), 3), "lzma ratio", round(len(x) / len(raw), 3))
tot = sum(os.path.getsize(f) for f in files)
print("all txt MB", round(tot / 2**20, 1), "-> zlib est MB", round(tot * len(z) / len(raw) / 2**20, 1), "lzma est MB", round(tot * len(x) / len(raw) / 2**20, 1))
