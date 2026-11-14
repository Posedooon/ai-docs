"""phase266 中央の画面の目安(scripts/site_gauge.py)と件数の道具(scripts/central_gauge.py)。偽の行だけ。DB・本物の data は触らない。"""

import html
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import central_gauge as cg  # noqa: E402
import site_gauge as g  # noqa: E402

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 14, 9, 0, tzinfo=JST)
e = html.escape


def _pred(horses, odds=None, scratched=None, at="2026-11-14T07:10:00+09:00", top3=None):
    probs = {k: {"name": f"n{k}", "win": 0.1, "top2": 0.2, "top3": (top3 or {}).get(k, 0.3)} for k in horses}
    return {"probs_json": json.dumps(probs), "odds_json": json.dumps(odds) if odds is not None else None,
            "scratched_json": json.dumps(scratched) if scratched else None, "predicted_at": at}


def _row(cond="4回 中山 8日目 サラ系3歳以上 ３勝クラス (混)(特指) 定量 14頭", surface="芝", n=12, scratched=None, src="pre", v2=True):
    keys = [f"h{i}" for i in range(1, n + 1)]
    odds = {f"nh{i}": float(i) for i in range(1, n + 1)}
    a1 = (_pred(keys, odds, scratched), src)
    return {"rid": "202606040801", "date": "2026-11-14", "post_time": "2026-11-14T10:05:00+09:00", "surface": surface,
            "meta": {"name": "テスト", "conditions": cond, "head_count": n, "horses": {f"nh{i}": {"num": i} for i in range(1, n + 1)}},
            "res": {"by_name": {}, "done": False}, "a1": a1, "v2": ((_pred(keys, odds, top3={"h2": 0.9}), "pre") if v2 else None),
            "signals": {"info": {f"h{i}": {"num": i, "pop": i} for i in range(1, n + 1)}}}


def test_config_values_copied_from_source():
    cfg = g.load_config()
    assert cfg["race"]["small_field_max"] == 10 and cfg["horse"]["pop_max"] == 3 and cfg["horse"]["longshot_min_pop"] == 8
    assert cfg["source"]["file"] == "reports/phase230_logs/run.json" and len(cfg["source"]["sha256"]) == 64
    v = cfg["source"]["values"]
    assert v["small_pop1_3"]["top3_pt"] == 0.9453 and v["class3_pop1_3"]["place_roi"] == 79.0313  # 写した値(数え直さない)
    assert set(cfg["horse"]["tags"]) == {"fade", "hour_move", "weak_win", "train_kind", "handicap_up"}


def test_race_gauge_class3_fullwidth_and_small_field():
    r = _row(n=12)
    x = g.race_gauge(r)
    assert x["hits"] == {"maiden": False, "class3": True, "small": False} and x["heads"] == 12 and x["cls"] == "3勝クラス"
    r = _row(n=11, scratched=["nh11(結果)"])  # 取消を引いて 10 頭 → 10 頭以下
    assert g.race_gauge(r)["hits"]["small"] is True and g.race_gauge(r)["heads"] == 10
    r = _row(cond="サラ系2歳 未勝利 馬齢", n=16)
    assert g.race_gauge(r)["hits"] == {"maiden": True, "class3": False, "small": False}
    assert g.race_gauge(_row(cond="サラ系2歳 新馬 馬齢"))["hits"]["maiden"] is False


def test_race_gauge_unknown_and_jump():
    r = _row(cond="")
    assert g.race_gauge(r)["hits"]["maiden"] is None and g.race_gauge(r)["hits"]["class3"] is None
    r["meta"]["horses"], r["meta"]["head_count"] = {}, None
    assert g.race_gauge(r)["hits"]["small"] is None
    assert g.race_gauge(_row(surface=None)) is None  # 障害は出さない


def test_horse_gauge_counts_only_pop1_3_and_maiden_longshots():
    r = _row(cond="サラ系2歳 未勝利 馬齢", n=12)
    r["fade"] = {"h1": {"fade": True}, "h5": {"fade": True}}
    r["hour_move"] = {"by_num": {1: {"label": "1時間で急に売れた"}}}
    r["race_level"] = {"by_key": {"h2": {"show": True, "tag": "weak_win"}, "h3": {"show": True, "tag": "strong_opp"}}}
    r["train_kind"] = {"by_key": {"h1": {"show": True}}}
    r["handicap_up"] = {"by_key": {"h3": {"show": False}}}
    r["unwon"] = {"by_key": {"h9": {"show": True}, "h1": {"show": True}}}
    x = g.central(r)
    hs = x["horse"]["horses"]
    assert x["horse"]["ok"] and hs["h1"]["count"] == 3 and hs["h2"]["count"] == 1 and hs["h3"]["count"] == 0
    assert hs["h5"]["count"] is None and hs["h5"]["counted"] is False  # 4〜7 番人気は数えない(消し候補が当たっていても)
    assert hs["h9"]["count"] == 1 and hs["h8"]["count"] == 0  # 未勝利戦の 8 番人気以下は来にくい人気薄だけ
    assert g.words_of(hs["h1"]) == ["人気ほど来ない", "1時間で急に売れた", "調教が片方だけ"]
    assert hs["h1"]["odds"] == 1.0 and hs["h1"]["name"] == "nh1"
    r2 = _row(n=12)  # 未勝利戦でなければ 8 番人気以下は数えない
    r2["unwon"] = {"by_key": {"h9": {"show": True}}}
    assert g.central(r2)["horse"]["horses"]["h9"]["count"] is None


