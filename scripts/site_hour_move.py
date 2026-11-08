"""phase246 1 時間で急に売れた馬の札(表示だけ。設計 reports/phase246_hour_move_tag_design.md)。

- 材料は hour_move.py が当日に 0B41 を呼んだ記録(data/hour_move/calls_<日>.jsonl)の、そのレースの最後の有効な結果の行。
  10 分前の単勝 ÷ 60 分前の単勝 ≤ 2/3 の馬(show)に札。中央の芝・ダートだけ。
- 有効な記録が無いまま始められる最後(既定 −330 秒)を過ぎたレースは「1時間の動き: 確認できない」(missing_from 以降の日だけ。
  reviewer 3: 取れなかったことと急に売れた馬がいないことを分ける)。急に売れた馬がいないレースには何も出さない。
- 文言と on/off は config/hour_move_display.json。enabled が false なら何も出さない。
- 予想・判定・買い目・自動投票・本命の入れ替え(R4)には使わない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import hour_move as hm  # noqa: E402  欠けの理由の言葉(reason_of)だけ

CONFIG = ROOT / "config" / "hour_move_display.json"
BASE = ROOT / "data" / "hour_move"
JST = timezone(timedelta(hours=9))
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
SURFACES = ("芝", "ダート")
_CFG: tuple | None = None
_ROWS: dict = {}  # calls の path → (mtime_ns, size, {race_id: (最後の有効な結果の行, 最後の結果の行)})


def load_config(path: Path = CONFIG) -> dict:
    global _CFG
    if _CFG is None or _CFG[0] != path:
        raw = path.read_bytes()
        cfg = json.loads(raw.decode("utf-8"))
        cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
        _CFG = (path, cfg)
    return _CFG[1]


def day_rows(day: str, base: Path = BASE) -> dict[str, tuple[dict | None, dict | None]] | None:
    """{race_id: (最後の有効な結果の行, 最後の結果の行)}。その日の記録のファイルが無ければ None(変わったときだけ読み直す)。"""
    p = Path(base) / f"calls_{day}.jsonl"
    try:
        st = p.stat()
    except OSError:
        return None
    hit = _ROWS.get(p)
    if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    out: dict = {}
    for r in hm.read_jsonl(p):
        if r.get("kind") != "result":
            continue
        rid = str(r.get("race_id"))
        good, _last = out.get(rid, (None, None))
        if r.get("valid") is True and isinstance(r.get("horses"), dict):
            good = r
        out[rid] = (good, r)
    _ROWS[p] = (st.st_mtime_ns, st.st_size, out)
    return out


def _post(row: dict) -> datetime | None:
    s = str(row.get("post_time") or "")
    try:
        return datetime.strptime(s[:16].replace("T", " "), "%Y-%m-%d %H:%M").replace(tzinfo=JST)
    except ValueError:
        return None


def _fmt(x) -> str:
    return f"{float(x):.1f}"


def central(row: dict, cfg: dict | None = None, base: Path = BASE, now: datetime | None = None) -> dict | None:
    """{"state": "valid", "by_num": {馬番: {...}}} か {"state": "missing", "why"}。札の馬が無い・まだ・対象外なら None。"""
    d = cfg or load_config()
    if not d.get("enabled"):
        return None
    rid, day = str(row.get("rid") or ""), str(row.get("date") or "")
    if len(rid) != 12 or rid[4:6] not in JRA_TRACKS or len(day) != 10 or row.get("surface") not in SURFACES:
        return None
    rows = day_rows(day, base)
    good, last = (rows or {}).get(rid, (None, None))
    if good is None:
        now = now or datetime.now(JST)
        post = _post(row)
        passed = (post is not None and now > post + timedelta(seconds=int(d["missing_after_sec"]))) or (post is None and day < now.date().isoformat())
        if day >= d["missing_from"] and passed:
            return {"state": "missing", "why": hm.reason_of(last) if rows is not None else hm.reason_of(None), "by_num": {}}
        return None
    by_num = {}
    for n, h in good["horses"].items():
        if not h.get("show"):
            continue
        try:
            by_num[int(n)] = {"o60": h["o60"], "o10": h["o10"], "rank": h.get("rank"), "label": d["label"],
                              "note": d["note"].format(o60=_fmt(h["o60"]), o10=_fmt(h["o10"]))}
        except (KeyError, TypeError, ValueError):
            continue
    if not by_num:
        return None
    return {"state": "valid", "by_num": by_num, "at": good.get("at"), "config_sha": good.get("config_sha")}


def tag_html(res: dict | None, num, esc) -> str:
    """レース詳細の馬の行の札(押すと説明)。"""
    en = (res or {}).get("by_num", {}).get(num) if num is not None else None
    if not en:
        return ""
    return f"<span class='tag warn' title='{esc(en['note'])}'>{esc(en['label'])}</span>"


def missing_text(res: dict | None, cfg: dict | None = None) -> tuple[str, str] | None:
    """(言葉, 押したときの理由)。記録が取れなかったレースだけ。"""
    if not res or res.get("state") != "missing":
        return None
    d = cfg or load_config()
    return d["missing_label"], d["missing_note"].format(why=res.get("why") or "")


def missing_html(res: dict | None, esc, cfg: dict | None = None) -> str:
    """レース詳細の全頭の一覧の上の 1 行。"""
    t = missing_text(res, cfg)
    if not t:
        return ""
    return f"<p class='note'><span class='tag' title='{esc(t[1])}'>{esc(t[0])}</span></p>"


def danger_reason(res: dict | None, num, cfg: dict | None = None) -> str | None:
    """直前の画面の「危ない人気馬」の理由。10 分前の人気が danger_max_rank 番以内のときだけ。"""
    en = (res or {}).get("by_num", {}).get(num) if num is not None else None
    if not en:
        return None
    d = cfg or load_config()
    rank = en.get("rank")
    return d["danger_reason"] if isinstance(rank, int) and rank <= int(d["danger_max_rank"]) else None
