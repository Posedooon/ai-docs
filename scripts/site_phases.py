"""開発の記録(phase ごとのまとめ)のページ(phase219)。

reports/README.md の表(phase・題名・状態・結論)を一覧 phases.html にし、各 phase の文書(reports/phase*_*.md、
archive/ の物も)を自前の最小限の Markdown の描画で phases/<名前>.html に置く。build_site.build() から呼ぶ。
外部の依存は無し。表に無い phase(ファイルだけある物)も番号で集めて「README の表に無い」と示す。
"""

from __future__ import annotations

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
README = REPORTS / "README.md"
DIR = "phases"  # 文書のページを置く下のフォルダ(viz/site/phases/)
INDEX = "phases.html"

CSS = """
.ph-tools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 12px}
.ph-tools input{flex:1 1 240px;min-width:0;padding:9px 12px;border-radius:9px;border:1px solid var(--line);background:#0e151c;color:inherit;font-size:14px}
.ph-table table{min-width:0}.ph-table th,.ph-table td{text-align:left;white-space:normal;vertical-align:top;font-size:12px}
.ph-table td.num{white-space:nowrap;font-weight:800}.ph-table td.docs{white-space:nowrap}.ph-table td.docs a{display:inline-block;margin:0 8px 2px 0}
.ph-table tr.untabled td{opacity:.8}
.md{font-size:13px;line-height:1.75;overflow-wrap:anywhere}.md h1{font-size:20px;margin:14px 0 10px}.md h2{font-size:17px;margin:22px 0 8px;padding-top:8px;border-top:1px solid #ffffff14}
.md h3{font-size:15px;margin:16px 0 6px}.md h4,.md h5,.md h6{font-size:13px;margin:12px 0 4px}
.md p{margin:6px 0}.md ul,.md ol{margin:4px 0 8px;padding-left:1.5em}.md li{margin:2px 0}
.md code{background:#ffffff12;padding:1px 5px;border-radius:5px;font-size:12px}.md pre{background:#0b1117;border:1px solid var(--line);border-radius:9px;padding:10px 12px;overflow:auto}
.md pre code{background:none;padding:0;font-size:12px}.md blockquote{margin:6px 0;padding:2px 12px;border-left:3px solid var(--line);color:var(--muted)}
.md .tablewrap{margin:8px 0}.md table{min-width:0}.md th,.md td{text-align:left;white-space:normal;vertical-align:top;padding:7px 10px;font-size:12px}
.md hr{border:0;border-top:1px solid var(--line);margin:14px 0}.md a{text-decoration:underline}
.ph-head .note{margin:4px 0 0}.ph-sib{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 0;font-size:12px}
@media(max-width:800px){.ph-table table,.ph-table tbody,.ph-table tr,.ph-table td{display:block}.ph-table thead{display:none}
.ph-table tr{padding:10px 0;border-bottom:1px solid #ffffff14}.ph-table td{border:0;padding:2px 0}.ph-table td.num{font-size:15px}.ph-table td.docs{white-space:normal}}
"""

_KIND = (("_design", "設計"), ("_report", "報告"), ("_history", "経緯"), ("_plan", "計画"), ("_draft", "下書き"),
         ("_review", "レビュー"), ("_spec", "仕様"), ("_analysis", "解析"))
_PHASE_RE = re.compile(r"^phase(\d+)([a-z]?)_")


def e(s) -> str:
    return html.escape(str(s), quote=True)


# ---------- README の表 ----------

def _split_row(line: str) -> list[str]:
    """`|` で区切る(`\\|` は区切らない)。両端の空のセルを落とす。"""
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", line)]
    if cells and cells[0] == "":
        cells = cells[1:]
    if cells and cells[-1] == "":
        cells = cells[:-1]
    return cells


def phase_numbers(cell: str) -> list[int]:
    """表の「フェーズ」のセルから番号を全部: `56〜58` → 56,57,58、`81・82` → 81,82、`3a` → 3。"""
    cell = cell.strip()
    m = re.fullmatch(r"(\d+)\s*[〜~\-–]\s*(\d+)", cell)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return list(range(a, b + 1)) if a <= b else [a]
    return [int(x) for x in re.findall(r"\d+", cell)]


def parse_readme(text: str) -> list[dict]:
    """「| フェーズ |」で始まる表の行を読む。{phase, nums, files_text, title, status}。"""
    rows, in_table = [], False
    for line in text.splitlines():
        s = line.strip()
        if not in_table:
            if s.startswith("|") and _split_row(s)[:1] == ["フェーズ"]:
                in_table = True
            continue
        if not s.startswith("|"):
            if s == "" or s.startswith("#"):
                break
            continue
        cells = _split_row(s)
        if len(cells) < 4 or set(cells[0]) <= set("-: "):
            continue
        nums = phase_numbers(cells[0])
        if not nums:
            continue
        rows.append({"phase": cells[0], "nums": nums, "files_text": cells[1], "title": cells[2], "status": cells[3]})
    return rows


