"""phase212 通知の見張り(設計 reports/phase212_notify_bet_design.md 3 章)。

読むだけ: DB・launcher の日のログ・購入の lock・止めの印に触らず、外のサイトも見ない(条件のモジュールの約束)。
  uv run python scripts/notify/watch.py once --dry    送るはずの文を出すだけ(状態を書かない・秘密を戻さない)
  uv run python scripts/notify/watch.py once          1 回だけ見て送る(見張りが動いている間はしない)
  .venv\\Scripts\\pythonw.exe scripts\\notify\\watch.py run   常駐(タスク keiba-notify から、窓なし)

run は 30 秒ごとに回り、運用(ops)は 5 分・購入(bets)は 30 秒・期日(schedule)は 1 分ごとに見て、待ち行列も送り直す。
自分の lock(logs/notify/watch.lock)で二重に動かない。config/notify.json の enabled が true でなければすぐ終わる
(動いている間に false にすれば次の回で終わる)。enabled が true でない間の once は dry と同じ(状態を進めない)。
動いている間に config/notify.json が読めなくなった(書き損じ)ときは、前の回の設定のまま続け、3 回続いたら
warning の重さで 1 回知らせる(読めるようになったらもう 1 回)。値の型の誤りは既定に戻す(send.fix_types)。
状態(state.json)が書けなかった回は、その状態を手元に持って次の回に使う(同じ知らせを毎回送り直さない)。
条件のモジュールが例外を出しても続け、3 回続いたら warning の重さで 1 回知らせる(戻ったらもう 1 回)。
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import send, state  # noqa: E402

try:
    import msvcrt
except ImportError:  # Windows の外(テスト用)
    msvcrt = None
    import fcntl

MODULES = ("ops", "bets", "schedule")
NAMES = {"ops": "運用の見回り", "bets": "購入の見回り", "schedule": "期日の見回り"}
ERR_AFTER = 3
SLACK_SEC = 2  # 30 秒ごとの回の少しの遅れを許す


def _dir(root: Path) -> Path:
    return root / "logs" / "notify"


def _say(text: str) -> None:
    try:
        print(text)
    except Exception:  # noqa: BLE001 pythonw では出す先が無い
        pass


def _note(root: Path, e: BaseException) -> None:
    """回の外の例外を型の名前だけ残す(文には URL が入りうる)。"""
    try:
        _dir(root).mkdir(parents=True, exist_ok=True)
        with open(_dir(root) / "watch.log", "a", encoding="utf-8") as f:
            f.write(f"{state.iso(state.naive())} {type(e).__name__}\n")
    except OSError:
        pass


def _check_fn(name: str):
    return importlib.import_module(f"notify.{name}").check


def _event(e) -> state.Event | None:
    """state.Event か、同じ欄を持つ物(条件のモジュールの代わりの型)を state.Event に。ほかは捨てる。"""
    if isinstance(e, state.Event):
        return e
    try:
        return state.Event(str(e.cond), str(e.target), e.bad, str(e.level), str(e.text),
                           getattr(e, "recover_text", None), bool(getattr(e, "night_sound", False)),
                           getattr(e, "every", None))  # phase280 の送り直しの間隔も写す
    except AttributeError:
        return None


def _due(st: dict, name: str, now: datetime, sec: float) -> bool:
    last = state.parse(st["last_run"].get(name))
    return last is None or last > now or now - last >= timedelta(seconds=max(0.0, sec - SLACK_SEC))


def _inner_errors(mem: dict) -> str | None:
    """条件のモジュールが中で飲み込んだ失敗(mem["errors"] = {条件: 例外の型の名前})。無ければ None。"""
    e = mem.get("errors")
    if not isinstance(e, dict) or not e:
        return None
    return ",".join(f"{k}:{v}" for k, v in sorted(e.items(), key=lambda kv: str(kv[0])))[:200]


def _gather(root: Path, now: datetime, cfg: dict, st: dict, gate: bool, checks: dict | None) -> list:
    """条件のモジュールを呼ぶ。例外は数えて続ける。モジュールの中で飲み込んだ失敗(mem["errors"])も同じに数える
    (ops・bets は 1 つの条件の失敗で他を止めないため、例外を外に出さない)。"""
    events = []
    secs = cfg["intervals_sec"]
    for name in MODULES:
        sec = float(secs.get(name, state.DEFAULTS["intervals_sec"][name]))
        if gate and not _due(st, name, now, sec):
            continue
        mem = st["mem"].get(name)
        if not isinstance(mem, dict):
            mem = st["mem"][name] = {}
        err = st["errors"].get(name) if isinstance(st["errors"].get(name), dict) else {}
        try:
            fn = (checks or {}).get(name) or _check_fn(name)
            got = [x for x in map(_event, fn(root, now, cfg, mem) or []) if x is not None]
        except Exception as e:  # noqa: BLE001 条件の例外で見張りを止めない
            fail, partial = type(e).__name__, False
        else:
            events += got
            fail, partial = _inner_errors(mem), True
        if fail:
            n = (err.get("n") if isinstance(err.get("n"), int) else 0) + 1
            st["errors"][name] = {"n": n, "type": fail, "at": state.iso(now)}
            if n >= ERR_AFTER:
                what = f"見張りの一部({NAMES[name]})" + ("で、条件の一部" if partial else "")
                events.append(state.Event("watch", name, True, "warning", f"{what}が {n} 回続けて失敗しています。"))
        elif err:
            st["errors"].pop(name, None)
            events.append(state.Event("watch", name, False, "warning", "",
                                      recover_text=f"見張りの一部({NAMES[name]})が戻りました。"))
        st["last_run"][name] = state.iso(now)
    return events


def once(root: Path = ROOT, now: datetime | None = None, *, dry: bool = False, http=None,
         checks: dict | None = None, peek: dict | None = None, cfg: dict | None = None, carry: dict | None = None,
         extra: list | None = None) -> list[send.Message]:
    """1 回見て送る。dry(と enabled が true でない間)は送らず、状態・待ち行列・記録を書かず、秘密を戻さない。
    checks は {名前: check} の差し込み(テスト用。無ければ notify.<名前>.check)。
    peek に dict を渡すと、この回の後の状態(次のまとめに積んだ物など)を写す(dry の表示用。書かない)。
    cfg は設定の差し込み(run が、読めなくなった回に前の設定を渡す)。extra は足す Event(run の設定の読めなさ)。
    carry は run が回をまたいで持つ dict: 状態が書けなかった回の状態を carry["st"] に置き、次の回はそれを使う。"""
    now = state.naive(now)
    cfg = state.complete(cfg if cfg is not None else send.load_cfg(root))
    dry = dry or cfg.get("enabled") is not True
    held = carry.pop("st", None) if carry is not None and not dry else None
    st = held if isinstance(held, dict) else state.load_state(root)
    events = _gather(root, now, cfg, st, not dry, checks) + list(extra or [])
    msgs, st = state.apply(events, st, now, cfg)
    if peek is not None:
        peek.update(st)
    if dry:
        return msgs
    for m in msgs:
        send.notify(m, root=root, now=now, http=http, cfg=cfg)
    send.flush_outbox(root=root, now=now, http=http, cfg=cfg)
    try:
        state.save_state(root, st)
    except Exception:
        if carry is not None:
            carry["st"] = st  # 送った分は進めた状態を手元に持つ(次の回に同じ知らせを送り直さない)
        raise
    return msgs


# ---- 常駐 ---------------------------------------------------------------------------------------
def acquire(root: Path = ROOT):
    """自分の lock(先頭の 1 バイトをロック。プロセスが終われば解ける)。取れなければ None。"""
    p = _dir(root) / "watch.lock"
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
    try:
        (p.parent / "watch.pid").write_text(f"{os.getpid()} {state.iso(state.naive())}\n", encoding="utf-8")
    except OSError:
        pass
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


CFG_BAD_AFTER = 3


def run(root: Path = ROOT, *, sleep=time.sleep, clock=None, max_loops: int | None = None, http=None,
        checks: dict | None = None) -> int:
    """常駐。enabled が true でなければすぐ終わる。sleep・clock・max_loops はテスト用。"""
    if send.load_cfg(root).get("enabled") is not True:
        _say("enabled が true でないので、見張りは動かずに終わります。")
        return 0
    h = acquire(root)
    if h is None:
        _say("見張りは既に動いています。")
        return 13
    try:
        loops, last, bad = 0, None, 0
        carry: dict = {}
        while True:
            raw = send.read_cfg(root)
            if raw is None and last is not None:  # 書き損じ: 前の回の設定のまま続ける(黙って終わらない)
                cfg, bad = last, bad + 1
            else:
                cfg, bad = state.complete(send.complete(raw)), 0
                if cfg.get("enabled") is not True:
                    break
                last = cfg
            note = state.Event("watch", "config", bad >= CFG_BAD_AFTER, "warning",
                               "通知の設定(config/notify.json)が読めません。前の設定のまま見張りを続けています。直してください。",
                               "通知の設定が読めるようになりました。")
            try:
                once(root, clock() if clock else None, http=http, checks=checks, cfg=cfg, carry=carry, extra=[note])
            except Exception as e:  # noqa: BLE001 1 回の失敗で常駐を止めない
                _note(root, e)
            loops += 1
            if max_loops is not None and loops >= max_loops:
                break
            try:
                sec = max(5.0, float(cfg["intervals_sec"].get("watch", 30)))
            except (TypeError, ValueError):
                sec = 30.0
            sleep(sec)
    finally:
        release(h)
    return 0


# ---- 命令 ---------------------------------------------------------------------------------------
def _show(msgs: list[send.Message], root: Path, pile: list | None = None, debug: list | None = None) -> None:
    """送るはずの文と、次のまとめに積んだ物(静かな時間の warning・info の重さ)と、送らない debug(dry の表示だけ)。"""
    pile = [x for x in (pile or []) if isinstance(x, dict) and isinstance(x.get("text"), str)]
    debug = [x for x in (debug or []) if isinstance(x, dict) and isinstance(x.get("text"), str)]
    if not msgs:
        _say("今すぐ送る物はありません。" if pile or debug else "送る物はありません。")
    cfg = send.load_cfg(root)
    for m in msgs:
        tag = send.level_of(m.level).upper()
        line = "・LINE にも" if "line" in send.planned(m, cfg) else ""
        _say(f"--- {tag}{'・音なし' if m.silent else ''}{line}\n{send.tagged(m.level, m.text)}")
    for title, xs in ((f"次のまとめ(朝 7:30・夜 22:30)に載る物 {len(pile)} 件", pile),
                      (f"送らない DEBUG(記録にだけ残す){len(debug)} 件", debug)):
        if not xs:
            continue
        _say("--- " + title)
        for x in xs[:10]:
            _say("・" + x["text"])
        if len(xs) > 10:
            _say(f"ほか {len(xs) - 10} 件")


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("once")
    o.add_argument("--dry", action="store_true", help="送るはずの文を出すだけ")
    sub.add_parser("run")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return run(root)
    if args.dry or send.load_cfg(root).get("enabled") is not True:
        if not args.dry:
            _say("enabled が true でないので、dry と同じく文を出すだけにします。")
        peek: dict = {}
        before = len(state.load_state(root).get("debug") or [])
        msgs = once(root, dry=True, peek=peek)
        _show(msgs, root, peek.get("digest"), (peek.get("debug") or [])[before:])
        return 0
    h = acquire(root)
    if h is None:
        _say("見張りが動いているので once はしません(--dry なら出せます)。")
        return 13
    try:
        _show(once(root), root)
    finally:
        release(h)
    return 0


if __name__ == "__main__":
    import no_window  # 画面なし(pythonw)のこのプロセスから起こす子に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
