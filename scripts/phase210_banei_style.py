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
from scipy.optimize import minimize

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


# ---- 確かめ(設計 4.6 v1.2): 今モデルを固定し、2026-10 以降の 930R の後に 1 回 ----------------------------
FINAL_TRAIN = ("2024-04-01", "2026-06-30")
FINAL_L2 = 0.1  # 探索で選んだ物(M2 線形)
MODEL_PATH = ROOT / "config" / "phase210_banei_model.json"
LOG_DIR = ROOT / "reports" / "phase210_logs"
LEDGER = ROOT / "reports" / "oos_ledger.md"
FWD_START = "2026-10-01"
FWD_EXCLUDE = {"202665110201"}  # 11/2 の 1R(読み方の確かめで結果を見た)
# 2 回見る(ユーザーの決め 11/04「C」)。(回, races の件数, z の境)。境は O'Brien-Fleming 型の 2 回・片側 0.025 相当(情報の割合 約 0.5)
LOOKS = {1: (930, 2.797), 2: (1800, 1.977)}
FWD_RACES = LOOKS[1][0]


def confirm_out(look: int) -> Path:
    return LOG_DIR / f"confirm_look{look}.json"


def ledger_key(look: int) -> str:
    return f"phase210 確かめ look {look} の開始"
ODDS_DB = ROOT / "data" / "banei_odds" / "banei_odds.db"


def fit_fixed(d: dict, base: np.ndarray, l2: float) -> dict:
    """phase209.fit_lin と同じ損失を、L2 を決め打ちで当てはめる(選びの期間は使わない)。"""
    mean, std = p209.impute_stats(d["X"])
    Z = p209.z(d["X"], mean, std)

    def loss_grad(w):
        p = p209.softmax_by_race(base + Z @ w, d)
        loss = float(-np.log(np.clip(p[d["win"]], p209.EPS, None)).sum()) / d["R"] + l2 * w @ w
        return loss, (Z.T @ (p - d["y"])) / d["R"] + 2 * l2 * w

    res = minimize(loss_grad, np.zeros(Z.shape[1]), jac=True, method="L-BFGS-B")
    return {"mean": mean, "std": std, "w": res.x, "converged": bool(res.success)}


def model_sha(path: Path = MODEL_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


NB = len(p209.FEATURES)  # BASE は先頭の NB 列


def code_hashes() -> dict:
    """特徴を作るコードと確かめのコードのハッシュ(開始の行に書く)。"""
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
            for p in ("scripts/phase209_banei_model.py", "scripts/phase210_banei_style.py", "scripts/banei_db_fetch.py",
                      "scripts/phase207_banei_market.py", "scripts/db_window_nar.py")}


def train_data(load_fn, end: str, pass_db: Path) -> tuple[list[dict], list[dict], dict, dict]:
    """2023-10-01〜end を読み、(全レース, BASE+EXTRA の特徴つきの対象レース, 水分, 通過)。"""
    races, moisture = load_fn(end)
    passes = load_passes({r["race_id"] for r in races}, pass_db)
    rs = p209.build(races, moisture)
    return races, with_extra(rs, extra_features(races, moisture, passes, rs)), moisture, passes


def scores_of(model: dict, d: dict) -> np.ndarray:
    """固定のモデル(JSON の 1 つ)のスコア。BASE は先頭の NB 列だけ。"""
    X = d["X"][:, :len(model["w"])]
    return model["T"] * d["s0"] + p209.z(X, np.array(model["mean"]), np.array(model["std"])) @ np.array(model["w"])


