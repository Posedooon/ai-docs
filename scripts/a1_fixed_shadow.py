"""修正版の予想1(phase314)を、これから行われるレースで開催日ごとに記録するスクリプト。画面には出さない。
予想1(今の中央の本命の予想。コードと設定は凍結中)を同じレースで 3 つの方式で計算し、1 レース 1 方式 1 行で記録する。
「本命の予想」は、中央競馬の検定と記録で使う予想のこと(predictions の is_primary が予想1)。「本命」は ◎ の馬の意味ではない。
中央の画面の印は、11/14 から予想2 が出している。
「凍結中」は reports/model_freeze.json の対象で、承認なしにはコードも設定も変えないこと。
  current = 現行方式(今の予想1 をそのまま計算)。
  fixed   = 修正方式(3 つの直しを入れた予想1)。
  window  = 比較方式(今と同じ手順のまま、基準値と係数 β だけを同じ過去の期間(修正方式と同じ 2021-01〜2023-12)で
            作り直した物。合否には使わない)。
設計は reports/phase314_a1_fixed_shadow_design.md 2 章・8 章。計算のモジュールは a1_fixed_parts.py
(言葉の説明と、合否 = 最後の判定の中身は、そのファイルの先頭)。

言葉: 基準値 = 見送りの基準値(自信スコアがこれ未満なら「見送り」)。係数 β = 勝率の差の付き方を決める値(大きいほど上位の馬に確率が集まる)。

run --date D : 毎朝の本番の予想の記録(T3。7 時ごろに keiba_odds.db に出馬表のページと予想を保存)が終わった後に 1 回実行する
    (Windows のタスク。タスクの登録と起動し直しはユーザーが行う)。
    weekend_batch.lock は一括処理の lock。T3 は実行中ずっとこれを持つ。ほかの取得や書き込みのスクリプトも、これがある間は待つか止まる。
    1. T3 が終わるのを待つ(weekend_batch.lock が無く、T3 の記録の行がある状態)。
    2. weekend_batch.lock を取り、その中で次の 2 つだけをする。
       ・T3 の記録の行と、保存済みの出馬表のページの中身(HTML。sha を確かめる)を読み直す
         (T3 は実行中ずっと lock を持つので、lock の中で読んだ行がその実行の最後の形)。
       ・T3 と同じ make_snapshot で、keiba.db のコピー(その開催日より前の行だけ)をメモリの上に作る。
    3. lock を返してから、コピーをファイルに書き出す。
    4. 方式ごとに、このスクリプトを arm サブコマンドで別のプロセスとして 1 つずつ起動する(1 プロセス 1 方式。
       これを「方式ごとに別々に起動するプログラム」と呼ぶ)。そのプログラムが cli.predict_race を T3 と同じ引数で呼ぶ
       (修正方式の騎手名の差し替えが、他の方式に影響しない)。
    5. data/phase314/YYYY-MM.jsonl に 1 レース 1 方式 1 行で書き足す(1 回の書き込み)。日の状態は runs.jsonl に 1 行。
    「記録済み」は (レース・方式) ごとに見る。プログラムが落ちた方式と、後から T3 の記録の行が足されたレースは、
    前の実行で記録できなかった分だけを次の実行で記録する。
counts : 件数の集計。出すのは次の件数と状態だけ。
    ・事前登録があるか
    ・行数、壊れた行の数、重なった行の数
    ・レース数と日数(記録の時期ごと)
    ・T3 の記録の行が無いレースの数
    ・方式ごとの計算の状態の数
    ・平地と障害の数
    ・keiba.db のコピーが T3 と同じかの数
    ・最後のコピーの書き換えの行数
    ・本番との一致確認(現行方式の計算結果が T3 の記録と同じか)の結果
    ・修正方式と比較方式で、現行方式から ◎ と買い・少額・見送りの区分が替わった数
    ・現行方式の見送りの基準値と係数 β が事前登録と違う行の数(判定の対象から外さず、数だけ出す。設計 8.2)
    ・判定の対象(最後に成績を判定するときに使うレース)に入る数と、入らない理由ごとの数
    ・日ごとの実行の状態
    払戻・回収率・的中・差・信頼区間は出さず、DB も開かない(研究方針 14.4「途中閲覧の共通の除外の規則」: 記録の期間中の自動の集計は、件数と状態だけを出す決まり)。
    次のときは集計を止める(事前登録 = コードと設定をこの形に固定して、判定の対象の記録を始める手続き)。
    ・事前登録のファイルが読めない
    ・count_from が入っているのに、事前登録が無い
    ・事前登録の後に、修正版の予想1 のファイルが変わった
外のサイトからは取得しない(出馬表は T3 が保存したページを使い、オッズは取らない)。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import a1_fixed_parts as parts  # noqa: E402

ROOT = parts.ROOT
DATA = ROOT / "data" / "phase314"
KEIBA_DB = ROOT / "keiba.db"
T3_DB = ROOT / "keiba_odds.db"
LOCK = ROOT / "logs" / "weekend_batch.lock"
LOCK_WAIT_SEC, LOCK_RETRY_SEC = 600, 30
T3_WAIT_SEC, T3_RETRY_SEC = 3600, 60
CHILD_TIMEOUT_SEC = 3600
RUN_LOCK_STALE_SEC = 6 * 3600
OK_STATES = ("ok", "partial", "before_start", "already", "no_t3_day", "t3_busy", "busy")


def load_config(path: Path = parts.CONFIG) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def phase_of(day: str, cfg: dict) -> str:
    """記録の時期を返す。行の鍵 "phase" に入れる。ここの phase は作業番号(phase314 など)ではなく、記録の時期のこと。
    ・trial = 事前登録の前(試運転。判定には使わない)
    ・count = 判定の対象の期間(count_from〜count_to。count_from は事前登録の後の最初の開催日)。件数の集計 counts とは別の物
    ・after = その期間の後(延長しない。設計 3 章 Q7)"""
    if not cfg.get("count_from") or day < cfg["count_from"]:
        return "trial"
    return "count" if day <= cfg["count_to"] else "after"


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def read_t3(day: str, odds_db: Path = T3_DB) -> tuple[dict, dict]:
    """T3 の記録の行と出馬表の HTML を一度に読んで、すぐ閉じる(データ取得の書き込みを待たせない)。
    sha が合わない HTML のレースは no_ok_row にする。"""
    conn = _ro(odds_db)
    try:
        rows = parts.t3_rows(conn, day)
        bodies = {rid: parts.t3_body(conn, r) for rid, r in rows.items() if r.get("status") == "ok"}
    finally:
        conn.close()
    for rid, html in bodies.items():
        if html is None:
            rows[rid] = {"race_id": rid, "status": "no_ok_row", "reason": "shutuba_sha_mismatch"}
    return rows, {rid: h for rid, h in bodies.items() if h is not None}


def _git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _own_dirty() -> bool:
    try:
        return bool(subprocess.run(["git", "status", "--porcelain", "--", *parts.OWN_FILES], cwd=ROOT, capture_output=True,
                                   text=True, check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return True


def module_digest() -> str | None:
    """T3 と同じモジュールの sha(版の確認用の値の 1 つ)。T3 が予想の計算に使うファイルとして記録した一覧
    (config/predict_modules.json)の、各ファイルの今の sha をまとめた値。T3 の記録の行の module_digest と同じ作り方なので、
    比べれば T3 のときとコードが同じかが分かる。行に残すだけで、判定の対象に入れるかには使わない。"""
    try:
        from oddscap import modules

        base = modules.load_baseline()
        return modules.module_digest(base)[0] if base else None
    except Exception:  # noqa: BLE001 - T3 と同じモジュールの sha が作れないだけ(行は書く)
        return None


def acquire_lock(sleep=time.sleep) -> bool:
    waited = 0
    while True:
        try:
            LOCK.open("x").close()
            return True
        except FileExistsError:
            if waited >= LOCK_WAIT_SEC:
                return False
            sleep(LOCK_RETRY_SEC)
            waited += LOCK_RETRY_SEC


def read_and_snapshot(day: str, dest: Path, src: Path, odds_db: Path, sleep=time.sleep) -> tuple[dict, dict, dict]:
    """lock を持つ間だけ、T3 の記録の行を読み直し、T3 と同じ keiba.db のコピーを作る。コピーをファイルに書き出すのは lock を返した後。"""
    from oddscap import snapshot

    if not acquire_lock(sleep):
        raise RuntimeError("batch_lock_busy")
    try:
        rows, bodies = read_t3(day, odds_db)
        made_at = parts.now_iso()
        snap, info = snapshot.make_snapshot(day, src)
    finally:
        LOCK.unlink(missing_ok=True)  # 自分で作った lock だけ(acquire が成功したときだけここに来る)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.unlink(missing_ok=True)
        out = sqlite3.connect(dest)
        snap.backup(out)
        out.close()
    finally:
        snap.close()
    return rows, bodies, {**info, "made_at": made_at}


# ---- 記録の読み書き -----------------------------------------------------------------------------------
def load_lines(out_dir: Path) -> tuple[list[dict], int]:
    lines, broken = [], 0
    for f in sorted(out_dir.glob("*.jsonl")):
        if f.name == "runs.jsonl":
            continue
        for raw in f.read_text(encoding="utf-8").splitlines():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                broken += 1
    return lines, broken


def recorded(out_dir: Path, day: str) -> set[tuple[str, str | None]]:
    """その日の記録済みの (race_id, 方式)。T3 の記録の行が無かったレースは (race_id, None)。"""
    return {(ln.get("race_id"), ln.get("arm")) for ln in load_lines(out_dir)[0] if ln.get("day") == day}


def append_lines(out_dir: Path, day: str, lines: list[dict]) -> Path:
    """1 回の書き込みで足す。前の書き込みが途中で切れて末尾に改行が無ければ、先に改行を足す(次の行とつながらないように)。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{day[:7]}.jsonl"
    text = "".join(json.dumps(ln, ensure_ascii=False, default=str) + "\n" for ln in lines)
    if path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n"):
        text = "\n" + text
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def _status(out_dir: Path, day: str, state: str, **kw) -> dict:
    rec = {"day": day, "state": state, "at": parts.now_iso(), **kw}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "status.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    if state != "before_start":
        with (out_dir / "runs.jsonl").open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({k: rec[k] for k in ("day", "state", "at")} | {"detail": {k: v for k, v in kw.items() if k != "errors"}},
                               ensure_ascii=False, default=str) + "\n")
    return rec


