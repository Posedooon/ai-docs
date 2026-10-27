"""レース詳細の 3 行サマリ(phase129 1c): A1 が強気(旧「割安」) / 危ない人気馬 / 展開(逃げ候補の数と当日の偏り)。

材料は直前の 1 画面(phase128、site_soon.jra_item・site_nar.soon_item)の item をそのまま受ける。新しい計算はしない。
地方は発売中のオッズを持たないので「A1 が強気」の行は出さない(2 行)。
"""
from __future__ import annotations

import site_soon

e = site_soon.e


def glance_card(it: dict | None, helpers: dict, show_value: bool | None = None) -> str:
    """カード 1 枚の HTML。it が None なら空文字(カードを出さない)。show_value は None のとき中央だけ True。"""
    if not it:
        return ""
    if show_value is None:
        show_value = it.get("kind") == "jra"
    rows = []
    if show_value:
        vals = ("、".join(f"{site_soon._chip(n, f, helpers)} {e(nm)} <b class='ratio'>×{r:.1f}</b>" for n, f, nm, r in it["values"])
                if it["values"] else ("該当なし" if it.get("pop_at") else "発売中のオッズなし"))
        rows.append((site_soon.VALUE_LABEL, vals))
    rows.append(("危ない人気馬", "、".join(it["dangers"]) if it["dangers"] else "該当なし"))
    fn = it.get("front_n")
    front = ("逃げ候補 確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>"
             if fn >= site_soon.FRONT_MANY else f"逃げ候補 {fn}頭")
    rows.append(("展開", f"{front}<span class='note' style='margin-left:8px'>偏り</span> {e(it['bias'])}"))
    body = "".join(f"<div class='glance-row'><span class='lbl'>{e(lbl)}</span><span>{val}</span></div>" for lbl, val in rows)
    return f"<div class='card glance'>{body}<p class='note'>{e(site_soon.NOTE)}</p></div>"
