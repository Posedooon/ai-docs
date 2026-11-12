"""phase271 評価の順番の表を確かめる道具(設計 reports/phase271_eval_order_design.md D4〜D6・D10)。

表の正は config/eval_order.json(1 行 = 1 評価。付録 A・B・F を写した物、D3)。固定の道具は変えず、外から確かめるだけ
(scripts/forward_guard.py と同じ形)。評価そのものは動かさない: --run は見た証拠を書いてから、動かすコマンドを出すだけ。

読む物はこれだけ(D5):
  ① ファイルの有無(済みの証拠・道具) ② 台帳 reports/oos_ledger.md と研究方針 reports/research_policy.md の印の文字
  ③ 今日の日付 ④ H006 の 1 回目の出力の verdict の先頭の語(終わり・2 回目へ・分からないの 3 つに畳み、語そのものは出さない)
  ⑤ keiba_extra.db の大きさと更新時刻(os.stat だけで DB は開かない。check p95 --run・check v3 --run の証拠の記録にだけ書く、N3)
ほかの出力の中身・成績の値は読まない。証拠の記録(reports/eval_order_logs/<id>_<時刻>.json)に書くのは、
時刻・通ったか・コマンドの文・パス・有無・印の文字・⑤ だけ(成績の値と判定の語は書かない)。
h006_2 は、1 回目の判定の語が「合格」「逆向き」なら済み扱いの行が無くても「行わない」(D6)。

台帳の印(D10): 固定の道具は「台帳にその文字があるか」だけを見るので、説明文に 1 回出ているだけでも通ってしまう。
check --run は、自分の開始の行の印の出現数が表の ledger_baseline より多いときだけ「開始の行が足された」と読む。
済み扱い・済み・同値で移したの行は、実在の id と日付まで含めた形(設計 4.1 の正規表現)に合う物だけを数える。
件数で動く行(表の counts がある行)の件数は数えない(各設計の counts で数える)。日付でも止めない。

使い方:
  uv run python scripts/eval_order.py status            一覧(済み・行わない・開けられる・まだ・件数待ち と理由)
  uv run python scripts/eval_order.py check <id>        前提がそろったか(通ったら、台帳に開始の行を書いてコミット → --run)
  uv run python scripts/eval_order.py check <id> --run  前提と開始の行が新しく足されたことを確かめ、証拠を書いてからコマンドを出す
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TABLE = Path("config") / "eval_order.json"
LEDGER = Path("reports") / "oos_ledger.md"
POLICY = Path("reports") / "research_policy.md"
LOG_DIR = Path("reports") / "eval_order_logs"
CMD = "uv run python scripts/"
H006_FIRST, H006_SECOND, V4_LAST = "h006_1", "h006_2", "v4_3"
EXTRA_DB = Path("keiba_extra.db")
EXTRA_DB_ROWS = ("p95", "v3")  # D5 ⑤(N3): この 2 つの --run の証拠にだけ keiba_extra.db の大きさと更新時刻を書く

# H006 の 1 回目の判定の語(scripts/track_bias_check.py の forward_verdict が返す文の先頭の語を写した。
# あちらは定数ではなく文の中の語)。知らない語・読めないファイルは「終わっていない」側に読む(D5 ④)
H006_CLOSED_WORDS = ("合格", "逆向き")
H006_ROUND2_WORDS = ("判定できない", "判定不能")

WAIVE_REASONS = ("登録どおり行わない", "期限切れ")  # 済み扱いの理由(D6)
DONE_LINE_IDS = ("alloc", "review1", "review2", "tana")  # 出力のファイルが無い行(「済み」の行で済みにする、D6)
NEED_KINDS = ("date", "done", "done_or_moved", "tool", "ledger", "policy", "h006_closed", "h006_round2", "v4_closed")
SKIPPED = ("decided", "waived")  # 「行わない」になる済み方(H006 の 1 回目の決着・済み扱いの行)
STATE_ORDER = ("開けられる", "まだ", "件数待ち", "済み", "行わない")


class TableError(ValueError):
    """表(config/eval_order.json)の形の誤り。"""


def parse_need(s: str) -> tuple[str, str]:
    kind, _, arg = s.partition(":")
    return kind, arg


def _alt(ids) -> str:
    return "|".join(re.escape(x) for x in sorted(ids, key=len, reverse=True))


def _is_day(s) -> bool:
    try:
        date.fromisoformat(s)
        return True
    except (TypeError, ValueError):
        return False


def _deps(kind: str, arg: str) -> list[str]:
    """need が頼る行の id(循環の確かめと並びの日付に使う)。"""
    return {"done": [arg], "done_or_moved": [arg], "h006_closed": [H006_FIRST, H006_SECOND],
            "h006_round2": [H006_FIRST], "v4_closed": [V4_LAST]}.get(kind, [])


def load_table(path: Path) -> dict:
    """表を読み、形を確かめる(無い id・循環・印と基準の数の食い違いがあれば TableError)。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw["rows"]
    by: dict[str, dict] = {}
    bad: list[str] = []
    for r in rows:
        rid = r.get("id")
        if not rid or rid in by:
            bad.append(f"id が空か重なる: {rid!r}")
        by[rid] = r
    for need_id in (H006_FIRST, H006_SECOND, V4_LAST):
        if need_id not in by:
            bad.append(f"表に {need_id} が無い")
    for r in rows:
        rid, needs = r.get("id"), r.get("needs", [])
        kinds = [parse_need(n)[0] for n in needs]
        for n in needs:
            kind, arg = parse_need(n)
            if kind not in NEED_KINDS:
                bad.append(f"{rid}: 知らない needs の形 {n!r}")
            if kind in ("done", "done_or_moved") and arg not in by:
                bad.append(f"{rid}: 表に無い id を指す {n!r}")
            if kind == "ledger" and arg != r.get("ledger_mark"):
                bad.append(f"{rid}: ledger の印が ledger_mark と違う {n!r}")
            if kind == "policy" and not arg:
                bad.append(f"{rid}: policy の印が空")
        if ("date" in kinds) != _is_day(r.get("date")):
            bad.append(f"{rid}: date の need と date の日付が合わない")
        if r.get("counts") and "date" in kinds:
            bad.append(f"{rid}: 件数で動く行に date の need がある")
        if r.get("ledger_mark"):
            base = r.get("ledger_baseline")
            if "ledger" not in kinds or not isinstance(base, int) or isinstance(base, bool) or base < 0:
                bad.append(f"{rid}: ledger_mark があるのに ledger の need か基準の数が無い")
        elif "ledger" in kinds:
            bad.append(f"{rid}: ledger の need があるのに ledger_mark が無い")
    color: dict[str, int] = {}

    def visit(rid: str, path: list[str]) -> None:
        color[rid] = 1
        for n in by[rid].get("needs", []):
            for d in _deps(*parse_need(n)):
                if d not in by:
                    continue
                if color.get(d) == 1:
                    bad.append("循環: " + " → ".join(path + [d]))
                elif color.get(d) is None:
                    visit(d, path + [d])
        color[rid] = 2

    for rid in by:
        if color.get(rid) is None:
            visit(rid, [rid])
    if bad:
        raise TableError("; ".join(bad))
    return {"rows": rows, "by": by, "order": {r["id"]: i for i, r in enumerate(rows)}}


