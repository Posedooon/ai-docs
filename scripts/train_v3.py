"""中央モデル v3 の学習・調整・最終の検証(reports/phase29_v3_draft.md 7〜9章)。凍結の対象は編集しない。

- データ: keiba_hist.db + keiba.db(読み取り専用の結合)、血統は keiba_extra.db。
- 特徴量: v2 の 41 個(長い履歴で作り直す)+騎手の経験則(46 項目と合計点)+血統(8)。
- 期間: 学習 2020-07〜2024-12(2020-01〜06 は model_v2 の慣らし)、調整 2025-01〜12、最終の検証 2026-01-01〜09-27(1回だけ)。
- 形: 条件付きロジット(上位3着の重み 1.0/0.5/0.25)。案(全部入り・経験則なし・経験則は合計点だけ)を調整期間で比べる。

使い方:
  python scripts/train_v3.py build    … キャッシュの作り直し(血統・馬場の群を含む。phase103)
  python scripts/train_v3.py tune     … 調整期間で案と L2 を選ぶ(reports/phase29_logs/tune_v2.json。1 回だけ)
  python scripts/train_v3.py final-counts … 最終の参考の評価の段1: 件数・一致・ハッシュだけ(成績は出さない。final_counts.json)
  python scripts/train_v3.py final    … 段2: 選んだ案を学習+調整で当てはめ直し、2026 の参考の評価を 1 回(final.json)。config/model_v3.json に保存
                                         途中で落ちたときだけ、ユーザーの確認の後に --retry で 1 回(phase103 9章)
"""

from __future__ import annotations

import hashlib
import json
import math
import pickle
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import hist_recheck  # noqa: E402
import v3_features as v3f  # noqa: E402
import v3_final as vf  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.betting import scores_to_win_probabilities  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.probabilities import apply_temperature  # noqa: E402

JST = timezone(timedelta(hours=9))
TRAIN = ("2020-07-01", "2024-12-31")
TUNE = ("2025-01-01", "2025-12-31")
FINAL = ("2026-01-01", "2026-09-27")
L2_GRID = (0.0001, 0.0003, 0.001, 0.003, 0.01, 0.03, 0.1)  # 試しの調整で 0.001 が端だったため小さい側を足した
STAGE = (1.0, 0.5, 0.25)
CACHE = ROOT / "data" / "cache" / "v3_rows.pkl"
LOG_DIR = ROOT / "reports" / "phase29_logs"
MODEL_PATH = ROOT / "config" / "model_v3.json"
N_BOOT = 10_000
V2N = list(m2.FEATURE_NAMES)
GOING = list(v3f.GOING_FEATURES)
BASE_NAMES = V2N + list(v3f.LORE_FEATURES) + list(v3f.PED_FEATURES)
ALL_NAMES = BASE_NAMES + GOING
VARIANTS = {
    "full": BASE_NAMES,
    "no_lore": V2N + list(v3f.PED_FEATURES),
    "lore_score": V2N + ["lore_score"] + list(v3f.PED_FEATURES),
    "v2_features_long": V2N,  # 参考: 長い履歴だけの効果
    "full_going": ALL_NAMES,  # phase103: 馬場の群を足す
    "no_lore_going": V2N + list(v3f.PED_FEATURES) + GOING,
}
EXPECTED_ROWS = {"train": 14905, "tune": 3330}  # 10/14 の tune.json と同じ件数(phase103 4章の守り)
# 最終の参考の評価(phase103 9章)
V2_CACHE = ROOT / "data" / "cache" / "v2_rows_keiba_final.pkl"
TUNE_LOG = LOG_DIR / "tune_v2.json"
COUNTS_PATH = LOG_DIR / "final_counts.json"
FINAL_PATH = LOG_DIR / "final.json"
STARTED_PATH = LOG_DIR / "final_started.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase103 9章 段2(final)の開始の行"
FREEZE = ROOT / "reports" / "model_freeze.json"
CODE_FILES = (ROOT / "scripts" / "train_v3.py", ROOT / "scripts" / "v3_final.py", ROOT / "scripts" / "v3_features.py",
              ROOT / "scripts" / "jockey_lore.py", ROOT / "scripts" / "hist_recheck.py",
              *(ROOT / "src" / "keiba_ai" / n for n in ("train_v2.py", "model_v2.py", "model.py", "probabilities.py", "betting.py")))
