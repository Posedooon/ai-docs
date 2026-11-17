"""phase277 「3 つの見方がそろう」札の当日の計算・発走前の記録・札の言葉(設計 reports/phase277_three_views_tag_design.md v1.3 1.1〜1.3)。
build_site を import しない。sklearn を import しない(係数は config/three_views_model.json を読むだけ。当てはめは three_views_fit.py)。

- 札: 予想3 が計算した馬の中で、A = 予想2 の 3着内の確率(row["v2"] の probs_json の top3)・B = 予想3 の人気との差
  (logit(予想3 の見込み) − logit(市場の見込み)。row["yosou3"] を読むだけ)・C = 適性の点 の 3 つとも上位 3 頭。
  上位の数え方は phase275 の ranks_in_race(同点は馬番の小さい順)。
- 適性の 9 列は scripts/phase275_three_views.py の関数を呼ぶだけ(そのファイルは変えない。sha を係数のファイルと比べ、違えば出さない)。
  馬自身の過去走は当日の 5 年前の同じ日(2/29 は 2/28)から当日より前まで。keiba_jv.db の行、無いレースだけ keiba.db
  (site_yosou3.history_rows と同じ合わせ方)。血統は前の年の 12 月末までの 4 年(本人を除く)を年に 1 回 data/three_views/ped_<年>.json に作る
  (config の ped_until で終わりを早められる。そのときも 4 年)。作るのは keiba_jv.db の窓の終わりまでの最後の開催日が keiba.db の同じ物以上のとき。
- 日ごとの材料 data/three_views/feat_<日>.json: 当日だけ・予想3 と同じ守り(site_yosou3.can_compute、時間と待ちは config/yosou3.json)。
  馬場の列は 良・稍重・重不良 の 3 通りを持ち、計算のたびに馬場状態で選ぶ(keiba.db の races.track_condition → 空なら予想のページの記録の
  going → どちらも無ければ馬場の列だけ 0 で、記録に going = null)。良と見なさない。
- 記録 data/three_views/<年-月>.jsonl: 発走前だけ・中身が変わったときだけ・結果なし。出せないときは値なしで理由だけの行。
  始める日より前と予想3 の対象でないレース(予想3 が None)は何も書かない。
- 見せる札(shown_tags): 発走前は今の計算の結果。発走の後は計算し直さず(呼ぶ側は after_post なら compute を呼ばない)、
  発走前の最後の記録の札(記録が無い・最後が理由だけの行なら札なし)。
- 表示だけ。印・本命・買い目・自動購入には使わない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import date as _date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase275_three_views as p  # noqa: E402  (適性の列の関数。呼ぶだけ)
import site_yosou3 as sy  # noqa: E402  (守り・読み込みの部品。呼ぶだけ)
import yosou3_features as yf  # noqa: E402  (取消・着順の印。呼ぶだけ)

CONFIG = ROOT / "config" / "three_views.json"
LOG_DIR = ROOT / "data" / "three_views"
JV_DB, NK_DB = ROOT / "keiba_jv.db", ROOT / "keiba.db"
JV_LOCK = sy.JV_LOCK
JST = sy.JST
OWN_YEARS, PED_YEARS = 5, 4
GOINGS = ("良", "稍重", "重不良")
PARTS = ("A", "B", "C")
_CFG: tuple | None = None
_MODEL: dict = {}
_FEAT: dict = {}
_PED: dict = {}
_LAST: dict = {}
_FN: dict = {}


# ---- 設定・係数 ------------------------------------------------------------------------------------
def load_config(path: Path = CONFIG) -> dict:
    global _CFG
    if _CFG is None or _CFG[0] != path:
        raw = Path(path).read_bytes()
        cfg = json.loads(raw.decode("utf-8"))
        cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
        _CFG = (path, cfg)
    return _CFG[1]


def fn_sha() -> str:
    """列の関数のファイル(phase275_three_views.py)の sha256。1 つの process では 1 回だけ読む。"""
    if "sha" not in _FN:
        _FN["sha"] = hashlib.sha256(Path(p.THIS).read_bytes()).hexdigest()
    return _FN["sha"]


def load_model(path: Path | None = None) -> dict | None:
    """係数のファイル(読めない・列の並びが C0 の 9 列と違えば None)。1 つの process では 1 回だけ読む。"""
    pth = Path(path or (ROOT / load_config()["model_path"]))
    key = str(pth)
    if key not in _MODEL:
        art = None
        try:
            raw = pth.read_bytes()
            a = json.loads(raw.decode("utf-8"))
            k = len(p.C0_COLS)
            if list(a["cols"]) == list(p.C0_COLS) and all(len(a[x]) == k for x in ("mu", "sd", "coef")):
                a["_sha256"] = hashlib.sha256(raw).hexdigest()
                art = a
        except (OSError, ValueError, KeyError, TypeError):
            art = None
        _MODEL[key] = art
    return _MODEL[key]


# ---- 期間 ------------------------------------------------------------------------------------------
def own_from(D: str) -> str:
    """馬自身の過去走の始め = 当日の 5 年前の同じ日(含む)。2/29 は 2/28。"""
    d = _date.fromisoformat(D)
    try:
        return d.replace(year=d.year - OWN_YEARS).isoformat()
    except ValueError:
        return d.replace(year=d.year - OWN_YEARS, day=28).isoformat()


def ped_window(year: int, until: str | None = None) -> tuple[str, str]:
    """血統の集計の窓 = 前の年の 12 月末までの 4 年(両端を含む)。until が早ければ終わりを until にして、始めも 4 年にそろえる。"""
    hi = f"{year - 1}-12-31"
    if until and str(until) < hi:
        hi = str(until)
    return f"{int(hi[:4]) - (PED_YEARS - 1)}-01-01", hi


def _next_day(d: str) -> str:
    return (_date.fromisoformat(d) + timedelta(days=1)).isoformat()


# ---- 読み込み(読むだけ・すぐ閉じる) -------------------------------------------------------------
_COLS = ("r.race_id, r.date, r.surface, r.distance_m, r.track_code, r.direction, r.track_condition, r.head_count, "
         "e.horse_id, e.horse_number, e.finish_position")


def history_rows(lo: str, hi_excl: str, jv: Path | None = None, nk: Path | None = None, with_nk: bool = True) -> list[tuple]:
    """[lo, hi_excl) の中央の芝・ダートの出走の行 (rid, 日付, 芝ダ, 距離, 場, 回り, 馬場, 頭数, 馬, 馬番, 着順(数えない走は None), 出走)。
    同じレースは keiba_jv.db の行(phase275 の load_jv と同じ印の使い方)、無いレースだけ keiba.db(site_yosou3.history_rows と同じ)。"""
    jv, nk = Path(jv or JV_DB), Path(nk or NK_DB)
    out: list[tuple] = []
    jv_rids: set = set()
    if jv.exists():
        c = sy.ro(jv)
        try:
            for (rid, d, sf, dist, tc, di, cond, heads, hid, num, fin, ab) in c.execute(
                    f"SELECT {_COLS}, j.abnormal FROM races r JOIN races_jv jr ON jr.race_id = r.race_id "
                    "JOIN entries e ON e.race_id = r.race_id "
                    "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
                    "WHERE r.date >= ? AND r.date < ? AND r.surface IN ('芝', 'ダート')", (lo, hi_excl)):
                jv_rids.add(rid)
                if num is None:
                    continue
                valid = ab in yf.VALID_FINISH and fin is not None and int(fin) > 0
                out.append((rid, d, sf, dist, tc or rid[4:6], di, cond, heads, str(hid) if hid else None, int(num),
                            int(fin) if valid else None, ab not in yf.NOT_STARTED))
        finally:
            c.close()
    if with_nk and nk.exists():
        c = sy.ro(nk)
        try:
            for (rid, d, sf, dist, tc, di, cond, heads, hid, num, fin, odds) in c.execute(
                    f"SELECT {_COLS}, e.win_odds FROM races r JOIN entries e ON e.race_id = r.race_id "
                    "WHERE r.date >= ? AND r.date < ? AND r.surface IN ('芝', 'ダート') AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10'",
                    (lo, hi_excl)):
                if rid in jv_rids or num is None:
                    continue
                valid = fin is not None and int(fin) > 0
                out.append((rid, d, sf, dist, tc or rid[4:6], di, cond, heads, str(hid) if hid else None, int(num),
                            int(fin) if valid else None, fin is not None or odds is not None))
        finally:
            c.close()
    return out


def runs_of(rows: list[tuple]) -> list:
    """行 → phase275 の CRun(c_runs と同じ作り: 着順の点の頭数は着順のある馬)。"""
    by: dict = defaultdict(list)
    for x in rows:
        by[x[0]].append(x)
    out = []
    for rid, xs in by.items():
        m = sum(1 for x in xs if x[10] is not None)
        for (_rid, d, sf, dist, tc, di, cond, heads, hid, num, fin, started) in xs:
            out.append(p.CRun(rid, d, num, hid, sf, p.going3(cond), p.dist_band(dist), tc, p.turn_of(di), p.gate_of(num, heads),
                              p.season_of(int(d[5:7])), started, p.finish_score(fin, m)))
    return out


def load_parents(jv: Path | None = None) -> dict:
    """馬 → (父, 母父)(keiba_jv.db の horses_jv。load_jv と同じ)。"""
    jv = Path(jv or JV_DB)
    if not jv.exists():
        return {}
    c = sy.ro(jv)
    try:
        return {str(h): (p.pid(s), p.pid(dd)) for h, s, dd in c.execute("SELECT horse_id, sire_id, damsire_id FROM horses_jv")}
    finally:
        c.close()


def card_rows(D: str, nk: Path | None = None) -> dict:
    """D の出馬表(keiba.db、中央の芝・ダート)。{rid: {surface, dist, track, dir, heads, horses: {馬番: 馬 or None}}}。結果は読まない。"""
    nk = Path(nk or NK_DB)
    out: dict = {}
    if not nk.exists():
        return out
    c = sy.ro(nk)
    try:
        for rid, sf, dist, tc, di, heads, num, hid in c.execute(
                "SELECT r.race_id, r.surface, r.distance_m, r.track_code, r.direction, r.head_count, e.horse_number, e.horse_id "
                "FROM races r JOIN entries e ON e.race_id = r.race_id WHERE r.date = ? AND r.surface IN ('芝', 'ダート') "
                "AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10'", (D,)):
            if num is None:
                continue
            r = out.setdefault(rid, {"surface": sf, "dist": dist, "track": tc or rid[4:6], "dir": di, "heads": heads, "horses": {}})
            r["horses"][int(num)] = str(hid) if hid else None
    finally:
        c.close()
    return out


# ---- 血統の集計(年に 1 回) -----------------------------------------------------------------------------
def ped_build(runs: list, parents: dict, lo: str, hi: str) -> dict:
    """窓 [lo, hi] の産駒の着順の点を親ごとに集める(phase275 の PedAgg)。本人を除けるよう、馬ごとの走(芝ダ・距離帯・点)を加えた順に持つ。"""
    agg = p.PedAgg()
    own: dict = {}
    keep = sorted((r for r in runs if lo <= r.date <= hi and r.hid and r.s is not None), key=lambda r: (r.date, r.rid, r.num))
    for r in keep:
        pp = [x for x in (parents.get(r.hid) or ()) if x]
        if not pp:
            continue
        for par in pp:
            agg.add(par, r.surface, r.band, r.hid, r.s)
        own.setdefault(r.hid, {"p": pp, "r": []})["r"].append([r.surface, r.band, r.s])
    return {"window": [lo, hi], "tot": [[list(k), n, t] for k, (n, t) in agg.tot.items()], "own": own, "rows": len(keep),
            "max_date": max((r.date for r in keep), default=None)}


def ped_agg(ped: dict, hids) -> "p.PedAgg":
    """集計 → PedAgg(全体の合計と、hids の馬の本人の分)。本人の分は加えたときと同じ順に PedAgg.add で作り直す。"""
    agg = p.PedAgg()
    agg.tot = {tuple(k): (int(n), float(t)) for k, n, t in ped["tot"]}
    mine = p.PedAgg()
    for hid in sorted(h for h in hids if h):
        e = (ped.get("own") or {}).get(hid)
        for sf, b, s in (e or {}).get("r", []):
            for par in e["p"]:
                mine.add(par, sf, b, hid, float(s))
    agg.own = mine.own
    return agg


def last_day(path: Path, hi: str) -> str | None:
    """hi までで一番新しい開催日(中央の芝・ダート、場 01〜10)。DB が無ければ None。"""
    if not Path(path).exists():
        return None
    c = sy.ro(path)
    try:
        return c.execute("SELECT max(date) FROM races WHERE date <= ? AND surface IN ('芝', 'ダート') "
                         "AND substr(race_id, 5, 2) BETWEEN '01' AND '10'", (hi,)).fetchone()[0]
    finally:
        c.close()


def ped_ready(hi: str, jv: Path | None = None, nk: Path | None = None) -> tuple[str | None, dict]:
    """血統の集計を作ってよいか(設計 v1.4 1.2): keiba_jv.db の「窓の終わりまでで一番新しい開催日」が keiba.db の同じ物以上。
    → (作れない理由 or None, {jv, nk})。"""
    j, n = last_day(Path(jv or JV_DB), hi), last_day(Path(nk or NK_DB), hi)
    days = {"jv_last": j, "nk_last": n}
    if j is None:
        return f"keiba_jv.db に {hi} までの開催日が無い", days
    if n is not None and j < n:
        return f"keiba_jv.db の {hi} までの最後の開催日 {j} が keiba.db の {n} より前(血統の集計の窓がそろっていない)", days
    return None, days


def ped_for(year: int, cfg: dict, log_dir: Path = LOG_DIR, save: bool = True, parents: dict | None = None,
            jv: Path | None = None, nk: Path | None = None) -> tuple[dict | None, str | None]:
    """その年の血統の集計(保存があれば読む、無ければ作る)。→ (集計, 作れない理由)。
    作るのは ped_ready が通るときだけ(keiba_jv.db の窓の終わりまでの最後の開催日が keiba.db の同じ物以上)。"""
    lo, hi = ped_window(year, cfg.get("ped_until"))
    key = (str(log_dir), year, lo, hi)
    if key in _PED:
        return _PED[key]
    path = Path(log_dir) / f"ped_{year}.json"
    if path.exists():
        raw = path.read_bytes()
        ped = json.loads(raw.decode("utf-8"))
        if ped.get("window") != [lo, hi]:
            return None, f"血統の集計の窓 {ped.get('window')} が設定 {[lo, hi]} と違う(ped_{year}.json を作り直す)"
        ped["_sha256"] = hashlib.sha256(raw).hexdigest()
        _PED[key] = (ped, None)
        return _PED[key]
    jv = Path(jv or JV_DB)
    why, days = ped_ready(hi, jv, nk)
    if why:
        return None, why
    ped = ped_build(runs_of(history_rows(lo, _next_day(hi), jv=jv, with_nk=False)), parents if parents is not None else load_parents(jv),
                    lo, hi)
    ped.update({"year": year, "ped_until": cfg.get("ped_until"), **days, "made_at": datetime.now(JST).isoformat(timespec="seconds")})
    raw = json.dumps(ped, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if save:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_bytes(raw)
        tmp.replace(path)
    ped["_sha256"] = hashlib.sha256(raw).hexdigest()
    _PED[key] = (ped, None)
    return _PED[key]


# ---- 日ごとの材料(純粋な組み立て) --------------------------------------------------------------------
def build_day(D: str, card: dict, runs: list, parents: dict, ped: dict | None, ped_why: str | None = None) -> dict:
    """D の出馬表の全馬の適性の列。馬場の列は 3 通り(going)、残りの 8 列(cols)は C0 の並びのまま。
    馬自身は own_from(D) ≤ 日付 < D の走(着順の点のある走)、血統は ped(本人を除く)。"""
    out = {"date": D, "guard": None, "own_from": own_from(D), "ped_window": (ped or {}).get("window"),
           "ped_sha": (ped or {}).get("_sha256"), "races": {}}
    if not card:
        out["guard"] = "出馬表が無い"
    elif ped is None:
        out["guard"] = f"血統の集計が無い({ped_why or '理由不明'})"
    if out["guard"]:
        return out
    lo = out["own_from"]
    hist: dict = defaultdict(list)
    for r in sorted((r for r in runs if lo <= r.date < D and r.hid and r.s is not None), key=lambda r: (r.date, r.rid, r.num)):
        hist[r.hid].append(r)
    agg = ped_agg(ped, {h for r in card.values() for h in r["horses"].values() if h})
    month = int(D[5:7])
    for rid, r in sorted(card.items()):
        band, turn = p.dist_band(r["dist"]), p.turn_of(r["dir"])
        hs = {}
        for num, hid in sorted(r["horses"].items()):
            if not hid:
                continue  # 馬の ID が無い馬は点なし(計算のときに「点の欠けた馬」)
            cur = p.CRun(rid, D, num, hid, r["surface"], None, band, r["track"] or rid[4:6], turn, p.gate_of(num, r["heads"]),
                         p.season_of(month), True, None)
            prior = hist.get(hid, [])
            own = p.own_columns(prior, cur)  # 馬場が分からない形(馬場の列 0)
            hs[str(num)] = {"hid": hid, "going": {g: p.own_columns(prior, replace(cur, going=g))[0] for g in GOINGS},
                            "cols": own[1:] + p.ped_columns(agg, parents.get(hid), cur)}
        out["races"][rid] = {"surface": r["surface"], "dist": r["dist"], "heads": r["heads"], "n_card": len(r["horses"]),
                             "no_hid": sum(1 for h in r["horses"].values() if not h), "horses": hs}
    out["counts"] = {"races": len(out["races"]), "horses": sum(len(x["horses"]) for x in out["races"].values()),
                     "no_hid": sum(x["no_hid"] for x in out["races"].values()),
                     "no_heads": sum(1 for x in out["races"].values() if not x["heads"])}
    return out


def card_sources(D: str) -> dict:
    """当日の出馬表(phase282): 保存した card を card_rows と同じ形にした物と、その sha・欠けたレース。保存が無ければ
    site_yosou3.CardNotReady。keiba.db の当日の races・entries は読まない(結果の後にしか無く、結果の入ったレースだけになる)。"""
    import site_today_card as stc

    tc = stc.saved(D)
    if tc is None:
        raise sy.CardNotReady(D)
    return {"card": stc.three_views_rows(tc), "card_sha": tc["_sha256"], "card_missing": list(tc.get("missing") or [])}


def day_sources(D: str, cfg: dict | None = None, log_dir: Path = LOG_DIR, save_ped: bool = True) -> dict:
    """当日の材料の元(読むだけ。血統の集計が無ければ作って保存する)。出馬表は card_sources(保存が無ければ CardNotReady)。"""
    src = card_sources(D)
    cfg = cfg or load_config()
    parents = load_parents()
    ped, why = ped_for(int(D[:4]), cfg, log_dir, save=save_ped, parents=parents)
    return {**src, "runs": runs_of(history_rows(own_from(D), D)), "parents": parents, "ped": ped, "ped_why": why}


def features_for(D: str, cfg: dict | None = None, now: datetime | None = None, log_dir: Path = LOG_DIR, sources=day_sources) -> dict | None:
    """保存した日ごとの材料があれば読む。無ければ、D が今日で計算してよいときだけ 1 回作り、守りを通れば保存する(site_yosou3 と同じ守り)。"""
    cfg = cfg or load_config()
    if D in _FEAT:
        return _FEAT[D]
    path = Path(log_dir) / f"feat_{D}.json"
    if path.exists():
        raw = path.read_bytes()
        f = json.loads(raw.decode("utf-8"))
        f["_sha256"] = hashlib.sha256(raw).hexdigest()
        _FEAT[D] = f
        return f
    now = now or datetime.now(JST)
    try:
        d = _date.fromisoformat(D)
    except ValueError:
        return None
    if d != now.astimezone(JST).date():  # 前の日・後の日は作らない
        _FEAT[D] = None
        return None
    why = sy.can_compute(D, now, sy.load_config(), log_dir, lock=JV_LOCK)
    if why:
        _FEAT[D] = {"date": D, "guard": f"まだ作っていない({why})", "pending": True, "races": {}}
        return _FEAT[D]
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    try:
        src = dict(sources(D, cfg, log_dir))
        marks = {k: src.pop(k) for k in sy.CARD_KEYS if k in src}
        f = {**build_day(D, **src), **marks}
    except sy.CardNotReady:  # 当日の出馬表がまだ(保存も .try もしない)
        _FEAT[D] = {"date": D, "guard": "まだ作っていない(当日の出馬表がそろっていない)", "pending": True, "races": {}}
        return _FEAT[D]
    except Exception as exc:  # noqa: BLE001 - 読めなければ出さない
        f = {"date": D, "guard": f"材料を作れない: {type(exc).__name__}", "races": {}}
    f["computed_at"] = now.astimezone(JST).isoformat(timespec="seconds")
    f["config_sha"] = cfg["_sha256"]
    if f.get("guard"):
        (Path(log_dir) / f"feat_{D}.try").write_text(f["computed_at"], encoding="utf-8")
        _FEAT[D] = f
        return f
    raw = json.dumps(f, ensure_ascii=False, sort_keys=True).encode("utf-8")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    f["_sha256"] = hashlib.sha256(raw).hexdigest()
    _FEAT[D] = f
    return f


# ---- 計算(レースごと) ------------------------------------------------------------------------------
def race_going(row: dict, nk: Path | None = None) -> tuple[str | None, str | None]:
    """(馬場 3 通り, 出どころ)。keiba.db の races.track_condition → 空なら予想のページの記録の going → どちらも無ければ (None, None)。
    計算のたびに読む(当日に変わるため、覚えておかない)。"""
    nk = Path(nk or NK_DB)
    if nk.exists() and row.get("rid"):
        c = sy.ro(nk)
        try:
            x = c.execute("SELECT track_condition FROM races WHERE race_id = ?", (row["rid"],)).fetchone()
        except sqlite3.Error:
            x = None
        finally:
            c.close()
        g = p.going3(x[0] if x else None)
        if g:
            return g, "races"
    import site_shape  # 予想のページの DATA の race(呼ぶだけ)

    g = p.going3(site_shape.replay_race(row.get("meta") or {}).get("going"))
    return (g, "page") if g else (None, None)


def yosou3_for(row: dict, cfg: dict | None = None, now: datetime | None = None, log_dir: Path | None = None) -> dict | None:
    """札に使う予想3 の結果(設計 v1.5 1.1)。画面の予想3(row["yosou3"])があればそのまま。
    予想3 の表示の前(row["yosou3"] が None で、札の start ≤ 日付 < 予想3 の start)だけ、site_yosou3.compute に start だけ替えた設定の写しを渡して
    裏で計算する。材料は site_yosou3.features_for の log_dir を data/three_views/y3/ にして渡す(data/yosou3/ には何も書かない)。
    site_yosou3.record は呼ばない。site_yosou3.py と config/yosou3.json は変えない。"""
    if row.get("yosou3") is not None:
        return row["yosou3"]
    cfg = cfg or load_config()
    D = row.get("date") or ""
    y3cfg = sy.load_config()
    if not D or D < str(cfg["start"]) or D >= str(y3cfg["start"]):
        return None
    shadow = {**y3cfg, "start": str(cfg["start"])}
    feat = sy.features_for(D, shadow, now=now, log_dir=Path(log_dir or LOG_DIR) / "y3")
    return sy.compute(row, cfg=shadow, feat=feat or {}, now=now)  # feat を None で渡すと data/yosou3/ の材料を読みに行くので {} にする


def _v2_probs(row: dict) -> dict | None:
    it = row.get("v2")
    if not it:
        return None
    try:
        pr = json.loads(it[0]["probs_json"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return pr if isinstance(pr, dict) and pr else None


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(v) else None


def compute(row: dict, cfg: dict | None = None, art: dict | None = None, feat: dict | None = None, now: datetime | None = None) -> dict | None:
    """{"ok", "why", "horses": {馬番: {hid, A, B, C, up, tag}}, "tagged", "going", "going_src", 各 sha}。
    enabled でない・始める日より前・予想3 の対象でない(row["yosou3"] が None)なら None(何も書かない)。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled"):
        return None
    D = row.get("date") or ""
    if not D or D < str(cfg["start"]) or not row.get("rid") or not row.get("yosou3"):
        return None
    y3 = row["yosou3"]
    base = {"rid": row["rid"], "config_sha": cfg["_sha256"], "ok": False}
    if not y3.get("ok"):
        return {**base, "why": f"予想3 が出ていない({y3.get('why')})"}
    probs = _v2_probs(row)
    if probs is None:
        return {**base, "why": "予想2 が無い"}
    art = art if art is not None else load_model(ROOT / cfg["model_path"])
    if art is None:
        return {**base, "why": "係数を読めない"}
    if not cfg.get("model_sha256") or art.get("_sha256") != cfg["model_sha256"]:
        return {**base, "why": "係数の sha が設定(model_sha256)と違う"}
    if art.get("fn_sha256") != fn_sha():
        return {**base, "why": "列の関数(phase275_three_views.py)の sha が係数のファイルと違う"}
    feat = feat if feat is not None else features_for(D, cfg, now=now)
    if not feat:
        return {**base, "why": "材料が無い"}
    if feat.get("guard"):
        return {**base, "why": feat["guard"]}
    race = (feat.get("races") or {}).get(row["rid"])
    if not race:
        return {**base, "why": "当日の出馬表に無いレース" if row["rid"] in (feat.get("card_missing") or ()) else "材料に無いレース"}
    going, going_src = race_going(row)
    mu, sd, coef = (np.asarray(art[k], dtype=float) for k in ("mu", "sd", "coef"))
    b0 = float(art["intercept"])
    horses, missing = {}, []
    for num, h in sorted(y3["horses"].items(), key=lambda kv: int(kv[0])):
        n, hid = int(num), h.get("hid")
        a = _num((probs.get(hid) or {}).get("top3")) if hid else None
        pp, pm = _num(h.get("p")), _num(h.get("p_mkt"))
        fh = (race.get("horses") or {}).get(str(n))
        if a is None or pp is None or pm is None or fh is None or fh.get("hid") != hid:
            missing.append(n)
            continue
        x = np.array([float(fh["going"][going]) if going else 0.0] + [float(v) for v in fh["cols"]])
        horses[n] = {"hid": hid, "A": a, "B": float(p.logit(pp) - p.logit(pm)), "C": float(((x - mu) / sd) @ coef + b0)}
    if missing:
        return {**base, "why": f"点の欠けた馬がいる(馬番 {','.join(map(str, missing))})"}
    nums = np.array(sorted(horses))
    gid = np.zeros(len(nums), dtype=int)
    top = {k: (p.ranks_in_race(np.array([horses[n][k] for n in nums]), gid, nums) <= 3) for k in PARTS}
    for i, n in enumerate(nums):
        horses[int(n)]["up"] = int(sum(bool(top[k][i]) for k in PARTS))
        horses[int(n)]["tag"] = horses[int(n)]["up"] == 3
    v2 = row["v2"]
    return {**base, "ok": True, "why": None, "horses": horses, "tagged": [n for n in sorted(horses) if horses[n]["tag"]],
            "going": going, "going_src": going_src, "model_sha": art["_sha256"], "fn_sha": art["fn_sha256"], "feat_sha": feat.get("_sha256"),
            "y3_model_sha": y3.get("model_sha"), "y3_feat_sha": y3.get("feat_sha"), "y3_odds_at": y3.get("odds_at"),
            "v2_kind": v2[1], "v2_at": sy._field(v2[0], "predicted_at")}


