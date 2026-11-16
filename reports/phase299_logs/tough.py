"""phase299 1 段目 タフさ: 時計・上がりのかかり方(場・月・馬場)と、時計のかかる馬場でだけ市場の見込みより来る馬はいるか。

2026-11-16、記述・α なし。設計 reports/phase299_venue_profile_design.md v1.0 の 2 章・3.3。
ユーザー「競馬場ごとに特化した予想を作りたい(先行有利・タフな馬場・外枠有利など)」の 1 段目で、東京・盛岡・水沢・園田の性格を数える。

結果を読む前に固定した物(この docstring を書いてコミットしてから run を 1 回):

[設計 2 章の写し(枠・位置・タフさの 3 つで同じ)]
- 場: 東京(中央 05)・盛岡(35)・水沢(36)・園田(50)。基準 = 同じ地域の全場(中央 10 場・地方 14 場)。盛岡の芝は数だけ。
- 窓: 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)、
      地方 2023-10-01〜2026-06-30(class_front.load("nar") = db_window_nar)。DB を直に開かない。古い年・2025(中央)・取り置き・前向きは読まない。
- レース: class_front.base_races の集合と horse_aptitude.load_races の両方にあるレース。
- 市場の見込み: class_front と同じ。中央は phase37 の固定 tb._market(tb.P37_MARKET, "market")、地方は ダート・帯広除きの後に
  ha.market(fit_period=le.NAR_FIT)(絞ったリスト全体で推定してから base で絞る)。量 = 3着内 − exp3(ポイント)。副に 勝ち − expw。
- 群: 出走馬の中の順位で 1/3 ずつ(≤ n/3 と > 2n/3)。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・2,000 回・seed 固定。場と基準は同じ引き直しの中で出し、「場 − 基準」も出す。
- 半分: 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06。
  「残る」= 全体の区間が 0 をまたがず、前半・後半の点推定が同じ符号。
- 試した本数 n = 出した区間の数(前半・後半の点推定は数えない)。良さそうな物には「n 本の中の 1 本」を添える。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
- 守り: 中央は data/raw/jravan/keiba_jv.lock が無く、keiba_jv.db の更新時刻が 2026-11-16 21:00 より後のときだけ読む
  (月 21:00 の週次の更新と重ねない)。守りで止まれば理由を出し、counts は地方だけ数える。run は両方そろわなければ止まる。

[設計 3.3 の写し(タフさ)]
- レースの時計: 時計差 = 勝ち時計 − 同じコースの窓の中央値(1000m あたりの秒)、
  上がり差 = 3着内の馬の上がり 3F の平均 − 同じコースの中央値(秒)。
- カルテ: 場 × 芝ダ ごとに、馬場状態(良・稍重・重・不良)別・月別の時計差・上がり差の平均とレース数(時計の事実で、市場との比べではない)。
- 時計のかかる馬場: 場 × 芝ダ ごとに、良 と 稍重以上 のうち時計差の平均が大きい方。
- 馬の切り口(発走前に分かる 3 つ):
  (a) 重い馬 = 当日の馬体重がレースの中で重い 1/3、比べる相手は軽い 1/3。
  (b) 長い距離の好走歴 = 過去 5 走に今回より 200m 以上長い距離で 3着内、相手は過去走 2 走以上でそれが無い馬。
  (c) 時計のかかったレースの好走歴 = 過去 5 走に時計差がそのコースの遅い 1/3 のレースで 3着内、相手は同じ。
- 主: 切り口ごと・範囲ごとに、(時計のかかる馬場での差)−(かからない馬場での差)。差 = 切り口に当たる馬 − 相手 の
  (3着内 − exp3)の平均。正 = タフなときにだけ余計に来る。副: 馬場を分けない差。

[補足の決め(結果を読む前。1〜4 は依頼で決まった物、5〜13 はこの道具で決めた物)]
1. コース = 場 × 芝ダ × 距離。コースの中央値・遅い 1/3 の境・かかる側は窓の全体で 1 回だけ決め、引き直しや前半/後半の中で
   決め直さない(記述なので同じ窓でよい)。
2. 勝ち時計・上がりの無いレースは時計の計算から外す(件数を出す)。勝ち時計と上がりは別々に外す
   (上がりだけ無いレースも、時計差・かかる側・(c) には使う)。
3. (b)(c) の過去走 = 今回より前の日の直近 5 走(同じ地域の窓の中、場・芝ダを問わない)。過去走が 2 走未満の馬はどちらの群にも入れない。
   (a) は馬体重の無い馬を外し、レースの中の順位で重い 1/3 と軽い 1/3。
4. 範囲: 中央 = 東京・東京の芝・東京のダート・基準(全場・全場の芝・全場のダート)、地方 = 盛岡・水沢・園田・基準(全場)。
   コース別には分けない(切り口 × 馬場で数が細るため)。
5. 過去走とコースの中央値・遅い 1/3 のもと = 同じ地域の窓の中の ha.load_races の全レース(帯広を除く。base に無いレース・
   中央の直線・地方の芝も入る)。分析するレース(主・副・カルテ・かかる側)は 2 章のレース(地方はダートだけ)。
   ha.load_races は新馬と単勝オッズのある馬が 5 頭未満のレースを入れないので、新馬の走は過去走に入らない(phase31 の過去走と同じ)。
6. 勝ち時計 = 1 着の馬のタイム(0 以下は無い物、1000m あたり 45〜90 秒の外は「範囲の外」で無い物とする)。
   上がり = 3着内の馬(3 頭以上)が全頭 30〜55 秒の上がりを持つときの平均(どれか欠ければ無い物)。
7. 遅い 1/3 = そのコースの中で勝ち時計の速い順の平均順位(同じ時計は平均)が > 2m/3(m = そのコースで勝ち時計のあるレース数)。
   m が 10 未満のコースと勝ち時計の無いレースは遅い 1/3 を決めない(その過去走は (c) に当たらないが、過去走の数には入る)。
8. かかる側: 分析するレースで、場 × 芝ダ ごとに 良 と 稍重以上(稍重・重・不良)の時計差の平均を比べ、大きい方。
   どちらかが 0 レースか同じ値なら決めない。かかる側はレースごとの印(そのレースの 場 × 芝ダ の規則)で、基準の範囲もレースごとに分ける。
   側の決まらないレースと、馬場状態が 良・稍重・重・不良 のどれでもないレースは主に入れず、副には入れる。
9. (a): 馬体重が無い・0 以下・300kg 未満・700kg 超は無い物とする。馬体重のある馬が出走馬の 7 割未満のレースは (a) に入れない。
   順位は軽い順の平均順位(同じ体重は平均)。軽い 1/3 = 順位 ≤ m/3、重い 1/3 = 順位 > 2m/3(m = 体重のある馬)。
10. (b): 過去走の距離 − 今回の距離 ≥ 200m で 3着内。
11. ブートストラップ: 場ごとに開催日のブロックを 2,000 回引き直し(seed = 20261118 + 中央 10 場・地方 14 場の番号順の位置 + 1)、
    基準はその場ごとの引き直しの和(class_front_pt と同じ)。場・基準・場 − 基準は同じ回の引き直しから出す。
    場 − 基準 の対: 東京↔中央の全場、東京の芝↔全場の芝、東京のダート↔全場のダート、盛岡・水沢・園田↔地方の全場。
12. 区間を出すのは 主・副(範囲 10 × 切り口 3)と 場 − 基準 の主(場の範囲 6 × 切り口 3)。最大 78 本。
    勝ち − expw は点の推定だけ(n に数えない)。群のどこかが 0 頭で点が出ない物は「計算できない」で n に数えない。
13. 「残る」の前半・後半は、全体の点推定とも同じ符号のとき。前半・後半はレースの日で分ける(コースの中央値などは決め直さない)。

[全場版(設計書 6 章、v1.2。2026-11-16 夜に足した。ユーザー「この競馬場カルテを全部の競馬場分作ってほしい」)]
- --scope all で、場を 中央 10 場・地方 14 場(cf.JRA_NAME・cf.NAR_NAME の全部。帯広は入れない)に広げる。上の決め(2 章・3.3・
  補足 1〜13)は変えず、場だけを広げる。既定(--scope 4 = 東京・盛岡・水沢・園田)の動き・出力の場所・n は変えない。
- 範囲: 中央 = 場ごとに 場・場|芝・場|ダート(10 × 3)+ 基準 3(全場・全場|芝・全場|ダート)= 33、
  地方 = 場ごとに 場(14)+ 基準 1(全場)= 15。コース別には分けない(補足 4 と同じ)。
  範囲の名前・場 − 基準 の対・json のキーの作りは 4 場の版と同じ。
- カルテ: 場 × 芝ダ(分析するレースのある物)と基準。時計のかかる馬場の表は、もとから全場の分。
- 引き直しは場ごと(seed は補足 11 の 24 場の番号順)で、分析するレース・市場の見込み・かかる側も 4 場の版と同じ物を使うので、
  4 場と基準の数字は 4 場の版と同じになる。
- 区間の数 n の最大 = 主・副(48 範囲 × 切り口 3 × 2)+ 場 − 基準 の主(44 範囲 × 切り口 3)= 420 本。点が出ない物は数えない。
- 前半か後半の点推定が出ない区間(前半か後半に 0 レースの範囲。京都は 2023-04 の再開で中央の前半が 0。群が 0 頭のときも)は
  「残る」を判定しない: json の remains = null、md は「計算できない」。点の推定と区間は全体で出す。
  4 場の版はこの規則を使わない(前半・後半の点がいつも出ていて、remains は true / false だけ)。
- かかる馬場・かからない馬場のどちらかが 0 レースの 場 × 芝ダ はかかる側が決まらない(補足 8)ので、主と 場 − 基準 は
  「計算できない」(n に数えない)、副は出す。
- 出力: reports/phase299_logs/all/ の tough_counts.json・tough.json・tough.md(all/ が無ければ作る)。
  run --scope all は all/tough.json があれば止まり、all/tough_counts.json と件数・窓が合わなければ止まる。
- counts --scope all は、同じ読み込みから 4 場の版の件数も作り直し、コミット済みの tough_counts.json と読むだけで突き合わせて
  all/tough_counts.json の same_as_4 に書く(4 場の出力には書かない)。

使い方:
  uv run python reports/phase299_logs/tough.py counts [--region nar|jra|both] [--scope 4|all]
      件数・窓・除いた数だけ(着順・タイム・上がり・オッズの集計は出さない)。何度でも。tough_counts.json
      (all は all/tough_counts.json)に地域ごとに足し込む。
  uv run python reports/phase299_logs/tough.py run [--scope 4|all]
      1 回だけ。tough.json があれば止まる。counts と件数・窓が合わなければ止まる。→ tough.json・tough.md(all は all/ の下)
  uv run python reports/phase299_logs/tough.py selftest
      DB を使わない作り物で、時計差・かかる側の決め方・切り口の判定・主の向き・区間を確かめる(標準出力だけ)。
      全場版の形(場が多い・前半が空の場・片方の馬場が空の場)も通す。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date as _date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import describe  # noqa: E402

OUT, COUNTS, REPORT = HERE / "tough.json", HERE / "tough_counts.json", HERE / "tough.md"
REGIONS = ("jra", "nar")
VENUES = {"jra": ("東京",), "nar": ("盛岡", "水沢", "園田")}
HALF_END = {"jra": "2022-12-31", "nar": "2025-02-28"}  # 前半の終わり(この日を含む)
SURFS = ("芝", "ダート")
GOINGS = ("良", "稍重", "重", "不良")
WET = ("稍重", "重", "不良")
SIDES = ("かかる", "かからない", "決まらない")
GROUPS = ("当たる", "相手")
ANGLES = ("a", "b", "c")
ANGLE_NAME = {"a": "重い馬", "b": "長い距離の好走歴", "c": "時計のかかったレースの好走歴"}
N_PAST, MIN_PAST, LONGER_M = 5, 2, 200
MIN_BW_SHARE, BW_RANGE = 0.7, (300.0, 700.0)
TPK_RANGE, F3_RANGE = (45.0, 90.0), (30.0, 55.0)  # 勝ち時計の 1000m あたりの秒・上がり 3F の秒
MIN_COURSE_SLOW = 10
N_BOOT, SEED = 2000, 20261118
VALS = ("cnt", "d3", "dw", "top3")  # 頭数・3着内 − exp3・勝ち − expw・3着内
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_AFTER = datetime(2026, 11, 16, 21, 0)
ALL_VENUES = [("jra", v) for v in cf.JRA_NAME.values()] + [("nar", v) for v in cf.NAR_NAME.values()]
# 全場版(設計 6 章): "4" = 既定の 4 場、"all" = 中央 10 場・地方 14 場。出力は all/ の下。
ALL_DIR = HERE / "all"
SCOPES = ("4", "all")
SCOPE_VENUES = {"4": VENUES, "all": {"jra": tuple(cf.JRA_NAME.values()), "nar": tuple(cf.NAR_NAME.values())}}
PATHS = {"4": (OUT, COUNTS, REPORT), "all": (ALL_DIR / "tough.json", ALL_DIR / "tough_counts.json", ALL_DIR / "tough.md")}
WORDS = {"main":("かかる馬場で余計に来る", "かかる馬場の方が差が小さい"),
         "sub": ("市場の見込みより来る", "市場の見込みほど来ない"),
         "vs": ("基準より大きい", "基準より小さい")}


class GuardStop(Exception):
    """中央の守りで止める(理由を持つ)。"""


def scopes(region: str, scope: str = "4") -> list[tuple[str, str | None, str | None, str | None]]:
    """(範囲の名前, 場 or None = 全場, 芝ダ or None = 両方, 場 − 基準 の基準の範囲 or None)。
    中央 = 場ごとに 場・場|芝・場|ダート、地方 = 場ごとに 場、基準は最後。scope = "4"(既定の 4 場)か "all"(全場版)。"""
    vs = SCOPE_VENUES[scope][region]
    if region == "jra":
        own = [x for v in vs for x in ((v, v, None, "全場"), (f"{v}|芝", v, "芝", "全場|芝"), (f"{v}|ダート", v, "ダート", "全場|ダート"))]
        return own + [("全場", None, None, None), ("全場|芝", None, "芝", None), ("全場|ダート", None, "ダート", None)]
    return [(v, v, None, "全場") for v in vs] + [("全場", None, None, None)]


def in_scope(m: dict, venue: str | None, surf: str | None) -> bool:
    return (venue is None or m["venue"] == venue) and (surf is None or m["surface"] == surf)


def rnd(x, k: int = 3):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def ptv(x):
    """割合の差 → ポイント(小数 2 桁)。"""
    return None if x is None or not np.isfinite(x) else round(float(x) * 100, 2)


def roundtrip(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


def _json_default(o):
    if hasattr(o, "tolist"):
        return o.tolist()
    raise TypeError(f"json にできない: {type(o)}")


# ---- 守りと読み込み(窓の行だけ。DB を直に開かない) ---------------------------------------------
def jra_guard() -> str | None:
    """中央を読んでよければ None。だめなら理由(keiba_jv.db の週次の更新と重ねない)。"""
    if JV_LOCK.exists():
        return f"{JV_LOCK.relative_to(ROOT).as_posix()} がある(keiba_jv.db の更新の途中)"
    jv = cf.sources.JV_DB
    if not jv.exists():
        return "keiba_jv.db が無い"
    mt = datetime.fromtimestamp(jv.stat().st_mtime)
    if mt < JV_AFTER:
        return f"keiba_jv.db の更新時刻 {mt:%Y-%m-%d %H:%M} が {JV_AFTER:%Y-%m-%d %H:%M} より前(週次の更新がまだ)"
    return None


def load_region(region: str) -> dict:
    """cf.load で窓の行だけを読み、base・窓の記述・load_races・馬体重を取って閉じる。市場はここでは付けない。"""
    if region == "jra":
        why = jra_guard()
        if why:
            raise GuardStop(why)
    conn, src = cf.load(region)
    try:
        base, skip0 = cf.base_races(conn, region)
        window = describe(conn, *cf.PERIOD[region])
        loaded = ha.load_races(conn, end=cf.PERIOD[region][1])
        bw = {(rid, int(n)): w for rid, n, w in conn.execute(
            "SELECT race_id, horse_number, body_weight FROM entries WHERE horse_number IS NOT NULL")}
    finally:
        conn.close()
    if region == "jra":
        races, pool = loaded, loaded
    else:
        races = [r for r in loaded if r.surface == "ダート" and r.track != "65"]  # 市場を付けるリスト(class_front と同じ)
        pool = [r for r in loaded if r.track != "65"]  # 過去走・コースの中央値のもと(地方の芝も入る)
    return {"source": src, "window": window, "base": base, "skip_base": dict(skip0), "pool": pool, "races": races, "bw": bw}


def add_market(region: str, races: list) -> dict:
    """class_front と同じ市場の見込みを Runner に付ける(地方は ダート・帯広除きのリスト全体で推定)。"""
    if region == "jra":
        return ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    return ha.market(races, fit_period=le.NAR_FIT)


# ---- 部品(conn を受けない。counts・run・selftest で同じ物を通る) ----------------------------------
def race_times(r) -> tuple[float | None, float | None, str | None, str | None]:
    """(勝ち時計, 上がり = 3着内の上がり 3F の平均, 勝ち時計が無い理由, 上がりが無い理由)。"""
    wt = ag = why_t = why_a = None
    ws = [x.time for x in r.runners if x.finish == 1 and x.time is not None and x.time > 0]
    if not ws or not r.distance:
        why_t = "勝ち時計なし"
    elif TPK_RANGE[0] <= ws[0] / (r.distance / 1000) <= TPK_RANGE[1]:
        wt = float(ws[0])
    else:
        why_t = "勝ち時計が範囲の外"
    top = [x for x in r.runners if x.top3]
    if len(top) < 3:
        why_a = "3着内が 3 頭未満"
    elif any(x.f3 is None or x.f3 <= 0 for x in top):
        why_a = "3着内に上がりの無い馬"
    elif any(not F3_RANGE[0] <= x.f3 <= F3_RANGE[1] for x in top):
        why_a = "上がりが範囲の外"
    else:
        ag = float(np.mean([x.f3 for x in top]))
    return wt, ag, why_t, why_a


def avg_rank(sorted_vals: np.ndarray, v: float) -> float:
    """小さい順の平均順位(1 始まり、同じ値は平均)。"""
    lo = int(np.searchsorted(sorted_vals, v, "left"))
    hi = int(np.searchsorted(sorted_vals, v, "right"))
    return lo + (hi - lo + 1) / 2


def course_stats(pool: list, wt: dict, ag: dict) -> tuple[dict, dict, dict, dict]:
    """コース(場の番号 × 芝ダ × 距離)ごとの勝ち時計・上がりの中央値、遅い 1/3 の印 {race_id: bool}、コースのレース数(窓の全体で 1 回)。"""
    tk: dict = defaultdict(list)
    ak: dict = defaultdict(list)
    for r in pool:
        c = (r.track, r.surface, r.distance)
        if wt.get(r.race_id) is not None:
            tk[c].append((r.race_id, wt[r.race_id]))
        if ag.get(r.race_id) is not None:
            ak[c].append(ag[r.race_id])
    med_t = {c: float(np.median([t for _, t in v])) for c, v in tk.items()}
    med_a = {c: float(np.median(v)) for c, v in ak.items()}
    slow = {}
    for v in tk.values():
        m = len(v)
        if m < MIN_COURSE_SLOW:
            continue
        ts = np.sort(np.array([t for _, t in v]))
        for rid, t in v:
            slow[rid] = avg_rank(ts, t) > 2 * m / 3
    return med_t, med_a, slow, {c: len(v) for c, v in tk.items()}


def body_weight(w) -> tuple[float | None, str | None]:
    """(使える馬体重, 使えない理由)。"""
    try:
        v = None if w is None else float(w)
    except (TypeError, ValueError):
        v = None
    if v is None or v <= 0:
        return None, "馬体重なし"
    if not BW_RANGE[0] <= v <= BW_RANGE[1]:
        return None, "馬体重が範囲の外"
    return v, None


def weight_groups(ws: list, n: int) -> list[int] | None:
    """(a) の群: 0 = 重い 1/3(当たる)、1 = 軽い 1/3(相手)、-1 = 中・体重なし。体重のある馬が出走馬の 7 割未満なら None。"""
    have = np.sort(np.array([w for w in ws if w is not None], dtype=float))
    m = len(have)
    if m == 0 or m < MIN_BW_SHARE * n:
        return None
    out = []
    for w in ws:
        if w is None:
            out.append(-1)
            continue
        rk = avg_rank(have, w)
        out.append(1 if rk <= m / 3 else (0 if rk > 2 * m / 3 else -1))
    return out


def history(pool: list, slow: dict) -> dict:
    """馬 → (日付の並び, [(距離, 3着内, 遅い 1/3 なら True・違えば False・決めないなら None)])。日付順。"""
    h: dict = {}
    for r in sorted(pool, key=lambda r: (r.date, r.race_id)):
        s = slow.get(r.race_id)
        for x in r.runners:
            ds, recs = h.setdefault(x.horse_id, ([], []))
            ds.append(r.date)
            recs.append((r.distance, x.top3, s))
    return h


def past_flags(hist: dict, hid: str, day: str, dist: int | None) -> tuple[int, int]:
    """(b, c) の群: 0 = 当たる、1 = 相手、-1 = 過去走(今回より前の日の直近 5 走)が 2 走未満。"""
    ds, recs = hist.get(hid, ((), ()))
    i = bisect_left(ds, day)
    past = recs[max(0, i - N_PAST):i]
    if len(past) < MIN_PAST:
        return -1, -1
    b = any(top and d is not None and dist is not None and d - dist >= LONGER_M for d, top, _ in past)
    c = any(top and s is True for _, top, s in past)
    return (0 if b else 1), (0 if c else 1)


def gclass(going: str | None) -> str | None:
    return "良" if going == "良" else ("稍重以上" if going in WET else None)


@dataclass
class Prep:
    region: str
    races: list = field(default_factory=list)  # 分析するレース(RaceRec)
    meta: list = field(default_factory=list)  # レースごとの dict(場・芝ダ・日・月・半分・馬場・時計差・上がり差)
    groups: list = field(default_factory=list)  # レースごと・馬ごとの (a, b, c) の群
    skip: Counter = field(default_factory=Counter)
    pool_info: dict = field(default_factory=dict)


def prepare(region: str, pool: list, races: list, base: dict, bw: dict) -> Prep:
    """時計差・上がり差・遅い 1/3・3 つの切り口の群を作る(着順は判定の入力として使うだけで、ここでは集計しない)。"""
    P = Prep(region)
    wt, ag, why = {}, {}, {}
    for r in pool:
        wt[r.race_id], ag[r.race_id], w_t, w_a = race_times(r)
        why[r.race_id] = (w_t, w_a)
    med_t, med_a, slow, ncourse = course_stats(pool, wt, ag)
    hist = history(pool, slow)
    P.pool_info = {"races": len(pool), "with_win_time": sum(1 for v in wt.values() if v is not None),
                   "slow_decided": len(slow), "courses": len(ncourse),
                   "courses_under_min": sum(1 for v in ncourse.values() if v < MIN_COURSE_SLOW),
                   "races_in_courses_under_min": sum(v for v in ncourse.values() if v < MIN_COURSE_SLOW)}
    if region == "nar":
        P.pool_info["盛岡の芝(数だけ)"] = sum(1 for r in pool if r.track == "35" and r.surface == "芝")
    seen = set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        if sorted(x.number for x in r.runners) != b["numbers"]:
            P.skip["出走馬が base と違う"] += 1
            continue
        c = (r.track, r.surface, r.distance)
        t, a = wt[r.race_id], ag[r.race_id]
        w_t, w_a = why[r.race_id]
        if w_t:
            P.skip[f"時計差なし: {w_t}"] += 1
        if w_a:
            P.skip[f"上がり差なし: {w_a}"] += 1
        going = (r.condition or "").strip() or None
        n = len(r.runners)
        P.races.append(r)
        P.meta.append({"race_id": r.race_id, "venue": b["venue"], "surface": b["surface"], "distance": b["distance"],
                       "date": b["date"], "month": int(b["date"][5:7]), "half": 0 if b["date"] <= HALF_END[region] else 1,
                       "going": going, "gclass": gclass(going), "n": n,
                       "tdiff": None if t is None else (t - med_t[c]) / (r.distance / 1000),
                       "adiff": None if a is None else a - med_a[c]})
        ws = []
        for x in r.runners:
            w, wy = body_weight(bw.get((r.race_id, x.number)))
            if wy:
                P.skip[f"(a) {wy}の馬"] += 1
            ws.append(w)
        ga = weight_groups(ws, n)
        if ga is None:
            P.skip["(a) 馬体重のある馬が 7 割未満のレース"] += 1
            ga = [-1] * n
        gs = []
        for x, g in zip(r.runners, ga):
            fb, fc = past_flags(hist, x.horse_id, r.date, r.distance)
            if fb < 0:
                P.skip["(b)(c) 過去走が 2 走未満の馬"] += 1
            gs.append((g, fb, fc))
        P.groups.append(gs)
    P.skip["base にあり load_races に無い"] = len(set(base) - seen)
    return P


# ---- counts(件数だけ) -------------------------------------------------------------------------
def count_table(P: Prep, scope: str = "4") -> dict:
    """counts と run で同じ件数の表(着順・時計・上がり・オッズの集計は入れない。時計は「あるか」の数だけ)。"""
    t: dict = {"races": len(P.meta), "scopes": {}, "venue_surface": {}}
    for name, venue, surf, _ in scopes(P.region, scope):
        idx = [i for i, m in enumerate(P.meta) if in_scope(m, venue, surf)]
        rec = {"races": len(idx),
               "going": dict(sorted(Counter(P.meta[i]["going"] or "不明" for i in idx).items())),
               "month": dict(sorted(Counter(f"{P.meta[i]['month']:02d}" for i in idx).items())),
               "half": {h: sum(1 for i in idx if P.meta[i]["half"] == k) for k, h in enumerate(("前半", "後半"))},
               "with_win_time": sum(1 for i in idx if P.meta[i]["tdiff"] is not None),
               "with_agari": sum(1 for i in idx if P.meta[i]["adiff"] is not None)}
        heads = {}
        for ai, a in enumerate(ANGLES):
            c = {g: Counter() for g in ("当たる", "相手", "入れない")}
            for i in idx:
                gk = P.meta[i]["gclass"] or "不明"
                for gs in P.groups[i]:
                    c["当たる" if gs[ai] == 0 else ("相手" if gs[ai] == 1 else "入れない")][gk] += 1
            heads[a] = {g: dict(sorted(v.items())) for g, v in c.items()}
        rec["heads"] = heads
        t["scopes"][name] = rec
    vs: dict = defaultdict(Counter)
    for m in P.meta:
        k = f"{m['venue']}|{m['surface']}"
        vs[k]["races"] += 1
        vs[k][f"勝ち時計あり {m['gclass'] or '不明'}"] += int(m["tdiff"] is not None)
        vs[k]["上がりあり"] += int(m["adiff"] is not None)
    t["venue_surface"] = {k: dict(sorted(v.items())) for k, v in sorted(vs.items())}
    return t


def course_counts(P: Prep, scope: str = "4") -> dict:
    """4 場(全場版は全場)の コース(距離)ごとのレース数。"""
    c: dict = defaultdict(Counter)
    for m in P.meta:
        if m["venue"] in SCOPE_VENUES[scope][P.region]:
            c[f"{m['venue']}|{m['surface']}"][str(m["distance"])] += 1
    return {k: dict(sorted(v.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0)) for k, v in sorted(c.items())}


def count_record(D: dict, P: Prep, scope: str) -> dict:
    """counts の 1 地域ぶん(commit・made_at の後ろに足す物)。件数・窓・除いた数だけ。"""
    return {"source": D["source"], "window": D["window"], "base_races": len(D["base"]), "skip_base": D["skip_base"],
            "pool": P.pool_info, "skip": dict(sorted(P.skip.items())),
            "going_values": dict(sorted(Counter(m["going"] or "(空)" for m in P.meta).items())),
            "courses": course_counts(P, scope), "table": count_table(P, scope)}


def same_as_4(region: str, D: dict, P: Prep) -> dict:
    """全場版の counts で、同じ読み込みから 4 場の版の件数を作り直し、コミット済みの tough_counts.json と突き合わせる
    (読むだけ。4 場の出力には書かない)。キーごとに同じなら True。"""
    if not COUNTS.exists():
        return {"checked": False, "why": f"{COUNTS.name} が無い"}
    old = json.loads(COUNTS.read_text(encoding="utf-8")).get(region, {})
    if "table" not in old:
        return {"checked": False, "why": f"{COUNTS.name} に {region} の counts が無い"}
    new = roundtrip(count_record(D, P, "4"))
    keys = {k: v == old.get(k) for k, v in new.items()}
    return {"checked": True, "all_same": all(keys.values()), "keys": keys}


def run_counts(regions: list[str], scope: str = "4") -> dict:
    counts_p = PATHS[scope][1]
    if scope == "all":
        ALL_DIR.mkdir(parents=True, exist_ok=True)
    out = json.loads(counts_p.read_text(encoding="utf-8")) if counts_p.exists() else {}
    out.update({"periods": cf.PERIOD, "half_end": HALF_END})
    for region in regions:
        rec: dict = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds")}
        try:
            D = load_region(region)
        except GuardStop as e:
            rec["stopped"] = str(e)
            out[region] = rec
            counts_p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{region}: 守りで止めた -- {e}")
            continue
        P = prepare(region, D["pool"], D["races"], D["base"], D["bw"])
        rec.update(count_record(D, P, scope))
        if scope == "all":
            rec["same_as_4"] = same_as_4(region, D, P)
        out[region] = rec
        counts_p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        (print_counts if scope == "4" else print_counts_all)(region, rec)
        del D, P
    return out


def print_counts(region: str, rec: dict) -> None:
    t = rec["table"]
    print(f"{region}: 分析するレース {t['races']}(base {rec['base_races']}・過去走のもと {rec['pool']['races']})")
    for name, s in t["scopes"].items():
        print(f"  [{name}] レース {s['races']} 前半/後半 {s['half']} 勝ち時計あり {s['with_win_time']} 上がりあり {s['with_agari']}")
        print(f"    馬場 {s['going']}")
        for a in ANGLES:
            h = s["heads"][a]
            print(f"    ({a}) 当たる {h['当たる']} 相手 {h['相手']}")
    print(f"  除いた数 {rec['skip']}")
    print(f"  base の除外 {rec['skip_base']}")
    print(f"  過去走のもと {rec['pool']}")


def print_counts_all(region: str, rec: dict) -> None:
    """全場版の counts の表示(範囲ごとに 1 行。件数だけ)。細い所 = 切り口 × 群 × 良/稍重以上 の頭数の一番小さい升。"""
    t = rec["table"]
    print(f"{region}: 分析するレース {t['races']}(base {rec['base_races']}・過去走のもと {rec['pool']['races']})・範囲 {len(t['scopes'])}")
    for name, s in t["scopes"].items():
        g = s["going"]
        thin = min((s["heads"][a][grp].get(gc, 0), f"({a}){grp}・{gc}") for a in ANGLES for grp in GROUPS for gc in ("良", "稍重以上"))
        print(f"  [{name}] レース {s['races']} 前半/後半 {s['half']['前半']}/{s['half']['後半']} 良 {g.get('良', 0)} "
              f"稍重以上 {sum(g.get(k, 0) for k in WET)} 不明 {g.get('不明', 0)} 勝ち時計あり {s['with_win_time']} "
              f"上がりあり {s['with_agari']} 細い所 {thin[1]} {thin[0]} 頭")
    empty = [n for n, s in t["scopes"].items() if 0 in s["half"].values()]
    print(f"  前半か後半が 0 レースの範囲: {empty or 'なし'}")
    print(f"  4 場の版の counts との突き合わせ {rec['same_as_4']}")
    print(f"  除いた数 {rec['skip']}")
    print(f"  base の除外 {rec['skip_base']}")
    print(f"  過去走のもと {rec['pool']}")


# ---- run(1 回だけ) ------------------------------------------------------------------------------
def tough_sides(P: Prep) -> dict:
    """場 × 芝ダ → 良・稍重以上 の時計差の平均とレース数、かかる側(大きい方。窓の全体で 1 回)。"""
    acc: dict = defaultdict(lambda: {"良": [], "稍重以上": []})
    for m in P.meta:
        d = acc[f"{m['venue']}|{m['surface']}"]
        if m["tdiff"] is not None and m["gclass"] is not None:
            d[m["gclass"]].append(m["tdiff"])
    out = {}
    for k, d in acc.items():
        rec = {g: {"races": len(x), "tdiff": float(np.mean(x)) if x else None} for g, x in d.items()}
        a, b = rec["良"]["tdiff"], rec["稍重以上"]["tdiff"]
        rec["side"] = None if a is None or b is None or a == b else ("良" if a > b else "稍重以上")
        out[k] = rec
    return out


def side_table(sides: dict) -> dict:
    order = {v: i for i, (_, v) in enumerate(ALL_VENUES)}
    keys = sorted(sides, key=lambda k: (order.get(k.split("|")[0], 99), SURFS.index(k.split("|")[1])))
    return {k: {**{g: {"races": sides[k][g]["races"], "tdiff": rnd(sides[k][g]["tdiff"])} for g in ("良", "稍重以上")},
                "side": sides[k]["side"]} for k in keys}


def side_of(m: dict, sides: dict) -> int:
    """0 = かかる馬場、1 = かからない馬場、2 = 決まらない(馬場が不明・その場 × 芝ダ の側が決まらない)。"""
    s = sides.get(f"{m['venue']}|{m['surface']}", {}).get("side")
    if s is None or m["gclass"] is None:
        return 2
    return 0 if m["gclass"] == s else 1


def _cell(ms: list) -> dict:
    t = [m["tdiff"] for m in ms if m["tdiff"] is not None]
    a = [m["adiff"] for m in ms if m["adiff"] is not None]
    return {"races": len(ms), "n_time": len(t), "tdiff": rnd(np.mean(t)) if t else None,
            "n_agari": len(a), "adiff": rnd(np.mean(a)) if a else None}


def karte(P: Prep, scope: str = "4") -> dict:
    """4 場(全場版は全場)と基準の 場 × 芝ダ ごとの、馬場状態別・月別の時計差・上がり差の平均とレース数(時計の事実。市場とは比べない)。"""
    units = [(f"{v}|{s}", v, s) for v in SCOPE_VENUES[scope][P.region] for s in SURFS] + [(f"全場|{s}", None, s) for s in SURFS]
    out = {}
    for key, v, s in units:
        ms = [m for m in P.meta if in_scope(m, v, s)]
        if not ms:
            continue
        out[key] = {"all": _cell(ms),
                    "going": {g: _cell([m for m in ms if (m["going"] if m["going"] in GOINGS else "不明") == g])
                              for g in GOINGS + ("不明",)},
                    "month": {f"{k:02d}": _cell([m for m in ms if m["month"] == k]) for k in range(1, 13)}}
    return out


def arrays(P: Prep, sides: dict) -> dict:
    """場 → (開催日の並び, X [開催日, 芝ダ 2, 切り口 3, 群 2, 側 3, VALS 4])。"""
    by_v: dict = defaultdict(list)
    for i, m in enumerate(P.meta):
        by_v[m["venue"]].append(i)
    out = {}
    for v, idx in by_v.items():
        dates = sorted({P.meta[i]["date"] for i in idx})
        di = {d: k for k, d in enumerate(dates)}
        X = np.zeros((len(dates), len(SURFS), len(ANGLES), len(GROUPS), len(SIDES), len(VALS)))
        for i in idx:
            m, r = P.meta[i], P.races[i]
            b, s, sd = di[m["date"]], SURFS.index(m["surface"]), side_of(m, sides)
            for x, gs in zip(r.runners, P.groups[i]):
                vals = np.array([1.0, float(x.top3) - x.exp3, float(x.win) - x.expw, float(x.top3)])
                for ai, g in enumerate(gs):
                    if g >= 0:
                        X[b, s, ai, g, sd] += vals
        out[v] = (dates, X)
    return out


def seed_of(region: str, venue: str) -> int:
    return SEED + ALL_VENUES.index((region, venue)) + 1


def boot(X: np.ndarray, seed: int) -> np.ndarray:
    """開催日のブロックを 2,000 回引き直した和 [N_BOOT, ...]。"""
    nb = X.shape[0]
    rng = np.random.default_rng(seed)
    W = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=N_BOOT).astype(float)
    return (W @ X.reshape(nb, -1)).reshape((N_BOOT,) + X.shape[1:])


def quants(S: np.ndarray, vi: int) -> dict:
    """S [..., 切り口 3, 群 2, 側 3, VALS] → 差(当たる − 相手 の平均)[..., 切り口 3]: かかる・かからない・主・副。"""
    cnt, val = S[..., 0], S[..., vi]
    with np.errstate(divide="ignore", invalid="ignore"):
        mean = val / cnt
        allm = val.sum(axis=-1) / cnt.sum(axis=-1)
    d = mean[..., 0, :] - mean[..., 1, :]
    return {"tough": d[..., 0], "non": d[..., 1], "main": d[..., 0] - d[..., 1], "sub": allm[..., 0] - allm[..., 1]}


def scope_sums(region: str, arrs: dict, boots: dict, venue: str | None, surf: str | None):
    """範囲の和: 点 [切り口, 群, 側, VALS]、前半・後半 [2, ...]、引き直し [N_BOOT, ...](全場 = 場ごとの引き直しの和)。"""
    shape = (len(ANGLES), len(GROUPS), len(SIDES), len(VALS))
    pt, hv, bt = np.zeros(shape), np.zeros((2,) + shape), np.zeros((N_BOOT,) + shape)
    for v in ([venue] if venue else list(arrs)):
        if v not in arrs:
            continue
        dates, X = arrs[v]
        B = boots[v]
        Xs = X.sum(axis=1) if surf is None else X[:, SURFS.index(surf)]
        Bs = B.sum(axis=1) if surf is None else B[:, SURFS.index(surf)]
        h = np.array([0 if d <= HALF_END[region] else 1 for d in dates])
        pt += Xs.sum(axis=0)
        for k in (0, 1):
            hv[k] += Xs[h == k].sum(axis=0)
        bt += Bs
    return pt, hv, bt


def interval(est, bt: np.ndarray, halves: list, kind: str, strict_half: bool = False) -> dict:
    """点の推定・95% 区間(pt)・前半/後半・言葉・残るか。点が出なければ shown = False(n に数えない)。
    strict_half(全場版)のとき、前半か後半の点が出なければ「残る」を判定しない(remains = None、md は「計算できない」)。"""
    ok = np.isfinite(bt)
    if not np.isfinite(est) or not ok.any():
        return {"shown": False, "est": ptv(est)}
    lo, hi = (float(v) for v in np.percentile(bt[ok], [2.5, 97.5]))
    h = [ptv(x) for x in halves]
    word = WORDS[kind][0] if lo > 0 else (WORDS[kind][1] if hi < 0 else "差を確認できない")
    same = None not in h and h[0] != 0 and np.sign(h[0]) == np.sign(h[1]) == np.sign(est)
    remains = None if strict_half and None in h else bool((lo > 0 or hi < 0) and same)
    return {"shown": True, "est": ptv(est), "lo": ptv(lo), "hi": ptv(hi), "half": h, "word": word,
            "remains": remains, "boot_nan": int((~ok).sum())}


def summarize(region: str, P: Prep, arrs: dict, boots: dict, sides: dict, scope: str = "4") -> dict:
    out, keep = {}, {}
    sh = scope == "all"  # 全場版: 前半か後半の点が出ない区間は「残る」を判定しない
    side_idx = [side_of(m, sides) for m in P.meta]
    for name, venue, surf, _ in scopes(region, scope):
        pt, hv, bt = scope_sums(region, arrs, boots, venue, surf)
        q, qh, qb, qw = quants(pt, 1), [quants(hv[k], 1) for k in (0, 1)], quants(bt, 1), quants(pt, 2)
        keep[name] = (q, qh, qb)
        races = Counter(SIDES[side_idx[i]] for i, m in enumerate(P.meta) if in_scope(m, venue, surf))
        rec: dict = {"races": {s: races.get(s, 0) for s in SIDES}}
        for ai, a in enumerate(ANGLES):
            cnt, top3 = pt[ai, :, :, 0], pt[ai, :, :, 3]
            with np.errstate(divide="ignore", invalid="ignore"):
                rate = top3 / cnt
            rec[a] = {"heads": {g: {s: int(cnt[gi, si]) for si, s in enumerate(SIDES)} for gi, g in enumerate(GROUPS)},
                      "top3_rate": {g: {s: ptv(rate[gi, si]) for si, s in enumerate(SIDES[:2])} for gi, g in enumerate(GROUPS)},
                      "tough": ptv(q["tough"][ai]), "non": ptv(q["non"][ai]),
                      "main": interval(q["main"][ai], qb["main"][:, ai], [x["main"][ai] for x in qh], "main", sh),
                      "sub": interval(q["sub"][ai], qb["sub"][:, ai], [x["sub"][ai] for x in qh], "sub", sh),
                      "win": {"main": ptv(qw["main"][ai]), "sub": ptv(qw["sub"][ai])}}
        out[name] = rec
    for name, _, _, ref in scopes(region, scope):
        if ref is None:
            continue
        (q, qh, qb), (rq, rqh, rqb) = keep[name], keep[ref]
        for ai, a in enumerate(ANGLES):
            out[name][a]["vs_base"] = interval(q["main"][ai] - rq["main"][ai], qb["main"][:, ai] - rqb["main"][:, ai],
                                               [qh[k]["main"][ai] - rqh[k]["main"][ai] for k in (0, 1)], "vs", sh)
    return out


def n_tried(scopes_res: dict) -> int:
    """出した区間の数(主・副・場 − 基準)。"""
    return sum(1 for sc in scopes_res.values() for rec in sc.values() for a in ANGLES
               for k in ("main", "sub", "vs_base") if rec[a].get(k, {}).get("shown"))


def _label(p: Path) -> str:
    """出力の名前(既定は tough.json など、全場版は all/tough.json など)。"""
    return p.relative_to(HERE).as_posix()


def run(scope: str = "4") -> dict:
    out_p, counts_p, report_p = PATHS[scope]
    opt = "" if scope == "4" else f" --scope {scope}"
    if out_p.exists():
        raise SystemExit(f"{_label(out_p)} があるので止める(1 回だけ)")
    if not counts_p.exists():
        raise SystemExit(f"{_label(counts_p)} が無い(先に counts{opt})")
    cnt = json.loads(counts_p.read_text(encoding="utf-8"))
    for region in REGIONS:
        if "table" not in cnt.get(region, {}):
            raise SystemExit(f"{region}: counts がそろっていない(counts --region {region}{opt} を先に)")
    why = jra_guard()
    if why:
        raise SystemExit(f"中央の守りで止める: {why}")
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "periods": cf.PERIOD,
                          "half_end": HALF_END, "venues": SCOPE_VENUES[scope], "n_boot": N_BOOT, "seed": SEED,
                          "rules": {"n_past": N_PAST, "min_past": MIN_PAST, "longer_m": LONGER_M, "min_bw_share": MIN_BW_SHARE,
                                    "bw_range": BW_RANGE, "time_per_km_range": TPK_RANGE, "f3_range": F3_RANGE,
                                    "min_course_slow": MIN_COURSE_SLOW}},
                 "tough_side": {}, "karte": {}, "scopes": {}}
    for region in REGIONS:
        try:
            D = load_region(region)
        except GuardStop as e:
            raise SystemExit(f"中央の守りで止める: {e}")
        if D["window"] != cnt[region]["window"]:
            raise SystemExit(f"{region}: counts と窓が合わない(counts を作り直してから)")
        P = prepare(region, D["pool"], D["races"], D["base"], D["bw"])
        if P.skip["出走馬が base と違う"] or P.skip["base にあり load_races に無い"]:
            raise SystemExit(f"{region}: load_races と base の食い違い {dict(P.skip)}")
        if roundtrip(count_table(P, scope)) != cnt[region]["table"]:
            raise SystemExit(f"{region}: counts と件数が合わない(counts を作り直してから)")
        mk = add_market(region, D["races"])
        sides = tough_sides(P)
        arrs = arrays(P, sides)
        boots = {v: boot(X, seed_of(region, v)) for v, (_, X) in arrs.items()}
        res["tough_side"][region] = side_table(sides)
        res["karte"][region] = karte(P, scope)
        res["scopes"][region] = summarize(region, P, arrs, boots, sides, scope)
        res["meta"][region] = {"source": D["source"], "window": D["window"], "market": mk, "skip_base": D["skip_base"],
                               "skip": dict(sorted(P.skip.items())), "pool": P.pool_info, "analysis_races": len(P.meta)}
        del D, P, arrs, boots
    res["meta"]["n_tried"] = n_tried(res["scopes"])
    text, md = json.dumps(res, ensure_ascii=False, indent=1, default=_json_default), report(res, scope)  # 両方作れてから書く(1 回だけの守り)
    out_p.write_text(text, encoding="utf-8")
    report_p.write_text(md, encoding="utf-8")
    print(f"{_label(out_p)} sha256", hashlib.sha256(out_p.read_bytes()).hexdigest()[:12], "n_tried", res["meta"]["n_tried"])
    return res


# ---- 報告の表 -----------------------------------------------------------------------------------
def rname(region: str) -> str:
    return "中央" if region == "jra" else "地方"


def fnum(x, k: int = 3) -> str:
    return "—" if x is None else f"{x:+.{k}f}"


def fmt_iv(x: dict) -> str:
    if not x.get("shown"):
        return "計算できない"
    return f"{x['est']:+.2f} [{x['lo']:+.2f}, {x['hi']:+.2f}] {x['word']}"


def fmt_half(x: dict) -> str:
    if not x.get("shown"):
        return "—"
    return " / ".join("—" if v is None else f"{v:+.2f}" for v in x["half"])


def fmt_remain(x: dict, n: int) -> str:
    if x.get("shown") and x["remains"] is None:
        return "計算できない"  # 全場版: 前半か後半の点が出ないので「残る」を判定しない
    return f"残る({n} 本の中の 1 本)" if x.get("shown") and x["remains"] else ""


def report(res: dict, scope: str = "4") -> str:
    n = res["meta"]["n_tried"]
    regions = [r for r in REGIONS if r in res["scopes"]]
    L = [f"# 場のカルテ: タフさ(phase299 1 段目、記述{'' if scope == '4' else '・全場版'})", "",
         f"中央 {cf.PERIOD['jra'][0]}〜{cf.PERIOD['jra'][1]}・地方 {cf.PERIOD['nar'][0]}〜{cf.PERIOD['nar'][1]}。"
         f"同じ窓で見た {n} 本の区間の中の数字(記述)。", "",
         "- 時計差 = 勝ち時計 − 同じコース(場 × 芝ダ × 距離)の窓の中央値(1000m あたりの秒、正 = 遅い)。"
         "上がり差 = 3着内の上がり 3F の平均 − コースの中央値(秒)。",
         "- かかる馬場 = 場 × 芝ダ ごとに、良 と 稍重以上 のうち時計差の平均が大きい方(先に決めた規則)。",
         "- 差 = 切り口に当たる馬 − 相手 の(3着内 − 市場の見込み)の平均(pt)。"
         "主 = かかる馬場での差 − かからない馬場での差(正 = タフなときだけ余計に来る)。副 = 馬場を分けない差。",
         "- 切り口: 重い馬 = 当日の馬体重が重い 1/3(相手は軽い 1/3)/長い距離の好走歴 = 過去 5 走に今回より 200m 以上長い距離で 3着内/"
         "時計のかかったレースの好走歴 = 過去 5 走にコースの遅い 1/3 のレースで 3着内(この 2 つの相手は過去走 2 走以上でそれが無い馬)。",
         "- [ ] は開催日(場 × 日)で振った 95% 区間。前半 / 後半 = 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06。"
         "残る = 区間が 0 をまたがず、前半・後半が全体と同じ符号。", ""]
    if scope == "all":
        L[-1:-1] = ["- 全場版: 中央 10 場・地方 14 場(帯広は入れない)。決めは 4 場の版と同じで、4 場と基準の数字も同じ。"
                    "前半か後半に 0 レースの範囲(京都など)は「残る」を判定しない(計算できない)。"
                    "かかる側の決まらない 場 × 芝ダ は、主と 場 − 基準 が「計算できない」。"]
    if "nar" in res["meta"]:
        L += [f"盛岡の芝は {res['meta']['nar']['pool'].get('盛岡の芝(数だけ)')} レース(数だけ。地方の芝は分析に入れない)。", ""]
    L += ["## 時計のかかる馬場(場 × 芝ダ、窓の全体で 1 回)", "",
          "| 地域 | 場 | 芝ダ | 良 の時計差(レース) | 稍重以上 の時計差(レース) | かかる側 |", "|---|---|---|---|---|---|"]
    for region in regions:
        for k, s in res["tough_side"][region].items():
            v, surf = k.split("|")
            L.append(f"| {rname(region)} | {v} | {surf} | {fnum(s['良']['tdiff'])}({s['良']['races']}) | "
                     f"{fnum(s['稍重以上']['tdiff'])}({s['稍重以上']['races']}) | {s['side'] or '決まらない'} |")
    L += ["", "## カルテ(時計の事実。市場とは比べない)", "",
          "時計差は秒/1000m、上がり差は秒。( ) は時計(上がり)のあるレース数。", ""]
    for region in regions:
        for key, u in res["karte"][region].items():
            v, surf = key.split("|")
            L += [f"### {rname(region)} {v} {surf}", "", "| 区分 | レース | 時計差 | 上がり差 |", "|---|---|---|---|"]
            rows = [("全体", u["all"])] + [(g, c) for g, c in u["going"].items()] + [(f"{int(k)}月", c) for k, c in u["month"].items()]
            for lab, c in rows:
                if c["races"]:
                    L.append(f"| {lab} | {c['races']} | {fnum(c['tdiff'])}({c['n_time']}) | {fnum(c['adiff'])}({c['n_agari']}) |")
            L.append("")
    L += ["## 切り口の主(かかる馬場での差 − かからない馬場での差、pt)", "",
          "| 範囲 | 切り口 | かかる馬場の差 | かからない馬場の差 | 主 [95%] | 前半 / 後半 | 残る | 場 − 基準 [95%] | "
          "頭数 当たる/相手(かかる・かからない) |", "|---|---|---|---|---|---|---|---|---|"]
    for region in regions:
        for name, sc in res["scopes"][region].items():
            for a in ANGLES:
                x, hd = sc[a], sc[a]["heads"]
                heads = (f"{hd['当たる']['かかる']}/{hd['相手']['かかる']}・"
                         f"{hd['当たる']['かからない']}/{hd['相手']['かからない']}")
                vs = (f"{fmt_iv(x['vs_base'])}(前半/後半 {fmt_half(x['vs_base'])})" if "vs_base" in x else "(基準)")
                L.append(f"| {rname(region)} {name.replace('|', ' ')} | {ANGLE_NAME[a]} | {fnum(x['tough'], 2)} | {fnum(x['non'], 2)} | "
                         f"{fmt_iv(x['main'])} | {fmt_half(x['main'])} | {fmt_remain(x['main'], n)} | {vs} | {heads} |")
    L += ["", "## 副(馬場を分けない差、pt)と勝ちの版", "",
          "| 範囲 | 切り口 | 副 [95%] | 前半 / 後半 | 残る | 勝ち − 市場の見込み(主・副、点だけ) |", "|---|---|---|---|---|---|"]
    for region in regions:
        for name, sc in res["scopes"][region].items():
            for a in ANGLES:
                x = sc[a]
                L.append(f"| {rname(region)} {name.replace('|', ' ')} | {ANGLE_NAME[a]} | {fmt_iv(x['sub'])} | {fmt_half(x['sub'])} | "
                         f"{fmt_remain(x['sub'], n)} | {fnum(x['win']['main'], 2)}・{fnum(x['win']['sub'], 2)} |")
    L += ["", "## 範囲のレース数(かかる / かからない / 決まらない)", "", "| 範囲 | かかる | かからない | 決まらない |", "|---|---|---|---|"]
    for region in regions:
        for name, sc in res["scopes"][region].items():
            r = sc["races"]
            L.append(f"| {rname(region)} {name.replace('|', ' ')} | {r['かかる']} | {r['かからない']} | {r['決まらない']} |")
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) ---------------------------------------------------------------------
def _runner(hid: str, num: int, fin: int | None, time: float | None, f3: float | None):
    return ha.Runner(hid, num, fin, time, f3, None, 10.0, exp3=0.25, expw=1 / 12)


def _base(venue: str, day: str, surf: str, dist: int, n: int) -> dict:
    return {"venue": venue, "date": day, "surface": surf, "distance": dist, "level": "1勝", "n": n, "numbers": list(range(1, n + 1))}


FAKE = {"jra": ((("東京", "05"), ("中山", "06")), SURFS, _date(2021, 1, 2), 30),
        "nar": ((("盛岡", "35"), ("水沢", "36")), ("ダート",), _date(2023, 10, 2), 20)}


def _fake_window(plant: bool, region: str = "jra", spec: tuple | None = None, dry: bool = False) -> tuple[list, dict, dict]:
    """作り物の窓: 中央は 東京・中山 × 芝・ダート(30 日おき)、地方は 盛岡・水沢 × ダート(20 日おき、園田は空)。
    40 開催日、1 日に 芝ダ ごとに 10 レース、12 頭(体重 440〜506kg)。
    全場版の selftest 用に、spec = (場の (名前, 番号) の並び, 芝ダ, 始めの日, 日の間隔) で FAKE を差し替え、dry = 良だけ。

    芝は 稍重以上、ダートは 良 の方が 1000m あたり 1 秒遅い。3着内の組: P0 = 重 1・中 1・軽 1、P+ = 重 2・軽 1、P- = 重 1・軽 2。
    1 日 10 レースの並べ方: A = P+ 4・P0 6(重 − 軽 = +10pt)、B = P0 10(0)、C = P+ 2・P0 8(+5pt)、D = P- 2・P0 8(-5pt)。
    かからない側は C・C・D・D の順(0)。かかる側は 植える版で A・B を交互(+5pt)、植えない版で C・D を交互(0)。
    exp3 は全頭 0.25 なので、主はちょうど +5.00pt / 0.00pt。かかる側と周期をずらすので、1 日の中の
    (かかる側の差 − かからない側の差)が日ごとに違い、芝とダートを足した範囲でも区間に幅が出る。
    """
    races, base, bw = [], {}, {}
    wet = ("稍重", "重", "不良")
    pick = {"A": lambda q: "+" if q < 4 else "0", "B": lambda q: "0", "C": lambda q: "+" if q < 2 else "0",
            "D": lambda q: "-" if q < 2 else "0"}
    venues, surfs, start, step = spec or FAKE[region]
    for v, tc in venues:
        k_t, k_n = Counter(), Counter()
        for d in range(40):
            day = (start + timedelta(days=step * d)).isoformat()
            going = "良" if dry or d % 2 == 0 else wet[(d // 2) % 3]
            for s in surfs:
                si = SURFS.index(s)
                tough = (going != "良") if s == "芝" else (going == "良")
                if tough:
                    pat = ("AB" if plant else "CD")[k_t[s] % 2]
                    k_t[s] += 1
                else:
                    pat = "CCDD"[k_n[s] % 4]
                    k_n[s] += 1
                for rno in range(10):
                    kind = pick[pat](rno)
                    j = (d + rno) % 4
                    heavy, mid, light = ([base_k + (j + q) % 4 for q in range(4)] for base_k in (8, 4, 0))
                    top = {"0": [heavy[0], mid[0], light[0]], "+": [heavy[0], heavy[1], light[0]],
                           "-": [heavy[0], light[0], light[1]]}[kind]
                    order = top + [k for k in range(12) if k not in top]
                    dist = 1400 if (rno + d) % 2 == 0 else 1800
                    per_km = (60.0 if s == "芝" else 61.0) + (1.0 if tough else 0.0) + 0.05 * (rno % 5 - 2)
                    f3b = (34.0 if s == "芝" else 36.5) + (1.0 if going != "良" else 0.0)
                    rid = f"{tc}{d:03d}{si}{rno:02d}"
                    rs = []
                    for pos, k in enumerate(order, start=1):
                        rs.append(_runner(f"{tc}{s}{rno}-{k}", k + 1, pos, round(per_km * dist / 1000 + 0.1 * (pos - 1), 1),
                                          f3b + 0.1 * pos))
                        bw[(rid, k + 1)] = 440 + 6 * k
                    rs.sort(key=lambda x: x.number)
                    races.append(ha.RaceRec(rid, day, tc, s, dist, going, rs))
                    base[rid] = _base(v, day, s, dist, 12)
    races.sort(key=lambda r: (r.date, r.race_id))
    return races, base, bw


def _fake_all() -> tuple[list, dict, dict]:
    """全場版の作り物(中央): 東京・中山 = 4 場の版と同じ、京都 = 2023-01-07 から 17 日おき(前半 0 レース)、
    札幌 = 良だけ(稍重以上 0 レース、かかる側が決まらない)。ほかの 6 場は空。どれも植えた版。"""
    parts = [_fake_window(True, "jra"),
             _fake_window(True, "jra", spec=((("京都", "08"),), SURFS, _date(2023, 1, 7), 17)),
             _fake_window(True, "jra", spec=((("札幌", "01"),), SURFS, _date(2021, 1, 9), 30), dry=True)]
    races, base, bw = [], {}, {}
    for r, b, w in parts:
        races += r
        base.update(b)
        bw.update(w)
    races.sort(key=lambda r: (r.date, r.race_id))
    return races, base, bw


def selftest() -> None:
    """DB を使わない作り物で、部品と流れ(prepare → かかる側 → 群の和 → 引き直し → 主)を確かめる。結果は標準出力だけ。"""
    oks: list[bool] = []

    def check(name: str, cond, detail: str = "") -> None:
        oks.append(bool(cond))
        print(f"{'通る  ' if cond else '落ちる'} {name}" + (f"  ({detail})" if detail else ""))

    # 1. 時計差・上がり差: 東京 芝 1200 の 3 レース(勝ち時計 70.0・71.2・72.4、上がりの平均 35・36・37)+ 勝ち時計の無い 1 レース
    races, base = [], {}
    for i, (t, f) in enumerate(((70.0, 35.0), (71.2, 36.0), (72.4, 37.0), (None, 36.0))):
        rid, day = f"T{i}", f"2021-01-0{i + 1}"
        rs = [_runner(f"t{i}-{k}", k + 1, k + 1, None if t is None else t + 0.1 * k, f + (k - 1) if k < 3 else 40.0)
              for k in range(5)]
        races.append(ha.RaceRec(rid, day, "05", "芝", 1200, "良", rs))
        base[rid] = _base("東京", day, "芝", 1200, 5)
    P = prepare("jra", races, races, base, {})
    td, ad = [m["tdiff"] for m in P.meta], [m["adiff"] for m in P.meta]
    check("時計差 = (勝ち時計 - コースの中央値) / km", td[3] is None and np.allclose(td[:3], [-1.0, 0.0, 1.0]), f"{td}")
    check("上がり差 = 3着内の上がりの平均 - コースの中央値", np.allclose(ad, [-1.0, 0.0, 1.0, 0.0]), f"{ad}")
    check("勝ち時計の無いレースを数えて外す", P.skip["時計差なし: 勝ち時計なし"] == 1, f"{dict(P.skip)}")

    # 2. 遅い 1/3(12 レースのコースで遅い 4 つ、5 レースのコースは決めない)
    pool = [ha.RaceRec(f"S{i}", f"2021-02-{i + 1:02d}", "06", "ダート", 1800, "良", [_runner(f"s{i}", 1, 1, 110.0 + i, 37.0)])
            for i in range(12)]
    pool += [ha.RaceRec(f"U{i}", f"2021-02-{i + 1:02d}", "06", "ダート", 1200, "良", [_runner(f"u{i}", 1, 1, 72.0 + i, 37.0)])
             for i in range(5)]
    _, _, slow, _ = course_stats(pool, {r.race_id: race_times(r)[0] for r in pool}, {})
    check("遅い 1/3 = 平均順位 > 2m/3", [slow[f"S{i}"] for i in range(12)] == [False] * 8 + [True] * 4)
    check(f"レースが {MIN_COURSE_SLOW} 未満のコースは遅い 1/3 を決めない", all(f"U{i}" not in slow for i in range(5)))

    # 3. (a) 体重の群
    g = weight_groups([500, 480, 480, 460, None, 440, 520], 7)
    check("(a) 重い 1/3 = 順位 > 2m/3・軽い 1/3 = 順位 <= m/3(体重なしは外す)", g == [0, -1, -1, 1, -1, 1, 0], f"{g}")
    g2 = weight_groups([450, 450, 450, 500, 500, 500], 6)
    check("(a) 同じ体重は平均の順位(重い側・軽い側で対称)", g2 == [1, 1, 1, 0, 0, 0], f"{g2}")
    check("(a) 体重のある馬が 7 割未満のレースは入れない", weight_groups([480, None, None, 500, None, 440, None], 7) is None)
    check("(a) 0 以下・範囲の外の体重は無い物とする",
          body_weight(0) == (None, "馬体重なし") and body_weight(999)[0] is None and body_weight(480)[0] == 480.0)

    # 4. (b)(c) 過去走
    def one(rid: str, day: str, dist: int, hid: str, fin: int):
        return ha.RaceRec(rid, day, "05", "ダート", dist, "良", [_runner(hid, 1, fin, None, None)])

    pr = [one("P1", "2021-01-01", 1800, "H1", 2), one("P2", "2021-02-01", 1400, "H1", 4), one("Q0", "2021-01-01", 2400, "H2", 1)]
    pr += [one(f"Q{i}", f"2021-01-0{i + 1}", 1400, "H2", 5) for i in range(1, 6)]
    hist = history(pr, {"P1": True, "P2": False, "Q0": True})
    check("(b)(c) 200m 以上長い距離・遅い 1/3 のレースで 3着内 -> 当たる", past_flags(hist, "H1", "2021-03-01", 1600) == (0, 0))
    check("(b) 長さが 200m 未満なら相手", past_flags(hist, "H1", "2021-03-01", 1700) == (1, 0))
    check("(b)(c) 同じ日の走は入れない・過去走 2 走未満はどちらにも入れない", past_flags(hist, "H1", "2021-02-01", 1400) == (-1, -1))
    check("(b)(c) 過去走は直近 5 走だけ(6 走前の勝ちは数えない)", past_flags(hist, "H2", "2021-02-01", 1400) == (1, 1))

    def flow(plant: bool, region: str):
        races, base, bw = _fake_window(plant, region)
        P = prepare(region, races, races, base, bw)
        sides = tough_sides(P)
        arrs = arrays(P, sides)
        boots = {v: boot(X, seed_of(region, v)) for v, (_, X) in arrs.items()}
        return P, sides, summarize(region, P, arrs, boots, sides)

    # 5. 作り物の中央の窓: かかる側の決め方・主の向きと大きさ・区間・場 - 基準
    keep: dict = {}
    for plant in (True, False):
        P, sides, out = flow(plant, "jra")
        tag = "植えた版" if plant else "植えない版"
        if plant:
            check("かかる側: 芝は 稍重以上・ダートは 良(時計差の平均が大きい方)",
                  all(sides[f"{v}|芝"]["side"] == "稍重以上" and sides[f"{v}|ダート"]["side"] == "良" for v in ("東京", "中山")),
                  ", ".join(f"{k}={s['side']}" for k, s in sides.items()))
            kt = karte(P)["東京|芝"]["going"]
            check("カルテ: 芝の良は時計差が負・稍重は正", kt["良"]["tdiff"] < 0 < kt["稍重"]["tdiff"],
                  f"良 {kt['良']['tdiff']} 稍重 {kt['稍重']['tdiff']}")
            tbl = count_table(P)
            check("counts の表は json を通しても同じ(run の突き合わせが効く)", roundtrip(tbl) == tbl)
        for sc in ("東京", "東京|芝", "東京|ダート", "全場"):
            m = out[sc]["a"]["main"]
            if plant:
                check(f"{tag}: {sc} の主 = +5.00pt・区間が 0 より上", m["shown"] and m["est"] == 5.0 and m["lo"] > 0 and m["hi"] > m["lo"],
                      f"{m['est']} [{m.get('lo')}, {m.get('hi')}]")
            else:
                check(f"{tag}: {sc} の主 = 0.00pt・区間が 0 をまたぐ", m["shown"] and m["est"] == 0.0 and m["lo"] < 0 < m["hi"],
                      f"{m['est']} [{m.get('lo')}, {m.get('hi')}]")
        a = out["全場"]["a"]
        if plant:
            check(f"{tag}: 全場の かかる馬場の差 +5.00・かからない 0.00・副(分けない)+2.50",
                  a["tough"] == 5.0 and a["non"] == 0.0 and a["sub"]["est"] == 2.5, f"{a['tough']} {a['non']} {a['sub']['est']}")
            check(f"{tag}: 全場の主は前半・後半とも正で「残る」", a["main"]["remains"], f"前半/後半 {a['main']['half']}")
            vb = out["東京"]["a"]["vs_base"]
            check(f"{tag}: 東京 - 全場 = 0.00・区間が 0 をまたぐ(同じ引き直し)", vb["est"] == 0.0 and vb["lo"] <= 0 <= vb["hi"],
                  f"{vb['est']} [{vb['lo']}, {vb['hi']}]")
            check(f"{tag}: 区間の数 = 範囲 6 x 切り口 3 x 2 + 場 3 x 切り口 3 = 45", n_tried({"jra": out}) == 45, f"{n_tried({'jra': out})}")
            keep["jra"] = (P, sides, out)
        else:
            check(f"{tag}: 全場の主は残らない", not a["main"]["remains"])

    # 6. 作り物の地方の窓(盛岡・水沢のダートだけ、園田は空): 地方の範囲・芝の空の配列・場 - 基準の対・空の場
    P, sides, out = flow(True, "nar")
    keep["nar"] = (P, sides, out)
    check("地方: かかる側はダートの 良", all(sides[f"{v}|ダート"]["side"] == "良" for v in ("盛岡", "水沢")),
          ", ".join(f"{k}={s['side']}" for k, s in sides.items()))
    for sc in ("盛岡", "全場"):
        m = out[sc]["a"]["main"]
        check(f"地方の植えた版: {sc} の主 = +5.00pt・区間が 0 より上", m["shown"] and m["est"] == 5.0 and m["lo"] > 0,
              f"{m['est']} [{m.get('lo')}, {m.get('hi')}]")
    vb = out["盛岡"]["a"]["vs_base"]
    check("地方: 盛岡 - 全場 = 0.00・区間が 0 をまたぐ", vb["est"] == 0.0 and vb["lo"] <= 0 <= vb["hi"], f"{vb['est']} [{vb['lo']}, {vb['hi']}]")
    check("地方: レースの無い場(園田)は「計算できない」で数えない",
          not out["園田"]["a"]["main"]["shown"] and not out["園田"]["a"]["vs_base"]["shown"])
    check("地方: 区間の数 = 範囲 3 x 切り口 3 x 2 + 場 2 x 切り口 3 = 24", n_tried({"nar": out}) == 24, f"{n_tried({'nar': out})}")

    # 7. run の書き出し: json(numpy を含む)と tough.md を両方作れる
    sc_all = {r: keep[r][2] for r in REGIONS}
    fake = {"meta": {"n_tried": n_tried(sc_all), "nar": {"pool": keep["nar"][0].pool_info},
                     "jra": {"market": {"calib_top3": np.array([0.1, 1.0])}}},
            "tough_side": {r: side_table(keep[r][1]) for r in REGIONS}, "karte": {r: karte(keep[r][0]) for r in REGIONS},
            "scopes": sc_all}
    text = json.dumps(fake, ensure_ascii=False, indent=1, default=_json_default)
    check("tough.json に書ける(numpy の配列を含む)", json.loads(text)["meta"]["jra"]["market"]["calib_top3"] == [0.1, 1.0])
    md = report(fake)
    check("tough.md の表を作れる(両地域・盛岡の芝の数・空の場)",
          "## 切り口の主" in md and "中央 東京" in md and "地方 盛岡" in md and "盛岡の芝は 0 レース" in md and "計算できない" in md,
          f"{len(md)} 文字")

    # 8. 全場版(設計 6 章): 既定の範囲が変わらない・場が多い・前半が空の場(京都)・片方の馬場が空の場(札幌)
    old_jra = [("東京", "東京", None, "全場"), ("東京|芝", "東京", "芝", "全場|芝"), ("東京|ダート", "東京", "ダート", "全場|ダート"),
               ("全場", None, None, None), ("全場|芝", None, "芝", None), ("全場|ダート", None, "ダート", None)]
    old_nar = [("盛岡", "盛岡", None, "全場"), ("水沢", "水沢", None, "全場"), ("園田", "園田", None, "全場"), ("全場", None, None, None)]
    check("既定の範囲は 4 場の版と同じ(並び・名前・場 - 基準 の対)", scopes("jra") == old_jra and scopes("nar") == old_nar)
    sj, sn = scopes("jra", "all"), scopes("nar", "all")
    check("全場版の範囲: 中央 10 場 x 3 + 基準 3 = 33・地方 14 場 + 基準 1 = 15(名前と対は 4 場の版と同じ作り)",
          len(sj) == 33 and len(sn) == 15 and ("京都|芝", "京都", "芝", "全場|芝") in sj and sj[-3:] == old_jra[-3:]
          and ("高知", "高知", None, "全場") in sn and sn[-1] == old_nar[-1], f"{len(sj)} {len(sn)}")

    def both(region: str, data: tuple) -> tuple:
        """同じ作り物を 既定 と 全場版 の両方の範囲でまとめる(引き直しは 1 回)。"""
        P = prepare(region, data[0], data[0], data[1], data[2])
        sides = tough_sides(P)
        arrs = arrays(P, sides)
        boots = {v: boot(X, seed_of(region, v)) for v, (_, X) in arrs.items()}
        return P, sides, {s: summarize(region, P, arrs, boots, sides, s) for s in SCOPES}

    Pa, sa, oo = both("jra", _fake_all())
    o4, oa = oo["4"], oo["all"]
    check("全場版: 同じ作り物で、東京と基準の結果が既定と完全に一致する(場を広げても 4 場の数字は同じ)",
          all(oa[k] == o4[k] for k in o4), ", ".join(k for k in o4 if oa[k] != o4[k]))
    kt, kv = oa["京都"]["a"]["main"], oa["京都"]["a"]["vs_base"]
    check("全場版: 前半 0 レースの京都は 主を全体で出し(+5.00pt)、「残る」は判定しない(remains = None)",
          kt["shown"] and kt["est"] == 5.0 and kt["lo"] > 0 and kt["half"][0] is None and kt["half"][1] == 5.0
          and kt["remains"] is None, f"{kt}")
    check("全場版: 京都の 場 - 基準 も全体で出し(0.00)、「残る」は判定しない", kv["shown"] and kv["est"] == 0.0 and kv["remains"] is None,
          f"{kv}")
    sp = oa["札幌"]
    check("全場版: 良だけの札幌は かかる側が決まらず、主・場 - 基準 は「計算できない」・副は出る",
          sa["札幌|芝"]["side"] is None and sa["札幌|ダート"]["side"] is None and not sp["a"]["main"]["shown"]
          and not sp["a"]["vs_base"]["shown"] and sp["a"]["sub"]["shown"] and oa["札幌|ダート"]["a"]["sub"]["est"] == 5.0
          and sp["races"] == {"かかる": 0, "かからない": 0, "決まらない": 800}, f"{sp['races']} 副 {sp['a']['sub'].get('est')}")
    check("全場版: レースの無い場(函館など 6 場)は「計算できない」で数えない",
          all(not oa[v]["a"][k]["shown"] for v in ("函館", "福島|芝", "小倉|ダート") for k in ("main", "sub", "vs_base")))
    check("全場版: 区間の数 = 東京・中山・京都 9 範囲 x 9 + 札幌 3 範囲 x 3 + 基準 3 x 6 = 108", n_tried({"jra": oa}) == 108,
          f"{n_tried({'jra': oa})}")
    tbl = count_table(Pa, "all")
    check("全場版の counts: 範囲 33・京都は前半 0・後半 800 レース・json を通しても同じ",
          len(tbl["scopes"]) == 33 and tbl["scopes"]["京都"]["half"] == {"前半": 0, "後半": 800} and roundtrip(tbl) == tbl,
          f"{tbl['scopes']['京都']['half']}")
    Pn, snn, on = both("nar", _fake_window(True, "nar"))
    check("全場版の地方: 範囲 15・盛岡は既定と一致・区間の数は 4 場の版と同じ 24",
          len(on["all"]) == 15 and on["all"]["盛岡"] == on["4"]["盛岡"] and n_tried({"nar": on["all"]}) == 24,
          f"{len(on['all'])} {n_tried({'nar': on['all']})}")
    kj = karte(Pa, "all")
    check("全場版のカルテ: レースのある 場 x 芝ダ と基準だけ",
          set(kj) == {f"{v}|{s}" for v in ("札幌", "東京", "中山", "京都", "全場") for s in SURFS}, f"{list(kj)}")
    fake_all = json.loads(json.dumps(
        {"meta": {"n_tried": n_tried({"jra": oa, "nar": on["all"]}), "nar": {"pool": Pn.pool_info}},
         "tough_side": {"jra": side_table(sa), "nar": side_table(snn)}, "karte": {"jra": kj, "nar": karte(Pn, "all")},
         "scopes": {"jra": oa, "nar": on["all"]}}, ensure_ascii=False, default=_json_default))
    md = report(fake_all, "all")
    rows = [ln for ln in md.splitlines() if ln.startswith("| 中央 京都 | 重い馬 |")]
    check("全場版の tough.md(json を通した物から): 京都・札幌のカルテ・京都の「残る」の欄が「計算できない」・全場版の題",
          "### 中央 京都 芝" in md and "### 中央 札幌 ダート" in md and "全場版" in md.splitlines()[0]
          and len(rows) == 2 and all("| 計算できない |" in ln for ln in rows), f"{len(md)} 文字・京都の行 {len(rows)}")
    bad = oks.count(False)
    print("selftest:", "すべて通る" if not bad else f"{bad} 件が落ちる", f"({len(oks)} 件)")
    if bad:
        raise SystemExit(1)


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    ap.add_argument("--scope", choices=SCOPES, default="4",
                    help="4 = 東京・盛岡・水沢・園田(既定)/all = 中央 10 場・地方 14 場(設計 6 章、出力は all/)")
    a = ap.parse_args()
    if a.mode == "counts":
        run_counts(list(REGIONS) if a.region == "both" else [a.region], a.scope)
    elif a.mode == "run":
        run(a.scope)
    else:
        selftest()


if __name__ == "__main__":
    main()
