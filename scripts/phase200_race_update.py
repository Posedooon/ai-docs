"""phase200 段 A: 中央の RACE を JV-Link から取り、keiba_jv.db に積み足す(reports/phase200_data_architecture_design.md A3・A4)。

使い方(初回はユーザーの承認つき。11/03「やっていい」。週次は月 21:00、Windows のタスクの登録は承認の後):
  uv run python scripts/phase200_race_update.py            前回の成功の最後の提供の時刻から(初回 20261004000000)
  uv run python scripts/phase200_race_update.py --plan     始めてよいか・fromtime・締め切りだけ見る(JV-Link に行かない)
  uv run python scripts/phase200_race_update.py --spec DIFN [--count-only]   phase217 の DIFN だけ(手の試し。承認つき)
  引数なし(週次のタスク)は RACE、続けて config/jvlink_schedule.json の jobs の DIFN の行が enabled のときだけ DIFN(phase217 J7)。

守り: 時間割(config/jvlink_schedule.json)の決まった取得の前後と土日の昼は始めない・TFJV.EXE が動いていれば始めない・
JV-Link の lock は phase203 の部品(scripts/jvlink_lock.py)で 1 回の実行全体を囲み、取れなければ締め切りまで待つ(奪わない)・
次の決まった取得の 15 分前を締め切りに子のプロセスを止める。
取り込みは何度やっても同じ結果(jvdata の区分の規則)。全部入れて finalize した後にだけ ok と last_file_ts を書く(A4)。
生は data/raw/jravan/race_cur/ に gz(読み戻して sha が合えば元を消す)。取り込みの後にその期間だけ phase197 の突き合わせ。
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import jvdata as J  # noqa: E402

DB = ROOT / "keiba_jv.db"
RAW_DIR = ROOT / "data" / "raw" / "jravan" / "race_cur"
LOG = ROOT / "logs" / "jvrace"  # .gitignore(夜に作業ツリーを汚すと launcher が朝の予想の停止を警告する)。要約は会話で reports に写す
PS_SCRIPT = ROOT / "scripts" / "jvhist" / "fetch_race.ps1"
INITIAL_FROMTIME = "20261004000000"  # TARGET の手元の最後のレースの日(phase197 段 1)
MIN_BUDGET_SEC = 600
# phase217 J6: DIFN は source と fromtime を RACE と別に持つ。初回は TARGET の作成日 10/08 より前から重ねる(版の規則で何度入れても同じ)
SPECS = {
    "RACE": {"source": "jvlink", "initial": INITIAL_FROMTIME, "keep": None, "prefix": "race", "log": "update"},
    "DIFN": {"source": "jvlink_difn", "initial": "20261001000000", "keep": ("UM", "KS", "CH", "RA", "SE"), "prefix": "difn",
             "log": "difn"},  # サイトの行(build_site.jv_update_row)は update_*.json だけを読む
}


def plan_fromtime(conn: sqlite3.Connection, source: str = "jvlink", initial: str = INITIAL_FROMTIME) -> str:
    """前回の成功(ok=1)の取り込みの最後の提供の時刻。無ければ初回の値。失敗の行は見ない(A4)。"""
    row = conn.execute("SELECT last_file_ts FROM load_log WHERE source=? AND ok=1 AND last_file_ts IS NOT NULL "
                       "ORDER BY seq DESC LIMIT 1", (source,)).fetchone()
    return row[0] if row else initial


def difn_enabled() -> bool:
    """週次で DIFN を続けるか(config/jvlink_schedule.json の jobs の phase217 の行の enabled。無ければ False)。"""
    import jvlink_slots as S
    return any(j.get("name", "").startswith("phase217") and j.get("enabled") is True for j in S.load().get("jobs", []))


def run_ps(fromtime: str, raw: Path, summary: Path, budget_sec: int, run=None, *, spec: str = "RACE", keep=None,
           count_only: bool = False, on_child=None) -> dict:
    """fetch_race.ps1 を子で動かす。run を渡せば(テスト)それで、無ければ Popen で起こして子の pid を on_child に渡す(phase203 8 章 1)。"""
    from jvodds.fetch import PS32
    raw.parent.mkdir(parents=True, exist_ok=True)
    cmd = [PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT), "-FromTime", fromtime,
           "-RawPath", str(raw), "-SummaryPath", str(summary), "-DataSpec", spec, "-Option", "1",
           "-StatusWaitSec", str(max(60, budget_sec - 120))]
    if keep:
        cmd += ["-Keep", ",".join(keep)]
    if count_only:
        cmd += ["-CountOnly"]
    try:
        if run is not None:
            run(cmd, capture_output=True, timeout=budget_sec)
        else:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if on_child:
                on_child(p.pid)
            try:
                p.wait(timeout=budget_sec)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                raise
    except subprocess.TimeoutExpired:
        return {"exception": f"締め切り({budget_sec} 秒)を越えたので止めた"}
    if not summary.exists():
        return {"exception": "summary が無い(PowerShell が落ちた)"}
    return json.loads(summary.read_text(encoding="utf-8-sig"))


def load_raw(conn: sqlite3.Connection, raw: Path) -> dict:
    """fetch_race.ps1 の生(1 行 = ファイル名<TAB>レコード、cp932)を 1 つのトランザクションで積む。"""
    counts: dict[str, int] = {}
    conn.execute("BEGIN")
    try:
        for line in raw.read_bytes().split(b"\n"):
            line = line.rstrip(b"\r")
            if not line.strip():
                continue
            if b"\t" not in line:
                raise J.ParseError("タブが無い行")
            fname, rec = line.split(b"\t", 1)
            J.load_record(conn, rec, fname.decode("ascii", "replace"), counts)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    counts["finalize_dead_heat_margin"] = J.finalize(conn)
    return counts


def gzip_verified(raw: Path) -> tuple[Path, str]:
    data = raw.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    gz = raw.with_name(raw.name + ".gz")
    with gzip.open(gz, "wb") as g:
        g.write(data)
    with gzip.open(gz, "rb") as g:
        if hashlib.sha256(g.read()).hexdigest() != sha:
            raise RuntimeError(f"gz の読み戻しの sha が合わない: {gz}")
    raw.unlink()
    return gz, sha


def parity_brief(lo: str, hi: str) -> dict:
    """取り込んだ期間だけ phase197 の突き合わせ(件数・まれな型・払戻の金額。着順の集計は出さない)。"""
    import phase197_parity as P
    jv, nk = P.ro(DB), P.ro(P.MAIN)
    try:
        r = P.compare_period(jv, nk, lo, hi)
    finally:
        jv.close()
        nk.close()
    low = sorted(f for f, v in {**r["race_fields"], **r["entry_fields"]}.items()
                 if not v["soft"] and v["match_rate"] is not None and v["match_rate"] < 0.999)
    return {"from": lo, "to": hi, "races": {k: (len(v) if isinstance(v, list) else v) for k, v in r["races"].items()},
            "entries_only": [len(r["entries"]["only_jv"]), len(r["entries"]["only_nk"])], "rare": r["rare"]["by_type"],
            "payouts_amount_diff": r["payouts"]["amounts_diff"], "fields_below_999": low}


def _guard(now: datetime) -> int:
    """始めてよいかを見て、子の上限(秒)を返す。だめなら SystemExit(始めない理由)。"""
    import jvlink_slots as S
    from jvhist.fetch import race_day_noon
    from phase197_build_jv_db import target_running
    why = S.blocked(now) or ("土日の昼" if race_day_noon(now) else None)
    if why is None and target_running() is not False:
        why = "TARGET(TFJV.EXE)が動いている、または確かめられない"
    budget = int((S.deadline(now) - now).total_seconds())
    if why is None and budget < MIN_BUDGET_SEC:
        why = f"次の決まった取得まで {budget} 秒しかない"
    if why:
        raise SystemExit(f"始めない: {why}")
    return budget


@contextlib.contextmanager
def _jv_hold(who: str, guards: bool):
    """phase203 の部品で JV-Link を持つ(同じ実行の中の再入は数えるだけ)。取れなければ始めない(終了コード 2)。"""
    if not guards:
        yield None
        return
    import jvlink_lock as JL
    try:
        with JL.hold(who) as h:
            yield h
    except JL.LockBusy as exc:
        raise SystemExit(f"始めない: {exc}") from None


def update(now: datetime | None = None, *, spec: str = "RACE", db: Path = DB, raw_dir: Path = RAW_DIR, guards: bool = True,
           run=None, fromtime: str | None = None, parity: bool = True) -> dict:
    cfg = SPECS[spec]
    now = now or datetime.now()
    conn = sqlite3.connect(db, isolation_level=None)
    J.init_jv_db(conn)
    ft = fromtime or plan_fromtime(conn, cfg["source"], cfg["initial"])
    budget = MIN_BUDGET_SEC * 3
    try:
        if guards:
            budget = _guard(now)
    except SystemExit:
        conn.close()
        raise
    stamp = now.strftime("%Y%m%d%H%M%S")
    raw, summary = raw_dir / f"{cfg['prefix']}_{stamp}.txt", raw_dir / f"{cfg['prefix']}_{stamp}.summary.json"
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        with _jv_hold(f"phase200_{spec}", guards) as h:
            if guards:  # 待った後は締め切りまでの残りで上限を決め直す
                budget = _guard(datetime.now())
            s = run_ps(ft, raw, summary, budget, run=run, spec=spec, keep=cfg["keep"], on_child=h.note_child if h else None)
    except SystemExit:
        conn.close()
        raise
    out = {"spec": spec, "fromtime": ft,
           "jv": {k: s.get(k) for k in ("open_rc", "readcount", "downloadcount", "lastfiletimestamp", "read_rc",
                                        "records", "kept", "by_type", "exception")}}
    ok, err, counts, gz_rel, sha, last_ts = False, None, {}, None, None, None
    try:
        if s.get("exception") or s.get("init_rc") not in (0, None):
            raise RuntimeError(s.get("exception") or f"JVInit {s.get('init_rc')}")
        if s.get("open_rc") == -1:  # 該当データなし: 何も入れず、fromtime も進めない
            ok, last_ts = True, ft
        elif s.get("open_rc") != 0 or s.get("read_rc") != 0:
            raise RuntimeError(f"open_rc {s.get('open_rc')} / read_rc {s.get('read_rc')}")
        else:
            counts = load_raw(conn, raw) if raw.exists() else {}
            if raw.exists():
                gz, sha = gzip_verified(raw)
                gz_rel = gz.relative_to(ROOT).as_posix() if gz.is_relative_to(ROOT) else str(gz)
            ok, last_ts = True, s.get("lastfiletimestamp") or ft
    except Exception as exc:  # noqa: BLE001 - 失敗は理由つきで記録し、fromtime は進めない
        err = f"{type(exc).__name__}: {exc}"
    max_date = conn.execute("SELECT max(date) FROM races").fetchone()[0]
    conn.execute("INSERT INTO load_log (source, started_at, ended_at, files, counts, max_race_date, ok, last_file_ts, error) "
                 "VALUES (?,?,?,?,?,?,?,?,?)",
                 (cfg["source"], started, datetime.now().astimezone().isoformat(timespec="seconds"),
                  json.dumps({"raw_gz": gz_rel, "raw_sha256": sha, "summary": summary.name}, ensure_ascii=False),
                  json.dumps(dict(sorted(Counter(counts).items()))), max_date, int(ok), last_ts if ok else None, err))
    conn.close()
    out.update({"ok": ok, "error": err, "counts": counts, "max_race_date": max_date, "next_fromtime": last_ts if ok else ft})
    if ok and parity and counts and max_date and spec == "RACE":  # 突き合わせは RACE だけ(phase217 J6)
        lo = f"{ft[:4]}-{ft[4:6]}-{ft[6:8]}"
        out["parity"] = parity_brief(lo, max_date)
    return out


def count_only(spec: str, fromtime: str | None = None, *, db: Path = DB, raw_dir: Path = RAW_DIR, run=None) -> dict:
    """JVOpen の戻り値・readcount・downloadcount だけを見る(取り込まない・fromtime を進めない)。phase217 4 章の試し。"""
    cfg = SPECS[spec]
    conn = sqlite3.connect(db)
    J.init_jv_db(conn)
    ft = fromtime or plan_fromtime(conn, cfg["source"], cfg["initial"])
    conn.close()
    budget = _guard(datetime.now())
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    raw, summary = raw_dir / f"{cfg['prefix']}_count_{stamp}.txt", raw_dir / f"{cfg['prefix']}_count_{stamp}.summary.json"
    with _jv_hold(f"phase200_{spec}_count", True) as h:
        s = run_ps(ft, raw, summary, min(budget, 900), run=run, spec=spec, keep=cfg["keep"], count_only=True,
                   on_child=h.note_child if h else None)
    return {"spec": spec, "fromtime": ft, "count_only": True,
            "jv": {k: s.get(k) for k in ("init_rc", "open_rc", "readcount", "downloadcount", "lastfiletimestamp", "exception")}}


def _save(out: dict, kind: str) -> Path:
    LOG.mkdir(parents=True, exist_ok=True)
    path = LOG / f"{kind}_{datetime.now():%Y%m%d%H%M%S}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "counts"}, ensure_ascii=False)[:4000])
    print(f"記録: {path.relative_to(ROOT)}", flush=True)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", action="store_true", help="始めてよいか・fromtime・締め切りだけ")
    ap.add_argument("--fromtime", default=None)
    ap.add_argument("--spec", choices=tuple(SPECS), default=None, help="1 つだけ(手)。無ければ RACE と、enabled なら DIFN")
    ap.add_argument("--count-only", action="store_true", help="--spec と一緒に。JVOpen の件数だけ")
    a = ap.parse_args(argv)
    if a.plan:
        import jvlink_slots as S
        now = datetime.now()
        conn = sqlite3.connect(DB)
        J.init_jv_db(conn)
        fts = {sp: plan_fromtime(conn, c["source"], c["initial"]) for sp, c in SPECS.items()}
        conn.close()
        print(json.dumps({"blocked": S.blocked(now), "fromtime": a.fromtime or fts, "difn_enabled": difn_enabled(),
                          "deadline": S.deadline(now).isoformat(timespec="minutes")}, ensure_ascii=False))
        return 0
    if a.count_only:
        if not a.spec:
            raise SystemExit("--count-only は --spec と一緒に")
        _save(count_only(a.spec, a.fromtime), f"count_{SPECS[a.spec]['log']}")
        return 0
    specs = [a.spec] if a.spec else ["RACE"] + (["DIFN"] if difn_enabled() else [])
    rc = 0
    _guard(datetime.now())  # 時間割・土日の昼・TARGET なら lock を待たずにすぐ止める(前と同じ)
    with J.DbLock(who="phase200_update"), _jv_hold("phase200_weekly", True):  # 書き手の排他・JV-Link は 1 回の実行で 1 回(reviewer 2)
        for sp in specs:
            out = update(spec=sp, fromtime=a.fromtime if a.spec else None)
            _save(out, SPECS[sp]["log"])
            rc = rc or (0 if out["ok"] else 1)
    return rc


def _main_guarded() -> int:
    """SystemExit(始めない理由)も終了コード 2 としてログに残す(タスクから起こしたときに理由が見えるように)。"""
    try:
        return main()
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code)
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(_main_guarded())
