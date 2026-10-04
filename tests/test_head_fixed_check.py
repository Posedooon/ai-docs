"""scripts/head_fixed_check.py(phase33)のテスト(合成データ)。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import head_fixed_check as hf  # noqa: E402
import horse_aptitude as ha  # noqa: E402


def _race(rid="r", date="2024-05-01", odds=(2.0, 3.0, 3.0, 8.0, 10.0, 20.0, 30.0), fins=None):
    fins = fins or list(range(1, len(odds) + 1))
    rs = [ha.Runner(f"h{i + 1}", i + 1, f, None, None, None, o) for i, (o, f) in enumerate(zip(odds, fins))]
    return ha.RaceRec(rid, date, "05", "芝", 1600, "良", rs)


def test_ranks_and_head_choice():
    r = _race()
    ranks = hf.ranks_of(r)
    assert ranks["h2"] == 2 and ranks["h3"] == 2 and ranks["h4"] == 4
    x1 = {("r", "h3"): True, ("r", "h2"): True, ("r", "h6"): True}
    head = hf.choose_head(r, x1, ranks)
    assert head.horse_id == "h2"  # 同オッズは馬番の小さい方。6番人気以下(h6)は対象外


def test_partners_and_bets():
    r = _race()
    head = r.runners[1]
    scores = {("r", f"h{i}"): s for i, s in zip(range(1, 8), (0.5, 0.9, 0.1, 0.4, 0.4, 0.3, 0.2))}
    a1p = hf.partners(r, head, lambda x: (-scores[("r", x.horse_id)], x.number))
    assert [x.number for x in a1p] == [1, 4, 5, 6]  # 頭(2番)を除く。同点は馬番順
    bets = hf.bets_for(head, a1p, a1p)
    assert bets["B1"] == [(2,)] and len(bets["B2"]) == 4 and len(bets["B3"]) == 12
    assert all(c[0] == 2 for c in bets["B3"]) and (2, 4, 1) in bets["B3"]


def test_units_payouts_from_table_including_dead_heat_and_missing():
    r = _race()
    x1 = {("r", "h2"): True, ("r", "h1"): False, ("r", "h3"): False, ("r", "h4"): False, ("r", "h5"): False}
    scores = {("r", f"h{i}"): s for i, s in zip(range(1, 8), (0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3))}
    # 1着同着(2番と1番): 単勝は2組、馬単は 2-1 と 1-2。3連単の行は無い(欠け)
    pays = {"r": {("単勝", "2"): 250, ("単勝", "1"): 180, ("馬単", "2-1"): 900, ("馬単", "1-2"): 800}}
    us, skipped = hf.units([r], x1, scores, pays, ("2024-01-01", "2024-12-31"))
    t = next(u for u in us if u["treated"])
    assert t["res"]["B1"] == (1, 2.5)
    assert t["res"]["B2"] == (4, 9.0)  # 2→1 が的中
    assert "B3" not in t["res"] and skipped["no_payout_3連単"] > 0
    ctrl = [u for u in us if not u["treated"]]
    assert {u["rank"] for u in ctrl} == {1, 2, 4, 5} and all(u["rank"] <= 5 for u in ctrl)
