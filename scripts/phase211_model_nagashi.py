"""phase211 v1.2 モデルの印の流し(○ 軸 → ▲△☆ のワイド)と割安の相手(記述、Stage 1。仮説の検定ではない)。設計 reports/phase211_partner_wide_design.md 9 章。

- 読み込みは v1.1(phase211_model_partner)と同じ: 中央 2021〜2024 の A1(phase116 の load_jra、人気は T−10 と確定)、地方は 7 章の写しから
  phase116 の load_nar と今の地方モデル(2026-01〜06 だけ)。運用中の keiba_nar.db は読まない。
- 読み取りだけ・ネットワークなし。出力 reports/phase211_logs/model_nagashi.json(あれば止まる)。
使い方: uv run python scripts/phase211_model_nagashi.py --snapshot <7 章の写しの .db>
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase116_payout_explore as p116  # noqa: E402
import phase211_model_partner as pm  # noqa: E402
import phase211_partner_wide as p211  # noqa: E402

OUT = ROOT / "reports" / "phase211_logs" / "model_nagashi.json"
VALUE_POP_MAX = 8  # 割安の相手の候補は市場の 2〜8 番人気(phase206 の 1〜8 番人気にそろえる)
FORMS = {"N2_345": "モデルの ○ 軸 → ▲△☆ のワイド 3 点(主)", "W2_345": "市場の 2 番人気軸 → 3・4・5 番人気のワイド 3 点",
         "N2_345x": "市場の 1 番人気を除いたモデルの順の 1 頭目軸 → 2〜4 頭目のワイド 3 点",
         "V23": "市場の 2〜8 番人気のうち モデル÷市場 の勝率の上位 2 頭のワイド 1 点", "W23": "市場の 2-3 番人気のワイド 1 点"}
PAIRS = (("N2_345", "W2_345"), ("N2_345x", "W2_345"), ("V23", "W23"))
FLAG_FORMS = ("N2_345", "N2_345x", "V23", "W2_345", "W23")
YEAR_FORMS = ("N2_345", "W2_345", "V23", "W23")


# ---- 判定(テストあり) -----------------------------------------------------------------------------

def marks(runners: list[dict]) -> list[int] | None:
    """全頭をモデルの 3着内の確率の順に(◎○▲△☆…、同じなら馬番の小さい方)。確率の無い馬がいれば None。"""
    if not runners or any(x.get("p_top3") is None for x in runners):
        return None
    return [x["num"] for x in sorted(runners, key=lambda x: (-x["p_top3"], x["num"]))]


def nagashi(axis: int, partners: list[int]) -> list[tuple[str, tuple[int, int]]]:
    return [("ワイド", (axis, p)) for p in partners]


def value_order(runners: list[dict], order: list[int], q: dict[int, float]) -> list[int] | None:
    """市場の 2〜8 番人気(order の 2〜8 頭目、確定で走った馬)を v = モデルの勝率 ÷ 市場の勝率 の順に(同じなら馬番の小さい方)。
    候補が 2 頭未満か、勝率の無い馬がいれば None。"""
    by = {x["num"]: x for x in runners}
    cands = [n for n in order[1:VALUE_POP_MAX] if n in by]
    if len(cands) < 2 or any(by[n].get("p_win") is None for n in cands):
        return None
    return sorted(cands, key=lambda n: (-by[n]["p_win"] / q[n], n))


def forms_for(order: list[int], mk: list[int] | None, mx: list[int] | None, vo: list[int] | None) -> dict[str, list]:
    """形 → [(券種, 馬番の組)]。order = 市場の人気の順、mk = モデルの印の順、mx = 市場の 1 番人気を除いたモデルの順、vo = 割安の順。"""
    pts = {"W2_345": nagashi(order[1], order[2:5]), "W23": [("ワイド", (order[1], order[2]))]}
    if mk is not None and len(mk) >= 5:
        pts["N2_345"] = nagashi(mk[1], mk[2:5])
    if mx is not None and len(mx) >= 4:
        pts["N2_345x"] = nagashi(mx[0], mx[1:4])
    if vo is not None:
        pts["V23"] = [("ワイド", (vo[0], vo[1]))]
    return pts


# ---- 集計 -----------------------------------------------------------------------------------------

class Tally:
    """抜けたレースの群(全体・モデルあり・印あり / なし)ごとの形、同じレースの差、印あり − なし、◎ が市場の 1 番人気の割合。"""

    def __init__(self, region: str):
        self.region = region
        self.acc = defaultdict(lambda: defaultdict(p211.Acc))
        self.diff = defaultdict(p211.Diff)
        self.flag_diff = defaultdict(p211.Diff)
        self.year = defaultdict(p211.Acc)  # (年, 形)、印のあるレースだけ
        self.honmei_is_fav = [0, 0]  # [印のあるレース, ◎ が市場の 1 番人気]
        self.why: dict[str, int] = defaultdict(int)
        self.max_date: str | None = None

    def add(self, s: dict, order: list[int], odds: dict[int, float], pay: dict, starters: set[int]):
        fav, d = order[0], s["date"]
        if not p211.is_standout(self.region, odds[fav]):
            return
        self.max_date = max(self.max_date or d, d)
        rs = s["runners"]
        tot = sum(1.0 / o for o in odds.values())
        q = {n: (1.0 / o) / tot for n, o in odds.items()}
        mk = marks(rs)
        pts = forms_for(order, mk, pm.model_order(rs, fav), value_order(rs, order, q))
        res = {f: p211.price(v, pay, starters) for f, v in pts.items()}
        flags = pm.danger_groups({x["num"]: x for x in rs}.get(fav), self.region)
        self.why["standout"] += 1
        for g in ["standout"] + (["standout_model"] if "N2_345" in pts else []) + flags:
            for f, r in res.items():
                self.acc[g][f].add(d, len(pts[f]), r)
        for a, b in PAIRS:
            if res.get(a) is not None and res.get(b) is not None:
                self.diff[f"{a}-{b}"].add(d, 100 * len(pts[a]), res[a][0], 100 * len(pts[b]), res[b][0])
        if "N2_345" in pts:
            self.honmei_is_fav[0] += 1
            self.honmei_is_fav[1] += int(mk[0] == fav)
            for f in YEAR_FORMS:
                if res.get(f) is not None:
                    self.year[(d[:4], f)].add(d, len(pts[f]), res[f])
        for g in flags:
            name, yn = g.rsplit(" ", 1)
            for f in FLAG_FORMS:
                r = res.get(f)
                if r is None:
                    continue
                cost = 100 * len(pts[f])
                self.flag_diff[f"{name} {f}"].add(d, *((cost, r[0], 0, 0) if yn == "yes" else (0, 0, cost, r[0])))

    def out(self) -> dict:
        h = self.honmei_is_fav
        return {"max_date": self.max_date, "counts": dict(self.why),
                "groups": {g: {f: a.out() for f, a in fs.items()} for g, fs in sorted(self.acc.items())},
                "diffs_same_races": {k: x.out() for k, x in self.diff.items()},
                "honmei_is_market_fav": {"races": h[0], "share": round(h[1] / h[0], 4) if h[0] else None},
                "flag_yes_minus_no": {k: x.out() for k, x in sorted(self.flag_diff.items())},
                "by_year": {f"{y} {f}": a.out() for (y, f), a in sorted(self.year.items())}}


# ---- 読み込みと実行 --------------------------------------------------------------------------------

def run_jra() -> dict:
    d = p116.load_jra(with_model=True)
    posts = json.loads(p211.POSTS.read_text(encoding="utf-8"))["races"]
    if p211.JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({p211.JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    jv = p211.jdb.connect_ro()
    tal = {"t10": Tally("jra"), "final": Tally("jra")}
    for i, s in enumerate(d["races"]):
        if i % 500 == 0 and p211.JV_LOCK.exists():
            raise SystemExit("読んでいる間に JV-Link の lock ができた。止める")
        pay, starters, _fin, odds = pm.race_basics(s)
        of = p211.order_of(odds)
        if of is None:
            tal["final"].why["few_or_overround"] += 1
        else:
            tal["final"].add(s, of, odds, pay, starters)
        o10, why = p211.t10_odds(jv, s["rid"], posts.get(s["rid"]))
        ot = p211.order_of(o10) if o10 is not None else None
        if ot is None:
            tal["t10"].why[why if o10 is None else "few_or_overround"] += 1
            continue
        tal["t10"].add(s, ot, o10, pay, starters)
    jv.close()
    for v in tal.values():
        if (v.max_date or "") > p116.JRA_PERIOD[1]:
            raise SystemExit(f"中央: 上限より後の日付 {v.max_date} を読んだ")
    return {"period": list(p116.JRA_PERIOD), "loaded": d["loaded"], "model": d["model"], "races": len(d["races"]),
            "versions": {k: v.out() for k, v in tal.items()}}


def run_nar(snap: Path) -> dict:
    import nar_predict as npd
    from keiba_ai import nar_model as nm
    if Path(snap).resolve() == p211.NAR_DB.resolve():
        raise SystemExit("運用の keiba_nar.db は直接読まない(7 章の写しを渡す)")
    orig = p116.nbc.load
    p116.nbc.load = functools.partial(orig, db=Path(snap))  # phase116 の読み込みを写しに向ける
    try:
        d = p116.load_nar(with_model=False)
    finally:
        p116.nbc.load = orig
    art, sha = p116._check_nar_artifact()
    pw: dict[tuple[str, str], float] = {}
    pt3: dict[tuple[str, str], float] = {}
    rows = 0
    for r in nm.build_dataset(end=pm.NAR_MODEL_WIN[1], nar_db=Path(snap), rows_from=pm.NAR_MODEL_WIN[0]):
        if pm.NAR_MODEL_WIN[0] <= r.date <= pm.NAR_MODEL_WIN[1]:
            w, _t2, t3 = npd.race_probs(art, r.X)
            for k, a, b in zip(r.keys, w, t3):
                pw[(r.race_id, k)], pt3[(r.race_id, k)] = float(a), float(b)
            rows += 1
    tal = Tally("nar")
    for s in d["races"]:
        for x in s["runners"]:
            x["p_win"], x["p_top3"] = pw.get((s["rid"], x["hid"])), pt3.get((s["rid"], x["hid"]))
        pay, starters, _fin, odds = pm.race_basics(s)
        of = p211.order_of(odds)
        if of is None:
            tal.why["few_or_overround"] += 1
            continue
        tal.add(s, of, odds, pay, starters)
    if (tal.max_date or "") > p211.NAR_LIMIT or (d["loaded"]["races_max_date"] or "") > p211.NAR_LIMIT:
        raise SystemExit("地方: 上限より後の日付を読んだ")
    return {"period": list(p116.NAR_PERIOD), "model_window": list(pm.NAR_MODEL_WIN), "loaded": d["loaded"], "hash": d["hash"],
            "nar_model_sha256": sha, "model_rows": rows, "races": len(d["races"]), "versions": {"final": tal.out()}}


def brief(res: dict) -> list[str]:
    lines = []
    for region in ("jra", "nar"):
        for ver, v in res[region]["versions"].items():
            for name in ("standout_model", "R>=2 yes", "R>=2 no"):
                fs = v["groups"].get(name) or {}
                lines.append(f"{region} {ver} [{name}] " + " ".join(f"{f} {x['roi']:.3f}[{x['lo']:.3f},{x['hi']:.3f}] n{x['races']}"
                                                                    for f, x in fs.items() if x["roi"] is not None))
            lines.append(f"{region} {ver} diffs " + " ".join(f"{k} {x['diff']:+.3f}[{x['lo']:+.3f},{x['hi']:+.3f}]"
                                                             for k, x in v["diffs_same_races"].items() if x.get("diff") is not None)
                         + f" | ◎=1番人気 {v['honmei_is_market_fav']}")
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase211 v1.2 モデルの印の流しと割安の相手(記述)")
    ap.add_argument("--snapshot", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    if args.out.exists():
        raise SystemExit(f"{args.out} がある(上書きしない)")
    snap_meta = json.loads(Path(str(args.snapshot) + ".meta.json").read_text(encoding="utf-8"))
    t0 = time.time()
    res = {"jra": run_jra(), "nar": run_nar(args.snapshot)}
    out = {"phase": "phase211 v1.2", "made_at": datetime.now(p211.JST).isoformat(timespec="seconds"), "head": p211.git_head(),
           "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "snapshot": snap_meta, "standout": p211.STANDOUT,
           "forms": FORMS, "note": "記述(Stage 1、研究方針 15.3 A2・A6)。開発の期間の再使用で、確認と呼ばない。払戻は確定", **res,
           "seconds": round(time.time() - t0, 1)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(brief(res)))
    print("ok", args.out, out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
