"""phase287 初ブリンカーの札(中央・表示だけ、設計 reports/phase287_first_blinker_design.md)。

- 初ブリンカー(phase35 と同じ): 今回着用し、今回より前の中央の走(障害を含む。取消・競走除外は走に数えない)が 1 走以上あり、
  そのすべてで着用していない。前走なし・地方か海外の走がある馬(runs_ext。着用の値が無い)は「確かめられない」で出さない。
- 今回の着用: data/blinker_today/<日>.json(scripts/blinker_today.py fetch が 0B15 の SE から書く写し)。race_id + 馬番で引く。
- 過去の着用: keiba_jv_hist.db runs(2012〜2019)+ keiba_jv.db entries_jv(2020〜、月曜の週次)+ entries_jv の最後の日 L より後の
  開催日の写し。L より後・今日より前の中央の開催日に写しが 1 つでも無ければ、その日は 1 頭も出さない(履歴の穴)。
  写しは朝の出馬表の版(取消を知らない)なので、着用 1 は着用に数え(初を減らす側)、着用 0 は走に数える。
- 読むだけ(DB は読み取り専用)。予想・判定・買い目・自動購入には使わない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "first_blinker.json"
DATA_DIR = ROOT / "data" / "blinker_today"
JV_DB = ROOT / "keiba_jv.db"
HIST_DB = ROOT / "keiba_jv_hist.db"
MAIN_DB = ROOT / "keiba.db"
JRA_LIVE_DIR = ROOT / "logs" / "jra_live"
NOT_RUN = {"取消", "競走除外"}  # 走に数えない(着用 1 なら着用には数える)
LABEL = "初ブリンカー"
NOTE = "今回はじめてブリンカーを着ける馬(中央の前走はすべて着けていない)。"
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CACHE: dict = {}


# ---- 定義(テストあり) --------------------------------------------------------------------------
def classify(today_blinker: bool, prior: list[tuple[str, int, str | None]], has_ext: bool) -> bool | None:
    """True = 初ブリンカー / False = 初ではない / None = 確かめられない。prior = [(日付, 着用 0/1, 異常区分)]。"""
    if not today_blinker:
        return False
    if any(int(b) for _, b, _ in prior):
        return False
    if has_ext:
        return None
    if not any(ab not in NOT_RUN for _, _, ab in prior):
        return None
    return True


def gap_days(jv_last: str | None, day: str, race_days: set[str], copy_ok) -> list[str]:
    """L より後・day より前の中央の開催日のうち、写しが ok でない日(履歴の穴)。L が無ければ day 自体を穴として返す。"""
    if not jv_last:
        return [day]
    return sorted(d for d in race_days if jv_last < d < day and not copy_ok(d))


# ---- 読み込み(読むだけ) ------------------------------------------------------------------------
@lru_cache(maxsize=4)
def load_config(path: Path = CONFIG) -> dict:
    """作り直し 1 回の中では 1 回だけ読む(site_central_jockey.load と同じ)。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無ければ札を出さない
        return {}


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)


