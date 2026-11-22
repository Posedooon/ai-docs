"""phase117 平場の「消し候補」(表示だけ、reports/phase117_fade_candidates_design.md)と、phase144 の組み込み。

- 消し候補 = 発走前の人気が 1〜3 番人気で、危険度 R' ≥ 2 の馬。R の材料と定義は phase116(scripts/phase116_payout_explore.r_flags)をそのまま使い、
  phase144 で地方 R8 = 休み明け 2 走目(H104)・中央 R9 = モデルも 1 位の 1〜2 番人気(H105)を足した(phase143 の R' と同じ形)。
- 上がり好走(H103、phase144): 前走 3着内で上がり 3 位以内。印を出すだけ。中央は出走馬の 4 割以上に付くレースでは出さない(2026-11-22)。
- 転入の札(H088、phase178): 中央の最後が 5 番人気以内で、地方に移って 3 走目まで(phase114.j_main)。地方だけ。印を出すだけ。
- 予想の確率・判定・買い目・記録は変えない。成績はサイトに出さない。材料はすべて前走までの情報(当日の着順・オッズは使わない)。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase109_prev_decompose as p109  # noqa: E402
import phase114_nar_transfer as p114  # noqa: E402
import phase116_payout_explore as p116  # noqa: E402
import phase141_buried_three as p141  # noqa: E402

MAX_POP, MIN_R = 3, 2
R9_MAX_POP = p141.MAX_POP  # 2
NAR_FROM = "2023-10-01"  # 地方 DB の走歴を全部読めている最初の日(phase141 の min_date = nar_formation.FROM)
NAMES_NAR = p116.R_NAMES_NAR + ("R8",)
NAMES_JRA = p116.R_NAMES_JRA + ("R9",)
SS = p114.SS
LABELS = {"R1": "予想で前", "R2": "前走逃げ勝ち", "R3": "前走大敗", "R4": "休み明け90日以上", "R5": "転入", "R6": "転入×シルバーステート", "R7": "逃げ候補多の前",
          "R8": "休み明け2走目", "R9": "モデルも1位の人気馬"}
# 札の言葉(phase228、2026-11-07 ユーザーの決定 案 1): 当たった印の中身を札に並べる。押したときの説明は 1〜2 文(括弧の補足は書かない)
WORDS = {"R1": "先行しそう", "R2": "前走逃げ切り", "R3": "前走大敗", "R4": "休み明け", "R5": "転入", "R6": "転入のシルバーステート産駒",
         "R7": "先行争い", "R8": "休み明け2走目", "R9": "買われすぎの本命"}
COVERS = {"R7": "R1", "R6": "R5"}  # 左があれば右は書かない(先行争いは先行しそうを必ず含む。転入のシルバーステート産駒は転入を含む)
FADE_HEAD = "人気ほど来ない"
CARD_LABEL = "1番人気が危ない"
CARD_MIN = 3  # 一覧のカードは形が 3 つ以上の 1 番人気だけ(2026-11-13 ユーザーの決定「1」。2 つでは 1 番人気の約 4 割に付き、差は約 2.4pt)
CARD_NOTE = "1番人気で、人気のわりに3着に来にくかった形が3つ以上重なる馬。地方の過去のレースでは、オッズの見込みより3着内が約6ポイント少なかった。"
NOTE =("1〜3番人気で、人気のわりに3着に来にくかった形が重なる馬。地方の過去のレースでは、形が3つ以上重なる1番人気は、"
        "オッズの見込みより3着内が約6ポイント少なかった。")
UP_NOTE = "前走3着以内で、上がり3ハロンがそのレースの3位以内だった馬。過去はオッズの見込みより3着内が3〜4ポイント多かった。"
# 上がり好走が多すぎるレースでは出さない(2026-11-22 ユーザー「おすすめ」= 中央だけ。phase109 C3 の分けの数え、台帳 6 章の結果の行は
# commit 82b2a65c): 出走馬の 4 割以上に付くレース。境目は phase109_c3_split.share_band と同じ整数の比べ方。判定の up は書き換えない
# (ワイドの自動購入 plan_up_wide・12/27 の数え直し・市場 D は up_good か up を直に読む)。地方(nar)は印を付けない。
UP_CROWD = (4, 10)
TRANSFER_LABEL = "人気ほど走らない(転入)"
TRANSFER_NOTE = "中央で5番人気以内だった馬が、地方に移って3走目まで。オッズの見込みより3着内が約3ポイント少なかった。"
# phase163 H116(2026-11-02 に残す規則を満たした)の組み合わせ: 中央の 1〜3 番人気で R2・R3・R4 のうち 2 つ以上。
# サイトの消し候補(R1・R9 も足す)の一部だけに付ける(11/02 ユーザーの決定「1」= 当てはまる馬にだけ一言足す)。
CHECK_KEYS = ("R2", "R3", "R4")
CHECK_LABEL = "2014〜19年で来にくい"
CHECK_NOTE = "この組み合わせは、2014〜19年の中央でもオッズの見込みより3着内が約9ポイント少なかった。"


# ---- 判定(テストあり) ------------------------------------------------------------------------
def is_fade(pop: int | None, r_sum: int) -> bool:
    return pop is not None and pop <= MAX_POP and r_sum >= MIN_R


def up_crowded(tagged: int, runners: int) -> bool:
    """上がり好走が出走馬の 4 割以上に付くか(札の数 × 10 ≥ 頭数 × 4)。中央の表示だけで使う。"""
    return tagged > 0 and tagged * UP_CROWD[1] >= runners * UP_CROWD[0]


def past_checked(flags: dict, pop: int | None) -> bool:
    """H116 の印の形(中央): 1〜3 番人気で R2・R3・R4 のうち 2 つ以上。"""
    return pop is not None and pop <= MAX_POP and sum(1 for k in CHECK_KEYS if flags.get(k)) >= 2


def fade_words(hits) -> list[str]:
    """当たった印の言葉(phase228)。印の順のまま。含む側(COVERS の左)は、含まれる側の位置に 1 語で書く。"""
    hs = list(hits or [])
    cover_of = {v: k for k, v in COVERS.items() if k in hs}  # 含まれる印 → 含む印
    return [WORDS.get(cover_of.get(k, k), k) for k in hs if not (k in COVERS and COVERS[k] in hs)]


def fade_label(en: dict) -> str:
    """馬の行の札の言葉(「人気ほど来ない: 先行しそう・休み明け」。H116 の形なら「(2014〜19年で来にくい)」を添える)。
    phase293 の ‼超危険馬の説明にも同じ言葉を使う。"""
    return f"{FADE_HEAD}: " + "・".join(fade_words(en.get("hits"))) + (f"({CHECK_LABEL})" if en.get("checked") else "")


def fade_reason(en: dict) -> str:
    """危ない人気馬の行の理由(site_soon。「前走大敗・休み明け」)。H116 の形なら「(2014〜19年で来にくい)」を添える。"""
    return "・".join(fade_words(en.get("hits"))) + (f"({CHECK_LABEL})" if en.get("checked") else "")


def up_good(fin, l3f_rank: int | None) -> bool | None:
    """H103(phase109 C3): 前走 3着内で上がり 3 位以内 → True、3着内で 4 位以下 → False、それ以外 → None。"""
    fb = p109.fin_band(fin)
    if fb is None or fb == "4+" or l3f_rank is None:
        return None
    return l3f_rank <= p109.UP_TOP


def r9_flag(pop: int | None, key, top) -> bool | None:
    """H105: 1〜2 番人気でモデルの勝率がレースで一意の最大 → True。3 番人気以下は False(phase143)。人気かモデルの 1 位が無い → None。"""
    if pop is None or top is None:
        return None
    return pop <= R9_MAX_POP and key == top


def model_top(probs: dict) -> str | None:
    """A1 の勝率がレースで一意の最大の馬キー(phase141.model_top_horse と同じ規則)。"""
    keys = list(probs)
    return p141.model_top_horse({("r", k): (probs[k] or {}).get("win") for k in keys}, "r", keys)


def l3f_rank_map(conns, rids) -> dict[str, dict[str, int]]:
    """{race_id: {horse_id: 上がりの順位}}(phase109.l3f_ranks)。読めなければ空。"""
    out: dict[str, dict[str, int]] = {}
    rids = [r for r in set(rids) if r]
    if not rids:
        return out
    q = ",".join("?" * len(rids))
    for c in conns:
        try:
            rows = c.execute(f"SELECT race_id, horse_id, finish_position, final_3f FROM entries WHERE race_id IN ({q})", tuple(rids)).fetchall()
        except sqlite3.Error:
            continue
        by: dict[str, list] = {}
        for rid, hid, fin, f3 in rows:
            by.setdefault(rid, []).append({"horse_id": hid, "finish_position": fin, "final_3f": f3})
        for rid, ents in by.items():
            out.setdefault(rid, p109.l3f_ranks(ents))
    return out


def _jra_conns():
    out = []
    for db in ("keiba.db", "keiba_hist.db"):
        p = ROOT / db
        if p.exists():
            out.append(sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True))
    return out


def first_pass(po) -> int | None:
    return next((int(v) for v in str(po or "").split("-") if v.isdigit()), None)


def pv_from_prev(prev_date: str, date: str, fin, passing, margin, dist) -> tuple[dict, dict, int]:
    """前走の 1 行から phase111 の形(pv111)・phase110 の形(pv110)・間隔(日)。"""
    gap = p114.days_between(prev_date, date)
    first = first_pass(passing)
    fb = p109.fin_band(fin)
    pv111 = {"win": fb == "1", "first": first, "gap": gap} if (first is not None and fb is not None) else {"missing": True}
    try:
        m = None if margin is None else float(margin)
    except (TypeError, ValueError):
        m = None
    pv110 = ({"fin": fb, "margin": m, "dist": int(dist), "pos": None, "side": None}
             if (fb is not None and m is not None and m >= 0 and dist) else {"missing": True})
    return pv111, pv110, gap


def entry(flags: dict, names, pop: int | None, up: bool | None = None, transfer: bool | None = None) -> dict:
    s = p116.r_sum(flags, names)
    return {"R": flags, "sum": s, "pop": pop, "fade": is_fade(pop, s), "hits": [k for k in names if flags.get(k)], "up": up,
            "transfer": transfer}


# ---- 中央 ------------------------------------------------------------------------------------
def central(row: dict, gidx, sig: dict | None, conns=None) -> dict | None:
    """{馬キー: entry}。sig = site_signals.central の結果(info に人気・予想の前後)。gidx = graded_trends.Index。
    conns = 前走の上がりを読む DB(None なら keiba.db・keiba_hist.db を読み取り専用で開く)。"""
    if not sig or gidx is None:
        return None
    try:
        a1 = row.get("a1")
        probs = json.loads(a1[0]["probs_json"]) if a1 and a1[0]["probs_json"] else {}
    except (TypeError, ValueError, KeyError, IndexError):
        probs = {}
    top = model_top(probs) if probs else None
    prevs = {k: gidx.prev_of(k, row["date"]) for k in sig["info"]}
    own = conns is None
    conns = _jra_conns() if own else conns
    try:
        ranks = l3f_rank_map(conns, [p[1] for p in prevs.values() if p])
    finally:
        if own:
            for c in conns:
                c.close()
    out = {}
    for k, info in sig["info"].items():
        grp = info.get("grp")
        front = None if grp is None else grp == "前"
        pv111 = pv110 = None
        gap = up = None
        prev = prevs.get(k)
        if prev:
            d0, rid0, fin0 = prev
            pr = gidx.prun.get((k, rid0))
            race0 = gidx.races.get(rid0)
            pv111, pv110, gap = pv_from_prev(d0, row["date"], fin0, pr[1] if pr else None, pr[4] if pr else None,
                                             race0.distance if race0 else None)
            up = up_good(fin0, ranks.get(rid0, {}).get(k))
        flags = p116.r_flags(front, 0, pv111, pv110, gap, None, None, False)
        flags["R9"] = r9_flag(info.get("pop"), k, top)
        out[k] = entry(flags, NAMES_JRA, info.get("pop"), up)
        out[k]["checked"] = past_checked(flags, info.get("pop"))  # H116(phase163)。中央だけ
        out[k]["reason"] = fade_reason(out[k])
    if up_crowded(sum(1 for en in out.values() if en.get("up")), len(out)):
        for en in out.values():
            en["up_crowded"] = True  # 札を出さないだけ(up はそのまま)
    return out


# ---- 地方 ------------------------------------------------------------------------------------
def nar_history(conn, horse_ids: list[str], date: str) -> tuple[dict, dict, dict]:
    """(直前の地方の走 {hid: (日付, rid, 通過, 着順, 着差, 距離)}, 地方の走の日付と騎手 {hid: [(日付, 騎手)]}, 中央の走 {hid: [(日付, 人気, クラス)]})。
    どれもその日より前の走だけ。"""
    ids = [h for h in horse_ids if h]
    if conn is None or not ids:
        return {}, {}, {}
    q = ",".join("?" * len(ids))
    last: dict[str, tuple] = {}
    hist: dict[str, list] = {}
    for hid, d, rid, po, fin, t, dist, jn in conn.execute(
            f"SELECT e.horse_id, r.date, e.race_id, e.passing_order, e.finish_position, e.time, r.distance_m, e.jockey_name"
            f" FROM entries e JOIN races r USING(race_id) WHERE e.horse_id IN ({q}) AND r.date < ? AND r.track_code != '65'"
            f" AND e.win_odds IS NOT NULL ORDER BY r.date, e.race_id", (*ids, date)):
        hist.setdefault(hid, []).append((d, jn))
        if fin is not None:
            last[hid] = (d, rid, po, fin, t, dist)
    wins: dict[str, float] = {}
    rids = {v[1] for v in last.values()}
    if rids:
        q2 = ",".join("?" * len(rids))
        for rid, t in conn.execute(f"SELECT race_id, MIN(time) FROM entries WHERE race_id IN ({q2}) AND finish_position = 1 GROUP BY race_id", tuple(rids)):
            if t is not None:
                wins[rid] = float(t)
    prev = {}
    for hid, (d, rid, po, fin, t, dist) in last.items():
        margin = None
        try:
            if t is not None and rid in wins:
                margin = float(t) - wins[rid]
        except (TypeError, ValueError):
            margin = None
        prev[hid] = (d, rid, po, fin, margin, dist)
    jra: dict[str, list] = {}
    from h003_content_check import class_of_fixed
    for db in ("keiba_hist.db", "keiba.db"):
        p = ROOT / db
        if not p.exists():
            continue
        c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
        try:
            for hid, d, pop, cond, name in c.execute(
                    f"SELECT e.horse_id, r.date, e.popularity, r.conditions, r.race_name FROM entries e JOIN races r USING(race_id)"
                    f" WHERE e.horse_id IN ({q}) AND e.win_odds IS NOT NULL AND r.date < ?", (*ids, date)):
                jra.setdefault(hid, {}).setdefault(d, (d, pop, class_of_fixed(cond, name)))
        finally:
            c.close()
    return prev, {h: sorted(set(v)) for h, v in hist.items()}, {h: sorted(v.values()) for h, v in jra.items()}


def nar(r: dict, conn, sig: dict | None) -> dict | None:
    """{馬番: entry}。sig = site_signals.nar の結果。隊列の予想は r["formation"](rank3・n_front)。"""
    if not sig:
        return None
    act = [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
    form = r.get("formation") or {}
    n_front = int(form.get("n_front") or 0)
    prev, hist, jra = nar_history(conn, [h.get("horse_id") for h in act], r["race_date"])
    ranks = l3f_rank_map([conn] if conn is not None else [], [p[1] for p in prev.values()])
    out = {}
    for h in act:
        num = int(h["horse_number"])
        hid = h.get("horse_id")
        info = sig["info"].get(num, {})
        grp = info.get("grp")
        front = None if grp is None else grp == "前"
        pv111 = pv110 = None
        jra_dates = [x[0] for x in jra.get(hid, [])]
        up = None
        p = prev.get(hid)
        if p:
            d0, rid0, po, fin, margin, dist = p
            pv111, pv110, _g = pv_from_prev(d0, r["race_date"], fin, po, margin, dist)
            if not any(d0 < jd < r["race_date"] for jd in jra_dates):  # 直前の走が中央なら上がりは見ない(phase109)
                up = up_good(fin, ranks.get(rid0, {}).get(hid))
        nar_runs = hist.get(hid, [])
        lr = p114.last_run(r["race_date"], jra_dates, nar_runs)
        gap = p114.days_between(lr[0], r["race_date"]) if lr else None
        ti = p114.transfer_info(r["race_date"], jra.get(hid, []), [x[0] for x in nar_runs])
        sire = SS if any(SS in str(a.get("label") or "") for a in (h.get("lore_adj") or [])) else None
        flags = p116.r_flags(front, n_front, pv111, pv110, gap, ti, sire, True)
        run_dates = sorted({x[0] for x in nar_runs} | set(jra_dates))
        flags["R8"] = p141.j_rest2(run_dates, r["race_date"], NAR_FROM)
        transfer = p114.j_main(ti, info.get("pop") or 0)  # H088(phase178)。地方の人気では絞らない
        out[num] = entry(flags, NAMES_NAR, info.get("pop"), up, transfer)
        out[num]["reason"] = fade_reason(out[num])
    return out


# ---- 表示 ------------------------------------------------------------------------------------
def tag_html(en: dict | None, esc) -> str:
    if not en:
        return ""
    out = []
    if en.get("fade"):
        title = NOTE + (CHECK_NOTE if en.get("checked") else "")
        out.append(f"<span class='tag warn' title='{esc(title)}'>{esc(fade_label(en))}</span>")
    if en.get("transfer"):
        out.append(f"<span class='tag warn' title='{esc(TRANSFER_NOTE)}'>{TRANSFER_LABEL}</span>")
    if en.get("up") and not en.get("up_crowded"):
        out.append(f"<span class='tag' title='{esc(UP_NOTE)}'>上がり好走</span>")  # 「(探索)」は外した(11/16 ユーザー「意味わからん」)
    return " ".join(out)


def up_keys(fade: dict | None) -> list:
    """上がり好走の馬キー(馬番)。直前の画面の 1 行に使う。"""
    return [k for k, en in (fade or {}).items() if en and en.get("up") and not en.get("up_crowded")]


def card_extra(fade: dict | None, esc) -> list[str]:
    """一覧のカードの 1 語: 1 番人気が消し候補で、形が CARD_MIN 以上のレースだけ(馬の行の札は 2 つから)。"""
    if not fade:
        return []
    if any(en.get("fade") and en.get("pop") == 1 and (en.get("sum") or 0) >= CARD_MIN for en in fade.values()):
        return [f"<span class='tag warn' title='{esc(CARD_NOTE)}'>{CARD_LABEL}</span>"]
    return []
