# フェーズ65: 凍結のハッシュと改行コードの調査(調査だけ)

- 作成: 2026-10-15。元: ユーザーの指示(2026-10-15)「config/course_master.json と config/pace_accuracy.json について調査のみ」。
- **変えていない物**: 2つのファイルの改行コード、凍結の記録(reports/model_freeze.json)、研究のコード、git の設定。読んだだけ。

## 1. 事実
### 1.1 ハッシュの計算の方法
- 凍結の記録(scripts/freeze_models.py 32〜33 行)は `hashlib.sha256(path.read_bytes())`。**作業ツリーのファイルの生のバイト**のハッシュで、改行コードの違いも違いになる。
- 照合する側(weekend_batch.py 58〜59 行、train_nar.py 196〜198 行)も同じく生のバイトで、**main の区分だけ**を照合する。m003_group_compare.py は main・display の全部を照合し、改行だけの違いは別に記録する(phase64)。
- track_bias_check.py(H006 の前向きの判定)と track_bias_live.py は、自分では凍結のハッシュを照合しない。凍結の記録の display の scripts_sha256 に、事前登録としてハッシュがある。

### 1.2 git の改行の設定・属性
- `core.autocrlf = true`(C:/Users/kudou/AppData/Local/Programs/MinGit/etc/gitconfig、MinGit の system の設定)。リポジトリ・ユーザーの設定には無い。`core.eol`・`core.safecrlf` は未設定。
- `.gitattributes` は無い(属性の指定なし)。
- 結果: リポジトリの中(index)はすべて LF。git がファイルを書き出すとき(checkout など)は CRLF にする。Python のスクリプトが書いたファイルは LF のまま残る(git が書き直すまで)。

### 1.3 2つのファイルの違いは改行コードだけ
| ファイル | 凍結の版(commit 26f76b1、凍結の記録の git_commit) | 今の作業ツリー | 改行をそろえると | git の差分 |
|---|---|---|---|---|
| config/course_master.json | LF 37 行、sha256 c8ad095f… = 記録と一致 | CRLF 37 行、sha256 f5a0aee2… | 同じ(LF にすると c8ad095f… で記録と一致) | なし |
| config/pace_accuracy.json | LF 7 行、sha256 44bf4a3a… = 記録と一致 | CRLF 7 行、sha256 dac1fe8e… | 同じ(LF にすると 44bf4a3a… で記録と一致) | なし |
- 凍結の記録の5つの版(10-02 17:54 〜 10-04 02:15)のすべてで、この2つは LF の中身のハッシュ。

### 1.4 いつ・なぜ CRLF になったか
- config の 12 ファイルと reports/phase13_logs/regression_before.json の更新時刻が、すべて **2026-10-14 00:27:45** で同じ。
- git の操作の記録(reflog): 10-14 00:27:06 に `main → docs-only`、00:27:45 に `docs-only → main` の切り替え。docs-only は .md と .py だけのブランチなので、切り替えで config などが作業ツリーから消え、main に戻るときに git が作り直した。autocrlf = true なので、作り直したファイルは CRLF になった。
- 他の config(betting_rules.json など)は、凍結の時点で既に CRLF(以前に git が書き出した物)だったので、作り直しても同じバイトで、ハッシュは一致したまま。course_master.json・pace_accuracy.json だけは、凍結の時点で LF(スクリプトが書いた物)だった。

### 1.5 凍結の対象の全ファイルの状態(2026-10-15)
| 区分 | 記録が LF で今も LF(**同じことが起き得る**) | 記録が CRLF で今も CRLF | 違う |
|---|---|---|---|
| main | src/keiba_ai/pace.py・probabilities.py・calibration.py | config 4、model.py・model_v2.py・features.py・recommend.py・train_v2.py、regression_before.json | なし |
| display | src/keiba_ai/plan_b.py・jockey_adj.py、**scripts/track_bias_live.py・track_bias_check.py** | config 4(model_scenario・model_simulation・track_bias_live・track_bias_a1_ref) | course_master.json・pace_accuracy.json(改行だけ) |

