"""phase306 追いの確かめ: 何も植えない世界で引き直して、2a・2b の手順が P-有望 になる回数を数える(設計 6 章。結果とは合わせない)。

道具のコードの reviewer(2026-11-17)の指摘「引き直しの世界は『市場 + 32 個』なので、G が市場の点を拾えば、何も植えなくても
2b が P-有望 になりうる」への確かめ。道具 scripts/phase306_nar_going.py は変えず、その関数をそのまま呼ぶ(counts と同じ類の計算)。

  uv run python reports/phase306_logs/null_check.py            平日の 07:30〜21:30
  uv run python reports/phase306_logs/null_check.py --night-ok  夜に動かす(ユーザーが今夜と言ったときだけ。時刻の決まりだけ外す)

読み(先に決めた): P-有望 が 10 回中 2 回以上出た手順は、見つかる割合を使わない(run で届かなければ「判定できない」)。
"""
import argparse
import json
import pickle
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import phase306_nar_going as p  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

SEEDS = tuple(range(1000, 1010))  # counts(0〜29)・estimate(10000)と重ならない
FLAG = 2  # この回数以上で「見つかる割合を使わない」


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--night-ok", action="store_true")
    ap.add_argument("--db", default=str(nm.NAR_DB))
    ap.add_argument("--counts", default=str(p.OUT_DIR / "counts.json"))
    ap.add_argument("--out", default=str(Path(__file__).with_name("null_check.json")))
    ap.add_argument("--no-jra", action="store_true")
    ap.add_argument("--n-boot", type=int, default=p.N_BOOT)
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    out_path = Path(a.out)
    if out_path.exists():
        sys.exit("null_check.json が既にある(1 回だけ)")
    if a.night_ok:  # 時刻の決まりだけ外す。未コミットと確約の残りは道具と同じ基準
        free = p.commit_free_gb()
        if free is not None and free < p.MIN_COMMIT_GB:
            sys.exit(f"確約の残りが {free}GB")
        guard = {"checked_at": p.now_iso(), "commit_free_gb": free, "night_ok": True, "paddock_stop": p.PADDOCK_STOP.exists()}
    else:
        guard = p.resource_guard(False)
    if p.git_dirty():
        sys.exit("使うコード・config に未コミットの変更がある")
    t0 = time.monotonic()
    counts = json.loads(Path(a.counts).read_text(encoding="utf-8"))
    art, data, _prod = p._prepare(False, Path(a.db), () if a.no_jra else nm.JRA_DBS, log=lambda s: print(s, flush=True))
    if p.data_hashes(data)["race_id_sha256"] != counts["race_id_sha256"]:
        sys.exit("入力が counts の時点と違う")
    l2, cal = float(art.model["l2"]), art.calibration
    g_cols = [p.G_NAMES.index(n) for n in counts["g_cols"]]
    s = p.world(data, l2, g_cols)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        path = str(Path(td) / "sim.pkl")
        with open(path, "wb") as f:
            pickle.dump({"data": data, "s_world": s, "plants": [{"col": "植えない", "delta": np.zeros(data.mask.shape), "c": 0.0}],
                         "l2": l2, "g_cols": g_cols, "lam2": cal["lam2"], "lam3": cal["lam3"], "n_boot": a.n_boot},
                        f, protocol=pickle.HIGHEST_PROTOCOL)
        with ProcessPoolExecutor(max_workers=4, initializer=p._worker_init, initargs=(path,)) as ex:
            results = list(ex.map(p.sim_one, [(0, seed) for seed in SEEDS]))
    hits = {k: int(sum(r[k] for r in results)) for k in p.PAIRS}
    out = {"at": p.now_iso(), "commit": p.git_head(), "guard": guard, "seeds": list(SEEDS), "results": results, "hits": hits,
           "flag_at": FLAG, "use_detection": {k: hits[k] < FLAG for k in p.PAIRS}, "elapsed_sec": round(time.monotonic() - t0, 1)}
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(json.dumps({"hits": hits, "use_detection": out["use_detection"], "elapsed_sec": out["elapsed_sec"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
