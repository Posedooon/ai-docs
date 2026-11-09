"""展開の図・隊列・ペース・ハナ・坂・動き(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import html
import json

from site_base import (
    ROOT,
    WAKU_COLORS,
    _DATA,
    e,
)
from site_html import (
    pct,
    num_chip,
)


PACE_ACC_FILE = ROOT / "config" / "pace_accuracy.json"  # 隊列の予想の精度の実測(phase6・7。読むだけ)
POS_GROUPS = ("前", "中", "後")
SIDE_LABEL = {"有利": "有利な側(内外)", "不利": "不利な側(内外)"}  # phase39 の記録の「側」(馬番の位置の区分。判定ではない)


def _pace_acc(path: Path = PACE_ACC_FILE) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def replay_horses(m: dict) -> list[dict]:
    """展開予想のページ(predict_*.html)の DATA の馬(脚質・予想の3角/4角の順位・位置データの有無)。無ければ空。"""
    mm = _DATA.search(m.get("replay_html") or "")
    if not mm:
        return []
    try:
        return [h for h in json.loads(mm.group(1)).get("horses", []) if isinstance(h, dict)]
    except (ValueError, TypeError):
        return []


def replay_race(m: dict) -> dict:
    """展開予想のページの DATA の race(出馬表の馬場・天候など)。無ければ空。"""
    mm = _DATA.search(m.get("replay_html") or "")
    try:
        r = json.loads(mm.group(1)).get("race") if mm else None
    except (ValueError, TypeError):
        return {}
    return r if isinstance(r, dict) else {}


def pos_group(rank: int, n: int) -> str:
    """予想の3角の順位を頭数で3等分した前・中・後(表示の区分だけ。予想の値は変えない)。"""
    k = max(1, round(n / 3))
    return POS_GROUPS[0] if rank <= k else POS_GROUPS[2] if rank > n - k else POS_GROUPS[1]


# 帯の色はサイトの暗い配色に合わせる(2026-10-26)。有利ほど色が濃く明るい、不利ほど暗い。芝は緑、ダートは茶のまま
LANE_FILL = {"有利": ("#3f7f2c", "#4f9a36"), "中": ("#2c5223", "#2c5223"), "不利": ("#1c3018", "#192a15")}  # 芝 (普段, 強)
LANE_FILL_DIRT = {"有利": ("#86592e", "#9c6834"), "中": ("#5c4126", "#5c4126"), "不利": ("#3a2a1b", "#332417")}  # ダート
LANE_PLAIN = {"芝": "#25401f", "ダート": "#4a3622"}  # 記録が無い帯
LANE_INK = {"芝": "#dfeccf", "ダート": "#f0e0cc"}
LANE_RAIL, LANE_RAIL_INK = "#1b2a35", "#92a1ad"  # 内ラチ・外の帯と文字
LANE_ORDER = (("内", -0.5, -1 / 6), ("中", -1 / 6, 1 / 6), ("外", 1 / 6, 0.5))


def course_direction(text: str | None) -> str | None:
    """コースの表示(例「芝1600m(右 外)」)から回り。左・右・直のどれか、無ければ None。"""
    for k in ("左", "右", "直"):
        if text and f"({k}" in text:
            return k
    return None


def lane_c(numbers: list[int]) -> dict[int, float]:
    """馬番の順の位置 c(−0.5 = 最内 〜 +0.5 = 大外)。phase39 track_bias_live.sides と同じ作り(記録が無いときに使う)。"""
    ns = sorted(numbers)
    k = len(ns)
    return {n: ((i / (k - 1)) - 0.5 if k > 1 else 0.0) for i, n in enumerate(ns)}


UP_MARK = {"3": "›››", "2": "››", "1": "›"}  # 上がりやすい馬の矢印(phase256 6 章、案 A)


def bias_diagram(nums: list[int], frames: dict, rank: dict, n: int, bias_horses: list[dict], favored: str | None,
                 strong: bool, lane_only: bool = False, surface: str | None = None, footer: str = "",
                 arrows: dict | None = None, header: str = "") -> str:
    """展開とバイアスの図(2026-10-22、ユーザーの依頼。netkeiba の展開図のように見て分かる形)。
    横 = 予想の3角の位置、縦 = 馬番の順で分けた内・中・外(実際の進路ではない)。帯の色 = 当日の偏りの有利・中・不利。
    内ラチは上。先頭はいつも右(2026-11-01 ユーザーの指示で、回りによる左右の入れ替えと「先頭が右」などの表記をやめた)。
    帯は芝が緑、ダートが茶(不明は緑)。lane_only = True(隊列の予想が無いとき)は、帯の中に馬番の順で横に並べるだけ。
    arrows = {馬番: "3"/"2"/"1"/...} は馬番の右の ›››・››・›(phase256、上がりやすい馬)。header は図の上の行。
    値は既存の記録を並べるだけで、新しい判定はしない。"""
    if not nums:
        return ""
    up = {int(k): UP_MARK[v] for k, v in (arrows or {}).items() if v in UP_MARK}
    dirt = surface == "ダート"
    fills = LANE_FILL_DIRT if dirt else LANE_FILL
    plain, ink = LANE_PLAIN["ダート" if dirt else "芝"], LANE_INK["ダート" if dirt else "芝"]
    W, H, L, R, T = 360, 210, 46, 14, 22
    band_h = (H - T - 18) / 3
    cmap = {h["number"]: h for h in bias_horses}
    c_of = {x: cmap[x]["c"] for x in nums if x in cmap} or {}
    if len(c_of) < len(nums):
        c_of = lane_c(nums)
    lane_side = {}
    for name, lo, hi in LANE_ORDER:
        sides = [cmap[x]["side"] for x in nums if x in cmap and lo - 1e-9 <= c_of[x] <= hi + 1e-9]
        lane_side[name] = max(set(sides), key=sides.count) if sides else None
    # 幅は 640px まで(PC 幅で図が画面を占めないように、2026-10-26)
    out = [f"<svg viewBox='0 0 {W} {H}' role='img' aria-label='展開とバイアスの図' style='width:100%;max-width:640px;height:auto;display:block;"
           f"margin:0 auto;border-radius:8px;background:{LANE_RAIL}'>"]
    out.append(f"<rect x='0' y='0' width='{W}' height='{T}' fill='{LANE_RAIL}'/>"
               f"<line x1='0' y1='{T}' x2='{W}' y2='{T}' stroke='#ffffffaa' stroke-width='3' stroke-dasharray='2 6'/>"
               + (f"<text x='{W - R}' y='{T - 7}' font-size='10' text-anchor='end' fill='{LANE_RAIL_INK}'>横の位置に意味はない</text>"
                  if lane_only else "")
               + f"<text x='6' y='{T - 7}' font-size='10' fill='{LANE_RAIL_INK}'>内ラチ</text>")
    for i, (name, _lo, _hi) in enumerate(LANE_ORDER):
        y0 = T + i * band_h
        side = lane_side.get(name)
        fill = fills.get(side or "中", fills["中"])[1 if (strong and side == "有利") else 0] if side else plain
        label = {"有利": "有利", "不利": "不利", "中": "普通"}.get(side or "", "")  # 記録が無い帯は名前だけ(「—」は出さない)
        ny = y0 + band_h / 2 + (-3 if label else 4)
        out.append(f"<rect x='0' y='{y0:.1f}' width='{W}' height='{band_h:.1f}' fill='{fill}'/>"
                   f"<line x1='0' y1='{y0:.1f}' x2='{W}' y2='{y0:.1f}' stroke='#ffffff22'/>"
                   f"<text x='8' y='{ny:.1f}' font-size='11' font-weight='700' fill='{ink}'>{name}</text>"
                   + (f"<text x='8' y='{y0 + band_h / 2 + 11:.1f}' font-size='10' fill='{ink}'>{label}</text>" if label else ""))
    out.append(f"<rect x='0' y='{T + 3 * band_h:.1f}' width='{W}' height='{H - T - 3 * band_h:.1f}' fill='{LANE_RAIL}'/>"
               f"<text x='6' y='{H - 5}' font-size='10' fill='{LANE_RAIL_INK}'>外</text>")
    x0, x1 = L + 14, W - R - (26 if up else 10)  # 矢印が右にはみ出さないよう、矢印のある図は先頭の位置を少し左に
    lane_x = {}
    if lane_only:
        for _name, lo, hi in LANE_ORDER:
            ln = sorted(x for x in nums if lo - 1e-9 <= c_of[x] <= hi + 1e-9 and x not in lane_x)
            for i, x in enumerate(ln):
                lane_x[x] = x0 + (i + 0.5) / max(len(ln), 1) * (x1 - x0)
    xy = {}
    for x in nums:
        cy = T + (c_of[x] + 0.5) * 3 * band_h
        xy[x] = (lane_x[x] if lane_only else (x1 - (rank[x] - 1) / max(n - 1, 1) * (x1 - x0)) if x in rank else L - 2,
                 min(max(cy, T + 10), T + 3 * band_h - 10))
    # 隣の馬番(出走馬の順)で 2 頭とも予想で前の組を線でつなぐ(phase92・93: 隣の組は一緒に 3着内に来やすい。表示だけ)
    if not lane_only:
        srt = sorted(nums)
        for a, b in zip(srt, srt[1:]):
            if a in rank and b in rank and pos_group(rank[a], n) == pos_group(rank[b], n) == POS_GROUPS[0]:
                out.append(f"<line x1='{xy[a][0]:.1f}' y1='{xy[a][1]:.1f}' x2='{xy[b][0]:.1f}' y2='{xy[b][1]:.1f}' "
                           "stroke='#ffffff' stroke-width='3' stroke-linecap='round' opacity='0.9'/>")
    for x in nums:
        cx, cy = xy[x]
        bg, fg = WAKU_COLORS.get(int(frames.get(x) or 0), ("#ffffff", "#222"))
        # 予想で前 × 有利・不利な帯の輪(phase87 H053: 内外の偏りの持ち越しは前の馬ほど強い。記述だけで判定ではない)
        sd = cmap.get(x, {}).get("side") if favored else None
        if x in rank and not lane_only and sd in ("有利", "不利") and pos_group(rank[x], n) == POS_GROUPS[0]:
            out.append(f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='13' fill='none' stroke-width='3' "
                       + ("stroke='#ffd23f'/>" if sd == "有利" else "stroke='#e5484d' stroke-dasharray='3 2'/>"))
        dash = " stroke-dasharray='2 2'" if (x not in rank and not lane_only) else ""
        if int(x) in up:  # 馬番の右に ›››(先頭の向き = 右)
            out.append(f"<text x='{cx + 11:.1f}' y='{cy + 5:.1f}' font-size='15' font-weight='900' letter-spacing='-2' "
                       f"font-family='ui-monospace,Consolas,monospace' fill='#ffcf4a'>{up[int(x)]}</text>")
        out.append(f"<g><circle cx='{cx:.1f}' cy='{cy:.1f}' r='9' fill='{bg}' stroke='#ffffff80'{dash}/>"
                   f"<text x='{cx:.1f}' y='{cy + 3.6:.1f}' font-size='10' font-weight='800' text-anchor='middle' fill='{fg}'>{int(x)}</text></g>")
    out.append("</svg>")
    # 図の下は予想の隊列(前・中・後の馬番)だけ(2026-10-22 ユーザーの指示で説明文をやめた)
    return f"<div class='card' style='padding:8px'>{header}{''.join(out)}{footer}</div>"


HANA_DAYS = 7  # ハナの見込みを計算するのは今日の 7 日前より後のレースだけ(phase137)


def hana_line(hana_p: dict | None, frames: dict, nar: bool) -> str:
    """「ハナ ③ 34% ⑦ 21%」の行(phase137、表示だけ)。確率の上位 3 頭のうち 5% 以上。"""
    if not hana_p:
        return ""
    from keiba_ai import hana
    top = hana.top_line(hana_p)
    if not top:
        return ""
    chips = "".join(f"{num_chip(n, frames.get(n))}<span class='note'>{p:.0%}</span>" for n, p in top)
    from keiba_ai import formation_prob
    label, _nums = formation_prob.contest_label(hana_p)  # ハナ争い(phase168、15% 以上の頭数)
    return (f"<div class='grp' title='{e(hana.note(nar))}'><b>ハナ</b>{chips}"
            f"<span class='note' title='ハナの確率 {formation_prob.CONTEST_FLOOR:.0%} 以上の頭数で分けた呼び名'>({e(label)})</span></div>")


def pace_line(pace_p: tuple | None) -> str:
    """「ペース 速め 45% · 平均 35% · 遅め 20%」の行(phase173、表示だけ)。何と比べた値かは「数字の見方」へ(phase180)。"""
    if not pace_p:
        return ""
    from keiba_ai import pace_prob
    return (f"<div class='grp' title='{e(pace_prob.note())}'><b>ペース</b>"
            f"<span class='note'>{e(pace_prob.line_text(pace_p))}</span></div>")


def favor_table(surface: str | None) -> tuple[dict, dict, str] | None:
    """向きの表(phase176): (config の jra, その芝ダの表, 「中央のダート 2021〜2024」)。表が無ければ None。"""
    from keiba_ai import flow_favor
    cfg = flow_favor.load_config()
    tab = flow_favor.surface_table(cfg, surface)
    if not tab:
        return None
    part = cfg["jra"]
    fit = part.get("fit") or ["?", "?"]
    return part, tab, f"中央の{flow_favor.SURFACE_LABEL[flow_favor.surface_key(surface)]} {fit[0][:4]}〜{fit[1][:4]}"


def favor_lines(pace_p: tuple | None, fprob: dict | None, surface: str | None, frames: dict) -> str:
    """「向く馬」の行(phase176、表示だけ): 今回の見込みで向く馬(上位 2 頭と値)。ペースの場合ごとの前・後ろの差(過去の実際)は
    「数字の見方」へ(phase180、11/01 ユーザーの指示「文字の説明がごちゃつきすぎ」)。"""
    if not pace_p:
        return ""
    from keiba_ai import flow_favor
    ft = favor_table(surface)
    p4 = (fprob or {}).get("p4") or {}
    if not ft or not ft[0].get("show_favored") or not p4:
        return ""
    part, tab, _where = ft
    mv = part.get("min_v")
    fav = flow_favor.favored(flow_favor.favor(p4, pace_p, tab), None if mv is None else float(mv))
    chips = "".join(num_chip(n, frames.get(n)) + f"<span class='note'>{e(flow_favor.pt(v, 2))}</span>" for n, v in fav)
    return (f"<div class='grp' title='{e(flow_favor.note())}'><b>向く馬</b>"
            + (chips or "<span class='note'>目立って向く馬はいない</span>") + "</div>")


def fprob_text(fprob: dict | None, num: int) -> str:
    """「3角 前62/中30/後8% → 4角 前48/中40/後12%」(phase168、表示だけ)。無ければ空。"""
    from keiba_ai import formation_prob
    parts = []
    for point in formation_prob.POINTS:
        g = (fprob or {}).get(point, {}).get(num)
        if g:
            parts.append(formation_prob.POINT_LABELS[point] + " "
                         + "/".join(f"{n}{p * 100:.0f}" for n, p in zip(formation_prob.GROUPS, g)) + "%")
    return " → ".join(parts)


def flow_short(fprob: dict | None, num: int) -> str:
    """「3角 前84% → 4角 前73%」: 各地点でいちばんありそうな位置とその割合(phase180)。無ければ空。"""
    from keiba_ai import formation_prob
    parts = []
    for point in formation_prob.POINTS:
        g = (fprob or {}).get(point, {}).get(num)
        if g:
            i = max(range(len(g)), key=lambda j: g[j])
            parts.append(f"{formation_prob.POINT_LABELS[point]} {formation_prob.GROUPS[i]}{g[i] * 100:.0f}%")
    return " → ".join(parts)


def flow_nums(hana_p: dict | None, focus: list[int] | None) -> list[int]:
    """流れの行に出す馬: ハナの上位 3 頭と focus(◎)。"""
    from keiba_ai import hana
    nums = [n for n, _p in hana.top_line(hana_p or {})]
    return nums + [n for n in focus or [] if n and n not in nums]


def flow_lines(fprob: dict | None, hana_p: dict | None, frames: dict, focus: list[int] | None, nar: bool) -> str:
    """流れの行: ハナの上位 3 頭と focus(◎)について「③ 3角 前85% → 4角 前70%」(phase168、表示だけ)。
    各地点はいちばんありそうな位置だけ。前・中・後の全部の割合は「数字の見方」へ(phase180)。"""
    if not fprob or not any(fprob.get(p) for p in ("p3", "p4")):
        return ""
    from keiba_ai import formation_prob
    rows = []
    for n in flow_nums(hana_p, focus):
        t = flow_short(fprob, n)
        if t:
            lbl = "" if rows else "流れ"
            rows.append(f"<div class='grp' title='{e(formation_prob.note(nar))}'><b>{lbl}</b>"
                        f"{num_chip(n, frames.get(n))}<span class='note'>{e(t)}</span></div>")
    return "".join(rows)


def shape_notes(hana_p: dict | None, pace_p: tuple | None, fprob: dict | None, surface: str | None,
                frames: dict, focus: list[int] | None) -> str:
    """展開の数字の説明を 1 つの折りたたみに(phase180、11/01 ユーザーの指示「文字の説明がごちゃつきすぎ」)。
    ペースの比べる相手・向きの過去の実際・流れの前・中・後の全部の割合。出す数字が無ければ空。"""
    from keiba_ai import flow_favor
    ps = []
    if hana_p:
        ps.append("ハナ: 最初のコーナーで先頭に立つ確率(上位 3 頭)。")
    if pace_p:
        ps.append("ペース: 前半の速さが、このコース・距離・クラス・馬場のいつもと比べて速め・平均・遅めになる確率。")
        ft = favor_table(surface)
        if ft:
            ps.append(f"向く馬: ペースと位置の見込みから、3着内に来やすくなる差が大きい 2 頭。過去の実際({ft[2]})は "
                      f"{flow_favor.case_text(ft[1])}(見込みより 3着内に来た差)。")
    ps.append("前・中・後: 予想の 3角の順位を頭数で 3 等分。")
    rows = [(n, fprob_text(fprob, n)) for n in flow_nums(hana_p, focus)] if fprob else []
    rows = [(n, t) for n, t in rows if t]
    if rows:
        ps.append("流れ: 3角・4角でいちばんありそうな位置とその割合。前・中・後の全部の割合は次のとおり。")
    if not (hana_p or pace_p or rows):
        return ""
    body = "".join(f"<p class='note'>{e(t)}</p>" for t in ps)
    body += "".join(f"<div class='grp'>{num_chip(n, frames.get(n))}<span class='note'>{e(t)}</span></div>" for n, t in rows)
    return (f"<details class='more shape-ex'><summary>数字の見方</summary>{body}"
            "<p class='note'>どれも見込みで、予想の確率・判定・買い目には入っていない。</p></details>")


def elevation_section(region: str, tcode: str | None, surface: str | None, variant: str | None = None,
                      distance: int | None = None) -> str:
    """コースの起伏(phase167、表示だけ)。公式の表の高低差と本文の坂の区間。データが無い場・障害は出さない。"""
    from keiba_ai import course_elevation
    from keiba_ai.course_map import load_master
    texts = course_elevation.lines(region, tcode, surface, variant, distance, master=load_master())
    if not texts:
        return ""
    src = "JRA のコース紹介" if region == "jra" else "地方競馬情報サイトのコース一覧"
    return ("<h4>コースの起伏</h4>" + "".join(f"<p>{e(t)}</p>" for t in texts)
            + f"<p class='note ex'>{src}の表と説明から(2026-10-31 取得)。区間はゴールから一周する順(スタートの位置からではない)。断面図は使っていないので、"
            "細かな高さの変化は表していない。予想の確率・判定には入っていない。</p>")


def formation_groups(rank: dict, n: int, frames: dict, nopos: list[int], n_front: int | None = None,
                     front_warn: str | None = None, popular: set[int] | None = None,
                     hana_p: dict | None = None, nar: bool = False, fprob: dict | None = None,
                     focus: list[int] | None = None, pace_p: tuple | None = None, surface: str | None = None) -> str:
    """予想の隊列(3コーナー)の前・中・後の馬番の行。図の下に置く(中央・地方で共通)。
    pace_p(速め・平均・遅めの確率、phase173)があればハナの行の次に「ペース」の行、その次に「向く馬」の行(phase176、surface の表)。
    fprob(位置の流れの見込み、phase168)があれば末尾に「流れ」の行。focus は流れに必ず出す馬番(◎)。
    説明の文と細かい割合は最後の「数字の見方」の折りたたみ(phase180)。
    n_front があれば先頭に「逃げ候補 n頭」(地方、phase88 の記述: 多いほど前の馬が来ない傾向。判定ではない)。
    front_warn(注の文)があれば逃げ候補の数を注意の色にし、「前」の行の popular の馬番に「人気」のタグ(phase125、表示だけ)。
    hana_p(馬番: 確率)があれば「ハナ」の行(phase137、表示だけ。逃げ候補の頭数とは別の量)。"""
    if not rank:
        return ""
    lines = []
    if n_front is not None:
        if front_warn:
            lines.append(f"<div class='grp'><b>逃げ候補</b><span class='tag warn' title='{e(front_warn)}'>{n_front}頭</span>"
                         "<span class='note'>前に行く人気馬は来にくい傾向(探索)</span></div>")
        else:
            lines.append(f"<div class='grp'><b>逃げ候補</b><span>{n_front}頭</span></div>")
    hl = hana_line(hana_p, frames, nar)
    if hl:
        lines.append(hl)
    pl = pace_line(pace_p)
    if pl:
        lines.append(pl)
        lines.append(favor_lines(pace_p, fprob, surface, frames))
    pop_tag = f"<span class='tag warn' title='{e(front_warn or '')}'>人気</span>"
    for g in POS_GROUPS:
        nums = sorted((x for x in rank if pos_group(rank[x], n) == g), key=lambda x: rank[x])
        chips = "".join(num_chip(x, frames.get(x)) + (pop_tag if front_warn and g == "前" and x in (popular or ()) else "")
                        for x in nums)
        lines.append(f"<div class='grp'><b>{g}</b>{chips or '—'}</div>")
    if nopos:
        lines.append(f"<div class='grp'><b class='note'>不明</b>{''.join(num_chip(x, frames.get(x)) for x in nopos)}</div>")
    lines.append(flow_lines(fprob, hana_p, frames, focus, nar))
    lines.append(shape_notes(hana_p, pace_p, fprob, surface, frames, focus))  # 説明は折りたたみに(phase180)
    return "<div style='margin:8px 2px 0'>" + "".join(lines) + "</div>"


def anim_html(row) -> str | None:
    """展開予想のページ(predict_*.html)の DATA に、展開のシミュレーションの材料と起伏の帯を足し、今のテンプレートで描き直す
    (phase172、表示だけ)。全頭の材料(ハナ・3 角・4 角の得点)と勝率がそろわなければ None(今までのページのまま)。"""
    from keiba_ai import course_elevation, race_sim, replay
    cfg = (race_sim.load_config() or {}).get("jra")
    simp = row.get("simp") or {}
    mm = _DATA.search(row["meta"].get("replay_html") or "")
    if not cfg or not simp or not mm:
        return None
    try:
        d = json.loads(mm.group(1))
    except (ValueError, TypeError):
        return None
    if d.get("mode") != "prediction":
        return None
    hs = [h for h in d.get("horses") or [] if h.get("finish") is not None or h.get("corners")]
    if len(hs) < 2 or any(h.get("num") not in simp or not h.get("win") for h in hs):
        return None
    d["sim_link"] = {"rho_c": cfg["rho_c"], "rho_f": cfg["rho_f"], "keep_lead": cfg.get("keep_lead", 0.0),
                     "horses": {str(h["num"]): simp[h["num"]] for h in hs}}
    c = d.get("course") or {}
    if c.get("kind") == "loop":
        ents = course_elevation.entries(course_elevation.load(), "jra", row.get("tcode"), row.get("surface"),
                                        c.get("variant"), c.get("distance"))
        if len(ents) == 1:
            ent = ents[0][1]
            d["elevation"] = {"rise_m": ent.get("rise_m"), "flat": bool(ent.get("flat")),
                              "bands": course_elevation.bands(ent, c.get("lap"), c.get("straight"))}
    return replay.render_html(d)


def anim_details(summary_html: str, page: str) -> str:
    """展開のアニメーションの折りたたみ(iframe の srcdoc)。高さは中身に合わせ続ける: 閉じたまま読み込まれると
    高さ 0 で潰れていた(PC、10/31)。開いたとき・1,000 回の表が出たときも測り直す。"""
    return (f"<details class='more' ontoggle=\"var f=this.querySelector('iframe');if(this.open&&f&&f._fit)f._fit()\">"
            f"<summary>{summary_html}</summary><div class='card' style='padding:0;overflow:hidden'>"
            f"<iframe title='展開予想' srcdoc=\"{html.escape(page, quote=True)}\" "
            "style='width:100%;height:900px;border:0;display:block' loading='lazy' "
            "onload=\"var f=this;f._fit=function(){try{var h=Math.ceil(f.contentDocument.documentElement.getBoundingClientRect().height);"
            "if(h>0)f.style.height=(h+4)+'px'}catch(err){}};f._fit();"
            "try{new f.contentWindow.ResizeObserver(f._fit).observe(f.contentDocument.documentElement)}catch(err){}\"></iframe></div></details>")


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
