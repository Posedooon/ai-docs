"""危険な人気馬(芝⇔ダ替わりの1〜5番人気)を頭に固定した連系の探索(reports/phase33_head_fixed_design.md v2、8〜9章を優先)。

- ユーザーの決定で「探索」: 合否は付けず、回収率・対照との差・B2 − B1 を区間付きで出すだけ。
- 期間 2023-12-31〜2026-09-27。対象・対照は horse_aptitude.load_races のレース(オッズの無い馬だけ外す)。
  人気は確定単勝オッズの順(同オッズは同じ順位)。X1 は fade_check.x1_rows(結合 DB の前走)。
- 頭: 1〜5番人気の X1 の馬のうち最も人気(同じなら馬番の小さい方)。対照: 1〜5番人気で前走があり替わりでない馬を、それぞれ頭とみなす。
- 相手: A1 の点数の上位4頭(頭を除く、同点は馬番の小さい方)。A1 の点数は keiba.db の walk-forward
  (着順の欠けたレースも点数は計算し、履歴の更新は load_race_cases と同じく飛ばす)。参考: 人気の上位4頭。
- 買い目: B1 単勝(1点)、B2 馬単 頭→相手(4点)、B3 3連単 頭→相手→相手(12点)。1点100円。
  的中は払戻表の組だけで決める(同着・中止は払戻表どおり)。その券種の行が無いレースは除外して数える。
- 中央の DB は読み取り専用(メモリ上に写して読む)。ネットワークなし。

使い方:
  python scripts/head_fixed_check.py --counts   件数と、見分けられる最小の差の概算(2021-01〜2023-09 の対照だけで)
  python scripts/head_fixed_check.py --run      探索の集計(1回だけ。reports/phase33_logs/run.json があれば止まる)
"""
from __future__ import annotations

import json
import math
import sqlite3
import subprocess
import sys
from collections import defaultdict
from itertools import permutations
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
from fade_check import materialize, x1_rows  # noqa: E402
from keiba_ai import storage  # noqa: E402
from keiba_ai.features import FeatureHistory  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.optimize import _fetch_races_ordered  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

PERIOD = ("2023-12-31", "2026-09-27")
MDE_PERIOD = ("2021-01-01", "2023-09-30")
BETS = ("B1", "B2", "B3", "B2p", "B3p")
LABELS = {"B1": "単勝(頭)", "B2": "馬単 頭→A1上位4", "B3": "3連単 頭→A1上位4(12点)",
          "B2p": "参考: 馬単 頭→人気上位4", "B3p": "参考: 3連単 頭→人気上位4"}
BET_TYPE = {"B1": "単勝", "B2": "馬単", "B3": "3連単", "B2p": "馬単", "B3p": "3連単"}
ODDS_BANDS = (3.0, 6.0, 10.0)
OUT_DIR = ROOT / "reports" / "phase33_logs"
N_BOOT = 10_000


def a1_scores(main_db: Path = ROOT / "keiba.db") -> dict[tuple[str, str], float]:
    """keiba.db の walk-forward の A1 の点数(全レース)。履歴の更新は着順がそろったレースだけ(load_race_cases と同じ)。"""
    conn = sqlite3.connect(f"file:{main_db.as_posix()}?mode=ro", uri=True)
    score_fn = HorseRaceAdvisor().score
    history = FeatureHistory()
    out = {}
    for race_id in _fetch_races_ordered(conn):
        entries = storage.get_entries_for_race(conn, race_id)
        if len(entries) < 2:
            continue
        race = storage.get_race(conn, race_id) or {}
        keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
        kw = dict(surface=race.get("surface"), date=race.get("date"), head_count=len(entries),
                  distance_m=race.get("distance_m"), direction=race.get("direction"),
                  track_condition=race.get("track_condition"))
        for k, e in zip(keys, entries):
            out[(race_id, k)] = score_fn(history.get_features(
                k, e.get("jockey_name"), race.get("track_code"), post_position=e.get("post_position"),
                weight_carried=e.get("weight_carried"), **kw))
        finish = [e.get("finish_position") for e in entries]
        if any(f is None for f in finish) or len(set(keys)) != len(keys):
            continue
        for k, e, pos in zip(keys, entries, finish):
            history.update(
                k, e.get("jockey_name"), race.get("track_code"), pos, len(entries),
                time_seconds=e.get("time"), surface=race.get("surface"), distance_m=race.get("distance_m"),
                track_condition=race.get("track_condition"), date=race.get("date"),
                post_position=e.get("post_position"), direction=race.get("direction"),
                passing_order=e.get("passing_order"), weight_carried=e.get("weight_carried"),
            )
    return out