def parse_lines(ledger: str, table: dict) -> dict[str, dict[str, str]]:
    """台帳の phase271 の行(設計 4.1 の形)。id → 一致した印の文字。日付が暦に無い行は数えない。"""
    rows = table["rows"]
    forms = {
        "waived": [r["id"] for r in rows if r.get("waivable")],
        "done": [x for x in DONE_LINE_IDS if x in table["by"]],
        "moved": [r["id"] for r in rows],
    }
    pats = {
        "waived": lambda alt: rf"phase271 済み扱い: ({alt}) 理由=({_alt(WAIVE_REASONS)}) ユーザーの決定=(\d{{4}}-\d{{2}}-\d{{2}})",
        "done": lambda alt: rf"phase271 済み: ({alt}) (\d{{4}}-\d{{2}}-\d{{2}})",
        "moved": lambda alt: rf"phase271 同値で移した: ({alt}) ユーザーの決定=(\d{{4}}-\d{{2}}-\d{{2}})",
    }
    out: dict[str, dict[str, str]] = {k: {} for k in forms}
    for k, ids in forms.items():
        if not ids:
            continue
        for m in re.finditer(pats[k](_alt(ids)), ledger):
            if _is_day(m.group(m.lastindex)):
                out[k].setdefault(m.group(1), m.group(0))
    return out


