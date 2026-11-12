"""phase274 v1.1 中央を 2012〜2019 年まで広げる(設計 reports/phase274_trainer_jockey_design.md 5 章)。

集計は phase274_trainer_jockey.analyze をそのまま呼ぶ(元の道具は書き換えない)。足すのは keiba_jv_hist.db の読み込みとブロックのまとめ。
  ブロック 1: 2012〜14 年で選ぶ → 2015〜16 年で見る / ブロック 2: 2015〜17 年で選ぶ → 2018〜19 年で見る
  ブロック 3: 1 回目の run.json(2020〜22 年 → 2023〜24 年。結果は見た物なので副)
主 = 新しい 2 つのまとめ。見出しの数 = 組の全体の「+ の組 − − の組」(後半の 3着内の超過の差)。

使い方:
  uv run python scripts/phase274_wide.py counts   # 着順・オッズの値・払戻の金額を読まない件数(run と同じ数え方)
  uv run python scripts/phase274_wide.py run      # 1 回だけ(wide_run.json があれば止まる)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase274_trainer_jockey as p  # noqa: E402
from phase214_sale_price import JST, MIN_RUNNERS, NOT_STARTED, P37_MARKET, VALID_FINISH, _ro, market_probs, ranks_of  # noqa: E402

THIS = Path(__file__).resolve()
DEPS = ("scripts/phase274_trainer_jockey.py", "scripts/phase214_sale_price.py", "scripts/nar_jockey_track.py",
        "scripts/db_window_nar.py", "scripts/db_window.py")
HIST_DB = ROOT / "keiba_jv_hist.db"
COUNTS, OUT, PAIRS, TABLES_MD = p.LOGS / "wide_counts.json", p.LOGS / "wide_run.json", p.LOGS / "wide_pairs.json", p.LOGS / "wide_tables.md"
BLOCKS = (("b1", "2012-01-01", "2015-01-01", "2016-12-31"), ("b2", "2015-01-01", "2018-01-01", "2019-12-31"))
NEW, ALL = ("b1", "b2"), ("b1", "b2", "b3")
NAMES = {"b1": "ブロック 1(2012〜14 → 2015〜16)", "b2": "ブロック 2(2015〜17 → 2018〜19)", "new": "新しい 2 つ",
         "b3": "1 回目(2020〜22 → 2023〜24)", "all": "3 つ全部"}
FLAT = "r.kind NOT IN ('A', 'B') AND r.is_jump = 0 AND r.surface IN ('芝', 'ダート')"

# (キー, 表の名前, 種類, 群への道, 量)。種類 g = 群の値(騎乗数の重み)、d = ブロックごとに出る差(分散の逆数の重み)
SPEC = (
    ("look1_plus", "1 組の全体 +", "g", ("look1", "plus"), "ex3"),
    ("look1_minus", "1 組の全体 −", "g", ("look1", "minus"), "ex3"),
    ("look1_plus_win", "1 + 勝ちの超過", "g", ("look1", "plus"), "exw"),
    ("look1_minus_win", "1 − 勝ちの超過", "g", ("look1", "minus"), "exw"),
    ("look1_plus_place_roi", "1 + 複勝の回収率の差", "g", ("look1", "plus"), "place_roi_diff"),
    ("look1_minus_place_roi", "1 − 複勝の回収率の差", "g", ("look1", "minus"), "place_roi_diff"),
    ("look1_plus_win_roi", "1 + 単勝の回収率の差", "g", ("look1", "plus"), "win_roi_diff"),
    ("look1_minus_win_roi", "1 − 単勝の回収率の差", "g", ("look1", "minus"), "win_roi_diff"),
    ("look2_plus", "2 上乗せ +(超過)", "g", ("look2", "plus"), "ex3"),
    ("look2_minus", "2 上乗せ −(超過)", "g", ("look2", "minus"), "ex3"),
    ("look2_plus_lift", "2 上乗せ +(後半の上乗せ)", "g", ("look2", "plus"), "lift2"),
    ("look2_minus_lift", "2 上乗せ −(後半の上乗せ)", "g", ("look2", "minus"), "lift2"),
    ("look3_plus_switch", "3 + 乗り替わり", "g", ("look3", "plus", "switch"), "ex3"),
    ("look3_plus_same", "3 + 継続", "g", ("look3", "plus", "same"), "ex3"),
    ("look3_plus_diff", "3 + 乗り替わり − 継続", "d", ("look3", "plus", "switch_minus_same"), None),
    ("look3_minus_switch", "3 − 乗り替わり", "g", ("look3", "minus", "switch"), "ex3"),
    ("look3_minus_same", "3 − 継続", "g", ("look3", "minus", "same"), "ex3"),
    ("look3_minus_diff", "3 − 乗り替わり − 継続", "d", ("look3", "minus", "switch_minus_same"), None),
    ("look4_flat_plus", "4 平場 +", "g", ("look4", "flat", "plus"), "ex3"),
    ("look4_flat_minus", "4 平場 −(名指し。1 回目 +1.8)", "g", ("look4", "flat", "minus"), "ex3"),
    ("look4_special_plus", "4 特別以上 +", "g", ("look4", "special", "plus"), "ex3"),
    ("look4_special_minus", "4 特別以上 −", "g", ("look4", "special", "minus"), "ex3"),
    ("look5_plus_low", "5 + たまに使う(15% 未満)", "g", ("look5", "plus", "low"), "ex3"),
    ("look5_plus_high", "5 + よく使う(15% 以上)", "g", ("look5", "plus", "high"), "ex3"),
    ("look5_minus_low", "5 − たまに使う", "g", ("look5", "minus", "low"), "ex3"),
    ("look5_minus_high", "5 − よく使う", "g", ("look5", "minus", "high"), "ex3"),
    ("look6_plus", "6 生の複勝率の上位(名指し。1 回目 −1.8)", "g", ("look6", "plus"), "ex3"),
    ("look6_minus", "6 生の複勝率の下位", "g", ("look6", "minus"), "ex3"),
    ("look6_plus_place_roi", "6 上位 複勝の回収率の差", "g", ("look6", "plus"), "place_roi_diff"),
    ("look6_plus_win_roi", "6 上位 単勝の回収率の差", "g", ("look6", "plus"), "win_roi_diff"),
)


# ---- 読み込み(keiba_jv_hist.db。日付は SQL で絞る) ---------------------------------------------------------

def load_block(db: Path, d0: str, split: str, d1: str, results: bool):
    """中央の平地(地方 A・B と障害を除く)の d0〜d1。results=False は着順・オッズの値・払戻の金額を読まない(オッズは有無だけ)。

    出走馬 = 取消・除外でなく単勝オッズのある馬。5 頭以上のレースだけ。戻りは (Rides か件数の行, 出どころと守りの数)。
    """
    conn = _ro(db)
    par = (d0, d1)
    races = {rid: (d, "flat" if not (g or "").strip() else "special") for rid, d, g in conn.execute(
        f"SELECT r.race_id, r.date, r.grade FROM races r WHERE r.date BETWEEN ? AND ? AND {FLAT}", par).fetchall()}
    sel = "u.finish, u.win_odds" if results else "NULL, (u.win_odds IS NOT NULL AND u.win_odds > 0)"
    runs = conn.execute(
        f"SELECT u.race_id, u.horse_number, u.horse_id, u.jockey_code, u.jockey_name, u.trainer_name, u.trainer_code, u.abnormal, {sel} "
        f"FROM runs u JOIN races r ON r.race_id = u.race_id WHERE r.date BETWEEN ? AND ? AND {FLAT}", par).fetchall()
    pay_from = f"FROM payouts q JOIN races r ON r.race_id = q.race_id WHERE r.date BETWEEN ? AND ? AND {FLAT} AND q.bet_type IN ('単勝', '複勝')"
    pays: dict[str, dict] = defaultdict(lambda: {"単勝": {}, "複勝": {}})
    dup = conn.execute(f"SELECT count(*) FROM (SELECT q.race_id, q.bet_type, q.combination {pay_from} "
                       "GROUP BY 1, 2, 3 HAVING count(*) > 1)", par).fetchone()[0]
    both = conn.execute(f"SELECT count(*) FROM (SELECT q.race_id {pay_from} GROUP BY 1 HAVING count(DISTINCT q.bet_type) = 2)", par).fetchone()[0]
    if results:
        for rid, bt, comb, yen in conn.execute(f"SELECT q.race_id, q.bet_type, q.combination, q.payout_yen {pay_from}", par).fetchall():
            if rid in races and str(comb).strip().isdigit():
                pays[rid][bt][int(comb)] = int(yen or 0)
    conn.close()
    dates = [d for d, _ in races.values()]
    if dates and (min(dates) < d0 or max(dates) > d1):
        raise SystemExit(f"窓の外の日付を読んだ({min(dates)}〜{max(dates)})")
    by_race: dict[str, list] = defaultdict(list)
    no_odds = 0
    for e in runs:
        if e[0] not in races or e[1] is None or e[7] in NOT_STARTED:
            continue
        if not (e[9] and e[9] > 0):
            no_odds += 1  # 取消・除外でないのに単勝オッズが無い馬(出走馬に数えない)
            continue
        by_race[e[0]].append(e)
    src = {"db": Path(db).name, "window": [d0, d1], "split": split, "races": len(races),
           "races_used": sum(1 for v in by_race.values() if len(v) >= MIN_RUNNERS), "max_date": max(dates) if dates else None,
           "starters_without_odds": no_odds, "payout_duplicates": int(dup), "races_with_win_and_place_rows": int(both)}
    if not results:
        return [(races[rid][0], str(e[6] or "").strip(), str(e[3] or "").strip(), races[rid][1], split)
                for rid, v in by_race.items() if len(v) >= MIN_RUNNERS for e in v], src
    if dup:
        raise SystemExit(f"払戻に同じ組み合わせの行が {dup} 組ある(版の重なり)。数える前に読み込みを直す")
    fixed = json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"]
    jn, tn = defaultdict(Counter), defaultdict(Counter)
    rows = []
    for rid in sorted(by_race, key=lambda x: (races[x][0], x)):
        v = by_race[rid]
        if len(v) < MIN_RUNNERS:
            continue
        d, klass = races[rid]
        odds = {int(e[1]): float(e[9]) for e in v}
        mk, rk = market_probs(odds, fixed), ranks_of(odds)
        has = bool(pays[rid]["単勝"]) and bool(pays[rid]["複勝"])
        for e in v:
            num, tcode, jid = int(e[1]), str(e[6] or "").strip(), str(e[3] or "").strip()
            if not tcode or not jid:
                continue
            f = e[8] if (e[7] in VALID_FINISH and e[8] and e[8] > 0) else None
            _, ew, e3 = mk[num]
            jn[jid][p.clean_name((e[4] or "").strip())] += 1
            tn[tcode][(e[5] or "").strip()] += 1
            rows.append((d, int(d >= split), rid, e[2] or "", tcode, jid, p.band_of(rk[num]), klass, e3, ew,
                         float(f is not None and f <= 3), float(f == 1),
                         pays[rid]["単勝"].get(num, 0) / 100.0 if has else np.nan, pays[rid]["複勝"].get(num, 0) / 100.0 if has else np.nan))
    src["market"] = "M-a(phase37 dev の固定の係数)"
    return p._to_rides(rows, {**p._names(jn, "J:"), **p._names(tn, "T:")}), src


# ---- まとめ(ブロックの値を合わせる) -----------------------------------------------------------------------

def se_of(c: dict) -> float:
    return float(c["se"]) if "se" in c else (c["ci95"][1] - c["ci95"][0]) / 3.92


def _packed(v: float, se: float, **extra) -> dict:
    return {"v": round(v, 3), "ci95": [round(v - 1.96 * se, 3), round(v + 1.96 * se, 3)], "se": round(se, 4), **extra}


def pool_by_rides(cells: list) -> dict | None:
    """群の値のまとめ: 騎乗数の重み。SE は各ブロックの区間の幅 ÷ 3.92(ブロックは独立とみなす)。"""
    cells = [c for c in cells if c and c.get("n")]
    if not cells:
        return None
    n = np.array([c["n"] for c in cells], dtype=float)
    v = np.array([c["v"] for c in cells])
    se = np.array([se_of(c) for c in cells])
    return _packed(float((n * v).sum() / n.sum()), float(np.sqrt((n ** 2 * se ** 2).sum()) / n.sum()), n=int(n.sum()), blocks=len(cells))


def pool_by_precision(cells: list) -> dict | None:
    """ブロックごとに出る差のまとめ: 分散の逆数の重み。"""
    cells = [c for c in cells if c and se_of(c) > 0]
    if not cells:
        return None
    w = np.array([1.0 / se_of(c) ** 2 for c in cells])
    v = np.array([c["v"] for c in cells])
    return _packed(float((w * v).sum() / w.sum()), float(1.0 / np.sqrt(w.sum())), blocks=len(cells))


def difference(a: dict | None, b: dict | None) -> dict | None:
    """a − b。SE は 2 つの SE の 2 乗和の平方根(独立とみなす)。"""
    if not a or not b:
        return None
    return _packed(a["v"] - b["v"], float(np.hypot(se_of(a), se_of(b))))


def cell(body: dict, kind: str, path: tuple, key: str | None) -> dict | None:
    g = body
    for k in path:
        g = g.get(k) if isinstance(g, dict) else None
    if not isinstance(g, dict):
        return None
    if kind == "d":
        return {"v": g["v"], "ci95": g["ci95"]} if "v" in g else None
    if not g.get("n") or not g.get(key):
        return None
    return {"v": g[key]["v"], "ci95": g[key]["ci95"], "n": g["n"]}


def summarize(bodies: dict[str, dict]) -> dict:
    """bodies = {'b1': …, 'b2': …, 'b3': …}(analyze の戻り)。行ごとにブロックの値と、新しい 2 つ・3 つ全部のまとめ。"""
    rows = []
    for key, label, kind, path, q in SPEC:
        cells = {b: cell(bodies[b], kind, path, q) for b in ALL if b in bodies}
        pool = pool_by_precision if kind == "d" else pool_by_rides
        rows.append({"key": key, "label": label, "kind": kind, **cells,
                     "new": pool([cells.get(b) for b in NEW]), "all": pool([cells.get(b) for b in ALL])})
    by = {r["key"]: r for r in rows}
    head = {b: difference(by["look1_plus"].get(b), by["look1_minus"].get(b)) for b in (*ALL, "new", "all")}
    rates: dict = {}
    for b in ALL:
        g = (bodies.get(b) or {}).get("look6", {}).get("plus")
        if g and g.get("n"):
            rates[b] = {"first_top3": g["first_raw"], "first_rides": g["first_rides"], "n": g["n"], "top3": g["top3"], "exp3": g["exp3"]}
    for name, members in (("new", NEW), ("all", ALL)):
        use = [rates[b] for b in members if b in rates]
        if use:
            n, fr = sum(x["n"] for x in use), sum(x["first_rides"] for x in use)
            rates[name] = {"first_top3": round(sum(x["first_top3"] * x["first_rides"] for x in use) / fr, 2), "n": n,
                           "top3": round(sum(x["top3"] * x["n"] for x in use) / n, 4), "exp3": round(sum(x["exp3"] * x["n"] for x in use) / n, 4)}
    return {"headline": head, "rows": rows, "look6_rates": rates}


# ---- 表 -------------------------------------------------------------------------------------------------

def fmt(c: dict | None) -> str:
    if not c:
        return "—"
    s = f"{c['v']:+.1f} [{c['ci95'][0]:+.1f}, {c['ci95'][1]:+.1f}]"
    return s + (f"({c['n']:,})" if c.get("n") else "")


def tables(res: dict) -> str:
    s, cols = res["summary"], ("b1", "b2", "new", "b3", "all")
    lines = ["# phase274 v1.1 中央を 2012〜2019 年まで広げる(表)", "",
             "値は後半の 3着内の超過(人気の帯でそろえた pt)と 95% 区間、( ) は後半の騎乗数。主は「新しい 2 つ」。1 回目は結果を見た物なので副。", "",
             "## 読み込みの確かめ(引き算の前)", ""]
    for b in NEW:
        body = res["blocks"][b]
        src, c = body["source"], body["check"]
        lines.append(f"- {NAMES[b]}: {body['rides']['all']:,} 走(前半 {body['rides']['first']:,}・後半 {body['rides']['second']:,})、"
                     f"オッズの無い出走馬 {src['starters_without_odds']}、払戻の重なり {src['payout_duplicates']}、払戻の無い騎乗 {c['no_payout_rides']}")
        for h, hn in (("first", "前半"), ("second", "後半")):
            lines.append(f"  - {hn}: 3着内の実際 − 見込み {c[h]['top3_minus_exp_pt']:+.2f}pt、単勝 {c[h]['win_roi']}%・複勝 {c[h]['place_roi']}%。"
                         + "、".join(f"{x['band']} {x['top3_minus_exp_pt']:+.1f}pt" for x in c[h]["by_band"]))
    lines += ["", "## 候補と選んだ数", ""]
    for b in NEW:
        body = res["blocks"][b]
        g1, g4 = body["look1"], body["look4"]
        lines.append(f"- {NAMES[b]}: 候補 {g1['candidates']:,} 組 → {g1.get('selected', 0)} 組ずつ(組の差の大きさ {g1.get('true_sd_pt', '—')}pt"
                     f"{'・下限' if g1.get('tau_clamped') else ''})。平場 {g4['flat']['candidates']} 組、特別以上 {g4['special']['candidates']} 組"
                     f"{'' if g4['special']['measurable'] else '(測れない)'}。全期間の組の差の大きさ {body['list']['true_sd_pt']}pt"
                     f"{'(下限)' if body['list']['tau_clamped'] else ''}・上乗せ {body['list']['lift_true_sd_pt']}pt{'(下限)' if body['list']['lift_tau_clamped'] else ''}")
    lines += ["", "## 見出しの数: 組の全体の「+ の組 − − の組」", "", "| " + " | ".join(NAMES[c] for c in cols) + " |", "|" + "---|" * len(cols),
              "| " + " | ".join(fmt(s["headline"].get(c)) for c in cols) + " |", "",
              "## 行ごとの値", "", "| 行 | " + " | ".join(NAMES[c] for c in cols) + " |", "|---|" + "---|" * len(cols)]
    for r in s["rows"]:
        lines.append(f"| {r['label']} | " + " | ".join(fmt(r.get(c)) for c in cols) + " |")
    lines += ["", "## 生の複勝率の上位の組(前半の複勝率 → 後半の複勝率 / 見込み)", ""]
    for c in cols:
        x = s["look6_rates"].get(c)
        if x:
            lines.append(f"- {NAMES[c]}: 前半 {x['first_top3']:.1f}% → 後半 {x['top3'] * 100:.1f}% / 見込み {x['exp3'] * 100:.1f}%({x['n']:,} 騎乗)")
    for b in NEW:
        lst = res["blocks"][b]["list"]
        lines += ["", f"## {NAMES[b]} の一覧(5 年の全期間で 30 騎乗以上の {lst['pairs']:,} 組。後から並べた物)", ""]
        for side, label in (("plus", "人気より来た側"), ("minus", "人気より来なかった側")):
            lines += [f"### {label}", "", "| 調教師 | 騎手 | 騎乗 | 割合 | 複勝率 | 見込み | 超過 pt | 単勝 | 複勝 | 前半 | 後半 |", "|---|---|---|---|---|---|---|---|---|---|---|"]
            for x in lst[side][:12]:
                lines.append(f"| {x['trainer']} | {x['jockey']} | {x['n']} | {x['share'] * 100:.0f}% | {x['top3'] * 100:.1f}% | {x['exp3'] * 100:.1f}% | "
                             f"{x['ex3']:+.1f} | {x['win_roi']}% | {x['place_roi']}% | {x['h1'][1]:+.1f}({x['h1'][0]}) | {x['h2'][1]:+.1f}({x['h2'][0]}) |")
            lines.append("")
    return "\n".join(lines) + "\n"


# ---- 実行 -----------------------------------------------------------------------------------------------

def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty() -> bool:
    r = subprocess.run(["git", "status", "--porcelain", "--", str(THIS.relative_to(ROOT)).replace("\\", "/"), *DEPS],
                       cwd=ROOT, capture_output=True, text=True)
    return bool(r.stdout.strip())


def run_counts() -> dict:
    out: dict = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head()}
    for name, d0, split, d1 in BLOCKS:
        rows, src = load_block(HIST_DB, d0, split, d1, results=False)
        out[name] = {**src, **p.count_body(rows)}
    return out


def run_explore() -> tuple[dict, dict]:
    base_text = p.OUT.read_bytes()
    base = json.loads(base_text.decode("utf-8"))
    blocks, pairs = {}, {}
    for name, d0, split, d1 in BLOCKS:
        rides, src = load_block(HIST_DB, d0, split, d1, results=True)
        body, rows = p.analyze(rides, "jra")
        blocks[name] = {"source": src, **body}
        pairs[name] = rows
    res = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": git_head(),
           "script_sha256": hashlib.sha256(THIS.read_bytes()).hexdigest(),
           "base_script_sha256": hashlib.sha256(Path(p.__file__).read_bytes()).hexdigest(),
           "block3_from": {"file": p.OUT.name, "sha256": hashlib.sha256(base_text).hexdigest()},
           "params": {"blocks": [list(b) for b in BLOCKS], "main": "新しい 2 つ(b1・b2)のまとめ", "headline": "look1 の + − −",
                      "named": ["look6_plus", "look4_flat_minus"]},
           "blocks": blocks, "summary": summarize({**blocks, "b3": base["jra"]})}
    return res, pairs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args(argv)
    p.LOGS.mkdir(parents=True, exist_ok=True)
    if a.mode == "counts":
        res = run_counts()
        COUNTS.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if OUT.exists():
        raise SystemExit(f"{OUT.name} がある(1 回だけ)")
    if dirty():
        raise SystemExit("このスクリプトか依存(phase274_trainer_jockey・phase214 など)に未コミットの変更がある。コミットしてから run")
    res, pairs = run_explore()
    text = json.dumps(res, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    PAIRS.write_text(json.dumps(pairs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    TABLES_MD.write_text(tables(res), encoding="utf-8")
    print(f"wide_run.json sha256 {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]} / 表は {TABLES_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
