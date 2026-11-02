# STATUS(作業の入口。これだけ読めば始められる)

- 更新 2026-11-02。**3KB 前後に保つ**。結果の要約・経緯は書かない(phase の結論 `reports/README.md`、仮説 `reports/hypothesis_status.md`、旧版の全文 `reports/status_archive.md`、期日 ai-docs の issue)。
- 本体 `code` ブランチ。ai-docs は文書の鏡(本体を直してから同期)。

## 0. 方針

- 目指す形: 発走の直前に、市場の確率を土台にして割安な馬と危ない人気馬を示す道具。物差しは発走前のオッズの回収率(`reports/direction_hearing_2026-10-27.md`)。
- 研究方針 v5「記録第一」(research_policy 15 章): 新しい物は自由に試し、終わりに oos_ledger 6 章へ 1 行。検定は本命の入れ替えと主の買い目の変更だけ(R4)。既存の登録は途中で見ない。表示だけの物は校正が合えば出す。

## 1. 会話の始めに確かめる

- 調教の取得の試行: `data/raw/jravan/daily/status.json`(〜11/21。止まっていたら伝える)。ログの最後の行のハッシュを週 1 回 `reports/phase50_logs/log_head.txt` へ(次は 11/7 ごろ)。
- K1(H106): 終わった月が `reports/phase150_logs/records_manifest.json` に無ければ `uv run python scripts/k1_forward.py counts`(月末の 3 日後から)→ oos_ledger 5 章に 1 行 → コミット。
- H113: 同じく `reports/phase160_logs/records_manifest.json` を見て `uv run python scripts/h113_forward.py counts`(火 22:00〜24:00 と 0B41 のタスクの実行中は避ける)→ 台帳 → コミット。
- 11/4 に 1 回: 火 22:00 の時系列オッズの週次(11/03 に pythonw の入口 `scripts/jvodds/weekly_task.py` へ替えた)が動いたか。`logs\jvodds\odds_weekly_task.log`・`umaren_weekly_task.log` が 11/3 22:00 以降に書かれていれば済み、この行を消す。
- phase183(地方の ◎ の複勝 対 買い目A、R4): `uv run python scripts/nar_place_trial.py counts`(件数・抜けの率だけ)。記録の抜けの率が低い・changed_modules があれば伝える。2,000 に届いたら台帳に「phase183 look の開始」の行 → コミット → `look`(1 回)。

## 2. いま動いている物

- 自動運用 `scripts/live_launcher.py`(Windows のタスクから起こす。OPERATIONS_LIVE.md)。閲覧は Funnel → 8765。0B41・0B42 の週次は火 22:00 のタスク。
- **phase163 は 11/2 01:39 に run 済み**(H115 残さない・100% は排除、H116 残す規則を満たした −9.37pt)。H116 の形(1〜3 番人気で R2〜R4 のうち 2 つ以上)の馬だけ、消し候補の札に「2014〜19年で来にくい」を足した(11/02、次の build_site から。出たかを確かめる)。records.jsonl は手元だけ(消さない)。
- 前向きの記録(途中で見ない): H106・H113・H096(v4)・v3・H003・H009b・H028・H029・H066〜H076・phase105・107・track_bias・phase183。`data/signals/`・`data/shadow_special/`・`data/place_trial/` は消さない。
- 予想の本命は A1(影で v2)。

## 3. 次に動く日(各 1 回)

