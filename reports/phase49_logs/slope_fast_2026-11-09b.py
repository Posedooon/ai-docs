"""坂路の時計と成績の続き(記述。2026-11-09 のユーザーの問い「美浦×坂路×ラスト1F12秒未満は買い？」「60秒未満が良い成績になるのはどこで、何の調教の時？」)。読むだけ。

前の集計 slope_fast_2026-11-09.py と同じ窓(中央 2020〜2024 の芝・ダート、keiba_jv.db、2025 以降は読まない)・同じ馬・同じ坂路の作り
(レースの 7 日前〜前日の坂路の最速)。足すのは 馬場(芝・ダ)・調教師・その週のウッドの有無・最速の 4F を出した日。数え方は回す前に固定:
- A 美浦 × ラスト1F 12.0 秒未満(前の集計を見てから分けた群。最速のラスト1F を美浦で出した馬): 全体の区間、年、人気帯、
  単勝の大きな払戻 1・3 本を除いた回収率、調教師の偏り、2023 年の美浦の坂路の改修(2023-05-29〜09-27 は記録なし)の前後。
- B 4F 60.0 秒(最速の 4F を出したトレセンで分ける):
  B1 トレセン × 最速の 4F の帯(52 未満・52〜54・54〜56・56〜58・58〜60・60 以上)
  B2 トレセン × その週の形(坂路だけ / ウッドも走った)× 60 未満・以上
  B3 トレセン × 60 未満の最速を出した日(前日〜2 日前 / 3〜4 日前 / 5〜7 日前)
  B4 トレセン × 芝・ダ × 60 未満・以上
- 量は前と同じ: 頭数・勝率・複勝率・人気(確定)の順位ごとの全馬の 3着内率から見た見込みとの差・単複の回収率(確定の払戻、1 点 100 円)。
  区間は開催日のまとまりのブートストラップ 2,000 回の 95%。

  .venv\\Scripts\\python.exe reports\\phase49_logs\\slope_fast_2026-11-09b.py <要約の書き出し先>
"""
from __future__ import annotations

import json
import sqlite3
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
JV = ROOT / "keiba_jv.db"
TR = ROOT / "keiba_training.db"
OUT = Path(__file__).with_suffix(".json")
FROM, TO = "2020-01-01", "2024-12-31"
N_BOOT, SEED = 2000, 20261110
POP_BANDS = (("1〜3番人気", 1, 3), ("4〜6番人気", 4, 6), ("7〜9番人気", 7, 9), ("10番人気以下", 10, 99))
F4_BANDS = (("52.0未満", 0.0, 52.0), ("52.0〜53.9", 52.0, 54.0), ("54.0〜55.9", 54.0, 56.0), ("56.0〜57.9", 56.0, 58.0),
            ("58.0〜59.9", 58.0, 60.0), ("60.0以上", 60.0, 999.0))
DAYS = (("前日〜2日前", 1, 2), ("3〜4日前", 3, 4), ("5〜7日前", 5, 7))
CENTERS = (("美浦", 0), ("栗東", 1))
OUT_LABELS = {"取消", "出走取消", "競走除外", "発走除外"}
LOSS_LABELS = {"中止", "失格"}
MIHO_GAP = ("2023-05-29", "2023-09-27")


def ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def load_runners() -> list[dict]:
    c = ro(JV)
    pay = {}
    for rid, bt, comb, yen in c.execute(
            """select p.race_id, p.bet_type, p.combination, p.payout_yen from payouts p join races r using(race_id)
               where r.date between ? and ? and r.surface in ('芝','ダート') and p.bet_type in ('単勝','複勝')""", (FROM, TO)):
        pay[(rid, bt, int(comb))] = int(yen or 0)
    rows = []
    for rid, d, surf, num, hid, fin, pop, trainer, ab in c.execute(
            """select e.race_id, r.date, r.surface, e.horse_number, e.horse_id, e.finish_position, e.popularity, e.trainer_name, j.abnormal
               from entries e join races r using(race_id)
               left join entries_jv j on j.race_id = e.race_id and j.horse_number = e.horse_number
               where r.date between ? and ? and r.surface in ('芝','ダート')""", (FROM, TO)):
        ab = (ab or "").strip()
        if ab in OUT_LABELS or (fin is None and ab not in LOSS_LABELS):
            continue
        f = int(fin) if fin is not None else 99
        rows.append({"race_id": rid, "date": d, "surface": surf, "num": int(num), "horse_id": hid, "fin": f,
                     "pop": int(pop) if pop is not None else None, "trainer": trainer or "",
                     "win_pay": pay.get((rid, "単勝", int(num)), 0) if f == 1 else 0,
                     "place_pay": pay.get((rid, "複勝", int(num)), 0)})
    c.close()
    return rows


