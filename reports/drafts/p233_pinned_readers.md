下書き(2026-11-20、無人の作業)。決めていない。

# 来にくい人気薄の記録(phase233)が固定する 7 本と、その読み手(問題台帳 P94 の下書き)

- 読んだ元:
  - `reports/phase233_logs/registration.json:1-35`、`scripts/phase233_unwon_fade.py:26-45,392-409`。
  - `reports/fix_overview_2026-11-18_logs/issues_appendix.md:1436-1462`(P94)。
  - `scripts/site_yosou3.py:138-147,258-267`、`scripts/yosou3_check.py:78-89`。
  - `scripts/h014_t6_forward.py:36-47`、`scripts/paddock/repro3b.py:34-60`、`scripts/db_window_nar.py:1-19`。
  - 固定の一覧 `pinned_paths.txt`。
- import は 11/20 の HEAD 008fbfd8 で grep(下の末尾)。`keiba_ai.jvdata`(src/keiba_ai/jvdata.py)は別のファイルなので外した。固定は `scripts/training/jvdata.py` だけ。

## 1. 固定の 7 本(registration.json:6-14、登録 2026-11-07、head ea90868)

| ファイル | 登録の sha(先頭 8) | 今のファイル(11/20) | ほかの固定 |
|---|---|---|---|
| scripts/site_unwon.py | 8e52c5e0 | 同じ | — |
| scripts/phase233_unwon_fade.py | bf3996d0 | 同じ | — |
| scripts/phase214_sale_price.py | 5892ba77 | 同じ | — |
| scripts/h014_training_explore.py | 1af5f1d5 | 同じ | — |
| scripts/training/jvdata.py | be888d25 | 同じ | — |
| scripts/h113_forward.py | d21e79ca | 同じ | H113(rebase あり)。phase163 の登録 json にも同じ sha(pin_guard の見張りの外) |
| config/unwon_fade.json | d38def95 | 同じ | — |

- 確かめ方:
  - `git log ea90868..HEAD -- <7 本>` は空。登録の後に 7 本を変えたコミットは無い。
  - `git status` も差なし。
  - 生のバイトの SHA-256 の先頭 12 桁が登録と一致(Get-FileHash)。
- look の動き: verify が外れると「rebase の仕組みは無い。設計の変更として相談」で止まり、戻せない(phase233_unwon_fade.py:400-402)。
- 記録(data/unwon_fade)は verify と関係なく書かれる。記録に入るのは config の sha だけ(site_unwon.py:100,282,326。付録を写した)。そのため、コードを直しても記録は続き、look だけが止まる。

## 2. 読み手の一覧

### 2.1 phase233 そのものの呼び手(替えない)

- `scripts/site_race.py:343-347,362-363`: site_unwon.central・record・tag_html。札の表示と記録そのもの。
- `scripts/phase233_unwon_fade.py:31-33`: h113_forward・phase214_sale_price・site_unwon。
- `scripts/notify_counts.py:91`(phase233_unwon_fade)と `:97`(h113_forward): 朝のまとめの counts で呼ぶだけ。

### 2.2 写しに替えられる(読み手が固定の外)

| 読み手 | 行 | 読む物 | 注意 |
|---|---|---|---|
| 予想3 の当日の調教 | site_yosou3.py:143-144 | h014_training_explore・training.jvdata | 11/21 から本番 |
| 予想3 の当日の材料 | site_yosou3.py:263 | site_unwon | — |
| 予想3 の材料 | yosou3_features.py:30-31 | h014_training_explore・phase214_sale_price | 2.4 の DEPS にも入る |
| 予想3 の照合の道具 | yosou3_check.py:83,85 | h014_training_explore・site_unwon | — |
| 坂路で11秒台の札 | site_slope_fast.py:25 | training.jvdata | — |
| 調教が坂路だけ・ウッドだけの札 | site_train_kind.py:26 | training.jvdata | — |
| 目安の未勝利戦の判定 | site_gauge.py:98 | site_unwon.is_maiden | 目安の記録は config の sha だけ(site_gauge.py:304-309、付録 P13 を写した)。import を替えても記録の版には出ない |
| 調教の取得と道具 | training/daily.py:23・ingest.py:22・verify.py:21 | training.jvdata | 取得に関わる。直すときは取得を止める日に |
| テスト | test_site_unwon・test_h113_forward・test_h014・test_h014_t6・test_phase214_sale_price・test_site_yosou3・test_training・test_trial_report・test_pin_guard:170 | 7 本のどれか | 写しを作るときは写しの側のテストを別に |

### 2.3 自分も固定で、import を替えられない(この手順が効かない)

- **`scripts/signal_join.py:45`**: `import site_unwon as su`(is_maiden)。signal_join.py は印の重なりの記録の突き合わせ(phase272)の固定(pinned_paths:70)。
  - site_unwon.py を直すと phase233 が止まる。
  - signal_join.py の import を写しに替えると phase272 が止まる。
  - is_maiden に直しが要るときは、どちらも止めずに直す道が無い。直すなら、ユーザーの承認と台帳の行で、どちらかの登録を作り直す。
