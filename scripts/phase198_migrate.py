"""phase198: 時系列オッズの DB を v2 の形に作り直す(reports/phase198_storage_design.md 4・4.1)。

使い方(各段の実行の前にユーザーの承認。11/03「1,2許可」。馬連 → 単複の順):
  uv run python scripts/phase198_migrate.py check  --kind umaren   前提だけ見る(時間・lock・空き・-journal)
  uv run python scripts/phase198_migrate.py build  --kind umaren   元を読むだけで *.v2.db を作る(S7)
  uv run python scripts/phase198_migrate.py verify --kind umaren   新旧の照合(S5・S8)→ reports/phase198_logs/verify_*.json
  uv run python scripts/phase198_migrate.py swap   --kind umaren   照合が通っていれば 元 → *.v1.db、v2 → 元の名前(S6・S9)
  uv run python scripts/phase198_migrate.py rollback --kind umaren 名前を戻す

守り: 火 21:30〜水 01:00(週次と H113 の counts)は始めない。作業の間は jvlink.lock を持ち、両方の STOP を置く(終わったら置いた物だけ外す)。
元のファイルは開くのも mode=ro だけ。元を消すのはこのスクリプトではしない(ユーザーの確認の後に手で)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import db as jdb  # noqa: E402
from jvodds import db_umaren as udb  # noqa: E402
from jvodds import db_v2 as V  # noqa: E402

LOG = ROOT / "reports" / "phase198_logs"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase198 移し替えの開始"
WRITERS = (ROOT / "scripts" / "jvodds" / "fetch.py", ROOT / "scripts" / "jvodds" / "fetch_o2.py")
LOCK = ROOT / "data" / "raw" / "jravan" / "jvlink.lock"
STOPS = (ROOT / "data" / "raw" / "jravan" / "odds_ts" / "STOP", ROOT / "data" / "raw" / "jravan" / "umaren_ts" / "STOP")
FREE_MIN = 12 * 1024 ** 3
CHUNK = 500
AS_OF = {"odds": jdb.as_of, "umaren": udb.as_of_umaren}


def paths(kind: str, base: Path | None = None) -> dict[str, Path]:
    p = Path(V.KINDS[kind]["path"]) if base is None else base
    return {"old": p, "v2": p.with_suffix(".v2.db"), "tmp": p.with_suffix(".v2.tmp.db"), "v1": p.with_suffix(".v1.db")}


def ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def stat(p: Path) -> dict:
    s = p.stat()
    return {"size": s.st_size, "mtime_ns": s.st_mtime_ns}


def weekly_window(now: datetime) -> bool:
    h = now.hour + now.minute / 60
    return (now.weekday() == 1 and h >= 21.5) or (now.weekday() == 2 and h < 1)


def preconditions(kind: str, base: Path | None = None, now: datetime | None = None, free=shutil.disk_usage,
                  need_space: bool = True) -> list[str]:
    """始めてはいけない理由の一覧(空なら通る)。空き(S7)は build のときだけ見る(verify・swap は大きな物を書かない。
    単複は v2 を作った後の空きが 14.8 GiB で、同じ条件だと照合に入れなかった、11/05)。"""
    p = paths(kind, base)
    bad = []
    if weekly_window(now or datetime.now()):
        bad.append("火 21:30〜水 01:00(時系列オッズの週次・H113 の counts)")
    if LOCK.exists() and base is None:
        bad.append(f"JV-Link の lock がある({LOCK.name})。取得中")
    if not p["old"].exists():
        bad.append(f"元が無い: {p['old'].name}")
    for suf in ("-journal", "-wal"):
        if Path(str(p["old"]) + suf).exists():
            bad.append(f"{p['old'].name}{suf} がある(書き込みの途中)")
    if need_space and p["old"].exists() and free(p["old"].parent).free < p["old"].stat().st_size * 0.35 + FREE_MIN:
        bad.append("C: の空きが v2 の見込み + 12 GB より少ない")
    return bad


class Guard:
    """作業の間 jvlink.lock を持ち、STOP を置く(置いた物だけ後で外す)。"""

    def __init__(self, active: bool = True):
        self.active, self.placed, self.fd = active, [], None

    def __enter__(self):
        if not self.active:
            return self
        self.fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(self.fd, f"phase198_migrate {os.getpid()} {datetime.now().isoformat()}".encode())
        for s in STOPS:
            if not s.exists():
                s.parent.mkdir(parents=True, exist_ok=True)
                s.write_text("phase198_migrate", encoding="utf-8")
                self.placed.append(s)
        return self

    def __exit__(self, *exc):
        for s in self.placed:
            s.unlink(missing_ok=True)
        if self.fd is not None:
            os.close(self.fd)
            LOCK.unlink(missing_ok=True)


def build(kind: str, base: Path | None = None, chunk: int = CHUNK, free=shutil.disk_usage) -> dict:
    """元を PK の順に読み、v2 の作業用のファイルに写す。空きが 12 GB を切ったら作業用を消して止まる。"""
    k, p = V.KINDS[kind], paths(kind, base)
    if p["v2"].exists():
        raise SystemExit(f"{p['v2'].name} が既にある(作り直すなら消してから)")
    p["tmp"].unlink(missing_ok=True)
    before = stat(p["old"])
    t0 = time.time()
    V.create(p["tmp"], kind, with_triggers=False).close()
    conn = sqlite3.connect(f"file:{p['tmp'].as_posix()}", uri=True, isolation_level=None)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute(f"ATTACH DATABASE 'file:{p['old'].as_posix()}?mode=ro' AS o")
    try:
        conn.execute("BEGIN")
        for t in k["extra_tables"]:
            conn.execute(f"INSERT INTO main.{t} SELECT * FROM o.{t} ORDER BY rowid")
        conn.execute("COMMIT")
        races = [r for (r,) in conn.execute(f"SELECT DISTINCT race_id FROM o.{k['view']} ORDER BY race_id")]
        key, cols = k["key"], k["cols"]
        sel = (f"SELECT {', '.join(key)}, fetched_at, src_file, src_sha256, {', '.join(cols)} FROM o.{k['view']} "
               f"WHERE race_id=? ORDER BY {', '.join(key[1:])}")
        ins = (f"INSERT INTO {k['body']} ({', '.join(key)}, src_id, {', '.join(cols)}) "
               f"VALUES ({', '.join('?' * (len(key) + 1 + len(cols)))})")
        cache: dict[tuple, int] = {}
        rows_n = 0
        for i in range(0, len(races), chunk):
            conn.execute("BEGIN")
            for rid in races[i:i + chunk]:
                batch = []
                for r in conn.execute(sel, (rid,)):
                    s = r[len(key):len(key) + 3]
                    if s not in cache:
                        cache[s] = V.src_id(conn, *s)
                    batch.append((*r[:len(key)], cache[s], *r[len(key) + 3:]))
                conn.executemany(ins, batch)
                rows_n += len(batch)
            conn.execute("COMMIT")
            if free(p["tmp"].parent).free < FREE_MIN:
                raise RuntimeError("C: の空きが 12 GB を切った")
        conn.executescript(V.triggers(kind))
        conn.execute(f"PRAGMA user_version={V.USER_VERSION}")
        conn.execute("DETACH DATABASE o")
        conn.close()
    except BaseException:
        conn.close()
        p["tmp"].unlink(missing_ok=True)
        raise
    if stat(p["old"]) != before:
        p["tmp"].unlink(missing_ok=True)
        raise SystemExit("写している間に元が変わった(取得が動いた?)。作業用を消した")
    p["tmp"].replace(p["v2"])
    return {"kind": kind, "old": before, "races": len(races), "rows": rows_n, "src": len(cache), "sec": round(time.time() - t0, 1),
            "v2_size": p["v2"].stat().st_size}


def _sha(rows) -> str:
    h = hashlib.sha256()
    for r in rows:
        h.update(repr(r).encode())
    return h.hexdigest()


def race_sha(conn: sqlite3.Connection, kind: str, rid: str) -> str:
    """そのレースの全行・全列(値と typeof)、PK の順。"""
    k = V.KINDS[kind]
    cols = k["view_order"]
    sel = ", ".join(f"{c}, typeof({c})" for c in cols)
    return _sha(conn.execute(f"SELECT {sel} FROM {k['view']} WHERE race_id=? ORDER BY {', '.join(k['key'][1:])}", (rid,)))


def plans(conn: sqlite3.Connection, kind: str) -> dict:
    view = V.KINDS[kind]["view"]
    qs = {"as_of_max": f"SELECT max(announced_at) FROM {view} WHERE race_id='x' AND data_kind='1' AND announced_at<='y'",
          "as_of_rows": f"SELECT * FROM {view} WHERE race_id='x' AND data_kind='1' AND announced_at='y'",
          "max_any": f"SELECT max(announced_at) FROM {view} WHERE race_id='x'",
          "fetch_log_ok": "SELECT DISTINCT race_id FROM fetch_log WHERE ok=1"}
    return {n: [r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + q)] for n, q in qs.items()}


def verify(kind: str, base: Path | None = None, sample: int = 1000, seed: int = 198) -> dict:
    k, p = V.KINDS[kind], paths(kind, base)
    old, new = ro(p["old"]), ro(p["v2"])
    view = k["view"]
    res: dict = {"kind": kind, "old": stat(p["old"]), "checks": {}}
    races = [r for (r,) in old.execute(f"SELECT DISTINCT race_id FROM {view} ORDER BY race_id")]
    new_races = [r for (r,) in new.execute(f"SELECT DISTINCT race_id FROM {view} ORDER BY race_id")]
    res["checks"]["races_equal"] = races == new_races
    q_year = f"SELECT substr(race_id,1,4), count(*) FROM {view} GROUP BY 1 ORDER BY 1"
    y_old, y_new = old.execute(q_year).fetchall(), new.execute(q_year).fetchall()
    res["rows_by_year"] = dict(y_old)
    res["checks"]["rows_by_year_equal"] = y_old == y_new
    for t in k["extra_tables"]:
        res["checks"][f"{t}_equal"] = (_sha(old.execute(f"SELECT * FROM {t} ORDER BY rowid"))
                                       == _sha(new.execute(f"SELECT * FROM {t} ORDER BY rowid")))
    as_of = AS_OF[kind]
    rng = random.Random(seed)
    full = set(rng.sample(races, min(sample, len(races))))
    shas, bad_rows, bad_asof, n_calls = {}, [], [], 0
    aggs = ("SELECT max(announced_at), min(announced_at), count(DISTINCT announced_at), count(*) FROM {v} WHERE race_id=?",
            "SELECT data_kind, max(announced_at) FROM {v} WHERE race_id=? GROUP BY data_kind ORDER BY data_kind")
    bad_agg = []
    for rid in races:
        a, b = race_sha(old, kind, rid), race_sha(new, kind, rid)
        shas[rid] = a
        if a != b:
            bad_rows.append(rid)
        for q in aggs:
            if old.execute(q.format(v=view), (rid,)).fetchall() != new.execute(q.format(v=view), (rid,)).fetchall():
                bad_agg.append(rid)
                break
        ats = [r for (r,) in old.execute(f"SELECT DISTINCT announced_at FROM {view} WHERE race_id=? AND data_kind='1' "
                                         "ORDER BY announced_at", (rid,))]
        pts = ats if rid in full else ([ats[0], ats[len(ats) // 2], ats[-1]] if ats else [])
        for t in ["0000", *pts, "9999"]:
            n_calls += 1
            if repr(as_of(old, rid, t)) != repr(as_of(new, rid, t)):
                bad_asof.append([rid, t])
                break
    res["checks"]["race_sha_equal"] = not bad_rows
    res["checks"]["aggregates_equal"] = not bad_agg
    res["checks"]["as_of_equal"] = not bad_asof
    res["as_of_calls"] = n_calls
    res["mismatch"] = {"rows": bad_rows[:50], "agg": bad_agg[:50], "as_of": bad_asof[:50]}
    res["checks"]["integrity_ok"] = new.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    res["checks"]["user_version"] = new.execute("PRAGMA user_version").fetchone()[0] == V.USER_VERSION
    res["plans"] = {"old": plans(old, kind), "new": plans(new, kind)}
    res["checks"]["no_full_scan"] = not any(("SCAN" in s and "USING" not in s and "fetch_log" not in s) or "TEMP B-TREE" in s
                                            for q, ss in res["plans"]["new"].items() if q != "fetch_log_ok" for s in ss)
    tim = {}
    for name, c in (("old", old), ("new", new)):
        t0 = time.perf_counter()
        for rid in sorted(full)[:200]:
            as_of(c, rid, "9999")
        tim[name] = round(time.perf_counter() - t0, 3)
    res["as_of_200_sec"] = tim
    res["checks"]["not_slower"] = tim["new"] <= tim["old"] * 1.5 + 1.0
    res["pass"] = all(res["checks"].values())
    res["race_sha"] = shas
    old.close()
    new.close()
    return res


def ledger_has_start() -> bool:
    return LEDGER.exists() and LEDGER_MARK in LEDGER.read_text(encoding="utf-8")


def writers_ready() -> bool:
    return all("open_writer" in w.read_text(encoding="utf-8") for w in WRITERS)


def swap(kind: str, verify_json: Path, base: Path | None = None, need_ledger: bool = True, need_writers: bool = True) -> dict:
    p = paths(kind, base)
    v = json.loads(verify_json.read_text(encoding="utf-8"))
    bad = []
    if not v.get("pass") or v.get("kind") != kind:
        bad.append("照合が通っていない")
    if v.get("old") != stat(p["old"]):
        bad.append("照合の後に元が変わった(作り直しから)")
    if need_ledger and not ledger_has_start():
        bad.append(f"台帳に「{LEDGER_MARK}」の行が無い")
    if need_writers and not writers_ready():
        bad.append("fetch.py・fetch_o2.py が open_writer を通していない")
    if p["v1"].exists():
        bad.append(f"{p['v1'].name} が既にある")
    if bad:
        raise SystemExit("入れ替えない: " + "、".join(bad))
    os.replace(p["old"], p["v1"])  # 開かれていれば Windows は失敗する(= 止まる)
    try:
        os.replace(p["v2"], p["old"])
    except OSError:
        os.replace(p["v1"], p["old"])
        raise
    return {"kind": kind, "swapped_at": datetime.now().isoformat(timespec="seconds"), "v1": p["v1"].name}


def rollback(kind: str, base: Path | None = None) -> dict:
    p = paths(kind, base)
    if not p["v1"].exists():
        raise SystemExit(f"{p['v1'].name} が無い")
    back = p["old"].with_suffix(".v2.rolledback.db")
    os.replace(p["old"], back)  # 開かれていれば失敗する(何も変わらない)
    try:
        os.replace(p["v1"], p["old"])
    except OSError:
        os.replace(back, p["old"])
        raise
    return {"kind": kind, "rolled_back_at": datetime.now().isoformat(timespec="seconds"), "v2_kept_as": back.name}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=("check", "build", "verify", "swap", "rollback"))
    ap.add_argument("--kind", choices=tuple(V.KINDS), required=True)
    ap.add_argument("--verify-json", type=Path, help="swap: 通った照合の JSON")
    a = ap.parse_args(argv)
    LOG.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    bad = preconditions(a.kind, need_space=a.cmd in ("check", "build"))
    if a.cmd == "check":
        print(json.dumps({"ok": not bad, "reasons": bad, "ledger_start": ledger_has_start(), "writers_ready": writers_ready()},
                         ensure_ascii=False))
        return 0
    if bad and a.cmd != "rollback":
        raise SystemExit("始めない: " + "、".join(bad))
    with Guard():
        if a.cmd == "build":
            out = build(a.kind)
        elif a.cmd == "verify":
            out = verify(a.kind)
            shas = out.pop("race_sha")
            (LOG / f"{a.kind}_race_sha_{stamp}.json").write_text(json.dumps(shas, separators=(",", ":")), encoding="utf-8")
        elif a.cmd == "swap":
            if not a.verify_json:
                raise SystemExit("--verify-json が要る")
            out = swap(a.kind, a.verify_json)
        else:
            out = rollback(a.kind)
    path = LOG / f"{a.cmd}_{a.kind}_{stamp}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k not in ("plans",)}, ensure_ascii=False)[:3000])
    print(f"記録: {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