def load_days(table: str, cols: str) -> dict:
    c = ro(TR)
    by = defaultdict(list)
    d0 = (date.fromisoformat(FROM) - timedelta(days=8)).isoformat()
    for row in c.execute(f"select date, horse_id, {cols} from {table} where date between ? and ?", (d0, TO)):
        by[row[1]].append((date.fromisoformat(row[0]).toordinal(), *row[2:]))
    c.close()
    out = {}
    for h, recs in by.items():
        recs.sort(key=lambda x: x[0])
        out[h] = ([x[0] for x in recs], recs)
    return out


def attach(rows: list[dict], slope: dict, wood: dict) -> None:
    for r in rows:
        D = date.fromisoformat(r["date"]).toordinal()
        keys, recs = slope.get(r["horse_id"], ([], []))
        ws = [w for w in recs[bisect_left(keys, D - 7):bisect_right(keys, D - 1)] if not (w[1] is None and w[2] is None and w[3] is None)]
        wk, _wr = wood.get(r["horse_id"], ([], []))
        r["wood"] = bisect_right(wk, D - 1) - bisect_left(wk, D - 7) > 0
        r["S"] = bool(ws)
        l1s = [w for w in ws if w[1] is not None]
        f4s = [w for w in ws if w[2] is not None]
        b1 = min(l1s, key=lambda w: (w[1], w[0])) if l1s else None
        b4 = min(f4s, key=lambda w: (w[2], w[0])) if f4s else None
        r["l1"], r["c_l1"] = (b1[1], b1[4]) if b1 else (None, None)
        r["f4"], r["c_f4"], r["k_f4"] = (b4[2], b4[4], D - b4[0]) if b4 else (None, None, None)


class Cells:
    def __init__(self, rows: list[dict]):
        by_pop = defaultdict(lambda: [0, 0])
        for r in rows:
            if r["pop"] is not None:
                by_pop[r["pop"]][0] += 1
                by_pop[r["pop"]][1] += r["fin"] <= 3
        self.base = {p: t / n for p, (n, t) in by_pop.items() if n}
        self.days = sorted({r["date"] for r in rows})
        self.idx = {d: i for i, d in enumerate(self.days)}
        rng = np.random.default_rng(SEED)
        k = len(self.days)
        self.C = rng.multinomial(k, np.full(k, 1.0 / k), size=N_BOOT).astype(float)  # 全部の群で同じ引き直し
        self.n_cells = 0

    def cell(self, rs: list[dict], ci: bool = True) -> dict:
        n = len(rs)
        if n == 0:
            return {"n": 0}
        self.n_cells += 1
        known = [r for r in rs if r["pop"] in self.base]
        e3 = sum(self.base[r["pop"]] for r in known) / len(known) if known else 0.0
        t3k = sum(r["fin"] <= 3 for r in known) / len(known) if known else 0.0
        out = {"n": n, "win": round(100 * sum(r["fin"] == 1 for r in rs) / n, 2), "top3": round(100 * sum(r["fin"] <= 3 for r in rs) / n, 2),
               "top3_vs_exp_pt": round(100 * (t3k - e3), 2),
               "win_roi": round(sum(r["win_pay"] for r in rs) / n, 1), "place_roi": round(sum(r["place_pay"] for r in rs) / n, 1)}
        if ci:
            k = len(self.days)
            a = {x: np.zeros(k) for x in ("n", "n3", "wp", "pp", "d3")}
            for r in rs:
                i = self.idx[r["date"]]
                a["n"][i] += 1
                a["wp"][i] += r["win_pay"]
                a["pp"][i] += r["place_pay"]
                if r["pop"] in self.base:
                    a["n3"][i] += 1
                    a["d3"][i] += (r["fin"] <= 3) - self.base[r["pop"]]
            C = self.C
            nn, n3 = C @ a["n"], C @ a["n3"]
            q = lambda v: [round(float(x), 1) for x in np.percentile(v[np.isfinite(v)], [2.5, 97.5])]  # noqa: E731
            with np.errstate(divide="ignore", invalid="ignore"):
                out["ci"] = {"win_roi": q((C @ a["wp"]) / nn), "place_roi": q((C @ a["pp"]) / nn),
                             "top3_vs_exp_pt": q(100 * (C @ a["d3"]) / n3)}
        return out


def line(name: str, c: dict) -> str:
    if not c.get("n"):
        return f"{name}: n=0"
    ci = c.get("ci") or {}
    return (f"{name}: n={c['n']} 勝率{c['win']} 複勝率{c['top3']} 見込み差{c['top3_vs_exp_pt']}{ci.get('top3_vs_exp_pt', '')} "
            f"単{c['win_roi']}{ci.get('win_roi', '')} 複{c['place_roi']}{ci.get('place_roi', '')}")


