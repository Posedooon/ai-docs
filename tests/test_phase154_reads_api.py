"""phase154 /api/reads(読みのボタン)の受け口と、カード・「自分の馬券」のページの節。一時のサーバーと一時のファイルだけ(本物の reads.jsonl には書かない)。"""
import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from keiba_ai import user_bets as ub
from keiba_ai import user_reads as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import site_reads  # noqa: E402
import site_server  # noqa: E402

RID = "202605040812"
READ = {"rid": RID, "kind": "jra", "date": "2026-10-25", "shape": "前残り", "upset": "固い", "horses": {"3": "来る", "5": "飛ぶ"}}
BET = {"rid": RID, "kind": "jra", "date": "2026-10-25", "bet_type": "単勝", "method": "通常", "nums": [3], "unit_yen": 100}


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    monkeypatch.setattr(site_server, "mark_late", lambda rec, now, lookup=None: {**rec, "post_time_server": None})
    servers = []

    def start(**kw):
        base = tmp_path / f"s{len(servers)}"
        (base / "site").mkdir(parents=True)
        (base / "site" / "index.html").write_text("hi", encoding="utf-8")
        kw.setdefault("post_min_sec", 0)
        s = site_server.make_server(0, base / "site", bets_path=base / "bets" / "bets.jsonl", **kw)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return f"http://127.0.0.1:{s.server_address[1]}", base

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def _req(url, method="GET", body=None, headers=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    h = {"Content-Type": "application/json", **(headers or {})}
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=10)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except ValueError:
            return exc.code, {"raw": raw}


def test_roundtrip_and_place(srv):
    url, base = srv()
    reads = base / "reads" / "reads.jsonl"  # bets の隣。本物の data/reads ではない
    assert _req(url + f"/api/reads?rid={RID}") == (200, {"read": None})
    code, j = _req(url + "/api/reads", "POST", {**READ, "note": "捨てる", "late": False})
    assert code == 200 and j["read"]["shape"] == "前残り" and "note" not in j["read"] and reads.exists()
    code, j = _req(url + "/api/reads", "POST", {**READ, "shape": None, "upset": None, "horses": {}})  # 取り消しの行
    assert code == 200
    code, j = _req(url + f"/api/reads?rid={RID}")
    assert code == 200 and ur.is_empty(j["read"]) and len(reads.read_text(encoding="utf-8").splitlines()) == 2
    assert _req(url + "/api/reads")[0] == 400  # GET は rid が要る
    assert not (base / "bets" / "bets.jsonl").exists()  # 購入の記録には書かない


@pytest.mark.parametrize("bad", [{"shape": "逃げ"}, {"upset": "x"}, {"horses": {"0": "来る"}}, {"horses": {"19": "来る"}},
                                 {"horses": {"1": "多分"}}, {"horses": [3]}, {"kind": "nar"}, {"rid": "../x"}])
def test_rejects_bad_words_and_numbers(srv, bad):
    url, base = srv()
    code, j = _req(url + "/api/reads", "POST", {**READ, **bad})
    assert code == 400 and j["error"] and not (base / "reads" / "reads.jsonl").exists()


def test_same_guards_as_bets(srv):
    url, base = srv()
    assert _req(url + "/api/reads", "POST", {**READ, "pad": "x" * 9000})[0] == 413
    assert _req(url + "/api/reads", "POST", READ, headers={"Origin": "https://evil.example"})[0] == 403
    assert _req(url + "/api/reads", "POST", READ, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _req(url + "/api/reads", "POST", READ, headers={"Content-Type": "text/plain"})[0] == 415
    assert _req(url + "/api/reads", "POST", READ, headers={"Host": "evil.example"})[0] == 421
    assert _req(url + "/api/reads", "POST", raw=b"{not json")[0] == 400
    assert not (base / "reads" / "reads.jsonl").exists()


def test_limits_are_shared_with_bets(srv):
    url, base = srv(post_day_limit=2)
    assert _req(url + "/api/bets", "POST", BET)[0] == 200
    assert _req(url + "/api/reads", "POST", READ)[0] == 200
    code, j = _req(url + "/api/reads", "POST", READ)
    assert code == 429 and "上限(2 件)" in j["error"]
    assert len((base / "reads" / "reads.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_mark_late_by_server_time():
    rec = ur.validate(READ)
    post = lambda k, r, d: "2026-10-25T15:45:00+09:00"  # noqa: E731
    assert site_server.mark_late(rec, datetime(2026, 10, 25, 15, 46, tzinfo=ub.JST), lookup=post)["late"] is True
    assert site_server.mark_late(rec, datetime(2026, 10, 25, 15, 30, tzinfo=ub.JST), lookup=post)["late"] is False


def test_default_reads_path_is_next_to_bets(tmp_path):
    s = site_server.make_server(0, tmp_path, bets_path=tmp_path / "b" / "bets.jsonl")
    try:
        assert s.RequestHandlerClass.keywords == {"directory": str(tmp_path)}
        assert s.RequestHandlerClass.func.reads_path == tmp_path / "reads" / "reads.jsonl"
        assert site_server.NoCacheHandler.reads_path == site_server.ROOT / "data" / "reads" / "reads.jsonl"
    finally:
        s.server_close()


# ---- カード・ページ ----
HORSES = [{"num": 3, "frame": 2, "name": "アア", "scratched": False}, {"num": 5, "frame": 3, "name": "イイ", "scratched": True}]


def test_card_and_page_js():
    ctx = {"rid": RID, "kind": "jra", "date": "2026-10-25", "post_time": "2026-10-25 15:45"}
    html = site_reads.card_for(ctx, HORSES, open_form=True)
    assert "data-read=" in html and "2026-10-25T15:45:00+09:00" in html and "mybets.html#reads" in html and "アア" in html
    after = site_reads.card_for(ctx, HORSES, open_form=False)  # 結果の取り込みの後は「見返し」のカード(phase159)
    assert "data-read=" not in after and "data-review=" in after
    iso = site_reads.card_for({**ctx, "post_time": "2026-10-25T15:45:00+09:00"}, HORSES, open_form=True)
    assert "2026-10-25T15:45:00+09:00" in iso
    import build_site
    assert "/api/reads" in build_site.page("t", html) and "/api/reads" not in build_site.page("t", "<p>x</p>")
    for word in ("前残り", "差し", "荒れる", "固い", "来る", "飛ぶ"):
        assert word in site_reads.READ_JS


def test_mybets_section():
    import build_site
    import site_bets
    f = ur.race_facts([(1, 1, 2.5, "1"), (2, 2, 4.0, "2"), (3, 3, 6.0, "3"), (4, 4, 10.0, "4")])
    res = ur.judge(ur.validate({**READ, "horses": {"1": "来る", "4": "飛ぶ"}}), f)
    settled = {"races": {RID: {"kind": "jra", "date": "2026-10-25", **res}, "202665102512": {"kind": "nar", "settled": False}},
               "late": {"jra": 1}}
    sec = site_reads.section_html(settled)
    assert "id='reads'" in sec and "読みの答え合わせ" in sec and "まだ少ない" in sec and "100.0%" in sec
    assert "発走後の記録 1 件" in sec and "結果待ち 1 レース" in sec and "2026-10-19" in sec
    page = site_bets.mybets_page(build_site.page, [], {}, reads=sec)
    assert "読みの答え合わせ" in page and "data-read=" not in page and "data-bet=" not in page and "/api/reads" not in page
    assert "読みの記録はまだ無い" in site_reads.section_html({}, reviews=[])
