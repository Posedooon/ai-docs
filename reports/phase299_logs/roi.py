"""phase299 強い特徴 10 個の回収率(2026-11-16 深夜、記述・α なし。設計書 7 章 v1.3)。

ユーザー(11/16 深夜)「1」= カルテのページの「全部の場で強い特徴」10 個の回収率を数える。
設計書: reports/phase299_venue_profile_design.md の 2 章(共通の決め)と 7 章(この道具)。7 章の決めは変えない。

7 章の決め(結果を読む前に固定。設計書の写し):
- 候補 = ページの「全部の場で強い特徴」10 個(偶然では出にくい順):
  ① 園田 820m 外枠(対 内枠)② 中京 芝 内枠(対 外枠)③ 川崎 全体 内枠(対 外枠)④ 札幌 ダート 前に行きそうな馬(対 後ろ)
  ⑤ 名古屋 920m 外枠(対 内枠)⑥ 園田 初めての馬(対 巧者)⑦ 門別 1200m 外枠(対 内枠)⑧ 金沢 全体 内枠(対 外枠)
  ⑨ 佐賀 7 番人気以下(all/market.json の回収率をそのまま写す)⑩ 佐賀 1400m 内枠(対 外枠)。
  群の定義は元の道具と同じ(gate・position・experience の関数を使う)。
- 量: 単勝・複勝の回収率(確定の払戻、100 円あたり)を、特徴の群・比べる群・同じレースの全馬で。
  主 = 特徴の群 − 比べる群(単勝・複勝それぞれ)。開催日ブロックのブートストラップ 95%・2,000 回、前半・後半。
  副 = 人気で 2 つに分けた同じ量(1〜3 番人気・4 番人気以下)。払戻の記録の無いレースは回収率から外して件数を出す。
- 窓: 特徴を見つけたのと同じ窓(①〜⑤⑦⑧⑩ は中央 2021〜24・地方 2023-10〜2026-06、⑥ は 2024-07〜2026-06)。
  同じ窓の数字なので確かめではなく、良く見える側に偏る。確定オッズで、発走前のオッズではない(研究方針の参考の扱い)。
  お金の判断(R4)には使わない。
- 出力 all/roi.json・all/roi.md(md の頭に「特徴を見つけたのと同じ窓の数字で確かめではない・確定の払戻」)。
  終わりに台帳 6 章に 1 行(本体が書く)。
- 2 章から: レース = class_front.base_races と horse_aptitude.load_races の両方にあるレース(地方は ダート・帯広除きの後)。
  前半 / 後半 = 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06(⑥ は experience の評価の半分
  2024-07〜2025-06 / 2025-07〜2026-06)。区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
  試した本数 n = 出した区間の数。

群(元の道具の関数・定数をそのまま呼ぶ。書き直さない):
- 枠(①②③⑤⑦⑧⑩): gate.gate_groups(出走馬の馬番)の 0 = 内・2 = 外(1 = 中は「全馬」にだけ入る)。範囲は
  gate.make_scopes(地域, gate.infos_from_base(...), "all") の同じ名前の Scope.has(場・芝ダ・距離・馬場)。前半の境は gate.HALF_START。
- 位置(④): position.collect(conn, "jra") の pre(発走前の位置)。7 割で除いたレース(used でない)は入れない。
  0 = 前・2 = 後ろ(1 = 中・-1 = 位置なしは「全馬」にだけ入る)。範囲は position.scope_keys(position.regs("all")["jra"], ...)
  に「中央|札幌|ダート」があるレース。前半の境は position.REG["jra"]["split"]。
- 経験(⑥): experience.read_region("nar", "all") の prep(評価のレース・feats)。feats[(race_id, horse_id)][0] の
  2 = 初めて・0 = 巧者(1 = 経験だけ・3 = 過去走不足は「全馬」にだけ入る)。範囲は experience.scopes("nar", "all")["exp"]
  の「園田」。前半 = experience.HALF_END 以前。
- 人気(副): market.pop_groups(確定の単勝オッズの順、同じオッズは馬番の順)の 0・1 = 1〜3 番人気、2・3 = 4 番人気以下。
- 払戻: load_races の win_pay・place_pay(馬番 → 円)。記録の有無は has_win_pay・has_place_pay(market.py と同じ)。
  1 頭の 払戻 ÷ 100 = 100 円あたりの払戻(外れは 0)。単勝の記録が無いレースは単勝の分母からだけ外し(複勝・頭数には残る)、
  複勝も同じ。市場の見込み(ha.market)は使わない。

この道具で決めた細部(設計書に無い所。値を見る前に固定。報告で聞く):
1. 区間の振り: 候補ごとに 1 組の重み(seed = SEED + 候補の番号)。ブロック = その候補のレースのある開催日(1 場なので日だけ)。
   特徴・比べる・全馬 × 単複 × 人気の 2 つを同じ引き直しから出す。区間はパーセンタイル(2.5%・97.5%)。
   引き直しで分母が 0 になる回は区間から外し、回数を nan_reps に出す(gate・market と同じ)。
2. 主の回収率そのもの(特徴・比べる・全馬)にも区間を付けるが、言葉と「残る」は付けない(market.py の前例)。n に数える。
   副の回収率そのものは点推定と前半・後半だけ(区間は差だけ)。
3. 言葉: 差の区間が 0 より上 → 「特徴の群が高い」、下 → 「特徴の群が低い」、またぐ → 「差を確認できない」。
   「残る」= 区間が 0 をまたがず前半・後半の点推定が同じ符号(2 章)。前半か後半の値が出ない(分母 0)なら null。
4. n = 主の回収率そのもの 6(3 群 × 単複)+ 主の差 2 + 副の差 4(人気 2 × 単複)を、分母が 0 でない物だけ数えた数。
   counts の頭数から決まる(n_planned)。run は出した区間の数と合わなければ止まる。⑨ の写しは market の n の中なので数えない。
5. ⑨: all/market.json の「地方 佐賀 全体」の「7番人気以下」の win_roi・place_roi(そのものの区間・前半 / 後半)と
   diff_win_roi・diff_place_roi(場 − 基準 = 地方 全場の 7番人気以下との差)をそのまま写す。比べる群・全馬・副は写しに無い。
   頭数・払戻の記録は all/market_counts.json から。counts で market.json の sha256 と 4 つのキーの有無を記録し、
   run で同じか確かめる。
6. 単位: 回収率は %、差はポイント(json は小数 2 桁、md は 1 桁)。
7. 照合(群の定義がずれていない守り): counts と run で、候補ごとに自分の行から数えた数を元の道具の all/*_counts.json と
   比べ、違えば止まる(counts は書かずに止まる)。枠 = 範囲の races・half_races・blocks・horses(内・中・外)、
   位置 = races・used・前半 / 後半の used・heads_used、経験 = check.scopes の races・races_half・runners・経験。
   窓(describe)も各道具の counts と同じか確かめる。

守り:
- 中央は gate.jra_guard()(data/raw/jravan/keiba_jv.lock がある、または keiba_jv.db の更新時刻が 2026-11-16 21:00 より前なら
  読まずに止まる)。
- base と load_races の出走馬が違うレース・base にあって load_races に無いレースがあれば止まる。
- run は all/roi.json があれば止まる。all/roi_counts.json と件数・窓・頭数・払戻の記録・照合・n が合わなければ止まる。
  json(nan なし)と md を両方作り終えてから書く。

使い方(本体のフォルダで):
  uv run python reports/phase299_logs/roi.py counts [--region nar|jra|both]
      回収率・着順を出さない(候補ごとのレース数・群ごとの頭数・払戻の記録のあるレース数・元の道具との照合・窓・HEAD)。
      何度でも。all/roi_counts.json の指定の地域だけを書き換える。照合が合わなければ書かずに止まる。
  uv run python reports/phase299_logs/roi.py run        1 回だけ → all/roi.json・all/roi.md
  uv run python reports/phase299_logs/roi.py selftest   DB を使わない作り物で run と同じ道を通す(標準出力だけ)
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # import する道具・class_front・scripts のフォルダに __pycache__ を作らない

import argparse  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
from collections import Counter  # noqa: E402
from datetime import date as _date, datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import NamedTuple  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))
sys.path.insert(0, str(HERE))  # 元の道具(gate・position・experience・market)

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
from db_window import describe  # noqa: E402

import experience  # noqa: E402
import gate  # noqa: E402
import market  # noqa: E402
import position  # noqa: E402

ALL_DIR = HERE / "all"
OUT, REPORT, COUNTS = ALL_DIR / "roi.json", ALL_DIR / "roi.md", ALL_DIR / "roi_counts.json"
SRC_COUNTS = {"gate": ALL_DIR / "gate_counts.json", "position": ALL_DIR / "position_counts.json",
              "experience": ALL_DIR / "experience_counts.json", "market": ALL_DIR / "market_counts.json"}
MARKET_JSON = ALL_DIR / "market.json"
REGIONS = ("nar", "jra")  # 読む順(地方が先。中央の守りで止まっても地方の counts は残る)
N_BOOT, SEED = 2000, 2990700
DESIGN = "reports/phase299_venue_profile_design.md v1.3 2章・7章"
HEAD_LINE = "特徴を見つけたのと同じ窓の数字で確かめではない・確定の払戻"
NO_DIFF = "差を確認できない"
NA = "計算できない"
WORDS = ("特徴の群が高い", "特徴の群が低い")
ROLES = ("特徴", "比べる", "全馬")  # 全馬 = 特徴 + 比べる + ほか(行の役 0・1・2 の和)
SLOTS = 3  # 行の役: 0 = 特徴の群・1 = 比べる群・2 = ほか
BANDS = ("1〜3番人気", "4番人気以下")
KINDS = ("win", "place")
KIND_JP = {"win": "単勝", "place": "複勝"}
VALS = ("cnt", "wcnt", "wret", "pcnt", "pret")  # 頭数・単勝の記録のある頭数・単勝の払戻 ÷ 100・複勝の同じ 2 つ
POS_NAME = {0: "前", 1: "中", 2: "後ろ", -1: "位置なし"}
M9 = {"scope": "地方 佐賀 全体", "group": "7番人気以下", "keys": ("win_roi", "place_roi", "diff_win_roi", "diff_place_roi")}
SKIP_KEYS = ("commit", "made_at", "source")  # run で counts と比べないキー
NAN = float("nan")
DECISIONS = [
    "区間の振り: 候補ごとに 1 組の重み(seed = SEED + 候補の番号)、ブロック = その候補のレースのある開催日",
    "主の回収率そのもの(特徴・比べる・全馬)にも区間を付ける(言葉と残るは付けない、n に数える。market.py の前例)",
    "副の回収率そのものは点推定と前半・後半だけ(区間は差だけ)",
    "引き直しで分母が 0 の回は区間から外して nan_reps に出す",
    "⑨ は market.json の win_roi・place_roi・diff_win_roi・diff_place_roi(場 − 基準)の写しで、n に数えない",
]


class Cand(NamedTuple):
    cid: str  # ① など
    no: int  # 1〜10(seed の足し算)
    label: str
    tool: str  # gate・position・experience・market
    region: str  # jra・nar
    scope: str  # 元の道具の範囲の名前
    feat: int | str  # 特徴の群(元の道具の群の番号。market は群の名前)
    cmp: int | None  # 比べる群


CANDS = (
    Cand("①", 1, "園田 820m 外枠(対 内枠)", "gate", "nar", "地方 園田 ダート 820m", 2, 0),
    Cand("②", 2, "中京 芝 内枠(対 外枠)", "gate", "jra", "中央 中京 芝", 0, 2),
    Cand("③", 3, "川崎 全体 内枠(対 外枠)", "gate", "nar", "地方 川崎 全体", 0, 2),
    Cand("④", 4, "札幌 ダート 前に行きそうな馬(対 後ろ)", "position", "jra", "中央|札幌|ダート", 0, 2),
    Cand("⑤", 5, "名古屋 920m 外枠(対 内枠)", "gate", "nar", "地方 名古屋 ダート 920m", 2, 0),
    Cand("⑥", 6, "園田 初めての馬(対 巧者)", "experience", "nar", "園田", 2, 0),
    Cand("⑦", 7, "門別 1200m 外枠(対 内枠)", "gate", "nar", "地方 門別 ダート 1200m", 2, 0),
    Cand("⑧", 8, "金沢 全体 内枠(対 外枠)", "gate", "nar", "地方 金沢 全体", 0, 2),
    Cand("⑨", 9, "佐賀 7 番人気以下", "market", "nar", M9["scope"], M9["group"], None),
    Cand("⑩", 10, "佐賀 1400m 内枠(対 外枠)", "gate", "nar", "地方 佐賀 ダート 1400m", 0, 2),
)
CAND = {c.cid: c for c in CANDS}


# ---- 部品 ------------------------------------------------------------------------------------
def _jd(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"JSON にできない: {type(o)}")


def _norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=_jd))


def pct(x) -> float | None:
    x = float(x)
    return round(x * 100, 2) if np.isfinite(x) else None


def rel(p: Path) -> str:
    return p.relative_to(HERE).as_posix()


def group_name(tool: str, g: int) -> str:
    if tool == "gate":
        return gate.GROUPS[g]
    if tool == "position":
        return POS_NAME[g]
    return experience.EXP_G[g]


def period_of(c: Cand) -> tuple[str, str]:
    return tuple(experience.EVAL[c.region]) if c.tool == "experience" else tuple(cf.PERIOD[c.region])


def first_half(c: Cand, d: str) -> bool:
    """前半か。枠 = gate.HALF_START より前、位置 = position の split より前、経験 = experience.HALF_END 以前。"""
    if c.tool == "experience":
        return d <= experience.HALF_END[c.region]
    if c.tool == "position":
        return d < position.REG[c.region]["split"]
    return d < gate.HALF_START[c.region]


def half_split(c: Cand) -> str:
    if c.tool == "experience":
        return f"{experience.HALF_END[c.region]} までが前半"
    if c.tool == "position":
        return f"{position.REG[c.region]['split']} から後半"
    return f"{gate.HALF_START[c.region]} から後半"


def cand_meta(c: Cand) -> dict:
    if c.tool == "market":
        return {"label": c.label, "tool": c.tool, "region": c.region, "scope": c.scope, "feature": c.feat,
                "compare": "地方 全場の 7番人気以下(場 − 基準。market の写し)", "period": list(cf.PERIOD[c.region]),
                "half_split": f"{market.HALF_START[c.region]} から後半"}
    return {"label": c.label, "tool": c.tool, "region": c.region, "scope": c.scope,
            "feature": group_name(c.tool, c.feat), "compare": group_name(c.tool, c.cmp),
            "period": list(period_of(c)), "half_split": half_split(c)}


# ---- 行(1 頭 1 行。counts と run で同じ物) ------------------------------------------------------
class Row(NamedTuple):
    date: str
    race_id: str
    group: int  # 元の道具の群の番号
    role: int  # 0 = 特徴の群・1 = 比べる群・2 = ほか
    band: int  # 0 = 1〜3番人気・1 = 4番人気以下
    wcnt: float  # 単勝の払戻の記録のあるレースなら 1
    wret: float  # 単勝の払戻 ÷ 100(記録の無いレース・外れは 0)
    pcnt: float
    pret: float


def race_rows(c: Cand, r, date: str, groups: dict[int, int]) -> list[Row]:
    """1 レースの出走馬を全頭 1 行に(groups = 馬番 → 元の道具の群)。払戻の作りは market.make_rows と同じ。"""
    pop = market.pop_groups(r.runners)
    wc, pc = (1.0 if r.has_win_pay else 0.0), (1.0 if r.has_place_pay else 0.0)
    out = []
    for x in r.runners:
        num = int(x.number)
        g = int(groups[num])
        role = 0 if g == c.feat else (1 if g == c.cmp else 2)
        out.append(Row(date, r.race_id, g, role, 0 if pop[num] <= 1 else 1,
                       wc, (r.win_pay.get(num, 0) or 0) / 100.0 * wc,
                       pc, (r.place_pay.get(num, 0) or 0) / 100.0 * pc))
    return out


def gate_rows(c: Cand, sel: list, scope) -> list[Row]:
    """枠の候補: gate の Scope に入るレースの全頭。群は gate.gate_groups(gate.make_rows と同じ呼び方)。"""
    rows = []
    for r, b in sel:
        if scope.has(b["venue"], b["surface"], b["distance"], gate.cond_class(r.condition)):
            rows += race_rows(c, r, b["date"], gate.gate_groups([x.number for x in r.runners]))
    return rows


def position_rows(c: Cand, sel: list, pre: dict) -> tuple[list[Row], int]:
    """位置の候補: 範囲のレースのうち 7 割を満たす(used)レースの全頭。7 割で除いたレースの数も返す。"""
    rc = position.regs("all")[c.region]
    rows, excluded = [], 0
    for r, b in sel:
        if c.scope not in position.scope_keys(rc, b["venue"], b["surface"], b["distance"]):
            continue
        p = pre[r.race_id]
        if not p["used"]:
            excluded += 1
            continue
        rows += race_rows(c, r, b["date"], p["groups"])
    return rows, excluded


def experience_rows(c: Cand, sel: list, prep: dict) -> list[Row]:
    """経験の候補: 評価のレースのうち範囲(experience.scopes の同じ名前)に入るレースの全頭。群は prep の feats。"""
    ent = {name: (codes, surfs) for name, codes, surfs, _ in experience.scopes(c.region, "all")["exp"]}
    if c.scope not in ent:
        raise SystemExit(f"{c.cid}: experience の範囲に {c.scope} が無い")
    codes, surfs = ent[c.scope]
    ev, feats = prep["ev"], prep["feats"]
    rows, seen = [], set()
    for r, _ in sel:
        m = ev.get(r.race_id)
        if m is None or m["tc"] not in codes or m["surface"] not in surfs:
            continue
        if r.track != m["tc"] or r.date != m["date"] or r.surface != m["surface"]:
            raise SystemExit(f"{c.cid}: load_races と experience の場・日・芝ダが違う {r.race_id}")
        seen.add(r.race_id)
        g = {}
        for x in r.runners:
            f = feats.get((r.race_id, x.horse_id))
            if f is None:
                raise SystemExit(f"{c.cid}: 群の無い馬 {r.race_id} {x.horse_id}")
            g[int(x.number)] = f[0]
        rows += race_rows(c, r, m["date"], g)
    want = {rid for rid, m in ev.items() if m["tc"] in codes and m["surface"] in surfs}
    if seen != want:
        raise SystemExit(f"{c.cid}: 評価のレースのうち load_races に無い物 {len(want - seen)}")
    return rows


# ---- 件数(払戻の額・着順を使わない。counts と run で同じ物) -----------------------------------------
def n_planned_one(cnt: dict) -> dict:
    """候補 1 つの出す区間の数(分母が 0 でない物): 主の回収率そのもの 3 群 × 単複・主の差 単複・副の差 人気 2 × 単複。"""
    lv = df = 0
    for kind in KINDS:
        h = cnt[f"{kind}_pay"]["horses"]
        lv += sum(1 for role in ROLES if h[role] > 0)
        df += int(h["特徴"] > 0 and h["比べる"] > 0)
        for b in BANDS:
            hb = cnt[f"{kind}_pay"]["by_band"][b]
            df += int(hb["特徴"] > 0 and hb["比べる"] > 0)
    return {"n": lv + df, "差": df, "回収率そのもの": lv}


def cand_counts(c: Cand, rows: list[Row], excluded: int | None) -> dict:
    """候補 1 つの件数: レース数・前半 / 後半・開催日・役と人気ごとの頭数・払戻の記録・元の道具の群ごとの頭数。"""
    dates: dict = {}
    has: dict = {"win": {}, "place": {}}
    H = np.zeros((SLOTS, len(BANDS), 3))  # [役, 人気, (頭数・単勝の記録のある頭数・複勝の記録のある頭数)]
    by_group: Counter = Counter()
    for x in rows:
        dates[x.race_id] = x.date
        has["win"][x.race_id] = x.wcnt > 0
        has["place"][x.race_id] = x.pcnt > 0
        H[x.role, x.band] += (1.0, x.wcnt, x.pcnt)
        by_group[group_name(c.tool, x.group)] += 1

    def three(M: np.ndarray) -> dict:  # [役 3] → 特徴・比べる・全馬
        return {"特徴": int(round(M[0])), "比べる": int(round(M[1])), "全馬": int(round(M.sum()))}

    first = sum(1 for d in dates.values() if first_half(c, d))
    out = {**cand_meta(c), "races": len(dates), "races_half": [first, len(dates) - first],
           "blocks": len(set(dates.values())), "horses": three(H[:, :, 0].sum(axis=1)),
           "horses_by_band": {b: three(H[:, i, 0]) for i, b in enumerate(BANDS)},
           "by_group": dict(sorted(by_group.items()))}
    for j, kind in enumerate(KINDS, start=1):
        ok = sum(1 for v in has[kind].values() if v)
        out[f"{kind}_pay"] = {"races": ok, "races_without": len(dates) - ok, "horses": three(H[:, :, j].sum(axis=1)),
                              "by_band": {b: three(H[:, i, j]) for i, b in enumerate(BANDS)}}
    if excluded is not None:
        out["excluded_70pct"] = excluded  # 位置: 7 割で除いたレース(主・副とも使わない)
    out["n_planned"] = n_planned_one(out)
    return out


def region_n(part: dict) -> dict:
    tot: Counter = Counter()
    for x in part["candidates"].values():
        if "n_planned" in x:
            tot.update(x["n_planned"])
    return {"n": tot["n"], "差": tot["差"], "回収率そのもの": tot["回収率そのもの"]}


# ---- 元の道具の counts との照合 ---------------------------------------------------------------------
def mine_orig(c: Cand, cnt: dict) -> dict:
    """元の道具の counts と同じ形の数(自分の行から数えた cand_counts から)。"""
    g = cnt["by_group"]
    if c.tool == "gate":
        return {"races": cnt["races"], "half_races": cnt["races_half"], "blocks": cnt["blocks"],
                "horses": {x: g.get(x, 0) for x in gate.GROUPS}}
    if c.tool == "position":
        return {"races": cnt["races"] + cnt["excluded_70pct"], "used": cnt["races"],
                "前半 used": cnt["races_half"][0], "後半 used": cnt["races_half"][1],
                "heads_used": {"front": g.get("前", 0), "mid": g.get("中", 0), "back": g.get("後ろ", 0),
                               "unknown": g.get("位置なし", 0)}}
    return {"races": cnt["races"], "races_half": cnt["races_half"], "runners": cnt["horses"]["全馬"],
            "経験": {x: g[x] for x in sorted(g) if g[x]}}


def stored_orig(c: Cand, src: dict) -> dict:
    """元の道具の all/*_counts.json の中の、候補の範囲の数(mine_orig と同じ形)。"""
    s = src[c.region]
    if c.tool == "gate":
        x = s["scopes"][c.scope]
        return {"races": x["races"], "half_races": x["half_races"], "blocks": x["blocks"], "horses": x["horses"]}
    if c.tool == "position":
        x = s["scopes"][c.scope]
        return {"races": x["races"], "used": x["used"], "前半 used": x["前半"]["used"], "後半 used": x["後半"]["used"],
                "heads_used": x["heads_used"]}
    x = s["check"]["scopes"][c.scope]
    return {"races": x["races"], "races_half": x["races_half"], "runners": x["runners"], "経験": x["経験"]}


def check_orig(region: str, part: dict, src_counts: dict | None = None) -> list[str]:
    """候補ごとの自分の数と窓を元の道具の all/*_counts.json と比べ、結果を part に書き込む。違う物の一覧(空 = 同じ)。"""
    loaded = dict(src_counts or {})
    cids = [cid for cid in part["candidates"] if CAND[cid].tool != "market"]
    bad = []
    part["window_same"] = {}
    for t in sorted({CAND[cid].tool for cid in cids}):
        if t not in loaded:
            loaded[t] = json.loads(SRC_COUNTS[t].read_text(encoding="utf-8"))
        same = _norm(loaded[t][region]["window"]) == _norm(part["window"])
        part["window_same"][t] = same
        if not same:
            bad.append(f"{t} の窓")
    for cid in cids:
        c, cnt = CAND[cid], part["candidates"][cid]
        mine, stored = _norm(mine_orig(c, cnt)), _norm(stored_orig(c, loaded[c.tool]))
        cnt["orig"] = {"file": rel(SRC_COUNTS[c.tool]), "mine": mine, "stored": stored, "same": mine == stored}
        if mine != stored:
            bad.append(f"{cid} {c.label}")
    return bad


# ---- ⑨ の写し -------------------------------------------------------------------------------------
def copy9_counts(raw: bytes, mcounts: dict) -> dict:
    """⑨ の counts: market.json の sha256・4 つのキーの有無・頭数と払戻の記録(market_counts.json)。回収率の値は出さない。"""
    data = json.loads(raw)
    sj = data["scopes"][M9["scope"]]
    g = sj["groups"][M9["group"]]
    keys = {k: bool(isinstance(g.get(k), dict) and all(x in g[k] for x in ("est", "lo", "hi", "half"))) for k in M9["keys"]}
    mc = mcounts["nar"]["scopes"][M9["scope"]]
    grp = M9["group"]
    head_keys = ("races", "half_races", "blocks", "win_pay_races", "place_pay_races")
    group_keys = ("horses", "win_pay_horses", "place_pay_horses")
    same = all(sj.get(k) == mc[k] for k in head_keys) and all(sj.get(k, {}).get(grp) == mc[k][grp] for k in group_keys)
    return {**cand_meta(CAND["⑨"]), "copy_from": rel(MARKET_JSON), "sha256": hashlib.sha256(raw).hexdigest(),
            "market_n_tried": data["meta"]["n_tried"], "keys_present": keys, "counts_from": rel(SRC_COUNTS["market"]),
            **{k: mc[k] for k in head_keys}, "no_win_pay_races": mc["no_win_pay_races"],
            "no_place_pay_races": mc["no_place_pay_races"], **{k: mc[k][grp] for k in group_keys},
            "same_as_market_json": same}


def check9(c9: dict) -> list[str]:
    bad = [f"⑨ market.json に {k} が無い" for k, ok in c9["keys_present"].items() if not ok]
    if not c9["same_as_market_json"]:
        bad.append("⑨ market.json と market_counts.json の頭数が違う")
    return bad


def copy9(raw: bytes, c9: dict) -> dict:
    """⑨ の回収率を market.json からそのまま写す(計算しない)。counts の後に market.json が変わっていれば止まる。"""
    if hashlib.sha256(raw).hexdigest() != c9["sha256"]:
        raise SystemExit("⑨: all/market.json が counts の後に変わった(counts を作り直してから)")
    data = json.loads(raw)
    g = data["scopes"][M9["scope"]]["groups"][M9["group"]]
    return {**{k: g[k] for k in M9["keys"]}, "market_n_tried": data["meta"]["n_tried"]}


# ---- 読み込み(DB は class_front.load だけ。experience.read_region・position.collect の中も同じ) ----------
def gather(region: str) -> tuple[dict, dict, dict]:
    """1 地域の窓を 1 回読み、候補ごとの行と counts の中身(払戻の額・着順を使わない数)を作る。counts と run で同じ関数。"""
    cands = [c for c in CANDS if c.region == region and c.tool != "market"]
    pre = prep = None
    if region == "nar":
        conn, src, base, skip0, window, prep = experience.read_region(region, "all")
    else:
        conn, src = cf.load(region)
    try:
        if region == "jra":
            col = position.collect(conn, region)
            base, skip0, pre = col["base"], col["skip0"], col["pre"]
            del col
            window = describe(conn, *cf.PERIOD[region])
        tc = dict(conn.execute("SELECT race_id, track_condition FROM races"))
        races = ha.load_races(conn, end=cf.PERIOD[region][1])
    finally:
        conn.close()
    if region == "nar":
        races = [r for r in races if r.surface == "ダート" and r.track != "65"]
    sel, skip_sel = market.select(races, base)
    del races
    gc.collect()
    if skip_sel["出走馬が base と違う"] or skip_sel["base にあり load_races に無い"]:
        raise SystemExit(f"{region}: base と load_races の食い違い {dict(skip_sel)}")
    scopes = {s.name: s for s in gate.make_scopes(region, gate.infos_from_base(base, tc), "all")}
    rows, parts = {}, {}
    for c in cands:
        excluded = None
        if c.tool == "gate":
            if c.scope not in scopes:
                raise SystemExit(f"{c.cid}: gate の範囲に {c.scope} が無い")
            rr = gate_rows(c, sel, scopes[c.scope])
        elif c.tool == "position":
            rr, excluded = position_rows(c, sel, pre)
        else:
            rr = experience_rows(c, sel, prep)
        if not rr:
            raise SystemExit(f"{c.cid}: 行が 0")
        rows[c.cid] = rr
        parts[c.cid] = cand_counts(c, rr, excluded)
    part = {"window": window, "base_races": len(base), "skip_base": dict(skip0), "select": dict(skip_sel),
            "candidates": parts}
    return part, rows, {"source": src}


def region_part(region: str) -> tuple[dict, dict, dict, list[str]]:
    """gather → 元の道具との照合 → ⑨ の写しの件数 → n。counts と run で同じ物。止める理由の一覧も返す。"""
    part, rows, meta = gather(region)
    bad = check_orig(region, part)
    if region == "nar":
        c9 = copy9_counts(MARKET_JSON.read_bytes(), json.loads(SRC_COUNTS["market"].read_text(encoding="utf-8")))
        part["candidates"]["⑨"] = c9
        bad += check9(c9)
    part["n_planned"] = region_n(part)
    return part, rows, meta, bad


# ---- 集計 ------------------------------------------------------------------------------------------
class Cube:
    """1 候補の [開催日, 役 3, 人気 2, VALS 5] と、開催日の前半(0)・後半(1)。"""

    def __init__(self, c: Cand, rows: list[Row]):
        if not rows:
            raise SystemExit(f"{c.cid}: 行が 0")
        self.dates = sorted({x.date for x in rows})
        di = {d: i for i, d in enumerate(self.dates)}
        self.nb = len(self.dates)
        self.X = np.zeros((self.nb, SLOTS, len(BANDS), len(VALS)))
        idx = (np.array([di[x.date] for x in rows], dtype=np.int64), np.array([x.role for x in rows], dtype=np.int64),
               np.array([x.band for x in rows], dtype=np.int64))
        V = np.array([(1.0, x.wcnt, x.wret, x.pcnt, x.pret) for x in rows], dtype=float)
        np.add.at(self.X, idx, V)
        self.half = np.array([0 if first_half(c, d) else 1 for d in self.dates], dtype=np.int64)

    def weights(self, seed: int) -> np.ndarray:
        """開催日を重みで引き直す(class_front_pt の Venue.boot と同じ振り方)。[N_BOOT, 開催日]。"""
        rng = np.random.default_rng(seed)
        return rng.multinomial(self.nb, np.full(self.nb, 1.0 / self.nb), size=N_BOOT).astype(float)

    def boot(self, W: np.ndarray) -> np.ndarray:
        return (W @ self.X.reshape(self.nb, -1)).reshape((W.shape[0],) + self.X.shape[1:])


def roi(S: np.ndarray, band: int | None, role: str, kind: str) -> np.ndarray:
    """S [..., 役 3, 人気 2, VALS] → 回収率(割合)。band None = 人気を分けない。全馬 = 3 つの役の和。分母 0 は nan。"""
    T = S.sum(axis=-2) if band is None else S[..., band, :]
    T = T.sum(axis=-2) if role == "全馬" else T[..., ROLES.index(role), :]
    num, den = (T[..., 2], T[..., 1]) if kind == "win" else (T[..., 4], T[..., 3])
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)


def heads_of(T: np.ndarray, band: int | None) -> dict:
    S = T.sum(axis=-2) if band is None else T[..., band, :]  # [役 3, VALS]
    out = {}
    for role in ROLES:
        x = S.sum(axis=0) if role == "全馬" else S[ROLES.index(role)]
        out[role] = {"horses": int(round(x[0])), "win_horses": int(round(x[1])), "place_horses": int(round(x[3]))}
    return out


def interval(est, halves, reps: np.ndarray, words: bool) -> dict:
    """点推定・95% 区間(有限の回だけのパーセンタイル)・前半 / 後半。words = False は回収率そのもの(言葉と残るなし)。"""
    est = float(est)
    h = [float(v) for v in halves]
    reps = np.asarray(reps, dtype=float)
    ok = np.isfinite(reps)
    lo, hi = (float(v) for v in np.percentile(reps[ok], [2.5, 97.5])) if ok.any() else (NAN, NAN)
    rec = {"est": pct(est), "lo": pct(lo), "hi": pct(hi), "half": [pct(v) for v in h], "nan_reps": int((~ok).sum()),
           "word": None, "remain": None}
    if not words:
        return rec
    if not (np.isfinite(lo) and np.isfinite(hi)):
        rec["word"] = NA
        return rec
    rec["word"] = WORDS[0] if lo > 0 else (WORDS[1] if hi < 0 else NO_DIFF)
    if all(np.isfinite(v) for v in h):
        rec["remain"] = bool((lo > 0 and all(v > 0 for v in h)) or (hi < 0 and all(v < 0 for v in h)))
    return rec


def analyze(c: Cand, rows: list[Row]) -> dict:
    """候補 1 つの 主(人気を分けない)と 副(1〜3番人気・4番人気以下)。run と selftest で同じ物。"""
    cube = Cube(c, rows)
    seed = SEED + c.no
    B = cube.boot(cube.weights(seed))
    T = cube.X.sum(axis=0)
    H = np.stack([cube.X[cube.half == h].sum(axis=0) for h in (0, 1)])  # [前半・後半, 役, 人気, VALS]
    out: dict = {"seed": seed, "blocks": cube.nb}
    for key, band in (("主", None), (BANDS[0], 0), (BANDS[1], 1)):
        rec: dict = {"heads": heads_of(T, band)}
        for kind in KINDS:
            lv = {}
            for role in ROLES:
                e, hh, reps = roi(T, band, role, kind), roi(H, band, role, kind), roi(B, band, role, kind)
                if band is None and np.isfinite(e):
                    lv[role] = interval(e, hh, reps, words=False)
                else:
                    lv[role] = {"est": pct(e), "half": [pct(v) for v in hh]}
            de = roi(T, band, "特徴", kind) - roi(T, band, "比べる", kind)
            dh = roi(H, band, "特徴", kind) - roi(H, band, "比べる", kind)
            dr = roi(B, band, "特徴", kind) - roi(B, band, "比べる", kind)
            rec[kind] = {"roi": lv, "diff": interval(de, dh, dr, words=True) if np.isfinite(de) else None}
        out[key] = rec
    return out


def count_n(cands: dict) -> dict:
    """出した区間の数(⑨ の写しは数えない)。"""
    lv = df = 0
    for x in cands.values():
        if x.get("tool") == "market":
            continue
        for key in ("主", *BANDS):
            for kind in KINDS:
                r = x[key][kind]
                if key == "主":
                    lv += sum(1 for v in r["roi"].values() if "lo" in v)
                df += int(r["diff"] is not None)
    return {"n": lv + df, "差": df, "回収率そのもの": lv}


def counts_diff(part: dict, stored: dict) -> list[str]:
    """run で作り直した counts の中身と all/roi_counts.json の違うキー(commit・made_at・source は比べない)。"""
    a = _norm(part)
    b = {k: v for k, v in stored.items() if k not in SKIP_KEYS}
    bad = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    if "candidates" in bad:
        bad.remove("candidates")
        ca, cb = a.get("candidates", {}), b.get("candidates", {})
        bad += [f"candidates.{k}" for k in sorted(set(ca) | set(cb)) if ca.get(k) != cb.get(k)]
    return bad


def base_meta() -> dict:
    return {"design": DESIGN, "head_line": HEAD_LINE,
            "periods": {"jra": list(cf.PERIOD["jra"]), "nar": list(cf.PERIOD["nar"]), "⑥": list(experience.EVAL["nar"])},
            "half_split": {"jra": gate.HALF_START["jra"], "nar": gate.HALF_START["nar"],
                           "⑥": f"{experience.HALF_END['nar']} までが前半"},
            "n_boot": N_BOOT, "seed": SEED, "decisions": DECISIONS}


def finish(res: dict) -> tuple[str, str]:
    """n を数えて json(nan なし)と md の文字列を作る(書かない)。run と selftest で同じ物。"""
    n = count_n(res["candidates"])
    res["meta"].update({"n_tried": n["n"], "n_diff": n["差"], "n_level": n["回収率そのもの"]})
    text = json.dumps(res, ensure_ascii=False, indent=1, allow_nan=False, default=_jd)
    return text, report(res)


# ---- counts と run -----------------------------------------------------------------------------------
def print_counts(region: str, p: dict) -> None:
    w = p["window"]
    print(f"[{region}] 窓 {w.get('min_date')}〜{w.get('max_date')} 行 {w.get('rows')} sha {str(w.get('race_id_sha256'))[:12]} "
          f"base {p['base_races']} 突き合わせ {p['select']} HEAD {str(p.get('commit'))[:7]}")
    print(f"  窓が元の道具の counts と同じ: {p.get('window_same')}")
    for cid, c in p["candidates"].items():
        if c["tool"] == "market":
            print(f"  {cid} {c['label']}(market.json の写し): レース {c['races']}・頭 {c['horses']}"
                  f"・単勝の記録のあるレース {c['win_pay_races']}・複勝 {c['place_pay_races']}"
                  f"・キー {c['keys_present']}・market.json と同じ {c['same_as_market_json']}・sha {c['sha256'][:12]}")
            continue
        print(f"  {cid} {c['label']}: レース {c['races']}(前半 {c['races_half'][0]}・後半 {c['races_half'][1]})"
              f"・開催日 {c['blocks']}" + (f"・7 割で除いた {c['excluded_70pct']}" if "excluded_70pct" in c else ""))
        print(f"      頭数 {c['horses']}・人気別 {c['horses_by_band']}")
        print(f"      元の道具の群 {c['by_group']}")
        for kind in KINDS:
            q = c[f"{kind}_pay"]
            print(f"      {KIND_JP[kind]}の払戻の記録: レース {q['races']}(無い {q['races_without']})・頭 {q['horses']}")
        o = c.get("orig", {})
        print(f"      元の道具との照合({o.get('file')}): " + ("同じ" if o.get("same") else
                                                         f"違う 自分 {o.get('mine')} / 元 {o.get('stored')}"))
        print(f"      n_planned {c['n_planned']}")
    print(f"  n_planned {p['n_planned']}")


def counts(which: str) -> int:
    data = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else {}
    code = 0
    for region in (REGIONS if which == "both" else (which,)):
        if region == "jra":
            why = gate.jra_guard()
            if why:
                print(f"[jra] 中央は読まずに止めた: {why}")
                code = 2
                continue
        part, rows, meta, bad = region_part(region)
        del rows
        gc.collect()
        rec = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "source": meta["source"],
               **part}
        print_counts(region, rec)
        if bad:
            raise SystemExit(f"{region}: 元の道具の counts・market.json と合わない {bad}(roi_counts.json に書かずに止める)")
        data[region] = rec
        COUNTS.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=_jd), encoding="utf-8")
        print(f"  → {rel(COUNTS)} に {region} を書いた")
    return code


def run() -> dict:
    if OUT.exists():
        raise SystemExit(f"{rel(OUT)} があるので止める(1 回だけ)")
    if not COUNTS.exists():
        raise SystemExit(f"{rel(COUNTS)} が無い(先に counts)")
    cnt = json.loads(COUNTS.read_text(encoding="utf-8"))
    for region in REGIONS:
        if "candidates" not in cnt.get(region, {}):
            raise SystemExit(f"{rel(COUNTS)} に {region} が無い(counts --region {region} を先に)")
    why = gate.jra_guard()
    if why:
        raise SystemExit(f"中央を読まないので止める: {why}")
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), **base_meta()},
                 "candidates": {}}
    found: dict = {}
    planned = 0
    for region in REGIONS:
        part, rows, meta, bad = region_part(region)
        if bad:
            raise SystemExit(f"{region}: 元の道具の counts・market.json と合わない {bad}")
        diff = counts_diff(part, cnt[region])
        if diff:
            raise SystemExit(f"{region}: roi_counts.json と合わない {diff}(counts を作り直してから)")
        for cid, rr in rows.items():
            found[cid] = {**cand_meta(CAND[cid]), "counts": part["candidates"][cid], **analyze(CAND[cid], rr)}
        if region == "nar":
            c9 = part["candidates"]["⑨"]
            found["⑨"] = {**cand_meta(CAND["⑨"]), "counts": c9, **copy9(MARKET_JSON.read_bytes(), c9)}
        res["meta"][region] = {"source": meta["source"], "window": part["window"], "counts_commit": cnt[region]["commit"],
                               "base_races": part["base_races"], "skip_base": part["skip_base"], "select": part["select"],
                               "window_same": part["window_same"]}
        planned += part["n_planned"]["n"]
        del rows, part
        gc.collect()
    res["candidates"] = {c.cid: found[c.cid] for c in CANDS}
    text, md = finish(res)
    if res["meta"]["n_tried"] != planned:
        raise SystemExit(f"出した区間の数 {res['meta']['n_tried']} が counts の n {planned} と合わない")
    if OUT.exists():
        raise SystemExit(f"{rel(OUT)} があるので止める(1 回だけ)")
    OUT.write_text(text, encoding="utf-8")
    REPORT.write_text(md, encoding="utf-8")
    print(f"{rel(OUT)} sha256 {hashlib.sha256(OUT.read_bytes()).hexdigest()[:12]} n {res['meta']['n_tried']}")
    return res


# ---- 報告の表 ------------------------------------------------------------------------------------------
def f1(v, signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v:+.1f}" if signed else f"{v:.1f}"


def f_iv(x: dict | None, signed: bool = False) -> str:
    if not x or x.get("est") is None:
        return "—"
    if x.get("lo") is None or x.get("hi") is None:
        return f1(x["est"], signed)
    return f"{f1(x['est'], signed)} [{f1(x['lo'], signed)}, {f1(x['hi'], signed)}]"


def f_half(x: dict | None, signed: bool = True) -> str:
    if not x:
        return "—"
    return " / ".join(f1(v, signed) for v in x["half"])


def f_word(x: dict | None, n: int) -> str:
    if not x:
        return "—"
    w = x.get("word")
    if w is None:
        return "—"
    if w in (NO_DIFF, NA):
        return w
    w = f"{w}・{n} 本の中の 1 本"
    if x.get("remain") is None:
        return "残るは計算できない・" + w
    return ("残る・" + w) if x["remain"] else w


def f_diff(x: dict | None) -> str:
    return f"{NA}(頭数 0)" if x is None else f_iv(x, True)


def report(res: dict) -> str:
    m, cs = res["meta"], res["candidates"]
    n = m["n_tried"]
    jp, nap, ep = m["periods"]["jra"], m["periods"]["nar"], m["periods"]["⑥"]
    calc = [(cid, x) for cid, x in cs.items() if x["tool"] != "market"]
    L = ["# phase299 強い特徴 10 個の回収率(全場版・設計書 7 章)", "", HEAD_LINE, "",
         f"- 窓: 中央 {jp[0]}〜{jp[1]}・地方 {nap[0]}〜{nap[1]}(⑥ は {ep[0]}〜{ep[1]})。特徴を見つけたのと同じ窓なので、"
         "良く見える側に偏る。確定オッズの払戻で、発走前のオッズではない。お金の判断(R4)には使わない。",
         "- 回収率 = 100 円ずつ買ったときの払戻の平均(%)。払戻の記録の無いレースは、その券種の回収率からだけ外した"
         "(件数は最後の表)。全馬 = 同じレースの出走馬すべて。",
         "- 差 = 特徴の群 − 比べる群(ポイント)。[ ] は開催日で振った 95% 区間(2,000 回)。前半 / 後半は点推定"
         "(中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06、⑥ は 2024-07〜2025-06 / 2025-07〜2026-06)。",
         f"- 差の区間が 0 をまたげば「{NO_DIFF}」。またがない物には「{n} 本の中の 1 本」を添えた。"
         "残る = 区間が 0 をまたがず、前半・後半の点推定が同じ符号。回収率そのものには言葉を付けない。",
         "- 副 = 人気(確定の単勝オッズの順、同じオッズは馬番の順)で 1〜3 番人気と 4 番人気以下に分けた同じ量"
         "(区間は差だけ)。",
         f"- 出した区間は {n} 本(差 {m['n_diff']}・回収率そのもの {m['n_level']})。⑨ は all/market.json の写しで、"
         "この n に入れていない(market の n の中の数字)。", "",
         "## 候補と群", "",
         "| 候補 | 元の道具の範囲 | 特徴の群 | 比べる群 | レース | 開催日 |", "|---|---|---|---|---|---|"]
    for cid, x in cs.items():
        c = x["counts"]
        L.append(f"| {cid} {x['label']} | {x['tool']}: {x['scope']} | {x['feature']} | {x['compare']} | "
                 f"{c['races']:,} | {c['blocks']:,} |")
    for kind in KINDS:
        hk = f"{kind}_horses"
        L += ["", f"## 主 {KIND_JP[kind]}の回収率(%)", "",
              "| 候補 | 頭数 特徴 / 比べる / 全馬 | 特徴 [95%] | 比べる [95%] | 全馬 [95%] | 差 [95%] | 前半 / 後半 | 言葉 |",
              "|---|---|---|---|---|---|---|---|"]
        for cid, x in calc:
            r, h = x["主"][kind], x["主"]["heads"]
            L.append(f"| {cid} {x['label']} | {h['特徴'][hk]:,} / {h['比べる'][hk]:,} / {h['全馬'][hk]:,} | "
                     f"{f_iv(r['roi']['特徴'])} | {f_iv(r['roi']['比べる'])} | {f_iv(r['roi']['全馬'])} | "
                     f"{f_diff(r['diff'])} | {f_half(r['diff'])} | {f_word(r['diff'], n)} |")
    for kind in KINDS:
        hk = f"{kind}_horses"
        L += ["", f"## 副 人気で分けた{KIND_JP[kind]}の回収率(%)", "",
              "| 候補 | 人気 | 頭数 特徴 / 比べる / 全馬 | 特徴 | 比べる | 全馬 | 差 [95%] | 前半 / 後半 | 言葉 |",
              "|---|---|---|---|---|---|---|---|---|"]
        for cid, x in calc:
            for b in BANDS:
                r, h = x[b][kind], x[b]["heads"]
                L.append(f"| {cid} {x['label']} | {b} | {h['特徴'][hk]:,} / {h['比べる'][hk]:,} / {h['全馬'][hk]:,} | "
                         f"{f_iv(r['roi']['特徴'])} | {f_iv(r['roi']['比べる'])} | {f_iv(r['roi']['全馬'])} | "
                         f"{f_diff(r['diff'])} | {f_half(r['diff'])} | {f_word(r['diff'], n)} |")
    if "⑨" in cs:
        x = cs["⑨"]
        c, mn = x["counts"], x["market_n_tried"]
        L += ["", f"## ⑨ {x['label']}(all/market.json の写し)", "",
              f"計算せずに写した。比べる群は無く、場 − 基準(地方 全場の 7番人気以下との差)を並べた。言葉の n は market の {mn} 本。"
              f"頭数 {c['horses']:,}(単勝の記録 {c['win_pay_horses']:,}・複勝の記録 {c['place_pay_horses']:,})。", "",
              "| 券種 | 佐賀 7番人気以下 [95%] | 前半 / 後半 | 場 − 基準 [95%] | 前半 / 後半 | 言葉 |", "|---|---|---|---|---|---|"]
        for kind in KINDS:
            a, d = x[f"{kind}_roi"], x[f"diff_{kind}_roi"]
            L.append(f"| {KIND_JP[kind]} | {f_iv(a)} | {f_half(a, False)} | {f_iv(d, True)} | {f_half(d)} | {f_word(d, mn)} |")
    L += ["", "## 件数", "",
          "| 候補 | レース | 前半 / 後半 | 開催日 | 単勝の払戻の無いレース | 複勝の払戻の無いレース | 元の道具の counts との照合 |",
          "|---|---|---|---|---|---|---|"]
    for cid, x in cs.items():
        c = x["counts"]
        if x["tool"] == "market":
            hr = c["half_races"]
            L.append(f"| {cid} {x['label']} | {c['races']:,} | {hr[0]:,} / {hr[1]:,} | {c['blocks']:,} | "
                     f"{c['no_win_pay_races']:,} | {c['no_place_pay_races']:,} | market.json と同じ |")
            continue
        o = c.get("orig", {})
        L.append(f"| {cid} {x['label']} | {c['races']:,} | {c['races_half'][0]:,} / {c['races_half'][1]:,} | "
                 f"{c['blocks']:,} | {c['win_pay']['races_without']:,} | {c['place_pay']['races_without']:,} | "
                 f"{'同じ' if o.get('same') else '違う'}({o.get('file', '—')}) |")
    nanx = []
    for cid, x in calc:
        for key in ("主", *BANDS):
            for kind in KINDS:
                r = x[key][kind]
                for name, v in [*((f"回収率 {role}", r["roi"][role]) for role in ROLES), ("差", r["diff"])]:
                    if v and v.get("nan_reps"):
                        nanx.append(f"{cid} {key} {KIND_JP[kind]} {name} {v['nan_reps']} 回")
    L += ["", "引き直しで分母が 0 になった回は区間から外した: " + ("、".join(nanx) if nanx else "なし") + "。"]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) ---------------------------------------------------------------------------
def tiny_world() -> tuple[list, dict, dict]:
    """2 レースの作り物(中京 芝 1600m・8 頭)。1 つ目は単勝・複勝の記録あり、2 つ目は単勝の記録だけ無い。"""
    odds = [2.0, 3.0, 5.0, 8.0, 10.0, 15.0, 20.0, 30.0]
    spec = (("2022-05-01", "202205010701", {2: 300}, True, {2: 150, 6: 500, 8: 900}),
            ("2023-05-01", "202305010701", {}, False, {1: 120, 3: 200, 7: 700}))
    races, base, tc = [], {}, {}
    for d, rid, wp, has_w, pp in spec:
        runners = [ha.Runner(f"t{rid}{i}", i, 9, None, None, None, odds[i - 1]) for i in range(1, 9)]
        rec = ha.RaceRec(rid, d, "07", "芝", 1600, "良", runners)
        rec.win_pay, rec.has_win_pay = dict(wp), has_w
        rec.place_pay, rec.has_place_pay = dict(pp), True
        races.append(rec)
        base[rid] = {"venue": "中京", "date": d, "surface": "芝", "distance": 1600, "level": "作り物", "n": 8,
                     "numbers": list(range(1, 9))}
        tc[rid] = "良"
    return races, base, tc


def fake_world(seed: int, plant: float, days: int = 400, no_pay: float = 0.05) -> tuple[list, dict, dict]:
    """作り物の中央 2 場(中京・東京)× days 日 × 8 レース(芝 1600・2000、ダ 1400・1800)。毎レース 1 頭を取消にする。

    勝ち馬は確率 p で、2・3 着は残りから同じ確率で引く。単勝の払戻 = 0.8 / p × 100、複勝 = 0.8 / P(3着内) × 100 なので、
    どの馬も回収率の見込みは 80%。植える(plant > 0)と、中京の芝の内枠(②の特徴の群)の払戻だけ (1 + plant) 倍になり、
    差の見込みは 0.8 × plant(単勝・複勝・人気の 2 つとも)。単勝・複勝の記録をそれぞれレースの no_pay だけ抜く。
    """
    rng = np.random.default_rng(seed)
    code = {v: k for k, v in cf.JRA_NAME.items()}
    races, base, tc = [], {}, {}
    d0 = _date(2021, 1, 2).toordinal()
    for vi, v in enumerate(("中京", "東京")):
        for di in range(days):
            d = _date.fromordinal(d0 + di * 3 + vi).isoformat()
            for k in range(8):
                surf = "芝" if k < 4 else "ダート"
                dist = (1600, 2000)[k % 2] if k < 4 else (1400, 1800)[k % 2]
                rid = f"{d.replace('-', '')}{code[v]}{k:02d}"
                n = int(rng.integers(8, 17))
                nums = list(range(1, n + 2))
                nums.pop(int(rng.integers(0, n + 1)))
                p = rng.dirichlet(np.full(n, 4.0))
                odds = 0.8 / p
                g = gate.gate_groups(nums)
                w = int(rng.choice(n, p=p))
                others = [int(i) for i in rng.choice([i for i in range(n) if i != w], size=2, replace=False)]
                fin = {w: 1, others[0]: 2, others[1]: 3}
                runners = [ha.Runner(f"h{rid}{num:02d}", num, fin.get(i, 9), None, None, None, float(odds[i]))
                           for i, num in enumerate(nums)]
                rec = ha.RaceRec(rid, d, code[v], surf, dist, "良", runners)
                boost = [(1.0 + plant) if (v == "中京" and surf == "芝" and g[num] == 0) else 1.0 for num in nums]
                if rng.random() >= no_pay:
                    rec.win_pay, rec.has_win_pay = {nums[w]: int(round(odds[w] * 100 * boost[w]))}, True
                if rng.random() >= no_pay:
                    for i in (w, *others):
                        pin = p[i] + (1.0 - p[i]) * 2.0 / (n - 1)
                        rec.place_pay[nums[i]] = int(round(0.8 / pin * 100 * boost[i]))
                    rec.has_place_pay = True
                races.append(rec)
                base[rid] = {"venue": v, "date": d, "surface": surf, "distance": dist, "level": "作り物", "n": n,
                             "numbers": sorted(nums)}
                tc[rid] = "良"
    return races, base, tc


def _direct(sel: list, c: Cand, scope, kind: str, role: str, band: int | None = None, date_ok=None,
            weight: dict | None = None) -> float:
    """1 頭ずつ足す回収率(行・Cube を通さない。枠の群と人気はここで別に書いた規則で決める)。"""
    num = den = 0.0
    for r, b in sel:
        if not scope.has(b["venue"], b["surface"], b["distance"], "良") or (date_ok and not date_ok(b["date"])):
            continue
        if not (r.has_win_pay if kind == "win" else r.has_place_pay):
            continue
        pay = r.win_pay if kind == "win" else r.place_pay
        nums = sorted(x.number for x in r.runners)
        n = len(nums)
        rank = {x: i + 1 for i, x in enumerate(nums)}
        prank = {x.number: i + 1 for i, x in enumerate(sorted(r.runners, key=lambda y: (y.odds, y.number)))}
        w = 1.0 if weight is None else weight[b["date"]]
        for x in r.runners:
            g = 0 if 3 * rank[x.number] <= n else (2 if 3 * rank[x.number] > 2 * n else 1)
            if (role == "特徴" and g != c.feat) or (role == "比べる" and g != c.cmp):
                continue
            if band is not None and (0 if prank[x.number] <= 3 else 1) != band:
                continue
            num += w * pay.get(x.number, 0) / 100.0
            den += w
    return num / den if den else NAN


def selftest() -> None:
    fails: list[str] = []

    def check(ok: bool, msg: str) -> None:
        print(("OK  " if ok else "NG  ") + msg)
        if not ok:
            fails.append(msg)

    def stops(fn) -> bool:
        try:
            fn()
        except SystemExit:
            return True
        return False

    def close(a, b, tol: float = 0.006) -> bool:
        return a is not None and np.isfinite(b) and abs(a - b) < tol

    def se(x: dict) -> float:
        return (x["hi"] - x["lo"]) / (2 * 1.96)

    c2, c4, c6 = CAND["②"], CAND["④"], CAND["⑥"]
    fake_w = {"fake": True}

    # 1. 小さな作り物(手で数えた値と一致・単勝の記録だけ無いレース・分母 0 の回・人気で片方が 0 頭)
    races, base, tc = tiny_world()
    sel, _ = market.select(races, base)
    sc = {s.name: s for s in gate.make_scopes("jra", gate.infos_from_base(base, tc), "all")}
    rows = gate_rows(c2, sel, sc[c2.scope])
    cnt = cand_counts(c2, rows, None)
    res = analyze(c2, rows)
    w, p = res["主"]["win"], res["主"]["place"]
    check(cnt["horses"] == {"特徴": 4, "比べる": 6, "全馬": 16}
          and cnt["win_pay"]["horses"] == {"特徴": 2, "比べる": 3, "全馬": 8}
          and cnt["place_pay"]["horses"] == {"特徴": 4, "比べる": 6, "全馬": 16}
          and (cnt["win_pay"]["races"], cnt["win_pay"]["races_without"]) == (1, 1)
          and (cnt["place_pay"]["races"], cnt["place_pay"]["races_without"]) == (2, 0),
          "小: 単勝の記録だけ無いレースは単勝の分母からだけ外れ、複勝と頭数には残る(件数)")
    check(close(w["roi"]["特徴"]["est"], 150) and close(w["roi"]["比べる"]["est"], 0) and close(w["roi"]["全馬"]["est"], 37.5)
          and close(p["roi"]["特徴"]["est"], 67.5) and close(p["roi"]["比べる"]["est"], 350)
          and close(p["roi"]["全馬"]["est"], 160.625, 0.011),
          "小: 手で数えた回収率と一致(単勝 150 / 0 / 37.5、複勝 67.5 / 350 / 160.6)")
    check(close(w["diff"]["est"], 150) and w["diff"]["half"][1] is None and w["diff"]["remain"] is None
          and w["diff"]["nan_reps"] > 0 and w["diff"]["word"] == WORDS[0],
          f"小: 単勝の差 +150、後半は記録が無く値なし・分母 0 の回 {w['diff']['nan_reps']} を外す・「残る」は判定しない")
    check(close(p["diff"]["est"], -282.5) and p["diff"]["word"] == WORDS[1] and p["diff"]["remain"] is True,
          "小: 複勝の差 −282.5、前半・後半とも負で「残る」")
    check(all(res[b][k]["diff"] is None for b in BANDS for k in KINDS)
          and cnt["n_planned"] == {"n": 8, "差": 2, "回収率そのもの": 6}
          and count_n({"②": {**cand_meta(c2), **res}}) == cnt["n_planned"],
          "小: 人気で分けると片方の群が 0 頭 → 差を出さず n にも数えない(n = 8 が counts と run で同じ)")

    # 2. 植えた(特徴の群の払戻 ×1.5 → 見込み +40pt)と植えない
    res_plant = cnt_plant = None
    for plant, seed in ((0.5, 11), (0.0, 12)):
        tag = f"植えた ×{1 + plant:.1f}" if plant else "植えない"
        races, base, tc = fake_world(seed, plant)
        sel, skip = market.select(races, base)
        check(skip["出走馬が base と違う"] == 0 and skip["base にあり load_races に無い"] == 0, f"[{tag}] base と load_races が合う")
        sc = {s.name: s for s in gate.make_scopes("jra", gate.infos_from_base(base, tc), "all")}
        s2 = sc[c2.scope]
        rows = gate_rows(c2, sel, s2)
        cnt = cand_counts(c2, rows, None)
        in_scope = [(r, b) for r, b in sel if b["venue"] == "中京" and b["surface"] == "芝"]
        check(cnt["races"] == len(in_scope) and {x.race_id for x in rows} == {r.race_id for r, _ in in_scope},
              f"[{tag}] 範囲(中京の芝)のレースだけが行になる({cnt['races']} レース)")
        gpart, _ = gate.count_core("jra", base, Counter(), tc, fake_w, {}, "all")
        part = {"window": fake_w, "candidates": {"②": cnt}}
        bad = check_orig("jra", part, {"gate": {"jra": gpart}})
        check(not bad and cnt["orig"]["same"] and part["window_same"] == {"gate": True},
              f"[{tag}] 枠の群の頭数が gate.count_core の数え方と同じ({cnt['orig']['mine']['horses']})")
        nw = sum(1 for r, _ in in_scope if not r.has_win_pay)
        npl = sum(1 for r, _ in in_scope if not r.has_place_pay)
        check(cnt["win_pay"]["races_without"] == nw > 0 and cnt["place_pay"]["races_without"] == npl > 0,
              f"[{tag}] 払戻の記録の無いレースの数(単勝 {nw}・複勝 {npl})")
        res = analyze(c2, rows)
        hs = gate.HALF_START["jra"]
        ok = True
        for kind in KINDS:
            for role in ROLES:
                got = res["主"][kind]["roi"][role]
                ok = ok and close(got["est"], 100 * _direct(sel, c2, s2, kind, role))
                ok = ok and close(got["half"][0], 100 * _direct(sel, c2, s2, kind, role, date_ok=lambda d: d < hs))
                ok = ok and close(got["half"][1], 100 * _direct(sel, c2, s2, kind, role, date_ok=lambda d: d >= hs))
            for bi, b in enumerate(BANDS):
                d = _direct(sel, c2, s2, kind, "特徴", band=bi) - _direct(sel, c2, s2, kind, "比べる", band=bi)
                ok = ok and close(res[b][kind]["diff"]["est"], 100 * d)
        check(ok, f"[{tag}] 回収率(全体・前半・後半)と人気で分けた差が、1 頭ずつ足した値と一致")
        cube = Cube(c2, rows)
        W = cube.weights(SEED + c2.no)
        B = cube.boot(W)
        for b in (0, N_BOOT - 1):
            wm = dict(zip(cube.dates, W[b]))
            ok = all(abs(float(roi(B[b], None, role, kind)) - _direct(sel, c2, s2, kind, role, weight=wm)) < 1e-9
                     for kind in KINDS for role in ROLES)
            ok = ok and all(abs(float(roi(B[b], bi, "特徴", kind) - roi(B[b], bi, "比べる", kind))
                                - (_direct(sel, c2, s2, kind, "特徴", band=bi, weight=wm)
                                   - _direct(sel, c2, s2, kind, "比べる", band=bi, weight=wm))) < 1e-9
                            for kind in KINDS for bi in (0, 1))
            check(ok, f"[{tag}] 振りの {b + 1} 回目: 回収率と人気で分けた差が、同じ重みで 1 頭ずつ足した値と一致")
        dd = roi(B, None, "特徴", "win") - roi(B, None, "比べる", "win")
        lo, hi = np.percentile(dd[np.isfinite(dd)], [2.5, 97.5])
        check(close(res["主"]["win"]["diff"]["lo"], lo * 100) and close(res["主"]["win"]["diff"]["hi"], hi * 100),
              f"[{tag}] 区間は同じ seed の振りのパーセンタイル")
        ivs = [res["主"][k]["roi"][r] for k in KINDS for r in ROLES] + [res[key][k]["diff"] for key in ("主", *BANDS) for k in KINDS]
        check(all(x["lo"] <= x["est"] <= x["hi"] for x in ivs), f"[{tag}] すべての区間が点推定を含む({len(ivs)} 本)")
        diffs = [(key, k, res[key][k]["diff"]) for key in ("主", *BANDS) for k in KINDS]
        for key, k, x in diffs:
            print(f"     [{tag}] {key} {KIND_JP[k]} 差 {f_iv(x, True)} 前半/後半 {f_half(x)} {f_word(x, 99)}"
                  f" z {x['est'] / se(x):+.1f}")
        if plant:
            want = 0.8 * plant * 100
            check(all(x["lo"] > 0 and abs(x["est"] - want) < 4 * se(x) for _, _, x in diffs),
                  f"[{tag}] 植えた差(見込み +{want:.0f}pt)が主・副とも正の向きで、大きさも区間の幅の中")
            check(res["主"]["win"]["diff"]["word"] == WORDS[0] and res["主"]["place"]["diff"]["remain"] is True,
                  f"[{tag}] 言葉は「{WORDS[0]}」、前半・後半もそろって「残る」")
            res_plant, cnt_plant = res, cnt
        else:
            check(all(abs(x["est"]) < 3.5 * se(x) for _, _, x in diffs), f"[{tag}] 差は主・副とも 0 付近(|z| < 3.5)")
            allr = [res["主"][k]["roi"]["全馬"] for k in KINDS]
            check(all(abs(x["est"] - 80.0) < 4 * se(x) for x in allr),
                  f"[{tag}] 全馬の回収率は見込みの 80% 付近(単勝 {allr[0]['est']}・複勝 {allr[1]['est']})")
            print(f"     [{tag}] 0 を含む差の区間 {sum(x['lo'] <= 0 <= x['hi'] for _, _, x in diffs)}/{len(diffs)}")

    # 3. 位置・経験の群の写し方(元の道具の数え方と同じ頭数になるか)
    rc = position.regs("all")["jra"]
    pbase, psel, pre = {}, [], {}
    pspec = (("202206010101", "2022-06-01", "ダート", 1700, True, {1: 0, 2: 0, 3: 1, 4: 2, 5: 2, 6: -1}),
             ("202306010102", "2023-06-01", "ダート", 1700, False, {i: -1 for i in range(1, 7)}),
             ("202306010103", "2023-06-01", "芝", 1200, True, {1: 0, 2: 0, 3: 1, 4: 1, 5: 2, 6: 2}))
    for rid, d, surf, dist, used, groups in pspec:
        r = ha.RaceRec(rid, d, "01", surf, dist, "良", [ha.Runner(f"q{rid}{i}", i, 9, None, None, None, float(i + 1))
                                                       for i in range(1, 7)])
        r.has_win_pay = r.has_place_pay = True
        b = {"venue": "札幌", "date": d, "surface": surf, "distance": dist, "level": "作り物", "n": 6,
             "numbers": list(range(1, 7))}
        pbase[rid] = b
        psel.append((r, b))
        pre[rid] = {"n": 6, "m": sum(v >= 0 for v in groups.values()), "used": used, "groups": groups}
    prow, excl = position_rows(c4, psel, pre)
    pcnt = cand_counts(c4, prow, excl)
    pstored = {"jra": {"window": fake_w, "scopes": position.scope_counts(rc, pbase, pre)}}
    bad = check_orig("jra", {"window": fake_w, "candidates": {"④": pcnt}}, {"position": _norm(pstored)})
    check(excl == 1 and [x.role for x in prow] == [0, 0, 2, 1, 1, 2] and not bad,
          "位置: 7 割未満のレースは入れない・前 = 特徴・後ろ = 比べる・中と位置なしはほか・position.scope_counts と同じ頭数")
    ev, feats, esel = {}, {}, []
    egs = (0, 2, 1, 3, 2)  # 巧者・初めて・経験だけ・過去走不足・初めて
    for k, d in enumerate(("2024-08-01", "2025-08-01")):
        rid = f"{d.replace('-', '')}500{k}"
        r = ha.RaceRec(rid, d, "50", "ダート", 1400, "良", [ha.Runner(f"e{k}{i}", i, 9, None, None, None, float(i + 1))
                                                          for i in range(1, 6)])
        r.has_win_pay = r.has_place_pay = True
        b = {"venue": "園田", "date": d, "surface": "ダート", "distance": 1400, "level": "C", "n": 5,
             "numbers": list(range(1, 6))}
        ev[rid] = {**b, "tc": "50"}
        esel.append((r, b))
        for i, eg in zip(range(1, 6), egs):
            feats[(rid, f"e{k}{i}")] = (eg, 0, -1, False, "50", "兵庫")
    prep = {"ev": ev, "feats": feats}
    erow = experience_rows(c6, esel, prep)
    ecnt = cand_counts(c6, erow, None)
    estored = {"nar": {"window": fake_w, "check": experience.count_check("nar", prep, "all")}}
    bad = check_orig("nar", {"window": fake_w, "candidates": {"⑥": ecnt}}, {"experience": _norm(estored)})
    check([x.role for x in erow[:5]] == [1, 0, 2, 2, 0] and ecnt["races_half"] == [1, 1] and not bad,
          "経験: 初めて = 特徴・巧者 = 比べる・ほかはほか、前半は HALF_END 以前、experience.count_check と同じ頭数")
    check(stops(lambda: experience_rows(c6, esel[:1], prep)), "経験: 評価のレースが load_races に無ければ止まる")
    estored_bad = _norm(estored)
    estored_bad["nar"]["check"]["scopes"]["園田"]["経験"]["初めて"] += 1
    check(bool(check_orig("nar", {"window": fake_w, "candidates": {"⑥": ecnt}}, {"experience": estored_bad})),
          "経験: 元の道具の頭数と 1 違えば照合で止まる")

    # 4. ⑨ の写し
    g9 = {k: {"est": 70.0 + i, "lo": 60.0, "hi": 80.0 + i, "half": [65.0, 75.0], "word": None, "remain": None, "nan_reps": 0}
          for i, k in enumerate(M9["keys"])}
    grp = M9["group"]
    heads9 = {"races": 10, "half_races": [5, 5], "blocks": 4, "win_pay_races": 10, "place_pay_races": 10,
              "no_win_pay_races": 0, "no_place_pay_races": 0, "horses": {grp: 30}, "win_pay_horses": {grp: 30},
              "place_pay_horses": {grp: 30}}
    fake_market = {"meta": {"n_tried": 999}, "scopes": {M9["scope"]: {**heads9, "groups": {grp: g9}}}}
    raw = json.dumps(fake_market, ensure_ascii=False).encode("utf-8")
    c9 = copy9_counts(raw, {"nar": {"scopes": {M9["scope"]: heads9}}})
    got = copy9(raw, c9)
    check(not check9(c9) and c9["horses"] == 30 and all(got[k] == g9[k] for k in M9["keys"]) and got["market_n_tried"] == 999,
          "⑨: 4 つのキーをそのまま写す(頭数は market_counts.json と market.json で同じ)")
    check(stops(lambda: copy9(raw + b" ", c9)), "⑨: counts の後に market.json が変われば止まる")
    broken = json.loads(raw)
    del broken["scopes"][M9["scope"]]["groups"][grp]["diff_place_roi"]
    c9b = copy9_counts(json.dumps(broken).encode("utf-8"), {"nar": {"scopes": {M9["scope"]: heads9}}})
    check(check9(c9b) == ["⑨ market.json に diff_place_roi が無い"], "⑨: キーが欠けていれば counts で止める")

    # 5. counts との突き合わせ
    part = {"window": fake_w, "base_races": 1, "skip_base": {}, "select": {}, "candidates": {"②": cnt_plant, "⑨": c9}}
    part["n_planned"] = region_n(part)
    stored_p = {"commit": "x", "made_at": "y", "source": {}, **_norm(part)}
    check(not counts_diff(part, stored_p), "counts と同じなら通る(commit・made_at・source は比べない)")
    worse = _norm(stored_p)
    worse["candidates"]["②"]["win_pay"]["races"] += 1
    check(counts_diff(part, worse) == ["candidates.②"], "払戻の記録のあるレースが 1 違えば run は止まる")

    # 6. json と md(run と同じ finish を通す)
    whole = {"meta": base_meta(), "candidates": {"②": {**cand_meta(c2), "counts": cnt_plant, **res_plant},
                                                 "⑨": {**cand_meta(CAND["⑨"]), "counts": c9, **got}}}
    text, md = finish(whole)
    back = json.loads(text)
    check(back["meta"]["n_tried"] == cnt_plant["n_planned"]["n"] == 12, f"json にでき(nan なし)、n = counts の n = {back['meta']['n_tried']}")
    check(md.splitlines()[2] == HEAD_LINE, "md の頭に「" + HEAD_LINE + "」")
    check("有意" not in md and "確認" not in md.replace(NO_DIFF, ""), f"md に「有意」が無く、「確認」は「{NO_DIFF}」の中だけ")
    print("")
    print("---- md の見本(植えた作り物と ⑨ の作り物)----")
    print(md)
    if fails:
        raise SystemExit(f"selftest NG {len(fails)} 件")
    print("selftest OK")


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")  # cp932 で出せない文字(− 〜 など)で落ちないように
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="phase299 強い特徴 10 個の回収率(設計書 7 章)")
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    a = ap.parse_args()
    if a.mode == "counts":
        sys.exit(counts(a.region))
    if a.mode == "run":
        if a.region != "both":
            raise SystemExit("run は両方の地域を 1 回で")
        run()
        return
    selftest()


if __name__ == "__main__":
    main()
