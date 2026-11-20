"""phase295 地方でも見方をいくつか組み合わせる(探索・記述だけ。設計 reports/phase295_nar_multi_view_design.md v1.1 + 9 章の 11/20 の表)。

使い方:
  python scripts/phase295_nar_multi_view.py selftest            作り物のデータで一通り(DB を開かない)
  python scripts/phase295_nar_multi_view.py counts [--time-only]  件数・重なり・標準偏差の比・見つかる割合(結果の損失は出さない)
  python scripts/phase295_nar_multi_view.py run                 1 回だけ(台帳 6 章に開始の行がちょうど 1 つ・counts の後)

- 読むのは keiba_nar.db の 2023-10-01〜2026-06-30 と、中央(keiba.db・keiba_hist.db)の 2022-10-01〜JRA_HI だけ。本物の DB は月ごとの短い
  問い合わせ(読み取り専用・問い合わせごとに閉じる)で reports/phase295_logs/tmp/ の写しに移し、終わったら写しを消す。固定の道具
  (nar_model.build_dataset・nar_market_base.load_races・phase191 の木)は写しのパスを渡して呼ぶだけで、どれも変えない。
- 中央の走は JRA_HI(2025-12-31)まで。それより後の中央の走(取り置き 2026-01〜09)は開かず「確認できない」(材料に入らない)。
- 部品 A・B・C は勝ちで当てる。外の塊 5 つ・1 段目は部品ごとに 外 5 + 内 20 = 25 回(同じ行の当てはめは共有するので実際は 15 回)。
  1 段目の学びからは、外した塊とその前後 GAP_DAYS 日を除く。木の本数を止める切れ端は、その学びの開催日の末尾 VAL_FRAC。
- 出力: reports/phase295_logs/counts.json・run.json だけ。台帳・設定・画面は書かない。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_market_base as nmb  # noqa: E402  呼ぶだけ
import phase191_nar_tree_residual as p191  # noqa: E402  呼ぶだけ
import phase275_three_views as p275  # noqa: E402  呼ぶだけ
import yosou3_model as ym  # noqa: E402  呼ぶだけ
from db_window import WindowError  # noqa: E402
from db_window_nar import NAR_DB, NAR_LIMIT  # noqa: E402
from hist_recheck import TABLES  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase295_logs"
TMP = LOGS / "tmp"                      # 写しの置き場所(*.db は .gitignore。load_all の終わりに消す)
COUNTS, OUT = LOGS / "counts.json", LOGS / "run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase295 run の開始の行"
DEPS = ("scripts/phase295_nar_multi_view.py", "scripts/phase191_nar_tree_residual.py", "scripts/phase275_three_views.py",
        "scripts/nar_market_base.py", "scripts/yosou3_model.py", "scripts/db_window_nar.py", "src/keiba_ai/nar_model.py")

# ---- 期間 ------------------------------------------------------------------------------------------
HIST_FROM = "2023-10-01"                           # 地方の過去走の始め
LEARN_ONLY = ("2024-01-01", "2024-03-31")          # 1 段目の学びにだけ使う行
EVAL = ("2024-04-01", "2026-06-30")                # 評価の行・2 段目の行
LOAD_HI = NAR_LIMIT                                # 地方はこれより後を開かない
JRA_FROM, JRA_HI = "2022-10-01", "2025-12-31"      # 中央の走(材料は過去 365 日だけ)。JRA_HI より後 = 取り置きなので開かない
BLOCKS = (("b1", "2024-04-01", "2024-09-30"), ("b2", "2024-10-01", "2025-03-31"), ("b3", "2025-04-01", "2025-09-30"),
          ("b4", "2025-10-01", "2026-03-31"), ("b5", "2026-04-01", "2026-06-30"))
NAMES = tuple(b[0] for b in BLOCKS)
GAP_DAYS = 7                                       # 外した塊の前後で 1 段目の学びから除く日数
VAL_FRAC = 0.20                                    # 木の本数を止める切れ端 = 学びの開催日の末尾の割合
READ_STOP = ("17:30", "23:00")                     # この間は本物の DB を読み始めない(夜の一括・夜の点検)

# ---- 部品(登録の値のまま。選び直さない) ----------------------------------------------------------
M0_POS, M0_L2 = (0.275, 0.5, 0.725, 0.95), None    # M0* = k4_tail。L2 は config/nar_market_base.json の値を読むだけ(m0_spec)
A_L2 = 0.001                                       # nar_v1 の L2。勝ちだけ(nmb.fit_win)
B_PARAMS = {"max_leaf_nodes": 31, "min_samples_leaf": 400}   # phase191 の B7(base+centered)
N_V1 = len(p191.V1)
LOGIT_COL, TRACK_COL = p191.ALL.index("logit_m0"), p191.TRACK_COL
CAT = np.array([c == "track" for c in p191.ALL])
C_NAMES = ("own_going", "own_band", "own_track", "own_turn", "own_gate", "own_season", "log_runs")
PARTS = p275.PARTS                                 # ("A", "B", "C")。同点の順
MODELS = {"M": (), "M+A": ("A",), "M+B": ("B",), "M+C": ("C",), "M+A+B": ("A", "B"), "M+B+C": ("B", "C"), "M+A+B+C": ("A", "B", "C")}
EPS = 1e-12

# ---- run へ進む線・読み(counts の前に固定) -----------------------------------------------------------
OVERLAP_STOP = 0.9                                 # 重なり(内側の点の順位相関の中央値)がこれ以上
PAIRS = ("A-B", "A-C", "B-C")
SD_RATIO = (0.8, 1.25)                             # 内側 ÷ 外側の B の標準偏差の比。この外(端は中)なら聞く
DETECT_ASK, DETECT_WEAK = 0.20, 0.50               # (ii) の見つかる割合
N_PLANT, N_NULL, NULL_Q = 50, 200, 0.05            # 植える回数・何も植えない世界の回数・甲はその分布の下側 5% 点より良い側


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


# ---- 守り(テスト 1) ---------------------------------------------------------------------------------
def check_hi(end: str, limit: str = LOAD_HI) -> None:
    """読む期間の終わりが上限を越えるなら、接続を開く前に止まる。"""
    if end > limit:
        raise WindowError(f"上限 {limit} より後を読もうとした: {end}")


def block_of(d: str) -> str:
    for name, s, e in BLOCKS:
        if s <= d <= e:
            return name
    return ""


def check_rows(rdate, rblk) -> None:
    """行は 学びだけ(LEARN_ONLY)か 評価(EVAL)のどちらか。評価の行だけが塊を持つ。"""
    for d, b in zip(rdate, rblk):
        if d > LOAD_HI or not ((LEARN_ONLY[0] <= d <= LEARN_ONLY[1] and b == "") or (EVAL[0] <= d <= EVAL[1] and b == block_of(d) != "")):
            raise WindowError(f"期間の外の行、または塊の付け違い: {d} [{b}]")


def month_ranges(start: str, end: str) -> list[tuple[str, str]]:
    out, d = [], dt.date.fromisoformat(start)
    last = dt.date.fromisoformat(end)
    while d <= last:
        nxt = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        out.append((d.isoformat(), min(last, nxt - dt.timedelta(days=1)).isoformat()))
        d = nxt
    return out


def _ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True, timeout=5)


# ---- 写し(月ごとの短い読み) ---------------------------------------------------------------------------
def copy_nar(src: Path, dst: Path, start: str, end: str, limit: str = LOAD_HI) -> dict:
    """地方の start〜end の races・entries・payouts を dst に写す(列は hist_recheck.TABLES と同じ)。月ごとに開いて閉じる。"""
    check_hi(end, limit)
    out = sqlite3.connect(dst)
    for t, cols in TABLES.items():
        out.execute(f"CREATE TABLE {t} ({cols})")
    n, slow = {t: 0 for t in TABLES}, 0.0
    for s, e in month_ranges(start, end):
        cond = "race_id >= ? AND race_id < ? AND date BETWEEN ? AND ?"
        arg = (s[:4], str(int(e[:4]) + 1), s, e)
        for t, cols in TABLES.items():
            where = cond if t == "races" else f"race_id IN (SELECT race_id FROM races WHERE {cond})"
            t0 = time.time()
            conn = _ro(src)
            try:
                rows = conn.execute(f"SELECT {cols} FROM {t} WHERE {where}", arg).fetchall()
            finally:
                conn.close()
            slow = max(slow, time.time() - t0)
            out.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(rows[0]))})", rows) if rows else None
            n[t] += len(rows)
    for t in TABLES:
        out.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    mx = out.execute("SELECT max(date) FROM races").fetchone()[0]
    out.commit()
    out.close()
    if n["races"] == 0 or mx > limit:
        raise WindowError(f"写しが空、または上限より後の行がある: {n} {mx}")
    return {"rows": n, "max_date": mx, "slowest_query_sec": round(slow, 2)}


def copy_jra(src: Path, dst: Path, horse_ids: set, start: str = JRA_FROM, end: str = JRA_HI, limit: str = JRA_HI) -> dict:
    """中央の start〜end のうち、horse_ids の馬が出たレースの全馬(頭数・上がりの順位はレースの行から数えるため)を dst に写す。"""
    check_hi(end, limit)
    out = sqlite3.connect(dst)
    out.execute("CREATE TABLE races (race_id, date, distance_m)")
    out.execute("CREATE TABLE entries (race_id, horse_id, finish_position, final_3f, popularity, win_odds, passing_order)")
    n, slow = 0, 0.0
    for s, e in month_ranges(start, end):
        t0 = time.time()
        conn = _ro(src)
        try:
            rows = conn.execute(
                "SELECT r.race_id, r.date, r.distance_m, e.horse_id, e.finish_position, e.final_3f, e.popularity, e.win_odds, e.passing_order "
                "FROM races r JOIN entries e ON e.race_id = r.race_id WHERE r.race_id >= ? AND r.race_id < ? AND r.date BETWEEN ? AND ? "
                "AND e.win_odds IS NOT NULL", (s[:4], str(int(e[:4]) + 1), s, e)).fetchall()
        finally:
            conn.close()
        slow = max(slow, time.time() - t0)
        if any(r[1] > limit for r in rows):
            raise WindowError("中央の行に上限より後がある")
        keep = {r[0] for r in rows if r[3] in horse_ids}
        seen = set()
        for r in rows:
            if r[0] not in keep:
                continue
            if r[0] not in seen:
                seen.add(r[0])
                out.execute("INSERT INTO races VALUES (?,?,?)", r[:3])
            out.execute("INSERT INTO entries VALUES (?,?,?,?,?,?,?)", (r[0],) + r[3:])
        n += len(keep)
    out.commit()
    out.close()
    return {"races": n, "slowest_query_sec": round(slow, 2)}


def c_runs_nar(db: Path) -> list:
    """写しから C の材料の走(帯広を除く)。頭数 = 単勝オッズのある馬、着順の点は着順のある馬の中で。"""
    conn = _ro(db)
    try:
        rows = conn.execute("SELECT r.race_id, r.date, r.surface, r.track_condition, r.distance_m, r.track_code, r.direction, e.horse_id, "
                            "e.horse_number, e.finish_position, e.win_odds FROM races r JOIN entries e ON e.race_id = r.race_id "
                            "WHERE substr(r.race_id, 5, 2) <> ? ORDER BY r.race_id, e.horse_number", (nm.BANEI,)).fetchall()
    finally:
        conn.close()
    by: dict = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)
    out = []
    for rid, rs in by.items():
        heads = sum(1 for r in rs if r[10])
        m = sum(1 for r in rs if r[10] and r[9])
        for _rid, d, surf, cond, dist, tc, direc, hid, num, fin, odds in rs:
            if not num:
                continue
            ok = bool(odds)
            out.append(p275.CRun(rid, d, int(num), hid, surf or "", p275.going3(cond), p275.dist_band(dist), str(tc or rid[4:6]),
                                 p275.turn_of(direc), p275.gate_of(int(num), heads), p275.season_of(int(d[5:7])), ok,
                                 p275.finish_score(int(fin), m) if ok and fin else None))
    return out


def build_c(runs: list) -> dict:
    """(rid, 馬番) → C の 7 列(phase275.own_columns)。その日より前の走だけ(同じ日の走は入れない)。血統は入れない。"""
    by_day: dict = {}
    for r in runs:
        by_day.setdefault(r.date, []).append(r)
    hist: dict = {}
    out = {}
    for d in sorted(by_day):
        for r in by_day[d]:
            if r.started and r.hid:
                out[(r.rid, r.num)] = p275.own_columns(hist.get(r.hid, []), r)
        for r in by_day[d]:
            if r.hid and r.s is not None:
                hist.setdefault(r.hid, []).append(r)
    return out


def m0_spec() -> dict:
    """M0* の登録の形(節の位置・L2)。config は読むだけ。位置が定数と違えば止まる。"""
    cfg = json.loads(p191.CFG_PATH.read_text(encoding="utf-8"))
    if tuple(cfg["knot_positions"]) != M0_POS or cfg.get("monotone_constraint"):
        raise SystemExit("config/nar_market_base.json の形が道具の定数と違う")
    return {"m0_pos": M0_POS, "m0_l2": float(cfg["model"]["l2"]), "b_params": B_PARAMS, "b_rounds": p191.B_ROUNDS,
            "b_patience": p191.B_PATIENCE}


# ---- 組み立て ----------------------------------------------------------------------------------------
def assemble(races: list[dict], rows, meta: dict, ccols: dict) -> tuple[list[dict], np.ndarray, np.ndarray, dict]:
    """nmb のレースに nar_v1 の行を馬番で合わせ、列 p191.ALL の X(logit_m0 は塊ごとに入れる)と C の 7 列を付ける。"""
    row_by = {r.race_id: r for r in rows}
    codes = sorted({str(meta[r["rid"]][0]) for r in races if r["rid"] in meta})
    pos = {c: float(i) for i, c in enumerate(codes)}
    keep, Xs, Cs = [], [], []
    drop = {"no_feature_row": 0, "horse_mismatch": 0, "winner_mismatch": 0, "no_c_row": 0}
    for r in races:
        rr = row_by.get(r["rid"])
        if rr is None:
            drop["no_feature_row"] += 1
            continue
        idx = {int(rr.horse_numbers[k]): i for i, k in enumerate(rr.keys)}
        hn = [int(h) for h in r["hn"]]
        if sorted(idx) != sorted(hn):
            drop["horse_mismatch"] += 1
            continue
        sel = [idx[h] for h in hn]
        if rr.finish[rr.keys[sel[r["w"]]]] != 1:
            drop["winner_mismatch"] += 1
            continue
        c = [ccols.get((r["rid"], h)) for h in hn]
        if any(v is None for v in c):
            drop["no_c_row"] += 1
            continue
        X1 = np.asarray(rr.X, dtype=float)[sel]
        tc, dist, surf, cond = meta[r["rid"]]
        n = r["n"]
        mk = np.column_stack([np.full(n, np.nan), np.log(r["q"]), r["pop"].astype(float), np.full(n, float(n)),
                              np.full(n, float(dist) if dist else np.nan), np.full(n, (1.0 if surf == "芝" else 0.0) if surf else np.nan),
                              np.full(n, p191.COND_ORD.get(cond, np.nan)), np.full(n, pos[str(tc)])])
        keep.append(r)
        Xs.append(np.hstack([X1, mk, X1 - X1.mean(axis=0)]))
        Cs.append(np.asarray(c, dtype=float))
    return keep, np.vstack(Xs), np.vstack(Cs), drop


def pack(races: list[dict], X: np.ndarray, C: np.ndarray) -> dict:
    """馬ごとの行の束。E = 評価の行(塊のある行)。"""
    f = nmb.flat(races)
    gid = f["race_of"]
    rdate = np.array([r["date"] for r in races])
    rblk = np.array([block_of(d) for d in rdate])
    check_rows(rdate, rblk)
    if not np.isfinite(X[:, :N_V1]).all() or not np.isfinite(C).all():
        raise ValueError("A・C の材料に欠けがある")
    ywin = np.zeros(len(gid))
    ywin[f["win"]] = 1.0
    sizes = np.array([r["n"] for r in races])
    ev = np.flatnonzero(rblk[gid] != "")
    er, e_gid = np.unique(gid[ev], return_inverse=True)
    pay = np.concatenate([[r["place"].get(int(h), 0.0) for h in r["hn"]] if r.get("place") else np.full(r["n"], np.nan) for r in races])
    return {"races": races, "f": f, "gid": gid, "N": len(gid), "X": X, "C": C, "rdate": rdate, "rblk": rblk, "blk": rblk[gid],
            "ywin": ywin, "y3": np.concatenate([(r["fin"] <= 3).astype(float) for r in races]), "totals": np.minimum(3, sizes).astype(float),
            "num": np.concatenate([r["hn"] for r in races]), "pop": np.concatenate([r["pop"] for r in races]), "pay": pay,
            "E": {"rows": ev, "gid": e_gid, "dates": [str(d) for d in rdate[er]]}}


def load_all(nar_db: Path = NAR_DB, jra_dbs=nm.JRA_DBS, tmp: Path = TMP) -> tuple[dict, dict]:
    """本物の DB → 写し → 固定の道具で読む → 写しを消す。"""
    check_hi(EVAL[1])
    check_hi(JRA_HI, JRA_HI)
    tmp.mkdir(parents=True, exist_ok=True)
    files = [tmp / "nar_window.db"] + [tmp / f"jra_window_{i}.db" for i in range(len(jra_dbs))]
    for p in files:
        p.unlink(missing_ok=True)
    t0 = time.time()
    try:
        info = {"nar_copy": copy_nar(nar_db, files[0], HIST_FROM, EVAL[1])}
        conn = _ro(files[0])
        hids = {r[0] for r in conn.execute("SELECT DISTINCT horse_id FROM entries WHERE horse_id IS NOT NULL")}
        conn.close()
        info["jra_copy"] = [copy_jra(db, files[1 + i], hids) if Path(db).exists() else None for i, db in enumerate(jra_dbs)]
        races, linfo = nmb.load_races(LEARN_ONLY[0], EVAL[1], nar_db=files[0])
        rows = nm.build_dataset(end=EVAL[1], nar_db=files[0], jra_dbs=tuple(p for p in files[1:] if p.exists()), rows_from=LEARN_ONLY[0])
        meta = p191.race_meta(files[0])
        ccols = build_c(c_runs_nar(files[0]))
    finally:
        import gc

        gc.collect()                       # 途中で止まったときに残った接続を離す(Windows は開いたままだと消せない)
        for p in files:
            try:
                p.unlink(missing_ok=True)
            except OSError as e:           # 元の例外を隠さない。残った写しは次の load_all の始めに消す
                log(f"写しを消せなかった({p.name}): {e}")
    keep, X, C, drop = assemble(races, rows, meta, ccols)
    D = pack(keep, X, C)
    info.update({"load": linfo, "feature_rows": len(rows), "dropped": drop, "load_sec": round(time.time() - t0, 1), "jra_hi": JRA_HI})
    return D, info


# ---- 塊の計画(テスト 2) ------------------------------------------------------------------------------
def make_plan(days, blocks=BLOCKS, gap: int = GAP_DAYS, val_frac: float = VAL_FRAC) -> dict:
    """当てはめごとの日付の集合。fits[外した塊の組] = {"fit": 木の当てはめの日, "val": 切れ端の日(学びの末尾)}。
    outer[Y] = Y の行に点を付ける当てはめ、inner[Y][Z] = Y の 2 段目の当てはめの行のうち塊 Z に点を付ける当てはめ。"""
    days = sorted(set(days))
    names = tuple(b[0] for b in blocks)

    def one(removed: tuple) -> dict:
        ex = set()
        for name, s, e in blocks:
            if name in removed:
                lo = (dt.date.fromisoformat(s) - dt.timedelta(days=gap)).isoformat()
                hi = (dt.date.fromisoformat(e) + dt.timedelta(days=gap)).isoformat()
                ex |= {d for d in days if lo <= d <= hi}
        tr = [d for d in days if d not in ex]
        nv = max(1, int(round(len(tr) * val_frac)))
        if len(tr) - nv < 1:
            raise ValueError("学びの開催日が足りない")
        return {"fit": tr[:-nv], "val": tr[-nv:]}

    outer = {Y: (Y,) for Y in names}
    inner = {Y: {Z: tuple(sorted((Y, Z))) for Z in names if Z != Y} for Y in names}
    keys = set(outer.values()) | {k for v in inner.values() for k in v.values()}
    return {"fits": {k: one(k) for k in sorted(keys)}, "outer": outer, "inner": inner,
            "count": len(outer) + sum(len(v) for v in inner.values())}


# ---- 1 段目 ------------------------------------------------------------------------------------------
def _sub(D: dict, rmask: np.ndarray, s0: np.ndarray) -> dict:
    rows = rmask[D["gid"]]
    return {**nmb.flat([D["races"][i] for i in np.flatnonzero(rmask)]), "X": D["X"][rows], "y": D["ywin"][rows], "s0": s0[rows], "cat": CAT}


def market_top3(D: dict, tr_r: np.ndarray, y3: np.ndarray, spec: dict) -> np.ndarray:
    """市場の 3着内のロジット(スプライン + log q × 頭数のロジスティック → レースの中で合計 3 にずらす)。当てはめは tr_r のレースだけ。"""
    knots = nmb.knots_from([D["races"][i] for i in np.flatnonzero(tr_r)], spec["m0_pos"])
    Xm = nmb.design_flat(D["f"], knots)
    rT = tr_r[D["gid"]]
    return ym.race_shift(ym.market_logit(Xm, ym.fit_market(Xm[rT], y3[rT])), D["gid"], D["totals"])


def fit_one(D: dict, fit_r: np.ndarray, val_r: np.ndarray, spec: dict) -> dict:
    """1 つの当てはめ(fit_r・val_r はレースの印)→ 全部の行の 2 段目の列(mkt・A・B・C、A・B・C はレースの中で中心化)。"""
    from sklearn.linear_model import LogisticRegression

    tr_r = fit_r | val_r
    T = [D["races"][i] for i in np.flatnonzero(tr_r)]
    fT, fA, gid, rT = nmb.flat(T), D["f"], D["gid"], tr_r[D["gid"]]
    knots = nmb.knots_from(T, spec["m0_pos"])
    Xm = nmb.design_flat(fA, knots)
    m0, _ = nmb.fit_win(Xm[rT], fT, spec["m0_l2"])
    p0 = np.clip(nmb.softmax_by_race(nmb.model_scores(m0, Xm), fA), EPS, 1 - EPS)
    lp0 = np.log(p0)
    mA, _ = nmb.fit_win(D["X"][rT][:, :N_V1], fT, A_L2)
    lpa = np.log(np.clip(nmb.softmax_by_race(nmb.model_scores(mA, D["X"][:, :N_V1]), fA), EPS, None))
    D["X"][:, LOGIT_COL] = lp0 - np.log1p(-p0)
    trees, binfo = p191.fit_b(_sub(D, fit_r, lp0), _sub(D, val_r, lp0), spec["b_params"], rounds=spec["b_rounds"], patience=spec["b_patience"])
    fb = p191.score_b(trees, {"s0": np.zeros(D["N"]), "X": D["X"]})
    mu, sd = D["C"][rT].mean(axis=0), D["C"][rT].std(axis=0)
    sd[sd == 0] = 1.0
    lr = LogisticRegression(C=1.0, max_iter=2000)
    lr.fit((D["C"][rT] - mu) / sd, D["ywin"][rT].astype(int))
    sc = ((D["C"] - mu) / sd) @ lr.coef_.ravel() + float(lr.intercept_[0])
    return {"mkt": market_top3(D, tr_r, D["y3"], spec), "A": p275.center(lpa - lp0, gid), "Araw": lpa, "B": p275.center(fb, gid),
            "C": p275.center(sc, gid), "b_rounds": int(binfo["best_rounds"])}


def _fill(D: dict, plan: dict, scored) -> dict:
    """scored(組) → 全部の行の点。outer = Y を外した当てはめの点、inner[Y] = Y と行の塊を外した当てはめの点。"""
    out = {"outer": np.full(D["N"], np.nan), "inner": {Y: np.full(D["N"], np.nan) for Y in NAMES}}
    for Y in NAMES:
        m = D["blk"] == Y
        out["outer"][m] = scored(plan["outer"][Y])[m]
        for Z, k in plan["inner"][Y].items():
            mz = D["blk"] == Z
            out["inner"][Y][mz] = scored(k)[mz]
    return out


def stage1_all(D: dict, plan: dict, spec: dict, fit_fn=fit_one) -> dict:
    cache: dict = {}
    for k, v in plan["fits"].items():
        t = time.time()
        cache[k] = fit_fn(D, np.isin(D["rdate"], v["fit"]), np.isin(D["rdate"], v["val"]), spec)
        log(f"1 段目 {'+'.join(k)}: 木 {cache[k]['b_rounds']} 本・{time.time() - t:.0f} 秒")
    S = {c: _fill(D, plan, lambda k, c=c: cache[k][c]) for c in ("mkt", "A", "Araw", "B", "C")}
    S["info"] = {"fits_run": len(cache), "fits_counted": plan["count"], "b_rounds": {"+".join(k): cache[k]["b_rounds"] for k in cache}}
    return S


def stage1_mkt(D: dict, plan: dict, y3: np.ndarray, spec: dict) -> dict:
    """市場だけを結果 y3 で当て直す(乱数の結果のとき)。"""
    cache: dict = {}

    def scored(k):
        if k not in cache:
            v = plan["fits"][k]
            cache[k] = market_top3(D, np.isin(D["rdate"], v["fit"] + v["val"]), y3, spec)
        return cache[k]

    return _fill(D, plan, scored)


# ---- 2 段目 ------------------------------------------------------------------------------------------
def design2(S: dict, parts: tuple, rows: np.ndarray, side: str, Y: str) -> np.ndarray:
    X = np.column_stack([(S[c]["outer"] if side == "eval" else S[c]["inner"][Y])[rows] for c in ("mkt",) + tuple(parts)])
    if not np.isfinite(X).all():
        raise ValueError(f"2 段目の列に欠けがある({side} {Y} {parts})")
    return X


def stage2(S: dict, D: dict, y: np.ndarray, models: tuple, best_parts: tuple = ()) -> dict:
    """外の塊ごとに 2 段目(3着内のロジスティック)を当てはめ、塊 Y の行の 1 頭ごとの対数損失と見込みを並べる。
    best_parts があれば「市場 + 一番良い 1 つ」(2 段目の当てはめの行の損失で選ぶ。同点は A → B → C)も。"""
    ll = {m: np.full(D["N"], np.nan) for m in models}
    prob = {m: np.full(D["N"], np.nan) for m in models}
    best = {}
    if best_parts:
        ll["best1"] = np.full(D["N"], np.nan)
    for Y in NAMES:
        tr, ev = np.flatnonzero((D["blk"] != "") & (D["blk"] != Y)), np.flatnonzero(D["blk"] == Y)
        for m in models:
            f = p275.fit2(design2(S, MODELS[m], tr, "train", Y), y[tr])
            prob[m][ev] = p275.prob2(f, design2(S, MODELS[m], ev, "eval", Y))
            ll[m][ev] = ym.binary_ll(prob[m][ev], y[ev])
        if best_parts:
            lls, fits = {}, {}
            for p in PARTS:
                if p in best_parts:
                    X = design2(S, (p,), tr, "train", Y)
                    fits[p] = p275.fit2(X, y[tr])
                    lls[p] = float(ym.binary_ll(p275.prob2(fits[p], X), y[tr]).mean())
                else:
                    lls[p] = float("inf")
            best[Y] = p275.choose_best(lls)
            ll["best1"][ev] = ym.binary_ll(p275.prob2(fits[best[Y]], design2(S, (best[Y],), ev, "eval", Y)), y[ev])
    return {"ll": ll, "prob": prob, "best": best}


def day_ci(D: dict):
    return p275.DayCI(D["E"]["dates"], D["E"]["gid"])


# ---- counts の量 --------------------------------------------------------------------------------------
def _race_rho(a: np.ndarray, b: np.ndarray, g: np.ndarray) -> np.ndarray:
    """レースごとの順位相関(同点は平均の順位 = scipy.stats.spearmanr と同じ)。3 頭未満・どちらかが定数のレースは除く。"""
    _, g = np.unique(g, return_inverse=True)
    n = np.bincount(g).astype(float)

    def rank(v):
        o = np.lexsort((v, g))
        run = np.cumsum(np.r_[True, (g[o][1:] != g[o][:-1]) | (v[o][1:] != v[o][:-1])]) - 1   # 同じレース・同じ値の連なり
        ordn = np.arange(len(v), dtype=float)
        r = np.empty(len(v))
        r[o] = (np.bincount(run, weights=ordn) / np.bincount(run))[run]
        return r

    def mom(x, y):
        return np.bincount(g, weights=x * y) / n - (np.bincount(g, weights=x) / n) * (np.bincount(g, weights=y) / n)

    ra, rb = rank(a), rank(b)
    va, vb = mom(ra, ra), mom(rb, rb)
    ok = (n >= 3) & (va > 1e-12) & (vb > 1e-12)
    return (mom(ra, rb) / np.sqrt(np.where(ok, va * vb, 1.0)))[ok]


def overlap_inner(S: dict, D: dict) -> dict:
    """重なり: 2 段目の当てはめの行の内側の点(外の塊の行は使わない)の、レースごとの順位相関の中央値。"""
    out = {}
    for pair in PAIRS:
        a, b = pair.split("-")
        rho = []
        for Y in NAMES:
            rows = np.flatnonzero((D["blk"] != "") & (D["blk"] != Y))
            rho.append(_race_rho(S[a]["inner"][Y][rows], S[b]["inner"][Y][rows], D["gid"][rows]))
        rho = np.concatenate(rho)
        out[pair] = round(float(np.median(rho)), 4) if len(rho) else float("nan")
    return out


def sd_ratios(S: dict, D: dict) -> dict:
    """B の列の標準偏差の比 = 内側(Y と Z を外した当てはめ)÷ 外側(Z だけ外した当てはめ)。塊 Z の行で、20 組。"""
    out = {}
    for Y in NAMES:
        for Z in NAMES:
            if Z != Y:
                m = D["blk"] == Z
                den = float(S["B"]["outer"][m].std())
                out[f"{Y}/{Z}"] = round(float(S["B"]["inner"][Y][m].std()) / den, 4) if den > 0 else float("nan")
    return out


def gate(ov: dict, sd: dict, detect_ii: float | None) -> dict:
    """run へ進む線(設計 2 章 + 9 章 11/20)。重なり 0.9 以上は「以上」、標準偏差の比は 0.8〜1.25 の端を中に数える、見つかる割合 20% は「未満」で聞く。
    外す順: A–B だけ → A を外す/A–C だけ・B–C だけ → C を外す(札の相談へ進まない)/2 組 → 聞く/3 組 → run しない。"""
    high = [k for k in PAIRS if not np.isnan(ov[k]) and ov[k] >= OVERLAP_STOP]
    ask, drop, stop = [], None, False
    if any(np.isnan(ov[k]) for k in PAIRS):
        ask.append("重なりを数えられない組がある")
    if len(high) == 3:
        stop = True
    elif len(high) == 2:
        ask.append(f"重なりが 2 組で {OVERLAP_STOP} 以上: {high}")
    elif high == ["A-B"]:
        drop = "A"
    elif len(high) == 1:
        drop = "C"
    bad = [k for k, v in sd.items() if not (SD_RATIO[0] <= v <= SD_RATIO[1])]
    if bad:
        ask.append(f"B の標準偏差の比が {SD_RATIO[0]}〜{SD_RATIO[1]} の外: {bad}")
    if detect_ii is not None and detect_ii < DETECT_ASK:
        ask.append(f"(ii) の見つかる割合が {DETECT_ASK:.0%} 未満: {detect_ii}")
    parts = tuple(p for p in PARTS if p != drop)
    return {"high": high, "stop": stop, "ask": ask, "drop": drop, "parts": parts, "run_allowed": not stop and not ask,
            "tag_path": drop != "C" and not stop, "weak": detect_ii is not None and detect_ii < DETECT_WEAK}


def full_name(parts: tuple) -> str:
    return "M+" + "+".join(parts)


class Sim:
    """乱数の結果(確定の q から 3 頭を引く。phase275 1.6 の作り)。A・B・C の 1 段目の点は本物のまま、市場だけ乱数の結果で当て直す。"""

    def __init__(self, D: dict, S: dict, plan: dict, spec: dict, parts: tuple):
        self.D, self.S, self.plan, self.spec, self.parts = D, S, plan, spec, parts
        self.base, ev, n = D["f"]["lq"], D["E"]["rows"], D["N"]
        self.day = day_ci(D)
        upc, dnc = p275.tails(S["C"]["outer"], ev, n)
        upb, dnb = p275.tails(S["B"]["outer"], ev, n)
        dc, db = p275.find_delta(self.base, D["gid"], upc, dnc), p275.find_delta(self.base, D["gid"], upb, dnb)
        pc, pb = dc * (upc.astype(float) - dnc), db * (upb.astype(float) - dnb)
        self.plant = {"null": np.zeros(n), "i": pc, "ii": pc + pb}
        self.delta = {"C": dc, "B": db}

    def one(self, kind: str, i: int) -> dict:
        D = self.D
        y = p275.draw_top3(self.base + self.plant[kind], D["gid"], p275.sim_rng(kind, i))
        S = {**self.S, "mkt": stage1_mkt(D, self.plan, y, self.spec)}
        ev = D["E"]["rows"]
        if kind == "i":
            r = stage2(S, D, y, ("M", "M+C"))
            c = self.day.ci((r["ll"]["M+C"] - r["ll"]["M"])[ev])
        else:
            full = full_name(self.parts)
            r = stage2(S, D, y, (full,), best_parts=self.parts)
            c = self.day.ci((r["ll"][full] - r["ll"]["best1"])[ev])
        return {"point": c[0], "lo": c[1], "hi": c[2], "found": p275.found(c)}


# ---- 読み(run の前に固定) ----------------------------------------------------------------------------
def reading(main: tuple, c_part: tuple, null_points, tag_path: bool) -> dict:
    """甲 = 主の差の点が良い側(負)・95% 区間の上端 < 0・何も植えない世界の点の下側 NULL_Q 点より小さい。乙 = 点は良い側でそれ以外。丙 = 0 か悪い側。
    C の分が良い側 = C の分の差の区間の上端 < 0。札の相談へ進むのは 甲 かつ C の分が良い側 かつ C を外していないときだけ。"""
    nq = float(np.quantile(np.asarray(null_points, dtype=float), NULL_Q))
    if main[0] < 0 and main[2] < 0 and main[0] < nq:
        grade = "甲"
    elif main[0] < 0:
        grade = "乙"
    else:
        grade = "丙"
    c_good = c_part[2] < 0
    return {"grade": grade, "null_q": nq, "c_good": bool(c_good), "tag_consult": bool(grade == "甲" and c_good and tag_path)}


def agree_table(S: dict, D: dict, parts: tuple) -> dict:
    """12 マス: 各部品の点(A = 勝率、B = 木の和、C = 点)のレースの上位 3 頭を「推す」→ 推す数 × 人気の帯。回収率は読みに使わない。"""
    ev = D["E"]["rows"]
    g, num, y, pay = D["E"]["gid"], D["num"][ev], D["y3"][ev], D["pay"][ev]
    pm = ym.sigmoid(S["mkt"]["outer"][ev])
    picks = sum((p275.ranks_in_race(S[{"A": "Araw"}.get(p, p)]["outer"][ev], g, num) <= 3).astype(int) for p in parts)
    out = {}
    for k in range(len(parts) + 1):
        for name, a, b in p275.POP_BANDS:
            m = (picks == k) & (D["pop"][ev] >= a) & (D["pop"][ev] <= b)
            mp = m & np.isfinite(pay)
            out[f"推す{k}・人気{name}"] = {"horses": int(m.sum())} if not m.any() else {
                "horses": int(m.sum()), "actual_over_market": round(float(y[m].sum() / pm[m].sum()), 4),
                "place_roi": round(float(pay[mp].sum() / (100.0 * mp.sum())), 4) if mp.any() else None}
    return out


# ---- コマンド ----------------------------------------------------------------------------------------
def _json_default(o):
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def _write(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=_json_default), encoding="utf-8")
    log(f"{path.name}(sha256 {p275.sha_file(path)[:12]})")


def deps_sha() -> dict:
    return {d: p275.sha_file(ROOT / d) for d in DEPS}


def check_clock(now: dt.datetime | None = None) -> None:
    hm = (now or dt.datetime.now()).strftime("%H:%M")
    if READ_STOP[0] <= hm < READ_STOP[1]:
        raise SystemExit(f"{READ_STOP[0]}〜{READ_STOP[1]} は本物の DB を読み始めない(今 {hm})")


def describe(D: dict, info: dict) -> dict:
    ev = D["E"]["rows"]
    nh = p191.V1.index("no_history") if "no_history" in p191.V1 else None
    return {"races": len(D["races"]), "rows": D["N"], "eval_races": len(D["E"]["dates"]), "eval_rows": int(len(ev)),
            "by_block": {Y: {"races": int((D["rblk"] == Y).sum()), "rows": int((D["blk"] == Y).sum())} for Y in NAMES},
            "learn_only_races": int((D["rblk"] == "").sum()),
            "has_history_share": round(float((D["X"][ev, nh] == 0).mean()), 4) if nh is not None else None,
            "c_has_prior_share": round(float((D["C"][ev, -1] > 0).mean()), 4), "inputs": info,
            "sha256": {"race_ids": nmb.fingerprint(D["races"]), "X_v1": p275.sha_arr(D["X"][:, :N_V1]), "C": p275.sha_arr(D["C"]),
                       "log_q": p275.sha_arr(D["f"]["lq"])}}


def cmd_counts(time_only: bool) -> None:
    check_clock()
    t0 = time.time()
    spec = m0_spec()
    D, info = load_all()
    plan = make_plan(D["rdate"])
    S = stage1_all(D, plan, spec)          # 本物の結果で当てはめる(損失は出さない)
    ov, sd = overlap_inner(S, D), sd_ratios(S, D)
    g0 = gate(ov, sd, None)
    sim = Sim(D, S, plan, spec, g0["parts"])
    t = time.time()
    sim.one("null", 0)
    per = time.time() - t
    log(f"重なり {ov}・乱数の 1 回 {per:.0f} 秒 → run の見込み {(N_NULL * per + time.time() - t0) / 60:.0f} 分")
    if time_only:
        log("--time-only: 書いていない")
        return
    res = {k: [sim.one(k, i) for i in range(N_PLANT)] for k in ("i", "ii")}
    det = {k: round(float(np.mean([r["found"] for r in v])), 4) for k, v in res.items()}
    g = gate(ov, sd, det["ii"])
    _write(COUNTS, {"made_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "deps_sha256": deps_sha(),
                    "periods": {"hist_from": HIST_FROM, "learn_only": LEARN_ONLY, "eval": EVAL, "blocks": BLOCKS, "jra": (JRA_FROM, JRA_HI),
                                "gap_days": GAP_DAYS, "val_frac": VAL_FRAC},
                    "spec": spec, "counts": describe(D, info), "stage1": S["info"], "overlap_inner": ov, "b_sd_ratio": sd,
                    "detect": {"n": N_PLANT, "delta": sim.delta, "found_rate": det}, "gate": g, "run_allowed": g["run_allowed"],
                    "sec_per_sim": round(per, 1), "runtime_sec": round(time.time() - t0, 1),
                    "note": "1 段目は本物の結果で当てはめたが、当たり具合(損失)は出していない。見つかる割合は乱数の結果だけ。"})


def guard_run(out: Path = OUT, counts: Path = COUNTS, ledger: Path = LEDGER, check_git: bool = True) -> dict:
    """run は 1 回だけ: 出力があれば止まる・counts が要る・台帳の開始の行がちょうど 1 つ・コードが counts の時と同じ。"""
    if out.exists():
        raise SystemExit(f"run.json がある({out})。run は 1 回だけ")
    if not counts.exists():
        raise SystemExit("counts.json が無い。先に counts")
    c = json.loads(counts.read_text(encoding="utf-8"))
    if not c.get("run_allowed", False):
        raise SystemExit("counts の線で run へ進めない(gate を見る)")
    n = (ledger.read_text(encoding="utf-8") if ledger.exists() else "").count(LEDGER_MARK)
    if n != 1:
        raise SystemExit(f"台帳に「{LEDGER_MARK}」が {n} 個(ちょうど 1 つのときだけ進む)")
    if check_git:
        if subprocess.run(["git", "status", "--porcelain", "--", *DEPS], cwd=ROOT, capture_output=True, text=True).stdout.strip():
            raise SystemExit("コミットしていない変更がある")
        if c["deps_sha256"] != deps_sha():
            raise SystemExit("コードが counts の時と違う(counts を作り直してから)")
    return c


def evaluate(D: dict, S: dict, plan: dict, spec: dict, g: dict, n_null: int = N_NULL) -> dict:
    """本物の結果の 2 段目と読み。何も植えない世界の引き直しも同じ 1 回の中で。"""
    parts, day, ev = g["parts"], day_ci(D), D["E"]["rows"]
    full = full_name(parts)
    models = tuple(dict.fromkeys(("M", "M+A", "M+B", "M+C", "M+A+B", "M+B+C", full)))
    r = stage2(S, D, D["y3"], models, best_parts=parts)
    ll = r["ll"]

    def cmp(a: str, b: str, rows=ev) -> tuple:
        return day.ci((ll[a] - ll[b])[ev]) if rows is ev else (float((ll[a] - ll[b])[rows].mean()),)

    main, c_part, a_part = cmp(full, "best1"), cmp("M+B+C", "M+B"), cmp("M+A+B", "M+B")
    sim = Sim(D, S, plan, spec, parts)
    null = [sim.one("null", i)["point"] for i in range(n_null)]
    return {"parts": parts, "main": {"label": f"{full} − 市場 + 一番良い 1 つ", "ci": main}, "sub_C": {"label": "M+B+C − M+B", "ci": c_part},
            "sub_A": {"label": "M+A+B − M+B", "ci": a_part}, "singles": {p: cmp(f"M+{p}", "M") for p in PARTS},
            "by_block": {Y: {"best": r["best"][Y], "main_point": cmp(full, "best1", np.flatnonzero(D["blk"] == Y))[0]} for Y in NAMES},
            "null": {"n": n_null, "q": NULL_Q, "points_q": [float(np.quantile(null, q)) for q in (0.025, NULL_Q, 0.5, 0.975)]},
            "reading": reading(main, c_part, null, g["tag_path"]), "weak_detect": g["weak"], "table": agree_table(S, D, parts)}


def cmd_run() -> None:
    check_clock()
    c = guard_run()
    t0 = time.time()
    spec = m0_spec()
    D, info = load_all()
    if describe(D, info)["sha256"] != c["counts"]["sha256"]:
        raise SystemExit("入力が counts の時と違う")
    plan = make_plan(D["rdate"])
    res = evaluate(D, stage1_all(D, plan, spec), plan, spec, c["gate"])
    _write(OUT, {"made_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "deps_sha256": deps_sha(),
                 "counts_sha256": p275.sha_file(COUNTS), **res, "runtime_sec": round(time.time() - t0, 1),
                 "note": "探索(A2)。どの読みでも「確認」と書かない。回収率は読みに使わない。"})


# ---- 作り物のデータ(selftest・テスト) -----------------------------------------------------------------
SMALL = {"m0_pos": M0_POS, "m0_l2": 1e-4, "b_params": {"max_leaf_nodes": 4, "min_samples_leaf": 20}, "b_rounds": 2, "b_patience": 2}


def synth(seed: int = 0, step: int = 6, per_day: int = 3, n: int = 8) -> dict:
    """2024-01-01〜2026-06-30 に step 日おきの開催日。材料は乱数、結果は q と A・C の列を少し足した強さから引く。"""
    rng = np.random.default_rng(seed)
    races, Xs, Cs = [], [], []
    d, last, k = dt.date.fromisoformat(LEARN_ONLY[0]), dt.date.fromisoformat(EVAL[1]), 0
    while d <= last:
        for _ in range(per_day):
            q = rng.dirichlet(np.full(n, 2.0))
            x1, c = rng.normal(size=(n, N_V1)), rng.normal(size=(n, len(C_NAMES))) * 0.3
            order = np.argsort(-(np.log(q) + 0.3 * x1[:, 0] + 0.5 * c[:, 0] + rng.gumbel(size=n)))
            fin = np.empty(n, dtype=int)
            fin[order] = np.arange(1, n + 1)
            pop = np.empty(n, dtype=int)
            pop[np.argsort(-q)] = np.arange(1, n + 1)
            hn = np.arange(1, n + 1)
            races.append({"rid": f"{d.year}{k:08d}", "date": d.isoformat(), "q": q, "n": n, "w": int(np.argmin(fin)), "fin": fin, "hn": hn,
                          "pop": pop, "place": {int(h): 150.0 for h in hn[fin <= 3]}})
            mk = np.column_stack([np.full(n, np.nan), np.log(q), pop.astype(float), np.full(n, float(n)), np.full(n, 1400.0), np.zeros(n),
                                  np.full(n, float(k % 4)), np.full(n, float(k % 3))])
            Xs.append(np.hstack([x1, mk, x1 - x1.mean(axis=0)]))
            Cs.append(c)
            k += 1
        d += dt.timedelta(days=step)
    return pack(races, np.vstack(Xs), np.vstack(Cs))


def cmd_selftest() -> None:
    D = synth()
    plan = make_plan(D["rdate"])
    S = stage1_all(D, plan, SMALL)
    assert (plan["count"], S["info"]["fits_run"]) == (25, 15), S["info"]
    ov, sd = overlap_inner(S, D), sd_ratios(S, D)
    g = gate(ov, sd, None)
    res = evaluate(D, S, plan, SMALL, {**g, "parts": PARTS, "tag_path": True}, n_null=3)
    sim = Sim(D, S, plan, SMALL, PARTS)
    assert all(np.isfinite(sim.one(k, 0)["point"]) for k in ("i", "ii"))
    assert np.isfinite(res["main"]["ci"]).all() and len(res["table"]) == 12
    # 見方を 1 つ外した道(counts.json から読む形 = list)と、JSON に書く道。1 段目は乱数の点にすり替える(数秒)
    rng = np.random.default_rng(1)
    S2 = stage1_all(D, plan, None, fit_fn=lambda D_, f, v, s: {
        **{c: p275.center(rng.normal(size=D_["N"]), D_["gid"]) for c in ("A", "Araw", "B", "C")},
        "mkt": market_top3(D_, f | v, D_["y3"], SMALL), "b_rounds": 0})
    for hi_pair, parts, n_cell in (("A-B", ["B", "C"], 9), ("B-C", ["A", "B"], 9)):
        g2 = json.loads(json.dumps(gate({**ov, hi_pair: OVERLAP_STOP}, {"x": 1.0}, 0.3), default=_json_default))
        assert g2["parts"] == parts and g2["run_allowed"] and g2["tag_path"] == ("C" in parts), g2
        r2 = evaluate(D, S2, plan, SMALL, g2, n_null=2)
        assert len(r2["table"]) == n_cell and set(r2["by_block"][Y]["best"] for Y in NAMES) <= set(parts)
        json.dumps({**r2, "counts": describe(D, {}), "stage1": S2["info"], "b_sd_ratio": sd_ratios(S2, D)}, ensure_ascii=False,
                   default=_json_default)
    json.dumps(res, ensure_ascii=False, default=_json_default)
    log(f"selftest OK: 行 {D['N']}・数え 25 / 当てはめ 15・重なり {ov}・比 {min(sd.values())}〜{max(sd.values())}・読み {res['reading']['grade']}(作り物)")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    sub.add_parser("counts").add_argument("--time-only", action="store_true")
    sub.add_parser("run")
    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest()
    elif a.cmd == "counts":
        cmd_counts(a.time_only)
    else:
        cmd_run()


if __name__ == "__main__":
    main()
