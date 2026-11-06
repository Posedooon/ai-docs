# phase225 名前解決の失敗(DNS)は制限なく取り直す(2026-11-06、ユーザーの指示)

ユーザー 11/06「取得について、全体的に DNS 障害の場合は制限なく再開(リトライ)するようにしてほしい。429 や 403 等で弾かれていないなら、止める意味がない」。

## 1. 決定

- **D1 判定の共通化**: 名前解決の失敗の判定を `src/keiba_ai/fetcher.py` の `is_dns_failure(exc)` に置く(例外の入れ子をたどり、`NameResolutionError`・`socket.gaierror`・「getaddrinfo failed」等の文、Playwright の `ERR_NAME_NOT_RESOLVED`)。`backfill_nar.net_fail_kind` はこれを呼ぶ。文字の「dns」だけでは dns にしない(今までどおり)。
- **D2 HTTP の取得(PoliteFetcher)**: 名前解決の失敗は、要求がサイトに届いていないので**失敗に数えず、`dns_wait`(60 秒)あけて取り直す。上限は `dns_max_wait` 秒(None = 上限なし、既定)**。待ちの間も 10 秒ごとに `dns_stop`(そのスクリプトの停止ファイル)を見て、あれば元の例外を投げる。1 日の要求数にも数えない(届いていないため)。403・429・503・Bot 対策・HTTP の連続の扱いは変えない。接続断・タイムアウトも変えない(サイト側の拒否と見分けにくいので今の数のまま)。判定の順は「応答のある例外(HTTPError・response 付き・BotBlockedError・RobotsDisallowedError)は先に dns ではない」→ 入れ子をたどる(reviewer 4)。
- **D3 一括の取得**(backfill_nar・backfill_hist・pedigree・graded・blinker・weekend_batch・cli の backfill): D2 の既定(上限なし)。停止ファイルで止まる。
- **D4 常駐の子**(nar_pre・nar_bias・nar_predict・banei・jra_live・track_bias): 1 回の実行の中の待ちは `LIVE_DNS_MAX_WAIT` = 300 秒まで(reviewer 3: 遅れて取る値を減らすため 600 → 300。刻みは 5〜10 分なので、諦めて次の刻みで取り直す方が時刻の意味を保てる)。それを越えたら子は「dns」の種類を書いて終了コード 28(jra_live も 28 を足す)。**launcher は dns の 28・1 を回数に数えない**: nar_pre・nar_bias は刻みを飛ばして次の刻み(nar_bias は今まで dns でもその日の停止だったのをやめる)、nar_predict・jra_morning・jra_races は 10〜20 分後に取り直す(tries に数えない)、jra_pre・jra_bias は次の刻み。全体の停止・その日の停止・2 開催日の印には今までどおり数えない。
- **D5 jra_live の連続の失敗(MAX_FAILS 5)**: 名前解決の失敗は journal に `result: skipped`(why「名前解決の失敗」)で書き、failed に数えない。その時点で 28 で終わる(残りのレースは次の起動で)。
- **D6 T3(JRA 公式の発走 10 分前)**: `jra_error:dns` の区分 `dns`(区分 1)を足し、`failure_streak` の transient に数えない。1 レース 1 回の記録はそのまま(窓の中の取り直しは足さない。欠けは `dns` と記録)。
- **D7 netkeiba のオッズの描画(odds_fetcher)**: dns は試行の数に数えず 60 秒あけて取り直す(上限 300 秒、常駐の予想の中なので)。越えたら `dns_failed`。
- **D8 パドック映像**: `fetch_targets` の例外が dns なら `stop_kind: dns` とし、`run_targets` は errors・streak に数えず `error_wait_sec` あけて続ける(上限なし。窓の終わり・STOP・FETCH_STOP で止まる)。
- **D9 変えない物**: JV-Link(jvodds・調教・RACE・DIFN。名前解決の失敗の形が違う)、通知(送信)、`src/keiba_ai/cli.py`(凍結)、予想のモジュール(fetcher は predict_modules の外)。

## 1.1 v1.1 接続断・タイムアウトにも広げる(2026-11-06、ユーザー「もちろん、接続断も広げてください」)

