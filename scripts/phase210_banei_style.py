"""phase210 探索: ばんえいの脚質・障害の強さ・馬場の向き × その日の水分(記述。reports/phase210_banei_passing_design.md 4 章)。

  python scripts/phase210_banei_style.py explore   → reports/phase210_logs/explore.json(1 回だけ、あれば止まる)
- 土台・期間・当てはめは phase209 と同じ(FIT 2024-04〜2025-06、VAL 2025-07〜12、M1 = T·log q、M2 線形・M3 木を VAL で選ぶ)。
  phase209 の特徴(BASE)だけの版と、通過順位から作る特徴(EXTRA)を足した版を同じレースで比べる。主は VAL の差
  ΔD = 対数損失(BASE の選んだモデル)− 対数損失(BASE+EXTRA の選んだモデル)(正なら足した方が良い)。探索だけで結論には使わない。
- 通過順位・上りは D:\\keiba_banei\\banei_db.db(banei_db_fetch.py)。発走後の値なので、その日より前の走りだけから作る。
- 読み込みは 2025-12-31 で切る(pass 表には取り置き・前向きの期間も入っているので、日付で止める)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase209_banei_model as p209  # noqa: E402
from banei_db_fetch import DB as PASS_DB  # noqa: E402

END = "2025-12-31"
OUT = ROOT / "reports" / "phase210_logs" / "explore.json"
LAST_K = 5  # 脚質は直近 5 走の平均
APT_M = 3.0  # 馬場の向きの寄せ(0 へ)
EXTRA = ["nige", "pos2", "climb", "agari_pct", "n_pass", "field_nige", "nige_rel", "apt_today", "apt_n_today",
         "nige_x_moist", "climb_x_moist", "climb_x_load", "agari_x_moist", "apt_x_dev"]


class WindowError(RuntimeError):
    pass


def load_passes(race_ids: set[str], db: Path = PASS_DB) -> dict[tuple[str, int], dict]:
    """(race_id, 馬番) → {pass1, pass2, pass3, agari}。race_ids(窓の中)だけ。窓の外の行は読まない。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        out = {}
        for rid, hn, p1, p2, p3, ag in c.execute("SELECT race_id, horse_number, pass1, pass2, pass3, agari FROM pass"):
            if rid in race_ids:
                out[(rid, hn)] = {"pass1": p1, "pass2": p2, "pass3": p3, "agari": ag}
        return out
    finally:
        c.close()


def coverage(races: list[dict], passes: dict) -> dict:
    """窓の中のばんえいのレースのうち、通過のあるレースの数(取得の取り残しの確かめ)。"""
    have = {rid for rid, _hn in passes}
    return {"races": len(races), "with_pass": sum(r["race_id"] in have for r in races)}


def _mean(v: list[float]) -> float | None:
    v = [x for x in v if x is not None]
    return float(np.mean(v)) if v else None


