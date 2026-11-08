"""phase242 O4(馬単)の読み取り。仕様書 4.9.0.1「１０．オッズ4(馬単)」どおりに組み立てた行で確かめる。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jvodds import o4  # noqa: E402
from jvodds.o1 import ParseError  # noqa: E402


def o4_line(announced="11141150", pairs=None, n=16, sale="7", sold=123456, kind="1"):
    """仕様どおりの O4(改行を除いて 4029 文字)。pairs = {(1 着, 2 着): 倍率 or 印の文字列}。並びは組番の昇順。"""
    head = "O4" + kind + "20261114" + "2026" + "1114" + "05" + "05" + "05" + "01" + announced + f"{n:02d}{n:02d}" + sale
    assert len(head) == 40
    pairs = pairs or {(1, 2): 12.3, (2, 1): 15.0}
    body = ""
    for i, ((a, b), v) in enumerate(sorted(pairs.items())):
        odds = v if isinstance(v, str) else f"{int(round(v * 10)):06d}"
        body += f"{a:02d}{b:02d}{odds}{i + 1:03d}"
    rec = head + body.ljust(306 * 13) + f"{sold:011d}"
    assert len(rec) == o4.RECORD_LEN
    return rec


def test_parse_ordered_pairs_and_tail():
    r = o4.parse_o4(o4_line(pairs={(1, 2): 12.3, (2, 1): 15.0, (18, 17): 999.9}) + "\r\n")
    assert r.race_id == "202605050501" and r.announced_at == "2026-11-14T11:50:00+09:00" and r.sale_flag == "7"
    assert r.n_runners == 16 and r.sold == 123456 and r.data_kind == "1"
    got = {k: (v.value, v.flag, p) for k, v, p in r.pairs}
    assert got["01-02"] == (12.3, "ok", 1) and got["02-01"] == (15.0, "ok", 2) and got["18-17"] == (999.9, "ok", 3)


def test_flags():
    r = o4.parse_o4(o4_line(pairs={(1, 2): "099999", (1, 3): "000000", (2, 1): "------", (3, 1): "******"}))
    got = {k: v.flag for k, v, _ in r.pairs}
    assert got == {"01-02": "cap", "01-03": "no_vote", "02-01": "scratched_before", "03-01": "scratched_after"}


def test_errors():
    with pytest.raises(ParseError):
        o4.parse_o4(o4_line()[:-1])
    with pytest.raises(ParseError):
        o4.parse_o4("O2" + o4_line()[2:])
    with pytest.raises(ParseError):
        o4.parse_o4(o4_line(pairs={(3, 3): 5.0}))
    with pytest.raises(ParseError):
        o4.parse_o4(o4_line(pairs={(19, 1): 5.0}))
