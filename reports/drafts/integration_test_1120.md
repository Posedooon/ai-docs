# 枝 8 本と版の印の枝を合わせた全体テスト(integration、2026-11-20)

## 結論

- 枝 8 本と版の印の枝(phase315、20d300c0 の時点)は、どれも衝突せずに合わせられた。
- 合わせたことで新しく落ちるテストは無い。2 回目にだけ落ちた 1 本(test_phase203 の mutex)は揺れで、そのファイルだけを回すと 3 回とも通った。
- 版の印のテスト 5 本は 3 回目に通った。ただしこの 5 本は registered.json を本物のファイルと照らさない。照らすと、8 本を合わせた後は **scripts/banei_sold.py(ばんえいの記録の版の守り phase316 の枝)だけが「台帳と違う」で鳴る**。
- 版の印を入れる前に決めておくこと: 台帳の行の書き方の食い違い(4-2。どちらの形でも片方の道具が拾わない)、一覧に足すファイル 2 つ(4-3・4-4)。

注(11/20 夜): 下の数字は昼の記録。夜に 2 つの直しの後、code 31731fdc の上でやり直した(仮の枝 tmp/1120-integration-b・作業場所 `.claude/worktrees/integ_1120b`・840de3ee。衝突なし。全体 3,189 通過、落ちたのは基準の 2 本だけ、skip 6)。昼の仮の枝と作業場所はもう無い。続きは段取り表 `merge_plan_1124.md` 0 章と 4-3。

仮の枝: **tmp/1120-integration**(作業場所 C:\Users\kudou\競馬AI\.claude\worktrees\wf_982a47d3-44b-1。消すのは本体の会話)
- 起点: code a6f04d51
- 8 本を合わせた時点: 0a97b9e3
- 版の印を合わせた時点: 44450cc6
- push はしていない。本体の作業ツリーと code の枝には触れていない。

## 1. 3 回の本数

| 回 | 状態 | 通った | 落ちた | skip | 合計 | 時間 |
|---|---|---|---|---|---|---|
| 1 基準 | code a6f04d51 のまま | 3,156 | 2 | 6 | 3,164 | 196 秒 |
| 2 | 8 本を合わせた後(0a97b9e3) | 3,181 | 3 | 6 | 3,190 | 185 秒 |
| 3 | 版の印も合わせた後(44450cc6) | 3,187 | 2 | 6 | 3,195 | 188 秒 |

- 合計の増え方は、枝で足し引きしたテストの本数と合う。
  - 2 回目は +26: 上がり好走のワイドの規則(P75)+3−1、小さな直し +2、H089 の校正済みの分母 +6、phase206 の look の道具 +6、芝の重・不良の割り引き(phase297)+5、ばんえいの記録の版の守り(phase316)+5。初ブリンカーの直しと古い言い方の直しは本数が替わらない。
  - 3 回目は +5: 版の印のテスト 5 本。
- skip は 3 回とも 6 本で、増えていない。
- 枝で替わったテストのファイル 11 個だけを回すと 92 本、版の印と関係のファイル 6 個では 63 本が通った。skip は 0 本で、足したテストは集められて通っている。

### 基準の 2 本(3 回とも落ちる。作業場所に DB・data が無いため)

- tests/test_confirm_report.py::test_weekly_jockey_section_counts_only_during_stage_b
  - forward_jockey.section_counts が `ROOT/keiba.db` を mode=ro で開けない。そのため「集計に失敗しました」の節になり、「件数だけ」の文字が無くて落ちる。
- tests/test_paddock_repro3a2.py::test_run_refuses_before_reading_anything
  - `data/paddock/features/3a.jsonl` が無く、FileNotFoundError で落ちる。

## 2. 基準からの新しい失敗と見当

| 回 | テスト | 見当 |
|---|---|---|
| 2 | tests/test_phase203.py::test_mutex_is_released_by_os_when_holder_dies | **揺れ**(合わせたことによる失敗ではない) |

- 落ち方: 保持するプロセスを kill した直後の `mutex_held` が、まだ True だった。OS が mutex を外すまでの間合いで落ちたと見られる。
- 単独で 3 回回すと、3 回とも 11 本が通った。
- 3 回目の全体テストでは再び出なかった。
- 8 本の枝は、このテストのファイル・jvlink_lock.py・live_launcher.py のどれも替えていない(git diff の行数 0)。

3 回目には、2 回目に無かった新しい失敗は無い。版の印のテスト(test_version_stamp 5 本)は、8 本の変更(plan_up_wide.py・site_blinker.py・banei_sold.py ほか)と合わせても通った。

