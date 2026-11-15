"""高知・兵庫(園田・姫路)の所属の馬は市場の見込みより走るか(2026-11-15、ユーザーの問い。記述・α なし)。

結果を読む前に固定した物(この docstring を書いてから --run を 1 回):
- 期間: 地方 2023-10-01〜2026-06-30(db_window_nar を通す。取り置き 2026-07〜09・前向きは読まない)。帯広を除く。
- 物差し: phase52 の市場(ha.market、推定 2023-10〜2025-06 = NAR_FIT)。地方モデルの出力は使わない。
- 所属は entries.affiliation(走った時点の値。兵庫 = 園田と姫路をまとめた所属で分けられない)。
- 主 4 本:
  M1 移籍_高知: 直前の地方の所属が高知で、今は別の地方の所属。移ってから 1〜3 走目。対照 = 高知・兵庫以外の地方から移った馬の 1〜3 走目。
  M2 移籍_兵庫: 同じく兵庫から。
  M3 交流_高知: 所属が 2 種類以上で、高知の馬が 1 頭以上いるレース。高知の馬 vs 同じレースの他の所属の馬。
  M4 交流_兵庫: 同じく兵庫。
- 条件(M1・M2 だけ。条件の中で 対象 − 対照 を出し、条件の外と並べる = 差の差で読む):
  馬場 良 / 稍重 / 重・不良、枠 内(出走馬の馬番の順位が下から 1/3 以内)/ 中 / 外(上から 1/3 以内)、
  何走目 1 / 2〜3、人気 1〜3 / 4〜5 / 6 以下、移った先 南関東(浦和・船橋・大井・川崎)/ それ以外。
- 条件(M3・M4 だけ): 地元(その所属の場)/ 遠征、中央の馬あり / 地方だけ。
- 試した本数 n = 4 + 13 × 2 + 4 × 2 = 38(この全部を出す。良く見える物だけを選ばない)。
- 量: matched_diff(見込みの十分位で重みづけた 対象 − 対照。3着内の超過・単勝の超過・単勝と複勝の回収率)、開催日ブロックの 95% 区間、
  馬ごとのブロック(3着内の超過)、対象だけの 実際 − 見込み(3着内)。主 4 本は年ごとの向きと、市場の推定期間の外(2025-07〜2026-06)の値も。
- 使い方: uv run python reports/nar_origin_2026-11-15_logs/nar_origin.py --run(nar_origin.json があれば止まる)
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as p83  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402

OUT = Path(__file__).resolve().parent / "nar_origin.json"
PERIOD = ("2023-10-01", "2026-06-30")
NAR_FIT = ("2023-10-01", "2025-06-30")
OUTSIDE_FIT = ("2025-07-01", "2026-06-30")
REGION = {"30": "北海道", "35": "岩手", "36": "岩手", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎",
          "46": "金沢", "47": "笠松", "48": "愛知", "50": "兵庫", "51": "兵庫", "54": "高知", "55": "佐賀", "65": "ばんえい"}
JRA = {"栗東", "美浦"}
MINAMI = {"浦和", "船橋", "大井", "川崎"}
SRC = ("高知", "兵庫")
HEAVY = ("重", "不良")
N_BOOT, N_HORSE = 4000, 1000


def going_band(cond: str | None) -> str | None:
    if cond == "良":
        return "良"
    if cond == "稍重":
        return "稍重"
    if cond in HEAVY:
        return "重・不良"
    return None


def post_band(rank: int, n: int) -> str:
    """rank は出走馬の中の馬番の順位(1 = 一番内)。"""
    if rank <= n / 3:
        return "内"
    if rank > n * 2 / 3:
        return "外"
    return "中"


def transfer_state(rows) -> dict:
    """rows: (date, race_id, track_code, horse_id, affiliation) を日付順。→ (race_id, horse_id) → (移った元, 何走目)。
    直前の地方の所属(None・中央は飛ばす)と違う地方の所属で走ったら移籍。何走目は移ってからの走の数(新馬なども数える)。"""
    prev, since, out = {}, {}, {}
    for d, rid, tc, hid, aff in rows:
        if not aff or aff in JRA:
            continue
        p = prev.get(hid)
        if p is not None and p != aff:
            since[hid] = (p, 0)
        if hid in since:
            src, k = since[hid]
            since[hid] = (src, k + 1)
            out[(rid, hid)] = (src, k + 1)
        prev[hid] = aff
    return out


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def build():
    conn = load_window_nar(*PERIOD)
    raw = conn.execute(
        "select r.date, r.race_id, r.track_code, e.horse_id, e.affiliation from entries e join races r using(race_id) "
        "where e.win_odds is not null and e.horse_id is not null and r.track_code != '65' order by r.date, r.race_id").fetchall()
    aff = {(rid, hid): a for d, rid, tc, hid, a in raw}
    trans = transfer_state(raw)
    race_aff = defaultdict(set)
    for d, rid, tc, hid, a in raw:
        if a:
            race_aff[rid].add(a)
    races = [r for r in ha.load_races(conn, end=PERIOD[1]) if r.track != "65"]
    max_date = max(r.date for r in races)
    mk = ha.market(races, fit_period=NAR_FIT)
    ents = {}
    for r in races:
        nums = sorted(x.number for x in r.runners)
        rank = {n: i + 1 for i, n in enumerate(nums)}
        for x in r.runners:
            ents[(r.race_id, x.horse_id)] = {"post": post_band(rank[x.number], len(nums))}
    conn.close()
    return races, mk, aff, trans, race_aff, ents, max_date


def flag_fns(aff, trans, race_aff, ents) -> dict:
    def m_trans(src):
        def f(r, x, e, s, p):
            t = trans.get((r.race_id, x.horse_id))
            if t is None or t[1] > 3:
                return None
            if t[0] == src:
                return True
            if t[0] in SRC:
                return None
            return False
        return f

    def m_kouryu(src):
        def f(r, x, e, s, p):
            ra = race_aff.get(r.race_id, set())
            if len(ra) < 2 or src not in ra:
                return None
            a = aff.get((r.race_id, x.horse_id))
            if a is None:
                return None
            return a == src
        return f

    def cond(base, test):
        def f(r, x, e, s, p):
            v = base(r, x, e, s, p)
            if v is None or not test(r, x, e, s, p):
                return None
            return v
        return f

    fns = {}
    for src in SRC:
        b = m_trans(src)
        name = f"M_移籍_{src}"
        fns[name] = b
        for g in ("良", "稍重", "重・不良"):
            fns[f"{name}|馬場 {g}"] = cond(b, lambda r, x, e, s, p, g=g: going_band(r.condition) == g)
        for pb in ("内", "中", "外"):
            fns[f"{name}|枠 {pb}"] = cond(b, lambda r, x, e, s, p, pb=pb: ents[(r.race_id, x.horse_id)]["post"] == pb)
        fns[f"{name}|1 走目"] = cond(b, lambda r, x, e, s, p: trans[(r.race_id, x.horse_id)][1] == 1)
        fns[f"{name}|2〜3 走目"] = cond(b, lambda r, x, e, s, p: trans[(r.race_id, x.horse_id)][1] >= 2)
        for lo, hi, lab in ((1, 3, "1〜3"), (4, 5, "4〜5"), (6, 99, "6以下")):
            fns[f"{name}|人気 {lab}"] = cond(b, lambda r, x, e, s, p, lo=lo, hi=hi: lo <= p <= hi)
        fns[f"{name}|先 南関東"] = cond(b, lambda r, x, e, s, p: aff.get((r.race_id, x.horse_id)) in MINAMI)
        fns[f"{name}|先 南関東以外"] = cond(b, lambda r, x, e, s, p: aff.get((r.race_id, x.horse_id)) not in MINAMI)
    for src in SRC:
        b = m_kouryu(src)
        name = f"M_交流_{src}"
        fns[name] = b
        fns[f"{name}|地元"] = cond(b, lambda r, x, e, s, p, src=src: REGION.get(r.track) == src)
        fns[f"{name}|遠征"] = cond(b, lambda r, x, e, s, p, src=src: REGION.get(r.track) != src)
        fns[f"{name}|中央の馬あり"] = cond(b, lambda r, x, e, s, p: bool(race_aff.get(r.race_id, set()) & JRA))
        fns[f"{name}|地方だけ"] = cond(b, lambda r, x, e, s, p: not (race_aff.get(r.race_id, set()) & JRA))
    return fns


def summarize(rows, h, deciles, main: bool) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    md = ha.matched_diff(rows, h, deciles, rng(), N_BOOT)
    if md.get("n", 0) == 0:
        return {"n": 0}
    out = {"matched": md,
           "flag_excess_top3": p83.flag_excess(rows, h, rng(), N_BOOT),
           "matched_horse_block_top3": ha.matched_diff(rows, h, deciles, rng(), N_HORSE, cluster="horse").get("excess_top3")}
    if main:
        out["by_year"] = {}
        for y in sorted({rw.flags["year"] for rw in rows if rw.flags.get(h)}):
            sub = [rw for rw in rows if rw.flags["year"] == y]
            m = ha.matched_diff(sub, h, deciles, rng(), 200)
            out["by_year"][y] = {"n": m.get("n", 0), "diff_top3": (m.get("excess_top3") or {}).get("diff")}
        sub = [rw for rw in rows if OUTSIDE_FIT[0] <= rw.date <= OUTSIDE_FIT[1]]
        m = ha.matched_diff(sub, h, deciles, rng(), 1000)
        out["outside_fit"] = {"n": m.get("n", 0), "excess_top3": m.get("excess_top3")}
    return out


def run() -> dict:
    if OUT.exists():
        raise SystemExit("nar_origin.json がある(1 回だけ)")
    t0 = time.time()
    races, mk, aff, trans, race_aff, ents, max_date = build()
    fns = flag_fns(aff, trans, race_aff, ents)
    rows = p83.make_rows(races, PERIOD, ents, None, fns)
    deciles = np.quantile([rw.exp3 for rw in rows], np.linspace(0.1, 0.9, 9))
    res = {h: summarize(rows, h, deciles, main="|" not in h) for h in fns}
    out = {"commit": head(), "period": PERIOD, "market_fit": NAR_FIT, "max_date_read": max_date, "n_rows": len(rows),
           "n_tried": len(fns), "market": mk, "results": res, "elapsed_sec": round(time.time() - t0, 1),
           "note": "記述(α なし)。開発で何度も使った窓の上の読みで、確認ではない。単位は割合(0.01 = 1pt)、回収率は 1.0 = 100%"}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    if "--run" in sys.argv:
        o = run()
        print("ok", OUT, o["n_tried"], o["elapsed_sec"])
    else:
        print(__doc__)
