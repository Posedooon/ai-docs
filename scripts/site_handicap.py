"""phase238 ハンデを重くされた人気馬の札(表示だけ)と発走前の記録(設計 reports/phase238_handicap_up_tag_design.md)。

- 対象: 中央の平地のハンデ戦で、表示の時点の人気(印の info の pop。phase233 と同じ)が 1〜3 番人気、
  かつ前走もハンデ戦で、今回の斤量が前走より重い馬。元は phase237(2021〜24 の中央で 140 頭、3着内 −12pt・複勝 61%)。
- 前走 = その日より前の中央の芝・ダートの最後の出走(取消・除外を除く)で 365 日以内。keiba_jv.db と keiba.db・keiba_hist.db から。
- 文言と on/off は config/handicap_up.json。enabled が false なら何もしない(表示も記録もしない)。
- 記録: data/handicap_up/YYYY-MM.jsonl に追記だけ(発走前の pre・auto だけ、内容が前の行と違うときだけ)。結果は書かない。
- 予想・判定・買い目・本命の入れ替え(R4)には使わない。着順・払戻は読まない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
CONFIG = ROOT / "config" / "handicap_up.json"
LOG_DIR = ROOT / "data" / "handicap_up"
JV_DB, NK_DB, HIST_DB = ROOT / "keiba_jv.db", ROOT / "keiba.db", ROOT / "keiba_hist.db"
SURFACES = ("芝", "ダート")
NOT_STARTED = ("取消", "競走除外", "発走除外")
RECORD_FIELDS = ("num", "pop", "odds", "w_now", "w_prev", "prev_date", "prev_rid", "prev_handicap", "d_kg", "show")
_CFG: tuple | None = None
_LAST: dict = {}


# ---- 定義(テストあり) --------------------------------------------------------------------------
def is_handicap(conditions: str | None, surface: str | None) -> bool:
    return surface in SURFACES and "ハンデ" in unicodedata.normalize("NFKC", conditions or "")


def judge(pop: int | None, w_now: float | None, prev: dict | None, cfg: dict) -> dict:
    """札を出すか。prev = {"date", "rid", "w", "handicap"} か None。"""
    d = None
    if w_now is not None and prev is not None and prev.get("w") is not None:
        d = round(float(w_now) - float(prev["w"]), 1)
    show = (pop is not None and int(cfg["min_pop"]) <= pop <= int(cfg["max_pop"]) and prev is not None and bool(prev.get("handicap"))
            and d is not None and d > 0)
    return {"d_kg": d, "show": show}


def label_of(en: dict, cfg: dict) -> str:
    return cfg["label"].format(d=f"{en['d_kg']:g}")


# ---- 読み込み(読むだけ) ------------------------------------------------------------------------
def load_config(path: Path = CONFIG) -> dict:
    global _CFG
    if _CFG is None or _CFG[0] != path:
        raw = path.read_bytes()
        cfg = json.loads(raw.decode("utf-8"))
        cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
        _CFG = (path, cfg)
    return _CFG[1]


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)


def open_conns(jv: Path = JV_DB, nk: Path = NK_DB, hist: Path = HIST_DB) -> dict:
    return {"jv": ro(jv) if jv.exists() else None, "nk": [ro(p) for p in (nk, hist) if p.exists()]}


def close_conns(conns: dict) -> None:
    for c in [conns.get("jv")] + list(conns.get("nk") or []):
        if c is not None:
            c.close()


def _q(n: int) -> str:
    return ",".join("?" * n)


def race_conditions(rid: str, conns: dict) -> str | None:
    for c in conns.get("nk") or []:
        r = c.execute("SELECT conditions FROM races WHERE race_id = ?", (rid,)).fetchone()
        if r and r[0]:
            return r[0]
    return None


def current_weights(rid: str, conns: dict, date: str | None = None, now: datetime | None = None) -> dict[str, float]:
    """今回の斤量(horse_id → kg)。行の日が今日なら当日の出馬表(phase282 の card。保存の前はその場で作った card)、
    無い馬は keiba.db(出馬表)、さらに無い馬は keiba_jv.db。"""
    out: dict[str, float] = {}
    if date and date == (now or datetime.now().astimezone()).astimezone(JST).date().isoformat():
        import site_today_card as stc  # keiba.db の当日の出馬表は結果の後にしか無い

        out.update(stc.weights(stc.card(date, now=now), rid))
    for c in conns.get("nk") or []:
        for h, w in c.execute("SELECT horse_id, weight_carried FROM entries WHERE race_id = ?", (rid,)):
            if h and w is not None and h not in out:
                out[h] = float(w)
    jv = conns.get("jv")
    if jv is not None:
        for h, w in jv.execute("SELECT horse_id, weight_carried FROM entries WHERE race_id = ?", (rid,)):
            if h and w is not None and h not in out:
                out[h] = float(w)
    return out


def last_runs(hids, date: str, conns: dict, max_days: int) -> dict[str, dict]:
    """馬 → 前走 {"date", "rid", "w", "handicap"}(その日より前・max_days 日以内の中央の芝・ダートの最後の出走)。"""
    ids = sorted({h for h in hids if h})
    if not ids:
        return {}
    lo = (_date.fromisoformat(date) - timedelta(days=max_days)).isoformat()
    cand: dict[str, dict] = {}

    def keep(h, d, rid, w, hand):
        cur = cand.get(h)
        if cur is None or (d, rid) > (cur["date"], cur["rid"]):
            cand[h] = {"date": d, "rid": rid, "w": float(w) if w is not None else None, "handicap": bool(hand)}

    jv = conns.get("jv")
    if jv is not None:
        q = (f"SELECT j.horse_id, r.date, r.race_id, e.weight_carried, rj.weight_code FROM entries_jv j "
             "JOIN races r ON r.race_id = j.race_id JOIN races_jv rj ON rj.race_id = j.race_id "
             "JOIN entries e ON e.race_id = j.race_id AND e.horse_number = j.horse_number "
             f"WHERE j.horse_id IN ({_q(len(ids))}) AND r.date < ? AND r.date >= ? AND r.surface IN ('芝', 'ダート') "
             f"AND (j.abnormal IS NULL OR j.abnormal NOT IN ({_q(len(NOT_STARTED))}))")
        for h, d, rid, w, wc in jv.execute(q, (*ids, date, lo, *NOT_STARTED)):
            keep(h, d, rid, w, (wc or "").strip() == "1")
    for c in conns.get("nk") or []:
        q = (f"SELECT e.horse_id, r.date, r.race_id, e.weight_carried, r.conditions FROM entries e JOIN races r ON r.race_id = e.race_id "
             f"WHERE e.horse_id IN ({_q(len(ids))}) AND r.date < ? AND r.date >= ? AND r.surface IN ('芝', 'ダート') "
             "AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10' AND (e.finish_position IS NOT NULL OR e.win_odds IS NOT NULL)")
        for h, d, rid, w, cond in c.execute(q, (*ids, date, lo)):
            keep(h, d, rid, w, "ハンデ" in unicodedata.normalize("NFKC", cond or ""))
    return cand


# ---- 判定(レースごと) --------------------------------------------------------------------------
def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def central(row: dict, cfg: dict | None = None, conns: dict | None = None, now: datetime | None = None) -> dict | None:
    """{"by_key": {馬キー(horse_id): entry}, "src", "config_sha"}。ハンデ戦でない・enabled でない・人気が無ければ None。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled"):
        return None
    sig = row.get("signals")
    if not sig or not sig.get("info") or not row.get("rid") or not row.get("date"):
        return None
    m = row.get("meta") or {}
    own = conns is None
    conns = conns if conns is not None else open_conns()
    try:
        cond = m.get("conditions")
        if not is_handicap(cond, row.get("surface")) and not is_handicap(race_conditions(row["rid"], conns), row.get("surface")):
            return None
        hids = [k for k in sig["info"] if k]
        w_now = current_weights(row["rid"], conns, row["date"], now)
        prev = last_runs(hids, row["date"], conns, int(cfg["max_days"]))
    finally:
        if own:
            close_conns(conns)
    a1 = row.get("a1")
    p = a1[0] if a1 else None
    try:
        probs = json.loads(_field(p, "probs_json")) if _field(p, "probs_json") else {}
    except (TypeError, ValueError):
        probs = {}
    try:
        odds_by_name = json.loads(_field(p, "odds_json")) if (a1 and a1[1] in ("pre", "auto") and _field(p, "odds_json")) else {}
    except (TypeError, ValueError):
        odds_by_name = {}
    out = {}
    for k, info in sig["info"].items():
        pv, pop = prev.get(k), info.get("pop")
        j = judge(pop, w_now.get(k), pv, cfg)
        name = (probs.get(k) or {}).get("name")
        odds = odds_by_name.get(name) if name else None
        out[k] = {"num": info.get("num"), "pop": pop, "odds": float(odds) if isinstance(odds, (int, float)) else None,
                  "w_now": w_now.get(k), "w_prev": pv["w"] if pv else None, "prev_date": pv["date"] if pv else None,
                  "prev_rid": pv["rid"] if pv else None, "prev_handicap": pv["handicap"] if pv else None, **j}
        if j["show"]:
            out[k]["label"] = label_of(out[k], cfg)
    return {"by_key": out, "src": sig.get("src"), "config_sha": cfg["_sha256"], "note": cfg["note"]}


