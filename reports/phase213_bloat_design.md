# phase213 テストとデータの肥大化の整理(2026-11-05)

ユーザー 11/05「肥大化したテストコードやデータの最適化をお願い」。4 方向(テストの形・テストの時間・データのファイル・DB)を調べ、各候補を別の担当が反証で確かめた(読むだけ)。テストは固定(pin_guard 96 件)の対象外なので、テストだけで済む物は実装した。消す・圧縮する・DB に触る物はユーザーの確認待ち。

## 1. 実装した物(tests/ だけ。scripts・src・config は変えていない)

| ID | 中身 | 効果 |
|---|---|---|
| R1 | サーバーのテスト 5 本: `serve_forever(poll_interval=0.05)`(片付けの shutdown が 0.5 秒待っていた) | 21 → 5 秒 |
| R2 | test_simulation: 決定性の確かめを小さい設定(40 レース・10 回)の 2 回に。回復の判定は今の大きさのまま | −7.5 秒 |
| R4 | test_confirm_report の weekly: 騎手補正の節を差し替え。本物の keiba.db を開かず、jl.END の書き換えも漏れない | 5.9 → 0.005 秒 |
| R5 | phase181・h036: テストの一時の DB に `synchronous=OFF`・`journal_mode=MEMORY`(storage の 1 行ごとの commit。中身のハッシュは前後で一致) | 17 → 4 秒 |
| R6 | phase191: fit_b を nu 0.5・patience 5 に、早止めの assert(best < run)を足した | 6.4 → 2.8 秒 |
| R7 | pin_guard: 雛形のリポジトリをモジュールで 1 回作り、テストごとに複製 | −3 秒 |
| R8 | oddscap: packages_distributions をそのテストの中だけ cache | −0.8 秒 |
| R12 | m003 の合成を 160 → 100 レース(1 年 25 > 下限 10) | −1.5 秒 |
| T3 | 同じ本体の conn fixture 4 つを conftest に 1 つ | −24 行 |
| T1 | sys.path の差し込みを conftest で 1 回に。175 ファイルから差し込み 242 行・不要な import sys 171・ROOT 87・Path 121 を外し、noqa: E402 を 301 行外した。追跡済みのファイルだけ(並ぶ会話の未追跡のテストは触らない)。改行(CRLF・LF・混在)は各行で HEAD と同じ | 差し引き約 −710 行 |

結果: 2,091 件すべて合格のまま、全体 146 → 84 秒(テストの合計 139 → 78 秒)。通ったテストの名前の集合は前後で同じ。テストどうしで import する 11 本は単独でも合格。pin_guard check は全部一致。
今後の新しいテストは sys.path の差し込みが要らない(`tests/conftest.py` が scripts を通す。keiba_ai は editable)。

## 2. ユーザーの確認待ち(推し順)

| ID | 中身 | 効果 | 注意 |
|---|---|---|---|
| B1 | phase198(時系列オッズの 2 つの DB の作り直し)の続き。設計 4.0 の手順 1〜4 | 約 −34 GB(元の *.v1.db を消した後) | 昼に、調教の枠(08:00・11:00・14:00・18:00・23:30)と週次を避け、各段の前に承認。単複の段は今の C: の空き(約 26 GiB)では verify の空きの確かめ(元×0.35+12 GiB)で止まる → 馬連の元を先に消すか、確かめを直すかの判断が要る |
| D1 | logs の 11/03 より前の .log・.err 161 本を gzip(読み戻して一致を確かめてから元を消す) | −53 MB | 了承済みの規則は「30 日より前」。odds_capture.log・weekend_batch.log・jra_live.log・.json/.jsonl・lock は外す |
| D10 | __pycache__ 393 本・.pytest_cache(作り直される) | −7.5 MB | |
| D3・D4 | data/cache の v3_rows.pkl ほか 3 本を gzip(sha の一致を確かめ、gz は残す) | −223 MB | train_v3 は pkl が無いと黙って作り直すので、走らせる前に展開(STATUS に 1 行) |
| D5 | phase163 の records_dry.jsonl 2 本を gzip | −18 MB | counts_dry の sha と一致を確かめる |
| D6 | odds_ts の .txt 48 本を既存の gz_raw.py で圧縮 | −8 MB | 週次(火 22:00)と重ねない |
| R3 | test_simulation の合成を n 300 → 100 | −11 秒 | 回復の判定の余裕が 0.504 → 0.474(壊した fit_sigma は n=100 でも落ちる) |
| T7 | 閉じた phase211 のテスト 3 本と scripts 3 本を archive へ git mv | 24 件 | 前例 2713a34 |
| T8 | phase194〜196 のテストと scripts を archive へ | 18 件 | 11/03 は「一旦スルー」。閉じてよいかの確認 |

## 3. しない物(反証で危ない・効果が小さい)

- T5 一時 DB の作り方の共通化: 型・制約・位置の INSERT・わざと古い表があり、前向きの記録のテストの入力が変わる。
- T2(サーバーの fixture の共通化)・T4(テストどうしの import の移し替え)・T6(parametrize 8 組): 減るのは 20〜60 行で、安全のテスト(phase149)に条件が多い。
- R9 停止ファイルの行き先の差し替え: 本番の odds_fetcher を変える。時間の効果 0。
- R11 pytest-xdist: uv.lock が K1・H113・地方 v4・v3 の登録で固定。
- D9 target_snapshot の圧縮(−435 MB): phase163 の登録の写し(sha が登録に入る)。
- B2 keiba_nar.db の page_cache の圧縮(−2.65 GB): phase207 の水分の読みが生の HTML を正規表現にかけ、登録済みの phase210 の確かめが止まる。cache.py は T3 の基準。やるなら別の設計(ばんえいを外す・両方の形を読む・T3 の作り直しの許可)。
- B3・B4 keiba.db・keiba_hist.db の page_cache: 固定のコード(replay・h113_forward・graded_master ほか)が生の HTML を直接読む。
- B5 keiba_jv_hist_dev.db: 台帳 2 章 192 行の match_check の入力。−104 MB だけ。
- B6 keiba_training_hist.db の VACUUM(−109 MB)・D11 git gc(−9 MB)・T9 使われない fixture 1 本(−97 KB): 効果が小さい。
- D2 ログのローテーション: 今の伸びは年 100 MB 未満。D7(fetch.py の生を gz で書く)は phase198 の手順 2 と一緒に。
- D8 viz/site の保存の期間(年 1.6 GB): 前向きの記録が作り直しの中で書かれるので、期間の決めは別に相談。
- D12 data/paddock・tools/paddock_env: phase201 段 3a の進行中。paddock_env の 5.3 GB は uv のキャッシュとのハードリンクで、消しても空くのは約 0.1 GB。
- 他の DB(11 個)の空きページは 0 で、VACUUM では減らない。重なる索引も無い。

## 4. reviewer

テストだけの変更で、CLAUDE.md のレビュー必須(凍結・登録・台帳・DB の構造・外部アクセス)に当たらないので省いた。2 章の B1 は phase198 で reviewer 済み。
