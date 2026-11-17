"""phase255 「人気ほど来ない: 前走は弱い相手に勝っただけ」と「人気のわりに来そう: 前走の相手がその後よく走っている」の札(表示だけ)と
発走前の記録(設計 reports/phase255_race_level_tags_design.md)。

- レースのレベル s(phase253 と同じ式・同じ範囲): 前走 P = その日 D より前の中央の芝・ダートの最後の出走(取消・競走除外・発走除外を除く、
  365 日以内)。P の相手(自分以外の出走馬)の、P の翌日〜D−1 の中央の芝・ダートの次の 1〜3 走で (3着内 − Σ min(3, n)/n) ÷ (K + 10)。
  競走中止・失格は 3着外の 1 走。K < 5 は測れない。境は phase253 の run.json の三分位(前走からの日数の層ごと)を config に写した物。
- 札 1(weak_win): 人気 1〜3・P が 1 着・弱い。札 2(strong_opp): 人気 4〜7・強い。人気は印の info の pop(表示する予想のオッズの人気)。
- s は日ごとに 1 回だけ計算して data/race_level/levels_<D>.json に保存する(3 つの DB とも journal_mode が delete で、読む間は書く側が待つ)。
  元は keiba_jv.db(同じレースはこちら)と keiba.db。日付の範囲の行だけ fetchall してすぐ閉じる。jvlink.lock がある間・計算の時間の外・
  失敗の後 retry_min 分は計算しない(その間は札なし)。
- 記録: data/race_level/YYYY-MM.jsonl に追記だけ(発走前の pre・auto だけ、内容が前の行と違うときだけ)。結果は書かない。
- 予想・判定・買い目・自動投票・本命の入れ替え(R4)には使わない。札の対象のレースの着順・払戻は読まない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "race_level.json"
LOG_DIR = ROOT / "data" / "race_level"
JV_DB, NK_DB = ROOT / "keiba_jv.db", ROOT / "keiba.db"
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
JST = timezone(timedelta(hours=9))
NOT_STARTED = ("取消", "競走除外", "発走除外")
VALID_FINISH = (None, "降着", "再騎乗")  # phase214 と同じ: この印の行だけ着順を使う(中止・失格は 3着外の 1 走)
GAPS = (("<35", 0, 34), ("35-84", 35, 84), ("85+", 85, 10 ** 6))
LEVELS, NA = ("弱い", "中", "強い"), "測れない"
TAGS = ("weak_win", "strong_opp")
LEVEL_FIELDS = ("prev_rid", "prev_date", "prev_fin", "days", "gap", "K", "T", "E3", "s", "level")
RECORD_FIELDS = ("num", "pop", "odds", *LEVEL_FIELDS, "guard", "why", "tag", "show", "fade", "handicap")
_CFG: tuple | None = None
_LEVELS: dict = {}
_LAST: dict = {}


# ---- 定義(テストあり) --------------------------------------------------------------------------
def gap_of(days: int) -> str:
    for name, lo, hi in GAPS:
        if lo <= days <= hi:
            return name
    raise ValueError(days)


def level_of(s: float, edges) -> str:
    """s ≤ 下の境 = 弱い、s > 上の境 = 強い(phase253 の三分位と同じ向き)。"""
    return "弱い" if s <= edges[0] else ("中" if s <= edges[1] else "強い")


def judge(pop, lv: dict | None, cfg: dict) -> dict:
    """{"tag": 札の名前か None, "show": 出すか}。lv は守りが ok の馬の levels の行(それ以外は None)。"""
    if pop is None or lv is None or lv.get("level") not in LEVELS:
        return {"tag": None, "show": False}
    p = int(pop)
    a0, a1 = (int(x) for x in cfg["pop"]["weak_win"])
    b0, b1 = (int(x) for x in cfg["pop"]["strong_opp"])
    if a0 <= p <= a1 and lv.get("prev_fin") == 1 and lv["level"] == "弱い":
        return {"tag": "weak_win", "show": True}
    if b0 <= p <= b1 and lv["level"] == "強い":
        return {"tag": "strong_opp", "show": True}
    return {"tag": None, "show": False}


# ---- 読み込み(読むだけ・すぐ閉じる) ---------------------------------------------------------------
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


def fetch_rows(D: str, lo: str, sources=("jv", "nk"), jv: Path = JV_DB, nk: Path = NK_DB) -> dict:
    """[lo, D) の中央の芝・ダートの出走の行と、D の出馬表(keiba.db)。DB ごとに 1 度だけ fetchall してすぐ閉じる。"""
    out: dict = {"jv": [], "nk": [], "open_sec": {}}
    if "jv" in sources and Path(jv).exists():
        t0 = time.perf_counter()
        c = ro(jv)
        try:
            out["jv"] = c.execute(
                "SELECT r.race_id, r.date, e.horse_id, e.horse_number, e.finish_position, j.abnormal FROM races r "
                "JOIN entries e ON e.race_id = r.race_id JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number "
                "WHERE r.date >= ? AND r.date < ? AND r.surface IN ('芝', 'ダート')", (lo, D)).fetchall()
        finally:
            c.close()
        out["open_sec"]["jv"] = round(time.perf_counter() - t0, 3)
    if "nk" in sources and Path(nk).exists():
        t0 = time.perf_counter()
        c = ro(nk)
        try:
            out["nk"] = c.execute(
                "SELECT r.race_id, r.date, e.horse_id, e.horse_number, e.finish_position, e.win_odds FROM races r "
                "JOIN entries e ON e.race_id = r.race_id WHERE r.date >= ? AND r.date <= ? AND r.surface IN ('芝', 'ダート') "
                "AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10'", (lo, D)).fetchall()
        finally:
            c.close()
        out["open_sec"]["nk"] = round(time.perf_counter() - t0, 3)
    return out


def build(rows: dict, D: str) -> dict:
    """行から {field: レース → [(馬, 馬番, 着順)], heads, dates, done(結果のあるレース), starts: 馬 → [(日, レース, 着順)], cards}。
    同じレースは keiba_jv.db の行を使い、馬 1 頭は 1 日 1 走まで(先に入った方)。keiba.db の出走は着順かオッズのある馬。"""
    field: dict = {}
    dates: dict = {}
    jv_rids = set()
    for rid, d, hid, num, fin, ab in rows.get("jv") or []:
        jv_rids.add(rid)
        dates[rid] = d
        if ab in NOT_STARTED:
            continue
        f = int(fin) if (ab in VALID_FINISH and fin and int(fin) > 0) else None
        field.setdefault(rid, []).append((hid or None, int(num) if num is not None else None, f))
    cards = set()
    for rid, d, hid, num, fin, odds in rows.get("nk") or []:
        if d >= D:
            if d == D and hid:
                cards.add(hid)
            continue
        if rid in jv_rids:
            continue
        dates[rid] = d
        if fin is None and odds is None:  # 取消・除外(出走していない)
            continue
        f = int(fin) if (fin and int(fin) > 0) else None
        field.setdefault(rid, []).append((hid or None, int(num) if num is not None else None, f))
    done = {rid for rid, lst in field.items() if any(f is not None for _h, _n, f in lst)}
    heads = {rid: len(lst) for rid, lst in field.items()}
    starts: dict = {}
    seen = set()
    for rid in sorted(field, key=lambda r: (dates[r], r not in jv_rids, r)):
        for hid, _num, f in field[rid]:
            if not hid or (hid, dates[rid]) in seen:
                continue
            seen.add((hid, dates[rid]))
            starts.setdefault(hid, []).append((dates[rid], rid, f))
    for lst in starts.values():
        lst.sort()
    return {"field": field, "heads": heads, "dates": dates, "done": done, "starts": starts, "cards": cards}


def horse_level(hid: str, D: str, b: dict, cfg: dict) -> dict:
    """1 頭の前走とレベル。守り: 相手の次の 1〜3 走に結果の無いレースがあれば unknown。"""
    out = {f: None for f in LEVEL_FIELDS}
    out.update({"K": 0, "T": 0, "E3": 0.0, "level": NA, "guard": "ok", "why": None})
    prior = [x for x in b["starts"].get(hid, []) if x[0] < D]
    dd = _date.fromisoformat(D)
    if not prior or (dd - _date.fromisoformat(prior[-1][0])).days > int(cfg["max_days"]):
        out["why"] = "前走なし(365 日以内の中央の平地)"
        return out
    pd_, prid, pfin = prior[-1]
    days = (dd - _date.fromisoformat(pd_)).days
    out.update({"prev_rid": prid, "prev_date": pd_, "prev_fin": pfin, "days": days, "gap": gap_of(days)})
    K = T = 0
    E3 = 0.0
    missing = 0
    for ohid, _num, _f in b["field"].get(prid, []):
        if ohid is None or ohid == hid:
            continue
        runs = [x for x in b["starts"].get(ohid, []) if pd_ < x[0] < D][:int(cfg["next_runs"])]
        for _d, rid2, f2 in runs:
            if rid2 not in b["done"]:
                missing += 1
            n = b["heads"].get(rid2) or 1
            K += 1
            E3 += min(3, n) / n
            T += int(f2 is not None and f2 <= 3)
    out.update({"K": K, "T": T, "E3": round(E3, 6)})
    if missing:
        out.update({"guard": "unknown", "why": f"相手の走 {missing} 本の結果なし"})
        return out
    if K < int(cfg["min_k"]):
        out["why"] = f"相手の走 {K} < {cfg['min_k']}"
        return out
    s = (T - E3) / (K + float(cfg["k0"]))
    out.update({"s": round(s, 6), "level": level_of(s, cfg["edges"][out["gap"]])})
    return out


def compute(D: str, rows: dict, cfg: dict, cards=None) -> dict:
    """日 D の levels。cards を渡さなければ keiba.db の D の出馬表の馬。前の開催日の結果が day_done_share に届かなければ day_guard。"""
    b = build(rows, D)
    hids = sorted(set(cards) if cards is not None else b["cards"])
    before = sorted({d for d in b["dates"].values() if d < D})
    day_guard = None
    last_day = before[-1] if before else None
    if last_day is None:
        day_guard = "前の開催日が見えない"
    else:
        rids = [r for r, d in b["dates"].items() if d == last_day]
        share = sum(1 for r in rids if r in b["done"]) / len(rids)
        if share < float(cfg["day_done_share"]):
            day_guard = f"前の開催日 {last_day} の結果がそろっていない({share:.0%})"
    horses = {h: horse_level(h, D, b, cfg) for h in hids}
    if day_guard:
        for v in horses.values():
            v.update({"guard": "unknown", "why": day_guard})
    return {"date": D, "last_day": last_day, "day_guard": day_guard, "config_sha": cfg.get("_sha256"),
            "edges_source": cfg.get("edges_source"), "open_sec": rows.get("open_sec"), "rows": {k: len(rows.get(k) or []) for k in ("jv", "nk")},
            "horses": horses}


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    return int(h), int(m)


def can_compute(D: str, now: datetime, cfg: dict, log_dir: Path = LOG_DIR, lock: Path = JV_LOCK) -> str | None:
    """計算してよければ None、だめなら理由。"""
    if lock.exists():
        return "jvlink.lock がある"
    t = now.astimezone(JST)
    lo, hi = (_hm(x) for x in cfg["compute_hours"])
    if not lo <= (t.hour, t.minute) <= hi:
        return "計算の時間の外"
    mark = Path(log_dir) / f"levels_{D}.try"
    if mark.exists():
        try:
            last = datetime.fromisoformat(mark.read_text(encoding="utf-8").strip())
            if (t - last).total_seconds() < int(cfg["retry_min"]) * 60:
                return f"前の失敗から {cfg['retry_min']} 分たっていない"
        except ValueError:
            pass
    return None


def levels_for(D: str, cfg: dict | None = None, now: datetime | None = None, log_dir: Path = LOG_DIR,
               jv: Path = JV_DB, nk: Path = NK_DB, lock: Path = JV_LOCK) -> dict | None:
    """保存した levels があれば読む。無ければ、D が今日で計算してよく、当日の出馬表(site_today_card、phase282)が保存されて
    いるときだけ、その平地の馬で 1 回計算し、前の開催日の結果がそろっていれば保存する(card_sha・card_missing 入り)。"""
    cfg = cfg or load_config()
    if D in _LEVELS:
        return _LEVELS[D]
    path = Path(log_dir) / f"levels_{D}.json"
    if path.exists():
        raw = path.read_bytes()
        lv = json.loads(raw.decode("utf-8"))
        lv["_sha256"] = hashlib.sha256(raw).hexdigest()
        _LEVELS[D] = lv
        return lv
    now = now or datetime.now(JST)
    today = now.astimezone(JST).date()
    try:
        d = _date.fromisoformat(D)
    except ValueError:
        return None
    if d != today:  # 前の日に作ると出馬表がそろう前に保存しかねないので、当日だけ
        _LEVELS[D] = None
        return None
    why = can_compute(D, now, cfg, log_dir, lock)
    if why:
        _LEVELS[D] = {"date": D, "day_guard": f"まだ計算していない({why})", "horses": {}}
        return _LEVELS[D]
    import site_today_card as stc  # phase282: 当日の出馬表は朝に保存した card(keiba.db の当日の行は結果の後にしか無い)

    tc = stc.saved(D, now=now)
    if tc is None:  # 保存も .try もしない(次の作り直しで読み直す)
        _LEVELS[D] = {"date": D, "day_guard": "まだ計算していない(当日の出馬表がそろっていない)", "horses": {}}
        return _LEVELS[D]
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    lo = (d - timedelta(days=int(cfg["max_days"]))).isoformat()
    try:
        lv = compute(D, fetch_rows(D, lo, jv=jv, nk=nk), cfg, cards=stc.flat_hids(tc))
    except Exception as exc:  # noqa: BLE001 - 読めなければ札なし(守り c)
        lv = {"date": D, "day_guard": f"DB を読めない: {type(exc).__name__}", "horses": {}}
    lv["card_sha"], lv["card_missing"] = tc["_sha256"], list(tc.get("missing") or [])
    lv["computed_at"] = now.astimezone(JST).isoformat(timespec="seconds")
    if lv.get("day_guard"):
        (Path(log_dir) / f"levels_{D}.try").write_text(lv["computed_at"], encoding="utf-8")
        _LEVELS[D] = lv
        return lv
    raw = json.dumps(lv, ensure_ascii=False, sort_keys=True).encode("utf-8")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)
    lv["_sha256"] = hashlib.sha256(raw).hexdigest()
    _LEVELS[D] = lv
    return lv


# ---- 判定(レースごと) --------------------------------------------------------------------------
def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def central(row: dict, cfg: dict | None = None, levels: dict | None = None, now: datetime | None = None) -> dict | None:
    """{"by_key": {馬キー(horse_id): entry}, "src", "config_sha", "levels_sha", "levels_at"}。enabled でない・start より前・
    平地でない・印の info が無ければ None。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled") or row.get("surface") not in ("芝", "ダート"):
        return None
    sig = row.get("signals")
    if not sig or not sig.get("info") or not row.get("rid") or not row.get("date") or str(row["date"]) < str(cfg["start"]):
        return None
    lv_all = levels if levels is not None else levels_for(row["date"], cfg, now=now)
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
    fade = row.get("fade") or {}
    hcap = (row.get("handicap_up") or {}).get("by_key") or {}
    out = {}
    for k, info in sig["info"].items():
        pop = info.get("pop")
        h = (lv_all or {}).get("horses", {}).get(k) if lv_all else None
        if not lv_all:
            guard, why = "unknown", "levels なし"
        elif lv_all.get("day_guard"):
            guard, why = "unknown", lv_all["day_guard"]
        elif h is None:
            guard, why = "unknown", ("当日の出馬表に無いレース" if row["rid"] in (lv_all.get("card_missing") or ()) else "levels に無い馬")
        else:
            guard, why = h.get("guard"), h.get("why")
        j = judge(pop, h if guard == "ok" else None, cfg)
        name = (probs.get(k) or {}).get("name")
        odds = odds_by_name.get(name) if name else None
        en = {"num": info.get("num"), "pop": pop, "odds": float(odds) if isinstance(odds, (int, float)) else None,
              **{f: (h or {}).get(f) for f in LEVEL_FIELDS}, "guard": guard, "why": why, **j,
              "fade": bool((fade.get(k) or {}).get("fade")), "handicap": bool((hcap.get(k) or {}).get("show"))}
        if j["show"]:
            en["label"], en["note"] = cfg["labels"][j["tag"]], cfg["notes"][j["tag"]]
        out[k] = en
    return {"by_key": out, "src": sig.get("src"), "config_sha": cfg["_sha256"],
            "levels_sha": (lv_all or {}).get("_sha256"), "levels_at": (lv_all or {}).get("computed_at")}


# ---- 表示 ----------------------------------------------------------------------------------------
def tag_html(en: dict | None, esc) -> str:
    if not en or not en.get("show"):
        return ""
    cls = "warn" if en.get("tag") == "weak_win" else "blue"
    return f"<span class='tag {cls}' title='{esc(en.get('note') or '')}'>{esc(en['label'])}</span>"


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
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"],
            "predicted_at": _field(a1[0], "predicted_at"), "odds_as_of": _field(a1[0], "odds_as_of"), "src": res.get("src"),
            "config_sha": res.get("config_sha"), "levels_sha": res.get("levels_sha"), "levels_at": res.get("levels_at"),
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
