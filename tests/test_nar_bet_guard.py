import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from nar_bet import guard  # noqa: E402

JST = guard.JST
DAY = "20261105"
NOW = datetime(2026, 11, 5, 19, 0, tzinfo=JST)
OI11 = "202644110511"  # 2026 大井(44) 11/05 11R
CFG = guard.load_cfg(Path("__no_such_root__"))  # 既定(tmp の root と同じ)


def mk(race=OI11, t="UMAREN", nums=(3, 5), amount=500, route="spat4", mode="manual", post="20:15", day=DAY):
    p = None if post is None else datetime(int(day[:4]), int(day[4:6]), int(day[6:8]), int(post[:2]), int(post[3:]), tzinfo=JST)
    return guard.Bet(day, race, t, tuple(nums), amount, route, mode, p)


def put(root, b, status=None, **kw):
    """intent(と結果)を本物の書き手で記録する。"""
    row = guard.write_intent(root, b, cfg=CFG, now=NOW, **kw)
    if status:
        guard.write_result(root, row["id"], status, now=NOW)
    return row


def rows(root):
    return guard.read_rows(root, DAY)


def fake_rows(amounts, status=None):
    """1 日の上限の確かめ用: レースごとに 1 行の合成の intent。"""
    out = []
    for i, a in enumerate(amounts):
        rid = f"2026{('42', '43', '44', '45')[i // 12]}1105{i % 12 + 1:02d}"
        out.append({"kind": "intent", "id": f"{DAY}-x{i:03d}", "key": f"k{i}", "race_id": rid, "amount": a, "mode": "manual"})
        if status:
            out.append({"kind": "result", "id": f"{DAY}-x{i:03d}", "status": status})
    return out


# ---- 設定 ---------------------------------------------------------------------------------------
def test_config_file_is_the_default_ceiling():
    cfg = guard.load_cfg(ROOT)
    assert (cfg["bet_max"], cfg["race_max"], cfg["day_max"]) == (1000, 3000, 30000)
    assert cfg["deadline_sec"] == {"spat4_minami": 60, "spat4_other": 120, "jra_nar": 120}
    assert cfg["manual_margin_sec"] == 300 and cfg["banei_jra_nar"] is False
    assert {k: v for k, v in cfg.items() if k != "_note"} == {k: v for k, v in CFG.items() if k != "_note"}


@pytest.mark.parametrize("bad", [{"bet_max": 1050}, {"bet_max": 0}, {"day_max": 2000}, {"bet_max": True},
                                 {"deadline_sec": {"spat4_minami": 30}}, {"deadline_sec": {"jra_nar": 60}},
                                 {"manual_margin_sec": -1}, {"banei_jra_nar": "yes"}])
def test_bad_config_is_refused(tmp_path, bad):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "nar_bet.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(guard.ConfigError):
        guard.load_cfg(tmp_path)


def test_broken_config_is_refused(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "nar_bet.json").write_text("{", encoding="utf-8")
    with pytest.raises(guard.ConfigError):
        guard.load_cfg(tmp_path)


def test_unknown_config_keys_are_kept(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "nar_bet.json").write_text(json.dumps({"spat4": {"x": 1}, "deadline_sec": {"spat4_other": 180}}),
                                                      encoding="utf-8")
    cfg = guard.load_cfg(tmp_path)
    assert cfg["spat4"] == {"x": 1} and cfg["deadline_sec"] == {"spat4_minami": 60, "spat4_other": 180, "jra_nar": 120}


# ---- 鍵 ---------------------------------------------------------------------------------------
def test_bet_key_sorts_unordered_types_only():
    assert guard.bet_key(mk(nums=(5, 3))) == "20261105|44|11|UMAREN|03-05" == guard.bet_key(mk(nums=(3, 5)))
    assert guard.bet_key(mk(t="SANRENPUKU", nums=(9, 1, 4))) == "20261105|44|11|SANRENPUKU|01-04-09"
    assert guard.bet_key(mk(t="WIDE", nums=(12, 2))).endswith("WIDE|02-12")
    assert guard.bet_key(mk(t="UMATAN", nums=(5, 3))).endswith("UMATAN|05-03")
    assert guard.bet_key(mk(t="SANRENTAN", nums=(9, 1, 4))).endswith("SANRENTAN|09-01-04")
    # 買う口・mode は鍵に入らない
    assert guard.bet_key(mk(route="jra_nar")) == guard.bet_key(mk(mode="spat4")) == guard.bet_key(mk())


