"""予想ページ「記録を開ける順番」eval_order.html(phase271 設計 D8・D9)。

材料は scripts/eval_order.py の status の行だけ(済み・開けられる・まだと、その理由。成績の値は読まない・出さない、D5)。
build_site.build() から try/except で呼ぶ(壊れても他のページは作る)。page(title, body, active=) は build_site.page、
write_page は build_site.write_page(site_phases.write と同じ形)。
画面の言葉は付録 F(表の title・when_text・note)と、D9 の形(状態の札・「まだ」の理由・節の名前)だけ。記号・コマンドは出さない。
このページの CSS は本文の中に置く(全体の CSS に足すと CSS のファイル名が変わり、全部のページの行が書き換わるため)。
"""

from __future__ import annotations

import html
from datetime import date
from pathlib import Path

import eval_order as eo

NAME = "eval_order.html"
TITLE = "記録を開ける順番"
INTRO = ("ためている記録は、途中で成績を見ないと決めています。開ける順番を間違えると、まだ見てはいけない記録の成績が先に見えてしまうので、"
         "開ける順番をここにまとめています。成績そのものはこのページに出ません。")
SECTIONS = (("open", "今、開けられる物"), ("next", "これから(早い順)"), ("count", "件数がたまったら開ける物"), ("done", "済んだ物"))
BADGE = {"開けられる": "open", "まだ": "wait", "件数待ち": "wait", "済み": "done", "行わない": "skip"}
STYLE = """<style>
.eo-sec{font-size:15px;margin:20px 0 8px}
.eo-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px}
.eo-list .card{margin:0;padding:12px 14px}
.eo-top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.eo-top b{font-size:14px;line-height:1.45;overflow-wrap:anywhere}
.eo-badge{flex:0 0 auto;padding:1px 9px;border-radius:999px;border:1px solid currentColor;font-size:11px;font-weight:900;white-space:nowrap}
.eo-badge.open{color:var(--lime);background:#c5f36b19}.eo-badge.wait{color:var(--muted)}.eo-badge.done{color:var(--blue)}
.eo-badge.skip{color:var(--muted);opacity:.75}
.eo-when{font-size:12px;margin:4px 0 0}
.eo-why{margin:6px 0 0;padding-left:1.2em;font-size:12px;color:var(--amber)}.eo-why li{margin:1px 0}
.eo-note{margin:6px 0 0}
@media(max-width:640px){.eo-list{grid-template-columns:minmax(0,1fr)}}
</style>"""


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def reason_text(r: dict) -> str:
    """「まだ」の理由を D9 の形の言葉に: 早くても M 月 D 日 / 先に『名前』 / 見方の決めがまだ / 件数がたまってから。"""
    if r["kind"] == "date":
        _, m, d = r["date"].split("-")
        return f"早くても {int(m)} 月 {int(d)} 日"
    if r["kind"] == "after":
        return "先に" + "".join(f"『{t}』" for t in r["titles"])
    return {"decide": "見方の決めがまだ", "count": "件数がたまってから"}.get(r["kind"], "")


def card(r: dict) -> str:
    badge = "まだ" if r["state"] == "件数待ち" else r["state"]  # 画面の札は 4 つ(件数待ちは「まだ」+ 件数がたまってから)
    why = ""
    only_date = all(x["kind"] == "date" for x in r["page_reasons"])  # 理由が日付だけなら「いつ」と重なるので出さない(D9)
    if badge == "まだ" and r["page_reasons"] and not only_date:
        why = "<ul class='eo-why'>" + "".join(f"<li>{_e(reason_text(x))}</li>" for x in r["page_reasons"]) + "</ul>"
    note = f"<div class='note eo-note'>{_e(r['note'])}</div>" if r["note"] else ""
    return (f"<div class='card'><div class='eo-top'><b>{_e(r['title'])}</b><span class='eo-badge {BADGE[badge]}'>{_e(badge)}</span></div>"
            f"<div class='muted eo-when'>{_e(r['when_text'])}</div>{why}{note}</div>")


def body(st: dict) -> str:
    head = f"<div class='heading'><div><h1>{_e(TITLE)}</h1><p class='sub'>{_e(INTRO)}</p></div></div>"
    parts = [STYLE, head]
    for key, label in SECTIONS:
        items = sorted((r for r in st["rows"] if r["group"] == key), key=lambda r: (r["sort"] or "9999-12-31", r["order"]))
        if items:
            parts.append(f"<h2 class='eo-sec'>{_e(label)}</h2><div class='eo-list'>{''.join(card(r) for r in items)}</div>")
    return "".join(parts)


def write(out: Path, page, write_page, root: Path = eo.ROOT, today: date | None = None, table: Path | None = None) -> dict:
    """eval_order.html を out に置く。返すのは節ごとの行の数だけ。"""
    st = eo.status(root, today, table)
    write_page(out, NAME, page(TITLE, body(st), active="phases"))
    return {key: sum(1 for r in st["rows"] if r["group"] == key) for key, _ in SECTIONS}
