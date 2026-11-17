"""phase278 線 A・B・C の判定(scripts/banei_video/wide_judge.py)の守り。設計 6 章、7 章のテスト 3 本。11/17 に閉じたので tests/oneshot/ に移した(ユーザー 11/17「外す」。全体テストでは集めない)。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "phase278_wide_judge", Path(__file__).resolve().parents[2] / "scripts" / "banei_video" / "wide_judge.py")
wj = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wj)


def _horse(n, ident="高", arrive=60.0, climb_start=62.0, stops=1, stop_seconds=2.0, over=70.0, why_null=None):
    return {"horse_number": n, "ident": ident, "arrive": arrive, "climb_start": climb_start, "stops": stops,
            "stop_seconds": stop_seconds, "over": over, "why_null": why_null or {}}


def _read(horses, reader="a"):
    return {"race": "11R", "reader": reader, "horses": horses}


def test_null_or_low_horses_not_counted_in_lines_a_b():
    """特定が「低」の馬や 4 つのうち 1 つでも null の馬を、線 A の読めた頭数や線 B の 2 人の一致に数えたら落ちる。"""
    good = [_horse(n, over=70.0 + n) for n in range(1, 8)]  # 7 頭(線 8 の 1 つ下)
    holed = _horse(8, arrive=None, why_null={"arrive": "重なって見えない"})
    low = _horse(9, ident="低")
    ra = _read(good + [holed, low])
    a = wj.line_a(ra)
    assert (a["n"], a["ok"]) == (7, False)
    b = wj.line_b(ra, _read(good + [holed, low], reader="b"))
    assert (b["n"], b["n_ok"]) == (7, False)


def test_line_c_seconds_subtract_median_offset():
    """公式との秒の差を、動画の頭とスタートのずれ(差の中央値)を引かずに比べたら落ちる。"""
    official = {n: {"pass3": n, "time_s": 100.0 + 5 * n, "agari": 40.0} for n in range(1, 7)}  # 頂上の時刻 = 60 + 5n
    # 読みは動画の頭からの秒なので公式より 25 秒大きい。6 番だけ 5 秒ずれて読んだ
    horses = [_horse(n, over=60.0 + 5 * n + 25.0 + (5.0 if n == 6 else 0.0)) for n in range(1, 7)]
    sub = wj.line_c(_read(horses), official)["sub"]
    assert (sub["n"], sub["within"]) == (6, 5)
    assert sub["resid"]["6"] == 5.0


def test_line_c_reranks_and_keeps_unread_in_denominator():
    """読めなかった馬がいるとき、順位を付け直さずに公式の順位と比べたら、または読めなかった馬を分母から外したら落ちる。"""
    official = {n: {"pass3": n, "time_s": None, "agari": None} for n in range(1, 9)}
    official[9] = {"pass3": None, "time_s": None, "agari": None}  # 公式の数が無い馬は分母に入らない
    # 頂上を 1〜3 番手で越えた馬は読めず(低・null)、4〜8 番手は正しい順に読めた。10 番は公式の行が無い
    horses = [_horse(1, ident="低"), _horse(2, over=None, why_null={"over": "重なって見えない"}), _horse(3, ident="低")]
    horses += [_horse(n, over=60.0 + n) for n in range(4, 9)] + [_horse(10, over=90.0)]
    c = wj.line_c(_read(horses), official)
    assert (c["hits"], c["official_n"]) == (5, 8)
    assert (c["share"], c["ok"]) == (5 / 8, False)
