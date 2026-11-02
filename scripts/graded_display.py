"""重賞の傾向・重賞の候補・重賞特化予想のサイトの表示(2026-10-24、ユーザー「あまりにも見づらい」を受けて作り直し)。

表示だけのファイル。集計・候補・特化予想の計算(graded_trends・graded_candidates・graded_special)は phase95・96 の固定の
ハッシュに入っているので変えず、ここで見せ方だけを変える。スマホで読みやすいように:
- 一番上に重賞特化予想(試験)の印の短い表、その下に馬ごとの印の 1 行、件数の根拠は折りたたみ。
"""
from __future__ import annotations

import re

import graded_candidates as gc
import graded_trends as gt

# 重賞の候補の短い名前(★ = 試験の候補)
CAND_SHORT = {"GJ+": "好騎手", "GT-": "不振厩舎", "Gcar-": "キャリア", "Gcar+": "キャリア", "Gage-": "年齢", "Gbw-": "馬体重",
              "Gaff-": "東西", "Gmar-": "前走着差", "Gfin-": "前走着順", "Gss-": "父の父", "Gds-": "母父", "Gsire+": "父",
              "Gint+": "間隔", "Gsex+": "性", "Gup2": "好材料2つ以上"}
CSS = ("<style>.gd-row{display:flex;flex-wrap:wrap;gap:4px;align-items:center;padding:5px 0;border-top:1px solid #ffffff10}"
       ".gd-row b{margin-right:4px}.gd-sr{display:flex;gap:8px;align-items:flex-start;padding:5px 0;border-top:1px solid #ffffff10;font-size:13px}"
       ".gd-sr .mk{font-weight:900;width:1.3em;flex:none}.gd-sr .nm{flex:1;min-width:0;overflow-wrap:anywhere}"
       ".gd-sr .v{flex:none;text-align:right;font-weight:800}.gd-why{font-size:11px;color:var(--muted);font-weight:400}"
       ".gd-ev div{font-size:12px;padding:2px 0}</style>")


def cand_tag(cid: str, esc) -> str:
    sign = gc.CANDIDATES[cid][0]
    return (f"<span class='tag {'blue' if sign == '+' else 'warn'}' title='{esc(plain(gc.CAND_NOTE))}'>"
            f"★{esc(CAND_SHORT.get(cid, cid))}{'↑' if sign == '+' else '↓'}</span>")


def trend_tag(t, esc) -> str:
    return (f"<span class='tag {'blue' if t.kind == '多' else 'warn'}' title='{esc(evidence(t))}'>"
            f"{esc(gt.label(t))}</span>")


def evidence(t) -> str:
    return f"3着内 {t.k}/{t.K}頭(出走 {t.n}/{t.N}頭なら見込み {t.expected:.1f}頭)"


def _special_html(sp: dict | None, esc) -> str:
    if not sp or not sp.get("rows"):
        return ""
    rows = sp["rows"][:5]
    trs = "".join(
        f"<div class='gd-sr'><span class='mk'>{esc(x['mark'])}</span><div class='nm'>{esc(str(x.get('num') or ''))} {esc(x['name'])}"
        + (f" <span class='gd-why'>(A1 {esc(x['a1_mark'] or '印なし')})</span>" if x.get("a1_mark") != x["mark"] else "")
        + (f"<div class='gd-why'>{esc('・'.join(_short_why(w) for w in x['why']))}</div>" if x["why"] else "")
        + f"</div><span class='v'>{x['sp'] * 100:.0f}%<div class='gd-why'>{x['adj'] * 100:+.1f}pt</div></span></div>" for x in rows)
    miss = [s for s, ok in (("当日の偏り", sp.get("has_bias")), ("隊列", sp.get("has_pos"))) if not ok]
    head = "◎ は A1 と同じ" if rows[0]["key"] == sp.get("a1_top") else "◎ が A1 と違う"
    return (f"<h4 style='margin:6px 0 2px'>重賞特化予想(試験)<span class='note'> {esc(head)}</span></h4>"
            f"<div class='gd-sp'>{trs}</div>"
            + (f"<p class='note'>{esc('・'.join(miss))}の記録が無いので、その材料は使っていない</p>" if miss else ""))


def _short_why(w: str) -> str:
    for cid, lab in gc.LABELS.items():
        if w.startswith(lab):
            return "★" + CAND_SHORT.get(cid, cid) + w[len(lab):]
    return w.replace("当日の偏りで", "偏り").replace("(前で強め)", "(前)").replace("予想で前−", "前−").replace("前走逃げ勝ち−", "前走逃げ勝ち−")


