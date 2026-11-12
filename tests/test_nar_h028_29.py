"""phase273 地方の当日の偏り(H028)・オッズの動き(H029)の分析の道具(scripts/nar_h028_29.py)のテスト。設計 4 章 4 の 6 本だけ。

DB・台帳・登録・写しは一時フォルダの作り物(本物の keiba_nar.db・台帳は読まない)。見立ての 2 つの設定(config/nar_market_base.json・
config/nar_v4_model.json)と道具の設定は本物を写して使う。出馬表の読み取り(固定の nar.py・nar_shutuba_extra.py)は作り物の本文を読む関数に差し替える。
"""

import json
import shutil
import sqlite3
import zlib
from datetime import date, datetime, timedelta

import numpy as np
import pytest

import nar_h028_29 as nh

T_LOOK = date(2027, 3, 10)


# ---- 作り物 ------------------------------------------------------------------------------------------
@pytest.fixture
def world(tmp_path, monkeypatch):
    """一時フォルダの root(道具・設定の写し、登録、空の DB)。出馬表の本文は JSON(entries・odds)。"""
    for rel in (nh.TOOL, *nh.FIXED):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(nh.ROOT / rel, tmp_path / rel)
    paths = nh.Paths(tmp_path)
    paths.logs.mkdir(parents=True)
    paths.reg.write_text(json.dumps(nh.registration_dict(paths, "test", "2026-11-12T00:00:00+09:00")), encoding="utf-8")
    db = sqlite3.connect(paths.db)
    db.executescript("""
        CREATE TABLE races (race_id TEXT, date TEXT);
        CREATE TABLE nar_predictions (prediction_id INTEGER PRIMARY KEY, race_id TEXT, race_date TEXT, post_time TEXT);
        CREATE TABLE nar_shutuba (race_id TEXT, fetched_at TEXT, sha256 TEXT, body BLOB);
        CREATE TABLE nar_bias_live (race_id TEXT, computed_at TEXT, b_day REAL, n_prior INTEGER, prior_race_ids TEXT, def_version TEXT);
        CREATE TABLE entries (race_id TEXT, horse_id TEXT, finish_position INTEGER, win_odds REAL);""")
    monkeypatch.setattr(nh.fw.nar, "parse_nar_shutuba", lambda html, rid: {"entries": json.loads(html)["entries"]})
    monkeypatch.setattr(nh.ex, "parse", lambda html: {int(k): {"odds": v} for k, v in json.loads(html)["odds"].items()})
    yield paths, db
    db.close()


def _iso(d: str, hm: str) -> str:
    return f"{d}T{hm}:00+09:00"


def add_race(db, d: str, R: int, rng, n: int = 7, winner: int | None = None) -> str:
    """1 レース: 朝(08:30)と発走 20 分前の出馬表、R ≥ 3 なら R−2 以前を前のレースにした偏りの行(発走 30 分前)、着順と確定オッズ。"""
    rid = f"202630{d[5:7]}{d[8:10]}{R:02d}"
    post = datetime.fromisoformat(_iso(d, "15:00")) + timedelta(minutes=30 * R)
    db.execute("INSERT INTO races VALUES (?, ?)", (rid, d))
    db.execute("INSERT INTO nar_predictions (race_id, race_date, post_time) VALUES (?, ?, ?)", (rid, d, post.isoformat()))
    ents = [{"horse_id": f"{rid}-{i}", "horse_number": i, "scratched": False} for i in range(1, n + 1)]
    odds = rng.uniform(1.5, 40.0, n)
    for at, o in (((post - timedelta(minutes=20)).isoformat(), odds), (_iso(d, "08:30"), odds * np.exp(rng.normal(0, 0.3, n)))):
        body = {"entries": ents, "odds": {str(i + 1): float(round(o[i], 1)) for i in range(n)}}
        db.execute("INSERT INTO nar_shutuba VALUES (?, ?, ?, ?)", (rid, at, f"sha-{rid}-{at}", zlib.compress(json.dumps(body).encode())))
    if R >= 3:
        prior = json.dumps([f"{rid[:10]}{r:02d}" for r in range(1, R - 1)])
        db.execute("INSERT INTO nar_bias_live VALUES (?, ?, ?, ?, ?, ?)",
                   (rid, (post - timedelta(minutes=30)).isoformat(), float(rng.normal(0, 0.3)), R - 2, prior, "phase52-v2"))
    w = int(rng.integers(0, n)) if winner is None else winner
    order = [w] + [i for i in range(n) if i != w]
    for pos, i in enumerate(order, 1):
        db.execute("INSERT INTO entries VALUES (?, ?, ?, ?)", (rid, f"{rid}-{i + 1}", pos, float(round(odds[i], 1))))
    return rid