@dataclass
class Ctx:
    root: Path
    today: date
    table: dict
    ledger: str
    policy: str
    lines: dict = field(default_factory=dict)
    _h006: str | None = None

    @property
    def by(self) -> dict[str, dict]:
        return self.table["by"]


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def make_ctx(root: Path = ROOT, today: date | None = None, table: Path | None = None) -> Ctx:
    t = load_table(table or root / TABLE)
    ledger = _read(root / LEDGER)
    ctx = Ctx(root=root, today=today or date.today(), table=t, ledger=ledger, policy=_read(root / POLICY))
    ctx.lines = parse_lines(ledger, t)
    return ctx


def _h006_word_state(p: Path) -> str:
    if not p.is_file():
        return "none"
    try:
        v = json.loads(p.read_text(encoding="utf-8")).get("verdict")
    except Exception:  # noqa: BLE001  壊れた・読めない出力は「分からない」(終わっていない側)
        return "unknown"
    if not isinstance(v, str):
        return "unknown"
    if v.startswith(H006_CLOSED_WORDS):
        return "closed"
    if v.startswith(H006_ROUND2_WORDS):
        return "round2"
    return "unknown"


def h006_state(ctx: Ctx) -> str:
    """H006 の 1 回目: none(出力が無い)/ closed(合格・逆向き = 終わり)/ round2(2 回目へ)/ unknown(語が分からない)。
    判定の語そのものは返さない(成績の言葉を外へ出さない)。"""
    if ctx._h006 is None:
        ctx._h006 = _h006_word_state(ctx.root / ctx.by[H006_FIRST]["evidence"][0])
    return ctx._h006


def _files(ctx: Ctx, rid: str) -> list[dict]:
    return [{"path": p, "exists": (ctx.root / p).is_file()} for p in ctx.by[rid].get("evidence", [])]


def done_how(ctx: Ctx, rid: str) -> tuple[str | None, list[dict]]:
    """済みなら (どう済んだか, 見た物)。files = 済みの証拠のファイルが全部ある / decided = H006 が 1 回目で決着(h006_2 は行わない)/
    waived = 済み扱いの行 / line = 済みの行。"""
    seen = _files(ctx, rid)
    if seen and all(x["exists"] for x in seen):
        return "files", seen
    if rid == H006_SECOND and h006_state(ctx) == "closed":
        return "decided", seen + _files(ctx, H006_FIRST)
    if rid in ctx.lines["waived"]:
        return "waived", seen + [{"mark": ctx.lines["waived"][rid]}]
    if rid in ctx.lines["done"]:
        return "line", seen + [{"mark": ctx.lines["done"][rid]}]
    return None, seen


def _title(ctx: Ctx, rid: str) -> str:
    return ctx.by[rid]["title"]


def _after(ctx: Ctx, rid: str) -> dict:
    return {"kind": "after", "titles": [_title(ctx, rid)]}


def _first(ctx: Ctx, rid: str) -> str:
    return f"先に {rid}({_title(ctx, rid)})"


