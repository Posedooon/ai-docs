"""phase212 のつなぎ込みの検査(設計 reports/phase212_notify_bet_design.md 2・6 章)。

- 秘密・記録・印・probe の出力の置き場が git の外にある(.gitignore)。
- 追跡している(とこれから追跡される)ファイルに、Discord の webhook の URL・LINE の長いトークンの形が無い。
- 中央の購入のモジュールの名前は scripts/・src/ の .py に書かない(閲覧のサーバー・launcher から呼べる形にしない)。
- 通知と地方の投票は launcher・build_site・閲覧のサーバー・予想の経路(src/keiba_ai)から import されない。
読むだけ(git の読む命令と、ファイルの読みだけ)。値は出さない(当たったパスと件数だけ)。
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUY_NAME = "ipat" + "_buy"  # 文字列そのものは tests/ の中なら書いてよいが、検査の文と分けておく

IGNORED = ("data/notify/cred.bin", "data/nar_bet/cred.bin", "data/nar_bet/spat4_probe/x.json",
           "logs/notify/state.json", "data/nar_bet/ledger_20261105.jsonl", "data/nar_bet/STOP",
           "data/nar_bet/armed_spat4_20261105.json", "data/nar_bet/spat4_verified.json", "logs/notify/outbox.jsonl")
# 本物の webhook: discord.com/api/webhooks/<数字 17〜20 桁>/<68 字ほどのトークン>
HOOK_ANY = re.compile(rb"discord(?:app)?\.com/api/webhooks/\d")
HOOK_REAL = re.compile(rb"discord(?:app)?\.com/api/webhooks/\d{6,}/[A-Za-z0-9_-]{30,}")
# LINE の長期のチャネルアクセストークン(base64 の 170 字ほど)らしき列。大小の英字と数字が混ざる 100 字以上
TOKEN = re.compile(rb"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/]{100,}={0,2}(?![A-Za-z0-9+/=_-])")
USERID = re.compile(rb"(?<![0-9A-Za-z])U[0-9a-f]{32}(?![0-9A-Za-z])")
BINARY = {".jpg", ".jpeg", ".png", ".gif", ".ico", ".gz", ".zip", ".db", ".pdf", ".mp4", ".bin", ".pkl", ".parquet"}
FENCED = ("scripts/live_launcher.py", "scripts/build_site.py", "scripts/site_server.py")
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+(?:scripts\.)?(?:notify|nar_bet)\b"
                       r"|import_module\(\s*['\"](?:scripts\.)?(?:notify|nar_bet)\b"
                       r"|scripts[\\/.](?:notify|nar_bet)\b", re.MULTILINE)


def _git(*args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("git が使えない")
    if r.returncode not in (0, 1):
        pytest.skip("git の作業ツリーでない")
    return r.stdout.decode("utf-8")


def _files() -> list[str]:
    """追跡しているファイルと、無視されていない未追跡のファイル(次の add で入る物)。"""
    out = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({x for x in out.split("\0") if x})


def _mixed(tok: bytes) -> bool:
    return bool(re.search(rb"[A-Z]", tok) and re.search(rb"[a-z]", tok) and re.search(rb"[0-9]", tok))


# ---- .gitignore --------------------------------------------------------------------------------------
@pytest.mark.parametrize("rel", IGNORED)
def test_secret_and_record_paths_are_git_ignored(rel):
    # --no-index: 索引に入っていても .gitignore の決まりで判定する。パスは無くてよい(作らない)
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=ROOT, capture_output=True)
    assert r.returncode == 0, rel


def test_gitignore_has_phase212_dirs():
    lines = {ln.strip() for ln in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    assert {"data/notify/", "data/nar_bet/", "logs/notify/"} <= lines


def test_nothing_tracked_under_secret_dirs():
    out = _git("ls-files", "-z", "--", "data/notify", "data/nar_bet", "logs/notify", "data/ipat", "data/paddock")
    assert [x for x in out.split("\0") if x] == []


# ---- 秘密の形 -----------------------------------------------------------------------------------------
def test_tracked_files_have_no_webhook_or_line_token():
    """tests/ の外は webhook の URL の形(数字まで)も置かない。tests/ はダミーの短い値だけ(本物の長さの形は無い)。
    LINE の userId の形は tests/ でも置かない(ダミーはその場で組み立てる。test_notify_cred.py の検査とそろえる)。
    tests/fixtures/(取得した HTML)と画像などは見ない。"""
    hits, seen = [], 0
    for rel in _files():
        p = ROOT / rel
        if rel.startswith("tests/fixtures/") or p.suffix.lower() in BINARY or not p.is_file():
            continue
        try:
            b = p.read_bytes()
        except OSError:
            continue
        seen += 1
        in_tests = rel.startswith("tests/")
        if (HOOK_REAL if in_tests else HOOK_ANY).search(b):
            hits.append((rel, "webhook"))
        n = sum(1 for t in TOKEN.findall(b) if _mixed(t))
        if n:
            hits.append((rel, f"long_token x{n}"))
        if USERID.search(b):
            hits.append((rel, "line_userid"))
    assert seen > 500  # 一覧が取れていること
    assert hits == []


def test_token_patterns_catch_real_shapes():
    """検査の正規表現が本物の形を拾い、テストのダミーの短い値は拾わないこと(値はこの場で作る)。"""
    hook = b"https://discord.com/api/webhooks/" + b"1" * 19 + b"/" + b"aB3_-" * 14
    assert HOOK_REAL.search(hook) and HOOK_ANY.search(hook)
    assert not HOOK_REAL.search(b"https://discord.com/api/webhooks/123456789012345678/dummy-SECRET-token")
    tok = b" " + b"Ab9+/" * 34 + b"= "
    assert any(_mixed(t) for t in TOKEN.findall(tok))
    assert not any(_mixed(t) for t in TOKEN.findall(b"0123456789abcdef" * 8))  # 16 進(sha256 など)は数えない
    assert USERID.search(b"to=U" + b"0a" * 16 + b" ")


# ---- 中央の購入のモジュールの名前 ------------------------------------------------------------------------
def test_buy_module_name_only_in_itself():
    # phase218 の送り手(ipat_auto.py)と phase242 の送り手(late_drop.py)と phase244 の期間の印(ipat_period.py。送り手だけが呼ぶ)だけが読める
    # (tests/test_ipat_buy.py がそれらを呼べる物も無いことを確かめる)
    hits = [p.relative_to(ROOT).as_posix() for p in list((ROOT / "scripts").rglob("*.py")) + list((ROOT / "src").rglob("*.py"))
            if p.name not in (BUY_NAME + ".py", "ipat_auto.py", "late_drop.py", "ipat_period.py")
            and BUY_NAME in p.read_text(encoding="utf-8", errors="ignore")]
    assert hits == []


# ---- 通知・地方の投票を呼べる場所 ---------------------------------------------------------------------------
def test_notify_and_nar_bet_not_imported_by_launcher_site_or_predict_path():
    targets = [ROOT / x for x in FENCED] + sorted((ROOT / "src" / "keiba_ai").rglob("*.py"))
    assert all(p.exists() for p in targets[: len(FENCED)])
    hits = [p.relative_to(ROOT).as_posix() for p in targets
            if IMPORT_RE.search(p.read_text(encoding="utf-8", errors="ignore"))]
    assert hits == []


def test_import_pattern_catches_the_shapes():
    for src in ("from notify import send", "import nar_bet.guard", "    from notify.state import Event",
                "importlib.import_module('notify.watch')", 'cmd = ["python", "scripts/nar_bet/spat4.py"]',
                "p = 'scripts\\notify\\watch.py'"):
        assert IMPORT_RE.search(src), src
    for src in ("RULES = 'config/nar_betting_rules.json'", "# 通知(notify)の話", "def notify_user(): pass"):
        assert not IMPORT_RE.search(src), src
