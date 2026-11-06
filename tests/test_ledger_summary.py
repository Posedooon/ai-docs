"""phase133 P-2: 研究全体の集計(scripts/ledger_summary.py)。合成の台帳だけ。"""


import ledger_summary as ls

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


INDEX_LEDGER = """# 台帳
## 1. 列の定義
| 列 | 中身 |
|---|---|
| period | 期間の名前 |
| kind | 判定 / 参考 |

### 2.3 Forward(2026-10〜)
| period | hypothesis_id・quantity | looked_at | kind | alpha | registered_at | result | note |
|---|---|---|---|---|---|---|---|
| 2026-10〜 | **H006 γ(前のレースの偏り)** | 2026-12-29 と 2027-06-28 に 1 回 | 判定(予定) | 片側 0.01 | x | SECRET_RESULT_A | SECRET_NOTE_A |
| 2021〜2024 | phase31 H1〜H8 と phase115 H088 の再使用。これは四十字を越えるようにわざと長く書いた名前の列 | 10/26 | 件数だけ(着順は読まない) | — | x | SECRET_RESULT_B | n |
- 箇条書きは索引に入れない(SECRET_BULLET)

## 6. 表示が登録・見た物の記録
- 1 行 = 札を出した日
| date | kind(札・探索・外した) | name | definition_or_period | main_quantity | lineage(M-a〜M-e / 市場のみ) | n_tried(探索は試した本数) | overlap(重なる既存の登録) | count_and_rule(R4 の候補だけ) | result_one_line |
|---|---|---|---|---|---|---|---|---|---|
| 2026-10-31 | 探索(A2) | phase162 地方のオッズの遅れの試し | 地方 2026-10-30〜 | 一致の割合 | 市場のみ | 1 | なし | — | SECRET_ONE_LINE_C |
"""


def test_index_rows_columns():
    rows = ls.index_rows(INDEX_LEDGER)
    assert [r["行"] for r in rows] == ["11", "12", "19"]  # 1 章の列の定義の表・見出し・区切り・箇条書きは入れない
    assert rows[0] == {"行": "11", "日付": "2026-12-29", "節": "2.3", "番号": "H006", "種類": "判定", "名前の先頭": "H006 γ(前のレースの偏り)"}  # 太字の ** を外す
    assert rows[1]["日付"] == "—" and rows[1]["番号"] == "phase31・phase115・H088" and rows[1]["種類"] == "件数だけ"
    assert rows[1]["名前の先頭"] == "phase31 H1〜H8 と phase115 H088 の再使用。これは四十" and len(rows[1]["名前の先頭"]) == 40
    assert rows[2] == {"行": "19", "日付": "2026-10-31", "節": "6", "番号": "phase162", "種類": "探索", "名前の先頭": "phase162 地方のオッズの遅れの試し"}  # 6 章の 10 列の表


def test_render_index_excludes_results_and_counts():
    text = ls.render_index(INDEX_LEDGER)
    assert "SECRET" not in text  # result・note・result_one_line・箇条書きを写さない
    assert "| 11 | 2026-12-29 | 2.3 | H006 | 判定 | H006 γ(前のレースの偏り) |" in text
    assert "| 19 | 2026-10-31 | 6 | phase162 | 探索 | phase162 地方のオッズの遅れの試し |" in text
    assert "| 2.3 | 2 |" in text and "| 6 | 1 |" in text and "| **計** | 3 |" in text
    assert f"{len(INDEX_LEDGER.splitlines())} 行" in text and "sha256" in text


def test_kind_of():
    assert ls.kind_of("判定(1回だけ)") == "判定" and ls.kind_of("探索(開発の再使用)") == "探索"
    assert ls.kind_of("件数だけ(着順は読まない)") == "件数だけ" and ls.kind_of("読み方の固定(判定の前)") == "固定・記録"
    assert ls.kind_of("") == "その他"
