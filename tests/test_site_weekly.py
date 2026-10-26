"""週ごとの回収率(phase127)のテスト。合成の記録だけ。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import site_stats  # noqa: E402
import site_weekly  # noqa: E402


def _rec(d, win_pay=0, place_pay=0, quin_pay=0, verdict="買い", ok=True):
    def t(points, stake, pay):
        return {"status": site_stats.OK if ok else "結果待ち", "points": points, "stake": stake, "payout": pay, "hit": pay > 0}
    return {"date": d, "rid": "2026050401" + d[-2:], "track": "東京", "verdict": verdict,
            "types": {"単勝": t(2, 200, win_pay), "複勝": t(1, 100, place_pay), "馬連": t(5, 500, quin_pay),
                      "3連複": t(5, 500, 0), "3連単": t(4, 400, 0)}}


def test_week_of_and_rows():
    assert site_weekly.week_of("2026-10-25") == "2026-10-19" and site_weekly.week_of("2026-10-19") == "2026-10-19"
    assert site_weekly.week_of("日付不明") is None and site_weekly.week_of(None) is None
    recs = [_rec("2026-10-18", win_pay=1600), _rec("2026-10-24"), _rec("2026-10-25", place_pay=800), _rec("日付不明"),
            _rec("2026-10-26", ok=False)]
    rows = site_weekly.weekly_rows(recs)
    assert [r["week"] for r in rows] == ["2026-10-26", "2026-10-19", "2026-10-12"]  # 新しい週が先。結果待ちの週も行は作る(件数 0)
    assert rows[0]["agg"][site_stats.TOTAL]["races"] == 0 and rows[0]["cum_roi"] == (1600 + 800) / (800 * 3)
    old, new = rows[2], rows[1]
    assert old["agg"][site_stats.TOTAL]["races"] == 1 and old["cum_roi"] == 1600 / 800
    assert new["agg"][site_stats.TOTAL]["races"] == 2 and new["agg"][site_stats.TOTAL]["payout"] == 800
    assert new["cum_roi"] == (1600 + 800) / (800 * 3)
    assert new["agg"]["複勝"]["roi"] == 800 / 200 and new["agg"]["単勝"]["roi"] == 0


def test_weekly_table_html():
    html = site_weekly.weekly_table([_rec("2026-10-25", win_pay=400)])
    assert "10/19〜10/25" in html and "200.0%" in html and "累積の回収率" in html and "印ごとの回収率は" in html
    assert "対象のレースはまだ無い" in site_weekly.weekly_table([])
