"""直前の 1 画面(phase128): 今日のこれから発走するレースを、発走の順に 1 枚ずつのカードで。既存の部品を並べるだけ。

材料(1 レース = item): kind・rid・href・post_time("YYYY-MM-DD HH:MM")・track・r・name・signal(判定の HTML)・
top({num, frame, name, top3, pop})・dangers([HTML]、馬ごとに 1 つ、phase180)・ups・front_n・bias(文字)・pop_at。
「A1 が強気」の行は phase145 で外した(回収率が最も低い帯、監査 E1)。その後の「土台」(◎の人気帯の市場の平均の回収率)の行も
2026-10-31 にユーザーの指示で外した(意味が伝わらない)。
s1(phase157)= 抜けた馬(単勝 1.5 倍未満)と相手(次にオッズの低い 3 頭)。市場の人気だけで決める。節とカードの 1 行に出す(表示だけ)。
mb(phase179)= 万馬券の見込み(site_manbaken.chance)。節「高配当期待のレース」とレース詳細のサマリに出す(カードには出さない)。
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from keiba_ai.pace import FRONT_THRESHOLD  # noqa: E402  phase135(閾値を 1 か所に)

import site_manbaken  # noqa: E402  phase179(万馬券の見込み)
import site_market  # noqa: E402  phase157(抜けた馬)
from site_nar_kochi import LABEL as KPLUS_LABEL, NOTE as KPLUS_NOTE  # noqa: E402  phase292(人気以上に来る(高知馬))

SOON_MIN = 90  # これより先のレースは折りたたみ
FRONT_POS = FRONT_THRESHOLD  # 逃げ候補 = 予想の3角の順位 ÷ 頭数 ≤ 0.25(phase88 と同じ。pace の値を読む、phase135)
FRONT_MANY = 3
NOTE = ("参考。◎の人気は、中央は予想の時点の発売中オッズ(最大で約 1 時間前)、地方は発走 60 分前より後に取った最後の出馬表で、"
        "確定の人気とずれることがある。"
        "危ない人気馬・上がり好走(前走 3着内で上がり 3 位以内)・逃げ候補・当日の偏りは効果が未確認で、確率・判定・買い目には入っていない。"
        "「2014〜19年で来にくい」と付いた人気馬だけは、3着以内に来にくいことを過去の 1 回の確認で確かめた(儲かるかは未確認)。"
        "「抜けた馬」は単勝 1.5 倍未満の馬がいるレースを市場の人気だけで並べた物(相手 = 次にオッズの低い 3 頭)。買い目ではない。"
        "買い目の記録は各レースのページで。")
S1_LABEL = "抜けた馬"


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


def add_danger(acc: dict, key, num, frame, name, pop, why: str) -> None:
    """危ない人気馬の理由を馬ごとに集める(phase180、11/01 ユーザーの指示「まとめて出して」)。"""
    d = acc.setdefault(key, {"num": num, "frame": frame, "name": name, "pop": pop, "why": []})
    if why not in d["why"]:
        d["why"].append(why)


def danger_rows(acc: dict, helpers: dict) -> list[str]:
    """馬ごとに 1 つ「⑩ アヴレディール 2番人気・芝ダ替わり・前走逃げ勝ち」。人気の順(分からない馬は後)、同じなら馬番の順。"""
    out = []
    for d in sorted(acc.values(), key=lambda d: (d["pop"] or 99, d["num"] or 99)):
        sub = ([f"{d['pop']}番人気"] if d["pop"] else []) + d["why"]
        out.append(f"<span class='dg'>{_chip(d['num'], d['frame'], helpers)} {e(d['name'])}<small>{e('・'.join(sub))}</small></span>")
    return out


JPLUS_NOTE = ("この場で、オッズの見込みより3着内に来る向きの騎手(phase189、2023-10〜2026-06、差は 1pt 前後)。"
              "人気ほど来ない騎手は、1〜3 番人気なら「危ない人気馬」の理由に出す。予想・判定・買い目には使っていない")


def jplus_html(it: dict, helpers: dict) -> str:
    """地方の直前の画面の「人気以上に来る騎手」の行(phase189、2026-11-06)。jplus = [(馬番, 枠, 馬名)]。"""
    return "、".join(f"{_chip(n, f, helpers)} {e(nm)}" for n, f, nm in it["jplus"]) if it.get("jplus") else "該当なし"


def dangers_html(it: dict) -> str:
    return f"<span class='dgs'>{''.join(it['dangers'])}</span>" if it["dangers"] else "該当なし"


def minutes_to(post_time: str | None, now: datetime) -> int | None:
    if not post_time or len(post_time) < 16:
        return None
    try:
        pt = datetime.strptime(post_time[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
    except ValueError:
        return None
    return round((pt - now).total_seconds() / 60)


def jra_item(row: dict, bias_rec: dict | None, replay: list[dict], helpers: dict) -> dict | None:
    """中央の 1 レースの材料。helpers = build_site の部品(signal_tag・num_frame・popularity・ordered_probs・site_signals.minus_words)。"""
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
    new = bool(row.get("main_v2"))  # phase266: 替えの後は ◎ を予想2 から、判定の札を出さない。危ない人気馬などの材料は予想1 のまま
    top_probs = probs
    if new and row.get("v2"):
        try:
            top_probs = json.loads(row["v2"][0]["probs_json"]) or probs
        except (TypeError, ValueError, KeyError, IndexError):
            top_probs = probs
    k0, v0 = helpers["ordered_probs"](top_probs)[0]
    num0, fr0 = nf(m, res, k0, v0["name"])
    top = {"num": num0, "frame": fr0, "name": v0["name"], "top3": v0.get("top3"), "pop": pop.get(v0["name"])}
    dacc: dict = {}  # 危ない人気馬は馬ごとにまとめる(phase180)
    add = lambda k, why: add_danger(dacc, k, *nf(m, res, k, probs[k]["name"]), probs[k]["name"], pop.get(probs[k]["name"]), why)  # noqa: E731
    fade = row.get("fade") or {}
    for k, en in fade.items():
        if en and en.get("fade") and k in probs:
            add(k, en.get("reason") or "人気ほど来ない")  # 当たった印の言葉(phase228。H116 の形なら「(2014〜19年で来にくい)」を添える)
    ups = []
    ups_hidden = any(en and en.get("up_crowded") for en in fade.values())  # 札が多すぎるレースは行ごと出さない(site_fade.UP_CROWD)
    for k, en in fade.items():  # 上がり好走(H103、phase144)
        if not ups_hidden and en and en.get("up") and k in probs:
            num, fr = nf(m, res, k, probs[k]["name"])
            ups.append((num, fr, probs[k]["name"]))
    for k in (row.get("danger") or {}):
        if k in probs:
            add(k, "芝ダ替わり")  # 危険な人気馬(phase34)= 芝⇔ダート替わりの 1〜5 番人気
    sig = row.get("signals") or {}
    for k, sigs in (sig.get("by_key") or {}).items():
        if k in probs and pop.get(probs[k]["name"], 99) <= 3 and sigs:
            for w in helpers["minus_words"](sigs):  # 「印 −○」は 11/17 に札の名前へ替えた
                add(k, w)
    hm_missing = None
    if row.get("hour_move"):  # 1 時間で急に売れた馬(10 分前の人気 1〜3 番だけ)・取れなかったレースは「確認できない」(phase246。表示だけ)
        try:
            import site_hour_move
            for k in probs:
                why = site_hour_move.danger_reason(row["hour_move"], nf(m, res, k, probs[k]["name"])[0])
                if why:
                    add(k, why)
            hm_missing = site_hour_move.missing_text(row["hour_move"])
        except Exception:  # noqa: BLE001 - 参考の表示。作れなければ出さない
            pass
    dangers = danger_rows(dacc, helpers)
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
    fb = []  # 初ブリンカー(phase287、表示だけ)。該当があるときだけ行を出す
    if row.get("first_blinker"):
        try:
            import site_blinker
            fb = site_blinker.soon_list(row["first_blinker"], m)
        except Exception:  # noqa: BLE001 - 参考の表示。作れなければ出さない
            fb = []
    return {"fb": fb,"kind": "jra", "rid": row["rid"], "href": f"race_{row['rid']}.html", "post_time": (row.get("post_time") or "")[:16] or None,
            "track": row["track"], "r": row["r"], "name": m.get("name") or "", "signal": helpers["a1_signal"](row) if new else helpers["signal_tag"](p), "top": top,
            "dangers": dangers, "ups": ups, "ups_hidden": ups_hidden, "front_n": front_count(replay), "bias": bias,
            "bias_side": side, "bias_strong": bool(side and bias_rec.get("strong")), "bias_n": bias_rec.get("n_prior") if side else None,
            "pop_at": helpers["odds_time"](p, row["date"]) if odds else None, "s1": s1, "hm_missing": hm_missing,
            "mb": site_manbaken.chance(list(odds.values()), "jra") if odds else None}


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
    body = "".join(f"<a class='s1row' href='{it['href']}' data-post='{e(it['post_time'] or '')}'><b class='soon-t'>{e((it['post_time'] or '')[11:16] or '—')}</b> "
                   f"<b>{e(it['track'])} {it['r']}R</b> {s1_line(it, helpers)}</a>" for it in rows)
    return (f"<div class='card s1'><div class='s1-h'><b>{S1_LABEL}(単勝 {site_market.S1_ODDS} 倍未満)のレース</b></div>{body}"
            + ("" if rows else f"<p class='empty'>{S1_LABEL}のレースはない</p>") + "</div>")


def card_html(it: dict, helpers: dict, hidden: bool = False) -> str:
    pct = helpers["pct"]
    t = it["top"]
    dang = dangers_html(it)
    ups = ("、".join(f"{_chip(n, f, helpers)} {e(nm)}" for n, f, nm in it["ups"]) if it.get("ups") else "該当なし")
    fn = it.get("front_n")
    front = ("確認できない" if fn is None else f"<span class='tag warn'>逃げ候補 {fn}頭</span>" if fn >= FRONT_MANY else f"逃げ候補 {fn}頭")
    pop = f"・{t['pop']}番人気" if t.get("pop") else ""
    time_txt = (it["post_time"] or "")[11:16] or "—"
    return (f"<a class='soon' href='{it['href']}' data-post='{e(it['post_time'] or '')}'{' hidden' if hidden else ''}>"
            f"<div class='soon-h'><b class='soon-t'>{e(time_txt)}</b><span class='soon-left'></span><b>{e(it['track'])} {it['r']}R</b>"
            f"<span class='note'>{e(it['name'])}</span>{it['signal']}<span class='tag'>{'中央' if it['kind'] == 'jra' else '地方'}</span></div>"
            f"<div class='soon-b'><div>◎ {_chip(t['num'], t['frame'], helpers)} <b>{e(t['name'])}</b> <span class='note'>3着内 {pct(t['top3'])}{e(pop)}</span></div>"
            + (f"<div><span class='lbl'>{S1_LABEL}</span>{s1_line(it, helpers)}</div>" if it.get("s1") else "")
            + f"<div><span class='lbl'>危ない人気馬</span>{dang}</div>"
            + (f"<div><span class='lbl' title='{e(it['hm_missing'][1])}'>1時間の動き</span>確認できない</div>" if it.get("hm_missing") else "")
            + ("" if it.get("ups_hidden") else f"<div><span class='lbl'>上がり好走</span>{ups}</div>")
            + (f"<div><span class='lbl'>初ブリンカー</span>{'、'.join(f'{_chip(n, f, helpers)} {e(nm)}' for n, f, nm in it['fb'])}</div>"
               if it.get("fb") else "")
            + (f"<div><span class='lbl' title='{e(JPLUS_NOTE)}'>人気以上に来る騎手</span>{jplus_html(it, helpers)}</div>" if it.get("jplus") is not None else "")
            + (f"<div><span class='lbl' title='{e(KPLUS_NOTE)}'>{KPLUS_LABEL}</span>{'、'.join(f'{_chip(n, f, helpers)} {e(nm)}' for n, f, nm in it['kplus'])}</div>"
               if it.get("kplus") else "")  # phase292、該当がある時だけ
            + (f"<div><span class='lbl' title='{e(it['bancho']['note'])}'>{e(it['bancho']['label'])}</span>"
               f"{'、'.join(f'{_chip(n, f, helpers)} {e(nm)}' for n, f, nm in it['bancho']['rows'])}</div>"
               if it.get("bancho") else "")  # phase302、該当がある時だけ(言葉は site_nar_bancho から材料として渡る)
            + f"<div><span class='lbl'>展開</span>{front}<span style='margin-left:12px'>{bias_html(it)}</span></div></div></a>")


# 2026-11-03: スマホで小さかった文字を一段大きく(本文 12→13px、注記 11→12px)、「あと N 分」を目立たせる
CSS = """
.soon{display:block;text-decoration:none;color:var(--txt);background:linear-gradient(145deg,#18242e,#111922);border:1px solid var(--line);border-radius:13px;padding:10px 12px;margin:0 0 10px}
.soon-h{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:14px}.soon-t{font-size:17px;color:var(--lime)}.soon-left{font-size:13px;font-weight:800;color:var(--txt)}
.soon-b{display:grid;gap:4px;margin-top:6px;font-size:13px}.soon-b .lbl{display:inline-block;min-width:7em;color:var(--muted);font-size:12px}
.dgs{display:grid;gap:4px}.dg small{margin-left:6px;color:var(--muted);font-size:12px}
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
            + site_manbaken.section_html(upcoming)
            + "".join(card_html(it, helpers) for it in near)
            + "<p class='empty' id='soon-none'" + ("" if not near else " hidden") + ">90 分以内に発走するレースはない</p>"
            + (f"<details class='more'><summary>それより後のレース({len(later)})</summary>" + "".join(card_html(it, helpers) for it in later) + "</details>"
               if later else "")
            + JS)
    return page_fn("直前", body, active="soon")
