"""phase296 前走で 1 番人気だった人気馬を 2014〜2019 で読み直す(中央、記述、α なし)。設計 reports/phase296_prev_fav_old_design.md。

phase283 の C の「前走の人気だけ」の表の 1〜3 番人気 ×「1」(2021〜24 で −2.0pt)と同じ量を、keiba_jv_old.db の
2014-06-07〜2019-12-28 で 1 本だけ。発走 10 分前の単勝は keiba_jv_odds.db(phase163 の backfill)、見込みは M-a(phase37 の固定の係数)。
2013-06-07〜2014-06-06 は前走の材料だけ(成績は集計しない)。2020 以降は読まない。どの DB にも書かない。ネットワークなし。

  uv run python scripts/phase296_prev_fav_old.py counts   結果を読まない(何度でも)→ counts.json
  uv run python scripts/phase296_prev_fav_old.py run      1 回だけ(run.json があれば止まる・counts と件数が合わなければ止まる)→ run.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from datetime import date as _date
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase221_pool_depth as p  # noqa: E402
import phase222_class_split as c2  # noqa: E402
import phase230_market_map as m  # noqa: E402
import phase236_handicap_diff as h36  # noqa: E402
import phase283_web_ideas as g283  # noqa: E402

THIS = Path(__file__).resolve()
LOGS = ROOT / "reports" / "phase296_logs"
COUNTS, OUT = LOGS / "counts.json", LOGS / "run.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase296 run の開始の行"
OLD_DB = ROOT / "keiba_jv_old.db"
DEPS = ("scripts/phase214_sale_price.py", "scripts/phase221_pool_depth.py", "scripts/phase222_class_split.py",
        "scripts/phase230_market_map.py", "scripts/phase236_handicap_diff.py", "scripts/phase283_web_ideas.py")

LOAD_FROM = "2013-06-07"  # 前走(365 日以内)の材料だけ
EVAL = ("2014-06-07", "2019-12-28")
NEVER_FROM = "2020-01-01"  # これ以降の日付を読んだら止まる
HALVES = (("前半", "2014-06-07", "2016-12-31"), ("後半", "2017-01-01", "2019-12-28"))
YEARS = ("2014", "2015", "2016", "2017", "2018", "2019")
CENTRAL_TRACKS = {f"{i:02d}" for i in range(1, 11)}
MAX_T10_MISSING = 0.05
SHORT_GAP = 90  # 前走から 90 日未満(H116 の印は全部「休み明け 90 日以上」を含むので、これで全部外れる)
N_BOOT, SEED = 10_000, 0
REF_2124 = {"v": -2.0, "ci95": [-3.1, -1.0], "n": 8038, "src": "reports/phase283_logs/run.json(C の前走の人気だけ × 1〜3 番人気 ×「1」)"}
TOP = 3


# ---- 窓 -----------------------------------------------------------------------------------------------------

def check_window(dates: list[str]) -> None:
    """読み込んだ日付が LOAD_FROM〜EVAL[1] の中か。2020 以降が 1 つでもあれば止まる。"""
    if not dates:
        return
    lo, hi = min(dates), max(dates)
    if lo < LOAD_FROM or hi > EVAL[1] or hi >= NEVER_FROM:
        raise SystemExit(f"窓の外の日付を読んだ({lo}〜{hi})")


def in_eval(d: str) -> bool:
    return EVAL[0] <= d <= EVAL[1]


def short_gap(date: str, prev_date: str) -> bool:
    """前走から SHORT_GAP 日未満か(H116 と重なる馬を外す版)。"""
    return (_date.fromisoformat(date) - _date.fromisoformat(prev_date)).days < SHORT_GAP


# ---- 読み込み(SQL は phase221・222・230・283 と同じ。DB と窓だけ替える) -------------------------------------

def _conn():
    if not OLD_DB.exists():
        raise SystemExit(f"{OLD_DB.name} が無い")
    return p._ro(OLD_DB)


def load_races(results: bool) -> tuple[list[p.Race], dict]:
    """phase221 load_races と同じ。戻りは (レース, 出どころ)。"""
    d0, d1 = LOAD_FROM, EVAL[1]
    conn = _conn()
    fin = "e.finish_position" if results else "NULL"
    rq = ("SELECT r.race_id, r.date, j.post_time, r.race_number, r.track_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
          "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート')")
    races = {rid: p.Race(rid, d, post or None, int(rn or 0), str(tc)) for rid, d, post, rn, tc in conn.execute(rq, (d0, d1)).fetchall()}
    eq = (f"SELECT e.race_id, e.horse_number, j.abnormal, {fin} FROM entries e "
          "JOIN entries_jv j ON j.race_id = e.race_id AND j.horse_number = e.horse_number JOIN races r ON r.race_id = e.race_id "
          "WHERE r.date BETWEEN ? AND ?")
    for rid, num, ab, f in conn.execute(eq, (d0, d1)).fetchall():
        r = races.get(rid)
        if r is None or num is None:
            continue
        r.runners[int(num)] = {"ab": ab, "fin": f}
    if results:
        pq = ("SELECT p.race_id, p.bet_type, p.combination, p.payout_yen FROM payouts p JOIN races r ON r.race_id = p.race_id "
              "WHERE r.date BETWEEN ? AND ? AND p.bet_type IN ('単勝', '複勝')")
        for rid, bt, comb, yen in conn.execute(pq, (d0, d1)).fetchall():
            r = races.get(rid)
            if r is None or not str(comb).strip().isdigit():
                continue
            book = r.win_pay if bt == "単勝" else r.place_pay
            book[int(comb)] = book.get(int(comb), 0) + int(yen or 0)
            r.has_pay = True
    conn.close()
    out = sorted(races.values(), key=lambda r: (r.date, r.rid))
    check_window([r.date for r in out])
    return out, {"db": OLD_DB.name, "races": len(out), "min_date": out[0].date if out else None, "max_date": out[-1].date if out else None}


def load_classes() -> dict[str, str]:
    """phase222 load_classes と同じ(重賞は grade_code、それ以外は cond_code)。"""
    conn = _conn()
    rows = conn.execute("SELECT r.race_id, j.cond_code, j.grade_code FROM races r JOIN races_jv j ON j.race_id = r.race_id "
                        "WHERE r.date BETWEEN ? AND ?", (LOAD_FROM, EVAL[1])).fetchall()
    conn.close()
    return {rid: "重賞" if (grade or "").strip() in c2.GRADED else c2.COND.get((cond or "").strip(), "other") for rid, cond, grade in rows}


def load_attrs() -> dict[str, dict]:
    """phase230 load_attrs と同じ。"""
    conn = _conn()
    q = ("SELECT r.race_id, j.type_code, r.surface, r.distance_m, r.track_name, r.track_condition, j.weight_code "
         "FROM races r JOIN races_jv j ON j.race_id = r.race_id WHERE r.date BETWEEN ? AND ?")
    out = {}
    for rid, tc, surf, dist, tname, cond, wc in conn.execute(q, (LOAD_FROM, EVAL[1])).fetchall():
        out[rid] = {"type": m.type_label(tc), "surf_dist": m.surf_dist_band(surf, dist), "track_name": tname or "",
                    "going": m.going_band(cond), "weight": m.weight_label(wc)}
    conn.close()
    return out


def load_entries() -> dict[tuple[str, int], dict]:
    """phase283 load_entries と同じ((race_id, 馬番) → {hid, bw, pop, w})。"""
    conn = _conn()
    q = ("SELECT e.race_id, e.horse_number, e.horse_id, e.body_weight, e.popularity, e.weight_carried FROM entries e "
         "JOIN races r ON r.race_id = e.race_id WHERE r.date BETWEEN ? AND ?")
    out = {}
    for rid, num, hid, bw, pop, w in conn.execute(q, (LOAD_FROM, EVAL[1])).fetchall():
        if num is not None:
            out[(rid, int(num))] = {"hid": str(hid) if hid else None, "bw": bw, "pop": int(pop) if pop else None, "w": w}
    conn.close()
    return out


def payout_presence() -> dict:
    """評価の窓で、複勝の払戻の行があるレースの数(有無だけ。額は読まない)。"""
    conn = _conn()
    n_all = conn.execute("SELECT COUNT(*) FROM races WHERE date BETWEEN ? AND ? AND surface IN ('芝', 'ダート')", EVAL).fetchone()[0]
    n_pay = conn.execute("SELECT COUNT(DISTINCT p.race_id) FROM payouts p JOIN races r ON r.race_id = p.race_id "
                         "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート') AND p.bet_type = '複勝'", EVAL).fetchone()[0]
    conn.close()
    return {"races": n_all, "with_place_payout": n_pay, "share": round(n_pay / max(n_all, 1), 5)}


# ---- 対象 ---------------------------------------------------------------------------------------------------

def _common(results: bool):
    races, meta = load_races(results)
    tracks = Counter(r.track for r in races)
    bad = sorted(t for t in tracks if t not in CENTRAL_TRACKS)
    if bad:
        raise SystemExit(f"中央の 01〜10 以外の場のコードがある({bad})")
    ev = [r for r in races if in_eval(r.date)]
    ok, why, t10 = attach_t10(ev)
    t10_missing = t10["missing"]["all"]
    over = {k: v for k, v in t10["missing"].items() if k in ("all", *(h for h, _, _ in HALVES)) and v > MAX_T10_MISSING}
    if over:
        raise SystemExit(f"発走 10 分前の単勝の欠けが線 {MAX_T10_MISSING:.0%} を超えた({over})。相談する")
    attrs, cls = load_attrs(), load_classes()
    ent = load_entries()
    hist = g283.build_history(races, ent)
    targets, skip = [], Counter()
    for i, r in enumerate(ok):
        ax = m.axis_values(r, attrs, cls)
        if ax is None:
            skip["axis_missing"] += 1
            continue
        targets.append((i, r, ax))
    info = {**meta, "tracks": dict(sorted(tracks.items())), "eval_races": len(ev), "t10_reasons": dict(why), "t10_missing": t10_missing,
            "t10": t10, "skip": dict(skip)}
    return info, targets, ent, hist


def half_of(d: str) -> str:
    return next(h for h, lo, hi in HALVES if lo <= d <= hi)


def attach_t10(races: list[p.Race]) -> tuple[list[p.Race], Counter, dict]:
    """phase221 attach_t10 と同じ(fill_t10 をそのまま使う)。足すのは年・前後半ごとの欠けと、拾った時点のずれ(分)の分布。"""
    if p.JV_LOCK.exists():
        raise SystemExit(f"JV-Link の lock がある({p.JV_LOCK})。取得中なので keiba_jv_odds.db は開かない")
    why, ok = Counter(), []
    tried, miss = Counter(), Counter()
    lag: dict[str, list[float]] = {h: [] for h, _, _ in HALVES}
    jv = p.jdb.connect_ro()
    try:
        for r in races:
            if len(p.starters(r)) < p.MIN_RUNNERS:
                why["few_runners"] += 1
                continue
            keys = ("all", r.date[:4], half_of(r.date))
            for k in keys:
                tried[k] += 1
            reason = p.fill_t10(jv, r)
            if reason:
                why[reason] += 1
                for k in keys:
                    miss[k] += 1
                continue
            why["t10_ok"] += 1
            t = datetime.fromisoformat(f"{r.date}T{r.post}:00").replace(tzinfo=p.JST) - timedelta(minutes=p.T_MINUS)
            snap = p.jdb.as_of(jv, r.rid, t.isoformat(timespec="seconds"))
            lag[half_of(r.date)].append((t - datetime.fromisoformat(snap[0])).total_seconds() / 60.0)
            ok.append(r)
    finally:
        jv.close()
    q = lambda v: [round(float(x), 2) for x in np.quantile(np.array(v), [0.05, 0.5, 0.95])] if v else None  # noqa: E731
    return ok, why, {"tried": dict(tried), "missing": {k: round(miss[k] / tried[k], 5) for k in tried},
                     "lag_min_p5_p50_p95": {h: q(v) for h, v in lag.items()}}


def feats(r: p.Race, ax: dict, ent: dict, hist: dict) -> dict[int, dict | None]:
    """馬番 → 前走の群(対象の外は None)。対象 = 重賞以外・前走があり前走の人気がある(phase283 の C の base と同じ)。"""
    out: dict[int, dict | None] = {}
    rk = p.ranks_of(r.t10)
    for n in r.t10:
        e = ent.get((r.rid, n)) or {}
        prev = h36.prev_of(hist.get(e.get("hid")), r.date) if ax["cls"] != "重賞" else None
        if prev is None or not prev["pop"]:
            out[n] = None
            continue
        out[n] = {"pop": rk[n], "ppop": g283.band(prev["pop"], g283.PPOP_BANDS), "pfin": g283.pfin_band(prev["fin"]),
                  "short": short_gap(r.date, prev["date"])}
    return out


def _counts_body(info, targets, ent, hist) -> dict:
    """結果を読まない数だけ(run でも同じ物を作り、counts と照らす)。"""
    by_year, by_cls, cls_year, ppop, short, prev_na = Counter(), Counter(), Counter(), Counter(), Counter(), 0
    rows13 = 0
    for _, r, ax in targets:
        by_year[r.date[:4]] += 1
        by_cls[ax["cls"]] += 1
        cls_year[f"{r.date[:4]} × {ax['cls']}"] += 1
        for n, f in feats(r, ax, ent, hist).items():
            if f is None:
                if ax["cls"] != "重賞":
                    hh = hist.get((ent.get((r.rid, n)) or {}).get("hid"))
                    pv = h36.prev_of(hh, r.date)
                    prev_na += pv is not None and not pv["pop"]
                continue
            if f["pop"] > TOP:
                continue
            rows13 += 1
            ppop[f["ppop"]] += 1
            short[f"{f['ppop']} × {'90 日未満' if f['short'] else '90 日以上'}"] += 1
    return {**info, "target_races": len(targets), "by_year": dict(sorted(by_year.items())), "by_class": dict(by_cls.most_common()),
            "class_x_year": dict(sorted(cls_year.items())), "rows_13": rows13, "ppop_13": {g: ppop[g] for g, _, _ in g283.PPOP_BANDS}, "short_13": dict(sorted(short.items())),
            "prev_pop_missing": prev_na}


COUNT_KEYS = ("target_races", "rows_13", "ppop_13", "short_13")


def code_hashes() -> dict[str, str]:
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()[:16] for f in (str(THIS.relative_to(ROOT)).replace("\\", "/"), *DEPS)}


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)), *DEPS], cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def run_counts() -> dict:
    guard = g283.guard_resources()
    t0 = datetime.now(p.JST)
    body = _counts_body(*_common(results=False))
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "load_from": LOAD_FROM, "eval": list(EVAL),
            "guard": guard, "code": code_hashes(), "payout_presence": payout_presence(), **body,
            "memory": g283.peak_mb(), "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


# ---- 集計(run だけ) -----------------------------------------------------------------------------------------

def race_rows(r: p.Race, idx: int, fixed: dict, cls: str, fx: dict) -> list[dict]:
    mk = p.market_probs(r.t10, fixed)
    rows = []
    for n, (_q, _ew, e3) in mk.items():
        f = fx[n]
        if f is None or f["pop"] > TOP:
            continue
        x = r.runners[n]
        fin = x["fin"] if (x["ab"] in p.VALID_FINISH and x["fin"] and x["fin"] > 0) else None
        rows.append({"date": r.date, "year": r.date[:4], "race": idx, "cls": cls, "exp3": e3, "top3": fin is not None and fin <= 3,
                     "has_pay": r.has_pay, "place_ret": r.place_pay.get(n, 0) / 100.0, **f})
    return rows


SAME, REVERSE, UNSEEN = "別の年でも同じ向き", "別の年では逆の向き", "今回のデータからは、別の年で同じ向きを確認できない"
TAG_LINE = -1.0  # 同じ向きでも、点がこれ以下のときだけ札の相談へ(phase276 の 1 ポイント)


def reading(main: dict | None, short: dict | None, rank: dict | None) -> str:
    """run の前に固定した読み(設計 1 章 v1.1)。同じ向き = 主の上端 < 0・主の前後半とも負・H116 と重なる馬を除いた版の上端 < 0・
    今回の人気の中で引いた版の点 < 0 の全部。逆 = 主の下端 > 0。他 = 確認できない。"""
    if not main or main.get("ci95") is None:
        return "数えられない"
    lo, hi = main["ci95"]
    if lo > 0:
        return REVERSE
    same = (hi < 0 and all(h is not None and h < 0 for h in main["halves"])
            and bool(short) and short.get("ci95") is not None and short["ci95"][1] < 0
            and bool(rank) and rank.get("v") is not None and rank["v"] < 0)
    return SAME if same else UNSEEN


def next_step(read: str, v: float | None) -> str:
    """読みの後の行動(設計 1 章、run の前に固定)。"""
    if read == SAME and v is not None and v <= TAG_LINE:
        return "表示だけの札の案をユーザーに相談・2027-04 の危険度の設計の材料"
    if read == SAME:
        return "向きは同じだが 1 ポイントに届かない: 札にはせず、2027-04 の危険度の設計の材料だけ"
    return "閉じる(P-低)。再び数えない・別の窓で読み直さない"


class Tab:
    def __init__(self, rows: list[dict], boot: p.Boot2):
        self.boot, self.n = boot, len(rows)
        self.day = np.array([boot.pos[r["date"]] for r in rows], dtype=np.int64)
        obj = lambda k: np.array([r[k] for r in rows], dtype=object)  # noqa: E731
        self.cls, self.year, self.ppop, self.pfin = obj("cls"), obj("year"), obj("ppop"), obj("pfin")
        self.date = obj("date")
        self.pop = np.array([r["pop"] for r in rows], dtype=np.int64)
        self.short = np.array([r["short"] for r in rows], dtype=bool)
        self.has_pay = np.array([r["has_pay"] for r in rows], dtype=bool)
        self.ex3 = np.array([float(r["top3"]) - r["exp3"] for r in rows], dtype=float)
        self.place = np.array([r["place_ret"] for r in rows], dtype=float)
        self.ones = np.ones(self.n)
        self.all = np.ones(self.n, dtype=bool)
        self.half = [(self.date >= lo) & (self.date <= hi) for _, lo, hi in HALVES]

    def _pt(self, mask, v) -> float | None:
        k = int(mask.sum())
        return None if k == 0 else round(float(v[mask].sum() / k) * 100.0, 4)

    def cell(self, base, x, q: str = "ex3", groups=None) -> dict:
        """base の中で群(既定はクラス)の平均を引いた量の、x(⊂ base)の平均と区間・前後半。平均は W の中で計算する。"""
        v = m.class_adjusted(getattr(self, q), self.cls if groups is None else groups, base)
        r = self.boot.ratio(self.day, x, v, self.ones, 100.0)
        return {"n": int(x.sum()), "v": None if r is None else r["v"], "ci95": None if r is None else r["ci95"],
                "halves": [self._pt(x & hm, v) for hm in self.half]}

    def report(self) -> dict:
        fav = self.ppop == "1"
        main = self.cell(self.all, fav)
        short = self.cell(self.short, fav & self.short)
        rank = self.cell(self.all, fav, groups=np.array([f"{c}|{k}" for c, k in zip(self.cls, self.pop)], dtype=object))
        read = reading(main, short, rank)
        pay = self.has_pay
        out = {"main": {**main, "reading": read, "next_step": next_step(read, main["v"]), "ref_2021_24": REF_2124,
                        "ratio_to_ref": None if main["v"] is None else round(main["v"] / REF_2124["v"], 3)},
               "short_gap_only": short, "class_x_pop_centred": rank,
               "place_roi": self.cell(pay, fav & pay, "place"),
               "by_year": {y: self._pt(fav & (self.year == y), m.class_adjusted(self.ex3, self.cls, self.all)) for y in YEARS},
               "by_pop": {str(k): self.cell(self.all, fav & (self.pop == k)) for k in range(1, TOP + 1)},
               "by_prev_finish": {g: self.cell(self.all, fav & (self.pfin == g)) for g in (*(b for b, _, _ in g283.PFIN_BANDS), g283.PFIN_NONE)},
               "by_class": {c: self.cell(self.all, fav & (self.cls == c)) for c in c2.CLASSES if c != "重賞"},
               "by_prev_pop": {g: self.cell(self.all, self.ppop == g) for g, _, _ in g283.PPOP_BANDS}}
        return out


def run_once() -> dict:
    if OUT.exists():
        raise SystemExit("run.json がある(1 回だけ)")
    if dirty():
        raise SystemExit("道具か部品に未コミットの変更がある")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳 6 章に「{LEDGER_MARK}」が無い(先に書いてコミットする)")
    prev = json.loads(COUNTS.read_text(encoding="utf-8")) if COUNTS.exists() else None
    if prev is None:
        raise SystemExit("counts.json が無い")
    guard = g283.guard_resources()
    t0 = datetime.now(p.JST)
    fixed = json.loads(p.P37_MARKET.read_text(encoding="utf-8"))["market"]
    info, targets, ent, hist = _common(results=True)
    body = _counts_body(info, targets, ent, hist)
    if any(prev.get(k) != body[k] for k in COUNT_KEYS) or prev.get("code") != code_hashes():
        raise SystemExit("counts と件数かコードのハッシュが合わない(先に counts を取り直す)")
    rows = []
    for i, r, ax in targets:
        rows += race_rows(r, i, fixed, ax["cls"], feats(r, ax, ent, hist))
    boot = p.Boot2([x["date"] for x in rows], n_boot=N_BOOT, seed=SEED)
    rep = Tab(rows, boot).report()
    return {"made_at": datetime.now(p.JST).isoformat(timespec="seconds"), "head": git_head(), "load_from": LOAD_FROM, "eval": list(EVAL),
            "guard": guard, "code": code_hashes(), "market_fixed": fixed, **body, "rows": len(rows),
            "no_payout_races": sum(1 for _, r, _ in targets if not r.has_pay), "report": rep,
            "memory": g283.peak_mb(), "elapsed_s": round((datetime.now(p.JST) - t0).total_seconds())}


def _write(path: Path, obj: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    if a.mode == "counts":
        res = run_counts()
        _write(COUNTS, res)
        print(json.dumps({k: res[k] for k in ("races", "eval_races", "t10_missing", "t10", "target_races", "by_class", "rows_13", "ppop_13",
                                              "short_13", "prev_pop_missing", "payout_presence", "tracks", "elapsed_s", "memory")},
                         ensure_ascii=False, indent=1))
    else:
        res = run_once()
        _write(OUT, res)
        print(json.dumps(res["report"]["main"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
