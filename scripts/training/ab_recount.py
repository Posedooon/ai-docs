"""H014-T6 の群の境 a・b を、窓 D−15〜D−2 で数え直す(1 回だけの数え)。

元: reports/phase76_t6_forward_prep_design.md 10.5 の 4・「2026-11-21 の状態」、reports/phase50_training_fetch_trial_design.md 11.4、
    登録の下書き reports/proposals/prereg_h014_t6_draft.md 2 章(U7・U8)、登録案 phase50_h014_t6_stage2_prereg_draft.md 2 章。
手順の紙: reports/drafts/t6_ab_recount_1121.md(回す前にユーザーに聞く事がある)。

使い方(counts と run は 1 回だけ。出力があれば止まる):
  uv run python scripts/training/ab_recount.py counts   行数・期間・入力のハッシュと、前の窓(phase49)の件数との一致。新しい窓の分布は出さない
  uv run python scripts/training/ab_recount.py check    台帳に開始の行を書く直前に。道具と入力が counts の時と同じかだけを見る(何も書かない)
  uv run python scripts/training/ab_recount.py run      分布と a・b。台帳 6 章に開始の行の印(counts の sha256 つき)が無いと止まる

決め(コードで固定。引数にしない):
- 窓は D−15〜D−2(登録の下書き 2 章と同じ値。h014_t6_forward.WINDOWS の "D-15..D-2" を読むので、判定の道具と値が 2 つにならない)。
- 期間は Dev 2022-01-01〜2024-12-31(T6 の対象の年 = h014_training_explore.TARGET_YEARS["T6"])。2024-12-31 より後は
  レースも調教も使わない(2025 は使い切り、中央 2026-01〜09 は取り置き)。
- 母集団は phase49 の Dev の行と同じ(登録案 3.1: 平地・新馬を除く・単勝オッズのある馬 5 頭以上・取消除外を除く・1 着が 1 頭)。
  レースの読み方は期間で絞る db_window.load_window(DB の最初〜END)で、END より後の行(2025・取り置きの中央 2026-01〜09)は
  メモリにも載せない(ユーザーの決め 2026-11-21 夜。全行をメモリに写してから消す fade_check.materialize・h010.build は呼ばない)。
  行は h014_t6_forward.build_rows(h010.build と同じ資格の決め。2024-10〜12 で行の一致を確かめ済み = builder_check.json)で作る
  (資格の決めを写さない)。counts は前の窓の件数 5 項目が phase49 と一致するかを見る。これは「同じ行」の証明ではない
  (同じ数の行の入れ替わりは見えない)ので、台帳と登録の下書きには「件数 5 項目が一致」と書く。
  着順とオッズは build_rows の中の資格の判定にだけ使われ、この道具は結果から race_id・日付・馬のキーだけを取り出す(load_population)。
  着順・オッズ・見込みの値は、T6・分布・パーセンタイルの計算に渡らない。
- 母集団(race_id・日付・馬のキーだけ)は data/cache に 1 回書き、run はそれを読む(run はレースの DB を開かない)。
  書くのは counts だけ(件数が一致した後)。check・run はそのファイルが無ければ止まり、中身のハッシュが counts の時と違っても止まる。
- T6 = 窓の中の坂路・ウッドの f4 が NULL でない記録の数(トレセンは問わない)。調教の読み込み・窓・データの無い期間は
  h014_training_explore の関数をそのまま使う。前の窓 D−14〜D−1 で数えた値が features の T6 と 1 行でも違えば止まる。
- counts は前の窓で、phase49 の既存の出力(reports/phase49_logs/counts.json)の件数(T6 の対象の年の行数・年ごとの行数・
  T6 の非 NULL・群の上と下)と一致するかを見る。1 つでも違えば止まる(出力を書かない)。
- 調教の表に 1 本も無い馬(未出現の馬)は 0 本として分布に入れる(U8)。
- a = 80 パーセンタイル以上の最小の整数、b = 20 パーセンタイル以下の最大の整数(np.quantile の線形補間の値を a は切り上げ・b は切り捨て。
  2022〜2024 の T6 が NULL でない行をまとめた分布。年ごとではない。登録案 2 章)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import h014_t6_forward as fw  # noqa: E402
import h014_training_explore as hx  # noqa: E402

# ---- 固定の値(run の前に変えない)------------------------------------------------------------------------
WINDOW_NAME = "D-15..D-2"                   # 登録の下書き 2 章「窓 = D−15〜D−2」と同じ
WIN = fw.WINDOWS[WINDOW_NAME]               # (15, 2)
OLD_WINDOW_NAME = "D-14..D-1"               # phase49 の Dev の窓(一致の確かめと比べのためだけ)
OLD_WIN = fw.WINDOWS[OLD_WINDOW_NAME]       # (14, 1)
YEARS = hx.TARGET_YEARS["T6"]               # ("2022", "2023", "2024")
START = "2022-01-01"
END = "2024-12-31"                          # 上限。これより後は使わない(check_end)
CENTER_NAMES = {0: "美浦", 1: "栗東", None: "不明"}

TRAIN_DB = hx.TRAIN_DB
OUT_DIR = ROOT / "reports" / "h014_logs"
COUNTS_JSON = OUT_DIR / "ab_recount_d15_d2_counts.json"
RUN_JSON = OUT_DIR / "ab_recount_d15_d2.json"
POP_CACHE = ROOT / "data" / "cache" / "ab_recount_population_2022_2024.json"   # 母集団(race_id・日付・馬のキーだけ。成績なし)
PREV_COUNTS = ROOT / "reports" / "phase49_logs" / "counts.json"   # 前の窓 D−14〜D−1 の件数(phase49 --counts の出力)
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "h014_t6_ab_recount_started"   # 台帳には「この名前=counts の JSON の sha256」を開始の行に 1 回だけ書く
DEPS = ("scripts/training/ab_recount.py", "scripts/h014_training_explore.py", "scripts/h014_t6_forward.py",
        "scripts/h010_jockey_condition.py", "scripts/horse_aptitude.py", "scripts/db_window.py", "scripts/hist_recheck.py",
        "src/keiba_ai/model_v2.py")


class StopError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- 守り ------------------------------------------------------------------------------------------------
def check_end(end: str) -> None:
    if end > hx.LAST:
        raise StopError(f"{hx.LAST} より後は使わない(2025 は使い切り、2026-01〜09 は取り置き): {end}")


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def deps_sha() -> dict:
    return {d: sha_file(ROOT / d) for d in DEPS}


def once_guard(path: Path) -> None:
    if Path(path).exists():
        raise StopError(f"{Path(path).name} がある。この段は 1 回だけ(上書きしない)")


def ledger_guard(text: str, counts_sha: str) -> None:
    """台帳 6 章に開始の行の印が、counts の JSON の sha256 つきでちょうど 1 つあること。
    印の名前だけ・別の counts の sha256 では通らない(説明文に名前が出ただけで素通りしないため)。"""
    key = f"{LEDGER_MARK}="
    at6 = text.find(LEDGER_CH6)
    n_all, n6 = text.count(key), (text[at6:].count(key) if at6 >= 0 else 0)
    if not (n_all == 1 and n6 == 1 and f"{key}{counts_sha}" in text):
        raise StopError(f"台帳 6 章に開始の行の印「{key}<counts の sha256>」がちょうど 1 つでない、または sha256 が今の counts と違う"
                        f"(6 章 {n6}・全体 {n_all})")


def write_json(path: Path, obj) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)
    return sha_file(path)


# ---- 読み込み ---------------------------------------------------------------------------------------------
def load_population(rebuild: bool = True) -> list[tuple[str, str, list[str]]]:
    """[(race_id, 日付, [馬のキー])]。phase49 の Dev の行と同じ母集団(2022〜2024)。
    レースは db_window.load_window で END までだけを読む(END より後の行はメモリに載らない)。行は fw.build_rows で作り、
    着順・オッズ・見込み(finish・top3・exp3・qwin など)はここで捨てて外へ渡さない。data/cache に書いた物(counts で前の窓の件数が
    phase49 と一致した後にだけ書く = save_population)があればそれを読む。ここでは書かない。
    rebuild=False(check・run)は、そのファイルが無ければ止まる(重い読みを、開始の行の後に黙って走らせない)。"""
    check_end(END)
    if POP_CACHE.exists():
        pop = [(rid, d, list(keys)) for rid, d, keys in json.loads(POP_CACHE.read_text(encoding="utf-8"))]
    elif not rebuild:
        raise StopError(f"母集団のファイル {POP_CACHE.name} が無い(作り直すのは counts だけ。ユーザーに聞く)")
    else:
        conn = dw.load_window(fw.HIST_FROM, END)
        try:
            pop = [(r.race_id, r.date, list(r.keys)) for r in fw.build_rows(conn, START, END)]
        finally:
            conn.close()
    return [(rid, d, keys) for rid, d, keys in pop if d[:4] in YEARS and d <= END]


def save_population(pop: list) -> None:
    """母集団を data/cache に書く。counts で件数が phase49 と一致した後にだけ呼ぶ(合わなかった母集団を残して、回し直しが黙って読まないように)。"""
    POP_CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = POP_CACHE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(pop, ensure_ascii=False), encoding="utf-8")
    tmp.replace(POP_CACHE)


def load_training() -> dict:
    """馬ごとの調教の一覧(h014_training_explore.load_training。2019-01-01〜END)。"""
    check_end(END)
    return hx.load_training(db=TRAIN_DB, last=END)


def population_info(pop: list) -> dict:
    h = hashlib.sha256()
    by_year: Counter = Counter()
    for rid, d, keys in pop:
        by_year[d[:4]] += len(keys)
        for k in keys:
            h.update(f"{rid}\t{d}\t{k}\n".encode())
    return {"races": len(pop), "rows": int(sum(by_year.values())), "by_year": {y: int(by_year.get(y, 0)) for y in YEARS},
            "min_date": min((d for _r, d, _k in pop), default=None), "max_date": max((d for _r, d, _k in pop), default=None),
            "sha256": h.hexdigest()}


def training_info(tr: dict) -> dict:
    """読んだ調教の記録の数・期間・中身のハッシュ(馬・日付・時刻・種類・トレセン・f4 の有無。DB のファイルのハッシュではない:
    keiba_training.db は training_versions が毎日増えるので、ファイルのハッシュは counts と run で必ず変わる)。"""
    h = hashlib.sha256()
    n, lo, hi = 0, None, None
    for horse in sorted(tr):
        for d, t, kind, ce, _zf, _zl, has in tr[horse]:
            h.update(f"{horse}\t{d}\t{t}\t{kind}\t{ce}\t{int(has)}\n".encode())
            n += 1
            lo = d if lo is None or d < lo else lo
            hi = d if hi is None or d > hi else hi
    if hi is not None:
        check_end(hi)
    return {"records": n, "horses": len(tr), "min_date": lo, "max_date": hi, "sha256": h.hexdigest()}


# ---- T6 ---------------------------------------------------------------------------------------------------
def t6_at(recs: list, D: date, win: tuple[int, int] = WIN) -> int | None:
    """1 頭・1 レースの T6。窓は D−win[0]〜D−win[1](両端を含む)。窓がデータの無い期間にかかれば None(hx.all4_ok)。"""
    d0, d1 = D - timedelta(days=win[0]), D - timedelta(days=win[1])
    if not hx.all4_ok(d0, d1):
        return None
    return sum(1 for r in hx.window(recs, d0, d1) if r[6])


def build_rows(pop: list, tr: dict) -> list[dict]:
    """行(馬 × レース)ごとの T6(新しい窓・前の窓)。調教の表に無い馬は記録なし = 0 本(U8。落とさない・NULL にしない)。
    前の窓の値が hx.features の T6 と違う行があれば止まる(数え方が phase49 とずれていない事の確かめ)。"""
    rows, bad = [], 0
    for _rid, d, keys in pop:
        D = hx.day(d)
        for k in keys:
            recs = tr.get(k, [])
            f = hx.features(recs, D)
            old = t6_at(recs, D, OLD_WIN)
            bad += int(old != f["T6"])
            rows.append({"date": d, "year": d[:4], "seen": k in tr, "center": f["center"],
                         "T6": t6_at(recs, D, WIN), "T6_old": old})
    if bad:
        raise StopError(f"前の窓 {OLD_WINDOW_NAME} の T6 が h014_training_explore.features と違う行が {bad}(数え方がずれている)")
    return rows


def old_window_counts(rows: list[dict], pinfo: dict) -> dict:
    """前の窓 D−14〜D−1 での件数(phase49 の counts.json と同じ項目)。群は phase49 と同じ作り(hx.flags、年ごとの分位点)。"""
    fl = hx.flags([{"year": r["year"], "T6": r["T6_old"]} for r in rows], "T6")
    f7 = hx.flags([{"year": r["year"], "T7": None if r["T6_old"] is None else int(r["T6_old"] == 0)} for r in rows], "T7")
    return {"T6_rows": len(rows), "rows_by_year": pinfo["by_year"],
            "T6_non_null": sum(1 for r in rows if r["T6_old"] is not None),
            "T6_groups": {"good": sum(1 for f in fl if f is True), "bad": sum(1 for f in fl if f is False)},
            "T7_groups": {"good": sum(1 for f in f7 if f is True), "bad": sum(1 for f in f7 if f is False)}}   # 0 本の行と 1 本以上の行の数


# ---- 分布と a・b -------------------------------------------------------------------------------------------
def quantile_exact(v_sorted: list[int], num: int, den: int) -> Fraction:
    """線形補間の分位点(np.quantile の既定と同じ式)を分数で。float の誤差で切り上げ・切り捨てが割れないかの照らし用。"""
    k, r = divmod(num * (len(v_sorted) - 1), den)
    lo, hi = v_sorted[k], v_sorted[min(k + 1, len(v_sorted) - 1)]
    return Fraction(lo) + Fraction(r, den) * (hi - lo)


def fixed_ab(vals: list[int]) -> dict:
    """a = ceil(80 パーセンタイル)、b = floor(20 パーセンタイル)。np.quantile の値と分数の値で整数が割れる、または a > b でないときは
    a・b を空にして両方を書く(道具は決めない。手順の紙の問 3)。"""
    if not vals:
        return {"a": None, "b": None, "note": "行が無い"}
    v = sorted(int(x) for x in vals)
    q20, q80 = float(np.quantile(v, 0.2)), float(np.quantile(v, 0.8))
    e20, e80 = quantile_exact(v, 1, 5), quantile_exact(v, 4, 5)
    a_np, b_np, a_ex, b_ex = math.ceil(q80), math.floor(q20), math.ceil(e80), math.floor(e20)
    ok = (a_np, b_np) == (a_ex, b_ex) and a_ex > b_ex
    return {"q20": q20, "q80": q80, "q20_exact": str(e20), "q80_exact": str(e80),
            "a": a_ex if ok else None, "b": b_ex if ok else None,
            "a_np": a_np, "b_np": b_np, "a_exact": a_ex, "b_exact": b_ex, "np_and_exact_agree": (a_np, b_np) == (a_ex, b_ex),
            "a_gt_b": a_ex > b_ex}


def dist(vals: list[int], a: int | None, b: int | None, hist: bool = False) -> dict:
    if not vals:
        return {"n": 0}
    v = np.asarray(vals, dtype=np.int64)
    out = {"n": int(v.size), "q20": float(np.quantile(v, 0.2)), "q80": float(np.quantile(v, 0.8))}
    if a is not None and b is not None:
        out.update({"share_up": round(float((v >= a).mean()), 4), "share_low": round(float((v <= b).mean()), 4)})
    if hist:
        out["hist"] = {str(k): int(c) for k, c in sorted(Counter(int(x) for x in vals).items())}
    return out


# ---- counts と run -----------------------------------------------------------------------------------------
def load_prev() -> dict:
    """phase49 の counts.json から、前の窓の件数(一致を見る 5 項目)とファイルの識別。"""
    if not PREV_COUNTS.exists():
        raise StopError(f"前の窓の件数のファイルが無い: {PREV_COUNTS}")
    j = json.loads(PREV_COUNTS.read_text(encoding="utf-8"))
    return {"file": PREV_COUNTS.name, "sha256": sha_file(PREV_COUNTS), "commit": j.get("commit"),
            "counts": {"T6_rows": j["non_null"]["T6"]["rows"], "rows_by_year": {y: j["by_year"].get(y, 0) for y in YEARS},
                       "T6_non_null": j["non_null"]["T6"]["non_null"],
                       "T6_groups": {k: j["groups"]["T6"][k] for k in ("good", "bad")},
                       "T7_groups": {k: j["groups"]["T7"][k] for k in ("good", "bad")}}}


def collect(rebuild: bool = True) -> tuple[list[dict], dict, list]:
    """(行, 入力の記述, 母集団)。行には日付・年・調教の表にあるか・トレセン・T6(新しい窓・前の窓)だけが入る(成績の値は入らない)。"""
    pop = load_population(rebuild)
    pinfo = population_info(pop)
    log(f"レース {pinfo['races']}・行 {pinfo['rows']}({pinfo['min_date']}〜{pinfo['max_date']})")
    tr = load_training()
    tinfo = training_info(tr)
    log(f"調教の記録 {tinfo['records']}({tinfo['min_date']}〜{tinfo['max_date']})")
    return build_rows(pop, tr), {"population": pinfo, "training": tinfo}, pop


def run_counts() -> None:
    once_guard(COUNTS_JSON)
    prev = load_prev()
    if POP_CACHE.exists():
        raise StopError(f"{POP_CACHE.name} がある(counts の出力が無いのに母集団のファイルだけがある。消す前にユーザーに聞く)")
    rows, inputs, pop = collect()
    got = old_window_counts(rows, inputs["population"])
    if got != prev["counts"]:
        raise StopError(f"前の窓 {OLD_WINDOW_NAME} の件数が phase49 の {prev['file']} と一致しない(母集団か調教の表が phase49 の時と違う)。"
                        f"今 {got}・phase49 {prev['counts']}")
    save_population(pop)
    out = {"what": "H014-T6 の a・b の数え直しの counts(行数・期間・入力のハッシュ・前の窓の件数の一致。新しい窓の分布は出さない)",
           "made_at": datetime.now().isoformat(timespec="seconds"), "window": WINDOW_NAME, "years": list(YEARS),
           "period": [START, END], "deps_sha256": deps_sha(), "inputs": inputs, "rows": len(rows),
           "non_null": {WINDOW_NAME: sum(1 for r in rows if r["T6"] is not None), OLD_WINDOW_NAME: got["T6_non_null"]},
           "rows_horse_not_in_training": sum(1 for r in rows if not r["seen"]),
           "prev": prev, "old_window_counts": got, "old_window_matches_prev": True,
           "note": "母集団は db_window.load_window(END まで)+ h014_t6_forward.build_rows。前の窓の件数 5 項目が phase49 の counts.json と一致した(同じ行の証明ではない)。"
                   "未出現の馬は、読んだ期間(2019-01-01〜2024-12-31)の調教の表に 1 本も無い馬の行。"}
    sha = write_json(COUNTS_JSON, out)
    log(f"行 {len(rows)}・NULL でない行 {out['non_null']}・前の窓の件数は phase49 と一致")
    log(f"{COUNTS_JSON.name} sha256 {sha}")


def preflight(need_ledger: bool) -> tuple[dict, str, list[dict], dict]:
    """run の入口の守り(check と run で同じ物)。出力が無い・counts がある・(run だけ)台帳の印・道具と使うコードが counts の時と同じ・
    入力(母集団のファイル・調教の記録)のハッシュが counts の時と同じ。レースの DB は開かない(母集団のファイルが無ければ止まる)。"""
    once_guard(RUN_JSON)
    if not COUNTS_JSON.exists():
        raise StopError(f"{COUNTS_JSON.name} が無い(先に counts)")
    counts_sha = sha_file(COUNTS_JSON)
    if need_ledger:
        ledger_guard(LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else "", counts_sha)   # DB を開く前に見る
    cnt = json.loads(COUNTS_JSON.read_text(encoding="utf-8"))
    if cnt["deps_sha256"] != deps_sha():
        raise StopError("道具か使うコードが counts の時と違う")
    rows, inputs, _pop = collect(rebuild=False)
    if inputs != cnt["inputs"]:
        raise StopError("入力(母集団・調教の記録)が counts の時と違う")
    return cnt, counts_sha, rows, inputs


def run_check() -> None:
    """台帳に開始の行を書く直前に回す(何も書かない・分布は出さない)。通れば、同じ場で開始の行のコミット → run と続ける。"""
    _cnt, counts_sha, rows, _inputs = preflight(need_ledger=False)
    log(f"道具と入力は counts の時と同じ(行 {len(rows)})。台帳の開始の行に書く印: {LEDGER_MARK}={counts_sha}")


def run_main() -> None:
    cnt, counts_sha, rows, inputs = preflight(need_ledger=True)
    ok = [r for r in rows if r["T6"] is not None]
    vals = [r["T6"] for r in ok]
    ab = fixed_ab(vals)
    a, b = ab["a"], ab["b"]
    gap0, gap1 = hx.SLOPE_GAP[1], hx.SLOPE_GAP[2]
    old_vals = [r["T6_old"] for r in rows if r["T6_old"] is not None]
    ab_old = fixed_ab(old_vals)
    out = {"what": "H014-T6 の a・b の数え直し(窓 D−15〜D−2、Dev 2022〜2024、前の窓の件数 5 項目が phase49 と一致した母集団)。θ は計算し直していない",
           "made_at": datetime.now().isoformat(timespec="seconds"), "window": WINDOW_NAME, "years": list(YEARS), "period": [START, END],
           "counts_sha256": counts_sha, "deps_sha256": deps_sha(), "inputs": inputs,
           "rule": "a = ceil(np.quantile(T6, 0.8))、b = floor(np.quantile(T6, 0.2))。2022〜2024 の T6 が NULL でない行をまとめた分布",
           "rows": len(rows), "null_rows": len(rows) - len(ok),
           "rows_horse_not_in_training_non_null": sum(1 for r in ok if not r["seen"]),
           "pooled": {**ab, **dist(vals, a, b, hist=True)},
           "by_year": {y: dist([r["T6"] for r in ok if r["year"] == y], a, b) for y in YEARS},
           "by_year_center": {y: {nm: dist([r["T6"] for r in ok if r["year"] == y and r["center"] == ce], a, b)
                                  for ce, nm in CENTER_NAMES.items()} for y in YEARS},
           "miho_slope_gap": {"gap": [gap0, gap1],
                              "before": dist([r["T6"] for r in ok if r["date"] < gap0], a, b, hist=True),
                              "after": dist([r["T6"] for r in ok if r["date"] > gap1], a, b, hist=True)},
           "old_window": {"window": OLD_WINDOW_NAME, **ab_old, **dist(old_vals, ab_old["a"], ab_old["b"], hist=True),
                          "counts_matched_phase49": cnt["old_window_counts"]},
           "note": "トレセンは hx.horse_center(D−90〜D−1 の記録の多い方)で、記述だけに使う。"
                   "a・b が空のときは、np.quantile と分数の値で整数が割れたか a > b でない(道具は決めない)。"}
    sha = write_json(RUN_JSON, out)
    log(f"a {a}・b {b}(80 パーセンタイル {ab.get('q80')}・20 パーセンタイル {ab.get('q20')}、行 {len(vals)})")
    log(f"{RUN_JSON.name} sha256 {sha}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=("counts", "check", "run"))
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):          # 端末の文字コードで出せない字があっても、数えの途中で落ちないように
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    try:
        {"counts": run_counts, "check": run_check, "run": run_main}[a.stage]()
    except StopError as exc:
        print(f"止めた: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
