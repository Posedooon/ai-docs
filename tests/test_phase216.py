"""phase216: サイトの作り直しの回数と書く量、地方の結果の読み直し、パドックの置き場(reports/phase216_site_rebuild_design.md)。"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_site  # noqa: E402
import live_launcher as ll  # noqa: E402
import site_nar  # noqa: E402
from paddock import features, guard  # noqa: E402


# ---- D2: CSS は 1 ファイル、生成の時刻は JS、同じ中身のページはハードリンク ------------------------------------
def test_page_links_css_file_and_built_js():
    html = build_site.page("t", "<p>x</p>")
    assert f'href="{build_site.CSS_FILE}"' in html and "<style>" not in html
    assert build_site.CSS_FILE.startswith("style-") and build_site.CSS_FILE.endswith(".css")
    assert "id='built'" in html and "built.json" in html and "生成 " not in html.split("<main", 1)[0].replace("'生成 '", "")


def test_write_page_links_same_content_and_writes_changed(tmp_path):
    prev, out = tmp_path / "site", tmp_path / "site_new"
    prev.mkdir()
    out.mkdir()
    (prev / "a.html").write_text("same\nlines\n", encoding="utf-8")
    (prev / "b.html").write_text("old\n", encoding="utf-8")
    build_site.PREV.update(dir=prev, linked=0, written=0)
    try:
        build_site.write_page(out, "a.html", "same\nlines\n")
        build_site.write_page(out, "b.html", "new\n")
        build_site.write_page(out, "c.html", "c\n")
        assert (build_site.PREV["linked"], build_site.PREV["written"]) == (1, 2)
    finally:
        build_site.PREV.update(dir=None, linked=0, written=0)
    assert (out / "a.html").read_bytes() == (prev / "a.html").read_bytes()
    assert os.stat(out / "a.html").st_nlink == 2 and os.stat(prev / "a.html").st_nlink == 2  # 同じファイル
    assert (out / "b.html").read_text(encoding="utf-8") == "new\n" and os.stat(out / "b.html").st_nlink == 1
    assert (prev / "b.html").read_text(encoding="utf-8") == "old\n"  # 前の版は触らない
    assert (out / "c.html").read_text(encoding="utf-8") == "c\n"


def test_write_page_without_prev_writes_like_write_text(tmp_path):
    build_site.PREV.update(dir=None, linked=0, written=0)
    build_site.write_page(tmp_path, "x.html", "a\nb\n")
    (tmp_path / "y.html").write_text("a\nb\n", encoding="utf-8")
    assert (tmp_path / "x.html").read_bytes() == (tmp_path / "y.html").read_bytes()


def test_build_writes_css_file_and_built_json(tmp_path):
    import sqlite3

    from keiba_ai import storage

    db = tmp_path / "k.db"
    conn = sqlite3.connect(db)
    storage.init_db(conn)
    conn.commit()
    conn.close()
    out = tmp_path / "site_new_1"
    stats = build_site.build(db, out, tmp_path, nar_db=None, now=datetime(2026, 11, 5, 18, 30, tzinfo=build_site.JST))
    assert (out / build_site.CSS_FILE).read_text(encoding="utf-8") == build_site.CSS
    assert json.loads((out / "built.json").read_text(encoding="utf-8")) == {"label": "11/05 18:30"}
    assert stats["linked"] == 0 and stats["written"] >= 1  # 前の版が無いので全部書く
    # 2 回目: 前の版(viz/site)と同じページはリンク
    (tmp_path / "site").mkdir()
    for p in out.iterdir():
        if p.is_file():  # phases/(phase219)の下は前の版に無くてもよい(ディレクトリはハードリンクできない)
            os.link(p, tmp_path / "site" / p.name)
    out2 = tmp_path / "site_new_2"
    stats2 = build_site.build(db, out2, tmp_path, nar_db=None, now=datetime(2026, 11, 5, 18, 40, tzinfo=build_site.JST))
    assert stats2["linked"] >= 1 and os.stat(out2 / "guide.html").st_nlink >= 2
    assert json.loads((out2 / "built.json").read_text(encoding="utf-8")) == {"label": "11/05 18:40"}  # 時刻だけ変わる


# ---- D1: 地方の結果は build_nar の間だけ覚える ----------------------------------------------------------------
def test_race_result_memo_only_inside_build_nar(monkeypatch):
    calls = []
    monkeypatch.setattr(site_nar, "_race_result", lambda conn, rid, d, today=None: calls.append((rid, today)) or {"source": "official"})
    conn = object()
    assert site_nar._RESULT_MEMO is None
    site_nar.race_result(conn, "r1", "2026-11-05", "2026-11-05")
    site_nar.race_result(conn, "r1", "2026-11-05", "2026-11-05")
    assert len(calls) == 2  # 外では今までどおり毎回読む
    site_nar._RESULT_MEMO = {}
    try:
        a = site_nar.race_result(conn, "r1", "2026-11-05", "2026-11-05")
        b = site_nar.race_result(conn, "r1", "2026-11-05", "2026-11-05")
        site_nar.race_result(conn, "r1", "2026-11-05", "2026-11-06")  # today が違えば別に読む(速報の注記が変わる)
        assert a is b and len(calls) == 4
    finally:
        site_nar._RESULT_MEMO = None
    assert site_nar.race_result(None, "r1", "2026-11-05") is None


def test_build_nar_resets_memo(tmp_path):
    build_site.PREV.update(dir=None, linked=0, written=0)
    site_nar.build_nar(None, tmp_path, today="2026-11-05")
    assert site_nar._RESULT_MEMO is None and (tmp_path / "nar_index.html").exists()


# ---- D3: 入力が変わらなければ作り直さない --------------------------------------------------------------------
def _launcher(tmp_path, monkeypatch, t):
    for k, v in {"DIR": tmp_path / "ll", "STATUS": tmp_path / "status.json", "BLOCKED": tmp_path / "blocked",
                 "BATCH_LOCK": tmp_path / "wb.lock", "LOGS": tmp_path}.items():
        monkeypatch.setattr(ll, k, v)
    return ll.Launcher(clock=lambda: datetime(2026, 11, 5, 18, 0, tzinfo=ll.JST), spawn=lambda *a: None, cmdlines=lambda: [],
                       build_site=False, mono=lambda: t[0], port_check=lambda: False, worktree_check=lambda: [], pin_check=lambda: [])


def test_mark_build_skips_until_inputs_change(tmp_path, monkeypatch):
    db = tmp_path / "keiba.db"
    db.write_bytes(b"a")
    monkeypatch.setattr(ll, "SITE_INPUTS", (db, tmp_path / "missing.jsonl"))
    t = [1000.0]
    la = _launcher(tmp_path, monkeypatch, t)
    la.mark_build("nar_pre")
    assert la.need_build is True  # まだ一度も作っていない
    la.need_build = False
    la.built_stamp, la.built_at = ll.site_inputs_stamp(), t[0]
    la.mark_build("nar_pre")
    assert la.need_build is False  # 入力に変化なし → 見送り
    assert "見送り" in (tmp_path / "ll" / "2026-11-05.log").read_text(encoding="utf-8")
    db.write_bytes(b"ab")
    la.mark_build("nar_pre")
    assert la.need_build is True  # 大きさが変わった
    la.need_build = False
    la.built_stamp = ll.site_inputs_stamp()
    t[0] += ll.BUILD_AT_LEAST_SEC
    la.mark_build("nar_bias")
    assert la.need_build is True  # 1 時間に 1 回は作る


def test_maybe_build_records_stamp(tmp_path, monkeypatch):
    db = tmp_path / "keiba.db"
    db.write_bytes(b"a")
    monkeypatch.setattr(ll, "SITE_INPUTS", (db,))
    t = [5.0]

    class P:
        def poll(self):
            return 0

    la = _launcher(tmp_path, monkeypatch, t)
    la.build_site_enabled, la.spawn, la.need_build = True, (lambda *a: P()), True
    la.maybe_build()
    assert la.built_stamp == ll.site_inputs_stamp() and la.built_at == 5.0 and la.need_build is False


def test_warn_still_forces_build(tmp_path, monkeypatch):
    la = _launcher(tmp_path, monkeypatch, [0.0])
    la.built_stamp = ll.site_inputs_stamp()
    la.warn("x")
    assert la.need_build is True


# ---- D6: phase198 の照合・入れ替えは空きの条件を見ない(build だけ) -------------------------------------------------
def test_phase198_space_check_only_for_build(tmp_path):
    from types import SimpleNamespace

    import phase198_migrate as pm

    old = tmp_path / "keiba_jv_odds.db"
    old.write_bytes(b"x" * 1000)
    now = datetime(2026, 11, 5, 19, 0)
    no_space = lambda p: SimpleNamespace(free=0)  # noqa: E731
    assert any("空き" in r for r in pm.preconditions("odds", base=old, now=now, free=no_space))
    assert not any("空き" in r for r in pm.preconditions("odds", base=old, now=now, free=no_space, need_space=False))


# ---- D4: パドックの段 1・2 の経路も C に無い日は D を見る --------------------------------------------------------
def test_features_clips_use_day_dir(tmp_path, monkeypatch):
    bulk = tmp_path / "bulk"
    (bulk / "raw" / "20261101").mkdir(parents=True)
    (bulk / "raw" / "20261101" / "a.mp4").write_bytes(b"")
    monkeypatch.setattr(features, "DATA", tmp_path / "data")
    monkeypatch.setattr(guard, "ops", lambda path=None: {"bulk_dir": str(bulk)})
    assert [p.name for p in features.clips("20261101", None)] == ["a.mp4"]
    (tmp_path / "data" / "raw" / "20261101").mkdir(parents=True)
    (tmp_path / "data" / "raw" / "20261101" / "b.mp4").write_bytes(b"")
    assert [p.name for p in features.clips("20261101", None)] == ["b.mp4"]  # C にあればそのまま
