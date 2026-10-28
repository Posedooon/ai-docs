"""読むだけ: 登録・凍結の対象ファイルの生の sha256 と LF にそろえた sha256 を登録と比べる。"""
import hashlib
import json
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")


def raw(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def lf(p):
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def eol(p):
    b = p.read_bytes()
    c = b.count(b"\r\n")
    n = b.count(b"\n")
    return "crlf" if c and c == n else ("lf" if n and not c else ("mixed" if c else "none"))


def check(name, items):
    out = []
    for rel, h in items.items():
        p = ROOT / rel
        if not p.exists():
            out.append((name, rel, "missing", ""))
            continue
        r, l = raw(p), lf(p)
        state = "raw_ok" if r == h else ("lf_ok" if l == h else "DIFF")
        out.append((name, rel, state, eol(p)))
    return out


rows = []
v4 = json.loads((ROOT / "reports/nar_v4_registration.json").read_text(encoding="utf-8"))
rows += check("v4.modules", v4["modules"])
rows += check("v4.fixed", v4["fixed_files"])
v3 = json.loads((ROOT / "reports/v3_forward_registration.json").read_text(encoding="utf-8"))
for k in ("modules", "fixed_files"):
    if k in v3 and isinstance(v3[k], dict):
        rows += check("v3." + k, v3[k])
fz = json.loads((ROOT / "reports/model_freeze.json").read_text(encoding="utf-8"))
for sec in ("main", "display"):
    for kind, base in (("code_sha256", "src/keiba_ai/"), ("config_sha256", "config/"), ("scripts_sha256", "scripts/")):
        d = fz[sec].get(kind) or {}
        rows += check(f"freeze.{sec}.{kind}", {base + k: v for k, v in d.items()})
for r in rows:
    print("\t".join(r))
from collections import Counter
print(Counter((r[0].split('.')[0], r[2], r[3]) for r in rows))