N_TAU_BLOCKS = 4


def build_rows(refresh: bool = False) -> list:
    if CACHE.exists() and not refresh:
        return pickle.loads(CACHE.read_bytes())
    conn = hist_recheck.union_connection()
    rows = m2.build_dataset(conn, HorseRaceAdvisor().score)
    rows = [r for r in rows if r.date <= FINAL[1]]
    lore = v3f.lore_flags(conn, FINAL[1])
    pedigree = v3f.load_pedigree()
    ped = v3f.pedigree_features(conn, FINAL[1], pedigree)
    figs = v3f.collect_figs(conn, FINAL[1])
    going = v3f.going_features(conn, FINAL[1], pedigree, figs)
    going_first = v3f.going_features(conn, FINAL[1], pedigree, figs, proxy="first")
    conds = dict(conn.execute("SELECT race_id, track_condition FROM races").fetchall())
    nl, npd = len(v3f.LORE_FEATURES), len(v3f.PED_FEATURES)
    for r in rows:
        extra = [np.concatenate([lore.get((r.race_id, k), np.zeros(nl)), ped.get((r.race_id, k), np.r_[np.zeros(npd - 1), 1.0]),
                                 going.get((r.race_id, k), v3f.GOING_DEFAULT)]) for k in r.keys]
        r.X = np.hstack([r.X, np.array(extra)])
        r.going_first = np.array([going_first.get((r.race_id, k), v3f.GOING_DEFAULT) for k in r.keys])  # 参考の版(R1)
        r.track_condition = conds.get(r.race_id)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_bytes(pickle.dumps(rows))
    return rows


def subset(rows, names, proxy_first: bool = False):
    idx = [ALL_NAMES.index(n) for n in names]
    g0 = ALL_NAMES.index(GOING[0])
    fields = m2.RaceRow.__dataclass_fields__
    out = []
    for r in rows:
        c = m2.RaceRow(**{k: v for k, v in r.__dict__.items() if k in fields})
        X = r.X
        if proxy_first:
            X = X.copy()
            X[:, g0:g0 + len(GOING)] = r.going_first
        c.X = X[:, idx]
        out.append(c)
    return out


def check_rows(tr, tu) -> float:
    """作り直したキャッシュの守り: 件数が前と同じで、血統が入っていること(phase103 4章)。"""
    got = {"train": len(tr), "tune": len(tu)}
    if got != EXPECTED_ROWS:
        raise SystemExit(f"件数が前と違う: {got} != {EXPECTED_ROWS}")
    cov = float(np.mean([r.X[:, ALL_NAMES.index("ped_missing")].mean() < 0.5 for r in tu]))
    if not cov > 0:
        raise SystemExit("血統が入っていない(pedigree_coverage = 0)。キャッシュを作り直す")
    return cov


def period(rows, p):
    return [r for r in rows if p[0] <= r.date <= p[1]]


def ll_per_race(model, rows) -> np.ndarray:
    out = []
    for r in rows:
        p = model.win_probabilities(r.X)
        w = next(i for i, k in enumerate(r.keys) if r.finish[k] == 1)
        out.append(-math.log(max(float(p[w]), 1e-12)))
    return np.array(out)


