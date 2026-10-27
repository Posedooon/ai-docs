# 監査: 運用・取得・サイトのコード(2026-10-27)

対象: live_launcher / jra_live / nar_pre / nar_predict / nar_bias_live / track_bias_live / track_bias_fetch / oddscap(全 8 本)/ odds_capture / weekend_batch / passing_fill / backfill_*(nar・hist・pedigree・blinker)/ chain_* / training(trial_launcher・daily・ingest・verify・stop_diag・jvdata)/ site_*(stats・weekly・bets・signals・soon・fade・jockey_trial・glance・jump_return・nar の集計部)/ shadow_special / build_site(集計・判定の関数)/ src の fetcher・parser・odds_fetcher・jra_odds・odds・storage・tracking・user_bets・payouts・cache・nar・nar_shutuba_extra・pipeline・replay・nar_display / bets_settle / site_server / phase104_odds_digest / OPERATIONS_LIVE・使い方・scraping_design・data_spec。
あわせて keiba_odds.db・keiba_nar.db・keiba.db・keiba_extra.db を読み取りで集計し、logs/live_launcher の 10/17・18・24・25・26・27、logs/jra_live・logs/nar_pre の最新、odds_capture.log を読んだ。

凡例: **確信** = コードと記録で確認 / **疑い** = コードから読めるが実例は未確認。影響は「回収率の評価(Stage 3)」「発走前の記録」「運用」のどれかで書く。

---

## A. 重大(Stage 3 の記録が実際に欠けている・欠け続ける)

### A1. T3(発走 10 分前の JRA オッズ)が、直近 5 開催日のうち 2 日は 0 件、2 日は 13〜14 件欠けている
- どこ: `keiba_odds.db` の odds_capture_runs・odds_capture_events(集計)、`scripts/oddscap/morning.py:124-128`、`scripts/oddscap/capture.py:261-301`、`scripts/oddscap/state.py:16,139-141`
- 何が(確信):
  | 日 | 計画 | 取得 ok | 欠け | 理由 |
  |---|---|---|---|---|
  | 10/17 | 36 | 22 | 14 | 朝の予想 14 件が netkeiba の名前解決の失敗(DNS)で failed → not_attempted(no_prediction)。再試行なし |
  | 10/18 | 0 | 0 | 36 | 朝の予想が「worktree: unknown: scripts/phase78_k5_power.py」で開始せず |
  | 10/24 | 0 | 0 | 36 | 同「unknown: data/graded_races.json」 |
  | 10/25 | 36 | 23 | 13 | 11:40〜13:10 の DNS の不調で 3 レース連続 connection → `failure_streak:transient` で 13:30 に停止。再開なし |
  10/10〜10/25 の 7 開催日で、計画 212 に対して取得 ok は 126(59%)。
- なぜ問題か: Stage 3 の物差し(発走前オッズでの回収率)の分母が 4 割欠ける。欠け方が「ネットワークの不調の時間帯」「作業ツリーが汚れた日」に偏るので、無作為の欠けではない(直前にオッズが大きく動いた日・研究で忙しかった週末に偏りうる)。
- 直し方(案。phase48 の設計の変更になるので reviewer と承認が要る):
  1. 朝の予想が失敗したレースだけ、発走の 60 分前までに同じ `as_of`・同じ履歴の写し(snapshot の sha が同じ)で 1 回だけ作り直す(`run_morning` を「失敗した race_id だけ」で呼べるようにし、`Capture.run` のループの前に挟む)。
  2. `failure_streak:transient` は「停止」でなく「30 分の休止 → 自動で 1 回再開」にする(`state.resume_after_failure` は 1 日 1 回なので、自動の再開を 1 回に限れば設計の枠の中)。
  3. 作業ツリーの汚れで朝の予想を止めない: 朝の予想は `git worktree`(HEAD の写し)で動かす(phase102 の題名はこれだが、実装されたのは「欠けの記録」だけ。`live_launcher.ensure_odds_capture` は本体の ROOT で起動している)。10/24 以降の `classify_changes` は未追跡ファイルを dirty_other に回すよう直っているが、`src/`・`config/`・`tests/fixtures/regression/` の未コミットの変更があれば今も 1 日まるごと止まる(`morning.py:126-128`)。
  4. 当面の手当て: `check_worktree`(18 時〜7 時)の警告は出ているので、朝 6:59 までに「dirty」があれば launcher が `git stash` ではなく**ユーザーに通知**する手段(サイトの警告だけでは朝に見ない)。

