"""個人用の予想サイト(静的)を viz/site/ に生成する(reports/phase20_site_design.md v2)。

- 個人用。公開しない(ブラウザでファイルを開いて見る)。サーバの起動・アップロードはしない。リンクはすべて相対。
- DB(keiba.db)は読み取り専用で開く。ネットワークにはアクセスしない。予想・モデル・記録は変えない(表示だけ)。
- 表示する予想: 発走前の予想(select_predictions "pre_race")、なければ一括の予想("batch")。
- 成績・日別の的中数は、確認期間の判定と同じ規則(主指標 = 一括の予想)で数える。

使い方: python scripts/build_site.py  → viz/site/index.html をブラウザで開く
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.tracking import evaluate_predictions, select_predictions  # noqa: E402

CONFIRM_FROM = "2026-10-03"
KINDS = (("a1:general", "A1"), ("v2", "v2"))
TRACKS = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都",
          "09": "阪神", "10": "小倉"}
_DATA = re.compile(r"const DATA = (\{.*?\});\s*\n", re.S)
e = html.escape

CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--sub:#6b6b70;--line:#e3e3e0;--accent:#1f6feb;--buy:#b45309;--buybg:#fff4e5;
--hit:#16794a;--hitbg:#e6f4ec;--miss:#8a8a8f;--warn:#a61b1b}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--card:#1d1d20;--ink:#ececee;--sub:#a0a0a8;--line:#2e2e33;--accent:#6aa6ff;
--buy:#f5b25a;--buybg:#3a2a12;--hit:#5fd39a;--hitbg:#12301f;--miss:#7d7d85;--warn:#ff7b7b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Segoe UI","Hiragino Sans","Yu Gothic UI",sans-serif}
header{background:var(--card);border-bottom:1px solid var(--line);padding:12px 16px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header b{font-size:17px}header a{color:var(--accent);text-decoration:none;font-size:14px}
main{max-width:1000px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:8px 0 4px}h2{font-size:16px;margin:24px 0 8px}.sub{color:var(--sub);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:10px 0}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--sub);font-weight:600;font-size:12px}td.num{text-align:right;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}a{color:var(--accent)}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.buy{background:var(--buybg);color:var(--buy);border-color:transparent;font-weight:700}.skip{color:var(--sub)}
.hit{background:var(--hitbg);color:var(--hit);border-color:transparent;font-weight:700}.miss{color:var(--miss)}
.mark{font-weight:700;width:1.6em;display:inline-block}.bar{height:6px;background:var(--accent);border-radius:3px;opacity:.75}
.note{font-size:12px;color:var(--sub)}footer{max-width:1000px;margin:24px auto;padding:0 16px 32px;font-size:12px;color:var(--sub)}
.warn{color:var(--warn)}
"""


