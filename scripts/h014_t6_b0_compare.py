"""phase76 B0: JV-Link(phase49 照合の生のファイル)と TARGET の表(keiba_training.db の training_slope・training_wood)で、
馬 × 日の T6(窓 D−14〜D−1 の坂路・ウッドの f4 が NULL でない記録の数)を突き合わせる(ユーザーの承認 2026-10-16、Q4)。

- 読むのは調教の行だけ(着順・払戻・オッズ・予測は読まない)。レースの表も読まない(馬 × 日の単位)。
- JV-Link 側はキーごとの最後の版(区分 0 は除く。phase49 verify.reduce_jv と同じ)。TARGET の表は最終の版。
- 出力は集計だけ(reports/h014_logs/b0_compare.json。個々の馬・記録の値は書かない)。出力があれば止まる(1 回だけ)。
- この結果だけで調教の特徴の有効性・予測の性能を結論しない。

使い方: python scripts/h014_t6_b0_compare.py data/raw/jravan/phase49_verify/SLOP_20261010030104.txt data/raw/jravan/phase49_verify/WOOD_20261010030104.txt
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import jvdata, verify  # noqa: E402

TRAIN_DB = ROOT / "keiba_training.db"
OUT = ROOT / "reports" / "h014_logs" / "b0_compare.json"
WIN = (14, 1)


class StopError(RuntimeError):
    pass


def jv_records(recs: list[tuple[str, str]]) -> dict:
    """{(種類, トレセン, 日付, 時刻, 馬): f4 があるか}(キーごとの最後の版、区分 0 を除く)。"""
    reduced, _stats = verify.reduce_jv(recs)
    out = {}
    for (kind, ce, d), rows in reduced.items():
        for _key, (body, _f) in rows.items():
            p = jvdata.parse_line(kind, body)
            out[(kind, int(ce), p["date"], p["time"], p["horse_id"])] = p["f4"] is not None
    return out


def target_records(conn, d0: str, d1: str) -> dict:
    out = {}
    for kind, table in (("HC", "training_slope"), ("WC", "training_wood")):
        for ce, d, t, h, f4 in conn.execute(f"SELECT center, date, time, horse_id, f4 FROM {table} WHERE date BETWEEN ? AND ?", (d0, d1)):
            out[(kind, int(ce), d, t, h)] = f4 is not None
    return out


def record_match(jv: dict, tg: dict) -> dict:
    both = set(jv) & set(tg)
    return {"both": len(both), "only_jv": len(set(jv) - set(tg)), "only_target": len(set(tg) - set(jv)),
            "f4_null_mismatch": sum(1 for k in both if jv[k] != tg[k])}


def t6_matrix(recs: dict, horses: list[str], d0: date, ndays: int) -> tuple[np.ndarray, np.ndarray]:
    """(馬 × 日) の f4 がある記録の数と、記録(f4 を問わない)の数。"""
    hi = {h: i for i, h in enumerate(horses)}
    cnt = np.zeros((len(horses), ndays), np.int32)
    anyr = np.zeros((len(horses), ndays), np.int32)
    for (_k, _c, d, _t, h), has_f4 in recs.items():
        j = (date.fromisoformat(d) - d0).days
        if 0 <= j < ndays:
            anyr[hi[h], j] += 1
            cnt[hi[h], j] += int(has_f4)
    return cnt, anyr


def window_sum(m: np.ndarray, a: int, b: int) -> np.ndarray:
    """列 D(0 始まりの日の番号)について m[:, D−a .. D−b] の和。D は a〜ndays の範囲(列 = D − a)。"""
    c = np.concatenate([np.zeros((m.shape[0], 1), np.int64), np.cumsum(m, axis=1, dtype=np.int64)], axis=1)
    nd = m.shape[1]
    D = np.arange(a, nd + b)                  # D−a ≥ 0 かつ D−b ≤ nd−1
    return c[:, D - b + 1] - c[:, D - a]


def compare(jv: dict, tg: dict, d0: str, d1: str) -> dict:
    jv = {k: v for k, v in jv.items() if d0 <= k[2] <= d1}
    tg = {k: v for k, v in tg.items() if d0 <= k[2] <= d1}
    horses = sorted({k[4] for k in jv} | {k[4] for k in tg})
    start = date.fromisoformat(d0)
    nd = (date.fromisoformat(d1) - start).days + 1
    a, b = WIN
    cj, aj = t6_matrix(jv, horses, start, nd)
    ct, at = t6_matrix(tg, horses, start, nd)
    tj, tt = window_sum(cj, a, b), window_sum(ct, a, b)
    present = (window_sum(aj, a, b) + window_sum(at, a, b)) > 0
    diff = (tj - tt)[present]
    dist = Counter(int(x) for x in np.clip(diff, -3, 3))
    return {"range_days": [d0, d1], "judge_days": [(start + timedelta(days=a)).isoformat(), (start + timedelta(days=nd - 1 + b)).isoformat()],
            "horses": len(horses), "records": record_match(jv, tg), "horse_days": int(present.sum()),
            "t6_equal": int((diff == 0).sum()), "t6_equal_rate": float((diff == 0).mean()) if diff.size else None,
            "diff_jv_minus_target_clipped": {str(k): v for k, v in sorted(dist.items())}}


def sha256(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(argv: list[str]) -> int:
    if OUT.exists():
        raise StopError("b0_compare.json が既にある(1 回だけ)")
    paths = [Path(a) for a in argv]
    if not paths:
        raise StopError(__doc__)
    jv = jv_records(verify.read_raw(paths))
    jdays = sorted({k[2] for k in jv})
    conn = sqlite3.connect(f"file:{TRAIN_DB.as_posix()}?mode=ro", uri=True)
    tmax = max(conn.execute(f"SELECT MAX(date) FROM {t}").fetchone()[0] for t in ("training_slope", "training_wood"))
    d0 = (date.fromisoformat(jdays[0]) + timedelta(days=7)).isoformat()   # phase49 照合と同じ(最初の 7 日は除く)
    d1 = min(jdays[-1], tmax)
    tg = target_records(conn, d0, d1)
    conn.close()
    res = {"what": "phase76 B0: 馬 × 日の T6 の突き合わせ(調教の行だけ。成績は読まない)", **compare(jv, tg, d0, d1),
           "jv_files": {p.name: sha256(p) for p in paths}, "target_db": TRAIN_DB.name,
           "at": datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except StopError as exc:
        print(f"止めた: {exc}", file=sys.stderr)
        raise SystemExit(2)
