"""phase218: 中央の自動投票の土台(計画のファイル → phase186 の守り → IPATGO)。設計 reports/phase218_ipat_auto_design.md。

  uv run python scripts/ipat_auto.py add --date 2026-11-08 --race 202605050601 --type TANSYO --num 5 --amount 100 [--post 10:05]
  uv run python scripts/ipat_auto.py list --date 2026-11-08 | drop --date … --id <id>
  uv run python scripts/ipat_auto.py arm --date 2026-11-08 --day-cap 1000     印(その時点の計画のハッシュと行数も書く。ユーザー)
  uv run python scripts/ipat_auto.py cred set | status | clear                認証(DPAPI、ユーザー)
  uv run python scripts/ipat_auto.py run [--date …] [--dry] [--once]          送り手(タスク keiba-ipat-auto から pythonw で)
  uv run python scripts/ipat_auto.py buy --date … --race … --type WIDE --num 1 8 --amount 100 [--again]   手の 1 点(phase241)
  uv run python scripts/ipat_auto.py stat | history [--latest]                手の照会(phase241)

計画 data/ipat/plan_<日>.jsonl は追記だけ(取り消しは drop の行)。run は各行を発走 − send_before_sec で ipat_buy.place() に 1 件ずつ渡す。
守り(arm が無ければ dry・STOP・上限・締切・同じ鍵 1 日 1 回・不明は送り直さない(止めない、phase243)・前の ipatgo から 1 秒・lock)は
place() のまま。ここで足すのは
auto.bet_max、印と計画の結びつき(印の後の行は送らない)、送る窓(過ぎたら送らない)、発走の食い違い・範囲、台帳からの済みの引き直し。
認証の値は arm がある日だけ DPAPI から戻し place(env=…) に渡す(記録・状態・ログ・例外の文に出さない)。Claude は cred set・本物の run・arm を起こさない。
手の buy・stat・history(phase241、設計 reports/phase241_ipat_saved_cred_design.md)は、画面の端末で y を打ったときだけ保存済みの認証を使う
(Claude Code のシェル・パイプ・タスクからは動かない)。Claude はこれも起こさない。
期間の印(phase244、scripts/ipat_period.py。ユーザーが画面の端末で y)がある日は、run の回の頭で今日の日の印を作る(封。08:40 以降、
係が書き終えた計画に、係と同じ鍵を持って結びつける)。設計 reports/phase244_ipat_period_arm_design.md。
"""

from __future__ import annotations

import argparse
import configparser
import csv
import getpass
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_buy as ipat  # noqa: E402  phase186 の守り(変えない)
from paddock.credential import dpapi  # noqa: E402

try:
    import msvcrt
except ImportError:  # Windows の外(テスト用)
    msvcrt = None
    import fcntl

JST = ipat.JST
AUTO_DEFAULTS = {"bet_max": 100, "send_before_sec": 300, "late_sec": 120, "poll_sec": 20, "end_time": "17:30",
                 "post_range": ["09:00", "18:30"],
                 # phase326: 送る前の購入限度額の照会。off は何も読まない・shadow は数えるだけ・on は足りない点を断る
                 "limit_check": "off", "limit_timeout_sec": 15, "limit_exe_sha": ""}
LIMIT_MODES = ("shadow", "on")
ENTROPY = b"keiba-ai phase218 ipat"
CRED_KEYS = ipat.ENV_KEYS  # INET-ID・加入者番号・暗証番号・P-ARS 番号(ipatgo の引数の順)
CRED_LABELS = {"IPAT_INET_ID": "INET-ID", "IPAT_SUBSCRIBER": "加入者番号", "IPAT_PIN": "暗証番号", "IPAT_PARS": "P-ARS 番号"}
# run が台帳に書く断りの理由(place の物とは別): after_arm・plan_changed・too_late_for_auto・post_conflict・post_out_of_range・
# over_auto_bet_cap・no_post_time・over_ipat_limit(phase326)。通知の言葉は notify/bets.py の REASON_WORDS
RETRY_REASONS = ("lock",)  # place がこの理由で断った行は、窓の中なら次の回にもう一度渡す
REARM_REASONS = ("after_arm", "plan_changed")  # 印と計画が合わないという断り。印を作り直したら済みから外す(phase218 v1.1)


class PlanError(ValueError):
    pass


# ---- 置き場・設定 -------------------------------------------------------------------------------
def _dir() -> Path:
    return ipat.DIR  # テストは ipat_buy.DIR を差し替える


def plan_path(day: str) -> Path:
    return _dir() / f"plan_{ipat.ymd(day)}.jsonl"


def status_path(day: str) -> Path:
    return _dir() / f"auto_{ipat.ymd(day)}.json"


def auto_config(path: Path | None = None) -> dict:
    """config/ipat.json の auto(無い鍵は既定)。型が違えば既定。"""
    p = path or ipat.CONFIG
    cfg = dict(AUTO_DEFAULTS)
    if p.exists():
        a = json.loads(p.read_text(encoding="utf-8")).get("auto")
        if isinstance(a, dict):
            for k, v in a.items():
                if k in cfg and type(v) is type(cfg[k]):
                    cfg[k] = v
    return cfg


def _hm(s: str) -> dtime:
    h, m = str(s).split(":")
    return dtime(int(h), int(m))


# ---- 認証(DPAPI。値は出さない)--------------------------------------------------------------------
def cred_path() -> Path:
    return _dir() / "cred.bin"


def _shape_ok(v) -> bool:
    return isinstance(v, str) and 0 < len(v) <= 64 and v.isascii() and v.isprintable() and not any(c.isspace() for c in v)


