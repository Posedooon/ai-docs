"""phase212 の通知の送り先の秘密(設計 2・3 章)。

ユーザーが自分の端末で動かす(Claude は set を動かさない):
  uv run python scripts/notify/cred.py set      送り先を入れる(画面に出ない。Enter で今のまま、- で消す)
  uv run python scripts/notify/cred.py status   有無だけを出す(値は出さない)
  uv run python scripts/notify/cred.py clear    登録を全部消す
鍵は discord_urgent(急ぎの webhook)・discord_digest(まとめの webhook)・line_token(長期のチャネルアクセストークン)・
line_to(自分の userId)。保存は DPAPI(このユーザー・この PC でだけ戻せる、追加の鍵の文字列つき)。
環境変数からは読まない(Claude のシェルから見えるため。nar_bet/cred.py と同じ)。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from paddock.credential import dpapi  # noqa: E402

ENTROPY = b"keiba-ai phase212 notify"
KEYS = ("discord_urgent", "discord_digest", "line_token", "line_to")
LABELS = {"discord_urgent": "Discord の急ぎの webhook の URL", "discord_digest": "Discord のまとめの webhook の URL",
          "line_token": "LINE の長期のチャネルアクセストークン", "line_to": "LINE の自分の userId"}
SENDER_OF = {"discord_urgent": "discord_urgent", "discord_digest": "discord_digest", "line_token": "line", "line_to": "line"}
_SHAPE = {"discord_urgent": re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$"),
          "line_to": re.compile(r"^U[0-9a-f]{32}$"),
          # 長期のチャネルアクセストークン(base64 の 170 字ほど。v2.1 の形も通す)。「://」「:」を含む物(URL)は通さない
          "line_token": re.compile(r"^[A-Za-z0-9+/=._-]{100,}$")}
_SHAPE["discord_digest"] = _SHAPE["discord_urgent"]


def cred_path(root: Path = ROOT) -> Path:
    return root / "data" / "notify" / "cred.bin"


def broken_path(root: Path = ROOT) -> Path:
    return root / "logs" / "notify" / "broken.json"


def _clean(d: dict) -> dict:
    return {k: v.strip() for k, v in d.items() if k in KEYS and isinstance(v, str) and v.strip()}


def load_file(root: Path = ROOT) -> dict | None:
    """ファイルの分だけ。戻せなければ None(理由も値も出さない)。無ければ {}。"""
    p = cred_path(root)
    if not p.exists():
        return {}
    try:
        return _clean(json.loads(dpapi(p.read_bytes(), protect=False, entropy=ENTROPY)))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def load(root: Path = ROOT) -> dict:
    """送り先の秘密(data/notify/cred.bin の分だけ)。鍵はあるものだけ。環境変数は読まない。"""
    return load_file(root) or {}


def save(d: dict, root: Path = ROOT) -> None:
    p = cred_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(dpapi(json.dumps(_clean(d)).encode(), protect=True, entropy=ENTROPY))
    os.replace(tmp, p)


def shape_ok(key: str, value: str) -> bool:
    """形だけを確かめる(値は出さない)。別の鍵の形に当たる物(欄のずれ)は入れない。"""
    pat = _SHAPE.get(key)
    if pat is None or not isinstance(value, str) or not pat.match(value):
        return False
    return not any(p.match(value) for k, p in _SHAPE.items() if p is not pat)


def clear_broken(root: Path, senders: set[str]) -> None:
    """入れ直した送り先の「壊れた」の印を外す。"""
    p = broken_path(root)
    try:
        b = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(b, dict):
        return
    left = {k: v for k, v in b.items() if k not in senders}
    if left:
        p.write_text(json.dumps(left, ensure_ascii=False), encoding="utf-8")
    else:
        p.unlink(missing_ok=True)


def cmd_set(args, root: Path = ROOT) -> int:
    cur = load_file(root)
    if cur is None:
        print("今の登録が戻せないので、空から入れ直す。")
        cur = {}
    new, changed = dict(cur), set()
    for k in KEYS:
        mark = "登録あり" if k in cur else "未登録"
        v = getpass.getpass(f"{LABELS[k]}({mark}。画面に出ません。Enter で今のまま、- で消す): ").strip()
        if not v:
            continue
        if v == "-":
            new.pop(k, None)
            changed.add(k)
            continue
        if not shape_ok(k, v):
            print(f"{LABELS[k]}: 形が違うので入れなかった(値は出さない)。")
            continue
        new[k] = v
        changed.add(k)
    if not changed:
        print("変更なし。")
        return 0
    save(new, root)
    clear_broken(root, {SENDER_OF[k] for k in changed})
    print(f"登録した({cred_path(root).relative_to(root)})。有無: "
          + json.dumps({k: k in new for k in KEYS}, ensure_ascii=False))
    print("試しの 1 通は uv run python scripts/notify/send.py test(enabled=false のままでも送る)。")
    return 0


def cmd_status(args, root: Path = ROOT) -> int:
    f = load_file(root)
    try:
        broken = sorted(json.loads(broken_path(root).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        broken = []
    print(json.dumps({"登録": cred_path(root).exists(), "戻せる": f is not None,
                      "鍵": {k: bool(f and k in f) for k in KEYS},
                      "壊れた送り先": broken}, ensure_ascii=False))
    return 0


def cmd_clear(args, root: Path = ROOT) -> int:
    cred_path(root).unlink(missing_ok=True)
    print("登録を消した。")
    return 0


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("set", "status", "clear"):
        sub.add_parser(name)
    args = ap.parse_args(argv)
    return {"set": cmd_set, "status": cmd_status, "clear": cmd_clear}[args.cmd](args, root)


if __name__ == "__main__":
    sys.exit(main())
