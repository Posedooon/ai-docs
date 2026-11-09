"""的中・校正・回収率(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import json

from site_base import (
    CONFIRM_FROM,
    e,
    finish_of,
    STATS_SOURCES,
)
from site_html import (
    panel,
    pct,
    bet_lines,
)


GRADE_ORDER = ("S", "A", "B", "C", "D")  # D = 見送り


def plan_status(bets: list[dict], done: bool, pending: bool) -> str:
    """買い目A の 1 レースの結果(phase80 1.1 の定義): hit / miss / refund(全点返還)/ unknown(払戻・照合できない)/ pending / no_result / no_bets。"""
    if not done:
        return "pending" if pending else "no_result"
    if not bets:
        return "no_bets"
    if any(b.get("hit") for b in bets):
        return "hit"
    if all(b.get("refund") for b in bets):
        return "refund"
    if any(b.get("unknown") or b.get("unmatched") for b in bets):
        return "unknown"
    return "miss"


def grade_key(verdict: str | None, grade: str | None) -> str:
    """表の行: 見送りは D、それ以外は信頼度(S〜C)。不明は「不明」。"""
    if verdict == "見送り":
        return "D"
    return grade if grade in GRADE_ORDER else "不明"


def plan_records(row, today: str) -> dict:
    """判定ごとの買い目A の的中率(2026-10-23 ユーザーの依頼、phase80 1.1)の 1 レース分。一括と表示した予想(発走前)。"""
    res = row["res"]
    pending = row["date"] != "日付不明" and row["date"] >= today
    out = {}
    cands = {"batch": row["batch_a1"],
             "shown": row["a1"][0] if row["a1"] and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc") else None}
    for src, p in cands.items():
        probs = json.loads(p["probs_json"]) if p is not None and p["probs_json"] else {}
        if not probs:
            continue
        bets = bet_lines(p, probs, row["meta"], res) if res["done"] else []
        try:
            plan = json.loads(p["plan_json"]) if p["plan_json"] else {}
        except (ValueError, TypeError):
            plan = {}
        out[src] = {"date": row["date"], "grade": grade_key(p["verdict"], p["grade"]), "verdict": p["verdict"],
                    "status": plan_status(bets, res["done"], pending), "rule": plan.get("rule"), "hit_p": plan.get("hit_probability"),
                    "points": len(plan.get("bets") or []), "yen": sum((b.get("yen") or 0) for b in bets if b.get("hit"))}
    return out


RULE_LABEL = {"exacta": "馬単・馬連(着順が読みやすい)", "quinella": "馬連・ワイド(2頭が抜けている)", "place_wide": "複勝・ワイド(軸が安定)",
              "trio": "3連複(軸1頭+相手)", "default": "ワイド(既定)"}


def calib_table(recs: list[dict], key: str, order: list[str], label=lambda k: k) -> str:
    """見込み(買い目A の的中確率の平均)と実際の的中率、回収率(参考)。判定できたレース(的中・不的中)だけ。"""
    acc: dict = {}
    for r in recs:
        if r["status"] not in ("hit", "miss") or r.get("hit_p") is None:
            continue
        a = acc.setdefault(r.get(key) or "不明", [0, 0, 0.0, 0, 0])  # 件数・的中・見込みの和・点数・払戻
        a[0] += 1
        a[1] += r["status"] == "hit"
        a[2] += r["hit_p"]
        a[3] += r.get("points") or 0
        a[4] += r.get("yen") or 0
    trs = []
    for k in [k for k in order if k in acc] + sorted(k for k in acc if k not in order):
        n, h, sp, pts, yen = acc[k]
        trs.append(f"<tr><td class='l'>{e(label(k))}</td><td class='num'>{n}</td><td class='num'>{pct(sp / n)}</td>"
                   f"<td class='num'><b>{pct(h / n)}</b></td><td class='num'>{(h / n - sp / n) * 100:+.1f}pt</td>"
                   f"<td class='num'>{pct(yen / (pts * 100)) if pts else '—'}</td></tr>")
    if not trs:
        return "<p class='note'>まだ結果の出たレースがありません。</p>"
    return ("<div class='tablewrap'><table><tr><th></th><th>レース</th><th>見込み</th><th>実際</th><th>差</th><th>回収率(参考)</th></tr>"
            + "".join(trs) + "</table></div>")


AREA_JS = """<script>
(function(){var bs=document.querySelectorAll('.filter[data-area-tab]');if(!bs.length)return;
function show(a){bs.forEach(function(b){b.classList.toggle('active',b.dataset.areaTab===a)});
document.querySelectorAll('[data-area]').forEach(function(x){x.hidden=x.dataset.area!==a})}
bs.forEach(function(b){b.addEventListener('click',function(){show(b.dataset.areaTab)})});show('jra')})();
</script>"""


def area_block(name: str, inner: str) -> str:
    """成績ページの中央・地方の切り替え(phase106 6)の単位。中央の「表示した予想(発走前)」は折りたたむ(主は一括)。"""
    area = "nar" if name.startswith("地方") else "jra"
    if "発走前" in name:
        inner = f"<details class='more' style='margin:0 13px'><summary>{e(name)}</summary>{inner}</details>"
    return f"<div data-area='{area}'>{inner}</div>"


def plan_calib_panel(rows_all: list, nar_plans: list) -> str:
    """買い目A の見込みと実際(規則ごと・判定ごと)。2026-10-23 ユーザーの依頼(活かすアイデア 1・2)。"""
    blocks = []
    sets = (("中央・一括の予想(主)", [r["plan"]["batch"] for r in rows_all if "batch" in (r.get("plan") or {})]),
            ("中央・表示した予想(発走前)", [r["plan"]["shown"] for r in rows_all if "shown" in (r.get("plan") or {})]),
            ("地方・表示している判定(暫定版)", nar_plans))
    for name, recs in sets:
        blocks.append(area_block(name, f"<div class='body'><h3>{e(name)}</h3><p class='note'>規則ごと</p></div>"
                                 + calib_table(recs, "rule", list(RULE_LABEL), lambda k: RULE_LABEL.get(k, k))
                                 + "<div class='body'><p class='note'>判定ごと</p></div>"
                                 + calib_table(recs, "grade", list(GRADE_ORDER), lambda k: "見送り(D)" if k == "D" else k)))
    return panel("買い目Aの見込みと実際", "見込み = 予想のときの買い目A のどれかが当たる確率(モデルの値)の平均。実際 = 的中率。差が負なら見込みが楽観的。"
                 "回収率(参考) = 払戻 ÷ 買い目A を 1 点 100 円で買ったときの額(確定の払戻)。件数が少ないうちは値がぶれる。規則・基準の変更には使わない", "",
                 "".join(blocks), " style='margin-top:14px'")


def grade_hit_table(recs: list[dict]) -> str:
    """信頼度ごとの 的中 / 判定できたレース(的中 + 不的中)。返還・照合できない・結果待ちは外して数を添える。"""
    acc = {g: {"hit": 0, "miss": 0, "other": 0} for g in GRADE_ORDER}
    for r in recs:
        a = acc.setdefault(r["grade"], {"hit": 0, "miss": 0, "other": 0})
        if r["status"] in ("hit", "miss"):
            a[r["status"]] += 1
        elif r["status"] in ("refund", "unknown", "no_result", "no_bets"):
            a["other"] += 1
    trs = []
    for g, a in acc.items():
        n = a["hit"] + a["miss"]
        if not n and not a["other"]:
            continue
        label = "見送り(D)" if g == "D" else g
        trs.append(f"<tr><td class='l'>{e(label)}</td><td class='num'>{n}</td><td class='num'>{a['hit']}</td>"
                   f"<td class='num'><b>{pct(a['hit'] / n) if n else '—'}</b></td><td class='num'>{a['other']}</td></tr>")
    if not trs:
        return "<p class='note'>まだ結果の出たレースがありません。</p>"
    return ("<div class='tablewrap'><table><tr><th>判定</th><th>レース</th><th>的中</th><th>的中率</th><th>除外</th></tr>"
            + "".join(trs) + "</table></div>")


def grade_hit_panel(rows_all: list, nar_plans: list) -> str:
    """成績ページの「判定ごとの買い目Aの的中率」(中央 = A1 の一括・表示した予想、地方 = 表示している判定)。"""
    blocks = []
    for src, name in (("batch", "中央・一括の予想(主)"), ("shown", "中央・表示した予想(発走前)")):
        recs = [r["plan"][src] for r in rows_all if src in (r.get("plan") or {})]
        blocks.append(area_block(name, f"<div class='body'><h3>{e(name)}</h3></div>{grade_hit_table(recs)}"))
    name = "地方・表示している判定(暫定版)"
    blocks.append(area_block(name, f"<div class='body'><h3>{e(name)}</h3></div>{grade_hit_table(nar_plans)}"))
    return panel("判定ごとの買い目Aの的中率", "当たり = 買い目A のどれか 1 点が的中。除外 = 全点返還・払戻を照合できない・結果の取り込みなし(分母に入れない)。"
                 "見送り(D)は買わなかったレースの参考の買い目。件数が少ないうちは値がぶれる", "",
                 "".join(blocks), " style='margin-top:14px'")


def stats_records(row, today: str) -> dict:
    """5.4 の印の買い目の判定(site_stats)を、一括の予想と表示した予想(発走前)のそれぞれで。phase62 2章。
    表示した予想は、発走前のもの(手・自動)で発走時刻より後に作っていないものだけ。"""
    import site_stats

    res = row["res"]
    pending = row["date"] != "日付不明" and row["date"] >= today
    out = {}
    cands = {"batch": row["batch_a1"],
             "shown": row["a1"][0] if row["a1"] and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc") else None}
    for src, p in cands.items():
        probs = json.loads(p["probs_json"]) if p is not None else {}
        if not probs:
            continue

        def lookup(k, probs=probs):
            v = finish_of(res, k, probs.get(k, {}).get("name"))
            return {"num": v["num"], "scratched": v["scratched"]} if v else None
        out[src] = {"rid": row["rid"], "date": row["date"], "track": row["track"], "verdict": p["verdict"] or "不明",
                    "types": site_stats.race_record(probs, lookup, res["done"], pending, res["pay_keys"])}
    return out


def weekly_html(recs: list, market: bool = False) -> str:
    """週ごとの回収率(phase127)。market = 物差しの列(1 番人気の複勝、phase145。地方だけ)。作れなければ空(サイトは止めない)。"""
    try:
        import site_weekly
        return site_weekly.weekly_table(recs, market=market)
    except Exception:  # noqa: BLE001
        return ""


def nar_roi_section(recs: list) -> str:
    """地方の回収率・的中率(参考、phase74 9.2。phase51 12章 中2 を変更)。中央と同じ規則で数え、中央とは別の欄にして合計しない。"""
    import site_stats

    if not recs:
        return panel("地方の回収率・的中率(参考)", "データなし", "", "<div class='body'><p class='note'>地方の予想の記録がない</p></div>",
                     " style='margin-top:14px'")
    rec = [x for x in recs if x["verdict"] in ("買い", "少額")]
    by_track: dict[str, list] = {}
    for x in rec:
        by_track.setdefault(x["track"], []).append(x)
    days = sorted({x["date"] for x in recs})
    note = ("<div class='body'><p class='note ex'><b>参考</b>。地方の判定は暫定の基準(地方S〜C、未承認モデル)。評価の方法を事前に決めていない集計で、"
            "モデルの合否の判定には使わない。数え方は中央と同じ(印 ◎○▲△☆ から決まる買い目を1点100円、馬連は ◎ から ○▲△ の3点)。"
            "結果は正式な取り込みと、全頭そろった当日の速報だけ。速報で着順の無い馬を含む券種は外す。"
            f"期間 {e(days[0])} 〜 {e(days[-1])}。</p></div>")
    return panel("地方の回収率・的中率(参考)", "地方の判定が買い・少額のレース。中央とは合計しない", "",
                 note + f"<div class='tablewrap'>{_roi_rows(site_stats.aggregate(rec))}</div>"
                 f"<div class='body'><h3>競馬場別(総合)</h3></div><div class='tablewrap'>{_sub_table(by_track, '競馬場')}</div>"
                 f"<div class='body'><h3>週ごと(総合・参考)</h3></div><div class='tablewrap'>{weekly_html(rec)}</div>"  # phase127。物差しの列(phase145)は 10/31 にユーザーの指示で外した
                 f"<details class='more' style='margin:0 13px'><summary>全レース(見送りを含む)</summary>"
                 f"<div class='tablewrap'>{_roi_rows(site_stats.aggregate(recs))}</div></details>", " style='margin-top:14px'")


ROI_SCOPES = {"rec": "判定が買い・少額のレース", "all": "全レース(見送りを含む)"}
ROI_JS = """<script>
(function(){var ids=['r-src','r-scope','r-period'];if(!document.getElementById('r-src'))return;
function apply(){var k=ids.map(function(i){return document.getElementById(i).value}).join('|');
document.querySelectorAll('[data-view]').forEach(function(b){b.hidden=b.dataset.view!==k})}
ids.forEach(function(i){document.getElementById(i).addEventListener('change',apply)});apply()})();
</script>"""


def _roi_rows(agg: dict) -> str:
    import site_stats

    trs = []
    for bt in ("単勝", "複勝", "馬連", site_stats.TOTAL, "3連複", "3連単"):
        a = agg[bt]
        # 結果待ち(まだ走っていない・結果の取り込み前)は「外した」に並べず、表の下に件数だけ(phase74 追記)
        ex = "、".join(f"{k} {a['excluded'][k]}" for k in site_stats.EXCLUDED if a["excluded"].get(k) and k != "結果待ち")
        name = "<b>総合(単勝・複勝・馬連)</b>" if bt == site_stats.TOTAL else e(bt)
        sep = " style='border-top:2px solid var(--line)'" if bt == "3連複" else ""
        trs.append(f"<tr{sep}><td>{name}</td><td class='num'><b>{a['races']}</b></td><td class='num'>{a['points']}</td>"
                   f"<td class='num'>{a['stake']:,}円</td><td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td>"
                   f"<td class='num'>{a['hits']}</td><td class='num'>{pct(a['hit_rate'])}</td><td class='note'>{e(ex or '—')}</td></tr>")
    wait = max((agg[bt]["excluded"].get("結果待ち", 0) for bt in agg), default=0)
    return ("<table style='min-width:760px'><tr><th>券種</th><th>対象レース</th><th>点数</th><th>購入想定額</th><th>払戻額</th><th>回収率</th>"
            "<th>的中レース</th><th>的中率</th><th>集計から外したレース</th></tr>" + "".join(trs) + "</table>"
            + (f"<p class='note' style='margin:6px 14px'>まだ結果の無いレース(今日のこれから走るレースなど){wait}件は含まない。"
               "結果が出たら次のサイトの作り直しで入る。</p>" if wait else ""))


def _sub_table(groups: dict, label: str) -> str:
    """総合(単勝・複勝・馬連)を、競馬場別・判定別などに分けた表。"""
    import site_stats

    trs = []
    for g, recs in groups.items():
        a = site_stats.aggregate(recs)[site_stats.TOTAL]
        trs.append(f"<tr><td>{e(g)}</td><td class='num'><b>{a['races']}</b></td><td class='num'>{a['stake']:,}円</td>"
                   f"<td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td><td class='num'>{a['hits']}</td>"
                   f"<td class='num'>{pct(a['hit_rate'])}</td></tr>")
    return (f"<table style='min-width:560px'><tr><th>{e(label)}</th><th>対象レース</th><th>購入想定額</th><th>払戻額</th><th>回収率</th><th>的中レース</th><th>的中率</th></tr>"
            + ("".join(trs) or "<tr><td colspan='7' class='note'>なし</td></tr>") + "</table>")


def roi_views(rows_all: list) -> dict:
    """(予想の種類, 範囲, 期間) → その条件のレースの記録。期間は全期間・確認期間・月別(Python で前もって分ける。phase62 2章)。"""
    periods = {"all": lambda d: True, "confirm": lambda d: d >= CONFIRM_FROM}
    for mth in sorted({r["date"][:7] for r in rows_all if r["date"] != "日付不明"}, reverse=True):
        periods[mth] = lambda d, mth=mth: d[:7] == mth
    views = {}
    for src in STATS_SOURCES:
        recs = [r["stats"][src] for r in rows_all if src in (r.get("stats") or {})]
        for scope in ROI_SCOPES:
            for pk, ok in periods.items():
                views[(src, scope, pk)] = [x for x in recs if ok(x["date"]) and (scope == "all" or x["verdict"] in ("買い", "少額"))]
    return views, list(periods)


def roi_section(rows_all: list) -> str:
    """回収率・的中率(UI 仕様 5.4 の固定ルール・参考)。中央だけ(地方は nar_roi_section)。モックの panel の形で出す。"""
    import site_stats

    views, periods = roi_views(rows_all)
    plabel = {"all": "全期間", "confirm": f"確認期間({CONFIRM_FROM}〜)"}
    sel = ("<div class='filters'>"
           "<select id='r-src' aria-label='予想の種類'>" + "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in STATS_SOURCES.items()) + "</select>"
           "<select id='r-scope' aria-label='範囲'>" + "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in ROI_SCOPES.items()) + "</select>"
           "<select id='r-period' aria-label='期間'>" + "".join(f"<option value='{k}'>{e(plabel.get(k, k))}</option>" for k in periods) + "</select></div>")
    blocks = []
    for (src, scope, pk), recs in views.items():
        hide = "" if (src, scope, pk) == (next(iter(STATS_SOURCES)), "rec", "all") else " hidden"
        by_track: dict[str, list] = {}
        for x in sorted(recs, key=lambda x: x["rid"][4:6]):
            by_track.setdefault(x["track"], []).append(x)
        by_verdict: dict[str, list] = {}
        for x in views[(src, "all", pk)]:
            by_verdict.setdefault(x["verdict"], []).append(x)
        title = f"{STATS_SOURCES[src]} / {ROI_SCOPES[scope]} / {plabel.get(pk, pk)}"
        blocks.append(f"<div data-view='{src}|{scope}|{pk}'{hide}><div class='body'><p class='sub'>{e(title)}</p></div>"
                      f"<div class='tablewrap'>{_roi_rows(site_stats.aggregate(recs))}</div>"
                      f"<div class='body'><h3>競馬場別(総合)</h3></div><div class='tablewrap'>{_sub_table(by_track, '競馬場')}</div>"
                      f"<div class='body'><h3>判定別(総合・全レース)</h3></div><div class='tablewrap'>{_sub_table(by_verdict, '判定')}</div>"
                      f"<div class='body'><h3>週ごと(総合・参考)</h3></div><div class='tablewrap'>{weekly_html(recs)}</div></div>")  # phase127
    note = ("<div class='body'><p class='note ex'>印 ◎○▲△☆(3着内率の順)から決まった買い目を1点100円で買ったとして数える(実際の購入とは関係ない)。"
            "回収率 = 払戻額 ÷ 購入想定額、的中率 = 的中レース ÷ 対象レース(同じレースで複数の点が当たっても1)。"
            "総合は単勝・複勝・馬連の3つとも数えられるレースだけで、払戻と購入想定額を足して割る。3連複・3連単は別。"
            "結果待ち・結果未取得・返還・取消などは外して件数を出す(不的中にしない)。<b>確認期間の事前登録の主指標ではない</b>。"
            "対象レースが少ないうちは回収率のぶれが大きい。<a href='#guide'>定義</a></p>"
            "<p class='note ex'>中央だけ。地方は「地方の集計」の別の欄(参考)。</p></div>")
    return panel("中央の回収率・的中率(印の買い目の固定ルール・参考)", "予想の種類・範囲・期間を選ぶと表が変わる", "",
                 note + sel + "".join(blocks), " style='margin-top:14px'") + ROI_JS


def ci_words(c) -> str:
    """信頼区間のタイルの下に添える一言(2026-10-26)。0 をまたぐときは「差を確認できない」と書く。"""
    if c is None:
        return ""
    lo, hi = c[0] * 100, c[1] * 100
    if hi < 0:
        txt = f"本命の複勝率は1番人気より {-hi:.1f}〜{-lo:.1f}pt 低い"
    elif lo > 0:
        txt = f"本命の複勝率は1番人気より {lo:.1f}〜{hi:.1f}pt 高い"
    else:
        txt = "今のデータからは1番人気との差を確認できない"
    return f"<span class='plain-line' style='display:block'>{txt}</span>"
