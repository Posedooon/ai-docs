"""phase93 連番の補正の倍率(reports/phase93_adjacent_adj_design.md)。読み取りのみ・ネットワークなし。

隣の馬番の組の種類(内か中外か × 隊列の予想 2頭とも前 / その他 / 2頭とも後 / 予想なし)ごとに、
「2 頭とも 3着内 ÷ Harville の確率」を、同じ確率の帯の間隔 5 以上の組の同じ比で割った倍率(帯は隣の組の構成で重みづけ)。
地方 2024-01〜2026-06(補正に使う)と中央 2021〜2024(凍結の解除の後の材料、記録だけ)。phase92 の組の行をそのまま使う。
使い方: python scripts/phase93_adjacent_calib.py → reports/phase93_logs/calib.json(あれば止まる)
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import market_lore_check as ml  # noqa: E402
import phase92_adjacent_pairs as p92  # noqa: E402
from undervalued_factors import bootstrap  # noqa: E402

OUT = ROOT / "reports" / "phase93_logs" / "calib.json"
N_BOOT = 2_000


def group_of(x: dict) -> str:
    return f"{'内' if x['region'] == '内' else '中外'}|{x['form']}"


def factor(adj: list[dict], far: list[dict], edges, rng, n_boot: int = N_BOOT) -> dict:
    """帯ごとの (隣の 実際/期待) ÷ (far の 実際/期待) を隣の帯の構成で重みづけ。開催日ブロックの区間。"""
    nb = len(edges) + 1
    days = sorted({x["date"] for x in adj} | {x["date"] for x in far})
    pos = {d: i for i, d in enumerate(days)}
    arr = np.zeros((len(days), 5 * nb))  # 隣の数・実際・期待、far の実際・期待
    for x in adj:
        b = int(np.searchsorted(edges, x["exp"]))
        arr[pos[x["date"]], [b, nb + b, 2 * nb + b]] += (1, x["obs"], x["exp"])
    for x in far:
        b = int(np.searchsorted(edges, x["exp"]))
        arr[pos[x["date"]], [3 * nb + b, 4 * nb + b]] += (x["obs"], x["exp"])

    def stat(t):
        t = np.atleast_2d(t)
        n, ao, ae, fo, fe = (t[:, j * nb:(j + 1) * nb] for j in range(5))
        ratio = (ao / np.maximum(ae, 1e-12)) / np.maximum(fo / np.maximum(fe, 1e-12), 1e-12)
        w = n / np.maximum(n.sum(1, keepdims=True), 1)
        return (w * ratio).sum(1)
    tot = arr.sum(0)
    bs = stat(bootstrap(arr, rng, n_boot))
    return {"n": int(tot[:nb].sum()), "factor": float(stat(tot)[0]), "ci95": [float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))]}


def calib(rows) -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    edges = p92.band_edges(rows)
    far = [x for x in rows if x["gap"] == "far"]
    by = defaultdict(list)
    for x in rows:
        if x["gap"] == 1:
            by[group_of(x)].append(x)
    return {"band_edges": [float(v) for v in edges], "groups": {g: factor(v, far, edges, rng()) for g, v in sorted(by.items())},
            "all_adjacent": factor([x for x in rows if x["gap"] == 1], far, edges, rng())}


def run() -> dict:
    if OUT.exists():
        raise SystemExit("calib.json がある(1 回だけ)")
    nar, _ = p92.load_nar()
    jra, _ = p92.load_jra()
    out = {"commit": ml.git_head(), "nar": calib(nar), "jra(記録だけ、凍結の解除の後の材料)": calib(jra),
           "note": "倍率 = 隣の組の (実際/Harville) ÷ 同じ帯の間隔 5 以上の組の (実際/Harville)。補正は地方の倍率だけを使う"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    r = run()
    for reg in ("nar", "jra(記録だけ、凍結の解除の後の材料)"):
        print(reg, {g: (v["n"], round(v["factor"], 3), [round(c, 3) for c in v["ci95"]]) for g, v in r[reg]["groups"].items()},
              "all", round(r[reg]["all_adjacent"]["factor"], 3))
