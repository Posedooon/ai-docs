"""phase244: 期間の印(開催日ごとの印を、期間でまとめて 1 回に)。設計 reports/phase244_ipat_period_arm_design.md。

  uv run python scripts/ipat_period.py arm --from 2026-11-14 --to 2026-11-29 --day-cap 3600   期間の印(画面の端末で y、ユーザー)
  uv run python scripts/ipat_period.py status                                                   期間と封の日
  uv run python scripts/ipat_period.py check [--date 2026-11-14]                                封の条件を読むだけで並べる
  uv run python scripts/ipat_period.py disarm [--keep-today]                                    期間をやめる(今日の封の印も外す)

期間の中の日は、送り手(ipat_auto.run)が回の頭で seal() を呼び、条件がそろえば 1 日 1 回だけ日の印を作る(by=period)。
封が信じるのは DPAPI で包んだ armed_period.bin だけ(armed_period_info.json は表示と通知の写し)。形は封の毎回にも確かめる。
Claude は arm を起こさない(門は phase241 と同じ: Claude Code のシェルでは断る・画面の端末だけ・y を 1 回)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_auto as auto  # noqa: E402  計画・日の印・門(phase218・241)
import ipat_buy as ipat  # noqa: E402  phase186 の守り(変えない)
from paddock.credential import dpapi  # noqa: E402

JST = ipat.JST
ENTROPY = b"keiba-ai phase244 period"
STRATEGIES = ("up_wide3", "up_axis")  # phase239 の係の戦い方だけ(plan_up_wide.STRATEGIES の写し。循環を避ける)
MAX_DAYS = 31
CAP_MAX = 4800  # 12 レース × 流し 4 点 × 100 円(phase239 の MAX_RACES・MAX_TAGGED − 1・AMOUNT)
SEAL_AFTER = dtime(8, 40)
FRESH = timedelta(minutes=20)  # 係の件数のファイルがこれより新しいこと(係は 08:15 から 10 分おき)
NOTIFY_CONFIG = ROOT / "config" / "notify.json"
REASONS = {
    "no_period": "期間の印が無い",
    "bad_period": "期間の印が戻せないか、形が違う",
    "done_today": "今日はもう封をした(か、手の日の印があった)",
    "not_today": "今日の日付でない(封は今日の分だけ)",
    "out_of_period": "今日は期間の外",
    "bad_arm": "日の印が読めない",
    "manual_arm": "今日作った手の日の印がある(封をしない)",
    "stop": "止めの印 STOP がある",
    "too_early": "08:40 より前",
    "too_late": "送り手の終わりの時刻を過ぎた",
    "notify_off": "通知が送られない設定(config/notify.json の enabled)",
    "writer_not_fresh": "係が 20 分以内に今日の計画を書いていない",
    "writer_busy": "係が計画を書いている途中",
    "plan_partial": "計画の最後の行が書きかけ",
    "no_rows": "計画に行が無い",
    "bad_rows": "形の違う行がある",
    "other_strategy": "期間の戦い方でない行がある",
    "would_seal": "封をする条件がそろっている(check・dry なので印は作らない)",
    "sealed": "今日の日の印を作った",
}


# ---- 置き場 -------------------------------------------------------------------------------------
def bin_path() -> Path:
    return auto._dir() / "armed_period.bin"


def info_path() -> Path:
    return auto._dir() / "armed_period_info.json"


def mark_path(day: str) -> Path:
    return auto._dir() / f"period_{ipat.ymd(day)}.json"


def beat_path(day: str) -> Path:
    return auto._dir() / f"up_wide_{ipat.ymd(day)}.json"  # plan_up_wide.counts_path と同じ(係の鼓動)


# ---- 期間の印 -----------------------------------------------------------------------------------
def _date(s) -> date:
    return date.fromisoformat(str(s))


def _day_start(day: str) -> datetime:
    return datetime.combine(_date(day), dtime(0, 0), tzinfo=JST)


def check_shape(p: dict, day_max: int) -> str | None:
    """期間の形の誤り(正しければ None)。作るときと、封の毎回の両方で使う。"""
    try:
        frm, to = _date(p["from"]), _date(p["to"])
        made = datetime.fromisoformat(str(p["at"]))
        cap, strategies = p["day_cap"], p["strategies"]
    except (KeyError, TypeError, ValueError):
        return "形が違う"
    top = min(CAP_MAX, day_max)
    if not isinstance(cap, int) or isinstance(cap, bool) or not 100 <= cap <= top:
        return f"1 日の上限は 100〜{top:,} 円"
    if not isinstance(strategies, list) or not strategies or any(s not in STRATEGIES for s in strategies):
        return "戦い方は " + "・".join(STRATEGIES) + " だけ"
    made = made if made.tzinfo else made.replace(tzinfo=JST)
    if frm < made.astimezone(JST).date():
        return "始まりが作った日より前"
    if to < frm:
        return "終わりが始まりより前"
    if (to - frm).days + 1 > MAX_DAYS:
        return f"期間は {MAX_DAYS} 日まで"
    return None


def read_period() -> dict | None:
    """DPAPI から戻した期間の印。無い・戻せない・形が dict でなければ None(理由は出さない)。"""
    p = bin_path()
    if not p.exists():
        return None
    try:
        obj = json.loads(dpapi(p.read_bytes(), protect=False, entropy=ENTROPY))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return obj if isinstance(obj, dict) else None


def _write_atomic(p: Path, data: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def save_period(obj: dict) -> None:
    _write_atomic(bin_path(), dpapi(json.dumps(obj).encode("utf-8"), protect=True, entropy=ENTROPY))
    _write_atomic(info_path(), json.dumps(obj, ensure_ascii=False).encode("utf-8"))  # 表示と通知の写し(封は信じない)


def notify_enabled() -> bool:
    try:
        obj = json.loads(NOTIFY_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(obj, dict) and obj.get("enabled") is True


def _made_at(a: dict | None) -> datetime | None:
    if not isinstance(a, dict):
        return None
    try:
        t = datetime.fromisoformat(str(a.get("at")))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=JST)


def _premade(frm: date, to: date) -> list[str]:
    """期間の中の、その日の 0 時より前に作った日の印(と読めない印)。空の計画に結びつき、自動の行を送れない。"""
    out, d = [], frm
    while d <= to:
        day = d.isoformat()
        if ipat.arm_path(day).exists():
            made = _made_at(auto.read_arm(day))
            if made is None or made < _day_start(day):
                out.append(day)
        d += timedelta(days=1)
    return out


# ---- 封(送り手から)---------------------------------------------------------------------------------
def _fresh(day: str, t: datetime) -> bool:
    """係の件数のファイルが、今日の・dry でない・FRESH 以内の物か(係が今日の計画を書き終えた鼓動)。"""
    try:
        c = json.loads(beat_path(day).read_text(encoding="utf-8"))
        at = datetime.fromisoformat(str(c["at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    at = at if at.tzinfo else at.replace(tzinfo=JST)
    return c.get("date") == day and c.get("dry") is False and timedelta(0) <= t - at <= FRESH


def _mark(day: str, obj: dict) -> bool:
    """今日の封の記録(1 日 1 回。あれば作らない)。"""
    p = mark_path(day)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False))
    return True


def seal(day: str, t: datetime, write: bool = True, cfg: dict | None = None) -> str:
    """送り手の回ごとに呼ぶ。条件がそろえば今日の日の印を作って 'sealed'(write=False は 'would_seal')。
    そろわなければ理由の記号(REASONS)。印の行数とハッシュは、係の鍵を持って 1 回だけ読んだ計画から作る。"""
    if not bin_path().exists():
        return "no_period"
    if mark_path(day).exists():
        return "done_today"
    p = read_period()
    if p is None or check_shape(p, ipat.load_config()["day_max"]) is not None:
        return "bad_period"
    tt = t.astimezone(JST)
    if tt.date().isoformat() != day:
        return "not_today"
    if not _date(p["from"]) <= _date(day) <= _date(p["to"]):
        return "out_of_period"
    replaced = False
    if ipat.arm_path(day).exists():
        made = _made_at(auto.read_arm(day))
        if made is None:
            return "bad_arm"
        if made >= _day_start(day):  # 今日作った手の印は尊重する(その日は封をしない)
            if write:
                _mark(day, {"status": "manual", "at": tt.isoformat(timespec="seconds")})
            return "manual_arm"
        replaced = True  # その日より前に作った印(空の計画に結びつく)は封で置き換える
    if ipat.STOP.exists():
        return "stop"
    acfg = cfg or auto.auto_config()
    if tt.time() < SEAL_AFTER:
        return "too_early"
    if tt.time() >= auto._hm(acfg["end_time"]):
        return "too_late"
    if not notify_enabled():
        return "notify_off"
    if not _fresh(day, tt):
        return "writer_not_fresh"
    h = auto.acquire(auto.writer_lock_path())
    if h is None:
        return "writer_busy"
    try:
        pp = auto.plan_path(day)
        raw = pp.read_text(encoding="utf-8") if pp.exists() else ""
        if raw and not raw.endswith("\n"):
            return "plan_partial"
        lines = auto.split_plan(raw)
        rows = auto.parse_plan(lines)
        if not rows:
            return "no_rows"
        if not all(auto._safe(day, r) for r in rows):
            return "bad_rows"
        if any(r.get("strategy") not in p["strategies"] for r in rows):
            return "other_strategy"
        if not write:
            return "would_seal"
        obj = auto.arm(day, p["day_cap"], now=lambda: tt, lines=lines, extra={"by": "period", "period_at": p["at"]})
        _mark(day, {"status": "sealed", "at": obj["at"], "rows": len(rows), "plan_lines": obj["plan_lines"],
                    "day_cap": obj["day_cap"], "replaced": replaced})
        return "sealed"
    finally:
        auto.release(h)


# ---- 命令 ---------------------------------------------------------------------------------------
def cmd_arm(args, *, is_console=None, ask=input, out=print, env=None, now=lambda: datetime.now(JST)) -> int:
    env = os.environ if env is None else env
    is_console = is_console or auto.console
    if env.get(auto.AGENT_ENV):
        out("Claude Code のシェルからは動かさない(自分の PowerShell の窓か端末パネルで打つ)。何もしなかった。")
        return 1
    if not is_console():
        out("画面の端末(PowerShell の窓か端末パネルで直接)でだけ動く。何もしなかった。")
        return 1
    t = now().astimezone(JST)
    obj = {"from": args.frm, "to": args.to, "day_cap": args.day_cap, "strategies": list(STRATEGIES),
           "at": t.isoformat(timespec="seconds")}
    why = check_shape(obj, ipat.load_config()["day_max"])
    if why:
        out(f"断った: {why}。")
        return 1
    frm, to = _date(args.frm), _date(args.to)
    old, pre = read_period(), _premade(frm, to)
    text = [f"期間の印を作る: {frm}〜{to}({(to - frm).days + 1} 日)、1 日 {args.day_cap:,} 円まで、戦い方 {'・'.join(STRATEGIES)}。",
            "期間の中の開催日は、朝 8:40 以降に今朝の計画へ今日の日の印を自動で作る(作ったら警告の通知が来る)。"]
    if old:
        text.append(f"今の期間の印({old.get('from')}〜{old.get('to')}、1 日 {old.get('day_cap')} 円)は置き換える。")
    if pre:
        text.append("前もって作った日の印を外す: " + "・".join(pre) + "(空の計画に結びつき、自動の行を送れない)。")
    if not auto.confirm("\n".join(text), ask):
        out("作らなかった。")
        return 1
    save_period(obj)
    for day in pre:
        ipat.arm_path(day).unlink(missing_ok=True)
    out(f"期間の印を作った。やめるのは uv run python scripts/ipat_period.py disarm。"
        f"今日だけ止めるのは ipat_buy.py disarm --date <日> か {ipat.STOP}。")
    return 0


def cmd_disarm(args, *, out=print, now=lambda: datetime.now(JST)) -> int:
    day = now().astimezone(JST).date().isoformat()
    had = bin_path().exists() or info_path().exists()
    bin_path().unlink(missing_ok=True)
    info_path().unlink(missing_ok=True)
    a = auto.read_arm(day)
    msg = ["期間の印を消した。" if had else "期間の印は無かった。"]
    if a and a.get("by") == "period" and not getattr(args, "keep_today", False):
        ipat.arm_path(day).unlink(missing_ok=True)
        msg.append(f"今日({day})の期間の印から作った日の印も外した(今日はもう本番で送らない)。")
    elif a:
        msg.append(f"今日({day})の日の印は残した。今日も止めるなら ipat_buy.py disarm --date {day} か {ipat.STOP}。")
    out(" ".join(msg))
    return 0


def cmd_status(args, *, out=print) -> int:
    p = read_period()
    if p is None:
        out("期間の印は無い。" if not bin_path().exists() else "期間の印が戻せない(作り直すか disarm を)。")
    else:
        why = check_shape(p, ipat.load_config()["day_max"])
        out(json.dumps({"from": p.get("from"), "to": p.get("to"), "day_cap": p.get("day_cap"), "strategies": p.get("strategies"),
                        "at": p.get("at"), "形": why or "正しい"}, ensure_ascii=False))
    for m in sorted(auto._dir().glob("period_*.json"))[-14:]:
        try:
            obj = json.loads(m.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            obj = {}
        out(f"{m.stem.removeprefix('period_')}: {obj.get('status')}"
            + (f"(計画 {obj.get('rows')} 件、1 日 {obj.get('day_cap')} 円)" if obj.get("status") == "sealed" else ""))
    return 0


def cmd_check(args, *, out=print, now=lambda: datetime.now(JST)) -> int:
    t = now().astimezone(JST)
    day = args.date or t.date().isoformat()
    r = seal(day, t, write=False)
    out(f"{day} {t:%H:%M}: {r}({REASONS.get(r, r)})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("arm", help="期間の印を作る(画面の端末で y を 1 回、ユーザー)")
    a.add_argument("--from", dest="frm", required=True)
    a.add_argument("--to", required=True)
    a.add_argument("--day-cap", type=int, required=True)
    sub.add_parser("status", help="期間と封の日")
    c = sub.add_parser("check", help="封の条件を読むだけで並べる(印は作らない)")
    c.add_argument("--date")
    d = sub.add_parser("disarm", help="期間をやめる(今日の by=period の日の印も外す)")
    d.add_argument("--keep-today", action="store_true", help="今日の封の印は残す")
    args = ap.parse_args(argv)
    if args.cmd == "arm":
        return cmd_arm(args)
    if args.cmd == "disarm":
        return cmd_disarm(args)
    if args.cmd == "status":
        return cmd_status(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
