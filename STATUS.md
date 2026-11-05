# STATUS(作業の入口。これだけ読めば始められる)

- 更新 2026-11-06。**3KB 前後に保つ**。結果の要約・経緯は書かない(phase の結論 `reports/README.md`、仮説 `reports/hypothesis_status.md`、旧版の全文 `reports/status_archive.md`、期日 ai-docs の issue)。
- 本体 `code` ブランチ。ai-docs は文書の鏡(本体を直してから同期)。

## 0. 方針

- 目指す形: 発走の直前に、市場の確率を土台にして割安な馬と危ない人気馬を示す道具。物差しは発走前のオッズの回収率(`reports/direction_hearing_2026-10-27.md`)。
- 研究方針 v5「記録第一」(research_policy 15 章): 新しい物は自由に試し、終わりに oos_ledger 6 章へ 1 行。検定は本命の入れ替えと主の買い目の変更だけ(R4)。既存の登録は途中で見ない。表示だけの物は校正が合えば出す。

## 1. 会話の始めに確かめる

- 調教の取得の試行: `data/raw/jravan/daily/status.json`(〜11/21。止まっていたら伝える)。ログの最後の行のハッシュを週 1 回 `reports/phase50_logs/log_head.txt` へ(次は 11/7 ごろ)。
- K1(H106): 終わった月が `reports/phase150_logs/records_manifest.json` に無ければ `uv run python scripts/k1_forward.py counts`(月末の 3 日後から)→ oos_ledger 5 章に 1 行 → コミット。
- H113: 同じく `reports/phase160_logs/records_manifest.json` を見て `uv run python scripts/h113_forward.py counts`(火 22:00〜24:00 と 0B41 のタスクの実行中は避ける)→ 台帳 → コミット。
- phase201 段 3a の期間中(タスク `keiba_paddock_nightly` 毎晩 21:30〜07:30): `logs/paddock/nightly.log` の最後の晩(止まった理由・確約の残り)と `data/paddock/runs.jsonl`(`login` の仕方と時刻)、live の記録の欠けを見る。11/04 の初回はログインが切れて 0 本 → 自動ログイン(設計 `reports/phase201_autologin_design.md`、タスクの引数 `--auto-login`。ユーザーが `credential.py set` で登録するまで動かない。`credential.py status` で登録と失敗の印だけ見られる。Claude は自動ログインする起動をしない)。**11/05 朝から直近 24 時間で 1,000 本**(ユーザー「1日1000件」、設計 `reports/phase201_nocap_design.md` 7 章。1 本ごとに数え直し、足りなければ前の晩の分が外れるまで最長 60 分待つので交互にならない): 途中の 401・403 でログインが切れたと確かめたときだけ入り直す(1 晩 3 回まで)。毎朝 runs.jsonl の本数(その晩の ok が 1,000 以下・止まりの文が「上限 24 時間で 1000 本」か時間帯)・`relogins`・`errors` と **`data/paddock/FETCH_STOP`**(拒まれた恐れで自動で立つ。あれば取得は止まったまま。理由をユーザーに伝え、消すのはユーザーの判断の後)を見る。4,360 本がそろったら `uv run python scripts/paddock/repro.py run`(1 回)→ 台帳に結果の行 → タスクを消す・D の動画を消すかを聞く(消す前に `reports/phase201_variable_ideas.md` 4 章 2 の試しを相談)。
- phase183(地方の ◎ の複勝 対 買い目A、R4): `uv run python scripts/nar_place_trial.py counts`(件数・抜けの率だけ)。記録の抜けの率が低い・changed_modules があれば伝える。2,000 に届いたら台帳に「phase183 look の開始」の行 → コミット → `look`(1 回)。

## 2. いま動いている物

