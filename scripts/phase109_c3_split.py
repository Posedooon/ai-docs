"""phase109 C3(上がり好走 = H103)の差を、年齢・クラスと「レースの中で札が付く割合」で分ける。読み取りのみ・1 回だけ。

- きっかけ: ユーザー 2026-11-21「2歳馬では上がり好走の札が出てしまう率が高い。意味がない可能性」→「先に過去で数えてから決める」。
- 期間・市場・前走・判定は phase109 のまま(中央 2021〜2024、地方 2024-01〜2026-06 のダート)。新しい期間は読まない。
  load_jra・load_nar・check_dates・check_repro は phase109 の物をそのまま呼ぶ。
- 量: 3着内の「実際 − オッズの見込み」の、C3 が当てはまる馬 − 対照(前走 3着内で上がり 4 位以下)。十分位は地域の全行(phase109 と同じ)。
- 分け方と読み方は台帳(oos_ledger 6 章)の開始の行に、結果の前に書く。探索(A2)で、確認ではない。
- 使い方: pythonw scripts/phase109_c3_split.py --run(reports/phase109_logs/c3_split.json があれば止まる)
  DB の書き手が動いている間は始めない(journal のファイルと空きメモリを見て、90 分まで待つ)。
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import sys
import time
import traceback
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

LOGS = ROOT / "reports" / "phase109_logs"
OUT = LOGS / "c3_split.json"
COUNTS = LOGS / "c3_split.counts.json"
REF = LOGS / "explore.json"
LOG = ROOT / "logs" / "phase109_c3_split.log"
H = "C3"
AGE_JRA = ("2歳 新馬", "2歳 未勝利", "2歳 1勝クラス・オープン", "2歳以外")
AGE_NAR = ("2歳戦", "2歳以外")
SHARE = ("4割未満", "4〜5割", "5割以上")
MIN_N = 300  # 当てはまる馬・対照のどちらかがこれ未満の群は「数が足りない」として読まない(開始の行に固定)
WAIT_SEC, WAIT_MAX = 60, 90  # 書き手が動いていたら 60 秒おきに 90 回まで待つ
MIN_FREE_GB = 3.0
DBS = ("keiba.db", "keiba_hist.db", "keiba_nar.db")


# ---- 分け方(テストあり。結果の列は使わない) ---------------------------------------------------
def is_two(conditions: str | None, name: str | None) -> bool:
    """2歳戦か(条件かレース名に「2歳」。全角は NFKC でそろえる)。"""
    return "2歳" in unicodedata.normalize("NFKC", f"{conditions or ''} {name or ''}")


def age_cell(conditions: str | None, name: str | None, jra: bool) -> str:
    if not is_two(conditions, name):
        return "2歳以外"
    if not jra:
        return "2歳戦"
    from h003_content_check import class_of_fixed
    c = class_of_fixed(conditions, name)
    return "2歳 新馬" if c == "新馬" else "2歳 未勝利" if c == "未勝利" else "2歳 1勝クラス・オープン"


def share_band(tagged: int, runners: int) -> str:
    """レースの中で C3 が当てはまる馬の割合の帯。境目は対策の線と同じ(4割以上・半分以上)。整数で比べる。"""
    if tagged * 10 < runners * 4:
        return SHARE[0]
    return SHARE[1] if tagged * 2 < runners else SHARE[2]


def split_rows(rows, meta: dict, jra: bool) -> tuple[dict, dict, int]:
    """行を 年齢の群・割合の群 に分ける。meta = {race_id: (conditions, race_name)}。戻り値の 3 つ目は meta に無いレースの行数。"""
    per = defaultdict(lambda: [0, 0])
    for rw in rows:
        per[rw.race_id][0] += bool(rw.flags.get(H))
        per[rw.race_id][1] += 1
    age, share, unknown = defaultdict(list), defaultdict(list), 0
    for rw in rows:
        if rw.race_id in meta:
            age[age_cell(*meta[rw.race_id], jra)].append(rw)
        else:
            unknown += 1
        share[share_band(*per[rw.race_id])].append(rw)
    return dict(age), dict(share), unknown


def reading(md: dict) -> str:
    """読み方(開始の行に固定): 数が足りない / 残っている(95% の幅の下 > 0)/ 逆向き(上 < 0)/ 残っているとは確認できない。"""
    e = md.get("excess_top3")
    if not e or md.get("n", 0) < MIN_N or md.get("n_control", 0) < MIN_N:
        return "数が足りない"
    lo, hi = e["ci95"]
    return "残っている" if lo > 0 else "逆向き" if hi < 0 else "残っているとは確認できない"


# ---- 守り -------------------------------------------------------------------------------------
def free_gb() -> float:
    class _M(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (k, ctypes.c_ulonglong) for k in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
    m = _M()
    m.dwLength = ctypes.sizeof(_M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2 ** 30


def busy() -> list[str]:
    """始めない理由(書き手の journal がある・空きメモリが足りない)。空なら始めてよい。"""
    why = [f"{d} に書き込み中" for d in DBS if (ROOT / f"{d}-journal").exists()]
    g = free_gb()
    return why + ([f"空きメモリ {g:.1f} GB"] if g < MIN_FREE_GB else [])


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---- 数える -----------------------------------------------------------------------------------
def cell_counts(rs) -> dict:
    c = Counter(rw.flags.get(H) for rw in rs)
    return {"races": len({rw.race_id for rw in rs}), "rows": len(rs), "true": c[True], "false": c[False]}


def cell_result(rs, deciles, ha, le, ml, np) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731  phase109 と同じ種
    md = ha.matched_diff(rs, H, deciles, rng(), le.N_BOOT)
    out = {"n": md.get("n", 0), "n_control": sum(1 for rw in rs if rw.flags.get(H) is False), "excess_top3": md.get("excess_top3"),
           "expected_top3": md.get("expected_top3"), "actual_top3": md.get("actual_top3")}
    ctl = [rw for rw in rs if rw.flags.get(H) is False]
    out["flag_only(記述)"] = le.flag_excess(rs, H, rng(), le.N_BOOT)  # 札の馬だけの 実際 − 見込み
    out["control_only(記述)"] = (ml.block_mean_ci(np.array([float(rw.top3) - rw.exp3 for rw in ctl]), [rw.date for rw in ctl], rng(), le.N_BOOT)
                              if ctl else {"n": 0})
    out["reading"] = reading(out)
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("c3_split.json がある(1 回だけ)")
    for i in range(WAIT_MAX + 1):
        why = busy()
        if not why:
            break
        log(f"待ち {i}: {'・'.join(why)}")
        if i == WAIT_MAX:
            raise SystemExit("書き手が止まらないので始めなかった")
        time.sleep(WAIT_SEC)
    import numpy as np

    import horse_aptitude as ha
    import market_lore_check as ml
    import phase83_lore_explore as le
    import phase86_formation_market as p86
    import phase87_front_bias as p87
    import phase109_prev_decompose as p109
    t0 = time.time()
    ref = json.loads(REF.read_text(encoding="utf-8"))
    regs = {"jra": p109.load_jra(), "nar": p109.load_nar()}
    jra, nar = regs["jra"], regs["nar"]
    loaded = {"jra_days": jra["max_date"], "jra_rows": max(rw.date for rw in jra["rows"]),
              "nar_days": nar["max_date"], "nar_rows": max(rw.date for rw in nar["rows"]), "nar_jra_runs": nar["jra_runs_max_date"]}
    p109.check_dates(loaded, {"jra_days": p87.JRA_PERIOD[1], "jra_rows": p87.JRA_PERIOD[1], "nar_days": p86.PERIOD[1],
                              "nar_rows": p86.PERIOD[1], "nar_jra_runs": p86.PERIOD[1]})
    cj, cn = p109.counts(jra), p109.counts(nar)
    p109.check_repro(cj, cn)
    # レースの条件と名前(年齢・クラスの分け)。中央は materialize と同じ 2 つの DB、地方は keiba_nar.db。races の表だけを読む
    import sqlite3
    meta = {"jra": {}, "nar": {}}
    for reg, dbs, period in (("jra", ("keiba_hist.db", "keiba.db"), p87.JRA_PERIOD), ("nar", ("keiba_nar.db",), p86.PERIOD)):
        for db in dbs:
            c = sqlite3.connect(f"file:{(ROOT / db).as_posix()}?mode=ro", uri=True, timeout=30)
            for rid, cond, name in c.execute("SELECT race_id, conditions, race_name FROM races WHERE date BETWEEN ? AND ?", period):
                meta[reg].setdefault(rid, (cond, name))
            c.close()
    counts, cells, deciles = {}, {}, {}
    for reg, got in (("jra", cj), ("nar", cn)):
        rows = regs[reg]["rows"]
        want = ref["counts"][reg][H]
        if (got[H]["true"], got[H]["false"]) != (want["true"], want["false"]):
            raise SystemExit(f"{reg}: C3 の件数が explore.json と一致しない: {got[H]} != {want}")
        deciles[reg] = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
        d0 = ha.matched_diff(rows, H, deciles[reg], np.random.default_rng(0), le.N_SENS)["excess_top3"]["diff"]
        d_ref = ref["results"][reg][H]["matched"]["excess_top3"]["diff"]
        if abs(d0 - d_ref) > 1e-9:
            raise SystemExit(f"{reg}: 全体の差が explore.json と一致しない: {d0} != {d_ref}")
        age, share, unknown = split_rows(rows, meta[reg], reg == "jra")
        for name, grp in (("age", age), ("share", share)):
            if sum(len(v) for v in grp.values()) + (unknown if name == "age" else 0) != len(rows):
                raise SystemExit(f"{reg}: {name} の群の合計が全体と一致しない")
        cells[reg] = {"age": age, "share": share}
        counts[reg] = {"all": cell_counts(rows), "meta_unknown_rows": unknown, "overall_diff": d0,
                       "age": {k: cell_counts(v) for k, v in age.items()}, "share": {k: cell_counts(v) for k, v in share.items()}}
    COUNTS.write_text(json.dumps({"loaded": loaded, "counts": counts}, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    log("件数の一致まで済み。結果を数える")
    results = {reg: {name: {k: cell_result(v, deciles[reg], ha, le, ml, np) for k, v in grp.items()} for name, grp in cells[reg].items()}
               for reg in cells}
    out = {"commit": ml.git_head(), "tool_sha256": sha(Path(__file__)), "ref_sha256": sha(REF),
           "jra_period": p87.JRA_PERIOD, "nar_period": p86.PERIOD, "loaded": loaded, "counts": counts, "results": results,
           "min_n": MIN_N, "n_boot": le.N_BOOT,
           "note": "探索(A2、開発の再使用)。単位は割合(0.01 = 1pt)。十分位は地域の全行。区間は開催日ブロックの 95%。確認ではない",
           "elapsed_sec": round(time.time() - t0, 1)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        import no_window
        no_window.install()
        if sys.stdout is None or sys.stderr is None:  # pythonw には出力先が無い。読み込みの部品が print しても止まらないようにログへ流す
            LOG.parent.mkdir(parents=True, exist_ok=True)
            _f = LOG.open("a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or _f
            sys.stderr = sys.stderr or _f
        log("始め")
        try:
            run()
            log(f"終わり ok {OUT.name} sha256 {sha(OUT)}")
        except BaseException as ex:  # noqa: BLE001  窓が無いので、止まった理由をログに残す
            log(f"止まった: {ex!r}\n{traceback.format_exc()}")
            raise
    else:
        print(__doc__)
