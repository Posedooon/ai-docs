"""phase197 突き合わせ: keiba_jv.db(JV-Data)と keiba_hist.db・keiba.db(netkeiba)を項目ごとに比べる(設計 D6・D7・D7-既知)。

使い方: uv run python scripts/phase197_parity.py   → reports/phase197_logs/parity_*.json

- 期間: 2020-01〜2023-09 は keiba_hist.db、2023-10〜2025-12 と 2026-10〜 は keiba.db。
- 取り置き 2026-01〜09 はレース数・頭数だけ(項目は比べない。research_policy 14.7)。
- 分類: eq(一致)/ nk_null(keiba.db が空で JV に値、K1)/ jv_null / diff。まれな型と払戻は全件の一覧。
DB はどれも読み取り専用で開く。
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.model_v2 import class_bucket, extract_prize_log, is_debut_race, is_jump_race  # noqa: E402

JV, MAIN, HIST = ROOT / "keiba_jv.db", ROOT / "keiba.db", ROOT / "keiba_hist.db"
LOG = ROOT / "reports" / "phase197_logs"
PERIODS = (("hist", HIST, "2020-01-01", "2023-09-30"), ("main", MAIN, "2023-10-01", "2025-12-31"),
           ("recent", MAIN, "2026-10-01", "2099-12-31"))
HOLDOUT = (MAIN, "2026-01-01", "2026-09-30")
RACE_FIELDS = ("track_code", "surface", "distance_m", "direction", "weather", "track_condition", "head_count", "grade",
               "race_name")
COND_FIELDS = ("jump", "debut", "class", "prize")  # K4
ENTRY_FIELDS = ("horse_id", "post_position", "horse_name", "sex_age", "weight_carried", "jockey_id", "jockey_name",
                "trainer", "affiliation", "body_weight", "body_weight_diff", "finish_position", "time", "margin",
                "passing_order", "final_3f", "win_odds", "popularity")
RARE_COLS = ("finish_position", "time", "margin", "win_odds", "popularity")
SOFT = {"race_name"}  # K3: 一致率は出すが合格の条件にしない
EXAMPLES = 20
LIST_CAP = 3000


def ro(p: Path) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def same(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        try:
            return a is not None and b is not None and math.isclose(float(a), float(b), abs_tol=1e-6)
        except (TypeError, ValueError):
            return False
    return a == b


def classify(nk, jv) -> str:
    if nk is None and jv is None:
        return "eq"
    if nk is None:
        return "nk_null"
    if jv is None:
        return "jv_null"
    return "eq" if same(nk, jv) else "diff"


def cond4(c: str | None) -> dict:
    p = extract_prize_log(c)
    return {"jump": is_jump_race(c), "debut": is_debut_race(c), "class": class_bucket(c),
            "prize": round(p, 6) if p is not None else None}


def trainer_nk(name: str | None) -> str | None:
    """K2: keiba.db の「美浦伊藤圭」の形から所属を外す。"""
    if name is None:
        return None
    for pre in ("美浦", "栗東"):
        if name.startswith(pre) and len(name) > len(pre):
            return name[len(pre):]
    return name


class Tally:
    def __init__(self):
        self.c: dict[str, Counter] = defaultdict(Counter)
        self.ex: dict[str, list] = defaultdict(list)

    def add(self, field: str, nk, jv, key, tie: bool = False) -> None:
        k = classify(nk, jv)
        if k == "diff" and tie:
            k = "tie"  # 同じ単勝オッズの馬どうしの人気の順(どちらも正しい、D7-結果)
        self.c[field][k] += 1
        if k in ("diff", "jv_null") and len(self.ex[field]) < EXAMPLES:
            self.ex[field].append([key, nk, jv])

    def out(self) -> dict:
        res = {}
        for f, c in self.c.items():
            n = sum(c.values())
            bad = c["diff"] + c["jv_null"]
            res[f] = {**dict(c), "n": n, "match_rate": round(1 - bad / n, 6) if n else None, "soft": f in SOFT,
                      "examples": self.ex.get(f, [])}
        return res


def compare_period(jv: sqlite3.Connection, nk: sqlite3.Connection, lo: str, hi: str) -> dict:
    q = "SELECT * FROM races WHERE date BETWEEN ? AND ? AND track_code BETWEEN '01' AND '10'"
    jr = {r["race_id"]: r for r in jv.execute(q, (lo, hi))}
    nr = {r["race_id"]: r for r in nk.execute(q, (lo, hi))}
    both = sorted(set(jr) & set(nr))
    races, entries, rare = Tally(), Tally(), []
    for rid in both:
        a, b = nr[rid], jr[rid]
        for f in RACE_FIELDS:
            races.add(f, a[f], b[f], rid)
        ca, cb = cond4(a["conditions"]), cond4(b["conditions"])
        for f in COND_FIELDS:
            races.add(f"cond_{f}", ca[f], cb[f], rid)
    # 出走表
    qe = ("SELECT e.* FROM entries e JOIN races r USING (race_id) WHERE r.date BETWEEN ? AND ? "
          "AND r.track_code BETWEEN '01' AND '10'")
    je = {(r["race_id"], r["horse_number"]): r for r in jv.execute(qe, (lo, hi))}
    ne = {(r["race_id"], r["horse_number"]): r for r in nk.execute(qe, (lo, hi))}
    jx = {(r["race_id"], r["horse_number"]): r for r in jv.execute(
        "SELECT x.race_id, x.horse_number, x.abnormal, x.dead_heat FROM entries_jv x WHERE x.date BETWEEN ? AND ?", (lo, hi))}
    keys = sorted(k for k in set(je) & set(ne) if k[0] in set(both))
    odds_n = Counter((k[0], je[k]["win_odds"]) for k in je if je[k]["win_odds"] is not None)
    for k in keys:
        a, b = ne[k], je[k]
        tie = b["win_odds"] is not None and odds_n[(k[0], b["win_odds"])] > 1
        for f in ENTRY_FIELDS:
            if f == "trainer":
                entries.add(f, trainer_nk(a["trainer_name"]), b["trainer_name"], k)
            elif f == "affiliation":
                if a["affiliation"] is not None:  # K2
                    entries.add(f, a["affiliation"], b["affiliation"], k)
            else:
                entries.add(f, a[f], b[f], k, tie=(f == "popularity" and tie))
        x = jx.get(k)
        types = [t for t in ((x["abnormal"] if x else None), ("同着" if x and x["dead_heat"] else None)) if t]
        for t in types:
            ok = all(same(a[c], b[c]) or (a[c] is None and b[c] is None) or (c == "popularity" and tie) for c in RARE_COLS)
            rare.append({"type": t, "key": list(k), "ok": ok,
                         **({} if ok else {"nk": {c: a[c] for c in RARE_COLS}, "jv": {c: b[c] for c in RARE_COLS}})})
    # keiba.db で着順が空なのに JV では異常区分が無い行(netkeiba だけの欠け)
    nk_only_blank = [list(k) for k in keys if ne[k]["finish_position"] is None and not (jx.get(k) and jx[k]["abnormal"])]
    # 払戻
    pay_ok, pay_bad = 0, []
    qp = "SELECT race_id, bet_type, combination, payout_yen, popularity_rank FROM payouts WHERE race_id IN ({})"
    for i in range(0, len(both), 500):
        chunk = both[i:i + 500]
        ph = ",".join("?" * len(chunk))
        jp, np_ = defaultdict(set), defaultdict(set)
        for r in jv.execute(qp.format(ph), chunk):
            jp[r[0]].add(tuple(r)[1:])
        for r in nk.execute(qp.format(ph), chunk):
            np_[r[0]].add(tuple(r)[1:])
        for rid in chunk:
            if jp[rid] == np_[rid]:
                pay_ok += 1
            else:
                amt = {t[:3] for t in jp[rid]} == {t[:3] for t in np_[rid]}
                pay_bad.append({"race_id": rid, "amounts_equal": amt, "only_nk": sorted(np_[rid] - jp[rid]),
                                "only_jv": sorted(jp[rid] - np_[rid])})
    rare_by = Counter(r["type"] for r in rare)
    rare_ok = Counter(r["type"] for r in rare if r["ok"])
    return {
        "races": {"jv": len(jr), "nk": len(nr), "both": len(both), "only_jv": sorted(set(jr) - set(nr))[:LIST_CAP],
                  "only_nk": sorted(set(nr) - set(jr))[:LIST_CAP]},
        "entries": {"jv": len(je), "nk": len(ne), "both": len(keys),
                    "only_jv": [list(k) for k in sorted(set(je) - set(ne)) if k[0] in set(both)][:LIST_CAP],
                    "only_nk": [list(k) for k in sorted(set(ne) - set(je)) if k[0] in set(both)][:LIST_CAP]},
        "race_fields": races.out(), "entry_fields": entries.out(),
        "rare": {"by_type": {t: {"n": rare_by[t], "ok": rare_ok[t]} for t in sorted(rare_by)},
                 "mismatches": [r for r in rare if not r["ok"]][:LIST_CAP]},
        "nk_blank_without_abnormal": {"n": len(nk_only_blank), "list": nk_only_blank[:LIST_CAP]},
        # (c) は金額・組だけで判定(払戻の人気の順は参考)
        "payouts": {"races_equal": pay_ok, "races_diff": len(pay_bad),
                    "amounts_diff": sum(1 for p in pay_bad if not p["amounts_equal"]),
                    "amounts_equal_but_pop_diff": sum(1 for p in pay_bad if p["amounts_equal"]),
                    "list": sorted(pay_bad, key=lambda p: p["amounts_equal"])[:LIST_CAP]},
    }


def holdout_counts(jv: sqlite3.Connection, nk: sqlite3.Connection, lo: str, hi: str) -> dict:
    """取り置き: レース数・頭数だけ(項目は読まない)。"""
    def n(c, sql):
        return c.execute(sql, (lo, hi)).fetchone()[0]
    rq = "SELECT COUNT(*) FROM races WHERE date BETWEEN ? AND ? AND track_code BETWEEN '01' AND '10'"
    eq = ("SELECT COUNT(*) FROM entries e JOIN races r USING (race_id) WHERE r.date BETWEEN ? AND ? "
          "AND r.track_code BETWEEN '01' AND '10'")
    return {"races": {"jv": n(jv, rq), "nk": n(nk, rq)}, "entries": {"jv": n(jv, eq), "nk": n(nk, eq)}}


def verdict(res: dict) -> dict:
    """設計 D7 の (a)〜(d) を機械的に出す(最終の判断は報告で)。"""
    out = {}
    for name, r in res["periods"].items():
        a = not r["races"]["only_jv"] and not r["races"]["only_nk"] and not r["entries"]["only_jv"] and not r["entries"]["only_nk"]
        b = all(v["n"] == v["ok"] for v in r["rare"]["by_type"].values())
        c = r["payouts"]["amounts_diff"] == 0
        low = sorted(f for f, v in {**r["race_fields"], **r["entry_fields"]}.items()
                     if not v["soft"] and v["match_rate"] is not None and v["match_rate"] < 0.999)
        out[name] = {"a_counts": a, "b_rare_100": b, "c_payouts": c, "d_fields_below_999": low}
    return out


def main() -> int:
    jv = ro(JV)
    jv_max = jv.execute("SELECT MAX(date) FROM races").fetchone()[0]  # TARGET の最後の更新までだけ比べる
    res = {"run_at": datetime.now().astimezone().isoformat(timespec="seconds"), "jv_max_date": jv_max, "periods": {}}
    for name, db, lo, hi in PERIODS:
        hi = min(hi, jv_max)
        nk = ro(db)
        res["periods"][name] = {"db": db.name, "from": lo, "to": hi, **compare_period(jv, nk, lo, hi)}
        nk.close()
    nk = ro(HOLDOUT[0])
    res["holdout_counts_only"] = holdout_counts(jv, nk, HOLDOUT[1], HOLDOUT[2])
    nk.close()
    res["verdict"] = verdict(res)
    LOG.mkdir(parents=True, exist_ok=True)
    out = LOG / f"parity_{datetime.now():%Y%m%d%H%M%S}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    brief = {name: {"races": {k: v for k, v in r["races"].items() if not isinstance(v, list)} |
                    {"only_jv": len(r["races"]["only_jv"]), "only_nk": len(r["races"]["only_nk"])},
                    "entries_only": [len(r["entries"]["only_jv"]), len(r["entries"]["only_nk"])],
                    "payouts_amount_diff": r["payouts"]["amounts_diff"], "payouts_pop_diff": r["payouts"]["amounts_equal_but_pop_diff"],
                    "rare": r["rare"]["by_type"]}
             for name, r in res["periods"].items()}
    print(json.dumps({"brief": brief, "holdout": res["holdout_counts_only"], "verdict": res["verdict"]}, ensure_ascii=False))
    print(f"結果: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
