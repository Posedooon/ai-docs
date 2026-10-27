# 研究・判定スクリプトの監査(統計の実装と設計の穴)

- 日付: 2026-10-27。読んだだけ(実行なし・変更なし)。
- 対象: 指示の 37 本 + 呼び先(horse_aptitude / market_lore_check / undervalued_factors / m003_group_compare / v3_features / v3_final / train_v3 / track_bias_live / h009_escape_pressure / h011_class_change / phase83_lore_explore / phase97 / phase87 / nar_bias_check / jockey_lore / hist_recheck / fade_check / nar_v4 / train_nar_market / train_nar / nar_model / tracking / train_v2 / probabilities / calibration / backtest / backtest_bets / bias / eval_* / payouts / nar_beyond_market / phase109_c2_overlap)。
- 確信度の言葉: **確認** = コードを読んでそう動くと確かめた / **疑い** = 構造からそう読めるが、値の大きさは計算していない。
- 全体の印象: 開催日ブロックのブートストラップ、1 回だけの守り、期間の読み込みの制限は、ほぼ全部のスクリプトで守られている。致命的な未来の情報の混入は見つからなかった。穴は「市場の見込みの作り方の不統一」と「Forward の設計と実装の食い違い」に集中している。

---

## A. 重大(結論・判定が変わりうる)

### A1. 地方 v4 の Forward: 「確定オッズの形」で学んだ補正を発走前オッズに当てる。しかも v4 の中身は市場の形だけ
- 場所: `config/nar_v4_model.json`(groups = ["G4","G7"])、`src/keiba_ai/nar_v4.py:63-81`(G4 = log q × エントロピー・1〜2 番人気の log オッズ差、G7 = 隣の馬番の q の和・隣に 1 番人気)、`scripts/nar_v4_explore.py:243-245`(確定オッズで当てはめ直し)、`scripts/nar_v4_forward.py:169-174, 232-238, 246-251`(発走 35〜15 分前の出馬表のオッズで予測)。
- 何が: 前進選択で残った群は G4・G7 だけで、どちらも「オッズの並び」の関数。v4 は新しい情報ではなく、確定オッズの穴バイアス・形の再校正。Forward では入力が発走前オッズに変わるので、D = M0 − v4 は「確定オッズで学んだ再校正が発走前オッズにも効くか」を測る量になる。
- なぜ問題か: 発走前オッズは確定より平らで(エントロピーが高く)、控除率・穴バイアスの大きさも違う。G4 の係数はその分布の違いをまたいで当てはまる保証が無い。VALID_B(確定オッズ)で見積もった検出力は楽観。採用=影に昇格の意味も「市場の再校正が発走前に効く」であって「市場に無い情報」ではない。
- 確信度: 定義は確認。向き・大きさは疑い。
- 直し方: 登録は変えない。(1) 設計書と台帳に「v4 の群は市場の形だけ」を明記し、2027-04 の判断の読み方を先に書く。(2) look の副指標 `D_final_odds(参考)`(`nar_v4_forward.py:429-430, 435`)は既にあるので、「主(発走前)と参考(確定)の D の差」を「分布のずれの大きさ」として報告する決まりを足す。(3) 次の世代(中央の市場土台の影、2027-04)では、学習から発走前オッズ(T3 の記録)で行う。

### A2. 地方 v4 の Forward: 1 回でも「除外 > 20%」なら次の look に進めず Forward 全体が終わる
- 場所: `scripts/nar_v4_forward.py:393`(decision = "判定しない(除外 > 上限)")、`:351-356`(次の look は前の decision が "続ける" でないと止まる)。
- 何が: 除外は no_post_time(nar_predictions の行が無い = live_launcher が動いていない日)・no_snapshot_in_window・odds_missing で数える。launcher の停止が数週間あれば look 1 で除外率が 20% を超え、"判定しない" が書かれ、look 2・3 は「look 1 で終わっている」で止まる。
- 確信度: 確認。
- 直し方: "判定しない(除外 > 上限)" を "続ける" と同じ扱いにして次の look へ進めるか、除外の分母を「結果のあるレース」に限る。登録の対象のコードなので、設計の変更としてユーザーの承認と台帳の行が要る。今は `counts` で月 1 回の除外率の監視を続け、20% に近づいたら先に相談する。

