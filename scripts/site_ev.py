"""phase234 的中率ページ(hit.html)と期待値ページ(ev.html)。表示だけ(設計 reports/phase234_hit_ev_pages_design.md)。

- 的中率: サイトが発走前に出した見込み(勝率・3着内率)を帯に分け、実際に来た割合と 100 円ずつ買ったときの回収率(確定の払戻)。
  材料は前向きの記録だけ(中央 predictions の発走前の版、地方 nar_predictions の post_hoc でない版)。
- 期待値: 今日の発走前のレースの馬ごとに、見込みを帯の実績で直した値 × 発走前のオッズ = 100 円あたりの戻り(見込み)。
  直すのは 帯の頭数 ≥ min_n のときだけ(少なければそのまま、印をつける)。
- 11/08 ユーザーの決定 案 1(設計 7 章): 見込みの戻りの帯ごとに、同じ帯の馬が過去に実際に返した額(過去の実際)を並べ、
  太字は過去の実際が 100 円以上(頭数 ≥ ev_min_n)のときだけ。オッズは発走の odds_max_age_min 分前より後に取った物だけ(朝のオッズは使わない)。
  地方の複勝は phase235(nar_pre が取るオッズのページ)。
- 確率・判定・買い目・記録・自動投票は変えない。ページの言葉は普通の言葉(「校正」「EV」「A1」「土台」は出さない)。
"""
from __future__ import annotations

import html
import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "ev_bands.json"
MARKS = ("◎", "○", "▲", "△", "☆")
KEYS = (("win", "勝率", "単勝"), ("top3", "3着内率", "複勝"))
REGIONS = (("jra", "中央"), ("nar", "地方"))
BETS = (("win", "単勝"), ("place", "複勝"))
FEW = "まだ少ない"
HI = 100  # 過去の実際がこの円以上なら太字


