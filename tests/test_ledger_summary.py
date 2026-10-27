"""phase133 P-2: 研究全体の集計(scripts/ledger_summary.py)。合成の台帳だけ。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ledger_summary as ls  # noqa: E402

LEDGER = """# x
### 2.3 Forward
| period | hypothesis_id・quantity | looked_at | kind | alpha | registered_at | result | note |
|---|---|---|---|---|---|---|---|
| 2026-10〜 | H006 γ | 後に | 判定(予定) | 片側 0.01 | x | SECRET_RESULT_1 | SECRET_NOTE_1 |
| 2026-10〜 | H003 | 後に | 判定(予定) | 片側 0.05 | x | SECRET_RESULT_2 | n |
### 2.4 開発
| period | hypothesis_id・quantity | looked_at | kind | alpha | registered_at | result | note |
|---|---|---|---|---|---|---|---|
| 2021〜2024 | H088 | 10/26 | 探索(開発の再使用) | 無し | x | −3.36pt | n |
| 2021〜2024 | H061 | 10/26 | 件数だけ | — | x | 12 | n |
"""
POLICY = """## 14.
### 14.2
| 族 | ID | ブロック | 期間 | 片側 α | 判定の時期 | 出どころ |
|---|---|---|---|---|---|---|
| (c) 既存の登録 | H006 1 回目 | 2026-10〜2027-03 | 2026-10-10〜12-28 | 0.01 | 12/29〜 | phase39 |
| (c) 既存の登録 | H003 | 2026-10〜2027-03 | 2026-10-17〜2027-04-16 | 0.05 | 2027-05-07〜 | prereg |
| (a) 仮説の確認 | H014-T6 | 2026-10〜2027-03 | 未登録 | 0.025(予定) | — | ledger |
| (b) モデルの採用の判断 | 中央 D | 2027 | 未登録 | — | — | phase131 |
"""
REGISTRY = """| ID | 仮説 | 状態 | 元のフェーズ | 結果の要約 |
|---|---|---|---|---|
| H088 | 転入 | 探索済み | p114 | x |
| H090 | 危険度 | 探索済み | p116 | x |
| H025 | 群 | 探索済み | p64 | x |
| ID | 段階 | 正式な判定 | 効果量と区間 | 最小検出効果 | 軸2 | 優先度(P-) | 次に進む条件 |
|---|---|---|---|---|---|---|---|
| H088 | x | x | x | x | x | 確定(2026-10-26): P-待機 | x |
| H090 | x | x | x | x | x | **確定(2026-10-26): 地方 P-有望・中央 P-待機** | x |
| H025 | x | x | x | x | x | 確定(2026-10-15): G3 P-待機(P-有望は付けない) | x |
"""


def test_render_counts_families_and_excludes_results():
    text = ls.render(LEDGER, POLICY, REGISTRY)
    assert "SECRET_RESULT" not in text and "SECRET_NOTE" not in text and "−3.36pt" not in text  # result・note を写さない
    assert "| 2.3 Forward | 2 |" in text and "| 2.4 開発 | 0 | 1 | 1 |" in text
    assert "| (c) 既存の登録 | 2026-10〜2027-03 | 0.060 |" in text and "| (a) 仮説の確認 | 2026-10〜2027-03 | 0.025 |" in text
    assert "(b) モデルの採用の判断 | 2027 |" not in text.split("片側 α の合計")[1]  # 数字の無い行は合計に入れない
    assert "| P-待機 | 3 | H025、H088、H090 |" in text and "| P-有望 | 1 | H090 |" in text  # 「P-有望は付けない」は数えない


def test_kind_of():
    assert ls.kind_of("判定(1回だけ)") == "判定" and ls.kind_of("探索(開発の再使用)") == "探索"
    assert ls.kind_of("件数だけ(着順は読まない)") == "件数だけ" and ls.kind_of("読み方の固定(判定の前)") == "固定・記録"
    assert ls.kind_of("") == "その他"
