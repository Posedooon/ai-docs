"""JV-Data の RA・SE・HR を keiba.db と同じ形の行に直し、keiba_jv.db に積む(reports/phase197_jv_central_db_design.md)。

位置は docs/jravan/JV-Data4901.xlsx のフォーマットの表(1 始まり)を 0 始まりに直した物。全角が混じるので bytes(cp932)で切る。
phase163 の scripts/jvhist/records.py と同じ位置を使うが、import はしない(設計 D3)。
表し方は netkeiba の parser.py の出力に合わせる(馬場「稍重」、性齢「牡3」、着差「1.1/2」、通過「3-3-2-1」)。
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from keiba_ai import storage

RA_LEN, SE_LEN, HR_LEN = 1270, 553, 717  # 仕様のレコード長 1272・555・719 から末尾の CRLF を除いた物
# データ区分(RA・SE)。races・entries に入れるのは全馬の着順がある 5・6・7 だけ(設計 D3a)
RESULT_KINDS = {"5": 1, "6": 2, "7": 3}
EXT_KINDS = {"A", "B"}  # 中央馬の地方(A)・海外(B)の走(ES_DATA)
PRE_KINDS = {"1", "2", "3", "4"}  # 出走馬名表・出馬表・3〜5 着までの速報(入れずに数える)
HR_RANK = {"1": 1, "2": 2}

TRACKS = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
          "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
WEATHER = {"1": "晴", "2": "曇", "3": "雨", "4": "小雨", "5": "雪", "6": "小雪"}
GOING = {"1": "良", "2": "稍重", "3": "重", "4": "不良"}
SEX = {"1": "牡", "2": "牝", "3": "セ"}
EAST_WEST = {"1": "美浦", "2": "栗東", "3": "地方", "4": "外国"}
ABNORMAL = {"1": "取消", "2": "発走除外", "3": "競走除外", "4": "中止", "5": "失格", "6": "再騎乗", "7": "降着"}
GRADE = {"A": "G1", "B": "G2", "C": "G3", "D": "重賞", "E": "特別", "F": "J.G1", "G": "J.G2", "H": "J.G3", "L": "L"}
# 競走種別 → (年齢の文字, 障害か)。netkeiba の race_name「3歳以上障害未勝利」・conditions「サラ系３歳以上」に合わせる
RACE_TYPE = {"11": ("2歳", False), "12": ("3歳", False), "13": ("3歳以上", False), "14": ("4歳以上", False),
             "18": ("3歳以上", True), "19": ("4歳以上", True)}
COND = {"701": "新馬", "702": "未出走", "703": "未勝利", "005": "1勝クラス", "010": "2勝クラス", "016": "3勝クラス", "999": "オープン"}
WEIGHT_TYPE = {"1": "ハンデ", "2": "別定", "3": "馬齢", "4": "定量"}
MARGIN = {"A": "アタマ", "D": "同着", "H": "ハナ", "K": "クビ", "T": "大", "Z": "10"}

# 取り置き(research_policy 14.7)。過去走として読むのは可、評価・集計からは外す(設計 D9)
HOLDOUT_CENTRAL = ("2026-01-01", "2026-09-30")
HOLDOUT_NAR = ("2026-07-01", "2026-09-30")


class ParseError(ValueError):
    pass


def _s(rec: bytes, a: int, b: int) -> str:
    return rec[a:b].decode("cp932", "replace")


def _int(t: str) -> int | None:
    t = t.strip()
    return int(t) if t.isdigit() else None


def body(rec: bytes) -> bytes:
    return rec[:-2] if rec.endswith(b"\r\n") else rec


def record_type(rec: bytes) -> str:
    return rec[:2].decode("ascii", "replace")


def _head(rec: bytes, length: int, rtype: str) -> tuple[str, str, str, str]:
    """(データ区分, 作成日, race_id, 開催日)。race_id は netkeiba と同じ「開催年 + 場 + 回 + 日 + R」の 12 桁。"""
    if len(rec) != length:
        raise ParseError(f"{rtype} の長さが {length} でない(長さ {len(rec)})")
    if record_type(rec) != rtype:
        raise ParseError(f"種別が {rtype} でない: {rec[:2]!r}")
    kind, made = _s(rec, 2, 3), _s(rec, 3, 11)
    year, mmdd, jj, kk, hh, rr = _s(rec, 11, 15), _s(rec, 15, 19), _s(rec, 19, 21), _s(rec, 21, 23), _s(rec, 23, 25), _s(rec, 25, 27)
    if not made.isdigit():
        raise ParseError(f"作成年月日に数字以外: {made!r}")
    for name, v in (("開催年", year), ("月日", mmdd), ("回", kk), ("日", hh), ("R", rr)):
        if not v.isdigit():
            raise ParseError(f"{name} に数字以外: {v!r}")
    if not (jj.isascii() and jj.isalnum()):  # 海外の場コードは英字 + 数字
        raise ParseError(f"場 に英数字以外: {jj!r}")
    return kind, f"{made[:4]}-{made[4:6]}-{made[6:]}", f"{year}{jj}{kk}{hh}{rr}", f"{year}-{mmdd[:2]}-{mmdd[2:]}"


def is_holdout(date: str, nar: bool = False) -> bool:
    lo, hi = HOLDOUT_NAR if nar else HOLDOUT_CENTRAL
    return lo <= date <= hi


def surface_direction(track: str) -> tuple[str | None, str | None, bool]:
    """トラックコード → (面, 回り, 障害か)。障害は netkeiba と同じく面・回りを空にする。"""
    if not track.isdigit():
        return None, None, False
    t = int(track)
    if t >= 51:
        return None, None, True
    if 10 <= t <= 22:
        return "芝", "直" if t == 10 else ("左" if t <= 16 else "右"), False
    if t in (23, 25, 27):
        return ("サンド" if t == 27 else "ダート"), "左", False
    if t in (24, 26, 28):
        return ("サンド" if t == 28 else "ダート"), "右", False
    if t == 29:
        return "ダート", "直", False
    return None, None, False


def _zen(text: str) -> str:
    """数字を全角に(netkeiba の conditions は「サラ系３歳」「１勝クラス」)。"""
    return text.translate(str.maketrans("0123456789", "０１２３４５６７８９"))


def margin_text(code: str) -> str | None:
    """着差コード(3 桁)→ netkeiba の着差の文字。"_12" → "1/2"、"112" → "1.1/2"、"3__" → "3"。"""
    c = code.replace(" ", "_")
    if not c.strip("_"):
        return None
    if c[0] in MARGIN:
        return MARGIN[c[0]]
    whole = "" if c[0] == "_" else c[0]
    frac = f"{c[1]}/{c[2]}" if c[1:3].isdigit() else ""
    if whole and frac:
        return f"{whole}.{frac}"
    return whole or frac or None


def parse_ra(rec: bytes) -> dict[str, Any]:
    rec = body(rec)
    kind, made, rid, date = _head(rec, RA_LEN, "RA")
    track = _s(rec, 705, 707)
    surface, direction, jump = surface_direction(track)
    type_code, cond_code = _s(rec, 616, 618), _s(rec, 634, 637)
    if type_code in ("18", "19"):
        jump = True
    turf, dirt = _s(rec, 888, 889), _s(rec, 889, 890)
    # 障害の「芝→ダート」(トラック 52)は netkeiba と同じくダートの馬場(phase197 突き合わせ 11/03)
    use_turf = surface == "芝" or (jump and track != "52" and turf in GOING)
    going = GOING.get(turf if use_turf else dirt)
    post = _s(rec, 873, 877)
    prizes = [_int(_s(rec, 713 + 8 * i, 721 + 8 * i)) for i in range(5)]
    # 同着で分ける前の本賞金(netkeiba の表示はこちら)。値があるのは同着で変わった着だけ
    before = [_int(_s(rec, 769 + 8 * i, 777 + 8 * i)) for i in range(5)]
    prizes = [b if b else p for b, p in zip(before, prizes)]
    name = _s(rec, 32, 92).replace("　", " ").strip()
    short = _s(rec, 572, 592).replace("　", " ").strip()
    return {
        "race_id": rid, "date": date, "kind": kind, "made_on": made, "track_code": rid[4:6], "kai": int(rid[6:8]),
        "day": int(rid[8:10]), "race_number": int(rid[10:12]), "name": name, "short_name": short,
        "grade_code": _s(rec, 614, 615).strip(), "type_code": type_code, "symbol_code": _s(rec, 618, 621),
        "weight_code": _s(rec, 621, 622), "cond_code": cond_code, "distance": _int(_s(rec, 697, 701)) or None,
        "track": track, "surface": surface, "direction": direction, "is_jump": jump, "course": _s(rec, 709, 711).strip(),
        "post_time": f"{post[:2]}:{post[2:]}" if post.isdigit() and post != "0000" else None,
        "n_entries": _int(_s(rec, 881, 883)), "n_runners": _int(_s(rec, 883, 885)), "n_finished": _int(_s(rec, 885, 887)),
        "weather": WEATHER.get(_s(rec, 887, 888)), "going": going, "turf_cond": turf, "dirt_cond": dirt,
        "prizes": [p / 100 if p is not None else None for p in prizes],  # 百円 → 万円
        "first_3f": _tenth(_s(rec, 969, 972)), "last_3f": _tenth(_s(rec, 975, 978)),
        # phase202 M6: 200m ごとのラップ(25 個、無い区間は省く)・前後 4F・障害の 1 マイルの通過
        "laps": [v for v in (_tenth(_s(rec, 890 + 3 * i, 893 + 3 * i)) for i in range(25)) if v is not None],
        "first_4f": _tenth(_s(rec, 972, 975)), "last_4f": _tenth(_s(rec, 978, 981)), "jump_mile": _mst(_s(rec, 965, 969)),
    }


def _mst(t: str) -> float | None:
    """「分 1 桁 + 秒 2 桁 + 0.1 秒 1 桁」(1572 = 1 分 57 秒 2)→ 秒。"""
    return int(t[0]) * 60 + int(t[1:3]) + int(t[3]) / 10 if t.isdigit() and int(t) > 0 else None


def _tenth(t: str) -> float | None:
    return int(t) / 10 if t.isdigit() and 0 < int(t) < 999 else None


def race_name(ra: dict[str, Any]) -> str | None:
    """本題があればそれ、一般競走は netkeiba と同じ「3歳以上障害未勝利」「2歳新馬」「4歳以上1勝クラス」の形に組む。"""
    if ra["name"]:
        return ra["short_name"] or ra["name"]
    age, jump = RACE_TYPE.get(ra["type_code"], ("", ra["is_jump"]))
    cond = COND.get(ra["cond_code"])
    if cond is None:
        return None
    if cond == "オープン":
        cond = "OP"
    return f"{age}{'障害' if jump else ''}{cond}"


def conditions_text(ra: dict[str, Any]) -> str:
    """netkeiba の RaceData02 と同じ並びの文字列(読み手は「障害」「新馬」「未勝利」「１勝」「オープン」「本賞金:」だけを見る)。

    例: 「3回 東京 1日目 サラ系３歳 未勝利 牝[指] 馬齢 16頭 本賞金:550,220,140,83,55万円」。記号は簡略(数字のコードのまま入れない)。
    """
    age, jump = RACE_TYPE.get(ra["type_code"], ("", ra["is_jump"]))
    kind = f"障害{_zen(age)}" if jump else f"サラ系{_zen(age)}"
    cond = _zen(COND.get(ra["cond_code"], ""))
    prizes = ",".join(f"{p:g}" for p in ra["prizes"] if p)
    parts = [f"{ra['kai']}回", TRACKS.get(ra["track_code"], ra["track_code"]), f"{ra['day']}日目", kind, cond,
             WEIGHT_TYPE.get(ra["weight_code"], ""), f"{ra['n_entries']}頭" if ra["n_entries"] else "",
             f"本賞金:{prizes}万円" if prizes else ""]
    return " ".join(p for p in parts if p)


def race_row(ra: dict[str, Any]) -> dict[str, Any]:
    """storage.py の races の形。"""
    return {"race_id": ra["race_id"], "date": ra["date"], "track_code": ra["track_code"],
            "track_name": TRACKS.get(ra["track_code"]), "race_number": ra["race_number"], "race_name": race_name(ra),
            "grade": GRADE.get(ra["grade_code"]), "surface": ra["surface"], "distance_m": ra["distance"],
            "direction": ra["direction"], "weather": ra["weather"], "track_condition": ra["going"],
            "head_count": ra["n_entries"], "conditions": conditions_text(ra)}


def parse_se(rec: bytes) -> dict[str, Any]:
    rec = body(rec)
    kind, made, rid, date = _head(rec, SE_LEN, "SE")
    hid = _s(rec, 30, 40)
    if not hid.isdigit():
        raise ParseError(f"血統登録番号に数字以外: {hid!r}")
    odds, bw, bwd, sign = _s(rec, 359, 363), _s(rec, 324, 327), _s(rec, 328, 331), _s(rec, 327, 328)
    wc = _int(_s(rec, 288, 291))
    corners = [_int(_s(rec, 351 + 2 * i, 353 + 2 * i)) or None for i in range(4)]
    t = _s(rec, 338, 342)
    return {
        "race_id": rid, "date": date, "kind": kind, "made_on": made, "post_position": _int(_s(rec, 27, 28)) or None,
        "horse_number": _int(_s(rec, 28, 30)) or None, "horse_id": hid,
        "horse_name": _s(rec, 40, 76).replace("　", " ").strip(), "sex": SEX.get(_s(rec, 78, 79)),
        "age": _int(_s(rec, 82, 84)), "east_west": _s(rec, 84, 85), "trainer_code": _s(rec, 85, 90),
        "trainer_name": _s(rec, 90, 98).replace("　", " ").strip(), "weight_carried": wc / 10 if wc else None,
        "blinker": _s(rec, 294, 295) == "1", "jockey_code": _s(rec, 296, 301),
        "jockey_name": _s(rec, 306, 314).replace("　", " ").strip(),
        "body_weight": int(bw) if bw.isdigit() and 2 <= int(bw) <= 998 else None,
        "body_weight_diff": (int(bwd) * (-1 if sign == "-" else 1)) if bwd.isdigit() and int(bwd) < 999 else None,
        "abnormal": ABNORMAL.get(_s(rec, 331, 332)), "finish_raw": _int(_s(rec, 332, 334)) or None,
        "finish": _int(_s(rec, 334, 336)) or None, "dead_heat": _s(rec, 336, 337) == "1",
        "time": int(t[0]) * 60 + int(t[1:3]) + int(t[3]) / 10 if t.isdigit() and int(t) > 0 else None,
        "margin_code": _s(rec, 342, 345), "margin_plus": (_s(rec, 345, 348), _s(rec, 348, 351)), "corners": corners,
        "win_odds": int(odds) / 10 if odds.isdigit() and int(odds) > 0 else None, "win_pop": _int(_s(rec, 363, 365)) or None,
        "last_3f": _tenth(_s(rec, 390, 393)), "running_style": _s(rec, 552, 553).strip(),
    }


def entry_row(se: dict[str, Any]) -> dict[str, Any]:
    """storage.py の entries の形。取消・除外は着順・タイム・オッズを空に(model_v2.split_runners の約束)。"""
    scratched = se["abnormal"] in ("取消", "発走除外", "競走除外")
    finished = se["abnormal"] not in ("取消", "発走除外", "競走除外", "中止", "失格")
    passing = "-".join(str(c) for c in se["corners"] if c)
    margin = margin_text(se["margin_code"]) if finished else None
    plus = [t for t in (margin_text(c) for c in reversed(se.get("margin_plus", ("", "")))) if t]
    if margin and plus:  # 前の馬が失格・降着のとき「3+ハナ」(netkeiba の表し方)
        margin = "+".join(plus + [margin])
    if se["abnormal"] == "降着" and margin is None and se["finish_raw"]:
        margin = f"{se['finish_raw']}位降着"  # netkeiba の表し方
    timed = finished or se["abnormal"] == "失格"  # 失格もタイムは残す(netkeiba と同じ)
    return {"race_id": se["race_id"], "horse_id": se["horse_id"], "post_position": se["post_position"],
            "horse_number": se["horse_number"], "horse_name": se["horse_name"],
            "sex_age": f"{se['sex'] or ''}{se['age'] if se['age'] is not None else ''}" or None,
            "weight_carried": se["weight_carried"], "jockey_name": se["jockey_name"] or None,
            "jockey_id": se["jockey_code"] if se["jockey_code"].strip("0 ") else None,
            "trainer_name": se["trainer_name"] or None, "affiliation": EAST_WEST.get(se["east_west"]),
            "body_weight": se["body_weight"], "body_weight_diff": se["body_weight_diff"],
            "finish_position": se["finish"] if finished else None, "time": se["time"] if timed else None,
            "margin": margin, "passing_order": passing or None,
            "final_3f": se["last_3f"] if finished else None,
            "win_odds": None if scratched else se["win_odds"], "popularity": None if scratched else se["win_pop"]}


def _combo(raw: str, width: int, ordered: bool) -> str | None:
    if not raw.strip() or not raw.isdigit() or int(raw) == 0:
        return None
    nums = [int(raw[i:i + width]) for i in range(0, len(raw), width)]
    return "-".join(str(n) for n in (nums if ordered else sorted(nums)))


# (名前, 位置(0 始まり), 繰返, 1 件の長さ, 組の桁, 1 頭の桁, 人気の桁, 並びを保つか)。枠連の組は枠番 1 桁ずつ
BET_TYPES = (
    ("単勝", 102, 3, 13, 2, 2, 2, False), ("複勝", 141, 5, 13, 2, 2, 2, False), ("枠連", 206, 3, 13, 2, 1, 2, False),
    ("馬連", 245, 3, 16, 4, 2, 3, False), ("ワイド", 293, 7, 16, 4, 2, 3, False),
    ("馬単", 453, 6, 16, 4, 2, 3, True), ("3連複", 549, 3, 18, 6, 2, 3, False), ("3連単", 603, 6, 19, 6, 2, 4, True),
)


def parse_hr(rec: bytes) -> dict[str, Any]:
    rec = body(rec)
    kind, made, rid, date = _head(rec, HR_LEN, "HR")
    pays = []
    for name, pos, rep, size, cw, w, pw, ordered in BET_TYPES:
        for k in range(rep):
            a = pos + size * k
            combo = _combo(_s(rec, a, a + cw), w, ordered)
            yen, pop = _s(rec, a + cw, a + cw + 9), _s(rec, a + cw + 9, a + cw + 9 + pw)
            if combo is None or not yen.strip().isdigit() or int(yen) == 0:
                continue
            pays.append({"race_id": rid, "bet_type": name, "combination": combo, "payout_yen": int(yen),
                         "popularity_rank": _int(pop)})
    return {"race_id": rid, "date": date, "kind": kind, "made_on": made, "n_entries": _int(_s(rec, 27, 29)),
            "n_runners": _int(_s(rec, 29, 31)),
            "refunded": [i + 1 for i in range(28) if _s(rec, 58 + i, 59 + i) == "1"], "payouts": pays}


UM_LEN = 1607  # 競走馬マスタ(仕様のレコード長 1609 から CRLF を除いた物)
UM_KINDS = {"1", "2", "3", "4", "9", "0"}  # 新規・馬名変更・再登録・その他更新・抹消・削除
BREED = {"1": "サラ", "2": "サラ系", "3": "準サラ", "4": "軽半", "5": "アア", "6": "アラ系", "7": "アラブ", "8": "中半"}
COAT = {"01": "栗毛", "02": "栃栗毛", "03": "鹿毛", "04": "黒鹿毛", "05": "青鹿毛", "06": "青毛", "07": "芦毛", "08": "栗粕毛",
        "09": "鹿粕毛", "10": "青粕毛", "11": "白毛"}


def _ymd(t: str) -> str | None:
    return f"{t[:4]}-{t[4:6]}-{t[6:]}" if t.isdigit() and int(t) > 0 else None


def _txt(rec: bytes, a: int, b: int) -> str | None:
    return _s(rec, a, b).replace("　", " ").strip() or None


def parse_um(rec: bytes) -> dict[str, Any]:
    """競走馬マスタ(phase202 M1〜M3)。賞金累計・着回数・脚質傾向・登録レース数は読まない(作成日の時点の累計でリークになる)。"""
    rec = body(rec)
    if len(rec) != UM_LEN:
        raise ParseError(f"UM の長さが {UM_LEN} でない(長さ {len(rec)})")
    if record_type(rec) != "UM":
        raise ParseError(f"種別が UM でない: {rec[:2]!r}")
    kind, made, hid = _s(rec, 2, 3), _s(rec, 3, 11), _s(rec, 11, 21)
    if kind not in UM_KINDS or not made.isdigit() or not hid.isdigit():
        raise ParseError(f"UM の区分・作成日・番号が読めない: {kind!r} {made!r} {hid!r}")
    ped = []
    for i in range(14):  # 父・母・父父・父母・母父・母母・… の順
        a = 204 + 46 * i
        ped.append({"id": _s(rec, a, a + 10).strip() or None, "name": _txt(rec, a + 10, a + 46)})
    return {
        "horse_id": hid, "kind": kind, "made_on": _ymd(made), "retired_now": _s(rec, 21, 22), "registered_on": _ymd(_s(rec, 22, 30)),
        "retired_on_now": _ymd(_s(rec, 30, 38)), "birth_date": _ymd(_s(rec, 38, 46)), "horse_name": _txt(rec, 46, 82),
        "name_kana": _txt(rec, 82, 118), "name_en": _txt(rec, 118, 178), "mark_now": _s(rec, 198, 200),
        "sex_now": SEX.get(_s(rec, 200, 201)),  # 去勢で変わる(今の値)。レースの時点の性別は SE を使う
        "breed": BREED.get(_s(rec, 201, 202)), "coat": COAT.get(_s(rec, 202, 204)), "pedigree": ped,
        "east_west_now": EAST_WEST.get(_s(rec, 848, 849)), "trainer_code_now": _s(rec, 849, 854).strip() or None,
        "trainer_now": _txt(rec, 854, 862), "breeder_code": _s(rec, 882, 890).strip() or None, "breeder": _txt(rec, 890, 962),
        "origin": _txt(rec, 962, 982), "owner_code_now": _s(rec, 982, 988).strip() or None, "owner_now": _txt(rec, 988, 1052),
    }


KS_LEN, CH_LEN = 4171, 3860  # 騎手・調教師マスタ(仕様のレコード長 4173・3862 から CRLF を除いた物)
PERSON_KINDS = {"1", "2", "0"}  # 新規登録・更新・削除
PERSON_SEX = {"1": "男", "2": "女"}


def _person_head(rec: bytes, length: int, rtype: str) -> tuple[str, str, str]:
    rec_len = len(rec)
    if rec_len != length:
        raise ParseError(f"{rtype} の長さが {length} でない(長さ {rec_len})")
    if record_type(rec) != rtype:
        raise ParseError(f"種別が {rtype} でない: {rec[:2]!r}")
    kind, made, code = _s(rec, 2, 3), _s(rec, 3, 11), _s(rec, 11, 16)
    if kind not in PERSON_KINDS or not made.isdigit() or not code.isdigit():
        raise ParseError(f"{rtype} の区分・作成日・コードが読めない: {kind!r} {made!r} {code!r}")
    return kind, _ymd(made), code


def parse_ks(rec: bytes) -> dict[str, Any]:
    """騎手マスタ(phase217 J1〜J3・reviewer 5)。成績の累計・最近の重賞勝ち・初騎乗・初勝利は読まない(作成日の時点の累計)。
    略称・免許交付日・抹消・騎乗資格・見習・東西・招待地域・所属厩舎は今の時点の値(_now)。"""
    rec = body(rec)
    kind, made, code = _person_head(rec, KS_LEN, "KS")
    return {"code": code, "kind": kind, "made_on": made, "name": _txt(rec, 41, 75), "name_kana": _txt(rec, 109, 139),
            "name_en": _txt(rec, 147, 227), "sex": PERSON_SEX.get(_s(rec, 227, 228)), "birth_date": _ymd(_s(rec, 33, 41)),
            "now": {"name_short_now": _txt(rec, 139, 147), "licensed_on_now": _ymd(_s(rec, 17, 25)),
                    "retired_now": _s(rec, 16, 17), "retired_on_now": _ymd(_s(rec, 25, 33)), "qual_now": _s(rec, 228, 229),
                    "apprentice_now": _s(rec, 229, 230), "east_west_now": EAST_WEST.get(_s(rec, 230, 231)),
                    "invite_area_now": _txt(rec, 231, 251),
                    "stable_trainer_code_now": _s(rec, 251, 256).strip("0 ") and _s(rec, 251, 256) or None,
                    "stable_trainer_now": _txt(rec, 256, 264)}}


def parse_ch(rec: bytes) -> dict[str, Any]:
    """調教師マスタ(phase217)。成績の累計・最近の重賞勝ちは読まない。略称・免許交付日・抹消・東西・招待地域は今の値。"""
    rec = body(rec)
    kind, made, code = _person_head(rec, CH_LEN, "CH")
    return {"code": code, "kind": kind, "made_on": made, "name": _txt(rec, 41, 75), "name_kana": _txt(rec, 75, 105),
            "name_en": _txt(rec, 113, 193), "sex": PERSON_SEX.get(_s(rec, 193, 194)), "birth_date": _ymd(_s(rec, 33, 41)),
            "now": {"name_short_now": _txt(rec, 105, 113), "licensed_on_now": _ymd(_s(rec, 17, 25)),
                    "retired_now": _s(rec, 16, 17), "retired_on_now": _ymd(_s(rec, 25, 33)),
                    "east_west_now": EAST_WEST.get(_s(rec, 194, 195)), "invite_area_now": _txt(rec, 195, 215)}}


# ---- keiba_jv.db ----------------------------------------------------------------------------------------------

JV_SCHEMA = """
CREATE TABLE IF NOT EXISTS races_jv (
    race_id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL, cancelled INTEGER NOT NULL DEFAULT 0,
    kai INTEGER, day INTEGER, grade_code TEXT, type_code TEXT, symbol_code TEXT, weight_code TEXT, cond_code TEXT,
    track TEXT, course TEXT, post_time TEXT, n_entries INTEGER, n_runners INTEGER, n_finished INTEGER,
    turf_cond TEXT, dirt_cond TEXT, prizes TEXT, first_3f REAL, last_3f REAL, holdout INTEGER NOT NULL, src_file TEXT,
    laps TEXT, first_4f REAL, last_4f REAL, jump_mile REAL
);
CREATE TABLE IF NOT EXISTS entries_jv (
    race_id TEXT NOT NULL, horse_number INTEGER NOT NULL, horse_id TEXT NOT NULL, date TEXT NOT NULL, kind TEXT NOT NULL,
    made_on TEXT NOT NULL, east_west TEXT, trainer_code TEXT, blinker INTEGER, abnormal TEXT, finish_raw INTEGER,
    finish INTEGER, dead_heat INTEGER, corners TEXT, running_style TEXT, holdout INTEGER NOT NULL, src_file TEXT,
    PRIMARY KEY (race_id, horse_number)
);
CREATE TABLE IF NOT EXISTS payout_heads (
    race_id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL, n_entries INTEGER,
    n_runners INTEGER, refunded TEXT, holdout INTEGER NOT NULL, src_file TEXT
);
CREATE TABLE IF NOT EXISTS races_ext (
    race_id TEXT PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL, track_code TEXT, name TEXT,
    surface TEXT, distance INTEGER, going TEXT, n_runners INTEGER, holdout INTEGER NOT NULL, src_file TEXT
);
CREATE TABLE IF NOT EXISTS runs_ext (
    race_id TEXT NOT NULL, horse_id TEXT NOT NULL, date TEXT NOT NULL, kind TEXT NOT NULL, made_on TEXT NOT NULL,
    horse_number INTEGER, horse_name TEXT, abnormal TEXT, finish INTEGER, time REAL, win_odds REAL, win_pop INTEGER,
    holdout INTEGER NOT NULL, src_file TEXT, PRIMARY KEY (race_id, horse_id)
);
CREATE TABLE IF NOT EXISTS horses_jv (
    horse_id TEXT PRIMARY KEY, kind TEXT NOT NULL, made_on TEXT NOT NULL, horse_name TEXT, name_kana TEXT, name_en TEXT,
    birth_date TEXT, breed TEXT, coat TEXT, registered_on TEXT,
    sire_id TEXT, sire TEXT, dam_id TEXT, dam TEXT, damsire_id TEXT, damsire TEXT, pedigree TEXT,
    breeder_code TEXT, breeder TEXT, origin TEXT, src_file TEXT
);
-- 作成日の時点の値(去勢で変わる性別・馬記号・馬主・調教師・抹消)。過去のレースの特徴には使わない(phase202 M2)
CREATE TABLE IF NOT EXISTS horses_now (
    horse_id TEXT PRIMARY KEY, made_on TEXT NOT NULL, sex_now TEXT, mark_now TEXT, owner_code_now TEXT, owner_now TEXT,
    trainer_code_now TEXT, trainer_now TEXT, east_west_now TEXT, retired_now TEXT, retired_on_now TEXT
);
-- 騎手・調教師のマスタ(phase217)。結合はコードだけ。*_now は作成日の時点の値で、過去のレースの特徴には使わない
CREATE TABLE IF NOT EXISTS jockeys_jv (
    jockey_code TEXT PRIMARY KEY, kind TEXT NOT NULL, made_on TEXT NOT NULL, name TEXT, name_kana TEXT, name_en TEXT,
    sex TEXT, birth_date TEXT, src_file TEXT
);
CREATE TABLE IF NOT EXISTS jockeys_now (
    jockey_code TEXT PRIMARY KEY, made_on TEXT NOT NULL, name_short_now TEXT, licensed_on_now TEXT, retired_now TEXT,
    retired_on_now TEXT, qual_now TEXT, apprentice_now TEXT, east_west_now TEXT, invite_area_now TEXT,
    stable_trainer_code_now TEXT, stable_trainer_now TEXT
);
CREATE TABLE IF NOT EXISTS trainers_jv (
    trainer_code TEXT PRIMARY KEY, kind TEXT NOT NULL, made_on TEXT NOT NULL, name TEXT, name_kana TEXT, name_en TEXT,
    sex TEXT, birth_date TEXT, src_file TEXT
);
CREATE TABLE IF NOT EXISTS trainers_now (
    trainer_code TEXT PRIMARY KEY, made_on TEXT NOT NULL, name_short_now TEXT, licensed_on_now TEXT, retired_now TEXT,
    retired_on_now TEXT, east_west_now TEXT, invite_area_now TEXT
);
CREATE TABLE IF NOT EXISTS load_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
    files TEXT, counts TEXT, max_race_date TEXT, ok INTEGER NOT NULL DEFAULT 0
);
"""


_ADDED = {"load_log": (("last_file_ts", "TEXT"), ("error", "TEXT")),  # phase200 A4: 次の fromtime・失敗の理由
          "races_jv": (("laps", "TEXT"), ("first_4f", "REAL"), ("last_4f", "REAL"), ("jump_mile", "REAL"))}  # phase202 M6


DB_LOCK = Path(__file__).resolve().parents[2] / "data" / "raw" / "jravan" / "keiba_jv.lock"


class DbLock:
    """keiba_jv.db の書き手(作り直し・週次の更新・マスタ)どうしの排他(phase202 reviewer 3)。取れなければ止まる(待たない)。"""

    def __init__(self, path: Path = DB_LOCK, who: str = "keiba_jv"):
        self.path, self.who, self.fd = path, who, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise SystemExit(f"keiba_jv.db の書き手の lock がある({self.path.name})。他の書き手が動いているか前回の残り")
        os.write(self.fd, f"{self.who} {os.getpid()}".encode())
        return self

    def __exit__(self, *exc):
        os.close(self.fd)
        self.path.unlink(missing_ok=True)


def init_jv_db(conn: sqlite3.Connection) -> None:
    """keiba.db と同じ表(storage.init_db)+ JV だけの表。後から足した列は無ければ足す。"""
    storage.init_db(conn)
    conn.executescript(JV_SCHEMA)
    for table, cols in _ADDED.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, typ in cols:
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
    conn.commit()


def _newer(rank: int, made: str, row: tuple | None, ranks: dict[str, int]) -> bool:
    """(順位, 作成日) が既存より新しいか同じなら True(訂正 = 同じ区分で新しい作成日は上書き)。"""
    if row is None:
        return True
    return (rank, made) >= (ranks.get(row[0], 0), row[1])


def load_record(conn: sqlite3.Connection, rec: bytes, src: str, counts: dict[str, int]) -> None:
    """1 レコードを設計 D3a の規則で積む。数えた結果は counts に足す(種別_区分 → 件数)。"""
    rtype = record_type(body(rec))
    if rtype not in ("RA", "SE", "HR", "UM", "KS", "CH"):
        counts[f"skip_{rtype}"] = counts.get(f"skip_{rtype}", 0) + 1
        return
    parsed = {"RA": parse_ra, "SE": parse_se, "HR": parse_hr, "UM": parse_um, "KS": parse_ks, "CH": parse_ch}[rtype](rec)
    kind = parsed["kind"]
    counts[f"{rtype}_{kind}"] = counts.get(f"{rtype}_{kind}", 0) + 1
    if rtype in ("KS", "CH"):
        _load_person(conn, parsed, src, "jockey" if rtype == "KS" else "trainer")
        return
    {"RA": _load_ra, "SE": _load_se, "HR": _load_hr, "UM": _load_um}[rtype](conn, parsed, src)


def _load_person(conn: sqlite3.Connection, p: dict[str, Any], src: str, who: str) -> None:
    """騎手・調教師: 作成日が同じか新しい方で上書き、区分 0 は作成日が同じか新しければ消す(UM と同じ規則、phase217 J4)。"""
    key, main, now = f"{who}_code", f"{who}s_jv", f"{who}s_now"
    row = conn.execute(f"SELECT made_on FROM {main} WHERE {key}=?", (p["code"],)).fetchone()
    if row is not None and p["made_on"] < row[0]:
        return
    if p["kind"] == "0":
        if row is not None:
            for t in (main, now):
                conn.execute(f"DELETE FROM {t} WHERE {key}=?", (p["code"],))
        return
    m = {key: p["code"], "kind": p["kind"], "made_on": p["made_on"], "name": p["name"], "name_kana": p["name_kana"],
         "name_en": p["name_en"], "sex": p["sex"], "birth_date": p["birth_date"], "src_file": src}
    conn.execute(f"INSERT OR REPLACE INTO {main} ({','.join(m)}) VALUES ({','.join('?' * len(m))})", tuple(m.values()))
    n = {key: p["code"], "made_on": p["made_on"], **p["now"]}
    conn.execute(f"INSERT OR REPLACE INTO {now} ({','.join(n)}) VALUES ({','.join('?' * len(n))})", tuple(n.values()))


def _load_um(conn: sqlite3.Connection, um: dict[str, Any], src: str) -> None:
    """作成日の新しい方で上書き、区分 0 は作成日が同じか新しければ消す(phase202 M5)。horses(storage の形)にも写す(M4)。"""
    hid, made = um["horse_id"], um["made_on"]
    row = conn.execute("SELECT made_on FROM horses_jv WHERE horse_id=?", (hid,)).fetchone()
    if row is not None and made < row[0]:
        return
    if um["kind"] == "0":
        if row is not None:
            for t in ("horses_jv", "horses_now", "horses"):
                conn.execute(f"DELETE FROM {t} WHERE horse_id=?", (hid,))
        return
    ped = um["pedigree"]
    h = {k: um[k] for k in ("horse_id", "kind", "made_on", "horse_name", "name_kana", "name_en", "birth_date", "breed", "coat",
                            "registered_on", "breeder_code", "breeder", "origin")}
    h.update({"sire_id": ped[0]["id"], "sire": ped[0]["name"], "dam_id": ped[1]["id"], "dam": ped[1]["name"],
              "damsire_id": ped[4]["id"], "damsire": ped[4]["name"], "pedigree": json.dumps(ped, ensure_ascii=False), "src_file": src})
    conn.execute(f"INSERT OR REPLACE INTO horses_jv ({','.join(h)}) VALUES ({','.join('?' * len(h))})", tuple(h.values()))
    n = {k: um[k] for k in ("horse_id", "made_on", "sex_now", "mark_now", "owner_code_now", "owner_now", "trainer_code_now",
                            "trainer_now", "east_west_now", "retired_now", "retired_on_now")}
    conn.execute(f"INSERT OR REPLACE INTO horses_now ({','.join(n)}) VALUES ({','.join('?' * len(n))})", tuple(n.values()))
    # storage の形: 今の値(性別・調教師・馬主)と累計(career_record)は空にする(M4、reviewer 1)
    c = {"horse_id": hid, "horse_name": um["horse_name"], "birth_date": um["birth_date"], "sex": None, "trainer_id": None,
         "owner_name": None, "breeder_name": um["breeder"], "origin": um["origin"], "career_record": None,
         "sire": ped[0]["name"], "dam": ped[1]["name"]}
    conn.execute(f"INSERT OR REPLACE INTO horses ({','.join(c)}) VALUES ({','.join('?' * len(c))})", tuple(c.values()))


def _load_ra(conn: sqlite3.Connection, ra: dict[str, Any], src: str) -> None:
    rid, kind, made = ra["race_id"], ra["kind"], ra["made_on"]
    if kind in EXT_KINDS:
        row = conn.execute("SELECT made_on FROM races_ext WHERE race_id=?", (rid,)).fetchone()
        if row is None or made >= row[0]:
            conn.execute("INSERT OR REPLACE INTO races_ext VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (rid, ra["date"], kind, made, rid[4:6], ra["name"] or ra["short_name"], ra["surface"], ra["distance"],
                          ra["going"], ra["n_runners"], int(is_holdout(ra["date"], nar=kind == "A")), src))
        return
    row = conn.execute("SELECT kind, made_on FROM races_jv WHERE race_id=?", (rid,)).fetchone()
    if kind == "0":
        if row is not None and made >= row[1]:
            for t in ("races", "entries", "payouts"):
                conn.execute(f"DELETE FROM {t} WHERE race_id=?", (rid,))
            for t in ("races_jv", "entries_jv", "payout_heads"):
                conn.execute(f"DELETE FROM {t} WHERE race_id=?", (rid,))
        return
    if kind in PRE_KINDS:
        return
    ranks = {**RESULT_KINDS, "9": 0}
    if not _newer(ranks[kind], made, row, ranks):
        return
    row_jv = {"race_id": rid, "date": ra["date"], "kind": kind, "made_on": made, "cancelled": int(kind == "9"), "kai": ra["kai"],
              "day": ra["day"], "grade_code": ra["grade_code"], "type_code": ra["type_code"], "symbol_code": ra["symbol_code"],
              "weight_code": ra["weight_code"], "cond_code": ra["cond_code"], "track": ra["track"], "course": ra["course"],
              "post_time": ra["post_time"], "n_entries": ra["n_entries"], "n_runners": ra["n_runners"], "n_finished": ra["n_finished"],
              "turf_cond": ra["turf_cond"], "dirt_cond": ra["dirt_cond"], "prizes": json.dumps(ra["prizes"]),
              "first_3f": ra["first_3f"], "last_3f": ra["last_3f"], "holdout": int(is_holdout(ra["date"])), "src_file": src,
              "laps": json.dumps(ra["laps"]) if ra["laps"] else None, "first_4f": ra["first_4f"], "last_4f": ra["last_4f"],
              "jump_mile": ra["jump_mile"]}
    if row is not None:  # 配信し直しの版にラップが無ければ前の値を残す(phase202 reviewer 4)
        old = conn.execute("SELECT laps, first_4f, last_4f, jump_mile FROM races_jv WHERE race_id=?", (rid,)).fetchone()
        for k, v in zip(("laps", "first_4f", "last_4f", "jump_mile"), old):
            if row_jv[k] is None:
                row_jv[k] = v
    conn.execute(f"INSERT OR REPLACE INTO races_jv ({','.join(row_jv)}) VALUES ({','.join('?' * len(row_jv))})", tuple(row_jv.values()))
    if kind == "9":  # 中止は印だけ(races には入れない)
        conn.execute("DELETE FROM races WHERE race_id=?", (rid,))
        return
    r = race_row(ra)
    conn.execute(f"INSERT OR REPLACE INTO races ({','.join(r)}) VALUES ({','.join('?' * len(r))})", tuple(r.values()))


def _load_se(conn: sqlite3.Connection, se: dict[str, Any], src: str) -> None:
    rid, kind, made, num = se["race_id"], se["kind"], se["made_on"], se["horse_number"]
    if kind in EXT_KINDS:
        row = conn.execute("SELECT made_on FROM runs_ext WHERE race_id=? AND horse_id=?", (rid, se["horse_id"])).fetchone()
        if row is None or made >= row[0]:
            conn.execute("INSERT OR REPLACE INTO runs_ext VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (rid, se["horse_id"], se["date"], kind, made, num, se["horse_name"], se["abnormal"], se["finish"],
                          se["time"], se["win_odds"], se["win_pop"], int(is_holdout(se["date"], nar=kind == "A")), src))
        return
    if kind in PRE_KINDS or kind == "9" or num is None:
        return
    row = conn.execute("SELECT kind, made_on FROM entries_jv WHERE race_id=? AND horse_number=?", (rid, num)).fetchone()
    if kind == "0":
        if row is not None and made >= row[1]:
            conn.execute("DELETE FROM entries WHERE race_id=? AND horse_number=?", (rid, num))
            conn.execute("DELETE FROM entries_jv WHERE race_id=? AND horse_number=?", (rid, num))
        return
    if not _newer(RESULT_KINDS[kind], made, row, RESULT_KINDS):
        return
    conn.execute("INSERT OR REPLACE INTO entries_jv VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (rid, num, se["horse_id"], se["date"], kind, made, se["east_west"], se["trainer_code"], int(se["blinker"]),
                  se["abnormal"], se["finish_raw"], se["finish"], int(se["dead_heat"]), json.dumps(se["corners"]),
                  se["running_style"], int(is_holdout(se["date"])), src))
    e = entry_row(se)
    conn.execute(f"INSERT OR REPLACE INTO entries ({','.join(e)}) VALUES ({','.join('?' * len(e))})", tuple(e.values()))


def _load_hr(conn: sqlite3.Connection, hr: dict[str, Any], src: str) -> None:
    rid, kind, made = hr["race_id"], hr["kind"], hr["made_on"]
    row = conn.execute("SELECT kind, made_on FROM payout_heads WHERE race_id=?", (rid,)).fetchone()
    if kind == "0":
        if row is not None and made >= row[1]:
            conn.execute("DELETE FROM payouts WHERE race_id=?", (rid,))
            conn.execute("DELETE FROM payout_heads WHERE race_id=?", (rid,))
        return
    ranks = {**HR_RANK, "9": 0}
    if kind not in ranks or not _newer(ranks[kind], made, row, ranks):
        return
    conn.execute("INSERT OR REPLACE INTO payout_heads VALUES (?,?,?,?,?,?,?,?,?)",
                 (rid, hr["date"], kind, made, hr["n_entries"], hr["n_runners"], json.dumps(hr["refunded"]),
                  int(is_holdout(hr["date"])), src))
    conn.execute("DELETE FROM payouts WHERE race_id=?", (rid,))
    if kind == "9":
        return
    conn.executemany("INSERT INTO payouts (race_id, bet_type, combination, payout_yen, popularity_rank) VALUES (?,?,?,?,?)",
                     [(p["race_id"], p["bet_type"], p["combination"], p["payout_yen"], p["popularity_rank"]) for p in hr["payouts"]])


def finalize(conn: sqlite3.Connection) -> int:
    """積んだ後の直し(netkeiba の表し方にそろえる。直した行数を返す):
    - 同着の 2 頭目の着差「同着」を、組の相手の着差に
    - 1 着同着は JV では 2 頭とも空なので、馬番の小さい馬の他を「同着」に(上の直しの後に)
    """
    cur = conn.execute(
        "UPDATE entries SET margin = (SELECT e2.margin FROM entries e2 JOIN entries_jv x2 "
        "ON x2.race_id = e2.race_id AND x2.horse_number = e2.horse_number "
        "WHERE e2.race_id = entries.race_id AND x2.dead_heat = 1 AND e2.horse_number != entries.horse_number "
        "AND x2.finish = (SELECT x.finish FROM entries_jv x WHERE x.race_id = entries.race_id AND x.horse_number = entries.horse_number) "
        "AND (e2.margin IS NULL OR e2.margin != '同着') LIMIT 1) WHERE margin = '同着'")
    n = cur.rowcount
    n += conn.execute(
        "UPDATE entries SET margin = '同着' WHERE margin IS NULL AND EXISTS (SELECT 1 FROM entries_jv x WHERE x.race_id = entries.race_id "
        "AND x.horse_number = entries.horse_number AND x.finish = 1 AND x.dead_heat = 1) AND EXISTS (SELECT 1 FROM entries_jv y "
        "WHERE y.race_id = entries.race_id AND y.finish = 1 AND y.dead_heat = 1 AND y.horse_number < entries.horse_number)").rowcount
    conn.commit()
    return n


def eval_race_ids(conn: sqlite3.Connection, date_from: str, date_to: str) -> list[str]:
    """評価・集計の入口(設計 D9): 取り置きの印の付いたレースを外した race_id。過去走として読むときは使わない。"""
    return [r[0] for r in conn.execute(
        "SELECT r.race_id FROM races r JOIN races_jv j USING (race_id) WHERE r.date BETWEEN ? AND ? AND j.holdout = 0 "
        "ORDER BY r.race_id", (date_from, date_to))]
