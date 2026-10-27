"""H003・H009b の Forward の判定を実行してよいかを確かめてから、元の run_forward() を呼ぶ(phase134 G2)。

固定のハッシュに入るファイル(h003_forward.py・h009b_forward.py ほか)は変えない。この守りは外から包むだけで、
量・期間・α・採用の条件は変えない。結果の値は読まない。

確かめる物(1 つでも外れたら止まる):
  1. コードと固定のファイルに未コミットの変更が無い(git status)
  2. コードの sha256(改行を LF にそろえた中身)が登録の値と一致する
     market_lore_check.py だけは、登録の版(commit 3c4924d)から phase79 の H004 の定義・モジュールの説明文を除いた
     残りの AST が、今の版から同じ物を除いた AST と全体で一致し、かつ今の版が c5b0d996… のとき通す(phase134 G1)
  3. 物差し・固定のモデル・期間のファイルの sha256(生のバイト)が登録の値と一致する
  4. oos_ledger に開始の行(LEDGER_MARK)がある
通れば reports/<h003|h009b>_logs/guard_<時刻>.json を書いてから run_forward() を呼ぶ。
判定に使えるのは、forward_started.json の commit と同じ HEAD の guard_*.json が started_at より前(10 分以内)にあるときだけ(oos_ledger)。

使い方:
  python scripts/forward_guard.py h003 --check    確かめるだけ(run_forward を呼ばない)
  python scripts/forward_guard.py h003            確かめてから H003 の --forward を 1 回
  python scripts/forward_guard.py h009b [--check]
"""
from __future__ import annotations

import ast
import hashlib
import importlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "reports" / "oos_ledger.md"

MLC = "scripts/market_lore_check.py"
MLC_REG_COMMIT = "3c4924d"
MLC_REG_SHA = "f338252c0c67f52cc10751d04d0e1c8116c7b601741f80917bbfc3477c96d5b6"
MLC_NOW_SHA = "c5b0d99627289787f161850edfcd4804379c6a9a9a325aa10c0c25cc37642dfc"  # phase79 e31b64d(H004 の追加だけ)
MLC_PHASE79_NAMES = {"H004_DEV", "H004_ALPHA", "H004_DIR", "h004_dev_verdict", "h004_confirm_verdict", "run_h004",
                     "run_h004_confirm", "_write", "main"}

_COMMON = {
    "scripts/h003_forward.py": "5b472555c223c587d02b67ce2a25ea6e66b1d9059950e6531be63f1144a0d2eb",
    MLC: MLC_REG_SHA,
    "scripts/horse_aptitude.py": "88cbc17f022656f38ff5b3755531752d15b0f7720056704c34ce68c872542cff",
    "scripts/db_window.py": "b1ec661d1e8ae625622c7a20db88c64aaf80244c4cb5306115a5e2d8ef15391a",
    "scripts/m003_group_compare.py": "79e134f39b6af663c1d7c3f23feb24746622afc87dac96a0b526d4c6870b2bfc",
}
PERIOD_SHA = "91c795fa28a48e117b67a42c9e57efced6e12db5aecb8cf2cd01fb2bae23a9e4"

SPECS = {
    "h003": {
        "module": "h003_forward",
        "out_dir": "reports/h003_logs",
        "code": dict(_COMMON),
        "files": {"reports/phase37_logs/dev.json": "afed5fe8e37c32085cd72b53ff4e5037e64069861e33fdf4c24e4b08ac1ad311",
                  "reports/h003_logs/forward_period.json": PERIOD_SHA},
        "ledger_mark": "H003 forward の開始の行",
    },
    "h009b": {
        "module": "h009b_forward",
        "out_dir": "reports/h009b_logs",
        "code": dict(_COMMON) | {
            "scripts/h009b_forward.py": "3af332df57d0550379a12e2b48f25de7e1dbddb21ce93f47c6c81b923fc12816",
            "scripts/h009_escape_pressure.py": "1a1e0a59f728ff3fd9255e15c46c569e8609a99401338c8511454ae2f6743290",
        },
        "files": {"reports/h009b_logs/fixed_models.json": "d8395472b53c99e71ed8e0dee0803fb3bf2f4260f39e4b26718fb2e5e5e68c27",
                  "reports/h009b_logs/forward_period.json": PERIOD_SHA},
        "ledger_mark": "H009b forward の開始の行",
    },
}