def ranks_of(r: ha.RaceRec) -> dict[str, int]:
    return {x.horse_id: 1 + sum(1 for y in r.runners if y.odds < x.odds) for x in r.runners}


def choose_head(r: ha.RaceRec, x1: dict, ranks: dict) -> ha.Runner | None:
    cands = [x for x in r.runners if ranks[x.horse_id] <= 5 and x1.get((r.race_id, x.horse_id)) is True]
    return min(cands, key=lambda x: (x.odds, x.number)) if cands else None


def partners(r: ha.RaceRec, head: ha.Runner, key) -> list[ha.Runner]:
    return sorted((x for x in r.runners if x is not head), key=key)[:4]


def bets_for(head: ha.Runner, a1p: list[ha.Runner], popp: list[ha.Runner]) -> dict[str, list[tuple[int, ...]]]:
    h = head.number
    return {
        "B1": [(h,)],
        "B2": [(h, p.number) for p in a1p],
        "B3": [(h, a.number, b.number) for a, b in permutations(a1p, 2)],
        "B2p": [(h, p.number) for p in popp],
        "B3p": [(h, a.number, b.number) for a, b in permutations(popp, 2)],
    }


def load_payouts(conn) -> dict[str, dict[tuple[str, str], int]]:
    out: dict[str, dict] = defaultdict(dict)
    for rid, bt, comb, yen in conn.execute(
            "SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE bet_type IN ('単勝','馬単','3連単')"):
        out[rid][(bt, comb)] = yen or 0
    return out


def units(races, x1, scores, pays, period) -> tuple[list[dict], dict]:
    """頭ごとの1単位(対象 or 対照)。払戻の欠け・点数の欠けは数える。"""
    out, skipped = [], defaultdict(int)
    for r in races:
        if not (period[0] <= r.date <= period[1]):
            continue
        ranks = ranks_of(r)
        head = choose_head(r, x1, ranks)
        rp = pays.get(r.race_id, {})
        has = {bt: any(k[0] == bt for k in rp) for bt in ("単勝", "馬単", "3連単")}
        sorted_odds = sorted(x.odds for x in r.runners)
        close = len(sorted_odds) > 5 and sorted_odds[5] <= sorted_odds[4] * 1.10
        heads = []
        if head is not None:
            heads.append((head, True))
            skipped["second_x1_not_used"] += sum(
                1 for x in r.runners if x is not head and ranks[x.horse_id] <= 5 and x1.get((r.race_id, x.horse_id)) is True)
        heads += [(x, False) for x in r.runners if ranks[x.horse_id] <= 5 and x1.get((r.race_id, x.horse_id)) is False]
        if not heads:
            continue
        if scores is not None and any((r.race_id, x.horse_id) not in scores for x in r.runners):
            skipped["no_a1_score_race"] += 1
            continue
        for h, treated in heads:
            a1p = partners(r, h, lambda x: (-scores[(r.race_id, x.horse_id)], x.number)) if scores is not None else []
            popp = partners(r, h, lambda x: (x.odds, x.number))
            res = {}
            for b, combos in bets_for(h, a1p, popp).items():
                bt = BET_TYPE[b]
                if not combos:
                    continue
                if not has[bt]:
                    skipped[f"no_payout_{bt}"] += 1
                    continue
                res[b] = (len(combos), sum(rp.get((bt, "-".join(map(str, c))), 0) for c in combos) / 100.0)
            out.append({"race_id": r.race_id, "date": r.date, "treated": treated, "rank": ranks[h.horse_id],
                        "odds": h.odds, "band": int(np.searchsorted(ODDS_BANDS, h.odds, side="right")),
                        "heads_n": len(r.runners), "close": close, "res": res})
    return out, dict(skipped)


