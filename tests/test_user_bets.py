"""自分の馬券の記録(phase126)のテスト: 組の展開・検査・精算・集計・サーバーの口・サイトのカード。ネットワークにはアクセスしない。"""
import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from keiba_ai import user_bets as ub

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bets_settle  # noqa: E402
import site_bets  # noqa: E402
import site_server  # noqa: E402


def test_expand_counts_and_keys():
    assert ub.expand("単勝", "通常", [5]) == [(5,)]
    assert ub.expand("馬連", "通常", [9, 3]) == [(3, 9)]  # 順序の無い券種は小さい順
    assert ub.expand("馬単", "通常", [9, 3]) == [(9, 3)]  # 順序のある券種は押した順
    assert len(ub.expand("馬連", "ボックス", [1, 2, 3, 4])) == 6
    assert len(ub.expand("馬単", "ボックス", [1, 2, 3, 4])) == 12
    assert len(ub.expand("3連複", "ボックス", [1, 2, 3, 4, 5])) == 10
    assert len(ub.expand("3連単", "流し", [2, 3, 4, 5], axis=[1])) == 12 and ub.expand("3連単", "流し", [2, 3], axis=[1])[0] == (1, 2, 3)
    assert len(ub.expand("3連複", "流し", [3, 4, 5, 6], axis=[1])) == 6 and ub.expand("3連複", "流し", [9, 4], axis=[7]) == [(4, 7, 9)]
    assert ub.expand("3連複", "流し", [3, 4, 5], axis=[1, 2]) == [(1, 2, 3), (1, 2, 4), (1, 2, 5)]
    assert ub.expand("ワイド", "流し", [2, 3], axis=[8]) == [(2, 8), (3, 8)]
    assert ub.expand("枠連", "ボックス", [1, 8]) == [(1, 8)]
    assert ub.combo_key((4, 9, 3)) == "4-9-3"


def test_expand_multi_phase161():
    assert sorted(ub.expand("馬単", "流し", [2, 3, 4], axis=[1], multi=True)) == sorted(
        [(1, 2), (2, 1), (1, 3), (3, 1), (1, 4), (4, 1)])
    assert len(ub.expand("3連単", "流し", [2, 3, 4, 5, 6], axis=[1], multi=True)) == 60
    c = ub.expand("3連単", "流し", [3, 4, 5, 6], axis=[1, 2], multi=True)
    assert len(c) == 24 and len(set(c)) == 24 and (3, 2, 1) in c
    for args in (("馬連", "流し", [2, 3], [1]), ("馬単", "ボックス", [1, 2], []), ("馬単", "通常", [1, 2], [])):
        with pytest.raises(ub.BetError):
            ub.expand(*args, multi=True)
    rec = ub.validate(_payload(bet_type="馬単", method="流し", axis=[1], nums=[2, 3], multi=True))
    assert rec["multi"] is True and rec["points"] == 4
    assert "multi" not in ub.validate(_payload())
    with pytest.raises(ub.BetError):
        ub.validate(_payload(bet_type="馬単", method="流し", axis=[1], nums=[2, 3], multi="yes"))
    hit = ub.settle(rec, [("馬単", "3-1", 1500)])
    assert hit["settled"] and hit["hit"] == 1 and hit["payout_yen"] == 1500 * rec["unit_yen"] // 100


@pytest.mark.parametrize("args", [
    ("馬連", "通常", [1]), ("馬連", "通常", [1, 1]), ("単勝", "ボックス", [1, 2]), ("3連複", "流し", [2, 3]),  # 軸なし
    ("馬連", "流し", [2, 3], [1, 4]), ("枠連", "通常", [1, 9]), ("馬連", "通常", [1, 2], [1]), ("馬連", "フォーメーション", [1, 2]),
    ("単勝", "通常", [0]), ("単勝", "通常", [19]), ("単勝", "通常", ["5"]), ("単勝", "通常", [True]), ("応援", "通常", [1]),
])
def test_expand_rejects(args):
    with pytest.raises(ub.BetError):
        ub.expand(*args)


