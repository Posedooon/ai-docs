"""phase299 場のカルテ 1 段目 — 枠: 外枠有利・内枠有利は市場の見込みを越えるか(2026-11-16、記述・α なし)。

設計書: reports/phase299_venue_profile_design.md v1.0(2 章 共通の決め・3.1 枠)。v1.1 は 3.4〜3.8 を足しただけで 2 章・3.1 は同じ。
v1.2 の 6 章(全場版)は --scope all で出す(下の「全場版」の節)。既定(--scope four)は今の 4 場のまま。

結果を読む前に固定した物(設計書 2 章・3.1 を写した。順は設計書 1 章: 道具と counts → 本体がコミット → run を 1 回):
- 場: 東京(中央 05)・盛岡(35)・水沢(36)・園田(50)。基準 = 同じ地域の全場(中央 10 場・地方 14 場)。盛岡の芝は数だけ。
- 窓: 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)、
      地方 2023-10-01〜2026-06-30(class_front.load("nar") = db_window_nar)。DB を直に開かない。
      古い年・2025(中央)・取り置き・前向きは読まない。
- レース: class_front.base_races の集合(障害・新馬・直線・帯広・地方の芝・レベルを読めない・5 頭未満・
  通過順のある馬が 8 割未満を除く)と horse_aptitude.load_races の両方にあるレース。
  出走馬(単勝オッズのある馬)は全頭を 1 行にする(枠では通過順の有無で馬を落とさない。class_front.build_rows は使わない)。
- 市場の見込み: class_front と同じ。中央は phase37 の固定 tb._market(tb.P37_MARKET, "market")、
  地方は ダート・帯広除きの後に ha.market(fit_period=le.NAR_FIT)。量 = 3着内 − exp3(ポイント)。副に 勝ち − expw。
- 群: 馬番の出走馬の中の順位で 内(順位 ≤ n/3)・中・外(順位 > 2n/3)。n = 出走馬の数(取消は数えない)。
- 主: 外 − 内 の (3着内 − exp3)。正 = 外枠が市場の見込みより来る。
- 副: 内・中・外それぞれの (3着内 − exp3) と素の 3着内率、場の全体だけ 良 / 稍重以上 に分けた主。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・2,000 回・seed 固定(SEED + 場の通し番号)。
  場ごとに振り(class_front_pt.Venue.boot と同じ形)、基準は全場の振りの和。場と基準は同じ引き直しの中で出し、
  「場 − 基準」も各回で引いて区間を出す。
- 半分: 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06(点推定だけ)。
  「残る」= 全体の区間が 0 をまたがず、前半・後半の点推定が同じ符号(区間の側と同じ向き)。
- 出す範囲: 場の全体・東京の芝/ダ・コース(場 × 芝ダ × 距離、窓で 100 レース以上。足りないコースは数だけ)・基準。
  基準の取り方: 場の全体 → 同じ地域の全場、東京の芝/ダ → 中央全場の同じ芝ダ、東京のコース → 中央全場の同じ芝ダ、
  地方のコース → 地方の全場。
- 試した本数 n = 出した区間の数(前半・後半の点推定は数えない)。区間が 0 をまたがない物には「n 本の中の 1 本」を添える。
  n は counts の段で範囲の一覧から決まる(n_planned)。run はそれと出した区間の数が合わなければ止まる。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
- 設計書が決めていない所(この道具の読み。報告で聞く。変えるときは下の 2 つの定数だけ):
  ・SUB_WIN_FULL = True: 副の 勝ち − expw も 外 − 内 の形で区間と「場 − 基準」を出し、n に数える。
  ・COND_WITH_BASE = False: 場の全体の 良 / 稍重以上 の主は区間を出して n に数えるが、基準は付けない。
  ・内・中・外の内訳と素の率は点推定だけ(n に数えない)。
  ・馬場の組: 良 = 良、稍重以上 = 稍重・重・不良、それ以外(空など)は不明でどちらにも入れない(全体には入る)。
    track_condition の生の値ごとのレース数を counts に出す。
  ・コースが 100 レース未満、または馬場の組が 100 レース未満なら数だけ(区間を出さない)。
- 守り: 中央は data/raw/jravan/keiba_jv.lock があるか、keiba_jv.db の更新時刻が 2026-11-16 21:00 より前なら読まずに止まる
  (今夜 21:00 からの週次の更新が書くため)。run は gate.json があれば止まる。counts と件数・窓・除いた数・範囲・n が
  合わなければ止まる。load_races と base の出走馬が 1 頭でも違えば止まる。馬番が重複していたら止まる。

全場版(設計書 6 章、v1.2。--scope all。既定の動き・出力の場所・n は変えない):
- 場: 中央 10 場・地方 14 場(cf.JRA_NAME・cf.NAR_NAME の全部。帯広は入れない)。中央は各場の芝/ダも分ける。
  地方の芝(盛岡)は数だけ(既定と同じ)。2 章・3.1 の決め(群・量・区間・半分・基準・100 レースの線)は変えず、場だけを広げる。
  振りの seed は場の通し番号(ALL_VENUES)で決まり、基準はどちらも全場の振りの和なので、4 場の範囲の値は既定と同じになる。
- 範囲: 各場の全体(と 良 / 稍重以上)・中央の各場の芝/ダ・コース(場 × 芝ダ × 距離、窓で 100 レース以上)・基準。
  範囲の名前・json のキーは既定と同じ形(meta にだけ scope = "all" と targets を足す)。
- 前半か後半に 0 レースの範囲(京都は 2023-04 の再開で中央の前半が 0)は「残る」を判定しない:
  json は remain = null・half の空の側も null、md は「残るは計算できない」。区間と言葉は全体で出す。
  既定の 4 場で前半か後半が 0 なのは数だけのコースだけなので、既定の結果はこの決めで変わらない。
- 出力: all/gate_counts.json・all/gate.json・all/gate.md(all/ が無ければ作る)。run は all/gate.json があれば止まり、
  all/gate_counts.json と件数・窓・除いた数・範囲・n が合わなければ止まる。n は全場版の中で数える(既定の n とは別)。

使い方(--scope: four = 今の 4 場・既定、all = 全場版で出力は all/ の下):
  uv run python reports/phase299_logs/gate.py counts [--region nar|jra|both] [--scope four|all]
      着順・タイム・通過順・オッズの集計を出さない。何度でも。gate_counts.json の指定の地域だけを書き換える
      (範囲ごとのレース数・内中外の頭数・前半/後半のレース数・除いた数・窓・HEAD・出す範囲と n)。
  uv run python reports/phase299_logs/gate.py run [--scope four|all]   1 回だけ → gate.json・gate.md
  uv run python reports/phase299_logs/gate.py selftest   DB を使わない作り物で run と同じ道を通す(標準出力だけ)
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

OUT, REPORT, COUNTS = HERE / "gate.json", HERE / "gate.md", HERE / "gate_counts.json"
ALL_DIR = HERE / "all"  # 全場版(設計書 6 章)の出力の場所
SCOPE_SETS = ("four", "all")  # four = 今の 4 場(既定)、all = 全場版
PERIOD = cf.PERIOD  # 中央 2021-01-01〜2024-12-31・地方 2023-10-01〜2026-06-30
HALF_START = {"jra": "2023-01-01", "nar": "2025-03-01"}  # 後半の最初の日(前半はこれより前)
REGIONS = ("jra", "nar")
TAG = {"jra": "中央", "nar": "地方"}
TARGET = {"jra": ("東京",), "nar": ("盛岡", "水沢", "園田")}
SURF_SPLIT = ("東京",)  # 芝/ダを分けて出す場
SURFACES = ("芝", "ダート")
VENUES = {"jra": tuple(cf.JRA_NAME.values()), "nar": tuple(cf.NAR_NAME.values())}
ALL_VENUES = VENUES["jra"] + VENUES["nar"]  # seed の通し番号の順
GROUPS = ("内", "中", "外")
VALS = ("cnt", "top3", "exp3", "win", "expw")
QTY = {"top3": (1, 2), "win": (3, 4)}  # 実際・見込みの VALS の位置
COND_OF = {"良": "良", "稍重": "稍重以上", "重": "稍重以上", "不良": "稍重以上"}
CONDS = ("良", "稍重以上")
MIN_RACES, N_BOOT, SEED = 100, 2000, 2990100
MORIOKA = "35"
# 設計書が決めていない所(docstring の「この道具の読み」)。報告で聞いて、変えるならここだけ。
SUB_WIN_FULL = True  # 副の 勝ち − expw にも区間と「場 − 基準」を出して n に数える
COND_WITH_BASE = False  # 良 / 稍重以上 の主に基準(同じ地域の全場の同じ馬場)を付けない
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_SAFE_AFTER = datetime(2026, 11, 16, 21, 0)
NO_DIFF = "差を確認できない"
REMAIN_NA = "残るは計算できない"  # 前半か後半が 0 レースの範囲(設計書 6 章)。区間の「計算できない」とは別
WORDS = {"gap_top3": ("外枠が見込みより来る", "内枠が見込みより来る"),
         "gap_win": ("外枠が見込みより勝つ", "内枠が見込みより勝つ"),
         "diff": ("基準より外枠寄り", "基準より内枠寄り")}
CHECK_KEYS = ("window", "races", "skip", "count_only", "cond_raw", "half_start", "scopes", "courses_shown",
              "courses_count_only", "n_planned")


# ---- 部品 ------------------------------------------------------------------------------------
def gate_groups(numbers: list[int]) -> dict[int, int]:
    """馬番 → 群(0 = 内・1 = 中・2 = 外)。出走馬の中の馬番の順位で 内 ≤ n/3・外 > 2n/3(cf.group と同じ規則)。

    counts(base の馬番)と run(load_races の出走馬)で同じこの関数を使う。馬番が重複していたら止める。
    """
    nums = [int(x) for x in numbers]
    if len(set(nums)) != len(nums):
        raise SystemExit(f"馬番が重複している: {sorted(nums)}")
    n = len(nums)
    return {num: cf.group(i + 1, n) for i, num in enumerate(sorted(nums))}


def cond_class(tc: str | None) -> str:
    return COND_OF.get((tc or "").strip(), "不明")


def targets(region: str, scope: str) -> tuple[str, ...]:
    """範囲を出す場。既定 = TARGET(4 場)、all = その地域の全場(設計書 6 章)。モジュールの定数は書き換えない。"""
    return VENUES[region] if scope == "all" else TARGET[region]


def surf_split(scope: str) -> tuple[str, ...]:
    """芝/ダを分けて出す場。既定 = 東京、all = 中央の全場。"""
    return VENUES["jra"] if scope == "all" else SURF_SPLIT


def paths(scope: str) -> tuple[Path, Path, Path]:
    """(json・md・counts)の場所。既定は今の場所、all は all/ の下。"""
    if scope not in SCOPE_SETS:
        raise SystemExit(f"知らない scope: {scope}")
    if scope == "all":
        return ALL_DIR / "gate.json", ALL_DIR / "gate.md", ALL_DIR / "gate_counts.json"
    return OUT, REPORT, COUNTS


def rel(p: Path) -> str:
    """phase299_logs からの相対の名前(既定は gate.json など今までと同じ、all は all/gate.json)。"""
    return p.relative_to(HERE).as_posix()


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
    distance: int | None
    cond: str
    groups: tuple[int, int, int]  # 内・中・外の頭数


class Row(NamedTuple):
    venue: str
    date: str
    surface: str
    distance: int | None
    cond: str
    race_id: str
    group: int
    top3: float
    exp3: float
    win: float
    expw: float


@dataclass(frozen=True)
class Scope:
    name: str
    kind: str  # 基準・場・芝ダ・コース・馬場
    venues: tuple[str, ...]
    surface: str | None = None
    distance: int | None = None
    cond: str | None = None
    base: str | None = None  # 「場 − 基準」を引く相手の範囲の名前
    qs: tuple[str, ...] = ("top3",)  # 区間を出す量(top3 = 主、win = 副の 勝ち − expw)

    def has(self, venue: str, surface: str, distance: int | None, cond: str) -> bool:
        return (venue in self.venues and (self.surface is None or surface == self.surface)
                and (self.distance is None or distance == self.distance) and (self.cond is None or cond == self.cond))


# ---- 範囲と件数(着順・タイム・通過順・オッズの集計を出さない) ---------------------------------
def infos_from_base(base: dict, tc: dict) -> dict[str, RaceInfo]:
    out = {}
    for rid, b in base.items():
        c = Counter(gate_groups(b["numbers"]).values())
        out[rid] = RaceInfo(b["venue"], b["date"], b["surface"], b["distance"], cond_class(tc.get(rid)), (c[0], c[1], c[2]))
    return out


def infos_from_rows(rows: list[Row]) -> dict[str, RaceInfo]:
    acc: dict = {}
    for r in rows:
        a = acc.setdefault(r.race_id, [r.venue, r.date, r.surface, r.distance, r.cond, [0, 0, 0]])
        a[5][r.group] += 1
    return {rid: RaceInfo(*a[:5], tuple(a[5])) for rid, a in acc.items()}


def _course_key(sd: tuple) -> tuple:
    return SURFACES.index(sd[0]), sd[1] if sd[1] is not None else -1


def make_scopes(region: str, infos: dict[str, RaceInfo], scope: str = "four") -> list[Scope]:
    """出す範囲の一覧(着順を読まずに、窓の中のコースから決まる)。基準を先に並べる。

    scope = all は全場版(設計書 6 章): 場をその地域の全場に、芝/ダを分ける場を中央の全場にするだけで、
    範囲の名前・基準の取り方・量は既定と同じ。
    """
    tag, allv = TAG[region], VENUES[region]
    split = surf_split(scope)
    full = ("top3", "win") if SUB_WIN_FULL else ("top3",)
    whole = f"{tag} 全場"
    out = [Scope(whole, "基準", allv, qs=full)]
    if region == "jra":
        out += [Scope(f"中央 全場 {s}", "基準", allv, surface=s, qs=full) for s in SURFACES]
    if COND_WITH_BASE:
        out += [Scope(f"{whole} {c}", "基準", allv, cond=c) for c in CONDS]
    for v in targets(region, scope):
        out.append(Scope(f"{tag} {v} 全体", "場", (v,), base=whole, qs=full))
        out += [Scope(f"{tag} {v} 全体 {c}", "馬場", (v,), cond=c, base=f"{whole} {c}" if COND_WITH_BASE else None)
                for c in CONDS]
        if v in split:
            out += [Scope(f"{tag} {v} {s}", "芝ダ", (v,), surface=s, base=f"中央 全場 {s}", qs=full) for s in SURFACES]
        for s, d in sorted({(i.surface, i.distance) for i in infos.values() if i.venue == v}, key=_course_key):
            b = f"中央 全場 {s}" if region == "jra" else whole
            out.append(Scope(f"{tag} {v} {s} {d}m", "コース", (v,), surface=s, distance=d, base=b, qs=full))
    return out


def scope_counts(region: str, scopes: list[Scope], infos: dict[str, RaceInfo]) -> dict:
    hs = HALF_START[region]
    out = {}
    for s in scopes:
        sel = [i for i in infos.values() if s.has(i.venue, i.surface, i.distance, i.cond)]
        out[s.name] = {"kind": s.kind, "base": s.base, "races": len(sel),
                       "half_races": [sum(1 for i in sel if i.date < hs), sum(1 for i in sel if i.date >= hs)],
                       "blocks": len({(i.venue, i.date) for i in sel}),
                       "horses": {g: sum(i.groups[gi] for i in sel) for gi, g in enumerate(GROUPS)},
                       "shown": len(sel) >= MIN_RACES}
    return out


def n_planned(scopes: list[Scope], sc: dict) -> dict:
    """出す区間の数(= 試した本数 n)。主 = 場・芝ダ・コース・基準の 3着内 の 外 − 内 と 場 − 基準、副 = 勝ち・馬場の組。"""
    main = sub = 0
    for s in scopes:
        if not sc[s.name]["shown"]:
            continue
        k = 2 if (s.base and sc[s.base]["shown"]) else 1
        if s.kind == "馬場":
            sub += k * len(s.qs)
        else:
            main += k
            sub += k * (len(s.qs) - 1)
    return {"n": main + sub, "主": main, "副": sub}


def count_core(region: str, base: dict, skip, tc: dict, window: dict, extra: dict,
               scope: str = "four") -> tuple[dict, list[Scope]]:
    """counts と run で同じ件数の部分。着順・タイム・通過順・オッズを使わない(base の馬番と races の馬場だけ)。"""
    infos = infos_from_base(base, tc)
    scopes = make_scopes(region, infos, scope)
    sc = scope_counts(region, scopes, infos)
    raw = Counter((tc.get(rid) or "(空)") for rid in base)
    part = {"window": window, "races": len(base), "skip": dict(skip), "count_only": extra,
            "cond_raw": dict(sorted(raw.items())), "half_start": HALF_START[region], "scopes": sc,
            "courses_shown": [s.name for s in scopes if s.kind == "コース" and sc[s.name]["shown"]],
            "courses_count_only": {s.name: sc[s.name]["races"] for s in scopes if s.kind == "コース" and not sc[s.name]["shown"]},
            "n_planned": n_planned(scopes, sc)}
    return part, scopes


def count_region(region: str, conn, base: dict, skip, scope: str = "four") -> tuple[dict, list[Scope]]:
    tc = dict(conn.execute("SELECT race_id, track_condition FROM races"))
    extra = {}
    if region == "nar":
        extra["盛岡の芝"] = conn.execute("SELECT count(*) FROM races WHERE track_code = ? AND surface = '芝'",
                                        (MORIOKA,)).fetchone()[0]
    return count_core(region, base, skip, tc, describe(conn, *PERIOD[region]), extra, scope)


def check_counts(region: str, part: dict, stored: dict) -> None:
    """counts の件数・窓・除いた数・範囲・n と合わなければ止める。"""
    a = _norm(part)
    bad = [k for k in CHECK_KEYS if a.get(k) != stored.get(k)]
    if bad:
        raise SystemExit(f"{region}: counts と合わない {bad}(counts を作り直してから)")


# ---- 行と集計 ----------------------------------------------------------------------------------
def make_rows(races: list, base: dict) -> tuple[list[Row], Counter]:
    """base にあるレースの出走馬を全頭 1 行にする。出走馬の馬番が base と違うレース・load_races に無いレースを数える。"""
    rows, skip, seen = [], Counter(), set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        nums = [x.number for x in r.runners]
        if sorted(nums) != b["numbers"]:
            skip["出走馬が counts と違う"] += 1
            continue
        g = gate_groups(nums)
        c = cond_class(r.condition)
        for x in r.runners:
            rows.append(Row(b["venue"], b["date"], b["surface"], b["distance"], c, r.race_id, g[x.number],
                            float(x.top3), float(x.exp3), float(x.win), float(x.expw)))
        skip["使ったレース"] += 1
    skip["出走馬が counts と違う"] += 0
    skip["counts にあり load_races に無い"] = len(set(base) - seen)
    return rows, skip


class Venue:
    """1 場の [開催日, セル(芝ダ × 距離 × 馬場の組), 群 3, VALS 5] と、開催日の前半(0)・後半(1)。"""

    def __init__(self, rows: list[Row], half_start: str):
        self.dates = sorted({r.date for r in rows})
        self.cells = sorted({(r.surface, r.distance, r.cond) for r in rows},
                            key=lambda c: (c[0], c[1] if c[1] is not None else -1, c[2]))
        di = {d: i for i, d in enumerate(self.dates)}
        ci = {c: i for i, c in enumerate(self.cells)}
        self.nb = len(self.dates)
        self.X = np.zeros((self.nb, len(self.cells), len(GROUPS), len(VALS)))
        bi = np.array([di[r.date] for r in rows], dtype=np.int64)
        cj = np.array([ci[(r.surface, r.distance, r.cond)] for r in rows], dtype=np.int64)
        gi = np.array([r.group for r in rows], dtype=np.int64)
        vals = np.array([(1.0, r.top3, r.exp3, r.win, r.expw) for r in rows], dtype=float)
        np.add.at(self.X, (bi, cj, gi), vals)
        self.half = np.array([0 if d < half_start else 1 for d in self.dates], dtype=np.int64)

    def mask(self, s: Scope, venue: str) -> np.ndarray:
        return np.array([s.has(venue, *c) for c in self.cells], dtype=bool)

    def boot(self, seed: int) -> np.ndarray:
        """class_front_pt.Venue.boot と同じ: 開催日を重みで引き直す(N_BOOT 回)。"""
        rng = np.random.default_rng(seed)
        W = rng.multinomial(self.nb, np.full(self.nb, 1.0 / self.nb), size=N_BOOT).astype(float)
        return (W @ self.X.reshape(self.nb, -1)).reshape((N_BOOT,) + self.X.shape[1:])


def analyze(region: str, rows: list[Row], scopes: list[Scope]) -> tuple[dict, dict, dict]:
    """範囲ごとの和 tot [全体・前半・後半, 群, VALS] と振りの和 acc [N_BOOT, 群, VALS]。場ごとに振り、基準は場の振りの和。"""
    by_v: dict = defaultdict(list)
    for r in rows:
        by_v[r.venue].append(r)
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
            m = V.mask(s, v)
            if not m.any():
                continue
            Xm = V.X[:, m].sum(axis=1)  # [開催日, 群, VALS]
            tot[s.name][0] += Xm.sum(axis=0)
            tot[s.name][1] += Xm[V.half == 0].sum(axis=0)
            tot[s.name][2] += Xm[V.half == 1].sum(axis=0)
            acc[s.name] += B[:, m].sum(axis=1)
        del B
    return tot, acc, seeds


def gap(S: np.ndarray, q: str) -> np.ndarray:
    """S [..., 群 3, VALS] → 外 − 内 の (実際 − 見込み)(割合。pt は ×100)。"""
    a, e = QTY[q]
    with np.errstate(divide="ignore", invalid="ignore"):
        d = (S[..., a] - S[..., e]) / S[..., 0]
    return d[..., 2] - d[..., 0]


def interval(est, halves, reps: np.ndarray, words: tuple[str, str]) -> dict:
    ok = np.isfinite(reps)
    lo, hi = (float(x) for x in np.percentile(reps[ok], [2.5, 97.5])) if ok.any() else (np.nan, np.nan)
    h = [float(x) for x in halves]
    if not (np.isfinite(lo) and np.isfinite(hi)):
        word = "計算できない"
    elif lo > 0:
        word = words[0]
    elif hi < 0:
        word = words[1]
    else:
        word = NO_DIFF
    if all(np.isfinite(x) for x in h):
        remain = bool((lo > 0 and all(x > 0 for x in h)) or (hi < 0 and all(x < 0 for x in h)))
    else:
        # 前半か後半が 0 レース(5 頭以上のレースなら内・外に必ず馬がいるので、点推定が出ないのはこのときだけ)。
        # 「残る」を判定しない(設計書 6 章「計算できない」)。json は null、区間と言葉は全体のまま。
        remain = None
    return {"est": pct(est), "lo": pct(lo), "hi": pct(hi), "half": [pct(x) for x in h], "word": word, "remain": remain,
            "nan_reps": int((~ok).sum())}


def summarize(scopes: list[Scope], sc: dict, tot: dict, acc: dict) -> dict:
    out = {}
    for s in scopes:
        rec = dict(sc[s.name])
        out[s.name] = rec
        if not rec["shown"]:
            continue
        T = tot[s.name][0]
        with np.errstate(divide="ignore", invalid="ignore"):
            rec["groups"] = {g: {"top3_rate": pct(T[gi, 1] / T[gi, 0]), "win_rate": pct(T[gi, 3] / T[gi, 0]),
                                 "top3_minus_exp3": pct((T[gi, 1] - T[gi, 2]) / T[gi, 0]),
                                 "win_minus_expw": pct((T[gi, 3] - T[gi, 4]) / T[gi, 0])}
                             for gi, g in enumerate(GROUPS)}
        for q in s.qs:
            g_all, g_half, g_rep = gap(tot[s.name][0], q), gap(tot[s.name][1:], q), gap(acc[s.name], q)
            rec[f"gap_{q}"] = interval(g_all, g_half, g_rep, WORDS[f"gap_{q}"])
            if s.base and sc[s.base]["shown"]:
                b_all, b_half, b_rep = gap(tot[s.base][0], q), gap(tot[s.base][1:], q), gap(acc[s.base], q)
                rec[f"diff_{q}"] = interval(g_all - b_all, g_half - b_half, g_rep - b_rep, WORDS["diff"])
    return out


def n_intervals(scopes_out: dict) -> int:
    return sum(1 for s in scopes_out.values() for k in s if k.startswith(("gap_", "diff_")))


def run_core(region: str, races: list, base: dict, part: dict, scopes: list[Scope]) -> dict:
    """run の中身(DB の後)。selftest も同じ道を通す。食い違いがあれば書く前に止まる。"""
    rows, skip = make_rows(races, base)
    if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
        raise SystemExit(f"{region}: load_races と counts の食い違い {dict(skip)}")
    if _norm(scope_counts(region, scopes, infos_from_rows(rows))) != _norm(part["scopes"]):
        raise SystemExit(f"{region}: 行から数えた範囲の件数が counts と合わない")
    tot, acc, seeds = analyze(region, rows, scopes)
    res = summarize(scopes, part["scopes"], tot, acc)
    n = n_intervals(res)
    if n != part["n_planned"]["n"]:
        raise SystemExit(f"{region}: 出した区間の数 {n} が counts の n {part['n_planned']['n']} と合わない")
    return {"skip_run": dict(skip), "horse_rows": len(rows), "seeds": seeds, "scopes": res, "n": n}


# ---- counts と run -----------------------------------------------------------------------------
def counts(region_arg: str, scope: str = "four") -> None:
    _, _, cpath = paths(scope)
    data = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
    for region in (("nar", "jra") if region_arg == "both" else (region_arg,)):
        if region == "jra":
            why = jra_guard()
            if why:
                print(f"[jra] 中央は数えない: {why}")
                continue
        conn, src = cf.load(region)
        base, skip = cf.base_races(conn, region)
        part, _ = count_region(region, conn, base, skip, scope)
        conn.close()
        data[region] = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"),
                        "period": PERIOD[region], "source": src, **part}
        cpath.parent.mkdir(parents=True, exist_ok=True)  # all/ が無ければ作る(既定の場所はもうある)
        cpath.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=_jd), encoding="utf-8")
        print_counts(region, data[region], scope)


def zero_half(sc: dict) -> dict:
    """前半か後半に 0 レースの範囲を「出す」と「数だけ」に分ける(名前 → [前半, 後半])。"""
    z = {name: s["half_races"] for name, s in sc.items() if 0 in s["half_races"]}
    return {"出す": {k: v for k, v in z.items() if sc[k]["shown"]}, "数だけ": {k: v for k, v in z.items() if not sc[k]["shown"]}}


def print_counts(region: str, p: dict, scope: str = "four") -> None:
    w = p["window"]
    print(f"[{region}] races {p['races']} skip {p['skip']}")
    print(f"  window {w['start']}..{w['end']} rows {w['rows']} dates {w['min_date']}..{w['max_date']} "
          f"sha {w['race_id_sha256'][:12]} commit {str(p['commit'])[:7]}")
    print(f"  track_condition {p['cond_raw']}")
    for name, s in p["scopes"].items():
        if s["kind"] != "コース":
            print(f"  {name}: races {s['races']} half {s['half_races']} blocks {s['blocks']} horses {s['horses']} "
                  f"shown {s['shown']}")
    print(f"  courses shown {[(c, p['scopes'][c]['races']) for c in p['courses_shown']]}")
    print(f"  courses count only {p['courses_count_only']}")
    print(f"  count only {p['count_only']} n_planned {p['n_planned']}")
    if scope == "all":
        sc = p["scopes"]
        kinds = Counter(s["kind"] for s in sc.values())
        shown = Counter(s["kind"] for s in sc.values() if s["shown"])
        z = zero_half(sc)
        print(f"  [all] 場 {kinds['場']} 範囲 {len(sc)} {dict(kinds)} うち出す {dict(shown)} 区間を出すコース {len(p['courses_shown'])}")
        print(f"  [all] 前半か後半が 0 レース(出す・残るは計算できない) {z['出す']}")
        print(f"  [all] 前半か後半が 0 レース(数だけ) {z['数だけ']}")


def run(scope: str = "four") -> dict:
    out_p, rep_p, cnt_p = paths(scope)
    again = " --scope all" if scope == "all" else ""
    if out_p.exists():
        raise SystemExit(f"{rel(out_p)} があるので止める(1 回だけ)")
    if not cnt_p.exists():
        raise SystemExit(f"{rel(cnt_p)} が無い(先に counts{again})")
    cnt = json.loads(cnt_p.read_text(encoding="utf-8"))
    for region in REGIONS:
        if "window" not in cnt.get(region, {}):
            raise SystemExit(f"{rel(cnt_p)} に {region} が無い(counts --region {region}{again} を先に)")
    why = jra_guard()
    if why:
        raise SystemExit(f"中央を読まないので止める: {why}")
    design = ("reports/phase299_venue_profile_design.md 2章・3.1・6章(v1.2 全場版)" if scope == "all"
              else "reports/phase299_venue_profile_design.md 2章・3.1(v1.0、v1.1 でも同じ)")
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"),
                          "design": design, "periods": PERIOD,
                          "half_start": HALF_START, "n_boot": N_BOOT, "seed": SEED, "min_races": MIN_RACES,
                          "sub_win_full": SUB_WIN_FULL, "cond_with_base": COND_WITH_BASE, "regions": list(REGIONS)},
                 "scopes": {}}
    if scope == "all":
        res["meta"].update({"scope": "all", "targets": {r: list(targets(r, scope)) for r in REGIONS}})
    for region in REGIONS:
        conn, src = cf.load(region)
        base, skip0 = cf.base_races(conn, region)
        part, scopes = count_region(region, conn, base, skip0, scope)
        check_counts(region, part, cnt[region])
        races = ha.load_races(conn, end=PERIOD[region][1])
        if region == "jra":
            mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
        else:
            races = [r for r in races if r.surface == "ダート" and r.track != "65"]
            mk = ha.market(races, fit_period=le.NAR_FIT)
        conn.close()
        out = run_core(region, races, base, part, scopes)
        del races
        res["meta"][region] = {"source": src, "window": part["window"], "market": mk, "skip_base": part["skip"],
                               "skip_run": out["skip_run"], "horse_rows": out["horse_rows"], "seeds": out["seeds"],
                               "count_only": part["count_only"], "cond_raw": part["cond_raw"],
                               "n_tried": out["n"], "n_planned": part["n_planned"]}
        res["scopes"].update(out["scopes"])
    m = res["meta"]
    m["n_tried"] = sum(m[r]["n_tried"] for r in REGIONS)
    m["n_main"] = sum(m[r]["n_planned"]["主"] for r in REGIONS)
    m["n_sub"] = sum(m[r]["n_planned"]["副"] for r in REGIONS)
    text = json.dumps(res, ensure_ascii=False, indent=1, default=_jd)
    md = report(res)  # 書く前に md まで作る(md で落ちても 1 回を使い切らない)
    if out_p.exists():
        raise SystemExit(f"{rel(out_p)} があるので止める(1 回だけ)")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(text, encoding="utf-8")
    rep_p.write_text(md, encoding="utf-8")
    print(f"{rel(out_p)} sha256", hashlib.sha256(out_p.read_bytes()).hexdigest()[:12], "n", m["n_tried"])
    return res


# ---- 報告の表 ----------------------------------------------------------------------------------
def f_iv(x: dict | None) -> str:
    if not x:
        return "—"
    if None in (x["est"], x["lo"], x["hi"]):
        return "計算できない"
    return f"{x['est']:+.2f} [{x['lo']:+.2f}, {x['hi']:+.2f}]"


def f_half(x: dict | None) -> str:
    if not x:
        return "—"
    return " / ".join("—" if v is None else f"{v:+.2f}" for v in x["half"])


def f_word(x: dict | None, n: int) -> str:
    if not x:
        return "—"
    w = x["word"]
    if w not in (NO_DIFF, "計算できない"):
        w = f"{w}・{n} 本の中の 1 本"
    if x["remain"] is None:  # 前半か後半が 0 レース(全場版の京都など)。区間の言葉はそのまま
        return REMAIN_NA + "・" + w
    return ("残る・" + w) if x["remain"] else w


def f_trip(s: dict, key: str, signed: bool) -> str:
    vals = [s["groups"][g][key] for g in GROUPS]
    return " / ".join("—" if v is None else (f"{v:+.2f}" if signed else f"{v:.1f}") for v in vals)


def report(res: dict) -> str:
    m, sc = res["meta"], res["scopes"]
    whole = m.get("scope") == "all"  # 全場版(設計書 6 章)。既定の文は変えない
    n = m["n_tried"]
    jp, nap = m["periods"]["jra"], m["periods"]["nar"]
    L = ["# phase299 場のカルテ 全場版 枠 — 外枠・内枠は市場の見込みを越えるか" if whole else
         "# phase299 場のカルテ 枠 — 外枠・内枠は市場の見込みを越えるか", "",
         f"中央 {jp[0]}〜{jp[1]}・地方 {nap[0]}〜{nap[1]}。記述で、同じ窓で見た {n} 本の中の数字"
         f"(主 {m['n_main']}・副 {m['n_sub']})。", "",
         "- 内・中・外 = 馬番の出走馬の中の順位で 1/3 ずつ。量 = 3着内 − 市場の見込み(pt)。",
         "- 外 − 内 が正 = 外枠が市場の見込みより来る。[ ] は開催日で振った 95% 区間(2,000 回)。",
         "- 場 − 基準 = 同じ振りの中で 場の 外 − 内 から 基準の 外 − 内 を引いた物。基準は、場の全体 = 同じ地域の全場、"
         + ("中央の各場の芝/ダ・コース" if whole else "東京の芝/ダ・コース")
         + " = 中央全場の同じ芝ダ、地方のコース = 地方の全場。",
         "- 前半 / 後半 = 中央 2021-22 / 2023-24、地方 2023-10〜2025-02 / 2025-03〜2026-06 の点推定。"
         "残る = 区間が 0 をまたがず、前半・後半の点推定が同じ符号。",
         f"- 区間が 0 をまたげば「{NO_DIFF}」。またがない物には「{n} 本の中の 1 本」を添えた。"]
    if whole:
        z = zero_half(sc)["出す"]
        L.append(f"- 前半か後半が 0 レースの範囲は「残る」を判定せず「{REMAIN_NA}」と書いた。区間は全体で出した。"
                 f"当たる範囲 {len(z)} 本: " + ("、".join(z) if z else "なし") + "。")
    L += ["",
         "## 主の量 外 − 内", "",
         "| 範囲 | レース | 外 − 内 [95%] | 前半 / 後半 | 言葉 | 場 − 基準 [95%] | 前半 / 後半 | 言葉 |",
         "|---|---|---|---|---|---|---|---|"]
    for name, s in sc.items():
        if s["kind"] == "馬場" or not s["shown"]:
            continue
        g, d = s.get("gap_top3"), s.get("diff_top3")
        L.append(f"| {name} | {s['races']} | {f_iv(g)} | {f_half(g)} | {f_word(g, n)} | {f_iv(d)} | {f_half(d)} | "
                 f"{f_word(d, n)} |")
    L += ["", "## 内・中・外の内訳と勝ち", "",
          "3着内 − 見込み と 素の 3着内率 は点推定だけ。勝ち − 見込み は 外 − 内 の形で区間を出した。", "",
          "| 範囲 | 3着内 − 見込み 内 / 中 / 外 | 素の 3着内率 内 / 中 / 外 | 勝ち 外 − 内 [95%] | 言葉 | "
          "勝ち 場 − 基準 [95%] | 言葉 |",
          "|---|---|---|---|---|---|---|"]
    for name, s in sc.items():
        if s["kind"] == "馬場" or not s["shown"]:
            continue
        gw, dw = s.get("gap_win"), s.get("diff_win")
        L.append(f"| {name} | {f_trip(s, 'top3_minus_exp3', True)} | {f_trip(s, 'top3_rate', False)} | {f_iv(gw)} | "
                 f"{f_word(gw, n)} | {f_iv(dw)} | {f_word(dw, n)} |")
    L += ["", "## 良と稍重以上で分けた主", "", "場の全体だけ。馬場が分からないレースはどちらにも入れない。", "",
          "| 範囲 | レース | 外 − 内 [95%] | 前半 / 後半 | 言葉 | 場 − 基準 [95%] | 言葉 |", "|---|---|---|---|---|---|---|"]
    for name, s in sc.items():
        if s["kind"] != "馬場":
            continue
        if not s["shown"]:
            L.append(f"| {name} | {s['races']} | 件数が少ない | | | | |")
            continue
        g, d = s.get("gap_top3"), s.get("diff_top3")
        L.append(f"| {name} | {s['races']} | {f_iv(g)} | {f_half(g)} | {f_word(g, n)} | {f_iv(d)} | {f_word(d, n)} |")
    L += ["", "## 数だけ", "", f"{MIN_RACES} レース未満のコースと、対象の外の物。", ""]
    small = [f"- {name}: {s['races']} レース" for name, s in sc.items() if not s["shown"] and s["kind"] != "馬場"]
    for region in m["regions"]:
        small += [f"- {k}: {v} レース" for k, v in m.get(region, {}).get("count_only", {}).items()]
    L += small or ["- なし"]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) -------------------------------------------------------------------
def fake_world(plant: float, seed: int, venues: tuple[str, ...] = ("東京", "中山", "阪神"),
               late: tuple[str, ...] = ()) -> tuple[list, dict, dict]:
    """作り物の中央の場(既定は 東京・中山・阪神の 3 場)。東京の外枠だけ 3着内の確率に plant を足す(見込みはそのまま)。

    各場 100 開催日 × 8 レース(芝 1600・2000、ダ 1400・1600 が各 200)+ 10 日に 1 回の 芝 3400m(10 レース、数だけ)。
    毎レース 1 頭を取消にして、馬番が飛んでも出走馬の中の順位で群を決めるかを通す。勝ちは 3着内の馬の中から 1/3 で。
    late の場は開催日を 2023-04-01 から(6 日おき)にする = 京都の再開の形で、中央の前半が 0 レース(全場版の selftest)。
    既定の引数なら乱数の順は前と同じ(日付の付け方だけが引数で変わる)。
    """
    rng = np.random.default_rng(seed)
    code = {v: k for k, v in cf.JRA_NAME.items()}
    conds = ["良"] * 7 + ["稍重", "重", "不良", None]
    races, base, tc = [], {}, {}
    day0, late0 = _date(2021, 1, 2).toordinal(), _date(2023, 4, 1).toordinal()
    for vi, v in enumerate(venues):
        for di in range(100):
            d = _date.fromordinal((late0 + di * 6 + vi) if v in late else (day0 + di * 14 + vi)).isoformat()
            for k in range(9):
                if k == 8 and di % 10:
                    continue
                surf = "芝" if (k < 4 or k == 8) else "ダート"
                dist = 3400 if k == 8 else ((1600, 2000)[k % 2] if k < 4 else (1400, 1600)[k % 2])
                rid = f"{d.replace('-', '')}{code[v]}{k:02d}"
                n = int(rng.integers(8, 17))
                nums = list(range(1, n + 2))
                nums.pop(int(rng.integers(0, n + 1)))
                g = gate_groups(nums)
                runners = []
                for num in nums:
                    e3, ew = 3.0 / n, 1.0 / n
                    p3 = min(e3 + (plant if v == "東京" and g[num] == 2 else 0.0), 0.999)
                    t3 = bool(rng.random() < p3)
                    w = t3 and bool(rng.random() < 1.0 / 3.0)
                    runners.append(ha.Runner(horse_id=f"h{rid}{num:02d}", number=num, finish=1 if w else (2 if t3 else 5),
                                             time=None, f3=None, corner=None, odds=float(n), exp3=e3, expw=ew))
                cond = conds[int(rng.integers(len(conds)))]
                races.append(ha.RaceRec(rid, d, code[v], surf, dist, cond, runners))
                base[rid] = {"venue": v, "date": d, "surface": surf, "distance": dist, "level": "作り物", "n": n,
                             "numbers": sorted(nums)}
                tc[rid] = cond
    return races, base, tc


def _direct(rows: list[Row], pred, q: str, weight=None) -> float:
    """1 頭ずつ足す(Venue・セルの印・振りの行列を通さない)外 − 内 の (実際 − 見込み)。"""
    num, den = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for r in rows:
        if pred(r):
            w = 1.0 if weight is None else weight(r)
            a, e = (r.top3, r.exp3) if q == "top3" else (r.win, r.expw)
            num[r.group] += w * (a - e)
            den[r.group] += w
    return num[2] / den[2] - num[0] / den[0]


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

    # 1. 群の割り当て(counts と run で同じ関数)
    g8, g9 = gate_groups(list(range(1, 9))), gate_groups(list(range(1, 10)))
    check([g8[i] for i in range(1, 9)] == [0, 0, 1, 1, 1, 2, 2, 2], "8 頭: 内 = 1・2 番、外 = 6〜8 番")
    check([g9[i] for i in range(1, 10)] == [0, 0, 0, 1, 1, 1, 2, 2, 2], "9 頭: 内 = 1〜3 番、外 = 7〜9 番")
    gs = gate_groups([9, 1, 2, 3, 5, 6, 7, 8])
    check((gs[2], gs[3], gs[6], gs[7]) == (0, 1, 1, 2), "4 番が取消: 出走馬の中の順位で 3 番 = 中、7 番 = 外")
    check(stops(lambda: gate_groups([1, 2, 2, 3, 4])), "馬番が重複していたら止まる")
    # 2. 中央の守り
    check(jra_block_reason(True, datetime(2026, 11, 16, 23, 0)) is not None, "lock があれば中央は止まる")
    check(jra_block_reason(False, datetime(2026, 11, 9, 21, 0)) is not None, "keiba_jv.db が 11/16 21:00 より前なら止まる")
    check(jra_block_reason(False, datetime(2026, 11, 16, 21, 30)) is None, "lock が無く 21:00 より後なら読む")
    check(cond_class("稍重") == "稍重以上" and cond_class("不良") == "稍重以上" and cond_class(None) == "不明", "馬場の組")

    tokyo = lambda r: r.venue == "東京"  # noqa: E731
    every = lambda r: True  # noqa: E731
    t_turf = lambda r: r.venue == "東京" and r.surface == "芝"  # noqa: E731
    all_turf = lambda r: r.surface == "芝"  # noqa: E731
    t_1600 = lambda r: r.venue == "東京" and r.surface == "芝" and r.distance == 1600  # noqa: E731
    t_good = lambda r: r.venue == "東京" and r.cond == "良"  # noqa: E731
    pairs = {"中央 東京 全体": (tokyo, every), "中央 東京 芝": (t_turf, all_turf), "中央 東京 芝 1600m": (t_1600, all_turf),
             "中央 東京 全体 良": (t_good, None), "中央 全場": (every, None)}
    hs = HALF_START["jra"]
    md_planted = ""
    for plant in (0.05, 0.0):
        tag = f"植えた +{plant * 100:.0f}pt" if plant else "植えない"
        races, base, tc = fake_world(plant, seed=7 if plant else 8)
        part, scopes = count_core("jra", base, Counter(), tc, {"fake": True}, {})
        stored = _norm(part)
        check(not stops(lambda: check_counts("jra", part, stored)), f"[{tag}] counts と同じなら通る")
        bad = _norm(part)
        bad["scopes"]["中央 東京 全体"]["horses"]["外"] += 1
        check(stops(lambda: check_counts("jra", part, bad)), f"[{tag}] counts と外の頭数が 1 違えば止まる")
        check(part["scopes"]["中央 東京 芝 3400m"]["shown"] is False and part["scopes"]["中央 東京 芝 1600m"]["shown"],
              f"[{tag}] 100 レース未満のコースは数だけ・200 レースは出す")
        out = run_core("jra", races, base, part, scopes)
        rows, _ = make_rows(races, base)
        sc = out["scopes"]
        check(out["n"] == part["n_planned"]["n"] == n_intervals(sc), f"[{tag}] 出した区間の数 = counts の n = {out['n']}")
        check("gap_top3" not in sc["中央 東京 芝 3400m"], f"[{tag}] 数だけのコースに区間を出さない")
        # 1 頭ずつ足した値と一致(全体・前半・後半・場 − 基準・勝ち)
        for name, (pv, pb) in pairs.items():
            for q in (("top3", "win") if sc[name]["kind"] != "馬場" else ("top3",)):
                x = sc[name][f"gap_{q}"]
                dv = _direct(rows, pv, q)
                h0 = _direct(rows, lambda r, p=pv: p(r) and r.date < hs, q)
                h1 = _direct(rows, lambda r, p=pv: p(r) and r.date >= hs, q)
                ok = abs(x["est"] - dv * 100) < 0.006 and abs(x["half"][0] - h0 * 100) < 0.006 and abs(x["half"][1] - h1 * 100) < 0.006
                check(ok, f"[{tag}] {name} {q}: 外 − 内 {x['est']:+.2f}・前半 {x['half'][0]:+.2f}・後半 {x['half'][1]:+.2f} が 1 頭ずつの足し算と一致")
                if pb is not None:
                    y = sc[name][f"diff_{q}"]
                    check(abs(y["est"] - (dv - _direct(rows, pb, q)) * 100) < 0.006, f"[{tag}] {name} {q}: 場 − 基準 {y['est']:+.2f} が一致")
        # 振りの 1 回目と最後の回: 同じ seed の重みで 1 頭ずつ足した値と、場・基準・場 − 基準が一致
        tot, acc, seeds = analyze("jra", rows, scopes)
        for b in (0, N_BOOT - 1):
            wmap = {}
            for v, sd in seeds.items():
                dates = sorted({r.date for r in rows if r.venue == v})
                W = np.random.default_rng(sd).multinomial(len(dates), np.full(len(dates), 1.0 / len(dates)), size=N_BOOT)[b]
                wmap.update({(v, d): float(w) for d, w in zip(dates, W)})
            wf = lambda r: wmap[(r.venue, r.date)]  # noqa: E731
            for name, (pv, pb) in pairs.items():
                dv = _direct(rows, pv, "top3", wf)
                ok = abs(gap(acc[name][b], "top3") - dv) < 1e-9
                if pb is not None:
                    bname = scopes[[s.name for s in scopes].index(name)].base
                    ok = ok and abs((gap(acc[name][b], "top3") - gap(acc[bname][b], "top3")) - (dv - _direct(rows, pb, "top3", wf))) < 1e-9
                check(ok, f"[{tag}] 振りの {b + 1} 回目: {name} の 外 − 内 と 場 − 基準 が同じ重みの足し算と一致")
        # 区間の中に点推定
        ivs = [(name, k, x) for name, s in sc.items() for k, x in s.items() if k.startswith(("gap_", "diff_"))]
        check(all(x["lo"] <= x["est"] <= x["hi"] for _, _, x in ivs), f"[{tag}] すべての区間が点推定を含む({len(ivs)} 本)")
        res = {"meta": {"periods": PERIOD, "n_tried": out["n"], "n_main": part["n_planned"]["主"],
                        "n_sub": part["n_planned"]["副"], "regions": ["jra"], "jra": {"count_only": {"作り物の数だけ": 0}}},
               "scopes": sc}
        text = json.dumps(res, ensure_ascii=False, indent=1, default=_jd)
        check(json.loads(text)["scopes"]["中央 東京 全体"]["races"] == part["scopes"]["中央 東京 全体"]["races"],
              f"[{tag}] json にできる")
        md = report(res)
        check("有意" not in md and "確認" not in md.replace(NO_DIFF, ""), f"[{tag}] md に「有意」が無く、「確認」は「{NO_DIFF}」の中だけ")
        t = sc["中央 東京 全体"]["gap_top3"]
        print(f"     [{tag}] 東京 全体 外 − 内 {f_iv(t)} 前半/後半 {f_half(t)} {f_word(t, out['n'])}"
              f" / 場 − 基準 {f_iv(sc['中央 東京 全体']['diff_top3'])} / 全場 {f_iv(sc['中央 全場']['gap_top3'])}")
        if plant:
            check(t["est"] > 2 and t["lo"] > 0 and t["word"] == WORDS["gap_top3"][0] and t["remain"],
                  f"[{tag}] 東京の外枠に植えた分が正の向きで出て、残る")
            check(sc["中央 東京 全体"]["diff_top3"]["est"] > 0, f"[{tag}] 場 − 基準 も正")
            md_planted = md
            # 食い違いで止まる(出走馬を 1 頭抜く・load_races に無いレース)
            r0 = races[0]
            races2 = [dataclasses.replace(r0, runners=r0.runners[:-1])] + races[1:]
            check(stops(lambda: run_core("jra", races2, base, part, scopes)), f"[{tag}] 出走馬が base と 1 頭違えば止まる")
            check(stops(lambda: run_core("jra", races[1:], base, part, scopes)), f"[{tag}] base のレースが load_races に無ければ止まる")
        else:
            cover = [x["lo"] <= 0 <= x["hi"] for name, k, x in ivs]
            share = sum(cover) / len(cover)
            # 当たり外れなので落とさない(緩く見る)。8 割を切ったら印だけ出す
            print(f"     [{tag}] 0 を含む区間 {sum(cover)}/{len(cover)}" + ("" if share >= 0.8 else "  注意: 8 割を切った"))
    # 3. 全場版(設計書 6 章): 中央 10 場・京都は 2023-04 からだけ(前半 0 レース)。同じ作り物を既定と all に通す
    tag = "全場"
    races, base, tc = fake_world(0.05, seed=9, venues=VENUES["jra"], late=("京都",))
    p4, s4 = count_core("jra", base, Counter(), tc, {"fake": True}, {})
    pa, sa = count_core("jra", base, Counter(), tc, {"fake": True}, {}, scope="all")
    by_name = {s.name: s for s in sa}
    check(all(f"中央 {v} {k}" in by_name for v in VENUES["jra"] for k in ("全体", "全体 良", "全体 稍重以上", "芝", "ダート"))
          and sum(1 for s in sa if s.kind == "場") == 10, f"[{tag}] 10 場とも 全体・良 / 稍重以上・芝 / ダ の範囲がある")
    check(all(by_name.get(s.name) == s for s in s4), f"[{tag}] 既定の範囲 {len(s4)} 本は全場版にも同じ定義である")
    kyo = pa["scopes"]["中央 京都 全体"]
    check(kyo["half_races"][0] == 0 and kyo["half_races"][1] >= MIN_RACES and kyo["shown"]
          and pa["scopes"]["中央 京都 芝 1600m"]["shown"], f"[{tag}] 京都は前半 0 レースで、全体とコースは区間を出す範囲")
    o4 = run_core("jra", races, base, p4, s4)
    oa = run_core("jra", races, base, pa, sa)  # 前半 0 の範囲があっても落ちない
    check(oa["n"] == pa["n_planned"]["n"] == n_intervals(oa["scopes"]) and oa["n"] > o4["n"],
          f"[{tag}] 出した区間の数 = counts の n = {oa['n']}(既定は {o4['n']})")
    ivs = [(name, s["half_races"], x) for name, s in oa["scopes"].items() for k, x in s.items() if k.startswith(("gap_", "diff_"))]
    check(all((x["remain"] is None) == (0 in hr) for _, hr, x in ivs), f"[{tag}] remain が null ⇔ 前半か後半が 0 レース({len(ivs)} 本)")
    zero = [(name, x) for name, hr, x in ivs if 0 in hr]
    check(bool(zero) and all(None not in (x["est"], x["lo"], x["hi"]) and x["half"][0] is None and x["half"][1] is not None
                             and x["word"] != "計算できない" for _, x in zero),
          f"[{tag}] 前半 0 の区間 {len(zero)} 本(京都の {len({nm for nm, _ in zero})} 範囲): 区間と言葉は全体で出し、前半は null")
    check(all(_norm(o4["scopes"][k]) == _norm(oa["scopes"][k]) for k in o4["scopes"]),
          f"[{tag}] 既定の範囲 {len(o4['scopes'])} 本(東京・基準)の値は全場版でも同じ(区間・前半 / 後半・言葉・内中外)")
    check(paths("four") == (OUT, REPORT, COUNTS) and all(p.parent == ALL_DIR for p in paths("all")),
          f"[{tag}] 出力の場所: 既定は今の場所、all は all/ の下")
    res_a = {"meta": {"periods": PERIOD, "n_tried": oa["n"], "n_main": pa["n_planned"]["主"], "n_sub": pa["n_planned"]["副"],
                      "regions": ["jra"], "scope": "all", "jra": {"count_only": {}}}, "scopes": oa["scopes"]}
    text_a = json.dumps(res_a, ensure_ascii=False, indent=1, default=_jd)
    check(json.loads(text_a)["scopes"]["中央 京都 全体"]["gap_top3"]["remain"] is None, f"[{tag}] json では remain が null")
    md_a = report(res_a)
    check(REMAIN_NA in md_a and "全場版" in md_a and "有意" not in md_a and "確認" not in md_a.replace(NO_DIFF, ""),
          f"[{tag}] md に「{REMAIN_NA}」があり、「有意」が無く、「確認」は「{NO_DIFF}」の中だけ")
    print(f"     [{tag}] md の京都の全体の行:")
    for line in md_a.splitlines():
        if line.startswith("| 中央 京都 全体 |"):
            print("     " + line)
    print("")
    print("---- md の見本(植えた方)----")
    print(md_planted)
    if fails:
        raise SystemExit(f"selftest NG {len(fails)} 件")
    print("selftest OK")


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")  # cp932 で出せない文字(− 〜 など)で落ちないように
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="phase299 枠(外枠・内枠は市場の見込みを越えるか)")
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    ap.add_argument("--scope", choices=SCOPE_SETS, default="four",
                    help="four = 今の 4 場(既定)、all = 全場版(設計書 6 章。出力は all/ の下)")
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
