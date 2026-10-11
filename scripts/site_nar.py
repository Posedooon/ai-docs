"""サイトの地方のページ(reports/phase51_nar_live_design.md 6章・12章)。build_site.build から呼ぶ。

- keiba_nar.db を読み取り専用で開く。nar_predictions が無い・行が無いときは「まだありません」のページだけ作る。
- 表示するのはモデルが出した勝率・連対率(参考)・3着内率だけ。買い目・判定・期待値は出さない。
- モデルは「保留(未承認)」なので、すべてのページに「暫定版」の注意を出す。性能の数値は config/nar_model.json の metrics.valid から読む。
- 着順はレースごとに出すだけで集計しない(12章 中2)。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

NAV_NAR = '<a href="index.html">中央</a><a href="nar_index.html">地方</a><a href="nar_guide.html">地方の見方</a>'
_TRACK_FROM_COND = re.compile(r"^\s*\d+回\s+(\S+)\s+\d+日目")
STATUS_LABEL = {"ok": "予想あり", "ok_stale": "予想あり(履歴が欠けている)", "failed": "失敗", "no_entries": "対象外"}
WARN = ("<div class='card warn'><b>暫定版(未承認モデル)</b>: 地方のモデルは合否の判定の前で「保留」です(phase28 14.5)。"
        "勝率・連対率・3着内率はモデルの推定で、<b>予測の低い馬の3着内率は高めに出る傾向</b>があります。"
        "◎は「3着内率が最大の馬」で、推奨ではありません(検証期間では、この馬の3着内率は1番人気より低かった)。"
        "買い目・判定は出しません。<a href='nar_guide.html'>詳しく</a></div>")


def _bs():
    import build_site
    return build_site


def page(title: str, body: str) -> str:
    return _bs().page(title, body, nav=NAV_NAR)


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
    days = [r[0] for r in conn.execute("SELECT DISTINCT race_date FROM nar_predictions ORDER BY race_date DESC")]
    out = []
    for d in days:
        for r in nar_predict.latest_rows(conn, d):
            row = dict(r)
            row["race"] = json.loads(row["race_json"]) if row.get("race_json") else {}
            row["horses"] = json.loads(row["horses_json"]) if row.get("horses_json") else []
            row["missing"] = json.loads(row["missing_json"]) if row.get("missing_json") else {}
            row["track"] = track_name(row["race_id"], row["race"])
            out.append(row)
    return out, conn


def results(conn, rid: str) -> dict[int, int | None] | None:
    """着順(keiba_nar.db の entries)。結果の取り込みが無ければ None。"""
    rows = conn.execute("SELECT horse_number, finish_position FROM entries WHERE race_id=?", (rid,)).fetchall()
    return {n: f for n, f in rows} if rows else None


def _finish_text(res, num) -> str:
    if res is None:
        return "—"
    f = res.get(num)
    return f"{f}着" if f else "着順なし"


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
    return ("<div class='card note'>" + "<br>".join(items)
            + "".join(f"<div class='warn'>{e(w)}</div>" for w in warn) + "</div>")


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


def bias_section(b: dict | None) -> str:
    """当日の内外の偏り(参考・未検証)。確率の表とは別の欄。段階は phase52 6章 中2 で事前に固定。"""
    if not b or b.get("stage") == "hidden":
        return ""
    bs = _bs()
    e = bs.e
    when = (b.get("computed_at") or "")[11:16]
    head = f"<h2>当日の内外の偏り(参考・未検証)</h2><div class='card'><div class='note'>{e(when)} に計算。発走直前の情報。"
    if b.get("excluded"):
        return head + f"</div><div>対象外: {e(b['excluded'])}</div></div>"
    if b.get("b_day") is None:
        return head + "</div><div>同じ日・同じ場のダートで、確定したレースがまだありません。</div></div>"
    size = "(過去の分布の上位 25% に入る大きさ)" if b.get("strong") else ""
    body = (f"</div><div>今日ここまでの確定したレース {b['n_prior']} 件で、3着内の馬は市場(オッズ)の見込みより"
            f"<b>{e(b['lean'] or '—')}寄り</b>だった{size}。<span class='note'>値 {b['b_day']:+.3f}</span></div>")
    if b.get("stage") == "full" and b.get("horses_json"):
        hs = json.loads(b["horses_json"])
        trs = "".join(f"<tr><td class='num'>{h['number']}</td><td>{e(h['side'])}</td><td class='num'>{h['delta_pt']:+.1f}pt</td></tr>" for h in hs)
        body += ("<div class='scroll'><table><tr><th>番</th><th>側</th><th>市場の見込みに対する超過の変化</th></tr>" + trs + "</table></div>")
    body += ("<p class='note'>中央では、前のレースの内外の偏りが後のレースでも続く傾向が開発期間・2025 年で見られた(前向きの判定は 2026-12 以降)。"
             "地方では検証中で、確認できていない。上の確率(勝率・3着内率)には入れていない。地方モデルは枠・馬番の位置の"
             "普段の傾向を特徴量に持つので、足し合わせると二重に数える恐れがある。</p></div>")
    return head + body


def race_page(r: dict, conn) -> str:
    bs = _bs()
    e, pct = bs.e, bs.pct
    race = r["race"]
    head = (f"<p class='sub'>{e(r['race_date'])} {e(r['track'])} {r['race_number']}R ・ {e(race.get('post_time_text') or '')}発走 ・ "
            f"{e(str(race.get('distance_m') or ''))}m</p><h1>{e(race.get('race_name') or r['race_id'])}</h1>"
            f"<p class='note'>{e(race.get('conditions') or '')}</p>"
            f"<p><a href='nar_day_{r['race_date'].replace('-', '')}.html'>{e(r['race_date'])} の一覧</a></p>")
    if r["status"] not in ("ok", "ok_stale"):
        return page(f"{r['track']}{r['race_number']}R(地方)", head + WARN
                    + f"<div class='card warn'>{e(STATUS_LABEL.get(r['status'], r['status']))}: {e(r.get('reason') or '')}</div>" + _meta_card(r))
    res = results(conn, r["race_id"]) if conn is not None else None
    order = sorted(r["horses"], key=lambda h: (h["top3"] is None, -(h["top3"] or 0)))
    trs = []
    for h in order:
        if h["scratched"]:
            trs.append(f"<tr class='muted'><td></td><td class='num'>{bs.waku(h.get('post_position'))} {e(str(h.get('horse_number') or ''))}</td>"
                       f"<td>{e(h.get('horse_name') or '')}<div class='note'>{e(h.get('jockey') or '')}</div></td>"
                       "<td colspan='3' class='note'>取消・除外(予想の対象外)</td><td>—</td></tr>")
            continue
        trs.append(f"<tr><td class='mark'>{'◎' if h.get('top3_max') else ''}</td>"
                   f"<td class='num'>{bs.waku(h.get('post_position'))} {e(str(h.get('horse_number') or ''))}</td>"
                   f"<td>{e(h.get('horse_name') or '')}<div class='note'>{e(h.get('jockey') or '')} ・ {e(h.get('sex_age') or '')} "
                   f"{e(str(h.get('weight_carried') or ''))}</div></td>"
                   f"<td class='num'>{pct(h['win'])}</td><td class='num note'>{pct(h['top2'])}</td>"
                   f"<td class='num'><b>{pct(h['top3'])}</b><div class='bar' style='width:{min(100, (h['top3'] or 0) * 100):.0f}%'></div></td>"
                   f"<td>{e(_finish_text(res, h.get('horse_number')))}</td></tr>")
    table = ("<h2>全馬の確率(モデルの推定)</h2><div class='card scroll'><table style='min-width:540px'><tr><th>◎</th><th>番</th><th>馬名</th>"
             "<th>勝率</th><th>連対率※</th><th>3着内率</th><th>着順</th></tr>"
             f"{''.join(trs)}</table><p class='note'>※連対率は参考(校正を確かめていない)。並びは3着内率の順。◎ = 3着内率が最大の馬(推奨ではない)。"
             f"着順は結果の取り込み後に表示({'取り込み済み' if res else '結果の取り込みなし。中止のレースは取り込まれない'})。</p></div>")
    bias = bias_section(load_bias(conn, r)) if conn is not None else ""
    return page(f"{r['track']}{r['race_number']}R(地方)", head + WARN + _meta_card(r) + table + bias)


def day_page(d: str, rows: list[dict], conn) -> str:
    bs = _bs()
    e, pct = bs.e, bs.pct
    body = [f"<h1>{e(d)} の地方の予想</h1>", WARN]
    for track in dict.fromkeys(r["track"] for r in sorted(rows, key=lambda x: x["race_id"])):
        trs = []
        for r in (x for x in rows if x["track"] == track):
            race = r["race"]
            top = next((h for h in r["horses"] if h.get("top3_max")), None)
            res = results(conn, r["race_id"]) if conn is not None and top else None
            label = STATUS_LABEL.get(r["status"], r["status"]) + ("・発走後に作成" if r.get("post_hoc") else "")
            trs.append(f"<tr><td>{r['race_number']}R</td><td>{e(race.get('post_time_text') or '—')}</td>"
                       f"<td><a href='nar_race_{r['race_id']}.html'>{e(race.get('race_name') or '(レース名なし)')}</a>"
                       f"<div class='note'>{e(str(race.get('distance_m') or ''))}m ・ {len([h for h in r['horses'] if not h['scratched']]) or '—'}頭</div></td>"
                       f"<td>{('◎' + e(str(top.get('horse_number'))) + ' ' + e(top.get('horse_name') or '')) if top else '—'}"
                       f"<div class='note'>3着内率 {pct(top['top3']) if top else '—'}</div></td>"
                       f"<td class='{'warn' if r['status'] not in ('ok',) or r.get('post_hoc') else ''}'>{e(label)}"
                       f"{'<div class=note>' + e(r.get('reason') or '') + '</div>' if r.get('reason') else ''}</td>"
                       f"<td>{e(_finish_text(res, top.get('horse_number')) if top else '—')}</td></tr>")
        body.append(f"<h2>{e(track)}</h2><div class='card scroll'><table style='min-width:560px'><tr><th>R</th><th>発走</th><th>レース</th>"
                    f"<th>3着内率が最大の馬</th><th>状態</th><th>その馬の着順</th></tr>{''.join(trs)}</table></div>")
    return page(f"{d} の地方の予想", "".join(body))


def index_page(by_date: dict[str, list[dict]]) -> str:
    e = _bs().e
    if not by_date:
        return page("地方の予想", f"<h1>地方の予想</h1>{WARN}<div class='card'>地方の予想はまだありません"
                    "(<code>python scripts/nar_predict.py run</code> で作成)。</div>")
    trs = []
    for d in sorted(by_date, reverse=True):
        rs = by_date[d]
        ok = sum(1 for r in rs if r["status"] in ("ok", "ok_stale"))
        ng = sum(1 for r in rs if r["status"] == "failed")
        tracks = "・".join(dict.fromkeys(r["track"] for r in sorted(rs, key=lambda x: x["race_id"])))
        trs.append(f"<tr><td><a href='nar_day_{d.replace('-', '')}.html'>{e(d)}</a></td><td>{e(tracks)}</td>"
                   f"<td class='num'>{ok}</td><td class='num'>{ng}</td></tr>")
    return page("地方の予想", f"<h1>地方の予想</h1>{WARN}<div class='card scroll'><table><tr><th>開催日</th><th>場</th>"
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
    body = f"""<h1>地方の予想の見方</h1>{WARN}
