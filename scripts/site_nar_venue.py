"""地方の場の特徴を、表示の 3着内率に足し引きする(phase305。設計 reports/phase305_nar_venue_shift_design.md 2〜4 章)。

- 3着内率 p → p' = σ(logit(p) + b)。b は config/nar_venue_shift.json の版の規則(枠 = 内・外、この場が初めて)。
  1 頭に 2 つ当たれば b を足す。勝率・連対率は同じ割合(p'/p)で動かす(勝率 ≤ 連対率 ≤ 3着内率を保つ)。
- 表示の数字だけ。行に r["venue"] = {馬番: {win, top2, top3, ids, b, kinds}} を付ける。r["horses"] とその中の dict は変えない
  (◎・印・判定・買い目・前向きの記録は元の数字のまま)。記録のファイルは書かない。
- 守り: 開催日 < from の版しか無い日は何もしない。その行を作った予想の版(nar_predictions の model_sha256)が版の
  model_sha256 と違えば掛けない(当て直した予想が同じ特徴をもう使っているかもしれない = 二重に数える)。
  表示の補正(config/nar_top3_display.json)の版が display_from と違う日も掛けない。
- 群の決め方は数えたとき(phase299 の gate.gate_groups・experience.classify・class_front.nar_level)と同じ
  (reports/phase305_logs/check_groups.py で予想の行のある日の全レースを確かめた)。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "nar_venue_shift.json"
MODEL_PATH = ROOT / "config" / "nar_model.json"
DISPLAY_PATH = ROOT / "config" / "nar_top3_display.json"
EPS = 1e-6
MIN_HEADS = 5
COND_RE = re.compile(r"(\S+)\s+\d+日目\s+(\S+)\s+(?:(.+?)\s+)?\d+頭")
DIRT = "ダート"


def load_version(race_date: str, path: Path | None = None) -> dict | None:
    """その開催日に使う版(from ≤ 開催日の最後の版)。読めない・無ければ None。"""
    try:
        data = json.loads(Path(path or CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vers = [v for v in data.get("versions", []) if v.get("from") and v["from"] <= race_date]
    return max(vers, key=lambda v: v["from"]) if vers else None


def model_sha(path: Path | None = None) -> str | None:
    """予想のファイルの sha256(小文字の hex)。読めなければ None。"""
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


def race_key(row: dict) -> tuple[str, int | None]:
    """(場の番号, 距離)。場は race_json の track_code、無ければ race_id の 5〜6 桁。"""
    race = row.get("race") or {}
    return str(race.get("track_code") or row["race_id"][4:6]), race.get("distance_m")


def _active(horses) -> list[dict]:
    return [h for h in horses or [] if not h.get("scratched") and h.get("horse_number") is not None]


def race_ok(row: dict) -> bool:
    """掛けるレースか: 予想が ok・ok_stale/新馬でない/条件の欄を読める/取消を除いて MIN_HEADS 頭以上。"""
    if row.get("status") not in ("ok", "ok_stale"):
        return False
    race = row.get("race") or {}
    cond = race.get("conditions") or ""
    if "新馬" in cond or "新馬" in (race.get("race_name") or ""):
        return False
    if not COND_RE.search(cond):
        return False
    return len(_active(row.get("horses"))) >= MIN_HEADS


def gate_sides(numbers: list[int]) -> dict[int, str]:
    """馬番 → "内"・"中"・"外"。馬番の小さい順の順位 i(1〜n)で 内 = i ≤ n/3、外 = i > 2n/3(cf.group と同じ式)。"""
    nums = sorted(int(x) for x in numbers)
    n = len(nums)
    out = {}
    for i, num in enumerate(nums, start=1):
        out[num] = "内" if i <= n / 3 else ("外" if i > n * 2 / 3 else "中")
    return out


def past_runs(conn, horse_ids, race_date: str) -> dict[str, list[tuple]]:
    """{horse_id: [(日付, 場の番号, 芝ダ), …]}(開催日より前の日の走、日付の順)。
    走 = 単勝オッズが数で > 0 か、着順が数(experience.past_index と同じ。数に直せない値の行は走でない)。同じ (馬, race_id) は 1 走。"""
    ids = sorted({h for h in horse_ids if h})
    seen: dict[tuple, tuple] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ("SELECT e.horse_id, e.race_id, r.date, r.track_code, r.surface, e.finish_position, e.win_odds "
             "FROM entries e JOIN races r ON r.race_id = e.race_id "
             f"WHERE e.horse_id IN ({','.join('?' * len(part))}) AND r.date < ?")
        for row in conn.execute(q, [*part, race_date]):
            hid, rid, d, tc, surf, fin, odds = tuple(row)
            if not hid or not d:
                continue
            try:
                has_odds = odds is not None and float(odds) > 0
                fin = None if fin is None else int(fin)
            except (TypeError, ValueError):
                continue
            if not has_odds and fin is None:
                continue
            if (hid, rid) in seen:
                continue
            seen[(hid, rid)] = (str(d), str(tc or ""), surf)
    out: dict[str, list[tuple]] = {}
    for (hid, rid), x in sorted(seen.items(), key=lambda kv: (kv[1][0], kv[0][1])):
        out.setdefault(hid, []).append(x)
    return out


def first_timers(runs: dict, horse_ids, code: str) -> set[str]:
    """この場が初めての馬: 走が 2 以上で、この場(同じ場の番号・ダート)の走が 0(experience.classify の経験 2 と同じ)。"""
    out = set()
    for h in horse_ids:
        rs = runs.get(h) or []
        if len(rs) >= 2 and not any(tc == code and surf == DIRT for _, tc, surf in rs):
            out.add(h)
    return out


def shift(p: float, b: float) -> float:
    p = min(max(float(p), EPS), 1 - EPS)
    return 1.0 / (1.0 + math.exp(-(math.log(p / (1 - p)) + b)))


def race_shift(row: dict, version: dict, firsts: set[str]) -> dict[int, dict]:
    """1 レースの足し引き(DB を引かない)。当たった馬だけ {馬番: {top3, win, top2, ids, b}}。"""
    if not race_ok(row):
        return {}
    code, dist = race_key(row)
    act = _active(row.get("horses"))
    sides = None
    hit: dict[int, list] = {}
    for rule in version.get("rules", []):
        if str(rule.get("code")) != code:
            continue
        kind = rule.get("kind")
        if kind == "gate":
            if rule.get("dist") is not None and rule["dist"] != dist:
                continue
            if sides is None:
                sides = gate_sides([h["horse_number"] for h in act])
            bs = rule.get("b") or {}
            for h in act:
                side = sides[int(h["horse_number"])]
                if side in ("外", "内") and side in bs:
                    hit.setdefault(int(h["horse_number"]), []).append((rule["id"], float(bs[side]), kind))
        elif kind == "first":
            for h in act:
                if h.get("horse_id") and h["horse_id"] in firsts:
                    hit.setdefault(int(h["horse_number"]), []).append((rule["id"], float(rule.get("b") or 0.0), kind))
    out: dict[int, dict] = {}
    by_num = {int(h["horse_number"]): h for h in act}
    for num, lst in hit.items():
        h = by_num[num]
        b = sum(x for _, x, _ in lst)
        if b == 0 or h.get("top3") is None:
            continue
        p = float(h["top3"])
        p2 = shift(p, b)
        k = p2 / p if p > 0 else None

        def scale(v, cap):
            if v is None or k is None:
                return v
            return min(float(v) * k, cap)

        top2 = scale(h.get("top2"), p2)
        win = scale(h.get("win"), top2 if top2 is not None else p2)
        out[num] = {"top3": p2, "win": win, "top2": top2, "ids": [i for i, _, _ in lst], "b": b,
                    "kinds": sorted({k for _, _, k in lst})}
    return out


def _first_codes(version: dict) -> set[str]:
    return {str(r.get("code")) for r in version.get("rules", []) if r.get("kind") == "first"}


def attach(rows: list[dict], conn, config_path: Path | None = None, display_path: Path | None = None) -> dict:
    """各行に r["venue"] を付ける(当たった馬がいるレースだけ)。r["horses"] は変えない。返す物は件数。
    版の model_sha256 がその行を作った予想の版(nar_predictions の model_sha256)と違う行・版の display_from が
    その日の表示の補正の版と違う日は掛けない(量は「その予想 + その表示の補正」の数字に合わせて決めた物なので、
    元の数字の作りが替わったら止める。行ごと・日ごとに比べるので、予想が替わった後も前の日のページは変わらない)。
    DB を引くのは、初めての規則の場のレースがある開催日ごとに 1 回。
    過去走を読めない(conn が None・その日の DB の読みに失敗)ときは、初めての規則の場のその日のレースは何も掛けない
    (枠だけ半分掛けることはしない。errors にレース数を足す)。初めての規則の無い場は DB を使わないので掛かる。"""
    cnt = {"races": 0, "horses": 0, "errors": 0, "skipped": {"no_version": 0, "model_changed": 0, "display_changed": 0}}
    vers: dict[str, dict | None] = {}
    disp: dict[str, str | None] = {}
    todo: dict[str, list[tuple[dict, dict]]] = {}
    for r in rows:
        r.pop("venue", None)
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
            todo.setdefault(d, []).append((r, v))
        except Exception:  # noqa: BLE001 - 1 レースの失敗でほかを落とさない
            cnt["errors"] += 1
    for d, lst in todo.items():
        need: list[tuple[dict, dict]] = []
        for r, v in lst:
            try:
                if race_ok(r) and race_key(r)[0] in _first_codes(v):
                    need.append((r, v))
            except Exception:  # noqa: BLE001
                pass
        runs, db_failed = {}, False
        if need:
            try:
                if conn is None:
                    raise RuntimeError("DB が無い")
                ids = {h.get("horse_id") for r, _ in need for h in _active(r.get("horses"))}
                runs = past_runs(conn, ids, d)
            except Exception:  # noqa: BLE001
                db_failed = True
        need_ids = {id(r) for r, _ in need}
        for r, v in lst:
            try:
                firsts: set[str] = set()
                if id(r) in need_ids:
                    if db_failed:
                        cnt["errors"] += 1
                        continue
                    code = race_key(r)[0]
                    firsts = first_timers(runs, [h.get("horse_id") for h in _active(r.get("horses")) if h.get("horse_id")], code)
                res = race_shift(r, v, firsts)
                if res:
                    r["venue"] = res
                    cnt["races"] += 1
                    cnt["horses"] += len(res)
            except Exception:  # noqa: BLE001
                cnt["errors"] += 1
    return cnt


KIND_WORDS = (("gate", "枠の有利不利"), ("first", "初コースの不利"))  # 画面の注記に使う言葉(当たった規則の種類の順)


def words(venue: dict | None) -> str:
    """そのレースで当たった規則の種類を画面の言葉で(例「枠の有利不利と初コースの不利」)。当たりが無ければ空。"""
    kinds = {k for x in (venue or {}).values() for k in x.get("kinds", [])}
    return "と".join(w for k, w in KIND_WORDS if k in kinds)


def shown(r: dict, h: dict, key: str) -> float | None:
    """表示に使う数字(key = win・top2・top3)。足し引きの当たった馬はその値、ほかは元の値。"""
    v = r.get("venue") or {}
    n = h.get("horse_number")
    x = v.get(n) if n in v else v.get(str(n))
    return x[key] if x is not None else h.get(key)
