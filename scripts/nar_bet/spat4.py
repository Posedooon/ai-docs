"""phase212 C: SPAT4 の画面の自動操作(設計 reports/phase212_notify_bet_design.md 5 章)。既定で動かない。

本番(ブラウザでログインして買う)は次の全部がそろうときだけ。一つでも欠ければ dry
(intent を live=false で書き、結果は dry。ブラウザを開かず、秘密も戻さない):
  - その日の SPAT4 の arm data/nar_bet/armed_spat4_<日>.json(ユーザーが arm で作る。1 日の上限は天井以下)。
    中央(即PAT)の arm は読まない。
  - 秘密の登録(scripts/nar_bet/cred.py set。加入者番号・利用者 ID・暗証番号)。
  - config/spat4_selectors.json が仮でなく形が正しく、その sha256 が data/nar_bet/spat4_verified.json と一致
    (ユーザーが verify で VERIFY と打って記録する。選び方を直したら門は閉じる)。
止めの印 data/nar_bet/STOP があれば断る。守り(guard.py: 上限・同じ鍵・締切)を全部通った買い目だけを扱う。
1 回の購入(lock の中): 記録の読み → 守り → intent(fsync)→ ログイン → 照会に同じレースの券があれば止める →
入力 → 確認の画面の 7 項目(日付・場・R・券種・組番・金額・合計)が intent と完全に一致したときだけ押す →
受付番号を読む(読めなければ照会で探す。見つからなくても送り直さない)。
画像の認証・二段階の認証・知らない画面・読み違いは止まる(回避しない)。止まったら STOP を作る(消すのはユーザー)。
押す前に止まれば refused、押した後・時間切れ・例外は unknown。入金指示はしない。例外は型の名前だけを残す。
ページの操作は PlaywrightDriver に閉じ込める(テストは偽物を差し込む)。毎回まっさらの context で開き(持ち越さない)、
操作の追跡・通信の写し・画面の写真・動画の記録の仕組みは使わない。

ユーザーが自分の端末で動かす(Claude は arm・verify・probe・buy を動かさない):
  uv run python scripts/nar_bet/spat4.py check [--date 2026-11-05]          門の各項目の有無(秘密の値は出さない)
  uv run python scripts/nar_bet/spat4.py probe [--url 受付の URL]           窓で自分でログインし、Enter で各画面の欄の名前を記録
  uv run python scripts/nar_bet/spat4.py verify                             選び方を確かめたら VERIFY と打つ
  uv run python scripts/nar_bet/spat4.py arm --date 2026-11-05 --day-cap 3000   |   disarm --date 2026-11-05
  uv run python scripts/nar_bet/spat4.py buy --date 2026-11-05 --race 202644110511 --type UMAREN --num 3-5 --amount 500 [--post 20:15]
買い目を作る買い方(戦略)はつながない。入口は place(bets)。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import string
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import cred, guard, manual  # noqa: E402

JST = guard.JST
SELECTORS = Path("config") / "spat4_selectors.json"
SCREENS = ("login", "home", "inquiry", "entry", "confirm", "done")
ITEMS = ("date", "venue", "race", "type", "numbers", "amount", "total")  # 確認の画面で読む 7 項目
FIELDS = frozenset({"yyyy", "mm", "dd", "m", "d", "venue_code", "venue_name", "venue_label", "race_no", "race_no2",
                    "type_name", "type_code", "nums", "num1", "num2", "num3", "amount", "amount_100", "total"})
EACH = frozenset({"num", "num_pad", "pos"})  # each_number の中だけで使える差し込み
STEPS = {"click": ("sel",), "check": ("sel",), "fill": ("sel", "value"), "select": ("sel", "value"), "goto": ("url",),
         "each_number": ("steps",)}
POLL_SEC = 0.5
PROBE_DIR = "spat4_probe"
FIELD_ATTRS = ("tag", "name", "id", "type")  # probe が写す欄の属性(許可リスト)
REASONS = {
    "no_arm": "その日の SPAT4 の arm が無い(arm --date … --day-cap …)", "no_cred": "秘密の登録が無い(cred.py set)",
    "cred_unreadable": "秘密の登録が戻せないか欠けている(cred.py status)",
    "not_verified": "選び方の確かめ(verify)が無いか、確かめた後に選び方が変わった",
    "selectors_provisional": "選び方が仮のまま(probe の後に埋める)", "selectors_bad": "選び方の形が違う",
    "gate": "本番の門が閉じている(dry)", "existing_in_inquiry": "照会に同じレースの券が既にある(押していない)",
    "confirm_mismatch": "確認の画面が買い目と一致しない(押していない)", "unknown_screen": "知らない画面で止まった",
    "captcha": "画像の認証が出た(回避しない)", "two_factor": "二段階の認証が出た(回避しない)",
    "not_one": "欄かボタンが 1 つに決まらない(止まった)",
    "receipt_not_found": "受付番号が読めず照会でも見つからない(送り直さない。照会で確かめる)",
    "receipt_unread_found": "受付番号は読めなかったが照会で見つかった(選び方を確かめる)",
    "gate_changed": "押す前に本番の門が閉じた(disarm・選び方の変更・秘密の削除。押していない)",
    "error": "途中で例外(型の名前だけ残す)"}
STATUS_NAMES = {"ok": "受け付けた", "unknown": "買えたか分からない", "dry": "試し(買わない)", "refused": "断った"}


class Halt(Exception):
    """止まる(回避しない)。code は理由の記号だけ(値・画面の文は入れない)。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class SelectorsError(ValueError):
    pass


class Spat4Error(ValueError):
    pass


