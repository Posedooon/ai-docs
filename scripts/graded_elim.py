"""phase119 重賞の消し候補(試験、reports/phase119_graded_elimination_design.md。設計は phase117 の名で始め、別の作業と番号が重なったので 119 に付け替えた)。

- 条件の材料は発走前に分かる物だけ(年齢・性・前走の格/昇級/着順/人気/着差・間隔・距離差・面替わり・枠・斤量・乗り替わり・東西)。
  当日の人気・馬体重・着順は条件に使わない(人気は帯の率との比較にだけ使う)。
- 探索は 2000〜2019(keiba_graded.db)、向きの確認は 2021〜2024(既存の DB)。2024-12-31 より後は読まない。
- 使い方: python scripts/graded_elim.py --counts(件数と着差の帯の割合だけ)/ --run(1 回だけ、explore.json があれば止まる)/
  --fix(規則を固定、fixed.json)。サイトの印と記録は build_site から hits()・record() を呼ぶ。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections import defaultdict
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path

import graded_master as gm
import graded_trends as gt

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "reports" / "phase119_logs"
FIXED, EXPLORE, COUNTS = LOGS / "fixed.json", LOGS / "explore.json", LOGS / "counts.json"
RULES = ROOT / "config" / "graded_elim_rules.json"
LOG_DIR = ROOT / "data" / "graded_elim"
KIND = "graded_elim"
OLD = ("2000-01-01", "2019-12-31")  # 探索
DEV = ("2021-01-01", "2024-12-31")  # 向きの確認(開発の再使用)
MAX_DATE = DEV[1]  # これより後のレースは読まない
END, EVAL_FROM = "2027-05-06", "2027-05-07"
B, SEED = 2000, 0
MIN_N, MAX_DIFF, MAX_UPPER, MAX_RATE, PAIR_GAIN = 200, -0.05, -0.02, 0.10, 0.02  # 共通の選抜(設計 2 章)
DEV_MIN_N, MAX_RULES = 30, 10
RACE_MIN_N, RACE_MAX_DIFF, RACE_EXPECT, RACE_MAX_RULES = 30, -0.08, 1 / 3, 2  # レース別(副)
MARGIN_SHARE_GAP = 0.03  # 着差の帯の割合が両期間でこれより離れる帯は外す
RANK = {"G1": 4, "G2": 3, "G3": 2, "L・OP": 1, "条件": 0}
HASHED = ["scripts/graded_elim.py", "config/graded_elim_rules.json"]
# phase81 の因子との対応(重なりの印に使う)
PHASE81 = {"A": "age", "S": "sex", "C": "prev_class", "F": "prev_finish", "I": "interval", "D": "dist_change",
           "T": "surface_change", "W": "waku", "M": "prev_margin", "E": "affiliation", "J": "jockey_change"}
FACTORS = {"A": "年齢", "S": "性", "C": "前走の格", "U": "昇級", "F": "前走の着順", "P": "前走の人気", "M": "前走の着差",
           "I": "間隔", "D": "距離差", "T": "面替わり", "W": "枠", "K": "斤量", "J": "乗り替わり", "E": "東西"}
NOTE = ("消し候補(試験・phase119):2000〜2019 の重賞で同じ人気の帯より 3着内が少なかった条件に当たる馬。効果は確認されていない。"
        "予想の確率・本命・買い目には使っていない。「消し参考」はレース別の条件で、2021〜2024 での確認を通していない")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ---------- 条件 ----------
def margin_band(m) -> str | None:
    """負けた馬の着差(秒)の帯。0.05 未満・判定できない物は None。"""
    try:
        m = round(float(m), 1)
    except (TypeError, ValueError):
        return None
    if m >= 1.6:
        return "前走1.6秒以上負け"
    if m >= 1.1:
        return "前走1.1〜1.5秒負け"
    if m >= 0.6:
        return "前走0.6〜1.0秒負け"
    if m >= 0.1:
        return "前走0.1〜0.5秒負け"
    return None


def finish_band(fin) -> str | None:
    if not fin:
        return None
    return "前走1着" if fin == 1 else "前走2〜3着" if fin <= 3 else "前走4〜5着" if fin <= 5 else "前走6〜9着" if fin <= 9 else "前走10着以下"


def prev_pop_band(pop) -> str | None:
    if not pop:
        return None
    return "前走1番人気" if pop == 1 else "前走2〜3番人気" if pop <= 3 else "前走4〜6番人気" if pop <= 6 else "前走7〜9番人気" if pop <= 9 else "前走10番人気以下"


def interval_band(days: int) -> str:
    return "連闘" if days <= 7 else "中3週以内" if days <= 28 else "中4〜9週" if days <= 70 else "中10週以上"


def dist_band(dd: int) -> str:
    return ("延長400m以上" if dd >= 400 else "延長200〜300m" if dd >= 200 else "短縮400m以上" if dd <= -400
            else "短縮200〜300m" if dd <= -200 else "同じ距離")


def prev_class(idx: gt.Index, rid0: str) -> tuple[str | None, str | None, int | None]:
    """前走の (格, 面, 距離)。"""
    r0 = idx.races.get(rid0)
    if r0 is not None:
        return gm.class_of(idx.grades.get(rid0), r0.conditions), r0.surface, r0.distance
    _n, cls, s, d = idx.ext.get(rid0, (None, None, None, None))
    return cls, s, d


def conds(idx: gt.Index, hid: str | None, date_: str, grade: str | None, surface, distance, frame, jockey_id, *,
          sex=None, age=None, wc=None, aff=None, mixed_age=True, mixed_sex=True, prev_wc=None) -> list[str]:
    """馬の条件 "因子:区分" の一覧。判定できない因子は入れない。人気・馬体重・着順(今回)は使わない。"""
    out = []
    if age:
        if age == 3 and mixed_age:
            out.append("A:3歳(古馬混合)")
        for a in (6, 7, 8):
            if age >= a:
                out.append(f"A:{a}歳以上")
    if sex == "牝" and mixed_sex:
        out.append("S:牝馬(混合)")
    elif sex == "セ":
        out.append("S:セン馬")
    w = gt._waku(frame)
    if w:
        out.append(f"W:{w}")
    if wc:
        if wc >= 58:
            out.append("K:斤量58kg以上")
        elif wc <= 54:
            out.append("K:斤量54kg以下")
        if prev_wc:
            if wc - prev_wc >= 2:
                out.append("K:前走から+2kg以上")
            elif wc - prev_wc <= -2:
                out.append("K:前走から−2kg以上")
    if aff in ("美浦", "栗東"):
        out.append(f"E:{aff}")
    prev = idx.prev_of(hid, date_) if hid else None
    if prev is None:
        out.append("C:前走なし(地方・海外・初出走)")
        return out
    d0, rid0, fin0 = prev
    cls, surf0, dist0 = prev_class(idx, rid0)
    if cls:
        out.append(f"C:前走{cls}")
        if grade in RANK and cls in RANK and RANK[grade] > RANK[cls]:
            out.append("U:前走は1段下の格" if RANK[grade] - RANK[cls] == 1 else "U:前走は2段以上下の格")
    fb = finish_band(fin0)
    if fb:
        out.append(f"F:{fb}")
    out.append(f"I:{interval_band(gt._days(date_, d0))}")
    if surf0 in ("芝", "ダート") and surface in ("芝", "ダート"):
        out.append("T:芝ダ替わり" if surf0 != surface else "T:前走と同じ面")
    if dist0 and distance:
        out.append(f"D:{dist_band(distance - dist0)}")
    p = idx.prun.get((hid, rid0))
    if p:
        pj, _passing, _hc, ppop, margin = p
        pb = prev_pop_band(ppop)
        if pb:
            out.append(f"P:{pb}")
        if fin0 and fin0 > 1:
            mb = margin_band(margin)
            if mb:
                out.append(f"M:{mb}")
        if pj and jockey_id:
            out.append("J:乗り替わり" if pj != jockey_id else "J:前走と同じ騎手")
    return out


def factor(c: str) -> str:
    return c.split(":", 1)[0]


def label(key: str) -> str:
    return "・".join(c.split(":", 1)[1] for c in key.split("|"))


# ---------- データ ----------
def ro(name: str):
    import sqlite3
    return sqlite3.connect(f"file:{(ROOT / name).as_posix()}?mode=ro", uri=True, timeout=120)


def load():
    """(Index, 斤量 {(hid, rid): kg}, 単勝オッズ {(rid, 馬番): odds})。読むのは DB だけ(書かない)。"""
    grades = json.loads(gm.OUT.read_text(encoding="utf-8"))
    conns = [ro("keiba_hist.db"), ro("keiba.db")]
    graded = ro("keiba_graded.db")
    idx = gt.Index(conns, ro("keiba_extra.db"), grades, graded)
    wc_of, odds = {}, {}
    for rid, rows in idx.entries.items():
        for hid, *_x, num in rows:
            d = idx.detail.get((rid, num))
            if hid and d and d[2]:
                wc_of[(hid, rid)] = d[2]
    for hid, rid, wc in graded.execute("select horse_id, race_id, weight_carried from horse_runs_ext where weight_carried is not null"):
        wc_of.setdefault((hid, rid), wc)
    for rid, num, o in graded.execute("select race_id, horse_number, win_odds from graded_entries where win_odds is not null"):
        odds[(rid, num)] = o
    for c in conns:
        for rid, num, o in c.execute("select race_id, horse_number, win_odds from entries where win_odds is not null"):
            odds[(rid, num)] = o
    return idx, wc_of, odds


def graded_races(idx: gt.Index, period: tuple[str, str]) -> list:
    return sorted((r for r in idx.races.values() if idx.grades.get(r.rid) in gm.GRADED and r.date
                   and period[0] <= r.date <= min(period[1], MAX_DATE) and r.surface in ("芝", "ダート")), key=lambda r: (r.date, r.rid))


def race_rows(idx: gt.Index, wc_of: dict, r, with_result: bool = True) -> list[dict]:
    """1 レースの馬ごとの行。with_result=False なら着順を読まない(--counts)。取消・除外は除く。"""
    ents = [e for e in idx.entries.get(r.rid, []) if e[3] is not None or e[4]]
    details = {e[5]: idx.detail.get((r.rid, e[5])) for e in ents}
    ages = [d[1] for d in details.values() if d and d[1]]
    sexes = [d[0] for d in details.values() if d and d[0]]
    mixed_age, mixed_sex = any(a >= 4 for a in ages), any(s in ("牡", "セ") for s in sexes)
    grade = idx.grades.get(r.rid)
    rows = []
    for hid, pp, jid, fin, pop, num in ents:
        d = details.get(num) or (None,) * 6
        prev = idx.prev_of(hid, r.date) if hid else None
        c = conds(idx, hid, r.date, grade, r.surface, r.distance, pp, jid, sex=d[0], age=d[1], wc=d[2], aff=d[3],
                  mixed_age=mixed_age, mixed_sex=mixed_sex, prev_wc=wc_of.get((hid, prev[1])) if prev else None)
        row = {"rid": r.rid, "hid": hid, "num": num, "band": gt.pop_band(pop), "conds": c, "name": r.name,
               "course": [r.tcode, r.surface, r.distance]}
        if with_result:
            row["fin"] = fin
            row["top3"] = bool(fin and fin <= 3)
        rows.append(row)
    return rows


def all_rows(idx, wc_of, period, with_result=True) -> tuple[list, str | None]:
    rows, mx = [], None
    for r in graded_races(idx, period):
        rows.extend(race_rows(idx, wc_of, r, with_result))
        mx = max(mx or "", r.date)
    return rows, mx


def band_rates(rows) -> dict:
    agg = defaultdict(lambda: [0, 0])
    for x in rows:
        if x["band"]:
            agg[x["band"]][0] += 1
            agg[x["band"]][1] += x["top3"]
    return {b: v[1] / v[0] for b, v in agg.items()}


def keys_of(c: list[str], pairs: bool) -> list[str]:
    ks = list(c)
    if pairs:
        ks += ["|".join(sorted((a, b))) for a, b in combinations(c, 2) if factor(a) != factor(b)]
    return ks


# ---------- 集計 ----------
def stats(rows, rate: dict, odds: dict, pairs: bool, min_n: int, rng_seed: int = SEED) -> dict:
    """条件ごとの 件数・1-2-3-着外・3着内率・帯との差・区間(レース単位のブートストラップ)・単勝回収率。"""
    import numpy as np
    rids = sorted({x["rid"] for x in rows})
    ri = {rid: i for i, rid in enumerate(rids)}
    agg = defaultdict(lambda: {"n": 0, "k": 0, "rec": [0, 0, 0, 0], "diff": 0.0, "ret": 0.0, "n_odds": 0})
    per_race = defaultdict(lambda: defaultdict(lambda: [0, 0.0]))  # key -> race i -> [n, diff の和]
    for x in rows:
        if not x["band"]:
            continue
        d = x["top3"] - rate[x["band"]]
        o = odds.get((x["rid"], x["num"]))
        for k in keys_of(x["conds"], pairs):
            a = agg[k]
            a["n"] += 1
            a["k"] += x["top3"]
            a["rec"][min(x["fin"], 4) - 1 if x["fin"] else 3] += 1
            a["diff"] += d
            if o:
                a["n_odds"] += 1
                a["ret"] += o if x["fin"] == 1 else 0.0
            pr = per_race[k][ri[x["rid"]]]
            pr[0] += 1
            pr[1] += d
    out = {}
    elig = [k for k, a in agg.items() if a["n"] >= min_n]
    if elig:
        rng = np.random.default_rng(rng_seed)
        R = len(rids)
        W = np.stack([np.bincount(rng.integers(0, R, R), minlength=R) for _ in range(B)]).astype(float)  # B × R
        S = np.zeros((R, len(elig)))
        N = np.zeros((R, len(elig)))
        for j, k in enumerate(elig):
            for i, (n, s) in per_race[k].items():
                N[i, j], S[i, j] = n, s
        bn = W @ N
        bm = np.divide(W @ S, bn, out=np.full_like(bn, np.nan), where=bn > 0)
        lo, hi = np.nanpercentile(bm, [2.5, 97.5], axis=0)
        sd = np.nanstd(bm, axis=0)
        ci = {k: (float(lo[j]), float(hi[j]), float(sd[j])) for j, k in enumerate(elig)}
    else:
        ci = {}
    for k, a in agg.items():
        o = {"n": a["n"], "k": a["k"], "rec": a["rec"], "rate": round(a["k"] / a["n"], 4), "diff": round(a["diff"] / a["n"], 4),
             "win_return": round(a["ret"] / a["n_odds"], 3) if a["n_odds"] else None, "n_odds": a["n_odds"],
             "n_races": len(per_race[k])}
        if k in ci:
            o["ci"] = [round(ci[k][0], 4), round(ci[k][1], 4)]
            o["se"] = round(ci[k][2], 4)
        out[k] = o
    return out


def select_common(old: dict, dropped_margin: set) -> list[str]:
    """設計 2 章の共通の選抜(2000〜2019 の中だけ)。"""
    def ok(k):
        a = old[k]
        if any(c in dropped_margin for c in k.split("|")):
            return False
        return a["n"] >= MIN_N and a["diff"] <= MAX_DIFF and "ci" in a and a["ci"][1] < MAX_UPPER and a["rate"] <= MAX_RATE
    singles = [k for k in old if "|" not in k and ok(k)]
    pairs = [k for k in old if "|" in k and ok(k)
             and old[k]["diff"] <= min(old.get(c, {"diff": 0.0})["diff"] for c in k.split("|")) - PAIR_GAIN]
    return sorted(singles + pairs, key=lambda k: old[k]["diff"])


def race_groups(rows) -> dict:
    g = defaultdict(list)
    for x in rows:
        if x["name"]:
            g[(x["name"], tuple(x["course"]))].append(x)
    return g


def select_race(rows, rate: dict, odds: dict, dropped_margin: set) -> list[dict]:
    out = []
    for (name, course), rs in sorted(race_groups(rows).items()):
        K, N = sum(x["top3"] for x in rs if x["band"]), sum(1 for x in rs if x["band"])
        if N < RACE_MIN_N:
            continue
        st = stats(rs, rate, odds, pairs=False, min_n=RACE_MIN_N)
        cand = []
        for k, a in st.items():
            if k in dropped_margin or a["n"] < RACE_MIN_N or "ci" not in a:
                continue
            if a["k"] <= a["n"] * K / N * RACE_EXPECT and a["diff"] <= RACE_MAX_DIFF and a["ci"][1] < 0:
                cand.append((a["diff"], k, a))
        for diff, k, a in sorted(cand)[:RACE_MAX_RULES]:
            out.append({"race": name, "course": list(course), "conds": k.split("|"), "label": label(k), "old": a,
                        "n_races": len({x["rid"] for x in rs}), "phase81_overlap": factor(k) in PHASE81})
    return out


def union_stats(rows, rules: list[list[str]], rate: dict) -> dict:
    """共通の規則のどれかに当たった馬(1 頭 1 回)の 差の平均・レース単位の区間・se。"""
    import numpy as np
    hit = [x for x in rows if x["band"] and any(set(r) <= set(x["conds"]) for r in rules)]
    if not hit:
        return {"n": 0}
    rids = sorted({x["rid"] for x in hit})
    ri = {rid: i for i, rid in enumerate(rids)}
    N, S = np.zeros(len(rids)), np.zeros(len(rids))
    for x in hit:
        N[ri[x["rid"]]] += 1
        S[ri[x["rid"]]] += x["top3"] - rate[x["band"]]
    rng = np.random.default_rng(SEED)
    bm = []
    for _ in range(B):
        w = np.bincount(rng.integers(0, len(rids), len(rids)), minlength=len(rids))
        bm.append((w @ S) / (w @ N))
    bm = np.array(bm)
    se = float(np.std(bm))
    return {"n": len(hit), "n_races": len(rids), "k": int(sum(x["top3"] for x in hit)), "diff": round(float(S.sum() / N.sum()), 4),
            "ci": [round(float(np.percentile(bm, 2.5)), 4), round(float(np.percentile(bm, 97.5)), 4)], "se": round(se, 4),
            "se_at_300": round(se * (len(hit) / 300) ** 0.5, 4)}


# ---------- 件数・実行 ----------
def margin_shares(rows) -> dict:
    """負けた馬(前走 2着以下)の着差の帯の割合(M の条件が当たった割合。帯なしも数える)。"""
    n = sum(1 for x in rows if any(c.startswith("F:") and c != "F:前走1着" for c in x["conds"]))
    cnt = defaultdict(int)
    for x in rows:
        for c in x["conds"]:
            if c.startswith("M:"):
                cnt[c] += 1
    return {"n_losers": n, "share": {k: round(v / n, 4) for k, v in sorted(cnt.items())} if n else {}}


def head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "?"


def data_digest(rows) -> str:
    h = hashlib.sha256()
    for x in rows:
        h.update(json.dumps([x["rid"], x["num"], x["hid"], x["band"], x.get("fin"), x["conds"]], ensure_ascii=False).encode())
    return h.hexdigest()


def dropped_margin_bands(shares_old: dict, shares_dev: dict) -> set:
    keys = set(shares_old["share"]) | set(shares_dev["share"])
    return {k for k in keys if abs(shares_old["share"].get(k, 0) - shares_dev["share"].get(k, 0)) > MARGIN_SHARE_GAP}


def counts() -> int:
    idx, wc_of, _odds = load()
    old, mx_old = all_rows(idx, wc_of, OLD, with_result=False)
    dev, mx_dev = all_rows(idx, wc_of, DEV, with_result=False)
    singles = sorted({c for x in old for c in x["conds"]})
    pairs = {k for x in old for k in keys_of(x["conds"], True) if "|" in k}
    so, sd = margin_shares(old), margin_shares(dev)
    out = {"head": head(), "old": {"races": len({x["rid"] for x in old}), "horses": len(old), "max_date": mx_old, "margin": so},
           "dev": {"races": len({x["rid"] for x in dev}), "horses": len(dev), "max_date": mx_dev, "margin": sd},
           "n_singles": len(singles), "n_pairs": len(pairs), "singles": singles,
           "dropped_margin": sorted(dropped_margin_bands(so, sd))}
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "singles"}, ensure_ascii=False, indent=1))
    return 0


def run() -> int:
    if EXPLORE.exists():
        print(f"既に実行済みです(出力を消さずに再実行しない): {EXPLORE}")
        return 1
    if not COUNTS.exists():
        print("先に --counts を実行してください")
        return 1
    cnt = json.loads(COUNTS.read_text(encoding="utf-8"))
    dropped = set(cnt["dropped_margin"])
    idx, wc_of, odds = load()
    old, mx_old = all_rows(idx, wc_of, OLD)
    dev, mx_dev = all_rows(idx, wc_of, DEV)
    rate_old, rate_dev = band_rates(old), band_rates(dev)
    st_old = stats(old, rate_old, odds, pairs=True, min_n=MIN_N)
    picked = select_common(st_old, dropped)
    st_dev = stats(dev, rate_dev, odds, pairs=True, min_n=DEV_MIN_N)
    confirm = {k: st_dev.get(k, {"n": 0}) for k in picked}
    kept = [k for k in picked if confirm[k]["n"] >= DEV_MIN_N and confirm[k]["diff"] < 0][:MAX_RULES]
    common = [{"id": f"E{i + 1:02d}", "conds": k.split("|"), "label": label(k), "old": st_old[k], "dev": confirm[k],
               "phase81_overlap": [factor(c) in PHASE81 for c in k.split("|")]} for i, k in enumerate(kept)]
    race = select_race(old, rate_old, odds, dropped)
    for i, r in enumerate(race):
        r["id"] = f"R{i + 1:02d}"
        rs = [x for x in dev if x["name"] == r["race"] and x["course"] == r["course"] and set(r["conds"]) <= set(x["conds"])]
        r["dev"] = {"n": len(rs), "k": sum(x["top3"] for x in rs),
                    "diff": round(sum(x["top3"] - rate_dev[x["band"]] for x in rs if x["band"]) / len(rs), 4) if rs else None}
    out = {"meta": {"head": head(), "run_on": date.today().isoformat(), "data_sha256_old": data_digest(old), "data_sha256_dev": data_digest(dev),
                    "max_date_old": mx_old, "max_date_dev": mx_dev, "n_tested": {"singles": sum("|" not in k for k in st_old),
                                                                                 "pairs": sum("|" in k for k in st_old)},
                    "dropped_margin": sorted(dropped), "criteria": {"MIN_N": MIN_N, "MAX_DIFF": MAX_DIFF, "MAX_UPPER": MAX_UPPER,
                                                                    "MAX_RATE": MAX_RATE, "PAIR_GAIN": PAIR_GAIN, "DEV_MIN_N": DEV_MIN_N}},
           "band_rate": {"old": rate_old, "dev": rate_dev},
           "picked_before_confirm": {k: {"old": st_old[k], "dev": confirm[k]} for k in picked},
           "common": common, "race": race,
           "union_dev": union_stats(dev, [c["conds"] for c in common], rate_dev) if common else {"n": 0},
           "union_old": union_stats(old, [c["conds"] for c in common], rate_old) if common else {"n": 0},
           "old_all": {k: v for k, v in st_old.items() if v["n"] >= MIN_N}}
    LOGS.mkdir(parents=True, exist_ok=True)
    EXPLORE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if common:
        RULES.write_text(json.dumps({"phase": 119, "source": "reports/phase119_logs/explore.json", "common": common, "race": race},
                                    ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"meta": out["meta"], "band_rate": out["band_rate"], "n_picked": len(picked), "n_common": len(common),
                      "n_race": len(race), "union_dev": out["union_dev"], "union_old": out["union_old"]}, ensure_ascii=False, indent=1))
    for c in common:
        print(c["id"], c["label"], "| 2000-19", c["old"]["rec"], f"{c['old']['diff'] * 100:+.1f}pt", c["old"].get("ci"),
              "| 2021-24", c["dev"].get("rec"), f"{c['dev']['diff'] * 100:+.1f}pt" if c["dev"]["n"] else "-", c["dev"].get("ci"))
    for r in race:
        print(r["id"], r["race"], r["label"], "| 2000-19", r["old"]["rec"], f"{r['old']['diff'] * 100:+.1f}pt", "| 2021-24", r["dev"])
    return 0


# ---------- 固定・サイト・記録 ----------
def load_rules() -> dict | None:
    try:
        return json.loads(RULES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_fixed(check: bool = True) -> dict:
    d = json.loads(FIXED.read_text(encoding="utf-8"))
    if check:
        bad = [p for p, h in d["hashes"].items() if sha256_file(ROOT / p) != h]
        if bad:
            raise SystemExit(f"固定の後に変わったファイルがあります: {bad}")
    return d


_ok: bool | None = None


def fixed_ok() -> bool:
    global _ok
    if _ok is None:
        try:
            d = json.loads(FIXED.read_text(encoding="utf-8"))
            _ok = all(sha256_file(ROOT / p) == h for p, h in d["hashes"].items())
        except (OSError, ValueError, KeyError):
            _ok = False
    return _ok


def fix() -> int:
    if FIXED.exists():
        print(f"既に固定済みです: {FIXED}")
        return 1
    ex = json.loads(EXPLORE.read_text(encoding="utf-8"))
    today = date.today()
    d = {"fixed_on": today.isoformat(), "start": (today + timedelta(days=1)).isoformat(), "end": END, "eval_from": EVAL_FROM,
         "band_rate_dev": ex["band_rate"]["dev"], "band_rate_old": ex["band_rate"]["old"],
         "explore_sha256": sha256_file(EXPLORE), "hashes": {p: sha256_file(ROOT / p) for p in HASHED}}
    FIXED.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: d[k] for k in ("fixed_on", "start", "end")}, ensure_ascii=False), "| fixed.json sha256", sha256_file(FIXED))
    return 0


def hits(idx: gt.Index, wc_of: dict, rules: dict, rid: str, date_: str, grade: str | None, name: str | None, tcode, surface, distance,
         horses: list[dict]) -> dict:
    """horses: [{hid, num, frame, jockey_id, sex, age, wc}] → {hid: {"common": [id], "race": [id], "conds": [...]}}。
    人気は受け取らない(条件に使わない)。"""
    name = gt.canon(name)
    ages = [h.get("age") for h in horses if h.get("age")]
    mixed_age, mixed_sex = any(a >= 4 for a in ages), any(h.get("sex") in ("牡", "セ") for h in horses)
    out = {}
    for h in horses:
        prev = idx.prev_of(h["hid"], date_) if h.get("hid") else None
        c = set(conds(idx, h.get("hid"), date_, grade, surface, distance, h.get("frame"), h.get("jockey_id"), sex=h.get("sex"),
                      age=h.get("age"), wc=h.get("wc"), aff=h.get("aff"), mixed_age=mixed_age, mixed_sex=mixed_sex,
                      prev_wc=wc_of.get((h["hid"], prev[1])) if prev and h.get("hid") else None))
        com = [r["id"] for r in rules.get("common", []) if set(r["conds"]) <= c]
        rc = [r["id"] for r in rules.get("race", []) if r["race"] == name and tuple(r["course"]) == (tcode, surface, distance)
              and set(r["conds"]) <= c]
        if com or rc:
            out[h["hid"]] = {"common": com, "race": rc, "conds": sorted(c)}
    return out


def period() -> tuple[str, str] | None:
    try:
        d = json.loads(FIXED.read_text(encoding="utf-8"))
        return d["start"], d["end"]
    except (OSError, ValueError, KeyError):
        return None


def record(row: dict, hit: dict, num_of: dict, pre_pop: dict, now=None, log_dir: Path = LOG_DIR) -> bool:
    """発走前の自動の予想の時点だけ 1 行(site_signals.record の守りをそのまま使う)。post_hoc は書かない。"""
    per = period()
    if per is None or not fixed_ok() or not (per[0] <= row.get("date", "") <= per[1]) or row.get("post_hoc"):
        return False
    a1 = row.get("a1")
    if not (a1 and a1[1] in ("pre", "auto")):
        return False
    import site_signals
    horses = {str(num_of[h]): {"hid": h, "common": v["common"], "race": v["race"], "pre_pop": pre_pop.get(h)} for h, v in hit.items() if h in num_of}
    if not horses:
        return False
    return site_signals.record(KIND, row["rid"], row["date"], row.get("post_time"), a1[0]["predicted_at"], horses, {}, now=now, log_dir=log_dir)


if __name__ == "__main__":
    if "--counts" in sys.argv:
        raise SystemExit(counts())
    if "--run" in sys.argv:
        raise SystemExit(run())
    if "--fix" in sys.argv:
        raise SystemExit(fix())
    print(__doc__)
