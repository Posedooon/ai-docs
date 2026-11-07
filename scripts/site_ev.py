"""phase234 的中率ページ(hit.html)と期待値ページ(ev.html)。表示だけ(設計 reports/phase234_hit_ev_pages_design.md)。

- 的中率: サイトが発走前に出した見込み(勝率・3着内率)を帯に分け、実際に来た割合と 100 円ずつ買ったときの回収率(確定の払戻)。
  材料は前向きの記録だけ(中央 predictions の発走前の版、地方 nar_predictions の post_hoc でない版)。
- 期待値: 今日の発走前のレースの馬ごとに、見込みを帯の実績で直した値 × 発走前のオッズ = 100 円あたりの戻り。
  直すのは 帯の頭数 ≥ min_n のときだけ(少なければそのまま、印をつける)。地方の複勝は発走前のオッズが無いので出さない(phase235 で足す)。
- 確率・判定・買い目・記録・自動投票は変えない。ページの言葉は普通の言葉(「校正」「EV」「A1」「土台」は出さない)。
"""
from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "ev_bands.json"
MARKS = ("◎", "○", "▲", "△", "☆")
KEYS = (("win", "勝率", "単勝"), ("top3", "3着内率", "複勝"))
REGIONS = (("jra", "中央"), ("nar", "地方"))
FEW = "まだ少ない"


