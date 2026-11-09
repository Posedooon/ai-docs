# phase251 build_site.py を分ける(関数の中身は変えず移すだけ)

2026-11-09 ユーザー「1.は行う」(11/06 の決定 7「次の開催の無い月〜木に、build_site から分ける」、review_2026-11-06 7 章)。live_launcher の分割は今回やらない。reviewer は不要(凍結・登録・DB・外部アクセスに触れない。前向きの記録を書く関数も運ぶが、記録のバイト列が同じことを確かめる)。

## 決定

1. **機械で分ける**: 並ぶ会話が build_site に札を足し続けている(11/09 にも phase248 坂路の札)ので、手で切り貼りしない。`scripts/tools/split_build_site.py` が今の build_site.py を AST で読み、表(名前 → 行き先)どおりに最上位の def・class・代入の元の文字列をそのまま移す。表に無い名前は build_site に残す(後から足された物は安全側)。入れ替えの直前に最新の build_site.py から作り直す。
2. **行き先**(既にある site_*.py と名前は重ならない。下ほど上に頼る、逆は無い):
   - `site_base.py`: 複数の行き先が使う定数と共有の物(ROOT・JST・CSS・NAV 系・PREV・BUILT・NETKEIBA_* 等)。sys.path の設定も。
   - `site_html.py`: 部品(page・heading・stat・panel・pct・waku・num_chip・fin_badge・hl_row・combo_html・verdict_tag 等)。
   - `site_shape.py`: 展開の図・隊列・ペース・ハナ・坂・動き(_pace_acc〜jockey_adj_section)。
   - `site_race.py`: レース詳細(race_page とその部品、札の central_*・*_tags。坂路の札 central_slope_fast・slope_fast_tags もここ)。
   - `site_results.py`: 的中・校正・回収率(plan_status〜stats_records、_roi_rows〜results_page)。
   - `site_day.py`: 日・トップ・過去・直前(day_page・index_page・archive_page・soon_*・race_card・race_row 等)。
   - `site_trends.py`: 案内・偏り(guide_*・bias_rows・bias_line・trends_page)。
   - build_site に残す: build()・main()・swap_in・write_page・write_today_pages・write_ev_pages・状態の節(status_section・jv_update_row。テストが LAUNCHER_DIR・JRA_LIVE_DIR・PREV を差し替えるため)と、先頭の try の import(site_bets 等)。
3. **読み込み**: 道具が各関数の使う名前を数え、行き先の頭に `from site_base import ...`・`from site_html import ...` と標準の import を書く。下から上へ頼る名前、逆向きの輪、`global` 文(SOON_HELPERS)、テストが差し替える名前を使う関数が動く場合は、作るのをやめて名前を出す(表を直す)。
4. **今の呼び方を残す**: build_site は移した名前を全部読み込み直す(`build_site.page` など。テスト 104 種類・site_nar・site_banei・manbaken_fit 等がそのまま動く)。関数の中で遅れて import している site_signals 等はそのまま。
5. **入れ替えは 1 回のコミット**: 常駐は作り直しのたびに `scripts/build_site.py` を新しいプロセスで起こすので、止めずに次の回から新しい形になる。作り直しの最中に書き換えないよう、`logs/live_launcher/build_site_<日>.log` の最後が終わっているのを見てから書く。戻すときは git revert 1 回。

## 確かめ(全部通ったら入れ替える)

1. 道具の中の確かめ: 元の最上位の文の集まり = 残した物 + 移した物(抜け・重なり 0)、移した文字列は元と 1 バイトも違わない、全部の新しいファイルが compile できる。
2. 全体のテスト(phase249 の夜の点検と同じ形)と `pin_guard.py check`。
3. **写しの場所で作り比べ**: 一時の場所に scripts・src・config・reports を写し、DB(本体直下の *.db)はハードリンク、data・logs の小さい物は写す。分ける前の版 A と分けた版 B の `build(now=固定)` を同時に動かし、続けて A をもう 1 回(A2)。A と A2 で違うページ(時刻に頼る物)を除き、B のページと書いた記録(data・logs の差)が A と全部同じ。本番の viz/site と記録には触れない。写しは終わったら消す。
4. 入れ替えの後: 次の常駐の作り直しのログが ok、`http://127.0.0.1:8765/` のトップ・中央と地方のレース詳細が開く。

## 並ぶ会話との約束

- 入れ替えの前に ListAgents で並ぶ会話へ「HH:MM〜HH:MM は build_site.py を直さない」と伝える。
- 入れ替えの後は build_site.py の先頭の説明に「札は site_race.py、図は site_shape.py …」の表を置き、STATUS 5 章の「全体の見直し」の行を直す。

## 今の状態

