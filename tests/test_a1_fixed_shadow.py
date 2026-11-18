"""修正版の予想1(phase314)のテスト(設計 reports/phase314_a1_fixed_shadow_design.md 5 章の常設 6 本)。
予想1(今の中央の本命の予想。コードと設定は凍結中)を 3 つの方式で計算するモジュールと、開催日ごとの記録のスクリプトを確かめる。
「本命の予想」は、中央競馬の検定と記録で使う予想のこと(predictions の is_primary が予想1)。「本命」は ◎ の馬の意味ではない。
中央の画面の印は、11/14 から予想2 が出している。
「凍結中」は reports/model_freeze.json の対象で、承認なしにはコードも設定も変えないこと。
  current = 現行方式(今の予想1 をそのまま計算)。
  fixed   = 修正方式(3 つの直しを入れた予想1)。
  window  = 比較方式(今と同じ手順のまま、基準値と係数 β だけを同じ過去の期間(修正方式と同じ 2021-01〜2023-12)で
            作り直した物。合否には使わない)。
作り物の出馬表と過去の成績だけを使う(本物の DB・config・毎朝の本番の予想の記録(T3)は読まない)。"""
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
    """T3 が書く記録の行の形(scripts/oddscap/morning.py:184-186): 確率は json、買い・少額・見送りの区分は SkipDecision の repr。"""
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
    """現行方式は、同じプロセスの中で先に修正方式を動かした後でも、本番の predict_race(T3 の呼び方)と同じ勝率・◎・
    買い・少額・見送りの区分になり、T3 の記録の行の形にして比べても「合う」になる。keiba.db のコピーの書き換えか騎手名の差し替えが
    現行方式に残る(元に戻し忘れ・コピーの共有)か、呼び方が T3 とずれたら落ちる。"""
    src, html, rid, day = parts.probe_db(), parts.probe_html(), parts.PROBE_RACE, parts.PROBE_DAY
    kw = dict(rules=parts.probe_rules(), calibration=None, artifact=None)
    _r, prod = cli.predict_race(rid, parts._Replay(html), TwoStageCache(sqlite3.connect(":memory:")), _copy(src),
                                auto_fetch_odds=False, as_of=day, model_v2=None, batch_race_date=day,
                                rules=kw["rules"], calibration=None)   # 本番の答えは、騎手名の差し替えもコピーの書き換えもしていない最初に作る
    t3 = parts.t3_view(_t3_row(prod))
    fixed, _ = parts.run_arm("fixed", _copy(src), day, [(rid, html)], **kw)
    cur, _ = parts.run_arm("current", _copy(src), day, [(rid, html)], **kw)
    assert fixed[rid]["win"] != cur[rid]["win"]          # 直しが効く入力であること
    assert parts.compare_t3(cur[rid], t3) is None
    assert parts.compare_t3(fixed[rid], t3) is not None


def test_preprocess_keeps_race_with_scratch_and_stop():
    """取消・中止の馬がいるレースを過去の成績から丸ごと除かず、取消は頭数から外し、中止は最下位・時計を空にし、
    着順が全頭空のレースは触らない。着順の空いた馬が 1 頭でもいるレースを丸ごと除く今の扱いに戻すか、
    取消と中止の見分け(オッズの有無)を入れ替えたら落ちる。"""
    conn = parts.probe_db()
    stats = parts.preprocess_history(conn)
    r2 = conn.execute("SELECT horse_id, finish_position, time FROM entries WHERE race_id='202605010201' ORDER BY horse_number").fetchall()
    assert [h for h, _f, _t in r2].count("2023000003") == 0 and len(r2) == 4     # 取消は消える
    assert ("2023000006", 4, None) in r2                                         # 中止は最下位(残り 4 頭)・時計は空
    assert conn.execute("SELECT COUNT(*) FROM entries WHERE race_id='202605010901' AND finish_position IS NULL").fetchone()[0] == 3
    assert build_feature_history(conn, before_date=parts.PROBE_DAY).has_history("2023000006")  # 中止の馬が走ったのはこのレースだけ
    assert (stats["scratched_rows"], stats["stopped_rows"], stats["stopped_with_time"]) == (1, 1, 1)


