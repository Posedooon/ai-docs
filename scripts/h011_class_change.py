"""H011 クラスの昇級・格下げで市場評価にズレが生じるか(reports/phase46_h011_class_change_design.md v2、8章を優先)。
読み取りのみ・ネットワークなし。

- クラス: NFKC で正規化した条件の文字列・名前から 未勝利段(新馬・未勝利)< 1勝 < 2勝 < 3勝 < オープン。今回がオープンは主の分析から外す。
- A_up(昇級初戦) = 前走1着・今回のクラスが上。対照 = 前走が今回と同じクラスで 2〜3 着。
- A_down(格下げ) = 前走のクラスが上で4着以下。対照 = 前走が今回と同じクラスで4着以下。
- 差 = 層(今回のクラス × 年齢の条件 × 期待3着内率の十分位、A_down は前走の着順帯も)ごとの 当てはまる − 対照 を、当てはまる数で重みづけ。
- 主の2本は Holm 5%(両側)。採用には市場 + v2 の 41 特徴(交差の当てはめ)に対する差の区間が 0 を含まないこと、予測の動き、年ごとの再現が要る。

使い方:
  python scripts/h011_class_change.py --counts   クラスの判定の確かめ・件数・検出力(本物の差は見ない)
  python scripts/h011_class_change.py --dev      開発期間(1回だけ)
"""
from __future__ import annotations

import json
import math
import sys
import unicodedata
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402
import h010_jockey_condition as hj  # noqa: E402
import market_lore_check as ml  # noqa: E402
from fade_check import materialize  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
YEARS = ("2021", "2022", "2023", "2024")
OUT_DIR = ROOT / "reports" / "phase46_logs"
CLASSES = ("未勝利段", "1勝", "2勝", "3勝", "オープン")
OPEN = 4
N_BOOT = 10_000
N_NULL = 200
EFFECT = 0.02
Z_HOLM = 2.24  # Holm 2本の最初の境目(両側 0.025)
POWER_MIN = 0.5
MIN_N = 300
DEC_EDGES = np.array([0.03, 0.05, 0.07, 0.10, 0.14, 0.20, 0.28, 0.38, 0.52])


# ---- 部品(テストあり) -------------------------------------------------------------
def norm(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "")


def class_rank(conditions: str | None, name: str | None = None) -> int:
    """0 未勝利段(新馬・未勝利)、1 1勝、2 2勝、3 3勝、4 オープン(重賞・リステッド・特別を含む)。"""
    t = norm(conditions) + " " + norm(name)
    if "新馬" in t or "未勝利" in t:
        return 0
    for rank, keys in ((1, ("1勝", "500万")), (2, ("2勝", "1000万")), (3, ("3勝", "1600万"))):
        if any(k in t for k in keys):
            return rank
    return OPEN


def age_cond(conditions: str | None) -> str:
    t = norm(conditions)
    if "以上" in t:
        return "古馬混合"
    if "2歳" in t:
        return "2歳"
    if "3歳" in t:
        return "3歳限定"
    return "その他"


def fin_band(fin: int) -> int:
    return 0 if fin <= 5 else (1 if fin <= 9 else 2)


def groups_of(cur_rank: int, prev: tuple | None, prev_rank: int | None, wins_before: int, days: int | None,
              career_seen: bool = True) -> dict:
    """1頭の分類(前走だけで決まる)。prev = (日付, race_id, 着順, …)。返り値の値は True / False / None(その比較の対象外)。
    career_seen = DB の中で最初の出走が未勝利段(新馬・未勝利)= 経歴を全部見られる馬。見られない馬には「未勝利馬の格上出走」を当てない。"""
    out = {"A_up": None, "A_down": None, "ref_down13": None, "skip": None}
    if prev is None or prev_rank is None or days is None or days > 365 or prev[2] is None:
        out["skip"] = "前走なし・365日超・中止"
        return out
    if cur_rank >= 1 and wins_before == 0 and career_seen:
        out["skip"] = "未勝利馬の格上出走"
        return out
    fin = int(prev[2])
    if fin == 1 and cur_rank > prev_rank:
        out["A_up"] = True
    elif prev_rank == cur_rank and fin in (2, 3):
        out["A_up"] = False
    if prev_rank > cur_rank and fin >= 4:
        out["A_down"] = True
    elif prev_rank == cur_rank and fin >= 4:
        out["A_down"] = False
    if prev_rank > cur_rank and fin <= 3:
        out["ref_down13"] = True
    elif prev_rank == cur_rank and fin <= 3:
        out["ref_down13"] = False
    return out


