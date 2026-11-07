"""サイトのばんえい(帯広)のページ(reports/phase229_banei_display_design.md)。build_site.build から呼ぶ。表示だけ。

- 予想なし: ◎・推定の確率・判定・買い目・札は出さない(承認したモデルが無い。phase210 の確かめは 2027-03)。
- 出す物は記録した物を読むだけ(新しい取得は無い):
  発走前の出馬表とオッズ = data/banei_odds/banei_odds.db(phase208)、近 5 走・確定 = keiba_nar.db、
  通過(第2障害の手前・頂上)と上り = D:\\keiba_banei\\banei_db.db(phase210、その日より前の走りだけ)。
- どの DB も mode=ro・timeout 5 秒。開けなければその欄を「—」か 1 行の注意にして、他のページは作る。
"""
from __future__ import annotations

import logging
import re
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ODDS_DB = ROOT / "data" / "banei_odds" / "banei_odds.db"
PASS_DB = Path(r"D:\keiba_banei\banei_db.db")
JST = timezone(timedelta(hours=9))
TRACK = "帯広"
LAST_N = 5
MOVE = 0.2  # 単勝の倍率が 2 割以上動いたら色を付ける
LABEL_TEXT = {"morning": "朝", "m60": "60分前", "m30": "30分前", "m20": "20分前", "m10": "10分前", "m5": "5分前"}
_WATER = re.compile(r"水分量\s*[:：]\s*([\d.]+)")
COURSE_SRC = "https://www.banei-keiba.or.jp/spot_course.php"  # 11/07 に 1 回読んだ公式のコース案内(数字は設計書 1 章)


def _bs():
    import build_site
    return build_site


def _ro(path: Path) -> sqlite3.Connection | None:
    if not Path(path).exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)
        conn.execute("SELECT 1").fetchone()
        return conn
    except sqlite3.Error:
        return None


# ---- 読み込み -------------------------------------------------------------------------------------


def rid_date(rid: str) -> str:
    return f"{rid[:4]}-{rid[6:8]}-{rid[8:10]}"


def parse_snap(html: str, rid: str) -> dict:
    """出馬表 1 ページ → {"race", "post", "water", "entries"}。読めない値は None(推定で埋めない)。"""
    from keiba_ai import nar
    lg = logging.getLogger("keiba_ai.parser")
    old = lg.level
    lg.setLevel(logging.ERROR)  # ばんえいの RaceData01 は距離の形が平地と違い、毎回警告が出る(読めない値は None のまま)
    try:
        p = nar.parse_nar_shutuba(html, rid)
    finally:
        lg.setLevel(old)
    m = _WATER.search(re.sub(r"<[^>]+>", " ", html or ""))
    return {"race": p["race"], "post": p["post_time"], "water": float(m.group(1)) if m else None, "entries": p["entries"]}


def load_snaps(conn: sqlite3.Connection, day: str | None = None) -> dict[str, dict]:
    """{race_id: {"last": 最後の snap, "m60": 60 分前(無ければ朝)の snap}}。snap = {"id","label","fetched_at","body","win"}。"""
    q = "SELECT id, race_id, label, fetched_at, body FROM snap"
    args: tuple = ()
    if day:
        ymd = day.replace("-", "")
        q += " WHERE race_id LIKE ?"
        args = (f"{ymd[:4]}65{ymd[4:]}%",)
    by: dict[str, list] = {}
    for sid, rid, label, at, body in conn.execute(q + " ORDER BY id", args):
        by.setdefault(rid, []).append({"id": sid, "label": label, "fetched_at": at, "body": body})
    out = {}
    for rid, ss in by.items():
        named = [s for s in ss if s["label"] in LABEL_TEXT]
        if not named:
            continue
        last = named[-1]
        first = next((s for s in named if s["label"] == "m60"), None) or next((s for s in named if s["label"] == "morning"), None)
        for s in {id(x): x for x in (last, first) if x}.values():
            s["win"] = {n: {"odds": o, "pop": p, "bw": bw, "bwd": d, "scr": sc} for n, o, p, bw, d, sc in conn.execute(
                "SELECT horse_number, win_odds, popularity, body_weight, body_weight_diff, scratched FROM snap_win WHERE snap_id=?", (s["id"],))}
        out[rid] = {"last": last, "m60": first if first is not last else None}
    return out


