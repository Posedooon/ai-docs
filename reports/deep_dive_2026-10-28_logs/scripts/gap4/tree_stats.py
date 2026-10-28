import subprocess, collections, os, sys, json

REPO = r"C:\Users\kudou\競馬AI"
OUT = os.path.dirname(os.path.abspath(__file__))


def ls(ref):
    r = subprocess.run(["git", "-C", REPO, "ls-tree", "-r", "-z", "--long", ref], capture_output=True)
    items = []
    for rec in r.stdout.split(b"\0"):
        if not rec:
            continue
        meta, path = rec.split(b"\t", 1)
        parts = meta.split()
        size = parts[3].decode()
        items.append((path.decode("utf-8"), int(size) if size != "-" else 0))
    return items


def is_allowed(p):
    if p.endswith(".md"):
        return True
    if p.endswith(".py") and (p.startswith("scripts/") or p.startswith("src/") or p.startswith("tests/")):
        return True
    return False


res = {}
for ref in ["docs/main", "docs/code", "code", "docs-only"]:
    items = ls(ref)
    allowed = [x for x in items if is_allowed(x[0])]
    other = [x for x in items if not is_allowed(x[0])]
    ext = collections.Counter()
    top = collections.Counter()
    topsize = collections.Counter()
    for p, s in other:
        e = os.path.splitext(p)[1].lower() or "(none)"
        ext[e] += 1
        t = "/".join(p.split("/")[:2]) if p.count("/") >= 1 else p
        top[t] += 1
        topsize[t] += s
    res[ref] = dict(total=len(items), allowed=len(allowed), other=len(other),
                    other_bytes=sum(s for _, s in other),
                    ext=ext.most_common(), top=top.most_common(60),
                    topsize={k: topsize[k] for k, _ in top.most_common(60)})
    with open(os.path.join(OUT, f"other_{ref.replace('/', '_')}.txt"), "w", encoding="utf-8") as f:
        for p, s in other:
            f.write(f"{s}\t{p}\n")

with open(os.path.join(OUT, "tree_stats.json"), "w", encoding="utf-8") as f:
    json.dump(res, f, ensure_ascii=False, indent=1)
for ref, d in res.items():
    print("==", ref, "total", d["total"], "allowed", d["allowed"], "other", d["other"], "other_bytes", d["other_bytes"])
    print(" ext", d["ext"])
    print(" top", d["top"][:40])
