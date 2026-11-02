"""phase189 地方の騎手の札(scripts/site_nar_jockey.py・site_nar.jockey_tag)。作った値で、+ と − の札・対象外と別の場は空・札が 5 つなら足さない。"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_nar  # noqa: E402
import site_nar_jockey as snj  # noqa: E402

CFG = {"period": ["2023-10-01", "2026-06-30"], "threshold": 0.01,
       "half_check": {"plus": {"actual_second": 0.0088, "shrunk_first": 0.015},
                      "minus": {"actual_second": -0.0095, "shrunk_first": -0.0155}},
       "tags": {"46": {"j1": {"name": "甲", "sign": 1, "n": 1244, "win": 0.12, "top3": 0.358, "exp_top3": 0.305, "shrunk": 0.028},
                       "j2": {"name": "乙", "sign": -1, "n": 575, "win": 0.29, "top3": 0.588, "exp_top3": 0.634, "shrunk": -0.014}}}}


def test_plus_and_minus():
    plus = snj.tag_html("46", "j1", html.escape, CFG)
    minus = snj.tag_html("46", "j2", html.escape, CFG)
    assert "tag blue" in plus and "人気以上に来る騎手(この場)" in plus and "+0.9pt" in plus
    assert "tag warn" in minus and "人気ほど来ない騎手(この場)" in minus and "1,244" not in minus
    assert "pt</span>" not in plus  # 札の文字に数字は出さない


def test_missing_and_other_track():
    assert snj.tag_html("46", "j3", html.escape, CFG) == ""
    assert snj.tag_html("44", "j1", html.escape, CFG) == ""
    assert snj.tag_html("46", None, html.escape, CFG) == ""
    assert snj.tag_html(None, "j1", html.escape, CFG) == ""


def test_site_nar_cap_and_track_code(tmp_path, monkeypatch):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(CFG, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(snj, "load", lambda path=p: json.loads(Path(path).read_text(encoding="utf-8")))
    r = {"race_id": "202646110301", "race": {}}  # track_code が無ければ race_id の 5〜6 文字目
    h = {"jockey_id": "j1"}
    assert len(site_nar.jockey_tag(r, h, [])) == 1
    four = ["<span class='tag'>a</span>"] * 4
    assert len(site_nar.jockey_tag(r, h, four)) == 1
    five = ["<span class='tag'>a</span> <span class='tag warn'>b</span>"] + ["<span class='tag'>c</span>"] * 3
    assert site_nar.jockey_tag(r, h, five) == []
    assert site_nar.jockey_tag({"race_id": "202646110301", "race": {"track_code": "44"}}, h, []) == []
