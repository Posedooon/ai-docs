# phase243 設計: 買えたか分からない結果で中央の自動投票を止めない(v1.1、2026-11-08。v1.1 は reviewer 3 件の反映)

元: ユーザー「一回でも登録失敗したら、その日はもう投票しない、という縛りは消していいです」→ 2 択(続けて 2 回で止める/全部なくす)から「全部なくす」(11/08)。伝えた心配: 認証の誤りでログインの失敗が重なると IPAT が使えなくなるおそれ(回数・IPATGO の rc で見分けられるかは未確認。phase241 設計 4 章)。お金と外部(IPAT)への口に触るので reviewer を通す。

## 1. 決めたこと

- 中央(IPAT)の止めの印 `data/ipat/STOP` を、プログラムが自分で書くのをやめる。今まで書いていた 3 か所:
  1. `ipat_buy.place()` の「不明」(rc ≠ 0・時間切れ・例外): 不明の結果の行(rc・所要秒・備考・ipatgo.exe の残り)を書くだけにし、次の買い目はそのまま送る(続けて送るときの 1 秒あけは今のまま)。
  2. `ipat_auto.settle_orphans()`(lock が無いのに結果の無い本番の intent = 送る途中で落ちた): `result unknown`(note `orphan`)を足すだけ。手の buy はその旨を出して先へ進む(断らない)。
  3. 手の buy の Ctrl+C など(`_manual_buy` の `BaseException`): STOP を書かず、`settle_orphans` で `result unknown` を足して投げ直す。
- `ipat_buy.write_stop()` は呼ぶ所が無くなるので消す。
- 残す守り(変えない): 同じ鍵は 1 日 1 回(不明でも送り直さない。`refuse_reason` の duplicate・`_done_keys` は intent から)、不明も上限に数える(`spent` は intent から)、締切・上限・lock・arm、`data/ipat/STOP` があれば送らない(手で置く止め。disarm も今のまま)。
- 手の buy・stat・history の「続けて 2 回うまくいかなければ `cred set` まで断る」(phase241)は手の操作の決まりなので残す。自動の送り手は見ない(今のまま)。
- 対象外: 地方(SPAT4、`data/nar_bet/STOP`)は画像の認証・知らない画面で止まる物で、回避しない決まり(CLAUDE.md 4)。JV-Link の取得の止め(late_drop・late_odds の時間切れ・恒久的な失敗)は投票の失敗ではない。
- `scripts/late_drop.py`・`config/late_drop.json` は変えない(台帳 6 章の phase242 の行のハッシュのまま)。STOP を見る所は手の止めとして効く。
- **送りの間隔**(レビュー 1): 前の ipatgo.exe が終わってから `gap_sec`(説明書の 1 秒)あけて次を呼ぶ。place の呼び出し・送り手(ipat_auto・late_drop・手の buy・照会)をまたいで、`data/ipat/last_call.json`(終わった時刻・rc・残り。値・組番は持たない。ipat.lock の中で読み書き)で測る。読めなければ 1 秒待つ。待った後は締切・STOP を見直す(今の続けて送るときと同じ)。前の呼び出しで ipatgo.exe が残り、今も動いていれば、台帳に書かずに `refused: lock` で返す(送り手は lock と同じく後でもう一度)。
- **不明を数えて見せる**(レビュー 2): `ipat_buy.live_results()`(今日の本番の ok・不明の数と、不明の内訳 rc・時間切れ・途中で落ちた)を、送り手の状態 `auto_<日>.json` の `today`(と回ごとの `unknown`)と `ipat_buy.py check` の `results_live` に出す。`plan_up_wide.py report` に不明の件数と額の列を足す(分母「送って受け付けられた額」の定義は変えない)。
- **確かめ**(レビュー 3): 本物の place と偽の ipatgo(rc ≠ 0)で once・decide を通す。late_drop のテストの偽の place は STOP を書かない形にし、手で置いた STOP で残りを送らない確かめは別に残す。

## 2. 変えるファイル

- `scripts/ipat_buy.py`: place の不明で STOP を書かない。`write_stop` を消す。前の呼び出しからの間隔(place・query)、`live_results`、check の `results_live`。冒頭の説明と注記。
- `scripts/plan_up_wide.py`: report に不明の件数・額(`tests/test_plan_up_wide.py`)。
- `scripts/ipat_auto.py`: `settle_orphans` の STOP を消す。`_manual_buy` の orphan の文言と続き、`BaseException` の扱い。冒頭の説明。
- `tests/test_ipat_buy.py`・`tests/test_ipat_auto.py`: 不明・orphan・Ctrl+C の期待を STOP 無しに。`tests/test_late_drop.py` は注記だけ(手で置いた STOP)。
- 文書: phase186・218・239・241・242 の設計の「不明で STOP」の行、OPERATIONS_LIVE 10 章、reports/README.md に 243 の行。

## 3. リスク

- 認証の誤り: 送るたびにログインが失敗し、IPAT が使えなくなるおそれ(回数は未確認)。ユーザーが承知で選んだ。気づくのは台帳・`ipat_buy.py check`・通知(送り始めはユーザー)。
- 時間切れの後: `subprocess.run` が ipatgo.exe を止める。残りは tasklist で記録するだけ(今のまま)。
- 送る最中の強制終了: `ipat.lock` が残ると消すまで送れない(今のまま、まれ)。
- 不明が続く日も、不明は上限に数えるので使える額は増えない。

## 4. 検証

- 偽の ipatgo で: rc ≠ 0 → STOP が無く 2 件目は送る、同じ鍵は duplicate、不明も上限に数える。orphan → unknown が付き STOP 無し、手の buy は進む(同じ組は `--again` が要る)。Ctrl+C → unknown・STOP 無し・例外は上がる。
- 関係するテスト(test_ipat_buy・test_ipat_auto・test_late_drop・test_phase212_repo・test_notify_*)→ 共通の守りを変えるので全体。本物の送りはしない(Claude は起こさない)。

## 5. reviewer

| 指摘 | 対応 |
|---|---|
| 1 続けて送るときの 1 秒が place の呼び出しをまたぐと効かない(once は 1 点ずつ place を呼ぶ。ワイド 3 点が間を空けずに続く)。時間切れで ipatgo.exe が残っても次をすぐ起こす | `data/ipat/last_call.json` で前の終わりから 1 秒を測る(送り手・照会をまたぐ)。残っていて動いていれば台帳に書かず lock で返す |
| 2 不明がどこにも数えられず、失敗が続いても「送った」に見える(once の sent・report は ok 以外を落とす・通知は送らない状態) | 状態の `today`・回の `unknown`、check の `results_live`、report の不明の件数・額 |
| 3 確かめが本物の place を通らない(late_drop の偽の place が自分で STOP を書く) | 本物の place + 偽の ipatgo で once・decide。偽の place は STOP を書かない形に、手の STOP の確かめは別に |

## 6. 今の状態

- 11/08 設計 v1 d292f6e → reviewer 3 件 → v1.1 acfffb6 → 実装。関係するテスト 317 件・全体 2,794 件が通った。pin_guard は全部一致、`late_drop.py`・`config/late_drop.json` のハッシュは台帳 6 章のまま。
- 本物の送りでは試していない(Claude は起こさない)。前の ipatgo から 1 秒は、次の本番の日(ユーザーの arm の後)に台帳の時刻と `data/ipat/last_call.json` で確かめる。