def eval_need(ctx: Ctx, row: dict, need: str) -> dict:
    """need 1 つの結果。text は会話の向け(id あり)、page は予想ページの「まだ」の理由の形(D9。無い need は None)。"""
    kind, arg = parse_need(need)
    res: dict = {"need": need, "kind": kind, "seen": []}
    if kind == "date":
        ok = ctx.today >= date.fromisoformat(row["date"])
        res.update(ok=ok, text=f"早くても {row['date']}", page={"kind": "date", "date": row["date"]})
    elif kind in ("done", "done_or_moved"):
        how, seen = done_how(ctx, arg)
        if how is None and kind == "done_or_moved" and arg in ctx.lines["moved"]:
            how, seen = "moved", seen + [{"mark": ctx.lines["moved"][arg]}]
        tail = "が済むか、同値で移した行" if kind == "done_or_moved" else ""
        res.update(ok=how is not None, via=how, seen=seen, text=_first(ctx, arg) + tail, page=_after(ctx, arg))
    elif kind == "tool":
        ok = bool(arg) and (ctx.root / arg).is_file()
        res.update(ok=ok, seen=[{"path": arg, "exists": ok}] if arg else [], page={"kind": "decide"},
                   text=f"道具 {arg} が無い(決めを固定してから)" if arg else "道具・決めが未固定(決めを固定してから)")
    elif kind == "policy":  # 行頭から「- <印> <日付>: 」(印と日付の間の空白は 1 つまで。設計 4.1)
        pat = re.compile(r"^- " + re.escape(arg) + r" ?(\d{4}-\d{2}-\d{2}): ", re.M)
        hit = next((m.group(0) for m in pat.finditer(ctx.policy) if _is_day(m.group(1))), None)
        res.update(ok=hit is not None, seen=[{"mark": hit}] if hit else [], page={"kind": "decide"},
                   text=f"研究方針に行頭から「- {arg} <日付>: 」の行が無い")
    elif kind == "ledger":
        base = row["ledger_baseline"]
        added = ctx.ledger.count(arg) > base
        res.update(ok=added, seen=[{"mark": arg, "added": added}], page=None,
                   text=f"台帳に開始の行が足されていない(「{arg}」が基準の {base} 回のまま)")
    elif kind == "h006_closed":
        st = h006_state(ctx)
        f2 = _files(ctx, H006_SECOND)
        ok = st == "closed" or (bool(f2) and all(x["exists"] for x in f2))
        pend = H006_FIRST if st == "none" else H006_SECOND
        why = {"none": _first(ctx, H006_FIRST), "round2": "H006 は 2 回目へ。" + _first(ctx, H006_SECOND),
               "unknown": "H006 の 1 回目の判定の語が分からない(終わっていない側に読む)"}.get(st, "")
        res.update(ok=ok, seen=_files(ctx, H006_FIRST) + f2, text=why, page=_after(ctx, pend))
    elif kind == "h006_round2":
        st = h006_state(ctx)
        why = {"none": _first(ctx, H006_FIRST), "closed": "H006 は 1 回目で決着(登録どおり行わない。済み扱いの行で済みにする)",
               "unknown": "H006 の 1 回目の判定の語が分からない(終わっていない側に読む)"}.get(st, "")
        res.update(ok=st == "round2", seen=_files(ctx, H006_FIRST), text=why, page=_after(ctx, H006_FIRST) if st == "none" else None)
    elif kind == "v4_closed":
        how, seen = done_how(ctx, V4_LAST)
        res.update(ok=how is not None, seen=seen, text=_first(ctx, V4_LAST) + "(v4 の終わり)", page=_after(ctx, V4_LAST))
    return res


def _page_reasons(results: list[dict], counts: bool) -> list[dict]:
    """「まだ」の理由を D9 の形に畳む: 早くても → 先に『名前』(まとめて)→ 見方の決めがまだ → 件数がたまってから。"""
    date_r = next((r["page"] for r in results if not r["ok"] and r["page"] and r["page"]["kind"] == "date"), None)
    titles: list[str] = []
    for r in results:
        if not r["ok"] and r["page"] and r["page"]["kind"] == "after":
            titles += [t for t in r["page"]["titles"] if t not in titles]
    out = [date_r] if date_r else []
    if titles:
        out.append({"kind": "after", "titles": titles})
    if any(not r["ok"] and r["page"] and r["page"]["kind"] == "decide" for r in results):
        out.append({"kind": "decide"})
    if counts:
        out.append({"kind": "count"})
    return out


