# phase147 地方の 30 分前の取り直し(nar_pre)の通信の不調の扱い

- 由来: `deep_dive_2026-10-28.md` の gap2。ユーザーの決定(10/28)「変える」。外部アクセス方針に触れるので reviewer 必須。
- 背景: phase132 O-3 で、地方の子の通信の不調(rc 28)はその日の停止(DAY_STOP)になり、2 開催日続くと全体の停止(ALL_STOP)になった。
  - この規則を実際の不調に当てはめると、10/25 は 42R 中 37R、10/27 は 59R 中 51R を v4 の入力から落とす(実際の欠けは 7R・4R)。10/16〜27 の除外は 19.3% になり、上限の 20% に迫る。
  - 観測した停止は、どれも名前解決の失敗(NameResolutionError。要求は netkeiba に届かない)。
  - 今の規則のままだと、look 1 までに全体の停止へ格上げされる見込みは約 70%(推測の模型)。

## 1. 変える物(決定)

| ID | 物 | 変え方 | ファイル |
|---|---|---|---|
| N-1 | 失敗の種類を記録する | `_with_network_retry` で、最後の例外を dns・conn・timeout に分ける。Stop(8) に kind を持たせ、`logs/net_fail_last.json` に {at, kind, host, pid} を書く。**終了コードは 28 のまま**(古い launcher と食い違わない) | `scripts/backfill_nar.py` |
| N-2 | 名前解決の失敗の待ちを短くする | 常駐の子は、dns のときの待ちを 300 秒から 60 秒(2 回)にする。直列の launcher をふさぐ時間は、10 分から約 2 分に減る。conn・timeout は 5 分のまま | `backfill_nar.py`(`Runner.dns_wait`)、`nar_pre.py`・`nar_bias_live.py`(各 1 行) |
| N-3 | nar_pre の rc 28 | その刻みを諦めて、次の 10 分の刻みで取り直す。dns は回数の上限を置かない(要求が届かないため)。dns 以外は**連続 3 回**でその日を止める | `scripts/live_launcher.py` の `finish_seq` |
| N-4 | 全体の停止への格上げ | dns の 28 は `net_stop_days` に数えない(nar_pre・nar_bias とも)。dns 以外は今のまま(2 開催日で ALL_STOP) | 同上 |
| N-5 | 見える化 | nar_pre が刻みを飛ばしたら、その日の状態に回数(`net28_skips:nar_pre`)を書き、警告「v4 の入力が欠ける恐れ」を 1 日 1 回出す | 同上 |

種類は、ファイルの `at` が子の開始より後のときだけ使う。無いか古ければ conn とみなす(安全側)。

## 2. 変えない物

- `action()` の表(nar_bias の 28 は DAY_STOP のまま、2・5 などは ALL_STOP)。
- 1 日 80 ページ・3 秒間隔・窓 35〜15 分・nar_predict の扱い(rc ≥ 20 は ALL_STOP。朝の 1 時間の再試行も今のまま)。
- 凍結・v4 の登録・nar_predict の CODE_FILES(`nar_predict.py` は変えない)。live_launcher・nar_pre・backfill_nar・nar_bias_live は、どの登録・凍結にも入っていない(10/28 に grep で確認)。

## 3. 要求の量と取得の方針

- dns: 名前が引けないので、netkeiba には接続しない。1 刻みで名前解決を 3 回するだけ。
- conn・timeout: 1 刻みで最大 3 回の要求。連続 3 刻みで止まるので、最大 9 回。今(1 刻みで止まる)より最大 6 回多い。
- `docs/scraping_design.md` 5 章「ネットワークエラー時は当該ページのみスキップし、バッチ全体は継続」に、今より近づく。

## 4. 古い launcher との関係(再起動まで)

- 子の変更(N-1・N-2)はすぐに効く(子は毎回新しく起動されるため)。古い launcher は 28 を今のまま DAY_STOP にし、`net_fail_last.json` は読まない。したがって、今より悪くはならない。
- N-3〜N-5 は、launcher の再起動(22:00 以降、ユーザーの許可)で効く。

## 5. テスト(ネットワークなし)

- 分類: NameResolutionError を含む ConnectionError は dns、ほかの ConnectionError は conn、Timeout は timeout。
- 待ち: dns は `dns_wait`、conn は `NET_WAIT`。ファイルに kind が書かれる。終了コードは 8 のまま。
- launcher(nar_pre):
  - 28(dns)のとき、その刻みは done になり、day_stopped に入らず、net_stop_days にも書かない。
  - 28(conn)が 3 回連続でその日を止める。成功すると連続の数は 0 に戻る。
  - conn の 28 が 2 日続くと ALL_STOP。
  - ファイルが古ければ conn として扱う。
- launcher(nar_bias): 28(dns)はその日の停止になるが、net_stop_days には書かない。
- 既存の `test_phase132_live.py`・`test_phase59_live.py`・`test_nar_predict.py` を流す。

## 6. リスク

- 分類の誤り(dns と判定したが、実はサイト側の拒否): 名前解決の失敗は、サイトの拒否の形にならない(403 は 22、HTTP の連続は 25)。サイト側の DNS が落ちた場合も、要求は届かない。
- 再起動を忘れると N-3〜N-5 が効かない: STATUS に書く。
- 1 刻みが dns で 2 分ふさがる間に、ほかの子が遅れる: 今の 10 分より短い。

## 7. レビューの指摘と対応

(レビューの後に記入)
