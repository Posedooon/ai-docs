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
from keiba_ai.tracking import AUTO_FLAG, PRE_RACE_FLAGS, evaluate_predictions, honmei_agreement, select_predictions  # noqa: E402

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

# 暗い色を基本にする(UI 仕様 v1 10章、phase62)。色だけで意味を出さず、文字・記号を併記する
CSS = """
:root{color-scheme:dark;--bg:#0b1117;--card:#141f29;--ink:#edf3f6;--sub:#92a1ad;--line:#2a3945;--accent:#83c9ff;--lime:#c5f36b;
--buy:#ffcc75;--buybg:#3a2c12;--small:#c9b2ff;--smallbg:#2a2140;--hit:#c5f36b;--hitbg:#24361a;--miss:#92a1ad;--warn:#ff858a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 system-ui,-apple-system,"Segoe UI","Hiragino Sans","Yu Gothic UI",sans-serif}
header{background:var(--card);border-bottom:1px solid var(--line);padding:12px 16px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header b{font-size:17px;color:var(--lime)}header a{color:var(--accent);text-decoration:none;font-size:14px}
main{max-width:1000px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:8px 0 4px}h2{font-size:16px;margin:24px 0 8px}h3{font-size:14px;margin:16px 0 6px}.sub{color:var(--sub);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:10px 0}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{color:var(--sub);font-weight:600;font-size:12px}th.sort{cursor:pointer;text-decoration:underline dotted}td.num{text-align:right;font-variant-numeric:tabular-nums}
.scroll{overflow-x:auto}a{color:var(--accent)}
details{margin:4px 0;font-size:14px}summary{cursor:pointer;color:var(--accent)}details>div{padding-left:14px}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.buy{background:var(--buybg);color:var(--buy);border-color:transparent;font-weight:700}.small{background:var(--smallbg);color:var(--small);border-color:transparent;font-weight:700}
.skip{color:var(--sub)}.hit{background:var(--hitbg);color:var(--hit);border-color:transparent;font-weight:700}.miss{color:var(--miss)}
.mark{font-weight:700;width:1.6em}.bar{height:6px;background:var(--accent);border-radius:3px;opacity:.75}
.waku{display:inline-block;min-width:1.7em;text-align:center;border-radius:4px;border:1px solid #ffffff88;font-weight:700;font-size:13px}
.note{font-size:12px;color:var(--sub)}.warn{color:var(--warn)}.muted{opacity:.6}
.nav{display:flex;justify-content:space-between;gap:8px;font-size:14px;margin:4px 0 8px}
main{padding-bottom:32px}.tag.warn{border-color:var(--warn)}
h2 .tag,.card .tag{vertical-align:1px}.links{display:flex;gap:12px;flex-wrap:wrap;font-size:14px;margin:4px 0}
.st{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line);white-space:nowrap}
.st-hit{background:var(--hitbg);color:var(--hit);border-color:transparent;font-weight:700}.st-miss{color:var(--miss)}
.st-wait{color:var(--accent)}.st-warn{color:var(--warn);border-color:var(--warn)}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;font-size:14px}
.filters select,.filters label{background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:4px 6px;font:inherit;font-size:14px}
.filters select{max-width:100%}
.rc{display:grid;grid-template-columns:3.6em minmax(0,1fr) auto;gap:10px;align-items:start;padding:10px 4px;border-bottom:1px solid var(--line);color:var(--ink);text-decoration:none}
.rc:last-child{border-bottom:0}.rc .tm{color:var(--sub);font-size:13px;text-align:center;padding-top:2px}.rc .sd{text-align:right;display:flex;flex-direction:column;gap:4px;align-items:flex-end}
.rc b{color:var(--ink)}.empty{color:var(--sub);font-size:14px;margin:6px 4px}.marks{font-size:13px}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px}.summary div{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.summary strong{display:block;font-size:22px;color:var(--lime)}
[hidden]{display:none!important}
"""

SORT_JS = """<script>
document.querySelectorAll('table[data-sortable]').forEach(t=>{t.querySelectorAll('th[data-k]').forEach(th=>{th.classList.add('sort');
th.addEventListener('click',()=>{const k=+th.dataset.k,rows=[...t.querySelectorAll('tr')].slice(1);const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';
const v=r=>{const c=r.children[k];const s=c?(c.dataset.v??c.textContent):'';const n=parseFloat(s);return isNaN(n)?s:n};
rows.sort((a,b)=>{const x=v(a),y=v(b);return (x>y?1:x<y?-1:0)*(asc?1:-1)});rows.forEach(r=>t.appendChild(r));});});});
</script>"""


NAV_CENTRAL = '<a href="index.html">トップ</a><a href="nar_index.html">地方</a><a href="results.html">成績</a><a href="guide.html">予想の見方</a>'
# netkeiba のレースのページ(UI 仕様 4.4)。keiba_ai.cli・keiba_ai.nar の定数の写し(cli を読み込むと重いため。同じことをテストで確かめる)
NETKEIBA_JRA = {"shutuba": "https://race.netkeiba.com/race/shutuba.html?race_id={race_id}",
                "result": "https://race.netkeiba.com/race/result.html?race_id={race_id}"}
NETKEIBA_NAR = {"shutuba": "https://nar.netkeiba.com/race/shutuba.html?race_id={race_id}",
                "result": "https://nar.netkeiba.com/race/result.html?race_id={race_id}"}
MARKS = ("◎", "○", "▲", "△", "☆")  # 3着内率の順の1〜5位(UI 仕様 5.4)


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
    return f"<span class='waku' style='background:{bg};color:{fg}' title='{int(frame)}枠'>{int(frame)}</span>"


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
    # scratched: 取消・除外 = 着順なし・単勝オッズなし(tracking.evaluate_predictions と同じ)。競走中止(着順なし・オッズあり)は含めない
    by_name = {n: {"id": h, "num": num, "finish": fp, "odds": o, "name": n, "scratched": fp is None and not o}
               for h, n, num, fp, o in ents}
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
    out, source, _reason, _unknown = danger_check(row, idx)
    return out, source


