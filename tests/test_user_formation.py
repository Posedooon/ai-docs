"""自分の馬券のフォーメーション(phase261)のテスト: 組の展開・検査・精算・サーバーの口・一覧の表示。ネットワークにはアクセスしない。"""
import json
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime

import pytest

from keiba_ai import user_bets as ub
from keiba_ai import user_formation as uf

import bets_settle
import site_bets
import site_server

NOW = datetime(2026, 10, 25, 15, 30, tzinfo=ub.JST)
A5 = [1, 2, 3, 4, 5]


def _payload(**kw):
    base = {"rid": "202605040812", "kind": "jra", "date": "2026-10-25", "track": "東京", "r": 12, "bet_type": "3連単", "method": uf.METHOD,
            "legs": [[1, 2], [1, 2, 3], [1, 2, 3, 4]], "nums": [1, 2, 3, 4], "axis": [], "multi": False, "unit_yen": 100,
            "tags": ["印"], "note": "1 着は 1 か 2", "post_time": "2026-10-25 15:45", "wallet": "paper", "context": {"verdict": "買い"}}
    base.update(kw)
    return base


def test_expand_counts_and_order():
    assert uf.expand("3連単", [[1, 2], [1, 2, 3], [1, 2, 3, 4]]) == [
        (1, 2, 3), (1, 2, 4), (1, 3, 2), (1, 3, 4), (2, 1, 3), (2, 1, 4), (2, 3, 1), (2, 3, 4)]  # 着順どおり、同じ馬は 2 回使わない
    assert uf.expand("3連複", [[1, 2, 3, 4]] * 3) == [(1, 2, 3), (1, 2, 4), (1, 3, 4), (2, 3, 4)]  # 順序なしは同じ組を 1 回だけ
    assert uf.expand("3連複", [[1], [2, 3], [2, 3, 4, 5]]) == [(1, 2, 3), (1, 2, 4), (1, 2, 5), (1, 3, 4), (1, 3, 5)]
    assert uf.expand("馬連", [[1, 2], [2, 3]]) == [(1, 2), (1, 3), (2, 3)]
    assert uf.expand("馬連", [[2, 1], [3, 2]]) == uf.expand("馬連", [[1, 2], [2, 3]])  # 押した順によらない
    assert uf.expand("ワイド", [[3], [4, 9]]) == [(3, 4), (3, 9)]
    assert uf.expand("馬単", [[5], [1, 2, 3]]) == sorted(ub.expand("馬単", "流し", [1, 2, 3], axis=[5]))  # 1 列目が 1 頭 = 流し
    assert uf.expand("3連単", [A5, A5, A5]) == sorted(ub.expand("3連単", "ボックス", A5))  # 全部の列が同じ = ボックス
    assert uf.expand("3連複", [A5, A5, A5]) == sorted(ub.expand("3連複", "ボックス", A5))
    assert uf.expand("枠連", [[1, 2], [8]]) == [(1, 8), (2, 8)]


@pytest.mark.parametrize("bet_type, legs", [
    ("単勝", [[1]]), ("複勝", [[1], [2]]), ("応援", [[1], [2]]), (["馬連"], [[1], [2]]), (None, [[1], [2]]),
    ("馬連", [[1], [2], [3]]), ("3連単", [[1], [2]]), ("馬連", [1, 2]), ("馬連", None), ("馬連", "12"),
    ("馬連", [[1], []]), ("馬連", [[1, 1], [2]]), ("馬連", [[1], ["2"]]), ("馬連", [[1], [True]]), ("馬連", [[0], [2]]), ("馬連", [[1], [19]]),
    ("馬連", [[1], [1]]), ("3連複", [[1, 2], [1, 2], [1, 2]]), ("枠連", [[1], [9]]),
])
def test_expand_rejects(bet_type, legs):
    with pytest.raises(ub.BetError):
        uf.expand(bet_type, legs)


