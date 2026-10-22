"""phase68 地方の表示を中央にそろえる(判定・印・買い目・的中/外れ)。合成のデータはテスト専用。"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import site_nar  # noqa: E402
from keiba_ai import nar_display as nd  # noqa: E402
from keiba_ai.recommend import build_plan_a  # noqa: E402


def _horses(n=10):
    """勝率が馬番の小さいほど高い合成の確率(テスト専用)。3着内率は勝率の順と同じ並び。"""
    w = [float(n - i) for i in range(n)]
    s = sum(w)
    out = []
    for i, x in enumerate(w):
        win = x / s
        out.append({"horse_number": i + 1, "horse_name": f"馬{i + 1}", "post_position": min(8, i // 2 + 1), "win": win,
                    "top2": min(0.95, win * 1.9), "top3": min(0.97, win * 2.7), "scratched": False, "top3_max": i == 0})
    return out


def _row(horses, date="2026-10-15", conds="C2"):
    return {"race_id": "202650101501", "race_date": date, "status": "ok", "post_hoc": 0, "horses": horses,
            "race": {"conditions": conds, "race_name": "テスト"}, "features_json": json.dumps({"names": ["no_history"], "X": [[0.0]] * len(horses)})}


def test_finish_probs_uses_displayed_top3_and_axis_matches_honmei():
    hs = _horses()
    fp = nd.finish_probs(hs, 0.8, 0.65)
    assert fp.top3["1"] == hs[0]["top3"] and fp.top2["2"] == hs[1]["top2"]  # 表示と同じ値(phase68 11章 重大1)
    plan = build_plan_a(fp, ())
    axis = plan.bets[0].horses[0]
    assert nd.marks(hs)[0][1]["horse_number"] == int(axis) == 1  # ◎ と買い目A の軸が同じ馬


def test_marks_tie_and_scratched():
    hs = _horses(6)
    hs[1]["top3"] = hs[2]["top3"]
    hs[5]["scratched"] = True
    m = nd.marks(hs)
    assert [x[0] for x in m] == ["◎", "○", "▲", "△", "☆"] and m[1][2] and m[2][2]  # 同率
    assert all(x[1]["horse_number"] != 6 for x in m)  # 取消は印なし


def test_evaluate_with_rules_versions(tmp_path, monkeypatch):
    p = tmp_path / "rules.json"
    p.write_text(json.dumps({"versions": [{"from": "2026-10-11", "skip_cutoff": 0.99, "grade_cutoffs": [0.995, 0.993, 0.992, 0.991]},
                                          {"from": "2026-11-01", "skip_cutoff": 0.01, "grade_cutoffs": [0.9, 0.8, 0.7, 0.6]}]}), encoding="utf-8")
    monkeypatch.setattr(nd, "RULES_PATH", p)
    ev = nd.evaluate(_row(_horses()))
    assert ev["verdict"] == "見送り" and ev["has_rules"]  # 10/15 は 1 つ目の版(基準 0.99)
    ev2 = nd.evaluate(_row(_horses(), date="2026-11-02"))
    assert ev2["verdict"] == "買い" and ev2["bets"]
    assert nd.evaluate(_row(_horses(), conds="2歳 新馬"))["verdict"] == "見送り"


def _res(finish, pays, scratched=None, full=True, source="official"):
    return {"source": source, "finish": finish, "pays": pays, "cancelled": False, "full": full, "scratched": scratched, "note": ""}


def test_judge_bet_cases():
    fin = {1: 1, 2: 2, 3: 3, 4: None, 5: 4}
    pays = [("複勝", "1", 120, 1), ("ワイド", "1-2", 300, 1), ("ワイド", "1-3", 400, 2), ("ワイド", "1-3", 100, 2)]
    assert nd.judge_bet({"type": "ワイド", "nums": [3, 1]}, _res(fin, pays, set()))["yen"] == 500  # 同着の行は足す
    assert nd.judge_bet({"type": "ワイド", "nums": [1, 5]}, _res(fin, pays, set()))["hit"] is False
    assert nd.judge_bet({"type": "ワイド", "nums": [1, 4]}, _res(fin, pays, {4}))["refund"]  # 取消は返還
    assert nd.judge_bet({"type": "ワイド", "nums": [1, 4]}, _res(fin, pays, None, source="live"))["unknown"]  # 速報は取消か中止か不明
    assert nd.judge_bet({"type": "馬単", "nums": [1, 2]}, _res(fin, pays, set()))["unknown"]  # 払戻の行が無い券種
    assert nd.judge_bet({"type": "複勝", "nums": [1]}, _res(fin, pays, set(), full=False, source="live"))["unknown"]  # 全頭そろわない速報
    w = nd.judge_bet({"type": "複勝", "nums": [1]}, None)
    assert w["hit"] is None and not w["unknown"]  # 結果なし = 結果待ち
    live_dnf = {**_res(fin, pays, None, source="live"), "started_dnf": {4}}
    d = nd.judge_bet({"type": "ワイド", "nums": [1, 4]}, live_dnf)  # 発走した馬の競走中止は外れ(2026-10-22 浦和8R)
    assert d["hit"] is False and not d["unknown"] and not d["refund"]
    assert nd.judge_bet({"type": "ワイド", "nums": [1, 4]}, {**_res(fin, pays, {4}), "started_dnf": set()})["refund"]


def test_nar_state_order(monkeypatch):
    r = _row(_horses())
    jd = {"verdict": "買い", "bets": [{"type": "複勝", "nums": [1], "p": 0.5}], "grade": "S"}
    hit = site_nar.nar_state(r, _res({1: 2}, [("複勝", "1", 150, 1)], set()), "2026-10-15", jd)
    assert hit["key"] == "的中"
    miss = site_nar.nar_state(r, _res({1: 5}, [("複勝", "2", 150, 1)], set()), "2026-10-15", jd)
    assert miss["key"] == "不的中"
    wait = site_nar.nar_state(r, _res({1: 2}, [], None, full=False, source="live"), "2026-10-15", jd)
    assert wait["key"] == "結果待ち"  # 全頭そろわない速報は結果待ち
    skip = site_nar.nar_state(r, _res({1: 2}, [], set()), "2026-10-15", {"verdict": "見送り", "bets": []})
    assert skip["key"] == "見送り"


def test_signal_label_marks_region():
    assert "地方S" in site_nar.signal({"verdict": "買い", "grade": "S"})
    assert "判定なし" in site_nar.signal(None)


def test_shutuba_extra_reads_odds_weight_from_real_page():
    """2026-10-15 浦和5R の発走 30 分前の出馬表(実際に取得、テスト専用の fixture)。馬体重の欄の閉じタグが崩れていても読める。"""
    from keiba_ai import nar_shutuba_extra as ex
    p = ex.parse((ROOT / "tests" / "fixtures" / "nar_shutuba_pre30_202650101505.html").read_text(encoding="utf-8"))
    assert len(p) == 12 and p[1] == {"odds": 65.9, "popularity": 9, "body_weight": 439, "body_weight_diff": 2}
    assert ex.parse("") == {}
