"""phase163 H115(金の問い、族 (a) 片側 0.025): 中央 S1(1 番人気の単勝 < 1.5)の複勝は、危険度 R ≤ 1 に限れば 100% に届き、R ≥ 2 より回収率が高いか。
過去ブロック 中央 2014-06-07〜2019-12-28(取得の前に登録)。版は登録の version(final = 確定単勝 / t10 = 0B41 の T−10)。

使い方:
  python scripts/h115_s1_floor.py counts [--dry]   件数・欠け・records の sha だけ(1 回。着順・払戻は読まない)。--dry は dev DB(2021〜2024)で形を確かめる
  python scripts/h115_s1_floor.py run    [--dry]   判定(1 回)。counts の門・台帳の開始の行・records の sha・未コミット・登録の sha

主: 印(R ≤ 1 の S1 の複勝 100 円)の回収率の点と 印 − 対照(R ≥ 2 の S1)の差。開催日ブロックのブートストラップ 10,000 回・seed 0。
残す規則: 点 ≥ 1.00 かつ 差の 95% 区間の下限 > 0。軸 2 = 100% の排除 / 確認(H113 D6・H114 と同じ)。
副(新しい仮説を立てない): S1 全体、年ごとの向き、R の本数ごと、最高額 1 件を除く、混入を除いた版。再試はしない。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h113_forward as h  # noqa: E402
import h114_retro as h114  # noqa: E402
from jvhist import retro_common as rc  # noqa: E402
from jvhist import retro_io as io  # noqa: E402

NAME = "h115"
SPEC = {"n_target": 400, "max_missing_share": 0.05, "alpha_one_sided": 0.025, "n_boot": 10_000, "seed": 0, "unit_yen": 100,
        "s1_odds": rc.S1_ODDS, "mark": "S1 の 1 番人気で R ≤ 1(R2〜R4 の JV 版)", "ctrl": "S1 の 1 番人気で R ≥ 2",
        "keep_rule": "印の複勝の回収率の点 ≥ 1.00 かつ 印 − 対照 の差の 95% 区間の下限 > 0(M = 1.00)",
        "axis2": "印の回収率の 95% 区間の上限 < 1.00 なら「100% は今回のデータで排除できた」、下限 > 1.00 なら「100% より良い」",
        "n_expected": 700, "note": "v1.3 で固定(2026-10-31、設計 §9): n_target 400 は判定の下限(割れば判定しない)、見込み 700(2021〜24 の S1 514 → 5.5 年)"}


def mark_records(recs: list[dict]) -> list[dict]:
    """S1 のレースだけ。marks = R ≤ 1 の 1 番人気、ctrl = R ≥ 2 の 1 番人気(どちらも 1 頭)。"""
    out = []
    for r in recs:
        if not r["s1"]:
            continue
        n = str(r["s1_num"])
        rs = r["rsum"][n]
        out.append({**r, "marks": [int(n)] if rs <= 1 else [], "ctrl": [int(n)] if rs >= 2 else [], "rsum_top": rs})
    return out


def tally(s1: list[dict], reasons: dict, n_target_races: int) -> dict:
    n_mark = sum(len(r["marks"]) for r in s1)
    n_ctrl = sum(len(r["ctrl"]) for r in s1)
    missing = sum(reasons.values())
    share = missing / (n_target_races + missing) if (n_target_races + missing) else 0.0
    return {"s1_races": len(s1), "marks": n_mark, "ctrl": n_ctrl, "target_races": n_target_races, "missing": missing,
            "missing_share": round(share, 4), "reasons": reasons,
            "by_year": rc.by_year(s1, lambda r: {"s1": 1, "marks": len(r["marks"]), "ctrl": len(r["ctrl"])}),
            "by_rsum": {str(k): sum(1 for r in s1 if r["rsum_top"] == k) for k in (0, 1, 2, 3)}}


def gate(t: dict) -> dict:
    ok_n = t["marks"] >= SPEC["n_target"]
    ok_miss = t["missing_share"] <= SPEC["max_missing_share"]
    return {"n_ok": ok_n, "missing_ok": ok_miss, "pass": ok_n and ok_miss}


def run_counts(dry: bool, version: str | None) -> dict:
    p = io.Paths(NAME, dry)
    version = version or (rc.load_registration()["version"] if not dry else "final")
    conn, jv, period = io.open_inputs(dry, version)
    recs, reasons = rc.collect(conn, period, version, jv)
    conn.close()
    s1 = mark_records(recs)
    t = tally(s1, reasons, len(recs))
    return io.write_counts(p, s1, {**t, "gate": gate(t), "spec": SPEC}, version, period)


def run_judge(dry: bool) -> dict:
    p = io.Paths(NAME, dry)
    c, recs = io.check_run(p)
    conn = rc.ro(rc.DEV_DB if dry else rc.HIST_DB)
    nb, sd = SPEC["n_boot"], SPEC["seed"]
    m_rows, m_st = rc.payout_rows(conn, recs, "marks")
    c_rows, c_st = rc.payout_rows(conn, recs, "ctrl")
    for name, st in (("印", m_st), ("対照", c_st)):
        n = st["bets"] + st["no_payout_row"]
        if n and st["no_payout_row"] / n > 0.01:
            raise SystemExit(f"{name}: 払戻の行が無い頭が {st} で上限を超える。取り込みを確かめてから(run は書いていない)")
    main = h.roi_stats(m_rows, c_rows, nb, sd)
    years = sorted({r["date"][:4] for r in recs})
    mix = io.mix_ids()
    no_mix = [r for r in recs if r["rid"] not in mix]
    all_rows = m_rows + c_rows
    out = {"status": {"mark": m_st, "ctrl": c_st}, "main": main, "reading": h114.axes(main), "keep_rule": SPEC["keep_rule"], "spec": SPEC,
           "secondary": {
               "s1_all": h.roi_stats(all_rows, [], nb, sd + 1),
               "by_year": {y: h.roi_stats([x for x in m_rows if x[0][:4] == y], [x for x in c_rows if x[0][:4] == y], nb, sd + 20 + i)
                           for i, y in enumerate(years)},
               "by_rsum": {str(k): h.roi_stats(rc.payout_rows(conn, [r for r in recs if r["rsum_top"] == k], "marks" if k <= 1 else "ctrl")[0], [], nb, sd + 30 + k)
                           for k in (0, 1, 2, 3)},
               "mark_roi_without_top1": h114.drop_top(m_rows),
               "without_mix": h.roi_stats(rc.payout_rows(conn, no_mix, "marks")[0], rc.payout_rows(conn, no_mix, "ctrl")[0], nb, sd + 2),
               "mix_excluded_races": len(recs) - len(no_mix)},
           "note": "副から新しい仮説は立てない。再試はしない(設計 §3)"}
    conn.close()
    return io.write_run(p, out, c)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    ap.add_argument("--dry", action="store_true", help="dev DB(2021〜2024)で形を確かめる。登録・台帳は見ない")
    ap.add_argument("--version", choices=rc.VERSIONS, default=None, help="counts --dry の版(既定 final)。本番は登録の version")
    a = ap.parse_args(argv)
    out = run_counts(a.dry, a.version) if a.mode == "counts" else run_judge(a.dry)
    io.print_json(io.strip_secondary(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
