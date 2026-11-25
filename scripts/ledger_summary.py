"""研究全体の集計(phase133 P-2、research_policy 14 章)。oos_ledger・research_policy 14 章・仮説台帳から自動生成する。手で直さない。

出す物:
1. Forward の判定の α の 3 族の一覧(research_policy 14.2 の表をそのまま写し、ブロックごとの片側 α の合計を足す)。
2. oos_ledger の節 × 種類(判定・探索・件数だけ・参考・記録など)の行数。
3. 仮説台帳の優先度(P-有望・P-待機・P-低・P-不安定・P-終了)の件数と、P-有望・P-待機の ID。
4. oos_ledger の索引(reports/oos_ledger_index.md。行番号・日付・節・phase/H の番号・種類・名前の先頭 40 字。review_2026-11-06 10 章 8 番)。
**途中閲覧の除外の規則(14.4)**: oos_ledger の result の列・note の列(6 章は result_one_line)は読まない(出力に写さない)。索引でも同じ。Forward 中の物は件数と状態だけ。

使い方: uv run python scripts/ledger_summary.py   → reports/ledger_summary.md と reports/oos_ledger_index.md
"""
from __future__ import annotations

import hashlib
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import hypothesis_status as hs  # noqa: E402

LEDGER = ROOT / "reports" / "oos_ledger.md"
POLICY = ROOT / "reports" / "research_policy.md"
REGISTRY = ROOT / "reports" / "hypothesis_registry.md"
OUTPUT = ROOT / "reports" / "ledger_summary.md"
INDEX_OUTPUT = ROOT / "reports" / "oos_ledger_index.md"

KIND_RULES = (("判定", "判定"), ("探索", "探索"), ("開発", "探索"), ("件数だけ", "件数だけ"), ("参考", "参考"),
              ("固定", "固定・記録"), ("記録", "固定・記録"), ("読み方", "固定・記録"), ("用途", "固定・記録"), ("訂正", "固定・記録"),
              ("補修", "固定・記録"), ("お試し", "固定・記録"), ("R0", "固定・記録"))
PRIORITIES = ("P-有望", "P-待機", "P-低", "P-不安定", "P-終了")
# 欄の先頭の数字だけを α と読む(「片側」の前置きは許す)。説明の中の年や節の番号(「未定(2027-04…)」「α なし(14.8 の読み)」)は読まない。
ALPHA_RE = re.compile(r"^(?:片側\s*)?(\d+(?:\.\d+)?)(?![\d.\-〜年月])")
ALPHA_NONE = ("", "—", "-")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
ID_RE = re.compile(r"(?<![A-Za-z0-9])(phase\d+|H\d{3}[a-z]?)(?![A-Za-z0-9])")
SECTION_RE = re.compile(r"^#+\s*(\d+(?:\.\d+)*)\.?")
NAME_HEAD = 40


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def kind_of(text: str) -> str:
    """kind の列の先頭の語(括弧の前)で決める。括弧の中の注記(「判定の前」など)は見ない。先頭で決まらなければ全体で。"""
    head = re.split(r"[(（]", text, maxsplit=1)[0]
    for target in (head, text):
        for key, label in KIND_RULES:
            if key in target:
                return label
    return "その他"


def ledger_counts(text: str) -> dict[str, Counter]:
    """節(## / ### の見出し)ごとの kind の行数。period の表(列 8)の行だけ。result・note の列は読まない。"""
    out: dict[str, Counter] = defaultdict(Counter)
    section, header = "(見出しの前)", None
    for line in text.splitlines():
        if line.startswith("#"):
            section, header = line.lstrip("#").strip(), None
            continue
        if not line.startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if cells and cells[0] == "period" and "kind" in cells:  # 1 章の列の定義の表(| period | 期間の名前 |)は見出しにしない
            header = cells
            continue
        if header is None or set(cells[0]) <= {"-", ":"}:
            continue
        kind = cells[header.index("kind")] if "kind" in header and len(cells) > header.index("kind") else ""
        out[section][kind_of(kind)] += 1
    return out


def _col(header: list[str], *prefixes: str) -> int | None:
    """見出しの列名の先頭が prefixes のどれかに一致する最初の列の位置(6 章の「kind(札・探索・外した)」のような括弧つきにも合う)。"""
    for i, name in enumerate(header):
        if any(name.startswith(p) for p in prefixes):
            return i
    return None


