"""phase304 の初日の確かめの道具(scripts/banei_result_check.py)の突き合わせ。本物の DB・logs には触らない(関数に値を渡すだけ)。

テスト 2 本。初日の確かめが済んだら tests/oneshot へ移す候補(承認の後)。
"""
from __future__ import annotations

import gzip
import zlib
from pathlib import Path

import banei_result_check as brc

RID = "202665110612"  # 11/06 帯広 12R(phase304 の実物の結果ページ)
BLOB = zlib.compress(gzip.decompress((Path(__file__).parent / "phase304_data" / f"result_{RID}.html.gz").read_bytes()))


def _same() -> tuple[dict, dict]:
    """実物のページの速報と、同じ値の正式な取り込み(翌朝の取り込みが同じページを読んだ場合)。"""
    live = brc.live_view("confirmed", BLOB, RID)
    return live, {"finish": dict(live["finish"]), "pays": list(live["pays"])}


def test_one_difference_in_finish_or_payout_is_a_mismatch():
    """着順か払戻の比べを落とすと、1 か所だけ違う正式な取り込みが「合う」と出て落ちる。"""
    live, off = _same()
    assert live["finish"] and live["pays"]  # 実物のページを読めている(空どうしの「合う」で通さない)
    assert brc.compare(live, off, imported=True) == ("合う", [])
    n = next(iter(off["finish"]))
    v, diff = brc.compare(live, {**off, "finish": {**off["finish"], n: 99}}, imported=True)
    assert v == "合わない" and diff[0].startswith("着順")
    b, c, y, p = off["pays"][0]
    v, diff = brc.compare(live, {**off, "pays": [(b, c, y + 10, p)] + off["pays"][1:]}, imported=True)
    assert v == "合わない" and diff[0].startswith("払戻")


def test_missing_official_is_never_counted_as_match():
    """正式な取り込みが無いレースを「合う」に数える変更で落ちる(取り込みの前は「まだ」、後は「正式に無い」)。"""
    live, _off = _same()
    assert brc.compare(live, None, imported=False)[0] == "まだ"
    assert brc.compare(live, None, imported=True)[0] == "正式に無い"
