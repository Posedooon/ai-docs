# phase157 実装の記録

## 2026-10-29

- 設計 v1 を書き、同じ会話で実装(表示だけ、reviewer なし)。commit 21c18f6(表の再生成前)。
- `scripts/market_band_roi.py` を 1 回実行(13:22、30 秒)。既存の行の値は全部同じ(差は `s1`・`made_at`・`script_sha256` だけ。scratchpad の比較スクリプトで確認)。
- S1 の行: 地方 7,527R、馬単 抜けた馬 → 2〜4 番人気 77.3% [75.2, 79.5]・複勝 95.3% [94.6, 96.0](phase156 のダートだけの値と同じ)。中央 514R、馬単 88.6% [79.0, 98.2]・複勝 96.1% [93.3, 98.9]。
- テスト: test_site_market・test_site_soon・test_site_glance・test_site_fade・test_site_signals 32 件 + 表のファイルの検査。
- 印の記録(`data/signals/`)の中身は変えていない(`site_signals.record` に渡す info・by_num は同じ。odds は返り値にだけ足した)。