# ---- 上限 ---------------------------------------------------------------------------------------
def test_bet_cap():
    assert guard.check(mk(amount=1000), [], now=NOW, cfg=CFG) == []
    assert guard.check(mk(amount=1100), [], now=NOW, cfg=CFG) == ["over_bet_cap"]


@pytest.mark.parametrize("amount", [150, 50, 0, -100, 99, True, 500.0])
def test_amount_is_100_yen_unit(amount):
    assert guard.check(mk(amount=amount), [], now=NOW, cfg=CFG) == ["bad_amount"]


def test_race_cap_counts_planned_unknown_and_pending(tmp_path):
    put(tmp_path, mk(nums=(1, 2), amount=1000))  # 手買いの未記録(結果なし)
    put(tmp_path, mk(nums=(1, 3), amount=1000, mode="spat4"), status="unknown")  # 自動の不明
    put(tmp_path, mk(nums=(1, 4), amount=300, mode="spat4"))  # 自動の結果なし
    put(tmp_path, mk(nums=(1, 5), amount=100), status="done")
    r = rows(tmp_path)
    assert guard.spent(r) == 2400 and guard.spent(r, OI11) == 2400
    assert guard.check(mk(nums=(2, 3), amount=600), r, now=NOW, cfg=CFG) == []
    assert guard.check(mk(nums=(2, 3), amount=700), r, now=NOW, cfg=CFG) == ["over_race_cap"]
    # 別のレースは数えない
    assert guard.check(mk(race="202644110510", nums=(2, 3), amount=1000), r, now=NOW, cfg=CFG) == []


def test_skip_and_dry_are_not_spent(tmp_path):
    put(tmp_path, mk(nums=(1, 2), amount=1000), status="skip")
    put(tmp_path, mk(nums=(1, 3), amount=1000, mode="spat4"), status="dry")
    put(tmp_path, mk(nums=(1, 4), amount=1000), status="ok")
    r = rows(tmp_path)
    assert guard.spent(r) == 1000
    assert guard.check(mk(nums=(2, 3), amount=1000), r, now=NOW, cfg=CFG) == []  # 数えていれば 4,000 > 3,000


def test_day_cap():
    r = fake_rows([1000] * 29 + [600])  # 29,600 円
    assert guard.spent(r) == 29600
    b = mk(race="202644110512", nums=(7, 8), amount=400)
    assert guard.check(b, r, now=NOW, cfg=CFG) == []
    assert guard.check(mk(race="202644110512", nums=(7, 8), amount=500), r, now=NOW, cfg=CFG) == ["over_day_cap"]
    # 不明も数え、skip・dry は数えない
    assert guard.spent(fake_rows([1000] * 3, status="unknown")) == 3000
    assert guard.spent(fake_rows([1000] * 3, status="skip")) == 0
    assert guard.spent(fake_rows([1000] * 3, status="dry")) == 0


def test_day_cap_from_arm_is_capped_by_ceiling():
    r = fake_rows([600])
    b = mk(race="202644110512", nums=(7, 8), amount=500)
    assert guard.check(b, r, now=NOW, cfg=CFG, day_cap=1000) == ["over_day_cap"]
    assert guard.check(b, r, now=NOW, cfg=CFG, day_cap=1100) == []
    big = fake_rows([1000] * 29 + [600])
    assert guard.check(b, big, now=NOW, cfg=CFG, day_cap=99999) == ["over_day_cap"]  # 天井 30,000 を超えない