### A3. A1 の判定(confirm_report)は「途中経過を 3 週見た後に固定した基準」で、区間はレース単位
- 場所: `scripts/confirm_report.py:4-8, 25-28, 113-147`、`src/keiba_ai/tracking.py:200-216`。
- 何が: weekly は 10/03 から毎週、本命 − 1 番人気の差と 95% 区間を出してきた。判定の形(修正 2: 合格 L > 0 / 逆向き U < 0 / 件数 300)は 10/26 にコミット。主の判定は全期間で、10/26 以降だけの版は「参考」。主の区間はレース単位の正規近似(`tracking.py:203`)で、開催日ブロック(`:205-216`、2,000 回)は参考。
- なぜ問題か: (a) 判定の基準を途中経過を見た後に決めたので、事前登録の守りが弱い(自分で「参考」版を作って緩和はしている)。(b) 同じ日のレースは馬場・偏りで相関するので、レース単位の区間は狭い方向にずれる。境界に近いとき(差 ≈ 0)、主と参考で「合格 / 判定できない」が食い違う可能性がある。
- 確信度: 確認。
- 直し方: 11/28 の前に台帳へ「主の区間と開催日ブロックの区間が判定で食い違えば『判定できない』とする」「基準の固定は 10/26、途中経過を見た後」を 1 行で追記する(コードは変えない。判定文の読み方の固定)。

### A4. 配当特化 E1(H089、P-終了)は分母の q が未校正で、穴バイアスの分だけ「ずれた帯の回収率が低い」が構成上の必然になっている
- 場所: `scripts/phase116_payout_explore.py:329-358`(win_ratio = p_win ÷ q、q = `x.q` = 1/オッズの正規化。top3_ratio は校正済み exp3)、`scripts/horse_aptitude.py:210-241`(q は生、exp3・expw はロジスティック校正済み)。
- 何が: 勝ちの帯だけ生の q を使い、3着内の帯は校正済み exp3 を使う。p/q が大きい帯は q が小さい馬(穴)に偏り、穴バイアス(複勝回収率 1〜3 番人気 > 8 番人気以下、H095 で記述済み)の分だけ回収率が低く出る。by_pop の内訳はあるが、帯 × 人気帯の層別の差は出していない。
- なぜ問題か: 「モデル ÷ 市場のずれた所に馬券上の価値は無い」(P-終了)は、交絡のある構成から出た結論。目指す形(市場土台で割安を示す)の根拠に関わる。
- 確信度: 構成は確認。結論が変わるかは疑い。
- 直し方: 分母を expw(校正済み)にそろえ、帯 × 人気帯で層別した回収率の差(対照 = 同じ人気帯の全馬)を出す。1 回の再探索(α なし、記述)で済む。H089 の台帳の行に「構成上の交絡があり判定していない」と追記する。

### A5. 隣の組(H060・H061・H064・H065・H094)の期待が生の q の Harville(λ = 1)で、校正済みの物差しと違う
- 場所: `scripts/phase92_adjacent_pairs.py:42-56, 91`、`scripts/phase118_pricing_explore.py:52-78, 148`(q = `x.q`、λ・ロジスティック補正なし)。比べる: `scripts/market_lore_check.py:174-189`(H6 は λ2・λ3 つき)、`scripts/horse_aptitude.py:220-240`。
- 何が: 2 頭・3 頭の組の期待を生の q の Harville で作る。Harville(λ=1)は人気馬の 2・3 着を過大、穴馬を過小に見積もり、ずれの大きさは頭数で変わる。
- なぜ問題か: 「帯でそろえた 隣 − far」は、帯の中の構成(頭数・人気の組合せ)が隣と far で同じときだけ中立。far の組の数は頭数の 2 乗で増えるので多頭数レースに偏り、隣は頭数に比例。帯の中で頭数の構成が違い、校正のずれが「隣の超過」に混ざる。H060・H061 は前向きの候補なので、定義を固定する前に直したい。
- 確信度: 構造は確認。混入の大きさは疑い(phase118 の HEAD_BANDS で頭数は層にできる)。
- 直し方: 期待を `compute_finish_probabilities(q, lam2, lam3)` の triple(phase37 の λ)で作り、帯に頭数の帯を掛ける。phase92 の結果を同じ行で再計算して向きが変わらないことを記述で確かめる(α なし)。