def load_cred() -> dict | None:
    """4 つそろっていれば {環境変数の名前: 値}。無い・戻せない・欠けていれば None(理由も値も出さない)。"""
    p = cred_path()
    if not p.exists():
        return None
    try:
        d = json.loads(dpapi(p.read_bytes(), protect=False, entropy=ENTROPY))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    d = {k: d.get(k) for k in CRED_KEYS} if isinstance(d, dict) else {}
    return d if all(_shape_ok(v) for v in d.values()) else None


def save_cred(d: dict) -> None:
    d = {k: d[k] for k in CRED_KEYS}
    if not all(_shape_ok(v) for v in d.values()):
        raise ValueError("形が違う(値は出さない)")
    p = cred_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(dpapi(json.dumps(d).encode(), protect=True, entropy=ENTROPY))
    os.replace(tmp, p)


def cmd_cred(args, ask=getpass.getpass) -> int:
    if args.sub == "status":
        d = load_cred()
        print(json.dumps({"登録": cred_path().exists(), "戻せる": d is not None}, ensure_ascii=False))
        return 0
    if args.sub == "clear":
        cred_path().unlink(missing_ok=True)
        print("登録を消した。")
        return 0
    cur = load_cred() or {}
    new = {}
    for k in CRED_KEYS:
        mark = "登録あり。Enter で今のまま" if k in cur else "未登録"
        v = ask(f"{CRED_LABELS[k]}({mark}。画面に出ません): ").strip()
        if not v and k in cur:
            v = cur[k]
        if not _shape_ok(v):
            print(f"{CRED_LABELS[k]}: 空か形が違うので登録しない(値は出さない)。")
            return 1
        if k == "IPAT_PIN" and v != cur.get(k) and ask("暗証番号をもう一度: ").strip() != v:
            print("暗証番号が一致しないので登録しない。")
            return 1
        new[k] = v
    save_cred(new)
    _fail_path().unlink(missing_ok=True)  # 失敗の数えを消す(phase241)
    print(f"登録した({cred_path()})。本番は arm がある日の run と、画面の端末で y を打った buy・stat・history が使う。")
    return 0


