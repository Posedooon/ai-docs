"""phase242 の表の道具(設計 reports/phase242_table_design.md v1.1)。読むだけ。送り手と購入の部品は import しない・呼ばない。

  python scripts/late_drop_table.py report   券種ごとに、返還を除いた結果つきの選んだ点が 20・50 に届いたら 1 回だけ表を作る。
                                             届かなければ券種ごとの点の数だけを返し、何も書かない。

- 元: data/late_drop/decisions_<日>.jsonl(日 ≥ 2026-11-14)の kind = decision の行。レースごとに最後の行の上の段の chosen
  (type と整数の nums)。mode が live = 本番、dry・late・none = 記録だけ。単勝の表には送る点(send)を添える(買えたかは見ない)。
- 結果つき: その券種の payouts の行があり、entries に着順が 1 頭以上ある。点に取消・除外の馬(着順も確定の単勝も無い)がいれば
  返還として数えない。競走中止は外れ。組は payouts の組を整数に直して比べる(馬連は小さい順、馬単は着順の順)。
- 表(100 円 1 点): 点の数・返還・的中・払戻の計・回収率・一番大きい 1 本・その 1 点を除いた回収率。検定はしない。
- 自分の sha256 が reports/phase242_logs/table_registration.json と同じときだけ表を作る。書くのは表を作ったときだけ
  (data/late_drop/table_runs.jsonl に 1 行、reports/phase242_logs/table_<券種>_<look>.json)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
THIS = Path(__file__).resolve()
BASE = ROOT / "data" / "late_drop"
LOGS = ROOT / "reports" / "phase242_logs"
REG = LOGS / "table_registration.json"
REG_KEY = "scripts/late_drop_table.py"
DB = ROOT / "keiba.db"
JST = timezone(timedelta(hours=9))
COUNT_FROM = "2026-11-14"
LOOKS = (20, 50)
TYPES = {"TANSYO": "単勝", "UMAREN": "馬連", "UMATAN": "馬単"}
GROUPS = ("all", "live", "record_only")
NOTE = "配当は確定の払戻(100 円 1 点)。検定はしない。20〜50 点は高配当 1 本で見え方が大きく変わる"


def file_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---- 記録 ------------------------------------------------------------------------------------------
def decision_rows(base: Path = BASE, count_from: str = COUNT_FROM) -> tuple[dict[str, dict], dict[str, str]]:
    """(レース → 最後の決めの行, 読んだファイル → sha256)。読めない行は飛ばす。"""
    last: dict[str, dict] = {}
    shas: dict[str, str] = {}
    for p in sorted(Path(base).glob("decisions_*.jsonl")):
        if p.stem.split("_", 1)[1] < count_from:
            continue
        raw = p.read_bytes()
        shas[p.name] = hashlib.sha256(raw).hexdigest()
        for line in raw.decode("utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("kind") == "decision" and r.get("race_id"):
                last[r["race_id"]] = r
    return last, shas


def points(rows: dict[str, dict], field: str = "chosen") -> list[dict]:
    """行の chosen(または send)の点。nums は記録の順のまま(馬単は 1 着 → 2 着)。"""
    out = []
    for rid, r in sorted(rows.items()):
        group = "live" if r.get("mode") == "live" else "record_only"
        for c in r.get(field) or []:
            if not isinstance(c, dict) or c.get("type") not in TYPES:
                continue
            try:
                nums = tuple(int(x) for x in c.get("nums") or [])
            except (TypeError, ValueError):
                continue
            if nums:
                out.append({"type": c["type"], "race_id": rid, "nums": nums, "group": group})
    return out


# ---- 結果(読み取り専用) --------------------------------------------------------------------------------
def _ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)


def race_state(rids: list[str], db: Path = DB) -> tuple[dict[str, set], set[str], set[tuple[str, int]]]:
    """(レース → 払戻の行のある券種の名前, 着順が 1 頭以上あるレース, 取消・除外の (レース, 馬番))。当たりは読まない。"""
    if not rids or not Path(db).exists():
        return {}, set(), set()
    c = _ro(db)
    try:
        q = ",".join("?" * len(rids))
        kinds: dict[str, set] = {}
        for rid, bt in c.execute(f"SELECT DISTINCT race_id, bet_type FROM payouts WHERE race_id IN ({q})", rids):
            kinds.setdefault(rid, set()).add(bt)
        finished: set[str] = set()
        gone: set[tuple[str, int]] = set()
        for rid, n, f, o in c.execute(f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", rids):
            if f is not None:
                finished.add(rid)
            elif o is None and n is not None:
                gone.add((rid, int(n)))
    finally:
        c.close()
    return kinds, finished, gone


def usable(pts: list[dict], kinds: dict, finished: set, gone: set) -> tuple[list[dict], list[dict]]:
    """(結果つきで数える点, 返還の点)。結果の無いレースの点はどちらにも入れない。"""
    ok, refund = [], []
    for p in pts:
        if TYPES[p["type"]] not in kinds.get(p["race_id"], ()) or p["race_id"] not in finished:
            continue
        (refund if any((p["race_id"], n) in gone for n in p["nums"]) else ok).append(p)
    return ok, refund


def payouts(rids: list[str], db: Path = DB) -> dict[tuple, int]:
    """(レース, 券種の名前, 整数の組) → 払戻(100 円あたり)。門を通った後にだけ呼ぶ。"""
    if not rids:
        return {}
    c = _ro(db)
    try:
        q = ",".join("?" * len(rids))
        out: dict[tuple, int] = {}
        for rid, bt, comb, y in c.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                          "AND bet_type IN ('単勝', '馬連', '馬単')", rids):
            try:
                nums = tuple(int(x) for x in str(comb).replace(" ", "").split("-"))
            except ValueError:
                continue
            k = (rid, bt, tuple(sorted(nums)) if bt == "馬連" else nums)
            out[k] = out.get(k, 0) + int(y or 0)
    finally:
        c.close()
    return out


def key_of(p: dict) -> tuple:
    return (p["race_id"], TYPES[p["type"]], tuple(sorted(p["nums"])) if p["type"] == "UMAREN" else p["nums"])


# ---- 表 --------------------------------------------------------------------------------------------
def tally(ok: list[dict], refund: list[dict], pays: dict) -> dict:
    ys = [pays.get(key_of(p), 0) for p in ok]
    n, pay, top = len(ys), sum(ys), max(ys, default=0)
    return {"n": n, "refund": len(refund), "hits": sum(1 for y in ys if y > 0), "pay": pay,
            "roi": round(pay / (100 * n), 4) if n else None, "top": top,
            "roi_without_top": round((pay - top) / (100 * (n - 1)), 4) if n > 1 else None}


def table(ok: list[dict], refund: list[dict], pays: dict) -> dict:
    """全部・本番・記録だけ の 3 つ。"""
    def pick(lst, g):
        return [p for p in lst if g == "all" or p["group"] == g]
    return {g: tally(pick(ok, g), pick(refund, g), pays) for g in GROUPS}


def registered(reg: Path = REG, tool: Path = THIS) -> str | None:
    """表を作ってよければ None、だめなら理由。"""
    try:
        want = (json.loads(Path(reg).read_text(encoding="utf-8")).get("modules") or {}).get(REG_KEY)
    except (OSError, ValueError, AttributeError):
        return "登録のファイルを読めない"
    if not want:
        return "登録に道具の sha256 が無い"
    if want != file_sha(tool):
        return "道具の sha256 が登録と違う"
    return None


def report(base: Path = BASE, db: Path = DB, logs: Path = LOGS, reg: Path = REG, tool: Path = THIS,
           now=lambda: datetime.now(JST)) -> dict:
    rows, shas = decision_rows(base)
    chosen, send = points(rows, "chosen"), points(rows, "send")
    kinds, finished, gone = race_state(sorted({p["race_id"] for p in chosen + send}), db)
    ok, refund = usable(chosen, kinds, finished, gone)
    n_res = {t: sum(1 for p in ok if p["type"] == t) for t in TYPES}
    runs_p = Path(base) / "table_runs.jsonl"
    runs = [json.loads(x) for x in runs_p.read_text(encoding="utf-8").splitlines() if x.strip()] if runs_p.exists() else []
    done = {(r.get("type"), r.get("look")) for r in runs}
    due = {}
    for t in TYPES:
        k = next((k for k in LOOKS if (t, k) not in done and n_res[t] >= k), None)
        if k is not None:
            due[t] = k
    head = {"with_results": n_res, "refund": {t: sum(1 for p in refund if p["type"] == t) for t in TYPES},
            "looks_done": sorted(f"{t}:{k}" for t, k in done)}
    if not due:
        return {"ran": False, **head}
    why = registered(reg, tool)
    if why:
        return {"ran": False, "why": why, **head}
    s_ok, s_refund = usable([p for p in send if p["type"] == "TANSYO"], kinds, finished, gone)
    pays = payouts(sorted({p["race_id"] for p in ok + s_ok}), db)
    at = now().isoformat(timespec="seconds")
    tool_sha = file_sha(tool)
    Path(logs).mkdir(parents=True, exist_ok=True)
    Path(base).mkdir(parents=True, exist_ok=True)
    made = {}
    for t, k in due.items():
        out = {"type": t, "look": k, "at": at, "with_results": n_res[t],
               "table": table([p for p in ok if p["type"] == t], [p for p in refund if p["type"] == t], pays),
               "note": NOTE, "tool_sha256": tool_sha, "decisions_sha256": shas}
        if t == "TANSYO":
            out["send"] = table(s_ok, s_refund, pays)
        f = Path(logs) / f"table_{t}_{k}.json"
        f.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        with open(runs_p, "a", encoding="utf-8") as fp:
            fp.write(json.dumps({"type": t, "look": k, "at": at, "with_results": n_res[t], "file": f"reports/phase242_logs/{f.name}",
                                 "tool_sha256": tool_sha, "decisions_sha256": shas}, ensure_ascii=False) + "\n")
        made[t] = out
    return {"ran": True, **head, "made": made}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase242 の表の道具(読むだけ)")
    ap.add_argument("cmd", choices=("report",))
    ap.parse_args(argv)
    print(json.dumps(report(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