def extra_features(races: list[dict], moisture: dict, passes: dict, rs: list[dict]) -> dict[str, np.ndarray]:
    """phase209 の build と同じ順(日付 → race_id、出走馬は馬番の順)で EXTRA の行列を作る。その日より前の走りだけ。
    返り値 {race_id: 行列(頭数 × EXTRA)}。rs は p209.build の返り値(対象のレース)。"""
    want = {r["race_id"] for r in rs}
    day_moist = p209.day_first_moisture(races, moisture)
    hist: dict[str, list[dict]] = defaultdict(list)
    out: dict[str, np.ndarray] = {}
    i = 0
    while i < len(races):
        day = races[i]["date"]
        j = i
        while j < len(races) and races[j]["date"] == day:
            j += 1
        m = day_moist.get(day)
        light_today = None if m is None else m > p209.MOIST_SPLIT
        for race in races[i:j]:
            if race["race_id"] not in want:
                continue
            st = p209.starters(race["rows"])
            per = []
            for r in st:
                past = hist[r["horse_id"]][-LAST_K:]
                allp = hist[r["horse_id"]]
                load_ = r["weight_carried"] / r["body_weight"] if r["weight_carried"] and r["body_weight"] else None
                f = {"nige": _mean([p["p1"] for p in past]), "pos2": _mean([p["p2"] for p in past]),
                     "climb": _mean([p["climb"] for p in past]), "agari_pct": _mean([p["agari_pct"] for p in past]),
                     "n_pass": float(sum(p["p1"] is not None for p in allp))}
                if light_today is not None:
                    same = [p["res"] for p in allp if p["light"] is light_today and p["res"] is not None]
                    other = [p["res"] for p in allp if p["light"] is (not light_today) and p["res"] is not None]
                    f["apt_today"] = sum(same) / (len(same) + APT_M) - sum(other) / (len(other) + APT_M)
                    f["apt_n_today"] = float(len(same))
                    f["apt_x_dev"] = f["apt_today"] * abs(m - p209.MOIST_SPLIT)
                if m is not None:
                    f["nige_x_moist"] = None if f["nige"] is None else f["nige"] * m
                    f["climb_x_moist"] = None if f["climb"] is None else f["climb"] * m
                    f["agari_x_moist"] = None if f["agari_pct"] is None else f["agari_pct"] * m
                f["climb_x_load"] = None if f["climb"] is None or load_ is None else f["climb"] * load_
                per.append(f)
            nige = [f["nige"] for f in per]
            for k, f in enumerate(per):  # 展開: 同じレースのほかの馬の逃げ度の平均
                others = [x for t, x in enumerate(nige) if t != k and x is not None]
                f["field_nige"] = float(np.mean(others)) if others else None
                f["nige_rel"] = None if f["nige"] is None or f["field_nige"] is None else f["nige"] - f["field_nige"]
            out[race["race_id"]] = np.array([[np.nan if f.get(c) is None else float(f[c]) for c in EXTRA] for f in per])
        for race in races[i:j]:  # その日の走りを履歴へ
            fin = [r for r in race["rows"] if r["finish_position"] and r["finish_position"] > 0]
            n = len(fin)
            ags = sorted(p["agari"] for r in fin if (p := passes.get((race["race_id"], r["horse_number"]))) and p["agari"] is not None)
            mo = moisture.get(race["race_id"])
            for r in fin:
                p = passes.get((race["race_id"], r["horse_number"])) or {}
                p1, p2, p3, ag = (p.get(k) for k in ("pass1", "pass2", "pass3", "agari"))
                pop = r["popularity"] if r["popularity"] and 0 < r["popularity"] < 99 else None
                hist[r["horse_id"]].append({
                    "p1": p1 / n if p1 else None, "p2": p2 / n if p2 else None,
                    "climb": (p2 - p3) / n if p2 and p3 else None,  # 第2障害で上げた順位(正 = 上げた)
                    "agari_pct": (ags.index(ag) + 1) / len(ags) if ag is not None and ags else None,
                    "res": (pop - r["finish_position"]) / n if pop else None,  # 人気より上の着順なら正(市場に対する成績)
                    "light": None if mo is None else mo > p209.MOIST_SPLIT})
        i = j
    return out


def with_extra(rs: list[dict], extra: dict[str, np.ndarray]) -> list[dict]:
    return [{**r, "X": np.hstack([r["X"], extra[r["race_id"]]])} for r in rs]


def paired_delta(d: dict, s_a: np.ndarray, s_b: np.ndarray) -> dict:
    """同じレースの 対数損失(a)− 対数損失(b)。正なら b が良い。"""
    return p209.cluster_mean(p209.race_ll(s_a, d) - p209.race_ll(s_b, d), d["dates"])


def explore(pass_db: Path = PASS_DB) -> dict:
    if OUT.exists():
        raise WindowError(f"{OUT} がある(1 回だけ)")
    races, moisture = p209.load(END)
    if races and races[-1]["date"] > END:
        raise WindowError("2025-12-31 より後を読んだ")
    passes = load_passes({r["race_id"] for r in races}, pass_db)
    cov = coverage(races, passes)
    if cov["with_pass"] < cov["races"]:
        raise WindowError(f"通過の取り残しがある: {cov}(取得が終わってから)")
    rs = p209.build(races, moisture)
    ext = extra_features(races, moisture, passes, rs)
    res = {"phase": "phase210", "step": "explore", "created_at": datetime.now().isoformat(timespec="seconds"),
           "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "coverage": cov, "extra": EXTRA, "versions": {}}
    scores = {}
    for name, use in (("base", rs), ("base+extra", with_extra(rs, ext))):
        dfit, dval = p209.stack(p209.split(use, p209.FIT)), p209.stack(p209.split(use, p209.VAL))
        m = p209.fit_all(dfit, dval)
        s_val = m["score"](dval["X"], dval["s0"])
        scores[name] = (s_val, dval, m)
        names = p209.FEATURES + (EXTRA if name != "base" else [])
        res["versions"][name] = {"races": {"fit": dfit["R"], "val": dval["R"]}, "selected": m["selected"], "lin_l2": m["lin"]["l2"],
                                 "trees": m["trees"], "val": p209.evaluate(dval, m["T"] * dval["s0"], s_val),
                                 "lin_weights_std": {c: round(float(w), 5) for c, w in zip(names, m["lin"]["w"])}}
    (sa, dval, _ma), (sb, _d, _mb) = scores["base"], scores["base+extra"]
    res["delta_val_base_minus_extra"] = paired_delta(dval, sa, sb)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="phase210 ばんえいの脚質・馬場の向きの探索")
    ap.add_argument("step", choices=("explore",))
    ap.parse_args(argv)
    r = explore()
    print(json.dumps({"coverage": r["coverage"], "delta": r["delta_val_base_minus_extra"],
                      **{k: {"selected": v["selected"], "D": v["val"]["D"]} for k, v in r["versions"].items()}}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
