"""phase205 勘①(K1、H106)の look の副の比べ(reports/phase205_k1_look_side_design.md)。記述だけ・読み取りのみ・ネットワークなし。

  python scripts/phase205_k1_look_side.py fit       土台ごとの λ と人気の帯の 実際 ÷ 見込み(1 回、登録の前)→ config/phase205_k1_side_calib.json
  python scripts/phase205_k1_look_side.py register  登録(1 回): このスクリプト・calib・M0* の sha256 と定義・読み方
  python scripts/phase205_k1_look_side.py verify    登録の対象が変わっていないか(空なら一致)
  python scripts/phase205_k1_look_side.py check     固めた月の写しを読み直して登録の見込みと突き合わせる(件数だけ。着順・払戻・確定オッズは読まない)
  python scripts/phase205_k1_look_side.py side --alpha A|none   K1 の look の直後に 1 回。B1〜B4 など

B1 = M0* + λ*、B2 = 素の q + λq、B3 = B1 × r*(人気の帯)、B4 = 確定オッズの M0* + λ*(候補の y − e の平均、主と同じ k1.boot_stats)。
主・境界・合否・D8 は k1_forward.py のまま(このスクリプトは変えない)。引き金は B1 の heavy だけ(SPEC["reading"])。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h106_fit_m0_calib as hf  # noqa: E402
import k1_forward as k1  # noqa: E402
import nar_market_base as nmb  # noqa: E402
import train_nar_market as tm  # noqa: E402
from db_window import TABLES, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_v4 as v4  # noqa: E402

fw = k1.fw
JST = k1.JST
LOG = ROOT / "reports" / "phase205_logs"
REG_PATH = LOG / "registration.json"
CALIB_OUT = ROOT / "config" / "phase205_k1_side_calib.json"
M0STAR = ROOT / "config" / "nar_market_base.json"
M0STAR_SHA = "5961332b8736ce3f62e49133d8ee8570c49ac951529358508bcd2c846449af9e"  # commit add44e5(phase190)
MODULES = ("scripts/phase205_k1_look_side.py", "config/phase205_k1_side_calib.json", "config/nar_market_base.json", "scripts/nar_market_base.py")
TOL = 1e-9  # look・記録と計算し直した値の許す差
LAM_TOL = 1e-6  # 登録の λ と、同じ手順で M0 に当てはめ直した λ の許す差
BANDS = (("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4-5", 4, 5), ("6-8", 6, 8), ("9-", 9, 999))
MIN_RUNNERS_M0STAR = 5  # M0* を作ったレースの頭数の下限(4 頭は外挿)
OOT = ("2026-01-01", "2026-06-30")  # M0* の学習(2024-01〜2025-12)に使っていない月(参考の当てはめ)
NOTE = "作り直した見立て(M0*)の見込みに対しては、重・不良の候補の上積みを主と同じ基準で確認できない(主の正は古い見立ての癖の分かもしれない)"
SPEC = {
    "B": {"B1": "e = M0* + λ*(写しのオッズ)。引き金はこれの heavy だけ", "B2": "e = 素の q + λq(q = 写しの単勝の 1/オッズをレースで合計 1)",
          "B3": "e = B1 × r*(人気の帯 1・2・3・4〜5・6〜8・9〜、人気は写しの q の順位)。変換の人気のずれを除いた版",
          "B4": "e = 確定オッズの M0* + λ*(登録の D8 (b) の副)"},
    "conversion": "λ*・λq・r* は h106_m0_calib と同じ手順・同じ 7,568R(2024-01〜2026-06、ダート・4 頭以上・最も低い確定の単勝 < 1.5)で"
                  "土台ごとに当てはめた(config/phase205_k1_side_calib.json)。期間は M0* の学習(2024-01〜2025-12)を含む(登録の M0・λ も同じ期間。"
                  "インサンプルの偏りの向きは決まらない)。2026-01〜06 だけの値を calib に参考で並べた",
    "rows": "look と同じ k1.score の行(同じ候補・同じ y)。heavy・light・heavy − light は k1.boot_stats(h106 の n_boot・seed)",
    "descriptive": "5 頭以上だけの B1、S3 の 1 着の超過(登録の M0・M0*・素の q、点だけ)、候補の人気の帯ごとの件数と (y − e) の平均(登録の M0・M0*)",
    "reading": "主の合否・D8 は変えない。引き金は B1 の heavy だけ: 主の heavy が look の基準(台帳の「phase150 H106 look の開始の行」の α の片側 p。"
               "α を使わないなら点 > 0)に届き、B1 の heavy が同じ基準に届かないとき、主の結論の直後に「" + NOTE + "」と書く。"
               "B2〜B4・heavy − light・ほかの副は記述だけ。副で続ける・止めるを決めない。「確認できた」「有意」とは書かない",
    "rerun": "計算は全部 _started の前。書き込みの途中で落ちたら _started に誤りを残し、ユーザーの承認で直しをコミットしてから _started を消して 1 回だけやり直す(台帳に 1 行)",
}


def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def band_of(pop: int) -> str:
    return next(b for b, lo, hi in BANDS if lo <= pop <= hi)


# ---- fit(過去の領域のレース、1 回) ---------------------------------------------------------------
def fit_bases(rows, models, cfg) -> dict:
    """土台(登録の M0・M0*・素の q)ごとに λ(nm.fit_top3_calibration 方法 1)と、人気の帯ごとの 3着内の 実際 ÷ 見込み。"""
    m0, knots, _calib = models
    P: dict[str, list] = {"m0": [], "m0star": [], "raw_q": []}
    pops, acts = [], []
    for r in rows:
        q = v4.market_q(r)
        P["m0"].append(m0.win_probabilities(tm.market_cols(np.log(q), knots)))
        P["m0star"].append(nmb.race_win_probs(cfg, q))
        P["raw_q"].append(q)
        pops.append(v4.pop_ranks(r, q))
        acts.append(np.array([1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys]))
    out = {}
    for b, plist in P.items():
        cal = nm.fit_top3_calibration(plist, rows, nm.METHOD_LAMBDA)
        out[b] = {"calib": cal, "band": band_table(acts, [nm.top3_from_win(p, cal) for p in plist], pops)}
    return out


def band_table(acts, exps, pops) -> dict:
    s: dict[str, list[float]] = {}
    for act, exp, pop in zip(acts, exps, pops):
        for a, e, p in zip(act, exp, pop):
            x = s.setdefault(band_of(int(p)), [0, 0.0, 0.0])
            x[0], x[1], x[2] = x[0] + 1, x[1] + float(a), x[2] + float(e)
    return {b: {"n": int(s[b][0]), "act": s[b][1], "exp": s[b][2], "ratio": s[b][1] / s[b][2]} for b, _lo, _hi in BANDS if b in s}


def _load_hist():
    tables = {k: TABLES[k] for k in ("races", "entries")}
    conn = load_window_nar(hf.START, hf.END, tables=tables)
    try:
        return describe(conn, hf.START, hf.END, tables), hf.rows_of(conn)
    finally:
        conn.close()


def run_fit(load=_load_hist, out_path: Path | None = None, now=lambda: datetime.now(JST)) -> dict:
    out_path = out_path or CALIB_OUT
    if out_path.exists():
        raise SystemExit(f"{out_path.name} があるので止める(1 回)")
    if sha(M0STAR) != M0STAR_SHA:
        raise SystemExit("config/nar_market_base.json が phase190 の版と違う")
    h106 = json.loads(k1.CALIB_PATH.read_text(encoding="utf-8"))
    info, rows = load()
    ids = hashlib.sha256("\n".join(r.race_id for r in rows).encode()).hexdigest()
    if ids != h106["races_sha256"] or len(rows) != h106["races"]:
        raise SystemExit(f"K1 の λ と同じレースでない({len(rows)} 対 {h106['races']})。何も書かずに止める")
    cfg = json.loads(M0STAR.read_text(encoding="utf-8"))
    models = k1._models()
    full = fit_bases(rows, models, cfg)
    if any(abs(full["m0"]["calib"][k] - h106["calib"][k]) > LAM_TOL for k in ("lam2", "lam3")):
        raise SystemExit(f"M0 で当てはめ直した λ が登録の λ と合わない({full['m0']['calib']})。何も書かずに止める")
    oot_rows = [r for r in rows if OOT[0] <= r.date <= OOT[1]]
    small = sum(len(r.keys) < MIN_RUNNERS_M0STAR for r in rows)
    out = {"name": "phase205 K1 の副の変換(土台ごとの λ と人気の帯の 3着内の 実際 ÷ 見込み)", "made_at": now().isoformat(timespec="seconds"),
           "head": fw.head(), "period": [hf.START, hf.END], "races": len(rows), "races_sha256": ids, "window": info,
           "region": "ダート・4 頭以上・最も低い確定の単勝 < 1.5(h106_fit_m0_calib.rows_of、確定の単勝)",
           "calib": {"m0star": full["m0star"]["calib"], "raw_q": full["raw_q"]["calib"]},
           "band_ratio": {"m0star": full["m0star"]["band"]},
           "check": {"m0_refit_calib": full["m0"]["calib"], "m0_registered_calib": h106["calib"], "band_m0": full["m0"]["band"],
                     "band_raw_q": full["raw_q"]["band"]},
           "runners_lt5": {"races": small, "share": small / len(rows)},
           "oot_2026H1": {"note": "M0* の学習に使っていない月だけの当てはめ(参考、副には使わない)", "races": len(oot_rows),
                          **{b: v for b, v in fit_bases(oot_rows, models, cfg).items()}} if oot_rows else None,
           "m0star_sha256": sha(M0STAR), "h106_m0_calib_sha256": sha(k1.CALIB_PATH), "fit_rows_script_sha256": sha(ROOT / "scripts" / "h106_fit_m0_calib.py"),
           "script_sha256": sha(Path(__file__)),
           "note": "記述の副だけに使う。表示・お金の判断には使わない。設計 reports/phase205_k1_look_side_design.md"}
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 登録 ---------------------------------------------------------------------------------------
def register(path: Path | None = None, now=lambda: datetime.now(JST)) -> dict:
    path = path or REG_PATH
    if path.exists():
        raise SystemExit(f"{path.name} があるので止める(登録は 1 回)")
    if sha(M0STAR) != M0STAR_SHA:
        raise SystemExit("config/nar_market_base.json が phase190 の版と違う")
    if not CALIB_OUT.exists():
        raise SystemExit(f"{CALIB_OUT.name} が無い(fit を先に)")
    d = fw.dirty(list(MODULES))
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    reg = {"registered_at": now().isoformat(timespec="seconds"), "head": fw.head(),
           "modules": {m: sha(ROOT / m) for m in MODULES}, "h106_registration_sha256": sha(k1.REG_PATH), "spec": SPEC,
           "note": "phase205 勘①(K1)の look の副(記述)。主の合否・D8 は変えない。設計 reports/phase205_k1_look_side_design.md"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def verify(path: Path | None = None) -> list[str]:
    path = path or REG_PATH
    if not path.exists():
        return [f"{path.name} が無い"]
    reg = json.loads(path.read_text(encoding="utf-8"))
    bad = [m for m, h in reg["modules"].items() if sha(ROOT / m) != h]
    if reg.get("h106_registration_sha256") != sha(k1.REG_PATH):
        bad.append(str(k1.REG_PATH.relative_to(ROOT)))
    return bad


# ---- 見込み ------------------------------------------------------------------------------------
def bases(runners: list[dict], rid: str, day: str, models: tuple, cfg: dict, cal: dict) -> dict[str, dict] | None:
    """{horse_id: {p0, t0(登録の M0 + 登録の λ。k1.market_probs と同じ式), ps, ts(M0* + λ*), q, tq(q + λq), pop}}。オッズが欠ければ None。"""
    m0, knots, calib = models
    row = fw.to_row({"rid": rid, "date": day, "runners": runners})
    q = v4.market_q(row)
    if q is None:
        return None
    p0 = m0.win_probabilities(tm.market_cols(np.log(q), knots))
    ps = nmb.race_win_probs(cfg, q)
    cols = {"p0": p0, "t0": nm.top3_from_win(p0, calib), "ps": ps, "ts": nm.top3_from_win(ps, cal["calib"]["m0star"]),
            "q": q, "tq": nm.top3_from_win(q, cal["calib"]["raw_q"]), "pop": v4.pop_ranks(row, q)}
    return {k: {c: float(v[i]) for c, v in cols.items()} for i, k in enumerate(row.keys)}


def reread(recs: list[dict], conn, models: tuple, cfg: dict, cal: dict) -> tuple[dict[str, dict], dict[str, str]]:
    """記録ごとに写しを読み直し、登録の見込みが記録と同じかを確かめる。({rid: bases}, {rid: 食い違いの理由})。発走前の情報だけ。"""
    out, bad = {}, {}
    for r in recs:
        snap, why = k1.snapshot_race(conn, r["rid"], r["post_time"])
        if why:
            bad[r["rid"]] = f"snapshot:{why}"
            continue
        if snap["sha"] != r["sha"] or snap["fetched_at"] != r["fetched_at"]:
            bad[r["rid"]] = "snapshot_sha"
            continue
        b = bases(snap["runners"], r["rid"], r["date"], models, cfg, cal)
        if b is None:
            bad[r["rid"]] = "odds_missing"
            continue
        hids = [r["s3"]["horse_id"]] + [c["horse_id"] for c in r["cands"]]
        if any(h not in b for h in hids):
            bad[r["rid"]] = "runner_missing"
            continue
        if abs(b[r["s3"]["horse_id"]]["p0"] - r["s3"]["p_win"]) > TOL or any(abs(b[c["horse_id"]]["t0"] - c["p_top3"]) > TOL for c in r["cands"]):
            bad[r["rid"]] = "registered_expectation"
            continue
        out[r["rid"]] = b
    return out, bad


def final_bases(conn, rec: dict, models: tuple, cfg: dict, cal: dict) -> dict[str, dict] | None:
    """確定の単勝 → bases(k1.final_top3 と同じ馬の集め方。3 頭未満なら None)。"""
    runners = [{"horse_id": h, "horse_number": n, "odds": o} for h, n, o in
               conn.execute("SELECT horse_id, horse_number, win_odds FROM entries WHERE race_id = ? AND win_odds IS NOT NULL", (rec["rid"],))]
    if len(runners) < 3:
        return None
    return bases(runners, rec["rid"], rec["date"], models, cfg, cal)


def side_rows(recs: list[dict], B: dict[str, dict], conn, models: tuple, cfg: dict, cal: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """k1.score の後(r["_fin"]・r["_scr"])。(候補ごと・写し、候補ごと・確定、S3 ごと)。並びは score の rows・rows_final と同じ。"""
    r_band = {b: v["ratio"] for b, v in cal["band_ratio"]["m0star"].items()}
    cand, final, s3 = [], [], []
    for r in recs:
        if "_fin" not in r:
            continue
        b, sh = B[r["rid"]], r["s3"]["horse_id"]
        s3.append({"group": r["group"], "y": 1.0 if r["_fin"].get(sh) == 1 else 0.0, "p0": r["s3"]["p_win"], "ps": b[sh]["ps"], "q": b[sh]["q"]})
        fb = final_bases(conn, r, models, cfg, cal)
        for c in r["cands"]:
            if c["number"] in r["_scr"]:
                continue
            pos = r["_fin"].get(c["horse_id"])
            y = 1.0 if pos is not None and pos <= 3 else 0.0
            x = b[c["horse_id"]]
            band = band_of(int(x["pop"]))
            cand.append({"group": r["group"], "date": r["date"], "y": y, "e0": c["p_top3"], "e1": x["ts"], "e2": x["tq"],
                         "e3": min(1.0, x["ts"] * r_band.get(band, 1.0)), "band": band, "runners": len(b)})
            if fb is not None and c["horse_id"] in fb:
                final.append({"group": r["group"], "date": r["date"], "y": y, "e0": fb[c["horse_id"]]["t0"], "e4": fb[c["horse_id"]]["ts"]})
    return cand, final, s3


def with_e(rows: list[dict], key: str) -> list[dict]:
    return [{"group": x["group"], "date": x["date"], "y": x["y"], "e": x[key]} for x in rows]


def same(a, b, tol: float = TOL) -> bool:
    """look.json の値と計算し直した値が同じか(数は tol まで)。"""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k], tol) for k in a)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= tol
    return a == b


def passes(stat: dict | None, alpha: float | None) -> bool | None:
    """主と同じ基準: 点 > 0 かつ(α があれば)片側 p ≤ α。件数 0 なら None。"""
    if not stat or not stat.get("n"):
        return None
    return bool(stat["mean_pt"] > 0 and (alpha is None or stat["p_le0"] <= alpha))


def s3_win(s3: list[dict]) -> dict:
    out = {}
    for g in ("heavy", "light"):
        xs = [x for x in s3 if x["group"] == g]
        out[g] = {"races": len(xs), **({f"W{i}_pt": 100 * float(np.mean([x["y"] - x[k] for x in xs])) for i, k in enumerate(("p0", "ps", "q"))}
                                       if xs else {})}
    return out


def by_band(cand: list[dict]) -> dict:
    out = {}
    for b, _lo, _hi in BANDS:
        for g in ("heavy", "light"):
            xs = [x for x in cand if x["band"] == b and x["group"] == g]
            if xs:
                out.setdefault(b, {})[g] = {"n": len(xs), "main_pt": 100 * float(np.mean([x["y"] - x["e0"] for x in xs])),
                                            "B1_pt": 100 * float(np.mean([x["y"] - x["e1"] for x in xs]))}
    return out


def _records() -> tuple[dict, list[dict]]:
    man = k1._manifest()
    return man, [r for m in sorted(man["months"]) for r in k1._read_month(m, man)]


def _inputs() -> tuple[tuple, dict, dict]:
    return k1._models(), json.loads(M0STAR.read_text(encoding="utf-8")), json.loads(CALIB_OUT.read_text(encoding="utf-8"))


# ---- check(リハーサル。件数だけ) ---------------------------------------------------------------------
def run_check(now=lambda: datetime.now(JST)) -> dict:
    if sha(M0STAR) != M0STAR_SHA or not CALIB_OUT.exists():
        raise SystemExit("M0* が phase190 の版と違うか、calib が無い")
    man, recs = _records()
    models, cfg, cal = _inputs()
    conn = fw._conn()
    try:
        B, bad = reread(recs, conn, models, cfg, cal)
    finally:
        conn.close()
    reasons: dict[str, int] = {}
    for w in bad.values():
        reasons[w] = reasons.get(w, 0) + 1
    out = {"made_at": now().isoformat(timespec="seconds"), "head": fw.head(), "months": sorted(man["months"]), "races": len(recs),
           "cands": sum(len(r["cands"]) for r in recs), "rechecked": len(B), "ok": not bad, "mismatch": reasons,
           "races_lt5": sum(len(b) < MIN_RUNNERS_M0STAR for b in B.values()), "registration_ok": not verify(),
           "note": "件数だけ。着順・払戻・確定オッズは読んでいない(写しの読み直しと見込みの計算の確かめ)"}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"check_{now():%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- side(K1 の look の直後に 1 回) ------------------------------------------------------------------
def run_side(alpha: float | None, now=lambda: datetime.now(JST)) -> dict:
    bad = verify() + [f"K1: {b}" for b in k1.verify()[0]]
    if bad:
        raise SystemExit(f"登録の対象が変わっている: {bad}")
    look_path = k1.LOG / "look.json"
    if not look_path.exists():
        raise SystemExit("K1 の look がまだ(副は look の直後に 1 回)")
    outp, started = LOG / "side_look.json", LOG / "side_look_started.json"
    if outp.exists() or started.exists():
        raise SystemExit("副はすでに始めている(1 回。落ちたときのやり直しは設計の守りの節)")
    look = json.loads(look_path.read_text(encoding="utf-8"))
    man, recs = _records()
    models, cfg, cal = _inputs()
    n_boot, seed = k1.SPEC["n_boot"], k1.SPEC["seed"]
    conn = fw._conn()
    try:
        rows, rows_final, status = k1.score(recs, conn, models)
        B, mism = reread(recs, conn, models, cfg, cal)
        cand, final, s3 = side_rows(recs, B, conn, models, cfg, cal) if not mism else ([], [], [])
    finally:
        conn.close()
    main, fin = k1.boot_stats(rows, n_boot, seed), k1.boot_stats(rows_final, n_boot, seed)
    w = s3_win(s3)
    checks = {"end": man.get("end") == look["end"], "races": len(recs) == look["target_races"], "status": status == look["status"],
              "main": same(main, look["main"]), "final_odds": same(fin, look["final_odds"]), "snapshots": not mism,
              "rows": [(x["group"], x["date"], x["y"], x["e"]) for x in rows] == [(x["group"], x["date"], x["y"], x["e0"]) for x in cand],
              "rows_final": len(rows_final) == len(final) and all(
                  (a["group"], a["date"], a["y"]) == (b["group"], b["date"], b["y"]) and abs(a["e"] - b["e0"]) <= TOL for a, b in zip(rows_final, final)),
              "s3_win": look.get("secondary") is None or all(
                  w[g]["races"] == look["secondary"][g]["races"]
                  and (not w[g]["races"] or abs(w[g]["W0_pt"] - look["secondary"][g]["s3_win_excess_pt"]) <= TOL) for g in ("heavy", "light"))}
    if not all(checks.values()):
        raise SystemExit(f"look と食い違う({[k for k, v in checks.items() if not v]}、写しの食い違い {len(mism)})。何も書かずに止める")
    res = {name: k1.boot_stats(with_e(rs, key), n_boot, seed)
           for name, rs, key in (("B1", cand, "e1"), ("B2", cand, "e2"), ("B3", cand, "e3"), ("B4", final, "e4"))}
    main_pass, b1_pass = passes(main.get("heavy"), alpha), passes(res["B1"].get("heavy"), alpha)
    note = bool(main_pass) and b1_pass is False
    out = {"made_at": now().isoformat(timespec="seconds"), "head": fw.head(), "end": look["end"], "target_races": len(recs),
           "alpha": alpha, "main": main, "B": res,
           "B1_5plus": k1.boot_stats(with_e([x for x in cand if x["runners"] >= MIN_RUNNERS_M0STAR], "e1"), n_boot, seed),
           "cands_lt5": {g: sum(x["runners"] < MIN_RUNNERS_M0STAR for x in cand if x["group"] == g) for g in ("heavy", "light")},
           "s3_win": w, "by_band": by_band(cand),
           "trigger": {"main_heavy_pass": main_pass, "B1_heavy_pass": b1_pass, "note": note},
           "note_after_main": NOTE if note else None,
           "hash": {"calib": sha(CALIB_OUT), "m0star": sha(M0STAR), "script": sha(Path(__file__)), "look": sha(look_path)},
           "reading": SPEC["reading"]}
    LOG.mkdir(parents=True, exist_ok=True)
    started.write_text(json.dumps({"at": now().isoformat(timespec="seconds"), "head": fw.head()}), encoding="utf-8")
    try:
        outp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:  # 書き込みの途中で落ちたら _started に残す(やり直しはユーザーの承認)
        started.write_text(json.dumps({"at": now().isoformat(timespec="seconds"), "error": repr(exc)}, ensure_ascii=False), encoding="utf-8")
        raise
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("fit", "register", "verify", "check", "side"))
    ap.add_argument("--alpha", help="side だけ: 台帳の K1 look の開始の行の α(片側)。使わないなら none")
    a = ap.parse_args(argv)
    if a.mode == "fit":
        out = run_fit()
        print(json.dumps({"races": out["races"], "calib": out["calib"], "m0_refit": out["check"]["m0_refit_calib"],
                          "runners_lt5": out["runners_lt5"]}, ensure_ascii=False, indent=1))
    elif a.mode == "register":
        reg = register()
        print(json.dumps({"registered_at": reg["registered_at"], "head": reg["head"][:12], "modules": reg["modules"]}, ensure_ascii=False, indent=1))
    elif a.mode == "verify":
        bad = verify()
        print(json.dumps({"ok": not bad, "changed": bad}, ensure_ascii=False))
        return 1 if bad else 0
    elif a.mode == "check":
        print(json.dumps(run_check(), ensure_ascii=False, indent=1))
    else:
        if a.alpha is None:
            ap.error("side には --alpha が要る(台帳の K1 look の開始の行の α、使わないなら none)")
        alpha = None if a.alpha.lower() == "none" else float(a.alpha)
        out = run_side(alpha)
        print(json.dumps({"target_races": out["target_races"], "alpha": alpha, "trigger": out["trigger"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
