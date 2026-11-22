"""H014-T6 の a・b の数え直し(scripts/training/ab_recount.py)のテスト。8 本
(5 本を越える理由: a の切り上げ・b の切り捨ての向きは、登録の文書に書く値そのもの。前の数えと件数が合わないときに
何も残さないのは、回し直しが黙って古い母集団を読む別の壊れ方。run が母集団を作り直さないのは、台帳に開始の行を
書いた後に重い読みが走る別の壊れ方(確認役 2026-11-22)。それぞれ 1 本足した。11/22 に run して閉じたので tests/oneshot/ に移した = ユーザー 11/22「移す」。全体テストでは集めない)。

作り物の馬・レースだけを使う。本物の DB・台帳・reports には触らない(env が置き場を tmp に差し替え、レースの読み込み
db_window.load_window と行を作る h014_t6_forward.build_rows を作り物に差し替える)。
守らない物: build_rows の中の資格の 3 条件(既存の道具の中。本物では counts の「phase49 の件数と一致」で確かめる)。
"""
import json
import sqlite3
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from training import ab_recount as ab

TRAIN_SCHEMA = """
CREATE TABLE training_slope (date TEXT, center INTEGER, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL);
CREATE TABLE training_wood (date TEXT, center INTEGER, course TEXT, direction TEXT, time TEXT, horse_id TEXT, f4 REAL, lap1 REAL);
"""
D = date(2024, 6, 16)   # 作り物のレースの日(窓がデータの無い期間にかからない日)
HORSES = [f"作り物{i}" for i in range(6)]


def rec(d: date, has: bool = True) -> tuple:
    """h014_training_explore.load_training の 1 本の形(日付, 時刻, 種類, トレセン, z, z, f4 があるか)。"""
    return (d.isoformat(), "0600", "S", 1, None, None, has)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """作り物の調教の DB・台帳・出力先を tmp に置く。レースの読み込みは呼ばれた期間を env.windows に残すだけの作り物、
    行を作る build_rows は env.races(作り物のレース)を返す物に差し替える。"""
    e = SimpleNamespace(train=tmp_path / "train.db", out=tmp_path / "out", ledger=tmp_path / "ledger.md",
                        prev=tmp_path / "prev_counts.json", races=[], windows=[])
    c = sqlite3.connect(e.train)
    c.executescript(TRAIN_SCHEMA)
    c.close()
    for name, val in (("TRAIN_DB", e.train), ("OUT_DIR", e.out), ("COUNTS_JSON", e.out / "counts.json"),
                      ("RUN_JSON", e.out / "run.json"), ("LEDGER", e.ledger), ("PREV_COUNTS", e.prev),
                      ("POP_CACHE", tmp_path / "cache" / "population.json")):
        monkeypatch.setattr(ab, name, val)

    def load_window(start: str, end: str):
        e.windows.append((start, end))
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr(ab.dw, "load_window", load_window)
    monkeypatch.setattr(ab.fw, "build_rows", lambda conn, start, end: list(e.races))

    def race(rid: str, d: date, horses: list[str], result: float = 1.0) -> None:
        """h010.build の Race の形。result は着順・オッズ・見込みの作り物の値(資格の外では使われないはずの物)。"""
        n = len(horses)
        e.races.append(SimpleNamespace(race_id=rid, date=d.isoformat(), keys=list(horses),
                                       finish={h: int(result) + i for i, h in enumerate(horses)},
                                       top3=[result] * n, exp3=[result / 10] * n, qwin=[result / 20] * n))

    def slope(horse: str, d: date) -> None:
        c = sqlite3.connect(e.train)
        c.execute("INSERT INTO training_slope VALUES (?, 1, '0600', ?, 52.0, 12.5)", (d.isoformat(), horse))
        c.commit()
        c.close()

    def prev_counts(rows: int, non_null: int, good: int, bad: int, some: int = 1, zero: int = 5) -> None:
        """phase49 の counts.json の形(作り物の件数)。some・zero は前の窓で 1 本以上・0 本の行の数。"""
        e.prev.write_text(json.dumps({"commit": "作り物", "by_year": {"2024": rows},
                                      "groups": {"T6": {"good": good, "bad": bad}, "T7": {"good": some, "bad": zero}},
                                      "non_null": {"T6": {"rows": rows, "non_null": non_null}}}), encoding="utf-8")

    e.race, e.slope, e.prev_counts = race, slope, prev_counts
    return e


def test_window_is_d15_to_d2():
    """窓の端(D−2・D−15 を含む、D−1・D−16 を含まない)を変えて、数える日がずれたら落ちる。"""
    got = [ab.t6_at([rec(D - timedelta(days=k))], D) for k in (1, 2, 15, 16)]
    assert got == [0, 1, 1, 0]


def test_horse_absent_from_training_counts_as_zero():
    """調教の表に無い馬(未出現)を落とす・NULL にするように変えて、0 本として分布に入らなくなったら落ちる(U8)。"""
    pop = [("2024-作り物-01", D.isoformat(), ["作り物_調教あり", "作り物_未出現"])]
    rows = ab.build_rows(pop, {"作り物_調教あり": [rec(D - timedelta(days=5))]})
    assert [(r["T6"], r["seen"]) for r in rows] == [(1, True), (0, False)]


