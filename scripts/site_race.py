"""レース詳細の部品と札(central_*・*_tags。坂路の札もここ)(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[1] / "src") not in sys.path:  # build_site と同じ(src の keiba_ai を読む)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from keiba_ai.tracking import AUTO_FLAG  # noqa: E402

from site_base import (
    WAKU_COLORS,
    e,
    NETKEIBA_JRA,
    NETKEIBA_NAR,
    MARKS,
    DANGER_TITLE,
    horse_num,
    num_frame,
    STATS_SOURCES,
    EXTRA_DB,
    BIAS_FROM,
    main_pred,
)
from site_html import (
    stat,
    panel,
    pct,
    num_chip,
    combo_html,
    grade_class,
    src_note,
    odds_time,
    bet_lines,
    hit_tag,
    state_tag,
)
from site_shape import (
    replay_horses,
    jockey_adj_section,
)


def netkeiba_link(rid: str, done: bool, nar: bool = False) -> str:
    """netkeiba のレースのページへのリンク(UI 仕様 4.4)。結果の前は出馬表、後は結果のページ。レースのページだけに置く。"""
    urls = NETKEIBA_NAR if nar else NETKEIBA_JRA
    url, label = (urls["result"], "netkeiba の結果") if done else (urls["shutuba"], "netkeiba の出馬表")
    return (f"<a href='{e(url.format(race_id=rid))}' target='_blank' rel='noopener noreferrer' referrerpolicy='no-referrer'>"
            f"{label} ↗</a>")


def race_nav(prev_r, next_r, day_href: str, day_label: str, prefix: str = "race_") -> str:
    """前後のレース(同じ日・同じ場で、予想のページがあるレースだけ)。端では「最初」「最後」。
    ページの先頭に単独の行で置き、真ん中の「一覧」が画面の中央に来る(左右は同じ幅、phase74)。"""
    left = f"<a href='{prefix}{prev_r['rid']}.html'>← {prev_r['r']}R</a>" if prev_r else "<span class='off'>最初</span>"
    right = f"<a href='{prefix}{next_r['rid']}.html'>{next_r['r']}R →</a>" if next_r else "<span class='off'>最後</span>"
    md = f"{day_label[5:7]}/{day_label[8:10]}" if len(day_label) >= 10 else day_label
    return f"<nav class='rnav' aria-label='前後のレース'>{left}<a href='{day_href}'>{e(md)} 一覧</a>{right}</nav>"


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


def signal_tag(p) -> str:
    """判定(モックの signal。色だけでなく文字で出す)。判定の値は記録のまま(買い・少額・見送り)。"""
    if p is None:
        return "<span class='signal skip'>判定なし</span>"
    v, g = p["verdict"] or "—", p["grade"] or ""
    cls = {"買い": "buy", "少額": "watch"}.get(v, "skip") + grade_class(v, g)
    return f"<span class='signal {cls}'>{e({'買い': '買い判定'}.get(v, v))}{e(' ' + g) if g and v != '見送り' else ''}</span>"


def a1_signal(row) -> str:
    """画面の替えの後の中央(印は予想2): 予想1 の発走前の判定が「買い」「少額」のレースだけ判定の札
    (ユーザー 11/14「予想の軸がいくつかあって構わない」)。見送り・一括の予想は出さない。
    札の文字に「予想1」は付けない(11/21 ユーザー「あえて予想1 と出す必要ない」)。"""
    from site_base import a1_buy
    return signal_tag(row["a1"][0]) if a1_buy(row) else ""


def num_box(frame, num) -> str:
    """モックの馬番の箱。背景は枠色(UI 仕様 4.3)、数字は馬番。枠は title にも書く。"""
    bg, fg = WAKU_COLORS.get(int(frame), ("#f0f0e9", "#222")) if frame else ("#f0f0e9", "#222")
    title = f" title='{int(frame)}枠'" if frame else ""
    return f"<span class='num w' style='background:{bg};color:{fg}'{title}>{e(str(num or '?'))}</span>"


def _who(hm: dict) -> str:
    kg = hm.get("weight")
    return " · ".join(x for x in (hm.get("jockey"), hm.get("sex_age"), f"{kg:.1f}kg" if kg else None) if x)


def pick_card(row, p1: dict, adj_keys: set, extra: str = "") -> str:
    """MODEL PICK(モックの左の大きなカード): ◎(3着内率が最大の馬)と ○▲△☆(UI 仕様 4.1 の1番目)。
    extra は ○▲△☆ の下に足す HTML(分析マークが該当なしのときの1行。2026-10-26)。"""
    m, res = row["meta"], row["res"]
    eyebrow = "<div class='eyebrow'>MODEL PICK · 本命・注目馬</div>"
    if not p1:
        return f"<section class='info'>{eyebrow}<p>A1 の予想なし</p>{extra}</section>"
    order = ordered_probs(p1)
    ties = tie_flags(order)
    danger = row.get("danger") or {}

    def tags(k):
        return ((" <span class='tag warn'>⚠ 危険な人気馬(参考)</span>" if k in danger else "")
                + (" <span class='tag blue'>騎手補正(参考)</span>" if k in adj_keys else ""))
    k, v = order[0]
    hm = m["horses"].get(v["name"], {})
    num, frame = num_frame(m, res, k, v["name"])
    rest ="".join(f"<div><b class='mark'>{MARKS[i]}</b>{num_chip(*num_frame(m, res, kk, x['name']))} {e(x['name'])} "
                   f"<span class='note'>3着内率 {pct(x.get('top3'))}{'(同率)' if ties[i] else ''}</span>{tags(kk)}</div>"
                   for i, (kk, x) in enumerate(order[1:len(MARKS)], start=1))
    # pk-main(◎とタイル)と pk-side(○▲△☆)に分ける。右のカードが無いときは横に並べる(.hero.solo、2026-10-26)
    return (f"<section class='info mpick'><div class='pk-main'>{eyebrow}<h2><b class='mark'>◎</b> {num_chip(num, frame)} {e(v['name'])}</h2>"
            f"<p>{e(_who(hm))}{tags(k)}</p>"
            f"<div class='stats'>"
            + stat("推定勝率", pct(v.get("win")), "モデルの推定")
            + stat("推定3着内率", pct(v.get("top3")), "3着内率が最大" + ("(同率あり)" if ties[0] else ""))
            + f"</div></div><div class='pk-side'><div class='picklist'>{rest}</div>{extra}</div></section>")


def reference_empty(row, adj) -> str | None:
    """分析マークがすべて該当なしなら、MODEL PICK のカードに入れる1行(右のカードを出さない。2026-10-26)。そうでなければ None。"""
    trial = row.get("trial")
    if (row.get("danger") or row.get("danger_reason") or row.get("danger_unknown") or row["a1"] is None
            or (adj and (adj.get("applied") or adj.get("skipped"))) or (trial and (trial.get("reason") or _shown_trial(trial)))):
        return None
    return ("<p class='ref-line'><span class='eyebrow ref'>REFERENCE ONLY · 分析マーク</span> <b>該当なし</b> "
            "<span class='note'>(危険な人気馬・騎手補正" + ("・騎手の傾向" if trial else "") + ")</span></p>")


def reference_card(row, p1: dict, adj) -> str:
    """REFERENCE ONLY(モックの右のカード)= 分析マーク(UI 仕様 4.1 の2番目・8.1): 危険な人気馬・騎手補正。
    無ければ「該当なし」、判定の条件に当たらなければ「判定できない」。"""
    m, res = row["meta"], row["res"]
    danger = row.get("danger") or {}
    if danger:
        items = "、".join(f"{horse_num(m, res, k, p1[k]['name']) or '?'}番 {e(p1[k]['name'])}(前走 {e(a)}→{e(b)})"
                         for k, (a, b) in danger.items() if k in p1)
        fin = "・確定オッズの人気" if row.get("danger_src") == "final" else ""
        dline = f"<p class='warn' title='{e(DANGER_TITLE)}'>危険な人気馬(参考・買い目/判定には使っていない{fin}): {items}</p>"
    elif row.get("danger_reason"):
        dline = f"<p>判定できない({e(row['danger_reason'])})</p>"
    else:
        n = row.get("danger_unknown") or 0
        dline = "<p><b>該当なし</b>" + (f" (1〜5番人気のうち {n}頭は前走を確認できない)" if n else "") + "</p>"
    if row["a1"] is None:
        jline = "<p>A1 の予想なし</p>"
    elif adj and adj.get("applied"):
        jline = jockey_adj_section(adj, p1)
    elif adj and adj.get("skipped"):
        jline = "<p>判定できない(人気を確認できない)</p>"
    else:
        jline = "<p><b>該当なし</b>(または計算できず)</p>"
    tline = trial_section(row.get("trial"), p1)  # 騎手の傾向(探索・参考、phase78 8.8)
    line = reference_empty(row, adj)
    if line:  # すべて該当なしなら 1 行に縮める(phase106 4)。race_page では MODEL PICK のカードの中に入れる
        return f"<section class='info'>{line}</section>"
    return (f"<section class='info'><div class='eyebrow ref'>REFERENCE ONLY · 分析マーク</div>"
            f"<h3>危険な人気馬</h3>{dline}<h3 class='mt'>騎手補正</h3>{jline}{tline}"
            "<p>参考情報。既存の買い／見送りの判定を置き換えない。</p></section>")


def trial_section(trial, probs: dict) -> str:
    if not trial:
        return ""
    try:
        import site_jockey_trial
        return site_jockey_trial.section_html(trial, probs, e)
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def _graded_special(gidx, info, row, base, hs):
    """A1 の 3着内率に重賞の候補・前走逃げ勝ち・当日の偏り・予想の位置を足した参考の並び。失敗しても重賞の傾向の欄は残す。"""
    try:
        import graded_candidates
        import graded_special as gs
        probs = json.loads(base[0]["probs_json"])
        pos = gs.front_set(replay_horses(row["meta"]))
        bias = gs.bias_deltas(load_bias_live(row["rid"]))
        signs = {c: v[0] for c, v in graded_candidates.CANDIDATES.items()}
        a1_marks = {k: MARKS[i] for i, (k, _v) in enumerate(ordered_probs(probs)) if i < len(MARKS)}
        sp = gs.special([{"key": h.key, "name": h.name, "num": h.num, "top3": probs.get(h.key, {}).get("top3"),
                          "cands": info.cands.get(h.key, []), "front_win": gs.prev_front_win(gidx, h.key, row["date"]),
                          "bias": bias.get(h.num), "pos": pos.get(h.num)} for h in hs], signs)
        for x in sp:
            x["a1_mark"] = a1_marks.get(x["key"], "")
        return {"rows": sp, "a1_top": next(iter(a1_marks), None), "has_bias": bool(bias), "has_pos": bool(pos)}
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def graded_section(info, probs: dict) -> str:
    """重賞の傾向・重賞の候補・重賞特化予想の欄(見せ方は graded_display。2026-10-24 にスマホ向けに作り直し)。"""
    if info is None:
        return ""
    try:
        import graded_display
        return graded_display.section(info, {k: v.get("name", k) for k, v in probs.items()}, e, getattr(info, "special", None))
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def graded_tags(info, key: str) -> str:
    """全頭の一覧の重賞の印は 1 つの札にまとめる(↑ と ↓ の数。中身は札の説明と「重賞の傾向」の欄の馬ごとの印)。
    1 頭に 10 個を越える札が並び、勝率・人気が画面の下に押し出されていた(2026-11-03 の点検、研究方針 15.3 A3 の 1 頭 5 つ)。"""
    if info is None or (key not in info.hits and key not in info.cands):
        return ""
    try:
        import graded_candidates
        import graded_display
        import graded_trends
        items = [(graded_trends.label(t), t.kind == "多") for t in info.hits.get(key, []) if graded_trends.site_visible(t)]
        items += [(f"★{graded_display.CAND_SHORT.get(c, c)}{'↑' if graded_candidates.CANDIDATES[c][0] == '+' else '↓'}",
                   graded_candidates.CANDIDATES[c][0] == "+") for c in info.cands.get(key, [])]  # 重賞の候補(試験、phase95)
        if not items:
            return ""
        up = sum(1 for _, good in items if good)
        down = len(items) - up
        cls = " blue" if up > down else " warn" if down > up else ""
        title = "同じ重賞の過去の回で当たった傾向: " + "・".join(lb for lb, _ in items)  # 押したときの説明(phase228 で短くした)
        return f" <span class='tag{cls}' title='{e(title)}'>重賞の傾向 ↑{up} ↓{down}</span>"
    except Exception:  # noqa: BLE001
        return ""


def _shown_trial(trial) -> dict:
    """画面に出す騎手の傾向 {馬キー: [候補]}(1 ポイント未満の候補を除く、phase276)。作れなければ空。"""
    try:
        import site_jockey_trial
        return site_jockey_trial.shown_hits(trial)
    except Exception:  # noqa: BLE001 - 参考の表示
        return {}


def trial_tags(trial, key: str) -> str:
    cs = _shown_trial(trial).get(key) if trial else None
    if not cs:
        return ""
    try:
        import site_jockey_trial
        return " " + " ".join(site_jockey_trial.tag_html(c, e) for c in cs)
    except Exception:  # noqa: BLE001
        return ""


def central_signals(row, gidx) -> dict | None:
    """印の重なり(試験、phase105)。発走前の予想なら記録も 1 行。作れなくてもサイトは作る。"""
    try:
        import graded_special as gs
        import site_signals
        if row["date"] < site_signals.START:
            return None
        bias_rec = load_bias_live(row["rid"])
        sig =site_signals.central(row, gidx, gs.front_set(replay_horses(row["meta"])), gs.bias_deltas(bias_rec))
        if sig["src"] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_signals.record("jra", row["rid"], row["date"], row.get("post_time"), row["a1"][0]["predicted_at"],
                                    sig["info"], sig["by_key"])
            except Exception as exc:  # noqa: BLE001 - 黙って捨てずに数える(2026-11-03)。流れは前と同じ(影の記録と表示はしない)
                _record_error("中央の印", row, exc)
                exc.noted = True
                raise
            try:
                import shadow_special  # H068 の合わせ方の平場の影の記録(phase107)。表示はしない
                shadow_special.record_row(row, sig, gidx, bias_rec)
            except Exception as exc:  # noqa: BLE001 - 記録だけ
                _record_error("平場の影", row, exc)
        return sig
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and not getattr(exc, "noted", False):
            _record_error("中央の印(作れなかった)", row, exc)
        return None


def _record_error(kind: str, row: dict, exc: BaseException) -> None:
    """記録の失敗を数える(record_errors。その日のレースだけ・同じレースは 1 回)。"""
    try:
        import record_errors
        record_errors.note(kind, row.get("rid"), row.get("date"), exc)
    except Exception:  # noqa: BLE001
        pass


def signal_tags(sig, key: str) -> str:
    if not sig:
        return ""
    try:
        import site_signals
        return site_signals.tag_html(sig["by_key"].get(key), e, pop=((sig.get("info") or {}).get(key) or {}).get("pop"))
    except Exception:  # noqa: BLE001
        return ""


def central_fade(row, gidx) -> dict | None:
    """消し候補(表示だけ、phase117)。1〜3 番人気で危険度 R ≥ 2。作れなくてもサイトは作る。"""
    try:
        import site_fade
        return site_fade.central(row, gidx, row.get("signals"))
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def fade_tags(fade, key: str, drop_fade: bool = False) -> str:
    """drop_fade: ‼超危険馬にまとめた馬は消し候補の札だけ外す(上がり好走・転入は残す。元の fade は書き換えない、phase293)。"""
    if not fade:
        return ""
    try:
        import site_fade
        en = fade.get(key)
        if drop_fade and en:
            en = {**en, "fade": False}
        t = site_fade.tag_html(en, e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_unwon(row) -> dict | None:
    """来にくい人気薄(phase233、表示と発走前の記録だけ)。未勝利戦の 8 番人気以下で セリ安い・初出走・坂路遅い の 1 個以上。作れなくてもサイトは作る。"""
    try:
        import site_unwon
        res = site_unwon.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_unwon.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("来にくい人気薄", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("来にくい人気薄(作れなかった)", row, exc)
        return None


def unwon_tags(res, key: str, strong: bool = False) -> str:
    """strong: 回収率だけの札で 60% 未満なので色だけ濃く(phase293。site_unwon は phase233 の固定なので呼ぶ側で包む)。"""
    if not res:
        return ""
    try:
        import site_unwon
        t = site_unwon.tag_html(res["by_key"].get(key), e)
        if t and strong:
            t = f"<span class='sd-strong'>{t}</span>"
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_handicap(row) -> dict | None:
    """ハンデを重くされた人気馬(phase238、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_handicap
        res = site_handicap.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_handicap.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("ハンデを重くされた人気馬", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("ハンデを重くされた人気馬(作れなかった)", row, exc)
        return None


def central_super_danger(row) -> dict | None:
    """‼超危険馬(phase293、表示と発走前の記録)。元の札(fade・danger・handicap_up・race_level・train_kind)の後に呼ぶ。
    start の前・切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_super_danger
        res = site_super_danger.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_super_danger.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("‼超危険馬", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("‼超危険馬(作れなかった)", row, exc)
        return None


def super_danger_fold(res, key: str) -> tuple[str, set]:
    """(★ の札の HTML, 馬の行から外す札の id)。まとめない馬・作れないときは ("", set())(元の札をそのまま出す)。"""
    if not res:
        return "", set()
    try:
        import site_super_danger
        en = res["by_key"].get(key)
        t = site_super_danger.star_html(en, e)
        return (" " + t, site_super_danger.dropped(en)) if t else ("", set())
    except Exception:  # noqa: BLE001
        return "", set()


def handicap_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_handicap
        t = site_handicap.tag_html(res["by_key"].get(key), e, res.get("note") or "")
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_hour_move(row) -> dict | None:
    """1 時間で急に売れた馬(phase246、表示だけ)。材料は hour_move.py が書いた当日の記録。作れなくてもサイトは作る。"""
    try:
        import site_hour_move
        return site_hour_move.central(row)
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def hour_move_tags(res, num) -> str:
    if not res:
        return ""
    try:
        import site_hour_move
        t = site_hour_move.tag_html(res, num, e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_slope_fast(row) -> dict | None:
    """坂路で11秒台(phase248、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_slope_fast
        res = site_slope_fast.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_slope_fast.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("坂路で11秒台", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("坂路で11秒台(作れなかった)", row, exc)
        return None


def slope_fast_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_slope_fast
        t = site_slope_fast.tag_html(res["by_key"].get(key), e, res.get("note") or "")
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_train_kind(row) -> dict | None:
    """調教が坂路だけ・ウッドだけ(phase252、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_train_kind
        res = site_train_kind.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_train_kind.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("調教が坂路だけ・ウッドだけ", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("調教が坂路だけ・ウッドだけ(作れなかった)", row, exc)
        return None


def train_kind_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_train_kind
        t = site_train_kind.tag_html(res["by_key"].get(key), e, res.get("note") or "")
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_race_level(row) -> dict | None:
    """前走の相手のその後の札 2 つ(phase255、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_race_level
        res = site_race_level.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_race_level.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("前走の相手のその後", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("前走の相手のその後(作れなかった)", row, exc)
        return None


def race_level_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_race_level
        t = site_race_level.tag_html(res["by_key"].get(key), e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_gauge(row) -> dict | None:
    """目安 2 つ(phase266、site_gauge)。画面の替えの日からの中央のレースだけ。発走前は記録も書く(結果なし)。
    作れなければ None(サイトは止めない。発走前なら record_errors に残す)。"""
    if not row.get("main_v2"):
        return None
    try:
        import site_base
        import site_gauge
        res = site_gauge.central(row)
        if res and not row.get("post_hoc"):
            try:
                site_gauge.record(row, res, switch=site_base.MAIN_SWITCH)
            except Exception as exc:  # noqa: BLE001
                _record_error("目安", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001
        if not row.get("post_hoc"):
            _record_error("目安(作れなかった)", row, exc)
        return None


def central_yosou3(row) -> dict | None:
    """予想3(人気との差のモデル、phase268、site_yosou3)。画面の替えの日からの中央で、config/yosou3.json の始める日から。
    発走前は記録も書く(結果なし)。作れなければ None(サイトは止めない。発走前なら record_errors に残す)。"""
    if not row.get("main_v2"):
        return None
    try:
        import site_yosou3
        res = site_yosou3.compute(row)
        if res and res.get("ok") and not row.get("post_hoc"):
            try:
                site_yosou3.record(row, res)
            except Exception as exc:  # noqa: BLE001
                _record_error("予想3", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001
        if not row.get("post_hoc"):
            _record_error("予想3(作れなかった)", row, exc)
        return None


TAG_MAX_DETAIL = 5  # 1 頭のレース詳細の札の上限(研究方針 15.3 A3)


def central_three_views(row) -> dict | None:
    """「3 つの見方がそろう」札(phase277、site_three_views。表示と発走前の記録だけ)。config/three_views.json の始める日から。
    発走前: 予想3 の結果(予想3 の表示の前は裏の計算)で札を計算し、記録を書く。発走の後: 計算せず、発走前の最後の記録の札。
    → {"tagged": [馬番], "res": 計算の結果 or None}。作れなければ None(サイトは止めない。発走前なら record_errors に残す)。"""
    if not row.get("main_v2"):
        return None
    try:
        import site_three_views as stv
        cfg = stv.load_config()
        if not cfg.get("enabled") or (row.get("date") or "") < str(cfg["start"]):
            return None
        if stv.after_post(row):
            return {"tagged": stv.shown_tags(row, None, cfg), "res": None}
        res = stv.compute({**row, "yosou3": stv.yosou3_for(row, cfg)}, cfg)
        if res:
            try:
                stv.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("3 つの見方がそろう", row, exc)
        return {"tagged": stv.shown_tags(row, res, cfg), "res": res}
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前なら記録も欠けるので数える
        if not row.get("post_hoc"):
            _record_error("3 つの見方がそろう(作れなかった)", row, exc)
        return None


def three_views_tags(tv, num, before: str = "") -> str:
    """馬のカードの「3 つの見方がそろう」の札(中央のレース詳細だけ)。1 頭 5 つまでの中で優先は一番後ろ
    (before = その馬の行にすでに並んだ札。5 つあれば出さない)。"""
    if not tv or num is None:
        return ""
    try:
        if int(num) not in set(tv.get("tagged") or ()):
            return ""
        if before.count("class='tag") + before.count('class="tag') >= TAG_MAX_DETAIL:
            return ""
        import site_three_views as stv
        cfg = stv.load_config()
        return f" <span class='tag blue' title='{e(stv.tag_note(cfg))}'>{e(stv.tag_word(cfg))}</span>"
    except Exception:  # noqa: BLE001
        return ""


def central_first_blinker(row) -> dict | None:
    """初ブリンカーの札(phase287、表示だけ。判定のファイルが日ごとに残る)。config/first_blinker.json の始める日から。判定は blinker_today.py が
    取得の後に 1 回書いたファイルを読むだけ(DB は読まない)。判定がまだ無い(朝の取得の前)・取れなかった・履歴の穴の日は
    record_errors に数えない(毎朝の取得の前に全レースが数えられるため)。それは blinker_today.py status と status.json で見る。
    数えるのは例外だけ。作れなくてもサイトは作る。"""
    try:
        import site_blinker
        return site_blinker.central(row)
    except Exception as exc:  # noqa: BLE001 - 参考の表示
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("初ブリンカー(作れなかった)", row, exc)
        return None


def first_blinker_tags(res, num, before: str = "") -> str:
    """馬の行の「初ブリンカー」(中央のレース詳細)。既存の札を全部並べた後ろに、空きがあるときだけ足す
    (1 頭 5 つまで。5 つあれば出さない。登録の札を押し出さない、レビュー v1-2)。"""
    if not res or not res.get("by_num"):
        return ""
    try:
        if before.count("class='tag") + before.count('class="tag') >= TAG_MAX_DETAIL:
            return ""
        import site_blinker
        t = site_blinker.tag_html(res, num, e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_jockey_track(row, meta_dir) -> dict | None:
    """騎手の札「人気以上に来る/人気ほど来ない騎手(この場)」(phase281、表示だけ・記録なし)。config の始める日から。作れなくてもサイトは作る。"""
    try:
        import site_central_jockey
        return site_central_jockey.central(row, meta_dir)
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def jockey_track_tags(res, key: str, before: str = "") -> str:
    """馬の行の騎手の札(中央のレース詳細だけ)。1 頭 5 つまでの中で一番後ろ(before = すでに並んだ札。5 つあれば出さない)。"""
    if not res:
        return ""
    try:
        sign = res["by_key"].get(key)
        if sign is None or before.count("class='tag") + before.count('class="tag') >= TAG_MAX_DETAIL:
            return ""
        import site_central_jockey
        t = site_central_jockey.tag_html(sign, e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_wet_sire(row) -> dict | None:
    """「道悪ダートの父」(phase323d、表示だけ・札にしない)。config/wet_dirt_sire.json の始める日から、中央のダートで当日の馬場が
    重・不良のときだけ。作れなくてもサイトは作る。"""
    try:
        import site_wet_sire
        return site_wet_sire.central(row)
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def wet_sire_ext(res, key: str) -> str:
    """馬の行の 2 段目の後ろに足す 1 項目(出さないときは "")。"""
    if not res:
        return ""
    try:
        import site_wet_sire
        return site_wet_sire.ext_html(res, key, e)
    except Exception:  # noqa: BLE001
        return ""


def yosou3_panes(row) -> tuple[str, str, str] | None:
    """予想3 のタブ(phase268): (タブの言葉, 上の欄, 全頭の一覧)。row["yosou3"] が無ければ None(タブを出さない)。"""
    res = row.get("yosou3")
    if not res:
        return None
    try:
        import site_yosou3
        from site_base import HL_SORT, finish_of
        from site_html import fin_badge, hl_row
        cfg = site_yosou3.load_config()
        m, rs = row["meta"], row["res"]
        frames = {hm["num"]: hm.get("frame") for hm in (m.get("horses") or {}).values() if hm.get("num")}

        def chip(n):
            return num_chip(n, frames.get(n) or ((rs.get("by_num") or {}).get(n) or {}).get("frame"))

        top = site_yosou3.summary_html(res, e, chip, cfg)
        if not res.get("ok"):
            return cfg["tab"], top, ""
        items = []
        for i, (n, v) in enumerate(site_yosou3.ordered(res)):
            num, frame = num_frame(m, rs, v["hid"], v["name"])
            fin = finish_of(rs, v["hid"], v["name"]) if rs.get("done") else None
            ext = [f"人気から {pct(v['p_mkt'])}", e(f"{v['pop']}番人気({v['odds']:.1f})")]
            if not v["label"]:
                ext.append(e(site_yosou3.label_word(0, cfg)))
            items.append(hl_row(MARKS[i] if i < 3 else "", num or n, frame, f"<b>{e(v['name'] or '')}</b>",
                                (m.get("horses") or {}).get(v["name"], {}).get("jockey") or "", pct(v["p"]), "3着内の見込み", ext,
                                "top" if i == 0 else "", fin=fin_badge(fin["finish"]) if fin else "",
                                tags=site_yosou3.label_tag(v["label"], e, cfg)))
        body = f"<div class='body' style='padding:4px 13px'>{''.join(items)}</div>"
        return cfg["tab"], top, panel(e(cfg["list_title"]), e(cfg["list_sub"]), HL_SORT, body, " style='margin-top:14px'")
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def gauge_html(kind: str, row) -> str:
    """目安の表示(phase266)。kind = race(このレースの目安)・pop(人気順と外す候補)。作れなければ空。"""
    g = row.get("gauge")
    if not g:
        return ""
    try:
        import site_gauge
        if kind == "race":
            return site_gauge.race_panel(g, e)
        m, res = row["meta"], row["res"]
        by_num = {}
        for name, hm in (m.get("horses") or {}).items():
            if hm.get("num"):
                by_num[hm["num"]] = hm.get("frame")
        return site_gauge.pop_list_panel(g, e, lambda n: num_chip(n, by_num.get(n) or ((res.get("by_num") or {}).get(n) or {}).get("frame")))
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def gauge_card_tags(row) -> list[str]:
    """一覧のカードの目安の札(言葉だけ、phase266)。"""
    g = row.get("gauge")
    if not g:
        return []
    try:
        import site_gauge
        return site_gauge.card_tags(g, e)
    except Exception:  # noqa: BLE001 - 参考の表示
        return []


def gauge_buy_tag(row) -> str:
    """一覧のカード・直前の画面の「目安の買い」の札(phase279、表示だけ)。出さないレース・作れないときは空。"""
    if not row.get("main_v2"):
        return ""
    try:
        import site_gauge_buy
        return site_gauge_buy.card_tag(site_gauge_buy.shown(row), e)
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def gauge_buy_html(row) -> str:
    """レース詳細の「目安の買い」の 1 行(phase279)。"""
    if not row.get("main_v2"):
        return ""
    try:
        import site_gauge_buy
        m, res = row["meta"], row["res"]
        by_num = {hm["num"]: (name, hm.get("frame")) for name, hm in (m.get("horses") or {}).items() if hm.get("num")}
        return site_gauge_buy.panel(
            site_gauge_buy.shown(row), e,
            lambda n: num_chip(n, (by_num.get(n) or (None, None))[1] or ((res.get("by_num") or {}).get(n) or {}).get("frame")),
            lambda n: (by_num.get(n) or (None, None))[0])
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def hour_move_missing(res) -> str:
    """1 時間前と 10 分前の値を取れなかったレースの「1時間の動き: 確認できない」の 1 行(phase246 reviewer 3)。"""
    if not res:
        return ""
    try:
        import site_hour_move
        return site_hour_move.missing_html(res, e)
    except Exception:  # noqa: BLE001
        return ""


def jump_tags(jump, key: str) -> str:
    """障害帰り・芝(試験、phase101)。表示だけ。"""
    if not jump or key not in jump:
        return ""
    try:
        import site_jump_return
        return site_jump_return.tag_html(e)
    except Exception:  # noqa: BLE001
        return ""


def main_bets_panel(p, p1: dict, m: dict, res: dict) -> str:
    """本線の買い目(買い目A)。券種・組み合わせ・点数・購入想定額(1点100円、UI 仕様 4.2)。見送りは金額を付けない。"""
    if p is None:
        return ""
    bets = bet_lines(p, p1, m, res)
    if not bets:
        return panel("本線の買い目(買い目A)", "なし")
    skip = p["verdict"] not in ("買い", "少額")
    trs = "".join(f"<tr><td>{e(b['type'])}</td><td class='l'>{b['html']}</td><td>推定 {pct(b['p'])}</td><td>{hit_tag(b) or '—'}</td></tr>"
                  for b in bets)
    table = ("<div class='tablewrap'><table><tr><th>券種</th><th class='l'>組み合わせ</th><th>推定的中率</th><th>結果</th></tr>"
             f"{trs}</table></div>")
    if skip:
        return ("<div class='dim'>" + panel("本線の買い目(買い目A)", "判定が見送りのため、買い目は参考",
                                            "<span class=\"tag skip\">見送りのため参考(買い目の対象外)</span>", table) + "</div>")
    by_type: dict[str, int] = {}
    for b in bets:
        by_type[b["type"]] = by_type.get(b["type"], 0) + 1
    count = "・".join(f"{e(t)} {n}点" for t, n in by_type.items())
    return panel("本線の買い目(買い目A)", f"{count} / 計 {len(bets)}点・購入想定額 {len(bets) * 100:,}円(1点100円)", signal_tag(p), table)


def history_info(row) -> str:
    """予想の履歴: 最初と最終の予想(UI 仕様 6.1・6.2、phase62 1章)。記録の値をそのまま出す(作り直さない)。"""
    first, final = row.get("first"), row.get("final")
    if final is None:
        return ("<section class='info'><h3>予想の履歴</h3><p>発走前の予想の記録なし"
                + ("(一括の予想だけ。レース後に作成)" if row.get("batch_a1") is not None else "") + "</p></section>")

    def marks(p):
        order = ordered_probs(json.loads(p["probs_json"]))[:3]
        return " ".join(f"{MARKS[i]}{v['name']}" for i, (_, v) in enumerate(order))

    def label(p):
        kind = "自動" if p["pre_race_flag"] == AUTO_FLAG else "発走前"
        return f"{hm_label(p['predicted_at'])}({kind})"
    if first["prediction_id"] == final["prediction_id"]:
        body = f"<div>{e(label(final))}: {e(marks(final))}</div><p>発走前の予想の記録は1件(最初と最終が同じ)</p>"
    else:
        changed = marks(first) != marks(final)
        body = (f"<div>最初 {e(label(first))}: {e(marks(first))}</div><div>最終 {e(label(final))}: {e(marks(final))}</div>"
                f"<p>{'◎○▲が変わった' if changed else '◎○▲は同じ'}</p>")
    warn = "<p class='warn'>最終の予想は発走時刻より後に作った(発走前の予想ではない)</p>" if row.get("post_hoc") else ""
    title = "予想の履歴(予想1)" if row.get("main_v2") else "予想の履歴"  # phase266: 履歴は予想1 の記録
    return f"<section class='info'><h3>{title}</h3>{body}{warn}</section>"


def info_note(row, odds: dict) -> str:
    """補足(UI 仕様 4.1 の7番目・9章): 予想・オッズ・発走の時刻と、確認できない情報。phase266: 替えの後は画面の印の予想(予想2)。"""
    a1, m = (main_pred(row) if row.get("main_v2") else row["a1"]), row["meta"]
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
    if m.get("conditions"):
        items.append(f"レースの条件: {e(m['conditions'])}")
    if not m["horses"] or not any(h.get("frame") for h in m["horses"].values()):
        missing.append("枠番")
    if not row["res"]["done"]:
        missing.append("結果(" + ("結果待ち" if row["state"]["key"] == "結果待ち" else "未取得") + ")")
    if missing:
        items.append("確認できない情報: " + "、".join(missing))
    return "<section class='info'><h3>補足</h3>" + "".join(f"<p>{x}</p>" for x in items) + "</section>"


def mark_bets_section(row) -> str:
    """印の買い目(仕様 5.4 の集計用の固定ルール)の答え合わせ。推奨ではないので、結果の後の振り返りにだけ出す(phase62 中7)。
    使う予想は成績の「表示した予想」と同じ(発走前の予想が無ければ一括の予想)。"""
    import site_stats

    stats = row.get("stats") or {}
    src = "shown" if "shown" in stats else "batch" if "batch" in stats else None
    if src is None:
        return ""
    cards = []  # 券種ごとのカード(2026-10-18。表だと組が途中で折り返して崩れたため)。組は 1 点ずつ枠で囲み、途中で改行しない
    for bt in site_stats.TYPES:
        x = stats[src]["types"][bt]
        if x["status"] != site_stats.OK:
            cards.append(f"<div class='betcard'><div class='bc-h'><b>{e(bt)}</b><span class='note'>集計から外す({e(x['status'])})</span></div></div>")
            continue
        sep = "→" if bt == "3連単" else "-"
        chips = []
        for b in x["bets"]:
            combo = e(sep.join(map(str, b["nums"])))
            if b["payout"]:
                chips.append(f"<span class='bk hit' title='的中 {b['payout']:,}円'>{combo} ✓</span>")
            else:
                chips.append(f"<span class='bk'>{combo}</span>")
        chips = "".join(chips)
        res_tag = "<span class='tag hit'>的中</span>" if x["hit"] else "<span class='tag miss'>外れ</span>"
        cards.append(f"<div class='betcard'><div class='bc-h'><b>{e(bt)}</b><span class='note'>{x['points']}点・{x['stake']:,}円</span>"
                     f"<span>払戻 {x['payout']:,}円</span>{res_tag}</div><div>{chips}</div></div>")
    lines = ["".join(cards)]
    head = "予想1 の印の買い目の答え合わせ" if row.get("main_v2") else "印の買い目の答え合わせ"  # phase266: 成績の集計は予想1 のまま
    return (f"<details><summary>{head}(成績の集計用の固定ルール・推奨ではない)</summary>"
            f"<p>{e(STATS_SOURCES[src])}の印 ◎○▲△☆ から作った買い目(1点100円)。成績のページの回収率はこれを足したもの</p>"
            f"{''.join(lines)}</details>")


def review_info(row) -> str:
    """結果・レース後レビュー(モックの右下のカード)。着順・払戻は確定後に出す。予想と確定結果を分ける。"""
    res = row["res"]
    if not res["done"]:
        return (f"<section class='info'><h3>結果・レース後レビュー</h3><p>{state_tag(row['state'])}</p>"
                "<p>着順・払戻は確定後に表示する。</p></section>")
    order_bt = {"単勝": 0, "複勝": 1, "ワイド": 2}
    pays = []
    for b, c, y in sorted((x for x in res["pays"] if x[0] in order_bt), key=lambda x: (order_bt[x[0]], x[1])):
        nums = [int(n) for n in c.split("-") if n.isdigit()]
        # 枠は同じ entries の行(phase63)。馬名は1頭の券種だけ(phase74)
        chips = combo_html([(n, res["by_num"].get(n, {}).get("frame"), res["by_num"].get(n, {}).get("name", "?")) for n in nums])
        pays.append(f"<tr><td>{e(b)}</td><td class='l'>{chips}</td><td>{y:,}円</td></tr>")
    fav = res["fav"]
    return ("<section class='info'><h3>結果・レース後レビュー</h3>"
            f"<p>結果状態: {state_tag(row['state'])}</p>"
            f"<div class='tablewrap'><table style='min-width:0'><tr><th>券種</th><th class='l'>馬番</th><th>払戻</th></tr>"
            f"{''.join(pays)}</table></div>"
            + (f"<p>1番人気(確定): {fav['num']}番 {e(fav['name'])} {str(fav['finish']) + '着' if fav['finish'] else '着順なし'}</p>" if fav else "")
            + mark_bets_section(row) + "</section>")


MODEL_LABELS = (("a1", "予想1", "A1・本命"), ("v2", "予想2", "v2・比較用"))

# レース詳細の予想1・予想2 の切り替え(2026-10-31)。スクリプトが無ければ両方が縦に出る
MODEL_JS = """<script>
(function(){var bs=document.querySelectorAll('.filter[data-model-tab]');if(!bs.length)return;
function show(a){bs.forEach(function(b){b.classList.toggle('active',b.dataset.modelTab===a)});
document.querySelectorAll('[data-model]').forEach(function(x){x.hidden=x.dataset.model!==a})}
bs.forEach(function(b){b.addEventListener('click',function(){show(b.dataset.modelTab)})});show('a1')})();
</script>"""


def model_compare_line(row) -> str:
    """予想1(A1)と予想2(v2)の ◎○▲ と判定を 1 行ずつ並べる(表示だけ)。どちらかが無ければ出さない。"""
    m, res = row["meta"], row["res"]
    if not (row["a1"] and row["v2"]):
        return ""
    lines = []
    new = bool(row.get("main_v2"))  # phase266: 替えの後は予想2 が先・判定の札を出さない
    labels = (("v2", "予想2", "画面の印"), ("a1", "予想1", "前の本命")) if new else MODEL_LABELS
    for key, no, label in labels:
        p = row[key][0]
        top = ordered_probs(json.loads(p["probs_json"]))[:3]
        marks = "".join(f"<span><b class='mark'>{MARKS[i]}</b>{num_chip(*num_frame(m, res, k, v['name']))} {e(v['name'])}</span>"
                        for i, (k, v) in enumerate(top))
        lines.append(f"<div class='cmp-row'><b>{no}</b><span class='note'>{label}</span>{'' if new and key != 'a1' else signal_tag(p)}"
                     f"<span class='cmp-marks'>{marks}</span></div>")
    return f"<section class='info cmpline' style='margin-top:14px'>{''.join(lines)}</section>"


def _card_horses(row) -> list[dict]:
    """自分の馬券・読みのカードの出走馬 [{num, frame, name, scratched}](馬番の順)。"""
    m, res = row["meta"], row["res"]
    horses = []
    for name, hm in m["horses"].items():
        v = res["by_name"].get(name)
        num, frame = (v["num"], v.get("frame")) if v and v.get("num") else (hm.get("num"), hm.get("frame"))
        horses.append({"num": num, "frame": frame, "name": name, "scratched": bool(v and v.get("scratched"))})
    horses.sort(key=lambda h: h["num"] or 99)
    return horses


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


def central_bias_strong(rows_all: list, path: Path = EXTRA_DB) -> None:
    """row["bias_strong"]: 一覧のカードに出す当日の内外の偏りの札の材料(phase263、表示だけ)。
    発走時刻より前に計算した最後の記録(レース詳細の load_bias_live と同じ選び方)が「強」のレースだけ
    {"side": "内" / "外", "n": 前のレースの数}、ほかは None。表は 1 回だけ読む(レースごとに DB を開かない)。
    前向きの判定の期間より前(BIAS_FROM)のレース・対象外・確定がまだ無い・DB や表が無いときは None。"""
    for row in rows_all:
        row["bias_strong"] = None
    if not path.exists():
        return
    try:
        c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
        try:
            recs = c.execute("SELECT race_id, b_day, n_prior, strong, favored, excluded FROM track_bias_live "
                             "WHERE post_time IS NULL OR computed_at < post_time ORDER BY computed_at").fetchall()
        finally:
            c.close()
    except sqlite3.Error:
        return  # 表がまだ無い・読めない(参考の表示。サイトは作る)
    last = {rec[0]: rec for rec in recs}  # 同じレースは後の計算が残る
    for row in rows_all:
        rec = last.get(row["rid"])
        if rec is None or row["date"] == "日付不明" or row["date"] < BIAS_FROM:
            continue
        _rid, b, n, strong, fav, exc = rec
        if not exc and b is not None and strong and fav in ("内", "外"):
            row["bias_strong"] = {"side": fav, "n": n}
