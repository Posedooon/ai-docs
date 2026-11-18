"""phase314 予想1 を直した別の版の前向きの記録(設計 reports/phase314_a1_fixed_shadow_design.md 2 章)。画面には出さない。

run --date D : 朝の予想(T3)が終わった後に 1 回(Windows のタスク。登録と起こし直しはユーザー)。
    1. T3 の行(keiba_odds.db を読み取り専用で開き、すぐ閉じる)と保存済みの出馬表の本文(sha を照らす)を集める。
    2. weekend_batch.lock を持つ間だけ、T3 と同じ make_snapshot で keiba.db の写し(開催日より前)を作り、ファイルに置く。
    3. 腕ごとに子のプロセス(arm)を 1 つずつ起こし、cli.predict_race を T3 と同じ引数で呼ぶ(騎手名の差し替えが他の腕に漏れない)。
    4. data/phase314/YYYY-MM.jsonl に 1 レース 1 腕 1 行で足す。写しのファイルは消す。
counts : 件数・作りの対照の一致・◎ と判定が替わった数・数えに入る/入らない理由だけ。払戻・回収率・的中・差・区間は出さない
    (研究方針 14.4。結果の DB は開かない)。自分の部品が登録と違えば数えを止める。
外の取得はしない(出馬表は T3 が保存した本文、オッズは取らない)。
"""
from __future__ import annotations

import argparse
import json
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


def load_config(path: Path = parts.CONFIG) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def phase_of(day: str, cfg: dict) -> str:
    """trial = 登録の前(数えない試し)、count = 登録の後の最初の開催日〜count_to、after = 窓の後(延長しない。設計 3 章 Q7)。"""
    if not cfg.get("count_from") or day < cfg["count_from"]:
        return "trial"
    return "count" if day <= cfg["count_to"] else "after"


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def read_t3(day: str, odds_db: Path = T3_DB) -> tuple[dict, dict]:
    """T3 の行と本文を一度に読んで閉じる(取得の書き込みを待たせない)。"""
    conn = _ro(odds_db)
    try:
        rows = parts.t3_rows(conn, day)
        bodies = {rid: parts.t3_body(conn, r) for rid, r in rows.items() if r.get("status") == "ok"}
    finally:
        conn.close()
    return rows, bodies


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
    """T3 の基準の一覧(config/predict_modules.json)のファイルの今の sha のまとめ。T3 の行の module_digest と同じ作り。"""
    try:
        from oddscap import modules

        base = modules.load_baseline()
        return modules.module_digest(base)[0] if base else None
    except Exception:  # noqa: BLE001 - 印が作れないだけ(行は書く)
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


def make_snapshot_file(day: str, dest: Path, src: Path = KEIBA_DB) -> dict:
    """T3 と同じ写しを lock を持つ間だけ作り、ファイルに置く(子が読み込む)。"""
    from oddscap import snapshot

    if not acquire_lock():
        raise RuntimeError("batch_lock_busy")
    try:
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
    return {**info, "made_at": made_at}


def recorded_days(out_dir: Path) -> set[str]:
    days = set()
    for f in sorted(out_dir.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                days.add(json.loads(line)["day"])
            except (ValueError, KeyError, TypeError):
                continue
    return days


def _status(out_dir: Path, day: str, state: str, **kw) -> dict:
    rec = {"day": day, "state": state, "at": parts.now_iso(), **kw}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "status.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def run_child(arm: str, day: str, snap: Path, work: Path, out: Path, refit_path: Path) -> dict:
    cmd = [sys.executable, str(Path(__file__).resolve()), "arm", "--arm", arm, "--date", day, "--snap", str(snap),
           "--work", str(work), "--out", str(out), "--refit", str(refit_path)]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=CHILD_TIMEOUT_SEC)
    if r.returncode != 0 or not out.exists():
        return {"arm": arm, "error": f"exit {r.returncode}: {(r.stderr or '')[-300:]}"}
    return json.loads(out.read_text(encoding="utf-8"))


