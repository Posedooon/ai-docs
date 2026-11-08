"""中央の発走前の予想を自動で作る(reports/phase59_live_automation_design.md 4章・14章)。**表示用**(印 auto)。

使い方:
  python scripts/jra_live.py races --date YYYY-MM-DD     その日の中央のレースの数だけ(開催一覧 1 ページ。0 なら開催なし)
  python scripts/jra_live.py morning --date YYYY-MM-DD  その日の発走前の全レース(朝の版。展開のアニメーションも作る)
  python scripts/jra_live.py pre --date YYYY-MM-DD       発走の 30〜10 分前に入ったレースで、まだ 30 分前の版の無いもの

- 予想の関数は cli.predict_race をそのまま使う(cli.py は T3 の基準のモジュールなので変えない)。
- オッズは netkeiba だけから取る(JRA 公式には触らない。JRA 公式は odds_capture だけ)。
- 記録は tracking.record_prediction(flag="auto")。事前登録の主指標(batch)・副指標(before・same_day)には入らない。
- 発走の 5 分前を過ぎたレース・確定オッズ(final)で作った予想は記録しない。
- 取得の上限(netkeiba、1 日 250 ページ。出馬表 1 + オッズ 1 を 1 レース 2 ページと数える)はファイルで数える。
- 記録: logs/jra_live/<日>.jsonl(レース・版・結果)。

終了コード: 0 成功 / 1 その他の例外・一部の失敗 / 2 Bot 対策・403・429 / 13 lock / 14 1日の上限 / 15 5 回続けての失敗(その日を止める)
          / 27 サイトの一時的な不調(netkeiba の 500・502・503・504。最初の 1 回でその起動を終え、失敗に数えない。
             取れなかったページは日の予算から戻し、logs/site_trouble/<日>.jsonl に 1 行足す。phase250 R1)
          / 28 通信の不調(名前解決の失敗・接続断・タイムアウト)が 5 分続いた(失敗に数えない。launcher が回数に数えず取り直す、phase225)
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
from dataclasses import replace
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai.odds import JST  # noqa: E402

LOG_DIR = ROOT / "logs" / "jra_live"
LOCK = LOG_DIR / "jra_live.lock"
DAILY_PAGES = 250
PAGES_PER_RACE = 2
PRE_WINDOW = (timedelta(minutes=10), timedelta(minutes=30))  # 発走の 30〜10 分前
NO_RECORD_BEFORE = timedelta(minutes=5)  # 発走の 5 分前を過ぎたら記録しない
MAX_FAILS = 5
EXIT_OK, EXIT_ERROR, EXIT_BLOCKED, EXIT_LOCK, EXIT_BUDGET, EXIT_FAILS, EXIT_SITE, EXIT_NET = 0, 1, 2, 13, 14, 15, 27, 28
# オッズのページの 503 は「サイトの一時的な不調」(27)の側へ移した(ユーザー 11/09「503 は取り直す側に入れる」、phase250)
BLOCK_REASONS = ("bot_block_suspected", "http_403", "http_429")
SITE_REASONS = {"http_503": 503}
SERVER_TROUBLE = (500, 502, 503, 504)  # backfill_nar.SERVER_TROUBLE と同じ
# 直前の netkeiba の 5xx(logs/site_trouble の行)からこの間(Retry-After が長ければそちら)は取りに行かずに 27 で終える。
# 待ちを持たない起動(phase250 の前の launcher は 30 分前の版の取り直しを 15 秒後に起こす・手の起動)でも、弱ったサイトを叩き続けない
SITE_COOLDOWN = timedelta(minutes=10)
log = logging.getLogger("jra_live")


class Blocked(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class SiteTrouble(Exception):
    """netkeiba の 5xx(phase250 R1)。最初の 1 回でその起動を終えて 27。"""

    def __init__(self, status: int, url: str = "", retry_after: int | None = None):
        super().__init__(f"HTTP {status}: {url}")
        self.status, self.url, self.retry_after = status, url, retry_after


def server_trouble(exc: BaseException) -> SiteTrouble | None:
    """5xx の HTTPError なら SiteTrouble(状態・URL・Retry-After)。他は None。"""
    import requests

    resp = getattr(exc, "response", None)
    if not isinstance(exc, requests.HTTPError) or getattr(resp, "status_code", None) not in SERVER_TROUBLE:
        return None
    import backfill_nar as bf

    return SiteTrouble(resp.status_code, getattr(resp, "url", "") or "", bf.retry_after_seconds(resp))


def recent_site_trouble(now: datetime) -> dict | None:
    """今日の netkeiba の 5xx の行のうち、まだ SITE_COOLDOWN(か Retry-After)の中にある最後の物。無ければ None。"""
    import backfill_nar as bf

    try:
        lines = (bf.SITE_TROUBLE_DIR / f"{now.date().isoformat()}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for x in reversed(lines):
        try:
            r = json.loads(x)
            at = datetime.fromisoformat(r["at"])
            wait = max(SITE_COOLDOWN, timedelta(seconds=int(r.get("retry_after") or 0)))
        except (ValueError, KeyError, TypeError):
            continue
        if "netkeiba" in str(r.get("host") or "") and at <= now < at + wait:
            return r
    return None


def write_atomic(p: Path, text: str) -> None:
    """一時のファイルに書いてから置き換える(打ち切られても書きかけの JSON を残さない、phase250 R5)。
    Windows で読み手が開いていて置き換えられないときは少し待って試し、だめなら直に書く(live_launcher.write_atomic と同じ)。"""
    import time

    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for _ in range(5):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.05)
    p.write_text(text, encoding="utf-8")
    tmp.unlink(missing_ok=True)


class Budget:
    def __init__(self, day: str, limit: int = DAILY_PAGES, log_dir: Path = LOG_DIR):
        log_dir.mkdir(parents=True, exist_ok=True)
        self.path = log_dir / f"budget_{day}.json"
        self.limit = limit
        self.used = json.loads(self.path.read_text(encoding="utf-8")).get("pages", 0) if self.path.exists() else 0

    def take(self, n: int = 1) -> None:
        if self.used + n > self.limit:
            raise BudgetExceeded(f"1日の取得の上限({self.limit} ページ)に達した")
        self.used += n
        write_atomic(self.path, json.dumps({"pages": self.used}))

    def give_back(self, n: int = 1) -> None:
        """取れなかったページ(サイトの一時的な不調)を予算に戻す(phase250 R1)。"""
        self.used = max(0, self.used - n)
        write_atomic(self.path, json.dumps({"pages": self.used}))


# ---- 記録(jsonl) ----------------------------------------------------------------------------
def journal_path(day: str, log_dir: Path = LOG_DIR) -> Path:
    return log_dir / f"{day}.jsonl"


def journal(day: str, log_dir: Path = LOG_DIR) -> list[dict]:
    p = journal_path(day, log_dir)
    if not p.exists():
        return []
    out = []
    for x in p.read_text(encoding="utf-8").splitlines():
        if not x.strip():
            continue
        try:
            out.append(json.loads(x))
        except ValueError:  # 打ち切られた起動の書きかけの行(phase250 R5)。その行だけ読まない
            log.warning("記録の読めない行を飛ばす: %s", x[:120])
    return out


def write_journal(day: str, rec: dict, log_dir: Path = LOG_DIR) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    with journal_path(day, log_dir).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now(JST).isoformat(timespec="seconds"), **rec}, ensure_ascii=False) + "\n")


def post_times(day: str, log_dir: Path = LOG_DIR) -> dict[str, str]:
    """発走時刻: 出馬表だけ取った記録(posts_<日>.json)→ 予想の記録(最後のもの)の順に上書き。"""
    out = {}
    if not (isinstance(day, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day)):
        return out  # 日付の形でなければファイルを開かない(phase149: 閲覧サーバーから外の値が入りうる。パスの横断・UNC を防ぐ)
    p = log_dir / f"posts_{day}.json"
    if p.exists():
        out.update(json.loads(p.read_text(encoding="utf-8")))
    for r in journal(day, log_dir):
        if r.get("post_time"):
            out[r["race_id"]] = r["post_time"]
    return out


POST_TRIES = 3  # 発走時刻が読めないレースの出馬表の取り直し(5 分ごとの pre の刻みで、1 日 3 回まで。phase132 O-4)


def fill_post_times(rids: list[str], day: str, fetcher, budget: "Budget", log_dir: Path = LOG_DIR) -> dict[str, str]:
    """発走時刻が分からないレースだけ、出馬表を 1 ページ取って発走時刻を読む(予想はしない、15章)。
    読めなければ空を記録し、次の刻みで取り直す(1 日 POST_TRIES 回まで。前は 1 回で諦めて 30 分前の版が黙って欠けた)。"""
    from keiba_ai import cli

    posts = post_times(day, log_dir)
    p = log_dir / f"posts_{day}.json"
    tp = log_dir / f"post_tries_{day}.json"
    saved = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    tries = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else {}
    for rid in rids:
        if posts.get(rid) or (rid in posts and tries.get(rid, 1) >= POST_TRIES):
            continue
        budget.take()
        try:
            html = fetcher.get(cli.NETKEIBA_SHUTUBA_URL.format(race_id=rid)).text
        except Exception as exc:
            trouble = server_trouble(exc)
            if trouble is None:
                raise
            budget.give_back(1)  # 取れなかったページは日の予算に数えない(phase250 R1)
            raise trouble from exc
        pt = post_time_from_html(html, day)
        saved[rid] = posts[rid] = pt or ""
        tries[rid] = tries.get(rid, 0) + 1
        write_atomic(p, json.dumps(saved))
        write_atomic(tp, json.dumps(tries))
        if not pt and tries[rid] >= POST_TRIES:
            write_journal(day, {"race_id": rid, "version": "pre30", "result": "no_post_time",
                                "why": f"出馬表から発走時刻を {POST_TRIES} 回読めなかった"}, log_dir)
    return posts


def missed_pre_window(rids: list[str], posts: dict[str, str], already: set[str], now: datetime) -> list[str]:
    """30 分前の版が無いまま窓(発走の 10 分前)を過ぎたレース。journal に missed_window として 1 回だけ書く(phase132 O-4)。"""
    return [rid for rid in rids if rid not in already and posts.get(rid)
            and now > datetime.fromisoformat(posts[rid]) - PRE_WINDOW[0]]


def fail_streak(day: str, log_dir: Path = LOG_DIR) -> int:
    """その日の記録の末尾から続く failed の数(プロセスをまたいで数える、15章)。"""
    n = 0
    for r in reversed(journal(day, log_dir)):
        if r.get("result") != "failed":
            break
        n += 1
    return n


def done(day: str, version: str, log_dir: Path = LOG_DIR) -> set[str]:
    """その版で処理済みのレース(記録した・発走直前で見送った・対象外)。失敗は数えない(次の回で取り直す)。"""
    return {r["race_id"] for r in journal(day, log_dir) if r.get("version") == version
            and r.get("result") in ("recorded", "too_late", "final_odds", "no_prediction", "missed_window", "no_post_time")}


def due_for_pre(rids: list[str], posts: dict[str, str], already: set[str], now: datetime) -> list[str]:
    """発走の 30〜10 分前の窓に入っていて、まだ 30 分前の版の無いレース(発走の早い順)。"""
    out = []
    for rid in rids:
        pt = posts.get(rid)
        if rid in already or not pt:
            continue
        t = datetime.fromisoformat(pt)
        if t - PRE_WINDOW[1] <= now <= t - PRE_WINDOW[0]:
            out.append((pt, rid))
    return [rid for _pt, rid in sorted(out)]


# ---- 予想 ------------------------------------------------------------------------------------
def post_time_from_html(html: str, day: str) -> str | None:
    import track_bias_live as tbl

    m = tbl._POST.search(html or "")
    return f"{day}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00" if m else None


def predict_and_record(rid: str, day: str, version: str, conn, cache, fetcher, rate_limiter, budget: Budget,
                       now_fn=lambda: datetime.now(JST), replay: bool = False, predict=None, record=None) -> dict:
    """1 レースを予想して印 auto で記録する。戻り値は jsonl に書く dict。"""
    from keiba_ai import cli
    from keiba_ai.odds import OddsStatus
    from keiba_ai.odds_fetcher import fetch_odds_snapshot
    from keiba_ai.tracking import record_prediction

    predict = predict or cli.predict_race
    record = record or record_prediction
    budget.take(PAGES_PER_RACE)

    def netkeiba_only(r):  # JRA 公式には触らない(設計 4章)
        return fetch_odds_snapshot(r, user_agent=cli.DEFAULT_USER_AGENT, rate_limiter=rate_limiter)

    try:
        result, prediction = predict(rid, fetcher, cache, conn, odds_fetcher=netkeiba_only, rate_limiter=rate_limiter,
                                     scenarios=replay, simulate=replay)
    except Exception as exc:
        trouble = server_trouble(exc)
        if trouble is None:
            raise
        budget.give_back(PAGES_PER_RACE)  # 出馬表が 5xx(オッズは取っていない)。予算に数えない(phase250 R1)
        raise trouble from exc
    pt = post_time_from_html(getattr(prediction, "shutuba_html", ""), day)
    snap = prediction.odds_snapshots[0] if prediction.odds_snapshots else None
    rec = {"race_id": rid, "version": version, "post_time": pt,
           "odds": None if snap is None else {"status": snap.status.value, "source": snap.source, "reason": snap.reason,
                                              "as_of": getattr(snap, "odds_as_of", None)}}
    if snap is not None and snap.reason in BLOCK_REASONS:
        raise Blocked(f"{rid}: {snap.reason}")
    if snap is not None and snap.reason in SITE_REASONS:
        budget.give_back(1)  # オッズのページが 503(出馬表は取れた)。記録はしない
        raise SiteTrouble(SITE_REASONS[snap.reason], getattr(snap, "source_url", None) or f"https://race.netkeiba.com/odds/?race_id={rid}")
    if result["race"].get("date") not in (None, day):
        return {**rec, "result": "no_prediction", "why": f"出馬表の開催日 {result['race'].get('date')} が {day} と違う"}
    write_meta(rid, result)
    if prediction.finish is None:
        return {**rec, "result": "no_prediction", "why": "予想を作れない(障害・頭数など)"}
    if pt is None:
        return {**rec, "result": "failed", "why": "発走時刻が読めない(発走前か確かめられないので記録しない)"}
    if now_fn() > datetime.fromisoformat(pt) - NO_RECORD_BEFORE:
        return {**rec, "result": "too_late", "why": "発走の5分前を過ぎた"}
    if snap is not None and snap.status == OddsStatus.FINAL:
        return {**rec, "result": "final_odds", "why": "確定オッズで作った予想は記録しない"}
    race = result["race"]
    primary_kind = "v2" if any("確率モデル: v2" in n for n in prediction.notices) else "a1:general"
    pid = record(conn, race, prediction, primary_kind, True, flag="auto")
    shadow_id = record_shadow(rid, race, prediction, primary_kind, conn, cache, fetcher, record, predict)
    if replay:
        write_replay(rid, result, prediction)
    return {**rec, "result": "recorded", "prediction_id": pid, "shadow_id": shadow_id, "model_kind": primary_kind}


def record_shadow(rid, race, prediction, primary_kind, conn, cache, fetcher, record, predict):
    """影の予想(cli.record_with_shadow と同じ作り方。出馬表・オッズは本予想と同じものを使う)。"""
    from keiba_ai import cli
    from keiba_ai.model_v2 import load_artifact

    snapshot = prediction.odds_snapshots[0] if prediction.odds_snapshots else None
    memo = cli._MemoFetcher(fetcher, cli.NETKEIBA_SHUTUBA_URL.format(race_id=rid), getattr(prediction, "shutuba_html", ""))
    try:
        artifact = load_artifact()
        if primary_kind == "v2":
            shadow_kind, model_v2 = "a1:general", None
        elif artifact is not None:
            shadow_kind, model_v2 = "v2", replace(artifact, adopted=True)
        else:
            return None
        _r, shadow = predict(rid, memo, cache, conn, auto_fetch_odds=snapshot is not None,
                             odds_fetcher=(lambda _rid: snapshot), model_v2=model_v2)
        if shadow.finish is not None:
            return record(conn, race, shadow, shadow_kind, False, flag="auto")
    except Exception:  # noqa: BLE001 - 影の予想の失敗で本予想を妨げない
        log.warning("影の予想(%s)の記録に失敗しました", rid, exc_info=True)
    return None


META_DIR = LOG_DIR / "meta"


def write_meta(rid: str, result: dict, out_dir: Path | None = None) -> None:
    """出馬表の事実(レース名・コース・馬番・枠・騎手など)を logs/jra_live/meta/<race_id>.json に残す(phase74)。
    結果の取り込みの前のサイトは、これまで展開のアニメーションのページからだけ読んでいたので、それを作れない障害レースで
    レース名・馬番が出なかった。予想の値は入れない。書けなくても予想の記録は止めない。"""
    race = result.get("race") or {}
    ents = result.get("entries") or []
    data = {"race_id": rid,
            "race": {**{k: race.get(k) for k in ("race_name", "surface", "distance_m", "direction", "conditions", "date")},
                     "head_count": race.get("head_count") or len(ents) or None},
            "horses": [{"name": e.get("horse_name"), "num": e.get("horse_number"), "frame": e.get("post_position"),
                        "jockey": e.get("jockey_name"), "jockey_id": e.get("jockey_id"),  # 予測の時点の騎手(phase78 X2)
                        "sex_age": e.get("sex_age"), "weight": e.get("weight_carried")} for e in ents]}
    d = out_dir or META_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{rid}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        log.warning("出馬表の事実を残せませんでした(%s)", rid, exc_info=True)


def write_replay(rid: str, result, prediction) -> None:
    """展開のアニメーション(viz/predict_<race_id>.html)。サイトの馬番・枠・騎手の表示にも使う(cli の --replay と同じ)。"""
    from keiba_ai.replay import build_prediction_replay_data, render_html

    out = ROOT / "viz" / f"predict_{rid}.html"
    try:
        out.write_text(render_html(build_prediction_replay_data(result, prediction)), encoding="utf-8")
    except ValueError as exc:
        log.info("アニメーションを作れない(%s): %s", rid, exc)


# ---- 実行 ------------------------------------------------------------------------------------
def acquire_lock() -> bool:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with LOCK.open("x", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "at": datetime.now(JST).isoformat(timespec="seconds")}))
        return True
    except FileExistsError:
        return False


def race_ids_for(day: str, fetcher, budget: Budget) -> list[str]:
    """開催一覧(1 ページ)。その日の memo(logs/jra_live/races_<日>.json)があれば使う。空は保存しない。"""
    from keiba_ai import cli
    from keiba_ai.jra_odds import JRA_TRACK_CODES

    p = LOG_DIR / f"races_{day}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    budget.take()
    try:
        ids = sorted(cli.discover_race_ids_for_date(day.replace("-", ""), fetcher, track_codes=JRA_TRACK_CODES))
    except Exception as exc:
        trouble = server_trouble(exc)
        if trouble is None:
            raise
        budget.give_back(1)  # 取れなかったページは日の予算に数えない(phase250 R1)
        raise trouble from exc
    if ids:
        write_atomic(p, json.dumps(ids))
    return ids


def run(command: str, day: str, now_fn=lambda: datetime.now(JST)) -> tuple[int, dict]:
    from keiba_ai import cli, storage
    from keiba_ai.cache import TwoStageCache
    from keiba_ai.fetcher import LIVE_NET_MAX_WAIT, BotBlockedError, RateLimiter, is_dns_failure, is_net_failure, write_net_fail

    if day != now_fn().date().isoformat():
        return EXIT_ERROR, {"error": "当日だけ実行する(発走前の予想のため)"}
    if not acquire_lock():
        return EXIT_LOCK, {"error": f"lock が取れない({LOCK})"}
    summary = {"command": command, "date": day, "recorded": 0, "skipped": 0, "failed": 0}

    def net_dns(exc: BaseException) -> tuple[int, dict]:
        # 通信の不調(名前解決の失敗・接続断・タイムアウト)は失敗に数えず、28 で終わって launcher に取り直してもらう(phase225)
        kind = "dns" if is_dns_failure(exc) else "timeout" if "Timeout" in type(exc).__name__ else "conn"
        write_net_fail(kind)
        return EXIT_NET, {**summary, "error": f"通信の不調({kind})が続く(次の起動で取り直す): {type(exc).__name__}"}

    def site_down(t: SiteTrouble, rid: str | None = None, version: str | None = None) -> tuple[int, dict]:
        # netkeiba の 5xx は失敗に数えず、最初の 1 回でその起動を終えて 27(残りのレースは叩かない。launcher が間をあけて取り直す、phase250 R1)
        import backfill_nar as bf

        bf.write_site_trouble(t.url, t.status, t.retry_after)
        why = f"サイトの一時的な不調(HTTP {t.status})"
        if rid:
            write_journal(day, {"race_id": rid, "version": version, "result": "skipped", "why": why})
            summary["skipped"] += 1
        return EXIT_SITE, {**summary, "error": f"{why}。次の起動で取り直す: {t.url}"}

    try:
        recent = recent_site_trouble(now_fn())
        if recent is not None:  # 直前の 5xx から間をあけていない: 取りに行かない(行は足さない)
            return EXIT_SITE, {**summary, "error": f"直前の netkeiba の一時的な不調(HTTP {recent.get('status')}、{str(recent.get('at'))[11:16]})"
                                                    "から間をあけていないので、取りに行かない"}
        rl = RateLimiter(min_interval=3.0)
        fetcher = cli.build_default_fetcher(rate_limiter=rl)
        fetcher.net_max_wait = LIVE_NET_MAX_WAIT  # 常駐の子: 通信の不調は 5 分で諦めて 28(phase225)
        budget = Budget(day)
        conn = sqlite3.connect(ROOT / "keiba.db", timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        storage.init_db(conn)
        cache = TwoStageCache(conn)
        try:
            rids = race_ids_for(day, fetcher, budget)
        except BotBlockedError as exc:
            return EXIT_BLOCKED, {**summary, "error": f"Bot 対策・403: {exc}"}
        except SiteTrouble as t:
            return site_down(t)
        except Exception as exc:  # noqa: BLE001
            if is_net_failure(exc):
                return net_dns(exc)
            raise
        if command == "races":
            return EXIT_OK, {**summary, "races": len(rids)}
        if not rids:
            return EXIT_OK, {**summary, "note": "開催なし"}
        version = "morning" if command == "morning" else "pre30"
        if fail_streak(day) >= MAX_FAILS:
            return EXIT_FAILS, {**summary, "error": f"{MAX_FAILS} 回続けて失敗している(その日の中央の予想を止める)"}
        already = done(day, version)
        try:
            # 発走時刻の分からないレースは出馬表 1 ページで調べる(朝の版が無いレースも 30 分前の版を作る。
            # 遅く始めた朝の版では、発走済みのレースを取得の前に除く、15章)
            late_morning = command == "morning" and now_fn().hour * 60 + now_fn().minute >= 9 * 60 + 30
            posts = fill_post_times(rids, day, fetcher, budget) if (command == "pre" or late_morning) else post_times(day)
        except BotBlockedError as exc:
            return EXIT_BLOCKED, {**summary, "error": f"Bot 対策・403: {exc}"}
        except BudgetExceeded as exc:
            return EXIT_BUDGET, {**summary, "error": str(exc)}
        except SiteTrouble as t:
            return site_down(t)
        except Exception as exc:  # noqa: BLE001
            if is_net_failure(exc):
                return net_dns(exc)
            raise
        if command == "morning":
            targets = [r for r in rids if r not in already
                       and not (posts.get(r) and now_fn() > datetime.fromisoformat(posts[r]) - NO_RECORD_BEFORE)]
        else:
            targets = due_for_pre(rids, posts, already, now_fn())
            for rid in missed_pre_window(rids, posts, already, now_fn()):  # 窓を過ぎた欠けを記録する(phase132 O-4)
                write_journal(day, {"race_id": rid, "version": version, "result": "missed_window",
                                    "why": "30分前の版が無いまま発走の10分前を過ぎた(止まっていた・他の処理の間など)"})
                summary["skipped"] += 1
        fails = fail_streak(day)
        for rid in targets:
            try:
                rec = predict_and_record(rid, day, version, conn, cache, fetcher, rl, budget, now_fn, replay=(command == "morning"))
            except (Blocked, BotBlockedError) as exc:
                write_journal(day, {"race_id": rid, "version": version, "result": "blocked", "why": str(exc)})
                return EXIT_BLOCKED, {**summary, "error": f"Bot 対策・403: {exc}"}
            except BudgetExceeded as exc:
                write_journal(day, {"race_id": rid, "version": version, "result": "skipped", "why": str(exc)})
                return EXIT_BUDGET, {**summary, "error": str(exc)}
            except SiteTrouble as t:
                return site_down(t, rid, version)  # failed(連続の失敗 MAX_FAILS)に数えない
            except Exception as exc:  # noqa: BLE001 - そのレースは「確認できない」として次へ
                trouble = server_trouble(exc)
                if trouble is not None:  # 5xx の HTTPError が SiteTrouble に変わらずに届いたときも同じ扱い
                    return site_down(trouble, rid, version)
                if is_net_failure(exc):
                    # 通信の不調は failed(連続の失敗 MAX_FAILS)に数えない。残りのレースは次の起動で(phase225)
                    write_journal(day, {"race_id": rid, "version": version, "result": "skipped", "why": "通信の不調(次の起動で取り直す)"})
                    summary["skipped"] += 1
                    return net_dns(exc)
                log.warning("race_id=%s の予想に失敗", rid, exc_info=True)
                rec = {"race_id": rid, "version": version, "result": "failed", "why": f"{type(exc).__name__}: {exc}"[:300]}
            write_journal(day, rec)
            if rec["result"] == "recorded":
                summary["recorded"] += 1
                fails = 0
            elif rec["result"] == "failed":
                summary["failed"] += 1
                fails += 1
                if fails >= MAX_FAILS:
                    return EXIT_FAILS, {**summary, "error": f"{MAX_FAILS} 回続けて失敗した"}
            else:
                summary["skipped"] += 1
        summary["targets"] = len(targets)
        summary["budget_used"] = budget.used
        return (EXIT_ERROR if summary["failed"] else EXIT_OK), summary
    finally:
        LOCK.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="中央の発走前の予想(自動、印 auto)")
    ap.add_argument("command", choices=("races", "morning", "pre"))
    ap.add_argument("--date", default=None)
    a = ap.parse_args(argv)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
                        handlers=[logging.FileHandler(LOG_DIR / "jra_live.log", encoding="utf-8")]
                        + ([logging.StreamHandler()] if sys.stderr is not None else []))
    day = a.date or datetime.now(JST).date().isoformat()
    _date.fromisoformat(day)
    code, out = run(a.command, day)
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
