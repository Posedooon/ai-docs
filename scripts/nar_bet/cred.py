"""phase212 C: SPAT4 の加入者番号・利用者 ID・暗証番号(設計 reports/phase212_notify_bet_design.md 2・5 章)。

ユーザーが自分の端末で動かす(Claude は set を動かさない):
  uv run python scripts/nar_bet/cred.py set      3 つを入れる(画面に出ない。登録があれば Enter で今のまま)
  uv run python scripts/nar_bet/cred.py status   登録の有無・戻せるかだけを出す(値は出さない)
  uv run python scripts/nar_bet/cred.py clear    登録を消す
保存は DPAPI(このユーザー・この PC でだけ戻せる、追加の鍵の文字列つき)で data/nar_bet/cred.bin。
環境変数からは読まない(Claude のシェルから見えるため)。値を画面・ファイル・例外の文に出す命令は作らない。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock.credential import dpapi  # noqa: E402

ENTROPY = b"keiba-ai phase212 spat4"
KEYS = ("subscriber", "user_id", "pin")
LABELS = {"subscriber": "SPAT4 の加入者番号", "user_id": "SPAT4 の利用者 ID", "pin": "SPAT4 の暗証番号"}


class Secrets:
    """3 つの値。表示・記録の形にしても値は出さない。"""

    __slots__ = KEYS

    def __init__(self, subscriber: str, user_id: str, pin: str):
        self.subscriber, self.user_id, self.pin = subscriber, user_id, pin

    def __repr__(self) -> str:
        return "Secrets(<伏せた>)"

    __str__ = __repr__


def cred_path(root: Path = ROOT) -> Path:
    return Path(root) / "data" / "nar_bet" / "cred.bin"


def shape_ok(value) -> bool:
    """形だけ(1〜64 字の英数字と記号、空白なし)。値は出さない。"""
    return isinstance(value, str) and 0 < len(value) <= 64 and value.isascii() and value.isprintable() \
        and not any(c.isspace() for c in value)


def _clean(d) -> dict:
    return {k: d[k] for k in KEYS if isinstance(d, dict) and shape_ok(d.get(k))}


def load_dict(root: Path = ROOT) -> dict | None:
    """ファイルの分だけ(あるものだけ)。無ければ {}、戻せなければ None(理由も値も出さない)。"""
    p = cred_path(root)
    if not p.exists():
        return {}
    try:
        return _clean(json.loads(dpapi(p.read_bytes(), protect=False, entropy=ENTROPY)))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def load(root: Path = ROOT) -> Secrets | None:
    """3 つそろっていれば Secrets。無い・戻せない・欠けていれば None。"""
    d = load_dict(root)
    if not d or any(k not in d for k in KEYS):
        return None
    return Secrets(d["subscriber"], d["user_id"], d["pin"])


def save(d: dict, root: Path = ROOT) -> None:
    """3 つそろったときだけ置き換えで書く。"""
    d = _clean(d)
    if any(k not in d for k in KEYS):
        raise ValueError("3 つそろっていない(値は出さない)")
    p = cred_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(dpapi(json.dumps(d).encode(), protect=True, entropy=ENTROPY))
    os.replace(tmp, p)


def cmd_set(args, root: Path = ROOT, ask=getpass.getpass) -> int:
    cur = load_dict(root)
    if cur is None:
        print("今の登録が戻せないので、空から入れ直す。")
        cur = {}
    new = dict(cur)
    for k in KEYS:
        mark = "登録あり。Enter で今のまま" if k in cur else "未登録"
        v = ask(f"{LABELS[k]}({mark}。画面に出ません): ").strip()
        if not v:
            if k in cur:
                continue
            print(f"{LABELS[k]} が空なので登録しない。")
            return 1
        if not shape_ok(v):
            print(f"{LABELS[k]}: 形が違うので登録しない(値は出さない)。")
            return 1
        if k == "pin" and ask("暗証番号をもう一度: ").strip() != v:
            print("暗証番号が一致しないので登録しない。")
            return 1
        new[k] = v
    if new == cur:
        print("変更なし。")
        return 0
    save(new, root)
    print(f"登録した({cred_path(root).relative_to(root)})。本番になるかは spat4.py check で確かめる。")
    return 0


def cmd_status(args, root: Path = ROOT, ask=None) -> int:
    d = load_dict(root)
    print(json.dumps({"登録": cred_path(root).exists(), "戻せる": d is not None,
                      "鍵": {k: bool(d and k in d) for k in KEYS}}, ensure_ascii=False))
    return 0


def cmd_clear(args, root: Path = ROOT, ask=None) -> int:
    cred_path(root).unlink(missing_ok=True)
    print("登録を消した。")
    return 0


def main(argv: list[str] | None = None, root: Path = ROOT, ask=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("set", "status", "clear"):
        sub.add_parser(name)
    args = ap.parse_args(argv)
    fn = {"set": cmd_set, "status": cmd_status, "clear": cmd_clear}[args.cmd]
    return fn(args, root, ask) if ask is not None else fn(args, root)


if __name__ == "__main__":
    sys.exit(main())
