"""phase268 予想3(人気との差のモデル)の当日の計算・表示・発走前の記録(設計 reports/phase268_central_yosou3_design.md 1.1・1.7・1.8)。
build_site を import しない。

- 日ごとの材料: その日の最初のサイトの作り直しで 1 回作り data/yosou3/feat_<日>.json に保存(オッズは含めない)。
  守り(site_race_level と同じ): 当日だけ・計算の時間の中・jvlink.lock が無い・失敗の後 retry_min 分待つ。調教の取得の守り
  (site_train_kind.fetch_reason)か前走の相手のその後の日の守り(levels の day_guard)を通らなければ、その日は全レース「確認できない」。
- 材料は学ぶときと同じ関数(yosou3_features の static_features・assemble・market_block)。違うのは元だけ: 過去走は keiba_jv.db と
  keiba.db(同じレースは keiba_jv.db)、調教は毎日の取得(training_versions、無い日・トレセンだけ TARGET の表)。
- 作り直しのたび: 予想1 の発走前の予想のオッズ(odds_json。値の時点 odds_as_of が発走の 120 分前より古い・無ければ「オッズ待ち」)
  + 日ごとの材料 → 予想3 の 3着内の見込みと、人気から見込まれる 3着内、差 ±5pt の言葉。
- 記録 data/yosou3/<年-月>.jsonl: 発走前だけ・中身が変わったときだけ・全馬。結果は書かない。
- 予想・判定・買い目・自動投票・本命の入れ替え(R4)には使わない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import yosou3_features as yf  # noqa: E402
import yosou3_model as ym  # noqa: E402

CONFIG = ROOT / "config" / "yosou3.json"
LOG_DIR = ROOT / "data" / "yosou3"
JV_DB, NK_DB, TRAIN_DB = ROOT / "keiba_jv.db", ROOT / "keiba.db", ROOT / "keiba_training.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
JST = timezone(timedelta(hours=9))
SURFACES = ("芝", "ダート")
TRAIN_BACK = 380  # 調教を読む日数(self_diff は最速の日の 365 日前まで、最速の日は D−7 以降)
_CFG: tuple | None = None
_MODEL: dict = {}
_FEAT: dict = {}
_LAST: dict = {}


# ---- 設定・モデル ----------------------------------------------------------------------------------
def load_config(path: Path = CONFIG) -> dict:
    global _CFG
    if _CFG is None or _CFG[0] != path:
        raw = Path(path).read_bytes()
        cfg = json.loads(raw.decode("utf-8"))
        cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
        _CFG = (path, cfg)
    return _CFG[1]


def load_model(path: Path | None = None) -> dict | None:
    """書き出したモデル(読めない・列の並びが今の材料と違えば None)。1 つの process では 1 回だけ読む。"""
    import site_nar_value as snv  # 木を numpy で辿る部品(呼ぶだけ)

    p = Path(path or (ROOT / load_config()["model_path"]))
    key = str(p)
    if key not in _MODEL:
        art = None
        try:
            raw = p.read_bytes()
            a = json.loads(raw.decode("utf-8"))
            if list(a["features"]) == list(yf.FEATURES):
                a["_sha256"] = hashlib.sha256(raw).hexdigest()
                a["_trees"] = [snv._np_tree(t) for t in a["trees"]]
                art = a
        except (OSError, ValueError, KeyError, TypeError):
            art = None
        _MODEL[key] = art
    return _MODEL[key]


# ---- 読み込み(読むだけ・すぐ閉じる) -------------------------------------------------------------
def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)


def history_rows(D: str, lo: str, jv: Path = JV_DB, nk: Path = NK_DB) -> list[tuple]:
    """[lo, D) の中央の芝・ダートの出走の行(yf.build_history の形)。同じレースは keiba_jv.db の行、無いレースだけ keiba.db。"""
    out: list[tuple] = []
    jv_rids: set = set()
    if Path(jv).exists():
        c = ro(jv)
        try:
            for rid, d, cond, dist, hid, num, fin, ab, tm, passing, w in c.execute(
                    "SELECT r.race_id, r.date, r.conditions, r.distance_m, e.horse_id, e.horse_number, e.finish_position, j.abnormal, "
                    "e.time, e.passing_order, e.weight_carried FROM races r JOIN entries e ON e.race_id = r.race_id "
                    "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
                    "WHERE r.date >= ? AND r.date < ? AND r.surface IN ('芝', 'ダート')", (lo, D)):
                jv_rids.add(rid)
                out.append((rid, d, cond or "", dist, hid or None, int(num) if num is not None else 0, fin,
                            ab not in yf.NOT_STARTED, ab in yf.VALID_FINISH, tm, passing, w))
        finally:
            c.close()
    if Path(nk).exists():
        c = ro(nk)
        try:
            for rid, d, cond, dist, hid, num, fin, odds, tm, passing, w in c.execute(
                    "SELECT r.race_id, r.date, r.conditions, r.distance_m, e.horse_id, e.horse_number, e.finish_position, e.win_odds, "
                    "e.time, e.passing_order, e.weight_carried FROM races r JOIN entries e ON e.race_id = r.race_id "
                    "WHERE r.date >= ? AND r.date < ? AND r.surface IN ('芝', 'ダート') AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10'",
                    (lo, D)):
                if rid in jv_rids:
                    continue
                started = fin is not None or odds is not None
                out.append((rid, d, cond or "", dist, hid or None, int(num) if num is not None else 0, fin, started,
                            fin is not None and int(fin) > 0, tm, passing, w))
        finally:
            c.close()
    return out


def card_rows(D: str, nk: Path = NK_DB) -> dict:
    """D の出馬表(keiba.db、中央の芝・ダート)。{rid: {conditions, dist, dirt, horses: {馬番: {hid, name, sex_age, w}}}}。"""
    out: dict = {}
    if not Path(nk).exists():
        return out
    c = ro(nk)
    try:
        for rid, cond, dist, surf, num, hid, name, sa, w in c.execute(
                "SELECT r.race_id, r.conditions, r.distance_m, r.surface, e.horse_number, e.horse_id, e.horse_name, e.sex_age, e.weight_carried "
                "FROM races r JOIN entries e ON e.race_id = r.race_id WHERE r.date = ? AND r.surface IN ('芝', 'ダート') "
                "AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10'", (D,)):
            if num is None or not hid:
                continue
            r = out.setdefault(rid, {"conditions": cond or "", "dist": dist, "dirt": int(surf == "ダート"), "horses": {}})
            r["horses"][int(num)] = {"hid": str(hid), "name": name, "sex_age": sa, "w": w}
    finally:
        c.close()
    return out


def load_training_day(lo: str, hi: str, db: Path = TRAIN_DB) -> dict[str, list]:
    """h014.load_training と同じ形 [(日付, 時刻, "S"/"W", トレセン, z_f4, z_lap1, f4 があるか)](馬ごと、日付・時刻の順)。
    毎日の取得(training_versions の HC・WC、同じ鍵は最新の版)を先に、その日・トレセン・種類の版が無いときだけ TARGET の表。
    z は h014 と同じ集団(坂路 = 日・トレセン、ウッド = 日・トレセン・コース・回り)の全頭で作る。"""
    import h014_training_explore as h14
    from training import jvdata

    c = ro(db)
    try:
        v = c.execute("SELECT kind, center, date, time, horse_id, made, first_fetched_at, body FROM training_versions "
                      "WHERE kind IN ('HC', 'WC') AND date BETWEEN ? AND ?", (lo, hi)).fetchall()
        s = c.execute("SELECT date, center, time, horse_id, f4, lap1 FROM training_slope WHERE date BETWEEN ? AND ?", (lo, hi)).fetchall()
        w = c.execute("SELECT date, center, course, direction, time, horse_id, f4, lap1 FROM training_wood WHERE date BETWEEN ? AND ?",
                      (lo, hi)).fetchall()
    finally:
        c.close()
    groups: dict = defaultdict(dict)
    have: set = set()
    for kind, ce, d, t, h, made, f, body in v:
        try:
            r = jvdata.parse_hc(body) if kind == "HC" else jvdata.parse_wc(body)
        except jvdata.ParseError:
            continue
        k = "S" if kind == "HC" else "W"
        have.add((k, d, int(ce)))
        key = ("S", d, int(ce)) if k == "S" else ("W", d, int(ce), r.get("course"), r.get("direction"))
        cur = groups[key].get((t, h))
        if cur is None or (made or "", f or "") > (cur[0], cur[1]):
            groups[key][(t, h)] = (made or "", f or "", r.get("f4"), r.get("lap1"))
    for d, ce, t, h, f4, l1 in s:
        if ("S", d, int(ce)) not in have:
            groups[("S", d, int(ce))][(t, h)] = ("", "", f4, l1)
    for d, ce, co, di, t, h, f4, l1 in w:
        if ("W", d, int(ce)) not in have:
            groups[("W", d, int(ce), co, di)][(t, h)] = ("", "", f4, l1)
    by: dict = defaultdict(list)
    for key, rows in groups.items():
        items = list(rows.items())
        zf = h14.robust_z([x[1][2] for x in items])
        zl = h14.robust_z([x[1][3] for x in items])
        for ((t, h), x), a, b in zip(items, zf, zl):
            by[h].append((key[1], t, key[0], key[2], a, b, x[2] is not None))
    for h in by:
        by[h].sort()
    return dict(by)


# ---- 日ごとの材料(純粋な組み立て) --------------------------------------------------------------------
def _enc(v) -> float | None:
    return None if (v is None or (isinstance(v, float) and math.isnan(v))) else float(v)


def _dec(d: dict) -> dict:
    return {k: (yf.NAN if v is None else float(v)) for k, v in d.items()}


def build_day(D: str, card: dict, hist_rows: list, train: dict, sales: dict, origins: dict, levels: dict | None, fetch_why: str | None) -> dict:
    """D の出馬表の全馬の市場以外の列(static)。levels は site_race_level の compute / levels_for の戻り値。"""
    guard = None
    if not card:
        guard = "出馬表が無い"
    elif fetch_why:
        guard = f"調教の取得が済んでいない({fetch_why})"
    elif not levels or levels.get("day_guard"):
        guard = f"前走の相手のその後を計算できていない({(levels or {}).get('day_guard') or 'levels なし'})"
    out = {"date": D, "guard": guard, "horses": {}, "races": {}}
    if guard:
        return out
    hist = yf.build_history(hist_rows)
    lvh = levels.get("horses") or {}
    for rid, r in sorted(card.items()):
        out["races"][rid] = {"dirt": r["dirt"], "dist": r["dist"], "nums": {str(n): x["hid"] for n, x in sorted(r["horses"].items())}}
        for n, x in r["horses"].items():
            hid = x["hid"]
            st = yf.static_features(D, r["conditions"], r["dist"], x, yf.prior_runs(hist, hid, D), train.get(hid), sales.get(hid),
                                    origins.get(hid), lvh.get(hid))
            out["horses"][hid] = {k: _enc(v) for k, v in st.items()}
    out["counts"] = {"races": len(out["races"]), "horses": len(out["horses"]),
                     "level_unknown": sum(1 for h in out["horses"].values() if h.get("lv_k") is None)}
    return out


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


def can_compute(D: str, now: datetime, cfg: dict, log_dir: Path = LOG_DIR, lock: Path | None = None) -> str | None:
    if Path(lock or JV_LOCK).exists():
        return "jvlink.lock がある"
    t = now.astimezone(JST)
    lo, hi = (_hm(x) for x in cfg["compute_hours"])
    if not lo <= (t.hour, t.minute) <= hi:
        return "計算の時間の外"
    mark = Path(log_dir) / f"feat_{D}.try"
    if mark.exists():
        try:
            last = datetime.fromisoformat(mark.read_text(encoding="utf-8").strip())
            if (t - last).total_seconds() < int(cfg["retry_min"]) * 60:
                return f"前の失敗から {cfg['retry_min']} 分たっていない"
        except ValueError:
            pass
    return None


class CardNotReady(Exception):
    """当日の出馬表(phase282 の card)がまだ保存されていない。材料は作らず、.try も書かない(次の作り直しで読み直す)。"""


def card_sources(D: str) -> dict:
    """当日の出馬表(phase282): 保存した card を card_rows と同じ形にした物と、その sha・欠けたレース。
    keiba.db の当日の races・entries は読まない(結果の後にしか無く、結果の入ったレースだけになる)。"""
    import site_today_card as stc

    tc = stc.saved(D)
    if tc is None:
        raise CardNotReady(D)
    return {"card": stc.yosou3_rows(tc), "card_sha": tc["_sha256"], "card_missing": list(tc.get("missing") or [])}


def day_sources(D: str) -> dict:
    """当日の材料の元(読むだけ)。出馬表は card_sources(保存が無ければ CardNotReady)。"""
    import site_race_level as srl
    import site_train_kind as stk
    import site_unwon as su

    d = _date.fromisoformat(D)
    src = card_sources(D)
    card = src["card"]
    hist = history_rows(D, (d - timedelta(days=yf.HIST_DAYS)).isoformat())
    train = load_training_day((d - timedelta(days=TRAIN_BACK)).isoformat(), (d - timedelta(days=1)).isoformat())
    sales, _meta = su.sales_by_horse()
    conns = su.open_conns()
    try:
        origins = su.horse_origins({x["hid"] for r in card.values() for x in r["horses"].values()}, conns)
    finally:
        su.close_conns(conns)
    status, ends = stk.fetch_state()
    fetch_why = stk.fetch_reason(d, status, ends, stk.load_config())
    levels = srl.levels_for(D)
    return {**src, "hist_rows": hist, "train": train, "sales": sales, "origins": origins, "levels": levels, "fetch_why": fetch_why}


CARD_KEYS = ("card_sha", "card_missing")  # 元(sources)が返す当日の出馬表の印。build_day には渡さず feat に写す


def build_from(D: str, sources) -> dict:
    """sources(D) の当日の出馬表の印を外して build_day に渡し、印を feat に写す。"""
    src = dict(sources(D))
    marks = {k: src.pop(k) for k in CARD_KEYS if k in src}
    return {**build_day(D, **src), **marks}


def features_for(D: str, cfg: dict | None = None, now: datetime | None = None, log_dir: Path = LOG_DIR, sources=day_sources) -> dict | None:
    """保存した日ごとの材料があれば読む。無ければ、D が今日で計算してよいときだけ 1 回作り、守りを通れば保存する。"""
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
    if d != now.astimezone(JST).date():  # 前の日・後の日は作らない(保存が無ければ確認できない)
        _FEAT[D] = None
        return None
    why = can_compute(D, now, cfg, log_dir)
    if why:  # まだ作っていないだけ(時間・鍵・失敗の後の待ち)。画面は「オッズ待ち」
        _FEAT[D] = {"date": D, "guard": f"まだ作っていない({why})", "pending": True, "horses": {}, "races": {}}
        return _FEAT[D]
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    try:
        f = build_from(D, sources)
    except CardNotReady:  # 当日の出馬表がまだ(保存も .try もしない。画面は「オッズ待ち」)
        _FEAT[D] = {"date": D, "guard": "まだ作っていない(当日の出馬表がそろっていない)", "pending": True, "horses": {}, "races": {}}
        return _FEAT[D]
    except Exception as exc:  # noqa: BLE001 - 読めなければ出さない
        f = {"date": D, "guard": f"材料を作れない: {type(exc).__name__}", "horses": {}, "races": {}}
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
def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def _when(s) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None
    return t.replace(tzinfo=JST) if t.tzinfo is None else t


def compute(row: dict, cfg: dict | None = None, art: dict | None = None, feat: dict | None = None, now: datetime | None = None) -> dict | None:
    """{"ok", "why", "wait", "horses": {馬番: {hid, name, pop, odds, p_mkt, p, label}}, "marks", "odds_at", ...}。
    enabled でない・始める日より前・画面の替えの前・平地でなければ None。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled") or not row.get("main_v2") or row.get("surface") not in SURFACES:
        return None
    D = row.get("date") or ""
    if not D or D < str(cfg["start"]) or not row.get("rid"):
        return None
    rid = row["rid"]
    base = {"rid": rid, "config_sha": cfg["_sha256"], "ok": False, "wait": False}
    art = art if art is not None else load_model()
    if art is None:
        return {**base, "why": "モデルを読めない"}
    feat = feat if feat is not None else features_for(D, cfg, now=now)
    today = (now or datetime.now(JST)).astimezone(JST).date().isoformat()
    if not feat:  # 当日より前の日は材料が無ければ確認できない。当日と後の日は材料を作る前(オッズ待ち)
        return {**base, "why": cfg["wait"], "wait": True} if D >= today else {**base, "why": "材料が無い"}
    if feat.get("pending"):
        return {**base, "why": cfg["wait"], "wait": True}
    if feat.get("guard"):
        return {**base, "why": feat["guard"]}
    race = (feat.get("races") or {}).get(rid)
    if not race:
        return {**base, "why": "当日の出馬表に無いレース" if rid in (feat.get("card_missing") or ()) else "出馬表に無いレース"}
    item, src = None, None
    for key in ("a1", "v2"):
        it = row.get(key)
        if it and it[1] in ("pre", "auto") and _field(it[0], "odds_json") and _field(it[0], "probs_json"):
            item, src = it, key
            break
    post = _when(row.get("post_time"))
    odds_at = _when(_field(item[0], "odds_as_of")) if item else None
    if item is None or post is None or odds_at is None or (post - odds_at).total_seconds() / 60.0 > float(cfg["max_age_min"]):
        return {**base, "why": cfg["wait"], "wait": True}
    try:
        odds = {k: float(v) for k, v in json.loads(item[0]["odds_json"]).items() if isinstance(v, (int, float)) and v > 0}
        probs = json.loads(item[0]["probs_json"])
    except (TypeError, ValueError):
        return {**base, "why": "オッズを読めない"}
    import site_gauge  # 取消・除外の名前(目安と同じ物を呼ぶだけ)
    scr = site_gauge.scratched_names(row)
    name2hid = {(v or {}).get("name"): k for k, v in probs.items()}
    hid2num = {hid: int(n) for n, hid in race["nums"].items()}
    alive, names = {}, {}
    for name, o in odds.items():
        if name in scr:
            continue
        hid = name2hid.get(name)
        num = hid2num.get(hid) if hid else None
        if num is None or hid not in feat["horses"]:
            return {**base, "why": f"馬の対応が取れない({name})"}
        alive[num], names[num] = o, (hid, name)
    if len(alive) < yf.MIN_RUNNERS:
        return {**base, "why": f"オッズのある馬が {len(alive)} 頭"}
    nums = sorted(alive)
    mk = yf.market_block(alive, int(race["dirt"]))
    static = {n: _dec(feat["horses"][names[n][0]]) for n in nums}
    X = yf.assemble(nums, static, mk)
    st = {"logq": np.array([mk[n]["logq"] for n in nums]), "gid": np.zeros(len(nums), dtype=int),
          "n_alive": np.array([float(len(alive))]), "dirt": np.array([float(race["dirt"])]), "totals": np.array([min(3.0, len(nums))])}
    s0 = ym.base_logit(st, np.asarray(art["market"]["knots"], dtype=float), art["market"])
    pm = ym.sigmoid(s0)
    p = ym.sigmoid(ym.race_shift(s0 + ym.json_tree_sum(art, X), st["gid"], st["totals"]))
    lab = ym.labels(p, pm, float(cfg["label_pt"]))
    horses = {n: {"hid": names[n][0], "name": names[n][1], "pop": mk[n]["pop"], "odds": alive[n], "p_mkt": round(float(pm[i]), 6),
                  "p": round(float(p[i]), 6), "label": int(lab[i])} for i, n in enumerate(nums)}
    marks = [n for n, _ in sorted(horses.items(), key=lambda kv: (-kv[1]["p"], kv[0]))[:3]]
    return {**base, "ok": True, "why": None, "src": src, "odds_src": item[1], "odds_at": odds_at.isoformat(timespec="minutes"),
            "age_min": round((post - odds_at).total_seconds() / 60.0, 1), "horses": horses, "marks": marks,
            "model_sha": art.get("_sha256"), "feat_sha": feat.get("_sha256")}


