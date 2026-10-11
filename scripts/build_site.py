"""個人用の予想サイト(静的)を viz/site/ に生成する(reports/phase20_site_design.md v3)。

- 個人用。公開しない(ブラウザでファイルを開いて見る)。サーバの起動・アップロードはしない。リンクはすべて相対。
- DB(keiba.db)は読み取り専用で開く。ネットワークにはアクセスしない。予想・モデル・判定の規則は変えない(表示だけ)。
- 表示する予想: 発走前の予想(select_predictions "pre_race")、なければ一括の予想("batch")。
- 成績・日別の的中数は、確認期間の判定と同じ規則(主指標 = 一括の予想)で数える。回収率・期待値は出さない。

使い方: python scripts/build_site.py  → viz/site/index.html をブラウザで開く
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
from datetime import date as _date
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.plan_b import BET_TYPES as PLAN_B_TYPES  # noqa: E402
from keiba_ai.plan_b import FORM_LABELS  # noqa: E402
from keiba_ai.plan_b import FORMS as PLAN_B_FORMS  # noqa: E402
from keiba_ai.tracking import evaluate_predictions, honmei_agreement, select_predictions  # noqa: E402

CONFIRM_FROM = "2026-10-03"
CONFIRM_WEEKS = 8
KINDS = (("a1:general", "A1"), ("v2", "v2"))
TRACKS = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都",
          "09": "阪神", "10": "小倉"}
WAKU_COLORS = {1: ("#ffffff", "#222"), 2: ("#222222", "#fff"), 3: ("#e60012", "#fff"), 4: ("#0068b7", "#fff"),
               5: ("#f5d000", "#222"), 6: ("#009944", "#fff"), 7: ("#f39800", "#222"), 8: ("#e5609a", "#fff")}
MIN_HEAD_COUNT = 5  # recommend.MIN_HEAD_COUNT と同じ(理由の表示用)
_DATA = re.compile(r"const DATA = (\{.*?\});\s*\n", re.S)
JST = timezone(timedelta(hours=9))
e = html.escape

CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1f;--sub:#6b6b70;--line:#e3e3e0;--accent:#1f6feb;--buy:#b45309;--buybg:#fff4e5;
--small:#6d28d9;--smallbg:#f1eafe;--hit:#16794a;--hitbg:#e6f4ec;--miss:#8a8a8f;--warn:#a61b1b}
@media (prefers-color-scheme:dark){:root{--bg:#141416;--card:#1d1d20;--ink:#ececee;--sub:#a0a0a8;--line:#2e2e33;--accent:#6aa6ff;
--buy:#f5b25a;--buybg:#3a2a12;--small:#c4a6ff;--smallbg:#2a1f3d;--hit:#5fd39a;--hitbg:#12301f;--miss:#7d7d85;--warn:#ff7b7b}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Segoe UI","Hiragino Sans","Yu Gothic UI",sans-serif}
header{background:var(--card);border-bottom:1px solid var(--line);padding:12px 16px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header b{font-size:17px}header a{color:var(--accent);text-decoration:none;font-size:14px}
main{max-width:1000px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:8px 0 4px}h2{font-size:16px;margin:24px 0 8px}.sub{color:var(--sub);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:10px 0}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--sub);font-weight:600;font-size:12px}th.sort{cursor:pointer;text-decoration:underline dotted}td.num{text-align:right;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}a{color:var(--accent)}
details{margin:4px 0;font-size:14px}summary{cursor:pointer;color:var(--accent)}details>div{padding-left:14px}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.buy{background:var(--buybg);color:var(--buy);border-color:transparent;font-weight:700}.small{background:var(--smallbg);color:var(--small);border-color:transparent;font-weight:700}
.skip{color:var(--sub)}.hit{background:var(--hitbg);color:var(--hit);border-color:transparent;font-weight:700}.miss{color:var(--miss)}
.mark{font-weight:700;width:1.6em}.bar{height:6px;background:var(--accent);border-radius:3px;opacity:.75}
.waku{display:inline-block;min-width:1.7em;text-align:center;border-radius:4px;border:1px solid #9994;font-weight:700;font-size:13px}
.note{font-size:12px;color:var(--sub)}.warn{color:var(--warn)}.muted{opacity:.6}
.nav{display:flex;justify-content:space-between;gap:8px;font-size:14px;margin:4px 0 8px}
main{padding-bottom:32px}.tag.warn{border-color:var(--warn)}
"""

SORT_JS = """<script>
document.querySelectorAll('table[data-sortable]').forEach(t=>{t.querySelectorAll('th[data-k]').forEach(th=>{th.classList.add('sort');
th.addEventListener('click',()=>{const k=+th.dataset.k,rows=[...t.querySelectorAll('tr')].slice(1);const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';
const v=r=>{const c=r.children[k];const s=c?(c.dataset.v??c.textContent):'';const n=parseFloat(s);return isNaN(n)?s:n};
rows.sort((a,b)=>{const x=v(a),y=v(b);return (x>y?1:x<y?-1:0)*(asc?1:-1)});rows.forEach(r=>t.appendChild(r));});});});
</script>"""


NAV_CENTRAL = '<a href="index.html">中央</a><a href="nar_index.html">地方</a><a href="results.html">成績</a><a href="guide.html">予想の見方</a>'


