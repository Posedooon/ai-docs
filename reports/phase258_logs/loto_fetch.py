"""phase258: nankankeiba.com の SPAT4LOTO(トリプル馬単)結果一覧を年ごとに 1 回ずつ保存する。

使い方:
    uv run python reports/phase258_logs/loto_fetch.py --years 2026
    uv run python reports/phase258_logs/loto_fetch.py            # 2014〜2026 のうち未保存の年

決まり(reports/phase258_triple_umatan_design.md 2.1):
- 1 本ずつ・間隔 5 秒。200 以外・表が無い・行が 0・ページの年が違うときはその場で止まる(自動の取り直しはしない)。
- 保存済みの年は取り直さない。
- 生の HTML は data/raw/nankan_loto/(.gitignore の対象。配布しない)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "data" / "raw" / "nankan_loto"
LOG_PATH = OUT_DIR / "fetch_log.jsonl"
USER_AGENT = "keiba-ai-research/0.1 (personal, non-commercial)"
URL = "https://www.nankankeiba.com/jyusyosiki_result/{year}0306.do?month=alltuki&jo=alljo"
INTERVAL_SEC = 5.0
YEARS = list(range(2026, 2013, -1))


def check_page(body: bytes, year: int) -> int:
    """表があり、行があり、ページの年が頼んだ年と同じなら行数を返す。違えば止める。"""
    # lxml はこのページを途中で切ってしまう(表が 0 になる)ので、標準の html.parser で読む
    soup = BeautifulSoup(body.decode("cp932", errors="replace"), "html.parser")
    if soup.select_one(".tb-loto-result") is None:
        raise SystemExit(f"[stop] {year}: 結果の表が無い")
    rows = len(soup.select("tr.jdata"))
    if rows == 0:
        raise SystemExit(f"[stop] {year}: 行が 0")
    nendo = soup.find(id="view_nendo")
    got = nendo.get("value") if nendo is not None else None
    if got != str(year):
        raise SystemExit(f"[stop] {year}: ページの年が {got!r}")
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, nargs="*", default=YEARS)
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # 読み方の誤りで止まったときに残した中身が、直した読み方で通るなら、取り直さずにそれを使う
    for year in args.years:
        fail, good = OUT_DIR / f"loto_{year}.fail.html", OUT_DIR / f"loto_{year}.html"
        if fail.exists() and not good.exists():
            body = fail.read_bytes()
            rows = check_page(body, year)
            fail.rename(good)
            rec = {"year": year, "url": URL.format(year=year), "status": 200, "bytes": len(body), "rows": rows,
                   "sha256": hashlib.sha256(body).hexdigest(), "fetched_at": datetime.now().isoformat(timespec="seconds"),
                   "note": "止まったときに残した中身を使った(取り直しなし)"}
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(f"[ok] {year}: 残した中身を使う {rows} 行")
    todo = [y for y in args.years if not (OUT_DIR / f"loto_{y}.html").exists()]
    print(f"取得する年: {todo}(保存済みは飛ばす)")
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    for i, year in enumerate(todo):
        if i:
            time.sleep(INTERVAL_SEC)
        url = URL.format(year=year)
        resp = session.get(url, timeout=30)
        if resp.status_code != 200:
            raise SystemExit(f"[stop] {year}: HTTP {resp.status_code}")
        body = resp.content
        try:
            rows = check_page(body, year)
        except SystemExit:
            # 何が返ってきたかを後で見られるように残す(取り直しの回数を増やさないため)
            (OUT_DIR / f"loto_{year}.fail.html").write_bytes(body)
            print(f"[stop] {year}: {len(body):,} bytes を loto_{year}.fail.html に残した(最後の URL {resp.url})")
            raise
        (OUT_DIR / f"loto_{year}.html").write_bytes(body)
        rec = {
            "year": year,
            "url": url,
            "status": resp.status_code,
            "bytes": len(body),
            "rows": rows,
            "sha256": hashlib.sha256(body).hexdigest(),
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
        }
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"[ok] {year}: {rows} 行 {len(body):,} bytes")
    print("終わり")


if __name__ == "__main__":
    sys.exit(main())
