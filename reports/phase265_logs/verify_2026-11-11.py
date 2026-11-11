"""phase265 の検証 3・4(読むだけ。DB は mode=ro、ネットワークなし)。

3: 保存済みの出馬表(2026 日本ダービー)で、(a) 直した後の予想2 と、(b) 出馬表の騎手名を DB の同じレースの名前に
   置き換えて作った予想2 が、勝率まで同じか。
4: そろえた名前が DB の同じレースの名前と一致するか(上の出馬表と、page_cache に残る出馬表のページ)。

使い方: uv run python reports/phase265_logs/verify_2026-11-11.py 出力.md
"""
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import cli, parser  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402
from keiba_ai.jockey_names import db_jockey_name  # noqa: E402
from keiba_ai.model_v2 import load_artifact  # noqa: E402

RID, AS_OF = "202605021211", "2026-05-31"
out: list[str] = []


def say(s: str = "") -> None:
    out.append(s)


class _Fetcher:
    def __init__(self, html):
        self.html = html

    def get(self, url):
        return type("R", (), {"text": self.html})()


conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True, timeout=5)
html = (ROOT / "tests" / "fixtures" / "regression" / f"shutuba_{RID}.html").read_text(encoding="utf-8")
art = replace(load_artifact(), adopted=True)


def run():
    _res, pred = cli.predict_race(RID, _Fetcher(html), TwoStageCache(sqlite3.connect(":memory:")), conn,
                                  auto_fetch_odds=False, as_of=AS_OF, model_v2=art)
    return _res, pred


# --- 検証 4(日本ダービーの出馬表)---
db_by_horse = dict(conn.execute("SELECT horse_id, jockey_name FROM entries WHERE race_id=?", (RID,)).fetchall())
res_a, pred_a = run()
say(f"# phase265 検証 3・4({RID} = 2026 日本ダービー、as_of {AS_OF})")
say()
say("## 検証 4: そろえた名前と DB の同じレースの名前")
say("| 馬番 | 出馬表の名前 | そろえた名前 | DB の名前 | 一致 |")
say("|---|---|---|---|---|")
ok = n = 0
for e in res_a["entries"]:
    d = db_by_horse.get(e.get("horse_id"))
    if d is None:
        continue
    fixed = db_jockey_name(e.get("jockey_name"))
    n += 1
    ok += fixed == d
    say(f"| {e.get('horse_number')} | {e.get('jockey_name')} | {fixed} | {d} | {'○' if fixed == d else '×'} |")
say(f"\n一致 {ok}/{n}(出馬表のままだと {sum(e.get('jockey_name') == db_by_horse.get(e.get('horse_id')) for e in res_a['entries'] if e.get('horse_id') in db_by_horse)}/{n})")

# --- 検証 3 ---
say("\n## 検証 3: 直した後の予想2 と、DB の名前に置き換えて作った予想2")
orig = cli.calc_entries
cli.calc_entries = lambda entries: [dict(e, jockey_name=db_by_horse.get(e.get("horse_id"), e.get("jockey_name"))) for e in entries]
try:
    _res_b, pred_b = run()
finally:
    cli.calc_entries = orig
wa, wb = pred_a.finish.win, pred_b.finish.win
diff = max(abs(wa[k] - wb[k]) for k in wa)
say(f"- 頭数 {len(wa)}、勝率の差の最大 {diff:.3e}、キーが同じ {set(wa) == set(wb)}")
say(f"- 連対率の差の最大 {max(abs(pred_a.finish.top2[k] - pred_b.finish.top2[k]) for k in wa):.3e}、"
    f"3着内率の差の最大 {max(abs(pred_a.finish.top3[k] - pred_b.finish.top3[k]) for k in wa):.3e}")
say(f"- 見張りの知らせ(名前の書き方): {[x for x in pred_a.notices if '名前の書き方' in x]}")

# --- 検証 4(page_cache に残る出馬表のページ)---
say("\n## 検証 4: page_cache に残る出馬表のページ")
tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
for t in [x for x in tables if "cache" in x.lower() or "page" in x.lower()]:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
    urlcol = next((c for c in cols if "url" in c.lower() or "key" in c.lower()), cols[0])
    bodycol = next((c for c in cols if c.lower() in ("html", "body", "content", "text")), None)
    if not bodycol:
        continue
    for (u,) in conn.execute(f"SELECT {urlcol} FROM {t} WHERE {urlcol} LIKE '%shutuba%'").fetchall():
        body = conn.execute(f"SELECT {bodycol} FROM {t} WHERE {urlcol}=?", (u,)).fetchone()[0]
        if isinstance(body, bytes):
            body = body.decode("utf-8", "replace")
        rid = u.split("race_id=")[-1][:12]
        try:
            parsed = parser.parse_shutuba(body, rid)
        except Exception as ex:  # noqa: BLE001
            say(f"- {rid}: parse 失敗 {ex}")
            continue
        dbrows = dict(conn.execute("SELECT horse_id, jockey_name FROM entries WHERE race_id=?", (rid,)).fetchall())
        rows = [(e.get("jockey_name"), db_jockey_name(e.get("jockey_name")), dbrows[e["horse_id"]])
                for e in parsed.get("entries", []) if e.get("horse_id") in dbrows]
        bad = [r for r in rows if r[1] != r[2]]
        say(f"- {rid}({t}): そろえた名前の一致 {len(rows) - len(bad)}/{len(rows)}、出馬表のままの一致 {sum(r[0] == r[2] for r in rows)}/{len(rows)}、合わない {bad}")

text = "\n".join(out) + "\n"
if len(sys.argv) > 1:
    Path(sys.argv[1]).write_text(text, encoding="utf-8", newline="\n")
sys.stdout.reconfigure(encoding="utf-8")
print(text)
