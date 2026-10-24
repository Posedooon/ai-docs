import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_display as gd  # noqa: E402
import graded_trends as gt  # noqa: E402


def _info():
    info = gt.Info("G1", runs=[("2024", "08", "芝3000m", 1, 5, 18), ("2025", "08", "芝3000m", 4, 9, 18)], name="菊花賞", tcode="08")
    t_up = gt.Trend("waku", "7〜8枠", "多", 7, 23, 12, 71)
    t_new = gt.Trend("career", "キャリア1〜5戦", "少", 0, 30, 12, 71)  # サイトに出さない項目
    info.trends = [t_up, t_new]
    info.hits = {"h1": [t_up, t_new]}
    info.cands = {"h1": ["GJ+"], "h2": ["Gss-"]}
    return info


def test_section_compact_layout():
    special = {"rows": [{"key": "h1", "num": 8, "name": "ソトノウマ", "mark": "◎", "a1_mark": "○", "sp": 0.31, "adj": 0.02,
                         "why": ["重賞で好成績の騎手+", "当日の偏りで有利"], "top3": 0.29}], "a1_top": "h2", "has_bias": True, "has_pos": False}
    s = gd.section(_info(), {"h1": "ソトノウマ", "h2": "ウチノウマ"}, html.escape, special)
    assert "重賞特化予想(試験)" in s and "◎ が A1 と違う" in s and "★好騎手+" in s and "隊列の記録が無い" in s
    assert "馬ごとの印" in s and "★父の父↓" in s and "キャリア1〜5戦" not in s.split("根拠の件数")[0]  # 出さない項目は印にしない
    assert "<details><summary>根拠の件数を見る" in s and "1番人気の3着内 1回" in s
    assert s.index("重賞特化予想") < s.index("馬ごとの印")  # 特化予想を先に


def test_tags_short():
    assert "★不振厩舎↓" in gd.cand_tag("GT-", html.escape)
    assert "7〜8枠↑" in gd.trend_tag(gt.Trend("waku", "7〜8枠", "多", 7, 23, 12, 71), html.escape)
