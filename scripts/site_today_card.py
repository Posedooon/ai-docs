"""phase282 当日の中央の出馬表を、朝の予想の記録と jra_live の meta から作る(設計 reports/phase282_today_card_design.md v1.2)。
build_site を import しない。読むだけ(書くのは data/today_card/card_<D>.json を 1 回だけ)。

- 元: (a) logs/jra_live/races_<D>.json(その日のレースの一覧)、(b) keiba.db の predictions(race_date = D・is_primary = 1)の
  レースごとの一番早い行の probs_json(キー = horse_id、値の name)、(c) logs/jra_live/meta/<rid>.json(race と horses)。
- **当日の出馬表のために keiba.db の races・entries は読まない**(結果の後の行が一部のレースだけ混ざるのを防ぐ)。
- hid = 同じレースの (b) と (c) の名前を NFKC と空白の除去で 1 対 1 に合わせた物。合わない・どちらかで重なる馬は hid なし。
- complete = (a) の全レースに (b) と (c) があり、(c) の日付が D。読めない・壊れた meta は例外を外に出さず「そろっていない」に数える。
- そろった時点で 1 回だけ保存し(書き直さない)、その後はそれだけを読む。9:00 を過ぎてもそろわなければ、そろったレースだけで
  保存する(欠けたレースは missing。ユーザー 11/14「b」)。1 レースもそろっていなければ保存しない。作るのは D が今日のときだけ。
- 1 つの process では 1 回だけ作る(build_site は回ごとに別の process なので、「まだ」は次の作り直しで読み直される)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE_DIR = ROOT / "logs" / "jra_live"
CARD_DIR = ROOT / "data" / "today_card"
NK_DB = ROOT / "keiba.db"
JST = timezone(timedelta(hours=9))
CUTOFF = (9, 0)  # この時刻を過ぎてもそろわなければ、そろったレースだけで保存する
FLAT = ("芝", "ダート")
MISSING_WHY = "当日の出馬表に無いレース"
_CARD: dict = {}


def norm_name(s) -> str:
    return "".join(unicodedata.normalize("NFKC", s or "").split())


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def first_probs(D: str, nk: Path) -> dict:
    """レースごとの、その日の is_primary = 1 の一番早い予想の probs_json(読めなければそのレースは無し)。"""
    if not Path(nk).exists():
        return {}
    c = sqlite3.connect(f"file:{Path(nk).as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        rows = c.execute("SELECT race_id, probs_json FROM predictions WHERE race_date = ? AND is_primary = 1 "
                         "ORDER BY race_id, predicted_at, prediction_id", (D,)).fetchall()
    finally:
        c.close()
    out: dict = {}
    seen = set()
    for rid, pj in rows:
        if rid in seen:
            continue
        seen.add(rid)
        try:
            p = json.loads(pj) if pj else None
        except ValueError:
            p = None
        if isinstance(p, dict) and p:
            out[rid] = p
    return out


def race_from(rid: str, meta, probs, D: str) -> tuple[dict | None, str | None]:
    """1 レースの出馬表 {surface, dist, dir, heads, conditions, track, horses: {"馬番": {hid, name, sex_age, w}}} か (None, 理由)。"""
    if not probs:
        return None, "予想の記録なし"
    if not isinstance(meta, dict):
        return None, "meta が無いか読めない"
    race, horses = meta.get("race"), meta.get("horses")
    if not isinstance(race, dict) or not isinstance(horses, list) or not horses:
        return None, "meta が読めない"
    if race.get("date") != D:
        return None, "meta の日付が違う"
    try:
        pn = Counter(norm_name((v or {}).get("name")) for v in probs.values())
        by_name = {norm_name(v["name"]): str(k) for k, v in probs.items()
                   if isinstance(v, dict) and norm_name(v.get("name")) and pn[norm_name(v.get("name"))] == 1}
        mn = Counter(norm_name(h.get("name")) for h in horses)
        out: dict = {}
        for h in horses:
            num = str(int(h["num"]))
            nm = norm_name(h.get("name"))
            w = h.get("weight")
            out[num] = {"hid": by_name.get(nm) if nm and mn[nm] == 1 else None, "name": h.get("name"),
                        "sex_age": h.get("sex_age"), "w": float(w) if w is not None else None}
        if len(out) != len(horses):
            return None, "meta が読めない"
        dist = race.get("distance_m")
        return {"surface": race.get("surface"), "dist": int(dist) if dist is not None else None, "dir": race.get("direction"),
                "heads": race.get("head_count"), "conditions": race.get("conditions") or "", "track": rid[4:6], "horses": out}, None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None, "meta が読めない"


def build(D: str, live_dir: Path | None = None, nk: Path | None = None) -> dict:
    """その時点の元から card を作る(保存しない)。"""
    live_dir, nk = Path(live_dir or LIVE_DIR), Path(nk or NK_DB)
    rids = _read_json(live_dir / f"races_{D}.json")
    if not isinstance(rids, list):
        rids = []
    probs = first_probs(D, nk) if rids else {}
    races, missing = {}, {}
    for rid in rids:
        e, why = race_from(str(rid), _read_json(live_dir / "meta" / f"{rid}.json"), probs.get(rid), D)
        if e is None:
            missing[str(rid)] = why
        else:
            races[str(rid)] = e
    complete = bool(rids) and not missing
    return {"date": D, "races": races, "missing": sorted(missing), "missing_why": missing, "complete": complete,
            "why": None if complete else f"当日の出馬表がそろっていない({len(races)} / {len(rids)} レース)",
            "counts": {"races_all": len(rids), "races": len(races), "horses": sum(len(r["horses"]) for r in races.values()),
                       "no_hid": sum(1 for r in races.values() for h in r["horses"].values() if not h["hid"])}}


def _load_saved(path: Path) -> dict | None:
    try:
        raw = Path(path).read_bytes()
        c = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(c, dict) or not isinstance(c.get("races"), dict):
        return None
    c["_sha256"] = hashlib.sha256(raw).hexdigest()
    c["saved"] = True
    return c


def card(D: str, now: datetime | None = None, live_dir: Path | None = None, card_dir: Path | None = None, nk: Path | None = None,
         save: bool = True) -> dict | None:
    """保存した card があれば読む(_sha256 と saved = True)。無ければ、D が今日のときだけ作り、そろっていれば
    (9:00 を過ぎたら 1 レース以上で)1 回だけ保存する。保存しなかった card は saved = False(_sha256 なし)。今日でなければ None。"""
    live_dir, card_dir, nk = Path(live_dir or LIVE_DIR), Path(card_dir or CARD_DIR), Path(nk or NK_DB)
    key = (D, str(live_dir), str(card_dir), str(nk))
    if key in _CARD:
        return _CARD[key]
    path = card_dir / f"card_{D}.json"
    s = _load_saved(path)
    if s is not None:
        _CARD[key] = s
        return s
    t = (now or datetime.now(JST)).astimezone(JST)
    if t.date().isoformat() != D:  # 前の日・後の日は作らない(保存が無ければ無い)
        return None
    c = build(D, live_dir, nk)
    c["made_at"] = t.isoformat(timespec="seconds")
    late = (t.hour, t.minute) >= CUTOFF
    if save and c["races"] and (c["complete"] or late):
        raw = json.dumps(c, ensure_ascii=False, sort_keys=True).encode("utf-8")
        card_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_bytes(raw)
        try:
            tmp.rename(path)  # 先にあれば失敗する(書き直さない)
        except FileExistsError:
            tmp.unlink(missing_ok=True)
        s = _load_saved(path)
        if s is not None:
            _CARD[key] = s
            return s
    c["saved"] = False
    _CARD[key] = c
    return c


def saved(D: str, now: datetime | None = None) -> dict | None:
    """保存した card(無ければ作れるか試す)。保存が無ければ None。"""
    c = card(D, now=now)
    return c if c and c.get("saved") else None


# ---- 使う側の形 --------------------------------------------------------------------------------------
def _central(rid: str) -> bool:
    return "01" <= rid[4:6] <= "10"


def flat_hids(c: dict) -> set:
    """平地の hid のある馬(site_race_level の cards)。"""
    return {h["hid"] for rid, r in c["races"].items() if r["surface"] in FLAT and _central(rid) for h in r["horses"].values() if h["hid"]}


def yosou3_rows(c: dict) -> dict:
    """site_yosou3.card_rows と同じ形(平地・hid のある馬)。"""
    out: dict = {}
    for rid, r in c["races"].items():
        if r["surface"] not in FLAT or not _central(rid):
            continue
        hs = {int(n): {"hid": h["hid"], "name": h["name"], "sex_age": h["sex_age"], "w": h["w"]} for n, h in r["horses"].items() if h["hid"]}
        if hs:
            out[rid] = {"conditions": r["conditions"], "dist": r["dist"], "dirt": int(r["surface"] == "ダート"), "horses": hs}
    return out


def three_views_rows(c: dict) -> dict:
    """site_three_views.card_rows と同じ形(平地。hid の無い馬は None のまま)。"""
    return {rid: {"surface": r["surface"], "dist": r["dist"], "track": r["track"], "dir": r["dir"], "heads": r["heads"],
                  "horses": {int(n): (h["hid"] or None) for n, h in r["horses"].items()}}
            for rid, r in c["races"].items() if r["surface"] in FLAT and _central(rid)}


def weights(c: dict | None, rid: str) -> dict[str, float]:
    """そのレースの今回の斤量(hid → kg)。"""
    r = ((c or {}).get("races") or {}).get(rid) or {}
    return {h["hid"]: float(h["w"]) for h in (r.get("horses") or {}).values() if h.get("hid") and h.get("w") is not None}
