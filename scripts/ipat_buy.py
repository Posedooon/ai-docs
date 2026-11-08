"""phase186: 馬券の自動購入(IPATGO の ipatgo.exe。設計 reports/phase186_ipat_buy_design.md)。

既定は買わない(dry-run: 送るはずだった行を記録するだけ)。その日の arm のファイルがあるときだけ本番。
認証の値は環境変数(か --ask で尋ねた値)から ipatgo.exe の引数に渡すだけで、記録・表示・例外の文に出さない。
送り直さない(rc ≠ 0・時間切れは「不明」として上限に数え、その鍵は 1 日送り直さない)。不明でも止めない(phase243、11/08 ユーザーの決定)。
STOP は手で置く止めの印(あれば何も送らない)。ipatgo.exe は前の呼び出しが終わってから gap_sec あけて呼ぶ
(place の呼び出し・送り手・照会をまたいで data/ipat/last_call.json で測る)。
arm はユーザーだけが作る。閲覧のサーバー・launcher・予想の経路からは呼ばない(設計 1.1)。

  uv run python scripts/ipat_buy.py check
  uv run python scripts/ipat_buy.py arm --date 2026-11-08 --day-cap 3000   # ユーザーが起動する(本番になる)
  uv run python scripts/ipat_buy.py buy --date 2026-11-08 --race 202605050601 --type TANSYO --num 5 --amount 100 --ask
  uv run python scripts/ipat_buy.py stat --ask | history [--latest] --ask | disarm --date …

IPAT にログインする起動(本番の buy・stat・history)はユーザーが行う(Claude は起動しない)。
"""
from __future__ import annotations

import argparse
import csv
import configparser
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import jra_live  # noqa: E402

JST = jra_live.JST
DIR = ROOT / "data" / "ipat"  # 記録・arm・STOP・lock(git の外)
STOP = DIR / "STOP"
LOCK = DIR / "ipat.lock"
CONFIG = ROOT / "config" / "ipat.json"
EXE_ENV = "IPATGO_EXE"
DEFAULT_EXE = r"C:\umagen\ipatgo\ipatgo.exe"  # IPATGOX の既定の入れ先(説明書)
ENV_KEYS = ("IPAT_INET_ID", "IPAT_SUBSCRIBER", "IPAT_PIN", "IPAT_PARS")  # ipatgo の引数の順(INET-ID・加入者番号・暗証番号・P-ARS番号)
DEFAULTS = {"bet_max": 1000, "race_max": 3000, "day_max": 30000, "timeout_sec": 30, "margin_sec": 2, "gap_sec": 1.0}
DEADLINE_BEFORE = timedelta(seconds=60)  # 即PAT の締切は発走 1 分前(JRA 公式)
VENUES = {"01": "SAPPORO", "02": "HAKODATE", "03": "FUKUSHIMA", "04": "NIIGATA", "05": "TOKYO",
          "06": "NAKAYAMA", "07": "CHUKYO", "08": "KYOTO", "09": "HANSHIN", "10": "KOKURA"}
BET_TYPES = {  # 券種: (頭数, 順番が意味を持つか)。v1 は NORMAL だけ
    "TANSYO": (1, False), "FUKUSYO": (1, False), "WAKUREN": (2, False), "UMAREN": (2, False),
    "WIDE": (2, False), "UMATAN": (2, True), "SANRENPUKU": (3, False), "SANRENTAN": (3, True)}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class BetError(ValueError):
    pass


@dataclass(frozen=True)
class Bet:
    race_date: str  # YYYY-MM-DD
    race_id: str  # 12 桁(年・場・回・日・R)
    bet_type: str
    numbers: tuple[int, ...]
    amount: int
    strategy: str = "manual"
    post: str | None = None  # 発走(ISO)。無ければ jra_live.post_times から

    def combo(self) -> list[int]:
        return list(self.numbers) if BET_TYPES[self.bet_type][1] else sorted(self.numbers)

    def key(self) -> str:
        return "|".join([self.race_date, self.race_id, self.bet_type, "-".join(f"{n:02d}" for n in self.combo()), self.strategy])


