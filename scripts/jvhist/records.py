"""JV-Data 4.9.0.1 の RA(レース詳細)・SE(馬毎レース情報)・HR(払戻)の読み取り(純粋関数。位置は docs/jravan/JV-Data4901.xlsx の
フォーマットの表の 1 始まりを 0 始まりに直した物。全角が混じるので bytes(cp932)で切る)。O1 は scripts/jvodds/o1.py を使う。

race_id は本体と同じ「開催年 + 場 + 回 + 日 + R」の 12 桁、horse_id は血統登録番号(10 桁、本体の horse_id と同じ)。
"""
from __future__ import annotations

from dataclasses import dataclass

RA_LEN, SE_LEN, HR_LEN = 1270, 553, 717  # データ長(仕様のレコード長 1272・555・719 から末尾の CRLF 2 バイトを除いた物。設計 §8 D10)
RACE_KINDS = {"1": "出走馬名表", "2": "出馬表", "3": "速報3着", "4": "速報5着", "5": "速報全着", "6": "速報通過順", "7": "成績",
              "A": "地方", "B": "海外", "9": "中止", "0": "削除"}
KIND_RANK = {"0": -1, "9": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "A": 7, "B": 7, "7": 8}  # 同じレースは大きい方を残す
HR_KINDS = {"1": "速報", "2": "成績", "9": "中止", "0": "削除"}
TURF = {f"{i:02d}" for i in range(10, 23)}
DIRT = {"23", "24", "25", "26", "29"}
SAND = {"27", "28"}
JUMP_TYPES = {"18", "19"}
COND_LABELS = {"701": "新馬", "702": "未出走", "703": "未勝利", "005": "1勝", "010": "2勝", "016": "3勝", "999": "OP"}
ABNORMAL = {"0": None, "1": "取消", "2": "発走除外", "3": "競走除外", "4": "中止", "5": "失格", "6": "再騎乗", "7": "降着"}
BET_TYPES = (  # (名前, 位置(0 始まり), 繰返, 1 件の長さ, 組の桁, 人気の桁, 並びを保つか)
    ("単勝", 102, 3, 13, 2, 2, False), ("複勝", 141, 5, 13, 2, 2, False), ("枠連", 206, 3, 13, 2, 2, False),
    ("馬連", 245, 3, 16, 4, 3, False), ("ワイド", 293, 7, 16, 4, 3, False),
    ("馬単", 453, 6, 16, 4, 3, True), ("3連複", 549, 3, 18, 6, 3, False), ("3連単", 603, 6, 19, 6, 4, True),
)


class ParseError(ValueError):
    pass


def _s(rec: bytes, a: int, b: int) -> str:
    return rec[a:b].decode("cp932", "replace")


def _int(t: str) -> int | None:
    t = t.strip()
    return int(t) if t.isdigit() else None


def _key(rec: bytes) -> tuple[str, str]:
    """(race_id, race_date)。位置 12〜27(1 始まり)の 開催年・月日・場・回・日・R。"""
    year, mmdd, jj, kk, hh, rr = _s(rec, 11, 15), _s(rec, 15, 19), _s(rec, 19, 21), _s(rec, 21, 23), _s(rec, 23, 25), _s(rec, 25, 27)
    for name, v in (("開催年", year), ("月日", mmdd), ("回", kk), ("日", hh), ("R", rr)):
        if not v.isdigit():
            raise ParseError(f"{name} に数字以外: {v!r}")
    if not (jj.isascii() and jj.isalnum()):  # 海外(区分 B)の場コードは英字 + 数字(A0〜)。中央・地方は数字
        raise ParseError(f"場 に英数字以外: {jj!r}")
    return f"{year}{jj}{kk}{hh}{rr}", f"{year}-{mmdd[:2]}-{mmdd[2:]}"


def _made(rec: bytes) -> str:
    m = _s(rec, 3, 11)
    if not m.isdigit():
        raise ParseError(f"作成年月日に数字以外: {m!r}")
    return f"{m[:4]}-{m[4:6]}-{m[6:]}"


def record_type(rec: bytes) -> str:
    return rec[:2].decode("ascii", "replace")


def body(rec: bytes) -> bytes:
    """末尾の CRLF(仕様のレコード区切り)があれば落とす。fetch_race.ps1・split_line・target_src は落とした形を渡す。"""
    return rec[:-2] if rec.endswith(b"\r\n") else rec


