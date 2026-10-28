import sys
from pypdf import PdfReader
src, dst, maxp = sys.argv[1], sys.argv[2], int(sys.argv[3])
r = PdfReader(src)
with open(dst, "w", encoding="utf-8") as f:
    f.write(f"pages={len(r.pages)}\n")
    for i, pg in enumerate(r.pages[:maxp]):
        try:
            t = pg.extract_text() or ""
        except Exception as e:
            t = f"<err {e}>"
        f.write(f"\n=== page {i+1} ===\n{t}\n")
