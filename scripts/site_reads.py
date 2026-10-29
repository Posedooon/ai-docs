"""読みのボタン(phase154): レース詳細の「読み」のカードと、「自分の馬券」のページの「読みの答え合わせ」の節。build_site・site_nar から呼ぶ。

カードは JS(READ_JS)が data-read(レース・出走馬の JSON)から組み立て、/api/reads に送る。サーバーの口は scripts/site_server.py、
部品は keiba_ai.user_reads、答え合わせは scripts/bets_settle.py(毎時)。設計 reports/phase154_reads_button_design.md。
"""
from __future__ import annotations

import html
import json
from pathlib import Path

import site_bets
from keiba_ai import user_bets, user_reads

ROOT = Path(__file__).resolve().parents[1]
SETTLED = ROOT / "data" / "reads" / "settled.json"
KIND_NAME = {"jra": "中央", "nar": "地方"}

CACHE: dict | None = None  # build の最初に load_settled() で入れる


def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def load_settled() -> dict:
    """bets_settle の答え合わせ(無ければ・読めなければ空)。"""
    try:
        d = json.loads(SETTLED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


CSS = """
.rd-row{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;margin:6px 0;font-size:12px}.rd-l{min-width:72px;color:var(--muted)}
.rd-b{min-width:58px;height:36px;border-radius:8px;border:1px solid #ffffff22;background:#1b2731;color:var(--txt);font:inherit;font-size:12px;font-weight:800;cursor:pointer;padding:0 10px}
.rd-b.on{outline:3px solid var(--lime);outline-offset:-3px}.rd-b.neg.on{outline-color:var(--red)}
.rd-list{margin:8px 0}.rd-h{display:flex;gap:6px;align-items:center;font-size:12px;padding:3px 0;border-bottom:1px solid #ffffff10}
.rd-h .w{display:inline-grid;place-items:center;width:24px;height:20px;border-radius:4px;font-size:11px;font-weight:900;border:1px solid #ffffff66;flex:none}
.rd-h .rd-n{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.rd-saved{font-size:12px;color:var(--muted);margin:4px 0}
"""

READ_JS = r"""<script>
(function(){
var API='/api/reads';
function call(method,body,q){
 return fetch(API+(q||''),{method:method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})
 .then(function(r){return r.text().then(function(t){var j={};try{j=JSON.parse(t)}catch(e){}if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j})})}
function h(tag,attrs,kids){var el=document.createElement(tag);for(var k in attrs||{}){if(k==='text')el.textContent=attrs[k];else el.setAttribute(k,attrs[k])}(kids||[]).forEach(function(c){el.appendChild(c)});return el}
function render(root,d){
 var st={shape:null,upset:null,horses:{}},btns=[],msg=h('div',{class:'bet-msg'}),saved=h('div',{class:'rd-saved'});
 function pill(text,neg,on){var b=h('button',{type:'button',class:'rd-b'+(neg?' neg':''),text:text});b.addEventListener('click',on);btns.push(b);return b}
 function draw(){btns.forEach(function(b){b.classList.toggle('on',b._h?st.horses[b._h]===b._v:st[b._k]===b._v)})}
 function seg(label,key,vals){var row=h('div',{class:'rd-row'},[h('span',{class:'rd-l',text:label})]);
  vals.forEach(function(v,i){var b=pill(v,i===0&&key==='upset',function(){st[key]=st[key]===v?null:v;draw()});b._k=key;b._v=v;row.appendChild(b)});return row}
 var list=h('div',{class:'rd-list'});
 d.horses.forEach(function(x){if(x.scratched)return;var n=String(x.num),c=d.waku[x.frame]||['#293642','#d8e1e6'];
  var r=h('div',{class:'rd-h'},[h('span',{class:'w',text:n,style:'background:'+c[0]+';color:'+c[1]}),h('span',{class:'rd-n',text:x.name||''})]);
  ['来る','飛ぶ'].forEach(function(v){var b=pill(v,v==='飛ぶ',function(){if(st.horses[n]===v)delete st.horses[n];else st.horses[n]=v;draw()});b._h=n;b._v=v;r.appendChild(b)});
  list.appendChild(r)});
 function show(r){if(!r){saved.textContent='';return}var empty=!r.shape&&!r.upset&&!Object.keys(r.horses||{}).length;
  saved.textContent=(empty?'取り消しを記録済み':'記録済み')+'('+String(r.ts||'').slice(5,16)+')'+(r.late?' · 発走後の記録なので答え合わせに入りません':'')}
 var go=h('button',{type:'button',class:'bet-btn',text:'この読みを記録する'});
 go.addEventListener('click',function(){go.disabled=true;msg.className='bet-msg';msg.textContent='送信中…';
  call('POST',{rid:d.rid,kind:d.kind,date:d.date,shape:st.shape,upset:st.upset,horses:st.horses})
  .then(function(j){msg.textContent='記録した';show(j.read);go.disabled=false})
  .catch(function(x){msg.className='bet-msg err';msg.textContent=x.message;go.disabled=false})});
 var late=d.post_time&&Date.now()>=Date.parse(d.post_time);
 var note=h('p',{class:'note',text:late?'発走後なので答え合わせに入りません(記録はできる)':'押し直すと外れる。全部を外して記録すると、このレースの読みの取り消し。同じレースは発走前の最後の記録だけを使う'});
 root.querySelector('.rd-slot').appendChild(h('div',{},[seg('レースの形','shape',['前残り','差し']),seg('荒れ具合','upset',['荒れる','固い']),list,go,msg,saved,note]));
 draw();
 call('GET',null,'?rid='+d.rid).then(function(j){var r=j.read;if(r){st.shape=r.shape||null;st.upset=r.upset||null;st.horses=r.horses||{};draw()}show(r)}).catch(function(){});
}
document.querySelectorAll('[data-read]').forEach(function(root){try{render(root,JSON.parse(root.getAttribute('data-read')))}catch(e){}});
})();
</script>"""


def card(ctx: dict, horses: list[dict], open_form: bool) -> str:
    """レース詳細の「読み」のカード(購入の記録のカードの下)。ctx = rid・kind・date・post_time。horses = [{num, frame, name, scratched}]。
    open_form = 結果の取り込みの前。後はカードを出さない(設計 6 章)。"""
    if not open_form:
        return ""
    pt = user_bets.parse_time(ctx.get("post_time"))
    data = {"rid": ctx["rid"], "kind": ctx["kind"], "date": ctx.get("date"), "post_time": pt.isoformat() if pt else None,
            "horses": [{"num": h.get("num"), "frame": h.get("frame"), "name": h.get("name") or "", "scratched": bool(h.get("scratched"))}
                       for h in horses if h.get("num")],
            "waku": {str(k): list(v) for k, v in site_bets.WAKU.items()}}
    return ("<section class='panel' style='margin-top:14px'><div class='ph'><div><h2>読み</h2>"
            "<p>発走前の自分の読みを記録して、結果から自動で答え合わせする(馬券は買わない)</p></div>"
            "<a href='mybets.html#reads' class='tag'>答え合わせ →</a></div>"
            f"<div class='body' data-read='{e(json.dumps(data, ensure_ascii=False))}'><div class='rd-slot'></div>"
            "<noscript><p class='note'>記録には JavaScript が要る</p></noscript></div></section>")


def card_for(ctx: dict, horses: list[dict], open_form: bool) -> str:
    """作れなければ空(参考の表示でサイトを止めない)。"""
    try:
        return card(ctx, horses, open_form)
    except Exception:  # noqa: BLE001
        return ""


def _pct(a: int, b: int) -> str:
    return f"{a / b * 100:.1f}%" if b else "—"


def _few(n: int) -> str:
    return " <span class='tag'>まだ少ない</span>" if n < user_reads.FEW else ""


def _total_table(agg: dict) -> str:
    """通算の表: 読みごとの件数・当たり・割合と、比べ(市場の見込み・逆の読み)。"""
    mae, sashi, are, kata = agg["前残り"], agg["差し"], agg["荒れる"], agg["固い"]
    comp = {
        "来る": f"実際の3着内 {agg['来る']['hit']} 頭 · 市場の見込み {agg['来る']['exp']:.1f} 頭",
        "飛ぶ": f"実際の3着外 {agg['飛ぶ']['hit']} 頭 · 市場の見込み {agg['飛ぶ']['exp']:.1f} 頭",
        "前残り": f"前残りだった割合 {_pct(mae['hit'], mae['n'])} · 差しと読んだレースでは {_pct(sashi['n'] - sashi['hit'], sashi['n'])}",
        "差し": f"前残りだった割合 {_pct(sashi['n'] - sashi['hit'], sashi['n'])} · 前残りと読んだレースでは {_pct(mae['hit'], mae['n'])}",
        "荒れる": f"1 番人気の3着内 {_pct(are['fav_top3'], are['n'])} · 見込み {_pct(are['exp'], are['n'])}",
        "固い": f"1 番人気の3着内 {_pct(kata['fav_top3'], kata['n'])} · 見込み {_pct(kata['exp'], kata['n'])}",
    }
    unit = {"来る": "頭", "飛ぶ": "頭"}
    trs = []
    for k in user_reads.READ_KEYS:
        a = agg[k]
        none = f"(判定なし {a['none']})" if a["none"] else ""
        trs.append(f"<tr><td>{e(k)}</td><td class='num'>{a['n']}{unit.get(k, '件')}{_few(a['n'])}</td><td class='num'>{a['hit']}</td>"
                   f"<td class='num'><b>{_pct(a['hit'], a['n'])}</b></td><td>{e(comp[k] + none)}</td></tr>")
    return ("<div class='tablewrap'><table style='min-width:560px'><tr><th>読み</th><th>件数</th><th>当たり</th><th>割合</th><th>比べ</th></tr>"
            + "".join(trs) + "</table></div>")


def _week_table(weeks: dict) -> str:
    head = "".join(f"<th>{e(k)}</th>" for k in user_reads.READ_KEYS)
    trs = "".join(f"<tr><td>{e(w)}</td>" + "".join(f"<td class='num'>{a[k]['hit']}/{a[k]['n']}</td>" if a[k]["n"] else "<td class='num'>—</td>"
                                                    for k in user_reads.READ_KEYS) + "</tr>"
                  for w, a in sorted(weeks.items(), reverse=True)[:26])
    return (f"<details class='card'><summary>週ごと(月曜はじまり、当たり/件数)</summary><div class='tablewrap'>"
            f"<table style='min-width:560px'><tr><th>週</th>{head}</tr>{trs}</table></div></details>")


def section_html(settled: dict | None = None) -> str:
    """「自分の馬券」のページの「読みの答え合わせ」の節(設計 5 章)。settled を渡さなければ CACHE(無ければ読む)。"""
    try:
        s = user_reads.summarize(settled if settled is not None else (CACHE if CACHE is not None else load_settled()))
        blocks = []
        for kind in ("jra", "nar"):
            k = s.get(kind)
            if not k:
                continue
            info = f"答え合わせ済み {k['races']} レース · 結果待ち {k['pending']} レース · 発走後の記録 {k['late']} 件(入れていない)"
            blocks.append(f"<h3 style='margin:14px 0 4px'>{KIND_NAME[kind]}</h3><p class='note'>{e(info)}</p>"
                          + (_total_table(k["all"]) + _week_table(k["weeks"]) if k["races"] else ""))
        body = "".join(blocks) or "<p class='note'>読みの記録はまだ無い(レース詳細の「読み」のカードから記録する)</p>"
    except Exception as exc:  # noqa: BLE001 - 参考の表示でページを止めない
        body = f"<div class='card warn'>読みの答え合わせを作れませんでした: {e(type(exc).__name__)}</div>"
    note = ("<p class='note'>自分の読みの記録の答え合わせ(記述だけで、確かめた結果ではない)。同じレースは発走前の最後の記録だけを使う。"
            "来る・飛ぶ = 3着内か、前残り・差し = 3着内の 3 頭の 4 角の位置の平均と全馬の平均の差、荒れる・固い = 確定の 1 番人気が 3着内か。"
            "市場の見込みは確定の単勝からの参考の値(読んだ時点のオッズではない)。各 30 件未満は「まだ少ない」。</p>")
    return (f"<section class='panel' id='reads' style='margin-top:14px'><div class='ph'><div><h2>読みの答え合わせ</h2>"
            f"<p>レース詳細の「読み」のカードで記録した、来る・飛ぶ / 前残り・差し / 荒れる・固い</p></div></div>"
            f"<div class='body'>{note}{body}</div></section>")