def test_result_values_do_not_reach_the_counting(env):
    """母集団を取り出した後の数え(行・T6・入力のハッシュ)に着順・オッズ・見込みの値を混ぜるように変えて、
    同じレースで値だけを変えた 2 回の結果が違ったら落ちる。"""
    env.slope("作り物0", D - timedelta(days=3))
    env.race("2024-作り物-01", D, HORSES, result=1.0)
    first = ab.collect()
    env.races.clear()
    env.race("2024-作り物-01", D, HORSES, result=7.0)
    assert ab.collect() == first


def test_run_stops_without_ledger_start_line(env):
    """台帳の開始の行の確かめを外す・印の名前だけで通すように変えて、開始の行なし(または別の counts の印)で run が回ったら落ちる。"""
    env.race("2024-作り物-01", D, HORSES)
    env.slope("作り物0", D - timedelta(days=3))
    env.prev_counts(rows=6, non_null=6, good=1, bad=0)   # 前の窓の T6 は 1・0・0・0・0・0(上の群 1 頭、下の群 0 頭)
    ab.run_counts()
    sha = ab.sha_file(ab.COUNTS_JSON)
    for line in ("| 作り物の行(印なし) |", f"| {ab.LEDGER_MARK}={'0' * 64} |"):
        env.ledger.write_text(f"{ab.LEDGER_CH6}\n{line}\n", encoding="utf-8")
        with pytest.raises(ab.StopError, match="開始の行"):
            ab.run_main()
        assert not ab.RUN_JSON.exists()
    env.ledger.write_text(f"{ab.LEDGER_CH6}\n| {ab.LEDGER_MARK}={sha} |\n", encoding="utf-8")
    ab.run_main()
    assert json.loads(ab.RUN_JSON.read_text(encoding="utf-8"))["counts_sha256"] == sha


def test_run_never_rebuilds_population(env):
    """run(と check)が、母集団のファイルが無いときにレースの DB を読んで作り直すように変えて、
    台帳に開始の行を書いた後に重い読みが黙って走ったら落ちる。"""
    env.race("2024-作り物-01", D, HORSES)
    env.slope("作り物0", D - timedelta(days=3))
    env.prev_counts(rows=6, non_null=6, good=1, bad=0)
    ab.run_counts()
    env.ledger.write_text(f"{ab.LEDGER_CH6}\n| {ab.LEDGER_MARK}={ab.sha_file(ab.COUNTS_JSON)} |\n", encoding="utf-8")
    ab.POP_CACHE.unlink()
    with pytest.raises(ab.StopError, match="母集団"):
        ab.run_main()
    assert len(env.windows) == 1 and not ab.RUN_JSON.exists()   # レースを読んだのは counts の 1 回だけ


def test_counts_mismatch_leaves_nothing(env):
    """前の窓の件数が phase49 と違うのに counts が通る、または合わなかった母集団のファイルを残すように変えて、
    回し直しが黙ってその母集団を読める形になったら落ちる。"""
    env.race("2024-作り物-01", D, HORSES)
    env.slope("作り物0", D - timedelta(days=3))
    env.prev_counts(rows=6, non_null=6, good=2, bad=0)   # 本当は上の群 1 頭。phase49 の件数と違う形
    with pytest.raises(ab.StopError, match="一致しない"):
        ab.run_counts()
    assert not ab.COUNTS_JSON.exists() and not ab.POP_CACHE.exists()


def test_nothing_after_2024_is_read_or_used(env, monkeypatch):
    """レースの読み方を「全行をメモリに写してから消す」形(h010.build・fade_check.materialize)に戻す、または期間の上限
    (2024-12-31)を後ろへ動かす・外すように変えて、2024 年より後の行が読まれるか数えに入ったら落ちる(取り置きの期間の守り)。"""
    import fade_check
    import h010_jockey_condition

    def copy_all(*_a, **_k):
        raise AssertionError("全行をメモリに写す読み方が呼ばれた")

    monkeypatch.setattr(fade_check, "materialize", copy_all)
    monkeypatch.setattr(h010_jockey_condition, "materialize", copy_all)
    monkeypatch.setattr(h010_jockey_condition, "build", copy_all)
    env.race("2024-作り物-01", date(2024, 12, 28), HORSES)
    env.race("2025-作り物-01", date(2025, 1, 5), HORSES)
    env.slope("作り物0", date(2024, 12, 20))
    env.slope("作り物0", date(2025, 1, 2))
    assert [d for _rid, d, _keys in ab.load_population()] == ["2024-12-28"]
    assert env.windows == [(ab.fw.HIST_FROM, "2024-12-31")]
    assert [r[0] for r in ab.load_training()["作り物0"]] == ["2024-12-20"]


def test_a_rounds_up_and_b_rounds_down():
    """a を切り捨て・b を切り上げ(または四捨五入)に変えて、登録に書く境の値がずれたら落ちる。"""
    got = ab.fixed_ab(list(range(9)))        # 20 パーセンタイル 1.6・80 パーセンタイル 6.4
    assert (got["a"], got["b"]) == (7, 1)