- **E1**: 接続断(ConnectionError・接続のリセット・Playwright の `net::ERR_*`)・タイムアウト(read/connect timeout・Playwright の Timeout)も、名前解決の失敗と同じく**失敗に数えず取り直す**。判定は `is_net_failure(exc)`(= dns か、応答のない通信の例外)。応答のある例外(HTTPError・403・429・503・Bot 対策・robots)は今までどおり(サイトの明示の答え)。
- **E2 PoliteFetcher**: `net_wait`(60 秒)あけて取り直す。上限 `net_max_wait`(一括 None = なし、常駐 `LIVE_NET_MAX_WAIT` 300 秒)。停止ファイル `net_stop`。届いた要求だけ要求数に数える(接続断・タイムアウトは届いたか分からないが、数えないほうに倒す。1 日の上限は今は設けていない)。`dns_*` の名前は `net_*` に改める。
- **E3 backfill_nar の Runner**: 12 回 × 5 分の自前の再試行と `net_retries` をやめ、fetcher が上限で諦めたら(常駐)即 Stop 8(kind = dns/conn/timeout)。一括は fetcher が上限なしで待つ。
- **E4 launcher**: 28(通信の不調)はどの子でも回数・その日の停止・全体の停止に数えない。地方の「名前解決以外は 1 日 3 回でその日の停止」(phase147 N-3・phase192)と nar_bias の「1 回でその日の停止」をやめる。名前解決以外が 2 開催日続いたときの印 `logs/live_launcher.nar_net` と警告(phase192、人が確かめる)は残す。状態の `net_retries:<子>`・`net28_skips:<子>` が回数。
- **E5 jra_live**: 通信の不調(`is_net_failure`)は failed(MAX_FAILS 5)に数えず、journal に skipped で書いて 28。track_bias_fetch も同じ。
- **E6 T3**: `failure_streak:transient`(通信の揺れの連続 3)の停止と 30 分の自動の再開(phase132 O-1b)をやめる(`TRANSIENT_LIMIT = None`)。読み取りの失敗の連続(parse、ページの形の変化の疑い)は今までどおり止める。窓の中の取り直しは足さない(1 レース 1 回のまま)。
- **E7 netkeiba のオッズの描画**: 通信の不調は試行(retry_waits)に数えず 60 秒あけて取り直す(上限 300 秒)。描画以外の例外は今までどおり 3 回。
- **E8 パドック映像**: 通信の不調(`is_net_failure`)は errors・streak に数えず 60 秒あけて続ける(上限なし。窓の終わり・STOP・FETCH_STOP で止まる)。それ以外の例外は今までどおり error_retries・error_streak_max。401・403・429・5xx の扱いは変えない。
- **E9 変えない物**: HTTP の状態コードの扱い(403・429・503・5xx の連続 = Stop 5)、Bot 対策、robots、JV-Link、通知、cli.py。

リスク(v1.1): サイトが接続を落として拒んでいる場合でも止まらず、60 秒ごとに 1 回ずつ送り続ける(間隔の制御は通る)。403・429 が返れば今までどおり止まる。2 開催日続いた印と警告で人が気づく。

### reviewer v1.1 の指摘と対応(2026-11-06、1 往復)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | `is_net_failure` が通信以外(OSError・JSON・SSL)を取り込み終わらない | 許可リストにする: dns、`requests.Timeout`、`requests.ConnectionError`(SSLError・ProxyError を除く)、`ChunkedEncodingError`、組み込みの ConnectionError 系・TimeoutError、Playwright の TimeoutError と `net::ERR_*`(`ERR_CERT_`・`ERR_SSL_` を除く)。OSError 一般・sqlite3・JSON は入れない。試験を足す |
| 2 | 28 で抜けた子の起こし直しが 60 秒の間隔を外れる | 子は fetcher の中で 60 秒以上あけて 5 分待ってから 28 を返す(初回の失敗で即 28 にはならない)。launcher の取り直しは次の刻み(5〜10 分)か retry_at(10〜20 分)。停止ファイルのときだけ即 Stop 0 → 全体の停止(今のまま) |
| 3 | タイムアウトは届いている恐れ・ページごとの枠で数倍送る | 名前解決の失敗以外は要求数に数える。待ちは 60 → 120 → 240 → 300 秒に伸ばす(止めない)。常駐の枠は子の 1 回の実行で最初に尽きたページで終わる(次のページには進まない) |
| 4 | 拒まれていることを見分ける安全弁 | 止めずに警告: launcher は名前解決以外の 28 がその日 3 回で状態の警告 1 回(地方・中央とも)、2 開催日の印は今のまま。パドックは run の結果に `net_waits`(朝の確認に出る)。fetcher は取り直しのたびにログ。通知への掲載は送り始めた後に相談 |
| 5 | T3 の transient の停止をやめた後の古い状態・11/7 の試しとの順番 | 停止の状態は日ごとのファイルなので翌日に残らない(`resume_after_failure` は parse に残す)。11/7 の試し(phase185)は fetcher を `net_max_wait=0` で作り、設計どおり再送なしのまま(T3 の変更は launcher の起こし直しから) |
| 補 | Runner の自前の再試行をやめると 5xx の扱いが落ちないか | 5xx・429・503 は PoliteFetcher の HTTPError → Stop 5 の経路で、前から Runner の再試行の外。変わらない |

## 2. 変えるファイル