### A2. T3 が途中で止まっても launcher の警告に出ない(終了コード 0)
- どこ: `scripts/live_launcher.py:574-582`(`rc != 0` のときだけ warn)、`scripts/odds_capture.py:125-133`(`cap.run()` の `summary["stopped"]` を終了コードに反映しない)
- 何が(確信): 10/25 は `stopped: failure_streak:transient` で 13 件欠けたが、launcher は「T3 が終わった(終了コード 0)」と記録し、サイトの警告は空のまま(`live_launcher_status.json` の warnings は []、`logs/live_launcher/2026-10-25.log` に警告なし)。10/18・10/24 の「朝の予想を出さなかった」も `odds_capture_morning_done` が理由付きで進めるだけで、警告は `st.warn(...)` に出るものの翌日には消える。
- なぜ問題か: 欠けに気づくのが翌週以降になり、`resume-after-failure` の 1 回の再開も使えない。
- 直し方: `odds_capture.py` で `summary["stopped"]` か `captured < planned - not_attempted(no_prediction 以外)` なら終了コード 4 を返す。launcher 側は `record("T3 odds_capture", rc, ...)` を DAY_STOP 扱いで warn。あわせて `missing_records` の仕組み(12〜21 時の点検)に「T3 の runs の件数 < 朝の予想の ok の件数」を足す。

### A3. 地方の取得の「通信の不調」(Stop 8)で全体が止まり、中央の発走前の予想も止まる
- どこ: `scripts/live_launcher.py:71-76`(nar_pre/nar_bias の `rc >= 20` → ALL_STOP)、`scripts/backfill_nar.py:153-166`(Stop 8 = 名前解決・接続断が 1 時間続いた)、`scripts/nar_bias_live.py:271-272`(`EXIT_STOP_BASE + stop.code`)
- 何が(確信): 10/25 14:16「全体を止める(nar_bias の終了コード 28。Bot 対策・取得の停止)」→ 15:16 にユーザーが再起動するまで 1 時間、jra_pre・nar_pre・nar_bias がすべて止まった。その間に 30 分前の窓を過ぎた中央 7 レース(36 − 27 − 2)は pre30 の版が無く、nar_pre も 7 レース「窓を過ぎた」。28 = 20 + 8 で、8 は Bot 対策ではなく通信の不調。
- なぜ問題か: Bot 対策(2・5)のために作った全体停止が、ネットワークの揺れでも発火する。T3 は別プロセスなので動き続けるが、jra_pre の記録(サイトの「表示した予想」の回収率の分母)が欠ける。
- 直し方: `action()` で `rc - 20` を見て、2(403・Bot)・5(HTTP エラーの連続)だけ ALL_STOP、0(停止ファイル)・8(通信)・3・4・6 は DAY_STOP か RETRY にする。`backfill_nar._with_network_retry` は 5 分 × 12 回待つ設計なので、nar_bias_live の 15 分刻みの子が 1 時間ぶら下がってから 28 で落ちている(10/25 13:25「nar_bias が 10 分を超えて動いている」)。live の子は NET_RETRIES を 1〜2 回に抑える引数を持たせるべき。

### A4. 中央の 30 分前の版の「窓を過ぎた」が記録されず、欠けが黙って起きる
- どこ: `scripts/jra_live.py:132-142`(due_for_pre は窓の中だけを返す)、`:99-113`(発走時刻が読めなければ `""` を保存して以後その日は対象外)
- 何が(確信): 10/25 の 7 レースは journal に行が無い(nar_pre は `:111-113` で「30分前の窓を過ぎた」を書くが、jra_live に相当する処理が無い)。発走時刻が読めなかったレースも無言で外れる。
- なぜ問題か: 「表示した予想(発走前)」の回収率の分母から、理由の分からない欠けが出る。phase80 の遡及評価・phase105 の印の記録(data/signals は pre/auto の行があるときだけ)にも波及する。
- 直し方: nar_pre と同じく、`run("pre")` の冒頭で「窓を過ぎて版の無いレース」を `skipped` で journal に書く。発走時刻が読めない場合は `failed`(翌 5 分で取り直す)にし、その日 1 回で諦めない。

---

## B. 中(回収率・記録の正しさに関わる、または設計との食い違い)

### B1. Stage 3 の事後判定(evaluate)が一度も走っていない
- どこ: `scripts/oddscap/evaluate.py:99-104`(odds_capture_eval を作る)、`keiba_odds.db` にこの表が無い(確信)
- 何が: 区分 1〜4・b1 の判断・mixed_info・D の分布は R1 の試験(10/10〜12)の後は出ていない。`report` も走らせられない。
- なぜ問題か: 「発走前オッズで回収率を計る」のに、どの T3 の行が使える(区分なし・linked)かの確定がされていない。`morning_prediction_id` との紐付けも `pending_runners` のまま。
- 直し方: 夜の一括処理(weekend_batch)の後に `odds_capture.py evaluate --date <日>` を launcher の子として足す(読み取りだけ・α を使わない。R2 の運用の範囲)。