### A6. 地方 v4 の「見切り(拘束しない)」が実装では拘束している
- 場所: `scripts/nar_v4_forward.py:13, 53`(設計の文言)、`:277-284`(decide)、`:351-356`(前の look が "続ける" でないと止まる)。
- 何が: 見切り(点推定 ≤ 0 または条件付き検出力 < 20%)の look のあと、次の look は走れない。非拘束なら続行して最後に α を使う約束のはず。
- なぜ問題か: 型 I の誤りは増えない(保守的)が、「最後の確認で残りの α を全部使う」が起きず、見切り後の反転を見られない。設計書と実装の食い違いは、2027-04 の判断で揉める。
- 確信度: 確認。
- 直し方: どちらかに合わせる。実装を変えないなら設計書の「拘束しない」を「拘束する」に直す(登録の対象外の文書)。

---

## B. 中(判定は変わらないが、報告や次の設計に効く)

### B1. H003・H009b の Forward に「台帳の開始の行」「HEAD の dirty」の守りが無く、コードのハッシュも照合しない
- 場所: `scripts/h003_forward.py:161-185`(started.json と code_sha256 の記録はある。台帳の行・dirty の確認なし。`CODE_FILES` は書くだけで固定の値と比べない)、`scripts/h009b_forward.py:172-202`(同じ。モデルのハッシュだけ照合)。比べる: `scripts/v3_forward.py:412-421, 503-505`、`scripts/nar_v4_forward.py:345-361`、`scripts/h014_t6_forward.py:82-103, 313-326`。
- 直し方: `--forward` の前に oos_ledger の開始の行を要求し、`code_hashes()` を oos_ledger に記した値と照合する(h014 の `ledger_marks` と同じ形)。コードの変更は判定の前(2027-05)に 1 回、設計の変更として。

### B2. v3 の Forward は 2027-04 まで H1 の被覆率を確かめる口が無い
- 場所: `scripts/v3_forward.py:412-414`(counts も期間の終わりの後だけ)、`:54-55`(除外 > 20% で判定しない)。
- 何が: H1 は jra_live の auto の行に依存する。停止が重なると h1_no_row が増え、4 月に初めて「判定できない」が分かる。
- 直し方: コードは触らず、`reports/phase104_odds_digest.jsonl` の各日の n_rows(記録の行数)を月 1 回読んで、開催日あたりの行数が落ちていないかだけ見る(成績は含まない)。

### B3. 検出力の「効果を半分」は選択効果の補正として根拠が薄い
- 場所: `scripts/h036_jockey_market_excess.py:495-499`、`scripts/phase109_c2_overlap.py:54-68`、`scripts/nar_v4_explore.py:138-146`、`scripts/h016_prev_bias.py:352-360`。
- 何が: 開発で P-待機 になった候補は、約 100 本の仮説から結果を見て残した物。半分に割り引くのは研究方針の決め(2 章)だが、台帳の H001〜H100 の効果量の分布(ほぼ帰無)から縮める方が整合する。
- 直し方: 2027-03 の α の配分の前に、台帳の主の効果量と区間を集めて経験ベイズの縮小(τ² の推定)を 1 回記述として出す。配分の優先順位の材料にする(判定の基準は変えない)。

### B4. 市場の見込みの作り方が 4 系統ある(対応表 D-1)
- 校正の有無・λ の有無・分母(確定か発走前か)が探索ごとに違う。同じ「超過 3着内」でも物差しが違うので、台帳の pt を横に並べて比べると誤る。
- 直し方: 台帳の各行に「物差しの系統(D-1 の記号)」を 1 列足す。新しい探索は ha.market(校正済み)か M0(スプライン)のどちらかに限る。

### B5. 開発期間の「普段の差」が未来の日を含む(track_bias_check の dev)
- 場所: `scripts/track_bias_check.py:73-88`(leave-one-day-out = その日を除いた全期間)。Forward は `:479-511` で前日までの過去だけ(正しい)。
- 影響: dev の γ(0.104)と Forward の γ は定義が少し違う。「逆向き」の判定(`:348`)は dev の 0.104 を上限の比較に使うので、Forward の γ が定義の違いで小さく出ると「逆向き」に寄る。確信度: 疑い(大きさは不明)。
- 直し方: Forward の報告で、過去だけの定義で作り直した dev の γ(`track_bias_live.run_build_config` の値、2021〜2025)を並べて読む。判定の規則は変えない。