def _is_ledger_header(cells: list[str]) -> bool:
    """1〜5 章(period … kind …)か 6 章(date | kind(…) | name …)の表の見出し行か。1 章の列の定義の表(| period | 期間の名前 |)は違う。"""
    if not cells:
        return False
    if cells[0] == "period":
        return "kind" in cells
    return cells[0] == "date" and _col(cells, "kind") is not None and "name" in cells


def index_rows(text: str) -> list[dict[str, str]]:
    """oos_ledger の表のデータ行 1 つ = 索引 1 行。見る列は looked_at/date・kind・hypothesis_id/name だけ(result・note・result_one_line は読まない)。"""
    rows: list[dict[str, str]] = []
    section, header, cols = "—", None, (None, None, None)
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):
            m = SECTION_RE.match(line)
            section, header = (m.group(1) if m else "—"), None
            continue
        if not line.startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if _is_ledger_header(cells):
            header = cells
            cols = (_col(cells, "looked_at", "date"), _col(cells, "kind"), _col(cells, "hypothesis_id", "name"))
            continue
        if header is None or set(cells[0]) <= {"-", ":"}:
            continue

        def cell(i: int | None) -> str:
            return cells[i] if i is not None and i < len(cells) else ""

        date_cell, kind_cell, name_cell = (cell(i) for i in cols)
        dm = DATE_RE.search(date_cell)
        ids = list(dict.fromkeys(ID_RE.findall(name_cell)))
        name = re.sub(r"\s+", " ", name_cell.replace("**", "")).replace("|", "/").strip()
        rows.append({"行": str(lineno), "日付": dm.group(0) if dm else "—", "節": section,
                     "番号": "・".join(ids) if ids else "—", "種類": kind_of(kind_cell), "名前の先頭": name[:NAME_HEAD].rstrip() or "—"})
    return rows


def render_index(ledger_text: str) -> str:
    digest = hashlib.sha256(ledger_text.encode("utf-8")).hexdigest()[:12]
    n_lines = len(ledger_text.splitlines())
    rows = index_rows(ledger_text)
    cols = ["行", "日付", "節", "番号", "種類", "名前の先頭"]
    lines = ["# oos_ledger の索引(自動生成。手で直さない)", "",
             "- 自動生成(`uv run python scripts/ledger_summary.py`)。手で直さない。台帳(`reports/oos_ledger.md`)の行番号で引く。",
             f"- 元の oos_ledger.md: sha256 の先頭 12 桁 `{digest}`、{n_lines} 行。索引の行数 {len(rows)}(表のデータ行だけ。見出し・区切り・箇条書きは入れない)。",
             "- 列: 行 = 台帳の 1 始まりの行番号、日付 = looked_at(6 章は date)の最初の YYYY-MM-DD、節 = 見出しの番号、番号 = hypothesis_id(6 章は name)の phase/H、種類 = kind の先頭の語、名前の先頭 = hypothesis_id(6 章は name)の先頭 40 字。",
             "- **途中閲覧の除外(research_policy 14.4)**: result・note・result_one_line の列は読まない・写さない。", "",
             "## 1. 索引", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(r[c] for c in cols) + " |" for r in rows]
    per_section = Counter(r["節"] for r in rows)
    lines += ["", "## 2. 節ごとの行数", "", "| 節 | 行数 |", "|---|---|"]
    lines += [f"| {sec} | {per_section[sec]} |" for sec in dict.fromkeys(r["節"] for r in rows)]
    lines.append(f"| **計** | {len(rows)} |")
    return "\n".join(lines) + "\n"


def families(policy_text: str) -> list[dict[str, str]]:
    """research_policy 14.2 の「| 族 | ID | ...」の表。"""
    rows, header = [], None
    for line in policy_text.splitlines():
        if not line.startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if cells and cells[0] == "族":
            header = cells
            continue
        if header is None or set(cells[0]) <= {"-", ":"}:
            continue
        rows.append(dict(zip(header, cells)))
    return rows


def block_sums(fams: list[dict[str, str]]) -> dict[tuple[str, str], float]:
    """(族, ブロック) ごとの片側 α の合計。数字の無い・「—」の行は数えない。"""
    out: dict[tuple[str, str], float] = defaultdict(float)
    for r in fams:
        m = ALPHA_RE.match(r.get("片側 α", ""))
        if m:
            out[(r.get("族", ""), r.get("ブロック", ""))] += float(m.group(1))
    return out