def sha_lf(b: bytes) -> str:
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()


def sha_raw(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True)


def git_dirty(paths: list[str]) -> list[str]:
    r = _git("status", "--porcelain", "--", *paths)
    if r.returncode != 0:
        raise RuntimeError("git status が使えない(守りを確かめられないので実行しない)")
    return [ln[3:] for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]


def git_head() -> str:
    r = _git("rev-parse", "HEAD")
    if r.returncode != 0:
        raise RuntimeError("git rev-parse が使えない")
    return r.stdout.decode().strip()


def git_show(commit: str, path: str) -> bytes:
    r = _git("show", f"{commit}:{path}")
    if r.returncode != 0:
        raise RuntimeError(f"git show {commit}:{path} が使えない")
    return r.stdout


def _strip_module(src: bytes, drop: set[str]) -> str:
    """モジュールの説明文と drop の名前の定義(関数・クラス・代入)を除いた AST の文字列。"""
    tree = ast.parse(src.decode("utf-8-sig"))
    body = []
    for i, n in enumerate(tree.body):
        if i == 0 and isinstance(n, ast.Expr) and isinstance(getattr(n, "value", None), ast.Constant) and isinstance(n.value.value, str):
            continue
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name in drop:
            continue
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            tg = n.targets if isinstance(n, ast.Assign) else [n.target]
            if tg and all(isinstance(t, ast.Name) and t.id in drop for t in tg):
                continue
        if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) and n.test.left.id == "__name__":
            continue  # if __name__ == "__main__": は main を呼ぶだけ
        body.append(n)
    tree.body = body
    return ast.dump(tree)


def mlc_equivalent(now_src: bytes, reg_src: bytes) -> bool:
    if sha_lf(reg_src) != MLC_REG_SHA or sha_lf(now_src) != MLC_NOW_SHA:
        return False
    return _strip_module(now_src, MLC_PHASE79_NAMES) == _strip_module(reg_src, MLC_PHASE79_NAMES)


def ledger_has(mark: str) -> bool:
    return LEDGER.exists() and mark in LEDGER.read_text(encoding="utf-8")


def check(name: str) -> dict:
    spec = SPECS[name]
    problems: list[str] = []
    notes: list[str] = []
    paths = list(spec["code"]) + list(spec["files"])
    dirty = git_dirty(paths)
    if dirty:
        problems.append(f"未コミットの変更: {dirty}")
    for rel, want in spec["code"].items():
        p = ROOT / rel
        if not p.is_file():
            problems.append(f"無い: {rel}")
            continue
        b = p.read_bytes()
        got = sha_lf(b)
        if got == want:
            continue
        if rel == MLC and mlc_equivalent(b, git_show(MLC_REG_COMMIT, MLC)):
            notes.append("market_lore_check.py は c5b0d996…(phase79 の追加だけ、残りの AST は登録の版と同じ。phase134 G1)")
            continue
        problems.append(f"コードのハッシュが違う: {rel} {got[:8]}… ≠ 登録 {want[:8]}…")
    for rel, want in spec["files"].items():
        p = ROOT / rel
        if not p.is_file():
            problems.append(f"無い: {rel}")
        elif sha_raw(p.read_bytes()) != want:
            problems.append(f"固定のファイルのハッシュが違う: {rel}")
    if not ledger_has(spec["ledger_mark"]):
        problems.append(f"oos_ledger に開始の行が無い: {spec['ledger_mark']}")
    return {"name": name, "ok": not problems, "problems": problems, "notes": notes}


def run(name: str, check_only: bool = False) -> dict:
    res = check(name)
    if not res["ok"] or check_only:
        return res
    out_dir = ROOT / SPECS[name]["out_dir"]
    now = datetime.now().astimezone()
    rec = {"at": now.isoformat(timespec="seconds"), "head": git_head(), "checks": res}
    (out_dir / f"guard_{now.strftime('%Y%m%d%H%M%S')}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "scripts"))
    mod = importlib.import_module(SPECS[name]["module"])
    out = mod.run_forward()
    return res | {"verdict": out.get("verdict")}


def main(argv: list[str]) -> int:
    args = argv[1:]
    if not args or args[0] not in SPECS or any(a not in ("--check",) for a in args[1:]):
        print(__doc__)
        return 2
    res = run(args[0], check_only="--check" in args)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
