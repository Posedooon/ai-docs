# phase249 夜の点検(全体のテスト + 固定のハッシュ、毎晩 21:00)

2026-11-09 ユーザー「1.2.は行う」(夜に回す作業の候補の 2 番)。設計・実装・登録は同じ日。reviewer は不要(凍結・登録・DB・外部アクセスに触れない)。

## 決定

- 目的: 同じフォルダで並ぶ会話がコードを直すので、朝の自動の処理(自動購入の係・直前の記録)が動く前に壊れを見つける。直すのは会話で、点検は知らせるだけ。
- 中身 `scripts/night_check.py`(読むだけ。DB・印・lock・外のサイトに触らない):
  1. 全体のテスト `python -m pytest -q -p no:cacheprovider`(直列。並列の部品は uv.lock に無く `uv run --with` は取得が要るので使わない)。30 分で打ち切り。
  2. 落ちた物の名前がそろっていれば(20 件以下)、その物だけもう 1 回。全部通れば「揺れ」(`flaky`)として残し、落ちとは数えない(11/09 の 1 回目で、テスト用の閲覧サーバーの接続が切られる揺れ WinError 10053 が 1 件出た)。
  3. `scripts/pin_guard.py check`(固定のハッシュ。予想の経路の基準 predict_modules も含む)。
  4. `logs/night_check/<日>.json`・`latest.json`(置き換え)・`<日>.log`(全文)。
- 通知: 見張りの条件 N12(`scripts/notify/ops.py`)。`ok` が false なら、明日が中央の開催日(土日と extra_race_days)なら critical、他は warning。`latest.json` が 50 時間より古ければ info(2 晩動いていない)。文はパス・記号なし。
- タスク `keiba-night-check`: 毎日 21:00、pythonw、1 時間で打ち切り、二重起動は無視、電池でも動く、逃したら次に動けるとき。控え `logs/night_check/task.xml`。21:00 はパドックの夜の処理(21:30〜)より前で、テストの約 2 分と重ならない。月曜は RACE 週次(21:00)と並ぶが JV-Link だけで軽い。
- 毎晩にした(ユーザーに出した案は「金曜の夜」)。前の晩に必ず走るので祝日の開催にも効き、約 2 分なので重くない。

## 確かめ

- テスト: `tests/test_night_check.py`(数の読み・判定・もう 1 回・書き出し)、`tests/test_notify_ops.py` の N12、`tests/test_no_window.py` の入口。
- 本物で 2 回(11/09 01:05 は揺れ 1 件で ok false → もう 1 回を足した。2 回目は 2,878 件合格・110 秒・pin 一致で ok true)。

## 今の状態

- 11/09 実装・タスク登録(次は 11/09 21:00)。N12 は通知の常駐(keiba-notify)を起こし直したときから効く(見張りは自分のコードを読み直さない)。
- 揺れたテスト `tests/test_phase149_bets_security.py::test_rejected_posts_do_not_lock_out_and_limits_are_per_sender`: 間隔の制限で 429 を返すとき、閲覧サーバーが本文を読まずに接続を閉じると、受け手が 429 でなく接続の切断を見ることがある(未確認の推測。直すかは別に相談)。
