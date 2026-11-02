# phase62 の表示の比較

- すべて同じ**合成データ**(テスト用の架空の値。実在のレース・オッズではない)で作ったサイトを Edge で撮った。「今日」は 2026-10-11 12:30(JST)に固定。
- before_after_*.jpg: 左 = 変更前(code の 4fea6c0)、右 = 変更後。変更前は端末の設定に合わせて色が変わる作りで、撮った環境では明るい色。
- mock_vs_after_*.jpg: 左 = モック(ai-docs の main の reports/visualization_ui_mock_v1.html)、右 = 変更後。モック準拠の判断は設計書 10章。
- 幅: *_desktop = 1100px、*_mobile = 390px。対象: top / home = 予想ホーム、race = レース詳細、results = 成績・検証。
