"""phase299 1 段目 3.5: この場の経験・転入・遠征は市場の見込みより来るか(2026-11-16、記述・α なし)。

ユーザー(11/16)「競馬場ごとに特化した予想を作りたい」「それ以外に必要と思われるファクターも盛り込んで欲しい。あくまで例なので」。
設計書 reports/phase299_venue_profile_design.md の 2 章(共通の決め)と 3.5。問い: この場の巧者・この場が初めての馬・
他地区から来た馬・関西からの遠征馬は、市場の見込みより来るか。3.5 だけ評価のレースと前半・後半が 2 章と違う
(過去走を窓の中で貯めるため。窓の前は読まない)。

結果を読む前に固定した物(設計書の写しと、道具を作るときの補足。この docstring を書いてコミットしてから counts → run を 1 回):
- 窓(2 章): 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)、
  地方 2023-10-01〜2026-06-30(class_front.load("nar") = db_window_nar)。DB を直に開かない。古い年・取り置き・前向きは読まない。
- 評価のレース(3.5): 中央 2022-01-01〜2024-12-31・地方 2024-07-01〜2026-06-30 の、class_front.base_races と
  horse_aptitude.load_races の両方にあるレース(障害・新馬・直線・帯広・地方の芝・レベルを読めない・5 頭未満・
  通過順のある馬が 8 割未満を除く)。出走馬(単勝オッズのある馬。load_races と同じ)は全頭を使う(通過順の有無で落とさない)。
- 前半・後半(3.5): 中央 2022-01〜2023-06 / 2023-07〜2024-12、地方 2024-07〜2025-06 / 2025-07〜2026-06。
- 市場の見込み(2 章): class_front と同じ。中央は phase37 の固定 tb._market(tb.P37_MARKET, "market")、
  地方は ダート・帯広除きの後に ha.market(fit_period=le.NAR_FIT)。どちらも窓の全レースに掛けてから評価の期間に絞る。
  量 = 3着内 − exp3(ポイント)。副に 勝ち − expw。
- 過去走: 今回より前の日(同じ日は入れない)の、窓の中の全走。窓の DB の全レース(新馬・障害・地方の芝・直線も)の行で、
  走 = 単勝オッズ > 0 か、着順がある行。同じレース・同じ馬の重なりは 1 走。窓の前は読まない。
- この場の経験(両地域。この場 = 今回と同じ場・同じ芝ダ):
  過去走不足 = 過去走が 2 走未満(数だけ)。それ以外で 巧者 = この場で 3着内が 1 回以上/経験だけ = この場で走ったが
  3着内なし/初めて = この場は無い(ほかで 2 走以上)。主: 巧者 − 初めて。副: 経験だけ − 初めて。
- 地方の転入: 地区 = 岩手(35 盛岡・36 水沢)・兵庫(50 園田・51 姫路)・南関東(42 浦和・43 船橋・44 大井・45 川崎)、
  ほか(30 門別・46 金沢・47 笠松・48 名古屋・54 高知・55 佐賀・表に無い番号)は場ごとに 1 地区。
  前走 = 今回より前の日の、窓の中の一番新しい走(場を問わない。同じ日に 2 走あれば race_id の大きい方)。
  地元 = 前走がこの地区/他地区から = 前走が別の地区/過去走なし = 窓の中に地方の過去走が無い。
  過去走なしは 2・3 歳の限定戦(class_front.nar_level が "2・3歳")の馬を除いて数だけにする。地元・他地区からは限定戦も入れる。
  中央からの転入・長い休み明け・交流の中央の馬は見分けない。副: 他地区から − 地元、過去走なし − 地元。
- 中央の東西: entries.affiliation が "栗東" = 関西、"美浦" = 関東(完全一致。ほかの値・空はその他で群に入れない)。
  関西 − 関東。範囲は東京と、並べる参考に中山(基準は置かない。東京 − 中山 も出さない)。
  counts で東京・中山の両方に関西・関東が 1 頭以上いなければ east_west_readable = false とし、run は東西を数だけにする。
- 範囲: 東京・盛岡・水沢・園田 の全体、東京の芝・東京のダート、基準(場の全体 → 同じ地域の全場、東京の芝/ダート →
  中央全場の同じ芝ダ)。転入は 盛岡・水沢・園田 と 地方全場。コース別には分けない。盛岡の芝は base_races で除かれる(数だけ)。
- 群の値: 群ごとの (3着内 − exp3)・(勝ち − expw) の 1 頭あたりの平均(ポイント)。比べ = 群の値の差。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・2,000 回・seed 固定。場ごとに場の番号の順で 1 回ずつ振り、
  同じ引き直しを 場・東京の芝/ダート・基準(場の和)に使う。「場 − 基準」も同じ引き直しで出す。
  引き直しで群が空になる回があれば、区間は出さない(計算できない)。
- 「残る」= 全体の区間が 0 をまたがず、前半・後半の点推定が全体と同じ符号。
- 試した本数 n = 出した区間の数(場・基準・場 − 基準 × 3着内と勝ち。前半・後半の点推定と群ごとの値は数えない)。
  「残る」物には「n 本の中の 1 本」を添える。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
- 中央の守り: data/raw/jravan/keiba_jv.lock がある、または keiba_jv.db の更新時刻が 2026-11-16 21:00 より前なら、
  中央を読まずに止まる(counts は地方を済ませて終了コード 2、run は何も読まずに止まる)。

設計書の文から読みが割れた所(どちらかに固定した。割れる頭数は counts に出す):
1. 過去走が 1 走だけで、それがこの場・同じ芝ダだった馬は 過去走不足(巧者・経験だけに入れない)。counts の notes.one_run_here。
2. 「2・3 歳の限定戦は除く」は「過去走なし」の群だけに掛ける。限定戦の中の地元・他地区からの頭数は counts の notes.young_races。
3. 「走」= 単勝オッズ > 0 か着順がある行(オッズが無く着順だけの行も入れる)。その行数は counts の past_runs。

全場版(設計書 6 章、v1.2・2026-11-16 夜。ユーザー「この競馬場カルテを全部の競馬場分作ってほしい」):
- counts と run に --scope all を足した。既定(--scope four = 東京・盛岡・水沢・園田)の動き・出力の場所・n は変えない。
  上の決め(窓・評価のレース・前半/後半・過去走・群・地区の表・区間・言葉・中央の守り)は変えず、場だけを広げる。
- 範囲: 経験 = 中央 10 場それぞれの全体・芝・ダート(基準は中央全場・中央全場の芝/ダート)と、地方 14 場それぞれの全体
  (基準は地方全場)。転入 = 地方 14 場それぞれ(基準は地方全場。地区の表 DISTRICT と「表に無い場は場ごとに 1 地区」はそのまま)。
  東西 = 中央 10 場それぞれの 関西 − 関東(基準なし)。帯広は入れない(base_races で除かれる)。地方の芝は数だけ(今と同じ)。
  範囲の名前・基準の付け方・json のキーは 4 場の版と同じ(場の名前、「<場> 芝」「<場> ダート」、中央全場・地方全場)。
- 東西を数えられるか(east_west_readable)は中央 10 場の全部で確かめる(1 場でも関西か関東が 0 頭なら東西は全部数だけ)。
- 評価の期間の除いたレース(notes.excluded_eval_races)は全部の場で数える。
- 前半か後半の点推定が出ない比べ(その半分に 0 レース、またはその半分で群が 0 頭)は「残る」を判定しない:
  json の remains を null(計算できない)にし、word は全体の区間の言葉のまま。区間は全体で出し、n に数える。
  4 場の出力にこの形は無い(first・second が null の行は 0)ので、既定の出力は変わらない。
  京都は 2023-04 の再開で前半が薄い(0 レースではない)ので、この決めのままなら京都の「残る」は薄い前半で判定する。
  群が全体で 0 頭の比べは今までどおり区間を出さず「計算できない」(n に数えない)。
- 引き直しは 4 場の版と同じ(地域ごとに seed 1 つ、場の番号の順に全部の場を 1 回ずつ)なので、全場版の 4 場の数字は既定と同じ。
- 出力は reports/phase299_logs/all/ の experience_counts.json・experience.json・experience.md(all/ が無ければ作る)。

使い方:
  uv run python reports/phase299_logs/experience.py counts [--region nar|jra|both] [--scope four|all]
      結果の集計を出さない(範囲ごとのレース数・群ごとの頭数・所属の値の分布・除いた数・窓・HEAD)。何度でも。
      地域ごとに experience_counts.json(--scope all は all/experience_counts.json)へ足し込む(もう一方の地域は残す)。
  uv run python reports/phase299_logs/experience.py run [--scope four|all]
      1 回だけ。出力の json があれば止まる。counts に両地域がそろっていない・件数・窓が合わなければ止まる。
      → experience.json・experience.md(--scope all は all/ の下)
  uv run python -B reports/phase299_logs/experience.py selftest
      DB を使わない作り物のデータで、群分け・過去走の数え方・区間・前半/後半・場 − 基準と、全場版の形
      (場が多い・前半が空の場・群が空の場・4 場の数字が既定と同じ)を確かめる。
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import json
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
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

OUT, REPORT, COUNTS = HERE / "experience.json", HERE / "experience.md", HERE / "experience_counts.json"  # paths() だけが使う
ALL_DIR = HERE / "all"
SCOPE_CHOICES = ("four", "all")  # four = 東京・盛岡・水沢・園田(既定)、all = 全場版(設計書 6 章)
REGIONS = ("jra", "nar")  # run の順。seed は SEED + この順の番号(region_seed)
EVAL = {"jra": ("2022-01-01", "2024-12-31"), "nar": ("2024-07-01", "2026-06-30")}
HALF_END = {"jra": "2023-06-30", "nar": "2025-06-30"}  # この日までが前半
N_BOOT, SEED = 2000, 20261135
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_FRESH = datetime(2026, 11, 16, 21, 0)
DISTRICT = {"35": "岩手", "36": "岩手", "50": "兵庫", "51": "兵庫", "42": "南関東", "43": "南関東", "44": "南関東", "45": "南関東"}
EW = {"栗東": 0, "美浦": 1}
SURF = ("芝", "ダート")
QS = ("top3", "win")
VALS = ("cnt", "top3", "exp3", "win", "expw")
EXP_G = ("巧者", "経験だけ", "初めて", "過去走不足")
TR_G = ("地元", "他地区から", "過去走なし")
EW_G = ("関西", "関東")
TR0, EW0 = len(EXP_G), len(EXP_G) + len(TR_G)
SLOTS = EW0 + len(EW_G)  # 経験 0〜3・転入 4〜6・東西 7〜8
FAMILY = {
    "exp": {"title": "この場の経験", "groups": EXP_G, "slot0": 0,
            "cmp": (("主 巧者 − 初めて", 0, 2), ("副 経験だけ − 初めて", 1, 2))},
    "tr": {"title": "地方の転入", "groups": TR_G, "slot0": TR0,
           "cmp": (("副 他地区から − 地元", TR0 + 1, TR0), ("副 過去走なし − 地元", TR0 + 2, TR0))},
    "ew": {"title": "中央の東西", "groups": EW_G, "slot0": EW0, "cmp": (("関西 − 関東", EW0, EW0 + 1),)},
}
COUNT_ONLY = {"過去走不足"}  # 群の表に頭数だけ出す(値は出さない)
TR_LABEL = {0: "地元", 1: "他地区から", 2: "過去走なし", -2: "過去走なし(2・3歳の限定戦・数だけ)"}
EW_LABEL = {0: "関西", 1: "関東", -1: "その他"}
FOCUS = ("05", "06", "35", "36", "50")  # 評価の期間の除いたレースを数える場(既定。全場版は focus("all"))
SQL_RUNS = ("SELECT e.race_id, e.horse_id, r.date, r.track_code, r.surface, e.finish_position, e.win_odds "
            "FROM entries e JOIN races r ON r.race_id = e.race_id")
SQL_EVAL = "SELECT race_id, horse_id, horse_number, win_odds, affiliation FROM entries"
DECISIONS = ["過去走 1 走でそれがこの場・同じ芝ダの馬は 過去走不足(notes.one_run_here)",
             "「2・3 歳の限定戦は除く」は 過去走なし の群だけ(notes.young_races)",
             "走 = 単勝オッズ > 0 か着順がある行(past_runs の 着順だけで入れた行)"]


# ---- 範囲 -----------------------------------------------------------------------------------------
def _scope_ok(scope: str) -> None:
    if scope not in SCOPE_CHOICES:
        raise SystemExit(f"範囲の指定が分からない: {scope}(four か all)")


def paths(scope: str) -> tuple[Path, Path, Path]:
    """(json, md, counts) の場所。出力の場所はここだけで決める(既定は今までの場所、全場版は all/ の下)。"""
    _scope_ok(scope)
    if scope == "all":
        return ALL_DIR / OUT.name, ALL_DIR / REPORT.name, ALL_DIR / COUNTS.name
    return OUT, REPORT, COUNTS


def focus(scope: str) -> tuple:
    """評価の期間の除いたレースを数える場。全場版は中央 10 場・地方 14 場の全部。"""
    _scope_ok(scope)
    return tuple(sorted(cf.JRA_NAME)) + tuple(sorted(cf.NAR_NAME)) if scope == "all" else FOCUS


def region_seed(region: str) -> int:
    """地域ごとの seed(4 場の版の run と同じ: 中央 SEED、地方 SEED + 1)。範囲によらないので全場版の 4 場の数字は既定と同じ。"""
    return SEED + REGIONS.index(region)


def scopes_all(region: str) -> dict:
    """全場版(設計書 6 章)の範囲。名前・基準の付け方は 4 場の版と同じ(場の番号の順、基準は最後)。"""
    if region == "jra":
        allc = tuple(sorted(cf.JRA_NAME))
        exp, ew = [], []
        for c in allc:
            v = cf.JRA_NAME[c]
            exp += [(v, (c,), SURF, "中央全場"), (f"{v} 芝", (c,), ("芝",), "中央全場 芝"),
                    (f"{v} ダート", (c,), ("ダート",), "中央全場 ダート")]
            ew.append((v, (c,), SURF, None))
        exp += [("中央全場", allc, SURF, None), ("中央全場 芝", allc, ("芝",), None), ("中央全場 ダート", allc, ("ダート",), None)]
        return {"exp": exp, "ew": ew}
    allc = tuple(sorted(cf.NAR_NAME))
    venues = [(cf.NAR_NAME[c], (c,), SURF, "地方全場") for c in allc]
    base = [("地方全場", allc, SURF, None)]
    return {"exp": venues + base, "tr": venues + base}


def scopes(region: str, scope: str) -> dict:
    """{群の種類: [(名前, 場の番号, 芝ダ, 基準の名前)]}。基準は同じ種類の中に置く。
    scope: "four" = 東京・盛岡・水沢・園田(既定)、"all" = 全場版(scopes_all)。"""
    _scope_ok(scope)
    if scope == "all":
        return scopes_all(region)
    if region == "jra":
        allc = tuple(sorted(cf.JRA_NAME))
        return {"exp": [("東京", ("05",), SURF, "中央全場"), ("東京 芝", ("05",), ("芝",), "中央全場 芝"),
                        ("東京 ダート", ("05",), ("ダート",), "中央全場 ダート"),
                        ("中央全場", allc, SURF, None), ("中央全場 芝", allc, ("芝",), None),
                        ("中央全場 ダート", allc, ("ダート",), None)],
                "ew": [("東京", ("05",), SURF, None), ("中山", ("06",), SURF, None)]}
    allc = tuple(sorted(cf.NAR_NAME))
    venues = [(cf.NAR_NAME[c], (c,), SURF, "地方全場") for c in ("35", "36", "50")]
    base = [("地方全場", allc, SURF, None)]
    return {"exp": venues + base, "tr": venues + base}


def unique_scopes(region: str, scope: str) -> list[tuple[str, tuple, tuple]]:
    seen: dict = {}
    for lst in scopes(region, scope).values():
        for name, codes, surfs, _ in lst:
            seen.setdefault(name, (codes, surfs))
    return [(n, c, s) for n, (c, s) in seen.items()]


def name_of(region: str, tc: str) -> str:
    return (cf.JRA_NAME if region == "jra" else cf.NAR_NAME).get(tc, tc)


def district(tc: str | None) -> str:
    return DISTRICT.get(tc, tc or "")


# ---- 中央の守り -----------------------------------------------------------------------------------
def jra_reason(lock_exists: bool, db_mtime: datetime | None, fresh: datetime = JV_FRESH) -> str | None:
    """止める理由(読んでよければ None)。"""
    if lock_exists:
        return "keiba_jv.lock がある(keiba_jv.db の週次の更新の途中)"
    if db_mtime is None:
        return "keiba_jv.db が無い"
    if db_mtime < fresh:
        return f"keiba_jv.db の更新時刻 {db_mtime:%Y-%m-%d %H:%M} が {fresh:%Y-%m-%d %H:%M} より前(週次の更新がまだ)"
    return None


def jra_block() -> str | None:
    """中央を読む前の守り。DB は開かない(lock の有無と keiba_jv.db の更新時刻だけ)。"""
    db = cf.sources.JV_DB
    return jra_reason(JV_LOCK.exists(), datetime.fromtimestamp(db.stat().st_mtime) if db.exists() else None)


# ---- 過去走と群(DB に触らない) ---------------------------------------------------------------------
def past_index(runs, region: str, base_ids: set, excl_codes: tuple) -> tuple[dict, Counter, dict]:
    """runs(SQL_RUNS の行)→ {horse_id: ([日付], [(日付, race_id, 場, 芝ダ, 3着内)])}(日付・race_id の順)。
    走 = 単勝オッズ > 0 か着順がある行。同じレース・同じ馬は 1 走。評価の期間の base_races に無いレース(excl_codes の場)も数える。"""
    st: Counter = Counter()
    seen: dict = {}
    e0, e1 = EVAL[region]
    excl: dict = defaultdict(set)
    for rid, hid, d, tc, surf, fin, odds in runs:
        st["窓の entries の行"] += 1
        if not hid or not d:
            st["馬か日付の無い行"] += 1
            continue
        try:  # 障害・新馬などの行は既存のコードを通っていないので、数でない値は走でないとして数える
            has_odds = odds is not None and float(odds) > 0
            fin = None if fin is None else int(fin)
        except (TypeError, ValueError):
            st["オッズか着順が数でない行(走でないとした)"] += 1
            continue
        if not has_odds and fin is None:
            st["走でない行(オッズも着順も無い)"] += 1
            continue
        if (hid, rid) in seen:
            st["同じレース・同じ馬の重なり"] += 1
            continue
        if not has_odds:
            st["着順だけで入れた行(オッズ無し)"] += 1
        d, tc = sys.intern(str(d)), sys.intern(str(tc or ""))
        seen[(hid, rid)] = (d, rid, tc, surf, fin is not None and 1 <= int(fin) <= 3)
        if e0 <= d <= e1 and rid not in base_ids and tc in excl_codes:
            excl[(tc, surf)].add(rid)
    by: dict = defaultdict(list)
    for (hid, _), x in seen.items():
        by[hid].append(x)
    del seen
    idx = {}
    for hid, lst in by.items():
        lst.sort(key=lambda x: (x[0], x[1]))
        idx[hid] = ([x[0] for x in lst], lst)
    st["過去走に使う行"] = sum(len(v[1]) for v in idx.values())
    st["馬"] = len(idx)
    ex = {f"{name_of(region, tc)} {surf or '芝ダ無し(障害など)'}": len(s)
          for (tc, surf), s in sorted(excl.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))}
    return idx, st, ex


def classify(idx: dict, region: str, hid: str, d: str, tc: str, surf: str, young: bool, aff) -> tuple:
    """1 頭の群(今回より前の日の走だけを見る。同じ日は入れない)。
    返す物: (経験, 転入, 東西, 過去走 1 走でそれがこの場か, 前走の場, 所属)。
    経験 0 巧者・1 経験だけ・2 初めて・3 過去走不足/転入 0 地元・1 他地区から・2 過去走なし・
    -2 過去走なし(2・3歳の限定戦)・-1 対象外(中央)/東西 0 関西・1 関東・-1 その他か対象外(地方)。"""
    dates, lst = idx.get(hid, ((), ()))
    k = bisect_left(dates, d)
    here = [x for x in lst[:k] if x[2] == tc and x[3] == surf]
    if k < 2:
        eg = 3
    elif any(x[4] for x in here):
        eg = 0
    else:
        eg = 1 if here else 2
    tg, prev, wg = -1, None, -1
    if region == "nar":
        if k == 0:
            tg = -2 if young else 2
        else:
            prev = lst[k - 1][2]
            tg = 0 if district(prev) == district(tc) else 1
    else:
        wg = EW.get(aff, -1)
    return eg, tg, wg, k == 1 and len(here) == 1, prev, aff


def prepare(region: str, base: dict, runs, entries, scope: str) -> dict:
    """評価のレースの出走馬と群(評価のレースの結果は読まない。過去走の着順は群分けに使う)。counts・run・selftest で同じ物。
    base = class_front.base_races、runs = SQL_RUNS の行、entries = SQL_EVAL の行(どちらも窓の全レース)。
    群は範囲によらない(scope は除いたレースを数える場だけを決める)。"""
    code = {v: k for k, v in (cf.JRA_NAME if region == "jra" else cf.NAR_NAME).items()}
    e0, e1 = EVAL[region]
    ev = {rid: {**m, "tc": code[m["venue"]]} for rid, m in base.items() if e0 <= m["date"] <= e1}
    idx, pst, excl = past_index(runs, region, set(base), focus(scope))
    by_race: dict = defaultdict(list)
    for rid, hid, num, odds, aff in entries:
        if rid in ev and odds and odds > 0 and hid and num:  # base_races・load_races と同じ出走馬
            by_race[rid].append((hid, int(num), aff))
    feats = {}
    for rid in sorted(ev):
        m = ev[rid]
        rs = by_race.get(rid, [])
        if sorted(n for _, n, _ in rs) != m["numbers"]:
            raise SystemExit(f"{region}: 出走馬が base_races と違う {rid}")
        young = region == "nar" and m["level"] == "2・3歳"
        for hid, _, aff in rs:
            feats[(rid, hid)] = classify(idx, region, hid, m["date"], m["tc"], m["surface"], young, aff)
    return {"ev": ev, "feats": feats, "past_stats": pst, "excluded_eval": excl}


def count_check(region: str, prep: dict, scope: str) -> dict:
    """counts と run で突き合わせる数(結果を読まない): 範囲ごとのレース数(前半・後半)・頭数・群ごとの頭数・評価のレースのハッシュ。"""
    ev, feats = prep["ev"], prep["feats"]
    out = {"eval_races": len(ev), "eval_runners": len(feats),
           "eval_race_id_sha256": hashlib.sha256("\n".join(sorted(ev)).encode()).hexdigest(), "scopes": {}}
    for name, codes, surfs in unique_scopes(region, scope):
        rids = {rid for rid, m in ev.items() if m["tc"] in codes and m["surface"] in surfs}
        g: dict = {"経験": Counter(), "転入": Counter(), "東西": Counter()}
        n = 0
        for (rid, _), f in feats.items():
            if rid not in rids:
                continue
            n += 1
            g["経験"][EXP_G[f[0]]] += 1
            if region == "nar":
                g["転入"][TR_LABEL[f[1]]] += 1
            else:
                g["東西"][EW_LABEL[f[2]]] += 1
        first = sum(1 for r in rids if ev[r]["date"] <= HALF_END[region])
        rec = {"races": len(rids), "races_half": [first, len(rids) - first], "runners": n}
        for k, c in g.items():
            if c:
                rec[k] = dict(sorted(c.items()))
        out["scopes"][name] = rec
    return out


def ew_readable(chk: dict, scope: str) -> bool:
    """東西の範囲(既定は東京・中山、全場版は中央 10 場)のどれにも関西・関東が 1 頭以上いれば true(結果を読まずに counts で決める)。"""
    for name, *_ in scopes("jra", scope)["ew"]:
        c = chk["scopes"].get(name, {}).get("東西", {})
        if c.get("関西", 0) == 0 or c.get("関東", 0) == 0:
            return False
    return True


def thin_groups(region: str, chk: dict, scope: str, limit: int = 100) -> dict:
    """比べに使う群(数だけの群を除く)のうち limit 頭未満の物 {"範囲 群": 頭数}。0 頭も入れる(全場版の counts の表示用)。"""
    key = {"exp": "経験", "tr": "転入", "ew": "東西"}
    out = {}
    for fam, lst in scopes(region, scope).items():
        for name, *_ in lst:
            c = chk["scopes"].get(name, {}).get(key[fam], {})
            for g in FAMILY[fam]["groups"]:
                if g not in COUNT_ONLY and c.get(g, 0) < limit:
                    out[f"{name} {g}"] = c.get(g, 0)
    return out


def top(c: Counter, k: int) -> dict:
    out = dict(c.most_common(k))
    if len(c) > len(out):
        out[f"(ほかの値 {len(c) - len(out)} 種)"] = sum(c.values()) - sum(out.values())
    return out


def notes(region: str, prep: dict, scope: str) -> dict:
    """counts の補足(結果を読まない): 読みが割れる所の頭数・所属の値の分布・前走の場・除いたレース。"""
    ev, feats = prep["ev"], prep["feats"]
    us = unique_scopes(region, scope)
    in_scope = {rid: [n for n, cs, ss in us if m["tc"] in cs and m["surface"] in ss] for rid, m in ev.items()}
    one, aff_all, aff_none, prev_unk = Counter(), Counter(), Counter(), Counter()
    young: dict = defaultdict(Counter)
    young_races: dict = defaultdict(set)
    aff_grp: dict = defaultdict(lambda: defaultdict(Counter))  # 交流の中央の馬が地元・他地区からに混ざる数を見る
    for (rid, _), (eg, tg, wg, one_here, prev, aff) in feats.items():
        names = in_scope[rid]
        aff_all[str(aff)] += 1
        if one_here:
            for n in names:
                one[n] += 1
        if region != "nar":
            continue
        if tg in (0, 1):
            for n in names:
                if n != "地方全場":
                    aff_grp[n][TR_LABEL[tg]][str(aff)] += 1
        if tg == 2:
            aff_none[str(aff)] += 1
        if prev is not None and prev not in cf.NAR_NAME:
            prev_unk[prev] += 1
        if ev[rid]["level"] == "2・3歳":
            for n in names:
                young[n][TR_LABEL[tg]] += 1
                young_races[n].add(rid)
    out = {"one_run_here": dict(one), "affiliation": top(aff_all, 30), "excluded_eval_races": prep["excluded_eval"]}
    if region == "nar":
        out["young_races"] = {n: {"races": len(young_races[n]), **dict(sorted(young[n].items()))} for n in young}
        out["affiliation_of_no_past"] = top(aff_none, 20)
        out["affiliation_by_tr_group"] = {n: {g: top(c, 10) for g, c in sorted(d.items())} for n, d in sorted(aff_grp.items())}
        out["prev_venue_not_in_table"] = dict(prev_unk)
    return out


def norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


# ---- 窓の DB(ここだけが DB に触る) ---------------------------------------------------------------
def read_region(region: str, scope: str) -> tuple:
    """(conn, src, base, skip0, window, prep)。conn は開いたまま返す(run が load_races を読む)。"""
    conn, src = cf.load(region)
    try:
        base, skip0 = cf.base_races(conn, region)
        window = describe(conn, *cf.PERIOD[region])
        prep = prepare(region, base, conn.execute(SQL_RUNS), conn.execute(SQL_EVAL), scope)
    except BaseException:
        conn.close()
        raise
    return conn, src, base, skip0, window, prep


def counts_region(region: str, scope: str) -> dict:
    """1 地域の counts の中身(書き出さない。書くのは counts)。"""
    conn, src, base, skip0, window, prep = read_region(region, scope)
    conn.close()
    chk = count_check(region, prep, scope)
    out = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "source": src,
           "window": window, "window_period": list(cf.PERIOD[region]), "eval_period": list(EVAL[region]),
           "half_end": HALF_END[region], "skip_base": dict(skip0), "base_races": len(base),
           "outside_eval": len(base) - len(prep["ev"]), "past_runs": dict(prep["past_stats"]), "check": chk,
           "notes": notes(region, prep, scope)}
    if region == "jra":
        out["east_west_readable"] = ew_readable(chk, scope)
    return out


def show_counts(region: str, c: dict, scope: str) -> None:
    k = c["check"]
    print(f"[{region}] 評価のレース {k['eval_races']:,}・頭 {k['eval_runners']:,}"
          f"(窓の base_races {c['base_races']:,}、評価の期間の外 {c['outside_eval']:,})")
    print("  除いた(窓の全体):", c["skip_base"])
    print("  過去走:", c["past_runs"])
    for name, s in k["scopes"].items():
        print(f"  {name}: レース {s['races']:,}(前半 {s['races_half'][0]:,}・後半 {s['races_half'][1]:,})・頭 {s['runners']:,}",
              {x: s[x] for x in ("経験", "転入", "東西") if x in s})
    for key, val in c["notes"].items():
        print(f"  {key}:", json.dumps(val, ensure_ascii=False))
    if region == "jra":
        print("  東西を数えられるか(east_west_readable):", c["east_west_readable"])
    if scope == "all":
        half0 = {n: s["races_half"] for n, s in k["scopes"].items() if 0 in s["races_half"]}
        print("  前半か後半が 0 レースの範囲(残るは判定しない):", json.dumps(half0, ensure_ascii=False) if half0 else "なし")
        print("  比べに使う群で 100 頭未満(0 頭は区間を出さない):", json.dumps(thin_groups(region, k, scope), ensure_ascii=False))


def counts(which: str, scope: str) -> int:
    regions = ("jra", "nar") if which == "both" else (which,)
    _, _, cpath = paths(scope)
    cpath.parent.mkdir(exist_ok=True)  # 全場版の all/ が無ければ作る(DB を読む前に)
    code = 0
    for region in regions:
        if region == "jra":
            why = jra_block()
            if why:
                print(f"中央は読まずに止めた: {why}", file=sys.stderr)
                code = 2
                continue
        c = counts_region(region, scope)
        old = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
        old[region] = c
        cpath.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
        show_counts(region, c, scope)
        gc.collect()
    return code


# ---- 評価の行と集計(DB に触らない) ---------------------------------------------------------------------
def build_rows(region: str, races: list, prep: dict) -> list[tuple]:
    """評価のレースの 1 頭 1 行(場, 日, 芝ダ, race_id, 経験, 転入, 東西, 3着内, 勝ち, exp3, expw)。全頭を使う。"""
    ev, feats = prep["ev"], prep["feats"]
    rows, seen = [], set()
    for r in races:
        m = ev.get(r.race_id)
        if m is None:
            continue
        seen.add(r.race_id)
        if (sorted(x.number for x in r.runners) != m["numbers"] or r.track != m["tc"] or r.date != m["date"]
                or r.surface != m["surface"]):
            raise SystemExit(f"{region}: load_races と counts の出走馬・場・日が違う {r.race_id}")
        for x in r.runners:
            f = feats.get((r.race_id, x.horse_id))
            if f is None:
                raise SystemExit(f"{region}: 群の無い馬 {r.race_id} {x.horse_id}")
            rows.append((m["tc"], m["date"], m["surface"], r.race_id, f[0], f[1], f[2],
                         float(x.top3), float(x.win), float(x.exp3), float(x.expw)))
    if len(seen) != len(ev):
        raise SystemExit(f"{region}: counts にあり load_races に無いレース {len(ev) - len(seen)}")
    if len(rows) != len(feats):
        raise SystemExit(f"{region}: 行の数 {len(rows)} が群の数 {len(feats)} と違う")
    return rows


class VenueArr:
    """1 場の [開催日, 前半・後半 2, 芝ダ 2, 群の枠 SLOTS, VALS] と、[前半・後半, 芝ダ] ごとのレースの数。"""

    def __init__(self, region: str, rows: list[tuple]):
        dates = sorted({r[1] for r in rows})
        di = {d: i for i, d in enumerate(dates)}
        self.nb = len(dates)
        A = np.zeros((self.nb, 2, 2, SLOTS, len(VALS)))
        b = np.array([di[r[1]] for r in rows], dtype=np.int64)
        h = np.array([0 if r[1] <= HALF_END[region] else 1 for r in rows], dtype=np.int64)
        s = np.array([SURF.index(r[2]) for r in rows], dtype=np.int64)
        eg, tg, wg = (np.array([r[i] for r in rows], dtype=np.int64) for i in (4, 5, 6))
        V = np.array([(1.0, r[7], r[9], r[8], r[10]) for r in rows], dtype=float)  # VALS の順
        np.add.at(A, (b, h, s, eg), V)
        m = tg >= 0
        np.add.at(A, (b[m], h[m], s[m], TR0 + tg[m]), V[m])
        m = wg >= 0
        np.add.at(A, (b[m], h[m], s[m], EW0 + wg[m]), V[m])
        self.A = A
        self.T = A.sum(axis=0)  # [前半・後半, 芝ダ, SLOTS, VALS]
        races: dict = defaultdict(set)
        for r, hh, ss in zip(rows, h, s):
            races[(int(hh), int(ss))].add(r[3])
        self.races = np.zeros((2, 2), dtype=np.int64)
        for (hh, ss), x in races.items():
            self.races[hh, ss] = len(x)

    def boot(self, rng) -> np.ndarray:
        """開催日を振り直した [N_BOOT, 芝ダ 2, SLOTS, VALS](class_front_pt の Venue.boot と同じ形。前半・後半は振らない)。"""
        X = self.A.sum(axis=1).reshape(self.nb, -1)
        W = rng.multinomial(self.nb, np.full(self.nb, 1.0 / self.nb), size=N_BOOT).astype(float)
        return (W @ X).reshape((N_BOOT, 2, SLOTS, len(VALS)))


def point(arrs: dict, codes, surfs) -> np.ndarray:
    si = [SURF.index(x) for x in surfs]
    T = np.zeros((2, SLOTS, len(VALS)))
    for c in codes:
        if c in arrs:
            T += arrs[c].T[:, si].sum(axis=1)
    return T


def boot_sum(boots: dict, codes, surfs) -> np.ndarray:
    si = [SURF.index(x) for x in surfs]
    T = np.zeros((N_BOOT, SLOTS, len(VALS)))
    for c in codes:
        if c in boots:
            T += boots[c][:, si].sum(axis=1)
    return T


def race_n(arrs: dict, codes, surfs) -> np.ndarray:
    si = [SURF.index(x) for x in surfs]
    n = np.zeros(2, dtype=np.int64)
    for c in codes:
        if c in arrs:
            n += arrs[c].races[:, si].sum(axis=1)
    return n


def gm(T: np.ndarray, slot: int, q: str) -> np.ndarray:
    """群の値(1 頭あたり、ポイント)。T [..., SLOTS, VALS]。頭数 0 は nan。"""
    cnt = T[..., slot, 0]
    num = T[..., slot, 1] - T[..., slot, 2] if q == "top3" else T[..., slot, 3] - T[..., slot, 4]
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(cnt > 0, num / np.where(cnt > 0, cnt, 1.0), np.nan) * 100.0


def rnd(x, k: int = 2):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def interval(est, first, second, reps: np.ndarray) -> dict:
    est, first, second = (float(x) for x in (est, first, second))
    lo = hi = None
    if np.isfinite(est) and np.all(np.isfinite(reps)):
        lo, hi = (float(x) for x in np.percentile(reps, [2.5, 97.5]))
    r = {"est": rnd(est), "lo": rnd(lo), "hi": rnd(hi), "first": rnd(first), "second": rnd(second)}
    if r["est"] is None or lo is None:
        r["word"], r["remains"] = "計算できない", False
        return r
    sign = 1 if lo > 0 else (-1 if hi < 0 else 0)
    r["word"] = {1: "0 より上", -1: "0 より下", 0: "差を確認できない"}[sign]
    if not (np.isfinite(first) and np.isfinite(second)):
        # 前半か後半の点推定が出ない(その半分に 0 レース・その半分で群が 0 頭)。「残る」は判定しない = 計算できない(6 章)。
        # 区間・word は全体のまま。4 場の出力にこの形は無い。
        r["remains"] = None
        return r
    r["remains"] = bool(sign != 0 and first * sign > 0 and second * sign > 0)
    return r


def compare(P, B, a: int, b: int, q: str, Pb=None, Bb=None) -> dict:
    """群 a − 群 b の値の差(Pb があれば、その差 − 基準の同じ差)。点推定・前半・後半・区間(同じ引き直し)。"""
    def dd(T, Tb):
        x = gm(T, a, q) - gm(T, b, q)
        return x if Tb is None else x - (gm(Tb, a, q) - gm(Tb, b, q))
    has = Pb is not None
    return interval(dd(P.sum(axis=0), Pb.sum(axis=0) if has else None), dd(P[0], Pb[0] if has else None),
                    dd(P[1], Pb[1] if has else None), dd(B, Bb))


def groups(P: np.ndarray, fam: str) -> dict:
    """群ごとの頭数・素の 3着内率・見込み・群の値(点推定)。過去走不足は数だけ(3.5)。"""
    T = P.sum(axis=0)
    out = {}
    for i, g in enumerate(FAMILY[fam]["groups"]):
        s = FAMILY[fam]["slot0"] + i
        cnt = T[s, 0]
        if cnt <= 0 or g in COUNT_ONLY:
            out[g] = {"n": int(round(cnt)), "top3_rate": None, "exp3_rate": None, "d3": None, "dw": None,
                      "n_half": [int(round(P[0, s, 0])), int(round(P[1, s, 0]))]}
            continue
        out[g] = {"n": int(round(cnt)), "top3_rate": rnd(T[s, 1] / cnt * 100), "exp3_rate": rnd(T[s, 2] / cnt * 100),
                  "d3": rnd((T[s, 1] - T[s, 2]) / cnt * 100), "dw": rnd((T[s, 3] - T[s, 4]) / cnt * 100),
                  "n_half": [int(round(P[0, s, 0])), int(round(P[1, s, 0]))]}
    return out


def analyze(region: str, rows: list[tuple], ew_ok: bool, seed: int, scope: str) -> dict:
    """評価の行 → 範囲ごとの群の値と比べ(区間・前半/後半・場 − 基準)。run と selftest で同じ物。
    引き直しは行のある全部の場を場の番号の順に 1 回ずつ振る(範囲によらない)ので、同じ行・同じ seed なら
    全場版の 4 場の数字は既定と同じになる。"""
    by_v: dict = defaultdict(list)
    for row in rows:
        by_v[row[0]].append(row)
    arrs = {c: VenueArr(region, by_v[c]) for c in sorted(by_v)}
    rng = np.random.default_rng(seed)
    boots = {c: arrs[c].boot(rng) for c in sorted(arrs)}  # 場の番号の順で 1 回ずつ。全部の範囲で使い回す
    out = {}
    for fam, lst in scopes(region, scope).items():
        cache = {name: (point(arrs, codes, surfs), boot_sum(boots, codes, surfs), race_n(arrs, codes, surfs))
                 for name, codes, surfs, _ in lst}
        res = []
        for name, codes, surfs, base in lst:
            P, B, rn = cache[name]
            e = {"scope": name, "codes": list(codes), "surfaces": list(surfs), "base": base, "races": int(rn.sum()),
                 "races_half": [int(x) for x in rn], "groups": groups(P, fam)}
            if fam == "ew" and not ew_ok:
                e["cmp"] = None
                e["note"] = "所属を栗東・美浦に読めないので数だけ"
            else:
                e["cmp"] = {lab: {q: compare(P, B, a, b, q) for q in QS} for lab, a, b in FAMILY[fam]["cmp"]}
                if base:
                    Pb, Bb, _ = cache[base]
                    e["vs_base"] = {lab: {q: compare(P, B, a, b, q, Pb, Bb) for q in QS}
                                    for lab, a, b in FAMILY[fam]["cmp"]}
            res.append(e)
        out[fam] = res
    return out


def count_intervals(res: dict) -> int:
    n = 0
    for region in ("jra", "nar"):
        for lst in res.get(region, {}).values():
            for e in lst:
                for key in ("cmp", "vs_base"):
                    for qq in (e.get(key) or {}).values():
                        n += sum(1 for r in qq.values() if r["lo"] is not None)
    return n


# ---- run(1 回だけ) --------------------------------------------------------------------------------
def finish(res: dict, scope: str) -> tuple[str, str]:
    """run の DB の後の続き(n の数え → md → json の文字列)。selftest の全場版も同じ関数を通す。"""
    res["meta"]["n_tried"] = count_intervals(res)
    md = report(res, scope)  # 表を作り終えてから書く(report で落ちて 1 回きりを使い切らない)
    return md, json.dumps(res, ensure_ascii=False, indent=1)


def run(scope: str) -> dict:
    out, rep, cpath = paths(scope)
    rel = (lambda p: p.relative_to(HERE).as_posix())
    if out.exists():
        raise SystemExit(f"{rel(out)} があるので止める(1 回だけ)")
    if not cpath.exists():
        raise SystemExit(f"{rel(cpath)} が無い(counts を先に)")
    cnt = json.loads(cpath.read_text(encoding="utf-8"))
    miss = [r for r in REGIONS if r not in cnt]
    if miss:
        raise SystemExit(f"counts に {miss} が無い(counts --region を先に)")
    why = jra_block()
    if why:
        raise SystemExit(f"中央を読まずに止める: {why}")
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"),
                          "periods": cf.PERIOD, "eval": EVAL, "half_end": HALF_END, "n_boot": N_BOOT, "seed": SEED,
                          "decisions": DECISIONS}}
    for region in REGIONS:
        conn, src, base, skip0, window, prep = read_region(region, scope)
        try:
            chk = count_check(region, prep, scope)
            if norm(window) != norm(cnt[region]["window"]) or norm(chk) != norm(cnt[region]["check"]):
                raise SystemExit(f"{region}: counts と件数・窓が合わない(counts を作り直してから)")
            races = ha.load_races(conn, end=cf.PERIOD[region][1])
        finally:
            conn.close()
        if region == "jra":
            mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
        else:
            races = [r for r in races if r.surface == "ダート" and r.track != "65"]
            mk = ha.market(races, fit_period=le.NAR_FIT)
        rows = build_rows(region, races, prep)
        del races, base
        gc.collect()
        ew_ok = bool(cnt[region].get("east_west_readable", False)) if region == "jra" else False
        res[region] = analyze(region, rows, ew_ok, region_seed(region), scope)
        res["meta"][region] = {"source": src, "window": window, "counts_commit": cnt[region].get("commit"), "market": mk,
                               "skip_base": dict(skip0), "past_runs": dict(prep["past_stats"]),
                               "eval_races": len(prep["ev"]), "horse_rows": len(rows), "east_west_readable": ew_ok}
        del rows, prep
        gc.collect()
    md, text = finish(res, scope)
    out.parent.mkdir(exist_ok=True)
    out.write_text(text, encoding="utf-8")
    rep.write_text(md, encoding="utf-8")
    print(f"{rel(out)} sha256", hashlib.sha256(out.read_bytes()).hexdigest()[:12], "n_tried", res["meta"]["n_tried"])
    return res


# ---- 報告の表 -------------------------------------------------------------------------------------
def f_rec(r: dict | None, n: int) -> str:
    if r is None or r["est"] is None:
        return "計算できない"
    if r["lo"] is None:
        return f"{r['est']:+.1f}(区間を計算できない)"
    s = f"{r['est']:+.1f} [{r['lo']:+.1f}, {r['hi']:+.1f}] {r['word']}"
    if r["remains"] is None:  # 前半か後半が空(全場版で起こりうる)。区間が 0 をまたぐときは書き足さない
        return s + ("" if r["word"] == "差を確認できない" else "・残るかは計算できない(前半か後半が空)")
    return s + (f"・残る({n} 本の中の 1 本)" if r["remains"] else "")


def f_half(r: dict | None) -> str:
    if r is None or (r["first"] is None and r["second"] is None):
        return "—"
    return " / ".join("—" if x is None else f"{x:+.1f}" for x in (r["first"], r["second"]))


def f_races(e: dict) -> str:
    """レースの欄。前半か後半が 0 レースの範囲(全場版で起こりうる)だけ印を付ける。"""
    s = f"{e['races']:,}"
    h = e.get("races_half") or []
    if e["races"] and 0 in h:
        s += "(前半 0)" if h[0] == 0 else "(後半 0)"
    return s


def f_group(g: dict) -> str:
    if not g["n"] or g["d3"] is None:
        return f"{g['n']:,} 頭"
    return f"{g['n']:,} 頭・{g['top3_rate']:.1f}%・{g['d3']:+.1f}"


INTRO = {
    "exp": "巧者 = この場・同じ芝ダで 3着内 1 回以上/経験だけ = 走ったが 3着内なし/初めて = この場は無い/"
           "過去走不足 = 窓の中の過去走が 2 走未満(数だけ)。主 = 巧者 − 初めて。",
    "tr": "地元 = 前走が同じ地区/他地区から = 前走が別の地区/過去走なし = 窓の中に地方の過去走が無い"
          "(2・3 歳の限定戦の馬は除く。中央からの転入と長い休み明けを見分けない)。",
    "ew": "関西 = 所属が栗東/関東 = 美浦。東京と、並べる参考に中山(基準は置かない)。",
}
INTRO_ALL = {"ew": "関西 = 所属が栗東/関東 = 美浦。中央 10 場それぞれ(基準は置かない)。"}  # 全場版で替える説明


def report(res: dict, scope: str) -> str:
    _scope_ok(scope)
    n = res["meta"]["n_tried"]
    head = ("# この場の経験・転入・遠征(phase299 3.5、2026-11-16)" if scope == "four"
            else "# この場の経験・転入・遠征 全場版(phase299 3.5・6 章、2026-11-16)")
    L = [head, "",
         f"評価のレース: 中央 {EVAL['jra'][0]}〜{EVAL['jra'][1]}・地方 {EVAL['nar'][0]}〜{EVAL['nar'][1]}。"
         f"過去走は窓の中だけ(中央 {cf.PERIOD['jra'][0]}〜・地方 {cf.PERIOD['nar'][0]}〜)。"
         f"記述で、同じ窓で出した {n} 本の区間の中の数字。", "",
         "- 群の値 = 1 頭あたりの (3着内 − 市場の見込み)(ポイント)。比べ = 群の値の差。[ ] は開催日で振った 95% 区間。",
         f"- 前半 / 後半 は点推定(前半 = 中央 〜{HALF_END['jra']}・地方 〜{HALF_END['nar']})。"
         "「残る」= 区間が 0 をまたがず、前半・後半が全体と同じ向き。",
         "- 群の欄 = 頭数・素の 3着内率・群の値(過去走不足は頭数だけ)。"]
    if scope == "all":
        L.append("- 全場版: 中央 10 場・地方 14 場(帯広は入れない)。前半か後半の点推定が出ない比べは「残る」を判定しない"
                 "(残るかは計算できない。区間は全体で出す)。レースの欄の(前半 0)はその半分が空。")
    L.append("")
    for region in ("jra", "nar"):
        for fam, lst in res.get(region, {}).items():
            F = FAMILY[fam]
            title = f"{'中央' if region == 'jra' else '地方'} {F['title']}" if fam == "exp" else F["title"]
            intro = INTRO_ALL.get(fam, INTRO[fam]) if scope == "all" else INTRO[fam]
            L += [f"## {title}", "", intro, "",
                  "| 範囲 | レース | " + " | ".join(F["groups"]) + " |", "|---|---:|" + "---|" * len(F["groups"])]
            for e in lst:
                L.append(f"| {e['scope']} | {f_races(e)} | " + " | ".join(f_group(e["groups"][g]) for g in F["groups"]) + " |")
            L.append("")
            if not any(e.get("cmp") for e in lst):
                L += ["比べは出さない(" + "・".join(sorted({e.get("note", "") for e in lst})) + ")。", ""]
                continue
            L += ["| 範囲 | 比べ | 差 [区間] | 前半 / 後半 | 場 − 基準 [区間] | 勝ちで見た差 [区間] |", "|---|---|---|---|---|---|"]
            for e in lst:
                for lab, qq in (e.get("cmp") or {}).items():
                    vb = (e.get("vs_base") or {}).get(lab)
                    vb_s = f"{f_rec(vb['top3'], n)}(基準 {e['base']})" if vb else "—"
                    L.append(f"| {e['scope']} | {lab} | {f_rec(qq['top3'], n)} | {f_half(qq['top3'])} | {vb_s} | "
                             f"{f_rec(qq['win'], n)} |")
            L.append("")
    L += ["## 読みが割れた所(結果を読む前に固定)", ""] + [f"- {x}" for x in res["meta"].get("decisions", [])] + [""]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) ---------------------------------------------------------------------
def _synth(region: str, plant_exp: float = 0.0, plant_tr: float = 0.0, only: str | None = None, seed: int = 1,
           venues: tuple | None = None, pool: dict | None = None, late: dict | None = None, alone: tuple = ()):
    """作り物の窓。巧者(only があればその場だけ)の 3着内の確率に plant_exp、他地区からに plant_tr を足す。
    群は作る側が自分で数える(前の日までの走だけ)。同じ日に 2 走する馬・取消の行・着順だけの行・
    障害(芝ダ無し)や盛岡の芝のレース(base に無く、過去走には入る)を混ぜる。
    全場版の形(selftest 5): venues・pool で場と作る側の地区を替える。late = {場: 日} の場はその日より前に開かない
    (前半が空)。alone の地区は他の地区と馬を行き来させない(その場の 他地区から が 0 頭)。指定しなければ乱数の並びは今までと同じ。
    返す物: (base, runs, entries, races, truth)。base は class_front.base_races、runs・entries は SQL の行、races は load_races の形。"""
    rng = np.random.default_rng(seed)
    if region == "nar":
        size, names = 10, cf.NAR_NAME
        venues = venues or ("30", "35", "36", "44", "50")
        pool = pool or {"30": "門別", "35": "岩手", "36": "岩手", "44": "南関東", "50": "兵庫"}  # 道具の DISTRICT とは別に書く
    else:
        size, names = 12, cf.JRA_NAME
        venues = venues or ("05", "06", "08")
        pool = pool or {"05": "東", "06": "東", "08": "西"}
    pools = sorted(set(pool.values()))
    day, d1 = (_date.fromisoformat(x) for x in cf.PERIOD[region])
    e0, e1 = EVAL[region]
    horses: list[dict] = []
    avail: dict = defaultdict(list)
    back: dict = defaultdict(list)

    def new_horse(p: str) -> int:
        aff = p
        if region == "jra":
            aff = "地方" if rng.random() < 0.05 else ("栗東" if p == "西" else "美浦")
        horses.append({"id": f"h{len(horses):06d}", "pool": p, "hist": [], "aff": aff})
        return len(horses) - 1

    def take(p: str) -> int:
        lst = avail[p]
        if not lst:
            return new_horse(p)
        j = int(rng.integers(len(lst)))
        lst[j], lst[-1] = lst[-1], lst[j]
        return lst.pop()

    base, runs, entries, races, truth = {}, [], [], [], {}
    t = 0
    while day <= d1:
        ds = day.isoformat()
        for hi in back.pop(t, []):
            avail[horses[hi]["pool"]].append(hi)
        pending = []
        for i, v in enumerate(venues):  # 場の番号の順 = race_id の順
            if (t + i) % 4 or (late and ds < late.get(v, "")):
                continue
            for k in range(1, 7):
                rid = f"{ds.replace('-', '')}{v}{k:02d}"
                if region == "nar":
                    surf = "芝" if v == "35" and rng.random() < 0.1 else "ダート"
                    level = "2・3歳" if rng.random() < 0.2 else "C"
                else:
                    surf = None if rng.random() < 0.04 else ("芝" if rng.random() < 0.5 else "ダート")
                    level = "未勝利"
                in_base = surf in SURF and (region == "jra" or surf == "ダート")
                picked: list[int] = []
                for _ in range(size):
                    if rng.random() < 0.03:
                        hi = new_horse(pool[v])
                    elif rng.random() < 0.85 or pool[v] in alone:
                        hi = take(pool[v])
                    else:
                        hi = take(str(rng.choice([p for p in pools if p != pool[v] and p not in alone])))
                    picked.append(hi)
                w = np.exp(rng.normal(0.0, 0.8, len(picked)))
                e3 = np.clip(3.0 * w / w.sum(), 0.06, 0.85)
                ewp = w / w.sum()
                objs, nums = [], []
                for num, (hi, a3, aw) in enumerate(zip(picked, e3, ewp), start=1):
                    h = horses[hi]
                    hist = h["hist"]
                    here = [x for x in hist if x[2] == v and x[3] == surf]
                    eg = 3 if len(hist) < 2 else (0 if any(x[4] for x in here) else (1 if here else 2))
                    tg = wg = -1
                    if region == "nar":
                        tg = (-2 if level == "2・3歳" else 2) if not hist else (0 if pool[hist[-1][2]] == pool[v] else 1)
                    else:
                        wg = 0 if h["aff"] == "栗東" else (1 if h["aff"] == "美浦" else -1)
                    delta = (plant_exp if eg == 0 and only in (None, v) else 0.0) + (plant_tr if tg == 1 else 0.0)
                    top3 = bool(rng.random() < a3 + delta)
                    win = top3 and bool(rng.random() < min(1.0, aw / a3))
                    fin = 1 if win else (3 if top3 else 6)
                    odds = None if rng.random() < 0.005 else max(1.0, round(0.8 / aw, 1))  # たまに着順だけの行
                    runs.append((rid, h["id"], ds, v, surf, fin, odds))
                    entries.append((rid, h["id"], num, odds, h["aff"]))
                    pending.append((hi, (ds, rid, v, surf, top3)))
                    if odds is not None:
                        nums.append(num)
                        objs.append(ha.Runner(horse_id=h["id"], number=num, finish=fin, time=None, f3=None, corner=None,
                                              odds=odds, exp3=float(a3), expw=float(aw)))
                        if in_base and e0 <= ds <= e1:
                            truth[(rid, h["id"])] = (eg, tg, wg)
                    if region == "nar" and pool[v] != h["pool"] and rng.random() < 0.3:
                        h["pool"] = pool[v]  # 転入
                    if rng.random() < 0.02:
                        avail[h["pool"]].append(hi)  # 同じ日にもう 1 走できる
                    else:
                        back[t + int(rng.integers(14, 36))].append(hi)
                if rng.random() < 0.01:  # 取消(オッズも着順も無い行)
                    hx = int(rng.integers(len(horses)))
                    if hx not in picked:
                        runs.append((rid, horses[hx]["id"], ds, v, surf, None, None))
                        entries.append((rid, horses[hx]["id"], size + 1, None, horses[hx]["aff"]))
                if in_base:
                    base[rid] = {"venue": names[v], "date": ds, "surface": surf, "distance": 1400, "level": level,
                                 "n": len(nums), "numbers": sorted(nums)}
                if surf in SURF:
                    races.append(ha.RaceRec(rid, ds, v, surf, 1400, "良", objs))
        for hi, x in pending:  # その日の走は次の日から過去走
            horses[hi]["hist"].append(x)
        t += 1
        day += timedelta(days=1)
    return base, runs, entries, races, truth


def _find(res: dict, fam: str, scope: str) -> dict:
    return next(e for e in res[fam] if e["scope"] == scope)


def selftest() -> None:
    passed: list[str] = []

    def check(cond: bool, msg: str) -> None:
        if not cond:
            raise SystemExit(f"selftest 失敗: {msg}")
        passed.append(msg)

    # 1. 過去走の数え方(今回より前の日だけ・同じ日は入れない・走でない行・重なり)
    runs = [
        ("r01", "A", "2024-01-06", "05", "芝", 1, 3.0), ("r02", "A", "2024-02-03", "06", "芝", 5, 10.0),
        ("r03", "A", "2024-03-02", "05", "芝", 2, 4.0),
        ("r04", "B", "2024-01-06", "06", "芝", 1, 2.0), ("r05", "B", "2024-02-03", "08", "ダート", 3, 3.0),
        ("r06", "C", "2024-01-06", "05", "ダート", 1, 2.0), ("r07", "C", "2024-02-03", "06", "芝", 9, 30.0),
        ("r08", "D", "2024-01-06", "05", "芝", 4, 8.0), ("r09", "D", "2024-02-03", "05", "芝", 6, 12.0),
        ("r10", "E", "2024-01-06", "05", "芝", None, None), ("r11", "E", "2024-02-03", "05", "芝", 2, None),
        ("r11", "E", "2024-02-03", "05", "芝", 2, None),
        ("r12", "F", "2024-01-06", "05", None, 1, 5.0), ("r13", "F", "2024-02-03", "08", "芝", 2, 5.0),
    ]
    idx, st, _ = past_index(runs, "jra", set(), FOCUS)

    def f(h, d="2024-03-02", aff=None):
        return classify(idx, "jra", h, d, "05", "芝", False, aff)

    check(f("A")[0] == 0, "巧者: 前の日までにこの場・同じ芝ダで 3着内")
    check(f("A", "2024-02-03")[0] == 3 and f("A", "2024-02-03")[3], "同じ日の走は入れない → 1 走 → 過去走不足(その 1 走がこの場)")
    check(f("A", "2024-01-06")[0] == 3 and not f("A", "2024-01-06")[3], "最初の走の日は過去走 0")
    check(f("B")[0] == 2, "初めて: この場は無く、ほかで 2 走")
    check(f("C")[0] == 2, "初めて: 同じ場でも芝ダが違えば初めて")
    check(f("D")[0] == 1, "経験だけ: この場で走ったが 3着内なし")
    check(f("E")[0] == 3 and f("E")[3], "取消の行は走でない・着順だけの行は走・重なりは 1 走")
    check(st["着順だけで入れた行(オッズ無し)"] == 1 and st["同じレース・同じ馬の重なり"] == 1
          and st["走でない行(オッズも着順も無い)"] == 1, "過去走の数え(着順だけ 1・重なり 1・走でない 1)")
    check(f("F")[0] == 2, "障害(芝ダ無し)の走は過去走に数えるが、この場の芝とは別")
    check(f("Z")[0] == 3, "過去走の無い馬は過去走不足")
    check([f("A", aff=a)[2] for a in ("栗東", "美浦", "地方", None)] == [0, 1, -1, -1], "東西: 栗東・美浦の完全一致だけ")
    nruns = [
        ("n01", "F", "2024-06-01", "30", "ダート", 5, 9.0), ("n02", "G", "2024-06-01", "36", "ダート", 5, 9.0),
        ("n03", "H", "2024-06-01", "35", "ダート", 1, 2.0), ("n04", "H", "2024-07-01", "44", "ダート", 4, 6.0),
        ("n05", "I", "2024-08-01", "30", "ダート", 2, 3.0), ("n06", "J", "2024-06-01", "51", "ダート", 3, 3.0),
        ("n07", "K", "2024-06-01", "99", "ダート", 3, 3.0),
        ("n08", "L", "2024-06-01", "44", "ダート", 3, 3.0), ("n09", "L", "2024-06-01", "35", "ダート", 3, 3.0),
    ]
    idx, _, _ = past_index(nruns, "nar", set(), FOCUS)

    def g(h, tc, young=False):
        return classify(idx, "nar", h, "2024-08-01", tc, "ダート", young, None)

    check(g("F", "35")[1] == 1, "他地区から: 門別 → 盛岡")
    check(g("G", "35")[1] == 0, "地元: 水沢 → 盛岡(岩手)")
    check(g("H", "35")[1] == 1 and g("H", "35")[4] == "44", "前走は一番新しい走: 盛岡 → 大井 → 盛岡 は他地区から")
    check(g("I", "50")[1] == 2 and g("I", "50", True)[1] == -2, "同じ日の走は前走でない → 過去走なし(2・3歳の限定戦は数だけ)")
    check(g("J", "50")[1] == 0, "地元: 姫路 → 園田(兵庫)")
    check(g("K", "50")[1] == 1, "表に無い場の番号は 1 地区")
    check(g("L", "36")[1] == 0 and g("L", "36")[4] == "35", "同じ日に 2 走なら race_id の大きい方が前走")

    # 2. 中央の守り(ファイルを作らずに判定だけ)
    check(jra_reason(True, JV_FRESH + timedelta(hours=1)) is not None, "lock があれば止まる")
    check(jra_reason(False, None) is not None, "keiba_jv.db が無ければ止まる")
    check("より前" in (jra_reason(False, JV_FRESH - timedelta(minutes=1)) or ""), "更新時刻が 11/16 21:00 より前なら止まる")
    check(jra_reason(False, JV_FRESH + timedelta(minutes=1)) is None, "更新の後で lock が無ければ読む")

    # 3. 作り物の窓: 植えた差が出るか・植えない物で 0 付近か・区間・前半/後半・場 − 基準
    #    大きさは区間の幅から見た z(|推定 − 植えた値| ÷ (幅 ÷ 3.92) < 3)で見る(群の大きさに左右されないように)。
    summary = []

    def scenario(region: str, seed: int, **plant) -> tuple[dict, dict, list, dict]:
        base, runs_, entries, races, truth = _synth(region, seed=seed, **plant)
        prep = prepare(region, base, iter(runs_), iter(entries), "four")
        check({k: v[:3] for k, v in prep["feats"].items()} == truth,
              f"{region} {plant}: 群分けが作る側の数え方(前の日までの走)と一致({len(truth):,} 頭)")
        chk = count_check(region, prep, "four")
        rows = build_rows(region, races, prep)
        res = analyze(region, rows, ew_readable(chk, "four") if region == "jra" else False, SEED, "four")
        for fam, lst in res.items():
            key = {"exp": "経験", "tr": "転入", "ew": "東西"}[fam]
            for e in lst:
                c = chk["scopes"][e["scope"]]
                check(e["races"] == c["races"] and e["races_half"] == c["races_half"]
                      and all(e["groups"][x]["n"] == c.get(key, {}).get(x, 0) for x in FAMILY[fam]["groups"]),
                      f"{region} {fam} {e['scope']}: run の表のレース数・頭数が counts と同じ")
                for qq in [*(e.get("cmp") or {}).values(), *(e.get("vs_base") or {}).values()]:
                    for r in qq.values():
                        if r["lo"] is None or not (r["lo"] <= r["hi"]):
                            raise SystemExit(f"selftest 失敗: 区間が出ない・上下が逆 {e['scope']} {r}")
        return res, chk, rows, prep

    def show(tag: str, r: dict) -> str:
        s = (f"{tag}: {r['est']:+.2f} [{r['lo']:+.2f}, {r['hi']:+.2f}] 前半 {r['first']:+.2f} 後半 {r['second']:+.2f}"
             f" {r['word']}{'・残る' if r['remains'] else ''}")
        summary.append(s)
        return s

    def near(r: dict, target: float) -> bool:
        return abs(r["est"] - target) / max((r["hi"] - r["lo"]) / 3.92, 1e-9) < 3

    res_a = scenario("nar", 11, plant_exp=0.05)[0]
    m = _find(res_a, "exp", "地方全場")["cmp"]["主 巧者 − 初めて"]["top3"]
    check(near(m, 5) and abs(m["est"] - 5) < 2 and m["lo"] > 0 and m["remains"], show("巧者 +5pt を植えた 地方全場 主", m))
    for v in ("盛岡", "水沢", "園田"):
        e = _find(res_a, "exp", v)
        r = e["cmp"]["主 巧者 − 初めて"]["top3"]
        check(r["est"] > 0 and near(r, 5), show(f"巧者 +5pt {v} 主", r))
        r = e["vs_base"]["主 巧者 − 初めて"]["top3"]
        check(near(r, 0), show(f"巧者 +5pt {v} 場 − 基準(どの場にも植えた)", r))
    r = _find(res_a, "exp", "地方全場")["cmp"]["副 経験だけ − 初めて"]["top3"]
    check(near(r, 0), show("巧者 +5pt 地方全場 副 経験だけ − 初めて(植えていない)", r))
    check(_find(res_a, "tr", "地方全場").get("vs_base") is None, "基準そのものには 場 − 基準 を出さない")

    res_b = scenario("nar", 12, plant_tr=-0.05)[0]
    r = _find(res_b, "tr", "地方全場")["cmp"]["副 他地区から − 地元"]["top3"]
    check(near(r, -5) and abs(r["est"] + 5) < 2 and r["hi"] < 0 and r["remains"], show("他地区から −5pt を植えた 地方全場", r))
    for v in ("盛岡", "水沢", "園田"):
        r = _find(res_b, "tr", v)["cmp"]["副 他地区から − 地元"]["top3"]
        check(r["est"] < 0 and near(r, -5), show(f"他地区から −5pt {v}", r))
    r = _find(res_b, "tr", "地方全場")["cmp"]["副 過去走なし − 地元"]["top3"]
    check(near(r, 0), show("他地区から −5pt 地方全場 過去走なし − 地元(植えていない)", r))

    res_c = scenario("nar", 13)[0]
    for fam, lab in (("exp", "主 巧者 − 初めて"), ("exp", "副 経験だけ − 初めて"), ("tr", "副 他地区から − 地元"),
                     ("tr", "副 過去走なし − 地元")):
        r = _find(res_c, fam, "地方全場")["cmp"][lab]["top3"]
        check(near(r, 0) and abs(r["est"]) < 3, show(f"植えない 地方全場 {lab}", r))

    res_d = scenario("nar", 14, plant_exp=0.08, only="35")[0]
    r = _find(res_d, "exp", "盛岡")["vs_base"]["主 巧者 − 初めて"]["top3"]
    check(r["lo"] > 0, show("盛岡だけに巧者 +8pt 盛岡 − 基準", r))
    mo, mi = (_find(res_d, "exp", v)["cmp"]["主 巧者 − 初めて"]["top3"] for v in ("盛岡", "水沢"))
    check(mo["est"] > mi["est"] and near(mi, 0), show("盛岡だけに巧者 +8pt 水沢 主(植えていない)", mi))

    res_e, chk_e, rows_e, prep_e = scenario("jra", 15, plant_exp=0.05)
    m = _find(res_e, "exp", "中央全場")["cmp"]["主 巧者 − 初めて"]["top3"]
    check(near(m, 5) and abs(m["est"] - 5) < 2 and m["lo"] > 0 and m["remains"], show("中央 巧者 +5pt 中央全場 主", m))
    for v in ("東京 芝", "東京 ダート"):
        r = _find(res_e, "exp", v)["cmp"]["主 巧者 − 初めて"]["top3"]
        check(r["est"] > 0 and near(r, 5), show(f"中央 巧者 +5pt {v} 主", r))
    check(ew_readable(chk_e, "four"), "作り物の中央は 栗東・美浦 を読める")
    for v in ("東京", "中山"):
        r = _find(res_e, "ew", v)["cmp"]["関西 − 関東"]["top3"]
        check(_find(res_e, "ew", v).get("vs_base") is None, show(f"中央 東西 {v}(基準なし)", r))
    res_x = analyze("jra", rows_e, False, SEED, "four")
    check(all(e["cmp"] is None for e in res_x["ew"]) and all(e["cmp"] for e in res_x["exp"]),
          "東西を読めなければ東西だけ比べを出さない")

    # 4. 表と json が書けるか・n の数え(中央 経験 36・東西 4、地方 経験 28・転入 28 = 96 本)
    full = {"meta": {"decisions": DECISIONS}, "jra": res_e, "nar": res_a}
    md, _ = finish(full, "four")  # run と同じ続き(n の数え → md → json)
    check(full["meta"]["n_tried"] == 96 and "残る(96 本の中の 1 本)" in md and "差を確認できない" in md,
          f"n の数え({full['meta']['n_tried']} 本)・md が書ける")

    # 5. 全場版(設計書 6 章): 地方は 14 場の作り物(笠松は 2025-07 まで開かない = 前半が空、姫路の地区は他と馬を行き来させない
    #    = 姫路の 他地区から・初めて が 0 頭)。中央は上の作り物の行を全場の範囲で数える(作り物に無い 7 場は 0 レース)。
    #    4 場の数字が既定と同じか・落ちないか・前半が空なら残るを判定しないか・n の数え・run と同じ続き(finish)で書けるか。
    pool14 = {"30": "門別", "35": "岩手", "36": "岩手", "42": "南関東", "43": "南関東", "44": "南関東", "45": "南関東",
              "46": "金沢", "47": "笠松", "48": "名古屋", "50": "兵庫", "51": "姫路だけ", "54": "高知", "55": "佐賀"}
    base, runs_, entries, races, truth = _synth("nar", plant_exp=0.05, seed=16, venues=tuple(sorted(pool14)), pool=pool14,
                                               late={"47": "2025-07-01"}, alone=("姫路だけ",))
    prep_n = prepare("nar", base, iter(runs_), iter(entries), "all")
    check({k: v[:3] for k, v in prep_n["feats"].items()} == truth,
          f"全場 地方 14 場: 群分けが作る側の数え方と一致({len(truth):,} 頭)")
    chk_n = count_check("nar", prep_n, "all")
    rows_n = build_rows("nar", races, prep_n)
    del base, runs_, entries, races, truth
    res_n4 = analyze("nar", rows_n, False, region_seed("nar"), "four")
    res_nA = analyze("nar", rows_n, False, region_seed("nar"), "all")
    names_n = [cf.NAR_NAME[c] for c in sorted(cf.NAR_NAME)] + ["地方全場"]
    check(set(res_nA) == {"exp", "tr"} and all([e["scope"] for e in res_nA[f]] == names_n for f in ("exp", "tr")),
          "全場 地方: 経験・転入とも 14 場 + 地方全場(場の番号の順)")
    check(all(e == _find(res_nA, fam, e["scope"]) for fam, lst in res_n4.items() for e in lst),
          "全場 地方: 盛岡・水沢・園田・地方全場の数字が既定(4 場)と同じ(同じ引き直し)")
    key = {"exp": "経験", "tr": "転入", "ew": "東西"}
    check(all(e["races"] == chk_n["scopes"][e["scope"]]["races"]
              and e["races_half"] == chk_n["scopes"][e["scope"]]["races_half"]
              and all(e["groups"][x]["n"] == chk_n["scopes"][e["scope"]].get(key[fam], {}).get(x, 0) for x in FAMILY[fam]["groups"])
              for fam, lst in res_nA.items() for e in lst), "全場 地方: run の表のレース数・頭数が counts と同じ(30 範囲)")
    kasa = [_find(res_nA, f, "笠松") for f in ("exp", "tr")]
    recs = [r for e in kasa for k in ("cmp", "vs_base") for qq in e[k].values() for r in qq.values()]
    check(chk_n["scopes"]["笠松"]["races_half"][0] == 0 < chk_n["scopes"]["笠松"]["races_half"][1] and len(recs) == 16
          and all(r["lo"] is not None and r["first"] is None and r["second"] is not None and r["remains"] is None for r in recs),
          "前半 0 レースの場(作り物の笠松): 区間は全体で出し、残るは判定しない(remains = null)")
    hime_e, hime_t = (_find(res_nA, f, "姫路") for f in ("exp", "tr"))
    recs = ([hime_t[k]["副 他地区から − 地元"][q] for k in ("cmp", "vs_base") for q in QS]
            + [hime_e[k][lab][q] for k in ("cmp", "vs_base") for lab in ("主 巧者 − 初めて", "副 経験だけ − 初めて") for q in QS])
    check(hime_t["races"] > 0 and hime_t["groups"]["他地区から"]["n"] == 0 and hime_e["groups"]["初めて"]["n"] == 0
          and {"姫路 他地区から", "姫路 初めて"} <= set(thin_groups("nar", chk_n, "all"))
          and all(r["word"] == "計算できない" and r["lo"] is None and r["remains"] is False for r in recs),
          "群が 0 頭(作り物の姫路の 他地区から・初めて): 落ちずに計算できない・n に数えない")
    n_nar = count_intervals({"nar": res_nA})
    check(n_nar == 2 * (14 * 8 + 4) - 12, f"全場 地方の n({n_nar} 本 = 経験 116 + 転入 116 − 姫路の群が 0 頭の 12)")

    chk_jA = count_check("jra", prep_e, "all")
    check(ew_readable(chk_e, "four") and not ew_readable(chk_jA, "all"),
          "東西を数えられるかは全場で確かめる(作り物は 3 場だけ → 全場版の東西は数だけ)")
    res_jA = analyze("jra", rows_e, ew_readable(chk_jA, "all"), region_seed("jra"), "all")
    names_j = ([f"{cf.JRA_NAME[c]}{s}" for c in sorted(cf.JRA_NAME) for s in ("", " 芝", " ダート")]
               + ["中央全場", "中央全場 芝", "中央全場 ダート"])
    check(set(res_jA) == {"exp", "ew"} and [e["scope"] for e in res_jA["exp"]] == names_j
          and [e["scope"] for e in res_jA["ew"]] == [cf.JRA_NAME[c] for c in sorted(cf.JRA_NAME)]
          and all(e["cmp"] is None for e in res_jA["ew"]),
          "全場 中央: 経験 10 場 × 全体・芝・ダート + 基準 3、東西 10 場(読めなければ数だけ)")
    res_j4 = analyze("jra", rows_e, True, region_seed("jra"), "four")
    res_jT = analyze("jra", rows_e, True, region_seed("jra"), "all")
    check(all(e == _find(res_jT, fam, e["scope"]) for fam, lst in res_j4.items() for e in lst),
          "全場 中央: 東京・中山・中央全場の数字が既定(4 場)と同じ(東西も)")
    sap = [_find(res_jT, f, "札幌") for f in ("exp", "ew")]
    check(all(e["races"] == 0 and all(r["word"] == "計算できない" and r["lo"] is None
                                      for k in ("cmp", "vs_base") for qq in (e.get(k) or {}).values() for r in qq.values())
              for e in sap), "0 レースの場(作り物に無い札幌)は落ちずに計算できない")
    n_jra = count_intervals({"jra": res_jA})
    check(n_jra == 9 * 8 + 3 * 4, f"全場 中央の n({n_jra} 本 = 3 場 × 3 範囲 × 8 + 基準 3 × 4。0 レースの場と東西は数えない)")
    fullA = {"meta": {"decisions": DECISIONS}, "jra": res_jA, "nar": res_nA}
    mdA, textA = finish(fullA, "all")
    nA = json.loads(textA)["meta"]["n_tried"]
    check(nA == n_jra + n_nar and "全場版" in mdA and "| 笠松 | " in mdA and "(前半 0)" in mdA
          and "残るかは計算できない" in mdA and f"残る({nA} 本の中の 1 本)" in mdA and INTRO_ALL["ew"] in mdA,
          f"全場版の続き(finish = run と同じ): n {nA} 本・json・md が書ける(前半 0・残るかは計算できない)")
    print("\n".join(summary))
    print(f"selftest 通過 {len(passed)} 件")


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    c = sub.add_parser("counts")
    c.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    c.add_argument("--scope", choices=SCOPE_CHOICES, default="four", help="four = 東京・盛岡・水沢・園田(既定)、all = 全場版")
    r = sub.add_parser("run")
    r.add_argument("--scope", choices=SCOPE_CHOICES, default="four", help="four = 東京・盛岡・水沢・園田(既定)、all = 全場版")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.mode == "counts":
        sys.exit(counts(a.region, a.scope))
    if a.mode == "run":
        run(a.scope)
    else:
        selftest()


if __name__ == "__main__":
    main()
