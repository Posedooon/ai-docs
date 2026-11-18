"""phase314 の作り直しの前の、件数だけの確かめ 2 つ(設計 8.5 の「数える 1・2」。2026-11-19)。結果(着順・払戻)は読まない。
読み込みの期間(phase314_refit.py の LOAD_START〜FIT_END = 2020-01-01〜2023-12-31)のレースを、db_window と同じ分け方
(keiba_hist.db = h、keiba.db = m。m は h にある race_id を除く)で数える。読む列は race_id・date・track_code・jockey_name だけ。
  1. 騎手名: DB の書き方にそろえる(jockey_names.db_jockey_name)と替わる entries の行の数(DB ごと)。
     0 でなければ、修正方式だけ騎手の成績が引けず、基準値と β がずれる(作り直しは引くときだけ名前をそろえ、貯めるときはそのまま)。
  2. 場: レース数を場コードごとに(DB ごと)。中央の 10 場(01〜10)の外が混ざっていないか。
使い方: uv run python reports/phase314_logs/count_check.py(出力は同じフォルダの count_check.json)"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

import db_window  # noqa: E402
import phase314_refit as rf  # noqa: E402
from keiba_ai.jockey_names import db_jockey_name  # noqa: E402

CENTRAL = {f"{i:02d}" for i in range(1, 11)}


def main() -> dict:
    start, end = rf.LOAD_START, rf.FIT_END
    y0, y1 = db_window._year_bounds(start, end)
    conn = db_window.attach()
    for sql in db_window.SELECT_WIN:
        conn.execute(sql, {"y0": y0, "y1": y1, "s": start, "e": end})
    out = {"period": [start, end], "db": {}}
    for src in ("h", "m"):
        names = Counter(n for (n,) in conn.execute(
            f"SELECT e.jockey_name FROM _win w JOIN {src}.entries e ON e.race_id = w.race_id WHERE w.src = ?", (src,)))
        changed = {n: db_jockey_name(n) for n in names if n is not None and db_jockey_name(n) != n}
        tracks = {str(t): c for t, c in conn.execute(
            f"SELECT r.track_code, COUNT(*) FROM _win w JOIN {src}.races r ON r.race_id = w.race_id WHERE w.src = ? "
            "GROUP BY 1 ORDER BY 1", (src,))}
        span = conn.execute(f"SELECT min(r.date), max(r.date) FROM _win w JOIN {src}.races r ON r.race_id = w.race_id "
                            "WHERE w.src = ?", (src,)).fetchone()
        out["db"]["keiba_hist.db" if src == "h" else "keiba.db"] = {
            "dates": list(span), "races": sum(tracks.values()), "entries": sum(names.values()),
            "jockey_null_rows": names.get(None, 0),
            "jockey_changed_rows": sum(names[n] for n in changed), "jockey_changed_names": len(changed),
            "jockey_changed_examples": dict(sorted(changed.items())[:10]),
            "tracks": tracks, "tracks_outside_central": {t: c for t, c in tracks.items() if t not in CENTRAL}}
    conn.close()
    (Path(__file__).parent / "count_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=1))
