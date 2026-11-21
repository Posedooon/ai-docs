"""サイトの地方のページ(reports/phase51_nar_live_design.md 6章・12章)。build_site.build から呼ぶ。

- keiba_nar.db を読み取り専用で開く。nar_predictions が無い・行が無いときは「まだありません」のページだけ作る。
- 表示するのはモデルが出した勝率・連対率(参考)・3着内率だけ。買い目・判定・期待値は出さない。
- モデルは「保留(未承認)」なので、すべてのページに「暫定版」の注意を出す。性能の数値は config/nar_model.json の metrics.valid から読む。
- 着順はレースごとに出す。回収率・的中率は参考として中央と同じ規則で数える(phase74 で 12章 中2 を変更。stats_record)。
- 正式な取り込み(entries)の前は、当日の結果ページ(nar_live_results)の着順・払戻を「速報」として出す(phase61。表示だけ、DB に書かない)。
"""

from __future__ import annotations

import json
import re
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from keiba_ai import results_rules as rr  # noqa: E402  phase135

NAV_NAR = '<a href="nar_index.html">地方の開催日</a><a href="nar_guide.html">地方の見方</a>'
_TRACK_FROM_COND = re.compile(r"^\s*\d+回\s+(\S+)\s+\d+日目")
STATUS_LABEL = {"ok": "予想あり", "ok_stale": "予想あり(履歴が欠けている)", "failed": "失敗", "no_entries": "対象外"}
WARN = ("<div class='card warn'><b>暫定版(未承認モデル)</b>: 地方のモデルは合否の判定の前で「保留」です。"
        "勝率・連対率・3着内率はモデルの推定です。モデルのままでは予測の低い馬の3着内率が高めに出るため、"
        "<b>2026-10-16 以降の予想は、3着内率・連対率を学習期間の実績で補正して表示</b>しています(判定・買い目も補正後の値。"
        "記録した予想の値は変えていない)。それより前の日は補正なしです。"
        "<b>2026-10-23 以降は、中央から転入したシルバーステート産駒の3着内率を −2pt</b>しています(探索の結果に基づく補正で効果は未確認。⚠ のタグ)。"
        "10/24〜10/28 の予想だけは、馬番が隣どうしの組の確率を 1.1 倍にし、買い目の「馬単」の規則を止めていました(お試し。10/29 から元に戻した)。"
        "◎は「3着内率が最大の馬」で、推奨ではありません(検証期間では、この馬の3着内率は1番人気より低かった)。"
        "判定・買い目は地方の暫定の基準で出す(中央とは別。地方では確かめていない)。<a href='nar_guide.html'>詳しく</a></div>")


def _bs():
    import build_site
    return build_site


def page(title: str, body: str, active: str = "nar") -> str:
    """見た目はサイト全体と同じモック準拠の枠(phase62 10章)。ナビは「地方」を active(phase106 1)。"""
    return _bs().page(title, body, nav=NAV_NAR, active=active)


def _bancho_refresh(nar_db: Path | None, today: str | None) -> bool:
    """番長の今の状態を、結果の取り込みで量が変わったときだけ作り直す(phase302、約 4 秒)。札(start)も一覧のページ
    (page_start)も始まる前なら何もしない。True = 番長の一覧のページを作る。作り直せなければ前の状態のまま(無ければ札なし)。"""
    try:
        import site_nar_bancho
        day = today or datetime.now(JST).date().isoformat()
        cfg = site_nar_bancho.load_cfg()
        page_on = site_nar_bancho.page_active(day, cfg)
        if nar_db is None or not (page_on or site_nar_bancho.active(day, cfg)):
            return False
        site_nar_bancho.ensure(nar_db)
        return page_on
    except Exception:  # noqa: BLE001 - 参考の表示
        return False


def track_name(rid: str, race: dict) -> str:
    m = _TRACK_FROM_COND.match(race.get("conditions") or "")
    return m.group(1) if m else f"場{rid[4:6]}"


def _load(nar_db: Path | None) -> tuple[list[dict], sqlite3.Connection | None]:
    if nar_db is None or not Path(nar_db).exists():
        return [], None
    conn = sqlite3.connect(f"file:{Path(nar_db).as_posix()}?mode=ro", uri=True)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nar_predictions'").fetchone() is None:
        return [], conn
    import nar_predict
    from keiba_ai import nar_display as nd
    from keiba_ai import nar_lore_adj as lore_adj
    days = [r[0] for r in conn.execute("SELECT DISTINCT race_date FROM nar_predictions ORDER BY race_date DESC")]
    out = []
    for d in days:
        for r in nar_predict.latest_rows(conn, d):
            row = dict(r)
            row["race"] = json.loads(row["race_json"]) if row.get("race_json") else {}
            row["horses"] = nd.display_horses(json.loads(row["horses_json"]) if row.get("horses_json") else [], row["race_date"])  # phase73
            row["horses"] = lore_adj.apply(row["horses"], row["race_date"])  # 経験則の補正(phase84 7 章、2026-10-23 から)
            row["missing"] = json.loads(row["missing_json"]) if row.get("missing_json") else {}
            row["track"] = track_name(row["race_id"], row["race"])
            out.append(row)
    return out, conn


def results(conn, rid: str) -> dict[int, int | None] | None:
    """着順(keiba_nar.db の entries)。結果の取り込みが無ければ None。"""
    rows = conn.execute("SELECT horse_number, finish_position FROM entries WHERE race_id=?", (rid,)).fetchall()
    return {n: f for n, f in rows} if rows else None


# ---- 結果・払戻(phase61: 正式な取り込みが無ければ当日の結果ページの速報。表示だけ) ------------------
JST = timezone(timedelta(hours=9))
BET_ORDER = ("単勝", "複勝", "枠連", "馬連", "ワイド", "馬単", "3連複", "3連単")
_HEADS = re.compile(r"(\d+)頭")


_RESULT_MEMO: dict | None = None  # build_nar の間だけ有効。同じレースの結果を race_page・card・stats_record・一覧で約 5 回読み直していた(phase216 D1)


def race_result(conn, rid: str, race_date: str, today: str | None = None) -> dict | None:
    """レースの結果(_race_result)。build_nar の間は (race_id, 日付, today) ごとに 1 回だけ読む。呼び手は結果を書き換えない。"""
    if conn is None:
        return None
    key = (rid, race_date, today or datetime.now(JST).date().isoformat())
    if _RESULT_MEMO is not None and key in _RESULT_MEMO:
        return _RESULT_MEMO[key]
    res = _race_result(conn, rid, race_date, key[2])
    if _RESULT_MEMO is not None:
        _RESULT_MEMO[key] = res
    return res


def _race_result(conn, rid: str, race_date: str, today: str | None = None) -> dict | None:
    """レースの結果。出どころはレース単位で決める(正式な取り込みがあればそれだけ、無ければ当日の結果ページ)。
    {"source": "official"/"live", "finish": {馬番: 着順 or None}(ページ・表に載っている馬だけ), "pays": [(券種, 組番, 円, 人気)],
     "cancelled": bool, "note": str}。何も無ければ None。"""
    if conn is None:
        return None
    off = results(conn, rid)
    if off is not None:
        try:
            pays = conn.execute("SELECT bet_type, combination, payout_yen, popularity_rank FROM payouts WHERE race_id=?", (rid,)).fetchall()
        except sqlite3.OperationalError:
            pays = []
        frames = dict(conn.execute("SELECT horse_number, post_position FROM entries WHERE race_id=?", (rid,)).fetchall())
        rows = conn.execute("SELECT horse_number, finish_position, win_odds, passing_order FROM entries WHERE race_id=?", (rid,)).fetchall()
        scr = {n for n, f, o, _p in rows if rr.is_scratched(f, o)}  # 取消・除外 = 着順なし・単勝オッズなし(中央と同じ。results_rules)
        return {"source": "official", "finish": off, "pays": [tuple(p) for p in pays], "cancelled": False, "note": "結果の取り込み済み",
                "frames": frames, "full": True, "scratched": scr,  # 正式な結果の馬番と同じ entries の行の枠(phase63)
                "started_dnf": {n for n, f, o, p in rows if f is None and (o or p)}}
    try:
        row = conn.execute("SELECT status, fetched_at, html_zlib FROM nar_live_results WHERE race_id=?", (rid,)).fetchone()
    except sqlite3.OperationalError:
        return None  # 表がまだ無い
    if row is None:
        return None
    status, fetched_at, blob = row
    t = (fetched_at or "")
    when = f"{t[5:7]}/{t[8:10]} {t[11:16]}" if len(t) >= 16 else "時刻不明"
    stale = race_date < (today or datetime.now(JST).date().isoformat())
    tail = "。正式な取り込みがまだ無い(速報のまま)" if stale else "。正式な取り込みは翌日"
    if status == "cancelled":
        return {"source": "live", "finish": {}, "pays": [], "cancelled": True, "full": False, "scratched": None,
                "note": f"中止({when} 取得の当日の結果ページ)"}
    try:
        from keiba_ai import nar
        from keiba_ai.payouts import parse_payouts

        html = zlib.decompress(blob).decode("utf-8")
        res = nar.parse_nar_race_result(html, rid)
        # 着順の行が 1 つも無いページは払戻を読まない(結果は空と同じ)。前は作り直しのたびに払戻の警告が券種ごとに出て、
        # build_site のログの 8 割を占めていた(2026-11-03 の点検、10/20〜25 の 7 レース)
        pays = ([(p["bet_type"], p["combination"], p["payout_yen"], p["popularity_rank"]) for p in parse_payouts(html, rid)]
                if any(e.get("horse_number") for e in res["entries"]) else [])
    except Exception:  # noqa: BLE001 - 1 件の壊れたページで地方のページ全体を止めない(phase61 レビュー 中3)
        return {"source": "live", "finish": {}, "pays": [], "cancelled": False, "full": False, "scratched": None,
                "note": f"当日の結果ページを読めない({when} 取得)。確認できない"}
    ents = [e for e in res["entries"] if e.get("horse_number")]
    m = _HEADS.search(res["race"].get("conditions") or "")
    full = m is not None and len(res["entries"]) >= int(m.group(1))  # 保存時の状態は信じず、表示のときに判定し直す(重大1)
    note = f"速報({when} 取得の当日の結果ページ{tail})"
    if not full:
        note += "。全頭の行がそろっていないページのため、載っていない馬の着順は確認できない"
    # 速報では取消は決めない(phase68)。着順なしでも単勝オッズか通過順位がある馬は発走している(競走中止・失格、返還なし)
    dnf = {int(e["horse_number"]) for e in ents if e.get("finish_position") is None and (e.get("win_odds") or e.get("passing_order"))}
    return {"source": "live", "finish": {int(e["horse_number"]): e.get("finish_position") for e in ents}, "pays": pays,
            "cancelled": False, "note": note, "full": full, "scratched": None, "started_dnf": dnf}


def _finish_text(res, num) -> str:
    """着順の表示。res は race_result の結果(古い呼び出しの {馬番: 着順} も受け付ける)。"""
    if res is None:
        return "—"
    if "source" in res and "finish" in res:
        if res["cancelled"]:
            return "中止"
        fin = res["finish"]
        if num not in fin:
            return "確認できない" if res["source"] == "live" else "—"
        f = fin[num]
        txt = f"{f}着" if f else ("中止・失格" if num in (res.get("started_dnf") or set()) else "着順なし")
        return txt + ("(速報)" if res["source"] == "live" else "")
    f = res.get(num)
    return f"{f}着" if f else "着順なし"