- `scripts/signal_join_db.py:5` は説明の文だけ(import は無い)。

### 2.4 別の照合を持つ(替えると、その照合が外れる)

| 読み手 | 行 | 照らす物 | 外れたとき |
|---|---|---|---|
| 予想3 | yosou3.py:41-42 の DEPS、config/yosou3_model.json の deps | h014_training_explore(1af5f1d5)・phase214_sale_price(5892ba77)の sha | 1 回だけの run の照合が合わない。本番での照らしは無い(P41 待ち、付録を写した) |
| H014-T6 の前向き | h014_t6_forward.py:41-44 の CODE_FILES | training/jvdata.py と training/trial_report.py | H014-T6 の照合が外れる。pin_guard の見張り(Source)には無い。trial_report.py:30 は training.jvdata を import するので、その import を写しに替えても trial_report.py の sha が替わり、同じく外れる。同じ系の道具 h014_t6_b0_compare.py:26 も training.jvdata を読む |
| パドック 3b | paddock/repro3b.py:38-42 の CODE、:58-60 の all_shas | phase214_sale_price.py | 開始の行の sha と照らす(:314-327、付録 N-B8-2 を写した)。12 月の check-a → run の前に変えると止まる見込み |
| H113 | h113_forward.py の登録 | h113_forward.py | rebase で戻せる |
| 済んだ記録の sha | reports/phase268_logs・phase275_logs・phase294_logs・phase296_logs の json | h014・phase214 の sha | 再び走らせるときだけ |

### 2.5 済んだ run の DEPS・import(番号だけ)

- phase214_sale_price:
  - import: phase221:34・phase253:34・phase274_cond:35・phase274_wide:30・phase274_trainer_jockey:32・phase309:33・phase231:31・paddock/repro3b:469。
  - DEPS: phase230:39・phase231:40・phase236:43・phase253:39・phase274_cond:40・phase274_wide:33・phase274_trainer_jockey:36・phase275:47-48・phase283:45・phase296:41。
- h014_training_explore: phase231:30・archive/h101:33(DEPS は phase231:41・phase253:40・phase275:47)。
- h113_forward: h114_retro:20,28・h115_s1_floor:21・jvhist/retro_io:29・jvhist/retro_common:37。

## 3. 手順の案「共有の部品は写した新しいファイルで直す」

1. 直したい読み手(2.2 の表)と関数を決める。読み手が固定の外であることを `pinned_paths.txt` で確かめる。2.3 の signal_join.py は対象外。
2. 新しいファイルを置く。
   - 前例 `scripts/db_window_nar.py` は丸写しではない。固定のファイルを import し(:15)、要る所だけ足す・替える形(:3「固定のハッシュに入っているので変えない(このファイルを別に置いた)」)。同じ形で、変えない部分は固定の 7 本から import する。
   - 名前は案まで。例: 予想3 の調教の読み込みなら `scripts/yosou3_training_load.py`。固定の見張りが固定と読む語(fixed・registration・rebase・model_freeze)は名前に入れない。
3. 読み手の import を新しいファイルに替える。固定の 7 本は 1 文字も変えない。
4. コミットの前に次の 2 つが全部一致すること。
   - `uv run python scripts/pin_guard.py check`
   - `uv run python scripts/phase233_unwon_fade.py verify`
5. 読み手の側を確かめ直す。
   - 予想3: 1 回だけの run の照合(yosou3.py の DEPS)と記録の版。DEPS・yosou3_model.json の deps に新しいファイルを足すかは、予想3 の依存の sha の直し(P41)と一緒に決める。
   - 札: 記録の版。記録の中身が替わるときは、替えた日を台帳 6 章に 1 行。
6. 7 本そのものに直しが要るときは、この手順では足りない。
   - 例: training/jvdata.py の読み違い。
   - ユーザーの承認と台帳の行を置いて、phase233 の登録を作り直す(付録 P94 (2))。look が戻せなくなることを先に伝える。
   - site_unwon.py に記録のコードの sha を足す直しはしない(P94 (3))。
- テスト: この手順の文書だけなので書かない。写しを作る設計の側で、本数を設計書に先に書く。

## 使った grep・コマンド

```
Grep "(import|from)\s+(site_unwon|phase233_unwon_fade|phase214_sale_price|h014_training_explore|h113_forward)\b|training\.jvdata|from training import jvdata|import training|training/jvdata|jvdata"  scripts src tests (*.py)
Grep "site_unwon|phase233_unwon_fade|phase214_sale_price|h014_training_explore|training/jvdata|h113_forward|unwon_fade\.json"  scripts src config (*.py, *.json)
Grep "\"scripts/(h014_training_explore|phase214_sale_price|site_unwon|training/jvdata|h113_forward|phase233_unwon_fade)\.py\"\s*:\s*\"[0-9a-f]{8}"  config reports (*.json)
git log --oneline ea90868..HEAD -- <7 本>      # 空
git status --short -- <7 本>                    # 空
git merge-base --is-ancestor ea90868 HEAD       # rc=0
Get-FileHash -Algorithm SHA256 <7 本>            # 先頭 12 桁が登録と一致
```