- `src/keiba_ai/fetcher.py`(D1・D2、`NET_FAIL_ENV`・`write_net_fail`・`LIVE_DNS_MAX_WAIT` もここへ移し、backfill_nar は同じ名前で再輸出)
- `scripts/backfill_nar.py`(Runner: dns は `_with_network_retry` の回数に数えず、fetcher が上限で諦めたら即 Stop 8 dns)、`nar_pre.py`・`nar_bias_live.py`・`banei_odds.py`・`banei_db_fetch.py`(`dns_max_wait` を LIVE に)、`backfill_hist.py`・`backfill_pedigree.py`・`fetch_graded_history.py`・`backfill_blinker.py`(停止ファイルを dns_stop に)
- `scripts/live_launcher.py`(D4)、`scripts/jra_live.py`(D5)、`scripts/track_bias_fetch.py`(dns の上限と 28)
- `src/keiba_ai/jra_odds.py`・`src/keiba_ai/odds_fetcher.py`・`scripts/oddscap/capture.py`(D6・D7)、`scripts/paddock/fetch.py`(D8)
- 文書: `docs/scraping_design.md` 5 章、`OPERATIONS_LIVE.md` 8 章、`reports/README.md`、`reports/oos_ledger.md` 6 章に運用の変更の記録 1 行(地方 v4 の Forward の入力に関わるため、phase147 と同じ扱い)

## 3. リスク

- 常駐の子が DNS の間 5 分待つので、順番の列(seq)が最大 5 分詰まる。今は約 2 分(nar)〜即(jra)。DNS の間は他の子も取れないので実害は小さい。launcher は 10 分で警告を出すだけで kill しない(今までどおり)。
- 一括の取得は DNS の間ずっと待つ(止めるのは停止ファイル)。ログに 60 秒ごとに 1 行。
- netkeiba 側の DNS 障害と手元の不調は区別しない(どちらも要求は届かない)。
- 取得先の負荷: 名前解決に失敗した要求は届いていないので増えない。回復の直後の 1 回も間隔の制御(RateLimiter)を通る。

## 4. 検証

- `tests/test_fetcher.py`(dns の取り直し・上限・停止・要求数に数えない)、`tests/test_phase147_net.py`(Runner と launcher の dns の扱いを新しい規則に)、`tests/test_phase132_live.py`、`tests/test_oddscap.py`(区分 dns)、`tests/test_paddock_fetch.py`(dns は数えない)、jra_live の dns の試験を足す。
- 実データ: 次の DNS の不調のとき `logs/live_launcher/<日>.log` に「dns → tick_skip / retry」が出て、その日の停止・全体の停止が出ないことを見る。launcher の側は起こし直し(22 時以降)から効く。

## 5. reviewer の指摘と対応(2026-11-06、1 往復)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 待ちの間に既存の停止ファイルが効かない恐れ | `dns_stop` はそのスクリプトの停止ファイル(backfill_*.stop、パドックは STOP・FETCH_STOP、常駐は launcher の停止)を見る。一時停止(pause・NAR_PAUSE)は今までどおり次のページの前に見る(今も送信中の 1 ページは止まらない)。試験を足す |
| 2 | lock・NAR_PAUSE を持ったまま無期限に待つ、スケジューラの強制終了で lock が残る | 一括の取得は launcher の子か手動で、launcher は kill しない。スケジューラが起こす HTTP の取得はパドックだけで、窓の終わりで止まる(guard)。常駐の子は 300 秒で諦めるので NAR_PAUSE は最大 5 分。lock は finally で外す(今のまま)。無期限の待ちはユーザーの指示「制限なく」のとおりにし、ログに 60 秒ごとに残す |
| 3 | 常駐の子が遅れて取ると T−10・6 分前の記録の時刻の意味が変わる | 常駐の上限を 300 秒に。nar_pre・banei の記録は実際に取った時刻(fetched_at・at)を持ち、v4 の窓・ばんえいの発走後の判定はその時刻で切る(実装のときに確かめる)。T3 は取り直しを足さない(D6)。台帳の行に書く |
| 4 | HTTPError の cause に DNS の例外が残る・Playwright の文で取り違える | 応答のある例外は先に「dns ではない」(D2)。Playwright は `ERR_NAME_NOT_RESOLVED` の文だけ。403・429 の cause に dns が付く試験を足す |
| 5 | パドックのログインの途中の DNS が「拒まれた恐れ」に数わらないか | 入り直しの確かめの例外は今も "failed"(FETCH_STOP は立てず今夜だけ止まる)。dns でも同じ(回数には数えない)。変えない |

## 6. 今の状態

- 2026-11-06 設計 → reviewer 5 件の反映 → 実装済み(commit e39b69b)。同日 v1.1 で接続断・タイムアウトにも広げた(ユーザー「もちろん、接続断も広げてください」、reviewer 5 件の反映、テスト全体 2,617 件)。新しい試験は `tests/test_phase225_dns.py`・test_fetcher・test_phase147_net・test_phase132_live・test_phase132_capture・test_oddscap・test_paddock_fetch・test_odds。
- 子の側はコミットから効く。**launcher の側(dns を回数に数えない)は起こし直し(22 時以降、OPERATIONS_LIVE 2 章)から効く**。パドックの夜のタスクは次の起動から。
- 次の DNS の不調のとき `logs/live_launcher/<日>.log` に「(dns) → tick_skip / retry」が出て、その日の停止・全体の停止が出ないことを見る。
