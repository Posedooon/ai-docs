"""H003(前走逃げ勝ちの過大評価)の Forward の判定(提案 reports/proposals/h003_h009b_forward_prereg_draft.md v1.1・F 章)。

- 定義は phase37 の H8 と同じ(market_lore_check.build_rows・judge_h8、horse_aptitude.matched_diff)。
- 物差し(市場の期待3着内率)と十分位の境目は phase37 の dev.json の値を固定して使う。
- θ' = −matched_diff の超過3着内(正 = 過大評価)。片側 α 0.05、両側 90% 区間。
- 読み込みは scripts/db_window.load_window(期間の終わりまで)。地方の除外は keiba_nar.db の地方での最初の出走日。

使い方:
  python scripts/h003_forward.py --reproduce   phase37 の開発(−3.95pt)・2025(−2.7pt)を再現する(既に出力した値の確かめ)
  python scripts/h003_forward.py --set-period YYYY-MM-DD   事前登録の完了の後の最初の開催日で期間のファイルを作る(1回だけ)
  python scripts/h003_forward.py --forward     データの確定日(終了日 + 21 日)以降の最初の実行で1回だけ
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import market_lore_check as ml  # noqa: E402
import m003_group_compare as mg  # noqa: E402

P37 = ROOT / "reports" / "phase37_logs"
OUT_DIR = ROOT / "reports" / "h003_logs"
N_BOOT = 10_000
SETTLE_DAYS = 21                     # データの確定日 = 期間の終わり + 21 日(phase60 の取り直し 14 日より後)
PERIOD_FILE = OUT_DIR / "forward_period.json"   # 登録の後に --set-period で作る(sha256 を oos_ledger に記録)
M_PT = 1.0
MIN_SHARE = 0.5                      # 当てはまる馬が見込みの 50% 未満なら判定しない
EXPECTED_HALF_YEAR = 549 / 2         # 2025 の当てはまる馬 549 頭の半年分(事前登録の文書の値)


def end_of(start: str) -> str:
    """終了日 = 開始日の 6 か月後の同じ日(その月に無ければ月末)の前日。"""
    import calendar
    s = date.fromisoformat(start)
    y, m = s.year + (s.month + 5) // 12, (s.month + 5) % 12 + 1
    d = min(s.day, calendar.monthrange(y, m)[1])
    return (date(y, m, d) - timedelta(days=1)).isoformat()


def forward_period(path: Path | None = None) -> tuple[str, str]:
    path = path or PERIOD_FILE
    if not path.exists():
        raise RuntimeError("期間が固定されていない(事前登録の前。--set-period で作る)")
    d = json.loads(path.read_text(encoding="utf-8"))
    if d["end"] != end_of(d["start"]):
        raise RuntimeError("終了日が規則(開始日の 6 か月後の前日)と合わない")
    return d["start"], d["end"]


def set_period(start: str, path: Path | None = None) -> dict:
    """事前登録の完了の後の最初の開催日を start にして期間のファイルを作る(1回だけ)。"""
    path = path or PERIOD_FILE
    if path.exists():
        raise RuntimeError("期間のファイルが既にあります(1回だけ)")
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {"start": start, "end": end_of(start)}
    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


CODE_FILES = ("h003_forward.py", "market_lore_check.py", "horse_aptitude.py", "db_window.py", "m003_group_compare.py")


def code_hashes() -> dict:
    """改行をそろえた中身の sha256(作業ツリーの CRLF/LF の違いで変わらない。phase65)。"""
    import hashlib
    return {n: hashlib.sha256((ROOT / "scripts" / n).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for n in CODE_FILES}


def dev_fixed() -> dict:
    d = json.loads((P37 / "dev.json").read_text(encoding="utf-8"))
    return {"market": d["market"], "deciles": np.array(d["deciles"])}


def rows_for(end: str, period: tuple[str, str], nar: dict | None = None):
    fx = dev_fixed()
    conn = dw.load_window("1900-01-01", end)
    try:
        races = ha.load_races(conn, end=end)
        ha.market(races, fit_period=ml.DEV, fixed=fx["market"])
        ents, runs = ml.load_entries(conn), ml.all_runs(conn)
    finally:
        conn.close()
    rows = ml.build_rows(races, period, ents, runs, ml.nar_horses() if nar is None else nar)
    return rows, fx, dw.describe(dw.load_window("1900-01-01", end), "1900-01-01", end)


def theta(rows, deciles, n_boot: int = N_BOOT) -> dict:
    if not any(rw.flags.get("H8") for rw in rows) or not any(rw.flags.get("H8") is False for rw in rows):
        return {"n": 0, "diff": None, "ci90": None, "ci95": None, "theta_prime": None, "ci90_prime": None}
    r = ha.matched_diff(rows, "H8", deciles, np.random.default_rng(0), n_boot)
    e = r["excess_top3"]
    return {"n": r.get("n"), "diff": e["diff"], "ci90": e["ci90"], "ci95": e["ci95"],
            "theta_prime": -e["diff"], "ci90_prime": [-e["ci90"][1], -e["ci90"][0]]}


def nar_missing_days(path: Path, d0: str, d1: str) -> list[str]:
    """期間の日のうち、地方の DB にレースが 1 つも無い日(取り込みの欠けの疑い。成績は読まない)。"""
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        have = {d for (d,) in c.execute("SELECT DISTINCT date FROM races WHERE date BETWEEN ? AND ?", (d0, d1))}
    finally:
        c.close()
    out, d = [], date.fromisoformat(d0)
    while d <= date.fromisoformat(d1):
        if d.isoformat() not in have:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def drop_rows_spanning_missing(rows, runs_prev_date: dict, missing: list[str]):
    """前走の日 P < 欠けた日 < 今回の日 D の行を除く(その間に地方で走ったかを確かめられないため)。"""
    ms = sorted(missing)
    keep = []
    for rw in rows:
        p = runs_prev_date.get((rw.race_id, rw.horse_id))
        if p is not None and any(p < m < rw.date for m in ms):
            continue
        keep.append(rw)
    return keep


def verdict(t: dict, n_expected: float) -> str:
    if t["n"] is None or t["n"] < MIN_SHARE * n_expected:
        return "判定しない(件数が見込みの 50% 未満)"
    lo, hi = t["ci90_prime"]
    a1 = "0 より良いと区別できる" if lo > 0 else ("0 より悪いと区別できる" if hi < 0 else "0 と区別できない")
    a2 = "M 以上を確認" if lo > M_PT / 100 else ("M 以上を排除" if hi < M_PT / 100 else "M との関係は区別できない")
    adopt = lo > 0 and t["theta_prime"] >= M_PT / 100
    return f"軸1 {a1}・軸2 {a2}・{'採用の基準を満たす' if adopt else '採用の基準を満たさない'}"


def run_reproduce() -> dict:
    """phase37 の開発・2025 の H8 を再現する(既に出力した値。新しい期間は読まない)。"""
    dev = json.loads((P37 / "dev.json").read_text(encoding="utf-8"))["results"]["H8"]["excess_top3"]
    conf = json.loads((P37 / "confirm.json").read_text(encoding="utf-8"))["results"]["H8"]
    out = {"commit": mg.git_head(), "at": mg.now_iso()}
    rows, fx, info = rows_for(ml.DEV[1], ml.DEV)
    t = theta(rows, fx["deciles"])
    out["dev"] = {"reproduced": t, "phase37": dev["diff"], "match": abs(t["diff"] - dev["diff"]) < 1e-9, "window": info}
    rows, fx, info = rows_for(ml.CONF[1], ml.CONF)
    t = theta(rows, fx["deciles"])
    out["confirm_2025"] = {"reproduced": t, "phase37": conf["diff"], "match": abs(t["diff"] - conf["diff"]) < 1e-9, "window": info}
    mg.OUT_DIR = OUT_DIR
    mg._write("reproduce.json", out)
    return out


def run_forward(today: date | None = None) -> dict:
    FORWARD = forward_period()
    today = today or date.today()
    if today < date.fromisoformat(FORWARD[1]) + timedelta(days=SETTLE_DAYS):
        raise RuntimeError(f"データの確定日({FORWARD[1]} + {SETTLE_DAYS} 日)の前")
    started, result = OUT_DIR / "forward_started.json", OUT_DIR / "forward.json"
    if started.exists() or result.exists():
        raise RuntimeError("forward_started.json か forward.json が既にあります(1回だけ)")
    mg.OUT_DIR = OUT_DIR
    mg._write("forward_started.json", {"started_at": mg.now_iso(), "commit": mg.git_head()})
    rows, fx, info = rows_for(FORWARD[1], FORWARD)
    missing = nar_missing_days(ml.NAR_DB, (date.fromisoformat(FORWARD[0]) - timedelta(days=ml.PREV_WINDOW)).isoformat(), FORWARD[1])
    conn = dw.load_window("1900-01-01", FORWARD[1])
    runs = ml.all_runs(conn)
    conn.close()
    prev = {}
    for rw in rows:
        p = ml.prev_run(runs.get(rw.horse_id, []), rw.date)
        prev[(rw.race_id, rw.horse_id)] = p[0] if p else None
    rows2 = drop_rows_spanning_missing(rows, prev, missing)
    t = theta(rows2, fx["deciles"])
    out = {"commit": mg.git_head(), "code_sha256": code_hashes(), "period": FORWARD, "window": info, "nar_missing_days": missing,
           "rows_dropped_for_nar_gap": len(rows) - len(rows2), "theta": t, "M_pt": M_PT, "verdict": verdict(t, EXPECTED_HALF_YEAR)}
    mg._write("forward.json", out)
    return out


def main(argv: list[str]) -> int:
    if argv[1:] == ["--reproduce"]:
        out = run_reproduce()
        print(json.dumps({k: {kk: out[k][kk] for kk in ("phase37", "match")} | {"diff": out[k]["reproduced"]["diff"], "n": out[k]["reproduced"]["n"]}
                          for k in ("dev", "confirm_2025")}, ensure_ascii=False, indent=1))
        return 0
    if len(argv) == 3 and argv[1] == "--set-period":
        print(json.dumps(set_period(argv[2]), ensure_ascii=False))
        return 0
    if argv[1:] == ["--forward"]:
        print(json.dumps(run_forward()["verdict"], ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