def explain(code: str) -> str:
    head, _, rest = str(code).partition(":")
    if head == "gate":
        return REASONS["gate"] + ": " + "・".join(explain(x) for x in rest.split(",") if x)
    text = REASONS.get(head) or guard.explain(head)
    return f"{text}({rest})" if rest else text


# ---- 置き場 -----------------------------------------------------------------------------------
def arm_path(root: Path, day: str) -> Path:
    return guard.bet_dir(root) / f"armed_spat4_{guard.parse_day(day)}.json"


def verified_path(root: Path) -> Path:
    return guard.bet_dir(root) / "spat4_verified.json"


def selectors_path(root: Path) -> Path:
    return Path(root) / SELECTORS


def _write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# ---- 文字の扱い ---------------------------------------------------------------------------------
_DIGITS = re.compile(r"\d(?:[\d\-\s.,、/・]*\d)?")
_FMT = string.Formatter()


def norm(s) -> str:
    """比べる前の形: 全角→半角(NFKC)、空白・桁区切り・「円」を外す。"""
    return re.sub(r"[\s,、円]", "", unicodedata.normalize("NFKC", str(s)))


def mask(s, n: int = 6) -> str:
    """n 桁以上の数字の列(区切りの入ったものも)を伏せる。欄の属性は 6 桁から(名前の短い番号は残す)。"""
    s = unicodedata.normalize("NFKC", str(s))
    return _DIGITS.sub(lambda m: "<数字>" if sum(c.isdigit() for c in m.group()) >= n else m.group(), s)


_YEN = re.compile(r"\d+(?=\s*円)")
_MIXED = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,}(?![A-Za-z0-9])")


def mask_text(s) -> str:
    """画面の文言(ボタンの文字・打った名前)を伏せる: 4 桁以上の数字の列・「円」の付いた額・英字と数字の混ざる 6 字以上の列
    (利用者 ID・受付番号・残高になりうる物)。"""
    return _MIXED.sub("<英数字>", _YEN.sub("<数字>", mask(s, 4)))


def plain_words(s) -> bool:
    """リンクの文言として写してよい短い言葉か(英字・数字・敬称・額の無い 20 字まで。名前・ID・残高を写さない)。"""
    if not isinstance(s, str):
        return False
    t = unicodedata.normalize("NFKC", s).strip()
    return 0 < len(t) <= 20 and not re.search(r"[A-Za-z0-9]", t) and not any(w in t for w in ("様", "さん", "円"))


def numbers_of(s) -> list[int]:
    """組番の項目の数字の並び(区切りを外して連結しない。1→12 と 11→2 を取り違えない)。"""
    return [int(x) for x in re.findall(r"\d+", unicodedata.normalize("NFKC", str(s)))]


def names_in(t: str) -> set[str]:
    """差し込みの名前(書式の指定・属性の参照は認めない)。"""
    out = set()
    for _, name, spec, conv in _FMT.parse(t):
        if name is not None:
            if spec or conv:
                raise ValueError("書式の指定は使えない")
            out.add(name)
    return out


def fmt(t: str, f: dict) -> str:
    return t.format_map(f)


def _token_re(tok: str):
    """照会の行の中の印(数字で始まる・終わる印は前後に数字が続かない所だけ。11R の中の 1R に当てない)。"""
    pre = r"(?<!\d)" if tok[:1].isdigit() else ""
    post = r"(?!\d)" if tok[-1:].isdigit() else ""
    return re.compile(pre + re.escape(tok) + post)


