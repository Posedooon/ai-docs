"""レースの格付けの表(phase81、reports/phase81_graded_race_trends_design.md)。

DB の races.grade は空なので、page_cache に保存済みの結果のページ(race/result.html)の格付けのアイコン
Icon_GradeType の番号から race_id → 格付けを作る。新しい取得はしない。DB は読み取り専用で開く。
番号の対応は名前から確認した(1=G1、2=G2、3=G3、15=L、5=OP、10〜12=障害の重賞、16〜18=条件戦の特別)。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "graded_races.json"
ICON = {"1": "G1", "2": "G2", "3": "G3", "15": "L", "5": "OP", "10": "JG1", "11": "JG2", "12": "JG3"}
GRADED = ("G1", "G2", "G3")
_PAT = re.compile(r"RaceName.{0,400}?Icon_GradeType(\d+)", re.S)


def grade_of_page(content: str | None) -> str:
    """結果のページの格付け。アイコンが無い・重賞/L/OP 以外は ""。"""
    m = _PAT.search(content or "")
    return ICON.get(m.group(1), "") if m else ""


def update(conns, path: Path = OUT) -> dict[str, str]:
    """保存済みの表に、まだ読んでいない結果のページだけを足す。{race_id: 格付け or ""}。"""
    grades: dict[str, str] = {}
    if path.exists():
        try:
            grades = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            grades = {}
    added = 0
    for conn in conns:
        if not conn.execute("select 1 from sqlite_master where name='page_cache'").fetchone():
            continue
        keys = [k for (k,) in conn.execute("select cache_key from page_cache where cache_key like '%race/result.html?race_id=%'")]
        for key in keys:
            rid = key.split("race_id=")[1][:12]
            if rid in grades:
                continue
            row = conn.execute("select content from page_cache where cache_key=?", (key,)).fetchone()
            grades[rid] = grade_of_page(row[0] if row else None)
            added += 1
    if added:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(grades, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return grades


def class_of(grade: str | None, conditions: str | None) -> str:
    """前走の格: G1/G2/G3/L・OP/条件(障害の重賞は障害)。"""
    if grade in GRADED:
        return grade
    if grade and grade.startswith("J"):
        return "障害"
    if grade in ("L", "OP") or "オープン" in (conditions or ""):
        return "L・OP"
    return "条件"


def main() -> None:
    conns = [sqlite3.connect(f"file:{(ROOT / n).as_posix()}?mode=ro", uri=True) for n in ("keiba_hist.db", "keiba.db")
             if (ROOT / n).exists()]
    g = update(conns)
    n = {k: sum(1 for v in g.values() if v == k) for k in (*GRADED, "L", "OP")}
    print(f"{OUT}: {len(g)} レース", n)


if __name__ == "__main__":
    sys.exit(main())