def build_lines(day: str, phase: str, t3: dict, snap_info: dict, results: dict[str, dict], version: dict) -> list[dict]:
    """1 レース 1 腕 1 行。ok の T3 の行が無いレースは arm なしの 1 行(欠けとして数える)。"""
    lines = []
    views = {rid: parts.t3_view(r) for rid, r in t3.items() if r.get("status") == "ok"}
    for rid in sorted(t3):
        row = t3[rid]
        if row.get("status") != "ok":
            lines.append({"v": 1, "phase": phase, "day": day, "race_id": rid, "arm": None, "status": "no_t3",
                          "t3_reason": row.get("reason")})
            continue
        for arm, res in results.items():
            out = res.get("out", {}).get(rid) or {"status": "no_run", "error": res.get("error")}
            line = {
                "v": 1, "phase": phase, "day": day, "race_id": rid, "arm": arm, "status": "ok",
                "post_time": row.get("post_time"),
                "t3": {"id": row.get("morning_prediction_id"), "predicted_at": row.get("predicted_at"),
                       "shutuba_sha256": row.get("shutuba_sha256"), "snapshot_sha256": row.get("history_snapshot_sha256"),
                       "module_digest": row.get("module_digest")},
                "snapshot": {k: snap_info.get(k) for k in ("sha256", "rows", "through", "made_at")}
                | {"equal_t3": snap_info.get("sha256") == row.get("history_snapshot_sha256")},
                "out": out, "rules": res.get("rules"), "prep": res.get("prep"),
                "version": {**version, "probe": results.get("current", {}).get("probe")},
            }
            if arm == "current":
                line["match_t3"] = parts.compare_t3(out, views.get(rid))
            lines.append(line)
    return lines


