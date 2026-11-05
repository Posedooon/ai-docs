"""開発の記録のページ(phase219、scripts/site_phases.py)のテスト。README の表の読み取り・Markdown の描画・書き出し。"""

from pathlib import Path

import site_phases as sp

README = """# 索引

| フェーズ | ファイル | 題名 | 状態・結論 |
|---|---|---|---|
| 3a | archive/phase3_report.md | オッズ | 完了 |
| 56〜58 | archive/phase56_* | ローダー | 採用 |
| 81・82 | phase81_x_design.md / phase82_y_design.md | 重賞 | 取得完了 |
| 205 | phase205_k1_look_side_design.md | 勘の副 | B1 = M0* + λ\\* の形(a \\| b) |

## その他
| ファイル | 中身 |
|---|---|
| x.md | y |
"""


def test_parse_readme_rows_and_ranges():
    rows = sp.parse_readme(README)
    assert [r["phase"] for r in rows] == ["3a", "56〜58", "81・82", "205"]
    assert rows[0]["nums"] == [3] and rows[1]["nums"] == [56, 57, 58] and rows[2]["nums"] == [81, 82]
    assert rows[3]["status"] == "B1 = M0* + λ\\* の形(a \\| b)"  # `\\|` で切れない
    assert sp.phase_numbers("164・165") == [164, 165]


def test_md_to_html_blocks_and_inline():
    md = ("# 題\n\n本文 **太い** と `code` と [link](https://x.example/a?b=1&c=2)\n\n"
          "- 1 つ目\n  - 入れ子\n- 2 つ目\n  続きの行\n\n1. 番号\n2. 番号 2\n\n"
          "| a | b |\n|---|---|\n| 1 | `reports/phase1_x_design.md` |\n\n```\nx < y\n```\n\n> 引用\n\n---\n")
    html = sp.md_to_html(md, {"phase1_x_design.md": "phases/phase1_x_design.html"})
    assert "<h1>題</h1>" in html and "<strong>太い</strong>" in html and "<code>code</code>" in html
    assert "<a href='https://x.example/a?b=1&amp;c=2' target='_blank' rel='noopener'>link</a>" in html
    assert "<ul>\n<li>1 つ目</li>\n<ul>\n<li>入れ子</li>\n</ul>\n<li>2 つ目 続きの行</li>\n</ul>" in html
    assert "<ol>\n<li>番号</li>\n<li>番号 2</li>\n</ol>" in html
    assert "<th>a</th><th>b</th>" in html and "<a href='phases/phase1_x_design.html'><code>reports/phase1_x_design.md</code></a>" in html
    assert "<pre><code>x &lt; y</code></pre>" in html and "<blockquote>" in html and "<hr>" in html


def test_inline_escapes_and_unknown_links():
    out = sp.inline("λ\\* と <b> と [設計](reports/none.md) と `M0*`", {})
    assert "λ* と &lt;b&gt; と 設計 と <code>M0*</code>" == out


def _fake_reports(tmp_path: Path) -> Path:
    rep = tmp_path / "reports"
    (rep / "archive").mkdir(parents=True)
    (rep / "README.md").write_text(README, encoding="utf-8")
    (rep / "phase81_x_design.md").write_text("# phase81 設計: 重賞\n\n- 決定 1。`reports/phase82_y_design.md` 2 章\n", encoding="utf-8")
    (rep / "phase82_y_design.md").write_text("# phase82 設計: 取得\n\n本文\n", encoding="utf-8")
    (rep / "phase205_k1_look_side_design.md").write_text("# phase205\n\n| a |\n|---|\n| 1 |\n", encoding="utf-8")
    (rep / "phase300_new_design.md").write_text("# phase300 設計: 表に無い物\n\n本文\n", encoding="utf-8")
    (rep / "phase300_report.md").write_text("# phase300 報告\n", encoding="utf-8")
    (rep / "archive" / "phase3_report.md").write_text("# phase3 報告\n", encoding="utf-8")
    (rep / "phase1_logs").mkdir()
    return rep


def test_build_rows_links_docs_and_untabled(tmp_path):
    rep = _fake_reports(tmp_path)
    docs = sp.collect_docs(rep)
    assert docs[300] == ["phase300_new_design.md", "phase300_report.md"] and docs[3] == ["archive/phase3_report.md"]
    rows = sp.build_rows((rep / "README.md").read_text(encoding="utf-8"), docs, rep)
    assert [r["phase"] for r in rows] == ["300", "205", "81・82", "56〜58", "3a"]  # 新しい順
    by = {r["phase"]: r for r in rows}
    assert by["81・82"]["files"] == ["phase81_x_design.md", "phase82_y_design.md"]
    assert by["300"]["untabled"] and by["300"]["title"] == "表に無い物" and by["3a"]["files"] == ["archive/phase3_report.md"]


def test_write_pages(tmp_path):
    rep = _fake_reports(tmp_path)
    out = tmp_path / "site"
    out.mkdir()
    pages = {}

    def page(title, body, freshness="", nav=None, active="home"):
        return f"<html><head><title>{title}</title></head><body data-active='{active}'>{body}</body></html>"

    def write_page(o, name, html):
        pages[name] = html
        (o / name).write_text(html, encoding="utf-8")
    st = sp.write(out, page, write_page, reports=rep)
    assert st == {"rows": 5, "docs": 6, "bad": 0, "untabled": 1}
    idx = pages["phases.html"]
    assert "data-active='phases'" in idx and "<td class='num'><a href='phases/phase300_new_design.html'>300</a></td>" in idx
    assert "README の表に無い" in idx and "ph-q" in idx
    doc = pages["phases/phase81_x_design.html"]
    assert doc.startswith("<html><head><base href='../'>")  # 下のフォルダからヘッダーの相対のリンクが効く
    assert "<a href='phases/phase82_y_design.html'><code>reports/phase82_y_design.md</code></a>" in doc
    assert "同じ phase の文書" in doc and "状態・結論: 取得完了" in doc
    assert (out / "phases" / "archive__phase3_report.html").is_file()
