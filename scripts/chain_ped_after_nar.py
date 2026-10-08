"""地方の取得が完了したら、中央の馬の血統の取得を始める(phase29 9章)。

- 地方の連携(chain_nar_after_hist.py)のプロセスの終了を待つ(強制終了はしない)。ログに「地方の取得が完了」が無ければ始めない。
- 2秒で始め、弾かれたら(終了コード 2・5)1時間あけて3秒に戻す。3秒でも弾かれたら止める。通信の不調(8)は30分あけて再開(最大6回)。
- logs/chain_ped.log に記録。logs/backfill_pedigree.stop で血統の取得は区切りよく止まり、この連携も終わる。

使い方: pythonw scripts/chain_ped_after_nar.py <chain_nar の PID>
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from chain_nar_after_hist import pid_alive  # noqa: E402

PY = ROOT / ".venv" / "Scripts" / "python.exe"
NAR_CHAIN_LOG = ROOT / "logs" / "chain_nar.log"
STOP = ROOT / "logs" / "backfill_pedigree.stop"
log = logging.getLogger("chain_ped")


def nar_completed() -> bool:
    return any("地方の取得が完了" in line for line in NAR_CHAIN_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-20:])


def run(interval: int) -> int:
    log.info("血統の取得を開始(間隔 %d 秒)", interval)
    return subprocess.run([str(PY), str(ROOT / "scripts" / "backfill_pedigree.py"), "run", f"--interval={interval}"], cwd=ROOT,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode


def main() -> int:
    logging.basicConfig(filename=ROOT / "logs" / "chain_ped.log", level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    pid = int(sys.argv[1])
    log.info("地方の連携(PID %d)の終了を待ちます", pid)
    while pid_alive(pid):
        time.sleep(60)
    if not nar_completed():
        log.error("地方の取得が「完了」で終わっていないため、血統の取得は始めません")
        return 1
    interval, net = 2, 0
    while True:
        code = run(interval)
        log.info("血統の取得の終了コード %d", code)
        if code == 0 or STOP.exists():
            log.info("血統の取得が終了(完了または停止ファイル)")
            return 0
        if code in (2, 5):
            if interval == 3:
                log.error("3秒に戻した後も弾かれたため止めます(コード %d)", code)
                return code
            log.warning("2秒で弾かれました(コード %d)。1時間あけて3秒に戻します", code)
            for _ in range(360):
                if STOP.exists():
                    return 0
                time.sleep(10)
            interval = 3
            continue
        if code == 8 and net < 6:
            net += 1
            log.info("通信の不調のため30分あけて再開します(%d/6)", net)
            time.sleep(1800)
            continue
        log.error("終了コード %d のため止めます", code)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
