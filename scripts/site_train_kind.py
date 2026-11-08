"""phase252 「人気ほど来ない: 調教が坂路だけ・ウッドだけ」の札(表示だけ)と発走前の記録(設計 reports/phase252_train_kind_tag_design.md)。

- 対象: 中央の芝 1401〜2200m で、表示の時点の人気(印の info の pop = 表示する予想のオッズの人気)が 1〜3。レースの日 D の
  14 日前〜前日の、時計の取れた(4F がある)坂路(HC)とウッド(WC)の本数で形を決める。坂路だけ・ウッドだけが札。
  元は 2026-11-09 の記述(reports/phase49_logs/training_distance_pop_2026-11-09.py)。
- 調教の元は keiba_training.db の training_versions(毎日の取得、同じ鍵は最新の版)と、その日・トレセン・種類に毎日の取得の行が
  無いときだけ training_slope・training_wood(TARGET)。DB は 1 回の作り直しで 1 度、fetchall してすぐ閉じる(取り込みの鍵を邪魔しない)。
- 欠けの守り: (a) 毎日の取得の status.json が stopped でない、(b) SLOP・WOOD とも D より前の最後の終わりの記録が成功で D−1 の 18:00 以降、
  (c) 馬のトレセンごとに 14 日のうち開いた日(坂路の行 ≥ 100)が 12 日以上で、その日すべてにウッドの行 ≥ 10。満たさなければ unknown。
- 記録: data/train_kind/YYYY-MM.jsonl に追記だけ(発走前の pre・auto だけ、内容が前の行と違うときだけ)。結果は書かない。
- 予想・判定・買い目・自動投票・本命の入れ替え(R4)には使わない。着順・払戻は読まない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import jvdata  # noqa: E402

CONFIG = ROOT / "config" / "train_kind.json"
LOG_DIR = ROOT / "data" / "train_kind"
TRAIN_DB = ROOT / "keiba_training.db"
DAILY_DIR = ROOT / "data" / "raw" / "jravan" / "daily"
JST = timezone(timedelta(hours=9))
SPECS = ("SLOP", "WOOD")
OK_CLASSES = ("ok", "no_data")
KINDS = ("坂路だけ", "ウッドだけ")
RECORD_FIELDS = ("num", "pop", "odds", "n_slope", "n_wood", "centers", "guard", "why", "kind", "show", "fade", "handicap")
_CFG: tuple | None = None
_TRAIN: dict | None = None
_LAST: dict = {}


# ---- 定義(テストあり) --------------------------------------------------------------------------
def kind_of(n_slope: int, n_wood: int) -> str:
    if n_slope and n_wood:
        return "両方"
    if n_slope:
        return "坂路だけ"
    if n_wood:
        return "ウッドだけ"
    return "記録なし"


def window(D: _date, days: int) -> list[str]:
    """D の days 日前〜前日の日付(古い順)。"""
    return [(D - timedelta(days=i)).isoformat() for i in range(days, 0, -1)]


def center_reason(day_rows: dict, center: int, D: _date, cfg: dict) -> str | None:
    """(c) そのトレセンの 14 日が数えられるか。数えられなければ理由。"""
    days = window(D, int(cfg["days"]))
    opened = [d for d in days if day_rows.get((d, center), {}).get("HC", 0) >= int(cfg["open_hc"])]
    if len(opened) < int(cfg["min_open_days"]):
        return f"{center}: 開いた日 {len(opened)}"
    for d in opened:
        if day_rows.get((d, center), {}).get("WC", 0) < int(cfg["min_wc"]):
            return f"{center}: {d} のウッドの行が少ない"
    return None


def fetch_reason(D: _date, status: dict | None, ends: list[dict], cfg: dict) -> str | None:
    """(a)(b) 毎日の取得が前日の分を取り終えているか。ends は fetch_log の type end の行。D の 0 時より後の行は見ない。"""
    if status and status.get("state") == "stopped":
        return "毎日の取得が止まっている"
    hh, mm = (int(x) for x in str(cfg["fetch_after"]).split(":"))
    need = datetime(D.year, D.month, D.day, tzinfo=JST) - timedelta(days=1) + timedelta(hours=hh, minutes=mm)
    upto = datetime(D.year, D.month, D.day, tzinfo=JST)
    for spec in SPECS:
        mine = []
        for r in ends:
            if r.get("spec") != spec or not r.get("ended"):
                continue
            try:
                t = datetime.fromisoformat(r["ended"])
            except (TypeError, ValueError):
                continue
            if t.tzinfo is None:
                t = t.replace(tzinfo=JST)
            if t < upto:
                mine.append((t, r.get("class")))
        if not mine:
            return f"{spec} の取得の記録が無い"
        t, cls = max(mine, key=lambda x: x[0])
        if cls not in OK_CLASSES:
            return f"{spec} の最後の取得が {cls}"
        if t < need:
            return f"{spec} の前日の取得がまだ"
    return None


def judge_horse(recs: list[tuple], D: _date, day_rows: dict, why_fetch: str | None, pop, cfg: dict) -> dict:
    """馬の調教の行 [(日付, トレセン, 種類 HC/WC, 4F があるか)] → 形・守り・札の有無。"""
    lo, hi = (D - timedelta(days=int(cfg["days"]))).isoformat(), (D - timedelta(days=1)).isoformat()
    w = [r for r in recs if lo <= r[0] <= hi and r[3]]
    ns = sum(1 for r in w if r[2] == "HC")
    nw = sum(1 for r in w if r[2] == "WC")
    centers = sorted({int(r[1]) for r in w})
    why = why_fetch
    if why is None:
        for ce in centers:
            why = center_reason(day_rows, ce, D, cfg)
            if why:
                break
    kind = kind_of(ns, nw)
    p0, p1 = (int(x) for x in cfg["pop"])
    show = why is None and kind in KINDS and isinstance(pop, (int, float)) and not isinstance(pop, bool) and p0 <= pop <= p1
    return {"n_slope": ns, "n_wood": nw, "centers": centers, "guard": "ok" if why is None else "unknown", "why": why, "kind": kind,
            "show": show}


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


def fetch_rows(lo: str, hi: str, db: Path = TRAIN_DB) -> tuple[list, list, list]:
    """DB から行を取り出してすぐ閉じる(鍵を持つのはこの間だけ)。"""
    c = ro(db)
    try:
        v = c.execute("SELECT kind, center, date, time, horse_id, made, first_fetched_at, body FROM training_versions "
                      "WHERE kind IN ('HC', 'WC') AND date BETWEEN ? AND ?", (lo, hi)).fetchall()
        s = c.execute("SELECT center, date, time, horse_id, f4 FROM training_slope WHERE date BETWEEN ? AND ?", (lo, hi)).fetchall()
        w = c.execute("SELECT center, date, time, horse_id, f4 FROM training_wood WHERE date BETWEEN ? AND ?", (lo, hi)).fetchall()
    finally:
        c.close()
    return v, s, w


def build_training(v: list, s: list, w: list) -> tuple[dict, dict]:
    """(馬 → [(日付, トレセン, 種類, 4F があるか)], (日付, トレセン) → {"HC": 行の数, "WC": 行の数})。
    training_versions の同じ鍵は最新の版(made、first_fetched_at)。その日・トレセン・種類の版の行が無いときだけ TARGET の行。"""
    groups: dict[tuple[str, str, int], dict[tuple[str, str], tuple]] = defaultdict(dict)
    for kind, ce, d, t, h, made, f, body in v:
        try:
            r = jvdata.parse_hc(body) if kind == "HC" else jvdata.parse_wc(body)
        except jvdata.ParseError:
            continue
        g = groups[(kind, d, int(ce))]
        cur = g.get((t, h))
        if cur is None or (made or "", f or "") > (cur[0], cur[1]):
            g[(t, h)] = (made or "", f or "", r["f4"] is not None)
    have = set(groups)
    for kind, rows in (("HC", s), ("WC", w)):
        for ce, d, t, h, f4 in rows:
            if (kind, d, int(ce)) in have:
                continue
            groups[(kind, d, int(ce))][(t, h)] = ("", "", f4 is not None)
    by: dict[str, list] = defaultdict(list)
    day_rows: dict[tuple[str, int], dict[str, int]] = defaultdict(dict)
    for (kind, d, ce), rows in groups.items():
        day_rows[(d, ce)][kind] = len(rows)
        for (_t, h), x in rows.items():
            by[h].append((d, ce, kind, x[2]))
    for h in by:
        by[h].sort()
    return dict(by), dict(day_rows)


def training_for(D: _date, days: int, db: Path = TRAIN_DB) -> tuple[dict, dict]:
    """その日の判定に要る調教(D−days〜D−1)。1 つの process では、要った範囲をまとめて 1 度読んで使い回す。"""
    global _TRAIN
    lo, hi = (D - timedelta(days=days)).isoformat(), (D - timedelta(days=1)).isoformat()
    if _TRAIN is None or _TRAIN["db"] != db or lo < _TRAIN["lo"] or hi > _TRAIN["hi"]:
        same = _TRAIN is not None and _TRAIN["db"] == db
        lo2, hi2 = (min(lo, _TRAIN["lo"]), max(hi, _TRAIN["hi"])) if same else (lo, hi)
        by, day_rows = build_training(*fetch_rows(lo2, hi2, db))
        _TRAIN = {"db": db, "lo": lo2, "hi": hi2, "by": by, "day_rows": day_rows}
    return _TRAIN["by"], _TRAIN["day_rows"]


def fetch_state(base: Path = DAILY_DIR) -> tuple[dict | None, list[dict]]:
    """毎日の取得の status.json と fetch_log.jsonl の end の行(ファイルを読むだけ)。"""
    status = None
    try:
        status = json.loads((base / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    ends = []
    try:
        with (base / "fetch_log.jsonl").open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if x.get("type") == "end":
                    ends.append({"spec": x.get("spec"), "class": x.get("class"), "ended": x.get("ended")})
    except OSError:
        pass
    return status, ends


# ---- 判定(レースごと) --------------------------------------------------------------------------
def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def central(row: dict, cfg: dict | None = None, train: tuple | None = None, fetch: tuple | None = None) -> dict | None:
    """{"by_key": {馬キー(horse_id): entry}, "src", "config_sha", "note", "why_fetch"}。芝 1401〜2200 でない・始める日より前・
    enabled でない・印の info が無ければ None。人気は row["signals"] の info の pop(表示する予想のオッズの人気)。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled") or row.get("surface") != "芝":
        return None
    try:
        dist = int(row.get("distance"))
    except (TypeError, ValueError):
        return None
    d0, d1 = (int(x) for x in cfg["dist"])
    if not d0 <= dist <= d1:
        return None
    sig = row.get("signals")
    if not sig or not sig.get("info") or not row.get("rid") or not row.get("date") or row["date"] < str(cfg["start"]):
        return None
    try:
        D = _date.fromisoformat(row["date"])
    except (TypeError, ValueError):
        return None
    by, day_rows = train if train is not None else training_for(D, int(cfg["days"]))
    status, ends = fetch if fetch is not None else fetch_state()
    why_fetch = fetch_reason(D, status, ends, cfg)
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
        j = judge_horse(by.get(k, []), D, day_rows, why_fetch, pop, cfg)
        name = (probs.get(k) or {}).get("name")
        odds = odds_by_name.get(name) if name else None
        out[k] = {"num": info.get("num"), "pop": pop, "odds": float(odds) if isinstance(odds, (int, float)) else None, **j,
                  "fade": bool((fade.get(k) or {}).get("fade")), "handicap": bool((hcap.get(k) or {}).get("show"))}
        if j["show"]:
            out[k]["label"] = cfg["labels"][j["kind"]]
    return {"by_key": out, "src": sig.get("src"), "config_sha": cfg["_sha256"], "note": cfg["note"], "why_fetch": why_fetch}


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
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"], "distance": row.get("distance"),
            "predicted_at": _field(a1[0], "predicted_at"), "odds_as_of": _field(a1[0], "odds_as_of"), "src": res.get("src"),
            "config_sha": res.get("config_sha"), "why_fetch": res.get("why_fetch"),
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