def days_of(conn: sqlite3.Connection) -> list[str]:
    ds = {rid_date(r) for (r,) in conn.execute("SELECT DISTINCT race_id FROM snap")}
    return sorted(ds)


def market_top3(odds: dict[int, float | None]) -> dict[int, float]:
    """単勝オッズ → 3着内の見込み(1/オッズを合計 1 にそろえ、Harville)。オッズの無い馬は入れない。"""
    q = {n: 1.0 / o for n, o in odds.items() if o and o > 0}
    s = sum(q.values())
    if not s:
        return {}
    p = {n: v / s for n, v in q.items()}
    out = {n: 0.0 for n in p}
    ns = list(p)
    for i in ns:
        out[i] += p[i]
        ri = 1 - p[i]
        for j in ns:
            if j == i or ri <= 0:
                continue
            pij = p[i] * p[j] / ri
            out[j] += pij
            rij = ri - p[j]
            for k in ns:
                if k in (i, j) or rij <= 0:
                    continue
                out[k] += pij * p[k] / rij
    return out


def past_runs(nar: sqlite3.Connection | None, pdb: sqlite3.Connection | None, horse_id: str | None, day: str) -> list[dict]:
    """その日より前の帯広の走り(新しい順に 5 つ)。通過・上りは banei_db の pass(無ければ None)。"""
    if nar is None or not horse_id:
        return []
    rows = nar.execute("SELECT e.race_id, e.horse_number, e.finish_position, "
                       "(SELECT COUNT(*) FROM entries x WHERE x.race_id = e.race_id) FROM entries e JOIN races r ON r.race_id = e.race_id "
                       "WHERE e.horse_id = ? AND r.track_code = '65' AND r.date < ? ORDER BY r.date DESC, e.race_id DESC LIMIT ?",
                       (horse_id, day, LAST_N)).fetchall()
    out = []
    for rid, num, fin, heads in rows:
        pa = None
        if pdb is not None:
            try:
                pa = pdb.execute("SELECT pass2, pass3, agari FROM pass WHERE race_id=? AND horse_number=?", (rid, num)).fetchone()
            except sqlite3.Error:
                pa = None
        out.append({"race_id": rid, "finish": fin, "heads": heads or None,
                    "pass2": pa[0] if pa else None, "pass3": pa[1] if pa else None, "agari": pa[2] if pa else None})
    return out


def _pos(runs: list[dict], key: str) -> str:
    """順位 ÷ 頭数の平均で前・中・後(3 等分)と平均の順位。2 走未満は「—」。"""
    v = [(r[key], r["heads"]) for r in runs if r.get(key) and r.get("heads")]
    if len(v) < 2:
        return "—"
    rel = sum(a / h for a, h in v) / len(v)
    side = "前" if rel <= 1 / 3 else "中" if rel <= 2 / 3 else "後"
    return f"{side}({sum(a for a, _ in v) / len(v):.1f})"


def _agari(runs: list[dict]) -> str:
    v = [r["agari"] for r in runs if r.get("agari")]
    return f"{sum(v) / len(v):.1f}" if len(v) >= 2 else "—"


def _recent(runs: list[dict]) -> str:
    return "-".join(str(r["finish"]) if r["finish"] else "取" for r in runs) or "—"


