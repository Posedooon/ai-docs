# phase243 設計: 買えたか分からない結果で中央の自動投票を止めない(v1、2026-11-08)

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

## 2. 変えるファイル

- `scripts/ipat_buy.py`: place の不明で STOP を書かない。`write_stop` を消す。冒頭の説明と注記。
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
