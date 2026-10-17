"""2026-10-18 の表示の直し(着順のバッジ・一覧の結果の行・全頭の一覧の左端・本命が違うのタグを出さない)。手で作った値だけ。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import build_site as bs  # noqa: E402


def test_fin_badge():
    assert "fin f1" in bs.fin_badge(1) and ">1<" in bs.fin_badge(1)
    assert "fin f3" in bs.fin_badge(3)
    assert "class='fin'" in bs.fin_badge(7) and ">7<" in bs.fin_badge(7)
    assert "fin fx" in bs.fin_badge(None) and ">取<" in bs.fin_badge(None)


def _res(done=True):
    rows = [("h1", "A", 5, 1, 3.3, 3), ("h2", "B", 11, 2, 3.1, 6), ("h3", "C", 4, 3, 17.3, 2), ("h4", "D", 10, 6, 4.1, 5)]
    by_name = {n: {"id": h, "num": num, "finish": fp, "odds": o, "name": n, "scratched": False, "frame": pp} for h, n, num, fp, o, pp in rows}
    return {"done": done, "by_name": by_name, "by_id": {v["id"]: v for v in by_name.values()}, "by_num": {v["num"]: v for v in by_name.values()}}


def test_result_line():
    html = bs.result_line({"res": _res()}, "h4", "D")                                  # ◎ は 6 着
    assert html.startswith("<span class='lbl'>結果</span>")
    assert "<span class='lbl'>◎</span><span class='fin' title='6着'>6</span><span class='lbl'>着</span>" in html
    i1, i2, i3 = html.index("title='1着'"), html.index("title='2着'"), html.index("title='3着'")
    assert i1 < i2 < i3 and ">5</span>" in html and ">11</span>" in html                  # 1〜3 着の馬番
    assert bs.result_line({"res": _res(done=False)}, "h4", "D") == ""


def test_hl_row_fin_column():
    row = bs.hl_row("◎", 5, 3, "<b>A</b>", "騎手", "52.2%", "推定3着内率", ["勝率 19.4%"], "top", fin=bs.fin_badge(1))
    assert "hl-row top hasfin" in row and row.index("hl-fin") < row.index("class='mark'")
    assert "hasfin" not in bs.hl_row("", 5, 3, "<b>A</b>", "", "1%", "", [])


def test_no_honmei_diff_tag_in_source():
    src = (ROOT / "scripts" / "build_site.py").read_text(encoding="utf-8")
    assert ">本命が違う</span>" not in src