def race_rows(rid: str, sn: dict, nar: sqlite3.Connection | None, pdb: sqlite3.Connection | None) -> dict:
    """1 レースの表示の材料。"""
    last = sn["last"]
    p = parse_snap(zlib.decompress(last["body"]).decode("utf-8", "replace"), rid)
    day = rid_date(rid)
    win, w60 = last["win"], (sn["m60"] or {}).get("win") or {}
    active = {n: w for n, w in win.items() if not w["scr"]}
    mt = market_top3({n: w["odds"] for n, w in active.items()})
    horses = []
    for en in p["entries"]:
        n = en["horse_number"]
        w = win.get(n, {})
        runs = past_runs(nar, pdb, en.get("horse_id"), day)
        o5, o60 = w.get("odds"), (w60.get(n) or {}).get("odds")
        horses.append({"num": n, "frame": en.get("post_position"), "name": en.get("horse_name"), "jockey": en.get("jockey_name"),
                       "sexage": en.get("sex_age"), "kg": en.get("weight_carried"), "bw": w.get("bw"), "bwd": w.get("bwd"),
                       "pop": w.get("pop"), "o5": o5, "o60": o60, "top3": mt.get(n), "scr": bool(w.get("scr") or en.get("scratched")),
                       "recent": _recent(runs), "before": _pos(runs, "pass2"), "top": _pos(runs, "pass3"), "agari": _agari(runs)})
    horses.sort(key=lambda h: (h["scr"], h["pop"] or 99, h["num"] or 99))
    return {"rid": rid, "date": day, "r": int(rid[10:12]), "race": p["race"], "post": p["post"], "water": p["water"],
            "label": last["label"], "fetched_at": last["fetched_at"], "has60": sn["m60"] is not None, "horses": horses}


def most_bought(r: dict) -> dict | None:
    """60 分前(無ければ朝)から最後の時点までに単勝の倍率がいちばん下がった馬(2 割以上のときだけ)。"""
    best = None
    for h in r["horses"]:
        if h["scr"] or not h["o5"] or not h["o60"]:
            continue
        ratio = h["o5"] / h["o60"]
        if ratio <= 1 - MOVE and (best is None or ratio < best[0]):
            best = (ratio, h)
    return best[1] if best else None


# ---- ページ --------------------------------------------------------------------------------------


def _odds(x) -> str:
    return "—" if not x else f"{x:.1f}"


def _kg(x) -> str:
    return f"{x:.0f}" if x else "—"


def _move_cls(h: dict) -> str:
    if not h["o5"] or not h["o60"]:
        return ""
    ratio = h["o5"] / h["o60"]
    return " up" if ratio <= 1 - MOVE else " down" if ratio >= 1 + MOVE else ""


CSS = """
.tag.banei{background:#ffcc75;color:#0b1117;font-weight:900}
.race[data-region="banei"]{border-left:4px solid var(--amber);padding-left:10px}
.race[data-region="banei"] .rc-pick{flex-wrap:wrap;row-gap:2px}.rc-pick .bn-lbl{margin-left:0}
.rc-pick .bn-name{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
.rc-pick .bn-move{flex-basis:100%;color:var(--lime);font-size:12px;overflow-wrap:anywhere}
.bn-note{background:#1d1a12;border:1px solid #5a4a24;border-radius:10px;padding:12px 16px;margin:0 0 14px}
.bn-note b{color:var(--amber)}.bn-note p{margin:4px 0 0;color:#d9cfb8;font-size:14px}
.bn-tbl td,.bn-tbl th{white-space:nowrap}.bn-tbl .o.up{color:var(--lime);font-weight:900}.bn-tbl .o.down{color:var(--red);font-weight:900}
.bn-tbl tr.scr td{opacity:.45}.bn-course svg{width:100%;min-width:560px;height:auto;display:block}
"""


