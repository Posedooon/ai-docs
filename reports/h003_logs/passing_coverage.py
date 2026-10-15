"""2026-10 以降の中央の平地のレースで、出走した馬の通過順位の網羅の割合を日ごとに数える(件数だけ。着順・オッズの値は読まない)。
H003・H009b の事前登録の前の確認(提案 v1.1 の 0章・E 章 重大5)。"""
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
c = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
rows = c.execute(
    "SELECT r.date, count(*), sum(CASE WHEN e.passing_order IS NULL OR e.passing_order = '' THEN 1 ELSE 0 END) "
    "FROM entries e JOIN races r ON r.race_id = e.race_id "
    "WHERE r.date >= '2026-10-01' AND substr(r.race_id,5,2) BETWEEN '01' AND '10' AND r.surface IN ('芝','ダート') "
    "AND e.win_odds IS NOT NULL GROUP BY r.date ORDER BY r.date").fetchall()
out = {"by_date": {d: {"runners": n, "passing_missing": m, "missing_rate": m / n} for d, n, m in rows}}
print(json.dumps(out, ensure_ascii=False, indent=1))
(ROOT / "reports" / "h003_logs" / "passing_coverage.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