def _take_run_lock(out_dir: Path) -> bool:
    """この記録のスクリプトが 2 つ同時に動かないようにする(タスクと、手で動かした実行)。
    6 時間より古い run.lock は、落ちた実行の残りとみなして取り直す。"""
    p = out_dir / "run.lock"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if p.exists() and time.time() - p.stat().st_mtime > RUN_LOCK_STALE_SEC:
            p.unlink()
        with p.open("x", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "at": parts.now_iso()}))
        return True
    except (FileExistsError, PermissionError):
        return False


def _clean_tmp(tmp: Path) -> list[str]:
    left = []
    for p in tmp.glob("*") if tmp.exists() else []:
        try:
            p.unlink()
        except OSError:
            left.append(p.name)
    return left


def run_child(arm: str, day: str, snap: Path, work: Path, out: Path, refit_path: Path) -> dict:
    cmd = [sys.executable, str(Path(__file__).resolve()), "arm", "--arm", arm, "--date", day, "--snap", str(snap),
           "--work", str(work), "--out", str(out), "--refit", str(refit_path)]
    try:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=CHILD_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        return {"arm": arm, "error": f"timeout {CHILD_TIMEOUT_SEC}s"}
    if r.returncode != 0 or not out.exists():
        return {"arm": arm, "error": f"exit {r.returncode}: {(r.stderr or '')[-300:]}"}
    return json.loads(out.read_text(encoding="utf-8"))