def course_svg(winter: bool) -> str:
    """コースの模式図。高さは公式の値(第1障害 1m・第2障害 1.6m・砂障害 0.5m)、横の位置は公式に無いので模式。"""
    sand = ("" if winter else "<path d='M860 150 Q885 128 910 150' fill='none' stroke='#83c9ff' stroke-width='3'/>"
            "<text x='885' y='118' fill='#a9b6c0' font-size='13' text-anchor='middle'>砂障害 0.5m</text>")
    return ("<div class='bn-course' style='overflow-x:auto;margin:0 14px'><svg viewBox='0 0 1000 205' role='img' "
            "aria-label='ばんえいのコースの模式図: スタートから第1障害・中間点・第2障害を越えてゴールまでの直線 200m'>"
            "<line x1='20' y1='150' x2='980' y2='150' stroke='#2a3945' stroke-width='2'/>"
            "<path d='M20 150 L180 150 Q230 105 280 150 L560 150 Q640 55 720 150 L980 150' fill='none' stroke='#83c9ff' stroke-width='4'/>"
            + sand +
            "<line x1='20' y1='40' x2='20' y2='160' stroke='#c5f36b' stroke-width='2'/><line x1='980' y1='40' x2='980' y2='160' stroke='#c5f36b' stroke-width='2'/>"
            "<text x='26' y='34' fill='#c5f36b' font-size='15'>スタート</text><text x='974' y='34' fill='#c5f36b' font-size='15' text-anchor='end'>ゴール</text>"
            "<text x='230' y='96' fill='#edf3f6' font-size='15' text-anchor='middle'>第1障害 1m</text>"
            "<text x='640' y='46' fill='#edf3f6' font-size='15' text-anchor='middle'>第2障害 1.6m</text>"
            "<line x1='500' y1='140' x2='500' y2='160' stroke='#a9b6c0' stroke-width='2'/><text x='500' y='130' fill='#a9b6c0' font-size='13' text-anchor='middle'>中間点</text>"
            "<line x1='540' y1='150' x2='540' y2='178' stroke='#ffcc75' stroke-width='2' stroke-dasharray='4 4'/>"
            "<text x='540' y='196' fill='#ffcc75' font-size='13' text-anchor='middle'>① 手前</text>"
            "<line x1='640' y1='102' x2='640' y2='178' stroke='#ffcc75' stroke-width='2' stroke-dasharray='4 4'/>"
            "<text x='660' y='196' fill='#ffcc75' font-size='13'>② 頂上</text>"
            "<text x='800' y='140' fill='#a9b6c0' font-size='13' text-anchor='middle'>③ 上り(頂上 → ゴール)</text></svg></div>")


def _winter(day: str) -> bool:
    """砂障害を描かない時期。ヒーティングの期間は公式に日付が無いので、12〜3 月を冬として扱う(図だけ)。"""
    return int(day[5:7]) in (12, 1, 2, 3)


def result_of(nar: sqlite3.Connection | None, r: dict) -> dict | None:
    if nar is None:
        return None
    import site_nar
    try:
        return site_nar.race_result(nar, r["rid"], r["date"])
    except sqlite3.Error:
        return None


def payout_html(res: dict | None, r: dict) -> str:
    bs = _bs()
    e = bs.e
    if not res or not res.get("pays"):
        return ""
    import site_nar
    names = {h["num"]: h["name"] for h in r["horses"]}
    frames = res.get("frames") or {h["num"]: h["frame"] for h in r["horses"]}
    trs = []
    for bt, combo, yen, ninki in sorted(res["pays"], key=lambda p: (site_nar.BET_ORDER.index(p[0]) if p[0] in site_nar.BET_ORDER else 99, p[1])):
        nums = [int(x) for x in str(combo).split("-") if x.isdigit()]
        label = ("枠 " + "-".join(bs.num_chip(n, n) for n in nums)) if bt == "枠連" else bs.combo_html([(n, frames.get(n), names.get(n)) for n in nums])
        trs.append(f"<tr><td>{e(bt)}</td><td class='l'>{label}</td><td class='num'>{yen:,}円</td>"
                   f"<td class='num note'>{e(str(ninki) + '人気' if ninki else '—')}</td></tr>")
    return bs.panel("払戻", "", "", "<div class='tablewrap'><table><tr><th>券種</th><th class='l'>馬番</th><th>払戻(100円)</th><th>人気</th></tr>"
                    + "".join(trs) + f"</table></div><div class='body'><p class='note'>{e(res['note'])}</p></div>", " style='margin-top:14px'")