def to_line(b: Bet) -> str:
    """IPATGO の投票データ `yyyyMMdd,場,R,券種,NORMAL,,組番,金額`(説明書 blog-entry-6)。R は先頭の 0 なし。"""
    rid = b.race_id
    if not (len(rid) == 12 and rid.isdigit() and rid[4:6] in VENUES and 1 <= int(rid[10:12]) <= 12):
        raise BetError("race_id が中央の 12 桁でない")
    if rid[:4] != b.race_date[:4]:
        raise BetError("race_id の年と日付が合わない")
    if b.bet_type not in BET_TYPES:
        raise BetError(f"券種が v1 の対象でない: {b.bet_type}")
    n, _ = BET_TYPES[b.bet_type]
    top = 8 if b.bet_type == "WAKUREN" else 18
    if len(b.numbers) != n or not all(isinstance(x, int) and 1 <= x <= top for x in b.numbers):
        raise BetError(f"{b.bet_type} は 1〜{top} の番号を {n} つ")
    if b.bet_type != "WAKUREN" and len(set(b.numbers)) != n:
        raise BetError("同じ馬番が重なっている")
    if not (isinstance(b.amount, int) and b.amount >= 100 and b.amount % 100 == 0):
        raise BetError("金額は 100 円単位")
    combo = "-".join(f"{x:02d}" for x in b.combo())
    return f"{b.race_date.replace('-', '')},{VENUES[rid[4:6]]},{int(rid[10:12])},{b.bet_type},NORMAL,,{combo},{b.amount}"


# ---- 設定・記録・arm ----------------------------------------------------------------------
def load_config(path: Path | None = None) -> dict:
    p = path or CONFIG
    cfg = dict(DEFAULTS)
    if p.exists():
        cfg.update({k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items() if k in DEFAULTS})
    return cfg


def ymd(day: str) -> str:
    datetime.strptime(day, "%Y-%m-%d")  # 形の確かめ(パスに入る)
    return day.replace("-", "")


def ledger_path(day: str) -> Path:
    return DIR / f"ledger_{ymd(day)}.jsonl"


def read_ledger(day: str) -> list[dict]:
    p = ledger_path(day)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def append(day: str, row: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with ledger_path(day).open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())  # 送る前の intent の行を、送る前に確実に残す


def arm_path(day: str) -> Path:
    return DIR / f"armed_{ymd(day)}.json"


def armed_cap(day: str, cfg: dict) -> int | None:
    """その日の arm の 1 日の上限。無い・壊れている・天井を超える → None(買わない)。"""
    p = arm_path(day)
    if not p.exists():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        cap = int(obj["day_cap"])
    except (ValueError, KeyError, TypeError):
        return None
    return cap if obj.get("date") == day and 100 <= cap <= cfg["day_max"] else None


def spent(rows: list[dict], live: bool, race_id: str | None = None) -> int:
    """送った額(intent の行から。結果が不明・失敗でも使ったとみなす)。"""
    return sum(r["amount"] for r in rows if r.get("kind") == "intent" and r.get("live") is live
               and (race_id is None or r.get("race_id") == race_id))


def live_results(rows: list[dict]) -> dict:
    """本番の結果の数(ok・不明)と、不明の内訳(rc=…・timeout・error:…・orphan)。値・組番・額は持たない(phase243)。"""
    out = {"ok": 0, "unknown": 0, "unknown_by": {}}
    for r in rows:
        if r.get("kind") != "result" or r.get("live") is not True:
            continue
        if r.get("status") == "ok":
            out["ok"] += 1
        elif r.get("status") == "unknown":
            out["unknown"] += 1
            why = str(r.get("note") or f"rc={r.get('rc')}")
            out["unknown_by"][why] = out["unknown_by"].get(why, 0) + 1
    return out


# ---- 認証・呼び出し -----------------------------------------------------------------------
class Secrets:
    """環境変数の認証の値。repr・str に値を出さない。"""

    def __init__(self, env=os.environ):
        self._v = [env.get(k, "") for k in ENV_KEYS]

    def missing(self) -> list[str]:
        return [k for k, v in zip(ENV_KEYS, self._v) if not v]

    def args(self) -> list[str]:
        return list(self._v)

    def __repr__(self) -> str:
        return "<Secrets>"

    __str__ = __repr__


def ask_env(env=os.environ, prompt=None) -> dict:
    """--ask: 入っていない認証の値をその場で尋ねる(画面に出さない・保存しない。PowerShell の履歴にも残らない)。"""
    import getpass

    prompt = prompt or getpass.getpass
    return {**env, **{k: prompt(f"{k}: ") for k in ENV_KEYS if not env.get(k)}}


def exe_path(env=os.environ) -> Path:
    return Path(env.get(EXE_ENV) or DEFAULT_EXE)


