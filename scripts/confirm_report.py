"""確認期間の途中経過(判定ではない)を reports/confirm/weekly_YYYYMMDD.md に出す(phase18、DB は読み取りのみ)。

主指標 = 一括の予想(batch)、副指標 = 発走前の予想(reports/confirm/preregistration.md 修正1)。
判定は 2026-10-03 から8週分がたまった時点で行う。途中経過を見て、判定の時期・モデル・指標は変えない。
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.tracking import evaluate_predictions, honmei_agreement  # noqa: E402

CONFIRM_FROM = "2026-10-03"
JUDGE_ON = (date.fromisoformat(CONFIRM_FROM) + timedelta(weeks=8)).isoformat()
KINDS = (("a1:general", "A1(本命)"), ("v2", "v2(影・比較用)"))


def pct(x):
    return "確認できない" if x is None else f"{x:.1%}"


def ci(c):
    return "確認できない" if c is None else f"{c[0]:+.1%} 〜 {c[1]:+.1%}"


def main() -> int:
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    now = datetime.now(timezone(timedelta(hours=9)))
    lines = [f"# 確認期間の途中経過({now:%Y-%m-%d %H:%M})", "",
             f"- **判定ではありません**。判定は {CONFIRM_FROM} から8週分({JUDGE_ON} ごろ)がたまった時点で行います。",
             "- 主指標: 一括の予想(結果の取り込み後に、凍結したモデルで全レースを同じ条件で作ったもの)の「本命の複勝的中 − 1番人気の複勝的中」(同じレース)。",
             "- 副指標: 発走前の予想(見たレースだけ)。", ""]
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
    # 騎手補正の前向きの確認(phase25 A4。参考・判定ではない。失敗しても主の報告は出す)
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        from forward_jockey import section

        lines += section(now.date().isoformat())
    except Exception as exc:  # noqa: BLE001
        lines += ["## 騎手補正の前向きの確認", f"- 集計に失敗しました: {exc}", ""]
    out = ROOT / "reports" / "confirm" / f"weekly_{now:%Y%m%d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n保存: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
