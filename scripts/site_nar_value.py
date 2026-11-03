"""地方の札「人気のわりに来そう」(phase206、表示と記録だけ。reports/phase206_nar_tree_display_design.md)。

- v = 木の勝率 ÷ 市場の勝率。木 = config/nar_tree_display.json(phase191 の B7 を phase206 で書き出した物。sklearn は使わず
  numpy で辿る)、市場 = config/nar_market_base.json の M0*(読むだけ。sha256 が書き出したときと違えば札を出さない)。
- 入力は発走前の物だけ: 朝の予想の行の features_json(前日までの履歴の 32 列)、r["signals"]["odds"](発走 60 分前〜発走の
  最後の出馬表の単勝、site_signals.nar_live_odds)、race_json(場・距離・馬場)。芝・ダートは書き出しの中の場と距離の多数。
- 札: v ≥ tag_v かつ その出馬表で tag_pop_max 番人気以内。帯広・発走後に作った予想・出走 5 頭未満には出さない。
- 予想の確率・判定・買い目・本命には使わない。作れなければ出さない(サイトは止めない)。
- 記録: data/nar_value/YYYY-MM.jsonl に追記だけ。発走前のサイトの時点で、内容が変わったときに 1 行(全馬の v・人気・単勝)。
  結果は書かない。見方は設計 v1.1 の 7 章(札の馬 600 頭の後に 1 回、記述)。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

MODEL_PATH = ROOT / "config" / "nar_tree_display.json"
M0_PATH = ROOT / "config" / "nar_market_base.json"
LOG_DIR = ROOT / "data" / "nar_value"
LABEL = "人気のわりに来そう"
NOTE = ("近走の着順・タイム・調教師などから見ると、発走前のオッズの見込みより勝ちやすい馬(1〜8番人気)。"
        "2026年1〜6月の地方では、この条件の馬はオッズの見込みの約1.3倍勝ち、3着以内は約1.1倍だった。"
        "単勝・複勝の回収率は87%・78%で、買えば儲かるという意味ではない。予想の確率・判定・買い目には入れていない。")
BANEI = "65"
MIN_RUNNERS = 5
COND_ORD = {"良": 0.0, "稍重": 1.0, "重": 2.0, "不良": 3.0}
EPS = 1e-12
_cache: dict = {}


# ---- 木(書き出した JSON を numpy で辿る。sklearn の TreePredictor.predict と同じ分かれ方) --------------------
def _np_tree(t: dict) -> dict:
    n = t["nodes"]
    return {"baseline": float(t["baseline"]), "value": np.asarray(n["value"], dtype=float),
            "feature_idx": np.asarray(n["feature_idx"], dtype=np.int64), "num_threshold": np.asarray(n["num_threshold"], dtype=float),
            "missing_go_to_left": np.asarray(n["missing_go_to_left"], dtype=bool), "left": np.asarray(n["left"], dtype=np.int64),
            "right": np.asarray(n["right"], dtype=np.int64), "is_leaf": np.asarray(n["is_leaf"], dtype=bool),
            "is_categorical": np.asarray(n["is_categorical"], dtype=bool), "bitset_idx": np.asarray(n["bitset_idx"], dtype=np.int64),
            "raw_left": np.asarray(t["raw_left_cat_bitsets"], dtype=np.uint64).reshape(-1, 8),
            "known": np.asarray(t["known_cat_bitsets"], dtype=np.uint64).reshape(-1, 8),
            "f_idx_map": np.asarray(t["f_idx_map"], dtype=np.int64),
            "cat_cols": [int(c) for c in t["cat_cols"]], "num_cols": [int(c) for c in t["num_cols"]],
            "categories": [np.asarray(c, dtype=float) for c in t["categories"]]}


def _preprocess(t: dict, X: np.ndarray) -> np.ndarray:
    """sklearn の前処理と同じ: カテゴリの列を前に置き、学習で見た値を 0..K−1 に(知らない値・欠けは NaN)、続けて数の列。"""
    cols = []
    for c, cats in zip(t["cat_cols"], t["categories"]):
        x = X[:, c]
        enc = np.full(len(x), np.nan)
        for k, val in enumerate(cats):
            enc[x == val] = float(k)
        cols.append(enc[:, None])
    return np.hstack(cols + [X[:, t["num_cols"]]]) if cols else X[:, t["num_cols"]]


def _in_bitset(bits: np.ndarray, rows: np.ndarray, vals: np.ndarray) -> np.ndarray:
    if len(bits) == 0:
        return np.zeros(len(vals), dtype=bool)
    word = bits[rows, vals // 32]
    return ((word >> (vals % 32).astype(np.uint64)) & np.uint64(1)).astype(bool)


def tree_predict(t: dict, X: np.ndarray) -> np.ndarray:
    """1 本の木の予測(baseline + 葉の値)。前処理の後、欠けは missing_go_to_left、カテゴリの列は左の集合 → 左、
    知っている値 → 右、負の値・知らない値は欠けと同じ。"""
    X = _preprocess(t, np.asarray(X, dtype=float))
    node = np.zeros(len(X), dtype=np.int64)
    for _ in range(len(t["value"]) + 1):
        idx = np.flatnonzero(~t["is_leaf"][node])
        if len(idx) == 0:
            break
        nd = node[idx]
        x = X[idx, t["feature_idx"][nd]]
        miss_left = t["missing_go_to_left"][nd]
        nan = np.isnan(x)
        cat = t["is_categorical"][nd] & ~nan
        num = ~nan & ~cat
        go_left = miss_left.copy()
        go_left[num] = x[num] <= t["num_threshold"][nd[num]]
        if cat.any():
            xc, ndc = x[cat], nd[cat]
            ok = (xc >= 0) & (xc < 256)
            vi = np.where(ok, xc, 0).astype(np.int64)
            left = _in_bitset(t["raw_left"], t["bitset_idx"][ndc], vi) & ok
            known = _in_bitset(t["known"], t["f_idx_map"][t["feature_idx"][ndc]], vi) & ok
            go_left[cat] = np.where(left, True, np.where(known, False, miss_left[cat]))
        node[idx] = np.where(go_left, t["left"][nd], t["right"][nd])
    return t["baseline"] + t["value"][node]


def tree_scores(art: dict, X: np.ndarray) -> np.ndarray:
    """木の和 f(x) = nu × Σ(baseline + 葉)。phase191 score_b の log M0* に足す部分。"""
    f = np.zeros(len(X))
    for t in art["_trees"]:
        f += art["nu"] * tree_predict(t, X)
    return f


def load(path: Path = MODEL_PATH, m0_path: Path = M0_PATH) -> dict | None:
    """書き出し(読めない・市場の config の sha256 が違えば None)。サイトを 1 回作る間は読み直さない。"""
    key = (str(path), str(m0_path))
    if key not in _cache:
        art = None
        try:
            raw = Path(path).read_bytes()
            m0_raw = Path(m0_path).read_bytes()
            a = json.loads(raw.decode("utf-8"))
            if hashlib.sha256(m0_raw).hexdigest() == a["m0_config_sha256"]:
                a["_m0"] = json.loads(m0_raw.decode("utf-8"))
                a["_sha256"] = hashlib.sha256(raw).hexdigest()
                a["_trees"] = [_np_tree(t) for t in a["trees"]]
                art = a
        except (OSError, ValueError, KeyError, TypeError):
            art = None
        _cache[key] = art
    return _cache[key]


# ---- 1 レース -------------------------------------------------------------------------------
def pop_ranks(q: np.ndarray, hn: np.ndarray) -> np.ndarray:
    order = sorted(range(len(q)), key=lambda i: (-q[i], hn[i]))  # nar_market_base.load_races と同じ(同じ q は馬番の小さい方を上)
    pop = np.empty(len(q), dtype=int)
    pop[order] = np.arange(1, len(q) + 1)
    return pop


def race_input(art: dict, features_json: str, odds: dict, race: dict, race_id: str) -> tuple[dict | None, str | None]:
    """(入力, None) か (None, 理由)。列の並びは phase191 の ALL(32 列 + 市場・レース 8 列 + 32 列のレース内の差)。"""
    import nar_market_base as nmb
    fj = json.loads(features_json)
    if list(fj["names"]) != list(art["v1_features"]):
        return None, "feature_names_mismatch"
    hns = [int(h) for h in fj["horse_numbers"]]
    if len(hns) < MIN_RUNNERS:
        return None, "lt5_runners"
    odds = {int(k): v for k, v in (odds or {}).items()}
    keep = [i for i, h in enumerate(hns) if isinstance(odds.get(h), (int, float)) and odds[h] > 0]
    if len(keep) < MIN_RUNNERS:
        return None, "lt5_with_odds"
    hn = np.array([hns[i] for i in keep])
    o = np.array([float(odds[h]) for h in hn])
    q = (1.0 / o) / (1.0 / o).sum()
    pop = pop_ranks(q, hn)
    p0 = nmb.race_win_probs(art["_m0"], q)
    tc = str(race.get("track_code") or race_id[4:6])
    dist = race.get("distance_m")
    codes = list(art["track_codes"])
    n = len(q)
    turf = art["surface_major"].get(f"{tc}|{dist}")
    mk = np.column_stack([np.log(p0) - np.log1p(-p0), np.log(q), pop.astype(float), np.full(n, float(n)),
                          np.full(n, float(dist) if dist else np.nan), np.full(n, float(turf) if turf is not None else np.nan),
                          np.full(n, COND_ORD.get(race.get("track_condition"), np.nan)),
                          np.full(n, float(codes.index(tc)) if tc in codes else np.nan)])
    X1 = np.asarray(fj["X"], dtype=float)[keep]
    if not np.isfinite(X1).all():
        return None, "features_not_finite"
    return {"hn": hn, "odds": o, "q": q, "pop": pop, "p0": p0, "X": np.hstack([X1, mk, X1 - X1.mean(axis=0)])}, None


def race_value(art: dict, inp: dict) -> dict:
    """木の勝率・v・札の馬(v の大きい順)。"""
    s = art["T"] * (np.log(np.clip(inp["p0"], EPS, None)) + tree_scores(art, inp["X"]))
    e = np.exp(s - s.max())
    pb = e / e.sum()
    v = pb / inp["p0"]
    show = [int(inp["hn"][i]) for i in np.argsort(-v, kind="stable") if v[i] >= art["tag_v"] and inp["pop"][i] <= art["tag_pop_max"]]
    return {"v": {int(h): float(x) for h, x in zip(inp["hn"], v)}, "pop": {int(h): int(p) for h, p in zip(inp["hn"], inp["pop"])},
            "odds": {int(h): float(x) for h, x in zip(inp["hn"], inp["odds"])},
            "p_market": {int(h): float(x) for h, x in zip(inp["hn"], inp["p0"])},
            "p_tree": {int(h): float(x) for h, x in zip(inp["hn"], pb)}, "show": show}


def compute(r: dict, art: dict | None = None) -> dict | None:
    """サイトの 1 レース。出す対象でなければ None、対象で作れなければ {"unknown": 理由}、作れたら race_value の形。"""
    if r.get("status") not in ("ok", "ok_stale") or r.get("post_hoc"):
        return None
    rid = str(r.get("race_id") or "")
    if rid[4:6] == BANEI or not r.get("features_json"):
        return None
    art = art if art is not None else load()
    if art is None:
        return None
    odds = (r.get("signals") or {}).get("odds") or {}
    if not odds:
        return {"unknown": "no_odds"}
    inp, why = race_input(art, r["features_json"], odds, r.get("race") or {}, rid)
    if inp is None:
        return None if why == "lt5_runners" else {"unknown": why}
    return race_value(art, inp)


# ---- 表示 -----------------------------------------------------------------------------------
def tag_html(info: dict | None, num, esc) -> str:
    if not info or "show" not in info or num is None or int(num) not in info["show"]:
        return ""
    return f"<span class='tag blue' title='{esc(NOTE)}'>{LABEL}</span>"


def glance_value(info: dict | None) -> dict | None:
    """サマリの行の材料(site_soon の item の "value")。None なら行を出さない。"""
    if info is None:
        return None
    if "unknown" in info:
        return {"unknown": True, "note": NOTE}
    return {"show": [(n, info["pop"].get(n)) for n in info["show"]], "note": NOTE}


# ---- 記録 -----------------------------------------------------------------------------------
_LAST: dict[Path, dict] = {}


def _last_hashes(path: Path) -> dict:
    if path not in _LAST:
        last = {}
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        x = json.loads(line)
                    except ValueError:
                        continue
                    last[x.get("race_id")] = x.get("hash")
        _LAST[path] = last
    return _LAST[path]


def record(r: dict, info: dict | None, art: dict | None = None, now: datetime | None = None, log_dir: Path = LOG_DIR) -> bool:
    """発走前なら 1 行を追記(同じレースで内容が前の行と同じなら書かない)。書いたら True。結果は書かない。"""
    if not info or "show" not in info or r.get("post_hoc"):
        return False
    art = art if art is not None else load()
    if art is None or not r.get("post_time"):
        return False
    now = now or datetime.now().astimezone()
    try:
        post = datetime.fromisoformat(r["post_time"])
    except ValueError:
        return False
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    if now >= post:
        return False
    show = set(info["show"])
    body = {"race_id": r["race_id"], "date": r["race_date"], "post_time": r["post_time"], "predicted_at": r.get("predicted_at"),
            "odds_at": (r.get("signals") or {}).get("pop_at"), "model_sha256": art["_sha256"], "tag_v": art["tag_v"],
            "tag_pop_max": art["tag_pop_max"],
            "horses": {str(n): {"v": round(info["v"][n], 5), "pop": info["pop"][n], "odds": info["odds"][n],
                                "p_market": round(info["p_market"][n], 6), "p_tree": round(info["p_tree"][n], 6), "show": n in show}
                       for n in sorted(info["v"])}}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = Path(log_dir) / f"{r['race_date'][:7]}.jsonl"
    last = _last_hashes(path)
    if last.get(r["race_id"]) == h:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[r["race_id"]] = h
    return True
