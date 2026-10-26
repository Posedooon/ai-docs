"""phase63 予想サイトの見た目の調整(枠色・閲覧のサーバー・状態の欄)。合成のデータはテスト専用。"""

import json
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site as bs  # noqa: E402
import site_nar  # noqa: E402
import site_server  # noqa: E402


def _res(entries):
    """results() と同じ形(テスト専用)。entries = [(名前, 馬番, 枠)]"""
    by_name = {n: {"id": None, "num": num, "finish": None, "odds": 2.0, "name": n, "scratched": False, "frame": fr} for n, num, fr in entries}
    return {"done": False, "by_name": by_name, "by_id": {}, "by_num": {v["num"]: v for v in by_name.values()}, "pays": [], "fav": None,
            "pay_keys": {}, "place": set()}


def test_frame_from_same_source_as_number():
    meta = {"horses": {"アア": {"num": 5, "frame": 3}, "イイ": {"num": 7, "frame": 4}}}
    res = _res([("アア", 6, 3)])  # 結果では馬番 6(DATA の 5 と違う)
    assert bs.num_frame(meta, res, "x", "アア") == (6, 3)  # entries の行の馬番と枠
    assert bs.num_frame(meta, res, "y", "イイ") == (7, 4)  # entries に無ければ DATA の行
    assert bs.num_frame({"horses": {"ウウ": {"num": 2}}}, res, "z", "ウウ") == (2, None)  # 枠が分からなければ None(計算しない)


def test_num_chip():
    assert "title='3枠'" in bs.num_chip(6, 3) and ">6<" in bs.num_chip(6, 3)
    assert "nofr'>2<" in bs.num_chip(2, None) and bs.num_chip(None, 1) == "?"


def test_bet_html_escapes_name_and_keeps_text():
    meta = {"horses": {"<A>": {"num": 1, "frame": 1}}}
    b = bs.annotate_bet("単勝", ["k"], 0.3, {"k": {"name": "<A>"}}, meta, _res([]))
    assert b["text"] == "1 <A>" and "&lt;A&gt;" in b["html"] and "<A>" not in b["html"]


def test_nar_payout_frames_and_wakuren():
    res = {"source": "live", "finish": {}, "cancelled": False, "note": "n",
           "pays": [("単勝", "4", 300, 1), ("枠連", "1-4", 900, 3)]}
    horses = [{"horse_number": 4, "horse_name": "エエ", "post_position": 3, "top3_max": True}]
    html = site_nar.payout_section(res, horses)
    assert "title='3枠'" in html and "title='1枠'" in html and "title='4枠'" in html  # 枠連は枠の番号そのもの


def test_status_section_collapses_without_warnings(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"updated_at": "2026-10-15T08:00:00+09:00", "jobs": {"a": {"last_ok": "x", "last_result": "y"}}, "warnings": []}),
                 encoding="utf-8")
    assert "<details>" in bs.status_section(p) and "警告なし" in bs.status_section(p)
    p.write_text(json.dumps({"updated_at": "2026-10-15T08:00:00+09:00", "jobs": {}, "warnings": ["止まった"]}), encoding="utf-8")
    s = bs.status_section(p)  # phase106 7: 閉じたまま、1 件目の文を見出しの行に(2026-10-26 に件数は「ほか n 件」へ)
    assert "<details open>" not in s and "⚠ 止まった" in s and "ほか" not in s and s.index("止まった") < s.index("</summary>")
    p.write_text(json.dumps({"updated_at": "2026-10-15T08:00:00+09:00", "jobs": {},
                             "warnings": ["06:50 jra_races をその日は止めた(3 回失敗した)", "b"]}), encoding="utf-8")
    s = bs.status_section(p)  # 処理の名前は日本語に。元の文は中に残す
    assert "⚠ 06:50 中央のレース一覧の取得 をその日は止めた(3 回失敗した)(ほか 1 件)" in s and "jra_races をその日は" in s


def test_result_tie_ci_words_and_heading():
    s = bs.result_parts("", [(1, 9, 1), (2, 2, 2), (2, 4, 3)])  # 2026-10-26: 同着
    assert s.count("2着(同着)") == 2 and "1着(同着)" not in s
    assert "pt 低い" in bs.ci_words((-0.256, -0.123)) and "確認できない" in bs.ci_words((-0.1, 0.05)) and bs.ci_words(None) == ""
    assert "eyebrow" not in bs.heading("RACE DETAIL", "x") and ">地方(暫定版)<" in bs.heading("RACE DETAIL · 地方(暫定版)", "x")


def test_site_server_no_cache_etag_and_no_traversal(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("hi", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    srv = site_server.make_server(0, site)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html")
        assert r.headers["Cache-Control"] == "no-cache" and r.headers["ETag"] and r.read() == b"hi"
        req = urllib.request.Request(f"http://127.0.0.1:{port}/index.html", headers={"If-None-Match": r.headers["ETag"]})
        try:
            urllib.request.urlopen(req)
            assert False, "304 のはず"
        except urllib.error.HTTPError as exc:
            assert exc.code == 304
        for bad in ("/../secret.txt", "/%2e%2e/secret.txt"):
            try:
                body = urllib.request.urlopen(f"http://127.0.0.1:{port}{bad}").read()
                assert body != b"no"
            except urllib.error.HTTPError as exc:
                assert exc.code == 404
    finally:
        srv.shutdown()
        srv.server_close()