### B6. phase86 H048 の差の差は 2 群の相関を無視した正規近似
- 場所: `scripts/phase86_formation_market.py:69-77`(did)。phase88 は `joint_did`(`:86-96`)を主にしていて正しい。
- 影響: 重・不良と良はほぼ別のレースなので小さい。H048 は記録だけなので放置でよい。

### B7. 1 番人気・人気の同点の扱いと、DB の人気とオッズ順の混在(対応表 D-2)
- `jockey_lore.py:167`(`pop or pop_by_odds`)は DB の人気が欠けたときだけオッズ順。`h036` は DB の人気、`phase116`・`nar_v4` はオッズ順(同点は馬番)。`market_lore_check`・`phase83` は同点を同じ順位(1 + 小さい数)。1〜3 番人気の境目の馬が分析ごとに入れ替わる。
- 直し方: 共通の `pop_ranks`(phase116 のもの)に寄せる。既存の結果は変えない。

### B8. src の採用判定(phase5〜7)はレース単位の iid ブートストラップ
- 場所: `src/keiba_ai/eval_speed_figure.py:73-76`、`eval_pace.py:133-136`、`eval_ranking.py:71-73`、`eval_expansion.py:77-78`。
- 影響: 区間は狭い方向。凍結済みの過去の決定なので直さない。凍結の解除のときに、同じ量を開催日ブロックで出し直して読む。

---

## C. 軽微(記録・言葉の整理)

- C1. `scripts/h014_t6_forward.py:203-204`、`scripts/h011_class_change.py:194`: 層が空の反復(NaN)を落とす → 区間がわずかに狭い。層の数を減らすか、NaN を 0 の寄与として残す。
- C2. `scripts/nar_v4_forward.py:131`: 登録の開始日に「今日」を許す(方針は登録の日より後の最初の開催日)。実際の登録は 10/26 → 10/28 なので影響なし。
- C3. `scripts/nar_v4_forward.py:177-196`: 出馬表の行に残る馬が後で取消になると finish = DNF のまま確率に入る(M0・v4 とも同じ扱いなので D は公平)。件数を reasons に出すと良い。
- C4. `scripts/horse_aptitude.py:431-432`、`scripts/market_lore_check.py:269-275`: mde は iid の標準誤差(参考値)。報告では「目安」と書く。
- C5. `src/keiba_ai/tracking.py:176-180`: 本命の率は全レース、1 番人気の率は対の取れたレースで割る(母集団が 1〜2 レース違いうる)。
- C6. `scripts/v3_forward.py:170-186`: H1 は「発走 5 分前より前の最後の auto の行」で、実際は約 65 分前(phase78 の注記)。T3 の 10 分前と違うことを判定文に書く。
- C7. `scripts/phase78_stage_b.py:234`: A の列を 2 番人気以下に限る(`* (pops >= 2)`)。設計どおりだが、1 番人気の行は A = 0 として学習に入る(除外ではない)。
- C8. `scripts/jockey_lore.py:167`: `pop or pop_by_odds` の混在(B7)。
- C9. `scripts/nar_v4.py:51-60`: G3 の頭数 n は出馬表の馬数(後の取消を含む)。G3 は選ばれていないので今は影響なし。
- C10. `src/keiba_ai/probabilities.py:148-149` と `src/keiba_ai/nar_model.py:470`: λ の範囲が中央 (0.2, 1.5)、地方 (0.2, 3.0)。端に当たる判定(`train_nar.py:341`)は地方だけ。
- C11. `scripts/phase116_payout_explore.py:100-101`: R5 の向きの訂正(10/26)は explore.json に反映されていない(コードのコメントどおり)。phase121 は訂正後で再計算済み。台帳の H090 の行で explore.json の E2 を引くときは注意。

---

## D. 定義の食い違いの対応表