def test_validate_record_shape():
    rec = uf.validate(_payload(legs=[[2, 1], [3, 1, 2], [4, 3, 2, 1]], nums=[9]), now=NOW)  # 送られた nums は使わない
    assert rec["method"] == "フォーメーション" and rec["legs"] == [[1, 2], [1, 2, 3], [1, 2, 3, 4]]
    assert rec["nums"] == [1, 2, 3, 4] and rec["axis"] == [] and "multi" not in rec
    assert rec["points"] == 8 and rec["total_yen"] == 800 and rec["unit_yen"] == 100 and rec["wallet"] == "paper"
    assert rec["bet_type"] == "3連単" and rec["r"] == 12 and rec["minutes_to_post"] == 15 and rec["ts"] == "2026-10-25 15:30:00"
    assert rec["context"] == {"verdict": "買い"} and rec["tags"] == ["印"] and len(rec["id"]) == 12
    assert json.loads(ub._dumps(rec)) == rec  # 1 行の JSON にして戻せる
    wide = uf.validate(_payload(bet_type="ワイド", legs=[[3], [4, 9]], unit_yen=200), now=NOW)
    assert wide["points"] == 2 and wide["total_yen"] == 400 and wide["nums"] == [3, 4, 9]
    assert uf.validate(_payload(bet_type="馬単", legs=[list(range(1, 11)), list(range(1, 19))]))["points"] == 170


@pytest.mark.parametrize("kw", [
    {"legs": [list(range(1, 8))] * 3},  # 3連単 7 頭ずつ = 210 点
    {"bet_type": "馬単", "legs": [list(range(1, 16))] * 2},  # 210 点
    {"axis": [1]}, {"multi": True}, {"legs": None}, {"legs": [[1], [2]]}, {"bet_type": "単勝", "legs": [[1]]}, {"bet_type": "x"},
    {"rid": "x"}, {"kind": "nar"}, {"unit_yen": 150}, {"unit_yen": "100"}, {"tags": ["なんとなく"]}, {"note": "a" * 2001}, {"wallet": "x"},
    {"date": "2026-13-01"},
])
def test_validate_rejects(kw):
    with pytest.raises(ub.BetError):
        uf.validate(_payload(**kw))


def test_other_methods_pass_through():
    """フォーメーション以外は user_bets と同じ結果(検査・精算とも)。"""
    box = {"rid": "202605040812", "kind": "jra", "date": "2026-10-25", "track": "東京", "bet_type": "ワイド", "method": "ボックス",
           "nums": [3, 4, 9], "unit_yen": 200, "tags": ["直感"], "note": "", "post_time": "2026-10-25 15:45", "legs": [[1], [2]]}
    a, b = uf.validate(box, now=NOW), ub.validate(box, now=NOW)
    assert {**a, "id": ""} == {**b, "id": ""} and "legs" not in a
    multi = {**box, "bet_type": "馬単", "method": "流し", "axis": [1], "nums": [2, 3], "multi": True}
    assert uf.validate(multi, now=NOW)["points"] == 4
    pays = [("ワイド", "3-4", 270), ("ワイド", "3-9", 570)]
    assert uf.settle(a, pays, {9}) == ub.settle(a, pays, {9}) and uf.settle(a, []) == ub.settle(a, [])
    for bad in ("x", None, [1], {**box, "method": "x"}, {**box, "method": "通常"}):
        with pytest.raises(ub.BetError):
            uf.validate(bad)


def test_settle_hit_miss_and_unsettled():
    rec = uf.validate(_payload(), now=NOW)  # 3連単 8 点 × 100 円
    hit = uf.settle(rec, [("3連単", "2-1-4", 12340), ("3連複", "1-2-4", 900)])
    assert hit == {"settled": True, "hit": 1, "payout_yen": 12340, "cost": 800, "profit": 11540, "hits": ["2-1-4"], "refund_yen": 0}
    miss = uf.settle(rec, [("3連単", "4-1-2", 5000)])
    assert miss["settled"] and miss["hit"] == 0 and miss["payout_yen"] == 0 and miss["cost"] == 800 and miss["profit"] == -800
    wait = uf.settle(rec, [])
    assert wait["settled"] is False and wait["cost"] == 800 and wait["profit"] is None and wait["hits"] == []
    none = uf.settle(rec, [("単勝", "1", 200)])  # 3連単の払戻の行が 1 つも無い
    assert none["settled"] is False and "払戻の行が無い" in none["reason"] and none["cost"] == 800
    with pytest.raises(ub.BetError):
        uf.settle({**rec, "legs": None}, [("3連単", "2-1-4", 12340)])  # 列の無い壊れた記録


