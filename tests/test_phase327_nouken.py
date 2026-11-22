"""phase327 能力検査のタイムと門別の 2 歳の初出走(設計 reports/phase327_nouken_design.md 5 章のテスト 6 本)。

PDF の位置・馬名・タイムは、形だけをまねた作り物(実在の成績ではない)。
"""

from __future__ import annotations

from datetime import datetime

import pytest
import requests_mock

import phase327_nouken as n
import phase327_nouken_fetch as f


def _block(bx: float, by: float, label: str, horses: list[tuple[str, str, str]], s: float = 1.0) -> list[n.Cell]:
    """見出し「番」が (bx, by) の組 1 つ分の文字(2026-03-12 の PDF の位置の差 × 表の倍率 s をまねた)。horses = (馬名, タイム, 調教師)。"""
    yh = by + 27 * s
    cs = [n.Cell(bx, by, "番"), n.Cell(bx - 1 * s, yh, label), n.Cell(bx + 520 * s, yh + 1 * s, "800m"),
          n.Cell(bx + 235 * s, yh + 1 * s, "." + ".".join(str(i + 1) for i in range(len(horses))))]
    cs += [n.Cell(bx + rel * s, by + 1 * s, name) for name, rel in n.HEAD_REL.items()]  # 列の見出し
    for k, (name, tm, tr) in enumerate(horses):
        a = by - (35 + 36 * k) * s
        cs += [n.Cell(bx + x * s, a + dy * s, t) for x, dy, t in
               ((2, 0, str(k + 1)), (16, 0, name), (278, 0, "55"), (304, 0, "騎手"), (358, -1, tm), (388, 0, tr), (432, 0, "450"),
                (142, 9, "2"), (140, -9, "牝"), (160, 6, "鹿"), (160, -5, "毛"), (194, 9, "チチ"), (194, -9, "ハハ"))]
    return cs


@pytest.mark.parametrize("s", [1.0, 0.64])
def test_parse_page_splits_four_heats_by_position(s):
    """1 ページに左右 2 組 × 上下 2 段の表で、組の見出し・列の位置の割り当て(表の倍率 s の直しを含む)を変えて、
    馬やタイム・右の組の不合格の印を別の組の馬に付けるようになったら落ちる。"""
    R, B = 44 + 585 * s, 742 - 372 * s
    cells = (_block(44, 742, "1R", [("ヒダリウエ", "52.0", "田中淳")], s) + _block(R, 742, "3R", [("ミギウエ", "53.0", "小野望")], s)
             + _block(44, B, "2R", [("ヒダリシタ", "54.0", "角川秀")], s) + _block(R, B, "4R", [("ミギシタ", "55.0", "五十冬")], s))
    cells += [n.Cell(R - 24 * s, 742 - 36 * s, "×"), n.Cell(R + 510 * s, 742 - 33 * s, "タイムオーバー")]  # 右上の馬だけ不合格
    got = {h["race_no"]: [(x["name"], x["time_s"], x["trainer"], x["status"]) for x in h["horses"]] for h in n.parse_page(cells)}
    assert got == {1: [("ヒダリウエ", 52.0, "田中淳", "pass")], 3: [("ミギウエ", 53.0, "小野望", "fail")],
                   2: [("ヒダリシタ", 54.0, "角川秀", "pass")], 4: [("ミギシタ", 55.0, "五十冬", "pass")]}


def _row(name: str, day: str, status: str = "pass", trainer: str = "田中淳", race_no: int = 1) -> dict:
    return {"name": name, "day": day, "race_no": race_no, "no": 1, "status": status, "trainer": trainer,
            "time_s": 52.0 if status == "pass" else None, "distance": 800, "age": 2}


def test_same_name_two_candidates_are_not_matched():
    """同じ年に同名の初出走の馬が 2 頭いるとき、どちらかに能検の行を付けるように変えたら落ちる。"""
    cands = {"A": n.Cand("A", "オナジナマエ", "2026-05-01", "r1", "田中淳司"), "B": n.Cand("B", "オナジナマエ", "2026-06-01", "r2", "田中淳司")}
    m = n.match(cands, [_row("オナジナマエ", "20260312")])
    assert m["A"][0] == m["B"][0] == "同名 2 頭以上"


