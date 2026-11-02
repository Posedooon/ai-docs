"""週ごとの回収率(phase127、参考表示)。成績ページの中央・地方の回収率の欄に足す。数え方は site_stats と同じ。

印ごとの回収率は出さない(phase105 8 章: 印の記録は 2027-03 / 2027-05-07 まで結果と突き合わせない)。
物差しの列(phase145): 同じ表の対象のレースの中で「1 番人気の複勝 1 点」を数える(記録の "market"、site_market.fav_place)。
地方だけ出す。中央は A1 の確認の量(本命の複勝率 − 1 番人気の複勝率)の途中見になるので、判定(11/28〜)の後に相談する。
"""
from __future__ import annotations

import html
from datetime import date, timedelta

import site_market
import site_stats


def week_of(d: str) -> str | None:
    """YYYY-MM-DD → その週の月曜(YYYY-MM-DD)。日付でなければ None。"""
    try:
        x = date.fromisoformat(d)
    except (TypeError, ValueError):
        return None
    return (x - timedelta(days=x.weekday())).isoformat()


def market_sum(records: list[dict]) -> dict:
    """物差し(記録の "market")の合計 {races, stake, payout, roi}。総合が対象(単勝・複勝・馬連の 3 つとも対象)のレースのうち、
    物差しも「対象」の物だけ(同じ行の対象R の中で数える。対象R より少ないことはある)。"""
    ok = [r["market"] for r in records if (r.get("market") or {}).get("status") == site_stats.OK
          and all(((r.get("types") or {}).get(bt) or {}).get("status") == site_stats.OK for bt in site_stats.BASIC)]
    stake, payout = sum(m["stake"] for m in ok), sum(m["payout"] for m in ok)
    return {"races": len(ok), "stake": stake, "payout": payout, "roi": (payout / stake) if stake else None}


def weekly_rows(records: list[dict]) -> list[dict]:
    """新しい週が先。各行 = {week, agg(site_stats.aggregate), cum_roi(古い週からの総合の累積), mkt, mkt_cum_roi}。日付の無い記録は外す。"""
    by_week: dict[str, list] = {}
    for r in records:
        w = week_of(r.get("date"))
        if w:
            by_week.setdefault(w, []).append(r)
    rows, stake, payout, m_stake, m_payout = [], 0, 0, 0, 0
    for w in sorted(by_week):
        agg = site_stats.aggregate(by_week[w])
        stake += agg[site_stats.TOTAL]["stake"]
        payout += agg[site_stats.TOTAL]["payout"]
        mkt = market_sum(by_week[w])
        m_stake += mkt["stake"]
        m_payout += mkt["payout"]
        rows.append({"week": w, "agg": agg, "cum_roi": (payout / stake) if stake else None,
                     "mkt": mkt, "mkt_cum_roi": (m_payout / m_stake) if m_stake else None})
    return rows[::-1]


def _pct(x) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def weekly_table(records: list[dict], market: bool = False) -> str:
    """週ごとの表の HTML(tablewrap の中に入れる)。market = 物差しの列を出す(地方だけ)。記録が無ければ注記だけ。"""
    rows = weekly_rows(records)
    if not rows:
        return "<p class='note' style='margin:6px 14px'>対象のレースはまだ無い</p>"
    trs = []
    for r in rows:
        a, t = r["agg"], r["agg"][site_stats.TOTAL]
        w = date.fromisoformat(r["week"])
        label = f"{w.month}/{w.day}〜{(w + timedelta(days=6)).month}/{(w + timedelta(days=6)).day}"
        roi_cls = "" if (t["roi"] or 0) >= 1 else " style='color:var(--txt)'"
        mk = (f"<td class='num'>{_pct(r['mkt']['roi'])}<span class='note'>({r['mkt']['races']}R)</span></td>"
              f"<td class='num'>{_pct(r['mkt_cum_roi'])}</td>") if market else ""
        trs.append(f"<tr><td class='l'>{html.escape(label)}</td><td class='num'><b>{t['races']}</b></td><td class='num'>{t['stake']:,}円</td>"
                   f"<td class='num'>{t['payout']:,}円</td><td class='num'><b{roi_cls}>{_pct(t['roi'])}</b></td>"
                   + "".join(f"<td class='num'>{_pct(a[bt]['roi'])}</td>" for bt in site_stats.BASIC)
                   + f"<td class='num'>{_pct(t['hit_rate'])}</td><td class='num'>{_pct(r['cum_roi'])}</td>{mk}</tr>")
    mh = "<th>物差し 1番人気の複勝</th><th>物差しの累積</th>" if market else ""
    mnote = ""
    if market:
        fav = ((((site_market.load() or {}).get("regions") or {}).get("nar") or {}).get("fav_place") or {}).get("roi")
        mnote = ("物差しは対象R の中で、1 番人気(発走 60 分前より後に取った最後の出馬表の人気)の複勝を 1 点 100 円で買った場合。"
                 "人気が分からない・取消・返還・照合できない・結果待ちのレースは外す(括弧の R 数が対象R より少ないことがある)。"
                 + (f"開発期間の市場の平均は {fav * 100:.1f}%(確定の人気・確定オッズ、config/market_band_roi.json)。" if fav is not None else ""))
    return (f"<table style='min-width:{900 if market else 700}px'><tr><th class='l'>週(月曜〜)</th><th>対象R</th><th>購入</th><th>払戻</th><th>総合の回収率</th>"
            f"<th>単勝</th><th>複勝</th><th>馬連</th><th>的中率</th><th>累積の回収率</th>{mh}</tr>" + "".join(trs) + "</table>"
            "<p class='note ex' style='margin:6px 14px'>参考。週ごとの値は件数が少なく大きく揺れる(向きの目安として読む)。累積は古い週からの総合の払戻 ÷ 購入。"
            f"事前登録の主指標ではない。印ごとの回収率は、印の記録を結果と突き合わせる時期(2027-03 以降)まで出さない。{mnote}</p>")