def danger_check(row, idx: X1Index | None) -> tuple[dict, str | None, str | None, int]:
    """danger_horses の本体。判定できないときの理由(UI 仕様 8.1 の表示用)と、1〜5番人気で前走を確認できない馬の数も返す。
    判定の決まりは phase34 のまま(理由を返すだけ)。"""
    if idx is None:
        return {}, None, "前走の記録を読めない", 0
    if not row["a1"]:
        return {}, None, "A1 の予想がない", 0
    p, src = row["a1"]
    probs = json.loads(p["probs_json"])
    surf, cond_ok = row["surface"], row["eligible"]
    if surf not in ("芝", "ダート"):
        return {}, None, "芝・ダートの平地のレースではない", 0
    if not cond_ok:
        return {}, None, "新馬戦は対象外", 0
    if len(probs) < 5:
        return {}, None, "5頭未満", 0
    if src in ("pre", "auto"):  # 自動の発走前の予想も、その時点のオッズで判定する(確定オッズを使わない)
        odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
        source = "pre"
    else:
        odds = {v["name"]: v["odds"] for v in row["res"]["by_name"].values() if v["odds"]}
        source = "final"
    if not odds:
        return {}, None, ("発走前のオッズがない" if source == "pre" else "確定オッズがない"), 0
    pop = popularity(odds)
    out, unknown = {}, 0
    for k, v in probs.items():
        r = pop.get(v["name"])
        if r is None or r > 5:
            continue
        prev = idx.prev_surface(k, row["date"])
        if prev is None:
            unknown += 1
        elif prev != surf:
            out[k] = (prev, surf)
    return out, source, None, unknown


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
    """1点の表示用の文字列(馬番と馬名)と、結果が出ていれば的中/外れ/払戻額/返還/照合できない。
    照合に使う馬番は entries からだけ取る(展開アニメーションの馬番では照合しない、phase62 1.1)。"""
    labels, found, refund = [], [], False
    for h in horses:
        name = probs.get(h, {}).get("name", h)
        labels.append(f"{horse_num(meta, res, h, name) or '?'} {name}")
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
    return {"type": bet_type, "text": sep.join(labels), "p": prob, "hit": hit, "yen": yen, "unknown": unknown,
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
            body = "".join(f"<div>{e(b['text'])} <span class='note'>推定 {pct(b['p'])}</span> {hit_tag(b)}</div>" for b in lines)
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


# --- ページ -------------------------------------------------------------------------------------


OUT_NAMES = ("site", "site_new")
JRA_LIVE_DIR = ROOT / "logs" / "jra_live"
LAUNCHER_DIR = ROOT / "logs" / "live_launcher"
TOP_DAYS = 7  # トップの一覧に載せる直近の開催日の数(それより前は開催日の表から。phase62 1章)


def pre_race_history(conn, kind: str) -> dict[str, list]:
    """発走前の予想(select_predictions の pre_race・auto と同じ条件)を、レースごとに古い順で全部(phase62 1章 6.1)。
    最初 = 先頭、最終 = 末尾(= pick_shown が選ぶ予想)。記録は追記だけなので、最初の予想も残っている。"""
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM predictions WHERE model_kind=? AND pre_race_flag IN (?, ?, ?) "
                        "AND COALESCE(odds_status, '') != 'final' ORDER BY predicted_at, prediction_id",
                        (kind, *PRE_RACE_FLAGS, AUTO_FLAG)).fetchall()
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["race_id"], []).append(r)
    return out


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_post_times(day: str, d: Path | None = None) -> dict[str, str]:
    """中央の発走時刻(jra_live.post_times と同じ順: posts_<日>.json → <日>.jsonl の後の記録)。
    書き込み中に読むことがあるので、壊れた行・空の値は飛ばす。"""
    d = d or JRA_LIVE_DIR
    posts = _read_json(d / f"posts_{day}.json")
    out = {k: v for k, v in (posts if isinstance(posts, dict) else {}).items() if isinstance(v, str) and len(v) >= 16}
    try:
        lines = (d / f"{day}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for x in lines:
        try:
            r = json.loads(x)
        except ValueError:
            continue
        pt = r.get("post_time") if isinstance(r, dict) else None
        if isinstance(pt, str) and len(pt) >= 16 and r.get("race_id"):
            out[r["race_id"]] = pt
    return out


def jra_schedule(day: str, d: Path | None = None) -> int | None:
    """live_launcher が確かめた中央の開催(None = 確認できない / 0 = 開催なし / n = レース数)。"""
    st = _read_json((d or LAUNCHER_DIR) / f"state_{day}.json")
    n = st.get("jra_races") if isinstance(st, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) else None


def _after(a: str | None, b: str | None) -> bool:
    """時刻 a が b 以後か(どちらか分からなければ False)。"""
    try:
        return datetime.fromisoformat(a) >= datetime.fromisoformat(b)
    except (TypeError, ValueError):
        return False


def is_recommended(row) -> bool:
    """おすすめ(UI 仕様 3.1): A1 の発走前の予想(手・自動)の判定が「買い」「少額」。一括の予想(レース後に作成)と、
    発走時刻より後に作った予想は入れない(phase62 1章)。"""
    item = row["a1"]
    return bool(item and item[1] in ("pre", "auto") and item[0]["verdict"] in ("買い", "少額") and not row.get("post_hoc"))


def pick_shown(pre, auto, bat):
    """表示する予想(phase59 7章): 発走前のもの(手 pre・自動 auto、確定オッズを除く)のうち predicted_at が最新、なければ一括。"""
    cands = [(p["predicted_at"], src, p) for p, src in ((pre, "pre"), (auto, "auto")) if p is not None]
    if cands:
        _t, src, p = max(cands, key=lambda x: x[0])
        return p, src
    return bat, "batch"


def build(db_path: Path, out: Path, viz: Path, nar_db: Path | None = None, status_html: str = "",
          now: datetime | None = None) -> dict:
    now = now or datetime.now(JST)
    today = now.date().isoformat()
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
    hist = pre_race_history(conn, "a1:general")
    posts: dict[str, dict] = {}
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
        row["danger"], row["danger_src"], row["danger_reason"], row["danger_unknown"] = danger_check(row, x1)
        h = hist.get(rid, [])
        row["first"], row["final"] = (h[0], h[-1]) if h else (None, None)
        if row["date"] not in posts:
            posts[row["date"]] = load_post_times(row["date"]) if row["date"] != "日付不明" else {}
        row["post_time"] = posts[row["date"]].get(rid)
        row["post_hoc"] = bool(a1 and a1[1] in ("pre", "auto") and _after(a1[0]["predicted_at"], row["post_time"]))
        row["state"] = jra_state(row, today)
        row["stats"] = stats_records(row, today)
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
    # 地方(phase51 6章): 例外は受け止めて中央の生成は続ける(地方の一覧ページにエラーを出す)。トップの地方の一覧のため先に作る
    try:
        import site_nar
        nar_stats = site_nar.build_nar(nar_db, out, today=today)
    except Exception as exc:  # noqa: BLE001
        nar_stats = {"error": f"{type(exc).__name__}: {exc}"}
        (out / "nar_index.html").write_text(page("地方の予想", f"<h1>地方の予想</h1><div class='card warn'>地方のページを作れませんでした: "
                                                 f"{e(nar_stats['error'])}</div>"), encoding="utf-8")
    nar_cards = nar_stats.pop("cards", [])
    (out / "index.html").write_text(index_page(by_date, fresh, status_html, nar_cards=nar_cards, nar_error=nar_stats.get("error"),
                                               now=now, summary_html=top_summary(rows_all)), encoding="utf-8")
    (out / "results.html").write_text(results_page(conn, fresh, rows_all), encoding="utf-8")
    (out / "guide.html").write_text(guide_page(rules, fresh), encoding="utf-8")
    return {"races": len(rows_all), "pages": len(list(out.glob("*.html"))), "days": len(by_date), "nar": nar_stats}


STATS_SOURCES = {"batch": "一括の予想(レース後に作成。発走前には見られなかった)",
                 "shown": "表示した予想(発走前・手動と自動の新しい方)"}


def stats_records(row, today: str) -> dict:
    """5.4 の印の買い目の判定(site_stats)を、一括の予想と表示した予想(発走前)のそれぞれで。phase62 2章。
    表示した予想は、発走前のもの(手・自動)で発走時刻より後に作っていないものだけ。"""
    import site_stats

    res = row["res"]
    pending = row["date"] != "日付不明" and row["date"] >= today
    out = {}
    cands = {"batch": row["batch_a1"],
             "shown": row["a1"][0] if row["a1"] and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc") else None}
    for src, p in cands.items():
        probs = json.loads(p["probs_json"]) if p is not None else {}
        if not probs:
            continue

        def lookup(k, probs=probs):
            v = finish_of(res, k, probs.get(k, {}).get("name"))
            return {"num": v["num"], "scratched": v["scratched"]} if v else None
        out[src] = {"rid": row["rid"], "date": row["date"], "track": row["track"], "verdict": p["verdict"] or "不明",
                    "types": site_stats.race_record(probs, lookup, res["done"], pending, res["pay_keys"])}
    return out


def _st(key: str, label: str, cls: str = "", note: str = "") -> dict:
    return {"key": key, "label": label, "cls": cls, "note": note}


def state_tag(st: dict) -> str:
    note = f" <span class='note'>{e(st['note'])}</span>" if st.get("note") else ""
    return f"<span class='st {st['cls']}'>{e(st['label'])}</span>{note}"


def jra_state(row, today: str) -> dict:
    """結果状態(UI 仕様 6.3、phase62 1.1)。上から順に最初に当たったもの。的中・不的中は本線の買い目(買い目A)で決める。"""
    if row["date"] == "日付不明":
        return _st("日付不明", "? 日付不明", "st-warn")
    res = row["res"]
    if not res["done"]:
        if row["date"] >= today:
            return _st("結果待ち", "… 結果待ち", "st-wait")
        return _st("結果未取得", "? 結果未取得", "st-warn")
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


def netkeiba_link(rid: str, done: bool, nar: bool = False) -> str:
    """netkeiba のレースのページへのリンク(UI 仕様 4.4)。結果の前は出馬表、後は結果のページ。レースのページだけに置く。"""
    urls = NETKEIBA_NAR if nar else NETKEIBA_JRA
    url, label = (urls["result"], "netkeiba の結果") if done else (urls["shutuba"], "netkeiba の出馬表")
    return (f"<a href='{e(url.format(race_id=rid))}' target='_blank' rel='noopener noreferrer' referrerpolicy='no-referrer'>"
            f"{label} ↗</a>")


def race_nav(prev_r, next_r, day_href: str, day_label: str, prefix: str = "race_") -> str:
    """前後のレース(同じ日・同じ場で、予想のページがあるレースだけ)。端では「最初のレース」「最後のレース」。"""
    left = f"<a href='{prefix}{prev_r['rid']}.html'>← {prev_r['r']}R</a>" if prev_r else "<span class='note'>最初のレース</span>"
    right = f"<a href='{prefix}{next_r['rid']}.html'>{next_r['r']}R →</a>" if next_r else "<span class='note'>最後のレース</span>"
    return f"<div class='nav'>{left}<a href='{day_href}'>{e(day_label)} の一覧</a>{right}</div>"


def hm_label(t: str | None) -> str:
    return f"{t[5:7]}/{t[8:10]} {t[11:16]}" if t and len(t) >= 16 else "時点不明"


def ordered_probs(probs: dict) -> list:
    """全馬の表・印の並び(3着内率の高い順。今までと同じ)。"""
    return sorted(probs.items(), key=lambda kv: -(kv[1]["top3"] or 0))


def tie_flags(order: list) -> list[bool]:
    """隣の順位と 3着内率が同じ値か(印に「同率」と出す。並びは決め直さない)。"""
    vals = [v.get("top3") for _, v in order]
    return [vals[i] is not None and ((i > 0 and vals[i - 1] == vals[i]) or (i + 1 < len(vals) and vals[i + 1] == vals[i]))
            for i in range(len(vals))]


def focus_card(row, p1: dict, adj_keys: set) -> str:
    """本命・注目馬(◎○▲△☆)と判定(UI 仕様 4.1 の1番目)。"""
    m, res, a1 = row["meta"], row["res"], row["a1"]
    if not p1:
        return "<div class='card'><b>本命・注目馬</b> <span class='note'>A1 の予想なし</span></div>"
    order = ordered_probs(p1)
    ties = tie_flags(order)
    danger = row.get("danger") or {}
    items = []
    for i, (k, v) in enumerate(order[:len(MARKS)]):
        hm = m["horses"].get(v["name"], {})
        tags = (" <span class='tag warn'>⚠ 危険な人気馬(参考)</span>" if k in danger else "") + \
               (" <span class='tag'>騎手補正(参考)</span>" if k in adj_keys else "")
        items.append(f"<div><b class='mark'>{MARKS[i]}</b>{waku(hm.get('frame'))} <b>{e(str(horse_num(m, res, k, v['name']) or '?'))}</b> "
                     f"{e(v['name'])} <span class='note'>3着内率 {pct(v.get('top3'))}{'(同率)' if ties[i] else ''}</span>{tags}</div>")
    p = a1[0]
    head = f"<b>本命・注目馬</b> {verdict_tag(p)} {src_mark(a1)}"
    return f"<div class='card'>{head}{''.join(items)}</div>"


def marks_card(row, p1: dict, adj) -> str:
    """分析マーク(UI 仕様 4.1 の2番目・8.1): 危険な人気馬・騎手補正。無ければ「該当なし」、判定の条件に当たらなければ「判定できない」。"""
    m, res = row["meta"], row["res"]
    danger = row.get("danger") or {}
    if danger:
        items = "、".join(f"{horse_num(m, res, k, p1[k]['name']) or '?'}番 {e(p1[k]['name'])}(前走 {e(a)}→{e(b)})"
                         for k, (a, b) in danger.items() if k in p1)
        fin = "・確定オッズの人気" if row.get("danger_src") == "final" else ""
        dline = f"<div class='warn' title='{e(DANGER_TITLE)}'>危険な人気馬(参考・買い目/判定には使っていない{fin}): {items}</div>"
    elif row.get("danger_reason"):
        dline = f"<div>危険な人気馬: <span class='note'>判定できない({e(row['danger_reason'])})</span></div>"
    else:
        n = row.get("danger_unknown") or 0
        dline = "<div>危険な人気馬: 該当なし" + (f" <span class='note'>(1〜5番人気のうち {n}頭は前走を確認できない)</span>" if n else "") + "</div>"
    if row["a1"] is None:
        jline = "<div>騎手補正: <span class='note'>A1 の予想なし</span></div>"
    elif adj and adj.get("applied"):
        jline = jockey_adj_section(adj, p1)
    elif adj and adj.get("skipped"):
        jline = "<div>騎手補正: <span class='note'>判定できない(人気を確認できない)</span></div>"
    else:
        jline = "<div>騎手補正: 該当なし <span class='note'>(または計算できず)</span></div>"
    return f"<div class='card'><b>分析マーク</b>{dline}{jline}</div>"


def main_bets_card(p, p1: dict, m: dict, res: dict) -> str:
    """本線の買い目(買い目A)。券種・組み合わせ・点数・購入想定額(1点100円、UI 仕様 4.2)。見送りは金額を付けない。"""
    if p is None:
        return ""
    bets = bet_lines(p, p1, m, res)
    if not bets:
        return "<div class='card'><b>本線の買い目(買い目A)</b> <span class='note'>なし</span></div>"
    skip = p["verdict"] not in ("買い", "少額")
    lines = "".join(f"<div>{e(b['type'])} {e(b['text'])} <span class='note'>推定 {pct(b['p'])}</span> {hit_tag(b)}</div>" for b in bets)
    if skip:
        return (f"<div class='card muted'><b>本線の買い目(買い目A)</b> <span class=\"tag skip\">見送りのため参考(買い目の対象外)</span>"
                f"{lines}</div>")
    by_type: dict[str, int] = {}
    for b in bets:
        by_type[b["type"]] = by_type.get(b["type"], 0) + 1
    count = "・".join(f"{e(t)} {n}点" for t, n in by_type.items())
    return (f"<div class='card'><b>本線の買い目(買い目A)</b> <span class='note'>{count} / 計 {len(bets)}点・購入想定額 "
            f"{len(bets) * 100:,}円(1点100円)</span>{lines}</div>")


def history_card(row) -> str:
    """最初と最終の予想(UI 仕様 6.1・6.2、phase62 1章)。記録の値をそのまま出す(作り直さない)。"""
    first, final = row.get("first"), row.get("final")
    if final is None:
        return ("<div class='card'><b>予想の履歴</b><div class='note'>発走前の予想の記録なし"
                + ("(一括の予想だけ。レース後に作成)" if row.get("batch_a1") is not None else "") + "</div></div>")

    def marks(p):
        order = ordered_probs(json.loads(p["probs_json"]))[:3]
        return " ".join(f"{MARKS[i]}{v['name']}" for i, (_, v) in enumerate(order))

    def label(p):
        kind = "自動" if p["pre_race_flag"] == AUTO_FLAG else "発走前"
        return f"{hm_label(p['predicted_at'])}({kind})"
    if first["prediction_id"] == final["prediction_id"]:
        body = f"<div>{e(label(final))}: {e(marks(final))}</div><div class='note'>発走前の予想の記録は1件(最初と最終が同じ)</div>"
    else:
        changed = marks(first) != marks(final)
        body = (f"<div>最初 {e(label(first))}: {e(marks(first))}</div><div>最終 {e(label(final))}: {e(marks(final))}</div>"
                f"<div class='note'>{'◎○▲が変わった' if changed else '◎○▲は同じ'}</div>")
    warn = "<div class='warn'>最終の予想は発走時刻より後に作った(発走前の予想ではない)</div>" if row.get("post_hoc") else ""
    return f"<div class='card'><b>予想の履歴</b>{body}{warn}</div>"


def info_card(row, odds: dict) -> str:
    """補足(UI 仕様 4.1 の7番目・9章): 予想・オッズ・発走の時刻と、確認できない情報。"""
    a1, m = row["a1"], row["meta"]
    items, missing = [], []
    if a1:
        items.append(f"表示している予想: {e(src_note(a1))}")
        if odds:
            items.append(f"オッズの時点: {e(odds_time(a1[0], row['date']))}")
        else:
            missing.append("発走前のオッズ" if a1[1] in ("pre", "auto") else "オッズ")
        scr = json.loads(a1[0]["scratched_json"]) if a1[0]["scratched_json"] else []
        if scr:
            items.append(f"<span class='warn'>取消・除外として予想から外した馬: {e('、'.join(scr))}</span>")
    items.append(f"発走時刻: {e(row['post_time'][11:16])}" if row.get("post_time") else "発走時刻: 確認できない")
    if not m["horses"] or not any(h.get("frame") for h in m["horses"].values()):
        missing.append("枠番")
    if not row["res"]["done"]:
        missing.append("結果(" + ("結果待ち" if row["state"]["key"] == "結果待ち" else "未取得") + ")")
    if missing:
        items.append("確認できない情報: " + "、".join(missing))
    return "<div class='card note'><b>補足</b><br>" + "<br>".join(items) + "</div>"


def mark_bets_section(row) -> str:
    """印の買い目(仕様 5.4 の集計用の固定ルール)の答え合わせ。推奨ではないので、結果の後の振り返りにだけ出す(phase62 中7)。
    使う予想は成績の「表示した予想」と同じ(発走前の予想が無ければ一括の予想)。"""
    import site_stats

    stats = row.get("stats") or {}
    src = "shown" if "shown" in stats else "batch" if "batch" in stats else None
    if src is None:
        return ""
    lines = []
    for bt in site_stats.TYPES:
        x = stats[src]["types"][bt]
        if x["status"] != site_stats.OK:
            lines.append(f"<div>{e(bt)}: <span class='note'>集計から外す({e(x['status'])})</span></div>")
            continue
        sep = "→" if bt == "3連単" else "-"
        pts = " ".join(sep.join(map(str, b["nums"])) + (f"(的中 {b['payout']:,}円)" if b["payout"] else "") for b in x["bets"])
        lines.append(f"<div>{e(bt)} {x['points']}点・{x['stake']:,}円 → 払戻 {x['payout']:,}円 "
                     f"{'<span class=\"tag hit\">的中</span>' if x['hit'] else '<span class=\"tag miss\">外れ</span>'}"
                     f"<div class='note'>{e(pts)}</div></div>")
    return (f"<details class='card'><summary>印の買い目の答え合わせ(仕様 5.4 の集計用の固定ルール・推奨ではない)</summary>"
            f"<div class='note'>{e(STATS_SOURCES[src])}の印 ◎○▲△☆ から作った買い目(1点100円)。成績のページの回収率はこれを足したもの</div>"
            f"{''.join(lines)}</details>")


def race_page(row, rules, prev_r, next_r, fresh) -> str:
    """レースのページ(UI 仕様 4.1 の順、phase62 1章): 本命・注目馬 → 分析マーク → 本線の買い目 → 押さえ・穴目 → 理由と詳しい分析
    → 全馬の表 → 補足・予想の履歴 → 結果・振り返り。"""
    m, res = row["meta"], row["res"]
    a1, v2 = row["a1"], row["v2"]
    p1 = json.loads(a1[0]["probs_json"]) if a1 else {}
    p2 = json.loads(v2[0]["probs_json"]) if v2 else {}
    name_v2 = {v["name"]: v for v in p2.values()}
    odds = json.loads(a1[0]["odds_json"]) if a1 and a1[0]["odds_json"] else {}
    nav = race_nav(prev_r, next_r, f"day_{row['date'].replace('-', '')}.html", row["date"])
    post = f" ・ {e(row['post_time'][11:16])}発走" if row.get("post_time") else ""
    head = [nav, f"<p class='sub'>{e(row['track'])} {row['r']}R{post} ・ {e(m['course'] or '')} ・ "
                 f"{e(str(m['head_count']) + '頭' if m['head_count'] else '')}</p>",
            f"<h1>{e(m['name'] or row['rid'])}</h1>"]
    if m["conditions"]:
        head.append(f"<p class='note'>{e(m['conditions'])}</p>")
    head.append(f"<div class='links'>{state_tag(row['state'])}{netkeiba_link(row['rid'], res['done'])}</div>")
    adj = json.loads(a1[0]["jockey_adj_json"]) if a1 and "jockey_adj_json" in a1[0].keys() and a1[0]["jockey_adj_json"] else None
    adj_keys = {x["horse"] for x in adj["applied"]} if adj else set()
    body = [focus_card(row, p1, adj_keys), marks_card(row, p1, adj)]
    if a1:
        p = a1[0]
        body.append(main_bets_card(p, p1, m, res))
        raw_b = p["plan_b_json"] if "plan_b_json" in p.keys() else None
        planb = plan_b_section(p, p1, m, res)
        body.append(f"<details class='card'><summary>押さえ・穴目(買い目B・参考)</summary>{planb}</details>" if raw_b else planb)
    # 理由と詳しい分析
    why = []
    if a1:
        p = a1[0]
        why.append(f"<div><b>判定(A1)</b> {verdict_tag(p)} <span class='note'>{e(reason_text(p, m, rules.get('A1')))}</span></div>")
        if v2:
            why.append(f"<div class='note'>v2(比較用): {verdict_tag(v2[0])} {e(reason_text(v2[0], m, rules.get('v2')))}</div>")
    body.append("<h2>理由と詳しい分析</h2>" + (f"<div class='card'>{''.join(why)}</div>" if why else ""))
    body.append(bias_live_section(load_bias_live(row["rid"]), row["date"]))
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
    body.append(rep)
    order = ordered_probs(p1 or p2)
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
        frame = hm.get("frame")
        trs.append(f"<tr><td class='mark' data-v='{i}'>{MARKS[i] if i < len(MARKS) and p1 else ''}</td>"
                   f"<td data-v='{frame or 99}'>{waku(frame) or '—'}</td>"
                   f"<td class='num' data-v='{num or 99}'><b>{e(str(num or '—'))}</b></td>"
                   f"<td>{e(v['name'])}{' <span class=\"tag\" title=\"騎手補正の対象(参考)\">騎手補正</span>' if k in adj_keys else ''}"
                   f"{' <span class=\"tag warn\" title=\"' + e(DANGER_TITLE) + '\">危険な人気馬</span>' if k in danger else ''}"
                   f"<div class='note'>{e(hm.get('jockey') or '')}</div></td>"
                   f"<td class='num' data-v='{-(v.get('win') or 0)}'>{pct(v.get('win'))}</td>"
                   f"<td class='num' data-v='{-(v.get('top2') or 0)}'>{pct(v.get('top2'))}</td>"
                   f"<td class='num' data-v='{-(v.get('top3') or 0)}'><b>{pct(v.get('top3'))}</b><div class='bar' style='width:{min(100, (v.get('top3') or 0) * 100):.0f}%'></div></td>"
                   f"<td class='num' data-v='{-(q['top3'] if q else 0)}'>{pct(q['top3']) if q else '—'}</td>"
                   f"<td class='note' data-v='{odds_rank.get(v['name'], 99)}'>{e(pop)}</td><td data-v='{fin_v}'>{e(fin_txt)}</td></tr>")
    body.append("<h2>全馬の確率</h2><div class='card scroll'><table data-sortable style='min-width:640px'><tr><th data-k='0'>印</th>"
                "<th data-k='1'>枠</th><th data-k='2'>馬番</th><th>馬名</th>"
                "<th data-k='4'>勝率</th><th data-k='5'>連対率</th><th data-k='6'>3着内率</th><th data-k='7'>v2 3着内率</th>"
                f"<th data-k='8'>人気{'(' + e(odds_time(a1[0], row['date'])) + ')' if odds else ''}</th><th data-k='9'>着順</th></tr>"
                f"{''.join(trs)}</table></div>")
    body.append(info_card(row, odds) + history_card(row))
    if res["done"]:
        order_bt = {"単勝": 0, "複勝": 1, "ワイド": 2}
        pays = []
        for b, c, y in sorted((x for x in res["pays"] if x[0] in order_bt), key=lambda x: (order_bt[x[0]], x[1])):
            names = "・".join(res["by_num"].get(int(n), {}).get("name", "?") for n in c.split("-") if n.isdigit())
            pays.append(f"<tr><td>{e(b)}</td><td>{e(c)}</td><td>{e(names)}</td><td class='num'>{y:,}円</td></tr>")
        fav = res["fav"]
        body.append(f"<h2>結果・振り返り</h2><div class='card scroll'><table><tr><th>券種</th><th>馬番</th><th>馬名</th><th>払戻</th></tr>{''.join(pays)}</table>"
                    + (f"<div class='note'>1番人気(確定): {fav['num']}番 {e(fav['name'])} {str(fav['finish']) + '着' if fav['finish'] else '着順なし'}</div>" if fav else "")
                    + f"<div>結果状態: {state_tag(row['state'])}</div></div>")
        body.append(mark_bets_section(row))
    title = f"{row['track']}{row['r']}R {m['name'] or ''}"
    return page(title, "".join(head) + "".join(body), fresh)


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
    return "<div style='margin-top:6px'><b>騎手補正(参考・買い目/判定には使っていない)</b>" + tag + "".join(lines) + note + "</div>"


# トップの過去成績の要約に回収率・的中率の数字を出すか(phase62 3章)。一括の予想は確認期間(2026-10-03〜)にしか無く、
# 全期間の回収率は確認期間の途中経過そのものになるため、ユーザーが決めるまで False(対象レース数と成績のページへのリンクだけ)
TOP_SUMMARY_ROI = False


def top_summary(rows_all: list, show_roi: bool | None = None) -> str:
    """トップの過去成績の要約(UI 仕様 3.1 の1番目)。一括の予想・判定が買い・少額・全期間の総合(単勝・複勝・馬連)。"""
    import site_stats

    show_roi = TOP_SUMMARY_ROI if show_roi is None else show_roi
    recs = [r["stats"]["batch"] for r in rows_all if "batch" in (r.get("stats") or {}) and r["stats"]["batch"]["verdict"] in ("買い", "少額")]
    a = site_stats.aggregate(recs)[site_stats.TOTAL]
    head = "<b>過去成績(中央)</b> <span class='note'>一括の予想(レース後に作成)・判定が買い・少額・全期間・仕様 5.4 の固定ルールの総合(単勝・複勝・馬連)。参考</span>"
    if show_roi:
        cells = (f"<div>回収率<strong>{pct(a['roi'])}</strong></div><div>的中率<strong>{pct(a['hit_rate'])}</strong></div>"
                 f"<div>対象レース<strong>{a['races']}</strong></div>")
    else:
        cells = (f"<div>対象レース<strong>{a['races']}</strong></div><div class='note'>回収率・的中率は<a href='results.html'>成績のページ</a>で。"
                 "確認期間の途中のため、トップには出さない設定</div>")
    return f"<div class='card'>{head}<div class='summary' style='margin-top:6px'>{cells}</div><a href='results.html'>成績のページ →</a></div>"


STATE_FILTER = ("結果待ち", "的中", "不的中", "返還", "取消", "結果未取得", "見送り", "結果あり", "中止", "日付不明")

TOP_JS = """<script>
(function(){
var $=function(id){return document.getElementById(id)};var meta=$('top-meta');if(!meta)return;
var built=meta.dataset.built,today=built;
try{today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo'}).format(new Date())}catch(err){}
var sel=$('f-date');
if(today>built){$('stale').hidden=false}
if(!Array.prototype.some.call(sel.options,function(o){return o.value===today})){sel.insertBefore(new Option(today,today),sel.firstChild)}
Array.prototype.forEach.call(sel.options,function(o){o.text=o.value+(o.value===today?'(今日)':'')});
sel.value=today;
function apply(){
var f={date:sel.value,region:$('f-region').value,track:$('f-track').value,r:$('f-r').value,rec:$('f-rec').checked,state:$('f-state').value};
document.querySelectorAll('.rc').forEach(function(c){var d=c.dataset;
c.hidden=!(d.date===f.date&&(!f.region||d.region===f.region)&&(!f.track||d.track===f.track)&&(!f.r||d.r===f.r)&&(!f.rec||d.rec==='1')&&(!f.state||d.state===f.state))});
document.querySelectorAll('.empty').forEach(function(p){p.hidden=p.dataset.date!==f.date});
document.querySelectorAll('[data-sec]').forEach(function(s){var sec=s.dataset.sec;
s.hidden=!!(f.region&&sec!=='rec'&&sec!==f.region);
var cards=Array.prototype.slice.call(s.querySelectorAll('.rc'));
var shown=cards.some(function(c){return !c.hidden}),total=cards.some(function(c){return c.dataset.date===f.date});
var msg=Array.prototype.some.call(s.querySelectorAll('.empty'),function(p){return p.dataset.date===f.date});
s.querySelector('.nofit').hidden=shown||!total;s.querySelector('.nodata').hidden=total||msg});
$('rec-title').textContent=(f.date===today?'今日':f.date+' ')+'のおすすめ'}
['f-date','f-region','f-track','f-r','f-rec','f-state'].forEach(function(id){$(id).addEventListener('change',apply)});
apply()})();
</script>"""


def top_dates(by_date: dict, nar_cards: list, today: str) -> list[str]:
    """トップの一覧に載せる日: 今日・今日より後と、今日以前の直近 TOP_DAYS 開催日(新しい順)。"""
    ds = sorted({d for d in by_date if d != "日付不明"} | {c["date"] for c in nar_cards}, reverse=True)
    future = [d for d in ds if d > today]
    past = [d for d in ds if d <= today and d != today][:TOP_DAYS]
    return sorted(set(future) | set(past) | {today}, reverse=True)


def _sort_key(r) -> tuple:
    """発走時刻順(時刻のあるレース → 無いレースを場・R 順)。"""
    return (0 if r.get("post_time") else 1, r.get("post_time") or "", r["tcode"], r["r"])


def jra_card(r, rec_detail: bool = False) -> str:
    """中央のレースのカード。rec_detail = おすすめの欄(分析マークを「該当なし」まで出し、本線の買い目の点数・金額を出す)。"""
    a1 = r["a1"]
    p = a1[0] if a1 else None
    probs = json.loads(p["probs_json"]) if p else {}
    m, res = r["meta"], r["res"]
    focus = " ".join(f"{MARKS[i]}{e(str(horse_num(m, res, k, v['name']) or '?'))} {e(v['name'])}"
                     for i, (k, v) in enumerate(ordered_probs(probs)[:2])) or "<span class='note'>A1 の予想なし</span>"
    danger = r.get("danger") or {}
    adj = json.loads(p["jockey_adj_json"]) if p is not None and "jockey_adj_json" in p.keys() and p["jockey_adj_json"] else None
    marks = []
    if danger:
        marks.append("<span class='warn'>⚠ 危険な人気馬(参考): "
                     + "、".join(f"{e(str(horse_num(m, res, k, probs[k]['name']) or '?'))} {e(probs[k]['name'])}" for k in danger if k in probs) + "</span>")
    elif rec_detail:
        marks.append("危険な人気馬: " + (f"判定できない({e(r['danger_reason'])})" if r.get("danger_reason") else "該当なし"))
    if adj and adj.get("applied"):
        marks.append("騎手補正(参考): " + "、".join(e(x["name"] or x["horse"]) for x in adj["applied"]))
    elif rec_detail:
        marks.append("騎手補正: " + ("判定できない" if adj and adj.get("skipped") else "該当なし"))
    bets = ""
    if rec_detail and p is not None:
        n = len(bet_lines(p, probs, m, res))
        bets = f"<div class='note'>本線の買い目(買い目A) {n}点・購入想定額 {n * 100:,}円</div>" if n else ""
    t = r["post_time"][11:16] if r.get("post_time") else "—"
    course = f"{m['course'] or ''} {str(m['head_count']) + '頭' if m['head_count'] else ''}".strip()
    return (f"<a class='rc' href='race_{r['rid']}.html' data-date='{e(r['date'])}' data-region='jra' data-track='{e(r['track'])}' "
            f"data-r='{r['r']}' data-rec='{1 if is_recommended(r) else 0}' data-state='{e(r['state']['key'])}'>"
            f"<div class='tm'>{e(t)}</div><div><b>{e(r['track'])}{r['r']}R</b> {e(m['name'] or '')} <span class='note'>{e(course)}</span>"
            f"<div>{focus}</div>" + (f"<div class='marks'>{' / '.join(marks)}</div>" if marks else "") + bets
            + f"</div><div class='sd'>{verdict_tag(p)}{src_mark(a1)}{state_tag(r['state'])}</div></a>")


def nar_card(c: dict) -> str:
    top = (f"3着内率が最大: {e(str(c['top_num']))} {e(c['top_name'] or '')} <span class='note'>{pct(c['top3'])}</span>"
           if c.get("top_num") else "<span class='note'>予想なし</span>")
    status = f"<span class='tag{' warn' if c['status_warn'] else ''}'>{e(c['status_label'])}</span>"
    return (f"<a class='rc' href='{e(c['href'])}' data-date='{e(c['date'])}' data-region='nar' data-track='{e(c['track'])}' "
            f"data-r='{c['r']}' data-rec='0' data-state='{e(c['state']['key'])}'>"
            f"<div class='tm'>{e(c['post_time'] or '—')}</div><div><b>{e(c['track'])}{c['r']}R</b> {e(c['name'] or '')}"
            f" <span class='note'>{e(c['course'] or '')}</span><div>{top}</div></div>"
            f"<div class='sd'>{status}{state_tag(c['state'])}</div></a>")


def empty_messages(d: str, jra_rows: list, nar_cards: list, today: str, nar_error: str | None) -> dict:
    """日ごとの空の状態の文言(UI 仕様 3.3、phase62 1章)。「開催なし」「予想なし」「取得失敗」を混ぜない。"""
    msgs = {}
    if not jra_rows:
        n = jra_schedule(d)
        msgs["jra"] = ("この日は中央の開催なし" if n == 0 else f"中央は開催あり({n}レース)・予想なし" if n
                       else "中央の予想なし(開催の有無は確認できない)")
    if nar_error:
        msgs["nar"] = f"地方のデータを読めない(取得失敗): {nar_error}"
    elif not nar_cards:
        msgs["nar"] = "地方の予想なし"
    if not any(is_recommended(r) for r in jra_rows):
        msgs["rec"] = (("本日の予想なし" if d == today else "この日の予想なし") if not jra_rows and not nar_cards
                       else "おすすめ(発走前の予想で「買い」「少額」)はない")
    return msgs


def recent_review(by_date: dict) -> str:
    """直近の振り返り(UI 仕様 3.3): 結果のある最後の開催日の、結果状態ごとのレース数。"""
    ds = sorted((d for d, rs in by_date.items() if d != "日付不明" and any(r["res"]["done"] for r in rs)), reverse=True)
    if not ds:
        return "<div class='card'><b>直近の振り返り(中央)</b> <span class='note'>結果のある開催日はまだない</span></div>"
    d = ds[0]
    rs = by_date[d]
    cnt: dict[str, int] = {}
    for r in rs:
        cnt[r["state"]["key"]] = cnt.get(r["state"]["key"], 0) + 1
    parts = "・".join(f"{k} {cnt[k]}" for k in STATE_FILTER if cnt.get(k))
    return (f"<div class='card'><b>直近の振り返り(中央)</b> <a href='day_{d.replace('-', '')}.html'>{e(d)}</a> の {len(rs)}レース: {e(parts)}"
            "<div class='note'>的中・不的中は本線の買い目(買い目A)。表示している予想(発走前、なければ一括)で数える</div></div>")


def index_page(by_date: dict, fresh, status_html: str = "", nar_cards: list | None = None, nar_error: str | None = None,
               now: datetime | None = None, summary_html: str = "") -> str:
    """トップ(UI 仕様 3章、phase62 1章): 過去成績の要約 → その日のおすすめ → 中央の一覧 → 地方の一覧 → 開催日の表。
    外部の URL は置かない。絞り込みはページ内のスクリプトで出し入れするだけ(計算しない)。"""
    now = now or datetime.now(JST)
    today = now.date().isoformat()
    nar_cards = nar_cards or []
    dates = top_dates(by_date, nar_cards, today)
    jra_by = {d: by_date.get(d, []) for d in dates}
    nar_by = {d: [c for c in nar_cards if c["date"] == d] for d in dates}
    rec_html, jra_html, nar_html, msgs_html = [], [], [], {"rec": [], "jra": [], "nar": []}
    for d in dates:
        hide = " hidden" if d != today else ""
        rows = sorted(jra_by[d], key=_sort_key)
        recs = [r for r in rows if is_recommended(r)]
        rec_html += [jra_card(r, rec_detail=True).replace("<a class='rc'", f"<a class='rc'{hide}", 1) for r in recs]
        jra_html += [jra_card(r).replace("<a class='rc'", f"<a class='rc'{hide}", 1)
                     for r in recs + [r for r in rows if not is_recommended(r)]]
        nar_html += [nar_card(c).replace("<a class='rc'", f"<a class='rc'{hide}", 1)
                     for c in sorted(nar_by[d], key=lambda c: (0 if c["post_time"] else 1, c["post_time"] or "", c["track"], c["r"]))]
        for sec, msg in empty_messages(d, rows, nar_by[d], today, nar_error).items():
            msgs_html[sec].append(f"<p class='empty' data-date='{e(d)}'{hide}>{e(msg)}</p>")
    tracks = sorted({r["track"] for d in dates for r in jra_by[d]}) + sorted({c["track"] for d in dates for c in nar_by[d]})
    opts = "".join(f"<option value='{e(d)}'{' selected' if d == today else ''}>{e(d)}{'(今日)' if d == today else ''}</option>" for d in dates)
    filters = (f"<div class='card filters'><select id='f-date' aria-label='日付'>{opts}</select>"
               "<select id='f-region' aria-label='中央・地方'><option value=''>中央・地方</option><option value='jra'>中央</option>"
               "<option value='nar'>地方</option></select>"
               "<select id='f-track' aria-label='競馬場'><option value=''>すべての場</option>"
               + "".join(f"<option>{e(t)}</option>" for t in dict.fromkeys(tracks)) + "</select>"
               "<select id='f-r' aria-label='レース番号'><option value=''>すべてのR</option>"
               + "".join(f"<option value='{i}'>{i}R</option>" for i in range(1, 13)) + "</select>"
               "<label><input type='checkbox' id='f-rec'> おすすめのみ</label>"
               "<select id='f-state' aria-label='結果状態'><option value=''>すべての結果状態</option>"
               + "".join(f"<option>{s}</option>" for s in STATE_FILTER) + "</select></div>")
    nofit = "<p class='empty nofit' hidden>条件に合うレースなし</p><p class='empty nodata' hidden>この日の情報はまだない</p>"

    def section(sec: str, title: str, cards: list, note: str = "") -> str:
        return (f"<section data-sec='{sec}'><h2{' id=rec-title' if sec == 'rec' else ''}>{title}</h2>{note}"
                f"<div class='card'>{''.join(msgs_html[sec])}{nofit}{''.join(cards)}</div></section>")
    stale = (f"<div id='stale' class='card warn' hidden>このサイトは {now.strftime('%m/%d %H:%M')} の生成。今日の情報はまだない"
             "(作り直すと出る)</div>")
    nar_note = ("<p class='note'>暫定版(未承認モデル)。3着内率が最大の馬は推奨ではない。地方は買い目・判定・おすすめを出さない"
                "(<a href='nar_guide.html'>地方の見方</a>)</p>")
    rows = []
    for date in sorted(by_date, reverse=True):
        rs = by_date[date]
        buys = sum(1 for r in rs if r["a1"] and r["a1"][0]["verdict"] == "買い")
        smalls = sum(1 for r in rs if r["a1"] and r["a1"][0]["verdict"] == "少額")
        done = sum(1 for r in rs if r["res"]["done"])
        tracks_d = "・".join(dict.fromkeys(r["track"] for r in sorted(rs, key=lambda x: x["tcode"])))
        rows.append(f"<tr><td><a href='day_{date.replace('-', '')}.html'>{e(date)}</a></td><td>{e(tracks_d)}</td><td class='num'>{len(rs)}</td>"
                    f"<td class='num'>{buys}{f'(少額 {smalls})' if smalls else ''}</td><td class='num'>{done}/{len(rs)}</td></tr>")
    body = (f"<div id='top-meta' data-built='{today}' hidden></div>{status_html}{stale}"
            f"<h1>競馬AI 予想</h1><p class='sub'>生成 {now.strftime('%m/%d %H:%M')}</p>{summary_html}{recent_review(by_date)}{filters}"
            + section("rec", "今日のおすすめ", rec_html, "<p class='note'>中央の発走前の予想で、A1 の判定が「買い」「少額」のレース</p>")
            + section("jra", "中央のレース", jra_html, "<p class='note'>おすすめを先に、残りは発走時刻順(時刻が分からないレースは後に場・R の順)</p>")
            + section("nar", "地方のレース", nar_html, nar_note)
            + f"<h2>開催日の一覧(中央)</h2><p class='note'>上の一覧は直近 {TOP_DAYS} 開催日まで。それより前はここから</p>"
            "<div class='card scroll'><table><tr><th>開催日</th><th>場</th><th>レース</th><th>A1の「買い」</th>"
            f"<th>結果の取り込み</th></tr>{''.join(rows)}</table></div>{TOP_JS}")
    return page("競馬AI 予想", body, fresh)


ROI_SCOPES = {"rec": "判定が買い・少額のレース", "all": "全レース(見送りを含む)"}
ROI_JS = """<script>
(function(){var ids=['r-src','r-scope','r-period'];if(!document.getElementById('r-src'))return;
function apply(){var k=ids.map(function(i){return document.getElementById(i).value}).join('|');
document.querySelectorAll('[data-view]').forEach(function(b){b.hidden=b.dataset.view!==k})}
ids.forEach(function(i){document.getElementById(i).addEventListener('change',apply)});apply()})();
</script>"""


def _roi_rows(agg: dict) -> str:
    import site_stats

    trs = []
    for bt in ("単勝", "複勝", "馬連", site_stats.TOTAL, "3連複", "3連単"):
        a = agg[bt]
        ex = "、".join(f"{k} {a['excluded'][k]}" for k in site_stats.EXCLUDED if a["excluded"].get(k))
        name = "<b>総合(単勝・複勝・馬連)</b>" if bt == site_stats.TOTAL else e(bt)
        sep = " style='border-top:2px solid var(--line)'" if bt == "3連複" else ""
        trs.append(f"<tr{sep}><td>{name}</td><td class='num'><b>{a['races']}</b></td><td class='num'>{a['points']}</td>"
                   f"<td class='num'>{a['stake']:,}円</td><td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td>"
                   f"<td class='num'>{a['hits']}</td><td class='num'>{pct(a['hit_rate'])}</td><td class='note'>{e(ex or '—')}</td></tr>")
    return ("<table style='min-width:760px'><tr><th>券種</th><th>対象レース</th><th>点数</th><th>購入想定額</th><th>払戻額</th><th>回収率</th>"
            "<th>的中レース</th><th>的中率</th><th>集計から外したレース</th></tr>" + "".join(trs) + "</table>")


def _sub_table(groups: dict, label: str) -> str:
    """総合(単勝・複勝・馬連)を、競馬場別・判定別などに分けた表。"""
    import site_stats

    trs = []
    for g, recs in groups.items():
        a = site_stats.aggregate(recs)[site_stats.TOTAL]
        trs.append(f"<tr><td>{e(g)}</td><td class='num'><b>{a['races']}</b></td><td class='num'>{a['stake']:,}円</td>"
                   f"<td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td><td class='num'>{a['hits']}</td>"
                   f"<td class='num'>{pct(a['hit_rate'])}</td></tr>")
    return (f"<table style='min-width:560px'><tr><th>{e(label)}</th><th>対象レース</th><th>購入想定額</th><th>払戻額</th><th>回収率</th><th>的中レース</th><th>的中率</th></tr>"
            + ("".join(trs) or "<tr><td colspan='7' class='note'>なし</td></tr>") + "</table>")


def roi_views(rows_all: list) -> dict:
    """(予想の種類, 範囲, 期間) → その条件のレースの記録。期間は全期間・確認期間・月別(Python で前もって分ける。phase62 2章)。"""
    periods = {"all": lambda d: True, "confirm": lambda d: d >= CONFIRM_FROM}
    for mth in sorted({r["date"][:7] for r in rows_all if r["date"] != "日付不明"}, reverse=True):
        periods[mth] = lambda d, mth=mth: d[:7] == mth
    views = {}
    for src in STATS_SOURCES:
        recs = [r["stats"][src] for r in rows_all if src in (r.get("stats") or {})]
        for scope in ROI_SCOPES:
            for pk, ok in periods.items():
                views[(src, scope, pk)] = [x for x in recs if ok(x["date"]) and (scope == "all" or x["verdict"] in ("買い", "少額"))]
    return views, list(periods)


def roi_section(rows_all: list) -> str:
    """回収率・的中率(UI 仕様 5.4 の固定ルール・参考)。中央だけ。地方は集計しない。"""
    import site_stats

    views, periods = roi_views(rows_all)
    plabel = {"all": "全期間", "confirm": f"確認期間({CONFIRM_FROM}〜)"}
    sel = ("<div class='card filters'>"
           "<select id='r-src' aria-label='予想の種類'>" + "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in STATS_SOURCES.items()) + "</select>"
           "<select id='r-scope' aria-label='範囲'>" + "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in ROI_SCOPES.items()) + "</select>"
           "<select id='r-period' aria-label='期間'>" + "".join(f"<option value='{k}'>{e(plabel.get(k, k))}</option>" for k in periods) + "</select></div>")
    blocks = []
    for (src, scope, pk), recs in views.items():
        hide = "" if (src, scope, pk) == ("batch", "rec", "all") else " hidden"
        by_track: dict[str, list] = {}
        for x in sorted(recs, key=lambda x: x["rid"][4:6]):
            by_track.setdefault(x["track"], []).append(x)
        by_verdict: dict[str, list] = {}
        for x in views[(src, "all", pk)]:
            by_verdict.setdefault(x["verdict"], []).append(x)
        title = f"{STATS_SOURCES[src]} / {ROI_SCOPES[scope]} / {plabel.get(pk, pk)}"
        blocks.append(f"<div data-view='{src}|{scope}|{pk}'{hide}><p class='sub'>{e(title)}</p>"
                      f"<div class='card scroll'>{_roi_rows(site_stats.aggregate(recs))}</div>"
                      f"<h3>競馬場別(総合)</h3><div class='card scroll'>{_sub_table(by_track, '競馬場')}</div>"
                      f"<h3>判定別(総合・全レース)</h3><div class='card scroll'>{_sub_table(by_verdict, '判定')}</div></div>")
    return ("<h2>回収率・的中率(仕様 5.4 の固定ルール・参考)</h2>"
            "<p class='note'>印 ◎○▲△☆(3着内率の順)から決まった買い目を1点100円で買ったとして数える(実際の購入とは関係ない)。"
            "回収率 = 払戻額 ÷ 購入想定額、的中率 = 的中レース ÷ 対象レース(同じレースで複数の点が当たっても1)。"
            "総合は単勝・複勝・馬連の3つとも数えられるレースだけで、払戻と購入想定額を足して割る。3連複・3連単は別。"
            "結果待ち・結果未取得・返還・取消などは外して件数を出す(不的中にしない)。<b>確認期間の事前登録の主指標ではない</b>。"
            "対象レースが少ないうちは回収率のぶれが大きい。<a href='guide.html'>定義</a></p>"
            "<p class='note'>中央だけ。地方は集計しない(phase51 12章 中2: 評価の方法を事前に決める前に結果を集計しない)。</p>"
            + sel + "".join(blocks) + ROI_JS)


def results_page(conn, fresh, rows_all: list | None = None) -> str:
    def ci(c, days):
        if c is None:
            return "開催日が少ないため未計算" if days is not None and days < 2 else "—"
        return f"{c[0] * 100:+.1f}% 〜 {c[1] * 100:+.1f}%"
    weeks = max(0, (datetime.now(JST).date() - _date.fromisoformat(CONFIRM_FROM)).days // 7 + 1)
    blocks = ["<h1>成績</h1>" + (roi_section(rows_all) if rows_all is not None else ""),
              f"<h2>確認期間の途中経過(判定前)</h2><p class='sub'>進み具合: <b>{min(weeks, CONFIRM_WEEKS)}/{CONFIRM_WEEKS}週目</b>"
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
        blocks.append(f"<h3>{label}</h3><div class='card scroll'><table><tr><th></th><th>レース</th><th>本命の複勝率</th><th>1番人気の複勝率</th>"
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
<div class='card'><b>印</b>: ◎○▲△☆ は3着内率の順の1〜5位(人気順ではありません)。3着内率が隣の馬と同じ値なら「同率」と添えます(並びは決め直しません)。本命の予想は A1、v2 は比較用(確認期間で採用を判定中)。「本命が違う」はどちらが正しいかを示すものではありません。</div>
<div class='card'><b>枠と馬番</b>: 枠は JRA の枠色と数字、馬番は数字だけで別の列に出します。枠が分からないときは「—」(馬番から計算しません)。</div>
<div class='card'><b>結果状態</b>(上から順に最初に当たったもの): 結果待ち(結果がまだ無い)/ 結果未取得(開催日を過ぎても結果が無い)/ 見送り(判定が見送り。推奨の買い目なし)/
買い目A 的中(本線の買い目に当たりが1点でもある)/ ◎取消(本命が取消・除外)/ 返還(本線の買い目がすべて取消・除外の馬を含む)/
払戻を確認できない(払戻の記録が無い・買い目の馬を結果の表で照合できない)/ 買い目A 不的中。取消・除外 = 着順も単勝オッズも無い馬(競走中止は含めません)。
結果の無いレースを不的中にはしません。地方は買い目を出さないので「結果あり」「中止」だけです。</div>
<div class='card'><b>分析マーク</b>: 危険な人気馬と騎手補正。印の付く馬がいなければ「該当なし」、判定の条件に当たらない(新馬戦・発走前のオッズが無いなど)ときは「判定できない(理由)」。
騎手補正は、対象の騎手がいないレースと計算できなかったレースを記録で区別できないため、どちらも「該当なし(または計算できず)」です。</div>
<div class='card'><b>おすすめ</b>: 中央の発走前の予想(手・自動)で、A1 の判定が「買い」「少額」のレース。一括の予想(レース後に作成)と、発走時刻より後に作った予想は入れません。</div>
<div class='card'><b>予想の履歴</b>: 発走前の予想の最初と最終(表示中)を並べます。予想の記録は追記だけで、後から上書きしません。</div>
<div class='card'><b>回収率・的中率(成績のページ、仕様 5.4 の固定ルール・参考)</b>: 印 ◎○▲△☆ から次の買い目を作り、1点100円で買ったとして数えます(実際の購入とは関係ありません)。
単勝 ◎・○(2点)/ 複勝 ◎(1点)/ 馬連 ◎○ から ◎○▲△☆(7点)/ 3連複 ◎ から ○▲△☆ の2頭(6点)/ 3連単 ◎○ を軸に ▲ または △ との3頭の並べ替え(12点)。
回収率 = 払戻額 ÷ 購入想定額、的中率 = 的中レース ÷ 対象レース(同じレースで複数の点が当たっても1)。総合 = 単勝・複勝・馬連の3つとも数えられるレースだけで、払戻と購入想定額を足して割ります(券種の回収率の平均ではありません)。3連複・3連単は総合に入れません。<br>
集計から外すもの(件数を出します): 指数を確認できない(3着内率の無い馬がいる)/ 組めない(頭数が足りない)/ 同順位(役割の境目で3着内率が同じ値)/ 結果待ち / 結果未取得 / 払戻の行なし(発売なし・取り込みの欠け)/
照合できない(買い目の馬が結果の表に無い)/ ◎取消 / 返還(一部返還を含む。返還の点だけを除く計算はまだ決めていません)。
予想は「一括の予想(レース後に作成)」と「表示した予想(発走前)」を選べます。範囲の既定は判定が買い・少額のレース。中央だけで、地方は集計しません。確認期間の事前登録の主指標ではありません。</div>
<div class='card'><b>netkeiba</b>: レースのページから netkeiba のそのレースのページ(結果の前は出馬表、後は結果)を開けます。このサイトを作るときにはネットワークを使いません。</div>
<div class='card'><b>判定(買い/少額/見送り)と信頼度</b><br>
1. 次のどれかなら「見送り」(信頼度D): 2歳戦・新馬戦、情報不足(開催日・馬番が不明、5頭未満)、自信スコアが基準未満。<br>
2. 過去の成績がない馬が半分以上なら「少額」。<br>3. どれにも当たらなければ「買い」。自信スコアで信頼度 S〜C。<br>
自信スコア = 本命が複勝に入る確率(8頭以上は3着内率、7頭以下は連対率)。<br>
A1: {e(cut('A1'))}<br>v2: {e(cut('v2'))}<br>
<span class='note'>基準は過去のレースの自信スコアの分布から事前に決めた値。オッズ(人気とのズレ・期待値)は判定に使いません。見送りのレースの買い目は参考です。</span></div>
<div class='card'><b>買い目A</b>: 的中率を優先した少ない点数の組み合わせ。推定的中率はモデルの値で、保証ではありません。結果が出たら各点に「的中/外れ/返還」を表示します。点数と購入想定額(1点100円)も出します(見送りのレースは参考なので出しません)。期待値は算出の根拠を確認できないため出しません。押さえ・穴目は買い目B(参考)で、折りたたんであります。</div>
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
