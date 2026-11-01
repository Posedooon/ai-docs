"""phase183 地方の「◎ の複勝 1 点」と買い目A の前向きの比べ(R4 の候補、reports/phase183_nar_place_trial_design.md)。読み取りのみ・ネットワークなし。

使い方:
  python scripts/nar_place_trial.py register --n N   登録(1 回)。始まり = 登録の日の翌日。reports/phase183_logs/registration.json
  python scripts/nar_place_trial.py verify            スクリプトの sha256 が登録と同じか
  python scripts/nar_place_trial.py counts            件数・届く見込みの日・記録の抜け・壊れた行だけ(払戻・回収率は出さない)
  python scripts/nar_place_trial.py look              判断(1 回)。N に届いていて、台帳に「phase183 look の開始」の行があるとき

- 対象 = T−10 の記録の判定が買い・少額のレース。清算できたレースを (日付・発走時刻・race_id) の順に並べ、最初の N だけを使う。
- 主 = 同じレースの「◎ の複勝の回収率 − 買い目A の回収率」(確定の払戻)の両側 98.75% 区間。下限 > 0 なら主を替える案を出す。
- 副(判断に使わない): ◎ の複勝 − 1 番人気の複勝(記録の時点の人気)、見送りを含む全レース、判定ごと。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import Counter
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_place_trial as spt  # noqa: E402

LOG = ROOT / "reports" / "phase183_logs"
REG = LOG / "registration.json"
LOOK = LOG / "look.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
NAR_DB = ROOT / "keiba_nar.db"
LEVEL = 0.9875  # 両側。年の上限 4 本で割った水準を登録の時点で固定(設計 1 章)
END_LIMIT = "2027-04-30"  # これまでに N に届かなければ判断しない
MODULES = ("scripts/site_place_trial.py", "scripts/nar_place_trial.py")
LOOK_MARK = "phase183 look の開始"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def register(n: int, today: str | None = None) -> dict:
    if REG.exists():
        raise SystemExit(f"{REG} がある(登録は 1 回)")
    today = today or datetime.now().date().isoformat()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    reg = {"note": "phase183 の登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
           "registered_at": datetime.now().astimezone().isoformat(timespec="seconds"), "head": head,
           "start_date": (_date.fromisoformat(today) + timedelta(days=1)).isoformat(), "end_limit": END_LIMIT,
           "n_target": n, "level": LEVEL, "verdicts": list(spt.VERDICTS), "t_minus_minutes": 10,
           "rule": "同じレースの ◎ の複勝の回収率 − 買い目A の回収率(確定の払戻)の両側 98.75% 区間(開催日のまとまり・デルタ法)の下限 > 0",
           "modules": {m: sha(ROOT / m) for m in MODULES}}
    LOG.mkdir(parents=True, exist_ok=True)
    REG.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def load_reg() -> dict:
    if not REG.exists():
        raise SystemExit("登録が無い(register を先に)")
    return json.loads(REG.read_text(encoding="utf-8"))


def verify(reg: dict) -> list[str]:
    return [m for m, h in reg["modules"].items() if sha(ROOT / m) != h]


def settled(reg: dict, conn, today: str) -> tuple[list[tuple[dict, dict]], dict, Counter]:
    """始まり〜min(今日, 終わりの上限) の記録と清算。返り値 ([(行, 清算)], 記録の数, 外した理由)。"""
    end = min(today, reg["end_limit"])
    recs, st = spt.load_records(reg["start_date"], end)
    out, why = [], Counter()
    for rec in sorted(recs.values(), key=spt.order_key):
        s = spt.settle(conn, rec)
        if s["status"] != "ok":
            why[s["status"]] += 1
        out.append((rec, s))
    return out, st, why


def coverage(conn, reg: dict, today: str, recorded: set[str]) -> dict:
    """発走前の予想のあるレースのうち、T−10 の記録があるレースの割合。"""
    try:
        rids = {r[0] for r in conn.execute("SELECT DISTINCT race_id FROM nar_predictions WHERE race_date BETWEEN ? AND ? AND post_hoc = 0",
                                           (reg["start_date"], min(today, reg["end_limit"])))}
    except sqlite3.OperationalError:
        return {"predicted": None}
    return {"predicted": len(rids), "with_t10_record": len(rids & recorded),
            "rate": round(len(rids & recorded) / len(rids), 4) if rids else None}


def target_rows(rows: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
    return [(r, s) for r, s in rows if r["verdict"] in spt.VERDICTS and s["status"] == "ok"]


def counts(today: str | None = None) -> dict:
    reg = load_reg()
    today = today or datetime.now().date().isoformat()
    conn = sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True, timeout=10)
    rows, st, why = settled(reg, conn, today)
    cov = coverage(conn, reg, today, {r["race_id"] for r, _s in rows})
    conn.close()
    tg = target_rows(rows)
    n = reg["n_target"]
    days = sorted({r["date"] for r, _s in tg})
    reached = tg[n - 1][0]["date"] if len(tg) >= n else None
    per_day = len(tg) / len(days) if days else None
    eta = None
    if reached is None and per_day:
        eta = (_date.fromisoformat(days[-1]) + timedelta(days=int((n - len(tg)) / per_day * 1.15) + 1)).isoformat()  # 開催の無い日を 15% 見込む
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "start_date": reg["start_date"], "n_target": n,
           "target_races": len(tg), "reached_on": reached, "eta": eta, "records": st, "coverage": cov,
           "excluded": dict(why), "verdicts": dict(Counter(r["verdict"] for r, _s in rows)), "changed_modules": verify(reg)}
    LOG.mkdir(parents=True, exist_ok=True)
    with (LOG / "counts.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False) + "\n")
    return out


def look(today: str | None = None) -> dict:
    if LOOK.exists():
        raise SystemExit(f"{LOOK} がある(判断は 1 回)")
    reg = load_reg()
    if LOOK_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"oos_ledger に「{LOOK_MARK}」の行が無い(先に書いてコミット)")
    today = today or datetime.now().date().isoformat()
    conn = sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True, timeout=10)
    rows, st, why = settled(reg, conn, today)
    conn.close()
    tg = target_rows(rows)
    n = reg["n_target"]
    if len(tg) < n:
        raise SystemExit(f"N に届いていない({len(tg)} / {n})")
    use = tg[:n]
    main = spt.paired_diff([(r["date"], s["place"], s["plan"]) for r, s in use], reg["level"])
    fav = [(r["date"], s["place"], s["fav"]) for r, s in use if s["fav"]]
    allv = [(r["date"], s["place"], s["plan"]) for r, s in rows if s["status"] == "ok" and r["date"] <= use[-1][0]["date"]]
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "registration_sha256": sha(REG),
           "changed_modules": verify(reg), "period": [use[0][0]["date"], use[-1][0]["date"]],
           "main_place_minus_plan": main, "adopt": main["lo"] is not None and main["lo"] > 0,
           "sub_place_minus_fav_place": spt.paired_diff(fav, 0.95),
           "sub_all_verdicts_place_minus_plan": spt.paired_diff(allv, 0.95),
           "sub_by_verdict": {v: spt.paired_diff([(r["date"], s["place"], s["plan"]) for r, s in use if r["verdict"] == v], 0.95)
                              for v in spt.VERDICTS},
           "records": st, "excluded": dict(why)}
    LOOK.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase183 地方の ◎ の複勝 1 点と買い目A の前向きの比べ")
    ap.add_argument("cmd", choices=("register", "verify", "counts", "look"))
    ap.add_argument("--n", type=int)
    a = ap.parse_args(argv)
    if a.cmd == "register":
        if not a.n or a.n <= 0:
            raise SystemExit("--n が要る")
        out = register(a.n)
    elif a.cmd == "verify":
        out = {"changed_modules": verify(load_reg())}
    elif a.cmd == "counts":
        out = counts()
    else:
        out = look()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