def test_jockey_patch_reads_db_short_name_only_inside():
    """出馬表の長い騎手名で、DB の短い名前の成績が差し替え(jockey_key_patch)の中でだけ引ける。
    そろえる処理を外すか、抜けた後に元に戻し忘れたら落ちる。"""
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
    """払戻の計算では、次の 5 つを外し、◎ の競走中止は 0 円にする。
    ・返還(◎ が取消・除外)
    ・◎ の馬番の行なし(結果の表に ◎ の馬番の行が無い。返還と別に数える)
    ・払戻の行が合わない(◎ が 1 着なのに組番の合う単勝の行が無い。黙って 0 円にしない)
    ・結果なし(全頭の着順が空 = レースの中止を含む)
    ・払戻の行なし
    2 つの方式をまとめるときは、◎ が片方の方式だけ返還のレースもレースごと外す(片方の払戻だけを残さない)。
    判定の対象には、次の行を入れない。
    ・事前登録が無い
    ・発走時刻が無い
    ・発走より後に計算した
    ・同じレースの現行方式と修正方式の 2 行で、keiba.db のコピーが違う
    ・修正版のファイルの sha か見本テストの値が、事前登録と違う
    どれかの扱いを変えたら落ちる。"""
    entries = [(1, 1, 2.0), (2, None, None), (3, None, 5.0), (4, 2, 8.0)]
    pays = [("1", 300)]
    assert parts.settle_win(2, entries, pays) == {"status": "excluded", "reason": "refund"}
    assert parts.settle_win(9, entries, pays)["reason"] == "no_honmei_row"
    assert parts.settle_win(1, entries, [("4", 800)])["reason"] == "payout_mismatch"
    assert parts.settle_win(3, entries, pays) == {"status": "ok", "stake": 100, "ret": 0}
    assert parts.settle_win(1, entries, pays) == {"status": "ok", "stake": 100, "ret": 300}
    assert parts.settle_win(1, [(1, None, 2.0), (2, None, None)], pays)["reason"] == "no_result"
    assert parts.settle_win(1, entries, [])["reason"] == "no_payout"
    assert parts.settle_race({"current": 1, "fixed": 2}, entries, pays) == {"status": "excluded", "reason": "fixed_refund"}
    assert parts.settle_race({"current": 1, "fixed": 4}, entries, pays)["arms"]["current"]["ret"] == 300
    lines = _lines()
    reg = {"own_sha256": {"x": "1"}, "probe": "p"}
    assert parts.countable(lines, reg) == (True, None)
    assert parts.countable(lines, None) == (False, "no_registration")
    assert parts.countable(lines, dict(reg, probe="other")) == (False, "version")
    late = dict(lines, fixed=dict(lines["fixed"], out=dict(lines["fixed"]["out"], computed_at="2026-12-05T10:06:00+09:00")))
    assert parts.countable(late, reg) == (False, "late")
    assert parts.countable(dict(lines, current=dict(lines["current"], post_time=None)), reg) == (False, "no_post_time")
    assert parts.countable(dict(lines, fixed=dict(lines["fixed"], snapshot={"sha256": "later"})), reg) == (False, "snapshot_mixed")


