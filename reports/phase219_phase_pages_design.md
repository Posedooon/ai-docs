# phase219 設計: 開発の記録のページ(phase ごとのまとめをサイトに、v1、2026-11-06)

元: ユーザー「各 phase についてまとめた html ページを作成できないか。何度も phase について確認してトークンを使ってしまうことを避けたい。ホスティング・ポートはお任せ」。

## 1. 決定

- **置き場所は今の予想サイト**(`viz/site`、閲覧サーバー 127.0.0.1:8765 → Funnel でスマホからも)。新しいサーバー・ポートは作らない(会話から起こした常駐はアプリの更新で止まる、OPERATIONS_LIVE 2 章)。
- **元は `reports/README.md` の表**(phase ごとの題名・状態・結論)と `reports/phase*_*.md`(設計・報告・history)。表に無い phase(ファイルだけある物)も番号で集めて「README の表に無い」と示す(黙って欠けない)。
- ページ: `phases.html`(一覧。新しい順、文字で絞る箱、各文書へのリンク)と `phases/<ファイル名>.html`(各文書の Markdown を HTML にした物。先頭に表の結論と同じ phase の他の文書)。
- Markdown の描画は自前の最小限(`scripts/site_phases.py`。見出し・箇条書き・表・コード・太字・リンク)。外部の依存は足さない。文書の中の `reports/…md` の字句は、描画した文書があればリンクにする。
- 生成は `build_site.build()` の中(mybets の後)。phase216 の `write_page` を通すので、変わらないページはハードリンクで書かない。読めない・壊れた文書があっても 1 本だけ案内にして全体は止めない。
- ナビ: 上のタブに「記録」(`phases.html`)。下ナビ(スマホ)は 7 つで足さない(ホームの下の案内から入る)。
- 凍結・登録・台帳・DB・外部アクセスには触れないので reviewer は省く(CLAUDE.md)。

## 2. ファイル

- 新規 `scripts/site_phases.py`、`tests/test_site_phases.py`、この設計書。
- 変更 `scripts/build_site.py`(import・CSS・NAV_ITEMS・build の 3 行)、`reports/README.md`(表に無かった 201・212・215〜219 の行)、`STATUS.md` 6 章の 1 行。

## 3. 検証

- テスト: README の表の読み取り(範囲 `56〜58`・`81・82`・`3a` の行、`\|` を含む行)、Markdown の描画(見出し・入れ子の箇条書き・表・コード・太字・リンク・`reports/…md` の字句のリンク)、tmp への書き出し(`phases.html` と各文書、表に無い phase の行)。
- 実データ: `uv run python scripts/build_site.py` を 1 回 → `http://127.0.0.1:8765/phases.html` をブラウザで見る(絞り込み・文書のページ・ヘッダーのリンクが `phases/` の下からも効くか)。
