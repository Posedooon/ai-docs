# phase290 の経緯と確かめの記録

設計は `phase290_weather_fix_design.md`。ここは確かめた事実と実装の記録だけ。

## 11/15 の確かめ(読むだけ。取り置き 2026-01〜09 は読んでいない)

- keiba.db と keiba_jv.db の中央の天候: 2023〜2025 の 7,773 レース・2026-10-03〜10-18 の 228 レースは全部一致。2026-10-24〜11-08 は 192 レース中 73 が違う(11/15 夜の調べの 117/190 と同じ向き)。11/14・15 の 72 レースは keiba_jv.db にまだ無い。
- keiba.db の races の日付は全行 YYYY-MM-DD、track_code は全行 2 桁。journal_mode は keiba.db・keiba_jv.db とも delete(WAL でない)。
- 00:30 の書き手: 一括処理は 10/25〜11/15 の 7 回とも 17:30〜17:58 に終わった。取り戻しは 22〜23 時に始まる。launcher の 00:00〜07:30 の子はばんえいの通過順位の取得だけで、D の banei_db.db と keiba_nar.db(読むだけ)しか開かない。パドック・調教の取得・通知・夜の点検・地方の天候は keiba.db を開かない。月 21:00 の取り込みは次の決まった取得(23:30)の 15 分前までに終わる。
- 天候の読み手: 列名で parser・replay・storage・jvdata・phase197_parity・jvhist・hist_recheck(列の一覧)・weather_live。`SELECT *` は storage.get_race(天候の鍵を読む所は上だけ)・phase197_parity・nar_bias_check(地方の DB)。行ごとのハッシュは train_v3 の指紋(〜2026-09-27)・T3 の朝の写し(記録だけ、比べない)・nar_bias_check(地方)・phase153 K2 と graded の digest(天候の列なし)・yosou3 の指紋(race_id だけ)。
- 画面の出どころ: write_replay(keiba.db から)を呼ぶのは手の命令 `cli replay` だけ。サイトの再生は jra_live の write_replay(予想の時点の出馬表の値)。中央の予想ページ(10/24 から 254 枚)の天候は 10/24・25 が出馬表の値、10/31 からは全部空(理由は確かめていない。結果ページがアイコンになった時期と同じ。画面の天候は phase288 が 11/21 から出す予定)。
- テスト 5 本は、道具をわざと壊すと落ちることを確かめた(下限を下げる・読み直しを外す・NULL を値に入れる・記録を書かない・lock を見ない)。全体のテスト 3,105 本が通る(20:52)。