def race_page(r: dict, res: dict | None, prev_r: dict | None, next_r: dict | None, pass_ok: bool) -> str:
    bs = _bs()
    e = bs.e
    race = r["race"]
    heads = sum(1 for h in r["horses"] if not h["scr"])
    sub = " · ".join(x for x in (r["date"], f"{r['post']} 発走" if r["post"] else None, "直線 200m(障害 2 つ)", f"{heads}頭",
                                 race.get("conditions")) if x)
    nav = ("<div class='links' style='margin:0 0 12px'>"
           + (f"<a href='banei_race_{prev_r['rid']}.html'>← {prev_r['r']}R</a>" if prev_r else "")
           + f"<a href='banei_day_{r['date'].replace('-', '')}.html'>帯広 {r['date'][5:].replace('-', '/')} 一覧</a>"
           + (f"<a href='banei_race_{next_r['rid']}.html'>{next_r['r']}R →</a>" if next_r else "")
           + f"<a href='{bs.NETKEIBA_NAR['result' if res else 'shutuba'].format(race_id=r['rid'])}' target='_blank' rel='noopener noreferrer'>netkeiba ↗</a></div>")
    note = ("<div class='bn-note'><b>AI の予想はなし(人気と過去走の参考だけ)</b><p>ばんえいは承認したモデルがまだ無い(通過順位のモデルの確かめは 2027-03)ため、"
            "◎・推定の確率・買い目は出していません。並びは発走前のオッズの人気順です。</p></div>")
    fav = next((h for h in r["horses"] if h["pop"] == 1 and not h["scr"]), None)
    mb = most_bought(r)
    kgs = [h["kg"] for h in r["horses"] if h["kg"] and not h["scr"]]
    lbl = LABEL_TEXT.get(r["label"], r["label"])
    stats = ("<div class='stats'>"
             + bs.stat("馬場水分", f"{r['water']:.1f}%" if r["water"] is not None else "—", "多いほど軽く速い馬場")
             + bs.stat("1番人気", f"{fav['num']} {e(fav['name'] or '')}" if fav else "—", f"単勝 {_odds(fav['o5'])} 倍({lbl})" if fav else "", "plain")
             + bs.stat("いちばん売れた馬", f"{mb['num']} {e(mb['name'] or '')}" if mb else "—",
                       f"単勝 {_odds(mb['o60'])} → {_odds(mb['o5'])} 倍" if mb else ("2 割以上下がった馬なし" if r["has60"] else "60 分前の記録なし"), "plain")
             + bs.stat("重量", f"{min(kgs):.0f}〜{max(kgs):.0f}" if kgs else "—", "kg(そりの重さ、騎手込み)", "plain")
             + "</div>")
    course = bs.panel("コースと通過の見どころ(参考)", "", "",
                      course_svg(_winter(r["date"]))
                      + "<div class='body'><p class='note'>高さは公式のコース案内の値(直線 200m・第1障害 1m・第2障害 1.6m"
                      + ("" if _winter(r["date"]) else "・ゴール前の砂障害 0.5m") + ")。障害の横の位置は公式に無いので模式。"
                      "① ② は過去 5 走の通過の平均の順位(前・中・後は頭数で 3 等分)、③ は過去 5 走の上り(第2障害の頂上からゴールの秒数)の平均。"
                      "どれも過去走の記述で、着順の見込みではない。</p></div>", " style='margin-top:14px'")
    fin = (res or {}).get("finish") or {}
    trs = []
    for h in r["horses"]:
        f = fin.get(h["num"]) if res and not res.get("cancelled") else None
        fin_html = bs.fin_badge(f) if res and h["num"] in fin else ""
        bw = f"{h['bw']:,}({h['bwd']:+d})" if h["bw"] and h["bwd"] is not None else (f"{h['bw']:,}" if h["bw"] else "—")
        trs.append(f"<tr{' class=scr' if h['scr'] else ''}><td>{fin_html}</td><td class='num'>{h['pop'] or '—'}</td><td>{bs.num_chip(h['num'], h['frame'])}</td>"
                   f"<td class='l'><b>{e(h['name'] or '')}</b>{' <span class=tag>取消</span>' if h['scr'] else ''}<br><small class='note'>{e(h['jockey'] or '')} · {e(h['sexage'] or '')}</small></td>"
                   f"<td class='num'>{_kg(h['kg'])}</td><td class='num'>{e(bw)}</td>"
                   f"<td class='num'><span class='note'>{_odds(h['o60'])} →</span> <span class='o{_move_cls(h)}'>{_odds(h['o5'])}</span></td>"
                   f"<td class='num'>{bs.pct(h['top3'])}</td><td>{e(h['recent'])}</td><td>{e(h['before'])}</td><td>{e(h['top'])}</td>"
                   f"<td class='num'>{e(h['agari'])}</td></tr>")
    first = "60分前" if r["has60"] else "朝"
    table = bs.panel("全頭の一覧", "", f"<span class='tag'>人気は{e(lbl)}</span>",
                     "<div class='tablewrap'><table class='bn-tbl' style='min-width:900px'><tr><th>着</th><th>人気</th><th>馬番</th><th class='l'>馬名 / 騎手 · 性齢</th>"
                     f"<th>重量</th><th>馬体重</th><th>単勝 {first}→{e(lbl)}</th><th>3着内率(オッズから)</th><th>近 5 走</th><th>① 手前</th><th>② 頂上</th><th>③ 上り</th></tr>"
                     + "".join(trs) + "</table></div><div class='body'><p class='note'>単勝の色: 緑 = 倍率が 2 割以上下がった(売れた)、赤 = 2 割以上上がった。"
                     "3着内率は単勝オッズを合計 1 にそろえて換算した市場の見込み(モデルの推定ではない)。近 5 走は帯広の走りで新しい順。"
                     "① ② ③ は過去 5 走の平均で、2 走未満は「—」。"
                     + ("" if pass_ok else "<b>通過の記録(D ドライブ)を読めないため、① ② ③ は出していない。</b>")
                     + f" オッズは {e((r['fetched_at'] or '')[11:16])} 取得の出馬表。確定の人気とずれることがある。</p></div>", " style='margin-top:14px'")
    bets = ""
    if getattr(bs, "site_bets", None) is not None:  # 自分の馬券(記録だけ)。kind は地方(user_bets.KINDS)、場で帯広と分かる
        try:
            ctx = {"rid": r["rid"], "kind": "nar", "date": r["date"], "track": TRACK, "r": r["r"],
                   "post_time": f"{r['date']} {r['post']}" if r["post"] else None, "context": {"verdict": None, "pick": None, "pick_num": None}}
            horses = sorted(({"num": h["num"], "frame": h["frame"], "name": h["name"] or "", "scratched": h["scr"]} for h in r["horses"]),
                            key=lambda h: h["num"] or 99)
            bets = bs.site_bets.card_for(ctx, horses, open_form=not (res and (res.get("full") or res.get("cancelled"))))
        except Exception:  # noqa: BLE001 - フォームが作れなくてもページは作る
            bets = ""
    title = f"{TRACK} {r['r']}R"
    head = bs.heading("RACE DETAIL · ばんえい(予想なし)", f"{e(title)} <span class='muted' style='font-size:18px'>{e(race.get('race_name') or '')}</span>", e(sub),
                      "<span class='tag banei'>ばんえい</span>")
    body = head + nav + note + stats + course + table + bets + payout_html(res, r)
    return bs.page(f"{title}(ばんえい)", body, active="banei")


