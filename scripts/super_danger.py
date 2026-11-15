"""phase293 ‼超危険馬の記録の数え(件数だけ。結果・着順・払戻は読まない。設計 reports/phase293_super_danger_tag_design.md 2 章)。

使い方: uv run python scripts/super_danger.py counts

- data/super_danger/YYYY-MM.jsonl を読み、同じレースは最後の行を使う。config の start より前の日の行は読まない。
- 出す物: 日ごとのレース数・数字の当たった馬・★ の馬、★ の中身の組み合わせの数、設定の版(config_sha)の数。
- 成績の表はまだ作らない(元の札の表が済んだ後に別の設計)。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_super_danger as sd  # noqa: E402


def latest_rows(log_dir: Path = sd.LOG_DIR, start: str | None = None) -> dict:
    """{race_id: 最後の行}。start より前の日の行は読まない。"""
    start = start or str(sd.load_config()["start"])
    out: dict = {}
    for p in sorted(Path(log_dir).glob("*.jsonl")):
        with p.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if str(x.get("date") or "") < start:
                    continue
                out[x.get("race_id")] = x
    return out


def counts(log_dir: Path = sd.LOG_DIR, start: str | None = None) -> dict:
    rows = latest_rows(log_dir, start)
    days: dict = {}
    combos: Counter = Counter()
    shas: Counter = Counter()
    for x in rows.values():
        d = days.setdefault(x["date"], {"races": 0, "horses": 0, "star": 0})
        d["races"] += 1
        shas[x.get("config_sha")] += 1
        for v in (x.get("horses") or {}).values():
            d["horses"] += 1
            if v.get("star"):
                d["star"] += 1
                combos["+".join(v.get("parts") or [])] += 1
    return {"races": len(rows), "star": sum(d["star"] for d in days.values()), "days": dict(sorted(days.items())),
            "combos": dict(combos.most_common()), "config_sha": dict(shas)}


def main(argv: list[str]) -> int:
    if argv[:1] != ["counts"]:
        print(__doc__)
        return 2
    print(json.dumps(counts(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
