"""研究全体の集計(phase133 P-2、research_policy 14 章)。oos_ledger・research_policy 14 章・仮説台帳から自動生成する。手で直さない。

出す物:
1. Forward の判定の α の 3 族の一覧(research_policy 14.2 の表をそのまま写し、ブロックごとの片側 α の合計を足す)。
2. oos_ledger の節 × 種類(判定・探索・件数だけ・参考・記録など)の行数。
3. 仮説台帳の優先度(P-有望・P-待機・P-低・P-不安定・P-終了)の件数と、P-有望・P-待機の ID。
**途中閲覧の除外の規則(14.4)**: oos_ledger の result の列・note の列は読まない(出力に写さない)。Forward 中の物は件数と状態だけ。

使い方: uv run python scripts/ledger_summary.py   → reports/ledger_summary.md
"""
from __future__ import annotations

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

KIND_RULES = (("判定", "判定"), ("探索", "探索"), ("開発", "探索"), ("件数だけ", "件数だけ"), ("参考", "参考"),
              ("固定", "固定・記録"), ("記録", "固定・記録"), ("読み方", "固定・記録"), ("用途", "固定・記録"), ("訂正", "固定・記録"),
              ("補修", "固定・記録"), ("お試し", "固定・記録"), ("R0", "固定・記録"))
PRIORITIES = ("P-有望", "P-待機", "P-低", "P-不安定", "P-終了")
ALPHA_RE = re.compile(r"(\d+(?:\.\d+)?)")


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
        m = ALPHA_RE.search(r.get("片側 α", ""))
        if m:
            out[(r.get("族", ""), r.get("ブロック", ""))] += float(m.group(1))
    return out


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
    text = render(LEDGER.read_text(encoding="utf-8"), POLICY.read_text(encoding="utf-8"), REGISTRY.read_text(encoding="utf-8"))
    OUTPUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"{OUTPUT.relative_to(ROOT)} に書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main())
