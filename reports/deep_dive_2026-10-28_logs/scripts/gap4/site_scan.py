"""docs/main の viz/site・tests/fixtures・reports の非 md の中身を「件数だけ」数える(中身は出さない)。"""
import subprocess, re, os, json, collections

REPO = r"C:\Users\kudou\競馬AI"
OUT = os.path.dirname(os.path.abspath(__file__))


def show(ref, path):
    r = subprocess.run(["git", "-C", REPO, "show", f"{ref}:{path}"], capture_output=True)
    return r.stdout.decode("utf-8", errors="replace")


pats = {
    "odds_bai": re.compile(r"\d{1,4}\.\d倍"),
    "odds_num_td": re.compile(r"<td[^>]*>\s*\d{1,4}\.\d\s*</td>"),
    "honmei": re.compile("◎"),
    "race_link": re.compile(r"race_\d{12}\.html|nar_race_\d{12}\.html"),
    "race_id": re.compile(r"20\d{10}"),
    "katakana_word": re.compile(r"[ァ-ヴー]{3,9}"),
    "yen": re.compile(r"[\d,]+円"),
    "kaisyuu": re.compile("回収率"),
    "bet_note": re.compile("bet-note"),
    "kiroku_nashi": re.compile("記録はまだ無い"),
    "date_2026": re.compile(r"2026[-/年]\d{1,2}[-/月]\d{1,2}"),
    "noindex": re.compile("noindex"),
    "netkeiba": re.compile("netkeiba"),
}

res = {}
for ref in ["docs/main"]:
    for f in ["archive", "guide", "index", "jra_today", "mybets", "nar_guide", "nar_index", "nar_today", "soon"]:
        t = show(ref, f"viz/site/{f}.html")
        d = {k: len(p.findall(t)) for k, p in pats.items()}
        dates = sorted(set(m.group(0) for m in pats["date_2026"].finditer(t)))
        d["dates_minmax"] = [dates[0], dates[-1]] if dates else []
        d["bytes"] = len(t.encode("utf-8"))
        res[f"{ref}:{f}"] = d

# working tree versions (dirty) — counts only
for f in ["mybets", "soon", "jra_today", "nar_today"]:
    p = os.path.join(REPO, "viz", "site", f + ".html")
    try:
        t = open(p, encoding="utf-8", errors="replace").read()
    except Exception as ex:
        res[f"wt:{f}"] = str(ex)
        continue
    d = {k: len(pp.findall(t)) for k, pp in pats.items()}
    dates = sorted(set(m.group(0) for m in pats["date_2026"].finditer(t)))
    d["dates_minmax"] = [dates[0], dates[-1]] if dates else []
    res[f"wt:{f}"] = d

for k, v in res.items():
    print(k, json.dumps(v, ensure_ascii=False))