def call(mode: str, extra: list[str], secrets: Secrets | None, exe: Path, timeout: float,
         run=subprocess.run, clock=time.monotonic) -> tuple[int | None, float, str]:
    """ipatgo.exe を 1 回。(rc, 所要秒, 備考)。標準出力・例外の文は値を含みうるので持たない。"""
    cmd = [str(exe), mode, *(secrets.args() if secrets else []), *extra]
    t0 = clock()
    try:
        p = run(cmd, capture_output=True, timeout=timeout, cwd=str(exe.parent), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return None, round(clock() - t0, 2), "timeout"
    except Exception as e:  # noqa: BLE001  文は捨てて型だけ(cmd を含む例外がある)
        return None, round(clock() - t0, 2), f"error:{type(e).__name__}"
    return p.returncode, round(clock() - t0, 2), ""


def ipatgo_running(run=subprocess.run) -> bool | None:
    """時間切れ・失敗の後に ipatgo.exe が残っていないか(tasklist で見るだけ、止めない)。"""
    try:
        p = run(["tasklist", "/FI", "IMAGENAME eq ipatgo.exe", "/NH"], capture_output=True, text=True, timeout=10,
                creationflags=NO_WINDOW)
    except Exception:  # noqa: BLE001
        return None
    return "ipatgo.exe" in (p.stdout or "").lower()


def last_call_path() -> Path:
    return DIR / "last_call.json"


def read_last_call() -> dict | None:
    """前の ipatgo.exe の呼び出しの終わり(時刻・rc・残り)。無ければ {}、読めなければ None。"""
    p = last_call_path()
    if not p.exists():
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def note_last_call(end: datetime, rc: int | None, left: bool | None) -> None:
    """終わった時刻・rc・ipatgo.exe の残りだけを書く(値・組番は書かない)。ipat.lock の中で呼ぶ。書けなくても送りは止めない。"""
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        p = last_call_path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"end": end.isoformat(timespec="milliseconds"), "rc": rc, "left": left}), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def gap_wait(prev: dict | None, t: datetime, cfg: dict) -> float:
    """前の ipatgo.exe が終わってから gap_sec(説明書の 1 秒)まで、あと何秒待つか。記録が無ければ 0、読めなければ gap_sec。"""
    gap = float(cfg["gap_sec"])
    if prev is None:
        return gap
    if not prev:
        return 0.0
    try:
        end = datetime.fromisoformat(str(prev["end"]))
        return max(0.0, min(gap, gap - (t - end).total_seconds()))
    except (KeyError, ValueError, TypeError):
        return gap


class Lock:
    def __init__(self, path: Path):
        self.path = path
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)  # あれば FileExistsError
        os.write(self.fd, f"ipat {os.getpid()} {datetime.now(JST).isoformat(timespec='seconds')}".encode())
        return self

    def __exit__(self, *exc):
        os.close(self.fd)
        try:
            self.path.unlink()
        except OSError:
            pass


# ---- 購入の入口 ---------------------------------------------------------------------------
def post_of(b: Bet) -> datetime | None:
    iso = b.post or jra_live.post_times(b.race_date).get(b.race_id)
    if not iso:
        return None
    p = datetime.fromisoformat(iso)
    return p if p.tzinfo else p.replace(tzinfo=JST)


def refuse_reason(b: Bet, rows: list[dict], live: bool, day_cap: int, cfg: dict, t: datetime) -> str | None:
    try:
        to_line(b)
    except BetError as e:
        return f"bad_bet:{e}"
    if b.race_date != t.date().isoformat():
        return "not_today"
    post = post_of(b)
    if post is None:
        return "no_post_time"
    if post.date().isoformat() != b.race_date:
        return "post_date_mismatch"
    if t > post - DEADLINE_BEFORE - timedelta(seconds=cfg["margin_sec"]):
        return "after_deadline"
    if any(r.get("kind") == "intent" and r.get("live") is live and r.get("key") == b.key() for r in rows):
        return "duplicate"  # 同じ鍵は 1 日 1 回(結果が不明でも送り直さない)
    if b.amount > cfg["bet_max"]:
        return "over_bet_cap"
    if spent(rows, live, b.race_id) + b.amount > cfg["race_max"]:
        return "over_race_cap"
    if spent(rows, live) + b.amount > day_cap:
        return "over_day_cap"
    return None


