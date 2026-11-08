# phase235 設計: 地方の発走前の複勝オッズの取得(v1.2、2026-11-08、reviewer 4 件の反映・段 0 の後の取り方を 5.2 で決めた)

元: phase234 の決定 Q3「地方の複勝も期待値に出したい(取得を足す)」。今は地方の発走前のオッズは出馬表(nar.netkeiba.com/race/shutuba.html)の単勝だけで、複勝は取っていない。外部アクセスと DB の構造に触れるので reviewer 必須(CLAUDE.md)。

## 1. 決定

- **取得先**: nar.netkeiba.com のオッズのページ(単勝・複勝、`odds/index.html?race_id=…&type=b1`)。中央で使っている `odds_fetcher.fetch_odds_snapshot`(Playwright で描画し単勝と複勝を読む)の URL を地方用に替えて同じ関数で呼ぶ(`NETKEIBA_ODDS_URL` の地方版を足し、引数で選ぶ。中央の呼び出しは変えない)。地方の複勝は下限〜上限で出るので、`OddsQuote` の place(odds_low・odds_high)に入れる。
- **いつ・どこで**: 地方の発走 30 分前の予想し直し(`scripts/nar_pre.py`、発走 35〜15 分前、1 レース 1 ページ)の**同じ刻みで、出馬表の次に 1 ページ足す**。新しい常駐・タスクは作らない。間隔 3 秒・UA・robots・Bot 対策の検知・通信の不調の扱いは今の PoliteFetcher / fetch_odds_snapshot のまま。
- **上限**: nar_pre の 1 日の上限(DAILY_PAGES 80)とは別に、オッズは **1 日 80 ページ**(1 レース 1 回、取り直しなし)。出馬表の取得が失敗・上限のレースはオッズも取らない。オッズの失敗は予想し直しを止めない(記録だけ)。
- **置き場**: `keiba_nar.db` に新しい表 `nar_odds_pre`(race_id, fetched_at, source, status, reason, odds_as_of, quotes_json(馬番 → {win, place_low, place_high}), sha256。主キー race_id, fetched_at。追記だけ)。既存の表(nar_shutuba・nar_predictions 等)は変えない。
- **使う所**: phase234 の期待値ページの地方の「複勝(下限)」「戻り(複勝)」と、`site_signals` の人気(今は出馬表の単勝、これは変えない)。確率・判定・買い目・記録・自動投票・v4 の Forward には使わない。
- **止める**: 運用の停止(live_launcher の全体の停止・`logs/live_launcher.nar_net`)に従う。オッズだけを止める印 `logs/nar_pre/ODDS_STOP`。

## 2. ファイル

- `src/keiba_ai/odds_fetcher.py`: `NETKEIBA_NAR_ODDS_URL` を足し、`fetch_odds_snapshot(..., url_template=None)` で選べるように(既定は中央のまま)。
- `scripts/nar_pre.py`: 出馬表の後にオッズを 1 回取り `nar_odds_pre` に書く(失敗は journal に理由)。上限の数え方は別のファイル `logs/nar_pre/odds_budget_<日>.json`。
- `scripts/nar_predict.py` の `ensure_schema` は変えない(行の code_sha256 に入る)。表は `nar_pre.py` 側の `ensure_odds_schema` で作る。
- `scripts/site_signals.py` に `nar_pre_odds(conn, rid, post_time)`(発走 60 分前〜発走の最後の 1 行)。`site_nar.ev_material` の place_low に渡す。
- テスト `tests/test_nar_pre_odds.py`: 取得の差し替え、上限、失敗でも予想し直しは続く、表の形、期待値ページに地方の複勝が出る。

## 3. 検証

- 新しいテストと `tests/test_nar_pre*.py`・`tests/test_site_ev.py`。実データは次の開催日に nar_pre の journal と `nar_odds_pre` の件数(取れた数・失敗の理由)を見る。オッズの値は見ない。

## 4. 限界・負荷

- 1 日のアクセスが地方で最大 80 ページ増える(Playwright の描画 1 回 = ページ 1 枚と API の応答)。今の地方の 1 日の総量は 出馬表 80 + 朝の予想 + 偏り で、これに 80 を足す。間隔 3 秒を守る。
- 取る時刻は発走 35〜15 分前なので、締切の直前の複勝ではない(中央の T−10 より早い)。戻りは高めに出る(phase234 4 章と同じ注記)。
- 中央の T−10(JRA 公式)のような時刻合わせはしない(表示の目安のため)。

## 5. v1.1 の変更(reviewer の指摘の反映。1〜4 章と食い違えばこちら)

