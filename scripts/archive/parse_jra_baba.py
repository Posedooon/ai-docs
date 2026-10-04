"""JRA 公式の「含水率・クッション値一覧」PDF(data/jra_baba/年/*.pdf)を読み取り、data/jra_baba/baba.csv に整理する。

- 1行 = 1測定日(金曜の前日測定と、開催日の当日朝の測定)。値が読めない欄は空(推測で埋めない)。
- 競馬場はファイル名(tokyo03 等)、年は PDF の見出し、開催回はファイル名の数字から取る。
- 元の PDF は残す(読み取りの誤りを後から確かめられるように)。
"""

from __future__ import annotations

import csv
import re
import sys
from datetime import date
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]  # scripts/archive/ に移したため(phase30)
SRC = ROOT / "data" / "jra_baba"
OUT = SRC / "baba.csv"
TRACKS = {"sapporo": "01", "hakodate": "02", "fukushima": "03", "niigata": "04", "tokyo": "05",
          "nakayama": "06", "chukyo": "07", "kyoto": "08", "hanshin": "09", "kokura": "10"}
NUM = r"(\d{1,2}\.\d|[-－―]|)"
ROW = re.compile(
    r"^\s*(?:第\s*(?P<day>\d+)日\s+)?(?P<m>\d{1,2})月\s*(?P<d>\d{1,2})日\s+(?P<wd>[月火水木金土日])曜日\s+(?P<rest>.*)$")
TIME = re.compile(r"^\d{1,2}:\d{2}$")
VAL = re.compile(r"^\d{1,2}\.\d$")
FIELDS = ["date", "track_code", "kai", "day", "weekday", "course", "cushion_time", "cushion",
          "moist_time", "turf_moist_goal", "turf_moist_4c", "dirt_moist_goal", "dirt_moist_4c", "source", "raw"]


def parse_rest(rest: str) -> dict | None:
    """使用コース・クッション値の時刻と値・含水率の時刻と4値。並び: [コース] [時刻 値] 時刻 芝G 芝4 ダG ダ4。"""
    toks = rest.split()
    out = {"course": None, "cushion_time": None, "cushion": None, "moist_time": None,
           "turf_moist_goal": None, "turf_moist_4c": None, "dirt_moist_goal": None, "dirt_moist_4c": None}
    if toks and re.fullmatch(r"[A-DＡ-Ｄ]", toks[0]):
        out["course"] = toks.pop(0).translate(str.maketrans("ＡＢＣＤ", "ABCD"))
    times = [i for i, t in enumerate(toks) if TIME.match(t)]
    if not times:
        return None
    if len(times) >= 2:  # クッション値の時刻と値 → 含水率の時刻
        i1, i2 = times[0], times[1]
        vals = [t for t in toks[i1 + 1:i2] if VAL.match(t)]
        out["cushion_time"] = toks[i1]
        out["cushion"] = float(vals[0]) if len(vals) == 1 else None
        moist = toks[i2 + 1:]
        out["moist_time"] = toks[i2]
    else:  # クッション値の測定なし(ダートのみの日など)。時刻は含水率のもの
        moist = toks[times[0] + 1:]
        out["moist_time"] = toks[times[0]]
    mv = [float(t) if VAL.match(t) else None for t in moist]
    if len(mv) == 4:
        out["turf_moist_goal"], out["turf_moist_4c"], out["dirt_moist_goal"], out["dirt_moist_4c"] = mv
    elif len(mv) == 2:  # 芝の含水率がない(芝を使わない開催など)場合はダートの2値とみなさず、記録だけ残す
        return {**out, "_two_moist": mv}
    return out


_Z2H = str.maketrans("０１２３４５６７８９", "0123456789")
OLD_BLOCK = re.compile(r"第[\d０-９]+日.*?（(?P<y>\d{4})年(?P<m>\d{1,2})月(?P<d>\d{1,2})日[～~]")
WD_NAMES = "月火水木金土日"