def place(bets: list[Bet], now=lambda: datetime.now(JST), run=subprocess.run, sleep=time.sleep,
          env=os.environ, cfg: dict | None = None) -> list[dict]:
    """守りをすべて通して 1 件ずつ送る(arm が無い日は dry)。各件の結果の行を返す。"""
    cfg = cfg or load_config()
    out: list[dict] = []

    def done(day: str, row: dict) -> None:
        append(day, row)
        out.append(row)

    try:
        lock = Lock(LOCK).__enter__()
    except FileExistsError:
        return [{"kind": "refused", "race_id": b.race_id, "reason": "lock"} for b in bets]
    try:
        for b in bets:
            t = now()
            try:
                ymd(b.race_date)
                base = {"at": t.isoformat(timespec="seconds"), "key": b.key(), "race_id": b.race_id, "strategy": b.strategy}
            except (ValueError, KeyError, TypeError):
                out.append({"kind": "refused", "reason": "bad_bet:日付か券種の形が違う"})  # 記録の置き場が決まらないので書かない
                continue
            if STOP.exists():
                done(b.race_date, {**base, "kind": "refused", "reason": "stop"})
                continue
            cap = armed_cap(b.race_date, cfg)
            live = cap is not None
            try:
                rows = read_ledger(b.race_date)
            except (ValueError, OSError):  # 記録が読めない・壊れている → 数えられないので送らない
                out.append({**base, "kind": "refused", "reason": "ledger_unreadable", "live": live})
                continue
            why = refuse_reason(b, rows, live, cap if live else cfg["day_max"], cfg, t)
            secrets = Secrets(env) if live else None
            if why is None and live and secrets.missing():
                why = "secrets_missing:" + ",".join(secrets.missing())
            if why is None and live and not exe_path(env).exists():
                why = "exe_missing"
            if why:
                done(b.race_date, {**base, "kind": "refused", "reason": why, "live": live})
                continue
            if live:
                prev = read_last_call()
                if prev and prev.get("left") and ipatgo_running(run):
                    # 前の呼び出しの ipatgo.exe がまだ動いている → 重ねない。台帳に書かず lock と同じに返す(送り手は後でもう一度)
                    out.append({**base, "kind": "refused", "reason": "lock", "note": "ipatgo_left", "live": True})
                    continue
                wait = gap_wait(prev, t, cfg)
                if wait > 0:
                    sleep(wait)  # 前の ipatgo.exe が終わってから 1 秒あける(説明書。place の呼び出し・送り手をまたいでも)
                    t = now()
                    if STOP.exists() or refuse_reason(b, read_ledger(b.race_date), live, cap, cfg, t):
                        done(b.race_date, {**base, "kind": "refused", "reason": "stop_or_late_after_gap", "live": live})
                        continue
            line = to_line(b)
            sec_to_deadline = round((post_of(b) - DEADLINE_BEFORE - t).total_seconds(), 1)
            append(b.race_date, {**base, "kind": "intent", "live": live, "line": line, "amount": b.amount,
                                 "sec_to_deadline": sec_to_deadline})
            if not live:
                done(b.race_date, {**base, "kind": "result", "live": False, "status": "dry"})
                continue
            rc, sec, note = call("data", [line], secrets, exe_path(env), cfg["timeout_sec"], run=run)
            left = ipatgo_running(run) if rc != 0 else False
            note_last_call(now(), rc, left)
            row = {**base, "kind": "result", "live": True, "status": "ok" if rc == 0 else "unknown",
                   "rc": rc, "sec": sec, "note": note, "sec_to_deadline": sec_to_deadline}
            if rc != 0:  # 買えたか分からない → この鍵は 1 日送り直さない(intent が残り上限にも数える)。止めはしない(phase243)
                row["ipatgo_left"] = left
            done(b.race_date, row)
    finally:
        lock.__exit__(None, None, None)
    return out


