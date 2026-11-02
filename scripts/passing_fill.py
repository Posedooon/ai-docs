"""中央の通過順位の欠けを、結果ページの表「コーナー通過順位」(Corner_Num)から補う(reports/phase60_passing_from_corner_table.md)。

- 当日の結果ページは「コーナー通過順」の列が空で、netkeiba は数日後に埋める。表 Corner_Num には当日から値がある。
- 表から作る関数は地方と同じ(keiba_ai.nar.corner_table・passing_orders)。parser.py・cli.py・nar.py は変えない。
- 埋めるのは、確認期間(2026-10-03〜)の中央のレースで、通過順位が全頭空・直線のコースでないもの。着順のある馬で、値が NULL の行だけ。
  着順のある馬に 1 頭でも値を作れない馬がいれば、そのレースは埋めない(確認できないのまま)。
- 記録: logs/passing_fill.jsonl(埋めた値そのもの。元に戻すときもこの記録を使う)。後日、列が埋まったページを取り直したら、
  表から作った値と列の値の一致を数えて記録する(verify)。
- weekend_batch から呼ぶ。ログは "passing_fill" の logger(weekend_batch の logger の行の決まりに触れない)。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import cli, nar  # noqa: E402

JST = timezone(timedelta(hours=9))
FILL_FROM = "2026-10-03"  # 確認期間の始まり。それより前は埋めない(別の設計で)
JOURNAL = ROOT / "logs" / "passing_fill.jsonl"
VERIFY_DAYS = 14  # 表から埋めたレースは、列が入るまでこの日数のあいだ取り直して照合する
log = logging.getLogger("passing_fill")


def is_straight(conn, rid: str) -> bool:
    """weekend_batch.passing_missing と同じ条件(新潟 芝1000m)。"""
    r = conn.execute("select surface, distance_m, track_code from races where race_id=?", (rid,)).fetchone()
    return r is not None and r[0] == "芝" and r[1] == 1000 and r[2] == "04"


def all_missing(conn, rid: str) -> bool:
    n = conn.execute("select count(*) from entries where race_id=? and passing_order is not null", (rid,)).fetchone()[0]
    return n == 0 and not is_straight(conn, rid)


def derive(html: str, finishers: list[int]) -> tuple[dict[int, str] | None, str | None]:
    """表から着順のある馬の通過順位。作れなければ (None, 理由)。"""
    from bs4 import BeautifulSoup

    rows = nar.corner_table(BeautifulSoup(html, "html.parser"))
    if rows is None:
        return None, "表 Corner_Num が無い"
    out, why = nar.passing_orders(rows, finishers)
    if why:
        return None, why
    if any(out.get(n) is None for n in finishers):
        return None, "着順のある馬に通過順位を作れない馬がいる"
    return {n: out[n] for n in finishers}, None


def journal(path: Path = JOURNAL) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_journal(rec: dict, path: Path = JOURNAL) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now(JST).isoformat(timespec="seconds"), **rec}, ensure_ascii=False) + "\n")


def fill_race(conn, cache, rid: str, path: Path = JOURNAL) -> str:
    """1 レースを埋める。'filled' / 'skip:<理由>'。全頭空でなければ何もしない('skip:not_missing')。"""
    if not all_missing(conn, rid):
        return "skip:not_missing"
    html = cache.get(cli.NETKEIBA_RESULT_URL.format(race_id=rid))
    if not html:
        write_journal({"race_id": rid, "result": "skip", "why": "結果ページが page_cache に無い"}, path)
        return "skip:no_page"
    finishers = [r[0] for r in conn.execute("select horse_number from entries where race_id=? and finish_position is not null "
                                            "and horse_number is not null order by horse_number", (rid,))]
    if not finishers:
        return "skip:no_finishers"
    vals, why = derive(html, finishers)
    if vals is None:
        write_journal({"race_id": rid, "result": "skip", "why": why}, path)
        return f"skip:{why}"
    for n, v in vals.items():
        conn.execute("update entries set passing_order=? where race_id=? and horse_number=? and passing_order is null", (v, rid, n))
    conn.commit()
    write_journal({"race_id": rid, "result": "filled", "values": {str(k): v for k, v in vals.items()}}, path)
    return "filled"


def to_verify(today: str, path: Path = JOURNAL) -> dict[str, dict[str, str]]:
    """表から埋めて、まだ列の値と照合していないレース(埋めてから VERIFY_DAYS 日以内)→ 埋めた値。"""
    filled, verified = {}, set()
    limit = (date.fromisoformat(today) - timedelta(days=VERIFY_DAYS)).isoformat()
    for r in journal(path):
        if r.get("result") == "filled" and r["at"][:10] >= limit:
            filled[r["race_id"]] = r["values"]
        elif r.get("result") == "verified":
            verified.add(r["race_id"])
    return {k: v for k, v in filled.items() if k not in verified}


def verify_race(conn, rid: str, values: dict[str, str], path: Path = JOURNAL) -> str | None:
    """取り直した後に呼ぶ。列の値が入っていれば、表から作った値との一致を数えて記録する。まだ空なら None。"""
    rows = dict(conn.execute("select horse_number, passing_order from entries where race_id=? and finish_position is not null", (rid,)))
    if not any(rows.values()) or all_missing(conn, rid):
        return None
    same = sum(1 for k, v in values.items() if rows.get(int(k)) == v)
    write_journal({"race_id": rid, "result": "verified", "same": same, "compared": len(values),
                   "differ": {k: [v, rows.get(int(k))] for k, v in values.items() if rows.get(int(k)) != v}}, path)
    return f"{same}/{len(values)}"


def fill_dates(conn, cache, start: str, end: str, path: Path = JOURNAL) -> dict:
    """start〜end(含む)の中央のレースで、全頭空のものを埋める。レースごとに例外を受け止める。"""
    from keiba_ai.jra_odds import JRA_TRACK_CODES

    out = {"filled": [], "skipped": [], "failed": []}
    start = max(start, FILL_FROM)
    for (rid,) in conn.execute("select race_id from races where date >= ? and date <= ? order by date, race_id", (start, end)).fetchall():
        if rid[4:6] not in JRA_TRACK_CODES:
            continue
        try:
            res = fill_race(conn, cache, rid, path)
        except Exception as exc:  # noqa: BLE001 - 1 レースの失敗で一括処理を止めない(phase60 レビュー S3)
            log.warning("%s の通過順位の補填に失敗: %s: %s", rid, type(exc).__name__, exc)
            out["failed"].append(rid)
            continue
        if res == "filled":
            out["filled"].append(rid)
        elif res not in ("skip:not_missing", "skip:no_finishers"):
            out["skipped"].append(rid)
    if out["filled"] or out["skipped"] or out["failed"]:
        log.info("通過順位の補填: 埋めた %d、埋めない %d、失敗 %d", len(out["filled"]), len(out["skipped"]), len(out["failed"]))
    return out


def main(argv: list[str]) -> int:
    """読むだけの確認: python scripts/passing_fill.py --status"""
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    from keiba_ai.jra_odds import JRA_TRACK_CODES
    miss = [rid for (rid,) in conn.execute("select race_id from races where date >= ?", (FILL_FROM,))
            if rid[4:6] in JRA_TRACK_CODES and all_missing(conn, rid)
            and conn.execute("select 1 from entries where race_id=? and finish_position is not null", (rid,)).fetchone()]
    recs = journal()
    print(json.dumps({"全頭空のレース": len(miss), "記録": {k: sum(1 for r in recs if r.get("result") == k) for k in ("filled", "skip", "verified")},
                      "照合待ち": len(to_verify(datetime.now(JST).date().isoformat()))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