- 11/09 設計 → 道具 `scripts/tools/split_build_site.py`(`--check`・`--out`・`--allow-try`)・作り比べ `scripts/tools/split_compare.py`・テスト `tests/test_split_build_site.py`(10 件)。
- 11/09 深夜の作り比べ(b89d885 の版、`logs/phase251_compare.json`): 既定の表で `--check` が通り、A と B の viz 2,004 ファイルが全部同じ(A と A2 の違い 0)。行数は site_base 272・site_html 351・site_shape 418・site_race 647・site_results 326・site_day 374・site_trends 108、build_site 3,763 → 1,671(移した文 192)。坂路の札・調教の種類の札(central_train_kind・train_kind_tags)は site_race。
- 分かったこと: `page()` が try の import で決まる名前(BET_JS・READ_JS・site_reads・CSS_FILE、CSS は try の中で `+=`)を使うので、page を呼ぶ関数の多く(race_page・day_page など)は既定では build_site に残る。try も site_base に移す案(`--allow-try`、build_site 934 行)は、スクリプトとして起こしたときに site_base → site_bets → build_site → site_base の読み込みの輪になる恐れがあり、try が例外を握りつぶして機能が黙って消えうるので、**今回は既定の版で入れ替える**(11/09 判断。後で変えるなら別に)。テストが差し替える JRA_LIVE_DIR・LAUNCHER_DIR を使う関数(race_meta・load_post_times など)はどちらでも残る。
- 確かめられていない物: 記録の書き手 7 つは本当の今の時刻が発走前のときだけ書くので、深夜の回は記録の比べが 0 件。作り比べは build_site を読み込んで build() を呼ぶ形で、常駐と同じ `python scripts/build_site.py` の形は試していない。
- **11/09 昼に入れ替え済み**(予定の 11/10〜12 を待たず、地方の発走前のレースがある月曜の昼に行った):
  - 作り比べ(11:06〜11:20、`--fresh-today --script` を足した。build_site は前回と同じ版): viz 2,053 ファイル同じ。写しの中で今日の行を外した地方の記録 2 つ(signals・place_trial 各 48 行)は、書いた時刻を除いて A と B が同じ。スクリプトとしての形も A・B とも終了 0・swapped・1,727 ページで viz/site が同じ。写しのテストで落ちる 5 件は元のコードでも同じ(写しに git が無い等)。
  - 11:21 に scripts/ へ置き、本体の全体のテスト 2,998 件と pin_guard が通った → コミット 632b26e(道具)・06c0ba2(入れ替え)。11:30:45 の常駐の作り直しが ok(1,727 ページ、前の版と同じでリンク 2,047・書き直し 2)。トップ・中央と地方のレース詳細・直前・成績が開く(trends.html の 404 は 10/25 から作っていないため)。
  - 残る確かめ: 中央の記録の書き手(印・来にくい人気薄・ハンデ増・坂路・調教の種類)は、平日は中央の発走前のレースが無く、実際に書く道はまだ通っていない(名前の解決は道具の静的な確かめで済み)。**11/14 の朝**に data/signals・unwon_fade・handicap_up・slope_fast・train_kind に 11/14 の行が出たかと `logs/record_errors_2026-11-14.json` を見る。
  - 始める日が先の札(作業依頼2 の会話の気づき): 写しの config だけ train_kind の start と hour_move_display の missing_from を 11/01 にずらし、0b18e09(入れ替えの前)と今の版で作り比べ(`--before --config-set`)。2,053 ファイル同じで、調教の種類の札 11 ページ・26 個、1 時間の動きの「確認できない」92 ページが A・B とも出た(札を付ける道は通った。記録を書く道は 11/14 の確かめのまま)。途中で、写しに data/raw/jravan/daily の取得の状態が無く調教の種類の札が A・B とも 0 個になる抜けに気づき、その 3 ファイルだけ写すよう直した。
  - 戻すときは `git revert 06c0ba2`(先頭の表のコミットがあれば先にそれも)。
- 入れ替えの前に書いた手順(済み)(発走前のレースがある昼に。11/10〜11/12、並ぶ会話に ListAgents で「この間 build_site.py を直さない」と伝えてから): (1) 最新の build_site.py で `split_compare.py` をもう 1 回(記録の行は書いた時刻 built_at を除いて突き合わせる。約 14 分)、(2) B の写しで `python scripts/build_site.py` を 1 回(写しの viz へ。swapped true とページ数が A と同じ)、(3) 道具の `--out` を一時の場所に書き、scripts/ へ写して全体のテスト・pin_guard、(4) ファイルを指定して 1 回のコミット、(5) 次の常駐の作り直しのログが ok・トップと中央・地方のレース詳細が開く、(6) build_site.py の先頭に「札は site_race.py、図は site_shape.py …」の表、STATUS の行を直す。戻すときは git revert 1 回。
