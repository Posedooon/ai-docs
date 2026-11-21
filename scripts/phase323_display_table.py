"""phase323d 「道悪ダートの父」の値を config/wet_dirt_sire.json に書く(1 回。設計 reports/phase323d_wet_dirt_sire_display_design.md 1 章)。

元は phase323 の run.json の「A・sire・ダート・重不良」の表(成績そのもの、良と重・不良の両方を走った馬の中の差)。
父ごとの値を、数の少ない父ほど 0 に寄せる: 値 × τ² /(τ² + 幅²)、τ = 1.9pt(phase323 の counts の植えた表に当てた大きさ)、
幅 =(95% の上 − 下)/ 3.92。start は 2099-01-01 のまま書く(始める日はユーザーが決める)。

  uv run python scripts/phase323_display_table.py
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "reports" / "phase323_logs" / "run.json"
OUT = ROOT / "config" / "wet_dirt_sire.json"
CELL = "A・sire・ダート・重不良"
TAU_PT = 1.9


def shrink(d: float, lo: float, hi: float, tau: float = TAU_PT) -> float:
    """0 に寄せた値(pt)。幅の広い(数の少ない)父ほど強く寄る。"""
    se = (hi - lo) / 3.92
    return d * tau * tau / (tau * tau + se * se)


def build(run: dict) -> dict:
    vals = {}
    for x in run["cells"][CELL]["table"]:
        d, lo, hi = x["raw"]
        vals[str(x["id"])] = {"name": x["name"], "pt": round(shrink(d, lo, hi), 2), "horses_both": x["horses_both"]}  # 画面は小数 1 桁
    return vals


def main() -> None:
    raw = RUN.read_bytes()
    vals = build(json.loads(raw.decode("utf-8")))
    out = {"_doc": "phase323d 道悪ダートの父(表示だけ、scripts/site_wet_sire.py)。start の日のレースから、中央のダートで当日の馬場が重・不良のとき、"
                   "レース詳細の馬の行に出す。|pt| < 1.0 は出さない。戻すときは start を 2099-01-01 に + 台帳 6 章に 1 行。",
           "start": "2099-01-01", "made_at": datetime.now().isoformat(timespec="seconds"),
           "source": {"run_json": "reports/phase323_logs/run.json", "sha256": hashlib.sha256(raw).hexdigest(), "cell": CELL,
                      "tau_pt": TAU_PT, "method": "値 × τ²/(τ² + 幅²)、幅 = (上 − 下)/3.92"},
           "values": vals}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    shown = sum(1 for v in vals.values() if abs(v["pt"]) >= 1.0)
    print(f"{OUT.name}: 父 {len(vals)}・|pt| ≥ 1.0 は {shown}")


if __name__ == "__main__":
    main()