def ready(world) -> tuple:
    """13 日 × 4 レースを入れて写しを作り、台帳に正しい開始の行を置く。"""
    paths, db = world
    rng = np.random.default_rng(11)
    for k in range(12):
        for R in range(1, 5):
            add_race(db, (date(2026, 11, 2) + timedelta(days=k)).isoformat(), R, rng)
    for R in range(1, 5):
        add_race(db, "2027-01-15", R, rng)
    db.commit()
    fz = nh.freeze(paths, today=date(2027, 1, 16))
    good = f"| 2027-03-10 | {nh.MARK}(写し {fz['sha256'][:12]}、level=95) |\n"
    paths.ledger.write_text(good, encoding="utf-8")
    return paths, fz, good


def synthetic(n_races: int, g28: float, g29: float, seed: int) -> tuple[list[dict], dict, dict, dict, dict]:
    """写しの形のレース(馬番の順 = 内 → 外)と、p ∝ p*·exp(g28·b·c + g29·(log q 発走前 − log q 朝)) から引いた勝ち馬。
    列はテストの中で設計の定義から作る(道具の列の符号を逆にすると、ここで作った向きと合わなくなる)。"""
    cfg = nh.load_cfg(nh.Paths())
    m0s, art = nh.load_models(nh.Paths(), cfg)
    rng = np.random.default_rng(seed)
    races, outcomes = [], {}
    for i in range(n_races):
        n = 8
        o_pre = rng.uniform(2.0, 30.0, n)
        o_m = o_pre * np.exp(rng.normal(0, 0.3, n))
        b = float(rng.choice([-0.3, 0.3]))
        q, qm = (1 / o_pre) / (1 / o_pre).sum(), (1 / o_m) / (1 / o_m).sum()
        c = np.arange(n) / (n - 1) - 0.5
        s = np.log(nh.nmb.race_win_probs(m0s, q)) + g28 * b * c + g29 * (np.log(q) - np.log(qm))
        p = np.exp(s - s.max())
        rid = f"r{i:04d}"
        races.append({"rid": rid, "date": f"D{i // 10:03d}", "pre": {"runners": [{"horse_id": f"{rid}-{j}", "horse_number": j + 1, "odds": float(o_pre[j])}
                                                                               for j in range(n)]},
                      "bias": {"b": b}, "morning": {"odds": [float(x) for x in o_m]}, "H028": None, "H029": None})
        outcomes[rid] = {"w": int(rng.choice(n, p=p / p.sum())), "final_odds": None}
    return races, outcomes, cfg, m0s, art


# ---- テスト ------------------------------------------------------------------------------------------
def test_bias_row_choice():
    """偏りの行の選び方を変えて、オッズの時刻より後の行や R−1 以降を含む行を使う・作れないのに除外する・行の無いレースを 0 で残す、ようになったら落ちる。"""
    odds_at = "2026-11-01T15:40:00+09:00"
    rid = lambda r: f"2026301101{r:02d}"  # noqa: E731
    after = ("2026-11-01T15:45:00+09:00", 0.9, 2, json.dumps([rid(1), rid(2)]), "v")  # オッズの時刻の後(見えていない)
    with_r1 = ("2026-11-01T15:30:00+09:00", 0.5, 3, json.dumps([rid(1), rid(2), rid(4)]), "v")  # 5R に 4R(R−1)が入る
    ok = ("2026-11-01T15:15:00+09:00", 0.3, 2, json.dumps([rid(1), rid(2)]), "v")
    assert nh.pick_bias([after, with_r1, ok], 5, odds_at, 2)[:2] == (0.3, "went_back")
    assert nh.pick_bias([ok], 5, odds_at, 2)[:2] == (0.3, "last_row")
    assert nh.pick_bias([after, with_r1], 5, odds_at, 2)[:2] == (0.0, "no_qualifying_row")  # 作れない → 0 で残す
    assert nh.pick_bias([after], 5, odds_at, 2)[:2] == (None, "no_bias_record")  # 見えていた行が無い → 除外
    assert nh.pick_bias([], 2, odds_at, 2)[:2] == (0.0, "r_le_gap")  # 1・2R は行が無くても 0 で残す


