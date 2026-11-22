"""画面なしの守り(scripts/no_window.py、11/08)のテスト。実際の子は起こさない(偽の Popen と、ファイルの読みだけ)。"""
import ast
import re
from pathlib import Path

import no_window as nw

ROOT = Path(__file__).resolve().parents[1]
# Windows のタスクが pythonw で起こす入口(Get-ScheduledTask の keiba*、11/08)。タスクを足したらここにも足す。
# scripts/ipat_auto.py(keiba-ipat-auto)は 11/08 に別の会話が編集中だったので後で足す(中の呼び出しは ipat_buy の NO_WINDOW 済み)。
ENTRIES = ["scripts/live_launcher.py", "scripts/late_odds.py", "scripts/notify/watch.py", "scripts/plan_up_wide.py",
           "scripts/phase185_once.py", "scripts/phase235_stage0.py", "scripts/jvodds/weekly_task.py", "scripts/phase200_task.py",
           "scripts/paddock/nightly3b.py", "scripts/night_check.py", "scripts/blinker_today.py", "scripts/weather_live_nar.py",
           "scripts/weather_live.py", "scripts/weather_fix.py", "scripts/notify_counts.py", "scripts/a1_fixed_shadow.py",
           "scripts/phase325_jma_fetch.py", "scripts/phase333_nar_old_fetch.py"]


class FakePopen:
    def __init__(self, args, creationflags=0, **kw):
        self.args, self.flags, self.kw = args, creationflags, kw


def fresh():
    return type("P", (FakePopen,), {"__init__": FakePopen.__init__})


def test_adds_no_window_only_without_console():
    p = fresh()
    assert nw.install(p, console=False) is True
    assert p(["git"]).flags == nw.CREATE_NO_WINDOW
    assert p(["git"], creationflags=0x200).flags == 0x200 | nw.CREATE_NO_WINDOW   # 他の指定は残す
    assert p(["git"], creationflags=None).flags == nw.CREATE_NO_WINDOW
    assert p(["git"], stdout=1).kw == {"stdout": 1}


def test_keeps_explicit_new_console_and_detached():
    p = fresh()
    nw.install(p, console=False)
    assert p(["x"], creationflags=0x10).flags == 0x10      # CREATE_NEW_CONSOLE はそのまま
    assert p(["x"], creationflags=0x08).flags == 0x08      # DETACHED_PROCESS もそのまま


def test_noop_with_console_and_idempotent():
    p = fresh()
    assert nw.install(p, console=True) is False
    assert p(["x"]).flags == 0
    assert nw.install(p, console=False) is True
    wrapped = p.__init__
    assert nw.install(p, console=False) is False            # 2 回目は包み直さない
    assert p.__init__ is wrapped


def _main_block_calls_install(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test):
            first = [ast.unparse(s) for s in node.body]
            i = next((k for k, s in enumerate(first) if s == "no_window.install()"), None)
            return i is not None and i < len(first) - 1      # main() より前に呼ぶ
    return False


def test_task_entries_install_guard():
    missing = [e for e in ENTRIES if not _main_block_calls_install(ROOT / e)]
    assert missing == []


def test_no_new_console_left():
    """新しいコンソールの窓を開く指定が残っていないか(archive は除く)。"""
    pat = re.compile(r"CREATE_NEW_CONSOLE")
    found = [str(p.relative_to(ROOT)) for d in ("scripts", "src") for p in (ROOT / d).rglob("*.py")
             if "archive" not in p.parts and p.name != "no_window.py" and pat.search(p.read_text(encoding="utf-8"))]
    assert found == []
