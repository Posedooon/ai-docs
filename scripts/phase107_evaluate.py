"""phase107 平場の影の記録の評価(2027-05-07 以降、H003・H009b の --forward の後に 1 回だけ。設計 4 章)。

- 固定(reports/phase107_logs/fixed.json)のハッシュが一致しないと止まる。評価の印があれば止まる。
- H003・H009b の forward.json が無ければ止まる(M2 は H003 の量そのもので、途中の成績から H003 の結果が推し量れるため)。
- 母集団: 記録のレースごとに発走前の最後の 1 行(built_at < post_time)。着順の無い馬(取消・除外)は外す。
- 量: 3着内の対数損失の差(特化 − A1、全馬、×1000/頭。+ = 特化が良い)と開催日のブロックのブートストラップの区間、
  ◎ の 3着内率(特化・A1)、M3 がある/ないレースの別、1 つ抜いた版(M2〜M5)。採用は決めない。
使い方: python scripts/phase107_evaluate.py [--dry-run]
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_special as gs  # noqa: E402
import shadow_special as sh  # noqa: E402

MARK = sh.LOGS / "evaluated.json"
START_MARK = "phase107_evaluate_started"
NEEDS = [ROOT / "reports" / "h003_logs" / "forward.json", ROOT / "reports" / "h009b_logs" / "forward.json"]


def load_fixed() -> dict:
    d = json.loads(sh.FIXED.read_text(encoding="utf-8"))
    bad = [p for p, h in d["hashes"].items() if gs.sha256_file(ROOT / p) != h]
    if bad:
        raise SystemExit(f"固定の後に変わったファイルがあります: {bad}")
    return d


def last_lines(fixed: dict, log_dir: Path = sh.LOG_DIR) -> list[dict]:
    """レースごとに発走前の最後の 1 行。"""
    best: dict[str, dict] = {}
    for p in sorted(log_dir.glob("*.jsonl")):
        with p.open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("kind") != sh.KIND or not (fixed["start"] <= r["date"] <= fixed["end"]):
                    continue
                if not r.get("post_time") or r["built_at"] >= r["post_time"]:
                    continue
                cur = best.get(r["race_id"])
                if cur is None or r["built_at"] > cur["built_at"]:
                    best[r["race_id"]] = r
    return [best[k] for k in sorted(best)]


def versions(r: dict) -> dict:
    """{版: {馬キー: sp}}。full は記録の sp、1 つ抜いた版は記録の材料から adjust で作り直す。"""
    out = {"full": {k: h["sp"] for k, h in r["horses"].items()}}
    for d in sh.DROPS:
        out[d] = {}
        for k, h in r["horses"].items():
            b = (h["bias_side"], h["bias_delta"]) if h.get("bias_delta") is not None else None
            adj, _why = gs.adjust([], {}, h["front_win"], b, h.get("pos"), drop=d)
            out[d][k] = min(0.99, max(0.01, h["top3"] + adj))
    return out


def ll(p: float, y: bool) -> float:
    return -(math.log(p) if y else math.log(1 - p))


def finishes(conn, rid: str) -> dict:
    return {hid: fin for hid, fin in conn.execute("select horse_id, finish_position from entries where race_id=?", (rid,))
            if fin is not None and str(fin).isdigit() and int(fin) > 0}


def evaluate(lines: list[dict], fins: dict, fixed: dict, subset=None) -> dict:
    res = {}
    for v in ("full", *sh.DROPS):
        by_day: dict[str, list] = {}
        top_sp = top_a1 = nr = 0
        for r in lines:
            if subset is not None and not subset(r):
                continue
            f = fins.get(r["race_id"]) or {}
            sp = versions(r)[v]
            keys = [k for k in r["horses"] if k in f]
            if not keys:
                continue
            y = {k: int(f[k]) <= 3 for k in keys}
            d = sum(ll(min(0.99, max(0.01, r["horses"][k]["top3"])), y[k]) - ll(sp[k], y[k]) for k in keys)
            by_day.setdefault(r["date"], []).append((d, len(keys)))
            nr += 1
            top_sp += y[max(keys, key=lambda k: (sp[k], -(r["horses"][k]["num"] or 99)))]
            top_a1 += y[max(keys, key=lambda k: (r["horses"][k]["top3"], -(r["horses"][k]["num"] or 99)))]
        days = [(sum(d for d, _k in xs), sum(k for _d, k in xs)) for xs in by_day.values()]
        n = sum(k for _d, k in days)
        est = sum(d for d, _k in days) / n if n else None
        rnd = random.Random(fixed["seed"])
        boots = []
        for _ in range(fixed["bootstrap"]):
            s = [days[rnd.randrange(len(days))] for _ in days] if days else []
            m = sum(k for _d, k in s)
            if m:
                boots.append(sum(d for d, _k in s) / m)
        boots.sort()
        res[v] = {"races": nr, "days": len(days), "horses": n,
                  "logloss_gain_x1000": round(est * 1000, 3) if est is not None else None,
                  "ci95_x1000": [round(boots[int(0.025 * len(boots))] * 1000, 3), round(boots[int(0.975 * len(boots)) - 1] * 1000, 3)]
                  if boots else None,
                  "top_top3_rate_special": round(top_sp / nr, 4) if nr else None,
                  "top_top3_rate_a1": round(top_a1 / nr, 4) if nr else None}
    return res


def main() -> int:
    dry = "--dry-run" in sys.argv
    fixed = load_fixed()
    lines = last_lines(fixed)
    if dry:  # 着順は見ない
        print(json.dumps({"races": len(lines), "with_bias": sum(bool(r.get("has_bias")) for r in lines),
                          "days": len({r["date"] for r in lines})}, ensure_ascii=False))
        return 0
    if date.today().isoformat() < fixed["eval_from"]:
        print(f"評価は {fixed['eval_from']} 以降です")
        return 1
    missing = [str(p.relative_to(ROOT)) for p in NEEDS if not p.exists()]
    if missing:
        print(f"H003・H009b の Forward の後に評価します(無い: {missing})")
        return 1
    if MARK.exists():
        print(f"評価は 1 回だけです(既に {MARK})")
        return 1
    if START_MARK not in (ROOT / "reports" / "oos_ledger.md").read_text(encoding="utf-8"):
        print(f"oos_ledger に開始の行({START_MARK})を先に書いてください")
        return 1
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True, timeout=120)
    fins = {r["race_id"]: finishes(conn, r["race_id"]) for r in lines}
    res = {"evaluated_on": date.today().isoformat(), "all": evaluate(lines, fins, fixed),
           "with_bias": evaluate(lines, fins, fixed, lambda r: bool(r.get("has_bias"))),
           "without_bias": evaluate(lines, fins, fixed, lambda r: not r.get("has_bias"))}
    MARK.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