# ---- 記録(発走前だけ・結果なし) ----------------------------------------------------------------------
def _last_rows(path: Path) -> dict:
    """月の記録のファイルの、レースごとの最後の行。1 つの process では 1 回だけ読み、書いたときに差し替える。"""
    if path not in _LAST:
        last: dict = {}
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        x = json.loads(line)
                    except ValueError:
                        continue
                    if x.get("race_id"):
                        last[x["race_id"]] = x
        _LAST[path] = last
    return _LAST[path]


def record(row: dict, res: dict | None, now: datetime | None = None, log_dir: Path | None = None) -> bool:
    """発走前のレースだけ 1 行を追記(同じ中身なら書かない)。出せないときは値なしで理由だけの行。書いたら True。"""
    if not res or row.get("post_hoc"):
        return False
    now = now or datetime.now(JST)
    post = sy._when(row.get("post_time"))
    if post is None or now >= post:
        return False
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"], "config_sha": res["config_sha"], "ok": bool(res["ok"])}
    if res["ok"]:
        body.update({k: res[k] for k in ("going", "going_src", "model_sha", "fn_sha", "feat_sha", "y3_model_sha", "y3_feat_sha", "y3_odds_at",
                                         "v2_kind", "v2_at", "tagged")})
        body["horses"] = {str(n): {"hid": v["hid"], "A": round(v["A"], 6), "B": round(v["B"], 6), "C": round(v["C"], 6), "up": v["up"],
                                   "tag": v["tag"]} for n, v in sorted(res["horses"].items())}
    else:
        body["why"] = res["why"]
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = Path(log_dir or LOG_DIR) / f"{row['date'][:7]}.jsonl"
    last = _last_rows(path)
    if (last.get(row["rid"]) or {}).get("hash") == h:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    last[row["rid"]] = line
    return True