# ---- 同じ鍵 -------------------------------------------------------------------------------------
def test_same_key_once_across_manual_auto_and_route(tmp_path):
    put(tmp_path, mk(nums=(5, 3), mode="spat4", route="spat4"), status="ok")  # C が先に買った
    r = rows(tmp_path)
    assert "duplicate" in guard.check(mk(nums=(3, 5), route="jra_nar"), r, now=NOW, cfg=CFG)  # A・即PAT でも重複
    assert "duplicate" in guard.check(mk(nums=(3, 5), mode="spat4"), r, now=NOW, cfg=CFG)
    assert guard.check(mk(t="UMATAN", nums=(5, 3)), r, now=NOW, cfg=CFG) == []  # 馬単は順が違えば別


@pytest.mark.parametrize("status,dup", [(None, True), ("unknown", True), ("skip", True), ("done", True),
                                        ("refused", True), ("dry", False)])
def test_duplicate_except_dry(tmp_path, status, dup):
    put(tmp_path, mk(mode="spat4"), status=status)
    assert ("duplicate" in guard.check(mk(), rows(tmp_path), now=NOW, cfg=CFG)) is dup


# ---- 締切 ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("race,route,sec", [
    ("202642110501", "spat4", 60), ("202643110501", "spat4", 60), ("202644110511", "spat4", 60),
    ("202645110501", "spat4", 60), ("202647110501", "spat4", 120), ("202630110501", "spat4", 120),
    ("202665110501", "spat4", 120), ("202644110511", "jra_nar", 120), ("202654110501", "jra_nar", 120)])
def test_deadline_by_route_and_region(race, route, sec):
    b = mk(race=race, route=route)
    assert guard.deadline(b, CFG) == datetime(2026, 11, 5, 20, 15, tzinfo=JST) - timedelta(seconds=sec)


def test_deadline_without_post_raises():
    with pytest.raises(ValueError):
        guard.deadline(mk(post=None), CFG)


def test_auto_margin_minami_60():
    b = mk(mode="spat4")  # 大井 SPAT4: 締切 20:14:00、自動は 2 秒前まで
    assert guard.check(b, [], now=datetime(2026, 11, 5, 20, 13, 58, tzinfo=JST), cfg=CFG) == []
    assert guard.check(b, [], now=datetime(2026, 11, 5, 20, 13, 59, tzinfo=JST), cfg=CFG) == ["after_deadline"]


def test_auto_margin_other_120():
    b = mk(race="202647110501", mode="spat4")  # 笠松 SPAT4: 締切 20:13:00
    assert guard.check(b, [], now=datetime(2026, 11, 5, 20, 12, 58, tzinfo=JST), cfg=CFG) == []
    assert guard.check(b, [], now=datetime(2026, 11, 5, 20, 12, 59, tzinfo=JST), cfg=CFG) == ["after_deadline"]


def test_manual_margin_300():
    b = mk()  # 大井 SPAT4 の手買い: 締切 20:14 の 300 秒前 = 20:09:00 まで
    assert guard.check(b, [], now=datetime(2026, 11, 5, 20, 9, 0, tzinfo=JST), cfg=CFG) == []
    assert guard.check(b, [], now=datetime(2026, 11, 5, 20, 9, 1, tzinfo=JST), cfg=CFG) == ["after_deadline"]
    j = mk(route="jra_nar")  # 即PAT の地方: 締切 20:13 → 20:08:00 まで
    assert guard.check(j, [], now=datetime(2026, 11, 5, 20, 8, 0, tzinfo=JST), cfg=CFG) == []
    assert guard.check(j, [], now=datetime(2026, 11, 5, 20, 8, 1, tzinfo=JST), cfg=CFG) == ["after_deadline"]


def test_naive_now_is_jst():
    assert guard.check(mk(), [], now=datetime(2026, 11, 5, 20, 9, 1), cfg=CFG) == ["after_deadline"]


