"""phase212 通知の秘密(scripts/notify/cred.py)。DPAPI は tmp のダミーの往復だけ。本物の cred.bin は読まない。"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from notify import cred  # noqa: E402
from paddock import credential  # noqa: E402

HOOK_U = "https://discord.com/api/web" + "hooks/111/dummyUrgentTok"
HOOK_D = "https://discord.com/api/web" + "hooks/222/dummyDigestTok"
LINE_TOKEN = "dummyLineTok+abc/xyz=" * 6  # 本物の長さ(100 字以上)の形をここで作る(ソースには長い列を置かない)
LINE_TO = "U" + "ab" * 16
DUMMY = {"discord_urgent": HOOK_U, "discord_digest": HOOK_D, "line_token": LINE_TOKEN, "line_to": LINE_TO}
PIECES = ("dummyUrgentTok", "dummyDigestTok", "dummyLineTok", LINE_TO)
# 以前は読んでいた名前(今は読まないことを確かめるためだけに使う。値はこの場のダミー)
OLD_ENV = ("KEIBA_NOTIFY_DISCORD_URGENT", "KEIBA_NOTIFY_DISCORD_DIGEST", "KEIBA_NOTIFY_LINE_TOKEN", "KEIBA_NOTIFY_LINE_TO")


def test_roundtrip_is_encrypted_with_own_entropy(tmp_path):
    cred.save({**DUMMY, "extra": "x", "line_to": LINE_TO}, root=tmp_path)
    p = cred.cred_path(tmp_path)
    assert p == tmp_path / "data" / "notify" / "cred.bin"
    raw = p.read_bytes()
    for piece in PIECES:
        assert piece.encode() not in raw
    assert cred.load(tmp_path) == DUMMY  # 知らない鍵は残さない
    assert cred.ENTROPY != credential.ENTROPY
    with pytest.raises(OSError):  # 追加の鍵の文字列なしでは戻せない
        credential.dpapi(raw, protect=False)
    with pytest.raises(OSError):  # paddock の鍵の文字列でも戻せない
        credential.dpapi(raw, protect=False, entropy=credential.ENTROPY)


def test_missing_or_broken_file(tmp_path):
    assert cred.load(tmp_path) == {} and cred.load_file(tmp_path) == {}
    p = cred.cred_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"not dpapi")
    assert cred.load_file(tmp_path) is None and cred.load(tmp_path) == {}


def test_environment_variables_are_never_read(tmp_path, monkeypatch, capsys):
    """秘密は DPAPI のファイルだけ(環境変数は Claude のシェルから見えるので読まない。nar_bet/cred.py と同じ)。"""
    for name, v in zip(OLD_ENV, (HOOK_U, HOOK_D, LINE_TOKEN, LINE_TO)):
        monkeypatch.setenv(name, v)
    assert cred.load(tmp_path) == {}  # ファイルが無ければ空(環境変数で補わない)
    cred.save({"discord_urgent": HOOK_U}, root=tmp_path)
    assert cred.load(tmp_path) == {"discord_urgent": HOOK_U}
    assert cred.main(["status"], root=tmp_path) == 0
    out = capsys.readouterr().out
    assert "環境変数" not in out and "KEIBA_NOTIFY" not in out
    src = (ROOT / "scripts" / "notify" / "cred.py").read_text(encoding="utf-8")
    assert "os.environ" not in src and "getenv" not in src and "KEIBA_NOTIFY" not in src


def test_status_shows_presence_only(tmp_path, capsys):
    cred.save({"discord_urgent": HOOK_U, "line_token": LINE_TOKEN}, root=tmp_path)
    (tmp_path / "logs" / "notify").mkdir(parents=True)
    (tmp_path / "logs" / "notify" / "broken.json").write_text('{"line": {"status": 401}}', encoding="utf-8")
    assert cred.main(["status"], root=tmp_path) == 0
    out = capsys.readouterr().out
    for piece in PIECES:
        assert piece not in out
    d = json.loads(out)
    assert d["登録"] and d["戻せる"] and d["壊れた送り先"] == ["line"]
    assert d["鍵"] == {"discord_urgent": True, "discord_digest": False, "line_token": True, "line_to": False}
    assert "環境変数" not in d


def test_set_with_getpass_skip_delete_and_shape(tmp_path, monkeypatch, capsys):
    answers = iter([HOOK_U, "", LINE_TOKEN, "not-a-user-id"])
    monkeypatch.setattr(cred.getpass, "getpass", lambda prompt="": next(answers))
    logs = tmp_path / "logs" / "notify"
    logs.mkdir(parents=True)
    (logs / "broken.json").write_text('{"discord_urgent": {"status": 404}, "discord_digest": {"status": 404}}',
                                      encoding="utf-8")
    assert cred.main(["set"], root=tmp_path) == 0
    assert cred.load(tmp_path) == {"discord_urgent": HOOK_U, "line_token": LINE_TOKEN}  # 形の違う userId は入れない
    assert list(json.loads((logs / "broken.json").read_text(encoding="utf-8"))) == ["discord_digest"]
    out = capsys.readouterr().out
    for piece in PIECES:
        assert piece not in out

    answers = iter(["", "", "-", LINE_TO])  # Enter は今のまま、- は消す
    assert cred.main(["set"], root=tmp_path) == 0
    assert cred.load(tmp_path) == {"discord_urgent": HOOK_U, "line_to": LINE_TO}

    answers = iter(["http://example.invalid/x", "", "", ""])  # webhook の形でなければ入れない
    assert cred.main(["set"], root=tmp_path) == 0
    assert cred.load(tmp_path)["discord_urgent"] == HOOK_U
    assert "形が違う" in capsys.readouterr().out


def test_clear(tmp_path, capsys):
    cred.save({"line_to": LINE_TO}, root=tmp_path)
    assert cred.main(["clear"], root=tmp_path) == 0
    assert not cred.cred_path(tmp_path).exists() and cred.load(tmp_path) == {}


def test_shape_checks():
    assert cred.shape_ok("discord_urgent", HOOK_U)
    assert not cred.shape_ok("discord_urgent", HOOK_U.replace("https", "http"))
    assert cred.shape_ok("line_to", LINE_TO) and not cred.shape_ok("line_to", "U123")
    assert cred.shape_ok("line_token", LINE_TOKEN) and not cred.shape_ok("line_token", "a b")
    # 欄が 1 つずれて貼られた物(webhook の URL・userId・短い文字列)はトークンとして入れない
    for wrong in (HOOK_U, HOOK_D, LINE_TO, "dummyLineTok+abc/xyz=", HOOK_U + "x" * 100):
        assert not cred.shape_ok("line_token", wrong)
    assert not cred.shape_ok("line_to", LINE_TOKEN) and not cred.shape_ok("discord_digest", LINE_TOKEN)
    assert not cred.shape_ok("unknown_key", LINE_TOKEN) and not cred.shape_ok("line_token", None)


def test_set_refuses_webhook_pasted_into_line_token(tmp_path, monkeypatch, capsys):
    answers = iter([HOOK_U, "", HOOK_D, ""])  # まとめの欄を飛ばし、トークンの欄にまとめの webhook を貼った
    monkeypatch.setattr(cred.getpass, "getpass", lambda prompt="": next(answers))
    assert cred.main(["set"], root=tmp_path) == 0
    assert cred.load(tmp_path) == {"discord_urgent": HOOK_U}
    out = capsys.readouterr().out
    assert "形が違う" in out and "dummyDigestTok" not in out


# 本物の webhook の URL・LINE の userId の形(このファイルの中の正規表現の文字列には当たらない)
WEBHOOK_RE = re.compile(r"discord(?:app)?\.com/api/webhooks/\d{6,}/[\w-]{30,}")
USERID_RE = re.compile(r"(?<![0-9A-Za-z])U[0-9a-f]{32}(?![0-9A-Za-z])")


def test_tracked_files_have_no_webhook_or_line_ids():
    """追跡しているコード・設定・文書に送り先の秘密の形が無い(設計 2 章)。"""
    out = subprocess.run(["git", "ls-files", "-z", "--", "scripts", "src", "config", "tests", "*.md"],
                         cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    hits, seen = [], 0
    for rel in filter(None, out.split("\0")):
        p = ROOT / rel
        if rel.startswith("tests/fixtures/") or p.suffix not in (".py", ".json", ".md", ".toml", ".txt", ".ps1"):
            continue
        try:
            if p.stat().st_size > 2_000_000:
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        seen += 1
        if WEBHOOK_RE.search(text) or USERID_RE.search(text):
            hits.append(rel)
    assert seen > 50 and hits == []
    assert WEBHOOK_RE.search("discord.com/api/web" + "hooks/123456789/" + "x" * 40)  # 形の検査そのものが効く
    assert USERID_RE.search(" U" + "0f" * 16 + " ")