def fit_final(pass_db: Path = PASS_DB) -> dict:
    """BASE と BASE+EXTRA を、線形・L2 0.1 で TRAIN(2024-04〜2026-06)に当てはめて JSON に固定する。2026-06-30 より後は読まない。
    TRAIN のスコアのハッシュも残し、confirm で計算し直して同じでなければ止める(特徴のコード・データの変化を見つける。レビュー 3)。"""
    if MODEL_PATH.exists():
        raise WindowError(f"{MODEL_PATH} がある(1 回だけ)")
    races, use, _m, passes = train_data(p209.load, FINAL_TRAIN[1], pass_db)
    if races and races[-1]["date"] > FINAL_TRAIN[1]:
        raise WindowError("2026-06-30 より後を読んだ")
    cov = coverage(races, passes)
    if cov["with_pass"] < cov["races"]:
        raise WindowError(f"通過の取り残しがある: {cov}")
    d = p209.stack(p209.split(use, FINAL_TRAIN))
    T = p209.fit_temp(d["s0"], d)
    models = {}
    for name, ncol in (("base", NB), ("base+extra", NB + len(EXTRA))):
        dd = {**d, "X": d["X"][:, :ncol]}
        m = fit_fixed(dd, T * d["s0"], FINAL_L2)
        mod = {"T": float(T), "mean": [float(x) for x in m["mean"]], "std": [float(x) for x in m["std"]], "w": [float(x) for x in m["w"]],
               "converged": m["converged"], "features": (p209.FEATURES + EXTRA)[:ncol]}
        s = scores_of(mod, d)
        models[name] = {**mod, "train_ll": float(p209.race_ll(s, d).mean()), "train_score_sha256": p209.sha_scores(s)}
    out = {"phase": "phase210", "step": "fit-final", "created_at": datetime.now().isoformat(timespec="seconds"), "code": code_hashes(),
           "train": list(FINAL_TRAIN), "races": d["R"], "max_date": races[-1]["date"], "coverage": cov, "type": "M2_linear", "l2": FINAL_L2,
           "train_ll_m1": float(p209.race_ll(T * d["s0"], d).mean()), "models": models}
    MODEL_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def fwd_count(nar_db: Path = p209.ROOT / "keiba_nar.db", today: str | None = None, target: int | None = None) -> dict:
    """2026-10-01 以降のばんえいのレースの数(race_id と日付だけ。着順・オッズは読まない)。races の行は結果の取り込みで入るので
    レースの前には増えない。評価の終わり = 日付と race_id の順で FWD_RACES 番目のレースの開催日(その日は全部入れる。レビュー 4)。"""
    today = today or datetime.now().date().isoformat()
    c = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        rows = c.execute("SELECT date, count(*) FROM races WHERE substr(race_id,5,2) = '65' AND date >= ? AND date < ? GROUP BY date ORDER BY date",
                         (FWD_START, today)).fetchall()
    finally:
        c.close()
    target = target or FWD_RACES
    total, reached = 0, None
    for d, n in rows:
        total += n
        if reached is None and total >= target:
            reached = d
    return {"races": total, "days": len(rows), "target": target, "end_date": reached}


def load_direct(end: str, nar_db: Path = p209.ROOT / "keiba_nar.db") -> tuple[list[dict], dict]:
    """confirm 用: 2023-10-01〜end のばんえい(load_window_nar は 2026-06-30 で止まるので、ばんえいだけを読み取り専用で直接読む)。"""
    c = sqlite3.connect(f"file:{nar_db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        races = {rid: {"race_id": rid, "date": d, "conditions": cond or "", "rows": [], "pay": {"単勝": {}, "複勝": {}}}
                 for rid, d, cond in c.execute("SELECT race_id, date, conditions FROM races WHERE substr(race_id,5,2) = '65' AND date BETWEEN ? AND ?",
                                               (p209.HIST_FROM, end))}
        cols = ("horse_id", "horse_number", "post_position", "sex_age", "weight_carried", "jockey_id", "body_weight", "body_weight_diff",
                "time", "finish_position", "win_odds", "popularity")
        for row in c.execute(f"SELECT race_id, {', '.join(cols)} FROM entries WHERE substr(race_id,5,2) = '65'"):
            if row[0] in races:
                races[row[0]]["rows"].append(dict(zip(cols, row[1:])))
        for rid, bt, comb, yen in c.execute("SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE substr(race_id,5,2) = '65' "
                                            "AND bet_type IN ('単勝', '複勝')"):
            if rid in races:
                p = races[rid]["pay"][bt]
                p[comb] = (p.get(comb, 0) or 0) + (yen or 0)
    finally:
        c.close()
    out = sorted(races.values(), key=lambda r: (r["date"], r["race_id"]))
    return out, p209.read_moisture([r["race_id"] for r in out])