def tune() -> dict:
    out_path = LOG_DIR / "tune_v2.json"
    if out_path.exists():
        raise SystemExit(f"{out_path.name} があるので止める(調整は 1 回だけ。phase103)")
    rows = build_rows()
    tr, tu = period(rows, TRAIN), period(rows, TUNE)
    cov = check_rows(tr, tu)
    wet = np.array([r.track_condition in v3f.WET for r in tu])
    res = {}
    for name, names in VARIANTS.items():
        best = None
        for l2 in L2_GRID:
            mdl = m2.fit_conditional_logit(subset(tr, names), l2, feature_names=names, stage_weights=STAGE)
            ll = ll_per_race(mdl, subset(tu, names))
            res.setdefault(name, {})[str(l2)] = float(ll.mean())
            if best is None or ll.mean() < best[1]:
                best = (l2, float(ll.mean()), float(ll[wet].mean()), mdl)
        res[name]["best"] = {"l2": best[0], "logloss": best[1], "logloss_wet_races(参考)": best[2]}
        if name in ("full_going", "no_lore_going"):  # 参考: 今日の馬場を朝の代わり(その日の最初のレース)にした版(R1)
            mdl = m2.fit_conditional_logit(subset(tr, names, True), best[0], feature_names=names, stage_weights=STAGE)
            res[name]["best"]["logloss_proxy_first(参考)"] = float(ll_per_race(mdl, subset(tu, names, True)).mean())
        if name == "full_going":
            res[name]["coef_going"] = {n: float(w) for n, w in zip(names, best[3].coef) if n in GOING}
    res["rows"] = {"train": len(tr), "tune": len(tu), "tune_wet_races": int(wet.sum())}
    res["pedigree_coverage"] = cov
    res["note"] = "phase103。tune.json(2026-10-14)は血統なしのキャッシュで作られ無効。選び方: 最も良い案、差 0.001 未満なら特徴量の少ない方"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


# --- 最終の参考の評価(phase103 9章) ------------------------------------------------------


def _sha(p: Path) -> str | None:
    """改行コードをそろえた sha256(作業ツリーの CRLF と LF で変わらないように)。"""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() if p.exists() else None


def _sha_bin(p: Path) -> str | None:
    if not p.exists():
        return None
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def settings() -> dict:
    tune_log = json.loads(TUNE_LOG.read_text(encoding="utf-8"))
    rules = json.loads((ROOT / "config" / "betting_rules.json").read_text(encoding="utf-8"))
    return {"train": TRAIN, "tune": TUNE, "final": FINAL, "stage": STAGE,
            "l2": {"full": tune_log["full"]["best"]["l2"], "no_lore": tune_log["no_lore"]["best"]["l2"]},
            "n_tau_blocks": N_TAU_BLOCKS, "n_boot": vf.N_BOOT, "seed": vf.SEED, "n_folds": vf.N_FOLDS,
            "bands": [list(b) for b in vf.BANDS], "a1_beta": rules["beta"]}


def _table_hash(conn, sql: str, args=()) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    for row in conn.execute(sql, args):
        h.update(repr(row).encode("utf-8"))
        n += 1
    return h.hexdigest(), n


def db_fingerprint() -> dict:
    """2026-09-27 までの races・entries の中身の指紋(結合 DB と keiba.db)と血統の表。値は出さない。"""
    out = {}
    rc = hist_recheck.TABLES["races"]
    ec = ", ".join(f"e.{c.strip()}" for c in hist_recheck.TABLES["entries"].split(","))
    main = sqlite3.connect(f"file:{hist_recheck.MAIN_DB.as_posix()}?mode=ro", uri=True)
    for name, conn in (("union", hist_recheck.union_connection()), ("keiba", main)):
        out[f"{name}_races"] = _table_hash(conn, f"SELECT {rc} FROM races WHERE date <= ? ORDER BY race_id", (FINAL[1],))
        out[f"{name}_entries"] = _table_hash(
            conn, f"SELECT {ec} FROM entries e JOIN races r ON r.race_id = e.race_id WHERE r.date <= ? "
                  "ORDER BY e.race_id, e.horse_number, e.horse_id", (FINAL[1],))
    extra = sqlite3.connect(f"file:{v3f.EXTRA_DB.as_posix()}?mode=ro", uri=True)
    out["pedigree"] = _table_hash(extra, "SELECT horse_id, sire_id, dam_sire_id, status FROM pedigree ORDER BY horse_id")
    return {k: {"sha256": v[0], "rows": v[1]} for k, v in out.items()}