def e(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def load_config(path: Path = CONFIG) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    return {"bands": [tuple(b) for b in cfg["bands"]], "min_n": int(cfg["min_n"]), "unit_yen": int(cfg.get("unit_yen", 100))}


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


def marks_by_top3(horses: list[dict]) -> dict:
    """{馬のキー: 印}。3着内率の高い順に ◎○▲△☆(サイトの表と同じ並び)。"""
    order = sorted((h for h in horses if h.get("top3") is not None), key=lambda h: -h["top3"])
    return {h["key"]: MARKS[i] for i, h in enumerate(order[:len(MARKS)])}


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


# ---- 今日の行 -------------------------------------------------------------------------------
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


def ev_rows(region: str, horses: list[dict], factors: dict, cfg: dict) -> list[dict]:
    """馬ごとの行。horses = [{key, num, name, win, top3, win_odds, place_low}]。factors = {(region, key): {帯: 係数}}。
    戻り = 直した確率 × オッズ × unit_yen。オッズの無い物は None。"""
    unit = cfg["unit_yen"]
    marks = marks_by_top3(horses)
    mkt = market_probs({h["key"]: h.get("win_odds") for h in horses})
    rows = []
    for h in horses:
        pw, aw = adjusted(h.get("win"), band_of(h.get("win"), cfg["bands"]), factors.get((region, "win"), {}))
        p3, a3 = adjusted(h.get("top3"), band_of(h.get("top3"), cfg["bands"]), factors.get((region, "top3"), {}))
        wo, pl = h.get("win_odds"), h.get("place_low")
        rows.append({"num": h["num"], "name": h.get("name"), "mark": marks.get(h["key"]), "win_p": pw, "win_adj": aw,
                     "mkt_p": mkt.get(h["key"]), "diff": (pw - mkt[h["key"]]) if (pw is not None and h["key"] in mkt) else None,
                     "win_odds": wo, "win_ev": (pw * wo * unit) if (pw is not None and wo) else None,
                     "top3_p": p3, "top3_adj": a3, "place_low": pl, "place_ev": (p3 * pl * unit) if (p3 is not None and pl) else None})
    rows.sort(key=lambda r: -(r["win_ev"] or -1))
    return rows


# ---- HTML -----------------------------------------------------------------------------------
HIT_NOTE = ("サイトが発走前に出した見込み(勝率・3着内率)を帯に分け、実際に来た割合と、その馬を 100 円ずつ買ったときの回収率(確定の払戻)。"
            "材料は発走前に出した予想だけ。頭数が少ない帯は値がぶれる。")
EV_NOTE = ("今日のレースの馬ごとに、見込みを的中率ページの実績で直した値 × 発走前のオッズ = 100 円あたりの戻り(見込み)。"
           "目安で、買い目ではない。前に試した表示では、モデルが市場より強気な馬ほど回収率が低かった。発走前のオッズは確定より高めに出る。")
ADJ_NOTE = "※ = 帯の頭数がまだ少ないので直していない(見込みのまま)"
CSS = ".ev-hi{font-weight:900}.ev-wait{color:var(--muted)}.evt td,.evt th{white-space:nowrap}"


def pct(x, d=1) -> str:
    return "—" if x is None else f"{x * 100:.{d}f}%"


def yen(x) -> str:
    return "—" if x is None else f"{x:.0f}円"


HI = 100  # 戻りがこの円以上なら太字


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
    if by == "bands":
        order = [band_label(lo, hi) for lo, hi in cfg["bands"]]
    else:
        order = list(MARKS)
    trs = []
    for k in [k for k in order if k in rows]:
        a = rows[k]
        n, exp, act = a["n"], a["p_sum"] / a["n"], a["hits"] / a["n"]
        few = f" <span class='note'>{FEW}</span>" if n < cfg["min_n"] else ""
        trs.append(_tr([f"<td class='l'>{e(k)}{few}</td>", f"<td class='num'>{n}</td>", f"<td class='num'>{pct(exp)}</td>",
                        f"<td class='num'><b>{pct(act)}</b></td>", f"<td class='num'>{(act - exp) * 100:+.1f}pt</td>",
                        f"<td class='num'>{pct(a['pay'] / (n * cfg['unit_yen']))}</td>"]))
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


def ev_race_html(race: dict, rows: list[dict], region: str) -> str:
    """1 レースの表。race = {rid, label, href, post, odds_at}。"""
    head = f"<div class='ph'><div><h2><a href='{e(race.get('href') or '#')}'>{e(race['label'])}</a></h2>"
    head += f"<p>発走 {e(race.get('post') or '—')}" + (f" / オッズ {e(race['odds_at'])}" if race.get("odds_at") else "") + "</p></div></div>"
    if not any(r["win_odds"] for r in rows):
        return f"<section class='panel'>{head}<p class='note ev-wait'>オッズ待ち</p></section>"
    ths = ["馬番", "馬名", "印", "勝率", "市場", "差", "単勝", "戻り(単勝)", "3着内率"]
    if region == "jra":
        ths += ["複勝(下限)", "戻り(複勝)"]
    trs = []
    for r in rows:
        hi = "ev-hi" if (r["win_ev"] or 0) >= HI or (r["place_ev"] or 0) >= HI else ""
        cells = [td(e(r["num"])), f"<td class='l'>{e(r['name'])}</td>", f"<td>{e(r['mark'] or '')}</td>",
                 td(pct(r["win_p"]) + ("" if r["win_adj"] else "※")), td(pct(r["mkt_p"])), td(fmt_pt(r["diff"])),
                 td(fmt_odds(r["win_odds"])), td(bold_yen(r["win_ev"])), td(pct(r["top3_p"]) + ("" if r["top3_adj"] else "※"))]
        if region == "jra":
            cells += [td(fmt_odds(r["place_low"])), td(bold_yen(r["place_ev"]))]
        trs.append(_tr(cells, hi))
    return (f"<section class='panel'>{head}<div class='tablewrap'><table class='evt'><tr>" + "".join(f"<th>{h}</th>" for h in ths)
            + "</tr>" + "".join(trs) + "</table></div></section>")


def ev_page(page, races: list[dict], factors: dict, cfg: dict) -> str:
    """期待値ページ。races = [{region, rid, label, href, post, odds_at, horses}](発走の順)。"""
    parts = [f"<h1>期待値</h1><p class='note'>{e(EV_NOTE)}</p><p class='note'>{e(ADJ_NOTE)}。地方の複勝は発走前のオッズを取っていないので出していない。</p>"]
    if not races:
        parts.append("<div class='card'>今日の発走前のレースはありません。</div>")
    for race in races:
        parts.append(ev_race_html(race, ev_rows(race["region"], race["horses"], factors, cfg), race["region"]))
    return page("期待値", "".join(parts), active="ev")


# ---- 材料(build_site・site_nar から呼ぶ) ----------------------------------------------------
def jra_records(rows_all: list[dict]) -> tuple[list[dict], int]:
    """中央の記録(表示した発走前の予想 × 確定の結果)。(記録, レース数)。"""
    recs, n = [], 0
    for row in rows_all:
        a1 = row.get("a1")
        res = row.get("res") or {}
        if not a1 or a1[1] not in ("pre", "auto") or row.get("post_hoc") or not res.get("done"):
            continue
        try:
            probs = json.loads(a1[0]["probs_json"]) if a1[0]["probs_json"] else {}
        except (TypeError, ValueError, KeyError, IndexError):
            continue
        horses, finish = [], {}
        for hid, v in probs.items():
            ent = (res.get("by_id") or {}).get(hid)
            if not ent or ent.get("scratched") or not ent.get("num"):
                continue
            horses.append({"key": hid, "num": ent["num"], "win": v.get("win"), "top3": v.get("top3")})
            finish[ent["num"]] = ent.get("finish")
        if not horses:
            continue
        pays = {(b, str(int(c))): y for (b, c), y in (res.get("pay_keys") or {}).items() if str(c).isdigit()}
        recs += records_from_race("jra", horses, finish, pays)
        n += 1
    return recs, n


def jra_today(rows: list[dict], place_low_of) -> list[dict]:
    """今日の中央の発走前のレースの材料。place_low_of(rid) → {馬番: 複勝の下限}(無ければ {})。"""
    out = []
    for row in rows:
        a1 = row.get("a1")
        if not a1 or (row.get("res") or {}).get("done"):
            continue
        try:
            probs = json.loads(a1[0]["probs_json"]) if a1[0]["probs_json"] else {}
            odds = json.loads(a1[0]["odds_json"]) if a1[0]["odds_json"] else {}
        except (TypeError, ValueError, KeyError, IndexError):
            continue
        by_id = (row.get("res") or {}).get("by_id") or {}
        pl = place_low_of(row["rid"]) or {}
        horses = []
        for hid, v in probs.items():
            ent = by_id.get(hid) or {}
            if ent.get("scratched"):
                continue
            num = ent.get("num")
            horses.append({"key": hid, "num": num, "name": v.get("name"), "win": v.get("win"), "top3": v.get("top3"),
                           "win_odds": odds.get(v.get("name")), "place_low": pl.get(num) if num else None})
        pt = row.get("post_time")
        out.append({"region": "jra", "rid": row["rid"], "label": f"{row['track']} {row['r']}R", "href": f"race_{row['rid']}.html",
                    "post": pt[11:16] if pt and len(pt) >= 16 else None, "odds_at": (a1[0]["odds_as_of"] or "")[11:16] or None,
                    "horses": horses, "sort": pt or ""})
    return out


def place_low_reader(odds_db: Path):
    """keiba_odds.db の 10 分前の複勝の下限を読む関数を返す(無ければ空を返す関数)。読み取り専用。"""
    import sqlite3
    if odds_db is None or not Path(odds_db).exists():
        return lambda rid: {}
    try:
        conn = sqlite3.connect(f"file:{Path(odds_db).as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return lambda rid: {}

    def read(rid: str) -> dict:
        try:
            return {int(n): float(lo) for n, lo in conn.execute(
                "SELECT horse_number, odds_low FROM odds_capture_quotes WHERE race_id=? AND bet_type='place' AND odds_low IS NOT NULL"
                " AND (is_scratched_display IS NULL OR is_scratched_display=0)", (rid,)) if n is not None}
        except sqlite3.Error:
            return {}
    return read