@dataclass(frozen=True)
class RA:
    race_id: str
    date: str
    kind: str
    made_on: str
    track_code: str
    kai: int
    day: int
    race_number: int
    name: str
    grade: str
    type_code: str  # 競走種別(11 2歳 … 18・19 障害)
    symbol_code: str
    weight_code: str
    cond_code: str  # 最若年条件(701 新馬・703 未勝利・005 1勝 … 999 OP)
    cond_codes: tuple[str, str, str, str]  # 2歳・3歳・4歳・5歳以上
    distance: int | None
    track: str  # トラックコード
    surface: str | None  # 芝 / ダート / サンド / None(障害・不明)
    is_jump: bool
    course: str
    post_time: str | None  # "HH:MM"
    n_entries: int | None
    n_runners: int | None
    n_finished: int | None
    weather: str
    turf_cond: str
    dirt_cond: str
    passing: tuple[str, str, str, str]  # コーナー通過順位(1〜4 コーナー、"corner|周回|順位" の生)


def surface_of(track: str, type_code: str) -> tuple[str | None, bool]:
    jump = track >= "51" or type_code in JUMP_TYPES
    if jump:
        return None, True
    if track in TURF:
        return "芝", False
    if track in DIRT:
        return "ダート", False
    if track in SAND:
        return "サンド", False
    return None, False


def parse_ra(rec: bytes) -> RA:
    rec = body(rec)
    if len(rec) != RA_LEN:
        raise ParseError(f"RA の長さが {RA_LEN} でない(長さ {len(rec)})")
    if record_type(rec) != "RA":
        raise ParseError(f"種別が RA でない: {rec[:2]!r}")
    kind = _s(rec, 2, 3)
    if kind not in RACE_KINDS:
        raise ParseError(f"RA のデータ区分が不明: {kind!r}")
    rid, date = _key(rec)
    track, type_code = _s(rec, 705, 707), _s(rec, 616, 618)
    surface, jump = surface_of(track, type_code)
    post = _s(rec, 873, 877)
    passing = tuple(_s(rec, 981 + 72 * i, 981 + 72 * (i + 1)).rstrip() for i in range(4))
    return RA(
        race_id=rid, date=date, kind=kind, made_on=_made(rec), track_code=rid[4:6], kai=int(rid[6:8]), day=int(rid[8:10]),
        race_number=int(rid[10:12]), name=_s(rec, 32, 92).strip(), grade=_s(rec, 614, 615).strip(), type_code=type_code,
        symbol_code=_s(rec, 618, 621), weight_code=_s(rec, 621, 622), cond_code=_s(rec, 634, 637),
        cond_codes=(_s(rec, 622, 625), _s(rec, 625, 628), _s(rec, 628, 631), _s(rec, 631, 634)),
        distance=_int(_s(rec, 697, 701)) or None, track=track, surface=surface, is_jump=jump, course=_s(rec, 709, 711).strip(),
        post_time=f"{post[:2]}:{post[2:]}" if post.isdigit() and post != "0000" else None,
        n_entries=_int(_s(rec, 881, 883)), n_runners=_int(_s(rec, 883, 885)), n_finished=_int(_s(rec, 885, 887)),
        weather=_s(rec, 887, 888), turf_cond=_s(rec, 888, 889), dirt_cond=_s(rec, 889, 890), passing=passing,  # type: ignore[arg-type]
    )


@dataclass(frozen=True)
class SE:
    race_id: str
    date: str
    kind: str
    made_on: str
    horse_number: int | None
    horse_id: str
    horse_name: str
    sex: str
    age: int | None
    trainer_code: str
    trainer_name: str
    weight_carried: float | None
    blinker: bool
    jockey_code: str
    jockey_name: str
    body_weight: int | None
    body_weight_diff: int | None
    abnormal: str | None  # None / 取消 / 発走除外 / 競走除外 / 中止 / 失格 / 再騎乗 / 降着
    finish_raw: int | None  # 入線順位
    finish: int | None  # 確定着順(0 = 無し → None)
    time: float | None  # 走破タイム(秒)
    margin_code: str
    corners: tuple[int | None, int | None, int | None, int | None]
    win_odds: float | None
    win_pop: int | None
    time_diff: float | None  # 1着馬とのタイム差(秒、1着は 2着との差を負で)。取消等は None
    running_style: str


def _time(t: str) -> float | None:
    if not t.isdigit() or int(t) == 0:
        return None
    return int(t[0]) * 60 + int(t[1:3]) + int(t[3]) / 10


def _tdiff(t: str) -> float | None:
    if len(t) != 4 or t[0] not in "+-" or not t[1:].isdigit() or t == "9999":
        return None
    v = int(t[1:]) / 10
    return -v if t[0] == "-" else v


