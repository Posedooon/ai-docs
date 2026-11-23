"""phase325 門: 観測所の風が、その場のレースの上がり 3F を遅らせているか(設計 reports/phase325_wind_design.md 4 章・7.1・7.2)。

記述だけ(研究方針 15 章 A2)。門は主の場を選ばない(7.1 の 5): 主は候補の 7 場の全部で作る。門の結果は場ごとの記述・
向きの守り(7.1 の 6)・主の「閉じるか相談か」の分かれ目(7.1 の 3 の 4)にだけ使う。

- 読むのは keiba_jv_old.db の races と races_jv の決めた列だけ(着順・オッズ・通過順・払戻の表には触らない)。窓は W。
- 1 回だけ: reports/phase325_logs/gate.json か gate.json.partial があれば止まる。印(.partial)は読み始める前に置く。
- 台帳 6 章の表の行で 3 つ目の欄が「**phase325 門の用途の行」で始まり、この道具の sha256 の頭 12 字を含む行がちょうど 1 つ、
  道具と部品に未コミットの変更が無く、風の表の sha256 が parse_counts.json と設計 10 章の頭 12 字の両方と同じときだけ動く。
- やり直しは 7.1 の 6 の向きの直しのときだけ(--attempt 2。前の gate.json は消さず gate_run2.json に書く。台帳に
  「**phase325 門のやり直しの行」で新しい sha256 の頭 12 字を含む行がちょうど 1 つ要る。3 回目は無い)。

使い方(出力はファイルに utf-8 で書く。`python -I` では画面の文字が化ける):
  uv run python scripts/phase325_gate.py check    下見(何度でも)。上がりの値は読まず、除く数と件数だけ → gate_check.json
  uv run python scripts/phase325_gate.py run      門を 1 回 → gate.json
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import math
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase222_class_split as c2  # noqa: E402  クラスの COND・GRADED(7.1 の 1)
import phase230_market_map as p230  # noqa: E402  距離の DIST_BANDS・馬場の GOING(7.1 の 1)
import phase325_jma_fetch as jf  # noqa: E402  窓 W・場 × 開催日・発走時刻の行・観測所
from phase322_turn_direction import Boot  # noqa: E402  開催日ブロックの引き直し

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase325_logs"
OUT, PARTIAL = LOGS / "gate.json", LOGS / "gate.json.partial"
OUT2, PARTIAL2 = LOGS / "gate_run2.json", LOGS / "gate_run2.json.partial"
CHECK_OUT = LOGS / "gate_check.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
USE_MARK, RETRY_MARK = "phase325 門の用途の行", "phase325 門のやり直しの行"
WIND_SHA12 = "f25dc6510dd1"  # 設計 10 章に書いた風の表の csv の sha256 の頭(build をやり直すと parse_counts.json と一緒に変わるため)
OLD_DB = ROOT / "keiba_jv_old.db"
WIND_CSV = ROOT / "data" / "wind" / "wind_10min.csv.gz"
PARSE_COUNTS = ROOT / "data" / "wind" / "parse_counts.json"
DEPS = ("scripts/phase222_class_split.py", "scripts/phase230_market_map.py", "scripts/phase322_turn_direction.py",
        "scripts/phase325_jma_fetch.py")
N_BOOT, SEED, CHUNK = 10_000, 0, 2_000

# 段 0 の表(reports/phase325_logs/stage0_stations.md)の直線の向き = 馬が向かう方位(北から時計回りの度)
STRAIGHT_DEG = {"01": 0.0, "02": 120.0, "03": 20.0, "04": 255.0, "05": 270.0, "06": 10.0, "07": 235.0, "08": 50.0,
                "09": 280.0, "10": 165.0}
MAIN = ("02", "04", "05", "06", "07", "08", "09")  # 主の候補 7 場(福島は 11/23 に副のまま。設計 8 章の 5)
GOING_CODE = {"1": "良", "2": "稍重", "3": "重", "4": "不良"}  # turf_cond・dirt_cond → phase230 の GOING の鍵(7.1 の 1)
CLASS_BAND = {"新馬": "新馬・未勝利", "未勝利": "新馬・未勝利", "1勝": "1勝・2勝", "2勝": "1勝・2勝",
              "3勝": "3勝・OP・重賞", "OP": "3勝・OP・重賞", "重賞": "3勝・OP・重賞"}
JUMP_TYPES = ("18", "19")
RACE_COLS = ("race_id", "date", "track_code", "surface", "distance_m")
JV_COLS = ("type_code", "cond_code", "grade_code", "turf_cond", "dirt_cond", "kai", "post_time", "last_3f", "holdout")
WIND_HEADER = ["venue", "block", "date", "label", "speed", "dir_deg", "calm", "gust", "gust_dir_deg"]
# 出す物はこれだけ(7.1 の 5 の ④・7.2)。ペース・脚質・着順・前半の時計は出さない
OUT_KEYS = {"made_at", "git_head", "attempt", "code_sha256", "wind_csv_sha256", "rows_sha256", "window", "n_boot", "seed",
            "venues", "dropped", "single_race_cell_races", "direction_guard"}
VENUE_KEYS = {"name", "role", "slope_sec_per_mps", "ci95", "races_used", "days_used", "races_flat", "share_used", "passed",
              "negative_ci"}


# ---- 1 レースの値 -------------------------------------------------------------------------------------------------
def head_wind(speed: float, dir_deg: float | None, calm: bool, straight_deg: float) -> float:
    """向かい風の成分 h(m/s、+ が向かい風)。気象庁の風向は「風の来る向き」なので、馬の向かう方位から来る風が +speed。静穏は 0。"""
    if calm:
        return 0.0
    return speed * math.cos(math.radians(dir_deg - straight_deg))


def class_band(cond_code: str | None, grade_code: str | None) -> str | None:
    """phase222 の 7 つ(重賞は grade_code、ほかは cond_code)を 3 帯に。どちらにも当たらなければ None。"""
    cls = "重賞" if (grade_code or "").strip() in c2.GRADED else c2.COND.get((cond_code or "").strip())
    return CLASS_BAND.get(cls) if cls else None


def going_band(surface: str, turf_cond: str | None, dirt_cond: str | None) -> str | None:
    """芝は turf_cond、ダートは dirt_cond の 1〜4 を phase230 の GOING の 3 帯に。0・空は None。"""
    code = (turf_cond if surface == "芝" else dirt_cond) or ""
    return p230.going_band(GOING_CODE.get(code.strip()))


# ---- 読む ---------------------------------------------------------------------------------------------------------
def load_races(db: Path, values: bool = True) -> list[dict]:
    """W の中央のレースの決めた列だけ(races と races_jv)。取り置きの印(holdout)の行があれば止まる。
    values=False(下見)は上がり 3F の値を読まず、空でなければ 1、空なら空にする(SQL の中で置き換える)。"""
    jv = [("CASE WHEN j.last_3f IS NULL THEN NULL ELSE 1 END" if (c == "last_3f" and not values) else f"j.{c}") for c in JV_COLS]
    sql = ("SELECT " + ", ".join(f"r.{c}" for c in RACE_COLS) + ", " + ", ".join(jv)
           + " FROM races r JOIN races_jv j ON j.race_id = r.race_id"
           " WHERE r.date BETWEEN ? AND ? AND r.track_code BETWEEN '01' AND '10' ORDER BY r.date, r.race_id")
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(sql, jf.WIN_W).fetchall()
    finally:
        conn.close()
    out = [dict(zip(RACE_COLS + JV_COLS, r)) for r in rows]
    held = [r["race_id"] for r in out if r["holdout"]]
    if held:
        raise SystemExit(f"取り置きの印(holdout)の行が W にある: {held[:3]}")
    return out


def load_wind(path: Path) -> dict[tuple[str, str, str], tuple[float | None, float | None, bool]]:
    """読み解いた風の表 → (場, 日, 札) → (風速, 風の来る向き, 静穏)。確認できない値は None のまま。"""
    out = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh)
        header = next(rd)
        if header != WIND_HEADER:
            raise SystemExit(f"風の表の列が思っていた物と違う: {header}")
        for venue, _block, day, label, speed, deg, calm, _gust, _gdeg in rd:
            out[(venue, day, label)] = (float(speed) if speed else None, float(deg) if deg else None, calm == "1")
    return out


# ---- 門の行 -------------------------------------------------------------------------------------------------------
def prepare(races: list[dict], wind: dict) -> tuple[list[dict], Counter, Counter, Counter]:
    """レース → 門の行(場・開催日のブロック・マス・上がり 3F・h)。除いた数(理由ごと・場 × 理由ごと)と、場ごとの平地のレースの数
    (割合の分母)。"""
    rows, drop, drop_v, flat = [], Counter(), Counter(), Counter()

    def _drop(v: str, why: str) -> None:
        drop[why] += 1
        drop_v[f"{v} {why}"] += 1

    for r in races:
        v = r["track_code"]
        if (r["type_code"] or "").strip() in JUMP_TYPES:
            continue  # 障害は数えない(分母にも入れない)
        flat[v] += 1
        surface = r["surface"]
        if surface not in ("芝", "ダート"):
            _drop(v, "芝ダが読めない")
            continue
        if v == "04" and surface == "芝" and r["distance_m"] == 1000:
            _drop(v, "新潟の芝 1000m(直線)")
            continue
        dist, going = p230.dist_band(r["distance_m"]), going_band(surface, r["turf_cond"], r["dirt_cond"])
        cls = class_band(r["cond_code"], r["grade_code"])
        if dist is None or going is None or cls is None:
            _drop(v, "帯に入らない")
            continue
        if r["last_3f"] is None:
            _drop(v, "上がりが空")
            continue
        try:
            label = jf.label_after(r["post_time"] or "")
        except ValueError:
            _drop(v, "発走時刻が空か読めない")
            continue
        w = wind.get((v, r["date"], label))
        if w is None:
            _drop(v, "風の行が無い")
            continue
        speed, deg, calm = w
        if speed is None or (not calm and deg is None):
            _drop(v, "風が確認できない")
            continue
        rows.append({"venue": v, "block": (v, r["date"]), "cell": (v, surface, dist, going, cls, r["date"][:4], int(r["kai"])),
                     "y": float(r["last_3f"]), "h": head_wind(speed, deg, calm, STRAIGHT_DEG[v]), "race_id": r["race_id"]})
    return rows, drop, drop_v, flat


def keep_cells(rows: list[dict]) -> tuple[list[dict], int]:
    """マスに 2 レース以上ある行だけ(1 レースのマスは差が必ず 0 になり、傾きを 0 に寄せるため。4 章)。戻りの 2 つ目は落とした数。"""
    n = Counter(r["cell"] for r in rows)
    kept = [r for r in rows if n[r["cell"]] >= 2]
    return kept, len(rows) - len(kept)


def _slopes(wm: np.ndarray, a1: np.ndarray, ay: np.ndarray, ah: np.ndarray, byh: np.ndarray, bhh: np.ndarray) -> np.ndarray:
    """重み(回 × ブロック)ごとのマスの中の傾き Σ(ỹ h̃) / Σ h̃²。マスの平均は、その回の重みで上がり 3F と h の両方から引く。"""
    s1, sy, sh = wm @ a1, wm @ ay, wm @ ah
    syh, shh = wm @ byh, wm @ bhh
    with np.errstate(invalid="ignore", divide="ignore"):
        cyh = np.where(s1 > 0, sy * sh / s1, 0.0).sum(axis=1)
        chh = np.where(s1 > 0, sh * sh / s1, 0.0).sum(axis=1)
        return (syh - cyh) / (shh - chh)


def venue_slope(rows_v: list[dict], n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """1 場の傾き(秒 / (m/s))と、開催日ブロックを引き直した 95% 区間。行はマスで落とした後の物。"""
    blocks = sorted({r["block"] for r in rows_v})
    cells = sorted({r["cell"] for r in rows_v})
    bi, ci = {b: i for i, b in enumerate(blocks)}, {c: i for i, c in enumerate(cells)}
    b = np.array([bi[r["block"]] for r in rows_v], dtype=np.int64)
    c = np.array([ci[r["cell"]] for r in rows_v], dtype=np.int64)
    y = np.array([r["y"] for r in rows_v], dtype=np.float64)
    h = np.array([r["h"] for r in rows_v], dtype=np.float64)
    nb, nc = len(blocks), len(cells)
    a1, ay, ah = np.zeros((nb, nc)), np.zeros((nb, nc)), np.zeros((nb, nc))
    np.add.at(a1, (b, c), 1.0)
    np.add.at(ay, (b, c), y)
    np.add.at(ah, (b, c), h)
    byh, bhh = np.bincount(b, weights=y * h, minlength=nb), np.bincount(b, weights=h * h, minlength=nb)
    point = float(_slopes(np.ones((1, nb)), a1, ay, ah, byh, bhh)[0])
    boot = Boot(b, nb, n_boot=n_boot, seed=seed)
    est = np.concatenate([_slopes(boot.W[i:i + CHUNK].astype(np.float64), a1, ay, ah, byh, bhh) for i in range(0, n_boot, CHUNK)])
    est = est[np.isfinite(est)]
    ci95 = [round(float(np.quantile(est, 0.025)), 5), round(float(np.quantile(est, 0.975)), 5)] if est.size else None
    return {"slope": round(point, 5) if math.isfinite(point) else None, "ci95": ci95, "races": len(rows_v), "days": nb}


def direction_guard(venues: dict) -> dict:
    """7.1 の 6: 区間がまるごと 0 より下の場。1 場は止めて地図と風向を見直してから聞く、2 場以上は向きの計算を疑い全体を止める。"""
    neg = [v for v, d in venues.items() if d["negative_ci"]]
    if not neg:
        action = "なし"
    elif len(neg) == 1:
        action = "止める: その場の直線の 2 点を読み直し、風向の列を 1 日分見直してから聞く"
    else:
        action = "全体を止める: 向きの計算(風の来る向き・テスト 1)を疑う"
    return {"negative_ci_venues": neg, "action": action}


def compute(races: list[dict], wind: dict, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """門の本体(読む・守りは run が行う)。出す鍵は OUT_KEYS と VENUE_KEYS の中だけ。"""
    rows, drop, _drop_v, flat = prepare(races, wind)
    kept, single = keep_cells(rows)
    venues = {}
    for v in sorted(jf.STATIONS):
        rows_v = [r for r in kept if r["venue"] == v]
        s = venue_slope(rows_v, n_boot, seed) if rows_v else {"slope": None, "ci95": None, "races": 0, "days": 0}
        lo, hi = (s["ci95"] if s["ci95"] else (None, None))
        venues[v] = {"name": jf.STATIONS[v][0], "role": "主の候補" if v in MAIN else "副", "slope_sec_per_mps": s["slope"],
                     "ci95": s["ci95"], "races_used": s["races"], "days_used": s["days"], "races_flat": flat[v],
                     "share_used": round(s["races"] / flat[v], 4) if flat[v] else None,
                     "passed": bool(lo is not None and lo > 0), "negative_ci": bool(hi is not None and hi < 0)}
    digest = hashlib.sha256(json.dumps(sorted((r["race_id"], list(r["cell"]), r["y"], round(r["h"], 6)) for r in kept),
                                       ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"window": list(jf.WIN_W), "n_boot": n_boot, "seed": seed, "venues": venues, "dropped": dict(drop.most_common()),
            "single_race_cell_races": single, "rows_sha256": digest, "direction_guard": direction_guard(venues)}


# ---- 守りと入口 ---------------------------------------------------------------------------------------------------
def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def use_rows(text: str, sha12: str, mark: str = USE_MARK) -> list[str]:
    """台帳の表の行で、3 つ目の欄が「**」+ 印で始まり、道具の sha256 の頭 12 字を含む行(説明文に印があっても数えない)。"""
    out = []
    for line in text.splitlines():
        cells = line.split("|")
        if line.startswith("| ") and len(cells) > 3 and cells[3].strip().startswith("**" + mark) and sha12 in line:
            out.append(line)
    return out


def file_sha_gz(p: Path) -> str:
    """gzip の中身(読み解いた csv のバイト列)の sha256。parse_counts.json の sha256_csv と同じ物を測る。"""
    return hashlib.sha256(gzip.decompress(p.read_bytes())).hexdigest()


def code_guard() -> tuple[str, dict[str, str]]:
    """道具と部品に未コミットの変更が無いか。戻りは道具の sha256 と、道具と部品の sha256。"""
    paths = [str(THIS.relative_to(ROOT)), *DEPS]
    if git("status", "--porcelain", "--", *paths).stdout.strip() or not git("ls-files", "--", paths[0]).stdout.strip():
        raise SystemExit("道具か部品にコミットしていない変更がある(または道具が git に無い)")
    me = file_sha(THIS)
    return me, {paths[0]: me, **{d: file_sha(ROOT / d) for d in DEPS}}


def wind_guard() -> str:
    """風の表の中身の sha256 が parse_counts.json と、設計 10 章の頭 12 字の両方と同じか。"""
    wind_sha = file_sha_gz(WIND_CSV)
    if wind_sha != json.loads(PARSE_COUNTS.read_text(encoding="utf-8"))["sha256_csv"] or not wind_sha.startswith(WIND_SHA12):
        raise SystemExit(f"風の表の中身の sha256 {wind_sha[:12]}… が parse_counts.json か設計 10 章の {WIND_SHA12}… と違う")
    return wind_sha


def check() -> dict:
    """下見(何度でも): 上がりの値は読まず、除く数(理由ごと・場ごと)と件数だけを gate_check.json に書く。"""
    me, code = code_guard()
    wind_sha = wind_guard()
    days = len(jf.venue_days(OLD_DB, "W"))
    rows, drop, drop_v, flat = prepare(load_races(OLD_DB, values=False), load_wind(WIND_CSV))
    kept, single = keep_cells(rows)
    per = {v: {"races_flat": flat[v], "rows_prepared": sum(1 for r in rows if r["venue"] == v),
               "rows_kept": sum(1 for r in kept if r["venue"] == v), "cells_kept": len({r["cell"] for r in kept if r["venue"] == v})}
           for v in sorted(jf.STATIONS)}
    out = {"made_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "code_sha256": code, "wind_csv_sha256": wind_sha,
           "venue_days": days, "dropped": dict(drop.most_common()), "dropped_by_venue": dict(sorted(drop_v.items())),
           "single_race_cell_races": single, "venues": per}
    LOGS.mkdir(parents=True, exist_ok=True)
    CHECK_OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def run(attempt: int = 1) -> dict:
    """門を 1 回(attempt 2 は 7.1 の 6 の向きの直しのときだけ)。印(.partial)は読み始める前に置き、途中で落ちても残す。"""
    out_p, part_p = (OUT, PARTIAL) if attempt == 1 else (OUT2, PARTIAL2)
    if out_p.exists() or part_p.exists():
        raise SystemExit(f"{out_p.name} か {part_p.name} がある(門は 1 回だけ。やり直しは 7.1 の 6 の向きの直しのときだけ)")
    if attempt == 2 and not (OUT.exists() or PARTIAL.exists()):
        raise SystemExit("1 回目の跡(gate.json か .partial)が無いのに --attempt 2 は使わない")
    me, code = code_guard()
    mark = USE_MARK if attempt == 1 else RETRY_MARK
    if len(use_rows(LEDGER.read_text(encoding="utf-8"), me[:12], mark)) != 1:
        raise SystemExit(f"台帳 6 章に「**{mark}」でこの道具の sha256 {me[:12]}… を含む行がちょうど 1 つでない")
    wind_sha = wind_guard()
    jf.venue_days(OLD_DB, "W")  # 場 × 開催日が許可の前の読み(1,606)と違えば止まる(読むのは場と日付だけ)
    LOGS.mkdir(parents=True, exist_ok=True)
    part_p.write_text(json.dumps({"started_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "tool_sha256": me,
                                  "attempt": attempt}, ensure_ascii=False), encoding="utf-8")
    result = compute(load_races(OLD_DB), load_wind(WIND_CSV))
    head = git("rev-parse", "HEAD").stdout.strip() or None
    out = {"made_at": datetime.now(jf.JST).isoformat(timespec="seconds"), "git_head": head, "attempt": attempt,
           "code_sha256": code, "wind_csv_sha256": wind_sha, **result}
    part_p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    part_p.replace(out_p)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["check", "run"])
    ap.add_argument("--attempt", type=int, choices=[1, 2], default=1)
    a = ap.parse_args(argv)
    if a.cmd == "check":
        out = check()
        print("下見:", CHECK_OUT.relative_to(ROOT), "場 × 開催日", out["venue_days"], "除いた数", out["dropped"],
              "1 レースのマス", out["single_race_cell_races"])
        return 0
    out = run(a.attempt)
    for v, d in out["venues"].items():
        print(v, d["name"], d["role"], d["slope_sec_per_mps"], d["ci95"], d["races_used"], "通過" if d["passed"] else "-")
    print("向きの守り:", out["direction_guard"]["action"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
