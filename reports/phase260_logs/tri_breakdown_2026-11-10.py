"""結果のページの「中央・表示した予想・全レース・全期間」の 3連単 の内訳(読み取りだけ)。

サイトと同じ関数(build_site.stats_records・site_stats.aggregate)で数え直し、
的中したレースごとの払戻・月ごと・判定ごと・大きい払戻を抜いたときの回収率・レース単位の振れを出す。
keiba.db は mode=ro。何も書き換えない(出力はこのファイルと同じ名前の .txt だけ)。

2026-11-10 に会話の作業フォルダで走らせた道具の写し(phase260 の設計 1 章・台帳 6 章の内訳の行の根拠)。
写すときに ROOT と出力先の 2 行だけ置き場所に合わせた。同じ名前の .txt が 11/10 の出力。
走らせ直すと .txt を上書きする(記録は増えていくので、11/10 の値とは変わる)。
"""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402
import site_stats  # noqa: E402
from keiba_ai.tracking import select_predictions  # noqa: E402

OUT = Path(__file__).with_suffix(".txt")
lines: list[str] = []


def p(*a):
    lines.append(" ".join(str(x) for x in a))


def boot(recs, bt, n=10000, seed=20261110):
    """レース単位の復元抽出で回収率の 95% の幅。"""
    xs = [(r["types"][bt]["stake"], r["types"][bt]["payout"]) for r in recs if r["types"][bt]["status"] == site_stats.OK]
    if not xs:
        return None
    rnd = random.Random(seed)
    m = len(xs)
    out = []
    for _ in range(n):
        s = pay = 0
        for _ in range(m):
            a, b = xs[rnd.randrange(m)]
            s += a
            pay += b
        out.append(pay / s)
    out.sort()
    return out[int(n * 0.025)], out[int(n * 0.5)], out[int(n * 0.975)]