def strat_sums(flag: np.ndarray, val: np.ndarray, strata: np.ndarray, blocks: np.ndarray, nb: int, ns: int) -> np.ndarray:
    """(ブロック, 層 × 4) = [n当て, Σ当て, n対照, Σ対照]。flag は True / False(対象外の行は渡さない)。"""
    arr = np.zeros((nb, ns * 4))
    for k, (m, use) in enumerate(((flag, False), (flag, True), (~flag, False), (~flag, True))):
        np.add.at(arr, (blocks[m], strata[m] + ns * k), val[m] if use else 1.0)
    return arr


def strat_diff(tot: np.ndarray, ns: int) -> np.ndarray:
    tot = np.atleast_2d(tot)
    n1, s1, n0, s0 = (tot[:, ns * j:ns * (j + 1)] for j in range(4))
    ok = (n1 > 0) & (n0 > 0)
    d = np.where(ok, s1 / np.where(n1 > 0, n1, 1) - s0 / np.where(n0 > 0, n0, 1), 0.0)
    w = np.where(ok, n1, 0.0)
    return (d * w).sum(1) / np.where(w.sum(1) > 0, w.sum(1), np.nan)


# ---- データ -------------------------------------------------------------------------
def rows_of(end: str = DEV[1]) -> tuple[list[dict], dict]:
    """馬ごとの行(Dev のレース、h010 の build の対象)。"""
    races, _k, _r = hj.build(end)
    conn = materialize(end=end)
    meta = {rid: (d, c, n) for rid, d, c, n in conn.execute("SELECT race_id, date, conditions, race_name FROM races")}
    runs = ml.all_runs(conn)
    nar = ml.nar_horses()
    stat = defaultdict(int)
    rows = []
    for r in races:
        if not (DEV[0] <= r.date <= end):
            continue
        _d, cond, name = meta[r.race_id]
        cr = class_rank(cond, name)
        ac = age_cond(cond)
        for i, hid in enumerate(r.keys):
            if ml.nar_before(nar, hid, r.date):
                stat["地方の前走あり(除外)"] += 1
                continue
            hr = runs.get(hid, [])
            prev = ml.prev_run(hr, r.date)
            wins = sum(1 for x in hr if x[0] < r.date and x[2] == 1)
            if prev is not None:
                pc, pn = meta.get(prev[1], (None, None, None))[1:]
                if "障害" in norm(pc):
                    stat["直前が障害(判定しない)"] += 1
                    continue
                prank = class_rank(pc, pn)
                days = (_date.fromisoformat(r.date) - _date.fromisoformat(prev[0])).days
            else:
                prank, days = None, None
            first = hr[0] if hr else None
            seen = first is not None and class_rank(*meta.get(first[1], (None, None, None))[1:]) == 0
            g = groups_of(cr, prev, prank, wins, days, seen)
            if g["skip"]:
                stat[g["skip"]] += 1
            rows.append({"race_id": r.race_id, "date": r.date, "horse_id": hid, "i": i, "cur": cr, "age": ac,
                         "prev_rank": prank, "prev_fin": prev[2] if prev else None,
                         "prev_escape_win": bool(prev and prev[2] == 1 and (ml.first_pos(prev[3]) or (0,))[0] == 1), "exp3": float(r.exp3[i]),
                         "top3": float(r.top3[i]), **g})
    return rows, dict(stat)


def strata_index(rows, hyp: str) -> tuple[np.ndarray, int]:
    keys = {}
    out = []
    for rw in rows:
        k = (rw["cur"], rw["age"], int(np.searchsorted(DEC_EDGES, rw["exp3"])))
        if hyp == "A_down":
            k = k + (fin_band(int(rw["prev_fin"])),)
        out.append(keys.setdefault(k, len(keys)))
    return np.array(out), len(keys)