def check_confirm_ledger(text: str, sha: str, look: int) -> None:
    """台帳に「phase210 確かめ look k の開始」の行があり、固定のモデルの sha256 の頭 12 字が書かれていること。"""
    key = ledger_key(look)
    lines = [ln for ln in text.splitlines() if key in ln]
    if not any(sha[:12] in ln for ln in lines):
        raise WindowError(f"台帳に「{key}」の行(モデルの sha256 の頭 12 字 {sha[:12]})が無い")


def verdict(delta: dict, look: int) -> str:
    """主の ΔD の読み方(設計 4.8)。z = 点 ÷ SE(開催日のまとまり)。"""
    se = (delta["hi"] - delta["mean"]) / 1.96
    z = delta["mean"] / se if se > 0 else float("nan")
    bound = LOOKS[look][1]
    if z >= bound:
        return f"上積みを確認(z {z:.2f} ≥ {bound})"
    if look == 1:
        return f"1 回目の境に届かない(z {z:.2f} < {bound})。2 回目(1,800R)へ" + ("。点 ≤ 0 なので閉じるかを相談(拘束しない)" if delta["mean"] <= 0 else "")
    return f"弱い手がかり(点 > 0、z {z:.2f} < {bound})" if delta["mean"] > 0 else "今回のデータからは上積みを確認できない(点 ≤ 0)"


def pre_race_q(race_ids: list[str], db: Path = ODDS_DB, label: str = "m10") -> dict[str, dict[int, float]]:
    """phase208 の記録の発走 10 分前の単勝(race_id → {馬番: オッズ})。"""
    if not db.exists():
        return {}
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        out: dict[str, dict[int, float]] = defaultdict(dict)
        for rid, hn, o in c.execute("SELECT s.race_id, w.horse_number, w.win_odds FROM snap s JOIN snap_win w ON w.snap_id = s.id "
                                    "WHERE s.label = ? AND w.win_odds IS NOT NULL", (label,)):
            if rid in race_ids:
                out[rid][hn] = o
        return out
    finally:
        c.close()


MIN_ELIGIBLE = 0.95  # 除外の後に残るレースの割合がこれ未満なら止めて相談(データの欠けを疑う)