def payout_section(res: dict | None, horses: list[dict]) -> str:
    """払戻の欄(券種・組番・馬名・払戻・人気)。◎の馬番に印を付けるだけで、的中・外れは出さない(地方は推奨・集計をしない)。"""
    bs = _bs()
    e = bs.e
    if res is None:
        return ""
    sec = " style='margin-top:14px'"
    if res["cancelled"]:
        return bs.panel("払戻", e(res["note"]), attrs=sec)
    if not res["pays"]:
        return bs.panel("払戻", f"払戻は確認できない({e(res['note'])})", attrs=sec)
    names = {h.get("horse_number"): h.get("horse_name") for h in horses}
    frames = res.get("frames") or {h.get("horse_number"): h.get("post_position") for h in horses}  # 枠は計算しない(phase63)
    hon = next((h.get("horse_number") for h in horses if h.get("top3_max")), None)
    trs = []
    for bt, combo, yen, ninki in sorted(res["pays"], key=lambda p: (BET_ORDER.index(p[0]) if p[0] in BET_ORDER else 99, p[1])):
        nums = [int(x) for x in str(combo).split("-") if x.isdigit()]
        if bt == "枠連":
            label = "枠 " + "-".join(bs.num_chip(n, n) for n in nums)  # 枠の番号(馬番ではない)。枠の番号 = 枠なので計算ではない
            mark = ""
        else:
            label = bs.combo_html([(n, frames.get(n), names.get(n)) for n in nums])  # 馬名は1頭の券種だけ(phase74)
            mark = " <span class='tag'>◎</span>" if hon is not None and hon in nums else ""
        trs.append(f"<tr><td>{e(bt)}</td><td class='l'>{label}{mark}</td><td class='num'>{yen:,}円</td>"
                   f"<td class='num note'>{e(str(ninki) + '人気' if ninki else '—')}</td></tr>")
    return bs.panel("払戻", "", "", "<div class='tablewrap'><table><tr><th>券種</th><th class='l'>馬番</th><th>払戻(100円)</th><th>人気</th></tr>"
                    + "".join(trs) + f"</table></div><div class='body'><p class='note ex'>{e(res['note'])}。◎ = 3着内率が最大の馬(推奨ではない)。</p></div>", sec)


def _meta_card(r: dict) -> str:
    bs = _bs()
    e = bs.e
    items = [f"モデル: {e(r.get('model_kind') or '')}({e((r.get('model_sha256') or '')[:12])}、学習 {e((r.get('model_fitted_at') or '')[:10])}、"
             f"{'承認済み' if r.get('model_status') == 'approved' else '暫定(未承認)'})",
             f"予想の作成: {e((r.get('predicted_at') or '')[:16].replace('T', ' '))}",
             f"出馬表の取得: {e((r.get('shutuba_fetched_at') or '—')[:16].replace('T', ' '))}",
             f"履歴(前走までの成績)は {e(r.get('history_through') or '—')} まで"]
    miss = r.get("missing") or {}
    gaps = [f"{k} {v}頭" for k, v in miss.items() if k != "runners" and v]
    if gaps:
        items.append("欠け(学習と同じ中立の値で補った): " + "、".join(gaps))
    warn = []
    if r.get("post_hoc"):
        warn.append("この予想は発走後に作成した(発走前の予想ではない)")
    if r.get("status") == "ok_stale":
        warn.append("前日までの結果の一部が取り込まれていない状態で作成した")
    pre = pre_check(r.get("race_id"), r.get("race_date"))
    if pre:
        items.append(pre)
    return ("<section class='info'><h3>補足</h3>" + "".join(f"<p>{x}</p>" for x in items)
            + "".join(f"<p class='warn'>{e(w)}</p>" for w in warn) + "</section>")


NAR_PRE_DIR = Path(__file__).resolve().parents[1] / "logs" / "nar_pre"


def pre_check(rid: str | None, day: str | None, log_dir: Path = NAR_PRE_DIR) -> str:
    """発走30分前の確かめ(nar_pre、phase59 13.2・14章)の最後の記録を1行で。記録が無ければ空。"""
    if not rid or not day:
        return ""
    p = log_dir / f"{day}.jsonl"
    try:
        recs = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return ""
    recs = [x for x in recs if x.get("race_id") == rid]
    if not recs:
        return ""
    x = recs[-1]
    t = (x.get("at") or "")[11:16]
    res = x.get("result")
    changed = x.get("input_changed")
    if res == "inserted":
        why = "出馬表の入力(取消・騎手など)が朝と変わった" if changed else "入力は朝と同じだが、予想の版が朝と違う"
        return f"発走30分前の確かめ({t}): {why}ため予想し直した(この予想)"
    if res == "duplicate":
        why = "出馬表の入力は変わったが、予想に使う値は朝と同じ" if changed else "出馬表は朝の版と同じ入力(変化なし)"
        return f"発走30分前の確かめ({t}): {why}"
    return f"発走30分前の確かめ({t}): 確認できない({x.get('why') or res}。朝の版を表示)"


def load_bias(conn, r: dict) -> dict | None:
    """発走より前に計算した最新の当日の偏りの行(phase52 6章 軽微4)。表が無ければ None。"""
    try:
        conn.row_factory = sqlite3.Row
        q = "SELECT * FROM nar_bias_live WHERE race_id=?" + (" AND computed_at < ?" if r.get("post_time") else "")
        args = (r["race_id"], r["post_time"]) if r.get("post_time") else (r["race_id"],)
        row = conn.execute(q + " ORDER BY computed_at DESC LIMIT 1", args).fetchone()
    except sqlite3.OperationalError:
        return None
    return dict(row) if row else None


def bias_extra(conn, r: dict) -> list[str]:
    """一覧のカードの札(phase263): 当日の内外の偏りが「強」のレースだけ、直前の画面・レース詳細と同じ札。
    記録はレース詳細と同じ(load_bias)。表示しない段階(hidden)・対象外・確定がまだ無い・強でないレースは空。"""
    try:
        b = load_bias(conn, r) if conn is not None else None
        if not b or b.get("stage") == "hidden" or b.get("excluded") or b.get("b_day") is None or not b.get("strong"):
            return []
        tag = _bs().bias_strong_tag({"side": b.get("lean"), "n": b.get("n_prior")})
        return [tag] if tag else []
    except Exception:  # noqa: BLE001 - 参考の表示。作れなくてもサイトは作る
        return []


def lean_extra(r: dict) -> list[str]:
    """一覧のカードの札(phase263 v1.1): そのレースの前までの前残り・差し(r["lean"])が「強め」のレースだけ「前有利 強」「差し有利 強」。"""
    try:
        tag = _bs().lean_strong_tag(r.get("lean"))
        return [tag] if tag else []
    except Exception:  # noqa: BLE001 - 参考の表示。作れなくてもサイトは作る
        return []


def bias_section(b: dict | None) -> str:
    """当日の内外の偏り(参考・未検証)。確率の表とは別の欄。段階は phase52 6章 中2 で事前に固定。"""
    if not b or b.get("stage") == "hidden":
        return ""
    bs = _bs()
    e = bs.e
    # 展開とバイアスの欄の中に置く(中央の bias_live_section と同じ並び、2026-10-26)。文は札に替えた(phase161)
    import site_soon
    head = f"<div class='card' style='margin:10px 0 0'><h4>当日の内外の偏り</h4>"
    if b.get("excluded"):
        return head + f"<div>{site_soon.bias_badge(None)} <span class='note'>対象外: {e(b['excluded'])}</span></div></div>"
    if b.get("b_day") is None:
        return head + f"<div>{site_soon.bias_badge(None)} <span class='note'>確定がまだ無い</span></div></div>"
    body = f"<div>{site_soon.bias_badge(b.get('lean'), bool(b.get('strong')), b.get('n_prior'))}</div>"  # 計算の時刻は外した(11/14)
    if b.get("stage") == "full" and b.get("horses_json"):
        hs = json.loads(b["horses_json"])
        trs = "".join(f"<tr><td class='num'>{h['number']}</td><td>{e(h['side'])}</td><td class='num'>{h['delta_pt']:+.1f}pt</td></tr>" for h in hs)
        body += ("<details class='more'><summary>馬番ごとの値</summary><div class='scroll'><table><tr><th>番</th><th>側</th>"
                 "<th>市場の見込みに対する超過の変化</th></tr>" + trs + "</table></div></details>")  # 図と重なるので折りたたむ(phase106 5)
    # 「前向きの判定は〜」「検証中〜」の断りは外した(11/14 ユーザー)
    body += "<p class='note ex'>上の確率(勝率・3着内率)には入れていない。</p></div>"
    return head + body


FORMATION_ACC_FILE = Path(__file__).resolve().parents[1] / "config" / "nar_formation_accuracy.json"  # phase85 の実測(読むだけ)
FORMATION_MIN_RHO = 0.30  # 表示の基準(phase85 1章 5)


def formation_acc(path: Path = FORMATION_ACC_FILE) -> dict | None:
    """隊列の予想の実測。基準(3角の順位相関 0.30 以上、かつ馬番の順より高い)に届かなければ None(表示しない)。"""
    try:
        a = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return a if (a.get("rho3") or 0) >= FORMATION_MIN_RHO and a["rho3"] > a.get("umaban_rho3", 1.0) else None


def attach_formation(rows: list[dict], conn) -> None:
    """隊列の予想(phase85)を r["formation"] に付ける。サイトを作るときに DB から計算(予想の記録は変えない)。"""
    if conn is None or formation_acc() is None:
        return
    from keiba_ai import nar_formation as nf
    targets = [{"race_id": r["race_id"], "date": r["race_date"], "track_code": r["race"].get("track_code") or r["race_id"][4:6],
                "distance_m": r["race"].get("distance_m"),
                "horses": [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]}
               for r in rows if r["status"] in ("ok", "ok_stale")]
    try:
        form = nf.predict_targets(targets, conn)
    except sqlite3.Error:
        return
    for r in rows:
        if r["race_id"] in form:
            r["formation"] = form[r["race_id"]]


HANA_DAYS = 7  # ハナの見込みを計算するのは今日の 7 日前より後のレースだけ(phase137)