def diff_ci(rows, hyp: str, val: np.ndarray, rng_seed: int = 0, n_boot: int = N_BOOT, cluster: str = "date") -> dict:
    sel = [i for i, rw in enumerate(rows) if rw[hyp] is not None and rw["cur"] != OPEN]
    if not sel:
        return {"n": 0}
    sub = [rows[i] for i in sel]
    flag = np.array([rw[hyp] for rw in sub])
    v = val[sel]
    st, ns = strata_index(sub, hyp)
    bk, nb = hp.day_blocks([rw["date"] if cluster == "date" else rw["horse_id"] for rw in sub])
    arr = strat_sums(flag, v, st, bk, nb, ns)
    est = float(strat_diff(arr.sum(0), ns)[0])
    if n_boot == 0:
        return {"n": int(flag.sum()), "diff_pt": est * 100}
    rng = np.random.default_rng(rng_seed)
    bs = np.concatenate([strat_diff(c @ arr, ns) for c in hp.boot_counts(nb, rng, n_boot)])
    bs = bs[~np.isnan(bs)]
    return {"n": int(flag.sum()), "n_control": int((~flag).sum()), "diff_pt": est * 100,
            "ci95_pt": [float(np.quantile(bs, 0.025) * 100), float(np.quantile(bs, 0.975) * 100)],
            "p_two_sided": float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean())))}


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


# ---- --counts -----------------------------------------------------------------------
def class_table(end: str = DEV[1]) -> dict:
    """クラスの判定の確かめ: 年ごとのレース数(新しい判定と phase41 の旧判定)。"""
    import h003_content_check as hc
    conn = materialize(end=end)
    out = defaultdict(lambda: defaultdict(int))
    for d, c, n in conn.execute("SELECT date, conditions, race_name FROM races WHERE date BETWEEN ? AND ?", DEV):
        if "障害" in norm(c):
            continue
        out[d[:4]][CLASSES[class_rank(c, n)]] += 1
        out[d[:4]]["旧判定のオープン"] += int(hc.class_of(c, n) == "オープン")
    return {y: dict(v) for y, v in sorted(out.items())}


def null_power(rows) -> dict:
    """物差しの確率から3着内を作り直した帰無で、差の標準偏差と 2pt の効果の検出力(本物の3着内は使わない)。"""
    rid = [rw["race_id"] for rw in rows]
    starts = np.array([j for j in range(len(rows)) if j == 0 or rid[j] != rid[j - 1]])
    race_of = np.repeat(np.arange(len(starts)), np.diff(np.append(starts, len(rows))))
    exp3 = np.array([rw["exp3"] for rw in rows])
    score = np.log(np.clip(exp3, 1e-6, None))
    rng = np.random.default_rng(0)
    out = {}
    sims = {h: [] for h in ("A_up", "A_down")}
    for s in range(N_NULL):
        fin = hp.sample_top3(score, race_of, starts, rng)
        y = np.zeros(len(rows))
        for st_, f in zip(starts, fin):
            y[st_ + f] = 1.0
        val = y - exp3
        for h in sims:
            sims[h].append(diff_ci(rows, h, val, n_boot=0)["diff_pt"])
        if (s + 1) % 20 == 0:
            print(f"[sim] {s + 1}/{N_NULL}", file=sys.stderr, flush=True)
    for h, v in sims.items():
        sd = float(np.std(v))
        out[h] = {"null_sd_pt": sd, "null_mean_pt": float(np.mean(v)),
                  "power_2pt": float(1 - _ncdf(Z_HOLM - EFFECT * 100 / sd) + _ncdf(-Z_HOLM - EFFECT * 100 / sd)) if sd > 0 else None}
    return out


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def run_counts() -> dict:
    if (OUT_DIR / "counts.json").exists():
        raise RuntimeError("counts.json が既にあります(1回だけ)")
    rows, stat = rows_of()
    out = {"commit": ml.git_head(), "class_table(レース数)": class_table(), "rows": len(rows), "excluded": stat}
    main = [rw for rw in rows if rw["cur"] != OPEN]
    for h in ("A_up", "A_down", "ref_down13"):
        out[f"n_{h}"] = {"当てはまる": sum(1 for rw in main if rw[h] is True), "対照": sum(1 for rw in main if rw[h] is False)}
    out["power"] = null_power(rows)
    out["status"] = {}
    for h in ("A_up", "A_down"):
        n = out[f"n_{h}"]["当てはまる"]
        pw = out["power"][h]["power_2pt"]
        out["status"][h] = ("判定不能(件数不足)" if n < MIN_N else "探索(2pt の効果の検出力が 50% 未満)" if (pw or 0) < POWER_MIN
                            else "検定する")
    _write("counts.json", out)
    return out


