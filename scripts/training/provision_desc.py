"""調教データの提供の状況の記述(phase76 10.5 の 3、ユーザーの承認 2026-10-17 の案 A)。網羅の規則を決めるための観測だけ。

- trial_report.py と既存の集計は変えない。読むのは keiba_training.db の training_versions(読み取り専用)、取得のログ
  fetch_log.jsonl、取得の生のファイルのファイル名の列だけ。成績・出走表・主の判定の結果は読まない。
- 出力(集計だけ、個々の馬・記録の値は書かない): 曜日 × 種類 × トレセンごとの、調教日の数・記録の数・ファイルの数と種類・
  提供の時刻(ファイル名の末尾 14 桁)・初めて取得した時刻・翌日 0 時までに手元にあった割合、提供の順序の逆転、空のファイルの手がかり、
  記録の無い日の区分(推測で「提供済み」にしない)、暫定の網羅の規則での NULL の割合(曜日ごと・理由ごと)。

使い方: python scripts/training/provision_desc.py [--out reports/h014_logs/provision_desc.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from training import daily, stop_diag, trial_report as tr  # noqa: E402

OUT = ROOT / "reports" / "h014_logs" / "provision_desc.json"
JST = timezone(timedelta(hours=9))
WD = "月火水木金土日"
KIND_NAMES = tr.KIND_NAMES
_FILE = re.compile(r"^(HC|WC)([A-Z])([A-Z])(\d{8})(\d{14})\.jvd$", re.I)


def parse_file(name: str) -> dict | None:
    """JV-Link のファイル名 → 種類・2 文字目・3 文字目・ファイルの日付・提供の時刻。形が違えば None。"""
    m = _FILE.match(name or "")
    if not m:
        return None
    kind, c2, c3, d, ts = m.groups()
    return {"kind": kind.upper(), "c2": c2.upper(), "c3": c3.upper(), "date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
            "provided": datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=JST)}


def load(conn) -> dict:
    """(調教日, 種類, トレセン) ごとの {記録のキーの集合, ファイル → (初めて取得した時刻, 記録の数, キーの集合)}。"""
    days: dict = defaultdict(lambda: {"keys": set(), "files": defaultdict(lambda: {"fetched": None, "rows": 0, "keys": set()})})
    for kind, ce, d, t, h, div, jf, ff in conn.execute(
            "SELECT kind, center, date, time, horse_id, div, jv_file, first_fetched_at FROM training_versions"):
        g = days[(d, kind, int(ce))]
        key = (t, h)
        g["keys"].add(key)
        f = g["files"][jf]
        fa = datetime.fromisoformat(ff)
        f["fetched"] = fa if f["fetched"] is None or fa < f["fetched"] else f["fetched"]
        f["rows"] += 1
        f["keys"].add(key)
    return days


def provision_order(days: dict) -> dict:
    """種類・トレセンごとに、提供の時刻の順に並べたとき、前の日より後に提供された日の数(逆転)。"""
    out = {}
    for kind, ce in KIND_NAMES:
        firsts = []
        for (d, k, c), g in days.items():
            if (k, c) != (kind, ce):
                continue
            ts = [p["provided"] for p in (parse_file(f) for f in g["files"]) if p]
            if ts:
                firsts.append((d, min(ts)))
        firsts.sort()
        inv = sum(1 for (d1, t1), (d2, t2) in zip(firsts, firsts[1:]) if t2 < t1)   # 後の調教日なのに先に提供された
        out[KIND_NAMES[(kind, ce)]] = {"days": len(firsts), "inversions": inv}
    return out


def empty_file_signals(log: list[dict], raw_dir: Path) -> dict:
    """取得の回ごとに、要約の files(読んだファイルの数)と、生のファイルの中のファイル名の種類の数を比べる。
    files の方が多ければ、記録の無い(または読めない)ファイルがあった手がかり。生のファイルが無い回は数えない。"""
    res = Counter()
    for rec in log:
        if rec.get("type") != "end" or rec.get("class") != "ok":
            continue
        n_files = (rec.get("summary") or {}).get("files")
        raw = raw_dir / rec.get("raw", "")
        if n_files is None or not raw.exists():
            res["no_raw_or_summary"] += 1
            continue
        names = set()
        for ln in raw.read_bytes().decode("cp932", errors="replace").splitlines():
            if "\t" in ln:
                names.add(ln.split("\t", 1)[0])
        res["fetches"] += 1
        res["files_in_summary"] += n_files
        res["file_names_in_raw"] += len(names)
        if n_files > len(names):
            res["fetches_with_more_files_than_names"] += 1
    return dict(res)


def classify_days(days: dict, d0: date, d1: date) -> dict:
    """調教日 × 種類 × トレセンの区分。記録のある日 = 提供あり(ファイル名の時刻あり)。記録の無い日は推測で提供済みにせず、
    「確認不能(後の日の記録は届いている)」と「確認不能(後の日の記録も無い)」に分ける。"""
    out = {}
    for kind, ce in KIND_NAMES:
        have = sorted(d for (d, k, c) in days if (k, c) == (kind, ce))
        dd = d0
        while dd <= d1:
            s = dd.isoformat()
            if (s, kind, ce) in days:
                cls = "provided"
            elif any(x > s for x in have):
                cls = "unknown_later_arrived"
            else:
                cls = "unknown_nothing_later"
            out[(s, kind, ce)] = cls
            dd += timedelta(days=1)
    return out


TRIAL_START = date(2026, 10, 10)


def summarize(days: dict, cls: dict, trial_start: date = TRIAL_START) -> dict:
    """曜日 × 種類 × トレセンの表。取得の遅れ・翌日 0 時までの割合・後のファイルの時刻は、試行の期間の調教日(trial_start 以降)だけで出す
    (それより前の行は phase49 照合の取り込みで、取得の時刻が照合の時刻のため)。"""
    cells: dict = defaultdict(lambda: {"calendar_days": 0, "provided_days": 0, "unknown_later_arrived": 0, "unknown_nothing_later": 0,
                                       "records": [], "files_per_day": Counter(), "file_letters": Counter(), "provided_hour": [],
                                       "first_fetch_delay_h": [], "in_hand_by_next_midnight": 0, "trial_days": 0,
                                       "days_with_later_added_keys": 0, "later_file_hour": []})
    for (s, kind, ce), c in cls.items():
        d = date.fromisoformat(s)
        cell = cells[(WD[d.weekday()], KIND_NAMES[(kind, ce)])]
        cell["calendar_days"] += 1
        if c != "provided":
            cell[c] += 1
            continue
        g = days[(s, kind, ce)]
        cell["provided_days"] += 1
        cell["records"].append(len(g["keys"]))
        files = sorted(g["files"].items(), key=lambda kv: kv[1]["fetched"])
        cell["files_per_day"][len(files)] += 1
        for name, _f in files:
            p = parse_file(name)
            cell["file_letters"][(p["c2"] + p["c3"]) if p else "?"] += 1
        p0 = [parse_file(n) for n, _ in files]
        ts = [p["provided"] for p in p0 if p]
        if ts:
            cell["provided_hour"].append(min(ts).hour + min(ts).minute / 60)
        first = files[0][1]["fetched"]
        day0 = datetime.combine(d, datetime.min.time()).replace(tzinfo=JST)
        if len(files) > 1 and set().union(*(f["keys"] for _, f in files[1:])) - files[0][1]["keys"]:
            cell["days_with_later_added_keys"] += 1             # 後のファイルで新しい記録が足された(最初のファイルでは完了していなかった)
            for n, _f in files[1:]:
                p = parse_file(n)
                if p:
                    cell["later_file_hour"].append(p["provided"].hour + p["provided"].minute / 60)
        if d >= trial_start:
            cell["trial_days"] += 1
            cell["first_fetch_delay_h"].append((first - day0).total_seconds() / 3600)
            last = files[-1][1]["fetched"]
            cell["in_hand_by_next_midnight"] += int(last < day0 + timedelta(days=1))   # その日の全部のファイルが翌日 0 時までに手元

    def q(x):
        return {"n": len(x), "median": round(statistics.median(x), 2), "min": round(min(x), 2), "max": round(max(x), 2)} if x else {"n": 0}
    out = {}
    for (wd, kn), c in sorted(cells.items(), key=lambda kv: (WD.index(kv[0][0]), kv[0][1])):
        out.setdefault(wd, {})[kn] = {
            "calendar_days": c["calendar_days"], "provided_days": c["provided_days"],
            "unknown_later_arrived": c["unknown_later_arrived"], "unknown_nothing_later": c["unknown_nothing_later"],
            "records_per_day": q(c["records"]), "files_per_day": dict(c["files_per_day"]), "file_letters": dict(c["file_letters"]),
            "provided_hour": q(c["provided_hour"]), "first_fetch_delay_h": q(c["first_fetch_delay_h"]),
            "trial_days": c["trial_days"], "in_hand_by_next_midnight_trial": c["in_hand_by_next_midnight"],
            "days_with_later_added_keys": c["days_with_later_added_keys"], "later_file_provided_hour": q(c["later_file_hour"])}
    return out


def null_rates(vday: dict, D0: date, D1: date, window: str = "D-14..D-1", cand: str = "i", stops=None) -> dict:
    """暫定の網羅の規則(later_day_arrived)で、各暦日 D をレースの日とみなしたときの NULL の割合(曜日ごと・理由ごと)。成績は使わない。
    stops = (停止の区間, 枠の状態) を渡すと、NULL の日ごとに取得の停止の診断(stop_diag.diagnose_null)を数える(診断だけ)。"""
    import h014_t6_forward as fw
    res: dict = defaultdict(lambda: {"days": 0, "null": 0, "reasons": Counter(), "diagnosis": Counter()})
    D = D0
    while D <= D1:
        why = fw.null_reason(fw.table_at(vday, cand, D, fw.WINDOWS[window][0] + fw.LOOKBACK_DAYS), D, window)
        cell = res[WD[D.weekday()]]
        cell["days"] += 1
        if why:
            cell["null"] += 1
            cell["reasons"][why] += 1
            if stops:
                cell["diagnosis"][stop_diag.diagnose_null(D, why, *stops)] += 1
        D += timedelta(days=1)
    return {wd: {"days": v["days"], "null_days": v["null"], "null_rate": round(v["null"] / v["days"], 3) if v["days"] else None,
                 "reasons": dict(v["reasons"]), "diagnosis": dict(v["diagnosis"]),
                 "small_sample": v["days"] < 5} for wd, v in sorted(res.items(), key=lambda kv: WD.index(kv[0]))}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    if a.out.exists():
        raise SystemExit(f"{a.out} が既にある(上書きしない)")
    conn = sqlite3.connect(f"file:{daily.DB.as_posix()}?mode=ro", uri=True)
    days = load(conn)
    d0 = date.fromisoformat(min(d for d, _k, _c in days))
    today = datetime.now(JST).date()
    d1 = today - timedelta(days=1)
    cls = classify_days(days, d0, d1)
    log = [json.loads(x) for x in (daily.BASE / "fetch_log.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    vers = tr.load_versions(conn, d0, d1)
    conn.close()
    import h014_t6_forward as fw
    vday = fw.by_day(vers)
    D0 = d0 + timedelta(days=15)
    now = datetime.now(JST)
    status = stop_diag.slot_status(log, TRIAL_START, today, now)
    intervals = stop_diag.stop_intervals(status)
    res = {"what": "調教データの提供の状況の記述(網羅の規則を決めるための観測。成績は読まない。判定・規則は変えない)",
           "training_days": [d0.isoformat(), d1.isoformat()], "null_rate_race_days": [D0.isoformat(), today.isoformat()],
           "keys_total": sum(len(g["keys"]) for g in days.values()),
           "class_counts": dict(Counter(cls.values())), "by_weekday_kind": summarize(days, cls),
           "provision_order": provision_order(days), "empty_file_signals": empty_file_signals(log, daily.BASE),
           "null_rate_provisional_rule": null_rates(vday, D0, today, stops=(intervals, status)),
           "slot_status_counts": {sp: dict(Counter(st for (t, s), st in status.items() if s == sp)) for sp in ("SLOP", "WOOD")},
           "stop_intervals": stop_diag.summary(intervals),
           "note": "記録の無い日は、提供の完了を確かめる手段が無いので「確認不能」に分けた(後の日の記録の有無で 2 つ)。"
                   "trial_start より前の行(phase49 照合の取り込み)は取得の時刻が照合の時刻なので、提供の遅れの値は試行の期間の行で読む。",
           "at": datetime.now(JST).isoformat(timespec="seconds")}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("training_days", "keys_total", "class_counts", "provision_order", "empty_file_signals")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
