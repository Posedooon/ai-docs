"""phase202: TARGET の手元の競走馬マスタ(UM)を keiba_jv.db の horses_jv・horses_now・horses に入れ、血統とラップの確かめを出す。

使い方:
  uv run python scripts/phase202_masters.py um      C:\\TFJV\\UM_DATA\\{生年}\\UM*.DAT を読むだけで積む(作成日の新しい方で上書き)
  uv run python scripts/phase202_masters.py check   血統の欠けの率・netkeiba の horses との父母の一致率・ラップの合計と勝ちタイムの差
守り: TFJV.EXE の実行中は始めない・読む前後でファイルのサイズと更新時刻が同じ・keiba_jv.db の書き手の lock(jvdata.DbLock)。
要約は reports/phase202_logs/(件数と率だけ。着順・払戻の集計は出さない)。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import jvdata as J  # noqa: E402
from phase197_build_jv_db import read_records, stat_of, target_running  # noqa: E402

UM_DIR = Path(r"C:\TFJV\UM_DATA")
DB = ROOT / "keiba_jv.db"
NK = ROOT / "keiba.db"
LOG = ROOT / "reports" / "phase202_logs"


def um_files(base: Path = UM_DIR) -> list[Path]:
    return sorted(base.glob("*/UM*.DAT"))


def load_um(db: Path = DB, files: list[Path] | None = None) -> dict:
    files = um_files() if files is None else files
    conn = sqlite3.connect(db, isolation_level=None)
    J.init_jv_db(conn)
    counts, st = Counter(), Counter()
    for p in files:
        before = stat_of(p)
        data = p.read_bytes()
        c: dict[str, int] = {}
        conn.execute("BEGIN")
        try:
            for n, rec in read_records(p, data, st):
                try:
                    J.load_record(conn, rec, p.name, c)
                except J.ParseError as exc:
                    raise SystemExit(f"読めない行 {p}:{n}: {exc}")
            if stat_of(p) != before:
                raise SystemExit(f"読んでいる間にファイルが変わった(TARGET の更新中?): {p}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            conn.close()
            raise
        counts.update(c)
    out = {"files": len(files), "lines": st["lines"], "by_type": dict(sorted(counts.items())),
           "horses_jv": conn.execute("SELECT COUNT(*) FROM horses_jv").fetchone()[0],
           "horses_now": conn.execute("SELECT COUNT(*) FROM horses_now").fetchone()[0]}
    conn.execute("INSERT INTO load_log (source, started_at, ended_at, files, counts, ok) VALUES ('target_um',?,?,?,?,1)",
                 (datetime.now().astimezone().isoformat(timespec="seconds"), datetime.now().astimezone().isoformat(timespec="seconds"),
                  json.dumps({"n": len(files)}), json.dumps(out["by_type"])))
    conn.close()
    return out


def _norm(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "").replace(" ", "")


def check(db: Path = DB, nk: Path = NK) -> dict:
    """血統の欠けの率(2020〜の出走馬)・netkeiba の horses と父母の名前の一致率・ラップの合計と勝ちタイムの差(平地)。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    c.execute(f"ATTACH DATABASE 'file:{nk.as_posix()}?mode=ro' AS nk")
    runners = c.execute("SELECT COUNT(DISTINCT e.horse_id), SUM(h.horse_id IS NULL), SUM(h.sire IS NULL) FROM "
                        "(SELECT DISTINCT horse_id FROM entries) e LEFT JOIN horses_jv h USING (horse_id)").fetchone()
    pairs = c.execute("SELECT h.sire, h.dam, n.sire, n.dam FROM horses_jv h JOIN nk.horses n USING (horse_id) "
                      "WHERE n.sire IS NOT NULL OR n.dam IS NOT NULL").fetchall()
    sire_eq = sum(_norm(a) == _norm(b) for a, _x, b, _y in pairs if b)
    dam_eq = sum(_norm(a) == _norm(b) for _x, a, _y, b in pairs if b)
    n_sire, n_dam = sum(1 for p in pairs if p[2]), sum(1 for p in pairs if p[3])
    rows = c.execute("SELECT j.laps, e.time FROM races_jv j JOIN races r USING (race_id) JOIN entries e ON e.race_id = r.race_id "
                     "AND e.finish_position = 1 WHERE r.surface IS NOT NULL AND j.laps IS NOT NULL AND j.holdout = 0 "
                     "AND r.date < '2026-01-01'").fetchall()
    gaps = [abs(sum(json.loads(l)) - t) for l, t in rows if t]
    c.close()
    return {
        "runners": runners[0], "runners_without_master": runners[1], "runners_without_sire": runners[2],
        "nk_overlap": len(pairs), "sire_match": [sire_eq, n_sire], "dam_match": [dam_eq, n_dam],
        "laps_races": len(gaps), "laps_gap_le_0_1": sum(g <= 0.1 + 1e-9 for g in gaps), "laps_gap_le_1": sum(g <= 1 + 1e-9 for g in gaps),
        "laps_gap_max": round(max(gaps), 1) if gaps else None,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("um", "check"))
    a = ap.parse_args(argv)
    LOG.mkdir(parents=True, exist_ok=True)
    if a.cmd == "um":
        if target_running() is not False:
            raise SystemExit("TARGET(TFJV.EXE)が動いている、または確かめられない")
        with J.DbLock(who="phase202_um"):
            out = load_um()
    else:
        out = check()
    path = LOG / f"{a.cmd}_{datetime.now():%Y%m%d%H%M%S}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    print(f"記録: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