def git_state() -> dict:
    files = [str(p.relative_to(ROOT)) for p in CODE_FILES]
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *files], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    return {"head": head, "dirty_code": [d for d in dirty if d.strip()]}


def fingerprints() -> dict:
    """段1 と段2 で同じでなければならない物(HEAD は台帳の追記で変わるので記録だけ)。"""
    s = settings()
    return {"code_sha256": {p.name: _sha(p) for p in CODE_FILES},
            "settings": s, "settings_sha256": hashlib.sha256(json.dumps(s, sort_keys=True).encode()).hexdigest(),
            "tune_v2_sha256": _sha(TUNE_LOG), "v3_cache_sha256": _sha_bin(CACHE), "v2_cache_sha256": _sha_bin(V2_CACHE),
            "model_v2_sha256": _sha_bin(ROOT / "config" / "model_v2.json"), "db": db_fingerprint()}


def freeze_mismatches() -> list[str]:
    import m003_group_compare as mg

    return mg.freeze_mismatches()


def v2_final_rows(refresh: bool = False) -> list:
    """v2 の行: 運用・学習と同じく keiba.db だけで作る(慣らし 180 日)。2026 の最終の期間だけを残す。"""
    if V2_CACHE.exists() and not refresh:
        return pickle.loads(V2_CACHE.read_bytes())
    conn = sqlite3.connect(f"file:{hist_recheck.MAIN_DB.as_posix()}?mode=ro", uri=True)
    rows = [r for r in m2.build_dataset(conn, HorseRaceAdvisor().score) if FINAL[0] <= r.date <= FINAL[1]]
    V2_CACHE.parent.mkdir(parents=True, exist_ok=True)
    V2_CACHE.write_bytes(pickle.dumps(rows))
    return rows


def pair_rows(rows3: list, rows2: list) -> tuple[list, dict]:
    """両方にあり馬の集合も一致するレースの (v3 の行, v2 の行)。成績は使わない。"""
    by2 = {r.race_id: r for r in rows2}
    ids3 = {r.race_id for r in rows3}
    pairs, mismatch = [], []
    for r in rows3:
        r2 = by2.get(r.race_id)
        if r2 is None:
            continue
        if set(r2.keys) == set(r.keys):
            pairs.append((r, r2))
        else:
            mismatch.append(r.race_id)
    only3 = sorted(ids3 - set(by2))
    only2 = sorted(set(by2) - ids3)
    return pairs, {"common": len(pairs), "keys_mismatch": len(mismatch), "only_v3": len(only3), "only_v2": len(only2),
                   "keys_mismatch_ids": mismatch[:50], "only_v3_ids": only3, "only_v2_ids": only2[:50]}