### B2. 「週ごとの回収率(phase127)」は T3 の発走前オッズを使っていない
- どこ: `scripts/site_weekly.py`、`scripts/site_stats.py`、`scripts/build_site.py:1143-1163, 2678-2690`
- 何が(確信): 集計は predictions の 3 着内率の順位から固定の買い目を組み、**確定の払戻**で回収率を出す。T3(keiba_odds.db)は読まない。`reports/direction_hearing_2026-10-27.md` の柱 1 は「T3 で記録している発走前のオッズを使い…回収率」。
- なぜ問題か: 払戻は確定値なので回収率の計算自体は正しい。ただし (a) 発走前にオッズが無かった(買えなかった)レースも分母に入る、(b) 「割安だから買う」の判断(モデル ÷ 市場)を回収率に反映できない、(c) 文書の約束と中身が違う。
- 直し方: 文書を直す(「払戻ベースの固定ルール。T3 は買う・買わないの材料」)か、B1 の後に「T3 で単勝オッズが取れたレースだけ」の列を足す。

### B3. 自分の馬券の精算に返還・特払いが無い
- どこ: `src/keiba_ai/user_bets.py:172-186`、`scripts/bets_settle.py`
- 何が(確信): 取消・除外の馬を含む買い目を「不的中・購入額まるごと損」に数える。中央の site_stats(`:87-92`)・地方の judge_bet(`nar_display.py:198-206`)は返還を外しているので、同じサイトで数え方が食い違う。券種の払戻の行が無い(発売なし・特払い)も不的中になる。
- なぜ問題か: 「自分 + AI」の回収率が実際より低く出る。
- 直し方: `settle(rec, payouts, scratched)` に取消の集合を渡し(keiba.db は「着順なし・単勝なし」、地方は同じ基準)、該当の点は cost から除く。払戻の行が無い券種は `settled=False` + 理由。

### B4. 自分の馬券は発走後でも記録でき、発走前の判断と区別されない
- どこ: `src/keiba_ai/user_bets.py:116-124`(post_time はクライアントが送る値。minutes が負でも受け付ける)、`scripts/site_server.py:107-135`
- 何が(疑い。コードから確実): フォームは「発走後はフォームを出さない」(`site_bets.bet_card` の open_form)だけで、API は時刻を確かめない。`post_time` も `date`・`track` もクライアントの値。
- なぜ問題か: 評価は「発走前オッズに対する自分の判断の記録」なので、後出しの行が混ざると壊れる(自分しか使わないが、ブラウザの古いページから送れる)。
- 直し方: サーバーで `rid` から発走時刻を引き(jra_live の posts / nar_predictions の post_time)、`now >= post` なら 400、または `late: true` を付けて集計から外す。

### B5. netkeiba の中間オッズは最大 1 時間古く、「割安 ×1.3」の判定に使われている
- どこ: `src/keiba_ai/odds.py:14-15, 244-252`(「オッズ最終更新 HH:MM」が値の時点、無料表示は 1 時間に 1 回)、`scripts/site_soon.py:13-14, 32-43`、`scripts/jra_live.py:165-166`(netkeiba だけ)
- 何が(確信): 30 分前の版の `odds_json` の時点は `odds_as_of`(例 10/25 の朝の版は 06:35〜07:28 の値)。soon.html の「割安」はこの値で計算し、注記は「予想の時点の発売中オッズ」とだけ書く。
- なぜ問題か: 直前の画面で「割安」と出る馬の市場確率が 1 時間前の物だと、締切前に売れて消える割安を拾いやすい(偽陽性)。方向性の柱 3(直前の材料)の芯に当たる。
- 直し方: (a) 注記に `odds_as_of` の時刻を出す(値は `pop_at` にある)。(b) 中央は T3 の JRA 公式(発走 10 分前・遅れ 1〜2 分)を soon の材料に使えるか検討(表示だけなら Stage 3 の α を使わない。ただし T3 の後にサイトを作り直す回路が要る)。

