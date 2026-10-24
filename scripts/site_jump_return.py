"""予想サイトの「障害帰り・芝(試験)」の印(phase101、reports/phase101_jump_return_design.md 7章)。

- ユーザーの判断(2026-10-24): 前走が障害で今回が芝の平地の馬に、仮の補正量 +2pt(3着内率)の印を付ける。
  H075 の探索(芝 +2.2pt、区間 −1.8〜+6.3、結果を見た後の層)からの仮の量で、効果は確認されていない。
- 表示だけ。予想の確率・本命・買い目・見送りは変えない(中央は凍結中。確率への組み込みは凍結の解除のとき)。
- 前走 = keiba.db・keiba_hist.db の entries に行がある走のうち、レースの日より前の最後の走(同じ日の走は入れない)。障害 = races.surface が空。
"""
from __future__ import annotations

import json

LABEL = "障害帰り・芝 +2pt(試験)"
SIZE = 0.02
NOTE = ("前走が障害で今回が芝。仮の補正量 +2.0pt(3着内率)。探索(H075)で芝 +2.2pt・区間 −1.8〜+6.3 の結果を見た後に"
        "決めた仮の量で、効果は確認されていない。予想の確率・本命・買い目には使っていない")


class JumpIndex:
    """horse_id → [(日付, 障害か)](日付順)。読み取り専用の接続を受け取る。"""

    def __init__(self, conns):
        by_horse: dict[str, set] = {}
        for conn in conns:
            for hid, date, surface in conn.execute(
                    "select e.horse_id, r.date, r.surface from entries e join races r using(race_id) where e.horse_id is not null"):
                if date:
                    by_horse.setdefault(hid, set()).add((date, surface is None))
        self.by_horse = {h: sorted(v) for h, v in by_horse.items()}

    def prev_is_jump(self, horse_id: str, date: str) -> bool:
        prev = None
        for d, jump in self.by_horse.get(horse_id, []):
            if d >= date:
                break
            prev = jump
        return bool(prev)


def hits(row, idx: JumpIndex | None) -> set[str]:
    """印を付ける馬のキー(A1 の probs のキー = horse_id)。芝の平地のレースだけ。"""
    if idx is None or row.get("surface") != "芝" or not row.get("a1") or not row.get("date", "")[:1].isdigit():
        return set()
    p = row["a1"][0]
    probs = json.loads(p["probs_json"]) if p["probs_json"] else {}
    return {k for k in probs if idx.prev_is_jump(k, row["date"])}


def tag_html(esc) -> str:
    return f" <span class='tag blue' title='{esc(NOTE)}'>{esc(LABEL)}</span>"
