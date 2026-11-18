"""修正版の予想1(phase314)で使う、見送りの基準値と係数 β を過去のデータから 1 回だけ作り直すスクリプト。
見送りの基準値は、自信スコアがこれ未満なら「見送り」にする値。係数 β は、勝率の差の付き方を決める値(大きいほど上位の馬に確率が集まる)。
自信スコアは、複勝に入る確率がいちばん高い馬の、その確率(7 頭以下は 2 着内に入る確率。recommend.confidence_score)。
予想1(今の中央の本命の予想。コードと設定は凍結中)のこの 2 つを 2 通りに作り直し、次の 2 つの方式に渡す。
「本命の予想」は、中央競馬の検定と記録で使う予想のこと(predictions の is_primary が予想1)。「本命」は ◎ の馬の意味ではない。
中央の画面の印は、11/14 から予想2 が出している。
「凍結中」は reports/model_freeze.json の対象で、承認なしにはコードも設定も変えないこと。
  fixed  = 修正方式(3 つの直しを入れた予想1)。
  window = 比較方式(今と同じ手順のまま、基準値と係数 β だけを同じ過去の期間(修正方式と同じ 2021-01〜2023-12)で
           作り直した物。合否には使わない)。
現行方式(current。今の予想1 をそのまま計算)は今使っている(凍結中の)基準値と係数 β を使うので、ここでは作らない。
比較方式を並べる理由と、合否 = 最後の判定の中身は a1_fixed_parts.py の先頭。

設計は reports/phase314_a1_fixed_shadow_design.md 2 章「基準値と係数の作り直し」・1 章 Q2。

読む物: keiba_hist.db + keiba.db を、読み込みの期間を区切るモジュール(db_window)で、2020-01-01〜2023-12-31 だけ読む
     (本番の keiba.db は 2023-10-01 から。それより前の 2020-01〜2023-09 は、過去の DB の keiba_hist.db から読む)。db_window の window は読み込みの期間のことで、
     比較方式(window)とは別の物。
     払戻は「行があるか」だけを写し、値は読まない。
     2024-01-01 以降は 1 行も読まない。理由は期間ごとに次のとおり。
       ・2024-01〜03: 人気補正(予想2 の画面の数字を人気で直す案。phase312)の確かめに予約済みの期間
       ・2024 年: 欠陥を直した中央の予想(phase310)の案 a で、モデルを選ぶのに使う年として予約済み
       ・2025 年: これまでの調べで使い切った期間(結果を既に読んだので、新しい確かめには使えない)
       ・2026-01〜09: 最後の検証用に取ってあり、今は使わない期間
作る物(同じ 1 回の実行で 2 つ):
  fixed  = 修正方式の手順: 日ごとにまとめて過去の成績を更新する(本番と同じく、当日の結果は同じ日のレースの予想の入力(特徴量)に
           入らない)。取消は外し、中止は最下位で時計は空にする。着順が全頭空のレースは除く。
           計算に使うレースの集まりは、払戻の行と全頭の馬番があり、取消を除いて 3 頭以上のレース。
  window = 比較方式の手順: 凍結中の値を作った手順そのもの(backtest_bets.load_race_cases と同じ)。1 レースごとに更新する。
           着順の空いた馬が 1 頭でもいるレースは、過去の成績から丸ごと除く(今の扱い)。計算に使うレースの集まりもその手順のまま。
係数 β は 1 着だけを読む(fit_beta。1 着がちょうど 1 頭のレース)。
見送りの基準値と信頼度の区切りの値は、着順も払戻も読まずに、自信スコアの分位で決める。
  ・見送りの基準値 = 自信スコアの下から 30% の値
  ・信頼度(S〜D の 5 段)の区切りの値 = 自信スコアの下から 80・60・40・20% の値(この 4 つの値で 5 段に分ける)
立ち上がり期間(過去走が貯まるまでの最初の 90 日。基準値の計算から外す)の起点は、読み込みの初め(2020-01-01)。
期間の中の成績(払戻・的中・回収率)は作らない・出さない。
出力: config/phase314_refit.json(凍結中の設定には書かない)と reports/phase314_logs/refit_run.json(作った時刻・件数)。
使い方(この順で行う):
  ① ready: 件数・race_id の集合・コードの sha を残す。
  ② 台帳(reports/oos_ledger.md。研究の開始と結果を記す帳面)の 6 章に、作り直しを始めることを記す 1 行を書いて、コミットする。
     結果を見る前に、何をどの条件で始めたかを git に残すため。LEDGER_MARK の文字列はこの 1 行にだけ書き、説明文には書かない
     (run はコミット済みの台帳(HEAD)だけを読む。台帳の全体で 1 つだけ、しかも 6 章(次の「## 」の見出しの手前まで)の
     中にないと run が止まる。0 でも、6 章の外でも、2 つ以上でも、コミットしていなくても止まる)。
  ③ run: 1 回だけ。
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
LEDGER_REL = "reports/oos_ledger.md"  # 台帳。run はコミット済みの物(HEAD)だけを読む
# 台帳 6 章の見出しの先頭と同じ文字列(見出しは「## 6. 表示が登録・見た物の記録…」。見出しを替えたらここも替える)
LEDGER_CH6 = "## 6. 表示が登録"
# 台帳に書く、作り直しを始めることを記す 1 行に入れる文字列(この 1 行にだけ書き、説明文には書かない)
LEDGER_MARK = "phase314 見送りの基準値と係数βの作り直しを始める"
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
    """読み込みの範囲が、作り直しに使う期間を含み、2024 年に届かないことを確かめる。"""
    if not (load[0] <= fit[0] <= fit[1] <= load[1] < HARD_END):
        raise RuntimeError(f"範囲が正しくない(読み込み {load}・作り直しに使う期間 {fit}・{HARD_END} より前まで)")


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
    """修正方式の手順。その日のレースを全部採点してから、同じ順で全部を過去の成績に入れる
    (本番の build_feature_history(before_date=日) と同じ状態)。"""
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
                continue  # 結果の取り込み前(全頭の着順が空)のレースは除く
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
    """比較方式の手順。凍結中の値を作った手順(backtest_bets.load_race_cases の 104〜145 行と同じ順と条件)。
    作り直しに使う期間の中のレースだけを case にする。"""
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
    """係数 β(1 着がちょうど 1 頭のレースで決める)→ 見送りの基準値と信頼度の区切りの値(立ち上がり期間の後の自信スコアの分位。
    backtest_bets.run_bet_backtest:262-284 と同じ式)の順に決める。"""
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


# ---- 安全装置 ---------------------------------------------------------------------------------------
def code_hashes() -> dict:
    return {str(p.relative_to(ROOT)).replace("\\", "/"): parts.sha_file(p) for p in CODE_FILES}


def git_dirty() -> bool:
    try:
        paths = [str(p.relative_to(ROOT)).replace("\\", "/") for p in CODE_FILES]
        return bool(subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True,
                                   check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def committed_ledger(repo: Path = ROOT) -> str:
    """コミット済みの台帳(git show HEAD:reports/oos_ledger.md)の中身。作業フォルダの台帳は読まない
    (書いただけでコミットしていない開始の行では run を通さない。「結果より先に台帳に書いた」を git に残すため)。
    bytes で受けて utf-8 で読む(text=True だと Windows の既定の文字コードで読み、印が見つからない)。読めなければ止まる。"""
    try:
        raw = subprocess.run(["git", "show", f"HEAD:{LEDGER_REL}"], cwd=repo, capture_output=True, check=True).stdout
        return raw.decode("utf-8")
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError) as e:
        raise Stop(f"コミット済みの台帳を読めない: {e}") from e


def ledger_guard(text: str) -> None:
    """台帳の 6 章(見出しから次の「## 」の見出しの手前まで)に、開始を記す 1 行がちょうど 1 つあり、
    台帳の全体でもちょうど 1 つであることを確かめる(説明文や 7 章以降に同じ言葉があれば止まる)。"""
    at6 = text.find(LEDGER_CH6)
    if at6 >= 0:
        nxt = text.find("\n## ", at6 + len(LEDGER_CH6))
        ch6 = text[at6:] if nxt < 0 else text[at6:nxt]
    else:
        ch6 = ""
    n_all, n6 = text.count(LEDGER_MARK), ch6.count(LEDGER_MARK)
    if n_all != 1 or n6 != 1:
        raise Stop(f"コミット済みの台帳の 6 章に、開始を記す 1 行がちょうど 1 つではない(6 章 {n6}・全体 {n_all})")


def describe(conn) -> dict:
    d = db_window.describe(conn, LOAD_START, FIT_END, TABLES_REFIT)
    d["years"] = {y: n for y, n in conn.execute("SELECT substr(date,1,4), COUNT(*) FROM races GROUP BY 1 ORDER BY 1")}
    # 場ごとのレース数(作り直しは場で絞っていない。中央の 10 場(01〜10)の外が混ざっていないかを準備の出力で見る)
    d["tracks"] = {str(t): n for t, n in conn.execute("SELECT track_code, COUNT(*) FROM races GROUP BY 1 ORDER BY 1")}
    return d


def cmd_ready(conn=None, log_dir: Path = LOG_DIR) -> dict:
    if (log_dir / "refit_started.json").exists() or OUT.exists():
        raise Stop("基準値と係数の作り直しは既に始まっている(1 回だけの実行)")
    conn = conn or load()
    rec = {"made_at": parts.now_iso(), **describe(conn), "code_sha256": code_hashes(), "git_dirty": git_dirty()}
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "refit_ready.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def cmd_run(log_dir: Path = LOG_DIR, out: Path = OUT, repo: Path = ROOT) -> dict:
    if (log_dir / "refit_started.json").exists() or (log_dir / "refit_run.json").exists() or out.exists():
        raise Stop("refit_started.json・refit_run.json・出力のどれかが既にある(1 回だけの実行)")
    ledger_guard(committed_ledger(repo))
    if git_dirty():
        raise Stop("このスクリプトか、それが読むコードに未コミットの変更がある")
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