# ---------- 文書の集め ----------

def doc_kind(name: str) -> str:
    stem = name.rsplit("/", 1)[-1].removesuffix(".md")
    for suf, label in _KIND:
        if stem.endswith(suf):
            return label
    return "文書"


def _kind_order(name: str) -> tuple:
    labels = [k for _, k in _KIND]
    k = doc_kind(name)
    return (name.startswith("archive/"), labels.index(k) if k in labels else len(labels), name)


def collect_docs(reports: Path = REPORTS) -> dict[int, list[str]]:
    """reports/ と reports/archive/ の phaseNN_*.md を番号ごとに(相対の名前、設計 → 報告 → 経緯 → … の順、archive は後)。"""
    out: dict[int, list[str]] = {}
    for sub in ("", "archive"):
        d = reports / sub if sub else reports
        if not d.is_dir():
            continue
        for p in sorted(d.glob("phase*.md")):
            m = _PHASE_RE.match(p.name)
            if not m:
                continue
            out.setdefault(int(m.group(1)), []).append(f"{sub}/{p.name}" if sub else p.name)
    return {k: sorted(v, key=_kind_order) for k, v in out.items()}


def page_name(rel: str) -> str:
    """文書の相対の名前 → ページのファイル名(archive/ は `archive__`)。"""
    return rel.replace("/", "__").removesuffix(".md") + ".html"


def first_heading(path: Path) -> str:
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.startswith("# "):
                    return line[2:].strip()
    except OSError:
        pass
    return path.name


def build_rows(readme_text: str, docs: dict[int, list[str]], reports: Path = REPORTS) -> list[dict]:
    """表の行に番号ごとの文書を結び、表に無い番号の文書は行を作って足す。新しい番号が先。"""
    rows = parse_readme(readme_text)
    seen: set[int] = set()
    for r in rows:
        files: list[str] = []
        for n in r["nums"]:
            files += [f for f in docs.get(n, []) if f not in files]
            seen.add(n)
        r["files"] = files
        r["untabled"] = False
        r["key"] = (max(r["nums"]), r["phase"])
    for n, files in docs.items():
        if n in seen:
            continue
        title = first_heading(reports / files[0])
        title = re.sub(r"^phase\d+[a-z]?\s*(設計|報告|history|経緯|計画)?[:：]\s*", "", title)
        rows.append({"phase": str(n), "nums": [n], "files_text": "", "title": title, "status": "README の表に無い(文書だけ)",
                     "files": files, "untabled": True, "key": (n, str(n))})
    rows.sort(key=lambda r: r["key"], reverse=True)
    return rows


# ---------- Markdown → HTML(最小限) ----------

_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_MD_PATH = re.compile(r"^(?:reports/)?((?:archive/)?[\w\-]+\.md)(?:\s+(\d[\d.]*)\s*章?)?$")


def _restore_code(text: str, codes: list[str], link_map: dict[str, str]) -> str:
    def rep(m):
        raw = codes[int(m.group(1))]
        mm = _MD_PATH.match(raw.strip())
        if mm and mm.group(1) in link_map:
            return f"<a href='{e(link_map[mm.group(1)])}'><code>{e(raw)}</code></a>"
        return f"<code>{e(raw)}</code>"
    return re.sub("\x00(\\d+)\x00", rep, text)


def inline(text: str, link_map: dict[str, str] | None = None) -> str:
    """行の中: コード → エスケープ → リンク → 太字 → `\\*` などの逃し。"""
    link_map = link_map or {}
    codes: list[str] = []

    def hold(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"
    text = _INLINE_CODE.sub(hold, text)
    text = e(text)

    def link(m):
        label, url = m.group(1), m.group(2)
        url = html.unescape(url)
        if url.startswith(("http://", "https://")):
            return f"<a href='{e(url)}' target='_blank' rel='noopener'>{label}</a>"
        mm = _MD_PATH.match(url.split("#", 1)[0])
        if mm and mm.group(1) in link_map:
            return f"<a href='{e(link_map[mm.group(1)])}'>{label}</a>"
        return label
    text = _LINK.sub(link, text)
    text = _BOLD.sub(r"<strong>\1</strong>", text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|])", r"\1", text)
    return _restore_code(text, codes, link_map)


