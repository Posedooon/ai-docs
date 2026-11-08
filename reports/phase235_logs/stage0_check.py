"""phase235 段 0 の突き合わせ(読むだけ・値は出さない)。オッズのページの単勝と、近い時刻の出馬表の単勝が何頭一致するか。"""
import sqlite3
import sys
import zlib
from datetime import datetime
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "src"))
from keiba_ai import odds as ko  # noqa: E402
from keiba_ai import nar_shutuba_extra as ex  # noqa: E402

RID = "202635110801"
FETCHED = datetime.fromisoformat("2026-11-08T11:15:03+09:00")
html = (ROOT / "data" / "rt_probe" / "phase235" / "2026-11-08" / f"{RID}.html").read_text(encoding="utf-8")
quotes, forecast, found = ko.parse_odds_tables(html)
win = {q.horse_number: q.odds_low for q in quotes if q.bet_type == "win" and q.usable}
place = {q.horse_number: (q.odds_low, q.odds_high) for q in quotes if q.bet_type == "place" and q.usable}
print("予想オッズの表示:", forecast, "表:", found, "単勝の頭数:", len(win), "複勝の頭数:", len(place),
      "馬番が読めない行:", sum(1 for q in quotes if q.horse_number is None))
print("複勝 下限<=上限:", all(lo <= hi for lo, hi in place.values()), "下限>=1.0:", all(lo >= 1.0 for lo, _ in place.values()),
      "単勝 >= 複勝の下限:", sum(1 for n in place if n in win and win[n] >= place[n][0]), "/", len(place))
conn = sqlite3.connect(f"file:{(ROOT / 'keiba_nar.db').as_posix()}?mode=ro", uri=True)
rows = conn.execute("SELECT fetched_at, body FROM nar_shutuba WHERE race_id=? ORDER BY fetched_at", (RID,)).fetchall()
post = conn.execute("SELECT post_time FROM nar_predictions WHERE race_id=? LIMIT 1", (RID,)).fetchone()
print("発走:", post[0] if post else None, "出馬表の取得の回数:", len(rows))
for at, body in rows:
    try:
        text = zlib.decompress(body).decode("utf-8", "replace") if isinstance(body, bytes) else body
    except zlib.error:
        text = body.decode("utf-8", "replace")
    p = ex.parse(text)
    sw = {n: v["odds"] for n, v in p.items() if v.get("odds")}
    common = [n for n in win if n in sw]
    same = sum(1 for n in common if abs(win[n] - sw[n]) < 1e-9)
    near = sum(1 for n in common if abs(win[n] - sw[n]) / sw[n] <= 0.10)
    dt = (datetime.fromisoformat(at) - FETCHED).total_seconds() / 60
    print(f"  出馬表 {at[11:19]}(オッズのページとの差 {dt:+.0f} 分): 共通 {len(common)} 頭、完全に同じ {same}、10% 以内 {near}")
fin = conn.execute("SELECT count(*), sum(win_odds is not null) FROM entries WHERE race_id=?", (RID,)).fetchone()
print("結果の取り込み(頭数, 確定の単勝あり):", fin)
