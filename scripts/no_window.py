"""画面なし(pythonw)で動く入口から起こす子に、黒い画面を出さない(2026-11-08。ユーザー「00 分ちょうどに黒いウインドウが出て奪われるのが嫌」)。

画面の無い親(pythonw)がコンソールの子(python.exe・git・powershell・tasklist など)を起こすと、子ごとに新しいコンソールの窓が開き、
既定の端末(Windows Terminal)では前に出てフォーカスを奪う。install() は、親にコンソールが無いときだけ subprocess.Popen に
CREATE_NO_WINDOW を足す(呼ぶ側が CREATE_NEW_CONSOLE・DETACHED_PROCESS を指定したときはそのまま)。固定の対象のファイル
(market_lore_check.py など)の中の git も、そのファイルを変えずに覆える。
コンソールのある親(会話・端末・CREATE_NO_WINDOW で起こした子)では何もしない(子は親の隠れたコンソールを引き継ぐので窓は出ず、
ログへの出力の引き継ぎも変えない)。
タスクの入口は `if __name__ == "__main__":` で install() を呼ぶ(tests/test_no_window.py の ENTRIES が見張る)。
"""
from __future__ import annotations

import os
import subprocess

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_KEEP = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10) | getattr(subprocess, "DETACHED_PROCESS", 0x08)
_POS_FLAGS = 13  # Popen.__init__ の位置引数で creationflags の手前までの数(args〜startupinfo)
_MARK = "_keiba_no_window"


def has_console() -> bool:
    """このプロセスにコンソールがあるか(画面が隠れたコンソールも「ある」)。Windows 以外は常に True(何もしない)。"""
    if os.name != "nt":
        return True
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleCP())


def with_no_window(creationflags: int) -> int:
    """CREATE_NO_WINDOW を足した creationflags(新しい窓・切り離しを明示した呼び出しはそのまま)。"""
    return creationflags if creationflags & _KEEP else creationflags | CREATE_NO_WINDOW


def install(popen: type = subprocess.Popen, console: bool | None = None) -> bool:
    """コンソールの無いプロセスなら popen.__init__ を包んで True。コンソールがある・包み済みなら何もせず False。"""
    if console is None:
        console = has_console()
    if console or getattr(popen.__init__, _MARK, False):
        return False
    orig = popen.__init__

    def __init__(self, *args, **kwargs):
        if len(args) <= _POS_FLAGS:
            kwargs["creationflags"] = with_no_window(kwargs.get("creationflags") or 0)
        orig(self, *args, **kwargs)

    setattr(__init__, _MARK, True)
    popen.__init__ = __init__
    return True