def summarize(us: list[dict], bet: str, strata: str = "rank", rng=None) -> dict:
    """対象の回収率、層(人気の順位 or 順位×オッズの帯)で重みづけした対照の回収率、差の 90% 区間。"""
    rows = [u for u in us if bet in u["res"]]
    t = [u for u in rows if u["treated"]]
    if not t:
        return {"n": 0}
    key = (lambda u: u["rank"]) if strata == "rank" else (lambda u: (u["rank"], u["band"]))
    strata_list = sorted({key(u) for u in rows})
    si = {s: i for i, s in enumerate(strata_list)}
    days = sorted({u["date"] for u in rows})
    di = {d: i for i, d in enumerate(days)}
    ns = len(strata_list)
    arr = np.zeros((len(days), ns * 4))  # [対象の点数, 対象の払戻, 対照の点数, 対照の払戻] × 層
    tcount = np.zeros(ns)
    for u in rows:
        pts, ret = u["res"][bet]
        s = si[key(u)]
        off = 0 if u["treated"] else 2
        arr[di[u["date"]], ns * off + s] += pts
        arr[di[u["date"]], ns * (off + 1) + s] += ret
        if u["treated"]:
            tcount[s] += 1
    w = tcount / tcount.sum()  # 重みは全期間で固定

    def stat(tot):
        tot = np.atleast_2d(tot)
        tp, tr, cp, cr = (tot[:, ns * j:ns * (j + 1)] for j in range(4))
        roi_t = tr.sum(1) / np.maximum(tp.sum(1), 1)
        roi_c = (w * cr / np.maximum(cp, 1)).sum(1)
        return roi_t, roi_c

    rt, rc = stat(arr.sum(0))
    rng = rng or np.random.default_rng(0)
    bt_, bc_ = stat(bootstrap(arr, rng, N_BOOT))
    d = bt_ - bc_
    # 対象だけの詳細
    t_sorted = sorted(t, key=lambda u: (u["date"], u["race_id"]))
    cost = sum(u["res"][bet][0] for u in t) * 100
    rets = [u["res"][bet][1] * 100 for u in t_sorted]
    pts = [u["res"][bet][0] * 100 for u in t_sorted]
    cum = np.cumsum(np.array(rets) - np.array(pts))
    dd = float((np.maximum.accumulate(np.concatenate([[0], cum])) - np.concatenate([[0], cum])).max())
    top = max(rets) if rets else 0
    return {"n_treated": len(t), "n_control": len(rows) - len(t), "hits": sum(1 for x in rets if x > 0),
            "cost_yen": cost, "return_yen": float(sum(rets)), "roi": float(rt[0]),
            "roi_without_top_hit": (sum(rets) - top) / cost if cost else None, "top_hit_yen": top,
            "max_drawdown_yen": dd, "control_roi": float(rc[0]), "diff": float(rt[0] - rc[0]),
            "diff_ci90": [float(np.quantile(d, 0.05)), float(np.quantile(d, 0.95))],
            "roi_t_ci90": [float(np.quantile(bt_, 0.05)), float(np.quantile(bt_, 0.95))]}


def b2_minus_b1(us: list[dict], rng) -> dict:
    t = [u for u in us if u["treated"] and "B1" in u["res"] and "B2" in u["res"]]
    days = sorted({u["date"] for u in t})
    di = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 4))
    for u in t:
        i = di[u["date"]]
        arr[i] += [u["res"]["B1"][0], u["res"]["B1"][1], u["res"]["B2"][0], u["res"]["B2"][1]]
    b = bootstrap(arr, rng, N_BOOT)
    d = b[:, 3] / b[:, 2] - b[:, 1] / b[:, 0]
    tot = arr.sum(0)
    return {"n": len(t), "roi_b1": tot[1] / tot[0], "roi_b2": tot[3] / tot[2], "diff": tot[3] / tot[2] - tot[1] / tot[0],
            "ci90": [float(np.quantile(d, 0.05)), float(np.quantile(d, 0.95))]}