def main(summary_path: str | None) -> None:
    rows = load_runners()
    slope = load_days("training_slope", "lap1, f4, f3, center")
    wood = load_days("training_wood", "center")
    attach(rows, slope, wood)
    cs = Cells(rows)
    S = [r for r in rows if r["S"]]
    out: dict = {"window": [FROM, TO], "runners": len(rows), "S": len(S), "A": {}, "B1": {}, "B2": {}, "B3": {}, "B4": {}}
    txt = [f"runners={len(rows)} S={len(S)}"]

    # A 美浦 × ラスト1F 12.0 未満
    A = [r for r in S if r["l1"] is not None and r["l1"] < 12.0 and r["c_l1"] == 0]
    out["A"]["all"] = cs.cell(A)
    txt.append(line("A 美浦×L1", out["A"]["all"]))
    out["A"]["by_year"] = {}
    for y in ("2020", "2021", "2022", "2023", "2024"):
        out["A"]["by_year"][y] = cs.cell([r for r in A if r["date"][:4] == y], ci=False)
        txt.append(line(f"A {y}", out["A"]["by_year"][y]))
    out["A"]["by_band"] = {}
    for nm, lo, hi in POP_BANDS:
        out["A"]["by_band"][nm] = cs.cell([r for r in A if r["pop"] is not None and lo <= r["pop"] <= hi], ci=False)
        txt.append(line(f"A {nm}", out["A"]["by_band"][nm]))
    for nm, sel in (("改修の前(〜2023-05-28)", lambda r: r["date"] < MIHO_GAP[0]), ("改修の後(2023-09-28〜)", lambda r: r["date"] > MIHO_GAP[1])):
        out["A"][nm] = cs.cell([r for r in A if sel(r)])
        txt.append(line(f"A {nm}", out["A"][nm]))
    wins = sorted((r["win_pay"] for r in A if r["win_pay"] > 0), reverse=True)
    out["A"]["top_win_pay"] = wins[:5]
    out["A"]["win_roi_wo_top1"] = round(sum(wins[1:]) / len(A), 1) if A else None
    out["A"]["win_roi_wo_top3"] = round(sum(wins[3:]) / len(A), 1) if A else None
    places = sorted((r["place_pay"] for r in A if r["place_pay"] > 0), reverse=True)
    out["A"]["place_roi_wo_top3"] = round(sum(places[3:]) / len(A), 1) if A else None
    tr = Counter(r["trainer"] for r in A)
    out["A"]["trainers"] = {"distinct": len(tr), "top5": tr.most_common(5),
                            "top3_share": round(100 * sum(n for _t, n in tr.most_common(3)) / len(A), 1) if A else None}
    miho_S = Counter(r["date"][:4] for r in S if r["c_f4"] == 0 or (r["c_f4"] is None and r["c_l1"] == 0))
    out["A"]["freq"] = {y: {"美浦で坂路を走った馬": miho_S.get(y, 0), "美浦でラスト1F12.0未満": sum(r["date"][:4] == y for r in A)}
                        for y in ("2020", "2021", "2022", "2023", "2024")}
    txt.append(f"A 単勝の大きな払戻 {wins[:5]} 除いた回収率 1本 {out['A']['win_roi_wo_top1']} 3本 {out['A']['win_roi_wo_top3']} 複勝3本除く {out['A']['place_roi_wo_top3']}")
    txt.append(f"A 調教師 {out['A']['trainers']}")
    txt.append(f"A 年ごとの数 {out['A']['freq']}")

    # B 4F 60.0 秒
    F = [r for r in S if r["f4"] is not None]
    for cn, ce in CENTERS:
        g = [r for r in F if r["c_f4"] == ce]
        out["B1"][cn] = {}
        for bn, lo, hi in F4_BANDS:
            out["B1"][cn][bn] = cs.cell([r for r in g if lo <= r["f4"] < hi])
            txt.append(line(f"B1 {cn} 4F {bn}", out["B1"][cn][bn]))
        out["B2"][cn] = {}
        for wn, wv in (("坂路だけ", False), ("ウッドも", True)):
            for un, uv in (("60未満", True), ("60以上", False)):
                out["B2"][cn][f"{wn}・{un}"] = cs.cell([r for r in g if r["wood"] == wv and (r["f4"] < 60.0) == uv])
                txt.append(line(f"B2 {cn} {wn}・{un}", out["B2"][cn][f"{wn}・{un}"]))
        out["B3"][cn] = {}
        for dn, lo, hi in DAYS:
            out["B3"][cn][dn] = cs.cell([r for r in g if r["f4"] < 60.0 and lo <= r["k_f4"] <= hi])
            txt.append(line(f"B3 {cn} 60未満を{dn}", out["B3"][cn][dn]))
        out["B4"][cn] = {}
        for sn in ("芝", "ダート"):
            for un, uv in (("60未満", True), ("60以上", False)):
                out["B4"][cn][f"{sn}・{un}"] = cs.cell([r for r in g if r["surface"] == sn and (r["f4"] < 60.0) == uv])
                txt.append(line(f"B4 {cn} {sn}・{un}", out["B4"][cn][f"{sn}・{un}"]))
    out["n_cells"] = cs.n_cells
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if summary_path:
        Path(summary_path).write_text("\n".join(txt) + f"\nセルの数 {cs.n_cells}\n", encoding="utf-8")
    print(f"ok cells={cs.n_cells} -> {OUT.name}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
