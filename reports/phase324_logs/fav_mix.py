"""phase324 福島の 1 番人気が弱いのはレースの構成のせいか(2026-11-21、記述・α なし)。

設計書: reports/phase324_fav_mix_design.md v1.0。結果を読む前に固定した物(設計書 2・3 章を写した):
- 窓・レース: phase299 の人気の信頼度(reports/phase299_logs/market.py)の中央と同じ。load_region("jra")・apply_market・
  select・check_market・pop_groups をそのまま使う(2021-01-01〜2024-12-31)。地方・古い年・2025 以降・取り置き・
  前向きの記録・払戻は使わない。
- 1 番人気 = pop_groups の群 0。1 レース 1 頭。量: 主 = 見込みの 3着内(exp3)、添え = 実際の 3着内。
- 層 = レベル(未勝利・1勝・2勝・3勝・OP・重賞)× 芝ダ × 頭数帯(5〜10・11〜13・14〜15・16・17〜18)= 60。
- 使う層: 場ごとに、他の 9 場にその層が 30 レース以上ある層だけ(counts の段でレース数だけから決め、振りの中で変えない)。
- 素の差 = 場 − 他の 9 場。そろえた差 = 場(使う層)− Σ(場の層のレース数 × 他の 9 場の層の平均)÷ 場の使うレース数。
  構成の分 = 素の差 − そろえた差(点の値だけ)。縮んだ割合 = 構成の分 ÷ 素の差(|素の差| が 2pt 以上の場だけ)。
- 区間: 開催日ブロックのブートストラップ 95%・2,000 回、seed 3240000 + 場の通し番号。同じ回の 10 場から他の 9 場を作る。
  振りで他の 9 場の使う層が 0 レースになった回は nan(数を出す)。n = 10 場 × 量 2 × 2 = 40。
- 言葉: 区間が 0 をまたげば「差を確認できない」、上 < 0「他の 9 場より低い」、下 > 0「他の 9 場より高い」。
  「残る」「説明しきれない」とは書かない。福島は結果を見た後に選んだ一番下の場である旨を報告に必ず添える。
- 守り: DB を読む前に keiba_jv.lock があれば止まる。phase283 の guard_resources(土日・21:30〜07:30・確約の残り 6GB)。
  --off-hours(ユーザーの指示のときだけ)は土日と夜の止めを外し、確約の残りだけを見る。
  counts: 場ごとのレース数が phase299 の all/market.json と一致しなければ止まる。run: result.json があれば止まる。
  counts.json と件数・使う層が合わなければ止まる。新しい数を作る前に 10 場の 1 番人気の 勝率・3着内率・見込み 2 つが
  all/market.json と小数 2 桁で一致しなければ止まる。json と md を両方作り終えてから書く。

使い方:
  uv run python -B reports/phase324_logs/fav_mix.py counts [--off-hours]   着順・見込みを読まない。何度でも
  uv run python -B reports/phase324_logs/fav_mix.py run [--off-hours]      1 回だけ → result.json・result.md
  uv run python -B reports/phase324_logs/fav_mix.py selftest               DB を使わない作り物で run と同じ計算と表を通す
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
P299 = ROOT / "reports" / "phase299_logs"
KARTE = P299 / "all" / "market.json"
COUNTS, OUT, REPORT = HERE / "counts.json", HERE / "result.json", HERE / "result.md"
DESIGN = "reports/phase324_fav_mix_design.md v1.0"

VENUES = ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")  # class_front.JRA_NAME の順
LEVELS = ("未勝利", "1勝", "2勝", "3勝", "OP", "重賞")
SURFACES = ("芝", "ダート")
FIELD = (("5〜10", 5, 10), ("11〜13", 11, 13), ("14〜15", 14, 15), ("16", 16, 16), ("17〜18", 17, 18))
N_CELLS = len(LEVELS) * len(SURFACES) * len(FIELD)
MIN_OTHER = 30
N_BOOT, SEED = 2000, 3240000
K = ("cnt", "top3", "exp3", "win", "expw")  # 層ごとの和
QTYS = {"exp3": "見込みの 3着内(主)", "top3": "実際の 3着内(添え)"}
FOCUS = "福島"
SHARE_MIN = 2.0  # 縮んだ割合を書く |素の差| の下限(pt)
NO_DIFF = "差を確認できない"
REPRO = (("win_rate", "win"), ("top3_rate", "top3"), ("expw_mean", "expw"), ("exp3_mean", "exp3"))


# ---- 層 ---------------------------------------------------------------------------------------------
def field_band(n: int) -> int:
    for i, (_, lo, hi) in enumerate(FIELD):
        if lo <= n <= hi:
            return i
    raise SystemExit(f"頭数 {n} がどの帯にも入らない")


def cell_of(level: str, surface: str, n: int) -> int:
    return (LEVELS.index(level) * len(SURFACES) + SURFACES.index(surface)) * len(FIELD) + field_band(n)


def cell_name(c: int) -> str:
    lv, rest = divmod(c, len(SURFACES) * len(FIELD))
    sf, fb = divmod(rest, len(FIELD))
    return f"{LEVELS[lv]}・{SURFACES[sf]}・{FIELD[fb][0]}頭"


# ---- 純粋な計算(テストと selftest もここを通す) ------------------------------------------------------
def used_cells(race_cells: dict[str, np.ndarray], min_other: int = MIN_OTHER) -> dict[str, np.ndarray]:
    """場ごとの使う層(他の 9 場のレース数が min_other 以上)。race_cells[v] = 層ごとのレース数 [N_CELLS]。"""
    total = sum(race_cells.values())
    return {v: (total - rc) >= min_other for v, rc in race_cells.items()}


def mix_compare(S: dict[str, np.ndarray], used: dict[str, np.ndarray], q: str) -> dict[str, tuple]:
    """S[v] = [..., N_CELLS, len(K)] の和 → 場ごとの (素の差, そろえた差)(割合、先頭の次元はそのまま)。

    他の 9 場の和 = 10 場の和 − 場。使う層のうち場にレースがあるのに他の 9 場が 0 レースの層があれば、その回は nan。"""
    qi = K.index(q)
    total = sum(S.values())
    out = {}
    with np.errstate(divide="ignore", invalid="ignore"):
        for v, Sv in S.items():
            O = total - Sv
            raw = Sv[..., qi].sum(-1) / Sv[..., 0].sum(-1) - O[..., qi].sum(-1) / O[..., 0].sum(-1)
            u = used[v]
            nv, ou = Sv[..., u, 0], O[..., u, :]
            rate_o = ou[..., qi] / ou[..., 0]
            contrib = np.where(nv > 0, nv * rate_o, 0.0)  # 場に 0 レースの層は寄与 0(他の 9 場が 0 でも nan にしない)
            mixed = Sv[..., u, qi].sum(-1) / nv.sum(-1) - contrib.sum(-1) / nv.sum(-1)
            out[v] = (raw, mixed)
    return out


def word(lo: float, hi: float) -> str:
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return "計算できない"
    return "他の 9 場より高い" if lo > 0 else "他の 9 場より低い" if hi < 0 else NO_DIFF


def interval(est: float, reps: np.ndarray) -> dict:
    ok = np.isfinite(reps)
    lo, hi = (float(x) for x in np.percentile(reps[ok], [2.5, 97.5])) if ok.any() else (np.nan, np.nan)
    pt = lambda x: None if not np.isfinite(x) else round(float(x) * 100, 2)  # noqa: E731
    return {"est": pt(est), "lo": pt(lo), "hi": pt(hi), "word": word(lo, hi), "nan_reps": int((~ok).sum())}


def boot_sums(X: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """X[v] = [開催日, N_CELLS, len(K)] → 振りの和 [N_BOOT, N_CELLS, len(K)](場ごとに seed を分ける)。"""
    out = {}
    for v, Xv in X.items():
        nb = Xv.shape[0]
        rng = np.random.default_rng(SEED + VENUES.index(v))
        W = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=N_BOOT).astype(float)
        out[v] = (W @ Xv.reshape(nb, -1)).reshape((N_BOOT,) + Xv.shape[1:])
    return out


def analyze(X: dict[str, np.ndarray], used: dict[str, np.ndarray]) -> dict:
    """10 場の素の差・そろえた差・構成の分・縮んだ割合と、主のそろえた差の並び。"""
    P = {v: Xv.sum(axis=0) for v, Xv in X.items()}
    B = boot_sums(X)
    res: dict = {"venues": {}, "n_intervals": 0}
    for q in QTYS:
        pe, br = mix_compare(P, used, q), mix_compare(B, used, q)
        for v in X:
            raw, mixed = (float(x) for x in pe[v])
            r = res["venues"].setdefault(v, {"races": int(P[v][:, 0].sum()),
                                             "used_races": int(P[v][used[v], 0].sum()),
                                             "excluded_races": int(P[v][~used[v], 0].sum())})
            comp = (raw - mixed) * 100
            r[q] = {"mean": round(float(P[v][:, K.index(q)].sum() / P[v][:, 0].sum()) * 100, 2),
                    "raw": interval(raw, br[v][0]), "mixed": interval(mixed, br[v][1]),
                    "composition_pt": round(comp, 2),
                    "share": round(comp / (raw * 100), 2) if abs(raw * 100) >= SHARE_MIN else None}
            res["n_intervals"] += 2
    order = sorted(res["venues"], key=lambda v: res["venues"][v]["exp3"]["mixed"]["est"])
    res["order_by_main_mixed"] = order
    res["focus_rank"] = order.index(FOCUS) + 1 if FOCUS in order else None
    return res


def composition(race_cells: dict[str, np.ndarray]) -> dict:
    """福島と他の 9 場のレベル・芝ダ・頭数帯の割合(%、レース数だけ)。"""
    rc = {v: a.reshape(len(LEVELS), len(SURFACES), len(FIELD)) for v, a in race_cells.items()}
    f = rc[FOCUS]
    o = sum(a for v, a in rc.items() if v != FOCUS)
    share = lambda a, ax: [round(float(x) / float(a.sum()) * 100, 1) for x in a.sum(axis=ax)]  # noqa: E731
    return {"level": {"names": LEVELS, FOCUS: share(f, (1, 2)), "他の 9 場": share(o, (1, 2))},
            "surface": {"names": SURFACES, FOCUS: share(f, (0, 2)), "他の 9 場": share(o, (0, 2))},
            "field": {"names": [x[0] for x in FIELD], FOCUS: share(f, (0, 1)), "他の 9 場": share(o, (0, 1))}}


# ---- 報告 -----------------------------------------------------------------------------------------------
def f_iv(x: dict) -> str:
    if x["est"] is None:
        return "—"
    return f"{x['est']:+.2f} [{x['lo']:+.2f}, {x['hi']:+.2f}]"


def report(res: dict) -> str:
    m = res["meta"]
    lines = [f"# phase324 福島の 1 番人気が弱いのはレースの構成のせいか(記述)", "",
             f"中央 10 場 2021-01-01〜2024-12-31(phase299 の人気の信頼度と同じレース {m['races']})。"
             f"1 番人気 1 レース 1 頭。設計 {DESIGN}。区間は開催日ブロックの 95%({N_BOOT:,} 回)、出した区間 {res['n_intervals']} 本。", "",
             "- 素の差 = 場 − 他の 9 場(pt)。そろえた差 = レベル × 芝ダ × 頭数帯(60 層)の構成を場にそろえた後の差。"
             "構成の分 = 素の差 − そろえた差。縮んだ割合は |素の差| が 2pt 以上の場だけ。",
             f"- 使う層 = 他の 9 場に {MIN_OTHER} レース以上ある層。使わない層の場のレースはそろえた差から外した(表の「外した」)。",
             "- **福島は結果を見た後に選んだ一番下の場**(phase299 の全場版で 1 番人気の勝率・3着内率が 10 場で最低)。"
             "偶然でも負の側に出やすく、確認ではない。", ""]
    for q, title in QTYS.items():
        lines += [f"## {title}", "",
                  "| 場 | レース(外した) | 1 番人気の平均 | 素の差 [95%] | そろえた差 [95%] | 構成の分 | 縮んだ割合 | そろえた差の言葉 |",
                  "|---|---|---|---|---|---|---|---|"]
        for v in res["order_by_main_mixed"]:
            r = res["venues"][v]
            x = r[q]
            sh = "—" if x["share"] is None else f"{x['share'] * 100:.0f}%"
            name = f"**{v}**" if v == FOCUS else v
            lines.append(f"| {name} | {r['races']}({r['excluded_races']}) | {x['mean']:.2f} | {f_iv(x['raw'])} | "
                         f"{f_iv(x['mixed'])} | {x['composition_pt']:+.2f} | {sh} | {x['mixed']['word']} |")
        lines.append("")
    lines += [f"並びは主(見込み)のそろえた差の小さい順。{FOCUS}の順位は 10 場の中で {res['focus_rank']} 番目。", "",
              "## レースの構成(レース数の割合 %、着順・見込みを使わない)", "", "| 切り口 | 区分 | 福島 | 他の 9 場 |", "|---|---|---|---|"]
    for key, label in (("level", "レベル"), ("surface", "芝ダ"), ("field", "頭数")):
        c = res["composition"][key]
        for i, nm in enumerate(c["names"]):
            lines.append(f"| {label} | {nm} | {c[FOCUS][i]} | {c['他の 9 場'][i]} |")
    nan = sum(res["venues"][v][q][k]["nan_reps"] for v in res["venues"] for q in QTYS for k in ("raw", "mixed"))
    lines += ["", f"振りで計算できなかった回の合計 {nan}。"]
    return "\n".join(lines) + "\n"


# ---- DB(counts・run の中だけ) -------------------------------------------------------------------------
def db_guard(off_hours: bool) -> dict:
    sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))
    sys.path.insert(0, str(P299))
    import market as mk  # noqa: E402  (class_front が ROOT/src・scripts を sys.path に足す)
    if mk.JV_LOCK.exists():
        raise SystemExit("keiba_jv.lock がある(keiba_jv.db の書き手が動いている)")
    import phase283_web_ideas as g283  # noqa: E402
    now = datetime.now(g283.p.JST)
    if not off_hours:
        return g283.guard_resources(now)
    free = g283.commit_free_gb()
    if free is not None and free < g283.MIN_COMMIT_GB:
        raise SystemExit(f"確約の残りが {free}GB(< {g283.MIN_COMMIT_GB}GB)。他の重い処理が終わってから")
    return {"checked_at": now.isoformat(timespec="seconds"), "commit_free_gb": free, "off_hours": True,
            "weekend": now.weekday() >= 5, "night": not (g283.QUIET_FROM <= now.time() < g283.QUIET_TO)}


def load(with_market: bool):
    import market as mk  # noqa: E402  (db_guard が sys.path を足した後)
    import class_front as cf  # noqa: E402
    if tuple(cf.JRA_NAME.values()) != VENUES:
        raise SystemExit("場の並びが class_front.JRA_NAME と違う")
    src, base, skip0, window, _, races = mk.load_region("jra")
    sel, skip_sel = mk.select(races, base)
    mkt = mk.apply_market("jra", races) if with_market else None
    del races
    if with_market:
        mk.check_market("jra", sel)
    return mk, cf, src, window, dict(skip0), dict(skip_sel), sel, mkt


def race_cells_of(sel: list) -> tuple[dict[str, np.ndarray], Counter]:
    rc = {v: np.zeros(N_CELLS, dtype=np.int64) for v in VENUES}
    lv = Counter()
    for r, b in sel:
        if len(r.runners) != b["n"]:
            raise SystemExit(f"{r.race_id}: 頭数が base と違う")
        rc[b["venue"]][cell_of(b["level"], b["surface"], b["n"])] += 1
        lv[b["level"]] += 1
    return rc, lv


def karte_check_races(rc: dict[str, np.ndarray]) -> None:
    k = json.loads(KARTE.read_text(encoding="utf-8"))["scopes"]
    bad = {v: (int(rc[v].sum()), k[f"中央 {v} 全体"]["races"]) for v in VENUES if int(rc[v].sum()) != k[f"中央 {v} 全体"]["races"]}
    if bad or sum(int(a.sum()) for a in rc.values()) != k["中央 全場"]["races"]:
        raise SystemExit(f"場ごとのレース数がカルテと合わない(この道具, カルテ): {bad}")


def counts_part(sel: list, window: dict, skip0: dict, skip_sel: dict) -> dict:
    rc, lv = race_cells_of(sel)
    karte_check_races(rc)
    used = used_cells(rc)
    return {"window": window, "skip": skip0, "skip_select": skip_sel, "races": len(sel), "levels": dict(lv),
            "race_cells": {v: rc[v].tolist() for v in VENUES}, "used": {v: used[v].tolist() for v in VENUES},
            "excluded_races": {v: int(rc[v][~used[v]].sum()) for v in VENUES},
            "excluded_cells_focus": [cell_name(c) for c in range(N_CELLS) if rc[FOCUS][c] and not used[FOCUS][c]]}


def counts(off_hours: bool) -> None:
    g = db_guard(off_hours)
    mk, cf, src, window, skip0, skip_sel, sel, _ = load(with_market=False)
    part = counts_part(sel, window, skip0, skip_sel)
    data = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "guard": g,
            "source": src, **part}
    COUNTS.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"races {part['races']} levels {part['levels']} skip {skip0} select {skip_sel}")
    print(f"外したレース {part['excluded_races']}")
    print(f"福島の外した層 {part['excluded_cells_focus']}")
    print("counts.json sha256", hashlib.sha256(COUNTS.read_bytes()).hexdigest()[:12])


def fav_arrays(sel: list, mk) -> dict[str, np.ndarray]:
    """場ごとの [開催日, N_CELLS, len(K)] の和(1 番人気だけ)。"""
    rows = {v: {} for v in VENUES}
    for r, b in sel:
        g = mk.pop_groups(r.runners)
        fav = [x for x in r.runners if g[int(x.number)] == 0]
        if len(fav) != 1:
            raise SystemExit(f"{r.race_id}: 1 番人気が {len(fav)} 頭")
        x = fav[0]
        d = rows[b["venue"]].setdefault(b["date"], np.zeros((N_CELLS, len(K))))
        d[cell_of(b["level"], b["surface"], b["n"])] += (1.0, float(x.top3), float(x.exp3), float(x.win), float(x.expw))
    return {v: np.stack([rows[v][d] for d in sorted(rows[v])]) for v in VENUES}


def karte_check_values(X: dict[str, np.ndarray]) -> None:
    k = json.loads(KARTE.read_text(encoding="utf-8"))["scopes"]
    bad = []
    for v in VENUES:
        s = X[v].sum(axis=(0, 1))
        want = k[f"中央 {v} 全体"]["groups"]["1番人気"]
        for key, q in REPRO:
            got = round(float(s[K.index(q)] / s[0]) * 100, 2)
            if abs(got - want[key]) > 0.0051:
                bad.append((v, key, got, want[key]))
    if bad:
        raise SystemExit(f"1 番人気の数がカルテと合わない(場, 量, この道具, カルテ): {bad}")


def run(off_hours: bool) -> None:
    if OUT.exists():
        raise SystemExit("result.json があるので止める(1 回だけ)")
    if not COUNTS.exists():
        raise SystemExit("counts.json が無い(先に counts)")
    cnt = json.loads(COUNTS.read_text(encoding="utf-8"))
    g = db_guard(off_hours)
    mk, cf, src, window, skip0, skip_sel, sel, mkt = load(with_market=True)
    part = counts_part(sel, window, skip0, skip_sel)
    for key in ("window", "skip", "skip_select", "races", "levels", "race_cells", "used", "excluded_races"):
        if json.loads(json.dumps(part[key], default=str)) != cnt[key]:
            raise SystemExit(f"counts.json と {key} が合わない")
    X = fav_arrays(sel, mk)
    del sel
    karte_check_values(X)  # 新しい数を作る前
    used = {v: np.array(cnt["used"][v], dtype=bool) for v in VENUES}
    res = analyze(X, used)
    res["composition"] = composition({v: np.array(cnt["race_cells"][v]) for v in VENUES})
    res["meta"] = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "design": DESIGN,
                   "guard": g, "source": src, "market": mkt, "races": part["races"], "n_boot": N_BOOT, "seed": SEED,
                   "min_other": MIN_OTHER, "counts_sha256": hashlib.sha256(COUNTS.read_bytes()).hexdigest()}
    if res["n_intervals"] != 40:
        raise SystemExit(f"出した区間の数 {res['n_intervals']} が 40 でない")
    text = json.dumps(res, ensure_ascii=False, indent=1, default=str, allow_nan=False)
    md = report(res)
    if OUT.exists():
        raise SystemExit("result.json があるので止める(1 回だけ)")
    OUT.write_text(text, encoding="utf-8")
    REPORT.write_text(md, encoding="utf-8")
    print("result.json sha256", hashlib.sha256(OUT.read_bytes()).hexdigest()[:12], "n", res["n_intervals"])


# ---- 作り物 ---------------------------------------------------------------------------------------------
def fake_world(seed: int = 7, days: int = 60) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """層の中の見込みは全場で同じ、福島だけ頭数の多い層に寄せる → 素の差は負、そろえた差は 0 のまわり。"""
    rng = np.random.default_rng(seed)
    base_rate = np.linspace(0.75, 0.50, N_CELLS)  # 層ごとの見込み(頭数帯が多いほど低い並びに近い)
    X, rc = {}, {}
    for v in VENUES:
        w = np.ones(N_CELLS)
        if v == FOCUS:
            w[N_CELLS // 2:] *= 4.0
        p = w / w.sum()
        Xv = np.zeros((days, N_CELLS, len(K)))
        for d in range(days):
            cells = rng.choice(N_CELLS, size=12, p=p)
            for c in cells:
                e3 = base_rate[c]
                Xv[d, c] += (1.0, float(rng.random() < e3), e3, float(rng.random() < e3 / 2), e3 / 2)
        X[v] = Xv
        rc[v] = Xv[:, :, 0].sum(axis=0).astype(np.int64)
    return X, rc


def selftest() -> None:
    X, rc = fake_world()
    used = used_cells(rc)
    res = analyze(X, used)
    res["composition"] = composition(rc)
    res["meta"] = {"races": int(sum(a.sum() for a in rc.values()))}
    f = res["venues"][FOCUS]["exp3"]
    print("福島 見込み 素の差", f["raw"], "そろえた差", f["mixed"], "構成の分", f["composition_pt"])
    assert f["raw"]["est"] < -2 and abs(f["mixed"]["est"]) < 0.5, "作り物で構成の分が取れていない"
    assert res["n_intervals"] == 40
    md = report(res)
    json.dumps(res, ensure_ascii=False, default=str, allow_nan=False)
    print(md[:1200])
    print("selftest ok")


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="phase324 福島の 1 番人気をクラス・芝ダ・頭数でそろえて比べる")
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    ap.add_argument("--off-hours", action="store_true", help="ユーザーの指示のときだけ(土日と夜の止めを外す)")
    a = ap.parse_args()
    if a.mode == "counts":
        counts(a.off_hours)
    elif a.mode == "run":
        run(a.off_hours)
    else:
        selftest()


if __name__ == "__main__":
    main()
