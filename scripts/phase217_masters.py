"""phase217: TARGET の手元の騎手・調教師マスタ(KS・CH)を keiba_jv.db の jockeys_jv/now・trainers_jv/now に入れ、被覆を確かめる。

使い方:
  uv run python scripts/phase217_masters.py target   C:\\TFJV\\TFJ_KISI.DAT・TFJ_CHOK.DAT を読むだけで積む(作成日の新しい方で上書き)
  uv run python scripts/phase217_masters.py check    2020〜の出走の騎手・調教師コードのうちマスタにある率、略称と entries の名前の一致率
守り: TFJV.EXE の実行中は始めない・読む前後でファイルのサイズと更新時刻が同じ・keiba_jv.db の書き手の lock(jvdata.DbLock)。
要約は reports/phase217_logs/(件数と率だけ)。設計 reports/phase217_jockey_trainer_difn_design.md。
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

FILES = (Path(r"C:\TFJV\TFJ_KISI.DAT"), Path(r"C:\TFJV\TFJ_CHOK.DAT"))
DB = ROOT / "keiba_jv.db"
LOG = ROOT / "reports" / "phase217_logs"


def load_target(db: Path = DB, files: tuple[Path, ...] = FILES) -> dict:
    conn = sqlite3.connect(db, isolation_level=None)
    J.init_jv_db(conn)
    counts, st = Counter(), Counter()
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    conn.execute("BEGIN")
    try:
        for p in files:
            before = stat_of(p)
            data = p.read_bytes()
            c: dict[str, int] = {}
            for n, rec in read_records(p, data, st):
                try:
                    J.load_record(conn, rec, p.name, c)
                except J.ParseError as exc:
                    raise SystemExit(f"読めない行 {p}:{n}: {exc}")
            if stat_of(p) != before:
                raise SystemExit(f"読んでいる間にファイルが変わった(TARGET の更新中?): {p}")
            counts.update(c)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        conn.close()
        raise
    out = {"files": [p.name for p in files], "lines": st["lines"], "blank": st["blank"], "by_type": dict(sorted(counts.items()))}
    out.update({t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("jockeys_jv", "jockeys_now", "trainers_jv", "trainers_now")})
    conn.execute("INSERT INTO load_log (source, started_at, ended_at, files, counts, ok) VALUES ('target_ks_ch',?,?,?,?,1)",
                 (started, datetime.now().astimezone().isoformat(timespec="seconds"), json.dumps(out["files"]),
                  json.dumps(out["by_type"])))
    conn.close()
    return out


def _norm(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "").replace(" ", "").replace("\u3000", "")


def check(db: Path = DB) -> dict:
    """2020〜の出走のコードの被覆(コードで結ぶ)と、レースの時点の名前(entries・SE の略称)と今の略称の一致率(参考)。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    jk = c.execute("SELECT COUNT(DISTINCT e.jockey_id), SUM(m.jockey_code IS NULL), SUM(m.birth_date IS NULL) FROM "
                   "(SELECT DISTINCT jockey_id FROM entries WHERE jockey_id IS NOT NULL) e "
                   "LEFT JOIN jockeys_jv m ON m.jockey_code = e.jockey_id").fetchone()
    tr = c.execute("SELECT COUNT(DISTINCT e.trainer_code), SUM(m.trainer_code IS NULL), SUM(m.birth_date IS NULL) FROM "
                   "(SELECT DISTINCT trainer_code FROM entries_jv WHERE trainer_code IS NOT NULL AND trim(trainer_code, '0 ') <> '') e "
                   "LEFT JOIN trainers_jv m ON m.trainer_code = e.trainer_code").fetchone()
    jn = c.execute("SELECT e.jockey_name, n.name_short_now FROM (SELECT DISTINCT jockey_id, jockey_name FROM entries "
                   "WHERE jockey_id IS NOT NULL) e JOIN jockeys_now n ON n.jockey_code = e.jockey_id").fetchall()
    tn = c.execute("SELECT e.trainer_name, n.name_short_now FROM (SELECT DISTINCT ej.trainer_code, en.trainer_name FROM entries_jv ej "
                   "JOIN entries en ON en.race_id = ej.race_id AND en.horse_number = ej.horse_number) e "
                   "JOIN trainers_now n ON n.trainer_code = e.trainer_code").fetchall()
    c.close()
    return {"jockey_codes": jk[0], "jockey_codes_without_master": jk[1], "jockey_without_birth": jk[2],
            "trainer_codes": tr[0], "trainer_codes_without_master": tr[1], "trainer_without_birth": tr[2],
            "jockey_name_pairs": len(jn), "jockey_short_eq": sum(_norm(a) == _norm(b) for a, b in jn),
            "trainer_name_pairs": len(tn), "trainer_short_eq": sum(_norm(a) == _norm(b) for a, b in tn)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("target", "check"))
    a = ap.parse_args(argv)
    LOG.mkdir(parents=True, exist_ok=True)
    if a.cmd == "target":
        if target_running() is not False:
            raise SystemExit("TARGET(TFJV.EXE)が動いている、または確かめられない")
        with J.DbLock(who="phase217_target"):
            out = load_target()
    else:
        out = check()
    path = LOG / f"{a.cmd}_{datetime.now():%Y%m%d%H%M%S}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))
    print(f"記録: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
