"""JV-Data 仕様書 4.9.0.1 の「22. 坂路調教」(HC、60 バイト)と「32. ウッドチップ調教」(WC、105 バイト)の読み取り(設計 phase49 1章)。

TARGET の CK_DATA の行は、レコードから先頭 11 バイト(レコード種別 2・データ区分 1・データ作成年月日 8)と CR/LF を除いた形
(HC 47 文字・WC 92 文字)。JV-Link の生のレコードは strip_header で同じ形にしてから読む。
桁の位置(0 始まり。仕様書の位置 p は p − 12): トレセン 0、調教年月日 1〜8、調教時刻 9〜12、血統登録番号 13〜22。
HC: 4F 合計 23〜26・ラップ(800〜600)27〜29・3F 合計 30〜33・ラップ(600〜400)34〜36・2F 合計 37〜40・ラップ(400〜200)41〜43・ラップ(200〜0)44〜46。
WC: コース 23・馬場周り 24・予備 25・10F〜2F の (合計 4 桁, ラップ 3 桁) × 9 = 26〜88・ラップ(200〜0)89〜91。
単位は 0.1 秒。0 は測定不良(NULL)。WC の 9999(合計)・999(ラップ)は 999.9 秒・99.9 秒以上(NULL と over の印)。
"""
from __future__ import annotations

HC_LEN, WC_LEN = 47, 92
HEADER_LEN = 11
COURSES = "ABCDE"
DIRECTIONS = ("右", "左")
TOL = 0.1  # 合計とラップの差の許容(秒)


class ParseError(ValueError):
    pass


def strip_header(record: str) -> tuple[str, str, str, str]:
    """JV-Link の生のレコード → (種別, データ区分, データ作成年月日, 先頭 11 バイトを除いた本体)。"""
    rec = record.rstrip("\r\n")
    return rec[:2], rec[2:3], rec[3:11], rec[HEADER_LEN:]


def _sec(s: str, over: str | None = None) -> tuple[float | None, int]:
    if s == "0" * len(s):
        return None, 0
    if over is not None and s == over:
        return None, 1
    return int(s) / 10.0, 0


def _common(line: str) -> dict:
    center, date, time, horse = line[0], line[1:9], line[9:13], line[13:23]
    if center not in "01":
        raise ParseError(f"トレセン区分が 0・1 でない: {center!r}")
    if not (date.isdigit() and time.isdigit() and horse.isdigit()):
        raise ParseError("日付・時刻・血統登録番号に数字以外")
    hh, mm = int(time[:2]), int(time[2:])
    if hh > 23 or mm > 59:
        raise ParseError(f"時刻の範囲外: {time}")
    return {"center": int(center), "date": f"{date[:4]}-{date[4:6]}-{date[6:]}", "time": time, "horse_id": horse}


def parse_hc(line: str) -> dict:
    if len(line) != HC_LEN or not line.isdigit():
        raise ParseError(f"HC の行の長さ・文字が違う(長さ {len(line)})")
    r = _common(line)
    names = [("f4", 23, 4), ("lap4_3", 27, 3), ("f3", 30, 4), ("lap3_2", 34, 3), ("f2", 37, 4), ("lap2_1", 41, 3), ("lap1", 44, 3)]
    for name, pos, n in names:
        r[name] = _sec(line[pos:pos + n])[0]
    pairs = [("f4", "f3", "lap4_3"), ("f3", "f2", "lap3_2")]
    r["sum_mismatch"] = int(_mismatch(r, pairs) or _mismatch2(r["f2"], r["lap2_1"], r["lap1"]))
    return r


WOOD_TOTALS = [f"f{n}" for n in range(10, 1, -1)]                 # f10 … f2
WOOD_LAPS = [f"lap{n}_{n - 1}" for n in range(10, 1, -1)]         # lap10_9 … lap2_1


def parse_wc(line: str) -> dict:
    if len(line) != WC_LEN or not line.isdigit():
        raise ParseError(f"WC の行の長さ・文字が違う(長さ {len(line)})")
    r = _common(line)
    c, d = int(line[23]), int(line[24])
    if c > 4 or d > 1:
        raise ParseError(f"コース・馬場周りの範囲外: {line[23:25]}")
    r["course"], r["direction"] = COURSES[c], DIRECTIONS[d]
    over = 0
    pos = 26
    for tot, lap in zip(WOOD_TOTALS, WOOD_LAPS):
        r[tot], o1 = _sec(line[pos:pos + 4], "9999")
        r[lap], o2 = _sec(line[pos + 4:pos + 7], "999")
        over |= o1 | o2
        pos += 7
    r["lap1"], o3 = _sec(line[pos:pos + 3], "999")
    r["over"] = int(over | o3)
    pairs = [(WOOD_TOTALS[i], WOOD_TOTALS[i + 1], WOOD_LAPS[i]) for i in range(len(WOOD_TOTALS) - 1)]
    r["sum_mismatch"] = int(_mismatch(r, pairs) or _mismatch2(r["f2"], r["lap2_1"], r["lap1"]))
    return r


def _mismatch(r: dict, pairs) -> bool:
    for big, small, lap in pairs:
        if r[big] is not None and r[small] is not None and r[lap] is not None:
            if abs((r[big] - r[small]) - r[lap]) > TOL + 1e-9:
                return True
    return False


def _mismatch2(f2, lap2_1, lap1) -> bool:
    return f2 is not None and lap2_1 is not None and lap1 is not None and abs(f2 - (lap2_1 + lap1)) > TOL + 1e-9


def parse_line(kind: str, line: str) -> dict:
    return parse_hc(line) if kind == "HC" else parse_wc(line)


def file_meta(name: str) -> tuple[str, int, str]:
    """CK_DATA のファイル名 → (種類 HC/WC, トレセン, 日付 YYYY-MM-DD)。例: HC020230102.DAT。"""
    stem = name.split(".")[0]
    kind, center, ymd = stem[:2], stem[2], stem[3:11]
    if kind not in ("HC", "WC") or center not in "01" or len(ymd) != 8 or not ymd.isdigit():
        raise ParseError(f"ファイル名の形が違う: {name}")
    return kind, int(center), f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
