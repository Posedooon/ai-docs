# phase314 スクリプトのコードのレビューの依頼(Fable、2026-11-19 7 時以降に渡す要約)

読む物(要約だけで答えず、先にこれを読む): 設計書 `reports/phase314_a1_fixed_shadow_design.md`(言葉の説明・2 章・8 章)、
`scripts/phase314_refit.py`(全体)、`scripts/a1_fixed_parts.py`(preprocess_history・jockey_key_patch・run_arm・countable・settle_win)、
`scripts/a1_fixed_shadow.py`(cmd_run・_run_day・read_and_snapshot・counts)。比べる元: `src/keiba_ai/backtest_bets.py:92-146,251-294`、
`src/keiba_ai/backtest.py:111-172`、`scripts/oddscap/morning.py:134-202`、`src/keiba_ai/cli.py:236-320`。

決めたこと:
- 修正版の予想1 を、現行方式・修正方式・比較方式の 3 つで毎朝計算して記録する(画面に出さない)。本番の cli.predict_race を毎朝の本番の予想(T3)と同じ引数で、方式ごとに別のプロセスで呼ぶ。
- 修正方式の直しは 3 つ: 過去の成績で取消の馬だけ除き中止は最下位(keiba.db のコピーを書き換える)/見送りの基準値と係数 β を 2021〜2023 で作り直す/騎手名を DB の書き方にそろえる(このプロセスの中だけ)。
- 作り直しは 1 回だけ(phase314_refit.py)。2020-01〜2023-12 だけを読み、払戻は行の有無だけ。係数 β は 1 着だけを読み、基準値は自信スコアの分位。比較方式は凍結中の値を作った手順(load_race_cases)をそのまま同じ期間に当てる。

見てほしいリスク(最大 5 件、重大な物だけ):
1. phase314_refit.py の cases_window が load_race_cases と本当に同じ手順か。cases_fixed が「書き換えたコピーに build_feature_history(before_date=日) を当てた状態」と同じか。
2. 作り直しが 2024 年以降の行・払戻の金額を読む道が無いか。1 回だけの安全装置(台帳の開始の 1 行・出力があれば止まる・ready との照合)に抜けが無いか。
3. 判定の対象に入れる条件(countable)と払戻の計算(settle_win)が、設計 2 章・3 章 Q6・Q7・8.2 と合うか。
4. 記録のプログラムが本番の運用(T3・lock・keiba_odds.db)を待たせたり止めたりしないか。

確かめ済み: テスト(常設 6・1 回だけ 2。わざと壊した 9 通りで落ちる)、全体 3166 本、本物の 11/15 で現行方式が 36 レースとも T3 と一致。
返事: 指摘は重大な物だけ最大 5 件。各件にファイル:行・何が起きるか・直し方。コードで確かめられる物は確かめてから書く。