# ---- 計画 ---------------------------------------------------------------------------------------
def _append(p: Path, row: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def split_plan(text: str) -> list[str]:
    """計画のファイルの中身 → 空でない行(_lines と phase244 の封で同じ切り方)。"""
    return [x for x in text.split("\n") if x.strip()]


def _lines(p: Path) -> list[str]:
    if not p.exists():
        return []
    return split_plan(p.read_text(encoding="utf-8"))


def row_bet(day: str, r: dict) -> ipat.Bet:
    """計画の行 → Bet(形は to_line で確かめる)。"""
    try:
        nums = tuple(int(x) for x in r["numbers"])
        b = ipat.Bet(day, str(r["race_id"]), str(r["bet_type"]), nums, int(r["amount"]), str(r.get("strategy") or "auto"),
                     r.get("post") or None)
    except (KeyError, TypeError, ValueError) as e:
        raise PlanError(f"行の形が違う: {type(e).__name__}") from None
    ipat.to_line(b)
    if b.amount <= 0 or b.amount % 100:
        raise PlanError("金額は 100 円単位")
    return b


def read_plan(day: str) -> tuple[list[dict], list[str]]:
    """(生きている行の並び(drop を除く、入れた順)、ファイルの全行)。壊れた行は飛ばす。"""
    lines = _lines(plan_path(day))
    return parse_plan(lines), lines


def parse_plan(lines: list[str]) -> list[dict]:
    """行の並び → 生きている行(drop を除く、入れた順、_line は何行目か)。壊れた行は飛ばす。"""
    rows: dict[str, dict] = {}
    for i, ln in enumerate(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if r.get("kind") == "drop":
            rows.pop(str(r.get("id")), None)
        elif r.get("id") and r.get("race_id"):
            rows[str(r["id"])] = {**r, "_line": i}
    return list(rows.values())


def add_plan(day: str, race_id: str, bet_type: str, numbers, amount: int, strategy: str = "auto",
             post: str | None = None, now=lambda: datetime.now(JST)) -> dict:
    """守りの形と auto.bet_max と重複を確かめて 1 行足す。"""
    t = now()
    post_iso = f"{day}T{post}:00+09:00" if post and len(post) == 5 else post
    row = {"race_id": race_id, "bet_type": bet_type, "numbers": [int(x) for x in numbers], "amount": int(amount),
           "strategy": strategy, "post": post_iso}
    b = row_bet(day, row)
    cap = auto_config()["bet_max"]
    if b.amount > cap:
        raise PlanError(f"1 点 {cap} 円まで(config/ipat.json の auto.bet_max)")
    live, _ = read_plan(day)
    if any(k == b.key() for k in (row_bet(day, r).key() for r in live if _safe(day, r))):
        raise PlanError("同じ買い目が計画にある(2 口なら額を増やす)")
    row["id"] = hashlib.sha1(f"{b.key()}|{t.isoformat()}".encode()).hexdigest()[:10]
    row["at"] = t.isoformat(timespec="seconds")
    _append(plan_path(day), row)
    return row


def _safe(day: str, r: dict) -> bool:
    try:
        row_bet(day, r)
        return True
    except (PlanError, ipat.BetError):
        return False


def drop_plan(day: str, rid: str, now=lambda: datetime.now(JST)) -> bool:
    live, _ = read_plan(day)
    if not any(r["id"] == rid for r in live):
        return False
    _append(plan_path(day), {"kind": "drop", "id": rid, "at": now().isoformat(timespec="seconds")})
    return True


def plan_digest(lines: list[str], n: int | None = None) -> str:
    xs = lines if n is None else lines[:n]
    return hashlib.sha256("\n".join(xs).encode("utf-8")).hexdigest()


# ---- 印(計画と結びつける)-------------------------------------------------------------------------
def arm(day: str, day_cap: int, now=lambda: datetime.now(JST), lines: list[str] | None = None,
        extra: dict | None = None) -> dict:
    """日の印。lines を渡せば、その読みに結びつける(phase244 の封は、確かめた読みと同じ行で)。extra は印に足す欄(by など)。"""
    cfg = ipat.load_config()
    if not 100 <= day_cap <= cfg["day_max"]:
        raise PlanError(f"1 日の上限は 100〜{cfg['day_max']} 円(config/ipat.json の day_max)")
    if lines is None:
        _, lines = read_plan(day)
    obj = {**(extra or {}), "date": day, "day_cap": int(day_cap), "at": now().isoformat(timespec="seconds"),
           "plan_lines": len(lines), "plan_sha256": plan_digest(lines)}
    _dir().mkdir(parents=True, exist_ok=True)
    p = ipat.arm_path(day)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    os.replace(tmp, p)  # 見張り(通知)が書きかけを読まないように
    return obj


def writer_lock_path() -> Path:
    """計画を書く係(phase239 の plan_up_wide)が書く間に持つ鍵。phase244 の封も、これを取ってから計画を読む。"""
    return _dir() / "plan_writer.lock"


def read_arm(day: str) -> dict | None:
    p = ipat.arm_path(day)
    if not p.exists():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


# ---- 送り手 -------------------------------------------------------------------------------------
def _post_of(day: str, r: dict, posts: dict) -> tuple[datetime | None, str | None]:
    """(発走, 断る理由)。行の post と記録の両方があって食い違えば post_conflict。"""
    cands = []
    for iso in (r.get("post"), posts.get(str(r.get("race_id")))):
        if not iso:
            continue
        try:
            t = datetime.fromisoformat(str(iso))
        except ValueError:
            return None, "post_out_of_range"
        cands.append(t if t.tzinfo else t.replace(tzinfo=JST))
    if not cands:
        return None, None
    if len(cands) == 2 and cands[0] != cands[1]:
        return None, "post_conflict"
    return cands[0], None


def _in_range(post: datetime, day: str, cfg: dict) -> bool:
    lo, hi = (_hm(x) for x in cfg["post_range"])
    return post.astimezone(JST).date().isoformat() == day and lo <= post.astimezone(JST).time() <= hi


def _arm_seen(armed: dict | None) -> str | None:
    """印の at(作った時刻)の文字列。無い・文字列でなければ None。印の作り直しの見分けに使う(phase218 v1.1)。"""
    v = armed.get("at") if isinstance(armed, dict) else None
    return v if isinstance(v, str) and v else None


def _done_keys(day: str, live: bool, arm_seen: str | None = None) -> set[str]:
    """台帳から、もう扱った鍵(intent と断り。lock の断りだけは次の回にもう一度)。送った直後に落ちて起き直しても 2 回渡さない。
    v1.1: after_arm・plan_changed の断りは、断った回に読んだ印の at(行の arm_at_seen)が今の印の at(arm_seen)と違えば
    (印を作り直した)済みに数えない。どちらかが無い・文字列でない行は済みのまま。intent はいつも済み。"""
    out = set()
    for r in ipat.read_ledger(day):
        if r.get("live") is not live:
            continue
        kind = r.get("kind")
        if kind == "intent":
            out.add(r.get("key"))
        elif kind == "refused":
            reason = str(r.get("reason") or "")
            if reason in RETRY_REASONS:
                continue
            seen = r.get("arm_at_seen")
            if reason in REARM_REASONS and arm_seen and isinstance(seen, str) and seen and seen != arm_seen:
                continue
            out.add(r.get("key"))
    return out


def _refuse(day: str, b: ipat.Bet, reason: str, live: bool, t: datetime, arm_seen: str | None = None) -> dict:
    row = {"at": t.isoformat(timespec="seconds"), "key": b.key(), "race_id": b.race_id, "strategy": b.strategy,
           "kind": "refused", "reason": reason, "live": live, "auto": True}
    if arm_seen:
        row["arm_at_seen"] = arm_seen
    ipat.append(day, row)
    return row


def _write_status(day: str, st: dict) -> None:
    p = status_path(day)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _bound(day: str, lines: list[str], armed: dict | None) -> tuple[int | None, bool]:
    """印と計画の結びつき: (印の時点の行数(無ければ None)、計画が書き換わったか)。"""
    if not armed:
        return None, False
    n, sha = armed.get("plan_lines"), armed.get("plan_sha256")
    if isinstance(n, int) and not isinstance(n, bool) and isinstance(sha, str):
        return n, plan_digest(lines, n) != sha or len(lines) < n
    return None, False


# ---- phase326: 送る前の購入限度額の照会(設計 reports/phase326_ipat_limit_check_design.md)-------------------
def limit_path(day: str) -> Path:
    return _dir() / f"limit_{ipat.ymd(day)}.json"


def limit_load(day: str, mode: str) -> dict:
    """その日の照会の数え(件数・判定・使えない印だけ。額は持たない)。無い・読めない・形が違う欄は初めの値。"""
    lim = {"day": day, "mode": mode, "queries": 0, "usable": 0, "off": False, "why": None, "verdicts": {}, "refused": 0,
           "ahead": None}
    try:
        p = limit_path(day)
        obj = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        obj = {}
    if not isinstance(obj, dict) or obj.get("day") != day:
        return lim
    for k in ("queries", "usable", "refused"):
        if type(obj.get(k)) is int and obj[k] >= 0:
            lim[k] = obj[k]
    if obj.get("off") is True:
        lim["off"], lim["why"] = True, obj["why"] if isinstance(obj.get("why"), str) else None
    if isinstance(obj.get("verdicts"), dict):
        lim["verdicts"] = {str(k): v for k, v in obj["verdicts"].items() if v in ("send", "refuse")}
    if isinstance(obj.get("ahead"), str):
        lim["ahead"] = obj["ahead"]
    return lim


def limit_save(day: str, lim: dict) -> None:
    """書けなくても送りは止めない(使えない印はプロセスの中の lim が覚えている)。"""
    try:
        p = limit_path(day)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(lim, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except (OSError, ValueError, TypeError):
        pass


def _ok_sum(rows: list[dict]) -> int:
    """今日の本番で受け付けられた額(result が ok の鍵の intent の額。不明は入れない)。"""
    ok = {r.get("key") for r in rows if r.get("kind") == "result" and r.get("live") is True and r.get("status") == "ok"}
    return sum(int(r["amount"]) for r in rows if r.get("kind") == "intent" and r.get("live") is True and r.get("key") in ok)


def limit_query(day: str, env, cfg: dict, *, icfg: dict | None = None, run=subprocess.run,
                now=lambda: datetime.now(JST), sleep=time.sleep) -> tuple[str, int | str | None]:
    """stat を 1 回呼んで購入限度額を読む。("ok", 額)・("skip", None) = 今回は照会せず place の断りに任せる・
    ("off", 理由の記号) = 使えない(その日はもう照会しない)。例外は外へ出さない。額は戻り値だけで、どこにも書かない。"""
    try:
        icfg = icfg or ipat.load_config()
        secrets, exe = ipat.Secrets(env), ipat.exe_path(env)
        if secrets.missing() or not exe.exists():
            return "skip", None
        want = str(cfg.get("limit_exe_sha") or "")
        if not want or hashlib.sha256(exe.read_bytes()).hexdigest()[:12] != want:
            return "off", "exe_sha"  # 影で確かめた版と違う(stat は呼ばない)
        try:
            lock = ipat.Lock(ipat.LOCK).__enter__()
        except FileExistsError:
            return "skip", None
        try:
            prev = ipat.read_last_call()
            if prev and prev.get("left") and ipat.ipatgo_running(run):
                return "skip", None
            wait = ipat.gap_wait(prev, now(), icfg)
            if wait > 0:
                sleep(wait)
            ini_p = exe.parent / "stat.ini"
            before = ini_p.stat().st_mtime_ns if ini_p.exists() else None
            t0 = time.time()
            rc, _sec, note = ipat.call("stat", [], secrets, exe, float(cfg.get("limit_timeout_sec", 15)), run=run)
            ipat.note_last_call(now(), rc, ipat.ipatgo_running(run) if rc != 0 else False)
            if rc != 0:
                return "off", "timeout" if note == "timeout" else "rc"
            if not ini_p.exists():
                return "off", "no_ini"
            s = ini_p.stat()
            if s.st_mtime_ns == before or s.st_mtime < t0 - 2:
                return "off", "stale"  # この照会で書き直されていない
            ini = configparser.ConfigParser()
            ini.read_string(ipat.read_text_any(ini_p))
            if not ini.has_section("stat"):
                return "off", "shape"
            sec = ini["stat"]
            if re.sub(r"\D", "", sec.get("date", "")) != ipat.ymd(day):
                return "off", "date"
            lim_s, daily_s = sec.get("limit_vote_amount", "").strip(), sec.get("daily_vote_amount", "").strip()
            if not (lim_s.isascii() and lim_s.isdigit() and daily_s.isascii() and daily_s.isdigit()):
                return "off", "shape"
            if int(daily_s) < _ok_sum(ipat.read_ledger(day)):
                return "off", "daily"  # 今日の購入額が台帳の受付より小さい = 読み方か単位が違う
            return "ok", int(lim_s)
        finally:
            lock.__exit__(None, None, None)
    except Exception as e:  # noqa: BLE001 文は捨てて型だけ
        return "off", f"error:{type(e).__name__}"


def _limit_ask(day: str, lim: dict, env, cfg: dict, icfg: dict, lq) -> int | None:
    """照会を 1 回。使えれば残り(限度額)、使えない・今回は照会しないなら None。例外は出さず、使えない印にする。"""
    try:
        kind, val = (lq or limit_query)(day, env, cfg, icfg=icfg)
    except Exception as e:  # noqa: BLE001
        kind, val = "off", f"error:{type(e).__name__}"
    if kind == "skip":
        return None
    lim["queries"] += 1
    if kind == "ok" and type(val) is int and val >= 0:
        lim["usable"] += 1
        return val
    lim["off"], lim["why"] = True, str(val) if kind == "off" else "shape"
    return None


def once(day: str, t: datetime, cfg: dict, *, place=ipat.place, env=os.environ, cred=load_cred,
         posts=None, dry: bool = False, lim: dict | None = None, lq=None) -> dict:
    """1 回分: 計画を読み、送る時刻の行を place に渡す。戻り値は状態(件数だけ)。
    lim(phase326、run が持つその日の照会の数え)が None なら限度額の照会は何もしない。"""
    st = {"at": t.isoformat(timespec="seconds"), "day": day, "plan": 0, "armed": False, "live": False, "sent": 0, "dry": 0,
          "unknown": 0, "refused": 0, "pending": 0, "no_post": 0, "done": False, "stopped": False, "today": None}
    if ipat.STOP.exists():
        st.update(stopped=True, done=True, today=_today(day))
        return st
    rows, lines = read_plan(day)
    icfg = ipat.load_config()
    cap = ipat.armed_cap(day, icfg)
    armed = read_arm(day) if cap is not None else None
    live = cap is not None and not dry
    st.update(plan=len(rows), armed=cap is not None, live=live)
    bound_n, changed = _bound(day, lines, armed)
    arm_at = None
    if armed and bound_n is None:
        try:
            arm_at = datetime.fromisoformat(str(armed.get("at")))
        except ValueError:
            arm_at = None
    arm_seen = _arm_seen(armed)  # 印の種類に関係なく読む(上の arm_at はハッシュ無しの印の時刻の規則だけ)
    done = _done_keys(day, live, arm_seen)
    posts = posts if posts is not None else ipat.jra_live.post_times(day)
    secrets = None
    end = datetime.combine(t.astimezone(JST).date(), _hm(cfg["end_time"]), tzinfo=JST)
    mode = cfg.get("limit_check", "off")
    if mode not in LIMIT_MODES:
        lim = None
    asked, remaining = False, None  # phase326: 照会はこの回に 1 回まで。残りはこの回の中だけ(次の回に持ち越さない)
    later: list[tuple] = []  # 窓がまだ開いていない行(発走・race_id・額)。先の知らせの計算に使う
    for r in rows:
        try:
            b = row_bet(day, r)
        except (PlanError, ipat.BetError):
            st["refused"] += 1
            continue
        if b.key() in done:
            continue
        why = None
        if changed:
            why = "plan_changed"
        elif bound_n is not None and r["_line"] >= bound_n:
            why = "after_arm"
        elif arm_at is not None:  # ipat_buy.py arm で作った印(ハッシュ無し): 印より後に足した行は送らない
            try:
                if datetime.fromisoformat(str(r.get("at"))) > arm_at:
                    why = "after_arm"
            except ValueError:
                why = "after_arm"
        if why is None and b.amount > cfg["bet_max"]:
            why = "over_auto_bet_cap"
        post, perr = (None, None) if why else _post_of(day, r, posts)
        if why is None and perr:
            why = perr
        if why is None and post is None:
            if t >= end:
                why = "no_post_time"
            else:
                st["pending"] += 1
                st["no_post"] += 1
                continue
        if why is None and not _in_range(post, day, cfg):
            why = "post_out_of_range"
        if why:
            _refuse(day, b, why, live, t, arm_seen)
            done.add(b.key())
            st["refused"] += 1
            continue
        open_at = post - timedelta(seconds=cfg["send_before_sec"])
        if t < open_at:
            st["pending"] += 1
            later.append((post, b.race_id, b.amount))
            continue
        if t > open_at + timedelta(seconds=cfg["late_sec"]):
            _refuse(day, b, "too_late_for_auto", live, t, arm_seen)
            done.add(b.key())
            st["refused"] += 1
            continue
        e = env
        if live:
            if secrets is None:
                secrets = cred() or {}
            e = {**env, **secrets}  # プロセスの環境には出さない。place → call が ipatgo の引数にするだけ
        verdict = None
        if live and lim is not None and not lim["off"]:
            if not asked:  # その回に初めて本番で送る点の直前に 1 回だけ
                asked = True
                remaining = _limit_ask(day, lim, e, cfg, icfg, lq)
            if remaining is not None:
                verdict = "refuse" if remaining < b.amount else "send"
                if verdict == "refuse" and mode == "on":  # 足りない点は送らずに断る(影は数えるだけで送る)
                    _refuse(day, b, "over_ipat_limit", live, t, arm_seen)
                    done.add(b.key())
                    st["refused"] += 1
                    lim["verdicts"][b.key()] = "refuse"
                    lim["refused"] += 1
                    continue
        res = place([ipat.Bet(day, b.race_id, b.bet_type, b.numbers, b.amount, b.strategy, post.isoformat())], env=e)
        done.add(b.key())
        if verdict is not None and any(x.get("kind") == "result" and x.get("live") is True
                                       and x.get("status") in ("ok", "unknown") for x in res):
            remaining -= b.amount  # 引くのも判定を書くのも、本番の結果(ok・不明)が返った点だけ(lock・上限などの断りは引かない)
            lim["verdicts"][b.key()] = verdict
        for x in res:
            k, s = x.get("kind"), x.get("status")
            if k == "result" and s == "dry":
                st["dry"] += 1
            elif k == "result":
                st["sent"] += 1
                st["unknown"] += int(s == "unknown")  # 買えたか分からない(送った数にも入る。止めはしない、phase243)
            elif k == "refused":
                st["refused"] += 1
        if ipat.STOP.exists():
            st["stopped"] = True
            break
    if lim is not None:
        if asked:
            limit_save(day, lim)  # 止めの印で抜けた回も数えは残す(止めるのは下の先の知らせだけ)
        if remaining is not None and not st["stopped"] and later:
            try:  # 先の知らせ: 次のレース(窓がまだ開いていない中で発走がいちばん早い)の分に残りが足りるか
                rid = min(later, key=lambda x: (x[0], x[1]))[1]
                if remaining < sum(x[2] for x in later if x[1] == rid) and lim["ahead"] != rid:
                    lim["ahead"] = rid
                    limit_save(day, lim)
            except Exception:  # noqa: BLE001 数えと状態は先に書いてある
                pass
        vs = list(lim["verdicts"].values())
        st["limit"] = {"mode": mode, "queries": lim["queries"], "usable": lim["usable"], "off": lim["off"], "why": lim["why"],
                       "send": vs.count("send"), "refuse": vs.count("refuse"), "refused": lim["refused"],
                       "ahead": lim["ahead"] is not None}
    st["done"] = st["stopped"] or (st["pending"] == 0) or t >= end
    st["today"] = _today(day)
    return st


def _today(day: str) -> dict | None:
    """今日の本番の結果の数(全部の戦略。ok・不明と不明の内訳)。台帳が読めなければ None。"""
    try:
        return ipat.live_results(ipat.read_ledger(day))
    except (ValueError, OSError):
        return None


def acquire(p: Path):
    """自分の lock(先頭の 1 バイト。プロセスが終われば解ける)。取れなければ None。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    f = p.open("a+b")
    try:
        f.seek(0)
        if msvcrt is not None:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def release(h) -> None:
    if h is None:
        return
    try:
        h.seek(0)
        if msvcrt is not None:
            msvcrt.locking(h.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    h.close()


def _note(e: BaseException) -> None:
    """回の外の例外を型の名前だけ残す(文には引数や env が入りうる)。"""
    try:
        _dir().mkdir(parents=True, exist_ok=True)
        with (_dir() / "auto.log").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now(JST).isoformat(timespec='seconds')} {type(e).__name__}\n")
    except OSError:
        pass


def _period(day: str, t: datetime, dry: bool) -> str | None:
    """phase244: 期間の印から今日の日の印を作る(封。dry は評価だけ)。期間の印が無ければ None。
    失敗は型の名前だけ返す(送り手は止めない。その回の送りは続ける)。"""
    try:
        import ipat_period  # 期間の印の口(循環を避けて回の中で読む)
        r = ipat_period.seal(day, t, write=not dry)
    except Exception as e:  # noqa: BLE001
        return f"error:{type(e).__name__}"
    return None if r == "no_period" else r


def run(day: str | None = None, *, now=lambda: datetime.now(JST), sleep=time.sleep, place=ipat.place, env=os.environ,
        cred=load_cred, posts=None, dry: bool = False, max_loops: int | None = None, cfg: dict | None = None) -> int:
    """常駐(当日の end_time まで)。計画・印・発走の記録が何も無い日はすぐ終わる。"""
    t = now()
    day = day or t.astimezone(JST).date().isoformat()
    cfg = cfg or auto_config()
    if not plan_path(day).exists() and ipat.armed_cap(day, ipat.load_config()) is None \
            and not (posts if posts is not None else ipat.jra_live.post_times(day)):
        return 0
    h = acquire(_dir() / "auto.lock")
    if h is None:
        return 13
    loops = 0
    # phase326: 照会の数えは run が持って毎回渡す(使えない印はファイルが書けなくても覚える)。off は読みも作りもしない
    lim = limit_load(day, cfg["limit_check"]) if cfg.get("limit_check") in LIMIT_MODES else None
    try:
        while True:
            t = now()
            ps = _period(day, t, dry)  # phase244: 封は送る前に(この回から本番になる)
            try:
                st = once(day, t, cfg, place=place, env=env, cred=cred, posts=posts, dry=dry, lim=lim)
                if ps is not None:
                    st["period"] = ps  # 封の結果(理由の記号だけ)
                _write_status(day, st)
            except Exception as e:  # noqa: BLE001 1 回の失敗で止めない(次の回で引き直す)
                _note(e)
                st = None
            loops += 1
            if st is not None and st["done"]:
                break
            if max_loops is not None and loops >= max_loops:
                break
            sleep(float(cfg["poll_sec"]))
    finally:
        release(h)
    return 0


# ---- 命令 ---------------------------------------------------------------------------------------
# ---- 手で使う口(phase241): 保存済みの認証で buy・stat・history ---------------------------------------
MANUAL_CMDS = ("buy", "stat", "history")
FAIL_LIMIT = 2  # 本番の照会・購入が続けてこの回数うまくいかなければ、cred set まで断る(古い認証で失敗のログインを重ねない)
AGENT_ENV = "CLAUDECODE"  # Claude Code のシェルに付く(端末パネルのタブには付かない、11/08 確認)。あれば断る


def _is_console(stream) -> bool:
    """stream が Windows のコンソール(画面の端末)か。isatty() は NUL でも True になるので GetConsoleMode で見る。"""
    try:
        if stream is None or not stream.isatty():
            return False
        fd = stream.fileno()
    except (AttributeError, ValueError, OSError):
        return False
    if msvcrt is None:
        return False  # Windows の外では動かさない(安全側)
    try:
        import ctypes
        mode = ctypes.c_uint32()
        h = msvcrt.get_osfhandle(fd)
        return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(h), ctypes.byref(mode)))
    except (OSError, ValueError, AttributeError):
        return False


def console() -> bool:
    """標準入力と標準出力の両方が画面の端末のときだけ True。"""
    return _is_console(sys.stdin) and _is_console(sys.stdout)


def _flush_input() -> None:
    """尋ねる直前に、先に打たれていた入力(y と Enter など)を捨てる。"""
    if msvcrt is None:
        return
    try:
        import ctypes
        ctypes.windll.kernel32.FlushConsoleInputBuffer(ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno())))
    except (OSError, ValueError, AttributeError):
        pass


def confirm(what: str, ask=input, flush=None) -> bool:
    """何をするかを出して y を尋ねる。y のときだけ True(EOF・Ctrl+C・ほかの文字は False)。先打ちは捨ててから尋ねる。"""
    (flush or _flush_input)()
    try:
        return ask(f"{what}\nよければ y を打って Enter: ").strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


def _fail_path() -> Path:
    return _dir() / "manual_fail.json"


def fail_count() -> int:
    """続けてうまくいかなかった本番の照会・購入の回数。読めなければ断る側(FAIL_LIMIT)。"""
    p = _fail_path()
    if not p.exists():
        return 0
    try:
        return int(json.loads(p.read_text(encoding="utf-8"))["count"])
    except (OSError, ValueError, KeyError, TypeError):
        return FAIL_LIMIT


def note_result(cmd: str, ok: bool, now=lambda: datetime.now(JST)) -> None:
    """うまくいけば数えを消し、いかなければ 1 足す(回数・時刻・命令の名前だけ。値・組番は書かない)。"""
    p = _fail_path()
    if ok:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"count": fail_count() + 1, "at": now().isoformat(timespec="seconds"), "cmd": cmd}), encoding="utf-8")


def _combo(key) -> tuple | None:
    """鍵(日|レース|券種|組|戦略)から(レース, 券種, 組)。戦略は見ない。"""
    parts = str(key or "").split("|")
    return tuple(parts[1:4]) if len(parts) == 5 else None


def same_bets(day: str, b: ipat.Bet) -> list[str]:
    """同じレース・券種・組が、今日すでに本番で送った物か、計画にあって送り手がまだ送りうる物(台帳で済みでない)か。"""
    me = _combo(b.key())
    out = [f"送った({r.get('strategy')})" for r in ipat.read_ledger(day)
           if r.get("kind") == "intent" and r.get("live") is True and _combo(r.get("key")) == me]
    arm_seen = _arm_seen(read_arm(day)) if ipat.armed_cap(day, ipat.load_config()) is not None else None
    done = _done_keys(day, True, arm_seen)  # 送り手と同じ規則(印を作り直せば after_arm の行も送りうる)
    rows, _ = read_plan(day)
    for r in rows:
        if not _safe(day, r):
            continue
        k = row_bet(day, r).key()
        if _combo(k) == me and k not in done:
            out.append(f"計画にある({r.get('strategy')})")
    return out


def settle_orphans(day: str, now=lambda: datetime.now(JST)) -> int:
    """lock が無いのに今日の本番の intent に result が無い鍵(送る途中で止まった)に result unknown を足す。件数を返す。
    その鍵は intent があるので 1 日送り直さない。止めはしない(phase243。旧: STOP を書いた)。"""
    if ipat.LOCK.exists():
        return 0  # 送っている最中(place が lock を持つ)
    rows = ipat.read_ledger(day)
    have = {r.get("key") for r in rows if r.get("kind") == "result" and r.get("live") is True}
    orphans = [r for r in rows if r.get("kind") == "intent" and r.get("live") is True and r.get("key") not in have]
    if not orphans or ipat.LOCK.exists():
        return 0
    for r in orphans:
        ipat.append(day, {"at": now().isoformat(timespec="seconds"), "key": r.get("key"), "race_id": r.get("race_id"),
                          "strategy": r.get("strategy"), "kind": "result", "live": True, "status": "unknown", "note": "orphan"})
    return len(orphans)


def _query_view(mode: str, latest: bool, env: dict, query) -> dict:
    """照会と表示(ipat_buy.py main の stat・history と同じ形)。"""
    if mode == "stat":
        rc, sec, note = query("stat", [], env=env)
        p = ipat.exe_path(env).parent / "stat.ini"
        ini = configparser.ConfigParser()
        if rc == 0 and p.exists():
            ini.read_string(ipat.read_text_any(p))
        return {"rc": rc, "sec": sec, "note": note, "stat": dict(ini["stat"]) if ini.has_section("stat") else None}
    rc, sec, note = query("history", ["--latest"] if latest else [], env=env)
    p = ipat.exe_path(env).parent / "result.csv"
    rows = list(csv.reader(ipat.read_text_any(p).splitlines())) if rc == 0 and p.exists() else []
    return {"rc": rc, "sec": sec, "note": note, "result_rows": rows}


def _manual_buy(args, *, ask, cred, place, out, env, now) -> int:
    post = f"{args.date}T{args.post}:00+09:00" if args.post else None
    b = ipat.Bet(args.date, args.race, args.type, tuple(args.num), args.amount, "manual", post)
    line = ipat.to_line(b)  # 形が違えば BetError(尋ねる前に断る)
    cap = ipat.armed_cap(args.date, ipat.load_config())
    if cap is None:
        out(f"{args.date} は印が無いので dry(送らない・認証は読まない): {line}")
        out(json.dumps(place([b]), ensure_ascii=False, indent=1))
        return 0
    try:
        n = settle_orphans(args.date, now=now)
        if n:
            out(f"前の送りが途中で終わった買い目が {n} 件あった(買えたか分からないので、その買い目は送り直さない。history で確かめられる)。")
        if ipat.STOP.exists():
            out(f"止めの印がある({ipat.STOP}、手で置いた止め)。消すまで送らない。送らなかった。")
            return 1
        same = same_bets(args.date, b)
        used = ipat.spent(ipat.read_ledger(args.date), True)
    except (ValueError, OSError):
        out("今日の記録が読めないので送らない。")
        return 1
    if same and not getattr(args, "again", False):
        out("同じ買い目が今日すでにある: " + "・".join(same) + "。重ねて買うなら --again を付ける。送らなかった。")
        return 1
    if not confirm(f"本番で送る: {line}(今日の印 {cap} 円、使った額 {used} 円)", ask):
        out("送らなかった。")
        return 1
    c = cred()
    if not c:
        out("保存した認証が戻せない(ipat_auto.py cred set を)。送らなかった。")
        return 1
    try:
        res = place([b], env={**env, **c})
    except BaseException:  # Ctrl+C など: 買えたか分からないので、その鍵に result unknown を足して投げ直す(止めない、phase243)
        try:
            settle_orphans(args.date, now=now)
        except Exception:  # noqa: BLE001 書けなくても元の例外を投げる(次の buy の前にも同じことをする)
            pass
        raise
    for x in res:
        if x.get("kind") == "result" and x.get("live"):
            note_result("buy", x.get("status") == "ok", now=now)
    out(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def cmd_manual(args, *, is_console=console, ask=input, cred=load_cred, place=None, query=None, out=print, env=None,
               now=lambda: datetime.now(JST)) -> int:
    """手の buy・stat・history(phase241)。画面の端末で y を打ったときだけ、保存済みの認証を戻して使う。"""
    env = os.environ if env is None else env
    place = place or ipat.place
    query = query or ipat.query
    if env.get(AGENT_ENV):
        out("Claude Code のシェルからは動かさない(自分の PowerShell の窓か端末パネルで打つ)。認証は読まず、何もしなかった。")
        return 1
    if not is_console():
        out("画面の端末(PowerShell の窓か端末パネルで直接)でだけ動く。認証は読まず、何もしなかった。")
        return 1
    n = fail_count()
    if n >= FAIL_LIMIT:
        out(f"保存した認証での照会・購入が続けて {n} 回うまくいかなかった。値が古いかもしれないので ipat_auto.py cred set を(するまで断る)。")
        return 1
    if n:
        out("前回はうまくいかなかった(IPAT の答えが 0 でない)。値が古いなら ipat_auto.py cred set を。")
    if args.cmd == "buy":
        return _manual_buy(args, ask=ask, cred=cred, place=place, out=out, env=env, now=now)
    what = "IPAT の残高を照会する" if args.cmd == "stat" else "IPAT の投票の履歴を照会する"
    if not confirm(what, ask):
        out("照会しなかった。")
        return 1
    c = cred()
    if not c:
        out("保存した認証が戻せない(ipat_auto.py cred set を)。照会しなかった。")
        return 1
    view = _query_view(args.cmd, bool(getattr(args, "latest", False)), {**env, **c}, query)
    note_result(args.cmd, view["rc"] == 0, now=now)
    out(json.dumps(view, ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("--date", required=True)
    a.add_argument("--race", required=True)
    a.add_argument("--type", required=True, choices=sorted(ipat.BET_TYPES))
    a.add_argument("--num", type=int, nargs="+", required=True)
    a.add_argument("--amount", type=int, required=True)
    a.add_argument("--strategy", default="auto")
    a.add_argument("--post", help="発走 HH:MM(jra_live の記録に無いとき)")
    ls = sub.add_parser("list")
    ls.add_argument("--date", required=True)
    d = sub.add_parser("drop")
    d.add_argument("--date", required=True)
    d.add_argument("--id", required=True)
    ar = sub.add_parser("arm")
    ar.add_argument("--date", required=True)
    ar.add_argument("--day-cap", type=int, required=True)
    c = sub.add_parser("cred")
    c.add_argument("sub", choices=["set", "status", "clear"])
    r = sub.add_parser("run")
    r.add_argument("--date")
    r.add_argument("--dry", action="store_true", help="印があっても送らない(dry の記録だけ)")
    r.add_argument("--once", action="store_true", help="1 回だけ見て終わる")
    mb = sub.add_parser("buy", help="手で 1 点(保存済みの認証。画面の端末で y を 1 回、phase241)")
    mb.add_argument("--date", required=True)
    mb.add_argument("--race", required=True)
    mb.add_argument("--type", required=True, choices=sorted(ipat.BET_TYPES))
    mb.add_argument("--num", type=int, nargs="+", required=True)
    mb.add_argument("--amount", type=int, required=True)
    mb.add_argument("--post", help="発走 HH:MM(jra_live の記録に無いとき)")
    mb.add_argument("--again", action="store_true", help="今日すでに送った・計画にある同じ買い目を重ねて買う")
    sub.add_parser("stat", help="残高の照会(保存済みの認証。画面の端末で y、phase241)")
    mh = sub.add_parser("history", help="投票の履歴の照会(保存済みの認証。画面の端末で y、phase241)")
    mh.add_argument("--latest", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            row = add_plan(args.date, args.race, args.type, args.num, args.amount, args.strategy, args.post)
            print(json.dumps({"id": row["id"], "race_id": row["race_id"], "bet_type": row["bet_type"], "numbers": row["numbers"],
                              "amount": row["amount"]}, ensure_ascii=False))
        elif args.cmd == "list":
            rows, _ = read_plan(args.date)
            for x in rows:
                print(json.dumps({k: x.get(k) for k in ("id", "at", "race_id", "bet_type", "numbers", "amount", "strategy", "post")},
                                 ensure_ascii=False))
            print(f"{len(rows)} 件")
        elif args.cmd == "drop":
            print("取り消した。" if drop_plan(args.date, args.id) else "その id は計画に無い。")
        elif args.cmd == "arm":
            obj = arm(args.date, args.day_cap)
            print(f"{args.date} は本番(1 日 {obj['day_cap']} 円まで、計画 {obj['plan_lines']} 行と結びつけた)。"
                  f"止めるのは ipat_buy.py disarm か {ipat.STOP}")
        elif args.cmd == "cred":
            return cmd_cred(args)
        elif args.cmd == "run":
            return run(args.date, dry=args.dry, max_loops=1 if args.once else None)
        elif args.cmd in MANUAL_CMDS:
            return cmd_manual(args)
    except (PlanError, ipat.BetError) as e:
        print(f"断った: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