_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_LIST = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_HR = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def md_to_html(text: str, link_map: dict[str, str] | None = None) -> str:
    lines = text.splitlines()
    out: list[str] = []
    i, n = 0, len(lines)
    para: list[str] = []

    def flush_para():
        if para:
            out.append(f"<p>{inline(' '.join(para), link_map)}</p>")
            para.clear()

    while i < n:
        line = lines[i]
        s = line.strip()
        if s.startswith("```"):
            flush_para()
            j = i + 1
            while j < n and not lines[j].strip().startswith("```"):
                j += 1
            out.append("<pre><code>" + e("\n".join(lines[i + 1:j])) + "</code></pre>")
            i = j + 1
            continue
        if s == "":
            flush_para()
            i += 1
            continue
        m = _HEAD.match(s)
        if m:
            flush_para()
            out.append(f"<h{len(m.group(1))}>{inline(m.group(2), link_map)}</h{len(m.group(1))}>")
            i += 1
            continue
        if _HR.match(s):
            flush_para()
            out.append("<hr>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < n and _TABLE_SEP.match(lines[i + 1]):
            flush_para()
            head = _split_row(s)
            j = i + 2
            body = []
            while j < n and lines[j].strip().startswith("|"):
                body.append(_split_row(lines[j].strip()))
                j += 1
            ths = "".join(f"<th>{inline(c, link_map)}</th>" for c in head)
            trs = "".join("<tr>" + "".join(f"<td>{inline(c, link_map)}</td>" for c in r) + "</tr>" for r in body)
            out.append(f"<div class='tablewrap'><table><tr>{ths}</tr>{trs}</table></div>")
            i = j
            continue
        if s.startswith(">"):
            flush_para()
            j, q = i, []
            while j < n and lines[j].strip().startswith(">"):
                q.append(lines[j].strip()[1:].removeprefix(" "))
                j += 1
            out.append("<blockquote>" + md_to_html("\n".join(q), link_map) + "</blockquote>")
            i = j
            continue
        m = _LIST.match(line)
        if m:
            flush_para()
            i = _list(lines, i, out, link_map)
            continue
        para.append(s)
        i += 1
    flush_para()
    return "\n".join(out)


def _list(lines: list[str], i: int, out: list[str], link_map) -> int:
    """箇条書き(入れ子は字下げで)。項目の続きの行(字下げした文)は同じ項目に足す。空行の後に項目が続けば同じ並びとして続ける。"""
    stack: list[tuple[int, str]] = []  # (字下げ, ul/ol)
    n = len(lines)
    item_open = False
    while i < n:
        line = lines[i]
        if line.strip() == "":
            j = i + 1
            while j < n and lines[j].strip() == "":
                j += 1
            if j < n and _LIST.match(lines[j]) and (len(lines[j]) - len(lines[j].lstrip())) >= (stack[0][0] if stack else 0):
                i = j
                continue
            break
        m = _LIST.match(line)
        if not m:
            indent = len(line) - len(line.lstrip())
            if stack and indent > stack[-1][0] and item_open and out[-1].endswith("</li>"):
                out[-1] = out[-1][:-5] + " " + inline(line.strip(), link_map) + "</li>"  # 続きの行
                i += 1
                continue
            break
        indent, marker, body = len(m.group(1)), m.group(2), m.group(3)
        tag = "ol" if marker[0].isdigit() else "ul"
        while stack and indent < stack[-1][0]:
            out.append(f"</{stack.pop()[1]}>")
        if not stack or indent > stack[-1][0]:
            stack.append((indent, tag))
            out.append(f"<{tag}>")
        elif stack[-1][1] != tag:
            out.append(f"</{stack.pop()[1]}>")
            stack.append((indent, tag))
            out.append(f"<{tag}>")
        out.append(f"<li>{inline(body, link_map)}</li>")
        item_open = True
        i += 1
    while stack:
        out.append(f"</{stack.pop()[1]}>")
    return i


# ---------- ページ ----------

_FILTER_JS = """<script>(function(){var q=document.getElementById('ph-q'),rows=[].slice.call(document.querySelectorAll('.ph-table tbody tr')),
c=document.getElementById('ph-count');function run(){var v=(q.value||'').toLowerCase().trim(),k=0;rows.forEach(function(r){
var hit=!v||r.textContent.toLowerCase().indexOf(v)>=0;r.style.display=hit?'':'none';if(hit)k++});if(c)c.textContent=k+' / '+rows.length}
q.addEventListener('input',run);try{var h=location.hash.replace('#q=','');if(h){q.value=decodeURIComponent(h)}}catch(e){}run()})()</script>"""


def _doc_links(files: list[str], link_map: dict[str, str], prefix: str = "") -> str:
    return "".join(f"<a href='{prefix}{e(link_map[f])}'>{e(doc_kind(f))}{'(archive)' if f.startswith('archive/') else ''}</a>"
                   for f in files if f in link_map)


def index_body(rows: list[dict], link_map: dict[str, str]) -> str:
    trs = []
    for r in rows:
        files = r["files"]
        first = next((f for f in files if f in link_map), None)
        num = f"<a href='{e(link_map[first])}'>{e(r['phase'])}</a>" if first else e(r["phase"])
        extra = f"<div class='note'>{inline(r['files_text'], link_map)}</div>" if r["files_text"] and not files else ""
        trs.append(f"<tr{' class=untabled' if r['untabled'] else ''}><td class='num'>{num}</td><td>{inline(r['title'], link_map)}</td>"
                   f"<td>{inline(r['status'], link_map)}{extra}</td><td class='docs'>{_doc_links(files, link_map)}</td></tr>")
    head = ("<div class='heading'><div><div class='eyebrow'>開発の記録</div><h1>phase の一覧</h1>"
            "<p class='sub'>reports/README.md の表と各 phase の設計書・報告。新しい順。番号・題名・結論の言葉(H106・K1 など)で絞れる</p></div></div>")
    tools = ("<div class='ph-tools'><input id='ph-q' type='search' placeholder='番号・題名・結論の言葉で絞る(例: 219、地方、H106)' autocomplete='off'>"
             "<span class='note' id='ph-count'></span></div>")
    table = ("<div class='card ph-table'><div class='tablewrap'><table><thead><tr><th>phase</th><th>題名</th><th>状態・結論</th><th>文書</th></tr></thead>"
             f"<tbody>{''.join(trs)}</tbody></table></div></div>")
    links = "<div class='links'><a href='eval_order.html'>記録を開ける順番 →</a></div>"  # phase271
    return head + links + tools + table + _FILTER_JS


def doc_body(rel: str, row: dict | None, text: str, link_map: dict[str, str]) -> str:
    title = first_heading_text(text) or rel
    sib = ""
    if row:
        others = [f for f in row["files"] if f != rel]
        sib = f"<div class='ph-sib'>同じ phase の文書: {_doc_links(others, link_map)}</div>" if others else ""
        summary = (f"<div class='card ph-head'><div class='eyebrow'>phase {e(row['phase'])} · {e(doc_kind(rel))}</div>"
                   f"<div><strong>{inline(row['title'], link_map)}</strong></div><div class='note'>状態・結論: {inline(row['status'], link_map)}</div>{sib}</div>")
    else:
        summary = ""
    nav = f"<div class='links'><a href='{INDEX}'>← phase の一覧</a><span class='note'>reports/{e(rel)}</span></div>"
    body = md_to_html(text, link_map)
    return nav + summary + f"<article class='md card'>{body}</article>" + f"<div class='links'><a href='{INDEX}'>← phase の一覧</a></div>"


def first_heading_text(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def write(out: Path, page, write_page, reports: Path = REPORTS) -> dict:
    """phases.html と phases/*.html を out に置く。page(title, body, active=) は build_site.page、write_page は build_site.write_page。
    文書のページは out/phases/ の下なので <base href='../'> を入れ、ヘッダーの相対のリンクをそのまま使う。"""
    readme = (reports / "README.md").read_text(encoding="utf-8")
    docs = collect_docs(reports)
    rows = build_rows(readme, docs, reports)
    link_map = {f: f"{DIR}/{page_name(f)}" for files in docs.values() for f in files}
    by_file = {f: r for r in rows for f in r["files"]}
    (out / DIR).mkdir(parents=True, exist_ok=True)
    n_docs, n_bad = 0, 0
    for rel, name in link_map.items():
        try:
            text = (reports / rel).read_text(encoding="utf-8")
            body = doc_body(rel, by_file.get(rel), text, link_map)  # <base href='../'> なので一覧と同じ相対のリンクでよい
        except Exception as exc:  # noqa: BLE001  壊れた文書が 1 本あっても全体は止めない
            n_bad += 1
            body = f"<div class='card warn'>読めませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>"
        html_page = page(f"phase の記録 · {rel}", body, active="phases").replace("<head>", "<head><base href='../'>", 1)
        write_page(out, name, html_page)
        n_docs += 1
    write_page(out, INDEX, page("開発の記録", index_body(rows, link_map), active="phases"))
    return {"rows": len(rows), "docs": n_docs, "bad": n_bad, "untabled": sum(1 for r in rows if r["untabled"])}
