"""phase222 クラスで切ると、phase221 の「レース番号で市場の甘さが違う」形は同じか(記述、Stage 1、α なし)。
設計 reports/phase222_class_split_design.md。phase221 と同じ窓(中央 2020〜2024)・同じ T−10・同じ M-a・同じ読み込み。
群をクラス(新馬・未勝利・1勝・2勝・3勝・OP・重賞)にし、クラス × レース番号の交差で、レース番号の形がクラスの中でも残るかを見る。

  uv run python scripts/phase222_class_split.py counts   件数だけ(着順・払戻を読まない。何度でも)→ counts.json
  uv run python scripts/phase222_class_split.py run      1 回だけ(run.json があれば止まる。counts と件数が合わなければ止まる)→ run.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
from keiba_ai import sources  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase222_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "run.json"
CLASSES = ("新馬", "未勝利", "1勝", "2勝", "3勝", "OP", "重賞")
GRADED = {"A", "B", "C", "D", "F", "G", "H"}  # G1〜G3・グレード無し重賞(・障害の重賞。平地だけ読むので出ない)
COND = {"701": "新馬", "702": "未勝利", "703": "未勝利", "005": "1勝", "010": "2勝", "016": "3勝", "999": "OP"}


def load_classes() -> dict[str, str]:
    """レース → クラス。重賞は grade_code、それ以外は cond_code。どちらにも当たらなければ 'other'。"""
    ch = sources.central_db("research", until=p.WINDOW[1])
    conn = p._ro(ch.path)
    rows = conn.execute("SELECT r.race_id, j.cond_code, j.grade_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
                        "WHERE r.date BETWEEN ? AND ?", p.WINDOW).fetchall()
    conn.close()
    out = {}
    for rid, cond, grade in rows:
        out[rid] = "重賞" if (grade or "").strip() in GRADED else COND.get((cond or "").strip(), "other")
    return out


class Table:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        self.race = np.array([r["race"] for r in rows], dtype=np.int64)
        self.cls, self.rng, self.popg, self.year = (np.array([r[k] for r in rows], dtype=object) for k in ("cls", "rng", "popg", "year"))
        self.pop = np.array([r["pop"] for r in rows], dtype=float)
        self.ex3 = np.array([r["top3"] - r["exp3"] for r in rows], dtype=float)
        self.win_ret = np.array([r["win_ret"] for r in rows], dtype=float)
        self.place_ret = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)

    def summary(self, mask: np.ndarray) -> dict:
        n = int(mask.sum())
        if n == 0:
            return {"n": 0}
        b, d = self.boot, self.day
        return {"n": n, "races": int(len(set(self.race[mask].tolist()))), "top3_pt": b.ratio(d, mask, self.ex3, self.ones, 100.0),
                "win_roi": b.ratio(d, mask, self.win_ret, self.ones, 100.0), "place_roi": b.ratio(d, mask, self.place_ret, self.ones, 100.0)}

    def bias(self, mask: np.ndarray) -> dict | None:
        return self.boot.diff(self.day, mask & (self.popg == "1-3"), mask & (self.popg == "8+"), self.place_ret, self.ones, 100.0)

    def group(self, mask: np.ndarray) -> dict:
        return {"all": self.summary(mask), "fav": self.summary(mask & (self.pop == 1)),
                "pop": {g: self.summary(mask & (self.popg == g)) for g, _, _ in p.POP_GROUPS}, "bias_pt": self.bias(mask)}

    def contrast(self, ma: np.ndarray, mb: np.ndarray) -> dict:
        b, d = self.boot, self.day
        parts = {"fav": (ma & (self.pop == 1), mb & (self.pop == 1))}
        parts.update({f"pop_{g}": (ma & (self.popg == g), mb & (self.popg == g)) for g, _, _ in p.POP_GROUPS})
        out = {k: {"n": [int(x.sum()), int(y.sum())], "top3_pt": b.diff(d, x, y, self.ex3, self.ones, 100.0),
                   "place_roi": b.diff(d, x, y, self.place_ret, self.ones, 100.0)} for k, (x, y) in parts.items()}
        out["bias_pt"] = b.diff2(d, (ma & (self.popg == "1-3"), ma & (self.popg == "8+")),
                                 (mb & (self.popg == "1-3"), mb & (self.popg == "8+")), self.place_ret, self.ones, 100.0)
        return out

    def report(self) -> dict:
        out = {"by_cls": {c: self.group(self.cls == c) for c in CLASSES},
               "contrast_vs_未勝利": {c: self.contrast(self.cls == c, self.cls == "未勝利") for c in CLASSES if c != "未勝利"}}
        cross = {}
        for c in CLASSES:
            for g, _, _ in p.RN_GROUPS:
                m = (self.cls == c) & (self.rng == g)
                if int(m.sum()) == 0:
                    continue
                cross[f"{c} | {g}"] = {"races": int(len(set(self.race[m].tolist()))), "bias_pt": self.bias(m),
                                       "pop_1-3": self.summary(m & (self.popg == "1-3")), "pop_8+": self.summary(m & (self.popg == "8+"))}
        out["cross_cls_rn"] = cross
        # クラスの中でのレース番号の差(同じクラスで、番号の大きい群 − 小さい群。穴バイアスの差の差)
        out["within_cls_rn_contrast"] = {}
        for c, lo, hi in (("未勝利", "1-3", "4-6"), ("1勝", "4-6", "7-9"), ("1勝", "7-9", "12"), ("2勝", "7-9", "10-11"),
                          ("2勝", "7-9", "12"), ("3勝", "7-9", "10-11"), ("OP", "7-9", "10-11")):  # counts で両方 80R 以上の組だけ
            ma, mb = (self.cls == c) & (self.rng == hi), (self.cls == c) & (self.rng == lo)
            if int(ma.sum()) and int(mb.sum()):
                out["within_cls_rn_contrast"][f"{c}: {hi} − {lo}"] = self.contrast(ma, mb)
        out["by_year_bias_重賞_minus_未勝利"] = {}
        for y in sorted(set(self.year.tolist())):
            m = self.year == y
            c = self.boot.diff2(self.day, (m & (self.cls == "重賞") & (self.popg == "1-3"), m & (self.cls == "重賞") & (self.popg == "8+")),
                                (m & (self.cls == "未勝利") & (self.popg == "1-3"), m & (self.cls == "未勝利") & (self.popg == "8+")),
                                self.place_ret, self.ones, 100.0)
            out["by_year_bias_重賞_minus_未勝利"][y] = c["v"] if c else None
        return out


def _common(results: bool):
    races, meta, last, ok, why, borders = p._common(results)
    cls = load_classes()
    return meta, last, ok, why, borders, cls


def _counts_body(meta, ok, why, cls) -> dict:
    n_cls, cross = Counter(), Counter()
    for r in ok:
        c = cls.get(r.rid, "other")
        n_cls[c] += 1
        cross[f"{c} | {p._group(r.rn, p.RN_GROUPS)}"] += 1
    return {**meta, "reasons": dict(why), "target_races": len(ok), "by_cls": {c: n_cls.get(c, 0) for c in (*CLASSES, "other")},
            "cross_cls_rn": dict(sorted(cross.items()))}


def run_counts() -> dict:
    meta, last, ok, why, borders, cls = _common(results=False)
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), **_counts_body(meta, ok, why, cls)}


def run_explore() -> dict:
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    meta, last, ok, why, borders, cls = _common(results=True)
    body = _counts_body(meta, ok, why, cls)
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None or prev["target_races"] != body["target_races"] or prev["by_cls"] != body["by_cls"]:
        raise SystemExit("counts.json が無いか、対象のレース数・クラスの数が counts と合わない(先に counts を取り直す)")
    rows, no_pay = [], 0
    for i, r in enumerate(ok):
        if not r.has_pay:
            no_pay += 1
            continue
        c = cls.get(r.rid, "other")
        if c == "other":
            continue
        for x in p.race_rows(r, i, fixed, p.pool_band(r, borders), r.rn == last[(r.date, r.track)]):
            x["cls"] = c
            rows.append(x)
    boot = p.Boot2([x["date"] for x in rows])
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "window": list(p.WINDOW), "market_fixed": fixed,
            **body, "no_payout_rows": no_pay, "rows": len(rows), "report": Table(rows, boot).report()}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)), "scripts/phase221_pool_depth.py"],
                       cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False))
    else:
        if OUT.exists():
            raise SystemExit(f"{OUT.name} がある(1 回だけ)")
        if dirty():
            raise SystemExit("このスクリプトか phase221 に未コミットの変更がある。コミットしてから run")
        res = run_explore()
        text = json.dumps(res, ensure_ascii=False, indent=1)
        OUT.write_text(text, encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k not in ("report", "market_fixed")}, ensure_ascii=False))
        print("run.json sha256", hashlib.sha256(text.encode("utf-8")).hexdigest()[:12])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
