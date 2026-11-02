"""phase49 の検査(設計 3.3)と、JV-Link との照合の比べ方(設計 2.2)。成績(着順・オッズ)は読まない。

使い方:
  python scripts/training/verify.py internal            3.3 の検査(2019〜2024 だけ)→ reports/phase49_logs/verify_internal.json
  python scripts/training/verify.py compare <生のレコードのファイル> ...   2.2 の照合 → reports/phase49_logs/verify_compare.json
ログの JSON には集計だけを書く(実際のレコードの値は書かない)。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from training import jvdata  # noqa: E402
from training.ingest import DEFAULT_DB, DEFAULT_SRC  # noqa: E402

LOGS = ROOT / "reports" / "phase49_logs"
LAST_YEAR = 2024                     # 3.3: 2025 年以降は数えない
DEV_YEARS = (2021, 2022, 2023, 2024)
WOOD_START = {0: "2021-07-27", 1: "2021-12-07"}
GAP_DAYS = 4


# ---- 3.3 の検査 ----
def internal(db: Path = DEFAULT_DB, keiba_dbs: tuple[Path, ...] = (ROOT / "keiba_hist.db", ROOT / "keiba.db")) -> dict:
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    end = f"{LAST_YEAR}-12-31"
    out: dict = {"range": ["2019-01-01", end], "tables": {}}
    for table, kind in (("training_slope", "HC"), ("training_wood", "WC")):
        rows = c.execute(f"SELECT substr(date,1,4), center, COUNT(*), COUNT(DISTINCT date), SUM(sum_mismatch) FROM {table} "
                         f"WHERE date <= ? GROUP BY 1, 2 ORDER BY 1, 2", (end,)).fetchall()
        out["tables"][kind] = [{"year": y, "center": ce, "rows": n, "days": d, "sum_mismatch": m} for y, ce, n, d, m in rows]
        gaps = []
        for ce in (0, 1):
            days = [r[0] for r in c.execute(f"SELECT DISTINCT date FROM {table} WHERE center=? AND date <= ? ORDER BY date", (ce, end))]
            for a, b in zip(days, days[1:]):
                if (date.fromisoformat(b) - date.fromisoformat(a)).days > GAP_DAYS:
                    gaps.append({"center": ce, "after": a, "next": b})
            if days:
                out["tables"][kind + f"_first_{ce}"] = days[0]
        out["tables"][kind + "_gaps"] = gaps
    log = c.execute("SELECT COUNT(*), SUM(lines), SUM(inserted), SUM(same), SUM(bad), SUM(conflicts) FROM training_ingest_log").fetchone()
    out["ingest_log"] = dict(zip(("files", "lines", "inserted", "same", "bad", "conflicts"), log))
    reasons = Counter()
    for (b,) in c.execute("SELECT bad_reasons FROM training_ingest_log WHERE bad > 0"):
        reasons.update(json.loads(b))
    out["bad_reasons"] = dict(reasons)
    out["conflict_rows"] = c.execute("SELECT COUNT(*) FROM training_conflict").fetchone()[0]
    out["horse_match"] = horse_match(c, keiba_dbs)
    c.close()
    return out


def horse_match(c, keiba_dbs) -> dict:
    """Dev の年ごとに、中央の出走馬の horse_id が調教の記録(その年)にある割合。成績は読まない(出走したかだけ)。"""
    res = {}
    for y in DEV_YEARS:
        ids = {r[0] for t in ("training_slope", "training_wood")
               for r in c.execute(f"SELECT DISTINCT horse_id FROM {t} WHERE date BETWEEN ? AND ?", (f"{y}-01-01", f"{y}-12-31"))}
        horses = set()
        for kdb in keiba_dbs:
            if not Path(kdb).exists():
                continue
            k = sqlite3.connect(f"file:{Path(kdb).as_posix()}?mode=ro", uri=True)
            horses |= {r[0] for r in k.execute(
                "SELECT DISTINCT e.horse_id FROM entries e JOIN races r ON r.race_id=e.race_id WHERE r.date BETWEEN ? AND ? "
                "AND substr(r.race_id,5,2) BETWEEN '01' AND '10' AND e.horse_id IS NOT NULL", (f"{y}-01-01", f"{y}-12-31"))}
            k.close()
        res[str(y)] = {"runners": len(horses), "matched": len(horses & ids),
                       "rate": round(len(horses & ids) / len(horses), 4) if horses else None}
    return res


# ---- 2.2 の照合 ----
_PROVIDED = re.compile(r"(\d{14})\.jvd$", re.I)


def provided_at(filename: str) -> str | None:
    """JV-Link のファイル名の末尾 14 桁(提供の時刻と読む。例 HCEW2026091620260916103013.jvd)。読めなければ None。"""
    m = _PROVIDED.search(filename or "")
    return m.group(1) if m else None


def reduce_jv(records: list[tuple[str, str]]) -> tuple[dict, dict]:
    """(filename, 生のレコード) を読んだ順に → キーごとの最後の版。区分 0 ならそのキーを除く。
    戻り値 ({(種類, トレセン, 日付): {キー: (本体, filename)}}, 統計)。"""
    last: dict = {}
    stats = Counter()
    versions = Counter()
    for fname, rec in records:
        kind, div, _made, body = jvdata.strip_header(rec)
        if kind not in ("HC", "WC"):
            continue
        stats[f"records_{kind}"] += 1
        key = (kind, body[0], body[1:9], body[9:13], body[13:23])
        versions[key] += 1
        if div == "0":
            stats["deleted"] += 1
        last[key] = (div, body, fname)
    stats["keys_with_versions"] = sum(1 for v in versions.values() if v > 1)
    out: dict = defaultdict(dict)
    for key, (div, body, fname) in last.items():
        if div == "0":
            continue
        kind, ce, ymd = key[0], key[1], key[2]
        out[(kind, int(ce), f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}")][key] = (body, fname)
    return dict(out), dict(stats)


def compare(jv: dict, target: dict, day_from: str, day_to: str, target_mtime: dict | None = None) -> dict:
    """jv: reduce_jv の結果。target: {(種類, トレセン, 日付): set(本体)}。比べる日は day_from〜day_to(両端を含む)。
    target_mtime: {(種類, トレセン, 日付): 'YYYYMMDDhhmmss'}。JV-Link の行の提供の時刻がそれより後なら「TARGET の作成の後の訂正」。"""
    res = Counter({k: 0 for k in ("days", "rows_matched", "only_jv_late", "only_jv", "only_target")})
    detail = []
    days = sorted({k for k in set(jv) | set(target) if day_from <= k[2] <= day_to})
    for k in days:
        jrows = {b: f for b, f in jv.get(k, {}).values()}
        trows = target.get(k, set())
        only_jv = set(jrows) - trows
        only_t = trows - set(jrows)
        late = {b for b in only_jv if target_mtime and provided_at(jrows[b]) and provided_at(jrows[b]) > target_mtime.get(k, "99999999999999")}
        res["days"] += 1
        res["rows_matched"] += len(set(jrows) & trows)
        res["only_jv_late"] += len(late)
        res["only_jv"] += len(only_jv - late)
        res["only_target"] += len(only_t)
        if (only_jv - late) or only_t:
            detail.append({"kind": k[0], "center": k[1], "date": k[2], "only_jv": len(only_jv - late), "only_target": len(only_t)})
    res["ok"] = int(res["days"] > 0 and res["only_jv"] == 0 and res["only_target"] == 0)  # 比べた日が 0 なら合格にしない
    return {**dict(res), "mismatch_days": detail}


def load_target(src: Path, day_from: str, day_to: str) -> tuple[dict, dict]:
    out, mtime = {}, {}
    for p in src.glob("*/*/*.DAT"):
        try:
            kind, ce, d = jvdata.file_meta(p.name)
        except jvdata.ParseError:
            continue
        if day_from <= d <= day_to:
            out[(kind, ce, d)] = {ln for ln in p.read_bytes().decode("cp932").splitlines() if ln}
            mtime[(kind, ce, d)] = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y%m%d%H%M%S")
    return out, mtime


def read_raw(paths: list[Path]) -> list[tuple[str, str]]:
    """jv_fetch.ps1 の出力(1 行 = filename<TAB>レコード、cp932)。"""
    recs = []
    for p in paths:
        for ln in p.read_bytes().decode("cp932").splitlines():
            if "\t" in ln:
                f, r = ln.split("\t", 1)
                recs.append((f, r))
    return recs


def main(argv: list[str]) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    if argv and argv[0] == "internal":
        res = internal()
        (LOGS / "verify_internal.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: res[k] for k in ("ingest_log", "bad_reasons", "conflict_rows", "horse_match")}, ensure_ascii=False, indent=1))
        return 0 if res["conflict_rows"] == 0 else 1
    if argv and argv[0] == "compare":
        recs = read_raw([Path(a) for a in argv[1:]])
        jv, stats = reduce_jv(recs)
        days = sorted(k[2] for k in jv)
        if not days:
            print("JV-Link のレコードが無い")
            return 1
        day_from = (date.fromisoformat(days[0]) + timedelta(days=7)).isoformat()
        target, mtime = load_target(DEFAULT_SRC, day_from, days[-1])
        day_to = max(k[2] for k in target) if target else days[-1]
        res = {"jv_stats": stats, "range": [day_from, day_to], **compare(jv, target, day_from, day_to, mtime)}
        if not stats.get("deleted") and not stats.get("keys_with_versions"):
            res["note"] = "範囲の中に区分 0・訂正の版が無かった。削除・訂正の扱いは確認できない"
        (LOGS / "verify_compare.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "mismatch_days"}, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
