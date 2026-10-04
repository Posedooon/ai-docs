"""馬ごとの得意条件・着順に出ない好走の検証(reports/phase31_horse_aptitude_design.md v2、7章を優先)。

- 物差し: 確定単勝オッズ → Harville(λ)→ ロジスティック補正 → レース内で合計をそろえた期待3着内率・期待勝率。
  1走の超過 e = 実際 − 期待。主指標は「当てはまる馬の超過 − 同じ種類のレースで当てはまらない馬の超過
  (期待3着内率の十分位ごとに、当てはまる馬の件数で重みづけ)」。
- 仮説の判定はレースより前(前日まで)の、3年以内の過去走だけ。過去走の超過は過去走の確定オッズで計算する。
- 期間: 準備 2020-01-05〜2020-12-31、検定 2021-01-01〜2025-12-31(H6 は 2021-01-01〜2023-12-30 だけ)を1回。
  2026 年のレースは読み込まない(v3 の最終確認を汚さない)。
- 中央の DB(keiba_hist.db + keiba.db)は読み取り専用で結合。ネットワークなし。

使い方:
  python scripts/horse_aptitude.py --counts   件数・補正の確認だけ(超過・回収率は計算しない。何度でも可)
  python scripts/horse_aptitude.py --run      検定(1回だけ。reports/phase31_logs/run.json があれば止まる)
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as _date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402
from undervalued_factors import apply_logistic, bootstrap, fit_logistic, holm  # noqa: E402

LOAD_END = "2025-12-31"
TEST = ("2021-01-01", "2025-12-31")
H6_PERIOD = ("2021-01-01", "2023-12-30")
WINDOW_DAYS = 3 * 365 + 1  # 3年以内
SEASON_GAP_DAYS = 180
K_SHRINK = 3
A_MIN = 0.15
HEAVY = ("重", "不良")
SUMMER, WINTER = (6, 7, 8), (12, 1, 2)
FAMILY = ("H1a", "H1b", "H2", "H3", "H5", "H6")
HYPS = FAMILY + ("H7",)
LABELS = {
    "H1a": "重・不良の得意(超過3着内)", "H1b": "重・不良の掲示板(5着内60%以上・3着内は半分以下)",
    "H2": "同じ競馬場・芝ダ・距離の得意", "H3": "季節(夏・冬)の得意(180日以上前の同じ季節)",
    "H5": "着順に出ない好走(直近3走 4〜6着・0.5秒差以内が2走以上、3着内なし)",
    "H6": "展開を補正した上がり(前走 上がり3位内・後方・4着以下・前残り)", "H7": "持ちタイム1位(基準)",
}
N_BOOT = 10_000
N_BOOT_HORSE = 1_000
OUT_DIR = ROOT / "reports" / "phase31_logs"


@dataclass
class Runner:
    horse_id: str
    number: int
    finish: int | None  # 中止は None
    time: float | None
    f3: float | None
    corner: float | None  # 4コーナー(通過順の最後)の位置 ÷ 出走頭数
    odds: float
    q: float = 0.0
    exp3: float = 0.0
    expw: float = 0.0
    tdiff: float | None = None  # 勝ち馬とのタイム差
    f3_rank: int | None = None

    @property
    def top3(self) -> bool:
        return self.finish is not None and self.finish <= 3

    @property
    def top5(self) -> bool:
        return self.finish is not None and self.finish <= 5

    @property
    def win(self) -> bool:
        return self.finish == 1


@dataclass
class RaceRec:
    race_id: str
    date: str
    track: str | None
    surface: str
    distance: int | None
    condition: str | None
    runners: list[Runner]
    front_bias: float | None = None
    win_pay: dict[int, int] = field(default_factory=dict)
    place_pay: dict[int, int] = field(default_factory=dict)
    has_win_pay: bool = False
    has_place_pay: bool = False


@dataclass
class PastRun:
    date: str
    track: str | None
    surface: str
    distance: int | None
    condition: str | None
    e3: float
    top3: bool
    top5: bool
    finish: int | None
    time: float | None
    tdiff: float | None
    f3_rank: int | None
    corner: float | None
    front_bias: float | None


@dataclass
class Row:
    race_id: str
    date: str
    horse_id: str
    exp3: float
    expw: float
    top3: bool
    win: bool
    win_ret: float  # 100円あたりの払戻 ÷ 100(払戻の記録が無いレースは nan)
    place_ret: float
    flags: dict = field(default_factory=dict)  # 仮説 -> True / False / None(その種類のレースでない・判定できない)


def last_corner(passing: str | None) -> int | None:
    if not passing:
        return None
    parts = [p for p in str(passing).replace(" ", "").split("-") if p.isdigit()]
    return int(parts[-1]) if parts else None


def season_of(month: int) -> str | None:
    return "summer" if month in SUMMER else "winter" if month in WINTER else None


def shrunk(es: list[float], k: int = K_SHRINK) -> float:
    return sum(es) / (len(es) + k)


def _days(d: str) -> int:
    return _date.fromisoformat(d).toordinal()


# ---- 読み込み ---------------------------------------------------------------
def load_races(conn, end: str = LOAD_END) -> list[RaceRec]:
    """対象の条件(芝・ダート、新馬を除く、単勝オッズのある馬が5頭以上)を満たすレースだけ。日付順。"""
    races = {}
    for rid, d, track, surf, dist, cond, conds, name in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, track_condition, conditions, race_name FROM races "
            "WHERE date IS NOT NULL AND date <= ?", (end,)):
        if surf not in ("芝", "ダート") or "新馬" in (conds or "") or "新馬" in (name or ""):
            continue
        races[rid] = RaceRec(rid, d, track, surf, dist, cond, [])
    for rid, hid, num, fin, t, f3, passing, odds in conn.execute(
            "SELECT race_id, horse_id, horse_number, finish_position, time, final_3f, passing_order, win_odds FROM entries"):
        r = races.get(rid)
        if r is None or not odds or odds <= 0 or not hid or not num:
            continue  # オッズの無い馬(取消・除外)は出走していないものとして外す
        r.runners.append(Runner(hid, int(num), int(fin) if fin is not None else None, t, f3,
                                last_corner(passing), float(odds)))
    for rid, bt, comb, yen in conn.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts "
                                           "WHERE bet_type IN ('単勝', '複勝')"):
        r = races.get(rid)
        if r is None or not str(comb).isdigit():
            continue
        if bt == "単勝":
            r.win_pay[int(comb)] = yen or 0
            r.has_win_pay = True
        else:
            r.place_pay[int(comb)] = yen or 0
            r.has_place_pay = True
    out = []
    for r in races.values():
        ids = [x.horse_id for x in r.runners]
        if len(r.runners) < 5 or len(set(ids)) != len(ids):
            continue
        finish_race(r)
        out.append(r)
    out.sort(key=lambda r: (r.date, r.race_id))
    return out


def finish_race(r: RaceRec) -> None:
    """タイム差・上がりの順位・4コーナーの位置・前残りの指標(レースの事実だけ)。"""
    n = len(r.runners)
    wt = [x.time for x in r.runners if x.finish == 1 and x.time is not None]
    for x in r.runners:
        if x.corner is not None and x.corner > 0:
            x.corner = x.corner / n
        else:
            x.corner = None
        x.tdiff = round(x.time - wt[0], 1) if wt and x.time is not None and x.finish is not None else None
        x.f3_rank = (1 + sum(1 for y in r.runners if y.f3 is not None and y.f3 < x.f3)) if x.f3 is not None else None
    top = [x for x in r.runners if x.top3]
    pos = [x.corner for x in r.runners if x.corner is not None]
    if len(top) >= 3 and all(x.corner is not None for x in top) and pos:
        r.front_bias = float(np.mean([x.corner for x in top]) - np.mean(pos))


# ---- 市場の期待 ---------------------------------------------------------------
def market(races: list[RaceRec], fit_period: tuple[str, str] = TEST) -> dict:
    lam_races = []
    for r in races:
        s = sum(1 / x.odds for x in r.runners)
        for x in r.runners:
            x.q = (1 / x.odds) / s
        if fit_period[0] <= r.date <= fit_period[1]:
            order = sorted((x for x in r.runners if x.finish is not None), key=lambda x: (x.finish, x.number))
            lam_races.append(({x.horse_id: x.q for x in r.runners}, [x.horse_id for x in order[:3]]))
    lam = fit_place_lambdas(lam_races)
    raw3 = {}
    for r in races:
        fp = compute_finish_probabilities({x.horse_id: x.q for x in r.runners}, *lam)
        for x in r.runners:
            raw3[(r.race_id, x.horse_id)] = fp.top3[x.horse_id]
    fit_rows = [(raw3[(r.race_id, x.horse_id)], x.q, x.top3, x.win) for r in races
                if fit_period[0] <= r.date <= fit_period[1] for x in r.runners]
    arr = np.array(fit_rows, dtype=float)
    c3 = fit_logistic(arr[:, 0], arr[:, 2])
    cw = fit_logistic(arr[:, 1], arr[:, 3])
    for r in races:
        e3 = apply_logistic(np.array([raw3[(r.race_id, x.horse_id)] for x in r.runners]), c3)
        ew = apply_logistic(np.array([x.q for x in r.runners]), cw)
        e3 = np.clip(e3 * 3.0 / e3.sum(), 0.0, 0.999)
        ew = ew / ew.sum()
        for x, a, b in zip(r.runners, e3, ew):
            x.exp3, x.expw = float(a), float(b)
    return {"lam2": lam[0], "lam3": lam[1], "calib_top3": c3, "calib_win": cw}


def front_bias_q25(races: list[RaceRec], period: tuple[str, str] = H6_PERIOD) -> float:
    vals = [r.front_bias for r in races if period[0] <= r.date <= period[1] and r.front_bias is not None]
    return float(np.quantile(vals, 0.25))


# ---- 仮説の判定 ---------------------------------------------------------------
def judge(r: RaceRec, x: Runner, past: list[PastRun], fb_q25: float, h7_flag) -> dict:
    """past は今回より前(前日まで)・3年以内の過去走(日付順)。今回の結果は使わない。"""
    f: dict = {}
    month = int(r.date[5:7])
    heavy_now = r.condition in HEAVY
    hv = [p for p in past if p.surface == r.surface and p.condition in HEAVY]
    if heavy_now:
        f["H1a"] = len(hv) >= 2 and shrunk([p.e3 for p in hv]) >= A_MIN
        f["H1b"] = (len(hv) >= 2 and sum(p.top5 for p in hv) / len(hv) >= 0.6
                    and sum(p.top3 for p in hv) <= len(hv) / 2)
    else:
        f["H1a"] = f["H1b"] = None
    same = [p for p in past if p.track == r.track and p.surface == r.surface and p.distance == r.distance]
    f["H2"] = len(same) >= 2 and shrunk([p.e3 for p in same]) >= A_MIN
    season = season_of(month)
    if season is None:
        f["H3"] = None
    else:
        lim = _days(r.date) - SEASON_GAP_DAYS
        ss = [p for p in past if season_of(int(p.date[5:7])) == season and _days(p.date) <= lim]
        f["H3"] = len(ss) >= 2 and shrunk([p.e3 for p in ss]) >= A_MIN
    last3 = past[-3:]
    if len(last3) < 3:
        f["H5"] = False
    elif any(4 <= (p.finish or 0) <= 6 and p.tdiff is None for p in last3):
        f["H5"] = None  # タイムが欠けて判定できない
    else:
        close = sum(1 for p in last3 if p.finish is not None and 4 <= p.finish <= 6 and p.tdiff <= 0.5 + 1e-9)
        f["H5"] = not any(p.top3 for p in last3) and close >= 2
    if not (H6_PERIOD[0] <= r.date <= H6_PERIOD[1]):
        f["H6"] = None
    elif not past:
        f["H6"] = False
    else:
        p = past[-1]
        if p.front_bias is None:
            f["H6"] = None
        else:
            f["H6"] = (p.f3_rank is not None and p.f3_rank <= 3 and p.corner is not None and p.corner > 0.6
                       and p.finish is not None and p.finish >= 4 and p.front_bias <= fb_q25)
    f["H7"] = h7_flag
    return f


def best_time(past: list[PastRun], r: RaceRec) -> float | None:
    ts = [p.time for p in past if p.track == r.track and p.surface == r.surface and p.distance == r.distance
          and p.time is not None and p.finish is not None]
    return min(ts) if ts else None


def build_rows(races: list[RaceRec], fb_q25: float, test: tuple[str, str] = TEST) -> list[Row]:
    hist: dict[str, list[PastRun]] = defaultdict(list)
    rows: list[Row] = []
    i = 0
    while i < len(races):
        day = races[i].date
        j = i
        while j < len(races) and races[j].date == day:
            j += 1
        lo = _days(day) - WINDOW_DAYS
        if test[0] <= day <= test[1]:
            for r in races[i:j]:
                pasts = {x.horse_id: [p for p in hist[x.horse_id] if _days(p.date) >= lo] for x in r.runners}
                bests = {x.horse_id: best_time(pasts[x.horse_id], r) for x in r.runners}
                timed = [t for t in bests.values() if t is not None]
                for x in r.runners:
                    if len(timed) < 4:
                        h7 = None
                    else:
                        h7 = bests[x.horse_id] is not None and bests[x.horse_id] <= min(timed) + 1e-9
                    row = Row(r.race_id, r.date, x.horse_id, x.exp3, x.expw, x.top3, x.win,
                              (r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else math.nan,
                              (r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else math.nan)
                    row.flags = judge(r, x, pasts[x.horse_id], fb_q25, h7)
                    rows.append(row)
        # その日の結果は、その日のレースをすべて判定し終えてから履歴に入れる
        for r in races[i:j]:
            for x in r.runners:
                hist[x.horse_id].append(PastRun(r.date, r.track, r.surface, r.distance, r.condition,
                                                float(x.top3) - x.exp3, x.top3, x.top5, x.finish, x.time,
                                                x.tdiff, x.f3_rank, x.corner, r.front_bias))
        i = j
    return rows


# ---- 集計 ---------------------------------------------------------------------
def matched_diff(rows: list[Row], hyp: str, deciles: np.ndarray, rng, n_boot: int, cluster: str = "date",
                 cap: int | None = None) -> dict:
    """当てはまる馬の平均 − 対照(同じ種類のレースで当てはまらない馬、十分位の重みづけ)。指標は複数まとめて。"""
    sel = [rw for rw in rows if rw.flags.get(hyp) is not None]
    if cap is not None:
        seen: dict[str, int] = defaultdict(int)
        kept = []
        for rw in sel:
            if rw.flags[hyp]:
                seen[rw.horse_id] += 1
                if seen[rw.horse_id] > cap:
                    continue
            kept.append(rw)
        sel = kept
    m = np.array([bool(rw.flags[hyp]) for rw in sel])
    n = int(m.sum())
    if n == 0:
        return {"n": 0}
    keys = sorted({rw.date for rw in sel}) if cluster == "date" else sorted({rw.horse_id for rw in sel})
    pos = {k: i for i, k in enumerate(keys)}
    blk = np.array([pos[rw.date if cluster == "date" else rw.horse_id] for rw in sel])
    exp3 = np.array([rw.exp3 for rw in sel])
    dec = np.searchsorted(deciles, exp3)
    nd = len(deciles) + 1
    metrics = {
        "excess_top3": (np.array([rw.top3 for rw in sel], float) - exp3, np.ones(len(sel), bool)),
        "excess_win": (np.array([rw.win for rw in sel], float) - np.array([rw.expw for rw in sel]), np.ones(len(sel), bool)),
        "win_roi": (np.array([rw.win_ret for rw in sel]), ~np.isnan([rw.win_ret for rw in sel])),
        "place_roi": (np.array([rw.place_ret for rw in sel]), ~np.isnan([rw.place_ret for rw in sel])),
    }
    out = {"n": n, "horses": len({rw.horse_id for rw, f in zip(sel, m) if f}),
           "max_per_horse": max(defaultdict(int, _count(sel, m)).values()),
           "expected_top3": float(exp3[m].mean()), "actual_top3": float(np.mean([rw.top3 for rw, f in zip(sel, m) if f]))}
    for name, (val, ok) in metrics.items():
        arr = np.zeros((len(keys), nd * 4))
        for k, (mask, use_val) in enumerate(((m & ok, False), (m & ok, True), (~m & ok, False), (~m & ok, True))):
            np.add.at(arr, (blk[mask], dec[mask] + nd * k), val[mask] if use_val else 1.0)

        def stat(tot):
            tot = np.atleast_2d(tot)
            mc, ms, cc, cs = (tot[:, nd * j:nd * (j + 1)] for j in range(4))
            mean_m = ms.sum(1) / np.maximum(mc.sum(1), 1)
            w = mc / np.maximum(mc.sum(1, keepdims=True), 1)
            mean_c = (w * (cs / np.maximum(cc, 1))).sum(1)
            return mean_m, mean_c

        mm, mc_ = stat(arr.sum(0))
        bm, bc = stat(bootstrap(arr, rng, n_boot))
        d = bm - bc
        out[name] = {"flag": float(mm[0]), "control": float(mc_[0]), "diff": float(mm[0] - mc_[0]),
                     "ci90": [float(np.quantile(d, 0.05)), float(np.quantile(d, 0.95))],
                     "ci95": [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))],
                     "p_two_sided": float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean())))}
    sd = float(np.std(metrics["excess_top3"][0][m]))
    out["mde_top3"] = (2.638 + 0.842) * sd / math.sqrt(n)  # 両側 0.05/6、検出力 80%
    return out


def _count(sel, m):
    c: dict[str, int] = defaultdict(int)
    for rw, f in zip(sel, m):
        if f:
            c[rw.horse_id] += 1
    return c or {"": 0}


def calibration_table(rows: list[Row], races: list[RaceRec]) -> dict:
    info = {r.race_id: r for r in races}
    groups: dict[str, list] = defaultdict(lambda: [0, 0.0, 0.0])
    for rw in rows:
        r = info[rw.race_id]
        n = len(r.runners)
        # レース内で合計をそろえているので、レースの種類ごとの全体は必ず一致する。期待の帯に分けて見る
        band = "期待<0.1" if rw.exp3 < 0.1 else "期待0.1-0.3" if rw.exp3 < 0.3 else "期待0.3以上"
        for g in (f"頭数{'5-8' if n <= 8 else '9-12' if n <= 12 else '13-18'}", r.surface, f"馬場{r.condition}"):
            s = groups[f"{g}・{band}"]
            s[0] += 1; s[1] += rw.exp3; s[2] += rw.top3
    return {g: {"n": s[0], "expected": s[1] / s[0], "actual": s[2] / s[0]} for g, s in groups.items()}


def counts(rows: list[Row]) -> dict:
    out = {}
    for h in HYPS:
        flag = [rw for rw in rows if rw.flags.get(h)]
        judged = [rw for rw in rows if rw.flags.get(h) is not None]
        out[h] = {"label": LABELS[h], "n_flag": len(flag), "n_judged": len(judged),
                  "horses": len({rw.horse_id for rw in flag}),
                  "mean_expected_top3": float(np.mean([rw.exp3 for rw in flag])) if flag else None}
    a = {(rw.race_id, rw.horse_id) for rw in rows if rw.flags.get("H1a")}
    b = {(rw.race_id, rw.horse_id) for rw in rows if rw.flags.get("H1b")}
    out["H1a_H1b_overlap"] = {"both": len(a & b), "H1a": len(a), "H1b": len(b)}
    return out


def main(argv: list[str]) -> None:
    from hist_recheck import union_connection

    run = "--run" in argv
    if not run and "--counts" not in argv:
        print(__doc__)
        return
    out_path = OUT_DIR / "run.json"
    if run and out_path.exists():
        print(f"{out_path} が既にあります。検定は1回だけのため実行しません。")
        return
    conn = union_connection()
    races = load_races(conn)
    params = market(races)
    q25 = front_bias_q25(races)
    rows = build_rows(races, q25)
    result = {"test_period": TEST, "h6_period": H6_PERIOD, "races_loaded": len(races),
              "rows_test": len(rows), "market": params, "front_bias_q25": q25,
              "counts": counts(rows), "calibration": calibration_table(rows, races)}
    if run:
        deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
        rng = np.random.default_rng(0)
        res = {h: matched_diff(rows, h, deciles, rng, N_BOOT) for h in HYPS}
        pv = {h: res[h]["excess_top3"]["p_two_sided"] for h in FAMILY if res[h].get("n")}
        flags = holm(pv)
        sens = {}
        for h in FAMILY:
            if not res[h].get("n"):
                continue
            capd = matched_diff(rows, h, deciles, np.random.default_rng(0), N_BOOT_HORSE, cap=3)
            horse = matched_diff(rows, h, deciles, np.random.default_rng(0), N_BOOT_HORSE, cluster="horse")
            sens[h] = {"cap3_diff": capd["excess_top3"]["diff"], "horse_block_ci95": horse["excess_top3"]["ci95"]}
        verdict = {}
        for h in FAMILY:
            if not res[h].get("n"):
                verdict[h] = "該当なし"
                continue
            d = res[h]["excess_top3"]["diff"]
            same_sign = sens[h]["cap3_diff"] * d > 0
            if flags.get(h) and d > 0 and same_sign:
                verdict[h] = "通過(前向きの確認へ)"
            elif flags.get(h) and d < 0:
                verdict[h] = "有意に過大評価"
            elif flags.get(h):
                verdict[h] = "有意だが感度分析で向きが逆(通過としない)"
            else:
                verdict[h] = "有意でない"
        result.update({"results": res, "holm": flags, "sensitivity": sens, "verdict": verdict})
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / ("run.json" if run else "counts.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "results"}, ensure_ascii=False, indent=1, default=float))
    if run:
        for h in HYPS:
            r = res[h]
            if not r.get("n"):
                print(h, "件数0")
                continue
            e = r["excess_top3"]
            print(f"{h} {LABELS[h]}: n={r['n']} 馬{r['horses']} 期待{r['expected_top3']:.3f} 実際{r['actual_top3']:.3f} "
                  f"差{e['diff']:+.4f} 95%[{e['ci95'][0]:+.4f},{e['ci95'][1]:+.4f}] p={e['p_two_sided']:.4f} "
                  f"単勝回収差{r['win_roi']['diff']:+.3f} 複勝回収差{r['place_roi']['diff']:+.3f} "
                  f"最小の差{r['mde_top3']:.3f} → {result['verdict'].get(h, '基準')}")


if __name__ == "__main__":
    main(sys.argv[1:])