def alpha_unread(fams: list[dict[str, str]]) -> list[str]:
    """片側 α の欄に何か書いてあるのに数字として読まなかった行の ID(黙って落とさず、表の下に並べる)。"""
    return [r.get("ID", "") for r in fams
            if not ALPHA_RE.match(r.get("片側 α", "")) and re.split(r"[(（]", r.get("片側 α", ""), maxsplit=1)[0].strip() not in ALPHA_NONE]


def priority_counts(recs: dict[str, dict[str, str]]) -> tuple[Counter, dict[str, list[str]]]:
    cnt, ids = Counter(), defaultdict(list)
    for hid, r in recs.items():
        val = re.sub(r"P-\S{1,3}は付けない", "", r.get("優先度(P-)", ""))  # 「P-有望は付けない」を数えない
        for p in PRIORITIES:
            if p in val:
                cnt[p] += 1
                ids[p].append(hid)
    return cnt, ids


def render(ledger_text: str, policy_text: str, registry_text: str) -> str:
    fams = families(policy_text)
    sums = block_sums(fams)
    counts = ledger_counts(ledger_text)
    pcnt, pids = priority_counts(hs.parse(registry_text))
    lines = ["# 研究全体の集計(自動生成。手で直さない)", "",
             "- 元: `reports/oos_ledger.md`・`reports/research_policy.md` 14.2・`reports/hypothesis_registry.md`。作り直し: `uv run python scripts/ledger_summary.py`。",
             "- **途中閲覧の除外(research_policy 14.4)**: oos_ledger の result・note の列は読まない。Forward 中の物は件数と状態だけ。", "",
             "## 1. Forward の判定の α(3 族、research_policy 14.2)", ""]
    if fams:
        cols = list(fams[0].keys())
        lines += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        lines += ["| " + " | ".join(r.get(c, "") for c in cols) + " |" for r in fams]
        lines += ["", "| 族 | ブロック | 片側 α の合計(数字のある行だけ) |", "|---|---|---|"]
        lines += [f"| {f} | {b} | {v:.3f} |" for (f, b), v in sorted(sums.items())]
        lines += ["", "- 合計に入れるのは、片側 α の欄の先頭が数字の行だけ(「α の外」の行・打ち切りの行も、欄の先頭が数字なら入る)。"]
        unread = alpha_unread(fams)
        if unread:
            lines.append("- 欄に文字はあるが数字として読まなかった行(合計に入れていない): " + "、".join(unread))
    else:
        lines.append("(research_policy 14.2 の表が見つからない)")
    kinds = list(dict.fromkeys(label for _, label in KIND_RULES)) + ["その他"]
    lines += ["", "## 2. oos_ledger の行数(節 × 種類)", "",
              "- 節は行が置かれた位置(oos_ledger は追記だけなので、後から足した中央の行が末尾の 5 節に入ることがある)。種類は kind の列の先頭の語。", "",
              "| 節 | " + " | ".join(kinds) + " | 計 |", "|" + "---|" * (len(kinds) + 2)]
    total = Counter()
    for sec, c in counts.items():
        lines.append(f"| {sec} | " + " | ".join(str(c.get(k, 0)) for k in kinds) + f" | {sum(c.values())} |")
        total.update(c)
    lines.append("| **計** | " + " | ".join(str(total.get(k, 0)) for k in kinds) + f" | {sum(total.values())} |")
    lines += ["", "## 3. 仮説台帳の優先度", "", "| 優先度 | 件数 | ID |", "|---|---|---|"]
    for p in PRIORITIES:
        shown = "、".join(sorted(pids[p], key=hs._sort_key)) if p in ("P-有望", "P-待機") else ""
        lines.append(f"| {p} | {pcnt.get(p, 0)} | {shown} |")
    lines += ["", "- 2027-03 の α の配分では、ブロックあたりの登録の上限(中央 1・地方 1・Stage 3 1)と、系統の起点の規則(research_policy 14.5)に従う。"]
    return "\n".join(lines) + "\n"


def main() -> int:
    ledger_text = LEDGER.read_text(encoding="utf-8")
    text = render(ledger_text, POLICY.read_text(encoding="utf-8"), REGISTRY.read_text(encoding="utf-8"))
    OUTPUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"{OUTPUT.relative_to(ROOT)} に書いた")
    INDEX_OUTPUT.write_text(render_index(ledger_text), encoding="utf-8", newline="\n")
    print(f"{INDEX_OUTPUT.relative_to(ROOT)} に書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main())
