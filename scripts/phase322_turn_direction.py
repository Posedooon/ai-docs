"""phase322 右回り・左回りの得意不得意を過去のデータで確かめる(記述・探索、研究方針 15 章 A2。α なし・再試なし。「確認」と書かない)。
設計 reports/phase322_turn_direction_design.md v0.6 の 2 章(中央)・2b 章(地方の遠征)・3 章(守り)。設計の決めは変えない。

  uv run python scripts/phase322_turn_direction.py --counts        中央。結果を読まない(何度でも)→ reports/phase322_logs/counts.json
  uv run python scripts/phase322_turn_direction.py --set-m1 2.0    線 M1(pt)。counts の後にユーザーと決めて書く(開始の行より前だけ)→ m1.json
  uv run python scripts/phase322_turn_direction.py --run           1 回だけ(run.json があれば止まる)→ run.json
  uv run python scripts/phase322_turn_direction.py --counts-nar / --set-m1b 3.0 / --run-nar
                                                                   地方の遠征(2b 章)→ nar_counts.json・m1b.json・nar_run.json

設計の決め(写し):
- 中央 W = 2014-06-07〜2019-12-28 の平地(keiba_jv_old.db、確定単勝オッズ)。2012-01-01〜2014-06-06 は過去走の材料だけ。
  A(参考)= 2021-01-01〜2024-03-29(何度も読んだ窓。読みに「新しい証拠ではない」)。2024-03-30 以降・2020 年より前の A は読まない。
- x = 同じ芝ダで「今日の回りの点の平均 − 逆の回りの点の平均」。点 = 1 − (着順 − 1)/(着順のある頭数 − 1)。それぞれ自身のその芝ダの
  平均へ 3 走分寄せる(v3_features.going_features と同じ式 (合計 + 3m)/(数 + 3))。直線は数えない。主の x は今日の場の走を両側と
  寄せる先の平均から除く。副の x は今日の場を含む。過去走は評価の日の 5 年前の同じ日から前日まで。
- 帯: 主の x の 5 分位(境は counts で W の全馬から)。x が作れない馬は (a) 今日の回りを一度も走っていない(今日の場を含めて)/
  (b) 今日の回りは今日の場でだけ / (c) 逆の回りが初めて、の順で先に当たる帯へ。
- 量: 残差 = 3着内の実際 − 市場の見込み(M-a = phase37 の固定の係数、ha.market(fixed))。主の Q = 第 5 分位の残差 − 第 1 分位(pt)。
  十分位でそろえた Q をいつも並べ、読みを両方に当てて同じならその読み、違えば「判定できない」。区間は開催日ブロック 10,000 回・seed 0 の 95%。
- 読み(M1): 下端 > 0 かつ点 ≥ M1 = 市場に入りきっていない / 上端 < 0 かつ点 ≤ −M1 = 市場が入れすぎ / 区間が ±M1 の内 = 大きな取りこぼしは
  無い / それ以外 = 判定できない。次の手は主の Q だけで決める(next_central)。
- 地方(2b): 2023-10-01〜2026-06-30(db_window_nar)、帯広を除く。主 = 南関東 4 場の所属の馬の南関東のほかの場への遠征。対象 = 逆回りへ、
  対照 = 同じ回りへ。大井の左回りのレースは主から外す。量 = 3着内の超過の差(市場の見込みの十分位でそろえる)。

この道具で決めた細部(設計書に無い所。値を見る前に固定。報告で聞く):
1. 評価のレース = ha.load_races の規則(芝・ダート、新馬を除く、単勝オッズのある馬が 5 頭以上、馬の重複なし)のうち回りが右・左の
   レース(直線・回りの値の無いレースは数を出して外す)。新馬は全頭が (a) なので Q には入らない。
2. 過去走 = site_three_views.history_rows(画面と同じ行・phase275 の finish_score)。W は keiba_jv_old.db だけ(with_nk=False)の
   2012-01-01〜2019-12-28、A は keiba_jv.db(無いレースだけ keiba.db)の 2020-01-01〜2024-03-29。窓の外の日付が 1 行でもあれば止まる。
3. 5 分位の境は W の主の x(副は副の x)から counts で決め、A にも同じ境を当てる。十分位の境は窓ごとにその窓の評価の行の市場の見込み
   (exp3)から counts で決める(ha.main と同じ np.quantile 0.1〜0.9)。地方は run で主の行の exp3 から(当てはめが run の中のため)。
4. 十分位でそろえた差 = 群 A の平均 − Σ_d w_d × 群 B の d の平均(w_d = 群 A の d の割合)。群 B が 0 頭の十分位は両方から外して
   割り直す(ha.matched_diff は 0 として足す)。外した群 A の割合を並べる。
5. 左右の同じ向き = 今日が右のレースと今日が左のレースで、Q と十分位でそろえた Q の点がどれも主と同じ符号。
6. 東西 = entries_jv.east_west の 1 = 関東・2 = 関西(counts で entries.affiliation の 美浦・栗東 と 95% 以上一致しなければ止まる)。
   場の地域 = 東(福島・新潟・東京・中山)・西(中京・京都・阪神・小倉)・北海道(札幌・函館)。
7. 区間の幅の見込み(counts): 市場の勝つ見込みで 1〜3 着を引き直した結果に本番と同じ量と開催日ブロックの区間を当てる(seed 0・1・2、
   各 2,000 回。実際の着順は使わない)。中央は M-a の expw。地方は当てはめ(NAR_FIT)が着順を使うので counts では素の市場
   (1/オッズを和で割った物)で引き直し、見込み = Harville の 3着内(λ = 1)。run は phase52 の ha.market(fit_period=NAR_FIT)。
8. 地方の過去走の数 = 写した窓(2023-10-01〜)の地方の走(帯広を除く・着順のある走)のうち今日と同じ回りのレースの数、前日まで。
   帯 0 / 1〜2 / 3 以上は評価の日が 2024-10-01 以降の行だけ。
9. 地方の区間は開催日(日付)ブロック 10,000 回と馬ごとのブロック 2,000 回(seed 0)。
10. 台帳の確かめは表の行の 3 つ目の欄が「**」+ 印で始まるかで照らす(説明文に印の文字があっても通らない)。印は 3 つ別の文字列
    (古い年の用途・中央の開始・地方の開始)。--counts は用途の行が無ければ止まる。
11. 守り: 平日の 07:30〜21:30 だけ(phase283 guard_resources。祝日の開催日は人が避ける)・keiba_jv.db の書き手の lock の間は止まる・
    run は道具と部品に未コミットの変更があれば止まる・counts とコードのハッシュ・件数・race_id の集合が合わなければ止まる。
    --night-ok は数えと本番(--counts・--counts-nar・--run・--run-nar)に付けられ、時刻の守りだけを外す(曜日と確約の空き 6GB は残す)。
    ユーザー 11/20 夜「かぞえはいま始めていい。メモリが足りなければブラウザ等のプロセスを止めていい」、本番は同じ夜「今夜走らせる」。
12. 予想2 が拾えているか(A だけ): phase291 の prepare_path(今の道 keiba_hist.db + keiba.db・凍結の予想2)の行を (race_id, 馬番) で
    A の行に結び、残差 = 実際 − 予想2 の 3着内の見込み で同じ Q。結べた割合を並べる。予想2 の行は counts でも作り、結べた割合だけを
    counts.json に残す(集計はしない)。run は成績を集計する前に予想2 の行と A の行を作り、結べた割合が counts と違うか 0.9 未満なら止まる。
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase322_logs"
COUNTS, M1_FILE, OUT = LOGS / "counts.json", LOGS / "m1.json", LOGS / "run.json"
NAR_COUNTS, M1B_FILE, NAR_OUT = LOGS / "nar_counts.json", LOGS / "m1b.json", LOGS / "nar_run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
USE_MARK = "phase322 右回り・左回りの古い年の用途の行"
START_MARK = "phase322 右回り・左回りの中央の run の開始の行"
NAR_START_MARK = "phase322 地方の遠征の逆回りの run の開始の行"
OLD_DB, JV_DB = ROOT / "keiba_jv_old.db", ROOT / "keiba_jv.db"
JST = timezone(timedelta(hours=9))
DEPS = ("scripts/horse_aptitude.py", "scripts/track_bias_check.py", "scripts/site_three_views.py", "scripts/phase275_three_views.py",
        "scripts/db_window.py", "scripts/db_window_nar.py", "scripts/hist_recheck.py", "scripts/phase83_lore_explore.py",
        "scripts/phase283_web_ideas.py", "scripts/phase291_wet_aptitude.py", "scripts/undervalued_factors.py",
        "src/keiba_ai/probabilities.py", "reports/phase37_logs/dev.json")

W_LOAD = ("2012-01-01", "2019-12-28")
W_EVAL = ("2014-06-07", "2019-12-28")
A_LOAD = ("2020-01-01", "2024-03-29")
A_EVAL = ("2021-01-01", "2024-03-29")
HALVES = (("前半", "2014-06-07", "2016-12-31"), ("後半", "2017-01-01", "2019-12-28"))
NAR_WIN = ("2023-10-01", "2026-06-30")
NAR_EXP_FROM = "2024-10-01"
NAR_OUT_OF_FIT = "2025-07-01"
NAR_1120 = {"target": 1700, "control": 10100}  # 11/20 に数えた件数(成績は見ていない)。3 割を超えて違えば run の前に相談
OWN_YEARS, K = 5, 3.0
N_BOOT, N_BOOT_HORSE, N_BOOT_WIDTH, SEED = 10_000, 2_000, 2_000, 0
PRED2_MIN_JOIN = 0.9  # A の行が予想2 の行に結べた割合がこれ未満なら run は止まる(細部 12)
SIM_SEEDS = (0, 1, 2)
TURNS = ("右", "左")
CENTRAL = {f"{i:02d}" for i in range(1, 11)}
TRACK_NAME = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都",
              "09": "阪神", "10": "小倉"}
TRACK_REGION = {"01": "北海道", "02": "北海道", "03": "東", "04": "東", "05": "東", "06": "東", "07": "西", "08": "西", "09": "西",
                "10": "西"}
EW = {"1": "関東", "2": "関西"}
EW_AFF = {"1": "美浦", "2": "栗東"}
BANDS = ("1", "2", "3", "4", "5")
FIRST = ("a", "b", "c")
# 地方(2b 章)
AFF_TURN = {"北海道": "右", "大井": "右", "金沢": "右", "笠松": "右", "愛知": "右", "兵庫": "右", "高知": "右", "佐賀": "右",
            "浦和": "左", "船橋": "左", "川崎": "左"}  # 岩手・所属なし・中央所属(栗東・美浦)・ばんえいは外す
VENUE_REGION = {"30": "北海道", "35": "岩手", "36": "岩手", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
                "47": "笠松", "48": "愛知", "50": "兵庫", "51": "兵庫", "54": "高知", "55": "佐賀"}
MINAMI = ("浦和", "船橋", "大井", "川崎")
EXP_BANDS = ("0", "1〜2", "3 以上")

IN, OVER, NONE, UNDET = "市場に入りきっていない", "市場が入れすぎ", "大きな取りこぼしは無い", "判定できない"


# ---- 窓 -----------------------------------------------------------------------------------------------------
def in_win(d: str, win: tuple[str, str]) -> bool:
    return win[0] <= d <= win[1]


def check_dates(dates, lo: str, hi: str, what: str) -> None:
    """読んだ日付が lo〜hi の中か。1 つでも外なら止まる。"""
    ds = [d for d in dates if d]
    if ds and (min(ds) < lo or max(ds) > hi):
        raise SystemExit(f"{what}: 窓の外の日付を読んだ({min(ds)}〜{max(ds)}、窓 {lo}〜{hi})")


def own_from(D: str) -> str:
    """過去走の始め = 評価の日の 5 年前の同じ日(含む)。2/29 は 2/28(site_three_views.own_from と同じ)。"""
    d = _date.fromisoformat(D)
    try:
        return d.replace(year=d.year - OWN_YEARS).isoformat()
    except ValueError:
        return d.replace(year=d.year - OWN_YEARS, day=28).isoformat()


def next_day(d: str) -> str:
    return (_date.fromisoformat(d) + timedelta(days=1)).isoformat()


# ---- 馬の記録 x ----------------------------------------------------------------------------------------------
class Run(NamedTuple):
    date: str
    surface: str
    track: str
    turn: str
    score: float


def runs_by_horse(rows: list[tuple]) -> dict[str, list[Run]]:
    """history_rows の行 → 馬ごとの走(右・左の回りで点のある走だけ、日付順)。点の頭数は着順のある馬(site_three_views.runs_of と同じ)。"""
    import site_three_views as stv
    by: dict = defaultdict(list)
    for x in rows:
        by[x[0]].append(x)
    out: dict[str, list[Run]] = defaultdict(list)
    for xs in by.values():
        m = sum(1 for x in xs if x[10] is not None)
        for (_rid, d, sf, _dist, tc, di, _cond, _heads, hid, _num, fin, _started) in xs:
            sc = stv.p.finish_score(fin, m)
            if hid and sc is not None and stv.p.turn_of(di) in TURNS and sf in ("芝", "ダート"):
                out[hid].append(Run(d, sf, tc, di, sc))
    for v in out.values():
        v.sort()
    return dict(out)


def turn_x(runs: list[Run], D: str, surface: str, track: str, turn: str, main: bool = True) -> tuple[float | None, str]:
    """(x, 帯の種類)。種類 = "q"(x が作れる)・"a"・"b"・"c"(設計 2 章の順で先に当たる物)。過去走は own_from(D) 〜 D の前日。
    main = True は今日の場の走を両側と寄せる先の平均から除く。"""
    lo = own_from(D)
    other = "左" if turn == "右" else "右"
    sel = [r for r in runs if lo <= r.date < D and r.surface == surface and r.turn in TURNS]
    if not any(r.turn == turn for r in sel):
        return None, "a"
    if main:
        sel = [r for r in sel if r.track != track]
    t = [r.score for r in sel if r.turn == turn]
    o = [r.score for r in sel if r.turn == other]
    if not t:
        return None, "b"
    if not o:
        return None, "c"
    m = (sum(t) + sum(o)) / (len(t) + len(o))
    return (sum(t) + K * m) / (len(t) + K) - (sum(o) + K * m) / (len(o) + K), "q"


def quintile_bounds(xs) -> list[float]:
    return [float(v) for v in np.quantile(np.asarray(xs, dtype=float), [0.2, 0.4, 0.6, 0.8])]


def decile_bounds(e3) -> list[float]:
    return [float(v) for v in np.quantile(np.asarray(e3, dtype=float), np.linspace(0.1, 0.9, 9))]


def band_of(x: float | None, cls: str, bounds) -> str:
    """5 分位の帯 "1"〜"5"(x が作れる馬)か、作れない馬の "a"・"b"・"c"。"""
    if cls != "q":
        return cls
    return str(1 + int(np.searchsorted(np.asarray(bounds), x, side="right")))


# ---- 区間 ---------------------------------------------------------------------------------------------------
class Boot:
    """ブロックを復元抽出した重み(n_boot × ブロック数)。量はブロックごとの合計から作る。"""

    def __init__(self, block: np.ndarray, n_blocks: int, n_boot: int = N_BOOT, seed: int = SEED):
        rng = np.random.default_rng(seed)
        self.block, self.nb = np.asarray(block, dtype=np.int64), int(n_blocks)
        self.W = rng.multinomial(self.nb, np.full(self.nb, 1.0 / self.nb), size=n_boot).astype(np.float32)

    def sums(self, mask: np.ndarray, vals: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        S = np.stack([np.bincount(self.block[mask], weights=v[mask], minlength=self.nb) for v in vals], axis=1)
        return S.sum(0), self.W @ S.astype(np.float32)


def _ci(d: np.ndarray) -> list[float] | None:
    d = d[np.isfinite(d)]
    return None if d.size == 0 else [round(float(np.quantile(d, 0.025)) * 100, 3), round(float(np.quantile(d, 0.975)) * 100, 3)]


def diff_stat(boot: Boot, r: np.ndarray, a: np.ndarray, b: np.ndarray) -> dict:
    """平均(群 A)− 平均(群 B)の点と 95% 区間(pt)。"""
    one = np.ones_like(r)
    pa, ba = boot.sums(a, [r, one])
    pb, bb = boot.sums(b, [r, one])
    out = {"n_a": int(pa[1]), "n_b": int(pb[1]), "v": None, "ci95": None}
    if pa[1] == 0 or pb[1] == 0:
        return out
    with np.errstate(invalid="ignore", divide="ignore"):
        d = ba[:, 0] / ba[:, 1] - bb[:, 0] / bb[:, 1]
    out.update(v=round(float(pa[0] / pa[1] - pb[0] / pb[1]) * 100, 3), ci95=_ci(d))
    return out


def mean_stat(boot: Boot, r: np.ndarray, a: np.ndarray) -> dict:
    p, b = boot.sums(a, [r, np.ones_like(r)])
    if p[1] == 0:
        return {"n": 0, "v": None, "ci95": None}
    with np.errstate(invalid="ignore", divide="ignore"):
        d = b[:, 0] / b[:, 1]
    return {"n": int(p[1]), "v": round(float(p[0] / p[1]) * 100, 3), "ci95": _ci(d)}


def _matched(ca, sa, cb, sb):
    """十分位でそろえた差(細部 4)と、外した群 A の割合。最後の軸が十分位。"""
    ok = cb > 0
    caok = np.where(ok, ca, 0.0)
    tot = caok.sum(-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean_a = np.where(ok, sa, 0.0).sum(-1) / tot
        mean_b = (caok / tot[..., None] * np.where(ok, sb / np.maximum(cb, 1e-12), 0.0)).sum(-1)
        dropped = 1.0 - tot / ca.sum(-1)
    return mean_a - mean_b, dropped


def matched_stat(boot: Boot, r: np.ndarray, dec: np.ndarray, a: np.ndarray, b: np.ndarray, nd: int = 10) -> dict:
    one = np.ones_like(r)
    vals, masks = [], []
    for d in range(nd):
        for g in (a, b):
            m = g & (dec == d)
            masks += [m, m]
            vals += [one, r]
    S = np.stack([np.bincount(boot.block[m], weights=v[m], minlength=boot.nb) for m, v in zip(masks, vals)], axis=1)
    P, B = S.sum(0), boot.W @ S.astype(np.float32)
    pick = lambda X, j: X[..., j::4]  # noqa: E731  0 = A の数・1 = A の合計・2 = B の数・3 = B の合計
    v, drop = _matched(pick(P, 0), pick(P, 1), pick(P, 2), pick(P, 3))
    out = {"n_a": int(pick(P, 0).sum()), "n_b": int(pick(P, 2).sum()), "v": None, "ci95": None,
           "dropped_share_a": None if not np.isfinite(drop) else round(float(drop), 4)}
    if out["n_a"] == 0 or out["n_b"] == 0 or not np.isfinite(v):
        return out
    bv, _ = _matched(pick(B, 0), pick(B, 1), pick(B, 2), pick(B, 3))
    out.update(v=round(float(v) * 100, 3), ci95=_ci(bv))
    return out


# ---- 読み・次の手(run の前に固定) ---------------------------------------------------------------------------
def read(v: float | None, ci, m1: float) -> str:
    if v is None or ci is None:
        return UNDET
    lo, hi = ci
    if lo > 0 and v >= m1:
        return IN
    if hi < 0 and v <= -m1:
        return OVER
    if -m1 <= lo and hi <= m1:
        return NONE
    return UNDET


def combine(a: str, b: str) -> str:
    return a if a == b else UNDET


def _sign(v) -> int:
    return 0 if v is None or v == 0 else (1 if v > 0 else -1)


def same_lr(main_v: float | None, right: tuple, left: tuple) -> bool:
    """今日が右・今日が左のレースで、Q と十分位でそろえた Q の点がどれも主と同じ符号か(細部 5)。"""
    s = _sign(main_v)
    return s != 0 and all(_sign(v) == s for v in (*right, *left))


def next_central(main: str, sub: str, lr_same: bool) -> str:
    """設計 2 章の次の手。主の Q の読みだけで決め、副だけが線を越えたら場の得意と読む。"""
    if main == IN:
        if lr_same:
            return "札(「左回りが得意」など)の設計を相談"
        return "左右の向きがそろわない(左 3 場と右 7 場のレースの格の違いの見込み)ので札に進まない。画面の成績だけ続ける"
    if main == OVER:
        return "画面の成績の出し方を相談"
    sub_only = sub in (IN, OVER)
    if main == NONE:
        return ("副(今日の場を含む)だけが線を越えた = 場の得意と読み、回りの札には進まない。画面の成績だけ続ける" if sub_only
                else "画面の成績だけ続ける")
    return "区間の幅と並べて相談" + ("(副だけが線を越えた = 場の得意の見込み)" if sub_only else "")


def next_nar(main: str, dir_same: bool) -> str:
    """設計 2b 章の次の手。主だけで決め、札は向き別の 2 つが同じ向きのときだけ。"""
    if main in (IN, OVER):
        if not dir_same:
            return "向き別が逆 = 大井の馬・大井のレースの格の差と読み、回りの札には進まない"
        return ("「逆回りの遠征」の地方の札の設計を相談(人気ほど来ない向き)" if main == OVER
                else "「逆回りの遠征」の地方の札の設計を相談(人気以上に来る向き)")
    if main == NONE:
        return "画面の成績の地方版を出すかを聞く"
    return "区間の幅と相談"


# ---- 地方の遠征の判定 ---------------------------------------------------------------------------------------
def nar_kind(aff: str | None, track: str | None, direction: str | None) -> dict | None:
    """遠征の判定。None = 対象外(所属が外す地域・所属と同じ地域の場・場が分からない・回りが右左でない)。
    group = "target"(南関東の中の逆回りへ)・"control"(南関東の中の同じ回りへ)・None(主の外。大井の左回りのレース・南関東の外)。"""
    if aff not in AFF_TURN:
        return None
    reg = VENUE_REGION.get(track or "")
    if reg is None or reg == aff or direction not in TURNS:
        return None
    rev = direction != AFF_TURN[aff]
    inner = aff in MINAMI and reg in MINAMI
    oi_left = reg == "大井" and direction == "左"
    group = ("target" if rev else "control") if inner and not oi_left else None
    sub = None
    if group == "target":
        sub = "大井の馬が左へ" if aff == "大井" else "左の馬が大井へ"
    return {"rev": rev, "inner": inner, "oi_left": oi_left, "group": group, "dir_sub": sub}


def exp_band(n: int) -> str:
    return "0" if n == 0 else ("1〜2" if n <= 2 else "3 以上")


# ---- 守り -------------------------------------------------------------------------------------------------
def ledger_has(mark: str, text: str | None = None) -> bool:
    """台帳の表の行で、3 つ目の欄が「**」+ 印で始まる行があるか(細部 10)。"""
    text = LEDGER.read_text(encoding="utf-8") if text is None else text
    for line in text.splitlines():
        cells = line.split("|")
        if line.startswith("| ") and len(cells) > 3 and cells[3].strip().startswith("**" + mark):
            return True
    return False


def code_hashes() -> dict[str, str]:
    files = (str(THIS.relative_to(ROOT)).replace("\\", "/"), *DEPS)
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()[:16] for f in files}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)), *DEPS], cwd=ROOT, capture_output=True,
                       text=True)
    return r.returncode != 0 or bool(r.stdout.strip())


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def guards(night_ok: bool = False) -> dict:
    """平日の 07:30〜21:30・確約の空き 6GB 以上(phase283)。night_ok は数えだけで、時刻の守りだけを外す(細部 11)。"""
    import phase283_web_ideas as g283
    if not night_ok:
        return g283.guard_resources()
    now = datetime.now(JST)
    if now.weekday() >= 5:
        raise SystemExit("土日(開催日)は動かさない")
    free = g283.commit_free_gb()
    if free is not None and free < g283.MIN_COMMIT_GB:
        raise SystemExit(f"確約の残りが {free}GB(< {g283.MIN_COMMIT_GB}GB)。普段使いのアプリを閉じてから")
    return {"checked_at": now.isoformat(timespec="seconds"), "commit_free_gb": free, "night_ok": True}


def jv_lock() -> None:
    from keiba_ai import jvdata as J
    if J.DB_LOCK.exists():
        raise SystemExit(f"keiba_jv.db の書き手の lock がある({J.DB_LOCK.name})。週次の更新などが終わってから")


def _write(path: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def _read(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"{path.name} が無い")
    return json.loads(path.read_text(encoding="utf-8"))


# ---- 中央の読み込み -------------------------------------------------------------------------------------------
def load_copy(db: Path, win: tuple[str, str]) -> tuple[sqlite3.Connection, dict]:
    """db の win のレースの行だけをメモリに写す(old_years.load_old と同じ形・読み取り専用)。取り置きの行があれば止まる。"""
    from db_window import _COND, _year_bounds, check_window, describe
    from hist_recheck import TABLES
    if not db.exists():
        raise SystemExit(f"{db.name} が無い")
    y0, y1 = _year_bounds(*win)
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{db.as_posix()}?mode=ro' AS j")
    conn.execute("CREATE TEMP TABLE _win (race_id TEXT PRIMARY KEY)")
    conn.execute(f"INSERT INTO _win SELECT race_id FROM j.races WHERE {_COND}", {"y0": y0, "y1": y1, "s": win[0], "e": win[1]})
    tabs = {**TABLES, "entries_jv": "race_id, horse_number, east_west", "races_jv": "race_id, holdout"}
    for t, cols in tabs.items():
        conn.execute(f"CREATE TABLE {t} AS SELECT {cols} FROM j.{t} WHERE race_id IN (SELECT race_id FROM _win) ORDER BY rowid")
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.commit()
    conn.execute("DETACH DATABASE j")
    conn.execute("DROP TABLE _win")
    check_window(conn, *win, TABLES)
    hold = conn.execute("SELECT count(*) FROM races_jv WHERE holdout != 0").fetchone()[0]
    if hold:
        conn.close()
        raise SystemExit(f"{db.name} の {win} に取り置きの行が {hold} ある")
    return conn, {"db": db.name, **describe(conn, *win)}


def history(which: str) -> tuple[dict[str, list[Run]], dict]:
    """過去走(細部 2)。W は keiba_jv_old.db だけ、A は keiba_jv.db + keiba.db。"""
    import site_three_views as stv
    if which == "W":
        lo, hi = W_LOAD
        rows = stv.history_rows(lo, next_day(hi), jv=OLD_DB, with_nk=False)
    else:
        lo, hi = A_LOAD
        rows = stv.history_rows(lo, next_day(hi))
    dates = [x[1] for x in rows]
    check_dates(dates, lo, hi, f"{which} の過去走")
    if which == "W" and any(d >= "2020-01-01" for d in dates):
        raise SystemExit("W の過去走に 2020 年以降の行がある")
    return runs_by_horse(rows), {"rows": len(rows), "min_date": min(dates) if dates else None, "max_date": max(dates) if dates else None}


def central_frame(which: str, results: bool, bounds: dict | None) -> tuple[dict, dict]:
    """評価の行(列ごとの配列)と件数。results = False のときは着順を配列に入れない。bounds が None なら W の x から作る。"""
    import horse_aptitude as ha
    import track_bias_check as tb
    from keiba_ai import sources
    t0 = time.monotonic()
    win = W_EVAL if which == "W" else A_EVAL
    db = OLD_DB if which == "W" else sources.central_db("research", until=A_EVAL[1]).path
    hist, hinfo = history(which)
    conn, winfo = load_copy(Path(db), win)
    try:
        races = [r for r in ha.load_races(conn, end=win[1]) if in_win(r.date, win)]
        dirs = dict(conn.execute("SELECT race_id, direction FROM races"))
        ew = {(rid, int(n)): str(e) if e is not None else None for rid, n, e in
              conn.execute("SELECT race_id, horse_number, east_west FROM entries_jv WHERE horse_number IS NOT NULL")}
        aff = {(rid, int(n)): a for rid, n, a in
               conn.execute("SELECT race_id, horse_number, affiliation FROM entries WHERE horse_number IS NOT NULL")}
    finally:
        conn.close()
    skip, keep = Counter(), []
    for r in races:
        di = dirs.get(r.race_id)
        if r.track not in CENTRAL:
            skip["中央の場でない"] += 1
        elif di not in TURNS:
            skip[f"回りが右・左でない({di})"] += 1
        else:
            keep.append(r)
    ha.market(keep, fixed=tb._market(tb.P37_MARKET, "market"))
    C: dict[str, list] = defaultdict(list)
    for i, r in enumerate(keep):
        turn = dirs[r.race_id]
        for x in r.runners:
            runs = hist.get(str(x.horse_id), [])
            xm, cm = turn_x(runs, r.date, r.surface, r.track, turn, main=True)
            xs, cs = turn_x(runs, r.date, r.surface, r.track, turn, main=False)
            C["race"].append(i)
            C["date"].append(r.date)
            C["rid"].append(r.race_id)
            C["num"].append(x.number)
            C["hid"].append(x.horse_id)
            C["track"].append(r.track)
            C["surface"].append(r.surface)
            C["turn"].append(turn)
            C["ew"].append(ew.get((r.race_id, x.number)))
            C["aff"].append(aff.get((r.race_id, x.number)))
            C["exp3"].append(x.exp3)
            C["expw"].append(x.expw)
            C["xm"].append(np.nan if xm is None else xm)
            C["cm"].append(cm)
            C["xs"].append(np.nan if xs is None else xs)
            C["cs"].append(cs)
            if results:
                C["top3"].append(float(x.top3))
    F = {k: np.array(v, dtype=object if k in ("date", "rid", "hid", "track", "surface", "turn", "ew", "aff", "cm", "cs") else float)
         for k, v in C.items()}
    F["race"] = F["race"].astype(np.int64)
    del hist
    if bounds is None:
        bounds = {"main": quintile_bounds(F["xm"][F["cm"] == "q"].astype(float)),
                  "sub": quintile_bounds(F["xs"][F["cs"] == "q"].astype(float))}
    F["bm"] = np.array([band_of(x, c, bounds["main"]) for x, c in zip(F["xm"], F["cm"])], dtype=object)
    F["bs"] = np.array([band_of(x, c, bounds["sub"]) for x, c in zip(F["xs"], F["cs"])], dtype=object)
    info = {"window": winfo, "history": hinfo, "races_loaded": len(races), "races": len(keep), "skip": dict(skip),
            "rows": int(len(F["date"])), "bounds": bounds, "elapsed_s": round(time.monotonic() - t0, 1)}
    return F, info


def frame_counts(F: dict, info: dict, which: str) -> dict:
    """結果を読まない数(counts と run で同じ物を作って照らす)。"""
    def tab(key):
        return dict(sorted(Counter(map(str, F[key])).items()))
    e3 = F["exp3"]
    out = {"races": info["races"], "rows": info["rows"], "race_sha": info["window"]["race_id_sha256"],
           "bands_main": tab("bm"), "bands_sub": tab("bs"),
           "exp3_mean_by_band_main": {b: round(float(e3[F["bm"] == b].mean()), 4) for b in (*BANDS, *FIRST) if (F["bm"] == b).any()},
           "by_turn": tab("turn"), "by_surface": tab("surface"), "by_track": {TRACK_NAME[k]: v for k, v in tab("track").items()},
           "ew": tab("ew"), "deciles": decile_bounds(e3)}
    if which == "W":
        half = np.array([next(h for h, lo, hi in HALVES if lo <= d <= hi) for d in F["date"]], dtype=object)
        out["bands_main_by_half"] = {h: dict(sorted(Counter(F["bm"][half == h]).items())) for h, _, _ in HALVES}
    out["bands_main_by_year"] = {y: dict(sorted(Counter(F["bm"][np.array([d[:4] == y for d in F["date"]])]).items()))
                                 for y in sorted({d[:4] for d in F["date"]})}
    return out


def ew_check(F: dict) -> dict:
    """east_west の 1/2 が entries.affiliation の 美浦/栗東 と合うか(細部 6)。95% 未満なら止まる。"""
    tab = Counter(zip(F["ew"], F["aff"]))
    out = {}
    for code, name in EW_AFF.items():
        n = sum(v for (e, _a), v in tab.items() if e == code)
        ok = tab.get((code, name), 0)
        out[code] = {"n": n, "match": ok, "share": round(ok / n, 4) if n else None}
        if not n or ok / n < 0.95:
            raise SystemExit(f"east_west {code} と affiliation {name} の一致が 95% 未満: {out[code]}")
    return out


def _day_index(dates) -> tuple[np.ndarray, int]:
    keys = sorted(set(dates))
    pos = {d: i for i, d in enumerate(keys)}
    return np.array([pos[d] for d in dates], dtype=np.int64), len(keys)


def sim_top3(F: dict, pw_key: str, rng) -> np.ndarray:
    """市場の勝つ見込みで 1〜3 着を引き直す(細部 7。実際の着順は使わない)。"""
    y = np.zeros(len(F[pw_key]))
    race = F["race"]
    starts = np.flatnonzero(np.r_[True, race[1:] != race[:-1]])
    ends = np.r_[starts[1:], len(race)]
    pw = F[pw_key].astype(float)
    for s, e in zip(starts, ends):
        g = np.log(np.clip(pw[s:e], 1e-300, None)) + rng.gumbel(size=e - s)
        y[s + np.argsort(-g)[:3]] = 1.0
    return y


def q_pair(boot: Boot, r: np.ndarray, dec: np.ndarray, band: np.ndarray, mask: np.ndarray) -> dict:
    a, b = mask & (band == "5"), mask & (band == "1")
    return {"Q": diff_stat(boot, r, a, b), "Q_matched": matched_stat(boot, r, dec, a, b)}


def width_central(F: dict, deciles) -> dict:
    day, nd = _day_index(F["date"])
    boot = Boot(day, nd, n_boot=N_BOOT_WIDTH)
    dec = np.searchsorted(np.asarray(deciles), F["exp3"].astype(float))
    allm = np.ones(len(day), dtype=bool)
    out = {k: [] for k in ("Q", "Q_matched", "Q_sub")}
    for s in SIM_SEEDS:
        r = sim_top3(F, "expw", np.random.default_rng(s)) - F["exp3"].astype(float)
        m = q_pair(boot, r, dec, F["bm"], allm)
        out["Q"].append(m["Q"]["ci95"])
        out["Q_matched"].append(m["Q_matched"]["ci95"])
        out["Q_sub"].append(diff_stat(boot, r, F["bs"] == "5", F["bs"] == "1")["ci95"])
    return {k: {"ci95": v, "mean_half_width_pt": round(float(np.mean([(c[1] - c[0]) / 2 for c in v if c])), 3)} for k, v in out.items()}


# ---- 中央の counts・M1・run ---------------------------------------------------------------------------------
def run_counts(night_ok: bool = False) -> dict:
    if not ledger_has(USE_MARK):
        raise SystemExit(f"台帳 6 章に「{USE_MARK}」の行が無い(古い年を読む前に書いてコミットする)")
    guard = guards(night_ok)
    jv_lock()
    t0 = time.monotonic()
    Fw, iw = central_frame("W", results=False, bounds=None)
    cw = frame_counts(Fw, iw, "W")
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "guard": guard, "code": code_hashes(),
           "bounds": iw["bounds"], "W": {"info": iw, **cw, "ew_check": ew_check(Fw), "width": width_central(Fw, cw["deciles"])}}
    del Fw
    Fa, ia = central_frame("A", results=False, bounds=iw["bounds"])
    p3, meta = pred2_rows()
    out["A"] = {"info": ia, **frame_counts(Fa, ia, "A"), "pred2_join": {"joined_share": joined_share(Fa, p3), "prepare_meta": meta}}
    out["elapsed_s"] = round(time.monotonic() - t0, 1)
    return out


COUNT_KEYS = ("races", "rows", "race_sha", "bands_main", "bands_sub", "deciles")


def set_line(path: Path, counts_path: Path, mark: str, value: float, name: str) -> dict:
    if ledger_has(mark):
        raise SystemExit(f"台帳に「{mark}」がもうある(線は開始の行より前にだけ決める)")
    _read(counts_path)
    obj = {name: float(value), "counts_sha256": file_sha(counts_path), "set_at": datetime.now(JST).isoformat(timespec="seconds")}
    _write(path, obj)
    return obj


def run_guard(out: Path, counts: Path, line: Path, marks: tuple[str, ...]) -> tuple[dict, dict]:
    if out.exists():
        raise SystemExit(f"{out.name} がある(1 回だけ)")
    if dirty():
        raise SystemExit("道具か部品に未コミットの変更がある")
    for mk in marks:
        if not ledger_has(mk):
            raise SystemExit(f"台帳 6 章に「{mk}」の行が無い(先に書いてコミットする)")
    c, ln = _read(counts), _read(line)
    if ln["counts_sha256"] != file_sha(counts):
        raise SystemExit(f"{line.name} が今の {counts.name} と合わない")
    if c["code"] != code_hashes():
        raise SystemExit("counts とコードのハッシュが合わない(counts を取り直してから)")
    return c, ln


def central_report(F: dict, deciles, m1: float, which: str) -> dict:
    day, nd = _day_index(F["date"])
    boot = Boot(day, nd)
    r = F["top3"] - F["exp3"].astype(float)
    dec = np.searchsorted(np.asarray(deciles), F["exp3"].astype(float))
    allm = np.ones(len(r), dtype=bool)
    bm, bs = F["bm"], F["bs"]
    main = q_pair(boot, r, dec, bm, allm)
    sub = q_pair(boot, r, dec, bs, allm)
    rd = lambda x: combine(read(x["Q"]["v"], x["Q"]["ci95"], m1), read(x["Q_matched"]["v"], x["Q_matched"]["ci95"], m1))  # noqa: E731
    by_turn = {t: q_pair(boot, r, dec, bm, F["turn"] == t) for t in TURNS}
    lr = same_lr(main["Q"]["v"], (by_turn["右"]["Q"]["v"], by_turn["右"]["Q_matched"]["v"]),
                 (by_turn["左"]["Q"]["v"], by_turn["左"]["Q_matched"]["v"]))
    rep = {"main": {**main, "reading": rd(main)}, "sub": {**sub, "reading": rd(sub)}, "by_turn": by_turn, "lr_same": lr,
           "by_surface": {s: q_pair(boot, r, dec, bm, F["surface"] == s) for s in ("芝", "ダート")},
           "by_track": {TRACK_NAME[t]: q_pair(boot, r, dec, bm, F["track"] == t) for t in sorted(TRACK_NAME)},
           "by_ew_region": {f"{EW[e]}の馬 × {g}の場": q_pair(boot, r, dec, bm, (F["ew"] == e) & np.array([TRACK_REGION[t] == g for t in F["track"]]))
                            for e in EW for g in ("東", "西", "北海道")},
           "first_bands_resid": {f"主 {c}": mean_stat(boot, r, bm == c) for c in FIRST} | {f"副 {c}": mean_stat(boot, r, bs == c) for c in ("a", "c")},
           "resid_by_band_main": {b: mean_stat(boot, r, bm == b) for b in BANDS},
           "resid_all": mean_stat(boot, r, allm), "m1_pt": m1}
    if which == "W":
        rep["halves"] = {h: q_pair(boot, r, dec, bm, np.array([lo <= d <= hi for d in F["date"]])) for h, lo, hi in HALVES}
        rep["next_step"] = next_central(rep["main"]["reading"], rep["sub"]["reading"], lr)
    return rep


def pred2_rows() -> tuple[dict, dict]:
    """凍結の予想2 の A の行 (race_id, 馬番) → (実際, 3着内の見込み)(細部 12)。phase291 は関数の中でだけ import する(テストがモデルを
    読まないように)。counts でも通し、結べた割合だけを残す(集計はしない)。"""
    import m003_group_compare as mg
    import phase291_wet_aptitude as w291
    if (tuple(w291.A_EVAL), tuple(w291.A_LOAD)) != (A_EVAL, A_LOAD):
        raise SystemExit(f"phase291 の A の窓 {w291.A_EVAL}・{w291.A_LOAD} がこの道具と違う")
    bad = mg.freeze_mismatches()
    if bad:
        raise SystemExit(f"凍結のハッシュが違う: {bad}")
    conn = w291.load_a()
    try:
        races, meta = w291.prepare_path(conn, w291.A_EVAL, w291.A_LOAD[1], w291.frozen_v2())
    finally:
        conn.close()
    p3 = {(rr["row"].race_id, int(num)): (float(y), float(p)) for rr in races for num, y, p in zip(rr["nums"], rr["y"], rr["p3"])}
    del races
    return p3, meta


def joined_share(F: dict, p3: dict) -> float:
    return round(float(np.mean([(rid, int(n)) in p3 for rid, n in zip(F["rid"], F["num"])])), 4)


def pred2_a(F: dict, p3: dict, meta: dict, deciles, m1: float) -> dict:
    """予想2 が拾えているか(細部 12、A だけ)。残差 = 実際 − 予想2 の 3着内の見込み。"""
    got = [p3.get((rid, int(n))) for rid, n in zip(F["rid"], F["num"])]
    ok = np.array([g is not None for g in got])
    yv = np.array([g[0] if g else np.nan for g in got])
    pv = np.array([g[1] if g else np.nan for g in got])
    agree = bool(np.all(yv[ok] == F["top3"][ok]))
    day, nd = _day_index(F["date"])
    boot = Boot(day, nd)
    r = np.where(ok, yv - pv, 0.0)
    dec = np.searchsorted(np.asarray(deciles), F["exp3"].astype(float))
    res = q_pair(boot, r, dec, F["bm"], ok)
    reading = combine(read(res["Q"]["v"], res["Q"]["ci95"], m1), read(res["Q_matched"]["v"], res["Q_matched"]["ci95"], m1))
    return {**res, "reading": reading, "joined_share": round(float(ok.mean()), 4), "top3_agree_on_joined": agree,
            "prepare_meta": meta,
            "note": "予想2 が拾えていない(A)なら直しは研究方針 15.8(表示は門、本命と判定は R4)" if reading in (IN, OVER) else None}


def run_central(night_ok: bool = False) -> dict:
    """順: 予想2 の行 → A の行(counts と照らし、予想2 に結べた割合も照らす)→ W の行(counts と照らす)→ 集計。
    止まり得る所を全部、成績の集計より前に置く。"""
    c, ln = run_guard(OUT, COUNTS, M1_FILE, (USE_MARK, START_MARK))
    m1 = float(ln["m1_pt"])
    guard = guards(night_ok)
    jv_lock()
    t0 = time.monotonic()
    p3, meta = pred2_rows()
    Fa, ia = central_frame("A", results=True, bounds=c["bounds"])
    now_a = frame_counts(Fa, ia, "A")
    if any(c["A"][k] != now_a[k] for k in COUNT_KEYS):
        raise SystemExit("A: counts と件数・帯・race_id の集合が合わない")
    share = joined_share(Fa, p3)
    if share != c["A"]["pred2_join"]["joined_share"] or share < PRED2_MIN_JOIN:
        raise SystemExit(f"A: 予想2 に結べた割合 {share} が counts {c['A']['pred2_join']['joined_share']} と違うか {PRED2_MIN_JOIN} 未満")
    Fw, iw = central_frame("W", results=True, bounds=c["bounds"])
    now_w = frame_counts(Fw, iw, "W")
    if any(c["W"][k] != now_w[k] for k in COUNT_KEYS):
        raise SystemExit("W: counts と件数・帯・race_id の集合が合わない")
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "guard": guard, "code": code_hashes(),
           "counts_sha256": file_sha(COUNTS), "m1_pt": m1, "W": central_report(Fw, now_w["deciles"], m1, "W")}
    del Fw
    out["A"] = {**central_report(Fa, now_a["deciles"], m1, "A"), "note": "何度も読んだ窓で新しい証拠ではない。早い年ほど過去走が短い"}
    out["A"]["pred2"] = pred2_a(Fa, p3, meta, now_a["deciles"], m1)
    out["elapsed_s"] = round(time.monotonic() - t0, 1)
    return out


# ---- 地方(2b 章) ---------------------------------------------------------------------------------------------
def nar_frame(results: bool) -> tuple[dict, dict]:
    """遠征の行(列ごとの配列)と件数。results = False は素の市場(細部 7)、True は ha.market(fit_period=NAR_FIT)。"""
    import horse_aptitude as ha
    import phase83_lore_explore as le
    from db_window import describe
    from db_window_nar import load_window_nar
    from keiba_ai.probabilities import compute_finish_probabilities
    t0 = time.monotonic()
    conn = load_window_nar(*NAR_WIN)
    try:
        winfo = describe(conn, *NAR_WIN)
        races = [r for r in ha.load_races(conn, end=NAR_WIN[1]) if r.surface == "ダート" and r.track != "65"]
        dirs = dict(conn.execute("SELECT race_id, direction FROM races"))
        aff = {(rid, int(n)): a for rid, n, a in
               conn.execute("SELECT race_id, horse_number, affiliation FROM entries WHERE horse_number IS NOT NULL")}
        past: dict = defaultdict(list)
        for hid, d, di in conn.execute("SELECT e.horse_id, r.date, r.direction FROM entries e JOIN races r USING(race_id) "
                                       "WHERE r.track_code != '65' AND e.finish_position > 0 AND e.horse_id IS NOT NULL"):
            past[(str(hid), di)].append(d)
    finally:
        conn.close()
    check_dates([r.date for r in races], *NAR_WIN, "地方")
    for v in past.values():
        v.sort()
    if results:
        ha.market(races, fit_period=le.NAR_FIT)
    C: dict[str, list] = defaultdict(list)
    skip = Counter()
    ri = 0
    for r in races:
        di = dirs.get(r.race_id)
        kinds = [(x, nar_kind(aff.get((r.race_id, x.number)), r.track, di)) for x in r.runners]
        if not any(k for _, k in kinds):
            continue
        if not results:
            s = sum(1 / x.odds for x in r.runners)
            q = {x.horse_id: (1 / x.odds) / s for x in r.runners}
            fp = compute_finish_probabilities(q)
        for x, k in kinds:  # 引き直しのために、遠征の馬のいるレースは全頭を持つ(遠征の印の無い馬は group "-")
            C["race"].append(ri)
            C["date"].append(r.date)
            C["rid"].append(r.race_id)
            C["num"].append(x.number)
            C["hid"].append(x.horse_id)
            C["track"].append(r.track)
            C["turn"].append(di)
            if k is None:
                C["group"].append("-")
                C["rev"].append(False)
                C["inner"].append(False)
                C["oi_left"].append(False)
                C["dir_sub"].append(None)
            else:
                C["group"].append(k["group"] or ("大井の左回り" if k["oi_left"] else "南関東の外"))
                C["rev"].append(k["rev"])
                C["inner"].append(k["inner"])
                C["oi_left"].append(k["oi_left"])
                C["dir_sub"].append(k["dir_sub"])
            n_same = bisect.bisect_left(past.get((str(x.horse_id), di), []), r.date)
            C["exp"].append(exp_band(n_same) if r.date >= NAR_EXP_FROM else None)
            C["exp3"].append(x.exp3 if results else fp.top3[x.horse_id])
            C["pw"].append(x.expw if results else q[x.horse_id])
            if results:
                C["top3"].append(float(x.top3))
        ri += 1
    obj = ("date", "rid", "hid", "track", "turn", "group", "dir_sub", "exp")
    F = {k: np.array(v, dtype=object if k in obj else (bool if k in ("rev", "inner", "oi_left") else float)) for k, v in C.items()}
    F["race"] = F["race"].astype(np.int64)
    info = {"window": winfo, "races_loaded": len(races), "races_with_expedition": ri, "skip": dict(skip),
            "elapsed_s": round(time.monotonic() - t0, 1)}
    return F, info


def nar_counts_body(F: dict) -> dict:
    g = F["group"]
    tgt, ctl = g == "target", g == "control"
    outside = g == "南関東の外"
    rec = np.array([e is not None for e in F["exp"]], dtype=bool)
    out = {"rows_all": int(len(g)), "groups": dict(sorted(Counter(g).items())),
           "target": int(tgt.sum()), "control": int(ctl.sum()), "oi_left_rows": int((g == "大井の左回り").sum()),
           "dir_sub": dict(sorted(Counter(F["dir_sub"][tgt]).items())),
           "outside_rev": int((outside & F["rev"]).sum()), "outside_same": int((outside & ~F["rev"]).sum()),
           "by_year": {y: {"target": int((tgt & (yy == y)).sum()), "control": int((ctl & (yy == y)).sum())}
                       for yy in [np.array([d[:4] for d in F["date"]], dtype=object)] for y in sorted(set(yy))},
           "exp_bands_from_2024_10": {b: {"target": int((tgt & rec & (F["exp"] == b)).sum()), "control": int((ctl & rec & (F["exp"] == b)).sum())}
                                      for b in EXP_BANDS},
           "target_horses": len(set(F["hid"][tgt])), "control_horses": len(set(F["hid"][ctl]))}
    out["vs_1120"] = {k: round(out[k] / v, 3) for k, v in NAR_1120.items()}
    out["vs_1120_off"] = any(not 0.7 <= x <= 1.3 for x in out["vs_1120"].values())
    return out


NAR_COUNT_KEYS = ("rows_all", "groups", "target", "control", "oi_left_rows", "dir_sub", "outside_rev", "outside_same", "exp_bands_from_2024_10")


def width_nar(F: dict) -> dict:
    day, nd = _day_index(F["date"])
    boot = Boot(day, nd, n_boot=N_BOOT_WIDTH)
    tgt, ctl = F["group"] == "target", F["group"] == "control"
    dec = np.searchsorted(np.asarray(decile_bounds(F["exp3"][tgt | ctl].astype(float))), F["exp3"].astype(float))
    cis = []
    for s in SIM_SEEDS:
        r = sim_top3(F, "pw", np.random.default_rng(s)) - F["exp3"].astype(float)
        cis.append(matched_stat(boot, r, dec, tgt, ctl)["ci95"])
    return {"ci95": cis, "mean_half_width_pt": round(float(np.mean([(c[1] - c[0]) / 2 for c in cis if c])), 3),
            "note": "素の市場(1/オッズ)で引き直した見込み。同じ日のレースの相関を入れていないので幅は小さめ(目安の下限)"}


def run_counts_nar(night_ok: bool = False) -> dict:
    guard = guards(night_ok)
    F, info = nar_frame(results=False)
    body = nar_counts_body(F)
    return {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "guard": guard, "code": code_hashes(),
            "info": info, **body, "width": width_nar(F)}


def run_nar(night_ok: bool = False) -> dict:
    c, ln = run_guard(NAR_OUT, NAR_COUNTS, M1B_FILE, (NAR_START_MARK,))
    m1b = float(ln["m1b_pt"])
    guard = guards(night_ok)
    t0 = time.monotonic()
    F, info = nar_frame(results=True)
    body = nar_counts_body(F)
    if any(c[k] != body[k] for k in NAR_COUNT_KEYS) or c["info"]["window"]["race_id_sha256"] != info["window"]["race_id_sha256"]:
        raise SystemExit("地方: counts と件数・race_id の集合が合わない")
    return {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(), "guard": guard, "code": code_hashes(),
            "counts_sha256": file_sha(NAR_COUNTS), "info": info, **body, "report": nar_report(F, m1b),
            "elapsed_s": round(time.monotonic() - t0, 1)}


def nar_report(F: dict, m1b: float) -> dict:
    g = F["group"]
    tgt, ctl = g == "target", g == "control"
    r = F["top3"] - F["exp3"].astype(float)
    deciles = decile_bounds(F["exp3"][tgt | ctl].astype(float))
    dec = np.searchsorted(np.asarray(deciles), F["exp3"].astype(float))
    day, nd = _day_index(F["date"])
    bd = Boot(day, nd)
    hk = sorted(set(F["hid"][tgt | ctl]))  # 馬ごとのブロックは主の行の馬だけ(ほかの行は量に入らないのでブロック 0 に置く)
    hpos = {h: i for i, h in enumerate(hk)}
    bh = Boot(np.array([hpos.get(h, 0) for h in F["hid"]]), len(hk), n_boot=N_BOOT_HORSE)
    main = matched_stat(bd, r, dec, tgt, ctl)
    main_h = matched_stat(bh, r, dec, tgt, ctl)
    reading = read(main["v"], main["ci95"], m1b)
    subs = {s: matched_stat(bd, r, dec, tgt & (F["dir_sub"] == s), ctl) for s in ("大井の馬が左へ", "左の馬が大井へ")}
    s_main = _sign(main["v"])
    dir_same = s_main != 0 and all(_sign(v["v"]) == s_main for v in subs.values())
    yy = np.array([d[:4] for d in F["date"]], dtype=object)
    rec = np.array([e is not None for e in F["exp"]], dtype=bool)
    outside = g == "南関東の外"
    oof = np.array([d >= NAR_OUT_OF_FIT for d in F["date"]])
    rep = {"m1b_pt": m1b, "main": {**main, "reading": reading, "ci95_horse_blocks": main_h["ci95"],
                                   "note": "主は所属の場の回りとの違いで、慣れた回りとの違いではない(南関東の馬は 4 場を回って走るのが普通)"},
           "main_raw_diff": diff_stat(bd, r, tgt, ctl), "dir_sub": subs, "dir_same": dir_same,
           "next_step": next_nar(reading, dir_same),
           "out_of_fit_2025_07": matched_stat(bd, r, dec, tgt & oof, ctl & oof),
           "by_year": {y: matched_stat(bd, r, dec, tgt & (yy == y), ctl & (yy == y)) for y in sorted(set(yy))},
           "exp_bands_from_2024_10": {b: matched_stat(bd, r, dec, tgt & rec & (F["exp"] == b), ctl & rec) for b in EXP_BANDS},
           "outside_minami": matched_stat(bd, r, dec, outside & F["rev"], outside & ~F["rev"]),
           "resid": {"target": mean_stat(bd, r, tgt), "control": mean_stat(bd, r, ctl)}}
    return rep


# ---- 入口 ---------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--counts", action="store_true")
    g.add_argument("--set-m1", type=float)
    g.add_argument("--run", action="store_true")
    g.add_argument("--counts-nar", action="store_true")
    g.add_argument("--set-m1b", type=float)
    g.add_argument("--run-nar", action="store_true")
    ap.add_argument("--night-ok", action="store_true", help="時刻の守りを外す(細部 11)")
    a = ap.parse_args(argv)
    if a.night_ok and not (a.counts or a.counts_nar or a.run or a.run_nar):
        raise SystemExit("--night-ok は --counts・--counts-nar・--run・--run-nar にだけ付けられる")
    if a.counts:
        res = run_counts(a.night_ok)
        _write(COUNTS, res)
        print(json.dumps({"W": {k: res["W"][k] for k in ("races", "rows", "bands_main", "bands_sub", "width")},
                          "A": {**{k: res["A"][k] for k in ("races", "rows", "bands_main")},
                                "pred2_joined_share": res["A"]["pred2_join"]["joined_share"]}, "elapsed_s": res["elapsed_s"]},
                         ensure_ascii=False, indent=1))
    elif a.set_m1 is not None:
        print(set_line(M1_FILE, COUNTS, START_MARK, a.set_m1, "m1_pt"))
    elif a.run:
        res = run_central(a.night_ok)
        _write(OUT, res)
        print(json.dumps({k: res["W"][k] for k in ("main", "sub", "next_step")}, ensure_ascii=False, indent=1))
    elif a.counts_nar:
        res = run_counts_nar(a.night_ok)
        _write(NAR_COUNTS, res)
        print(json.dumps({k: res[k] for k in ("target", "control", "oi_left_rows", "dir_sub", "outside_rev", "vs_1120", "vs_1120_off",
                                              "exp_bands_from_2024_10", "width")}, ensure_ascii=False, indent=1))
    elif a.set_m1b is not None:
        print(set_line(M1B_FILE, NAR_COUNTS, NAR_START_MARK, a.set_m1b, "m1b_pt"))
    else:
        res = run_nar(a.night_ok)
        _write(NAR_OUT, res)
        print(json.dumps({k: res["report"][k] for k in ("main", "dir_sub", "next_step")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
