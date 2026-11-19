# phase317 の経緯(守りの穴の設計)

## 2026-11-19 下書き v0.1

- 元の依頼: 11/19 夜、ユーザーが 3 つを並行で進めると決めた(ばんえいの守り phase316・この設計の下書き・問題台帳)。この会話は下書きだけで、レビューと実装は 11/24 以降。
- 番号: git log と reports/ で phase317 が空いているのを確かめた。phase316 は並行の会話が 8370e459 で取った。
- 読んだ物: STATUS、全体の整理(2.1 の P16・2.4 の P91〜93・3〜6 章・9 章)、付録の P16・P90・P91・P92・P93・P104・N-B8-1・N-B8-2、pin_guard.py 全文、model_freeze.json、freeze_models.py、weekend_batch.py の check_freeze、oddscap/modules.py・morning.py の該当箇所、phase188 設計の見出し、phase315 設計 4 章と 78 行、phase316 設計の pin_guard の扱い。

## 確かめたこと(読むだけ。結果の数字は読んでいない)

- `pin_guard.py check` は全部一致(11/19)。
- 今の .venv の Python は 3.12.10。版だけを見て、.venv の中は読んでいない。
- config/*.json は 87 本(git ls-files)。
- 凍結の日(26f76b19)から HEAD までの中身の差(改行を除く): backtest・betting・bias・rating・storage・pipeline・backtest_bets・optimize は差 0。results_rules は 10/27 に新しく作った物(+33 行)。
- 10/04 以降の変更の回数: parser 3・cli 2・tracking 4・jockey_names 1。ほかの 0848a713 は改行の入れ直しだけ。T3 の基準の作り直しは 8f2851bb(10/31 parser)と 0a920acb(11/11 cli、phase265)。
- 触る予定のファイル(pin_guard.py・freeze_models.py・eval_order.py・config/eval_order.json・weekend_batch.py・oddscap/modules.py・forward_guard.py・tests/test_pin_guard.py・.python-version・regression_snapshot.py・model_freeze.json そのもの)は、どの固定の元にも入っていない。pin_guard の SOURCES を今の作業ツリーで読んで交わりを取った。
- 凍結に足す 4 本は T3(4 本とも)と v3(betting)の固定に入っている。uv.lock は K1・H113・v4・v3 の固定。
- model_freeze.json を固定している登録は無い(reports/**/*.json を grep。当たりは deep_dive の文の言及だけ)。
- model_freeze の main.code_sha256 を全部回して読む道具は 5 つ: weekend_batch・pin_guard・oddscap/modules・m003_group_compare(v3 の段1・段2 が呼ぶ)・train_nar。新しい鍵を作るとどれも見ないので、既にある鍵に足す形にした。
- backtest_bets・optimize は cli のサブコマンド(backtest-bets・optimize)からだけ呼ばれ、予想の経路には入らない。
- フック(.githooks/pre-commit)は .venv の Python で pin_guard staged を走らせる。

## 付録と違う所

- P92: 付録の「H006 の 2 本は見張りから外れる」は、コミットの時点で pin_guard staged が止める。staged は元からパスを消すと「合わなくなる」で止まる(pin_guard.py:297-300)。だから害は「黙って外れる」ではなく、「作り直しが止まって、名指しで通すと外れる」。
- P16: 付録の足す案は「backtest・betting・backtest_bets・optimize」だった。backtest が使う bias・rating を足し、線を作る 2 本は外した(予想の経路に入らず、作った設定は main に入っている)。results_rules は夜の一括の取消の外しに効くので、問い(Q3)にした。
- P91: 案 b(名指しを求める)だと、初めての登録と K1・H113 の rebase も止まってしまう。この 2 つは今のまま通すと書いた。
- 発走前の予想の凍結の不一致(phase315 4 章から回された 3 つ目): 止めると開催日の画面が空になる。毎時の見張りの警告で知らせる今の形を続ける、と案に書いた(ユーザーは未決)。

## 2026-11-19 v0.2(同じ日の見直し)

- 夜の一括の T3 の確かめを check_freeze に入れると、同じ関数を呼ぶ朝の予想(morning.py:115)も止まるようになる。朝の予想は T3 の不一致を記録して続ける作り(:124)。見張りと check_freeze の一致のテスト(test_pin_guard.py:152-159)も崩れる。→ 夜の一括の入口(weekend_batch.py:181 の隣)に別の関数で置く形に直した。test_weekend_batch.py:99 に外す 1 行が要る。
- 案 a のログが「値の書き換え」だけだと、凍結の作り直し(⑤)の 4 本の足しがログに残らない → 「書き換えか足し」に直した。
- 足した確かめ: フックは有効(core.hooksPath = .githooks)。4 本は最初の凍結 b6330c15(10/02)からも中身の差 0。m003 の freeze_mismatches は H014-T6 の前向き・学び(h014_t6_forward.py:515-520・h014_t6_fit_ref.py:72-82)も呼ぶので、止まる物に足した。
- 見出しの「発走前は止めない」を「案」に直した。

## 2026-11-20 ユーザーの決め

- 設計 4 章の 3 つの問いと発走前の扱いに「全ておすすめで」。数え直さない・ログだけ(案 b は採らず、テスト 2 は書かない)・results_rules は入れない・発走前は止めない。設計 4 章を表にし、5 章の要約も合わせた。
