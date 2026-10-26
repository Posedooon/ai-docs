"""週ごとの回収率(phase127、参考表示)。成績ページの中央・地方の回収率の欄に足す。数え方は site_stats と同じ。

印ごとの回収率は出さない(phase105 8 章: 印の記録は 2027-03 / 2027-05-07 まで結果と突き合わせない)。
"""
from __future__ import annotations

import html
from datetime import date, timedelta

import site_stats


def week_of(d: str) -> str | None:
    """YYYY-MM-DD → その週の月曜(YYYY-MM-DD)。日付でなければ None。"""
    try:
        x = date.fromisoformat(d)
    except (TypeError, ValueError):
        return None
    return (x - timedelta(days=x.weekday())).isoformat()


def weekly_rows(records: list[dict]) -> list[dict]:
    """新しい週が先。各行 = {week, agg(site_stats.aggregate), cum_roi(古い週からの総合の累積)}。日付の無い記録は外す。"""
    by_week: dict[str, list] = {}
    for r in records:
        w = week_of(r.get("date"))
        if w:
            by_week.setdefault(w, []).append(r)
    rows, stake, payout = [], 0, 0
    for w in sorted(by_week):
        agg = site_stats.aggregate(by_week[w])
        stake += agg[site_stats.TOTAL]["stake"]
        payout += agg[site_stats.TOTAL]["payout"]
        rows.append({"week": w, "agg": agg, "cum_roi": (payout / stake) if stake else None})
    return rows[::-1]


def _pct(x) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def weekly_table(records: list[dict]) -> str:
    """週ごとの表の HTML(tablewrap の中に入れる)。記録が無ければ注記だけ。"""
    rows = weekly_rows(records)
    if not rows:
        return "<p class='note' style='margin:6px 14px'>対象のレースはまだ無い</p>"
    trs = []
    for r in rows:
        a, t = r["agg"], r["agg"][site_stats.TOTAL]
        w = date.fromisoformat(r["week"])
        label = f"{w.month}/{w.day}〜{(w + timedelta(days=6)).month}/{(w + timedelta(days=6)).day}"
        roi_cls = "" if (t["roi"] or 0) >= 1 else " style='color:var(--txt)'"
        trs.append(f"<tr><td class='l'>{html.escape(label)}</td><td class='num'><b>{t['races']}</b></td><td class='num'>{t['stake']:,}円</td>"
                   f"<td class='num'>{t['payout']:,}円</td><td class='num'><b{roi_cls}>{_pct(t['roi'])}</b></td>"
                   + "".join(f"<td class='num'>{_pct(a[bt]['roi'])}</td>" for bt in site_stats.BASIC)
                   + f"<td class='num'>{_pct(t['hit_rate'])}</td><td class='num'>{_pct(r['cum_roi'])}</td></tr>")
    return ("<table style='min-width:700px'><tr><th class='l'>週(月曜〜)</th><th>対象R</th><th>購入</th><th>払戻</th><th>総合の回収率</th>"
            "<th>単勝</th><th>複勝</th><th>馬連</th><th>的中率</th><th>累積の回収率</th></tr>" + "".join(trs) + "</table>"
            "<p class='note' style='margin:6px 14px'>参考。週ごとの値は件数が少なく大きく揺れる(向きの目安として読む)。累積は古い週からの総合の払戻 ÷ 購入。"
            "事前登録の主指標ではない。印ごとの回収率は、印の記録を結果と突き合わせる時期(2027-03 以降)まで出さない。</p>")