def page(title: str, body: str, freshness: str = "", nav: str = NAV_CENTRAL) -> str:
    """freshness は使わない(ページ下の注記・取得時刻はユーザー指示で削除、phase34)。引数は呼び出し側との互換のため残す。
    nav: ヘッダーのリンク(地方のページは site_nar.NAV_NAR。phase51 12章 中8d)。"""
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>{e(title)}</title><style>{CSS}</style></head><body>
<header><b>競馬AI 予想</b>{nav}</header>
<main>{body}</main>{SORT_JS}</body></html>"""


def pct(x, d=1):
    return "—" if x is None else f"{x * 100:.{d}f}%"


def nfkc(s):
    return unicodedata.normalize("NFKC", s or "")


def waku(frame) -> str:
    if not frame:
        return ""
    bg, fg = WAKU_COLORS.get(int(frame), ("#ccc", "#222"))
    return f"<span class='waku' style='background:{bg};color:{fg}'>{int(frame)}</span>"


# --- データの読み取り ---------------------------------------------------------------------------


def race_meta(conn, rid: str, viz: Path) -> dict:
    """DATA(展開アニメーション)からはレース名・コース・条件・頭数・馬番・枠・騎手(と古さの確認用の3着内率)だけを読む。
    なければ races テーブル。馬番・枠・騎手は entries からも補う(事実データ)。"""
    meta = {"name": None, "course": None, "conditions": None, "head_count": None, "horses": {}, "replay": None,
            "replay_html": None, "data_top3": {}}
    f = viz / f"predict_{rid}.html"
    if f.exists():
        text = f.read_text(encoding="utf-8")
        m = _DATA.search(text)
        if m:
            try:
                d = json.loads(m.group(1))
                r = d.get("race", {})
                meta.update(name=r.get("name"), course=(r.get("course") or "") + (f"({r['direction']})" if r.get("direction") else ""),
                            conditions=r.get("conditions"), head_count=r.get("head_count"), replay=f"../{f.name}", replay_html=text)
                for h in d.get("horses", []):
                    meta["horses"][h.get("name")] = {"num": h.get("num"), "frame": h.get("frame"), "jockey": h.get("jockey")}
                    meta["data_top3"][h.get("name")] = h.get("top3")
            except (ValueError, TypeError):
                pass
    row = conn.execute("select race_name, surface, distance_m, head_count, conditions from races where race_id=?", (rid,)).fetchone()
    if row:
        if meta["name"] is None:
            meta["name"] = row[0]
        if not meta["course"]:
            meta["course"] = f"{row[1] or ''}{row[2]}m" if row[2] else None
        meta["head_count"] = meta["head_count"] or row[3]
        meta["conditions"] = meta["conditions"] or row[4]
    if not meta["course"] and "障害" in nfkc(meta["conditions"]):
        meta["course"] = "障害"
    for name, num, frame, jockey in conn.execute(
            "select horse_name, horse_number, post_position, jockey_name from entries where race_id=?", (rid,)):
        h = meta["horses"].setdefault(name, {})
        h.setdefault("num", num)
        h["num"] = h.get("num") or num
        h["frame"] = h.get("frame") or frame
        h["jockey"] = h.get("jockey") or jockey
    return meta


def results(conn, rid: str) -> dict:
    ents = conn.execute("select horse_id, horse_name, horse_number, finish_position, win_odds from entries where race_id=?", (rid,)).fetchall()
    pays = conn.execute("select bet_type, combination, payout_yen from payouts where race_id=?", (rid,)).fetchall()
    by_name = {n: {"id": h, "num": num, "finish": fp, "odds": o, "name": n} for h, n, num, fp, o in ents}
    by_id = {v["id"]: v for v in by_name.values() if v["id"]}
    by_num = {v["num"]: v for v in by_name.values() if v["num"]}
    runners = [v for v in by_name.values() if v["odds"]]
    fav = min(runners, key=lambda v: (v["odds"], v["num"] or 99)) if runners else None
    done = bool(pays) and any(v["finish"] for v in by_name.values())
    return {"done": done, "by_name": by_name, "by_id": by_id, "by_num": by_num, "pays": pays, "fav": fav,
            "pay_keys": {(b, c): y for b, c, y in pays}, "place": {c for b, c, y in pays if b == "複勝"}}


class X1Index:
    """危険な人気馬(phase34、定義は phase32 の x1_rows と同じ)の前走の芝・ダ。
    対象条件のレース(芝・ダート、新馬戦を除く、単勝オッズのある馬5頭以上)の、単勝オッズのある走だけを馬ごとに日付順で持つ。
    keiba.db と(あれば)keiba_hist.db を読み取り専用で読む。同じ日の走は前走にしない。"""

    def __init__(self, conns):
        races, runs = {}, {}
        for conn in conns:
            for rid, d, surf, conds, name in conn.execute("select race_id, date, surface, conditions, race_name from races"):
                if d and surf in ("芝", "ダート") and "新馬" not in nfkc(conds) and "新馬" not in nfkc(name):
                    races.setdefault(rid, (d, surf))
            for rid, hid, odds in conn.execute("select race_id, horse_id, win_odds from entries"):
                if rid in races and hid and odds and odds > 0:
                    runs.setdefault(rid, {})[hid] = None
        self.by_horse: dict[str, list[tuple[str, str]]] = {}
        for rid, hs in runs.items():
            if len(hs) < 5:
                continue
            d, surf = races[rid]
            for h in hs:
                self.by_horse.setdefault(h, []).append((d, surf))
        for v in self.by_horse.values():
            v.sort()

    def prev_surface(self, horse_id: str, date: str) -> str | None:
        prev = None
        for d, s in self.by_horse.get(horse_id, []):
            if d >= date:
                break
            prev = s
        return prev


def popularity(odds: dict) -> dict:
    """同じオッズは同じ順位(phase32 と同じ)。"""
    return {k: 1 + sum(1 for o in odds.values() if o < v) for k, v in odds.items()}


def danger_horses(row, idx: X1Index | None) -> tuple[dict, str | None]:
    """{馬キー: (前走の芝ダ, 今回の芝ダ)} と人気の出どころ("pre" / "final")。判定できなければ ({}, None)。
    人気: 発走前の予想で odds_json あり → そのオッズ / 一括の予想 → 確定オッズ / 発走前で odds_json なし → 判定しない。"""
    if idx is None or not row["a1"]:
        return {}, None
    p, src = row["a1"]
    probs = json.loads(p["probs_json"])
    surf, cond_ok = row["surface"], row["eligible"]
    if surf not in ("芝", "ダート") or not cond_ok or len(probs) < 5:
        return {}, None
    if src in ("pre", "auto"):  # 自動の発走前の予想も、その時点のオッズで判定する(確定オッズを使わない)
        odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
        source = "pre"
    else:
        odds = {v["name"]: v["odds"] for v in row["res"]["by_name"].values() if v["odds"]}
        source = "final"
    if not odds:
        return {}, None
    pop = popularity(odds)
    out = {}
    for k, v in probs.items():
        r = pop.get(v["name"])
        if r is None or r > 5:
            continue
        prev = idx.prev_surface(k, row["date"])
        if prev is not None and prev != surf:
            out[k] = (prev, surf)
    return out, source


DANGER_TITLE = ("芝⇔ダート替わりの1〜5番人気。オッズから見た期待より3着内に来にくい(3つの期間で再現、−1.6〜−2.4pt。"
                "1〜5番人気では −4.8pt、2021〜23 の1期間・参考の集計)。勝ちは人気並み〜やや上。モデルの確率は補正していない")


def honmei(probs: dict):
    k = max(probs, key=lambda k: (probs[k]["top3"] or probs[k]["top2"] or 0))
    return k, probs[k]


def finish_of(res: dict, key: str, name: str):
    return res["by_id"].get(key) or res["by_name"].get(name)


def horse_num(meta: dict, res: dict, key: str, name: str):
    v = finish_of(res, key, name)
    return (v or {}).get("num") or meta["horses"].get(name, {}).get("num")


# --- 表示の部品 ---------------------------------------------------------------------------------


def verdict_tag(p) -> str:
    if p is None:
        return '<span class="tag skip">—</span>'
    v, g = p["verdict"] or "—", p["grade"] or ""
    cls = {"買い": "buy", "少額": "small"}.get(v, "skip")
    return f'<span class="tag {cls}">{e(v)}{e(g)}</span>'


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
        return "<span class='tag' title='自動で作った発走前の予想(朝の版・30分前の版。成績の判定には使わない)'>自動</span>"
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
    """1点の表示用の文字列(馬番と馬名)と、結果が出ていれば的中/外れ/払戻額。"""
    nums, labels = [], []
    for h in horses:
        name = probs.get(h, {}).get("name", h)
        n = horse_num(meta, res, h, name)
        nums.append(n)
        labels.append(f"{n or '?'} {name}")
    hit, yen, unknown = None, None, False
    if res["done"] and all(nums):
        if any(bt == bet_type for bt, _ in res["pay_keys"]):
            key = (bet_type, combination_key([int(n) for n in nums], bet_type))
            hit, yen = key in res["pay_keys"], res["pay_keys"].get(key)
        else:
            unknown = True  # その券種の払戻が保存されていない(組数の不一致・返還など)→ 外れと決めない
    sep = " → " if bet_type in ("馬単", "3連単") else " - "
    return {"type": bet_type, "text": sep.join(labels), "p": prob, "hit": hit, "yen": yen, "unknown": unknown}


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
            body = "".join(f"<div>{e(b['text'])} <span class='note'>推定 {pct(b['p'])}</span> {hit_tag(b)}</div>" for b in lines)
            details.append(f"<details><summary>{e(bt)} {e(FORM_LABELS[form])}({len(lines)}点・的中確率 {pct(f['hit_probability'])})</summary>{body}</details>")
        rows.append(f"<tr><td>{e(bt)}</td>{''.join(cells)}</tr>")
    skip = p["verdict"] not in ("買い", "少額")
    return (f"<div class='card {'muted' if skip else ''}'><b>買い目B(連系・参考)</b>"
            f"<div class='scroll'><table><tr><th>券種</th>{head}</tr>{''.join(rows)}</table></div>{''.join(details)}</div>")


def hit_tag(b: dict) -> str:
    """的中なら払戻額(100円あたり、payouts の実データ)と倍率。倍率は10円単位の払戻を切り捨てで1桁に。"""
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


# --- ページ -------------------------------------------------------------------------------------


OUT_NAMES = ("site", "site_new")


def pick_shown(pre, auto, bat):
    """表示する予想(phase59 7章): 発走前のもの(手 pre・自動 auto、確定オッズを除く)のうち predicted_at が最新、なければ一括。"""
    cands = [(p["predicted_at"], src, p) for p, src in ((pre, "pre"), (auto, "auto")) if p is not None]
    if cands:
        _t, src, p = max(cands, key=lambda x: x[0])
        return p, src
    return bat, "batch"


def build(db_path: Path, out: Path, viz: Path, nar_db: Path | None = None, status_html: str = "") -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    shown, batch = {}, {}
    for kind, _ in KINDS:
        pre = {r["race_id"]: r for r in select_predictions(conn, kind, None, "pre_race")}
        auto = {r["race_id"]: r for r in select_predictions(conn, kind, None, "auto")}
        bat = {r["race_id"]: r for r in select_predictions(conn, kind, None, "batch")}
        batch[kind] = bat
        shown[kind] = {rid: pick_shown(pre.get(rid), auto.get(rid), bat.get(rid)) for rid in set(pre) | set(auto) | set(bat)}
    rids = sorted(set(shown["a1:general"]) | set(shown["v2"]), key=lambda r: (r[:4], r[6:10], r[4:6], r[10:]))
    if out.exists():
        if out.resolve().name not in OUT_NAMES:  # 消すのは「site」「site_new」という名前のフォルダだけ
            raise RuntimeError(f"出力先が想定外です: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    rules = {}
    for prof, fn in (("A1", "betting_rules.json"), ("v2", "betting_rules_v2.json")):
        try:
            rules[prof] = json.loads((ROOT / "config" / fn).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rules[prof] = None
    latest = conn.execute("select max(predicted_at) from predictions").fetchone()[0]
    hist_path = db_path.parent / "keiba_hist.db"
    idx_conns = [conn] + ([sqlite3.connect(f"file:{hist_path.as_posix()}?mode=ro", uri=True)] if hist_path.exists() else [])
    x1 = X1Index(idx_conns)
    rows_all = []
    for rid in rids:
        a1, v2 = shown["a1:general"].get(rid), shown["v2"].get(rid)
        base = a1 or v2
        meta = race_meta(conn, rid, viz)
        rr = conn.execute("select surface, conditions, race_name from races where race_id=?", (rid,)).fetchone()
        surface = rr[0] if rr and rr[0] else next((s for s in ("芝", "ダート") if (meta["course"] or "").startswith(s)), None)
        eligible = "新馬" not in nfkc(meta["conditions"]) and "新馬" not in nfkc(meta["name"])
        row = {"rid": rid, "date": base[0]["race_date"] or "日付不明", "track": TRACKS.get(rid[4:6], rid[4:6]),
               "tcode": rid[4:6], "r": int(rid[10:12]), "meta": meta, "res": results(conn, rid), "a1": a1, "v2": v2,
               "batch_a1": batch["a1:general"].get(rid), "surface": surface, "eligible": eligible}
        row["danger"], row["danger_src"] = danger_horses(row, x1)
        rows_all.append(row)
    by_date: dict[str, list] = {}
    for row in rows_all:
        by_date.setdefault(row["date"], []).append(row)
    done = sum(1 for r in rows_all if r["res"]["done"])
    fresh = f"最新の予想: {(latest or '')[:16].replace('T', ' ')} / 結果の取り込み済み: {done}/{len(rows_all)}レース"
    for date, rows in by_date.items():
        rows.sort(key=lambda x: (x["tcode"], x["r"]))
        for i, row in enumerate(rows):
            prev_r = rows[i - 1] if i > 0 and rows[i - 1]["tcode"] == row["tcode"] else None
            next_r = rows[i + 1] if i + 1 < len(rows) and rows[i + 1]["tcode"] == row["tcode"] else None
            (out / f"race_{row['rid']}.html").write_text(race_page(row, rules, prev_r, next_r, fresh), encoding="utf-8")
        (out / f"day_{date.replace('-', '')}.html").write_text(day_page(date, rows, rules, fresh), encoding="utf-8")
    (out / "index.html").write_text(index_page(by_date, fresh, status_html), encoding="utf-8")
    (out / "results.html").write_text(results_page(conn, fresh), encoding="utf-8")
    (out / "guide.html").write_text(guide_page(rules, fresh), encoding="utf-8")
    # 地方(phase51 6章): 例外は受け止めて中央の生成は続ける(地方の一覧ページにエラーを出す)
    try:
        import site_nar
        nar_stats = site_nar.build_nar(nar_db, out)
    except Exception as exc:  # noqa: BLE001
        nar_stats = {"error": f"{type(exc).__name__}: {exc}"}
        (out / "nar_index.html").write_text(page("地方の予想", f"<h1>地方の予想</h1><div class='card warn'>地方のページを作れませんでした: "
                                                 f"{e(nar_stats['error'])}</div>"), encoding="utf-8")
    return {"races": len(rows_all), "pages": len(list(out.glob("*.html"))), "days": len(by_date), "nar": nar_stats}


def honmei_result(row) -> str:
    res, item = row["res"], row["a1"]
    if not res["done"] or item is None:
        return '<span class="note">結果待ち</span>'
    k, h = honmei(json.loads(item[0]["probs_json"]))
    v = finish_of(res, k, h["name"])
    if v is None or v["finish"] is None:
        return '<span class="tag miss">取消など</span>'
    return f'<span class="tag {"hit" if str(v["num"]) in res["place"] else "miss"}">◎{v["finish"]}着</span>'


def day_page(date: str, rows: list, rules, fresh) -> str:
    body = [f"<h1>{e(date)} の予想</h1><p class='sub'>本命の予想は A1(v2 は比較用)。判定は記録された値をそのまま表示(<a href='guide.html'>見方</a>)。</p>"]
    # この日の買い・少額のまとめ
    buys = [r for r in rows if r["a1"] and r["a1"][0]["verdict"] in ("買い", "少額")]
    if buys:
        items = []
        for r in buys:
            p = r["a1"][0]
            probs = json.loads(p["probs_json"])
            lines = "".join(f"<div>{e(b['type'])} {e(b['text'])} <span class='note'>推定 {pct(b['p'])}</span> {hit_tag(b)}</div>"
                            for b in bet_lines(p, probs, r["meta"], r["res"]))
            items.append(f"<div class='card'><a href='race_{r['rid']}.html'><b>{e(r['track'])}{r['r']}R</b> {e(r['meta']['name'] or '')}</a> "
                         f"{verdict_tag(p)} {src_mark(r['a1'])} {honmei_result(r)}{lines}</div>")
        body.append("<h2>この日の「買い」「少額」</h2>" + "".join(items))
    else:
        body.append("<p class='note'>この日は A1 の「買い」「少額」のレースはありません。</p>")
    for tcode in sorted({r["tcode"] for r in rows}):
        trs = []
        for r in (x for x in rows if x["tcode"] == tcode):
            m = r["meta"]
            a1p = r["a1"][0] if r["a1"] else None
            h = honmei(json.loads(a1p["probs_json"]))[1] if a1p else None
            v2h = honmei(json.loads(r["v2"][0]["probs_json"]))[1]["name"] if r["v2"] else None
            diff = "<span class='tag' title='A1 と v2 で本命が違う(どちらが正しいかは示さない)'>本命が違う</span>" if h and v2h and v2h != h["name"] else ""
            trs.append(f"<tr><td>{r['r']}R</td><td><a href='race_{r['rid']}.html'>{e(m['name'] or '(レース名なし)')}</a>"
                       f"<div class='note'>{e(m['course'] or '')} {e(str(m['head_count']) + '頭' if m['head_count'] else '')}</div></td>"
                       f"<td>{'◎' + e(h['name']) if h else '—'}<div class='note'>3着内率 {pct(h['top3']) if h else '—'}</div></td>"
                       f"<td>{verdict_tag(a1p)}<div class='note'>{e(short_reason(a1p, m, rules.get('A1')))}</div></td>"
                       f"<td class='note'>{e(v2h or '—')} {diff}</td><td>{src_mark(r['a1'])}</td><td>{honmei_result(r)}</td></tr>")
        body.append(f"<h2>{e(TRACKS.get(tcode, tcode))}</h2><div class='card scroll'><table><tr><th>R</th><th>レース</th><th>本命(A1)</th>"
                    f"<th>判定</th><th>v2の本命</th><th>予想</th><th>結果</th></tr>{''.join(trs)}</table></div>")
    # 日別の的中数(一括の予想で数える = 成績と同じ規則)
    h = f = n = 0
    for r in rows:
        b = r["batch_a1"]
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
    if n:
        body.append(f"<p class='note'>この日の複勝の的中(一括の予想、全{n}レース): 本命 {h}/{n}、1番人気 {f}/{n}</p>")
    return page(f"{date} の予想", "".join(body), fresh)


def race_page(row, rules, prev_r, next_r, fresh) -> str:
    m, res = row["meta"], row["res"]
    a1, v2 = row["a1"], row["v2"]
    p1 = json.loads(a1[0]["probs_json"]) if a1 else {}
    p2 = json.loads(v2[0]["probs_json"]) if v2 else {}
    name_v2 = {v["name"]: v for v in p2.values()}
    odds = json.loads(a1[0]["odds_json"]) if a1 and a1[0]["odds_json"] else {}
    nav = (f"<div class='nav'><span>{'<a href=race_' + prev_r['rid'] + '.html>← ' + str(prev_r['r']) + 'R</a>' if prev_r else ''}</span>"
           f"<a href='day_{row['date'].replace('-', '')}.html'>{e(row['date'])} の一覧</a>"
           f"<span>{'<a href=race_' + next_r['rid'] + '.html>' + str(next_r['r']) + 'R →</a>' if next_r else ''}</span></div>")
    head = [nav, f"<p class='sub'>{e(row['track'])} {row['r']}R ・ {e(m['course'] or '')} ・ {e(str(m['head_count']) + '頭' if m['head_count'] else '')}</p>",
            f"<h1>{e(m['name'] or row['rid'])}</h1>"]
    if m["conditions"]:
        head.append(f"<p class='note'>{e(m['conditions'])}</p>")
    card = []
    if a1:
        p = a1[0]
        card.append(f"<div class='card'><b>判定(A1)</b> {verdict_tag(p)} <span class='note'>{e(reason_text(p, m, rules.get('A1')))}</span>"
                    f"<div class='note'>{e(src_note(a1))}</div>")
        if v2:
            card.append(f"<div class='note'>v2(比較用): {verdict_tag(v2[0])} {e(reason_text(v2[0], m, rules.get('v2')))}</div>")
        bets = bet_lines(p, p1, m, res)
        if bets:
            skip = p["verdict"] not in ("買い", "少額")
            lines = "".join(f"<div>{e(b['type'])} {e(b['text'])} <span class='note'>推定 {pct(b['p'])}</span> {hit_tag(b)}</div>" for b in bets)
            card.append(f"<div style='margin-top:6px' class='{'muted' if skip else ''}'><b>買い目A</b>"
                        f"{'<span class=\"tag skip\">見送りのため参考(買い目の対象外)</span>' if skip else ''}{lines}</div>")
        scr = json.loads(p["scratched_json"]) if p["scratched_json"] else []
        if scr:
            card.append(f"<div class='note warn'>取消・除外として予想から外した馬: {e('、'.join(scr))}</div>")
        danger = row.get("danger") or {}
        if danger:
            items = "、".join(f"{horse_num(m, res, k, p1[k]['name']) or '?'}番 {e(p1[k]['name'])}(前走 {e(a)}→{e(b)})"
                              for k, (a, b) in danger.items() if k in p1)
            fin = "・確定オッズの人気" if row.get("danger_src") == "final" else ""
            card.append(f"<div class='warn' style='margin-top:6px' title='{e(DANGER_TITLE)}'>危険な人気馬(参考・買い目/判定には使っていない{fin}): {items}</div>")
        card.append("</div>")
    # 展開アニメーションの古さの確認(本命の3着内率が DB の予想と違えば注意)
    stale = ""
    if m["data_top3"] and p1:
        k, h = honmei(p1)
        d = m["data_top3"].get(h["name"])
        if d is None or abs(d - h["top3"]) > 0.005:
            stale = " <span class='tag warn'>別の時点の予想</span>"
    rep = "<h2>展開予想</h2><p class='note'>なし</p>"
    if m["replay"] and m["replay_html"]:
        rep = ("<h2>展開予想" + stale + "</h2><div class='card' style='padding:0;overflow:hidden'>"
               f"<iframe title='展開予想' srcdoc=\"{html.escape(m['replay_html'], quote=True)}\" "
               "style='width:100%;height:900px;border:0;display:block' loading='lazy' "
               "onload=\"try{this.style.height=(this.contentDocument.documentElement.scrollHeight+8)+'px'}catch(err){}\"></iframe></div>"
               f"<p class='note'><a href='{e(m['replay'])}'>別のページで大きく開く</a></p>")
    order = sorted((p1 or p2).items(), key=lambda kv: -(kv[1]["top3"] or 0))
    adj = json.loads(a1[0]["jockey_adj_json"]) if a1 and "jockey_adj_json" in a1[0].keys() and a1[0]["jockey_adj_json"] else None
    adj_keys = {x["horse"] for x in adj["applied"]} if adj else set()
    marks = ["◎", "○", "▲", "△", "△"]
    odds_rank = popularity(odds)  # 同じオッズは同じ順位(危険な人気馬の判定と合わせる)
    danger = row.get("danger") or {}
    trs = []
    for i, (k, v) in enumerate(order):
        hm = m["horses"].get(v["name"], {})
        num = horse_num(m, res, k, v["name"])
        fin = finish_of(res, k, v["name"]) if res["done"] else None
        fin_txt, fin_v = ("—", 99) if fin is None else (("取消など", 98) if fin["finish"] is None else (f"{fin['finish']}着", fin["finish"]))
        q = name_v2.get(v["name"])
        pop = f"{odds_rank[v['name']]}番人気({odds[v['name']]:.1f})" if v["name"] in odds else "—"
        trs.append(f"<tr><td class='mark' data-v='{i}'>{marks[i] if i < len(marks) and p1 else ''}</td>"
                   f"<td class='num' data-v='{num or 99}'>{waku(hm.get('frame'))} {e(str(num or ''))}</td>"
                   f"<td>{e(v['name'])}{' <span class=\"tag\" title=\"騎手補正の対象(参考)\">騎手補正</span>' if k in adj_keys else ''}"
                   f"{' <span class=\"tag warn\" title=\"' + e(DANGER_TITLE) + '\">危険な人気馬</span>' if k in danger else ''}"
                   f"<div class='note'>{e(hm.get('jockey') or '')}</div></td>"
                   f"<td class='num' data-v='{-(v.get('win') or 0)}'>{pct(v.get('win'))}</td>"
                   f"<td class='num' data-v='{-(v.get('top2') or 0)}'>{pct(v.get('top2'))}</td>"
                   f"<td class='num' data-v='{-(v.get('top3') or 0)}'><b>{pct(v.get('top3'))}</b><div class='bar' style='width:{min(100, (v.get('top3') or 0) * 100):.0f}%'></div></td>"
                   f"<td class='num' data-v='{-(q['top3'] if q else 0)}'>{pct(q['top3']) if q else '—'}</td>"
                   f"<td class='note' data-v='{odds_rank.get(v['name'], 99)}'>{e(pop)}</td><td data-v='{fin_v}'>{e(fin_txt)}</td></tr>")
    table = ("<h2>全馬の確率</h2><div class='card scroll'><table data-sortable><tr><th data-k='0'>印</th><th data-k='1'>番</th><th>馬名</th>"
             "<th data-k='3'>勝率</th><th data-k='4'>連対率</th><th data-k='5'>3着内率</th><th data-k='6'>v2 3着内率</th>"
             f"<th data-k='7'>人気{'(' + e(odds_time(a1[0], row['date'])) + ')' if odds else ''}</th><th data-k='8'>着順</th></tr>{''.join(trs)}</table></div>")
    resblk = ""
    if res["done"]:
        order_bt = {"単勝": 0, "複勝": 1, "ワイド": 2}
        pays = []
        for b, c, y in sorted((x for x in res["pays"] if x[0] in order_bt), key=lambda x: (order_bt[x[0]], x[1])):
            names = "・".join(res["by_num"].get(int(n), {}).get("name", "?") for n in c.split("-") if n.isdigit())
            pays.append(f"<tr><td>{e(b)}</td><td>{e(c)}</td><td>{e(names)}</td><td class='num'>{y:,}円</td></tr>")
        fav = res["fav"]
        resblk = (f"<h2>結果</h2><div class='card scroll'><table><tr><th>券種</th><th>馬番</th><th>馬名</th><th>払戻</th></tr>{''.join(pays)}</table>"
                  + (f"<div class='note'>1番人気(確定): {fav['num']}番 {e(fav['name'])} {str(fav['finish']) + '着' if fav['finish'] else '着順なし'}</div>" if fav else "")
                  + "</div>")
    title = f"{row['track']}{row['r']}R {m['name'] or ''}"
    planb = plan_b_section(a1[0], p1, m, res) if a1 else ""
    bias = bias_live_section(load_bias_live(row["rid"]), row["date"])
    return page(title, "".join(head) + "".join(card) + jockey_adj_section(adj, p1) + bias + planb + rep + table + resblk, fresh)


BIAS_FROM = "2026-10-10"  # phase39: 前向きの判定の期間の始まり
EXTRA_DB = ROOT / "keiba_extra.db"


def load_bias_live(rid: str, path: Path = EXTRA_DB) -> dict | None:
    """track_bias_live の、発走時刻より前に計算した最後の記録(phase39 6章 中5)。DB・表が無ければ None。"""
    if not path.exists():
        return None
    try:
        c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
        c.row_factory = sqlite3.Row
        row = c.execute("SELECT * FROM track_bias_live WHERE race_id=? AND (post_time IS NULL OR computed_at < post_time) "
                        "ORDER BY computed_at DESC LIMIT 1", (rid,)).fetchone()
        return dict(row) if row else {}
    except sqlite3.OperationalError:
        return None  # 表がまだ無い


def bias_live_section(rec: dict | None, race_date: str) -> str:
    """当日の内外の偏り(参考・未確認、phase39)。前向きの判定の期間より前のレース・表が無いときは出さない。"""
    if rec is None or race_date < BIAS_FROM:
        return ""
    title = "<b>当日の内外の偏り(参考・未確認、判定は前向きで。A1 の確率・買い目には使っていない)</b>"
    if not rec:
        return f"<div class='card'>{title}<div class='note'>発走前の記録なし</div></div>"
    if rec["excluded"]:
        return f"<div class='card'>{title}<div class='note'>対象外: {e(rec['excluded'])}</div></div>"
    if rec["b_day"] is None:
        return f"<div class='card'>{title}<div class='note'>同じ日・同じ芝ダの確定したレースがまだ無かった</div></div>"
    horses = json.loads(rec["horses_json"] or "[]")
    fav = [str(h["number"]) for h in horses if h["side"] == "有利"]
    d = max((abs(h["delta_pt"]) for h in horses), default=0.0)
    strong = " <span class='tag warn'>強</span>" if rec["strong"] else ""
    return (f"<div class='card'>{title}<div>{e(rec['favored'] or '')}が来ている{strong}(前の {rec['n_prior']} レースから)。"
            f"有利な側の馬番: {e('・'.join(fav))}</div>"
            f"<div class='note'>市場の見込みに対して最大で約 {d:.1f}pt。計算 {e(rec['computed_at'][11:16])}"
            f"{'・発走 ' + e(rec['post_time'][11:16]) if rec['post_time'] else ''}</div></div>")


# 過去データ(2020-04〜2023-09)での事前に固定した確かめ直しの結果(phase25 D 中8、reports/phase25_logs/hist_recheck.json)
ADJ_PAST_CHECK = {"R1": "過去(2020〜2023)では確認できない: 同じ向き +3.3%、区間が0を含む",
                  "R2": "過去(2020〜2023)では確認できない: 同じ向き +2.2%、区間が0を含む",
                  "R3": "「今は」の規則のため過去では確かめない(前向きの確認のみ)"}


def jockey_adj_section(adj, probs) -> str:
    """騎手補正(参考、phase25 A)。対象の馬が無いレースでは何も出さない。"""
    if not adj:
        return ""
    if not adj["applied"]:
        return ""  # 対象の馬が無い(使わなかった理由の行は出さない、phase34)
    lines = []
    for x in adj["applied"]:
        what = "勝率" if x["metric"] == "win" else "3着内率"
        cap = "(上限)" if x["capped"] else ""
        # phase25 の決まり(過去では確認できないことを表示)は、短いタグで残す。詳しい文は title に
        past = ADJ_PAST_CHECK.get(x["rule"], "")
        ptag = f" <span class='tag skip' title='{e(past)}'>過去では確認できない</span>" if past.startswith("過去") else ""
        lines.append(f"<div>{e(x['name'] or x['horse'])} <span class='note'>{e(x['label'])}</span>: {what} {pct(x['before'])} → <b>{pct(x['after'])}</b>{cap}{ptag}</div>")
    note = ""
    if adj["honmei_after"] != adj["honmei_before"]:
        name = probs.get(adj["honmei_after"], {}).get("name", adj["honmei_after"])
        note = f"<div class='warn'>騎手補正を入れた場合の本命: {e(name)}</div>"
    final = adj.get("odds_note", "") and str(adj["odds_note"]).startswith("final_odds")
    tag = " <span class='tag skip' title='一括の予想のため、人気の区分にレース後の確定オッズを使用'>確定オッズ</span>" if final else ""
    return "<div class='card'><b>騎手補正(参考・買い目/判定には使っていない)</b>" + tag + "".join(lines) + note + "</div>"


def index_page(by_date: dict, fresh, status_html: str = "") -> str:
    rows = []
    for date in sorted(by_date, reverse=True):
        rs = by_date[date]
        buys = sum(1 for r in rs if r["a1"] and r["a1"][0]["verdict"] == "買い")
        smalls = sum(1 for r in rs if r["a1"] and r["a1"][0]["verdict"] == "少額")
        done = sum(1 for r in rs if r["res"]["done"])
        tracks = "・".join(dict.fromkeys(r["track"] for r in sorted(rs, key=lambda x: x["tcode"])))
        rows.append(f"<tr><td><a href='day_{date.replace('-', '')}.html'>{e(date)}</a></td><td>{e(tracks)}</td><td class='num'>{len(rs)}</td>"
                    f"<td class='num'>{buys}{f'(少額 {smalls})' if smalls else ''}</td><td class='num'>{done}/{len(rs)}</td></tr>")
    body = (status_html + "<h1>開催日</h1><div class='card scroll'><table><tr><th>開催日</th><th>場</th><th>レース</th><th>A1の「買い」</th>"
            f"<th>結果の取り込み</th></tr>{''.join(rows)}</table></div>")
    return page("競馬AI 予想", body, fresh)


def results_page(conn, fresh) -> str:
    def ci(c, days):
        if c is None:
            return "開催日が少ないため未計算" if days is not None and days < 2 else "—"
        return f"{c[0] * 100:+.1f}% 〜 {c[1] * 100:+.1f}%"
    weeks = max(0, (datetime.now(JST).date() - _date.fromisoformat(CONFIRM_FROM)).days // 7 + 1)
    blocks = [f"<h1>成績(途中経過・判定前)</h1><p class='sub'>進み具合: <b>{min(weeks, CONFIRM_WEEKS)}/{CONFIRM_WEEKS}週目</b>"
              "(判定は11月28日ごろ。主指標 = 一括の予想の本命の複勝的中 − 1番人気の複勝的中)</p>"]
    for kind, label in KINDS:
        trs, verdicts = [], ""
        for source, name in (("batch", "主指標(一括)"), ("pre_race", "副指標(発走前)"), ("auto", "参考(自動の発走前、判定には使わない)")):
            r = evaluate_predictions(conn, kind, CONFIRM_FROM, source=source)
            d = r["paired_diff_honmei_minus_favorite"]
            trs.append(f"<tr><td>{name}</td><td class='num'><b>{r['races_evaluated']}</b>({r['race_days']}日)</td>"
                       f"<td class='num'>{pct(r['honmei_place_rate'])}</td><td class='num'>{pct(r['favorite_place_rate'])}</td>"
                       f"<td class='num'>{'—' if d is None else f'{d * 100:+.1f}%'}</td><td>{ci(r['paired_diff_ci95'], None)}</td>"
                       f"<td>{ci(r['paired_diff_ci95_day_block(参考)'], r['race_days'])}</td><td class='num'>{pct(r['plan_hit_rate'])}</td>"
                       f"<td class='num'>{r['pending']}</td><td class='num'>{r['honmei_scratched_excluded']}</td></tr>")
            if source == "batch" and r["by_verdict"]:
                verdicts = "、".join(f"{e(v)} {x['races']}R(本命の複勝 {pct(x['honmei_place_hits'] / x['races'] if x['races'] else None)}・"
                                     f"買い目A {pct(x['plan_hits'] / x['races'] if x['races'] else None)})" for v, x in r["by_verdict"].items())
        ag = honmei_agreement(conn, kind, CONFIRM_FROM)
        ag_auto = honmei_agreement(conn, kind, CONFIRM_FROM, source="auto")
        blocks.append(f"<h2>{label}</h2><div class='card scroll'><table><tr><th></th><th>レース</th><th>本命の複勝率</th><th>1番人気の複勝率</th>"
                      "<th>差</th><th>95%区間</th><th>95%区間(開催日ブロック)</th><th>買い目Aの的中率</th><th>結果待ち</th><th>本命取消で除外</th></tr>"
                      f"{''.join(trs)}</table>"
                      f"<p class='note'>判定ごとの内訳(一括): {verdicts or '—'}</p>"
                      f"<p class='note'>発走前と一括の両方があるレース: {ag['races_with_both']}R、本命が一致 {pct(ag['share'])}</p>"
                      f"<p class='note'>自動の発走前と一括の両方があるレース(参考): {ag_auto['races_with_both']}R、本命が一致 {pct(ag_auto['share'])}</p></div>")
    return page("成績", "".join(blocks), fresh)


def guide_page(rules: dict, fresh) -> str:
    def cut(prof):
        r = rules.get(prof)
        if not r:
            return "確認できない"
        g = r.get("grade_cutoffs") or []
        return (f"見送りの基準 {pct(r.get('skip_cutoff'))} / 信頼度の下限 " + " ".join(f"{s} {pct(c)}" for s, c in zip("SABC", g)))
    body = f"""<h1>予想の見方</h1>