def confirm(look: int, pass_db: Path = PASS_DB, today: str | None = None) -> dict:
    """固定の 2 つのモデルで 2026-10-01〜評価の終わり(fwd_count の end_date)を見る(各回 1 回だけ)。当てはめ直さない。
    主 = 同じレースの 対数損失(BASE)− 対数損失(BASE+EXTRA)。出力は決まった集計だけ(2026-07〜09 の値は出さない)。"""
    out_path = confirm_out(look)
    if out_path.exists():
        raise WindowError(f"{out_path} がある(各回 1 回だけ)")
    if look == 2:
        prev = confirm_out(1)
        if not prev.exists():
            raise WindowError("1 回目がまだ")
        if json.loads(prev.read_text(encoding="utf-8"))["verdict"].startswith("上積みを確認"):
            raise WindowError("1 回目で確認して終わっている")
    sha = model_sha()
    check_confirm_ledger(LEDGER.read_text(encoding="utf-8"), sha, look)
    cnt = fwd_count(today=today, target=LOOKS[look][0])
    end = cnt["end_date"]
    if end is None:
        raise WindowError(f"件数が届いていない: {cnt}")
    if (today or datetime.now().date().isoformat()) <= end:
        raise WindowError("評価の終わりの日の結果がまだそろっていない(翌日以降に)")
    fixed = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    races, use, _m, passes = train_data(load_direct, end, pass_db)
    dtrain = p209.stack(p209.split(use, FINAL_TRAIN))
    for name, mod in fixed["models"].items():  # 特徴のコード・データが変わっていないか(レビュー 3)
        if p209.sha_scores(scores_of(mod, dtrain)) != mod["train_score_sha256"]:
            raise WindowError(f"TRAIN のスコアが固定の時と違う({name})。特徴のコードかデータが変わった")
    ev = [r for r in use if FWD_START <= r["date"] <= end and r["race_id"] not in FWD_EXCLUDE]  # 2026-07〜09 は履歴だけ
    n_all = sum(1 for r in races if FWD_START <= r["date"] <= end and r["race_id"] not in FWD_EXCLUDE)
    if not n_all or len(ev) / n_all < MIN_ELIGIBLE:
        raise WindowError(f"除外の後に残るレースが少ない: {len(ev)} / {n_all}(データの欠けを確かめて相談)")
    d = p209.stack(ev)
    sb, se = scores_of(fixed["models"]["base"], d), scores_of(fixed["models"]["base+extra"], d)
    m1 = fixed["models"]["base"]["T"] * d["s0"]
    main = paired_delta(d, sb, se)
    res = {"phase": "phase210", "step": f"confirm look {look}", "created_at": datetime.now().isoformat(timespec="seconds"), "code": code_hashes(),
           "model_sha256": sha, "period": [FWD_START, end], "counts": cnt, "races_all": n_all, "races_eval": d["R"],
           "pass_coverage": coverage([r for r in races if r["race_id"] in {x["race_id"] for x in ev}], passes),
           "main_delta_base_minus_extra": main, "bound_z": LOOKS[look][1], "verdict": verdict(main, look),
           "vs_market": {"base": p209.evaluate(d, m1, sb), "base+extra": p209.evaluate(d, m1, se)}}
    # 副 (a): 発走 10 分前の単勝を土台に(全頭の値があるレースだけ。モデルの log q の列も同じ時点の値に置き換える)
    pre = pre_race_q({r["race_id"] for r in ev})
    by_id = {r["race_id"]: r for r in races}
    sub = []
    for r in ev:
        nums = [x["horse_number"] for x in p209.starters(by_id[r["race_id"]]["rows"])]
        o = pre.get(r["race_id"], {})
        if nums and all(n in o for n in nums):
            q = np.array([1.0 / o[n] for n in nums])
            q = q / q.sum()
            X = r["X"].copy()
            X[:, p209.FEATURES.index("log_q")] = np.log(q)
            sub.append({**r, "q": q, "X": X})
    if sub:
        dp = p209.stack(sub)
        sbp, sep = scores_of(fixed["models"]["base"], dp), scores_of(fixed["models"]["base+extra"], dp)
        res["pre_m10"] = {"races": dp["R"], "delta_base_minus_extra": paired_delta(dp, sbp, sep),
                          "D_extra_vs_market": p209.cluster_mean(p209.race_ll(fixed["models"]["base"]["T"] * dp["s0"], dp)
                                                                 - p209.race_ll(sep, dp), dp["dates"])}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="phase210 ばんえいの脚質・馬場の向きの探索と確かめ")
    ap.add_argument("step", choices=("explore", "fit-final", "counts", "confirm"))
    ap.add_argument("--look", type=int, choices=(1, 2), default=None, help="confirm の回(1 = 930R、2 = 1,800R)")
    a = ap.parse_args(argv)
    if a.step == "explore":
        r = explore()
        print(json.dumps({"coverage": r["coverage"], "delta": r["delta_val_base_minus_extra"],
                          **{k: {"selected": v["selected"], "D": v["val"]["D"]} for k, v in r["versions"].items()}}, ensure_ascii=False, indent=1))
    elif a.step == "fit-final":
        r = fit_final()
        print(json.dumps({"train": r["train"], "races": r["races"], "max_date": r["max_date"], "coverage": r["coverage"], "train_ll_m1": r["train_ll_m1"],
                          **{k: {"train_ll": v["train_ll"], "converged": v["converged"]} for k, v in r["models"].items()}},
                         ensure_ascii=False, indent=1), "model_sha256", model_sha())
    elif a.step == "counts":
        print(json.dumps({k: fwd_count(target=n) for k, (n, _z) in LOOKS.items()}, ensure_ascii=False))
    else:
        if a.look is None:
            raise SystemExit("--look 1 か 2 が要る")
        r = confirm(a.look)
        print(json.dumps({k: r[k] for k in ("races_eval", "main_delta_base_minus_extra", "verdict", "pre_m10") if k in r}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
