"""phase299 場のカルテ — 位置: 前に行きそうな馬は市場の見込みより来るか・レース後の前残りの性格(記述・α なし)。

設計書 reports/phase299_venue_profile_design.md v1.0(2026-11-16)の 2 章(共通の決め)と 3.2(位置)を、結果を読む前に写した物。

共通の決め(設計書 2 章)
- 場: 東京(中央 05)・盛岡(35)・水沢(36)・園田(50)。基準 = 同じ地域の全場(中央 10 場・地方 14 場)。盛岡の芝は数だけ。
- 窓: 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)、
      地方 2023-10-01〜2026-06-30(class_front.load("nar") = db_window_nar)。DB を直に開かない。
      古い年・2025(中央)・取り置き・前向きは読まない。
- レース: class_front.base_races の集合(障害・新馬・直線・帯広・地方の芝・レベルを読めない・5 頭未満・通過順のある馬が
  8 割未満を除く)と horse_aptitude.load_races の両方にあるレース。
- 市場の見込み: class_front と同じ(中央 phase37 の固定 tb._market(tb.P37_MARKET, "market")、地方は ダート・帯広除きの後に
  ha.market(fit_period=le.NAR_FIT))。量 = 3着内 − exp3(ポイント)。副に 勝ち − expw。
- 群: 出走馬の中の順位で 1/3 ずつ(≤ n/3 と > 2n/3)。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・2,000 回・seed 固定。場と基準は同じ引き直しの中で出し、
  「場 − 基準」も出す。
- 半分: 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06。
  「残る」= 全体の区間が 0 をまたがず、前半・後半の点推定が同じ符号。
- 出す範囲: 場の全体・東京の芝/ダ・コース(場 × 芝ダ × 距離、窓で 100 レース以上。足りないコースは数だけ)・基準。
- 試した本数 n = 出した区間の数(前半・後半の点推定は数えない)。良さそうな物には「n 本の中の 1 本」を添える。
- 言葉: 区間が 0 をまたげば「差を確認できない」。それ以外の「確認」「有意」は書かない。

位置の決め(設計書 3.2)
- 発走前の位置: 今回より前の日の過去 5 走(窓の中・場と芝ダを問わない)の最初のコーナーの順位 ÷ 頭数 の平均(2 走以上)。
  レースの中で小さい順に並べ、前 = 順位 ≤ m/3、後ろ = > 2m/3(m = 位置の付いた馬の数)。
  位置の付いた馬が出走馬の 7 割未満のレースは除く(件数を出す)。
- 主: 前 − 後ろ の (3着内 − exp3)(発走前の位置)。正 = 前に行きそうな馬が市場の見込みより来る。
- 副: レース後の位置(最初のコーナー、class_front.corner_pos・group)の 前・後ろ の素の 3着内率と 前 − 後ろ
  (コースの前残りの性格。市場を越える量ではない)。地方は phase86 と並べる参考。
- 範囲ごとの基準: 場の全体 → 同じ地域の全場、東京の芝/ダ → 中央全場の同じ芝ダ、東京のコース → 中央全場の同じ芝ダ、
  地方のコース → 地方の全場。

この道具で決めた細部(設計書に書いていない所。結果を読む前に固定)
1. 過去走 = 同じ地域の窓の中の、その地域の場(中央 10 場・地方 14 場。帯広・海外は入らない)の芝・ダートのレースに
   出走した走(単勝オッズ > 0・馬番あり)。新馬・直線・レベル不明・5 頭未満など base_races で除くレースも過去走には入る。
   障害は入らない。窓の前の走は読めない(中央 2021-01 より前・地方 2023-10 より前)ので、窓の始めは位置の付く馬が少ない
   (前半・後半の除いた数を出す)。
2. 過去 5 走 = 今回より前の日の直近 5 走。そのうち最初のコーナーの順位のある走の「順位 ÷ そのレースの出走馬の数」を平均し、
   順位のある走が 2 走以上の馬に位置を付ける。順位の無い走(直線・中止・記録なし)も 5 走の枠を 1 つ使う。
3. 並べ方: (平均, 馬番) の小さい順に 1 から順位 r。前 = 3r ≤ m、後ろ = 3r > 2m(整数で比べる)。
4. 7 割: 10m < 7n のレースを除く(n = 出走馬)。ちょうど 7 割は残す。除いたレースは主・副とも使わない(同じレースの集合で並べる)。
5. 集計 = 範囲の中の前の馬すべての平均 − 後ろの馬すべての平均(馬で重みづけ。レースごとの差の平均ではない)。
   副(勝ち)= 前 − 後ろ の (勝ち − expw)。副(レース後)= 今回の最初のコーナーで 前(順位 ≤ 出走馬/3)・後ろ(> 2/3)の
   素の 3着内率の差(cf.group と同じ。今回の通過順の無い馬は前にも後ろにも入らない)。
6. コースを出すかは、共通の集合(7 割で除く前)のレース数 ≥ 100 で決める(gate・tough と並びをそろえる)。
   7 割で除いた後の数も counts と表に出す。
7. ブートストラップ: 地域ごとに 1 組の重み。場ごとにその場の開催日の数だけ開催日を引き直し(class_front_pt の Venue.boot と
   同じ振り方)、範囲はセル(場 × 芝ダ × 距離)の和、基準は全場の和。場・コース・基準・「場 − 基準」は同じ重みから出す。
   seed = 中央 20261116・地方 20261117。区間はパーセンタイル(2.5%・97.5%)。
8. 区間を出す物: 主・副(勝ち)の 2 つと、基準でない範囲の「場 − 基準」(主・副(勝ち)・副(レース後の 前 − 後ろ))。
   副(レース後の 前 − 後ろ)の値そのものは点推定だけ(本体の決め 11/16: 前の馬がいつも多く来るので区間を付けると
   見つけた物のように読めてしまう。n にも数えない)。
   n はこの区間の数を実際に数えた物。
9. 言葉: 0 をまたぐ → 「差を確認できない」。またがず、前半・後半の点推定が同じ符号 → 「残る」(設計書の文字どおり)。
   またがず前半・後半の符号がそろわない → 「半分で向きがそろわない」。
10. counts は着順・タイム・オッズの集計を出さない(今回のレースの結果は使わず、ha.load_races も呼ばない。読むのは
    過去走の通過順と、出走の判定(単勝オッズ > 0)だけ)。position_counts.json は地域ごとに書き足す
    (片方を数え直してももう片方は消えない)。run は両方の地域がそろっていなければ止まる。
11. 中央を読む前の守り: data/raw/jravan/keiba_jv.lock がある、または keiba_jv.db の更新時刻が 2026-11-16 21:00 より前なら、
    中央は止まって理由を出す(11/16 21:00 からの週次の更新が書くため)。
12. 地方の phase86(H045・H047)の数は md に「定義の違う参考」として並べる(予想の隊列で 前 対 中・後、
    市場の見込みの十分位でそろえた対照、2024-01〜2026-06)。

全場版(設計書 6 章、v1.2 2026-11-16 夜。--scope all)
- 場だけを広げる: 対象の場(targets)を地域の全場(中央 10 場 = cf.JRA_NAME、地方 14 場 = cf.NAR_NAME。帯広は入らない)に
  替えるだけで、窓・base・過去走・位置の付け方・7 割・群・市場の見込み・区間・seed・前半/後半の境・基準は 4 場の版と同じ。
  中央は各場の芝/ダも分ける(by_surface)。コースは各場の窓で 100 レース以上(今と同じ線)。足りないコースと盛岡の芝は数だけ。
- 範囲の名前と json のキーの作りは 4 場の版と同じ(「中央|札幌」「中央|札幌|芝」「中央|札幌|芝|1200」「地方|門別|ダート|1200」)。
  ブートストラップの重みは範囲の組に依らない(地域の全部のセルで 1 組)ので、4 場と重なる範囲の数字は 4 場の版と同じになる。
- 出力は reports/phase299_logs/all/(position_counts.json・position.json・position.md。フォルダが無ければ作る)。
  run は all/position.json があれば止まり、all/position_counts.json と件数・窓が合わなければ止まる。
- 前半か後半に使ったレースが無い範囲(京都は 2023-04 の再開で中央の前半が 0)は、半分の点推定が出ないので「残る」を判定せず
  「計算できない」とする(区間は窓の全体で出し、n にも数える)。区間が 0 をまたぐときは今までどおり「差を確認できない」。
  区間そのものが出ない「計算できない」とは、lo が None かで見分ける。4 場の版には半分の空いた範囲が無いので、4 場の言葉は変わらない。
- 試した本数 n は全場版の中で数える(4 場の版の n とは別)。phase86 の参考の表は 4 場の分だけ。
- 既定(--scope 4)の動き・出力の場所・n は変えない。

使い方(どれも本体のフォルダで):
  uv run python reports/phase299_logs/position.py counts [--region nar|jra|both] [--scope 4|all]
      件数・窓・除いた数だけ(何度でも)→ reports/phase299_logs/position_counts.json(--scope all は all/position_counts.json)
  uv run python reports/phase299_logs/position.py run [--scope 4|all]
      1 回だけ(position.json があれば止まる。counts と件数・窓が合わなければ止まる)→ position.json・position.md
      (--scope all は all/position.json・all/position.md。all/position.json があれば止まる)
  uv run python reports/phase299_logs/position.py selftest
      DB を使わず、作り物のレースで位置の付け方・7 割・主の向き・区間・前半/後半と、全場の形(場が多い・前半の無い場)を
      確かめる(標準出力だけ)
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # class_front のフォルダや scripts に __pycache__ を作らない

import argparse  # noqa: E402
import bisect  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402
from datetime import date as _date, datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import describe  # noqa: E402

OUT, REPORT, COUNTS = HERE / "position.json", HERE / "position.md", HERE / "position_counts.json"
ALL_DIR = HERE / "all"
# 範囲の組 → (run の json, md, counts.json)。"4" = 今の 4 場(既定)、"all" = 全場版(設計書 6 章)
FILES = {"4": (OUT, REPORT, COUNTS),
         "all": (ALL_DIR / "position.json", ALL_DIR / "position.md", ALL_DIR / "position_counts.json")}
DESIGN = {"4": "reports/phase299_venue_profile_design.md v1.0",
          "all": "reports/phase299_venue_profile_design.md v1.2 6 章(全場版)"}
JV_DB = ROOT / "keiba_jv.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_AFTER = datetime(2026, 11, 16, 21, 0)
N_PAST, MIN_PAST = 5, 2
SHARE_NUM, SHARE_DEN = 7, 10  # 位置の付いた馬が出走馬の 7 割未満(10m < 7n)のレースを除く
MIN_COURSE, N_BOOT = 100, 2000
SEED = {"jra": 20261116, "nar": 20261117}
REG = {
    "jra": {"tag": "中央", "codes": tuple(cf.JRA_NAME), "order": tuple(cf.JRA_NAME.values()), "targets": ("東京",),
            "split": "2023-01-01", "by_surface": True, "period": cf.PERIOD["jra"]},
    "nar": {"tag": "地方", "codes": tuple(cf.NAR_NAME), "order": tuple(cf.NAR_NAME.values()), "targets": ("盛岡", "水沢", "園田"),
            "split": "2025-03-01", "by_surface": False, "period": cf.PERIOD["nar"]},
}
# 1 範囲の和の並び: 発走前の 前・後ろ(頭数・3着内・exp3・勝ち・expw)と、レース後の 前・後ろ(頭数・3着内)
VALS = ("前 頭数", "前 3着内", "前 exp3", "前 勝ち", "前 expw", "後ろ 頭数", "後ろ 3着内", "後ろ exp3", "後ろ 勝ち", "後ろ expw",
        "レース後 前 頭数", "レース後 前 3着内", "レース後 後ろ 頭数", "レース後 後ろ 3着内")
QTY = ("main", "win", "post")
PH86_NOTE = ("phase86(reports/phase86_formation_market_design.md 5 章、phase86_logs/explore.json の matched.excess_top3): "
             "予想の隊列で前 対 中・後、市場の見込みの十分位でそろえた対照、2024-01〜2026-06、ポイント。定義が違うので並べるだけ。")
PH86 = {"地方|全場": (-1.46, -1.84, -1.09), "地方|盛岡": (-3.36, -5.18, -1.51), "地方|水沢": (-2.47, -3.97, -1.00),
        "地方|園田": (-0.61, -1.83, 0.54)}


def regs(scope: str) -> dict:
    """範囲の組ごとの地域の決め。"4" = REG そのまま(東京・盛岡・水沢・園田)、"all" = targets を地域の全場(order)に替えるだけ
    (設計書 6 章「場だけを広げる」。窓・境・芝ダの分け方・場の番号は REG と同じ)。"""
    if scope == "4":
        return REG
    return {region: {**rc, "targets": rc["order"]} for region, rc in REG.items()}


def rel(p: Path) -> str:
    """止めるときの名前(既定は今までどおり "position.json"、全場版は "all/position.json")。"""
    return p.relative_to(HERE).as_posix()


# ---- 守り ------------------------------------------------------------------------------------
def jra_guard() -> str | None:
    """中央を読む前の守り。止める理由か None(11/16 21:00 からの週次の更新が keiba_jv.db を書くため)。"""
    if JV_LOCK.exists():
        return f"{JV_LOCK.name} がある(keiba_jv.db の書き手が動いている)"
    if not JV_DB.exists():
        return "keiba_jv.db が無い"
    mt = datetime.fromtimestamp(JV_DB.stat().st_mtime)
    if mt < JV_AFTER:
        return f"keiba_jv.db の更新時刻 {mt:%Y-%m-%d %H:%M} が {JV_AFTER:%Y-%m-%d %H:%M} より前(週次の更新がまだ)"
    return None


def jsonable(x):
    """JSON を往復した形(counts.json と比べるため。タプルはリストに、キーは文字列に)。"""
    return json.loads(json.dumps(x, ensure_ascii=False))


# ---- 発走前の位置(着順を読まない) ----------------------------------------------------------------
def build_history(race_rows, entry_rows, codes: set) -> tuple[dict, dict]:
    """過去走の索引: 馬 → (日の並び, 値の並び)。値 = 最初のコーナーの順位 ÷ そのレースの出走馬の数(順位が無い・直線は None)。

    race_rows = (race_id, date, track_code, surface, direction)、entry_rows = (race_id, horse_id, horse_number, win_odds, passing_order)。
    """
    ok = {rid: (d, direc == "直") for rid, d, tc, surf, direc in race_rows
          if d and tc in codes and surf in ("芝", "ダート")}
    starters = defaultdict(list)
    for rid, hid, num, odds, pas in entry_rows:
        if rid in ok and odds and odds > 0 and hid and num:
            starters[rid].append((hid, cf.corner_pos(pas)[0]))
    runs = defaultdict(list)
    n_val = n_zero = n_over = 0
    for rid, rs in starters.items():
        d, straight = ok[rid]
        n = len(rs)
        for hid, p in rs:
            v = None if (straight or p is None) else p / n
            if v is not None:
                n_val += 1
                n_zero += p == 0  # 数字の素性の見張り(0 は前の群に寄る)
                n_over += p > n
            runs[hid].append((d, rid, v))
    hist = {}
    for hid, lst in runs.items():
        lst.sort(key=lambda t: (t[0], t[1]))
        hist[hid] = ([t[0] for t in lst], [t[2] for t in lst])
    summary = {"races": len(starters), "horses": len(hist), "horse_runs": sum(len(v[0]) for v in hist.values()),
               "with_corner": n_val, "corner_zero": n_zero, "corner_over_n": n_over}
    return hist, summary


def pre_value(h: tuple[list, list] | None, date: str) -> float | None:
    """今回より前の日の直近 5 走のうち、順位のある走の値の平均(2 走以上)。足りなければ None。"""
    if h is None:
        return None
    dates, vals = h
    i = bisect.bisect_left(dates, date)  # 同じ日の走は入らない
    v = [x for x in vals[max(0, i - N_PAST):i] if x is not None]
    return sum(v) / len(v) if len(v) >= MIN_PAST else None


def groups_of(vals: dict[int, float | None]) -> dict[int, int]:
    """馬番 → 0 = 前(3r ≤ m)・1 = 中・2 = 後ろ(3r > 2m)・-1 = 位置なし。並びは (平均, 馬番) の小さい順。"""
    have = sorted((v, num) for num, v in vals.items() if v is not None)
    m = len(have)
    g = {num: -1 for num in vals}
    for r, (_, num) in enumerate(have, start=1):
        g[num] = 0 if 3 * r <= m else (2 if 3 * r > 2 * m else 1)
    return g


def race_position(runners: list[tuple[str, int]], date: str, hist: dict) -> dict:
    """1 レースの発走前の位置。runners = (horse_id, 馬番)。used = 位置の付いた馬が出走馬の 7 割以上。"""
    vals = {num: pre_value(hist.get(hid), date) for hid, num in runners}
    n, m = len(vals), sum(v is not None for v in vals.values())
    return {"n": n, "m": m, "used": SHARE_DEN * m >= SHARE_NUM * n, "groups": groups_of(vals)}


def positions(base: dict, race_rows, entry_rows, codes: set) -> tuple[dict, dict]:
    """base(base_races の形)の全レースの発走前の位置と、過去走の数。"""
    hist, past = build_history(race_rows, entry_rows, codes)
    runners = defaultdict(list)
    for rid, hid, num, odds, _ in entry_rows:
        if rid in base and odds and odds > 0 and hid and num:
            runners[rid].append((hid, int(num)))
    pre = {}
    for rid, b in base.items():
        rs = runners.get(rid, [])
        if sorted(n for _, n in rs) != b["numbers"]:
            raise SystemExit(f"出走馬が base_races と合わない: {rid}")
        pre[rid] = race_position(rs, b["date"], hist)
    return pre, past


def collect(conn, region: str) -> dict:
    """窓の DB(メモリ)から、着順を読まずに base・発走前の位置・数だけの物を作る。counts と run で同じ物。"""
    rc = REG[region]
    base, skip0 = cf.base_races(conn, region)
    race_rows = conn.execute("SELECT race_id, date, track_code, surface, direction FROM races").fetchall()
    entry_rows = conn.execute("SELECT race_id, horse_id, horse_number, win_odds, passing_order FROM entries").fetchall()
    pre, past = positions(base, race_rows, entry_rows, set(rc["codes"]))
    only = {}
    if region == "nar":
        only["地方|盛岡|芝"] = conn.execute("SELECT count(*) FROM races WHERE track_code = '35' AND surface = '芝'").fetchone()[0]
    return {"base": base, "skip0": skip0, "past": past, "pre": pre, "only": only}


# ---- 範囲 ------------------------------------------------------------------------------------
def scope_keys(rc: dict, venue: str, surface: str, distance) -> list[str]:
    t = rc["tag"]
    keys = [f"{t}|全場"] + ([f"{t}|全場|{surface}"] if rc["by_surface"] else [])
    if venue in rc["targets"]:
        keys.append(f"{t}|{venue}")
        if rc["by_surface"]:
            keys.append(f"{t}|{venue}|{surface}")
        keys.append(f"{t}|{venue}|{surface}|{distance}")
    return keys


def is_course(key: str) -> bool:
    return key.count("|") == 3


def base_of(rc: dict, key: str) -> str | None:
    """範囲の基準: 場 → 地域の全場、芝ダ・中央のコース → 中央全場の同じ芝ダ、地方のコース → 地方の全場。基準そのものは None。"""
    parts = key.split("|")
    if parts[1] == "全場":
        return None
    if rc["by_surface"] and len(parts) >= 3:
        return f"{parts[0]}|全場|{parts[2]}"
    return f"{parts[0]}|全場"


def order_key(rc: dict, key: str) -> tuple:
    parts = key.split("|")
    vi = -1 if parts[1] == "全場" else rc["targets"].index(parts[1])
    si = {"芝": 1, "ダート": 2}.get(parts[2], 3) if len(parts) > 2 else 0
    dist = parts[3] if len(parts) > 3 else ""
    return (vi, len(parts) == 4, si, int(dist) if dist.isdigit() else -1, key)


def scope_counts(rc: dict, base: dict, pre: dict) -> dict:
    """範囲ごとのレース数・7 割で除いた数(前半・後半)・発走前の位置の頭数(着順を読まない)。"""
    acc: dict = defaultdict(Counter)
    for rid, b in base.items():
        p = pre[rid]
        h = "前半" if b["date"] < rc["split"] else "後半"
        g = Counter(p["groups"].values())
        for k in scope_keys(rc, b["venue"], b["surface"], b["distance"]):
            c = acc[k]
            c["races"] += 1
            c[f"{h} races"] += 1
            c["runners"] += p["n"]
            c["with_pos"] += p["m"]
            if p["used"]:
                c["used"] += 1
                c[f"{h} used"] += 1
                for gv, name in ((0, "front"), (1, "mid"), (2, "back"), (-1, "unknown")):
                    c[name] += g[gv]
    out = {}
    for k in sorted(acc, key=lambda x: order_key(rc, x)):
        c = acc[k]
        out[k] = {"races": c["races"], "used": c["used"], "excluded": c["races"] - c["used"],
                  **{h: {"races": c[f"{h} races"], "used": c[f"{h} used"], "excluded": c[f"{h} races"] - c[f"{h} used"]}
                     for h in ("前半", "後半")},
                  "runners": c["runners"], "with_pos": c["with_pos"],
                  "pos_share": round(c["with_pos"] / c["runners"], 3) if c["runners"] else None,
                  "heads_used": {"front": c["front"], "mid": c["mid"], "back": c["back"], "unknown": c["unknown"]},
                  "shown": bool(c["races"] >= MIN_COURSE) if is_course(k) else bool(c["used"] > 0)}
    return out


def count_record(conn, rc: dict, col: dict) -> dict:
    """counts.json に書き、run で突き合わせる部分(HEAD・時刻・出どころは含めない)。rc = regs(scope) の地域の決め
    (範囲の組で変わるのは scopes だけ。collect は範囲の組に依らない)。"""
    return jsonable({"period": rc["period"], "split": rc["split"], "window": describe(conn, *rc["period"]),
                     "base_races": len(col["base"]), "base_skip": dict(col["skip0"]), "past_runs": col["past"],
                     "scopes": scope_counts(rc, col["base"], col["pre"]), "count_only": col["only"]})


# ---- 集計(純粋な関数。run と selftest で同じ物) --------------------------------------------------
def build_rows(base: dict, pre: dict, races: list, pas: dict) -> tuple[list[tuple], Counter]:
    """7 割を満たすレースの 1 頭 1 行(場, 日, 芝ダ, 距離, 発走前の群, レース後の群, 3着内, 勝ち, exp3, expw)。"""
    rows, skip, seen = [], Counter(), set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        if sorted(x.number for x in r.runners) != b["numbers"]:
            skip["出走馬が counts と違う"] += 1
            continue
        p = pre[r.race_id]
        if not p["used"]:
            skip["7 割未満で除いた"] += 1
            continue
        skip["使ったレース"] += 1
        n = len(r.runners)
        for x in r.runners:
            post = cf.group(cf.corner_pos(pas.get((r.race_id, x.number)))[0], n)
            rows.append((b["venue"], b["date"], b["surface"], b["distance"], p["groups"][x.number], post,
                         float(x.top3), float(x.win), float(x.exp3), float(x.expw)))
    skip["counts にあり load_races に無い"] = len(set(base) - seen)
    return rows, skip


class Cube:
    """[開催日ブロック, セル(場 × 芝ダ × 距離), VALS] の和と、場ごとに開催日を振るブートストラップ。"""

    def __init__(self, rows: list[tuple], order: tuple, split: str):
        vi = {v: i for i, v in enumerate(order)}
        blocks = sorted({(vi[r[0]], r[1]) for r in rows})
        cells = sorted({(r[0], r[2], r[3]) for r in rows}, key=lambda c: (vi[c[0]], c[1], str(c[2])))
        bi, ci = {b: i for i, b in enumerate(blocks)}, {c: i for i, c in enumerate(cells)}
        self.nb, self.nc, self.cells, self.n_venues = len(blocks), len(cells), cells, len(order)
        self.block_venue = np.array([b[0] for b in blocks], dtype=np.int64)
        self.block_half = np.array([int(b[1] >= split) for b in blocks], dtype=np.int64)
        idx = np.array([bi[(vi[r[0]], r[1])] * self.nc + ci[(r[0], r[2], r[3])] for r in rows], dtype=np.int64)
        pre = np.array([r[4] for r in rows], dtype=np.int64)
        post = np.array([r[5] for r in rows], dtype=np.int64)
        top3, win, e3, ew = (np.array([r[k] for r in rows], dtype=float) for k in (6, 7, 8, 9))
        cols = []
        for gv in (0, 2):
            s = (pre == gv).astype(float)
            cols += [s, s * top3, s * e3, s * win, s * ew]
        for gv in (0, 2):
            s = (post == gv).astype(float)
            cols += [s, s * top3]
        self.X = np.stack([np.bincount(idx, weights=w, minlength=self.nb * self.nc) for w in cols],
                          axis=-1).reshape(self.nb, self.nc, len(VALS))

    def boot(self, seed: int) -> np.ndarray:
        """[N_BOOT, セル, VALS]。場ごとに、その場の開催日の数だけ開催日を引き直す(基準は全場の和で同じ重み)。"""
        rng = np.random.default_rng(seed)
        W = np.zeros((N_BOOT, self.nb))
        for v in range(self.n_venues):
            cols = np.flatnonzero(self.block_venue == v)
            if len(cols):
                W[:, cols] = rng.multinomial(len(cols), np.full(len(cols), 1.0 / len(cols)), size=N_BOOT)
        return (W @ self.X.reshape(self.nb, -1)).reshape(N_BOOT, self.nc, len(VALS))


def cell_mask(cells: list[tuple], key: str) -> np.ndarray:
    parts = key.split("|")
    venue = None if parts[1] == "全場" else parts[1]
    surf = parts[2] if len(parts) > 2 else None
    dist = parts[3] if len(parts) > 3 else None
    return np.array([(venue is None or c[0] == venue) and (surf is None or c[1] == surf) and (dist is None or str(c[2]) == dist)
                     for c in cells], dtype=bool)


def qty(S: np.ndarray, q: str) -> np.ndarray:
    """S [..., VALS] → 量(割合)。main = 前 − 後ろ の (3着内 − exp3)、win = 同 (勝ち − expw)、post = レース後の 前 − 後ろ の 3着内率。"""
    with np.errstate(divide="ignore", invalid="ignore"):
        if q == "main":
            return (S[..., 1] - S[..., 2]) / S[..., 0] - (S[..., 6] - S[..., 7]) / S[..., 5]
        if q == "win":
            return (S[..., 3] - S[..., 4]) / S[..., 0] - (S[..., 8] - S[..., 9]) / S[..., 5]
        return S[..., 11] / S[..., 10] - S[..., 13] / S[..., 12]


def pt(x) -> float | None:
    x = float(x)
    return round(x * 100, 2) if np.isfinite(x) else None


def word(est: float, lo: float, hi: float, halves: list[float]) -> str:
    if not all(np.isfinite(x) for x in (est, lo, hi)):
        return "計算できない"
    if lo <= 0 <= hi:
        return "差を確認できない"
    if not all(np.isfinite(x) for x in halves):
        # 全場版(設計書 6 章): 前半か後半に使ったレースが無い範囲(京都の前半など)は「残る」を判定しない。
        # 区間は窓の全体で出ているので、区間の出ない「計算できない」とは lo が None かで見分ける。
        return "計算できない"
    s = [np.sign(x) if np.isfinite(x) else 0.0 for x in halves]
    if s[0] == s[1] != 0:
        return "残る"
    return "半分で向きがそろわない"


def interval(est, boot: np.ndarray, halves: list) -> dict:
    ok = boot[np.isfinite(boot)]
    if len(ok):
        lo, hi = (float(x) for x in np.percentile(ok, [2.5, 97.5]))
    else:
        lo = hi = float("nan")
    est, halves = float(est), [float(h) for h in halves]
    return {"est": pt(est), "lo": pt(lo), "hi": pt(hi), "half": [pt(h) for h in halves],
            "word": word(est, lo, hi, halves), "boot_nan": int(boot.size - ok.size)}


def side(T: np.ndarray, i: int) -> dict:
    c = float(T[i])
    if c <= 0:
        return {"horses": 0}
    return {"horses": int(round(c)), "top3": round(float(T[i + 1]) / c * 100, 1), "exp3": round(float(T[i + 2]) / c * 100, 1),
            "win": round(float(T[i + 3]) / c * 100, 1), "expw": round(float(T[i + 4]) / c * 100, 1)}


def rate(a: float, c: float) -> dict:
    return {"horses": int(round(float(c))), "top3": round(float(a) / float(c) * 100, 1) if c > 0 else None}


def analyze(rc: dict, rows: list[tuple], scnt: dict, seed: int) -> dict:
    """範囲ごとの主・副・区間・前半/後半・場 − 基準(scnt = scope_counts の形。shown の範囲だけ)。"""
    cube = Cube(rows, rc["order"], rc["split"])
    B = cube.boot(seed)
    tot = cube.X.sum(axis=0)
    halves = [cube.X[cube.block_half == h].sum(axis=0) for h in (0, 1)]
    nblk = cube.X.sum(axis=2)
    agg = {}
    for key, c in scnt.items():
        if c["shown"]:
            cm = cell_mask(cube.cells, key)
            agg[key] = (tot[cm].sum(axis=0), [h[cm].sum(axis=0) for h in halves], B[:, cm].sum(axis=1),
                        int((nblk[:, cm].sum(axis=1) > 0).sum()))
    out = {}
    for key, (T, H, Bs, nb) in agg.items():
        c = scnt[key]
        bkey = base_of(rc, key)
        rec = {"races": c["races"], "used": c["used"], "base": bkey, "blocks": nb,
               "excluded": {"前半": c["前半"], "後半": c["後半"]}, "pos_share": c["pos_share"],
               "front": side(T, 0), "back": side(T, 5), "post_rate": {"front": rate(T[11], T[10]), "back": rate(T[13], T[12])}}
        for q in QTY:
            rec[q] = interval(qty(T, q), qty(Bs, q), [qty(h, q) for h in H])
        # 本体の決め(11/16): レース後の 前 − 後ろ の素の 3着内率は前の馬がいつも多く来るので、値そのものは点推定だけ
        # (区間・言葉・n に入れない)。場の性格の比べは post_vs_base(区間あり)で見る。
        rec["post"] = {"est": rec["post"]["est"], "lo": None, "hi": None, "half": rec["post"]["half"],
                       "word": "点推定だけ", "boot_nan": 0}
        if bkey is not None:
            Tb, Hb, Bb, _ = agg[bkey]
            for q in QTY:
                rec[f"{q}_vs_base"] = interval(qty(T, q) - qty(Tb, q), qty(Bs, q) - qty(Bb, q),
                                               [qty(h, q) - qty(hb, q) for h, hb in zip(H, Hb)])
        out[key] = rec
    return out


def n_intervals(res: dict) -> int:
    """出した区間の数(前半・後半の点推定は数えない)。"""
    return sum(1 for reg in res["regions"].values() for s in reg["scopes"].values() for v in s.values()
               if isinstance(v, dict) and "lo" in v and v["lo"] is not None)


def count_only(rec: dict) -> dict:
    out = {k: {"races": v["races"], "used": v["used"]} for k, v in rec["scopes"].items() if not v["shown"]}
    out.update({k: {"races": v, "used": None} for k, v in rec["count_only"].items()})
    return out


# ---- counts ------------------------------------------------------------------------------------
def counts(which: str, scope: str = "4") -> int:
    regions = ("nar", "jra") if which == "both" else (which,)
    cpath, rcs = FILES[scope][2], regs(scope)
    data = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
    stopped = 0
    for region in regions:
        if region == "jra":
            why = jra_guard()
            if why:
                print(f"中央は止める: {why}")
                stopped += 1
                continue
        conn, src = cf.load(region)
        col = collect(conn, region)
        rec = count_record(conn, rcs[region], col)
        conn.close()
        data[region] = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "source": jsonable(src),
                        **rec}
        cpath.parent.mkdir(parents=True, exist_ok=True)  # 全場版の all/ が無ければ作る(既定は HERE なので何もしない)
        cpath.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        show_counts(region, data[region])
    return 1 if stopped else 0


def show_counts(region: str, x: dict) -> None:
    p = x["past_runs"]
    print(f"{region}: 窓 {x['window']['min_date']}〜{x['window']['max_date']} base のレース {x['base_races']} "
          f"除いた {x['base_skip']}")
    print(f"  過去走: レース {p['races']} 馬 {p['horses']} 走 {p['horse_runs']} 最初のコーナーの順位あり {p['with_corner']}"
          f"(うち順位 0 が {p['corner_zero']}・出走馬の数より大きい {p['corner_over_n']})")
    for k, s in x["scopes"].items():
        if is_course(k) and not s["shown"]:
            continue
        h = s["heads_used"]
        print(f"  {k}: レース {s['races']} 使った {s['used']} 7割で除いた {s['excluded']}"
              f"(前半 {s['前半']['excluded']}/{s['前半']['races']}・後半 {s['後半']['excluded']}/{s['後半']['races']})"
              f" 位置の付いた馬 {s['pos_share']} 前 {h['front']} 中 {h['mid']} 後ろ {h['back']} 不明 {h['unknown']}")
    co = [f"{k} {v['races']}" for k, v in x["scopes"].items() if is_course(k) and not v["shown"]]
    print(f"  数だけのコース: {co} / ほか {x['count_only']}")


# ---- run ---------------------------------------------------------------------------------------
def run(scope: str = "4") -> dict:
    out, report_path, cpath = FILES[scope]
    rcs = regs(scope)
    opt = "" if scope == "4" else f" --scope {scope}"
    if out.exists():
        raise SystemExit(f"{rel(out)} があるので止める(1 回だけ)")
    why = jra_guard()
    if why:
        raise SystemExit(f"中央の守りで止める: {why}")
    if not cpath.exists():
        raise SystemExit(f"{rel(cpath)} が無い(counts{opt} を先に)")
    cnt = json.loads(cpath.read_text(encoding="utf-8"))
    for region in rcs:
        if region not in cnt:
            raise SystemExit(f"{rel(cpath)} に {region} が無い(counts --region {region}{opt} を先に)")
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"),
                          "design": DESIGN[scope], "n_boot": N_BOOT, "seed": SEED,
                          "min_course": MIN_COURSE, "n_past": N_PAST, "min_past": MIN_PAST, "share": f"{SHARE_NUM}/{SHARE_DEN}",
                          "phase86_ref": {"note": PH86_NOTE, "values": PH86}},
                 "regions": {}}
    for region, rc in rcs.items():
        conn, src = cf.load(region)
        col = collect(conn, region)
        rec = count_record(conn, rc, col)
        diff = [k for k in rec if rec[k] != cnt[region].get(k)]
        if diff:
            conn.close()
            raise SystemExit(f"{region}: counts と件数・窓が合わない {diff}(counts{opt} を作り直してから)")
        races = ha.load_races(conn, end=rc["period"][1])
        if region == "jra":
            mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
        else:
            races = [r for r in races if r.surface == "ダート" and r.track != "65"]
            mk = ha.market(races, fit_period=le.NAR_FIT)
        pas = {(rid, int(n)): p for rid, n, p in conn.execute(
            "SELECT race_id, horse_number, passing_order FROM entries WHERE horse_number IS NOT NULL")}
        conn.close()
        rows, skip = build_rows(col["base"], col["pre"], races, pas)
        del races, pas
        if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
            raise SystemExit(f"{region}: load_races と counts の食い違い {dict(skip)}")
        if skip["使ったレース"] != rec["scopes"][f"{rc['tag']}|全場"]["used"]:
            raise SystemExit(f"{region}: 使ったレースの数が counts と違う {dict(skip)}")
        res["regions"][region] = {"tag": rc["tag"], "period": rc["period"], "split": rc["split"], "source": jsonable(src),
                                  "window": rec["window"], "counts_commit": cnt[region]["commit"], "market": jsonable(mk),
                                  "skip_run": dict(skip), "horse_rows": len(rows),
                                  "scopes": analyze(rc, rows, rec["scopes"], SEED[region]), "count_only": count_only(rec)}
        del rows, col
    res["meta"]["n_tried"] = n_intervals(res)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    md = report(res, scope)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    report_path.write_text(md, encoding="utf-8")
    print(f"{rel(out)} sha256 {hashlib.sha256(out.read_bytes()).hexdigest()[:12]} n = {res['meta']['n_tried']}")
    return res


# ---- 報告の表 ---------------------------------------------------------------------------------
def label(key: str) -> str:
    parts = key.split("|")
    if len(parts) == 4:
        return f"{parts[0]} {parts[1]} {parts[2]} {parts[3]}m"
    return " ".join(parts)


def f_iv(r: dict | None, n: int) -> str:
    if not r:
        return "—"
    if r["est"] is None:
        return "計算できない"
    w = f"残る({n} 本の中の 1 本)" if r["word"] == "残る" else r["word"]
    if r["lo"] is None:
        return f"{r['est']:+.2f} {w}"
    return f"{r['est']:+.2f} [{r['lo']:+.2f}, {r['hi']:+.2f}] {w}"


def f_half(r: dict | None) -> str:
    if not r:
        return "—"
    return " / ".join("—" if x is None else f"{x:+.2f}" for x in r["half"])


def f_side(x: dict) -> str:
    if not x.get("horses"):
        return "—"
    return f"{x['exp3']:.1f}→{x['top3']:.1f}%({x['horses']:,} 頭)"


def f_post(s: dict) -> str:
    f, b = s["post_rate"]["front"], s["post_rate"]["back"]
    g = lambda x: "—" if x["top3"] is None else f"{x['top3']:.1f}%"  # noqa: E731
    return f"{g(f)} / {g(b)}"


def report(res: dict, scope: str = "4") -> str:
    n = res["meta"]["n_tried"]
    rgs = res["regions"]
    title = "# phase299 場のカルテ — 位置" if scope == "4" else "# phase299 場のカルテ(全場版)— 位置"
    surf_line = "東京の芝/ダ・コース" if scope == "4" else "中央の各場の芝/ダ・コース"
    # 前半か後半に使ったレースが無く、区間だけ出た範囲(全場版の京都など)があるときだけ、言葉の意味を 1 行足す
    gap = any(isinstance(v, dict) and v.get("lo") is not None and None in v.get("half", [])
              for r in rgs.values() for s in r["scopes"].values() for v in s.values())
    L = [title + "(前に行きそうな馬は市場の見込みより来るか)", "",
         "・".join(f"{r['tag']} {r['period'][0]}〜{r['period'][1]}" for r in rgs.values())
         + f"。記述で、出した区間は {n} 本(どの数字もこの {n} 本の中の 1 本)。", "",
         "- 発走前の位置 = 今回より前の日の過去 5 走(同じ地域の窓の中)の最初のコーナーの順位 ÷ 頭数 の平均(2 走以上)。"
         "レースの中で前 1/3・後ろ 1/3。位置の付いた馬が出走馬の 7 割未満のレースは除いた(窓の始めは過去走が少ない)。",
         "- 主 = 前 − 後ろ の(3着内 − 市場の見込み)、ポイント。正 = 前に行きそうな馬が市場の見込みより来る。",
         "- [ ] は開催日(場 × 日)で振った 95% 区間(2,000 回)。「残る」= 区間が 0 をまたがず、前半・後半も同じ向き。"]
    if gap:
        L.append("- 区間の後ろの「計算できない」= 前半か後半に使ったレースが無く、「残る」を判定しない範囲(区間は窓の全体で出した)。")
    L += [f"- 場 − 基準の基準: 場の全体 → 同じ地域の全場、{surf_line} → 中央全場の同じ芝ダ、地方のコース → 地方の全場。",
          "- 前半 / 後半の境: " + "・".join(f"{r['tag']} {r['split']} から後半" for r in rgs.values()) + "。", "",
          "## 主(発走前の位置)", "",
          "| 範囲 | レース 使った/窓 | 前 見込み→実際 | 後ろ 見込み→実際 | 前 − 後ろ | 前半 / 後半 | 場 − 基準 | 場 − 基準 前半 / 後半 |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rgs.values():
        for key, s in r["scopes"].items():
            vb = s.get("main_vs_base")
            L.append(f"| {label(key)} | {s['used']:,}/{s['races']:,} | {f_side(s['front'])} | {f_side(s['back'])} | "
                     f"{f_iv(s['main'], n)} | {f_half(s['main'])} | {f_iv(vb, n)} | {f_half(vb)} |")
    L += ["", "## 副", "",
          "- 勝ち = 前 − 後ろ の(勝ち − 勝ちの見込み)、発走前の位置で。",
          "- レース後 = 今回の最初のコーナーで前 1/3・後ろ 1/3 にいた馬の素の 3着内率(コースの前残りの性格。市場を越える量ではない)。", "",
          "| 範囲 | 勝ち 前 − 後ろ | 勝ち 場 − 基準 | レース後 前 / 後ろ | レース後 前 − 後ろ | 前半 / 後半 | レース後 場 − 基準 |",
          "|---|---|---|---|---|---|---|"]
    for r in rgs.values():
        for key, s in r["scopes"].items():
            L.append(f"| {label(key)} | {f_iv(s['win'], n)} | {f_iv(s.get('win_vs_base'), n)} | {f_post(s)} | "
                     f"{f_iv(s['post'], n)} | {f_half(s['post'])} | {f_iv(s.get('post_vs_base'), n)} |")
    L += ["", "## 7 割で除いたレース", "",
          "| 範囲 | 窓のレース | 使った | 前半 除いた/窓 | 後半 除いた/窓 | 位置の付いた馬 |", "|---|---|---|---|---|---|"]
    for r in rgs.values():
        for key, s in r["scopes"].items():
            e = s["excluded"]
            share = "—" if s["pos_share"] is None else f"{s['pos_share']:.1%}"
            L.append(f"| {label(key)} | {s['races']:,} | {s['used']:,} | {e['前半']['excluded']:,}/{e['前半']['races']:,} | "
                     f"{e['後半']['excluded']:,}/{e['後半']['races']:,} | {share} |")
    if any(r["tag"] == "地方" for r in rgs.values()):
        L += ["", "## 参考: phase86(地方・定義が違う)", "", PH86_NOTE, "", "| 範囲 | phase86 前 対 中・後 |", "|---|---|"]
        for key, (e, lo, hi) in PH86.items():
            L.append(f"| {label(key)} | {e:+.2f} [{lo:+.2f}, {hi:+.2f}] |")
    L += ["", "## 数だけ(100 レース未満のコース・盛岡の芝)", "", "| 範囲 | 窓のレース | 7 割の後 |", "|---|---|---|"]
    for r in rgs.values():
        for key, c in r["count_only"].items():
            L.append(f"| {label(key)} | {c['races']:,} | {'—' if c['used'] is None else format(c['used'], ',')} |")
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) ---------------------------------------------------------------------
TEST_REG = {"tag": "試し", "codes": ("甲", "乙"), "order": ("甲", "乙"), "targets": ("甲",), "split": "2030-04-11",
            "by_surface": False, "period": ("2030-01-01", "2030-07-19")}
# 全場版の形: 4 場を全部 targets に・芝ダを分ける(中央の形)。丁は split の後だけ開催(京都の 2023-04 の再開の形)
TEST_ALL = {"tag": "試し", "codes": ("甲", "乙", "丙", "丁"), "order": ("甲", "乙", "丙", "丁"), "targets": ("甲", "乙", "丙", "丁"),
            "split": "2030-04-11", "by_surface": True, "period": ("2030-01-01", "2030-07-19")}
TEST_LATE = {"丁": 120}  # 丁の最初の日 = 2030-05-01(split 2030-04-11 の後)


def synth_world(seed: int, venues: tuple = ("甲", "乙"), late: dict | None = None,
                turf: bool = False) -> tuple[list, list, dict]:
    """作り物の窓: 場 × 200 日 × 5 レース。馬ごとの脚質で最初のコーナーの順位が決まる。初日 400 頭、毎日 5 頭が加わる。

    late = 場 → 最初の日(その日より前は開催なし)、turf = 各日の 0・1 レース目を芝にする(全場版の試し)。
    既定(2 場・late なし・ダートだけ)は今までと同じ乱数の引き方。"""
    rng = np.random.default_rng(seed)
    style, pool = {}, []
    race_rows, entry_rows, base = [], [], {}
    start = _date(2030, 1, 1)
    for day in range(200):
        d = (start + timedelta(days=day)).isoformat()
        for _ in range(400 if day == 0 else 5):
            h = f"h{len(pool)}"
            style[h] = float(rng.random())
            pool.append(h)
        avail = [pool[i] for i in rng.permutation(len(pool))]
        for venue in venues:
            if late and day < late.get(venue, 0):
                continue
            for k in range(5):
                n = int(rng.integers(9, 15))
                hs, avail = avail[:n], avail[n:]
                rid = f"{d}-{venue}-{k}"
                dist = 1800 if (k == 4 and day % 10 == 0) else (1200 if k % 2 == 0 else 1400)
                surf = "芝" if (turf and k < 2) else "ダート"
                race_rows.append((rid, d, venue, surf, "右"))
                order = np.argsort(np.array([style[h] for h in hs]) + rng.normal(0.0, 0.2, n))
                pos = np.empty(n, dtype=int)
                pos[order] = np.arange(1, n + 1)
                for i, h in enumerate(hs):
                    entry_rows.append((rid, h, i + 1, 5.0, f"{pos[i]}-{pos[i]}"))
                base[rid] = {"venue": venue, "date": d, "surface": surf, "distance": dist, "level": "-", "n": n,
                             "numbers": list(range(1, n + 1))}
    return race_rows, entry_rows, base


def synth_races(base: dict, pre: dict, entry_rows: list, plant: float, seed: int) -> list:
    """結果を作る: 3着内の確率 = 3/n(発走前の前の馬だけ + plant)、勝ちは 3着内の 1/3。見込み exp3 = 3/n・expw = 1/n。"""
    rng = np.random.default_rng(seed)
    hid = {(rid, num): h for rid, h, num, _, _ in entry_rows}
    races = []
    for rid, b in sorted(base.items(), key=lambda kv: (kv[1]["date"], kv[0])):
        n = b["n"]
        runners = []
        for num in b["numbers"]:
            g = pre[rid]["groups"][num]
            top3 = rng.random() < 3.0 / n + (plant if g == 0 else 0.0)
            win = bool(top3 and rng.random() < 1.0 / 3.0)
            x = ha.Runner(hid[(rid, num)], num, 1 if win else (2 if top3 else 9), None, None, None, 5.0)
            x.exp3, x.expw = 3.0 / n, 1.0 / n
            runners.append(x)
        races.append(ha.RaceRec(rid, b["date"], b["venue"], b["surface"], b["distance"], None, runners))
    return races


def synth_res(plant: float, seed: int, rc: dict = TEST_REG, late: dict | None = None,
              turf: bool = False) -> tuple[dict, dict]:
    race_rows, entry_rows, base = synth_world(seed, rc["order"], late, turf)
    pre, past = positions(base, race_rows, entry_rows, set(rc["codes"]))
    scnt = jsonable(scope_counts(rc, base, pre))
    pas = {(rid, num): p for rid, _, num, _, p in entry_rows}
    rows, skip = build_rows(base, pre, synth_races(base, pre, entry_rows, plant, seed + 1), pas)
    rec = {"scopes": scnt, "count_only": {}}
    reg = {"tag": rc["tag"], "period": rc["period"], "split": rc["split"], "skip_run": dict(skip),
           "scopes": analyze(rc, rows, scnt, seed + 2), "count_only": count_only(rec)}
    res = {"meta": {}, "regions": {"test": reg}}
    res["meta"]["n_tried"] = n_intervals(res)
    return res, {"scnt": scnt, "past": past, "skip": skip, "base": base, "pre": pre, "race_rows": race_rows,
                 "entry_rows": entry_rows, "rows": rows}


def selftest() -> int:
    fails: list[str] = []

    def check(name: str, ok: bool, info: str = "") -> None:
        print(("OK  " if ok else "NG  ") + name + (f"  ({info})" if info else ""))
        if not ok:
            fails.append(name)

    # 1. 並べ方: (平均, 馬番) の順、位置なしは -1
    g = groups_of({1: 0.5, 2: 0.2, 3: 0.2, 4: None, 5: 0.9, 6: 0.1, 7: 0.7})
    check("同じ平均は馬番の小さい方が前・m = 6 で前 2・後ろ 2", g == {6: 0, 2: 0, 3: 1, 1: 1, 7: 2, 5: 2, 4: -1}, str(g))
    # 2. 過去 5 走
    ds = [f"2030-01-0{i}" for i in range(1, 8)]
    check("直近 5 走だけを使う", abs(pre_value((ds, [0.9, 0.9, 0.1, 0.1, 0.1, 0.1, 0.1]), "2030-01-09") - 0.1) < 1e-12)
    check("過去 1 走の馬は位置なし", pre_value((["2030-01-01"], [0.3]), "2030-01-09") is None)
    check("順位のある走が 1 走だけなら位置なし", pre_value((["2030-01-01", "2030-01-02"], [0.2, None]), "2030-01-09") is None)
    check("同じ日・後の日の走は入らない", pre_value((["2030-01-05", "2030-01-09", "2030-01-10"], [0.4, 0.6, 0.8]), "2030-01-09") is None)
    v = pre_value((ds[:6], [0.2, 0.2, None, None, None, 0.8]), "2030-01-09")
    check("順位の無い走も 5 走の枠を使う", v is not None and abs(v - 0.5) < 1e-12, str(v))
    # 3. 7 割の境目
    rs = [(f"x{i}", i + 1) for i in range(10)]
    h7 = {f"x{i}": (["2030-01-01", "2030-01-02"], [0.05 * i, 0.05 * i]) for i in range(7)}
    h6 = {k: v for k, v in h7.items() if k != "x6"}
    p7, p6 = race_position(rs, "2030-02-01", h7), race_position(rs, "2030-02-01", h6)
    check("ちょうど 7 割(10 頭中 7 頭)は残す", p7["used"] and p7["m"] == 7)
    check("7 割未満(10 頭中 6 頭)は除く", (not p6["used"]) and p6["m"] == 6)
    # 4. 今回の通過順を使わない: 初めて走る馬は位置なし
    hist, _ = build_history([("r1", "2030-01-01", "甲", "ダート", "右"), ("r2", "2030-01-02", "甲", "ダート", "右"),
                             ("r3", "2030-01-03", "甲", "障害", "右"), ("r4", "2030-01-04", "甲", "ダート", "直")],
                            [("r1", "a", 1, 3.0, "1-1"), ("r1", "b", 2, 3.0, "2-2"), ("r2", "a", 1, 3.0, "2-1"),
                             ("r2", "b", 2, 0.0, "1-1"), ("r3", "a", 1, 3.0, "1-1"), ("r4", "a", 1, 3.0, "1")], {"甲"})
    check("取消(オッズ 0)・障害は過去走に入らない・直線は順位なしで入る",
          hist["a"] == (["2030-01-01", "2030-01-02", "2030-01-04"], [0.5, 2 / 1, None]) and hist["b"] == (["2030-01-01"], [1.0]),
          str({k: v for k, v in hist.items()}))

    # 5. 作り物の窓: 植えた(前の馬 +5pt)と植えない
    res1, aux1 = synth_res(0.05, 11)
    res0, _ = synth_res(0.0, 21)
    s1, s0 = res1["regions"]["test"]["scopes"], res0["regions"]["test"]["scopes"]
    m1, m0, b1 = s1["試し|甲"]["main"], s0["試し|甲"]["main"], s1["試し|全場"]["main"]
    print(f"    植えた 甲 {m1} / 全場 {b1}")
    print(f"    植えない 甲 {m0}")
    check("植えた: 甲の主の区間が 0 より上で「残る」", m1["lo"] is not None and m1["lo"] > 0 and m1["word"] == "残る")
    check("植えた: 全場の主はおよそ +5pt", b1["est"] is not None and 3.0 < b1["est"] < 7.0 and b1["lo"] > 0)
    check("植えた: 前半・後半とも正", all(x is not None and x > 0 for x in m1["half"]), str(m1["half"]))
    check("植えない: 甲の主は「差を確認できない」", m0["word"] == "差を確認できない")
    check("区間が点推定を挟む", all(r["lo"] <= r["est"] <= r["hi"] for r in (m1, m0, b1)))
    vb = s1["試し|甲"].get("main_vs_base")
    check("場 − 基準は基準でない範囲にだけ出る",
          vb is not None and "main_vs_base" not in s1["試し|全場"] and all(f"{q}_vs_base" in s1["試し|甲|ダート|1200"] for q in QTY))
    expect_n = sum((len(QTY) - 1) + (len(QTY) if base_of(TEST_REG, k) else 0) for k in s1)  # post の値そのものは点推定だけ
    check("n = 出した区間の数", res1["meta"]["n_tried"] == expect_n, f"{res1['meta']['n_tried']} / {expect_n}")
    # 6. 7 割で除いた数(前半に多い)・counts の往復
    sc = aux1["scnt"]["試し|全場"]
    print(f"    全場 レース {sc['races']} 使った {sc['used']} 前半 {sc['前半']} 後半 {sc['後半']} 位置の付いた馬 {sc['pos_share']}")
    check("窓の始めは除くレースが多い(前半の除いた数 > 後半の除いた数)", sc["前半"]["excluded"] > sc["後半"]["excluded"] and sc["excluded"] > 0)
    check("run の使ったレース = counts の used", aux1["skip"]["使ったレース"] == sc["used"])
    again, _ = positions(aux1["base"], aux1["race_rows"], aux1["entry_rows"], set(TEST_REG["codes"]))
    stored = json.loads(json.dumps(aux1["scnt"], ensure_ascii=False))
    check("counts を JSON で往復して数え直しと一致", jsonable(scope_counts(TEST_REG, aux1["base"], again)) == stored)
    check("100 レース未満のコースは数だけ", "試し|甲|ダート|1800" in res1["regions"]["test"]["count_only"]
          and "試し|甲|ダート|1800" not in s1)
    # 7. 表
    md = report(res1)
    check("表に「有意」が無く、「確認」は「差を確認できない」の中だけ", "有意" not in md and "確認" not in md.replace("差を確認できない", ""))
    check("表に「n 本の中の 1 本」がある", f"{res1['meta']['n_tried']} 本の中の 1 本" in md)

    # 8. 全場版の形(設計書 6 章): 場が多い・芝ダを分ける・丁は split の後だけ開催(京都の前半なし)
    ra = regs("all")
    check("全場: 地域の決めは targets だけが違い、targets = 地域の全場(中央 10・地方 14)",
          all({k: v for k, v in ra[r].items() if k != "targets"} == {k: v for k, v in REG[r].items() if k != "targets"}
              and ra[r]["targets"] == REG[r]["order"] for r in REG)
          and [len(ra[r]["targets"]) for r in ("jra", "nar")] == [10, 14])
    resA, auxA = synth_res(0.15, 31, TEST_ALL, TEST_LATE, turf=True)
    sA, cA = resA["regions"]["test"]["scopes"], auxA["scnt"]
    dm = sA["試し|丁"]["main"]
    print(f"    全場 丁(前半なし)主 {dm}")
    check("全場: 前半に開催の無い場は counts の前半が 0 レースで、100 レース以上のコースは出す",
          cA["試し|丁"]["前半"]["races"] == 0 and cA["試し|丁|ダート|1200"]["shown"] and "試し|丁|ダート|1200" in sA)
    check("全場: 前半の無い場も区間は窓の全体で出て、前半の点推定だけが空",
          dm["lo"] is not None and dm["half"][0] is None and dm["half"][1] is not None)
    check("全場: 前半の無い場で区間が 0 をまたがなければ「計算できない」(「残る」を判定しない)",
          dm["lo"] is not None and dm["lo"] > 0 and dm["word"] == "計算できない")
    gaps = [v for s in sA.values() for v in s.values()
            if isinstance(v, dict) and v.get("lo") is not None and None in v.get("half", [])]
    check("全場: 半分の空いた区間は 0 をまたげば「差を確認できない」、またがなければ「計算できない」",
          len(gaps) > 0 and all(v["word"] == ("差を確認できない" if v["lo"] <= 0 <= v["hi"] else "計算できない") for v in gaps),
          f"{len(gaps)} 本")
    check("全場: 前半・後半のそろう場は今までどおり「残る」", sA["試し|甲"]["main"]["word"] == "残る")
    one = {**TEST_ALL, "targets": ("甲",)}
    c1 = jsonable(scope_counts(one, auxA["base"], auxA["pre"]))
    s1a = analyze(one, auxA["rows"], c1, 31 + 2)
    check("全場: 1 場だけの組と重なる範囲は件数も数字も同じ(設計書 6 章「4 場の数字は同じになる」)",
          len(s1a) < len(sA) and all(c1[k] == cA[k] for k in c1) and all(s1a[k] == sA[k] for k in s1a))
    expA = sum((len(QTY) - 1) + (len(QTY) if base_of(TEST_ALL, k) else 0) for k in sA)
    check("全場: n = 出した区間の数(前半の無い場の区間も数える)", resA["meta"]["n_tried"] == expA,
          f"{resA['meta']['n_tried']} / {expA}")
    mdA = report(resA, "all")
    check("全場: 表に「計算できない」の意味の行があり、「有意」が無く、「確認」は「差を確認できない」の中だけ",
          "区間の後ろの「計算できない」" in mdA and "有意" not in mdA and "確認" not in mdA.replace("差を確認できない", ""))
    print(f"selftest: {'すべて OK' if not fails else 'NG ' + str(len(fails)) + ' 件: ' + ', '.join(fails)}")
    return 1 if fails else 0


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    ap.add_argument("--scope", choices=tuple(FILES), default="4",
                    help="4 = 東京・盛岡・水沢・園田(既定)、all = 中央 10 場・地方 14 場(設計書 6 章。出力は all/)")
    a = ap.parse_args()
    if a.mode == "counts":
        sys.exit(counts(a.region, a.scope))
    if a.mode == "run":
        run(a.scope)
        return
    sys.exit(selftest())


if __name__ == "__main__":
    main()
