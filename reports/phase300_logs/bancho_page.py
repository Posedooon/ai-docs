"""phase300 番長の一覧のページ(Artifact 用の html)を作る。DB は読まない。

読む物(どれも bancho.py の出力): bancho_list.json(2026-06-30 の時点の番長)・bancho.json(群と区間)・
bancho_after.json(結果の後に足した確かめ)・counts.json(場ごとのランクの一覧)。
表示だけの決め(結果の後に決めた。設計書 6 章):
- 馬の 6 月末の居場所 = 6 月末までの最後の走が番長のマスから見てどこか(このランク/上のランク/下のランク/別の場/別の条件)。
  「いま」とは書かない(7 月以降の走を読んでいないので、今の居場所は分からない)。
- 並び = 場(北から)→ ランク(上から)→ 6 月末はこのランクだった馬 → 外だった馬 → しばらく出ていない馬(初めは畳む)。
  同じ中では、このランクの 3 着内の率 → 走った数 の順。

使い方: uv run python reports/phase300_logs/bancho_page.py --out <html のパス>
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bancho as b  # noqa: E402

VENUES = ["30", "35", "36", "42", "43", "44", "45", "46", "47", "48", "50", "51", "54", "55"]  # 北から
CODE = {v: k for k, v in b.NAR_NAME.items()}
MINUS = "−"

CSS = """
/* 1 列の読み物 + 一覧。上に結論、次に好走する条件、下に 場 × ランク の馬の札。色は「このランク」= 土の茶、3 着内 = 緑 */
:root {
  --bg: #f6f7f5; --paper: #ffffff; --ink: #1d2320; --sub: #5d6862; --line: #dfe4e0;
  --dirt: #8a5a2b; --dirt-bg: #f3e9df; --up: #1f7a4a; --up-bg: #e3f3ea; --down: #b23a3a; --down-bg: #f8e6e6;
  --flat: #6b7470; --flat-bg: #eef0ee; --bar: #c9d3cd;
  --font-body: "Noto Sans JP", "Hiragino Sans", "Yu Gothic UI", "Meiryo", sans-serif;
  --font-head: "Zen Kaku Gothic New", "Noto Sans JP", "Hiragino Sans", sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #121614; --paper: #1a201d; --ink: #e8ece9; --sub: #a3aea8; --line: #2c3430;
    --dirt: #d9a46e; --dirt-bg: #33291f; --up: #7fd6a4; --up-bg: #1d3328; --down: #f09a9a; --down-bg: #3a2222;
    --flat: #a3aea8; --flat-bg: #242b27; --bar: #3a4540; color-scheme: dark;
  }
}
:root[data-theme="dark"] {
  --bg: #121614; --paper: #1a201d; --ink: #e8ece9; --sub: #a3aea8; --line: #2c3430;
  --dirt: #d9a46e; --dirt-bg: #33291f; --up: #7fd6a4; --up-bg: #1d3328; --down: #f09a9a; --down-bg: #3a2222;
  --flat: #a3aea8; --flat-bg: #242b27; --bar: #3a4540; color-scheme: dark;
}
* { box-sizing: border-box; }
body {
  background: var(--bg); color: var(--ink); font-family: var(--font-body); font-size: 15px; line-height: 1.7;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  padding-block: 20px 40px;
}
body::before { content: ""; position: fixed; inset: 0 0 auto; height: env(safe-area-inset-top, 0px); z-index: 10; background: var(--bg); }
main { max-width: 720px; margin: 0 auto; display: grid; gap: 22px; }
h1, h2, h3, h4, h5 { font-family: var(--font-head); text-wrap: balance; margin: 0; line-height: 1.35; }
h1 { font-size: 28px; font-weight: 900; letter-spacing: 0.02em; }
h2 { font-size: 19px; font-weight: 900; }
p { margin: 0; }
.eyebrow { color: var(--dirt); font-size: 12px; font-weight: 700; letter-spacing: 0.08em; }
.lead { color: var(--sub); margin-top: 6px; font-size: 14px; }
.rule { display: grid; gap: 4px; margin: 12px 0 0; padding: 10px 12px; border-left: 3px solid var(--dirt); background: var(--dirt-bg); border-radius: 0 8px 8px 0; font-size: 13px; }
.rule div { display: grid; grid-template-columns: 5.2em 1fr; gap: 8px; }
.rule dt { font-weight: 700; color: var(--dirt); }
.rule dd { margin: 0; }
.box { background: var(--paper); border: 1px solid var(--line); border-radius: 14px; padding: 18px 16px 16px; display: grid; gap: 12px; min-width: 0; }
ul.facts { list-style: none; padding: 0; margin: 0; display: grid; gap: 10px; }
ul.facts li { display: grid; grid-template-columns: 4.8em 1fr; gap: 10px; align-items: start; }
ul.facts li > div { min-width: 0; }
.pt { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 14px; text-align: center; border-radius: 8px; padding: 2px 0; }
.pt.up { color: var(--up); background: var(--up-bg); }
.pt.down { color: var(--down); background: var(--down-bg); }
.pt.flat { color: var(--flat); background: var(--flat-bg); }
.pt.dirt { color: var(--dirt); background: var(--dirt-bg); }
.vs { color: var(--sub); font-size: 13px; }
.note { color: var(--sub); font-size: 13px; }
.conds { display: grid; gap: 14px; }
.cond { display: grid; gap: 4px; }
.cond h3 { font-size: 15px; font-weight: 700; }
.pair { display: grid; grid-template-columns: minmax(0, 9.5em) 3.4em minmax(0, 1fr); gap: 8px; align-items: center; font-size: 13px; }
.pair b { font-variant-numeric: tabular-nums; text-align: right; }
.track { height: 8px; border-radius: 4px; background: var(--flat-bg); overflow: hidden; }
.track i { display: block; height: 100%; border-radius: 4px; background: var(--bar); }
.pair.hi .track i { background: var(--up); }
.scale { color: var(--sub); font-size: 11px; text-align: right; }
.pick { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 5; background: var(--bg); padding-block: 8px; display: grid; gap: 8px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chips button { font: inherit; font-size: 13px; font-weight: 700; color: var(--ink); background: var(--paper); border: 1px solid var(--line); border-radius: 999px; padding: 2px 11px; cursor: pointer; }
.chips button small { font-weight: 500; color: var(--sub); margin-left: 3px; font-variant-numeric: tabular-nums; }
.chips button[aria-pressed="true"] { background: var(--dirt); border-color: var(--dirt); color: var(--paper); }
.chips button[aria-pressed="true"] small { color: var(--paper); }
.chips button:focus-visible, .idle-toggle input:focus-visible { outline: 2px solid var(--dirt); outline-offset: 2px; }
.idle-toggle { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--sub); }
.venue { display: grid; gap: 14px; scroll-margin-top: 110px; }
.venue + .venue { border-top: 1px solid var(--line); padding-top: 18px; }
.venue-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.venue-head h3 { font-size: 22px; font-weight: 900; }
.rank { display: grid; gap: 8px; }
.rank h4 { font-size: 15px; font-weight: 900; display: flex; align-items: baseline; gap: 8px; }
.rank h4 .rk { color: var(--paper); background: var(--dirt); border-radius: 6px; padding: 0 8px; font-variant-numeric: tabular-nums; }
.rank h4 small { font-family: var(--font-body); font-weight: 500; color: var(--sub); font-size: 12px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 320px), 1fr)); gap: 8px; }
.horse { background: var(--paper); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; display: grid; gap: 6px; min-width: 0; align-content: start; }
.horse .top { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.horse h5 { font-size: 15px; font-weight: 700; }
.horse h5 span { font-family: var(--font-body); font-weight: 500; color: var(--sub); font-size: 12px; margin-left: 4px; }
.st { font-size: 11px; font-weight: 700; border-radius: 999px; padding: 0 8px; white-space: nowrap; }
.st.in { color: var(--paper); background: var(--dirt); }
.st.out { color: var(--dirt); background: var(--dirt-bg); }
.st.idle { color: var(--flat); background: var(--flat-bg); }
.rec { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; font-size: 12px; }
.rec > div { display: grid; gap: 2px; min-width: 0; }
.rec .lb { color: var(--sub); }
.rec b { font-size: 14px; font-variant-numeric: tabular-nums; }
.rec .in .track i { background: var(--dirt); }
.fav, .parts, .when { font-size: 12px; color: var(--sub); }
.fav b { color: var(--ink); font-weight: 500; }
ol.trail { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 4px; font-size: 11px; font-variant-numeric: tabular-nums; }
ol.trail li { border: 1px solid var(--line); border-radius: 6px; padding: 0 5px; color: var(--sub); white-space: nowrap; }
ol.trail li.in { border-color: var(--dirt); color: var(--dirt); }
ol.trail li.hit { background: var(--up-bg); border-color: var(--up); color: var(--up); font-weight: 700; }
ol.trail li.in.hit { box-shadow: inset 0 -2px 0 var(--dirt); }
.legend { display: flex; flex-wrap: wrap; gap: 6px 12px; font-size: 12px; color: var(--sub); }
.legend ol.trail { display: inline-flex; }
.none { color: var(--sub); font-size: 12px; }
.foot { color: var(--sub); font-size: 12px; }
.foot + .foot { margin-top: -14px; }
@media (max-width: 420px) { .pair { grid-template-columns: minmax(0, 8em) 3.2em minmax(0, 1fr); } }
"""

JS = """
(function () {
  var btns = document.querySelectorAll('.chips button[data-venue]');
  var venues = document.querySelectorAll('.venue');
  var box = document.getElementById('show-idle');
  function pick(v) {
    for (var i = 0; i < venues.length; i++) venues[i].hidden = v !== 'all' && venues[i].getAttribute('data-venue') !== v;
    for (var j = 0; j < btns.length; j++) btns[j].setAttribute('aria-pressed', String(btns[j].getAttribute('data-venue') === v));
  }
  function idle() {
    var on = box.checked, els = document.querySelectorAll('[data-idle="1"]');
    for (var i = 0; i < els.length; i++) els[i].hidden = !on;
    var alt = document.querySelectorAll('[data-only-idle]');
    for (var k = 0; k < alt.length; k++) alt[k].hidden = on;
  }
  for (var k = 0; k < btns.length; k++) btns[k].addEventListener('click', function () {
    pick(this.getAttribute('data-venue'));
    var list = document.getElementById('list');
    if (list && list.getBoundingClientRect().top < 0) list.scrollIntoView();
  });
  box.addEventListener('change', idle);
  idle();
})();
"""


def e(s) -> str:
    return html.escape(str(s), quote=True)


def cls_from_label(label: str) -> b.Cls:
    """一覧の近走の表示名(bancho.Cls.label)から、ランクの種類を作り直す(今の居場所を決めるためだけ)。"""
    if label == "OP・重賞":
        return b.Cls("open", label, top=b.OPEN_KEY, bottom=b.OPEN_KEY)
    found = b.CLS_RE.findall(label)
    if label in ("年齢限定", "読めない") or not found:
        return b.Cls("young", label)
    keys = sorted({b.rkey(x) for x in found})
    if len(keys) == 1 and label == found[0]:
        return b.Cls("single", label, rank=label, top=keys[0], bottom=keys[0])
    return b.Cls("mixed", label, top=keys[0], bottom=keys[-1])


def where_now(h: dict) -> tuple[str, str]:
    """(種類, 言葉)。種類 = in / out / idle。"""
    if h["idle"]:
        return "idle", "しばらく出ていない"
    _, venue, label, _ = h["trail"][-1]
    rel = b.relation((h["tc"], h["rank"]), CODE.get(venue, venue), cls_from_label(label))
    if rel == b.R_IN:
        return "in", "6月末はこのランク"
    if rel == b.R_UP:
        return "out", "6月末は上のランク"
    if rel == b.R_DOWN:
        return "out", "6月末は下のランク"
    if rel == b.R_OTHER:
        return "out", "6月末は別の条件"
    return "out", f"6月末は{venue}"


def pct(k: int, n: int) -> float:
    return 100.0 * k / n if n else 0.0


def card(h: dict) -> str:
    kind, word = where_now(h)
    i, o = h["in"], h["out"]
    names = (("up", "上のランク"), ("elsewhere", "別の場"), ("down", "下のランク"), ("other", "年齢限定など"))
    parts = "・".join(f"{nm} {h['out_parts'][k][0]} 走 {h['out_parts'][k][1]} 回" for k, nm in names if h["out_parts"][k][0])
    trail = []
    for d, venue, label, fin in h["trail"]:
        is_in = venue == h["venue"] and label == h["rank"]
        cl = " ".join(c for c, ok in (("in", is_in), ("hit", fin is not None and fin <= 3)) if ok)
        text = f"{'' if venue == h['venue'] else venue + ' '}{label} {'中止' if fin is None else str(fin) + '着'}"
        trail.append(f'<li{f" class={chr(34)}{cl}{chr(34)}" if cl else ""} title="{e(d)}">{e(text)}</li>')
    dist = f"{h['dist']['m']}m {h['dist']['n']} 走 {h['dist']['k']} 回" if h["dist"]["m"] else ""
    jock = f"{h['jockey']['name']} {h['jockey']['n']} 走 {h['jockey']['k']} 回" if h["jockey"]["name"] else ""
    fav = "・".join(x for x in (dist, jock) if x)
    when = f"最後に走った日 {h['last']}" + ("" if h["last_in"] == h["last"] else f"・このランクでは {h['last_in']}")
    return "\n".join([
        f'<article class="horse" data-idle="{1 if kind == "idle" else 0}">',
        f'  <div class="top"><h5>{e(h["name"])}<span>{e(h["sex_age"])}</span></h5><span class="st {kind}">{e(word)}</span></div>',
        '  <div class="rec">',
        f'    <div class="in"><span class="lb">このランク</span><b>{i["n"]} 走 {i["k"]} 回</b>'
        f'<span class="track"><i style="width:{pct(i["k"], i["n"]):.0f}%"></i></span></div>',
        f'    <div><span class="lb">ほか</span><b>{o["n"]} 走 {o["k"]} 回</b>'
        f'<span class="track"><i style="width:{pct(o["k"], o["n"]):.0f}%"></i></span></div>',
        "  </div>",
        f'  <p class="parts">ほかの中身 {e(parts)}</p>',
        f'  <p class="fav">このランクで多く来た条件 <b>{e(fav)}</b></p>' if fav else "",
        f'  <ol class="trail" aria-label="近走">{"".join(trail)}</ol>',
        f'  <p class="when">{e(when)}</p>',
        "</article>"])


def bar(label: str, rate: float, hi: bool = False, top: float = 60.0) -> str:
    return (f'<div class="pair{" hi" if hi else ""}"><span>{e(label)}</span><b>{rate:.1f}%</b>'
            f'<span class="track"><i style="width:{min(100.0, rate / top * 100):.1f}%"></i></span></div>')


def sgn(x: float) -> str:
    return f"{'+' if x > 0 else MINUS if x < 0 else ''}{abs(x):.1f}"


def find(ivs: list, head: str, tail: str = "") -> dict:
    return next(r for r in ivs if r["name"].startswith(head) and r["name"].endswith(tail))


def render(lst: dict, res: dict, after: dict, cnt: dict) -> str:
    g, iv = res["groups"], res["intervals"]
    gi, go, gc = g["g:番長・内"], g["g:番長・外"], g["g:ほかでも来る"]
    d_in = find(iv, "番長・内: 3着内")
    horses = lst["horses"]
    for h in horses:
        h["_kind"], h["_word"] = where_now(h)
    n_in = sum(1 for h in horses if h["_kind"] == "in")
    n_out = sum(1 for h in horses if h["_kind"] == "out")
    n_idle = sum(1 for h in horses if h["_kind"] == "idle")
    c = {k.split(":", 2)[1] + ":" + k.split(":", 2)[2]: v for k, v in g.items() if k.startswith("c:")}
    out = [
        "<title>地方の番長</title>",
        '<meta name="claude:viewport-fit-sides" content="cover">',
        '<link rel="preconnect" href="https://fonts.googleapis.com">',
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
        '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400;500;700'
        '&family=Zen+Kaku+Gothic+New:wght@700;900&display=swap">',
        f"<style>{CSS}</style>", "", "<main>", "<header>",
        '  <p class="eyebrow">地方競馬 14 場・2026 年 6 月 30 日の時点</p>',
        "  <h1>地方の番長</h1>",
        '  <p class="lead">その場のそのランクでだけ好走する馬を「番長」と呼び、場とランクごとに並べました。'
        "成績は 2023 年 10 月からの走で数えています。</p>",
        '  <dl class="rule">',
        "    <div><dt>このランク</dt><dd>5 走以上して、3 着内が 6 割以上</dd></div>",
        "    <div><dt>ほか</dt><dd>上下のランクや別の場で 3 走以上して、3 着内が 2 割以下</dd></div>",
        "  </dl>",
        "</header>",
        '<section class="box">',
        "  <h2>分かったこと</h2>",
        '  <ul class="facts">',
        f'    <li><span class="pt dirt">{gi["top3_rate"]:.1f}%</span><div>番長がそのランクに出たときの 3 着内。'
        f'別の条件に出たときは {go["top3_rate"]:.1f}% で、番長と分かった後の走でも差は続きます。'
        f'<div class="vs">番長と分かった後の {gi["n"]:,} 走と {go["n"]:,} 走</div></div></li>',
        f'    <li><span class="pt flat">{sgn(d_in["est"])}</span><div>オッズから見た見込み({gi["exp3_rate"]:.1f}%)との差。'
        "今回のデータでは差を確認できず、買って得になる材料とは言えません。"
        f'<div class="vs">回収率は単勝 {gi["win_roi"]:.1f}%・複勝 {gi["place_roi"]:.1f}% で、100% に届きません</div></div></li>',
        f'    <li><span class="pt up">{gc["top3_rate"]:.1f}%</span><div>そのランクで同じだけ来ていて、ほかでも来る馬の 3 着内。'
        "「ここだけ」の番長より、どこでも来る馬のほうがよく来ます。</div></li>",
        '    <li><span class="pt down">6 割→4 割</span><div>番長に選ぶ条件は 3 着内 6 割以上ですが、その後の同じランクでは 4 割弱。'
        "数走だけの高い率は、先では下がります。</div></li>",
        "  </ul>",
        "</section>",
        '<section class="box">',
        "  <h2>番長が好走する条件</h2>",
        '  <p class="note">番長がそのランクに出たときの 3 着内の率を、条件で分けました。棒は 0〜60% の同じ目盛りです。</p>',
        '  <div class="conds">',
    ]

    def cond(title: str, cname: str, hi: str, lo: str, hi_label: str, lo_label: str, note: str = "") -> None:
        out.append(f'    <div class="cond"><h3>{e(title)}</h3>')
        out.append("      " + bar(hi_label, c[f"{cname}:{hi}"]["top3_rate"], hi=True))
        out.append("      " + bar(lo_label, c[f"{cname}:{lo}"]["top3_rate"]))
        if note:
            out.append(f'      <p class="note">{note}</p>')
        out.append("    </div>")

    gap36, ag = c["間隔:36日以上"], after["groups"]
    rest36, also36 = ag["その他の馬:36日以上"]["d3"], ag["ほかでも来る:36日以上"]["d3"]
    cond("間をあけずに使われている", "間隔", "35日以内", "36日以上", "前走から 35 日以内", "36 日以上あいた",
         f"休み明けの番長({gap36['n']} 走)は、オッズの見込み({gap36['exp3_rate']:.1f}%)より {abs(gap36['d3']):.1f} ポイント低い結果でした"
         f"(回収率は単勝 {gap36['win_roi']:.1f}%・複勝 {gap36['place_roi']:.1f}%)。"
         f"番長だけの話ではなく、休み明けはどの馬も見込みより少し低く({sgn(rest36)})、そのランクで実績のある馬ほど大きく下がる向きです"
         f"(番長 {sgn(gap36['d3'])}、どこでも来る馬 {sgn(also36)})。")
    cond("そのランクの前回が 3 着内", "内の前回", "3着内", "着外", "前回 3 着内", "前回 着外")
    cond("そのランクで 8 割以上来ている", "内の3着内率", "8割以上", "6〜7割台", "8 割以上", "6〜7 割台")
    cond("前走も同じランク", "前走", "前走も内", "上のランクから戻った", "前走も同じランク", "上から戻った直後")
    cond("頭数が少ない", "頭数", "9頭以下", "10頭以上", "9 頭以下", "10 頭以上")
    p4, p1 = c["人気:4番人気以下"], c["人気:1番人気"]
    out += [
        "  </div>",
        '  <p class="note">休み明けを除く 4 つは、オッズの見込みと比べた差を確認できませんでした。'
        "得意の距離・得意の騎手・馬場・枠・年齢・そのランクで走った数では、3 着内の率そのものにも、はっきりした差を確認できませんでした。</p>",
        f'  <p class="note">人気で分けると、1 番人気の番長は 3 着内 {p1["top3_rate"]:.1f}%(見込み {p1["exp3_rate"]:.1f}%)、'
        f'4 番人気以下は {p4["top3_rate"]:.1f}%(見込み {p4["exp3_rate"]:.1f}%)。人気の番長は見込みほど来ず、'
        "人気の無い番長は見込みより少し来る向きですが、回収率はどちらも 100% に届きません。</p>",
        "</section>",
        '<section id="list" class="list" style="display:grid;gap:14px">',
        "  <h2>番長の一覧</h2>",
        f'  <p class="note">2026 年 6 月 30 日の時点で {len(horses)} 頭。6 月末までの最後の走がそのランクだった馬 {n_in} 頭、'
        f"別の条件だった馬 {n_out} 頭、2026 年に入って走っていない馬 {n_idle} 頭。7 月以降の走は入っていません。</p>",
        '  <div class="legend"><span>近走の見方</span><ol class="trail"><li class="in">このランク</li><li class="hit">3 着内</li>'
        '<li class="in hit">このランクで 3 着内</li><li>ほか</li></ol></div>',
        '  <div class="pick">',
        '    <div class="chips" role="group" aria-label="場を選ぶ">',
        f'      <button type="button" data-venue="all" aria-pressed="true">すべて<small>{n_in + n_out}</small></button>',
    ]
    by_v: dict = defaultdict(list)
    for h in horses:
        by_v[h["tc"]].append(h)
    for tc in VENUES:
        act = sum(1 for h in by_v[tc] if h["_kind"] != "idle")
        out.append(f'      <button type="button" data-venue="{tc}" aria-pressed="false">{b.NAR_NAME[tc]}<small>{act}</small></button>')
    out += ["    </div>",
            '    <label class="idle-toggle"><input type="checkbox" id="show-idle">しばらく出ていない馬も出す</label>',
            "  </div>"]
    order = {"in": 0, "out": 1, "idle": 2}
    for tc in VENUES:
        name = b.NAR_NAME[tc]
        ranks = sorted({row[3] for row in cnt["tokens"][name] if row[2] == "single"}, key=b.rkey)
        hs = by_v[tc]
        act = sum(1 for h in hs if h["_kind"] != "idle")
        out.append(f'  <div class="venue" data-venue="{tc}" id="v{tc}">')
        out.append(f'    <div class="venue-head"><h3>{name}</h3><span class="note">番長 {len(hs)} 頭(うち 2026 年に走った馬 {act} 頭)</span></div>')
        empty = []
        for rk in ranks:
            rs = sorted((h for h in hs if h["rank"] == rk),
                        key=lambda h: (order[h["_kind"]], -h["in"]["k"] / h["in"]["n"], -h["in"]["n"], h["name"]))
            if not rs:
                empty.append(rk)
                continue
            live = [h for h in rs if h["_kind"] != "idle"]
            out.append(f'    <div class="rank"{"" if live else " data-idle=" + chr(34) + "1" + chr(34)}>')
            out.append(f'      <h4><span class="rk">{rk}</span><small>{len(live)} 頭'
                       + (f"・しばらく出ていない {len(rs) - len(live)} 頭" if len(rs) > len(live) else "") + "</small></h4>")
            out.append('      <div class="cards">')
            out += [card(h) for h in rs]
            out.append("      </div>")
            out.append("    </div>")
        if empty:
            out.append(f'    <p class="none">番長がいないランク: {"・".join(empty)}</p>')
        out.append("  </div>")
    n_all = res["n_tried"] + after["n_added"]
    out += [
        "</section>",
        '<p class="foot">数え方: 番長かどうかは、その日より前の走だけで決めています。「分かったこと」と「好走する条件」は、'
        "2024 年 7 月〜2026 年 6 月のダートのレースで、番長と分かった後の走だけを数えた物です。回収率は確定の払戻です。</p>",
        '<p class="foot">気をつける点: 2026 年 7 月以降の走は入っていません。2023 年 9 月より前の成績も入っていません。'
        "名古屋と笠松はランクが A・B・C の 3 つだけで、同じ C の中でも相手の強さが違います。"
        f"馬ごとの「多く来た条件」は走った数が少なく、目安です。同じ期間の中で {n_all} 本の比べをした中の数字です。</p>",
        "</main>", f"<script>{JS}</script>", ""]
    return "\n".join(x for x in out if x is not None)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    lst = json.loads(b.LIST.read_text(encoding="utf-8"))
    res = json.loads(b.OUT.read_text(encoding="utf-8"))
    after = json.loads(b.AFTER.read_text(encoding="utf-8"))
    cnt = json.loads(b.COUNTS.read_text(encoding="utf-8"))
    text = render(lst, res, after, cnt)
    Path(a.out).write_text(text, encoding="utf-8")
    print(a.out, len(text.encode("utf-8")), "bytes")


if __name__ == "__main__":
    main()