def test_settle_many_hits_refund_and_same_as_box():
    wide = uf.validate(_payload(bet_type="ワイド", legs=[[3], [4, 9]], unit_yen=200), now=NOW)
    pays = [("ワイド", "3-4", 270), ("ワイド", "3-9", 570), ("ワイド", "4-9", 280)]
    s = uf.settle(wide, pays)
    assert s["hit"] == 2 and s["payout_yen"] == (270 + 570) * 2 and s["cost"] == 400 and s["hits"] == ["3-4", "3-9"]
    rec = uf.validate(_payload(), now=NOW)
    r = uf.settle(rec, [("3連単", "1-2-3", 1000)], scratched={4})  # 4 を含む 4 組は返還
    assert r["refund_yen"] == 400 and r["cost"] == 400 and r["payout_yen"] == 1000 and r["profit"] == 600 and r["hit"] == 1
    waku = uf.validate(_payload(bet_type="枠連", legs=[[2], [4, 5]]), now=NOW)
    assert uf.settle(waku, [("枠連", "2-4", 900)], scratched={4})["refund_yen"] == 0  # 枠連は枠番なので返還を判定しない
    form = uf.validate(_payload(bet_type="3連複", legs=[A5, A5, A5]), now=NOW)
    box = ub.validate({**_payload(bet_type="3連複"), "method": "ボックス", "nums": A5}, now=NOW)
    for pays3, scr in (([("3連複", "2-3-5", 4560)], set()), ([("3連複", "1-2-3", 700)], {5}), ([("3連複", "6-7-8", 700)], set())):
        assert uf.settle(form, pays3, scr) == ub.settle(box, pays3, scr)
    summ = ub.summarize([wide, rec], {wide["id"]: s, rec["id"]: r})  # 集計は精算の結果だけを使う
    assert summ["all"]["cost"] == 800 and summ["all"]["payout"] == 2680 and summ["all"]["hit"] == 2
    v = ub.verify_stats([wide, rec], {wide["id"]: s, rec["id"]: r})["ワイド"]
    assert v["points"] == 2 and v["cost"] == 400 and v["payout"] == 1680


def test_bets_settle_script(tmp_path):
    p = tmp_path / "bets.jsonl"
    form = uf.validate(_payload(), now=NOW)
    box = ub.validate({**_payload(bet_type="ワイド"), "method": "ボックス", "nums": [3, 4, 9]}, now=NOW)
    broken = {**uf.validate(_payload(), now=NOW), "legs": [[1], [1], [1]]}
    for r in (form, box, broken):
        ub.append(p, r)
    db = tmp_path / "k.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE payouts (race_id TEXT, bet_type TEXT, combination TEXT, payout_yen INTEGER, popularity_rank INTEGER)")
    c.executemany("INSERT INTO payouts VALUES (?,?,?,?,NULL)", [("202605040812", "3連単", "2-3-1", 45670), ("202605040812", "ワイド", "3-4", 270)])
    c.commit()
    c.close()
    out = bets_settle.run(p, {"jra": db, "nar": tmp_path / "none.db"}, tmp_path / "settled.json")
    assert out["bets"] == 3 and out["settled"] == 2
    settled = json.loads((tmp_path / "settled.json").read_text(encoding="utf-8"))
    assert settled[form["id"]]["payout_yen"] == 45670 and settled[form["id"]]["cost"] == 800 and settled[form["id"]]["hits"] == ["2-3-1"]
    assert settled[box["id"]]["payout_yen"] == 270 and settled[box["id"]]["settled"] is True
    assert settled[broken["id"]]["settled"] is False and "組ができない" in settled[broken["id"]]["error"]


