"""0B41 段 1 の取得ログ(読むだけ)を数える。DB は開かない。"""
import re, glob, os, collections, json, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
ROOT = r"C:/Users/kudou/競馬AI/logs/jvodds"
pat = re.compile(r"^(\d{12}) (\w+)(.*)$")
ins_re = re.compile(r"ins=(\d+) dup=(\d+)")
rec_re = re.compile(r"records=(\d+)")


def lines_of(f):
    raw = open(f, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        txt = raw.decode("utf-16")
    else:
        txt = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
    return txt.splitlines()


races_ok = set(); status = collections.Counter(); ins_total = 0; dup_total = 0; rec_total = 0
per_year = collections.Counter(); per_year_place = collections.Counter(); other = collections.Counter()
ng_reason = collections.Counter(); temp_reason = collections.Counter(); per_file = {}
ng_races = set()
for f in sorted(glob.glob(os.path.join(ROOT, "backfill_*.log"))):
    n_ok = 0; n_lines = 0; first = last = None; n_ng = 0
    for line in lines_of(f):
        n_lines += 1
        m = pat.match(line.strip())
        if not m:
            if line.strip():
                other[line.strip()[:80]] += 1
            continue
        rid, st, rest = m.groups()
        status[st] += 1
        if st == "NG":
            n_ng += 1; ng_reason[rest.strip()[:50]] += 1; ng_races.add(rid)
        if st == "temp":
            temp_reason[rest.strip()[:50]] += 1
        if st == "ok":
            n_ok += 1
            if rid not in races_ok:
                races_ok.add(rid)
                per_year[rid[:4]] += 1
                per_year_place[rid[:6]] += 1
                mi = ins_re.search(rest); mr = rec_re.search(rest)
                if mi:
                    ins_total += int(mi.group(1)); dup_total += int(mi.group(2))
                if mr:
                    rec_total += int(mr.group(1))
            first = first or rid; last = rid
    per_file[os.path.basename(f)] = dict(lines=n_lines, ok=n_ok, ng=n_ng, first=first, last=last)
print(json.dumps(dict(unique_ok=len(races_ok), ng_unique=len(ng_races - races_ok), status=status, ins_total=ins_total,
                      dup_total=dup_total, rec_total=rec_total,
                      per_year=dict(sorted(per_year.items())), per_file=per_file), ensure_ascii=False, indent=1))
print("NG reasons:", ng_reason.most_common(10))
print("temp reasons:", temp_reason.most_common(10))
print("other(top15):")
for k, v in other.most_common(15):
    print(v, k)
print("2024 places:", {k: v for k, v in sorted(per_year_place.items()) if k.startswith("2024")})
print("NG by year:", collections.Counter(r[:4] for r in ng_races - races_ok))