def sort_day(ctx: Ctx, rid: str, memo: dict | None = None) -> str | None:
    """並びの日付: 自分の date、無ければ前提の行の日付の最も遅い物。件数で動く行は None。"""
    memo = {} if memo is None else memo
    if rid in memo:
        return memo[rid]
    row = ctx.by[rid]
    memo[rid] = None
    if row.get("date"):
        memo[rid] = row["date"]
    elif not row.get("counts"):
        days = [d for n in row.get("needs", []) for dep in _deps(*parse_need(n)) for d in [sort_day(ctx, dep, memo)] if d]
        memo[rid] = max(days) if days else None
    return memo[rid]


def row_status(ctx: Ctx, row: dict, memo: dict | None = None) -> dict:
    rid = row["id"]
    base = {"id": rid, "title": row["title"], "when_text": row["when_text"], "note": row["note"], "market": row["market"],
            "order": ctx.table["order"][rid], "sort": sort_day(ctx, rid, memo)}
    how, _ = done_how(ctx, rid)
    if how is not None:
        return base | {"state": "行わない" if how in SKIPPED else "済み", "group": "done", "via": how,
                       "reasons": [], "page_reasons": []}
    results = [eval_need(ctx, row, n) for n in row.get("needs", []) if parse_need(n)[0] != "ledger"]
    bad = [r for r in results if not r["ok"]]
    counts = bool(row.get("counts"))
    if counts:
        state, group = ("件数待ち" if not bad else "まだ"), "count"
    else:
        state, group = ("まだ", "next") if bad else ("開けられる", "open")
    reasons = list(dict.fromkeys(r["text"] for r in bad)) + ([f"件数は {row['counts']} で数える"] if counts else [])
    return base | {"state": state, "group": group, "reasons": reasons, "page_reasons": _page_reasons(results, counts)}


def status(root: Path = ROOT, today: date | None = None, table: Path | None = None) -> dict:
    """全行の状態(表の順)。材料はファイルの有無・印の文字・日付・H006 の語の畳んだ物だけ。"""
    ctx = make_ctx(root, today, table)
    memo: dict = {}
    return {"today": ctx.today.isoformat(), "rows": [row_status(ctx, r, memo) for r in ctx.table["rows"]]}