@pytest.fixture()
def server(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("hi", encoding="utf-8")
    bets = tmp_path / "bets" / "bets.jsonl"
    srv = site_server.make_server(0, site, bets_path=bets, post_min_sec=0)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", bets
    srv.shutdown()


def _req(url, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"}))
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8", "replace") or "{}")


def test_server_roundtrip(server):
    url, bets = server
    code, j = _req(url + "/api/bets", "POST", _payload())
    assert code == 200 and j["bet"]["method"] == "フォーメーション" and j["bet"]["points"] == 8 and j["bet"]["total_yen"] == 800
    code, j = _req(url + "/api/bets", "POST", _payload(legs=[list(range(1, 8))] * 3))
    assert code == 400 and "200 を超える" in j["error"]
    code, j = _req(url + "/api/bets", "POST", _payload(legs=[[1], [1], [1]]))
    assert code == 400 and "組ができない" in j["error"]
    assert _req(url + "/api/bets", "POST", {**_payload(bet_type="ワイド"), "method": "ボックス", "nums": [3, 4, 9]})[1]["bet"]["points"] == 3
    code, j = _req(url + "/api/bets?rid=202605040812")
    assert code == 200 and [b["method"] for b in j["bets"]] == ["フォーメーション", "ボックス"]
    assert j["bets"][0]["legs"] == [[1, 2], [1, 2, 3], [1, 2, 3, 4]] and j["bets"][0]["nums"] == [1, 2, 3, 4] and j["bets"][0]["result"] is None
    assert len(bets.read_text(encoding="utf-8").strip().splitlines()) == 2  # 断った 2 件は書かない
    assert _req(url + "/api/bets", "POST", {"void_of": j["bets"][0]["id"]})[0] == 200  # 取り消しは今まで通り
    assert [b["method"] for b in _req(url + "/api/bets?rid=202605040812")[1]["bets"]] == ["ボックス"]


def test_site_list_and_form(monkeypatch):
    rec = uf.validate(_payload(), now=NOW)
    assert site_bets._combo_text(rec) == "1,2 → 1,2,3 → 1,2,3,4"
    fuku = uf.validate(_payload(bet_type="3連複", legs=[[1, 2], [3, 4], [5, 6, 7]]), now=NOW)
    assert site_bets._combo_text(fuku) == "1,2 - 3,4 - 5,6,7"
    assert site_bets._combo_text({**rec, "legs": None}) == "1,2,3,4"  # 列の無い行でも落ちない
    settled = {rec["id"]: uf.settle(rec, [("3連単", "2-1-4", 12340)])}
    table = site_bets.list_html([rec, fuku], settled)
    assert "3連単 フォーメーション" in table and "1,2 → 1,2,3 → 1,2,3,4" in table and "8点" in table and "的中 12,340円" in table
    monkeypatch.setattr(site_bets, "CACHE", ([rec], settled))
    ctx = {"rid": "202605040812", "kind": "jra", "date": "2026-10-25", "track": "東京", "r": 12, "post_time": "2026-10-25 15:45", "context": {}}
    card = site_bets.card_for(ctx, [{"num": n, "frame": (n + 1) // 2, "name": f"馬{n}", "scratched": False} for n in range(1, 5)], open_form=True)
    assert "1,2 → 1,2,3 → 1,2,3,4" in card and "data-bet=" in card
    import build_site
    page = site_bets.mybets_page(build_site.page, [rec, fuku], settled)
    assert "1,2 - 3,4 - 5,6,7" in page and "1542.5%" in page  # 確定は 3連単の 1 件(12,340 ÷ 800)
    js = site_bets.BET_JS
    assert "'フォーメーション'" in js and "legs" in js and "wallet:wallet" in js and "prompt(" not in js
    assert all(m in js for m in ub.METHODS)  # 今までの方式も残っている
    assert f"MAX={ub.MAX_POINTS};" in js and f"FM='{uf.METHOD}'" in js  # 画面の上限と方式の名前はサーバーと同じ
