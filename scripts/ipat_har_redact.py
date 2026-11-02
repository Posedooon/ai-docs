"""phase187 段 1: 即PAT の通信の記録(ブラウザの HAR)から認証の値を消す。ユーザーが起動する。

  uv run python scripts/ipat_har_redact.py <ブラウザで書き出した .har> [--name 20261108_tansyo]

4 つの値(INET-ID・加入者番号・暗証番号・P-ARS番号)をその場で尋ね(画面に出さない・保存しない)、
生の値・URL エンコードの形をすべて {{IPAT_…}} に置き換え、Cookie・Set-Cookie・Authorization の値を消して
data/ipat/capture/<name>.redacted.har に書く。書いた後に値が残っていないかを確かめ、残っていれば書いたものを消して止める。
表示するのは置き換えの件数だけ。元の .har は確かめた後にユーザーが消す。
"""
from __future__ import annotations

import argparse
import base64
import getpass
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, quote_plus

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "ipat" / "capture"  # git の外(.gitignore の data/ipat/)
KEYS = ("IPAT_INET_ID", "IPAT_SUBSCRIBER", "IPAT_PIN", "IPAT_PARS")
SENSITIVE_HEADERS = {"cookie", "set-cookie", "authorization", "proxy-authorization"}
REDACTED = "{{REDACTED}}"


def variants(value: str) -> set[str]:
    return {v for v in (value, quote(value, safe=""), quote_plus(value)) if v}


def patterns(secrets: dict[str, str]) -> list[tuple[re.Pattern, str]]:
    """長い値から先に(短い値が長い値の一部のとき、長い方を先に消す)。大文字・小文字は区別しない。"""
    pairs = [(v, "{{" + k + "}}") for k, s in secrets.items() for v in variants(s)]
    pairs.sort(key=lambda p: -len(p[0]))
    return [(re.compile(re.escape(v), re.IGNORECASE), ph) for v, ph in pairs]


def scrub(obj, pats, counts: dict[str, int]):
    if isinstance(obj, str):
        for pat, ph in pats:
            obj, n = pat.subn(ph, obj)
            if n:
                counts[ph] = counts.get(ph, 0) + n
        return obj
    if isinstance(obj, list):
        return [scrub(x, pats, counts) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub(v, pats, counts) for k, v in obj.items()}
    return obj


def redact(har: dict, secrets: dict[str, str]) -> tuple[dict, dict[str, int]]:
    pats = patterns(secrets)
    counts: dict[str, int] = {}
    for e in har.get("log", {}).get("entries", []):
        for side in ("request", "response"):
            part = e.get(side, {})
            for h in part.get("headers", []):
                if str(h.get("name", "")).lower() in SENSITIVE_HEADERS:
                    h["value"] = REDACTED
            for c in part.get("cookies", []):
                c["value"] = REDACTED
        content = e.get("response", {}).get("content", {})
        if content.get("encoding") == "base64" and content.get("text"):
            try:  # 文字の本文が base64 で入っていることがある。読めれば戻して消す、読めなければ(画像など)そのまま
                content["text"] = base64.b64decode(content["text"]).decode("utf-8")
                content.pop("encoding")
            except (ValueError, UnicodeDecodeError):
                pass
    return scrub(har, pats, counts), counts


def leaks(text: str, secrets: dict[str, str]) -> list[str]:
    """値が残っている鍵の名前だけ返す(値は返さない)。"""
    low = text.lower()
    return [k for k, s in secrets.items() if any(v.lower() in low for v in variants(s))]


def main(argv=None, ask=getpass.getpass) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("har", type=Path)
    ap.add_argument("--name", default=None, help="書き出しの名前(既定は元のファイル名)")
    args = ap.parse_args(argv)
    if not args.har.exists():
        raise SystemExit(f"見つからない: {args.har}")
    name = args.name or args.har.stem
    if not re.fullmatch(r"[0-9A-Za-z_\-]+", name):
        raise SystemExit("--name は英数字・_・- だけ")
    secrets = {k: ask(f"{k}: ").strip() for k in KEYS}
    if any(not v for v in secrets.values()):
        raise SystemExit("空の値がある。4 つとも入れる")
    har = json.loads(args.har.read_text(encoding="utf-8-sig"))
    out, counts = redact(har, secrets)
    text = json.dumps(out, ensure_ascii=False, indent=1)
    left = leaks(text, secrets)
    if left:
        raise SystemExit(f"消し切れなかった({', '.join(left)})。書き出していない")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dest = OUT_DIR / f"{name}.redacted.har"
    dest.write_text(text, encoding="utf-8")
    n = len(out.get("log", {}).get("entries", []))
    print(json.dumps({"written": str(dest), "entries": n, "replaced": counts}, ensure_ascii=False, indent=1))
    print(f"確かめたら元のファイル({args.har})は消してください。")


if __name__ == "__main__":
    sys.exit(main())
