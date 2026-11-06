# phase215 設計 v1.1: 性能とサイズの最適化(サイトの作り直し・phase198 単複・phase213 の続き)(2026-11-05)

ユーザー 11/05「設計的に最適化(性能・サイズ込み)。Opus の案を流用して深める」。対象は 3 つ全部。phase198(容量)・phase213(肥大化)は Opus の設計を引き継ぎ、新しく測って見つけた物を足した。測った値は 11/05 昼(launcher の子が動いている中)。

## 0. 結論(優先の順)

| 順 | 何 | 今 | 見込み | 触る物 |
|---|---|---|---|---|
| 1 | **サイトの作り直しの速さ**: `entries(horse_id)` の索引を 3 つの DB に足す | 1 回 350 秒・1 日 140 回(ほぼ常に 1 コア) | 1 回 約 70 秒 | keiba_nar.db・keiba.db・keiba_hist.db の索引(構造 → reviewer) |
| 2 | phase198 単複の段 | 11/11 の週次の後 | 設計 4.0 のまま。順と空きの決めだけ足す(3 章) | 変えない |
| 3 | phase213 の残り(サイズ) | 本体のフォルダ 約 56 GB | phase198 の後に 約 22 GB。残る候補は 4 章 | 相談だけ |
| 4 | テスト 84 秒 | — | uv.lock を変えずに並列(5 章) | 試しは承認の後 |

コードの直しは 1 だけで、しかも**コードは変えず索引を足すだけ**(読み手の SQL はそのまま、結果は同じ)。

## 1. 測った物(サイトの作り直し)

- `logs/live_launcher/build_site_<日>.log` の見出しの時刻と `viz/site` の更新時刻から: 1 回 **350 秒**(12:06:21 開始 → 12:12:23 終わり)。中央は 14 秒(準備 12・ページ 2)、**地方 332 秒**(そのうちページを書くのは 16 秒)。11/04 は 140 回。launcher は子(nar_pre 10 分ごと・nar_bias 15 分ごと・jra_pre 5 分ごと)が終わるたびに作り直すので、前の作り直しが終わると次がすぐ始まる。
- 地方の段ごと(記録を書く関数は呼ばず、読むだけで測った。scratchpad の計測スクリプト、合計 244 秒):

| 段 | 秒 | 中身 |
|---|---|---|
| 印の重なり `site_signals.nar` × 519 | 110 | `nar_prev_pos4`・`nar_prev_detail` が同じ「前走」を 2 回読む。1 回 0.1 秒 |
| 消し候補 `site_fade.nar_history` × 519 | 97 | keiba_nar(0.1 秒)+ keiba.db(0.03)+ keiba_hist.db(0.04) |
| 隊列 7.8・ハナ 5.8・ページ 6.9・一覧 3.5・成績 3.5・日 3.5・値 2.3・結果 2.1・読み込み 1.1 | 37 | |

- 原因: 3 つの DB とも `entries` の索引は主キーだけで **`horse_id` の索引が無い**。`EXPLAIN QUERY PLAN` は `SCAN e`(keiba_nar は 487,254 行の全走査)。sqlite の execute が 34,488 回で 190 秒。
- 索引を足せば `SEARCH e USING INDEX (horse_id=?)` になり、190 秒 → 数秒の見込み。結果は変わらない(索引は答えを変えない)。コードは 1 行も変えない。
- 書く量は 1 回 145 MB(1,464 ページ、CSS 24 KB が全ページに埋め込み = 35 MB)。1 日 20 GB。SSD の寿命には年 7 TB で 1〜2%程度なので急がない(7 章の後回しの案)。

## 2. 決め(索引)