def extra_db_stat(root: Path) -> dict | None:
    """keiba_extra.db の大きさと更新時刻(os.stat だけ。DB は開かない)。ファイルが無ければ None(D5 ⑤)。"""
    try:
        st = (root / EXTRA_DB).stat()
    except OSError:
        return None
    return {"path": EXTRA_DB.as_posix(), "size": st.st_size,
            "mtime": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")}


def _write_log(ctx: Ctx, rid: str, results: list[dict], now: datetime) -> Path:
    log_dir = ctx.root / LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    rec = {"id": rid, "at": now.isoformat(timespec="seconds"), "today": ctx.today.isoformat(),
           "needs": [{"need": r["need"], "ok": r["ok"], "seen": r["seen"]} for r in results],
           "command": ctx.by[rid].get("command", "")}
    if rid in EXTRA_DB_ROWS:
        rec["keiba_extra_db"] = extra_db_stat(ctx.root)
    p = log_dir / f"{rid}_{now.strftime('%Y%m%d%H%M%S')}.json"
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def check(rid: str, root: Path = ROOT, today: date | None = None, table: Path | None = None,
          run: bool = False, now: datetime | None = None) -> dict:
    """前提を確かめる。run なら自分の開始の行(印の出現数 > 基準の数)も確かめ、通れば証拠を書く(評価は動かさない)。"""
    ctx = make_ctx(root, today, table)
    if rid not in ctx.by:
        return {"id": rid, "ok": False, "run": run, "error": f"表に無い id: {rid}"}
    row = ctx.by[rid]
    how, _ = done_how(ctx, rid)
    if how is not None:
        state = "行わない" if how in SKIPPED else "済み"
        why = {"decided": "H006 は 1 回目で決着。登録どおり 2 回目は行わない", "waived": "済み扱いの行がある"}.get(how, "1 回だけ。もう開けない")
        return {"id": rid, "ok": False, "run": run, "state": state, "error": f"{state}({why})"}
    results = [eval_need(ctx, row, n) for n in row.get("needs", []) if run or parse_need(n)[0] != "ledger"]
    out = {"id": rid, "ok": all(r["ok"] for r in results), "run": run, "needs": results, "today": ctx.today.isoformat(),
           "counts": row.get("counts"), "ledger_mark": row.get("ledger_mark"), "ledger_baseline": row.get("ledger_baseline"),
           "needs_text": row.get("needs_text", ""), "command": row.get("command", "")}
    if out["ok"] and run:
        out["log"] = _write_log(ctx, rid, results, now or datetime.now().astimezone()).relative_to(ctx.root).as_posix()
    return out


# ---------- 画面(会話)への書き出し ----------

def format_status(st: dict) -> str:
    rows = st["rows"]
    n = {s: sum(1 for r in rows if r["state"] == s) for s in STATE_ORDER}
    lines = [f"評価の順番({st['today']} の時点、表 {len(rows)} 行): " + "・".join(f"{s} {n[s]}" for s in STATE_ORDER)]
    for s in STATE_ORDER:
        items = sorted((r for r in rows if r["state"] == s), key=lambda r: (r["sort"] or "9999-12-31", r["order"]))
        if not items:
            continue
        lines.append(f"── {s}")
        for r in items:
            why = " / ".join(r["reasons"]) if r["reasons"] else ""
            lines.append(f"  {r['id']:<10} {r['title']}" + (f"  … {why}" if why else ""))
    lines.append("(件数待ちは各道具の counts で数え、届いたら台帳に開始の行を書いてコミット → check <id> --run)")
    return "\n".join(lines)


def format_check(res: dict) -> str:
    head = f"check {res['id']}{' --run' if res['run'] else ''}"
    if res.get("error"):
        return f"{head}: {res['error']}"
    ok_word = "通った" if res["run"] else ("前提はそろった(件数は道具では数えない)" if res["counts"] else "前提はそろった")
    lines = [f"{head}({res['today']}): " + (ok_word if res["ok"] else "まだ(前提がそろっていない)")]
    for r in res["needs"]:
        lines.append(f"  {'OK' if r['ok'] else 'NG'}  {r['need']}" + ("" if r["ok"] else f"  … {r['text']}"))
    if res["needs_text"] and res["needs_text"] != "—":
        lines.append(f"  (表の「先に済ませる」: {res['needs_text']})")
    if not res["ok"]:
        return "\n".join(lines)
    me = f"uv run python scripts/eval_order.py check {res['id']}"
    if res["run"]:
        lines.append(f"  証拠: {res['log']}(コミットする)")
        lines.append(f"  動かすコマンド({CMD}…): {res['command'] or '(各設計の手順で)'}")
    elif res["counts"]:
        lines.append(f"  次: 件数を {CMD}{res['counts']} で数え、届いたら台帳に開始の行(「{res['ledger_mark']}」を含む行)を書いてコミット → {me} --run")
    elif res["ledger_mark"]:
        lines.append(f"  次: 台帳に開始の行(「{res['ledger_mark']}」を含む行。基準の {res['ledger_baseline']} 回より多くなる)を書いてコミット → {me} --run")
    else:
        lines.append(f"  次: {me} --run(証拠を書いてからコマンドを出す)")
    return "\n".join(lines)


def main(argv: list[str] | None = None, root: Path = ROOT, today: date | None = None, table: Path | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        if args == ["status"]:
            print(format_status(status(root, today, table)))
            return 0
        if len(args) in (2, 3) and args[0] == "check" and (len(args) == 2 or args[2] == "--run"):
            res = check(args[1], root, today, table, run=len(args) == 3)
            print(format_check(res))
            return 0 if res["ok"] else 1
    except TableError as exc:
        print(f"表 {TABLE.as_posix()} の形が違う: {exc}")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