def _payload(**kw):
    base = {"rid": "202605040812", "kind": "jra", "date": "2026-10-25", "track": "東京", "r": 12, "bet_type": "ワイド", "method": "ボックス",
            "nums": [3, 4, 9], "unit_yen": 200, "tags": ["展開・逃げ候補"], "note": "逃げ候補が 3 頭", "post_time": "2026-10-25 15:45",
            "context": {"verdict": "買い", "pick": "アア", "pick_num": 4, "secret": "x"}}
    base.update(kw)
    return base


def test_validate_adds_auto_fields():
    now = datetime(2026, 10, 25, 15, 30, tzinfo=ub.JST)
    rec = ub.validate(_payload(), now=now)
    assert rec["points"] == 3 and rec["total_yen"] == 600 and rec["minutes_to_post"] == 15 and rec["ts"] == "2026-10-25 15:30:00"
    assert rec["context"] == {"verdict": "買い", "pick": "アア", "pick_num": 4} and len(rec["id"]) == 12
    assert ub.validate(_payload(post_time=None), now=now)["minutes_to_post"] is None


@pytest.mark.parametrize("kw", [
    {"rid": "x"}, {"kind": "abc"}, {"unit_yen": 150}, {"unit_yen": 0}, {"unit_yen": "100"}, {"unit_yen": 1_000_000},
    {"tags": ["なんとなく"]}, {"note": "a" * 2001}, {"method": "x"}, {"bet_type": "3連単", "method": "ボックス", "nums": list(range(1, 8))},  # 210 点
])
def test_validate_rejects(kw):
    with pytest.raises(ub.BetError):
        ub.validate(_payload(**kw))


def test_append_load_void_and_settle(tmp_path):
    p = tmp_path / "bets.jsonl"
    a = ub.validate(_payload())
    b = ub.validate(_payload(bet_type="3連単", method="流し", axis=[4], nums=[9, 3], unit_yen=100))
    c = ub.validate(_payload(rid="202605040811", bet_type="単勝", method="通常", nums=[4]))
    for r in (a, b, c):
        ub.append(p, r)
    ub.append(p, ub.void_record(c["id"]))
    p.write_text(p.read_text(encoding="utf-8") + "{broken\n", encoding="utf-8")  # 壊れた行は飛ばす
    assert [r["id"] for r in ub.load(p)] == [a["id"], b["id"]] and ub.load(p, "202605040811") == []
    pays = [("3連単", "4-9-3", 4310), ("3連複", "3-4-9", 920), ("ワイド", "3-4", 270), ("ワイド", "3-9", 570), ("ワイド", "4-9", 280), ("単勝", "4", 250)]
    sa = ub.settle(a, pays)
    assert sa["settled"] and sa["hit"] == 3 and sa["payout_yen"] == (270 + 570 + 280) * 2 and sa["profit"] == 2240 - 600
    sb = ub.settle(b, pays)
    assert sb["hit"] == 1 and sb["payout_yen"] == 4310 and sb["cost"] == 200 and sb["hits"] == ["4-9-3"]
    assert ub.settle(a, [])["settled"] is False
    assert ub.settle(c, pays)["payout_yen"] == 500  # 単勝 4 を 200 円
    s = ub.summarize([a, b], {a["id"]: sa, b["id"]: sb})
    assert s["all"]["n"] == 2 and s["all"]["cost"] == 800 and s["all"]["payout"] == 2240 + 4310 and s["all"]["hit"] == 2
    assert "2026-10-19" in s["week"] and s["bet_type"]["ワイド"]["roi"] == pytest.approx(2240 / 600)


