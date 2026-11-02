"""レース詳細のサマリ(phase129 1c): 危ない人気馬 / 展開(逃げ候補の数と当日の偏り)。

材料は直前の 1 画面(phase128、site_soon.jra_item・site_nar.soon_item)の item をそのまま受ける。新しい計算はしない。
1 行目の「土台」(phase145、◎の人気帯の市場の平均の回収率)は 2026-10-31 にユーザーの指示で外した。中央・地方とも 2 行。
phase179: 万馬券の見込み(item の mb)があれば 3 行目。
"""
from __future__ import annotations

import site_soon

e = site_soon.e


def glance_card(it: dict | None, helpers: dict) -> str:
    """カード 1 枚の HTML。it が None なら空文字(カードを出さない)。"""
    if not it:
        return ""
    rows = [("危ない人気馬", site_soon.dangers_html(it))]  # 馬ごとに 1 行(phase180)
    fn = it.get("front_n")
    front = ("逃げ候補 確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>"
             if fn >= site_soon.FRONT_MANY else f"逃げ候補 {fn}頭")
    rows.append(("展開", f"{front}<span style='margin-left:8px'>{site_soon.bias_html(it)}</span>"))
    if it.get("mb"):  # 万馬券の見込み(phase179、表示だけ)
        rows.append((site_soon.site_manbaken.LABEL, site_soon.site_manbaken.line_html(it["mb"])))
    body = "".join(f"<div class='glance-row'><span class='lbl'>{e(lbl)}</span><span>{val}</span></div>" for lbl, val in rows)
    return f"<div class='card glance'>{body}<p class='note ex'>{e(site_soon.NOTE)}</p></div>"  # 説明は隠す(phase161)