def card(r: dict, res: dict | None) -> dict:
    """トップの一覧のカードの材料(build_site.race_card に渡す)。"""
    bs = _bs()
    e = bs.e
    fav = next((h for h in r["horses"] if h["pop"] == 1 and not h["scr"]), None)
    mb = most_bought(r)
    # 11/07 スマホで「売れている…」が折り返さず馬名が縦 1 文字ずつになった → 売れた馬は 2 行目(.bn-move)。1番人気と同じ馬なら名前を繰り返さない
    pick = (f"<span class='note bn-lbl'>1番人気</span> {bs.num_chip(fav['num'], fav['frame'])} <span class='bn-name'>{e(fav['name'] or '')}</span> "
            f"<span class='note'>単勝 {_odds(fav['o5'])}</span>") if fav else "<span class='note'>人気の記録なし</span>"
    if mb:
        who = "" if fav and mb["num"] == fav["num"] else f"{mb['num']} {e(mb['name'] or '')} "
        pick += (f"<span class='bn-move'>売れている {who}({_odds(mb['o60'])} → {_odds(mb['o5'])})</span>")
    done = bool(res and res.get("finish") and not res.get("cancelled"))
    top = sorted(((f, n, (res.get("frames") or {}).get(n)) for n, f in (res or {}).get("finish", {}).items() if f in (1, 2, 3)),
                 key=lambda x: (x[0], x[1])) if done else []
    marks = []  # 「予想なし」は右上の札だけ(11/07 重複をやめた)
    if r["water"] is not None:
        marks.append(f"<span class='tag blue'>水分 {r['water']:.1f}%</span>")
    return {"href": f"banei_race_{r['rid']}.html", "date": r["date"], "region": "banei", "track": TRACK, "r": r["r"], "rec": False,
            "state_key": "結果あり" if done else "結果待ち", "post_time": r["post"], "name": r["race"].get("race_name"),
            "course": "直線 200m", "heads": sum(1 for h in r["horses"] if not h["scr"]) or None,
            "signal": "<span class='signal skip'>予想なし</span>", "pick_html": pick, "marks": marks,
            "result": bs.result_parts("", top) if top else ""}


