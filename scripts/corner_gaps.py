"""コーナー通過順位の表(Corner_Num)を、間隔の記号つきで読む(reports/phase254_corner_bias_design.md 1 章)。表示でも使う。

- 記号(netkeiba の凡例): `,` 1〜2馬身、`-` 2〜5馬身、`=` 5馬身以上、`( )` は 1馬身未満の並走(内の馬から)、`*` は馬群の先頭(無視)。
  中央は「2(11,14)」のように記号なしでつながる所がある(凡例に無い。段の並びから 1馬身未満とみる)。地方は必ず記号がある。
  中央は大きく離れた馬(競走中止など)を「11   10」のように空白だけで区切る(凡例に無い。5馬身以上と同じに扱う)。
- 先頭からの馬身 L は目安: 記号なし 0.5・`,` 1.5・`-` 3.5・`=` と空白 6.0 を前の馬(群)からの差として足す。並走の群の中は同じ L。
- 順位は keiba_ai.nar.corner_ranks と同じ(この部品は nar.py を変えずに足した物。予想の経路には入れない)。
"""
from __future__ import annotations

import re

GAP = {"": 0.5, ",": 1.5, "-": 3.5, "=": 6.0, " ": 6.0}
_HEAD = re.compile(r"^\s*(?:\d+周目\s*)?(\d)\s*コーナー\s*$")  # nar._CORNER_HEAD と同じ形(長距離は「2周目 3コーナー」)
_ITEM = re.compile(r"([,\-= ]?)(\([^)]*\)|\*?\d+)")
_NORM = str.maketrans({"－": "-", "−": "-", "‐": "-", "＝": "=", "，": ",", "、": ",", "（": "(", "）": ")", "＊": "*"})
_TABLE = re.compile(r"<table[^>]*class=\"[^\"]*Corner_Num[^\"]*\"[^>]*>(.*?)</table>", re.S)
_TR = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_TH = re.compile(r"<th[^>]*>(.*?)</th>", re.S)
_TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_TAG = re.compile(r"<[^>]+>")


def _text(fragment: str) -> str:
    """タグを外し、空白は 1 つにまとめて残す(中央の表では空白が区切りのことがある。nar.corner_table の get_text(strip=True) と同じく中の空白は消さない)。"""
    return re.sub(r"\s+", " ", _TAG.sub("", fragment).replace("&nbsp;", " ")).strip()


def _squeeze(seq: str) -> str:
    """記号・カッコの前後の空白を消し、残った空白(数字と数字の間)を 1 つの区切りにする。"""
    s = re.sub(r"\s+", " ", (seq or "").translate(_NORM)).strip()
    s = re.sub(r" ?([,\-=()*]) ?", r"\1", s)
    return s


def table_rows(html: str) -> list[tuple[str, str]] | None:
    """表 Corner_Num の (見出し, 表記)。表が無ければ None。nar.corner_table と同じ中身を、BeautifulSoup なしで速く読む。"""
    m = _TABLE.search(html)
    if m is None:
        return None
    rows = []
    for tr in _TR.findall(m.group(1)):
        th, td = _TH.search(tr), _TD.search(tr)
        if th is None or td is None:
            continue
        rows.append((_text(th.group(1)), _text(td.group(1))))
    return rows


def parse_gaps(seq: str) -> tuple[dict[int, float], int]:
    """1 コーナー分の表記 → ({馬番: 先頭からの馬身}, 記号なしの継ぎ目の数)。"""
    s = _squeeze(seq)
    out: dict[int, float] = {}
    L, odd, first = 0.0, 0, True
    for sep, item in _ITEM.findall(s):
        if not first:
            L += GAP[sep]
            odd += sep == ""
        first = False
        for n in re.findall(r"\d+", item):
            out[int(n)] = L
    return out, odd


def corner_lengths(rows: list[tuple[str, str]] | None) -> dict[int, dict[int, float]]:
    """{コーナーの番号(3・4): {馬番: L}}。同じ番号が 2 回あれば(2周目)後の行。値の無い行は外す。"""
    out: dict[int, dict[int, float]] = {}
    for head, text in rows or []:
        m = _HEAD.match(head)
        if m is None or not text:
            continue
        k = int(m.group(1))
        if k in (3, 4):
            out[k] = parse_gaps(text)[0]
    return out


def corner_strings(rows: list[tuple[str, str]] | None) -> dict[int, str]:
    """{コーナーの番号: 表記}(表示用。後の行が勝つ)。"""
    out: dict[int, str] = {}
    for head, text in rows or []:
        m = _HEAD.match(head)
        if m is not None and text:
            out[int(m.group(1))] = text
    return out