# ---- --dev --------------------------------------------------------------------------
def crossfit(rows, kind: str, flag_hyp: str | None = None) -> np.ndarray:
    """Dev の各年を残し、残りの3年で条件付きロジットを学習して残した年の3着内率(行の順)。
    kind: 'a1'(市場 + A1)/ 'v2'(市場 + v2 の 41 特徴)。flag_hyp を渡すと、その仮説の当てはまりの印(0/1)を列に足す。"""
    races, _k, _r = hj.build(DEV[1])
    races = [r for r in races if DEV[0] <= r.date <= DEV[1]]
    flag = defaultdict(float)
    if flag_hyp:
        for rw in rows:
            if rw[flag_hyp] is True:
                flag[(rw["race_id"], rw["i"])] = 1.0

    def X(r):
        cols = [hp.mkt_cols(r), r.a1[:, None] if kind == "a1" else r.X]
        if flag_hyp:
            cols.append(np.array([[flag[(r.race_id, i)]] for i in range(len(r.keys))]))
        return np.hstack(cols)
    pred = {}
    for y in YEARS:
        tr = [r for r in races if not r.date.startswith(y)]
        ev = [r for r in races if r.date.startswith(y)]
        m = hp.fit_cl(hp.stack(tr, [X(r) for r in tr]))
        for r, p in zip(ev, hp.top3_probs(m, [X(r) for r in ev])):
            for i in range(len(r.keys)):
                pred[(r.race_id, i)] = p[i]
    return np.array([pred[(rw["race_id"], rw["i"])] for rw in rows])


def capped(rows, hyp: str, cap: int = 3) -> list[int]:
    seen = defaultdict(int)
    keep = []
    for j, rw in enumerate(sorted(range(len(rows)), key=lambda j: rows[j]["date"])):
        r = rows[rw]
        if r[hyp] is True:
            seen[r["horse_id"]] += 1
            if seen[r["horse_id"]] > cap:
                continue
        keep.append(rw)
    return sorted(keep)


