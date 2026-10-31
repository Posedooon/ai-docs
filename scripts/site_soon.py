"""直前の 1 画面(phase128): 今日のこれから発走するレースを、発走の順に 1 枚ずつのカードで。既存の部品を並べるだけ。

材料(1 レース = item): kind・rid・href・post_time("YYYY-MM-DD HH:MM")・track・r・name・signal(判定の HTML)・
top({num, frame, name, top3, pop})・dangers([HTML])・ups・front_n・bias(文字)・pop_at。
「土台」(phase145)= ◎の人気帯の市場の平均の回収率(site_market)。「A1 が強気」の行は phase145 で外した(回収率が最も低い帯、監査 E1)。
s1(phase157)= 抜けた馬(単勝 1.5 倍未満)と相手(次にオッズの低い 3 頭)。市場の人気だけで決める。節とカードの 1 行に出す(表示だけ)。
drz(phase164)= 複勝の傾き(H110 の印、site_drz)。中央の T3 の T−10 の値段だけで決める。カードの 1 行に出す(表示だけ)。
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from keiba_ai.pace import FRONT_THRESHOLD  # noqa: E402  phase135(閾値を 1 か所に)

import site_market  # noqa: E402  phase145(土台)

SOON_MIN = 90  # これより先のレースは折りたたみ
BASE_LABEL = "土台"  # phase145: ◎の人気帯の市場の平均の回収率
FRONT_POS = FRONT_THRESHOLD  # 逃げ候補 = 予想の3角の順位 ÷ 頭数 ≤ 0.25(phase88 と同じ。pace の値を読む、phase135)
FRONT_MANY = 3
NOTE = ("参考。「土台」は◎の人気帯の市場の平均の回収率(開発期間に確定の人気・確定オッズで数えた。中央 2020-01〜2023-09・地方 2024-01〜2026-06)で、"
        "買い目の回収率でも見込みでもない。どの人気帯も 100% を下回る(負けの大きさは 100 円 − 土台の %)。◎の人気は、中央は予想の時点の発売中オッズ"
        "(最大で約 1 時間前)、地方は発走 60 分前より後に取った最後の出馬表で、確定の人気とずれることがある。"
        "危ない人気馬・上がり好走(前走 3着内で上がり 3 位以内)・逃げ候補・当日の偏りは効果が未確認で、確率・判定・買い目には入っていない。"
        "「抜けた馬」は単勝 1.5 倍未満の馬がいるレースを市場の人気だけで並べた物(相手 = 次にオッズの低い 3 頭)。その土台も開発期間の市場の平均"
        "(確定オッズで切った帯)で、買う時点では帯の中身が入れ替わる。買い目ではない。"
        "「複勝の傾き」(中央)は発走約 10 分前の単勝から見た 3着内の見込み × 複勝の最低オッズ(v)が 1 以上で、単勝 50 倍未満の馬。"
        "単勝が買われすぎている向きで、買うなら単勝より複勝(中央 2021-01〜2023-09 で印の複勝の回収率 91.4%、同じ単勝の帯の比べた馬 76.5%。"
        "今回のデータからは差を確認できず、100% にも届いていない)。"
        "買い目の記録は各レースのページで。")
S1_LABEL = "抜けた馬"
DRZ_LABEL = "複勝の傾き"  # phase164(H110 の印、表示だけ)


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def front_count(replay: list[dict]) -> int | None:
    """中央: 展開予想の 3角の予想の順位 ÷ 頭数 ≤ FRONT_POS の馬の数。位置の無い馬が多ければ None。"""
    hs = [h for h in replay if h.get("num")]
    known = [h for h in hs if h.get("corners") and not h.get("no_position")]
    if not hs or len(known) < len(hs) / 2:
        return None
    n = len(hs)
    return sum(1 for h in known if h["corners"][0] / n <= FRONT_POS)


def minutes_to(post_time: str | None, now: datetime) -> int | None:
    if not post_time or len(post_time) < 16:
        return None
    try:
        pt = datetime.strptime(post_time[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
    except ValueError:
        return None
    return round((pt - now).total_seconds() / 60)


def jra_item(row: dict, bias_rec: dict | None, replay: list[dict], helpers: dict) -> dict | None:
    """中央の 1 レースの材料。helpers = build_site の部品(signal_tag・num_frame・popularity・ordered_probs・site_signals.count)。"""
    a1 = row.get("a1")
    if not a1 or row.get("post_hoc"):
        return None
    p = a1[0]
    probs = json.loads(p["probs_json"]) if p["probs_json"] else {}
    if not probs:
        return None
    odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
    m, res = row["meta"], row["res"]
    nf = helpers["num_frame"]
    pop = helpers["popularity"](odds) if odds else {}
    k0, v0 = helpers["ordered_probs"](probs)[0]
    num0, fr0 = nf(m, res, k0, v0["name"])
    top = {"num": num0, "frame": fr0, "name": v0["name"], "top3": v0.get("top3"), "pop": pop.get(v0["name"])}
    dangers = []
    fade = row.get("fade") or {}
    for k, en in fade.items():
        if en and en.get("fade") and k in probs:
            num, fr = nf(m, res, k, probs[k]["name"])
            dangers.append(f"消し候補 R={en['sum']}: {num or '?'} {e(probs[k]['name'])}")
    ups = []
    for k, en in fade.items():  # 上がり好走(H103、phase144)
        if en and en.get("up") and k in probs:
            num, fr = nf(m, res, k, probs[k]["name"])
            ups.append((num, fr, probs[k]["name"]))
    for k in (row.get("danger") or {}):
        if k in probs:
            num, _ = nf(m, res, k, probs[k]["name"])
            dangers.append(f"危険な人気馬: {num or '?'} {e(probs[k]['name'])}")
    sig = row.get("signals") or {}
    for k, sigs in (sig.get("by_key") or {}).items():
        if k in probs and pop.get(probs[k]["name"], 99) <= 3 and sigs:
            plus, minus = helpers["count"](sigs)
            if minus:
                num, _ = nf(m, res, k, probs[k]["name"])
                dangers.append(f"印 −{minus}: {num or '?'} {e(probs[k]['name'])}({pop[probs[k]['name']]}番人気)")
    if bias_rec is None:
        bias = "記録なし"
    elif not bias_rec:
        bias = "発走前の記録なし"
    elif bias_rec.get("excluded"):
        bias = "対象外"
    elif bias_rec.get("b_day") is None:
        bias = "同じ日・同じ芝ダの確定がまだ無い"
    else:
        bias = f"{bias_rec.get('favored') or '—'}が来ている" + ("(強)" if bias_rec.get("strong") else "") + f"・{bias_rec['n_prior']}R から"
    side = bias_rec.get("favored") if bias_rec and not bias_rec.get("excluded") and bias_rec.get("b_day") is not None else None
    s1 = None  # 抜けた馬(phase157): 予想の時点の発売中オッズ(名前がキー)
    key_of = {v["name"]: k for k, v in probs.items()}
    num_of_name = lambda nm: nf(m, res, key_of.get(nm), nm)[0] if nm in key_of else None  # noqa: E731
    st = site_market.standout(odds, num_of=lambda nm: num_of_name(nm) or 10**9)
    if st:
        hh = lambda nm: (*nf(m, res, key_of.get(nm), nm), nm)  # noqa: E731  (馬番, 枠, 名前)
        n0, f0, _ = hh(st[0])
        s1 = {"num": n0, "frame": f0, "name": st[0], "odds": odds[st[0]], "rivals": [hh(nm) for nm in st[1]]}
    drz = None  # 複勝の傾き(phase164): T3 の T−10 の値段だけで決める(予想の時点のオッズは使わない)
    d = helpers["drz"](row["rid"]) if helpers.get("drz") else None
    if d is not None:
        by_num = {}
        for k, v in probs.items():
            num, fr = nf(m, res, k, v["name"])
            if num is not None:
                by_num[int(num)] = (fr, v["name"])
        drz = {"status": d["status"], "marks": [(mk["num"], *by_num.get(mk["num"], (None, "?")), mk["v"]) for mk in d["marks"]]}
    return {"kind": "jra", "rid": row["rid"], "href": f"race_{row['rid']}.html", "post_time": (row.get("post_time") or "")[:16] or None,
            "track": row["track"], "r": row["r"], "name": m.get("name") or "", "signal": helpers["signal_tag"](p), "top": top,
            "dangers": dangers, "ups": ups, "front_n": front_count(replay), "bias": bias,
            "bias_side": side, "bias_strong": bool(side and bias_rec.get("strong")), "bias_n": bias_rec.get("n_prior") if side else None,
            "pop_at": helpers["odds_time"](p, row["date"]) if odds else None, "s1": s1, "drz": drz}


_LANE_X = {"内": 1, "中": 11, "外": 21}


def bias_badge(side: str | None, strong: bool = False, n: int | None = None, title: str = "") -> str:
    """当日の偏りの札(phase161): 内・中・外の 3 本の帯の図で有利な側を塗り、「内有利 / 外有利」。値は出さない。
    side = 記録の lean / favored("内" / "外")。それ以外(記録なし・対象外・確定がまだ無い・0)は灰色の「偏り —」。"""
    lit = side if side in ("内", "外") else None
    rects = "".join(f"<rect x='{x}' y='1' width='8' height='14' rx='2' fill='currentColor' opacity='{1 if k == lit else 0.22}'/>"
                    for k, x in _LANE_X.items())
    svg = f"<svg viewBox='0 0 30 16' width='26' height='14' aria-hidden='true'>{rects}</svg>"
    tt = f" title='{e(title)}'" if title else ""
    if not lit:
        return f"<span class='bb none'{tt}>{svg}偏り —</span>"
    cls = ("in" if lit == "内" else "out") + (" strong" if strong else "")
    return (f"<span class='bb {cls}'{tt}>{svg}{lit}有利" + ("<b>強</b>" if strong else "")
            + (f"<small>{int(n)}R から</small>" if n else "") + "</span>")


def bias_html(it: dict) -> str:
    """item の偏りの札。古い item(bias_side が無い)は札の灰色に、文字を title に。"""
    return bias_badge(it.get("bias_side"), bool(it.get("bias_strong")), it.get("bias_n"), it.get("bias") or "")


def _chip(num, frame, helpers) -> str:
    return helpers["num_chip"](num, frame) if helpers.get("num_chip") else e(num)


def base_html(it: dict) -> str:
    """「土台」の行の中身(phase145)。"""
    return e(site_market.base_text((it.get("top") or {}).get("pop"), "nar" if it.get("kind") == "nar" else "jra"))


def s1_line(it: dict, helpers: dict) -> str:
    """抜けた馬の 1 行の中身(カード・節で共通)。s1 が無ければ空。"""
    s = it.get("s1")
    if not s:
        return ""
    riv = "・".join(_chip(n, f, helpers) for n, f, _nm in s["rivals"]) or "—"
    return f"{_chip(s['num'], s['frame'], helpers)} <b>{e(s['name'])}</b> <span class='note'>{s['odds']:.1f}倍</span> → 相手 {riv}"


def s1_section(items: list[dict], helpers: dict) -> str:
    """直前の画面の節「抜けた馬のレース」(phase157)。items = これから発走するレース(発走順)。"""
    rows = [it for it in items if it.get("s1")]
    regions = sorted({it["kind"] for it in items}, key=lambda k: k != "jra")
    base = " / ".join(f"{'中央' if k == 'jra' else '地方'} {e(site_market.s1_text('nar' if k == 'nar' else 'jra'))}" for k in regions)
    body = "".join(f"<a class='s1row' href='{it['href']}' data-post='{e(it['post_time'] or '')}'><b class='soon-t'>{e((it['post_time'] or '')[11:16] or '—')}</b> "
                   f"<b>{e(it['track'])} {it['r']}R</b> {s1_line(it, helpers)}</a>" for it in rows)
    return (f"<div class='card s1'><div class='s1-h'><b>{S1_LABEL}(単勝 {site_market.S1_ODDS} 倍未満)のレース</b>"
            f"<span class='note'>{base or '土台 表なし'}</span></div>{body}"
            + ("" if rows else f"<p class='empty'>{S1_LABEL}のレースはない</p>") + "</div>")


def drz_line(it: dict, helpers: dict) -> str:
    """複勝の傾きの行の中身(phase164)。drz が無い(中央でない・読めない)なら空。"""
    d = it.get("drz")
    if not d:
        return ""
    if d["status"] == "before":
        return "<span class='note'>発走 10 分前から</span>"
    if not d["marks"]:
        return "該当なし"
    return "、".join(f"{_chip(n, f, helpers)} {e(nm)} <span class='note'>v {v:.2f}</span>" for n, f, nm, v in d["marks"]) + " <span class='note'>(未確認)</span>"


def card_html(it: dict, helpers: dict, hidden: bool = False) -> str:
    pct = helpers["pct"]
    t = it["top"]
    dang ="、".join(it["dangers"]) if it["dangers"] else "該当なし"
    ups = ("、".join(f"{_chip(n, f, helpers)} {e(nm)}" for n, f, nm in it["ups"]) if it.get("ups") else "該当なし")
    fn = it.get("front_n")
    front = ("確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>" if fn >= FRONT_MANY else f"逃げ候補 {fn}頭")
    pop = f"・{t['pop']}番人気" if t.get("pop") else ""
    time_txt = (it["post_time"] or "")[11:16] or "—"
    return (f"<a class='soon' href='{it['href']}' data-post='{e(it['post_time'] or '')}'{' hidden' if hidden else ''}>"
            f"<div class='soon-h'><b class='soon-t'>{e(time_txt)}</b><span class='soon-left'></span><b>{e(it['track'])} {it['r']}R</b>"
            f"<span class='note'>{e(it['name'])}</span>{it['signal']}<span class='tag'>{'中央' if it['kind'] == 'jra' else '地方'}</span></div>"
            f"<div class='soon-b'><div>◎ {_chip(t['num'], t['frame'], helpers)} <b>{e(t['name'])}</b> <span class='note'>3着内 {pct(t['top3'])}{e(pop)}</span></div>"
            f"<div><span class='lbl'>{BASE_LABEL}</span>{base_html(it)}</div>"
            + (f"<div><span class='lbl'>{S1_LABEL}</span>{s1_line(it, helpers)}</div>" if it.get("s1") else "")
            + (f"<div><span class='lbl'>{DRZ_LABEL}</span>{drz_line(it, helpers)}</div>" if it.get("drz") else "")
            + f"<div><span class='lbl'>危ない人気馬</span>{dang}</div>"
            f"<div><span class='lbl'>上がり好走</span>{ups}</div>"
            f"<div><span class='lbl'>展開</span>{front}<span style='margin-left:12px'>{bias_html(it)}</span></div></div></a>")


CSS = """
.soon{display:block;text-decoration:none;color:var(--txt);background:linear-gradient(145deg,#18242e,#111922);border:1px solid var(--line);border-radius:13px;padding:10px 12px;margin:0 0 10px}
.soon-h{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:13px}.soon-t{font-size:16px;color:var(--lime)}.soon-left{font-size:11px;color:var(--muted)}
.soon-b{display:grid;gap:3px;margin-top:6px;font-size:12px}.soon-b .lbl{display:inline-block;min-width:7em;color:var(--muted);font-size:11px}
.card.s1{padding:10px 12px}.s1-h{display:flex;flex-wrap:wrap;gap:2px 10px;align-items:baseline;font-size:13px;margin-bottom:4px}
.s1row{display:block;text-decoration:none;color:var(--txt);font-size:12px;padding:5px 0;border-top:1px solid #ffffff0c}.s1row .soon-t{font-size:13px;margin-right:6px}
"""

JS = """<script>
(function(){var now=new Date();var y=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(now).replace(',','');
document.querySelectorAll('.soon[data-post],.s1row[data-post]').forEach(function(a){var p=a.dataset.post;if(!p)return;var d=new Date(p.replace(' ','T')+':00+09:00');var m=Math.round((d-now)/60000);
var s=a.querySelector('.soon-left');if(m<0){a.hidden=true}else if(s){s.textContent='あと '+m+' 分'}});
var n=document.querySelectorAll('.soon:not([hidden])').length;var el=document.getElementById('soon-none');if(el)el.hidden=n>0})();
</script>"""


def soon_page(page_fn, items: list[dict], now: datetime, helpers: dict) -> str:
    items = [it for it in items if it and it.get("post_time")]
    items.sort(key=lambda it: it["post_time"])
    upcoming = [it for it in items if (minutes_to(it["post_time"], now) or -1) >= 0]
    near = [it for it in upcoming if (minutes_to(it["post_time"], now) or 0) <= SOON_MIN]
    later = [it for it in upcoming if it not in near]
    body = ("<div class='heading'><div><h1>直前</h1><div class='muted'>これから発走するレースを発走の順に。買い目の記録はレースのページで</div></div></div>"
            f"<p class='note'><span class='ex'>{e(NOTE)} </span>作成 {now.strftime('%H:%M')}</p>"
            + s1_section(upcoming, helpers)
            + "".join(card_html(it, helpers) for it in near)
            + "<p class='empty' id='soon-none'" + ("" if not near else " hidden") + ">90 分以内に発走するレースはない</p>"
            + (f"<details class='more'><summary>それより後のレース({len(later)})</summary>" + "".join(card_html(it, helpers) for it in later) + "</details>"
               if later else "")
            + JS)
    return page_fn("直前", body, active="soon")
