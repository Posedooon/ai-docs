"""自分の馬券(phase126): レースページのフォームのカードと「自分の馬券」のページ。build_site・site_nar から呼ぶ。

フォームは JS(BET_JS)がカードの data-bet(レース・出走馬・文脈の JSON)から組み立て、/api/bets に合言葉つきで送る。
サーバーの口は scripts/site_server.py、部品は keiba_ai.user_bets、精算は scripts/bets_settle.py。
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from keiba_ai import user_bets

ROOT = Path(__file__).resolve().parents[1]
BETS = ROOT / "data" / "bets" / "bets.jsonl"
SETTLED = BETS.parent / "settled.json"
WAKU = {1: ("#ffffff", "#222"), 2: ("#222222", "#fff"), 3: ("#e60012", "#fff"), 4: ("#0068b7", "#fff"),
        5: ("#f5d000", "#222"), 6: ("#009944", "#fff"), 7: ("#f39800", "#222"), 8: ("#e5609a", "#fff")}


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


CACHE: tuple[list[dict], dict] | None = None  # build の最初に load_all() で入れる(レースごとに読み直さない)


def load_all() -> tuple[list[dict], dict]:
    """記録と精算(無ければ空)。サイトの作り直しのたびに読む。"""
    try:
        settled = json.loads(SETTLED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settled = {}
    return user_bets.load(BETS), settled


def card_for(ctx: dict, horses: list[dict], open_form: bool) -> str:
    """CACHE(無ければ読む)を使ってカードを作る。"""
    global CACHE
    if CACHE is None:
        CACHE = load_all()
    recs, settled = CACHE
    return bet_card(ctx, horses, recs, settled, open_form)


CSS = """
.bet-grid{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}.bet-h{min-width:44px;height:40px;border-radius:8px;border:1px solid #ffffff22;background:#1b2731;color:var(--txt);font:inherit;font-weight:900;cursor:pointer;display:grid;place-items:center;padding:0 6px}
.bet-h.sel{outline:3px solid var(--lime);outline-offset:-3px}.bet-h.axis{outline:3px solid var(--blue);outline-offset:-3px}.bet-h.off{opacity:.35;pointer-events:none}
.bet-h small{display:block;font-size:9px;font-weight:600;line-height:1}.bet-h .w{display:inline-grid;place-items:center;width:22px;height:18px;border-radius:4px;font-size:11px;border:1px solid #ffffff66}
.bet-row{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:6px 0;font-size:12px}.bet-row select,.bet-row input,.bet-form textarea{font:inherit;font-size:13px;background:#0f161d;color:var(--txt);border:1px solid #ffffff22;border-radius:8px;padding:7px 9px}
.bet-form textarea{width:100%;min-height:64px;box-sizing:border-box}.bet-tags label{margin-right:10px;font-size:12px;white-space:nowrap}.bet-sum{font-weight:900;color:var(--lime)}
.bet-msg{font-size:12px;margin:6px 0}.bet-msg.err{color:var(--red)}.bet-list table{width:100%}.bet-list td,.bet-list th{font-size:12px;padding:5px 6px;vertical-align:top}
.bet-list .void{border:1px solid #ffffff22;background:transparent;color:var(--muted);border-radius:6px;font:inherit;font-size:11px;padding:3px 7px;cursor:pointer}.bet-note{white-space:pre-wrap;color:var(--muted);font-size:11px}
.bet-btn{display:inline-block;margin-top:8px;padding:10px 18px;border:0;border-radius:9px;background:var(--lime);color:#17210c;font:inherit;font-weight:900;cursor:pointer}.bet-btn[disabled]{opacity:.5}
"""

BET_JS = r"""<script>
(function(){
var API='/api/bets',KEY='bet_token';
function tok(ask){var t=null;try{t=localStorage.getItem(KEY)}catch(e){}if(!t&&ask){t=prompt('合言葉(config/site_token.txt の値)');if(t){t=t.trim();try{localStorage.setItem(KEY,t)}catch(e){}}}return t}
function forget(){try{localStorage.removeItem(KEY)}catch(e){}}
function call(method,body,q){var t=tok(true);if(!t)return Promise.reject(new Error('合言葉が無い'));
 return fetch(API+(q||''),{method:method,headers:{'X-Bet-Token':t,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})
 .then(function(r){return r.json().then(function(j){if(r.status===403||r.status===429){forget()}if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j})})}
var N={'単勝':1,'複勝':1,'枠連':2,'馬連':2,'ワイド':2,'馬単':2,'3連複':3,'3連単':3},ORD={'馬単':1,'3連単':1};
function comb(n,k){var r=1;for(var i=0;i<k;i++)r=r*(n-i)/(i+1);return Math.round(r)}function perm(n,k){var r=1;for(var i=0;i<k;i++)r*=n-i;return r}
function points(bt,m,sel,ax){var n=N[bt]||1;if(m==='通常')return sel.length===n?1:0;if(m==='ボックス')return sel.length<n?0:(ORD[bt]?perm(sel.length,n):comb(sel.length,n));
 var k=n-ax.length;if(ax.length<1||ax.length>n-1||sel.length<k)return 0;return ORD[bt]?perm(sel.length,k):comb(sel.length,k)}
function h(tag,attrs,kids){var el=document.createElement(tag);for(var k in attrs||{}){if(k==='text')el.textContent=attrs[k];else if(k==='html')el.innerHTML=attrs[k];else el.setAttribute(k,attrs[k])}(kids||[]).forEach(function(c){el.appendChild(c)});return el}
function fmt(n){return (n||0).toLocaleString('ja-JP')}
function combo(b){var sep=ORD[b.bet_type]?' → ':' - ';if(b.method==='通常')return b.nums.join(sep);if(b.method==='ボックス')return 'BOX '+b.nums.join(',');return '軸 '+b.axis.join(',')+' → '+b.nums.join(',')}
function render(root,data){
 var d=data,sel=[],ax=[],mode='sel',msg=h('div',{class:'bet-msg'});
 var bt=h('select',{},Object.keys(N).map(function(t){return h('option',{value:t,text:t})}));
 var mt=h('select',{},['通常','ボックス','流し'].map(function(t){return h('option',{value:t,text:t})}));
 var unit=h('input',{type:'number',min:'100',step:'100',value:'100',style:'width:90px'});
 var sum=h('span',{class:'bet-sum'}),modeBtn=h('button',{type:'button',class:'bet-h',text:'軸を選ぶ',style:'display:none;min-width:80px'});
 var grid=h('div',{class:'bet-grid'});
 function isFrame(){return bt.value==='枠連'}
 function items(){if(isFrame()){var fs={};d.horses.forEach(function(x){if(x.frame&&!x.scratched)fs[x.frame]=1});return Object.keys(fs).map(function(f){return {num:+f,frame:+f,name:'',scratched:false}})}return d.horses}
 function drawGrid(){grid.innerHTML='';items().forEach(function(x){var c=d.waku[x.frame]||['#293642','#d8e1e6'];
  var b=h('button',{type:'button',class:'bet-h'+(x.scratched?' off':'')+(sel.indexOf(x.num)>=0?' sel':'')+(ax.indexOf(x.num)>=0?' axis':'')},
   [h('span',{class:'w',text:String(x.num),style:'background:'+c[0]+';color:'+c[1]}),h('small',{text:(isFrame()?x.frame+'枠':(x.name||'').slice(0,6))})]);
  var o=ORD[bt.value]&&mt.value==='通常'?sel.indexOf(x.num):-1;if(o>=0)b.title=(o+1)+'番目';
  b.addEventListener('click',function(){var n=x.num;if(mt.value==='流し'&&mode==='axis'){ax=ax.indexOf(n)>=0?ax.filter(function(v){return v!==n}):ax.concat([n]);sel=sel.filter(function(v){return v!==n})}
   else{sel=sel.indexOf(n)>=0?sel.filter(function(v){return v!==n}):sel.concat([n]);ax=ax.filter(function(v){return v!==n})}
   if(mt.value==='通常'&&sel.length>N[bt.value])sel=sel.slice(-N[bt.value]);drawGrid();upd()});grid.appendChild(b)})}
 function upd(){var p=points(bt.value,mt.value,sel,ax),u=parseInt(unit.value||'0',10);sum.textContent=p?(p+'点 × '+fmt(u)+'円 = '+fmt(p*u)+'円'):'組を選んでください';
  modeBtn.style.display=mt.value==='流し'?'':'none';modeBtn.textContent=mode==='axis'?'軸を選んでいる(押すと相手へ)':'相手を選んでいる(押すと軸へ)';if(mt.value!=='流し'){ax=[];mode='sel'}
  btnGo.disabled=!p}
 var tags=h('div',{class:'bet-tags'},d.tags.map(function(t){var cb=h('input',{type:'checkbox',value:t});return h('label',{},[cb,document.createTextNode(' '+t)])}));
 var note=h('textarea',{placeholder:'自分の考察(なぜこの買い目か)'});
 var btnGo=h('button',{type:'button',class:'bet-btn',text:'この買い目を記録する'});
 var form=h('div',{class:'bet-form'},[h('div',{class:'bet-row'},[h('span',{text:'券種'}),bt,h('span',{text:'方式'}),mt,modeBtn]),grid,
  h('div',{class:'bet-row'},[h('span',{text:'1点'}),unit,h('span',{text:'円'}),sum]),tags,note,btnGo,msg]);
 bt.addEventListener('change',function(){sel=[];ax=[];drawGrid();upd()});mt.addEventListener('change',function(){sel=[];ax=[];mode='sel';drawGrid();upd()});
 unit.addEventListener('input',upd);modeBtn.addEventListener('click',function(){mode=mode==='axis'?'sel':'axis';upd()});
 var list=root.querySelector('.bet-list');
 function drawList(bets){if(!list)return;if(!bets.length){list.innerHTML='<p class="note">このレースの記録はまだ無い</p>';return}
  var t=h('table',{},[h('tr',{},['券種','買い目','点数','金額','理由','結果',''].map(function(x){return h('th',{text:x})}))]);
  bets.forEach(function(b){var r=b.result,res='未確定';if(r&&r.settled)res=r.hit?('的中 '+fmt(r.payout_yen)+'円('+(r.profit>=0?'+':'')+fmt(r.profit)+')'):('不的中 −'+fmt(r.cost));
   var tr=h('tr',{},[h('td',{text:b.bet_type+' '+b.method}),h('td',{text:combo(b)}),h('td',{text:b.points+'点'}),h('td',{text:fmt(b.total_yen)+'円'}),
    h('td',{},[document.createTextNode((b.tags||[]).join('・')),h('div',{class:'bet-note',text:b.note||''})]),h('td',{text:res}),h('td',{})]);
   if(!(r&&r.settled)){var v=h('button',{type:'button',class:'void',text:'取り消し'});v.addEventListener('click',function(){if(!confirm('この記録を取り消す?'))return;call('POST',{void_of:b.id}).then(refresh).catch(function(x){msg.className='bet-msg err';msg.textContent=x.message})});tr.lastChild.appendChild(v)}
   t.appendChild(tr)});list.innerHTML='';list.appendChild(t)}
 function refresh(){return call('GET',null,'?rid='+d.rid).then(function(j){drawList(j.bets)}).catch(function(x){msg.className='bet-msg err';msg.textContent=x.message})}
 btnGo.addEventListener('click',function(){var body={rid:d.rid,kind:d.kind,date:d.date,track:d.track,r:d.r,post_time:d.post_time,bet_type:bt.value,method:mt.value,
   nums:sel.slice(),axis:ax.slice(),unit_yen:parseInt(unit.value||'0',10),tags:[].map.call(tags.querySelectorAll('input:checked'),function(c){return c.value}),note:note.value,context:d.context};
  btnGo.disabled=true;msg.className='bet-msg';msg.textContent='送信中…';
  call('POST',body).then(function(){msg.textContent='記録した';sel=[];ax=[];note.value='';drawGrid();upd();return refresh()}).catch(function(x){msg.className='bet-msg err';msg.textContent=x.message;btnGo.disabled=false})});
 if(d.open){root.querySelector('.bet-formslot').appendChild(form);drawGrid();upd()}
 var rb=root.querySelector('.bet-refresh');if(rb)rb.addEventListener('click',refresh);
}
document.querySelectorAll('[data-bet]').forEach(function(root){try{render(root,JSON.parse(root.getAttribute('data-bet')))}catch(e){}});
})();
</script>"""


def _result_text(r: dict | None) -> str:
    if not r or not r.get("settled"):
        return "<span class='tag miss'>未確定</span>"
    if r.get("hit"):
        return f"<span class='tag hit'>的中 {r['payout_yen']:,}円({r['profit']:+,})</span>"
    return f"<span class='tag miss'>不的中 −{r['cost']:,}</span>"


def _combo_text(b: dict) -> str:
    sep = " → " if b["bet_type"] in user_bets.ORDERED else " - "
    if b["method"] == "通常":
        return sep.join(str(x) for x in b["nums"])
    if b["method"] == "ボックス":
        return "BOX " + ",".join(str(x) for x in b["nums"])
    return "軸 " + ",".join(str(x) for x in b.get("axis") or []) + " → " + ",".join(str(x) for x in b["nums"])


def list_html(recs: list[dict], settled: dict, with_race: bool = False) -> str:
    """記録の表(静的。JS が同じ形で描き直す)。"""
    if not recs:
        return "<p class='note'>記録はまだ無い</p>"
    head = ("<th>レース</th>" if with_race else "") + "<th>券種</th><th>買い目</th><th>点数</th><th>金額</th><th>理由</th><th>結果</th>"
    trs = []
    for b in recs:
        race = (f"<td><a href='{'nar_race_' if b.get('kind') == 'nar' else 'race_'}{e(b['rid'])}.html'>{e(b.get('date'))} {e(b.get('track'))}{e(b.get('r'))}R</a></td>"
                if with_race else "")
        trs.append(f"<tr>{race}<td>{e(b['bet_type'])} {e(b['method'])}</td><td>{e(_combo_text(b))}</td><td>{b['points']}点</td>"
                   f"<td>{b['total_yen']:,}円</td><td>{e('・'.join(b.get('tags') or []))}<div class='bet-note'>{e(b.get('note'))}</div></td>"
                   f"<td>{_result_text(settled.get(b['id']))}</td></tr>")
    return f"<div class='tablewrap'><table><tr>{head}</tr>{''.join(trs)}</table></div>"


def bet_card(ctx: dict, horses: list[dict], recs: list[dict], settled: dict, open_form: bool) -> str:
    """レースページのカード。ctx = rid・kind・date・track・r・post_time・context(判定・本命・人気の時刻)。
    horses = [{num, frame, name, scratched}]。open_form = 発走前(フォームを出す)。"""
    data = {"rid": ctx["rid"], "kind": ctx["kind"], "date": ctx.get("date"), "track": ctx.get("track"), "r": ctx.get("r"),
            "post_time": ctx.get("post_time"), "context": ctx.get("context") or {}, "open": open_form,
            "horses": [{"num": h.get("num"), "frame": h.get("frame"), "name": h.get("name") or "", "scratched": bool(h.get("scratched"))}
                       for h in horses if h.get("num")],
            "tags": list(user_bets.TAGS), "waku": {str(k): list(v) for k, v in WAKU.items()}}
    mine = [r for r in recs if r.get("rid") == ctx["rid"]]
    sub = ("IPAT の投票の形で買い目と考察を記録する(馬券は買わない。評価は「自分の馬券」のページ)" if open_form
           else "発走後は記録だけ(フォームは発走前のページに出る)")
    body = (f"<div class='body' data-bet='{e(json.dumps(data, ensure_ascii=False))}'><div class='bet-formslot'></div>"
            f"<h4 style='margin:12px 0 4px;font-size:12px;color:var(--muted)'>このレースの記録 <button type='button' class='void bet-refresh'>更新</button></h4>"
            f"<div class='bet-list'>{list_html(mine, settled)}</div></div>")
    return (f"<section class='panel' style='margin-top:14px'><div class='ph'><div><h2>自分の馬券</h2><p>{sub}</p></div>"
            f"<a href='mybets.html' class='tag'>自分の馬券 →</a></div>{body}</section>")


def _agg_table(title: str, rows: dict) -> str:
    def pct(x):
        return "—" if x is None else f"{x * 100:.1f}%"
    trs = "".join(f"<tr><td>{e(k)}</td><td class='num'>{a['n']}</td><td class='num'>{a['settled']}</td><td class='num'>{a['cost']:,}円</td>"
                  f"<td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td><td class='num'>{a['profit']:+,}円</td><td class='num'>{pct(a['hit_rate'])}</td></tr>"
                  for k, a in rows.items())
    return (f"<details class='card' open><summary>{e(title)}</summary><div class='tablewrap'><table style='min-width:620px'><tr><th></th><th>件数</th><th>確定</th>"
            f"<th>購入</th><th>払戻</th><th>回収率</th><th>損益</th><th>的中率</th></tr>{trs}</table></div></details>")


def mybets_page(page_fn, recs: list[dict], settled: dict) -> str:
    """「自分の馬券」のページ。page_fn = build_site.page。"""
    s = user_bets.summarize(recs, settled)
    a = s["all"]
    roi = "—" if a["roi"] is None else f"{a['roi'] * 100:.1f}%"
    hit_rate = "—" if a["hit_rate"] is None else f"{a['hit_rate'] * 100:.1f}%"
    top = (f"<div class='stats'><div class='stat'><label>回収率(確定分)</label><strong{' class=plain' if (a['roi'] or 0) < 1 else ''}>{roi}</strong>"
           f"<small>購入 {a['cost']:,}円 · 払戻 {a['payout']:,}円 · 損益 {a['profit']:+,}円</small></div>"
           f"<div class='stat'><label>記録</label><strong class='plain'>{a['n']}</strong><small>確定 {a['settled']} 件 · 的中率 {hit_rate}</small></div></div>")
    note = ("<p class='note'>自分がフォームで記録した買い目の集計(実際の購入ではない)。評価は確定の払戻。回収率は件数が少ないうちは大きく揺れる。"
            "判定・印・モデルの回収率は「成績」のページ。</p>")
    weeks = dict(sorted(s["week"].items(), reverse=True))
    body = ("<div class='heading'><div><h1>自分の馬券</h1><div class='muted'>記録した買い目の成績(発走前オッズに対する自分の判断の記録)</div></div></div>"
            + top + note + _agg_table("週ごと(月曜はじまり)", weeks) + _agg_table("券種ごと", s["bet_type"])
            + _agg_table("理由タグごと(1 件に複数のタグがあれば各タグに数える)", s["tag"]) + _agg_table("中央・地方", s["kind"])
            + "<section class='panel' style='margin-top:14px'><div class='ph'><div><h2>最近の記録(新しい順、100 件まで)</h2></div></div><div class='body'>"
            + list_html(sorted(recs, key=lambda r: r.get("ts") or "", reverse=True)[:100], settled, with_race=True) + "</div></section>")
    return page_fn("自分の馬券", body, active="bets")
