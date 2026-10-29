"""JV-Data 仕様書 4.9.0.1 の「８．オッズ2(馬連)」(O2、2042 バイト)の読み取り。純粋関数だけ(DB・ネットワークなし)。phase155。

位置は仕様書の 1 始まりの「位置」を 0 始まりに直した物。O2 は全部 ASCII なので文字の位置 = バイトの位置。
- 1〜2 種別 "O2" / 3 データ区分(1 中間・2 前日売最終・3 最終・4 確定・5 確定(月曜)・9 中止・0 削除)/ 4〜11 作成年月日
- 12〜15 開催年 / 16〜19 月日 / 20〜21 場 / 22〜23 回 / 24〜25 日 / 26〜27 R / 28〜35 発表月日時分(MMDDHHMM、中間だけ)
- 36〜37 登録頭数 / 38〜39 出走頭数 / 40 発売フラグ(0 なし・1 発売前取消・3 発売後取消・7 あり)
- 41〜2029 馬連 153 組 × 13(組番 4「0102」・オッズ 6・人気 3)。組番は 01-02〜17-18 の昇順だが、位置に頼らず組番の文字列を鍵にする
- 2030〜2040 馬連票数の合計(百円)/ 2041〜2042 改行
オッズの印: "099999" = 9999.9 倍以上(上限)、"000000" = 無投票、"------" = 発売前取消、"******" = 発売後取消、空白 = 登録なし。
人気: "---" 発売前取消、"***" 発売後取消、空白 登録なし。
"""
from __future__ import annotations

from dataclasses import dataclass

from jvodds.o1 import KIND_LABELS, OddsValue, ParseError, _announced

RECORD_LEN = 2040  # 改行を除いた長さ
N_PAIRS = 153
PAIR_START = 40
PAIR_LEN = 13
CAP_TEXT = "099999"


def parse_pair_odds(text: str) -> OddsValue:
    t = text
    if not t.strip():
        return OddsValue(None, "blank")
    if set(t) == {"-"}:
        return OddsValue(None, "scratched_before")
    if set(t) == {"*"}:
        return OddsValue(None, "scratched_after")
    if not t.isdigit():
        raise ParseError(f"馬連オッズの桁に数字以外: {t!r}")
    n = int(t)
    if n == 0:
        return OddsValue(None, "no_vote")
    if t == CAP_TEXT:
        return OddsValue(n / 10.0, "cap")
    return OddsValue(n / 10.0, "ok")


def _pop(text: str) -> int | None:
    t = text.strip()
    return int(t) if t.isdigit() else None


@dataclass(frozen=True)
class O2Record:
    data_kind: str
    made_on: str
    race_id: str
    race_date: str
    announced_at: str | None
    n_entries: int | None
    n_runners: int | None
    sale_flag: str
    pairs: tuple[tuple[str, OddsValue, int | None], ...]  # ("01-02", オッズ, 人気)。登録なしの組は入れない
    sold: int | None


def parse_o2(line: str) -> O2Record:
    rec = line.rstrip("\r\n")
    if len(rec) != RECORD_LEN:
        raise ParseError(f"O2 の長さが {RECORD_LEN} でない(長さ {len(rec)})")
    if rec[0:2] != "O2":
        raise ParseError(f"種別が O2 でない: {rec[0:2]!r}")
    kind = rec[2]
    if kind not in KIND_LABELS:
        raise ParseError(f"データ区分が不明: {kind!r}")
    made = rec[3:11]
    year, mmdd, jj, kk, hh, rr = rec[11:15], rec[15:19], rec[19:21], rec[21:23], rec[23:25], rec[25:27]
    for name, v in (("作成年月日", made), ("開催年", year), ("月日", mmdd), ("場", jj), ("回", kk), ("日", hh), ("R", rr)):
        if not v.isdigit():
            raise ParseError(f"{name} に数字以外: {v!r}")
    pairs = []
    pos = PAIR_START
    for _ in range(N_PAIRS):
        num, odds, pop = rec[pos:pos + 4], rec[pos + 4:pos + 10], rec[pos + 10:pos + 13]
        pos += PAIR_LEN
        if not num.strip():
            continue
        if not num.isdigit():
            raise ParseError(f"組番に数字以外: {num!r}")
        a, b = int(num[:2]), int(num[2:])
        if not (1 <= a < b <= 18):
            raise ParseError(f"組番の範囲外: {num}")
        pairs.append((f"{a:02d}-{b:02d}", parse_pair_odds(odds), _pop(pop)))
    sold_t = rec[2029:2040].strip()
    return O2Record(
        data_kind=kind, made_on=f"{made[:4]}-{made[4:6]}-{made[6:]}", race_id=f"{year}{jj}{kk}{hh}{rr}",
        race_date=f"{year}-{mmdd[:2]}-{mmdd[2:]}", announced_at=_announced(year, rec[27:35]),
        n_entries=_pop(rec[35:37]), n_runners=_pop(rec[37:39]), sale_flag=rec[39],
        pairs=tuple(pairs), sold=int(sold_t) if sold_t.isdigit() else None,
    )
