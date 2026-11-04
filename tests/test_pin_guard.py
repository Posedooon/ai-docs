"""phase188 pin_guard: コミット前の止め方(仮のリポジトリ)と、各点検の関数との判定の一致(本物のリポジトリ、読むだけ)。"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

import pin_guard as pg  # noqa: E402


# ---- 仮のリポジトリでの staged・check -----------------------------------------------------------
def _run(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _write(repo: Path, rel: str, data: bytes) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


A = b"x = 1\ny = 2\n"


@pytest.fixture(scope="module")
def repo_template(tmp_path_factory):
    """雛形のリポジトリをモジュールで 1 回だけ作る(git の 7 回の呼び出しをテストごとに繰り返さない)。"""
    tpl = tmp_path_factory.mktemp("pin_guard_repo")
    _run(tpl, "init", "-q")
    for k, v in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false"), ("core.hooksPath", "no-hooks")):
        _run(tpl, "config", k, v)
    _write(tpl, ".gitattributes", b"* -text\n")
    _write(tpl, "scripts/a.py", A)
    _write(tpl, "scripts/b.py", b"z = 3\n")
    _write(tpl, "reports/t_logs/fixed.json", json.dumps({"hashes": {"scripts/a.py": pg.sha_lf(A)}}).encode())
    _run(tpl, "add", "-A")
    _run(tpl, "commit", "-q", "-m", "init")
    return tpl


@pytest.fixture
def repo(repo_template, tmp_path, monkeypatch):
    shutil.copytree(repo_template, tmp_path, dirs_exist_ok=True)  # .git ごと複製(テストごとに独立)
    monkeypatch.setattr(pg, "ROOT", tmp_path)
    monkeypatch.setattr(pg, "LOG", tmp_path / "logs" / "pin_guard.log")
    monkeypatch.setattr(pg, "SOURCES", [pg.Source("t", "テストの記録", "戻す", r"reports/t_logs/fixed\.json",
                                                  pg._hashes("reports/t_logs/fixed.json"))])
    monkeypatch.setattr(pg, "DONE", {})
    return tmp_path


def _stage(repo: Path, rel: str, data: bytes) -> None:
    _write(repo, rel, data)
    _run(repo, "add", rel)


def test_check_all_match(repo):
    assert pg.check() == []
    assert pg.staged({}) == (0, [])


def test_staged_stops_on_pinned_change(repo):
    _stage(repo, "scripts/a.py", A + "# 表示の飾り\n".encode())
    rc, lines = pg.staged({})
    assert rc == 1
    assert any("scripts/a.py" in ln and "テストの記録" in ln for ln in lines)
    assert [x["path"] for x in pg.check()] == ["scripts/a.py"]


def test_named_ok_passes_and_logs(repo):
    _stage(repo, "scripts/a.py", A + b"# x\n")
    assert pg.staged({pg.OK_ENV: "scripts/b.py"})[0] == 1  # 別のパスの名指しでは通らない
    rc, lines = pg.staged({pg.OK_ENV: "scripts/a.py"})
    assert rc == 0 and any("ユーザーの明示の承認" in ln for ln in lines)
    assert "scripts/a.py" in (repo / "logs" / "pin_guard.log").read_text(encoding="utf-8")


def test_source_updated_in_same_commit_passes(repo):
    new = A + b"# x\n"
    _stage(repo, "scripts/a.py", new)
    _stage(repo, "reports/t_logs/fixed.json", json.dumps({"hashes": {"scripts/a.py": pg.sha_lf(new)}}).encode())
    assert pg.staged({})[0] == 0


def test_source_changed_to_wrong_value_stops(repo):
    _stage(repo, "reports/t_logs/fixed.json", json.dumps({"hashes": {"scripts/a.py": "0" * 64}}).encode())
    assert pg.staged({})[0] == 1


def test_unrelated_and_eol_only_changes_pass(repo):
    _stage(repo, "scripts/b.py", b"z = 4\n")
    _stage(repo, "scripts/a.py", A.replace(b"\n", b"\r\n"))  # 比べ方が lf なので改行だけの違いは通る
    assert pg.staged({})[0] == 0


def test_already_broken_is_note_only(repo):
    _write(repo, "scripts/a.py", A + b"# before\n")
    _run(repo, "commit", "-q", "-am", "broken")
    _stage(repo, "scripts/a.py", A + b"# more\n")
    rc, lines = pg.staged({})
    assert rc == 0 and any("前から合っていない" in ln for ln in lines)


def test_unknown_source_stops(repo):
    _stage(repo, "reports/x_registration.json", b"{}")
    rc, lines = pg.staged({})
    assert rc == 1 and any("未知の固定" in ln for ln in lines)
    assert [x["why"] for x in pg.check()] == ["未知の固定"]


def test_unknown_ledger_mark_stops(repo):
    _stage(repo, "reports/oos_ledger.md", b"| ... | h014_t6_fixed_sha256=abc |\n")
    assert pg.staged({})[0] == 1
    assert any("h014_t6_fixed_sha256" in x["path"] for x in pg.check())


# ---- 本物のリポジトリ: 各点検の関数と判定が同じ(読むだけ) ----------------------------------------
@pytest.fixture(scope="module")
def real():
    out: dict[str, set[str]] = {}
    for x in pg.check():
        out.setdefault(x["source"], set()).add(x["path"])
    return out


def _no_python(xs) -> set[str]:
    return {x for x in xs if not x.startswith("python ")}


def test_no_unknown_sources(real):
    assert "?" not in real, real.get("?")


def test_same_as_shadow_special(real):
    import shadow_special as sh
    sh._ok = None
    assert sh.fixed_ok() == ("phase107" not in real)


def test_same_as_graded_fixed(real):
    import graded_special as gs
    for name in ("phase95", "phase96", "phase107"):
        d = json.loads((ROOT / "reports" / f"{name}_logs" / "fixed.json").read_text(encoding="utf-8"))
        assert {p for p, h in d["hashes"].items() if gs.sha256_file(ROOT / p) != h} == real.get(name, set())


def test_same_as_weekend_batch_freeze(real):
    import weekend_batch as wb
    try:
        wb.check_freeze()
        ok = True
    except wb.Stop:
        ok = False
    assert ok == ("凍結 main" not in real)


def test_same_as_stage_b(real):
    import phase78_stage_b as sb
    want = json.loads((ROOT / "reports" / "phase78_logs" / "stage_b_fixed.json").read_text(encoding="utf-8"))["code_sha256"]
    now = sb.code_hashes()
    assert {f"scripts/{n}" for n, h in want.items() if now.get(n) != h} == real.get("phase78 段 B", set())


def test_same_as_k1_h113_v4_phase183(real):
    import h113_forward as h113
    import k1_forward as k1
    import nar_place_trial as npt
    import nar_v4_forward as v4
    assert _no_python(k1.verify()[0]) == real.get("K1(H106)", set())
    assert _no_python(h113.verify()) == real.get("H113", set())
    assert _no_python(v4.verify()) == real.get("地方 v4", set())
    reg = json.loads((ROOT / "reports" / "phase183_logs" / "registration.json").read_text(encoding="utf-8"))
    assert set(npt.verify(reg)) == real.get("phase183", set())


def test_same_as_t3_baseline(real):
    from oddscap import modules as om
    assert om.module_digest(om.load_baseline())[1] == ("T3" not in real)


def test_same_as_v3(real):
    import v3_forward as v3
    reg = json.loads((ROOT / "reports" / "v3_forward_registration.json").read_text(encoding="utf-8"))
    want = {**reg["modules"], **reg["fixed_files"]}
    now = v3.file_hashes(list(want))
    assert {p for p, h in want.items() if now[p] != h} == real.get("v3", set())


def test_same_as_forward_guard(real):
    import forward_guard as fg
    for name, src in (("h003", "H003"), ("h009b", "H009b")):
        res = fg.check(name)
        bad = {p.split(": ", 1)[1].split(" ")[0] for p in res["problems"] if "ハッシュが違う" in p}
        assert bad == real.get(src, set())