def final_counts() -> dict:
    """段1: 件数・一致・ハッシュだけ。着順・払戻・成績は出さない。"""
    if COUNTS_PATH.exists():
        raise SystemExit(f"{COUNTS_PATH.name} があるので止める(段1 は 1 回。phase103 9章)")
    bad = freeze_mismatches()
    if bad:
        raise SystemExit(f"model_freeze と違うファイルがある: {bad}")
    git = git_state()
    if git["dirty_code"]:
        raise SystemExit(f"コードに未コミットの変更がある: {git['dirty_code']}")
    rows = build_rows()
    tr, tu = period(rows, TRAIN), period(rows, TUNE)
    check_rows(tr, tu)
    fin3 = period(rows, FINAL)
    fin2 = v2_final_rows(refresh=True)
    pairs, match = pair_rows(fin3, fin2)
    if not pairs:
        raise SystemExit("両方にあるレースが 0")
    main = sqlite3.connect(f"file:{hist_recheck.MAIN_DB.as_posix()}?mode=ro", uri=True)
    in_keiba = {rid for (rid,) in main.execute("SELECT race_id FROM races WHERE date BETWEEN ? AND ?", FINAL)}
    match["only_v3_reason"] = {"keiba.db に無い": sum(1 for i in match["only_v3_ids"] if i not in in_keiba),
                               "keiba.db にあるが v2 の行に無い": sum(1 for i in match["only_v3_ids"] if i in in_keiba)}
    match["only_v3_ids"] = match["only_v3_ids"][:50]
    common3 = [p[0] for p in pairs]
    lore_idx = {n: ALL_NAMES.index(n) for n in v3f.LORE_FEATURES if n != "lore_score"}
    lore = {n: int(sum((r.X[:, j] > 0).sum() for r in common3)) for n, j in lore_idx.items()}
    pm = ALL_NAMES.index("ped_missing")
    fwm = ALL_NAMES.index("fig_wet_missing")
    horses = sum(len(r.keys) for r in common3)
    ids = [r.race_id for r in common3]
    ph = ",".join("?" * len(ids))
    odds_rows = main.execute(f"SELECT COUNT(*), COUNT(DISTINCT race_id) FROM odds_history WHERE race_id IN ({ph})", ids).fetchone()
    no_odds = sum(1 for _, r2 in pairs if any(not r2.win_odds.get(k) for k in r2.keys))
    out = {
        "note": "phase103 9章 段1。件数・一致・ハッシュだけ(着順・払戻・成績は出さない)",
        "created_at": datetime.now(JST).isoformat(timespec="seconds"), "git": git,
        "rows": {"train": len(tr), "tune": len(tu), "final_v3": len(fin3), "final_v2": len(fin2)},
        "match": match,
        "common": {"races": len(pairs), "horses": horses, "days": len({r.date for r in common3}),
                   "first": min(r.date for r in common3), "last": max(r.date for r in common3),
                   "wet_races": sum(1 for r in common3 if r.track_condition in v3f.WET),
                   "track_condition_missing": sum(1 for r in common3 if not r.track_condition),
                   "races_with_missing_win_odds": no_odds},
        "lore_flags_horses": lore,
        "pedigree_coverage_horses": float(sum((r.X[:, pm] < 0.5).sum() for r in common3) / horses),
        "fig_wet_missing_share": float(sum(r.X[:, fwm].sum() for r in common3) / horses),
        "odds_history": {"rows": odds_rows[0], "races": odds_rows[1]},
        "model_freeze_mismatch": bad,
        **fingerprints(),
    }
    COUNTS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _probs(model, X, tau: float) -> tuple[np.ndarray, np.ndarray]:
    raw = model.win_probabilities(X)
    t = apply_temperature(dict(enumerate(raw.tolist())), tau)
    return raw, np.array([t[i] for i in range(len(raw))])


def _model_json(model) -> dict:
    return {k: (np.asarray(v).tolist() if isinstance(v, (list, np.ndarray)) else v) for k, v in model.__dict__.items()}


