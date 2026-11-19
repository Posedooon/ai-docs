"""phase308(地方の馬場を要素ごとに)の守り。設計 reports/phase308_nar_going_elements_design.md 8 章の 6 本(6 本目は v1.3 で替えた数えの守り)。
11/18 に run と当て直しをしたので、11/19 に tests/oneshot/ へ移した(ユーザー「移す」。全体テストでは集めない)。"""
import sqlite3
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import phase306_nar_going as p  # noqa: E402
import phase308_nar_going_elements as q  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402

ENTRY_COLS = ("race_id", "horse_id", "horse_number", "post_position", "jockey_id", "trainer_name", "weight_carried", "finish_position",
              "passing_order", "final_3f", "win_odds", "popularity", "sex_age", "time", "body_weight")
RACES = [("202444050101", "2024-05-01", "良", [1, 2, 3, 4, 5, 6]), ("202444050801", "2024-05-08", "重", [6, 5, 4, 3, 2, 1]),
         ("202444051501", "2024-05-15", "良", [1, 2, 3, 4, 5, 6]), ("202444051502", "2024-05-15", "重", [2, 1, 3, 4, 5, 6]),
         ("202444052201", "2024-05-22", "重", [3, 2, 1, 4, 5, 6])]
TARGET = "202444051502"


def _db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE races (race_id, date, track_code, distance_m, track_condition, conditions, race_name, surface)")
    conn.execute(f"CREATE TABLE entries ({', '.join(ENTRY_COLS)})")
    for rid, d, going, fins in RACES:
        conn.execute("INSERT INTO races VALUES (?,?,?,?,?,?,?,?)", (rid, d, "44", 1200, going, "", "", "ダート"))
        for i, fin in enumerate(fins):
            conn.execute(f"INSERT INTO entries VALUES ({','.join('?' * len(ENTRY_COLS))})",
                         (rid, f"h{i + 1}", i + 1, i + 1, "j", "t", 55.0, fin, f"{fin}-{fin}", 38.0, 5.0, i + 1, "牡4", 75.0, 440 + 10 * i))
    conn.commit()
    conn.close()


def _set_finish(path: Path, race_id: str, fins: list[int]) -> None:
    conn = sqlite3.connect(path)
    for i, fin in enumerate(fins):
        conn.execute("UPDATE entries SET finish_position = ? WHERE race_id = ? AND horse_id = ?", (fin, race_id, f"h{i + 1}"))
    conn.commit()
    conn.close()


def _own(path: Path) -> np.ndarray:
    """道具の作り直しでの、TARGET の 6 頭の g_own。"""
    conn = sqlite3.connect(path)
    races = nm._races_until(conn, q.NAR_LIMIT)
    sh = q.Shuffle.build([(rid, d, tc, cond, True) for rid, d, tc, _dm, cond, _c, _n in races])
    index = {rid: a for a, rid in enumerate(sh.race_ids)}
    horses = [f"h{i + 1}" for i in range(6)]
    o = np.full(6, date(2024, 5, 15).toordinal(), dtype=np.int64)
    own = q.build_own(q.read_runs(conn, index), horses, o, np.full(6, index[TARGET], dtype=np.int64))
    conn.close()
    return own.values(q.GRP_OF_RAW[sh.raw_all])[0]


def _races(spec: list[tuple]) -> list[tuple]:
    """spec = [(場, 日付, [レースごとの馬場], 動かすか)] → Shuffle.build の入力。"""
    return [(f"{d.replace('-', '')}{tc}{k:02d}", d, tc, g, move) for tc, d, gs, move in spec for k, g in enumerate(gs)]


def test_shuffle_window():
    """入れ替えの対象に 2026-06-30 より後のレースが入ったら止まる(取り置きの月の馬場を混ぜる変更で落ちる)。"""
    ok = _races([("44", "2026-06-29", ["良", "重"], True), ("44", "2026-06-30", ["良"], True)])
    assert len(q.Shuffle.build(ok).raw) == 3
    with pytest.raises(q.WindowError):
        q.Shuffle.build(ok + _races([("44", "2026-07-01", ["良"], True)]))


