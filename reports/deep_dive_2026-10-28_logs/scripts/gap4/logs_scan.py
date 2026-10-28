"""docs/main の reports の非 md(json・jsonl・log・txt)と viz/site の中身の「件数だけ」を数える。値は出さない。"""
import subprocess, re, os, json, collections

REPO = r"C:\Users\kudou\競馬AI"
OUT = os.path.dirname(os.path.abspath(__file__))
rows = [l.rstrip("\n").split("\t", 1) for l in open(os.path.join(OUT, "other_docs_main.txt"), encoding="utf-8")]

def show(path):
    r = subprocess.run(["git", "-C", REPO, "show", f"docs/main:{path}"], capture_output=True)
    return r.stdout.decode("utf-8", errors="replace")

kata = re.compile(r"[ァ-ヴ][ァ-ヴー]{2,8}")
horse_id = re.compile(r"(?<!\d)(19|20)\d{8}(?!\d)")
race_id = re.compile(r"(?<!\d)20\d{10}(?!\d)")
keys = ["horse_name", "horse_id", "bamei", "odds", "win_odds", "tansho", "umaban", "payout", "time", "hanro", "wc", "jockey"]
out = []
for s, p in rows:
    if not p.startswith("reports/") or p.endswith((".jpg", ".html")):
        continue
    t = show(p)
    rec = dict(path=p, bytes=int(s), kata=len(kata.findall(t)), hid=len(horse_id.findall(t)), rid=len(race_id.findall(t)))
    for k in keys:
        rec["k_" + k] = t.count('"' + k + '"')
    out.append(rec)
out.sort(key=lambda r: -(r["kata"] + r["hid"] + r["rid"]))
with open(os.path.join(OUT, "logs_scan.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=0)
print("files", len(out))
print("files with kata>=20:", sum(1 for r in out if r["kata"] >= 20))
print("files with horse_id>=20:", sum(1 for r in out if r["hid"] >= 20))
print("files with race_id>=20:", sum(1 for r in out if r["rid"] >= 20))
for r in out[:25]:
    ks = {k: v for k, v in r.items() if k.startswith("k_") and v}
    print(r["path"], r["bytes"], "kata", r["kata"], "hid", r["hid"], "rid", r["rid"], ks)

# site pages: numbers like odds
fl = re.compile(r"(?<![\d.])\d{1,3}\.\d(?![\d.])")
ninki = re.compile(r"\d{1,2}番?人気")
for f in ["index", "jra_today", "nar_today", "soon"]:
    t = show(f"viz/site/{f}.html")
    print("site", f, "float1", len(fl.findall(t)), "ninki", len(ninki.findall(t)), "odds_word", t.count("オッズ"))
