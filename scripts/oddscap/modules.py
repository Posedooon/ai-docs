"""予測の経路のモジュールの基準(設計 7.3)と、未コミットの変更の分類。

基準の作り方: 新しいプロセスで「keiba_ai.cli を読み込む前」と「predict_race を1回呼んだ後」の sys.modules の keiba_ai.* の差を取る
(保存した出馬表の fixture と差し替えの fetcher。ネットワークなし)。機械的に出た一覧を全部含め、手で除かない。
そのうえで既存の入口・インポートの経路・設定と照らし合わせた結果を notes に書く(人が確かめる)。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "config" / "predict_modules.json"

_PROBE = r"""
import json, sqlite3, sys
from dataclasses import replace
from pathlib import Path
ROOT = Path(sys.argv[1]); sys.path.insert(0, str(ROOT / "src"))
before = {m for m in sys.modules if m.startswith("keiba_ai")}
from keiba_ai import cli
from keiba_ai.cache import TwoStageCache
from keiba_ai.model_v2 import load_artifact
html = (ROOT / "tests/fixtures/regression/shutuba_202605021211.html").read_text(encoding="utf-8")
class F:
    def get(self, url): return type("R", (), {"text": html})()
conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
cli.predict_race("202605021211", F(), TwoStageCache(sqlite3.connect(":memory:")), conn, auto_fetch_odds=False,
                 as_of="2026-05-31", batch_race_date="2026-05-31", model_v2=replace(load_artifact(), adopted=False))
after = {m for m in sys.modules if m.startswith("keiba_ai")}
out = {}
for m in sorted(after - before):
    f = getattr(sys.modules[m], "__file__", None)
    if f:
        out[m] = str(Path(f).resolve().relative_to(ROOT)).replace("\\", "/")
print(json.dumps(out))
"""


def probe_modules() -> dict[str, str]:
    res = subprocess.run([sys.executable, "-c", _PROBE, str(ROOT)], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=str(ROOT), check=True)
    return json.loads(res.stdout.strip().splitlines()[-1])


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_baseline(notes: list[str]) -> dict:
    mods = probe_modules()
    return {"generated_by": "scripts/oddscap/modules.py probe (predict_race on tests/fixtures/regression/shutuba_202605021211.html)",
            "modules": {m: {"file": f, "sha256": sha(ROOT / f)} for m, f in mods.items()},
            "notes": notes}


def load_baseline() -> dict | None:
    return json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else None


def module_digest(baseline: dict) -> tuple[str, bool]:
    """基準の一覧のファイルの今の sha256 をまとめた値と、基準と一致するか。"""
    h = hashlib.sha256()
    ok = True
    for m, info in sorted(baseline["modules"].items()):
        p = ROOT / info["file"]
        cur = sha(p) if p.exists() else "missing"
        h.update(f"{m}:{cur}".encode())
        ok = ok and cur == info["sha256"]
    return h.hexdigest(), ok


# ---- 未コミットの変更(設計 7.3) ----
_AFFECT_PREFIX = ("src/", "config/", "scripts/oddscap/", "scripts/odds_capture.py", "scripts/weekend_batch.py",
                  "reports/model_freeze.json", "tests/fixtures/regression/")
_IMPORT_DIRS = (".", "scripts")  # 予測の処理の sys.path に入る場所(src/ は dirty で見る)


def _may_shadow(path: str) -> bool:
    """その場所の .py が、読み込みの名前(標準ライブラリ・入っているパッケージ・keiba_ai・oddscap)を隠しうるか。"""
    p = Path(path)
    if p.suffix != ".py" or p.parent.as_posix() not in _IMPORT_DIRS:
        return False
    from importlib.metadata import packages_distributions
    names = set(getattr(sys, "stdlib_module_names", ())) | set(packages_distributions()) | {"keiba_ai", "oddscap"}
    return p.stem in names


def classify_changes(porcelain: str, baseline: dict | None) -> dict:
    """git status --porcelain の全部の行を dirty / dirty_other / unknown に分ける。
    予測の経路(基準の一覧・_AFFECT_PREFIX)の外の変更はすべて dirty_other(記録して続ける。phase102、ユーザーの指示 2026-10-24)。
    unknown は読み込みの名前を隠しうる .py だけ(開始しない)。"""
    base_files = {i["file"] for i in (baseline or {}).get("modules", {}).values()}
    out = {"dirty": [], "dirty_other": [], "unknown": []}
    for line in porcelain.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip().strip('"').replace("\\", "/")
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if path in base_files or path.startswith(_AFFECT_PREFIX):
            out["dirty"].append(path)
        elif _may_shadow(path):
            out["unknown"].append(path)
        else:
            out["dirty_other"].append(path)
    return out


BLOCK_PREFIX = ("scripts/oddscap/", "scripts/odds_capture.py", "scripts/weekend_batch.py", "reports/model_freeze.json")


def freeze_paths(freeze: Path | None = None) -> set[str]:
    """model_freeze.json の main・display に載ったファイル(リポジトリの相対パス)。"""
    try:
        rec = json.loads((freeze or ROOT / "reports" / "model_freeze.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    out = set()
    for part in ("main", "display"):
        r = rec.get(part, {})
        out |= {f"config/{n}" for n in r.get("config_sha256", {})}
        out |= {f"src/keiba_ai/{n}" for n in r.get("code_sha256", {})}
        out |= {f"scripts/{n}" for n in r.get("scripts_sha256", {})}
        out |= set(r.get("regression_snapshot_sha256", {}))
    return out


def blocking_changes(changes: dict, baseline: dict | None, freeze: Path | None = None) -> list[str]:
    """朝の予想を止める未コミットの変更(phase132 O-1c): 予測が読み込むモジュール(基準の一覧)・凍結のファイル・T3 自身のコード。
    それ以外の dirty(予測に読み込まれない src/・config/ のファイル、回帰の fixture)は記録して続ける。"""
    base_files = {i["file"] for i in (baseline or {}).get("modules", {}).values()}
    fz = freeze_paths(freeze)
    return [p for p in changes.get("dirty", []) if p in base_files or p in fz or p.startswith(BLOCK_PREFIX)]


def git_status() -> str:
    from keiba_ai.tracking import code_commit  # noqa: F401  (git の場所の探し方を合わせる)
    import os
    git = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MinGit" / "cmd" / "git.exe"
    for exe in (str(git), "git"):
        try:
            # git は core.quotepath=false だとパスを UTF-8 のまま出す。Windows の既定(cp932)で読むと日本語名(使い方.md 等)で
            # UnicodeDecodeError になり、朝の予想が止まる(2026-10-26 に確認)。
            # 画面の無い live_launcher(pythonw)から呼ぶと git の黒い画面が開いて前の画面が後ろに回るので、画面を作らない(11/03)。
            r = subprocess.run([exe, "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", cwd=str(ROOT), timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0:
                return r.stdout
        except (OSError, subprocess.SubprocessError):
            continue
    raise RuntimeError("git status を実行できない")


def main(argv):
    if argv[:1] == ["--write"]:
        notes = argv[1:] or ["(照合の結果は別に追記)"]
        b = build_baseline(notes)
        BASELINE.write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(sorted(b["modules"]), ensure_ascii=False))
    else:
        print(json.dumps(probe_modules(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    main(sys.argv[1:])
