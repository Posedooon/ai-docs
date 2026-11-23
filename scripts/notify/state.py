"""phase212 通知の状態と重さ(設計 reports/phase212_notify_bet_design.md 3 章)。

apply(events, st, now, cfg) が、条件のモジュール(ops・bets・schedule)の Event を送る Message に直す。
- 状態の条件(bad=True/False): 正常→異常で 1 回、異常が続く間は送らない、段が上がったら 1 回足す
  (その異常の間の一番上の段より上がったときだけ)。異常→正常で recover_text を 1 回(無ければ黙って消す)。
- 1 回きりの出来事(bad=None): 鍵(cond|target)で 1 回。
- 重さは 4 段階(11/05 ユーザーの決め): critical=今すぐ手を動かす(急ぎ・音あり・夜も鳴る)、warning=今日中に見る
  (急ぎ・音あり、夜は音なしで送り明けにもう 1 回)、info=知っておけばよい(朝・夜のまとめに 1 行)、debug=記録にだけ残す
  (送らない。state.json の debug に最近の分)。古い名前 urgent・normal・digest は読み替える(send.OLD_LEVELS)。
- 静かな時間(既定 23:30〜06:30): night_sound の critical(購入)は音ありですぐ。ほかの critical は音なしですぐ送り、
  明けに続いていれば音ありでもう 1 回。warning はまとめへ。
- 音ありは 1 日 12 通(critical は数えない)。超えた分はまとめに回し、まとめに件数を書く。
- 10 分に 5 件を超えたら 1 通に束ねる。束ねた後の同じ 10 分の warning は次の束まで待たせる(critical は待たせない)。
- 時間で意味の消える warning(TIMELY: M1 の手買いの締切 10 分前)は、音の上限と束ねの待ちの外(数えるが止めない)。
- 直った知らせは info(critical が直った分だけ warning)。
- まとめの重さは積み上げ、期日のモジュールの S1(朝)・S2(夜)で 1 通にする(朝は知らせが無くても送る)。
状態は logs/notify/state.json(このモジュールだけが書く。置き換えで書く)。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from notify.send import Message, fix_types, level_of  # noqa: E402

JST = timezone(timedelta(hours=9))
RANK = {"debug": 0, "info": 1, "warning": 2, "critical": 3}
DEBUG_KEEP = 50  # state.json に残す debug の行数
TIMELY = frozenset({"M1"})  # 時間で意味の消える知らせの条件(音の上限・束ねの待ちの外)
DIGESTS = {"S1": "朝", "S2": "夜"}  # 期日のモジュールが出す、まとめを送る合図
WEEK = "月火水木金土日"
DEFAULTS = {
    "quiet": ["23:30", "06:30"],
    "sound_cap_per_day": 12,
    "bundle": {"window_min": 10, "max": 5},
    "digest_times": ["07:30", "22:30"],
    "line": {"morning_digest": True},
    "intervals_sec": {"watch": 30, "ops": 300, "bets": 30, "schedule": 60},
    # まとめに並べる行数・積んでおく上限・1 回きりの鍵を覚える日数・見なくなった条件を忘れる日数・束に並べる行数
    "state": {"digest_items": 10, "digest_keep": 100, "once_keep_days": 45, "stale_days": 7, "bundle_items": 8},
}


@dataclass
class Event:
    cond: str
    target: str
    bad: bool | None  # True/False は状態の条件、None は 1 回きりの出来事
    level: str  # "critical"・"warning"・"info"・"debug"
    text: str
    recover_text: str | None = None
    night_sound: bool = False  # 静かな時間でも音ありですぐ(購入の critical)
    every: int | None = None  # 秒。critical のまま続く間、この間隔で送り直す(phase280 B。静かな時間は送らない)

    @property
    def key(self) -> str:
        return f"{self.cond}|{self.target}"


# ---- 小物 ---------------------------------------------------------------------------------------
def complete(cfg: dict | None) -> dict:
    """設定の足りない鍵・型の違う値を既定で埋める(元は変えない)。"""
    out = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    for k, v in DEFAULTS.items():
        cur = out.get(k)
        if isinstance(v, dict):
            out[k] = {**copy.deepcopy(v), **cur} if isinstance(cur, dict) else copy.deepcopy(v)
        elif k not in out:
            out[k] = copy.deepcopy(v)
    return fix_types(DEFAULTS, out)


def naive(now: datetime | None = None) -> datetime:
    """JST の naive な時刻にそろえる。"""
    now = now or datetime.now(JST)
    return now.astimezone(JST).replace(tzinfo=None) if now.tzinfo else now


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def parse(s) -> datetime | None:
    try:
        return naive(datetime.fromisoformat(str(s)))
    except (TypeError, ValueError):
        return None


def hm(s, default: str) -> dtime:
    for v in (s, default):
        try:
            h, m = str(v).split(":")
            return dtime(int(h), int(m))
        except (TypeError, ValueError):
            continue
    return dtime(0, 0)


def in_quiet(now: datetime, cfg: dict) -> bool:
    q = cfg.get("quiet")
    q = q if isinstance(q, list) and len(q) == 2 else DEFAULTS["quiet"]
    a, b = hm(q[0], DEFAULTS["quiet"][0]), hm(q[1], DEFAULTS["quiet"][1])
    t = now.time()
    if a == b:
        return False
    return (t >= a or t < b) if a > b else (a <= t < b)


def digest_times(cfg: dict) -> tuple[dtime, dtime]:
    """(朝, 夜)のまとめの時刻。digest_times の最初と最後。"""
    d = cfg.get("digest_times")
    d = d if isinstance(d, list) and d else DEFAULTS["digest_times"]
    return hm(d[0], DEFAULTS["digest_times"][0]), hm(d[-1], DEFAULTS["digest_times"][-1])


def first_line(text: str, n: int = 100) -> str:
    t = (text or "").strip().split("\n", 1)[0].strip()
    return t if len(t) <= n else t[: n - 1] + "…"


# ---- 状態のファイル --------------------------------------------------------------------------------
def fresh() -> dict:
    return {"v": 1, "day": None, "sound": 0, "overflow": 0, "conds": {}, "once": {}, "recent": [],
            "last_bundle": None, "bundle": [], "digest": [], "digest_dropped": 0, "remind": [], "debug": [],
            "mem": {}, "last_run": {}, "errors": {}}


def _norm(st) -> dict:
    """読んだ状態の形をそろえる(欠け・型の違いは既定に戻す)。"""
    out = fresh()
    if not isinstance(st, dict):
        return out
    for k, v in out.items():
        if k not in st:
            continue
        x = st[k]
        if v is None:
            out[k] = x if isinstance(x, str) else None
        elif isinstance(v, bool) or isinstance(x, bool):
            continue
        elif isinstance(x, type(v)):
            out[k] = x
    out["conds"] = {k: c for k, c in out["conds"].items() if isinstance(c, dict)}
    for c in out["conds"].values():  # 古い名前(urgent・normal・digest)は読み替える
        for f in ("level", "top"):
            if f in c:
                c[f] = level_of(c[f])
    for k in ("bundle", "digest", "remind", "debug"):
        out[k] = [x for x in out[k] if isinstance(x, dict) and isinstance(x.get("text"), str)]
    out["bundle"] = [_item("critical" if level_of(x.get("level")) == "critical" else "warning", x["text"],
                           str(x.get("key", "")), bool(x.get("night"))) for x in out["bundle"]]
    return out


def state_path(root: Path = ROOT) -> Path:
    return root / "logs" / "notify" / "state.json"


def load_state(root: Path = ROOT) -> dict:
    """状態を読む。無い・壊れていれば空から。"""
    try:
        return _norm(json.loads(state_path(root).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return fresh()


def save_state(root: Path, st: dict) -> None:
    """logs/notify/state.json だけを置き換えで書く。"""
    p = state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, default=str), encoding="utf-8")
    for i in range(3):  # 読み手が開いている間は Windows で置き換えが失敗することがある
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if i == 2:
                raise
            time.sleep(0.1)


# ---- 重さの振り分け --------------------------------------------------------------------------------
def _item(level: str, text: str, key: str, night: bool = False) -> dict:
    return {"level": level, "text": text, "key": key, "night": bool(night), "silent": False}


def _roll(st: dict, now: datetime, s: dict) -> None:
    """日のまたぎの数え直しと、古い記録の掃除。"""
    today = now.date().isoformat()
    if st["day"] != today:
        st["day"], st["sound"] = today, 0
    k = s["state"]
    cut = now - timedelta(days=float(k["once_keep_days"]))
    st["once"] = {key: v for key, v in st["once"].items() if (parse(v) or now) > cut}
    stale = now - timedelta(days=float(k["stale_days"]))
    for key in [key for key, c in st["conds"].items() if (parse(c.get("seen")) or now) < stale]:
        del st["conds"][key]  # 長く見なくなった条件は黙って忘れる(対象が変わった・モジュールが外れた)
    st["remind"] = [r for r in st["remind"] if r.get("key") in st["conds"]]


def _to_digest(st: dict, item: dict, now: datetime, s: dict, over: bool = False) -> None:
    key = str(item["key"])
    if key.endswith("|ok"):  # 点いた知らせがまだまとめに載る前に消えたら、両方とも載せない(11/23「止めの印があります・消えました」)
        base = key[: -len("|ok")]
        kept = [x for x in st["digest"] if x.get("key") != base]
        if len(kept) != len(st["digest"]):
            st["digest"] = kept
            return
    st["digest"].append({"at": iso(now), "key": item["key"], "text": first_line(item["text"])})
    if over:
        st["overflow"] += 1
    keep = int(s["state"]["digest_keep"])
    while len(st["digest"]) > keep:
        st["digest"].pop(0)
        st["digest_dropped"] += 1


def _to_debug(st: dict, item: dict, now: datetime) -> None:
    """debug は送らない。state.json に最近の分だけ残す(dry の表示で見える)。"""
    st["debug"].append({"at": iso(now), "key": item["key"], "text": first_line(item["text"])})
    while len(st["debug"]) > DEBUG_KEEP:
        st["debug"].pop(0)


def recover_level(top: str) -> str:
    """直った知らせの重さ: critical が直った分だけ warning、ほかは info(debug の条件は debug)。"""
    return "warning" if top == "critical" else "debug" if top == "debug" else "info"


def _repeat(ev: Event, level: str, c: dict, st: dict, now: datetime, quiet: bool) -> list[dict]:
    """critical のまま続く条件を every 秒ごとに送り直す(phase280 B)。静かな時間は送らず、明けの 1 回(_remind)が
    待っている間はそれに任せる。送り直しは LINE に送らない(月の通数の上限があるので、最初の 1 回だけ)。"""
    if not ev.every or level != "critical" or quiet:
        return []
    if any(r.get("key") == ev.key for r in st["remind"]):
        c["sent"] = iso(now)  # 明けの 1 回がこの回に出る
        return []
    last = parse(c.get("sent")) or parse(c.get("since")) or now
    if now - last < timedelta(seconds=float(ev.every)):
        return []
    c["sent"] = iso(now)
    since = parse(c.get("since"))
    head = f"まだ続いています({since:%H:%M} から): " if since is not None else "まだ続いています: "
    item = _item(level, head + (ev.text or ""), ev.key, ev.night_sound)
    item["to_line"] = False
    return [item]


def _transition(ev: Event, level: str, st: dict, now: datetime, quiet: bool = False) -> list[dict]:
    """状態を進め、送る候補を返す(重さはまだ見ない)。"""
    key = ev.key
    if ev.bad is None:
        if key in st["once"]:
            return []
        st["once"][key] = iso(now)
        return [_item(level, ev.text, key, ev.night_sound)]
    c = st["conds"].get(key)
    if ev.bad:
        if c is None:
            st["conds"][key] = {"level": level, "top": level, "since": iso(now), "seen": iso(now),
                                "sent": iso(now), "text": first_line(ev.text)}
            return [_item(level, ev.text, key, ev.night_sound)]
        top = c.get("top") if c.get("top") in RANK else "info"
        c.update(level=level, seen=iso(now), text=first_line(ev.text))
        if RANK[level] > RANK[top]:  # 段が上がった(この異常の間で初めての段)
            c["top"] = level
            c["sent"] = iso(now)
            return [_item(level, ev.text, key, ev.night_sound)]
        return _repeat(ev, level, c, st, now, quiet)
    if c is None:
        return []
    del st["conds"][key]
    st["remind"] = [r for r in st["remind"] if r.get("key") != key]
    if not ev.recover_text:
        return []
    top = c.get("top") if c.get("top") in RANK else "warning"
    return [_item(recover_level(top), ev.recover_text, key + "|ok")]


def _route(item: dict, st: dict, now: datetime, quiet: bool, s: dict, urgent: list, normal: list) -> None:
    lv = item["level"]
    if lv == "debug":
        _to_debug(st, item, now)
    elif lv == "info" or (lv == "warning" and quiet):
        _to_digest(st, item, now, s)
    elif lv == "critical":
        item["silent"] = quiet and not item["night"]
        if item["silent"] and item["key"] in st["conds"]:
            st["remind"] = [r for r in st["remind"] if r.get("key") != item["key"]]
            st["remind"].append({"key": item["key"], "text": item["text"], "at": iso(now)})
        urgent.append(item)
    else:
        normal.append(item)


def _remind(st: dict, urgent: list) -> None:
    """静かな時間に音なしで送った critical のうち、明けても続いている物をもう 1 回(音あり)。"""
    left = [r for r in st["remind"] if r.get("key") in st["conds"]]
    st["remind"] = []
    if not left:
        return
    if len(left) == 1:
        text = "夜のあいだに音なしで送った CRITICAL が、まだ続いています。\n" + left[0]["text"]
    else:
        text = (f"夜のあいだに音なしで送った CRITICAL が {len(left)} 件、まだ続いています。\n"
                + "\n".join("・" + first_line(r["text"]) for r in left))
    urgent.append(_item("critical", text, "remind"))


def _night(x: dict) -> bool:
    return x["level"] == "critical" and bool(x.get("night"))


def _timely(x: dict) -> bool:
    return str(x.get("key", "")).split("|", 1)[0] in TIMELY


def _message(group: list[dict], s: dict) -> Message:
    if len(group) == 1:
        x = group[0]
        return Message(x["text"], x["level"], x["key"], silent=bool(x["silent"]), night_sound=_night(x),
                       to_line=x.get("to_line"))
    k = int(s["state"]["bundle_items"])
    lv = "critical" if any(x["level"] == "critical" for x in group) else "warning"
    lines = [f"知らせが {len(group)} 件重なったので、1 通にまとめました。"]
    lines += ["・" + first_line(x["text"]) for x in group[:k]]
    if len(group) > k:
        lines.append(f"ほか {len(group) - k} 件")
    return Message("\n".join(lines), lv, "bundle", silent=all(x["silent"] for x in group),
                   night_sound=any(_night(x) for x in group),
                   to_line=False if all(x.get("to_line") is False for x in group) else None)


def _flush(st: dict, now: datetime, s: dict, urgent: list, normal: list) -> list[Message]:
    """束ねと音の上限。critical と TIMELY(締切つきの warning)は待たせない。"""
    win = timedelta(minutes=float(s["bundle"]["window_min"]))
    mx = int(s["bundle"]["max"])
    cap = int(s["sound_cap_per_day"])
    recent = [t for t in st["recent"] if (parse(t) or now - win) > now - win]
    pend = st["bundle"] + normal
    st["bundle"] = []
    urgent = urgent + [x for x in pend if _timely(x)]  # 待たせない物
    pend = [x for x in pend if not _timely(x)]
    if len(recent) + len(urgent) + len(pend) <= mx:
        groups = [[x] for x in urgent + pend]
    elif urgent:
        groups = [urgent + pend]
        st["last_bundle"] = iso(now)
    elif pend:
        lb = parse(st["last_bundle"])
        if lb is not None and now - win < lb <= now:
            st["bundle"], groups = pend, []  # 同じ 10 分に束を送った後は、次の束まで待たせる
        else:
            groups = [pend]
            st["last_bundle"] = iso(now)
    else:
        groups = []
    out = []
    for g in groups:
        if not any(x["level"] == "critical" for x in g):
            if st["sound"] >= cap and not any(_timely(x) for x in g):
                for x in g:
                    _to_digest(st, x, now, s, over=True)
                continue
            st["sound"] += 1  # 締切つきの warning は上限を超えても送る(数えはする)
        out.append(_message(g, s))
        recent.append(iso(now))
    st["recent"] = recent
    return out


def _digest(ev: Event, st: dict, now: datetime, s: dict) -> Message | None:
    """朝(S1)・夜(S2)のまとめ。朝は知らせが無くても送る(届くこと自体が見張りの生きている印)。"""
    morning = ev.cond == "S1"
    k = int(s["state"]["digest_items"])
    lines = [f"{DIGESTS[ev.cond]}のまとめ {now.month}月{now.day}日({WEEK[now.weekday()]})"]
    if morning:
        day_ago = now - timedelta(days=1)
        urg = [c for c in st["conds"].values() if c.get("level") == "critical" and (parse(c.get("seen")) or now) >= day_ago]
        if urg:
            lines.append(f"### 続いている CRITICAL {len(urg)} 件")  # ### は Discord の見出し(phase257 v1.1、LINE では外す)
            lines += ["・" + first_line(c.get("text", "")) for c in urg[:k]]
            if len(urg) > k:
                lines.append(f"ほか {len(urg) - k} 件")
    items, dropped, over = st["digest"], int(st["digest_dropped"]), int(st["overflow"])
    n = len(items) + dropped
    if n:
        note = f"(音の上限を超えてここに回した {over} 件を含む)" if over else ""
        lines.append(f"### 前のまとめからの知らせ {n} 件{note}")
        lines += ["・" + it["text"] for it in items[:k]]
        if n > k:
            lines.append(f"ほか {n - k} 件")
    body = (ev.text or "").strip()
    if morning and len(lines) == 1:
        lines.append("新しい知らせはありません。")
    if body:
        lines.append(body)
    st["digest"], st["digest_dropped"], st["overflow"] = [], 0, 0
    if len(lines) == 1:
        return None  # 夜は書くことが無ければ送らない
    to_line = bool(s["line"].get("morning_digest")) if morning else False
    return Message("\n".join(lines), "info", ev.key, silent=True, to_line=to_line)


def apply(events, st: dict, now: datetime | None, cfg: dict | None) -> tuple[list[Message], dict]:
    """Event の並び → 送る Message の並びと新しい状態(渡された st は変えない)。"""
    now = naive(now)
    s = complete(cfg)
    st = _norm(copy.deepcopy(st))
    _roll(st, now, s)
    quiet = in_quiet(now, s)
    if quiet and st["bundle"]:  # 待たせていた warning は、静かな時間に入ったらまとめへ
        for x in st["bundle"]:
            _to_digest(st, x, now, s)
        st["bundle"] = []
    urgent, normal, digests = [], [], []
    for ev in events or []:
        if not isinstance(ev, Event):
            continue
        if ev.cond in DIGESTS and ev.bad is None:
            digests.append(ev)
            continue
        level = level_of(ev.level)
        for item in _transition(ev, level, st, now, quiet):
            _route(item, st, now, quiet, s, urgent, normal)
    if not quiet:
        _remind(st, urgent)
    out = _flush(st, now, s, urgent, normal)
    for ev in digests:  # まとめは最後(この回に回した分も載せる)
        if ev.key in st["once"]:
            continue
        st["once"][ev.key] = iso(now)
        m = _digest(ev, st, now, s)
        if m is not None:
            out.append(m)
    return out, st
