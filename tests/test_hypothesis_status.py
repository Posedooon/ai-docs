import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "hypothesis_status", Path(__file__).resolve().parents[1] / "scripts" / "hypothesis_status.py"
)
hs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hs)

SAMPLE = """
| ID | 仮説 | 状態 | 元のフェーズ・ID | 結果の要約 |
|---|---|---|---|---|
| H003 | 前走逃げ勝ち | 保留 | phase37 | Issue #3 |
| H010 | 騎手 | 不採用 | phase38 | — |

| ID | 段階 | 正式な判定 | 優先度(P-) | 次に進む条件 |
|---|---|---|---|---|
| H016 | Stage 1 済み | 探索 | 確定: P-不安定 | 条件A |
| H016 | (上の行の進み) | 探索 | 同上 | — |
| H003 | 記録中 | 未検証 | P-待機 | 2027-05-07 |
| H090 | 探索 | 探索 | 確定: 地方 P-有望 | 相談 |
| H090 | (訂正、2026-10-26)向き | 探索 | P-待機(変えない) | 数え直す |
"""


def test_confirmed_priority_kept_and_title_first():
    recs = hs.parse(SAMPLE)
    assert recs["H090"]["優先度(P-)"] == "確定: 地方 P-有望"
    assert recs["H090"]["次に進む条件"] == "数え直す"
    out = hs.render(recs)
    assert "| H090 |  | 向き |" in out  # 先頭の注記を外す
    assert "| H016 |  | (上の行の進み) |" in out  # 注記だけなら残す


def test_latest_value_and_carry():
    recs = hs.parse(SAMPLE)
    assert recs["H016"]["段階"] == "(上の行の進み)"
    assert recs["H016"]["優先度(P-)"] == "確定: P-不安定"  # 同上は前の値を残す
    assert recs["H016"]["次に進む条件"] == "条件A"  # — は前の値を残す
    assert recs["H003"]["仮説"] == "前走逃げ勝ち"
    assert recs["H003"]["段階"] == "記録中"
    assert recs["H003"]["issue"] == "#3"


def test_render_sorted_and_escaped():
    out = hs.render({"H10": {"仮説": "a|b"}, "H2": {}, "M003": {}})
    rows = [l for l in out.splitlines() if l.startswith("| H") or l.startswith("| M")]
    assert [r.split(" | ")[0] for r in rows] == ["| H2", "| H10", "| M003"]
    assert "a/b" in out
