"""phase212 期日の知らせ(設計 reports/phase212_notify_bet_design.md 4 章の S1〜S6)。

check(root, now, cfg, mem) は読むだけ(lock を取らない・印を作らない・消さない・DB を開かない)。
- S1 朝のまとめ(digest_times の最初、毎日必ず): 今日の期日・まだ数えていない月・期間で動いている取得
  (config/notify_running.json、phase257。v1.2 で中央の記録 3 つに「何レース中何レースを記録」)・C・D の空き。
  続いている至急と前のまとめからの分は state.apply が足す。
- S2 夜のまとめ(最後): 今日の購入の件数と使った額だけ(払戻・回収率・残高は書かない)。
- S3 期日の表 config/notify_schedule.json(STATUS.md の 3 章を普通の言葉で写す。日付と文だけ)。その日の朝のまとめに載せる。
- S4 月の件数を数える日: 2 つの records_manifest に前の月が無い(月末の 3 日後から)。
- S5 地方の ◎ の複勝の記録: counts.jsonl の最後の行の件数・抜け・変わったコードだけ(成績と向きは書かない)。
- S6 パドック映像の 400 本の晩の翌朝: data/paddock/runs.jsonl だけを読む(認証のファイルは読まない)。
ファイルを読むのは _json と _lines だけ。追記の JSONL は短く開いて読み、改行で終わらない最後の行は次の回へ。
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import state  # noqa: E402
from notify.state import Event  # noqa: E402

SCHEDULE = Path("config") / "notify_schedule.json"
# S4: (区別, 目録, 普通の名前, 添える言葉, 数え始めの月)
MONTHLY = (
    ("k1", Path("reports") / "phase150_logs" / "records_manifest.json", "勘の印の前向きの記録", "", "2026-10"),
    ("h113", Path("reports") / "phase160_logs" / "records_manifest.json", "中央の「固い」印の前向きの記録",
     "火曜の 22〜24 時と、時系列のオッズの週次の取得の最中は避けます。", "2026-10"),
)
LAG_DAYS = 3  # 月末の 3 日後から
PLACE_COUNTS = Path("reports") / "phase183_logs" / "counts.jsonl"
PLACE = "地方の ◎ の複勝の記録"
PADDOCK_RUNS = Path("data") / "paddock" / "runs.jsonl"
PADDOCK_NIGHT_CLIPS = 400
RUNNING = Path("config") / "notify_running.json"
PROGRESS_TARGETS = {"paddock_3b": "targets_3b.json"}  # progress の名前 → runs.jsonl の targets(取れた本数を足す)
JRA_RACES = Path("logs") / "jra_live"  # races_<日>.json: その日の中央の race_id の一覧(jra_live が開催日の朝に作る。空の日は作らない)
LATE_ODDS_CFG = Path("config") / "late_odds.json"  # 締切前の最後のオッズの記録の有効の条件(valid。記録を始める前に固定した物を読むだけ)
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Discord の書き方(phase257 v1.1): 行頭の ### は見出し、-# は小さい灰色の字、** は太字。LINE には send.plain_text で外して送る
HEADING, SUBTEXT = "### ", "-# "
LEDGERS = (("中央", Path("data") / "ipat"), ("地方", Path("data") / "nar_bet"))
NOT_SPENT = ("dry", "skip")  # 地方の使った額に数えない結果(scripts/nar_bet/guard.py の spent と同じ数え方)
_MONTH = re.compile(r"^\d{4}-\d{2}")


# ---- 読む(ここだけがファイルを開く)-----------------------------------------------------------------
def _json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _lines(p: Path) -> list[dict]:
    """追記だけの JSONL。改行で終わらない最後の行(書きかけ)と壊れた行は飛ばす。"""
    try:
        with open(p, "rb") as f:
            data = f.read()
    except OSError:
        return []
    rows = []
    for raw in data.split(b"\n")[:-1]:
        try:
            r = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(r, dict):
            rows.append(r)
    return rows


def _free_gb(drive: str) -> float | None:
    """空き(GB は 1e9。運用の N8 と launcher の閾値と同じ単位)。"""
    try:
        return shutil.disk_usage(f"{drive}:\\").free / 1e9
    except (OSError, ValueError):
        return None


# ---- S3 期日の表 ---------------------------------------------------------------------------------
def load_items(root: Path = ROOT) -> list[tuple[date, str]]:
    raw = _json(root / SCHEDULE)
    out = []
    for it in (raw.get("items") if isinstance(raw, dict) else None) or []:
        try:
            d, t = date.fromisoformat(it["date"]), str(it["text"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        if t:
            out.append((d, t))
    return out


# ---- S4 月の件数を数える日 ---------------------------------------------------------------------------
def _months(a: str, b: str) -> list[str]:
    y, m = int(a[:4]), int(a[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def due_month(now: datetime) -> str:
    """数える日が来ている一番新しい月(月末の LAG_DAYS 日後から)。"""
    e = now.date() - timedelta(days=LAG_DAYS - 1)
    y, m = (e.year - 1, 12) if e.month == 1 else (e.year, e.month - 1)
    return f"{y:04d}-{m:02d}"


def monthly(root: Path, now: datetime) -> tuple[list[Event], list[str]]:
    """(出来事, 朝のまとめに載せる「まだ」の行)。"""
    events, pending = [], []
    last = due_month(now)
    for key, rel, name, note, start in MONTHLY:
        man = _json(root / rel)
        if not isinstance(man, dict) or not isinstance(man.get("months"), dict):
            continue
        upto, end = last, man.get("end")
        if end is not None:
            if not _MONTH.match(str(end)):
                continue
            upto = min(last, str(end)[:7])
        for mon in _months(start, upto):
            missing = mon not in man["months"]
            label = f"{int(mon[:4])} 年 {int(mon[5:])} 月分"
            text = f"{name}の {label}を数える日です(数えたら台帳に 1 行)。{note}".strip()
            events.append(Event("S4", f"{key}:{mon}", missing, "info", text))  # 朝のまとめの「まだ」が毎朝つく
            if missing:
                pending.append(f"{name}の {label}を数える")
    return events, pending


# ---- S5 地方の ◎ の複勝の記録(件数だけ)------------------------------------------------------------
def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def place_trial(root: Path) -> list[Event]:
    rows = _lines(root / PLACE_COUNTS)
    if not rows:
        return []
    r, out = rows[-1], []
    target, n = _int(r.get("n_target")), _int(r.get("target_races"))
    if target and n is not None:
        reached = r.get("reached_on") is not None or n >= target
        out.append(Event("S5", "reached", reached, "warning",
                         f"{PLACE}が {target:,} レースに届きました(いま {n:,} レース)。"
                         "台帳に開始の行を書いてから、確かめを 1 回します。"))
    rate = (r.get("coverage") or {}).get("rate") if isinstance(r.get("coverage"), dict) else None
    if isinstance(rate, (int, float)) and not isinstance(rate, bool):
        out.append(Event("S5", "coverage", rate < 1, "info",
                         f"{PLACE}で、発走前の記録が取れた割合が {rate:.1%} です(抜けがあります)。"))
    ch = r.get("changed_modules")
    if isinstance(ch, list):
        out.append(Event("S5", "changed", bool(ch), "warning",
                         f"{PLACE}で、登録の後に変わったコードが {len(ch)} 個あります。"))
    return out


# ---- S6 パドック映像の 400 本の晩の翌朝 ----------------------------------------------------------------
def paddock(root: Path, now: datetime, mem: dict, morning) -> list[Event]:
    if mem.get("s6_done"):
        return []  # 最初の 1 晩だけ知らせる
    total: dict[date, int] = {}
    for r in _lines(root / PADDOCK_RUNS):
        started, clips = state.parse(r.get("started")), _int(r.get("clips"))
        if r.get("date") != "targets" or started is None or clips is None:
            continue
        night = (started - timedelta(hours=12)).date()  # 21:30〜翌 07:30 の晩は始まった日
        total[night] = total.get(night, 0) + clips
    for night in sorted(total):
        after = datetime.combine(night + timedelta(days=1), morning)
        if total[night] >= PADDOCK_NIGHT_CLIPS and after <= now and (now.date() - night).days <= 3:
            mem["s6_done"] = night.isoformat()
            return [Event("S6", night.isoformat(), None, "warning",
                          f"パドック映像が {night.month} 月 {night.day} 日の夜に {total[night]} 本取れました。"
                          "JRA-VAN のマイページとメールを確かめてください(何も無ければ 1 晩の上限を 1,000 本に上げる相談へ)。")]
    return []


# ---- 期間で動いている取得(phase257)--------------------------------------------------------------
def _date(v) -> date | None:
    try:
        return date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _md(d: date, today: date) -> str:
    """月日(年が違えば年から)。スラッシュは使わない(普通の言葉の文の決まり)。"""
    return f"{d.month}月{d.day}日" if d.year == today.year else f"{d.year}年{d.month}月{d.day}日"


def fetched_clips(root: Path, targets: str) -> int:
    """パドック映像の取得の記録 runs.jsonl から、その対象の取れた本数の合計。"""
    return sum(_int(r.get("clips")) or 0 for r in _lines(root / PADDOCK_RUNS)
               if r.get("date") == "targets" and r.get("targets") == targets)


def _s(v) -> str:
    return v.strip() if isinstance(v, str) else ""


# 中央の記録 3 つの進捗(phase257 v1.2): 数える日ごとに、その日のレースの一覧のうち使える記録があるレースを数える。
# 記録の道具は import しない(DB と購入の部品が入る)。置き場は一覧の行の records(コードに書かない)。
def _t10_t2(rows: list[dict], valid: dict) -> set:
    """締切前の最後のオッズ: T10 と T2 の ok の結果の行(同じ回が 2 つなら後の行)の発表が、道具の有効の条件
    (valid: T10 が発走の t10_announced_min 分前の範囲、T2 が t2_announced_min_from 分前以降で T10 より新しい)に合うレース。
    道具の counts の valid_races と同じ数え(tests/test_notify_schedule.py が同じ記録で比べる)。"""
    view: dict = {}
    for r in rows:
        if r.get("kind") == "result" and r.get("class") == "ok":
            view.setdefault(r.get("race_id"), {"post": r.get("post")})[r.get("slot")] = r
    lo, hi = valid["t10_announced_min"]
    out = set()
    for rid, x in view.items():
        t10, t2 = x.get("T10"), x.get("T2")
        if not t10 or not t2:
            continue
        try:
            post = datetime.fromisoformat(x["post"])
            m10 = (datetime.fromisoformat(t10["latest"]) - post).total_seconds() / 60
            m2 = (datetime.fromisoformat(t2["latest"]) - post).total_seconds() / 60
            ok = lo <= m10 <= hi and m2 >= valid["t2_announced_min_from"] and t2["latest"] > t10["latest"]
        except (KeyError, TypeError, ValueError):
            ok = False  # 発表の時刻が読めない行は使えない
        if ok:
            out.add(rid)
    return out


def _valid(rows: list[dict], _cfg=None) -> set:
    """1時間で急に売れた馬の札: valid が true の結果の行があるレース(道具の counts の valid_races と同じ)。"""
    return {r.get("race_id") for r in rows if r.get("kind") == "result" and r.get("valid") is True}


def _decided(rows: list[dict], _cfg=None) -> set:
    """直前の急落の試し: 決めの行の types に why が空の券種が 1 つ以上あるレース(10 分前と締切前がそろい、急落を見られた)。"""
    return {r.get("race_id") for r in rows if r.get("kind") == "decision" and isinstance(r.get("types"), dict)
            and any(isinstance(v, dict) and v.get("why") is None for v in r["types"].values())}


RACE_PROGRESS = {"t10_t2": ("calls", _t10_t2), "valid": ("calls", _valid), "decided": ("decisions", _decided)}  # 名前 → (ファイルの頭, 集め方)


class Unknown(Exception):
    """進捗を確かめられない(朝のまとめでは「進捗は確認できない」)。"""


def _by_day(d: Path, head: str, ext: str, since: str, until: str) -> dict[str, Path]:
    """d の <head>_<日><ext> のうち since ≤ 日 < until の物(日は ISO の文字列で比べる)。"""
    out = {}
    for p in d.glob(f"{head}_*{ext}"):
        day = p.name[len(head) + 1:-len(ext)]
        if _DAY.match(day) and since <= day < until:
            out[day] = p
    return out


def race_progress(root: Path, kind: str, records: str, since: date, today: date) -> tuple[int, int, int] | None:
    """(分母, 分子, 確かめられない日の数)。数える日 = since から昨日まで(今日は書きかけなので数えない)。
    分母はその日のレースの一覧の件数の和、分子はそのうち使える記録があるレース。一覧があって記録が無い日は分母だけに入る
    (止まった日が 0 で見える)。記録があって一覧が無い日・一覧が読めない日は、その日だけ数えずに日数を数える。
    数える日に一覧も記録も無ければ None。置き場が不正・有効の条件が読めないときは Unknown。"""
    head, got = RACE_PROGRESS[kind]
    rel = Path(records)
    if not records or rel.is_absolute() or rel.drive or ".." in rel.parts:
        raise Unknown("置き場")
    cfg = None
    if kind == "t10_t2":
        raw = _json(root / LATE_ODDS_CFG)
        cfg = raw.get("valid") if isinstance(raw, dict) else None
        if not isinstance(cfg, dict):
            raise Unknown("有効の条件")
    s, t = since.isoformat(), today.isoformat()
    recs = _by_day(root / rel, head, ".jsonl", s, t)
    lists = _by_day(root / JRA_RACES, "races", ".json", s, t)
    den = num = bad = 0
    for day in sorted(set(recs) | set(lists)):
        rows = _lines(recs[day]) if day in recs else []
        if day not in lists and not rows:
            continue  # 一覧も記録も無い日(開催が無い。jra_live ごと止まった開催日も、ここでは見分けられない)
        races = _json(lists[day]) if day in lists else None
        if not isinstance(races, list) or not all(isinstance(x, str) for x in races):
            bad += 1  # 記録があって一覧が無い・一覧が読めない日は、その日だけ数えない
            continue
        den += len(set(races))
        num += len(got(rows, cfg) & set(races))
    return (den, num, bad) if den or bad else None


def _progress(root: Path, it: dict, start: date | None, today: date) -> str | None:
    """一覧の行の進捗の文(出す物が無ければ None)。確かめられなければ Unknown。"""
    kind = _s(it.get("progress"))
    if not kind:
        return None
    tg = PROGRESS_TARGETS.get(kind)
    if tg:
        got, total = fetched_clips(root, tg), _int(it.get("total"))
        return f"{total:,} 本中 {got:,} 本を取得" if total else f"{got:,} 本を取得"
    if kind not in RACE_PROGRESS or start is None:
        raise Unknown("progress か from")
    if start > today:
        return None  # 始まる前は数えない(1 行目に「から」)
    r = race_progress(root, kind, _s(it.get("records")), start, today)
    if r is None:
        return None
    den, num, bad = r
    if not den:
        raise Unknown("数えられる日が無い")
    return f"{den:,} レース中 {num:,} レースを記録" + (f"({bad} 日は確認できない)" if bad else "")


def running_lines(root: Path, now: datetime) -> list[str]:
    """config/notify_running.json の行(終わりの日を過ぎた物は載せない)。読めなければ空。"""
    raw = _json(root / RUNNING)
    items = raw.get("items") if isinstance(raw, dict) else None
    today, out = now.date(), []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not _s(it.get("name")):
            continue
        start, until = _date(it.get("from")), _date(it.get("until"))
        if (it.get("from") and start is None) or (it.get("until") and until is None):
            continue  # 日付の書き違いの行は載せない(本物の一覧はテストが確かめる)
        if until is not None and until < today:
            continue
        period = []  # 1 行目: 太字の名前の後に「いつまで」(v1.1、11/10 ユーザーが見本の B を選んだ)
        if start is not None and start > today:
            period.append(f"{_md(start, today)}から")
        if until is not None:
            n = (until - today).days
            period.append(f"{_md(until, today)}まで" + ("(今日が最後)" if n == 0 else f"(あと {n} 日)"))
        elif _s(it.get("until_text")):
            period.append(_s(it.get("until_text")))
        detail = [_s(it.get("when"))] if _s(it.get("when")) else []  # 2 行目: 小さい灰色の字でくわしく
        try:
            got = _progress(root, it, start, today)
        except Exception:  # noqa: BLE001 1 つの項目の記録の不具合で、ほかの項目と朝のまとめを止めない(v1.2)
            got = "進捗は確認できない"
        if got:
            detail.append(got)
        if _s(it.get("goal")):
            detail.append(_s(it.get("goal")))
        out.append(f"**{_s(it.get('name'))}**" + ("　" + "・".join(period) if period else ""))
        if detail:
            out.append(SUBTEXT + "。".join(detail))
    return out


# ---- S1・S2 の中身 -------------------------------------------------------------------------------
def disk_line(cfg: dict) -> str:
    drives = [d for d in (cfg.get("disk_gb") or {"C": {}, "D": {}}) if isinstance(d, str) and len(d) == 1]
    parts = []
    for d in drives or ["C", "D"]:
        gb = _free_gb(d)
        parts.append(f"{d} は見えません" if gb is None else f"{d} {gb:,.0f} GB")
    return "ディスクの空き: " + "・".join(parts)


def morning_body(root: Path, now: datetime, cfg: dict, pending: list[str]) -> str:
    today = [t for d, t in load_items(root) if d == now.date()]
    lines = []
    if today or pending:
        lines.append(HEADING + "今日の期日")
        lines += ["・" + t for t in today]
        lines += ["・まだ: " + p for p in pending]
    try:
        running = running_lines(root, now)
    except Exception:  # noqa: BLE001 一覧の不具合で朝のまとめを止めない
        running = ["・一覧の設定が読めません(設定ファイルを確かめてください)"]
    if running:
        lines.append(HEADING + "期間で動いている取得")
        lines += running
    lines.append(SUBTEXT + disk_line(cfg))
    return "\n".join(lines)


def _spent_jra(rows: list[dict]) -> tuple[int, int]:
    """中央: 本番(live)の intent の件数と額(結果が不明でも使ったとみなす)。"""
    xs = [r for r in rows if r.get("kind") == "intent" and r.get("live") is True and _int(r.get("amount"))]
    return len(xs), sum(r["amount"] for r in xs)


def _spent_nar(rows: list[dict]) -> tuple[int, int]:
    """地方: intent から、結果が dry・skip のものを除く(結果なし・不明・手買いの予定は数える)。"""
    last = {r.get("id"): r.get("status") for r in rows if r.get("kind") == "result"}
    xs = [r for r in rows if r.get("kind") == "intent" and _int(r.get("amount")) and last.get(r.get("id")) not in NOT_SPENT]
    return len(xs), sum(r["amount"] for r in xs)


def evening_body(root: Path, now: datetime) -> str:
    """今日の購入の件数と使った額だけ。無ければ空。"""
    parts = []
    for (name, rel), fn in zip(LEDGERS, (_spent_jra, _spent_nar)):
        n, yen = fn(_lines(root / rel / f"ledger_{now:%Y%m%d}.jsonl"))
        if n:
            parts.append(f"{name} {n} 件 {yen:,} 円")
    if not parts:
        return ""
    note = "(地方は手で買う予定を含む)" if any(p.startswith("地方") for p in parts) else ""
    return "今日の購入: " + "・".join(parts) + note


# ---- 口 -----------------------------------------------------------------------------------------
def check(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    now = state.naive(now)
    s = state.complete(cfg)
    morning, evening = state.digest_times(s)
    events, pending = monthly(root, now)
    events += place_trial(root)
    events += paddock(root, now, mem, morning)
    today, t = now.date().isoformat(), now.time()
    if morning <= t < evening and mem.get("s1") != today:
        mem["s1"] = today
        events.append(Event("S1", today, None, "info", morning_body(root, now, s, pending)))
    if t >= evening and mem.get("s2") != today:
        mem["s2"] = today
        events.append(Event("S2", today, None, "info", evening_body(root, now)))
    return events
