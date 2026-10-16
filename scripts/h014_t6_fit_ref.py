"""H014-T6 の比べる相手のモデルの学習(phase76 設計 v1.1 の 3・6・7 章)。実データでの学習は別の承認の後に 1 回だけ。

使い方: python scripts/h014_t6_fit_ref.py --run    (出力 reports/h014_logs/ref_model.json があれば止まる)

- 主: 市場の列(phase37 の物差し)+ v2 の 41 特徴の条件付きロジット。補助の分析 10 用: 市場の列 + A1(判定に使わない)。
- 学習は Dev 2021〜2024 の 4 年をまとめて 1 回(交差ではない、U9)。段の重み (1, 0.5, 0.25)・l2 0.001 は登録案 3.3 が正で、
  学習の関数(h009.fit_cl)の値と違えば学習せず止める。
- 学習の行は 2024-12-31 まで。v2 の特徴のコードのコミットと model_freeze との照合の結果を出力に入れる。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402

OUT = ROOT / "reports" / "h014_logs" / "ref_model.json"
DEV = ("2021-01-01", "2024-12-31")
STAGE_SPEC = (1.0, 0.5, 0.25)
L2_SPEC = 0.001
V2_CODE = ROOT / "src" / "keiba_ai" / "model_v2.py"


class StopError(RuntimeError):
    pass


def check_spec(stage=None, l2=None) -> None:
    stage = hp.STAGE if stage is None else stage
    l2 = hp.L2 if l2 is None else l2
    if tuple(stage) != STAGE_SPEC or l2 != L2_SPEC:
        raise StopError(f"学習の関数の段の重み {tuple(stage)}・l2 {l2} が登録案 3.3 の (1, 0.5, 0.25)・0.001 と違う")


def X_of(r, kind: str) -> np.ndarray:
    return np.hstack([hp.mkt_cols(r), r.X if kind == "v2" else r.a1[:, None]])


def data_hash(races, kind: str) -> str:
    h = hashlib.sha256()
    for r in races:
        h.update(r.race_id.encode())
        h.update(np.ascontiguousarray(X_of(r, kind), dtype=np.float64).tobytes())
        h.update(np.ascontiguousarray(r.top3, dtype=np.float64).tobytes())
    return h.hexdigest()


def fit(races, kind: str, fit_cl=None) -> dict:
    fit_cl = fit_cl or hp.fit_cl
    m = fit_cl(hp.stack(races, [X_of(r, kind) for r in races]))
    names = ["log_exp3", "log_qwin"] + (list(hp.V2N) if kind == "v2" else ["a1"])
    return {"kind": kind, "columns": names, "coef": [float(x) for x in m["coef"]], "mean": [float(x) for x in m["mean"]],
            "std": [float(x) for x in m["std"]], "races": len(races), "data_sha256": data_hash(races, kind)}


def git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def freeze_check() -> list[str]:
    import m003_group_compare as mg
    return mg.freeze_mismatches()


def run(build=None, out: Path = OUT, fit_cl=None, freeze=freeze_check, now: datetime | None = None) -> dict:
    if Path(out).exists():
        raise StopError("ref_model.json が既にある(学習は 1 回だけ)")
    check_spec()
    bad = freeze()
    if bad:
        raise StopError(f"model_freeze と違うファイルがある: {bad}")
    if build is None:
        import h010_jockey_condition as hj
        build = hj.build
    races, _k, _r = build(DEV[1])
    races = [r for r in races if DEV[0] <= r.date <= DEV[1]]
    if not races or max(r.date for r in races) > DEV[1]:
        raise StopError("学習の行が Dev の外にある")
    rec = {"spec": {"stage": list(STAGE_SPEC), "l2": L2_SPEC, "dev": list(DEV)},
           "main_v2": fit(races, "v2", fit_cl), "aux_a1": fit(races, "a1", fit_cl),
           "max_race_date": max(r.date for r in races), "head": git("rev-parse", "HEAD"),
           "v2_code_commit": git("log", "-1", "--format=%H", "--", V2_CODE.relative_to(ROOT).as_posix()),
           "model_freeze_mismatch": bad,
           "at": (now or datetime.now(timezone(timedelta(hours=9)))).isoformat(timespec="seconds")}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", action="store_true", required=True)
    ap.parse_args(argv)
    rec = run()
    print(json.dumps({k: rec[k] for k in ("max_race_date", "head", "v2_code_commit")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except StopError as exc:
        print(f"止めた: {exc}", file=sys.stderr)
        raise SystemExit(2)
