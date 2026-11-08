"""phase249 夜の点検(reports/phase249_night_check_design.md)。タスク keiba-night-check が毎晩 21:00 に起こす。

全体のテスト(直列、pytest -q)と固定のハッシュの見張り(pin_guard check)を 1 回ずつ回し、結果を
logs/night_check/<日>.json と latest.json に書く。落ちたら通知の見張り(scripts/notify/ops.py の N12)が知らせる。
読むだけ: DB・印・lock・外のサイトには触らない。直さない(直すのは会話)。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "night_check"
JST = timezone(timedelta(hours=9))
TEST_TIMEOUT_SEC = 30 * 60
PIN_TIMEOUT_SEC = 5 * 60
KEEP_NAMES = 20
_COUNT = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")


def python_exe() -> str:
    """子に使う python.exe(pythonw の親から pythonw の子を起こすと出力を受け取れないことがある)。"""
    exe = Path(sys.executable)
    con = exe.with_name("python.exe")
    return str(con if con.exists() else exe)


def run(cmd: list[str], timeout: int) -> tuple[int | None, str, float]:
    """(終了コード・時間切れは None、出力、秒)。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        rc, raw = p.returncode, p.stdout
    except subprocess.TimeoutExpired as e:
        rc, raw = None, e.stdout or b""
    return rc, raw.decode("utf-8", "replace"), round(time.monotonic() - t0, 1)


def parse_pytest(text: str) -> dict:
    """pytest -q の最後のまとめの行から件数、FAILED・ERROR の行から名前(最大 KEEP_NAMES)。"""
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    for line in reversed(text.splitlines()):
        found = _COUNT.findall(line)
        if found and (" in " in line or line.startswith("=")):
            for n, k in found:
                k = "errors" if k.startswith("error") else k
                if k in counts:
                    counts[k] = int(n)
            break
    names = [ln.split(" ", 1)[1].split(" - ")[0].strip() for ln in text.splitlines()
             if ln.startswith(("FAILED ", "ERROR "))]
    counts["names"] = names[:KEEP_NAMES]
    return counts


def judge(tests: dict, pin: dict) -> bool:
    """テストが通った(または落ちた物が 2 回目に全部通った)、かつ固定のハッシュが合う。"""
    if pin.get("rc") != 0:
        return False
    if tests.get("rc") == 0 and not tests.get("failed") and not tests.get("errors"):
        return True
    again = tests.get("rerun")
    return isinstance(again, dict) and again.get("rc") == 0 and bool(tests.get("flaky"))


def rerun_failed(py: str, tests: dict) -> None:
    """1 回目に落ちた物(名前が分かり KEEP_NAMES 件以下)だけもう 1 回。通った物は flaky(揺れ)として残す。
    11/09 の 1 回目で、テスト用の閲覧サーバーの接続が切られる揺れ(WinError 10053)が 1 件出た。"""
    names = tests.get("names") or []
    n = (tests.get("failed") or 0) + (tests.get("errors") or 0)
    if tests.get("rc") in (0, None) or not names or len(names) != n:
        return
    rc, out, sec = run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider", *names], TEST_TIMEOUT_SEC)
    again = parse_pytest(out)
    tests["rerun"] = {"rc": rc, "sec": sec, "failed": again["failed"], "errors": again["errors"]}
    if rc == 0:
        tests["flaky"] = names


def write_json(p: Path, obj: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in range(5):  # 見張りが読んでいる短い間は置き換えが妨げられうる
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            time.sleep(0.5 * (i + 1))
    os.replace(tmp, p)


def main(argv: list[str]) -> int:
    now = datetime.now(JST)
    py = python_exe()
    rc, out_t, sec_t = run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider"], TEST_TIMEOUT_SEC)
    tests = {"rc": rc, "sec": sec_t, **parse_pytest(out_t)}
    if rc is None:
        tests["timeout"] = True
    rerun_failed(py, tests)
    rc_p, out_p, sec_p = run([py, "scripts/pin_guard.py", "check"], PIN_TIMEOUT_SEC)
    pin = {"rc": rc_p, "sec": sec_p, "lines": [ln for ln in out_p.splitlines() if ln.strip()][:KEEP_NAMES]}
    res = {"at": now.isoformat(timespec="seconds"), "date": now.date().isoformat(),
           "ok": judge(tests, pin), "tests": tests, "pin": pin}
    day = OUT / f"{now.date().isoformat()}"
    OUT.mkdir(parents=True, exist_ok=True)
    day.with_suffix(".log").write_text(f"== pytest rc={rc} {sec_t}s\n{out_t}\n== pin_guard rc={rc_p} {sec_p}s\n{out_p}\n",
                                       encoding="utf-8")
    write_json(day.with_suffix(".json"), res)
    write_json(OUT / "latest.json", res)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "scripts"))
    import no_window

    no_window.install()
    sys.exit(main(sys.argv))
