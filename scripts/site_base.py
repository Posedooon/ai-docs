"""複数の行き先が使う定数と共有の物(パス・時刻・表示の定数・データの読み出し)(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

if str(Path(__file__).resolve().parents[1] / "src") not in sys.path:  # build_site と同じ(src の keiba_ai を読む)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keiba_ai import results_rules as rr  # noqa: E402
from keiba_ai.tracking import AUTO_FLAG, PRE_RACE_FLAGS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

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

SORT_JS = """<script>
document.querySelectorAll('table[data-sortable]').forEach(t=>{t.querySelectorAll('th[data-k]').forEach(th=>{th.classList.add('sort');
th.addEventListener('click',()=>{const k=+th.dataset.k,rows=[...t.querySelectorAll('tr')].slice(1);const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';
const v=r=>{const c=r.children[k];const s=c?(c.dataset.v??c.textContent):'';const n=parseFloat(s);return isNaN(n)?s:n};
rows.sort((a,b)=>{const x=v(a),y=v(b);return (x>y?1:x<y?-1:0)*(asc?1:-1)});rows.forEach(r=>t.appendChild(r));});});});
document.querySelectorAll('[data-hlsort]').forEach(sb=>{const body=sb.closest('.panel').querySelector('.body');if(!body)return;
const rows=[...body.querySelectorAll(':scope>.hl-row')];rows.forEach((r,i)=>r.dataset.i=i);
const keys=[['予想の順',r=>+r.dataset.i],['馬番',r=>parseInt(r.querySelector('.hl-chip').textContent)||99]];
if(body.querySelector('.hl-fin'))keys.push(['着順',r=>parseInt((r.querySelector('.hl-fin')||{}).textContent)||99]);
keys.forEach(([t,f],j)=>{const b=document.createElement('button');b.className='filter'+(j?'':' active');b.textContent=t;
b.addEventListener('click',()=>{sb.querySelectorAll('.filter').forEach(x=>x.classList.toggle('active',x===b));const tail=body.querySelector(':scope>p');
rows.slice().sort((x,y)=>f(x)-f(y)||x.dataset.i-y.dataset.i).forEach(r=>body.insertBefore(r,tail))});sb.append(b)})});
// 札の説明(title)はスマホでは出ないので、押したら吹き出しで出す。もう一度どこかを押すと消える(2026-11-03 の点検)
(function(){var tip=null;document.addEventListener('click',function(ev){var t=ev.target.closest?ev.target.closest('.tag[title],.fin[title]'):null;
if(tip){tip.remove();tip=null}if(!t||t.closest('a,button,summary,select'))return;
tip=document.createElement('div');tip.className='tip';tip.textContent=t.getAttribute('title');document.body.appendChild(tip);
var r=t.getBoundingClientRect(),w=document.documentElement.clientWidth;tip.style.top=(window.scrollY+r.bottom+6)+'px';
tip.style.left=Math.max(8,Math.min(r.left,w-tip.offsetWidth-8))+window.scrollX+'px'})})();
</script>"""
HL_SORT = "<div class='sortbar' data-hlsort></div>"  # 全頭の一覧の並べ替え(予想の順・馬番・着順。ボタンは SORT_JS が作る)

# ヘッダーのタブとスマホの画面下の固定ナビ(800px 以下では上のタブの代わり)は同じ 5 つ(phase106 1・11)。レース詳細はホームの扱い
# 「中央」「地方」はその日の場ごとの一覧(日別のページの写し jra_today.html・nar_today.html。build の最後に作る)。
# 見方は成績ページの下に移した(guide.html は案内だけ)
# 成績と自分の馬券は自分用なので 1 つのタブ「自分用」にまとめ、空いた下のナビの枠にばんえい(phase229、ユーザー 11/07「おすすめで」)
# 11/07 ユーザー「次が真ん中にない」→ ばんえいは「地方」の中の切り替えへ。下のナビは 6 つで「次」を真ん中(左 3 と右 2 の幅の合計を同じに)
NAV_ITEMS = (("home", "予想ホーム", "index.html"), ("jra", "中央", "jra_today.html"), ("nar", "地方", "nar_today.html"),
             ("soon", "直前", "soon.html"), ("past", "過去予想", "archive.html"),
             ("mine", "自分用", "results.html"), ("phases", "記録", "phases.html"))
BOTTOM_NAV = (("home", "ホーム", "index.html"), ("jra", "中央", "jra_today.html"), ("nar", "地方", "nar_today.html"),
              ("soon", "直前", "soon.html"), ("past", "過去", "archive.html"), ("mine", "自分用", "results.html"))
MINE_PAGES = (("results", "成績", "results.html"), ("bets", "自分の馬券", "mybets.html"),
              ("hit", "的中率", "hit.html"), ("ev", "期待値", "ev.html"))  # 「自分用」の中の切り替え(的中率・期待値は phase234)
NAR_PAGES = (("nar", "地方", "nar_today.html"), ("banei", "ばんえい", "banei_today.html"))  # 「地方」の中の切り替え(phase229)
BUILT_JS = ("<script>fetch('built.json',{cache:'no-store'}).then(function(r){return r.json()}).then(function(j){"
            "var b=document.getElementById('built');if(b&&j.label)b.textContent='生成 '+j.label}).catch(function(){})</script>")
PREV = {"dir": None, "linked": 0, "written": 0}  # 前の版(viz/site)の場所と、今回リンクした/書いた数


NAV_CENTRAL = None  # 互換のため残す(page の nav 引数)
BUILT = {"label": ""}  # ヘッダーの右に出す生成の時刻(build で入れる。仕様 9章)
# netkeiba のレースのページ(UI 仕様 4.4)。keiba_ai.cli・keiba_ai.nar の定数の写し(cli を読み込むと重いため。同じことをテストで確かめる)
NETKEIBA_JRA = {"shutuba": "https://race.netkeiba.com/race/shutuba.html?race_id={race_id}",
                "result": "https://race.netkeiba.com/race/result.html?race_id={race_id}"}
NETKEIBA_NAR = {"shutuba": "https://nar.netkeiba.com/race/shutuba.html?race_id={race_id}",
                "result": "https://nar.netkeiba.com/race/result.html?race_id={race_id}"}
MARKS = ("◎", "○", "▲", "△", "☆")  # 3着内率の順の1〜5位(UI 仕様 5.4)


def nfkc(s):
    return unicodedata.normalize("NFKC", s or "")


def results(conn, rid: str) -> dict:
    ents = conn.execute("select horse_id, horse_name, horse_number, finish_position, win_odds, post_position from entries where race_id=?",
                        (rid,)).fetchall()
    pays = conn.execute("select bet_type, combination, payout_yen from payouts where race_id=?", (rid,)).fetchall()
    # scratched: 取消・除外 = 着順なし・単勝オッズなし(tracking.evaluate_predictions と同じ)。競走中止(着順なし・オッズあり)は含めない
    # frame: 同じ entries の行の枠(馬番と枠を同じ出どころから取る、phase63 重大1)
    by_name = {n: {"id": h, "num": num, "finish": fp, "odds": o, "name": n, "scratched": rr.is_scratched(fp, o), "frame": pp}
               for h, n, num, fp, o, pp in ents}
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


def course_distance(course: str | None) -> int | None:
    """「芝1600m」などから距離(m)。読めなければ None。"""
    mm = re.search(r"(\d{3,4})m", course or "")
    return int(mm.group(1)) if mm else None


popularity = rr.popularity  # 同じオッズは同じ順位(phase32。results_rules、phase135)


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


DANGER_TITLE = "芝とダートを替わる1〜5番人気。オッズの見込みより3着内が約2ポイント少なかった。"  # phase228 で短くした


def honmei(probs: dict):
    k = max(probs, key=lambda k: (probs[k]["top3"] or probs[k]["top2"] or 0))
    return k, probs[k]


def finish_of(res: dict, key: str, name: str):
    return res["by_id"].get(key) or res["by_name"].get(name)


def horse_num(meta: dict, res: dict, key: str, name: str):
    v = finish_of(res, key, name)
    return (v or {}).get("num") or meta["horses"].get(name, {}).get("num")


def num_frame(meta: dict, res: dict, key: str, name: str) -> tuple:
    """(馬番, 枠)。両方を同じ出どころから取る: entries に馬がいれば entries の行、いなければ出馬表(DATA)の行(phase63 重大1)。
    枠は馬番から計算しない。分からなければ None。"""
    v = finish_of(res, key, name)
    if v and v.get("num"):
        return v["num"], v.get("frame")
    h = meta["horses"].get(name, {})
    return h.get("num"), h.get("frame")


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


def _after(a: str | None, b: str | None) -> bool:
    """時刻 a が b 以後か(どちらか分からなければ False)。"""
    try:
        return datetime.fromisoformat(a) >= datetime.fromisoformat(b)
    except (TypeError, ValueError):
        return False


def _main_switch(path: Path = ROOT / "config" / "central_gauge.json") -> str:
    """phase266: 中央の画面の印を予想2 にする最初の日(config の switch)。読めなければ来ない日付(今までの形のまま)。"""
    try:
        v = json.loads(path.read_text(encoding="utf-8")).get("switch")
        return v if isinstance(v, str) and len(v) == 10 else "9999-12-31"
    except (OSError, ValueError, AttributeError):
        return "9999-12-31"


MAIN_SWITCH = _main_switch()


def main_v2(row) -> bool:
    """phase266: 画面の印を予想2 にする中央のレース(日付が MAIN_SWITCH 以降)。前の日のレースは今までの形のまま。"""
    d = row.get("date") or ""
    return d[:1].isdigit() and d >= MAIN_SWITCH


def main_pred(row):
    """画面の印の予想 (行, 出どころ)。替えの後は予想2、予想2 が無ければ予想1(画面にその旨を出す)。"""
    if row.get("main_v2") and row.get("v2"):
        return row["v2"]
    return row["a1"]


def is_recommended(row) -> bool:
    """おすすめ(UI 仕様 3.1): A1 の発走前の予想(手・自動)の判定が「買い」「少額」。一括の予想(レース後に作成)と、
    発走時刻より後に作った予想は入れない(phase62 1章)。phase266: 画面の替えの後のレースは判定を出さないのでおすすめにしない。"""
    if row.get("main_v2"):
        return False
    return a1_buy(row)


def a1_buy(row) -> bool:
    """予想1 の発走前の予想(手・自動)の判定が「買い」「少額」。一括の予想と、発走時刻より後に作った予想は入れない。"""
    item = row.get("a1")
    return bool(item and item[1] in ("pre", "auto") and item[0]["verdict"] in ("買い", "少額") and not row.get("post_hoc"))


def pick_shown(pre, auto, bat):
    """表示する予想(phase59 7章): 発走前のもの(手 pre・自動 auto、確定オッズを除く)のうち predicted_at が最新、なければ一括。"""
    cands = [(p["predicted_at"], src, p) for p, src in ((pre, "pre"), (auto, "auto")) if p is not None]
    if cands:
        _t, src, p = max(cands, key=lambda x: x[0])
        return p, src
    return bat, "batch"


# 先頭が成績の回収率の選択の既定(2026-11-04 ユーザー「そうだね」で発走前に。夜間の総点検 3 章 6)
STATS_SOURCES = {"shown": "表示した予想(発走前・手動と自動の新しい方)",
                 "batch": "一括の予想(レース後に作成。発走前には見られなかった)"}


BIAS_FROM = "2026-10-10"  # phase39: 前向きの判定の期間の始まり
EXTRA_DB = ROOT / "keiba_extra.db"
