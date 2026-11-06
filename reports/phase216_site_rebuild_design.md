# phase216 設計 v1: サイトの作り直しの回数・書く量・地方の結果の読み直し、生の gz とパドックの写し、単複の v2(2026-11-05)

phase215(索引、350 → 64 秒)の続き。ユーザー 11/05「1.2.3.4.5.7 すべて進めて。並列できるところは並列で」。凍結・登録・DB の構造には触らない(phase198 の単複は設計済み・reviewer 済み)。

## 0. 結論

| 番号 | 何を | 決め |
|---|---|---|
| 3 | 残り 64 秒の内訳 | 地方の結果(`site_nar.race_result`)を同じレースで約 5 回読み直していた(5,525 回・42 秒/74 秒。速報の HTML を bs4 で読む) → build_nar の間だけ覚える(D1) |
| 2 | 書く量 145 MB/回 | CSS を `style-<sha10>.css` 1 本に(−35 MB)。生成の時刻は `built.json` から JS で入れ、中身が前の版と同じページは書かずにハードリンク(D2) |
| 1 | 回数 140/日 | 子の後、サイトの入力(DB 3 つ・馬券・読み)の大きさと更新時刻が前の作り直しの始めと同じなら作らない。1 時間に 1 回は作る(D3) |
| 5 | パドック 2.1 GB | 11/01 の raw・pose を `D:\keiba_paddock\` へ(段 3a と同じ置き場。`guard.day_dir` は C に無い日を D で探す)(D4) |
| 4 | 単複の v2 | 生の gz を `D:\keiba_raw\` に写してから、`phase198_migrate.py` の check → build → verify → swap(D5・D6) |
| 7 | テスト 84 秒 | `uv run --with pytest-xdist pytest -n 4` → 50 秒、2,526 件合格。uv.lock は変えない(D7) |

## 1. 測った物(11/05、索引 3 つの後)

- プロファイル(74.5 秒、計測の上乗せ込み): race_result 42.1 秒(5,525 回。`parse_nar_race_result` 220 回 33 秒・`parse_payouts` 7.7 秒)、race_page 12.6、day_page 10.1、stats_record 9.8、card 19.9(race_result 込み)、attach_formation 8.2、attach_hana 5.7、signals 2.7、fade 2.4。
- 作り直しは 18:02 までに 90 回。nar_pre の 17:50・18:10 は `inserted 0` で、keiba_nar.db の更新時刻は 18:00:43 のまま(SQLite は変わる行が無い commit ではファイルを書かない)。nar_bias は 18:00 に書いた。
- 空き C: 24.2 GiB(単複の check は 元 × 0.35 + 12 GiB = 23.5 で通った)。生の gz: odds_ts 86,437 本 1.09 GiB・umaren_ts 47,315 本 1.19 GiB。パドック 11/01: raw 339 本 1.41 GB・pose 640 本 0.65 GB。D: は 20251004 だけで重ならない。

## 2. 決め

| ID | 決定 |
|---|---|
| D1 | `site_nar.race_result` は `_race_result` を包み、`build_nar` の間だけ `(race_id, 日付, today)` で覚える(外では今までどおり毎回読む)。呼び手は結果の dict を書き換えない(grep で確認)。today が違えば別に読む(速報の注記が変わるため) |
| D2 | `build_site.CSS_FILE = style-<sha256 の先頭 10>.css` を build が 1 回書き、`page()` は `<link>` で読む。生成の時刻は `<span id='built'>` に `built.json`(cache: no-store)から JS で入れる(file:// で開くと空)。`write_page(out, name, html)` は write_text と同じバイト列(改行は OS の物)を作り、前の版 `viz/site/<name>` と同じなら `os.link`、違えば書く。`site_nar` も同じ関数で書く。`swap_in` は変えない(rmtree はリンクを外すだけ) |
| D3 | launcher: `SITE_INPUTS`(keiba.db・keiba_nar.db・keiba_extra.db・bets.jsonl・reads.jsonl・review.jsonl、-wal も)の `(大きさ, mtime_ns)` を作り直しの始めに控え、子の後 `mark_build` で同じなら見送り(ログに 1 行)。`BUILD_AT_LEAST_SEC = 3600` で 1 時間に 1 回は作る(状態の表の「最後の成功」が最長 1 時間古くなるのを許す)。警告・BLOCKED・長い子の終わりは今までどおり need_build を直に立てる |
| D4 | `data/paddock/raw/20261101`・`pose/20261101` を `D:\keiba_paddock\raw\20261101`・`pose\20261101` に写し、sha256 が全部一致したら C を消す。`features.py` の段 1・2 の経路(`clips`・`cmd_pose`・`cmd_feat` の --date)も `guard.day_dir` に(looks.py・段 3a は元から day_dir)。`config/paddock_stage3a.json`(固定)は触らない |
| D5 | 生の gz を `D:\keiba_raw\odds_ts`・`umaren_ts` に robocopy。日付のフォルダごとの sha256(中のファイルの sha を名前順に連ねた sha)と本数を `reports/phase198_logs/raw_gz_sha_20261105.json` に書いてコミット(本ごとの一覧 13 万行はコミットしない)。C の元は残す |
| D6 | 単複の v2 は 11/05 に進める(ユーザーの決定。設計 phase215 3 章の「11/18 以降」の推奨より前)。手順は phase198 4.0 の 3 のまま: check(通った)→ build → verify → swap --verify-json。途中で止まれば作業用を消して元のまま。`*.v1.db` は消さない(消すのはユーザーの手で、馬連と同じ) |
| D7 | テストは `uv run --with pytest-xdist pytest -n 4 -p no:cacheprovider`(uv.lock はそのまま。ポート・一時ファイルの取り合いなし、11/05 に 1 回確認)。CLAUDE.md・STATUS には書かず、ここに置く |

## 3. 確かめ方

1. テスト(`tests/test_phase216.py` + 関係する既存): page の link と built、write_page のリンク/書き分け、race_result の memo、mark_build の見送り/変化/1 時間、paddock の day_dir。
2. 作り直しを 1 回手で走らせ、`linked`・`written` の数と所要時間を見る(見込み: 書くのは当日の数十ページ、時間 64 → 約 35 秒)。サーバー(8765)で CSS が 200 で返ることを確かめる。
3. 翌日の `build_site_<日>.log` の回数(前は約 140)と launcher のログの「見送り」の数。
4. 単複: verify の JSON が全部一致 → swap → `jvodds/db.as_of` の読み手のテスト。

## 4. 戻し

- コードは git revert。ハードリンクのサイトは次の作り直しで普通のファイルに戻る。
- パドック: D の写しから C に戻す(`day_dir` は C を優先)。生の gz: C の元が残る。
- 単複: `phase198_migrate.py rollback --kind odds`(名前を戻すだけ)。

## 5. 結果(11/05)

- テスト: `tests/test_phase216.py` 12 件と関係する既存(build_site・nar_predict・phase208・site_* など)200 件合格。既存 2 件は「CSS がページの中にある」前提だったので `build_site.CSS` を見るように直した(test_phase106_site_ui・test_site_glance)。
- 作り直し: 1 回目(前の版が旧形式)は 48 秒で全部書く。スクリプトとして走らせると `build_site` が 2 つの写し(`__main__` と site_nar の import)になり地方のページがリンクされなかった → `__main__` は import した側の main を呼ぶように直した。その後の 2 回続け: 1 回目 118 秒(照合・launcher の作り直しと同時)、**2 回目 49 秒、リンク 1,448・書いたページ 14**(前は 1,464 ページ 145 MB を毎回書いていた)。閲覧サーバーで `style-14fcfea5c1.css`(text/css、24,680 bytes)と `built.json` が 200。
- 回数: launcher を 18:21 に `Start-ScheduledTask keiba-live-launcher` で起こし直した(見送りはそれ以降)。翌日に `build_site_<日>.log` の回数と「見送り」の数を見る(3 章 3)。
- パドック: raw 339 本・pose 640 本を D に写し、sha256 979 本全部一致 → C の元を消した(18:20)。
- テストの並列: `uv run --with pytest-xdist pytest -n 4 -p no:cacheprovider` 2,526 件合格 50 秒(単複の build と同時)。
- 単複(D6): check ok(空き 24.2 GiB)→ build 779 秒(42,912 レース・92,097,889 行、v2 9.96 GB)。空きが 14.8 GiB になり verify が同じ空きの条件で入れなかった → 空きの条件は build だけに(テスト 1 件)→ verify 18:20〜18:57 **10 項目すべて一致**(as_of 363,458 回、200 回 0.167 → 0.095 秒)→ swap 18:58。32.01 → 9.28 GiB、元は `keiba_jv_odds.v1.db`。台帳 6 章に結果の行、読み手のテスト(phase198・jvodds・H113)44 件合格。C: の空き 16.3 GiB。**v1 2 つ(42.3 GiB)は 19:10 にユーザー「今すぐ消す」で消した**(生の gz は C に残り、D への写しも進行中)。
- 生の gz(D5): robocopy は USB の HDD で遅く(小さいファイル 13 万本、約 10 MB/分)。馬連は会話の切れで止まった分を続きから再開し、21:16 に照合 **単複 86,437 本・馬連 47,315 本とも日付のフォルダごとの sha が全部一致**(`raw_gz_sha_20261105.json`、296dc8a)。C の元は残す。

## 今の状態(2026-11-06、STATUS から移した)

- 翌日の回数(11/05 の `build_site_<日>.log`): 113 回(起こし直しの後 18:20〜23:20 は 21 回・見送り 15)。前は約 140。
- 地方の結果は build_nar の間だけ覚える、CSS は `style-<sha>.css` 1 本、生成の時刻は `built.json` から JS、前の版と同じページはハードリンク(2 回目 49 秒・書くのは 14 ページ)、launcher は入力(DB 3 つ・馬券・読み)が変わらなければ作り直さない(1 時間に 1 回は作る)。テストは `uv run --with pytest-xdist pytest -n 4 -p no:cacheprovider`(50 秒)。
- 11/06 の決定: `build_site.py` の分割(`review_2026-11-06.md` 7 章)は次の開催の無い月〜木に、build_site から。
