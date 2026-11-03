"""レース詳細のサマリ(phase129 1c): 危ない人気馬 / 展開(逃げ候補の数と当日の偏り)。

材料は直前の 1 画面(phase128、site_soon.jra_item・site_nar.soon_item)の item をそのまま受ける。新しい計算はしない。
1 行目の「土台」(phase145、◎の人気帯の市場の平均の回収率)は 2026-10-31 にユーザーの指示で外した。中央・地方とも 2 行。
phase179: 万馬券の見込み(item の mb)があれば 3 行目。
phase206: 地方の「人気のわりに来そう」(item の value)があれば危ない人気馬の次の行(None なら出さない)。
"""
from __future__ import annotations

import site_soon

e = site_soon.e
VALUE_LABEL = "人気のわりに来そう"  # site_nar_value.LABEL と同じ(重い import を避けて写す。テストで一致を確かめる)


def value_html(val: dict, helpers: dict) -> str:
    """「⑤ 馬名 4番人気」を馬ごとに。いなければ「なし」、発走前のオッズが無ければ「確認できない」。説明は title に。"""
    note = e(val.get("note") or "")
    if val.get("unknown"):
        return f"<span title='{note}'>確認できない</span>"
    if not val.get("show"):
        return f"<span title='{note}'>なし</span>"
    items = "".join(f"<span class='dg'>{site_soon._chip(d['num'], d['frame'], helpers)} {e(d['name'])}"
                    f"<small>{e(str(d['pop']) + '番人気') if d.get('pop') else ''}</small></span>" for d in val["show"])
    return f"<span class='dgs' title='{note}'>{items}</span>"


def glance_card(it: dict | None, helpers: dict) -> str:
    """カード 1 枚の HTML。it が None なら空文字(カードを出さない)。"""
    if not it:
        return ""
    rows = [("危ない人気馬", site_soon.dangers_html(it))]  # 馬ごとに 1 行(phase180)
    if it.get("value") is not None:  # 地方の「人気のわりに来そう」(phase206、表示だけ)
        rows.append((VALUE_LABEL, value_html(it["value"], helpers)))
    fn = it.get("front_n")
    front = ("逃げ候補 確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>"
             if fn >= site_soon.FRONT_MANY else f"逃げ候補 {fn}頭")
    rows.append(("展開", f"{front}<span style='margin-left:8px'>{site_soon.bias_html(it)}</span>"))
    if it.get("mb"):  # 万馬券の見込み(phase179、表示だけ)
        rows.append((site_soon.site_manbaken.LABEL, site_soon.site_manbaken.line_html(it["mb"])))
    body = "".join(f"<div class='glance-row'><span class='lbl'>{e(lbl)}</span><span>{val}</span></div>" for lbl, val in rows)
    return f"<div class='card glance'>{body}<p class='note ex'>{e(site_soon.NOTE)}</p></div>"  # 説明は隠す(phase161)