# ---- 照会(stat・history。ユーザーが起動) -----------------------------------------------
def read_text_any(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def query(mode: str, extra: list[str], env=os.environ, run=subprocess.run, cfg: dict | None = None,
          now=lambda: datetime.now(JST), sleep=time.sleep) -> tuple[int | None, float, str]:
    cfg = cfg or load_config()
    secrets = Secrets(env)
    if secrets.missing():
        raise SystemExit("環境変数が入っていない: " + ",".join(secrets.missing()))
    exe = exe_path(env)
    if not exe.exists():
        raise SystemExit(f"ipatgo.exe が無い: {exe}")
    try:
        with Lock(LOCK):
            wait = gap_wait(read_last_call(), now(), cfg)
            if wait > 0:
                sleep(wait)  # 前の ipatgo.exe から 1 秒あける(送り手の place と同じ記録)
            rc, sec, note = call(mode, extra, secrets, exe, cfg["timeout_sec"], run=run)
            note_last_call(now(), rc, ipatgo_running(run) if rc != 0 else False)
            return rc, sec, note
    except FileExistsError:
        raise SystemExit(f"lock がある({LOCK})。他の購入・照会が動いているか、前回の残り")


def cmd_check(env=os.environ) -> dict:
    cfg = load_config()
    day = datetime.now(JST).date().isoformat()
    exe = exe_path(env)
    version = None
    if exe.exists():
        rc, _, note = call("version", [], None, exe, 15)
        version = "rc=%s %s" % (rc, note)
    rows = read_ledger(day)
    return {"exe": str(exe), "exe_exists": exe.exists(), "version_call": version,
            "env_set": {k: bool(env.get(k)) for k in ENV_KEYS}, "today": day, "armed_day_cap": armed_cap(day, cfg),
            "stop": STOP.exists(), "lock": LOCK.exists(), "spent_live": spent(rows, True), "spent_dry": spent(rows, False),
            "results_live": live_results(rows), "config": cfg}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    a = sub.add_parser("arm")
    a.add_argument("--date", required=True)
    a.add_argument("--day-cap", type=int, required=True)
    d = sub.add_parser("disarm")
    d.add_argument("--date", required=True)
    b = sub.add_parser("buy")
    b.add_argument("--date", required=True)
    b.add_argument("--race", required=True)
    b.add_argument("--type", required=True, choices=sorted(BET_TYPES))
    b.add_argument("--num", type=int, nargs="+", required=True)
    b.add_argument("--amount", type=int, required=True)
    b.add_argument("--strategy", default="manual")
    b.add_argument("--post", help="発走 HH:MM(jra_live の記録に無いとき)")
    s = sub.add_parser("stat")
    h = sub.add_parser("history")
    h.add_argument("--latest", action="store_true")
    for p in (b, s, h):
        p.add_argument("--ask", action="store_true", help="入っていない認証の値をその場で尋ねる(環境変数に置かない)")
    args = ap.parse_args(argv)
    env = ask_env() if getattr(args, "ask", False) else os.environ

    if args.cmd == "check":
        print(json.dumps(cmd_check(), ensure_ascii=False, indent=1))
    elif args.cmd == "arm":
        cfg = load_config()
        if not 100 <= args.day_cap <= cfg["day_max"]:
            raise SystemExit(f"1 日の上限は 100〜{cfg['day_max']} 円(config/ipat.json の day_max)")
        DIR.mkdir(parents=True, exist_ok=True)
        arm_path(args.date).write_text(json.dumps({"date": args.date, "day_cap": args.day_cap,
                                                   "at": datetime.now(JST).isoformat(timespec="seconds")}), encoding="utf-8")
        print(f"{args.date} は本番(1 日 {args.day_cap} 円まで)。止めるのは disarm か {STOP}")
    elif args.cmd == "disarm":
        arm_path(args.date).unlink(missing_ok=True)
        print(f"{args.date} は買わない(dry)")
    elif args.cmd == "buy":
        post = f"{args.date}T{args.post}:00+09:00" if args.post else None
        bet = Bet(args.date, args.race, args.type, tuple(args.num), args.amount, args.strategy, post)
        print(json.dumps(place([bet], env=env), ensure_ascii=False, indent=1))
    elif args.cmd == "stat":
        rc, sec, note = query("stat", [], env=env)
        p = exe_path().parent / "stat.ini"
        ini = configparser.ConfigParser()
        if rc == 0 and p.exists():
            ini.read_string(read_text_any(p))
        print(json.dumps({"rc": rc, "sec": sec, "note": note, "stat": dict(ini["stat"]) if ini.has_section("stat") else None},
                         ensure_ascii=False, indent=1))
    elif args.cmd == "history":
        rc, sec, note = query("history", ["--latest"] if args.latest else [], env=env)
        p = exe_path().parent / "result.csv"
        rows = list(csv.reader(read_text_any(p).splitlines())) if rc == 0 and p.exists() else []
        print(json.dumps({"rc": rc, "sec": sec, "note": note, "result_rows": rows}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
