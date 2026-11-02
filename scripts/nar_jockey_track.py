"""phase189 地方の場ごとの騎手: 勝率と「人気(オッズ)の見込みより 3着内に持ってくるか」の記述(報告 reports/phase189_nar_jockey_track.md)。

- keiba_nar.db を読み取りのみ。期間 2023-10-01〜2026-06-30(地方 2026-07〜09 は取り置きなので読まない。10 月以降も使わない)。帯広(65)は除く。
- 見込み: 確定単勝オッズ → レース内で正規化した勝率 → Harville の3着内率 → 場ごと・頭数の区分つきのロジスティック補正(logit とその 2 乗)。
- 超過 = 実際 − 補正後の見込み(場の平均は 0 になるので「同じ場の他の騎手との相対」)。経験ベイズで縮めた値も出す。
- 前半 2023-10〜2025-02 / 後半 2025-03〜2026-06 に分け、向きがそろうかと騎手の差の再現の度合い(相関)を見る。

使い方: uv run python scripts/nar_jockey_track.py
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
NAR_DB = ROOT / "keiba_nar.db"
OUT_DIR = ROOT / "reports" / "phase189_logs"
FROM, TO = "2023-10-01", "2026-06-30"
SPLIT = "2025-03-01"
TRACK = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
         "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}
CONFIG = ROOT / "config" / "nar_jockey_track.json"  # 札(設計 reports/phase189_nar_jockey_tag_design.md)
MIN_CELL = 100
MIN_WIN_TABLE = 200
MIN_EX_TABLE = 300
MIN_HALF = 150
TAG_TH = 0.010  # 縮めた3着内の超過がこれ以上(以下)で札


def harville_top3(q: np.ndarray) -> np.ndarray:
    a = q[:, None] * q[None, :] / np.clip(1 - q[:, None], 1e-9, None)  # a[j,i] = P(j 1着, i 2着)
    np.fill_diagonal(a, 0)
    rem = 1 - q[:, None] - q[None, :]
    b = np.where(rem > 1e-9, a / np.clip(rem, 1e-9, None), 0.0)
    np.fill_diagonal(b, 0)
    p3 = q * (b.sum() - b.sum(1) - b.sum(0))  # j・k のどちらかが i の項を除く
    return np.clip(q + a.sum(0) + p3, 0, 1)


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def fit_logistic(X, y, iters=50):
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        H = X.T @ (X * (p * (1 - p))[:, None]) + 1e-6 * np.eye(X.shape[1])
        step = np.linalg.solve(H, X.T @ (y - p))
        w += step
        if np.abs(step).max() < 1e-8:
            break
    return w


def clean_name(s: str) -> str:
    return re.sub(r"^[▲△☆◇★]+", "", s or "")


def load():
    c = sqlite3.connect(f"file:{NAR_DB}?mode=ro", uri=True)
    races = {rid: (d, tc) for rid, d, tc in c.execute(
        "select race_id, date, track_code from races where date between ? and ? and track_code <> '65'", (FROM, TO))}
    place = defaultdict(dict)
    for rid, comb, yen in c.execute("select race_id, combination, payout_yen from payouts where bet_type='複勝'"):
        if rid in races:
            place[rid][comb] = yen
    by_race = defaultdict(list)
    for rid, num, jid, jname, fin, odds in c.execute(
            "select race_id, horse_number, jockey_id, jockey_name, finish_position, win_odds from entries"):
        if rid in races and odds and odds > 0:  # 取消(オッズ無し)は除く。中止は 3着外
            by_race[rid].append((num, jid, jname, fin, odds))
    rows = []
    for rid, ents in by_race.items():
        if len(ents) < 5:
            continue
        d, tc = races[rid]
        inv = np.array([1 / e[4] for e in ents])
        q = inv / inv.sum()
        h3 = harville_top3(q)
        hcb = 0 if len(ents) <= 7 else 1 if len(ents) <= 11 else 2
        for (num, jid, jname, fin, odds), qi, hi in zip(ents, q, h3):
            top = int(fin is not None and fin <= 3)
            rows.append((tc, d, jid, jname, int(fin == 1), top, qi, hi, hcb, odds,
                         place[rid].get(str(num), 0) if top else 0))
    return rows, max(d for d, _ in races.values())


def run():
    rows, max_date = load()
    col = lambda i, t=float: np.array([r[i] for r in rows], dtype=t)  # noqa: E731
    tc_a, date_a = col(0, object), col(1, object)
    win_a, top_a, q_a, h_a, hcb_a, odds_a, pay_a = col(4), col(5), col(6), col(7), col(8, int), col(9), col(10)
    ew, e3 = np.zeros(len(rows)), np.zeros(len(rows))
    for tc in TRACK:
        m = tc_a == tc
        if not m.any():
            continue
        X = np.column_stack([np.ones(m.sum()), hcb_a[m] == 1, hcb_a[m] == 2]).astype(float)
        lw, l3 = logit(q_a[m]), logit(h_a[m])
        Xw, X3 = np.column_stack([X, lw ** 2, lw]), np.column_stack([X, l3 ** 2, l3])
        ew[m] = 1 / (1 + np.exp(-Xw @ fit_logistic(Xw, win_a[m])))
        e3[m] = 1 / (1 + np.exp(-X3 @ fit_logistic(X3, top_a[m])))
    first = date_a < SPLIT
    cells, names = defaultdict(list), defaultdict(lambda: defaultdict(int))
    for i, r in enumerate(rows):
        if r[2]:
            cells[(r[0], r[2])].append(i)
            names[r[2]][clean_name(r[3])] += 1

    def stat(idx):
        n = len(idx)
        if n == 0:
            return None
        return {"n": n, "win": win_a[idx].mean(), "top3": top_a[idx].mean(), "exp_win": ew[idx].mean(),
                "exp_top3": e3[idx].mean(), "ex_win": (win_a[idx] - ew[idx]).mean(),
                "se_win": np.sqrt((ew[idx] * (1 - ew[idx])).sum()) / n, "ex_top3": (top_a[idx] - e3[idx]).mean(),
                "se_top3": np.sqrt((e3[idx] * (1 - e3[idx])).sum()) / n,
                "win_roi": (win_a[idx] * odds_a[idx]).sum() / n, "place_roi": pay_a[idx].sum() / 100 / n,
                "avg_q": q_a[idx].mean()}

    flt = lambda s: {k: (int(v) if k == "n" else float(v)) for k, v in s.items()} if s else None  # noqa: E731
    out = []
    for (tc, jid), idx in cells.items():
        if len(idx) < MIN_CELL:
            continue
        idx = np.array(idx)
        name = max(names[jid].items(), key=lambda kv: kv[1])[0]
        out.append({"track": TRACK[tc], "jid": jid, "name": name, **flt(stat(idx)),
                    "first": flt(stat(idx[first[idx]])), "second": flt(stat(idx[~first[idx]]))})
    big = [o for o in out if o["n"] >= MIN_EX_TABLE]
    tau, rel = {}, {"max_date_read": max_date, "rows": len(rows)}
    for k, s in (("ex_top3", "se_top3"), ("ex_win", "se_win")):
        ex, se = np.array([o[k] for o in big]), np.array([o[s] for o in big])
        tau[k] = max(float(ex.var() - (se ** 2).mean()), 1e-6)
        for o in out:
            o[k + "_eb"] = o[k] * tau[k] / (tau[k] + o[s] ** 2)
        pairs = np.array([(o["first"][k], o["second"][k]) for o in out
                          if o["first"] and o["second"] and min(o["first"]["n"], o["second"]["n"]) >= MIN_HALF])
        z = ex / se
        rel[k] = {"true_sd_pt": float(np.sqrt(tau[k]) * 100), "half_cells": len(pairs),
                  "half_corr": float(np.corrcoef(pairs[:, 0], pairs[:, 1])[0, 1]),
                  "half_same_sign": float((np.sign(pairs[:, 0]) == np.sign(pairs[:, 1])).mean()),
                  "cells_300": len(big), "share_abs_z_gt_1.96": float((np.abs(z) > 1.96).mean()),
                  "corr_with_avg_q": float(np.corrcoef([o["avg_q"] for o in big], ex)[0, 1])}
    rel["half_check"] = half_check(out)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "run.json").write_text(json.dumps({"period": [FROM, TO], "split": SPLIT, "reliability": rel,
                                                  "cells": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT_DIR / "tables.md").write_text(tables(out, rel), encoding="utf-8")
    CONFIG.write_text(json.dumps(tag_config(out, rel), ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rel, ensure_ascii=False, indent=1))


def half_check(cells) -> dict:
    """前半だけで縮めた値を作り ±TAG_TH で選んだ騎手の、後半の実際の超過(騎乗数の重み)。札の大きさの校正(設計 2 章)。"""
    fh = [o for o in cells if o["first"] and o["first"]["n"] >= MIN_HALF]
    ex, se = np.array([o["first"]["ex_top3"] for o in fh]), np.array([o["first"]["se_top3"] for o in fh])
    tau = max(float(ex.var() - (se ** 2).mean()), 1e-6)
    out = {}
    for sign, key in ((1, "plus"), (-1, "minus")):
        g = [(o, o["first"]["ex_top3"] * tau / (tau + o["first"]["se_top3"] ** 2)) for o in fh]
        g = [(o, eb) for o, eb in g if sign * eb >= TAG_TH and o["second"] and o["second"]["n"] >= 100]
        n2 = np.array([o["second"]["n"] for o, _ in g], dtype=float)
        se2 = np.sqrt(sum((o["second"]["se_top3"] * o["second"]["n"]) ** 2 for o, _ in g)) / n2.sum()
        out[key] = {"jockeys": len(g), "second_rides": int(n2.sum()),
                    "shrunk_first": float(np.average([eb for _, eb in g], weights=n2)),
                    "actual_second": float(np.average([o["second"]["ex_top3"] for o, _ in g], weights=n2)),
                    "ci95_half_width": float(1.96 * se2)}
    return out


def tag_config(cells, rel) -> dict:
    """札の対象(300 騎乗以上で縮めた差が ±TAG_TH を越える場 × 騎手)と説明の数。"""
    code = {v: k for k, v in TRACK.items()}
    tags: dict = defaultdict(dict)
    for o in cells:
        if o["n"] >= MIN_EX_TABLE and abs(o["ex_top3_eb"]) >= TAG_TH:
            tags[code[o["track"]]][o["jid"]] = {"name": o["name"], "sign": 1 if o["ex_top3_eb"] > 0 else -1, "n": o["n"],
                                                "win": round(o["win"], 4), "top3": round(o["top3"], 4),
                                                "exp_top3": round(o["exp_top3"], 4), "shrunk": round(o["ex_top3_eb"], 4)}
    hc = rel["half_check"]
    return {"source": "scripts/nar_jockey_track.py(phase189)", "period": [FROM, TO], "min_rides": MIN_EX_TABLE,
            "threshold": TAG_TH, "half_check": {k: {"actual_second": round(v["actual_second"], 4),
                                                    "shrunk_first": round(v["shrunk_first"], 4)} for k, v in hc.items()},
            "tags": {k: dict(sorted(v.items())) for k, v in sorted(tags.items())}}


def tables(cells, rel) -> str:
    pct = lambda x: f"{x * 100:.1f}%"  # noqa: E731
    pt = lambda x: f"{x * 100:+.1f}"  # noqa: E731

    def half(o, k):
        a, b = o["first"], o["second"]
        return f"{pt(a[k]) if a and a['n'] >= 100 else '—'} / {pt(b[k]) if b and b['n'] >= 100 else '—'}"

    r3 = rel["ex_top3"]
    lines = [f"# phase189 の表(地方の場ごとの騎手、{FROM}〜{TO}、帯広を除く)", "",
             f"- 前半 〜{SPLIT} の前日 / 後半 {SPLIT}〜。読んだ最大の日付 {rel['max_date_read']}。",
             f"- 3着内の超過の再現: 前半と後半の相関 {r3['half_corr']:.2f}(各半分 {MIN_HALF} 騎乗以上の {r3['half_cells']} セル)、"
             f"真のばらつき SD {r3['true_sd_pt']:.1f}pt、|z|>1.96 の割合 {r3['share_abs_z_gt_1.96']:.0%}(偶然なら 5%)。",
             "- 「縮めた差」= 騎乗数が少ないほど 0 に寄せた値(経験ベイズ)。並びはこの値の順。", ""]
    for t in TRACK.values():
        tc = [o for o in cells if o["track"] == t]
        if not tc:
            continue
        lines += [f"## {t}", "", f"勝率の上位({MIN_WIN_TABLE} 騎乗以上)", "",
                  "| 騎手 | 騎乗 | 勝率 | 3着内 | 単勝回収 | 複勝回収 |", "|---|---|---|---|---|---|"]
        for o in sorted([o for o in tc if o["n"] >= MIN_WIN_TABLE], key=lambda o: -o["win"])[:5]:
            lines.append(f"| {o['name']} | {o['n']} | {pct(o['win'])} | {pct(o['top3'])} | "
                         f"{o['win_roi'] * 100:.0f}% | {o['place_roi'] * 100:.0f}% |")
        e = sorted([o for o in tc if o["n"] >= MIN_EX_TABLE], key=lambda o: -o["ex_top3_eb"])
        sel = e if len(e) <= 8 else e[:5] + [None] + e[-3:]
        lines += ["", f"人気の見込みより 3着内に持ってくる({MIN_EX_TABLE} 騎乗以上。上位 5 と下位 3)", "",
                  "| 騎手 | 騎乗 | 3着内 実際/見込み | 差 pt [95%] | 縮めた差 | 前半/後半 | 勝ちの差 | 複勝回収 |",
                  "|---|---|---|---|---|---|---|---|"]
        for o in sel:
            if o is None:
                lines.append("| … | | | | | | | |")
                continue
            lo, hi = o["ex_top3"] - 1.96 * o["se_top3"], o["ex_top3"] + 1.96 * o["se_top3"]
            lines.append(f"| {o['name']} | {o['n']} | {pct(o['top3'])}/{pct(o['exp_top3'])} | {pt(o['ex_top3'])} "
                         f"[{pt(lo)},{pt(hi)}] | {pt(o['ex_top3_eb'])} | {half(o, 'ex_top3')} | {pt(o['ex_win'])} | "
                         f"{o['place_roi'] * 100:.0f}% |")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    run()
