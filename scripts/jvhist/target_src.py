"""TARGET の手元の SE_DATA・ES_DATA(JV-Data の生の RA・SE・HR)を既存の raw の形に写して取り込む(phase163 設計 §8 D8〜D13)。

使い方(各 1 回。実行の直前にユーザーの明示の承認が要る):
  python scripts/jvhist/target_src.py form   D11: 2012・2013(ブロックの外)→ keiba_jv_hist_form.db。形の検査(件数・bad=0 だけ)
  python scripts/jvhist/target_src.py dev    D12: 2021〜2024 → keiba_jv_hist_dev.db(match_check・h116_dev_effect の入力)
  python scripts/jvhist/target_src.py main   D13: 登録の時の写し(data/raw/jravan/target_snapshot)から 2012〜2019 → keiba_jv_hist.db
  --part se|es|all  se = SE_DATA(SR=RA・SU=SE・SH=HR、中央の成績版)、es = ES_DATA(LR=RA・LU=SE の区分 A 地方、FS = 区分 B 海外。
                    中央馬の馬柱としての地方・海外の走。R4 と「前走が地方なら R2・R3 は判定しない」に要る)。既定 all
  --no-load  写すだけ(load は後で scripts/jvhist/load.py)
  --force    TFJV.EXE の実行中でも始める(普段は使わない)

守り: C:\\TFJV は読むだけ(書かない・TARGET は止めない)。TFJV.EXE が動いていれば(か確かめられなければ)始めない。
form・dev の年はブロック(2014〜2019)に掛からない。main は登録(registration.json の target_snapshot と台帳の行)が無ければ始めない。
ブロックの年のフォルダは登録(retro_common.register → snapshot)までプロジェクトは開かない(sha も取らない)。
空白行(全部スペース)は数えて捨てる。それ以外の読めない行が 1 つでもあれば止まる(古い年の形の違いを捕まえる)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

SRC = Path(r"C:\TFJV\SE_DATA")
SRC_ES = Path(r"C:\TFJV\ES_DATA")
SNAPSHOT = ROOT / "data" / "raw" / "jravan" / "target_snapshot"
RAW_DIR = ROOT / "data" / "raw" / "jravan" / "race_hist"
LOG = ROOT / "reports" / "phase163_logs"
REG = LOG / "registration.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase163 過去ブロックの登録の行"
PARTS = {"se": ("SR", "SU", "SH"), "es": ("LR", "FS", "LU")}  # 部 → 接頭辞(RA → SE の順)
KEEP_TYPES = {b"RA", b"SE", b"HR"}
BLOCK_YEARS = range(2014, 2020)
SNAPSHOT_YEARS = tuple(range(2012, 2020))
MODES = {
    "form": {"years": (2012, 2013), "db": "keiba_jv_hist_form.db", "from_snapshot": False},
    "dev": {"years": (2021, 2022, 2023, 2024), "db": "keiba_jv_hist_dev.db", "from_snapshot": False},
    "main": {"years": SNAPSHOT_YEARS, "db": "keiba_jv_hist.db", "from_snapshot": True},
}


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def part_src(part: str) -> Path:
    return SRC if part == "se" else SRC_ES


def target_running(run=subprocess.run) -> bool | None:
    """TARGET(TFJV.EXE)が動いているか(読み取りだけ、止めない)。確かめられなければ None。"""
    try:
        out = run(["tasklist", "/FI", "IMAGENAME eq TFJV.EXE", "/NH"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return "TFJV.EXE" in (out or "").upper()


def year_files(base: Path, year: int, prefixes: tuple[str, ...] = PARTS["se"]) -> list[Path]:
    d = base / str(year)
    if not d.is_dir():
        raise SystemExit(f"{year} のフォルダが無い: {d}")
    files = sorted((p for pre in prefixes for p in d.glob(f"{pre}*.DAT")), key=lambda p: (prefixes.index(p.name[:2]), p.name))
    if not files:
        raise SystemExit(f"{year} に {'/'.join(prefixes)} が無い: {d}")
    return files


def file_meta(p: Path, data: bytes | None = None) -> dict:
    """sha256・サイズ・mtime だけ(中身は読み解かない)。"""
    data = p.read_bytes() if data is None else data
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
            "mtime": datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec="seconds")}


def convert(files: list[Path], out: Path) -> dict:
    """行を `ファイル名<TAB>レコード`(CRLF 抜き)に写す。空白行は捨てる。読めない行があれば出力を消して止まる。"""
    if out.exists():
        raise SystemExit(f"写しが既にある(上書きしない): {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    st: Counter = Counter()
    by_type: Counter = Counter()
    srcs, bad = [], []
    with out.open("wb") as w:
        for f in files:
            data = f.read_bytes()
            srcs.append({"name": f.name, **file_meta(f, data)})
            lines = data.split(b"\n")
            if lines and lines[-1] == b"":
                lines.pop()
            for i, line in enumerate(lines):
                line = line.rstrip(b"\r")
                st["lines"] += 1
                if not line:
                    st["empty"] += 1
                    continue
                if not line.strip(b" "):
                    st["blank"] += 1
                    continue
                if line[:2] not in KEEP_TYPES:
                    bad.append(f"{f.name}:{i + 1} {line[:12]!r}")
                    continue
                w.write(f.name.encode("ascii") + b"\t" + line + b"\n")
                st["records"] += 1
                by_type[line[:3].decode("ascii", "replace")] += 1  # 種別 + 区分(RA7・SEA …)
    if bad:
        out.unlink()
        raise SystemExit(f"読めない行が {len(bad)} 行(最初の 3 つ: {bad[:3]})。写しを消して止める")
    return {"sources": srcs, **{k: st[k] for k in ("lines", "empty", "blank", "records")}, "by_type": dict(by_type)}


def snapshot(years: tuple[int, ...] = SNAPSHOT_YEARS, srcs: dict[str, Path] | None = None, dst: Path | None = None) -> dict:
    """登録の時の写し(D13): 両方の部の年のフォルダをバイトのまま写し、sha256 とサイズだけを返す(読み解き・件数は出さない)。"""
    srcs = srcs or {p: part_src(p) for p in PARTS}
    dst = dst or SNAPSHOT
    if dst.exists():
        raise SystemExit(f"写しの置き場が既にある(登録は 1 回): {dst}")
    out: dict = {"dir": _rel(dst), "copied_at": datetime.now().astimezone().isoformat(timespec="seconds"), "parts": {}, "n_files": 0}
    for part, src in srcs.items():
        out["parts"][part] = {}
        for y in years:
            files = year_files(src, y, PARTS[part])
            (dst / part / str(y)).mkdir(parents=True)
            ys = {}
            for f in files:
                to = dst / part / str(y) / f.name
                shutil.copy2(f, to)
                data = to.read_bytes()
                ys[f.name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            out["parts"][part][str(y)] = ys
            out["n_files"] += len(ys)
    return out


def snapshot_free() -> list[str]:
    return [] if not SNAPSHOT.exists() else [f"{_rel(SNAPSHOT)} が既にある"]


def registered_for_main() -> list[str]:
    """main の前の守り。足りない物を返す(空なら通る)。"""
    missing = []
    if not REG.exists():
        missing.append(f"{_rel(REG)} が無い")
    elif "target_snapshot" not in json.loads(REG.read_text(encoding="utf-8")):
        missing.append("registration.json に target_snapshot が無い(写しが終わっていない)")
    if not SNAPSHOT.is_dir():
        missing.append(f"{_rel(SNAPSHOT)} が無い")
    if not LEDGER.exists() or LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        missing.append(f"台帳に「{LEDGER_MARK}」が無い")
    return missing


def run(mode: str, parts: tuple[str, ...] = ("se", "es"), do_load: bool = True, force: bool = False, now=datetime.now,
        run_proc=subprocess.run) -> dict:
    m = MODES[mode]
    if m["from_snapshot"]:
        miss = registered_for_main()
        if miss:
            raise SystemExit("登録が済んでいないので main は始めない: " + "、".join(miss))
        bases = {p: SNAPSHOT / p for p in parts}
    else:
        if any(y in BLOCK_YEARS for y in m["years"]):
            raise SystemExit(f"{mode} がブロックの年に掛かっている(設計の誤り)")
        bases = {p: part_src(p) for p in parts}
        tr = target_running(run_proc)
        if tr is not False and not force:
            raise SystemExit("TARGET(TFJV.EXE)が動いている(か確かめられない)ので始めない(--force で無視)")
    stamp = now().strftime("%Y%m%d%H%M%S")
    summary = LOG / f"target_{mode}_{stamp}.json"
    LOG.mkdir(parents=True, exist_ok=True)
    out: dict = {"mode": mode, "parts": list(parts), "sources": {p: _rel(b) for p, b in bases.items()},
                 "started": now().isoformat(timespec="seconds"), "years": []}

    def save():
        summary.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    conn = None
    if do_load:
        from jvhist import load as L
        conn = L.connect(ROOT / m["db"])
    try:
        for y in m["years"]:
            for part in parts:
                raw = RAW_DIR / (f"{mode}_target_{y}.txt" if part == "se" else f"{mode}_target_{y}_{part}.txt")
                entry = {"year": y, "part": part, "raw": _rel(raw), **convert(year_files(bases[part], y, PARTS[part]), raw)}
                if conn is not None:
                    entry["load"] = L.load_file(conn, raw, f"{y}-01-01", f"{y}-12-31")
                out["years"].append(entry)
                save()
        if conn is not None:
            out["counts"] = L.counts(conn)
            out["bad_total"] = sum(e["load"].get("bad", 0) for e in out["years"])  # load の Counter は 0 の鍵を持たない
    finally:
        if conn is not None:
            conn.close()
    out["ended"] = now().isoformat(timespec="seconds")
    out["summary"] = _rel(summary)
    save()
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=tuple(MODES))
    ap.add_argument("--part", choices=("se", "es", "all"), default="all")
    ap.add_argument("--no-load", action="store_true")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    parts = tuple(PARTS) if a.part == "all" else (a.part,)
    out = run(a.mode, parts=parts, do_load=not a.no_load, force=a.force)
    print(json.dumps({k: v for k, v in out.items() if k != "years"} | {"years": [
        {k: v for k, v in e.items() if k != "sources"} for e in out["years"]]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
