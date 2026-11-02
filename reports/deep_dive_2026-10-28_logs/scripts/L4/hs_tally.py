import re, collections, io, sys
sys.stdout.reconfigure(encoding="utf-8")
p = r"C:/Users/kudou/競馬AI/reports/hypothesis_status.md"
rows = []
for line in open(p, encoding="utf-8"):
    if line.startswith("| H"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rows.append(cells)
print("n_rows", len(rows))
def bucket(s):
    s2 = s
    for k in ["実運用", "不採用", "確認できない", "採用", "探索で終了", "記録中", "未検証(Forward)", "Forward", "未着手", "Stage 1 の前", "Stage 1 済み", "探索済み", "記述だけ", "探索", "登録", "保留", "準確認", "判定不能", "確認", "開発済み"]:
        if k in s2:
            return k
    return "other:" + s2[:20]
c = collections.Counter(bucket(r[2]) for r in rows)
for k, v in c.most_common():
    print(v, k)
# priority
pc = collections.Counter()
for r in rows:
    pr = r[3] if len(r) > 3 else ""
    m = re.findall(r"P-(有望|待機|低|不安定|終了)", pr)
    pc[tuple(sorted(set(m)))] += 1
print("priority combos")
for k, v in pc.most_common():
    print(v, k)
# rows whose status mentions 実運用 or 採用
for r in rows:
    if "実運用" in r[2] or "採用(" in r[2] or r[2].startswith("採用"):
        print("ADOPT", r[0], r[2][:60])