## 3. 衝突

- 無い。9 本とも `git merge --no-ff --no-edit` が 1 回で通った。
- 8 本の枝と版の印の枝が両方触るファイルは 0 個。
- 9 本の枝が替えるファイル(重なりを除いて 38 個)に、固定の対象(pinned_paths.txt の 115 行)は無い。
  - 照らし方の確かめ: 行をタブで切った先頭が `config/betting_rules.json` になり、`-contains 'config/betting_rules.json'` が True になるのを見た上で 0 個。
- 固定の見張りの hook は pre-commit だけで、pre-merge-commit が無い。git の決まりでは、merge のコミットでこの hook は走らない(merge の出力は捨てたので、走らなかったことを目では見ていない)。
- **本体で `git merge` で合わせても固定の見張りは走らない**。合わせた後に `scripts/pin_guard.py check` を手で回すこと。

## 4. 版の印の枝と合わせたときの注意

### 4-1. registered.json の指紋が替わるファイル(git の blob で計った。`* -text` なので作業ツリーと同じバイト)

registered.json に載る 48 個のパスを、rev ごとに 3 通りに分けた。分け方は version_stamp_daily.registered_diffs と同じ決め。

| パス | 登録 | 版の印の枝 | code | 8 本の後 | 版の印も後 |
|---|---|---|---|---|---|
| scripts/banei_sold.py(台帳 483 行) | c1d5c762 | 一致 | 一致 | **鳴る**(01c49613) | **鳴る**(01c49613) |
| config/nar_bancho.json ほか既知の 5 つ | — | 既知で黙る | 既知で黙る | 既知で黙る | 既知で黙る |
| 残りの 42 個 | — | 一致 | 一致 | 一致 | 一致 |

- 合わせた後の作業場所で `version_stamp_daily.registered_diffs(...)` を読むだけで呼ぶと、`['scripts/banei_sold.py']` が返った。上の表と合う。
- 原因はばんえいの記録の版の守り(phase316)の枝の banei_sold.py の変更。設計 39 行の注記(版の印より先か同じ日に入れる。問題台帳 P160)が当たっている。
- code の 32 コミットの分では、新しく鳴る物は無い。

### 4-2. 決めておくこと 1: 台帳の行の書き方が、2 つの道具で食い違う(重い)

- ばんえいの記録の版の守り(phase316)の `_guard_row` が拾うのは「`` `パス` 64字 ``」の形。版の印の `build_registered`(`_LEDGER_SHA`)は、パスのすぐ後(バッククォートを挟まず 30 字以内)に「sha256」の語が要る。
- 合成の行で試した結果:

| 行の形 | 版の印が拾う | phase316 の守りが拾う |
|---|---|---|
| A `` `p` hex ``(phase316 のテストの形) | 0 個 | 拾う |
| B `p sha256 hex`(台帳 483 行の形) | 6 個 | 拾わない |
| C `` `p` sha256 hex `` | 0 個 | 拾わない |
| D A と B を 1 行に並べる | 6 個 | 拾う |

- どちらの形で書いても、片方の道具が拾わない。
  - 枝の実装とテスト(`_guard_row` と test_banei_sold の `_ledger`)は A の形。
  - 設計書 34 行の言葉は「パス sha256 64 字」で、台帳 483 行の今の書き方(B の形)とも読める。
- **A の形で書いた場合**: `version_stamp_daily.py registered` で写しを作り直しても、banei_sold.py は 483 行の c1d5c762 のまま残る。そのため朝のまとめが毎日「台帳と違う 1(banei_sold.py)」を出し続ける。
- **B の形で書いた場合**: phase316 の守り自身が行を拾わない。counts の guard が通らず、朝のまとめのばんえいの行は「確認できない」になり、50 頭の表(phase245 の report)も開けない。
- 案(どれも本体で、承認の後に):
  - **a(おすすめ)**: phase316 の台帳の行を D の形にする(6 つのパスを両方の書き方で 1 行に)。その後に `registered` で作り直す。コードは替えない。
    - 断り: 固定の見張り(pin_guard)がこの D の形の行をどう読むか(未知の印として止めないか)は見ていない。設計書 23 行には「`名前_sha256=` の形は固定の見張りが止める」とある。D はその形ではないが、確かめは本体で。
  - b: known_diffs.json に banei_sold.py の新しい sha256 を足す。前の 5 つと同じく、ユーザーの「外してよい」が要る。
  - c: どちらかの正規表現を広げる。台帳を読む道具の変更なので reviewer の対象。

