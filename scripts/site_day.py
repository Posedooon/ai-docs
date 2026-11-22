"""日・トップ・過去・直前(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import json

from site_base import (
    e,
    popularity,
    finish_of,
    horse_num,
    num_frame,
    is_recommended,
    main_pred,
)
from site_html import (
    stat,
    pct,
    num_chip,
    fin_badge,
    src_mark,
    odds_time,
    bet_lines,
    state_tag,
)
from site_race import (
    a1_signal,
    ordered_probs,
    signal_tag,
    num_box,
    _who,
    gauge_buy_tag,
    gauge_card_tags,
)


def today_day(dates, today: str) -> str | None:
    """ナビの「中央」「地方」で開く日: 今日に予想があれば今日、無ければ次の開催日、それも無ければ最後の開催日。"""
    ds = sorted(dates)
    return today if today in ds else next((d for d in ds if d > today), ds[-1] if ds else None)


# トップの過去成績(タイルの4枚目)に回収率・的中率の数字を出すか(phase62 3章)。一括の予想は確認期間(2026-10-03〜)にしか無く、
# 全期間の回収率は確認期間の途中経過そのものになる。phase62 では False(件数だけ)、phase74 でユーザーが出すと決めた
TOP_SUMMARY_ROI = True  # phase74 9.1 Q2(ユーザーの決定 2026-10-15)で出す


def top_summary(rows_all: list, show_roi: bool | None = None) -> str:
    """過去成績(UI 仕様 3.1 の1番目)をモックのタイルの4枚目に。一括の予想・判定が買い・少額・全期間の総合(単勝・複勝・馬連)。"""
    import site_stats

    show_roi = TOP_SUMMARY_ROI if show_roi is None else show_roi
    recs = [r["stats"]["batch"] for r in rows_all if "batch" in (r.get("stats") or {}) and r["stats"]["batch"]["verdict"] in ("買い", "少額")]
    a = site_stats.aggregate(recs)[site_stats.TOTAL]
    label = "過去成績(中央・参考)"
    if show_roi:  # 値は回収率なので見出しにも書く(2026-10-26)。100% 未満は白(黄緑は 100% 以上だけ)
        return stat("回収率(中央・参考)", pct(a["roi"]), f"的中率 {pct(a['hit_rate'])} · 対象 {a['races']}レース(一括の予想・印の買い目の固定ルール)",
                    "" if (a["roi"] or 0) >= 1 else "plain")
    return stat(label, f"{a['races']}<span style='font-size:14px'> レース</span>", "対象レース数。回収率・的中率は<a href='results.html'>成績</a>で(確認期間の途中のため)")


def top_summary_nar(recs: list) -> str:
    """地方の過去成績(参考、phase74 9.2)。地方の判定が買い・少額のレースの総合(単勝・複勝・馬連)。中央と合計しない。"""
    import site_stats

    a = site_stats.aggregate([x for x in recs if x["verdict"] in ("買い", "少額")])[site_stats.TOTAL]
    if not a["races"]:
        return stat("回収率(地方・参考)", "—", "対象のレースはまだない(結果のそろった買い判定のレース)", "plain")
    return stat("回収率(地方・参考)", pct(a["roi"]), f"的中率 {pct(a['hit_rate'])} · 対象 {a['races']}レース(暫定の基準の判定・印の買い目の固定ルール)",
                "" if (a["roi"] or 0) >= 1 else "plain")


SOON_HELPERS = None


def soon_helpers() -> dict:
    global SOON_HELPERS
    if SOON_HELPERS is None:
        import site_signals
        SOON_HELPERS = {"signal_tag": signal_tag, "a1_signal": lambda row: a1_signal(row) + gauge_buy_tag(row), "num_frame": num_frame, "popularity": popularity, "ordered_probs": ordered_probs,
                        "minus_words": site_signals.minus_words,  # 画面に出す − の印の名前(phase276 の絞り。11/17 に「印 −○」から替えた)
                        "odds_time": odds_time, "num_chip": num_chip, "pct": pct}
    return SOON_HELPERS


STATE_FILTER = ("結果待ち", "的中", "不的中", "返還", "取消", "結果未取得", "見送り", "結果あり", "中止", "日付不明")

TOP_JS = """<script>
(function(){
var $=function(id){return document.getElementById(id)};var meta=$('top-meta');if(!meta)return;
var built=meta.dataset.built,today=built,nowIso=meta.dataset.now;
try{var d=new Date();today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo'}).format(d);
nowIso=today+'T'+new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',hour:'2-digit',minute:'2-digit',hour12:false}).format(d)}catch(err){}
var sel={value:today},kind='all',all=function(q){return Array.prototype.slice.call(document.querySelectorAll(q))};
if(today>built){var md=function(s){return s.slice(5,7)+'/'+s.slice(8,10)};sel.value=built;var st=$('stale');st.hidden=false;
st.textContent='今日('+md(today)+')の情報はまだない(サイトは '+meta.dataset.at+' の生成)。下は '+md(built)+' の予想と結果';
var tg=$('day-tag');if(tg)tg.textContent=built}
// 同じ日で 10 時より後に 90 分を越えて作り直されていなければ、自動運用が止まっている恐れ(10〜23 時は少なくとも毎時 :20 に作り直す。2026-11-03)
else{var mm=function(s){return +s.slice(11,13)*60+ +s.slice(14,16)},gap=mm(nowIso)-mm(meta.dataset.now);
if(gap>90&&mm(nowIso)>=600){var sg=$('stale');sg.hidden=false;
sg.textContent='サイトが '+gap+' 分作り直されていない(最後 '+meta.dataset.at+')。自動運用(live_launcher)が止まっていないか確かめる'}}
// 開いたときのタブ(2026-11-22、「すべて」は外した): 結果待ちのレースが残る区分を 中央 → 地方 → ばんえい の順で。発走から 60 分を過ぎた結果待ちは
// 数えない(結果の取得が止まっても中央に居座らない)。全部終わった後・古いページは 地方 → 中央 → ばんえい。どれも 0 件なら all(知らせを全部出す)
var hm0=nowIso.slice(11,16),mn0=function(t){return +t.slice(0,2)*60+ +t.slice(3,5)};
(function(d){var ks=all('.filter[data-filter]').filter(function(b){return !b.disabled&&b.dataset.filter!=='all'}).map(function(b){return b.dataset.filter});
var live=function(k){return d===today&&all('.race').some(function(c){if(c.dataset.date!==d||c.dataset.region!==k||c.dataset.state!=='結果待ち')return false;
var t=c.querySelector('.rtime').textContent;return !/^\\d\\d:\\d\\d$/.test(t)||mn0(t)>=mn0(hm0)-60})};
kind=ks.filter(live)[0]||['nar','jra','banei'].filter(function(k){return ks.indexOf(k)>=0})[0]||'all';
all('.filter[data-filter]').forEach(function(x){x.classList.toggle('active',x.dataset.filter===kind)})})(sel.value);
function pick(d){var c=all('.feature[data-date="'+d+'"]'),s=null;
if(d===today){s=c.filter(function(x){return !x.dataset.post||x.dataset.post>nowIso})[0]||null}else{s=c[0]||null}
c.concat(all('.feature[data-date]')).forEach(function(x){x.hidden=x!==s});
var n=$('pick-none');n.hidden=!!s;
if(s){s.querySelector('.eyebrow').textContent=d===today?'NEXT PICK · 次に発走するおすすめ':'PICK · この日の最初のおすすめ';return}
// 中央のおすすめが無ければ、次に発走する地方の買い判定(暫定)。それも無ければその日の結果のまとめ(2026-10-26)
var hm=nowIso.slice(11,16),nx=d===today?all('#rec-list .race[data-region="nar"]').filter(function(x){return x._dw&&x.dataset.date===d&&x.dataset.state==='結果待ち'&&x.querySelector('.rtime').textContent>hm})[0]:null;
if(nx){var q=function(s){var x=nx.querySelector(s);return x?x.innerHTML:''},t=nx.querySelector('.rtime').textContent,
mins=(+t.slice(0,2)*60+ +t.slice(3,5))-(+hm.slice(0,2)*60+ +hm.slice(3,5));
n.innerHTML='<div class="eyebrow">NEXT PICK · 次の買い判定(地方・暫定)</div><h2>'+q('.rno')+' <span class="muted" style="font-size:14px">'+t+' 発走 · '+q('.rc-name')+'</span></h2>'
+q('.signal')+' <span class="cd">あと '+mins+'分</span><div class="horse">'+q('.rc-pick')+'</div><a class="btn" href="'+nx.getAttribute('href')+'">買い目とレース詳細へ →</a>';return}
var k=stats(d,1);n.innerHTML=k.done&&!k.wait?'<div class="eyebrow">TODAY · この日の結果</div><h2>買い判定は全部終わった</h2><p class="muted">'+k.done+'レース: 的中 '+k.hit+' · 不的中 '+k.miss+'(買い目A)</p><a class="btn" href="results.html">成績のページへ →</a>'
:'<div class="eyebrow">NEXT PICK</div><p class="muted">'+(c.length?'今日のおすすめはすべて発走済み':'今日のおすすめ(発走前の予想で「買い」「少額」)はない')+'</p>'}
// w=1 はタブに関係なく 1 日分(場・R・結果状態の絞りは効く)。上のタイルと「次の買い判定」に使う(_dw は apply が付ける)
function stats(d,w){var cs=all('#rec-list .race,#done-list .race').filter(function(x){return x.dataset.date===d&&(w?x._dw:!x.hidden)}),
k={n:cs.length,wait:0,hit:0,miss:0,done:0};cs.forEach(function(x){var s=x.dataset.state;if(s==='結果待ち')k.wait++;else{k.done++;if(s==='的中')k.hit++;if(s==='不的中')k.miss++}});return k}
// 買い判定を「これから(結果待ち)」と「結果の出た物(新しい順・折りたたみ)」に分け、上に今日の集計を出す
function split(d){var cs=all('#rec-list .race,#done-list .race').sort(function(a,b){return a.querySelector('.rtime').textContent<b.querySelector('.rtime').textContent?-1:1}),
up=$('rec-list'),dl=$('done-list'),none=$('rec-none');
var hm=nowIso.slice(11,16),mm=function(t){return +t.slice(0,2)*60+ +t.slice(3,5)};
cs.forEach(function(x){if(x.dataset.state==='結果待ち'||x.dataset.date!==d)up.insertBefore(x,none);
var t=x.querySelector('.rtime').textContent,o=x.querySelector('.cd2');if(o)o.remove();
if(x.dataset.state==='結果待ち'&&d===today&&/^\\d\\d:\\d\\d$/.test(t)&&t>hm)x.querySelector('.rc-meta').insertAdjacentHTML('afterbegin','<span class="st st-wait cd2">発走まで '+(mm(t)-mm(hm))+'分</span>')});
cs.reverse().forEach(function(x){if(x.dataset.state!=='結果待ち'&&x.dataset.date===d)dl.appendChild(x)});
var k=stats(d),kw=stats(d,1),sk=all('#more .race').filter(function(x){return x._dw}).length;
$('up-h').textContent='これからの買い判定 '+k.wait+'レース';$('up-h').hidden=!k.wait&&k.done>0;
$('done-sum').textContent='結果の出た買い判定 '+k.done+'レース(的中 '+k.hit+' · 不的中 '+k.miss+')';$('done').hidden=!k.done;$('done').open=!k.wait;
var tile=function(l,v,s,c){return '<div class="stat"><label>'+l+'</label><strong'+(c?' class="'+c+'"':'')+'>'+v+'</strong><small>'+s+'</small></div>'};
(function(k){$('today-stats').innerHTML=tile('買い判定',k.n,'見送り '+sk+'レース','plain')+tile('的中(買い目A)',k.hit,k.hit+k.miss?'的中率 '+Math.round(100*k.hit/(k.hit+k.miss))+'%':'まだ結果なし','')
+tile('不的中',k.miss,'返還・取消などは数えない','plain')+tile('結果待ち',k.wait,k.wait?'これから走るレースを含む':'全部終了','plain');
$('today-stats').hidden=!k.n&&!sk})(kw)}  // その日のレースが 1 つも無ければ 0 のタイルを出さない(2026-11-03 の点検)
var trk='';
function apply(){var d=sel.value,kk=function(x){return kind==='all'||kind===x.region};
if(trk&&!all('.race').some(function(c){return c.dataset.date===d&&c.dataset.track===trk&&kk(c.dataset)})){trk='';
all('.chips .filter').forEach(function(x){x.classList.toggle('active',!x.dataset.track)})}
var tr=trk,r=$('f-r').value,st=$('f-state').value,any=false;
var wide=function(x){return x.date===d&&(!tr||x.track===tr)&&(!r||x.r===r)&&(!st||x.state===st)},fit=function(x){return wide(x)&&kk(x)};
all('.race').forEach(function(c){c._dw=wide(c.dataset);var ok=c._dw&&kk(c.dataset);c.hidden=!ok;any=any||ok});
all('.alert').forEach(function(a){a.hidden=!fit(a.dataset)});
var shown=function(q){return all(q).filter(function(c){return !c.hidden}).length};
split(d);$('rec-none').hidden=shown('#rec-list .race,#done-list .race')>0;$('alert-none').hidden=shown('#alert-list .alert')>0;
var mn=shown('#more .race');$('more-n').textContent=mn+'レース';$('more').hidden=mn===0;
if($('banei-sec'))$('banei-sec').hidden=shown('#banei-sec .race')===0;
// タブの区分のレースが 1 つも入らない欄は見出しごと隠す(中央・ばんえいの「買い判定 0レース」、地方・ばんえいの「危険な人気馬(中央)」)
var inRec=kind==='all'||all('#rec-list .race,#done-list .race,#more .race').some(function(c){return c.dataset.date===d&&kk(c.dataset)});
$('rec-list').hidden=!inRec;if(!inRec){$('up-h').hidden=true;$('done').hidden=true}
var al=$('alert-list'),ah=al.previousElementSibling,noA=kind!=='all'&&kind!=='jra';al.hidden=noA;if(ah)ah.hidden=noA;
var nk=all('.race').filter(function(c){return c.dataset.date===d&&kk(c.dataset)}).length;
all('.chips .filter').forEach(function(b){b.hidden=!!b.dataset.track&&!all('.race').some(function(c){return c.dataset.date===d&&c.dataset.track===b.dataset.track&&kk(c.dataset)});
var n=b.querySelector('.cnt');if(!b.dataset.track&&n)n.textContent=nk});
var total=all('.race').some(function(c){return c.dataset.date===d}),msg=false;
all('.empty[data-date]').forEach(function(p){var s=p.dataset.sec;
p.hidden=!(p.dataset.date===d&&(s==='all'||s===kind||kind==='all'||!!p.dataset.warn));msg=msg||p.dataset.date===d});
$('nofit').hidden=any||!total;$('nodata').hidden=total||msg;
pick(d)}
all('.filter[data-filter]').forEach(function(b){b.addEventListener('click',function(){kind=b.dataset.filter;
all('.filter[data-filter]').forEach(function(x){x.classList.toggle('active',x===b)});apply()})});
all('.chips .filter').forEach(function(b){b.addEventListener('click',function(){trk=b.dataset.track;
all('.chips .filter').forEach(function(x){x.classList.toggle('active',x===b)});apply()})});
['f-r','f-state'].forEach(function(id){$(id).addEventListener('change',apply)});
apply()})();
</script>"""


def _sort_key(r) -> tuple:
    """発走時刻順(時刻のあるレース → 無いレースを場・R 順)。"""
    return (0 if r.get("post_time") else 1, r.get("post_time") or "", r["tcode"], r["r"])


def _adj(p) -> dict | None:
    return json.loads(p["jockey_adj_json"]) if p is not None and "jockey_adj_json" in p.keys() and p["jockey_adj_json"] else None


def upset_tag(top3) -> str:
    """荒れ・大荒れのタグ(Issue #20)。◎の3着内率を表示と同じ小数1桁の % に丸めて、30.0% 以下は大荒れ、40.0% 以下は荒れ。
    不明は出さない。◎の3着内率の目安で、レースが荒れる確率ではない(判定・買い目・集計には使わない)。"""
    if top3 is None:
        return ""
    try:
        v = round(float(top3) * 100, 1)
    except (TypeError, ValueError):
        return ""
    if v != v:  # NaN
        return ""
    title = "◎の3着内率が{}以下(目安。レースが荒れる確率ではない)"
    if v <= 30.0:
        return f"<span class='tag upset big' title='{title.format('30%')}'>大荒れ</span>"
    if v <= 40.0:
        return f"<span class='tag upset' title='{title.format('40%')}'>荒れ</span>"
    return ""


def race_card(c: dict, hide: str) -> str:
    """一覧のレースのカード(phase74 3章 2。表をやめて縦に積む)。1行目 場・R・発走と判定、2行目 レース名、3行目 ◎と荒れのタグ、
    結果の行(確定後、◎の着順を先に)、4行目 距離・頭数・状態。買い目の点数は出さない(Issue #18)。
    c の値は呼ぶ側で作る(HTML の部品は呼ぶ側でエスケープ済み)。"""
    region = {"jra": "<span class='tag'>中央</span>", "banei": "<span class='tag banei'>ばんえい</span>"}.get(c["region"], "<span class='tag nar'>地方</span>")
    pick = c["pick_html"] if c.get("pick_html") else (f"<b class='mark'>◎</b>{num_chip(c['top_num'], c.get('top_frame'))} <span>{e(c['top_name'] or '')}</span>"
            f"<span class='note'>{upset_tag(c.get('top3'))} 3着内率 {pct(c['top3'])}</span>") if c.get("top_num") or c.get("top_name") else "<span class='note'>予想なし</span>"
    meta = [e(x) for x in (c.get("course"), f"{c['heads']}頭" if c.get("heads") else None) if x]
    meta += [x for x in c.get("marks", []) if x]
    res_html = f"<div class='rc-res'>{c['result']}</div>" if c.get("result") else ""
    return (f"<a class='race' href='{e(c['href'])}' data-date='{e(c['date'])}' data-region='{c['region']}' data-track='{e(c['track'])}' "
            f"data-r='{c['r']}' data-rec='{1 if c.get('rec') else 0}' data-state='{e(c['state_key'])}'{hide}>"
            f"<div class='rc-top'><span class='rno'>{e(c['track'])} {c['r']}R</span><span class='rtime'>{e(c.get('post_time') or '—')}</span>{region}</div>"
            f"{c['signal']}<b class='rc-name'>{e(c['name'] or '')}</b><div class='rc-pick'>{pick}</div>"
            f"{res_html}"
            f"<div class='rc-meta'>{' · '.join(meta[:2])}{' ' if meta[2:] else ''}{' '.join(meta[2:])}</div></a>")


def card_state_tag(st: dict, result: str, with_note: bool = False) -> str:
    """一覧のカードの状態の札。結果の行が出ていて状態が「結果あり」だけのときは出さない
    (「◎1着」「結果あり」が結果の行と同じ内容で 2 回出ていた。2026-11-21 ユーザー「消す」)。的中・見送り・取消などは残す。"""
    if result and st.get("key") == "結果あり":
        return ""
    return state_tag(st, with_note=with_note)


CARD_MIN_RACES = 3  # 一覧のカードの「強」の札は、前のレースがこの数以上のときだけ(phase263 v1.2。1〜2 レースからの強は出さない)


def _enough(n) -> bool:
    return isinstance(n, (int, float)) and n >= CARD_MIN_RACES


def bias_strong_tag(b: dict | None) -> str:
    """一覧のカードの札(phase263): 当日の内外の偏りが「強」のレースの「内有利 強 nR から」「外有利 強 nR から」。
    直前の画面・レース詳細と同じ札(site_soon.bias_badge)。b = {"side": "内" / "外", "n": 前のレースの数}。
    強のレースでなければ(b が無ければ)空。site_soon を読めなければ出さない(参考の表示)。"""
    if not b or b.get("side") not in ("内", "外") or not _enough(b.get("n")):
        return ""
    try:
        import site_soon
        return site_soon.bias_badge(b["side"], True, b.get("n"))
    except Exception:  # noqa: BLE001 - 参考の表示。作れなければ出さない
        return ""


_PACE_X = (5, 13, 21)  # 札の図の 3 頭の丸(右へ走る。左 = 後ろ、右 = 前)


def lean_strong_tag(ln: dict | None) -> str:
    """一覧のカードの札(phase263 v1.1): そのレースの前までの前残り・差し(site_corner の row["lean"]。レース詳細の図の上の行と
    同じ値)が「強め」のレースだけ、「前有利 強 nR から」「差し有利 強 nR から」。図は右へ走る 3 頭の丸で、前有利は先頭、
    差し有利は最後方を塗る。強めでなければ(弱め・はっきりしない・前のレースが無い)空。"""
    if not ln or ln.get("level") != "強め" or ln.get("side") not in ("前残り", "差し寄り") or not _enough(ln.get("n")):
        return ""
    front = ln["side"] == "前残り"
    lit = _PACE_X[-1] if front else _PACE_X[0]
    dots = "".join(f"<circle cx='{x}' cy='8' r='3.3' fill='currentColor' opacity='{1 if x == lit else 0.22}'/>" for x in _PACE_X)
    svg = (f"<svg viewBox='0 0 30 16' width='26' height='14' aria-hidden='true'>{dots}"
           "<path d='M25.5 4.5 29.5 8 25.5 11.5z' fill='currentColor' opacity='.55'/></svg>")
    n = ln.get("n")
    return (f"<span class='bb {'front' if front else 'back'} strong'>{svg}{'前' if front else '差し'}有利<b>強</b>"
            + (f"<small>{int(n)}R から</small>" if n else "") + "</span>")


def race_row(r, hide: str, extra: list | None = None) -> str:
    """中央のレースのカード。注目は ◎(3着内率が最大)。危険な人気馬・騎手補正はタグで(参考)。
    phase266: 替えの後は ◎ を予想2 から、判定の札は出さず、目安(レースの堅さ)の札を足す。騎手補正は予想1 の記録のまま。"""
    a1 = r["a1"]
    new = bool(r.get("main_v2"))
    mp = main_pred(r) if new else a1
    p = mp[0] if mp else None
    probs = json.loads(p["probs_json"]) if p else {}
    m, res = r["meta"], r["res"]
    order = ordered_probs(probs)
    num = frame = name = top3 = None
    if order:
        k, v = order[0]
        (num, frame), name, top3 = num_frame(m, res, k, v["name"]), v["name"], v.get("top3")
    danger = r.get("danger") or {}
    adj = _adj(a1[0] if a1 else None) if new else _adj(p)
    result = result_line(r, k if order else None, name)
    marks = [card_state_tag(r["state"], result), src_mark(mp)]  # ◎の着順は結果の行に出す(2026-10-18)
    if danger:
        marks.append("<span class='tag warn'>⚠ 危険な人気馬(参考) "
                     + "、".join(e(str(horse_num(m, res, k, probs[k]["name"]) or "?")) + " " + e(probs[k]["name"]) for k in danger if k in probs)
                     + "</span>")
    if adj and adj.get("applied"):
        marks.append("<span class='tag blue'>騎手補正(参考) "
                     + "、".join(e(str(horse_num(m, res, x["horse"], x["name"] or "") or "?")) + " " + e(x["name"] or x["horse"])
                                for x in adj["applied"]) + "</span>")
    marks.append(bias_strong_tag(r.get("bias_strong")))  # 当日の内外の偏りが「強」のレースだけ(phase263、表示だけ。空は race_card が落とす)
    marks.append(lean_strong_tag(r.get("lean")))  # 前残り・差しが「強め」のレースだけ、内外の札の横に(phase263 v1.1)
    if new:
        marks += gauge_card_tags(r)  # 目安 1 の当たった行(言葉だけ、phase266)
        marks.append(gauge_buy_tag(r))  # 「目安の買い 複勝 5・7」(phase279。空は race_card が落とす)
    rec = is_recommended(r)
    return race_card({"href": f"race_{r['rid']}.html", "date": r["date"], "region": "jra", "track": r["track"], "r": r["r"], "rec": rec,
                      "state_key": r["state"]["key"], "post_time": r["post_time"][11:16] if r.get("post_time") else None,
                      "name": m["name"], "course": m["course"], "heads": m["head_count"], "signal": a1_signal(r) if new else signal_tag(p),
                      "top_num": num, "top_frame": frame, "top_name": name, "top3": top3,
                      "marks": marks + (extra or []), "result": result}, hide)


def hon_finish_text(finish, scratched: bool | None, found: bool) -> str:
    """◎の着順の文言(Issue #18)。推測で補わない: 結果の行に馬がいなければ「着順を確認できない」。
    着順なしは、取消・除外(単勝オッズなし)と競走中止など(オッズあり)を分け、見分けられなければ「着順なし」。"""
    if not found:
        return "着順を確認できない"
    if finish:
        return f"{finish}着"
    if scratched is True:
        return "取消・除外"
    if scratched is False:
        return "競走中止など"
    return "着順なし"


def result_parts(hon_html: str, top: list[tuple]) -> str:
    """結果の行の中身: ◎の着順(目立たせる)と 1〜3 着の馬番。top は (着順, 馬番, 枠) の並び。"""
    parts = [f"<span class='pl hon'><span class='lbl'>◎</span>{hon_html}</span>"] if hon_html else []
    ties = {f for f in (x[0] for x in top) if sum(1 for y in top if y[0] == f) > 1}  # 同着は「2着(同着)」(2026-10-26)
    parts += [f"<span class='pl'>{fin_badge(f).replace('着<', '着(同着)<') if f in ties else fin_badge(f)}{num_chip(n, fr)}</span>"
              for f, n, fr in top]
    return f"<span class='lbl'>結果</span>{''.join(parts)}" if parts else ""


def result_line(r, hon_key, hon_name) -> str:
    """一覧のカードの結果の行(2026-10-18、Issue #18): ◎の着順と、1〜3 着の馬番。結果が確定していなければ空(状態のタグが結果待ちなどを示す)。"""
    res = r["res"]
    if not res["done"]:
        return ""
    hon = ""
    if hon_name:
        v = finish_of(res, hon_key, hon_name)
        txt = hon_finish_text(v["finish"] if v else None, v.get("scratched") if v else None, v is not None)
        hon = f"<span class='fin{' f3' if v and v['finish'] in (1, 2, 3) else ''}'>{e(txt)}</span>"
    top = sorted((v for v in res["by_num"].values() if v.get("finish") in (1, 2, 3)), key=lambda v: (v["finish"], v.get("num") or 99))
    return result_parts(hon, [(v["finish"], v.get("num"), v.get("frame")) for v in top])


def alert_item(r, hide: str) -> str:
    """ホームの「危険な人気馬・騎手補正」の欄の1行(phase74 3章 1)。中央の、該当の馬がいるレースだけ。無ければ空。"""
    p = r["a1"][0] if r["a1"] else None
    probs = json.loads(p["probs_json"]) if p else {}
    m, res = r["meta"], r["res"]
    danger = r.get("danger") or {}
    adj = _adj(p)
    tags = []
    if danger:
        tags += [f"<span class='tag warn'>⚠ 危険な人気馬</span>{num_chip(*num_frame(m, res, k, probs[k]['name']))} {e(probs[k]['name'])}"
                 for k in danger if k in probs]
    if adj and adj.get("applied"):
        tags += [f"<span class='tag blue'>騎手補正</span>{num_chip(*num_frame(m, res, x['horse'], x['name'] or ''))} {e(x['name'] or x['horse'])}"
                 for x in adj["applied"]]  # 馬番の箱を付ける(2026-10-18)
    if not tags:
        return ""
    t = r["post_time"][11:16] if r.get("post_time") else "—"
    return (f"<a class='alert' href='race_{r['rid']}.html' data-date='{e(r['date'])}' data-region='jra' data-track='{e(r['track'])}' "
            f"data-r='{r['r']}' data-state='{e(r['state']['key'])}'{hide}><b>{e(r['track'])} {r['r']}R</b>"
            f"<span class='note'>{e(t)}</span>{' '.join(tags)}</a>")


def nar_row(c: dict, hide: str) -> str:
    """地方のレースのカード。判定・信頼度は地方の暫定の基準(phase68。札の文字に「地方」は付けない、11/21)。"""
    # 予想の状態は、普段どおり(予想あり)でないときだけ出す(phase74。発走後に作成・履歴の欠け・失敗など)
    status = f"<span class='warn'>{e(c['status_label'])}</span>" if c["status_warn"] else ""
    # 結果の行があるときは、状態のタグの注記(◎の着順)を重ねて出さない(中央と同じ。Issue #18)
    return race_card({**c, "region": "nar", "state_key": c["state"]["key"], "heads": c.get("heads"),
                      "signal": c.get("signal") or "<span class='signal skip'>判定なし</span>",
                      "marks": [card_state_tag(c["state"], c.get("result") or "", with_note=not c.get("result")), status] + c.get("extra", [])}, hide)


def feature_card(r, hide: str) -> str:
    """モックの TODAY'S PICK の場所に、おすすめのレースの ◎ を出す(新しく1頭を選ぶことはしない。ユーザーの決定)。
    どのおすすめを出すかはページ内のスクリプトが決める(今日は次に発走するもの、ほかの日は最初のもの)。"""
    p = r["a1"][0]
    probs = json.loads(p["probs_json"])
    m, res = r["meta"], r["res"]
    k, v = ordered_probs(probs)[0]
    hm = m["horses"].get(v["name"], {})
    adj = _adj(p)
    adj_keys = {x["horse"] for x in adj["applied"]} if adj else set()
    post = r["post_time"][:16] if r.get("post_time") else ""
    sub = " · ".join(x for x in (m["course"], f"{m['head_count']}頭" if m["head_count"] else None,
                                 f"{post[11:16]} 発走" if post else "発走時刻は確認できない") if x)
    danger = r.get("danger") or {}
    dtxt = ("危険な人気馬(参考): " + "、".join(f"{horse_num(m, res, x, probs[x]['name']) or '?'} {probs[x]['name']}" for x in danger if x in probs)
            if danger else f"危険な人気馬: 判定できない({r['danger_reason']})" if r.get("danger_reason") else "危険な人気馬: 該当なし")
    jtxt = ("騎手補正(参考): " + "、".join(x["name"] or x["horse"] for x in adj["applied"]) if adj and adj.get("applied")
            else "騎手補正: 該当なし")
    n = len(bet_lines(p, probs, m, res))
    marks = ([("騎手補正(参考)", "adj")] if k in adj_keys else []) + ([("⚠ 危険な人気馬(参考)", "danger")] if k in danger else [])
    badge = "".join(f" <span class='signal {c}'>{t}</span>" for t, c in marks)
    return (f"<section class='feature' data-date='{e(r['date'])}' data-post='{e(post)}'{hide}>"
            f"<div class='ph' style='padding:0;border:0'><div class='eyebrow'>NEXT PICK · 次に発走するおすすめ</div>"
            f"{signal_tag(p)}</div><h2>{e(r['track'])} {r['r']}R<br>{e(m['name'] or '')}</h2><div class='muted'>{e(sub)}</div>"
            f"<div class='horse'>{num_box(hm.get('frame'), horse_num(m, res, k, v['name']))}<div><b>◎ {e(v['name'])}</b>"
            f"<small>{e(_who(hm))}</small>{badge}</div><div class='rate'>{pct(v.get('win'))}<small>推定勝率</small></div></div>"
            f"<p class='note'>{e(dtxt)} / {e(jtxt)}</p>"
            + (f"<p class='note'>本線の買い目(買い目A) {n}点・購入想定額 {n * 100:,}円</p>" if n else "")
            + f"<a class='btn' href='race_{r['rid']}.html'>予想根拠・全頭評価を見る →</a></section>")


def recent_review(by_date: dict) -> str:
    """直近の振り返り(UI 仕様 3.3): 結果のある最後の開催日の、結果状態ごとのレース数。"""
    ds = sorted((d for d, rs in by_date.items() if d != "日付不明" and any(r["res"]["done"] for r in rs)), reverse=True)
    if not ds:
        return "<section class='panel callout'><h3>直近の振り返り(中央)</h3><p>結果のある開催日はまだない</p></section>"
    d = ds[0]
    rs = by_date[d]
    if any(r.get("main_v2") for r in rs):  # phase266: 替えの後は的中・不的中が無いので、画面の印(予想2)の ◎ が 3着内だったレースを数える
        done = [r for r in rs if r["res"]["done"]]
        top3 = 0
        for r in done:
            mp = main_pred(r)
            probs = json.loads(mp[0]["probs_json"]) if mp and mp[0]["probs_json"] else {}
            if probs:
                k, v = ordered_probs(probs)[0]
                f = finish_of(r["res"], k, v["name"])
                top3 += bool(f and f.get("finish") in (1, 2, 3))
        return (f"<section class='panel callout'><h3>直近の振り返り(中央)</h3><p><a href='day_{d.replace('-', '')}.html'>{e(d)}</a> の "
                f"{len(rs)}レース: 結果のある {len(done)}レースのうち ◎ が 3着内 {top3}</p>"
                "<p>◎ は画面の印(予想2)。予想1 の買い目A の的中は成績のページで数えている</p></section>")
    cnt: dict[str, int] = {}
    for r in rs:
        cnt[r["state"]["key"]] = cnt.get(r["state"]["key"], 0) + 1
    parts = "・".join(f"{k} {cnt[k]}" for k in STATE_FILTER if cnt.get(k))
    return (f"<section class='panel callout'><h3>直近の振り返り(中央)</h3><p><a href='day_{d.replace('-', '')}.html'>{e(d)}</a> の "
            f"{len(rs)}レース: {e(parts)}</p><p>的中・不的中は本線の買い目(買い目A)。表示している予想(発走前、なければ一括)で数える</p></section>")


def prev_day_links(by_date: dict, nar_cards: list, day: str) -> str:
    """day より前で予想がある最後の開催日(中央・地方それぞれ)へのリンク。ホームが空のときに出す(phase106 2)。"""
    jra = sorted(d for d in by_date if d != "日付不明" and d < day)
    nar = sorted({c["date"] for c in nar_cards if c["date"] < day})
    links = []
    if jra:
        links.append(f"<a href='day_{jra[-1].replace('-', '')}.html'>中央 {e(jra[-1])} の予想と結果 →</a>")
    if nar:
        links.append(f"<a href='nar_day_{nar[-1].replace('-', '')}.html'>地方 {e(nar[-1])} の予想と結果 →</a>")
    return "".join(f"<br>{x}" for x in links)


def next_day_links(by_date: dict, nar_cards: list, today: str) -> str:
    """中央・地方それぞれの、今日より後で予想がある最初の開催日へのリンク(前日の夜に翌日の予想を見るため。Issue #17)。無ければ空。"""
    jra = sorted(d for d in by_date if d != "日付不明" and d > today)
    nar = sorted({c["date"] for c in nar_cards if c["date"] > today})
    links = []
    if jra:
        links.append(f"<a href='day_{jra[0].replace('-', '')}.html'><span class='tag'>中央</span> {e(jra[0])} の予想 →</a>")
    if nar:
        links.append(f"<a href='nar_day_{nar[0].replace('-', '')}.html'><span class='tag nar'>地方</span> {e(nar[0])} の予想 →</a>")
    if not links:
        return ""
    return "<section class='panel callout'><h3>次の開催日</h3>" + "".join(f"<p>{x}</p>" for x in links) + "</section>"
