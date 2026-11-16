"""phase299 場のカルテ 1 段目 — 人気の信頼度: この場は固いか荒れるか(2026-11-16、記述・α なし)。

設計書: reports/phase299_venue_profile_design.md v1.1(1 章・2 章 共通の決め・3.4 人気の信頼度)。
問い: この場は固いか荒れるか。どの人気の帯が市場の見込みより来る・来ないか。回収率はどうか。

結果を読む前に固定した物(設計書 2 章・3.4 を写した。この docstring を書いてコミットしてから counts → run を 1 回):
- 場: 東京(中央 05)・盛岡(35)・水沢(36)・園田(50)。基準 = 同じ地域の全場(中央 10 場・地方 14 場)。盛岡の芝は数だけ。
- 窓: 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)、
      地方 2023-10-01〜2026-06-30(class_front.load("nar") = db_window_nar)。DB を直に開かない。
      古い年・2025(中央)・取り置き・前向きは読まない。
- レース: class_front.base_races の集合(障害・新馬・直線・帯広・地方の芝・レベルを読めない・5 頭未満・
  通過順のある馬が 8 割未満を除く)と horse_aptitude.load_races の両方にあるレース。
  base にあって load_races に無いレースは数を出す(counts と run で突き合わせる)。出走馬(単勝オッズのある馬)が
  base と 1 頭でも違うレースがあれば止まる。
- 市場の見込み: class_front と同じ。中央は phase37 の固定 tb._market(tb.P37_MARKET, "market")、
  地方は ダート・帯広除きの後に ha.market(fit_period=le.NAR_FIT)。どちらも load_races の全レースに付けてから base に絞る。
- 群(3.4): 単勝オッズ(確定)のレースの中の順位(同じオッズは馬番の順)で 1番人気・2〜3番人気・4〜6番人気・7番人気以下。
- 主: 群ごとの (3着内 − exp3)(pt)。正 = 市場の見込みより来る。
- 副: 群ごとの (勝ち − expw)(pt)、単勝・複勝の回収率(確定の払戻。100 円あたり = 払戻 ÷ 100 の平均、%)、
  素の勝率・3着内率と見込みの平均(点推定だけ)。回収率は払戻の記録のあるレースだけで数え、記録の無いレースは
  回収率からだけ外して件数を出す(主・副の差と頭数には入る)。
- 範囲: 場の全体・東京の芝/ダ・基準(コース別には分けない。1番人気は 1 レース 1 頭で細るため)。
  基準の取り方: 場の全体 → 同じ地域の全場、東京の芝/ダ → 中央全場の同じ芝ダ。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・2,000 回・seed 固定(SEED + 場の通し番号)。
  場ごとに振り(class_front_pt.Venue.boot と同じ形)、基準は全場の振りの和。場と基準は同じ引き直しの中で出し、
  「場 − 基準」も各回で引いて区間を出す。区間は 主・勝ち − expw・単勝の回収率・複勝の回収率の 4 つに、
  場・基準・場 − 基準のそれぞれで付ける。
- 半分: 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06(点推定だけ)。
  「残る」= 全体の区間が 0 をまたがず、前半・後半の点推定が同じ符号(区間の側と同じ向き)。
- 試した本数 n = 出した区間の数(前半・後半の点推定は数えない)。counts の段で範囲と頭数から決まる(n_planned)。
  run はそれと出した区間の数が合わなければ止まる。区間が 0 をまたがない物には「n 本の中の 1 本」を添える。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
- 設計書が決めていない所(この道具の読み。報告で聞く):
  ・場・基準の回収率そのものには言葉と「残る」を付けない(比べる先を決めていない)。区間は付けて n に数える。
    回収率の「場 − 基準」は 0 を比べる先として言葉と「残る」を付ける。
  ・頭数が 0 の群(その範囲に 7番人気以下が 1 頭もいないなど)は区間を出さず n に数えない。
- 守り: 中央は data/raw/jravan/keiba_jv.lock があるか、keiba_jv.db の更新時刻が 2026-11-16 21:00 より前なら読まずに止まる
  (今夜 21:00 からの週次の更新が書くため)。run は market.json があれば止まる。counts と件数・窓・除いた数・範囲・
  払戻の記録・n が合わなければ止まる。市場の見込みが付いていない(exp3・expw が 0、和がおかしい)なら書く前に止まる。
  基準の範囲に払戻の記録のあるレースが 1 つも無ければ止まる。json と md を両方作り終えてから書く。

全場版(設計書 6 章、v1.2。2026-11-16 夜。`--scope all` のときだけ。既定 `--scope four` = 上の 4 場は何も変えない):
- 場: 中央 10 場・地方 14 場(cf.JRA_NAME・cf.NAR_NAME の全部)。帯広は入れない(今と同じ)。地方の芝(盛岡)は数だけ(今と同じ)。
- 範囲: 各場の全体・中央は各場の芝/ダ・基準(今と同じ 中央 全場・中央 全場 芝/ダート・地方 全場)。コース別には分けない
  (3.4 と同じ)。範囲の名前・json のキーは 4 場の版と同じ作り(「中央 札幌 全体」「中央 札幌 芝」「地方 門別 全体」など)。
  2 章・3.4 の決め(群・量・基準・区間・seed・半分)は変えないので、4 場の範囲の数字は 4 場の版と同じになる。
- 前半か後半の点推定が出ない範囲(0 レース。京都は 2023-04 の再開で中央の前半が無い)は「残る」を判定しない:
  json は half の空の側が null・remain が null・word は全体の区間から今までどおり。md は「残るは計算できない・…」と書く。
  区間は全体で出し、n に数える。(4 場の版では remain が null なのは場・基準の回収率そのもの = word も null のときだけ。)
- 出力: reports/phase299_logs/all/market_counts.json・all/market.json・all/market.md(フォルダが無ければ作る)。
  run は all/market.json があれば止まり、all/market_counts.json と件数・窓・範囲・n が合わなければ止まる(既定と同じ守り)。
- 試した本数 n は全場版の中で数える(4 場の範囲も入る)。全部の群に頭数と払戻の記録があれば 中央 48 + 96 × 10・地方 16 + 32 × 14。
- counts --scope all は、同じ読み込みから既定(4 場)の件数も作り、コミット済みの market_counts.json と CHECK_KEYS で
  突き合わせて結果を表示する(表示だけ。既定のファイルには書かない・止めない)。

使い方:
  uv run python reports/phase299_logs/market.py counts [--region nar|jra|both] [--scope four|all]
      着順・払戻の額の集計を出さない。何度でも。market_counts.json(all は all/market_counts.json)の指定の地域だけを書き換える
      (範囲ごとのレース数・群ごとの頭数・払戻の記録のあるレース数と頭数・前半/後半のレース数・除いた数・窓・HEAD・n)。
  uv run python reports/phase299_logs/market.py run [--scope four|all]   1 回だけ → market.json・market.md(all は all/ の下)
  uv run python reports/phase299_logs/market.py selftest   DB を使わない作り物で run と同じ道を通す(標準出力だけ。4 場と全場の両方の形)
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date as _date, datetime
from pathlib import Path
from typing import NamedTuple

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import describe  # noqa: E402

OUT, REPORT, COUNTS = HERE / "market.json", HERE / "market.md", HERE / "market_counts.json"
PERIOD = cf.PERIOD  # 中央 2021-01-01〜2024-12-31・地方 2023-10-01〜2026-06-30
HALF_START = {"jra": "2023-01-01", "nar": "2025-03-01"}  # 後半の最初の日(前半はこれより前)
REGIONS = ("jra", "nar")
TAG = {"jra": "中央", "nar": "地方"}
TARGET = {"jra": ("東京",), "nar": ("盛岡", "水沢", "園田")}
SURF_SPLIT = ("東京",)  # 芝/ダを分けて出す場
SURFACES = ("芝", "ダート")
VENUES = {"jra": tuple(cf.JRA_NAME.values()), "nar": tuple(cf.NAR_NAME.values())}
ALL_VENUES = VENUES["jra"] + VENUES["nar"]  # seed の通し番号の順
GROUPS = ("1番人気", "2〜3番人気", "4〜6番人気", "7番人気以下")
# 頭数・3着内・exp3・勝ち・expw・単勝の払戻の記録のある頭数・単勝の払戻 ÷ 100・複勝の同じ 2 つ
VALS = ("cnt", "top3", "exp3", "win", "expw", "wcnt", "wret", "pcnt", "pret")
QTYS = ("top3", "win", "win_roi", "place_roi")  # 区間を付ける量(top3 = 主)
MAIN_Q = ("top3",)
N_BOOT, SEED = 2000, 2990400
MORIOKA = "35"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_SAFE_AFTER = datetime(2026, 11, 16, 21, 0)
NO_DIFF = "差を確認できない"
WORDS = {"top3": ("見込みより来る", "見込みより来ない"), "win": ("見込みより勝つ", "見込みより勝たない"),
         "win_roi": None, "place_roi": None,  # 場・基準の回収率そのものには言葉を付けない
         "diff_top3": ("基準より来る", "基準より来ない"), "diff_win": ("基準より勝つ", "基準より勝たない"),
         "diff_win_roi": ("基準より高い", "基準より低い"), "diff_place_roi": ("基準より高い", "基準より低い")}
CHECK_KEYS = ("window", "races", "skip", "skip_select", "count_only", "half_start", "by_venue", "scopes", "n_planned")
SCOPE_CHOICES = ("four", "all")  # --scope。four = 4 場(既定・今までどおり)、all = 全場版(設計書 6 章)
ALL_DIR = HERE / "all"
DESIGN = {"four": "reports/phase299_venue_profile_design.md v1.1 2章・3.4",
          "all": "reports/phase299_venue_profile_design.md v1.2 2章・3.4・6章(全場版)"}


def paths(scope: str) -> tuple[Path, Path, Path]:
    """出力の場所(json・md・counts)。既定(4 場)は今までどおり HERE の直下、全場版は HERE/all の下。"""
    if scope == "all":
        return ALL_DIR / "market.json", ALL_DIR / "market.md", ALL_DIR / "market_counts.json"
    if scope != "four":
        raise SystemExit(f"知らない scope: {scope}")
    return OUT, REPORT, COUNTS


def targets(region: str, scope: str) -> tuple[str, ...]:
    """場の範囲を出す場。4 場の版は TARGET、全場版はその地域の全場。"""
    return VENUES[region] if scope == "all" else TARGET[region]


def surf_split(scope: str) -> tuple[str, ...]:
    """芝/ダを分けて出す場。4 場の版は東京だけ、全場版は中央の全場(地方は芝を除いてあるので分けない)。"""
    return VENUES["jra"] if scope == "all" else SURF_SPLIT


# ---- 部品 ------------------------------------------------------------------------------------
def rank_group(rank: int) -> int:
    """人気の順位(1 から)→ 群(0 = 1番人気・1 = 2〜3番人気・2 = 4〜6番人気・3 = 7番人気以下)。"""
    return 0 if rank == 1 else 1 if rank <= 3 else 2 if rank <= 6 else 3


def pop_groups(runners) -> dict[int, int]:
    """馬番 → 群。単勝オッズの小さい順、同じオッズは馬番の小さい順(設計書 3.4)。

    counts と run で同じこの関数を使う(オッズと馬番だけで、着順を使わない)。馬番の重複・オッズが 0 以下なら止める。
    """
    nums = [int(x.number) for x in runners]
    if len(set(nums)) != len(nums):
        raise SystemExit(f"馬番が重複している: {sorted(nums)}")
    if any(not (np.isfinite(float(x.odds)) and float(x.odds) > 0) for x in runners):
        raise SystemExit("単勝オッズが 0 以下・数でない馬がいる")
    order = sorted(runners, key=lambda x: (float(x.odds), int(x.number)))
    return {int(x.number): rank_group(i + 1) for i, x in enumerate(order)}


def jra_block_reason(lock_exists: bool, mtime: datetime) -> str | None:
    """中央を読んではいけない理由(無ければ None)。今夜 21:00 からの週次の更新が keiba_jv.db に書くため。"""
    if lock_exists:
        return "keiba_jv.lock がある(keiba_jv.db の書き手が動いている)"
    if mtime < JV_SAFE_AFTER:
        return f"keiba_jv.db の更新時刻 {mtime:%Y-%m-%d %H:%M} が 2026-11-16 21:00 より前(今夜の週次の更新がまだ)"
    return None


def jra_guard() -> str | None:
    db = cf.sources.JV_DB
    if not db.exists():
        return f"{db.name} が無い"
    return jra_block_reason(JV_LOCK.exists(), datetime.fromtimestamp(db.stat().st_mtime))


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


class RaceInfo(NamedTuple):
    venue: str
    date: str
    surface: str
    groups: tuple[int, int, int, int]  # 群ごとの頭数
    win_pay: bool  # 単勝の払戻の記録がある
    place_pay: bool  # 複勝の払戻の記録がある


class Row(NamedTuple):
    venue: str
    date: str
    surface: str
    race_id: str
    group: int
    top3: float
    exp3: float
    win: float
    expw: float
    wcnt: float  # 単勝の払戻の記録のあるレースなら 1
    wret: float  # 単勝の払戻 ÷ 100(記録の無いレース・外れは 0)
    pcnt: float
    pret: float


@dataclass(frozen=True)
class Scope:
    name: str
    kind: str  # 基準・場・芝ダ
    venues: tuple[str, ...]
    surface: str | None = None
    base: str | None = None  # 「場 − 基準」を引く相手の範囲の名前

    def has(self, venue: str, surface: str) -> bool:
        return venue in self.venues and (self.surface is None or surface == self.surface)


def make_scopes(region: str, scope: str = "four") -> list[Scope]:
    """出す範囲の一覧(基準を先に並べる)。コース別には分けない(設計書 3.4)。scope = all は全場版(設計書 6 章)。"""
    tag, allv = TAG[region], VENUES[region]
    whole = f"{tag} 全場"
    out = [Scope(whole, "基準", allv)]
    if region == "jra":
        out += [Scope(f"中央 全場 {s}", "基準", allv, surface=s) for s in SURFACES]
    for v in targets(region, scope):
        out.append(Scope(f"{tag} {v} 全体", "場", (v,), base=whole))
        if v in surf_split(scope):
            out += [Scope(f"{tag} {v} {s}", "芝ダ", (v,), surface=s, base=f"中央 全場 {s}") for s in SURFACES]
    return out


# ---- 読み込み(DB は class_front.load だけ) ----------------------------------------------------
def load_region(region: str):
    """窓の行だけを読む。base_races・窓・数だけの件数・load_races(地方は ダート・帯広除き)。DB はここで閉じる。"""
    conn, src = cf.load(region)
    try:
        base, skip0 = cf.base_races(conn, region)
        window = describe(conn, *PERIOD[region])
        extra = {}
        if region == "nar":
            extra["盛岡の芝"] = conn.execute("SELECT count(*) FROM races WHERE track_code = ? AND surface = '芝'",
                                            (MORIOKA,)).fetchone()[0]
        races = ha.load_races(conn, end=PERIOD[region][1])
    finally:
        conn.close()
    if region == "nar":
        races = [r for r in races if r.surface == "ダート" and r.track != "65"]
    return src, base, skip0, window, extra, races


def apply_market(region: str, races: list) -> dict:
    """class_front と同じ市場の見込み(load_races の全レースに付ける。中央は固定、地方は NAR_FIT で推定)。"""
    if region == "jra":
        return ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    return ha.market(races, fit_period=le.NAR_FIT)


def select(races: list, base: dict) -> tuple[list, Counter]:
    """base と load_races の両方にあるレース(設計書 2 章)。出走馬が base と違うレース・load_races に無いレースを数える。"""
    sel, skip, seen = [], Counter(), set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        if sorted(int(x.number) for x in r.runners) != b["numbers"]:
            skip["出走馬が base と違う"] += 1
            continue
        sel.append((r, b))
    skip["出走馬が base と違う"] += 0
    skip["base にあり load_races に無い"] = len(set(base) - seen)
    return sel, skip


# ---- 範囲と件数(着順・払戻の額を使わない) ------------------------------------------------------
def infos_from_sel(sel: list) -> dict[str, RaceInfo]:
    out = {}
    for r, b in sel:
        c = Counter(pop_groups(r.runners).values())
        out[r.race_id] = RaceInfo(b["venue"], b["date"], b["surface"], tuple(c[i] for i in range(len(GROUPS))),
                                  bool(r.has_win_pay), bool(r.has_place_pay))
    return out


def infos_from_rows(rows: list[Row]) -> dict[str, RaceInfo]:
    acc: dict = {}
    for x in rows:
        a = acc.setdefault(x.race_id, [x.venue, x.date, x.surface, [0] * len(GROUPS), x.wcnt > 0, x.pcnt > 0])
        a[3][x.group] += 1
    return {rid: RaceInfo(a[0], a[1], a[2], tuple(a[3]), bool(a[4]), bool(a[5])) for rid, a in acc.items()}


def scope_counts(region: str, scopes: list[Scope], infos: dict[str, RaceInfo]) -> dict:
    hs = HALF_START[region]
    out = {}
    for s in scopes:
        sel = [i for i in infos.values() if s.has(i.venue, i.surface)]
        wp = [i for i in sel if i.win_pay]
        pp = [i for i in sel if i.place_pay]
        out[s.name] = {"kind": s.kind, "base": s.base, "races": len(sel),
                       "half_races": [sum(1 for i in sel if i.date < hs), sum(1 for i in sel if i.date >= hs)],
                       "blocks": len({(i.venue, i.date) for i in sel}),
                       "win_pay_races": len(wp), "place_pay_races": len(pp),
                       "no_win_pay_races": len(sel) - len(wp), "no_place_pay_races": len(sel) - len(pp),
                       "horses": {g: sum(i.groups[gi] for i in sel) for gi, g in enumerate(GROUPS)},
                       "win_pay_horses": {g: sum(i.groups[gi] for i in wp) for gi, g in enumerate(GROUPS)},
                       "place_pay_horses": {g: sum(i.groups[gi] for i in pp) for gi, g in enumerate(GROUPS)},
                       "shown": len(sel) > 0}
    return out


def _avail(c: dict, g: str, q: str) -> bool:
    """その範囲・群で量 q の値が出るか(分母が 0 でない)。"""
    key = {"top3": "horses", "win": "horses", "win_roi": "win_pay_horses", "place_roi": "place_pay_horses"}[q]
    return bool(c["shown"] and c[key][g] > 0)


def n_planned(scopes: list[Scope], sc: dict) -> dict:
    """出す区間の数(= 試した本数 n)。場・基準の 4 つの量と、場 − 基準の 4 つの量。主 = 3着内 − exp3 とその場 − 基準。"""
    main = sub = 0
    for s in scopes:
        c = sc[s.name]
        b = sc[s.base] if s.base else None
        for g in GROUPS:
            for q in QTYS:
                k = int(_avail(c, g, q)) + int(_avail(c, g, q) and b is not None and _avail(b, g, q))
                if q in MAIN_Q:
                    main += k
                else:
                    sub += k
    return {"n": main + sub, "主": main, "副": sub}


def count_core(region: str, sel: list, skip_base, skip_sel, window: dict, extra: dict,
               scope: str = "four") -> tuple[dict, list[Scope]]:
    """counts と run で同じ件数の部分(場・日・芝ダ・単勝オッズの順位・払戻の記録の有無だけ。着順・払戻の額を使わない)。"""
    if skip_sel.get("出走馬が base と違う"):
        raise SystemExit(f"{region}: load_races と base の出走馬が違うレースがある {dict(skip_sel)}")
    infos = infos_from_sel(sel)
    unknown = {i.venue for i in infos.values()} - set(VENUES[region])
    if unknown:
        raise SystemExit(f"{region}: 知らない場 {sorted(unknown)}")
    odd = {i.surface for i in infos.values()} - set(SURFACES)
    if odd:
        raise SystemExit(f"{region}: 芝・ダート以外のレース {sorted(odd)}")
    scopes = make_scopes(region, scope)
    sc = scope_counts(region, scopes, infos)
    bv = Counter(i.venue for i in infos.values())
    part = {"window": window, "races": len(infos), "skip": dict(skip_base), "skip_select": dict(skip_sel),
            "count_only": extra, "half_start": HALF_START[region],
            "by_venue": {v: bv[v] for v in VENUES[region] if bv[v]}, "scopes": sc, "n_planned": n_planned(scopes, sc)}
    return part, scopes


def check_counts(region: str, part: dict, stored: dict) -> None:
    """counts の件数・窓・除いた数・範囲・払戻の記録・n と合わなければ止める。"""
    a = _norm(part)
    bad = [k for k in CHECK_KEYS if a.get(k) != stored.get(k)]
    if bad:
        raise SystemExit(f"{region}: counts と合わない {bad}(counts を作り直してから)")


def half_empty(sc: dict) -> list[str]:
    """前半か後半に 0 レースの範囲(「残る」を判定しない。設計書 6 章)。"""
    return [name for name, s in sc.items() if s["races"] and min(s["half_races"]) == 0]


def four_check(region: str, sel: list, skip_base, skip_sel, window: dict, extra: dict) -> list[str]:
    """全場版の counts の中だけで使う。同じ読み込みから既定(4 場)の件数を作り、コミット済みの market_counts.json と
    CHECK_KEYS で突き合わせる(読むだけ。既定のファイルには書かない)。違うキーの一覧を返す(空 = 同じ)。"""
    if not COUNTS.exists():
        return ["market_counts.json が無い"]
    stored = json.loads(COUNTS.read_text(encoding="utf-8")).get(region)
    if not stored:
        return [f"market_counts.json に {region} が無い"]
    part, _ = count_core(region, sel, skip_base, skip_sel, window, extra, "four")
    a = _norm(part)
    return [k for k in CHECK_KEYS if a.get(k) != stored.get(k)]


# ---- 行と集計 ----------------------------------------------------------------------------------
def check_market(region: str, sel: list) -> int:
    """市場の見込みが付いたかを書く前に確かめる(Runner の exp3・expw の既定は 0)。和が 3 から 0.01 以上ずれたレースの数を返す
    (ha.market の 0.999 での切り詰め)。"""
    bad = clipped = 0
    for r, _ in sel:
        e3 = [float(x.exp3) for x in r.runners]
        ew = [float(x.expw) for x in r.runners]
        if min(e3) <= 0 or min(ew) <= 0 or not (1.0 < sum(e3) <= 3.0 + 1e-6) or abs(sum(ew) - 1.0) > 1e-6:
            bad += 1
        elif abs(sum(e3) - 3.0) > 0.01:
            clipped += 1
    if bad:
        raise SystemExit(f"{region}: 市場の見込みが付いていないレースが {bad}(exp3・expw が 0、または和が合わない)")
    return clipped


def make_rows(sel: list) -> list[Row]:
    """選んだレースの出走馬を全頭 1 行にする(群・結果・見込み・払戻)。"""
    rows = []
    for r, b in sel:
        g = pop_groups(r.runners)
        wc, pc = (1.0 if r.has_win_pay else 0.0), (1.0 if r.has_place_pay else 0.0)
        for x in r.runners:
            num = int(x.number)
            rows.append(Row(b["venue"], b["date"], b["surface"], r.race_id, g[num],
                            float(x.top3), float(x.exp3), float(x.win), float(x.expw),
                            wc, (r.win_pay.get(num, 0) or 0) / 100.0 * wc,
                            pc, (r.place_pay.get(num, 0) or 0) / 100.0 * pc))
    return rows


class Venue:
    """1 場の [開催日, 芝ダ 2, 群 4, VALS 9] と、開催日の前半(0)・後半(1)。"""

    def __init__(self, rows: list[Row], half_start: str):
        self.dates = sorted({x.date for x in rows})
        di = {d: i for i, d in enumerate(self.dates)}
        self.nb = len(self.dates)
        self.X = np.zeros((self.nb, len(SURFACES), len(GROUPS), len(VALS)))
        bi = np.array([di[x.date] for x in rows], dtype=np.int64)
        si = np.array([SURFACES.index(x.surface) for x in rows], dtype=np.int64)
        gi = np.array([x.group for x in rows], dtype=np.int64)
        vals = np.array([(1.0, x.top3, x.exp3, x.win, x.expw, x.wcnt, x.wret, x.pcnt, x.pret) for x in rows], dtype=float)
        np.add.at(self.X, (bi, si, gi), vals)
        self.half = np.array([0 if d < half_start else 1 for d in self.dates], dtype=np.int64)

    def boot(self, seed: int) -> np.ndarray:
        """class_front_pt.Venue.boot と同じ: 開催日を重みで引き直す(N_BOOT 回)。"""
        rng = np.random.default_rng(seed)
        W = rng.multinomial(self.nb, np.full(self.nb, 1.0 / self.nb), size=N_BOOT).astype(float)
        return (W @ self.X.reshape(self.nb, -1)).reshape((N_BOOT,) + self.X.shape[1:])


def analyze(region: str, rows: list[Row], scopes: list[Scope]) -> tuple[dict, dict, dict]:
    """範囲ごとの和 tot [全体・前半・後半, 群, VALS] と振りの和 acc [N_BOOT, 群, VALS]。場ごとに振り、基準は場の振りの和。"""
    by_v: dict = defaultdict(list)
    for x in rows:
        by_v[x.venue].append(x)
    unknown = set(by_v) - set(VENUES[region])
    if unknown:
        raise SystemExit(f"{region}: 知らない場 {sorted(unknown)}")
    tot = {s.name: np.zeros((3, len(GROUPS), len(VALS))) for s in scopes}
    acc = {s.name: np.zeros((N_BOOT, len(GROUPS), len(VALS))) for s in scopes}
    seeds = {}
    for v in VENUES[region]:
        if v not in by_v:
            continue
        V = Venue(by_v[v], HALF_START[region])
        seeds[v] = SEED + ALL_VENUES.index(v)
        B = V.boot(seeds[v])
        for s in scopes:
            if v not in s.venues:
                continue
            m = np.array([s.surface is None or s.surface == sf for sf in SURFACES], dtype=bool)
            Xm = V.X[:, m].sum(axis=1)  # [開催日, 群, VALS]
            tot[s.name][0] += Xm.sum(axis=0)
            tot[s.name][1] += Xm[V.half == 0].sum(axis=0)
            tot[s.name][2] += Xm[V.half == 1].sum(axis=0)
            acc[s.name] += B[:, m].sum(axis=1)
        del B
    return tot, acc, seeds


def qty(S: np.ndarray, q: str) -> np.ndarray:
    """S [..., 群 4, VALS] → [..., 群 4] の割合(pt・% は ×100)。分母が 0 なら nan。"""
    with np.errstate(divide="ignore", invalid="ignore"):
        if q == "top3":
            return (S[..., 1] - S[..., 2]) / S[..., 0]
        if q == "win":
            return (S[..., 3] - S[..., 4]) / S[..., 0]
        if q == "win_roi":
            return S[..., 6] / S[..., 5]
        if q == "place_roi":
            return S[..., 8] / S[..., 7]
    raise ValueError(q)


def interval(est, halves, reps: np.ndarray, words: tuple[str, str] | None) -> dict:
    ok = np.isfinite(reps)
    lo, hi = (float(v) for v in np.percentile(reps[ok], [2.5, 97.5])) if ok.any() else (np.nan, np.nan)
    h = [float(v) for v in halves]
    if words is None:
        word, remain = None, None  # 回収率そのもの(比べる先を決めていない)
    elif not (np.isfinite(lo) and np.isfinite(hi)):
        word, remain = "計算できない", False
    else:
        word = words[0] if lo > 0 else words[1] if hi < 0 else NO_DIFF
        if all(np.isfinite(v) for v in h):
            remain = bool((lo > 0 and all(v > 0 for v in h)) or (hi < 0 and all(v < 0 for v in h)))
        else:
            remain = None  # 前半か後半の値が出ない(0 レースなど)。「残る」は判定しない = 計算できない(設計書 6 章)
    return {"est": pct(est), "lo": pct(lo), "hi": pct(hi), "half": [pct(v) for v in h], "word": word, "remain": remain,
            "nan_reps": int((~ok).sum())}


def summarize(scopes: list[Scope], sc: dict, tot: dict, acc: dict) -> dict:
    out = {}
    for s in scopes:
        rec = dict(sc[s.name])
        out[s.name] = rec
        if not rec["shown"]:
            continue
        T = tot[s.name]
        base_ok = bool(s.base and sc[s.base]["shown"])
        groups = {}
        with np.errstate(divide="ignore", invalid="ignore"):
            for gi, g in enumerate(GROUPS):
                t = T[0, gi]
                grec = {"top3_rate": pct(t[1] / t[0]), "exp3_mean": pct(t[2] / t[0]),
                        "win_rate": pct(t[3] / t[0]), "expw_mean": pct(t[4] / t[0])}
                for q in QTYS:
                    e_all, e_half, reps = qty(T[0], q)[gi], qty(T[1:], q)[:, gi], qty(acc[s.name], q)[:, gi]
                    grec[q] = interval(e_all, e_half, reps, WORDS[q]) if np.isfinite(e_all) else None
                    if base_ok:
                        Bt = tot[s.base]
                        d_all = e_all - qty(Bt[0], q)[gi]
                        d_half = e_half - qty(Bt[1:], q)[:, gi]
                        d_reps = reps - qty(acc[s.base], q)[:, gi]
                        grec[f"diff_{q}"] = interval(d_all, d_half, d_reps, WORDS[f"diff_{q}"]) if np.isfinite(d_all) else None
                groups[g] = grec
        rec["groups"] = groups
    return out


def n_intervals(res: dict) -> dict:
    main = sub = 0
    for s in res.values():
        for grec in s.get("groups", {}).values():
            for q in QTYS:
                k = int(grec.get(q) is not None) + int(grec.get(f"diff_{q}") is not None)
                if q in MAIN_Q:
                    main += k
                else:
                    sub += k
    return {"n": main + sub, "主": main, "副": sub}


def run_core(region: str, sel: list, part: dict, scopes: list[Scope]) -> dict:
    """run の中身(DB と市場の後)。selftest も同じ道を通す。食い違いがあれば書く前に止まる。"""
    whole = part["scopes"][f"{TAG[region]} 全場"]
    if whole["win_pay_races"] == 0 or whole["place_pay_races"] == 0:
        raise SystemExit(f"{region}: 払戻の記録のあるレースが無い(単勝 {whole['win_pay_races']}・複勝 {whole['place_pay_races']})")
    clipped = check_market(region, sel)
    rows = make_rows(sel)
    if _norm(scope_counts(region, scopes, infos_from_rows(rows))) != _norm(part["scopes"]):
        raise SystemExit(f"{region}: 行から数えた範囲の件数が counts と合わない")
    tot, acc, seeds = analyze(region, rows, scopes)
    for s in scopes:
        c = part["scopes"][s.name]
        for gi, g in enumerate(GROUPS):
            got = tuple(int(round(float(v))) for v in tot[s.name][0, gi, [0, 5, 7]])
            want = (c["horses"][g], c["win_pay_horses"][g], c["place_pay_horses"][g])
            if got != want:
                raise SystemExit(f"{region}: {s.name} {g} の集計の頭数 {got} が counts {want} と合わない")
    res = summarize(scopes, part["scopes"], tot, acc)
    n = n_intervals(res)
    if n != part["n_planned"]:
        raise SystemExit(f"{region}: 出した区間の数 {n} が counts の n {part['n_planned']} と合わない")
    return {"horse_rows": len(rows), "seeds": seeds, "market_clipped_races": clipped, "scopes": res, "n": n}


# ---- counts と run -----------------------------------------------------------------------------
def counts(region_arg: str, scope: str = "four") -> None:
    _, _, cpath = paths(scope)
    if scope == "all":
        ALL_DIR.mkdir(parents=True, exist_ok=True)  # ほかの道具の全場版も同じフォルダに書く
    data = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
    for region in (("nar", "jra") if region_arg == "both" else (region_arg,)):
        if region == "jra":
            why = jra_guard()
            if why:
                print(f"[jra] 中央は数えない: {why}")
                continue
        src, base, skip0, window, extra, races = load_region(region)
        sel, skip_sel = select(races, base)
        del races
        part, _ = count_core(region, sel, skip0, skip_sel, window, extra, scope)
        four = four_check(region, sel, skip0, skip_sel, window, extra) if scope == "all" else None
        del sel
        data[region] = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"),
                        "period": PERIOD[region], "source": src, **part}
        cpath.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=_jd), encoding="utf-8")
        print_counts(region, data[region])
        if four is not None:
            print(f"  既定(4 場)の件数 × コミット済みの market_counts.json({len(CHECK_KEYS)} つのキー): "
                  + ("同じ" if not four else f"注意: 違う {four}(止めない。本体が見る)"))


def print_counts(region: str, p: dict) -> None:
    w = p["window"]
    print(f"[{region}] races {p['races']} skip {p['skip']} select {p['skip_select']}")
    print(f"  window {w.get('start')}..{w.get('end')} rows {w.get('rows')} dates {w.get('min_date')}..{w.get('max_date')} "
          f"sha {str(w.get('race_id_sha256'))[:12]} commit {str(p.get('commit'))[:7]}")
    print(f"  by_venue {p['by_venue']}")
    for name, s in p["scopes"].items():
        print(f"  {name}: races {s['races']} half {s['half_races']} blocks {s['blocks']} horses {s['horses']}")
        print(f"      払戻の記録のあるレース 単勝 {s['win_pay_races']}・複勝 {s['place_pay_races']}"
              f"(無い 単勝 {s['no_win_pay_races']}・複勝 {s['no_place_pay_races']})")
        if s["races"] and min(s["win_pay_races"], s["place_pay_races"]) < 0.9 * s["races"]:
            print("      注意: 払戻の記録のあるレースが 9 割未満(run の前に本体が見る)")
    he = half_empty(p["scopes"])
    if he:
        print(f"  前半か後半が 0 レースの範囲(「残る」は判定しない): {he}")
    print(f"  count only {p['count_only']} n_planned {p['n_planned']}")


def run(scope: str = "four") -> dict:
    out_p, rep_p, cnt_p = paths(scope)
    rel = lambda p: p.relative_to(HERE).as_posix()  # noqa: E731  (既定は「market.json」など今までと同じ名前)
    if out_p.exists():
        raise SystemExit(f"{rel(out_p)} があるので止める(1 回だけ)")
    if not cnt_p.exists():
        raise SystemExit(f"{rel(cnt_p)} が無い(先に counts)")
    cnt = json.loads(cnt_p.read_text(encoding="utf-8"))
    for region in REGIONS:
        if "window" not in cnt.get(region, {}):
            opt = " --scope all" if scope == "all" else ""
            raise SystemExit(f"{rel(cnt_p)} に {region} が無い(counts --region {region}{opt} を先に)")
    why = jra_guard()
    if why:
        raise SystemExit(f"中央を読まないので止める: {why}")
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"),
                          "design": DESIGN[scope], "periods": PERIOD,
                          "half_start": HALF_START, "groups": GROUPS, "n_boot": N_BOOT, "seed": SEED,
                          "regions": list(REGIONS)},
                 "scopes": {}}
    for region in REGIONS:
        src, base, skip0, window, extra, races = load_region(region)
        sel, skip_sel = select(races, base)
        part, scopes = count_core(region, sel, skip0, skip_sel, window, extra, scope)
        check_counts(region, part, cnt[region])  # 市場を付ける前・結果を集める前に止まる
        mk = apply_market(region, races)
        del races  # sel は選んだレースだけを持つ
        out = run_core(region, sel, part, scopes)
        del sel
        res["meta"][region] = {"source": src, "window": part["window"], "market": mk, "skip_base": part["skip"],
                               "skip_select": part["skip_select"], "count_only": part["count_only"],
                               "by_venue": part["by_venue"], "horse_rows": out["horse_rows"], "seeds": out["seeds"],
                               "market_clipped_races": out["market_clipped_races"], "n_tried": out["n"]}
        res["scopes"].update(out["scopes"])
    m = res["meta"]
    m["n_tried"] = sum(m[r]["n_tried"]["n"] for r in REGIONS)
    m["n_main"] = sum(m[r]["n_tried"]["主"] for r in REGIONS)
    m["n_sub"] = sum(m[r]["n_tried"]["副"] for r in REGIONS)
    text = json.dumps(res, ensure_ascii=False, indent=1, default=_jd, allow_nan=False)
    md = report(res, scope)  # 書く前に md まで作る(md で落ちても 1 回を使い切らない)
    if out_p.exists():
        raise SystemExit(f"{rel(out_p)} があるので止める(1 回だけ)")
    out_p.write_text(text, encoding="utf-8")
    rep_p.write_text(md, encoding="utf-8")
    print(rel(out_p), "sha256", hashlib.sha256(out_p.read_bytes()).hexdigest()[:12], "n", m["n_tried"])
    return res


# ---- 報告の表 ----------------------------------------------------------------------------------
def f_pt(x: dict | None) -> str:
    if not x:
        return "—"
    if None in (x["est"], x["lo"], x["hi"]):
        return "計算できない"
    return f"{x['est']:+.2f} [{x['lo']:+.2f}, {x['hi']:+.2f}]"


def f_roi(x: dict | None, signed: bool = False) -> str:
    if not x:
        return "—"
    if None in (x["est"], x["lo"], x["hi"]):
        return "計算できない"
    f = "{:+.1f}" if signed else "{:.1f}"
    return f"{f.format(x['est'])} [{f.format(x['lo'])}, {f.format(x['hi'])}]"


def f_half(x: dict | None, signed: bool = True) -> str:
    if not x:
        return "—"
    f = "{:+.2f}" if signed else "{:.1f}"
    return " / ".join("—" if v is None else f.format(v) for v in x["half"])


def f_word(x: dict | None, n: int) -> str:
    if not x or x["word"] is None:
        return "—"
    w = x["word"]
    if w not in (NO_DIFF, "計算できない"):
        w = f"{w}・{n} 本の中の 1 本"
        if x["remain"] is None:  # 前半か後半が 0 レース(設計書 6 章)。word がある区間で remain が null なのはこのときだけ
            return "残るは計算できない・" + w
    return ("残る・" + w) if x["remain"] else w


def f_rate(v) -> str:
    return "—" if v is None else f"{v:.1f}"


def report(res: dict, scope: str = "four") -> str:
    m, sc = res["meta"], res["scopes"]
    n = m["n_tried"]
    jp, nap = m["periods"]["jra"], m["periods"]["nar"]
    allv = scope == "all"
    he = half_empty(sc)
    L = ["# phase299 場のカルテ 人気の信頼度" + ("(全場版)" if allv else "") + " — この場は固いか荒れるか", "",
         (f"中央 {len(VENUES['jra'])} 場・地方 {len(VENUES['nar'])} 場。" if allv else "")
         + f"中央 {jp[0]}〜{jp[1]}・地方 {nap[0]}〜{nap[1]}。記述で、同じ窓で見た {n} 本の中の数字"
         f"(主 {m['n_main']}・副 {m['n_sub']})。", "",
         "- 人気 = 確定の単勝オッズのレースの中の順位(同じオッズは馬番の順)。",
         "- 主 = 3着内率 − 市場の見込み(pt)。正 = 市場の見込みより来る。副 = 勝率 − 見込み(pt)と、単勝・複勝の回収率(%)。",
         "- [ ] は開催日(場 × 日)で振った 95% 区間(2,000 回)。場 − 基準 = 同じ振りの中で場の値から基準の値を引いた物。"
         "基準は、場の全体 = 同じ地域の全場、" + ("中央の各場の芝/ダ" if allv else "東京の芝/ダ") + " = 中央全場の同じ芝ダ。",
         "- 前半 / 後半 = 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06 の点推定。"
         "残る = 区間が 0 をまたがず、前半・後半の点推定が同じ符号。"]
    if allv or he:
        L.append("- 前半か後半に 0 レースの範囲は「残る」を判定しない(言葉は「残るは計算できない・…」、前半 / 後半の空の側は —。"
                 "区間は全体で出した): " + ("、".join(he) or "なし") + "。")
    L += ["- 回収率 = 100 円ずつ買ったときの払戻の平均(確定の払戻)。払戻の記録の無いレースは回収率からだけ外した"
          "(件数は最後の表)。場・基準の回収率そのものには言葉を付けない。",
          f"- 区間が 0 をまたげば「{NO_DIFF}」。またがない物には「{n} 本の中の 1 本」を添えた。", "",
          "## 主 3着内 − 見込み", "",
          "| 範囲 | 人気 | 3着内率 | 見込み | 差 [95%] | 前半 / 後半 | 言葉 | 場 − 基準 [95%] | 前半 / 後半 | 言葉 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    shown = [(name, s) for name, s in sc.items() if s.get("groups")]
    for name, s in shown:
        for g, x in s["groups"].items():
            a, d = x.get("top3"), x.get("diff_top3")
            L.append(f"| {name} | {g} | {f_rate(x['top3_rate'])} | {f_rate(x['exp3_mean'])} | {f_pt(a)} | {f_half(a)} | "
                     f"{f_word(a, n)} | {f_pt(d)} | {f_half(d)} | {f_word(d, n)} |")
    L += ["", "## 副 勝ち − 見込み", "",
          "| 範囲 | 人気 | 勝率 | 見込み | 差 [95%] | 前半 / 後半 | 言葉 | 場 − 基準 [95%] | 言葉 |",
          "|---|---|---|---|---|---|---|---|---|"]
    for name, s in shown:
        for g, x in s["groups"].items():
            a, d = x.get("win"), x.get("diff_win")
            L.append(f"| {name} | {g} | {f_rate(x['win_rate'])} | {f_rate(x['expw_mean'])} | {f_pt(a)} | {f_half(a)} | "
                     f"{f_word(a, n)} | {f_pt(d)} | {f_word(d, n)} |")
    L += ["", "## 副 回収率(%)", "",
          "| 範囲 | 人気 | 単勝 [95%] | 前半 / 後半 | 場 − 基準 [95%] | 言葉 | 複勝 [95%] | 前半 / 後半 | 場 − 基準 [95%] | 言葉 |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in shown:
        for g, x in s["groups"].items():
            w, dw, p, dp = x.get("win_roi"), x.get("diff_win_roi"), x.get("place_roi"), x.get("diff_place_roi")
            L.append(f"| {name} | {g} | {f_roi(w)} | {f_half(w, False)} | {f_roi(dw, True)} | {f_word(dw, n)} | "
                     f"{f_roi(p)} | {f_half(p, False)} | {f_roi(dp, True)} | {f_word(dp, n)} |")
    L += ["", "## 件数", "",
          "| 範囲 | レース | 前半 / 後半 | 開催日 | 頭数 " + " / ".join(GROUPS) + " | 単勝の払戻の無いレース | 複勝の払戻の無いレース |",
          "|---|---|---|---|---|---|---|"]
    for name, s in sc.items():
        heads = " / ".join(str(s["horses"][g]) for g in GROUPS)
        L.append(f"| {name} | {s['races']} | {s['half_races'][0]} / {s['half_races'][1]} | {s['blocks']} | {heads} | "
                 f"{s['no_win_pay_races']} | {s['no_place_pay_races']} |")
    L += ["", "## 数だけ・除いた数", ""]
    for region in m["regions"]:
        r = m.get(region, {})
        only = "、".join(f"{k} {v} レース" for k, v in (r.get("count_only") or {}).items()) or "なし"
        L += [f"- {TAG[region]} 数だけ: {only}",
              f"- {TAG[region]} base_races で除いた: {r.get('skip_base')}",
              f"- {TAG[region]} load_races との突き合わせ: {r.get('skip_select')}"]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) -------------------------------------------------------------------
def harville_top3(p) -> np.ndarray:
    """作り物の見込み: Harville の 3着内の確率(1 着 + 2 着 + 3 着)。"""
    p = np.asarray(p, dtype=float)
    M = np.outer(p / (1.0 - p), p)  # M[j, k] = p_j p_k / (1 − p_j)
    np.fill_diagonal(M, 0.0)
    second = M.sum(axis=0)
    den = 1.0 - p[:, None] - p[None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        A = np.where(den > 0, M / den, 0.0)  # A[j, k] = p_j p_k / ((1 − p_j)(1 − p_j − p_k))
    np.fill_diagonal(A, 0.0)
    third = p * (A.sum() - A.sum(axis=1) - A.sum(axis=0))
    return p + second + third


def fake_world(region: str, venues: tuple[str, ...], plant: float, seed: int, days: int = 150,
               per_day: int = 12, no_pay: float = 0.05, late_only: tuple[str, ...] = ()) -> tuple[list, dict, float]:
    """作り物の 1 地域。見込み = 本当の確率の Harville、着順は同じ確率の Plackett-Luce で引く(植えなければ主の期待は 0)。

    plant > 0 なら最初の場の 1番人気だけ、3着外のときに確率 plant / (1 − exp3) で 3 着に上げる(3着内の期待 = exp3 + plant)。
    5〜16 頭(7番人気以下が居ないレース・複勝が 2 着までのレースを含む)。各日の 1R は 1・2 番人気を同じオッズにする。
    単勝・複勝の払戻の記録をそれぞれレースの no_pay だけ抜く。前半と後半の境の 2 日を必ず入れる。
    late_only の場は後半の日だけ(京都の 2023-04 の再開の形。全場版の selftest 用)。空なら乱数の流れは今までどおり。
    返り値の 3 つ目は、植えた場の 1番人気の 3着内の期待の上げ幅の平均(割合)。
    """
    rng = np.random.default_rng(seed)
    code = {v: k for k, v in (cf.JRA_NAME if region == "jra" else cf.NAR_NAME).items()}
    d0 = _date.fromisoformat(PERIOD[region][0]).toordinal()
    span = _date.fromisoformat(PERIOD[region][1]).toordinal() - d0 + 1
    h0 = _date.fromisoformat(HALF_START[region]).toordinal() - d0
    races, base, lifts = [], {}, []
    for vi, v in enumerate(venues):
        if v in late_only:
            pick = set(h0 + int(i) for i in rng.choice(span - h0, size=days, replace=False)) | {h0}
        else:
            pick = set(int(i) for i in rng.choice(span, size=days, replace=False)) | {h0 - 1, h0}
        for di in sorted(pick):
            d = _date.fromordinal(d0 + di).isoformat()
            for k in range(per_day):
                surf = "ダート" if (region == "nar" or k % 2) else "芝"
                n = int(rng.integers(5, 17))
                p = np.maximum(rng.dirichlet(np.full(n, 1.5)), 1e-3)
                p = p / p.sum()
                odds = np.maximum(1.0, np.round(0.8 / p, 1))
                if k == 0:
                    a, b2 = (int(i) for i in np.argsort(odds, kind="stable")[:2])
                    odds[b2] = odds[a]
                e3 = harville_top3(p)
                order = [int(i) for i in np.argsort(-(np.log(p) + rng.gumbel(size=n)))]
                fav = min(range(n), key=lambda i: (odds[i], i + 1))
                if plant and vi == 0:
                    lifts.append(min(1.0 - e3[fav], plant))
                    if order.index(fav) >= 3 and rng.random() < plant / (1.0 - e3[fav]):
                        order.remove(fav)
                        order.insert(2, fav)
                fin = {i: j + 1 for j, i in enumerate(order)}
                rid = f"{d.replace('-', '')}{code[v]}{k + 1:02d}"
                runners = [ha.Runner(horse_id=f"h{rid}{i + 1:02d}", number=i + 1, finish=fin[i], time=None, f3=None,
                                     corner=None, odds=float(odds[i]), exp3=float(e3[i]), expw=float(p[i])) for i in range(n)]
                r = ha.RaceRec(rid, d, code[v], surf, 1600, "良", runners)
                if rng.random() >= no_pay:
                    r.has_win_pay = True
                    r.win_pay[order[0] + 1] = int(round(odds[order[0]] * 100))
                if rng.random() >= no_pay:
                    r.has_place_pay = True
                    for i in order[:3 if n >= 8 else 2]:
                        r.place_pay[i + 1] = int(max(100, round(100 + (odds[i] - 1.0) * 25)))
                races.append(r)
                base[rid] = {"venue": v, "date": d, "surface": surf, "distance": 1600, "level": "作り物", "n": n,
                             "numbers": list(range(1, n + 1))}
    return races, base, (float(np.mean(lifts)) if lifts else 0.0)


def _direct(sel: list, pred, gi: int, q: str, region: str, half: int | None = None, weight=None) -> float:
    """1 頭ずつ足す(群は自分で並べ直して切る。Venue・振りの行列・pop_groups を通さない)。"""
    hs = HALF_START[region]
    num = den = 0.0
    for r, b in sel:
        if not pred(b):
            continue
        if half is not None and (b["date"] < hs) != (half == 0):
            continue
        w = 1.0 if weight is None else weight(b)
        order = sorted(r.runners, key=lambda x: (x.odds, x.number))
        members = (order[:1], order[1:3], order[3:6], order[6:])[gi]
        for x in members:
            if q == "top3":
                num, den = num + w * (float(x.top3) - x.exp3), den + w
            elif q == "win":
                num, den = num + w * (float(x.win) - x.expw), den + w
            elif q == "win_roi" and r.has_win_pay:
                num, den = num + w * r.win_pay.get(x.number, 0) / 100.0, den + w
            elif q == "place_roi" and r.has_place_pay:
                num, den = num + w * r.place_pay.get(x.number, 0) / 100.0, den + w
    return num / den if den else float("nan")


def _items(sc: dict, prefix: str | None = None) -> list[dict]:
    out = []
    for s in sc.values():
        for grec in s.get("groups", {}).values():
            for k, x in grec.items():
                if isinstance(x, dict) and (prefix is None or k.startswith(prefix)):
                    out.append(x)
    return out


def _fake_res(region: str, part: dict, out: dict) -> dict:
    return {"meta": {"periods": PERIOD, "n_tried": out["n"]["n"], "n_main": out["n"]["主"], "n_sub": out["n"]["副"],
                     "regions": [region], region: {"count_only": part["count_only"], "skip_base": part["skip"],
                                                   "skip_select": part["skip_select"]}},
            "scopes": out["scopes"]}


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

    print(f"標準出力の文字コード: {sys.stdout.encoding}")
    # 1. 人気の群(counts と run で同じ関数)
    R = lambda num, odds: ha.Runner(horse_id=f"x{num}", number=num, finish=None, time=None, f3=None,  # noqa: E731
                                    corner=None, odds=odds)
    g = pop_groups([R(1, 3.0), R(7, 2.0), R(4, 2.0), R(2, 10.0), R(3, 2.5), R(5, 4.0), R(6, 5.0), R(8, 6.0)])
    check(g == {4: 0, 7: 1, 3: 1, 1: 2, 5: 2, 6: 2, 8: 3, 2: 3},
          "人気の群: 同じオッズ 2.0 は馬番の小さい 4 番が 1番人気、7 番は 2〜3番人気、8 番目以降が 7番人気以下")
    check(stops(lambda: pop_groups([R(1, 2.0), R(1, 3.0), R(2, 4.0)])), "馬番が重複していたら止まる")
    # 2. 中央の守り
    check(jra_block_reason(True, datetime(2026, 11, 16, 23, 0)) is not None, "lock があれば中央は止まる")
    check(jra_block_reason(False, datetime(2026, 11, 16, 20, 59)) is not None, "keiba_jv.db が 11/16 21:00 より前なら止まる")
    check(jra_block_reason(False, datetime(2026, 11, 16, 21, 30)) is None, "lock が無く 21:00 より後なら読む")
    # 3. 作り物の見込み
    pp = np.random.default_rng(1).dirichlet(np.full(12, 1.5))
    check(abs(harville_top3(pp).sum() - 3.0) < 1e-9, "作り物の見込み(Harville)の 3着内の和が 3")

    tokyo = lambda b: b["venue"] == "東京"  # noqa: E731
    every = lambda b: True  # noqa: E731
    t_turf = lambda b: b["venue"] == "東京" and b["surface"] == "芝"  # noqa: E731
    all_turf = lambda b: b["surface"] == "芝"  # noqa: E731
    all_dirt = lambda b: b["surface"] == "ダート"  # noqa: E731
    pairs = {"中央 東京 全体": (tokyo, every), "中央 東京 芝": (t_turf, all_turf), "中央 全場 ダート": (all_dirt, None)}
    md_planted = ""
    for plant in (0.05, 0.0):
        tag = f"植えた +{plant * 100:.0f}pt" if plant else "植えない"
        races, base, lift = fake_world("jra", ("東京", "中山", "京都"), plant, seed=11 if plant else 12)
        sel, skip_sel = select(races, base)
        part, scopes = count_core("jra", sel, Counter(), skip_sel, {"fake": True}, {})
        if plant:
            print_counts("jra", {"commit": None, **part})
        stored = _norm(part)
        check(not stops(lambda: check_counts("jra", part, stored)), f"[{tag}] counts と同じなら通る")
        bad = _norm(part)
        bad["scopes"]["中央 東京 全体"]["win_pay_races"] += 1
        check(stops(lambda: check_counts("jra", part, bad)), f"[{tag}] counts と払戻の記録のあるレース数が 1 違えば止まる")
        out = run_core("jra", sel, part, scopes)
        sc = out["scopes"]
        check(out["n"] == part["n_planned"] == n_intervals(sc), f"[{tag}] 出した区間の数 = counts の n = {out['n']}")
        # 1 頭ずつ足した値と一致(4 群 × 4 つの量、全体・前半・後半・場 − 基準)
        for name, (pv, pb) in pairs.items():
            miss = []
            for gi, gname in enumerate(GROUPS):
                x = sc[name]["groups"][gname]
                for q in QTYS:
                    it = x[q]
                    dv = _direct(sel, pv, gi, q, "jra")
                    hv = [_direct(sel, pv, gi, q, "jra", half=k) for k in (0, 1)]
                    if it is None or abs(it["est"] - 100 * dv) >= 0.006 or any(
                            a is None or abs(a - 100 * b2) >= 0.006 for a, b2 in zip(it["half"], hv)):
                        miss.append((gname, q))
                    if pb is not None:
                        y = x[f"diff_{q}"]
                        if y is None or abs(y["est"] - 100 * (dv - _direct(sel, pb, gi, q, "jra"))) >= 0.006:
                            miss.append((gname, f"diff_{q}"))
            check(not miss, f"[{tag}] {name}: 4 群 × 4 つの量の全体・前半・後半" + ("・場 − 基準" if pb else "")
                  + " が 1 頭ずつの足し算と一致" + (f" 違い {miss[:4]}" if miss else ""))
        # 振りの 1 回目と最後の回: 同じ seed の重みで 1 頭ずつ足した値と、場・場 − 基準が一致(同じ引き直しの中)
        rows = make_rows(sel)
        tot, acc, seeds = analyze("jra", rows, scopes)
        for bidx in (0, N_BOOT - 1):
            wmap = {}
            for v, sd in seeds.items():
                dates = sorted({b2["date"] for _, b2 in sel if b2["venue"] == v})
                W = np.random.default_rng(sd).multinomial(len(dates), np.full(len(dates), 1.0 / len(dates)), size=N_BOOT)[bidx]
                wmap.update({(v, d): float(w) for d, w in zip(dates, W)})
            wf = lambda b2: wmap[(b2["venue"], b2["date"])]  # noqa: E731
            ok = True
            for q in ("top3", "place_roi"):
                dv, db = _direct(sel, tokyo, 0, q, "jra", weight=wf), _direct(sel, every, 0, q, "jra", weight=wf)
                av, ab = qty(acc["中央 東京 全体"][bidx], q)[0], qty(acc["中央 全場"][bidx], q)[0]
                ok = ok and abs(av - dv) < 1e-9 and abs((av - ab) - (dv - db)) < 1e-9
            check(ok, f"[{tag}] 振りの {bidx + 1} 回目: 東京 1番人気の 主・複勝の回収率と 場 − 基準 が同じ重みの足し算と一致")
        # 払戻の記録の無いレースは回収率からだけ外れる
        tk = [r for r, b2 in sel if b2["venue"] == "東京"]
        c = sc["中央 東京 全体"]
        nw, npl = sum(not r.has_win_pay for r in tk), sum(not r.has_place_pay for r in tk)
        check(nw > 0 and npl > 0 and c["no_win_pay_races"] == nw and c["no_place_pay_races"] == npl
              and sum(c["horses"].values()) == sum(len(r.runners) for r in tk)
              and sum(c["win_pay_horses"].values()) == sum(len(r.runners) for r in tk if r.has_win_pay)
              and sum(c["place_pay_horses"].values()) == sum(len(r.runners) for r in tk if r.has_place_pay),
              f"[{tag}] 払戻の記録の無いレース(単勝 {nw}・複勝 {npl})は回収率の分母からだけ外れ、主の頭数には入る")
        allv = _items(sc)
        check(all(x["lo"] <= x["est"] <= x["hi"] for x in allv), f"[{tag}] すべての区間が点推定を含む({len(allv)} 本)")
        res = _fake_res("jra", part, out)
        text = json.dumps(res, ensure_ascii=False, indent=1, default=_jd, allow_nan=False)
        md = report(res)
        check(json.loads(text)["scopes"]["中央 東京 全体"]["races"] == c["races"], f"[{tag}] json にできる(nan なし)")
        check("有意" not in md and "確認" not in md.replace(NO_DIFF, ""), f"[{tag}] md に「有意」が無く、「確認」は「{NO_DIFF}」の中だけ")
        t = c["groups"]["1番人気"]["top3"]
        dt = c["groups"]["1番人気"]["diff_top3"]
        print(f"     [{tag}] 東京 1番人気 主 {f_pt(t)} 前半/後半 {f_half(t)} {f_word(t, out['n']['n'])}"
              f" / 場 − 基準 {f_pt(dt)} / 全場 {f_pt(sc['中央 全場']['groups']['1番人気']['top3'])}"
              f" / 単勝 {f_roi(c['groups']['1番人気']['win_roi'])} 複勝 {f_roi(c['groups']['1番人気']['place_roi'])}")
        if plant:
            check(abs(t["est"] - lift * 100) < 3.0 and t["lo"] > 0 and t["lo"] <= lift * 100 <= t["hi"]
                  and t["word"] == WORDS["top3"][0] and t["remain"],
                  f"[{tag}] 東京の 1番人気に植えた分(期待 +{lift * 100:.2f}pt)が正の向き・同じくらいの大きさで出て、区間が含み、残る")
            w1 = c["groups"]["1番人気"]["win"]
            check(abs(w1["est"]) < 3.0, f"[{tag}] 3 着に上げただけなので 勝ち − 見込み は 0 付近({w1['est']:+.2f})")
            check(dt["est"] > 0, f"[{tag}] 場 − 基準 も正({dt['est']:+.2f})")
            md_planted = md
            # 食い違いで止まる・数える
            r0 = races[0]
            races2 = [dataclasses.replace(r0, runners=r0.runners[:-1])] + races[1:]
            sel2, sk2 = select(races2, base)
            check(sk2["出走馬が base と違う"] == 1 and stops(lambda: count_core("jra", sel2, Counter(), sk2, {}, {})),
                  f"[{tag}] 出走馬が base と 1 頭違えば止まる")
            sel3, sk3 = select(races[1:], base)
            p3, _ = count_core("jra", sel3, Counter(), sk3, {}, {})
            check(sk3["base にあり load_races に無い"] == 1 and p3["races"] == len(base) - 1,
                  f"[{tag}] base にあって load_races に無いレースは数えて外す(両方にあるレースだけ)")
            r1, b1 = sel[0]
            r1z = dataclasses.replace(r1, runners=[dataclasses.replace(x, exp3=0.0) for x in r1.runners])
            check(stops(lambda: run_core("jra", [(r1z, b1)] + sel[1:], part, scopes)), f"[{tag}] 市場の見込みが付いていなければ止まる")
        else:
            check(abs(t["est"]) < 2.5, f"[{tag}] 東京の 1番人気の 主 は 0 付近({t['est']:+.2f})")
            ivs = [x for x in _items(sc) if x["word"] is not None]
            cover = sum(x["lo"] <= 0 <= x["hi"] for x in ivs)
            # 当たり外れなので落とさない(緩く見る)。8 割を切ったら印だけ出す
            print(f"     [{tag}] 0 を含む区間 {cover}/{len(ivs)}" + ("" if cover >= 0.8 * len(ivs) else "  注意: 8 割を切った"))
    # 4. 場が 1 つだけの地域(地方の形): 基準 = その場なので、場 − 基準 は振りの各回で 0(同じ引き直しの中で引いている)
    races, base, _ = fake_world("nar", ("園田",), 0.0, seed=13, days=120)
    sel, skip_sel = select(races, base)
    part, scopes = count_core("nar", sel, Counter(), skip_sel, {"fake": True}, {"盛岡の芝": 0})
    out = run_core("nar", sel, part, scopes)
    sc = out["scopes"]
    diffs = _items({"x": sc["地方 園田 全体"]}, "diff_")
    check(len(diffs) == 16 and all(x["est"] == 0 and x["lo"] == 0 and x["hi"] == 0 for x in diffs),
          f"[場が 1 つ] 地方 園田 全体 − 地方 全場 は {len(diffs)} 本とも 0 [0, 0]")
    check(not sc["地方 盛岡 全体"]["shown"] and "groups" not in sc["地方 盛岡 全体"] and out["n"] == part["n_planned"],
          f"[場が 1 つ] レースの無い範囲(盛岡・水沢)は数だけで、区間の数 {out['n']} が counts と一致")
    bad = _norm(part)
    bad["scopes"]["地方 全場"]["win_pay_races"] = 0
    check(stops(lambda: run_core("nar", sel, bad, scopes)), "[場が 1 つ] 基準に払戻の記録のあるレースが無ければ止まる")
    res = _fake_res("nar", part, out)
    md = report(res)
    text = json.dumps(res, ensure_ascii=False, indent=1, default=_jd, allow_nan=False)
    check("地方 園田 全体" in md and len(text) > 0, "[場が 1 つ] json(nan なし)と md を作れる")
    print("")
    print("---- md の見本(植えた方の先頭 24 行)----")
    print("\n".join(md_planted.splitlines()[:24]))
    # 5. 全場の形(設計書 6 章): 中央 10 場・京都は後半だけ(2023-04 の再開の形)。4 場の版の範囲は全場版でも同じ値・
    #    京都の範囲は落ちずに「残る」を判定しない・n = 基準 48 + 場ごと 96 × 10
    print("")
    races, base, _ = fake_world("jra", VENUES["jra"], 0.0, seed=14, days=30, per_day=6, late_only=("京都",))
    sel, skip_sel = select(races, base)
    part4, scopes4 = count_core("jra", sel, Counter(), skip_sel, {"fake": True}, {})
    partA, scopesA = count_core("jra", sel, Counter(), skip_sel, {"fake": True}, {}, "all")
    out4, outA = run_core("jra", sel, part4, scopes4), run_core("jra", sel, partA, scopesA)
    scA, nv = outA["scopes"], len(VENUES["jra"])
    check(len(scopesA) == 3 + 3 * nv and outA["n"] == partA["n_planned"] == n_intervals(scA)
          and outA["n"]["n"] == 48 + 96 * nv,
          f"[全場] 範囲 {len(scopesA)} 個(基準 3 + {nv} 場 × 全体・芝・ダート)、区間の数 {outA['n']['n']} = counts の n"
          f" = 48 + 96 × {nv}")
    diff4 = [nm for nm in out4["scopes"] if _norm(out4["scopes"][nm]) != _norm(scA.get(nm))]
    check(set(out4["scopes"]) < set(scA) and not diff4,
          f"[全場] 4 場の版の {len(out4['scopes'])} 範囲は全場版でも同じ値(区間・前半/後半・言葉まで)"
          + (f" 違い {diff4}" if diff4 else ""))
    kyo = [nm for nm in scA if nm.startswith("中央 京都 ")]
    he = half_empty(partA["scopes"])
    check(len(kyo) == 3 and sorted(he) == sorted(kyo) and all(partA["scopes"][nm]["half_races"][0] == 0 for nm in kyo),
          f"[全場] 前半が 0 レースの範囲は京都の 3 つだけ {he}")
    kx = [x for nm in kyo for x in _items({nm: scA[nm]}) if x["word"] is not None]
    check(len(kx) == 3 * len(GROUPS) * 6 and all(x["remain"] is None and x["half"][0] is None and x["half"][1] is not None
                                                 and x["lo"] <= x["est"] <= x["hi"] for x in kx),
          f"[全場] 京都の言葉のある区間 {len(kx)} 本は「残る」を判定しない(remain = null・前半 = null・後半と区間は出る)")
    others = [x for nm in scA if nm not in kyo for x in _items({nm: scA[nm]}) if x["word"] is not None]
    check(all(isinstance(x["remain"], bool) for x in others),
          f"[全場] 京都以外の言葉のある区間 {len(others)} 本は今までどおり「残る」を判定する")
    kyoto = lambda b: b["venue"] == "京都"  # noqa: E731
    k1 = scA["中央 京都 全体"]["groups"]["1番人気"]["top3"]
    dv, hv = _direct(sel, kyoto, 0, "top3", "jra"), _direct(sel, kyoto, 0, "top3", "jra", half=1)
    check(abs(k1["est"] - 100 * dv) < 0.006 and abs(k1["half"][1] - 100 * hv) < 0.006,
          "[全場] 京都 1番人気の主の全体と後半が 1 頭ずつの足し算と一致")
    resA = _fake_res("jra", partA, outA)
    textA = json.dumps(resA, ensure_ascii=False, indent=1, default=_jd, allow_nan=False)
    mdA = report(resA, "all")
    krow = [ln for ln in mdA.splitlines() if ln.startswith("| 中央 京都 全体 | 1番人気 |")]
    check(json.loads(textA)["scopes"]["中央 京都 芝"]["half_races"][0] == 0 and "(全場版)" in mdA
          and "前半か後半に 0 レースの範囲" in mdA and len(krow) == 3 and "| — / " in krow[0],
          "[全場] json(nan なし)と md を作れる。md の京都の行の前半は —")
    # 新しい枝(半分が出ず、区間が 0 をまたがない)を決まった入力で通す(作り物の京都は差が出ないことが多いため)
    reps = 0.02 + np.linspace(0.0, 0.01, N_BOOT)
    iv, iv2 = interval(0.025, [np.nan, 0.03], reps, WORDS["top3"]), interval(0.025, [0.01, 0.03], reps, WORDS["top3"])
    check(iv["word"] == WORDS["top3"][0] and iv["remain"] is None and iv["half"] == [None, 3.0]
          and f_word(iv, 99) == "残るは計算できない・見込みより来る・99 本の中の 1 本"
          and iv2["remain"] is True and f_word(iv2, 99) == "残る・見込みより来る・99 本の中の 1 本",
          "[全場] 半分が出ないときは「残るは計算できない」、前半・後半がそろえば今までどおり「残る」")
    print(f"     [全場] 京都 1番人気 主 {f_pt(k1)} 前半/後半 {f_half(k1)} {f_word(k1, outA['n']['n'])}")
    if fails:
        raise SystemExit(f"selftest NG {len(fails)} 件")
    print("selftest OK")


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")  # cp932 で出せない文字(− 〜 など)で落ちないように
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="phase299 人気の信頼度(この場は固いか荒れるか)")
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    ap.add_argument("--scope", choices=SCOPE_CHOICES, default="four",
                    help="four = 4 場(既定・今までどおり)、all = 全場版(設計書 6 章。出力は all/ の下)")
    a = ap.parse_args()
    if a.mode == "counts":
        counts(a.region, a.scope)
    elif a.mode == "run":
        if a.region != "both":
            raise SystemExit("run は両方の地域を 1 回で")
        run(a.scope)
    else:
        selftest()


if __name__ == "__main__":
    main()
