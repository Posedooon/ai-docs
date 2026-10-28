"""site_soon.NOTE の文字数と、375px 幅(本文 343px、11〜12px の字)での行数の目安。ファイルを読むだけ(import しない)。"""
import ast
from pathlib import Path

src = Path("C:/Users/kudou/競馬AI/scripts/site_soon.py").read_text(encoding="utf-8")
tree = ast.parse(src)
for node in tree.body:
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "NOTE" for t in node.targets):
        note = ast.literal_eval(node.value)
        n = len(note)
        # 全角 1 字 ≈ 字の大きさ px。本文幅 = 375 − 16×2(余白)− カードの内側 12×2 ≈ 319px
        for px in (11, 12):
            per = 319 // px
            print(f"NOTE {n} 字, {px}px で 1 行 {per} 字 → 約 {-(-n // per)} 行")
