"""凍結・Forward の登録で生のバイトのハッシュを照合している対象のファイルの改行(CRLF/LF)を数える(読むだけ)。
git が書き直すと(autocrlf=true)CRLF になり、今 LF のファイルは生のバイトのハッシュが変わる(phase65)。"""
import json, sys, io, hashlib
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
ROOT = Path(r"C:/Users/kudou/競馬AI")


def eol(p: Path):
    b = p.read_bytes()
    crlf = b.count(b"\r\n"); lf = b.count(b"\n") - crlf
    return ("CRLF" if crlf and not lf else "LF" if lf and not crlf else "mixed" if crlf and lf else "none"), crlf, lf


def raw(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def norm(p):
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


groups = {}
v4 = json.loads((ROOT / "reports/nar_v4_registration.json").read_text(encoding="utf-8"))
groups["v4 (raw)"] = {**v4["modules"], **v4["fixed_files"]}
v3 = json.loads((ROOT / "reports/v3_forward_registration.json").read_text(encoding="utf-8"))
groups["v3 (normalized)"] = {**v3["modules"], **v3["fixed_files"]}
fz = json.loads((ROOT / "reports/model_freeze.json").read_text(encoding="utf-8"))
main = {}
for n, h in fz["main"]["config_sha256"].items():
    main[f"config/{n}"] = h
for n, h in fz["main"]["code_sha256"].items():
    main[f"src/keiba_ai/{n}"] = h
main.update(fz["main"]["regression_snapshot_sha256"])
groups["freeze main (raw)"] = main
summary = {}
for g, files in groups.items():
    cnt = {"LF": 0, "CRLF": 0, "mixed": 0, "none": 0, "missing": 0}
    match_raw = match_norm = 0
    lf_files = []
    for f, h in files.items():
        p = ROOT / f
        if not p.exists():
            cnt["missing"] += 1; continue
        e, _, _ = eol(p)
        cnt[e] += 1
        if raw(p) == h:
            match_raw += 1
        if norm(p) == h:
            match_norm += 1
        if e == "LF":
            lf_files.append(f)
    print(g, "files", len(files), cnt, "match_raw", match_raw, "match_norm", match_norm)
    print("   LF (git の書き直しで CRLF になり得る):", lf_files)
