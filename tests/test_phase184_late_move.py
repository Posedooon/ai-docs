"""phase184 直前のオッズの動き。合成のレコードだけ(実データなし)。"""
import gzip
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import phase184_late_move as m  # noqa: E402

RID = "202205040811"


def _rec(kind, mmddhhmm, wins, sold="00000010000", made="20221023"):
    body = "".join(["O1", kind, made, "2022", "1023", "05", "04", "08", "11", mmddhhmm, "16", "15", "7", "7", "7", "3"])
    win = "".join(f"{n:02d}{o}{p}" for n, o, p in wins)
    rec = body + win.ljust(224) + " " * 336 + " " * 324 + sold + "00000000000" + "00000000000"
    assert len(rec) == 960
    return rec


def _write(tmp_path, lines, name=f"{RID}_20261028042913.txt.gz"):
    d = tmp_path / "20221023"
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / name, "wt", encoding="cp932") as f:
        f.write("\n".join(f"0B41x.jvd\t{x}" for x in lines) + "\n")


def test_extract_picks_t10_v_final(tmp_path):
    w = lambda a, b: ((1, a, "01"), (2, b, "02"), (3, "----", "  "))  # noqa: E731
    _write(tmp_path, [
        _rec("1", "10231520", w("0030", "0050")),  # P − 20
        _rec("1", "10231528", w("0028", "0060"), sold="00000020000"),  # P − 12 → T−10
        _rec("1", "10231533", w("0020", "0090"), sold="00000030000"),  # P − 7
        _rec("1", "10231538", w("0015", "0120"), sold="00000040000"),  # P − 2 → V
        _rec("1", "10231539", w("0014", "0130"), sold="00000045000"),  # P − 1(締切の後)
        _rec("4", "        ", w("0013", "0140"), sold="00000050000"),
    ])
    r = m.extract(RID, "2022-10-23", "15:40", raw=tmp_path)
    assert r.t10.at.minute == 28 and r.t10.odds == {1: 2.8, 2: 6.0}  # 取消の馬は入らない
    assert r.v.at.minute == 38 and r.last.at.minute == 39
    assert r.final == {1: 1.3, 2: 14.0} and r.final_sold == 50000 and r.n_snaps == 5


def test_t10_window_and_dedupe(tmp_path):
    w = ((1, "0030", "01"), (2, "0050", "02"))
    _write(tmp_path, [_rec("1", "10231520", w), _rec("1", "10231520", w), _rec("3", "        ", w)])
    _write(tmp_path, [_rec("1", "10231520", w)], name=f"{RID}_20261029000000.txt.gz")  # 取り直しの重なり
    r = m.extract(RID, "2022-10-23", "15:40", raw=tmp_path)
    assert r.n_snaps == 1 and r.t10 is None  # P − 20 は P − 15 より古い
    assert r.final == {1: 3.0, 2: 5.0}  # 確定が無ければ最終


def test_outside_window_refused(tmp_path):
    with pytest.raises(SystemExit):
        m.race_files("201805040811", "2018-10-23", raw=tmp_path)
    with pytest.raises(SystemExit):
        m.race_files("202505040811", "2025-01-05", raw=tmp_path)


def test_normalize_group_bin():
    p = m.normalize({1: 2.0, 2: 4.0, 3: 4.0})
    assert p[1] == pytest.approx(0.5) and p[2] == pytest.approx(0.25)
    assert m.group_of(1.5) == "大きく売れた" and m.group_of(1.49) == "売れた" and m.group_of(1.0) == "横ばい"
    assert m.group_of(1 / 1.2) == "横ばい" and m.group_of(0.8) == "売れなかった" and m.group_of(0.5) == "大きく売れなかった"
    assert m.bin_of(1.4) == 0 and m.bin_of(1.5) == 1 and m.bin_of(200.0) == len(m.CAL_EDGES)
    assert m.band_of(4.9) == "0-5" and m.band_of(50.0) == "50-inf"


def test_horse_rows_and_boot():
    t = datetime(2022, 10, 23, 15, 30, tzinfo=m.JST)
    s = lambda o: m.Snap(t, o, 1)  # noqa: E731
    r = m.RaceOdds(RID, "2022-10-23", t, s({1: 2.0, 2: 4.0, 3: 4.0}), s({1: 2.0, 2: 2.0, 3: 8.0}), None,
                   {1: 2.0, 2: 2.0}, 1, 1, 0)
    rows = m.horse_rows(r)
    assert [h["num"] for h in rows] == [1, 2]  # 3 は確定で生きていない
    assert rows[1]["pv"] / rows[1]["p10"] == pytest.approx((0.5 / 1.125) / 0.25)
    for h in rows:
        h.update(win=int(h["num"] == 2), plc=1, e10=0.25, ev=0.3, ef=0.5, pay_w=200 if h["num"] == 2 else 0, pay_p=110)
    b = m.Boot(["2022-10-23", "2022-10-30"])
    out = b.summary(rows)
    assert out["n"] == 2 and out["wins"] == 1 and out["ae10"] == 2.0 and out["roi_win"] == 100.0 and out["roi_win_ex_top"] == 0.0