def mde_estimate(us_old: list[dict], n_treated: int) -> dict:
    """2021-01〜2023-09 の対照だけの1単位あたりの回収率のばらつきから、見分けられる最小の差の概算
    (片側 5%・検出力 80%、開催日のまとまりで 1.15 倍)。A1 の点数が無いので B2・B3 は人気の上位4頭の相手で代用。"""
    out = {}
    for bet in ("B1", "B2p", "B3p"):
        vals = [u["res"][bet][1] / u["res"][bet][0] for u in us_old if not u["treated"] and bet in u["res"]]
        sd = float(np.std(vals))
        out[bet] = {"sd_per_unit": sd, "mde": (1.645 + 0.842) * sd / math.sqrt(max(n_treated, 1)) * 1.15}
    return out


def main(argv: list[str]) -> None:
    run = "--run" in argv
    if not run and "--counts" not in argv:
        print(__doc__)
        return
    out_path = OUT_DIR / "run.json"
    if run and out_path.exists():
        print(f"{out_path} が既にあります。集計は1回だけのため実行しません。")
        return
    conn = materialize(end=PERIOD[1])
    races = ha.load_races(conn, end=PERIOD[1])
    x1 = {(rw.race_id, rw.horse_id): rw.flags["X1"] for rw in x1_rows(races, period=(MDE_PERIOD[0], PERIOD[1]))}
    pays = load_payouts(conn)
    old, _ = units(races, x1, None, pays, MDE_PERIOD)
    counts_only, skipped0 = units(races, x1, None, pays, PERIOD)
    t = [u for u in counts_only if u["treated"]]
    result = {"period": PERIOD, "treated_races": len(t), "control_units": len(counts_only) - len(t),
              "treated_by_rank": {r: sum(1 for u in t if u["rank"] == r) for r in range(1, 6)},
              "treated_close_boundary": sum(1 for u in t if u["close"]), "skipped": skipped0,
              "mde_estimate_from_2021_2023_controls": mde_estimate(old, len(t))}
    if run:
        scores = a1_scores()
        us, skipped = units(races, x1, scores, pays, PERIOD)
        rng = np.random.default_rng(0)
        main_res = {b: summarize(us, b, rng=rng) for b in BETS}
        sens = {
            "rank_x_odds_band": {b: summarize(us, b, strata="band", rng=np.random.default_rng(0)) for b in ("B1", "B2", "B3")},
            "exclude_close_boundary": {b: summarize([u for u in us if not u["close"]], b, rng=np.random.default_rng(0))
                                       for b in ("B1", "B2", "B3")},
            "from_2024_04": {b: summarize([u for u in us if u["date"] >= "2024-04-01"], b, rng=np.random.default_rng(0))
                             for b in ("B1", "B2", "B3")},
        }
        heads_band = {}
        for name, lo, hi in (("5-8頭", 5, 8), ("9-12頭", 9, 12), ("13-18頭", 13, 18)):
            sub = [u for u in us if lo <= u["heads_n"] <= hi]
            heads_band[name] = {b: {k: summarize(sub, b, rng=np.random.default_rng(0)).get(k) for k in ("n_treated", "roi", "control_roi")}
                                for b in ("B1", "B2", "B3")}
        try:
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        except OSError:
            commit = None
        result.update({"git_commit": commit, "skipped_run": skipped, "results": main_res,
                       "b2_minus_b1_treated": b2_minus_b1(us, np.random.default_rng(0)),
                       "sensitivity": sens, "by_head_count": heads_band, "labels": LABELS})
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / ("run.json" if run else "counts.json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("results", "sensitivity", "by_head_count")},
                     ensure_ascii=False, indent=1, default=float))
    if run:
        for b in BETS:
            r = main_res[b]
            if r.get("n_treated"):
                print(f"{LABELS[b]}: n={r['n_treated']} 的中{r['hits']} 回収{r['roi']:.1%} [{r['roi_t_ci90'][0]:.1%},{r['roi_t_ci90'][1]:.1%}] "
                      f"対照{r['control_roi']:.1%} 差{r['diff']:+.1%} [{r['diff_ci90'][0]:+.1%},{r['diff_ci90'][1]:+.1%}] "
                      f"最高額除く{r['roi_without_top_hit']:.1%} 最大DD{r['max_drawdown_yen']:,.0f}円")


if __name__ == "__main__":
    main(sys.argv[1:])