def test_shuffle_keeps_blocks():
    """層(場 × 年 × 四半期)をまたいで移す・層の中の開催の順を崩す・開催の中の日を別々の開催から取る・芝の馬場を動かす、のどれかで落ちる。"""
    spec = [("44", "2025-04-01", ["良", "良", "稍重"], True), ("44", "2025-04-02", ["重"] * 3, True), ("44", "2025-04-03", ["不良"] * 2, True),
            ("44", "2025-04-15", ["良"] * 4, True), ("44", "2025-04-16", ["稍重"] * 4, True),
            ("44", "2025-05-20", ["重", "不良"], True), ("44", "2025-07-01", ["不良"] * 3, True), ("44", "2025-07-02", ["良"] * 3, True),
            ("44", "2025-07-20", ["稍重"] * 2, True), ("50", "2025-04-01", ["不良"] * 5, True), ("50", "2025-04-20", ["良"] * 5, True),
            ("35", "2025-04-01", ["重"], False)]
    sh = q.Shuffle.build(_races(spec))
    assert list(sh.meet_size) == [3, 2, 1, 2, 1, 1, 1]  # 大井 5 つ・園田 2 つ。盛岡の芝は開催に入らない
    assert np.array_equal(sh.labels(sh.identity()), sh.raw_all)
    day_strat = sh.stratum[sh.meet]
    moved = False
    for seed in range(30):
        donor = sh.donors(np.random.default_rng(seed))
        assert np.array_equal(day_strat[donor], day_strat)  # 層の中だけ
        src_meet = sh.meet[donor[sh.meet_first]]
        for s in set(sh.stratum.tolist()):
            idx = np.flatnonzero(sh.stratum == s)  # 層の中の開催(時間の順)
            at = {int(m): i for i, m in enumerate(idx)}
            assert len({(at[int(src_meet[m])] - at[int(m)]) % len(idx) for m in idx}) == 1  # 層の中は並びを同じだけ回す(順を崩さない)
        for m in range(len(sh.meet_size)):
            src = donor[sh.meet == m]
            assert len(set(sh.meet[src])) == 1 and np.all(np.diff(src) >= 0)  # 1 つの開催から、日の順のまま
        lab = sh.labels(donor)
        assert lab[-1] == q.RAW_CODE["重"]  # 芝のレースは元のまま
        for d in range(len(sh.day_size)):
            got = lab[:len(sh.raw)][sh.day == d]
            src_seq = sh.raw[sh.day == donor[d]]
            assert set(got.tolist()) <= set(src_seq.tolist()) and (got[0], got[-1]) == (src_seq[0], src_seq[(len(got) - 1) * len(src_seq) // len(got)])
        moved |= not np.array_equal(lab, sh.raw_all)
    assert moved


def test_stat_formula():
    """層の重みを良の数に替える・片側しか無い層を入れる・かかる側の場の符号を逆にしない・水準に良の日を混ぜる・並びの分散の倍率を崩す、のどれかで落ちる。"""
    # 層 0・1 = 場 X(道悪で速くなる側)、層 2 = 場 Y(道悪でかかる側)、層 3 = 場 X で良が無い
    strat = np.array([0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 3, 3])
    code = np.array([1, 2, 0, 3, 0, 0, -1, 1, 0, 0, 2, 2])
    val = np.array([1.0, 1.0, 0.0, 1.0, 0.0, 1.0, 9.0, 0.0, 1.0, 1.0, 5.0, 5.0])
    rows_abs = np.array([[1, 1, 0, 1], [0, 0, 1, 0], [1, 1, 1, 1], [1, 1, 1, 1]], dtype=float)  # X・Y・全場・速い側 − かかる側
    rows_sign = rows_abs.copy()
    rows_sign[3, 2] = -1.0
    fr = SimpleNamespace(strat=strat, S=4, rows_abs=rows_abs, rows_sign=rows_sign)
    T, n1, n0, F = q.stats_of(fr, val[:, None], np.ones((12, 1)), code)
    wet = q.C_NAMES.index("道悪")
    # 層 0: 1 − 0 = +1(道悪 2)、層 1: 1 − 0.5 = +0.5(道悪 1)、層 2: 0 − 1 = −1(道悪 1)、層 3 は良が無いので外れる
    assert T[wet, :, 0] == pytest.approx([(2 * 1 + 0.5) / 3, -1.0, (2 * 1 + 0.5 - 1) / 4, (2 * 1 + 0.5 + 1) / 4])
    assert (n1[wet, 2, 0], n0[wet, 2, 0]) == (4, 5)
    # 並びの分散の倍率 Σ w²(1/道悪 + 1/良) ÷ (Σw)²: 層 0 は w 2 で 4 × 1.5 = 6、層 1・2 は 1.5、層 3 は良が無いので 0
    assert F[wet, :, 0] == pytest.approx([7.5 / 9, 1.5, 9 / 16, 9 / 16])  # 符号を逆にする行も分散は同じ
    assert F[q.C_NAMES.index("道悪の日"), 0, 0] == pytest.approx(1 / 5)  # 水準は 1 ÷ レース数
    assert T[q.C_NAMES.index("不良"), 0, 0] == pytest.approx(0.5)  # 不良は層 1 だけ
    assert T[q.C_NAMES.index("道悪の日"), 0, 0] == pytest.approx((1 + 1 + 1 + 5 + 5) / 5)  # 水準は良の日を入れない・層 3 も入る
    # 開催ごとの層に替えると、開催 0(層 0 の 3 レース)だけが道悪と良の両方を持つ
    fr.meet_strat, fr.meet_S = np.array([0, 0, 0, 1, 2, 2, 2, 3, 4, 4, 5, 5]), 6
    fr.meet_rows_abs = fr.meet_rows_sign = np.ones((1, 6))
    assert q.stats_of(fr, val[:, None], np.ones((12, 1)), code, by_meet=True)[0][wet, 0, 0] == pytest.approx(1.0)


def test_chance_counting():
    """(6 本目。v1.3 で替えた数えの守り)z を「割ってから平均を引く」順にする・同じ値を「以上」に数えない・線と偶然の度合いの境を
    ずらす、のどれかで落ちる(1 回きりの読みが、何も無いのに出る・向きと逆になる)。"""
    rng = np.random.default_rng(0)
    perm = 5.0 + rng.normal(size=(400, 1))  # 入れ替えの平均が 0 でない量
    perm_F = rng.uniform(0.5, 1.5, size=(400, 1))
    # 本当の並びは入れ替えの平均ちょうどで、並びの倍率だけ 4 倍 → z は 0(割ってから引くと大きく負になる)
    z, _zp, mu = q.zscores(np.array([float(perm.mean())]), np.array([4.0]), perm, perm_F)
    assert mu[0] == pytest.approx(5.0, abs=0.2) and abs(z[0]) < 0.2
    mx = np.sort(np.array([1.0, 2.0, 2.0, 2.0, 3.0, 4.0]))
    assert q.family_p(mx, 2.0) == pytest.approx((1 + 5) / 7)  # 同じ値の 3 つも「以上」に数える
    mx = np.sort(rng.normal(size=1999) ** 2)
    line = q.line_at(mx, 0.05)
    assert q.family_p(mx, line) > 0.05 >= q.family_p(mx, np.nextafter(line, np.inf))  # 線は越えて初めて 5% 以下


def test_own_reads_only_earlier_days(tmp_path):
    """g_own の作り直しが当日・後日の着順を読む、前の日の着順を読まない、phase306 の G と違う式になる、のどれかで落ちる。"""
    db = tmp_path / "w.db"
    _db(db)
    before = _own(db)
    ref = p.going_table(db, {TARGET: {f"h{i + 1}": 0.5 for i in range(6)}})[TARGET]["G"][:, 0]
    assert np.abs(before).sum() > 0 and before == pytest.approx(ref, abs=1e-12)
    for rid in ("202444051501", TARGET, "202444052201"):  # 同じ日の前のレース・そのレース・後の日
        _set_finish(db, rid, [6, 5, 4, 3, 2, 1])
    assert np.array_equal(_own(db), before)
    _set_finish(db, "202444050801", [1, 2, 3, 4, 5, 6])  # 前の日(同じ群)
    assert not np.array_equal(_own(db), before)


def test_run_guard(tmp_path):
    """開始の行が 0・2 つ・6 章の外、出力が既にある、counts の時点と入力が違う、のどれかで run が通ると落ちる(2 回目の run・違う入力での run)。"""
    counts = {"race_id_sha256": "a", "block_counts": {"0": [10, 90]}, "frame_sha256": "f", "code_sha256": {"x": "y"}}
    line = f"| 2026-11-18 | 探索(A2) | {q.LEDGER_MARK} |\n"
    good = f"## 5. 前\n{p.LEDGER_CH6}\n{line}"
    q.run_ready(tmp_path, "run", good, counts, dict(counts))
    for text in (f"{p.LEDGER_CH6}\n", good + line, f"## 5. 前\n{line}{p.LEDGER_CH6}\n"):
        with pytest.raises(SystemExit):
            q.run_ready(tmp_path, "run", text, counts, dict(counts))
    with pytest.raises(SystemExit):
        q.run_ready(tmp_path, "run", good, counts, {**counts, "frame_sha256": "g"})
    (tmp_path / "shuffle_fit_started.json").write_text("{}", encoding="utf-8")
    q.run_ready(tmp_path, "run", good, counts, dict(counts))  # 別の段の出力では止まらない
    with pytest.raises(SystemExit):
        q.run_ready(tmp_path, "shuffle_fit", good, counts, dict(counts))
