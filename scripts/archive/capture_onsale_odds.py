"""発売中オッズの確認用キャプチャ(1回だけ実行する。ユーザー許可 2026-10-02)。

目的(reports/phase3b_design.md 4.3、SUMMARY 判断事項2):
- netkeiba オッズページの発売中の API status 値と表示を確認する
- JRA 公式オッズページ(発売中)の構造を確認する

アクセス(すべて3秒以上の間隔、合計で最大7リクエスト相当):
- netkeiba: オッズページ描画 × 2 レース(odds_fetcher の通信遮断つき描画)
- JRA: オッズトップ(POST)1回 + そこから辿れる accessO のリンクを最大2件
保存先: tests/fixtures/odds_candidates/<取得日時>/ (テスト用候補。再配布禁止)
DB・設定ファイルには一切書き込まない。
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # scripts/archive/ に移したため(phase30)
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import odds_fetcher  # noqa: E402
from keiba_ai.odds import build_snapshot  # noqa: E402

UA = "keiba-ai-research/0.1 (personal, non-commercial)"
INTERVAL = 3.0
NETKEIBA_RACES = ["202605040111", "202605040211"]  # 10/3 東京11R(当日発売) / 10/4 毎日王冠(前日発売の確認)
JRA_ODDS_TOP = ("https://www.jra.go.jp/JRADB/accessO.html", "pw15oli00/6D")
MAX_JRA_FOLLOW = 2


def main() -> int:
    import requests

    jst = timezone(timedelta(hours=9))
    stamp = datetime.now(jst).strftime("%Y%m%d_%H%M")
    out = ROOT / "tests" / "fixtures" / "odds_candidates" / stamp
    out.mkdir(parents=True, exist_ok=True)
    summary: dict = {"captured_at": datetime.now(jst).isoformat(timespec="seconds"), "netkeiba": [], "jra": []}

    for race_id in NETKEIBA_RACES:
        time.sleep(INTERVAL)
        url = odds_fetcher.NETKEIBA_ODDS_URL.format(race_id=race_id)
        try:
            rendered = odds_fetcher._render_with_playwright(url, UA, 5.0, 20000)
        except Exception as exc:  # noqa: BLE001
            summary["netkeiba"].append({"race_id": race_id, "error": repr(exc)})
            continue
        (out / f"netkeiba_{race_id}.html").write_text(rendered.html, encoding="utf-8")
        snap = build_snapshot(race_id, rendered.html, rendered.api_status, url, summary["captured_at"])
        summary["netkeiba"].append({
            "race_id": race_id, "http_status": rendered.http_status, "api_status": rendered.api_status,
            "mapped_status": snap.status.value, "reason": snap.reason,
            "win_quotes": sum(1 for q in snap.quotes if q.bet_type == "win"),
            "has_forecast_label": "予想オッズ" in rendered.html,
            "sample": [(q.horse_name, q.odds_low, q.odds_high, q.bet_type) for q in snap.quotes[:4]],
        })

    session = requests.Session()
    headers = {"User-Agent": UA}
    time.sleep(INTERVAL)
    try:
        r = session.post(JRA_ODDS_TOP[0], data={"cname": JRA_ODDS_TOP[1]}, headers=headers, timeout=15)
        r.encoding = r.apparent_encoding
        (out / "jra_odds_top.html").write_text(r.text, encoding="utf-8")
        links = list(dict.fromkeys(re.findall(r"doAction\('(/JRADB/accessO\.html)',\s*'([^']+)'\)", r.text)))
        summary["jra"].append({"page": "odds_top", "status": r.status_code, "links": links[:20],
                               "unpublished": "未発表" in r.text})
        for path, cname in [link for link in links if link[1] != JRA_ODDS_TOP[1]][:MAX_JRA_FOLLOW]:
            time.sleep(INTERVAL)
            r2 = session.post("https://www.jra.go.jp" + path, data={"cname": cname}, headers=headers, timeout=15)
            r2.encoding = r2.apparent_encoding
            safe = re.sub(r"[^0-9A-Za-z]", "_", cname)
            (out / f"jra_{safe}.html").write_text(r2.text, encoding="utf-8")
            summary["jra"].append({"page": cname, "status": r2.status_code, "length": len(r2.text)})
    except Exception as exc:  # noqa: BLE001
        summary["jra"].append({"error": repr(exc)})

    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