### 4-3. 決めておくこと 2: 購入の一覧に scripts/up_wide_rule.py が無い

- 上がり好走のワイドの規則(P75)の枝では、計画を書く係 plan_up_wide.py が、買い目の規則を新しい scripts/up_wide_rule.py から読む(site_fade を読まなくなる)。
- 版の印の config/version_stamp.json の daily.purchase_files には plan_up_wide.py はあるが、up_wide_rule.py は無い。1 日の係の束は一覧のファイルだけを計る(loaded_files を入れない)。そのため、up_wide_rule.py だけを替えても束の指紋が替わらない。
- この穴は P75 が作るのではなく、前からあって移るだけ。今の規則の元の site_fade.py も purchase_files に無い(合わせた後の一覧で False と確かめた)。
- 案: 両方を本体に入れるときに、purchase_files に `scripts/up_wide_rule.py` を足す。

### 4-4. 決めておくこと 3: 初ブリンカーの常駐の係が読む site_blinker.py が一覧の外

- 初ブリンカーの直し(c2)が替える scripts/site_blinker.py(走に数えない区分に発走除外を足す)は、常駐の係 blinker_today.py が `site_blinker.judge_day` → `classify` として使う。
- version_stamp.json の residents「初ブリンカー」の files(blinker_today.py・first_blinker.json)にも daily.files にも、site_blinker.py が無い。
- そのため、係が動き出した後に site_blinker.py が替わっても、changed_after_start に出ない。作り直しの束には、site_race から読み込まれたときだけ入る。
- 案: residents「初ブリンカー」の files と daily.files に `scripts/site_blinker.py` を足す。この穴は c2 より前からあったが、c2 が最初にこのファイルを替える。

### 4-5. 束の指紋が替わる物(想定どおり。鳴るのではなく「替わった」の名前が出る)

- 1 日の係の束: scripts/banei_sold.py(daily.files)、scripts/plan_up_wide.py(purchase_files)。
- 作り直しの束:
  - config/*.json を全部計るので、`config/wet_turf_discount.json`(phase297 の枝で増える)が入る。
  - 読み込まれる scripts も入る。site_shape.py・site_trends.py(build_site が import)、site_fade.py・site_blinker.py(site_race が必要なときに import)。
- 予想の束(predict_modules.json・model_freeze.json の主・pred_extra): 8 本の枝はどれも替えない。替わるのは版の印の枝の tracking.py・version_stamp.py・config/version_stamp.json だけ。

### 4-6. 入れる順の注意

- ばんえいの記録の版の守り(phase316)の枝だけを、台帳の行より先に入れると、notify_counts.banei_sold が guard の「行が無い」で例外を出す。その結果、朝のまとめのばんえいの行が毎朝「確認できない」になり、logs/banei_sold/guard_misses.jsonl に 1 行ずつ増える。設計どおり、コード・テスト・台帳を 1 回でコミットする。
- 合わせたのは 20d300c0 の時点の版の印の枝。別の会話の未コミットの分は入っていない。

## 5. 使った物

- テスト(3 回とも): `$env:PYTHONPATH = <作業場所>\src; uv run --no-sync --project C:\Users\kudou\競馬AI python -m pytest -q -p no:cacheprovider -rfE`
  - `--no-sync` を足したのは、共有の .venv を書き換えないため。uv sync・uv pip はしていない。
  - 事前に `keiba_ai.__file__` が作業場所の src を指すことを確かめた。
- 合わせ方: `git switch -c tmp/1120-integration` の後、枝ごとに `git merge --no-ff --no-edit -m "tmp: merge <枝>"`。
- 出力と道具(C:\Users\kudou\AppData\Local\Temp\claude\51214b31f7dc8080\27912859-15ac-4619-87d5-c9df08ac42a1\scratchpad\integration_work の下):
  - テストの出力: run1_baseline.txt・run2_eight.txt・run3_stamp.txt
  - 指紋の表: reg_compare.py → reg_compare_8.txt・reg_compare_all.txt(registered.json・known_diffs.json・version_stamp.json の一覧と各 rev の blob の sha256)
  - registered_diffs の呼び出し: call_regdiff.py(読むだけ)
  - 台帳の行の形の試し: regex_check.py → regex_check_out.txt(合成の sha。本物の台帳は 483 行の 1 行だけを読んだ)
- DB・外部のサイト・前向きの記録のファイルは読んでいない。
- 相談役(advisor)は 2 回呼べた(進め方の確かめと、終える前の確かめ)。