### B6. 二段階キャッシュ(provisional → 24h 後に confirmed)が運用されていない
- どこ: `src/keiba_ai/cache.py`、`scripts/track_bias_fetch.py:125-129`・`track_bias_live.py:245-248`(取った直後に `confirm(url, html)` を同じ本文で呼ぶ)、`scripts/weekend_batch.py:81-98`
- 何が(確信): keiba.db の page_cache は confirmed 39 / provisional 10,613。`needs_reconfirmation` を呼ぶ処理が無い。当日の偏りの取り込みは「確定の払戻がある」ページを即 confirmed にする。
- なぜ問題か: 降着・失格は「確定」の表示の前に審議で決まるので実害は小さいが、設計(scraping_design 3.2)の約束と違い、後日の訂正(着順の書き換え・払戻の訂正)は拾わない。
- 直し方: 設計書に「確定の払戻があれば即 confirmed とみなす」と書き換えるか、weekend_batch で前の開催日の結果を 1 回だけ取り直して差分を記録する。

### B7. 朝の版の失敗が「失敗の連続 5 回」で中央の 1 日を止める
- どこ: `scripts/jra_live.py:41, 116-123, 308-309, 343-346`、`live_launcher.py:640-643`(rc 15 で jra_pre と jra_morning の両方を DAY_STOP)
- 何が(疑い): DNS の不調が 5 レース続くと(10/17 は 14 件続いた)、その日の中央の発走前の予想が全部止まる。10/17 は朝の版が T3 の後なので当たらなかったが、同じ不調が jra_morning の途中で起きれば止まる。
- 直し方: 失敗の理由が ConnectionError/Timeout なら streak に数えず、20 分後に再試行(backfill_nar と同じ扱い)。

---

## C. 軽微(運用の脆さ・品質)

### C1. 全体停止(blocked)の間、T3 の終了・T3 の警告も止まる
- `live_launcher.py:731-737`: BLOCKED のとき `ensure_odds_capture` を呼ばないので、T3 が終わっても `record` されず、状態の表示が「動いている」のまま。再起動後に `odds_capture_checked` が立っていれば二度と見ない。軽微だが A2 と合わせて直す。

### C2. 再起動の前の lock 掃除が、ユーザーが置いた `backfill_nar.pause` も消す
- `live_launcher.py:46-47, 335-348`: CHILD_LOCKS に NAR_PAUSE が入っている。意図して置いた一時停止が OS の再起動で消える。pause は対象から外す。

### C3. ログの肥大・回転なし
- `logs/live_launcher/build_site.log` 14.3MB(作り直しのたびに cli の WARNING 全行が追記される。10/25 の朝だけで 72 行)。logs 全体は 20MB、DB は keiba_nar.db 3.8GB・keiba.db 1.5GB・keiba_hist.db 1.3GB・keiba_training.db 1.0GB、backups 1.6GB、viz/predict_*.html 195 件 13MB。`Proc.__init__` は `open("a")` なので上限なし。日付ごとのファイルにするか、build_site の標準エラーを捨てる。

### C4. 閲覧のサーバーは 127.0.0.1 だが、Tailscale Funnel で全世界に公開している
- `OPERATIONS_LIVE.md` 4 章、`site_server.py:146-148`。CLAUDE.md の「予想・データを公開・配布しない」と緊張がある。`/api/bets` は合言葉(24 バイト)+失敗 1 回/秒の全体制限で守られているが、予想のページは誰でも見られる。tailnet の中だけでよければ `tailscale serve` に戻す(文書に書いてある)。合言葉はサーバー起動時に 1 回読むので、変えるには再起動が要る(`:147`)。

### C5. User-Agent に連絡先が無い
- `src/keiba_ai/cli.py:36` `keiba-ai-research/0.1 (personal, non-commercial)`。scraping_design 3.1 は連絡先を含めると決めている。方針の問題で、連絡先を入れるかどうかはユーザーの決め。

### C6. 同じ計算の重複(食い違いの芽)
- 「確定の判定」が 4 か所(`weekend_batch.is_confirmed`、`track_bias_live._confirmed`、`oddscap/snapshot.is_confirmed`、`track_bias_fetch.confirm_reason`。後者だけ頭数と単勝・人気の欠けを見る)。
- 「取消 = 着順なし・単勝なし」が 5 か所(`weekend_batch.scratched_numbers`、`build_site.results`、`oddscap/evaluate.results`、`site_nar.race_result`、`tracking.evaluate_predictions`)。
- 「人気(同じオッズは同順位)」が 3 か所(`build_site.popularity`、`site_signals.popularity`、`site_jockey_trial._popularity`)。
- 「前走の 4 角の位置 ≤ 0.25」の閾値が `pace.FRONT_THRESHOLD`・`site_soon.FRONT_POS`・`site_fade`(p116)で別々に持たれる。
- 直し方: 判定の関数を 1 か所(例 `keiba_ai/results_rules.py`)に集め、凍結の対象外のファイルから import する。