# ---- 見せる札(発走前 = 今の計算、発走の後 = 発走前の最後の記録。設計 v1.4 1.1) -----------------------------------
def after_post(row: dict, now: datetime | None = None) -> bool:
    """発走の後(post_hoc・発走時刻が無い・発走時刻を過ぎた)。このときは計算し直さない(呼ぶ側は compute を呼ばない)。"""
    if row.get("post_hoc"):
        return True
    post = sy._when(row.get("post_time"))
    return post is None or (now or datetime.now(JST)) >= post


def recorded(row: dict, log_dir: Path | None = None) -> dict | None:
    """そのレースの発走前の最後の記録の行(無ければ None)。"""
    if not row.get("rid") or not row.get("date"):
        return None
    return _last_rows(Path(log_dir or LOG_DIR) / f"{row['date'][:7]}.jsonl").get(row["rid"])


def shown_tags(row: dict, res: dict | None, cfg: dict | None = None, now: datetime | None = None, log_dir: Path | None = None) -> list[int]:
    """画面に見せる札の馬番。発走前 = res(今の計算の結果)の札、発走の後 = 発走前の最後の記録の札
    (記録が無い・最後が理由だけの行なら札なし。res は見ない)。enabled でない・始める日より前は札なし。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled") or (row.get("date") or "") < str(cfg["start"]):
        return []
    if after_post(row, now):
        rec = recorded(row, log_dir)
        return [int(n) for n in (rec.get("tagged") or [])] if rec and rec.get("ok") else []
    return sorted(tagged(res))


# ---- 札の言葉 ----------------------------------------------------------------------------------------
def tag_word(cfg: dict | None = None) -> str:
    return (cfg or load_config())["tag"]


def tag_note(cfg: dict | None = None) -> str:
    return (cfg or load_config())["note"]


def tagged(res: dict | None) -> set[int]:
    """札の付く馬番(計算できなければ空)。"""
    return set(res.get("tagged") or ()) if res and res.get("ok") else set()