def test_phase158_wallet_validate_and_group():
    """phase158: wallet は paper / real / 無し。無い行は鍵を付けず「区別なし」に数える。"""
    assert ub.validate(_payload(wallet="paper"))["wallet"] == "paper"
    assert ub.validate(_payload(wallet="real"))["wallet"] == "real"
    assert "wallet" not in ub.validate(_payload())
    with pytest.raises(ub.BetError):
        ub.validate(_payload(wallet="bank"))
    a, b, c = ub.validate(_payload(wallet="paper")), ub.validate(_payload(wallet="real")), ub.validate(_payload())
    s = ub.summarize([a, b, c], {})
    assert set(s["wallet"]) == {"仮想", "実際に買った", "区別なし"} and s["wallet"]["仮想"]["n"] == 1


def test_phase158_verify_stats():
    """複勝 3 件(100 円・的中 150 円 / 100 円・不的中 / 200 円 × 1 点・的中 2 倍)、ワイド 1 件、late 1 件、実際の財布 1 件は入れない。"""
    def fuku(unit, wallet="paper", **kw):
        return ub.validate(_payload(bet_type="複勝", method="通常", nums=[4], unit_yen=unit, wallet=wallet, **kw))
    r1, r2, r3 = fuku(100), fuku(100), fuku(200)
    w = ub.validate(_payload(wallet="paper"))  # ワイド BOX 3 点 × 200 円
    late = {**fuku(100), "late": True}
    real = fuku(100, wallet="real")
    hit = [("複勝", "4", 150), ("ワイド", "3-4", 270)]
    miss = [("複勝", "9", 150), ("ワイド", "1-2", 270)]
    settled = {r1["id"]: ub.settle(r1, hit), r2["id"]: ub.settle(r2, miss), r3["id"]: ub.settle(r3, [("複勝", "4", 200)]),
               w["id"]: ub.settle(w, hit), late["id"]: ub.settle(late, hit), real["id"]: ub.settle(real, hit)}
    v = ub.verify_stats([r1, r2, r3, w, late, real], settled)
    f = v["複勝"]
    assert f["n"] == 3 and f["settled"] == 3 and f["points"] == 3 and f["cost"] == 400 and f["payout"] == 150 + 0 + 400
    roi = 550 / 400
    assert f["roi"] == pytest.approx(roi)
    se = ((100 ** 2 * (1.5 - roi) ** 2 + 100 ** 2 * (0 - roi) ** 2 + 200 ** 2 * (2.0 - roi) ** 2) ** 0.5) / 400
    assert f["se"] == pytest.approx(se) and f["need_points"] is None  # 30 件未満
    assert v["ワイド"]["settled"] == 1 and v["ワイド"]["points"] == 3 and v["ワイド"]["payout"] == 540 and v["ワイド"]["roi"] == pytest.approx(0.9)
    many = [fuku(100) for _ in range(30)]
    st = {r["id"]: ub.settle(r, hit if i % 2 else miss) for i, r in enumerate(many)}
    m = ub.verify_stats(many, st)["複勝"]
    assert m["settled"] == 30 and m["points"] == 30 and m["sd_point"] == pytest.approx(m["se"] * 30 ** 0.5)
    assert m["need_points"] == __import__("math").ceil((m["sd_point"] / ub.TARGET_SE) ** 2) > 0


def test_o6_refund_special_and_late():
    """phase132 O-6: 取消の馬を含む組は返還、券種の払戻の行が無ければ未精算、発走後の記録は回収率に入れない。"""
    a = ub.validate(_payload())  # ワイド BOX 3,4,9(3 点、200 円)
    pays = [("ワイド", "3-9", 570), ("単勝", "3", 250)]
    s = ub.settle(a, pays, scratched={4})
    assert s["settled"] and s["refund_yen"] == 400 and s["cost"] == 200 and s["payout_yen"] == 1140 and s["profit"] == 940
    s2 = ub.settle(a, [("単勝", "3", 250)])  # ワイドの払戻の行が 1 つも無い(発売なし・特払いなど)
    assert s2["settled"] is False and "払戻の行が無い" in s2["reason"]
    w = ub.validate(_payload(bet_type="枠連", method="通常", nums=[2, 4]))
    assert ub.settle(w, [("枠連", "2-4", 900)], scratched={4})["refund_yen"] == 0  # 枠連は枠番なので返還を判定しない
    late = {**ub.validate(_payload()), "late": True}
    summ = ub.summarize([a, late], {a["id"]: s, late["id"]: s})
    assert summ["all"]["n"] == 1 and summ["all"]["late"] == 1 and summ["all"]["cost"] == 200


