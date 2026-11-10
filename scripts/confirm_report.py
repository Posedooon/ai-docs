"""確認期間の途中経過(判定ではない)を reports/confirm/weekly_YYYYMMDD.md に出す(phase18、DB は読み取りのみ)。

主指標 = 一括の予想(batch)、副指標 = 発走前の予想(reports/confirm/preregistration.md 修正1)。
判定は 2026-10-03 から8週分がたまった時点で行う。途中経過を見て、判定の時期・モデル・指標は変えない。

判定(修正 2、phase115 A): `--judge` を付けると、判定の日(JUDGE_ON)以降に 1 回だけ reports/confirm/judgement_a1.md を書く。
  3 つの判定: 合格(L > 0)/ 判定できない(L ≤ 0 ≤ U)/ 逆向き(U < 0)。件数が MIN_RACES 未満なら判定不能(件数不足)。
  あわせて v2 の採用条件⑤(買い目 A の実績 ÷ 予測が 0.85〜1.15)を 1 回判定する。途中経過(weekly)では判定の言葉を出さない。

打ち切りの評価(修正 3、phase259): `--early-stop` を付けると、確認期間を EARLY_STOP_TO の開催までで打ち切った評価を 1 回だけ
  reports/confirm/early_stop_a1.md に書く。計算は判定と同じで、期間の終わりだけが違う。登録どおりの判定ではない。
  これを書いた後は `--judge` は止まる。`--counts` は件数だけ(値・的中は出さない)。
"""

from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.tracking import evaluate_predictions, honmei_agreement  # noqa: E402
from keiba_ai.train_v2 import CALIBRATION_RATIO_RANGE, calibration_ratio  # noqa: E402

CONFIRM_FROM = "2026-10-03"
JUDGE_ON = (date.fromisoformat(CONFIRM_FROM) + timedelta(weeks=8)).isoformat()
CRITERIA_COMMITTED = "2026-10-26"  # 修正 2(判定の形)をコミットした日。これ以降のレースだけの版を参考に出す
MIN_RACES = 300  # phase18 の見込み 約 600R の 50%(prereg_h003_h009b の「見込みの 50%」と同じ規則)
KINDS = (("a1:general", "A1(本命)"), ("v2", "v2(影・比較用)"))
JUDGEMENT = ROOT / "reports" / "confirm" / "judgement_a1.md"
EARLY_STOP_TO = "2026-11-08"  # 修正 3(2026-11-10、ユーザーの決定): 確認期間をこの開催日までで打ち切る
EARLY_STOP = ROOT / "reports" / "confirm" / "early_stop_a1.md"
PREREG = ROOT / "reports" / "confirm" / "preregistration.md"


def pct(x):
    return "確認できない" if x is None else f"{x:.1%}"


def ci(c):
    return "確認できない" if c is None else f"{c[0]:+.1%} 〜 {c[1]:+.1%}"


def classify(diff, ci95, n: int) -> str:
    """修正 2 の 3 つの判定(研究方針 5 章の境界の扱い: 端が 0 ちょうどは「区別できない」)。"""
    if n < MIN_RACES or diff is None or ci95 is None:
        return "判定不能(件数不足)"
    lo, hi = ci95
    if lo > 0:
        return "合格"
    if hi < 0:
        return "逆向き"
    return "判定できない"


def ratio5(r: dict) -> dict:
    """採用条件⑤: 買い目 A の実績の的中率 ÷ 予測(hit_probability の平均)と区間(train_v2.calibration_ratio と同じ式)。"""
    n = r.get("plan_races_with_hit_probability") or 0
    pred = r.get("plan_mean_hit_probability")
    hit = r.get("plan_hit_rate")
    out = calibration_ratio({"races": n, "hit_rate": hit, "mean_predicted_hit": pred})
    out["in_range"] = (out["ratio"] is not None and CALIBRATION_RATIO_RANGE[0] <= out["ratio"] <= CALIBRATION_RATIO_RANGE[1])
    out["predicted"] = pred
    out["actual"] = hit
    return out