def parse_old_format(text: str, pdf: Path, track: str, kai: int, problems: list) -> list[dict]:
    """2024年までの形式: 見出し「第１日・第２日（2024年10月4日～6日）」→ 曜日の行 → クッション値の行 → 含水率4行。
    使用コース・測定時刻は載っていない(空のまま)。日付は開始日から1日ずつ割り当て、曜日の一致を確かめる。"""
    lines = [ln.strip() for ln in text.splitlines()]
    out = []
    for i, ln in enumerate(lines):
        bm = OLD_BLOCK.search(ln.translate(_Z2H))
        if not bm:
            continue
        start = date(int(bm.group("y")), int(bm.group("m")), int(bm.group("d")))
        try:
            wds = lines[i + 1].replace("曜日", "").split()
            cush = lines[i + 2].split()
            tg = lines[i + 4].split()[-len(wds):]
            t4 = lines[i + 5].split()[-len(wds):]
            dg = lines[i + 6].split()[-len(wds):]
            d4 = lines[i + 7].split()[-len(wds):]
        except IndexError:
            problems.append((str(pdf), f"ブロックを読めない: {ln}"))
            continue
        if not wds or len(cush) != len(wds) or not lines[i + 3].startswith("場所"):
            problems.append((str(pdf), f"ブロックの形が想定外: {ln} / {lines[i + 1:i + 4]}"))
            continue
        ok = True
        for k, wd in enumerate(wds):
            dt = date.fromordinal(start.toordinal() + k)
            if WD_NAMES[dt.weekday()] != wd:
                problems.append((str(pdf), f"曜日が合わない: {ln} {wd} {dt}"))
                ok = False
                break
        if not ok:
            continue
        num = lambda t: float(t) if VAL.match(t) else None  # noqa: E731
        for k, wd in enumerate(wds):
            dt = date.fromordinal(start.toordinal() + k)
            out.append({"date": dt.isoformat(), "track_code": track, "kai": kai, "day": "", "weekday": wd,
                        "course": None, "cushion_time": None, "cushion": num(cush[k]), "moist_time": None,
                        "turf_moist_goal": num(tg[k]) if k < len(tg) else None, "turf_moist_4c": num(t4[k]) if k < len(t4) else None,
                        "dirt_moist_goal": num(dg[k]) if k < len(dg) else None, "dirt_moist_4c": num(d4[k]) if k < len(d4) else None,
                        "source": f"{pdf.parent.name}/{pdf.name}", "raw": f"{ln} | {wd} {cush[k]}"})
    return out


def main() -> int:
    rows, problems = [], []
    for pdf in sorted(SRC.glob("*/*.pdf")):
        m = re.fullmatch(r"([a-z]+)(\d+)", pdf.stem)
        if not m or m.group(1) not in TRACKS:
            problems.append((str(pdf), "ファイル名が想定外"))
            continue
        text = "\n".join(p.extract_text() or "" for p in PdfReader(pdf).pages)
        if OLD_BLOCK.search(text.translate(_Z2H)) and not ROW.search(text):
            old = parse_old_format(text, pdf, TRACKS[m.group(1)], int(m.group(2)), problems)
            if not old:
                problems.append((str(pdf), "旧形式で行が0件"))
            rows.extend(old)
            continue
        ym = re.search(r"(\d{4})年\s*(\d+)回", text)
        if not ym:
            problems.append((str(pdf), "見出しの年を読めない"))
            continue
        year, kai = int(ym.group(1)), int(m.group(2))
        if int(ym.group(2)) != kai:
            problems.append((str(pdf), f"開催回の不一致(見出し {ym.group(2)} / ファイル {kai})"))
        n_rows = 0
        for line in text.splitlines():
            rm = ROW.match(line)
            if not rm:
                continue
            rest = parse_rest(rm.group("rest"))
            if rest is None or "_two_moist" in rest:
                problems.append((str(pdf), f"行を読めない: {line.strip()}"))
                continue
            rows.append({"date": date(year, int(rm.group("m")), int(rm.group("d"))).isoformat(),
                         "track_code": TRACKS[m.group(1)], "kai": kai, "day": rm.group("day") or "",
                         "weekday": rm.group("wd"), **rest, "source": f"{pdf.parent.name}/{pdf.name}", "raw": line.strip()})
            n_rows += 1
        if n_rows == 0:
            problems.append((str(pdf), "行が0件"))
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["date"], r["track_code"])):
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in FIELDS})
    print(f"行 {len(rows)} / PDF {len(list(SRC.glob('*/*.pdf')))} / 問題 {len(problems)}")
    for p in problems[:30]:
        print("  ", p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