<div class='card'><b>勝率</b>: 1着になる確率の推定(レース内の合計1)。<b>連対率</b>: 2着以内(参考。校正を確かめていない)。
<b>3着内率</b>: 3着以内(合計3)。どれもモデルの推定で、保証ではありません。今回のレースのオッズ・人気は入力に使っていません。</div>
<div class='card'><b>モデルの状態</b>: 保留(未承認)。合否の判定(2026-07〜09 の1回だけ)は実行していません。
勝率と情報量は検証期間で基準を満たしましたが、予測の一番低い群の3着内率が実際より高く(過大)、どの直し方でも合わせられませんでした(phase28 11〜14章)。</div>
<div class='card'><b>検証期間の結果</b>(独立した検証ではありません: この期間は開発で何度も使い、表示中のモデルはこの期間も学習に使って当てはめ直しています)
<div class='scroll'>{perf}</div></div>
<div class='card'><b>取得</b>: 出馬表は netkeiba の地方のページ(3秒間隔)。取消・除外の表示の読み取りは、実際の取消のページでは未確認です。
「発走後に作成」の予想は、発走前の予想として扱わないでください。</div>"""
    return page("地方の予想の見方", body)


def build_nar(nar_db: Path | None, out: Path) -> dict:
    rows, conn = _load(nar_db)
    by_date: dict[str, list[dict]] = {}
    for r in rows:
        by_date.setdefault(r["race_date"], []).append(r)
    for d, rs in by_date.items():
        for r in rs:
            (out / f"nar_race_{r['race_id']}.html").write_text(race_page(r, conn), encoding="utf-8")
        (out / f"nar_day_{d.replace('-', '')}.html").write_text(day_page(d, rs, conn), encoding="utf-8")
    (out / "nar_index.html").write_text(index_page(by_date), encoding="utf-8")
    (out / "nar_guide.html").write_text(guide_page(), encoding="utf-8")
    if conn is not None:
        conn.close()
    return {"races": len(rows), "days": len(by_date)}
