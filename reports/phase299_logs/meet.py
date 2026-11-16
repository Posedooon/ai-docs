"""phase299 場のカルテ 1 段目 — 東京の開催の進み: 開幕の 2 日と最後の 2 日で、枠と前残りが変わるか(2026-11-16、記述・α なし)。

設計書: reports/phase299_venue_profile_design.md v1.1(2 章 共通の決め・3.1 枠の群・3.6 開催の進み)。全場版は v1.2 の 6 章(下の [全場版])。
問い: よく言われる「開幕週は内・前、開催の終わりは外差し」は、東京の芝で市場の見込みを越えて出ているか。

結果を読む前に固定した物(この docstring を書いてコミットしてから counts → run を 1 回):

[設計書の写し]
- 場: 東京(中央 05)。基準 = 中央全場(10 場)の芝。
- 窓: 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)。DB を直に開かない。
  古い年・2025・取り置き・前向きは読まない。
- レース: class_front.base_races の集合(障害・新馬・直線・レベルを読めない・5 頭未満・通過順のある馬が 8 割未満を除く)と
  horse_aptitude.load_races の両方にあるレース。
- 市場の見込み: 中央 phase37 の固定 tb._market(tb.P37_MARKET, "market")(class_front と同じ)。
  量 = 3着内 − exp3(ポイント)。副に 勝ち − expw。
- 枠の群(3.1): 馬番の出走馬の中の順位で 内(順位 ≤ n/3)・中・外(順位 > 2n/3)。n = 出走馬の数(取消は数えない)。
- 日目(3.6): race_id の 9〜10 文字目(年 4・場 2・回 2・日目 2・R 2)。窓の race_id で形を確かめ、合わなければ止まる。
  日目の群: 開幕の 2 日(1〜2 日目)/最後の 2 日(その回の窓の中の最大の日目 − 1 以上)/その他。
- 量(3.6): 東京の芝の、枠の 外 − 内 の (3着内 − exp3) と、レース後の最初のコーナー(class_front.corner_pos・group)の
  前 − 後ろ の素の 3着内率(市場とは比べない)。
- 主: 東京の芝の (最後の 2 日)−(開幕の 2 日)の 外 − 内。正 = 開催の終わりのほうが外枠が市場の見込みより来る(見立ての向き)。
- 副: 東京のダートの同じ量、中央全場の芝の同じ量(基準)。基準は場ごとの自分の回で日目の群を決めてから合わせる。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・2,000 回・seed 固定。東京と基準は同じ引き直しの中で出し、
  「東京 − 基準」も出す。
- 半分: 2021-22 / 2023-24(点推定)。「残る」= 全体の区間が 0 をまたがず、前半・後半の点推定が同じ符号(区間の側と同じ向き)。
- 試した本数 n = 出した区間の数(前半・後半の点推定は数えない)。区間が 0 をまたがない物には「n 本の中の 1 本」を添える。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
- 守り: data/raw/jravan/keiba_jv.lock があるか、keiba_jv.db の更新時刻が 2026-11-16 21:00 より前なら、読まずに止まる
  (今夜 21:00 からの週次の更新が書くため)。

[この道具で足した決め(設計書が決めていない所。報告で聞く)]
1. 短い回: 開幕の 2 日と最後の 2 日が重なる回 = 窓の中の最大の日目が 3 以下。その回は 開幕・最後・その他 のどれにも入れず、
   群「短い回」として件数だけ出す。
2. 最大の日目は、窓の全レース(障害・新馬など base で除くレースも含む races 表の全行)から取る(開催の暦の事実として)。
3. race_id の形の確かめ: 長さ 12・数字だけ・先頭 4 文字 = 日付の年・5〜6 文字目 = track_code・回 ≥ 1・日目 1〜12・R 1〜12。
   1 行でも合わなければ止まる。同じ (回, 日目) に日付が 2 つ以上ある数・日目と日付の順が逆の回の数・1 日目から始まらない回の数は
   counts に出すだけ(代替競馬があり得るので止めない)。
4. 時刻の守り: 2026-11-16 21:20 より前は走らせない(設計書 2 章「21:20 より前に何も走らせない」)。
5. 引き直し: 場ごとに開催日を引き直し(seed = SEED + 場の番号の順。class_front_pt・gate.py と同じ形)、基準 = 全場の振りの和。
   東京の振りは基準の中の東京と同じ引き。
6. 「3着内の馬に通過順が無い」レースは除かない(設計書 2 章のレースの決めに無いため)。位置の量では通過順の無い馬を
   前・中・後ろのどれにも入れない(群を決める頭数 n は出走馬の数。class_front と同じ)。そのレースの数は run の meta に出す。
7. 区間を出す物(n = 17。本体の決め 11/16: 前 − 後ろ の素の 3着内率は前の馬がいつも多く来るので、開幕・最後の値そのものは点推定だけ):
   - 外 − 内(3着内 − exp3): 3 範囲(東京の芝・東京のダ・全場の芝)× 開幕・最後・最後 − 開幕 = 9
   - 前 − 後ろ(素の 3着内率): 3 範囲 × 最後 − 開幕 = 3
   - 外 − 内(勝ち − expw): 3 範囲の 最後 − 開幕 = 3
   - 東京の芝 − 基準 の 最後 − 開幕: 外 − 内(3着内 − exp3)・前 − 後ろ = 2
   点推定だけ(n に数えない): その他の群、勝ち − expw の各群と 東京 − 基準、内・中・外と前・中・後ろの内訳、前半・後半。
8. 基準(中央全場の芝)は東京を含む(設計書 2 章「同じ地域の全場」)。

[全場版(設計書 6 章・v1.2。`--scope all`。上の決めは変えず範囲だけを広げる。既定の動き・出力の場所・n は変えない)]
A1. 範囲: 中央 10 場それぞれの芝・ダート(20)と、基準 = 中央全場の芝・中央全場のダート(2。その場を含む。決め 8 と同じ)。
    場 − 基準 は同じ芝ダの基準から引く(20)。
A2. 区間は決め 7 と同じ考え: 範囲ごとに 外 − 内(3着内 − exp3)の 開幕・最後・最後 − 開幕、前 − 後ろ と 外 − 内(勝ち − expw)の
    最後 − 開幕 = 5 本 × 22 範囲、場 − 基準 の 最後 − 開幕 の 外 − 内(3着内 − exp3)・前 − 後ろ = 2 本 × 20 範囲。
    予定の n = 150(式で出す。既定は 17 のまま)。ほかは点推定だけ(n に数えない)。
A3. 引き直しは既定と同じ(場ごとに開催日、seed = SEED + 場の通し番号、基準は全場の振りの和)。場ごとの開催日の並びが
    既定と同じなら、東京の芝・東京のダ・基準の芝と 東京の芝 − 基準 は既定と同じ数字になる(selftest で確かめる。実データでは
    counts の blocks と blocks_turf が東京の外の場で同じか、合計が既定の run の開催日のブロックの数と同じかを見る)。
A4. 前半か後半の点推定が有限でない区間(0 レースの半分。京都は 2023-04 の再開で前半が 0)は「残る」を判定しない:
    json の remain = null、md は「残るかは計算できない」。区間は全体で出す。既定の 17 本は前半・後半がどれも有限なので、
    既定の出力は変わらない。振りの中で群が空になる回(開幕・最後が細い場)はその回を除いて区間を出し nan_reps に数える
    (既定と同じ)。全部の回が空なら「計算できない」で、n に数えない(既定と同じ)。
A5. json: 上の階のキー、範囲の中の作り(q・groups)、量・群・記録の欄の名前は既定と同じ。範囲の名前は「場|芝」「場|ダート」
    「基準|芝」「基準|ダート」。場 − 基準 だけは範囲ごとに持つので、既定の "東京-基準": {量: 記録} に代えて
    "場-基準": {場の範囲: {量: 記録}}(既定の "東京-基準" = 全場版の "場-基準"["東京|芝"])。meets・blocks は場ごと。
A6. counts に足す物(全場版だけ): blocks(場ごとの開催日の数。base の全レースから)・blocks_turf(芝のレースのある開催日の数)・
    empty_half(前半か後半が 0 レースの範囲)・n_planned。
A7. 出力は all/meet_counts.json・all/meet.json・all/meet.md(all/ が無ければ作る)。run は all/meet.json があれば止まり、
    all/meet_counts.json と件数・窓が合わなければ止まる。守り(keiba_jv.lock・更新時刻・時刻)は既定と同じ。

使い方:
  uv run python reports/phase299_logs/meet.py counts    着順・タイム・通過順の集計を出さない。何度でも → meet_counts.json
      (範囲 × 日目の群のレース数と内・中・外の頭数、前半・後半のレース数、場ごとの芝のレース数、回の数と回ごとの日数の分布、
       race_id の形、除いた数、窓、HEAD)
  uv run python reports/phase299_logs/meet.py run       1 回だけ(meet.json があれば止まる。counts と件数・窓が合わなければ止まる)
      → meet.json・meet.md
  uv run python reports/phase299_logs/meet.py counts --scope all   全場版の counts(何度でも)→ all/meet_counts.json
  uv run python reports/phase299_logs/meet.py run --scope all      全場版の run を 1 回だけ → all/meet.json・all/meet.md
  uv run python reports/phase299_logs/meet.py selftest  DB を使わない作り物で run と同じ道を通す(標準出力だけ)。
      --scope は見ず、既定と全場版の両方を通す。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import describe  # noqa: E402

OUT, REPORT, COUNTS = HERE / "meet.json", HERE / "meet.md", HERE / "meet_counts.json"
ALL_DIR = HERE / "all"  # 全場版(設計書 6 章)の出力の場所
PERIOD = cf.PERIOD["jra"]  # 中央 2021-01-01 から 2024-12-31
HALF_START = "2023-01-01"  # 後半の最初の日(前半 = 2021-22、後半 = 2023-24)
TOKYO, TOKYO_CODE = "東京", "05"
VENUES = tuple(cf.JRA_NAME.values())  # 引き直しの seed の通し番号の順
SURFACES = ("芝", "ダート")
DAY_GROUPS = ("開幕", "最後", "その他", "短い回")
OPEN, LAST, MID, SHORT = 0, 1, 2, 3
GATE, POSN = ("内", "中", "外"), ("前", "中", "後ろ")
GVALS, PVALS = ("cnt", "top3", "exp3", "win", "expw"), ("cnt", "top3")
NV = len(GATE) * len(GVALS) + len(POSN) * len(PVALS)  # 1 つの (芝ダ, 日目の群) の統計の数
METRICS = ("gate3", "pos", "gatew")  # 外 − 内(3着内 − exp3)・前 − 後ろ(素の 3着内率)・外 − 内(勝ち − expw)
CI_LEVELS = {"gate3": ("開幕", "最後"), "pos": (), "gatew": ()}  # 群ごとに区間を出す物(決め 7)
DIFF_CI = ("gate3", "pos")  # 場 − 基準 に区間を出す量(決め 7)
DELTA, DIFF, DIFF_ALL = "最後-開幕", "東京-基準", "場-基準"  # DIFF は既定の json のキー、DIFF_ALL は全場版の json のキー(A5)
N_BOOT, SEED = 2000, 2990600
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_SAFE_AFTER = datetime(2026, 11, 16, 21, 0)
RUN_NOT_BEFORE = datetime(2026, 11, 16, 21, 20)
NO_DIFF, NO_CALC = "差を確認できない", "計算できない"
REMAIN = {True: "前半と後半で残る", False: "前半と後半では残らない", None: "残るかは計算できない"}  # None = 前半か後半が有限でない(A4)
TABLE_KEYS = ("scopes", "halves", "by_venue_turf")
WORDS = {
    ("gate3", "level"): ("外枠が見込みより来る", "内枠が見込みより来る"),
    ("pos", "level"): ("前に行った馬が来る", "後ろにいた馬が来る"),
    ("gate3", "delta"): ("終わりのほうが外枠寄り・見立ての向き", "終わりのほうが内枠寄り・見立てと逆"),
    ("pos", "delta"): ("終わりのほうが前が残る・見立てと逆", "終わりのほうが前が残りにくい・見立ての向き"),
    ("gatew", "delta"): ("終わりのほうが外枠が勝つ・見立ての向き", "終わりのほうが内枠が勝つ・見立てと逆"),
    ("gate3", "diff"): ("{v}のほうが終わりに外枠寄りへ動く", "{v}のほうが終わりに内枠寄りへ動く"),  # {v} = 場の名前
    ("pos", "diff"): ("{v}のほうが終わりに前が残る向きへ動く", "{v}のほうが終わりに前が残りにくい向きへ動く"),
}
# 標準出力に出す文には U+2212(−)と U+301C(〜)を使わない(cp932 で出せないため)。


class Spec(NamedTuple):
    """出す範囲の決め。既定 = 東京の芝・ダと基準の芝(上の決め)、全場版 = 中央 10 場の芝・ダと基準の芝・ダ(A1)。"""
    key: str  # "東京"(既定)/"all"(全場版)
    venues: tuple  # 場の範囲(芝・ダ)を出す場
    base_surfaces: tuple  # 基準(中央全場、その場を含む)を出す芝ダ
    diff_key: str  # json の「場 − 基準」のキー
    out: Path
    report: Path
    counts: Path

    @property
    def is_all(self) -> bool:
        return self.key == "all"

    @property
    def scopes(self) -> tuple:
        """範囲の名前の順: 場ごとに 芝・ダート、最後に基準。"""
        return tuple(f"{v}|{s}" for v in self.venues for s in SURFACES) + tuple(f"基準|{s}" for s in self.base_surfaces)

    @property
    def diffs(self) -> tuple:
        """(場の範囲, 基準の範囲)。基準は同じ芝ダ。基準の無い芝ダ(既定のダート)は引かない。"""
        return tuple((f"{v}|{s}", f"基準|{s}") for v in self.venues for s in SURFACES if s in self.base_surfaces)

    @property
    def n_planned(self) -> int:
        """出す区間の数の予定(決め 7・A2)。既定 17・全場版 150。"""
        return sum(len(CI_LEVELS[m]) + 1 for m in METRICS) * len(self.scopes) + len(DIFF_CI) * len(self.diffs)


DEFAULT = Spec(TOKYO, (TOKYO,), ("芝",), DIFF, OUT, REPORT, COUNTS)
ALL = Spec("all", VENUES, SURFACES, DIFF_ALL, ALL_DIR / "meet.json", ALL_DIR / "meet.md", ALL_DIR / "meet_counts.json")
SCOPES = DEFAULT.scopes  # 既定の範囲 = ("東京|芝", "東京|ダート", "基準|芝")
LABEL = {s: (f"基準 中央全場の{s.split('|')[1]}" if s.startswith("基準|") else s.replace("|", " ")) for s in ALL.scopes}
N_PLANNED = sum(len(CI_LEVELS[m]) + 1 for m in METRICS) * len(SCOPES) + len(DIFF_CI)  # = 17(= DEFAULT.n_planned)


class Row(NamedTuple):
    venue: str
    date: str
    surface: str
    race_id: str
    day: int  # 日目の群(0 開幕・1 最後・2 その他・3 短い回)
    gate: int  # 枠の群(0 内・1 中・2 外)
    pos: int  # 最初のコーナーの群(0 前・1 中・2 後ろ・-1 通過順なし)
    top3: float
    win: float
    exp3: float
    expw: float


# ---- 守り ------------------------------------------------------------------------------------
def block_reason(lock_exists: bool, mtime: datetime | None, now: datetime) -> str | None:
    """中央を読んではいけない理由(無ければ None)。今夜 21:00 からの週次の更新が keiba_jv.db に書くため。"""
    if now < RUN_NOT_BEFORE:
        return f"{RUN_NOT_BEFORE:%Y-%m-%d %H:%M} より前は走らせない(夜の点検の全体のテストと重ねない)"
    if lock_exists:
        return "keiba_jv.lock がある(keiba_jv.db の書き手が動いている)"
    if mtime is None:
        return "keiba_jv.db が無い"
    if mtime < JV_SAFE_AFTER:
        return f"keiba_jv.db の更新時刻 {mtime:%Y-%m-%d %H:%M} が {JV_SAFE_AFTER:%Y-%m-%d %H:%M} より前(今夜の週次の更新がまだ)"
    return None


def guard() -> None:
    db = cf.sources.JV_DB
    mtime = datetime.fromtimestamp(db.stat().st_mtime) if db.exists() else None
    why = block_reason(JV_LOCK.exists(), mtime, datetime.now())
    if why:
        raise SystemExit(f"読まずに止める: {why}")


# ---- 日目と回(着順を読まない) -------------------------------------------------------------------
def parse_rid(rid, date, tc) -> tuple[int, str, int, int, int] | None:
    """race_id(年 4・場 2・回 2・日目 2・R 2)→ (年, 場, 回, 日目, R)。形が合わなければ None(決め 3)。"""
    if not (isinstance(rid, str) and len(rid) == 12 and rid.isascii() and rid.isdigit()):
        return None
    y, v, k, d, r = int(rid[:4]), rid[4:6], int(rid[6:8]), int(rid[8:10]), int(rid[10:12])
    if str(date or "")[:4] != rid[:4] or v != tc or k < 1 or not 1 <= d <= 12 or not 1 <= r <= 12:
        return None
    return y, v, k, d, r


def meet_keys(window: list[tuple]) -> dict[str, tuple]:
    """窓の全レース [(race_id, 日付, track_code)] の形を確かめる。1 行でも合わなければ止まる。"""
    keys, bad = {}, []
    for rid, d, tc in window:
        k = parse_rid(rid, d, tc)
        if k is None:
            bad.append((rid, d, tc))
        else:
            keys[rid] = k
    if bad:
        raise SystemExit(f"race_id の形が合わない行が {len(bad)}(例 {bad[:5]})。日目を読めないので止める")
    return keys


def day_groups(keys: dict[str, tuple]) -> tuple[dict[str, int], dict[tuple, int]]:
    """レース → 日目の群。回 = (年, 場, 回)。最後の 2 日 = その回の窓の中の最大の日目 - 1 以上。
    開幕の 2 日と重なる回(最大の日目が 3 以下)は短い回として、開幕・最後・その他のどれにも入れない(決め 1)。"""
    mx: dict[tuple, int] = defaultdict(int)
    for y, v, k, d, _ in keys.values():
        mx[(y, v, k)] = max(mx[(y, v, k)], d)
    grp = {}
    for rid, (y, v, k, d, _) in keys.items():
        m = mx[(y, v, k)]
        if m <= 3:
            grp[rid] = SHORT
        elif d <= 2:
            grp[rid] = OPEN
        elif d >= m - 1:
            grp[rid] = LAST
        else:
            grp[rid] = MID
    return grp, dict(mx)


def meet_summary(keys: dict[str, tuple], dates: dict[str, str], sp: Spec = DEFAULT) -> dict:
    """回ごとの日目と日付(結果は読まない)。範囲を出す場ごと(既定は東京、全場版は 10 場)と全場。"""
    by: dict = defaultdict(lambda: defaultdict(set))
    for rid, (y, v, k, d, _) in keys.items():
        by[(y, v, k)][d].add(dates[rid])
    code = {name: c for c, name in cf.JRA_NAME.items()}
    out = {}
    for name, codes in [(v, (code[v],)) for v in sp.venues] + [("全場", tuple(cf.JRA_NAME))]:
        ms = {m: days for m, days in by.items() if m[1] in codes}
        reversed_ = 0
        for days in ms.values():
            seq = [min(days[d]) for d in sorted(days)]
            reversed_ += any(b <= a for a, b in zip(seq, seq[1:]))
        out[name] = {
            "meets": len(ms),
            "max_day": {str(a): b for a, b in sorted(Counter(max(x) for x in ms.values()).items())},
            "days_in_window": {str(a): b for a, b in sorted(Counter(len(x) for x in ms.values()).items())},
            "short_meets": sorted(f"{y}-{cf.JRA_NAME.get(v, v)}-{k}" for (y, v, k), x in ms.items() if max(x) <= 3),
            "meets_with_gap": sum(1 for x in ms.values() if len(x) != max(x)),
            "meets_not_from_day1": sum(1 for x in ms.values() if min(x) > 1),
            "days_with_2_dates": sum(1 for x in ms.values() for ds in x.values() if len(ds) > 1),
            "meets_date_order_reversed": reversed_,
        }
    return out


# ---- 件数の表(counts と run で同じ) -------------------------------------------------------------
def gate_rank(numbers) -> dict[int, int]:
    """馬番 → 枠の群(0 内・1 中・2 外)。出走馬の中の馬番の順位で 内 ≤ n/3・外 > 2n/3(3.1。cf.group と同じ規則)。"""
    nums = sorted(int(x) for x in numbers)
    if len(set(nums)) != len(nums):
        raise SystemExit(f"馬番が重複している: {nums}")
    n = len(nums)
    return {num: cf.group(i + 1, n) for i, num in enumerate(nums)}


def scopes_of(venue: str, surface: str, sp: Spec = DEFAULT) -> list[str]:
    """そのレースが入る範囲(既定: 東京の芝・東京のダ・基準 = 全場の芝。全場版: その場の芝ダ・基準の同じ芝ダ)。"""
    return ([f"{venue}|{surface}"] if venue in sp.venues else []) + ([f"基準|{surface}"] if surface in sp.base_surfaces else [])


def _empty(sp: Spec = DEFAULT) -> dict:
    return {"scopes": {s: {g: {"races": 0, **{x: 0 for x in GATE}} for g in DAY_GROUPS} for s in sp.scopes},
            "halves": {s: {"前半": 0, "後半": 0} for s in sp.scopes},
            "by_venue_turf": {v: {g: 0 for g in DAY_GROUPS} for v in VENUES}}


def count_table(base: dict, grp: dict, sp: Spec = DEFAULT) -> dict:
    """base(着順を読まない)から: 範囲 × 日目の群 のレース数と内・中・外の頭数、範囲の前半・後半のレース数、場ごとの芝のレース数。"""
    t = _empty(sp)
    for rid, b in base.items():
        g = DAY_GROUPS[grp[rid]]
        c = Counter(gate_rank(b["numbers"]).values())
        for s in scopes_of(b["venue"], b["surface"], sp):
            rec = t["scopes"][s][g]
            rec["races"] += 1
            for i, x in enumerate(GATE):
                rec[x] += c.get(i, 0)
            t["halves"][s]["前半" if b["date"] < HALF_START else "後半"] += 1
        if b["surface"] == "芝":
            t["by_venue_turf"][b["venue"]][g] += 1
    return t


def block_counts(base: dict) -> tuple[dict, dict]:
    """開催日(場 × 日)の数を base から(着順を読まない。A3・A6)。(全部のレースのある日, 芝のレースのある日)。"""
    days: dict = defaultdict(set)
    turf: dict = defaultdict(set)
    for b in base.values():
        days[b["venue"]].add(b["date"])
        if b["surface"] == "芝":
            turf[b["venue"]].add(b["date"])

    def tally(d: dict) -> dict:
        return {"全場": sum(len(x) for x in d.values()), **{v: len(d[v]) for v in VENUES}}

    return tally(days), tally(turf)


def empty_halves(halves: dict) -> list[str]:
    """前半か後半が 0 レースの範囲(A4・A6)。"""
    return [f"{s} {h}" for s, x in halves.items() for h in ("前半", "後半") if x[h] == 0]


def rows_table(rows: list[Row], sp: Spec = DEFAULT) -> dict:
    """1 頭 1 行から count_table と同じ形の表を作る(run で counts の表と突き合わせる)。"""
    t = _empty(sp)
    seen = set()
    for r in rows:
        g = DAY_GROUPS[r.day]
        sc = scopes_of(r.venue, r.surface, sp)
        for s in sc:
            t["scopes"][s][g][GATE[r.gate]] += 1
        if r.race_id in seen:
            continue
        seen.add(r.race_id)
        for s in sc:
            t["scopes"][s][g]["races"] += 1
            t["halves"][s]["前半" if r.date < HALF_START else "後半"] += 1
        if r.surface == "芝":
            t["by_venue_turf"][r.venue][g] += 1
    return t


def build_rows(races: list, base: dict, pas: dict, grp: dict, sp: Spec = DEFAULT) -> tuple[list[Row], Counter]:
    """base と load_races の両方にあるレースの 1 頭 1 行。既定は東京の芝・ダとほかの場の芝だけ(基準は芝)、全場版は全部。"""
    rows: list[Row] = []
    skip: Counter = Counter()
    seen = set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        nums = sorted(x.number for x in r.runners)
        if nums != b["numbers"]:
            skip["出走馬が counts と違う"] += 1
            continue
        if not scopes_of(b["venue"], b["surface"], sp):
            continue
        rank = gate_rank(nums)
        n = len(nums)
        first = [cf.corner_pos(pas.get((r.race_id, x.number)))[0] for x in r.runners]
        if any(p is None for x, p in zip(r.runners, first) if x.top3):
            skip["3着内の馬に通過順が無い(除かない)"] += 1
        skip["使ったレース"] += 1
        g = grp[r.race_id]
        for x, p1 in zip(r.runners, first):
            rows.append(Row(b["venue"], b["date"], b["surface"], r.race_id, g, rank[x.number], cf.group(p1, n),
                            float(x.top3), float(x.win), float(x.exp3), float(x.expw)))
    skip["counts にあり load_races に無い"] = len(set(base) - seen)
    return rows, skip


# ---- 集計 ------------------------------------------------------------------------------------
def gi(g: int, k: str) -> int:
    return g * len(GVALS) + GVALS.index(k)


def pi_(p: int, k: str) -> int:
    return len(GATE) * len(GVALS) + p * len(PVALS) + PVALS.index(k)


class Blocks:
    """開催日(場 × 日)ごとの和 X [開催日, 芝ダ 2, 日目の群 4, 統計 NV]。"""

    def __init__(self, rows: list[Row]):
        unknown = {r.venue for r in rows} - set(VENUES)
        if unknown:
            raise SystemExit(f"知らない場: {sorted(unknown)}")
        keys = sorted({(r.venue, r.date) for r in rows}, key=lambda k: (VENUES.index(k[0]), k[1]))
        bi = {k: i for i, k in enumerate(keys)}
        self.nb = len(keys)
        self.venue = np.array([k[0] for k in keys], dtype=object)
        self.date = np.array([k[1] for k in keys], dtype=object)
        b = np.array([bi[(r.venue, r.date)] for r in rows], dtype=np.int64)
        s = np.array([SURFACES.index(r.surface) for r in rows], dtype=np.int64)
        g = np.array([r.day for r in rows], dtype=np.int64)
        gg = np.array([r.gate for r in rows], dtype=np.int64)
        pg = np.array([r.pos for r in rows], dtype=np.int64)
        if len(rows) and (g.min() < 0 or g.max() > 3 or gg.min() < 0 or gg.max() > 2 or pg.min() < -1 or pg.max() > 2):
            raise SystemExit("群の番号が範囲の外")
        X = np.zeros((self.nb, len(SURFACES), len(DAY_GROUPS), NV))
        vals = np.array([(1.0, r.top3, r.exp3, r.win, r.expw) for r in rows], dtype=float).reshape(-1, len(GVALS))
        for k in range(len(GVALS)):
            np.add.at(X, (b, s, g, gg * len(GVALS) + k), vals[:, k])
        ok = pg >= 0  # 通過順の無い馬(群 -1)は位置の統計に入れない(-1 のまま添字にすると隣の枠にずれて入る)
        off = len(GATE) * len(GVALS)
        for k, col in enumerate((np.ones(int(ok.sum())), vals[ok, 1])):
            np.add.at(X, (b[ok], s[ok], g[ok], off + pg[ok] * len(PVALS) + k), col)
        self.X = X


def boot_weights(B: Blocks) -> tuple[np.ndarray, dict]:
    """場ごとに開催日を引き直す重み [N_BOOT, 開催日](seed = SEED + 場の通し番号)。基準は全場の重みの和で見る。"""
    W = np.zeros((N_BOOT, B.nb))
    seeds = {}
    for i, v in enumerate(VENUES):
        idx = np.flatnonzero(B.venue == v)
        if not len(idx):
            continue
        seeds[v] = SEED + i
        rng = np.random.default_rng(seeds[v])
        W[:, idx] = rng.multinomial(len(idx), np.full(len(idx), 1.0 / len(idx)), size=N_BOOT)
    return W, seeds


def scope_sums(B: Blocks, w: np.ndarray, sp: Spec = DEFAULT) -> dict[str, np.ndarray]:
    """重み w [k, 開催日] → 範囲ごとの和 [k, 日目の群, 統計]。場は基準と同じ重みのその場の開催日だけ、基準は全場(その場を含む)。"""
    Xf = B.X.reshape(B.nb, -1)
    shape = (w.shape[0], len(SURFACES), len(DAY_GROUPS), NV)
    allv = (w @ Xf).reshape(shape)
    out = {}
    for v in sp.venues:
        sv = ((w * (B.venue == v).astype(float)) @ Xf).reshape(shape)
        for si, s in enumerate(SURFACES):
            out[f"{v}|{s}"] = sv[:, si]
    for s in sp.base_surfaces:
        out[f"基準|{s}"] = allv[:, SURFACES.index(s)]
    return {s: out[s] for s in sp.scopes}


def metric(S: np.ndarray, m: str) -> np.ndarray:
    """S [..., 日目の群, 統計] → [..., 日目の群](pt)。"""
    with np.errstate(divide="ignore", invalid="ignore"):
        if m == "pos":
            v = S[..., pi_(0, "top3")] / S[..., pi_(0, "cnt")] - S[..., pi_(2, "top3")] / S[..., pi_(2, "cnt")]
        else:
            a, e = ("top3", "exp3") if m == "gate3" else ("win", "expw")
            ex = [(S[..., gi(g, a)] - S[..., gi(g, e)]) / S[..., gi(g, "cnt")] for g in (0, 2)]
            v = ex[1] - ex[0]
    return v * 100.0


def estimates(B: Blocks, w: np.ndarray, sp: Spec = DEFAULT) -> dict:
    """重み w [k, 開催日] → {範囲: {量: [k, 日目の群]}}(pt)。点推定・前半後半・引き直しで同じ関数を通す。"""
    S = scope_sums(B, w, sp)
    return {s: {m: metric(S[s], m) for m in METRICS} for s in sp.scopes}


def delta(v: np.ndarray) -> np.ndarray:
    return v[..., LAST] - v[..., OPEN]


def r2(x) -> float | None:
    return None if x is None or not np.isfinite(x) else round(float(x), 2)


def interval(est, halves, reps: np.ndarray, words: tuple[str, str]) -> dict:
    ok = np.isfinite(reps)
    lo, hi = (float(x) for x in np.percentile(reps[ok], [2.5, 97.5])) if ok.any() else (np.nan, np.nan)
    h = [float(x) for x in halves]
    if not (np.isfinite(lo) and np.isfinite(hi)):
        word = NO_CALC
    elif lo > 0:
        word = words[0]
    elif hi < 0:
        word = words[1]
    else:
        word = NO_DIFF
    if all(np.isfinite(x) for x in h):
        remain = bool((lo > 0 and all(x > 0 for x in h)) or (hi < 0 and all(x < 0 for x in h)))
    else:
        remain = None  # 前半か後半が計算できない(0 レースの半分など)→「残る」を判定しない(A4)
    return {"est": r2(est), "lo": r2(lo), "hi": r2(hi), "前半": r2(h[0]), "後半": r2(h[1]), "word": word,
            "remain": remain, "nan_reps": int((~ok).sum())}


def point(est, halves) -> dict:
    return {"est": r2(est), "前半": r2(halves[0]), "後半": r2(halves[1])}


def diff_words(m: str, venue: str) -> tuple[str, str]:
    """場 − 基準 の言葉(場の名前を入れる。既定は東京で今までと同じ文)。"""
    a, b = WORDS[(m, "diff")]
    return a.format(v=venue), b.format(v=venue)


def group_table(S: np.ndarray, tab: dict) -> dict:
    """S [日目の群, 統計](点推定の和)→ 群ごとの内訳(点推定だけ。短い回は数だけ)。"""
    out = {}
    with np.errstate(divide="ignore", invalid="ignore"):
        for di, g in enumerate(DAY_GROUPS):
            T = S[di]
            rec = {"races": tab[g]["races"], "horses": int(round(sum(T[gi(x, "cnt")] for x in range(3))))}
            if di != SHORT:
                rec["gate"] = {name: {"horses": int(round(T[gi(x, "cnt")])),
                                      "top3_rate": r2(100 * T[gi(x, "top3")] / T[gi(x, "cnt")]),
                                      "top3_minus_exp3": r2(100 * (T[gi(x, "top3")] - T[gi(x, "exp3")]) / T[gi(x, "cnt")]),
                                      "win_minus_expw": r2(100 * (T[gi(x, "win")] - T[gi(x, "expw")]) / T[gi(x, "cnt")])}
                               for x, name in enumerate(GATE)}
                rec["pos"] = {name: {"horses": int(round(T[pi_(x, "cnt")])),
                                     "top3_rate": r2(100 * T[pi_(x, "top3")] / T[pi_(x, "cnt")])}
                              for x, name in enumerate(POSN)}
            out[g] = rec
    return out


def analyze(rows: list[Row], tab: dict, sp: Spec = DEFAULT) -> tuple[dict, dict]:
    """点推定・前半後半・引き直し(同じ重みで場と基準)→ (json に入れる物, selftest で見る生の物)。"""
    B = Blocks(rows)
    W, seeds = boot_weights(B)
    late = np.array([d >= HALF_START for d in B.date], dtype=bool)
    ones = np.ones((1, B.nb))
    P, H, R = estimates(B, ones, sp), estimates(B, np.stack([~late, late]).astype(float), sp), estimates(B, W, sp)
    S1 = scope_sums(B, ones, sp)
    scopes = {}
    for s in sp.scopes:
        q = {}
        for m in METRICS:
            rec = {}
            for di, g in enumerate(DAY_GROUPS[:3]):
                if g in CI_LEVELS[m]:
                    rec[g] = interval(P[s][m][0, di], H[s][m][:, di], R[s][m][:, di], WORDS[(m, "level")])
                else:
                    rec[g] = point(P[s][m][0, di], H[s][m][:, di])
            rec[DELTA] = interval(delta(P[s][m])[0], delta(H[s][m]), delta(R[s][m]), WORDS[(m, "delta")])
            q[m] = rec
        scopes[s] = {"q": q, "groups": group_table(S1[s][0], tab["scopes"][s])}
    diff = {}
    for vs, bs in sp.diffs:
        rec = {}
        for m in METRICS:
            def dd(E: dict) -> np.ndarray:
                return delta(E[vs][m]) - delta(E[bs][m])
            rec[m] = (interval(dd(P)[0], dd(H), dd(R), diff_words(m, vs.split("|")[0])) if m in DIFF_CI
                      else point(dd(P)[0], dd(H)))
        diff[vs] = rec
    recs = [r for x in scopes.values() for q in x["q"].values() for r in q.values()]
    recs += [r for d in diff.values() for r in d.values()]
    n = sum(1 for r in recs if r.get("lo") is not None)
    core = {"scopes": scopes, sp.diff_key: diff if sp.is_all else diff[f"{TOKYO}|芝"], "n_tried": n,
            "n_planned": sp.n_planned, "seeds": seeds,
            "blocks": {"全場": B.nb, **{v: int((B.venue == v).sum()) for v in sp.venues}}}
    return core, {"B": B, "W": W, "P": P, "H": H}


# ---- counts と run ---------------------------------------------------------------------------
def open_window() -> tuple:
    """守り → 窓を読む → race_id の形 → 日目の群 → base(着順を読まない)。"""
    guard()
    conn, src = cf.load("jra")
    window = [(rid, d, tc) for rid, d, tc in conn.execute("SELECT race_id, date, track_code FROM races")]
    keys = meet_keys(window)
    grp, _ = day_groups(keys)
    base, skip0 = cf.base_races(conn, "jra")
    return conn, src, window, keys, grp, base, skip0


def run_counts(sp: Spec = DEFAULT) -> dict:
    conn, src, window, keys, grp, base, skip0 = open_window()
    out = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "period": PERIOD,
           "half_start": HALF_START, "source": src, "window": describe(conn, *PERIOD),
           "race_id": {"window_races": len(window), "bad": 0,
                       "checked": "長さ 12・数字・年 = 日付の年・場 = track_code・回 >= 1・日目 1-12・R 1-12"},
           "meets": meet_summary(keys, {rid: d for rid, d, _ in window}, sp),
           "base_races": len(base), "skip_base": dict(skip0), **count_table(base, grp, sp)}
    conn.close()
    if sp.is_all:  # 全場版だけ足す(A6)
        bl, bt = block_counts(base)
        out.update({"blocks": bl, "blocks_turf": bt, "empty_half": empty_halves(out["halves"]), "n_planned": sp.n_planned})
    sp.counts.parent.mkdir(parents=True, exist_ok=True)
    sp.counts.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def print_counts(c: dict, sp: Spec = DEFAULT) -> None:
    w = c["window"]
    print("window", w["min_date"], w["max_date"], "races", w["rows"]["races"], "sha", w["race_id_sha256"][:12])
    print("race_id ok", c["race_id"]["window_races"], "base", c["base_races"], "skip_base", c["skip_base"])
    for name, x in c["meets"].items():
        extra = ("blocks", c["blocks"][name], "turf_days", c["blocks_turf"][name]) if sp.is_all else ()
        print(name, "meets", x["meets"], "max_day", x["max_day"], "days", x["days_in_window"], "short", x["short_meets"],
              "gap", x["meets_with_gap"], "not_day1", x["meets_not_from_day1"], "2dates", x["days_with_2_dates"],
              "reversed", x["meets_date_order_reversed"], *extra)
    for s in sp.scopes:
        print(s, {g: c["scopes"][s][g]["races"] for g in DAY_GROUPS}, "halves", c["halves"][s])
    if sp.is_all:
        print("scopes", len(sp.scopes), "n_planned", c["n_planned"], "empty_half", c["empty_half"])


def run(sp: Spec = DEFAULT) -> dict:
    name = sp.out.relative_to(HERE).as_posix()
    if sp.out.exists():
        raise SystemExit(f"{name} があるので止める(1 回だけ)")
    if not sp.counts.exists():
        raise SystemExit(f"{sp.counts.relative_to(HERE).as_posix()} が無い(先に counts)")
    cnt = json.loads(sp.counts.read_text(encoding="utf-8"))
    conn, src, window, keys, grp, base, skip0 = open_window()
    tab = count_table(base, grp, sp)
    if (describe(conn, *PERIOD) != cnt["window"] or any(tab[k] != cnt[k] for k in TABLE_KEYS)
            or dict(skip0) != cnt["skip_base"]):
        conn.close()
        raise SystemExit("counts と件数・窓が合わない(counts を作り直してから)")
    races = ha.load_races(conn, end=PERIOD[1])
    mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    pas = {(rid, int(n)): p for rid, n, p in conn.execute(
        "SELECT race_id, horse_number, passing_order FROM entries WHERE horse_number IS NOT NULL")}
    conn.close()
    rows, skip = build_rows(races, base, pas, grp, sp)
    del races, pas
    if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
        raise SystemExit(f"load_races と counts の食い違い {dict(skip)}")
    if rows_table(rows, sp) != tab:
        raise SystemExit("1 頭 1 行の表が counts の表と合わない")
    core, _ = analyze(rows, tab, sp)
    res = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "period": PERIOD,
                    "half_start": HALF_START, "n_boot": N_BOOT, "seed": SEED, "source": src, "window": cnt["window"],
                    "market": mk, "skip_base": dict(skip0), "skip_run": dict(skip), "horse_rows": len(rows)},
           "counts": tab, "meets": meet_summary(keys, {rid: d for rid, d, _ in window}, sp), **core}
    sp.out.parent.mkdir(parents=True, exist_ok=True)
    sp.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    sp.report.write_text(report_all(res) if sp.is_all else report(res), encoding="utf-8")
    mn = core["scopes"]["東京|芝"]["q"]["gate3"][DELTA]  # 全場版でも同じ所を出す(既定の主と同じ数字になるはず。A3)
    print(f"{name} sha256", hashlib.sha256(sp.out.read_bytes()).hexdigest()[:12], "n", core["n_tried"],
          "main", mn["est"], [mn["lo"], mn["hi"]], "halves", mn["前半"], mn["後半"])
    return res


# ---- 報告の表 ---------------------------------------------------------------------------------
def f_num(x) -> str:
    return "—" if x is None else f"{x:+.2f}"


def f_half(rec: dict) -> str:
    return f"前半 {f_num(rec['前半'])} / 後半 {f_num(rec['後半'])}"


def f_iv(rec: dict, n: int) -> str:
    if "lo" not in rec:  # 点推定だけ(n に数えない)
        return f"{f_num(rec['est'])}・{f_half(rec)}"
    if rec["lo"] is None:
        return NO_CALC
    s = f"{f_num(rec['est'])} [{rec['lo']:+.2f}, {rec['hi']:+.2f}] {rec['word']}"
    if rec["word"] != NO_DIFF:
        s += f"({n} 本の中の 1 本・{REMAIN[rec['remain']]})"
    return f"{s}・{f_half(rec)}"


def _intro(n: int) -> list[str]:
    """md の頭の説明(既定と全場版で同じ)。"""
    return [f"中央 {PERIOD[0]}〜{PERIOD[1]}(障害・新馬・直線などを除く)。記述で、同じ窓で見た {n} 本の中の数字。"
            "[ ] は開催日で振った 95% 区間。前半 = 2021〜22 年・後半 = 2023〜24 年の点推定。", "",
            "- 開幕 = 各回の 1〜2 日目、最後 = その回の最後の 2 日、その他 = 間の日。最大 3 日目までの短い回はどれにも入れない。",
            "- 外 − 内 = 外枠(馬番が出走馬の後ろ 1/3)の「3着内 − 市場の見込み」から内枠(前 1/3)の同じ値を引いた物(pt)。"
            "正 = 外枠が見込みより来る。",
            "- 外 − 内 の勝ち = 同じ形で「勝ち − 市場の勝つ見込み」(pt)。",
            "- 前 − 後ろ = レース後の最初のコーナーで前 1/3 の馬の 3着内率 − 後ろ 1/3 の馬の 3着内率(pt)。"
            "市場とは比べない、コースの前残りの性格。",
            "- 見立て(開幕は内・前、終わりは外差し)の向き = 最後 − 開幕 が 外 − 内 で正、前 − 後ろ で負。"]


def _group_tables(sc: dict, n: int, scopes) -> list[str]:
    """日目の群ごとの表(範囲ごとに 1 つ)。"""
    L = []
    for s in scopes:
        q, gr = sc[s]["q"], sc[s]["groups"]
        L += [f"### {LABEL[s]}", "",
              "| 群 | レース | 外 − 内 | 前 − 後ろ | 外 − 内 の勝ち | 3着内 − 見込み 内 / 中 / 外 | 3着内率 前 / 後ろ |",
              "|---|---|---|---|---|---|---|"]
        for g in DAY_GROUPS:
            x = gr[g]
            if g == "短い回":
                L.append(f"| {g} | {x['races']} | 数だけ | | | | |")
                continue
            trip = " / ".join(f_num(x["gate"][k]["top3_minus_exp3"]) for k in GATE)
            pair = " / ".join("—" if x["pos"][k]["top3_rate"] is None else f"{x['pos'][k]['top3_rate']:.1f}%"
                              for k in ("前", "後ろ"))
            L.append(f"| {g} | {x['races']} | " + " | ".join(f_iv(q[k][g], n) for k in ("gate3", "pos", "gatew"))
                     + f" | {trip} | {pair} |")
        L.append("")
    return L


def _count_lines(res: dict) -> list[str]:
    """件数の節(既定と全場版で同じ形)。"""
    m = res["meta"]
    L = ["## 件数", ""]
    for name, x in res["meets"].items():
        L.append(f"- {name}: 回 {x['meets']}・最大の日目の分布 {x['max_day']}・窓の中の日数の分布 {x['days_in_window']}・"
                 f"短い回 {x['short_meets'] or 'なし'}")
    L += [f"- 除いたレース(base): {m['skip_base']}", f"- run の数え: {m['skip_run']}",
          f"- 1 頭 1 行: {m['horse_rows']}・開催日のブロック {res['blocks']}", ""]
    return L


def report(res: dict) -> str:
    m, sc, n = res["meta"], res["scopes"], res["n_tried"]
    L = [f"# 東京の開催の進み: 開幕の 2 日と最後の 2 日(phase299、{m['made_at'][:10]})", "", *_intro(n), "",
         "## 主: 東京の芝の 最後 − 開幕 の 外 − 内", "", f"- {f_iv(sc['東京|芝']['q']['gate3'][DELTA], n)}", "",
         "## 最後 − 開幕", "", "| 範囲 | 外 − 内 | 前 − 後ろ | 外 − 内 の勝ち |", "|---|---|---|---|"]
    for s in SCOPES:
        q = sc[s]["q"]
        L.append(f"| {LABEL[s]} | " + " | ".join(f_iv(q[x][DELTA], n) for x in ("gate3", "pos", "gatew")) + " |")
    d = res[DIFF]
    L.append("| 東京 芝 − 基準 | " + " | ".join(f_iv(d[x], n) for x in ("gate3", "pos", "gatew")) + " |")
    L += ["", "## 日目の群ごと", "", *_group_tables(sc, n, SCOPES), *_count_lines(res)]
    return "\n".join(L) + "\n"


def report_all(res: dict) -> str:
    """全場版の md(A1〜A5)。表の形は既定と同じで、範囲が 22・場 − 基準 が 20。"""
    m, sc, n, dif = res["meta"], res["scopes"], res["n_tried"], res[DIFF_ALL]
    L = [f"# 中央 10 場の開催の進み: 開幕の 2 日と最後の 2 日(phase299 全場版、{m['made_at'][:10]})", "", *_intro(n),
         "- 場 − 基準 = 同じ振りの中で、場の 最後 − 開幕 から 基準(中央全場の同じ芝ダ。その場を含む)の 最後 − 開幕 を引いた物。",
         "- 前半か後半が計算できない範囲(京都は 2023 年 4 月の再開で前半が無い)は、区間を全体で出し、残るかは「計算できない」とする。",
         ""]
    for surf in SURFACES:
        L += [f"## 最後 − 開幕({surf})", "", "| 範囲 | 外 − 内 | 前 − 後ろ | 外 − 内 の勝ち |", "|---|---|---|---|"]
        for s in ALL.scopes:
            if s.split("|")[1] == surf:
                q = sc[s]["q"]
                L.append(f"| {LABEL[s]} | " + " | ".join(f_iv(q[x][DELTA], n) for x in METRICS) + " |")
        L.append("")
    L += ["## 場 − 基準 の 最後 − 開幕", "", "| 範囲 | 外 − 内 | 前 − 後ろ | 外 − 内 の勝ち |", "|---|---|---|---|"]
    for vs, _ in ALL.diffs:
        L.append(f"| {LABEL[vs]} − 基準 | " + " | ".join(f_iv(dif[vs][x], n) for x in METRICS) + " |")
    L += ["", "## 日目の群ごと", "", *_group_tables(sc, n, ALL.scopes), *_count_lines(res)]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) ------------------------------------------------------------------
SYN_SEED, PLANT = 20261116, 0.05
SYN_PLAN = {"05": 12, "06": 4, "08": 4}  # 場の番号 → 1 年の回の数(どれも 8 日)
SYN_YEARS = range(2021, 2025)
SYN_ALL_PLAN = {  # 全場の形(A4): 場の番号 → {年: [(回, 日数)]}。1 日 12 レース(1-8R 芝・9-12R ダ)
    "01": {y: [(1, 4), (2, 4)] for y in SYN_YEARS},  # 札幌: 4 日の回だけ(その他が空)
    "02": {y: [(1, 6), (2, 3), (3, 3), (4, 3)] for y in SYN_YEARS},  # 函館: 3 日の短い回が多い
    "03": {2022: [(1, 8)], 2024: [(1, 4)]},  # 福島: 回が少ない(開幕・最後が細い)
    "04": {y: [(1, 8), (2, 8)] for y in SYN_YEARS},
    "05": {y: [(1, 8), (2, 8), (3, 8)] for y in SYN_YEARS},
    "06": {y: [(1, 8), (2, 8), (3, 8)] for y in SYN_YEARS},
    "07": {y: [(1, 6), (2, 6)] for y in SYN_YEARS},
    "08": {y: [(1, 8), (2, 8), (3, 8)] for y in (2023, 2024)},  # 京都: 2023 年から(前半が空)
    "09": {y: [(1, 8), (2, 8), (3, 8)] for y in SYN_YEARS},
    "10": {y: [(1, 8), (2, 8)] for y in SYN_YEARS},
}
PLANT_ALL = 0.10


def _syn_meets(y: int, vc: str) -> list[tuple[int, int]]:
    """既定の作り物の回(どれも 8 日)。東京だけ 2021 年に 3 日の短い回・2022 年に 4 日の回を 1 つずつ足す。"""
    nk = SYN_PLAN[vc]
    meets = [(k, 8) for k in range(1, nk + 1)]
    if vc == TOKYO_CODE and y in (2021, 2022):
        meets.append((nk + 1, 3 if y == 2021 else 4))
    return meets


def _all_meets(y: int, vc: str) -> list[tuple[int, int]]:
    return SYN_ALL_PLAN[vc].get(y, [])


def fake_world(plant: float, seed: int, meets_of=_syn_meets, codes: tuple = tuple(SYN_PLAN),
               plant_at: tuple = ((TOKYO_CODE, "芝"),)) -> dict:
    """作り物の窓・base・load_races・通過順と、答え合わせの行(analyze と独立に作る)。
    東京は 1 年 12 回 × 8 日に、2021 年は 3 日の短い回・2022 年は 4 日の回を 1 つずつ足す。中山・京都は 1 年 4 回 × 8 日。
    1 日 12 レース(1-8R 芝・9-12R ダ)、出走 14-18 頭(馬番は 1 つ飛ぶ)、通過順は 1 割ほど空。
    plant: plant_at の (場の番号, 芝ダ) の最後の 2 日の外枠だけ、3着内の確率に足す割合(0.05 = +5pt)。
    meets_of(年, 場の番号) → [(回, 日数)]・codes = 場の番号の順。既定の引数で今までと同じ作り物(乱数の順も同じ)。"""
    rng = np.random.default_rng(seed)
    window, base, races, pas, truth = [], {}, [], {}, []
    for y in SYN_YEARS:
        for vc in codes:
            for k, ndays in meets_of(y, vc):
                for d in range(1, ndays + 1):
                    day = (_date(y, 1, 1) + timedelta(days=(k - 1) * 28 + (d - 1) * 2 + int(vc) % 3)).isoformat()
                    dg = SHORT if ndays <= 3 else OPEN if d <= 2 else LAST if d >= ndays - 1 else MID
                    for r in range(1, 13):
                        rid = f"{y}{vc}{k:02d}{d:02d}{r:02d}"
                        surf = "芝" if r <= 8 else "ダート"
                        window.append((rid, day, vc))
                        n = int(rng.integers(14, 19))
                        nums = sorted(int(x) for x in rng.choice(np.arange(1, n + 2), size=n, replace=False))
                        w = rng.lognormal(0.0, 0.7, size=n)
                        e3 = np.clip(3.0 * w / w.sum(), 0.02, 0.9)
                        ew = w / w.sum()
                        order = rng.permutation(n) + 1
                        u1, u2, u3 = rng.random(n), rng.random(n), rng.random(n)
                        runners = []
                        for i, num in enumerate(nums):
                            outer = 3 * (i + 1) > 2 * n
                            p = e3[i] + (plant if (vc, surf) in plant_at and dg == LAST and outer else 0.0)
                            top3 = bool(u1[i] < p)
                            win = top3 and bool(u2[i] < min(1.0, ew[i] / e3[i]))
                            x = ha.Runner(f"h{rid}{num:02d}", num, 1 if win else 2 if top3 else 9, None, None, None,
                                          float(1.0 / ew[i]))
                            x.exp3, x.expw = float(e3[i]), float(ew[i])
                            runners.append(x)
                            p1 = None if u3[i] < 0.1 else int(order[i])
                            pas[(rid, num)] = None if p1 is None else f"{p1}-{min(n, p1 + 1)}"
                            truth.append((cf.JRA_NAME[vc], surf, day, dg, i + 1, n, p1, float(top3), float(win),
                                          float(e3[i]), float(ew[i])))
                        races.append(ha.RaceRec(rid, day, vc, surf, 1600, "良", runners))
                        base[rid] = {"venue": cf.JRA_NAME[vc], "date": day, "surface": surf, "distance": 1600,
                                     "level": "1勝", "n": n, "numbers": nums}
    return {"window": window, "base": base, "races": races, "pas": pas, "truth": truth}


def naive(truth: list[tuple], venues: tuple = (TOKYO,), base_surfaces: tuple = ("芝",)) -> dict:
    """analyze と独立に 1 頭ずつ足した点推定 {(範囲, 量, 全体/前半/後半): [開幕, 最後, その他]}(pt)。
    範囲の決めは scopes_of を使わずに書く: 場が venues にあれば「場|芝ダ」、芝ダが base_surfaces にあれば「基準|芝ダ」。"""
    acc: dict = defaultdict(float)
    for venue, surf, day, dg, rank, n, pos, top3, win, e3, ew in truth:
        if dg == SHORT:
            continue
        sc = ([venue + "|" + surf] if venue in venues else []) + (["基準|" + surf] if surf in base_surfaces else [])
        g = 0 if 3 * rank <= n else 2 if 3 * rank > 2 * n else 1
        p = None if pos is None else 0 if 3 * pos <= n else 2 if 3 * pos > 2 * n else 1
        for s in sc:
            for part in ("全体", "前半" if day < HALF_START else "後半"):
                k = (s, part, dg)
                acc[k + ("g", g, "cnt")] += 1
                acc[k + ("g", g, "gate3")] += top3 - e3
                acc[k + ("g", g, "gatew")] += win - ew
                if p is not None:
                    acc[k + ("p", p, "cnt")] += 1
                    acc[k + ("p", p, "top3")] += top3

    def val(k: tuple, m: str) -> float:
        def a(*x):
            return acc.get(k + x, 0.0)
        try:
            if m == "pos":
                return 100 * (a("p", 0, "top3") / a("p", 0, "cnt") - a("p", 2, "top3") / a("p", 2, "cnt"))
            return 100 * (a("g", 2, m) / a("g", 2, "cnt") - a("g", 0, m) / a("g", 0, "cnt"))
        except ZeroDivisionError:
            return float("nan")

    names = [v + "|" + s for v in venues for s in SURFACES] + ["基準|" + s for s in base_surfaces]
    return {(s, m, part): np.array([val((s, part, dg), m) for dg in (OPEN, LAST, MID)])
            for s in names for m in METRICS for part in ("全体", "前半", "後半")}


def run_world(world: dict, sp: Spec = DEFAULT) -> dict:
    """run と同じ道(形の確かめ → 日目の群 → build_rows → 表 → analyze)を作り物で通す。"""
    keys = meet_keys(world["window"])
    grp, _ = day_groups(keys)
    rows, skip = build_rows(world["races"], world["base"], world["pas"], grp, sp)
    tab = count_table(world["base"], grp, sp)
    core, raw = analyze(rows, tab, sp)
    return {"keys": keys, "grp": grp, "rows": rows, "skip": skip, "tab": tab, "core": core, "raw": raw}


def selftest() -> None:
    bad: list[str] = []

    def check(ok, msg: str) -> None:
        print(("OK  " if ok else "NG  ") + msg)
        if not ok:
            bad.append(msg)

    def stops(fn) -> bool:
        try:
            fn()
        except SystemExit:
            return True
        return False

    # 1. 読む前の守り(純粋な関数で)
    t_ok, m_ok = datetime(2026, 11, 16, 21, 30), datetime(2026, 11, 16, 21, 5)
    check(block_reason(False, m_ok, t_ok) is None, "守り: lock なし・21:00 より後の更新・21:20 より後なら通る")
    check(block_reason(True, m_ok, t_ok) is not None, "守り: lock があれば止まる")
    check(block_reason(False, datetime(2026, 11, 9, 21, 0, 20), t_ok) is not None, "守り: 更新が 21:00 より前なら止まる")
    check(block_reason(False, None, t_ok) is not None, "守り: keiba_jv.db が無ければ止まる")
    check(block_reason(False, m_ok, datetime(2026, 11, 16, 21, 10)) is not None, "守り: 21:20 より前は止まる")

    # 2. race_id の形
    good = [("202105010101", "2021-01-30", "05")]
    check(not stops(lambda: meet_keys(good)), "形: 正しい race_id は通る")
    for rid, d, tc, why in (("202106010101", "2021-01-30", "05", "場が track_code と違う"),
                            ("202105010001", "2021-01-30", "05", "日目 0"),
                            ("202105011301", "2021-01-30", "05", "日目 13"),
                            ("202105010113", "2021-01-30", "05", "R 13"),
                            ("202005010101", "2021-01-30", "05", "年が日付と違う"),
                            ("20210501010", "2021-01-30", "05", "長さ 11"),
                            ("2021050101A1", "2021-01-30", "05", "数字でない"),
                            ("202105000101", "2021-01-30", "05", "回 0")):
        check(stops(lambda: meet_keys(good + [(rid, d, tc)])), f"形: {why} なら止まる")
    check(stops(lambda: gate_rank([1, 1, 2, 3, 4])), "馬番が重複していれば止まる")

    # 3. 日目の群(手で作った回)
    spec = {("05", 1): (range(1, 9), {1: OPEN, 2: OPEN, 3: MID, 4: MID, 5: MID, 6: MID, 7: LAST, 8: LAST}),
            ("05", 2): (range(1, 5), {1: OPEN, 2: OPEN, 3: LAST, 4: LAST}),
            ("05", 3): (range(1, 4), {1: SHORT, 2: SHORT, 3: SHORT}),
            ("06", 1): (range(3, 9), {3: MID, 4: MID, 5: MID, 6: MID, 7: LAST, 8: LAST})}
    win, want = [], {}
    for (tc, k), (days, rule) in spec.items():
        for d in days:
            for r in (1, 12):
                rid = f"2021{tc}{k:02d}{d:02d}{r:02d}"
                win.append((rid, f"2021-{k + 2:02d}-{d + 10:02d}", tc))
                want[rid] = rule[d]
    grp_h, mx_h = day_groups(meet_keys(win))
    check(grp_h == want, "日目の群: 8 日の回・4 日の回(開幕 2 と最後 2)・3 日の短い回・1-2 日目の無い回")
    check(mx_h[(2021, "05", 3)] == 3 and mx_h[(2021, "06", 1)] == 8, "日目の群: 回ごとの最大の日目")

    # 4. 植えた物(東京の芝の最後の 2 日の外枠に +5pt)
    world = fake_world(PLANT, SYN_SEED)
    w1 = run_world(world)
    tab, core, raw = w1["tab"], w1["core"], w1["raw"]
    check(rows_table(w1["rows"]) == tab, "件数の表: base から作った表と 1 頭 1 行から作った表が一致")
    check(json.loads(json.dumps(tab, ensure_ascii=False)) == tab, "件数の表: json を通しても同じ(run の counts との突き合わせ)")
    nm = SYN_PLAN[TOKYO_CODE] * 4
    want_n = {("東京|芝", "開幕"): (nm * 2 + 2) * 8, ("東京|芝", "最後"): (nm * 2 + 2) * 8,
              ("東京|芝", "その他"): nm * 4 * 8, ("東京|芝", "短い回"): 3 * 8,
              ("東京|ダート", "開幕"): (nm * 2 + 2) * 4, ("東京|ダート", "短い回"): 3 * 4,
              ("基準|芝", "開幕"): (nm * 2 + 2) * 8 + (SYN_PLAN["06"] + SYN_PLAN["08"]) * 4 * 2 * 8}
    got_n = {k: tab["scopes"][k[0]][k[1]]["races"] for k in want_n}
    check(got_n == want_n, f"件数の表: 日目の群ごとのレース数が作りどおり {list(got_n.values())}")
    ms = meet_summary(w1["keys"], {rid: d for rid, d, _ in world["window"]})
    check(ms[TOKYO]["short_meets"] == ["2021-東京-13"] and ms[TOKYO]["max_day"] == {"3": 1, "4": 1, "8": nm},
          f"回の数え: 東京の短い回と最大の日目の分布 {ms[TOKYO]['max_day']}")
    base2 = dict(world["base"])
    rid0 = next(iter(base2))
    base2[rid0] = {**base2[rid0], "numbers": base2[rid0]["numbers"][:-1]}
    base2["202905010101"] = dict(base2[rid0])
    _, sk = build_rows(world["races"], base2, world["pas"], w1["grp"])
    check(sk["出走馬が counts と違う"] == 1 and sk["counts にあり load_races に無い"] == 1,
          "build_rows: 出走馬の食い違いと load_races に無いレースを数える")

    nv = naive(world["truth"])
    same = True
    for s in SCOPES:
        for m in METRICS:
            for part, arr in (("全体", raw["P"][s][m][0]), ("前半", raw["H"][s][m][0]), ("後半", raw["H"][s][m][1])):
                same &= bool(np.allclose(arr[:3], nv[(s, m, part)], atol=1e-9, rtol=0, equal_nan=True))
    check(same, "素朴な数え直し: 範囲 3 × 量 3 × 群 3 × 全体・前半・後半 の点推定が 1e-9 で一致")
    same2 = True
    for s in SCOPES:
        for m in METRICS:
            v = nv[(s, m, "全体")]
            same2 &= abs(core["scopes"][s]["q"][m][DELTA]["est"] - (v[1] - v[0])) < 0.006
    for m in METRICS:
        t, b = nv[("東京|芝", m, "全体")], nv[("基準|芝", m, "全体")]
        same2 &= abs(core[DIFF][m]["est"] - ((t[1] - t[0]) - (b[1] - b[0]))) < 0.006
    check(same2, "素朴な数え直し: json の 最後-開幕 と 東京-基準 が丸めの幅で一致")

    B, W = raw["B"], raw["W"]
    check(all(np.all(W[:, B.venue == v].sum(axis=1) == (B.venue == v).sum()) for v in set(B.venue)),
          "引き直し: 場ごとにその場の開催日の数だけ引いている")
    ones3 = estimates(B, np.ones((3, B.nb)))
    check(all(np.allclose(ones3[s][m], np.repeat(raw["P"][s][m], 3, axis=0), equal_nan=True)
              for s in SCOPES for m in METRICS), "重みを全部 1 にすると点推定に戻る(3 行とも)")
    recs = [r for x in core["scopes"].values() for q in x["q"].values() for r in q.values() if "lo" in r]
    recs += [r for r in core[DIFF].values() if "lo" in r]
    check(len(recs) == N_PLANNED == core["n_tried"], f"区間の数 n = {core['n_tried']}(予定 {N_PLANNED})")
    check(all(r["lo"] is not None and r["hi"] is not None and r["lo"] < r["hi"] and r["nan_reps"] == 0 for r in recs),
          "区間: どれも計算でき、下 < 上、計算できない回 0")
    mn = core["scopes"]["東京|芝"]["q"]["gate3"][DELTA]
    check(mn["lo"] > 0 and 2 <= mn["est"] <= 8 and mn["remain"],
          f"植えた物: 主 {mn['est']} [{mn['lo']}, {mn['hi']}] 前半 {mn['前半']} 後半 {mn['後半']}"
          "(+5 付近・区間が 0 より上・前半と後半とも正)")
    dd = core[DIFF]["gate3"]
    check(dd["est"] is not None and dd["est"] > 0, f"植えた物: 東京-基準 の 主 {dd['est']} [{dd['lo']}, {dd['hi']}](正)")
    try:
        text = json.dumps(core, ensure_ascii=False)
        ok_json = bool(text)
    except (TypeError, ValueError):
        ok_json = False
    check(ok_json, "json に書ける(numpy の型が残っていない)")
    res = {"meta": {"made_at": "selftest", "skip_base": {}, "skip_run": dict(w1["skip"]), "horse_rows": len(w1["rows"])},
           "counts": tab, "meets": ms, **core}
    md = report(res)
    check("## 主" in md and f"{core['n_tried']} 本の中" in md and "短い回 | 24" in md, "md: 主の行・n・短い回の数が出る")
    print("  植えた物の 最後-開幕(東京の芝): 外-内", mn["est"], [mn["lo"], mn["hi"]],
          "前-後ろ", core["scopes"]["東京|芝"]["q"]["pos"][DELTA]["est"],
          "/ 東京のダ 外-内", core["scopes"]["東京|ダート"]["q"]["gate3"][DELTA]["est"],
          "/ 基準 外-内", core["scopes"]["基準|芝"]["q"]["gate3"][DELTA]["est"])
    del world, w1, raw, B, W

    # 5. 植えない物
    world0 = fake_world(0.0, SYN_SEED + 1)
    w0 = run_world(world0)
    nv0 = naive(world0["truth"])
    same0 = all(np.allclose(w0["raw"]["P"][s][m][0, :3], nv0[(s, m, "全体")], atol=1e-9, rtol=0, equal_nan=True)
                for s in SCOPES for m in METRICS)
    check(same0, "植えない物: 素朴な数え直しと一致")
    m0 = w0["core"]["scopes"]["東京|芝"]["q"]["gate3"][DELTA]
    check(abs(m0["est"]) <= 3 and 2 <= m0["hi"] - m0["lo"] <= 10,
          f"植えない物: 主 {m0['est']} [{m0['lo']}, {m0['hi']}](0 付近・区間の幅 2 から 10)")
    print("  植えない物の 区間が 0 をまたぐか(参考):", m0["lo"] <= 0 <= m0["hi"])
    del world0, w0

    # 6. 既定と全場版を同じ作り物に通す(全場版の東京の芝・ダ・基準の芝は既定と同じ数字になる。A3)
    world = fake_world(PLANT, SYN_SEED)
    dates = {rid: d for rid, d, _ in world["window"]}
    wd, wa = run_world(world), run_world(world, ALL)
    cd, ca = wd["core"], wa["core"]
    check(all(ca["scopes"][s] == cd["scopes"][s] for s in SCOPES) and ca[DIFF_ALL][f"{TOKYO}|芝"] == cd[DIFF],
          "既定と全場版: 東京の芝・ダ・基準の芝の記録と 東京-基準 が全部同じ(点推定・区間・前半後半・言葉・群の内訳)")
    check(all(wa["tab"][k][s] == wd["tab"][k][s] for k in ("scopes", "halves") for s in SCOPES)
          and wa["tab"]["by_venue_turf"] == wd["tab"]["by_venue_turf"] and ca["seeds"] == cd["seeds"]
          and all(ca["blocks"][k] == cd["blocks"][k] for k in cd["blocks"]),
          "既定と全場版: 件数の表・seed・開催日のブロックが共通の所で同じ")
    msd, msa = meet_summary(wd["keys"], dates), meet_summary(wa["keys"], dates, ALL)
    check(list(msa) == [*VENUES, "全場"] and all(msa[k] == msd[k] for k in msd),
          "既定と全場版: 回の数えは 10 場と全場、東京と全場は既定と同じ")
    n_have = 3 * 2 * 5 + 2 * 5 + 3 * 2 * 2  # 作り物にある 3 場の芝・ダ、基準の芝・ダ、その 3 場の 場-基準
    check(ca["n_tried"] == n_have and ca["n_planned"] == ALL.n_planned == 150 and cd["n_planned"] == N_PLANNED == 17,
          f"全場版: 作り物に無い 7 場は落ちずに計算できない(n = {ca['n_tried']}・予定 {ca['n_planned']}、既定は {cd['n_planned']})")
    del world, wd, wa

    # 7. 全場の形(京都は 2023 年から・3 日の短い回の多い場・4 日の回だけの場・回の少ない場。A4)
    wall = fake_world(PLANT_ALL, SYN_SEED + 2, meets_of=_all_meets, codes=tuple(SYN_ALL_PLAN),
                      plant_at=(("09", "ダート"), ("08", "芝")))
    wz = run_world(wall, ALL)
    tz, cz, rz = wz["tab"], wz["core"], wz["raw"]
    check(rows_table(wz["rows"], ALL) == tz and wz["skip"]["使ったレース"] == len(wall["base"]),
          "全場の形: base から作った表と 1 頭 1 行から作った表が一致・どのレースもどれかの範囲に入る")
    want_z = {("函館|芝", "短い回"): 3 * 3 * 8 * 4, ("函館|ダート", "開幕"): 2 * 4 * 4, ("札幌|芝", "その他"): 0,
              ("札幌|芝", "最後"): 2 * 2 * 8 * 4, ("福島|芝", "開幕"): 2 * 2 * 8, ("京都|ダート", "最後"): 6 * 2 * 4,
              ("基準|ダート", "短い回"): 3 * 3 * 4 * 4}
    got_z = {k: tz["scopes"][k[0]][k[1]]["races"] for k in want_z}
    check(got_z == want_z and tz["halves"]["京都|芝"] == {"前半": 0, "後半": 6 * 8 * 8},
          f"全場の形: 群ごとのレース数が作りどおり・京都の芝は前半 0 {list(got_z.values())}")
    msz = meet_summary(wz["keys"], {rid: d for rid, d, _ in wall["window"]}, ALL)
    check(len(msz["函館"]["short_meets"]) == 12 and msz["京都"]["meets"] == 6 and msz["福島"]["max_day"] == {"4": 1, "8": 1}
          and msz["札幌"]["max_day"] == {"4": 8}, "全場の形: 回の数え(函館の短い回 12・京都 6 回・福島 2 回・札幌は 4 日の回だけ)")
    nz = naive(wall["truth"], VENUES, SURFACES)
    same_z = all(np.allclose(arr[:3], nz[(s, m, part)], atol=1e-9, rtol=0, equal_nan=True)
                 for s in ALL.scopes for m in METRICS
                 for part, arr in (("全体", rz["P"][s][m][0]), ("前半", rz["H"][s][m][0]), ("後半", rz["H"][s][m][1])))
    check(same_z, "全場の形: 素朴な数え直し: 範囲 22 × 量 3 × 群 3 × 全体・前半・後半 の点推定が 1e-9 で一致(空は NaN どうし)")

    def near(x, y) -> bool:
        return (x is None and not np.isfinite(y)) or (x is not None and abs(x - y) < 0.006)

    def dl(s: str, m: str) -> float:
        v = nz[(s, m, "全体")]
        return v[1] - v[0]

    same_z2 = all(near(cz["scopes"][s]["q"][m][DELTA]["est"], dl(s, m)) for s in ALL.scopes for m in METRICS)
    same_z2 &= all(near(cz[DIFF_ALL][vs][m]["est"], dl(vs, m) - dl(bs, m)) for vs, bs in ALL.diffs for m in METRICS)
    check(same_z2, "全場の形: 素朴な数え直し: json の 最後-開幕 と 場-基準 が丸めの幅で一致")
    B, W = rz["B"], rz["W"]
    check(all(np.all(W[:, B.venue == v].sum(axis=1) == (B.venue == v).sum()) for v in VENUES) and list(cz["seeds"]) == list(VENUES),
          "全場の形: 引き直しは 10 場それぞれでその場の開催日の数だけ")
    ones3 = estimates(B, np.ones((3, B.nb)), ALL)
    check(all(np.allclose(ones3[s][m], np.repeat(rz["P"][s][m], 3, axis=0), equal_nan=True)
              for s in ALL.scopes for m in METRICS), "全場の形: 重みを全部 1 にすると点推定に戻る(3 行とも)")

    def ivs(s: str) -> list[dict]:
        out = [r for q in cz["scopes"][s]["q"].values() for r in q.values() if "lo" in r]
        return out + ([r for r in cz[DIFF_ALL][s].values() if "lo" in r] if s in cz[DIFF_ALL] else [])

    recs = [r for s in ALL.scopes for r in ivs(s)]
    check(len(recs) == ALL.n_planned == cz["n_tried"] and all(r["lo"] is not None and r["lo"] < r["hi"] for r in recs),
          f"全場の形: 区間の数 n = {cz['n_tried']}(予定 {ALL.n_planned})・どれも計算でき 下 < 上")
    kyo = ivs("京都|芝") + ivs("京都|ダート")
    rest = [r for s in ALL.scopes if not s.startswith("京都|") for r in ivs(s)]
    check(len(kyo) == 14 and all(r["remain"] is None and r["前半"] is None and r["後半"] is not None for r in kyo)
          and all(isinstance(r["remain"], bool) for r in rest),
          "全場の形: 京都は区間を全体で出し、前半が空なので remain = null(ほかの範囲は true / false)")
    thin = [r for r in recs if r["nan_reps"] > 0]
    check(len(thin) > 0 and all(r["lo"] is not None for r in thin),
          f"全場の形: 振りの中で群が空の回がある区間 {len(thin)} 本も落ちずに区間が出る(福島の開幕・最後が細い)")
    hs, hd = cz["scopes"]["阪神|ダート"]["q"]["gate3"][DELTA], cz[DIFF_ALL]["阪神|ダート"]["gate3"]
    ks = cz["scopes"]["京都|芝"]["q"]["gate3"][DELTA]
    check(hs["lo"] > 0 and hd["est"] > 0 and ks["lo"] > 0,
          f"全場の形: 植えた物(阪神のダ・京都の芝の最後の 2 日の外枠 +10pt): 阪神 {hs['est']} [{hs['lo']}, {hs['hi']}]"
          f"・阪神-基準 {hd['est']}・京都 {ks['est']} [{ks['lo']}, {ks['hi']}]")
    try:
        ok_json = bool(json.dumps(cz, ensure_ascii=False))
    except (TypeError, ValueError):
        ok_json = False
    check(ok_json, "全場の形: json に書ける(numpy の型が残っていない)")
    res = {"meta": {"made_at": "selftest", "skip_base": {}, "skip_run": dict(wz["skip"]), "horse_rows": len(wz["rows"])},
           "counts": tz, "meets": msz, **cz}
    md = report_all(res)
    kl = [ln for ln in md.splitlines() if ln.startswith("| 京都")]
    check(f"{cz['n_tried']} 本の中" in md and "## 場 − 基準 の 最後 − 開幕" in md and len(kl) == 4
          and any(REMAIN[None] in ln for ln in kl) and not any("残らない" in ln for ln in kl) and "| 短い回 | 288 |" in md,
          "md(全場版): n と 場-基準 の表が出る・京都の行は「残るかは計算できない」で「残らない」が無い・函館の短い回 288")
    print("  全場の形: 区間", cz["n_tried"], "本・振りの中で群が空の回がある区間", len(thin), "本・開催日のブロック", cz["blocks"]["全場"])

    print(f"selftest: NG {len(bad)} 件")
    if bad:
        raise SystemExit(1)


def main() -> None:
    for st in (sys.stdout, sys.stderr):
        try:
            st.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="phase299 開催の進み(meet.py。既定 = 東京と基準の芝、--scope all = 中央 10 場)")
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--scope", choices=("all",), default=None,
                    help="all = 全場版(設計書 6 章。出力は all/)。付けなければ今までどおり(selftest は見ない)")
    a = ap.parse_args()
    sp = ALL if a.scope == "all" else DEFAULT
    if a.mode == "counts":
        print_counts(run_counts(sp), sp)
    elif a.mode == "run":
        run(sp)
    else:
        selftest()


if __name__ == "__main__":
    main()
