"""レース詳細の 3 行サマリ(phase129 1c): 土台 / 危ない人気馬 / 展開(逃げ候補の数と当日の偏り)。

材料は直前の 1 画面(phase128、site_soon.jra_item・site_nar.soon_item)の item をそのまま受ける。新しい計算はしない。
1 行目は phase145 で「A1 が強気」から「土台」(◎の人気帯の市場の平均の回収率)に替えた。中央・地方とも 3 行。
"""
from __future__ import annotations

import site_soon

e = site_soon.e


def glance_card(it: dict | None, helpers: dict) -> str:
    """カード 1 枚の HTML。it が None なら空文字(カードを出さない)。"""
    if not it:
        return ""
    rows = [(site_soon.BASE_LABEL, site_soon.base_html(it)),
            ("危ない人気馬", "、".join(it["dangers"]) if it["dangers"] else "該当なし")]
    fn = it.get("front_n")
    front = ("逃げ候補 確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>"
             if fn >= site_soon.FRONT_MANY else f"逃げ候補 {fn}頭")
    rows.append(("展開", f"{front}<span style='margin-left:8px'>{site_soon.bias_html(it)}</span>"))
    body = "".join(f"<div class='glance-row'><span class='lbl'>{e(lbl)}</span><span>{val}</span></div>" for lbl, val in rows)
    return f"<div class='card glance'>{body}<p class='note ex'>{e(site_soon.NOTE)}</p></div>"  # 説明は隠す(phase161)
