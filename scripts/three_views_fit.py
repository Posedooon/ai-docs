"""phase277 適性の点の係数の当てはめ(1 回だけ)と、過去の開催日の出馬表での check-day(設計 reports/phase277_three_views_tag_design.md v1.3 1.2・2 章)。

  uv run python scripts/three_views_fit.py fit                          1 回だけ → config/three_views_model.json
                                                                          (係数のファイルがあれば止まる・台帳に開始の行が 1 件でなければ止まる・
                                                                          道具がコミットされていなければ止まる・収束しなければ書かずに止まる)
  uv run python scripts/three_views_fit.py check-day 2026-11-08 [...]   過去の開催日の出馬表で、適性の列を作れたレース数と理由・馬場状態の出どころ
                                                                          (何も書かない。結果とは合わせない。当日と後の日は止まる)

- fit の行: 2021-01-01〜2024-12-31 の中央の芝・ダートの中止でないレースのうち、出走 5 頭以上のレースの出走馬(取消・除外を除く)で
  馬の ID があるもの。y = 着順 3 以内(中止・失格は 0)。列は phase275 の load_jv → c_runs → build_c のまま(過去走は 2020-01 から)、
  当てはめは fit_c をそのまま呼ぶ(列を標準化した 3着内のロジスティック、C = 1.0)。
- 当たり具合の数字は出さない。読むのは keiba_jv.db だけ(オッズの DB は開かない)。2025-01-01 以降は読まない(load_jv の上限)。
- このファイルだけ sklearn を読む(fit_c の中)。本番の経路(site_three_views.py)は読まない。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import warnings
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase275_three_views as p  # noqa: E402  (列と当てはめの関数。呼ぶだけ)
import site_three_views as stv  # noqa: E402  (本番の材料の作り。呼ぶだけ)
import yosou3_features as yf  # noqa: E402

THIS = Path(__file__).resolve()
OUT = ROOT / "config" / "three_views_model.json"
LEDGER = p.LEDGER
LEDGER_MARK = "phase277 適性の係数の当てはめの開始の行"
FIT = ("2021-01-01", "2024-12-31")
DEPS = ("scripts/three_views_fit.py", "scripts/phase275_three_views.py", "scripts/yosou3_features.py", "scripts/yosou3_model.py")
assert LEDGER_MARK not in p.LEDGER_MARK and p.LEDGER_MARK not in LEDGER_MARK


# ---- 守り ------------------------------------------------------------------------------------------
def guard_fit(out: Path = OUT, ledger: Path = LEDGER) -> None:
    """当てはめの前の守り: 係数のファイルが無い・台帳に開始の行がちょうど 1 件・道具がコミット済みで変更なし。"""
    if Path(out).exists():
        raise SystemExit(f"係数のファイルがある({out})。当てはめは 1 回だけ")
    text = Path(ledger).read_text(encoding="utf-8") if Path(ledger).exists() else ""
    n = text.count(LEDGER_MARK)
    if n != 1:
        raise SystemExit(f"台帳に「{LEDGER_MARK}」が {n} 件(1 件のときだけ当てはめる)")
    tracked = subprocess.run(["git", "ls-files", "--", *DEPS], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if sorted(tracked) != sorted(DEPS):
        raise SystemExit(f"コミットされていない道具がある: {sorted(set(DEPS) - set(tracked))}")
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *DEPS], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit(f"コミットしていない変更がある:\n{dirty}")


# ---- 当てはめの行 -------------------------------------------------------------------------------------
def fit_rows(jv: "p.JV", c0: dict) -> tuple[np.ndarray, np.ndarray, list[str], dict]:
    """(X = C0 の 9 列, y = 3着内, 鍵 = race_id + 馬番, 件数)。行の決めは設計 1.2(v1.3)。"""
    X, y, keys = [], [], []
    drop: Counter = Counter()
    races = 0
    for rid, r in sorted(jv.races.items(), key=lambda kv: (kv[1]["date"], kv[0])):
        if not (FIT[0] <= r["date"] <= FIT[1]):
            continue
        if r["cancelled"]:
            drop["中止"] += 1
            continue
        ents = jv.entries.get(rid, {})
        started = [n for n, e in sorted(ents.items()) if e["started"]]
        if len(started) < p.MIN_RUNNERS:
            drop["出走5頭未満"] += 1
            continue
        races += 1
        for n in started:
            e = ents[n]
            if not e["hid"]:
                drop["馬のIDなし(頭)"] += 1
                continue
            X.append(c0[(rid, n)])
            y.append(1.0 if (e["fin"] is not None and e["fin"] <= 3) else 0.0)
            keys.append(f"{rid}{n:02d}")
    return np.array(X, dtype=float), np.array(y, dtype=float), keys, {"races": races, "rows": len(y), "dropped": dict(drop)}


def fit_coef(X: np.ndarray, y: np.ndarray) -> tuple:
    """phase275 の fit_c をそのまま呼ぶ。収束の警告が出たら書かずに止まる。"""
    from sklearn.exceptions import ConvergenceWarning

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always", ConvergenceWarning)
        fit = p.fit_c({"X": X}, np.ones(len(y), dtype=bool), y, X.shape[1])
    if any(issubclass(x.category, ConvergenceWarning) for x in w):
        raise SystemExit("適性の係数の当てはめが収束しない(ConvergenceWarning)。係数のファイルは書かない")
    return fit


def cmd_fit() -> None:
    guard_fit()
    t0 = time.time()
    jv = p.load_jv(p.LOAD_HI)
    c0 = p.build_c(p.c_runs(jv), jv.parents)
    X, y, keys, info = fit_rows(jv, c0)
    mu, sd, coef, b = fit_coef(X, y)
    art = {"cols": list(p.C0_COLS), "mu": [float(v) for v in mu], "sd": [float(v) for v in sd], "coef": [float(v) for v in coef],
           "intercept": float(b), "C": p.C_REG, "fit_window": list(FIT), "hist_from": p.HIST_FROM, **info,
           "fn_sha256": p.sha_file(p.THIS), "deps_sha256": {d: p.sha_file(ROOT / d) for d in DEPS},
           "input_sha256": {"X": p.sha_arr(X), "y": p.sha_arr(y), "keys": p.sha_lines(keys)}, "db": jv.db,
           "made_at": datetime.now().isoformat(timespec="seconds"), "runtime_sec": round(time.time() - t0, 1),
           "note": "当てはめるだけ(当たり具合の数字は出さない)。設計 reports/phase277_three_views_tag_design.md 1.2"}
    OUT.write_text(json.dumps(art, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    p.log(f"書いた: {OUT}(行 {info['rows']}・レース {info['races']}・{art['runtime_sec']} 秒)")


# ---- check-day ---------------------------------------------------------------------------------------
def _page_meta(rid: str) -> dict:
    """予想のページ(viz/predict_<rid>.html)の中身(馬場状態の 2 つ目の出どころ)。無ければ空。"""
    path = ROOT / "viz" / f"predict_{rid}.html"
    try:
        return {"replay_html": path.read_text(encoding="utf-8")}
    except OSError:
        return {}


def check_day(D: str, cfg: dict, art: dict | None, today: str | None = None) -> dict:
    """過去の開催日 D の出馬表で、適性の列を作れたレース数と理由(結果とは合わせない。何も書かない)。"""
    import site_shape

    today = today or datetime.now(stv.JST).date().isoformat()
    if D >= today:
        raise SystemExit(f"check-day は過去の開催日だけ({D} は今日か後の日)")
    yf.check_lock()
    t0 = time.time()
    src = stv.day_sources(D, cfg, save_ped=False)
    f = stv.build_day(D, **src)
    ped = src["ped"] or {}
    out = {"date": D, "guard": f["guard"], "own_from": f["own_from"], "ped_window": f["ped_window"], "ped_rows": ped.get("rows"),
           "ped_max_date": ped.get("max_date"), "card_races": len(src["card"]), "counts": f.get("counts"), "races_ok": 0,
           "why": Counter(), "going_races": 0, "going_page": 0, "going_none": 0, "c_races": None}
    if f["guard"]:
        out["why"] = {f["guard"]: len(src["card"])}
        return out
    c_ok = 0
    for rid, r in sorted(f["races"].items()):
        w = None
        if r["no_hid"]:
            w = "馬の ID の無い馬がいる"
        elif len(r["horses"]) < p.MIN_RUNNERS:
            w = "馬が 5 頭未満"
        if w:
            out["why"][w] += 1
            continue
        out["races_ok"] += 1
        meta = _page_meta(rid)
        g, gsrc = stv.race_going({"rid": rid, "meta": meta})
        out["going_races"] += int(gsrc == "races")
        out["going_page"] += int(bool(p.going3(site_shape.replay_race(meta).get("going"))))
        out["going_none"] += int(g is None)
        if art is not None:
            mu, sd, coef = (np.asarray(art[k], dtype=float) for k in ("mu", "sd", "coef"))
            ok = True
            for h in r["horses"].values():
                x = np.array([float(h["going"][g]) if g else 0.0] + [float(v) for v in h["cols"]])
                ok &= bool(np.isfinite(((x - mu) / sd) @ coef + float(art["intercept"])))
            c_ok += int(ok)
    out["why"] = dict(out["why"])
    out["c_races"] = c_ok if art is not None else "係数のファイルがまだ無い(列だけ)"
    out["note"] = "過去の日の馬場状態は結果の後の値(発走前に入るかは開催日に数える。設計 2 章 4)"
    out["runtime_sec"] = round(time.time() - t0, 1)
    return out


def cmd_check_day(dates: list[str]) -> None:
    cfg = stv.load_config()
    art = stv.load_model() if OUT.exists() else None
    print(json.dumps([check_day(D, cfg, art) for D in dates], ensure_ascii=False, indent=1))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fit")
    c = sub.add_parser("check-day")
    c.add_argument("dates", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "fit":
        cmd_fit()
    else:
        cmd_check_day(a.dates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