- 自動運用 `scripts/live_launcher.py`(Windows のタスクから起こす。OPERATIONS_LIVE.md)。閲覧は Funnel → 8765。0B41・0B42 の週次は火 22:00 のタスク。中央の RACE の週次は月 21:00 のタスク `keiba_jv_race_weekly`(phase200、11/03 登録、keiba_jv.db に積み足し)。
- **phase163 は 11/2 01:39 に run 済み**(H115 残さない・100% は排除、H116 残す規則を満たした −9.37pt)。H116 の形(1〜3 番人気で R2〜R4 のうち 2 つ以上)の馬だけ、消し候補の札に「2014〜19年で来にくい」を足した(11/02、次の build_site から。出たかを確かめる)。records.jsonl は手元だけ(消さない)。
- 前向きの記録(途中で見ない): H106・H113・H096(v4)・v3・H003・H009b・H028・H029・H066〜H076・phase105・107・track_bias・phase183。`data/signals/`・`data/shadow_special/`・`data/place_trial/` は消さない。
- 予想の本命は A1(影で v2)。

## 3. 次に動く日(各 1 回)

- **11/11(水)の朝**: phase198 の馬連(11/05 11:18)と単複(11/05 18:58、ユーザー「すべて進めて」で前倒し)は新しい形へ入れ替え済み(照合すべて一致)。**元の v1 2 つ(42.3 GiB)は 11/05 19:10 にユーザー「今すぐ消す」で消した**(戻すなら生の gz から入れ直す)。火の週次の後に `fetch_o2.py counts` と `fetch.py counts` でレース数・行数が増え、期間の終わりが 11/08 になったか。生の gz の写しは `D:\keiba_raw\`(sha は `reports/phase198_logs/raw_gz_sha_20261105.json`)。
- **11/10(火)の朝**: 11/09(月)21:00 の RACE の週次が ok か(`logs/jvrace/update_*.json`・`race_weekly_task.log`)。phase203 の部品(`scripts/jvlink_lock.py`)で lock を取る最初の回。続けて DIFN も動いたか(`logs/jvrace/difn_*.json` が ok)。
- **11/06 朝(夜の作業の報告、Claude 04:40〜05:10)**: パドック 11/05 の夜は 213 本(00:52 自動ログイン → 01:17〜01:22 に通信の失敗が 6 回続いて止まった。403・429 なし・FETCH_STOP なし。関節の位置は 499 本まで)。`keiba_paddock_nightly` に 11/06 01:00 の 1 回きりの起動が残っている(消すかはユーザー)。テスト 2 件を phase219 に合わせて直した(34835cf)。phase216 の作り直しは 11/05 113 回(起こし直し後 18:20〜23:20 は 21 回・見送り 15)。
- **11/6**: ばんえいの発売前の出馬表を 1 ページ(phase208 3 章 a、11/7 の 1R。発売の状態の印があるか)。**11/8 以降**: `uv run python scripts/banei_odds.py counts --date 2026-11-07`(時点ごとの数・遅れ・ページ数)と、keiba_nar.db の nar_shutuba にばんえいの行が 0 のままか。
- **11/7(土)の昼**: `data/shadow_special/2026-11.jsonl` ができ、その日の行があるか(phase188。無ければ `pin_guard.py check` と build_site のログ)。
- **11/7(土) phase185 の試し**(JV-Link 0B31 と JRA 公式のページ、設計 `reports/phase185_rt_odds_probe_design.md` v1.2・判定は 6.1): 朝に `scripts/phase185_rt_probe.py plan --date 2026-11-07` → ユーザーの承認 → `stage0`(08:15〜10:45、両方の側)→ `run`(12:15〜13:45 の 2 レース、背景で)→ `report` → 台帳 6 章に 1 行。lock・backfill が残っていれば 0B31 だけ呼ばない。「あり」なら全レースを記録し、10〜20 件見て傾向があれば取り入れる(検定なし、設計 7 章)。
- 11/21〜 調教 `trial_report.py`(確認の後)→ phase76。11/28〜 A1 の判定 `confirm_report.py --judge` → phase80 の中央の値・phase89。
- 12/28〜 v4 look 1(先に台帳)→ 同じ日に続けて `scripts/phase193_v4_look_side.py side --k 1`(副の比べ。S1 か S2 が 0 以下なら報告の最初に書く)。12/29〜 `track_bias_check --forward`。2027-01 中旬の見込み phase183 look(2,000 に届いた後)。
- K1(H106)の look(終わりの日の後、先に台帳)の前に `scripts/phase205_k1_look_side.py check`、look の直後に同じ日に `side --alpha <look の開始の行の α か none>`(phase205 の副。`note_after_main` があれば主の結論の直後に書く)。
- **ばんえいの通過順位の確かめ phase210**(途中で見ない): `uv run python scripts/phase210_banei_style.py counts`(件数だけ、11/04 で 180R)が look 1 の 930R に届いた開催日の翌日以降(2027-03 下旬ごろ)に、台帳 6 章へ「phase210 確かめ look 1 の開始」(モデル 1a02aacafbd6)→ コミット → `confirm --look 1`。境を越えなければ 1,800R(2027-09 ごろ)で look 2(設計 4.8)。ai-docs の issue #50(look 1)・#51(look 2)。
- 2027-01-15〜 H028・H029。2027-03 α(issue #47)・3/31〜 段 B・phase95。2027-04 v3 Forward・危険度 1 本の相談・札の半年の棚卸し(research_policy 15.3 A4。全部の札の成績を記述で並べ、残す・外すをユーザーが決める。phase214「セリで高かった新馬」を足す候補に並べる)。2027-05-07〜 H003・H009b は `forward_guard.py` 経由。

## 4. 触ってはいけない物

- `reports/model_freeze.json` の main・display 区分のコードと config(ハッシュが変わると predict が止まる)、`src/keiba_ai/cli.py`。
- 取り置き 中央 2026-01〜09・地方 2026-07〜09(過去走として読むだけ。research_policy 14.7)。事前登録・台帳・oos_ledger の既存の行(追記のみ)。
- `data/cache/*.pkl` は 11/05 に .gz にした(phase213、sha は記録と一致)。train_v3 は pkl が無いと黙って作り直すので、走らせる前に展開する。
- 固定の対象の一覧は `uv run python scripts/pin_guard.py check`。フックを `KEIBA_PIN_OK=パス` で通すのは、ユーザーの明示の承認のときだけ。
- 登録の固定の対象: `reports/` の `v3_forward_registration.json`・`nar_v4_registration.json`・`h106_registration.json`・`h113_registration.json`・`phase163_logs/registration.json`・`phase183_logs/registration.json`(と `scripts/site_place_trial.py`・`nar_place_trial.py`)、phase95・96・78 段 B・H003・H009b のハッシュ。

## 5. 進行中・相談待ち(済んだ phase の要約は reports/README と status_archive の 11-03 の版)

- **夜間の総点検 11/03**(`reports/audit_2026-11-03.md`): 3 章の表は 11/04 に片付けた(2 は今のまま、5 は phase205 で登録済み)。**14 地方の木は phase206 で実装済み**(11/04 了承。地方の札「人気のわりに来そう」を馬の行とサマリに、合成 S と替えた。11/05 に出たのを確認(サマリの行は全レース、札は 11/04 に 21R・29 頭)。記録 `data/nar_value/`、件数は `uv run python scripts/phase206_nar_tree_display.py counts`、11/05 以後の札の馬 600 頭かつ v4 look 1 の後に勝ちの量だけ 1 回、設計 7 章)。K1 の look の前に相談: 登録の後に `user_bets.py` が変わった(verify の副)ので、仮想の買い目の副は登録の時点の版を git から取り出して計算する案。4 の一括処理の取り戻しは launcher を 11/04 06:46 に起こし直したので有効、10 の調教の lock は trial_launcher を起こし直した後から効く。7 は 30 日より前のログがまだ無い(最古 10/11)。地方の通信の不調の印 `logs/live_launcher.nar_net` が出たら地方のページを確かめて消す。
- **JRA-VAN を中心にした組み替え(phase200 設計 v1.1、ユーザー 11/03「やっていい。今後も見据えて設計も組み替えておこう」)**: 中央の正は `keiba_jv.db`(phase197 段 1 で netkeiba 版と全件一致)。新しい物は `sources.central_db(purpose)` を通す。固定・記録中の物は keiba.db のまま、netkeiba の中央の取得は A8 の条件まで続ける。段 A(週次の更新 `scripts/phase200_race_update.py`・時間割 `config/jvlink_schedule.json`・タスク 2 つ、11/03 ユーザーの許可)は実装済み。初回の本取得は 11/04 01:30 に ok(天気は JV を正・prev.db は消した、11/04 ユーザー)。段 B の前半(phase202 馬のマスタ・ラップ)は 11/03 済み。サイトの「自動の更新」に週次の更新の 1 行(11/03 許可)。**11/05 に段 B の後半 phase217**(騎手 1,566・調教師 1,477 人を TARGET の手元 TFJ_KISI/CHOK から。2020〜の出走のコードは全員ある。略称・免許日などの今の値は `*_now` の表)**と窓口 phase203 v1**(部品 `scripts/jvlink_lock.py`、phase200 の週次だけ移した、launcher が 5 分ごとに新しい形の残りを片付ける。22:06 に起こし直し済み)。**DIFN(馬・騎手・調教師のマスタの変更分)の週次は 11/05 22:25 に有効**(試し・本取得 1 回の後、ユーザー「まあいいよ」。中央の表は変わらないのを確認。設計 phase217 7 章)。止めるのは `config/jvlink_schedule.json` の enabled を false。JV-Link の option 4 はこの PC で -301 なので全件はとれない。過去を 2007 年まで延ばすのは phase204 で「今はしない」案。地方は phase199(問い合わせの下書き `reports/phase199_inquiry_draft.md`、送るのはユーザー)。
- **phase198 容量の作り直し(11/03 承認、reviewer 済み)**: 11/05 に段 1(台帳の開始の行 9d3fcbb)・段 2(書き手 2 本を open_writer に、fetch.py にも空き 10 GB の止め d2dac19)・馬連の段 3(11:18 に入れ替え、照合 12 項目一致、台帳に結果の行)・単複の段 3(18:58 に入れ替え、照合 10 項目一致、台帳に結果の行。verify・swap は空きの条件を見ないように直した)まで済み。元(*.v1.db)は 11/05 にユーザーの指示で消した(3 章 11/11)。
- **phase201 パドック映像**(設計 v1.1・reviewer 済み): パドックアイ(全レース・過去分 2020-09〜、DRM なしの mp4)を個人利用として取得(ユーザーの判断 11/03)。**段 1・段 2 済み(11/03〜04)**: 11/01 の 315 本で歩き方の数値(テンポ・歩幅の比・首)を 313 本で出し、基準 3 つ合格。引く人の数は参考の値(`reports/phase201_history.md`)。**段 3a**(2025-10〜11 の 2,180 頭の最初の 2 走 4,360 本で再現性、設計 `phase201_stage3a_design.md` v1.1・reviewer 済み、外部アクセスはユーザーの許可 11/04): 実装済み・台帳に開始の行。夜のタスク `keiba_paddock_nightly`(毎晩 21:30〜07:30、10 時間半で強制終了)を 11/04 にユーザーの承認で作った(初回 11/04 21:30)。上限は最初の 1 晩 400 本(11/04 に 2 晩から変更)、その翌朝にユーザーが JRA-VAN の会員の状態とメールを確かめてから 1,000 本(`config/paddock.json`)。11/04 の初回は 0 本(「保持」の印は ID の省略で、裏で入り直せない)→ 自動ログインを 11/04 に実装(1 章)。期間中は毎朝 live の記録の欠けを確かめる。全部そろったら `repro.py run` を 1 回 → 台帳に結果の行。ログインは 11/03 に「保持」つきで済み、窓なしで入れるのを確認(JVLAK 2027-01-02 ごろまで。切れたら窓でユーザーに頼む)。**見た目の調べ**(11/04、ユーザー「上積みなくても調べて」、設計 `phase201_looks_design.md`、`scripts/paddock/looks.py`): v1.2(Mask R-CNN の重みはユーザーの許可で取得・固定)で 11/01 の 315 本: 毛艶は測れる(ICC 0.85〜0.90、光と毛色に強く左右される)、腹の形は ICC 0.45 前後で馬を比べるには足りない、泡は汗をかいた馬がいなくて確かめられない(設計 7 章)。3a の動画がそろったら、消す前に同じ方法で 2 走の再現性(台帳に開始の行、着順・オッズは読まない)。汗は 3a の 10 月初めの暖かい日で探し、足りなければ夏の 1 日の取得をユーザーに聞く。
- **phase190・191**(地方の市場の土台 M0* と、その上の木、探索): 段の重みで勝率が平らになる件。登録済みの v4・K1 は変えない。v4 look の読み方は phase193 で登録済み(11/03「足す」)。木は M0* より 0.0070 良いが回収率は控除を越えないので、棚に置く(取り置きは使わない。おすすめを伝えた、11/03)。
- 中央の次の開催(11/7〜)のページで出たかを確かめる: 重賞の印のまとめ「重賞の傾向 ↑n ↓m」、H116 の消し候補の札「2014〜19年で来にくい」、phase179 高配当期待(地方は直前のページに出ている)。地方の phase189 騎手の札は 11/05 に確認済み。**11/06 に直前の画面にも**(− は危ない人気馬の理由、+ は「人気以上に来る騎手」の行。次の build_site で出たか確かめる)。phase220(消し候補 × − 騎手の重なり)は P-低で確定、表示・買い方は変えない。`viz/site` は会話から読めないので `http://127.0.0.1:8765/` を UTF-8 で読む。**札の種類は 12 で上限**(足すときは外す札を先に決める)。
- phase188(固定の見張り): 平場の影は 10/31〜11/03 が 0 件(補わない)。11/7 の昼に記録を確かめる(3 章)。
- **ばんえい(11/04)**: phase207 市場の物差しは済み(平地並みに正しい、P-低)。phase209 モデルの上積みは TEST(2026-01〜06、1 回で使い切り)で確認できない(D −0.0038)→ モデルは閉じる案。phase208 発走前オッズの記録は 11/04 06:46 に有効(止めるのは `logs/banei_odds.stop`)、約 3 か月後にオッズの動きを記述で見る(別の phase で設計)。**phase210 障害ごとの通過順位の取得**(ユーザー 11/04「取得していいよ、D を使ってもいい」、reviewer 済み): launcher が夜だけ(22:10〜07:30)db.netkeiba から取り、`D:\keiba_banei\banei_db.db` へ(止めるのは `logs/banei_db.stop`)。11/04 11:05 に launcher を起こし直して有効。**探索は済み(VAL で ΔD +0.0057 [+0.0010, +0.0104]、通過からの特徴で改善)**。**確かめは登録済み**(11/04、モデル固定 `config/phase210_banei_model.json` sha256 1a02aacafbd6…、2 回見る 930R・1,800R、3 章)。
- **phase212 通知と地方の投票**(設計 `reports/phase212_notify_bet_design.md` v1.1・reviewer 2 回、11/05 実装、テスト 460 件): 通知(Discord・LINE。v1 は運用・購入・期日だけ、予想の中身・成績は送らない)の見張りはタスク `keiba-notify`(ログオン時と毎時)。**11/05 21:4x に送り始めた**(ユーザーが Discord の急ぎ・まとめを登録し試しの 2 通が届いた → enabled=true。LINE は未登録)。11/05 夜に重さを critical・warning・info・debug の 4 段階にし本文の先頭に札(v1.2、表は history 6 章)。止めるのは enabled を false にしてコミット。地方の手買い `scripts/nar_bet/manual.py`、SPAT4 の自動操作 `scripts/nar_bet/spat4.py` は既定で買わない(probe → 選び方を埋める → verify → cred → arm はユーザー。Claude は起こさない)。期日の表 `config/notify_schedule.json` は STATUS 3 章を直すときに一緒に直す。未決: 中央と地方を合わせた 1 日の上限を持つか、IPATGO の作者への地方の対応の問い合わせ(ユーザー)。
- phase186・187 自動購入: 既定は買わない。IPATGOX は入っていて `version` が通る(11/05)。本物の 1 回(`stat --ask` → 単勝 100 円の `buy`)は**まだ**。phase187(直接通信)は 11/03 に中止(IPATGO に絞る)。IPATGO は Ver6.00(それより前は 2027-01 から動かない)。地方への対応は IPATGO の説明に無い。
- **phase218 中央の自動投票の土台**(設計 `reports/phase218_ipat_auto_design.md`、reviewer 1 回、11/06 実装): 計画 `scripts/ipat_auto.py add` → 印 `ipat_auto.py arm`(計画と結びつく、1 日 1,000 円) → タスク `keiba-ipat-auto` の `run` が発走 5 分前に `ipat_buy.place()` で送る(窓 2 分、過ぎたら送らない)。認証は `ipat_auto.py cred set`(DPAPI)。何を買うかは決めていない(予想からの計画は R4 の後に別 phase)。使い方は OPERATIONS_LIVE 10 章。**ユーザーの順**: 手の buy 1 回 → cred set → 印なしで 1 日 → arm。Claude は cred set・arm・本物の run を起こさない。
- **phase215 性能とサイズ**(設計 v1.1・reviewer 済み): サイトの作り直しが 1 回 350 秒 × 1 日 140 回。原因は keiba_nar.db・keiba.db・keiba_hist.db の `entries(horse_id)` の索引なし。**段 1・段 2 とも 11/05 に済み**(写し D:\keiba_backup\phase215、照合 全部一致、本命の回帰も一致、設計 9 章)。作り直しは 350 秒 → 64 秒(14:00 に実測)。D: の写し 3 つ(6.2 GB)はユーザーの判断で消してよい(11/05。フォルダの外で元に戻せない削除なので、消すのはユーザーの手で)。
- **phase216 回数・書く量・読み直し(11/05、設計 `reports/phase216_site_rebuild_design.md`、ユーザー「すべて進めて」)**: 地方の結果は build_nar の間だけ覚える、CSS は `style-<sha>.css` 1 本、生成の時刻は `built.json` から JS、前の版と同じページはハードリンク(2 回目 49 秒・書くのは 14 ページ)、launcher は入力(DB 3 つ・馬券・読み)が変わらなければ作り直さない(1 時間に 1 回は作る。18:21 に起こし直し済み)。**翌日に** `logs/live_launcher/build_site_<日>.log` の回数(前は約 140)と launcher のログの「見送り」の数を見る。パドック 11/01 の raw・pose は D:\keiba_paddock へ移した(sha 一致、C は消した)。テストは `uv run --with pytest-xdist pytest -n 4 -p no:cacheprovider`(50 秒)。
- **夜の探索 11/06(phase221・222、記述、P-待機)**: 市場の甘さはレース番号・売上より**クラス**で違う。未勝利の 1〜3 番人気は 3着内 +2.4pt・複勝 84%、人気薄の複勝 63%(穴バイアス +22pt)。他のクラスは穴バイアス +3〜+12pt で 1〜3 番人気は見込みどおりか少し下。売上(T−10 の票数)の差はメインに大きいレースが集まる分。回収率 100% に届く群はない。2027-04 の危険度の設計で「未勝利か否か」を校正の切り分けの候補に、棚卸しで札の成績をクラス別にも並べる。設計 `reports/phase221_pool_depth_design.md`・`phase222_class_split_design.md`。
- **phase214 セリの価格と初出走**(11/05 済み、P-低、`reports/phase214_report.md`): 高く売れた初出走は発走 10 分前の見込みより少し来る向き(確定で半分ほど縮む)、外国産の初出走は来ない向き。控除は越えない。札「セリで高かった新馬」(新馬戦・同じ世代のセリの上位 2 割、今の 2 歳は 2,530 万円以上、新馬戦で +1.8pt)は今は出さず、2027-04 の棚卸しで候補に並べる(ユーザー 11/05「a」)。外国産は新馬戦では区間が 0 をまたぐので札にしない。

## 6. 作業の種類ごとに読む文書

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の設計書の決定の節 |
| 研究を始める | `research_policy.md` 0章・15章、`hypothesis_status.md`、必要なら台帳と `oos_ledger.md` |
| データ取得 | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯・過去の結果 | `reports/README.md` → その phase の設計書。旧 STATUS は `reports/status_archive.md`。ユーザーが見るのはサイトの「記録」`http://127.0.0.1:8765/phases.html`(phase219。README の表と設計書の HTML) |