### D-1. 市場の見込み(超過の分母)
| 系統 | 作り方 | 使う所 |
|---|---|---|
| M-a 校正済み | 1/オッズ正規化 → Harville(λ2・λ3 推定)→ ロジスティック校正 → 合計 3(`horse_aptitude.market`)。中央は phase37 dev 固定、地方は 2023-10〜2025-06 で推定 | phase37〜121 の matched_diff 系(H003・H044・H045・H056・H069・H078〜H100)、track_bias、h003/h014 Forward |
| M-b 生の Harville | 1/オッズ正規化 → Harville λ=1(校正なし) | phase92・phase118(H060・H061・H064・H065・H094)、jockey_lore の h3(後で校正) |
| M-c スプライン | log q の制限つき 3 次スプライン + log q × 頭数(条件付きロジットで当てはめ) | M003・H016・H036・phase78・地方 M0・v4 |
| M-d 単純 q | 1/オッズ正規化そのまま | phase116 E1 の win_ratio、v3_final S-m、train_nar.market_probs、backtest の bias 層 |
| M-e 人気の帯の率 | 同じ人気の帯の 3着内率 | phase82・phase95・phase96・phase119(重賞) |

### D-2. 人気・1 番人気
| 定義 | 場所 |
|---|---|
| 1 + (自分よりオッズの小さい馬の数)。同点は同じ順位 | `market_lore_check.build_rows:245`、`phase83.make_rows:91`、`fade_check:74`、`phase95/96 pre_pop` |
| オッズ昇順、同点は馬番の小さい方 | `phase116.pop_ranks`、`phase118.pop_ranks`、`nar_v4.pop_ranks`、`v3_forward.popularity`、`tracking`(1 番人気) |
| DB の popularity(無ければオッズ順) | `jockey_lore:167`、`h036`、`phase80`、`phase114 load_jra` |
| 発走前(H1・auto)のオッズの順 | `v3_forward`、`phase78_stage_b`(約 65 分前)、`phase95/96`(auto/pre_race の最新) |

### D-3. 「前」
| 量 | 定義 | 場所 |
|---|---|---|
| 予想で前 F(H045・H056・M4) | 隊列の予想の順位が上位 1/3(k = round(n/3)、過去走のある馬の中) | `phase86.pos_group/race_formation`、`graded_special.front_set` |
| 逃げ候補(N3・R7・phase125) | adj_pos3 ≤ 0.25、3 頭以上 | `phase88.race_info`(MANY=3)、`pace.FRONT_THRESHOLD` |
| 前走で前 P(H069・C1・R1 の前走版) | 前走の 4 角の位置 (順位−1)/(n−1) ≤ 0.25 | `phase97.is_p`、`phase109.pos_band` |
| 前走逃げ勝ち(H003・L・R2・M2) | 前走の通過順の最初が 1 かつ 1 着、365 日以内。対照 = 前走 1 着の他の馬 | `market_lore_check.judge_h8:140-148`、`phase111.signals:93`、`phase116.lead_win`、`graded_special.prev_front_win` |
| 同(H011 の重なりの除外) | 最初の通過が 1 かつ 1 着(日数の制限なし) | `h011_class_change:163` |
| 逃げた(H009) | 最初の通過が 1。確率 p = (回数 + 2·p0)/(走数 + 2)、730 日・10 走 | `h009_escape_pressure:80-86, 137-142` |
| 前半で前(H018) | 通過が 4 つなら 2 番目、3 つなら 1 番目 ≤ 1/3 | `h016_prev_bias:74-86` |

### D-4. 隣の組・far
| 定義 | 場所 |
|---|---|
| 出走馬を馬番順に並べた「順位」の差 1(取消で詰まる)。far = 差 5 以上 | `phase92.pair_rows:97-101`、`phase118.combo_arrays:151-168`、`nar_display.apply_adjacent:122-125`(運用の ×1.10) |
| 馬番そのものの差 ≤ 2 | `market_lore_check.s_of`(H6 の S)、`nar_v4.g7_cols`(ADJ_GAP=2) |

