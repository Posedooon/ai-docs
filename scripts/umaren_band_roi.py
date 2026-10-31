"""phase171: 中央の馬連の「土台」を発走前(T−10)の馬連オッズで作る(reports/phase171_umaren_t10_base_design.md v1)。記述と表示だけ。

- 期間 2020-01-05〜2023-09-30(market_band_roi の中央の上限と同じ)。T = 予定の発走(phase146 post_times.json)− 10 分。
- 値段: keiba_jv_umaren.db の区分 1 の、T 以前で最新・T − 5 分より新しい物(phase146 の snapshot と同じ片側の窓)。生きている組 = flag ok・cap。
- 主: T−10 の馬連オッズの帯ごとに、全部の組を 1 組 100 円で買ったときの市場の回収率。副 S1: T−10 の単勝(0B41)で最も低いオッズ < 1.5 のレースの、
  抜けた馬 − 次にオッズの低い 3 頭の馬連 3 点(同じオッズは馬番の小さい順、site_market.standout と同じ)。
- 払戻は keiba_hist.db の馬連(確定)。T の後の取消を含む組は返還として外す。除外: 取消を除いた出走 5 頭未満・馬連の払戻の行なし。
- counts は件数・欠けの理由・入力の指紋だけ(着順・払戻は読まない)。run は 1 回(counts がコミット済み・入力が同じ・oos_ledger に開始の行)。
- 0B41・0B42 の取得中(jvlink.lock・タスク)は DB を開かない。

使い方: uv run python scripts/umaren_band_roi.py counts | run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import phase146_retro as pr  # noqa: E402
import site_market  # noqa: E402
from jvodds import db as jdb  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402
from jvodds.r1_umaren import check_jv_free, pair_key  # noqa: E402
from market_band_roi import summarize  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase171_logs"
COUNTS = LOGS / "counts.json"
OUT = ROOT / "config" / "market_umaren_roi.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase171 馬連の土台 run の開始の行"
PERIOD = ("2020-01-05", "2023-09-30")
WINDOW_MIN = 5
ALIVE = ("ok", "cap")
MIN_STARTERS = 5
MAX_MISSING = 0.05
BANDS = (("<5", 0, 5), ("5-10", 5, 10), ("10-20", 10, 20), ("20-50", 20, 50), ("50-100", 50, 100), ("100-300", 100, 300), ("300+", 300, float("inf")))


def band_of(o: float) -> str:
    return next(lab for lab, lo, hi in BANDS if lo <= o < hi)


def umaren_snapshot(conn, rid: str, t: datetime) -> tuple[str, dict[str, float]] | None:
    """T 以前で最新の区分 1。発表が T − WINDOW_MIN より古ければ欠け。生きている組の {組: 倍率}。"""
    r = udb.as_of_umaren(conn, rid, pr.iso(t))
    if r is None:
        return None
    at, pairs = r
    if datetime.fromisoformat(at) < t - timedelta(minutes=WINDOW_MIN):
        return None
    return at, {k: float(v["odds"]) for k, v in pairs.items() if v.get("flag") in ALIVE and v.get("odds")}


def s1_pairs(win: dict[int, float] | None) -> list[str]:
    """T−10 の単勝で抜けた馬(< 1.5)− 次の 3 頭の組。抜けた馬がいなければ []。"""
    s = site_market.standout(win or {}, num_of=int)
    if s is None:
        return []
    a, rivals = s
    return [f"{min(a, b):02d}-{max(a, b):02d}" for b in rivals]


def load(with_results: bool):
    check_jv_free()
    hist = pr.ro(pr.HIST_DB)
    races = pr.load_races(hist, *PERIOD)
    pr.attach_post(races)
    jv, uj = jdb.connect_ro(), udb.connect_ro()
    pr.attach_odds(jv, races, with_tstar=False)  # r.t10 = T−10 の生きている馬の単勝
    reasons, snaps = Counter(), {}
    for rid in sorted(races):
        r = races[rid]
        if r.post is None:
            reasons["no_post"] += 1
            continue
        if r.post_n != 1:
            reasons["post_ambiguous"] += 1
            continue
        t = pr.post_dt(r.date, r.post) - timedelta(minutes=10)
        cut = udb.retained_from(uj, rid)
        if cut is None:
            reasons["not_fetched"] += 1
            continue
        if pr.iso(t) < cut:
            reasons["not_retained"] += 1
            continue
        s = umaren_snapshot(uj, rid, t)
        if s is None or not s[1]:
            reasons["no_t10"] += 1
            continue
        snaps[rid] = s
    jv.close()
    uj.close()
    if with_results:
        pr.attach_results(hist, races)
    hist.close()
    return races, snaps, reasons


def fingerprint(races, snaps) -> str:
    rows = [[rid, races[rid].post, snaps[rid][0], sorted(snaps[rid][1].items()), sorted((races[rid].t10 or {}).items())] for rid in sorted(snaps)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def race_bets(r: pr.Race, odds: dict[str, float]) -> dict | None:
    """1 レース分。{"bands": {帯: [(点数, 払戻, 的中)]}, "s1": (点数, 払戻, 的中) か None}。対象外なら None。"""
    gone = {n for n, x in r.runners.items() if x.scratched}
    if len(r.runners) - len(gone) < MIN_STARTERS or "馬連" not in r.pay:
        return None
    pay = {pair_key(k): v for k, v in r.pay["馬連"].items()}
    live = {k: o for k, o in odds.items() if not ({int(x) for x in k.split("-")} & gone)}
    bands: dict[str, list[int]] = {}
    for k, o in live.items():
        v = bands.setdefault(band_of(o), [0, 0, 0])
        y = pay.get(k, 0) or 0
        v[0] += 1
        v[1] += y
        v[2] += int(y > 0)
    s1 = None
    sp = s1_pairs(r.t10)
    if sp:
        ys = [pay.get(k, 0) or 0 for k in sp if k in live]
        s1 = [len(ys), sum(ys), int(any(ys))]
    return {"bands": bands, "s1": s1}


def tally(races, snaps) -> dict:
    cell = lambda: defaultdict(lambda: [0, 0, 0, 0])  # noqa: E731  日付 → [購入, 払戻, 点数, 的中]
    by_band, s1 = defaultdict(cell), cell()
    used, skipped, s1_races, max_date = 0, 0, 0, None
    for rid in sorted(snaps):
        r = races[rid]
        c = race_bets(r, snaps[rid][1])
        if c is None:
            skipped += 1
            continue
        used += 1
        max_date = max(max_date or r.date, r.date)
        for b, (n, y, h) in c["bands"].items():
            v = by_band[b][r.date]
            v[0] += 100 * n
            v[1] += y
            v[2] += n
            v[3] += h
        if c["s1"] is not None and c["s1"][0]:
            s1_races += 1
            v = s1[r.date]
            v[0] += 100 * c["s1"][0]
            v[1] += c["s1"][1]
            v[2] += c["s1"][0]
            v[3] += c["s1"][2]
    return {"races_used": used, "races_skipped": skipped, "max_date": max_date,
            "bands": {b: summarize(by_band[b]) for b, _lo, _hi in BANDS}, "s1": {"races": s1_races, "umaren_3": summarize(s1)}}


def cmd_counts(_a) -> int:
    if COUNTS.exists():
        raise SystemExit("counts.json が既にある(1 回だけ)")
    races, snaps, reasons = load(with_results=False)
    n = len(races)
    s1 = sum(1 for rid in snaps if s1_pairs(races[rid].t10))
    out = {**pr.meta({"script_sha256": pr.sha256_file(THIS)}), "period": list(PERIOD), "races": n, "with_t10": len(snaps),
           "missing_share": round(1 - len(snaps) / n, 4) if n else None, "reasons": dict(reasons), "s1_races": s1,
           "pairs": sum(len(s[1]) for s in snaps.values()), "input_sha256": fingerprint(races, snaps),
           "note": "件数だけ。着順・払戻は読んでいない"}
    out["gate"] = {"missing_ok": out["missing_share"] is not None and out["missing_share"] <= MAX_MISSING}
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def guard_run() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} が既にある(run は 1 回)")
    for p in (THIS, COUNTS, pr.POST_TABLE):
        if not pr.committed_clean(p):
            raise SystemExit(f"{p.relative_to(ROOT).as_posix()} がコミットされていないか変更がある")
    c = json.loads(COUNTS.read_text(encoding="utf-8"))
    if not c["gate"]["missing_ok"]:
        raise SystemExit("counts の欠けが 5% を超えている(相談)")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に「{LEDGER_MARK}」が無い")
    return c


def cmd_run(_a) -> int:
    c = guard_run()
    races, snaps, _reasons = load(with_results=True)
    fp = fingerprint(races, snaps)
    if fp != c["input_sha256"]:
        raise SystemExit("入力の指紋が counts と違う")
    r = tally(races, snaps)
    if (r["max_date"] or "") > PERIOD[1]:
        raise SystemExit(f"上限より後の日付 {r['max_date']} を読んだ")
    out = {"phase": "phase171", **pr.meta({"script_sha256": pr.sha256_file(THIS)}), "counts_sha256": pr.sha256_file(COUNTS), "input_sha256": fp,
           "definition": {"time": "予定の発走 − 10 分の区分 1(T − 5 分より古ければ欠け)", "bands": [b for b, _lo, _hi in BANDS], "unit_yen": 100,
                          "payout": "keiba_hist.db の馬連(確定)。T の後の取消を含む組は返還として外す",
                          "exclude": f"取消を除いた出走 {MIN_STARTERS} 頭未満・馬連の払戻の行なし",
                          "s1": "T−10 の単勝の最も低いオッズ < 1.5 のレースの、抜けた馬 − 次の 3 頭の馬連 3 点",
                          "ci": "開催日のまとまりの 95%(デルタ法)", "note": "市場の平均。買い目の回収率でも見込みでもない"},
           "period": list(PERIOD), **r}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k in ("races_used", "races_skipped", "bands", "s1")}, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="中央の馬連の土台(T−10、phase171)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("counts")
    sub.add_parser("run")
    a = ap.parse_args(argv)
    return {"counts": cmd_counts, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