def test_window_bounds_for_debut_central_and_sessions():
    """窓の境目(デビュー 2026-06-30 まで・中央の記録 2026-06-30 まで・能検の回 2026-06-30 まで)を 1 日でも後ろへずらしたら落ちる。"""
    ents = [("r1", "2026-06-30", "30", 8, "H1", "イレル", "牝2", "田中淳司"),
            ("r2", "2026-07-01", "30", 8, "H2", "イレナイ", "牝2", "田中淳司")]
    assert set(n.debut_candidates(ents)) == {"H1"}
    late = {"H9": n.Cand("H9", "オソイ", "2026-09-01", "r9", "田中淳司")}  # 作り物: デビューが窓の後なら中央の後ろの行も読んでしまう
    assert n.jra_prior([("H9", "2026-07-01")], late) == set()
    assert n.jra_prior([("H9", "2026-06-30")], late) == {"H9"}
    assert [r["day"] for r in n.used_rows([_row("ア", "20260629"), _row("イ", "20260713")])] == ["20260629"]


NIGHT = "2026-11-24"
NOW = datetime(2026, 11, 24, 21, 0, tzinfo=f.JST)


def test_fetch_takes_nothing_with_stop_flag_or_robots_disallow(tmp_path):
    """FETCH_STOP があるのに取る、robots で止められた場所を取る・その時に FETCH_STOP を置かない、のどれかに変えたら落ちる。"""
    paths = f.Paths(tmp_path)
    with requests_mock.Mocker() as m:
        m.get("https://www.hokkaidokeiba.net/robots.txt", text="User-agent: *\nDisallow: /racedata/\n")
        m.get(f.INDEX_URL, text="<html>能力検査成績</html>")
        out = f.run_night(f.make_fetcher(paths, lambda: NOW, NIGHT, sleep=lambda s: None), paths, NIGHT, lambda: NOW)
        assert out["ended"] == "FETCH_STOP" and paths.stop.exists()
        assert [r.url for r in m.request_history] == ["https://www.hokkaidokeiba.net/robots.txt"]
        m.reset_mock()
        out = f.run_night(f.make_fetcher(paths, lambda: NOW, NIGHT, sleep=lambda s: None), paths, NIGHT, lambda: NOW)
        assert out["ended"] == "FETCH_STOP" and m.request_history == []


def test_failed_row_is_not_used_as_last_pass():
    """デビュー前の最後の行が不合格のとき、それを「最後の合格」に使う、不合格だけの馬を照らすのどちらかに変えたら落ちる。"""
    cands = {"A": n.Cand("A", "マエゴウカク", "2026-05-01", "r1", "田中淳司"), "B": n.Cand("B", "フゴウカク", "2026-05-01", "r2", "田中淳司")}
    rows = [_row("マエゴウカク", "20260312"), _row("マエゴウカク", "20260319", "fail"),
            _row("フゴウカク", "20260312", "fail"), _row("フゴウカク", "20260319", "fail")]
    m = n.match(cands, rows)
    assert m["A"][0] == "matched" and m["A"][1]["day"] == "20260312"
    assert m["B"] == ("不合格だけ", None)


def test_g0_needs_all_15_sessions_of_2026():
    """取得が途中で止まって 2026 の 6/30 までの回が 1 回でも欠けた・読めなかったときに、G0 を通すように変えたら落ちる
    (7 本目: 1 回だけの run を欠けたデータで使わないため。reviewer 4 回目)。"""
    full = [f"{d}-00.pdf" for d in n.EXPECTED_2026] + ["20260713-00.pdf", "20250313-00.pdf"]
    assert n.g0_ok(full, {})
    assert not n.g0_ok([p for p in full if not p.startswith("20260616")], {})
    assert not n.g0_ok(full, {"20260402-00.pdf": "読めない"})
    assert n.g0_ok(full, {"20250313-00.pdf": "読めない"})  # 初日の組は読めなければ外すだけ


def test_counts_tables_reject_result_columns():
    """counts の読みに着順・オッズの列や払戻の表を渡しても止まらないように変えたら落ちる(counts は結果を読まない)。"""
    n.check_tables(n.COUNTS_TABLES)
    for bad in ({**n.COUNTS_TABLES, "entries": n.COUNTS_TABLES["entries"] + ", finish_position"},
                {**n.COUNTS_TABLES, "entries": n.COUNTS_TABLES["entries"] + ", win_odds"},
                {**n.COUNTS_TABLES, "payouts": "race_id, bet_type"}):
        with pytest.raises(SystemExit):
            n.check_tables(bad)