def page(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>{e(title)}</title><style>{CSS}</style></head><body>
<header><b>競馬AI 予想</b><a href="index.html">開催日</a><a href="results.html">成績</a><a href="guide.html">予想の見方</a></header>
<main>{body}</main><footer>個人用(公開しない)。確率はモデルの推定で、的中を保証しません。馬券は20歳になってから、無理のない範囲で。
生成: {datetime.now(timezone(timedelta(hours=9))):%Y-%m-%d %H:%M}</footer></body></html>"""


def pct(x, d=0):
    return "—" if x is None else f"{x * 100:.{d}f}%"


def race_meta(conn, rid: str, viz: Path) -> dict:
    """DATA(展開アニメーション)からはレース名・コース・条件・頭数・馬番・枠・騎手だけを読む。なければ races テーブル。"""
    meta = {"name": None, "course": None, "conditions": None, "head_count": None, "horses": {}, "replay": None}
    f = viz / f"predict_{rid}.html"
    if f.exists():
        text = f.read_text(encoding="utf-8")
        meta["replay_html"] = text
        m = _DATA.search(text)
        if m:
            try:
                d = json.loads(m.group(1))
                r = d.get("race", {})
                meta.update(name=r.get("name"), course=(r.get("course") or "") + (f"({r['direction']})" if r.get("direction") else ""),
                            conditions=r.get("conditions"), head_count=r.get("head_count"), replay=f"../{f.name}")
                meta["horses"] = {h.get("name"): {"num": h.get("num"), "frame": h.get("frame"), "jockey": h.get("jockey")}
                                  for h in d.get("horses", [])}
            except (ValueError, TypeError):
                pass
    if meta["name"] is None:
        row = conn.execute("select race_name, surface, distance_m, head_count, conditions from races where race_id=?", (rid,)).fetchone()
        if row:
            meta.update(name=row[0], course=f"{row[1] or ''}{row[2] or ''}m" if row[2] else None, head_count=row[3], conditions=row[4])
    return meta


def results(conn, rid: str) -> dict:
    ents = conn.execute("select horse_id, horse_name, horse_number, finish_position, win_odds from entries where race_id=?", (rid,)).fetchall()
    pays = conn.execute("select bet_type, combination, payout_yen from payouts where race_id=?", (rid,)).fetchall()
    by_name = {n: {"id": h, "num": num, "finish": fp, "odds": o} for h, n, num, fp, o in ents}
    by_id = {h: v for h, n, num, fp, o in ents for v in [by_name[n]] if h}
    runners = [v for v in by_name.values() if v["odds"]]
    fav = min(runners, key=lambda v: (v["odds"], v["num"] or 99)) if runners else None
    done = bool(pays) and any(v["finish"] for v in by_name.values())
    return {"done": done, "by_name": by_name, "by_id": by_id, "pays": pays, "fav": fav,
            "place": {c for b, c, y in pays if b == "複勝"}}


def honmei(probs: dict):
    k = max(probs, key=lambda k: (probs[k]["top3"] or probs[k]["top2"] or 0))
    return k, probs[k]


def finish_of(res: dict, key: str, name: str):
    v = res["by_id"].get(key) or res["by_name"].get(name)
    return v


def build(db_path: Path, out: Path, viz: Path) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    shown, batch = {}, {}
    for kind, _ in KINDS:
        pre = {r["race_id"]: r for r in select_predictions(conn, kind, None, "pre_race")}
        bat = {r["race_id"]: r for r in select_predictions(conn, kind, None, "batch")}
        batch[kind] = bat
        shown[kind] = {rid: (pre.get(rid) or bat[rid], "pre" if rid in pre else "batch") for rid in set(pre) | set(bat)}
    rids = sorted(set(shown["a1:general"]) | set(shown["v2"]))
    if out.exists():  # viz/site の中だけを作り直す
        if out.resolve().name != "site":  # 消すのは「site」という名前のフォルダだけ
            raise RuntimeError(f"出力先が想定外です: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / "style.css").write_text(CSS, encoding="utf-8")
    rules = {}
    for prof, fn in (("A1", "betting_rules.json"), ("v2", "betting_rules_v2.json")):
        try:
            rules[prof] = json.loads((ROOT / "config" / fn).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rules[prof] = None
    by_date: dict[str, list] = {}
    stats = {"races": 0, "pages": 0}
    for rid in rids:
        a1 = shown["a1:general"].get(rid)
        v2 = shown["v2"].get(rid)
        base = a1 or v2
        date = base[0]["race_date"] or "日付不明"
        meta = race_meta(conn, rid, viz)
        res = results(conn, rid)
        row = {"rid": rid, "track": TRACKS.get(rid[4:6], rid[4:6]), "r": int(rid[10:12]), "meta": meta, "res": res, "a1": a1, "v2": v2}
        by_date.setdefault(date, []).append(row)
        (out / f"race_{rid}.html").write_text(race_page(row, rules), encoding="utf-8")
        stats["races"] += 1
    for date, rows in by_date.items():
        (out / f"day_{date.replace('-', '')}.html").write_text(day_page(date, rows), encoding="utf-8")
    (out / "index.html").write_text(index_page(by_date, batch, conn), encoding="utf-8")
    (out / "results.html").write_text(results_page(conn), encoding="utf-8")
    (out / "guide.html").write_text(guide_page(rules), encoding="utf-8")
    stats["pages"] = len(list(out.glob("*.html")))
    stats["days"] = len(by_date)
    return stats


def verdict_tag(p) -> str:
    if p is None:
        return '<span class="tag skip">—</span>'
    v, g = p["verdict"] or "—", p["grade"] or ""
    cls = "buy" if v == "買い" else "skip"
    return f'<span class="tag {cls}">{e(v)}{e(g)}</span>'


def src_note(item) -> str:
    if item is None:
        return ""
    p, src = item
    if src == "batch":
        return "一括の予想(結果の取り込み後に作成)"
    t = (p["predicted_at"] or "")[:16].replace("T", " ")
    return f"発走前の予想({t})" + ("・発走前か確認できない" if p["pre_race_flag"] == "same_day" else "")


def result_cell(row) -> str:
    res, a1 = row["res"], row["a1"]
    if not res["done"] or a1 is None:
        return '<span class="note">結果待ち</span>'
    k, h = honmei(json.loads(a1[0]["probs_json"]))
    v = finish_of(res, k, h["name"])
    if v is None or v["finish"] is None:
        return '<span class="tag miss">取消など</span>'
    hit = str(v["num"]) in res["place"]
    return f'<span class="tag {"hit" if hit else "miss"}">◎{v["finish"]}着</span>'


def day_page(date: str, rows: list) -> str:
    body = [f"<h1>{e(date)} の予想</h1><p class='sub'>本命の予想は A1(v2 は比較用)。判定は自信スコアと条件から(<a href='guide.html'>見方</a>)。</p>"]
    for track in sorted({r["track"] for r in rows}):
        trs = []
        for r in sorted((x for x in rows if x["track"] == track), key=lambda x: x["r"]):
            m = r["meta"]
            a1p = r["a1"][0] if r["a1"] else None
            k, h = honmei(json.loads(a1p["probs_json"])) if a1p else (None, None)
            v2h = honmei(json.loads(r["v2"][0]["probs_json"]))[1]["name"] if r["v2"] else "—"
            trs.append(f"<tr><td>{r['r']}R</td><td><a href='race_{r['rid']}.html'>{e(m['name'] or '(レース名なし)')}</a>"
                       f"<div class='note'>{e(m['course'] or '')} {e(str(m['head_count']) + '頭' if m['head_count'] else '')}</div></td>"
                       f"<td>{'◎' + e(h['name']) if h else '—'}<div class='note'>3着内率 {pct(h['top3']) if h else '—'}</div></td>"
                       f"<td>{verdict_tag(a1p)}</td><td class='note'>{e(v2h)}</td><td>{result_cell(r)}</td></tr>")
        body.append(f"<h2>{e(track)}</h2><div class='card scroll'><table><tr><th>R</th><th>レース</th><th>本命(A1)</th><th>判定</th><th>v2の本命</th><th>結果</th></tr>{''.join(trs)}</table></div>")
    return page(f"{date} の予想", "".join(body))


def race_page(row, rules) -> str:
    m, res = row["meta"], row["res"]
    a1, v2 = row["a1"], row["v2"]
    p1 = json.loads(a1[0]["probs_json"]) if a1 else {}
    p2 = json.loads(v2[0]["probs_json"]) if v2 else {}
    name_v2 = {v["name"]: v for v in p2.values()}
    odds = json.loads(a1[0]["odds_json"]) if a1 and a1[0]["odds_json"] else {}
    h1 = [f"<p class='sub'>{e(row['track'])} {row['r']}R ・ {e(m['course'] or '')} ・ {e(str(m['head_count']) + '頭' if m['head_count'] else '')}</p>",
          f"<h1>{e(m['name'] or row['rid'])}</h1>"]
    if m["conditions"]:
        h1.append(f"<p class='note'>{e(m['conditions'])}</p>")
    card = []
    if a1:
        p = a1[0]
        th = (rules.get("A1") or {}).get("skip_cutoff")
        why = []
        if m["conditions"] and "2歳" in m["conditions"]:
            why.append("2歳戦のため見送り")
        if p["confidence"] is not None and th is not None:
            why.append(f"自信スコア {pct(p['confidence'], 1)}(見送りの基準 {pct(th, 1)})")
        card.append(f"<div class='card'><b>判定(A1)</b> {verdict_tag(p)} <span class='note'>{e(' / '.join(why))}</span>"
                    f"<div class='note'>{e(src_note(a1))}</div>")
        if v2:
            card.append(f"<div class='note'>v2(比較用): {verdict_tag(v2[0])} {e(src_note(v2))}</div>")
        if p["plan_json"]:
            plan = json.loads(p["plan_json"])
            bets = "、".join(f"{b['type']} " + "-".join(e(p1.get(h, {}).get('name', h)) for h in b["horses"]) + f"(推定 {pct(b['p'], 1)})"
                            for b in plan["bets"])
            card.append(f"<div style='margin-top:6px'><b>買い目A</b> {bets}<div class='note'>推定的中率はモデルの値で、保証ではありません。</div></div>")
        scr = json.loads(p["scratched_json"]) if p["scratched_json"] else []
        if scr:
            card.append(f"<div class='note warn'>取消・除外として予想から外した馬: {e('、'.join(scr))}</div>")
        if odds:
            card.append(f"<div class='note'>人気は {e(p['odds_source'] or '')} の中間オッズ({e((p['odds_as_of'] or '')[11:16])} 時点)の単勝オッズ順。</div>")
        card.append("</div>")
    rows = []
    order = sorted(p1.items(), key=lambda kv: -(kv[1]["top3"] or 0)) if p1 else sorted(p2.items(), key=lambda kv: -(kv[1]["top3"] or 0))
    marks = ["◎", "○", "▲", "△", "△"]
    odds_rank = {n: i + 1 for i, n in enumerate(sorted(odds, key=lambda n: odds[n]))}
    for i, (k, v) in enumerate(order):
        hm = m["horses"].get(v["name"], {})
        fin = finish_of(res, k, v["name"]) if res["done"] else None
        fin_txt = "—" if fin is None else ("取消など" if fin["finish"] is None else f"{fin['finish']}着")
        q = name_v2.get(v["name"])
        pop = f"{odds_rank[v['name']]}番人気({odds[v['name']]:.1f})" if v["name"] in odds else "—"
        rows.append(f"<tr><td class='mark'>{marks[i] if i < len(marks) and p1 else ''}</td><td class='num'>{e(str(hm.get('num') or ''))}</td>"
                    f"<td>{e(v['name'])}<div class='note'>{e(hm.get('jockey') or '')}</div></td>"
                    f"<td class='num'>{pct(v.get('win'), 1)}</td><td class='num'>{pct(v.get('top2'), 1)}</td>"
                    f"<td class='num'><b>{pct(v.get('top3'), 1)}</b><div class='bar' style='width:{min(100, (v.get('top3') or 0) * 100):.0f}%'></div></td>"
                    f"<td class='num'>{pct(q['top3'], 1) if q else '—'}</td><td class='note'>{e(pop)}</td><td>{e(fin_txt)}</td></tr>")
    table = ("<h2>全馬の確率</h2><div class='card scroll'><table><tr><th></th><th>番</th><th>馬名</th><th>勝率</th><th>連対率</th><th>3着内率</th>"
             f"<th>v2 3着内率</th><th>人気(発走前)</th><th>着順</th></tr>{''.join(rows)}</table>"
             "<p class='note'>確率はモデルの推定。勝率・連対率・3着内率の合計はそれぞれ1・2・3。</p></div>")
    resblk = ""
    if res["done"]:
        pays = [f"{e(b)} {e(c)}: {y:,}円" for b, c, y in res["pays"] if b in ("単勝", "複勝", "ワイド")]
        fav = res["fav"]
        resblk = (f"<h2>結果</h2><div class='card'>{'<br>'.join(pays)}<div class='note'>1番人気は確定単勝オッズで決めています"
                  f"{'(' + str(fav['num']) + '番 ' + str(fav['finish'] or '-') + '着)' if fav else ''}。</div></div>")
    rep = "<p class='note'>展開予想のアニメーションはありません(障害レースなど)。</p>"
    if m["replay"] and m.get("replay_html"):
        # アニメーションの HTML をそのまま埋め込む(srcdoc。別ファイルを読まないのでブラウザの制限を受けない)。高さは中身に合わせる
        rep = ("<h2>展開予想</h2><div class='card' style='padding:0;overflow:hidden'>"
               f"<iframe title='展開予想' srcdoc=\"{html.escape(m['replay_html'], quote=True)}\" "
               "style='width:100%;height:900px;border:0;display:block' loading='lazy' "
               "onload=\"try{this.style.height=(this.contentDocument.documentElement.scrollHeight+8)+'px'}catch(err){}\"></iframe></div>"
               f"<p class='note'><a href='{e(m['replay'])}'>別のページで大きく開く</a></p>")
    return page(m["name"] or row["rid"], "".join(h1) + "".join(card) + rep + table + resblk)


def index_page(by_date: dict, batch: dict, conn) -> str:
    rows = []
    for date in sorted(by_date, reverse=True):
        rs = by_date[date]
        buys = sum(1 for r in rs if r["a1"] and r["a1"][0]["verdict"] == "買い")
        h = f = n = 0
        for r in rs:
            b = batch["a1:general"].get(r["rid"])
            if b is None or not r["res"]["done"]:
                continue
            k, hv = honmei(json.loads(b["probs_json"]))
            v = finish_of(r["res"], k, hv["name"])
            if v is None or v["finish"] is None:
                continue
            n += 1
            h += str(v["num"]) in r["res"]["place"]
            fav = r["res"]["fav"]
            f += bool(fav) and str(fav["num"]) in r["res"]["place"]
        tally = f"本命 {h}/{n}・1番人気 {f}/{n}" if n else "結果待ち"
        rows.append(f"<tr><td><a href='day_{date.replace('-', '')}.html'>{e(date)}</a></td><td class='num'>{len(rs)}</td>"
                    f"<td class='num'>{buys}</td><td>{e(tally)}</td></tr>")
    body = ("<h1>開催日</h1><div class='card scroll'><table><tr><th>開催日</th><th>レース</th><th>A1の「買い」</th>"
            f"<th>複勝の的中(一括の予想・成績と同じ規則)</th></tr>{''.join(rows)}</table></div>"
            "<p class='note'>確認期間(2026-10-03〜)の途中経過は <a href='results.html'>成績</a> にあります。判定は8週分がたまってから行います。</p>")
    return page("競馬AI 予想", body)


def results_page(conn) -> str:
    def ci(c):
        return "—" if c is None else f"{c[0] * 100:+.1f}% 〜 {c[1] * 100:+.1f}%"
    blocks = ["<h1>成績(確認期間の途中経過)</h1><p class='sub'>判定ではありません。判定は2026-10-03から8週分がたまった時点(11月28日ごろ)。"
              "主指標 = 一括の予想の「本命の複勝的中 − 1番人気の複勝的中」(事前登録)。途中経過を見て判定の時期・方法は変えません。</p>"]
    for kind, label in KINDS:
        trs = []
        for source, name in (("batch", "主指標(一括)"), ("pre_race", "副指標(発走前)")):
            r = evaluate_predictions(conn, kind, CONFIRM_FROM, source=source)
            d = r["paired_diff_honmei_minus_favorite"]
            trs.append(f"<tr><td>{name}</td><td class='num'>{r['races_evaluated']}</td><td class='num'>{pct(r['honmei_place_rate'], 1)}</td>"
                       f"<td class='num'>{pct(r['favorite_place_rate'], 1)}</td><td class='num'>{'—' if d is None else f'{d * 100:+.1f}%'}</td>"
                       f"<td>{ci(r['paired_diff_ci95'])}</td><td>{ci(r['paired_diff_ci95_day_block(参考)'])}</td>"
                       f"<td class='num'>{pct(r['plan_hit_rate'], 1)}</td></tr>")
        blocks.append(f"<h2>{label}</h2><div class='card scroll'><table><tr><th></th><th>レース</th><th>本命の複勝率</th><th>1番人気の複勝率</th>"
                      f"<th>差</th><th>95%区間</th><th>95%区間(開催日ブロック)</th><th>買い目Aの的中率</th></tr>{''.join(trs)}</table></div>")
    return page("成績", "".join(blocks))


def guide_page(rules: dict) -> str:
    def cut(prof):
        r = rules.get(prof)
        if not r:
            return "確認できない"
        g = r.get("grade_cutoffs") or []
        return (f"見送りの基準 {pct(r.get('skip_cutoff'), 1)} / 信頼度の下限 " +
                " ".join(f"{s} {pct(c, 1)}" for s, c in zip("SABC", g)))
    body = f"""<h1>予想の見方</h1>
<div class='card'><b>3着内率</b>: このレースを100回走ったら何回3着以内に入るか、というモデルの推定。勝率 ≦ 連対率 ≦ 3着内率で、全馬の合計はそれぞれ1・2・3。</div>
<div class='card'><b>印</b>: ◎○▲△△ は3着内率の順(人気順ではありません)。本命の予想は A1、v2 は比較用(確認期間で採用を判定中)。</div>
<div class='card'><b>判定(買い/見送り)と信頼度</b><br>
1. 次のどれかなら「見送り」(信頼度D): 2歳戦・新馬戦、情報不足(開催日・馬番が不明、5頭未満)、自信スコアが基準未満。<br>
2. 過去の成績がない馬が半分以上なら「少額」。<br>3. どれにも当たらなければ「買い」。自信スコアで信頼度 S〜C。<br>
自信スコア = 本命が複勝に入る確率(8頭以上は3着内率、7頭以下は連対率)。<br>
A1: {e(cut('A1'))}<br>v2: {e(cut('v2'))}<br>
<span class='note'>基準は過去のレースの自信スコアの分布から事前に決めた値。オッズ(人気とのズレ・期待値)は判定に使いません。</span></div>
<div class='card'><b>買い目A</b>: 的中率を優先した少ない点数の組み合わせ。推定的中率はモデルの値で、保証ではありません。</div>
<div class='card'><b>展開予想</b>: 過去の位置取りから並べた隊列。3角の順位相関は約0.46、先頭の的中は約26%。ペースはほぼ予想できないため、自動では予想しません。</div>
<div class='card'><b>表示している予想</b>: 発走前の予想があればそれ、なければ結果の取り込み後に作った一括の予想。成績は事前登録どおり一括の予想で数えます。</div>"""
    return page("予想の見方", body)


def main() -> int:
    stats = build(ROOT / "keiba.db", ROOT / "viz" / "site", ROOT / "viz")
    print(json.dumps(stats, ensure_ascii=False), "→", ROOT / "viz" / "site" / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