def build_lines(day: str, phase: str, t3: dict, snap_info: dict, results: dict[str, dict], version: dict,
                todo: dict[str, set[str]], no_t3_new: set[str]) -> list[dict]:
    """1 レース 1 方式 1 行の記録を作る。プログラムが落ちた方式(error)は書かない(次の実行で記録する)。
    ok の T3 の記録の行が無いレースは、方式の欄(arm)が空の 1 行。"""
    lines = []
    views = {rid: parts.t3_view(r) for rid, r in t3.items() if r.get("status") == "ok"}
    for rid in sorted(t3):
        row = t3[rid]
        if row.get("status") != "ok":
            if rid in no_t3_new:
                lines.append({"v": 1, "phase": phase, "day": day, "race_id": rid, "arm": None, "status": "no_t3",
                              "t3_reason": row.get("reason")})
            continue
        for arm, res in results.items():
            if res.get("error") or rid not in todo.get(arm, ()):
                continue
            out = res.get("out", {}).get(rid) or {"status": "no_run"}
            line = {
                "v": 1, "phase": phase, "day": day, "race_id": rid, "arm": arm, "status": "ok",
                "post_time": row.get("post_time"),
                "t3": {"id": row.get("morning_prediction_id"), "predicted_at": row.get("predicted_at"),
                       "shutuba_sha256": row.get("shutuba_sha256"), "snapshot_sha256": row.get("history_snapshot_sha256"),
                       "module_digest": row.get("module_digest")},
                "snapshot": {k: snap_info.get(k) for k in ("sha256", "rows", "through", "made_at")}
                | {"equal_t3": snap_info.get("sha256") == row.get("history_snapshot_sha256")},
                "out": out, "rules": res.get("rules"), "prep": res.get("prep"),
                "version": {**version, "probe": res.get("probe")},
            }
            if arm == "current":
                line["match_t3"] = parts.compare_t3(out, views.get(rid))
            lines.append(line)
    return lines


