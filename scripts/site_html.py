"""HTML の部品(見出し・数字・枠・馬番・着順の札・買い目の行など)(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[1] / "src") not in sys.path:  # build_site と同じ(src の keiba_ai を読む)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.plan_b import BET_TYPES as PLAN_B_TYPES  # noqa: E402
from keiba_ai.plan_b import FORM_LABELS  # noqa: E402
from keiba_ai.plan_b import FORMS as PLAN_B_FORMS  # noqa: E402

from site_base import (
    WAKU_COLORS,
    MIN_HEAD_COUNT,
    e,
    nfkc,
    honmei,
    finish_of,
    num_frame,
    main_pred,
)


def bottom_nav_item(key: str, label: str, href: str, active: bool) -> str:
    """スマホの下ナビの 1 列。「直前」は真ん中の丸いボタン(phase129 1b)。「あと n 分」は NEXT_JS が入れる(一覧のページだけ)。"""
    if key == "soon":
        return f"<a href='{href}' class='bn-next{' active' if active else ''}'><i>次<small id='bn-left'></small></i><b>{e(label)}</b></a>"
    return f"<a href='{href}'{' class=active' if active else ''}>{e(label)}</a>"


# 次に発走するレースまでの分(ホーム・日別・直前のページ。.feature/.soon の data-post と、一覧の .race の .rtime から)。
# 今日のレースだけ。無ければ空のまま
NEXT_JS = """<script>
(function(){var el=document.getElementById('bn-left');if(!el)return;var now=new Date();
var f=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
var t=f.format(now).replace(',',''),today=t.slice(0,10),hm=t.slice(11,16),best=null;
var mm=function(s){return +s.slice(0,2)*60+ +s.slice(3,5)};
var take=function(d,h){if(d!==today||!/^\\d\\d:\\d\\d$/.test(h)||h<hm)return;var m=mm(h)-mm(hm);if(best===null||m<best)best=m};
document.querySelectorAll('[data-post]').forEach(function(x){var p=x.dataset.post||'';if(p.length>=16)take(p.slice(0,10),p.slice(11,16))});
document.querySelectorAll('.race[data-date]').forEach(function(x){var r=x.querySelector('.rtime');if(r&&x.dataset.state==='結果待ち')take(x.dataset.date,r.textContent.trim())});
if(best!==null)el.textContent='あと'+best+'分'})();
</script>"""


def heading(eyebrow: str, title: str, sub: str = "", right: str = "") -> str:
    """モックの見出し(小さな見出し・大きな見出し・説明)。title・sub は HTML(呼ぶ側でエスケープ)。
    英字だけの飾りの見出し(RACE DETAIL など)は出さない。「RACE DETAIL · 地方(暫定版)」は「 · 」の後ろだけ出す(2026-10-26)。"""
    label = eyebrow.split(" · ", 1)[1] if " · " in eyebrow else ("" if eyebrow.isascii() else eyebrow)
    return (f"<div class='heading'><div>{f'<div class=eyebrow>{e(label)}</div>' if label else ''}<h1>{title}</h1>"
            + (f"<div class='muted'>{sub}</div>" if sub else "") + f"</div>{right}</div>")


def stat(label: str, value: str, small: str = "", tone: str = "") -> str:
    """数字のタイル。tone: ""(黄緑・主の値)、"plain"(比較用の値は白)、"neg"(悪い向きの値は赤)。2026-10-26"""
    cls = f" class='{tone}'" if tone else ""
    return f"<div class='stat'><label>{label}</label><strong{cls}>{value}</strong><small>{small}</small></div>"


def panel(title: str, sub: str = "", badge: str = "", body: str = "", attrs: str = "") -> str:
    """モックの panel(見出しの行 ph と中身)。"""
    return (f"<section class='panel'{attrs}><div class='ph'><div><h2>{title}</h2>" + (f"<p>{sub}</p>" if sub else "")
            + f"</div>{badge}</div>{body}</section>")


def pct(x, d=1):
    return "—" if x is None else f"{x * 100:.{d}f}%"


def waku(frame) -> str:
    if not frame:
        return ""
    bg, fg = WAKU_COLORS.get(int(frame), ("#ccc", "#222"))
    return f"<span class='waku' style='background:{bg};color:{fg}' title='{int(frame)}枠'>{int(frame)}</span>"


def num_chip(num, frame) -> str:
    """馬番の箱。枠が分かれば枠色(色だけに頼らず title に「N枠」)、分からなければ数字だけ。"""
    if not num:
        return "?"
    if not frame:
        return f"<span class='waku nofr'>{int(num)}</span>"  # 枠が分からなくても同じ幅の箱(1桁・2桁で揃える、phase74)
    bg, fg = WAKU_COLORS.get(int(frame), ("#ccc", "#222"))
    return f"<span class='waku' style='background:{bg};color:{fg}' title='{int(frame)}枠'>{int(num)}</span>"


def fin_badge(finish) -> str:
    """着順の表示(2026-10-18)。色の箱にすると馬番の枠色の箱と紛れるので文字だけ。1〜3 着は太字。None は取消・除外・中止など。"""
    if finish is None:
        return "<span class='fin fx' title='取消・除外・中止など'>取消</span>"
    cls = "fin f3" if finish in (1, 2, 3) else "fin"
    return f"<span class='{cls}'>{finish}着</span>"


def hl_row(mark: str, num, frame, name_html: str, sub: str, val: str, val_label: str, ext: list, cls: str = "", fin: str = "",
           tags: str = "") -> str:
    """全馬の一覧の1行(phase74 3章 3。表をやめてスマホで2段)。1段目 印・馬番の箱・馬名・主な値、2段目 補足の値。
    name_html・ext・tags は呼ぶ側でエスケープ済みの HTML、sub・val_label は文字。fin(着順のバッジの HTML)を渡すと左端に出す(2026-10-18)。
    tags(札)は 1 段目と 2 段目の間の横幅いっぱいの行に出す(2026-11-03)。"""
    cls = (cls + " hasfin").strip() if fin else cls
    fin_html = f"<span class='hl-fin'>{fin}</span>" if fin else ""
    return (f"<div class='hl-row{' ' + cls if cls else ''}'>{fin_html}<b class='mark'>{e(mark)}</b><span class='hl-chip'>{num_chip(num, frame)}</span>"
            f"<div class='hl-name'>{name_html}{f'<small>{e(sub)}</small>' if sub else ''}</div>"
            f"<div class='hl-val'>{val}<small>{e(val_label)}</small></div>"
            + (f"<div class='hl-tags'>{tags}</div>" if tags.strip() else "")
            + f"<div class='hl-ext'>{''.join(f'<span>{x}</span>' for x in ext if x)}</div></div>")


def combo_html(items: list, sep: str = " - ") -> str:
    """組み合わせの表示(phase74)。items = [(馬番, 枠, 馬名)]。1頭の券種は馬番の箱と馬名、
    2頭以上は馬番の箱だけ(馬名の重複をなくす。馬名は出走馬の欄で見る)。"""
    if len(items) == 1:
        num, frame, name = items[0]
        return f"{num_chip(num, frame)} {e(name or '')}".strip()
    return f"<span class='combo'>{e(sep).join(num_chip(n, f) for n, f, _ in items)}</span>"


# --- 表示の部品 ---------------------------------------------------------------------------------


def verdict_tag(p) -> str:
    if p is None:
        return '<span class="tag skip">—</span>'
    v, g = p["verdict"] or "—", p["grade"] or ""
    cls = {"買い": "buy", "少額": "small"}.get(v, "skip") + grade_class(v, g)
    return f'<span class="tag {cls}">{e({"買い": "買い判定"}.get(v, v))}{e(" " + g) if g and v != "見送り" else ""}</span>'


def grade_class(verdict, grade) -> str:
    """買いの判定の S/A/B/C を緑の濃さの段で出すためのクラス(phase129 1a、表示だけ)。少額・見送りは付けない。"""
    return f" g-{grade}" if verdict == "買い" and grade in ("S", "A", "B", "C") else ""


def skip_reasons(p, meta: dict, rule) -> tuple[list[str], bool]:
    """見送りの理由(表示用)。記録の判定と合わなければ「確認できない」(サイト側で判定し直さない)。"""
    reasons = []
    cond = nfkc(meta.get("conditions"))
    if "2歳" in cond:
        reasons.append("2歳戦")
    if "新馬" in cond or "新馬" in nfkc(meta.get("name")):
        reasons.append("新馬戦")
    if meta.get("head_count") and meta["head_count"] < MIN_HEAD_COUNT:
        reasons.append(f"{meta['head_count']}頭立て")
    th = (rule or {}).get("skip_cutoff")
    if p["confidence"] is not None and th is not None and p["confidence"] < th:
        reasons.append("自信スコアが基準未満")
    consistent = bool(reasons) == (p["verdict"] == "見送り") or p["verdict"] == "少額"
    return reasons, consistent


def reason_text(p, meta, rule) -> str:
    if p is None:
        return ""
    th = (rule or {}).get("skip_cutoff")
    score = f"自信スコア {pct(p['confidence'])}(見送りの基準 {pct(th)})" if p["confidence"] is not None and th else ""
    reasons, ok = skip_reasons(p, meta, rule)
    if p["verdict"] == "見送り":
        why = "・".join(reasons) if ok else "理由はサイトでは確認できない"
        return f"見送りの理由: {why}" + (f" / {score}" if score else "")
    return score


def short_reason(p, meta, rule) -> str:
    if p is None or p["verdict"] != "見送り":
        return ""
    reasons, ok = skip_reasons(p, meta, rule)
    return ("・".join(r.replace("自信スコアが基準未満", "基準未満") for r in reasons)) if ok else "理由不明"


def src_mark(item) -> str:
    if item is None:
        return ""
    p, src = item
    if src == "batch":
        return "<span class='tag skip' title='結果の取り込み後に作った予想(レース前には見られなかった)'>一括</span>"
    if src == "auto":
        return ""  # 「自動」の札は出さない(2026-11-21 ユーザー「意味がわからないので消していい」。普段の予想はほぼ全部これ)
    return "<span class='tag' title='発走前に作った予想'>発走前</span>"


def src_note(item) -> str:
    if item is None:
        return ""
    p, src = item
    if src == "batch":
        return "一括(レース後に作成)"
    t = p["predicted_at"] or ""
    label = f"{t[5:7]}/{t[8:10]} {t[11:16]}" if len(t) >= 16 else "時点不明"
    if src == "auto":
        return f"自動の発走前の予想 {label} 時点(発走の5分前より前に作成。最終確定版ではない)"
    return f"発走前 {label}" + ("(同じ日に作成のため発走前か確認できない)" if p["pre_race_flag"] == "same_day" else "")


def odds_time(p, race_date: str) -> str:
    as_of = p["odds_as_of"] or ""
    if len(as_of) < 16:
        return "時点不明"
    label = f"{as_of[5:7]}/{as_of[8:10]} {as_of[11:16]}"
    return label + ("(前日)" if race_date and as_of[:10] < race_date else "")


def bet_lines(p, probs, meta, res) -> list[dict]:
    """買い目A の各点: 表示用の文字列と、結果が出ていれば的中/外れ(evaluate_predictions と同じ combination_key で照合)。"""
    if not p or not p["plan_json"]:
        return []
    return [annotate_bet(b["type"], b["horses"], b["p"], probs, meta, res) for b in json.loads(p["plan_json"])["bets"]]


def annotate_bet(bet_type: str, horses, prob, probs, meta, res) -> dict:
    """1点の表示用の文字列(馬番と馬名)と、結果が出ていれば的中/外れ/払戻額/返還/照合できない。
    照合に使う馬番は entries からだけ取る(展開アニメーションの馬番では照合しない、phase62 1.1)。"""
    labels, chips, found, refund = [], [], [], False
    for h in horses:
        name = probs.get(h, {}).get("name", h)
        num, frame = num_frame(meta, res, h, name)
        labels.append(f"{num or '?'} {name}")
        chips.append((num, frame, name))  # 表示用(馬名は combo_html でエスケープする、phase63 中3)
        v = finish_of(res, h, name)
        found.append(v["num"] if v and v.get("num") else None)
        refund = refund or bool(v and v.get("scratched"))
    hit, yen, unknown, unmatched = None, None, False, False
    if res["done"]:
        if not all(found):
            unmatched = True  # entries に無い馬を含む → 外れと決めない
        elif refund:
            pass  # 取消・除外の馬を含む点は返還
        elif any(bt == bet_type for bt, _ in res["pay_keys"]):
            key = (bet_type, combination_key([int(n) for n in found], bet_type))
            hit, yen = key in res["pay_keys"], res["pay_keys"].get(key)
        else:
            unknown = True  # その券種の払戻が保存されていない(組数の不一致・返還など)→ 外れと決めない
    sep = " → " if bet_type in ("馬単", "3連単") else " - "
    return {"type": bet_type, "text": sep.join(labels), "html": combo_html(chips, sep), "p": prob, "hit": hit, "yen": yen, "unknown": unknown,
            "refund": bool(res["done"] and refund and all(found)), "unmatched": unmatched}


def plan_b_section(p, probs, meta, res) -> str:
    """買い目B(連系・参考、phase21)。要約表(券種×形の点数・的中確率)と、各点は折りたたみ。"""
    raw = p["plan_b_json"] if p is not None and "plan_b_json" in p.keys() else None
    if not raw:
        return "<div class='card'><b>買い目B(連系・参考)</b> <span class='note'>なし</span></div>"
    plan = json.loads(raw)
    forms = {(f["type"], f["form"]): f for f in plan["forms"]}
    head = "".join(f"<th>{e(FORM_LABELS[k])}</th>" for k in PLAN_B_FORMS)
    rows, details = [], []
    for bt in PLAN_B_TYPES:
        cells = []
        for form in PLAN_B_FORMS:
            f = forms.get((bt, form))
            if not f or not f["available"]:
                cells.append("<td class='note'>組めない</td>")
                continue
            lines = [annotate_bet(bt, b["horses"], b["p"], probs, meta, res) for b in f["bets"]]
            hits = [b for b in lines if b["hit"]]
            mark = ""
            if res["done"]:
                mark = (f" <span class='tag hit'>的中あり</span>" if hits else
                        " <span class='tag skip'>払戻を確認できない</span>" if any(b["unknown"] for b in lines) else
                        " <span class='tag miss'>外れ</span>")
            cells.append(f"<td>{len(lines)}点 <span class='note'>{pct(f['hit_probability'])}</span>{mark}</td>")
            body = ("<div class='tablewrap'><table style='min-width:0'><tr><th class='l'>組み合わせ</th><th>推定的中率</th><th>結果</th></tr>"
                    + "".join(f"<tr><td class='l'>{b['html']}</td><td>推定 {pct(b['p'])}</td><td>{hit_tag(b) or '—'}</td></tr>" for b in lines)
                    + "</table></div>")
            details.append(f"<details><summary>{e(bt)} {e(FORM_LABELS[form])}({len(lines)}点・的中確率 {pct(f['hit_probability'])})</summary>{body}</details>")
        rows.append(f"<tr><td>{e(bt)}</td>{''.join(cells)}</tr>")
    skip = p["verdict"] not in ("買い", "少額")
    return (f"<div class='card {'muted' if skip else ''}'><b>買い目B(連系・参考)</b>"
            f"<div class='scroll'><table><tr><th>券種</th>{head}</tr>{''.join(rows)}</table></div>{''.join(details)}</div>")


def hit_tag(b: dict) -> str:
    """的中なら払戻額(100円あたり、payouts の実データ)と倍率。倍率は10円単位の払戻を切り捨てで1桁に。"""
    if b.get("unmatched"):
        return "<span class='tag skip' title='買い目の馬が結果の表に無い'>照合できない</span>"
    if b.get("refund"):
        return "<span class='tag skip' title='取消・除外の馬を含む'>↺ 返還</span>"
    if b.get("unknown"):
        return "<span class='tag skip'>払戻を確認できない</span>"
    if b["hit"] is None:
        return ""
    if not b["hit"]:
        return "<span class='tag miss'>外れ</span>"
    y = b["yen"]
    if not y:
        return "<span class='tag hit'>的中</span>"
    return f"<span class='tag hit'>的中 {y:,}円({y // 100}.{y % 100 // 10}倍)</span>"


def _st(key: str, label: str, cls: str = "", note: str = "") -> dict:
    return {"key": key, "label": label, "cls": cls, "note": note}


def state_tag(st: dict, with_note: bool = True) -> str:
    note = f" <span class='note'>{e(st['note'])}</span>" if st.get("note") and with_note else ""
    label = st["label"].removeprefix("■ ")  # 「結果あり」の印の ■ は画面に出さない(2026-11-21 ユーザー「必要ないなら消して」。中央・地方とも札はここを通る)
    return f"<span class='st {st['cls']}'>{e(label)}</span>{note}"


def jra_state(row, today: str) -> dict:
    """結果状態(UI 仕様 6.3、phase62 1.1)。上から順に最初に当たったもの。的中・不的中は本線の買い目(買い目A)で決める。"""
    if row["date"] == "日付不明":
        return _st("日付不明", "? 日付不明", "st-warn")
    res = row["res"]
    if not res["done"]:
        if row["date"] >= today:
            return _st("結果待ち", "… 結果待ち", "st-wait")
        return _st("結果未取得", "? 結果未取得", "st-warn")
    if row.get("main_v2"):  # phase266: 替えの後は画面の印(予想2)の ◎ の着順だけ。的中・不的中(買い目A)は付けない
        return main_state(row, res)
    item = row["a1"]
    probs = json.loads(item[0]["probs_json"]) if item else {}
    if not probs:
        return _st("結果あり", "■ 結果あり", "", "A1 の予想なし")
    p = item[0]
    k, h = honmei(probs)
    v = finish_of(res, k, h["name"])
    if v is None:
        hon = "◎を結果の表で照合できない"
    elif v["scratched"]:
        hon = "◎取消・除外"
    else:
        hon = f"◎{v['finish']}着" if v["finish"] else "◎着順なし"
    if p["verdict"] == "見送り":
        return _st("見送り", "− 見送り", "st-miss", hon)
    bets = bet_lines(p, probs, row["meta"], res)
    if not bets:
        return _st("結果あり", "■ 結果あり", "", hon + "・買い目A なし")
    if any(b["hit"] for b in bets):
        return _st("的中", "✓ 買い目A 的中", "st-hit", hon)
    if v is not None and v["scratched"]:
        return _st("取消", "⊘ ◎取消", "st-warn", "◎が取消・除外")
    if all(b["refund"] for b in bets):
        return _st("返還", "↺ 返還", "st-miss", hon)
    if any(b["unknown"] or b["unmatched"] for b in bets):
        return _st("結果未取得", "? 払戻を確認できない", "st-warn", hon)
    return _st("不的中", "✗ 買い目A 不的中", "st-miss", hon + ("・一部返還" if any(b["refund"] for b in bets) else ""))


def main_state(row, res) -> dict:
    """phase266 の結果状態: 画面の印の ◎ の着順だけ(「■ ◎3着」)。◎ が取消なら「取消」。予想が無ければ「結果あり」。"""
    item = main_pred(row)
    probs = json.loads(item[0]["probs_json"]) if item and item[0]["probs_json"] else {}
    if not probs:
        return _st("結果あり", "■ 結果あり", "", "予想なし")
    k, h = honmei(probs)
    v = finish_of(res, k, h["name"])
    if v is None:
        return _st("結果あり", "■ 結果あり", "", "◎を結果の表で照合できない")
    if v["scratched"]:
        return _st("取消", "⊘ ◎取消", "st-warn", "◎が取消・除外")
    return _st("結果あり", f"■ ◎{v['finish']}着" if v["finish"] else "■ ◎着順なし", "")


def honmei_result(row) -> str:
    res, item = row["res"], row["a1"]
    if not res["done"] or item is None:
        return '<span class="note">結果待ち</span>'
    k, h = honmei(json.loads(item[0]["probs_json"]))
    v = finish_of(res, k, h["name"])
    if v is None or v["finish"] is None:
        return '<span class="tag miss">取消など</span>'
    return f'<span class="tag {"hit" if str(v["num"]) in res["place"] else "miss"}">◎{v["finish"]}着</span>'
