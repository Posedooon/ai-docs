"""H009b(逃げそうな馬の頭数 × 自分の逃げる確率・位置)の Forward の判定
(提案 reports/proposals/h003_h009b_forward_prereg_draft.md v1.1・F 章)。

- 定義は phase42 の頭数版と同じ(h009_escape_pressure の _make_row・EscapeState・derive・model_X(kind="cur"/"cur_c")・fit_cl・
  top3_probs)。逃げる確率 p =(逃げた回数 + A_PRIOR·p0)/(走数 + A_PRIOR)、過去 WINDOW_DAYS 日の直近 MAX_RUNS 走。
- p0(全体の逃げの割合)は 2024-12-31 の時点の値で凍結する(それより後の日の馬は凍結した p0 を使う)。
- 比べる相手 B_cur(市場 2 列 + v2 の 41)と加えた版(+ C・C_p・C_pos)は Dev 2021〜2024 で 1 回学習して固定(--fix)。
- θ = 1頭あたりの3着内の二値の対数損失の差(B_cur − 加えた版、×1000)。片側 α 0.05、両側 90% 区間。
- 読み込みは scripts/db_window.load_window。2025・2026-01〜09 は過去走の履歴としてだけ読む(評価・学習の行に入れない)。

使い方:
  python scripts/h009b_forward.py --reproduce   phase42 の頭数版(学習 2021〜2023 → 評価 2024、+0.126)を再現する
  python scripts/h009b_forward.py --fix         固定のモデル(Dev 2021〜2024)と M(Dev 2024)を計算して記録する(登録の前に1回)
  python scripts/h009b_forward.py --set-period YYYY-MM-DD   事前登録の完了の後の最初の開催日で期間のファイルを作る(1回だけ)
  python scripts/h009b_forward.py --forward     データの確定日(終了日 + 21 日)以降の最初の実行で1回だけ
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import date as _date
from datetime import timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import db_window as dw  # noqa: E402
import h009_escape_pressure as h9  # noqa: E402
import horse_aptitude as ha  # noqa: E402
import m003_group_compare as mg  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402

OUT_DIR = ROOT / "reports" / "h009b_logs"
P42 = ROOT / "reports" / "phase42_logs" / "dev.json"
P0_FREEZE = "2024-12-31"
FIT = ("2021-01-01", "2024-12-31")
SETTLE_DAYS = 21
PERIOD_FILE = OUT_DIR / "forward_period.json"   # 登録の後に --set-period で作る(sha256 を oos_ledger に記録)
EXPECTED_HALF_YEAR_RACES = 2606 / 2      # Dev 2024 の 2,606R の半年分(事前登録の文書の値)
CODE_FILES = ("h009b_forward.py", "h009_escape_pressure.py", "horse_aptitude.py", "db_window.py", "m003_group_compare.py")


def code_hashes() -> dict:
    """改行をそろえた中身の sha256(作業ツリーの CRLF/LF の違いで変わらない。phase65)。"""
    import hashlib
    return {n: hashlib.sha256((ROOT / "scripts" / n).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for n in CODE_FILES}
MIN_SHARE = 0.5


class FrozenEscapeState(h9.EscapeState):
    """p0 を P0_FREEZE の日の終わりの値で凍結する(それより後の日の判定に使う)。"""

    def __init__(self):
        super().__init__()
        self.frozen: float | None = None
        self.today: str | None = None

    def p0(self) -> float:
        if self.frozen is not None and self.today is not None and self.today > P0_FREEZE:
            return self.frozen
        return super().p0()


def build_window(end: str, row_from: str = h9.DEV[0]) -> list:
    """h009_escape_pressure.build と同じ行を、期間を絞る読み込みで作る(キャッシュしない。row_from より前の行は作らない)。"""
    conn = dw.load_window("1900-01-01", end)
    try:
        hr = ha.load_races(conn, end=end)
        ha.market(hr, fit_period=h9.DEV, fixed=json.loads(h9.P37.read_text(encoding="utf-8"))["market"])
        mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
        meta = {rid: (d, tr, sf, dist, dr, cond, name) for rid, d, tr, sf, dist, dr, cond, name in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, direction, conditions, race_name FROM races")}
        score_a1 = HorseRaceAdvisor().score
        hist = m2.HorseHistoryV2()
        esc = FrozenEscapeState()
        dated = m2._races_by_date(conn)
        start = _date.fromisoformat(dated[0][0])
        out = []
        for d, race_ids in dated:
            if d > P0_FREEZE and esc.frozen is None:
                esc.frozen = h9.EscapeState.p0(esc)   # P0_FREEZE までの全ての日の更新の後の値
            esc.today = d
            loaded = []
            for rid in race_ids:
                race = m2.storage.get_race(conn, rid) or {}
                entries = m2.storage.get_entries_for_race(conn, rid)
                keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
                loaded.append((rid, race, entries, keys))
            in_window = (_date.fromisoformat(d) - start).days >= m2.WARMUP_DAYS
            for rid, race, all_entries, all_keys in loaded:
                if d < row_from or not in_window:
                    continue
                rr = h9._make_row(rid, d, race, all_entries, all_keys, meta, mk, hist, esc, score_a1)
                if rr is not None:
                    out.append(rr)
            hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
            esc.update_day(h9._escape_recs(loaded, meta, mk))
        return out
    finally:
        conn.close()


def features(races) -> dict:
    s_d = h9.q_scale(races)
    return {r.race_id: h9.derive(r, s_d, use_q=False) for r in races}


def fit_pair(train, dvs) -> dict:
    out = {}
    for kind in ("cur", "cur_c"):
        Xtr = [h9.model_X(r, dvs[r.race_id], kind, False) for r in train]
        out[kind] = h9.fit_cl(h9.stack(train, Xtr))
    return out


def gain(models, ev, dvs, n_boot: int = 10_000) -> dict:
    ys = [r.top3 for r in ev]
    p = {k: h9.top3_probs(models[k], [h9.model_X(r, dvs[r.race_id], k, False) for r in ev]) for k in models}
    num = np.array([(h9.binary_ll(a, y) - h9.binary_ll(b, y)).sum() for a, b, y in zip(p["cur"], p["cur_c"], ys)]) * 1000
    den = np.array([len(y) for y in ys], float)
    bb, nb = h9.day_blocks([r.date for r in ev])
    r = h9.ratio_ci(num, den, bb, nb, 0, n_boot)
    return {"gain_x1000": r["est"], "ci90": r["ci90"], "ci95": r["ci95"], "races": len(ev), "horses": int(den.sum()),
            "movement": mg.movement(np.concatenate(p["cur_c"]), np.concatenate(p["cur"]), np.concatenate(ys))}


def model_hash(m: dict) -> str:
    b = json.dumps({k: np.asarray(v).round(12).tolist() for k, v in m.items()}, sort_keys=True).encode()
    return hashlib.sha256(b).hexdigest()


def run_reproduce() -> dict:
    """phase42 の頭数版を再現する(学習 2021〜2023 → 評価 2024。既に出力した値)。p0 の凍結は 2024 年までは効かない。"""
    ref = json.loads(P42.read_text(encoding="utf-8"))["reference"]["S1_count_vs_cur"]
    races = build_window(h9.DEV[1])
    dvs = features(races)
    models = fit_pair(h9.period(races, h9.P2_TRAIN), dvs)
    g = gain(models, h9.period(races, h9.P2_EVAL), dvs)
    out = {"commit": mg.git_head(), "at": mg.now_iso(), "reproduced": g, "phase42": ref,
           "match": abs(g["gain_x1000"] - ref["gain_x1000"]) < 1e-6, "rows": len(races)}
    mg.OUT_DIR = OUT_DIR
    mg._write("reproduce.json", out)
    return out


def run_fix() -> dict:
    """固定のモデル(Dev 2021〜2024 で 1 回学習)と M(Dev 2024 の市場の期待3着内率で、M003 と同じ規則)。"""
    if (OUT_DIR / "fixed_models.json").exists():
        raise RuntimeError("fixed_models.json が既にあります(固定は1回だけ)")
    races = build_window(h9.DEV[1])
    dvs = features(races)
    models = fit_pair(h9.period(races, FIT), dvs)
    p2024 = np.concatenate([r.exp3 for r in h9.period(races, h9.P2_EVAL)])
    M = mg.m_threshold(p2024)
    out = {"commit": mg.git_head(), "at": mg.now_iso(), "fit_period": FIT, "s_d": h9.q_scale(races),
           "models": {k: {kk: np.asarray(v).tolist() for kk, v in m.items()} for k, m in models.items()},
           "model_sha256": {k: model_hash(m) for k, m in models.items()}, "M": M, "M_x1000": M["M"] * 1000,
           "constants": {"A_PRIOR": h9.A_PRIOR, "WINDOW_DAYS": h9.WINDOW_DAYS, "MAX_RUNS": h9.MAX_RUNS, "C_THRESH": h9.C_THRESH,
                         "MIN_HIST_SHARE": h9.MIN_HIST_SHARE, "MIN_RUNNERS": h9.MIN_RUNNERS, "L2": h9.L2, "STAGE": h9.STAGE,
                         "P0_FREEZE": P0_FREEZE}}
    mg.OUT_DIR = OUT_DIR
    mg._write("fixed_models.json", out)
    return out


def run_forward(today: _date | None = None) -> dict:
    import h003_forward as h3
    FORWARD = h3.forward_period(PERIOD_FILE)
    today = today or _date.today()
    if today < _date.fromisoformat(FORWARD[1]) + timedelta(days=SETTLE_DAYS):
        raise RuntimeError(f"データの確定日({FORWARD[1]} + {SETTLE_DAYS} 日)の前")
    started, result = OUT_DIR / "forward_started.json", OUT_DIR / "forward.json"
    if started.exists() or result.exists():
        raise RuntimeError("forward_started.json か forward.json が既にあります(1回だけ)")
    fx = json.loads((OUT_DIR / "fixed_models.json").read_text(encoding="utf-8"))
    models = {k: {kk: np.array(v) for kk, v in m.items()} for k, m in fx["models"].items()}
    if {k: model_hash(m) for k, m in models.items()} != fx["model_sha256"]:
        raise RuntimeError("固定のモデルのハッシュが違う")
    mg.OUT_DIR = OUT_DIR
    mg._write("forward_started.json", {"started_at": mg.now_iso(), "commit": mg.git_head()})
    races = build_window(FORWARD[1], row_from=FORWARD[0])
    ev = h9.period(races, FORWARD)
    s_d = fx["s_d"]
    dvs = {r.race_id: h9.derive(r, s_d, use_q=False) for r in ev}
    M = fx["M"]["M"] * 1000
    g = gain(models, ev, dvs) if len(ev) >= MIN_SHARE * EXPECTED_HALF_YEAR_RACES else None
    if g is None:
        v = "判定しない(件数が見込みの 50% 未満)"
    else:
        lo, hi = g["ci90"]
        a1 = "0 より良いと区別できる" if lo > 0 else ("0 より悪いと区別できる" if hi < 0 else "0 と区別できない")
        a2 = "M 以上を確認" if lo > M else ("M 以上を排除" if hi < M else "M との関係は区別できない")
        v = f"軸1 {a1}・軸2 {a2}・{'採用の基準を満たす' if (lo > 0 and g['gain_x1000'] >= M) else '採用の基準を満たさない'}"
    out = {"commit": mg.git_head(), "code_sha256": code_hashes(), "period": FORWARD, "races": len(ev), "gain": g, "M_x1000": M, "verdict": v}
    mg._write("forward.json", out)
    return out


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--set-period":
        import h003_forward as h3
        print(json.dumps(h3.set_period(argv[2], PERIOD_FILE), ensure_ascii=False))
        return 0
    cmds = {"--reproduce": run_reproduce, "--fix": run_fix, "--forward": run_forward}
    if len(argv) == 2 and argv[1] in cmds:
        out = cmds[argv[1]]()
        print(json.dumps({k: out[k] for k in out if k in ("match", "rows", "M_x1000", "model_sha256", "verdict")}
                         | ({"gain": out["reproduced"]["gain_x1000"], "phase42": out["phase42"]["gain_x1000"]} if "reproduced" in out else {}),
                         ensure_ascii=False, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
