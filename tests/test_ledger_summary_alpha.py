"""ledger_summary の α の読み(ai-docs issue 54)。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ledger_summary as ls  # noqa: E402


def test_alpha_reads_only_leading_number():
    """欄の中の最初の数字を何でも拾う読みに戻すと落ちる(「未定(2027-04…)」が 2027、「α なし(14.8 の読み)」が 14.8 として合計に入った)。"""
    fams = [{"族": "c", "ブロック": "b", "ID": "数字", "片側 α": "0.025(両側 95%)"},
            {"族": "c", "ブロック": "b", "ID": "前置き", "片側 α": "片側 0.025(予約を移した)"},
            {"族": "c", "ブロック": "b", "ID": "未定", "片側 α": "未定(2027-04 のブロックで相談)"},
            {"族": "c", "ブロック": "b", "ID": "なし", "片側 α": "登録の記載は α なし(14.8 の読み)。片側 0.025 相当"},
            {"族": "c", "ブロック": "b", "ID": "棒", "片側 α": "—(登録で決める)"}]
    assert round(ls.block_sums(fams)[("c", "b")], 6) == 0.05
    assert ls.alpha_unread(fams) == ["未定", "なし"]  # 「—」は読まなくてよい行、ほかは表の下に名前を出す
