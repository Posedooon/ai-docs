"""phase134 G2: H003・H009b の Forward の守り(scripts/forward_guard.py)。"""
from __future__ import annotations

import json
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import forward_guard as fg  # noqa: E402

MLC_SRC = b'"""doc"""\nimport json\nX = 1\n\ndef build_rows(a):\n    return a + X\n'


def _setup(tmp_path, monkeypatch, name="h003", mark=True):
    """仮の ROOT に登録の値どおりのファイルを作り、SPECS をその値に差し替える。"""
    files = {"scripts/h003_forward.py": b"A = 1\n", "scripts/other.py": b"B = 2\n"}
    data = {"reports/x_logs/forward_period.json": b'{"start": "2026-10-17"}'}
    for rel, b in {**files, **data}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b)
    spec = {"module": "fake_forward", "out_dir": "reports/x_logs",
            "code": {rel: fg.sha_lf(b) for rel, b in files.items()},
            "files": {rel: fg.sha_raw(b) for rel, b in data.items()},
            "ledger_mark": "X forward の開始の行"}
    ledger = tmp_path / "oos_ledger.md"
    ledger.write_text("| X forward の開始の行 |\n" if mark else "|  |\n", encoding="utf-8")
    monkeypatch.setattr(fg, "ROOT", tmp_path)
    monkeypatch.setattr(fg, "LEDGER", ledger)
    monkeypatch.setattr(fg, "SPECS", {name: spec})
    monkeypatch.setattr(fg, "git_dirty", lambda paths: [])
    monkeypatch.setattr(fg, "git_head", lambda: "abc123")
    return spec


def test_all_ok_writes_guard_then_runs_forward(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    calls = []

    def run_forward():
        calls.append(sorted(p.name for p in (tmp_path / "reports/x_logs").glob("guard_*.json")))
        return {"verdict": "v"}

    monkeypatch.setitem(sys.modules, "fake_forward", types.SimpleNamespace(run_forward=run_forward))
    res = fg.run("h003")
    assert res["ok"] and res["verdict"] == "v"
    assert len(calls) == 1 and len(calls[0]) == 1  # guard.json が run_forward の前に書かれている
    g = json.loads(next((tmp_path / "reports/x_logs").glob("guard_*.json")).read_text(encoding="utf-8"))
    assert g["head"] == "abc123" and g["checks"]["ok"]


def test_check_only_does_not_run(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "fake_forward", types.SimpleNamespace(run_forward=lambda: pytest.fail("呼ばれた")))
    assert fg.run("h003", check_only=True)["ok"]
    assert not list((tmp_path / "reports/x_logs").glob("guard_*.json"))


@pytest.mark.parametrize("breaker", ["dirty", "code", "file", "ledger"])
def test_each_problem_stops(tmp_path, monkeypatch, breaker):
    _setup(tmp_path, monkeypatch, mark=(breaker != "ledger"))
    if breaker == "dirty":
        monkeypatch.setattr(fg, "git_dirty", lambda paths: ["scripts/other.py"])
    elif breaker == "code":
        (tmp_path / "scripts/other.py").write_bytes(b"B = 3\n")
    elif breaker == "file":
        (tmp_path / "reports/x_logs/forward_period.json").write_bytes(b'{"start": "2026-10-18"}')
    monkeypatch.setitem(sys.modules, "fake_forward", types.SimpleNamespace(run_forward=lambda: pytest.fail("呼ばれた")))
    res = fg.run("h003")
    assert not res["ok"] and res["problems"]


def test_crlf_does_not_change_code_hash():
    assert fg.sha_lf(b"a\r\nb\n") == fg.sha_lf(b"a\nb\n")


def test_mlc_equivalence_only_phase79_additions(monkeypatch):
    reg = MLC_SRC
    now_ok = MLC_SRC.replace(b'"""doc"""', b'"""doc + h004"""') + b"\ndef run_h004():\n    return 1\n\ndef main(argv):\n    return 0\n"
    now_bad = MLC_SRC.replace(b"return a + X", b"return a - X")
    monkeypatch.setattr(fg, "MLC_REG_SHA", fg.sha_lf(reg))
    monkeypatch.setattr(fg, "MLC_NOW_SHA", fg.sha_lf(now_ok))
    assert fg.mlc_equivalent(now_ok, reg)
    monkeypatch.setattr(fg, "MLC_NOW_SHA", fg.sha_lf(now_bad))
    assert not fg.mlc_equivalent(now_bad, reg)  # H003 の使う関数の中身が変われば通さない
    # ハッシュが c5b0d996… でなければ、AST が同じでも通さない(版を 1 つに固定)
    monkeypatch.setattr(fg, "MLC_NOW_SHA", "0" * 64)
    assert not fg.mlc_equivalent(now_ok, reg)


def test_registered_prefixes_match_oos_ledger():
    """定数の登録の値の先頭 8 桁が oos_ledger の H003・H009b の登録の行と一致する。"""
    text = (ROOT / "reports" / "oos_ledger.md").read_text(encoding="utf-8")
    want = {"h003_forward": "5b472555", "market_lore_check": "f338252c", "horse_aptitude": "88cbc17f", "db_window": "b1ec661d",
            "m003_group_compare": "79e134f3", "h009b_forward": "3af332df", "h009_escape_pressure": "1a1e0a59"}
    for stem, pre in want.items():
        assert re.search(rf"{stem} {pre}…", text), stem
    code = fg.SPECS["h009b"]["code"]
    for stem, pre in want.items():
        assert code[f"scripts/{stem}.py"].startswith(pre), stem
    assert fg.SPECS["h003"]["files"]["reports/phase37_logs/dev.json"].startswith("afed5fe8")
    assert fg.SPECS["h009b"]["files"]["reports/h009b_logs/fixed_models.json"].startswith("d8395472")
    assert fg.PERIOD_SHA.startswith("91c795fa")


def test_h003_ml_references_are_unchanged_from_registration():
    """h003_forward.py が参照する ml.* が、守りの比較(phase79 の名前を除いた残り)に含まれる。"""
    src = (ROOT / "scripts" / "h003_forward.py").read_text(encoding="utf-8-sig")
    used = set(re.findall(r"\bml\.(\w+)", src))
    assert used and not (used & fg.MLC_PHASE79_NAMES)
