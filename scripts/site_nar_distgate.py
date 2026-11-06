"""地方の札「距離を大きく縮めて外枠」(phase227、設計 reports/phase227_dist_gate_tag_design.md)。表示だけ。

- 条件(3 つとも): 前走より 400m 以上短い(予想の行の features_json の dist_change_km ≤ −0.4。前走はモデルの履歴と同じ)、
  外枠((馬番 − 0.5) / 頭数 > 2/3。頭数は features_json の horse_numbers の数 = 出走の頭数)、今走 1500m 以下。8 頭立て以上。
- 予想の確率・判定・買い目・記録には使わない。値は計算だけ(config は作らない)。作り直しは半年の棚卸し(2027-04)。
"""
from __future__ import annotations

import json

LABEL = "距離を大きく縮めて外枠"
NOTE = "前走より400m以上短い距離で、外枠に入った馬。地方の過去では、オッズの見込みより3着内が約2ポイント多かった。"
SHORTEN_KM = -0.4
OUTER = 2 / 3
MAX_DIST = 1500
MIN_HEAD = 8
BANEI = "65"


def pick(r: dict) -> set[int]:
    """条件を満たす馬番。features_json・距離が無い、ばんえい、8 頭未満なら空。"""
    try:
        if str(r.get("race_id") or "")[4:6] == BANEI or not r.get("features_json"):
            return set()
        dist = (r.get("race") or {}).get("distance_m")
        if not dist or int(dist) > MAX_DIST:
            return set()
        fj = json.loads(r["features_json"])
        i = fj["names"].index("dist_change_km")
        nums = [int(n) for n in fj["horse_numbers"]]
        head = len(nums)
        if head < MIN_HEAD:
            return set()
        return {n for n, x in zip(nums, fj["X"]) if x[i] is not None and float(x[i]) <= SHORTEN_KM + 1e-9 and (n - 0.5) / head > OUTER}
    except (ValueError, KeyError, TypeError, IndexError):
        return set()


def tag_html(nums: set[int], num, esc) -> str:
    if num is None or int(num) not in nums:
        return ""
    return f"<span class='tag blue' title='{esc(NOTE)}'>{LABEL}</span>"