def _todo(rows: dict, done: set, arms: list[str]) -> tuple[dict[str, set[str]], set[str]]:
    ok = {rid for rid, r in rows.items() if r.get("status") == "ok"}
    todo = {a: {rid for rid in ok if (rid, a) not in done} for a in arms}
    no_t3_new = {rid for rid, r in rows.items() if r.get("status") != "ok" and (rid, None) not in done}
    return {a: s for a, s in todo.items() if s}, no_t3_new


def cmd_run(day: str, out_dir: Path = DATA, wait: bool = True, sleep=time.sleep, *, cfg: dict | None = None,
            src_db: Path | None = None, odds_db: Path | None = None, refit_path: Path | None = None) -> dict:
    """本番は引数なしで呼ぶ(keiba.db・keiba_odds.db・config/phase314_refit.json を使う)。
    引数での差し替えは、試運転のスクリプトとテストのためだけ。"""
    cfg = cfg or load_config()
    if day < cfg["record_from"]:
        return _status(out_dir, day, "before_start", record_from=cfg["record_from"])
    if not _take_run_lock(out_dir):
        return _status(out_dir, day, "busy")
    try:
        return _run_day(day, out_dir, wait, sleep, cfg, src_db or KEIBA_DB, odds_db or T3_DB, refit_path or parts.REFIT)
    except Exception as exc:  # noqa: BLE001 - その日の状態に残して終わる(行は書かないので、次の実行で記録できる)
        return _status(out_dir, day, "error", error=f"{type(exc).__name__}: {exc}"[:300])
    finally:
        try:
            (out_dir / "run.lock").unlink(missing_ok=True)
        except OSError:
            pass


def _run_day(day, out_dir, wait, sleep, cfg, src_db, odds_db, refit_path) -> dict:
    tmp = out_dir / "tmp"
    _clean_tmp(tmp)  # 前の実行(強制終了)の残り。run.lock を持っているので、動いている別の実行の物ではない
    tmp.mkdir(parents=True, exist_ok=True)
    refit = parts.load_refit(refit_path)
    arms = [a for a in cfg["arms"] if a == "current" or refit is not None]
    done = recorded(out_dir, day)
    waited = 0
    while True:  # T3 が終わるのを待つ(lock が無いのを見てから読む。最後の形は lock の中で読み直す)
        rows = read_t3(day, odds_db)[0] if not LOCK.exists() else {}
        if rows:
            break
        if not wait or waited >= T3_WAIT_SEC:
            return _status(out_dir, day, "t3_busy" if LOCK.exists() else "no_t3_day")
        sleep(T3_RETRY_SEC)
        waited += T3_RETRY_SEC
    todo, no_t3_new = _todo(rows, done, arms)
    if not todo and not no_t3_new:
        return _status(out_dir, day, "already")
    snap_path = tmp / f"snap_{day}.db"
    try:
        rows, bodies, snap_info = read_and_snapshot(day, snap_path, src_db, odds_db, sleep)
        todo, no_t3_new = _todo(rows, done, arms)
        results = {}
        for a in arms:
            if a not in todo:
                continue
            work = tmp / f"work_{day}_{a}.json"
            work.write_text(json.dumps({"races": [(rid, bodies[rid]) for rid in sorted(todo[a])]}, ensure_ascii=False), encoding="utf-8")
            results[a] = run_child(a, day, snap_path, work, tmp / f"out_{day}_{a}.json", refit_path)
    finally:
        left = _clean_tmp(tmp)
    version = {"own": parts.own_shas(), "module_digest": module_digest(), "code_commit": _git_head(), "dirty_own": _own_dirty()}
    lines = build_lines(day, phase_of(day, cfg), rows, snap_info, results, version, todo, no_t3_new)
    path = append_lines(out_dir, day, lines) if lines else None
    errors = {a: r["error"] for a, r in results.items() if r.get("error")}
    return _status(out_dir, day, "ok" if not errors else "partial", races=len(rows), lines=len(lines), arms=sorted(results),
                   skipped_arms=[a for a in cfg["arms"] if a not in arms], errors=errors, tmp_left=left,
                   file=path.name if path else None)


