"""phase251: build_site を機械で分ける道具(scripts/tools/split_build_site.py)を、小さな偽の build_site で確かめる。"""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[1] / "scripts" / "tools" / "split_build_site.py"
_SPEC = importlib.util.spec_from_file_location("phase251_split_build_site", _TOOL)
sb = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = sb  # dataclass が自分のモジュールを引くため
_SPEC.loader.exec_module(sb)

FAKE = '''"""偽の build_site。"""

from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fakepkg import helper  # noqa: E402

JST_LABEL = "JST"
e = html.escape
NAMES = {k: k.upper() for k in ("a", "b")}
CSS = "body{}"
try:  # 読めなくても作る
    import json as optional_mod
    CSS += "x{}"
except Exception:  # noqa: BLE001
    optional_mod = None
CSS_FILE = f"style-{len(CSS)}.css"
LIVE_DIR = ROOT / "logs"


class Kept:
    pass

# --- 部品 ---


def deco(f):
    return f


@deco
def heading(t: str) -> str:
    """見出し。"""
    return f"<h1>{e(t)}</h1>"


def label(k: Kept) -> Kept:  # 注釈だけに Kept(残る)を使う
    return k


def page(title: str, body: str) -> str:
    return f"<link href='{CSS_FILE}'>" + heading(title) + body


def pairs() -> dict:
    return {k: helper(v) for k, v in (("a", 1), ("b", 2))}


def race_page(rid: str) -> str:
    return page(rid, heading(rid) + str(pairs()["a"]))


def live_path(rid: str) -> Path:
    return LIVE_DIR / rid


CACHE = None


def cached() -> dict:
    global CACHE
    if CACHE is None:
        CACHE = {"n": 1}
    return CACHE


def build(out: Path) -> int:
    out.write_text(race_page("r1"), encoding="utf-8")
    return len(cached())


if __name__ == "__main__":
    raise SystemExit(build(Path("x.html")))
'''

TEST_FILE = '''import build_site as bs


def test_x(monkeypatch, tmp_path):
    monkeypatch.setattr(bs, "LIVE_DIR", tmp_path)
    assert bs.heading("a")
'''

GOOD = {"site_base": ("JST_LABEL", "e", "NAMES"), "site_html": ("deco", "heading", "label", "pairs"),
        "site_race": ("CACHE", "cached")}


def _plan(table, text=FAKE, patched=None, allow_try=False):
    stmts, tail, nl = sb.cut(text)
    return sb.analyze(stmts, tail, nl, sb.table_from(table), patched or {}, set(), allow_try)


def _kinds(plan):
    return {(p.kind, p.name) for p in plan.problems}


def test_cut_joins_back_byte_for_byte():
    for text in (FAKE, FAKE.replace("\n", "\r\n")):
        stmts, tail, nl = sb.cut(text)
        assert "".join(s.text for s in stmts) + tail == text
        assert nl == ("\r\n" if "\r\n" in text else "\n")
        head = next(s for s in stmts if "heading" in s.binds)
        assert head.text.lstrip().startswith("@deco")  # デコレーターも一緒
        deco = next(s for s in stmts if "deco" in s.binds)
        assert "# --- 部品 ---" in deco.text  # 前のコメント・節の見出しも一緒


def test_good_table_has_no_problems_and_counts_imports():
    plan = _plan(GOOD)
    assert plan.problems == []
    assert plan.need_site["site_html"] == {"site_base": {"e"}}  # heading が e を使う
    assert plan.need_imports["site_html"] == {"helper"}  # pairs が src の import を使う(内包表記の k・v は数えない)
    assert plan.need_imports["site_base"] == {"html"}


def test_upward_reference_stops_with_the_name():
    plan = _plan({"site_html": ("page", "heading")})
    assert ("上向き", "CSS_FILE") in _kinds(plan)  # CSS_FILE は try の後で build_site に残る


def test_reverse_order_stops():
    plan = _plan({"site_base": ("heading",), "site_html": ("e",)})
    assert ("逆向き", "e") in _kinds(plan)


