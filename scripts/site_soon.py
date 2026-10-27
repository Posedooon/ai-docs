"""直前の 1 画面(phase128): 今日のこれから発走するレースを、発走の順に 1 枚ずつのカードで。既存の部品を並べるだけ。

材料(1 レース = item): kind・rid・href・post_time("YYYY-MM-DD HH:MM")・track・r・name・signal(判定の HTML)・
top({num, frame, name, top3, pop})・values([(num, frame, name, ratio)]、中央だけ。表示の名前は「A1 が強気」で割安ではない)・dangers([HTML])・front_n・bias(文字)。
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from keiba_ai.pace import FRONT_THRESHOLD  # noqa: E402  phase135(閾値を 1 か所に)

SOON_MIN = 90  # これより先のレースは折りたたみ
VALUE_RATIO = 1.3  # 「A1 が強気」の馬: モデルの勝率 ÷ 市場の勝率。割安の目印ではない(phase116 E1 ではこの帯の回収率が最も低い。監査 2026-10-27 E1)
VALUE_WIN_MIN = 0.05
VALUE_N = 3
VALUE_LABEL = "A1 が強気"  # 旧「割安」。文言だけの変更(2026-10-27、監査 E1)
FRONT_POS = FRONT_THRESHOLD  # 逃げ候補 = 予想の3角の順位 ÷ 頭数 ≤ 0.25(phase88 と同じ。pace の値を読む、phase135)
FRONT_MANY = 3
NOTE = ("参考。「A1 が強気」は A1 の勝率 ÷ 市場の勝率 ≥ 1.3 の馬で、開発期間の探索(phase116)ではこの帯の回収率が最も低く、割安の目印ではない。"
        "危ない人気馬・上がり好走(前走 3着内で上がり 3 位以内)・逃げ候補・当日の偏りも効果は未確認で、確率・判定・買い目には入っていない。"
        "市場の勝率は予想の時点の発売中オッズ(1 ÷ オッズを正規化。最大で約 1 時間前の値)で、発走時のオッズとは違う。買い目の記録は各レースのページで。")


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def market_win(odds: dict) -> dict:
    inv = {k: 1.0 / o for k, o in odds.items() if isinstance(o, (int, float)) and o > 0}
    s = sum(inv.values())
    return {k: v / s for k, v in inv.items()} if s else {}


def value_picks(probs: dict, odds: dict, ratio_min: float = VALUE_RATIO, win_min: float = VALUE_WIN_MIN, n: int = VALUE_N) -> list[tuple]:
    """[(key, ratio)] 比の高い順。probs = {key: {name, win}}、odds = {name: 単勝オッズ}。"""
    mk = market_win(odds)
    out = []
    for k, v in probs.items():
        w, m = v.get("win"), mk.get(v.get("name"))
        if w is None or not m or w < win_min:
            continue
        r = w / m
        if r >= ratio_min:
            out.append((k, r))
    return sorted(out, key=lambda x: -x[1])[:n]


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
    values = []
    for k, r in value_picks(probs, odds):
        num, fr = nf(m, res, k, probs[k]["name"])
        values.append((num, fr, probs[k]["name"], r))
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
    return {"kind": "jra", "rid": row["rid"], "href": f"race_{row['rid']}.html", "post_time": (row.get("post_time") or "")[:16] or None,
            "track": row["track"], "r": row["r"], "name": m.get("name") or "", "signal": helpers["signal_tag"](p), "top": top,
            "values": values, "dangers": dangers, "ups": ups, "front_n": front_count(replay), "bias": bias,
            "pop_at": helpers["odds_time"](p, row["date"]) if odds else None}


def _chip(num, frame, helpers) -> str:
    return helpers["num_chip"](num, frame) if helpers.get("num_chip") else e(num)


def card_html(it: dict, helpers: dict, hidden: bool = False) -> str:
    pct = helpers["pct"]
    t = it["top"]
    vals = ("、".join(f"{_chip(n, f, helpers)} {e(nm)} <b>×{r:.1f}</b>" for n, f, nm, r in it["values"]) if it["values"]
            else ("該当なし" if it.get("pop_at") else "発売中のオッズなし"))
    dang = "、".join(it["dangers"]) if it["dangers"] else "該当なし"
    ups = ("、".join(f"{_chip(n, f, helpers)} {e(nm)}" for n, f, nm in it["ups"]) if it.get("ups") else "該当なし")
    fn = it.get("front_n")
    front = ("確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>" if fn >= FRONT_MANY else f"逃げ候補 {fn}頭")
    pop = f"・{t['pop']}番人気" if t.get("pop") else ""
    time_txt = (it["post_time"] or "")[11:16] or "—"
    return (f"<a class='soon' href='{it['href']}' data-post='{e(it['post_time'] or '')}'{' hidden' if hidden else ''}>"
            f"<div class='soon-h'><b class='soon-t'>{e(time_txt)}</b><span class='soon-left'></span><b>{e(it['track'])} {it['r']}R</b>"
            f"<span class='note'>{e(it['name'])}</span>{it['signal']}<span class='tag'>{'中央' if it['kind'] == 'jra' else '地方'}</span></div>"
            f"<div class='soon-b'><div>◎ {_chip(t['num'], t['frame'], helpers)} <b>{e(t['name'])}</b> <span class='note'>3着内 {pct(t['top3'])}{e(pop)}</span></div>"
            f"<div><span class='lbl'>{VALUE_LABEL}</span>{vals}</div><div><span class='lbl'>危ない人気馬</span>{dang}</div>"
            f"<div><span class='lbl'>上がり好走</span>{ups}</div>"
            f"<div><span class='lbl'>展開</span>{front}<span class='lbl' style='margin-left:12px'>偏り</span>{e(it['bias'])}</div></div></a>")


CSS = """
.soon{display:block;text-decoration:none;color:var(--txt);background:linear-gradient(145deg,#18242e,#111922);border:1px solid var(--line);border-radius:13px;padding:10px 12px;margin:0 0 10px}
.soon-h{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:13px}.soon-t{font-size:16px;color:var(--lime)}.soon-left{font-size:11px;color:var(--muted)}
.soon-b{display:grid;gap:3px;margin-top:6px;font-size:12px}.soon-b .lbl{display:inline-block;min-width:7em;color:var(--muted);font-size:11px}
"""

JS = """<script>
(function(){var now=new Date();var y=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(now).replace(',','');
document.querySelectorAll('.soon[data-post]').forEach(function(a){var p=a.dataset.post;if(!p)return;var d=new Date(p.replace(' ','T')+':00+09:00');var m=Math.round((d-now)/60000);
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
            f"<p class='note'>{e(NOTE)} 作成 {now.strftime('%H:%M')}。</p>"
            + "".join(card_html(it, helpers) for it in near)
            + "<p class='empty' id='soon-none'" + ("" if not near else " hidden") + ">90 分以内に発走するレースはない</p>"
            + (f"<details class='more'><summary>それより後のレース({len(later)})</summary>" + "".join(card_html(it, helpers) for it in later) + "</details>"
               if later else "")
            + JS)
    return page_fn("直前", body, active="soon")
