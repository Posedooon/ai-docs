"""docs/main の全ファイルで、秘密らしい「直書きの代入」の件数だけを数える(値は出さない)。"""
import subprocess, re, sys, os
sys.stdout = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "secret_out.txt"), "w", encoding="utf-8")
REPO = r"C:\Users\kudou\競馬AI"
pat = r"(password|passwd|api[_-]?key|secret|cookie|bearer|token)[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_\-]{12,}"
r = subprocess.run(["git", "-C", REPO, "-c", "core.quotepath=false", "grep", "-c", "-I", "-i", "-E", pat, "docs/main"], capture_output=True)
print("secret-like assignment hits (file:count):")
print(r.stdout.decode("utf-8", errors="replace") or "(none)")
r = subprocess.run(["git", "-C", REPO, "-c", "core.quotepath=false", "grep", "-l", "-I", "site_token", "docs/main"], capture_output=True)
print("files mentioning site_token (path only):")
print(r.stdout.decode("utf-8", errors="replace") or "(none)")