def cmd_arm(arm: str, day: str, snap: Path, work: Path, out: Path, refit_path: Path = parts.REFIT) -> None:
    """方式ごとに起動するプログラムの中身。1 つの方式だけを計算する。
    keiba.db のコピーのファイルをメモリに読み込んで使う(ファイルは書き換えない)。"""
    from keiba_ai.model_v2 import load_artifact

    # 見本テストの値(版の確認用の値の 1 つ)。修正方式の騎手名の差し替えやコピーの書き換えより前に計算する(どの方式でも同じ値になるように)
    probe = parts.probe_digest()
    conn = sqlite3.connect(":memory:")
    src = sqlite3.connect(f"file:{snap.as_posix()}?mode=ro", uri=True)
    src.backup(conn)
    src.close()
    races = [tuple(r) for r in json.loads(work.read_text(encoding="utf-8"))["races"]]
    rules, calibration = parts.arm_rules(arm, parts.load_refit(refit_path))
    artifact = replace(load_artifact(), adopted=False)  # T3 と同じ(morning.py:149)。確率モデル v2 は使われず、予想1 だけで計算する
    started = parts.now_iso()
    res, prep = parts.run_arm(arm, conn, day, races, rules=rules, calibration=calibration, artifact=artifact)
    out.write_text(json.dumps({"arm": arm, "out": res, "prep": prep, "probe": probe, "rules": parts.rules_view(rules, calibration),
                               "started_at": started, "ended_at": parts.now_iso()}, ensure_ascii=False, default=str), encoding="utf-8")


# ---- 件数の集計(結果を読まない) ---------------------------------------------------------------------
def load_reg(path: Path = parts.REG) -> dict | None:
    """事前登録が無ければ None。あるのに読めなければ {"_broken": 理由}(件数の集計を止める)。"""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"_broken": type(exc).__name__}


def _run_states(out_dir: Path) -> dict:
    last: dict[str, str] = {}
    p = out_dir / "runs.jsonl"
    for raw in p.read_text(encoding="utf-8").splitlines() if p.exists() else []:
        try:
            r = json.loads(raw)
            last[r["day"]] = r["state"]
        except (ValueError, KeyError, TypeError):
            continue
    out: dict[str, int] = {}
    for st in last.values():
        out[st] = out.get(st, 0) + 1
    return out


