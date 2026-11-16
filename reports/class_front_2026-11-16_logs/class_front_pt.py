"""クラスと前残りの数え直し: 同じコース・同じくらいの頭数で、3着内率のポイントで(2026-11-16、記述・α なし)。

ユーザー(11/16、1 回目の結果の後)「ポイント的には?」「数え直して、逆向きなら逆向きとして記録しておきたい」。
1 回目(class_front.py)は倍率の差で、頭数をそろえていなかった(未勝利は頭数が多い)。今回は同じ窓・同じレースで、
低いクラスの馬を「同じ場×芝ダ×距離×頭数の帯の、高いクラスの同じ位置の馬」と比べ、3着内率の差をポイントで出す。
同じ窓の 2 回目の読みで、確認ではない。

結果を読む前に固定した物(この docstring を書いてコミットしてから run を 1 回):
- レース・窓・位置(前 1/3・後ろ 1/3)・レベル・低い(中央 未勝利・地方 C)/高い(中央 2勝以上・地方 B以上)は class_front.py と同じ
  (counts.json と件数・窓が合わなければ止まる)。市場の見込みも同じ(中央 phase37 の固定・地方 phase52)。
- 頭数の帯: 5〜6・7〜8・9〜10・11〜12・13〜14・15〜16・17〜18(頭数 = 出走馬)。
- 比べる組(セル)= 場 × 芝ダ × 距離 × 頭数の帯。高いクラスのレースがそのセルに 5 以上あるセルだけを使う(低いクラスの馬の何割が残ったかを出す)。
- 量(1 頭ずつ): 素 = 3着内(0/1)− 3/頭数(帯の中の頭数の違いを消す)。人気でそろえた版 = 3着内 − 市場の見込み exp3。
- 差 Δ(位置の群ごと)= 低いクラスの馬の量 − 同じセル・同じ群の高いクラスの馬の量の平均(低いクラスの馬の数で重みづけ、ポイント)。
  群 = 最初のコーナーの前・後ろ、4角の前・後ろ。表には「低いクラスの 3着内率」と「同じセルの高いクラスなら」(= 前者 − Δ)も出す。
- 主の量 = 開き = Δ(前)− Δ(後ろ)(最初のコーナー、素)。正 = 低いクラスほど前が残る(見立てと逆)、負 = 見立てどおり。
  副 = 4角の開き(素)、人気でそろえた版の開き(最初のコーナー・4角)。内訳として Δ(前)・Δ(後ろ)も出す。
- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%(2,000 回。高いクラスの基準もその中で作り直す。全場は場ごとに振って足す)。
- 範囲: 中央の全場・全場の芝・全場のダート・10 場、地方の全場・14 場(28 範囲)。低い・高いの両方が 100 レース以上の範囲だけ数字を出す。
- 試した本数 n = 開きの区間の数(28 × 位置 2 × 版 2 = 最大 112)。前・後ろの内訳は同じ開きの分け方として数えない。
- 記録の決め(ユーザー「逆向きなら逆向きとして記録」): 中央の全場・地方の全場それぞれ、主の開きの区間が 0 より上なら「逆向き」として
  台帳 6 章に書く。0 をまたげば「差を確認できない」、0 より下なら「見立てどおり」と書く。場ごとは表に出す。
- 使い方: uv run python reports/class_front_2026-11-16_logs/class_front_pt.py run(1 回だけ。class_front_pt.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import describe  # noqa: E402

OUT, REPORT = HERE / "class_front_pt.json", HERE / "class_front_pt.md"
BANDS = ((5, 6), (7, 8), (9, 10), (11, 12), (13, 14), (15, 16), (17, 18))
MIN_REF_RACES, MIN_RACES, N_BOOT, SEED = 5, 100, 2000, 20261117
VALS = ("cnt", "top3", "raw", "mkt")  # 頭数・3着内の数・3着内 − 3/頭数・3着内 − exp3
VER = {"raw": 2, "mkt": 3}
POS = ("first", "last")


def band(n: int) -> int:
    for i, (a, b) in enumerate(BANDS):
        if a <= n <= b:
            return i
    raise SystemExit(f"帯に入らない頭数: {n}")


def load_rows(region: str, cnt: dict) -> tuple[list[tuple], dict]:
    """class_front と同じレース・同じ市場の 1 頭 1 行(場, 日, 芝ダ, 距離, レベル, race_id, 最初の群, 4角の群, 3着内, 3/頭数, exp3)。"""
    conn, src = cf.load(region)
    base, skip0 = cf.base_races(conn, region)
    if cf.count_table(base) != cnt[region]["by_venue_level"] or describe(conn, *cf.PERIOD[region]) != cnt[region]["window"]:
        raise SystemExit(f"{region}: counts と件数・窓が合わない")
    races = ha.load_races(conn, end=cf.PERIOD[region][1])
    if region == "jra":
        mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    else:
        races = [r for r in races if r.surface == "ダート" and r.track != "65"]
        mk = ha.market(races, fit_period=le.NAR_FIT)
    pas = {(rid, int(n)): p for rid, n, p in conn.execute(
        "SELECT race_id, horse_number, passing_order FROM entries WHERE horse_number IS NOT NULL")}
    conn.close()
    rows, skip = cf.build_rows(region, races, base, pas)
    if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
        raise SystemExit(f"{region}: load_races と counts の食い違い {dict(skip)}")
    return rows, {"source": src, "market": mk, "skip_run": dict(skip), "horse_rows": len(rows)}


class Venue:
    """1 場の [開催日, セル, 低・高 2, 位置 2, 前・後ろ 2, VALS 4] と、セルの芝ダ・使えるか。"""

    def __init__(self, region: str, rows: list[tuple]):
        low, high = set(cf.LOW[region]), set(cf.HIGH[region])
        keep = [r for r in rows if r[4] in low or r[4] in high]
        dates = sorted({r[1] for r in keep})
        cells = sorted({(r[2], r[3], band(int(round(3.0 / r[9])))) for r in keep})
        di, ci = {d: i for i, d in enumerate(dates)}, {c: i for i, c in enumerate(cells)}
        self.nb, self.nc = len(dates), len(cells)
        self.surface = np.array([c[0] for c in cells], dtype=object)
        X = np.zeros((self.nb, self.nc, 2, 2, 2, len(VALS)))
        races = {(0, i): set() for i in range(self.nc)} | {(1, i): set() for i in range(self.nc)}
        self.races: dict = {0: {}, 1: {}}  # クラス → {race_id: 芝ダ}
        for v, d, s, dist, lev, rid, g1, gL, top3, e0, em in keep:
            k = 1 if lev in high else 0
            c = ci[(s, dist, band(int(round(3.0 / e0))))]
            races[(k, c)].add(rid)
            self.races[k][rid] = s
            vals = (1.0, top3, top3 - e0, top3 - em)
            for pi, g in enumerate((g1, gL)):
                if g in (0, 2):
                    X[di[d], c, k, pi, 0 if g == 0 else 1] += vals
        self.X = X
        self.eligible = np.array([len(races[(1, i)]) >= MIN_REF_RACES for i in range(self.nc)])

    def boot(self, seed: int) -> np.ndarray:
        rng = np.random.default_rng(seed)
        W = rng.multinomial(self.nb, np.full(self.nb, 1.0 / self.nb), size=N_BOOT).astype(float)
        return (W @ self.X.reshape(self.nb, -1)).reshape((N_BOOT,) + self.X.shape[1:])


def numden(S: np.ndarray, cellmask: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """S [..., セル, 低高, 位置, 前後, VALS] → (Δ の分子 [..., 位置, 前後, 版 2], 分母 [..., 位置, 前後], 低いクラスの 3着内の数)。"""
    S = S[..., cellmask, :, :, :, :]
    low, high = S[..., 0, :, :, :], S[..., 1, :, :, :]
    hc = high[..., 0]
    ok = hc > 0
    num = []
    for ver in ("raw", "mkt"):
        vi = VER[ver]
        r = np.where(ok, high[..., vi] / np.where(ok, hc, 1.0), 0.0)
        num.append(np.where(ok, low[..., vi] - low[..., 0] * r, 0.0).sum(axis=-3))
    den = np.where(ok, low[..., 0], 0.0).sum(axis=-3)
    top3 = np.where(ok, low[..., 1], 0.0).sum(axis=-3)
    return np.stack(num, axis=-1), den, top3


def ci(x: np.ndarray) -> dict:
    lo, hi = np.nanpercentile(x, [2.5, 97.5])
    return {"lo": round(float(lo) * 100, 2), "hi": round(float(hi) * 100, 2)}


def word(lo: float, hi: float) -> str:
    if lo > 0:
        return "逆向き"
    if hi < 0:
        return "見立てどおり"
    return "差を確認できない"


def summarize(parts: list[tuple[Venue, np.ndarray, np.ndarray]]) -> dict:
    """parts = [(場, 使うセル, その場のブートストラップ)]。場を足してから割る(全場は場ごとに振った物の和)。"""
    num = den = top3 = 0.0
    bnum = bden = 0.0
    total_low = 0.0
    for v, cm, B in parts:
        n, d, t = numden(v.X.sum(axis=0), cm & v.eligible)
        num, den, top3 = num + n, den + d, top3 + t
        bn, bd, _ = numden(B, cm & v.eligible)
        bnum, bden = bnum + bn, bden + bd
        total_low = total_low + v.X.sum(axis=0)[cm][:, 0, :, :, 0].sum(axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        delta = num / den[..., None]  # [位置, 前後, 版]
        bdelta = bnum / bden[..., None]  # [N_BOOT, 位置, 前後, 版]
    out = {}
    for pi, p in enumerate(POS):
        rec: dict = {}
        for gi, gname in enumerate(("front", "back")):
            low_rate = top3[pi, gi] / den[pi, gi]
            rec[gname] = {"low_horses": int(den[pi, gi]), "coverage": round(float(den[pi, gi] / total_low[pi, gi]), 3),
                          "low_rate": round(float(low_rate) * 100, 1),
                          "ref_rate": round(float(low_rate - delta[pi, gi, 0]) * 100, 1),
                          **{f"delta_{ver}": {"est": round(float(delta[pi, gi, vi]) * 100, 2), **ci(bdelta[:, pi, gi, vi])}
                             for vi, ver in enumerate(("raw", "mkt"))}}
        for vi, ver in enumerate(("raw", "mkt")):
            g = {"est": round(float(delta[pi, 0, vi] - delta[pi, 1, vi]) * 100, 2), **ci(bdelta[:, pi, 0, vi] - bdelta[:, pi, 1, vi])}
            g["word"] = word(g["lo"], g["hi"])
            rec[f"gap_{ver}"] = g
        out[p] = rec
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} があるので止める(1 回だけ)")
    cnt = json.loads(cf.COUNTS.read_text(encoding="utf-8"))
    res: dict = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "periods": cf.PERIOD,
                          "bands": BANDS, "min_ref_races": MIN_REF_RACES, "min_races": MIN_RACES, "n_boot": N_BOOT},
                 "scopes": {}}
    k = 0
    for region in ("jra", "nar"):
        rows, meta = load_rows(region, cnt)
        res["meta"][region] = meta
        names = list((cf.JRA_NAME if region == "jra" else cf.NAR_NAME).values())
        venues = {}
        for name in names:
            vr = [r for r in rows if r[0] == name]
            if not vr:
                continue
            v = Venue(region, vr)
            k += 1
            venues[name] = (v, v.boot(SEED + k))
        tag = "中央" if region == "jra" else "地方"
        scopes = [(f"{tag} 全場", [(v, np.ones(v.nc, bool), B) for v, B in venues.values()])]
        if region == "jra":
            scopes += [(f"中央 全場 {s}", [(v, v.surface == s, B) for v, B in venues.values()]) for s in ("芝", "ダート")]
        scopes += [(f"{tag} {name}", [(v, np.ones(v.nc, bool), B)]) for name, (v, B) in venues.items()]
        for label, parts in scopes:
            nl, nh = (sum(sum(1 for s in v.races[k].values() if s in set(v.surface[cm])) for v, cm, _ in parts) for k in (0, 1))
            rec = {"low_races": nl, "high_races": nh}
            shown = min(nl, nh) >= MIN_RACES
            rec["shown"] = shown
            if shown:
                rec.update(summarize(parts))
            res["scopes"][label] = rec
    shown = [s for s in res["scopes"].values() if s.get("shown")]
    res["meta"]["n_tried"] = len(shown) * len(POS) * 2
    rule = {}
    for label in ("中央 全場", "地方 全場"):
        rule[label] = res["scopes"][label]["first"]["gap_raw"]["word"]
    res["meta"]["record_rule"] = rule
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    REPORT.write_text(report(res), encoding="utf-8")
    print("class_front_pt.json sha256", hashlib.sha256(OUT.read_bytes()).hexdigest()[:12], "record_rule", rule)
    return res


def f_gap(g: dict) -> str:
    return f"{g['est']:+.1f} [{g['lo']:+.1f}, {g['hi']:+.1f}] {g['word']}"


def f_side(x: dict) -> str:
    d = x["delta_raw"]
    return f"{x['low_rate']:.1f}% 対 {x['ref_rate']:.1f}%({d['est']:+.1f})"


def report(res: dict) -> str:
    m = res["meta"]
    L = ["# クラスと前残りの数え直し: 同じコース・同じ頭数で、ポイントで(2026-11-16)", "",
         "1 回目(class_front.md)と同じレースを、同じ場×芝ダ×距離×頭数の帯の高いクラスの同じ位置の馬と比べた。"
         f"同じ窓の 2 回目の読みで、{m['n_tried']} 本の中の数字(確認ではない)。", "",
         "- 低 = 中央 未勝利・地方 C、高 = 中央 2勝以上・地方 B以上。前・後ろ = 最初のコーナーで前 1/3・後ろ 1/3。",
         "- 「前の馬」「後ろの馬」= 低いクラスのその位置の馬の 3着内率 対 同じコース・同じ頭数の高いクラスならの 3着内率(差 pt)。",
         "- 開き = 前の差 − 後ろの差(pt)。正 = 低いクラスほど前が残る(見立てと逆)。[ ] は開催日で振った 95% 区間。",
         f"- 記録の決め(先に固定): 中央 全場 = {m['record_rule']['中央 全場']}、地方 全場 = {m['record_rule']['地方 全場']}。", "",
         "| 範囲 | 前の馬 | 後ろの馬 | 開き | 4角の開き | 人気でそろえた開き |", "|---|---|---|---|---|---|"]
    for label, s in res["scopes"].items():
        if not s["shown"]:
            L.append(f"| {label} | 件数が少ない | | | | |")
            continue
        f, la = s["first"], s["last"]
        L.append(f"| {label} | {f_side(f['front'])} | {f_side(f['back'])} | {f_gap(f['gap_raw'])} | {f_gap(la['gap_raw'])} | "
                 f"{f_gap(f['gap_mkt'])} |")
    L += ["", "使えたのは、高いクラスが 5 レース以上あるセルの低いクラスの馬だけ(割合は class_front_pt.json の coverage)。", ""]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("run",))
    ap.parse_args()
    run()


if __name__ == "__main__":
    main()
