"""修正版の予想1(phase314)の、基準値と係数の作り直しのスクリプト(phase314_refit.py)のテスト。1 回だけの実行用(設計 5 章の 2 本と、8.5 の F2 の安全装置の 1 本)。
予想1(今の中央の本命の予想。コードと設定は凍結中)の見送りの基準値(自信スコアがこれ未満なら「見送り」)と
係数 β(勝率の差の付き方を決める値)を、過去のデータから 2 通りに作り直す手順を確かめる。
「本命の予想」は、中央競馬の検定と記録で使う予想のこと(predictions の is_primary が予想1)。「本命」は ◎ の馬の意味ではない。
中央の画面の印は、11/14 から予想2 が出している。
「凍結中」は reports/model_freeze.json の対象で、承認なしにはコードも設定も変えないこと。
  fixed  = 修正方式(3 つの直しを入れた予想1)。
  window = 比較方式(今と同じ手順のまま、基準値と係数 β だけを同じ過去の期間(修正方式と同じ 2021-01〜2023-12)で
           作り直した物。合否には使わない)。
全体テストからは外れる(pytest tests/oneshot/... で動かす)。作り物の DB だけを使う。"""
import sqlite3
import subprocess

import pytest

import phase314_refit as rf
from keiba_ai import storage


def _db(path, races):
    """races = [(race_id, date, [(horse_id, jockey, finish, odds)])]。払戻は単勝の行を 1 つ入れる(値をスクリプトが写さないことを確かめる)。"""
    conn = sqlite3.connect(path)
    storage.init_db(conn)
    for rid, d, rows in races:
        conn.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, direction, track_condition, conditions) "
                     "VALUES (?, ?, '05', '芝', 1600, '左', '良', 'オープン')", (rid, d))
        for i, (hid, jn, fin, odds) in enumerate(rows, 1):
            conn.execute("INSERT INTO entries (race_id, horse_id, post_position, horse_number, jockey_name, weight_carried, "
                         "finish_position, time, passing_order, win_odds) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (rid, hid, i, i, jn, 55.0, fin, 96.0 + (fin or 9) * 0.2, f"{i}-{i}", odds))
        conn.execute("INSERT INTO payouts (race_id, bet_type, combination, payout_yen) VALUES (?, '単勝', '1', 350)", (rid,))
    conn.commit()
    return conn


ROWS = [("h1", "ルメー", 1, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 3, 4.0)]


def test_window_never_reads_outside_or_payout_values(tmp_path):
    """テスト名の window は読み込みの期間(db_window)のことで、比較方式ではない。
    読み込みは 2020-01-01〜2023-12-31 だけで、2019 年・2024 年(別の検証に予約済みの期間)・
    2026 年(最後の検証用に取ってあり、今は使わない期間)の行と、払戻の値は写さない。
    作り直しに使う期間か読み込みの終わりを 2024 年に延ばすか、払戻の列を写す形に変えたら落ちる。"""
    hist, main = tmp_path / "h.db", tmp_path / "m.db"
    _db(hist, [("201905010101", "2019-12-29", ROWS), ("202005010101", "2020-02-01", ROWS), ("202305010101", "2023-09-30", ROWS)]).close()
    _db(main, [("202305020101", "2023-10-01", ROWS), ("202405010101", "2024-01-06", ROWS), ("202605010101", "2026-02-01", ROWS)]).close()
    conn = rf.load(hist, main)
    assert {r[0] for r in conn.execute("SELECT date FROM races")} == {"2020-02-01", "2023-09-30", "2023-10-01"}
    assert [r[1] for r in conn.execute("PRAGMA table_info(payouts)")] == ["race_id", "bet_type"]
    with pytest.raises(RuntimeError):
        rf.check_bounds(("2020-01-01", "2024-03-31"), ("2021-01-01", "2023-12-31"))


def test_fixed_updates_by_day_but_window_by_race():
    """修正方式の手順では、同じ日の 2 レース目の予想の入力(特徴量)が 1 レース目の結果で変わらない(本番と同じく日ごとの更新)。
    比較方式(凍結中の値を作った手順)は 1 レースごとの更新なので変わる。修正方式の手順を 1 レースごとの更新に戻したら落ちる。"""
    day0 = [("h1", "ルメー", 1, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 3, 4.0), ("h4", "Ｃデム", 4, 5.0)]
    ra = [("h1", "ルメー", 1, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 3, 4.0)]
    ra_rev = [("h1", "ルメー", 3, 2.0), ("h2", "武豊", 2, 3.0), ("h3", "川田将", 1, 4.0)]
    rb = [("h4", "ルメー", 1, 2.0), ("h5", "武豊", 2, 3.0), ("h6", "川田将", 3, 4.0)]
    fit = ("2021-01-10", "2021-01-10")

    def scores(ra_rows, how):
        conn = _db(":memory:", [("202105010101", "2021-01-09", day0), ("202105010201", "2021-01-10", ra_rows),
                                ("202105010202", "2021-01-10", rb)])
        cases = (rf.cases_fixed if how == "fixed" else rf.cases_window)(conn, rf.score_fn(), fit)
        return next(c.scores for c in cases if c.race_id == "202105010202")

    assert scores(ra, "fixed") == scores(ra_rev, "fixed")
    assert scores(ra, "window") != scores(ra_rev, "window")


def test_run_needs_mark_committed_inside_ch6(tmp_path, monkeypatch):
    """作り直しの実行(run)は、コミット済みの台帳(HEAD)の 6 章(次の「## 」の手前まで)に開始の印がちょうど 1 つあるときだけ
    台帳の確かめを通る。作業フォルダの台帳を読む形に戻すか、7 章以降の印も 6 章に数える形に戻したら落ちる。"""
    repo = tmp_path / "repo"
    (repo / "reports").mkdir(parents=True)
    led = repo / rf.LEDGER_REL

    def commit(text):
        led.write_bytes(text.encode("utf-8"))
        for a in (["add", "."], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=repo, check=True,
                           capture_output=True)

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    head = f"# 台帳\n## 5. 前\n{rf.LEDGER_CH6}・見た物の記録\n| 2026-11-01 | 記述 | 前の行 |\n"
    row = f"| 2026-11-20 | 開始 | {rf.LEDGER_MARK} |\n"
    monkeypatch.setattr(rf, "git_dirty", lambda: True)   # 台帳の確かめを通ったかを、次の止まり方(未コミットのコード)で見分ける
    kw = dict(log_dir=tmp_path / "logs", out=tmp_path / "out.json", repo=repo)
    commit(head)
    led.write_bytes((head + row).encode("utf-8"))        # 書いただけで、コミットしていない
    with pytest.raises(rf.Stop, match="台帳"):
        rf.cmd_run(**kw)
    commit(head + "## 7. 後\n" + row)                     # 7 章の中
    with pytest.raises(rf.Stop, match="台帳"):
        rf.cmd_run(**kw)
    commit(head + row + "## 7. 後\n")                     # 6 章の中でコミット済み
    with pytest.raises(rf.Stop, match="未コミット"):
        rf.cmd_run(**kw)