def parse_se(rec: bytes) -> SE:
    rec = body(rec)
    if len(rec) != SE_LEN:
        raise ParseError(f"SE の長さが {SE_LEN} でない(長さ {len(rec)})")
    if record_type(rec) != "SE":
        raise ParseError(f"種別が SE でない: {rec[:2]!r}")
    kind = _s(rec, 2, 3)
    if kind not in RACE_KINDS:
        raise ParseError(f"SE のデータ区分が不明: {kind!r}")
    rid, date = _key(rec)
    hid = _s(rec, 30, 40)
    if not hid.isdigit():
        raise ParseError(f"血統登録番号に数字以外: {hid!r}")
    odds = _s(rec, 359, 363)
    bw = _s(rec, 324, 327)
    bwd = _s(rec, 328, 331)
    sign = _s(rec, 327, 328)
    finish = _int(_s(rec, 334, 336))
    wc = _int(_s(rec, 288, 291))
    return SE(
        race_id=rid, date=date, kind=kind, made_on=_made(rec), horse_number=_int(_s(rec, 28, 30)) or None, horse_id=hid,
        horse_name=_s(rec, 40, 76).strip(), sex=_s(rec, 78, 79), age=_int(_s(rec, 82, 84)), trainer_code=_s(rec, 85, 90),
        trainer_name=_s(rec, 90, 98).strip(), weight_carried=wc / 10 if wc else None, blinker=_s(rec, 294, 295) == "1",
        jockey_code=_s(rec, 296, 301), jockey_name=_s(rec, 306, 314).strip(),
        body_weight=int(bw) if bw.isdigit() and 2 <= int(bw) <= 998 else None,
        body_weight_diff=(int(bwd) * (-1 if sign == "-" else 1)) if bwd.isdigit() and int(bwd) < 999 else None,
        abnormal=ABNORMAL.get(_s(rec, 331, 332)), finish_raw=_int(_s(rec, 332, 334)) or None, finish=finish or None,
        time=_time(_s(rec, 338, 342)), margin_code=_s(rec, 342, 345),
        corners=tuple(_int(_s(rec, 351 + 2 * i, 353 + 2 * i)) or None for i in range(4)),  # type: ignore[arg-type]
        win_odds=(int(odds) / 10) if odds.isdigit() and int(odds) > 0 else None, win_pop=_int(_s(rec, 363, 365)) or None,
        time_diff=_tdiff(_s(rec, 531, 535)), running_style=_s(rec, 552, 553),
    )


@dataclass(frozen=True)
class Payout:
    bet_type: str
    combination: str  # 本体と同じ "2-6" の形(馬単・3連単は順のまま、他は昇順)
    payout_yen: int
    popularity_rank: int | None


@dataclass(frozen=True)
class HR:
    race_id: str
    date: str
    kind: str
    made_on: str
    n_entries: int | None
    n_runners: int | None
    refunded: tuple[int, ...]  # 返還の馬番
    payouts: tuple[Payout, ...]


def _combo(raw: str, width: int, ordered: bool) -> str | None:
    """"0206" → "2-6"。全部 0 か空は None(発売なし・特払・不成立)。"""
    if not raw.strip() or not raw.isdigit() or int(raw) == 0:
        return None
    nums = [int(raw[i:i + width]) for i in range(0, len(raw), width)]
    if not ordered:
        nums = sorted(nums)
    return "-".join(str(n) for n in nums)


def parse_hr(rec: bytes) -> HR:
    rec = body(rec)
    if len(rec) != HR_LEN:
        raise ParseError(f"HR の長さが {HR_LEN} でない(長さ {len(rec)})")
    if record_type(rec) != "HR":
        raise ParseError(f"種別が HR でない: {rec[:2]!r}")
    kind = _s(rec, 2, 3)
    if kind not in HR_KINDS:
        raise ParseError(f"HR のデータ区分が不明: {kind!r}")
    rid, date = _key(rec)
    refunded = tuple(i + 1 for i in range(28) if _s(rec, 58 + i, 59 + i) == "1")
    pays = []
    for name, pos, rep, width, cw, pw, ordered in BET_TYPES:
        for k in range(rep):
            a = pos + width * k
            combo = _combo(_s(rec, a, a + cw), 2, ordered)  # 馬番は 2 桁ずつ
            yen, pop = _s(rec, a + cw, a + cw + 9), _s(rec, a + cw + 9, a + cw + 9 + pw)
            if combo is None or not yen.strip().isdigit() or int(yen) == 0:
                continue
            pays.append(Payout(name, combo, int(yen), _int(pop)))
    return HR(race_id=rid, date=date, kind=kind, made_on=_made(rec), n_entries=_int(_s(rec, 27, 29)), n_runners=_int(_s(rec, 29, 31)),
              refunded=refunded, payouts=tuple(pays))


def split_line(line: bytes) -> tuple[str, bytes]:
    """fetch_race.ps1 の 1 行(filename<TAB>record)。"""
    line = line.rstrip(b"\r\n")
    if b"\t" not in line:
        raise ParseError("タブが無い行")
    f, rec = line.split(b"\t", 1)
    return f.decode("ascii", "replace"), rec
