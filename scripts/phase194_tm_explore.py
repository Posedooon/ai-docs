"""phase194 JRA-VAN の対戦型マイニング(TM)の点数が T−10 の市場(M0)に上乗せするか(記述、Stage 1)。
設計 reports/phase194_tm_market_design.md。読み取りのみ・ネットワークなし。C:\\TFJV は読むだけ。どの DB にも書かない
(出力は reports/phase194_logs/ の JSON だけ)。

使い方:
  uv run python scripts/phase194_tm_explore.py counts   TM のファイルと発走予定の表だけ(着順・オッズを読まない。何度でも)→ counts.json
  uv run python scripts/phase194_tm_explore.py run      本物の着順で 1 回(keiba.db は平日の夜だけ。tm_explore.json があれば止まる)

- 市場・特徴・着順は phase131 の market_d_explore.load_all(期間 2020〜2024・払戻は写さない)をそのまま使う。
- TM は 2020〜2024 のフォルダだけ開く。2025 以降は読まない(使い切り・取り置き 2026-01〜09)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402
import train_nar as tn  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

TM_SRC = Path(r"C:\TFJV\TM_DATA")
YEARS = range(2020, 2025)  # 開くフォルダ(2025 以降は開かない)
LOGS = ROOT / "reports" / "phase194_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "tm_explore.json"
POST_TABLE = ROOT / "reports" / "phase146_logs" / "post_times.json"
THIS = Path(__file__).resolve()
TM_LEN = 139  # 改行を除いたレコード長(仕様 29 番 141 バイト − CR/LF)
UNDER_TM_TOP, UNDER_POP_MIN = 3, 6  # 割安の候補: TM の 1〜3 位 × 6 番人気以下
FADE_POP_MAX = 3  # 危ない人気馬の候補: 1〜3 番人気 × TM の下半分


@dataclass
class TMRec:
    race_id: str
    date: str  # 開催日 YYYY-MM-DD
    made_at: str  # 開催日 + データ作成時分(JST の ISO)
    kubun: str
    scores: dict[int, float]


def parse_tm_line(line: str) -> TMRec | None:
    """TM の 1 行(JV-Data 29 番)→ TMRec。TM 以外・短い行・削除(区分 0)は None。点数が空白の馬は入れない。"""
    s = line.rstrip("\r\n")
    if not s.startswith("TM") or len(s) < TM_LEN or s[2] == "0":
        return None
    y, md_, jj, kk, hh, rr, hm = s[11:15], s[15:19], s[19:21], s[21:23], s[23:25], s[25:27], s[27:31]
    date = f"{y}-{md_[:2]}-{md_[2:]}"
    scores = {}
    for i in range(18):
        u, sc = s[31 + 6 * i: 33 + 6 * i], s[33 + 6 * i: 37 + 6 * i]
        if u.strip() and sc.strip() and int(u) > 0:
            scores[int(u)] = int(sc) / 10.0
    return TMRec(f"{y}{jj}{kk}{hh}{rr}", date, md.post_iso(date, f"{hm[:2]}:{hm[2:]}"), s[2], scores)


def load_tm(src: Path = TM_SRC, years=YEARS, cap: str = md.DATE_CAP) -> tuple[dict[str, TMRec], dict]:
    """2020〜2024 のフォルダの TM。同じレースが 2 行あれば後の行(ファイル名の順)。日付の上限を越える行は読まずに数える。"""
    out, info = {}, {"files": 0, "lines": 0, "kubun": Counter(), "skipped_other": 0, "over_cap": 0, "duplicates": 0}
    h = hashlib.sha256()
    for y in years:
        for f in sorted((src / str(y)).glob("TM*.DAT")):
            b = f.read_bytes()
            h.update(f.name.encode() + b)
            info["files"] += 1
            for line in b.decode("cp932", errors="replace").splitlines():
                info["lines"] += 1
                r = parse_tm_line(line)
                if r is None:
                    info["skipped_other"] += 1
                    continue
                if r.date > cap:
                    info["over_cap"] += 1
                    continue
                info["kubun"][r.kubun] += 1
                info["duplicates"] += r.race_id in out
                out[r.race_id] = r
    info["kubun"] = dict(info["kubun"])
    info["sha256"] = h.hexdigest()
    info["races"] = len(out)
    return out, info


def tm_z(rec: TMRec, nums: list[int]) -> np.ndarray | None:
    """T−10 で生きている馬の点数のレース内の標準化(1 列)。点数の無い馬がいれば None。"""
    if any(n not in rec.scores for n in nums):
        return None
    v = np.array([rec.scores[n] for n in nums], dtype=float)
    sd = v.std()
    return ((v - v.mean()) / sd if sd > 0 else np.zeros_like(v)).reshape(-1, 1)


def tm_ranks(rec: TMRec, nums: list[int]) -> np.ndarray:
    """点数の高い順の順位(1 始まり、同点は馬番の小さい方が上)。"""
    order = sorted(nums, key=lambda n: (-rec.scores[n], n))
    rk = {n: i + 1 for i, n in enumerate(order)}
    return np.array([rk[n] for n in nums])


def tm_usable(rec: TMRec | None, nums: list[int], at: str | None) -> str:
    """そのレースで TM を使えるか: ok / no_tm / missing_horse / made_after_t10(作成時刻 > 使った T−10 の行の発表時刻)。"""
    if rec is None:
        return "no_tm"
    if any(n not in rec.scores for n in nums):
        return "missing_horse"
    if at is None or datetime.fromisoformat(rec.made_at) > datetime.fromisoformat(at):
        return "made_after_t10"
    return "ok"


# ---- counts(TM と発走予定の表だけ)------------------------------------------------------------
def run_counts() -> dict:
    tm, info = load_tm()
    races = json.loads(POST_TABLE.read_text(encoding="utf-8"))["races"]
    by_year, lead = {}, []
    for rid, r in tm.items():
        y = by_year.setdefault(rid[:4], {"tm_races": 0, "with_post": 0, "made_after_post_minus_10": 0})
        y["tm_races"] += 1
        p = races.get(rid)
        if p and p.get("post"):
            y["with_post"] += 1
            m = md.minutes_between(r.made_at, md.post_iso(p["date"], p["post"]))
            lead.append(m)
            y["made_after_post_minus_10"] += m < 10
    post_years = Counter(rid[:4] for rid, p in races.items() if p.get("post") and "2020" <= rid[:4] <= "2024")
    for y, n in post_years.items():
        by_year.setdefault(y, {"tm_races": 0})["post_races"] = n
    q = np.quantile(lead, [0, 0.01, 0.05, 0.5, 0.95, 0.99, 1]).tolist() if lead else []
    out = {"kind": "counts", "made_at": datetime.now(md.JST).isoformat(timespec="seconds"), "tm": info, "by_year": by_year,
           "minutes_post_minus_made": {"q": dict(zip(["min", "p01", "p05", "p50", "p95", "p99", "max"], q)), "n": len(lead)},
           "note": "着順・オッズは読んでいない。発走予定は phase146 の post_times.json"}
    _write(COUNTS, out)
    return out


def _write(p: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=mde._json_default), encoding="utf-8")


# ---- 当てはめ ----------------------------------------------------------------------------------
class Rows:
    """1 つの集合(期間)の設計行列の部品: phase131 の blocks + tm_z。"""

    def __init__(self, drs: list[md.DRace], ys: list[dict], knots: np.ndarray, tmz: dict[str, np.ndarray]):
        self.drs, self.ys = drs, ys
        self.blocks = [md.blocks(d, knots) for d in drs]
        self.tmz = [tmz[d.race_id] for d in drs]
        self.dates = [d.date for d in drs]

    def rows(self, groups: tuple[str, ...], use_tm: bool) -> list[m2.RaceRow]:
        out = []
        for d, b, z, y in zip(self.drs, self.blocks, self.tmz, self.ys):
            X = np.hstack([b["M0"]] + [b[g] for g in groups] + ([z] if use_tm else []))
            out.append(m2.RaceRow(race_id=d.race_id, date=d.date, keys=d.keys, X=X, finish=y, horse_numbers=dict(zip(d.keys, d.nums)),
                                  win_odds={}, conditions=None, race_name=None, no_history_share=0.0, a1_scores=[]))
        return out


def compare(sp: dict, tmz: dict, groups: tuple[str, ...], cfg: dict) -> dict:
    """base(M0 + groups)対 new(+ tm_z)。L2 は各モデル別に valid_a(2023)で選ぶ。量は valid_b(2024)・参考に valid_a。"""
    grid, stage = tuple(cfg["fit"]["l2_grid"]), tuple(cfg["fit"]["stage_weights"])
    (dtr, ytr), (dva, yva), (dvb, yvb) = sp["train"], sp["valid_a"], sp["valid_b"]
    knots = md.knots_of([np.log(d.q) for d in dtr])
    rtr, rva, rvb = Rows(dtr, ytr, knots, tmz), Rows(dva, yva, knots, tmz), Rows(dvb, yvb, knots, tmz)
    res, models = {}, {}
    for name, use in (("base", False), ("new", True)):
        l2, m, sc = mde.fit_l2(rtr.rows(groups, use), rva.rows(groups, use), grid, stage)
        models[name] = (m, use)
        res[name] = {"l2": l2, "l2_scores": sc, "coef_last": float(m.coef[-1]) if use else None,
                     "logloss_a": float(mde.ll_of(m, rva.rows(groups, use)).mean()),
                     "logloss_b": float(mde.ll_of(m, rvb.rows(groups, use)).mean())}
    ll = {p: {nm: mde.ll_of(models[nm][0], r.rows(groups, models[nm][1])) for nm in models} for p, r in (("a", rva), ("b", rvb))}
    res["effect_b"] = mde.diff_stats(ll["b"]["base"], ll["b"]["new"], rvb.dates)
    res["effect_a_ref"] = mde.diff_stats(ll["a"]["base"], ll["a"]["new"], rva.dates)
    res["rows"] = {"train": len(dtr), "valid_a": len(dva), "valid_b": len(dvb)}
    res["_models"], res["_knots"], res["_rvb"] = models, knots, rvb
    return res


# ---- 記述 --------------------------------------------------------------------------------------
def _stats(mask, act1, q, act3, e3, roi_odds, refunded) -> dict:
    m = mask & ~refunded
    n = int(mask.sum())
    return {"n": n, "refunded": int((mask & refunded).sum()),
            "win_actual": float(act1[mask].mean()) if n else None, "win_q": float(q[mask].mean()) if n else None,
            "top3_actual": float(act3[mask].mean()) if n else None, "top3_expected_ma": float(e3[mask].mean()) if n else None,
            "top3_diff_pt": float((act3[mask] - e3[mask]).mean() * 100) if n else None,
            "win_roi_final_pct": float((roi_odds[m] * act1[m]).sum() / m.sum() * 100) if m.sum() else None}


def describe_sets(drs, ys, tm: dict, exp3: dict, bases: dict) -> dict:
    """年ごと: 割安の候補・危ない人気馬の候補と、同じ人気の帯の全馬。回収率は確定の単勝 × 勝ち(T−10 の後の取消は返還)。"""
    cols = {k: [] for k in ("year", "pop", "tmr", "half", "act1", "act3", "q", "e3", "odds", "ref")}
    for d, y in zip(drs, ys):
        pop, tmr = md.pop_ranks(d.q, d.nums), tm_ranks(tm[d.race_id], d.nums)
        for j, (k, n) in enumerate(zip(d.keys, d.nums)):
            fo = bases[d.race_id].horses[n].final_odds
            cols["year"].append(d.date[:4]); cols["pop"].append(pop[j]); cols["tmr"].append(tmr[j]); cols["half"].append(d.n / 2)
            cols["act1"].append(1.0 if y[k] == 1 else 0.0); cols["act3"].append(1.0 if y[k] <= 3 else 0.0)
            cols["q"].append(float(d.q[j])); cols["e3"].append(exp3[(d.race_id, k)])
            cols["odds"].append(float(fo) if fo else 0.0); cols["ref"].append(not fo)
    c = {k: np.array(v) for k, v in cols.items()}
    out = {}
    for yv in sorted(set(cols["year"])) + ["all"]:
        ym = np.ones(len(c["year"]), bool) if yv == "all" else c["year"] == yv
        args = (c["act1"], c["q"], c["act3"], c["e3"], c["odds"], c["ref"])
        out[yv] = {"under": _stats(ym & (c["tmr"] <= UNDER_TM_TOP) & (c["pop"] >= UNDER_POP_MIN), *args),
                   "pop6plus_all": _stats(ym & (c["pop"] >= UNDER_POP_MIN), *args),
                   "fade": _stats(ym & (c["pop"] <= FADE_POP_MAX) & (c["tmr"] > c["half"]), *args),
                   "pop1to3_all": _stats(ym & (c["pop"] <= FADE_POP_MAX), *args)}
    return out


def describe_tails(cmp: dict, exp3: dict, bases: dict, tail: float) -> dict:
    """V1 の 2024: (M0 + tm_z の勝率 ÷ q)の上下 10% の馬。"""
    rvb = cmp["_rvb"]
    m, use = cmp["_models"]["new"]
    probs = tn.probs_of(m, rvb.rows((), use))
    ratio, act1, act3, q, e3, odds, ref = [], [], [], [], [], [], []
    for d, y, pw in zip(rvb.drs, rvb.ys, probs):
        for j, (k, n) in enumerate(zip(d.keys, d.nums)):
            fo = bases[d.race_id].horses[n].final_odds
            ratio.append(float(pw[j] / d.q[j])); act1.append(1.0 if y[k] == 1 else 0.0); act3.append(1.0 if y[k] <= 3 else 0.0)
            q.append(float(d.q[j])); e3.append(exp3[(d.race_id, k)]); odds.append(float(fo) if fo else 0.0); ref.append(not fo)
    ratio = np.array(ratio)
    args = tuple(np.array(v) for v in (act1, q, act3, e3, odds)) + (np.array(ref),)
    hi, lo = np.quantile(ratio, 1 - tail), np.quantile(ratio, tail)
    return {"cut": {"top": float(hi), "bottom": float(lo)}, "top": _stats(ratio >= hi, *args), "bottom": _stats(ratio <= lo, *args),
            "all": _stats(np.ones(len(ratio), bool), *args)}


# ---- run ---------------------------------------------------------------------------------------
def filter_tm(samples: list[md.DRace], ys: list[dict], tm: dict, at_of: dict[str, str | None]) -> tuple[list, list, dict, dict]:
    keep, yy, z, why = [], [], {}, Counter()
    for d, y in zip(samples, ys):
        r = tm_usable(tm.get(d.race_id), d.nums, at_of.get(d.race_id))
        why[r] += 1
        if r == "ok":
            keep.append(d); yy.append(y); z[d.race_id] = tm_z(tm[d.race_id], d.nums)
    return keep, yy, z, dict(why)


def run_explore() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT} がある(run は 1 回だけ)")
    head, dirty = mde.git_state()
    if not mde.committed_clean(THIS):
        raise SystemExit("このスクリプトに未コミットの変更がある")
    cfg, cfg_sha = mde.load_config()
    quiet = mde.check_quiet_time(cfg)
    t0 = time.time()
    tn.check_central_freeze()
    tm, tm_info = load_tm()
    data = mde.load_all(cfg, store_finish=True)
    samples, ys, y_drop = {}, {}, {}
    for v in ("main", "final"):
        keep, yy, c = [], [], Counter()
        for d in data["samples"][v]:
            y, why = mde.real_y(data["bases"][d.race_id], d)
            c[why] += 1
            if y is not None:
                keep.append(d); yy.append(y)
        samples[v], ys[v], y_drop[v] = keep, yy, dict(c)
    at_main = {d.race_id: d.at for d in samples["main"]}  # 確定の版も主の T−10 の行の時刻で守る
    f_main = filter_tm(samples["main"], ys["main"], tm, at_main)
    f_final = filter_tm(samples["final"], ys["final"], tm, at_main)
    sp = mde.split(f_main[0], f_main[1], cfg)
    spf = mde.split(f_final[0], f_final[1], cfg)
    v1 = compare(sp, f_main[2], (), cfg)
    v2 = compare(sp, f_main[2], ("G3", "G2"), cfg)
    v3 = compare(spf, f_final[2], (), cfg)
    rest = (sp["valid_a"][0] + sp["valid_b"][0], sp["valid_a"][1] + sp["valid_b"][1])
    exp3, ma_par = mde.ma_expected(sp["train"], rest, cfg["periods"]["train"])
    dev = (sp["train"][0] + rest[0], sp["train"][1] + rest[1])
    sets = describe_sets(dev[0], dev[1], tm, exp3, data["bases"])
    tails = describe_tails(v1, exp3, data["bases"], cfg["describe"]["ratio_tail"])
    clean = lambda r: {k: v for k, v in r.items() if not k.startswith("_")}  # noqa: E731
    out = {"kind": "run", "made_at": datetime.now(md.JST).isoformat(timespec="seconds"), "commit": head, "dirty_other_files": dirty,
           "code_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(), "config_sha256": cfg_sha, "quiet_check": quiet,
           "tm_inputs": tm_info, "fingerprint": data["fingerprint"], "max_date_read": data["max_date_read"],
           "y_rows": y_drop, "tm_filter": {"main": f_main[3], "final": f_final[3]},
           "V1_M0_vs_M0_tm": clean(v1), "V2_D_vs_D_tm": clean(v2), "V3_final_odds_ref": clean(v3),
           "V4_2023_ref": {"V1": v1["effect_a_ref"], "V2": v2["effect_a_ref"]},
           "ma_params": ma_par, "sets_by_year": sets, "tails_V1_2024": tails, "seconds": round(time.time() - t0),
           "note": "記述(Stage 1、研究方針 15.3 A2・A6)。2021〜2024 は phase131 で結果を読んだ期間の使い回し。確認と呼ばない"}
    _write(OUT, out)
    tn.check_central_freeze()
    return out


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("counts", "run"))
    a = ap.parse_args(argv)
    out = run_counts() if a.cmd == "counts" else run_explore()
    if a.cmd == "counts":
        print(json.dumps({"tm": {k: out["tm"][k] for k in ("files", "races", "kubun", "duplicates", "over_cap")},
                          "by_year": out["by_year"], "lead": out["minutes_post_minus_made"]}, ensure_ascii=False, default=mde._json_default))
    else:
        s = {k: out[k]["effect_b"] for k in ("V1_M0_vs_M0_tm", "V2_D_vs_D_tm", "V3_final_odds_ref")}
        print(json.dumps({"effect_b": s, "tm_filter": out["tm_filter"], "seconds": out["seconds"]}, ensure_ascii=False, default=mde._json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