<div class='card'><b>3着内率</b>: このレースを100回走ったら何回3着以内に入るか、というモデルの推定。勝率 ≦ 連対率 ≦ 3着内率で、全馬の合計はそれぞれ1・2・3。</div>
<div class='card'><b>印</b>: ◎○▲△△ は3着内率の順(人気順ではありません)。本命の予想は A1、v2 は比較用(確認期間で採用を判定中)。「本命が違う」はどちらが正しいかを示すものではありません。</div>
<div class='card'><b>判定(買い/少額/見送り)と信頼度</b><br>
1. 次のどれかなら「見送り」(信頼度D): 2歳戦・新馬戦、情報不足(開催日・馬番が不明、5頭未満)、自信スコアが基準未満。<br>
2. 過去の成績がない馬が半分以上なら「少額」。<br>3. どれにも当たらなければ「買い」。自信スコアで信頼度 S〜C。<br>
自信スコア = 本命が複勝に入る確率(8頭以上は3着内率、7頭以下は連対率)。<br>
A1: {e(cut('A1'))}<br>v2: {e(cut('v2'))}<br>
<span class='note'>基準は過去のレースの自信スコアの分布から事前に決めた値。オッズ(人気とのズレ・期待値)は判定に使いません。見送りのレースの買い目は参考です。</span></div>
<div class='card'><b>買い目A</b>: 的中率を優先した少ない点数の組み合わせ。推定的中率はモデルの値で、保証ではありません。結果が出たら各点に「的中/外れ」を表示します。</div>
<div class='card'><b>危険な人気馬(参考)</b>: {e(DANGER_TITLE)}。前走は芝・ダートの平地のレース(新馬戦を除く、5頭以上)の直近の1走。人気は発走前のオッズ(一括の予想は確定オッズ、発走前でオッズが無い予想は判定しない)。買い目・判定には使っていません(reports/phase32・34)。</div>
<div class='card'><b>展開予想</b>: 過去の位置取りから並べた隊列。3角の順位相関は約0.46、先頭の的中は約26%。ペースはほぼ予想できないため、自動では予想しません。</div>
<div class='card'><b>表示している予想</b>: 「発走前」= 発走前に作った予想。「自動」= 自動で作った発走前の予想(朝の版と発走30分前の版。オッズは netkeiba。成績の判定には使わない)。「一括」= 結果の取り込み後に作った予想(レース前には見られなかった)。成績は事前登録どおり一括の予想で数えます。人気は中間オッズの時点の単勝オッズの順で、前日のオッズなら「前日」と表示します。</div>"""
    return page("予想の見方", body, fresh)


STATUS_FILE = ROOT / "logs" / "live_launcher_status.json"


def status_section(path: Path = STATUS_FILE) -> str:
    """自動の運用の状態(phase59 7章)。live_launcher が書く。無ければ何も出さない。"""
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    rows = "".join(f"<tr><td>{e(k)}</td><td>{e(v.get('last_ok') or '—')}</td><td>{e(v.get('last_result') or '')}</td></tr>"
                   for k, v in sorted((st.get("jobs") or {}).items()))
    warn = "".join(f"<div class='warn'>{e(w)}</div>" for w in st.get("warnings") or [])
    return (f"<div class='card'><b>自動の更新の状態</b> <span class='note'>{e(st.get('updated_at') or '')} 時点</span>{warn}"
            f"<div class='scroll'><table><tr><th>処理</th><th>最後の成功</th><th>最後の結果</th></tr>{rows}</table></div>"
            f"<div class='note'>{e(st.get('budgets') or '')}</div></div>")


def swap_in(new: Path, out: Path, tries: int = 3, sleep=time.sleep) -> bool:
    """site_new を site と入れ替える(書きかけのページを見せない、phase59 7章)。失敗したら前の版を残す。"""
    old = out.parent / "site_old"
    for i in range(tries):
        try:
            if old.exists():
                shutil.rmtree(old)
            if out.exists():
                out.rename(old)
            new.rename(out)
            shutil.rmtree(old, ignore_errors=True)
            return True
        except OSError:
            if not out.exists() and old.exists():
                old.rename(out)  # 前の版に戻す
            sleep(2 * (i + 1))
    return False


def main() -> int:
    viz = ROOT / "viz"
    new = viz / "site_new"
    stats = build(ROOT / "keiba.db", new, viz, nar_db=ROOT / "keiba_nar.db", status_html=status_section())
    ok = swap_in(new, viz / "site")
    print(json.dumps({**stats, "swapped": ok}, ensure_ascii=False), "→", viz / "site" / "index.html")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
