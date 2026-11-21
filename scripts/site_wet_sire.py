"""phase323d 「道悪ダートの父」(表示だけ。設計 reports/phase323d_wet_dirt_sire_display_design.md)。

- 値は config/wet_dirt_sire.json(scripts/phase323_display_table.py が phase323 の run.json から書く)。父(sire_id)ごとの、
  0 に寄せた「重・不良のダート − 良のダート」の 3着内の差(pt)。
- 出すのは中央のダートで、その時点の馬場(phase288 の記録。画面の天候・馬場の行と同じ読み方 = 発走の前は今、発走の後は発走の時刻)が
  重・不良のときだけ。|値| < 1.0 は出さない。父は keiba_jv.db の horses_jv(読むだけ)。引けない馬は出さない。
- 印・確率・判定・買い目・記録には使わない。config の start の日のレースから。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "wet_dirt_sire.json"
JV_DB = ROOT / "keiba_jv.db"
WET = ("重", "不良")
LINE_PT = 1.0
NOTE = "同じ馬の良のダートとくらべて、重・不良のダートで 3着内が何ポイント上がるか(父の産駒、2012〜2024 年)。"
COLOR = {1: "#1d4ed8", -1: "#b45309"}


@lru_cache(maxsize=4)
def load(path: Path = CONFIG) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無ければ出さない
        return {}


def _pid(x) -> str | None:
    s = str(x).strip() if x is not None else ""
    return s if s and set(s) != {"0"} else None


@lru_cache(maxsize=2)
def _sires(path: str, mtime_ns: int) -> dict:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        return {str(h): _pid(s) for h, s in conn.execute("SELECT horse_id, sire_id FROM horses_jv")}
    finally:
        conn.close()


def sire_map(path: Path = JV_DB) -> dict:
    """馬(horse_id)→ 父(sire_id)。DB の更新の時刻が同じ間は読み直さない。"""
    try:
        return _sires(str(path), Path(path).stat().st_mtime_ns)
    except Exception:  # noqa: BLE001
        return {}


def going_at(row: dict, now: datetime | None = None, base: Path | None = None) -> str | None:
    """そのレースのその時点の馬場(site_weather と同じ読み方)。記録が無ければ None。"""
    import site_weather as sw
    import weather_live_run as wr

    day, rid = str(row.get("date") or ""), str(row.get("rid") or "")
    if len(rid) != 12:
        return None
    rows = sw._read(Path(base or sw.DATA_DIR) / f"calls_{day}.jsonl", "rows") or []
    if not rows:
        return None
    st, _r = wr.state_at(rows, sw._when(row, now or datetime.now(wr.JST)))
    return sw._val(wr.race_value(st, rid, row.get("surface"))["going"])


def central(row: dict, cfg: dict | None = None, going: str | None = None, sires: dict | None = None) -> dict | None:
    """{"by_key": {馬の鍵(horse_id): 値(pt)}}。出さないときは None。going・sires はテスト用(渡さなければ記録と DB から)。"""
    cfg = load() if cfg is None else cfg
    date = str(row.get("date") or "")
    if not cfg.get("start") or not date[:4].isdigit() or date < str(cfg["start"]):
        return None  # 日付の形でない行は文字の比べで start を越えてしまうので、先に落とす
    if row.get("surface") != "ダート":
        return None
    g = going_at(row) if going is None else going
    if g not in WET:
        return None
    vals = cfg.get("values") or {}
    smap = sire_map() if sires is None else sires
    out = {}
    for base in (row.get("a1"), row.get("v2")):  # 予想1・予想2 のどちらの一覧の馬にも(鍵は同じ horse_id)
        probs = json.loads(base[0]["probs_json"]) if base and base[0]["probs_json"] else {}
        for k in probs:
            en = vals.get(smap.get(str(k)) or "")
            if en and abs(float(en["pt"])) >= LINE_PT:
                out[k] = float(en["pt"])
    return {"by_key": out} if out else None


def ext_html(res, key, esc) -> str:
    """馬の行の 2 段目の 1 項目。"""
    v = ((res or {}).get("by_key") or {}).get(key)
    if v is None or abs(v) < LINE_PT:
        return ""
    txt = f"{v:+.1f}".replace("-", "−")
    return f"<span title='{esc(NOTE)}'>道悪ダートの父 <b style='color:{COLOR[1 if v > 0 else -1]}'>{txt}</b></span>"