def fields(bet: guard.Bet, sels: dict) -> dict:
    """intent から作る差し込みの値(秘密は入れない)。"""
    names = sels.get("names") or {}
    combo = bet.combo()
    ordered = guard.BET_TYPES[bet.bet_type][1]
    sep = (names.get("num_sep") or {}).get("ordered" if ordered else "unordered", "→" if ordered else "-")
    venue = guard.VENUES[bet.venue]
    f = {"yyyy": bet.date[:4], "mm": bet.date[4:6], "dd": bet.date[6:8], "m": str(int(bet.date[4:6])),
         "d": str(int(bet.date[6:8])), "venue_code": bet.venue, "venue_name": venue,
         "venue_label": (names.get("venue") or {}).get(bet.venue, venue), "race_no": str(bet.race_no),
         "race_no2": f"{bet.race_no:02d}",
         "type_name": (names.get("type") or {}).get(bet.bet_type, guard.TYPE_NAMES[bet.bet_type]),
         "type_code": (names.get("type_code") or {}).get(bet.bet_type, bet.bet_type),
         "nums": sep.join(str(n) for n in combo), "amount": str(bet.amount), "amount_100": str(bet.amount // guard.UNIT),
         "total": str(bet.amount), "_combo": combo}
    for i in range(3):
        f[f"num{i + 1}"] = str(combo[i]) if i < len(combo) else ""
    return f


# ---- 選び方(config/spat4_selectors.json) --------------------------------------------------------
def load_selectors(root: Path = ROOT) -> tuple[dict, str]:
    """選び方と、そのファイルの sha256。読めなければ SelectorsError。"""
    try:
        raw = selectors_path(root).read_bytes()
        obj = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        raise SelectorsError("config/spat4_selectors.json が読めない") from None
    return obj, hashlib.sha256(raw).hexdigest()


def _sel(v) -> bool:
    return isinstance(v, str) and v.strip() != ""


def _tmpl(v, extra=frozenset()) -> bool:
    if not _sel(v):
        return False
    try:
        return names_in(v) <= (FIELDS | extra)
    except ValueError:
        return False


def _steps(v, extra=frozenset(), need: bool = True) -> bool:
    if not isinstance(v, list) or (need and not v):
        return False
    for st in v:
        if not isinstance(st, dict) or st.get("do") not in STEPS:
            return False
        if st["do"] == "each_number":
            if extra or not _steps(st.get("steps"), EACH):  # 入れ子にしない
                return False
        elif not all(_tmpl(st.get(k), extra) for k in STEPS[st["do"]]):
            return False
    return True


def _placeholder_url(url) -> bool:
    try:
        return (urlsplit(url).hostname or "").endswith(".invalid")
    except ValueError:
        return True


def problems(sels) -> list[str]:
    """選び方の形の確かめ。空なら正しい。仮のままなら provisional を含む。"""
    if not isinstance(sels, dict):
        return ["not_dict"]
    out: list[str] = [] if sels.get("provisional") is False else ["provisional"]

    def need(ok, code):
        if not ok:
            out.append(code)

    def part(k) -> dict:
        v = sels.get(k)
        return v if isinstance(v, dict) else {}

    for name in SCREENS + (("login_pin",) if "login_pin" in sels else ()):
        need(isinstance(sels.get(name), dict), name)
        s = part(name)
        m = s.get("marks")
        need(isinstance(m, list) and m and all(_sel(x) for x in m), f"{name}.marks")
        need(s.get("frame") is None or _sel(s.get("frame")), f"{name}.frame")
    lg = part("login")
    url = lg.get("url")
    need(isinstance(url, str) and re.fullmatch(r"https://[^\s/@?#]+(/[^\s?#]*)?", url) is not None, "login.url")
    need(not _placeholder_url(url) if isinstance(url, str) else True, "login.url_placeholder")
    for k in ("subscriber", "user_id", "submit"):
        need(_sel(lg.get(k)), f"login.{k}")
    need(lg.get("pin") is None or _sel(lg.get("pin")), "login.pin")
    if "login_pin" in sels:
        need(_sel(part("login_pin").get("pin")) and _sel(part("login_pin").get("submit")), "login_pin")
    need(part("home").get("go") is None or _steps(part("home").get("go")), "home.go")
    inq = part("inquiry")
    need(_steps(inq.get("go")), "inquiry.go")
    need(_sel(inq.get("rows")), "inquiry.rows")
    need(isinstance(inq.get("match"), list) and inq["match"] and all(_tmpl(x) for x in inq["match"]), "inquiry.match")
    ent = part("entry")
    need(_steps(ent.get("go"), need=False), "entry.go")
    need(_steps(ent.get("steps")), "entry.steps")
    cf = part("confirm")
    need(_sel(cf.get("rows")), "confirm.rows")
    items, expect = cf.get("items"), cf.get("expect")
    need(isinstance(items, dict) and all(_sel(items.get(k)) for k in ITEMS), "confirm.items")
    need(isinstance(expect, dict) and all(_tmpl(expect.get(k)) for k in ITEMS), "confirm.expect")
    need(_sel(cf.get("submit")), "confirm.submit")
    need(cf.get("pin") is None or _sel(cf.get("pin")), "confirm.pin")
    dn = part("done")
    need(_sel(dn.get("receipt")), "done.receipt")
    try:
        re.compile(dn.get("receipt_pattern"))
        ok = _sel(dn.get("receipt_pattern"))
    except (re.error, TypeError):
        ok = False
    need(ok, "done.receipt_pattern")
    bl = part("blockers")
    for k in ("captcha", "two_factor"):
        need(isinstance(bl.get(k), list) and bl[k] and all(_sel(x) for x in bl[k]), f"blockers.{k}")
    to = part("timeouts")
    sec = to.get("screen_sec")
    need(isinstance(sec, (int, float)) and not isinstance(sec, bool) and 1 <= sec <= 120, "timeouts.screen_sec")
    need(isinstance(to.get("action_ms"), int) and 1000 <= to["action_ms"] <= 120000, "timeouts.action_ms")
    names = sels.get("names", {})
    need(isinstance(names, dict) and all(isinstance(names.get(k, {}), dict) and all(
        isinstance(a, str) and isinstance(b, str) for a, b in names.get(k, {}).items())
        for k in ("venue", "type", "type_code", "num_sep")), "names")
    seps = names.get("num_sep", {}) if isinstance(names, dict) else {}
    # 区切りが空か数字を含むと、組番が 1 つの数字の列になり 1→12 と 11→2 を見分けられない
    need(not isinstance(seps, dict) or all(isinstance(v, str) and v != "" and not re.search(r"\d", v)
                                            for v in seps.values()), "names.num_sep")
    return out


def verified_ok(root: Path, sha: str | None) -> bool:
    if not sha:
        return False
    try:
        v = json.loads(verified_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(v, dict) and v.get("sha256") == sha


# ---- 本番の門 ----------------------------------------------------------------------------------
def armed_cap(root: Path, day: str, cfg: dict) -> int | None:
    """その日の SPAT4 の arm の 1 日の上限。無い・壊れている・日が違う・天井を超える・100 円単位でない → None。"""
    p = arm_path(root, day)
    if not p.exists():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        cap = obj["day_cap"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    ok = (obj.get("date") == guard.parse_day(day) and isinstance(cap, int) and not isinstance(cap, bool)
          and guard.UNIT <= cap <= cfg["day_max"] and cap % guard.UNIT == 0)
    return cap if ok else None


def gate(root: Path, day: str, cfg: dict) -> tuple[list[str], int | None, dict | None]:
    """本番の門: (欠けた項目の記号, arm の 1 日の上限, 選び方)。秘密は有無だけを見る(戻さない)。"""
    missing = []
    cap = armed_cap(root, day, cfg)
    if cap is None:
        missing.append("no_arm")
    if not cred.cred_path(root).exists():
        missing.append("no_cred")
    sels, sha = None, None
    try:
        sels, sha = load_selectors(root)
        probs = problems(sels)
    except SelectorsError:
        probs = ["unreadable"]
    if "provisional" in probs:
        missing.append("selectors_provisional")
    if any(p != "provisional" for p in probs):
        missing.append("selectors_bad")
    if not verified_ok(root, sha):
        missing.append("not_verified")
    return missing, cap, (sels if not probs else None)


# ---- ページの操作(本物) -------------------------------------------------------------------------
_PROBE_JS = """() => {
  const cut = (s) => (s || "").replace(/\\s+/g, " ").trim().slice(0, 200);
  const at = (e, k) => e.getAttribute(k);
  const fields = [], buttons = [];
  for (const e of document.querySelectorAll("input,select,textarea")) {
    const t = (at(e, "type") || "").toLowerCase();
    const one = {tag: e.tagName.toLowerCase(), name: at(e, "name"), id: e.id || null, type: t || null};
    if (["submit", "button", "reset", "image"].includes(t)) {
      one.text = cut(t === "image" ? at(e, "alt") : at(e, "value"));  // ボタンの文言だけ(欄の中身は読まない)
      buttons.push(one);
    } else {
      fields.push(one);
    }
  }
  for (const e of document.querySelectorAll("button,a,[role=button]")) {
    const img = e.querySelector("img");
    buttons.push({tag: e.tagName.toLowerCase(), name: at(e, "name"), id: e.id || null, type: at(e, "type"),
                  text: cut(e.innerText || (img && img.alt) || at(e, "title"))});
  }
  return {fields, buttons};  // 題・URL・ほかの要素の id は写さない
}"""


class PlaywrightDriver:
    """本物のブラウザ(Playwright の Chromium)。ページの操作はここだけ。毎回まっさらの context で開く(持ち越さない)。"""

    def __init__(self, headless: bool = False, timeout_ms: int = 15000):
        self.headless, self.timeout_ms = headless, int(timeout_ms)
        self._frame = None
        self._pw = self._browser = self._ctx = self.page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(headless=self.headless)
            self._ctx = self._browser.new_context(accept_downloads=False, locale="ja-JP")
            self._ctx.set_default_timeout(self.timeout_ms)
            self.page = self._ctx.new_page()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        for obj in (self._ctx, self._browser):
            try:
                if obj is not None:
                    obj.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        return False

    def _base(self):
        return self.page.frame_locator(self._frame) if self._frame else self.page

    def _one(self, sel: str):
        loc = self._base().locator(sel)
        if loc.count() != 1:
            raise Halt("not_one")
        return loc

    def scope(self, frame: str | None) -> None:
        self._frame = frame or None

    def goto(self, url: str) -> None:
        self.page.goto(url, wait_until="domcontentloaded")

    def count(self, sel: str) -> int:
        return self._base().locator(sel).count()

    def text(self, sel: str) -> str | None:
        loc = self._base().locator(sel)
        return loc.inner_text() if loc.count() == 1 else None

    def texts(self, sel: str) -> list[str]:
        return self._base().locator(sel).all_inner_texts()

    def click(self, sel: str) -> None:
        self._one(sel).click()
        self.page.wait_for_load_state("domcontentloaded")

    def check(self, sel: str) -> None:
        self._one(sel).check()

    def fill(self, sel: str, value: str) -> None:
        self._one(sel).fill(value)

    def select(self, sel: str, value: str) -> None:
        self._one(sel).select_option(value)

    def snapshot(self) -> dict:
        """probe 用: 最後に開いた窓の各 frame の欄の属性・ボタンの文言(生の形。写すのは clean_snapshot)。"""
        pages = self._ctx.pages
        page = pages[-1] if pages else self.page
        frames = []
        for fr in page.frames:
            try:
                d = fr.evaluate(_PROBE_JS)
            except Exception as e:  # noqa: BLE001
                d = {"error": type(e).__name__}
            d["frame"] = fr.name
            frames.append(d)
        return {"pages_open": len(pages), "frames": frames}


# ---- 1 つの窓の手順 ------------------------------------------------------------------------------
class Session:
    """ログインした 1 つの窓。画面の見分けと手順は config/spat4_selectors.json に従う。"""

    def __init__(self, drv, sels: dict, sec: cred.Secrets, *, clock=time.monotonic, sleep=time.sleep):
        self.d, self.s, self.sec = drv, sels, sec
        self.clock, self.sleep = clock, sleep
        self.fresh = True

    def wait(self, *names: str) -> str:
        """どれかの画面になるまで待つ。画像の認証・二段階の認証は Halt、時間内に見分けられなければ unknown_screen。"""
        end = self.clock() + float(self.s["timeouts"]["screen_sec"])
        while True:
            self.d.scope(None)
            for kind in ("captcha", "two_factor"):
                if any(self.d.count(x) > 0 for x in self.s["blockers"][kind]):
                    raise Halt(kind)
            for n in names:
                sc = self.s[n]
                self.d.scope(sc.get("frame"))
                if all(self.d.count(m) > 0 for m in sc["marks"]):
                    return n
            if self.clock() >= end:
                raise Halt("unknown_screen:" + "/".join(names))
            self.sleep(POLL_SEC)

    def steps(self, steps: list, f: dict) -> None:
        for st in steps:
            do = st["do"]
            if do == "each_number":
                for pos, n in enumerate(f["_combo"], 1):
                    self.steps(st["steps"], {**f, "num": str(n), "num_pad": f"{n:02d}", "pos": str(pos)})
            elif do == "goto":
                self.d.goto(fmt(st["url"], f))
            elif do in ("click", "check"):
                getattr(self.d, do)(fmt(st["sel"], f))
            else:
                getattr(self.d, do)(fmt(st["sel"], f), fmt(st["value"], f))

    def login(self) -> None:
        lg = self.s["login"]
        self.d.goto(lg["url"])
        self.wait("login")
        self.d.fill(lg["subscriber"], self.sec.subscriber)
        self.d.fill(lg["user_id"], self.sec.user_id)
        if lg.get("pin"):
            self.d.fill(lg["pin"], self.sec.pin)
        self.d.click(lg["submit"])  # 1 回だけ(失敗しても入れ直さない)
        if self.wait(*(("login_pin", "home") if "login_pin" in self.s else ("home",))) == "login_pin":
            self.d.fill(self.s["login_pin"]["pin"], self.sec.pin)
            self.d.click(self.s["login_pin"]["submit"])
            self.wait("home")

    def to_inquiry(self, f: dict) -> None:
        if not self.fresh and self.s["home"].get("go"):
            self.steps(self.s["home"]["go"], f)
            self.wait("home")
        self.fresh = False
        self.steps(self.s["inquiry"]["go"], f)
        self.wait("inquiry")

    def same_race(self, f: dict) -> bool:
        """照会の行に同じ場・R の券があるか(印は config の inquiry.match)。"""
        inq = self.s["inquiry"]
        pats = [_token_re(norm(fmt(t, f))) for t in inq["match"]]
        return any(all(p.search(norm(r)) for p in pats) for r in self.d.texts(inq["rows"]))

    def enter(self, f: dict) -> None:
        e = self.s["entry"]
        self.steps(e.get("go") or [], f)
        self.wait("entry")
        self.steps(e["steps"], f)
        self.wait("confirm")

    def mismatch(self, f: dict) -> list[str]:
        """確認の画面の項目のうち、intent と一致しない物の名前(行が 1 つでなければ rows)。
        組番は文字の連結に加えて数字の並びでも比べる(区切りが「,」「 」でも 1→12 と 11→2 を取り違えない)。"""
        c = self.s["confirm"]
        if self.d.count(c["rows"]) != 1:
            return ["rows"]
        bad = []
        for k in ITEMS:
            got = self.d.text(c["items"][k])
            want = fmt(c["expect"][k], f)
            if got is None or norm(got) != norm(want) or (k == "numbers" and numbers_of(got) != numbers_of(want)):
                bad.append(k)
        return bad

    def fill_pin(self) -> None:
        if self.s["confirm"].get("pin"):
            self.d.fill(self.s["confirm"]["pin"], self.sec.pin)

    def press(self) -> None:
        self.d.click(self.s["confirm"]["submit"])

    def receipt(self) -> str | None:
        """受付番号。受付の画面と見分けられない・読めない・形が違えば None。"""
        try:
            self.wait("done")
        except Halt as h:
            if h.code.startswith("unknown_screen"):
                return None
            raise
        dn = self.s["done"]
        t = self.d.text(dn["receipt"])
        t = norm(t) if t is not None else ""
        return t if t and re.fullmatch(dn["receipt_pattern"], t) else None


# ---- 購入の入口 ----------------------------------------------------------------------------------
def _out(b, status: str, reasons: list[str], *, intent: str | None = None, live: bool = False) -> dict:
    """呼び手に返す 1 件(受付番号・秘密は入れない)。"""
    try:
        key = guard.bet_key(b)
    except Exception:  # noqa: BLE001
        key = None
    return {"key": key, "race_id": getattr(b, "race_id", None), "status": status, "reasons": list(reasons),
            "intent": intent, "live": live, "stop": False}


class _Run:
    def __init__(self, root, cfg, now, factory, load_secrets, clock, sleep, headless):
        self.root, self.cfg, self.now = root, cfg, now
        self.factory, self.load_secrets = factory, load_secrets
        self.clock, self.sleep, self.headless = clock, sleep, headless
        self.cm = self.session = None
        self.sec, self.sec_tried = None, False
        self.halted = False  # この起動で止まった(STOP のファイルが作れなくても、残りの買い目は押さない)

    def close(self) -> None:
        cm, self.cm, self.session = self.cm, None, None
        if cm is not None:
            try:
                cm.__exit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass

    def _secrets(self):
        if not self.sec_tried:
            self.sec_tried = True
            try:
                self.sec = self.load_secrets(self.root)
            except Exception:  # noqa: BLE001
                self.sec = None
        return self.sec

    def _session(self, sels: dict) -> Session:
        if self.session is None:
            self.cm = self.factory(headless=self.headless, timeout_ms=sels["timeouts"]["action_ms"])
            drv = self.cm.__enter__()
            s = Session(drv, sels, self.sec, clock=self.clock, sleep=self.sleep)
            self.session = s
            s.login()
        return self.session

    def one(self, b) -> dict:
        t = self.now()
        if self.halted or guard.stop_reason(self.root) is not None:
            return _out(b, "refused", ["stop"])
        try:
            day = guard.parse_day(b.date)
        except (ValueError, TypeError, AttributeError):
            return _out(b, "refused", ["bad_date"])
        missing, cap, sels = gate(self.root, day, self.cfg)
        try:
            rows = guard.read_rows(self.root, day)
        except guard.LedgerError:
            return _out(b, "refused", ["ledger_broken"])
        why = guard.check(b, rows, now=t, cfg=self.cfg, day_cap=None if missing else cap)
        if not why and b.mode != "spat4":
            why = ["bad_mode"]
        if why:
            return _out(b, "refused", why)
        if not missing and self._secrets() is None:
            missing = ["cred_unreadable"]
        live = not missing
        try:
            row = guard.write_intent(self.root, b, cfg=self.cfg, now=t, live=live)
        except (OSError, ValueError):
            return _out(b, "refused", ["ledger_write_failed"])  # 書けなければ送らない
        if not live:
            return self._end(b, row, "dry", "gate:" + ",".join(missing), stop=False, live=False)
        return self._buy(b, row, sels)

    def _buy(self, b, row: dict, sels: dict) -> dict:
        f = fields(b, sels)
        pressed = False
        try:
            s = self._session(sels)
            s.to_inquiry(f)
            if s.same_race(f):
                raise Halt("existing_in_inquiry")
            s.enter(f)
            bad = s.mismatch(f)
            if bad:
                raise Halt("confirm_mismatch:" + ",".join(bad))
            if guard.stop_reason(self.root) is not None:  # 押す直前にもう一度
                return self._end(b, row, "refused", "stop", stop=False)
            changed = self._gate_now(b)  # 途中の disarm・選び方の変更・秘密の削除も押す前に効かせる
            if changed:
                return self._end(b, row, "refused", changed, stop=False)
            if self.now() > guard.deadline(b, self.cfg) - timedelta(seconds=self.cfg["auto_margin_sec"]):
                return self._end(b, row, "refused", "after_deadline", stop=False)
            s.fill_pin()
            pressed = True
            s.press()
            rec = s.receipt()
            if rec is not None:
                return self._end(b, row, "ok", None, stop=False, receipt=rec)
            s.to_inquiry(f)  # 送り直さない。照会で探すだけ(押す前に同じレースの券は無かった)
            if s.same_race(f):
                return self._end(b, row, "ok", "receipt_unread_found", stop=True)
            return self._end(b, row, "unknown", "receipt_not_found", stop=True)
        except Halt as h:
            return self._end(b, row, "unknown" if pressed else "refused", h.code, stop=True)
        except BaseException as e:  # 元の文には入れた値が混ざりうるので型の名前だけ
            res = self._end(b, row, "unknown", "error:" + type(e).__name__, stop=True)
            if not isinstance(e, Exception):
                raise
            return res

    def _gate_now(self, b) -> str | None:
        """押す直前の門の見直し(arm・秘密の登録・選び方と verified・arm の上限)。閉じていれば理由の記号。"""
        missing, cap, _ = gate(self.root, b.date, self.cfg)
        if missing:
            return "gate_changed:" + ",".join(missing)
        try:
            used = guard.spent(guard.read_rows(self.root, b.date))  # この intent を含む
        except guard.LedgerError:
            return "ledger_broken"
        return "over_day_cap" if used > min(cap, self.cfg["day_max"]) else None

    def _halt(self, res: dict, reason: str) -> None:
        """止める: この起動の残りは押さない。STOP が作れなければ res に印(呼び手は照会で確かめるよう出す)。"""
        self.halted = True
        res["stop"] = True
        try:
            guard.make_stop(self.root, reason)
        except OSError:
            res["stop_failed"] = True

    def _end(self, b, row: dict, status: str, reason: str | None, *, stop: bool, live: bool = True,
             receipt: str | None = None) -> dict:
        if live and (status != "ok" or stop):
            self.close()  # 次の買い目はまっさらの窓から
        res = _out(b, status, [reason] if reason else [], intent=row["id"], live=live)
        if stop:
            self._halt(res, f"spat4 {status} {reason}")
        extra = {"reason": reason} if reason else {}
        if receipt:
            extra["receipt"] = receipt  # 記録にだけ残す(通知・画面には出さない)
        try:
            # 失敗の STOP は下の _halt で作る(作れなかったことを res に残すため、ここでは作らない)
            guard.write_result(self.root, row["id"], status, now=self.now(), stop_on_fail=False, **extra)
        except (OSError, ValueError):
            res["ledger"] = "write_failed"
            self._halt(res, "result_write_failed")
        return res


def place(bets, *, root: Path = ROOT, now=None, driver_factory=None, load_secrets=None, clock=time.monotonic,
          sleep=time.sleep, headless: bool = False) -> list[dict]:
    """買い目を 1 件ずつ(lock の中で)。門が閉じていれば dry。各件の {key, race_id, status, reasons, intent, live, stop}。
    status は ok・unknown・dry・refused(intent より前に断ったものは記録に書かない)。"""
    if isinstance(now, datetime):
        fixed = now
        now = lambda: fixed  # noqa: E731
    now = now or (lambda: datetime.now(JST))
    bets = list(bets)
    try:
        cfg = guard.load_cfg(root)
    except guard.ConfigError:
        return [_out(b, "refused", ["bad_config"]) for b in bets]
    run = _Run(root, cfg, now, driver_factory or PlaywrightDriver, load_secrets or cred.load, clock, sleep, headless)
    try:
        with guard.locked(root):
            try:
                return [run.one(b) for b in bets]
            finally:
                run.close()
    except guard.LockBusy:
        return [_out(b, "refused", ["lock"]) for b in bets]


# ---- probe(ユーザーが自分でログインする窓) -----------------------------------------------------------
def _cut(v, n: int) -> str | None:
    return mask(v)[:n] if isinstance(v, str) else None


def _dicts(v, cap: int = 300) -> list[dict]:
    return [x for x in v if isinstance(x, dict)][:cap] if isinstance(v, list) else []


def _text(v, n: int) -> str | None:
    return mask_text(v)[:n] if isinstance(v, str) else None


def _button(x: dict) -> dict:
    """ボタンの属性と文言。<button>・<input> の文言は伏せて写す。リンク(<a>・role=button)の文言は、
    英字・数字・敬称・額の無い短い言葉のときだけ(利用者 ID・名前・残高・受付番号を写さない)。"""
    out = {k: _cut(x.get(k), 60) for k in FIELD_ATTRS}
    t = x.get("text")
    out["text"] = _text(t, 20) if out["tag"] in ("button", "input") or plain_words(t) else None
    return out


def clean_snapshot(raw) -> dict:
    """許可リストの欄だけを写す(設計 5 章: 欄の tag・name・id・type とボタンの文言)。値・本文・題・URL・
    ほかの要素の id は写さない。属性は 6 桁以上の数字の列、文言は 4 桁以上の数字・額・英字と数字の混ざる列も伏せる。"""
    raw = raw if isinstance(raw, dict) else {}
    frames = []
    for fr in _dicts(raw.get("frames"), 20):
        frames.append({
            "frame": _cut(fr.get("frame"), 40), "error": _cut(fr.get("error"), 40),
            "fields": [{k: _cut(x.get(k), 60) for k in FIELD_ATTRS} for x in _dicts(fr.get("fields"))],
            "buttons": [_button(x) for x in _dicts(fr.get("buttons"))]})
    n = raw.get("pages_open")
    return {"pages_open": n if isinstance(n, int) and not isinstance(n, bool) else None, "frames": frames}


def probe(root: Path = ROOT, *, url: str | None = None, driver_factory=None, ask=input, out=print, now=None) -> Path | None:
    """窓を開く。ユーザーが自分でログインして画面を進め、Enter ごとに今の画面の欄の名前だけを
    data/nar_bet/spat4_probe/<時刻>.json に書く。秘密は使わない。"""
    now = now or (lambda: datetime.now(JST))
    if url is None:
        try:
            u = load_selectors(root)[0]["login"]["url"]
            url = u if isinstance(u, str) and u.startswith("https://") and not _placeholder_url(u) else None
        except (SelectorsError, KeyError, TypeError):
            url = None
    elif not url.startswith("https://") or "@" in (urlsplit(url).netloc or ""):
        raise Spat4Error("--url は https:// の受付の URL(ID などを入れない)")
    path = guard.bet_dir(root) / PROBE_DIR / f"{now().strftime('%Y%m%d-%H%M%S')}.json"
    pages: list[dict] = []
    with (driver_factory or PlaywrightDriver)(headless=False, timeout_ms=60000) as d:
        if url:
            d.goto(url)
            out("開いた窓で、ご自身でログインしてください(値はこの記録に入りません)。")
        else:
            out("開いた窓のアドレス欄に受付の URL を入れ、ご自身でログインしてください。")
        out("画面ごとに、ここで Enter(画面の名前を打ってから Enter でもよい)。q で終わる。投票の確定のボタンは押さない。")
        while True:
            try:
                a = ask(f"[{len(pages) + 1}] Enter で記録 / q で終わる: ")
            except EOFError:
                break
            if a.strip().lower() == "q":
                break
            snap = clean_snapshot(d.snapshot())
            pages.append({"n": len(pages) + 1, "at": guard.iso(now()), "label": _text(a.strip(), 20), **snap})
            _write_json(path, {"note": "phase212 probe。欄の tag・name・id・type とボタンの文言(20 字まで)だけ。"
                                       "値・本文・題・URL は無い。数字の列・額・英字と数字の混ざる列は伏せた。"
                                       "リンクの文言は英字・数字の無い短い言葉だけ。", "pages": pages})
            nf = sum(len(x["fields"]) for x in snap["frames"])
            nb = sum(len(x["buttons"]) for x in snap["frames"])
            out(f"{len(pages)} 画面目を記録した(欄 {nf}・ボタン {nb})")
    return path if pages else None


# ---- 入口(ユーザーが動かす) ----------------------------------------------------------------------
def status(root: Path, day: str) -> dict:
    """門の各項目の有無(秘密の値は出さない。秘密が戻せるかは cred.py status)。"""
    cfg = guard.load_cfg(root)
    missing, cap, _ = gate(root, day, cfg)
    stop = guard.stop_reason(root)
    try:
        used = guard.spent(guard.read_rows(root, day))
    except guard.LedgerError:
        used = "記録が読めない"
    try:
        sels, sha = load_selectors(root)
        probs = problems(sels)
    except SelectorsError:
        sha, probs = None, ["unreadable"]
    return {"日": f"{day[:4]}-{day[4:6]}-{day[6:8]}", "本番になる": not missing and stop is None,
            "欠けている物": [explain(m) for m in missing], "arm の 1 日の上限": cap,
            "秘密の登録": cred.cred_path(root).exists(), "止めの印": stop, "lock": guard.lock_path(root).exists(),
            "選び方": {"仮": "provisional" in probs, "形の問題": [p for p in probs if p != "provisional"],
                     "verified": verified_ok(root, sha), "sha256": sha[:12] if sha else None},
            "使った額": used, "1 日の天井": cfg["day_max"]}


def arm(root: Path, day: str, day_cap: int, now) -> Path:
    cfg = guard.load_cfg(root)
    ymd = guard.parse_day(day)
    if not (isinstance(day_cap, int) and guard.UNIT <= day_cap <= cfg["day_max"] and day_cap % guard.UNIT == 0):
        raise Spat4Error(f"1 日の上限は 100〜{cfg['day_max']:,} 円の 100 円単位(config/nar_bet.json の day_max)")
    p = arm_path(root, ymd)
    _write_json(p, {"date": ymd, "day_cap": day_cap, "at": guard.iso(now())})
    return p


def verify(root: Path = ROOT, *, ask=input, isatty=None, out=print, now=None) -> bool:
    """選び方を確かめたと記録する(対話の端末で VERIFY と打ったときだけ)。仮・形の違う選び方は記録しない。"""
    now = now or (lambda: datetime.now(JST))
    if not (isatty or sys.stdin.isatty)():
        out("対話の端末でだけ記録する(VERIFY と打つ)。記録しない。")
        return False
    sels, sha = load_selectors(root)
    probs = problems(sels)
    if probs:
        out("記録しない(仮のまま・形が違う): " + ", ".join(probs))
        return False
    out(f"config/spat4_selectors.json の sha256 {sha[:12]}…")
    for name in SCREENS + (("login_pin",) if "login_pin" in sels else ()):
        out(f"  {name}: 印 {len(sels[name]['marks'])} 個" + (f"・frame {sels[name]['frame']}" if sels[name].get("frame") else ""))
    out(f"  確認の画面で比べる項目: {'・'.join(ITEMS)}")
    out("SPAT4 の画面(probe の記録)と照らして正しいと確かめたときだけ VERIFY と打つ(ほかは取りやめ)。")
    try:
        a = ask("> ")
    except EOFError:
        a = ""
    if a.strip() != "VERIFY":
        out("記録しない。")
        return False
    _write_json(verified_path(root), {"sha256": sha, "at": guard.iso(now())})
    out("記録した。選び方を直したら、もう一度 verify するまで本番の門は閉じる。")
    return True


def _day(s: str) -> str:
    try:
        return guard.parse_day(s)
    except ValueError:
        raise Spat4Error("日付の形が違う(YYYY-MM-DD)") from None


def describe(r: dict) -> str:
    line = f"{STATUS_NAMES.get(r['status'], r['status'])}: {r.get('key')}"
    if r["reasons"]:
        line += " / " + " / ".join(explain(c) for c in r["reasons"])
    if r.get("stop_failed"):
        line += ("\n止めの印を作れなかった(ディスクの空きなど)。次の投票をしないで、SPAT4 の照会で確かめる"
                 "(この起動の残りの買い目は押していない)。")
    elif r.get("stop"):
        line += "\n止めの印を作った。SPAT4 の照会で確かめてから data/nar_bet/STOP を消す。"
    return line


def main(argv: list[str] | None = None, *, root: Path = ROOT, now=None, driver_factory=None, load_secrets=None,
         ask=input, isatty=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="門の各項目の有無(秘密の値は出さない)")
    c.add_argument("--date")
    a = sub.add_parser("arm", help="その日を本番にしうる(ユーザーが起動)")
    a.add_argument("--date", required=True)
    a.add_argument("--day-cap", type=int, required=True, help="1 日の上限(円、100 円単位、天井以下)")
    d = sub.add_parser("disarm")
    d.add_argument("--date", required=True)
    sub.add_parser("verify", help="選び方を確かめたと記録する(VERIFY と打つ)")
    p = sub.add_parser("probe", help="窓で自分でログインし、各画面の欄の名前を記録する")
    p.add_argument("--url", help="受付の URL(無ければ窓のアドレス欄に自分で入れる)")
    b = sub.add_parser("buy", help="1 件を手で(門が閉じていれば dry)")
    b.add_argument("--date", required=True)
    b.add_argument("--race", required=True, help="地方の race_id 12 桁")
    b.add_argument("--type", required=True, help="TANSYO・FUKUSHO・UMAREN・WIDE・UMATAN・SANRENPUKU・SANRENTAN(馬連などでも可)")
    b.add_argument("--num", required=True, help="馬番 3-5")
    b.add_argument("--amount", type=int, required=True, help="円(100 円単位)")
    b.add_argument("--post", help="発走 HH:MM(手元の JSON に無いとき)")
    b.add_argument("--hide", action="store_true", help="窓を出さない")
    args = ap.parse_args(argv)
    if isinstance(now, datetime):
        fixed = now
        now = lambda: fixed  # noqa: E731
    t = now or (lambda: datetime.now(JST))
    try:
        if args.cmd == "check":
            day = _day(args.date) if args.date else t().strftime("%Y%m%d")
            print(json.dumps(status(root, day), ensure_ascii=False, indent=1))
        elif args.cmd == "arm":
            ymd = _day(args.date)
            arm(root, ymd, args.day_cap, t)
            missing = gate(root, ymd, guard.load_cfg(root))[0]
            print(f"{ymd} の SPAT4 の arm を作った(1 日 {args.day_cap:,} 円まで)。止めるのは disarm か data/nar_bet/STOP。")
            print("本番になる" if not missing else "まだ dry: " + " / ".join(explain(m) for m in missing))
            print("SPAT4 側の 1 日の設定上限額も別に決めておく(二重の歯止め)。")
        elif args.cmd == "disarm":
            ymd = _day(args.date)
            arm_path(root, ymd).unlink(missing_ok=True)
            print(f"{ymd} の SPAT4 は買わない(dry)")
        elif args.cmd == "verify":
            return 0 if verify(root, ask=ask, isatty=isatty, now=t) else 1
        elif args.cmd == "probe":
            path = probe(root, url=args.url, driver_factory=driver_factory, ask=ask, now=t)
            print(f"記録した: {path.relative_to(root)}" if path else "記録なし")
        else:
            ymd = _day(args.date)
            if args.post:
                post = manual.hm_to_dt(ymd, args.post)
                if post is None:
                    raise Spat4Error("--post は HH:MM")
            else:
                post = manual.post_from_files(root, ymd, args.race)
            bet = guard.Bet(ymd, args.race, manual.TYPE_ALIASES.get(args.type, args.type), manual.parse_numbers(args.num),
                            args.amount, "spat4", "spat4", post)
            res = place([bet], root=root, now=t, driver_factory=driver_factory, load_secrets=load_secrets,
                        headless=args.hide)
            for r in res:
                print(describe(r))
            return 0 if all(r["status"] in ("ok", "dry") for r in res) else 1
    except (Spat4Error, SelectorsError, manual.ManualError, guard.ConfigError, guard.LedgerError, guard.LockBusy) as e:
        print(f"できない: {e}")
        return 1
    except Exception as e:  # noqa: BLE001  値が混ざりうるので型の名前だけ
        print(f"できない(例外 {type(e).__name__})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
