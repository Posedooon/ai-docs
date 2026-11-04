"""phase201 段 3a の自動ログインの ID とパスワード(設計 reports/phase201_autologin_design.md 2 章)。

ユーザーが自分の端末で動かす(Claude は set を動かさない):
  uv run python scripts/paddock/credential.py set      ID とパスワードを入れる(画面に出ない)。失敗の印も消す
  uv run python scripts/paddock/credential.py status   登録の有無・戻せるか・失敗の印だけを出す(値は出さない)
  uv run python scripts/paddock/credential.py clear    登録を消す
値を画面やファイルに出す命令は作らない。保存は DPAPI(このユーザー・この PC でだけ戻せる、追加の鍵の文字列つき)。
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "paddock"
CRED = DATA / "cred.bin"
FAILED = DATA / "autologin_failed.json"
ENTROPY = b"keiba-ai phase201 autologin"


def dpapi(data: bytes, protect: bool, entropy: bytes | None = None) -> bytes:
    """Windows の DPAPI(このユーザー・この PC でだけ戻せる暗号)。"""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    bufs = [ctypes.create_string_buffer(b, len(b)) for b in (data, entropy or b"")]
    src, ent = (Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
                for b, buf in zip((data, entropy or b""), bufs))
    dst = Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, ctypes.byref(ent) if entropy else None, None, None, 0x1,  # 0x1 = 画面を出さない
              ctypes.byref(dst)):
        raise OSError("DPAPI に失敗")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(dst.pbData, ctypes.c_void_p))


def save(login_id: str, password: str, path: Path = CRED, failed: Path = FAILED) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dpapi(json.dumps({"id": login_id, "pw": password}).encode(), protect=True, entropy=ENTROPY))
    failed.unlink(missing_ok=True)


def load(path: Path = CRED) -> tuple[str, str] | None:
    """戻せなければ None(理由も値も出さない)。"""
    if not path.exists():
        return None
    try:
        d = json.loads(dpapi(path.read_bytes(), protect=False, entropy=ENTROPY))
        return d["id"], d["pw"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def blocked(failed: Path = FAILED) -> str | None:
    """失敗の印があればその理由(以後は試さない)。"""
    if not failed.exists():
        return None
    try:
        return json.loads(failed.read_text(encoding="utf-8")).get("reason", "理由なし")
    except ValueError:
        return "印が読めない"


def mark(reason: str, failed: Path = FAILED) -> None:
    """送る前に「試行の途中」を書き、失敗ならその理由で上書きする。成功を確かめたときだけ clear_mark。"""
    failed.parent.mkdir(parents=True, exist_ok=True)
    failed.write_text(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "reason": reason},
                                 ensure_ascii=False), encoding="utf-8")


def clear_mark(failed: Path = FAILED) -> None:
    failed.unlink(missing_ok=True)


def cmd_set(args) -> int:
    login_id = getpass.getpass("JRA-VAN ID(画面に出ません): ").strip()
    pw = getpass.getpass("パスワード(画面に出ません): ")
    if not login_id or not pw:
        print("空なので登録しない。")
        return 1
    if getpass.getpass("パスワードをもう一度: ") != pw:
        print("パスワードが一致しないので登録しない。")
        return 1
    save(login_id, pw)
    print(f"登録した({CRED.relative_to(ROOT)})。失敗の印も消した。次の 21:30 のタスクから自動ログインを試す。")
    return 0


def cmd_status(args) -> int:
    print(json.dumps({"登録": CRED.exists(), "戻せる": load() is not None, "失敗の印": blocked()}, ensure_ascii=False))
    return 0


def cmd_clear(args) -> int:
    CRED.unlink(missing_ok=True)
    print("登録を消した。")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("set", "status", "clear"):
        sub.add_parser(name)
    args = ap.parse_args(argv)
    return {"set": cmd_set, "status": cmd_status, "clear": cmd_clear}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
