"""地方の「今日の馬場での実績」を、表示の 3着内率に足し引きする(phase313。設計 reports/phase313_nar_going_record_shift_design.md 1〜3 章)。

- 材料 g_own = その馬の「今日の馬場の群(良・稍重・重不良)」での正規化着順の平均 − 全体の平均(縮小 k = 3 で全体へ寄せる)。
  前日までの 365 日の地方の走だけ(phase306 の GoingHistory・phase308 の build_own と同じ: 走 = 単勝オッズと馬の ID がある馬、
  2 頭未満のレースは飛ばす、ばんえいは除く、芝の走も入る、正規化着順 = (着順 − 1)/(頭数 − 1)、着順なし = 1.0、
  全体の平均には群の分からない走も入る)。
- 側: 今日の群で 1 走以上ある馬のうち、g_own ≤ 境の下 = 良い側、≥ 境の上 = 悪い側(境は phase308 の counts の値)。
  真ん中・今日の群で走ったことの無い馬・horse_id の無い馬は動かさない。
- 今日の群 = そのレースの発走前の馬場(phase289 の記録 data/weather_live/nar_<日>.json の before_post。画面の天候・馬場の行と
  同じ値)。無ければ動かさない。ダートだけ(芝 = 盛岡の芝は動かさない)。正式の結果の馬場・出馬表の馬場の欄は読まない。
- 3着内率 p → p' = σ(logit(p) + b)。b は側ごとの定数 2 つ(config/nar_going_shift.json の版)。場の特徴の足し引き(phase305)の
  当たった馬は b を足す(元の数字から σ(logit(p) + b_305 + b_313))。勝率・連対率は同じ割合(p'/p)で動かす
  (勝率 ≤ 連対率 ≤ 3着内率を保つ)。
- 表示の数字だけ。行に r["going"] = {馬番: {b, side, g, top3, win, top2}} を付ける(top3・win・top2 は phase305 と合わせた
  画面の数字)。r["horses"]・r["venue"] とその中の dict は変えない(◎・印・判定・買い目・前向きの記録は元の数字のまま)。
  記録のファイルは書かない。attach は site_nar_venue.attach の後に呼ぶ(r["venue"] を読むため)。
- 守り(phase305 と同じ 5 つ): 開催日 < from の版しか無い日は何もしない/その行を作った予想の版(nar_predictions の
  model_sha256)が版の値と違う行は掛けない/表示の補正の版が display_from と違う日は掛けない/過去走を読めないときは
  その日のレースに掛けない(errors に数える)/作れなければ足し引きなし(呼び手が record_errors に数える)。
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date as _date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "nar_going_shift.json"
MODEL_PATH = ROOT / "config" / "nar_model.json"
DISPLAY_PATH = ROOT / "config" / "nar_top3_display.json"
EPS = 1e-6
OWN_K = 3.0  # phase306 の OWN_K
WINDOW_DAYS = 365  # nar_model.WINDOW_DAYS
BANEI = "65"
GROUP_OF = {"良": "良", "稍重": "稍重", "重": "重不良", "不良": "重不良"}  # phase306 の group_of
SIDES = ("良い側", "悪い側")
DIRT = "ダ"  # phase289 の記録の surface
WORD = "今日の馬場での実績"  # 画面の注記に使う言葉(言葉はユーザーに聞く。設計 3 章)


# ---- 版 ------------------------------------------------------------------------------------------------
def load_version(race_date: str, path: Path | None = None) -> dict | None:
    """その開催日に使う版(from ≤ 開催日の最後の版)。読めない・無ければ None。"""
    try:
        data = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vers = [v for v in data.get("versions", []) if v.get("from") and v["from"] <= race_date]
    return max(vers, key=lambda v: v["from"]) if vers else None


def model_sha(path: Path | None = None) -> str | None:
    try:
        return hashlib.sha256(Path(path or MODEL_PATH).read_bytes()).hexdigest()
    except OSError:
        return None


def display_from(race_date: str, path: Path | None = None) -> str | None:
    """その開催日に使う 3着内率の表示の補正(phase73)の版の from(nar_display.load_top3_display と同じ選び方)。無ければ None。"""
    try:
        data = json.loads(Path(path or DISPLAY_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vers = [v["from"] for v in data.get("versions", []) if v.get("from") and v["from"] <= race_date]
    return max(vers) if vers else None


# ---- 今日の群(発走前の馬場) ------------------------------------------------------------------------------
def weather_dir() -> Path:
    """phase289 の記録の置き場。画面の天候・馬場の行(site_weather)と同じ場所を、呼ぶたびに読む。"""
    try:
        import site_weather
        return Path(site_weather.DATA_DIR)
    except Exception:  # noqa: BLE001
        return ROOT / "data" / "weather_live"


def group_of(going) -> str | None:
    return GROUP_OF.get(going) if isinstance(going, str) else None


def today_groups(day: str, base: Path | None = None) -> dict[str, dict]:
    """{race_id: {"grp": 群 or None, "surface": 面}}(phase289 の記録の races)。記録が無い・壊れていれば空。
    群はダートで、発走前の馬場の値が 良・稍重・重・不良 のときだけ。「確認できない」・結果の馬場は使わない。"""
    try:
        d = json.loads((Path(base or weather_dir()) / f"nar_{day}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for rid, r in (d.get("races") or {}).items():
        r = r or {}
        bp = r.get("before_post") or {}
        g = bp.get("going")
        val = g.get("value") if isinstance(g, dict) else None
        sf = r.get("surface")
        out[str(rid)] = {"grp": group_of(val) if sf == DIRT else None, "surface": sf}
    return out


# ---- 過去走と g_own ------------------------------------------------------------------------------------
def _finish_norm(fin, head: int) -> float:
    """nar_model._finish_norm と同じ(着順なし = 1.0)。"""
    if not fin:
        return 1.0
    return (fin - 1) / (head - 1) if head > 1 else 0.0


def past_runs(conn, horse_ids, lo: str, hi: str) -> dict[str, list[tuple[int, str | None, float]]]:
    """{horse_id: [(日付の序数, 群, 正規化着順), …]}(lo ≤ 日付 < hi の地方の走、日付の順)。
    nar_model._iter_races と同じ読み方: 走 = 単勝オッズと馬の ID がある馬、頭数 = そのレースの走の数、2 頭未満は飛ばす。
    ばんえい(場 65)と日付の無いレースは除く。芝ダは分けない。"""
    ids = sorted({h for h in horse_ids if h})
    mine: dict[str, list] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ("SELECT e.race_id, e.horse_id, e.finish_position, e.win_odds, r.date, r.track_condition "
             "FROM entries e JOIN races r ON r.race_id = e.race_id "
             f"WHERE e.horse_id IN ({','.join('?' * len(part))}) AND r.date IS NOT NULL AND r.date >= ? AND r.date < ? "
             "AND substr(r.race_id,5,2) <> ?")
        for rid, hid, fin, odds, d, cond in conn.execute(q, [*part, lo, hi, BANEI]):
            if odds and hid:
                mine.setdefault(rid, []).append((hid, fin, d, cond))
    rids = sorted(mine)
    head: dict[str, int] = {}
    for i in range(0, len(rids), 500):
        part = rids[i:i + 500]
        for rid, hid, odds in conn.execute(
                f"SELECT race_id, horse_id, win_odds FROM entries WHERE race_id IN ({','.join('?' * len(part))})", part):
            if odds and hid:
                head[rid] = head.get(rid, 0) + 1
    out: dict[str, list] = {}
    for rid in rids:
        n = head.get(rid, 0)
        if n < 2:
            continue
        for hid, fin, d, cond in mine[rid]:
            out.setdefault(hid, []).append((_date.fromisoformat(str(d)).toordinal(), group_of(cond), _finish_norm(fin, n)))
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


def g_own(runs: list[tuple[int, str | None, float]], day: str, grp: str) -> tuple[float, int] | None:
    """(g_own, 今日の群での走の数)。前日までの 365 日(序数が 今日 − 365 以上・今日より前)の走だけを使う。走が無ければ None。"""
    o = _date.fromisoformat(day).toordinal()
    rs = [(g, fn) for od, g, fn in runs if o - WINDOW_DAYS <= od < o]
    if not rs:
        return None
    m_all = sum(fn for _, fn in rs) / len(rs)
    ing = [fn for g, fn in rs if g == grp]
    return (sum(ing) + OWN_K * m_all) / (len(ing) + OWN_K) - m_all, len(ing)


def side_of(g: tuple[float, int] | None, version: dict) -> str | None:
    """良い側(g ≤ 境の下)・悪い側(g ≥ 境の上)・None(真ん中・今日の群で走ったことが無い)。"""
    if g is None or g[1] < 1:
        return None
    th = version.get("thresholds") or {}
    if g[0] <= float(th["lo"]):
        return "良い側"
    if g[0] >= float(th["hi"]):
        return "悪い側"
    return None


# ---- 足し引き ---------------------------------------------------------------------------------------
def shift(p: float, b: float) -> float:
    p = min(max(float(p), EPS), 1 - EPS)
    return 1.0 / (1.0 + math.exp(-(math.log(p / (1 - p)) + b)))


def values(h: dict, b_total: float) -> dict | None:
    """元の数字(h)に b_total を掛けた画面の数字 {top3, win, top2}。3着内率が無ければ None。"""
    if h.get("top3") is None:
        return None
    p = float(h["top3"])
    p2 = shift(p, b_total)
    k = p2 / p if p > 0 else None

    def scale(v, cap):
        if v is None or k is None:
            return v
        return min(float(v) * k, cap)

    top2 = scale(h.get("top2"), p2)
    win = scale(h.get("win"), top2 if top2 is not None else p2)
    return {"top3": p2, "win": win, "top2": top2}


def _active(horses) -> list[dict]:
    return [h for h in horses or [] if not h.get("scratched") and h.get("horse_number") is not None]


def _venue_b(r: dict, num: int) -> float:
    v = r.get("venue") or {}
    x = v.get(num) if num in v else v.get(str(num))
    return float(x.get("b") or 0.0) if x else 0.0


def race_shift(row: dict, version: dict, grp: str, runs: dict, day: str) -> dict[int, dict]:
    """1 レースの足し引き(DB を引かない)。当たった馬だけ {馬番: {b, side, g, n_in, top3, win, top2}}。"""
    bs = version.get("b") or {}
    out: dict[int, dict] = {}
    for h in _active(row.get("horses")):
        hid = h.get("horse_id")
        if not hid:
            continue
        g = g_own(runs.get(hid) or [], day, grp)
        side = side_of(g, version)
        if side is None or side not in bs:
            continue
        num = int(h["horse_number"])
        b = float(bs[side])
        vals = values(h, _venue_b(row, num) + b)
        if vals is None:
            continue
        out[num] = {"b": b, "side": side, "g": g[0], "n_in": g[1], **vals}
    return out


def attach(rows: list[dict], conn, config_path: Path | None = None, display_path: Path | None = None,
           weather_base: Path | None = None) -> dict:
    """各行に r["going"] を付ける(当たった馬がいるレースだけ)。r["horses"]・r["venue"] は変えない。返す物は件数。
    DB を引くのは 1 回(当たりうるレースのある全部の開催日の馬をまとめて)。読めなければ当たりうるレースは何も掛けない
    (errors にレース数を足す)。"""
    cnt = {"races": 0, "horses": 0, "errors": 0,
           "skipped": {"no_version": 0, "model_changed": 0, "display_changed": 0, "status": 0, "no_going": 0, "turf": 0}}
    vers: dict[str, dict | None] = {}
    disp: dict[str, str | None] = {}
    grps: dict[str, dict] = {}
    todo: list[tuple[dict, dict, str]] = []
    for r in rows:
        r.pop("going", None)
        try:
            d = r["race_date"]
            if d not in vers:
                vers[d] = load_version(d, config_path)
            v = vers[d]
            if v is None:
                cnt["skipped"]["no_version"] += 1
                continue
            if not r.get("model_sha256") or v.get("model_sha256") != r["model_sha256"]:
                cnt["skipped"]["model_changed"] += 1
                continue
            if v.get("display_from") is not None:
                if d not in disp:
                    disp[d] = display_from(d, display_path)
                if disp[d] != v["display_from"]:
                    cnt["skipped"]["display_changed"] += 1
                    continue
            if r.get("status") not in ("ok", "ok_stale"):
                cnt["skipped"]["status"] += 1
                continue
            if d not in grps:
                grps[d] = today_groups(d, weather_base)
            t = grps[d].get(str(r["race_id"])) or {}
            if t.get("surface") not in (None, DIRT):
                cnt["skipped"]["turf"] += 1
                continue
            if not t.get("grp"):
                cnt["skipped"]["no_going"] += 1
                continue
            todo.append((r, v, t["grp"]))
        except Exception:  # noqa: BLE001 - 1 レースの失敗でほかを落とさない
            cnt["errors"] += 1
    if not todo:
        return cnt
    try:
        if conn is None:
            raise RuntimeError("DB が無い")
        days = sorted({r["race_date"] for r, _, _ in todo})
        lo = (_date.fromisoformat(days[0]) - timedelta(days=WINDOW_DAYS)).isoformat()
        ids = {h.get("horse_id") for r, _, _ in todo for h in _active(r.get("horses"))}
        runs = past_runs(conn, ids, lo, days[-1])
    except Exception:  # noqa: BLE001
        cnt["errors"] += len(todo)
        return cnt
    for r, v, grp in todo:
        try:
            res = race_shift(r, v, grp, runs, r["race_date"])
            if res:
                r["going"] = res
                cnt["races"] += 1
                cnt["horses"] += len(res)
        except Exception:  # noqa: BLE001
            cnt["errors"] += 1
    return cnt


# ---- 画面 ----------------------------------------------------------------------------------------------
def words(going: dict | None) -> str:
    """そのレースに当たりがあれば注記の言葉(「今日の馬場での実績」)。無ければ空。"""
    return WORD if going else ""


def note_words(venue_words: str | None, going: dict | None) -> str:
    """場の特徴(phase305)の言葉と合わせた注記の「…」(例「枠の有利不利と今日の馬場での実績」)。どちらも無ければ空。"""
    return "と".join(w for w in (venue_words or "", words(going)) if w)


def shown(r: dict, h: dict, key: str):
    """表示に使う数字(key = win・top2・top3)。この足し引きの当たった馬はその値(phase305 と合わせた値)、
    無ければ phase305 の値、どちらも無ければ元の値。"""
    n = h.get("horse_number")
    for k in ("going", "venue"):
        v = r.get(k) or {}
        x = v.get(n) if n in v else v.get(str(n))
        if x is not None and x.get(key) is not None:
            return x[key]
    return h.get(key)
