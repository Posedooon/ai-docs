"""重賞の傾向のタグの事後の確認(phase82 5.2)。記述だけ・検定なし。

- 対象: keiba_graded.db の 2006〜2019 の平地重賞。各レースの傾向は、そのレースより前の回(2000〜)だけから作る(サイトと同じ graded_trends)。
- 2020 以降(研究の期間・取り置き・Forward)は読まない。
- 比べ方: タグの付いた馬の 3 着内率と単勝の回収率を、同じ人気の帯の全体の率と比べる(市場がすでに織り込んでいるかを見る)。
出力: reports/phase82_walkforward.json
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_trends as gt  # noqa: E402

FROM, TO = "2006-01-01", "2019-12-31"
OUT = ROOT / "reports" / "phase82_walkforward.json"
BANDS = ((1, 1, "1番人気"), (2, 3, "2〜3番人気"), (4, 6, "4〜6番人気"), (7, 9, "7〜9番人気"), (10, 99, "10番人気以下"))


def band(pop) -> str | None:
    return next((b for lo, hi, b in BANDS if pop and lo <= pop <= hi), None)


def collect(g: sqlite3.Connection) -> list[dict]:
    idx = gt.Index([], None, {}, g)
    rows = []
    for rid, d, name, surface, dist in g.execute(
            "select race_id, date, race_name, surface, distance_m from graded_races where status='ok' and date between ? and ? order by date",
            (FROM, TO)):
        info = idx.info(name, d, rid[4:6], surface, dist)
        if info is None or not info.runs:
            continue
        ents = [e for e in idx.entries.get(rid, []) if e[3]]
        hits = idx.hits(info, [(h, pp, j) for h, pp, j, _f, _p in ents], d, surface, dist)
        odds = dict(g.execute("select horse_id, win_odds from graded_entries where race_id=?", (rid,)).fetchall())
        for hid, _pp, _j, fin, pop in ents:
            ts = hits.get(hid, [])
            rows.append({"rid": rid, "n_runs": len(info.runs), "band": band(pop), "top3": fin <= 3, "win": fin == 1,
                         "odds": odds.get(hid) or 0.0, "up": [t.factor for t in ts if t.kind == "多"],
                         "down": [t.factor for t in ts if t.kind == "少"]})
    return rows


def summarize(rows: list[dict]) -> dict:
    base = defaultdict(lambda: [0, 0, 0.0])  # 帯 -> [頭数, 3着内, 単勝の払い戻し]
    for r in rows:
        if r["band"]:
            b = base[r["band"]]
            b[0] += 1
            b[1] += r["top3"]
            b[2] += r["odds"] if r["win"] else 0.0
    rate = {k: v[1] / v[0] for k, v in base.items()}

    def group(sel) -> dict:
        n = top3 = 0
        exp = pay = 0.0
        for r in rows:
            if r["band"] and sel(r):
                n += 1
                top3 += r["top3"]
                exp += rate[r["band"]]
                pay += r["odds"] if r["win"] else 0.0
        return {"n": n, "top3": top3, "top3_rate": round(top3 / n, 4) if n else None,
                "expected_by_band": round(exp / n, 4) if n else None, "diff_pt": round((top3 - exp) / n * 100, 2) if n else None,
                "win_return": round(pay / n, 3) if n else None}

    out = {"bands": {k: {"n": v[0], "top3_rate": round(v[1] / v[0], 4), "win_return": round(v[2] / v[0], 3)} for k, v in base.items()},
           "up_only": group(lambda r: r["up"] and not r["down"]), "down_only": group(lambda r: r["down"] and not r["up"]),
           "both": group(lambda r: r["up"] and r["down"]), "none": group(lambda r: not r["up"] and not r["down"]),
           "up2plus": group(lambda r: len(r["up"]) >= 2 and not r["down"])}
    out["by_factor"] = {f: {"up": group(lambda r, f=f: f in r["up"]), "down": group(lambda r, f=f: f in r["down"])}
                        for f, _ in gt.FACTORS}
    out["by_band_up"] = {b: group(lambda r, b=b: r["band"] == b and r["up"] and not r["down"]) for _lo, _hi, b in BANDS}
    out["by_band_down"] = {b: group(lambda r, b=b: r["band"] == b and r["down"] and not r["up"]) for _lo, _hi, b in BANDS}
    out["many_runs_up"] = group(lambda r: r["n_runs"] >= 10 and r["up"] and not r["down"])
    out["many_runs_down"] = group(lambda r: r["n_runs"] >= 10 and r["down"] and not r["up"])
    return out


def main() -> int:
    g = sqlite3.connect(f"file:{(ROOT / 'keiba_graded.db').as_posix()}?mode=ro", uri=True)
    rows = collect(g)
    res = {"period": [FROM, TO], "races": len({r["rid"] for r in rows}), "horses": len(rows), **summarize(rows)}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