| ID | 決定(v1.1、reviewer の後) |
|---|---|
| I1 | `CREATE INDEX IF NOT EXISTS idx_entries_horse_id ON entries(horse_id)`。**2 段**: 段 1 は keiba_nar.db だけ(190 秒のうち約 165 秒がここ)。段 2 は keiba.db・keiba_hist.db(残り約 36 秒。段 1 の翌日以降、同じ手順)。行数は 487,254・147,080・179,146 で、索引は各 10〜20 MB・作る間の一時領域も同程度(C: の空きの問題にならない) |
| I2 | 読み手・書き手のコードは変えない。**行の並び**: `horse_id` で絞る問い合わせは grep で 12 か所。全部 `ORDER BY r.date, r.race_id`(hana・pace_prob・site_signals・site_fade・k1_forward)か集計(nar_lore_adj・h113 の max・GROUP BY)で、同じ馬が同じレースに 2 行あることは無いので並びは変わらない。site_fade の中央の走(ORDER BY なし)は日付ごとの dict で、同じ馬が同じ日に 2 走は無い。凍結の学習(nar_model・nar_v4)は horse_id で絞らず全行を読む |
| I3 | **DB ファイルのハッシュ**: reports・config・scripts・src を grep。v3 の `db_fingerprint` は行の中身を ORDER BY つきで数える(train_v3.py 211)、登録の指紋は race_id の一覧(nar_market_base)・行の中身で、ファイルのバイト列を数える物は無い。phase100 の sha256 は nar_shutuba の行の本文。pin_guard は全部一致 |
| I4 | **写しと予行**: 作る前に対象の DB をそのまま `D:\keiba_backup\phase215\` に写し sha256 を記録(D: への書き込みはユーザーの承認)。まず**写しに索引を作って**時間と大きさを測り、I6 の照合を「写し(索引あり)対 元(索引なし)」で通す。元に作るのはその後 |
| I5 | 時間と書き手: タスクは 5 つ(live_launcher・notify・jv_odds_weekly・jv_race_weekly・paddock_nightly)。この 3 つの DB に書くのは launcher の子(nar_pre 09:30〜21:50・nar_bias 09:45〜22:00・nar_predict 08:30、中央の開催日は jra_live 09:00〜17:00)だけで、全部 busy_timeout 30 秒。jv の週次は keiba_jv*.db、paddock は D: と data/paddock、backfill は止まっている(NAR_PAUSE)。**07:35〜08:25** に作る(写しで測った時間が 20 秒を超えるなら見直す)。`logs/weekend_batch.lock` を置いて作り直しを止め、並ぶ会話が無いことをユーザーに確かめる |
| I6 | 照合(一致したときだけ元に作る・終わる): (a) 計測スクリプトで 519 レースの印の重なり・消し候補・値の出力のハッシュ、(b) I2 の 12 の問い合わせをそのままの SQL で、直近 7 日の全馬について新旧に出して行の一覧のハッシュ、(c) 段 2 では `scripts/regression_snapshot.py`(本命の出力、読むだけ)を前後で。`EXPLAIN QUERY PLAN` が SEARCH になったことも記録 |
| I7 | 戻し: `DROP INDEX` → それでも駄目なら I4 の写しを書き戻す(2 段)。前後に `PRAGMA integrity_check`・`PRAGMA journal_mode` の確認・entries と races の件数 |
| I8 | 記録の流れ(phase105・183・206 の record)は触らない。作り直しの 1 日の回数は変えない(C は後回し)。スクリプト `scripts/phase215_index.py`(check・copy・rehearse・add・verify・drop)、テスト(fixture の DB で前後の結果が同じ・計画が SEARCH)。記録は `reports/phase215_logs/` |

## 3. phase198 単複の段(設計 4.0 の 4 の深掘り)

- 馬連の実績(11/05): build 3 分(2,962 万行)・verify 9 分・swap 1 分。単複は 9,198 万行なので **build 約 10 分・verify 約 30 分**。
- 空き: check は `元 × 0.35 + 12 GiB = 23.5 GiB` を要り、今 24.3 GiB(余り 0.8)。v2 は約 8.2 GiB なので終わると約 16 GiB。
- 決め P1: **馬連の元(`keiba_jv_umaren.v1.db` 10.5 GiB)を消すのは設計どおり週次 2 回の後(11/18 以降)**。単複は、その後に 34.8 GiB の余裕で進める(11/18 の週次の後)のをおすすめ。11/11 に先にやるなら余り 0.8 GiB で check が通る見込みだが、途中で止まれば作業用を消して元のまま(設計 S7)なので壊れはしない。
- 決め P2: 元を消す前に、生の gz(`data/raw/jravan/odds_ts` 1.1 GiB・`umaren_ts` 1.2 GiB)の**写し**を `D:\keiba_raw\` に置き sha の一覧をコミット(D: は修復の跡があるので写しだけ。C: の元は残す)。これで元を消した後も 2 か所から入れ直せる。
- それ以外(時間帯・STOP・lock・照合 S5・速さ S8)は設計 4.1 のまま。

## 4. phase213 の続き(サイズ)

本体のフォルダ 約 56 GB の内訳(大きい順): jv_odds 32.8(→ 8.2)、馬連 v1 10.5(→ 0)、keiba_nar 3.7、jravan の生 2.9(gz 2.3・target_snapshot 0.5 = 登録の写し)、paddock 2.9(raw の mp4 1.4・pose 0.7・モデルの重み 0.6)、training_hist 1.7、keiba 1.4、hist 1.2、training 1.0。tools 5.1 は uv のキャッシュとのハードリンク(実体 0.1)。
- phase198 の後に残る候補は 2 つだけ: **paddock の raw・pose 2.1 GB を D:\keiba_paddock へ**(11/01 の 315 本。見た目の調べ(looks)の再確かめが済んでから。相談)、**page_cache の圧縮**(phase213 B2〜B4 で「しない」のまま。固定のコードが生の HTML を読む)。
- C: の使用 440 GB のうちこのフォルダは 56 GB。残りはフォルダの外なので触らない(CLAUDE.md 1)。

## 5. テスト(84 秒)

- `uv run --with pytest-xdist pytest -n 4` は uv.lock を変えずに並列にできる(その場だけの環境を重ねる)。見込み 84 → 40 秒前後。サーバーのテストのポート・一時ファイルの取り合いが無いかを 1 回試す必要がある(取得が要るので承認の後)。phase213 R11「uv.lock が登録で固定」の制約はこれで避けられる。

## 6. 手順(承認の後)

1. 設計をコミット → reviewer(済み、8 章)→ ユーザーの承認(D: への写しも)。
2. `scripts/phase215_index.py` とテスト → コミット。
3. 段 1(keiba_nar.db): `copy`(D:)→ `rehearse`(写しに索引、時間・大きさ・I6 の照合)→ 07:35〜08:25 に `check` → `add` → `verify`(一致しなければ `drop`)→ 記録をコミット。
4. 翌日の build_site の見出しの時刻と `viz/site` の更新時刻で 1 回の長さを見る(見込み 350 → 約 105 秒)。
5. 段 2(keiba.db・keiba_hist.db)を同じ手順で(見込み 約 70 秒)。
6. phase198 単複は 3 章の P1 の日に、設計 4.0 の 4 のとおり。

## 7. 後回しの案(やるなら別の phase)

- C: 作り直しの回数を減らす(子が「変化なし」のときは作らない)。今は「あと n 分」などが時刻で変わるので、1 の後に 1 日の回数を見てから。
- D: 書く量を減らす(CSS を 1 ファイル `style-<hash>.css` に = −35 MB/回、生成の時刻を JS で入れて変わらないページは書かない)。表示の形は同じだが、サイトの作りを変えるので先に聞く。
- 印の重なりが同じ前走を 2 回読む件(B)は、索引の後は数秒なので直さない。

## 9. 結果(段 1、11/05 13:24、ユーザー「今すぐ進めて」)

- 写し: `D:\keiba_backup\phase215\keiba_nar.db`(backup API、12 分、sha256 4d15dde9…、quick_check ok)。
- 予行(写し): 索引 2.7 秒・8.9 MB、計画 SEARCH、integrity ok。
- 照合(写しの中で索引なし → あり、`verify --self --site`): 8 つの問い合わせとも**行の集合と件数が同じ**、印の重なり・消し候補の出力も 519 レース全部同じ。そのままの順が違うのは `ORDER BY r.date, e.race_id` が同じレースの別の馬の並びを決めない 4 つ(signals・fade・hana・pace)で、読み手は馬ごとに読むので答えは同じ(I2)。速さ: 問い合わせ 310 → 7 秒、印・消し候補 211 → 36 秒。
- 最初にやった「元 対 写し」の照合は不一致だった(`verify_nar_20261105131150.json`)。原因は写しを取った後も元に nar_pre が書き続けることと上の並び。それで `--self` に変えた。
- 元: lock を置いて `add`、**0.38 秒**・8.9 MB、integrity ok、件数同じ(`add_nar_20261105132425.json`)。lock は外した。
- 索引ありで初めての作り直し(13:30:19 開始 → index.html 13:32:04): **106 秒**(前は 350 秒、見込み 105)。ページ数 1,464 で同じ。
- **段 2(13:56、ユーザー「進める」)**: 写し keiba.db(281 秒、sha 730f0e29…)・keiba_hist.db(233 秒、sha 121ab8fc…)。照合 `--self` は両方とも全部一致(1,082 頭・952 頭、問い合わせ 27 秒 → 0.7 秒。`recent_horses` は DB の最後の日を基準にするよう直した)。元: lock を置いて `add`、keiba.db 0.08 秒・2.7 MB、keiba_hist.db 0.09 秒・3.2 MB、integrity ok、件数同じ。`regression_snapshot.py`(本命の出力)は凍結の基準 `phase13_logs/regression_before.json` と**一致**。写しは D: に残す(戻しの 2 段目)。
- 索引 3 つがそろった後の最初の作り直し(14:00:41 → 14:01:44): **64 秒**(前は 350 秒、見込み 70)。

## 8. reviewer の指摘と対応(11/05、往復 1 回)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 索引で実行計画が変わり、並びを決めない問い合わせの答えが変わりうる。照合がサイトの 3 関数だけ | I2: horse_id で絞る 12 か所を grep し、全部 ORDER BY か集計で並びに頼らないことを確認。I6(b) でその SQL を新旧に出して比べる、段 2 では regression_snapshot も |
| 2 | DB ファイルのハッシュを持つ場所の探し方が狭い | I3: reports・config・scripts・src を grep。v3 の db_fingerprint・登録の指紋は行の中身で、バイト列を数える物は無い |
| 3 | DROP INDEX ではバイト列が戻らない | I4・I7: D: に写しを置き、戻しは 2 段 |
| 4 | 一時領域と C: の空き | I1: 行数 48.7 万・14.7 万・17.9 万で索引・一時領域とも各 10〜20 MB |
| 5 | lock で止まるのは launcher の子だけ | I5: 5 つのタスクと書き手を一覧にし、この 3 つに書くのは launcher の子だけ(busy_timeout 30 秒)。写しで時間を測ってから 07:35〜08:25 に |
| 確認 | keiba_hist.db まで要るか | I1: 2 段に分け、段 1 は keiba_nar.db だけ |

## 今の状態(2026-11-06、STATUS から移した)

- 段 1・段 2 とも 11/05 に済み(写し D:\keiba_backup\phase215、照合 全部一致、本命の回帰も一致、9 章)。作り直しは 350 秒 → 64 秒。D: の写し 3 つ(6.2 GB)はユーザーの判断で消してよい(フォルダの外で元に戻せない削除なので、消すのはユーザーの手で)。