def attach_hana(rows: list[dict], conn, today: str | None) -> None:
    """ハナの見込み(phase137、表示だけ)を r["hana"] = {馬番: 確率} に。DB は開催日ごとに 1 回だけ読む。作れなくてもサイトは作る。"""
    if conn is None:
        return
    try:
        from keiba_ai import hana
        cfg = hana.load_config()
        lo = (datetime.fromisoformat(today) - timedelta(days=HANA_DAYS)).date().isoformat() if today else ""
        by_date: dict[str, dict] = {}
        by_id = {}
        for r in rows:
            if r["status"] not in ("ok", "ok_stale") or r["race_date"] < lo:
                continue
            if (r["race"].get("track_code") or r["race_id"][4:6]) == hana.BANEI:
                continue
            hs = [{"horse_number": int(h["horse_number"]), "horse_id": h.get("horse_id"), "jockey_id": h.get("jockey_id")}
                  for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
            by_date.setdefault(r["race_date"], {})[r["race_id"]] = {"horses": hs, "dist": r["race"].get("distance_m")}
            by_id[r["race_id"]] = r
        from keiba_ai import formation_prob
        fcfg = formation_prob.load_config()
        for d, races in by_date.items():
            for rid, p in formation_prob.day_probs(conn, races, d, True, fcfg, cfg).items():  # ハナと位置の流れ(phase168)を同時に
                by_id[rid]["hana"] = p["hana"]
                by_id[rid]["fprob"] = {k: v for k, v in p.items() if k != "hana"}
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        return


def attach_corner(rows: list[dict], conn, today: str | None) -> None:
    """r["up_arrows"](馬番 → ›››の段)と r["lean"](今日のここまでの前残り・差し)。phase256 6 章、表示だけ。ばんえいは出さない。"""
    def get(r):
        if r["status"] not in ("ok", "ok_stale") or str(r["race"].get("track_code") or r["race_id"][4:6]) == "65":
            return None
        surface = r["race"].get("surface") if r["race"].get("surface") in ("芝", "ダート") else course_info(conn, r, None)[0]
        hs = [(int(h["horse_number"]), h.get("horse_id")) for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
        return {"date": r["race_date"], "track": str(r["race"].get("track_code") or r["race_id"][4:6]), "surface": surface,
                "R": r["race_number"], "horses": hs, "race_id": r["race_id"]}
    try:
        import site_corner
        site_corner.attach(rows, conn, "nar", today or datetime.now(JST).date().isoformat(), get)
    except Exception:  # noqa: BLE001 - 参考の表示。作れなくてもサイトは作る
        for r in rows:
            r.setdefault("up_arrows", None)
            r.setdefault("lean", None)
            r.setdefault("lean_day", None)
            r.setdefault("result_shape", None)


def attach_signals(rows: list[dict], conn) -> None:
    """印の重なり(phase105)を r["signals"] に付け、発走前に作った予想なら記録も 1 行。作れなくてもサイトは作る。"""
    try:
        import site_signals
        targets = [r for r in rows if r["status"] in ("ok", "ok_stale") and r["race_date"] >= site_signals.START]
        jra_runs = site_signals.load_jra_runs(targets)
    except Exception:  # noqa: BLE001
        return
    for r in targets:
        try:
            r["signals"] = site_signals.nar(r, conn, jra_runs)
            if not r.get("post_hoc"):
                site_signals.record("nar", r["race_id"], r["race_date"], r.get("post_time"), r.get("predicted_at"),
                                    r["signals"]["info"], r["signals"]["by_num"], extra={"pop_at": r["signals"]["pop_at"]})
        except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える(2026-11-03)
            r["signals"] = None
            if not r.get("post_hoc"):
                _record_error("地方の印", r, exc)


def _record_error(kind: str, r: dict, exc: BaseException) -> None:
    """記録の失敗を数える(record_errors。その日のレースだけ・同じレースは 1 回)。サイトは止めない。"""
    try:
        import record_errors
        record_errors.note(kind, r.get("race_id"), r.get("race_date"), exc)
    except Exception:  # noqa: BLE001
        pass


def record_place_trial(r: dict) -> None:
    """phase183 の前向きの記録(◎ の複勝 1 点と買い目A)。発走前に作った予想だけ。記録できなくてもサイトは作る。"""
    try:
        if r.get("post_hoc") or r["status"] not in ("ok", "ok_stale"):
            return
        from keiba_ai import nar_display as nd
        import site_place_trial
        jd = judgement(r)
        ms = nd.marks(r["horses"])
        if jd is None or not ms:
            return
        info = (r.get("signals") or {}).get("info") or {}
        pop = {str(k): v["pop"] for k, v in info.items() if (v or {}).get("pop") is not None}
        site_place_trial.record(r["race_id"], r["race_date"], r.get("post_time"), r.get("predicted_at"), jd["verdict"],
                                ms[0][1].get("horse_number"), jd["bets"], jd.get("rule_key"), pop)
    except Exception as exc:  # noqa: BLE001 - 記録だけ。黙って捨てずに数える(2026-11-03、phase183 は R4 の記録)
        _record_error("地方の ◎ の複勝(phase183)", r, exc)


def attach_fade(rows: list[dict], conn) -> None:
    """消し候補(表示だけ、phase117)を r["fade"] に付ける。作れなくてもサイトは作る。"""
    for r in rows:
        if r["status"] not in ("ok", "ok_stale") or not r.get("signals"):
            continue
        try:
            import site_fade
            r["fade"] = site_fade.nar(r, conn, r["signals"])
        except Exception:  # noqa: BLE001 - 参考の表示
            r["fade"] = None


def fade_tag(r: dict, num) -> str:
    fade = r.get("fade")
    if not fade or num is None:
        return ""
    try:
        import site_fade
        return site_fade.tag_html(fade.get(int(num)), _bs().e)
    except Exception:  # noqa: BLE001
        return ""


def fade_extra(r: dict) -> list[str]:
    try:
        import site_fade
        return site_fade.card_extra(r.get("fade"), _bs().e)
    except Exception:  # noqa: BLE001
        return []


def signal_tags(r: dict, num) -> str:
    """印の重なりの札。合成 S(phase136)の札は 2026-11-04 に外し、「人気のわりに来そう」(phase206)に替えた。"""
    sig = r.get("signals")
    if not sig or num is None:
        return ""
    try:
        import site_signals
        return site_signals.tag_html(sig["by_num"].get(int(num)), _bs().e)
    except Exception:  # noqa: BLE001
        return ""


def attach_value(rows: list[dict]) -> None:
    """「人気のわりに来そう」(phase206、表示と記録だけ)を r["value"] に付け、発走前なら記録も 1 行。作れなくてもサイトは作る。"""
    for r in rows:
        try:
            import site_nar_value
            r["value"] = site_nar_value.compute(r)
            if r["value"] and not r.get("post_hoc"):
                site_nar_value.record(r, r["value"])
        except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
            r["value"] = None
            if not r.get("post_hoc") and r.get("status") in ("ok", "ok_stale"):
                _record_error("地方の人気のわりに来そう", r, exc)


def attach_venue(rows: list[dict], conn) -> None:
    """場の特徴の足し引き(phase305、表示の数字だけ)を r["venue"] に付ける。r["horses"] は変えない。作れなくてもサイトは作る。
    作れなかったときは record_errors に 1 日 1 回数える(前向きの読みは「画面に出た」前提で数え直すので、黙って捨てない)。"""
    err = None
    try:
        import site_nar_venue
        cnt = site_nar_venue.attach(rows, conn)
        if cnt.get("errors"):
            err = RuntimeError(f"作れなかったレース {cnt['errors']}")
    except Exception as exc:  # noqa: BLE001 - 参考の表示(足し引きなしで出す)
        for r in rows:
            r.pop("venue", None)
        err = exc
    if err is not None:
        _record_error("地方の場の特徴の足し引き(phase305)", {"race_id": "all", "race_date": datetime.now(JST).date().isoformat()}, err)


def attach_going(rows: list[dict], conn) -> None:
    """今日の馬場での実績の足し引き(phase313、表示の数字だけ)を r["going"] に付ける。attach_venue の後に呼ぶ(r["venue"] を読み、
    重なる馬は b を足した値にする)。r["horses"]・r["venue"] は変えない。作れなくてもサイトは作る。
    作れなかったときは record_errors に 1 日 1 回数える(黙って捨てない)。"""
    err = None
    try:
        import site_nar_going
        cnt = site_nar_going.attach(rows, conn)
        if cnt.get("errors"):
            err = RuntimeError(f"作れなかったレース {cnt['errors']}")
    except Exception as exc:  # noqa: BLE001 - 参考の表示(足し引きなしで出す)
        for r in rows:
            r.pop("going", None)
        err = exc
    if err is not None:
        _record_error("地方の今日の馬場での実績の足し引き(phase313)", {"race_id": "all", "race_date": datetime.now(JST).date().isoformat()}, err)


def shown(r: dict, h: dict, key: str = "top3"):
    """画面に出す率(phase305・313)。今日の馬場での実績の足し引き(phase313)の当たった馬は r["going"] の値(phase305 と重なる馬は
    b を足した値)、無ければ場の特徴の足し引き(phase305)の r["venue"] の値、ほかは元の値。読めなければ元の値。
    ◎・印・判定・買い目A・成績・前向きの記録は r["horses"] の元の値で決める(ここを通さない)。"""
    try:
        for k in ("going", "venue"):
            x = (r.get(k) or {}).get(h.get("horse_number"))
            if x is not None and x.get(key) is not None:
                return x[key]
    except Exception:  # noqa: BLE001 - 表示だけ
        pass
    return h.get(key)


def venue_note(r: dict, sep: str = "(") -> str | None:
    """足し引き(場の特徴 phase305・今日の馬場での実績 phase313)のあるレースの注記。◎ と印は足し引きの前の順のままなので、
    そのことを 1 行で。無ければ None。phase313 の言葉は site_nar_going の側に持つ(site_nar_venue は固定で変えない)。"""
    w305 = ""
    try:
        import site_nar_venue
        w305 = site_nar_venue.words(r.get("venue"))
    except Exception:  # noqa: BLE001
        pass
    g = ""
    try:
        import site_nar_going
        g = site_nar_going.words(r.get("going"))
        w = site_nar_going.note_words(w305, r.get("going"))
    except Exception:  # noqa: BLE001
        w = w305
    if not w:
        return None
    if g:  # 今日の馬場での実績が入る注記には「推奨ではない」を付けない(11/19 ユーザー「(推奨ではない)がいらない」)
        return f"◎ と印は、{w}を入れる前の順"
    return f"◎ と印は、{w}を入れる前の順" + ("(推奨ではない)" if sep == "(" else "。推奨ではない")


def value_tag(r: dict, num) -> list[str]:
    try:
        import site_nar_value
        t = site_nar_value.tag_html(r.get("value"), num, _bs().e)
        return [t] if t else []
    except Exception:  # noqa: BLE001
        return []


FRONT_MANY = 3  # phase88 の「争いあり」と同じ(phase125、結果の後に変えない)
FRONT_NOTE = ("逃げ候補が3頭以上のレース。前に行く1〜3番人気は、オッズの見込みより3着内が約2ポイント少なかった。"
              "レース全体が荒れるとは言えない。")  # 押したときの説明(phase228 で短くした)


def front_many(r: dict) -> int | None:
    """逃げ候補が FRONT_MANY 頭以上ならその頭数、そうでなければ None(phase125、表示だけ)。"""
    n = (r.get("formation") or {}).get("n_front")
    return int(n) if n is not None and n >= FRONT_MANY else None


TAG_MAX_DETAIL = 5  # 1 頭のレース詳細の札の上限(研究方針 15.3 A3)


def jockey_soon(r: dict, pop_of: dict, cfg: dict | None = None) -> tuple[list[int], list[tuple]]:
    """直前の画面の騎手の札(phase189。2026-11-06 ユーザー「いったん出しておく」、phase220 の後)。
    − の騎手は 1〜3 番人気だけ危ない人気馬の理由に、+ の騎手は馬番の順の一覧に。作れなければ空(参考の表示)。"""
    try:
        import site_nar_jockey
        tc = (r.get("race") or {}).get("track_code") or str(r.get("race_id") or "")[4:6]
        minus, plus = [], []
        for h in sorted(r["horses"], key=lambda h: h.get("horse_number") or 99):
            num = h.get("horse_number")
            if not num or h.get("scratched"):
                continue
            en = site_nar_jockey.lookup(tc, h.get("jockey_id"), cfg)
            if not en:
                continue
            if en["sign"] < 0 and pop_of.get(int(num), 99) <= 3:
                minus.append(int(num))
            elif en["sign"] > 0:
                plus.append((int(num), h.get("post_position"), h.get("horse_name") or ""))
        return minus, plus
    except Exception:  # noqa: BLE001 - 参考の表示
        return [], []


def distgate_tag(r: dict, h: dict, tags: list[str]) -> list[str]:
    """距離を大きく縮めて外枠(phase227、表示だけ)。優先順位は騎手の札の前。その行の札がすでに上限なら出さない。"""
    if sum(t.count("class='tag") for t in tags) >= TAG_MAX_DETAIL:
        return []
    try:
        import site_nar_distgate
        if "distgate" not in r:
            r["distgate"] = site_nar_distgate.pick(r)
        t = site_nar_distgate.tag_html(r["distgate"], h.get("horse_number"), _bs().e)
        return [t] if t else []
    except Exception:  # noqa: BLE001 - 参考の表示
        return []


def kochi_tag(r: dict, h: dict, tags: list[str], conn) -> list[str]:
    """人気以上に来る(高知馬)(phase292、表示だけ)。距離の札の後・騎手の札の前。その行の札がすでに上限なら出さない。"""
    if sum(t.count("class='tag") for t in tags) >= TAG_MAX_DETAIL:
        return []
    try:
        import site_nar_kochi
        if "kochi" not in r:
            r["kochi"] = site_nar_kochi.pick(r, conn)
        t = site_nar_kochi.tag_html(r["kochi"], h.get("horse_number"), _bs().e)
        return [t] if t else []
    except Exception:  # noqa: BLE001 - 参考の表示
        return []


def kochi_soon(r: dict, conn) -> list[tuple]:
    """直前の画面の「人気以上に来る(高知馬)」の行(phase292)。[(馬番, 枠, 馬名)] を馬番の順。作れなければ空。"""
    try:
        import site_nar_kochi
        if "kochi" not in r:
            r["kochi"] = site_nar_kochi.pick(r, conn)
        return [(int(h["horse_number"]), h.get("post_position"), h.get("horse_name") or "")
                for h in sorted(r["horses"], key=lambda h: h.get("horse_number") or 99)
                if h.get("horse_number") and not h.get("scratched") and int(h["horse_number"]) in r["kochi"]]
    except Exception:  # noqa: BLE001 - 参考の表示
        return []


def jockey_tag(r: dict, h: dict, tags: list[str]) -> list[str]:
    """騎手の札(phase189、表示だけ)。優先順位は一番下で、その行の札がすでに上限なら出さない。"""
    if sum(t.count("class='tag") for t in tags) >= TAG_MAX_DETAIL:
        return []
    try:
        import site_nar_jockey
        tc = (r.get("race") or {}).get("track_code") or str(r.get("race_id") or "")[4:6]
        t = site_nar_jockey.tag_html(tc, h.get("jockey_id"), _bs().e)
        return [t] if t else []
    except Exception:  # noqa: BLE001 - 参考の表示
        return []


def bancho_tag(r: dict, h: dict, tags: list[str]) -> list[str]:
    """番長(phase302、表示だけ。成績の事実の札)。優先順位は騎手の札の後で一番下。その行の札がすでに上限なら出さない。"""
    if sum(t.count("class='tag") for t in tags) >= TAG_MAX_DETAIL:
        return []
    try:
        import site_nar_bancho
        if "bancho" not in r:
            r["bancho"] = site_nar_bancho.pick(r)
        t = site_nar_bancho.tag_html(r["bancho"], h.get("horse_number"), _bs().e)
        return [t] if t else []
    except Exception:  # noqa: BLE001 - 参考の表示
        return []


def bancho_soon(r: dict) -> dict | None:
    """直前の画面の「番長」の行の材料(phase302。該当がある時だけ)。作れなければ None。"""
    try:
        import site_nar_bancho
        if "bancho" not in r:
            r["bancho"] = site_nar_bancho.pick(r)
        return site_nar_bancho.soon_block(r, r["bancho"]) if r["bancho"] else None
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def popular_nums(r: dict) -> set[int]:
    """1〜3 番人気の馬番(印の重なり phase105 の発走前の人気)。取れなければ空。"""
    info = (r.get("signals") or {}).get("info") or {}
    return {int(k) for k, v in info.items() if (v or {}).get("pop") is not None and v["pop"] <= 3}


def front_extra(r: dict) -> list[str]:
    """一覧のカードのタグ: 逃げ候補が 3 頭以上のレース(phase125)。"""
    n = front_many(r)
    return [f"<span class='tag warn' title='{_bs().e(FRONT_NOTE)}'>逃げ候補 {n}頭</span>"] if n else []


def formation_lines(r: dict, act: list[dict]) -> str:
    """予想の隊列の注記(前・中・後の馬番は図の下、bias_figure)。"""
    bs = _bs()
    rank = (r.get("formation") or {}).get("rank3") or {}
    if not rank:
        return ""
    acc = formation_acc()
    fprob = r.get("fprob") or {}
    horses = ""
    if fprob:  # 馬ごとの位置の流れの見込み(phase168、表示だけ)
        rows = []
        for h in sorted(act, key=lambda x: rank.get(int(x["horse_number"]), 99)):
            num = int(h["horse_number"])
            t = bs.fprob_text(fprob, num)
            if t:
                rows.append(f"<div class='grp'>{bs.num_chip(num, h.get('post_position'))}<span>{bs.e(h.get('horse_name') or '')}</span>"
                            f"<span class='note'>{bs.e(t)}</span></div>")
        if rows:
            horses = ("<details class='more'><summary>馬ごとの前・中・後の割合</summary>" + "".join(rows)
                      + "<p class='note ex'>位置の流れの見込み。材料は直近 5 走(365 日)の位置で、予想の隊列の順位"
                        "(騎手・枠の補正つき)とは少し違うことがある。</p></details>")
    return (horses + "<p class='note ex'>前・中・後は予想の3角の順位を頭数で3等分した区分。作りは中央の展開予想と同じ"
              "(過去5走の位置・騎手の前付け・場と距離ごとの枠の傾き。地方の走が無い転入馬は中央の走)。確率・判定・買い目には入れていない。"
            + (f"精度(実測、{bs.e(acc['basis'])}): 3角の順位相関 {acc['rho3']:.2f}、4角 {acc['rho4']:.2f}、先頭の的中 {acc['lead']:.0%}。"
               if acc else "") + "</p>")


_COURSE_MAJ: dict = {}


def course_info(conn, r: dict, b: dict | None) -> tuple[str | None, str | None]:
    """(芝・ダート, 回り)。レース自身の記録(races・当日の偏りの記録)→ 場と距離の過去の多数の順。
    盛岡の 1000・1600m は芝とダートの両方があるので、記録が無い間は多数(ダート)になることがある。"""
    surface = (b or {}).get("surface") if (b or {}).get("surface") in ("芝", "ダート") else None
    direction = None
    if conn is None:
        return surface, direction
    try:
        row = conn.execute("SELECT surface, direction FROM races WHERE race_id=?", (r["race_id"],)).fetchone()
        if row:
            surface = surface or (row[0] if row[0] in ("芝", "ダート") else None)
            direction = row[1] if row[1] in ("左", "右", "直") else None
        if not _COURSE_MAJ:
            for tc, dist, s, d, _n in conn.execute("SELECT track_code, distance_m, surface, direction, count(*) c FROM races"
                                                   " WHERE surface IS NOT NULL GROUP BY 1, 2, 3, 4 ORDER BY c"):
                _COURSE_MAJ[(str(tc), dist, "s")] = s  # 件数の昇順なので最後(多数)が残る
                _COURSE_MAJ[(str(tc), dist, "d")] = d
    except sqlite3.Error:
        return surface, direction
    key = (str(r["race"].get("track_code") or r["race_id"][4:6]), r["race"].get("distance_m"))
    return surface or _COURSE_MAJ.get((*key, "s")), direction or _COURSE_MAJ.get((*key, "d"))


def bias_figure(r: dict, b: dict | None, conn=None) -> str:
    """内・中・外の帯の図(2026-10-22、中央と同じ部品)。横は隊列の予想(phase85)の3角の順位。
    予想が無いときは帯の中に馬番の順に並べるだけ。偏りの帯の色は「表示する」段階(stage full)で、確定したレースがあるときだけ。"""
    bs = _bs()
    act = [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
    if len(act) < 3:
        return ""
    bhs, lean, strong = [], None, False
    if b and b.get("stage") == "full" and not b.get("excluded") and b.get("b_day") is not None and b.get("horses_json"):
        bhs = json.loads(b["horses_json"])
        lean, strong = b.get("lean"), bool(b.get("strong"))
    nums = [int(h["horse_number"]) for h in act]
    frames = {int(h["horse_number"]): h.get("post_position") for h in act}
    rank = (r.get("formation") or {}).get("rank3") or {}
    surface = course_info(conn, r, b)[0]
    many = front_many(r)
    groups = bs.formation_groups(rank, len(rank), frames, sorted(x for x in frames if x not in rank),
                                 (r.get("formation") or {}).get("n_front"),
                                 front_warn=FRONT_NOTE if many else None, popular=popular_nums(r) if many else None,
                                 hana_p=r.get("hana"), nar=True, fprob=r.get("fprob"),
                                 focus=[int(max(act, key=lambda h: h.get("top3") or 0)["horse_number"])])  # ◎ = 3着内率が最大の馬
    try:  # 上がりやすい馬の矢印と今日のここまでの前残り・差し(phase256 6 章)
        import site_corner
        header = site_corner.banner_html(r.get("lean"), "nar", r["race_date"] == datetime.now(JST).date().isoformat(), bs.e)
        groups = site_corner.arrows_line(r.get("up_arrows"), frames, bs.num_chip) + groups  # 図のすぐ下に
    except Exception:  # noqa: BLE001
        header = ""
    return bs.bias_diagram(nums, frames, rank, len(rank) or len(nums), [x for x in bhs if x.get("number") in nums], lean, strong,
                           lane_only=not rank, surface=surface, footer=groups, arrows=r.get("up_arrows"), header=header)


def lore_tag(a: dict, h: dict) -> str:
    """経験則の補正のタグ(phase84 7 章)。補正前の 3着内率を title に。"""
    bs = _bs()
    pre = h.get("top3_pre_adj")
    title = (f"経験則で3着内率を{a['d_top3'] * 100:+.0f}ポイント補正した。"
             + (f"補正前は {bs.pct(pre)}。" if pre is not None else ""))  # 押したときの説明は短く(phase228)
    return f"<span class='tag warn' title='{bs.e(title)}'>⚠ {bs.e(a['label'])}({a['d_top3'] * 100:+.0f}pt)</span>"


def lore_extra(horses: list[dict]) -> list[str]:
    """一覧のカードのタグ: 補正の当たった馬がいるレース。"""
    n = sum(1 for h in horses if h.get("lore_adj"))
    return [f"<span class='tag warn'>⚠ 転入・シルバーステート産駒の補正 {n}頭</span>"] if n else []


def race_page(r: dict, conn, prev_r: dict | None = None, next_r: dict | None = None, today: str | None = None) -> str:
    bs = _bs()
    e, pct = bs.e, bs.pct
    race = r["race"]
    res = race_result(conn, r["race_id"], r["race_date"]) if r["status"] in ("ok", "ok_stale") else None
    nav = bs.race_nav(_nav_item(prev_r), _nav_item(next_r), f"nar_day_{r['race_date'].replace('-', '')}.html", r["race_date"], prefix="nar_race_")
    jd = judgement(r)
    state = nar_state(r, res, today, jd)
    import site_weather  # phase289: 当日の天候・馬場(start より前の日は出さない)
    sub = " · ".join(x for x in (e(r["race_date"]), f"{e(race.get('post_time_text'))} 発走" if race.get("post_time_text") else "",
                                 f"{e(str(race.get('distance_m')))}m" if race.get("distance_m") else "",
                                 site_weather.nar_race(r["race_id"], r["race_date"]), e(race.get("conditions") or "")) if x)
    head = (bs.heading("RACE DETAIL · 地方(暫定版)", f"{e(r['track'])} {r['race_number']}R　{e(race.get('race_name') or r['race_id'])}",
                             sub)
            + f"<div class='links'>{signal(jd)}{bs.state_tag(state)}{bs.netkeiba_link(r['race_id'], res is not None and not res['cancelled'], nar=True)}</div>")
    head = nav + head  # 前後のレースはページの先頭の単独の行(phase74)
    if r["status"] not in ("ok", "ok_stale"):
        return page(f"{r['track']}{r['race_number']}R(地方)", head + warn_fold()
                    + f"<div class='card warn'>{e(STATUS_LABEL.get(r['status'], r['status']))}: {e(r.get('reason') or '')}</div>" + _meta_card(r))
    order = sorted(r["horses"], key=lambda h: (h["top3"] is None, -(shown(r, h) or 0)))  # 並びは画面に出す数字の順(phase305)
    from keiba_ai import nar_display as nd
    mark_of = {id(h): m for m, h, _tie in nd.marks(r["horses"])}  # ○▲△☆ も中央と同じく左に出す(2026-10-26)。印は元の数字の順
    show_fin = res is not None and not res["cancelled"] and bool(res.get("full"))  # 着順は左端のバッジ(中央と同じ)

    def fin_of(h):
        if not show_fin:
            return ""
        n = h.get("horse_number")
        if n not in res["finish"]:
            return "<span class='fin fx' title='確認できない'>—</span>"
        return bs.fin_badge(res["finish"][n])
    rows = []  # 表をやめて2段の行(phase74 3章 3)
    sig = r.get("signals") or {}
    pop_of = {int(k): v["pop"] for k, v in (sig.get("info") or {}).items() if (v or {}).get("pop") is not None}
    odds_of = {int(k): v for k, v in (sig.get("odds") or {}).items() if isinstance(v, (int, float))}

    def pop_text(n) -> list[str]:
        """中央と同じ「n番人気(オッズ)」(phase161)。人気は発走 60 分前より後の最後の出馬表。無ければ出さない。"""
        if n is None or int(n) not in pop_of:
            return []
        o = odds_of.get(int(n))
        return [e(f"{pop_of[int(n)]}番人気" + (f"({o:.1f})" if o is not None else ""))]
    for h in order:
        who = " · ".join(x for x in (h.get("jockey"), h.get("sex_age"), str(h.get("weight_carried") or "")) if x)
        if h["scratched"]:
            rows.append(bs.hl_row("", h.get("horse_number"), h.get("post_position"), e(h.get("horse_name") or ""), h.get("jockey") or "",
                                  "—", "取消・除外", ["予想の対象外"], "off", fin=fin_of(h)))
            continue
        tags = ([lore_tag(a, h) for a in h.get("lore_adj") or []]
                + ([t] if (t := signal_tags(r, h.get("horse_number"))) else [])
                + value_tag(r, h.get("horse_number"))  # 合成 S の位置(phase206)
                + ([t2] if (t2 := fade_tag(r, h.get("horse_number"))) else []))
        tags += distgate_tag(r, h, tags)  # 距離を大きく縮めて外枠(phase227)
        tags += kochi_tag(r, h, tags, conn)  # 人気以上に来る(高知馬)(phase292)
        tags += jockey_tag(r, h, tags)  # 騎手の札(phase189)
        tags += bancho_tag(r, h, tags)  # 番長(phase302。一番下)
        rows.append(bs.hl_row(mark_of.get(id(h), ""), h.get("horse_number"), h.get("post_position"),
                              f"<b>{e(h.get('horse_name') or '')}</b>", who, pct(shown(r, h)), "推定3着内率",
                              [f"勝率 {pct(shown(r, h, 'win'))}", f"連対※ {pct(shown(r, h, 'top2'))}"] + pop_text(h.get("horse_number"))
                              + ([] if show_fin else [f"<b>{e(_finish_text(res, h.get('horse_number')))}</b>"]),
                              "top" if h.get("top3_max") else "", fin=fin_of(h),
                              tags=" ".join(tags)))  # 札は中央と同じく横幅いっぱいの行(2026-11-03)
    fin_note = e(res["note"]) if res else "結果の取り込みなし(中止のレースは取り込まれない)"
    table = bs.panel("全頭の予測一覧", "推定3着内率の順。" + ("左端は着順。" if show_fin else "") + "2段目は勝率・連対率・人気", bs.HL_SORT,
                     f"<div class='body' style='padding:4px 13px'>{''.join(rows)}"
                     f"<p class='note ex'>※連対率は参考(校正を確かめていない)。{e(venue_note(r) or '◎ = 3着内率が最大の馬(推奨ではない)')}。着順: {fin_note}。</p></div>",
                     " style='margin-top:14px'")
    b = load_bias(conn, r) if conn is not None else None
    act = [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
    lines = formation_lines(r, act)
    # 中央の pace_bias_section と同じ1つの欄(図 → 当日の偏り → 注記)
    # コースの起伏の文は 11/14 に外した(ユーザー「起伏の説明がそもそもいりません」)
    try:  # 結果の後の 3角 → 4角 → ゴール(phase256 6.1)
        import site_corner
        rs_html = site_corner.result_html(r.get("result_shape"), bs.num_chip, e)
    except Exception:  # noqa: BLE001
        rs_html = ""
    pace = ("<section class='info pb' style='margin-top:14px'><h3>展開とバイアス(参考)</h3>" + bias_figure(r, b, conn) + rs_html
            + (bias_section(b) if b else "<h4>当日の内外の偏り</h4><p>データなし(記録が無い)</p>")
            + "<details class='more'><summary>ペースと隊列の予想の注記</summary>"
            + "<p><b>想定ペース</b>: 確認できない(中央でも自動の予想が実際のペースとほぼ相関しないため出さない)</p>"
            + (lines or "<p>予想の隊列: データなし</p>") + "</details></section>")
    # 並びは中央にそろえる: 買い目 → 印 / 分析マーク → 展開 → 全頭 → 払戻 → 暫定版の注意 → 補足・履歴
    # (phase106 5。2026-10-26 に買い目を見出しのすぐ下へ、暫定版の注意を下へ)
    # 自分の馬券・読みは予想(展開・全頭の一覧)の下に(phase161)
    return page(f"{r['track']}{r['race_number']}R(地方)", head + glance_html(r, conn, jd) + bets_section(jd, res, r)
                + f"<div class='hero solo' style='margin-top:14px'>{marks_card(r)}</div>"
                + pace + table + user_bet_card(r, res, jd) + user_read_card(r, res) + payout_section(res, r["horses"]) + f"<div style='margin-top:14px'>{warn_fold()}</div>"
                + f"<div class='two'>{_meta_card(r)}{history_card(conn, r)}</div>")


def day_page(d: str, rows: list[dict], conn) -> str:
    bs = _bs()
    e = bs.e
    body = [bs.heading("RACE DAY · 地方(暫定版)", f"{e(d)} の地方の予想"), warn_fold()]
    summ = next((r.get("lean_day") for r in rows if r.get("lean_day")), None)  # 場ごとの前残り・差し(phase256 6 章)
    for track in dict.fromkeys(r["track"] for r in sorted(rows, key=lambda x: x["race_id"])):
        code = next((str(x["race"].get("track_code") or x["race_id"][4:6]) for x in rows if x["track"] == track), None)
        try:
            import site_corner
            lean_html = site_corner.day_lines_html(summ, code, "nar", e)
        except Exception:  # noqa: BLE001 - 参考の表示
            lean_html = ""
        cards = []
        for r in (x for x in rows if x["track"] == track):
            c = card(r, conn, None)  # ◎の着順は状態のタグ(nar_state)に入っている
            extra = c.get("bias_extra", []) + ([f"<span class='note'>{e(r['reason'])}</span>"] if r.get("reason") else [])  # 内外の強の札(phase263)
            cards.append(bs.nar_row({**c, "extra": extra}, ""))  # 表をやめてカード(phase74 3章 2)
        import site_weather  # phase289: 当日の天候・馬場(start より前の日は出さない)
        wx = site_weather.head_html(site_weather.nar_track(d, code))
        body.append(f"<h2>{e(track)}{wx}</h2>{lean_html}<div class='card' style='padding:0 12px'><div class='races' style='padding:0'>{''.join(cards)}</div></div>")
    return page(f"{d} の地方の予想", "".join(body))


def warn_fold() -> str:
    """暫定版(未承認モデル)の注意を折りたたみで(phase74 9.1 Q1。中身は WARN と同じ)。"""
    inner = WARN.replace("<div class='card warn'>", "<div class='warn' style='margin-top:8px'>", 1)
    return f"<details class='card'><summary>暫定版(未承認モデル)の注意</summary>{inner}</details>"


def index_page(by_date: dict[str, list[dict]]) -> str:
    e = _bs().e
    if not by_date:
        return page("地方の予想", f"{_bs().heading('RACE DAYS · 地方(暫定版)', '地方の予想')}{warn_fold()}<div class='card'>地方の予想はまだありません"
                    "(<code>python scripts/nar_predict.py run</code> で作成)。</div>")
    trs = []
    for d in sorted(by_date, reverse=True):
        rs = by_date[d]
        ok = sum(1 for r in rs if r["status"] in ("ok", "ok_stale"))
        ng = sum(1 for r in rs if r["status"] == "failed")
        tracks = "・".join(dict.fromkeys(r["track"] for r in sorted(rs, key=lambda x: x["race_id"])))
        trs.append(f"<tr><td><a href='nar_day_{d.replace('-', '')}.html'>{e(d)}</a></td><td>{e(tracks)}</td>"
                   f"<td class='num'>{ok}</td><td class='num'>{ng}</td></tr>")
    return page("地方の予想", f"{_bs().heading('RACE DAYS · 地方(暫定版)', '地方の開催日')}{warn_fold()}<div class='card scroll'><table><tr><th>開催日</th><th>場</th>"
                f"<th>予想あり</th><th>失敗</th></tr>{''.join(trs)}</table></div>")


def guide_page(model_path: Path | None = None) -> str:
    bs = _bs()
    e, pct = bs.e, bs.pct
    from keiba_ai import nar_model as nm
    art = nm.load_artifact(model_path or nm.MODEL_PATH)
    perf = "<p class='note'>モデルのファイルを読めないため、性能の数値は確認できない。</p>"
    if art is not None:
        v = (art.metrics or {}).get("valid", {})
        cw, c3 = v.get("calibration_win", {}), v.get("calibration_top3", {})

        def ratios(c):
            return "、".join(f"{g['ratio']:.2f}" for g in c.get("groups", []))
        ci = v.get("improve_vs_baseline_ci95") or [None, None]
        hc = v.get("honmei_minus_favorite_ci95") or [None, None]
        perf = (f"<table><tr><th>項目</th><th>値(検証期間 {e(' 〜 '.join(art.periods.get('valid', [])))}、{v.get('races', '—')}レース)</th></tr>"
                f"<tr><td>対数損失(小さいほど良い)</td><td>モデル {v.get('logloss_model', 0):.3f} / 基準(過去の人気+前走の着順){v.get('logloss_baseline', 0):.3f}"
                f" / 市場(今回のオッズ){v.get('logloss_market', 0):.3f}</td></tr>"
                f"<tr><td>基準との差</td><td>{v.get('improve_vs_baseline', 0):+.3f}(95%区間 {ci[0]:+.3f}〜{ci[1]:+.3f})</td></tr>"
                f"<tr><td>勝率の校正(見込みと実際の比、低い群→高い群)</td><td>{e(ratios(cw))}"
                f"({'合格' if cw.get('pass') else '不合格'}。基準: 見込み100以上の群がすべて0.85〜1.15)</td></tr>"
                f"<tr><td>3着内率の校正</td><td>{e(ratios(c3))}({'合格' if c3.get('pass') else '不合格'})</td></tr>"
                f"<tr><td>3着内率が最大の馬の3着内率</td><td>{pct(v.get('honmei_top3'))}(1番人気 {pct(v.get('favorite_top3'))}、差 "
                f"{(v.get('honmei_minus_favorite') or 0) * 100:+.1f}pt、95%区間 {(hc[0] or 0) * 100:+.1f}〜{(hc[1] or 0) * 100:+.1f}pt)</td></tr></table>")
    body = f"""{bs.heading('HOW TO READ · 地方', '地方の予想の見方')}{WARN}
<div class='card'><b>勝率</b>: 1着になる確率の推定(レース内の合計1)。<b>連対率</b>: 2着以内(参考。校正を確かめていない)。
<b>3着内率</b>: 3着以内(合計3)。どれもモデルの推定で、保証ではありません。今回のレースのオッズ・人気は入力に使っていません。</div>
<div class='card'><b>モデルの状態</b>: 保留(未承認)。合否の判定(2026-07〜09 の1回だけ)は実行していません。
勝率と情報量は検証期間で基準を満たしましたが、予測の一番低い群の3着内率が実際より高く(過大)、どの直し方でも合わせられませんでした。</div>
<div class='card'><b>検証期間の結果</b>(独立した検証ではありません: この期間は開発で何度も使い、表示中のモデルはこの期間も学習に使って当てはめ直しています)
<div class='scroll'>{perf}</div></div>
<div class='card'><b>取得</b>: 出馬表は netkeiba の地方のページ(3秒間隔)。取消・除外の表示の読み取りは、実際の取消のページでは未確認です。
「発走後に作成」の予想は、発走前の予想として扱わないでください。</div>"""
    return page("地方の予想の見方", body)


def _nav_item(r: dict | None) -> dict | None:
    return {"rid": r["race_id"], "r": r["race_number"]} if r else None


def _card_horses(r: dict) -> list[dict]:
    """自分の馬券・読みのカードの出走馬 [{num, frame, name, scratched}](馬番の順)。"""
    horses = [{"num": h.get("horse_number"), "frame": h.get("post_position"), "name": h.get("horse_name") or "", "scratched": bool(h.get("scratched"))}
              for h in r["horses"]]
    horses.sort(key=lambda h: h["num"] or 99)
    return horses


def _card_post(r: dict) -> str | None:
    """カードの発走時刻("YYYY-MM-DD HH:MM")。予想の記録の時刻、無ければ出馬表の文字。"""
    pt = r.get("post_time") or ""
    return pt[:16].replace("T", " ") if len(pt) >= 16 else (f"{r['race_date']} {r['race'].get('post_time_text')}" if r["race"].get("post_time_text") else None)


def _results_done(res: dict | None) -> bool:
    return bool(res and (res.get("full") or res.get("cancelled")))


def user_bet_card(r: dict, res: dict | None, jd: dict | None) -> str:
    """自分の馬券のカード(phase126、中央の build_site.user_bet_card と同じ形)。正式な結果の前はフォーム。作れなければ空。"""
    bs = _bs()
    if getattr(bs, "site_bets", None) is None:
        return ""
    try:
        top = max((h for h in r["horses"] if h.get("top3") is not None), key=lambda h: h["top3"], default=None)
        ctx = {"rid": r["race_id"], "kind": "nar", "date": r["race_date"], "track": r["track"], "r": r["race_number"], "post_time": _card_post(r),
               "context": {"verdict": (jd or {}).get("verdict"), "pick": (top or {}).get("horse_name"), "pick_num": (top or {}).get("horse_number")}}
        return bs.site_bets.card_for(ctx, _card_horses(r), open_form=not _results_done(res))
    except Exception:  # noqa: BLE001
        return ""


def user_read_card(r: dict, res: dict | None) -> str:
    """読みのカード(phase154、中央の build_site.user_read_card と同じ形)。正式な結果の前だけ出す。作れなければ空。"""
    bs = _bs()
    if getattr(bs, "site_reads", None) is None:
        return ""
    try:
        ctx = {"rid": r["race_id"], "kind": "nar", "date": r["race_date"], "post_time": _card_post(r)}
        return bs.site_reads.card_for(ctx, _card_horses(r), open_form=not _results_done(res))
    except Exception:  # noqa: BLE001
        return ""


def judgement(r: dict) -> dict | None:
    """判定・信頼度・買い目A(phase68)。発走前に記録した予想の行と基準の版だけから作る(結果は見ない)。発走後に作った行は出さない。"""
    if r.get("post_hoc"):
        return None
    from keiba_ai import nar_display as nd
    return nd.evaluate(r)


def judged_bets(jd: dict | None, res: dict | None) -> list[dict]:
    from keiba_ai import nar_display as nd
    return [{**b, **nd.judge_bet(b, res)} for b in (jd or {}).get("bets", [])]


def nar_state(r: dict, res: dict | None, today: str | None = None, jd: dict | None = None) -> dict:
    """結果状態(UI 仕様 6.3、中央の jra_state と同じ順。phase68)。的中・不的中は買い目A で決める。
    正式な結果の取り込みは当日の夜〜翌日のため、全頭そろった速報も無ければ開催日の翌日までは「結果待ち」。"""
    bs = _bs()
    today = today or datetime.now(JST).date().isoformat()
    if res is None or (not res["cancelled"] and not res.get("full")):
        wait_until = (datetime.fromisoformat(r["race_date"]) + timedelta(days=1)).date().isoformat()
        if wait_until >= today:
            return bs._st("結果待ち", "… 結果待ち", "st-wait")
        return bs._st("結果未取得", "? 結果未取得", "st-warn")
    if res["cancelled"]:
        return bs._st("中止", "⊘ 中止", "st-warn")
    live = "(速報)" if res["source"] == "live" else ""
    top = next((h for h in r["horses"] if h.get("top3_max")), None)
    hon = f"◎ {_finish_text(res, top.get('horse_number'))}" if top else ""
    if jd is None:
        return bs._st("結果あり", "■ 結果あり" + live, "", hon)
    if jd["verdict"] == "見送り":
        return bs._st("見送り", "− 見送り" + live, "st-miss", hon)
    bets = judged_bets(jd, res)
    if not bets:
        return bs._st("結果あり", "■ 結果あり" + live, "", hon + "・買い目A なし")
    if any(b["hit"] for b in bets):
        return bs._st("的中", "✓ 買い目A 的中" + live, "st-hit", hon)
    scr = res.get("scratched") or set()
    if top and top.get("horse_number") in scr:
        return bs._st("取消", "⊘ ◎取消", "st-warn", "◎が取消・除外")
    if all(b["refund"] for b in bets):
        return bs._st("返還", "↺ 返還" + live, "st-miss", hon)
    if any(b["unknown"] for b in bets):
        return bs._st("結果未取得", "? 払戻を確認できない", "st-warn", hon)
    return bs._st("不的中", "✗ 買い目A 不的中" + live, "st-miss", hon + ("・一部返還" if any(b["refund"] for b in bets) else ""))


NAR_PARITY_NOTE = ("地方の判定・買い目は暫定版(未承認モデル)。検証期間では、3着内率が最大の馬(◎)の3着内率は1番人気より低かった"
                   "(70.3% 対 76.4%)。判定の基準は地方の予想の分布から作った暫定のもの、券種の選び方は中央の値のまま(地方では確かめていない)")


def signal(jd: dict | None) -> str:
    bs = _bs()
    if jd is None:
        return "<span class='signal skip'>判定なし</span>"
    v, g = jd["verdict"], jd.get("grade") or ""
    cls = {"買い": "buy", "少額": "watch"}.get(v, "skip") + bs.grade_class(v, g)
    label = {"買い": "買い判定"}.get(v, v) + (f" {g}" if g and v != "見送り" else "")  # 「地方」は付けない(11/21 ユーザー)
    return f"<span class='signal {cls}' title='地方の暫定の基準'>{bs.e(label)}</span>"


def _who(h: dict) -> str:
    w = h.get("weight_carried")
    try:
        kg = f"{float(w):.1f}kg" if w not in (None, "") else None
    except (TypeError, ValueError):
        kg = str(w)
    return " · ".join(x for x in (h.get("jockey"), h.get("sex_age"), kg) if x)


def marks_card(r: dict) -> str:
    """印(3着内率の順)。中央の MODEL PICK と同じ形: ◎を大きく、推定勝率・3着内率のタイル、下に○▲△☆(2026-10-26 見た目の統一)。"""
    from keiba_ai import nar_display as nd
    bs = _bs()
    e, pct = bs.e, bs.pct
    ms = nd.marks(r["horses"])
    eyebrow = "<div class='eyebrow'>MODEL PICK · 本命・注目馬</div>"
    if not ms:
        return f"<section class='info'>{eyebrow}<p>—</p>{analysis_marks_card()}</section>"
    _m, top, tie0 = ms[0]
    ven = r.get("venue") or r.get("going")  # 足し引き(phase305・313)のどちらかがあるか。印の順は元の数字のまま、出す率だけ shown() を通す
    act = [h for h in r["horses"] if not h.get("scratched") and h.get("top3") is not None]

    def tie_of(h, tie):  # 足し引きのあるレースは、画面の数字が同じ馬がいるときだけ「同率」と書く
        return any(x is not h and shown(r, x) == shown(r, h) for x in act) if ven else tie
    is_max = not ven or all(shown(r, x) <= shown(r, top) for x in act)  # ◎ の数字が画面でも一番か
    rest = "".join(f"<div><b class='mark'>{m}</b>{bs.num_chip(h.get('horse_number'), h.get('post_position'))} {e(h.get('horse_name') or '')}"
                   f" <span class='note'>3着内率 {pct(shown(r, h))}{'(同率)' if tie_of(h, tie) else ''}</span></div>" for m, h, tie in ms[1:])
    side_note = (venue_note(r, "。") if ven else None) or "中央と同じく3着内率の順。推奨ではない"
    return (f"<section class='info mpick'><div class='pk-main'>{eyebrow}<h2><b class='mark'>◎</b> "
            f"{bs.num_chip(top.get('horse_number'), top.get('post_position'))} {e(top.get('horse_name') or '')}</h2><p>{e(_who(top))}</p>"
            "<div class='stats'>"
            + bs.stat("推定勝率", pct(shown(r, top, "win")), "モデルの推定")
            + bs.stat("推定3着内率", pct(shown(r, top)),
                      "3着内率が最大" + ("(同率あり)" if tie_of(top, tie0) else "") if is_max else "モデルの推定")
            + f"</div></div><div class='pk-side'><div class='picklist'>{rest}</div><p class='note ex'>{e(side_note)}</p>"
            + analysis_marks_card() + "</div></section>")


def analysis_marks_card() -> str:
    """分析マークは地方では出さない旨(phase106 5)。中央で該当なしのときと同じく MODEL PICK のカードの中の1行(2026-10-26)。"""
    return ("<p class='ref-line ex'><span class='eyebrow ref'>REFERENCE ONLY · 分析マーク</span> "
            "分析マーク(危険な人気馬・騎手補正)は地方では出さない(中央のデータで確かめた規則のため)</p>")


def bets_section(jd: dict | None, res: dict | None, r: dict) -> str:
    bs = _bs()
    e, pct = bs.e, bs.pct
    if jd is None:
        return bs.panel("本線の買い目(買い目A)", "判定なし(発走前の予想の記録なし・頭数不足など)", attrs=" style='margin-top:14px'")
    names = {h.get("horse_number"): (h.get("horse_name") or "", h.get("post_position")) for h in r["horses"]}
    trs = []
    for b in judged_bets(jd, res):
        sep = " → " if b["type"] in ("馬単", "3連単") else " - "
        label = bs.combo_html([(n, names.get(n, ('?', None))[1], names.get(n, ('?', None))[0]) for n in b["nums"]], sep)
        if b["hit"]:
            tag = f"<span class='tag hit'>的中 {b['yen']:,}円</span>"
        elif b["refund"]:
            tag = "<span class='tag skip'>返還</span>"
        elif b["unknown"]:
            tag = "<span class='tag skip'>確認できない</span>"
        elif b["hit"] is False:
            tag = "<span class='tag miss'>外れ</span>"
        else:
            tag = "—"
        trs.append(f"<tr><td>{e(b['type'])}</td><td class='l'>{label}</td><td>推定 {pct(b['p'])}</td><td>{tag}</td></tr>")
    skip = jd["verdict"] == "見送り"
    # 中央の main_bets_panel と同じ形(見出しの行に点数・金額と判定、2026-10-26 見た目の統一)
    head = (f"自信スコア {pct(jd['score'])}"
            + (f" / 見送りの理由: {e('・'.join(jd['reasons']))}" if jd["reasons"] else "")
            + ("" if jd["has_rules"] else " / 判定の基準(config/nar_betting_rules.json)が無い"))
    money = "" if skip else f" / 計 {len(trs)}点・購入想定額 {len(trs) * 100:,}円(1点100円)"
    body = (f"<div class='tablewrap'><table><tr><th>券種</th><th class='l'>組み合わせ</th><th>推定的中率</th><th>結果</th></tr>{''.join(trs)}</table></div>"
            f"<div class='body'><p class='note'>{e(jd['rule'] or '')}{'。見送りのため参考' if skip else ''}</p>"
            f"<details><summary>暫定版の注記</summary>"  # 長い注記は畳む(2026-10-26)
            f"<p class='note ex'>{e(NAR_PARITY_NOTE)}。馬単・馬連・3連複の推定的中率は勝率から Harville(地方モデルの λ)で作った値</p></details></div>")
    out = bs.panel("本線の買い目(買い目A)", head + money, signal(jd), body, " style='margin-top:14px'")
    return f"<div class='dim'>{out}</div>" if skip else out


def first_row(conn, rid: str):
    """最初の予想(phase62 1章 6.1): status が ok・ok_stale で発走後でない行のうち、prediction_id の最も小さいもの
    (latest_rows と同じ並び)。無ければ None。"""
    if conn is None:
        return None
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT * FROM nar_predictions WHERE race_id=? AND status IN ('ok', 'ok_stale') AND post_hoc=0 "
                        "ORDER BY prediction_id LIMIT 1", (rid,)).fetchone()


def history_card(conn, r: dict) -> str:
    """最初の予想と表示している予想(最終)。3着内率が最大の馬が変わったかを出す(推奨ではない)。"""
    from keiba_ai import nar_display as nd
    from keiba_ai import nar_lore_adj as lore_adj
    bs = _bs()
    e = bs.e
    if r["status"] not in ("ok", "ok_stale"):
        return ""
    first = first_row(conn, r["race_id"])

    def top(horses):
        h = next((h for h in horses if h.get("top3_max")), None)
        return f"{h.get('horse_number')} {h.get('horse_name') or ''}" if h else "—"
    final = f"{bs.hm_label(r.get('predicted_at'))}: 3着内率が最大 {top(r['horses'])}"
    if first is None:
        body = f"<div>表示中 {e(final)}</div><div class='note'>発走前の予想の記録なし(表示中の予想は発走後に作成)</div>"
    elif first["prediction_id"] == r.get("prediction_id"):
        body = f"<div>{e(final)}</div><div class='note'>発走前の予想の記録は1件(最初と最終が同じ)</div>"
    else:
        fh = lore_adj.apply(nd.display_horses(json.loads(first["horses_json"]) if first["horses_json"] else [], r["race_date"]), r["race_date"])
        changed = top(fh) != top(r["horses"])
        body = (f"<div>最初 {e(bs.hm_label(first['predicted_at']))}: 3着内率が最大 {e(top(fh))}</div><div>最終 {e(final)}</div>"
                f"<div class='note'>{'3着内率が最大の馬が変わった' if changed else '3着内率が最大の馬は同じ'}</div>")
    return f"<section class='info'><h3>予想の履歴</h3>{body}</section>"


def result_html(res: dict | None, top_num, horses: list[dict]) -> str:
    """一覧のカードの結果の行(Issue #18、中央の result_line と同じ形)。全頭そろった結果(正式・速報)があるときだけ。
    速報には「(速報)」を付け、取消と中止を見分けない(phase68)。ページに載っていない馬の着順は「確認できない」。"""
    if res is None or res["cancelled"] or not res.get("full"):
        return ""
    bs = _bs()
    fin, live = res["finish"], res["source"] == "live"
    hon = ""
    if top_num is not None:
        n = int(top_num)
        scr = res.get("scratched")
        txt = bs.hon_finish_text(fin.get(n), None if scr is None else n in scr, n in fin) + ("(速報)" if live else "")
        hon = f"<span class='fin{' f3' if fin.get(n) in (1, 2, 3) else ''}'>{bs.e(txt)}</span>"
    frames = res.get("frames") or {h.get("horse_number"): h.get("post_position") for h in horses}
    top = sorted((f, n, frames.get(n)) for n, f in fin.items() if f in (1, 2, 3))
    return bs.result_parts(hon, top)


def soon_item(r: dict, conn, jd: dict | None, top: dict | None) -> dict | None:
    """直前の 1 画面(phase128)の地方の材料。発走時刻か ◎ が無ければ None。作れなければ None(サイトは止めない)。"""
    try:
        bs = _bs()
        pt = r.get("post_time") or ""
        post = pt[:16].replace("T", " ") if len(pt) >= 16 else (f"{r['race_date']} {r['race'].get('post_time_text')}"
                                                              if r["race"].get("post_time_text") else None)
        if not post or not top or r.get("post_hoc"):
            return None
        import site_signals
        info = (r.get("signals") or {}).get("info") or {}
        pop_of = {int(k): v["pop"] for k, v in info.items() if (v or {}).get("pop") is not None}
        import site_soon
        by_num = {int(h["horse_number"]): h for h in r["horses"] if h.get("horse_number")}
        dacc: dict = {}  # 危ない人気馬は馬ごとにまとめる(phase180)
        add = lambda num, why: site_soon.add_danger(  # noqa: E731
            dacc, int(num), int(num), by_num.get(int(num), {}).get("post_position"), by_num.get(int(num), {}).get("horse_name") or "",
            pop_of.get(int(num)), why)
        for num, en in (r.get("fade") or {}).items():
            if en and en.get("fade"):
                add(num, en.get("reason") or "人気ほど来ない")  # 当たった印の言葉(phase228)
        for num, en in (r.get("fade") or {}).items():  # 転入の札(H088、phase178)。直前の画面は 1〜3 番人気だけ
            if en and en.get("transfer") and pop_of.get(int(num), 99) <= 3:
                add(num, "人気ほど走らない(転入)")
        ups = []
        for num, en in (r.get("fade") or {}).items():  # 上がり好走(H103、phase144)
            if en and en.get("up"):
                h0 = next((h for h in r["horses"] if h.get("horse_number") == int(num)), {})
                ups.append((num, h0.get("post_position"), h0.get("horse_name") or ""))
        for num, sigs in ((r.get("signals") or {}).get("by_num") or {}).items():
            if sigs and pop_of.get(int(num), 99) <= 3:
                for w in site_signals.minus_words(sigs):  # 「印 −○」は 11/17 に札の名前へ替えた(転入は下の行で出す)
                    add(num, w)
        for h in r["horses"]:
            if h.get("lore_adj") and pop_of.get(h.get("horse_number"), 99) <= 3:
                add(h["horse_number"], "転入の補正")
        jminus, jplus = jockey_soon(r, pop_of)  # 騎手の札(phase189)を直前の画面にも(2026-11-06)
        for num in jminus:
            add(num, "人気ほど来ない騎手(この場)")
        kplus = kochi_soon(r, conn)  # 人気以上に来る(高知馬)(phase292)
        dangers = site_soon.danger_rows(dacc, bs.soon_helpers())
        b = load_bias(conn, r) if conn is not None else None
        if b is None or b.get("stage") == "hidden":
            bias = "記録なし"
        elif b.get("excluded"):
            bias = "対象外"
        elif b.get("b_day") is None:
            bias = "同じ日・同じ場の確定がまだ無い"
        else:
            bias = f"{b.get('lean') or '—'}寄り" + ("(強)" if b.get("strong") else "") + f"・{b['n_prior']}R から"
        ok_b = b is not None and b.get("stage") != "hidden" and not b.get("excluded") and b.get("b_day") is not None
        b_side = b.get("lean") if ok_b else None
        n_front = (r.get("formation") or {}).get("n_front")
        import site_market
        s1 = None  # 抜けた馬(phase157): 直前の出馬表の単勝で 1.5 倍未満の馬と、次にオッズの低い 3 頭
        st = site_market.standout((r.get("signals") or {}).get("odds") or {})
        if st:
            by_num = {int(h["horse_number"]): h for h in r["horses"] if h.get("horse_number")}
            hh = lambda n: (n, by_num.get(int(n), {}).get("post_position"), by_num.get(int(n), {}).get("horse_name") or "")  # noqa: E731
            s1 = {"num": st[0], "frame": hh(st[0])[1], "name": hh(st[0])[2], "odds": r["signals"]["odds"][st[0]], "rivals": [hh(n) for n in st[1]]}
        return {"kind": "nar", "rid": r["race_id"], "href": f"nar_race_{r['race_id']}.html", "post_time": post, "track": r["track"],
                "r": r["race_number"], "name": r["race"].get("race_name") or "", "signal": signal(jd),
                "top": {"num": top.get("horse_number"), "frame": top.get("post_position"), "name": top.get("horse_name"),
                        "top3": shown(r, top), "pop": pop_of.get(top.get("horse_number"))},  # 率は画面に出す数字(phase305)
                "dangers": dangers, "ups": ups, "jplus": jplus, "kplus": kplus, "bancho": bancho_soon(r),  # 番長(phase302)
                "front_n": int(n_front) if n_front is not None else None, "bias": bias, "pop_at": None,
                "bias_side": b_side, "bias_strong": bool(b_side and b.get("strong")), "bias_n": b.get("n_prior") if b_side else None,
                "s1": s1, "mb": mb_of(r), "value": value_item(r)}
    except Exception:  # noqa: BLE001
        return None


def value_item(r: dict) -> dict | None:
    """レース詳細のサマリの「人気のわりに来そう」の材料(phase206)。None なら行を出さない。直前の画面には出さない。"""
    try:
        import site_nar_value
        g = site_nar_value.glance_value(r.get("value"))
    except Exception:  # noqa: BLE001
        return None
    if g is None or g.get("unknown"):
        return g
    by_num = {int(h["horse_number"]): h for h in r["horses"] if h.get("horse_number")}
    return {**g, "show": [{"num": n, "frame": by_num.get(n, {}).get("post_position"), "name": by_num.get(n, {}).get("horse_name") or "",
                           "pop": pop} for n, pop in g["show"]]}


def mb_of(r: dict) -> dict | None:
    """万馬券の見込み(phase179、表示だけ): 直前の出馬表の単勝(signals.odds)から。作れなければ None。"""
    import site_manbaken
    odds = [v for v in ((r.get("signals") or {}).get("odds") or {}).values() if isinstance(v, (int, float))]
    return site_manbaken.chance(odds, "nar") if odds else None


def glance_html(r: dict, conn, jd: dict | None) -> str:
    """レース詳細の 3 行サマリ(phase129 1c)。材料は直前の 1 画面の soon_item(1 行目は土台、phase145)。作れなければ出さない。"""
    try:
        import site_glance
        top = next((h for h in r["horses"] if h.get("top3_max")), None)
        it = soon_item({**r, "post_hoc": False}, conn, jd, top)
        if it and r.get("post_hoc"):
            it = {**it, "mb": None, "value": None}  # 発走後に作った予想には万馬券の見込み(phase179)・人気のわりに来そう(phase206)を出さない
        return site_glance.glance_card(it, _bs().soon_helpers())
    except Exception:  # noqa: BLE001
        return ""


def card(r: dict, conn, today: str | None) -> dict:
    """トップの地方の一覧の1件(phase62 1章)。「本命」とは書かない。"""
    race = r["race"]
    top = next((h for h in r["horses"] if h.get("top3_max")), None) if r["status"] in ("ok", "ok_stale") else None
    res = race_result(conn, r["race_id"], r["race_date"]) if top else None
    jd = judgement(r) if top else None
    label = STATUS_LABEL.get(r["status"], r["status"]) + ("・発走後に作成" if r.get("post_hoc") else "")
    pt = race.get("post_time_text") or ((r.get("post_time") or "")[11:16] or None)
    bias = bias_extra(conn, r) + lean_extra(r)  # 内外の偏りが「強」・前残り / 差しが「強め」のレースだけ(phase263、表示だけ)
    return {"date": r["race_date"], "track": r["track"], "r": r["race_number"], "rid": r["race_id"],
            "href": f"nar_race_{r['race_id']}.html", "post_time": pt, "name": race.get("race_name"),
            "course": f"{race.get('distance_m')}m" if race.get("distance_m") else "",
            "top_num": top.get("horse_number") if top else None, "top_name": top.get("horse_name") if top else None,
            "top_frame": top.get("post_position") if top else None,
            "heads": len([h for h in r["horses"] if not h.get("scratched")]) or None,
            "top3": shown(r, top) if top else None, "status_label": label,  # ◎ の率は画面に出す数字(phase305)
            "status_warn": r["status"] not in ("ok",) or bool(r.get("post_hoc")), "state": nar_state(r, res, today, jd),
            "signal": signal(jd), "rec": bool(jd and jd["verdict"] in ("買い", "少額")), "bets": len(jd["bets"]) if jd else 0,
            "result": result_html(res, top.get("horse_number"), r["horses"]) if top else "", "extra": lore_extra(r["horses"]) + fade_extra(r) + front_extra(r) + bias, "bias_extra": bias,
            "soon": soon_item(r, conn, jd, top)}  # 直前の 1 画面(phase128)


def build_nar(nar_db: Path | None, out: Path, today: str | None = None) -> dict:
    """地方のページを作る。間だけ race_result を覚える(phase216 D1)。"""
    global _RESULT_MEMO
    _RESULT_MEMO = {}
    try:
        return _build_nar(nar_db, out, today)
    finally:
        _RESULT_MEMO = None


def _build_nar(nar_db: Path | None, out: Path, today: str | None = None) -> dict:
    rows, conn = _load(nar_db)
    bancho_on = _bancho_refresh(nar_db, today)  # 番長の今の状態(phase302。start の日から、結果の取り込みの後に作り直す)
    attach_formation(rows, conn)  # 隊列の予想(phase85、表示だけ)
    attach_hana(rows, conn, today)  # ハナの見込み(phase137、表示だけ)
    attach_corner(rows, conn, today)  # 上がりやすい馬の矢印と今日のここまでの前残り・差し(phase256 6 章、表示だけ)
    attach_signals(rows, conn)  # 印の重なり(試験、phase105、表示と記録だけ)
    attach_fade(rows, conn)  # 消し候補(表示だけ、phase117)
    attach_value(rows)  # 人気のわりに来そう(表示と記録だけ、phase206。印の重なりの発走前のオッズを使う)
    attach_venue(rows, conn)  # 場の特徴の足し引き(phase305、表示の数字だけ。r["horses"]・記録・判定は変えない)
    attach_going(rows, conn)  # 今日の馬場での実績の足し引き(phase313、表示の数字だけ。attach_venue の後。r["horses"]・r["venue"] は変えない)
    by_date: dict[str, list[dict]] = {}
    for r in rows:
        by_date.setdefault(r["race_date"], []).append(r)
    cards, roi = [], []
    for d, rs in by_date.items():
        rs_sorted = sorted(rs, key=lambda x: (x["track"], x["race_number"] or 0))
        for i, r in enumerate(rs_sorted):
            prev_r = rs_sorted[i - 1] if i > 0 and rs_sorted[i - 1]["track"] == r["track"] else None
            next_r = rs_sorted[i + 1] if i + 1 < len(rs_sorted) and rs_sorted[i + 1]["track"] == r["track"] else None
            _bs().write_page(out, f"nar_race_{r['race_id']}.html", race_page(r, conn, prev_r, next_r, today))
            cards.append(card(r, conn, today))
            rec = stats_record(r, conn, today)
            if rec is not None:
                roi.append(rec)
            record_place_trial(r)
        _bs().write_page(out, f"nar_day_{d.replace('-', '')}.html", day_page(d, rs, conn))
    _bs().write_page(out, "nar_index.html", index_page(by_date))
    _bs().write_page(out, "nar_guide.html", guide_page())
    if bancho_on:  # 番長の一覧(phase302、表示だけ。「自分用」の中のページ)。作れなくても地方のページは作る
        try:
            import site_nar_bancho
            day = today or datetime.now(JST).date().isoformat()
            _bs().write_page(out, "nar_bancho.html",
                             _bs().page("番長の一覧", site_nar_bancho.page_body(rows, day, _bs()), active="bancho"))
        except Exception:  # noqa: BLE001 - 参考の表示(前のページのまま)
            pass
    try:  # 的中率・期待値(phase234、表示だけ)の材料。作れなくても地方のページは作る
        ev = ev_material(rows, conn, today)
    except Exception as exc:  # noqa: BLE001
        ev = {"records": [], "n": 0, "today": [], "error": f"{type(exc).__name__}: {exc}"}
    if conn is not None:
        conn.close()
    return {"races": len(rows), "days": len(by_date), "cards": cards, "roi_records": roi, "ev": ev}


def ev_material(rows: list[dict], conn, today: str | None = None) -> dict:
    """phase234 の材料。records = 発走前の予想 × 正式の結果(全頭そろった物、的中率の表)、past = そのうち発走前のオッズのあるレース
    (過去の答え合わせ)、today = 今日の発走前のレース。単勝は印の重なりの発走前のオッズ(出馬表)、複勝の下限は nar_pre が取った
    オッズのページ(phase235、site_signals.nar_pre_odds)。どちらも発走 60 分前〜発走の間に取った物だけ。"""
    import site_ev
    import site_signals
    today = today or datetime.now(JST).date().isoformat()
    recs, n, soon, past = [], 0, [], []
    for r in rows:
        if r["status"] not in ("ok", "ok_stale") or r.get("post_hoc"):
            continue
        act = [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
        res = race_result(conn, r["race_id"], r["race_date"], today)
        official = bool(res and not res["cancelled"] and res.get("full") and res["source"] == "official")
        if not official and not (r["race_date"] == today and res is None):
            continue
        sig = r.get("signals") or {}
        wodds = sig.get("odds") or {}
        pre, pre_at = site_signals.nar_pre_odds(conn, r["race_id"], r.get("post_time"))
        horses = [{"key": h["horse_number"], "num": h["horse_number"], "name": h.get("horse_name"), "win": h.get("win"), "top3": h.get("top3"),
                   "win_odds": wodds.get(h["horse_number"]), "place_low": (pre.get(h["horse_number"]) or {}).get("place_low")} for h in act]
        if official:
            pays = {}
            for bt, combo, y, _ninki in res.get("pays") or []:
                if str(combo).isdigit():
                    pays[(bt, str(int(combo)))] = pays.get((bt, str(int(combo))), 0) + (y or 0)
            recs += site_ev.records_from_race("nar", horses, res.get("finish") or {}, pays)
            n += 1
            if wodds or pre:
                past.append({"region": "nar", "horses": horses, "finish": res.get("finish") or {}, "pays": pays})
        else:
            pt = r.get("post_time")
            soon.append({"region": "nar", "rid": r["race_id"], "label": f"{r['track']} {r['race_number']}R", "href": f"nar_race_{r['race_id']}.html",
                         "post": (pt or "")[11:16] or None, "odds_at": (sig.get("pop_at") or pre_at or "")[11:16] or None,
                         "horses": horses, "sort": pt or ""})
    return {"records": recs, "n": n, "today": soon, "past": past}


def stats_record(r: dict, conn, today: str | None = None) -> dict | None:
    """地方の回収率・的中率(参考)の1レース分(phase74 9.2。phase51 12章 中2 を変更)。中央と同じ仕様 5.4 の固定ルール
    (site_stats。印 = 表示している3着内率の順、馬連は地方の組み方)。結果は正式・全頭そろった速報だけ。
    速報で着順の無い馬は取消か確かめられないので、その馬を含む券種は「照合できない」で外す。予想・判定は変えない。"""
    if r["status"] not in ("ok", "ok_stale"):
        return None
    import site_stats

    today = today or datetime.now(JST).date().isoformat()
    probs = {str(h["horse_number"]): {"top3": h.get("top3"), "name": h.get("horse_name")}
             for h in r["horses"] if not h.get("scratched") and h.get("horse_number")}
    res = race_result(conn, r["race_id"], r["race_date"], today)
    done = bool(res and not res["cancelled"] and res.get("full"))
    pending = not done and (datetime.fromisoformat(r["race_date"]) + timedelta(days=1)).date().isoformat() >= today
    fin = (res or {}).get("finish") or {}
    scr = (res or {}).get("scratched")  # 正式: 取消・除外の馬番(着順なし・オッズなし)。速報: None(見分けない)

    def lookup(k):
        n = int(k)
        if n not in fin or (fin[n] is None and scr is None):
            return None
        return {"num": n, "scratched": n in (scr or set())}  # 競走中止(着順なし・オッズあり)は取消に入れない(中央と同じ)
    pays: dict = {}
    for bt, combo, yen, _ninki in (res or {}).get("pays") or []:
        pays[(bt, combo)] = pays.get((bt, combo), 0) + (yen or 0)  # 同着は足す
    jd = judgement(r)
    bs = _bs()
    jb = judged_bets(jd, res) if (jd and done) else []
    plan = ({"date": r["race_date"], "grade": bs.grade_key(jd["verdict"], jd.get("grade")), "verdict": jd["verdict"],
             "status": bs.plan_status(jb, done, pending), "rule": jd.get("rule_key"), "hit_p": jd.get("hit_probability"),
             "points": len(jd.get("bets") or []), "yen": sum((b.get("yen") or 0) for b in jb if b.get("hit"))}
            if jd else None)  # 判定ごとの的中率・見込みと実際(2026-10-23)
    info = (r.get("signals") or {}).get("info") or {}  # 人気 = 発走 60 分前より後の出馬表(site_signals.nar_popularity)
    pop_of = {str(k): v["pop"] for k, v in info.items() if (v or {}).get("pop") is not None}
    import site_market
    return {"date": r["race_date"], "track": r["track"], "verdict": jd["verdict"] if jd else None, "plan": plan,
            "types": site_stats.race_record(probs, lookup, done, pending, pays, region="nar"),
            "market": site_market.fav_place(pop_of, lookup, done, pending, pays, "nar")}  # 物差し(phase145)
