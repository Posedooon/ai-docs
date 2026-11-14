"""中央の騎手の札の値を作る(phase281、設計 reports/phase281_central_jockey_track_design.md)。表示だけ。

- 場 × 騎手(jockey_id)の 3着内の「実際 − 見込み」を縮め、±1.0pt を越える組を config/central_jockey_track.json に書く。
- 窓は 2020-01-01〜2025-12-31 の芝・ダート(keiba_jv.db、読み取り専用)。2026-01 以降は読まない(取り置き)。
- 使い方: uv run python scripts/central_jockey_track.py build
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JV_DB = ROOT / "keiba_jv.db"
CONFIG = ROOT / "config" / "central_jockey_track.json"
WINDOW = ("2020-01-01", "2025-12-31")
SPLIT = "2023-01-01"  # 校正: これより前で選び、後で見る
SURFACES = ("芝", "ダート")
POP_CAP = 16  # これ以下の人気はまとめる
MIN_CELL = 100  # ばらつき(τ)の見積もりに使う組の騎乗数(札の下限ではない)
TAG_TH = 0.010  # 縮めた 3着内の差がこれ以上(以下)で札
NO_START = "2099-01-01"
TRACK = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}

# 行 = (date, track_code, surface, jockey_id, jockey_name, finish_position, popularity)


def usable(rows, window=WINDOW):
    """窓の中の芝・ダートで、騎手の番号と人気のある行だけ。"""
    return [r for r in rows if window[0] <= r[0] <= window[1] and r[2] in SURFACES and r[3] and r[6]]


def cells(rows) -> dict:
    """{(場, 騎手の番号): {"n", "ex"(3着内の実際 − 見込み、1 騎乗あたり), "se", "name"}}。見込みは同じ場・同じ人気の全騎手。"""
    base = defaultdict(lambda: [0, 0])
    for d, tc, sf, jid, jn, fp, pop in rows:
        b = base[(tc, min(pop, POP_CAP))]
        b[0] += 1
        b[1] += fp is not None and 1 <= fp <= 3
    g = defaultdict(lambda: [0, 0.0, 0.0, ""])
    for d, tc, sf, jid, jn, fp, pop in sorted(rows, key=lambda r: r[0]):
        b = base[(tc, min(pop, POP_CAP))]
        p = b[1] / b[0]
        x = g[(tc, jid)]
        x[0] += 1
        x[1] += (fp is not None and 1 <= fp <= 3) - p
        x[2] += p * (1 - p)
        x[3] = jn or x[3]  # 一番新しい名前
    return {k: {"n": n, "ex": s / n, "se": math.sqrt(v) / n, "name": nm} for k, (n, s, v, nm) in g.items()}


def shrink(cs: dict) -> tuple[float, dict]:
    """(τ, {組: 縮めた差})。τ = 100 騎乗以上の組の「差の分散 − 誤差の分散の平均」。騎乗の少ない組ほど 0 に寄る。"""
    big = [c for c in cs.values() if c["n"] >= MIN_CELL]
    if not big:
        return 0.0, {k: 0.0 for k in cs}
    m = sum(c["ex"] for c in big) / len(big)
    tau = max(sum((c["ex"] - m) ** 2 for c in big) / len(big) - sum(c["se"] ** 2 for c in big) / len(big), 1e-6)
    return tau, {k: c["ex"] * tau / (tau + c["se"] ** 2) if c["se"] > 0 else 0.0 for k, c in cs.items()}


def tagged(cs: dict, eb: dict) -> dict:
    """{場: {騎手の番号: {"sign", "name", "n", "eb_pt"}}}。騎乗数の下限は無い。"""
    out: dict = {}
    for (tc, jid), v in eb.items():
        if abs(v) >= TAG_TH:
            out.setdefault(tc, {})[jid] = {"sign": 1 if v > 0 else -1, "name": cs[(tc, jid)]["name"], "n": cs[(tc, jid)]["n"], "eb_pt": round(v * 100, 2)}
    return out


def half_check(rows) -> dict:
    """校正: 前半だけで選んだ組(下限なし)の、後半の実際。見込みは前半・後半それぞれの中の同じ場・同じ人気。"""
    first = cells([r for r in rows if r[0] < SPLIT])
    _, eb = shrink(first)
    second = cells([r for r in rows if r[0] >= SPLIT])
    out = {}
    for sign, key in ((1, "plus"), (-1, "minus")):
        sel = [k for k, v in eb.items() if sign * v >= TAG_TH and k in second]
        n2 = sum(second[k]["n"] for k in sel)
        if not n2:
            out[key] = {"cells": 0, "rides_second": 0}
            continue
        act = sum(second[k]["ex"] * second[k]["n"] for k in sel) / n2
        se = math.sqrt(sum((second[k]["se"] * second[k]["n"]) ** 2 for k in sel)) / n2
        pred = sum(eb[k] * second[k]["n"] for k in sel) / n2
        out[key] = {"cells": len(sel), "rides_second": n2, "eb_pt": round(pred * 100, 2), "actual_pt": round(act * 100, 2), "ci95_pt": round(2 * se * 100, 2)}
    return out


def load_rows(db: Path = JV_DB) -> list:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return conn.execute(
            "select r.date, r.track_code, r.surface, e.jockey_id, e.jockey_name, e.finish_position, e.popularity "
            "from entries e join races r using(race_id) where r.date between ? and ? and e.win_odds > 0", WINDOW).fetchall()
    finally:
        conn.close()


def build(db: Path = JV_DB, config: Path = CONFIG) -> dict:
    rows = usable(load_rows(db))
    cs = cells(rows)
    tau, eb = shrink(cs)
    tags = tagged(cs, eb)
    old = {}
    if config.exists():
        try:
            old = json.loads(config.read_text(encoding="utf-8"))
        except ValueError:
            old = {}
    flat = [(tc, jid, t) for tc, d in tags.items() for jid, t in d.items()]
    summ = {}
    for sign, key in ((1, "plus"), (-1, "minus")):
        sel = [t for _, _, t in flat if t["sign"] == sign]
        summ[key] = {"cells": len(sel), "ride_share_pct": round(sum(t["n"] for t in sel) / len(rows) * 100, 1), "min_rides": min((t["n"] for t in sel), default=0)}
    cfg = {"version": 1, "enabled": old.get("enabled", True), "start": old.get("start", NO_START),
           "window": list(WINDOW), "rows": len(rows), "max_date_read": max(r[0] for r in rows),
           "tau_sd_pt": round(math.sqrt(tau) * 100, 2), "tag_th_pt": TAG_TH * 100, "summary": summ, "half_check": half_check(rows),
           "tags": {tc: dict(sorted(d.items())) for tc, d in sorted(tags.items())}}
    config.write_text(json.dumps(cfg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return cfg


def main() -> None:
    if sys.argv[1:] != ["build"]:
        print("使い方: central_jockey_track.py build")
        raise SystemExit(2)
    cfg = build()
    print(json.dumps({k: cfg[k] for k in ("start", "rows", "max_date_read", "tau_sd_pt", "summary", "half_check")}, ensure_ascii=False, indent=1))
    for sign, lab in ((1, "+"), (-1, "−")):
        sel = sorted(((t["eb_pt"], TRACK.get(tc, tc), t["name"], t["n"]) for tc, d in cfg["tags"].items() for t in d.values() if t["sign"] == sign), key=lambda x: -sign * x[0])
        print(lab, " / ".join(f"{nm}×{tr} {n}騎乗 {v:+.1f}" for v, tr, nm, n in sel))


if __name__ == "__main__":
    main()