def e(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def load_config(path: Path = CONFIG) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    return {"bands": [tuple(b) for b in cfg["bands"]], "min_n": int(cfg["min_n"]), "unit_yen": int(cfg.get("unit_yen", 100)),
            "ev_bands": [(lo, hi) for lo, hi in cfg.get("ev_bands", [[0, None]])], "ev_min_n": int(cfg.get("ev_min_n", 100)),
            "odds_max_age_min": int(cfg.get("odds_max_age_min", 60))}


def band_label(lo: float, hi: float) -> str:
    if hi > 1:
        return f"{lo * 100:.0f}%〜"
    return f"〜{hi * 100:.0f}%" if lo <= 0 else f"{lo * 100:.0f}〜{hi * 100:.0f}%"


def band_of(p, bands) -> str | None:
    if p is None:
        return None
    for lo, hi in bands:
        if lo <= p < hi:
            return band_label(lo, hi)
    return None


def ev_band_label(lo, hi) -> str:
    return f"{lo}円〜" if hi is None else (f"〜{hi}円" if lo <= 0 else f"{lo}〜{hi}円")


def ev_band_of(x, ev_bands) -> str | None:
    """見込みの戻り(円)の帯。"""
    if x is None:
        return None
    for lo, hi in ev_bands:
        if lo <= x and (hi is None or x < hi):
            return ev_band_label(lo, hi)
    return None


def marks_by_top3(horses: list[dict]) -> dict:
    """{馬のキー: 印}。3着内率の高い順に ◎○▲△☆(サイトの表と同じ並び)。"""
    order = sorted((h for h in horses if h.get("top3") is not None), key=lambda h: -h["top3"])
    return {h["key"]: MARKS[i] for i, h in enumerate(order[:len(MARKS)])}


def fresh(as_of: str | None, post: str | None, max_age_min: int) -> bool:
    """オッズの時刻が発走の max_age_min 分前より後か(時刻か発走が分からなければ使わない)。"""
    if not as_of or not post:
        return False
    try:
        return datetime.fromisoformat(post) - datetime.fromisoformat(as_of) <= timedelta(minutes=max_age_min)
    except ValueError:
        return False


# ---- 記録 → 表 ------------------------------------------------------------------------------
def pay_of(pays: dict, bet: str, num) -> int:
    """確定の払戻(100 円あたり)。組番は馬番の数字(先頭の 0 は無視)。"""
    try:
        return int(pays.get((bet, str(int(num))), 0) or 0)
    except (TypeError, ValueError):
        return 0


def records_from_race(region: str, horses: list[dict], finish: dict, pays: dict) -> list[dict]:
    """1 レース分の記録。horses = [{key, num, win, top3}](取消は呼び手が外す)、finish = {馬番: 着順 or None}、pays = {(券種, 組番): 円}。
    着順の無い馬(競走中止)は不的中・払戻 0。"""
    marks = marks_by_top3(horses)
    out = []
    for h in horses:
        fin = finish.get(h["num"])
        out.append({"region": region, "mark": marks.get(h["key"]), "win_p": h.get("win"), "top3_p": h.get("top3"),
                    "win_hit": fin == 1, "top3_hit": fin is not None and fin <= 3,
                    "win_pay": pay_of(pays, "単勝", h["num"]) if fin == 1 else 0,
                    "top3_pay": pay_of(pays, "複勝", h["num"]) if (fin is not None and fin <= 3) else 0})
    return out


def _acc(d: dict, k, p, hit, pay) -> None:
    a = d.setdefault(k, {"n": 0, "p_sum": 0.0, "hits": 0, "pay": 0})
    a["n"] += 1
    a["p_sum"] += p
    a["hits"] += bool(hit)
    a["pay"] += pay


def hit_tables(recs: list[dict], cfg: dict) -> dict:
    """{(region, key): {"bands": {帯: 集計}, "marks": {印: 集計}}}。見込みの無い馬は数えない。"""
    out = {}
    for region, _ in REGIONS:
        for key, _, _ in KEYS:
            out[(region, key)] = {"bands": {}, "marks": {}}
    for r in recs:
        for key, _, _ in KEYS:
            p = r.get(f"{key}_p")
            b = band_of(p, cfg["bands"])
            if b is None:
                continue
            t = out[(r["region"], key)]
            _acc(t["bands"], b, p, r[f"{key}_hit"], r[f"{key}_pay"])
            if r.get("mark"):
                _acc(t["marks"], r["mark"], p, r[f"{key}_hit"], r[f"{key}_pay"])
    return out


def calib_factors(tables: dict, cfg: dict) -> dict:
    """{(region, key): {帯: 係数 or None}}。係数 = 実際 ÷ 見込みの平均。頭数 < min_n か見込みの和 0 なら None(直さない)。"""
    out = {}
    for rk, t in tables.items():
        out[rk] = {}
        for b, a in t["bands"].items():
            out[rk][b] = (a["hits"] / a["p_sum"]) if (a["n"] >= cfg["min_n"] and a["p_sum"] > 0) else None
    return out


# ---- 見込みの戻り ---------------------------------------------------------------------------
def market_probs(odds: dict) -> dict:
    """{キー: 市場の勝率}(1/単勝 を正規化)。オッズの無い馬は入れない。"""
    inv = {k: 1.0 / o for k, o in odds.items() if o and o > 0}
    s = sum(inv.values())
    return {k: v / s for k, v in inv.items()} if s > 0 else {}


def adjusted(p, band, factors: dict) -> tuple[float | None, bool]:
    """(直した確率, 直したか)。"""
    if p is None:
        return None, False
    f = factors.get(band) if band else None
    if f is None:
        return p, False
    return min(1.0, p * f), True


def _ev_basic(region: str, horses: list[dict], factors: dict, cfg: dict) -> list[dict]:
    unit = cfg["unit_yen"]
    marks = marks_by_top3(horses)
    mkt = market_probs({h["key"]: h.get("win_odds") for h in horses})
    rows = []
    for h in horses:
        pw, aw = adjusted(h.get("win"), band_of(h.get("win"), cfg["bands"]), factors.get((region, "win"), {}))
        p3, a3 = adjusted(h.get("top3"), band_of(h.get("top3"), cfg["bands"]), factors.get((region, "top3"), {}))
        wo, pl = h.get("win_odds"), h.get("place_low")
        win_ev = (pw * wo * unit) if (pw is not None and wo) else None
        place_ev = (p3 * pl * unit) if (p3 is not None and pl) else None
        rows.append({"num": h["num"], "name": h.get("name"), "mark": marks.get(h["key"]), "win_p": pw, "win_adj": aw,
                     "mkt_p": mkt.get(h["key"]), "diff": (pw - mkt[h["key"]]) if (pw is not None and h["key"] in mkt) else None,
                     "win_odds": wo, "win_ev": win_ev, "win_band": ev_band_of(win_ev, cfg["ev_bands"]),
                     "top3_p": p3, "top3_adj": a3, "place_low": pl, "place_ev": place_ev, "place_band": ev_band_of(place_ev, cfg["ev_bands"])})
    return rows


def past_table(past_races: list[dict], factors: dict, cfg: dict) -> dict:
    """過去の答え合わせ。{(region, bet): {戻りの帯: {"n", "hits", "pay"}}}。past_races = [{region, horses, finish, pays}](horses は ev_rows と同じ形)。"""
    out: dict = {}
    for race in past_races:
        for r in _ev_basic(race["region"], race["horses"], factors, cfg):
            fin = race["finish"].get(r["num"])
            for bet, hit, bet_name in (("win", fin == 1, "単勝"), ("place", fin is not None and fin <= 3, "複勝")):
                band = r[f"{bet}_band"]
                if band is None:
                    continue
                a = out.setdefault((race["region"], bet), {}).setdefault(band, {"n": 0, "hits": 0, "pay": 0})
                a["n"] += 1
                a["hits"] += bool(hit)
                a["pay"] += pay_of(race["pays"], bet_name, r["num"]) if hit else 0
    return out


def past_value(past: dict | None, region: str, bet: str, band: str | None, cfg: dict) -> float | None:
    """同じ帯の馬が過去に返した額(100 円あたり)。頭数 < ev_min_n なら None。"""
    a = ((past or {}).get((region, bet)) or {}).get(band) if band else None
    if not a or a["n"] < cfg["ev_min_n"]:
        return None
    return a["pay"] / a["n"] * (100 / cfg["unit_yen"])


def ev_rows(region: str, horses: list[dict], factors: dict, cfg: dict, past: dict | None = None) -> list[dict]:
    """馬ごとの行。horses = [{key, num, name, win, top3, win_odds, place_low}]。factors = {(region, key): {帯: 係数}}。
    戻り = 直した確率 × オッズ × unit_yen(オッズの無い物は None)。過去の実際 = 同じ戻りの帯の過去の額。並びは過去の実際(単勝)の高い順、同じなら馬番。"""
    rows = _ev_basic(region, horses, factors, cfg)
    for r in rows:
        r["win_past"] = past_value(past, region, "win", r["win_band"], cfg)
        r["place_past"] = past_value(past, region, "place", r["place_band"], cfg)
    rows.sort(key=lambda r: (-(r["win_past"] if r["win_past"] is not None else -1), r["num"] or 99))
    return rows


# ---- HTML -----------------------------------------------------------------------------------
HIT_NOTE = ("サイトが発走前に出した見込み(勝率・3着内率)を帯に分け、実際に来た割合と、その馬を 100 円ずつ買ったときの回収率(確定の払戻)。"
            "材料は発走前に出した予想だけ。頭数が少ない帯は値がぶれる。")
EV_NOTE = ("見込みの戻りは、的中率ページの実績で直した確率に発走前のオッズを掛けた額。過去の実際は、同じ見込みの帯の馬が過去に 100 円あたり実際に返した額。"
           "太字は過去の実際が 100 円以上のときだけ。目安で、買い目ではない。")
EV_NOTE2 = "オッズは発走 60 分前より後に取った物だけ使う。— は過去の同じ帯がまだ少ない。※ は帯の頭数が少なく確率を直していない。"
CSS = (".ev-hi{background:#ffffff0d}.ev-wait{color:var(--muted)}.evt td,.evt th{white-space:nowrap}"
       ".evt th.grp{text-align:center;border-bottom:1px solid #ffffff22}")


def pct(x, d=1) -> str:
    return "—" if x is None else f"{x * 100:.{d}f}%"


def yen(x) -> str:
    return "—" if x is None else f"{x:.0f}円"


def td(s: str) -> str:
    return f"<td class='num'>{s}</td>"


def fmt_pt(x) -> str:
    return "—" if x is None else f"{x * 100:+.1f}pt"


def fmt_odds(x) -> str:
    return "—" if not x else f"{x:.1f}"


def bold_yen(x) -> str:
    return f"<b>{yen(x)}</b>" if (x or 0) >= HI else yen(x)


def _tr(cells: list[str], cls: str = "") -> str:
    return f"<tr{' class=' + chr(39) + cls + chr(39) if cls else ''}>" + "".join(cells) + "</tr>"


def hit_table_html(t: dict, cfg: dict, bet_name: str, by: str) -> str:
    rows = t[by]
    if not rows:
        return "<p class='note'>まだ結果の出たレースがありません。</p>"
    order = [band_label(lo, hi) for lo, hi in cfg["bands"]] if by == "bands" else list(MARKS)
    trs = []
    for k in [k for k in order if k in rows]:
        a = rows[k]
        n, exp, act = a["n"], a["p_sum"] / a["n"], a["hits"] / a["n"]
        few = f" <span class='note'>{FEW}</span>" if n < cfg["min_n"] else ""
        trs.append(_tr([f"<td class='l'>{e(k)}{few}</td>", td(str(n)), td(pct(exp)), td(f"<b>{pct(act)}</b>"),
                        td(f"{(act - exp) * 100:+.1f}pt"), td(pct(a["pay"] / (n * cfg["unit_yen"])))]))
    head = "見込みの帯" if by == "bands" else "印"
    return (f"<div class='tablewrap'><table class='evt'><tr><th>{head}</th><th>頭数</th><th>見込み</th><th>実際</th><th>差</th>"
            f"<th>{e(bet_name)}の回収率</th></tr>" + "".join(trs) + "</table></div>")


def hit_page(page, tables: dict, cfg: dict, counts: dict | None = None) -> str:
    """的中率ページ。page = build_site.page。counts = {region: 数えたレース数}(注記)。"""
    parts = [f"<h1>的中率</h1><p class='note'>{e(HIT_NOTE)}</p>"]
    for region, rname in REGIONS:
        n = (counts or {}).get(region)
        parts.append(f"<section class='panel'><div class='ph'><div><h2>{e(rname)}</h2>"
                     + (f"<p>結果の出たレース {n}</p>" if n is not None else "") + "</div></div>")
        for key, kname, bet in KEYS:
            t = tables[(region, key)]
            parts.append(f"<div class='body'><h3>{e(kname)}</h3></div>" + hit_table_html(t, cfg, bet, "bands")
                         + "<div class='body'><p class='note'>印ごと</p></div>" + hit_table_html(t, cfg, bet, "marks"))
        parts.append("</section>")
    return page("的中率", "".join(parts), active="hit")


def past_table_html(past: dict | None, cfg: dict) -> str:
    """ページの上の答え合わせの表(地域 × 券種)。"""
    blocks = []
    for region, rname in REGIONS:
        for bet, bname in BETS:
            t = (past or {}).get((region, bet)) or {}
            trs = []
            for lo, hi in cfg["ev_bands"]:
                b = ev_band_label(lo, hi)
                a = t.get(b)
                if not a:
                    continue
                v = a["pay"] / a["n"] * (100 / cfg["unit_yen"])
                shown = (bold_yen(v) if a["n"] >= cfg["ev_min_n"] else f"{yen(v)} <span class='note'>{FEW}</span>")
                trs.append(_tr([f"<td class='l'>{e(b)}</td>", td(str(a["n"])), td(str(a["hits"])), td(shown)]))
            body = ("<div class='tablewrap'><table class='evt'><tr><th>見込みの戻り</th><th>頭数</th><th>当たり</th><th>実際に返した額</th></tr>"
                    + "".join(trs) + "</table></div>") if trs else "<p class='note'>まだ記録がありません。</p>"
            blocks.append(f"<div class='body'><h3>{e(rname)} {e(bname)}</h3></div>{body}")
    return ("<section class='panel'><div class='ph'><div><h2>過去の答え合わせ</h2><p>見込みの戻りの帯ごとに、過去に実際に返した額(100円あたり)</p>"
            "</div></div>" + "".join(blocks) + "</section>")


def ev_race_html(race: dict, rows: list[dict]) -> str:
    """1 レースの表。race = {rid, label, href, post, odds_at}。"""
    head = f"<div class='ph'><div><h2><a href='{e(race.get('href') or '#')}'>{e(race['label'])}</a></h2>"
    head += f"<p>発走 {e(race.get('post') or '—')}" + (f" / オッズ {e(race['odds_at'])}" if race.get("odds_at") else "") + "</p></div></div>"
    if not any(r["win_odds"] or r["place_low"] for r in rows):
        return f"<section class='panel'>{head}<p class='note ev-wait'>オッズ待ち</p></section>"
    th = ("<tr><th rowspan='2'>馬番</th><th rowspan='2'>馬名</th><th rowspan='2'>印</th><th class='grp' colspan='3'>単勝</th>"
          "<th class='grp' colspan='3'>複勝</th><th rowspan='2'>勝率</th><th rowspan='2'>市場</th><th rowspan='2'>差</th><th rowspan='2'>3着内率</th></tr>"
          "<tr><th>オッズ</th><th>見込み</th><th>過去の実際</th><th>下限</th><th>見込み</th><th>過去の実際</th></tr>")
    trs = []
    for r in rows:
        hi = "ev-hi" if (r["win_past"] or 0) >= HI or (r["place_past"] or 0) >= HI else ""
        cells = [td(e(r["num"])), f"<td class='l'>{e(r['name'])}</td>", f"<td>{e(r['mark'] or '')}</td>",
                 td(fmt_odds(r["win_odds"])), td(yen(r["win_ev"])), td(bold_yen(r["win_past"])),
                 td(fmt_odds(r["place_low"])), td(yen(r["place_ev"])), td(bold_yen(r["place_past"])),
                 td(pct(r["win_p"]) + ("" if r["win_adj"] else "※")), td(pct(r["mkt_p"])), td(fmt_pt(r["diff"])),
                 td(pct(r["top3_p"]) + ("" if r["top3_adj"] else "※"))]
        trs.append(_tr(cells, hi))
    return f"<section class='panel'>{head}<div class='tablewrap'><table class='evt'>{th}" + "".join(trs) + "</table></div></section>"


def ev_page(page, races: list[dict], factors: dict, cfg: dict, past: dict | None = None) -> str:
    """期待値ページ。races = [{region, rid, label, href, post, odds_at, horses}](発走の順)。past = past_table の結果。"""
    parts = [f"<h1>期待値</h1><p class='note'>{e(EV_NOTE)}</p><p class='note'>{e(EV_NOTE2)}</p>", past_table_html(past, cfg)]
    if not races:
        parts.append("<div class='card'>今日の発走前のレースはありません。</div>")
    for race in races:
        parts.append(ev_race_html(race, ev_rows(race["region"], race["horses"], factors, cfg, past)))
    return page("期待値", "".join(parts), active="ev")


# ---- 材料(build_site・site_nar から呼ぶ) ----------------------------------------------------
def _jra_pred(row: dict):
    """(表示した発走前の予想の行 or None, 確率)。発走後に作った物・一括の予想は None。"""
    a1 = row.get("a1")
    if not a1 or a1[1] not in ("pre", "auto") or row.get("post_hoc"):
        return None, {}
    try:
        probs = json.loads(a1[0]["probs_json"]) if a1[0]["probs_json"] else {}
    except (TypeError, ValueError, KeyError, IndexError):
        return None, {}
    return a1[0], probs


def _col(r, k):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def _jra_odds(pred, row: dict, t10: tuple[dict, str | None], cfg: dict):
    """(単勝の引き方 f(馬名, 馬番), オッズの時点 or None)。11/08 の決め(設計 7 章):
    1) 10 分前の JRA 公式(keiba_odds.db の T-10)の単勝が 2 頭以上あればそれ。時点は JRA の「HH時MM分現在」。
    2) 無ければ netkeiba の発走前の版。**新しさは取得の時刻で見る**(発走の odds_max_age_min 分前より後)。netkeiba の中間オッズは
       値の時点が 1〜2 時間前のまま(11/08 に確かめた: 取得が発走 10〜30 分前の版でも時点は 60〜120 分前)なので、時点では切らない。
    3) どちらも無ければ None(朝の版だけのレースはオッズ待ち)。"""
    q, at = t10
    if sum(1 for v in (q or {}).values() if v.get("win")) >= 2:
        return (lambda name, num: (q.get(num) or {}).get("win")), at
    if pred is not None and fresh(_col(pred, "odds_fetched_at"), row.get("post_time"), cfg["odds_max_age_min"]):
        try:
            odds = json.loads(pred["odds_json"]) if pred["odds_json"] else {}
        except (TypeError, ValueError, KeyError):
            odds = {}
        if odds:
            return (lambda name, num: odds.get(name)), _col(pred, "odds_as_of") or _col(pred, "odds_fetched_at")
    return (lambda name, num: None), None


def _jra_horses(row: dict, probs: dict, win_of=None, pl: dict | None = None, with_name: bool = True) -> tuple[list[dict], dict]:
    """馬番は entries の行(結果の取り込みの後)、無ければ出馬表の情報(row["meta"]["horses"]、build_site.horse_num と同じ順)。
    発走前のレースは entries の行がまだ無い(11/08 に確かめた)。win_of(馬名, 馬番) → 単勝、pl = {馬番: 複勝の下限}。"""
    by_id = (row.get("res") or {}).get("by_id") or {}
    meta_h = (row.get("meta") or {}).get("horses") or {}
    win_of = win_of or (lambda name, num: None)
    pl = pl or {}
    horses, finish = [], {}
    for hid, v in probs.items():
        ent = by_id.get(hid) or {}
        num = ent.get("num") or (meta_h.get(v.get("name")) or {}).get("num")
        if ent.get("scratched") or not num:
            continue
        try:
            num = int(num)
        except (TypeError, ValueError):
            continue
        horses.append({"key": hid, "num": num, "name": v.get("name") if with_name else None, "win": v.get("win"), "top3": v.get("top3"),
                       "win_odds": win_of(v.get("name"), num), "place_low": pl.get(num)})
        finish[num] = ent.get("finish")
    return horses, finish


def _place_lows(t10: tuple[dict, str | None]) -> dict:
    return {n: v["place_low"] for n, v in (t10[0] or {}).items() if v.get("place_low")}


def jra_records(rows_all: list[dict]) -> tuple[list[dict], int]:
    """中央の記録(表示した発走前の予想 × 確定の結果)。(記録, レース数)。"""
    recs, n = [], 0
    for row in rows_all:
        if not (row.get("res") or {}).get("done"):
            continue
        pred, probs = _jra_pred(row)
        if pred is None or not probs:
            continue
        horses, finish = _jra_horses(row, probs)
        if not horses:
            continue
        pays = {(b, str(int(c))): y for (b, c), y in ((row.get("res") or {}).get("pay_keys") or {}).items() if str(c).isdigit()}
        recs += records_from_race("jra", horses, finish, pays)
        n += 1
    return recs, n


def jra_past(rows_all: list[dict], t10_of, cfg: dict) -> list[dict]:
    """過去の答え合わせの材料(中央)。結果の出たレースで、表示した発走前の予想の確率 × そのときのオッズ(_jra_odds の決め)。
    t10_of(rid) → ({馬番: {"win", "place_low"}}, 時点)。単勝も複勝も無いレースは入れない。"""
    out = []
    for row in rows_all:
        res = row.get("res") or {}
        if not res.get("done"):
            continue
        pred, probs = _jra_pred(row)
        if pred is None or not probs:
            continue
        t10 = t10_of(row["rid"]) or ({}, None)
        win_of, at = _jra_odds(pred, row, t10, cfg)
        pl = _place_lows(t10)
        if at is None and not pl:
            continue
        horses, finish = _jra_horses(row, probs, win_of, pl, with_name=False)
        pays = {(b, str(int(c))): y for (b, c), y in (res.get("pay_keys") or {}).items() if str(c).isdigit()}
        out.append({"region": "jra", "horses": horses, "finish": finish, "pays": pays})
    return out


def jra_today(rows: list[dict], t10_of, cfg: dict | None = None) -> list[dict]:
    """今日の中央の発走前のレースの材料。t10_of(rid) → ({馬番: {"win", "place_low"}}, 時点)(無ければ ({}, None))。
    単勝は _jra_odds の決め(10 分前の JRA 公式 → 発走 60 分前より後に取った netkeiba の版 → 無ければオッズ待ち)。"""
    cfg = {"odds_max_age_min": 60, **(cfg or {})}
    out = []
    for row in rows:
        if (row.get("res") or {}).get("done"):
            continue
        pred, probs = _jra_pred(row)
        if pred is None and row.get("a1"):  # 一括の予想だけのレース(朝): 確率はあるがオッズは 10 分前の JRA 公式だけ
            try:
                probs = json.loads(row["a1"][0]["probs_json"]) if row["a1"][0]["probs_json"] else {}
            except (TypeError, ValueError, KeyError, IndexError):
                probs = {}
        elif pred is None:
            continue
        t10 = t10_of(row["rid"]) or ({}, None)
        win_of, at = _jra_odds(pred, row, t10, cfg)
        horses, _finish = _jra_horses(row, probs, win_of, _place_lows(t10))
        pt = row.get("post_time")
        out.append({"region": "jra", "rid": row["rid"], "label": f"{row['track']} {row['r']}R", "href": f"race_{row['rid']}.html",
                    "post": pt[11:16] if pt and len(pt) >= 16 else None, "odds_at": (at or "")[11:16] or None,
                    "horses": horses, "sort": pt or ""})
    return out


def upcoming(races: list[dict], now: datetime | None) -> list[dict]:
    """発走の時刻が今より後のレースだけ(発走が分からないレースは残す)。発走の順に並べる。"""
    out = []
    for r in races:
        s = r.get("sort") or ""
        try:
            if now is not None and s and datetime.fromisoformat(s) <= now:
                continue
        except ValueError:
            pass
        out.append(r)
    out.sort(key=lambda r: r.get("sort") or "")
    return out


def odds_reader(odds_db: Path):
    """keiba_odds.db の 10 分前(JRA 公式、T-10)の単勝・複勝の下限と、その時点を読む関数を返す。読み取り専用。
    read(rid) → ({馬番: {"win", "place_low"}}, 時点 or None)。表が無い・読めなければ ({}, None)。"""
    import sqlite3
    if odds_db is None or not Path(odds_db).exists():
        return lambda rid: ({}, None)
    try:
        conn = sqlite3.connect(f"file:{Path(odds_db).as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return lambda rid: ({}, None)

    def read(rid: str) -> tuple[dict, str | None]:
        try:
            q: dict[int, dict] = {}
            for n, bt, lo in conn.execute(
                    "SELECT horse_number, bet_type, odds_low FROM odds_capture_quotes WHERE race_id=? AND target_label='T-10'"
                    " AND odds_low IS NOT NULL AND invalid_reason IS NULL AND (is_scratched_display IS NULL OR is_scratched_display=0)", (rid,)):
                if n is None or bt not in ("win", "place"):
                    continue
                q.setdefault(int(n), {"win": None, "place_low": None})["win" if bt == "win" else "place_low"] = float(lo)
            row = conn.execute("SELECT odds_as_of FROM odds_capture_runs WHERE race_id=? AND target_label='T-10'", (rid,)).fetchone()
            return q, (row[0] if row else None)
        except sqlite3.Error:
            return {}, None
    return read