def test_window_edges(world):
    """窓の読み方(設定の窓・期間の渡し方)か freeze の待ち方を変えて、2026-10-15 か 2027-01-16 のレースが写しに入る・窓の両端の日が抜ける、
    朝の予想がある最後の日か 01-15 以降のレースが races に無いのに写す、または 01-15 に開催が無いと止まり続ける、ようになったら落ちる。"""
    paths, db = world
    rng = np.random.default_rng(0)
    rids = {d: add_race(db, d, 1, rng) for d in ("2026-10-15", "2026-10-16", "2027-01-14", "2027-01-15", "2027-01-16")}

    def goes() -> bool:
        """前の写しを消して freeze。進めば True、止まれば False。"""
        db.commit()
        for p in (paths.freeze, paths.inputs):
            p.unlink(missing_ok=True)
        try:
            nh.freeze(paths, today=date(2027, 1, 16))
        except SystemExit:
            return False
        return True

    assert goes()
    _fz, inp = nh.load_freeze(paths)
    seen = {r["rid"] for r in inp["races"]} | set(inp["excluded"])
    assert seen == {rids["2026-10-16"], rids["2027-01-14"], rids["2027-01-15"]}
    db.execute("DELETE FROM races WHERE race_id=?", (rids["2027-01-15"],))
    assert not goes()  # 01-15 に朝の予想があるのに races に 01-15 が無い(01-16 はある)→ 止まる
    db.execute("DELETE FROM nar_predictions WHERE race_id=?", (rids["2027-01-15"],))
    assert goes()  # 01-15 に朝の予想も結果も無い(開催なし)・01-14 と 01-16 が races にある → 進む
    db.execute("DELETE FROM races WHERE race_id=?", (rids["2027-01-16"],))
    assert not goes()  # races に 01-15 以降が無い → 止まる


def test_look_stops_before_reading_results(world, monkeypatch):
    """look の前の守り(出力・開始のファイル・登録・写しの sha・前提・開始の行の水準)を外すか、開始のファイルを結果の後に書くように変えたら落ちる。"""
    paths, fz, good = ready(world)
    calls = []
    real = nh.read_outcomes

    def spy(conn, races):
        assert paths.started.is_file()  # 結果を読む直前に開始のファイルがある
        calls.append(1)
        return real(conn, races)

    monkeypatch.setattr(nh, "read_outcomes", spy)
    monkeypatch.setattr(nh, "prereq_problems", lambda p, t: [])

    def stops(started_before: bool = False):
        with pytest.raises(SystemExit):
            nh.look(paths, today=T_LOOK)
        assert not calls and paths.started.is_file() == started_before

    paths.ledger.write_text(good.replace("level=95", "水準は後で"), encoding="utf-8")
    stops()
    paths.ledger.write_text(good, encoding="utf-8")
    monkeypatch.setattr(nh, "prereq_problems", lambda p, t: ["done:alloc"])
    stops()
    monkeypatch.setattr(nh, "prereq_problems", lambda p, t: [])
    for target in (paths.inputs, paths.cfg):  # 写しの sha 違い・登録の対象(設定)の sha 違い
        raw = target.read_bytes()
        target.write_bytes(raw + b" ")
        stops()
        target.write_bytes(raw)
    paths.look.write_text("{}", encoding="utf-8")
    stops()
    paths.look.unlink()
    paths.started.write_text("{}", encoding="utf-8")
    stops(started_before=True)
    paths.started.unlink()
    nh.look(paths, today=T_LOOK)
    assert calls == [1] and paths.look.is_file()


