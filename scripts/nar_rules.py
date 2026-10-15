"""地方用の判定の基準(config/nar_betting_rules.json)を作る(reports/phase68_nar_display_parity_design.md 3章・11章)。

使い方: python scripts/nar_rules.py
- 地方モデル(config/nar_model.json、保留)で 2024-01〜2025-12 の各レースの勝率・連対率・3着内率を作り、自信スコア
  (◎ の複勝の確率。7頭以下は連対率。recommend.confidence_score)の分布から、中央と同じ計算で境目を決める:
  見送り = 下位 30%、信頼度 S/A/B/C = 80・60・40・20% 点(backtest_bets._quantile と同じ数え方)。
- 結果(着順・払戻)は読まない(予想の分布だけ)。学習期間の予想は当てはめに使ったデータの上の予想なので、境目は**暫定**
  (本番の分布と 2 週間後に比べる。phase68 11章 重大2)。
- 版: versions に追記する(前の版は消さない)。from はこの版を使い始める開催日。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_predict as npd  # noqa: E402
from keiba_ai import nar_display as nd  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai.recommend import confidence_score  # noqa: E402

JST = timezone(timedelta(hours=9))
PERIOD = ("2024-01-01", "2025-12-31")
FROM = "2026-10-11"  # 地方の予想の表示の始まり(この版を使う最初の開催日)
SKIP_Q = 0.3
GRADE_Q = (0.8, 0.6, 0.4, 0.2)


def quantile(values: list[float], q: float) -> float:
    o = sorted(values)
    return o[min(len(o) - 1, max(0, int(q * len(o))))]


def scores() -> list[float]:
    art = nm.load_artifact()
    lam2, lam3 = nd.model_lambdas()
    rows = nm.build_dataset(end=PERIOD[1], rows_from=PERIOD[0])
    out = []
    for r in rows:
        if not (PERIOD[0] <= r.date <= PERIOD[1]):
            continue
        win, top2, top3 = npd.race_probs(art, r.X)
        horses = [{"horse_number": r.horse_numbers[k], "win": float(w), "top2": float(t2), "top3": float(t3), "scratched": False}
                  for k, w, t2, t3 in zip(r.keys, win, top2, top3)]
        fp = nd.finish_probs(horses, lam2, lam3)
        s = confidence_score(fp) if fp is not None else None
        if s is not None:
            out.append(float(s))
    return out


def main() -> int:
    s = scores()
    v = {"from": FROM, "skip_cutoff": quantile(s, SKIP_Q), "grade_cutoffs": [quantile(s, q) for q in GRADE_Q],
         "train_period": list(PERIOD), "races": len(s), "fitted_at": datetime.now(JST).isoformat(timespec="seconds"),
         "model_sha256": hashlib.sha256(nm.MODEL_PATH.read_bytes()).hexdigest(),
         "notes": ["地方用の暫定の基準(phase68)。予想の分布だけから作った(結果は読んでいない)。",
                   "学習期間の予想は当てはめに使ったデータの上の予想で、自信が高めに出る可能性がある。本番の分布と 2 週間後に比べる。",
                   "券種の固定の閾値(T_EXACTA など)は中央の値のまま。地方では確かめていない。"]}
    path = nd.RULES_PATH
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"versions": []}
    data["versions"] = [x for x in data["versions"] if x["from"] != FROM] + [v]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v[k] for k in ("races", "skip_cutoff", "grade_cutoffs")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