### D-5. 休み明け・大敗・転入
| 量 | 定義 | 場所 |
|---|---|---|
| 休み明け | ≥ 90 日(対照 14〜60 日) | `phase114.j_rest`、`phase116 R4` |
| 休み明け(H004・H005) | ≥ 70 日(中 9 週) | `market_lore_check.REST_DAYS` |
| 休み明け 2 走目(F5) | 前々走との間 ≥ 90 日 | `undervalued_factors.judge` |
| 大敗(D1・R3) | 着差 ≥ 2.0 秒 × 距離/1600(対照 < 1.0 秒) | `phase110.loss_kind` |
| 前走の着順の帯(H011) | ≤5 / ≤9 / 10+ | `h011.fin_band` |
| 転入(H088・R5) | 中央の最後の走の人気 ≤ 5(k = 1〜3 走目) | `phase114.j_main`、`phase116.r_flags:101`(10/26 訂正) |

### D-6. 区間と片側
| 形 | 場所 |
|---|---|
| 開催日ブロック、分位点の両側 95%。片側 0.025 は L > 0 | v3・h014・v4(境界)・m003・h009・h036・phase83 系 |
| 開催日ブロック、両側 90%。片側 0.05 は L > 0 | H003・H009b・phase37 の確認・phase52 の準確認 |
| レース単位の正規近似(主)+ 開催日ブロック(参考) | `tracking.evaluate_predictions`(A1 判定) |
| レース単位の iid ブートストラップ | `eval_*`(phase5〜7)、`phase95/96_evaluate`、`ana_stage` |
| 日クラスタのサンドイッチ(正規近似) | `phase118.diff_se`(H095)、`h009.cluster_se`(検出力の模擬) |
| 十分位の境目 | 期間の exp3 の分位(スクリプト・地域ごと): phase83 系 / 固定 DEC_EDGES: h011・h014 / phase37 dev 固定: H003 Forward |

### D-7. 「読まない」期間の守り
| 守り | 場所 |
|---|---|
| 2026 を読まない(例外で止まる) | `market_lore_check.prepare:308-310`、`h009:231-232`、`h036.check_end`、`horse_aptitude.LOAD_END` |
| 期間で写す(db_window) | m003・h016・h036・phase78・phase80・H003・H009b・h014 |
| 地方: 2026-07-01 以降を読まない | `nar_bias_check.load:48-50`、`phase86.UNTIL`、`nar_v4_explore.UNTIL` |
| 運用のため 2026 も読む | `track_bias_live.history`(表示)、`v3_forward`・`nar_v4_forward`・`phase78_stage_b`(Forward の判定だけ) |

---

## E. 確認して問題が無かった点(短く)

- 未来の情報: `v3_features.pedigree_features`・`going_features`・`nar_v4.pedigree_map`・`h009.EscapeState`・`jockey_lore.load`・`nar_model.NarHistory` はどれも「日の終わりに足す」walk-forward。`h009b` の p0 は 2024-12-31 で凍結。`h003` の前走は `prev_run` で前日まで。`v3_forward` の H1 は発走 5 分前より前の行と指紋で縛る。
- 1 回だけの守り: v3(登録・段1・段2・retry 1 回・指紋の受け入れ)、v4(登録・verify・look の順・台帳の行・started)、h014(固定の値と台帳の印の照合・打ち切りの規則)、phase107・phase95・phase96(評価の印)、m003・h016・h036(counts → run のハッシュ照合)。迂回の引数は `--retry`(段2 が落ちた後 1 回)と `--accept-digest`(台帳の行が要る)だけ。
- Lan–DeMets(`nar_v4_forward.spend/boundaries/conditional_power`): 消費関数・再帰の密度・条件付き検出力の式はいずれも正しい。情報の割合は実際の件数 ÷ 7,500、最後は 1.0 に固定。
- 回収率: 払戻の単位 100 円、記録の無いレースは nan で除外(補わない)、同着は組ごとに足す(phase118)、取消は runners から外す(返還を数えない)、上位 1% を除いた感度(phase116・phase37)。
- 多重比較: 探索ごとに Holm/Bonferroni/BH の集合が設計書と一致(phase109 は 4 本、phase110 は 2 本、phase88 は 5 本、M003 は 9 本 Bonferroni)。主と副はコードで名前を分けている。
- 回帰の守り: `regression_snapshot.py` は predict の出力の完全一致。`freeze_models.py` は main/display の区分を履歴に残す。`m003.freeze_mismatches` は改行コードだけの違いを分けて数える。