def section(info, names: dict, esc, special: dict | None = None) -> str:
    """重賞のレース詳細の欄。names は horse_id -> 馬名。"""
    if info is None:
        return ""
    n_runs = len(info.runs)
    title = f"重賞の傾向(参考・{esc(info.grade)}・同じ条件の過去 {n_runs} 回)"
    parts = [CSS, f"<section class='info' style='margin-top:14px'><h3>{title}</h3>"]
    parts.append(_special_html(special, esc))
    if not info.runs:
        parts.append("<p>今年と同じ条件の過去の回がない</p>")
    else:
        recent = info.runs[-gt.RECENT:]
        fav3 = sum(1 for r in recent if r[3] and r[3] <= 3)
        low = max((r[4] or 0) for r in recent)
        parts.append(f"<p class='note'>直近 {len(recent)} 回: 1番人気の3着内 {fav3}回・3着内の最も低い人気 {low}番人気</p>")
        # 馬ごとの 1 行(傾向の印 + 重賞の候補の印)
        keys = list(dict.fromkeys([h for h, ts in info.hits.items() if any(gt.site_visible(t) for t in ts)] + list(info.cands)))
        if keys:
            rows = []
            for h in keys:
                tags = [trend_tag(t, esc) for t in info.hits.get(h, []) if gt.site_visible(t)]
                tags += [cand_tag(c, esc) for c in info.cands.get(h, [])]
                rows.append(f"<div class='gd-row'><b>{esc(names.get(h, h))}</b>{''.join(tags)}</div>")
            parts.append("<h4 style='margin:10px 0 2px'>馬ごとの印</h4>" + "".join(rows))
        else:
            parts.append("<p>今回の出走馬に当たる偏りはない</p>")
        # 根拠(件数)は折りたたみ
        ev = []
        for label, trends in (("全期間", info.trends), (f"直近 {gt.RECENT} 回", info.recent)):
            if not trends:
                continue
            shown = [t for t in trends if gt.site_visible(t)
                     and (t.factor not in gt.NAME_FACTORS or any(any((x.factor, x.cat) == (t.factor, t.cat) for x in ts) for ts in info.hits.values()))]
            if shown:
                ev.append(f"<p style='margin:6px 0 0'><b>{esc(label)}</b></p>"
                          + "".join(f"<div>{trend_tag(t, esc)} {esc(evidence(t))}</div>" for t in shown))
        if ev:
            parts.append(f"<details><summary>根拠の件数を見る</summary><div class='gd-ev'>{''.join(ev)}</div></details>")
    fade = getattr(info, "fade", None)
    if fade and fade.get("rules"):
        try:
            import graded_fade
            parts.append(graded_fade.html(fade, esc))
        except Exception:  # noqa: BLE001 - 参考の表示
            pass
    parts.append("<details><summary>この欄について</summary>"
                 f"<p class='note ex'>{esc(plain(gt.NOTE))}</p><p class='note ex'>★ = {esc(plain(gc.CAND_NOTE))}</p>"
                 + (f"<p class='note ex'>{esc(plain(_fade_note()))}</p>" if fade and fade.get("rules") else "")
                 + (f"<p class='note ex'>{esc(plain(_special_note()))}</p>" if special else "") + "</details>")
    parts.append("</section>")
    return "".join(parts)


_NUM = r"phase\d+(?: \d+(?:\.\d+)?)?"


def plain(s: str) -> str:
    """画面に出す説明から phase の番号を外す(サイトに内部の用語を出さない、2026-11-03 の点検)。
    説明の元の文字は固定のファイル(graded_trends・graded_candidates・graded_special)にあり変えられないので、出すときに外す。"""
    s = re.sub(r"phase\d+ の探索", "探索", s)
    s = re.sub(rf"[、・]{_NUM}", "", s)  # (試験・phase95) → (試験)、(2006〜2019、phase82 5.2) → (2006〜2019)
    s = re.sub(rf"\({_NUM}[、・]", "(", s)  # (phase173、表示だけ) → (表示だけ)
    s = re.sub(rf"\({_NUM}\)", "", s)
    return re.sub(_NUM, "", s)


def _special_note() -> str:
    import graded_special as gs
    return gs.NOTE


def _fade_note() -> str:
    import graded_fade
    return graded_fade.NOTE