def run_dev() -> dict:
    if (OUT_DIR / "dev.json").exists():
        raise RuntimeError("dev.json が既にあります(1回だけ)")
    cnt = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    rows, _stat = rows_of()
    y = np.array([rw["top3"] for rw in rows])
    e_mkt = y - np.array([rw["exp3"] for rw in rows])
    out = {"commit": ml.git_head(), "status": cnt["status"], "results": {}}
    tested = [h for h in ("A_up", "A_down") if cnt["status"][h] == "検定する"]
    for h in ("A_up", "A_down"):
        if h not in tested:
            out["results"][h] = {"note": cnt["status"][h] + "。本物の差は計算しない"}
            continue
        res = {"market": diff_ci(rows, h, e_mkt)}
        res["by_year"] = {yy: diff_ci([rw for rw in rows if rw["date"].startswith(yy)], h,
                                      e_mkt[[j for j, rw in enumerate(rows) if rw["date"].startswith(yy)]], n_boot=0)["diff_pt"]
                          for yy in YEARS}
        for nm, (a, b) in (("前半(2021〜22)", ("2021", "2022")), ("後半(2023〜24)", ("2023", "2024"))):
            idx = [j for j, rw in enumerate(rows) if rw["date"][:4] in (a, b)]
            res[nm] = diff_ci([rows[j] for j in idx], h, e_mkt[idx], n_boot=0)["diff_pt"]
        ci = capped(rows, h)
        res["感度_1頭3回まで"] = diff_ci([rows[j] for j in ci], h, e_mkt[ci], n_boot=1000)
        res["感度_馬ごとのブロック"] = diff_ci(rows, h, e_mkt, n_boot=1000, cluster="horse")
        if h == "A_up":
            idx = [j for j, rw in enumerate(rows) if not (rw[h] is True and rw["prev_escape_win"])]
            res["感度_前走逃げ勝ちを除く(H003 との重なり)"] = diff_ci([rows[j] for j in idx], h, e_mkt[idx], n_boot=1000)
        p_a1, p_v2 = crossfit(rows, "a1"), crossfit(rows, "v2")
        res["市場 + A1(参考)"] = diff_ci(rows, h, y - p_a1)
        res["市場 + v2 の 41 特徴(採用の条件)"] = diff_ci(rows, h, y - p_v2)
        p_v2f = crossfit(rows, "v2", h)
        fl = np.array([rw[h] is True for rw in rows])
        res["予測の動き"] = {"mean_abs_dp_pt": float(np.abs(p_v2f[fl] - p_v2[fl]).mean() * 100),
                         "mean_dp_pt": float((p_v2f[fl] - p_v2[fl]).mean() * 100)}
        # 副: A_up をクラスの組み合わせで(BH、family 3 本。A_down の副は A_down が探索のため計算しない)
        if h == "A_up":
            sec = {}
            for cr, nm in ((1, "未勝利段→1勝"), (2, "1勝→2勝"), (3, "2勝→3勝")):
                idx = [j for j, rw in enumerate(rows) if rw["cur"] == cr and (rw[h] is not True or rw["prev_rank"] == cr - 1)]
                sec[nm] = diff_ci([rows[j] for j in idx], h, e_mkt[idx], n_boot=N_BOOT)
            adj = ml.bh({k: v["p_two_sided"] for k, v in sec.items()})
            for k in sec:
                sec[k]["p_bh"] = adj[k]
            res["副_クラスの組み合わせ"] = sec
        out["results"][h] = res
    # Holm(主の2本。検定しない仮説は p = 1 として数える)
    pv = {h: (out["results"][h]["market"]["p_two_sided"] if h in tested else 1.0) for h in ("A_up", "A_down")}
    ph = hp.holm(pv)
    verdict = {}
    for h in tested:
        r = out["results"][h]
        d = r["market"]["diff_pt"]
        p_holm = ph[h]
        r["market"]["p_holm"] = p_holm
        same = lambda x: x is not None and np.sign(x) == np.sign(d)  # noqa: E731
        yrs = sum(1 for v in r["by_year"].values() if same(v))
        half_ok = all(same(r[k]) and abs(r[k]) >= 0.5 * abs(d) for k in ("前半(2021〜22)", "後半(2023〜24)"))
        v2 = r["市場 + v2 の 41 特徴(採用の条件)"]
        crit = {"Holm": p_holm < 0.05, "年ごと 3 年以上同じ向き": yrs >= 3, "前半・後半とも半分以上": half_ok,
                "感度の向き": same(r["感度_1頭3回まで"]["diff_pt"]) and same(r["感度_馬ごとのブロック"]["diff_pt"]),
                "v2 に対する区間が 0 を含まない": v2["ci95_pt"][0] > 0 or v2["ci95_pt"][1] < 0,
                "v2 に対する向きが同じ": same(v2["diff_pt"]), "予測の動き 1pt 以上": r["予測の動き"]["mean_abs_dp_pt"] >= 1.0}
        r["criteria"] = crit
        verdict[h] = ("Dev を通過(OOS 2025 はユーザーの確認の後)" if all(crit.values()) else
                      "今回のデータからは、クラスの変化に市場のズレを確認できない" if not crit["Holm"] else
                      "市場に対しては差があるが、他の採用の条件を満たさない(理由は criteria)")
    out["verdict"] = verdict
    out["note"] = "差 = 当てはまる − 対照(層ごと、当てはまる数で重みづけ)、pt。Dev 2021〜2024。前走1着の馬に関わる Dev の検定の 4 回目"
    _write("dev.json", out)
    return out


def main(argv):
    if "--counts" in argv:
        res = run_counts()
    elif "--dev" in argv:
        res = run_dev()
    else:
        print(__doc__)
        return
    print(json.dumps(res, ensure_ascii=False, indent=1, default=float)[:12000])


if __name__ == "__main__":
    main(sys.argv[1:])
