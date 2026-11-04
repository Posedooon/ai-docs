"""phase212: 地方の投票の共通の守り(設計 reports/phase212_notify_bet_design.md 5 章。中央の phase186 と同じ型)。

手買い(manual.py)も SPAT4 の自動操作(spat4.py)もここを通す。1 回の流れ:
  with locked(root):                                  判定〜intent〜結果の全体を囲う
      stop_reason(root) → read_rows(root, 日) → check(bet, rows, now=…, cfg=…)
      write_intent(root, bet, …)                       fsync してから送る。書けなければ例外 → 送らない
      (送る)→ write_result(root, intent の id, 状態)    書けなければ STOP を作ってから例外
上限の天井(1 点・1 レース・1 日)は config/nar_bet.json、100 円単位。同じ鍵(日・場・R・券種・組番)は
手買い・自動・買う口を問わず先着 1 回(結果が dry のものだけ除く)。使った額は intent の和から結果が dry・skip のものを
除く(結果の無い intent・不明・手買いの未記録も数える)。記録が読めない・壊れていれば何も通さない。
締切は買う口ごと: SPAT4 の南関東は発走 60 秒前、他地区の SPAT4 と即PAT の地方は 120 秒前(history 1 章、公式)。
通信しない・DB を開かない・秘密を持たない。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JST = timezone(timedelta(hours=9))
UNIT = 100  # 円。SPAT4・即PAT とも 100 円単位
VENUES = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
          "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀",
          "65": "帯広"}  # scripts/nar_jockey_track.py の表 + ばんえい。race_id の 5〜6 桁目(src/keiba_ai/nar.py)
MINAMI = frozenset({"42", "43", "44", "45"})  # 南関東 4 場(src/keiba_ai/nar_model.py の REGION)
BANEI = "65"  # src/keiba_ai/nar.py の BANEI_TRACK_CODE
BET_TYPES = {  # 券種: (頭数, 順番が意味を持つか)。枠単・重勝式は除く
    "TANSYO": (1, False), "FUKUSHO": (1, False), "UMAREN": (2, False), "WIDE": (2, False),
    "UMATAN": (2, True), "SANRENPUKU": (3, False), "SANRENTAN": (3, True)}
TYPE_NAMES = {"TANSYO": "単勝", "FUKUSHO": "複勝", "UMAREN": "馬連", "WIDE": "ワイド", "UMATAN": "馬単",
              "SANRENPUKU": "3連複", "SANRENTAN": "3連単"}
ROUTES = {"spat4": "SPAT4", "jra_nar": "即PAT"}
MODES = ("manual", "spat4")
STATUSES = ("ok", "unknown", "dry", "done", "skip", "refused")
NOT_SPENT = ("dry", "skip")  # 使った額に数えない結果
FLOOR_SEC = {"spat4_minami": 60, "spat4_other": 120, "jra_nar": 120}  # 公式の締切(発走の何秒前)。これより短くはできない
DEFAULTS = {"bet_max": 1000, "race_max": 3000, "day_max": 30000, "deadline_sec": dict(FLOOR_SEC),
            "auto_margin_sec": 2, "manual_margin_sec": 300, "banei_jra_nar": False}
REASONS = {  # 断る理由の普通の言葉
    "bad_date": "日付の形が違う", "bad_race_id": "race_id が地方の 12 桁でない", "unknown_venue": "場のコードが表に無い",
    "race_date_mismatch": "race_id と日付が合わない", "bad_race_no": "R が 1〜12 でない", "bad_type": "券種が対象でない",
    "bad_numbers": "馬番の数・範囲・重なりが違う", "bad_amount": "金額は 100 円単位", "bad_route": "買う口は spat4 か jra_nar",
    "bad_mode": "mode が違う(自動は SPAT4 だけ)", "not_today": "今日のレースでない",
    "no_post": "発走時刻が分からない(--post HH:MM で入れる)", "bad_post": "発走時刻の形が違う(HH:MM)",
    "post_date_mismatch": "発走時刻の日付が違う", "after_deadline": "締切に間に合わない(手で買うときは締切の 5 分前まで)",
    "banei_jra_nar": "ばんえいは即PAT の地方で買えない恐れ(config の banei_jra_nar で切り替え)",
    "duplicate": "同じ買い目が今日すでにある(手買い・自動・買う口を問わず 1 回)", "over_bet_cap": "1 点の上限を超える",
    "over_race_cap": "1 レースの上限を超える", "over_day_cap": "1 日の上限を超える", "stop": "止めの印(data/nar_bet/STOP)がある",
    "lock": "他の記録が動いている(lock)", "ledger_broken": "記録が読めない・壊れている", "ledger_write_failed": "記録が書けない",
    "bad_config": "config/nar_bet.json が読めない・値が違う"}


class LedgerError(ValueError):
    """記録が読めない・壊れている(何も通さない)。"""


class ConfigError(ValueError):
    pass


class LockBusy(RuntimeError):
    pass


@dataclass(frozen=True)
class Bet:
    date: str  # YYYYMMDD
    race_id: str  # 地方の 12 桁(年 4・場 2・月日 4・R 2)
    bet_type: str
    numbers: tuple[int, ...]
    amount: int  # 円
    route: str  # spat4・jra_nar(即PAT の地方)
    mode: str  # manual(手で買う)・spat4(画面の自動操作)
    post: datetime | None  # 発走

    @property
    def venue(self) -> str:
        return self.race_id[4:6]

    @property
    def race_no(self) -> int:
        return int(self.race_id[10:12])

    def combo(self) -> tuple[int, ...]:
        """組番。連の順不同の券種は昇順。"""
        return tuple(self.numbers) if BET_TYPES[self.bet_type][1] else tuple(sorted(self.numbers))


def explain(code: str) -> str:
    return REASONS.get(code, code)


def parse_day(s: str) -> str:
    """YYYY-MM-DD か YYYYMMDD → YYYYMMDD(パスに入るので形を確かめる)。"""
    ymd = s.replace("-", "") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else s
    if not re.fullmatch(r"\d{8}", ymd or ""):
        raise ValueError("日付の形が違う")
    datetime.strptime(ymd, "%Y%m%d")
    return ymd


def at_jst(t: datetime) -> datetime:
    return t.replace(tzinfo=JST) if t.tzinfo is None else t.astimezone(JST)


def iso(t: datetime) -> str:
    return at_jst(t).isoformat(timespec="seconds")


def bet_key(bet: Bet) -> str:
    """日・場・R・券種・組番(連の順不同は昇順)。mode と買う口は入れない(口を問わず 1 回)。"""
    combo = "-".join(f"{n:02d}" for n in bet.combo())
    return f"{bet.date}|{bet.venue}|{bet.race_no:02d}|{bet.bet_type}|{combo}"


def fmt_numbers(bet_type: str, numbers) -> str:
    return ("→" if BET_TYPES.get(bet_type, (0, False))[1] else "-").join(str(n) for n in numbers)


def label(row: dict) -> str:
    """intent の行 → 「大井 11R 馬連 3-5 500円」。"""
    return (f"{row['venue']} {row['race_no']}R {TYPE_NAMES.get(row['bet_type'], row['bet_type'])} "
            f"{fmt_numbers(row['bet_type'], row['numbers'])} {row['amount']:,}円")


# ---- 置き場 -----------------------------------------------------------------------------------
def bet_dir(root: Path) -> Path:
    return Path(root) / "data" / "nar_bet"


def ledger_path(root: Path, date: str) -> Path:
    return bet_dir(root) / f"ledger_{parse_day(date)}.jsonl"


def stop_path(root: Path) -> Path:
    return bet_dir(root) / "STOP"


def lock_path(root: Path) -> Path:
    return bet_dir(root) / "nar_bet.lock"


# ---- 設定 -------------------------------------------------------------------------------------
def load_cfg(root: Path = ROOT) -> dict:
    """config/nar_bet.json を既定に重ねる(知らない鍵は残す。spat4 などが使う)。値が違えば ConfigError(何も通さない)。"""
    cfg = json.loads(json.dumps(DEFAULTS))
    p = Path(root) / "config" / "nar_bet.json"
    if p.exists():
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ConfigError("config/nar_bet.json が読めない") from None
        if not isinstance(obj, dict):
            raise ConfigError("config/nar_bet.json の形が違う")
        for k, v in obj.items():
            cfg[k] = {**cfg[k], **v} if k == "deadline_sec" and isinstance(v, dict) else v
    _validate_cfg(cfg)
    return cfg


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _validate_cfg(cfg: dict) -> None:
    for k in ("bet_max", "race_max", "day_max"):
        v = cfg.get(k)
        if not (isinstance(v, int) and not isinstance(v, bool) and v >= UNIT and v % UNIT == 0):
            raise ConfigError(f"{k} は 100 円単位の正の整数")
    if not cfg["bet_max"] <= cfg["race_max"] <= cfg["day_max"]:
        raise ConfigError("bet_max ≤ race_max ≤ day_max でない")
    d = cfg.get("deadline_sec")
    for k, floor in FLOOR_SEC.items():
        if not (isinstance(d, dict) and _num(d.get(k)) and d[k] >= floor):
            raise ConfigError(f"deadline_sec.{k} は {floor} 秒以上(公式の締切)")
    for k in ("auto_margin_sec", "manual_margin_sec"):
        if not (_num(cfg.get(k)) and cfg[k] >= 0):
            raise ConfigError(f"{k} は 0 以上の秒")
    if not isinstance(cfg.get("banei_jra_nar"), bool):
        raise ConfigError("banei_jra_nar は true か false")


# ---- 判定 -------------------------------------------------------------------------------------
def shape_errors(bet: Bet) -> list[str]:
    """形の確かめ(ここが通らなければ後の判定はしない)。"""
    why = []
    try:
        parse_day(bet.date)
        day_ok = True
    except (ValueError, TypeError, AttributeError):
        why.append("bad_date")
        day_ok = False
    rid = bet.race_id
    if not (isinstance(rid, str) and len(rid) == 12 and rid.isdigit()):
        why.append("bad_race_id")
    else:
        if rid[4:6] not in VENUES:
            why.append("unknown_venue")
        if day_ok and (rid[:4] != bet.date[:4] or rid[6:10] != bet.date[4:8]):
            why.append("race_date_mismatch")
        if not 1 <= int(rid[10:12]) <= 12:
            why.append("bad_race_no")
    if bet.bet_type not in BET_TYPES:
        why.append("bad_type")
    else:
        n, _ = BET_TYPES[bet.bet_type]
        nums = bet.numbers
        if not (isinstance(nums, tuple) and len(nums) == n and len(set(nums)) == n
                and all(isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 18 for x in nums)):
            why.append("bad_numbers")
    a = bet.amount
    if not (isinstance(a, int) and not isinstance(a, bool) and a >= UNIT and a % UNIT == 0):
        why.append("bad_amount")
    if bet.route not in ROUTES:
        why.append("bad_route")
    if bet.mode not in MODES or (bet.mode == "spat4" and bet.route != "spat4"):
        why.append("bad_mode")
    return why


def deadline(bet: Bet, cfg: dict) -> datetime:
    """買う口ごとの締切(発走 − 60 秒か 120 秒)。発走が無ければ ValueError。"""
    if bet.post is None:
        raise ValueError("発走時刻が無い")
    d = cfg["deadline_sec"]
    if bet.route == "spat4":
        sec = d["spat4_minami"] if bet.venue in MINAMI else d["spat4_other"]
    else:
        sec = d["jra_nar"]
    return at_jst(bet.post) - timedelta(seconds=sec)


def last_status(rows: list[dict]) -> dict[str, str]:
    """intent の id → 最後の結果の状態。"""
    out = {}
    for r in rows:
        if r.get("kind") == "result":
            out[r["id"]] = r["status"]
    return out


def status_of(row: dict, last: dict[str, str]) -> str:
    """intent の状態。結果が無ければ手買いは planned(未記録)、自動は pending(結果なし)。"""
    return last.get(row["id"]) or ("planned" if row.get("mode") == "manual" else "pending")


def spent(rows: list[dict], race_id: str | None = None) -> int:
    """使った額: intent の和から、結果が dry・skip のものを除く(結果なし・不明・未記録は数える)。"""
    last = last_status(rows)
    return sum(r["amount"] for r in rows if r.get("kind") == "intent" and last.get(r["id"]) not in NOT_SPENT
               and (race_id is None or r.get("race_id") == race_id))


def check(bet: Bet, rows: list[dict], *, now: datetime, cfg: dict, day_cap: int | None = None) -> list[str]:
    """断る理由(空なら通る)。day_cap は自動の arm の 1 日の上限(天井 day_max との小さい方を使う)。
    STOP・lock・記録の読み書きは呼び手が先に扱う。"""
    why = shape_errors(bet)
    if why:
        return why
    now = at_jst(now)
    if bet.date != now.strftime("%Y%m%d"):
        why.append("not_today")
    if bet.route == "jra_nar" and bet.venue == BANEI and not cfg["banei_jra_nar"]:
        why.append("banei_jra_nar")
    if bet.post is None:
        why.append("no_post")
    else:
        if at_jst(bet.post).strftime("%Y%m%d") != bet.date:
            why.append("post_date_mismatch")
        margin = cfg["manual_margin_sec"] if bet.mode == "manual" else cfg["auto_margin_sec"]
        if now > deadline(bet, cfg) - timedelta(seconds=margin):
            why.append("after_deadline")
    key, last = bet_key(bet), last_status(rows)
    if any(r.get("kind") == "intent" and r.get("key") == key and last.get(r["id"]) != "dry" for r in rows):
        why.append("duplicate")
    if bet.amount > cfg["bet_max"]:
        why.append("over_bet_cap")
    if spent(rows, bet.race_id) + bet.amount > cfg["race_max"]:
        why.append("over_race_cap")
    cap = cfg["day_max"] if day_cap is None else min(int(day_cap), cfg["day_max"])
    if spent(rows) + bet.amount > cap:
        why.append("over_day_cap")
    return why


# ---- 記録 -------------------------------------------------------------------------------------
def _validate_row(r, i: int) -> None:
    def s(k):
        return isinstance(r.get(k), str) and r[k] != ""

    if not isinstance(r, dict):
        raise LedgerError(f"{i} 行目が JSON の辞書でない")
    if r.get("kind") == "intent":
        a = r.get("amount")
        if not (s("id") and s("key") and s("race_id") and isinstance(a, int) and not isinstance(a, bool) and a >= 0):
            raise LedgerError(f"{i} 行目の intent に欠けがある")
    elif r.get("kind") == "result":
        if not (s("id") and r.get("status") in STATUSES):
            raise LedgerError(f"{i} 行目の結果に欠けがある")
    else:
        raise LedgerError(f"{i} 行目の kind が知らない値")


def read_rows(root: Path, date: str) -> list[dict]:
    """その日の記録。無ければ []。読めない・最後の行が切れている・形が違えば LedgerError。"""
    p = ledger_path(root, date)
    if not p.exists():
        return []
    try:
        raw = p.read_bytes()
    except OSError as e:
        raise LedgerError(f"記録が読めない({type(e).__name__})") from None
    if raw and not raw.endswith(b"\n"):
        raise LedgerError("最後の行が途中で切れている")
    rows = []
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise LedgerError("記録の文字コードが違う") from None
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            raise LedgerError(f"{i} 行目が JSON でない") from None
        _validate_row(r, i)
        rows.append(r)
    return rows


def _append_line(path: Path, row: dict) -> None:
    """1 行を追記して fsync(送る前の intent を確実に残す)。失敗は例外のまま返す。
    普通の open は読み手と共有できる形で開く(Windows でも読み手が開いたままで書ける)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as f:
        f.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def write_intent(root: Path, bet: Bet, *, cfg: dict | None = None, now: datetime | None = None, live: bool = False,
                 **extra) -> dict:
    """送る前の intent の行を書いて fsync。書けなければ OSError(呼び手は送らない)。"""
    cfg = cfg or load_cfg(root)
    if shape_errors(bet) or bet.post is None:
        raise ValueError("形の違う買い目は記録しない")
    now = now or datetime.now(JST)
    ids = {r["id"] for r in read_rows(root, bet.date) if r.get("kind") == "intent"}
    rid = f"{bet.date}-{uuid.uuid4().hex[:8]}"
    while rid in ids:
        rid = f"{bet.date}-{uuid.uuid4().hex[:8]}"
    row = {"kind": "intent", "id": rid, "at": iso(now), "key": bet_key(bet), "mode": bet.mode, "route": bet.route,
           "live": bool(live), "date": bet.date, "race_id": bet.race_id, "venue": VENUES[bet.venue], "race_no": bet.race_no,
           "bet_type": bet.bet_type, "numbers": list(bet.combo()), "amount": bet.amount,
           "post": at_jst(bet.post).strftime("%H:%M"), "deadline": iso(deadline(bet, cfg))}
    clash = set(extra) & set(row)
    if clash:
        raise ValueError(f"決まった欄は上書きしない: {sorted(clash)}")
    row.update(extra)
    _append_line(ledger_path(root, bet.date), row)
    return row