- **段 0 を置く**: 実装の前に、地方の 1 レースをオッズのページから 1 回だけ取り(ユーザーの承認つき、開催日の発走 35〜15 分前)、API の名前(中央は `api_get_jra_odds`。地方で違えば毎回 5 秒待って発表時刻が取れない)・複勝の下限と上限・発表時刻が読めるかを確かめる。URL と API 名と読み取りは組にして `fetch_odds_snapshot` の引数で渡す。読めなければ実装に進まず相談。
- **取る順**: オッズは出馬表の直後ではなく、**予想の保存のループが終わった後にまとめて**取る(出馬表 → 予想の保存 → オッズ)。描画の待ちが予想を遅らせて 5 分前の打ち切り(NO_SAVE_BEFORE)に当たらないように。オッズの `retry_waits` は空、`net_max_wait` は 60 秒。
- **止める**: `fetch_odds_snapshot` が Bot 対策・403・429 を表す reason を返したら、その刻みの残りの取得(オッズも出馬表も)をやめ、出馬表と同じ停止の印(LiveRunner の Stop と同じ経路、`logs/backfill_nar.stop`)を置く。オッズの前に `logs/backfill_nar.pause`・`.stop`・`ODDS_STOP` を見る。robots は、その日の最初のオッズの前に `odds_fetcher` の robots の確認(同じファイルの別の関数)を 1 回呼ぶ(今の fetch_odds_snapshot の中には無い)。
- **アクセスの増加の承認**: 地方の 1 日の取得は 出馬表 80 → 出馬表 80 + オッズ 80(描画つき)になる。**ユーザーの承認を決定に書く**(承認の欄: 未)。`docs/scraping_design.md` 1 章と `OPERATIONS_LIVE.md` の地方の取得量の記述も直す対象に足す。

### 5.1 段 0 の起動(2026-11-08 ユーザー「進む」)

- `scripts/phase235_stage0.py --date 2026-11-08`: 朝の予想のうち発走が 15 分より後で最も早い地方の 1 レースを、発走 30 分前にオッズのページから 1 回だけ描画する(朝の予想がまだ無ければ 10 分おきに待つ、上限 240 分)。robots・停止の印(backfill_nar.pause/.stop・ODDS_STOP)・Bot 対策の検知は本文のとおり。要約 `reports/phase235_logs/stage0_2026-11-08.json`(API の名前と status・読めた頭数・発表時刻の有無だけ、値は書かない)、生の HTML は `data/rt_probe/phase235/`(git の外)。
- 当日 1 回のタスク `keiba_phase235_stage0`(09:30、終われば消える)で起こす(深夜の承認で朝に会話から起こせないため。phase185 と同じ形)。
- 段 0 の後: 要約を読み、API 名・複勝の下限と上限・発表時刻が読めれば実装へ。読めなければ相談。
- **段 0 の結果(11/08 11:15、盛岡 1R、発走 11:45)**: HTTP 200・Bot 対策なし。単勝・複勝とも 12 頭すべて読め、複勝は 12 頭とも下限〜上限(下限 ≥ 1.0、単勝 ≥ 複勝の下限)。4 分前の出馬表の単勝と 10% 以内が 12 頭中 8 頭(朝 08:32 の出馬表とは 0 頭)で、発売中の値。**ただしオッズの API は呼ばれず(表はページに最初から入っている)、発表時刻はページに無い**(`id="official_time"` も時刻の文字も無い)。ページの JS は「My レース」「カート」の API を呼ぶ。→ 相談: ブラウザで描画せず、出馬表と同じ普通の取得(1 レース 1 回、LiveRunner の robots・停止・Bot 検知のまま)で取り、時刻は取得の時刻で持つ案。

### 5.2 決定(2026-11-08 昼、ユーザー「いいよ」。1 章・5 章と食い違えばこちら)

- 取り方: ブラウザで描画せず、`nar_pre.py` が予想し直しの保存の後に、出馬表と同じ `LiveRunner.get` で 1 レース 1 回(`odds_fetcher.py` は変えない)。1 日 80 ページ(`logs/nar_pre/odds_budget_<日>.json`)、1 レース 1 回は `logs/nar_pre/odds_<日>.jsonl` で数える。通信の待ちは取る間だけ 60 秒。
- 止め方: Bot 対策・HTTP エラー・停止ファイル・通信の不調の Stop は出馬表と同じく上へ(launcher が全体の停止・刻みの飛ばし)。robots の不許可は `ODDS_STOP` を置いてオッズの側だけ止める。停止の印(ODDS_STOP・backfill_nar の pause/stop)があれば待たずにその刻みのオッズをやめる。発走の 5 分前を過ぎたレースは取らない。
- 置き場: `nar_odds_pre` に本文(zlib)も置く(読み取りを直したとき読み直せるように。設計 1 章からの追加)。発表時刻はページに無いので `odds_as_of` は空、時刻は `fetched_at`。状態は ok / forecast / no_table / no_values / parse_error。
- アクセスの増加: 地方の 1 日は 出馬表 80 + オッズ 80 = 160 ページ(ユーザーの承認 11/08)。`docs/scraping_design.md` 5 章・`OPERATIONS_LIVE.md` の時刻表に書いた。
- サイト: `site_signals.nar_pre_odds`(発走 60 分前〜発走の ok の最後)を期待値ページの地方の複勝の下限と、過去の答え合わせに使う。

| 指摘(reviewer、2026-11-08) | 対応 |
|---|---|
| 1 地方のページで同じ関数が動く前提が未確認(API 名・複勝・発表時刻) | 段 0 を置き、URL・API 名・読み取りを組で引数に |
| 2 オッズの待ちで予想し直しが 5 分前の打ち切りに当たる | 保存のループの後にまとめて取る。取り直しなし・通信の待ち 60 秒 |
| 3 Bot 検知・停止の印でオッズの経路が止まらない | 検知で刻みの残りをやめ停止の印、pause/stop/ODDS_STOP を先に見る、robots を 1 日 1 回 |
| 4 1 日の上限が 80 → 160 の承認が無い | 決定に承認の欄、scraping_design・OPERATIONS_LIVE も直す |