- **11/7(土)の昼**: `data/shadow_special/2026-11.jsonl` ができ、その日の行があるか(phase188。無ければ `pin_guard.py check` と build_site のログ)。
- **11/7(土) phase185 の試し**(JV-Link 0B31 と JRA 公式のページ、設計 `reports/phase185_rt_odds_probe_design.md` v1.2・判定は 6.1): 朝に `scripts/phase185_rt_probe.py plan --date 2026-11-07` → ユーザーの承認 → `stage0`(08:15〜10:45、両方の側)→ `run`(12:15〜13:45 の 2 レース、背景で)→ `report` → 台帳 6 章に 1 行。lock・backfill が残っていれば 0B31 だけ呼ばない。「あり」なら全レースを記録し、10〜20 件見て傾向があれば取り入れる(検定なし、設計 7 章)。
- 11/21〜 調教 `trial_report.py`(確認の後)→ phase76。11/28〜 A1 の判定 `confirm_report.py --judge` → phase80 の中央の値・phase89。
- 12/28〜 v4 look 1(先に台帳)。12/29〜 `track_bias_check --forward`。2027-01 中旬の見込み phase183 look(2,000 に届いた後)。
- 2027-01-15〜 H028・H029。2027-03 α(issue #47)・3/31〜 段 B・phase95。2027-04 v3 Forward・危険度 1 本の相談。2027-05-07〜 H003・H009b は `forward_guard.py` 経由。

## 4. 触ってはいけない物

- `reports/model_freeze.json` の main・display 区分のコードと config(ハッシュが変わると predict が止まる)、`src/keiba_ai/cli.py`。
- 取り置き 中央 2026-01〜09・地方 2026-07〜09(過去走として読むだけ。research_policy 14.7)。事前登録・台帳・oos_ledger の既存の行(追記のみ)。
- 固定の対象の一覧は `uv run python scripts/pin_guard.py check`。フックを `KEIBA_PIN_OK=パス` で通すのは、ユーザーの明示の承認のときだけ。
- 登録の固定の対象: `reports/` の `v3_forward_registration.json`・`nar_v4_registration.json`・`h106_registration.json`・`h113_registration.json`・`phase163_logs/registration.json`・`phase183_logs/registration.json`(と `scripts/site_place_trial.py`・`nar_place_trial.py`)、phase95・96・78 段 B・H003・H009b のハッシュ。

## 5. 進行中・相談待ち

- 11/01 の 4 件は済み: STATUS の整理、phase175 シミュレーションの 3角→4角(π 0.85)、phase177 買う形から R≥2 を引く(差は確認できない)、phase176 段 4「向き」の行。175・176 は次の build_site から出る。
- phase176 の向く馬は閾値を外し上位 2 頭をいつも値つきで出す(11/01 ユーザーの決定)。T3 の基準 `config/predict_modules.json` は 11/01 に parser の直しに合わせて作り直した(今朝の記録で一致を確かめる)。
- 灰色の棚の残りは 11/01 に済み: 4 章の食い違い 2 件を直した、c は phase178「人気ほど走らない(転入)」の札(地方、次の build_site から)。
- phase180(11/01): 中央の発走前のレースに展開の見込み(ハナ〜シミュレーション)が出ていなかったのを直した(予想と出馬表の事実から)。展開の欄の説明は「数字の見方」に畳み、危ない人気馬は馬ごとに 1 行。
- phase181 は 11/02 に済み(報告 `reports/phase181_report.md`): 帯の回収率は最高 83% で控除を越える帯は無い・日付の点検は実害なし。
- phase179 万馬券の見込み(万馬券見つける君、表示だけ)は 11/01 に実装、同日に表示名「高配当期待」・3連複 1 万円以上の見込みの大・中・小だけに。レース詳細のサマリと直前の画面の節、次の build_site から(出たかを確かめる)。「前走 持ったまま」の表示は 11/01 に外した。

- **phase189**(11/03、設計 `reports/phase189_nar_jockey_tag_design.md`): 地方のレース詳細の馬の行に騎手の札「人気以上に来る/人気ほど来ない騎手(この場)」。次の build_site から(出たかを grep で確かめる)。**札の種類は 12 で上限**(足すときは外す札を先に決める)。

- **phase188**(11/03、設計 `reports/phase188_pin_guard_design.md`): git は改行を変換しない(`* -text`)。コミット前に `scripts/pin_guard.py staged`(`.githooks`)が固定と合わなくなる変更を止める。live_launcher は毎日 `check`。平場の影(phase107)は 10/31〜11/03 が 0 件(補わない、台帳 5 章)。11/03 に 3 行を戻した。本物の build の経路で 11/01 を一時フォルダへ書く試しは 22R 書けた。

- **phase186 自動購入**(11/02、旧「購入の自動化はしない」は撤廃、設計 `reports/phase186_ipat_buy_design.md`): `scripts/ipat_buy.py`(IPATGO。既定は買わない・その日の arm で本番・上限・不明で STOP)。ユーザーが IPATGOX を入れる → `check` → `stat --ask` → 単勝 100 円を 1 回 → `history`。戦略はまだつながない(phase185 7 章の後)。**phase187**(11/02、設計 `reports/phase187_ipat_direct_design.md`): IPATGO を使わず即PAT と直接通信する送り手を作る。段 1 = ユーザーが受付時間中に通信を記録(HAR)→ `ipat_har_redact.py` で番号を消す → 段 2 で Claude が読む。

## 6. 作業の種類ごとに読む文書

| 作業 | 読む物 |
|---|---|
| 予想を出す・運用する | `使い方.md`、`OPERATIONS_LIVE.md` |
| 予想の出力・買い目・見送りを変える | `docs/prompt_spec.md`、該当の設計書の決定の節 |
| 研究を始める | `research_policy.md` 0章・15章、`hypothesis_status.md`、必要なら台帳と `oos_ledger.md` |
| データ取得 | `docs/scraping_design.md`、オッズは phase48 の 1〜6 章、地方は phase14 |
| 予想サイト | `scripts/build_site.py` の該当関数、phase20 |
| 経緯・過去の結果 | `reports/README.md` → その phase の設計書。旧 STATUS は `reports/status_archive.md` |