def append_lines(out_dir: Path, day: str, lines: list[dict]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{day[:7]}.jsonl"
    with path.open("a", encoding="utf-8", newline="\n") as f:
        for ln in lines:
            f.write(json.dumps(ln, ensure_ascii=False, default=str) + "\n")
    return path


def cmd_run(day: str, out_dir: Path = DATA, wait: bool = True, sleep=time.sleep, *, cfg: dict | None = None,
            src_db: Path | None = None, odds_db: Path | None = None, refit_path: Path | None = None) -> dict:
    """本番は引数なし(keiba.db・keiba_odds.db・config/phase314_refit.json)。差し替えは試しの道具とテストのためだけ。"""
    cfg = cfg or load_config()
    src_db, odds_db, refit_path = src_db or KEIBA_DB, odds_db or T3_DB, refit_path or parts.REFIT
    if day < cfg["record_from"]:
        return _status(out_dir, day, "before_start", record_from=cfg["record_from"])
    if day in recorded_days(out_dir):
        return _status(out_dir, day, "already")
    waited = 0
    while True:
        rows, bodies = read_t3(day, odds_db)
        if rows and not LOCK.exists():
            break
        if not wait or waited >= T3_WAIT_SEC:
            return _status(out_dir, day, "no_t3_day" if not rows else "t3_busy")
        sleep(T3_RETRY_SEC)
        waited += T3_RETRY_SEC
    for rid, html in bodies.items():
        if html is None:
            rows[rid] = {"race_id": rid, "status": "no_ok_row", "reason": "shutuba_sha_mismatch"}
    races = [(rid, bodies[rid]) for rid in sorted(rows) if rows[rid].get("status") == "ok"]
    refit = parts.load_refit(refit_path)
    arms = [a for a in cfg["arms"] if a == "current" or refit is not None]
    tmp = out_dir / "tmp"
    snap_path, work = tmp / f"snap_{day}.db", tmp / f"work_{day}.json"
    try:
        snap_info = make_snapshot_file(day, snap_path, src_db)
        work.write_text(json.dumps({"races": races}, ensure_ascii=False), encoding="utf-8")
        results = {a: run_child(a, day, snap_path, work, tmp / f"out_{day}_{a}.json", refit_path) for a in arms}
    finally:
        for p in tmp.glob(f"*_{day}*"):
            p.unlink(missing_ok=True)
    version = {"own": parts.own_shas(), "module_digest": module_digest(), "code_commit": _git_head(), "dirty_own": _own_dirty()}
    lines = build_lines(day, phase_of(day, cfg), rows, snap_info, results, version)
    path = append_lines(out_dir, day, lines)
    errors = {a: r["error"] for a, r in results.items() if r.get("error")}
    return _status(out_dir, day, "ok" if not errors else "partial", races=len(rows), lines=len(lines), arms=arms,
                   skipped_arms=[a for a in cfg["arms"] if a not in arms], errors=errors, file=path.name)


def cmd_arm(arm: str, day: str, snap: Path, work: Path, out: Path, refit_path: Path = parts.REFIT) -> None:
    """子のプロセス: 1 つの腕だけ。写しのファイルをメモリに読み込んで使う(ファイルは書き換えない)。"""
    from keiba_ai.model_v2 import load_artifact

    probe = parts.probe_digest() if arm == "current" else None  # 何も差し替えていない最初に
    conn = sqlite3.connect(":memory:")
    src = sqlite3.connect(f"file:{snap.as_posix()}?mode=ro", uri=True)
    src.backup(conn)
    src.close()
    races = [tuple(r) for r in json.loads(work.read_text(encoding="utf-8"))["races"]]
    rules, calibration = parts.arm_rules(arm, parts.load_refit(refit_path))
    artifact = replace(load_artifact(), adopted=False)  # T3 と同じ(morning.py:149)
    started = parts.now_iso()
    res, prep = parts.run_arm(arm, conn, day, races, rules=rules, calibration=calibration, artifact=artifact)
    out.write_text(json.dumps({"arm": arm, "out": res, "prep": prep, "probe": probe, "rules": parts.rules_view(rules, calibration),
                               "started_at": started, "ended_at": parts.now_iso()}, ensure_ascii=False, default=str), encoding="utf-8")


# ---- 数え(結果を読まない) ---------------------------------------------------------------------------
def load_lines(out_dir: Path) -> tuple[list[dict], int]:
    lines, broken = [], 0
    for f in sorted(out_dir.glob("*.jsonl")):
        for raw in f.read_text(encoding="utf-8").splitlines():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                broken += 1
    return lines, broken


def load_reg(path: Path = parts.REG) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def counts(out_dir: Path = DATA, reg: dict | None = None, own: dict | None = None) -> dict:
    """件数だけ。払戻・着順・回収率・的中・差・区間は読まない・出さない。"""
    if reg is not None and (own or parts.own_shas()) != reg.get("own_sha256"):
        return {"stopped": "own_files_changed_since_registration"}
    lines, broken = load_lines(out_dir)
    by_race: dict[tuple, dict] = {}
    dup = 0
    missing = 0
    for ln in lines:
        if ln.get("arm") is None:
            missing += 1
            by_race.setdefault((ln.get("day"), ln.get("race_id")), {})["_none"] = ln
            continue
        key = (ln.get("day"), ln.get("race_id"))
        if ln["arm"] in by_race.get(key, {}):
            dup += 1
            continue
        by_race.setdefault(key, {})[ln["arm"]] = ln
    out = {"made_at": parts.now_iso(), "registered": reg is not None, "lines": len(lines), "broken": broken, "duplicate": dup,
           "days": {}, "races": {}, "no_t3": missing, "by_arm": {}, "construction": {"match": 0, "mismatch": {}},
           "snapshot_equal_t3": {"yes": 0, "no": 0}, "honmei_changed": {}, "verdict_changed": {}, "flat_jump": {"flat": 0, "jump": 0},
           "countable": 0, "not_countable": {}, "prep_last": None}
    days: dict[str, set] = {}
    for (day, _rid), arms in sorted(by_race.items()):
        first = next(iter(arms.values()))
        ph = first.get("phase", "?")
        days.setdefault(ph, set()).add(day)
        out["races"][ph] = out["races"].get(ph, 0) + 1
        cur = arms.get("current")
        for arm, ln in arms.items():
            if arm == "_none":
                continue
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
        ok, why = parts.countable({a: ln for a, ln in arms.items() if a != "_none"} or {"current": {"status": "no_t3"}}, reg)
        if ok:
            out["countable"] += 1
        else:
            out["not_countable"][why] = out["not_countable"].get(why, 0) + 1
    out["days"] = {ph: len(s) for ph, s in days.items()}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--date", required=True)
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
        print(json.dumps(cmd_run(args.date, wait=not args.no_wait), ensure_ascii=False, indent=1))
    elif args.cmd == "arm":
        cmd_arm(args.arm, args.date, args.snap, args.work, args.out, args.refit)
    else:
        print(json.dumps(counts(reg=load_reg()), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window

    no_window.install()
    raise SystemExit(main())