def counts(out_dir: Path = DATA, reg: dict | None = None, own: dict | None = None, cfg: dict | None = None) -> dict:
    """件数の集計(counts)。件数だけを出す。払戻・着順・回収率・的中・差・信頼区間は読まない・出さない。"""
    if reg is not None and reg.get("_broken"):
        return {"stopped": "registration_unreadable"}
    if reg is None and cfg is not None and cfg.get("count_from"):
        return {"stopped": "registration_missing"}
    if reg is not None and (own or parts.own_shas()) != reg.get("own_sha256"):
        return {"stopped": "own_files_changed_since_registration"}
    lines, broken = load_lines(out_dir)
    by_race: dict[tuple, dict] = {}
    dup = 0
    for ln in lines:
        key, arm = (ln.get("day"), ln.get("race_id")), ln.get("arm") or "_none"
        if arm in by_race.get(key, {}):
            dup += 1
            continue
        by_race.setdefault(key, {})[arm] = ln
    # "construction" = 本番との一致確認(行の match_t3)の件数。match = 合った数、mismatch = 合わなかった理由ごとの数。
    # "races"・"days" の鍵は記録の時期(trial・count・after。phase_of)。
    out = {"registered": reg is not None, "lines": len(lines), "broken": broken, "duplicate": dup,
           "days": {}, "races": {}, "no_t3": 0, "by_arm": {}, "construction": {"match": 0, "mismatch": {}},
           "snapshot_equal_t3": {"yes": 0, "no": 0}, "honmei_changed": {}, "verdict_changed": {}, "flat_jump": {"flat": 0, "jump": 0},
           "current_rules_changed": 0, "countable": 0, "not_countable": {}, "prep_last": None, "run_states": _run_states(out_dir)}
    days: dict[str, set] = {}
    for (day, _rid), arms_all in sorted(by_race.items()):
        arms = {a: ln for a, ln in arms_all.items() if a != "_none"}
        first = next(iter(arms_all.values()))
        ph = first.get("phase", "?")
        days.setdefault(ph, set()).add(day)
        out["races"][ph] = out["races"].get(ph, 0) + 1
        if not arms:
            out["no_t3"] += 1
        cur = arms.get("current")
        for arm, ln in arms.items():
            st = ln.get("out", {}).get("status", "?")
            out["by_arm"].setdefault(arm, {}).setdefault(st, 0)
            out["by_arm"][arm][st] += 1
            if arm == "fixed" and ln.get("prep"):
                out["prep_last"] = {"day": day, **ln["prep"]}
        if cur is not None:
            m = cur.get("match_t3")
            if m is None:
                out["construction"]["match"] += 1
            else:
                out["construction"]["mismatch"][m] = out["construction"]["mismatch"].get(m, 0) + 1
            out["snapshot_equal_t3"]["yes" if cur.get("snapshot", {}).get("equal_t3") else "no"] += 1
            if reg is not None and reg.get("current_rules") and cur.get("rules") != reg["current_rules"]:
                out["current_rules_changed"] += 1
            if cur.get("out", {}).get("status") == "ok":
                out["flat_jump"]["jump" if parts.is_jump(cur["out"].get("conditions")) else "flat"] += 1
            for arm in parts.REFIT_ARMS:
                other = arms.get(arm)
                if other is None or cur.get("out", {}).get("status") != "ok" or other.get("out", {}).get("status") != "ok":
                    continue
                hc = out["honmei_changed"].setdefault(arm, {"same": 0, "changed": 0})
                hc["changed" if other["out"]["honmei"] != cur["out"]["honmei"] else "same"] += 1
                vc = out["verdict_changed"].setdefault(arm, {"same": 0, "changed": 0})
                vc["changed" if other["out"]["verdict"] != cur["out"]["verdict"] else "same"] += 1
        ok, why = parts.countable(arms or {"current": {"status": "no_t3"}}, reg)
        if ok:
            out["countable"] += 1
        else:
            out["not_countable"][why] = out["not_countable"].get(why, 0) + 1
    out["days"] = {ph: len(s) for ph, s in days.items()}
    return {"made_at": parts.now_iso(), **out}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--date", default=None, help="省くと今日(Windows のタスクは日付を渡せないため。2026-11-26)")
    r.add_argument("--no-wait", action="store_true")
    a = sub.add_parser("arm")
    a.add_argument("--arm", required=True, choices=parts.ARMS)
    a.add_argument("--date", required=True)
    a.add_argument("--snap", required=True, type=Path)
    a.add_argument("--work", required=True, type=Path)
    a.add_argument("--out", required=True, type=Path)
    a.add_argument("--refit", type=Path, default=parts.REFIT)
    sub.add_parser("counts")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        st = cmd_run(args.date or time.strftime("%Y-%m-%d"), wait=not args.no_wait)
        print(json.dumps(st, ensure_ascii=False, indent=1))
        return 0 if st["state"] in OK_STATES else 1
    if args.cmd == "arm":
        cmd_arm(args.arm, args.date, args.snap, args.work, args.out, args.refit)
        return 0
    print(json.dumps(counts(reg=load_reg(), cfg=load_config()), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window

    no_window.install()
    raise SystemExit(main())
