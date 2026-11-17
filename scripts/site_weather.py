"""phase288・289 当日の天候・馬場を画面に出す(表示だけ。設計 reports/phase288_weather_live_design.md 6 章、
ユーザー 11/17「1」= 時刻なし・「おすすめ」= 一覧の場の見出しには出し、直前の画面には出さない)。build_site を import しない。読むだけ。

- 中央: data/weather_live/calls_<日>.jsonl(JRA-VAN 0B14 の写し、phase288 の常駐)と <日>.json(その日の発表の並び)。
  レースの値 = その時点(発走の前は今、発走の後は発走の時刻)より前に取れた最後の写し(weather_live_run.state_at)。
  芝は芝・ダートはダート・障害は芝の値(設計 D5)。
- 地方: data/weather_live/nar_<日>.json(phase289。出馬表・結果のページから)。レースの値 = races の before_post。
- 形: 「小雨 · 芝 稍重」。馬場がその日の初めの値から変わっていれば「芝 良→稍重」。天候は今の値だけ。値の分からない項目は
  出さない(両方とも分からなければ何も出さない)。発表の時刻は付けない。
- config/weather_display.json の start より前の日には出さない(戻すときは start を 2099-01-01 に)。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import json
from datetime import datetime
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "weather_display.json"
DATA_DIR = ROOT / "data" / "weather_live"
UNKNOWN = "確認できない"
_CACHE: dict = {}


def _read(path: Path, kind: str):
    """ファイルの中身(更新の時刻が同じ間は読み直さない)。無い・壊れていれば None。"""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    key = (str(path), kind)
    hit = _CACHE.get(key)
    if hit and hit[0] == st.st_mtime_ns:
        return hit[1]
    try:
        if kind == "rows":
            import weather_live_run as wr
            val = wr.read_rows(Path(path).name[6:16], Path(path).parent)
        else:
            val = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        val = None
    _CACHE[key] = (st.st_mtime_ns, val)
    return val


def shown_on(day: str | None, cfg_path: Path | None = None) -> bool:
    cfg = _read(cfg_path or CONFIG, "json") or {}
    return bool(day) and str(day) >= str(cfg.get("start") or "2099-01-01")


def _val(x) -> str | None:
    v = (x or {}).get("value") if isinstance(x, dict) else x
    return v if v and v != UNKNOWN else None


def _join(weather: str | None, label: str, first: str | None, now: str | None) -> str:
    parts = [escape(weather)] if weather else []
    if now:
        parts.append(f"{label} <b>{escape(first)}→{escape(now)}</b>" if first and first != now else f"{label} {escape(now)}")
    return " · ".join(parts)


def _when(row: dict, now: datetime) -> datetime:
    """発走の前は今、発走の後は発走の時刻。"""
    try:
        post = datetime.fromisoformat(str(row.get("post_time")))
    except (TypeError, ValueError):
        return now
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    return min(now, post)


# ---- 中央 -------------------------------------------------------------------------------------------
def _central_first(day: str, base: Path) -> dict:
    """場ごとのその日の初めの値 {場: {weather, turf, dirt}}(発表の並びの「初めの状態」。無ければその日の最初の写し)。"""
    import weather_live as wl

    d = _read(base / f"{day}.json", "json") or {}
    out: dict = {}
    for jyo, hs in (d.get("history") or {}).items():
        h = next((x for x in hs if x.get("kind") == wl.CHANGE_KIND["1"]), None)
        if h:
            out[jyo] = {"weather": wl.WEATHER_CODE.get(h["now"].get("weather")), "turf": wl.GOING_CODE.get(h["now"].get("turf")),
                        "dirt": wl.GOING_CODE.get(h["now"].get("dirt"))}
    if not out:
        import weather_live_run as wr
        snaps = [r for r in wr.results(_read(base / f"calls_{day}.jsonl", "rows") or []) if r.get("snapshot") and r.get("slot") != "catchup"]
        for jyo, st in ((snaps[0].get("state") or {}) if snaps else {}).items():
            out[jyo] = {k: _val(st.get(k)) for k in ("weather", "turf", "dirt")}
    return out


def central_race(row: dict, now: datetime | None = None, base: Path | None = None) -> str:
    """中央のレース詳細の見出しの下の行に足す字(HTML)。出さないときは ""。"""
    try:
        day, rid = str(row.get("date") or ""), str(row.get("rid") or "")
        if not shown_on(day) or len(rid) != 12:
            return ""
        import weather_live_run as wr

        base = Path(base or DATA_DIR)
        rows = _read(base / f"calls_{day}.jsonl", "rows") or []
        if not rows:
            return ""
        now = now or datetime.now(wr.JST)
        st, _r = wr.state_at(rows, _when(row, now))
        v = wr.race_value(st, rid, row.get("surface"))
        key = "dirt" if row.get("surface") == "ダート" else "turf"
        first = (_central_first(day, base).get(rid[4:6]) or {}).get(key)
        return _join(_val(v["weather"]), "ダ" if key == "dirt" else "芝", first, _val(v["going"]))
    except Exception:  # noqa: BLE001 - 参考の表示(作れなければ出さない)
        return ""


def central_track(day: str, tcode: str, now: datetime | None = None, base: Path | None = None) -> str:
    """中央の一覧の場の見出しに足す字(HTML)。今の天候と芝・ダートの馬場。"""
    try:
        if not shown_on(day):
            return ""
        import weather_live_run as wr

        base = Path(base or DATA_DIR)
        rows = _read(base / f"calls_{day}.jsonl", "rows") or []
        st, _r = wr.state_at(rows, now or datetime.now(wr.JST))
        cur = st.get(str(tcode)) or {}
        first = _central_first(day, base).get(str(tcode)) or {}
        parts = [escape(_val(cur.get("weather")))] if _val(cur.get("weather")) else []
        for key, label in (("turf", "芝"), ("dirt", "ダ")):
            g = _val(cur.get(key))
            if g:
                parts.append(_join(None, label, first.get(key), g))
        return " · ".join(parts)
    except Exception:  # noqa: BLE001
        return ""


# ---- 地方 -------------------------------------------------------------------------------------------
def _nar_first(t: dict, surface: str) -> str | None:
    hs = ((t.get("history") or {}).get(f"馬場 {surface}") or [])
    return _val(hs[0].get("from")) if hs else _val(((t.get("going") or {}).get(surface)))


def nar_race(race_id: str, day: str, base: Path | None = None) -> str:
    """地方のレース詳細の見出しの下の行に足す字(HTML)。値はそのレースの発走前の値。"""
    try:
        if not shown_on(day):
            return ""
        d = _read(Path(base or DATA_DIR) / f"nar_{day}.json", "json") or {}
        r = (d.get("races") or {}).get(str(race_id)) or {}
        bp = r.get("before_post") or {}
        sf = r.get("surface") or "ダ"
        t = (d.get("tracks") or {}).get(str(race_id)[4:6]) or {}
        return _join(_val(bp.get("weather")), sf, _nar_first(t, sf), _val(bp.get("going")))
    except Exception:  # noqa: BLE001
        return ""


def nar_track(day: str, code: str, base: Path | None = None) -> str:
    """地方の一覧の場の見出しに足す字(HTML)。今の天候と馬場(芝のある場は芝も)。"""
    try:
        if not shown_on(day):
            return ""
        d = _read(Path(base or DATA_DIR) / f"nar_{day}.json", "json") or {}
        t = (d.get("tracks") or {}).get(str(code)) or {}
        parts = [escape(_val(t.get("weather")))] if _val(t.get("weather")) else []
        for sf in ("芝", "ダ"):
            g = _val(((t.get("going") or {}).get(sf)))
            if g:
                parts.append(_join(None, sf, _nar_first(t, sf), g))
        return " · ".join(parts)
    except Exception:  # noqa: BLE001
        return ""


def head_html(text: str) -> str:
    """一覧の場の見出しの横に置く形。"""
    return f"<span class='note' style='font-size:13px;font-weight:400;margin-left:8px'>{text}</span>" if text else ""