def final(retry: bool = False) -> dict:
    """段2: 2026 の参考の評価を 1 回(phase103 9章)。"""
    if FINAL_PATH.exists():
        raise SystemExit(f"{FINAL_PATH.name} があるので止める(1 回だけ)")
    if STARTED_PATH.exists():
        st = json.loads(STARTED_PATH.read_text(encoding="utf-8"))
        if not retry:
            raise SystemExit("前の段2 が途中で落ちている。ユーザーの確認の後に --retry で 1 回だけ再実行できる")
        if st.get("retries", 0) >= 1:
            raise SystemExit("再実行は 1 回だけ")
    elif retry:
        raise SystemExit("--retry は段2 が途中で落ちたときだけ")
    if not COUNTS_PATH.exists():
        raise SystemExit("段1(final-counts)が無い")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に開始の行({LEDGER_MARK})が無い")
    counts = json.loads(COUNTS_PATH.read_text(encoding="utf-8"))
    bad = freeze_mismatches()
    if bad:
        raise SystemExit(f"model_freeze と違うファイルがある: {bad}")
    git = git_state()
    if git["dirty_code"]:
        raise SystemExit(f"コードに未コミットの変更がある: {git['dirty_code']}")
    fp = json.loads(json.dumps(fingerprints()))  # 段1 の JSON とそろえる(tuple → list)
    diff = [k for k in fp if fp[k] != counts.get(k)]
    if diff:
        raise SystemExit(f"段1 と違う: {diff}")
    rows = build_rows()
    tr, tu = period(rows, TRAIN), period(rows, TUNE)
    check_rows(tr, tu)
    pairs, match = pair_rows(period(rows, FINAL), v2_final_rows())
    if {k: match[k] for k in ("common", "keys_mismatch", "only_v3", "only_v2")} != \
            {k: counts["match"][k] for k in ("common", "keys_mismatch", "only_v3", "only_v2")}:
        raise SystemExit("段1 と対象の件数が違う")
    STARTED_PATH.write_text(json.dumps({"started_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git["head"],
                                        "retries": 1 if retry else 0}, ensure_ascii=False), encoding="utf-8")

    s = fp["settings"]
    trtu = tr + tu
    fitted = {}
    for name in ("full", "no_lore"):
        names, l2 = VARIANTS[name], s["l2"][name]
        sub = subset(trtu, names)

        def fit(rs, names=names, l2=l2):
            return m2.fit_conditional_logit(rs, l2, feature_names=names, stage_weights=STAGE)

        calib = vf.oof_calibration(sub, fit, N_TAU_BLOCKS)
        fitted[name] = (names, fit(sub), calib)
    art = m2.load_artifact()
    v2m, c2 = m2.model_from_artifact(art), art.calibration
    fin3 = [p[0] for p in pairs]
    X = {name: [r.X for r in subset(fin3, fitted[name][0])] for name in fitted}

    L = {k: [] for k in ("v3", "v2", "v3_raw", "v2_raw", "v3_no_lore", "a1")}
    dates, wet, mkt_cases3, mkt_cases2, mkt_dates, mkt_idx = [], [], [], [], [], []
    place = {"v3": [], "v2": []}
    heads, hit = [], {k: [] for k in ("v3", "v2", "a1", "fav")}
    probs_for_bands = {"v3": [], "v2": [], "a1": []}
    winners = []
    for i, (r3, r2) in enumerate(pairs):
        keys = r3.keys
        j2 = [r2.keys.index(k) for k in keys]
        w = next(n for n, k in enumerate(keys) if r3.finish[k] == 1)
        if r2.finish[keys[w]] != 1:
            raise SystemExit(f"v2 と v3 で勝ち馬が違う: {r3.race_id}")
        top3 = np.array([1.0 if r3.finish[k] <= 3 else 0.0 for k in keys])
        p3raw, p3 = _probs(fitted["full"][1], X["full"][i], fitted["full"][2]["tau"])
        _, p3nl = _probs(fitted["no_lore"][1], X["no_lore"][i], fitted["no_lore"][2]["tau"])
        raw2 = v2m.win_probabilities(r2.X)
        p2raw = raw2[j2]
        t2 = apply_temperature(dict(enumerate(raw2.tolist())), c2["tau"])
        p2 = np.array([t2[j] for j in j2])
        a1 = scores_to_win_probabilities(dict(zip(r2.keys, r2.a1_scores)), beta=s["a1_beta"])
        pa1 = np.array([a1[k] for k in keys])
        for k, p in (("v3", p3), ("v2", p2), ("v3_raw", p3raw), ("v2_raw", p2raw), ("v3_no_lore", p3nl), ("a1", pa1)):
            L[k].append(vf.win_ll(p, w))
        dates.append(r3.date)
        wet.append(r3.track_condition in v3f.WET)
        place["v3"].append(vf.place_ll(p3, top3, fitted["full"][2]["lam2"], fitted["full"][2]["lam3"])[0])
        place["v2"].append(vf.place_ll(p2, top3, c2["lam2"], c2["lam3"])[0])
        heads.append(len(keys))
        odds = [r2.win_odds.get(k) for k in keys]
        for k, p in (("v3", p3), ("v2", p2), ("a1", pa1)):
            hit[k].append(top3[int(np.argmax(p))])
            probs_for_bands[k].append(p)
        if all(o and o > 0 for o in odds):
            hit["fav"].append(top3[int(np.argmin(odds))])
            q = np.array([1.0 / o for o in odds])
            lq = np.log(q / q.sum())
            mkt_cases3.append((lq, np.log(np.clip(p3, vf.EPS, 1)), w))
            mkt_cases2.append((lq, np.log(np.clip(p2, vf.EPS, 1)), w))
            mkt_dates.append(r3.date)
            mkt_idx.append(i)
        else:
            hit["fav"].append(np.nan)
        winners.append(w)

    A = {k: np.array(v) for k, v in L.items()}
    ones = np.ones(len(dates))

    def theta(a, b, mask=None, dts=dates):
        d = a - b
        m = np.ones(len(d), bool) if mask is None else np.asarray(mask)
        r = vf.negate(vf.boot_ratio(d[m], np.ones(m.sum()), [x for x, k in zip(dts, m) if k]))
        return {**r, "axis1": vf.axis1(r)}

    primary = theta(A["v3"], A["v2"])
    mix3, prm3 = vf.crossfit_mix(mkt_cases3, mkt_dates)
    mix2, prm2 = vf.crossfit_mix(mkt_cases2, mkt_dates)
    lm3 = np.array([vf.win_ll(p, c[2]) for p, c in zip(mix3, mkt_cases3)])
    lm2 = np.array([vf.win_ll(p, c[2]) for p, c in zip(mix2, mkt_cases2)])
    lq = np.array([vf.win_ll(np.exp(c[0]), c[2]) for c in mkt_cases3])
    top3_by_i = {i: np.array([1.0 if pairs[i][0].finish[k] <= 3 else 0.0 for k in pairs[i][0].keys]) for i in mkt_idx}
    pm3 = np.array([vf.place_ll(p, top3_by_i[i], fitted["full"][2]["lam2"], fitted["full"][2]["lam3"])[0] for p, i in zip(mix3, mkt_idx)])
    pm2 = np.array([vf.place_ll(p, top3_by_i[i], c2["lam2"], c2["lam3"])[0] for p, i in zip(mix2, mkt_idx)])
    hm = np.array([heads[i] for i in mkt_idx], float)
    pl3, pl2, hd = np.array(place["v3"]), np.array(place["v2"]), np.array(heads, float)
    hits = {k: np.array(v, float) for k, v in hit.items()}
    fav_ok = ~np.isnan(hits["fav"])

    out = {
        "note": "phase103 9章 段2。2026-01-01〜09-27 は汚染ありの参考の評価(採用の判断に使わない)。"
                "θ = v2 の対数損失 − v3 の対数損失(正 = v3 が良い)。v3 の経験則は確定オッズの人気を使う(予想時点より有利)",
        "created_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git["head"], "retry": retry,
        "races": len(dates), "days": len(set(dates)),
        "calibration": {"v3_full": fitted["full"][2], "v3_no_lore": fitted["no_lore"][2], "v2": c2},
        "mean_logloss_win": {k: float(v.mean()) for k, v in A.items()},
        "primary(θ = v2 − v3、勝ち馬の対数損失)": primary,
        "axis2": "M 未設定のため判定不可",
        "secondary(判定に使わない)": {
            "S1 補正なしどうし θ": theta(A["v3_raw"], A["v2_raw"]),
            "S2 経験則なしの v3 θ(v2 − v3_no_lore)": theta(A["v3_no_lore"], A["v2"]),
            "S3 市場 + モデル": {
                "races": len(mkt_cases3), "params_v3(a,b)_by_fold": prm3, "params_v2(a,b)_by_fold": prm2,
                "mean_logloss_market": float(lq.mean()), "mean_logloss_mix_v3": float(lm3.mean()), "mean_logloss_mix_v2": float(lm2.mean()),
                "θ 勝ち(mix_v2 − mix_v3)": {**(r := vf.negate(vf.boot_ratio(lm3 - lm2, np.ones(len(lm3)), mkt_dates))), "axis1": vf.axis1(r)},
                "θ 3着内 ×1000/頭(mix_v2 − mix_v3)": vf.negate(vf.boot_ratio((pm3 - pm2) * 1000, hm, mkt_dates)),
            },
            "S4 3着内の対数損失 ×1000/頭": {"v3": float(pl3.sum() / hd.sum() * 1000), "v2": float(pl2.sum() / hd.sum() * 1000),
                                       "θ(v2 − v3)": vf.negate(vf.boot_ratio((pl3 - pl2) * 1000, hd, dates))},
            "S5 本命の3着内率": {"rates": {k: float(np.nanmean(v)) for k, v in hits.items()},
                            "v3 − v2": vf.boot_ratio(hits["v3"] - hits["v2"], ones, dates),
                            "v3 − 1番人気": vf.boot_ratio((hits["v3"] - hits["fav"])[fav_ok], np.ones(fav_ok.sum()),
                                                       [d for d, k in zip(dates, fav_ok) if k])},
            "S6 校正(実績 ÷ 予測)": {k: vf.bands(v, winners) for k, v in probs_for_bands.items()},
            "S7 道悪だけ θ": {**theta(A["v3"], A["v2"], wet), "races": int(np.sum(wet))},
            "S8 A1 との差": {"θ(a1 − v3)": theta(A["v3"], A["a1"]), "θ(a1 − v2)": theta(A["v2"], A["a1"]),
                          "note": "A1 の β の評価は 2025-11〜2026-09 を含む(汚染あり)。a1_scores は train_v2 と同じ近似"},
        },
        "fingerprints": fp,
    }
    FINAL_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    names, mdl, calib = fitted["full"]
    MODEL_PATH.write_text(json.dumps({
        "kind": "v3", "variant": "full", "model": _model_json(mdl), "calibration": calib,
        "train_period": [TRAIN[0], TUNE[1]], "stage_weights": STAGE, "fitted_at": out["created_at"], "head": git["head"],
        "code_sha256": fp["code_sha256"], "v3_cache_sha256": fp["v3_cache_sha256"],
        "note": "phase103 9章。影の予想と Forward の登録は別の phase(ユーザーの決定の後)。経験則の人気は確定オッズで学習",
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv):
    mode = argv[0] if argv else "tune"
    if mode == "tune":
        print(json.dumps(tune(), ensure_ascii=False, indent=1))
    elif mode == "build":
        rows = build_rows(refresh=True)
        print(len(rows), rows[0].date, rows[-1].date, rows[0].X.shape)
    elif mode == "final-counts":
        print(json.dumps(final_counts(), ensure_ascii=False, indent=1))
    elif mode == "final":
        out = final(retry="--retry" in argv[1:])
        print(json.dumps({k: out[k] for k in ("races", "days", "mean_logloss_win", "primary(θ = v2 − v3、勝ち馬の対数損失)", "axis2")},
                         ensure_ascii=False, indent=1))
    else:
        raise SystemExit(f"不明なモード: {mode}")


if __name__ == "__main__":
    main(sys.argv[1:])