def test_banei_on_jra_nar_is_refused_unless_config():
    b = mk(race="202665110501", route="jra_nar")
    assert guard.check(b, [], now=NOW, cfg=CFG) == ["banei_jra_nar"]
    assert guard.check(b, [], now=NOW, cfg={**CFG, "banei_jra_nar": True}) == []
    assert guard.check(mk(race="202665110501", route="spat4"), [], now=NOW, cfg=CFG) == []


def test_no_post_and_dates():
    assert guard.check(mk(post=None), [], now=NOW, cfg=CFG) == ["no_post"]
    assert guard.check(mk(), [], now=NOW + timedelta(days=1), cfg=CFG) == ["not_today", "after_deadline"]
    b = guard.Bet(DAY, OI11, "UMAREN", (3, 5), 500, "spat4", "manual", datetime(2026, 11, 6, 20, 15, tzinfo=JST))
    assert guard.check(b, [], now=NOW, cfg=CFG) == ["post_date_mismatch"]


@pytest.mark.parametrize("kw,code", [
    ({"race": "202605110511"}, "unknown_venue"),  # 中央の場
    ({"race": "20264411051"}, "bad_race_id"), ({"race": "202644110611"}, "race_date_mismatch"),
    ({"race": "202644110513"}, "bad_race_no"), ({"t": "WAKUTAN"}, "bad_type"),
    ({"nums": (3, 3)}, "bad_numbers"), ({"nums": (3,)}, "bad_numbers"), ({"nums": (0, 3)}, "bad_numbers"),
    ({"nums": (3, 19)}, "bad_numbers"), ({"route": "ipat"}, "bad_route"), ({"mode": "auto"}, "bad_mode"),
    ({"mode": "spat4", "route": "jra_nar"}, "bad_mode"), ({"day": "2026115"}, "bad_date")])
def test_shape_errors(kw, code):
    assert code in guard.check(mk(**{"post": None, **kw}) if "day" in kw else mk(**kw), [], now=NOW, cfg=CFG)


# ---- STOP・lock ---------------------------------------------------------------------------------
def test_stop_mark(tmp_path):
    assert guard.stop_reason(tmp_path) is None
    guard.make_stop(tmp_path, "unknown 1 件")
    assert guard.stop_reason(tmp_path) == "unknown 1 件"
    guard.make_stop(tmp_path, "後の理由")
    assert guard.stop_reason(tmp_path) == "unknown 1 件"  # 最初の理由を残す
    guard.stop_path(tmp_path).write_text("壊れた", encoding="utf-8")
    assert guard.stop_reason(tmp_path) == "印が読めない"  # 読めなくても止める


def test_lock_is_exclusive_and_released(tmp_path):
    with guard.locked(tmp_path) as p:
        assert p.exists()
        with pytest.raises(guard.LockBusy):
            with guard.locked(tmp_path):
                pass
    assert not guard.lock_path(tmp_path).exists()
    with pytest.raises(RuntimeError):
        with guard.locked(tmp_path):
            raise RuntimeError("途中の失敗")
    assert not guard.lock_path(tmp_path).exists()


