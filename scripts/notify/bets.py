"""phase212 の購入の条件 P1〜P7・M1・M2(設計 reports/phase212_notify_bet_design.md 4 章。表の細部は phase212_history.md 2 章)。

check(root, now, cfg, mem) -> list[Event] を見張り(watch.py)が 30 秒ごとに呼ぶ。読むだけ:
- data/ipat/(中央の自動購入 phase186)と data/nar_bet/(地方の投票)の記録・arm・止めの印・lock を作らない・消さない・
  書かない。ファイルは書き手の追記と削除を妨げない共有の形で短く開く(ops.open_shared。普通の open で lock・arm を
  開いていると、書き手の片づけ・disarm が落ちる)。lock の中身は 10 分を超えて残っているときだけ読む。
- 記録は追記だけの JSONL を前回の位置から読み、改行で終わらない最後の行は次の回へ。位置と、許可した欄(ALLOWED)だけに
  した行は mem に持つ。
- 文は場・R・券種・馬番・金額・締切・買う口・件数・使った額と上限だけ。受付番号・投票の行・備考・戦略の名前・
  認証・残高・払戻・断った理由の細部・止めの印の理由は出さない(理由は表 REASON_WORDS の言葉だけ)。
- 中央の arm の有効の判定は、中央の購入のモジュールの armed_cap と load_config の写し(あちらの名前はここに書かない)。
  地方の SPAT4 の arm は nar_bet/spat4.py の armed_cap の写し(読み方を共有の形にするため)。どちらも
  tests/test_notify_bets_arm.py で同じ答えかを照らす。あちらを変えたらここも直す。
1 回きりの出来事(bad=None)は、日ごとの mem["…"]["done"] でも重ねない。購入の至急は夜も音あり(night_sound=True)。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import guard as nar_guard  # noqa: E402
from notify.ops import JST, Event, naive, parse_t, proc_info, read_new, read_small  # noqa: E402

JRA_VENUES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京",
              "08": "京都", "09": "阪神", "10": "小倉"}
JRA_TYPES = {"TANSYO": "単勝", "FUKUSYO": "複勝", "WAKUREN": "枠連", "UMAREN": "馬連", "WIDE": "ワイド", "UMATAN": "馬単",
             "SANRENPUKU": "3連複", "SANRENTAN": "3連単"}
ORDERED = frozenset({"UMATAN", "SANRENTAN"})  # 順番が意味を持つ券種(「→」でつなぐ)
IPAT_DEFAULTS = {"bet_max": 1000, "race_max": 3000, "day_max": 30000, "timeout_sec": 30, "margin_sec": 2, "gap_sec": 1.0}
ALLOWED = ("kind", "id", "at", "live", "mode", "route", "rid", "type", "nums", "amount", "status", "reason", "deadline")
STATUSES = ("ok", "unknown", "dry", "done", "skip", "refused")
NOT_SPENT = ("dry", "skip")  # 地方の使った額に数えない結果(nar_bet/guard.py と同じ)
REASON_WORDS = {
    "after_deadline": "締切に間に合わない", "stop_or_late_after_gap": "続けて送る間に止めの印か締切",
    "no_post_time": "発走時刻が分からない", "no_post": "発走時刻が分からない", "post_date_mismatch": "発走時刻の日付が違う",
    "over_bet_cap": "1 点の上限を超える", "over_race_cap": "1 レースの上限を超える", "over_day_cap": "1 日の上限を超える",
    "secrets_missing": "認証の値が入っていない", "exe_missing": "投票の道具が見つからない", "duplicate": "同じ買い目",
    "not_today": "今日でない日付", "stop": "止めの印", "lock": "他の購入が動いている", "bad_bet": "買い目の形が違う",
    "banei_jra_nar": "ばんえいは即PAT の地方で買えない恐れ", "ledger_broken": "記録が読めない",
    "ledger_write_failed": "記録が書けない", "bad_config": "設定が読めない",
    # phase218 の送り手(scripts/ の自動の送り手の run)が送らずに断った理由
    "after_arm": "本番の印の後に足した買い目(送らない)", "plan_changed": "本番の印の後に計画が書き換わった(全部止めた)",
    "too_late_for_auto": "送る時刻を過ぎていた(送らない)", "post_conflict": "発走時刻が記録と食い違う",
    "post_out_of_range": "発走時刻が当日の範囲の外", "over_auto_bet_cap": "自動の 1 点の上限を超える",
    "over_ipat_limit": "IPAT の購入限度額が足りない(送っていない)",  # phase326
    # SPAT4 の画面の自動操作(nar_bet/spat4.py)が押す前に止まった理由
    "existing_in_inquiry": "照会に同じレースの券が既にある", "confirm_mismatch": "確認の画面の中身が買い目と合わない",
    "unknown_screen": "知らない画面", "captcha": "画像の認証が出た", "two_factor": "二段階の認証が出た",
    "not_one": "画面の部品が 1 つに決まらない", "error": "途中の例外",
    "gate_changed": "押す前に本番の印か確かめの記録が外れた(押していない)",
    "gate": "本番の門が閉じている(秘密・確かめの記録・選び方のどれかが無く、試しで終わった)"}
URGENT_REFUSE = frozenset({"secrets_missing", "exe_missing", "gate", "plan_changed"})  # critical(買うはずが買えていない)
LEDGER_REFUSE = frozenset({"ledger_broken", "ledger_unreadable"})  # warning(台帳が読めない)
DIGEST_REFUSE = frozenset({"duplicate", "not_today", "stop", "lock"})  # info(件数だけ)
MAX_ROWS = 2000
P2_WAIT = timedelta(seconds=120)
LOCK_STALE = timedelta(minutes=10)
LOCK_PID_SLACK_SEC = 5  # lock を書いたプロセスは書く前に起動している。これより後に起動したプロセスは別物(PID の使い回し)


@dataclass
class _Side:
    key: str  # mem と target の頭: ipat・nar
    title: str  # 文の頭
    auto_title: str  # 自動の分(arm・受け付けた)の文の頭
    nar: bool
    stop: Path
    lock: Path
    armed: bool  # 今日の arm が有効(本番の日)
    cap: int | None  # 1 日の上限(P4・P6 に添える)


# ---- arm の判定(中央は写し)----------------------------------------------------------------------
def ipat_config(root: Path) -> dict:
    """中央の購入の設定(load_config の写し: 既定に config/ipat.json の既知の鍵だけを重ねる)。"""
    cfg = dict(IPAT_DEFAULTS)
    p = Path(root) / "config" / "ipat.json"
    if p.exists():
        cfg.update({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if k in IPAT_DEFAULTS})
    return cfg


def ipat_armed_cap(root: Path, day: str, cfg: dict) -> int | None:
    """その日(YYYY-MM-DD)の arm の 1 日の上限。無い・壊れている・天井を超える → None(armed_cap の写し)。"""
    p = Path(root) / "data" / "ipat" / f"armed_{day.replace('-', '')}.json"
    if not p.exists():
        return None
    try:
        obj = json.loads(read_small(p).decode("utf-8"))
        cap = int(obj["day_cap"])
    except (ValueError, KeyError, TypeError):
        return None
    except OSError:  # 写し元は例外のまま上げる。見張りは「本番でない」とみなす
        return None
    return cap if obj.get("date") == day and 100 <= cap <= cfg["day_max"] else None


def spat4_armed_cap(root: Path, ymd: str, day_max: int) -> int | None:
    """地方の SPAT4 の arm(data/nar_bet/armed_spat4_<YYYYMMDD>.json)の 1 日の上限(nar_bet/spat4.py の armed_cap の写し:
    date は YYYYMMDD、day_cap は 100 円単位の整数で天井以下)。無い・壊れている・日が違う・天井を超える → None。"""
    p = Path(root) / "data" / "nar_bet" / f"armed_spat4_{ymd}.json"
    if not p.exists():
        return None
    try:
        obj = json.loads(read_small(p).decode("utf-8"))
        cap = obj["day_cap"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    ok = (obj.get("date") == ymd and isinstance(cap, int) and not isinstance(cap, bool)
          and nar_guard.UNIT <= cap <= day_max and cap % nar_guard.UNIT == 0)
    return cap if ok else None


# ---- 記録の行を許可した欄だけにする ----------------------------------------------------------------
def _hid(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def _nums(xs) -> list[int]:
    out = [x for x in (xs or []) if isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 18]
    return out[:3] if len(out) == len(xs or []) else []


def _amount(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _code(v) -> str:
    """断った理由の記号だけ(「:」の後ろの細部は捨てる)。"""
    c = str(v or "").split(":", 1)[0].strip()
    return c if re.fullmatch(r"[a-z_0-9]{1,40}", c) else "other"


def _at(v) -> str:
    t = parse_t(v)
    return t.isoformat(timespec="seconds") if t else ""


def slim_ipat(r: dict) -> dict | None:
    """中央の記録の行 → 許可した欄だけ。鍵(日|race_id|券種|組番|戦略)から場・R・券種・組番だけを取る。"""
    kind = r.get("kind")
    if kind not in ("intent", "result", "refused"):
        return None
    parts = str(r.get("key") or "").split("|")
    live = r.get("live") is True
    rid = parts[1] if len(parts) > 1 and re.fullmatch(r"\d{12}", parts[1]) else ""
    typ = parts[2] if len(parts) > 2 and parts[2] in JRA_TYPES else ""
    nums = _nums([int(x) for x in parts[3].split("-") if x.isdigit()]) if len(parts) > 3 else []
    out = {"kind": kind, "id": _hid(r.get("key"), live), "at": _at(r.get("at")), "live": live, "mode": "auto",
           "route": "ipat", "rid": rid, "type": typ, "nums": nums}
    if kind == "intent":
        out["amount"] = _amount(r.get("amount"))
    elif kind == "result":
        out["status"] = r.get("status") if r.get("status") in STATUSES else "other"
    else:
        out["reason"] = _code(r.get("reason"))
    return out


def slim_nar(r: dict) -> dict | None:
    """地方の記録の行 → 許可した欄だけ(受付番号などの足した欄は捨てる)。"""
    kind = r.get("kind")
    if kind not in ("intent", "result"):
        return None
    rid0 = str(r.get("id") or "")
    out = {"kind": kind, "id": rid0 if re.fullmatch(r"\d{8}-[0-9a-f]{8}", rid0) else _hid(rid0), "at": _at(r.get("at"))}
    if kind == "intent":
        rid = str(r.get("race_id") or "")
        out.update(live=r.get("live") is True, mode=r.get("mode") if r.get("mode") in nar_guard.MODES else "",
                   route=r.get("route") if r.get("route") in nar_guard.ROUTES else "",
                   rid=rid if re.fullmatch(r"\d{12}", rid) else "",
                   type=r.get("bet_type") if r.get("bet_type") in nar_guard.TYPE_NAMES else "",
                   nums=_nums(r.get("numbers") if isinstance(r.get("numbers"), list) else []),
                   amount=_amount(r.get("amount")), deadline=_at(r.get("deadline")))
    else:
        out["status"] = r.get("status") if r.get("status") in STATUSES else "other"
        if out["status"] in ("refused", "dry") and r.get("reason"):
            out["reason"] = _code(r.get("reason"))
    return out


def label(row: dict, nar: bool) -> str:
    """許可した欄だけで「大井 11R 馬連 3-5 500円」。"""
    rid, typ, nums = row.get("rid") or "", row.get("type") or "", row.get("nums") or []
    venues, types = (nar_guard.VENUES, nar_guard.TYPE_NAMES) if nar else (JRA_VENUES, JRA_TYPES)
    parts = [venues.get(rid[4:6], "地方" if nar else "中央")]
    if rid:
        parts.append(f"{int(rid[10:12])}R")
    if typ:
        parts.append(types[typ])
    if nums:
        parts.append(("→" if typ in ORDERED else "-").join(str(n) for n in nums))
    if isinstance(row.get("amount"), int):
        parts.append(f"{row['amount']:,}円")
    return " ".join(parts)


def _labels(rows: list[dict], nar: bool, n: int = 3) -> str:
    s = "、".join(label(r, nar) for r in rows[:n])
    return s + (f" ほか {len(rows) - n} 点" if len(rows) > n else "")


# ---- mem・記録の読み -----------------------------------------------------------------------------
def _day_mem(mem: dict, key: str, ymd: str) -> dict:
    s = mem.get(key)
    if not isinstance(s, dict) or s.get("day") != ymd:
        s = mem[key] = {"day": ymd, "rows": [], "done": [], "pos": {}}
    return s


def _read(s: dict, path: Path, slim) -> None:
    rows, reset = read_new(path, s["pos"], "ledger")
    if reset:
        s["rows"] = []
    for r in rows:
        x = slim(r)
        if x:
            s["rows"].append(x)
    s["rows"] = s["rows"][-MAX_ROWS:]


def _once(s: dict, ev: list, e: Event) -> None:
    if e.target not in s["done"]:
        s["done"].append(e.target)
        ev.append(e)


def lock_state(p: Path, now: datetime) -> str:
    """lock: none(無い)・busy(10 分以内か、書いた PID が動いている)・stale(10 分を超え、PID が動いていないか、
    同じ番号のプロセスが lock より後に起動した=別のプロセスの使い回し)。起動の時刻が分からなければ busy のまま。"""
    try:
        mtime = p.stat().st_mtime
    except FileNotFoundError:
        return "none"
    except OSError:
        return "busy"
    if now - naive(datetime.fromtimestamp(mtime, JST)) <= LOCK_STALE:
        return "busy"
    try:
        toks = read_small(p, 200).decode("utf-8", "replace").split()  # 「ipat <pid> <時刻>」「nar_bet <pid> <時刻>」
    except FileNotFoundError:
        return "none"
    except OSError:
        return "busy"
    pid = next((t for t in toks if t.isdigit()), None)
    if not pid:
        return "stale"
    alive, start = proc_info(pid)
    if not alive or (start is not None and start > mtime + LOCK_PID_SLACK_SEC):
        return "stale"
    return "busy"


def _spent(rows: list[dict], nar: bool) -> int:
    """使った額。中央は本番の intent の和(不明も数える)、地方は intent の和から結果が dry・skip の分を除く。"""
    if not nar:
        return sum(r.get("amount") or 0 for r in rows if r["kind"] == "intent" and r.get("live") is True)
    last = {r["id"]: r.get("status") for r in rows if r["kind"] == "result"}
    return sum(r.get("amount") or 0 for r in rows if r["kind"] == "intent" and last.get(r["id"]) not in NOT_SPENT)


# ---- 条件 ---------------------------------------------------------------------------------------
def _p1(side: _Side, s: dict, now: datetime, mem: dict, ev: list) -> None:
    """買えたか分からない(結果 unknown)・止めの印。同じ回に両方なら 1 通にまとめる。夜も音あり。"""
    rows = s["rows"]
    intents = {r["id"]: r for r in rows if r["kind"] == "intent"}
    unknown = [r for r in rows if r["kind"] == "result" and r.get("status") == "unknown"
               and f"{side.key}:unknown:{r['id']}" not in s["done"]]
    stop = side.stop.exists()
    k = side.key + "_stop"
    folded = []
    if stop and not mem.get(k):
        mem[k] = now.isoformat(timespec="seconds")
        folded = unknown
        s["done"] += [f"{side.key}:unknown:{u['id']}" for u in unknown]
    elif not stop:
        mem.pop(k, None)
    lines = [f"{side.title}を止めの印で全部止めています。"]
    if folded:
        lines.append("買えたか分からない券: " + _labels([intents.get(u["id"], u) for u in folded], side.nar))
    lines.append("照会で確かめてから印を消してください(送り直しはしません)。")
    ev.append(Event("P1", f"{side.key}:stop", stop, "critical", "\n".join(lines), f"{side.title}の止めの印が消えました。",
                    night_sound=True))
    for u in unknown:
        if u not in folded:
            _once(s, ev, Event("P1", f"{side.key}:unknown:{u['id']}", None, "critical",
                               f"{side.title}で買えたか分からない券があります: {label(intents.get(u['id'], u), side.nar)}。\n"
                               "照会で確かめてください(送り直しはしません)。", night_sound=True))
    since = parse_t(mem.get(k))
    if stop and side.armed and 9 <= now.hour <= 20 and since and now - since >= timedelta(minutes=50):
        _once(s, ev, Event("P1", f"{side.key}:remind:{now:%Y%m%d%H}", None, "critical",
                           f"{side.title}の止めの印が残っています(今日は本番の日)。照会で確かめてから印を消してください。",
                           night_sound=True))


def _p2(side: _Side, s: dict, now: datetime, ev: list) -> None:
    """本番の自動の intent から 120 秒たっても結果が無く、lock が動いていない(知らせるだけ)。"""
    if lock_state(side.lock, now) == "busy":
        return
    rows = s["rows"]
    have = {r["id"] for r in rows if r["kind"] == "result"}
    for r in rows:
        at = parse_t(r.get("at"))
        if (r["kind"] == "intent" and r.get("live") is True and r.get("mode") != "manual" and r["id"] not in have
                and at is not None and now - at > P2_WAIT):
            _once(s, ev, Event("P2", f"{side.key}:noresult:{r['id']}", None, "critical",
                               f"{side.auto_title}で、送る前の記録の後に結果の記録がありません: {label(r, side.nar)}。\n"
                               "買えたかを照会で確かめてください(知らせるだけで、送り直しはしません)。", night_sound=True))


def _arm_sig(path: Path, cap: int | None) -> str:
    return "none" if not path.exists() else ("invalid" if cap is None else f"cap:{cap}")


def _p3(side: _Side, s: dict, now: datetime, ev: list, today_path: Path, today_cap: int | None,
        tomorrow: tuple[str, Path, int | None]) -> None:
    """本番の日の印(arm)ができた・変わった・消えた・無効になった。前の日の 21 時台にも 1 回。"""
    t = side.auto_title
    sig = _arm_sig(today_path, today_cap)
    prev = s.get("arm")
    text = None
    if prev is None:
        if sig == "invalid":
            text = f"今日の{t}の本番の印が無効です(日付か上限が違うので買いません)。"
        elif sig != "none":
            text = f"今日は{t}の本番の日です(1 日 {today_cap:,} 円まで)。"
    elif sig != prev:
        if sig == "none":
            text = f"{t}の今日の本番の印が消えました(今日は買いません)。"
        elif sig == "invalid":
            text = f"{t}の今日の本番の印が無効になりました(日付か上限が違うので買いません)。"
        else:
            text = f"{t}の今日の本番の印が{'できました' if prev == 'none' else '変わりました'}(1 日 {today_cap:,} 円まで)。"
    s["arm"] = sig
    if text:
        s["arm_n"] = int(s.get("arm_n", 0)) + 1
        _once(s, ev, Event("P3", f"{side.key}:arm:{s['day']}:{s['arm_n']}", None, "info", text))
    ymd, path, cap = tomorrow
    if now.hour >= 21:
        sig_t = _arm_sig(path, cap)
        if sig_t != "none":
            _once(s, ev, Event("P3", f"{side.key}:eve:{ymd}", None, "info",
                               f"明日は{t}の本番の日です(1 日 {cap:,} 円まで)。" if sig_t != "invalid" else
                               f"明日の{t}の本番の印が無効です(日付か上限が違うので買いません)。"))


def _small_obj(p: Path) -> dict:
    """小さな JSON の dict(無い・読めない・形が違えば空)。"""
    try:
        obj = json.loads(read_small(p).decode("utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _p3_period(side: _Side, s: dict, now: datetime, ev: list, d: Path, ymd: str, tom) -> None:
    """phase244 の期間の印: 封をした(警告ですぐ)・期間の土日の前の晩(21 時台)・期間の最後の日。
    読むのは封の記録 period_<日>.json と素の写し armed_period_info.json だけ(件数と上限だけを文にする)。"""
    t = side.auto_title
    mk = _small_obj(d / f"period_{ymd}.json")
    if mk.get("status") == "sealed":
        n, cap = _amount(mk.get("rows")), _amount(mk.get("day_cap"))
        _once(s, ev, Event("P3", f"{side.key}:period:{ymd}", None, "warning",
                           f"今日は期間の印で{t}の本番の日にしました(計画 {n if n is not None else '?'} 件、1 日 {cap or 0:,} 円まで)。"
                           "やめるときは期間の印の disarm を(手順は OPERATIONS_LIVE 10 章)。"))
    info = _small_obj(d / "armed_period_info.json")
    frm, to = str(info.get("from") or ""), str(info.get("to") or "")
    if not frm or not to:
        return
    today = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
    if now.hour >= 21 and tom.weekday() in (5, 6) and frm <= tom.isoformat() <= to:  # 開催は土日(月曜の祝日は朝の警告だけ)
        _once(s, ev, Event("P3", f"{side.key}:period_eve:{tom:%Y%m%d}", None, "info",
                           f"明日は{t}の期間の印の日です(朝 8:40 以降に、計画があれば本番の印を作ります)。"))
    if today == to:
        _once(s, ev, Event("P3", f"{side.key}:period_end:{ymd}", None, "info",
                           f"{t}の期間の印は今日({to})までです。続けるなら新しい期間の印を作ってください。"))


def _p5_limit(side: _Side, s: dict, ev: list, d: Path, ymd: str) -> None:
    """phase326 の送る前の限度額の照会: 使えない日(警告 1 日 1 回)と、次のレースの分に足りない見込み(本番のときだけ、1 日 1 回)。
    読むのは送り手の数え limit_<日>.json だけ(額は入っていない)。ここの失敗で中央のほかの知らせを落とさない。"""
    try:
        lim = _small_obj(d / f"limit_{ymd}.json")
        if lim.get("off") is True:
            _once(s, ev, Event("P5", f"{side.key}:limit_off:{ymd}", None, "warning",
                               "限度額の照会ができないので、今日は照会せずに送ります"
                               "(足りなければ今まで通り『買えたか分からない』になります)。"))
        rid = lim.get("ahead")
        if lim.get("mode") == "on" and isinstance(rid, str) and len(rid) == 12 and rid.isascii() and rid.isdigit():
            _once(s, ev, Event("P5", f"{side.key}:limit_ahead:{ymd}", None, "warning",
                               f"購入限度額が次のレース({label({'rid': rid}, side.nar)} など)の分に足りない見込みです。"
                               "発走 5 分前の照会までに入金すれば、その時の残りで買います。"))
    except Exception:  # noqa: BLE001
        pass


def _p4(side: _Side, s: dict, ev: list) -> None:
    """受け付けた(同じ回に読んだ同じレースの分は 1 通。後の回に同じレースの分が来たら「もう n 点」を 1 通足す。
    今日の使用額と上限を添える)。知らせた分の id は s["ok_seen"] に持つ。"""
    rows = s["rows"]
    seen = s.setdefault("ok_seen", [])
    intents = {r["id"]: r for r in rows if r["kind"] == "intent"}
    by_race: dict[str, list] = {}
    for r in rows:
        if r["kind"] == "result" and r.get("status") == "ok" and r["id"] not in seen:
            seen.append(r["id"])
            it = intents.get(r["id"], r)
            by_race.setdefault(it.get("rid") or "?", []).append(it)
    for rid, items in by_race.items():
        tgt = f"{side.key}:ok:{s['day']}:{rid}"
        more = tgt in s["done"]
        if more:
            tgt = f"{tgt}:{len(seen)}"
        sp = _spent(rows, side.nar)
        tail = f" / 上限 {side.cap:,} 円" if side.cap else ""
        head = f"{side.auto_title}を受け付けました" + (f"(同じレースでもう {len(items)} 点)" if more else "")
        _once(s, ev, Event("P4", tgt, None, "info",
                           f"{head}: {_labels(items, side.nar, 1)}。\n今日の使用 {sp:,} 円{tail}。"))


def _p5(side: _Side, s: dict, ev: list) -> None:
    """断った(理由ごとの重さ。普通は日と理由ごとに 1 回、件数だけの物はまとめへ)。本番でない日は件数だけ。
    SPAT4 の本番の日に、門が閉じていて試し(dry)で終わった分も、買えていないので至急で知らせる。"""
    rows = s["rows"]
    intents = {r["id"]: r for r in rows if r["kind"] == "intent"}
    groups: dict[str, list] = {}
    for r in rows:
        gate = side.armed and r["kind"] == "result" and r.get("status") == "dry" and r.get("reason") == "gate"
        if r["kind"] == "refused" or (r["kind"] == "result" and r.get("status") == "refused") or gate:
            groups.setdefault(r.get("reason") or "other", []).append(intents.get(r["id"], r) if r["kind"] == "result" else r)
    for code, items in groups.items():
        level = ("critical" if code in URGENT_REFUSE else
                 "warning" if code in LEDGER_REFUSE else
                 "info" if code in DIGEST_REFUSE or code.startswith("bad_") or not side.armed else "warning")
        word = REASON_WORDS.get(code, "そのほかの理由")
        if level == "info":
            text = f"{side.title}で断った分があります(理由: {word}、今日 {len(items)} 件)。"
        else:
            text = f"{side.title}を断りました(理由: {word}): {label(items[-1], side.nar)}。"
        _once(s, ev, Event("P5", f"{side.key}:refused:{s['day']}:{code}", None, level, text,
                           night_sound=level == "critical"))


def _p6(side: _Side, s: dict, ev: list) -> None:
    """1 日の上限の 8 割(結果の無い分・不明も使ったとみなす)。"""
    sp = _spent(s["rows"], side.nar)
    if side.cap and sp >= 0.8 * side.cap:
        _once(s, ev, Event("P6", f"{side.key}:80:{s['day']}", None, "warning",
                           f"{side.title}の今日の使用が 1 日の上限の 8 割を超えました({sp:,} 円 / {side.cap:,} 円)。"))


def _p7(side: _Side, now: datetime, ev: list) -> None:
    """lock が 10 分を超えて残り、書いた PID が動いていない(本番の日は普通、ほかはまとめ)。"""
    ev.append(Event("P7", f"{side.key}:lock", lock_state(side.lock, now) == "stale", "warning" if side.armed else "info",
                    f"{side.title}の lock が 10 分を超えて残っています(作った処理は終わっています)。確かめてから消してください。",
                    f"{side.title}の残っていた lock が消えました。"))


def _m1_m2(side: _Side, s: dict, now: datetime, ev: list) -> None:
    """地方の手買い(結果なし=未記録): 締切 10 分前に普通で 1 回、締切を過ぎたらまとめに 1 回。"""
    rows = s["rows"]
    have = {r["id"] for r in rows if r["kind"] == "result"}
    for r in rows:
        if r["kind"] != "intent" or r.get("mode") != "manual" or r["id"] in have:
            continue
        dl, at = parse_t(r.get("deadline")), parse_t(r.get("at"))
        if dl is None:
            continue
        route = nar_guard.ROUTES.get(r.get("route"), "")
        if dl - timedelta(minutes=10) <= now < dl and (at is None or at < dl - timedelta(minutes=10)):
            _once(s, ev, Event("M1", f"nar:m1:{r['id']}", None, "warning",
                               f"【手で買う・締切 10 分前】{label(r, True)} 締切 {dl:%H:%M}({route})\n"
                               "まだ記録がありません。買ったら done、やめたら skip を記録してください。"))
        elif now >= dl:
            _once(s, ev, Event("M2", f"nar:m2:{r['id']}", None, "info",
                               f"手で買う予定の券が、記録の無いまま締切を過ぎました: {label(r, True)}(締切 {dl:%H:%M})。\n"
                               "買ったかを done か skip で記録してください(記録が無い分も使った額に数えます)。"))


P8_STALE = timedelta(minutes=5)


def _plan_count(p: Path) -> int:
    """phase218 の計画(plan_<日>.jsonl)の生きている行の数(drop を引く)。読めなければ 0。"""
    try:
        raw = read_small(p).decode("utf-8") if p.exists() else ""
    except (OSError, ValueError):
        return 0
    ids: set[str] = set()
    for ln in raw.split("\n"):
        try:
            r = json.loads(ln) if ln.strip() else None
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("kind") == "drop":
            ids.discard(str(r.get("id")))
        elif r.get("id") and r.get("race_id"):
            ids.add(str(r["id"]))
    return len(ids)


def _p8(side: _Side, s: dict, now: datetime, ev: list, d: Path, ymd: str) -> None:
    """phase218 の送り手(タスク keiba-ipat-auto)の見守り: 計画があるのに印が無い(09:30)、発走が分からない行(10:00)、
    送り手が 5 分止まった(計画が残っているのに状態が更新されない)。件数だけ。"""
    n = _plan_count(d / f"plan_{ymd}.jsonl")
    if n and not side.armed and now.time() >= dtime(9, 30):
        _once(s, ev, Event("P8", f"{side.key}:p8:noarm:{ymd}", None, "warning",
                           f"今日の{side.title}の計画が {n} 件ありますが、本番の印が無いので試し(dry)の記録だけになります。"))
    st = None
    p = d / f"auto_{ymd}.json"
    if p.exists():
        try:
            st = json.loads(read_small(p).decode("utf-8"))
        except (OSError, ValueError):
            st = None
    st = st if isinstance(st, dict) else {}
    pend, nopost, done = _amount(st.get("pending")), _amount(st.get("no_post")), st.get("done") is True
    if nopost and now.time() >= dtime(10, 0):
        _once(s, ev, Event("P8", f"{side.key}:p8:nopost:{ymd}", None, "warning",
                           f"{side.title}の計画のうち {nopost} 件は発走時刻が分からず、このままでは送れません。"))
    at = parse_t(st.get("at"))
    stale = bool(st) and not done and bool(pend) and at is not None and now - at > P8_STALE
    ev.append(Event("P8", f"{side.key}:p8:stale", stale, "warning",
                    f"{side.title}の送り手が 5 分以上動いていません(計画が {pend or 0} 件残っています)。タスク keiba-ipat-auto を確かめてください。",
                    f"{side.title}の送り手が戻りました。"))


# ---- 入口 ---------------------------------------------------------------------------------------
def _ipat(root: Path, now: datetime, mem: dict) -> list[Event]:
    d = root / "data" / "ipat"
    today = now.date()
    ymd = f"{today:%Y%m%d}"
    tom = today + timedelta(days=1)
    try:
        icfg = ipat_config(root)
    except (OSError, ValueError, TypeError, AttributeError):
        icfg = None  # 設定が読めなければ買えない日。本番とはみなさない
    cap = ipat_armed_cap(root, today.isoformat(), icfg) if icfg else None
    cap_t = ipat_armed_cap(root, tom.isoformat(), icfg) if icfg else None
    s = _day_mem(mem, "ipat", ymd)
    _read(s, d / f"ledger_{ymd}.jsonl", slim_ipat)
    side = _Side("ipat", "中央の自動購入", "中央の自動購入", False, d / "STOP", d / "ipat.lock", cap is not None, cap)
    ev: list[Event] = []
    _p1(side, s, now, mem, ev)
    _p2(side, s, now, ev)
    _p3(side, s, now, ev, d / f"armed_{ymd}.json", cap, (f"{tom:%Y%m%d}", d / f"armed_{tom:%Y%m%d}.json", cap_t))
    _p3_period(side, s, now, ev, d, ymd, tom)
    _p4(side, s, ev)
    _p5(side, s, ev)
    _p5_limit(side, s, ev, d, ymd)
    _p6(side, s, ev)
    _p7(side, now, ev)
    _p8(side, s, now, ev, d, ymd)
    return ev


def _nar(root: Path, now: datetime, mem: dict) -> list[Event]:
    d = root / "data" / "nar_bet"
    today = now.date()
    ymd = f"{today:%Y%m%d}"
    tom = f"{today + timedelta(days=1):%Y%m%d}"
    try:
        day_max = nar_guard.load_cfg(root)["day_max"]
    except (nar_guard.ConfigError, OSError, ValueError, KeyError, TypeError):
        day_max = None  # 設定が読めなければ守りが何も通さない。上限は添えない
    arm = spat4_armed_cap(root, ymd, day_max) if day_max else None
    arm_t = spat4_armed_cap(root, tom, day_max) if day_max else None
    s = _day_mem(mem, "nar", ymd)
    _read(s, d / f"ledger_{ymd}.jsonl", slim_nar)
    side = _Side("nar", "地方の投票", "地方の自動投票(SPAT4)", True, d / "STOP", d / "nar_bet.lock", arm is not None,
                 arm if arm is not None else day_max)
    ev: list[Event] = []
    _p1(side, s, now, mem, ev)
    _p2(side, s, now, ev)
    _p3(side, s, now, ev, d / f"armed_spat4_{ymd}.json", arm, (tom, d / f"armed_spat4_{tom}.json", arm_t))
    _p4(side, s, ev)
    _p5(side, s, ev)
    _p6(side, s, ev)
    _p7(side, now, ev)
    _m1_m2(side, s, now, ev)
    return ev


def check(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    """購入の条件を全部見る(中央と地方)。片方の失敗でもう片方を止めない(失敗は mem["errors"] に型の名前だけ)。"""
    root, now = Path(root), naive(now)
    out: list[Event] = []
    errs = {}
    for name, fn in (("ipat", _ipat), ("nar", _nar)):
        try:
            out += fn(root, now, mem)
        except Exception as e:  # noqa: BLE001 見張りを落とさない
            errs[name] = type(e).__name__
    if errs:
        mem["errors"] = errs
    else:
        mem.pop("errors", None)
    return out
