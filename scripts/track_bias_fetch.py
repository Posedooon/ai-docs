"""中央の当日の内外の偏りの取り込み(reports/phase59_live_automation_design.md 5章)。計算・記録は track_bias_live を使う。

track_bias_live.py は凍結(model_freeze display、H006 の判定が import)のため変えない。このファイルは取り込みの部分だけを置き換える:
- 確定の条件: ① 行数 ≥ 条件文の「N頭」 ② 着順のある行に単勝オッズ・人気 ③ 単勝・複勝の払戻(速報のページを確定にしない)。
- 発走から 60 分を過ぎても確定しないレースは、本番 DB に書かずに partial として記録し、その場の次のレースへ進む。
- 発走時刻の前のレース(memo の出馬表で分かるもの)は結果のページを取らない。
- 開催一覧が空なら memo に保存しない。最後に JSON を 1 行出す。

使い方: python scripts/track_bias_fetch.py --date YYYY-MM-DD [--no-fetch]
終了コード: 0 成功 / 1 その他の例外 / 2 Bot 対策・403 / 13 lock(weekend_batch.lock)が取れない / 14 1日の上限
          / 16 前の開催日の結果が DB にそろっていない(その日の偏りは止める) / 28 通信の不調が 5 分続いた(回数に数えず次の刻みで、phase225)
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import track_bias_check as tb  # noqa: E402
import track_bias_live as tbl  # noqa: E402

JST = tbl.JST
PARTIAL_AFTER = timedelta(minutes=60)
EXIT_OK, EXIT_ERROR, EXIT_BLOCKED, EXIT_LOCK, EXIT_BUDGET, EXIT_PREV_MISSING, EXIT_NET = 0, 1, 2, 13, 14, 16, 28
JRA_LIVE_DIR = ROOT / "logs" / "jra_live"
_HEADS = re.compile(r"(\d+)頭")


class BudgetExceeded(Exception):
    pass


class Budget(tbl.Budget):
    """track_bias_live と同じファイル(budget_<日>.json)で数える。上限は専用の例外で知らせる。"""

    def take(self) -> None:
        try:
            super().take()
        except RuntimeError as exc:
            raise BudgetExceeded(str(exc)) from exc


# ---- 確定の判定 ------------------------------------------------------------------------------
def confirm_reason(html: str, race_id: str) -> str | None:
    """確定なら None。確定でなければ理由(ログ用)。"""
    from keiba_ai import parser
    from keiba_ai.payouts import parse_payouts

    res = parser.parse_race_result(html, race_id=race_id)
    ents = res["entries"]
    fin = [e for e in ents if e.get("finish_position") is not None]
    if len(fin) < 3:
        return "着順が3頭未満"
    m = _HEADS.search(res["race"].get("conditions") or "")
    if m is None:
        return "頭数が読めない"
    if len(ents) < int(m.group(1)):
        return f"行数が足りない({len(ents)}/{m.group(1)})"
    if not all(e.get("win_odds") and e.get("popularity") for e in fin):
        return "着順のある行に単勝オッズ・人気が空の馬がいる"
    kinds = {p["bet_type"] if isinstance(p, dict) else p[1] for p in parse_payouts(html, race_id)}
    if not {"単勝", "複勝"} <= kinds:
        return "単勝・複勝の払戻が無い"
    return None


def db_confirmed(conn, rid: str) -> bool:
    """DB で確定(track_bias_live._confirmed + entries の行数 ≥ 頭数)。頭数が分からなければ従来の条件だけ。"""
    if not tbl._confirmed(conn, rid):
        return False
    row = conn.execute("select head_count from races where race_id=?", (rid,)).fetchone()
    n = conn.execute("select count(*) from entries where race_id=?", (rid,)).fetchone()[0]
    return not (row and row[0]) or n >= row[0]


# ---- 取り込み ------------------------------------------------------------------------------
def fetch_day(conn, iso: str, memo: dict, budget: Budget, now: datetime, fetcher=None, log=print) -> dict:
    """各場で、確定したレースを取り込み、次のレースの出馬表を memo に入れる(track_bias_live.fetch_day の置き換え)。"""
    from keiba_ai import cli, parser
    from keiba_ai.cache import TwoStageCache
    from keiba_ai.jra_odds import JRA_TRACK_CODES

    if fetcher is None:
        from keiba_ai.fetcher import LIVE_NET_MAX_WAIT

        fetcher = cli.build_default_fetcher(min_interval_seconds=tbl.INTERVAL, max_requests_per_day=tbl.DAILY_PAGES)
        fetcher.net_max_wait = LIVE_NET_MAX_WAIT  # 常駐の子: 通信の不調は 5 分で諦めて 28(phase225)
    cache = TwoStageCache(conn)
    if not memo.get("race_ids"):
        budget.take()
        ids = cli.discover_race_ids_for_date(iso.replace("-", ""), fetcher, track_codes=JRA_TRACK_CODES)
        if not ids:
            return {"note": "開催なし"}  # 空は保存しない(次の回で取り直す)
        memo["race_ids"] = ids
    partial = memo.setdefault("partial", {})
    shutuba = memo.setdefault("shutuba", {})
    by_track = defaultdict(list)
    for rid in memo["race_ids"]:
        by_track[rid[4:6]].append(rid)
    log_out = {}
    for track, rids in by_track.items():
        rids.sort(key=tb.rnum)
        used, nxt = 0, None
        for rid in rids:
            if rid in partial:
                continue
            if conn.execute("select 1 from races where race_id=? and date=?", (rid, iso)).fetchone() and db_confirmed(conn, rid):
                continue
            pt = (shutuba.get(rid) or {}).get("post_time")
            if pt and now < datetime.fromisoformat(pt):
                nxt = rid  # 発走前は結果のページを取らない
                break
            if used >= tbl.PER_TRACK_RESULT_PAGES:
                break
            budget.take()
            used += 1
            url = cli.NETKEIBA_RESULT_URL.format(race_id=rid)
            html = fetcher.get(url).text
            why = confirm_reason(html, rid)
            if why is None:
                if cache.get(url) is None:
                    cache.put_provisional(url, html)
                cache.confirm(url, html)
                cli.fetch_and_store_race_result(rid, fetcher, cache, conn, known_date=iso)
                conn.commit()
                continue
            if pt and now > datetime.fromisoformat(pt) + PARTIAL_AFTER:
                partial[rid] = {"at": now.isoformat(timespec="seconds"), "reason": why}
                log(f"partial: {rid}(発走から60分を過ぎても確定しない: {why})。本番 DB には書かずに先へ進む")
                continue
            log(f"未確定: {rid}({why})")
            nxt = rid
            break
        if nxt and nxt not in shutuba:
            budget.take()
            html = fetcher.get(cli.NETKEIBA_SHUTUBA_URL.format(race_id=nxt)).text
            sh = parser.parse_shutuba(html, nxt)
            m = tbl._POST.search(html)
            shutuba[nxt] = {"numbers": sorted(int(e["horse_number"]) for e in sh["entries"] if e.get("horse_number")),
                            "post_time": f"{iso}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00" if m else None,
                            "name": sh["race"].get("race_name"), "surface": sh["race"].get("surface"),
                            "distance": sh["race"].get("distance_m"), "direction": sh["race"].get("direction"),
                            "conditions": sh["race"].get("conditions")}
        log_out[track] = {"result_pages": used, "next": nxt}
    memo["next"] = {t: v["next"] for t, v in log_out.items()}
    return log_out


def prev_day_missing(iso: str, conn, jra_dir: Path = JRA_LIVE_DIR) -> str | None:
    """前の中央の開催日(jra_live の開催一覧の記録)の結果が DB にそろっているか(5章)。足りなければ理由。
    普段の差(baseline_<日>.json)は、その日の最初の計算のときに前日までの DB で固定されるため。"""
    prev = sorted(p.stem[len("races_"):] for p in jra_dir.glob("races_*.json") if p.stem[len("races_"):] < iso)
    if not prev:
        return None
    day = prev[-1]
    want = len(json.loads((jra_dir / f"races_{day}.json").read_text(encoding="utf-8")))
    have = conn.execute("SELECT COUNT(DISTINCT r.race_id) FROM races r JOIN entries e ON e.race_id=r.race_id "
                        "WHERE r.date=? AND e.finish_position IS NOT NULL", (day,)).fetchone()[0]
    return None if have >= want else f"前の開催日 {day} の結果が {have}/{want} レースしか DB に無い(夜の一括処理を確かめる)"


def run(iso: str, fetch: bool, now: datetime | None = None, fetcher=None) -> tuple[int, dict]:
    from keiba_ai.fetcher import BotBlockedError, is_dns_failure, is_net_failure, write_net_fail

    now = now or datetime.now(JST)
    cfg = json.loads(tbl.CONFIG.read_text(encoding="utf-8"))
    tbl.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if not (tbl.CACHE_DIR / f"baseline_{iso}.json").exists():
        c = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True, timeout=30)
        try:
            why = prev_day_missing(iso, c)
        finally:
            c.close()
        if why:
            return EXIT_PREV_MISSING, {"date": iso, "error": why}
    memo_path = tbl.CACHE_DIR / f"memo_{iso}.json"
    memo = json.loads(memo_path.read_text(encoding="utf-8")) if memo_path.exists() else {}
    out: dict = {"date": iso}
    if fetch:
        try:
            tbl.LOCK.open("x").close()
        except FileExistsError:
            return EXIT_LOCK, {**out, "error": f"lock が取れない({tbl.LOCK.name})"}
        paused = False
        try:
            if not tbl.NAR_PAUSE.exists():
                tbl.NAR_PAUSE.write_text("track_bias_fetch", encoding="utf-8")
                paused = True
                time.sleep(30)  # 地方の送信中のリクエストが終わるのを待つ(track_bias_live と同じ)
            conn = sqlite3.connect(ROOT / "keiba.db", timeout=30)
            try:
                out["fetch"] = fetch_day(conn, iso, memo, Budget(tbl.CACHE_DIR / f"budget_{iso}.json"), now, fetcher)
            finally:
                conn.close()
        except BotBlockedError:
            return EXIT_BLOCKED, {**out, "error": "Bot 対策・403 を検知した"}
        except BudgetExceeded as exc:
            return EXIT_BUDGET, {**out, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            if is_net_failure(exc):  # 通信の不調は回数に数えず、次の刻みで取り直す(phase225)
                kind = "dns" if is_dns_failure(exc) else "timeout" if "Timeout" in type(exc).__name__ else "conn"
                write_net_fail(kind)
                return EXIT_NET, {**out, "error": f"通信の不調({kind})が続く(次の刻みで取り直す): {type(exc).__name__}"}
            raise
        finally:
            memo_path.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
            if paused and tbl.NAR_PAUSE.exists():
                tbl.NAR_PAUSE.unlink()
            if tbl.LOCK.exists():
                tbl.LOCK.unlink()
    if not memo.get("race_ids"):
        return EXIT_OK, {**out, "note": "開催なし(または開催一覧を未取得)", "rows": 0}
    rows = tbl.today_bias(iso, memo, cfg)
    from market_lore_check import git_head

    tbl.record(rows, cfg, git_head())
    tbl.show(rows)
    out.update(rows=len(rows), with_b=sum(1 for r in rows if r["b_day"] is not None), partial=len(memo.get("partial", {})))
    return EXIT_OK, out


def main(argv: list[str]) -> int:
    if "--date" not in argv:
        print(__doc__)
        return EXIT_ERROR
    iso = argv[argv.index("--date") + 1]
    _date.fromisoformat(iso)
    code, out = run(iso, "--no-fetch" not in argv)
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
