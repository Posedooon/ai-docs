"""phase159 /api/review(見返しのタグ)の受け口と、カード・「自分の馬券」のページの節。一時のサーバーと一時のファイルだけ(本物の review.jsonl には書かない)。"""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from keiba_ai import user_reads as ur

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import site_reads  # noqa: E402
import site_server  # noqa: E402

RID = "202605040812"
REVIEW = {"rid": RID, "kind": "jra", "date": "2026-10-25", "shape": "前残り", "horses": {"3": "持ったまま"}}
READ = {"rid": RID, "kind": "jra", "date": "2026-10-25", "shape": "差し", "upset": "固い", "horses": {"3": "来る"}}


@pytest.fixture()
def srv(tmp_path, monkeypatch):
    monkeypatch.setattr(site_server, "mark_late", lambda rec, now, lookup=None: {**rec, "post_time_server": None})
    servers = []

    def start(**kw):
        base = tmp_path / f"s{len(servers)}"
        (base / "site").mkdir(parents=True)
        kw.setdefault("post_min_sec", 0)
        s = site_server.make_server(0, base / "site", bets_path=base / "bets" / "bets.jsonl", **kw)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return f"http://127.0.0.1:{s.server_address[1]}", base

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def _req(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"Content-Type": "application/json", **(headers or {})}
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=10)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except ValueError:
            return exc.code, {"raw": raw}  # 421 は http.server の HTML


def test_validate_review_words_and_shape():
    rec = ur.validate_review({**REVIEW, "upset": "荒れる", "note": "捨てる", "horses": {"3": "持ったまま", "5": ""}})
    assert rec["shape"] == "前残り" and rec["horses"] == {"3": "持ったまま"} and "upset" not in rec and "note" not in rec and "late" not in rec
    assert ur.is_empty_review(ur.validate_review({**REVIEW, "shape": None, "horses": {}}))
    for bad in ({"shape": "逃げ"}, {"horses": {"3": "来る"}}, {"horses": {"0": "持ったまま"}}, {"horses": [3]}, {"kind": "nar"}, {"rid": "x"}):
        with pytest.raises(ur.ReadError):
            ur.validate_review({**REVIEW, **bad})


def test_roundtrip_place_and_guards(srv):
    url, base = srv()
    path = base / "reads" / "review.jsonl"  # reads の隣。本物の data/reads ではない
    assert _req(url + f"/api/review?rid={RID}") == (200, {"review": None})
    code, j = _req(url + "/api/review", "POST", REVIEW)
    assert code == 200 and j["review"]["shape"] == "前残り" and j["review"]["horses"] == {"3": "持ったまま"} and path.exists()
    assert not (base / "reads" / "reads.jsonl").exists() and not (base / "bets" / "bets.jsonl").exists()  # 読み・購入の記録には書かない
    assert _req(url + "/api/review", "POST", {**REVIEW, "shape": None, "horses": {}})[0] == 200  # 取り消しの行
    code, j = _req(url + f"/api/review?rid={RID}")
    assert code == 200 and ur.is_empty_review(j["review"]) and len(path.read_text(encoding="utf-8").splitlines()) == 2
    assert _req(url + "/api/review", "POST", {**REVIEW, "horses": {"3": "来る"}})[0] == 400
    assert _req(url + "/api/review", "POST", REVIEW, headers={"Origin": "https://evil.example"})[0] == 403
    assert _req(url + "/api/review", "POST", REVIEW, headers={"Content-Type": "text/plain"})[0] == 415
    assert _req(url + "/api/review", "POST", REVIEW, headers={"Host": "evil.example"})[0] == 421
    assert _req(url + "/api/review")[0] == 400  # GET は rid が要る


def test_limits_are_shared(srv):
    url, base = srv(post_day_limit=2)
    assert _req(url + "/api/reads", "POST", READ)[0] == 200
    assert _req(url + "/api/review", "POST", REVIEW)[0] == 200
    assert _req(url + "/api/review", "POST", REVIEW)[0] == 429


def test_summary_and_section():
    facts = ur.race_facts([(1, 1, 2.5, "1-1"), (2, 2, 4.0, "4-4"), (3, 3, 6.0, "2-2"), (4, 4, 10.0, "3-3")])
    res = ur.judge(ur.validate(READ), facts)  # 事前の読み「差し」、自動の判定は前残り(1〜3 着の 4 角が前)
    assert res["shape"]["actual"] == "前残り" and res["shape"]["read"] == "差し"
    settled = {"races": {RID: {"kind": "jra", "date": "2026-10-25", **res}}, "late": {}}
    reviews = [ur.validate_review({**REVIEW, "horses": {}}), ur.validate_review(REVIEW),  # 最後の 1 行が有効
               ur.validate_review({**REVIEW, "rid": "202665102512", "kind": "nar", "shape": "差し", "horses": {"1": "持ったまま", "2": "持ったまま"}})]
    s = ur.review_summary(reviews, settled)
    assert s["jra"] == {"races": 1, "shape": {"前残り": 1, "差し": 0}, "held": 1, "auto": {"n": 1, "agree": 1}, "pre": {"n": 1, "agree": 0}}
    assert s["nar"]["held"] == 2 and s["nar"]["auto"] == {"n": 0, "agree": 0}
    reviews.append(ur.validate_review({**REVIEW, "shape": None, "horses": {}}))  # 取り消し
    assert "jra" not in ur.review_summary(reviews, settled)
    sec = site_reads.section_html(settled, reviews=reviews[:3])
    assert "id='review'" in sec and "見返しのタグ" in sec and "1/1" in sec and "0/1" in sec and "2 頭" in sec and "まだ少ない" in sec
    assert "見返しのタグはまだ無い" in site_reads.section_html({}, reviews=[])


def test_card_and_js():
    horses = [{"num": 3, "frame": 2, "name": "アア", "scratched": False}, {"num": 5, "frame": 3, "name": "イイ", "scratched": True}]
    html = site_reads.review_card({"rid": RID, "kind": "jra", "date": "2026-10-25"}, horses)
    assert "data-review=" in html and "mybets.html#review" in html and "アア" in html
    import build_site
    page = build_site.page("t", html)
    assert "/api/review" in page and "/api/reads" not in page and "持ったまま" in site_reads.REVIEW_JS
    assert "/api/review" not in build_site.page("t", "<p>x</p>")