def test_gap_cap_boundary():
    """記録の欠けの割合の数え方か上限の比べを変えて、ちょうど 20% で「読めない」になる・越えても読める・朝の表示の無いレースを欠けに数える・
    発走時刻なしのレースを欠けに数えない(H028・H029 とも)、ようになったら落ちる。"""
    races, outcomes, cfg, m0s, art = synthetic(40, 0.0, 0.0, seed=2)
    excluded = {f"e{i}": ("no_snapshot_in_window" if i % 2 else "parse_fail:ValueError") for i in range(10)}
    inp = {"races": races, "excluded": excluded, "def_versions": {}}
    out = nh.analyze(inp, outcomes, cfg, m0s, art, 95.0)["hypotheses"]
    assert [out[h]["gap_share"] for h in nh.HYPS] == [0.2, 0.2] and out["H028"]["readable"] and out["H029"]["readable"]
    extra = dict(races[0], rid="gap", H028="no_bias_record", H029="no_morning_odds")  # H028 の欠け・H029 は対象の外
    out = nh.analyze({**inp, "races": races + [extra]}, outcomes, cfg, m0s, art, 95.0)["hypotheses"]
    assert out["H028"]["reading"] == "読めない" and out["H028"]["gap_share"] > 0.2
    assert out["H029"]["gap_share"] == 0.2 and out["H029"]["readable"] and out["H029"]["reading"] != "読めない"
    out = nh.analyze({**inp, "excluded": {**excluded, "np": "no_post_time"}}, outcomes, cfg, m0s, art, 95.0)["hypotheses"]
    for h in nh.HYPS:  # 発走時刻なし 1 つで欠けと分母が 1 ずつ増え(11 ÷ 51)、20% を越えて読めない
        assert out[h]["gaps"].get("no_post_time") == 1 and out[h]["gap_share"] == 11 / 51 and out[h]["reading"] == "読めない", (h, out[h])


FORBIDDEN = ("人気", "pop", "馬場", "condition", "場", "track", "クラス", "class", "回収", "roi", "払戻", "payout", "着順", "finish",
             "horse", "馬ごと", "prob")


def test_look_output_has_no_breakdowns(world, monkeypatch):
    """look の出力に人気・馬場状態・場・クラスの内訳や回収率・着順・馬ごとの見込みの鍵が足されたら落ちる(途中で見ない物の守り、研究方針 14.4)。"""
    paths, _fz, _good = ready(world)
    monkeypatch.setattr(nh, "prereq_problems", lambda p, t: [])
    out = nh.look(paths, today=T_LOOK)
    assert json.loads(paths.look.read_text(encoding="utf-8")) == json.loads(json.dumps(out, ensure_ascii=False))

    def keys(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield str(k)
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)

    bad = sorted({k for k in keys(out) if any(w in k.lower() for w in FORBIDDEN)})
    assert not bad, bad


def test_direction_of_columns_and_loss():
    """列(b × c・朝からの log q の差)・当てはめ・対数損失の差・読みの言葉のどれかの符号を逆に書いたら落ちる(作り物の勝ち馬は γ > 0 で引く)。"""
    races, outcomes, cfg, m0s, art = synthetic(400, 4.0, 1.5, seed=5)
    out = nh.analyze({"races": races, "excluded": {}, "def_versions": {}}, outcomes, cfg, m0s, art, 95.0)["hypotheses"]
    for h in nh.HYPS:
        x = out[h]
        assert x["gamma"] > 0 and x["logloss_diff"]["in_window"] > 0 and x["logloss_diff"]["five_blocks"] > 0, (h, x)
    assert out["H028"]["reading"] == "上積みが見える"
    assert out["H029"]["direction"] == "朝より売れた馬が発走前のオッズの見込みより来る"