# ---- 記録(発走前だけ・結果なし) ----------------------------------------------------------------------
def _last_hashes(path: Path) -> dict:
    if path not in _LAST:
        last: dict = {}
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        x = json.loads(line)
                    except ValueError:
                        continue
                    last[x.get("race_id")] = x.get("hash")
        _LAST[path] = last
    return _LAST[path]


def record(row: dict, res: dict | None, now: datetime | None = None, log_dir: Path | None = None) -> bool:
    """計算できた発走前のレースだけ 1 行を追記(同じ中身なら書かない)。書いたら True。"""
    if not res or not res.get("ok") or row.get("post_hoc"):
        return False
    a1, v2 = row.get("a1"), row.get("v2")
    if not ((a1 and a1[1] in ("pre", "auto")) or (v2 and v2[1] in ("pre", "auto"))):
        return False
    now = now or datetime.now(JST)
    post = _when(row.get("post_time"))
    if post is None or now >= post:
        return False
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"], "odds_at": res["odds_at"], "odds_src": res["odds_src"],
            "src": res["src"], "model_sha": res["model_sha"], "feat_sha": res["feat_sha"], "config_sha": res["config_sha"], "marks": res["marks"],
            "horses": {str(n): {f: v[f] for f in ("hid", "pop", "odds", "p_mkt", "p", "label")} for n, v in sorted(res["horses"].items())}}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = Path(log_dir or LOG_DIR) / f"{row['date'][:7]}.jsonl"
    last = _last_hashes(path)
    if last.get(row["rid"]) == h:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[row["rid"]] = h
    return True