def test_counts_outputs_only_counts(tmp_path, monkeypatch):
    """件数の集計(counts)は DB を開かず、払戻の計算(settle_win)も呼ばず、出力は決まった件数と状態だけ
    (研究方針 14.4「途中閲覧の共通の除外の規則」: 記録の期間中の自動の集計は、件数と状態だけを出す決まり)。
    出力の "construction" は本番との一致確認の件数、"days"・"races" の鍵 "count" は判定の対象の期間(記録の時期)。
    結果の値を足す・DB を読む形に変えたら落ちる。"""
    def boom(*_a, **_k):
        raise AssertionError("件数の集計が DB か払戻の計算に触った")

    shadow.append_lines(tmp_path, "2026-12-05", list(_lines().values()))
    monkeypatch.setattr(sqlite3, "connect", boom)
    monkeypatch.setattr(parts, "settle_win", boom)
    out = shadow.counts(tmp_path, reg={"own_sha256": {"x": "1"}, "probe": "p"}, own={"x": "1"})
    out.pop("made_at")
    assert out == {
        "registered": True, "lines": 2, "broken": 0, "duplicate": 0, "days": {"count": 1}, "races": {"count": 1}, "no_t3": 0,
        "by_arm": {"current": {"ok": 1}, "fixed": {"ok": 1}}, "construction": {"match": 1, "mismatch": {}},
        "snapshot_equal_t3": {"yes": 0, "no": 1}, "honmei_changed": {"fixed": {"same": 0, "changed": 1}},
        "verdict_changed": {"fixed": {"same": 1, "changed": 0}}, "flat_jump": {"flat": 1, "jump": 0}, "current_rules_changed": 0,
        "countable": 1, "not_countable": {}, "prep_last": {"day": "2026-12-05", "scratched_rows": 1}, "run_states": {}}


def test_failed_arm_is_filled_on_next_run(tmp_path, monkeypatch):
    """方式ごとのプログラムが 1 つ落ちても他の方式の行は残り、次の実行では記録できなかった方式だけを記録する。
    T3 の記録の行は lock の中で読み直した物を使う。落ちた方式があるとその日を捨てる・記録済みを日の単位で見る・
    lock の外で読んだ古い行を使う形に戻したら落ちる。"""
    def row(rid):
        return {"race_id": rid, "status": "ok", "recompute_ok": "true", "post_time": "2026-12-05T15:00:00+09:00",
                "probs_json": json.dumps({"win": {"a": 0.6, "b": 0.4}}), "verdict": "SkipDecision(verdict='買い')"}

    early = {"R1": row("R1"), "R3": {"race_id": "R3", "status": "no_ok_row", "reason": "x"}}
    final = dict(early, R2=row("R2"))                      # lock の中で読むと最後のレースが増えている
    calls = {"n": 0}

    def fake_child(arm, day, snap, work, out, refit_path):
        races = json.loads(work.read_text(encoding="utf-8"))["races"]
        if arm == "fixed" and calls["n"] == 0:
            return {"arm": arm, "error": "timeout"}
        return {"arm": arm, "probe": "p", "rules": {"beta": 1.0},
                "out": {rid: {"status": "ok", "win": {"a": 0.6, "b": 0.4}, "honmei": "a", "verdict": "買い",
                              "computed_at": "2026-12-05T07:30:00+09:00"} for rid, _h in races}}

    (tmp_path / "refit.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(shadow, "LOCK", tmp_path / "weekend_batch.lock")
    monkeypatch.setattr(shadow, "read_t3", lambda day, db: (early, {"R1": "<html>"}))
    monkeypatch.setattr(shadow, "read_and_snapshot", lambda day, dest, src, db, sleep: (final, {"R1": "<html>", "R2": "<html>"}, {"sha256": "s"}))
    monkeypatch.setattr(shadow, "run_child", fake_child)
    cfg = {"record_from": "2026-01-01", "count_from": None, "count_to": "2027-04-30", "arms": ["current", "fixed", "window"]}
    kw = dict(wait=False, cfg=cfg, refit_path=tmp_path / "refit.json")
    assert shadow.cmd_run("2026-12-05", tmp_path, **kw)["state"] == "partial"
    calls["n"] = 1
    assert shadow.cmd_run("2026-12-05", tmp_path, **kw)["state"] == "ok"
    assert shadow.cmd_run("2026-12-05", tmp_path, **kw)["state"] == "already"
    lines, _ = shadow.load_lines(tmp_path)
    keys = sorted((ln["race_id"], ln["arm"] or "-") for ln in lines)
    assert keys == [("R1", "current"), ("R1", "fixed"), ("R1", "window"), ("R2", "current"), ("R2", "fixed"), ("R2", "window"),
                    ("R3", "-")]
