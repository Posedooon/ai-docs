"""phase162 H114: H113 の問いを過去の T−10(2025-01〜2026-09)で 1 回だけ判定する(reports/phase162_h114_retro_design.md)。

使い方:
  python scripts/h114_retro.py counts   件数・欠けの割合・発走前の記録の sha だけ(1 回。着順・払戻は読まない)。250 頭の門と 5% の欠けの門
  python scripts/h114_retro.py run      判定(1 回)。counts の門を通り、台帳に開始の行があり、records の sha が一致し、未コミットの変更が無いときだけ

定義・主の量・残す規則は H113(phase160 D1〜D7)と同じ。部品は scripts/h113_forward.py から import する(h113_forward.py は H113 の固定の対象なので変えない)。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h113_forward as h  # noqa: E402

LOG = ROOT / "reports" / "phase162_logs"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase162 H114 run の開始の行"
RECORDS = LOG / "records.jsonl"
COUNTS = LOG / "counts.json"
RUN = LOG / "run.json"
GUARDED = ("scripts/h114_retro.py", "scripts/h113_forward.py", "scripts/jvodds/db.py", "uv.lock")
SPEC = {"period": ("2025-01-01", "2026-09-30"), "n_target": 250, "max_missing_share": 0.05, "alpha_one_sided": 0.025,
        "n_boot": 10_000, "seed": 0,
        "main": "印(初出走馬の割合 ≥ 1/4 の未勝利戦の既走の T−10 人気 1〜3)の複勝の回収率の点と、印 − 対照(割合 < 1/4)の差。開催日のブロックのブートストラップ 95%",
        "keep_rule": "印の回収率の点 ≥ 1.00 かつ 差の 95% 区間の下限 > 0(H113 D7 と同じ)",
        "axis2": "印の回収率の 95% 区間の上限 < 1.00 なら「100% は今回のデータで排除できた」、下限 > 1.00 なら「100% より良い」"}


def gate(t: dict) -> dict:
    """counts の門(結果を読む前)。high の印の頭数と欠けの割合。"""
    ok_n = t["high_marks"] >= SPEC["n_target"]
    ok_miss = t["missing_share"] <= SPEC["max_missing_share"]
    return {"n_ok": ok_n, "missing_ok": ok_miss, "pass": ok_n and ok_miss}


def axes(main: dict) -> dict:
    """2 軸の読み(設計 D6)。roi_stats の分位は [2.5, 5, 50, 95, 97.5]%。"""
    d, r = main.get("diff_q"), main.get("roi_mark_q")
    a1 = "区別できない"
    if d:
        a1 = "差は 0 より良い" if d[0] > 0 else ("差は 0 より悪い" if d[4] < 0 else "区別できない")
    a2 = "区別できない"
    if r:
        a2 = "100% より良い" if r[0] > 1.0 else ("100% は今回のデータで排除できた" if r[4] < 1.0 else "区別できない")
    return {"axis1": a1, "axis2": a2, "keep": bool(main.get("keep"))}


def by_year(recs: list[dict]) -> dict:
    out: dict = {}
    for r in recs:
        y = out.setdefault(r["date"][:4], {"high_races": 0, "high_marks": 0, "low_races": 0, "low_marks": 0})
        y[f"{r['group']}_races"] += 1
        y[f"{r['group']}_marks"] += len(r["marks"])
    return out


def run_counts(now=lambda: datetime.now(h.JST)) -> dict:
    if RECORDS.exists() or COUNTS.exists():
        raise SystemExit("records.jsonl か counts.json があるので止める(counts は 1 回)")
    recs, reasons = h.collect(SPEC["period"], with_t3=False)
    recs = [r for r in recs if SPEC["period"][0] <= r["date"] <= SPEC["period"][1]]
    b = h.dumps_records(recs)
    t = h.tally(recs, reasons)
    out = {"made_at": now().isoformat(timespec="seconds"), "head": h.head(), "period": list(SPEC["period"]), "records_sha": h.sha_bytes(b),
           **t, "by_year": by_year(recs), "gate": gate(t), "note": "件数だけ。着順・払戻は読んでいない"}
    LOG.mkdir(parents=True, exist_ok=True)
    RECORDS.write_bytes(b)
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def drop_top(rows: list) -> float | None:
    if len(rows) < 2:
        return None
    rest = sorted(rows, key=lambda x: x[3])[:-1]
    return round(sum(x[3] for x in rest) / sum(x[2] for x in rest), 4)


def run_judge(now=lambda: datetime.now(h.JST)) -> dict:
    if RUN.exists():
        raise SystemExit("run.json があるので止める(1 回)")
    if not COUNTS.exists() or not RECORDS.exists():
        raise SystemExit("counts を先に")
    c = json.loads(COUNTS.read_text(encoding="utf-8"))
    if not c["gate"]["pass"]:
        raise SystemExit(f"counts の門を通っていない: {c['gate']}(high の印 {c['high_marks']} 頭、欠け {c['missing_share']})。判定しない")
    b = RECORDS.read_bytes()
    if h.sha_bytes(b) != c["records_sha"]:
        raise SystemExit("records.jsonl の sha が counts と違う(止める)")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に「{LEDGER_MARK}」が無い")
    d = h.dirty(GUARDED)
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    recs = [json.loads(x) for x in b.decode("utf-8").splitlines() if x.strip()]
    high = [r for r in recs if r["group"] == "high"]
    low = [r for r in recs if r["group"] == "low"]
    strict = [r for r in recs if r["strict"]]
    nb, sd = SPEC["n_boot"], SPEC["seed"]
    m_rows, m_status = h.payout_rows(high)
    c_rows, c_status = h.payout_rows(low)
    for name, st in (("印", m_status), ("対照", c_status)):
        n = st["bets"] + st["no_payout_row"] + st["no_result"]
        if n and (st["no_payout_row"] + st["no_result"]) / n > h.SPEC["max_no_payout_share"]:
            raise SystemExit(f"{name}: 払戻の行か結果が無い頭が {st} で上限を超える。取り込みを確かめてから(run は書いていない)")
    main = h.roi_stats(m_rows, c_rows, nb, sd)
    years = sorted({r["date"][:4] for r in recs})
    out = {"made_at": now().isoformat(timespec="seconds"), "head": h.head(), "records_sha": c["records_sha"], "period": c["period"],
           "status": {"mark": m_status, "ctrl": c_status}, "main": main, "reading": axes(main), "keep_rule": SPEC["keep_rule"],
           "secondary": {
               "by_year": {y: h.roi_stats([x for x in m_rows if x[0][:4] == y], [x for x in c_rows if x[0][:4] == y], nb, sd + 20 + i) for i, y in enumerate(years)},
               "strict_1_3": h.roi_stats(h.payout_rows(strict)[0], c_rows, nb, sd + 1),
               "by_rank": {str(k): h.roi_stats([x for x in m_rows if x[1] == k], [x for x in c_rows if x[1] == k], nb, sd + 2 + k) for k in (1, 2, 3)},
               "win": h.roi_stats(h.payout_rows(high, "単勝")[0], h.payout_rows(low, "単勝")[0], nb, sd + 9),
               "mark_roi_without_top1": drop_top(m_rows)},
           "note": "副から新しい仮説は立てない。再試はしない(設計 D9・D10)"}
    LOG.mkdir(parents=True, exist_ok=True)
    RUN.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    out = run_counts() if a.mode == "counts" else run_judge()
    print(json.dumps({k: v for k, v in out.items() if k not in ("secondary",)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