def test_o6_mark_late_uses_server_post_time():
    from datetime import datetime
    rec = {"rid": "202605040812", "kind": "jra", "date": "2026-10-25"}
    now = datetime(2026, 10, 25, 15, 46, tzinfo=ub.JST)
    out = site_server.mark_late(rec, now, lookup=lambda k, r, d: "2026-10-25T15:45:00+09:00")
    assert out["late"] is True and out["post_time_server"] == "2026-10-25T15:45:00+09:00"
    assert site_server.mark_late(rec, now.replace(minute=30), lookup=lambda k, r, d: "2026-10-25T15:45:00+09:00")["late"] is False
    assert "late" not in site_server.mark_late(rec, now, lookup=lambda k, r, d: None)  # 分からなければ付けない


def test_bets_settle_script(tmp_path):
    p = tmp_path / "bets.jsonl"
    ub.append(p, ub.validate(_payload()))
    ub.append(p, ub.validate(_payload(rid="202665102512", kind="nar", bet_type="単勝", method="通常", nums=[5])))
    ub.append(p, ub.validate(_payload(rid="202605040899")))  # 払戻がまだ無い
    jra, nar = tmp_path / "k.db", tmp_path / "n.db"
    for db, rows in ((jra, [("202605040812", "ワイド", "3-4", 270)]), (nar, [("202665102512", "単勝", "5", 720)])):
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)")
        c.executemany("INSERT INTO payouts VALUES (?,?,?,?,NULL)", rows)
        c.commit()
        c.close()
    out = bets_settle.run(p, {"jra": jra, "nar": nar}, tmp_path / "settled.json")
    assert out["bets"] == 3 and out["settled"] == 2
    settled = json.loads((tmp_path / "settled.json").read_text(encoding="utf-8"))
    assert [v["payout_yen"] for v in settled.values()] == [540, 1440, 0] and settled[list(settled)[2]]["settled"] is False


def _start(tmp_path, **kw):
    site = tmp_path / "site"
    site.mkdir(parents=True, exist_ok=True)
    (site / "index.html").write_text("hi", encoding="utf-8")
    bets = tmp_path / "bets" / "bets.jsonl"
    srv = site_server.make_server(0, site, bets_path=bets, **kw)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", bets


@pytest.fixture()
def server(tmp_path):
    srv, url, bets = _start(tmp_path, post_min_sec=0)
    yield url, bets
    srv.shutdown()


def _req(url, method="GET", body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-Bet-Token"] = token
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=headers))
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except ValueError:
            return exc.code, {"raw": raw}


def test_server_api_size_and_roundtrip(server):
    url, bets = server
    assert urllib.request.urlopen(url + "/index.html").read() == b"hi"
    assert _req(url + "/api/bets?rid=202605040812", token="old")[0] == 200  # phase148: 合言葉は要らない(古いページが送るヘッダは無視)
    code, j = _req(url + "/api/bets?rid=202605040812")
    assert code == 200 and j["bets"] == [] and "印" in j["tags"]
    code, j = _req(url + "/api/bets", "POST", _payload())
    assert code == 200 and j["bet"]["points"] == 3 and bets.exists()
    code, j = _req(url + "/api/bets", "POST", _payload(unit_yen=1))
    assert code == 400 and "100 円単位" in j["error"]
    assert _req(url + "/api/bets", "POST", {**_payload(), "note": "x" * 9000})[0] == 413
    code, j = _req(url + "/api/bets?rid=202605040812")
    assert code == 200 and len(j["bets"]) == 1 and j["bets"][0]["result"] is None
    bid = j["bets"][0]["id"]
    assert _req(url + "/api/bets", "POST", {"void_of": bid})[0] == 200
    assert _req(url + "/api/bets?rid=202605040812")[1]["bets"] == []
    assert _req(url + "/api/other", "POST", {})[0] == 404
    assert "\n" not in open(bets, encoding="utf-8").read().strip().split("\n")[0].replace("\\n", "")  # 1 行 1 件