### C7. 設定の直書き
- 時刻表(`live_launcher.due_jobs` の窓・刻み)、上限ページ数(jra_live 250・nar_pre 80・nar_bias 200・track_bias 200・weekend_batch 1500)、窓(jra 30〜10 分・nar 35〜15 分・T3 10:30〜6:00)がそれぞれのファイルの定数。OPERATIONS_LIVE の表と二重管理。config/live_schedule.json に寄せると文書との食い違いが減る。

### C8. テストの無い判定ロジック
- `oddscap/capture.judge`・`pick_morning`・`state.stop_reason` は test_oddscap にある。無いのは: `live_launcher.action()` の終了コード表(test_phase59_live はあるが 28 → ALL_STOP の分岐を押さえているか未確認)、`site_nar.stats_record` の速報(partial)の扱い、`user_bets.settle` の同着・返還、`jra_live.due_for_pre` の境界。

### C9. 影の記録(data/signals・shadow_special)は書けないと黙る
- `build_site.central_signals:1508-1512` の `except: pass`。`check_records` が 0 件なら警告するので全体の欠けは分かるが、一部のレースだけ書けない(例外)場合は分からない。build_site.log に例外が出ないので、少なくとも log.warning にする。

### C10. `track_bias_live` の記録は発走後に計算した行も残る(読む側で除いている)
- `keiba_extra.db` の track_bias_live: 10/18 は 81 行中 28 行が `computed_at >= post_time`(`track_bias_fetch.fetch_day` が「未確定の次のレース」を post の後も next にするため)。`build_site.load_bias_live:1814` と `shadow_special._before` が除くので表示・記録には混ざらない(確信)。記録の時点で書かないほうが安全。

---

## D. 確認したが問題なしと判断した点(次回の監査で読み飛ばせるように)

- **T3 の時点**: 窓 [T−10:30, T−6:00] を `judge()` がサーバーの Date ヘッダで判定し、表示のずれ D は 63〜127 秒(10/10〜25、確信)。JRA のページの発走時刻を優先し、発走後は `jra_after_post_time` で区分 4。発走の変更は朝の post_time と fetch 時の post_time の両方を保存。
- **地方の発走前の記録**: nar_predictions に post_hoc = 1 の行は 10/20〜26 に 0。nar_pre は発走 5 分前を過ぎたら保存しない。nar_bias_live は `computed_at >= post_time` の行が 0。data/signals は `now >= post` で書かない。
- **未来の情報**: 一括の予想は as_of = 開催日、オッズなし、取消だけ結果から(文書どおり「発走前には見られなかった」と表示)。shown の判定は post_hoc を除く。危険な人気馬・騎手の傾向・消し候補の前走は `date` より前の走だけ(X1Index・PrevStyleIndex・JumpIndex・site_fade.nar_history は `d < date` / `r.date < ?`)。騎手が meta に無いときは結果の騎手を使い「結果の騎手」と印を出す。
- **追記のみ**: predictions は INSERT のみ。odds_capture_events・requests はトリガーで更新・削除を拒む。nar_predictions は UNIQUE で DO NOTHING。bets.jsonl は追記 + void 行。payouts は `replace_payouts_for_race` で DELETE → INSERT だが結果の取り直しの意図どおり。
- **重複**: T3 は 1 レース 1 回(runs の PK、送信の記録があれば restarted_partial)。jra_live は journal の done で版ごとに 1 回。weekend_batch は model_kind ごとに batch があれば作らない。
- **外部アクセス**: netkeiba は RateLimiter をサブドメイン横断で共有、3 秒、Playwright も同じ limiter、429/503 は Retry-After、403 は即停止。JRA は GatedSession が唯一の経路(送り先・停止・robots・間隔・上限・記録)。血統 2 秒はユーザー許可どおり。ConnectionError は再試行せず即失敗(連打しない)。
- **多重起動**: launcher は msvcrt のファイルロック、各子は `open("x")` の lock。10/18・10/26 の再起動で子が二重に走った形跡はない(weekend_batch は lock で弾かれるか 2 回目が冪等)。
- **日付またぎ**: `tick()` が日付の変化で DayState を作り直し、動いている子は開始した日の state に書く。
- **site_stats の集計**: 返還・◎取消・払戻の行なし・照合できない を分母から外し件数を出す。同着は payouts の別行として扱える(PK が組み合わせ)。地方の速報は全頭そろったページだけ使い、着順なしは照合できないとして外す。

## E. 推測と確認済みの区別
- 確信: A1〜A4、B1〜B3、B5、B6、C1〜C4、C10、D。
- 疑い(コードから読めるが実例なし): B4、B7、C8・C9 の一部。