# ---- 記録 ---------------------------------------------------------------------------------------
def test_intent_row_shape_and_fsync(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(guard.os, "fsync", lambda fd: synced.append(fd) or real(fd))
    row = guard.write_intent(tmp_path, mk(nums=(5, 3)), cfg=CFG, now=NOW)
    assert synced
    assert row["kind"] == "intent" and row["id"].startswith(DAY + "-") and row["key"] == "20261105|44|11|UMAREN|03-05"
    assert (row["mode"], row["route"], row["live"], row["date"], row["race_id"]) == ("manual", "spat4", False, DAY, OI11)
    assert (row["venue"], row["race_no"], row["bet_type"], row["numbers"], row["amount"]) == ("大井", 11, "UMAREN", [3, 5], 500)
    assert row["post"] == "20:15" and row["deadline"] == "2026-11-05T20:14:00+09:00" and row["at"] == "2026-11-05T19:00:00+09:00"
    assert rows(tmp_path) == [row]
    with pytest.raises(ValueError):
        guard.write_intent(tmp_path, mk(), cfg=CFG, now=NOW, amount=99999)  # 決まった欄は上書きしない


def test_intent_write_failure_raises(tmp_path, monkeypatch):
    def boom(fd):
        raise OSError("disk")

    monkeypatch.setattr(guard.os, "fsync", boom)
    with pytest.raises(OSError):
        guard.write_intent(tmp_path, mk(), cfg=CFG, now=NOW)


def test_result_write_failure_makes_stop(tmp_path, monkeypatch):
    row = put(tmp_path, mk(mode="spat4"))

    def boom(path, r):
        raise OSError("disk")

    monkeypatch.setattr(guard, "_append_line", boom)
    with pytest.raises(OSError):
        guard.write_result(tmp_path, row["id"], "ok", now=NOW, receipt="dummy")
    assert guard.stop_reason(tmp_path) == "result_write_failed"


def test_result_write_failure_without_stop(tmp_path, monkeypatch):
    row = put(tmp_path, mk())

    def boom(path, r):
        raise OSError("disk")

    monkeypatch.setattr(guard, "_append_line", boom)
    with pytest.raises(OSError):
        guard.write_result(tmp_path, row["id"], "skip", now=NOW, stop_on_fail=False)
    assert guard.stop_reason(tmp_path) is None


def test_result_status_is_checked(tmp_path):
    with pytest.raises(ValueError):
        guard.write_result(tmp_path, f"{DAY}-abcd1234", "bought", now=NOW)


@pytest.mark.parametrize("content", [
    b"not json\n",
    b'{"kind": "intent", "id": "a", "key": "k", "race_id": "r", "amount": 100}',  # 最後の改行なし(書きかけ)
    b'{"kind": "intent", "id": "a", "key": "k", "race_id": "r", "amount": 1',
    b'{"kind": "intent", "id": "a", "key": "k", "race_id": "r", "amount": "100"}\n',
    b'{"kind": "result", "id": "a", "status": "bought"}\n',
    b'{"kind": "other"}\n', b"[1, 2]\n", b"\xff\xfe\n"])
def test_broken_ledger_raises(tmp_path, content):
    p = guard.ledger_path(tmp_path, DAY)
    p.parent.mkdir(parents=True)
    p.write_bytes(content)
    with pytest.raises(guard.LedgerError):
        guard.read_rows(tmp_path, DAY)


def test_append_while_reader_holds_file(tmp_path):
    first = put(tmp_path, mk(nums=(1, 2)))
    p = guard.ledger_path(tmp_path, DAY)
    f = open(p, encoding="utf-8")  # 見張りなどの読み手が開いたまま
    fd = os.open(str(p), os.O_RDONLY)
    try:
        assert json.loads(f.readline())["id"] == first["id"]
        second = put(tmp_path, mk(nums=(1, 3)), status="unknown")
        assert json.loads(f.readline())["id"] == second["id"]
    finally:
        f.close()
        os.close(fd)
    assert [r["kind"] for r in rows(tmp_path)] == ["intent", "intent", "result"]


def test_writes_only_under_root(tmp_path):
    real = guard.bet_dir(ROOT)
    before = sorted(x.name for x in real.iterdir()) if real.exists() else None
    row = put(tmp_path, mk(), status="done")
    guard.make_stop(tmp_path, "試し")
    with guard.locked(tmp_path):
        pass
    files = sorted(str(x.relative_to(tmp_path)).replace("\\", "/") for x in tmp_path.rglob("*") if x.is_file())
    assert files == ["data/nar_bet/STOP", f"data/nar_bet/ledger_{DAY}.jsonl"]
    assert (sorted(x.name for x in real.iterdir()) if real.exists() else None) == before
    assert row["id"].startswith(DAY)


def test_guard_has_no_network_db_or_central_buy():
    src = (ROOT / "scripts" / "nar_bet" / "guard.py").read_text(encoding="utf-8")
    for word in ("urllib", "playwright", "sqlite3", "requests", "ipat" + "_buy", "import notify", "from notify"):
        assert word not in src
