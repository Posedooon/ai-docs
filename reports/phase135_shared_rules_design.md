# phase135 設計: 結果の読み方の共通化(監査 2026-10-27 O-8)(v1)

2026-10-27。元: `reports/audit_2026-10-27.md` 5 章 O-8、`reports/audit_2026-10-27_logs/audit_ops_code.md` C6。凍結・Forward の登録・DB の構造・外部アクセスに触れないので reviewer は省く(CLAUDE.md)。表示と運用の振る舞いは変えない。

## 1. 事実(2026-10-27 に確認)

| 判定 | 場所 | 中身 |
|---|---|---|
| 確定(DB) | weekend_batch.is_confirmed・oddscap/snapshot.is_confirmed・track_bias_live._confirmed | 3 か所とも同じ式(着順 3 頭以上 + 単勝・複勝の払戻)。track_bias_fetch.confirm_reason はページを読む段の別の判定(頭数・オッズ・人気も見る)で、重複ではない |
| 取消・除外 | model_v2.split_runners・weekend_batch・oddscap/evaluate は「着順なし かつ 単勝オッズが空」。tracking.evaluate_predictions・build_site.results・site_nar は「着順なし かつ 単勝オッズが空か 0」 | 単勝オッズ ≤ 0 の行は keiba.db・keiba_nar.db とも 0 件なので、今は同じ結果。0 が入れば食い違う |
| 人気 | build_site.popularity・site_signals.popularity・site_jockey_trial._popularity | 3 か所とも同じ式(同じオッズは同じ順位) |
| 前の閾値 | pace.FRONT_THRESHOLD(凍結)・site_soon.FRONT_POS | 同じ 0.25 を別々に持つ |

## 2. 決定

- 新規 `src/keiba_ai/results_rules.py`: `is_confirmed`・`is_scratched(finish, win_odds)`(= 着順なし かつ 単勝オッズが空。本命の作り方 model_v2 と同じ)・`scratched_numbers`・`popularity`。朝の予想の照合(`config/predict_modules.json`、predict_race が読む物だけ)には入らない。
- 寄せる(振る舞いは同じ): weekend_batch の 2 関数(名前は残して中で呼ぶ)、build_site・site_signals・site_jockey_trial の人気、build_site・site_nar の取消、site_soon の閾値(pace.FRONT_THRESHOLD を読む)。
- **変えない**: 凍結(model_v2・pace・track_bias_live)、A1 の判定の集計(tracking。11/28 の判定の前)、T3(oddscap。朝の予想の経路から keiba_ai を離した設計 7.3 を保つ)、ページを読む段の confirm_reason。
- 変えない物は `tests/test_results_rules.py` で共通の定義と同じ答えになることを確かめる(食い違いの見張り)。単勝オッズ 0 は取り込みの誤りとして扱い、表示側の「0 も取消」は共通の定義に寄せる(今は該当 0 件)。

## 3. 検証

- `tests/test_results_rules.py`(新規)と、関係する既存のテスト(weekend_batch・build_site・site_signals・site_soon・site_nar・site_jockey_trial)。
- 反映は live_launcher の再起動の後(weekend_batch・build_site は子として起動されるので、次の起動から)。

## 4. 実装(2026-10-27)

- 設計どおり。site_jockey_trial・site_soon・site_nar は単独でも読めるよう src を sys.path に足した。テスト全体 1,448 件が通る(新規 test_results_rules 4 件)。