def _git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return "確認できない"


def weekly(conn, now: datetime) -> list[str]:
    when = (f"確認期間は {EARLY_STOP_TO} で打ち切りました(事前登録の修正 3)。{JUDGE_ON} の判定は行いません。"
            "打ち切りの時点の記述は reports/confirm/early_stop_a1.md(この途中経過は参考の記録)。"
            if has_amend3() else f"判定は {CONFIRM_FROM} から8週分({JUDGE_ON} ごろ)がたまった時点で行います。")
    lines = [f"# 確認期間の途中経過({now:%Y-%m-%d %H:%M})", "",
             f"- **判定ではありません**。{when}",
             "- 主指標: 一括の予想(結果の取り込み後に、凍結したモデルで全レースを同じ条件で作ったもの)の「本命の複勝的中 − 1番人気の複勝的中」(同じレース)。",
             "- 副指標: 発走前の予想(見たレースだけ)。",
             f"- 判定の形(修正 2): 合格 L > 0 / 判定できない / 逆向き U < 0、件数の下限 {MIN_RACES}R。v2 は採用条件⑤(実績÷予測 "
             f"{CALIBRATION_RATIO_RANGE[0]}〜{CALIBRATION_RATIO_RANGE[1]})も 1 回判定。途中経過では判定の言葉を出さない。", ""]
    for kind, label in KINDS:
        lines.append(f"## {label}")
        lines.append("| | レース数 | 本命の複勝率 | 1番人気の複勝率 | 差 | 95%区間 | 95%区間(開催日ブロック、参考) | 買い目Aの的中率 | 未確定 | 本命取消で除外 |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        by_verdict_line = None
        for source, name in (("batch", "**主指標(一括)**"), ("pre_race", "副指標(発走前)")):
            r = evaluate_predictions(conn, kind, CONFIRM_FROM, source=source)
            d = r["paired_diff_honmei_minus_favorite"]
            lines.append(f"| {name} | {r['races_evaluated']}({r['race_days']}日) | {pct(r['honmei_place_rate'])} | {pct(r['favorite_place_rate'])} | "
                         f"{'確認できない' if d is None else f'{d:+.1%}'} | {ci(r['paired_diff_ci95'])} | {ci(r['paired_diff_ci95_day_block(参考)'])} | "
                         f"{pct(r['plan_hit_rate'])} | {r['pending']} | {r['honmei_scratched_excluded']} |")
            if source == "batch" and r["by_verdict"]:
                verdicts = "、".join(f"{v}: {x['races']}R(本命複勝 {pct(x['honmei_place_hits'] / x['races'] if x['races'] else None)}、"
                                     f"A的中 {pct(x['plan_hits'] / x['races'] if x['races'] else None)})"
                                     for v, x in r["by_verdict"].items())
                by_verdict_line = f"- 見送り判断ごと(一括): {verdicts}"
        if by_verdict_line:
            lines.append("")
            lines.append(by_verdict_line)
        ag = honmei_agreement(conn, kind, CONFIRM_FROM)
        lines.append(f"- 発走前と一括の両方があるレース: {ag['races_with_both']}R、本命が一致 {pct(ag['share'])}"
                     + (f"(不一致: {', '.join(ag['differ'])})" if ag["differ"] else ""))
        lines.append("")
    # 騎手補正の前向きの確認(phase25 A4。参考・判定ではない。失敗しても主の報告は出す)。
    # phase78 段 B の期間(〜2027-03-10)は件数だけ(phase133 P-6。段 B は途中で見ない)
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        from forward_jockey import STAGE_B_END, section, section_counts

        today = now.date().isoformat()
        lines += section_counts(today) if today <= STAGE_B_END else section(today)
    except Exception as exc:  # noqa: BLE001
        lines += ["## 騎手補正の前向きの確認", f"- 集計に失敗しました: {exc}", ""]
    return lines


def has_amend3(path: Path = PREREG) -> bool:
    """事前登録に修正 3(確認期間の打ち切り)が書かれているか。"""
    return path.exists() and "## 修正 3" in path.read_text(encoding="utf-8")


def cap_predictions(conn, until: str) -> None:
    """この接続の中だけ、predictions を until の開催までに絞る(一時の view。DB は変えない、読み取り専用の接続でも作れる)。

    evaluate_predictions(tracking.py)に上限の日の引数が無いので、名前の解決で main より先に見られる temp の view を置く。
    """
    date.fromisoformat(until)  # 日付の形でなければここで止まる(view の文には値を埋め込むため)
    conn.execute("DROP VIEW IF EXISTS temp.predictions")
    conn.execute(f"CREATE TEMP VIEW predictions AS SELECT * FROM main.predictions WHERE race_date <= '{until}'")


def batch_counts(conn) -> dict:
    """確認期間の一括の予想の件数だけ(値・的中は計算しない)。打ち切りの評価の守りと、実行の前後の一致に使う。

    rows_sha は、評価が使う行(レースごとに最後の一括の予想)の「race_id|prediction_id|predicted_at」の一覧の sha256。
    """
    out = {}
    for kind, _ in KINDS:
        rows = conn.execute(
            "SELECT race_id, race_date, prediction_id, predicted_at FROM predictions WHERE model_kind=? AND pre_race_flag='batch' "
            "AND race_date >= ? ORDER BY predicted_at", (kind, CONFIRM_FROM)).fetchall()
        latest, n_rows = {}, {}
        for rid, d, pid, at in rows:
            latest[rid] = (d, pid, at)  # 後のもので上書き = 最後の予想(tracking.select_predictions と同じ)
            n_rows[rid] = n_rows.get(rid, 0) + 1
        days = sorted({d for d, _, _ in latest.values()})
        pending = sum(1 for rid in latest
                      if not conn.execute("SELECT 1 FROM payouts WHERE race_id=? LIMIT 1", (rid,)).fetchone())
        listing = "\n".join(f"{rid}|{pid}|{at}" for rid, (_, pid, at) in sorted(latest.items()))
        out[kind] = {"races": len(latest), "days": len(days), "first": days[0] if days else None,
                     "last": days[-1] if days else None, "pending": pending,
                     "multi": sum(1 for n in n_rows.values() if n > 1),
                     "rows_sha": hashlib.sha256(listing.encode("utf-8")).hexdigest()}
    return out


def counts_lines(c: dict) -> list[str]:
    return [f"- {label}: {c[kind]['races']}R・{c[kind]['days']} 開催日({c[kind]['first']}〜{c[kind]['last']})・未確定 {c[kind]['pending']}・"
            f"一括の予想が複数あるレース {c[kind].get('multi', 0)}・使う行の一覧の sha256 {str(c[kind].get('rows_sha', ''))[:16]}"
            for kind, label in KINDS]


# 打ち切りの評価では判定の言葉(合格・逆向き)を出さない。区間の位置だけを書く(修正 3)
EARLY_WORDS = {"合格": "区間は 0 より上", "判定できない": "区間は 0 を含む", "逆向き": "区間は 0 より下",
               "判定不能(件数不足)": "件数が下限に届かない"}


def _kind_block(conn, evaluate, kind: str, label: str, early: bool = False) -> list[str]:
    """モデル 1 つ分の表と、買い目 A の実績÷予測。判定と打ち切りの評価で同じ計算(early は言葉と参考の 1 行だけが違う)。"""
    main = evaluate(conn, kind, CONFIRM_FROM, source="batch")
    later = evaluate(conn, kind, CRITERIA_COMMITTED, source="batch")
    verdict = classify(main["paired_diff_honmei_minus_favorite"], main["paired_diff_ci95"], main["races_evaluated"])
    later_verdict = classify(later["paired_diff_honmei_minus_favorite"], later["paired_diff_ci95"], later["races_evaluated"])
    if early:
        verdict, later_verdict = EARLY_WORDS[verdict], EARLY_WORDS[later_verdict]
    lines = [f"## {label}",
             f"| 版 | レース数 | 本命の複勝率 | 1番人気の複勝率 | 差 | 95%区間 | 開催日ブロック(参考) | {'区間の位置(判定ではない)' if early else '判定'} |",
             "|---|---|---|---|---|---|---|---|"]
    for name, r, v in (("**主(全期間)**", main, verdict),
                       (f"参考(基準のコミット {CRITERIA_COMMITTED} 以降)", later, later_verdict + "(参考)")):
        d = r["paired_diff_honmei_minus_favorite"]
        lines.append(f"| {name} | {r['races_evaluated']}({r['race_days']}日) | {pct(r['honmei_place_rate'])} | {pct(r['favorite_place_rate'])} | "
                     f"{'確認できない' if d is None else f'{d:+.1%}'} | {ci(r['paired_diff_ci95'])} | {ci(r['paired_diff_ci95_day_block(参考)'])} | {v} |")
    r5 = ratio5(main)
    if kind == "v2":
        tag = "採用条件⑤(打ち切りの値。本判定ではない)" if early else "採用条件⑤(本判定)"
    else:
        tag = "参考(A1 の同じ量)"
    lines.append(f"- 買い目 A の実績÷予測 {tag}: {r5['n']}R、実績 {pct(r5['actual'])}、予測 {pct(r5['predicted'])}、"
                 f"比 {'確認できない' if r5['ratio'] is None else f'{r5['ratio']:.3f}'}"
                 f"(95% {'確認できない' if r5['ci95'] is None else f'{r5['ci95'][0]:.3f}〜{r5['ci95'][1]:.3f}'})→ "
                 f"{'範囲の中' if r5['in_range'] else '範囲の外'}({CALIBRATION_RATIO_RANGE[0]}〜{CALIBRATION_RATIO_RANGE[1]})")
    if early:
        lines.append(f"- 買い目 A の払戻 ÷ 買った点数(参考。見送りのレースも含む全レース、確定の払戻。登録の指標ではない): "
                     f"{pct(main.get('plan_roi(参考)'))}、的中率 {pct(main.get('plan_hit_rate'))}")
    if kind == "a1:general":
        lines.append(f"- **A1 の打ち切りの時点の記述: {verdict}**(登録どおりの判定ではない。検定の根拠には使わない)" if early
                     else f"- **A1 の判定: {verdict}**")
    lines.append("")
    return lines


def judgement(conn, now: datetime, evaluate=evaluate_predictions, out_path: Path = JUDGEMENT,
              early_path: Path = EARLY_STOP, prereg_path: Path = PREREG) -> list[str]:
    """A1 の判定(1 回だけ)。修正 2 の 3 つの判定と、v2 の⑤。judgement_a1.md があれば止まる。

    修正 3(確認期間の打ち切り)が事前登録にあるか、打ち切りの評価が済んでいれば止まる(登録の判定は行わない)。
    """
    if now.date().isoformat() < JUDGE_ON:
        raise SystemExit(f"判定の日({JUDGE_ON})より前は判定しない(途中で見ない)")
    if early_path.exists() or has_amend3(prereg_path):
        raise SystemExit(f"修正 3 で確認期間は {EARLY_STOP_TO} の開催までで打ち切った。登録の判定は行わない"
                         f"({early_path.name} か、事前登録の修正 3 がある)")
    if out_path.exists():
        raise SystemExit(f"{out_path.name} があるので止める(判定は 1 回)")
    lines = [f"# A1 の確認期間の判定({now:%Y-%m-%d %H:%M}、HEAD {_git_head()[:12]})", "",
             f"- 事前登録: reports/confirm/preregistration.md 修正 1(指標・時期)と修正 2(判定の形・行動。{CRITERIA_COMMITTED} にコミット)。",
             f"- 主: 一括の予想、{CONFIRM_FROM} から 8 週、本命の複勝率 − 1 番人気の複勝率、レース単位の 95% 区間。件数の下限 {MIN_RACES}R。",
             "- 行動: 合格・判定できない → 凍結を続け A1 を本命のまま。逆向き → 本命の表示に注記を足し、凍結の解除をユーザーと相談(自動では変えない)。", ""]
    for kind, label in KINDS:
        lines += _kind_block(conn, evaluate, kind, label)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines


def early_stop(conn, now: datetime, evaluate=evaluate_predictions, out_path: Path = EARLY_STOP,
               judged_path: Path = JUDGEMENT, count=batch_counts, cap=cap_predictions, prereg_path: Path = PREREG) -> list[str]:
    """確認期間を EARLY_STOP_TO で打ち切った時点の記述(1 回だけ、修正 3)。計算は judgement と同じで、登録どおりの判定ではない。

    期間の終わりは定数 EARLY_STOP_TO で区切る(cap_predictions)。その上で、最後の開催日がその日で、未確定が無いことを確かめる。
    """
    if out_path.exists():
        raise SystemExit(f"{out_path.name} があるので止める(打ち切りの評価は 1 回)")
    if judged_path.exists():
        raise SystemExit(f"{judged_path.name} があるので止める(登録の判定が済んでいる)")
    if not has_amend3(prereg_path):
        raise SystemExit(f"{prereg_path.name} に修正 3 が無いので止める(登録が先)")
    cap(conn, EARLY_STOP_TO)
    c = count(conn)
    for kind, label in KINDS:
        if c[kind]["last"] != EARLY_STOP_TO:
            raise SystemExit(f"{label} の一括の予想の最後の開催日が {c[kind]['last']}({EARLY_STOP_TO} ではない)ので止める")
        if c[kind]["pending"]:
            raise SystemExit(f"{label} に未確定のレースが {c[kind]['pending']} あるので止める")
    lines = [f"# A1 の確認期間の打ち切りの時点の記述({now:%Y-%m-%d %H:%M}、HEAD {_git_head()[:12]})", "",
             f"- **登録どおりの判定ではありません**(reports/confirm/preregistration.md 修正 3)。8 週の判定({JUDGE_ON})を待たず、"
             f"ユーザーの決定(2026-11-10)で {EARLY_STOP_TO} の開催までで打ち切った時点の記述です。",
             "- 打ち切りを決めたきっかけは、途中の値(10/04 の 48R・10/23 からの成績ページ・10/26 の 264R)を見たことです。"
             "悪いときに止めた分だけ値は悪い側に寄りえます。どちらの向きの結論にも、検定の根拠としては使いません。",
             f"- 計算は修正 1・2 と同じ: 一括の予想、{CONFIRM_FROM}〜{EARLY_STOP_TO}、本命の複勝率 − 1 番人気の複勝率、レース単位の 95% 区間、"
             f"件数の下限 {MIN_RACES}R。判定の言葉は出さず、区間の位置(0 より上・0 を含む・0 より下)だけを書きます。",
             f"- {JUDGE_ON} の判定(--judge)は行いません。凍結(model_freeze の main)は解きません。v2 の採用条件⑤は本判定にしません。",
             f"- 件数(値を見ずに数えた物。期間の終わりは {EARLY_STOP_TO} で区切った):", *["  " + s for s in counts_lines(c)], ""]
    for kind, label in KINDS:
        lines += _kind_block(conn, evaluate, kind, label, early=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    now = datetime.now(timezone(timedelta(hours=9)))
    if "--counts" in argv:  # 件数だけ(打ち切りの期間 = EARLY_STOP_TO までで区切る)
        cap_predictions(conn, EARLY_STOP_TO)
        print(f"一括の予想の件数({CONFIRM_FROM}〜{EARLY_STOP_TO}、値は出さない)")
        print("\n".join(counts_lines(batch_counts(conn))))
        return 0
    if "--early-stop" in argv:
        lines = early_stop(conn, now)
        print("\n".join(lines))
        print(f"\n保存: {EARLY_STOP}")
        return 0
    if "--judge" in argv:
        lines = judgement(conn, now)
        print("\n".join(lines))
        print(f"\n保存: {JUDGEMENT}")
        return 0
    lines = weekly(conn, now)
    out = ROOT / "reports" / "confirm" / f"weekly_{now:%Y%m%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n保存: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
