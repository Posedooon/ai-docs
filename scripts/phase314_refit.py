"""phase314 見送りの線と温度の当て直し(1 回だけ。設計 reports/phase314_a1_fixed_shadow_design.md 2 章「当て直し」・1 章 Q2)。

読む: keiba_hist.db + keiba.db を db_window で 2020-01-01〜2023-12-31 だけ(本番の keiba.db は 2023-10 から。窓は過去の DB にある)。
     払戻は「行があるか」だけを写し、値は読まない。2024 年より後は読まない(2024-01〜03 は人気補正の門・2024 年は phase310 の
     選ぶ年・2025 年は使い切り・2026-01〜09 は取り置き)。
作る物(同じ 1 回で 2 本):
  fixed  = 直した手順: 日ごとにまとめて更新(本番と同じく当日の結果は同じ日のレースの材料に入らない)・取消は外し中止は最下位で
           時計は空・着順が全頭空のレースは飛ばす。母集団は払戻の行と全頭の馬番があり、取消を除いて 3 頭以上。
  window = 窓の対照: 凍結を作った手順そのもの(backtest_bets.load_race_cases と同じ: 1 レースごとに更新・着順の空いた馬が
           いればレースを丸ごと落とす・その母集団)。
温度は 1 着だけを読む(fit_beta、1 着がちょうど 1 頭のレース)。線は結果を読まない(自信スコアの 30% 分位と信頼度の 5 分位)。
慣らしの起点は読み込みの初め(2020-01-01)。窓の中の成績(払戻・的中・回収率)は作らない・出さない。
出力: config/phase314_refit.json(凍結の設定には書かない)と reports/phase314_logs/refit_run.json(作った時刻・件数)。
入口: ready(件数・race_id の集合・コードの sha)→ 台帳 6 章に開始の行(LEDGER_MARK がちょうど 1 つ)→ run(1 回だけ)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import a1_fixed_parts as parts  # noqa: E402
import db_window  # noqa: E402
from hist_recheck import HIST_DB, MAIN_DB, TABLES  # noqa: E402

ROOT = parts.ROOT
LOAD_START, FIT_START, FIT_END = "2020-01-01", "2021-01-01", "2023-12-31"
HARD_END = "2024-01-01"  # これ以降は 1 行も読まない
WARMUP_DAYS = 90
SKIP_Q, GRADE_Q = 0.30, (0.8, 0.6, 0.4, 0.2)  # recommend.SKIP_QUANTILE と backtest_bets の信頼度の分位
TABLES_REFIT = {"races": TABLES["races"], "entries": TABLES["entries"], "payouts": "race_id, bet_type"}  # 払戻の値は写さない
OUT = parts.REFIT
LOG_DIR = ROOT / "reports" / "phase314_logs"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase314 線と温度の当て直しの開始の行"
CODE_FILES = [ROOT / p for p in ("scripts/phase314_refit.py", "scripts/a1_fixed_parts.py", "scripts/db_window.py", "scripts/hist_recheck.py",
                                 "src/keiba_ai/features.py", "src/keiba_ai/model.py", "src/keiba_ai/betting.py",
                                 "src/keiba_ai/probabilities.py", "src/keiba_ai/recommend.py", "src/keiba_ai/calibration.py",
                                 "src/keiba_ai/backtest_bets.py",
                                 "src/keiba_ai/results_rules.py", "src/keiba_ai/jockey_names.py", "src/keiba_ai/storage.py")]


class Stop(SystemExit):
    pass


@dataclass
class Case:
    race_id: str
    date: str
    keys: list[str]
    scores: list[float]
    winners: list[str]


def check_bounds(load: tuple[str, str] = (LOAD_START, FIT_END), fit: tuple[str, str] = (FIT_START, FIT_END)) -> None:
    """読み込みの範囲が窓を含み、2024 年に届かない。"""
    if not (load[0] <= fit[0] <= fit[1] <= load[1] < HARD_END):
        raise RuntimeError(f"範囲が正しくない(読み込み {load}・窓 {fit}・{HARD_END} より前まで)")


def load(hist_db: Path = HIST_DB, main_db: Path = MAIN_DB):
    check_bounds()
    conn = db_window.load_window(LOAD_START, FIT_END, TABLES_REFIT, hist_db, main_db)
    hi = conn.execute("SELECT max(date) FROM races").fetchone()[0]
    if hi is not None and hi >= HARD_END:
        raise RuntimeError(f"{HARD_END} 以降の行がある: {hi}")
    return conn


def _days(conn) -> list[tuple[str, list[str]]]:
    out: dict[str, list[str]] = {}
    for rid, d in conn.execute("SELECT race_id, date FROM races WHERE date IS NOT NULL ORDER BY date, race_id"):
        out.setdefault(d, []).append(rid)
    return list(out.items())


def _kw(race: dict, head_count: int) -> dict:
    return dict(surface=race.get("surface"), date=race.get("date"), head_count=head_count, distance_m=race.get("distance_m"),
                direction=race.get("direction"), track_condition=race.get("track_condition"))


def _update(history, keys, entries, race, finish, head_count, times):
    for k, e, pos, t in zip(keys, entries, finish, times):
        history.update(k, e.get("jockey_name"), race.get("track_code"), pos, head_count, time_seconds=t, surface=race.get("surface"),
                       distance_m=race.get("distance_m"), track_condition=race.get("track_condition"), date=race.get("date"),
                       post_position=e.get("post_position"), direction=race.get("direction"), passing_order=e.get("passing_order"),
                       weight_carried=e.get("weight_carried"))


def cases_fixed(conn, score_fn, fit: tuple[str, str] = (FIT_START, FIT_END)) -> list[Case]:
    """直した手順。その日のレースを全部採点してから、同じ順で全部を履歴に入れる(本番の build_feature_history(before_date=日) と同じ状態)。"""
    from keiba_ai import storage
    from keiba_ai.features import FeatureHistory
    from keiba_ai.jockey_names import db_jockey_name
    from keiba_ai.results_rules import is_scratched

    history, cases = FeatureHistory(), []
    paid = {r[0] for r in conn.execute("SELECT DISTINCT race_id FROM payouts")}
    for day, rids in _days(conn):
        pending = []
        for rid in rids:
            entries = storage.get_entries_for_race(conn, rid)
            if not entries or all(e.get("finish_position") is None for e in entries):
                continue  # 取り込み前(全頭空)は飛ばす
            field = [e for e in entries if not is_scratched(e.get("finish_position"), e.get("win_odds"))]
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in field]
            if len(field) < 2 or len(set(keys)) != len(keys):
                continue
            race = storage.get_race(conn, rid) or {}
            n = len(field)
            if fit[0] <= day <= fit[1] and rid in paid and n >= 3 and all(e.get("horse_number") for e in field):
                scores = [score_fn(history.get_features(k, db_jockey_name(e.get("jockey_name")), race.get("track_code"),
                                                        post_position=e.get("post_position"), weight_carried=e.get("weight_carried"),
                                                        **_kw(race, n)))
                          for k, e in zip(keys, field)]
                cases.append(Case(rid, day, keys, scores, [k for k, e in zip(keys, field) if e.get("finish_position") == 1]))
            pending.append((race, field, keys, n))
        for race, field, keys, n in pending:  # 日ごとにまとめて更新
            finish = [e["finish_position"] if e.get("finish_position") is not None else n for e in field]
            times = [e.get("time") if e.get("finish_position") is not None else None for e in field]
            _update(history, keys, field, race, finish, n, times)
    return cases


def cases_window(conn, score_fn, fit: tuple[str, str] = (FIT_START, FIT_END)) -> list[Case]:
    """凍結を作った手順(backtest_bets.load_race_cases の 104〜145 行と同じ順と条件)。窓の中のレースだけを case にする。"""
    from keiba_ai import storage
    from keiba_ai.features import FeatureHistory

    history, cases = FeatureHistory(), []
    paid = {r[0] for r in conn.execute("SELECT DISTINCT race_id FROM payouts")}
    for day, rids in _days(conn):
        for rid in rids:
            entries = storage.get_entries_for_race(conn, rid)
            if len(entries) < 2:
                continue
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            finish = [e.get("finish_position") for e in entries]
            if any(fp is None for fp in finish) or len(set(keys)) != len(keys):
                continue
            race = storage.get_race(conn, rid) or {}
            if fit[0] <= day <= fit[1] and rid in paid and all(e.get("horse_number") for e in entries):
                scores = [score_fn(history.get_features(k, e.get("jockey_name"), race.get("track_code"), post_position=e.get("post_position"),
                                                        weight_carried=e.get("weight_carried"), **_kw(race, len(entries))))
                          for k, e in zip(keys, entries)]
                cases.append(Case(rid, day, keys, scores, [k for k, f in zip(keys, finish) if f == 1]))
            _update(history, keys, entries, race, finish, len(entries), [e.get("time") for e in entries])
    return cases


def fit(cases: list[Case], warmup_origin: str = LOAD_START) -> dict:
    """温度(1 着がちょうど 1 頭のレース)→ 線(慣らしの後の自信スコアの分位。backtest_bets.run_bet_backtest:262-284 と同じ式)。"""
    from keiba_ai.backtest_bets import _quantile
    from keiba_ai.betting import scores_to_win_probabilities
    from keiba_ai.calibration import RaceSample, fit_beta
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.recommend import confidence_score

    samples = [RaceSample(c.race_id, c.date, c.scores, [1 if k == c.winners[0] else 0 for k in c.keys], [1.0] * len(c.keys),
                          [None] * len(c.keys)) for c in cases if len(c.winners) == 1]
    beta = fit_beta(samples)
    warmup_end = (date.fromisoformat(warmup_origin) + timedelta(days=WARMUP_DAYS)).isoformat()

    def scores(use_warmup: bool) -> list[float]:
        vals = []
        for c in cases:
            if use_warmup and c.date < warmup_end:
                continue
            s = confidence_score(compute_finish_probabilities(scores_to_win_probabilities(dict(zip(c.keys, c.scores)), beta=beta)))
            if s is not None:
                vals.append(s)
        return vals

    vals = scores(True) or scores(False)
    return {"beta": beta, "skip_cutoff": _quantile(vals, SKIP_Q), "grade_cutoffs": [_quantile(vals, q) for q in GRADE_Q],
            "period": [cases[0].date, cases[-1].date], "n_cases": len(cases), "n_beta": len(samples), "n_quantile": len(vals),
            "warmup_end": warmup_end}


def score_fn():
    from keiba_ai.model import HorseRaceAdvisor

    return HorseRaceAdvisor().score


# ---- 守り -------------------------------------------------------------------------------------------
def code_hashes() -> dict:
    return {str(p.relative_to(ROOT)).replace("\\", "/"): parts.sha_file(p) for p in CODE_FILES}


def git_dirty() -> bool:
    try:
        paths = [str(p.relative_to(ROOT)).replace("\\", "/") for p in CODE_FILES]
        return bool(subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True,
                                   check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def ledger_guard(text: str) -> None:
    """台帳 6 章に開始の行がちょうど 1 つ(説明文に同じ言葉があれば 2 つになって止まる)。"""
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK), (text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0)
    if n_all != 1 or n6 != 1:
        raise Stop(f"台帳 6 章に開始の行がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")


def describe(conn) -> dict:
    d = db_window.describe(conn, LOAD_START, FIT_END, TABLES_REFIT)
    d["years"] = {y: n for y, n in conn.execute("SELECT substr(date,1,4), COUNT(*) FROM races GROUP BY 1 ORDER BY 1")}
    return d


def cmd_ready(conn=None, log_dir: Path = LOG_DIR) -> dict:
    if (log_dir / "refit_started.json").exists() or OUT.exists():
        raise Stop("当て直しは始まっている(1 回だけ)")
    conn = conn or load()
    rec = {"made_at": parts.now_iso(), **describe(conn), "code_sha256": code_hashes(), "git_dirty": git_dirty()}
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "refit_ready.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def cmd_run(log_dir: Path = LOG_DIR, out: Path = OUT, ledger: Path = LEDGER) -> dict:
    if (log_dir / "refit_started.json").exists() or (log_dir / "refit_run.json").exists() or out.exists():
        raise Stop("refit_started.json・refit_run.json・出力のどれかが既にある(1 回だけ)")
    ledger_guard(ledger.read_text(encoding="utf-8"))
    if git_dirty():
        raise Stop("道具と読むコードに未コミットの変更がある")
    ready = json.loads((log_dir / "refit_ready.json").read_text(encoding="utf-8"))
    conn = load()
    now = {**describe(conn), "code_sha256": code_hashes()}
    for key in ("race_id_sha256", "rows", "code_sha256"):
        if ready.get(key) != now.get(key):
            raise Stop(f"ready の時点と違う: {key}")
    started = {"started_at": parts.now_iso(), "race_id_sha256": now["race_id_sha256"]}
    (log_dir / "refit_started.json").write_text(json.dumps(started, ensure_ascii=False, indent=1), encoding="utf-8")
    sf = score_fn()
    arms = {"fixed": fit(cases_fixed(conn, sf)), "window": fit(cases_window(conn, sf))}
    body = {"version": 1, "load": [LOAD_START, FIT_END], "fit": [FIT_START, FIT_END], "warmup_origin": LOAD_START,
            "input": {"race_id_sha256": now["race_id_sha256"], "rows": now["rows"]}, "code_sha256": now["code_sha256"], "arms": arms}
    out.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    run = {**started, "ended_at": parts.now_iso(), "output": str(out.relative_to(ROOT)).replace("\\", "/"),
           "output_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
           "counts": {a: {k: v[k] for k in ("n_cases", "n_beta", "n_quantile", "period")} for a, v in arms.items()}}
    (log_dir / "refit_run.json").write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    return run


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("ready", "run"))
    args = ap.parse_args(argv)
    rec = cmd_ready() if args.cmd == "ready" else cmd_run()
    print(json.dumps(rec, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
