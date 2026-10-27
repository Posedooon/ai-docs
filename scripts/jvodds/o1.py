"""JV-Data 仕様書 4.9.0.1 の「７．オッズ1(単複枠)」(O1、962 バイト)の読み取り。純粋関数だけ(DB・ネットワークなし)。

位置は仕様書の 1 始まりの「位置」を 0 始まりに直した物(設計 phase130 2 章)。O1 は全部 ASCII なので文字の位置 = バイトの位置。
- 1〜2 種別 "O1" / 3 データ区分(1 中間・2 前日売最終・3 最終・4 確定・5 確定(月曜)・9 中止・0 削除)/ 4〜11 作成年月日
- 12〜15 開催年 / 16〜19 月日 / 20〜21 場 / 22〜23 回 / 24〜25 日 / 26〜27 R / 28〜35 発表月日時分(MMDDHHMM、中間だけ)
- 36〜37 登録頭数 / 38〜39 出走頭数 / 40〜42 単勝・複勝・枠連の発売の有無 / 43 複勝の着払いキー
- 44〜267 単勝 28 × (馬番 2・オッズ 4・人気 2) / 268〜603 複勝 28 × (馬番 2・最低 4・最高 4・人気 2) / 604〜927 枠連 36 × (枠番 2・オッズ 5・人気 2)
- 928〜938 単勝票数 / 939〜949 複勝票数 / 950〜960 枠連票数(百円)/ 961〜962 改行
オッズの印: "9999" = 999.9 倍以上(上限)、"0000" = 無投票、"----" = 発売前取消、"****" = 発売後取消、空白 = 登録なし。
"""
from __future__ import annotations

from dataclasses import dataclass

RECORD_LEN = 960  # 改行を除いた長さ
KIND_LABELS = {"1": "中間", "2": "前日売最終", "3": "最終", "4": "確定", "5": "確定(月曜)", "9": "中止", "0": "削除"}


class ParseError(ValueError):
    pass


@dataclass(frozen=True)
class OddsValue:
    value: float | None  # 倍率。取れなければ None
    flag: str  # "ok" / "cap" / "no_vote" / "scratched_before" / "scratched_after" / "blank"


def parse_odds(text: str, scale: float = 10.0) -> OddsValue:
    t = text
    if not t.strip():
        return OddsValue(None, "blank")
    if set(t) == {"-"}:
        return OddsValue(None, "scratched_before")
    if set(t) == {"*"}:
        return OddsValue(None, "scratched_after")
    if not t.isdigit():
        raise ParseError(f"オッズの桁に数字以外: {t!r}")
    n = int(t)
    if n == 0:
        return OddsValue(None, "no_vote")
    if set(t) == {"9"}:
        return OddsValue(n / scale, "cap")
    return OddsValue(n / scale, "ok")


def _int(text: str) -> int | None:
    t = text.strip()
    return int(t) if t.isdigit() else None


@dataclass(frozen=True)
class O1Record:
    data_kind: str
    made_on: str  # YYYY-MM-DD(データ作成年月日)
    race_id: str  # YYYY + 場 + 回 + 日 + R(本体の race_id と同じ形)
    race_date: str  # YYYY-MM-DD
    announced_at: str | None  # 発表月日時分 → "YYYY-MM-DDTHH:MM:00+09:00"(中間だけ。無ければ None)
    n_entries: int | None
    n_runners: int | None
    win_sale: str
    place_sale: str
    place_pay_key: str
    win: tuple[tuple[int, OddsValue, int | None], ...]  # (馬番, オッズ, 人気)
    place: tuple[tuple[int, OddsValue, OddsValue, int | None], ...]  # (馬番, 最低, 最高, 人気)
    win_sold: int | None
    place_sold: int | None


def _announced(race_year: str, mmddhhmm: str) -> str | None:
    if not mmddhhmm.strip() or not mmddhhmm.isdigit():
        return None
    mm, dd, hh, mi = mmddhhmm[0:2], mmddhhmm[2:4], mmddhhmm[4:6], mmddhhmm[6:8]
    if not (1 <= int(mm) <= 12 and 1 <= int(dd) <= 31 and int(hh) < 24 and int(mi) < 60):
        raise ParseError(f"発表月日時分の範囲外: {mmddhhmm}")
    return f"{race_year}-{mm}-{dd}T{hh}:{mi}:00+09:00"


def parse_o1(line: str) -> O1Record:
    rec = line.rstrip("\r\n")
    if len(rec) != RECORD_LEN:
        raise ParseError(f"O1 の長さが {RECORD_LEN} でない(長さ {len(rec)})")
    if rec[0:2] != "O1":
        raise ParseError(f"種別が O1 でない: {rec[0:2]!r}")
    kind = rec[2]
    if kind not in KIND_LABELS:
        raise ParseError(f"データ区分が不明: {kind!r}")
    made = rec[3:11]
    year, mmdd, jj, kk, hh, rr = rec[11:15], rec[15:19], rec[19:21], rec[21:23], rec[23:25], rec[25:27]
    for name, v in (("作成年月日", made), ("開催年", year), ("月日", mmdd), ("場", jj), ("回", kk), ("日", hh), ("R", rr)):
        if not v.isdigit():
            raise ParseError(f"{name} に数字以外: {v!r}")
    win = []
    pos = 43
    for _ in range(28):
        num, odds, pop = rec[pos:pos + 2], rec[pos + 2:pos + 6], rec[pos + 6:pos + 8]
        pos += 8
        if num.strip():
            win.append((int(num), parse_odds(odds), _int(pop)))
    place = []
    pos = 267
    for _ in range(28):
        num, lo, hi, pop = rec[pos:pos + 2], rec[pos + 2:pos + 6], rec[pos + 6:pos + 10], rec[pos + 10:pos + 12]
        pos += 12
        if num.strip():
            place.append((int(num), parse_odds(lo), parse_odds(hi), _int(pop)))
    return O1Record(
        data_kind=kind, made_on=f"{made[:4]}-{made[4:6]}-{made[6:]}", race_id=f"{year}{jj}{kk}{hh}{rr}",
        race_date=f"{year}-{mmdd[:2]}-{mmdd[2:]}", announced_at=_announced(year, rec[27:35]),
        n_entries=_int(rec[35:37]), n_runners=_int(rec[37:39]), win_sale=rec[39], place_sale=rec[40], place_pay_key=rec[42],
        win=tuple(win), place=tuple(place), win_sold=_int(rec[927:938]), place_sold=_int(rec[938:949]),
    )


def rt_key(race_id: str, race_date: str) -> str:
    """JVRTOpen の key(YYYYMMDDJJKKHHRR)。race_id = YYYY + 場 + 回 + 日 + R、race_date = YYYY-MM-DD。"""
    if len(race_id) != 12 or not race_id.isdigit() or race_id[:4] != race_date[:4]:
        raise ValueError(f"race_id と日付が合わない: {race_id} / {race_date}")
    return race_date.replace("-", "") + race_id[4:]