# ---- 表示 ----------------------------------------------------------------------------------------
MARKS = ("◎", "○", "▲")


def label_word(label: int, cfg: dict | None = None) -> str:
    cfg = cfg or load_config()
    return cfg["words"]["up" if label > 0 else ("down" if label < 0 else "flat")]


def label_tag(label: int, esc, cfg: dict | None = None) -> str:
    if not label:
        return ""
    return f" <span class='tag {'blue' if label > 0 else 'warn'}'>{esc(label_word(label, cfg))}</span>"


def ordered(res: dict) -> list[tuple[int, dict]]:
    """見込みの高い順(同じなら馬番の順)。"""
    return sorted(res["horses"].items(), key=lambda kv: (-kv[1]["p"], kv[0]))


def summary_html(res: dict | None, esc, chip, cfg: dict | None = None) -> str:
    """タブの上の欄: ◎○▲・言葉の当たった馬・説明。作れなければ理由。chip(num) = 馬番の箱の HTML(呼ぶ側の部品)。"""
    cfg = cfg or load_config()
    head = f"<section class='info' style='margin-top:14px'><h3>{esc(cfg['head'])}</h3>"
    if not res:
        return ""
    if not res.get("ok"):
        msg = res["why"] if res.get("wait") else f"{cfg['unknown']}({res.get('why')})"
        return f"{head}<p>{esc(msg)}</p><p class='note'>{esc(cfg['note'])}</p></section>"
    hs = res["horses"]
    marks = " ".join(f"{MARKS[i]} {chip(n)} {esc(hs[n]['name'] or '')}" for i, n in enumerate(res["marks"]))
    lines = []
    for lab in (1, -1):
        xs = [n for n, v in ordered(res) if v["label"] == lab]
        if xs:
            items = "、".join(f"{chip(n)} {esc(hs[n]['name'] or '')}" for n in xs)
            lines.append(f"<p>{label_tag(lab, esc, cfg).strip()} {items}</p>")
    at = (res.get("odds_at") or "")[11:16]
    return (f"{head}<p>{marks}</p>{''.join(lines)}"
            f"<p class='note'>{esc(cfg['note'])}{esc(cfg['odds_time'].format(t=at)) if at else ''}</p></section>")