# ---- 表示 ----------------------------------------------------------------------------------------
def tag_html(en: dict | None, esc, note: str) -> str:
    if not en or not en.get("show"):
        return ""
    return f"<span class='tag warn' title='{esc(note)}'>{esc(en['label'])}</span>"


# ---- 記録(発走前だけ・結果なし) ------------------------------------------------------------------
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


def record(row: dict, res: dict | None, now: datetime | None = None, log_dir: Path = LOG_DIR) -> bool:
    """発走前の pre・auto の予想のときだけ 1 行を追記(同じレースで内容が前の行と同じなら書かない)。書いたら True。結果は書かない。"""
    if not res or row.get("post_hoc") or not row.get("post_time"):
        return False
    a1 = row.get("a1")
    if not a1 or a1[1] not in ("pre", "auto"):
        return False
    now = now or datetime.now().astimezone()
    try:
        post = datetime.fromisoformat(row["post_time"])
    except (TypeError, ValueError):
        return False
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    if now >= post:
        return False
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"], "predicted_at": _field(a1[0], "predicted_at"),
            "odds_as_of": _field(a1[0], "odds_as_of"), "src": res.get("src"), "config_sha": res.get("config_sha"),
            "horses": {k: {f: v.get(f) for f in RECORD_FIELDS} for k, v in sorted(res["by_key"].items())}}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = Path(log_dir) / f"{row['date'][:7]}.jsonl"
    last = _last_hashes(path)
    if last.get(row["rid"]) == h:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[row["rid"]] = h
    return True