## 2. 影響
| 対象 | 今の影響 | 将来の危険 |
|---|---|---|
| weekend_batch.py(土日の一括の予想。main を照合し、違えば中止) | なし(main は全部一致) | **main の pace.py・probabilities.py・calibration.py が git に作り直されると CRLF になり、一括の予想が中止される** |
| train_nar.py(地方の判定。main を照合) | なし | 同上 |
| H006 の前向きの判定(track_bias_check.py。ハッシュを事前登録) | なし(LF のまま一致) | git に作り直されると CRLF になり、事前登録のハッシュと合わなくなる(中身は同じでも、照合の記録が崩れる) |
| cli.py・course_map.py(2つのファイルを JSON として読む) | なし(JSON の読み込みは改行に依らない) | なし |
| 凍結の確認(11/28 ごろ) | display の2つが「違う」と出る。display は変わっても確認期間を数え直さない区分 | — |
| oddscap(未コミットの変更を git status で見る) | なし(git の上では差分なし) | なし |

## 3. 再発防止の案
| 案 | 中身 | 良い点 | 注意 |
|---|---|---|---|
| **A(推奨)運用の決まり** | 本体の作業ツリー(C:\Users\kudou\競馬AI)では、ファイルの集合が違うブランチ(docs-only・docs-main)へ切り替えない。GitHub に送るときは別の worktree(`git worktree add`)か、一時のクローンで行う | コード・設定を変えない。原因(切り替えでの作り直し)を断つ | 決まりを OPERATIONS.md などに書く(文書の変更) |
| B 照合を改行に依らない形にする | weekend_batch.py・train_nar.py の照合を「生のバイトが違うときは、改行をそろえたハッシュも比べ、改行だけなら警告で続ける」にする | 作り直しが起きても一括の予想が止まらない | 運用のコードの変更(設計 → レビュー → 承認が要る)。凍結の記録は変えない |
| C git の設定 | リポジトリに `core.autocrlf=false` や `.gitattributes`(eol の指定)を置く | — | **今は LF と CRLF のファイルが混ざっている**ので、どちらにそろえても、作り直したときに反対側のファイルのハッシュが崩れる。.gitattributes を足すと全ファイルの正規化が起き得る。推奨しない |

## 4. LF に戻す場合の変更の内容と影響(実施はしていない)
- 変更: 2つのファイルの CRLF を LF に置き換える(中身は同じ)。course_master.json は CR を 37 個、pace_accuracy.json は 7 個除く。
- 結果: 作業ツリーのバイトが凍結の版(26f76b1)と同じになり、sha256 が記録(c8ad095f…・44bf4a3a…)と一致する。**凍結の記録は変えない**(記録に合わせて戻すだけ)。
- git: index は LF なので、git の差分は出ない(git status は変わらない見込み。autocrlf の下で作業ツリーが LF でも、比べるときに正規化される)。
- 動き: 読む側(cli.py・course_map.py)は JSON として読むので変わらない。本命の確率・買い目・見送りに入らない(display の区分)。確認期間は数え直さない。
- 限界: 案 A を守らないと、次の切り替えで再び CRLF になり得る。
- やり方の案: Python で `read_bytes().replace(b"\r\n", b"\n")` を書き戻し、前後の sha256 を記録する。

## 6. 実施(2026-10-15、ユーザーの承認「両方やっていいよ」)
- 案 A: OPERATIONS.md 6.1 に運用の決まりを書いた。
- LF に戻した: course_master.json f5a0aee2… → c8ad095f…、pace_accuracy.json dac1fe8e… → 44bf4a3a…(どちらも凍結の記録と一致)。JSON として読めることを確かめた。git の blob は前後で同じ(05883bdd…・51285c17…)で、git の差分なし(索引の情報だけ更新)。凍結の照合: 中身の違い 0・改行だけの違い 0。凍結の記録は変えていない。

## 5. 推奨
1. 案 A(運用の決まり)を採る。本体の作業ツリーでブランチを切り替えず、送るときは別の worktree を使う。
2. 2つのファイルは LF に戻す(4章)。凍結の記録はそのまま。11/28 ごろの凍結の確認で「違う」と出ないようにする。
3. 案 B は、main の LF のファイル(pace.py・probabilities.py・calibration.py)が作り直されたときに一括の予想が止まる危険への備え。必要なら別に設計する(今回は提案だけ)。