def test_server_post_limits(tmp_path):
    """phase148: POST は間隔の下限と 1 日の件数の上限で 429。GET は数えない。断った POST は書かない。"""
    srv, url, bets = _start(tmp_path, post_min_sec=60)
    try:
        assert _req(url + "/api/bets", "POST", _payload())[0] == 200
        code, j = _req(url + "/api/bets", "POST", _payload())
        assert code == 429 and "秒に 1 回" in j["error"]
        assert _req(url + "/api/bets?rid=202605040812")[0] == 200
        assert len(bets.read_text(encoding="utf-8").strip().splitlines()) == 1
    finally:
        srv.shutdown()
    srv, url, bets = _start(tmp_path / "b", post_min_sec=0, post_day_limit=2)
    try:
        assert _req(url + "/api/bets", "POST", _payload(unit_yen=1))[0] == 400  # 書かなかった POST は件数に数えない
        assert _req(url + "/api/bets", "POST", _payload())[0] == 200
        bid = _req(url + "/api/bets?rid=202605040812")[1]["bets"][0]["id"]
        assert _req(url + "/api/bets", "POST", {"void_of": bid})[0] == 200  # 取り消しの行も 1 件
        code, j = _req(url + "/api/bets", "POST", _payload())
        assert code == 429 and "上限(2 件)" in j["error"]
        assert len(bets.read_text(encoding="utf-8").strip().splitlines()) == 2
    finally:
        srv.shutdown()


def test_site_card_and_page(monkeypatch, tmp_path):
    rec = ub.validate(_payload())
    settled = {rec["id"]: ub.settle(rec, [("ワイド", "3-4", 270)])}
    monkeypatch.setattr(site_bets, "CACHE", ([rec], settled))
    horses = [{"num": 3, "frame": 2, "name": "アア", "scratched": False}, {"num": 4, "frame": 2, "name": "イイ", "scratched": True}]
    ctx = {"rid": "202605040812", "kind": "jra", "date": "2026-10-25", "track": "東京", "r": 12, "post_time": "2026-10-25 15:45", "context": {"verdict": "買い"}}
    html = site_bets.card_for(ctx, horses, open_form=True)
    assert "data-bet=" in html and "的中 540円" in html and "BOX 3,4,9" in html and "&quot;open&quot;: true" in html
    assert "bet-formslot" in html and "逃げ候補が 3 頭" in html
    html2 = site_bets.card_for({**ctx, "rid": "202605040801"}, horses, open_form=False)
    assert "記録はまだ無い" in html2 and "&quot;open&quot;: false" in html2
    import build_site
    page = site_bets.mybets_page(build_site.page, [rec], settled)
    assert "自分の馬券" in page and "90.0%" in page and "race_202605040812.html" in page and "mybets.html" in page
    assert "財布ごと" in page and "区別なし" in page and "確かめ(仮想の複勝・ワイド)" in page and "まだ少ない" in page  # phase158
    paper = ub.validate(_payload(bet_type="複勝", method="通常", nums=[3], unit_yen=100, wallet="paper"))
    page2 = site_bets.mybets_page(build_site.page, [paper], {paper["id"]: ub.settle(paper, [("複勝", "3", 150)])})
    assert "150.0%" in page2 and ">仮想<" in page2 and "wallet:wallet" in site_bets.BET_JS and "bet_wallet" in site_bets.BET_JS
    assert "data-bet=" not in page and "bet_token" not in page  # 一覧のページにはフォームの JS を入れない
    assert "X-Bet-Token" not in site_bets.BET_JS and "prompt(" not in site_bets.BET_JS  # phase148: 合言葉を聞かない
