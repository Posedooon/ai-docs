"""phase335 外の一覧「距離が得意な騎手」は当たるか(中央・記述)。設計 reports/phase335_listed_jockey_distance_design.md

一覧はユーザーが会話に貼った物(ものさし競馬の騎手名鑑、最終更新 2023-10-19)。
使い方: --counts(件数と差の無い作り物の世界の散らばりだけ)/ --run(1 回だけ。run.json があれば止まる)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import nar_jockey_track as njt  # noqa: E402  (harville_top3・logit・fit_logistic を借りる)

DB = ROOT / "keiba.db"
OUT_DIR = ROOT / "reports" / "phase335_logs"
FROM, TO = "2023-11-01", "2025-12-31"
ACTIVE_FROM = "2025-07-01"
MIN_RIDES = 200
N_BOOT = 10_000
N_SIM = 300
BANDS = ("短", "マイル", "中", "長")

# 騎手の番号 → 一覧の名前(keiba.db の jockey_id。名前は 3 文字に切られているので番号で引く)
JOCKEYS = {
    "01144": "菱田裕二", "01117": "丸田恭介", "05212": "M.デムーロ", "05386": "戸崎圭太", "01088": "川田将雅",
    "05203": "岩田康誠", "05243": "柴山雄一", "01126": "松山弘平", "00666": "武豊", "01043": "北村宏司",
    "01102": "北村友一", "00641": "柴田善臣", "01122": "三浦皇成", "01018": "和田竜二", "01075": "田辺裕信",
    "01096": "大野拓弥", "01093": "藤岡佑介", "01032": "池添謙一", "01127": "丸山元気", "01116": "藤岡康太",
    "01077": "石橋脩", "01092": "津村明秀", "00732": "幸英明", "01154": "松若風馬", "01157": "鮫島克駿",
    "00660": "横山典弘", "01085": "松岡正海", "01015": "古川吉洋", "01124": "国分恭介", "01025": "勝浦正樹",
    "01115": "浜中俊", "01009": "柴田大知", "01019": "秋山真一郎", "00422": "内田博幸", "01162": "木幡巧也",
    "05339": "C.ルメール", "01150": "石川裕紀人", "01163": "坂井瑠星", "01169": "武藤雅", "01161": "菊沢一樹",
    "01166": "川又賢治", "01160": "荻野極", "01180": "団野大成", "01095": "吉田隼人", "01034": "酒井学",
}
NOT_IN_DB = ("福永祐一", "蛯名正義", "四位洋文")  # 期間に騎乗なし
_N = {v: k for k, v in JOCKEYS.items()}
LISTED = {
    "短": "菱田裕二 丸田恭介 M.デムーロ 戸崎圭太 川田将雅 岩田康誠 柴山雄一 松山弘平 武豊 北村宏司 北村友一 柴田善臣 三浦皇成 和田竜二 "
          "田辺裕信 大野拓弥 藤岡佑介 池添謙一 丸山元気 藤岡康太 石橋脩 津村明秀 幸英明 松若風馬 鮫島克駿 横山典弘 松岡正海 古川吉洋 "
          "国分恭介 勝浦正樹",
    "マイル": "M.デムーロ 戸崎圭太 川田将雅 北村友一 岩田康誠 柴山雄一 松山弘平 武豊 田辺裕信 横山典弘 石橋脩 津村明秀 浜中俊 柴田大知 "
             "池添謙一 秋山真一郎 松岡正海 和田竜二 大野拓弥 藤岡佑介 内田博幸 北村宏司 三浦皇成 木幡巧也 C.ルメール 石川裕紀人",
    "中": "菱田裕二 丸田恭介 M.デムーロ C.ルメール 戸崎圭太 川田将雅 北村友一 岩田康誠 柴山雄一 池添謙一 浜中俊 丸山元気 北村宏司 藤岡康太 "
          "石橋脩 津村明秀 幸英明 松若風馬 鮫島克駿 横山典弘 坂井瑠星 武藤雅 菊沢一樹 松岡正海 木幡巧也 川又賢治 勝浦正樹 荻野極 大野拓弥 "
          "秋山真一郎 団野大成",
    "長": "C.ルメール 岩田康誠 武豊 横山典弘 吉田隼人 酒井学 和田竜二 大野拓弥 池添謙一 坂井瑠星 浜中俊 丸山元気 川田将雅 M.デムーロ "
          "戸崎圭太 柴田善臣 北村友一",
}
LISTED = {b: {_N[n] for n in s.split()} for b, s in LISTED.items()}  # 名前が表に無ければここで KeyError


def band(dist) -> str | None:
    if not dist:
        return None
    if 1200 <= dist <= 1400:
        return "短"
    if dist == 1600:
        return "マイル"
    if 1800 <= dist <= 2200:
        return "中"
    if dist >= 2400:
        return "長"
    return None


def load(db=DB, frm: str = FROM, to: str = TO):
    """窓の中の平地の騎乗 (日付, 騎手, 芝ダ, 帯, 3着内, Harville の3着内, 頭数の区分)。"""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    races = {rid: (d, s, m) for rid, d, s, m in c.execute(
        "select race_id, date, surface, distance_m from races where date between ? and ?", (frm, to))
        if s in ("芝", "ダ", "ダート")}
    by_race = defaultdict(list)
    for rid, jid, fin, odds in c.execute("select race_id, jockey_id, finish_position, win_odds from entries"):
        if rid in races and odds and odds > 0:
            by_race[rid].append((jid, fin, odds))
    rows = []
    for rid, ents in by_race.items():
        if len(ents) < 5:
            continue
        d, s, m = races[rid]
        inv = np.array([1 / e[2] for e in ents])
        h3 = njt.harville_top3(inv / inv.sum())
        hcb = 0 if len(ents) <= 9 else 1 if len(ents) <= 13 else 2
        for (jid, fin, _o), hi in zip(ents, h3):
            rows.append((d, jid, "芝" if s == "芝" else "ダ", band(m), int(fin is not None and fin <= 3), float(hi), hcb))
    return rows


def expected(rows) -> np.ndarray:
    """芝ダ × 帯(帯の外は芝ダ × その他)ごと・頭数の区分つきのロジスティック補正をかけた 3着内の見込み。"""
    grp = [(r[2], r[3]) for r in rows]
    top, h = np.array([r[4] for r in rows], float), np.array([r[5] for r in rows], float)
    hcb = np.array([r[6] for r in rows], int)
    e3 = np.zeros(len(rows))
    for g in set(grp):
        m = np.array([x == g for x in grp])
        lh = njt.logit(h[m])
        X = np.column_stack([np.ones(m.sum()), hcb[m] == 1, hcb[m] == 2, lh ** 2, lh]).astype(float)
        e3[m] = 1 / (1 + np.exp(-X @ njt.fit_logistic(X, top[m])))
    return e3


def active_ids(rows) -> list[str]:
    n, last = defaultdict(int), {}
    for r in rows:
        if r[1] in JOCKEYS:
            n[r[1]] += 1
            last[r[1]] = max(last.get(r[1], ""), r[0])
    return sorted(j for j in n if n[j] >= MIN_RIDES and last[j] >= ACTIVE_FROM)


def cells(jids, bands, ex) -> dict:
    """騎手 → {帯: (騎乗数, 超過の和, 誤差の分散の和)} と全体の (騎乗数, 超過の和)。ex は (超過, 見込み)。"""
    tot = defaultdict(lambda: [0, 0.0])
    cel = defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0.0]))
    for j, b, (x, e) in zip(jids, bands, ex):
        tot[j][0] += 1
        tot[j][1] += x
        if b:
            c = cel[j][b]
            c[0] += 1
            c[1] += x
            c[2] += e * (1 - e)
    return {j: {"all": tuple(tot[j]), "bands": {b: tuple(v) for b, v in cel[j].items()}} for j in tot}


def per_jockey_d(cel: dict, listed=LISTED):
    """混ざった騎手ごとの (d, 重み)。v = 帯の超過の平均 − その騎手の全騎乗の超過の平均。"""
    out = {}
    for j, c in cel.items():
        n_all, s_all = c["all"]
        base = s_all / n_all
        on = [(n, s / n - base) for b, (n, s, _v) in c["bands"].items() if j in listed[b] and n]
        off = [(n, s / n - base) for b, (n, s, _v) in c["bands"].items() if j not in listed[b] and n]
        if not on or not off:
            continue
        n_on, n_off = sum(n for n, _ in on), sum(n for n, _ in off)
        d = sum(n * v for n, v in on) / n_on - sum(n * v for n, v in off) / n_off
        out[j] = (d, 1 / (1 / n_on + 1 / n_off))
    return out


def summarize_d(pj: dict, n_boot: int = N_BOOT, seed: int = 0) -> dict:
    js = sorted(pj)
    d = np.array([pj[j][0] for j in js])
    w = np.array([pj[j][1] for j in js])
    rng = np.random.default_rng(seed)
    cnt = rng.multinomial(len(js), np.full(len(js), 1 / len(js)), size=n_boot)
    bs = (cnt * w * d).sum(1) / (cnt * w).sum(1)
    return {"jockeys": len(js), "D_pt": float((w * d).sum() / w.sum() * 100),
            "ci95_pt": [float(v * 100) for v in np.quantile(bs, [0.025, 0.975])]}


def band_d(cel: dict) -> dict:
    """帯ごと: その帯に載っている騎手 − 載っていない騎手の v(混ざった騎手だけ、騎乗数の重み)。"""
    pj = per_jockey_d(cel)
    out = {}
    for b in BANDS:
        on, off = [], []
        for j in pj:
            c = cel[j]
            if b not in c["bands"]:
                continue
            n, s, _v = c["bands"][b]
            v = s / n - c["all"][1] / c["all"][0]
            (on if j in LISTED[b] else off).append((n, v))
        if on and off:
            out[b] = {"listed": len(on), "not_listed": len(off),
                      "diff_pt": float((np.average([v for _, v in on], weights=[n for n, _ in on])
                                        - np.average([v for _, v in off], weights=[n for n, _ in off])) * 100)}
        else:
            out[b] = {"listed": len(on), "not_listed": len(off)}
    return out


def table(cel: dict) -> list:
    """騎手ごとの 4 つの帯の騎乗数・縮めた v(pt)・一覧の印。"""
    raw = []
    for j, c in cel.items():
        base = c["all"][1] / c["all"][0]
        for b, (n, s, var) in c["bands"].items():
            raw.append((j, b, n, s / n - base, var / n ** 2))
    v = np.array([r[3] for r in raw])
    se2 = np.array([r[4] for r in raw])
    tau = max(float(v.var() - se2.mean()), 1e-6)
    out = []
    for j in sorted(cel, key=lambda x: JOCKEYS[x]):
        row = {"jockey": JOCKEYS[j], "rides": cel[j]["all"][0], "overall_pt": cel[j]["all"][1] / cel[j]["all"][0] * 100}
        for (jj, b, n, vv, s2) in raw:
            if jj == j:
                row[b] = {"n": n, "shrunk_pt": vv * tau / (tau + s2) * 100, "listed": j in LISTED[b]}
        out.append(row)
    return out, float(np.sqrt(tau) * 100)


def build(rows, e3, keep):
    m = [i for i, r in enumerate(rows) if r[1] in keep]
    return cells([rows[i][1] for i in m], [rows[i][3] for i in m],
                 [(rows[i][4] - e3[i], e3[i]) for i in m])


def sim_null(rows, e3, keep, n: int = N_SIM, seed: int = 1) -> dict:
    """差の無い作り物の世界(3着内を見込みから乱数で作る)での D の散らばり。"""
    rng = np.random.default_rng(seed)
    m = np.array([r[1] in keep for r in rows])
    js = [r[1] for r, k in zip(rows, m) if k]
    bs = [r[3] for r, k in zip(rows, m) if k]
    ee = e3[m]
    ds = []
    for _ in range(n):
        top = (rng.random(len(ee)) < ee).astype(float)
        pj = per_jockey_d(cells(js, bs, zip(top - ee, ee)))
        d = np.array([v[0] for v in pj.values()])
        w = np.array([v[1] for v in pj.values()])
        ds.append((w * d).sum() / w.sum() * 100)
    ds = np.array(ds)
    return {"n_sim": n, "D_sd_pt": float(ds.std()), "D_q025_q975_pt": [float(v) for v in np.quantile(ds, [0.025, 0.975])]}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def write(name: str, out: dict) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = json.dumps(out, ensure_ascii=False, indent=1, default=float).encode("utf-8")
    (OUT_DIR / name).write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def main(mode: str) -> dict:
    if mode == "run" and (OUT_DIR / "run.json").exists():
        raise SystemExit("run.json がある(1 回だけ)")
    t0 = time.time()
    rows = load()
    max_date = max(r[0] for r in rows)
    if max_date > TO:
        raise SystemExit("期間の外を読んだ")
    keep = set(active_ids(rows))
    e3 = expected(rows)
    cel = build(rows, e3, keep)
    pj = per_jockey_d(cel)
    excluded = sorted(JOCKEYS[j] for j in JOCKEYS if j not in keep) + list(NOT_IN_DB)
    counts = {"rows": len(rows), "max_date": max_date, "active": len(keep), "excluded": excluded,
              "mixed_jockeys": len(pj), "all_four_listed": sorted(JOCKEYS[j] for j in keep if all(j in LISTED[b] for b in BANDS)),
              "rides_by_band": {b: sum(c["bands"].get(b, (0,))[0] for c in cel.values()) for b in BANDS},
              "listed_cells": sum(1 for j in keep for b in BANDS if j in LISTED[b]),
              "unlisted_cells": sum(1 for j in keep for b in BANDS if j not in LISTED[b])}
    out = {"commit": git_head(), "mode": mode, "period": [FROM, TO], "active_from": ACTIVE_FROM, "counts": counts}
    if mode == "counts":
        out["sim_null"] = sim_null(rows, e3, keep)
        out["elapsed_sec"] = round(time.time() - t0, 1)
        out["sha256"] = write("counts.json", out)
        return out
    prev = json.loads((OUT_DIR / "counts.json").read_text(encoding="utf-8"))  # 守り: 前の段と件数が同じ
    if (prev["counts"]["rows"], prev["counts"]["active"], prev["counts"]["mixed_jockeys"]) != (len(rows), len(keep), len(pj)):
        raise SystemExit("counts.json と件数が合わない")
    tab, tau_pt = table(cel)
    out["results"] = {"D": summarize_d(pj), "by_band": band_d(cel), "true_sd_cells_pt": tau_pt,
                      "per_jockey_d_pt": {JOCKEYS[j]: v[0] * 100 for j, v in sorted(pj.items())}, "table": tab}
    out["note"] = "記述(α なし)。*_pt はポイント。主は D(載っている帯 − 載っていない帯、同じ騎手の中)"
    out["elapsed_sec"] = round(time.time() - t0, 1)
    sha = write("run.json", out)
    return {**out, "sha256": sha}


if __name__ == "__main__":
    if "--counts" in sys.argv:
        print(json.dumps(main("counts"), ensure_ascii=False, indent=1, default=float))
    elif "--run" in sys.argv:
        r = main("run")
        print(json.dumps({"sha256": r["sha256"], "elapsed_sec": r["elapsed_sec"]}, ensure_ascii=False))
    else:
        raise SystemExit("--counts か --run")
