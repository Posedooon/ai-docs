"""地方の出馬表(保存済みの HTML)から、単勝オッズ・人気・馬体重・増減を読む(reports/phase68 1章、前向きの記録 H029)。

- 出馬表の HTML は、馬体重の欄(td.Weight)の閉じタグが崩れていて、オッズの欄が中に続く(2026-10-15 の保存分で確認)。
  そのため行(tr.HorseList)ごとに、欄の class の印で読む。読めない値は None(推定で埋めない)。
- 朝の取得のオッズは予想オッズ、発走 35〜15 分前の取得(nar_pre)は発売中のオッズ(phase66 13章)。どちらかは取得の時刻で決める
  (出馬表には見分ける印が無い)。この関数は値を読むだけで、時点の判定はしない。
- nar.py(地方の予想の CODE_FILES)は変えない。
"""
from __future__ import annotations

import re

_ROW = re.compile(r'<tr class="HorseList[^"]*"[^>]*>(.*?)(?=<tr class="HorseList|</table>)', re.S)
_NUM = re.compile(r'<td class="Umaban\d*"[^>]*>\s*(\d+)\s*<')
_WEIGHT = re.compile(r'<td class="Weight"[^>]*>\s*(\d+)\s*<small>\(\s*([+-]?\d+)\s*\)</small>')
_ODDS = re.compile(r'<td class="Popular Txt_R\s*"[^>]*>\s*(?:<span[^>]*>)?\s*([\d.]+)\s*<')
_NINKI = re.compile(r'<td class="Popular Txt_C\s*"[^>]*>\s*<span[^>]*>\s*(\d+)\s*</span>')


def parse(html: str) -> dict[int, dict]:
    """{馬番: {"odds", "popularity", "body_weight", "body_weight_diff"}}。値が無ければ None。"""
    out = {}
    for row in _ROW.findall(html or ""):
        m = _NUM.search(row)
        if not m:
            continue
        w, o, p = _WEIGHT.search(row), _ODDS.search(row), _NINKI.search(row)
        odds = float(o.group(1)) if o else None
        out[int(m.group(1))] = {"odds": odds if odds and odds > 0 else None, "popularity": int(p.group(1)) if p else None,
                                "body_weight": int(w.group(1)) if w else None, "body_weight_diff": int(w.group(2)) if w else None}
    return out
