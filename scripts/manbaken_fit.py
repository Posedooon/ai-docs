"""phase179: 万馬券の見込みの係数 config/manbaken.json を作る(表示だけ)。

- 中央 keiba_hist.db: 当てはめ 2020-01〜2022-12、確かめ 2023-01〜09。地方 keiba_nar.db(ばんえい 65 を除く): 当てはめ 2024-01〜2025-12、
  確かめ 2026-01〜06。上限は market_band_roi.LIMITS と同じ(取り置き・使い切り・Forward を読まない)。確定オッズ・確定の配当。
- 除外: 出走(着順・オッズのある馬)5 頭未満、1 ÷ オッズの和 < 1.05、券種(site_manbaken.BET_TYPES、11/01 から 3連複だけ)の払戻の行が無い。
- S の計算は site_manbaken.combo_probs・score(サイトと同じ 1 か所)。校正は p = σ(a + b·logit S + c·log 頭数) を当てはめの期間で最尤。
  score の scale は SCALES から当てはめの期間の対数損失で 1 つ選ぶ(確かめの期間は選ぶのに使わない)。
- 確かめ: 5 帯の実績 ÷ 見込み、対数損失(普段の割合 = 当てはめの期間の割合との比較)。
- 大・中・小の境 cuts_fit(当てはめの期間の見込みの 1/3・2/3)と、確かめの期間のその 3 帯の実績 thirds_check。
  直前の画面の節は「大」のレース。
- DB は読み取り専用。常駐が書き込む地方の DB は月ごとの短い問い合わせに分ける。
- --live(11/03、地方と中央): サイトの入力は発走前のオッズ(地方 site_signals.nar_live_odds、中央 予想の時点の発売中オッズ)で
  確定より平らなため、確定オッズの境では「大」に偏る(地方 11/1〜3 の 92 レースで見込みの平均 発走前 22.5%・確定 14.6%、
  中央 10〜11 月の 221 レースで 44.4%・30.7%)。今の表の係数のまま、発走前のオッズで計算した
  見込みの分位 LIVE の q で境 cuts_live を作り、表に書き足す(係数・cuts_fit は変えない)。読むのは発走前の出馬表のオッズだけで、
  着順・配当・確定オッズは読まない。同じ分位の境を確定オッズの当てはめの期間で作り、確かめの期間の 3 帯の実績 levels_check も書く。

使い方: uv run python scripts/manbaken_fit.py [--out config/manbaken.json] [--show]
        uv run python scripts/manbaken_fit.py --live [--live-to 2026-11-02]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

import market_band_roi
import site_manbaken as sm

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "config" / "manbaken.json"
REGIONS = {
    "jra": {"db": ROOT / "keiba_hist.db", "fit": ("2020-01-01", "2022-12-31"), "check": ("2023-01-01", "2023-09-30"), "skip_tracks": ()},
    "nar": {"db": ROOT / "keiba_nar.db", "fit": ("2024-01-01", "2025-12-31"), "check": ("2026-01-01", "2026-06-30"), "skip_tracks": ("65",)},
}
BINS = 5
SCALES = (0.0, 0.25, 0.5, 0.75, 1.0)  # site_manbaken.score の scale の候補。当てはめの期間の対数損失で 1 つ選ぶ(確かめの期間は使わない)
LIVE = {"nar": {"from": "2026-10-10", "q": (0.5, 0.85)},  # 11/03 ユーザーの決定: 大 = 上位 15%・小 = 下半分。from は発走前の出馬表を貯め始めた日
        "jra": {"from": "2026-10-01", "q": (0.5, 0.85)}}  # 11/03「おすすめで」: 中央も同じ分位。入力は予想の時点の発売中オッズ(発走の約 1 時間前)
JRA_PRED_DB = ROOT / "keiba.db"
LIVE_ODDS_TEXT = {"nar": "発走の 60 分前〜発走の最後の出馬表の単勝(site_signals.nar_live_odds)",
                  "jra": "発走前の A1 の予想のうちサイトが出す最後の 1 件の発売中オッズ(predictions.odds_json)"}


def rows_of(cfg: dict, d_from: str, d_to: str, line_yen: int, pause: float = 0.2) -> tuple[list, str | None, int]:
    """(日付, 頭数, {券種: [scale ごとの S]}, {券種: 払戻 ≥ 線}) の並びと、読んだ最大の日付、除外の数。"""
    conn = sqlite3.connect(f"file:{Path(cfg['db']).as_posix()}?mode=ro", uri=True, timeout=5)
    skip = tuple(cfg["skip_tracks"])
    out, max_date, skipped = [], None, 0
    for d0, d1 in market_band_roi.months(d_from, d_to):
        q = "SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?" + (f" AND track_code NOT IN ({','.join('?' * len(skip))})" if skip else "")
        races = dict(conn.execute(q, (d0, d1, *skip)).fetchall())
        if not races:
            continue
        odds = defaultdict(list)
        for rid, wo in conn.execute("SELECT e.race_id, e.win_odds FROM entries e JOIN races r ON r.race_id = e.race_id"
                                    " WHERE r.date BETWEEN ? AND ? AND e.finish_position IS NOT NULL AND e.win_odds > 0", (d0, d1)):
            if rid in races:
                odds[rid].append(wo)
        pay = defaultdict(dict)
        for rid, bt, yen in conn.execute("SELECT p.race_id, p.bet_type, MAX(p.payout_yen) FROM payouts p JOIN races r ON r.race_id = p.race_id"
                                         f" WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ({','.join('?' * len(sm.BET_TYPES))}) GROUP BY 1, 2",
                                         (d0, d1, *sm.BET_TYPES)):
            if rid in races and yen is not None:
                pay[rid][bt] = yen
        for rid, d in races.items():
            os_ = odds.get(rid) or []
            if (len(os_) < sm.MIN_HORSES or sum(1 / o for o in os_) < market_band_roi.MIN_OVERROUND
                    or any(bt not in pay.get(rid, {}) for bt in sm.BET_TYPES)):
                skipped += 1
                continue
            cp = sm.combo_probs(os_)
            s = {bt: [sm.score(cp[bt], bt, line_yen, sc) for sc in SCALES] for bt in sm.BET_TYPES}
            out.append((d, cp["n"], s, {bt: pay[rid][bt] >= line_yen for bt in sm.BET_TYPES}))
            max_date = max(max_date or d, d)
        time.sleep(pause)
    conn.close()
    return out, max_date, skipped


def design(rows: list, bt: str, k: int) -> np.ndarray:
    return np.array([sm.features(r[2][bt][k], r[1]) for r in rows])


def predict(w: np.ndarray, X: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-(np.column_stack([np.ones(len(X)), X]) @ w)))


def fit_logit(X: np.ndarray, y: np.ndarray, iters: int = 50) -> np.ndarray:
    A = np.column_stack([np.ones(len(X)), X])
    w = np.zeros(A.shape[1])
    for _ in range(iters):
        pr = 1 / (1 + np.exp(-(A @ w)))
        H = (A * (pr * (1 - pr))[:, None]).T @ A + 1e-6 * np.eye(A.shape[1])
        w = w + np.linalg.solve(H, A.T @ (y - pr))
    return w


def logloss(y: np.ndarray, p: np.ndarray) -> float:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def summary(y: np.ndarray, p: np.ndarray) -> dict:
    return {"n": int(len(y)), "events": int(y.sum()), "pred": round(float(p.mean()), 4),
            "act": round(float(y.mean()), 4), "ratio": round(float(y.mean() / p.mean()), 3)}


def bins(y: np.ndarray, p: np.ndarray) -> list[dict]:
    return [summary(y[ch], p[ch]) for ch in np.array_split(np.argsort(p), BINS)]


def thirds(y: np.ndarray, p: np.ndarray, cuts: list[float]) -> list[dict]:
    """境 cuts(2 つ)で分けた 3 帯(小・中・大)の実績。"""
    k = np.searchsorted(cuts, p, side="right")
    return [summary(y[k == i], p[k == i]) if (k == i).any() else {"n": 0} for i in range(3)]


def quantile_cuts(p, q) -> list[float]:
    return [round(float(np.quantile(np.asarray(p, float), x)), 4) for x in q]


def live_odds(region: str, cfg: dict, d_from: str, d_to: str) -> list[list]:
    """サイトと同じ入力のオッズ(レースごとの並び)。地方 = site_signals.nar_live_odds(予想があるレース、ばんえいを除く)、
    中央 = 発走前の予想のうちサイトが出す最後の 1 件(build_site.pre_race_history の末尾)の odds_json。"""
    if region == "jra":
        import build_site
        conn = sqlite3.connect(f"file:{JRA_PRED_DB.as_posix()}?mode=ro", uri=True, timeout=5)
        rows = [rs[-1] for rs in build_site.pre_race_history(conn, "a1:general").values()]
        conn.close()
        return [list(json.loads(p["odds_json"]).values()) for p in rows if d_from <= (p["race_date"] or "") <= d_to and p["odds_json"]]
    import site_signals
    conn = sqlite3.connect(f"file:{Path(cfg['db']).as_posix()}?mode=ro", uri=True, timeout=5)
    skip = tuple(cfg["skip_tracks"])
    q = ("SELECT race_id, MAX(post_time) FROM nar_predictions WHERE status = 'ok' AND race_date BETWEEN ? AND ?"
         + (f" AND track_code NOT IN ({','.join('?' * len(skip))})" if skip else "") + " GROUP BY race_id")
    out = [list(site_signals.nar_live_odds(conn, rid, post)[0].values()) for rid, post in conn.execute(q, (d_from, d_to, *skip)).fetchall()]
    conn.close()
    return out


def live_ps(region: str, cfg: dict, reg: dict, d_from: str, d_to: str) -> list[float]:
    """発走前のオッズ(live_odds)で計算した見込み。5 頭未満は数えない。"""
    bt = sm.BET_TYPES[0]
    out = []
    for odds in live_odds(region, cfg, d_from, d_to):
        raw = sm.raw_scores([v for v in odds if isinstance(v, (int, float)) and v > 0], reg["line_yen"], {bt: reg[bt]["scale"]})
        if raw is not None:
            out.append(sm.calibrate(reg[bt]["w"], raw[bt], raw["n"]))
    return out


def live_table(region: str, cfg: dict, reg: dict, d_to: str) -> dict:
    """reg(今の表の地域)に書き足す {"cuts_live", "live", "levels_check"}。"""
    bt, lv = sm.BET_TYPES[0], LIVE[region]
    ps = live_ps(region, cfg, reg, lv["from"], d_to)
    if not ps:
        raise SystemExit(f"{region}: 発走前のオッズのあるレースが無い")
    k = SCALES.index(reg[bt]["scale"])
    fit, _, _ = rows_of(cfg, *cfg["fit"], reg["line_yen"])
    chk, max_chk, _ = rows_of(cfg, *cfg["check"], reg["line_yen"])
    if (max_chk or "") > market_band_roi.LIMITS[region]:
        raise SystemExit(f"{region}: 上限より後の日付を読んだ")
    w = np.array(reg[bt]["w"])
    cuts_q = quantile_cuts(predict(w, design(fit, bt, k)), lv["q"])  # 確定オッズで同じ分位の境(当てはめの期間だけで決める)
    y_chk = np.array([r[3][bt] for r in chk], float)
    return {"cuts_live": quantile_cuts(ps, lv["q"]),
            "live": {"from": lv["from"], "to": d_to, "races": len(ps), "q": list(lv["q"]), "pred_mean": round(float(np.mean(ps)), 4),
                     "odds": LIVE_ODDS_TEXT[region] + "。着順・配当・確定オッズは読まない"},
            "levels_check": {"cuts_fit_q": cuts_q, "thirds": thirds(y_chk, predict(w, design(chk, bt, k)), cuts_q)}}


def region_table(region: str, cfg: dict) -> dict:
    line = sm.LINE_YEN[region]
    lim = market_band_roi.LIMITS[region]
    if cfg["check"][1] > lim:
        raise SystemExit(f"{region}: 期間の終わり {cfg['check'][1]} が上限 {lim} より後")
    fit, max_fit, skip_fit = rows_of(cfg, *cfg["fit"], line)
    chk, max_chk, skip_chk = rows_of(cfg, *cfg["check"], line)
    if (max_chk or "") > lim or (max_fit or "") > lim:
        raise SystemExit(f"{region}: 上限より後の日付を読んだ")
    tab = {"db": Path(cfg["db"]).name, "skip_tracks": list(cfg["skip_tracks"]), "line_yen": line,
           "fit": {"from": cfg["fit"][0], "to": cfg["fit"][1], "max_date": max_fit, "races": len(fit), "skipped": skip_fit},
           "check": {"from": cfg["check"][0], "to": cfg["check"][1], "max_date": max_chk, "races": len(chk), "skipped": skip_chk}}
    for bt in sm.BET_TYPES:
        y_fit = np.array([r[3][bt] for r in fit], float)
        y_chk = np.array([r[3][bt] for r in chk], float)
        cand = []
        for k, sc in enumerate(SCALES):  # scale は当てはめの期間の対数損失で選ぶ
            w = fit_logit(design(fit, bt, k), y_fit)
            cand.append((logloss(y_fit, predict(w, design(fit, bt, k))), k, sc, w))
        ll_fit, k, sc, w = min(cand, key=lambda c: c[0])
        p = predict(w, design(chk, bt, k))
        base = float(y_fit.mean())
        p_fit = predict(w, design(fit, bt, k))
        cuts = [round(float(np.quantile(p_fit, q)), 4) for q in (1 / 3, 2 / 3)]  # 境は当てはめの期間だけで決める
        tab[bt] = {"scale": sc, "w": [round(float(v), 6) for v in w], "logloss_fit_by_scale": {str(c[2]): round(c[0], 5) for c in cand},
                   "rate_fit": round(base, 4), "rate_check": round(float(y_chk.mean()), 4),
                   "logloss_base": round(logloss(y_chk, np.full(len(chk), base)), 5), "logloss_model": round(logloss(y_chk, p), 5),
                   "p_5_95": [round(float(np.percentile(p, 5)), 4), round(float(np.percentile(p, 95)), 4)],
                   "bins_check": bins(y_chk, p), "cuts_fit": cuts, "thirds_check": thirds(y_chk, p, cuts)}
    return tab


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="万馬券の見込みの係数(phase179)")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--show", action="store_true", help="サイトに出す(show=true)。付けなければ表だけ作る")
    ap.add_argument("--live", action="store_true", help="今の表に発走前のオッズの境 cuts_live を書き足す(地方、係数は変えない)")
    ap.add_argument("--live-to", default=(datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"), help="発走前のオッズを読む最後の日(既定は昨日)")
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.live:
        out = json.loads(Path(a.out).read_text(encoding="utf-8"))
        for region in LIVE:
            reg = out["regions"][region]
            reg[sm.BET_TYPES[0]].update(live_table(region, REGIONS[region], reg, a.live_to))
        out["live_made_at"] = datetime.now().isoformat(timespec="seconds")
        out["live_script_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        out["live_site_manbaken_sha256"] = hashlib.sha256(Path(sm.__file__).read_bytes()).hexdigest()
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        for region in LIVE:
            t = out["regions"][region][sm.BET_TYPES[0]]
            print(region, "cuts_live", t["cuts_live"], "live", t["live"]["races"], t["live"]["pred_mean"],
                  "cuts_fit_q", t["levels_check"]["cuts_fit_q"], [(b.get("n"), b.get("pred"), b.get("act")) for b in t["levels_check"]["thirds"]])
        return 0
    out = {"phase": "phase179", "made_at": datetime.now().isoformat(timespec="seconds"),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "site_manbaken_sha256": hashlib.sha256(Path(sm.__file__).read_bytes()).hexdigest(),
           "show": bool(a.show), "levels": list(sm.LEVELS),
           "definition": {"quantity": f"{'・'.join(sm.BET_TYPES)}の払戻(100 円あたり)が線以上になる確率", "line_yen": sm.LINE_YEN,
                          "keep": sm.KEEP, "scales": list(SCALES),
                          "model": "p = σ(a + b·logit S + c·log 頭数)、S = Σ Harville の組の確率 × σ(log(推定の配当 ÷ 線) ÷ scale)(scale 0 は線で切る)",
                          "odds": "確定オッズ・確定の配当", "exclude": f"出走 {sm.MIN_HORSES} 頭未満・1/オッズの和 < {market_band_roi.MIN_OVERROUND}・{'・'.join(sm.BET_TYPES)}の払戻なし",
                          "note": "表示だけ。買い目・判定・集計には使わない"},
           "regions": {}}
    for region, cfg in REGIONS.items():
        out["regions"][region] = region_table(region, cfg)
    out["seconds"] = round(time.time() - t0, 1)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for region, r in out["regions"].items():
        print(region, "fit", r["fit"]["races"], "check", r["check"]["races"])
        for bt in sm.BET_TYPES:
            t = r[bt]
            print(f"  {bt} scale {t['scale']} rate {t['rate_fit']}/{t['rate_check']} ll {t['logloss_base']}->{t['logloss_model']} "
                  f"ratio {[b['ratio'] for b in t['bins_check']]}")
            print(f"  cuts {t['cuts_fit']} thirds {[(b.get('n'), b.get('pred'), b.get('act')) for b in t['thirds_check']]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
