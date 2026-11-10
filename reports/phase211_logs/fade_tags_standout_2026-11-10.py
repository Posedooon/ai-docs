"""「来ない」側の札は、抜けた 1 番人気でも効いているか(記述。探索 A2、仮説の検定ではない)。読むだけ。

2026-11-10 のユーザーの問い「見つけた傾向を変数にした進化モデル」への見立て(狙いは抜けた人気馬に絞る)の要の確かめ。
ユーザー「数える」→ 計画を出して「進めて良い」。数え方・守り・読み方は回す前にここへ固定(結果を見て足さない)。

- 窓: 中央 2021-01-01〜2024-12-31 の芝・ダート(使用済みの開発の窓。2025 以降・取り置きは読まない。札の材料として 2020 も読む)。
- 母集団: phase221 の土台(発走 10 分前の単勝があり、その時点で 5 頭以上)∩ phase116 の読み込みにあるレース(新馬を除く。
  phase211 と同じ)∩ 払戻のあるレース。1 レース 1 頭 = 発走 10 分前の 1 番人気(同じオッズは馬番の小さい方)。
- 抜けた 1 番人気 = その時点の単勝が 1.9 倍以下(round(odds, 1) <= 1.9。phase211 と同じ線)。
- 札 6 つ(前の道具の決め方で付け直す。付けられない馬は「札なし」に数え、件数を出す):
  a 人気ほど来ない: phase116 の R の和 ≥ 2(内訳に H116 の形 = R2・R3・R4 のうち 2 つ以上)
  b 1時間で急に売れた: 10 分前の単勝 ÷ 60 分前の単勝 ≤ 2/3(60 分前 = その時点の最新の中間、70 分前より古ければ欠け、
    60 分前に生きている馬が 8 頭未満なら欠け。t10_tag_2026-11-08 と同じ決め)
  c 前走は弱い相手に勝っただけ: phase253 の 本1(1〜3 番人気・前走 1 着)かつ 相手のレベル「弱い」
  d 調教が坂路だけ・ウッドだけ: training_distance_2026-11-09 の種類、芝 1500〜2200、2022〜
    (2021 年と 2023-05-30〜10-11 は調教の記録が足りず付けられない)
  e 3勝クラスで 2〜3 走目: phase231 の runs_in_cls "2-3"、クラス 3勝(札にはしていない傾向)
  f ハンデを重くされた: phase237 の 前走もハンデ戦 かつ 前走より斤量が増えた
- 主に見るのは 1 か所: 「札が 1 つ以上付いた抜けた 1 番人気」。数字は 2 つ:
  ① 勝った回数 ÷ 発走 10 分前のオッズからの見込み(phase37 の固定の係数)。札なしの抜けた 1 番人気との差も出す。
  ② その馬以外の単勝を全部買ったときの回収率(1 レース 1 単位を 10 分前の単勝の逆数に比例して配る。払戻は確定)。
  区間は開催日のまとまりのブートストラップ 2,000 回の 95%(全部の群で同じ引き直し)。
- 読み方(回す前に固定): 「① がはっきり下」= 主の ① の区間の上端 < 1.0。
  A = ① がはっきり下 かつ ② の区間の上端 ≥ 100% / B = ① がはっきり下 かつ ② の上端 < 100% / C = それ以外。
  注記として 札あり − 札なし の ① の差の区間が 0 を含むかを出す(判定には使わない)。
- 守り(結果を読む前に見る。外れたら結果を書かずに止まる):
  G1 抜けた 1 番人気のレース数が phase211 の 2,810 の ±2%、G2 その中の R≥2 が 274 の ±5%、
  G3 札 b の 1 番人気(2020〜24・新馬を含む・同じオッズは同じ順)が t10_tag の 947 頭の ±10%、
  札 c 1,165 頭・札 d(確定の 1〜3 番人気)1,595 頭・札 e の 3勝の全行 1,967 / 3,084 / 7,143・札 f(1〜3 番人気)140 頭は一致、
  phase253 の counts の一致。G4(止めない): 札なしの抜けた 1 番人気の ① が 1.0 の近くか。
- 参考の表(固定。良い所だけ拾わない): 抜けた 1 番人気の 全体 / 札なし / 札 1 つ以上(主)/ 札 2 つ以上、札ごと 6 つ + H116 の形、
  オッズの高さ(1.4 以下 / 1.5〜1.9 / 2.0〜2.9 / 3.0 以上)× 札あり・なし、抜けていない 1 番人気 × 札あり・なし、
  1 番人気の全体 × 札あり・なし、前半 2021〜22・後半 2023〜24 の点の値。
- 限界: 札の多くはこの 4 年で見つけた物(数字は良く出やすい)。C なら信用でき、A でも前向きの記録で確かめるまでは候補。
  どの DB にも書かない。前向きの記録の置き場(data/hour_move など)は開かない。

  uv run python -X utf8 reports\\phase211_logs\\fade_tags_standout_2026-11-10.py [--cache <途中の物の置き場>]
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.util
import json
import pickle
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
from jvodds import db as jdb  # noqa: E402

OUT = Path(__file__).with_suffix(".json")
EVAL = ("2021-01-01", "2024-12-31")
STANDOUT, EPS = 1.9, 1e-9
BANDS = (("<=1.4", 1.4), ("1.5-1.9", 1.9), ("2.0-2.9", 2.9), ("3.0+", float("inf")))  # phase211 の FAV_BANDS と同じ
T60_MIN, T60_WINDOW, MIN_ALIVE60, MOVE = 60, 10, 8, 2 / 3
D_SURF, D_BANDS, D_KINDS = "芝", ("1500〜1800", "1900〜2200"), ("坂路だけ", "ウッドだけ")
TAGS = (("a", "人気ほど来ない(R≥2)"), ("b", "1時間で急に売れた"), ("c", "前走は弱い相手に勝っただけ"),
        ("d", "調教が坂路だけ・ウッドだけ"), ("e", "3勝クラスで 2〜3 走目"), ("f", "ハンデを重くされた"))
HALVES = (("2021〜22", "2021", "2022"), ("2023〜24", "2023", "2024"))
WANT = {"G1": (2810, 0.02),  # phase211_logs/model_partner.json jra/versions/t10 の standout
        "G2": (274, 0.05),  # 同 R>=2 yes
        "G3": (947, 0.10),  # phase184_logs/t10_tag_2026-11-08.json le_two_thirds_by_rank/1 番人気
        "c": 1165,  # phase253_logs/run.json report/本1/levels/弱い/n
        "d": 1595,  # phase49_logs/training_distance_pop_2026-11-09.json 種類 芝 1500〜1800・1900〜2200 の 坂路だけ + ウッドだけ
        "e": {"1": 1967, "2-3": 3084, "4+": 7143},  # phase231_logs/counts.json 3勝 info/runs_in_cls
        "f": 140}  # phase237_logs/run.json report/by_ptype_wb/ハンデ/増/1-3/n
T0 = time.time()
USED: list[str] = []
LOGF: list[Path] = []  # --cache があれば、進み具合をそこにも書く(途中で見るため)


def log(msg: str) -> None:
    line = f"[{time.time() - T0:6.0f}s] {msg}"
    print(line, flush=True)
    for f in LOGF:
        with f.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def wait_lock(what: str, max_min: int = 30) -> None:
    """JV-Link の lock がある間は待つ(取得中の DB を開かない)。max_min を越えたら何も書かずに止まる。"""
    t = time.time()
    while p.JV_LOCK.exists():
        if time.time() - t > max_min * 60:
            raise SystemExit(f"JV-Link の lock が {max_min} 分たっても消えない({what} の前)。何も書かずに止まる")
        time.sleep(20)
    if time.time() - t > 1:
        log(f"{what}: lock が消えるまで {time.time() - t:.0f} 秒待った")


def cached(cache: Path | None, name: str, fn):
    """途中の物(札の表)を置いて、やり直しのときに読む。集計の決めは変えない。"""
    f = cache / f"{name}.pkl" if cache else None
    if f and f.exists():
        log(f"{name}: 置いてある物を読む")
        USED.append(name)
        with f.open("rb") as fh:
            return pickle.load(fh)
    log(f"{name}: 始め")
    v = fn()
    if f:
        try:
            with f.open("wb") as fh:
                pickle.dump(v, fh, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as e:  # noqa: BLE001  置けなくても集計は続ける
            log(f"{name}: 置けない({type(e).__name__}: {e})")
            f.unlink(missing_ok=True)
    log(f"{name}: 済み")
    return v


# ---- 土台(phase221 の読み込みを 1 回にする) -------------------------------------------------------------
_BASE: dict = {}
_ORIG_COMMON = p._common


def _common_once(results: bool):
    if results not in _BASE:
        _BASE[results] = _ORIG_COMMON(results)
    return _BASE[results]


p._common = _common_once  # phase253・phase237 は p._common を呼ぶので、同じ読み込みを使い回す


def stage_base():
    wait_lock("発走 10 分前のオッズ")
    return p._common(True)


# ---- 札の付け直し ---------------------------------------------------------------------------------------
def stage_d():
    """d 調教が坂路だけ・ウッドだけ。(race_id, 馬番) → (芝 1500〜2200 か, 調教の記録のある期間か, 札)。"""
    wait_lock("調教の DB")
    spec = importlib.util.spec_from_file_location("td", ROOT / "reports" / "phase49_logs" / "training_distance_2026-11-09.py")
    td = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(td)
    rows = td.load_runners()
    slope, _s = td.load_training("slope")
    wood, _w = td.load_training("wood")
    td.attach(rows, slope, wood)
    info, by = {}, Counter()
    for r in rows:
        target = r["surf"] == D_SURF and r["band"] in D_BANDS
        tag = bool(target and r["load_ok"] and r["kind"] in D_KINDS)
        if tag and r["pop"] is not None and 1 <= r["pop"] <= 3:
            by[f"{r['band']} {r['kind']}"] += 1
        if EVAL[0] <= r["date"] <= EVAL[1]:
            info[(r["race_id"], int(r["num"]))] = (bool(target), bool(r["load_ok"]), tag)
    return info, {"d": sum(by.values()), "by": dict(by), "runners": len(rows)}


def stage_a():
    """a 人気ほど来ない。(rid, 馬番) → (R の和, H116 の形)。phase116 のレースの集合も返す。"""
    import phase116_payout_explore as p116
    data = p116.load_jra(with_model=False)
    R, rids = {}, set()
    for s in data["races"]:
        rids.add(s["rid"])
        for x in s["runners"]:
            fl = x.get("R") or {}
            R[(s["rid"], int(x["num"]))] = (int(x.get("R_sum") or 0), sum(1 for k in ("R2", "R3", "R4") if fl.get(k)) >= 2)
    return R, rids, len(data["races"])


def stage_b(ok: list) -> dict:
    """b の材料。レース → 60 分前に生きている馬の単勝、または欠けの理由(文字列)。2020〜24 の土台の全部(守り G3 のため)。"""
    out: dict = {}
    wait_lock("発走 60 分前のオッズ")
    jv = jdb.connect_ro()
    try:
        for i, r in enumerate(ok):
            if i % 500 == 0 and p.JV_LOCK.exists():
                jv.close()
                wait_lock("発走 60 分前のオッズ(途中)")
                jv = jdb.connect_ro()
            if i % 4000 == 0:
                log(f"  60 分前 {i}/{len(ok)}")
            t = datetime.fromisoformat(f"{r.date}T{r.post}:00").replace(tzinfo=p.JST) - timedelta(minutes=T60_MIN)
            snap = jdb.as_of(jv, r.rid, t.isoformat(timespec="seconds"))
            if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=T60_WINDOW):
                out[r.rid] = "60 分前なし"
                continue
            alive = {int(n): float(h["win"]) for n, h in snap[1].items()
                     if h.get("win_flag") in p.ALIVE_FLAGS and h.get("win") is not None and h["win"] > 0}
            if len(alive) < MIN_ALIVE60:
                out[r.rid] = "60 分前で 8 頭未満"
                continue
            out[r.rid] = alive
    finally:
        jv.close()
    return out


def stage_ce():
    """c 前走は弱い相手に勝っただけ・e 3勝クラスで 2〜3 走目。(rid, 馬番) → (c, e)。行は phase253 の評価の行(2021〜24)。"""
    import phase231_cond_info as ci
    import phase253_race_level as p253
    rows, _info, ctx = p253.build_all(results=True)
    body = p253.counts_body(rows)
    want = json.loads(p253.COUNTS.read_text(encoding="utf-8"))["body"]
    p253.attach_run(rows, ctx, p253.load_times())
    hist, out, e_all, n_c = ctx["hist"], {}, Counter(), 0
    for x in rows:
        c = bool(x["b1"] and x["lvl"] == "弱い")
        n_c += c
        e = False
        if x["cls"] == "3勝":
            band = ci.runs_in_cls_band(1 + sum(1 for hh in ci.before(hist.get(x["hid"]), x["date"]) if hh["cls"] == "3勝"))
            e_all[band] += 1
            e = band == "2-3"
        out[(x["rid"], int(x["num"]))] = (c, e)
    return out, {"counts_body_match": body == want, "rows": len(rows), "c": n_c, "e": dict(e_all)}


def stage_f():
    """f ハンデを重くされた(前走もハンデ戦 かつ 斤量が増えた)。(rid, 馬番) の集合。phase237 の horse_rows と同じ決め。"""
    import phase236_handicap_diff as h
    import phase237_handicap_prev_finish as p237
    _meta, _why, targets, skip, ent, hist, borders = p237._common(True)
    tag, n13 = set(), 0
    for _i, r, _ax, w in targets:
        hx = h.horse_axes(r, w, ent, hist, borders)
        rk = p.ranks_of(r.t10)
        for n, x in hx.items():
            if x["d_prev"] is None:
                continue
            prev = h.prev_of(hist.get((ent.get((r.rid, n)) or {}).get("hid")), r.date)
            if prev["handicap"] and x["d_prev"] > 0:
                tag.add((r.rid, int(n)))
                n13 += int(r.has_pay and rk[n] <= 3)
    return tag, {"f": n13, "handicap_races": len(targets), "skip": dict(skip)}


# ---- 1 番人気の表 ---------------------------------------------------------------------------------------
def band_of(o: float) -> str:
    ro = round(o, 1)
    for nm, hi in BANDS:
        if ro <= hi + EPS:
            return nm
    return BANDS[-1][0]


def fav_rows(ok: list, rids116: set, R: dict, t60: dict, ce: dict, d_info: dict, f_tag: set, new_rids: set):
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    rows, excl, na = [], Counter(), Counter()
    g3_h, g3_r = 0, set()
    for r in ok:
        s60 = t60.get(r.rid)
        if r.has_pay and isinstance(s60, dict):  # 守り G3: t10_tag と同じく、同じオッズは同じ順
            omin = min(r.t10.values())
            for n, o in r.t10.items():
                if o == omin and n in s60 and o / s60[n] <= MOVE:
                    g3_h += 1
                    g3_r.add(r.rid)
        if not (EVAL[0] <= r.date <= EVAL[1]):
            excl["窓の外(2020 年)"] += 1
            continue
        if not r.has_pay:
            excl["払戻なし"] += 1
            continue
        if r.rid not in rids116:
            excl["phase116 に無い(新馬)" if r.rid in new_rids else "phase116 に無い(新馬以外)"] += 1
            continue
        mk, rk = p.market_probs(r.t10, fixed), p.ranks_of(r.t10)
        fav = min(rk, key=lambda n: rk[n])
        key, o = (r.rid, fav), r.t10[fav]
        _q, ew, e3 = mk[fav]
        x = r.runners[fav]
        fin = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        inv = {n: 1.0 / v for n, v in r.t10.items() if n != fav}
        tot = sum(inv.values())
        rest = sum(w / tot * r.win_pay.get(n, 0) / 100.0 for n, w in inv.items())
        so = round(o, 1) <= STANDOUT + EPS
        ra, cev, di = R.get(key), ce.get(key), d_info.get(key)
        b_ok = isinstance(s60, dict) and fav in s60
        pre = "抜けた " if so else "他 "
        if ra is None:
            na[pre + "a: phase116 の馬に無い"] += 1
        if not b_ok:
            na[pre + "b: " + (s60 if isinstance(s60, str) else "60 分前に 1 番人気の単勝なし")] += 1
        if cev is None:
            na[pre + "c・e・f: レースの条件が取れない"] += 1
        if di is None:
            na[pre + "d: 調教の表に馬が無い"] += 1
        elif di[0] and not di[1]:
            na[pre + "d: 芝 1500〜2200 だが調教の記録の無い期間"] += 1
        rows.append({"date": r.date, "odds": o, "band": band_of(o), "standout": so, "ew": ew, "e3": e3,
                     "win": float(fin == 1), "top3": float(fin is not None and fin <= 3),
                     "win_ret": r.win_pay.get(fav, 0) / 100.0, "place_ret": r.place_pay.get(fav, 0) / 100.0, "rest_ret": rest,
                     "a": bool(ra and ra[0] >= 2), "h116": bool(ra and ra[1]),
                     "b": bool(b_ok and o / s60[fav] <= MOVE),
                     "c": bool(cev and cev[0]), "e": bool(cev and cev[1]), "d": bool(di and di[2]), "f": key in f_tag})
    return rows, dict(excl), dict(sorted(na.items())), {"horses": g3_h, "races": len(g3_r)}


# ---- 集計 -----------------------------------------------------------------------------------------------
def aggregate(rows: list[dict]) -> dict:
    boot = p.Boot([x["date"] for x in rows])
    day = np.array([boot.pos[x["date"]] for x in rows], dtype=np.int64)
    fl = lambda k: np.array([float(x[k]) for x in rows], dtype=float)  # noqa: E731
    bl = lambda k: np.array([bool(x[k]) for x in rows], dtype=bool)  # noqa: E731
    win, ew, top3, e3, win_ret, place_ret, rest_ret, odds = (fl(k) for k in ("win", "ew", "top3", "e3", "win_ret", "place_ret", "rest_ret", "odds"))
    one, ex3 = np.ones(len(rows)), top3 - e3
    tag = {k: bl(k) for k, _ in TAGS}
    h116, so = bl("h116"), bl("standout")
    n_tags = sum(tag[k].astype(int) for k, _ in TAGS)
    anyt, none, every = n_tags >= 1, n_tags == 0, np.ones(len(rows), dtype=bool)
    band = np.array([x["band"] for x in rows], dtype=object)
    year = np.array([x["date"][:4] for x in rows], dtype=object)

    def cell(m: np.ndarray) -> dict:
        n = int(m.sum())
        if n == 0:
            return {"n": 0}
        return {"n": n, "wins": int(win[m].sum()), "exp_wins": round(float(ew[m].sum()), 2),
                "ae_win": boot.ratio(day, m, win, ew), "top3_rate": round(float(top3[m].mean()) * 100, 2),
                "top3_pt": boot.ratio(day, m, ex3, one, 100.0), "win_roi": boot.ratio(day, m, win_ret, one, 100.0),
                "place_roi": boot.ratio(day, m, place_ret, one, 100.0), "rest_roi": boot.ratio(day, m, rest_ret, one, 100.0),
                "odds_median": round(float(np.median(odds[m])), 2)}

    def contrast(ma: np.ndarray, mb: np.ndarray) -> dict:
        return {"n": [int(ma.sum()), int(mb.sum())], "ae_win": boot.diff(day, ma, mb, win, ew),
                "top3_pt": boot.diff(day, ma, mb, ex3, one, 100.0), "rest_roi": boot.diff(day, ma, mb, rest_ret, one, 100.0),
                "win_roi": boot.diff(day, ma, mb, win_ret, one, 100.0), "place_roi": boot.diff(day, ma, mb, place_ret, one, 100.0)}

    def trio(m: np.ndarray) -> dict:
        return {"all": cell(m), "none": cell(m & none), "any": cell(m & anyt), "any_minus_none": contrast(m & anyt, m & none)}

    def point(m: np.ndarray) -> dict:
        n = int(m.sum())
        if n == 0:
            return {"n": 0}
        return {"n": n, "ae_win": round(float(win[m].sum() / ew[m].sum()), 4), "rest_roi": round(float(rest_ret[m].mean()) * 100, 2),
                "top3_pt": round(float(ex3[m].mean()) * 100, 2)}

    res = {"standout": {**trio(so), "two_plus": cell(so & (n_tags >= 2)),
                        "n_tags": {str(k): int(((n_tags == k) & so).sum()) for k in range(int(n_tags.max()) + 1)}},
           "by_tag": {k: {"label": lab, "cell": cell(so & tag[k]), "minus_none": contrast(so & tag[k], so & none)} for k, lab in TAGS},
           "h116_shape": {"cell": cell(so & h116), "minus_none": contrast(so & h116, so & none)},
           "by_band": {nm: trio(band == nm) for nm, _ in BANDS},
           "non_standout": trio(~so), "all_fav": trio(every),
           "halves": {nm: {"any": point(so & anyt & ((year == a) | (year == b))), "none": point(so & none & ((year == a) | (year == b)))}
                      for nm, a, b in HALVES}}
    main = res["standout"]["any"]
    clear = bool(main["n"] and main["ae_win"]["ci95"][1] < 1.0)
    reach = bool(main["n"] and main["rest_roi"]["ci95"][1] >= 100.0)
    verdict = ("A" if reach else "B") if clear else "C"
    d = res["standout"]["any_minus_none"]["ae_win"]
    res["verdict"] = {"value": verdict, "ae_clearly_below_1": clear, "rest_roi_upper_reaches_100": reach,
                      "note_any_minus_none_ae_excludes_0": None if d is None else bool(not (d["ci95"][0] <= 0.0 <= d["ci95"][1]))}
    return res


def fmt(c: dict | None) -> str:
    if not c or not c.get("n"):
        return "n=0"
    ae, rr, t3 = c["ae_win"], c["rest_roi"], c["top3_pt"]
    return (f"n={c['n']} 勝 {c['wins']}/見込み {c['exp_wins']} ① {ae['v']:.3f} {ae['ci95']} 3着内 {c['top3_rate']}%({t3['v']:+.1f}pt {t3['ci95']}) "
            f"② {rr['v']:.1f}% {rr['ci95']} 単 {c['win_roi']['v']:.1f}% 複 {c['place_roi']['v']:.1f}% 中央値 {c['odds_median']} 倍")


def check_guards(rows: list[dict], g3: dict, dg: dict, ceg: dict, fg: dict) -> list[dict]:
    out = []

    def near(name, got, key):
        want, tol = WANT[key]
        out.append({"name": name, "got": got, "want": want, "range": [round(want * (1 - tol), 1), round(want * (1 + tol), 1)],
                    "ok": want * (1 - tol) <= got <= want * (1 + tol)})

    def same(name, got, want):
        out.append({"name": name, "got": got, "want": want, "ok": got == want})

    near("G1 抜けた 1 番人気のレース数", sum(1 for x in rows if x["standout"]), "G1")
    near("G2 その中の R≥2", sum(1 for x in rows if x["standout"] and x["a"]), "G2")
    near("G3 1時間で急に売れた 1 番人気(2020〜24)", g3["horses"], "G3")
    same("phase253 の counts", ceg["counts_body_match"], True)
    same("札 c 弱い相手に勝っただけ(全体)", ceg["c"], WANT["c"])
    same("札 d 調教が片方だけ(確定の 1〜3 番人気)", dg["d"], WANT["d"])
    same("札 e 3勝クラスの走の数(全行)", {k: ceg["e"].get(k, 0) for k in WANT["e"]}, WANT["e"])
    same("札 f ハンデを重くされた(1〜3 番人気)", fg["f"], WANT["f"])
    return out


def git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default=None, help="途中の物(札の表)の置き場。やり直しのときに読む")
    a = ap.parse_args(argv)
    cache = Path(a.cache) if a.cache else None
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
        LOGF.append(cache / "run.log")
        log(f"始め {datetime.now(p.JST).isoformat(timespec='seconds')}")

    d_info, dg = cached(cache, "d", stage_d)
    gc.collect()
    R, rids116, n116 = cached(cache, "a", stage_a)
    gc.collect()
    base = cached(cache, "base", stage_base)
    _BASE[True] = base
    _races, _meta, _last, ok, why, _borders = base
    t60 = cached(cache, "b", lambda: stage_b(ok))
    ce, ceg = cached(cache, "ce", stage_ce)
    f_tag, fg = cached(cache, "f", stage_f)

    import phase222_class_split as c2
    new_rids = {rid for rid, c in c2.load_classes().items() if c == "新馬"}
    rows, excl, na, g3 = fav_rows(ok, rids116, R, t60, ce, d_info, f_tag, new_rids)
    t60_why = Counter(v if isinstance(v, str) else "あり" for v in t60.values())
    log(f"土台 {len(ok)} レース(理由 {dict(why)})、phase116 {n116} レース、母集団 {len(rows)} レース、外した {excl}")
    log(f"60 分前 {dict(t60_why)}、G3 {g3}、d {dg}、c・e {ceg}、f {fg}")

    guards = check_guards(rows, g3, dg, ceg, fg)
    for g in guards:
        log(f"守り {'○' if g['ok'] else '×'} {g['name']}: {g['got']}(元 {g['want']}{' 幅 ' + str(g['range']) if 'range' in g else ''})")
    if not all(g["ok"] for g in guards):
        log("守りが外れた。結果は読まず、何も書かずに止まる")
        return 2

    res = aggregate(rows)
    out = {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "cache_used": USED,
           "window": list(EVAL), "standout": STANDOUT, "tags": dict(TAGS),
           "population": {"base_races_2020_24": len(ok), "base_reasons": dict(why), "phase116_races": n116, "fav_rows": len(rows),
                          "excluded": excl, "t60": dict(t60_why)},
           "tag_unavailable": na, "tag_sources": {"d": dg, "ce": ceg, "f": fg, "g3": g3}, "guards": guards,
           "rule": "A = 主の ① の区間の上端 < 1.0 かつ ② の区間の上端 ≥ 100 / B = ① の上端 < 1.0 かつ ② の上端 < 100 / C = それ以外",
           "result": res}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=lambda v: v.item() if hasattr(v, "item") else str(v)), encoding="utf-8")

    s = res["standout"]
    log(f"付けられない札: {na}")
    log(f"抜けた 1 番人気 全体: {fmt(s['all'])}")
    log(f"  札なし(G4): {fmt(s['none'])}")
    log(f"  札 1 つ以上(主): {fmt(s['any'])}")
    log(f"  札 2 つ以上: {fmt(s['two_plus'])}  札の数 {s['n_tags']}")
    log(f"  札あり − 札なし: {s['any_minus_none']}")
    for k, lab in TAGS:
        log(f"  札 {k} {lab}: {fmt(res['by_tag'][k]['cell'])}")
    log(f"  H116 の形: {fmt(res['h116_shape']['cell'])}")
    for nm, _ in BANDS:
        log(f"オッズ {nm}: 札あり {fmt(res['by_band'][nm]['any'])}")
        log(f"オッズ {nm}: 札なし {fmt(res['by_band'][nm]['none'])}")
    log(f"抜けていない 1 番人気: 札あり {fmt(res['non_standout']['any'])}")
    log(f"抜けていない 1 番人気: 札なし {fmt(res['non_standout']['none'])}")
    log(f"1 番人気の全体: 札あり {fmt(res['all_fav']['any'])}")
    log(f"1 番人気の全体: 札なし {fmt(res['all_fav']['none'])}")
    log(f"前半・後半: {res['halves']}")
    log(f"読み方: {res['verdict']}")
    log(f"書いた: {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