def day_page(d: str, rows: list[dict], cards: list[dict]) -> str:
    bs = _bs()
    e = bs.e
    items = "".join(bs.race_card(c, "") for c in sorted(cards, key=lambda c: c["r"]))
    body = (bs.heading("ばんえい", f"{e(TRACK)} {e(d)}", f"{len(rows)}レース · 予想なし(人気と過去走の参考)")
            + "<div class='bn-note'><b>AI の予想はなし</b><p>並びと札は発走前のオッズの記録から。◎・確率・買い目は出さない。</p></div>"
            + bs.panel("レース一覧", "", "", f"<div class='races'>{items}</div>"))
    return bs.page(f"ばんえい {d}", body, active="banei")


def build_banei(out: Path, today: str | None = None, odds_db: Path = ODDS_DB, nar_db: Path | None = None,
                pass_db: Path = PASS_DB) -> dict:
    """ばんえいのページを作る。{"races", "days", "cards", "error"}。"""
    bs = _bs()
    today = today or datetime.now(JST).date().isoformat()
    oc = _ro(odds_db)
    if oc is None:
        return {"races": 0, "days": 0, "cards": [], "error": "ばんえいのオッズの記録を読めない"}
    nar = _ro(nar_db or ROOT / "keiba_nar.db")
    pdb = _ro(pass_db)
    cards, n_races, days, day_html = [], 0, [], {}
    try:
        days = days_of(oc)
        for d in days:
            rows = []
            for rid, sn in sorted(load_snaps(oc, d).items()):
                try:
                    rows.append(race_rows(rid, sn, nar, pdb))
                except Exception:  # noqa: BLE001 - 1 レースの壊れた記録で全体を止めない
                    continue
            day_cards = []
            for i, r in enumerate(rows):
                res = result_of(nar, r)
                bs.write_page(out, f"banei_race_{r['rid']}.html",
                              race_page(r, res, rows[i - 1] if i else None, rows[i + 1] if i + 1 < len(rows) else None, pdb is not None))
                day_cards.append(card(r, res))
            day_html[d] = day_page(d, rows, day_cards)
            bs.write_page(out, f"banei_day_{d.replace('-', '')}.html", day_html[d])
            cards += day_cards
            n_races += len(rows)
        open_day = bs.today_day(days, today) if days else None  # ナビの「ばんえい」: 今日、無ければ次、それも無ければ最後の開催日
        bs.write_page(out, "banei_today.html", day_html[open_day] if open_day
                      else bs.page("ばんえい", "<p class='empty'>ばんえいの記録はまだない</p>", active="banei"))
    finally:
        for c in (oc, nar, pdb):
            if c is not None:
                c.close()
    return {"races": n_races, "days": len(days), "cards": cards, "error": None}
