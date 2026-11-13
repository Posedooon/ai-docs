"""記録の無い札のチラ見 2 回目(2026-11-13、読むだけ。1 回目 tag_peek_2026-11-09.py の写しに 3 点を足した)。

- 地方の期間を 11-12 まで伸ばした。中央は 11-09 以降に開催が無いので回さず、1 回目の json の中央の数字を使う。
- 成績を出すのは 6 つの札だけ(地方 上がり好走・転入・騎手 ±・距離、中央 上がり好走)。地方「人気ほど来ない」は件数だけ
  (config/eval_order.json notes C の 1 行目: 逃げ候補多の前・予想で前・前走逃げ勝ちを材料にする札)。
- 目安との比べで 4 つに分ける(結果の前に固定、ユーザー 11/13「進める」): classify()。

以下は 1 回目の説明のまま。
記録の無い札のチラ見(2026-11-09、読むだけ)。サイトと同じ部品で札を付け直し、確定の着順・複勝の払戻と照らす。

- 地方: site_nar._load → attach_formation → site_signals.nar → site_fade.nar、騎手 site_nar_jockey.lookup、距離 site_nar_distgate.pick。
- 中央: data/signals の発走前の最後の行(表示の時点の人気・予想の前後)+ A1 の確率 → site_fade.central。
- 見込み = 確定の単勝オッズを合計 1 にそろえ Harville で 3着内 × 確定の人気の帯(1〜11・12 以下)の直し。直しは参照の期間
  (地方 2025 年・中央 2024 年の全レース)の 実際 ÷ Harville。区間 = ±1.96 × √Σp(1−p) / n(見込みを固定とみた目安)。
  回収率の区間 = ±1.96 × 馬ごとの戻りの標準偏差 / √n。
- 出し始めの日(START)は、札を足した日の翌日(中央は翌日以後の最初の開催日)から。ユーザー 11/09「チラ見してみます」。
- 記録は書かない(site_signals.record・record_errors.note を空にする)。DB はすべて読み取り専用。
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
OUT = Path(__file__).with_suffix(".json")
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import site_signals  # noqa: E402

site_signals.record = lambda *a, **k: False  # 念のため: 記録は書かない
try:
    import record_errors  # noqa: E402

    record_errors.note = lambda *a, **k: None
except Exception:  # noqa: BLE001
    pass

import graded_trends  # noqa: E402
import site_fade  # noqa: E402
import site_nar  # noqa: E402
import site_nar_distgate  # noqa: E402
import site_nar_jockey  # noqa: E402

NAR_FROM, NAR_UNTIL = "2026-10-29", "2026-11-12"
FIRST = ROOT / "reports" / "phase49_logs" / "tag_peek_2026-11-09.json"  # 中央の数字はここから(回さない)
HELD = {"地方 人気ほど来ない"}  # 件数だけ(成績を出さない)
# 目安(3着内の 実際 − 見込み、ポイント): (下, 上, 向き)。サイトの札の説明の数字(site_fade・site_nar_jockey・site_nar_distgate)
TARGETS = {"地方 上がり好走": (3.0, 4.0, 1), "地方 人気ほど走らない(転入)": (3.0, 3.0, -1),
           "地方 人気以上に来る騎手(この場)": (1.0, 1.0, 1), "地方 人気ほど来ない騎手(この場)": (1.0, 1.0, -1),
           "地方 距離を大きく縮めて外枠": (2.0, 2.0, 1), "中央 上がり好走": (3.0, 4.0, 1)}


def classify(diff: float, half: float, target: tuple) -> tuple[str, str]:
    """(分け, 寄り)。札の向きにそろえた e = diff × 向き と 95% の幅 [e − half, e + half] を目安 [下, 上] と比べる。
    幅の全体が上より大きい → 強い、全体が下に届かない → 弱い(逆向きを含む)、残りで幅が 0 を含まない → 目安どおり、それ以外 → まだ分からない。"""
    lo_t, hi_t, sign = target
    e = diff * sign
    lo, hi = e - half, e + half
    lean = "目安より大きい側" if e > hi_t else "目安の範囲" if e >= lo_t else "目安と 0 の間" if e >= 0 else "逆向き"
    if lo > hi_t:
        return "目安より効果がある", lean
    if hi < lo_t:
        return "目安より効果がない", lean
    if lo > 0:
        return "目安どおり", lean
    return "まだ分からない", lean
JRA_FROM, JRA_UNTIL = "2026-10-31", "2026-11-08"
START = {"fade": "2026-10-29", "up": "2026-10-29", "transfer": "2026-11-02", "jockey+": "2026-11-04", "jockey-": "2026-11-04",
         "distgate": "2026-11-08", "jra_fade": "2026-10-31", "jra_up": "2026-10-31", "jra_checked": "2026-10-31"}


def ro(name: str):
    return sqlite3.connect(f"file:{(ROOT / name).as_posix()}?mode=ro", uri=True)


def harville_top3(p: dict) -> dict:
    keys = list(p)
    out = {k: p[k] for k in keys}
    for j in keys:
        pj = p[j]
        if pj >= 1:
            continue
        for i in keys:
            if i != j:
                out[i] += pj * p[i] / (1 - pj)
        for k in keys:
            if k == j:
                continue
            pk = p[k]
            q = pj * pk / (1 - pj)
            rest = 1 - pj - pk
            if rest <= 0:
                continue
            for i in keys:
                if i != j and i != k:
                    out[i] += q * p[i] / rest
    return out


RANK_CAP = 12  # 12 番人気以下は 1 つの帯
CAL: dict[str, dict[int, float]] = {}  # 地域 → {確定の人気の帯: 実際 ÷ Harville}(参照の期間で作る)
REF = {"nar": (("keiba_nar.db",), "2025-01-01", "2025-12-31"), "jra": (("keiba.db", "keiba_hist.db"), "2024-01-01", "2024-12-31")}


def _rank_of(rows) -> dict:
    """確定の単勝の昇順の人気(同じオッズは鍵の順)。"""
    order = sorted(rows, key=lambda x: (x[2], str(x[0])))
    return {k: min(i, RANK_CAP) for i, (k, _f, _o) in enumerate(order, 1)}


def _e3_of(rows) -> dict:
    inv = {k: 1 / o for k, _f, o in rows}
    s = sum(inv.values())
    return harville_top3({k: v / s for k, v in inv.items()})


def build_cal(region: str) -> dict:
    """参照の期間の全レースで、確定の人気の帯ごとの 実際の3着内 ÷ Harville の見込み。"""
    dbs, d0, d1 = REF[region]
    by: dict[str, list] = defaultdict(list)
    q = ("SELECT e.race_id, e.horse_id, e.finish_position, e.win_odds FROM entries e JOIN races r USING(race_id)"
         " WHERE r.date BETWEEN ? AND ? AND e.win_odds > 0")
    if region == "nar":
        q += " AND r.track_code != '65'"
    for db in dbs:
        c = ro(db)
        seen = set(by)
        for rid, hid, fin, o in c.execute(q, (d0, d1)):
            if rid not in seen:  # 同じレースは先の DB の分だけ
                by[rid].append((hid, fin, o))
        c.close()
    act, exp, nr = defaultdict(float), defaultdict(float), 0
    for rid, rows in by.items():
        if len(rows) < 5 or all(f is None for _k, f, _o in rows):
            continue
        nr += 1
        rk, e3 = _rank_of(rows), _e3_of(rows)
        for k, f, _o in rows:
            act[rk[k]] += 1.0 if (f is not None and f <= 3) else 0.0
            exp[rk[k]] += e3[k]
    CAL[region] = {r: act[r] / exp[r] for r in exp if exp[r] > 0}
    return {"races": nr, "ratio": {r: round(v, 3) for r, v in sorted(CAL[region].items())}}


def race_results(conn, rid: str, by: str, region: str) -> dict:
    """{鍵: (着順, 確定の単勝, 3着内の見込み)}。見込みは Harville × 人気の帯の直し(CAL)。出走して単勝のある馬だけ。"""
    rows = conn.execute(f"SELECT {by}, finish_position, win_odds FROM entries WHERE race_id=?", (rid,)).fetchall()
    rows = [(k, f, o) for k, f, o in rows if k is not None and o and o > 0]
    if not rows or all(f is None for _k, f, _o in rows):
        return {}
    rk, e3 = _rank_of(rows), _e3_of(rows)
    cal = CAL.get(region) or {}
    return {k: (f, o, min(0.99, e3[k] * cal.get(rk[k], 1.0))) for k, f, o in rows}


def place_pays(conn, rid: str) -> dict | None:
    rows = conn.execute("SELECT combination, payout_yen FROM payouts WHERE race_id=? AND bet_type='複勝'", (rid,)).fetchall()
    if not rows:
        return None
    out = {}
    for comb, yen in rows:
        try:
            out[int(str(comb).strip())] = int(yen or 0)
        except ValueError:
            continue
    return out


class Acc:
    def __init__(self):
        self.n = self.hit = 0
        self.exp = self.var = 0.0
        self.pn = self.pay = 0
        self.pay2 = 0.0
        self.days, self.races = set(), set()

    def add(self, top3: bool, e3: float, pay: int | None, day: str, rid: str):
        self.n += 1
        self.hit += int(top3)
        self.exp += e3
        self.var += e3 * (1 - e3)
        if pay is not None:
            self.pn += 1
            self.pay += pay
            self.pay2 += (pay / 100.0) ** 2
        self.days.add(day)
        self.races.add(rid)

    def out(self) -> dict:
        if not self.n:
            return {"n": 0}
        half = 1.96 * math.sqrt(self.var) / self.n
        roi_half = None
        if self.pn > 1:
            m = self.pay / (100.0 * self.pn)
            sd = math.sqrt(max(0.0, self.pay2 / self.pn - m * m) * self.pn / (self.pn - 1))
            roi_half = round(100 * 1.96 * sd / math.sqrt(self.pn), 1)
        return {"roi_half95": roi_half,"n": self.n, "races": len(self.races), "days": len(self.days), "actual_top3": round(100 * self.hit / self.n, 1),
                "exp_top3": round(100 * self.exp / self.n, 1), "diff_pt": round(100 * (self.hit - self.exp) / self.n, 1),
                "half95_pt": round(100 * half, 1), "place_n": self.pn,
                "place_roi": round(self.pay / (100 * self.pn) * 100, 1) if self.pn else None}


def nar_part(acc: dict) -> dict:
    rows, conn = site_nar._load(ROOT / "keiba_nar.db")
    rows = [r for r in rows if NAR_FROM <= r["race_date"] <= NAR_UNTIL and r["status"] in ("ok", "ok_stale")
            and str(r["race_id"])[4:6] != "65"]
    site_nar.attach_formation(rows, conn)
    jra_runs = site_signals.load_jra_runs(rows)
    err = defaultdict(int)
    for r in rows:
        try:
            r["signals"] = site_signals.nar(r, conn, jra_runs)
        except Exception as exc:  # noqa: BLE001
            r["signals"] = None
            err[f"signals {type(exc).__name__}"] += 1
    site_nar.attach_fade(rows, conn)
    jcfg = site_nar_jockey.load()
    no_res = no_sig = 0
    for r in rows:
        rid, day = r["race_id"], r["race_date"]
        res = race_results(conn, rid, "horse_number", "nar")
        if not res:
            no_res += 1
            continue
        if not r.get("signals"):
            no_sig += 1
        pays = place_pays(conn, rid)
        info = (r.get("signals") or {}).get("info") or {}
        fade = r.get("fade") or {}
        try:
            dg = site_nar_distgate.pick(r)
        except Exception:  # noqa: BLE001
            dg = set()
        tc = (r.get("race") or {}).get("track_code") or str(rid)[4:6]
        for h in r["horses"]:
            num = h.get("horse_number")
            if not num or h.get("scratched") or int(num) not in res:
                continue
            num = int(num)
            fin, _o, e3 = res[num]
            top3 = fin is not None and fin <= 3
            pay = None if pays is None else pays.get(num, 0)
            pop = (info.get(num) or {}).get("pop")
            groups = ["地方 全馬"]
            if pop is not None and pop <= 3:
                groups.append("地方 1〜3番人気(表示の時点)")
            en = fade.get(num) or {}
            if en.get("fade") and day >= START["fade"]:
                groups.append("地方 人気ほど来ない")
            if en.get("up") and day >= START["up"]:
                groups.append("地方 上がり好走")
            if en.get("transfer") and day >= START["transfer"]:
                groups.append("地方 人気ほど走らない(転入)")
            j = site_nar_jockey.lookup(tc, h.get("jockey_id"), jcfg)
            if j and day >= START["jockey+"]:
                groups.append("地方 人気以上に来る騎手(この場)" if j["sign"] > 0 else "地方 人気ほど来ない騎手(この場)")
            if num in dg and day >= START["distgate"]:
                groups.append("地方 距離を大きく縮めて外枠")
            for g in groups:
                acc[g].add(top3, e3, pay, day, rid)
    conn.close()
    return {"rows": len(rows), "no_result": no_res, "no_signals": no_sig, "errors": dict(err)}


def jra_part(acc: dict) -> dict:
    recs: dict[str, dict] = {}
    for f in sorted((ROOT / "data" / "signals").glob("2026-1*.jsonl")):
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                x = json.loads(line)
                if x.get("kind") == "jra" and JRA_FROM <= x["date"] <= JRA_UNTIL:
                    recs[x["race_id"]] = x  # 追記の順なので最後の行が残る
    main, hist = ro("keiba.db"), ro("keiba_hist.db")
    extra, gconn = ro("keiba_extra.db"), ro("keiba_graded.db")
    grades = json.loads((ROOT / "data" / "graded_races.json").read_text(encoding="utf-8"))
    gidx = graded_trends.Index([main, hist], extra, grades, gconn)
    no_res = no_prob = 0
    for rid, x in recs.items():
        day = x["date"]
        res = race_results(main, rid, "horse_id", "jra")
        if not res:
            no_res += 1
            continue
        pr = main.execute("SELECT probs_json FROM predictions WHERE race_id=? AND predicted_at=? AND model_kind='a1:general'",
                          (rid, x["predicted_at"])).fetchone()
        if not pr:
            no_prob += 1
        row = {"a1": ({"probs_json": pr[0] if pr else None}, "pre"), "date": day}
        fade = site_fade.central(row, gidx, {"info": x["horses"]}, conns=[main, hist]) or {}
        pays = place_pays(main, rid)
        for k, info in x["horses"].items():
            if k not in res:
                continue
            fin, _o, e3 = res[k]
            top3 = fin is not None and fin <= 3
            num = info.get("num")
            pay = None if pays is None or num is None else pays.get(int(num), 0)
            pop = info.get("pop")
            groups = ["中央 全馬"]
            if pop is not None and pop <= 3:
                groups.append("中央 1〜3番人気(表示の時点)")
            en = fade.get(k) or {}
            if en.get("fade") and day >= START["jra_fade"]:
                groups.append("中央 人気ほど来ない")
            if en.get("checked") and day >= START["jra_checked"]:
                groups.append("中央 2014〜19年で来にくい")
            if en.get("up") and day >= START["jra_up"]:
                groups.append("中央 上がり好走")
            for g in groups:
                acc[g].add(top3, e3, pay, day, rid)
    for c in (main, hist, extra, gconn):
        c.close()
    return {"races": len(recs), "no_result": no_res, "no_probs": no_prob}


def main() -> None:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がもうある(1 回だけ)")
    acc: dict[str, Acc] = defaultdict(Acc)
    cal = {"nar": build_cal("nar")}
    meta = {"cal": cal, "nar": nar_part(acc), "start": START, "period": {"nar": [NAR_FROM, NAR_UNTIL]},
            "jra_from": f"{FIRST.name}(中央は 11-09 以降の開催なし、回していない)"}
    groups = {}
    for g, a in sorted(acc.items()):
        o = a.out()
        groups[g] = {"n": o["n"], "races": o.get("races"), "days": o.get("days"), "held": "件数だけ"} if g in HELD else o
    first = json.loads(FIRST.read_text(encoding="utf-8"))["groups"]
    for g in ("中央 全馬", "中央 1〜3番人気(表示の時点)", "中央 上がり好走"):
        groups[g] = dict(first[g], source=FIRST.name)
    verdict = {}
    for g, t in TARGETS.items():
        o = groups.get(g) or {}
        if not o.get("n") or o.get("diff_pt") is None:
            verdict[g] = {"class": "数がない", "n": o.get("n", 0)}
            continue
        c, lean = classify(o["diff_pt"], o["half95_pt"], t)
        verdict[g] = {"class": c, "lean": lean, "target": t[:2], "sign": t[2], "n": o["n"], "diff_pt": o["diff_pt"], "half95_pt": o["half95_pt"],
                      "place_roi": o.get("place_roi"), "roi_half95": o.get("roi_half95")}
    out = {"meta": meta, "groups": groups, "verdict": verdict}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
