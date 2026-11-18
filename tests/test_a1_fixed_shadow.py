"""phase314 予想1 を直した別の版の守り(設計 reports/phase314_a1_fixed_shadow_design.md 5 章の常設 5 本)。
合成の出馬表と履歴だけを使う(本物の DB・config・T3 の記録は読まない)。"""
import json
import sqlite3

import a1_fixed_parts as parts
import a1_fixed_shadow as shadow
from keiba_ai import cli
from keiba_ai.backtest import build_feature_history
from keiba_ai.cache import TwoStageCache
from keiba_ai.features import FeatureHistory


def _copy(src: sqlite3.Connection) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    src.backup(c)
    return c


def _t3_row(pred) -> dict:
    """T3 が書く形(scripts/oddscap/morning.py:184-186): 確率は json、判定は SkipDecision の repr。"""
    fp = pred.finish
    return {"probs_json": json.dumps({"win": fp.win, "top2": fp.top2, "top3": fp.top3}), "verdict": str(pred.skip_decision)}


def _lines(phase: str = "count") -> dict:
    out = {"status": "ok", "honmei": "a", "verdict": "買い", "win": {"a": 0.6, "b": 0.4}, "conditions": "サラ系３歳以上 オープン",
           "rules_dropped": False, "computed_at": "2026-12-05T07:30:00+09:00"}
    base = {"v": 1, "phase": phase, "day": "2026-12-05", "race_id": "202606050101", "status": "ok",
            "post_time": "2026-12-05T10:05:00+09:00", "version": {"own": {"x": "1"}, "probe": "p"}}
    return {"current": dict(base, arm="current", out=out, match_t3=None),
            "fixed": dict(base, arm="fixed", out=dict(out, honmei="b"), prep={"scratched_rows": 1})}


def test_current_arm_matches_production_even_after_fixed_arm():
    """今の決まりの腕は、直した腕を先に動かした同じプロセスでも本番の predict_race(T3 の呼び方)と同じ勝率・◎・判定になり、
    T3 の行の形で「合う」と判定される。前処理か騎手名の差し替えが漏れる(戻し忘れ・写しの共有)か、呼び方が T3 とずれたら落ちる。"""
    src, html, rid, day = parts.probe_db(), parts.probe_html(), parts.PROBE_RACE, parts.PROBE_DAY
    kw = dict(rules=parts.probe_rules(), calibration=None, artifact=None)
    _r, prod = cli.predict_race(rid, parts._Replay(html), TwoStageCache(sqlite3.connect(":memory:")), _copy(src),
                                auto_fetch_odds=False, as_of=day, model_v2=None, batch_race_date=day,
                                rules=kw["rules"], calibration=None)   # 本番の答えは何も差し替えていない最初に作る
    t3 = parts.t3_view(_t3_row(prod))
    fixed, _ = parts.run_arm("fixed", _copy(src), day, [(rid, html)], **kw)
    cur, _ = parts.run_arm("current", _copy(src), day, [(rid, html)], **kw)
    assert fixed[rid]["win"] != cur[rid]["win"]          # 直しが効く入力であること
    assert parts.compare_t3(cur[rid], t3) is None
    assert parts.compare_t3(fixed[rid], t3) is not None


def test_preprocess_keeps_race_with_scratch_and_stop():
    """取消・中止の馬がいるレースを丸ごと落とさず、取消は頭数から外し、中止は最下位・時計を空にし、着順が全頭空のレースは触らない。
    丸ごと落としに戻すか、取消と中止の見分け(オッズの有無)を入れ替えたら落ちる。"""
    conn = parts.probe_db()
    stats = parts.preprocess_history(conn)
    r2 = conn.execute("SELECT horse_id, finish_position, time FROM entries WHERE race_id='202605010201' ORDER BY horse_number").fetchall()
    assert [h for h, _f, _t in r2].count("2023000003") == 0 and len(r2) == 4     # 取消は消える
    assert ("2023000006", 4, None) in r2                                         # 中止は最下位(残り 4 頭)・時計は空
    assert conn.execute("SELECT COUNT(*) FROM entries WHERE race_id='202605010901' AND finish_position IS NULL").fetchone()[0] == 3
    assert build_feature_history(conn, before_date=parts.PROBE_DAY).has_history("2023000006")  # 中止の馬が走ったのはこのレースだけ
    assert (stats["scratched_rows"], stats["stopped_rows"], stats["stopped_with_time"]) == (1, 1, 1)


def test_jockey_patch_reads_db_short_name_only_inside():
    """出馬表の長い騎手名で、DB の短い名前の成績が差し替えの中でだけ引ける。そろえる処理を外すか、抜けた後に戻し忘れたら落ちる。"""
    h = build_feature_history(parts.probe_db(), before_date=parts.PROBE_DAY)
    kw = dict(post_position=1, surface="芝", date=parts.PROBE_DAY, head_count=5, distance_m=1600, direction="左",
              track_condition="良", weight_carried=55.0)
    short = h.get_features("2023000001", "ルメー", "05", **kw)
    assert h.get_features("2023000001", "ルメール", "05", **kw) != short
    orig = FeatureHistory.get_features
    with parts.jockey_key_patch():
        assert h.get_features("2023000001", "ルメール", "05", **kw) == short
    assert FeatureHistory.get_features is orig


def test_settle_and_count_rules():
    """返還(◎ の取消・出走表に無い)と結果なし(全頭の着順が空 = レースの中止を含む)・払戻の行なしは外し、◎ の競走中止は 0 円。
    発走より後に計算した行と、版の印が登録と違う行は数えない。どれかの扱いを変えたら落ちる。"""
    entries = [(1, 1, 2.0), (2, None, None), (3, None, 5.0), (4, 2, 8.0)]
    pays = [("1", 300)]
    assert parts.settle_win(2, entries, pays) == {"status": "excluded", "reason": "refund"}
    assert parts.settle_win(9, entries, pays)["reason"] == "refund"
    assert parts.settle_win(3, entries, pays) == {"status": "ok", "stake": 100, "ret": 0}
    assert parts.settle_win(1, entries, pays) == {"status": "ok", "stake": 100, "ret": 300}
    assert parts.settle_win(1, [(1, None, 2.0), (2, None, None)], pays)["reason"] == "no_result"
    assert parts.settle_win(1, entries, [])["reason"] == "no_payout"
    lines = _lines()
    reg = {"own_sha256": {"x": "1"}, "probe": "p"}
    assert parts.countable(lines, reg) == (True, None)
    assert parts.countable(lines, dict(reg, probe="other")) == (False, "version")
    late = dict(lines, fixed=dict(lines["fixed"], out=dict(lines["fixed"]["out"], computed_at="2026-12-05T10:06:00+09:00")))
    assert parts.countable(late, reg) == (False, "late")


FORBIDDEN = ("payout", "stake", "return", "yen", "roi", "hit", "finish", "diff", "interval", "払戻", "回収", "的中", "着順", "区間", "差")


def _strings(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)
    elif isinstance(obj, str):
        yield obj


def test_counts_outputs_no_outcome_values(tmp_path):
    """数えの道具の出力は件数と状態だけで、払戻・回収率・的中・差・区間・着順の値が無い(研究方針 14.4)。結果の値を出す形に変えたら落ちる。"""
    shadow.append_lines(tmp_path, "2026-12-05", list(_lines().values()))
    out = shadow.counts(tmp_path)
    words = [w.lower() for w in _strings(out)]
    assert [w for w in words for tok in FORBIDDEN if tok in w] == []
    assert out["countable"] == 1 and out["honmei_changed"] == {"fixed": {"same": 0, "changed": 1}}