def main() -> int:
    db = ROOT / "keiba.db"
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    today = datetime.now(build_site.JST).date().isoformat()
    kind = "a1:general"
    pre = {r["race_id"]: r for r in select_predictions(conn, kind, None, "pre_race")}
    auto = {r["race_id"]: r for r in select_predictions(conn, kind, None, "auto")}
    bat = {r["race_id"]: r for r in select_predictions(conn, kind, None, "batch")}
    rids = sorted(set(pre) | set(auto) | set(bat))
    posts: dict[str, dict] = {}
    rows = []
    for rid in rids:
        a1 = build_site.pick_shown(pre.get(rid), auto.get(rid), bat.get(rid))
        if a1[0] is None:
            continue
        date = a1[0]["race_date"] or "日付不明"
        if date not in posts:
            posts[date] = build_site.load_post_times(date) if date != "日付不明" else {}
        post_time = posts[date].get(rid)
        res = build_site.results(conn, rid)
        row = {"rid": rid, "date": date, "track": build_site.TRACKS.get(rid[4:6], rid[4:6]), "res": res, "a1": a1,
               "batch_a1": bat.get(rid),
               "post_hoc": bool(a1[1] in ("pre", "auto") and build_site._after(a1[0]["predicted_at"], post_time))}
        st = build_site.stats_records(row, today)
        if "shown" in st:
            rec = st["shown"]
            rec["res"] = res
            rec["probs"] = json.loads(a1[0]["probs_json"])
            rows.append(rec)

    p(f"表示した予想(発走前)の記録: {len(rows)} レース、日付 {min(r['date'] for r in rows)} 〜 {max(r['date'] for r in rows)}")
    agg = site_stats.aggregate(rows)
    p("== 全レース・全期間(サイトの表と同じはず)==")
    for bt in ("単勝", "複勝", "馬連", "3連複", "3連単"):
        a = agg[bt]
        ci = boot(rows, bt)
        p(f"{bt}: 対象 {a['races']} / 点 {a['points']} / 購入 {a['stake']:,} / 払戻 {a['payout']:,} / 回収率 {a['roi']*100:.1f}% / 的中 {a['hits']}"
          f" / レース単位の振れ 95% [{ci[0]*100:.0f}%, {ci[2]*100:.0f}%]")

    bt = "3連単"
    ok = [r for r in rows if r["types"][bt]["status"] == site_stats.OK]
    hits = sorted([r for r in ok if r["types"][bt]["hit"]], key=lambda r: -r["types"][bt]["payout"])
    stake = sum(r["types"][bt]["stake"] for r in ok)
    total = sum(r["types"][bt]["payout"] for r in ok)
    p("")
    p(f"== 3連単 の的中 {len(hits)} レース(払戻の大きい順)==")
    cum = 0
    for i, r in enumerate(hits, 1):
        x = r["types"][bt]
        cum += x["payout"]
        res = r["res"]
        # 1〜3 着の馬の確定の単勝人気(同じレースの単勝オッズの順)
        runners = sorted([v for v in res["by_name"].values() if v["odds"]], key=lambda v: (v["odds"], v["num"] or 99))
        pop = {v["num"]: k + 1 for k, v in enumerate(runners)}
        top3 = sorted([v for v in res["by_name"].values() if v["finish"] in (1, 2, 3)], key=lambda v: v["finish"])
        pops = "-".join(str(pop.get(v["num"], "?")) for v in top3)
        p(f"{i:2d}. {r['date']} {r['track']}{int(r['rid'][10:12])}R 判定 {r['verdict']} 払戻 {x['payout']:,}円"
          f"(1〜3着の人気 {pops})累計 {cum:,}円 = 全払戻の {cum/total*100:.0f}%")
    p("")
    p("== 大きい払戻を上から抜いたときの回収率(購入額はそのまま)==")
    for k in (0, 1, 2, 3, 5):
        rest = total - sum(r["types"][bt]["payout"] for r in hits[:k])
        p(f"上位 {k} 本を抜く: {rest/stake*100:.1f}%")
    pays = sorted(r["types"][bt]["payout"] for r in hits)
    p(f"的中 1 本の払戻: 中央値 {pays[len(pays)//2]:,}円 / 平均 {sum(pays)/len(pays):,.0f}円 / 最大 {pays[-1]:,}円 / 最小 {pays[0]:,}円")

    p("")
    p("== 月ごと・判定ごと(3連単)==")
    groups: dict[str, list] = {}
    for r in ok:
        groups.setdefault("月 " + r["date"][:7], []).append(r)
        groups.setdefault("判定 " + ("買い・少額" if r["verdict"] in ("買い", "少額") else r["verdict"]), []).append(r)
        groups.setdefault("週 " + datetime.fromisoformat(r["date"]).strftime("%G-W%V"), []).append(r)
    for k in sorted(groups):
        g = groups[k]
        s = sum(r["types"][bt]["stake"] for r in g)
        pay = sum(r["types"][bt]["payout"] for r in g)
        h = sum(1 for r in g if r["types"][bt]["hit"])
        p(f"{k}: {len(g)} レース / 的中 {h} / 購入 {s:,} / 払戻 {pay:,} / {pay/s*100:.1f}%")

    # 対照: 同じレースで、確定の単勝人気の 1-2-3 番人気 BOX + 1-2-4 番人気 BOX(同じ 12 点)を買ったつもり
    p("")
    p("== 対照: 同じレースを人気順(確定の単勝オッズ)で同じ 12 点 ==")
    from keiba_ai.payouts import combination_key
    from itertools import permutations
    cs = cp = ch = cn = 0
    for r in ok:
        res = r["res"]
        runners = sorted([v for v in res["by_name"].values() if v["odds"] and v["num"]], key=lambda v: (v["odds"], v["num"]))
        if len(runners) < 4:
            continue
        n1, n2, n3, n4 = (int(v["num"]) for v in runners[:4])
        bets = list(permutations((n1, n2, n3))) + list(permutations((n1, n2, n4)))
        pay = sum(res["pay_keys"].get((bt, combination_key(list(b), bt)), 0) or 0 for b in bets)
        cn += 1
        cs += len(bets) * 100
        cp += pay
        ch += int(pay > 0)
    p(f"人気順の 12 点: {cn} レース / 的中 {ch} / 購入 {cs:,} / 払戻 {cp:,} / {cp/cs*100:.1f}%")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
