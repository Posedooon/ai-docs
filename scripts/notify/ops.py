"""phase212 の運用の条件 N1〜N11(設計 reports/phase212_notify_bet_design.md 4 章。表の細部は phase212_history.md 2 章)。

check(root, now, cfg, mem) -> list[Event] を見張り(watch.py)が 5 分ごとに呼ぶ。読むだけ:
- lock を取らない・印を作らない・消さない・DB を開かない・launcher の日のログを読まない・外のサイトを見ない・何も書かない。
- ファイルは書き手の追記と削除を妨げない共有の形で短く開く(open_shared。Windows の普通の open は削除を妨げ、
  lock・印を消す書き手が落ちる)。置き換え(os.replace)は読んでいる短い間だけ妨げうる(書き手は数回試す)。
- 追記だけの JSONL は前回の位置から読み、改行で終わらない最後の行は次の回へ(read_new。位置は mem)。
- mem は state の中の自分用の dict(2 回続けて見た数・読んだ位置・前の段)で、ここで書き換える。
Event の bad: True/False は状態(正常→異常で 1 回、戻ったら recover_text を 1 回。recover_text が None なら黙って戻す)、
None は 1 回きりの出来事。読めなかった物は何も出さない(前の状態のまま)。
文は普通の言葉で 4 行以内。パス・URL・処理の内部の記号・例外の文を入れない(launcher の警告は texts.py の表で直し、
表に無い物は件数だけ)。パドックの cred.bin・session.bin と data/notify の秘密は開かない。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import texts  # noqa: E402
from notify.state import Event  # noqa: E402

JST = timezone(timedelta(hours=9))
PID_SLACK_SEC = 120  # launcher は起動の後に pid のファイルを書く。これより後に始まったプロセスは別物(PID の使い回し)
MAX_JSON = 1 << 20
MAX_READ = 4 << 20  # 1 回に読む JSONL の上限(残りは次の回)
TAIL = 64 * 1024  # 初めての回は JSONL の終わりのこれだけから読む
DISK_DEFAULT = {"C": {"info": 20, "warning": 15}, "D": {"info": 25}, "recover": 2}  # 段の名前は重さ(11/05 の 4 段階)
SENDERS = {"discord_urgent": "Discord の急ぎ", "discord_digest": "Discord のまとめ", "line": "LINE"}
REPEAT_SEC = 3600  # 手を動かせば直る critical(N1・N2・N13)を続いている間に送り直す間隔(phase280 B)
ODDS_LOCK = "odds_capture.lock"  # 中央のオッズの記録(T3)の起動の印。正しく終われば T3 が消す(phase48 8.3)
T3_START = dtime(7, 0)  # launcher が T3 を起こす時刻


# ---- 時刻 ---------------------------------------------------------------------------------------
def naive(t: datetime) -> datetime:
    """JST の naive にそろえる。"""
    return t.astimezone(JST).replace(tzinfo=None) if t.tzinfo else t


def parse_t(s) -> datetime | None:
    try:
        return naive(datetime.fromisoformat(str(s)))
    except (TypeError, ValueError):
        return None


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def epoch(t: datetime) -> float:
    """naive は JST とみなす。"""
    return (t if t.tzinfo else t.replace(tzinfo=JST)).timestamp()


def race_day(d: date, cfg: dict) -> bool:
    """中央の開催日の近似(土日と config の追加の開催日。前の晩に確かに知る材料は無い、history 2 章 6)。"""
    return d.weekday() >= 5 or d.isoformat() in (cfg.get("extra_race_days") or [])


# ---- 読み手(書き手を妨げない)-------------------------------------------------------------------
_K32 = None


def _k32():
    global _K32
    if _K32 is None:
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                  wintypes.DWORD, wintypes.HANDLE)
        k.CreateFileW.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        k.GetProcessTimes.restype = wintypes.BOOL
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.CloseHandle.restype = wintypes.BOOL
        _K32 = k
    return _K32


def open_shared(p: Path):
    """読むだけで開く(読み・書き・削除を共有。開いている間も書き手の置き換え・削除・追記が落ちない)。"""
    if os.name != "nt":
        return open(p, "rb")
    import msvcrt

    k = _k32()
    h = k.CreateFileW(str(p), 0x80000000, 0x7, None, 3, 0x80, None)  # GENERIC_READ・共有 3 種・OPEN_EXISTING
    if h is None or h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        k.CloseHandle(h)
        raise
    return os.fdopen(fd, "rb")


def read_small(p: Path, limit: int = MAX_JSON) -> bytes:
    with open_shared(p) as f:
        return f.read(limit)


def read_json(p: Path, default=None, broken=None):
    """JSON を 1 つ。無ければ default、読めない・壊れていれば broken。"""
    try:
        return json.loads(read_small(p).decode("utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        return broken


def read_new(p: Path, pos: dict, key: str, *, tail: int | None = None) -> tuple[list[dict], bool]:
    """追記だけの JSONL の、前回の続きの行(改行で終わった行だけ。半端な最後の行は次の回へ)。
    位置は pos[key] = {"name", "at"}。戻りは (行, 読み直したか)。ファイルが縮んだ・名前が替わったら頭から読み直す。
    tail を渡すと、初めての回はファイルの終わりの tail バイトから読む(切れた最初の行は捨てる)。"""
    ent = pos.get(key) if isinstance(pos.get(key), dict) else {}
    try:
        size = p.stat().st_size
    except OSError:
        return [], False
    same = ent.get("name") == p.name and isinstance(ent.get("at"), int) and 0 <= ent["at"] <= size
    reset = bool(ent) and not same
    at = ent["at"] if same else (max(0, size - tail) if tail else 0)
    try:
        with open_shared(p) as f:
            skip_head = False
            if at > 0 and not same:
                f.seek(at - 1)
                skip_head = f.read(1) != b"\n"
            f.seek(at)
            data = f.read(min(size - at, MAX_READ))
    except OSError:
        return [], False
    cut = data.rfind(b"\n")
    if cut < 0:
        if not same:
            pos[key] = {"name": p.name, "at": at}
        return [], reset
    lines = data[:cut].split(b"\n")
    if skip_head:
        lines = lines[1:]
    rows = []
    for ln in lines:
        try:
            r = json.loads(ln.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(r, dict):
            rows.append(r)
    pos[key] = {"name": p.name, "at": at + cut + 1}
    return rows, reset


def proc_info(pid) -> tuple[bool, float | None]:
    """(動いているか, 起動時刻の epoch 秒。分からなければ None)。見るだけで止めない。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False, None
    if pid <= 0:
        return False, None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return True, None
        except OSError:
            return False, None
        return True, None
    from ctypes import wintypes

    k = _k32()
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5, None  # 5 = 権限が無い(動いてはいる)
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # 259 = STILL_ACTIVE
            return False, None
        ft = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in ft)):
            return True, None
        return True, ((ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime) / 1e7 - 11644473600
    finally:
        k.CloseHandle(h)


def disk_free_gb(letter: str) -> float | None:
    """ドライブの空き(GB、launcher と同じ 1e9)。見えなければ None。"""
    top = f"{letter}:\\"
    if not os.path.exists(top):
        return None
    try:
        return shutil.disk_usage(top).free / 1e9
    except OSError:
        return None


def _day_event(mem: dict, cond: str, target: str, today: date, bad: bool, level: str, text: str,
               recover: str | None) -> Event:
    """その日のファイルから決まる状態。日が替わって消えただけなら黙って戻す(直ったとはしない)。"""
    d = mem.setdefault("day_bad", {})
    k = f"{cond}|{target}"
    if bad:
        d[k] = today.isoformat()
        return Event(cond, target, True, level, text, recover)
    was = d.pop(k, None)
    return Event(cond, target, False, level, text, None if was not in (None, today.isoformat()) else recover)


# ---- N1 自動運用が止まった ------------------------------------------------------------------------
def launcher_up(pidfile: Path) -> bool | None:
    """pid のファイルのプロセスが動いていて、起動時刻も合うか。ファイルが読めなければ None。"""
    try:
        raw = read_small(pidfile, 200).decode("utf-8", "replace").split()
    except FileNotFoundError:
        return False
    except OSError:
        return None
    try:
        pid = int(raw[0])
    except (IndexError, ValueError):
        return False
    written = None
    if len(raw) > 1:
        try:
            written = epoch(datetime.fromisoformat(raw[1]))
        except ValueError:
            written = None
    alive, start = proc_info(pid)
    if not alive:
        return False
    if start is not None and written is not None and start > written + PID_SLACK_SEC:
        return False  # 同じ番号の別のプロセス
    return True


def _n1(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    logs = root / "logs"
    m = mem.setdefault("n1", {})
    up = launcher_up(logs / "live_launcher.pid")
    if up is None:
        return []
    if up:
        m["miss"] = 0
        m.pop("since", None)
    else:
        m["miss"] = int(m.get("miss", 0)) + 1
    bad = m["miss"] >= 2  # 2 回続けて見たら
    if bad:
        m.setdefault("since", iso(now))
    by_user = (logs / "live_launcher.stop").exists()
    text = ("自動運用は止めの印で止まっています(意図して止めたなら、そのままで構いません)。" if by_user else
            "自動運用が止まっています(プロセスが見当たりません)。\n"
            "止まっている間は予想と札の更新・サイトの作り直しが動かず、開催日は中央のオッズの記録も止まることがあります。\n"
            "毎時のタスクで起き直すのを待つか、起動し直してください。")
    ev = [Event("N1", "launcher", bad, "info" if by_user else "critical", text,
                "自動運用が動いています(直りました)。止まっていた間の更新・記録は後から埋まりません。", every=REPEAT_SEC)]
    today = now.date()
    since = parse_t(m.get("since"))
    night = datetime.combine(today - timedelta(days=1), dtime(23, 30))  # 静かな時間に止まった分は state が 06:30 に送り直す
    if (bad and race_day(today, cfg) and dtime(6, 30) <= now.time() < dtime(9, 0) and since is not None and since < night
            and m.get("reminded") != today.isoformat()):
        m["reminded"] = today.isoformat()
        ev.append(Event("N1", f"0630:{today.isoformat()}", None, "critical",
                        "今日は中央の開催日ですが、自動運用が止まったままです。起動し直してください。"))
    return ev


# ---- N2・N3 全体の停止・地方の通信の不調(印のファイルの有無だけ)----------------------------------
def _n2_n3(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    logs = root / "logs"
    return [
        Event("N2", "blocked", (logs / "live_launcher.blocked").exists(), "critical",
              "自動運用の全体が止まっています(Bot 対策・取得の停止の印)。\n"
              "印を消すまで、予想・記録・サイトの作り直しが全部止まったままです。\n"
              "原因を確かめてから印を消し、起動し直してください。",
              "自動運用の全体の停止の印が消えました。", every=REPEAT_SEC),
        Event("N3", "nar_net", (logs / "live_launcher.nar_net").exists(), "warning",
              "地方の取得が 2 開催日続けて通信の不調です(アクセスの制限かもしれません)。\n地方のページが開けるか確かめてから印を消してください。",
              "地方の通信の不調の印が消えました。"),
    ]


# ---- N4〜N7 launcher の警告 -----------------------------------------------------------------------
_TIME = re.compile(r"^\d{1,2}:\d{2}\s+")
_JRA_DAY_STOP = re.compile(r"^jra_\w+ をその日は止めた")
SKIP_HEADS = (  # 別の条件が印のファイル・日の状態から見るので、警告からは数えない
    "全体を止めている",  # N2
    "残っている lock: odds_capture.lock",  # N13(lock を直に見る。launcher の警告は片づけた後も 1 時間ほど残る)
    "地方の取得が 2 開催日続けて通信の不調",  # N3
    "ほかの処理: 自動購入が止めの印",  # P1(bets.py)
    "ほかの処理: ディスクの空き",  # N8
    "調教の取得が stopped",  # N9
    "記録の書き込みに失敗したレース",  # N5(record_errors の日のファイル)
)
COND_HEADS = (("固定が合わない", "N4"), ("影の記録が 0 件", "N5"), ("次の T3 の朝の予想が止まる未コミットの変更", "N6"),
              ("T3(odds_capture)が終了コード", "N7"))
WARN_NAMES = {"N4": "固定のハッシュの不一致", "N5": "発走前の記録の欠け", "N6": "朝の中央の予想を止める未コミットの変更",
              "N7": "中央のオッズの記録の失敗"}
WARN_ADD = {"N4": "固定を確かめてください。", "N6": "コミットか片づけをしてください。"}
# launcher の警告から見る条件の重さ(11/05 の表)。N6 は翌朝が開催日かで critical・warning を毎回決め直す
WARN_LEVELS = {"N4": "warning", "N5": "critical", "N6": "warning", "N7": "critical"}
# phase212 の設定(ユーザーが切り替える物)。launcher は config/ の下を全部「未コミット」と警告するが、朝の予想
# (oddscap の blocking_changes)はこれらでは止まらない。これだけの警告は N6 にしない
OWN_CONFIGS = frozenset({"config/notify.json", "config/notify_schedule.json", "config/nar_bet.json",
                         "config/spat4_selectors.json"})
N6_LIST_MAX = 10  # launcher が警告に並べるパスの数(これだけ並んでいれば、ほかにもあるかもしれない)


def n6_paths(w: str) -> list[str] | None:
    """N6 の警告に並んだパス(「…未コミットの変更: a, b(コミットか片づけを)」)。読み取れなければ None。"""
    t = _TIME.sub("", str(w).strip())
    head = next(h for h, c in COND_HEADS if c == "N6")
    if not t.startswith(head):
        return None
    rest = t[len(head):].lstrip(":: ")
    rest = rest.rsplit("(", 1)[0] if rest.endswith(")") else rest
    paths = [p.strip() for p in rest.split(",") if p.strip()]
    return paths or None


def _short(paths) -> list[str]:
    """パスは state に残さない(短いハッシュだけ)。"""
    return sorted(hashlib.sha1(p.encode("utf-8")).hexdigest()[:10] for p in paths)


def warn_cond(w: str) -> str | None:
    """警告 → 条件(N4〜N7・W=表にある他の警告・other=表に無い警告)。別の条件が見る物は None。"""
    t = _TIME.sub("", str(w).strip())
    if t.startswith(SKIP_HEADS) or _JRA_DAY_STOP.match(t):
        return None
    for h, c in COND_HEADS:
        if t.startswith(h):
            return c
    return "W" if texts.plain(w) is not None else "other"


def _launcher_warnings(root: Path, now: datetime) -> list[str] | None:
    """status と今日の日の状態の warnings。どちらかが読めなければ None(消えたと取り違えないよう、この回は見ない)。"""
    logs = root / "logs"
    out = []
    for p in (logs / "live_launcher_status.json", logs / "live_launcher" / f"state_{now.date().isoformat()}.json"):
        d = read_json(p, default={}, broken=None)
        if not isinstance(d, dict):
            return None
        out += [w for w in (d.get("warnings") or []) if isinstance(w, str)]
    return out


def _n_warn(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    ws = _launcher_warnings(root, now)
    if ws is None:
        return []
    m = mem.setdefault("warn", {})
    night = now.hour >= 18 or now.hour < 7  # N6 は 18:00〜06:59 だけ
    cur: dict[str, dict] = {}
    others = 0
    more = []
    for w in ws:
        c = warn_cond(w)
        if c is None:
            continue
        if c == "other":
            others += 1
            continue
        tgt = texts.head(w)
        if tgt in cur:
            continue
        paths = None
        if c == "N6":
            paths = n6_paths(w)
            if paths is not None and len(paths) < N6_LIST_MAX and set(paths) <= OWN_CONFIGS:
                continue  # phase212 の設定だけ: 朝の予想は止まらない(launcher の警告の誤り)
        if c == "N6" and not night:
            if tgt in m:
                cur[tgt] = m[tgt]  # 窓の外は前の状態のまま
            continue
        if c == "W":
            cur[tgt] = {"cond": "W", "level": "info", "text": texts.plain(w), "recover": None}
            continue
        level = WARN_LEVELS[c]
        if c == "N6":
            nxt = now.date() + timedelta(days=1) if now.hour >= 18 else now.date()
            level = "critical" if race_day(nxt, cfg) else "warning"  # 金・土の夜と追加の開催日の前夜は critical
        text = (texts.plain(w) or WARN_NAMES[c]) + WARN_ADD.get(c, "")
        cur[tgt] = {"cond": c, "level": level, "text": text, "recover": f"直りました: {WARN_NAMES[c]}の警告が消えました。"}
        if c == "N6" and paths is not None:
            short = _short(set(paths) - OWN_CONFIGS)
            cur[tgt]["paths"] = short
            old = (m.get(tgt) or {}).get("paths")
            if isinstance(old, list) and set(short) - set(old):  # 止める変更が増えた: もう 1 回
                more.append(Event("N6", f"{tgt}:more:{_short([','.join(short)])[0]}", None, level,
                                  "未コミットの変更が増えました。次の中央の朝の予想が止まります。" + WARN_ADD["N6"]))
    if others:
        cur["other"] = {"cond": "W", "level": "debug", "recover": None,  # 記録にだけ残す(送らない)
                        "text": f"そのほかの警告が {others} 件あります(文は送りません。自動運用の状態のページで確かめてください)。"}
    ev = more
    for tgt, e in cur.items():
        prev = m.get(tgt)
        # 最初に見たときの文を保ち、重さはその回の値(N6 は翌朝が開催日かで毎回決め直す。上がった 1 回は state が足す)
        e = {**(prev or e), "level": e["level"], "gone": None}
        if "paths" in cur[tgt]:
            e["paths"] = sorted(set(cur[tgt]["paths"]) | set((prev or {}).get("paths") or []))
        m[tgt] = e
        ev.append(Event(e["cond"], tgt, True, e["level"], e["text"], e["recover"]))
    for tgt in [t for t in m if t not in cur]:
        e = m[tgt]
        gone = parse_t(e.get("gone")) or now
        e["gone"] = iso(gone)
        if gone.time() < dtime(2, 0) and now < datetime.combine(gone.date(), dtime(2, 0)):
            ev.append(Event(e["cond"], tgt, True, e["level"], e["text"], e["recover"]))  # 日付の替わりで消えただけかもしれない
            continue
        rec = None if gone.time() < dtime(2, 0) else e["recover"]  # 0:00〜2:00 に消えた物は直ったとしない(黙って戻す)
        ev.append(Event(e["cond"], tgt, False, e["level"], e["text"], rec))
        del m[tgt]
    return ev


# ---- N5 記録の書き込みの失敗(logs/record_errors_<日>.json)----------------------------------------
def _n5_file(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    d = read_json(root / "logs" / f"record_errors_{now.date().isoformat()}.json", default={}, broken=None)
    if not isinstance(d, dict):
        return []
    n = sum(v["n"] for v in d.values() if isinstance(v, dict) and isinstance(v.get("n"), int) and not isinstance(v["n"], bool))
    return [_day_event(mem, "N5", "record_errors", now.date(), n > 0, "critical",
                       f"発走前の記録の書き込みに失敗したレースが今日 {n} レースあります。記録は後から作れません。",
                       "直りました: 発走前の記録の書き込みの失敗が消えました。")]


# ---- N7 中央の開催日の取得の失敗(日の状態の day_stopped・odds_capture の止めの印)------------------
def _n7(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    today = now.date()
    logs = root / "logs"
    ev = []
    st = read_json(logs / "live_launcher" / f"state_{today.isoformat()}.json", default={}, broken=None)
    if isinstance(st, dict):
        jra = st.get("jra_races")
        stopped = [str(x) for x in (st.get("day_stopped") or []) if str(x).startswith("jra_")]
        known = isinstance(jra, int) and not isinstance(jra, bool)
        raceday = (known and jra > 0) or (not known and race_day(today, cfg))
        names = "・".join(dict.fromkeys(texts.JOBS.get(x, "中央の処理") for x in stopped))
        ev.append(_day_event(mem, "N7", "day_stop", today, bool(stopped), "critical" if raceday else "info",
                             f"{names}を今日は止めました(続けての失敗)。\n中央の予想と記録が今日は出ないかもしれません。",
                             "直りました: 中央の処理の止めが外れました。"))
    stop = (logs / f"odds_capture_stop_{today:%Y%m%d}.json").exists()
    ev.append(_day_event(mem, "N7", "odds_stop", today, stop, "critical",
                         "中央のオッズの記録が、続けての失敗の印で今日は止まりました。\n"
                         "今日の残りのレースの 10 分前のオッズは記録されません(後から取れません)。",
                         "直りました: 中央のオッズの記録の止めの印が消えました。"))
    return ev


# ---- N8 ディスクの空き ----------------------------------------------------------------------------
def _gb(x) -> str:
    return f"{x:.0f}" if isinstance(x, (int, float)) else "?"


def _n8(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    g = cfg.get("disk_gb") if isinstance(cfg.get("disk_gb"), dict) else DISK_DEFAULT
    every = float((cfg.get("intervals_sec") or {}).get("disk", 1800))
    m = mem.setdefault("disk", {})
    last = parse_t(m.get("at"))
    drives = [k for k in ("C", "D") if isinstance(g.get(k), dict)]
    if last is None or now < last or (now - last).total_seconds() >= every:
        m["at"] = iso(now)
        m["free"] = {k: disk_free_gb(k) for k in drives}
    free_all = m.get("free") or {}
    rec = float(g.get("recover", 2))
    stages = m.setdefault("bad", {})
    ev = []
    for drive in drives:
        free = free_all.get(drive)
        if drive == "D":
            ev.append(Event("N8", "D:missing", free is None, "warning",
                            "外付けの D ドライブが見えません(パドック映像の置き場)。つながっているか確かめてください。",
                            "D ドライブが見えるようになりました。"))
        top = None  # 今の段(重い方が先)。段が上がったときの 1 回は state が足す
        for stage in ("critical", "warning", "info"):
            th = g[drive].get(stage)
            if not isinstance(th, (int, float)) or isinstance(th, bool):
                continue
            k = f"{drive}:{stage}"
            prev = bool(stages.get(k))
            if free is None:
                bad = prev
            elif free < th:
                bad = True
            elif free >= th + rec:  # 閾値 + 2GB に戻ったら解除(行ったり来たりで何度も送らない)
                bad = False
            else:
                bad = prev
            stages[k] = bad
            if bad and top is None:
                top = (stage, th)
        level, th = top or ("info", None)
        ev.append(Event("N8", drive, top is not None, level,
                        f"{drive} ドライブの空きが {_gb(free)}GB です({th}GB を切りました)。",
                        f"{drive} ドライブの空きが {_gb(free)}GB に戻りました。"))
    return ev


# ---- N9 調教の取得 -------------------------------------------------------------------------------
def _n9(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    d = root / "data" / "raw" / "jravan" / "daily"
    m = mem.setdefault("n9", {})
    ev = []
    s = read_json(d / "status.json", default={}, broken=None)
    if isinstance(s, dict):
        state = s.get("state")
        ev.append(Event("N9", "stopped", state == "stopped", "info",
                        "調教の取得が止まっています(止めの規則による。再開はユーザーの判断です)。",
                        "調教の取得が止めの状態から戻りました。"))
        st = read_json(root / "logs" / "live_launcher_status.json", default=None, broken=None)
        if isinstance(st, dict):
            job = (st.get("jobs") or {}).get("調教の取得") or {}
            gone = state == "running" and "プロセスが見当たらない" in str(job.get("last_result") or "")
            m["gone"] = int(m.get("gone", 0)) + 1 if gone else 0
            ev.append(Event("N9", "no_process", m["gone"] >= 2, "warning",
                            "調教の取得が動いているはずなのに、プロセスが見当たりません。",
                            "調教の取得のプロセスが見えるようになりました。"))
    rows, _ = read_new(d / "fetch_log.jsonl", mem.setdefault("pos", {}), "fetch_log", tail=TAIL)
    for r in rows:
        if r.get("type") == "end":
            summ = r.get("summary") if isinstance(r.get("summary"), dict) else {}
            m["last_bad"] = bool(r.get("stuck") is True or summ.get("exception"))
    if "last_bad" in m:
        ev.append(Event("N9", "last_run", m["last_bad"], "info",
                        "調教の取得の最後の回が途中で止まりました(応答待ちの打ち切りか例外)。",
                        "調教の取得の次の回は普通に終わりました。"))
    return ev


# ---- N10 パドック映像の夜の取得 -------------------------------------------------------------------
PADDOCK_REASONS = (("STOP がある", "止めの印"), ("ログイン", "ログインが切れたか、確かめられなかった"),
                   ("外付け", "外付けの HDD が見えない"), ("空き", "ディスクの空きが足りない"), ("確約", "メモリの残りが足りない"),
                   ("lock", "前の取得の印が残っている"), ("動画でない応答", "動画でない応答が返った"),
                   ("続けて失敗", "通信が続けて失敗した"))


def paddock_reason(stopped) -> str | None:
    """runs.jsonl の stopped → 普通の言葉。決まった終わり方(上限・時間帯)と止まっていない回は None。文は流さない。"""
    if not stopped:
        return None
    s = str(stopped)
    if s.startswith(("上限", "時間帯")):
        return None
    for k, v in PADDOCK_REASONS:
        if k in s:
            return v
    return "そのほかの理由"


def _n10(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    d = root / "data" / "paddock"  # cred.bin・session.bin は開かない
    ev = []
    rows, _ = read_new(d / "runs.jsonl", mem.setdefault("pos", {}), "paddock_runs", tail=TAIL)
    for r in rows:
        why = paddock_reason(r.get("stopped"))
        ended = parse_t(r.get("ended"))
        if why is None or (ended is not None and now - ended > timedelta(hours=24)):
            continue
        clips = r.get("clips")
        n = f"この回に取れたのは {clips} 本です。" if isinstance(clips, int) and not isinstance(clips, bool) else ""
        ev.append(Event("N10", f"run:{str(r.get('started'))[:19]}", None, "info",
                        f"パドック映像の夜の取得が途中で止まりました(理由: {why})。{n}"))
    f = d / "autologin_failed.json"
    level = "warning" if dtime(21, 30) <= now.time() < dtime(23, 30) else "info"  # 夜の取得の始まりの 2 時間は warning
    text = ("パドック映像の自動ログインに失敗した印があります。印がある間は自動ログインを試しません。\n"
            "ID とパスワードを登録し直すと印が消えます。")
    recover = "パドック映像の自動ログインの失敗の印が消えました。"
    if f.exists():
        obj = read_json(f, default={}, broken={})
        obj = obj if isinstance(obj, dict) else {}
        at = parse_t(obj.get("at"))
        trying = (str(obj.get("reason") or "").startswith("試行の途中") and at is not None
                  and timedelta(0) <= now - at < timedelta(minutes=15))  # 試している途中の印は 15 分待つ
        if not trying:
            ev.append(Event("N10", "autologin", True, level, text, recover))
    else:
        ev.append(Event("N10", "autologin", False, level, text, recover))
    ev.append(Event("N10", "stop", (d / "STOP").exists(), "info", "パドック映像の取得の止めの印があります(取得は止まっています)。",
                    "パドック映像の取得の止めの印が消えました。"))
    return ev


# ---- N11 通知そのものの故障 -----------------------------------------------------------------------
def _outbox_oldest(p: Path) -> tuple[datetime | None, int] | None:
    """待ち行列の一番古い行の時刻と件数。読めなければ None(送り手が置き換えで書くので丸ごと読む)。"""
    try:
        raw = read_small(p, MAX_READ)
    except FileNotFoundError:
        return None, 0
    except OSError:
        return None
    ts = []
    for ln in raw.split(b"\n"):
        try:
            r = json.loads(ln.decode("utf-8"))
        except ValueError:
            continue
        t = parse_t(r.get("created")) if isinstance(r, dict) else None
        if t is not None:
            ts.append(t)
    return (min(ts) if ts else None), len(ts)


def _n11(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    d = root / "logs" / "notify"
    ev = []
    broken = read_json(d / "broken.json", default={}, broken=None)
    if isinstance(broken, dict):
        for s, name in SENDERS.items():
            ev.append(Event("N11", f"broken:{s}", s in broken, "warning",
                            f"通知の送り先({name})が使えなくなりました(送り先が消されたか、認証が切れた)。送り先を登録し直してください。",
                            f"通知の送り先({name})が使えるようになりました。"))
    ob = _outbox_oldest(d / "outbox.jsonl")
    if ob is not None:
        oldest, n = ob
        ev.append(Event("N11", "outbox", oldest is not None and now - oldest > timedelta(hours=1), "warning",
                        f"通知の送り直しの待ちが 1 時間を超えています({n} 件)。通信か送り先を確かめてください。",
                        "通知の送り直しの待ちが片づきました。"))
    streak = mem.setdefault("n11", {}).setdefault("streak", {})
    rows, _ = read_new(d / f"sent_{now:%Y%m%d}.jsonl", mem.setdefault("pos", {}), "sent")
    for r in rows:
        s, res = r.get("sender"), r.get("result")
        if s not in SENDERS:
            continue
        if res == "ok":
            streak[s] = 0
        elif res in ("fail", "outbox"):  # 壊れた印(broken)の回は broken:<送り先> が知らせるので数えない
            streak[s] = int(streak.get(s, 0)) + 1
    for s, name in SENDERS.items():
        ev.append(Event("N11", f"fail:{s}", int(streak.get(s, 0)) >= 3, "warning",
                        f"通知を {name} へ 3 回続けて送れませんでした。通信か送り先を確かめてください。",
                        f"通知を {name} へ送れるようになりました。"))
    return ev


# ---- N12 夜の点検(phase249。scripts/night_check.py が毎晩 21:00 に書く latest.json)--------------------
NIGHT_STALE_HOURS = 50  # 毎晩 1 回。2 晩続けて結果が無ければ動いていない


def test_name(nodeid: str) -> str:
    """tests/test_x.py::test_y → test_x の test_y(朝のまとめは 1 行目しか載らないので短く。11/23)。"""
    path, _, fn = nodeid.partition("::")
    stem = path.rsplit("/", 1)[-1].removesuffix(".py")
    return f"{stem} の {fn}" if fn else stem


def _n12(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    d = read_json(root / "logs" / "night_check" / "latest.json", default=None, broken=None)
    if not isinstance(d, dict):
        return []
    at = parse_t(d.get("at"))
    ev = []
    if at is not None:
        ev.append(Event("N12", "stale", now - at > timedelta(hours=NIGHT_STALE_HOURS), "info",
                        "夜の点検(テストと固定のハッシュ)が 2 晩続けて動いていません。",
                        "夜の点検がまた動きました。"))
    ok = d.get("ok")
    if not isinstance(ok, bool):
        return ev
    t = d.get("tests") if isinstance(d.get("tests"), dict) else {}
    p = d.get("pin") if isinstance(d.get("pin"), dict) else {}
    lines = []
    n = sum(v for v in (t.get("failed"), t.get("errors")) if isinstance(v, int) and not isinstance(v, bool))
    if t.get("timeout"):
        lines.append("全体のテストが 30 分で終わりませんでした。")
    elif n:
        names = [test_name(x) for x in (t.get("names") or []) if isinstance(x, str)][:3]
        more = f" ほか {len(t['names']) - 3} 件" if len(t.get("names") or []) > 3 else ""
        lines.append(f"全体のテストが {n} 件落ちました" + (f": {'・'.join(names)}{more}" if names else "。"))
    elif t.get("rc") not in (0, None):
        lines.append("全体のテストが最後まで動きませんでした。")
    if p.get("rc") != 0:
        lines.append("固定のハッシュが合っていません(予想が止まることがあります)。")
    if not ok and not lines:
        lines.append("夜の点検で問題が見つかりました。")
    tomorrow = (at or now).date() + timedelta(days=1)
    raceday = race_day(tomorrow, cfg)
    if raceday:
        lines.append("明日は中央の開催日です。自動の処理の前に直してください。")
    ev.append(Event("N12", "result", not ok, "critical" if raceday else "warning", "\n".join(lines[:4]),
                    "直りました: 夜の点検のテストと固定のハッシュが通りました。"))
    return ev


# ---- N13 中央のオッズの記録が途中で止まった(phase280 C。logs/odds_capture.lock を直に見る。消さない)--------
def next_race_day(d: date, cfg: dict) -> date:
    """d の翌日から見て最初の中央の開催日(race_day の近似)。"""
    for i in range(1, 15):
        x = d + timedelta(days=i)
        if race_day(x, cfg):
            return x
    return d + timedelta(days=1)


def odds_lock_dead(p: Path) -> tuple[bool, datetime | None] | None:
    """(lock の持ち主が終わっているか, lock の起動の時刻)。lock が無ければ (False, None)。
    読めない・形が違う・ほかの PC の lock は None(この回は見ない)。"""
    try:
        d = json.loads(read_small(p, 4096).decode("utf-8", "replace"))
    except FileNotFoundError:
        return False, None
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    host = str(d.get("host") or "")
    me = os.environ.get("COMPUTERNAME") or ""
    if host and me and host.lower() != me.lower():
        return None
    started = parse_t(d.get("started"))
    alive, start = proc_info(d.get("pid"))
    if alive and (start is None or started is None or start <= epoch(started) + PID_SLACK_SEC):
        return False, started
    return True, started  # 終わっている・同じ番号の別のプロセス


def _n13(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    r = odds_lock_dead(root / "logs" / ODDS_LOCK)
    if r is None:
        return []
    dead, started = r
    m = mem.setdefault("n13", {})
    m["miss"] = int(m.get("miss", 0)) + 1 if dead else 0
    bad = m["miss"] >= 2  # 2 回続けて見たら(N1 と同じ)
    today = now.date()
    nxt = today if race_day(today, cfg) and now.time() < T3_START else next_race_day(today, cfg)
    nd = f"{nxt.month}月{nxt.day}日"  # 「/」は通知に載せない(パスと見分けない決まり)
    if started is not None and started.date() == today and race_day(today, cfg):
        text = ("中央の発走 10 分前のオッズの記録が途中で止まりました。\n"
                "今日の残りのレースは記録されません(自動では起動し直しません)。\n"
                f"残った起動の印(lock)を消さないと、次の開催日({nd})の記録も始まりません。確かめてから消してください。")
    else:
        text = ("中央のオッズの記録の起動の印(lock)が残っています。\n"
                f"このままだと次の開催日({nd})の記録が始まりません。確かめてから消してください。")
    level = "critical" if race_day(today, cfg) or race_day(today + timedelta(days=1), cfg) else "warning"
    return [Event("N13", "odds_lock", bad, level, text, "直りました: 中央のオッズの記録の起動の印が片づきました。",
                  every=REPEAT_SEC)]


CHECKS = (_n1, _n2_n3, _n_warn, _n5_file, _n7, _n8, _n9, _n10, _n11, _n12, _n13)


def check(root: Path, now: datetime, cfg: dict, mem: dict) -> list[Event]:
    """運用の条件を全部見る。1 つの条件の失敗で他を止めない(失敗は mem["errors"] に型の名前だけ)。"""
    root, now = Path(root), naive(now)
    cfg = cfg if isinstance(cfg, dict) else {}
    out: list[Event] = []
    errs = {}
    for fn in CHECKS:
        try:
            out += fn(root, now, cfg, mem)
        except Exception as e:  # noqa: BLE001 見張りを落とさない
            errs[fn.__name__.strip("_")] = type(e).__name__
    if errs:
        mem["errors"] = errs
    else:
        mem.pop("errors", None)
    return out
