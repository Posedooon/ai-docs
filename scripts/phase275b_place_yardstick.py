"""phase275b 物差しを「10 分前の単勝 + 複勝」にした追いの確かめ(設計 reports/phase275_three_views_design.md 9 章)。

  uv run python scripts/phase275b_place_yardstick.py check   結果を使わない確かめ(複勝の列のそろい・張り付き・取り分の合計・
                                                             入力のハッシュが run.json と同じか・所要の見込み)。何も書かない
  uv run python scripts/phase275b_place_yardstick.py verify  台帳の開始の行の前に 1 回: 本物の結果で元の 4 本と 3 段目の表だけを計算し直し、
                                                             run.json と「一致・不一致」だけを出す(市場2 は計算しない。何も書かない)
  uv run python scripts/phase275b_place_yardstick.py run     1 回だけ → reports/phase275_logs/run2.json

- 元の道具 scripts/phase275_three_views.py は import して呼ぶだけ(1 文字も変えない)。counts.json・run.json も変えない。
- 変えるのは物差しの 1 段目だけ(9.2): 市場2 = 元の市場の列 + 複勝の列。複勝の高いほうのオッズは、単勝と同じ
  jvodds.db.as_of の戻り値(元の load_market の中の呼び出しを記録した物)から取る。A・B・C0・年の外し方・2 段目・区間・評価の行は元のまま。
  市場2 の当てはめは式・C・tol が元のまま、反復の上限だけ 200,000 回。収束しない当てはめが 1 つでもあれば止まる(9.2)。
- run は先に元の物差しで 4 本と 3 段目の表を計算し、run.json と合わなければ、市場2 を当てはめずに止まる(9.5 の 2)。
- 2025-01-01 以降は開かない(元の load_all の守り)。どの DB にも書かない。書くのは run2.json だけ。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import warnings
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase275_three_views as p  # noqa: E402  (呼ぶだけ)
import yosou3_features as yf  # noqa: E402
import yosou3_model as ym  # noqa: E402
from jvodds import db as jdb  # noqa: E402
from keiba_ai import market_d as md  # noqa: E402

THIS = Path(__file__).resolve()
RUN1 = p.OUT
OUT2 = p.LOGS / "run2.json"
LEDGER = p.LEDGER
LEDGER_MARK2 = "phase275b 物差し2 の走らせ始めの印"   # 台帳の開始の行にだけ書く(設計書・結果の行・説明文に書かない)
assert LEDGER_MARK2 not in p.LEDGER_MARK and p.LEDGER_MARK not in LEDGER_MARK2
LEDGER_CH6 = "\n## 6. "
K_SPLIT = 8          # 10 分前に生きている頭数が 8 以上 = 3 着まで払う、7 以下 = 2 着まで
STUCK_MAX = 1.1      # 複勝の高いほうがこれ以下 = 下限に張り付き(取り分が決まらない)
TOL = 5e-7           # 元の 4 本の照合(小数 6 桁まで)
MAX_ITER2 = 200_000  # 市場2 の当てはめの反復の上限(9.2。式・C 1e4・tol 1e-10 は元の ym.fit_market のまま)
ORIG4 = ("M+A_vs_M", "M+B_vs_M", "M+C0_vs_M", "main")
FULL = p.FULL
MODELS5 = ("M", "M+A", "M+B", "M+C0", FULL)
log = p.log


# ---- 複勝の列(9.2。テスト 1・2) ---------------------------------------------------------------------------
def k_of(n_alive) -> np.ndarray:
    """払う着数: 10 分前に生きている頭数が 8 以上なら 3、7 以下なら 2。"""
    return np.where(np.asarray(n_alive, dtype=float) >= K_SPLIT, 3, 2)


def share_x(place_high, k) -> np.ndarray:
    """複勝の高いほうのオッズ → 票の取り分 x = 1 ÷(1.25 × k × place_high −(k − 1))。レースの中でそろえ直さない。"""
    ph, k = np.asarray(place_high, dtype=float), np.asarray(k, dtype=float)
    return 1.0 / (1.25 * k * ph - (k - 1.0))


def load_with_place(payouts: bool) -> tuple[dict, dict]:
    """元の load_all を呼び、その中の load_market の間だけ jvodds.db.as_of の戻り値を記録する(単勝と同じ発表の行)。
    → (D, rec)。rec[rid] = {t: 呼んだ時刻, want: 発走 10 分前, post, at: 発表時刻, h: {馬番: (単勝, 単勝の印, 複勝の高いほう, 複勝の印)}}。"""
    rec: dict = {}
    orig_lm, orig_as_of = p.load_market, jdb.as_of

    def as_of_rec(conn, rid, t):
        res = orig_as_of(conn, rid, t)
        if rid in rec:
            raise SystemExit(f"10 分前の読み込みで同じレースを 2 回読んだ: {rid}")
        rec[rid] = {"t": t, "at": None if res is None else res[0],
                    "h": {} if res is None else {int(n): (h["win"], h["win_flag"], h["place_high"], h["place_flag"])
                                                 for n, h in res[1].items()}}
        return res

    def lm_rec(jv):
        jdb.as_of = as_of_rec
        try:
            out = orig_lm(jv)
        finally:
            jdb.as_of = orig_as_of
        for rid, r in rec.items():
            post = yf.iso_post(jv.races[rid]["date"], jv.races[rid]["post"])
            r.update({"post": post, "date": jv.races[rid]["date"],
                      "want": (post - timedelta(minutes=p.T_MKT)).isoformat(timespec="seconds")})
        return out

    p.load_market = lm_rec
    try:
        D = p.load_all(payouts=payouts)
    finally:
        p.load_market = orig_lm
    return D, rec


def place_cols(P: dict, rec: dict) -> dict:
    """市場の 1 段目の行ごとの log x・着数 2 の印・張り付きの印。
    守り: 呼んだ時刻が発走 10 分前、その行の単勝が市場の列の単勝と全馬で同じ(= 同じ発表の行)、複勝の高いほうが全馬にある。"""
    starts = np.r_[0, np.cumsum(P["n"])[:-1]]
    ph = np.full(len(P["y"]), np.nan)
    for g, rid in enumerate(P["rids"]):
        r = rec.get(rid)
        if r is None or r.get("at") is None or r["t"] != r.get("want"):
            raise SystemExit(f"複勝の列を単勝と同じ発表の行から取れない: {rid}")
        for i in range(starts[g], starts[g] + P["n"][g]):
            n = int(P["num"][i])
            w, _wf, hi, _pf = r["h"].get(n, (None, None, None, None))
            if w is None or float(w) != float(P["odds"][i]):
                raise SystemExit(f"複勝の行の単勝が市場の列の単勝と違う(別の発表の行): {rid} {n}")
            if hi is None or not float(hi) > 0:
                raise SystemExit(f"複勝の高いほうのオッズが無い: {rid} {n}")
            ph[i] = float(hi)
    k = k_of(P["n_alive"])[P["gid"]]
    return {"logx": np.log(share_x(ph, k)), "k2": (k == 2).astype(float), "stuck": (ph <= STUCK_MAX).astype(float)}


# ---- 市場2 の 1 段目(9.2。当てはめ・ずらしは元の fit_mkt・score_mkt と同じ作り) ------------------------------------
def market2_design(st: dict, knots_q: np.ndarray, knots_x: np.ndarray) -> np.ndarray:
    """元の市場の列 + rcs(log x) + log x × 頭数 + log x × ダート + log x ×(着数 2 の印)+ 張り付きの印。"""
    n, dirt, lx = st["n_alive"][st["gid"]], st["dirt"][st["gid"]], st["logx"]
    return np.hstack([ym.market_design(st, knots_q), md.rcs_basis(lx, knots_x), (lx * n)[:, None], (lx * dirt)[:, None],
                      (lx * st["k2"])[:, None], st["stuck"][:, None]])


def _with_place(st: dict, PL: dict, mask: np.ndarray | None = None) -> dict:
    return {**st, **{k: (PL[k] if mask is None else PL[k][mask]) for k in ("logx", "k2", "stuck")}}


def fit_market2(Xm: np.ndarray, y: np.ndarray) -> dict:
    """ym.fit_market と同じ形(C = 1e4・tol 1e-10)で、反復の上限だけ MAX_ITER2。反復が上限に達したか収束の警告が出たら止まる。"""
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.linear_model import LogisticRegression

    with warnings.catch_warnings(record=True) as wl:
        warnings.simplefilter("always", ConvergenceWarning)
        lr = LogisticRegression(C=1e4, max_iter=MAX_ITER2, tol=1e-10)
        lr.fit(Xm, y.astype(int))
    n = int(lr.n_iter_[0])
    if n >= MAX_ITER2 or any(issubclass(w.category, ConvergenceWarning) for w in wl):
        raise SystemExit(f"市場2 の当てはめが収束しない(反復 {n} / 上限 {MAX_ITER2})。新しい数字は出さない")
    return {"coef": [float(v) for v in lr.coef_.ravel()], "intercept": float(lr.intercept_[0]), "n_iter": n}


def fit_mkt2(P: dict, PL: dict, mask: np.ndarray, y: np.ndarray):
    sub = _with_place(p.sub_stack(P, mask, y), PL, mask)
    kq, kx = md.knots_of([sub["logq"]]), md.knots_of([sub["logx"]])
    return kq, kx, fit_market2(market2_design(sub, kq, kx), sub["y"])


def score_mkt2(P: dict, PL: dict, fit) -> np.ndarray:
    """市場2 の見込みのロジット(レースの中で合計 3 にずらした後)。"""
    kq, kx, m = fit
    return ym.race_shift(ym.market_logit(market2_design(_with_place(P, PL), kq, kx), m), P["gid"], P["totals"])


def stage1_mkt2(P: dict, PL: dict, E: dict, y_pool: np.ndarray) -> dict:
    t = time.time()
    iters = []

    def fit(m):
        f = fit_mkt2(P, PL, m, y_pool)
        iters.append({"years": sorted(set(P["year"][m].tolist())), "n_iter": f[2]["n_iter"]})
        return f

    s = p.stage1_scores(fit, lambda f: score_mkt2(P, PL, f), P["year"], E["pidx"], E["fold"], p.FIT_YEARS)
    s["sec"] = round(time.time() - t, 1)
    s["n_iter"] = iters
    return s


# ---- run の守り(テスト 4) --------------------------------------------------------------------------------
def guard_run2() -> dict:
    if OUT2.exists():
        raise SystemExit(f"run2.json がある({OUT2})。run は 1 回だけ")
    if not RUN1.exists():
        raise SystemExit("run.json が無い(1 回目の run の後に走らせる)")
    text = LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else ""
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(LEDGER_MARK2), (text[at6:].count(LEDGER_MARK2) if at6 >= 0 else 0)
    if not (n_all == 1 and n6 == 1):
        raise SystemExit(f"台帳 6 章に開始の印がちょうど 1 つでない(6 章 {n6}・全体 {n_all})")
    run1 = json.loads(RUN1.read_text(encoding="utf-8"))
    if run1.get("deps_sha256") != p.deps_sha():
        raise SystemExit("元の道具か DEPS のファイルが run.json の時と違う")
    if run1.get("counts_sha256") != p.sha_file(p.COUNTS):
        raise SystemExit("counts.json が run.json の時と違う")
    rel = THIS.relative_to(ROOT).as_posix()
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "--", rel], cwd=ROOT, capture_output=True, text=True).returncode == 0
    dirty = subprocess.run(["git", "status", "--porcelain", "--", rel, *p.DEPS], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if not tracked or dirty:
        raise SystemExit(f"新しい道具か DEPS にコミットしていない変更がある:\n{dirty or rel + ' が git に無い'}")
    return run1


# ---- 元の数字の照合(テスト 3) -------------------------------------------------------------------------------
def original_four(S: dict, E: dict, y: np.ndarray) -> dict:
    """元の物差しの 4 本(元の cmd_run と同じ組み方)。"""
    day = p.DayCI(E["race_dates"], E["gid"])
    st = p.stage2(S, E, y, MODELS5, best=True)
    ll = st["ll"]
    comps = {"M+A_vs_M": p.compare(day, ll["M+A"] - ll["M"], "市場 + A 対 市場"),
             "M+B_vs_M": p.compare(day, ll["M+B"] - ll["M"], "市場 + B 対 市場"),
             "M+C0_vs_M": p.compare(day, ll["M+C0"] - ll["M"], "市場 + C0 対 市場"),
             "main": p.compare(day, ll[FULL] - ll["best1"], "主 = 市場 + A + B + C0 対 市場 + 一番良い 1 つ")}
    return {"compare": comps, "best": st["best"], "ll": ll, "day": day}


def diff_original(o: dict, run1: dict) -> list[str]:
    """元の 4 本(点・区間の両端)と年ごとの「一番良い 1 つ」のうち、run.json と小数 6 桁まで合わない項目(とずれの大きさ)。"""
    bad = []
    for k in ORIG4:
        a, b = o["compare"][k], run1["compare"][k]
        d = max(abs(float(u) - float(v)) for u, v in zip([a["diff_per_horse"], *a["ci95"]], [b["diff_per_horse"], *b["ci95"]]))
        if d >= TOL:
            bad.append(f"{k}(最大のずれ {d:.2e})")
    if o["best"] != run1["compare"]["main"].get("best_by_fold"):
        bad.append(f"best_by_fold({o['best']} / run.json {run1['compare']['main'].get('best_by_fold')})")
    return bad


def verify_original(o: dict, run1: dict) -> None:
    bad = diff_original(o, run1)
    if bad:
        raise SystemExit(f"元の物差しの数字が run.json と合わない({bad})。新しい数字は出さない")


def original_table(S: dict, E: dict, y: np.ndarray, win: np.ndarray, place: np.ndarray) -> dict:
    return p.agree_table(S, E, y, win, place, p.full_probs(S, E, y))


def diff_table(t: dict, run1: dict) -> list[str]:
    """元の物差しの 3 段目の表(12 マス・指数の 4 行)のうち、run.json と同じでない行(とずれの大きさ)。"""
    a, b = json.loads(json.dumps(t, default=p._json_default)), run1["agree_table"]
    bad = []
    for part in ("cells", "simple_index", "learned_full"):
        for row in sorted(set(a.get(part, {})) | set(b.get(part, {}))):
            u, v = a.get(part, {}).get(row), b.get(part, {}).get(row)
            if u != v:
                d = max((abs(float(u[f]) - float(v[f])) for f in (u or {}) if v and f in v), default=float("nan"))
                bad.append(f"{part}/{row}(最大のずれ {d:.2e})")
    return bad


def verify_table(t: dict, run1: dict) -> None:
    """元の物差しの 3 段目の表が run.json と同じでなければ止まる(頭数・回収率の照合)。"""
    bad = diff_table(t, run1)
    if bad:
        raise SystemExit(f"元の物差しの 3 段目の表が run.json と合わない({bad})。新しい数字は出さない")


def reading_main2(c: dict) -> str:
    """9.4 の甲2・乙2・丙2(読むのは主2 だけ)。"""
    pt, (_lo, hi) = c["diff_per_horse"], c["ci95"]
    if hi < 0:
        return "甲2(複勝のオッズを物差しに入れても上積みが残る向き。前向きの記録の設計の相談は、物差しを単勝 + 複勝にした形で)"
    if pt < 0:
        return "乙2(今回のデータからは、複勝の市場を越える上積みを確認できない)"
    return "丙2(上積みは複勝の市場が知っている事で説明できる向き)"


def stuck_counts(PL: dict, P: dict, E: dict) -> dict:
    s = PL["stuck"] > 0
    se = s[E["pidx"]]
    return {"pool_horses": int(s.sum()), "pool_races": int(len(np.unique(P["gid"][s]))),
            "eval_horses": int(se.sum()), "eval_races": int(len(np.unique(E["gid"][se])))}


def place_rows(D: dict) -> np.ndarray:
    E = D["E"]
    return np.array([float(D["place_pay"].get(E["rids"][g], {}).get(int(n), 0)) for g, n in zip(E["gid"], E["num"])])


def compute(D: dict, PL: dict, run1: dict) -> dict:
    P, BP, E, bpar = D["P"], D["BP"], D["E"], D["bpar"]
    y, win = P["y"][E["pidx"]], P["win"][E["pidx"]]
    place = place_rows(D)
    S = p.stage1_all(P, BP, E, P["y"], bpar, ("mkt", "A", "B", "C0"))
    o = original_four(S, E, y)
    verify_original(o, run1)                                   # 合わなければここで止まる(市場2 の当てはめの前)
    t1 = original_table(S, E, y, win, place)
    verify_table(t1, run1)
    log("元の物差しの 4 本・3 段目の表: run.json と一致")
    S2 = dict(S)
    S2["mkt"] = stage1_mkt2(P, PL, E, P["y"])
    st2 = p.stage2(S2, E, y, MODELS5, best=True)
    ll1, ll2, day = o["ll"], st2["ll"], o["day"]
    pairs = (("M2_vs_M", ll2["M"], ll1["M"], "市場2 対 市場(2 段目の「市場だけ」の型どうし)"),
             ("M2+A_vs_M2", ll2["M+A"], ll2["M"], "市場2 + A 対 市場2"),
             ("M2+B_vs_M2", ll2["M+B"], ll2["M"], "市場2 + B 対 市場2"),
             ("M2+C0_vs_M2", ll2["M+C0"], ll2["M"], "市場2 + C0 対 市場2"),
             ("main2", ll2[FULL], ll2["best1"], "主2 = 市場2 + A + B + C0 対 市場2 + 一番良い 1 つ"))
    comps = {k: p.compare(day, a - b, label) for k, a, b, label in pairs}
    comps["main2"]["reading"] = reading_main2(comps["main2"])
    comps["main2"]["best_by_fold"] = st2["best"]
    comps["main2"]["note"] = ("読むのは主2 だけ。甲2 は弱い証拠(この形で複勝を入れても残る、まで)。乙2 でも「残っていない」とは書かない。"
                              "どの結果でも「確認」とは呼ばない(設計 9.4)")
    by_fold = {Y: {k: round(float((a - b)[E["fold"] == Y].mean()), 7) for k, a, b, _ in pairs} for Y in p.FOLDS}
    t2 = original_table(S2, E, y, win, place)
    same = {"cells_horses_and_roi": all(t2["cells"][c].get(f) == t1["cells"][c].get(f) for c in t1["cells"]
                                        for f in ("horses", "place_roi", "win_roi_10min")),
            "simple_index_horses_and_roi": all(t2["simple_index"][r].get(f) == t1["simple_index"][r].get(f) for r in t1["simple_index"]
                                               for f in ("horses", "place_roi", "win_roi_10min")),
            "learned_full_horses": all(t2["learned_full"][r]["horses"] == t1["learned_full"][r]["horses"] for r in t1["learned_full"])}
    t2["note"] = ("actual_over_market は市場2 の見込みに対する来方。マスの頭数と回収率は元(run.json)と同じ作り(same_as_run1)。"
                  "学ばせた重みの 2 行は市場2 で選び直すので頭数だけが同じ。回収率は読みに使わない")
    return {"compare": comps, "by_fold": by_fold, "agree_table": t2, "same_as_run1": same, "stuck": stuck_counts(PL, P, E),
            "stage1_mkt2": {"fits": S2["mkt"]["fits"], "sec": S2["mkt"]["sec"], "n_iter": S2["mkt"]["n_iter"], "max_iter": MAX_ITER2},
            "n_looked": "比べ 5 本 + 年ごとの内訳 15 + 12 マス + 指数の 4 行 = 36(勝ちの比べ・C1 は出さない)"}


def cmd_run() -> None:
    t0 = time.time()
    run1 = guard_run2()
    D, rec = load_with_place(payouts=True)
    got = p.input_hashes(D)
    if got != run1["input_sha256"]:
        raise SystemExit(f"入力が run.json の時と違う: {[k for k in got if got[k] != run1['input_sha256'].get(k)]}")
    PL = place_cols(D["P"], rec)
    del rec
    res = compute(D, PL, run1)
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "tool_sha256": p.sha_file(THIS),
           "deps_sha256": p.deps_sha(), "run1_sha256": p.sha_file(RUN1), "counts_sha256": p.sha_file(p.COUNTS), "input_sha256": got,
           **res, "runtime_sec": round(time.time() - t0, 1)}
    OUT2.parent.mkdir(parents=True, exist_ok=True)
    OUT2.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=p._json_default), encoding="utf-8")
    log(f"主2: {res['compare']['main2']['reading']}(run2.json sha256 {p.sha_file(OUT2)[:12]})")


# ---- verify(台帳の開始の行の前に 1 回。1 回目の数字の計算し直しで、新しい読みではない) ------------------------------
def guard_verify() -> dict:
    if not RUN1.exists():
        raise SystemExit("run.json が無い")
    run1 = json.loads(RUN1.read_text(encoding="utf-8"))
    if run1.get("deps_sha256") != p.deps_sha():
        raise SystemExit("元の道具か DEPS のファイルが run.json の時と違う")
    if run1.get("counts_sha256") != p.sha_file(p.COUNTS):
        raise SystemExit("counts.json が run.json の時と違う")
    return run1


def cmd_verify() -> None:
    """元の 4 本と 3 段目の表だけを本物の結果で計算し直し、run.json と「一致・不一致」だけを出す。市場2 は計算しない。
    数字は出さない(不一致のときだけ、どの項目がどれだけずれたか。どれも 1 回目に見た数字)。何も書かない。"""
    t0 = time.time()
    run1 = guard_verify()
    D = p.load_all(payouts=True)
    got = p.input_hashes(D)
    if got != run1["input_sha256"]:
        raise SystemExit(f"入力が run.json の時と違う: {[k for k in got if got[k] != run1['input_sha256'].get(k)]}")
    P, BP, E, bpar = D["P"], D["BP"], D["E"], D["bpar"]
    y, win = P["y"][E["pidx"]], P["win"][E["pidx"]]
    S = p.stage1_all(P, BP, E, P["y"], bpar, ("mkt", "A", "B", "C0"))
    b4 = diff_original(original_four(S, E, y), run1)
    bt = diff_table(original_table(S, E, y, win, place_rows(D)), run1)
    out = {"元の4本(点・区間の両端・年ごとの一番良い1つ)": "一致" if not b4 else "不一致",
           "3段目の表(12マス・指数の4行)": "一致" if not bt else "不一致",
           "1段目の所要秒": {c: S[c]["sec"] for c in S}, "所要秒": round(time.time() - t0, 1)}
    if b4 or bt:
        out["ずれ"] = b4 + bt
    print(json.dumps(out, ensure_ascii=False, indent=1), flush=True)
    if b4 or bt:
        raise SystemExit("不一致。開始の行に進まない(許す幅は変えない)")


# ---- check(結果を使わない) -----------------------------------------------------------------------------------
def _q(v) -> list:
    return [round(float(x), 4) for x in np.quantile(np.asarray(v, dtype=float), (0, 0.05, 0.5, 0.95, 1))]


def cmd_check() -> None:
    t0 = time.time()
    D, rec = load_with_place(payouts=False)
    run1 = json.loads(RUN1.read_text(encoding="utf-8"))
    got = p.input_hashes(D)
    P, E = D["P"], D["E"]
    # as_of が通ったレースの生きている馬(2021〜2024)
    base: Counter = Counter()
    flags: Counter = Counter()
    for rid, r in rec.items():
        if r["at"] is None:
            continue
        alive, _at, w = yf.alive_from_asof((r["at"], {n: {"win": h[0], "win_flag": h[1]} for n, h in r["h"].items()}), r["post"], p.T_MKT)
        if alive is None:
            base[f"race_{w}"] += 1
            continue
        ev = p.EVAL[0] <= r["date"] <= p.EVAL[1]
        his = [r["h"][n][2] for n in alive]
        flags.update(r["h"][n][3] for n in alive)
        have = [h for h in his if h is not None and h > 0]
        stuck = sum(1 for h in have if h <= STUCK_MAX)
        for pre, on in (("all", True), ("eval", ev)):
            if not on:
                continue
            base[f"{pre}_races"] += 1
            base[f"{pre}_horses"] += len(alive)
            base[f"{pre}_horses_with_place"] += len(have)
            base[f"{pre}_stuck_horses"] += stuck
            base[f"{pre}_stuck_races"] += int(stuck > 0)
            base[f"{pre}_races_7_or_less"] += int(len(alive) < K_SPLIT)
    PL = place_cols(P, rec)
    starts = np.r_[0, np.cumsum(P["n"])[:-1]]
    xsum = np.add.reduceat(np.exp(PL["logx"]), starts)
    # 所要と収束: 乱数の結果(10 分前の q から 3 頭を引く)で市場2 を 1 回当てはめる(本物の結果は使わない)
    y_syn = p.top3_of(P["logq"] + np.random.default_rng(0).gumbel(size=len(P["logq"])), P["gid"])
    mask = np.isin(P["year"], ("2022", "2023", "2024"))
    t = time.time()
    try:
        fit = fit_mkt2(P, PL, mask, y_syn)
        score_mkt2(P, PL, fit)
        conv = {"converged": True, "n_iter": fit[2]["n_iter"], "max_iter": MAX_ITER2}
    except SystemExit as e:
        fit, conv = None, {"converged": False, "message": str(e)}
    sec3 = time.time() - t
    out = {"input_sha256_same_as_run1": {k: got[k] == run1["input_sha256"].get(k) for k in got},
           "asof_base_2021_2024": dict(base), "place_flags_alive": dict(flags),
           "pool_rows": {"races": len(P["rids"]), "horses": int(len(P["y"])), "stuck": stuck_counts(PL, P, E),
                         "races_k2": int((k_of(P["n_alive"]) == 2).sum()), "x_sum_in_race_quantiles": _q(xsum)},
           "eval_rows": {"races": len(E["rids"]), "horses": int(len(E["pidx"]))},
           "market2_columns": None if fit is None else int(market2_design(_with_place(P, PL), fit[0], fit[1]).shape[1]),
           "fit_3years_synthetic": conv, "sec_one_fit_3years_synthetic": round(sec3, 1),
           "estimate_sec": {"run1_runtime": run1.get("runtime_sec"), "market2_6_fits": round(sec3 * (3 + 3 * 2 / 3), 0),
                            "note": "run2 ≈ 1 回目の run(勝ちの比べを除く)+ 市場2 の 6 回 + 2 段目と 3 段目の表をもう 1 回"},
           "load_sec": D["info"]["load_sec"], "check_sec": round(time.time() - t0, 1)}
    print(json.dumps(out, ensure_ascii=False, indent=1, default=p._json_default), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    for c in ("check", "verify", "run"):
        sp.add_parser(c)
    a = ap.parse_args()
    {"check": cmd_check, "verify": cmd_verify, "run": cmd_run}[a.cmd]()


if __name__ == "__main__":
    main()
