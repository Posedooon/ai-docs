# phase193 地方 v4 の確認(look)に副の比べを足す(設計 v1.1、2026-11-03。reviewer 5 件の反映)

## 決定(ユーザー 11/03「足す」、総点検 3 章の 5)

- 地方 v4 の Forward(phase122 H096)の look 1〜3 のそれぞれの**後**に、同じレース・同じ写しのオッズで、記述の副の量を計算する。主 D(登録の M0 − v4)・境界・合否は変えない。`scripts/nar_v4_forward.py` と登録の対象は変えない(import して `collect`・`to_row`・`load_models`・`probs`・`block_boot` を使うだけ)。
- 副の量(勝ちの対数損失の平均の差。正なら右側の v4 の方が良い):
  - S0 = 登録の M0 − M0*(土台の癖の分。D = S0 + S1)
  - S1 = M0* − v4(v4 は主と同じ τ なし)
  - S2 = 素の 1/オッズ(q、レースで合計 1)− v4
  - S3 = M0* − v4τ(`config/nar_v4_model.json` の tau 1.1359 を掛けた v4。表示の経路に近い。τ は 2026-10-26 に 2024-01〜2026-06 で当てはめて固定した物で、Forward の期間では当てはめない)
- 対象のレースは主と同じ全レース(3〜4 頭は M0* の外挿)。それぞれ点・95% の区間(主と同じ開催日のブロックのブートストラップ、`nar_v4_registration.json` の n_boot 10,000・seed 0)・件数。あわせて 5 頭以上だけの S1、5 頭未満のレースの数、月ごとの S1(どれも記述)。
- M0* は `config/nar_market_base.json`(sha256 5961332b8736…、commit add44e5。学習 2024-01〜2025-12、読んだ最大の日付 2026-06-30)。ハッシュが違えば止める。

## 読み方(先に決める。記述で、α は使わない)

- 主の合否・影への昇格の流れはそのまま(門は足さない)。「確認できた」「有意」とは書かない。
- **S1 か S2 の点が 0 以下なら**、look の報告の最初に「作り直した見立て・素のオッズと比べると v4 の上積みは見えない(古い見立ての癖の分かもしれない)」と書く。S2 を並べるのは、M0* が確定オッズで作られ、写しのオッズでは S1 が v4 に甘く出うるため。
- S0〜S3 で続ける・止めるを決めない。

## 守り

- 固定: `register` で `reports/phase193_logs/registration.json` にこのスクリプト・`config/nar_market_base.json`・`scripts/nar_market_base.py` の sha256 と、v4 の登録の sha256、上の定義・読み方を書く。pin_guard の対象に足す。`side` は登録と v4 の登録(`nar_v4_forward.verify`)が一致しなければ止める。
- look k の直後に 1 回だけ(結果が後から入って件数が変わらないよう、同じ日に続けて): `reports/phase122_logs/look_{k}.json` が無ければ止める。`side_look_{k}.json` か `_started` があれば止める。
- 期間は look_{k}.json の `period`。計算し直した D とレース数と写しの sha の合計が look_{k}.json と一致しなければ(D は 1e-9 まで)、**何も書かずに止める**(1 回を使わない)。一致したら `_started` を書いてから計算の結果を書く。
- `_started` の後に落ちたら、ユーザーの承認で `_started` を消して 1 回だけやり直す(台帳に 1 行)。
- 台帳 oos_ledger 5 節(v4 の行の下)に、この登録の行を look 1 の前(今日)に書く。look 1 の開始の行(phase122 の決まり)とは別。
- 結果はサイトに出さない。会話では look の結果と一緒にだけ話す。

## 変えるファイル

- 新: `scripts/phase193_v4_look_side.py`(`register`・`verify`・`side --k N`)、`tests/test_phase193_v4_look_side.py`(合成のレースだけ。本物の DB・記録は開かない)、`reports/phase193_logs/registration.json`。
- `scripts/pin_guard.py`(元を 1 つ足す)、`reports/oos_ledger.md`(1 行)、`STATUS.md` 3 章(12/28 の手順に「look の直後に side --k 1」)、`reports/README.md`。

## 検証

- テスト: 守り(look が無い・2 回目・レース数・D・写しの sha の食い違いで何も書かずに止まる)、S0 + S1 = D、τ = 1 なら S3 = S1、apply_tau の写しが nar_model と同じ、登録と verify。
- `uv run python scripts/nar_v4_forward.py verify` が空(登録の対象を変えていない)。`pin_guard.py check` が通る。

## レビュー

| # | 指摘 | 対応 |
|---|---|---|
| 1 | 副の決め(スクリプト・読み方)が固定されていない | 採る。registration.json にスクリプト・M0*・nar_market_base.py の sha256 と定義・読み方・n_boot・seed を書き、pin_guard の対象に足す。台帳の行にも書く |
| 2 | races_differ が旗だけだと、食い違ったまま 1 回を使い切る | 採る。D・レース数・写しの sha が look と一致しなければ何も書かずに止める。`_started` の後に落ちたときの手順を決めた |
| 3 | 確定オッズと写しのオッズのずれで S1 が v4 に甘い | 採る。報告の最初に書く条件を「S1 か S2 の点が 0 以下」にした |
| 4 | τ の出どころ | 書いた。config/nar_v4_model.json の tau(10/26 に 2024-01〜2026-06 で当てはめて固定、v4 の登録の fixed_files) |
| 5 | 相談の門は登録した流れへの追加で、ユーザーの承認が要る | 門はやめ、報告の最初に書くだけにした(流れは変えない)。対象のレースは主と同じ全レースに決め、5 頭以上は記述で並べる |
