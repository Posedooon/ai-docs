"""phase130 段 3 の試し: 速報レース情報(0B15、取れなければ 0B12)を開催日単位で 1 回取り、RA レコードの発走時刻だけを報告する。

使い方: python scripts/jvodds/probe_post.py 20200105 [0B15|0B12]
守り: JV-Link の排他(jvlink.lock)と調教の枠は fetch.py と同じ。読むのは RA の種別・データ区分・作成日・年月日場回日R・発走時刻(874〜877)・変更前(878〜881)だけ。
SE・HR の行は種別を数えるだけで中身を読まない。生のファイルは data/raw/jravan/race_post/probe_*.txt(git の外)。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds.fetch import PS32, PS_SCRIPT, Lock, wait_for_training_slot  # noqa: E402

RA_LEN = 1272


def parse_ra(rec: bytes) -> dict:
    """RA の発走時刻の周りだけ(位置は JV-Data 4901 の RA の表、1 始まり → 0 始まり)。891 以降(ラップ・着順)は読まない。"""
    d = lambda a, b: rec[a:b].decode("cp932", "replace")  # noqa: E731
    return {"kind": d(2, 3), "made_on": d(3, 11), "race": d(11, 27), "post": d(873, 877), "post_prev": d(877, 881), "len": len(rec)}


def main(argv: list[str]) -> int:
    key = argv[1]
    spec = argv[2] if len(argv) > 2 else "0B15"
    out = ROOT / "data" / "raw" / "jravan" / "race_post"
    out.mkdir(parents=True, exist_ok=True)
    raw = out / f"probe_{spec}_{key}.txt"
    summary = out / f"probe_{spec}_{key}.summary.json"
    if raw.exists():
        raise SystemExit(f"既にある: {raw}(上書きしない)")
    with Lock():
        wait_for_training_slot()
        cmd = [PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT),
               "-Key", key, "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", spec, "-BufSize", "2048"]
        subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    s = json.loads(summary.read_text(encoding="utf-8")) if summary.exists() else {"exception": "summary なし"}
    print("summary:", json.dumps(s, ensure_ascii=False))
    if not raw.exists():
        return 1
    kinds: dict[str, int] = {}
    ra = []
    for line in raw.read_bytes().split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        _fname, rec = line.split(b"\t", 1)
        t = rec[:2].decode("cp932", "replace")
        kinds[t] = kinds.get(t, 0) + 1
        if t == "RA":
            ra.append(parse_ra(rec))
    print("record kinds:", kinds)
    print("RA rows:", len(ra), "len ok:", all(r["len"] == RA_LEN for r in ra))
    for r in ra:
        print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
