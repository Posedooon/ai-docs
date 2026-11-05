"""phase212 A: 地方を手で買う(設計 reports/phase212_notify_bet_design.md 5 章)。

買い目を 1 つ入れると、守り(guard.py: 上限・同じ鍵・STOP・締切)を通して記録し、「【手で買う】」を普通の重さで通知する。
買うのはユーザー(SPAT4 か即PAT の地方の画面で)。買ったら done、やめたら skip を記録する(記録しないままの分も使った額に数える)。
手で買う時間を見込み、締切の manual_margin_sec(既定 300 秒)前を過ぎた買い目は受けない。
  uv run python scripts/nar_bet/manual.py plan --date 2026-11-05 --race 202644110511 --type UMAREN --num 3-5 --amount 500 --route spat4 [--post 20:15]
  uv run python scripts/nar_bet/manual.py done --id <id>    |  skip --id <id>    |  list [--date 2026-11-05]
発走時刻は --post が無ければ DB を開かずに読める手元の JSON(今はばんえいの計画 logs/banei_odds/plan_<日>.json だけ)から探す。
買い目を作る買い方はまだつながない(R4 の基準と直前オッズの試しの後)。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import guard  # noqa: E402

JST = guard.JST
POST_FILES = ("logs/banei_odds/plan_{day}.json",)  # {"races": {race_id: {"post": "HH:MM"}}}。書き手は置き換えで書く
TYPE_ALIASES = {v: k for k, v in guard.TYPE_NAMES.items()} | {"三連複": "SANRENPUKU", "三連単": "SANRENTAN"}
STATUS_NAMES = {"planned": "未記録", "done": "買った", "skip": "やめた", "ok": "受け付けた", "unknown": "買えたか分からない",
                "dry": "試し(買わない)", "refused": "断った", "pending": "結果なし"}


class ManualError(ValueError):
    pass


def parse_numbers(s: str) -> tuple[int, ...]:
    """「3-5」「3,5」「3 5」→ (3, 5)。"""
    parts = [x for x in re.split(r"[-,\s]+", s.strip()) if x]
    if not parts or not all(x.isdigit() for x in parts):
        raise ManualError("馬番は 3-5 の形で入れる")
    return tuple(int(x) for x in parts)


def hm_to_dt(ymd: str, hm: str | None) -> datetime | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (hm or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return datetime(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]), int(m.group(1)), int(m.group(2)), tzinfo=JST)


def post_from_files(root: Path, ymd: str, race_id: str) -> datetime | None:
    """DB を開かずに読める手元の JSON から発走時刻。無ければ None(推測で埋めない)。"""
    day = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
    for rel in POST_FILES:
        try:
            obj = json.loads((Path(root) / rel.format(day=day)).read_text(encoding="utf-8"))
            t = hm_to_dt(ymd, obj["races"][race_id]["post"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if t is not None:
            return t
    return None


def message_text(row: dict) -> str:
    """通知の文(1 行)。場・R・券種・組番・金額・締切・買う口だけ(id・受付番号・秘密は入れない)。"""
    return f"【手で買う】{guard.label(row)} 締切 {row['deadline'][11:16]}({guard.ROUTES[row['route']]})"


def notify_default(text: str, level: str, key: str, root: Path = ROOT):
    """notify.send に渡す(遅い import: 通知の部品が無い・壊れていても記録は残る)。通知の設定と記録も同じ root の物。"""
    from notify import send

    return send.notify(send.Message(text=text, level=level, key=key), root=Path(root))


def _send(fn, text: str, key: str) -> str:
    """通知を 1 回。sent・dry・not_sent・failed(例外は型も持たない。記録は既に残っている)。"""
    try:
        res = fn(text, "warning", key)  # 手買いの予定(締切つきなので急ぎへ。11/05 の 4 段階)
    except Exception:  # noqa: BLE001
        return "failed"
    res = res or []
    if any(getattr(r, "ok", False) and not getattr(r, "dry", False) for r in res):
        return "sent"
    if any(getattr(r, "dry", False) for r in res):
        return "dry"
    return "not_sent"


def _refused(reasons: list[str]) -> dict:
    return {"ok": False, "reasons": reasons, "intent": None, "text": None, "notified": None}


def plan(root: Path = ROOT, *, day: str, race_id: str, bet_type: str, numbers, amount: int, route: str,
         post: str | None = None, now: datetime | None = None, notify=None) -> dict:
    """守りを通して記録し(mode manual・live false・結果は書かない=未記録)、「【手で買う】」を通知する。
    戻り値 {"ok", "reasons", "intent", "text", "notified"}。断ったときは記録も通知もしない。"""
    now = now or datetime.now(JST)
    try:
        ymd = guard.parse_day(day)
    except ValueError:
        return _refused(["bad_date"])
    if post:
        t = hm_to_dt(ymd, post)
        if t is None:
            return _refused(["bad_post"])
    else:
        t = post_from_files(root, ymd, race_id)
    bet = guard.Bet(ymd, race_id, TYPE_ALIASES.get(bet_type, bet_type), tuple(numbers), amount, route, "manual", t)
    try:
        cfg = guard.load_cfg(root)
    except guard.ConfigError:
        return _refused(["bad_config"])
    try:
        with guard.locked(root):
            if guard.stop_reason(root) is not None:
                return _refused(["stop"])
            try:
                rows = guard.read_rows(root, ymd)
            except guard.LedgerError:
                return _refused(["ledger_broken"])
            why = guard.check(bet, rows, now=now, cfg=cfg)
            if why:
                return _refused(why)
            try:
                row = guard.write_intent(root, bet, cfg=cfg, now=now, live=False)
            except (OSError, guard.LedgerError):
                return _refused(["ledger_write_failed"])  # 書けなければ知らせない(買わせない)
    except guard.LockBusy:
        return _refused(["lock"])
    text = message_text(row)
    fn = notify or (lambda t, lv, k: notify_default(t, lv, k, root=root))
    return {"ok": True, "reasons": [], "intent": row, "text": text, "notified": _send(fn, text, "M0:" + row["key"])}


def _find(rows: list[dict], ident: str) -> dict:
    """id(全部か、日の後ろの頭 4 文字以上。「YYYYMMDD-」は付けても付けなくてもよい)で intent を 1 つ。"""
    tail = ident.split("-", 1)[1] if re.match(r"^\d{8}-", ident) else ident
    hits = [r for r in rows if r.get("kind") == "intent" and len(tail) >= 4 and r["id"].split("-", 1)[-1].startswith(tail)]
    if len(hits) != 1:
        raise ManualError("その id の記録が無い" if not hits else "id が複数に当たる(もっと長く入れる)")
    return hits[0]


def mark(root: Path, ident: str, status: str, *, day: str | None = None, now: datetime | None = None) -> dict:
    """手買いの intent に done(買った)か skip(やめた)を記録する。"""
    if status not in ("done", "skip"):
        raise ManualError("done か skip")
    now = now or datetime.now(JST)
    ymd = ident[:8] if re.match(r"^\d{8}-", ident) else (guard.parse_day(day) if day else now.strftime("%Y%m%d"))
    with guard.locked(root):
        rows = guard.read_rows(root, ymd)
        r = _find(rows, ident)
        if r.get("mode") != "manual":
            raise ManualError("手買いの記録でない(自動の結果は spat4 が書く)")
        last = guard.last_status(rows)
        if r["id"] in last:
            raise ManualError(f"もう記録がある({STATUS_NAMES.get(last[r['id']], last[r['id']])})")
        return guard.write_result(root, r["id"], status, date=ymd, now=now, stop_on_fail=False)


def summary(root: Path, ymd: str) -> list[str]:
    """その日の記録の要約(受付番号・生の行は出さない)。"""
    cfg = guard.load_cfg(root)
    rows = guard.read_rows(root, ymd)
    last = guard.last_status(rows)
    intents = [r for r in rows if r.get("kind") == "intent"]
    out = [f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]} の記録 {len(intents)} 件、使った額 {guard.spent(rows):,} 円"
           f"(1 日の天井 {cfg['day_max']:,} 円)"]
    for r in intents:
        who = "手" if r.get("mode") == "manual" else ("自動・本番" if r.get("live") else "自動")
        st = guard.status_of(r, last)
        out.append(f"  {r['id']}  {guard.label(r)} 締切 {str(r.get('deadline', ''))[11:16]} "
                   f"{guard.ROUTES.get(r.get('route'), r.get('route'))}・{who}  {STATUS_NAMES.get(st, st)}")
    stop = guard.stop_reason(root)
    if stop is not None:
        out.append(f"止めの印あり({stop})。確かめてから data/nar_bet/STOP を消す")
    return out


def main(argv: list[str] | None = None, *, root: Path = ROOT, now: datetime | None = None, notify=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--date", required=True)
    p.add_argument("--race", required=True, help="地方の race_id 12 桁")
    p.add_argument("--type", required=True, help="TANSYO・FUKUSHO・UMAREN・WIDE・UMATAN・SANRENPUKU・SANRENTAN(単勝などでも可)")
    p.add_argument("--num", required=True, help="馬番 3-5")
    p.add_argument("--amount", type=int, required=True, help="円(100 円単位)")
    p.add_argument("--route", required=True, choices=sorted(guard.ROUTES))
    p.add_argument("--post", help="発走 HH:MM(手元の JSON に無いとき)")
    for name in ("done", "skip"):
        s = sub.add_parser(name)
        s.add_argument("--id", required=True)
        s.add_argument("--date")
    lp = sub.add_parser("list")
    lp.add_argument("--date")
    args = ap.parse_args(argv)
    t = now or datetime.now(JST)
    try:
        if args.cmd == "plan":
            res = plan(root, day=args.date, race_id=args.race, bet_type=args.type, numbers=parse_numbers(args.num),
                       amount=args.amount, route=args.route, post=args.post, now=t, notify=notify)
            if not res["ok"]:
                print("受けない: " + " / ".join(guard.explain(c) for c in res["reasons"]))
                return 1
            note = {"sent": "通知を送った", "dry": "通知は送らない設定(dry の記録だけ)", "not_sent": "通知は送れなかった",
                    "failed": "通知は送れなかった"}[res["notified"]]
            print(f"記録した({res['intent']['id']})。{note}。\n{res['text']}\n買ったら done --id、やめたら skip --id")
        elif args.cmd in ("done", "skip"):
            r = mark(root, args.id, args.cmd, day=args.date, now=t)
            print(f"{r['id']} を「{STATUS_NAMES[args.cmd]}」と記録した")
        else:
            ymd = guard.parse_day(args.date) if args.date else t.strftime("%Y%m%d")
            print("\n".join(summary(root, ymd)))
    except guard.LockBusy:
        print("受けない: " + guard.explain("lock"))
        return 1
    except guard.LedgerError:
        print("受けない: " + guard.explain("ledger_broken"))
        return 1
    except guard.ConfigError:
        print("受けない: " + guard.explain("bad_config"))
        return 1
    except (ManualError, ValueError) as e:
        print(f"受けない: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