def test_horse_gauge_not_ok():
    r = _row()
    r["a1"] = None
    assert g.horse_gauge(r) == {"ok": False, "why": "予想1 の予想が無く、札を作れない", "horses": {}}
    r = _row()
    r["signals"] = {"info": {"h1": {"num": 1, "pop": None}}}
    assert g.horse_gauge(r)["ok"] is False


def test_panels_words_and_empty():
    r = _row(n=12)
    r["fade"] = {"h2": {"fade": True}}
    x = g.central(r)
    p = g.race_panel(x, e)
    assert "このレースの目安" in p and "人気馬が来にくい条件: 3勝クラス" in p and "100円に届いていない" in p
    assert g.card_tags(x, e) == ["<span class='tag warn'>3勝クラス(人気馬が来にくい)</span>"]
    r0 = _row(cond="サラ系3歳以上 1勝クラス 定量", n=14)
    assert g.race_panel(g.central(r0), e) == "" and g.card_tags(g.central(r0), e) == []
    pl = g.pop_list_panel(x, e, lambda n: f"[{n}]")
    # 理由のある馬だけ並ぶ(理由の無い 1 番人気を並べたら落ちる)
    assert pl.count("pl-row") == 1 and "2番人気</b> [2] nh2" in pl and ">人気ほど来ない<" in pl and "1番人気" not in pl
    rm = _row(cond="サラ系2歳 未勝利 馬齢", n=12)  # 人気薄は馬番だけの 1 行、候補なしは 1 文
    rm["unwon"] = {"by_key": {"h9": {"show": True}, "h10": {"show": True}}}
    pm = g.pop_list_panel(g.central(rm), e, lambda n: f"[{n}]")
    assert pm.count("pl-row") == 1 and "人気薄(来にくい型)</b> [9] [10]" in pm
    assert "外す候補はいません" in g.pop_list_panel(g.central(_row(n=12)), e, str)
    r["signals"] = {}
    assert "確認できない" in g.pop_list_panel(g.central(r), e, str)


def test_record_once_and_gates(tmp_path):
    g._LAST.clear()
    r = _row()
    x = g.central(r)
    assert g.record(r, x, now=NOW, log_dir=tmp_path, switch="2026-11-14") is True
    assert g.record(r, x, now=NOW, log_dir=tmp_path, switch="2026-11-14") is False  # 同じ中身は書かない
    line = json.loads((tmp_path / "2026-11.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert line["top_v2"] == "h2" and line["a1_src"] == "pre" and line["v2_src"] == "pre" and line["race"]["hits"]["class3"] is True
    txt = (tmp_path / "2026-11.jsonl").read_text(encoding="utf-8")
    assert "finish" not in txt and "payout" not in txt and "place" not in txt  # 結果は書かない
    assert g.record(r, x, now=NOW + timedelta(hours=2), log_dir=tmp_path) is False  # 発走の後
    assert g.record({**r, "post_hoc": True}, x, now=NOW, log_dir=tmp_path) is False
    assert g.record(r, x, now=NOW, log_dir=tmp_path / "b", switch="2026-11-15") is False  # 替えの日より前のレース
    assert g.record({**r, "a1": (r["a1"][0], "batch"), "v2": None}, x, now=NOW, log_dir=tmp_path / "c") is False
    # 予想1 が無くても予想2 の発走前の予想があれば書く(札の記録が途切れたのに気づくため、レビュー 2)
    r2 = {**r, "a1": None}
    assert g.record(r2, g.central(r2), now=NOW, log_dir=tmp_path / "d") is True
    assert json.loads((tmp_path / "d" / "2026-11.jsonl").read_text(encoding="utf-8"))["horse_ok"] is False


def test_counts_only_counts_and_no_db(tmp_path):
    g._LAST.clear()
    r = _row(n=12)
    r["fade"] = {"h1": {"fade": True}, "h2": {"fade": True}}
    r["train_kind"] = {"by_key": {"h1": {"show": True}}}
    g.record(r, g.central(r), now=NOW, log_dir=tmp_path)
    r2 = {**_row(cond="サラ系2歳 未勝利 馬齢", n=10), "rid": "202606040802", "a1": None}
    g.record(r2, g.central(r2), now=NOW, log_dir=tmp_path)
    c = cg.counts(tmp_path)
    assert c["races"] == 2 and c["no_a1_pre"] == 1 and c["horse_not_ok"] == 1
    assert c["race_hits"] == {"class3": 1, "maiden": 1, "small": 1} and c["pop1_3"] == {"0": 1, "1": 1, "2+": 1}
    src = (ROOT / "scripts" / "central_gauge.py").read_text(encoding="utf-8")
    assert "import sqlite3" not in src and "keiba.db" not in src and "payouts" not in src  # 結果の DB を開かない(レビュー 4)
