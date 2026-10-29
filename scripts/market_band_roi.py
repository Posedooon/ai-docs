"""phase145: 人気帯ごとの市場の平均の回収率(「土台」)の表 config/market_band_roi.json を作る。表示の参考だけ。

- 中央 keiba_hist.db 2020-01〜2023-09、地方 keiba_nar.db 2024-01〜2026-06(phase116 と同じ開発期間。2026-07〜09 は使わない)。
  ばんえい(場 65)は除く。人気 = 確定の人気(entries.popularity)、払戻 = 確定の配当。1 点 100 円。
- 除外: 出走(着順・オッズ・人気のある馬)5 頭未満、1 ÷ オッズの和 < 1.05、単勝か複勝の払戻の行が無い(roi_issues_2026-10-28 と同じ)。
- 区間は開催日のまとまりの 95%(デルタ法)。物差し: 1 番人気の複勝、1・2 番人気のワイド 1 点(同じ人気は馬番の小さい順)。
- phase157: S1(抜けた馬 = 1 番人気の確定単勝 < 1.5)のレースの土台: 馬単 抜けた馬 → 2・3・4 番人気 3 点(馬単の払戻の行が無い・4 頭未満は外す)、
  抜けた馬の複勝 1 点。窓・除外は他の行と同じ(地方は芝も含むので phase156 のダートだけの値とわずかにずれ得る)。
- DB は読み取り専用。常駐が書き込む地方の DB は月ごとの短い問い合わせに分ける。

使い方: uv run python scripts/market_band_roi.py [--out config/market_band_roi.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import time
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "config" / "market_band_roi.json"
LIMITS = {"jra": "2023-09-30", "nar": "2026-06-30"}  # 中央は 2024 を開けない(phase131 D 用)・2025 は使い切り・2026-01〜09 は取り置き。地方は db_window_nar.NAR_LIMIT
BANDS = (("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4-5", 4, 5), ("6-9", 6, 9), ("10+", 10, 99))
REGIONS = {
    "jra": {"db": ROOT / "keiba_hist.db", "from": "2020-01-01", "to": "2023-09-30", "skip_tracks": ()},
    "nar": {"db": ROOT / "keiba_nar.db", "from": "2024-01-01", "to": "2026-06-30", "skip_tracks": ("65",)},
}
MIN_STARTERS = 5
MIN_OVERROUND = 1.05
S1_ODDS = 1.5  # 抜けた馬 = 1 番人気の確定単勝がこれ未満(phase156 と同じ値)
S1_RIVALS = 3  # 相手 = 2・3・4 番人気


def band_of(pop: int | None) -> str | None:
    if pop is None:
        return None
    return next((lab for lab, lo, hi in BANDS if lo <= pop <= hi), None)


def months(d0: str, d1: str):
    """[(月の初日, 月の末日)] を d0〜d1 の範囲で。"""
    y, m = int(d0[:4]), int(d0[5:7])
    while f"{y:04d}-{m:02d}-01" <= d1:
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        last = date.fromordinal(date(ny, nm, 1).toordinal() - 1).isoformat()
        yield max(d0, f"{y:04d}-{m:02d}-01"), min(d1, last)
        y, m = ny, nm


def race_contrib(rows: list[tuple], pay: dict) -> dict | None:
    """1 レース分。rows = [(馬番, 着順, 単勝オッズ, 人気)]、pay = {券種: {組番: 払戻}}。対象外なら None。
    返り値 {"bands": {帯: [点数, 単勝の払戻, 単勝の的中, 複勝の払戻, 複勝の的中]}, "fav_place": 払戻, "wide12": 払戻 か None,
    "s1_place": 抜けた馬の複勝の払戻 か None(S1 でない), "s1_exacta_234": 馬単 3 点の払戻の合計 か None(S1 でない・馬単なし・4 頭未満)}。"""
    st = [r for r in rows if r[1] is not None and r[1] > 0 and r[2] and r[2] > 0 and r[3] is not None and 0 < r[3] < 99]
    if len(st) < MIN_STARTERS or sum(1.0 / r[2] for r in st) < MIN_OVERROUND:
        return None
    if "単勝" not in pay or "複勝" not in pay:
        return None
    bands: dict[str, list[int]] = {}
    for hn, _fp, _o, pop in st:
        v = bands.setdefault(band_of(pop), [0, 0, 0, 0, 0])
        w, p = pay["単勝"].get(str(hn), 0) or 0, pay["複勝"].get(str(hn), 0) or 0
        v[0] += 1
        v[1] += w
        v[2] += int(w > 0)
        v[3] += p
        v[4] += int(p > 0)
    st.sort(key=lambda r: (r[3], r[0]))
    a, b = st[0][0], st[1][0]
    wide = pay.get("ワイド")
    s1_place = s1_ex = None
    if st[0][2] < S1_ODDS:  # phase157: 抜けた馬
        s1_place = pay["複勝"].get(str(a), 0) or 0
        ex = pay.get("馬単")
        if ex is not None and len(st) >= 1 + S1_RIVALS:
            s1_ex = sum(ex.get(f"{a}-{s[0]}", 0) or 0 for s in st[1:1 + S1_RIVALS])
    return {"bands": bands, "fav_place": pay["複勝"].get(str(a), 0) or 0,
            "wide12": None if wide is None else (wide.get("-".join(str(x) for x in sorted((a, b))), 0) or 0),
            "s1_place": s1_place, "s1_exacta_234": s1_ex}


def summarize(by_day: dict) -> dict:
    """by_day = {日付: [購入, 払戻, 点数, 的中]} → {n, hit_rate, roi, lo, hi}(開催日のまとまりの 95%)。"""
    S = sum(v[0] for v in by_day.values())
    P = sum(v[1] for v in by_day.values())
    if not S:
        return {"n": 0, "hit_rate": None, "roi": None, "lo": None, "hi": None}
    r = P / S
    k = len(by_day)
    se = math.sqrt(sum((v[1] - r * v[0]) ** 2 for v in by_day.values()) * k / (k - 1)) / S if k > 1 else float("nan")
    pts = sum(v[2] for v in by_day.values())
    hits = sum(v[3] for v in by_day.values())
    return {"n": pts, "hit_rate": round(hits / pts, 4), "roi": round(r, 4), "lo": round(r - 1.96 * se, 4), "hi": round(r + 1.96 * se, 4)}


def check_window(region: str, cfg: dict) -> None:
    """期間の守り(research_policy 14.7)。上限より後を読む設定なら止める。"""
    if cfg["to"] > LIMITS[region]:
        raise SystemExit(f"{region}: 期間の終わり {cfg['to']} が上限 {LIMITS[region]} より後(取り置き・使い切り・Forward を読まない)")


def tally(cfg: dict, pause: float = 0.2) -> dict:
    conn = sqlite3.connect(f"file:{Path(cfg['db']).as_posix()}?mode=ro", uri=True, timeout=5)
    cell = lambda: defaultdict(lambda: [0, 0, 0, 0])  # noqa: E731  日付 → [購入, 払戻, 点数, 的中]
    win, place = defaultdict(cell), defaultdict(cell)
    mk = {"fav_place": cell(), "wide12": cell(), "s1_place": cell(), "s1_exacta_234": cell()}
    s1_races = 0
    used = skipped = 0
    max_date = None
    skip = tuple(cfg["skip_tracks"])
    for d0, d1 in months(cfg["from"], cfg["to"]):
        q = "SELECT race_id, date FROM races WHERE date BETWEEN ? AND ?" + (f" AND track_code NOT IN ({','.join('?' * len(skip))})" if skip else "")
        races = dict(conn.execute(q, (d0, d1, *skip)).fetchall())
        if not races:
            continue
        ent = defaultdict(list)
        for rid, hn, fp, wo, pop in conn.execute(
                "SELECT e.race_id, e.horse_number, e.finish_position, e.win_odds, e.popularity FROM entries e"
                " JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?", (d0, d1)):
            if rid in races:
                ent[rid].append((hn, fp, wo, pop))
        pay = defaultdict(lambda: defaultdict(dict))
        for rid, bt, comb, yen in conn.execute(
                "SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id"
                " WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ('単勝', '複勝', 'ワイド', '馬単')", (d0, d1)):
            if rid in races:
                pay[rid][bt][comb] = (pay[rid][bt].get(comb, 0) or 0) + (yen or 0)  # 同着は足す
        for rid, rows in ent.items():
            c = race_contrib(rows, pay.get(rid, {}))
            if c is None:
                skipped += 1
                continue
            used += 1
            d = races[rid]
            max_date = max(max_date or d, d)
            for b, (n, wy, wh, py, ph) in c["bands"].items():
                for tab, yen, hit in ((win, wy, wh), (place, py, ph)):
                    v = tab[b][d]
                    v[0] += 100 * n
                    v[1] += yen
                    v[2] += n
                    v[3] += hit
            s1_races += int(c["s1_place"] is not None)
            for key, pts in (("fav_place", 1), ("wide12", 1), ("s1_place", 1), ("s1_exacta_234", S1_RIVALS)):
                if c[key] is not None:
                    v = mk[key][d]
                    v[0] += 100 * pts
                    v[1] += c[key]
                    v[2] += pts
                    v[3] += int(c[key] > 0)
        time.sleep(pause)
    conn.close()
    return {"period": {"from": cfg["from"], "to": cfg["to"], "max_date": max_date}, "races_used": used, "races_skipped": skipped,
            "win": {b: summarize(win[b]) for b, _lo, _hi in BANDS}, "place": {b: summarize(place[b]) for b, _lo, _hi in BANDS},
            "fav_place": summarize(mk["fav_place"]), "wide12": summarize(mk["wide12"]),
            "s1": {"odds_lt": S1_ODDS, "races": s1_races, "place": summarize(mk["s1_place"]), "exacta_234": summarize(mk["s1_exacta_234"])}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="人気帯ごとの市場の平均の回収率の表(phase145)")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args(argv)
    t0 = time.time()
    out = {"phase": "phase145+157", "made_at": datetime.now().isoformat(timespec="seconds"),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
           "definition": {"popularity": "確定の人気(entries.popularity)", "odds": "確定オッズ・確定の配当", "unit_yen": 100,
                          "bands": [b for b, _lo, _hi in BANDS],
                          "exclude": f"出走 {MIN_STARTERS} 頭未満・1/オッズの和 < {MIN_OVERROUND}・単勝か複勝の払戻なし",
                          "fav_place": "1 番人気の複勝 1 点", "wide12": "1・2 番人気のワイド 1 点(同じ人気は馬番の小さい順)",
                          "s1": f"抜けた馬 = 1 番人気の確定単勝 < {S1_ODDS} のレース(phase157)。exacta_234 = 馬単 抜けた馬 → 2・3・4 番人気 3 点"
                                f"(馬単の払戻の行が無い・{1 + S1_RIVALS} 頭未満は外す)、place = 抜けた馬の複勝 1 点",
                          "ci": "開催日のまとまりの 95%(デルタ法)", "note": "市場の平均。買い目の回収率でも見込みでもない"},
           "regions": {}}
    for region, cfg in REGIONS.items():
        check_window(region, cfg)
        r = tally(cfg)
        if (r["period"]["max_date"] or "") > LIMITS[region]:  # 読んだ最大の日付でも確かめる
            raise SystemExit(f"{region}: 上限より後の日付 {r['period']['max_date']} を読んだ")
        out["regions"][region] = {"db": Path(cfg["db"]).name, "skip_tracks": list(cfg["skip_tracks"]), **r}
    out["seconds"] = round(time.time() - t0, 1)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for region, r in out["regions"].items():
        print(region, r["period"], "used", r["races_used"], "skipped", r["races_skipped"])
        for kind in ("win", "place"):
            print(" ", kind, " ".join(f"{b}:{v['roi']}" for b, v in r[kind].items()))
        print("  fav_place", r["fav_place"]["roi"], "wide12", r["wide12"]["roi"])
        print("  s1 races", r["s1"]["races"], "place", r["s1"]["place"]["roi"], "exacta_234", r["s1"]["exacta_234"]["roi"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