def load_copy(day: str, data_dir: Path = DATA_DIR) -> dict | None:
    """その日の写し(status ok のときだけ)。無い・壊れている・ok でなければ None。"""
    if not _DAY.fullmatch(day or ""):
        return None
    try:
        d = json.loads((Path(data_dir) / f"{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if d.get("status") == "ok" and d.get("day") == day and d.get("races") else None


def central_race_days(lo: str, hi: str, main_db: Path = MAIN_DB, live_dir: Path = JRA_LIVE_DIR) -> set[str]:
    """lo より後・hi より前の中央の開催日(keiba.db の races の場 01〜10 と、jra_live の日の記録のファイルの日を合わせる)。"""
    days: set[str] = set()
    try:
        c = ro(main_db)
        try:
            days |= {r[0] for r in c.execute(
                "SELECT DISTINCT date FROM races WHERE date > ? AND date < ? AND substr(race_id, 5, 2) BETWEEN '01' AND '10'", (lo, hi))}
        finally:
            c.close()
    except sqlite3.Error:
        pass
    for p in Path(live_dir).glob("*.jsonl"):
        if _DAY.fullmatch(p.stem) and lo < p.stem < hi:
            days.add(p.stem)
    return days


def history(hids: set[str], day: str, jv_db: Path = JV_DB, hist_db: Path = HIST_DB) -> tuple[dict, set, str | None]:
    """({馬: [(日付, 着用, 異常区分)]}, 地方・海外の走がある馬, entries_jv の最後の日)。day より前の走だけ。"""
    prior: dict[str, list] = {h: [] for h in hids}
    ext: set[str] = set()
    q = ",".join("?" * len(hids))
    c = ro(jv_db)
    try:
        last = c.execute("SELECT max(date) FROM entries_jv").fetchone()[0]
        if hids:
            for hid, d, b, ab in c.execute(f"SELECT horse_id, date, blinker, abnormal FROM entries_jv WHERE horse_id IN ({q}) AND date < ?",
                                           (*hids, day)):
                prior[hid].append((d, int(b or 0), ab))
            ext = {r[0] for r in c.execute(f"SELECT DISTINCT horse_id FROM runs_ext WHERE horse_id IN ({q}) AND date < ?", (*hids, day))}
    finally:
        c.close()
    if hids:
        h = ro(hist_db)
        try:
            for hid, d, b, ab in h.execute(f"SELECT horse_id, date, blinker, abnormal FROM runs WHERE horse_id IN ({q}) AND date < ?",
                                           (*hids, day)):
                prior[hid].append((d, int(b or 0), ab))
        finally:
            h.close()
    return prior, ext, last


def judge_day(day: str, data_dir: Path = DATA_DIR, jv_db: Path = JV_DB, hist_db: Path = HIST_DB,
              main_db: Path = MAIN_DB, live_dir: Path = JRA_LIVE_DIR) -> dict:
    """その日の全レースの判定。{"status": ok / no_copy / gap, "first": {race_id: {馬番: 名前}}, "missing": [日]}。"""
    today = load_copy(day, data_dir)
    if today is None:
        return {"status": "no_copy", "first": {}, "missing": []}
    hids = {h["horse_id"] for hs in today["races"].values() for h in hs.values() if h.get("blinker")}
    prior, ext, last = history(hids, day, jv_db, hist_db)
    days = central_race_days(last or "", day, main_db, live_dir) if last else set()
    missing = gap_days(last, day, days, lambda d: load_copy(d, data_dir) is not None)
    if missing:
        return {"status": "gap", "first": {}, "missing": missing, "jv_last": last}
    for d in sorted(days):  # L より後の開催日は写しの着用を履歴に足す
        cp = load_copy(d, data_dir) or {}
        for hs in (cp.get("races") or {}).values():
            for h in hs.values():
                if h.get("horse_id") in prior:
                    prior[h["horse_id"]].append((d, int(bool(h.get("blinker"))), None))
    first: dict[str, dict[int, str]] = {}
    for rid, hs in today["races"].items():
        for num, h in hs.items():
            if classify(bool(h.get("blinker")), prior.get(h.get("horse_id"), []), h.get("horse_id") in ext) is True:
                first.setdefault(rid, {})[int(num)] = h.get("name") or ""
    return {"status": "ok", "first": first, "missing": [], "jv_last": last}


def judged_path(day: str, data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / f"{day}.first.json"


def load_judged(day: str, data_dir: Path = DATA_DIR) -> dict | None:
    """blinker_today.py が取得の後に 1 回だけ書いた判定。無い・壊れていれば None(画面は DB を読まない)。"""
    if not _DAY.fullmatch(day or ""):
        return None
    if day in _CACHE:
        return _CACHE[day]
    try:
        d = json.loads(judged_path(day, data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if d.get("day") != day:
        return None
    _CACHE[day] = d
    return d


# ---- 画面 ---------------------------------------------------------------------------------------
def central(row: dict, cfg: dict | None = None, data_dir: Path = DATA_DIR) -> dict | None:
    """{"status": ..., "by_num": {馬番: 名前}}。始める日より前・日付の形でない行は None。判定のファイルが無ければ status no_judged。"""
    cfg = load_config() if cfg is None else cfg
    date = str(row.get("date") or "")
    if not cfg.get("enabled") or not cfg.get("start") or not _DAY.fullmatch(date) or date < str(cfg["start"]):
        return None
    res = load_judged(date, data_dir)
    if res is None:
        return {"status": "no_judged", "missing": [], "by_num": {}}
    by = (res.get("first") or {}).get(str(row.get("rid")), {}) if res.get("status") == "ok" else {}
    return {"status": res.get("status"), "missing": res.get("missing") or [], "by_num": {int(k): v for k, v in by.items()}}


def tag_html(res: dict | None, num, esc) -> str:
    if not res or num is None:
        return ""
    try:
        if int(num) not in res.get("by_num", {}):
            return ""
    except (TypeError, ValueError):
        return ""
    return f"<span class='tag' title='{esc(NOTE)}'>{LABEL}</span>"


def soon_list(res: dict | None, meta: dict | None) -> list[tuple]:
    """直前の画面の行の中身 [(馬番, 枠, 名前)](馬番の順)。枠は出馬表の保存から引く(無ければ None)。"""
    if not res or not res.get("by_num"):
        return []
    frames = {}
    for h in ((meta or {}).get("horses") or {}).values() if isinstance((meta or {}).get("horses"), dict) else ((meta or {}).get("horses") or []):
        if isinstance(h, dict) and h.get("num") is not None:
            frames[int(h["num"])] = h.get("frame")
    return [(n, frames.get(n), nm) for n, nm in sorted(res["by_num"].items())]