def write_result(root: Path, intent_id: str, status: str, *, date: str | None = None, now: datetime | None = None,
                 stop_on_fail: bool = True, **extra) -> dict:
    """結果の行。日は id の頭(YYYYMMDD-)から。書けなければ STOP を作ってから OSError(送った後の記録の失敗は全部止める)。
    受付番号などを extra で残してよいが、通知・画面には出さない。"""
    if status not in STATUSES:
        raise ValueError("結果の状態が違う")
    day = parse_day(date or intent_id.split("-", 1)[0])
    row = {"kind": "result", "id": intent_id, "at": iso(now or datetime.now(JST)), "status": status}
    clash = set(extra) & set(row)
    if clash:
        raise ValueError(f"決まった欄は上書きしない: {sorted(clash)}")
    row.update(extra)
    try:
        _append_line(ledger_path(root, day), row)
    except OSError:
        if stop_on_fail:
            try:
                make_stop(root, "result_write_failed")
            except OSError:
                pass
        raise
    return row


# ---- 止めの印・lock -----------------------------------------------------------------------------
def stop_reason(root: Path) -> str | None:
    """STOP があればその理由(読めなくても止める)。"""
    p = stop_path(root)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("reason") or "理由なし"
    except (OSError, ValueError, AttributeError):
        return "印が読めない"


def make_stop(root: Path, reason: str) -> None:
    """STOP を作る(既にあれば最初の理由を残す)。消すのはユーザー。"""
    p = stop_path(root)
    if p.exists():
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"at": iso(datetime.now(JST)), "reason": reason}, ensure_ascii=False), encoding="utf-8")


@contextmanager
def locked(root: Path):
    """data/nar_bet/nar_bet.lock を持つ(あれば LockBusy)。1 回の判定〜intent〜結果の全体を囲う。"""
    p = lock_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise LockBusy("lock がある(他の記録が動いているか、前回の残り)") from None
    try:
        os.write(fd, f"nar_bet {os.getpid()} {iso(datetime.now(JST))}".encode())
        yield p
    finally:
        os.close(fd)
        try:
            p.unlink()
        except OSError:
            pass
