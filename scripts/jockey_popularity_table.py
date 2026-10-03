"""騎手の人気別の成績表(記述。phase26 12章の地方の表を中央でも作る)。

- 人気帯(1番人気・2〜3・4〜5・6番人気以下)ごとの騎乗数・勝率・3着内率と、同じ期間の全騎手の値を並べる。
- 検定はしない(並べて見るための表)。DB は読み取り専用。障害・取消は除く。

使い方: python scripts/jockey_popularity_table.py [--db=keiba.db] [--from=2023-12-31] [--to=2026-09-27] [--min=500]
"""

from __future__ import annotations

import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BANDS = (("1番人気", 1, 1), ("2〜3番人気", 2, 3), ("4〜5番人気", 4, 5), ("6番人気以下", 6, 99))


def band_of(pop) -> str:
    pop = int(pop)  # DB によっては文字列で入っている
    return next(name for name, lo, hi in BANDS if lo <= pop <= hi)


def table(conn: sqlite3.Connection, start: str, end: str, min_rides: int) -> tuple[dict, dict, dict]:
    rows = conn.execute(
        "SELECT e.jockey_id, e.jockey_name, e.popularity, e.finish_position FROM entries e JOIN races r USING(race_id) "
        "WHERE r.date BETWEEN ? AND ? AND r.surface IS NOT NULL AND e.win_odds IS NOT NULL AND e.popularity IS NOT NULL "
        "AND e.jockey_id IS NOT NULL AND e.popularity BETWEEN 1 AND 30", (start, end)).fetchall()  # 9999 などの番兵値を除く
    stat = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))  # jockey -> band -> [n, win, top3]
    names: dict[str, str] = {}
    for jid, name, pop, fin in rows:
        names.setdefault(jid, name)
        for key in (jid, "ALL"):
            s = stat[key][band_of(pop)]
            s[0] += 1
            s[1] += int(fin == 1)
            s[2] += int(bool(fin) and fin <= 3)
    totals = {j: sum(v[0] for v in b.values()) for j, b in stat.items()}
    keep = {j for j, n in totals.items() if j != "ALL" and n >= min_rides}
    return stat, names, {j: totals[j] for j in keep}


def render(stat, names, keep, start, end) -> str:
    def cell(s, base):
        n, w, t = s
        if n == 0:
            return "—"
        mark = lambda v, b: f"**{v:.0%}**" if n >= 50 and abs(v - b) >= 0.08 else f"{v:.0%}"  # noqa: E731 全騎手と8ポイント以上違えば太字
        return f"{n}回 勝{mark(w / n, base[1] / base[0])} 3着内{mark(t / n, base[2] / base[0])}"

    base = stat["ALL"]
    head = "| 騎手 | 騎乗 | " + " | ".join(b[0] for b in BANDS) + " |"
    lines = [f"期間 {start}〜{end}(平地、取消を除く)。太字は全騎手と8ポイント以上違うところ(その欄が50回以上のときだけ)。検定はしていない。",
             "", head, "|" + "---|" * (len(BANDS) + 2)]
    b = base
    lines.append("| 全騎手 | " + f"{sum(v[0] for v in b.values()):,} | " + " | ".join(
        f"勝{b[n][1] / b[n][0]:.0%} 3着内{b[n][2] / b[n][0]:.0%}" for n, _, _ in BANDS) + " |")
    for j in sorted(keep, key=lambda j: -keep[j]):
        lines.append(f"| {names[j]}({j}) | {keep[j]:,} | " + " | ".join(cell(stat[j][n], base[n]) for n, _, _ in BANDS) + " |")
    return "\n".join(lines)


def main(argv: list[str]) -> None:
    opts = dict(a[2:].split("=", 1) for a in argv if a.startswith("--") and "=" in a)
    db = ROOT / opts.get("db", "keiba.db")
    start, end, mn = opts.get("from", "2023-12-31"), opts.get("to", "2026-09-27"), int(opts.get("min", "500"))
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    stat, names, keep = table(conn, start, end, mn)
    print(render(stat, names, keep, start, end))


if __name__ == "__main__":
    main(sys.argv[1:])
