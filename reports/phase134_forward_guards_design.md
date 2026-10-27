# phase134 設計: Forward の判定の守りと読み方の固定(監査 2026-10-27 の R-5・3 章の残り)(v2、レビュー後・実装済み)

2026-10-27。元: `reports/audit_2026-10-27.md` 3 章 R-5 と「Forward のコードの食い違い」。固定のハッシュに入るファイル(`h003_forward.py`・`h009b_forward.py`・`nar_v4_forward.py` ほか)は**変えない**。量・期間・α・採用の条件も変えない。

## 1. 決定

| # | 何が | 直し方 | 変えるファイル |
|---|---|---|---|
| G1 | **H003 の登録のコード `market_lore_check.py` が登録の後に変わっていた**(登録 f338252c… → 今 c5b0d996…。phase79 の commit e31b64d、10/21 に H004 の再検証を足した)。記録が無い | 確かめた事実: H003 が使う名前(DEV・CONF・NAR_DB・PREV_WINDOW・load_entries・all_runs・build_rows・nar_horses・prev_run)は AST が登録の版(3c4924d)と同じ。変わったのは H004_*・h004_*・run_h004*・`_write`(引数の追加、H003 は `mg._write` を使う)・main だけ。**計算は登録どおり**。oos_ledger に注記の行を追記。forward.json の code_sha256 は c5b0d996 になる | `reports/oos_ledger.md` |
| G2 | **H003・H009b の `--forward` に台帳の開始の行・dirty・コードのハッシュ照合が無い**(v3・v4・h014 にはある) | 固定のファイルは変えず、外から包む `scripts/forward_guard.py {h003,h009b}` を足す。順に (1) コードのファイルと `forward_period.json` に未コミットの変更が無い、(2) コードの sha256(LF にそろえた中身)が登録の値と一致(登録の値は登録の commit の git の中身から求めて定数にし、oos_ledger の先頭 8 桁と照らすテストを置く)。`market_lore_check.py` だけは G1 のとおり「登録の値」か「c5b0d996 かつ H003 の使う名前の AST が登録の版と同じ」、(3) `forward_period.json` の sha256 が 91c795fa…、(4) oos_ledger に「H003 forward の開始の行」(H009b も同様)がある。全部通れば `guard.json`(時刻・HEAD・照合の結果)を書いてから元の `run_forward()` を呼ぶ。結果の値は読まない。元の日付の守り・1 回だけの守りはそのまま | `scripts/forward_guard.py`(新規)、`tests/test_forward_guard.py`(新規)、STATUS の 5/07 の行、oos_ledger に「`--forward` は forward_guard 経由で実行する」の行 |
| G3 | **R-5: H003 が「区別できない」(軸 1 が 0 と区別できない)か「判定しない」で終わったときの扱いが未決** | ユーザーの決定(2026-10-27): 表示の印(phase105・phase117)は続ける(記録・成績なしの表示)。phase96/107 の M2・H090 の R2 は評価のとき「M2/R2 を抜いた版」を主、含む版を副に読む。H003e の再登録はしない(前の馬の系統は phase111 の L を起点に 1 本)。oos_ledger に結果を見る前の行として追記 | `reports/oos_ledger.md` |
| G4 | **v4 の Forward: 見切り・除外の超過が出た look で Forward 全体が終わる**(`nar_v4_forward.py` run_look が前の look の decision ≠「続ける」で止まる)のに、設計は「見切りは拘束しない」とだけ書く | 実装は変えない(登録の対象)。設計 1 章・2 章に注記: 「拘束しない」は採用の判断に使わない意味で、見切り・「判定しない(除外 > 上限)」の look で Forward は終わる。月 1 回の `counts` で除外の割合が **15% を越えたら look の前にユーザーに相談**(上限 20% の手前) | `reports/phase122_nar_v4_design.md` |

## 2. テスト(G2)

- 仮のディレクトリで: 未コミットの変更 → 止まる。ハッシュの不一致 → 止まる。`market_lore_check` の AST が違う版 → 止まる。台帳の行が無い → 止まる。全部通る → `run_forward` が 1 回呼ばれ、guard.json が先に書かれる(`run_forward` は差し替え)。
- 定数の登録の値の先頭 8 桁が oos_ledger の行の値と一致する。

## 3. リスク

| リスク | 対策 |
|---|---|
| 守りが登録の手順を変えたと読まれる | 量・期間・α・コードは変えない。守りは「実行してよいか」の確認だけで、oos_ledger に手順として追記 |
| AST の比較で H003 が使う名前を取りこぼす | 名前の一覧は h003_forward.py の `ml.` の参照から作り、テストで「h003_forward.py の `ml.` の参照 ⊆ 一覧」を確かめる |
| git が使えない環境 | 止まる(守りが確かめられないときは実行しない) |

## 4. レビューの指摘と対応(reviewer、2026-10-27、v1 → v2)

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 名前の一覧だけの AST 比較は推移的な依存・モジュールの先頭の文の変更を取りこぼす | 採用。phase79 の名前・説明文・`if __name__` を両方の版から除き、**残りのモジュール全体の AST の一致**を条件にした。加えて今の版が c5b0d996… のときだけ通す |
| 2 | 他の登録のコード・dev.json・fixed_models.json の今のハッシュが未確認 | 採用。全部を照合の対象にし、2026-10-27 に一致を確認(oos_ledger の G1 の行) |
| 3 | G3 の場合分けが足りない(L' > 0 だが θ' < M、逆向き)。H090 の R2 の抜いた版を既に見ていれば事後の選択 | 採用。oos_ledger の行で (1) 0 より良い (2) 区別できない・判定しない (3) 逆向き を書き切った。phase96/107 は未評価、H090 の R2 を抜いた版は未計算と確認し行に明記 |
| 4 | 元の `--forward` を直接実行すれば守りを迂回できる | 採用。判定に使える forward.json は「同じ HEAD の guard_*.json が started_at の前 10 分以内にある物だけ」と oos_ledger に固定 |
| 確認 | G4 の相談で何を変えてよいか | 運用で除外の原因を直すことだけ。上限・期間・量・除外の定義・登録の対象は変えない(phase122 設計 2 章の注記) |

## 5. 実装(2026-10-27)

- `scripts/forward_guard.py`・`tests/test_forward_guard.py`(10 件)。`--check` を今の作業ツリーで実行: 止まる理由は「oos_ledger に開始の行が無い」だけ(開始の行は 2027-05-07 の判定の直前に書く)。
- oos_ledger に 3 行(G1 の記録・G2 の手順・G3 の読み方)。phase122 設計 2 章に G4 の注記。
