"""H013 出走馬全体の脚質の構成からペースの偏りを予測できるか(reports/phase47_h013_field_style_pace_design.md v2、8章を優先)。
読み取りのみ・ネットワークなし。

- 目的変数: 実際のペース pace_z(pace.race_pace_z、1200m 以上・コース別の累積 30 件以上)。
- B0 = pressure_z + 頭数帯 + コース区分(芝ダ × 距離帯)+ 馬場状態 + クラス帯 + 2歳戦の印(線形回帰)。
- Q1a(H009 P1 の時間外の再試): B0 vs B0 + EP_race。Q1b(新規・主): B0 + EP_race vs B1(+ n_front・share_front・sd_front5・p_max・p_gap)。
  Q1a(5%)が通ったときだけ Q1b(5%)を見る固定の順序。判定は 2025 で1回だけ(ユーザーの確認の後)。

使い方:
  python scripts/h013_field_style_pace.py --counts   件数・品質・安定性(Dev の年を1つずつ残す見込み)・検出力。2025 は件数と特徴の分布だけ見て、
                                                     2025 の pace_z の値は読まない
  python scripts/h013_field_style_pace.py --judge    2025 の判定(1回だけ。judge.json があれば止まる。Q1a が通ったときだけ Q1b)
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402
import h011_class_change as hc  # noqa: E402
import horse_aptitude as ha  # noqa: E402
from fade_check import materialize  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.pace import FRONT_THRESHOLD  # noqa: E402

DEV = ("2021-01-01", "2024-12-31")
DEV_YEARS = ("2021", "2022", "2023", "2024")
JUDGE = ("2025-01-01", "2025-12-31")
LAST_ALLOWED = "2025-12-31"  # 2026-01〜09 は v3 の最終の検証のために読まない
OUT_DIR = ROOT / "reports" / "phase47_logs"
CACHE_DIR = ROOT / "data" / "cache"
P37 = ROOT / "reports" / "phase37_logs" / "dev.json"

N_FRONT5 = 5
N_BOOT = 10_000
DR2_TARGET = 0.01
POWER_MIN = 0.5
POWER_WARN = 0.8
MIN_JUDGE_RACES = 1000
Z975 = 1.959963984540054
COMP_NAMES = ("n_front", "share_front", "sd_front5", "p_max", "p_gap")


# ---- 部品(テストあり) -------------------------------------------------------------
def composition(adj_pos3, p) -> dict:
    """出走馬全体の構成の特徴(レースの前の情報だけ)。adj_pos3 は 0 = 先頭、p は逃げる確率。"""
    a = np.sort(np.asarray(adj_pos3, float))
    pv = np.sort(np.asarray(p, float))[::-1]
    n = len(a)
    nf = int((a <= FRONT_THRESHOLD).sum())
    return {"n_front": float(nf), "share_front": nf / n, "sd_front5": float(np.std(a[:N_FRONT5])),
            "EP_race": float(pv.sum() - pv[0]), "p_max": float(pv[0]), "p_gap": float(pv[0] - pv[1]) if n >= 2 else float(pv[0])}


def going_band(tc: str | None) -> int:
    """0 良(欠けも良に寄せる)、1 稍重、2 重・不良。"""
    return 2 if tc in ("重", "不良") else (1 if tc == "稍重" else 0)


def class_band(conditions: str | None, name: str | None) -> int:
    """0 未勝利段、1 1〜3勝、2 オープン(phase46 の作り直したクラスの判定)。"""
    r = hc.class_rank(conditions, name)
    return 0 if r == 0 else (2 if r == hc.OPEN else 1)


def b_design(rows: list, kind: str) -> np.ndarray:
    """kind: 'B0' / 'B0E'(+ EP_race)/ 'B1'(+ EP_race + 構成の5つ)。"""
    X = []
    for r in rows:
        db = 0 if r["distance"] <= 1400 else (1 if r["distance"] <= 1800 else 2)
        turf = r["surface"] == "芝"
        course = [turf and db == 1, turf and db == 2, not turf and db == 0, not turf and db == 1, not turf and db == 2]
        x = [1.0, r["pressure_z"], 11 <= r["head"] <= 14, r["head"] >= 15, *course,
             r["going"] == 1, r["going"] == 2, r["cls"] == 1, r["cls"] == 2, r["two_yo"]]
        if kind in ("B0E", "B1"):
            x.append(r["comp"]["EP_race"])
        if kind == "B1":
            x.extend(r["comp"][nm] for nm in COMP_NAMES)
        X.append([float(v) for v in x])
    return np.array(X)


def ols_fit(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.linalg.solve(X.T @ X + np.eye(X.shape[1]) * 1e-8, X.T @ y)


def sq_gain(train: list, test: list, k0: str, k1: str) -> np.ndarray:
    """test のレースごとの二乗誤差の差 (k0 − k1)。正 = k1 が良い。"""
    ytr = np.array([r["pace_z"] for r in train])
    yte = np.array([r["pace_z"] for r in test])
    e0 = yte - b_design(test, k0) @ ols_fit(b_design(train, k0), ytr)
    e1 = yte - b_design(test, k1) @ ols_fit(b_design(train, k1), ytr)
    return e0 ** 2 - e1 ** 2


def power_two_sided(delta: float, se: float) -> float:
    from scipy.stats import norm as _n
    return float(_n.cdf(delta / se - Z975) + _n.cdf(-delta / se - Z975))


# ---- データを作る -------------------------------------------------------------------
def build(end: str = LAST_ALLOWED, refresh: bool = False) -> list[dict]:
    """h009 の build と同じ対象(新馬・障害・直線を除く、頭数 5 以上、過去走 2 走以上の馬が 6 割以上、市場の値がそろう)。
    行はレース単位。履歴は日の終わりにまとめて更新する(同じ日の他のレースの結果は使わない)。"""
    if end > LAST_ALLOWED:
        raise RuntimeError("2026 は読まない(v3 の最終の検証の期間)")
    cache = CACHE_DIR / f"phase47_rows_{end}.pkl"
    if cache.exists() and not refresh:
        return pickle.loads(cache.read_bytes())
    conn = materialize(end=end)
    hr = ha.load_races(conn, end=end)
    ha.market(hr, fit_period=hp.DEV, fixed=json.loads(P37.read_text(encoding="utf-8"))["market"])
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    meta = {rid: (d, tr, sf, dist, dr, cond, name) for rid, d, tr, sf, dist, dr, cond, name in conn.execute(
        "SELECT race_id, date, track_code, surface, distance_m, direction, conditions, race_name FROM races")}
    going = dict(conn.execute("SELECT race_id, track_condition FROM races"))
    hist = m2.HorseHistoryV2()
    esc = hp.EscapeState()
    dated = m2._races_by_date(conn)
    from datetime import date as _date
    start = _date.fromisoformat(dated[0][0])
    out: list[dict] = []
    for d, race_ids in dated:
        loaded = []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
        in_window = (_date.fromisoformat(d) - start).days >= m2.WARMUP_DAYS
        for rid, race, all_entries, all_keys in loaded:
            if d < DEV[0] or not in_window:
                continue
            row = _make_row(rid, d, race, all_entries, all_keys, meta, going, mk, hist, esc)
            if row is not None:
                out.append(row)
        hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
        esc.update_day(hp._escape_recs(loaded, meta, mk))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(pickle.dumps(out))
    return out


def _make_row(rid, d, race, all_entries, all_keys, meta, going, mk, hist, esc) -> dict | None:
    _d, tr, sf, dist, dr, cond, name = meta[rid]
    if m2.is_jump_race(cond) or m2.is_debut_race(cond) or "新馬" in (name or "") or sf not in ("芝", "ダート"):
        return None
    if hp.straight_race(tr, sf, dist, dr):
        return None
    runners, _ = m2.split_runners(all_entries)
    keys = [k for k, e in zip(all_keys, all_entries) if e in runners]
    if len(runners) < hp.MIN_RUNNERS or len(set(keys)) != len(keys) or not all(e.get("horse_number") for e in runners):
        return None
    finish = [e.get("finish_position") or m2.DNF_POSITION for e in runners]
    if finish.count(1) != 1:
        return None
    m = mk.get(rid)
    if m is None or set(m) != set(keys):
        return None
    hs = [esc.horse(k, d, ks=(hp.K_SHRINK,)) for k in keys]
    if sum(h["hist2"] for h in hs) / len(hs) < hp.MIN_HIST_SHARE:
        return None
    runs_list = [[r for r in hist.runs.get(k, []) if r.date < d] for k in keys]
    ex = hist.pace.expectations(race, runners, runs_list)
    return {"race_id": rid, "date": d, "surface": sf, "distance": dist, "head": len(keys),
            "going": going_band(going.get(rid)), "going_missing": going.get(rid) is None,
            "cls": class_band(cond, name), "two_yo": hc.age_cond(cond) == "2歳",
            "pressure_z": float(hist.pace.pressure_z(ex.pressure)), "pace_z": hist.pace.race_pace_z(race, runners)[1],
            "comp": composition(ex.adj_pos3, [h["p"] for h in hs]), "n_hist0": sum(1 for h in ex.has_history if not h)}


# ---- counts --------------------------------------------------------------------------
def _year(r) -> str:
    return r["date"][:4]


def _desc(v) -> dict:
    v = np.asarray(v, float)
    return {"mean": float(v.mean()), "sd": float(v.std()), "p10": float(np.quantile(v, 0.1)), "p90": float(np.quantile(v, 0.9))}


def _vif(X: np.ndarray, names: list[str]) -> dict:
    out = {}
    for j in range(1, X.shape[1]):
        o = np.delete(X, j, 1)
        b = ols_fit(o, X[:, j])
        r = X[:, j] - o @ b
        ss = ((X[:, j] - X[:, j].mean()) ** 2).sum()
        out[names[j]] = float(ss / max((r ** 2).sum(), 1e-12))
    return out


def _block_se(d: np.ndarray, dates: list[str], seed: int = 0, n_boot: int = 2000) -> float:
    blocks, nb = hp.day_blocks(dates)
    s, c = np.zeros(nb), np.zeros(nb)
    np.add.at(s, blocks, d)
    np.add.at(c, blocks, 1.0)
    rng = np.random.default_rng(seed)
    bs = np.concatenate([(w @ s) / (w @ c) for w in hp.boot_counts(nb, rng, n_boot)])
    return float(bs.std())


def run_counts() -> dict:
    rows = build()
    if any(r["date"] > LAST_ALLOWED for r in rows):
        raise RuntimeError("2026 の行がある")
    dev = [r for r in rows if DEV[0] <= r["date"] <= DEV[1]]
    j25 = [r for r in rows if JUDGE[0] <= r["date"] <= JUDGE[1]]
    out: dict = {"note": "2025 は件数と特徴の分布だけ。2025 の pace_z の値(平均・分散・誤差)は読んでいない。"}

    # 件数・品質
    per_year = {}
    for y in (*DEV_YEARS, "2025"):
        ry = [r for r in rows if _year(r) == y]
        pz = [r for r in ry if r["pace_z"] is not None]
        e = {"races": len(ry), "races_with_pace_z": len(pz), "pace_z_missing_share": 1 - len(pz) / max(len(ry), 1),
             "days_with_pace_z": len({r["date"] for r in pz}),
             "going_missing": sum(r["going_missing"] for r in ry),
             "going_share": [sum(r["going"] == g for r in pz) / max(len(pz), 1) for g in (0, 1, 2)],
             "class_share": [sum(r["cls"] == c for r in pz) / max(len(pz), 1) for c in (0, 1, 2)],
             "two_yo_share": sum(r["two_yo"] for r in pz) / max(len(pz), 1),
             "no_history_runner_share": sum(r["n_hist0"] for r in pz) / max(sum(r["head"] for r in pz), 1),
             "pressure_z": _desc([r["pressure_z"] for r in pz]),
             "features": {nm: _desc([r["comp"][nm] for r in pz]) for nm in ("EP_race", *COMP_NAMES)}}
        if y != "2025":
            e["pace_z"] = _desc([r["pace_z"] for r in pz])
        per_year[y] = e
    out["per_year"] = per_year
    n25 = per_year["2025"]["races_with_pace_z"]
    out["judge_races_ok"] = n25 >= MIN_JUDGE_RACES

    dpz = [r for r in dev if r["pace_z"] is not None]
    X1 = b_design(dpz, "B1")
    names = ["const", "pressure_z", "head11_14", "head15", "c1", "c2", "c3", "c4", "c5", "going1", "going2", "cls1", "cls2",
             "two_yo", "EP_race", *COMP_NAMES]
    out["vif_dev_B1"] = _vif(X1, names)
    cm = np.corrcoef(np.column_stack([[r["pressure_z"] for r in dpz]] + [[r["comp"][nm] for r in dpz] for nm in ("EP_race", *COMP_NAMES)]).T)
    out["corr_dev"] = {"names": ["pressure_z", "EP_race", *COMP_NAMES], "matrix": np.round(cm, 3).tolist()}

    # 安定性・見込み: Dev の年を1つずつ残す当てはめ(Q1a は H009 P1 で見ている。Q1b の特徴は Dev で初めて見る = 探索、判定に使わない)
    loyo, se_scaled = {}, {"Q1a": [], "Q1b": []}
    for y in DEV_YEARS:
        te = [r for r in dpz if _year(r) == y]
        tr = [r for r in dpz if _year(r) != y]
        var_y = float(np.var([r["pace_z"] for r in te]))
        e = {"n": len(te), "var_pace_z": var_y}
        for q, (k0, k1) in (("Q1a", ("B0", "B0E")), ("Q1b", ("B0E", "B1"))):
            d = sq_gain(tr, te, k0, k1)
            se = _block_se(d, [r["date"] for r in te])
            e[q] = {"mse_diff": float(d.mean()), "dR2": float(d.mean() / var_y), "se_block": se}
            se_scaled[q].append(se * math.sqrt(len(te) / n25))
        loyo[y] = e
    out["loyo_dev"] = loyo
    out["loyo_note"] = "Q1a は H009 P1(Dev)で見た内容の繰り返し。Q1b は Dev で初めて見る(事前に許した探索。判定・基準の変更には使わない)"

    # 検出力: 2025 の件数に縮めた標準誤差(Dev の各年の平均)で、ΔR² = 0.01 に当たる二乗誤差の差を両側 5% で見つける確率。
    # 分散は Dev の pace_z(2025 は見ない)。
    var_dev = float(np.var([r["pace_z"] for r in dpz]))
    delta = DR2_TARGET * var_dev
    pw = {}
    for q in ("Q1a", "Q1b"):
        se = float(np.mean(se_scaled[q]))
        p = power_two_sided(delta, se)
        pw[q] = {"se_2025": se, "se_by_year": se_scaled[q], "target_mse_diff": delta, "power": p,
                 "power_min_se_year": power_two_sided(delta, max(se_scaled[q]))}
    out["power"] = pw
    out["var_pace_z_dev"] = var_dev
    out["power_note"] = ("Dev の各年で開催日ブロック 2,000 回の標準誤差を、2025 の pace_z のあるレース数に合わせて √(n_年/n_2025) で縮めた。"
                         "効果を入れた分の分散の増えは含まない(design 8.6 の方法)。")
    p1b = pw["Q1b"]["power"]
    if not out["judge_races_ok"]:
        out["decision"] = "判定不能(2025 の pace_z のあるレースが 1,000 未満)"
    elif p1b < POWER_MIN:
        out["decision"] = "探索(Q1b の検出力が 50% 未満。2025 は使わない)"
    elif p1b < POWER_WARN:
        out["decision"] = "検定できる(Q1b の検出力 50〜80%: 判定不能になり得る)。2025 の判定はユーザーの確認の後"
    else:
        out["decision"] = "検定できる(Q1b の検出力 80% 以上)。2025 の判定はユーザーの確認の後"
    return out


# ---- judge(2025、1回だけ) -----------------------------------------------------------
def _pred(train: list, test: list, kind: str) -> np.ndarray:
    return b_design(test, kind) @ ols_fit(b_design(train, kind), np.array([r["pace_z"] for r in train]))


def _ci(d: np.ndarray, dates: list[str], seed: int = 0, n_boot: int = N_BOOT) -> dict:
    """レースごとの値の平均の開催日ブロックのブートストラップ(95% 区間・両側 p)。"""
    blocks, nb = hp.day_blocks(dates)
    s, c = np.zeros(nb), np.zeros(nb)
    np.add.at(s, blocks, d)
    np.add.at(c, blocks, 1.0)
    rng = np.random.default_rng(seed)
    bs = np.concatenate([(w @ s) / (w @ c) for w in hp.boot_counts(nb, rng, n_boot)])
    return {"est": float(d.mean()), "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))],
            "p_two_sided": float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean())))}


def _tercile_agree(pred: np.ndarray, y: np.ndarray) -> float:
    lab = lambda v: np.searchsorted(np.quantile(v, [1 / 3, 2 / 3]), v, side="right")  # noqa: E731
    return float((lab(pred) == lab(y)).mean())


def _model_stats(pred: np.ndarray, y: np.ndarray) -> dict:
    from scipy.stats import spearmanr
    pc = pred - pred.mean()
    slope = float((pc * (y - y.mean())).sum() / max((pc ** 2).sum(), 1e-12))
    return {"mse": float(((y - pred) ** 2).mean()), "mae": float(np.abs(y - pred).mean()), "corr": float(np.corrcoef(pred, y)[0, 1]),
            "spearman": float(spearmanr(pred, y)[0]), "tercile_agree": _tercile_agree(pred, y),
            "calib_slope": slope, "mean_bias": float((y - pred).mean())}


def _compare(train: list, test: list, k0: str, k1: str, var_y: float) -> dict:
    y = np.array([r["pace_z"] for r in test])
    dates = [r["date"] for r in test]
    p0, p1 = _pred(train, test, k0), _pred(train, test, k1)
    d = (y - p0) ** 2 - (y - p1) ** 2
    main = _ci(d, dates)
    yc = np.clip(y, -3, 3)
    return {"models": [k0, k1], "mse_diff": main, "dR2": main["est"] / var_y,
            "dR2_ci95": [v / var_y for v in main["ci95"]],
            "mae_diff": _ci(np.abs(y - p0) - np.abs(y - p1), dates, n_boot=2000)["est"],
            "clip3_mse_diff": _ci((yc - p0) ** 2 - (yc - p1) ** 2, dates, n_boot=2000),
            k0: _model_stats(p0, y), k1: _model_stats(p1, y)}


def run_judge() -> dict:
    if (OUT_DIR / "judge.json").exists():
        raise SystemExit("judge.json がある: 2025 の判定は1回だけ")
    # 判定の分かれ目は judge_verdict に分けてテストする
    counts = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))
    if not counts["decision"].startswith("検定できる"):
        raise SystemExit(f"counts の判定が検定できるでない: {counts['decision']}")
    if (OUT_DIR / "judge_started.json").exists():
        raise SystemExit("judge_started.json がある: 2025 の判定は1回だけ(途中で落ちた場合もユーザーに確認)")
    rows = build()
    if any(r["date"] > LAST_ALLOWED for r in rows):
        raise RuntimeError("2026 の行がある")
    tr = [r for r in rows if DEV[0] <= r["date"] <= DEV[1] and r["pace_z"] is not None]
    te = [r for r in rows if JUDGE[0] <= r["date"] <= JUDGE[1] and r["pace_z"] is not None]
    n25 = counts.get("per_year", {}).get("2025", {})
    if n25 and (len(te) != n25["races_with_pace_z"] or len({r["date"] for r in te}) != n25["days_with_pace_z"]):
        raise SystemExit("2025 の行が counts と一致しない")
    import hashlib
    import subprocess
    prov = {"git_head": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()}
    cache = CACHE_DIR / f"phase47_rows_{LAST_ALLOWED}.pkl"
    if cache.exists():
        prov["cache_sha256"] = hashlib.sha256(cache.read_bytes()).hexdigest()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "judge_started.json").write_text(json.dumps(prov, ensure_ascii=False), encoding="utf-8")
    tr_alt = [r for r in tr if r["date"] >= "2022-01-01"]
    y = np.array([r["pace_z"] for r in te])
    var_y = float(np.var(y))  # 2025 の SST / n
    out: dict = {"provenance": prov, "n_train": len(tr), "n_judge": len(te), "judge_days": len({r["date"] for r in te}), "var_pace_z_2025": var_y,
                 "rule": "Q1a: 二乗誤差の差の 95% 区間の下限 > 0 で通過 → 通ったときだけ Q1b: 下限 > 0 かつ ΔR²(点推定)≥ 0.01 で採用"}
    q1a = _compare(tr, te, "B0", "B0E", var_y)
    q1a["sens_train_2022_2024"] = _compare(tr_alt, te, "B0", "B0E", var_y)["mse_diff"]
    out["Q1a"] = q1a
    a_pass = q1a["mse_diff"]["ci95"][0] > 0
    out["Q1a_pass"] = a_pass
    if not a_pass:
        out["Q1b"] = "実行しない(Q1a が通らない。固定の順序)"
        out["verdict"] = "Q1a 不通過: H009 P1 の時間外の再試は確認できない。Q1b は実行しない"
        return out
    q1b = _compare(tr, te, "B0E", "B1", var_y)
    q1b["sens_train_2022_2024"] = _compare(tr_alt, te, "B0E", "B1", var_y)["mse_diff"]
    out["Q1b"] = q1b
    out["Q1b_ci_excludes_0"], out["Q1b_dR2_ok"], out["verdict"] = judge_verdict(q1b)
    return out


def judge_verdict(q1b: dict) -> tuple[bool, bool, str]:
    b_ci = q1b["mse_diff"]["ci95"][0] > 0
    b_eff = q1b["dR2"] >= DR2_TARGET
    if b_ci and b_eff:
        v = "Q1a 通過・Q1b 採用: 構成の特徴は表示のペースの予想を替える候補(Forward で向きを確かめてから)"
    elif b_ci:
        v = "Q1a 通過・Q1b 不採用(区間は 0 を含まないが ΔR² が 0.01 に届かない)"
    else:
        v = "Q1a 通過・Q1b 不通過: 逃げ候補の情報(EP_race)は再試で確認、新しい5つの特徴の増分は確認できない"
    return b_ci, b_eff, v


def _write(name, obj):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv):
    if "--counts" in argv:
        res = run_counts()
        _write("counts.json", res)
        print(json.dumps({k: res[k] for k in ("power", "decision", "judge_races_ok")}, ensure_ascii=False, indent=1))
    elif "--judge" in argv:
        res = run_judge()
        _write("judge.json", res)
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(__doc__)


if __name__ == "__main__":
    import h013_field_style_pace as _self  # noqa: E402  pickle が __main__ でなくモジュール名で保存されるように
    _self.main(sys.argv[1:])
