"""phase50 調教データの取得の試行の集計(設計 reports/phase50_training_fetch_trial_design.md v2.1 の 1・2・5・6・11 章)。

試行の後に 1 回だけ本物のデータに当てる(trial.json があれば止まる。42 日目の後でなければ止まる)。成績・出走表は使わない。
T6・H014 の差は計算しない。出力は集計だけで、調教のレコードの値は書かない。

- 日の番号: 試行の開始の日 = 1 日目。判定の日 D = 2〜35 日目。最終の版 = 取得の終了の時刻 < 開始の日 + 42 日 の 00:00。
- 版の表(締めの時点): (i) first_fetched_at < D 00:00 / (ii) データ作成年月日 ≤ D−1 / (iii) JV-Link のファイル名の末尾 14 桁 < D 00:00。
  キーごとに条件を満たす最後の版(順序: first_fetched_at → ファイル名の時刻 → ファイル名)。区分 0 なら除く。
- keiba.db は開催日の内訳のための races の date・race_id だけ(set_authorizer で他の読み取りを拒む)。

使い方: python scripts/training/trial_report.py --start 2026-10-10
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from training import daily, jvdata  # noqa: E402

OUT = ROOT / "reports" / "phase50_logs" / "trial.json"
RACE_DB = ROOT / "keiba.db"
TRIAL_DAYS = 42
JUDGE_LAST_DAY = 35
FINAL_EXCLUDE_DAYS = 7
PRE_DAYS = 15
SLOT_WINDOW_MIN = 90                 # 枠の時刻からこの分までに始まった回をその枠の回とみなす
STUCK_MIN = daily.STUCK_MIN
SKEW_TOL_SEC = 300
TH_VALID_SLOTS = 0.90
TH_STUCK_HOURS = 24.0
TH_JUDGE_DAYS = 25
TH_II_VIOL = 0.01
TH_COVER = 0.95
TH_DRIFT0 = 0.95
CANDS = ("i", "iii", "ii")
KIND_NAMES = {("HC", 0): "美浦の坂路", ("HC", 1): "栗東の坂路", ("WC", 0): "美浦のウッド", ("WC", 1): "栗東のウッド"}
_TS = re.compile(r"(\d{14})(?!.*\d{14})")


# ---- 版 ----------------------------------------------------------------------------------
def tz_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


def file_ts(jv_file: str) -> datetime | None:
    """JV-Link のファイル名の最後の 14 桁の数字 → 時刻(手元の時間帯)。無ければ None。"""
    m = _TS.search(jv_file)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S").astimezone()
    except ValueError:
        return None


def midnight(d: date) -> datetime:
    return datetime.combine(d, time()).astimezone()


class Version:
    __slots__ = ("key", "kind", "center", "tdate", "ttime", "horse", "div", "made", "body", "jv_file", "fetched", "fts", "f4")

    def __init__(self, row):
        kind, center, tdate, ttime, horse, div, made, body, jv_file, fetched = row
        self.key = (kind, center, tdate, ttime, horse)
        self.kind, self.center, self.tdate, self.ttime, self.horse = kind, center, tdate, ttime, horse
        self.div, self.made, self.body, self.jv_file = div, made, body, jv_file
        self.fetched = tz_iso(fetched)
        self.fts = file_ts(jv_file)
        try:
            self.f4 = jvdata.parse_line(kind, body)["f4"]
        except jvdata.ParseError:
            self.f4 = None

    def order(self):
        return (self.fetched, self.fts or datetime.min.astimezone(), self.jv_file)

    def content(self):
        return (self.div, self.body)


def load_versions(conn, d0: date, d1: date) -> dict[tuple, list[Version]]:
    """調教日が d0〜d1 の版をキーごとに順に並べて返す(読むのはこの範囲だけ)。"""
    rows = conn.execute("SELECT kind, center, date, time, horse_id, div, made, body, jv_file, first_fetched_at FROM training_versions "
                        "WHERE date BETWEEN ? AND ?", (d0.isoformat(), d1.isoformat())).fetchall()
    out: dict[tuple, list[Version]] = defaultdict(list)
    for r in rows:
        v = Version(r)
        out[v.key].append(v)
    for k in out:
        out[k].sort(key=Version.order)
    return out


def visible(v: Version, cand: str, D: date) -> bool:
    if cand == "i":
        return v.fetched < midnight(D)
    if cand == "ii":
        return v.made <= (D - timedelta(days=1)).strftime("%Y%m%d")
    if cand == "iii":
        return v.fts is not None and v.fts < midnight(D)
    if cand == "final":
        return True
    raise ValueError(cand)


def snapshot(versions: list[Version], cand: str, D: date, final_cut: datetime) -> Version | None:
    """締めの時点の最後の版(最終の版の締めの範囲の中)。区分 0 なら None。"""
    last = None
    for v in versions:
        if v.fetched >= final_cut:
            continue
        if visible(v, cand, D):
            last = v
    return None if last is None or last.div == "0" else last


# ---- 1 章の量 ---------------------------------------------------------------------------------
def coverage(vers: dict, judge_days: list[date], cand: str, final_cut: datetime, lag: int) -> dict:
    """1 章 1(11.4): 最終の版で f4 が NULL でない、調教日 = D−lag の記録のうち、D の締めの版の表に入っていた割合。
    種類・トレセンごとに判定の日をまとめた比。strict は締めの版でも f4 が NULL でない物だけを数えた参考。"""
    num, den, strict = defaultdict(int), defaultdict(int), defaultdict(int)
    by_day = defaultdict(list)
    for k, vs in vers.items():
        by_day[vs[0].tdate].append(vs)
    for D in judge_days:
        td = (D - timedelta(days=lag)).isoformat()
        for vs in by_day.get(td, []):
            fin = snapshot(vs, "final", D, final_cut)
            if fin is None or fin.f4 is None:
                continue
            g = (fin.kind, fin.center)
            den[g] += 1
            cut = snapshot(vs, cand, D, final_cut)
            if cut is not None:
                num[g] += 1
                strict[g] += int(cut.f4 is not None)
    per = {KIND_NAMES[g]: {"covered": num[g], "final": den[g], "rate": num[g] / den[g] if den[g] else None,
                           "rate_strict_f4": strict[g] / den[g] if den[g] else None} for g in KIND_NAMES}
    rates = [x["rate"] for x in per.values()]
    return {"by_kind": per, "min_rate": min(rates) if all(r is not None for r in rates) else None}


def t6_counts(vers_by_day: dict, D: date, window: tuple[int, int], cand: str, final_cut: datetime) -> tuple[dict, dict, set]:
    """窓(D−a〜D−b)の馬ごとの T6(f4 が NULL でない坂路・ウッドの本数)を、締めの版と最終の版で数える。
    戻り値の 3 つ目は、どちらかの版で窓の中に記録(区分 0 以外)が 1 本以上ある馬。"""
    a, b = window
    cut, fin, present = defaultdict(int), defaultdict(int), set()
    for off in range(b, a + 1):
        td = (D - timedelta(days=off)).isoformat()
        for vs in vers_by_day.get(td, []):
            c = snapshot(vs, cand, D, final_cut)
            f = snapshot(vs, "final", D, final_cut)
            h = vs[0].horse
            if c is not None:
                present.add(h)
                cut[h] += int(c.f4 is not None)
            if f is not None:
                present.add(h)
                fin[h] += int(f.f4 is not None)
    return cut, fin, present


def t6_drift(vers: dict, judge_days: list[date], window: tuple[int, int], cand: str, final_cut: datetime) -> dict:
    """1 章 2(11.2): 締めの版の T6 − 最終の版の T6 の分布。分母はどちらかの版で窓に記録がある馬 × 日。
    補助: 窓の終わりの日に記録がある馬だけ。"""
    by_day = defaultdict(list)
    for vs in vers.values():
        by_day[vs[0].tdate].append(vs)
    diffs, diffs_end = [], []
    for D in judge_days:
        cut, fin, present = t6_counts(by_day, D, window, cand, final_cut)
        end_td = (D - timedelta(days=window[1])).isoformat()
        end_horses = {vs[0].horse for vs in by_day.get(end_td, []) if snapshot(vs, "final", D, final_cut) is not None
                      or snapshot(vs, cand, D, final_cut) is not None}
        for h in present:
            d = cut.get(h, 0) - fin.get(h, 0)
            diffs.append(d)
            if h in end_horses:
                diffs_end.append(d)

    def summ(x):
        if not x:
            return {"n": 0}
        a = np.array(x, dtype=float)
        return {"n": int(a.size), "zero_rate": float((a == 0).mean()), "mean": float(a.mean()),
                "abs_p95": float(np.quantile(np.abs(a), 0.95))}
    return {"all": summ(diffs), "window_end_horses": summ(diffs_end)}


def changed_after(vers: dict, judge_days: list[date], cand: str, final_cut: datetime) -> dict:
    """1 章 3: D−14〜D−2 の記録のうち、D の締めの後(最終の版までに)版の中身が変わった割合。"""
    by_day = defaultdict(list)
    for vs in vers.values():
        by_day[vs[0].tdate].append(vs)
    num = den = 0
    for D in judge_days:
        for off in range(2, 15):
            td = (D - timedelta(days=off)).isoformat()
            for vs in by_day.get(td, []):
                cut = [v for v in vs if v.fetched < final_cut and visible(v, cand, D)]
                if not cut:
                    continue
                den += 1
                last = cut[-1]
                later = [v for v in vs if v.fetched < final_cut and not visible(v, cand, D) and v.order() > last.order()]
                num += int(any(v.content() != last.content() for v in later))
    return {"records": den, "changed": num, "rate": num / den if den else None}


def delays(vers: dict, trial_start: date) -> dict:
    """1 章 4: 調教の日・時刻 → 初めて取得した回の終了・データ作成年月日・ファイル名の時刻の差(最初の版)。
    ファイル名の時刻が試行の開始より前の記録は外す。"""
    fetch_h, made_d, file_h = [], [], []
    start = midnight(trial_start)
    excluded = 0
    for vs in vers.values():
        v = vs[0]
        if v.fts is None or v.fts < start:
            excluded += 1
            continue
        tdt = datetime.combine(date.fromisoformat(v.tdate), time(int(v.ttime[:2]), int(v.ttime[2:]))).astimezone()
        fetch_h.append((v.fetched - tdt).total_seconds() / 3600)
        file_h.append((v.fts - tdt).total_seconds() / 3600)
        made_d.append((datetime.strptime(v.made, "%Y%m%d").date() - date.fromisoformat(v.tdate)).days)

    def q(x):
        if not x:
            return {"n": 0}
        a = np.array(x, dtype=float)
        return {"n": int(a.size), **{f"p{int(p * 100)}": float(np.quantile(a, p)) for p in (0.5, 0.9, 0.95, 0.99)}, "max": float(a.max())}
    return {"fetch_hours": q(fetch_h), "file_ts_hours": q(file_h), "made_days": q(made_d), "excluded_before_start": excluded}


def version_changes(vers: dict, final_cut: datetime, censor_from: date) -> dict:
    """1 章 5: 版の変化(中身が直前と違う)と、同じ中身の再提供を分けて数える。最後の 7 日の調教日は件数だけ(打ち切り)。"""
    changes = same = f4_flip = div0 = keys = never = censored = 0
    for vs in vers.values():
        vs = [v for v in vs if v.fetched < final_cut]
        if not vs:
            continue
        if date.fromisoformat(vs[0].tdate) >= censor_from:
            censored += 1
            continue
        keys += 1
        div0 += sum(1 for v in vs if v.div == "0")
        ch = 0
        for a, b in zip(vs, vs[1:]):
            if a.content() != b.content():
                ch += 1
                f4_flip += int((a.f4 is None) != (b.f4 is None))
            else:
                same += 1
        changes += ch
        never += int(ch == 0)
    return {"records": keys, "changes": changes, "same_content_reprovided": same, "f4_null_flips": f4_flip, "div0_versions": div0,
            "never_changed_rate": never / keys if keys else None, "censored_last7_records": censored}


def iii_premise(vers: dict, final_cut: datetime) -> dict:
    """1 章 6: ファイル名の時刻 ≤ 初めて取得した回の終了の時刻(+ 5 分)が全記録で成り立つか。"""
    bad = n = no_ts = 0
    for vs in vers.values():
        for v in vs:
            if v.fetched >= final_cut:
                continue
            n += 1
            if v.fts is None:
                no_ts += 1
            elif (v.fts - v.fetched).total_seconds() > SKEW_TOL_SEC:
                bad += 1
    return {"versions": n, "violations": bad, "no_file_ts": no_ts, "holds": bad == 0 and no_ts == 0}


def ii_violation(vers: dict, final_cut: datetime) -> dict:
    """11.4: (ii) の違反 = 初めて取得した回の終了 ≥ データ作成年月日の翌日の 00:00。"""
    bad = n = 0
    for vs in vers.values():
        for v in vs:
            if v.fetched >= final_cut:
                continue
            n += 1
            nxt = midnight(datetime.strptime(v.made, "%Y%m%d").date() + timedelta(days=1))
            bad += int(v.fetched >= nxt)
    return {"versions": n, "violations": bad, "rate": bad / n if n else None}


# ---- 取得の質(1 章 7・2 章・11.4)------------------------------------------------------------------
def slot_quality(log: list[dict], trial_start: date, slots=("08:00", "11:00", "14:00", "18:00", "23:30")) -> dict:
    """時刻表の枠 × 2 種類のすべてを分母にして、枠ごとの結果を数える。止まっていた時間の合計と、止まっていた日。"""
    days = [trial_start + timedelta(days=i) for i in range(JUDGE_LAST_DAY)]
    ends = [r for r in log if r.get("type") == "end"]
    slot_recs = [r for r in log if r.get("type") == "slot"]
    counts = defaultdict(int)
    for d in days:
        for s in slots:
            t = datetime.combine(d, datetime.strptime(s, "%H:%M").time()).astimezone()
            tend = t + timedelta(minutes=SLOT_WINDOW_MIN)
            srec = [r for r in slot_recs if tz_iso(r["slot"]) == t]
            for spec in daily.SPECS:
                hit = [r for r in ends if r.get("spec") == spec and t <= tz_iso(r["started"]) < tend]
                if hit:
                    counts[hit[0]["class"]] += 1
                elif srec:
                    counts[srec[0]["result"]] += 1
                else:
                    counts["unrecorded"] += 1
    total = sum(counts.values())
    good = counts.get("ok", 0) + counts.get("no_data", 0)
    stuck_h, stuck_days = 0.0, set()
    for r in ends:
        dur = (tz_iso(r["ended"]) - tz_iso(r["started"])).total_seconds() / 60
        if dur > STUCK_MIN:
            stuck_h += (dur - STUCK_MIN) / 60
            d0, d1 = tz_iso(r["started"]).date(), tz_iso(r["ended"]).date()
            while d0 <= d1:
                stuck_days.add(d0.isoformat())
                d0 += timedelta(days=1)
    skews = [r.get("file_ts_minus_end_sec") for r in ends if r.get("file_ts_minus_end_sec") is not None]
    return {"slots_x_specs": total, "by_result": dict(counts), "good_rate": good / total if total else None,
            "stuck_hours": stuck_h, "stuck_days": sorted(stuck_days),
            "clock_skew_sec": {"n": len(skews), "max": max(skews) if skews else None,
                               "flagged": sum(1 for r in ends if r.get("file_ts_after_end"))}}


def race_days(path: Path, d0: date, d1: date) -> list[str]:
    """開催日(中央の場 01〜10)だけを races の date・race_id から読む。他の読み取りは set_authorizer で拒む。"""
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)

    def auth(action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_READ:
            return sqlite3.SQLITE_OK if (arg1 == "races" and arg2 in ("date", "race_id")) else sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION) else sqlite3.SQLITE_DENY
    conn.set_authorizer(auth)
    try:
        return [r[0] for r in conn.execute("SELECT DISTINCT date FROM races WHERE substr(race_id,5,2) BETWEEN '01' AND '10' "
                                           "AND date BETWEEN ? AND ?", (d0.isoformat(), d1.isoformat()))]
    finally:
        conn.close()


# ---- 2 章の規則 -----------------------------------------------------------------------------------
def decide(q: dict, judge_n: int, iii: dict, ii: dict, cover: dict, drift: dict) -> dict:
    """有効な条件と、(候補, 窓) の選び方(11.4 の順)。cover[(cand, lag)]・drift[(cand, lag)] は 1 章 1・2 の結果。"""
    valid = {"a_good_rate": q["good_rate"] is not None and q["good_rate"] >= TH_VALID_SLOTS,
             "b_stuck_hours": q["stuck_hours"] <= TH_STUCK_HOURS, "c_judge_days": judge_n >= TH_JUDGE_DAYS}
    allowed = {"i": True, "iii": iii["holds"], "ii": ii["rate"] is not None and ii["rate"] <= TH_II_VIOL}
    tried, chosen = [], None
    for lag in (1, 2):
        for cand in CANDS:
            if not allowed[cand]:
                tried.append({"cand": cand, "lag": lag, "skipped": "候補の条件を満たさない"})
                continue
            cv = cover[(cand, lag)]["min_rate"]
            dz = drift[(cand, lag)]["all"].get("zero_rate")
            ok = cv is not None and dz is not None and cv >= TH_COVER and dz >= TH_DRIFT0
            tried.append({"cand": cand, "lag": lag, "coverage_min": cv, "drift_zero_rate": dz, "ok": ok})
            if ok and chosen is None:
                chosen = {"cand": cand, "window": "D−14〜D−1" if lag == 1 else "D−15〜D−2"}
    return {"valid": valid, "all_valid": all(valid.values()), "candidates_allowed": allowed, "tried": tried,
            "chosen": chosen if all(valid.values()) else None,
            "ask_user": (not all(valid.values())) or chosen is None}


def build_report(conn, log: list[dict], trial_start: date, race_day_list: list[str] | None = None) -> dict:
    final_cut = midnight(trial_start + timedelta(days=TRIAL_DAYS))
    d_first, d_last = trial_start + timedelta(days=1), trial_start + timedelta(days=JUDGE_LAST_DAY - 1)
    vers = load_versions(conn, trial_start - timedelta(days=PRE_DAYS), d_last)
    q = slot_quality(log, trial_start)
    by_day_final = defaultdict(int)
    for vs in vers.values():
        by_day_final[vs[0].tdate] += 1
    judge_days = [d_first + timedelta(days=i) for i in range((d_last - d_first).days + 1)]
    judge_days = [D for D in judge_days if by_day_final.get((D - timedelta(days=1)).isoformat(), 0) > 0
                  and D.isoformat() not in q["stuck_days"]]
    iii, ii = iii_premise(vers, final_cut), ii_violation(vers, final_cut)
    cover = {(c, lag): coverage(vers, judge_days, c, final_cut, lag) for c in CANDS for lag in (1, 2)}
    drift = {(c, lag): t6_drift(vers, judge_days, (14, 1) if lag == 1 else (15, 2), c, final_cut) for c in CANDS for lag in (1, 2)}
    out = {"trial_start": trial_start.isoformat(), "final_cut": final_cut.isoformat(), "judge_days": [d.isoformat() for d in judge_days],
           "judge_days_n": len(judge_days), "quality": q, "iii_premise": iii, "ii_violation": ii,
           "coverage": {f"{c}_D-{lag}": v for (c, lag), v in cover.items()},
           "t6_drift": {f"{c}_D-{lag}": v for (c, lag), v in drift.items()},
           "changed_after_cut": {c: changed_after(vers, judge_days, c, final_cut) for c in CANDS},
           "delays": delays(vers, trial_start),
           "version_changes": version_changes(vers, final_cut, trial_start + timedelta(days=JUDGE_LAST_DAY)),
           "decision": decide(q, len(judge_days), iii, ii, cover, drift)}
    if race_day_list is not None:
        rd = set(race_day_list)
        rjd = [D for D in judge_days if D.isoformat() in rd]
        out["race_days_breakdown"] = {"judge_days_on_race_days": len(rjd),
                                      "coverage_i_D-1_race_days": coverage(vers, rjd, "i", final_cut, 1) if rjd else None}
    return out


def git_head() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    a = ap.parse_args(argv)
    start = date.fromisoformat(a.start)
    if OUT.exists():
        raise SystemExit("trial.json が既にあります(1回だけ)")
    if date.today() < start + timedelta(days=TRIAL_DAYS):
        raise SystemExit(f"試行の 42 日が終わっていない({start + timedelta(days=TRIAL_DAYS)} 以降に実行)")
    log = daily.read_log(daily.BASE / "fetch_log.jsonl")
    conn = sqlite3.connect(f"file:{daily.DB.as_posix()}?mode=ro", uri=True)
    try:
        rep = build_report(conn, log, start, race_days(RACE_DB, start, start + timedelta(days=JUDGE_LAST_DAY - 1)))
    finally:
        conn.close()
    rep.update({"commit": git_head(), "made_at": daily.now_iso(), "log_last_sha256": daily._sha(
        (daily.BASE / "fetch_log.jsonl").read_bytes().splitlines()[-1]) if log else None})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(rep["decision"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
