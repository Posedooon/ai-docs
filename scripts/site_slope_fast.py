"""phase248 坂路で11秒台の札(表示だけ)と発走前の記録(設計 reports/phase248_slope_fast_tag_design.md)。

- 対象: 中央の平地(芝・ダート)の馬で、レースの日 D の 7 日前〜前日(D−7〜D−1)の坂路(美浦・栗東)のラスト1F の最速が
  12.0 秒未満。人気・クラス・トレセンは問わない。当日の調教は使わない。元は 2026-11-09 の記述
  (reports/phase49_logs/slope_fast_2026-11-09.py。中央 2020〜24 で 2,354 頭、3着内が人気の見込みより +2.0pt、複勝 85%)。
- 坂路の元は keiba_training.db の training_versions(毎日の取得の HC、同じ鍵は最新の版)と training_slope(その日・そのトレセンに
  毎日の取得の行が無いときだけ)。site_unwon.load_training と同じ選び方で、z ではなく生の時計を使う。
- 文言・on/off・始める日は config/slope_fast.json。enabled が false なら何もしない。始める日より前のレースには出さない。
- 記録: data/slope_fast/YYYY-MM.jsonl に追記だけ(発走前の pre・auto だけ、内容が前の行と違うときだけ)。結果は書かない。
- 予想・判定・買い目・本命の入れ替え(R4)には使わない。着順・払戻は読まない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import jvdata  # noqa: E402

CONFIG = ROOT / "config" / "slope_fast.json"
LOG_DIR = ROOT / "data" / "slope_fast"
TRAIN_DB = ROOT / "keiba_training.db"
SURFACES = ("芝", "ダート")
CENTERS = {0: "美浦", 1: "栗東"}
RECORD_FIELDS = ("num", "pop", "odds", "l1", "l1_date", "l1_center", "f4", "n_slope", "show")
_CFG: tuple | None = None
_TRAIN: dict | None = None
_LAST: dict = {}


# ---- 定義(テストあり) --------------------------------------------------------------------------
def best_of(recs: list, D: _date, days: int) -> dict:
    """馬の坂路の行 [(日付, 時刻, トレセン, f4, lap1)] → D の days 日前〜前日の最速のラスト1F(その日・トレセン)・最速の 4F・本数。"""
    lo, hi = (D - timedelta(days=days)).isoformat(), (D - timedelta(days=1)).isoformat()
    w = [r for r in recs if lo <= r[0] <= hi and (r[3] is not None or r[4] is not None)]
    l1s = [r for r in w if r[4] is not None]
    b = min(l1s, key=lambda r: (r[4], r[0], r[1])) if l1s else None
    f4s = [r[3] for r in w if r[3] is not None]
    return {"l1": float(b[4]) if b else None, "l1_date": b[0] if b else None, "l1_center": CENTERS.get(b[2]) if b else None,
            "f4": float(min(f4s)) if f4s else None, "n_slope": len(w)}


def judge(best: dict, cfg: dict) -> dict:
    return {"show": best.get("l1") is not None and float(best["l1"]) < float(cfg["max_l1"])}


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


def load_slope(lo: str, hi: str, db: Path = TRAIN_DB) -> dict[str, list]:
    """馬 → [(日付, 時刻, トレセン, f4, lap1)](lo〜hi の坂路、日付・時刻の順)。site_unwon.load_training と同じ選び方:
    training_versions(HC)の同じ鍵は最新の版(made、first_fetched_at)、その日・そのトレセンの行が無いときだけ training_slope。"""
    c = ro(db)
    groups: dict[tuple[str, int], dict[tuple[str, str], tuple]] = defaultdict(dict)
    try:
        for ce, d, t, h, made, f, body in c.execute(
                "SELECT center, date, time, horse_id, made, first_fetched_at, body FROM training_versions "
                "WHERE kind = 'HC' AND date BETWEEN ? AND ?", (lo, hi)):
            try:
                r = jvdata.parse_hc(body)
            except jvdata.ParseError:
                continue
            g = groups[(d, int(ce))]
            cur = g.get((t, h))
            if cur is None or (made or "", f or "") > (cur[0], cur[1]):
                g[(t, h)] = (made or "", f or "", r["f4"], r["lap1"])
        have = set(groups)
        for ce, d, t, h, f4, l1 in c.execute("SELECT center, date, time, horse_id, f4, lap1 FROM training_slope WHERE date BETWEEN ? AND ?",
                                             (lo, hi)):
            if (d, int(ce)) in have:
                continue
            groups[(d, int(ce))][(t, h)] = ("", "", f4, l1)
    finally:
        c.close()
    by: dict[str, list] = defaultdict(list)
    for (d, ce), rows in groups.items():
        for (t, h), v in rows.items():
            by[h].append((d, t, ce, v[2], v[3]))
    for h in by:
        by[h].sort(key=lambda x: (x[0], x[1]))
    return dict(by)


def training_for(D: _date, days: int, db: Path = TRAIN_DB) -> dict[str, list]:
    """その日の判定に要る坂路(D−days〜D−1)。1 つの process では、要った範囲をまとめて 1 度読んで使い回す。"""
    global _TRAIN
    lo, hi = (D - timedelta(days=days)).isoformat(), (D - timedelta(days=1)).isoformat()
    if _TRAIN is None or _TRAIN["db"] != db or lo < _TRAIN["lo"] or hi > _TRAIN["hi"]:
        same = _TRAIN is not None and _TRAIN["db"] == db
        lo2, hi2 = (min(lo, _TRAIN["lo"]), max(hi, _TRAIN["hi"])) if same else (lo, hi)
        _TRAIN = {"db": db, "lo": lo2, "hi": hi2, "by": load_slope(lo2, hi2, db)}
    return _TRAIN["by"]


# ---- 判定(レースごと) --------------------------------------------------------------------------
def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def central(row: dict, cfg: dict | None = None, train: dict | None = None) -> dict | None:
    """{"by_key": {馬キー(horse_id): entry}, "src", "config_sha", "note"}。芝・ダートでない・始める日より前・enabled でない・印の info が無ければ None。
    人気は row["signals"](site_signals.central)の info の pop(表示する予想のオッズ。記録にだけ使い、札の判定には使わない)。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled") or row.get("surface") not in SURFACES:
        return None
    sig = row.get("signals")
    if not sig or not sig.get("info") or not row.get("rid") or not row.get("date") or row["date"] < str(cfg["start"]):
        return None
    try:
        D = _date.fromisoformat(row["date"])
    except (TypeError, ValueError):
        return None
    days = int(cfg["days"])
    train = train if train is not None else training_for(D, days)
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
        b = best_of(train.get(k, []), D, days)
        j = judge(b, cfg)
        name = (probs.get(k) or {}).get("name")
        odds = odds_by_name.get(name) if name else None
        out[k] = {"num": info.get("num"), "pop": info.get("pop"), "odds": float(odds) if isinstance(odds, (int, float)) else None, **b, **j}
        if j["show"]:
            out[k]["label"] = cfg["label"]
    return {"by_key": out, "src": sig.get("src"), "config_sha": cfg["_sha256"], "note": cfg["note"]}


# ---- 表示 ----------------------------------------------------------------------------------------
def tag_html(en: dict | None, esc, note: str) -> str:
    if not en or not en.get("show"):
        return ""
    return f"<span class='tag blue' title='{esc(note)}'>{esc(en['label'])}</span>"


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
