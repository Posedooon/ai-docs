"""期待値ページの「戻り(見込み)」の帯ごとに、過去の実際の回収率(読むだけ)。
中央: 表示した発走前の予想(auto の最後)の勝率・3着内率と、その時のオッズ(単勝 = odds_json、複勝の下限 = 10 分前の JRA 公式)。
地方: サイトと同じ表示の確率(site_nar._load)と、発走 60 分前〜発走の最後の出馬表の単勝(site_signals.nar_live_odds)。
直す係数は同じ記録から作る(内側の値なので、実際より少し良く出る側)。"""
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import site_ev as ev  # noqa: E402

CFG = ev.load_config()
EV_BANDS = [(0, 60), (60, 80), (80, 100), (100, 130), (130, 200), (200, 10**9)]


def ev_band(x):
    for lo, hi in EV_BANDS:
        if lo <= x < hi:
            return f"{lo}〜{hi if hi < 10**9 else ''}円"


def ro(name):
    return sqlite3.connect(f"file:{(ROOT / name).as_posix()}?mode=ro", uri=True)


# ---- 中央 ----
conn = ro("keiba.db")
odb = ro("keiba_odds.db")
preds = {}
for rid, at, pj, oj in conn.execute("SELECT race_id, predicted_at, probs_json, odds_json FROM predictions WHERE model_kind='a1:general'"
                                    " AND pre_race_flag='auto' AND odds_json IS NOT NULL ORDER BY predicted_at"):
    preds[rid] = (at, json.loads(pj), json.loads(oj))  # 最後の版
jra_races = []
for rid, (at, probs, odds) in preds.items():
    ents = {h: (n, f, o) for h, n, f, o in conn.execute("SELECT horse_id, horse_number, finish_position, win_odds FROM entries WHERE race_id=?", (rid,))}
    pays = {(b, str(int(c))): y for b, c, y in conn.execute("SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (rid,)) if str(c).isdigit()}
    if not pays or not any(v[1] for v in ents.values()):
        continue
    pl = {int(n): float(lo) for n, lo in odb.execute("SELECT horse_number, odds_low FROM odds_capture_quotes WHERE race_id=? AND bet_type='place'"
                                                     " AND odds_low IS NOT NULL", (rid,)) if n is not None}
    horses, finish = [], {}
    for hid, v in probs.items():
        e = ents.get(hid)
        if not e or e[0] is None or (e[1] is None and e[2] is None):
            continue
        horses.append({"key": hid, "num": e[0], "name": v.get("name"), "win": v.get("win"), "top3": v.get("top3"),
                       "win_odds": odds.get(v.get("name")), "place_low": pl.get(e[0])})
        finish[e[0]] = e[1]
    if horses:
        jra_races.append(("jra", horses, finish, pays))

# ---- 地方 ----
import site_nar  # noqa: E402
import site_signals  # noqa: E402
site_nar._RESULT_MEMO = {}
rows, nconn = site_nar._load(ROOT / "keiba_nar.db")
nar_races = []
for r in rows:
    if r["status"] not in ("ok", "ok_stale") or r.get("post_hoc"):
        continue
    res = site_nar.race_result(nconn, r["race_id"], r["race_date"], "2026-11-08")
    if not (res and not res["cancelled"] and res.get("full") and res["source"] == "official"):
        continue
    odds, _at = site_signals.nar_live_odds(nconn, r["race_id"], r.get("post_time"))
    if not odds:
        continue
    pays = defaultdict(int)
    for bt, combo, y, _n in res.get("pays") or []:
        if str(combo).isdigit():
            pays[(bt, str(int(combo)))] += y or 0
    act = [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]
    horses = [{"key": h["horse_number"], "num": h["horse_number"], "name": h.get("horse_name"), "win": h.get("win"), "top3": h.get("top3"),
               "win_odds": odds.get(h["horse_number"]), "place_low": None} for h in act]
    nar_races.append(("nar", horses, res.get("finish") or {}, dict(pays)))

# ---- 係数(同じ記録から) ----
recs = []
for region, horses, finish, pays in jra_races + nar_races:
    recs += ev.records_from_race(region, horses, finish, pays)
factors = ev.calib_factors(ev.hit_tables(recs, CFG), CFG)

# ---- 戻りの帯ごとの実際 ----
acc = defaultdict(lambda: [0, 0, 0, 0])  # 頭数・当たり・払戻・30 倍以上
for region, horses, finish, pays in jra_races + nar_races:
    for row in ev.ev_rows(region, horses, factors, CFG):
        fin = finish.get(row["num"])
        if row["win_ev"] is not None:
            a = acc[(region, "単勝", ev_band(row["win_ev"]))]
            a[0] += 1
            a[1] += fin == 1
            a[2] += ev.pay_of(pays, "単勝", row["num"]) if fin == 1 else 0
            a[3] += (row["win_odds"] or 0) >= 30
        if row["place_ev"] is not None:
            a = acc[(region, "複勝", ev_band(row["place_ev"]))]
            a[0] += 1
            a[1] += fin is not None and fin <= 3
            a[2] += ev.pay_of(pays, "複勝", row["num"]) if (fin is not None and fin <= 3) else 0
            a[3] += (row["place_low"] or 0) >= 5
print(f"中央 {len(jra_races)} レース・地方 {len(nar_races)} レース")
for region in ("jra", "nar"):
    for bet in ("単勝", "複勝"):
        lines = [(b, acc[(region, bet, f'{lo}〜{hi if hi < 10**9 else ""}円')]) for lo, hi in EV_BANDS
                 for b in [f'{lo}〜{hi if hi < 10**9 else ""}円']]
        if not any(a[0] for _, a in lines):
            continue
        print(f"== {region} {bet}")
        for b, a in lines:
            if a[0]:
                print(f"  戻り {b:10s} 頭数 {a[0]:5d} 当たり {a[1]:4d}({a[1] / a[0]:.1%}) 実際の回収率 {a[2] / (a[0] * 100):6.1%}"
                      f"  {'30倍以上' if bet == '単勝' else '下限5倍以上'}の割合 {a[3] / a[0]:.0%}")
