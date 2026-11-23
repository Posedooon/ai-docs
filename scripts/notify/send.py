"""phase212 の通知の送り手(設計 reports/phase212_notify_bet_design.md 2・3 章)。

notify(Message) は例外を外に出さない。既定は送らない(config/notify.json の enabled=false・秘密なし・dry のどれか
なら HTTP を呼ばず、秘密も戻さず、dry の記録だけ)。
- Discord: webhook(wait=true、メンション無効、音なしは flags 4096、2,000 字で切る)。429 は retry_after だけ待って
  2 回まで(10 秒を超えるなら待ち行列へ)。404・401 はその送り先を logs/notify/broken.json に「壊れた」と書き、以後送らない。
  その 1 通は、もう一方の webhook が使えればその場で送り直す。登録した Discord が全部壊れていれば、重さを問わず LINE へも送る
  (月の上限は数える。N11 の「送り先が使えない」もどこかへ届くように)。
- LINE: Messaging API の push(長期のトークン、宛先は自分の userId)。X-Line-Retry-Key は待ち行列の行に持たせ、
  送り直しでも同じキー(409 は受付済み)。月の通数を logs/notify/line_count_<YYYYMM>.json で送る前に数え、上限で止める
  (数えが読めない・書けないときは送らない。届かなければ数えを戻す)。
- 5xx・時間切れ・通信の失敗は logs/notify/outbox.jsonl。flush_outbox が 30 秒→2 分→10 分→30 分で送り直し、24 時間で捨てる。
  行は重さと night_sound を持ち、静かな時間の送り直しは購入の至急(night_sound)のほかは音なしにする。
- 記録 logs/notify/sent_<YYYYMMDD>.jsonl は時刻・鍵・送り先・結果・HTTP の番号・字数(と例外の型の名前)だけ。
  例外の文は残さない(urllib の例外の文には URL、つまり webhook のトークンが入る)。

ユーザーが動かす(Claude は test を動かさない):
  uv run python scripts/notify/send.py test    試しの 1 通(enabled=false のままでも送る)
  uv run python scripts/notify/send.py flush   待ち行列を今送り直す
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import cred  # noqa: E402

for _name in ("urllib3", "requests"):  # 通信の部品の記録に URL を出さない
    logging.getLogger(_name).setLevel(logging.WARNING)

JST = timezone(timedelta(hours=9))
LEVELS = ("critical", "warning", "info", "debug")  # 11/05 ユーザーの決めで 4 段階(至急・普通・まとめ → 下の OLD_LEVELS)
OLD_LEVELS = {"urgent": "critical", "normal": "warning", "digest": "info"}  # 古い名前(state.json・待ち行列・設定)の読み替え
TAGS = {"critical": "[CRITICAL] ", "warning": "[WARNING] ", "info": "[INFO] ", "debug": "[DEBUG] "}  # 本文の先頭の札
DISCORD = ("discord_urgent", "discord_digest")  # 送り先の鍵(cred.bin に登録済みなので変えない): 急ぎ=critical・warning、まとめ=info
LINE_URL = "https://api.line.me/v2/bot/message/push"
LINE_MAX_CHARS = 5000
UA = "keiba-ai-notify/1.0 (private)"
DEFAULTS = {
    "enabled": False,
    "discord": {"max_chars": 2000, "retries_429": 2, "wait_cap_sec": 10},
    "line": {"monthly_cap": 150, "levels": ["critical"], "morning_digest": True},
    "timeouts": {"discord": 5, "line": 5},
    "outbox": {"backoff_sec": [30, 120, 600, 1800], "max_age_hours": 24},
}


@dataclass
class Message:
    text: str
    level: str  # "critical"・"warning"・"info"(debug は送らない)
    key: str
    silent: bool = False
    to_line: bool | None = None  # None は config の line.levels(既定は critical だけ)
    night_sound: bool = False  # 静かな時間でも音あり(購入の critical)。待ち行列の送り直しで使う


def level_of(v) -> str:
    """重さの名前をそろえる(古い名前は読み替え、知らない物は warning)。"""
    s = OLD_LEVELS.get(v, v)
    return s if s in LEVELS else "warning"


@dataclass
class Result:
    sender: str
    ok: bool
    dry: bool
    status: int | None
    error: str | None  # 理由の短い言葉か例外の型の名前だけ


def _num_ok(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < float("inf")


def fix_types(defaults: dict, cfg: dict) -> dict:
    """型の違う値(数の所の null・文字列、空の並びなど)を既定に戻す。書き損じの 1 か所で見張りが毎回落ちて
    何も届かなくならないように。cfg を書き換えて返す(既定に無い鍵はそのまま)。"""
    for k, dv in defaults.items():
        v = cfg.get(k)
        if isinstance(dv, dict):
            if isinstance(v, dict):
                fix_types(dv, v)
            else:
                cfg[k] = json.loads(json.dumps(dv))
        elif isinstance(dv, bool):
            if not isinstance(v, bool):
                cfg[k] = dv
        elif isinstance(dv, (int, float)):
            if not _num_ok(v):
                cfg[k] = dv
        elif isinstance(dv, list) and dv:
            same = (lambda x: isinstance(x, str)) if isinstance(dv[0], str) else _num_ok
            if not (isinstance(v, list) and v and all(same(x) for x in v)):
                cfg[k] = list(dv)
    return cfg


def complete(f: dict | None) -> dict:
    """設定を既定に重ねる(足りない鍵・型の違う値は既定で埋める。元は変えない)。"""
    cfg = json.loads(json.dumps(DEFAULTS))
    for k, v in (f if isinstance(f, dict) else {}).items():
        cfg[k] = {**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
    return fix_types(DEFAULTS, cfg)


def read_cfg(root: Path = ROOT) -> dict | None:
    """config/notify.json をそのまま(既定に重ねない)。読めない・壊れている・辞書でなければ None。"""
    try:
        f = json.loads((root / "config" / "notify.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return f if isinstance(f, dict) else None


def load_cfg(root: Path = ROOT) -> dict:
    """config/notify.json を既定に重ねる。読めなければ既定(送らない)。"""
    return complete(read_cfg(root))


def urllib_http(method: str, url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, dict, bytes]:
    """既定の HTTP(標準の urllib)。HTTP の誤りは番号で返し、通信の失敗は例外のまま上げる。"""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        try:
            data = e.read()
        except Exception:  # noqa: BLE001
            data = b""
        return e.code, dict(e.headers or {}), data


def _sleep(sec: float) -> None:
    time.sleep(sec)


# ---- 小物 ---------------------------------------------------------------------------------------
def _dir(root: Path) -> Path:
    return root / "logs" / "notify"


def _naive(now: datetime | None) -> datetime:
    now = now or datetime.now()
    return now.astimezone(JST).replace(tzinfo=None) if now.tzinfo else now


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _read_json(p: Path, default):
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    _replace(tmp, p)


def _replace(tmp: Path, p: Path) -> None:
    for i in range(3):  # 読み手が開いている間は Windows で置き換えが失敗することがある
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if i == 2:
                raise
            time.sleep(0.1)


def _log(root: Path, now: datetime, key: str, sender: str, result: str, status: int | None, chars: int,
         error: str | None = None) -> None:
    row = {"at": _iso(now), "key": key, "sender": sender, "result": result, "status": status, "chars": chars}
    if error:
        row["error"] = error
    p = _dir(root) / f"sent_{now:%Y%m%d}.jsonl"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _cut(text: str, n: int) -> str:
    text = text if text and text.strip() else "(本文なし)"
    return text if len(text) <= n else text[: n - 1] + "…"


def _retry_after(headers: dict | None, body: bytes | None) -> float:
    try:
        v = json.loads(body or b"{}").get("retry_after")
        if v is not None:
            return max(0.0, float(v))
    except (ValueError, TypeError, AttributeError):
        pass
    for k, v in (headers or {}).items():
        if str(k).lower() == "retry-after":
            try:
                return max(0.0, float(v))
            except (TypeError, ValueError):
                break
    return 1.0


def _line_wanted(msg: Message, cfg: dict) -> bool:
    if msg.to_line is not None:
        return bool(msg.to_line)
    want = (cfg.get("line") or {}).get("levels", ["critical"])
    return level_of(msg.level) in {level_of(x) for x in (want if isinstance(want, list) else [])}


def _discord_order(first: str) -> tuple[str, str]:
    """好みの送り先を先に、届く方へ回す(まとめは無ければ急ぎへ、急ぎが壊れていればまとめへ)。"""
    return (first, DISCORD[1] if first == DISCORD[0] else DISCORD[0])


class _Ctx:
    def __init__(self, root: Path, now: datetime, http, cfg: dict, secrets: dict):
        self.root, self.now, self.http, self.cfg, self.secrets = root, now, http, cfg, secrets
        self.broken = _read_json(_dir(root) / "broken.json", {})

    def pick(self, first: str) -> str | None:
        for name in _discord_order(first):
            if self.secrets.get(name) and name not in self.broken:
                return name
        return None

    def mark_broken(self, sender: str, status: int) -> None:
        self.broken[sender] = {"at": _iso(self.now), "status": status}
        try:
            _write_json(_dir(self.root) / "broken.json", self.broken)
        except OSError:
            pass


# ---- 1 回の送信(戻りは 結果・番号・例外の型の名前・待ちの秒)----------------------------------------
def split_lines(text: str, n: int) -> list[str]:
    """n 字を越える文を行の切れ目で分ける(見出しの ### の前で切れるなら、半分を越えた所でそこで切る)。
    1 行だけで n 字を越える行は _cut で切る。朝のまとめが 2,000 字を越えて切れていた(11/23)。"""
    text = text if text and text.strip() else "(本文なし)"
    if len(text) <= n:
        return [text]
    out, cur = [], ""
    for ln in text.split("\n"):
        ln = _cut(ln, n)
        joined = f"{cur}\n{ln}" if cur else ln
        if cur and (len(joined) > n or (ln.startswith("### ") and len(cur) > n // 2)):
            out.append(cur)
            cur = ln
        else:
            cur = joined
    if cur:
        out.append(cur)
    return out


def _post_discord(ctx: _Ctx, url: str, text: str, silent: bool, item: dict | None = None):
    """長い文は何通かに分けて送る。送れた通数は item["parts_done"] に残し、送り直しはその続きから(同じ通を 2 回送らない)。"""
    parts = split_lines(text, int(ctx.cfg["discord"]["max_chars"]))
    done = item.get("parts_done", 0) if item is not None else 0
    done = done if isinstance(done, int) and 0 <= done < len(parts) else 0
    for i in range(done, len(parts)):
        res = _post_discord_one(ctx, url, parts[i], silent)
        if res[0] != "ok":
            if item is not None:
                item["parts_done"] = i
            return res
    if item is not None:
        item.pop("parts_done", None)
    return res


def _post_discord_one(ctx: _Ctx, url: str, text: str, silent: bool):
    dc = ctx.cfg["discord"]
    body = {"content": _cut(text, int(dc["max_chars"])), "allowed_mentions": {"parse": []}}
    if silent:
        body["flags"] = 4096
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    full = url + ("&" if "?" in url else "?") + "wait=true"
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    retries = int(dc["retries_429"])
    for i in range(retries + 1):
        try:
            status, h, b = ctx.http("POST", full, headers, data, float(ctx.cfg["timeouts"]["discord"]))
        except Exception as e:  # noqa: BLE001 文は残さない
            return "retry", None, type(e).__name__, None
        if 200 <= status < 300:
            return "ok", status, None, None
        if status == 429:
            wait = _retry_after(h, b)
            if i < retries and wait <= float(dc["wait_cap_sec"]):
                _sleep(wait)
                continue
            return "retry", status, None, wait
        if status in (401, 404):
            return "broken", status, None, None
        return ("retry" if status >= 500 else "fail"), status, None, None
    return "retry", None, None, None


_MD_HEAD = re.compile(r"^(?:#{1,3} |-# )")


def plain_text(text: str) -> str:
    """Discord の書き方(行頭の見出し #・小さい字 -#、太字 **)を外した文。LINE は書き方を解さないので外して送る(phase257 v1.1)。"""
    return "\n".join(_MD_HEAD.sub("", ln) for ln in (text or "").split("\n")).replace("**", "")


def _post_line(ctx: _Ctx, text: str, silent: bool, retry_key: str):
    body = {"to": ctx.secrets["line_to"], "messages": [{"type": "text", "text": _cut(plain_text(text), LINE_MAX_CHARS)}],
            "notificationDisabled": bool(silent)}
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + ctx.secrets["line_token"],
               "X-Line-Retry-Key": retry_key, "User-Agent": UA}
    try:
        status, h, b = ctx.http("POST", LINE_URL, headers, json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                float(ctx.cfg["timeouts"]["line"]))
    except Exception as e:  # noqa: BLE001 文は残さない
        return "retry", None, type(e).__name__, None
    if 200 <= status < 300 or status == 409:  # 409 = 同じキーで受付済み
        return "ok", status, None, None
    if status in (401, 404):
        return "broken", status, None, None
    if status == 429 or status >= 500:
        return "retry", status, None, _retry_after(h, b) if status == 429 else None
    return "fail", status, None, None


def _line_count_path(root: Path, now: datetime) -> Path:
    return _dir(root) / f"line_count_{now:%Y%m}.json"


def _line_ready(ctx: _Ctx) -> bool:
    return bool(ctx.secrets.get("line_token") and ctx.secrets.get("line_to")) and "line" not in ctx.broken


def _discord_down(ctx: _Ctx) -> bool:
    """Discord を登録しているのに、使える webhook が 1 つも無い(壊れた印)。"""
    return any(ctx.secrets.get(n) for n in DISCORD) and ctx.pick(DISCORD[0]) is None


def _deliver(ctx: _Ctx, item: dict):
    """item(待ち行列の行と同じ形)を 1 回送る。戻りは (送り先, 結果, 番号, 例外の型, 待ち)。"""
    text, silent = item["text"], bool(item.get("silent"))
    if item["sender"] == "line":
        if "line" in ctx.broken:
            return "line", "broken", None, None, None
        if not (ctx.secrets.get("line_token") and ctx.secrets.get("line_to")):
            return "line", "no_secret", None, None, None
        cp = _line_count_path(ctx.root, ctx.now)
        try:  # 数えが読めなければ送らない(壊れた数えで月の上限を外さない)
            cnt = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {}
            n = int(cnt.get("n", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return "line", "fail", None, "count_unreadable", None
        if n >= int(ctx.cfg["line"]["monthly_cap"]):
            return "line", "cap", None, None, None
        try:  # 送る前に数える(書けなければ送らない)
            _write_json(cp, {**cnt, "n": n + 1})
        except OSError:
            return "line", "fail", None, "count_unwritable", None
        res, status, err, wait = _post_line(ctx, text, silent, item.setdefault("retry_key", str(uuid.uuid4())))
        if res != "ok":
            try:
                _write_json(cp, {**cnt, "n": n})  # 届かなかった分は戻す(戻せなければ多めに数えたまま)
            except OSError:
                pass
        return "line", res, status, err, wait
    name = ctx.pick(item["sender"])
    if name is None:
        anyd = any(ctx.secrets.get(n) for n in DISCORD)
        return item["sender"], ("broken" if anyd else "no_secret"), None, None, None
    res, status, err, wait = _post_discord(ctx, ctx.secrets[name], text, silent, item)
    return name, res, status, err, wait


def _outbox_path(root: Path) -> Path:
    return _dir(root) / "outbox.jsonl"


def _backoff(cfg: dict, tries: int, wait: float | None) -> float:
    steps = cfg["outbox"]["backoff_sec"]
    return max(float(steps[min(max(tries, 1), len(steps)) - 1]), float(wait or 0))


def _send(ctx: _Ctx, item: dict) -> Result:
    """1 つの送り先へ。待ち行列・壊れた印・記録まで。"""
    sender, res, status, err, wait = _deliver(ctx, item)
    chars = len(item["text"] or "")
    if res == "broken" and status in (401, 404):
        ctx.mark_broken(sender, status)
        if item["sender"] != "line" and ctx.pick(item["sender"]) is not None:
            _log(ctx.root, ctx.now, item["key"], sender, res, status, chars, err)
            return _send(ctx, item)  # この 1 通をもう一方の webhook へ(pick は壊れた物を飛ばす)
    if res == "retry":
        row = {"id": uuid.uuid4().hex, "created": _iso(ctx.now), "tries": 1, **item, "sender": item["sender"]}
        row["next"] = _iso(ctx.now + timedelta(seconds=_backoff(ctx.cfg, 1, wait)))
        try:
            p = _outbox_path(ctx.root)
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            res = "outbox"
        except OSError:
            res = "fail"
    if res == "no_secret":
        _log(ctx.root, ctx.now, item["key"], sender, "dry", None, chars, "no_secret")
        return Result(sender, False, True, None, "no_secret")
    _log(ctx.root, ctx.now, item["key"], sender, res, status, chars, err)
    if res == "cap":
        _cap_notice(ctx)
    return Result(sender, res == "ok", False, status, None if res == "ok" else (err or res))


def _cap_notice(ctx: _Ctx) -> None:
    """LINE の月の上限に届いたら、月に 1 回だけ Discord へ知らせる。"""
    cp = _line_count_path(ctx.root, ctx.now)
    cnt = _read_json(cp, {})
    if cnt.get("noticed"):
        return
    cnt["noticed"] = True
    try:
        _write_json(cp, cnt)
    except OSError:
        return
    cap = int(ctx.cfg["line"]["monthly_cap"])
    _send(ctx, {"sender": DISCORD[0], "key": "line_cap", "silent": False, "level": "warning", "night": False,
                "text": TAGS["warning"] + f"LINE の今月の通数が上限({cap} 通)に届いたので、今月の残りは LINE に送りません。Discord には届きます。"})


# ---- 口 -----------------------------------------------------------------------------------------
def planned(msg: Message, cfg: dict) -> list[str]:
    """秘密を見ずに分かる送り先(dry の記録用)。"""
    out = [DISCORD[1] if level_of(msg.level) == "info" else DISCORD[0]]
    if _line_wanted(msg, cfg):
        out.append("line")
    return out


CRIT_MARK = "🔴 "  # critical の 1 行目の印(phase280 E。スマホの Discord は文字の色を出せないので印で代える)


def tagged(level: str, text: str) -> str:
    """本文の先頭に重さの札([CRITICAL] など)。もう付いていれば付けない。
    critical は「🔴 **[CRITICAL] 1 行目**」(phase280 E)。LINE は plain_text で ** を外すので 🔴 だけ残る。"""
    t = text or ""
    if t.startswith(tuple(TAGS.values())) or t.startswith(CRIT_MARK):
        return t
    lv = level_of(level)
    if lv != "critical":
        return TAGS[lv] + t
    first, sep, rest = t.partition("\n")
    head = (TAGS["critical"] + first).rstrip()
    if "**" in first or first.lstrip().startswith("#") or not first.strip():
        return CRIT_MARK + head + sep + rest  # 書き方の入った行・空の行は太字で包まない(崩れるので)
    return f"{CRIT_MARK}**{head}**{sep}{rest}"


def notify(msg: Message, *, root: Path = ROOT, now: datetime | None = None, http=None, cfg: dict | None = None,
           secrets: dict | None = None, dry: bool = False) -> list[Result]:
    """1 通を送る。例外は外に出さない(中の失敗は Result の error に型の名前だけ)。"""
    try:
        now = _naive(now)
        cfg = complete(cfg) if cfg is not None else load_cfg(root)
        reason = "dry" if dry else (None if cfg.get("enabled") is True else "disabled")
        if reason is None:
            secrets = cred.load(root) if secrets is None else secrets
            if not secrets:
                reason = "no_secret"
        level = level_of(msg.level)
        if level == "debug":  # 記録にだけ残す(送らない)
            _log(root, now, msg.key, "none", "debug", None, len(msg.text or ""), None)
            return [Result("none", False, True, None, "debug")]
        text = tagged(level, msg.text)
        if reason:
            out = []
            for s in planned(msg, cfg):
                _log(root, now, msg.key, s, "dry", None, len(text), reason)
                out.append(Result(s, False, True, None, reason))
            return out
        ctx = _Ctx(root, now, http or urllib_http, cfg, secrets)
        base = {"key": msg.key, "text": text, "silent": bool(msg.silent), "level": level,
                "night": bool(getattr(msg, "night_sound", False))}
        out = [_send(ctx, {"sender": DISCORD[1] if level == "info" else DISCORD[0], **base})]
        if _line_wanted(msg, cfg) or (_discord_down(ctx) and _line_ready(ctx)):
            out.append(_send(ctx, {"sender": "line", **base}))  # Discord が全部壊れていれば重さを問わず LINE へ
        return out
    except Exception as e:  # noqa: BLE001 呼び元(見張り)を落とさない
        return [Result("notify", False, dry, None, type(e).__name__)]


def _in_quiet(now: datetime, cfg: dict) -> bool:
    from notify import state  # state が send を読むので、使うときに読む

    return state.in_quiet(now, cfg)


def _outbox_rows(p: Path) -> list[dict]:
    rows = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if isinstance(r, dict) and r.get("id") and r.get("sender") and "text" in r:
            rows.append(r)
    return rows


def flush_outbox(*, root: Path = ROOT, now: datetime | None = None, http=None, cfg: dict | None = None,
                 secrets: dict | None = None) -> int:
    """待ち行列の期日の来た行を送り直す。送れた数を返す。例外は外に出さない。"""
    try:
        return _flush(root, _naive(now), http, cfg, secrets)
    except Exception:  # noqa: BLE001
        return 0


def _flush(root: Path, now: datetime, http, cfg: dict | None, secrets: dict | None) -> int:
    p = _outbox_path(root)
    rows = _outbox_rows(p)
    if not rows:
        return 0
    cfg = complete(cfg) if cfg is not None else load_cfg(root)
    max_age =timedelta(hours=float(cfg["outbox"]["max_age_hours"]))
    keep, dropped, sent = [], 0, 0
    for r in rows:
        try:
            expired = datetime.fromisoformat(r["created"]) + max_age <= now
        except (KeyError, TypeError, ValueError):
            expired = True
        if expired:
            dropped += 1
            _log(root, now, str(r.get("key", "")), str(r.get("sender", "")), "dropped", None, len(r.get("text") or ""))
        else:
            keep.append(r)
    due = [r for r in keep if str(r.get("next", "")) <= _iso(now)]
    if due and cfg.get("enabled") is True:
        secrets = cred.load(root) if secrets is None else secrets
        if secrets:
            ctx = _Ctx(root, now, http or urllib_http, cfg, secrets)
            quiet = _in_quiet(now, cfg)
            for r in due:
                item = r
                if quiet and not (level_of(r.get("level")) == "critical" and r.get("night") is True):
                    item = {**r, "silent": True}  # 静かな時間の送り直しは、購入の critical のほかは音なし
                sender, res, status, err, wait = _deliver(ctx, item)
                if item is not r:
                    for f in ("retry_key", "parts_done"):  # 写しで送った回の印を待ち行列の行へ戻す
                        if f in item:
                            r[f] = item[f]
                        else:
                            r.pop(f, None)
                if res == "broken" and status in (401, 404):
                    ctx.mark_broken(sender, status)
                    if r["sender"] != "line" and ctx.pick(r["sender"]) is not None:  # もう一方の webhook へ
                        _log(root, now, str(r.get("key", "")), sender, res, status, len(r["text"] or ""), err)
                        sender, res, status, err, wait = _deliver(ctx, item)
                        if res == "broken" and status in (401, 404):
                            ctx.mark_broken(sender, status)
                if res == "retry":
                    r["tries"] = int(r.get("tries", 1)) + 1
                    r["next"] = _iso(now + timedelta(seconds=_backoff(cfg, r["tries"], wait)))
                    _log(root, now, str(r.get("key", "")), sender, "outbox", status, len(r["text"] or ""), err)
                    continue
                keep.remove(r)
                sent += res == "ok"
                _log(root, now, str(r.get("key", "")), sender, res if res != "no_secret" else "dry", status,
                     len(r["text"] or ""), err)
    if dropped:
        dp = _dir(root) / "outbox_dropped.json"
        d = _read_json(dp, {})
        _write_json(dp, {"n": int(d.get("n", 0)) + dropped, "last": _iso(now)})
    seen = {r["id"] for r in rows}
    extra = [r for r in _outbox_rows(p) if r["id"] not in seen]  # 送っている間に足された行は残す
    left = keep + extra
    if len(left) != len(rows) or due:
        if left:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in left), encoding="utf-8")
            _replace(tmp, p)
        else:
            p.unlink(missing_ok=True)
    return sent


# ---- 命令 ---------------------------------------------------------------------------------------
def cmd_test(args, root: Path = ROOT) -> int:
    cfg = load_cfg(root)
    cfg["enabled"] = True  # 試しは enabled=false のままでも送る(ユーザーが起動する)
    secrets = cred.load(root)
    if not secrets:
        print("送り先が未登録(uv run python scripts/notify/cred.py set で入れる)。")
        return 1
    msgs = [Message("競馬AI の通知の試しです。届いていれば急ぎの送り先は使えます。", "critical", "test", to_line=True)]
    if secrets.get(DISCORD[1]):
        msgs.append(Message("競馬AI の通知の試しです(まとめの送り先)。", "info", "test", silent=True, to_line=False))
    ok = True
    for m in msgs:
        for r in notify(m, root=root, cfg=cfg, secrets=secrets):
            ok &= r.ok
            print(json.dumps({"送り先": r.sender, "届いた": r.ok, "番号": r.status, "理由": r.error}, ensure_ascii=False))
    return 0 if ok else 1


def cmd_flush(args, root: Path = ROOT) -> int:
    print(f"送り直した: {flush_outbox(root=root)} 件")
    return 0


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("test", "flush"):
        sub.add_parser(name)
    args = ap.parse_args(argv)
    return {"test": cmd_test, "flush": cmd_flush}[args.cmd](args, root)


if __name__ == "__main__":
    sys.exit(main())
