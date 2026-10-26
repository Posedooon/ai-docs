"""仮説台帳(reports/hypothesis_registry.md)から、仮説ごとの最新の状態の一覧を作る。

台帳は追記のみで、1 つの仮説の状態が複数の行に分かれる。この一覧は読むためだけの派生物で、
台帳そのものは読むだけで書き換えない。出力は reports/hypothesis_status.md(手で直さない)。

使い方: uv run python scripts/hypothesis_status.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "reports" / "hypothesis_registry.md"
OUTPUT = ROOT / "reports" / "hypothesis_status.md"

ID_RE = re.compile(r"^[HM]\d+[A-Za-z0-9]*$")
ISSUE_RE = re.compile(r"Issue #(\d+)")
# 前の行の値を引き継ぐ印(この値なら前の行の値を使う)
CARRY = {"", "—", "-", "同上", "同じ"}
MAX_CELL = 90


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _short(text: str) -> str:
    text = text.replace("**", "")
    return text if len(text) <= MAX_CELL else text[: MAX_CELL - 1] + "…"


def parse(text: str) -> dict[str, dict[str, str]]:
    """台帳の表を読み、ID ごとの最新の値を返す。

    見出しの行(| ID | ...)から列の名前を取り、その後の行を ID ごとに上から重ねる。
    後の行の値が CARRY のときは前の値を残す。
    """
    out: dict[str, dict[str, str]] = {}
    header: list[str] | None = None
    for line in text.splitlines():
        if not line.startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if cells and cells[0] == "ID":
            header = cells
            continue
        if header is None or not cells or not ID_RE.match(cells[0]):
            continue
        rec = out.setdefault(cells[0], {})
        for name, value in zip(header[1:], cells[1:]):
            if value in CARRY or value.startswith("同上"):
                continue
            if name == "仮説" and name in rec:
                continue  # 後の行の「仮説」の列は注記なので、最初の行の文を残す
            if name == "優先度(P-)" and "確定" in rec.get(name, "") and "確定" not in value:
                continue  # 確定の後の「(変えない)」などで確定を上書きしない
            rec[name] = value
        for m in ISSUE_RE.finditer(line):
            rec["issue"] = "#" + m.group(1)
    return out


def _sort_key(hid: str) -> tuple[str, int, str]:
    m = re.match(r"([A-Z])(\d+)(.*)", hid)
    assert m
    return (m.group(1), int(m.group(2)), m.group(3))


def render(recs: dict[str, dict[str, str]]) -> str:
    lines = [
        "# 仮説の最新の状態(自動生成。手で直さない)",
        "",
        "- 元: `reports/hypothesis_registry.md`(追記のみの台帳)。作り直し: `uv run python scripts/hypothesis_status.py`。",
        "- 各列は台帳のその ID の行のうち、後ろの行の値(「同上」「—」は前の値)。長い値は省略。正確な値は台帳を見る。",
        "",
        "| ID | 仮説 | 状態・段階 | 優先度 | 次に進む条件 | issue |",
        "|---|---|---|---|---|---|",
    ]
    for hid in sorted(recs, key=_sort_key):
        r = recs[hid]
        state = r.get("段階") or r.get("状態", "")
        # 「(上の行の進み)探索済み」の先頭の注記を外す(注記だけなら残す)
        stripped = re.sub(r"^[(（](上の|訂正|同上)[^)）]*[)）]\s*", "", state)
        state = stripped or state
        row = [
            hid,
            r.get("仮説", ""),
            state,
            r.get("優先度(P-)", ""),
            r.get("次に進む条件", ""),
            r.get("issue", ""),
        ]
        lines.append("| " + " | ".join(_short(c).replace("|", "/") for c in row) + " |")
    return "\n".join(lines) + "\n"


def main() -> int:
    recs = parse(REGISTRY.read_text(encoding="utf-8"))
    OUTPUT.write_text(render(recs), encoding="utf-8")
    print(f"{len(recs)} 件を {OUTPUT.relative_to(ROOT)} に書いた")
    return 0


if __name__ == "__main__":
    sys.exit(main())
