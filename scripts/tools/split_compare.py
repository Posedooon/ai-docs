"""phase251 確かめ 3: 写しの場所で、分ける前(A)と分けた版(B)の build を作り比べる(reports/phase251_build_site_split_design.md)。

- 写しの場所は logs/phase251_sandbox/(logs は git の対象外)。最初に 1 回だけ本体から S(写しの元)を作り、A・B・A2 は S から写す
  (A と B は同じ時点の版)。写す物: scripts・src・config・tests・reports と直下の小さなファイル(pyproject.toml など。*.db は除く)。
  data と logs は 50MB 以下のファイルだけ。data/raw・data/paddock は build の経路が読まない(grep で確かめ済み)ので写さない。
  ただし data/raw/jravan/daily の取得の状態 3 つ(RAW_KEEP、調教の種類の札が読む)は写す(11/09 に抜けに気づいた)。
  data/ipat・data/notify(保存済みの認証・投票の印)も写さない(build の経路は読まない)。
  本体直下の *.db は A・B・A2 にハードリンク(build の経路はどれも mode=ro で開く。子のプロセスの audit hook でも確かめる)。
- B の scripts は split_build_site.py で分けた版(--variant try なら B2 に --allow-try の版も)。
- A と B の build(now=固定、PYTHONHASHSEED=0)を子のプロセスで同時に(2 つまで)、続けて A2(A と同じ物をもう 1 回)。
  子のプロセスは audit hook で、写しの外への書き込み・DB のリンクへの書き込み・mode=ro でない DB の接続を止めて記録する。
- 比べる: viz の全ファイルの sha256、data・logs・直下で増えた・変わった・消えたファイル。A と A2 で違う物は「時刻に頼る」として除き、
  残りで B が A と全部同じか。違えばファイル名と最初の違いの前後を出す。
- B のコードで全体のテスト(S を写した T に分けた版を書き、DB のリンクは置かない)。落ちたテストは元のコードの写しでも走らせて比べる。
- 結果は logs/phase251_compare.json。写しの場所は終わったら消す(--keep で残す)。
- --fresh-today: S の前向きの記録(REC_DIRS)から今日のレースの行を除く(写しの中だけ)。書き手は前の行と同じ中身なら書かないので、
  除かないと昼でも記録の比べが 0 件になる。除けば A・B とも発走前のレースの行を書き直し、書いた時刻を除いて突き合わせられる。
- --script: 比べの後に A と B を常駐と同じ「スクリプトとして」の形(runpy で build_site.py を __main__ に)で同時に 1 回ずつ動かし、
  終了 0・swapped true・ページ数と、viz/site の中身(A と A2 で時刻に頼るとした物を除く)が A と同じかを見る。

- --config-set config/X.json:key=値: S の config の文字列の値を書き換える(写しの中だけ。くり返し可)。始める日が先の札
  (train_kind の start、hour_move_display の missing_from)を前にずらし、終わったレースで札を付ける道を A・B とも通す。

使い方: uv run python scripts/tools/split_compare.py [--variant try] [--keep] [--no-tests] [--fresh-today] [--script]
        [--config-set config/train_kind.json:start=2026-11-01]
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SANDBOX = ROOT / "logs" / "phase251_sandbox"
RESULT = ROOT / "logs" / "phase251_compare.json"
MARK = ".phase251_sandbox"  # 道具が作った写しの場所の印(これが無いフォルダは消さない)
TOOL = ROOT / "scripts" / "tools" / "split_build_site.py"
CODE_DIRS = ("scripts", "src", "config", "tests", "reports")
SMALL_DIRS = ("data", "logs")
# 写さない: raw・paddock は build の経路が読まない大きい物、ipat・notify は保存済みの認証と投票の印(build の経路は読まない)
SKIP = (ROOT / "data" / "raw", ROOT / "data" / "paddock", ROOT / "data" / "ipat", ROOT / "data" / "notify", SANDBOX)
# data/raw の中で build の経路が読む小さな物(site_train_kind の取得の状態、phase252 から)。これだけは写す
RAW_KEEP = ("data/raw/jravan/daily/status.json", "data/raw/jravan/daily/state.json", "data/raw/jravan/daily/fetch_log.jsonl")
LIMIT = 50 * 1024 * 1024
JST = timezone(timedelta(hours=9))
NOISE = ("__pycache__", ".pytest_cache")
# build の経路が書く前向きの記録(data の下。どれも <年-月>.jsonl に 1 行ずつ、前の行と同じ中身なら書かない)
SPLIT_MODULES = ("site_base", "site_html", "site_shape", "site_race", "site_results", "site_day", "site_trends")  # phase251 で分けた先
REC_DIRS = ("signals", "place_trial", "nar_value", "unwon_fade", "handicap_up", "slope_fast", "train_kind", "shadow_special")

RUNNER = r'''
import json, os, sys, time, traceback
from datetime import datetime
from pathlib import Path
root, name, now, rep, real = Path(sys.argv[1]).resolve(), sys.argv[2], datetime.fromisoformat(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]).resolve()
mode = sys.argv[6] if len(sys.argv) > 6 else "build"
low = lambda p: os.path.abspath(os.fsdecode(p)).lower()
ROOTL, REALL, VENVL = low(root), low(real), low(real / ".venv")
TEMPL = low(os.environ.get("TEMP") or os.environ.get("TMP") or root)
DBS = {low(root / f) for f in os.listdir(root) if f.endswith(".db")}
REPL = low(rep)  # この報告だけは写しの外(写しの場所の直下)に書く
blocked, real_reads, outside_db = [], set(), set()
def under(p, base):
    return p == base or p.startswith(base + os.sep)
def inside(p):
    q = low(p)
    return under(q, ROOTL) or under(q, TEMPL) or q == REPL
def stop(what, p):
    blocked.append([what, os.fsdecode(p)])
    raise PermissionError(f"phase251 の写し: {what} を止めた {p}")
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
TOUCH = {"os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "shutil.rmtree": (0,), "os.truncate": (0,), "os.chmod": (0,),
         "os.utime": (0,), "os.rename": (0, 1), "os.replace": (0, 1), "shutil.move": (0, 1), "os.link": (1,), "os.symlink": (1,),
         "shutil.copyfile": (1,), "shutil.copymode": (1,), "shutil.copystat": (1,)}
def hook(ev, args):
    if ev == "open":
        path, mode, flags = args
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        w = any(c in mode for c in "wax+") if isinstance(mode, str) else bool(isinstance(flags, int) and flags & WRITE_FLAGS)
        q = low(path)
        if w and (not inside(path) or q in DBS):
            stop("書き込み", path)
        if not w and under(q, REALL) and not under(q, ROOTL) and not under(q, VENVL):
            real_reads.add(os.fsdecode(path))
    elif ev in TOUCH:
        for i in TOUCH[ev]:  # 変わる側の引数だけ(コピー元・リンク元は読むだけ)
            p = args[i] if i < len(args) else None
            if isinstance(p, (str, bytes, os.PathLike)) and (not inside(p) or low(p) in DBS):
                stop(ev, p)
    elif ev == "sqlite3.connect":
        db = args[0]
        s = os.fsdecode(db) if isinstance(db, (str, bytes, os.PathLike)) else str(db)
        if s in ("", ":memory:") or "mode=memory" in s:
            return
        path, _, query = (s[5:] if s.startswith("file:") else s).partition("?")
        ro = s.startswith("file:") and ("mode=ro" in query or "immutable=1" in query)
        if not ro and (low(path) in DBS or not inside(path)):
            stop("DB を書き込みで開く", s)
        if not inside(path):
            outside_db.add(path)
sys.addaudithook(hook)
os.chdir(root)
sys.path.insert(0, str(root / "scripts"))
res = {"name": name}
t0 = time.time()
try:
    if mode == "script":  # 常駐と同じ形: build_site.py を __main__ として(時刻は本当の今)
        import contextlib, io, runpy
        script = root / "scripts" / "build_site.py"
        sys.argv = [str(script)]
        buf, code = io.StringIO(), None
        try:
            with contextlib.redirect_stdout(buf):
                runpy.run_path(str(script), run_name="__main__")
        except SystemExit as e:
            code = e.code
        text = buf.getvalue()
        res["script_exit"], res["stdout_tail"] = code, text[-1500:]
        line = next((ln for ln in reversed(text.splitlines()) if ln.startswith("{")), None)
        st = json.loads(line.rsplit(" → ", 1)[0]) if line else {}
        res["stats"] = {k: v for k, v in st.items() if k not in ("nar", "banei")}
        res["nar_error"], res["banei_error"] = (st.get("nar") or {}).get("error"), (st.get("banei") or {}).get("error")
        res["ok"] = code == 0 and st.get("swapped") is True
    else:
        import build_site
        viz = root / "viz"
        out = viz / "site_new_cmp"  # どの写しでも同じ名前(比べるときに道が揃う)
        st = build_site.build(root / "keiba.db", out, viz, nar_db=root / "keiba_nar.db", status_html=build_site.status_section(), now=now,
                              banei_db=build_site.site_banei.ODDS_DB if build_site.site_banei is not None else None)
        res["stats"] = {k: v for k, v in st.items() if k not in ("nar", "banei")}
        res["nar_error"], res["banei_error"] = (st.get("nar") or {}).get("error"), (st.get("banei") or {}).get("error")
        res["ok"] = True
except BaseException as exc:
    res["ok"] = False
    res["error"] = traceback.format_exc()[-3000:]
res["seconds"] = round(time.time() - t0, 1)
mods = {m: getattr(mod, "__file__", None) for m, mod in list(sys.modules.items())}
res["leaked_modules"] = sorted(m for m, f in mods.items() if f and under(low(f), REALL) and not under(low(f), ROOTL) and not under(low(f), VENVL))
res["keiba_ai"] = mods.get("keiba_ai")
res["build_site"] = mods.get("build_site")
res["site_modules"] = sorted(m for m in mods if m.startswith("site_"))
res["blocked"] = blocked
res["real_reads"] = sorted(real_reads)[:20]
res["n_real_reads"] = len(real_reads)
res["outside_db"] = sorted(outside_db)
rep.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
'''


def free_ram_gb() -> float:
    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2 ** 30


def log(msg: str) -> None:
    print(f"[{datetime.now(JST):%H:%M:%S}] {msg}", flush=True)


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def path_forms(x: Path) -> list[bytes]:
    """写しの場所の道の書き方(\\・/・JSON の \\\\)。比べる前に <写し> に置き換える(A・B・A2 のフォルダ名の違いを数えない)。"""
    s = str(x.resolve())
    return sorted({f.encode("utf-8") for f in (s, s.replace("\\", "/"), s.replace("\\", "\\\\"))}, key=len, reverse=True)


def norm_bytes(p: Path, forms: list[bytes]) -> bytes:
    b = p.read_bytes()
    for f in forms:
        b = b.replace(f, b"<SANDBOX>")
    return b


def nsha(p: Path, forms: list[bytes] | None) -> str:
    if not forms or p.stat().st_size > LIMIT:
        return sha(p)
    return hashlib.sha256(norm_bytes(p, forms)).hexdigest()


def copy_small(src: Path, dst: Path, limit: int | None, big: list, errors: list) -> int:
    """src の下を dst に写す(limit より大きいファイルと SKIP・__pycache__ は写さない)。写した数を返す。"""
    skip = {p.resolve() for p in SKIP}
    n = 0
    for dirpath, dirnames, filenames in os.walk(src):
        d = Path(dirpath)
        dirnames[:] = [x for x in dirnames if x not in NOISE and (d / x).resolve() not in skip]
        target = dst / d.relative_to(src)
        target.mkdir(parents=True, exist_ok=True)
        for f in filenames:
            p = d / f
            try:
                size = p.stat().st_size
                if limit is not None and size > limit:
                    big.append([p.relative_to(ROOT).as_posix(), round(size / 2 ** 20, 1)])
                    continue
                shutil.copy2(p, target / f)
                n += 1
            except OSError as exc:
                errors.append(f"{p.relative_to(ROOT).as_posix()}: {exc}")
    return n


def make_snapshot(s: Path) -> dict:
    s.mkdir(parents=True)
    big, errors, counts = [], [], {}
    for d in CODE_DIRS:
        counts[d] = copy_small(ROOT / d, s / d, None, big, errors)
    for d in SMALL_DIRS:
        counts[d] = copy_small(ROOT / d, s / d, LIMIT, big, errors)
    for f in ROOT.iterdir():  # 直下の小さなファイル(pyproject.toml・.gitignore・STATUS.md など。テストが読む)
        if f.is_file() and ".db" not in f.name and f.stat().st_size <= LIMIT:
            shutil.copy2(f, s / f.name)
    for rel in RAW_KEEP:
        if (ROOT / rel).is_file():
            (s / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, s / rel)
            counts["raw_keep"] = counts.get("raw_keep", 0) + 1
    skipped = {}
    for p in SKIP[:-1]:
        fs = [q for q in p.rglob("*") if q.is_file()]
        skipped[p.relative_to(ROOT).as_posix()] = [len(fs), round(sum(q.stat().st_size for q in fs) / 2 ** 20)]
    return {"counts": counts, "big": big, "copy_errors": errors[:20], "n_copy_errors": len(errors), "skipped_dirs": skipped}


def drop_today(s: Path, today: str) -> dict[str, int]:
    """S の前向きの記録から今日のレース(date が今日)の行を除く。写しの中だけ。{ファイル: 除いた行数} を返す。"""
    out = {}
    for d in REC_DIRS:
        p = s / "data" / d / f"{today[:7]}.jsonl"
        if not p.exists():
            continue
        keep, n = [], 0
        for ln in p.read_bytes().splitlines(keepends=True):
            try:
                x = json.loads(ln)
            except ValueError:
                keep.append(ln)
                continue
            if isinstance(x, dict) and x.get("date") == today:
                n += 1
            else:
                keep.append(ln)
        p.write_bytes(b"".join(keep))
        out[p.relative_to(s).as_posix()] = n
    return out


def config_set(s: Path, spec: str) -> str:
    """S の config の `"key": "値"` を 1 か所だけ書き換える(写しの中だけ)。0 か 2 か所以上なら止める。"""
    rel, _, kv = spec.partition(":")
    key, _, val = kv.partition("=")
    p = s / rel
    if not rel.startswith("config/") or not key or not val or not p.is_file():
        raise SystemExit(f"止めた: --config-set の形が違う・ファイルが無い: {spec}")
    raw = p.read_bytes()
    pat = re.compile(rb'("' + re.escape(key.encode("utf-8")) + rb'"\s*:\s*")([^"]*)(")')
    ms = pat.findall(raw)
    if len(ms) != 1:
        raise SystemExit(f"止めた: {rel} の {key} が {len(ms)} か所")
    old = ms[0][1].decode("utf-8")
    p.write_bytes(pat.sub(lambda m: m.group(1) + val.encode("utf-8") + m.group(3), raw))
    return f"{rel}:{key} {old} → {val}"


def link_dbs(x: Path) -> list[str]:
    names = []
    for f in sorted(ROOT.glob("*.db")):
        os.link(f, x / f.name)
        names.append(f.name)
    return names


def unlink_dbs(x: Path) -> list[str]:
    """写しの中の DB のリンクだけを消す(本体のファイルは残る)。消せなかった物を返す。"""
    left = []
    for f in sorted(x.glob("*.db")):
        for i in range(5):
            try:
                f.unlink()
                break
            except OSError:
                time.sleep(1 + i)
        else:
            left.append(str(f))
    return left


def manifest(base: Path, dirs: tuple[str, ...], normalize: bool = False) -> dict[str, str]:
    forms = path_forms(base) if normalize else None
    out = {}
    for d in dirs:
        top = base / d
        if not top.exists():
            continue
        for p in top.rglob("*"):
            if p.is_file() and not any(n in p.parts for n in NOISE):
                out[p.relative_to(base).as_posix()] = nsha(p, forms)
    return out


def root_files(base: Path) -> dict[str, str]:
    return {f.name: (sha(f) if f.stat().st_size < LIMIT else f"size:{f.stat().st_size}")
            for f in base.iterdir() if f.is_file() and not f.name.endswith(".db")}


def changes(before: dict[str, str], after: dict[str, str]) -> dict[str, str | None]:
    """{パス: 後の sha(消えたら None)}。変わらない物は入れない。"""
    out: dict[str, str | None] = {p: h for p, h in after.items() if before.get(p) != h}
    out.update({p: None for p in before if p not in after})
    return out


def restore_rev(xs: dict, rev: str) -> dict[str, str]:
    """A・A2 の scripts・config のうち、rev と今の作業(コミット前・git の対象外の新しいファイルを含む)で違う物を rev の中身にする。
    rev に無いファイルは消す。{パス: restored / removed}。"""
    run = lambda *c: subprocess.run(list(c), cwd=str(ROOT), capture_output=True, check=True, text=True, encoding="utf-8").stdout.split()  # noqa: E731
    names = set(run("git", "diff", "--name-only", rev, "--", "scripts", "config"))
    names |= set(run("git", "ls-files", "--others", "--exclude-standard", "--", "scripts", "config"))
    out: dict[str, str] = {}
    for p in sorted(names):
        old = subprocess.run(["git", "show", f"{rev}:{p}"], cwd=str(ROOT), capture_output=True)
        for n in ("A", "A2"):
            dst = xs[n] / p
            if old.returncode == 0:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(old.stdout)
            else:
                dst.unlink(missing_ok=True)
        out[p] = "restored" if old.returncode == 0 else "removed"
    return out


TIME_KEYS = ("built_at",)  # 前向きの記録の書いた時刻(site_unwon・site_signals など 7 つとも。中身の hash には入らない)


def records_wo_time(p: Path, forms: list[bytes]) -> list[str] | None:
    """.jsonl の各行から書いた時刻の欄を除いた物(無ければ None)。"""
    if not p.exists():
        return None
    out = []
    for ln in norm_bytes(p, forms).decode("utf-8", "replace").splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            out.append(ln)
            continue
        if isinstance(d, dict):
            for k in TIME_KEYS:
                d.pop(k, None)
        out.append(json.dumps(d, ensure_ascii=False, sort_keys=True))
    return out


def first_diff(a: Path, b: Path, fa: list[bytes], fb: list[bytes], width: int = 90) -> str:
    if not a.exists() or not b.exists():
        return f"片方だけにある(A {'あり' if a.exists() else 'なし'}・B {'あり' if b.exists() else 'なし'})"
    x, y = norm_bytes(a, fa), norm_bytes(b, fb)
    i = next((k for k in range(min(len(x), len(y))) if x[k] != y[k]), min(len(x), len(y)))
    ctx = lambda z: z[max(0, i - width):i + width].decode("utf-8", "replace").replace("\r", "").replace("\n", "⏎")
    return f"{i} バイト目から違う(A {len(x)}・B {len(y)} バイト)\n      A: …{ctx(x)}…\n      B: …{ctx(y)}…"


def split(src: Path, out: Path, tests: Path, allow_try: bool) -> tuple[int, str]:
    cmd = [sys.executable, str(TOOL), "--src", str(src), "--out", str(out), "--tests", str(tests)] + (["--allow-try"] if allow_try else [])
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r.returncode, (r.stdout + r.stderr).strip()


def child_env(x: Path) -> dict:
    return {**os.environ, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": str(x / "src")}


def run_builds(pairs: list[list[tuple[str, Path]]], now: str, mode: str = "build") -> dict[str, dict]:
    runner = SANDBOX / "_runner.py"
    runner.write_text(RUNNER, encoding="utf-8")
    res = {}
    for group in pairs:
        if len(group) > 1 and free_ram_gb() < 3.0:
            log(f"空きメモリ {free_ram_gb():.1f} GB なので 1 つずつ動かす")
            group_runs = [[g] for g in group]
        else:
            group_runs = [group]
        for g in group_runs:
            log("build: " + "・".join(n for n, _ in g) + " を始める")
            procs = []
            for name, x in g:
                rep = SANDBOX / f"_build_{name}.json"  # 写しの外(写しの中の変化に数えない)
                procs.append((name, x, rep, subprocess.Popen([sys.executable, str(runner), str(x), name, now, str(rep), str(ROOT), mode],
                                                             cwd=str(x), env=child_env(x), stdout=subprocess.PIPE,
                                                             stderr=subprocess.STDOUT)))
            for name, x, rep, p in procs:
                out, _ = p.communicate(timeout=1800)
                try:
                    res[name] = json.loads(rep.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    res[name] = {"ok": False, "error": out.decode("utf-8", "replace")[-3000:]}
                res[name]["exit"] = p.returncode
                res[name]["output_tail"] = out.decode("utf-8", "replace")[-800:]
                log(f"build {name}: {'ok' if res[name].get('ok') else '失敗'} {res[name].get('seconds')} 秒")
    return res


def run_tests(x: Path, args: list[str], label: str) -> dict:
    log(f"テスト({label}): {' '.join(args) or '全体'}")
    t0 = time.time()
    env = {**os.environ, "PYTHONPATH": str(x / "src"), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=str(x), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
    lines = (r.stdout + r.stderr).splitlines()
    summary = next((ln for ln in reversed(lines) if re.search(r"\d+ (passed|failed|error)", ln)), lines[-1] if lines else "")
    failed = sorted({m.group(1) for ln in lines for m in [re.match(r"(?:FAILED|ERROR) (\S+)", ln)] if m})
    log(f"テスト({label}): {summary}")
    return {"exit": r.returncode, "summary": summary.strip("= "), "failed": failed, "seconds": round(time.time() - t0),
            "tail": lines[-40:]}


def compare(xs: dict[str, Path], s: Path, base_data: dict, base_root: dict, variants: list[str]) -> dict:
    """写しの場所の道は <SANDBOX> に置き換えてから比べる(data・logs は S の道で置き換えた写しの元と比べる)。"""
    viz = {n: manifest(x, ("viz",), normalize=True) for n, x in xs.items()}
    dl = {n: changes(base_data, manifest(x, SMALL_DIRS, normalize=True)) for n, x in xs.items()}
    rootc = {n: changes(base_root, root_files(x)) for n, x in xs.items()}
    out = {"viz_files": {n: len(v) for n, v in viz.items()}, "data_logs_changed": {n: len(v) for n, v in dl.items()},
           "root_changed": {n: sorted(v) for n, v in rootc.items()}}
    a, a2 = viz["A"], viz["A2"]
    time_viz = sorted(p for p in set(a) | set(a2) if a.get(p) != a2.get(p))
    time_dl = sorted(p for p in set(dl["A"]) | set(dl["A2"]) if dl["A"].get(p) != dl["A2"].get(p))
    out["time_dependent"] = {"viz": time_viz, "data_logs": time_dl}
    out["data_logs_written_by_A"] = sorted(dl["A"])[:60]
    out["record_lines_added_by_A"] = {p: len(records_wo_time(xs["A"] / p, path_forms(xs["A"])) or [])
                                      - len(records_wo_time(s / p, path_forms(s)) or []) for p in sorted(dl["A"]) if p.endswith(".jsonl")}
    for b in variants:
        vb, db = viz[b], dl[b]
        dv = sorted(p for p in (set(a) | set(vb)) - set(time_viz) if a.get(p) != vb.get(p))
        dd = sorted(p for p in (set(dl["A"]) | set(db)) - set(time_dl) if dl["A"].get(p) != db.get(p))
        dr = sorted(set(rootc["A"]) ^ set(rootc[b]))
        same = len([p for p in set(a) | set(vb) if p not in time_viz and a.get(p) == vb.get(p)])
        # 時刻に頼るとした記録(.jsonl)も、書いた時刻の欄を除いた行で A と突き合わせる(設計: 記録のバイト列が同じ)
        rec_same, rec_diff = [], []
        for p in sorted(set(dl["A"]) | set(db)):
            if p.endswith(".jsonl") and (p in time_dl or p in dd):
                ra, rb = records_wo_time(xs["A"] / p, path_forms(xs["A"])), records_wo_time(xs[b] / p, path_forms(xs[b]))
                (rec_same if ra == rb else rec_diff).append(p)
        out[b] = {"viz_same": same, "viz_diff": dv, "data_logs_diff": dd, "root_diff": dr,
                  "records_same_wo_time": rec_same, "records_diff_wo_time": rec_diff,
                  "diff_detail": {p: first_diff(xs["A"] / p, xs[b] / p, path_forms(xs["A"]), path_forms(xs[b])) for p in (dv + dd)[:8]}}
    out["time_detail"] = {p: first_diff(xs["A"] / p, xs["A2"] / p, path_forms(xs["A"]), path_forms(xs["A2"]))
                          for p in (time_viz + time_dl)[:6]}
    return out


def rm_sandbox() -> list[str]:
    left = []
    if not SANDBOX.exists():
        return left
    for x in SANDBOX.iterdir():
        if x.is_dir():
            left += unlink_dbs(x)
    shutil.rmtree(SANDBOX, ignore_errors=True)
    if SANDBOX.exists():
        left.append(f"{SANDBOX} が一部残った")
    return left


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--variant", action="append", choices=["try"], default=[], help="try: --allow-try の案も B2 で比べる")
    ap.add_argument("--now", help="build の時刻(既定は今の分。全部同じ時刻で作る)")
    ap.add_argument("--keep", action="store_true", help="写しの場所を消さない")
    ap.add_argument("--no-tests", action="store_true")
    ap.add_argument("--fresh-today", action="store_true", help="S の記録から今日のレースの行を除き、A・B に書き直させる")
    ap.add_argument("--script", action="store_true", help="比べの後に A・B をスクリプトとしての形で 1 回ずつ")
    ap.add_argument("--config-set", action="append", default=[], help="config/X.json:key=値(写しの中だけ書き換える)")
    ap.add_argument("--before", help="入れ替えの後に使う: A・A2 をこの版の build_site.py に戻し、B は今の版(分けない)")
    ap.add_argument("--before-rev", help="phase266: A・A2 の scripts・config のうち、この版と今の作業で違うファイルだけこの版に戻す"
                                         "(この版に無いファイルは消す)。B は今の版のまま・分けない・テストは回さない")
    a = ap.parse_args(argv)
    if a.before_rev:
        a.no_tests = True  # 写しのテストは分ける前提の作りなので回さない(テストは本体で別に回す)
    now = a.now or datetime.now(JST).replace(second=0, microsecond=0).isoformat()
    result: dict = {"now": now, "started": datetime.now(JST).isoformat(timespec="seconds")}
    if SANDBOX.exists():
        if not (SANDBOX / MARK).exists():
            print(f"止めた: {SANDBOX} が既にあり、道具の印が無い")
            return 2
        left = rm_sandbox()
        if left:
            print(f"止めた: 前の写しの場所を消せない: {left}")
            return 2
    SANDBOX.mkdir(parents=True)
    (SANDBOX / MARK).write_text("phase251 split_compare\n", encoding="utf-8")
    ok = False
    try:
        s = SANDBOX / "S"
        log("S(写しの元)を作る")
        result["snapshot"] = make_snapshot(s)
        result["snapshot"]["build_site_sha256"] = sha(s / "scripts" / "build_site.py")
        if a.config_set:
            result["snapshot"]["config_set"] = [config_set(s, x) for x in a.config_set]
            log(f"S の config を書き換えた: {result['snapshot']['config_set']}")
        if a.fresh_today:
            result["snapshot"]["dropped_today"] = drop_today(s, now[:10])
            log(f"S の記録から今日のレースの行を除いた: {result['snapshot']['dropped_today']}")
        base_data, base_root = manifest(s, SMALL_DIRS, normalize=True), root_files(s)
        names = ["A", "B", "A2"] + (["B2"] if "try" in a.variant else [])
        xs = {}
        for n in names:
            xs[n] = SANDBOX / n
            shutil.copytree(s, xs[n])
            result.setdefault("db_links", link_dbs(xs[n]))
        log(f"写した: {', '.join(names)}(DB {len(result['db_links'])} 個はハードリンク)")
        variants = ["B"] + (["B2"] if "try" in a.variant else [])
        result["split"] = {}
        if a.before:  # 入れ替えの後: A・A2 を前の版の build_site.py(site_*.py の 7 つ無し)に戻し、B は今の版のまま
            old = subprocess.run(["git", "show", f"{a.before}:scripts/build_site.py"], cwd=str(ROOT), capture_output=True, check=True).stdout
            for n in ("A", "A2"):
                (xs[n] / "scripts" / "build_site.py").write_bytes(old)
                for m in SPLIT_MODULES:
                    (xs[n] / "scripts" / f"{m}.py").unlink(missing_ok=True)
            result["split"]["before"] = {"rev": a.before, "sha256": hashlib.sha256(old).hexdigest()}
            log(f"A・A2 を {a.before} の build_site.py に戻した(B は今の版)")
            variants = []
        if a.before_rev:  # phase266: 違うファイルだけ前の版に戻す(B は今の版)
            result["split"]["before_rev"] = {"rev": a.before_rev, "files": restore_rev(xs, a.before_rev)}
            log(f"A・A2 を {a.before_rev} に戻した: {result['split']['before_rev']['files']}")
            variants = []
        for b in variants:
            code, text = split(s / "scripts" / "build_site.py", xs[b] / "scripts", s / "tests", allow_try=(b == "B2"))
            result["split"][b] = {"exit": code, "log": text.splitlines()[-16:]}
            log(f"分けた {b}: 終了 {code}")
            if code != 0:
                print(text)
                raise SystemExit(1)
        pairs = [[("A", xs["A"]), ("B", xs["B"])], [("A2", xs["A2"])] + ([("B2", xs["B2"])] if "B2" in xs else [])]
        result["builds"] = run_builds(pairs, now)
        if not all(r.get("ok") for r in result["builds"].values()):
            log("build が失敗した")
        result["compare"] = compare(xs, s, base_data, base_root, variants or ["B"])
        if a.before:
            variants = ["B"]  # テストは分けた版(B)で
        if a.script:
            sc = run_builds([[("A_script", xs["A"]), ("B_script", xs["B"])]], now, mode="script")
            time_viz = {p.replace("viz/site_new_cmp/", "viz/site/", 1) for p in result["compare"]["time_dependent"]["viz"]}
            ma = manifest(xs["A"], ("viz/site",), normalize=True)
            mb = manifest(xs["B"], ("viz/site",), normalize=True)
            diff = sorted(p for p in (set(ma) | set(mb)) - time_viz if ma.get(p) != mb.get(p))
            result["script"] = {"builds": sc, "files": {"A": len(ma), "B": len(mb)}, "diff": diff[:60], "n_diff": len(diff),
                                "diff_detail": {p: first_diff(xs["A"] / p, xs["B"] / p, path_forms(xs["A"]), path_forms(xs["B"]))
                                                for p in diff[:6]}}
            log(f"スクリプトの形: A {len(ma)}・B {len(mb)} ファイル、時刻に頼る物を除いて違う {len(diff)} 個")
        if not a.no_tests:
            result["tests"] = {}
            for b in variants:
                t = SANDBOX / f"T_{b}"
                shutil.copytree(s, t)
                code, text = split(xs["A"] / "scripts" / "build_site.py", t / "scripts", s / "tests", allow_try=(b == "B2"))
                if code != 0:
                    result["tests"][b] = {"split_exit": code, "log": text.splitlines()[-10:]}
                    continue
                result["tests"][b] = run_tests(t, [], b)
                if result["tests"][b]["failed"]:
                    ta = SANDBOX / "T_A"
                    if not ta.exists():
                        shutil.copytree(s, ta)
                    result["tests"][b]["same_tests_on_A"] = run_tests(ta, result["tests"][b]["failed"], "元のコード")
        ok = True
    finally:
        result["finished"] = datetime.now(JST).isoformat(timespec="seconds")
        if not a.keep:
            result["left_after_cleanup"] = rm_sandbox()
        RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"結果: {RESULT}")
    report(result)
    return 0 if ok else 1


def report(r: dict) -> None:
    sn = r.get("snapshot", {})
    print(f"写した数: {sn.get('counts')}、写さなかった大きい物 {len(sn.get('big', []))} 個: {sn.get('big')}")
    print(f"写さなかったフォルダ: {sn.get('skipped_dirs')}、写せなかった {sn.get('n_copy_errors')} 個")
    for n, b in (r.get("builds") or {}).items():
        print(f"build {n}: ok={b.get('ok')} {b.get('seconds')} 秒 races={((b.get('stats') or {}).get('races'))} "
              f"pages={((b.get('stats') or {}).get('pages'))} 止めた={len(b.get('blocked') or [])} "
              f"本体から読んだ={b.get('n_real_reads')} 本体のモジュール={b.get('leaked_modules')} 外の DB={b.get('outside_db')}")
        if not b.get("ok"):
            print(b.get("error"))
    c = r.get("compare")
    if c:
        print(f"viz のファイル数: {c['viz_files']}、data・logs の変化: {c['data_logs_changed']}")
        print(f"時刻に頼る(A と A2 で違う): viz {len(c['time_dependent']['viz'])} 個・data/logs {len(c['time_dependent']['data_logs'])} 個")
        for b in ("B", "B2"):
            if b in c:
                x = c[b]
                print(f"{b}: viz 同じ {x['viz_same']} 個・違う {len(x['viz_diff'])} 個、data/logs 違う {len(x['data_logs_diff'])} 個、"
                      f"直下 違う {x['root_diff']}、記録(書いた時刻を除く)同じ {len(x['records_same_wo_time'])}・"
                      f"違う {x['records_diff_wo_time']}")
                for p, d in x["diff_detail"].items():
                    print(f"  {p}: {d}")
        print(f"A が足した記録の行: {c.get('record_lines_added_by_A') or 'なし(本当の今の時刻で発走前のレースが無いと書かない)'}")
    if sn.get("config_set"):
        print(f"S の config を書き換えた: {sn['config_set']}")
    if sn.get("dropped_today") is not None:
        print(f"S から除いた今日の行: {sn['dropped_today']}")
    sc = r.get("script")
    if sc:
        for n, b in sc["builds"].items():
            print(f"スクリプトの形 {n}: ok={b.get('ok')} 終了={b.get('script_exit')} {b.get('seconds')} 秒 "
                  f"pages={(b.get('stats') or {}).get('pages')} swapped={(b.get('stats') or {}).get('swapped')} "
                  f"止めた={len(b.get('blocked') or [])} 本体から読んだ={b.get('n_real_reads')}")
            if not b.get("ok"):
                print(b.get("error") or b.get("stdout_tail"))
        print(f"スクリプトの形の viz/site: {sc['files']}、時刻に頼る物を除いて違う {sc['n_diff']} 個")
        for p, d in sc["diff_detail"].items():
            print(f"  {p}: {d}")
    for b, t in (r.get("tests") or {}).items():
        print(f"テスト {b}: {t.get('summary')}({t.get('seconds')} 秒)落ちた {len(t.get('failed') or [])} 個")
        if t.get("same_tests_on_A"):
            print(f"  同じテストを元のコードで: {t['same_tests_on_A']['summary']} 落ちた {t['same_tests_on_A']['failed']}")
    if r.get("left_after_cleanup"):
        print(f"消せずに残った: {r['left_after_cleanup']}")


if __name__ == "__main__":
    raise SystemExit(main())