def test_global_needs_its_name_moved_together():
    assert ("global", "CACHE") in _kinds(_plan({"site_race": ("cached",)}))
    assert not any(p.kind == "global" for p in _plan({"site_race": ("CACHE", "cached")}).problems)


def test_patched_names_from_tests_stop(tmp_path):
    (tmp_path / "test_fake.py").write_text(TEST_FILE, encoding="utf-8")
    patched, reads = sb.scan_refs([tmp_path / "test_fake.py"])
    assert set(patched) == {"LIVE_DIR"} and "heading" in reads
    plan = _plan({"site_base": ("ROOT", "LIVE_DIR"), "site_race": ("live_path",)}, patched=patched)
    assert _kinds(plan) == {("差し替え", "LIVE_DIR")}


def test_rebinding_by_kept_try_stops_unless_try_moves():
    assert ("束ね直し", "CSS") in _kinds(_plan({"site_base": ("CSS",)}))
    assert _plan({"site_base": ("CSS", "optional_mod", "CSS_FILE")}, allow_try=True).problems == []


def test_suggest_keeps_blocked_names_in_build_site():
    stmts, tail, nl = sb.cut(FAKE)
    removed, plan = sb.suggest(stmts, tail, nl, sb.table_from({**GOOD, "site_day": ("page", "race_page")}), {}, set())
    assert set(removed) == {"page", "race_page"} and plan.problems == []


def test_guard_refuses_the_real_scripts(tmp_path):
    with pytest.raises(sb.SplitError):
        sb.guard_out(sb.ROOT / "scripts", tmp_path / "build_site.py")
    with pytest.raises(sb.SplitError):
        sb.guard_out(tmp_path, tmp_path / "build_site.py")  # 元と同じフォルダ


def test_end_to_end_writes_and_old_names_still_work(tmp_path, monkeypatch, capsys):
    root, copy = tmp_path / "root", tmp_path / "copy"
    for r in (root, copy):
        (r / "src" / "fakepkg").mkdir(parents=True)
        (r / "src" / "fakepkg" / "__init__.py").write_text("def helper(v):\n    return v * 2\n", encoding="utf-8")
    (root / "scripts").mkdir()
    (root / "tests").mkdir()
    src = root / "scripts" / "build_site.py"
    text = FAKE.replace("\n", "\r\n")
    src.write_bytes(text.encode("utf-8"))
    (root / "tests" / "test_fake.py").write_text(TEST_FILE, encoding="utf-8")
    out = copy / "scripts"
    monkeypatch.setattr(sb, "DEST", GOOD)
    monkeypatch.setattr(sb, "TRY_DEST", {})
    assert sb.main(["--src", str(src), "--out", str(out)]) == 0, capsys.readouterr().out
    log = capsys.readouterr().out
    assert "子のプロセスの確かめ: import build_site が通り" in log
    assert src.read_bytes().decode("utf-8") == text  # 元は変えない
    html_py = (out / "site_html.py").read_bytes().decode("utf-8")
    assert sb.MARKER in html_py and "# --- 部品 ---" in html_py and "from site_base import (" in html_py
    assert not re.search(r"(?<!\r)\n", html_py)  # 頭も元と同じ CRLF
    new = (out / "build_site.py").read_bytes().decode("utf-8")
    assert "from site_html import (  # noqa: F401" in new and "def page(" in new and "def heading(" not in new
    assert new.index("from site_base import (") < new.index('sys.path.insert(0, str(ROOT / "src"))')
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import build_site, site_html, site_race; "
            "assert build_site.heading is site_html.heading; assert build_site.cached() == {'n': 1}; "
            "assert site_race.CACHE == {'n': 1}; print(build_site.race_page('r1'))")
    r = subprocess.run([sys.executable, "-c", code, str(out)], capture_output=True, text=True, encoding="utf-8", cwd=str(out))
    assert r.returncode == 0, r.stderr
    assert "<h1>r1</h1>" in r.stdout and "2" in r.stdout
    # 止まる表なら何も書かない
    out2 = copy / "scripts2"
    monkeypatch.setattr(sb, "DEST", {"site_html": ("page",)})
    assert sb.main(["--src", str(src), "--out", str(out2)]) == 1
    assert "[上向き]" in capsys.readouterr().out and not out2.exists()
