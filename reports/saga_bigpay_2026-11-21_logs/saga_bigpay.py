"""佐賀の「大事故」(3連単の大きな払戻)は他の地方の場より多いか・どんなレースで出るか・日に固まるか(2026-11-21、記述・α なし・1 回だけ)。

きっかけ: ユーザー 2026-11-21「佐賀って馬鹿みたいに荒れる日がある」→「大事故が起こって 100 万円とか 50 万円みたいなのを見るなーってイメージ」
→ 数え方の案に「1」(今夜 23:00 に 1 回だけの Windows のタスクで回す)。
佐賀はユーザーの印象で選んだ場で、場のカルテ(phase299 全場版)の佐賀の行(人気の信頼度・枠・位置・タフさ)を読んだ後の問い。
同じ窓の読み直しで、確認ではない。表示・札・予想・自動購入は変えない。

結果を読む前に固定した物(この説明文を書いてコミットし、台帳 6 章に開始の行を書いてから --run を 1 回):
- 窓: 地方 2023-10-01〜2026-06-30(db_window_nar.load_window_nar。取り置き 2026-07〜09・前向きの記録 2026-10〜 は読まない)。
- レース: 窓の中の 14 場(class_front.NAR_NAME: 門別〜佐賀)の全部のレース(新馬・盛岡の芝も入れる)。帯広とその他の場は数だけ。
  3連単の払戻の行(bet_type = '3連単'、payout_yen > 0)の無いレースは分母から外し、場ごとの数を出す。
  同着などで 3連単の払戻が 2 行以上あるレースは、一番大きい払戻で 1 回だけ数える(数を出す)。
  頭数 = 単勝オッズのある馬の数(取消・除外を除く)。1番人気 = 確定の単勝オッズの一番小さい馬(同じオッズは馬番の小さい方)。
- 量: 3連単の払戻(100 円あたり)が 10 万円以上・50 万円以上・100 万円以上(以上 = ≥)のレース。
  率 = 1,000 レースあたりの本数。日 = その線以上が 1 本でも出た開催日(場 × 日)の割合。
- 区間: 開催日のブロックのブートストラップ 95%(2,000 回、場ごとに日を引き直す、場の順は NAR_NAME、seed 20261121)。
  100 万円以上は本数と点推定だけ(区間を出さない)。
- A 場ごと: 14 場と「他の 13 場」(まとめ)の 10 万・50 万の率と日に区間、100 万は点推定。佐賀 − 他の 13 場 の差に区間と言葉。
- B 頭数: 帯 = 8 頭以下・9〜10 頭・11〜12 頭・13 頭以上。佐賀が 200 レース以上の帯だけ、佐賀・他の 13 場・差(10 万・50 万に区間、100 万は点推定)。
  そろえた差 = 佐賀 − (他の 13 場の帯ごとの率を、佐賀の帯の割合(出す帯の中、元の標本で固定)で重み付けした物)。
  13 場それぞれを佐賀の帯の割合にそろえた率は点推定だけ(佐賀の帯のどれかに 30 レース未満の場は「そろえられない」)。
- C 組み合わせの人気の順位(payouts.popularity_rank): 佐賀のレースが一番多い頭数の帯の中だけ。佐賀・他の 13 場とも、
  3連単の行の順位が全部埋まったレースが 9 割以上のときだけ出す(使うのも埋まったレースだけ)。
  順位の帯 = 1〜99・100〜299・300〜999・1000 以上(一番大きい払戻の行の順位)。帯ごとの割合(来やすさ)と払戻の中央値(同じ順位での払いの大きさ)。
  佐賀・他の 13 場・差(割合)と比(中央値、佐賀 ÷ 他)。中央値 = 重みの累積が半分に届いた所の払戻。
- D 佐賀の中: 発走前に分かる 7 つの分け方。1番人気の単勝(確定)1.0〜1.4・1.5〜1.9・2.0〜2.9・3.0 以上・不明/頭数の帯/
  クラス(class_front.nar_level。C・B・A・重賞・OP・2・3歳・混合・その他・読めない)/馬場 良・稍重・重・不良・不明/
  天候 晴・曇・雨(雨の字を含む)・その他/季節 1〜3・4〜6・7〜9・10〜12 月/何 R 目 1〜4・5〜8・9 以降・不明。
  群ごとに 10 万・50 万・100 万の本数と率(点推定)、10 万の「群 − 同じ分け方の残り」に区間と言葉。
  群か残りが 200 レース未満なら「数が足りない」(区間を出さない)。他の 13 場の同じ群の 10 万の率を点推定で並べる(言葉は付けない)。
- E 日に固まるか(佐賀): 10 万・50 万が 2 本以上出た開催日の数を、頭数の帯 × 1番人気の単勝の帯の層の中で印をレースの間で
  入れ替えた世界(2,000 回、seed 20261122)の平均・95% の幅と並べる。1 日の本数 0・1・2・3 以上の日数も並べる。
- F 大事故のレースの形(佐賀、点推定だけ): 全部・10 万以上・50 万以上で、1番人気が 3着内に入らなかった割合と、1〜3 着の単勝の人気の中央値。
- 前半 / 後半(点推定): 2023-10〜2025-02 / 2025-03〜2026-06。A の差・B のそろえた差に添える。
  「残る」= 区間が 0 をまたがず、前半・後半の点推定が区間の側と同じ符号。
- 言葉: 差の区間が 0(比は 1)をまたげば「差を確認できない」。またがない物は向きの言葉と「n 本の中の 1 本」(n = 計画の区間の数)。
  E は実際が入れ替えの幅の外なら向きの言葉。「確認」「有意」と書かない。
- 試した本数 n = 出す区間の数(A の場ごとの率と日の区間・C の割合と中央値の区間も数え、E の入れ替えの幅 2 つも数える)。
  払戻の額を読む前に、件数から n を決めて counts.json に書く。出せなかった計画の区間(0 レースの中央値など)も n に入る。
  run の終わりに数えた区間の数と合わなければ止まる。
- selftest(作り物の DB、本物の窓の読み込みと同じ道): 境目 4 つ = 10 万円ちょうどは数える・99,999 円は数えない・
  3連単の行の無いレースは分母から外す・同着は 1 回(一番大きい払戻)。単勝の行・帯広・窓の外の日は数えない。

守り: result.json があれば止まる。台帳(reports/oos_ledger.md)にこの道具の sha256 の先頭 12 文字が無ければ止まる(開始の行を先に)。
22:30〜翌 6:00 の外なら始めない(昼は地方の取得が DB に書くため)。
DB の書き手が動いている間は始めない(keiba_nar.db-journal と空きメモリ 3 GB を 60 秒おきに 60 回まで見る)。
json と md を両方作り終えてから書く。

使い方:
  pythonw reports/saga_bigpay_2026-11-21_logs/saga_bigpay.py --run       1 回だけ(タスク keiba-saga-bigpay-once、11/21 23:00)
  uv run python reports/saga_bigpay_2026-11-21_logs/saga_bigpay.py selftest   作り物の DB で同じ道を通す(ファイルを書かない)
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
from db_window import TABLES, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402

OUT_JSON, OUT_MD, COUNTS = HERE / "result.json", HERE / "result.md", HERE / "counts.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LOG = ROOT / "logs" / "saga_bigpay.log"
START, END, HALF_START = "2023-10-01", "2026-06-30", "2025-03-01"
SAGA, OTHERS = "佐賀", "他の13場"
VENUES = tuple(cf.NAR_NAME.values())  # 門別〜佐賀の 14 場(表の並びもこの順)
TH = (100_000, 500_000, 1_000_000)
TH_CI = (100_000, 500_000)  # 区間を付ける線(100 万は本数と点推定だけ)
TL = {100_000: "10万", 500_000: "50万", 1_000_000: "100万"}
BANDS = ("8頭以下", "9〜10頭", "11〜12頭", "13頭以上")
FAV = ("1.0〜1.4倍", "1.5〜1.9倍", "2.0〜2.9倍", "3.0倍以上", "不明")
CLASSES = ("C", "B", "A", "重賞・OP", "2・3歳", "混合", "その他", "読めない")
GOING = ("良", "稍重", "重", "不良", "不明")
WEATHER = ("晴", "曇", "雨", "その他")
SEASON = ("1〜3月", "4〜6月", "7〜9月", "10〜12月")
RNO = ("1〜4R", "5〜8R", "9R以降", "不明")
SPLITS = {"1番人気の単勝": FAV, "頭数": BANDS, "クラス": CLASSES, "馬場": GOING, "天候": WEATHER, "季節": SEASON, "何R目": RNO}
RANKS = ("1〜99番人気", "100〜299番人気", "300〜999番人気", "1000番人気以下")
MIN_BAND, MIN_STD, MIN_CAT, FILL_MIN = 200, 30, 200, 0.9
N_BOOT, N_PERM, SEED, SEED_PERM = 2000, 2000, 20261121, 20261122
WAIT_SEC, WAIT_MAX, MIN_FREE_GB = 60, 60, 3.0
NO_DIFF = "差を確認できない"


# ---- 分け方(着順・払戻の額を使わない) --------------------------------------------------------
def to_int(x) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def band_of(n: int) -> int:
    return 0 if n <= 8 else 1 if n <= 10 else 2 if n <= 12 else 3


def fav_of(odds: float | None) -> int:
    if odds is None:
        return 4
    return 0 if odds < 1.5 else 1 if odds < 2.0 else 2 if odds < 3.0 else 3


def class_of(conditions: str | None) -> int:
    lev = cf.nar_level(conditions)[1]
    return CLASSES.index(lev) if lev in CLASSES else CLASSES.index("読めない")


def going_of(s: str | None) -> int:
    s = (s or "").strip()
    return GOING.index(s) if s in GOING[:4] else 4


def weather_of(s: str | None) -> int:
    s = (s or "").strip()
    if s.startswith("晴"):
        return 0
    if s.startswith("曇"):
        return 1
    return 2 if "雨" in s else 3


def season_of(d: str) -> int:
    return (int(d[5:7]) - 1) // 3


def rno_of(n: int | None) -> int:
    if n is None:
        return 3
    return 0 if n <= 4 else 1 if n <= 8 else 2


def rank_of(r: int) -> int:
    return 0 if r < 100 else 1 if r < 300 else 2 if r < 1000 else 3


# ---- 読み込み(DB は load_window_nar の写しだけ) -------------------------------------------------
def load_meta(conn: sqlite3.Connection) -> tuple[list[dict], dict]:
    """着順・払戻の額を読まずにレースを決める(場・日・R・頭数・1番人気のオッズ・分け方、3連単の行の数と順位の埋まり)。"""
    meta, other, mismatch = {}, Counter(), 0
    for rid, d, tc, rno, weather, going, conds in conn.execute(
            "SELECT race_id, date, track_code, race_number, weather, track_condition, conditions FROM races"):
        v = cf.NAR_NAME.get(str(tc))
        if v is None:
            other[str(tc)] += 1
            continue
        place = cf.nar_level(conds)[0]
        if place is not None and place != v:
            mismatch += 1
        meta[rid] = {"venue": v, "date": d, "rno": to_int(rno), "weather": weather, "going": going, "conds": conds}
    odds = defaultdict(list)
    for rid, num, o in conn.execute("SELECT race_id, horse_number, win_odds FROM entries"):
        n = to_int(num)
        if rid in meta and n is not None and o is not None and float(o) > 0:
            odds[rid].append((float(o), n))
    tri: dict[str, list[int]] = {}
    for rid, rk in conn.execute("SELECT race_id, popularity_rank FROM payouts WHERE bet_type = '3連単' AND payout_yen > 0"):
        if rid in meta:
            t = tri.setdefault(rid, [0, 0])
            t[0] += 1
            r = to_int(rk)
            t[1] += 1 if (r is not None and r > 0) else 0
    races, no_tri = [], Counter()
    for rid in sorted(meta, key=lambda x: (meta[x]["date"], meta[x]["venue"], meta[x]["rno"] or 0, x)):
        m = meta[rid]
        if rid not in tri:
            no_tri[m["venue"]] += 1
            continue
        rs = odds.get(rid, [])
        fav = min(rs)[0] if rs else None
        cats = {"1番人気の単勝": fav_of(fav), "頭数": band_of(len(rs)), "クラス": class_of(m["conds"]), "馬場": going_of(m["going"]),
                "天候": weather_of(m["weather"]), "季節": season_of(m["date"]), "何R目": rno_of(m["rno"])}
        races.append({"race_id": rid, "venue": m["venue"], "date": m["date"], "half": int(m["date"] >= HALF_START),
                      "n_run": len(rs), "band": cats["頭数"], "cats": cats, "tri_rows": tri[rid][0],
                      "rank_filled": tri[rid][1] == tri[rid][0]})
    info = {"other_tracks": dict(sorted(other.items())), "no_tri": {v: no_tri.get(v, 0) for v in VENUES},
            "place_mismatch": mismatch, "no_odds_races": sum(1 for r in races if r["n_run"] == 0)}
    return races, info


def load_amounts(conn: sqlite3.Connection, races: list[dict]) -> None:
    """払戻の額(一番大きい 3連単の行と、その行の順位)と、着順・単勝の人気(F)を足す。"""
    idx = {r["race_id"]: r for r in races}
    for rid, yen, rk in conn.execute("SELECT race_id, payout_yen, popularity_rank FROM payouts "
                                     "WHERE bet_type = '3連単' AND payout_yen > 0"):
        r = idx.get(rid)
        if r is None:
            continue
        y, k = int(yen), to_int(rk)
        if "pay" not in r or y > r["pay"]:
            r["pay"], r["rank"] = y, (k if k is not None and k > 0 else None)
    ent = defaultdict(list)
    for rid, num, fin, o in conn.execute("SELECT race_id, horse_number, finish_position, win_odds FROM entries"):
        n = to_int(num)
        if rid in idx and n is not None and o is not None and float(o) > 0:
            ent[rid].append((float(o), n, to_int(fin)))
    for rid, r in idx.items():
        rs = sorted(ent.get(rid, []), key=lambda x: (x[0], x[1]))
        pop = {n: i + 1 for i, (_, n, _) in enumerate(rs)}
        fins = sorted((f, n) for _, n, f in rs if f is not None and f > 0)
        r["top3_pop"] = [pop[n] for _, n in fins[:3]]
        r["fav_top3"] = bool(rs) and rs[0][2] is not None and 1 <= rs[0][2] <= 3
    if any("pay" not in r for r in races):
        raise SystemExit("3連単の行があるのに払戻の額が読めないレースがある")


# ---- 件数と計画の区間の数(払戻の額を読む前) -----------------------------------------------------
def make_counts(races: list[dict], info: dict, window: dict, min_band: int, min_cat: int, min_std: int) -> dict:
    bv = by_venue(races)
    venues = {}
    for v in VENUES:
        rs = bv.get(v, [])
        days = {r["date"] for r in rs}
        venues[v] = {"races": len(rs), "days": len(days), "no_tri": info["no_tri"].get(v, 0),
                     "deadheat": sum(1 for r in rs if r["tri_rows"] > 1),
                     "bands": [sum(1 for r in rs if r["band"] == b) for b in range(len(BANDS))],
                     "half_races": [sum(1 for r in rs if r["half"] == h) for h in (0, 1)]}
    with_races = [v for v in VENUES if venues[v]["races"]]
    saga_ok = SAGA in with_races
    others_ok = any(v != SAGA for v in with_races)
    saga = bv.get(SAGA, [])
    others = [r for r in races if r["venue"] != SAGA]
    sb = venues[SAGA]["bands"]
    shown = [b for b in range(len(BANDS)) if sb[b] >= min_band] if (saga_ok and others_ok) else []
    tot = sum(sb[b] for b in shown)
    weights = [sb[b] / tot for b in shown] if tot else []
    std_ok = {v: bool(shown) and all(venues[v]["bands"][b] >= min_std for b in shown) for v in VENUES if v != SAGA}
    c = {"on": False, "band": None, "band_index": None, "fill": {}}
    if saga_ok and others_ok:
        bstar = max(range(len(BANDS)), key=lambda b: (sb[b], -b))
        c.update(band=BANDS[bstar], band_index=bstar)
        for g, rs in ((SAGA, saga), (OTHERS, others)):
            x = [r for r in rs if r["band"] == bstar]
            c["fill"][g] = round(sum(r["rank_filled"] for r in x) / len(x), 4) if x else None
        c["on"] = all(f is not None and f >= FILL_MIN for f in c["fill"].values())
    d, n_d = {}, 0
    for s, labels in SPLITS.items():
        d[s] = []
        for ci_, lab in enumerate(labels):
            nc = sum(1 for r in saga if r["cats"][s] == ci_)
            ok = saga_ok and nc >= min_cat and len(saga) - nc >= min_cat
            n_d += ok
            d[s].append({"label": lab, "saga_races": nc, "others_races": sum(1 for r in others if r["cats"][s] == ci_),
                         "interval": ok})
    plan = {"A": 4 * len(with_races) + (4 if others_ok else 0) + (4 if saga_ok and others_ok else 0),
            "B": 6 * len(shown) + (2 if shown else 0), "C": 24 if c["on"] else 0, "D": n_d, "E": 2 if saga_ok else 0}
    plan["all"] = sum(plan.values())
    return {"window": window, "info": info, "venues": venues, "races": len(races),
            "B": {"shown": shown, "weights": weights, "std_ok": std_ok, "min_band": min_band, "min_std": min_std},
            "C": c, "D": d, "min_cat": min_cat, "n_planned": plan}


# ---- 引き直し --------------------------------------------------------------------------------
class Tally:
    """出した区間(と、出せなかった計画の区間)の数。"""

    def __init__(self) -> None:
        self.k = 0

    def add(self, c):
        self.k += 1
        return c


class Boot:
    """開催日(場 × 日)のブロックの引き直し。場ごとに日を引き直す(場の並びは VENUES、seed 固定)。"""

    def __init__(self, races: list[dict], n_boot: int, seed: int) -> None:
        rng = np.random.default_rng(seed)
        self.n_boot = n_boot
        self.venues = [v for v in VENUES if any(r["venue"] == v for r in races)]
        self.days, self.W, self.offset = {}, {}, {}
        acc = 0
        for v in self.venues:
            ds = sorted({r["date"] for r in races if r["venue"] == v})
            self.days[v] = {d: i for i, d in enumerate(ds)}
            n = len(ds)
            idx = rng.integers(0, n, size=(n_boot, n))
            off = (np.arange(n_boot)[:, None] * n + idx).ravel()
            self.W[v] = np.bincount(off, minlength=n_boot * n).reshape(n_boot, n).astype(float)
            self.offset[v] = acc
            acc += n
        self.Wall = np.concatenate([self.W[v] for v in self.venues], axis=1) if self.venues else np.zeros((n_boot, 0))

    def vec(self, v: str, rs: list[dict], fn) -> np.ndarray:
        di = np.fromiter((self.days[v][r["date"]] for r in rs), dtype=np.int64, count=len(rs))
        vals = np.fromiter((fn(r) for r in rs), dtype=float, count=len(rs))
        return np.bincount(di, weights=vals, minlength=len(self.days[v]))

    def sums(self, v: str, rs: list[dict], fn) -> tuple[np.ndarray, float]:
        x = self.vec(v, rs, fn)
        return self.W[v] @ x, float(x.sum())

    def day_any(self, v: str, rs: list[dict], fn) -> tuple[np.ndarray, float]:
        x = (self.vec(v, rs, fn) > 0).astype(float)
        return self.W[v] @ x, float(x.sum())

    def ndays(self, v: str) -> tuple[np.ndarray, float]:
        return self.W[v].sum(axis=1), float(len(self.days[v]))

    def gidx(self, rs: list[dict]) -> np.ndarray:
        return np.fromiter((self.offset[r["venue"]] + self.days[r["venue"]][r["date"]] for r in rs), dtype=np.int64,
                           count=len(rs))


def by_venue(races: list[dict]) -> dict[str, list[dict]]:
    out = defaultdict(list)
    for r in races:
        out[r["venue"]].append(r)
    return out


def add_sums(parts: list[dict]) -> dict:
    return {k: (sum(p[k][0] for p in parts), sum(p[k][1] for p in parts)) for k in parts[0]}


def div(a, b, scale: float = 1.0):
    with np.errstate(divide="ignore", invalid="ignore"):
        return scale * np.asarray(a, dtype=float) / np.asarray(b, dtype=float)


def ci(a) -> list[float] | None:
    a = np.asarray(a, dtype=float)
    a = a[np.isfinite(a)]
    return [float(np.percentile(a, 2.5)), float(np.percentile(a, 97.5))] if a.size else None


def word_diff(c, n: int, pos: str, neg: str, zero: float = 0.0) -> str:
    if c is None:
        return "出せない"
    lo, hi = c
    if lo <= zero <= hi:
        return NO_DIFF
    return f"{pos if lo > zero else neg}・{n} 本の中の 1 本"


def remain(c, halves) -> bool | None:
    if c is None or c[0] <= 0 <= c[1]:
        return None if c is None else False
    s = 1 if c[0] > 0 else -1
    return all(h is not None and np.sign(h) == s for h in halves)


def fl(x) -> float | None:
    return None if x is None or not np.isfinite(x) else float(x)


# ---- A 場ごと ---------------------------------------------------------------------------------
def half_points(races: list[dict]) -> dict:
    """前半・後半の点推定(率・日の割合)。佐賀と他の 13 場。"""
    out = {}
    for h in (0, 1):
        out[h] = {}
        for g, rs in ((SAGA, [r for r in races if r["venue"] == SAGA and r["half"] == h]),
                      (OTHERS, [r for r in races if r["venue"] != SAGA and r["half"] == h])):
            if not rs:
                out[h][g] = None
                continue
            cell = {}
            for T in TH:
                dd: dict = {}
                for r in rs:
                    k = (r["venue"], r["date"])
                    dd[k] = dd.get(k, 0) or int(r["pay"] >= T)
                cell[TL[T]] = {"rate": 1000 * sum(r["pay"] >= T for r in rs) / len(rs), "day_pct": 100 * sum(dd.values()) / len(dd)}
            out[h][g] = cell
    return out


def sec_a(races: list[dict], boot: Boot, tally: Tally, n_all: int) -> dict:
    bv = by_venue(races)
    parts = {}
    for v in boot.venues:
        rs = bv[v]
        d = {"n": boot.sums(v, rs, lambda r: 1.0), "days": boot.ndays(v)}
        for T in TH:
            d[f"e{T}"] = boot.sums(v, rs, lambda r, T=T: float(r["pay"] >= T))
            d[f"a{T}"] = boot.day_any(v, rs, lambda r, T=T: float(r["pay"] >= T))
        parts[v] = d
    oth = [v for v in boot.venues if v != SAGA]
    groups = dict(parts)
    if oth:
        groups[OTHERS] = add_sums([parts[v] for v in oth])
    out = {"venues": {}, "diff": {}}
    for g, s in groups.items():
        row = {"races": int(s["n"][1]), "days": int(s["days"][1]), "races_per_day": s["n"][1] / s["days"][1]}
        for T in TH:
            cell = {"count": int(s[f"e{T}"][1]), "days_with": int(s[f"a{T}"][1]),
                    "rate": 1000 * s[f"e{T}"][1] / s["n"][1], "day_pct": 100 * s[f"a{T}"][1] / s["days"][1]}
            if T in TH_CI:
                cell["rate_ci"] = tally.add(ci(div(s[f"e{T}"][0], s["n"][0], 1000)))
                cell["day_ci"] = tally.add(ci(div(s[f"a{T}"][0], s["days"][0], 100)))
            row[TL[T]] = cell
        out["venues"][g] = row
    if SAGA in parts and oth:
        sg, ot = parts[SAGA], groups[OTHERS]
        hp = half_points(races)
        for T in TH_CI:
            for q, num, den, scale in (("rate", f"e{T}", "n", 1000), ("day_pct", f"a{T}", "days", 100)):
                b = div(sg[num][0], sg[den][0], scale) - div(ot[num][0], ot[den][0], scale)
                p = scale * sg[num][1] / sg[den][1] - scale * ot[num][1] / ot[den][1]
                c = tally.add(ci(b))
                hv = [(hp[h][SAGA][TL[T]][q] - hp[h][OTHERS][TL[T]][q]) if hp[h][SAGA] and hp[h][OTHERS] else None
                      for h in (0, 1)]
                out["diff"][f"{TL[T]}|{q}"] = {"diff": p, "ci": c, "halves": hv,
                                               "word": word_diff(c, n_all, "佐賀が多い", "佐賀が少ない"), "remain": remain(c, hv)}
    return out


# ---- B 頭数でそろえる --------------------------------------------------------------------------
def band_point(rs: list[dict], b: int, T: int) -> float | None:
    x = [r for r in rs if r["band"] == b]
    return 1000 * sum(r["pay"] >= T for r in x) / len(x) if x else None


def sec_b(races: list[dict], boot: Boot, tally: Tally, n_all: int, counts: dict) -> dict:
    cb = counts["B"]
    shown, w = cb["shown"], cb["weights"]
    if not shown:
        return {"rows": [], "std": {}, "venue_std": {}, "weights": {}}
    bv = by_venue(races)
    parts = {}
    for v in boot.venues:
        rs = bv[v]
        d = {}
        for b in range(len(BANDS)):
            d[f"n{b}"] = boot.sums(v, rs, lambda r, b=b: float(r["band"] == b))
            for T in TH:
                d[f"e{b}_{T}"] = boot.sums(v, rs, lambda r, b=b, T=T: float(r["band"] == b and r["pay"] >= T))
        parts[v] = d
    sg = parts[SAGA]
    ot = add_sums([parts[v] for v in boot.venues if v != SAGA])

    def rate(s: dict, b: int, T: int, i: int):
        return div(s[f"e{b}_{T}"][i], s[f"n{b}"][i], 1000)

    rows = []
    for b in shown:
        for T in TH:
            cell = {"band": BANDS[b], "line": TL[T], "saga_races": int(sg[f"n{b}"][1]), "others_races": int(ot[f"n{b}"][1]),
                    "saga_count": int(sg[f"e{b}_{T}"][1]), "others_count": int(ot[f"e{b}_{T}"][1]),
                    "saga": fl(rate(sg, b, T, 1)), "others": fl(rate(ot, b, T, 1))}
            cell["diff"] = None if cell["saga"] is None or cell["others"] is None else cell["saga"] - cell["others"]
            if T in TH_CI:
                sb, ob = rate(sg, b, T, 0), rate(ot, b, T, 0)
                cell["saga_ci"] = tally.add(ci(sb))
                cell["others_ci"] = tally.add(ci(ob))
                c = tally.add(ci(sb - ob))
                cell["diff_ci"] = c
                cell["word"] = word_diff(c, n_all, "佐賀が多い", "佐賀が少ない")
            rows.append(cell)
    saga_rs = [r for r in races if r["venue"] == SAGA]
    oth_rs = [r for r in races if r["venue"] != SAGA]
    std = {}
    for T in TH:
        sp = sum(w[k] * float(rate(sg, b, T, 1)) for k, b in enumerate(shown))
        op = sum(w[k] * float(rate(ot, b, T, 1)) for k, b in enumerate(shown))
        cell = {"saga": sp, "others_std": op, "diff": sp - op}
        if T in TH_CI:
            sb = sum(w[k] * rate(sg, b, T, 0) for k, b in enumerate(shown))
            ob = sum(w[k] * rate(ot, b, T, 0) for k, b in enumerate(shown))
            c = tally.add(ci(sb - ob))
            hv = []
            for h in (0, 1):
                xs = [band_point([r for r in saga_rs if r["half"] == h], b, T) for b in shown]
                xo = [band_point([r for r in oth_rs if r["half"] == h], b, T) for b in shown]
                hv.append(None if any(x is None for x in xs + xo) else sum(w[k] * (xs[k] - xo[k]) for k in range(len(shown))))
            cell.update({"ci": c, "halves": hv, "word": word_diff(c, n_all, "佐賀が多い", "佐賀が少ない"), "remain": remain(c, hv)})
        std[TL[T]] = cell
    vstd = {}
    for v in VENUES:
        if v == SAGA or v not in parts:
            continue
        vstd[v] = ({TL[T]: sum(w[k] * float(rate(parts[v], b, T, 1)) for k, b in enumerate(shown)) for T in TH}
                   if cb["std_ok"].get(v) else None)
    vstd[SAGA] = {TL[T]: std[TL[T]]["saga"] for T in TH}
    return {"rows": rows, "std": std, "venue_std": vstd, "weights": {BANDS[b]: w[k] for k, b in enumerate(shown)}}


# ---- C 組み合わせの人気の順位 -------------------------------------------------------------------
def wmed(pay_sorted: np.ndarray, w_sorted: np.ndarray) -> float:
    """重みの累積が半分に届いた所の払戻(pay_sorted は小さい順)。重みが無ければ nan。"""
    if pay_sorted.size == 0:
        return float("nan")
    cs = np.cumsum(w_sorted)
    if cs[-1] <= 0:
        return float("nan")
    return float(pay_sorted[np.searchsorted(cs, cs[-1] / 2.0)])


def sec_c(races: list[dict], boot: Boot, tally: Tally, n_all: int, counts: dict) -> dict:
    cc = counts["C"]
    if not cc["on"]:
        return {"on": False, "band": cc["band"], "fill": cc["fill"]}
    b = cc["band_index"]
    groups = {SAGA: [r for r in races if r["venue"] == SAGA and r["band"] == b and r["rank_filled"]],
              OTHERS: [r for r in races if r["venue"] != SAGA and r["band"] == b and r["rank_filled"]]}
    point, boots = {}, {}
    for g, rs in groups.items():
        if any(r["rank"] is None for r in rs):
            raise SystemExit("順位の埋まったレースに順位が無い")
        pay = np.array([r["pay"] for r in rs], dtype=float)
        order = np.argsort(pay, kind="stable")
        ps = pay[order]
        rk = np.array([rank_of(r["rank"]) for r in rs], dtype=np.int64)[order]
        gi = boot.gidx(rs)[order]
        masks = [rk == r for r in range(len(RANKS))]
        ones = np.ones(len(ps))
        tot = len(ps)
        point[g] = {"races": tot, "n": [int(m.sum()) for m in masks],
                    "share": [100 * float(m.sum()) / tot if tot else float("nan") for m in masks],
                    "med": [wmed(ps[m], ones[m]) for m in masks]}
        S = np.full((boot.n_boot, len(RANKS)), np.nan)
        M = np.full((boot.n_boot, len(RANKS)), np.nan)
        for i in range(boot.n_boot):
            wt = boot.Wall[i, gi]
            t = wt.sum()
            if t > 0:
                S[i] = 100 * np.bincount(rk, weights=wt, minlength=len(RANKS)) / t
            for r, m in enumerate(masks):
                M[i, r] = wmed(ps[m], wt[m])
        boots[g] = {"share": S, "med": M}
    rows = []
    for r in range(len(RANKS)):
        ps_, po = point[SAGA], point[OTHERS]
        ss, so = boots[SAGA]["share"][:, r], boots[OTHERS]["share"][:, r]
        cell = {"rank_band": RANKS[r], "saga_n": ps_["n"][r], "others_n": po["n"][r],
                "saga_share": fl(ps_["share"][r]), "saga_share_ci": tally.add(ci(ss)),
                "others_share": fl(po["share"][r]), "others_share_ci": tally.add(ci(so))}
        c = tally.add(ci(ss - so))
        cell.update(share_diff=fl(ps_["share"][r] - po["share"][r]), share_diff_ci=c,
                    share_word=word_diff(c, n_all, "佐賀で多い", "佐賀で少ない"))
        ms, mo = boots[SAGA]["med"][:, r], boots[OTHERS]["med"][:, r]
        cell["saga_med"] = fl(ps_["med"][r])
        cell["saga_med_ci"] = tally.add(ci(ms) if ps_["n"][r] else None)
        cell["others_med"] = fl(po["med"][r])
        cell["others_med_ci"] = tally.add(ci(mo) if po["n"][r] else None)
        if ps_["n"][r] and po["n"][r]:
            c2 = tally.add(ci(ms / mo))
            cell.update(med_ratio=ps_["med"][r] / po["med"][r], med_ratio_ci=c2,
                        med_word=word_diff(c2, n_all, "佐賀の払戻が大きい", "佐賀の払戻が小さい", zero=1.0))
        else:
            tally.add(None)
            cell.update(med_ratio=None, med_ratio_ci=None, med_word="出せない")
        rows.append(cell)
    return {"on": True, "band": BANDS[b], "fill": cc["fill"], "races": {g: point[g]["races"] for g in point}, "rows": rows}


# ---- D 佐賀の中 ------------------------------------------------------------------------------
def sec_d(races: list[dict], boot: Boot, tally: Tally, n_all: int, counts: dict) -> dict:
    saga = [r for r in races if r["venue"] == SAGA]
    others = [r for r in races if r["venue"] != SAGA]
    if not saga:
        return {}
    t0 = TH[0]
    tot_n = boot.sums(SAGA, saga, lambda r: 1.0)
    tot_e = boot.sums(SAGA, saga, lambda r: float(r["pay"] >= t0))
    out = {}
    for s, labels in SPLITS.items():
        rows = []
        for ci_, lab in enumerate(labels):
            plan = counts["D"][s][ci_]
            x = [r for r in saga if r["cats"][s] == ci_]
            xo = [r for r in others if r["cats"][s] == ci_]
            row = {"label": lab, "races": len(x), "counts": {TL[T]: sum(r["pay"] >= T for r in x) for T in TH},
                   "rates": {TL[T]: (1000 * sum(r["pay"] >= T for r in x) / len(x) if x else None) for T in TH},
                   "others_races": len(xo), "others_rate_10万": (1000 * sum(r["pay"] >= t0 for r in xo) / len(xo) if xo else None)}
            if plan["interval"]:
                nb, npt = boot.sums(SAGA, saga, lambda r, s=s, c_=ci_: float(r["cats"][s] == c_))
                eb, ept = boot.sums(SAGA, saga, lambda r, s=s, c_=ci_: float(r["cats"][s] == c_ and r["pay"] >= t0))
                d_b = div(eb, nb, 1000) - div(tot_e[0] - eb, tot_n[0] - nb, 1000)
                c = tally.add(ci(d_b))
                row.update(diff=1000 * ept / npt - 1000 * (tot_e[1] - ept) / (tot_n[1] - npt), diff_ci=c,
                           word=word_diff(c, n_all, "この群で多い", "この群で少ない"))
            else:
                row.update(diff=None, diff_ci=None, word="数が足りない")
            rows.append(row)
        out[s] = rows
    return out


# ---- E 日に固まるか ----------------------------------------------------------------------------
def sec_e(races: list[dict], tally: Tally, n_all: int, n_perm: int) -> dict:
    saga = [r for r in races if r["venue"] == SAGA]
    if not saga:
        return {}
    days = {d: i for i, d in enumerate(sorted({r["date"] for r in saga}))}
    di = np.array([days[r["date"]] for r in saga], dtype=np.int64)
    strata = defaultdict(list)
    for i, r in enumerate(saga):
        strata[(r["band"], r["cats"]["1番人気の単勝"])].append(i)
    st = [np.array(v, dtype=np.int64) for _, v in sorted(strata.items())]
    rng = np.random.default_rng(SEED_PERM)
    out = {}
    for T in TH_CI:
        e = np.array([float(r["pay"] >= T) for r in saga])
        per = np.bincount(di, weights=e, minlength=len(days))
        obs2 = int((per >= 2).sum())
        dist = [int((per == 0).sum()), int((per == 1).sum()), int((per == 2).sum()), int((per >= 3).sum())]
        sims = np.empty(n_perm)
        dsum = np.zeros(4)
        for i in range(n_perm):
            ep = e.copy()
            for idx in st:
                ep[idx] = e[idx][rng.permutation(len(idx))]
            pd_ = np.bincount(di, weights=ep, minlength=len(days))
            sims[i] = (pd_ >= 2).sum()
            dsum += [(pd_ == 0).sum(), (pd_ == 1).sum(), (pd_ == 2).sum(), (pd_ >= 3).sum()]
        lo, hi = (float(x) for x in np.percentile(sims, [2.5, 97.5]))
        tally.add([lo, hi])
        word = (f"入れ替えの世界より多い(日に固まる向き)・{n_all} 本の中の 1 本" if obs2 > hi else
                f"入れ替えの世界より少ない・{n_all} 本の中の 1 本" if obs2 < lo else NO_DIFF)
        out[TL[T]] = {"days": len(days), "events": int(e.sum()), "obs_days_2plus": obs2, "perm_mean": float(sims.mean()),
                      "perm_95": [lo, hi], "word": word, "dist_obs": dist, "dist_perm_mean": [float(x) for x in dsum / n_perm]}
    return out


# ---- F 大事故のレースの形 -----------------------------------------------------------------------
def sec_f(races: list[dict]) -> dict:
    saga = [r for r in races if r["venue"] == SAGA]

    def summ(x: list[dict]) -> dict | None:
        if not x:
            return None
        pos = [[r["top3_pop"][k] for r in x if len(r["top3_pop"]) > k] for k in range(3)]
        return {"races": len(x), "fav_out_pct": 100 * sum(1 for r in x if not r["fav_top3"]) / len(x),
                "median_pop": [float(np.median(p)) if p else None for p in pos]}

    return {"全部": summ(saga), **{f"{TL[T]}以上": summ([r for r in saga if r["pay"] >= T]) for T in TH_CI}}


# ---- まとめ ----------------------------------------------------------------------------------
def analyze(conn: sqlite3.Connection, n_boot: int = N_BOOT, n_perm: int = N_PERM, min_band: int = MIN_BAND,
            min_cat: int = MIN_CAT, min_std: int = MIN_STD, on_counts=None) -> tuple[dict, dict]:
    window = describe(conn, START, END)
    races, info = load_meta(conn)
    counts = make_counts(races, info, window, min_band, min_cat, min_std)
    if on_counts is not None:
        on_counts(counts)
    load_amounts(conn, races)
    n_all = counts["n_planned"]["all"]
    tally = Tally()
    boot = Boot(races, n_boot, SEED)
    res = {"A": sec_a(races, boot, tally, n_all), "B": sec_b(races, boot, tally, n_all, counts),
           "C": sec_c(races, boot, tally, n_all, counts), "D": sec_d(races, boot, tally, n_all, counts),
           "E": sec_e(races, tally, n_all, n_perm), "F": sec_f(races)}
    if tally.k != n_all:
        raise SystemExit(f"数えた区間の数 {tally.k} が計画の {n_all} と合わない")
    res["n_done"] = tally.k
    res["n_boot"], res["n_perm"] = n_boot, n_perm
    return counts, res


# ---- md ------------------------------------------------------------------------------------
def f1(x, d: int = 1) -> str:
    return "—" if x is None else f"{x:.{d}f}"


def fs(x, d: int = 1) -> str:
    return "—" if x is None else f"{x:+.{d}f}"


def fci(c, d: int = 1) -> str:
    return "" if c is None else f" [{c[0]:.{d}f}, {c[1]:.{d}f}]"


def fsci(c, d: int = 1) -> str:
    return "" if c is None else f" [{c[0]:+.{d}f}, {c[1]:+.{d}f}]"


def fy(x, c=None) -> str:
    """円(桁区切り)と区間。"""
    s = "—" if x is None else f"{x:,.0f}"
    return s + ("" if c is None else f" [{c[0]:,.0f}, {c[1]:,.0f}]")


def gname(g: str) -> str:
    return "他の 13 場" if g == OTHERS else g


def report(counts: dict, res: dict, head: dict) -> str:
    n = counts["n_planned"]["all"]
    A, B, C, D, E, F = (res[k] for k in "ABCDEF")
    L = ["# 佐賀の大事故(3連単の大きな払戻)の数え(2026-11-21、記述・α なし・1 回だけ)", "",
         f"地方 {START}〜{END}(帯広を除く 14 場の全部のレース。新馬・盛岡の芝も入れた)。同じ窓で出した {n} 本の区間の中の数字で、"
         "確認ではない。佐賀はユーザーの印象で選んだ場で、場のカルテの佐賀の行を読んだ後の問い。", "",
         "- 大事故 = 3連単の払戻(100 円あたり)が 10 万・50 万・100 万円以上のレース。率 = 1,000 レースあたりの本数。"
         "日 = その線以上が 1 本でも出た開催日の割合(%)。",
         "- [ ] は開催日のブロックの 95%(2,000 回、場ごとに日を引き直す)。100 万円以上は本数と点推定だけ。",
         f"- 差の区間が 0 をまたげば「差を確認できない」。またがない物には「{n} 本の中の 1 本」を添えた。前半 / 後半 = "
         "2023-10〜2025-02 / 2025-03〜2026-06 の点推定。「残る」= 区間が 0 をまたがず、前半・後半も同じ向き。", "",
         "## A 場ごと", "",
         "| 場 | レース | 開催日 | 1 日のレース | 10 万以上 本・率 | 50 万以上 本・率 | 100 万以上 本・率 | 10 万以上の日 % | 50 万以上の日 % | 100 万以上の日 % |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for g in list(VENUES) + [OTHERS]:
        row = A["venues"].get(g)
        if row is None:
            continue
        cells = [gname(g), f"{row['races']:,}", f"{row['days']:,}", f"{row['races_per_day']:.1f}"]
        cells += [f"{row[TL[T]]['count']}・{row[TL[T]]['rate']:.1f}{fci(row[TL[T]].get('rate_ci'))}" for T in TH]
        cells += [f"{row[TL[T]]['day_pct']:.1f}{fci(row[TL[T]].get('day_ci'))}" for T in TH]
        L.append("| " + " | ".join(cells) + " |")
    L.append("")
    for key, c in A["diff"].items():
        line, q = key.split("|")
        what = "率(1,000 レースあたり)" if q == "rate" else "日の割合(ポイント)"
        L.append(f"- 佐賀 − 他の 13 場 {line}以上の{what}: {c['diff']:+.1f}{fsci(c['ci'])}・{c['word']}"
                 f"(前半 / 後半 {fs(c['halves'][0])} / {fs(c['halves'][1])}){'・残る' if c['remain'] else ''}")
    L += ["", "## B 頭数でそろえる", ""]
    if not B["rows"]:
        L.append("佐賀が 200 レース以上の頭数の帯が無いので出さない。")
    else:
        L += ["| 頭数 | 線 | 佐賀 レース | 他 レース | 佐賀 本・率 | 他の 13 場 本・率 | 差 | 言葉 |", "|---|---|---|---|---|---|---|---|"]
        for c in B["rows"]:
            L.append(f"| {c['band']} | {c['line']}以上 | {c['saga_races']:,} | {c['others_races']:,} | "
                     f"{c['saga_count']}・{f1(c['saga'])}{fci(c.get('saga_ci'))} | {c['others_count']}・{f1(c['others'])}{fci(c.get('others_ci'))} | "
                     f"{fs(c['diff'])}{fsci(c.get('diff_ci'))} | {c.get('word', '点推定だけ')} |")
        wtxt = "・".join(f"{k} {v * 100:.0f}%" for k, v in B["weights"].items())
        L += ["", f"佐賀の帯の割合({wtxt})で、他の 13 場の帯ごとの率を重み付けした差:"]
        for line, c in B["std"].items():
            if "ci" in c:
                L.append(f"- {line}以上: 佐賀 {c['saga']:.1f} 対 そろえた他の 13 場 {c['others_std']:.1f}、差 {c['diff']:+.1f}{fsci(c['ci'])}・"
                         f"{c['word']}(前半 / 後半 {fs(c['halves'][0])} / {fs(c['halves'][1])}){'・残る' if c['remain'] else ''}")
            else:
                L.append(f"- {line}以上(点推定): 佐賀 {c['saga']:.1f} 対 そろえた他の 13 場 {c['others_std']:.1f}、差 {c['diff']:+.1f}")
        L += ["", "場ごとに佐賀の帯の割合へそろえた率(点推定、1,000 レースあたり。佐賀の帯のどれかに 30 レース未満の場は「そろえられない」):", "",
              "| 場 | 10 万以上 | 50 万以上 | 100 万以上 |", "|---|---|---|---|"]
        for v in VENUES:
            if v not in B["venue_std"]:
                continue
            x = B["venue_std"][v]
            L.append(f"| {v} | そろえられない | | |" if x is None else f"| {v} | {x['10万']:.1f} | {x['50万']:.1f} | {x['100万']:.1f} |")
    L += ["", "## C 組み合わせの人気の順位(来やすさと、同じ順位での払いの大きさ)", ""]
    if not C["on"]:
        L.append(f"出さない: 頭数の帯 {C['band']} で、順位が全部埋まったレースが 9 割に届かない({C['fill']})。")
    else:
        L += [f"佐賀のレースが一番多い頭数の帯 {C['band']} の中(順位の埋まったレース 佐賀 {C['races'][SAGA]:,}・他の 13 場 {C['races'][OTHERS]:,}。"
              f"埋まり 佐賀 {C['fill'][SAGA]:.1%}・他 {C['fill'][OTHERS]:.1%})。割合は %、払戻は円。順位は一番大きい払戻の行の順位。", "",
              "| 順位の帯 | 佐賀の割合 | 他の割合 | 差 | 言葉 | 佐賀の払戻の中央値 | 他の中央値 | 比(佐賀 ÷ 他) | 言葉 |",
              "|---|---|---|---|---|---|---|---|---|"]
        for c in C["rows"]:
            L.append(f"| {c['rank_band']} | {f1(c['saga_share'])}{fci(c['saga_share_ci'])}({c['saga_n']}) | "
                     f"{f1(c['others_share'])}{fci(c['others_share_ci'])}({c['others_n']}) | {fs(c['share_diff'])}{fsci(c['share_diff_ci'])} | "
                     f"{c['share_word']} | {fy(c['saga_med'], c['saga_med_ci'])} | {fy(c['others_med'], c['others_med_ci'])} | "
                     f"{f1(c['med_ratio'], 2)}{fci(c['med_ratio_ci'], 2)} | {c['med_word']} |")
    L += ["", "## D 佐賀の中で、どんなレースで出るか(発走前に分かる物で分ける)", "",
          "群 − 残り = その群の 10 万以上の率 − 同じ分け方の残りの群をまとめた率(1,000 レースあたり)。群か残りが 200 レース未満なら"
          "「数が足りない」で区間を出さない。他の 13 場の率は点推定だけ(言葉は付けない)。1番人気の単勝は確定のオッズ。", ""]
    for s, rows in D.items():
        L += [f"### {s}", "", "| 群 | レース | 10 万以上 本・率 | 50 万以上 本・率 | 100 万以上 本 | 群 − 残り(10 万) | 言葉 | 他の 13 場の 10 万の率 |",
              "|---|---|---|---|---|---|---|---|"]
        for c in rows:
            if c["races"] == 0 and c["others_races"] == 0:
                continue
            L.append(f"| {c['label']} | {c['races']:,} | {c['counts']['10万']}・{f1(c['rates']['10万'])} | {c['counts']['50万']}・{f1(c['rates']['50万'])} | "
                     f"{c['counts']['100万']} | {fs(c['diff'])}{fsci(c['diff_ci'])} | {c['word']} | {f1(c['others_rate_10万'])}({c['others_races']:,}) |")
        L.append("")
    L += ["## E 日に固まるか(佐賀)", "",
          "同じ頭数の帯 × 1番人気の単勝の帯の中で、大事故の印をレースの間で入れ替えた世界(2,000 回)と比べる。", "",
          "| 線 | 開催日 | 本数 | 2 本以上出た日(実際) | 入れ替えの世界の平均・95% の幅 | 言葉 | 0 / 1 / 2 / 3 以上の日(実際) | 同(入れ替えの平均) |",
          "|---|---|---|---|---|---|---|---|"]
    for line, c in E.items():
        L.append(f"| {line}以上 | {c['days']} | {c['events']} | {c['obs_days_2plus']} | {c['perm_mean']:.1f} [{c['perm_95'][0]:.0f}, {c['perm_95'][1]:.0f}] | "
                 f"{c['word']} | {' / '.join(str(x) for x in c['dist_obs'])} | {' / '.join(f'{x:.1f}' for x in c['dist_perm_mean'])} |")
    L += ["", "## F 大事故のレースの形(佐賀、点推定)", "",
          "| 範囲 | レース | 1番人気が 3着内に入らなかった % | 1着の人気の中央値 | 2着 | 3着 |", "|---|---|---|---|---|---|"]
    for k, c in F.items():
        if c is None:
            L.append(f"| {k} | 0 | — | — | — | — |")
            continue
        L.append(f"| {k} | {c['races']:,} | {c['fav_out_pct']:.1f} | " + " | ".join(f1(x) for x in c["median_pop"]) + " |")
    w, info, cv = counts["window"], counts["info"], counts["venues"]
    p = counts["n_planned"]
    L += ["", "## 件数", "",
          f"- 窓の写し: {w['min_date']}〜{w['max_date']}、" + "・".join(f"{t} {k:,}" for t, k in w["rows"].items())
          + f" 行、race_id の集合の sha256 {w['race_id_sha256'][:12]}…",
          "- 3連単の払戻の行の無いレース(分母から外した): " + "・".join(f"{v} {cv[v]['no_tri']}" for v in VENUES),
          "- 3連単の払戻が 2 行以上のレース(一番大きい払戻で 1 回): " + "・".join(f"{v} {cv[v]['deadheat']}" for v in VENUES),
          f"- 対象外の場のレース(場の番号ごと): {info['other_tracks']}。条件の欄の場の名前が番号と合わないレース: {info['place_mismatch']}。"
          f"単勝オッズの無いレース: {info['no_odds_races']}",
          f"- 区間の数: A {p['A']}・B {p['B']}・C {p['C']}・D {p['D']}・E {p['E']}(計 {p['all']}、数えた {res['n_done']})",
          f"- 道具の sha256 {head['tool_sha256'][:12]}…・HEAD {head['commit']}・{head['elapsed_sec']} 秒"]
    return "\n".join(L) + "\n"


# ---- 守りと 1 回だけの run ----------------------------------------------------------------------
def free_gb() -> float:
    class _M(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (k, ctypes.c_ulonglong) for k in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
    m = _M()
    m.dwLength = ctypes.sizeof(_M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2 ** 30


def night_ok(now: time.struct_time) -> bool:
    """22:30〜翌 6:00 の中か(昼は地方の取得が keiba_nar.db に書く)。"""
    m = now.tm_hour * 60 + now.tm_min
    return m >= 22 * 60 + 30 or m < 6 * 60


def busy() -> list[str]:
    """始めない理由(地方の DB の書き手の journal がある・空きメモリが足りない)。空なら始めてよい。"""
    why = ["keiba_nar.db に書き込み中"] if (ROOT / "keiba_nar.db-journal").exists() else []
    g = free_gb()
    return why + ([f"空きメモリ {g:.1f} GB"] if g < MIN_FREE_GB else [])


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def _jd(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"JSON にできない: {type(o)}")


def dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False, indent=1, default=_jd)


def run() -> None:
    if OUT_JSON.exists():
        raise SystemExit("result.json がある(1 回だけ)")
    me = sha(Path(__file__))
    if me[:12] not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に開始の行が無い(この道具の sha256 {me[:12]}…)")
    if not night_ok(time.localtime()):
        raise SystemExit("22:30〜翌 6:00 の外なので始めない(昼は地方の DB に書き手がいる)")
    for i in range(WAIT_MAX + 1):
        why = busy()
        if not why:
            break
        log(f"待ち {i}: {'・'.join(why)}")
        if i == WAIT_MAX:
            raise SystemExit("書き手が止まらないので始めなかった")
        time.sleep(WAIT_SEC)
    t0 = time.time()
    conn = load_window_nar(START, END)
    log(f"窓の写しまで済み({time.time() - t0:.1f} 秒)")

    def on_counts(c: dict) -> None:
        COUNTS.write_text(dumps(c), encoding="utf-8")
        log(f"件数まで済み(計画の区間 {c['n_planned']['all']})。払戻の額を読む")

    try:
        counts, res = analyze(conn, on_counts=on_counts)
    finally:
        conn.close()
    head = {"tool_sha256": me, "commit": git_head(), "elapsed_sec": round(time.time() - t0, 1)}
    out = {**head, "window": [START, END], "counts": counts, "result": res,
           "note": "探索(A2、同じ窓の読み直し)。佐賀はユーザーの印象で選んだ場。率は 1,000 レースあたり、日は %。確認ではない"}
    js, md = dumps(out), report(counts, res, head)
    OUT_JSON.write_text(js, encoding="utf-8")
    OUT_MD.write_text(md, encoding="utf-8")
    log(f"終わり ok result.json sha256 {sha(OUT_JSON)}・result.md sha256 {sha(OUT_MD)}")


# ---- selftest(作り物の DB、本物と同じ窓の読み込み) -------------------------------------------------
def _fake_db(path: Path) -> dict:
    rng = np.random.default_rng(7)
    c = sqlite3.connect(path)
    cols = {t: [x.strip() for x in v.split(",")] for t, v in TABLES.items()}
    for t in TABLES:
        c.execute(f"CREATE TABLE {t} ({', '.join(cols[t])})")

    def ins(t: str, row: dict) -> None:
        c.execute(f"INSERT INTO {t} ({', '.join(cols[t])}) VALUES ({', '.join('?' * len(cols[t]))})", [row.get(k) for k in cols[t]])

    truth = defaultdict(lambda: {"races": 0, "no_tri": 0, "deadheat": 0, **{T: 0 for T in TH}})
    special = {("55", 0, 1): [], ("55", 0, 2): [100_000], ("55", 0, 3): [99_999], ("55", 0, 4): [80_000, 120_000]}
    plan = (("55", "佐賀", 30, (7, 12)), ("44", "大井", 30, (8, 16)), ("65", "帯広", 2, (8, 10)))
    base = date(2024, 1, 6)
    for tc, name, ndays, (lo, hi) in plan:
        for k in range(ndays):
            d = (base + timedelta(days=7 * k + (0 if tc == "55" else 1))).isoformat()
            for rno in range(1, 11):
                rid = f"{d[:4]}{tc}{d[5:7]}{d[8:10]}{rno:02d}"
                n = int(rng.integers(lo, hi + 1))
                lev = ("C2-5", "B1", "A2")[int(rng.integers(0, 3))]
                ins("races", {"race_id": rid, "date": d, "track_code": tc, "track_name": name, "race_number": rno, "surface": "ダート",
                              "weather": ("晴", "曇", "小雨", "雨", "雪")[int(rng.integers(0, 5))],
                              "track_condition": ("良", "稍重", "重", "不良")[int(rng.integers(0, 4))], "head_count": n,
                              "conditions": f"{name} 1日目 サラ系一般 {lev} {n}頭"})
                odds = np.round(np.exp(rng.normal(2.0, 1.0, n)) + 1.0, 1)
                order = rng.permutation(n)
                for j in range(n):
                    ins("entries", {"race_id": rid, "horse_id": f"h{rid}{j}", "horse_number": j + 1,
                                    "finish_position": int(order[j]) + 1, "win_odds": float(odds[j])})
                pays = special.get((tc, k, rno), [int(np.exp(rng.normal(9.0, 1.8))) + 100])
                for p in pays:
                    ins("payouts", {"race_id": rid, "bet_type": "3連単", "combination": "1-2-3", "payout_yen": p,
                                    "popularity_rank": int(rng.integers(1, 1321)) if rng.random() < 0.97 else None})
                ins("payouts", {"race_id": rid, "bet_type": "単勝", "combination": "1", "payout_yen": 2_000_000, "popularity_rank": 1})
                if tc == "65":
                    continue
                t = truth[name]
                if not pays:
                    t["no_tri"] += 1
                    continue
                t["races"] += 1
                t["deadheat"] += len(pays) > 1
                for T in TH:
                    t[T] += max(pays) >= T
    rid = "2026550701" + "01"  # 窓の外(2026-07-01)の 1 レース
    ins("races", {"race_id": rid, "date": "2026-07-01", "track_code": "55", "race_number": 1, "surface": "ダート",
                  "conditions": "佐賀 1日目 サラ系一般 C2-5 8頭"})
    for j in range(8):
        ins("entries", {"race_id": rid, "horse_id": f"x{j}", "horse_number": j + 1, "finish_position": j + 1, "win_odds": 2.0 + j})
    ins("payouts", {"race_id": rid, "bet_type": "3連単", "combination": "1-2-3", "payout_yen": 5_000_000, "popularity_rank": 1300})
    c.commit()
    c.close()
    return truth


def selftest() -> None:
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "fake_nar.db"
        truth = _fake_db(db)
        conn = load_window_nar(START, END, nar_db=db)
        try:
            seen = {}
            counts, res = analyze(conn, n_boot=200, n_perm=200, min_band=20, min_cat=20, min_std=10,
                                  on_counts=lambda c: seen.setdefault("counts", c))
        finally:
            conn.close()
    assert seen["counts"] is counts
    assert counts["window"]["max_date"] <= END, counts["window"]
    assert counts["info"]["other_tracks"] == {"65": 20}, counts["info"]
    for v in ("佐賀", "大井"):
        t, a, cv = truth[v], res["A"]["venues"][v], counts["venues"][v]
        assert a["races"] == t["races"] and cv["no_tri"] == t["no_tri"] and cv["deadheat"] == t["deadheat"], (v, a["races"], cv, t)
        for T in TH:
            assert a[TL[T]]["count"] == t[T], (v, T, a[TL[T]]["count"], t[T])
    assert truth["佐賀"]["no_tri"] == 1 and truth["佐賀"]["deadheat"] == 1
    assert res["n_done"] == counts["n_planned"]["all"] and counts["n_planned"]["C"] == 24, counts["n_planned"]
    lt = lambda h, m: time.struct_time((2026, 11, 21, h, m, 0, 5, 325, 0))  # noqa: E731
    assert night_ok(lt(22, 30)) and night_ok(lt(23, 0)) and night_ok(lt(5, 59)), "夜の時刻の守り"
    assert not night_ok(lt(22, 29)) and not night_ok(lt(6, 0)) and not night_ok(lt(17, 0)), "昼の時刻の守り"
    md = report(counts, res, {"tool_sha256": "0" * 64, "commit": "selftest", "elapsed_sec": 0})
    for word in ("## A 場ごと", "## B 頭数でそろえる", "## C 組み合わせ", "## D 佐賀の中", "## E 日に固まるか", "## F 大事故"):
        assert word in md, word
    dumps({"counts": counts, "result": res})
    print(f"selftest ok: 佐賀 {truth['佐賀']['races']} レース(10 万以上 {truth['佐賀'][100_000]}・50 万以上 {truth['佐賀'][500_000]}・"
          f"100 万以上 {truth['佐賀'][1_000_000]})・大井 {truth['大井']['races']} レース・計画の区間 {counts['n_planned']}")


if __name__ == "__main__":
    if "--run" in sys.argv:
        import no_window
        no_window.install()
        if sys.stdout is None or sys.stderr is None:  # pythonw には出力先が無い。読み込みの部品が print しても止まらないようにログへ流す
            LOG.parent.mkdir(parents=True, exist_ok=True)
            _f = LOG.open("a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or _f
            sys.stderr = sys.stderr or _f
        log("始め")
        try:
            run()
        except BaseException as ex:  # noqa: BLE001  窓が無いので、止まった理由をログに残す
            log(f"止まった: {ex!r}\n{traceback.format_exc()}")
            raise
    elif sys.argv[1:2] == ["selftest"]:
        selftest()
    else:
        print(__doc__)
