"""phase311 5d: 予想1 の今の決まりと直した決まりを過去で比べる(中央 2021-01-01〜2023-12-31、記述)。

設計 reports/phase311_central_output_fix_design.md の 5d 章(読む前に固定)。ユーザー 11/18「凍結解除については、今時点の記録で傾向が
見えたりするものがないか確かめたい」→ 10/03 以降は登録と重なるので過去の窓で比べる。
- 今の決まり = backtest.build_feature_history と同じ(着順が空の馬が 1 頭でもいるレースは履歴に入れない)。
- 直した決まり = 取消(着順もオッズも無い)は頭数から外し、中止(着順なし・オッズあり)は最下位で入れる。
- 予想1 = 重み general(model.HorseRaceAdvisor())、温度 β と見送りの基準は凍結の config/betting_rules.json のまま。
- 日付順に、その日のレースはその日の更新の前に採点する(本番の predict と同じく当日の前のレースは使わない)。
  頭数は場の偏り(当日の集計)にだけ使い、当日の集計はまだ無いので両方の腕で中立 0.5(本番と同じ)。
- 窓: 2021-01-01〜2023-12-31。読み込みの写しは 2020-01-01〜2023-12-31(2024 年は写さない = phase312 の門の窓を残す)。
- 数える行: 窓の中で取消を除いた出走が 3 頭以上のレース(両方の腕で同じレース)。◎ は取消を除いた馬から選び、中止は 3着外。
  取消と中止の見分けは model_v2.split_runners と同じ(着順なし・オッズなし = 取消、着順なし・オッズあり = 中止)。
- 主は平地(障害は別の記述): ◎(スコア最大、同点は馬番の小さい方)の 3着内率の差(直す − 今)。副: ◎ の勝率の差、
  ◎ が替わったレースだけの 3着内率。参考(線と温度は今の決まりで作った凍結の物のまま。判断に使わない): 1 着の対数損失の差、
  札が出る(買い・少額)レースを 両方 / 今だけ / 直すだけ に分けた数と ◎ の 3着内率。区間は開催日のまとまり 2,000 回・種 0 の 95%。
- 読み(読む前に固定): 主の区間が 0 をまたげば「今回のデータからは差を確認できない」、外れれば向きを書く。
- 測るのは履歴の決まりだけ。A-2 で出す形(見送りの線と温度も作り直す)は測らない。
使い方: .venv\\Scripts\\python.exe scripts/phase311_a1_rule_compare.py counts | run
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

LOAD = ("2020-01-01", "2023-12-31")
WINDOW = ("2021-01-01", "2023-12-31")
GATE_WINDOW_START = "2024-01-01"
N_BOOT, SEED = 2000, 0
OUT_DIR = ROOT / "reports" / "phase311_logs"


def check_bounds(load=LOAD, window=WINDOW) -> None:
    if not (load[1] < GATE_WINDOW_START and window[1] < GATE_WINDOW_START):
        raise RuntimeError(f"読み込み {load} か窓 {window} の終わりが phase312 の門の窓 {GATE_WINDOW_START}〜 に入る")
    if not (load[0] <= window[0] <= window[1] <= load[1]):
        raise RuntimeError(f"窓 {window} が読み込みの写し {load} の中に無い")


def runners_of(rows: list[tuple]) -> list[tuple]:
    """取消(着順もオッズも無い)を外した出走馬。rows の要素は (key, jockey, post, weight, finish, time, passing, odds)。"""
    return [r for r in rows if not (r[4] is None and r[7] is None)]


def update_rule(h, rows: list[tuple], race: dict, rule: str) -> None:
    """その日のレースの結果で履歴を更新する。rule = "skip"(今の決まり)/"fix"(直した決まり)。"""
    if len(rows) < 2 or len({r[0] for r in rows}) != len(rows):
        return
    common = dict(surface=race["surface"], distance_m=race["distance_m"], track_condition=race["track_condition"],
                  date=race["date"], direction=race["direction"])
    if rule == "skip":
        if any(r[4] is None for r in rows):
            return
        for key, jn, pp, wc, fin, t, pas, _o in rows:
            h.update(key, jn, race["track_code"], fin, len(rows), time_seconds=t, post_position=pp, passing_order=pas,
                     weight_carried=wc, **common)
        return
    run = runners_of(rows)
    n = len(run)
    if n < 2:
        return
    for key, jn, pp, wc, fin, t, pas, _o in run:
        h.update(key, jn, race["track_code"], fin if fin is not None else n, n, time_seconds=t if fin is not None else None,
                 post_position=pp, passing_order=pas, weight_carried=wc, **common)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load() -> tuple[list[dict], dict[str, list[tuple]], dict]:
    import db_window as dw
    check_bounds()
    conn = dw.load_window(*LOAD)
    try:
        info = dw.describe(conn, *LOAD)
        races = [dict(zip(("race_id", "date", "track_code", "surface", "distance_m", "direction", "track_condition", "conditions",
                           "race_name"), r)) for r in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, direction, track_condition, conditions, race_name FROM races "
            "WHERE date IS NOT NULL ORDER BY date, race_id")]
        ents: dict[str, list[tuple]] = defaultdict(list)
        for rid, hid, num, jn, pp, wc, fin, t, pas, odds in conn.execute(
                "SELECT race_id, horse_id, horse_number, jockey_name, post_position, weight_carried, finish_position, time, "
                "passing_order, win_odds FROM entries ORDER BY race_id, horse_number"):
            ents[rid].append((hid or str(num), jn, pp, wc, fin, t, pas, odds))
    finally:
        conn.close()
    for r in races:
        if not r.get("track_code"):
            r["track_code"] = r["race_id"][4:6]
    return races, ents, info


def walk(races, ents, with_results: bool) -> tuple[list[dict], Counter]:
    """日付順の 1 回の走査。窓の中のレースを 2 つの履歴で採点し、1 レース 1 行の記録を返す。結果は with_results のときだけ付ける。"""
    from keiba_ai.betting import scores_to_win_probabilities
    from keiba_ai.features import FeatureHistory
    from keiba_ai.model import HorseRaceAdvisor
    from keiba_ai.probabilities import compute_finish_probabilities
    from keiba_ai.recommend import decide_skip, load_rules
    rules = load_rules(profile="general")
    beta = rules.beta if rules and rules.beta is not None else 1.0
    adv = HorseRaceAdvisor()
    H = {"skip": FeatureHistory(), "fix": FeatureHistory()}
    by_date: dict[str, list[dict]] = defaultdict(list)
    for r in races:
        by_date[r["date"]].append(r)
    out, cnt = [], Counter()
    for d in sorted(by_date):
        day = by_date[d]
        if WINDOW[0] <= d <= WINDOW[1]:
            for race in day:
                rows = ents.get(race["race_id"], [])
                run = runners_of(rows)
                if len(run) < 3:
                    cnt["3 頭未満"] += 1
                    continue
                rec = {"date": d, "flat": not (race["conditions"] and "障害" in race["conditions"])}
                for name, h in H.items():
                    scores, nohist = {}, 0
                    for key, jn, pp, wc, *_ in run:
                        f = h.get_features(key, jn, race["track_code"], post_position=pp, surface=race["surface"], date=d,
                                           head_count=len(rows), distance_m=race["distance_m"], direction=race["direction"],
                                           track_condition=race["track_condition"], weight_carried=wc)
                        scores[key] = adv.score(f)
                        nohist += not h.has_history(key)
                    keys = list(scores)
                    top = min(range(len(keys)), key=lambda i: (-scores[keys[i]], i))
                    wp = scores_to_win_probabilities(scores, beta=beta)
                    fp = compute_finish_probabilities(wp, 1.0, 1.0)
                    dec = decide_skip(fp, conditions=race["conditions"], race_name=race["race_name"], race_date_known=True,
                                      missing_id_rows=0, no_history_share=nohist / len(run), rules=rules)
                    rec[name] = {"top": keys[top], "verdict": dec.verdict}
                    if with_results:
                        fin = {r[0]: r[4] for r in run}
                        winners = [k for k in keys if fin.get(k) == 1]
                        rec[name]["place"] = 1.0 if (fin.get(keys[top]) or 99) <= 3 else 0.0
                        rec[name]["win"] = 1.0 if fin.get(keys[top]) == 1 else 0.0
                        rec[name]["ll"] = -math.log(max(wp[winners[0]], 1e-12)) if len(winners) == 1 else None
                rec["changed"] = rec["skip"]["top"] != rec["fix"]["top"]
                cnt["レース"] += 1
                cnt["◎ が替わる"] += rec["changed"]
                out.append(rec)
        for race in day:
            for name, h in H.items():
                update_rule(h, ents.get(race["race_id"], []), race, name)
    return out, cnt


def boot_diff(recs, f_new, f_old) -> tuple[float, list[float]]:
    import numpy as np
    by_day: dict[str, list] = defaultdict(list)
    for r in recs:
        v_new, v_old = f_new(r), f_old(r)
        if v_new is None or v_old is None:
            continue
        by_day[r["date"]].append((v_new, v_old))
    days = sorted(by_day)
    s_new = np.array([sum(a for a, _ in by_day[d]) for d in days])
    s_old = np.array([sum(b for _, b in by_day[d]) for d in days])
    n = np.array([len(by_day[d]) for d in days])
    est = (s_new.sum() - s_old.sum()) / max(n.sum(), 1)
    rng = np.random.default_rng(SEED)
    draws = []
    for _ in range(N_BOOT):
        idx = rng.integers(0, len(days), size=len(days))
        draws.append((s_new[idx].sum() - s_old[idx].sum()) / max(n[idx].sum(), 1))
    return float(est), [float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))]


def summarize(recs: list[dict]) -> dict:
    """主は平地(障害は別の記述)。温度と見送りの線は今の決まりで作った凍結の物なので、判定・対数損失の副は参考(判断に使わない)。"""
    def rate(rs, name, k):
        vals = [r[name][k] for r in rs]
        return round(sum(vals) / len(vals), 4) if vals else None

    out = {}
    for scope, rs in (("平地(主)", [r for r in recs if r["flat"]]), ("障害(別の記述)", [r for r in recs if not r["flat"]])):
        ch = [r for r in rs if r["changed"]]
        main = boot_diff(rs, lambda r: r["fix"]["place"], lambda r: r["skip"]["place"])
        win = boot_diff(rs, lambda r: r["fix"]["win"], lambda r: r["skip"]["win"])
        ll = boot_diff(rs, lambda r: r["fix"]["ll"], lambda r: r["skip"]["ll"])
        shown = lambda r, n: r[n]["verdict"] in ("買い", "少額")  # noqa: E731
        both = [r for r in rs if shown(r, "skip") and shown(r, "fix")]
        cur_only = [r for r in rs if shown(r, "skip") and not shown(r, "fix")]
        fix_only = [r for r in rs if shown(r, "fix") and not shown(r, "skip")]
        out[scope] = {
            "レース": len(rs), "◎ が替わる": len(ch),
            "主: ◎ の 3着内率 今 → 直す": [rate(rs, "skip", "place"), rate(rs, "fix", "place")],
            "主: 差(直す − 今)と区間": [round(main[0], 4), [round(x, 4) for x in main[1]]],
            "読み": "差を確認できない" if main[1][0] <= 0 <= main[1][1] else ("直すと良い向き" if main[0] > 0 else "直すと悪い向き"),
            "副: ◎ の勝率 今 → 直す・差と区間": [rate(rs, "skip", "win"), rate(rs, "fix", "win"), round(win[0], 4), [round(x, 4) for x in win[1]]],
            "副: ◎ が替わったレースの 3着内率 今の ◎ → 直した ◎": [rate(ch, "skip", "place"), rate(ch, "fix", "place")],
            "参考(線・温度は今の決まりのまま): 1 着の対数損失の差(直す − 今)と区間": [round(ll[0], 5), [round(x, 5) for x in ll[1]]],
            "参考(線・温度は今の決まりのまま): 札が出るレース 両方 / 今だけ / 直すだけ の数と ◎ の 3着内率": {
                "両方": [len(both), rate(both, "skip", "place"), rate(both, "fix", "place")],
                "今だけ": [len(cur_only), rate(cur_only, "skip", "place")],
                "直すだけ": [len(fix_only), rate(fix_only, "fix", "place")]},
        }
        by_year = {}
        for y in sorted({r["date"][:4] for r in rs}):
            ry = [r for r in rs if r["date"][:4] == y]
            dy = boot_diff(ry, lambda r: r["fix"]["place"], lambda r: r["skip"]["place"])
            by_year[y] = [len(ry), sum(r["changed"] for r in ry), rate(ry, "skip", "place"), rate(ry, "fix", "place"),
                          round(dy[0], 4), [round(x, 4) for x in dy[1]]]
        out[scope]["参考: 年ごとの レース・◎ が替わる・3着内率 今・直す・差と区間(読みは全体で決める)"] = by_year
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("counts", "run"):
        print(__doc__)
        return 2
    t0 = time.monotonic()
    races, ents, info = load()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if argv[0] == "counts":
        recs, cnt = walk(races, ents, with_results=False)
        dropped = Counter()
        for race in races:
            if not (WINDOW[0] <= race["date"] <= WINDOW[1]):
                continue
            rows = ents.get(race["race_id"], [])
            if len(rows) < 2:
                continue
            kind = "障害" if (race["conditions"] and "障害" in race["conditions"]) else "平地"
            dropped[(race["date"][:4], kind, "レース")] += 1
            dropped[(race["date"][:4], kind, "今の決まりで丸ごと外れる")] += any(r[4] is None for r in rows)
        # 取消と中止の見分け(オッズの有無)が、写し(keiba_hist.db が先)と keiba.db で同じ入り方かを数える(着順の値は読まない)
        split = Counter()
        for race in races:
            if WINDOW[0] <= race["date"] <= WINDOW[1]:
                for r in ents.get(race["race_id"], []):
                    if r[4] is None:
                        split[(race["date"][:4], "写し", "オッズなし(取消)" if r[7] is None else "オッズあり(中止)")] += 1
        import sqlite3

        from hist_recheck import MAIN_DB
        mc = sqlite3.connect(f"file:{MAIN_DB.as_posix()}?mode=ro", uri=True)
        try:
            for y, has_odds, n in mc.execute(
                    "SELECT substr(r.date, 1, 4), e.win_odds IS NOT NULL, count(*) FROM entries e JOIN races r USING (race_id) "
                    "WHERE r.date BETWEEN ? AND ? AND e.finish_position IS NULL GROUP BY 1, 2", WINDOW):
                split[(y, "keiba.db", "オッズあり(中止)" if has_odds else "オッズなし(取消)")] += n
        finally:
            mc.close()
        res = {"窓": WINDOW, "読み込み": LOAD, "数": dict(cnt), "平地": sum(r["flat"] for r in recs),
               "◎ が替わる(平地)": sum(r["changed"] for r in recs if r["flat"]),
               "丸ごと外れるレース(年・平地と障害)": {"|".join(k): v for k, v in sorted(dropped.items())},
               "着順の空いた行の見分け(年・出どころ)": {"|".join(k): v for k, v in sorted(split.items())}, "window": info,
               "道具の sha256": sha256_file(Path(__file__)), "秒": round(time.monotonic() - t0, 1)}
        (OUT_DIR / "a1_compare_counts.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "window"}, ensure_ascii=False, indent=1))
        return 0
    out_path = OUT_DIR / "a1_compare_run.json"
    if out_path.exists():
        raise RuntimeError(f"{out_path} が既にある(1 回だけ)")
    recs, cnt = walk(races, ents, with_results=True)
    res = {"窓": WINDOW, "数": dict(cnt), "結果": summarize(recs), "window": info,
           "道具の sha256": sha256_file(Path(__file__)), "betting_rules.json の sha256": sha256_file(ROOT / "config" / "betting_rules.json"),
           "秒": round(time.monotonic() - t0, 1), "作った時刻": datetime.now().isoformat(timespec="seconds")}
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res["結果"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
