import hashlib, json
from pathlib import Path

ROOT = Path(r"C:/Users/kudou/競馬AI")


def eol(b: bytes) -> str:
    crlf = b.count(b"\r\n")
    lf = b.count(b"\n") - crlf
    if crlf and not lf:
        return "CRLF"
    if lf and not crlf:
        return "LF"
    if not crlf and not lf:
        return "none"
    return f"mixed({crlf}/{lf})"


for name in ["nar_v4_registration.json", "v3_forward_registration.json"]:
    reg = json.loads((ROOT / "reports" / name).read_text(encoding="utf-8"))
    files = {**reg.get("modules", {}), **reg.get("fixed_files", {})}
    print("==", name, "files", len(files), "python", reg.get("python"))
    kinds = {}
    raw_match = norm_match = 0
    for f, h in files.items():
        p = ROOT / f
        if not p.exists():
            print("  missing", f)
            continue
        b = p.read_bytes()
        k = eol(b)
        kinds[k] = kinds.get(k, 0) + 1
        hv = h if isinstance(h, str) else (h.get("sha256") if isinstance(h, dict) else None)
        rm = hashlib.sha256(b).hexdigest() == hv
        nm = hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest() == hv
        raw_match += rm; norm_match += nm
        print(f"  {k:6} raw={rm} lfnorm={nm} {f}")
    print("  kinds", kinds, "raw_match", raw_match, "lfnorm_match", norm_match)
