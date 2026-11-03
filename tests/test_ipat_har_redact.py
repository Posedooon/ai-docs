"""phase187 段 1: HAR から認証の値を消す道具(作り物の HAR だけ)。"""
import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ipat_har_redact as m  # noqa: E402

SECRETS = {"IPAT_INET_ID": "Ab3dEf7h", "IPAT_SUBSCRIBER": "51234987", "IPAT_PIN": "8642", "IPAT_PARS": "9753"}


def har():
    page = "<input name=x value='51234987'> 加入者 ab3def7h"
    return {"log": {"entries": [
        {"request": {"url": "https://example.test/login?inet=Ab3dEf7h",
                     "headers": [{"name": "Cookie", "value": "sid=zzz"}, {"name": "Accept", "value": "*/*"}],
                     "cookies": [{"name": "sid", "value": "zzz"}],
                     "postData": {"text": "i=51234987&p=8642&r=9753&memo=a%2Fb", "params": [{"name": "p", "value": "8642"}]}},
         "response": {"headers": [{"name": "Set-Cookie", "value": "sid=yyy"}], "cookies": [],
                      "content": {"text": base64.b64encode(page.encode()).decode(), "encoding": "base64"}},
         "timings": {"wait": 12.975300001, "send": 0.5}},
        {"request": {"url": "https://example.test/img.png", "headers": []},
         "response": {"headers": [], "content": {"text": base64.b64encode(b"\x89PNG\xff\xfe").decode(), "encoding": "base64"}}},
    ]}}


def test_redact_removes_all_and_keeps_shape():
    out, counts = m.redact(har(), SECRETS)
    text = json.dumps(out, ensure_ascii=False)
    assert m.leaks(text, SECRETS) == []
    e = out["log"]["entries"][0]
    assert e["request"]["url"].endswith("inet={{IPAT_INET_ID}}")
    assert e["request"]["postData"]["text"] == "i={{IPAT_SUBSCRIBER}}&p={{IPAT_PIN}}&r={{IPAT_PARS}}&memo=a%2Fb"
    assert e["request"]["headers"][0]["value"] == m.REDACTED and e["request"]["headers"][1]["value"] == "*/*"
    assert e["response"]["headers"][0]["value"] == m.REDACTED and e["request"]["cookies"][0]["value"] == m.REDACTED
    assert "{{IPAT_INET_ID}}" in e["response"]["content"]["text"]  # 小文字の形も消える・base64 の本文は戻して消す
    assert out["log"]["entries"][1]["response"]["content"]["encoding"] == "base64"  # 画像はそのまま
    assert counts["{{IPAT_PIN}}"] == 2
    assert e["timings"] == {"wait": m.NUM_MARK, "send": 0.5}  # 時間の数値に偶然同じ並び(9753)があれば数値ごと消す
    assert counts[m.NUM_MARK] == 1


def test_main_shows_only_where_when_left(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "OUT_DIR", tmp_path / "cap")
    monkeypatch.setattr(m, "redact", lambda h, s: (h, {}))  # 消し損ねたとき
    src = tmp_path / "raw.har"
    src.write_text(json.dumps(har()), encoding="utf-8")
    with pytest.raises(SystemExit) as ex:
        m.main([str(src), "--name", "t2"], ask=lambda p: SECRETS[p[:-2]])
    msg = str(ex.value)
    assert "IPAT_PARS: log.entries[0].timings.wait(float)" in msg and m.leaks(msg, SECRETS) == []
    assert not (tmp_path / "cap").exists()


def test_main_writes_only_redacted_and_prints_no_values(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(m, "OUT_DIR", tmp_path / "cap")
    src = tmp_path / "raw.har"
    src.write_text(json.dumps(har()), encoding="utf-8")
    m.main([str(src), "--name", "t1"], ask=lambda p: SECRETS[p[:-2]])
    written = (tmp_path / "cap" / "t1.redacted.har").read_text(encoding="utf-8")
    shown = capsys.readouterr().out
    assert m.leaks(written, SECRETS) == [] and m.leaks(shown, SECRETS) == []


def test_main_refuses_bad_name(tmp_path):
    src = tmp_path / "raw.har"
    src.write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit):
        m.main([str(src), "--name", "../x"], ask=lambda p: "v")
