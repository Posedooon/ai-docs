"""確認期間: JRA の全レースの結果を取り込み、凍結したモデルで一括の予想を作って記録する
(reports/phase18_weekend_batch_design.md、reports/confirm/preregistration.md 修正1)。

使い方: python scripts/weekend_batch.py 2026-10-03 [2026-10-04 ...]
- 開催日の最終レースの後(17〜19時)に実行する。何度実行しても同じ(model_kind ごとに batch があれば作らない)。
- 予想は as_of = 開催日(前日までのデータだけ)、オッズなし、出馬表の市場の値・馬体重は使わない。
  結果で取消・除外(着順なし・単勝オッズなし)と分かった馬は除く。本命 'a1:general' と影 'v2' を 'batch' で記録する。
- 結果が確定していないレースは、キャッシュを使わずに取り直す。それでも確定しなければ後日に回し、一覧を出す。
- 実行中は地方の取得を一時停止ファイルで止める(前から置いてあれば残す。終了時は必ず後片付け)。
- 凍結(reports/model_freeze.json の main 区分)のハッシュが現在のファイルと違えば中止する。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import passing_fill as pf  # noqa: E402

from keiba_ai import cli, storage  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402
from keiba_ai.fetcher import BotBlockedError  # noqa: E402
from keiba_ai.jra_odds import JRA_TRACK_CODES  # noqa: E402
from keiba_ai.model_v2 import load_artifact  # noqa: E402
from keiba_ai.tracking import BATCH_FLAG, record_prediction  # noqa: E402

CONFIRM_FROM = "2026-10-03"
PREFILL_AFTER = "2026-10-12"  # この日より後の実行だけ、予想の前に通過順位を表から埋め直す(phase60。T3 の試行の日の入力は変えない)
LOCK = ROOT / "logs" / "weekend_batch.lock"
NAR_PAUSE = ROOT / "logs" / "backfill_nar.pause"
FREEZE = ROOT / "reports" / "model_freeze.json"
JRA_CALENDAR_URL = "https://race.netkeiba.com/top/calendar.html?year={y}&month={m}"
KINDS = (("a1:general", True), ("v2", False))  # (model_kind, 本命か)

log = logging.getLogger("weekend_batch")


class Stop(Exception):
    pass


def check_freeze() -> None:
    """凍結の main 区分(設定・コード・回帰の記録)のハッシュが、今のファイルと一致するか。"""
    rec = json.loads(FREEZE.read_text(encoding="utf-8"))["main"]
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None  # noqa: E731
    bad = [n for n, h in rec["config_sha256"].items() if sha(ROOT / "config" / n) != h]
    bad += [n for n, h in rec["code_sha256"].items() if sha(ROOT / "src" / "keiba_ai" / n) != h]
    bad += [n for n, h in rec["regression_snapshot_sha256"].items() if sha(ROOT / n) != h]
    if bad:
        raise Stop(f"凍結したファイルが変わっています(確認期間の前提が崩れるため中止): {bad}")


def is_confirmed(conn: sqlite3.Connection, race_id: str) -> bool:
    """結果の確定(予想と答え合わせに必要な分): 着順のある馬が3頭以上、払戻に単勝と複勝がある。"""
    n_fin = conn.execute("select count(*) from entries where race_id=? and finish_position is not null", (race_id,)).fetchone()[0]
    kinds = {r[0] for r in conn.execute("select distinct bet_type from payouts where race_id=?", (race_id,))}
    return n_fin >= 3 and {"単勝", "複勝"} <= kinds


def passing_missing(conn: sqlite3.Connection, race_id: str) -> bool:
    """通過順位が全頭空(当日の結果ページは「コーナー通過順」の列が空。2026-10-03 に全レースで確認)。
    今日のレースの予想には使わないが、翌週以降の履歴に要るので、後日キャッシュを使わずに取り直す。直線コースは対象外。"""
    n_pass = conn.execute("select count(*) from entries where race_id=? and passing_order is not null", (race_id,)).fetchone()[0]
    race = conn.execute("select surface, distance_m, track_code from races where race_id=?", (race_id,)).fetchone()
    straight = race is not None and race[0] == "芝" and race[1] == 1000 and race[2] == "04"
    return n_pass == 0 and not straight


def refetch_fresh(conn, cache, fetcher, race_id: str, iso: str) -> None:
    url = cli.NETKEIBA_RESULT_URL.format(race_id=race_id)
    if cache.get(url) is not None:
        cache.confirm(url, fetcher.get(url).text)
    cli.fetch_and_store_race_result(race_id, fetcher, cache, conn, known_date=iso)


def scratched_numbers(conn: sqlite3.Connection, race_id: str) -> frozenset[int]:
    """取消・除外 = 着順なし かつ 単勝オッズなし(model_v2.split_runners と同じ基準。競走中止は出走しているので含めない)。"""
    return frozenset(r[0] for r in conn.execute(
        "select horse_number from entries where race_id=? and finish_position is null and win_odds is null", (race_id,)) if r[0])


def ensure_result(conn, cache, fetcher, race_id: str, iso: str) -> bool:
    if is_confirmed(conn, race_id):
        return True
    refetch_fresh(conn, cache, fetcher, race_id, iso)  # 前回のページが確定前だった可能性 → キャッシュを使わずに取り直す
    return is_confirmed(conn, race_id)


def has_batch(conn, race_id: str, kind: str) -> bool:
    return conn.execute("select 1 from predictions where race_id=? and model_kind=? and pre_race_flag=?",
                        (race_id, kind, BATCH_FLAG)).fetchone() is not None


class _Memo:
    """出馬表は1レースにつき1回だけ取得し、本命・影の両方で使う。"""

    def __init__(self, fetcher):
        self.fetcher, self.pages = fetcher, {}

    def get(self, url):
        if url not in self.pages:
            self.pages[url] = self.fetcher.get(url).text
        return type("R", (), {"text": self.pages[url]})()


def jra_days_since(fetcher, start: str, end: str) -> list[str]:
    days = set()
    y, m = int(start[:4]), int(start[5:7])
    while (y, m) <= (int(end[:4]), int(end[5:7])):
        days |= set(re.findall(r"kaisai_date=(\d{8})", fetcher.get(JRA_CALENDAR_URL.format(y=y, m=m)).text))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return sorted(f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in days if start.replace("-", "") <= d < end.replace("-", ""))


def process_day(conn, cache, fetcher, iso: str, artifact, summary: dict) -> None:
    race_ids = cli.discover_race_ids_for_date(iso.replace("-", ""), fetcher, track_codes=JRA_TRACK_CODES)
    log.info("%s: %d レース", iso, len(race_ids))
    fails = 0
    for rid in race_ids:
        try:
            if not ensure_result(conn, cache, fetcher, rid, iso):
                summary["pending"].append(rid)
                log.warning("%s: 結果が確定していないため後日に回します", rid)
                continue
            memo = _Memo(fetcher)
            for kind, primary in KINDS:
                if has_batch(conn, rid, kind):
                    summary["skipped"] += 1
                    continue
                model = None if kind == "a1:general" else replace(artifact, adopted=True)
                result, pred = cli.predict_race(rid, memo, cache, conn, auto_fetch_odds=False, as_of=iso,
                                                model_v2=model if model is not None else replace(artifact, adopted=False),
                                                batch_race_date=iso, exclude_horse_numbers=scratched_numbers(conn, rid))
                if pred.finish is None:
                    summary["no_prediction"].append(f"{rid}:{kind}")
                    continue
                race = dict(result["race"], race_id=rid, date=iso)
                record_prediction(conn, race, pred, kind, primary, flag=BATCH_FLAG)
                summary["recorded"] += 1
            fails = 0
        except BotBlockedError as exc:
            raise Stop(f"Bot 対策・403 を検知したため停止します({rid})") from exc
        except Exception:  # noqa: BLE001
            fails += 1
            summary["failed"].append(rid)
            log.exception("%s の処理に失敗", rid)
            if fails >= 10:
                raise Stop("連続10件失敗したため停止します(再実行で続きから)")


def main(argv: list[str]) -> int:
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(ROOT / "logs" / "weekend_batch.log", encoding="utf-8"), logging.StreamHandler()])
    dates = sorted(argv)
    for d in dates:
        date.fromisoformat(d)
    if not dates:
        print("開催日(YYYY-MM-DD)を指定してください")
        return 1
    try:
        LOCK.open("x").close()
    except FileExistsError:
        print(f"別の一括処理が実行中です({LOCK})。終わっていなければ待ってください")
        return 1
    log.info("実行の開始: %s", " ".join(dates))  # phase48 7.7 条件6: 実行の区切り(odds_capture の完全性の判定がログを読む)
    paused_by_me = False
    summary = {"recorded": 0, "skipped": 0, "pending": [], "failed": [], "no_prediction": [], "added_days": [],
               "passing_missing": [], "passing_filled": []}
    try:
        check_freeze()
        if not NAR_PAUSE.exists():
            NAR_PAUSE.write_text("weekend_batch", encoding="utf-8")
            paused_by_me = True
            log.info("地方の取得を一時停止しました。送信中のリクエストが終わるのを60秒待ちます")
            time.sleep(60)
        conn = sqlite3.connect(ROOT / "keiba.db")
        storage.init_db(conn)
        cache = TwoStageCache(conn)
        fetcher = cli.build_default_fetcher(min_interval_seconds=3.0, max_requests_per_day=1500)
        artifact = load_artifact()
        # 実行し忘れた開催日がないか(確認期間の開始〜今回の最初の日の前日)
        missing = [d for d in jra_days_since(fetcher, CONFIRM_FROM, dates[0]) if d not in dates]
        for d in missing:
            n_races = conn.execute("select count(*) from races where date=?", (d,)).fetchone()[0]
            n_batch = conn.execute("select count(distinct race_id) from predictions where race_date=? and pre_race_flag=?",
                                   (d, BATCH_FLAG)).fetchone()[0]
            if n_races == 0 or n_batch < n_races:
                summary["added_days"].append(d)
        # 前の開催日で通過順位が空のまま残ったレース・表から埋めて照合待ちのレースを取り直す(翌週以降の履歴に要る)
        prefill = dates[0] > PREFILL_AFTER  # T3 の試行(10/10〜12)の日の予想の入力は変えない(phase60、ユーザーの回答)
        verify = pf.to_verify(dates[0])
        for rid, d in conn.execute("select race_id, date from races where date >= ? and date < ? order by date",
                                   (CONFIRM_FROM, dates[0])).fetchall():
            if rid[4:6] not in JRA_TRACK_CODES or not (passing_missing(conn, rid) or rid in verify):
                continue
            refetch_fresh(conn, cache, fetcher, rid, d)
            try:
                if rid in verify:
                    pf.verify_race(conn, rid, verify[rid])
                if prefill and passing_missing(conn, rid) and pf.fill_race(conn, cache, rid) == "filled":
                    summary["passing_filled"].append(rid)  # 列がまだ空のページで取り直した → 表から埋め直す(phase60 レビュー S1・M3)
            except Exception as exc:  # noqa: BLE001 - 補填の失敗で一括処理を止めない(phase60 レビュー S3)
                pf.log.warning("%s の通過順位の照合・補填に失敗: %s", rid, exc)
            if passing_missing(conn, rid):
                summary["passing_missing"].append(rid)
        for iso in summary["added_days"] + dates:
            process_day(conn, cache, fetcher, iso, artifact, summary)
        # 予想を記録した後に、当日までの全頭空のレースを表から埋める(当日の予想の入力は変えない、phase60)
        try:
            filled = pf.fill_dates(conn, cache, CONFIRM_FROM, dates[-1])
            summary["passing_filled"] += [r for r in filled["filled"] if r not in summary["passing_filled"]]
        except Exception as exc:  # noqa: BLE001 - 補填の失敗で一括処理を止めない(「完了」の行を必ず出す、phase60 レビュー S3)
            pf.log.warning("通過順位の補填に失敗: %s", exc)
        summary["passing_missing"] = [r for r in summary["passing_missing"] if passing_missing(conn, r)]
        for iso in dates:
            for (rid,) in conn.execute("select race_id from races where date=?", (iso,)).fetchall():
                if rid[4:6] in JRA_TRACK_CODES and passing_missing(conn, rid) and rid not in summary["passing_missing"]:
                    summary["passing_missing"].append(rid)  # 表からも作れなかった当日分は次回の実行で取り直す
    except Stop as stop:
        log.error("%s", stop)
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        return 2
    finally:
        if paused_by_me and NAR_PAUSE.exists():
            NAR_PAUSE.unlink()
            log.info("地方の取得の一時停止を解除しました")
        if LOCK.exists():
            LOCK.unlink()
    log.info("完了: %s", json.dumps(summary, ensure_ascii=False))
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
