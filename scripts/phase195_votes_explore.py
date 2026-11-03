"""phase195 確定票数(TARGET の HY_DATA = JV-Data の H1・H6)の券種の間の票のずれは、確定の単勝の市場に上乗せするか(記述、Stage 1)。
設計 reports/phase195_votes_design.md。読み取りのみ・ネットワークなし。C:\\TFJV は読むだけ。どの DB にも書かない
(出力は reports/phase195_logs/ の JSON だけ)。

使い方:
  uv run python scripts/phase195_votes_explore.py counts   票のファイルだけ(着順・オッズ・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase195_votes_explore.py run      本物の着順で 1 回(keiba.db は平日の夜だけ。votes_explore.json があれば止まる)

- 市場・着順は phase131 の market_d_explore.load_all の確定の版(確定オッズの q)。複勝の払戻は TARGET の SE_DATA の SH(HR)。
- 票・払戻は 2021〜2024 のフォルダだけ開く。2025 以降は読まない(使い切り・取り置き 2026-01〜09)。
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_d_explore as mde  # noqa: E402
import train_nar as tn  # noqa: E402
from jvhist import records as jr  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402

HY_SRC = Path(r"C:\TFJV\HY_DATA")
SE_SRC = Path(r"C:\TFJV\SE_DATA")
YEARS = range(2021, 2025)  # 開くフォルダ(2025 以降は開かない)
LOGS = ROOT / "reports" / "phase195_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "votes_explore.json"
THIS = Path(__file__).resolve()
MAX_H = 18
# TARGET の HY{k} の 1 レースの区画: (見出しの長さ, 4 バイトの整数の数)。見出しは H1・H6 の先頭 + 票数合計 + 返還票数合計
LAYOUT = {1: (149, 92), 2: (105, 153), 3: (105, 153), 4: (105, 306), 5: (105, 816), 6: (72, 4896)}
TOTALS = {1: (("tan", 83, 0, 28), ("fuku", 94, 28, 56), ("waku", 105, 56, 92)), 2: (("umaren", 83, 0, 153),), 3: (("wide", 83, 0, 153),),
          4: (("umatan", 83, 0, 306),), 5: (("trio", 83, 0, 816),), 6: (("trifecta", 50, 0, 4896),)}  # (名前, 見出しの合計の位置, 整数の範囲)
PAIRS = np.array(list(itertools.combinations(range(1, MAX_H + 1), 2)))
PERM2 = np.array([p for p in itertools.permutations(range(1, MAX_H + 1), 2)])
TRIOS = np.array(list(itertools.combinations(range(1, MAX_H + 1), 3)))
PERM3 = np.array([p for p in itertools.permutations(range(1, MAX_H + 1), 3)])
_PAIR_POS = {tuple(p): i for i, p in enumerate(PAIRS)}
_TRIO_POS = {tuple(t): i for i, t in enumerate(TRIOS)}
PERM2_TO_PAIR = np.array([_PAIR_POS[tuple(sorted(p))] for p in PERM2])  # 検算用: 馬単の組 → 馬連の組の位置
PERM3_TO_TRIO = np.array([_TRIO_POS[tuple(sorted(p))] for p in PERM3])  # 検算用: 3連単の組 → 3連複の組の位置
COMBO_POOLS = {"umaren": (2, PAIRS, False), "wide": (3, PAIRS, False), "umatan1": (4, PERM2, True),
               "trio": (5, TRIOS, False), "trifecta1": (6, PERM3, True)}  # 券種 → (k, 組の表, 1 着側だけか)
POOLS = ("fuku",) + tuple(COMBO_POOLS)
SALE_FLAGS = {"tan": (1, 31), "fuku": (1, 32), "umaren": (1, 34), "wide": (1, 35), "umatan1": (1, 36), "trio": (1, 37), "trifecta1": (6, 31)}
FLOOR = 0.5  # 票の割合の下限(0.5 票 = 50 円)
UNDER_POP_MIN, UNDER_GAP = 6, 3  # 穴の過剰票: 6 番人気以下 × 券種の順位 ≤ 人気 − 3
FADE_POP_MAX, FADE_GAP = 3, 2  # 人気の過少票: 1〜3 番人気 × 券種の順位 ≥ 人気 + 2


@dataclass
class VoteRace:
    race_id: str
    date: str
    status: str  # ok / 外した理由
    nums: list[int] = field(default_factory=list)  # 生きている馬(単勝の票 > 0・返還なし)
    tan: np.ndarray | None = None  # 単勝の票(nums の順)
    shares: dict[str, np.ndarray] = field(default_factory=dict)  # 券種 → 票の割合(nums の順)


def parse_block(k: int, seg: bytes) -> tuple[str, str, str, str, np.ndarray]:
    """HY{k} の 1 区画 → (race_id, 開催日, データ区分, 見出し, 整数)。形が違えば ValueError。"""
    hl, n = LAYOUT[k]
    if len(seg) != hl + 4 * n:
        raise ValueError(f"区画の長さ {len(seg)}")
    head = seg[:hl].decode("ascii")
    if head[:2] != ("H6" if k == 6 else "H1"):
        raise ValueError(f"種別 {head[:2]!r}")
    y, mmdd = head[11:15], head[15:19]
    if not (y + mmdd + head[19:27]).isdigit():
        raise ValueError("キーに数字以外")
    ints = np.frombuffer(seg, dtype="<i4", count=n, offset=hl).astype(np.int64)
    return y + head[19:27], f"{y}-{mmdd[:2]}-{mmdd[2:]}", head[2], head, ints


def sum_checks(k: int, head: str, ints: np.ndarray) -> list[tuple[str, str]]:
    """票の和(正の値)と見出しの合計(返還を含む)の一致: [(券種, ok/ng/blank)]。"""
    out = []
    for name, pos, a, b in TOTALS[k]:
        t = head[pos:pos + 11].strip()
        s = int(ints[a:b][ints[a:b] > 0].sum())
        out.append((name, "blank" if not t else ("ok" if t.isdigit() and int(t) == s else "ng")))
    return out


def _floor_share(x: np.ndarray, total: float) -> np.ndarray:
    return np.maximum(x.astype(float), FLOOR) / total


def combo_share(votes: np.ndarray, table: np.ndarray, nums: list[int], first_only: bool) -> np.ndarray | None:
    """生きている馬だけの組で、その馬を含む組(1 着側だけなら先頭がその馬の組)の票の和 ÷ 票の和。組の票に負があれば None。"""
    alive = np.zeros(MAX_H + 1, bool)
    alive[nums] = True
    mask = alive[table].all(axis=1)
    v = votes[mask].astype(float)
    if (v < 0).any() or v.sum() <= 0:
        return None
    t = table[mask]
    acc = sum(np.bincount(t[:, c], weights=v, minlength=MAX_H + 1) for c in ([0] if first_only else range(t.shape[1])))
    return _floor_share(acc[nums], v.sum())


def build_race(rid: str, date: str, blocks: dict[int, tuple[str, str, np.ndarray]]) -> VoteRace:
    """6 つの区画 → VoteRace。外すときは status に理由。"""
    for k in range(1, 7):
        if k not in blocks:
            return VoteRace(rid, date, f"missing_hy{k}")
    kub = {blocks[k][0] for k in blocks}
    if "9" in kub or "0" in kub:
        return VoteRace(rid, date, "cancelled_or_deleted")
    if any(blocks[k][1][pos] != "7" for k, pos in SALE_FLAGS.values()):
        return VoteRace(rid, date, "not_sold")
    h1, ints1 = blocks[1][1], blocks[1][2]
    tan_all, fuku_all, refund = ints1[:28], ints1[28:56], h1[39:67]
    nums = [i + 1 for i in range(28) if tan_all[i] > 0 and refund[i] == "0"]
    if len(nums) < 2:
        return VoteRace(rid, date, "empty")
    if max(nums) > MAX_H:
        return VoteRace(rid, date, "over18")
    idx = np.array(nums) - 1
    if (fuku_all[idx] < 0).any() or fuku_all[idx].sum() <= 0:
        return VoteRace(rid, date, "bad_fuku")
    shares = {"fuku": _floor_share(fuku_all[idx], float(fuku_all[idx].sum()))}
    for pool, (k, table, first) in COMBO_POOLS.items():
        s = combo_share(blocks[k][2], table, nums, first)
        if s is None:
            return VoteRace(rid, date, f"bad_{pool}")
        shares[pool] = s
    return VoteRace(rid, date, "ok", nums, tan_all[idx].astype(float), shares)


def order_check(blocks: dict[int, tuple[str, str, np.ndarray]]) -> dict:
    """組の並びの検算(着順を使わない): 有効な位置 = 馬番 ≤ 頭数の組(取消なしだけ)・馬単の表裏の和 対 馬連・3連単の並べ替えの和 対 3連複。"""
    h1 = blocks[1][1]
    n_reg, n_run = int(h1[27:29]), int(h1[29:31])
    out = {}
    if h1[39:67] == "0" * 28 and n_reg == n_run:
        exp = {2: (PAIRS <= n_run).all(1), 5: (TRIOS <= n_run).all(1), 6: (PERM3 <= n_run).all(1)}
        out["pattern_ok"] = all(np.array_equal(blocks[k][2] >= 0, e) for k, e in exp.items())
    for name, (ka, kb, to) in (("corr_umaren_umatan", (2, 4, PERM2_TO_PAIR)), ("corr_trio_trifecta", (5, 6, PERM3_TO_TRIO))):
        a, b = blocks[ka][2].astype(float), blocks[kb][2].astype(float)
        agg = np.bincount(to[b > 0], weights=b[b > 0], minlength=len(a))
        m = (a > 0) & (agg > 0)
        if m.sum() > 5:
            out[name] = float(np.corrcoef(np.log(a[m]), np.log(agg[m]))[0, 1])
    return out


def load_votes(src: Path = HY_SRC, years=YEARS, cap: str = md.DATE_CAP, check_every: int = 0) -> tuple[dict[str, VoteRace], dict]:
    """2021〜2024 のフォルダの HY1〜HY6。年ごとに区画を集めて VoteRace にする(整数の並びは年をまたいで持たない)。"""
    out: dict[str, VoteRace] = {}
    info = {"files": Counter(), "blocks": Counter(), "bad_blocks": 0, "len_mismatch_files": [], "over_cap": 0, "duplicates": 0,
            "sum_check": Counter(), "order_check": []}
    h = hashlib.sha256()
    for y in years:
        raw: dict[str, dict] = {}
        for k in range(1, 7):
            hl, n = LAYOUT[k]
            L = hl + 4 * n
            for f in sorted((src / str(y)).glob(f"HY{k}*.DAT")):
                b = f.read_bytes()
                h.update(f.name.encode() + b)
                info["files"][k] += 1
                if len(b) % L:
                    info["len_mismatch_files"].append(f.name)
                    continue
                for o in range(0, len(b), L):
                    try:
                        rid, date, kubun, head, ints = parse_block(k, b[o:o + L])
                    except (ValueError, UnicodeDecodeError):
                        info["bad_blocks"] += 1
                        continue
                    if date > cap:
                        info["over_cap"] += 1
                        continue
                    info["blocks"][k] += 1
                    for name, st in sum_checks(k, head, ints):
                        info["sum_check"][f"{name}_{st}"] += 1
                    r = raw.setdefault(rid, {"date": date, "blocks": {}})
                    info["duplicates"] += k in r["blocks"]
                    r["blocks"][k] = (kubun, head, ints)
        for i, (rid, r) in enumerate(sorted(raw.items())):
            out[rid] = build_race(rid, r["date"], r["blocks"])
            if check_every and i % check_every == 0 and all(k in r["blocks"] for k in range(1, 7)):
                info["order_check"].append(order_check(r["blocks"]))
    info["files"], info["blocks"], info["sum_check"] = dict(info["files"]), dict(info["blocks"]), dict(info["sum_check"])
    info["sha256"] = h.hexdigest()
    info["races"] = len(out)
    info["status"] = dict(Counter(v.status for v in out.values()))
    return out, info


def set_masks(vr: VoteRace) -> dict[str, np.ndarray]:
    """記述の集合(当てはめに依らない)。人気・順位は票の多い順(同数は馬番の小さい方が上)。"""
    pop = md.pop_ranks(vr.tan, vr.nums)
    out = {"pop6plus_all": pop >= UNDER_POP_MIN, "pop1to3_all": pop <= FADE_POP_MAX}
    for p in POOLS:
        rk = md.pop_ranks(vr.shares[p], vr.nums)
        out[f"under_{p}"] = (pop >= UNDER_POP_MIN) & (rk <= pop - UNDER_GAP)
        out[f"fade_{p}"] = (pop <= FADE_POP_MAX) & (rk >= pop + FADE_GAP)
    return out


def features(vr: VoteRace, pools: tuple[str, ...]) -> np.ndarray:
    """券種ごとの log(票の割合) をレース内で平均 0(列 = pools の順)。"""
    cols = []
    for p in pools:
        x = np.log(vr.shares[p])
        cols.append(x - x.mean())
    return np.column_stack(cols)


def load_place_pay(src: Path = SE_SRC, years=YEARS, cap: str = md.DATE_CAP) -> tuple[dict[str, dict], dict]:
    """SH*.DAT(HR)の複勝の払戻と返還の馬番。同じレースは後の行(ファイル名の順)。削除(区分 0)は読まない。"""
    out, info = {}, Counter()
    h = hashlib.sha256()
    for y in years:
        for f in sorted((src / str(y)).glob("SH*.DAT")):
            b = f.read_bytes()
            h.update(f.name.encode() + b)
            info["files"] += 1
            for line in b.split(b"\n"):
                line = line.rstrip(b"\r")
                if not line.strip(b" "):
                    continue
                if line[:2] != b"HR":
                    info["other_type"] += 1
                    continue
                try:
                    hr = jr.parse_hr(line)
                except jr.ParseError:
                    info["bad"] += 1
                    continue
                if hr.date > cap:
                    info["over_cap"] += 1
                    continue
                if hr.kind == "0":
                    info["deleted"] += 1
                    continue
                out[hr.race_id] = {"place": {int(p.combination): p.payout_yen for p in hr.payouts if p.bet_type == "複勝"},
                                   "refunded": set(hr.refunded)}
                info["records"] += 1
    return out, {**dict(info), "sha256": h.hexdigest(), "races": len(out)}


# ---- counts(票だけ)----------------------------------------------------------------------------
def run_counts() -> dict:
    votes, info = load_votes(check_every=10)
    oc = info.pop("order_check")
    q = lambda xs: np.quantile(xs, [0, 0.05, 0.5]).round(4).tolist() if xs else []  # noqa: E731
    order = {"n": len(oc), "pattern": dict(Counter(str(c["pattern_ok"]) for c in oc if "pattern_ok" in c)),
             "corr_umaren_umatan_min_p05_median": q([c["corr_umaren_umatan"] for c in oc if "corr_umaren_umatan" in c]),
             "corr_trio_trifecta_min_p05_median": q([c["corr_trio_trifecta"] for c in oc if "corr_trio_trifecta" in c])}
    by_year = {}
    for vr in votes.values():
        y = by_year.setdefault(vr.date[:4], {"races": 0, "status": Counter(), "horses_ok": 0, "sets": Counter()})
        y["races"] += 1
        y["status"][vr.status] += 1
        if vr.status == "ok":
            y["horses_ok"] += len(vr.nums)
            for name, m in set_masks(vr).items():
                y["sets"][name] += int(m.sum())
    for y in by_year.values():
        y["status"], y["sets"] = dict(y["status"]), dict(y["sets"])
    out = {"kind": "counts", "made_at": datetime.now(md.JST).isoformat(timespec="seconds"), "votes": info, "order_check": order,
           "by_year": by_year, "note": "着順・オッズ・払戻は読んでいない。記述の集合の頭数は票だけで決まる"}
    _write(COUNTS, out)
    return out


def _write(p: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=mde._json_default), encoding="utf-8")


# ---- 当てはめ ----------------------------------------------------------------------------------
class Rows:
    """1 つの集合(期間)の設計行列の部品: phase131 の blocks + 票の列。"""

    def __init__(self, drs: list[md.DRace], ys: list[dict], knots: np.ndarray, votes: dict[str, VoteRace]):
        self.drs, self.ys = drs, ys
        self.blocks = [md.blocks(d, knots) for d in drs]
        self.votes = [votes[d.race_id] for d in drs]
        self.dates = [d.date for d in drs]

    def rows(self, pools: tuple[str, ...]) -> list[m2.RaceRow]:
        out = []
        for d, b, v, y in zip(self.drs, self.blocks, self.votes, self.ys):
            X = np.hstack([b["M0"]] + ([features(v, pools)] if pools else []))
            out.append(m2.RaceRow(race_id=d.race_id, date=d.date, keys=d.keys, X=X, finish=y, horse_numbers=dict(zip(d.keys, d.nums)),
                                  win_odds={}, conditions=None, race_name=None, no_history_share=0.0, a1_scores=[]))
        return out


def compare_all(sp: dict, votes: dict, versions: dict[str, tuple[str, ...]], cfg: dict) -> dict:
    """base(M0f)対 各版(+ 票の列)。base は 1 回だけ当てる。L2 は各モデル別に valid_a(2023)で選ぶ。量は valid_b(2024)・参考に valid_a。"""
    grid, stage = tuple(cfg["fit"]["l2_grid"]), tuple(cfg["fit"]["stage_weights"])
    (dtr, ytr), (dva, yva), (dvb, yvb) = sp["train"], sp["valid_a"], sp["valid_b"]
    knots = md.knots_of([np.log(d.q) for d in dtr])
    rtr, rva, rvb = Rows(dtr, ytr, knots, votes), Rows(dva, yva, knots, votes), Rows(dvb, yvb, knots, votes)

    def fit(pools):
        l2, m, sc = mde.fit_l2(rtr.rows(pools), rva.rows(pools), grid, stage)
        ll_a, ll_b = mde.ll_of(m, rva.rows(pools)), mde.ll_of(m, rvb.rows(pools))
        return {"l2": l2, "l2_scores": sc, "model": m, "ll_a": ll_a, "ll_b": ll_b}

    base = fit(())
    res = {"base": {"l2": base["l2"], "logloss_a": float(base["ll_a"].mean()), "logloss_b": float(base["ll_b"].mean())},
           "rows": {"train": len(dtr), "valid_a": len(dva), "valid_b": len(dvb)}}
    models = {}
    for name, pools in versions.items():
        f = fit(pools)
        k = len(pools)
        res[name] = {"pools": list(pools), "l2": f["l2"], "l2_scores": f["l2_scores"],
                     "coef_pools": dict(zip(pools, (float(c) for c in f["model"].coef[-k:]))),
                     "logloss_a": float(f["ll_a"].mean()), "logloss_b": float(f["ll_b"].mean()),
                     "effect_b": mde.diff_stats(base["ll_b"], f["ll_b"], rvb.dates),
                     "effect_a_ref": mde.diff_stats(base["ll_a"], f["ll_a"], rva.dates)}
        models[name] = f["model"]
    return {"results": res, "_models": models, "_rows": {"valid_a": rva, "valid_b": rvb}}


# ---- 記述 --------------------------------------------------------------------------------------
@dataclass
class Cols:
    year: np.ndarray
    act1: np.ndarray
    act3: np.ndarray
    q: np.ndarray
    e3: np.ndarray
    win_odds: np.ndarray
    place_yen: np.ndarray
    refunded: np.ndarray


def horse_cols(drs, ys, exp3: dict, bases: dict, pay: dict) -> tuple[Cols, list[tuple[str, int]]]:
    """馬ごとの列(drs の順)。返還 = 確定オッズが無いか HR の返還。複勝の払戻は HR の 100 円あたりの円(無ければ 0)。"""
    c = {k: [] for k in ("year", "act1", "act3", "q", "e3", "win_odds", "place_yen", "refunded")}
    keys = []
    for d, y in zip(drs, ys):
        pr = pay.get(d.race_id, {"place": {}, "refunded": set()})
        for j, (k, n) in enumerate(zip(d.keys, d.nums)):
            fo = bases[d.race_id].horses[n].final_odds
            c["year"].append(d.date[:4]); c["act1"].append(1.0 if y[k] == 1 else 0.0); c["act3"].append(1.0 if y[k] <= 3 else 0.0)
            c["q"].append(float(d.q[j])); c["e3"].append(exp3[(d.race_id, k)]); c["win_odds"].append(float(fo) if fo else 0.0)
            c["place_yen"].append(float(pr["place"].get(n, 0))); c["refunded"].append((not fo) or n in pr["refunded"])
            keys.append((d.race_id, n))
    return Cols(**{k: np.array(v) for k, v in c.items()}), keys


def _stats(mask: np.ndarray, c: Cols) -> dict:
    n = int(mask.sum())
    m = mask & ~c.refunded
    nb = int(m.sum())
    mean = lambda v: float(v[mask].mean()) if n else None  # noqa: E731
    return {"n": n, "refunded": int((mask & c.refunded).sum()),
            "win_actual": mean(c.act1), "win_q": mean(c.q), "top3_actual": mean(c.act3), "top3_expected_ma": mean(c.e3),
            "top3_diff_pt": float((c.act3[mask] - c.e3[mask]).mean() * 100) if n else None,
            "win_roi_final_pct": float((c.win_odds[m] * c.act1[m]).sum() / nb * 100) if nb else None,
            "place_roi_final_pct": float(c.place_yen[m].sum() / nb) if nb else None}


def describe_sets(drs, ys, votes: dict, c: Cols) -> dict:
    """年ごと: 穴の過剰票・人気の過少票(券種ごと)と比べる帯。回収率は確定(確定の票で選ぶので買えない、参考)。"""
    masks: dict[str, list] = {}
    for d in drs:
        for name, m in set_masks(votes[d.race_id]).items():
            masks.setdefault(name, []).append(m)
    mk = {name: np.concatenate(v) for name, v in masks.items()}
    out = {}
    for yv in sorted(set(c.year.tolist())) + ["all"]:
        ym = np.ones(len(c.year), bool) if yv == "all" else c.year == yv
        out[yv] = {name: _stats(ym & m, c) for name, m in mk.items()}
    return out


def describe_tails(cmp: dict, period: str, c: Cols, keys: list[tuple[str, int]], tail: float) -> dict:
    """V1 の「勝率 ÷ q」の上下 tail(境はその期間の分位)。c・keys は 2021〜2024 の全馬、その期間の馬だけを使う。"""
    rows_obj = cmp["_rows"][period]
    m = cmp["_models"]["V1"]
    probs = tn.probs_of(m, rows_obj.rows(POOLS))
    pos = {k: i for i, k in enumerate(keys)}
    idx, ratio = [], []
    for d, pw in zip(rows_obj.drs, probs):
        for j, n in enumerate(d.nums):
            idx.append(pos[(d.race_id, n)])
            ratio.append(float(pw[j] / d.q[j]))
    idx, ratio = np.array(idx), np.array(ratio)
    sub = Cols(**{k: getattr(c, k)[idx] for k in Cols.__dataclass_fields__})
    hi, lo = np.quantile(ratio, 1 - tail), np.quantile(ratio, tail)
    return {"cut": {"top": float(hi), "bottom": float(lo)}, "top": _stats(ratio >= hi, sub), "bottom": _stats(ratio <= lo, sub),
            "all": _stats(np.ones(len(ratio), bool), sub)}


# ---- run ---------------------------------------------------------------------------------------
VERSIONS = {"V1": POOLS, **{f"V{i + 2}_{p}": (p,) for i, p in enumerate(POOLS)}}


def filter_votes(samples: list[md.DRace], ys: list[dict], votes: dict[str, VoteRace]) -> tuple[list, list, dict]:
    keep, yy, why = [], [], Counter()
    for d, y in zip(samples, ys):
        v = votes.get(d.race_id)
        r = "no_votes" if v is None else (v.status if v.status != "ok" else ("ok" if v.nums == list(d.nums) else "horse_set_mismatch"))
        why[r] += 1
        if r == "ok":
            keep.append(d); yy.append(y)
    return keep, yy, dict(why)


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
    votes, v_info = load_votes()
    v_info.pop("order_check")
    pay, pay_info = load_place_pay()
    data = mde.load_all(cfg, store_finish=True)
    samples, ys, y_drop = [], [], Counter()
    for d in data["samples"]["final"]:
        y, why = mde.real_y(data["bases"][d.race_id], d)
        y_drop[why] += 1
        if y is not None:
            samples.append(d); ys.append(y)
    keep, yy, why = filter_votes(samples, ys, votes)
    sp = mde.split(keep, yy, cfg)
    cmp = compare_all(sp, votes, VERSIONS, cfg)
    rest = (sp["valid_a"][0] + sp["valid_b"][0], sp["valid_a"][1] + sp["valid_b"][1])
    exp3, ma_par = mde.ma_expected(sp["train"], rest, cfg["periods"]["train"])
    dev = (sp["train"][0] + rest[0], sp["train"][1] + rest[1])
    cols, keys = horse_cols(dev[0], dev[1], exp3, data["bases"], pay)
    sets = describe_sets(dev[0], dev[1], votes, cols)
    tail = cfg["describe"]["ratio_tail"]
    tails = {"2024": describe_tails(cmp, "valid_b", cols, keys, tail), "2023_ref": describe_tails(cmp, "valid_a", cols, keys, tail)}
    out = {"kind": "run", "made_at": datetime.now(md.JST).isoformat(timespec="seconds"), "commit": head, "dirty_other_files": dirty,
           "code_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(), "config_sha256": cfg_sha, "quiet_check": quiet,
           "votes_inputs": v_info, "place_pay_inputs": pay_info, "fingerprint": data["fingerprint"], "max_date_read": data["max_date_read"],
           "y_rows": dict(y_drop), "votes_filter": why, "compare": cmp["results"], "ma_params": ma_par,
           "sets_by_year": sets, "tails_V1": tails, "seconds": round(time.time() - t0),
           "note": "記述(Stage 1、研究方針 15.3 A2・A6)。確定の票・確定オッズで選ぶので回収率は買えない(参考)。2021〜2024 は phase131 で結果を読んだ期間の使い回し。確認と呼ばない"}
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
        print(json.dumps({"votes": {k: out["votes"][k] for k in ("files", "races", "status", "bad_blocks", "duplicates", "over_cap", "sum_check")},
                          "order_check": out["order_check"],
                          "by_year": {y: {k: v[k] for k in ("races", "horses_ok", "sets")} for y, v in out["by_year"].items()}},
                         ensure_ascii=False, default=mde._json_default))
    else:
        s = {k: v["effect_b"] for k, v in out["compare"].items() if k.startswith("V")}
        print(json.dumps({"effect_b": s, "votes_filter": out["votes_filter"], "seconds": out["seconds"]}, ensure_ascii=False,
                         default=mde._json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
