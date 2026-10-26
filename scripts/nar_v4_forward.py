"""phase122 地方 v4 の Forward(reports/phase122_nar_v4_design.md 1・3 章)。読み取りのみ・ネットワークなし。方式 F2(影の予想は作らない)。

使い方:
  python scripts/nar_v4_forward.py register --start YYYY-MM-DD   登録(1 回)。HEAD・コード・config の sha256 と期間を reports/nar_v4_registration.json に固定
  python scripts/nar_v4_forward.py verify                         登録の対象のハッシュが今と同じか
  python scripts/nar_v4_forward.py counts [--from D --to D]       発走前の出馬表(nar_pre の行)の件数と除外の理由だけ(値は見ない)
  python scripts/nar_v4_forward.py calib-m0 [--to D]              登録の前に 1 回: 10/16〜前日の発走前オッズで M0 だけの勝率の校正(v4 は計算しない)
  python scripts/nar_v4_forward.py look --k 1|2|3                 確認(各 1 回)。台帳に開始の行があるとき。D・境界・見切り・副指標

- 発走前のオッズ = nar_shutuba の行のうち fetched_at が発走の 35〜15 分前(nar_pre の窓)の最後の行。出走する馬・馬番・オッズはその HTML から読む
  (DB の entries は着順にだけ使う)。行なし / オッズの欠け / 3 頭未満 / 発走時刻なし のレースは主から外して数える。除外 > 20% なら判定しない。
- 主 D = M0 − v4 の勝ちの対数損失(同じレース)。境界は Lan–DeMets の消費関数(O'Brien–Fleming 型、片側 0.025)、情報の割合 = 件数 ÷ 7,500。
  採用 = z ≥ 境界 かつ 点推定 ≥ M(0.003)。見切り(拘束しない)= 点推定 ≤ 0 または条件付き検出力 < 20%。最後の確認は残りの α を全部使う。
- α の外の「採用の判断」(台帳に 3 点を先に書く)。途中で見る量は D と件数(副指標は記述)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import subprocess
import sys
import zlib
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import train_nar_market as tm  # noqa: E402
from keiba_ai import nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_shutuba_extra as ex  # noqa: E402
from keiba_ai import nar_v4 as v4  # noqa: E402
from keiba_ai.model_v2 import DNF_POSITION, ConditionalLogit, RaceRow  # noqa: E402

JST = timezone(timedelta(hours=9))
NAR_DB = ROOT / "keiba_nar.db"
LOG = ROOT / "reports" / "phase122_logs"
REG_PATH = ROOT / "reports" / "nar_v4_registration.json"
MODEL_PATH = ROOT / "config" / "nar_v4_model.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase122 look {k} の開始の行"
MODULES = ("scripts/nar_v4_forward.py", "scripts/train_nar_market.py", "scripts/m003_group_compare.py", "src/keiba_ai/nar_v4.py",
           "src/keiba_ai/nar_shutuba_extra.py", "src/keiba_ai/nar.py", "src/keiba_ai/model_v2.py")
FIXED_FILES = ("config/nar_v4_model.json", "uv.lock")
SPEC = {"m": 0.003, "alpha_one_sided": 0.025, "planned_races": 7_500, "look_months": (2, 4, 6), "exclude_cap": 0.2, "futility_cp": 0.2,
        "n_boot": 10_000, "seed": 0, "window_minutes": (35, 15), "decision": "採用 = z ≥ Lan–DeMets(OBF 型)の境界 かつ 点推定 ≥ m。見切り(拘束しない)= 点推定 ≤ 0 または条件付き検出力 < futility_cp",
        "outside_alpha": "モデルの採用の判断(α の外、v3 の Forward と同じ類)。結果は仮説の確認として数えず、v4 を影に採用してよいかの判断だけに使う。合格しても nar_v1 の置き換えには別の登録と承認が要る(ユーザーの決定 2026-10-26)"}
CALIB_FROM = "2026-10-16"
LIVE_GROUPS = {"G3", "G4", "G7"}  # 発走前の出馬表だけで作れる群(履歴を使う群は look に対応していない)


# ---- 境界(Lan–DeMets、O'Brien–Fleming 型の消費関数) ---------------------------------------------
def spend(t: float, alpha: float) -> float:
    """片側 α の OBF 型の消費関数 α*(t) = 2 − 2Φ(z_{1−α/2} / √t)。t = 1 で α。"""
    t = min(max(t, 1e-9), 1.0)
    return float(2 - 2 * norm.cdf(norm.ppf(1 - alpha / 2) / np.sqrt(t)))


def boundaries(fractions: list[float], alpha: float = 0.025, final_spends_all: bool = True, grid: float = 0.01, lim: float = 8.0) -> list[float]:
    """情報の割合 fractions(増加)ごとの片側の境界 z。数値積分の再帰(Jennison & Turnbull)。最後は残りの α を全部使う。"""
    xs = np.arange(-lim, lim + grid, grid)
    f = norm.pdf(xs)  # 1 回目の標準化した統計量の密度(越えていない部分)
    out, spent, t_prev = [], 0.0, None
    K = len(fractions)
    for k, t in enumerate(fractions):
        t = min(max(t, 1e-9), 1.0)
        target = alpha if (final_spends_all and k == K - 1) else spend(t, alpha)
        inc = max(target - spent, 0.0)
        if k > 0:
            dt = max(t - t_prev, 1e-9)
            # f_k(z) = ∫ f_{k-1}(x) φ((z√t − x√t_prev)/√dt) √t/√dt dx(x は前回の境界より下だけ)
            kern = norm.pdf((xs[:, None] * np.sqrt(t) - xs[None, :] * np.sqrt(t_prev)) / np.sqrt(dt)) * np.sqrt(t) / np.sqrt(dt)
            f = kern @ f * grid
        tail = np.cumsum(f[::-1])[::-1] * grid  # P(Z ≥ xs[i], 越えていない)
        idx = int(np.searchsorted(-tail, -inc)) if inc > 0 else 0
        b = float(xs[min(idx, len(xs) - 1)]) if inc > 0 else float(lim)
        out.append(b)
        f = np.where(xs < b, f, 0.0)
        spent, t_prev = target, t
    return out


def conditional_power(z: float, t: float, b_final: float) -> float | None:
    """今の推定(傾き z/√t)を真と置いたときに、最後の確認で境界を越える確率。t ≥ 1 なら None。"""
    if t >= 1.0:
        return None
    drift = z / np.sqrt(t)
    return float(1 - norm.cdf((b_final - z * np.sqrt(t) - drift * (1 - t)) / np.sqrt(1 - t)))


# ---- 登録の対象 -----------------------------------------------------------------------------
def sha(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty(paths) -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True).stdout
    return [ln[3:] for ln in out.splitlines() if ln.strip()]


def add_months(d: _date, months: int) -> _date:
    y, m = d.year, d.month + months
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    last = (_date(y + (m // 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return _date(y, m, min(d.day, last))


def register(start: str, path: Path = REG_PATH, now=lambda: datetime.now(JST)) -> dict:
    if path.exists():
        raise SystemExit(f"{path.name} があるので止める(登録は 1 回)")
    d = dirty(MODULES + FIXED_FILES)
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    art = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    bad = set(art["groups"]) - LIVE_GROUPS
    if bad:
        raise SystemExit(f"発走前の出馬表だけで作れない群がある: {sorted(bad)}")
    s = _date.fromisoformat(start)
    if s < now().date():
        raise SystemExit("開始日は今日以降(登録の完了の後の最初の開催日)")
    end = add_months(s, 6) - timedelta(days=1)
    reg = {"note": "phase122 地方 v4 の Forward の登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
           "registered_at": now().isoformat(timespec="seconds"), "head": head(),
           "modules": {m: sha(ROOT / m) for m in MODULES}, "fixed_files": {f: sha(ROOT / f) for f in FIXED_FILES},
           "python": platform.python_version(), "model": {"groups": art["groups"], "l2": art["l2"], "knots": art["knots"], "fit_period": art["fit_period"]},
           "spec": {**SPEC, "start": s.isoformat(), "end": end.isoformat(),
                    "looks": {str(k): add_months(s, mo).isoformat() for k, mo in enumerate(SPEC["look_months"], 1)}}}
    path.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def verify(path: Path = REG_PATH) -> list[str]:
    reg = json.loads(path.read_text(encoding="utf-8"))
    bad = [m for m, h in reg["modules"].items() if sha(ROOT / m) != h] + [f for f, h in reg["fixed_files"].items() if sha(ROOT / f) != h]
    if platform.python_version() != reg["python"]:
        bad.append(f"python {platform.python_version()} != {reg['python']}")
    return bad


# ---- 発走前の出馬表 --------------------------------------------------------------------------
def _html(body) -> str:
    try:
        return zlib.decompress(body).decode("utf-8", "replace")
    except (zlib.error, TypeError):
        return body if isinstance(body, str) else bytes(body).decode("utf-8", "replace")


def post_times(conn, period) -> dict[str, tuple[str, str]]:
    """race_id → (race_date, post_time)。nar_predictions の朝の行(post_time のある最初の行)。"""
    out = {}
    for rid, d, pt in conn.execute("SELECT race_id, race_date, post_time FROM nar_predictions WHERE race_date BETWEEN ? AND ? AND post_time IS NOT NULL "
                                   "ORDER BY prediction_id", period):
        out.setdefault(rid, (d, pt))
    return out


def snapshot_for(conn, rid: str, post_time: str, window=SPEC["window_minutes"]):
    """発走の 35〜15 分前に取った最後の出馬表の行(fetched_at, sha256, body)。"""
    post = datetime.fromisoformat(post_time)
    lo, hi = (post - timedelta(minutes=window[0])).isoformat(), (post - timedelta(minutes=window[1])).isoformat()
    return conn.execute("SELECT fetched_at, sha256, body FROM nar_shutuba WHERE race_id=? AND fetched_at >= ? AND fetched_at <= ? "
                        "ORDER BY fetched_at DESC LIMIT 1", (rid, lo, hi)).fetchone()


def runners_from_html(html: str, rid: str) -> tuple[list[dict], str | None]:
    """出走する馬(取消でない・馬番と ID がある)とオッズ。(runners, 除外の理由)。"""
    try:
        parsed = nar.parse_nar_shutuba(html, rid)
    except Exception as exc:  # noqa: BLE001
        return [], f"parse_fail:{type(exc).__name__}"
    odds = ex.parse(html)
    runners = []
    for e in parsed["entries"]:
        if e.get("scratched") or not e.get("horse_id") or not e.get("horse_number"):
            continue
        o = (odds.get(int(e["horse_number"])) or {}).get("odds")
        runners.append({"horse_id": e["horse_id"], "horse_number": int(e["horse_number"]), "odds": o})
    if len(runners) < 3:
        return runners, "few_runners"
    if any(r["odds"] is None for r in runners):
        return runners, "odds_missing"
    if len({r["horse_id"] for r in runners}) != len(runners):
        return runners, "dup_horse"
    return runners, None


def collect(conn, period, with_results: bool = True) -> tuple[list[dict], dict]:
    """期間のレースごとに {rid, date, post_time, fetched_at, sha, runners, finish, final_odds} か除外の理由。"""
    pts = post_times(conn, period)
    races = {rid: d for rid, d in conn.execute("SELECT race_id, date FROM races WHERE date BETWEEN ? AND ? AND substr(race_id,5,2) <> ?", (*period, nm.BANEI))}
    out, reasons = [], {}
    for rid, d in sorted(races.items(), key=lambda x: (x[1], x[0])):
        if rid not in pts:
            reasons[rid] = "no_post_time"
            continue
        row = snapshot_for(conn, rid, pts[rid][1])
        if row is None:
            reasons[rid] = "no_snapshot_in_window"
            continue
        runners, why = runners_from_html(_html(row[2]), rid)
        if why:
            reasons[rid] = why
            continue
        rec = {"rid": rid, "date": d, "post_time": pts[rid][1], "fetched_at": row[0], "sha": row[1], "runners": runners}
        if with_results:
            fin = {h: (f, w) for h, f, w in conn.execute("SELECT horse_id, finish_position, win_odds FROM entries WHERE race_id=?", (rid,))}
            rec["finish"] = {r["horse_id"]: (fin.get(r["horse_id"]) or (None, None))[0] for r in runners}
            rec["final_odds"] = {r["horse_id"]: (fin.get(r["horse_id"]) or (None, None))[1] for r in runners}
            wins = [h for h, f in rec["finish"].items() if f == 1]
            if not fin or all(f is None for f in rec["finish"].values()):
                reasons[rid] = "pending"
                continue
            if len(wins) != 1:
                reasons[rid] = "no_unique_winner"
                continue
        out.append(rec)
    return out, reasons


def to_row(rec: dict, odds_key: str = "snapshot") -> RaceRow:
    keys = [r["horse_id"] for r in rec["runners"]]
    odds = {r["horse_id"]: r["odds"] for r in rec["runners"]} if odds_key == "snapshot" else rec["final_odds"]
    finish = {k: (rec.get("finish", {}).get(k) or DNF_POSITION) for k in keys}
    return RaceRow(race_id=rec["rid"], date=rec["date"], keys=keys, X=np.zeros((len(keys), 0)), finish=finish,
                   horse_numbers={r["horse_id"]: r["horse_number"] for r in rec["runners"]}, win_odds=odds, conditions=None, race_name=None,
                   no_history_share=0.0, a1_scores=[], course=f"{rec['rid'][4:6]}|0")


# ---- モデル ------------------------------------------------------------------------------
def load_models(art: dict) -> tuple[ConditionalLogit, ConditionalLogit, np.ndarray, tuple[str, ...]]:
    return ConditionalLogit(**art["m0"]["model"]), ConditionalLogit(**art["model"]), np.array(art["knots"]), tuple(art["groups"])


def probs(row: RaceRow, m0: ConditionalLogit, mv4: ConditionalLogit, knots: np.ndarray, groups) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    q = v4.market_q(row)
    mk = tm.market_cols(np.log(q), knots)
    p0 = m0.win_probabilities(mk)
    p4 = mv4.win_probabilities(v4.design(row, q, mk, groups, {}))
    return q, p0, p4


def logloss_diff(rows: list[RaceRow], m0, mv4, knots, groups) -> tuple[np.ndarray, list[str], list[tuple]]:
    d, dates, detail = [], [], []
    for r in rows:
        q, p0, p4 = probs(r, m0, mv4, knots, groups)
        i = next(j for j, k in enumerate(r.keys) if r.finish[k] == 1)
        d.append(-np.log(max(p0[i], 1e-12)) + np.log(max(p4[i], 1e-12)))
        dates.append(r.date)
        detail.append((r, q, p0, p4))
    return np.array(d), dates, detail


def block_boot(values: np.ndarray, dates: list[str], n_boot: int, seed: int) -> np.ndarray:
    ud = sorted(set(dates))
    pos = {d: i for i, d in enumerate(ud)}
    sums, cnts = np.zeros(len(ud)), np.zeros(len(ud))
    for v, d in zip(values, dates):
        sums[pos[d]] += v
        cnts[pos[d]] += 1
    rng = np.random.default_rng(seed)
    c = rng.multinomial(len(ud), np.full(len(ud), 1 / len(ud)), size=n_boot).astype(float)
    return (c @ sums) / (c @ cnts)


def decide(point: float, z: float, b: float, cp: float | None, m: float, final: bool, futility_cp: float) -> str:
    if z >= b and point >= m:
        return "採用"
    if final:
        return "不採用"
    if point <= 0 or (cp is not None and cp < futility_cp):
        return "見切り(不通過)"
    return "続ける"


# ---- モード -------------------------------------------------------------------------------
def _conn():
    return sqlite3.connect(f"file:{NAR_DB.as_posix()}?mode=ro", uri=True)


def run_counts(period) -> dict:
    conn = _conn()
    recs, reasons = collect(conn, period, with_results=False)
    conn.close()
    by_month: dict[str, dict] = {}
    for r in recs:
        by_month.setdefault(r["date"][:7], {"ok": 0})["ok"] += 1
    for rid, why in reasons.items():
        m = f"{rid[:4]}-{rid[6:8]}"
        by_month.setdefault(m, {"ok": 0})
        by_month[m][why] = by_month[m].get(why, 0) + 1
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "period": list(period), "ok": len(recs), "excluded": len(reasons),
           "reasons": {w: sum(1 for x in reasons.values() if x == w) for w in set(reasons.values())}, "by_month": dict(sorted(by_month.items()))}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"forward_counts_{datetime.now(JST):%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def run_calib_m0(to: str) -> dict:
    """登録の前に 1 回。M0 だけ(v4 の確率は作らない)。"""
    outp = LOG / "calib_m0.json"
    if outp.exists():
        raise SystemExit(f"{outp.name} があるので止める(1 回)")
    art = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    m0, _mv4, knots, _g = load_models(art)
    conn = _conn()
    recs, reasons = collect(conn, (CALIB_FROM, to))
    conn.close()
    pred, act = [], []
    for rec in recs:
        r = to_row(rec)
        q = v4.market_q(r)
        p0 = m0.win_probabilities(tm.market_cols(np.log(q), knots))
        pred.extend(p0.tolist())
        act.extend([1.0 if r.finish[k] == 1 else 0.0 for k in r.keys])
    import train_nar as tn

    cal = tn.calibration_groups(np.array(pred), np.array(act))
    out = {"made_at": datetime.now(JST).isoformat(timespec="seconds"), "head": head(), "period": [CALIB_FROM, to], "races": len(recs),
           "excluded": {w: sum(1 for x in reasons.values() if x == w) for w in set(reasons.values())}, "model_sha256": sha(MODEL_PATH),
           "calibration_win_m0": cal, "note": "比べる相手 M0 の発走前オッズでの健全さの確かめ。v4 の値は作っていない。Forward の期間には含めない"}
    LOG.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def ledger_has(mark: str, path: Path = LEDGER) -> bool:
    return mark in path.read_text(encoding="utf-8")


def run_look(k: int, now=lambda: datetime.now(JST)) -> dict:
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    spec = reg["spec"]
    bad = verify()
    if bad:
        raise SystemExit(f"登録の対象が変わっている: {bad}")
    outp, started = LOG / f"look_{k}.json", LOG / f"look_{k}_started.json"
    if outp.exists() or started.exists():
        raise SystemExit(f"look {k} はすでに始めている(1 回)")
    for j in range(1, k):
        prev = LOG / f"look_{j}.json"
        if not prev.exists():
            raise SystemExit(f"look {j} が先")
        if json.loads(prev.read_text(encoding="utf-8"))["decision"] != "続ける":
            raise SystemExit(f"look {j} で終わっている")
    due = spec["looks"][str(k)]
    if now().date().isoformat() < due:
        raise SystemExit(f"look {k} は {due} 以降")
    if not ledger_has(LEDGER_MARK.format(k=k)):
        raise SystemExit("台帳に開始の行が無い: " + LEDGER_MARK.format(k=k))
    started.write_text(json.dumps({"at": now().isoformat(timespec="seconds"), "head": head()}), encoding="utf-8")
    art = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    m0, mv4, knots, groups = load_models(art)
    final = k == len(spec["look_months"])
    period = (spec["start"], min(spec["end"], (now().date() - timedelta(days=1)).isoformat()) if not final else spec["end"])
    conn = _conn()
    import nar_bias_check as nbc

    recs, reasons = collect(conn, period)
    period_hash = nbc.period_hash(conn, period)
    conn.close()
    pending = sum(1 for w in reasons.values() if w == "pending")
    excluded = len(reasons) - pending
    eligible = len(recs) + excluded
    excl_share = excluded / eligible if eligible else 1.0
    rows = [to_row(r) for r in recs]
    d, dates, detail = logloss_diff(rows, m0, mv4, knots, groups)
    n = len(d)
    boot = block_boot(d, dates, spec["n_boot"], spec["seed"])
    point, se = float(d.mean()), float(boot.std(ddof=1))
    z = point / se if se > 0 else 0.0
    # 境界: これまでの確認の実際の割合 + 今回
    fr = [json.loads((LOG / f"look_{j}.json").read_text(encoding="utf-8"))["fraction"] for j in range(1, k)] + [min(n / spec["planned_races"], 1.0)]
    if final:
        fr[-1] = 1.0
    bs = boundaries(fr, spec["alpha_one_sided"])
    b = bs[-1]
    b_final = boundaries(fr + [1.0], spec["alpha_one_sided"])[-1] if not final else b
    cp = conditional_power(z, fr[-1], b_final) if not final else None
    lvl = float(norm.cdf(-b))
    L, U = float(np.quantile(boot, lvl)), float(np.quantile(boot, 1 - lvl))
    decision = "判定しない(除外 > 上限)" if excl_share > spec["exclude_cap"] else decide(point, z, b, cp, spec["m"], final, spec["futility_cp"])
    # 副指標(記述)
    import train_nar as tn

    desc = secondary(detail, rows, recs, art, m0, mv4, knots, groups, tn)
    out = {"made_at": now().isoformat(timespec="seconds"), "head": head(), "k": k, "final": final, "period": list(period), "races": n,
           "days": len(set(dates)), "pending": pending, "excluded": excluded, "excluded_share": excl_share,
           "reasons": {w: sum(1 for x in reasons.values() if x == w) for w in set(reasons.values())},
           "fraction": fr[-1], "fractions": fr, "boundaries": bs, "boundary": b, "boundary_final": b_final,
           "D": {"point": point, "se": se, "z": z, "interval_level": 1 - 2 * lvl, "L": L, "U": U, "ci95": [float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))]},
           "conditional_power": cp, "m": spec["m"], "decision": decision, "secondary": desc,
           "hash": {"nar_period": period_hash, "snapshots": hashlib.sha256("".join(sorted(r["sha"] for r in recs)).encode()).hexdigest(),
                    "model": sha(MODEL_PATH), "db_bytes": NAR_DB.stat().st_size},
           "wording": "採用の判断(α の外)。『確認できた』『有意』とは書かない。採用 = 影に昇格、本命の置き換えは別の登録"}
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return out


def secondary(detail, rows, recs, art, m0, mv4, knots, groups, tn) -> dict:
    """3着内の対数損失・校正・◎ と 1 番人気・月ごとの D・確定オッズ版・v4 ÷ 市場の上位/下位 10% の超過 3着内(記述だけ)。"""
    calib = art["calib"]
    tau = art["tau"]
    p4s = [nm.apply_tau(p4, tau) for _r, _q, _p0, p4 in detail]
    t3_4 = [nm.top3_from_win(p, calib) for p in p4s]
    t3_0 = [nm.top3_from_win(p0, calib) for _r, _q, p0, _p4 in detail]
    win_act = np.concatenate([[1.0 if r.finish[k] == 1 else 0.0 for k in r.keys] for r in rows])
    t3_act = np.concatenate([[1.0 if r.finish[k] <= 3 else 0.0 for k in r.keys] for r in rows])
    hon = float(np.mean([1.0 if r.finish[r.keys[nm.honmei_index(t, p)]] <= 3 else 0.0 for r, t, p in zip(rows, t3_4, p4s)]))
    fav = float(np.mean([1.0 if r.finish[min(r.keys, key=lambda k: (r.win_odds[k], r.horse_numbers[k]))] <= 3 else 0.0 for r in rows]))
    ratio = np.concatenate([p4 / p0 for _r, _q, p0, p4 in detail])
    exc = t3_act - np.concatenate(t3_0)
    lo, hi = np.quantile(ratio, 0.1), np.quantile(ratio, 0.9)
    by_month: dict[str, list] = {}
    for (r, _q, p0, p4) in detail:
        i = next(j for j, k in enumerate(r.keys) if r.finish[k] == 1)
        by_month.setdefault(r.date[:7], []).append(-np.log(max(p0[i], 1e-12)) + np.log(max(p4[i], 1e-12)))
    final_rows = [to_row(rec, "final") for rec in recs if all(v for v in rec["final_odds"].values())]
    d_final = logloss_diff(final_rows, m0, mv4, knots, groups)[0] if final_rows else np.array([])
    return {"logloss_top3": {"M0": float(np.mean([-np.log(max(float(t[i]), 1e-12)) for r, t in zip(rows, t3_0) for i, k in enumerate(r.keys) if r.finish[k] <= 3])),
                             "v4": float(np.mean([-np.log(max(float(t[i]), 1e-12)) for r, t in zip(rows, t3_4) for i, k in enumerate(r.keys) if r.finish[k] <= 3]))},
            "calibration_win_v4": tn.calibration_groups(np.concatenate(p4s), win_act), "calibration_top3_v4": tn.calibration_groups(np.concatenate(t3_4), t3_act),
            "honmei_top3_v4": hon, "favorite_top3": fav, "D_by_month": {m: float(np.mean(v)) for m, v in sorted(by_month.items())},
            "D_final_odds(参考)": {"races": len(final_rows), "mean": float(d_final.mean()) if len(d_final) else None},
            "v4_over_market": {"top10%": {"n": int((ratio >= hi).sum()), "excess_top3_pt": float(exc[ratio >= hi].mean() * 100)},
                               "bottom10%": {"n": int((ratio <= lo).sum()), "excess_top3_pt": float(exc[ratio <= lo].mean() * 100)}}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("register", "verify", "counts", "calib-m0", "look"))
    ap.add_argument("--start")
    ap.add_argument("--k", type=int)
    ap.add_argument("--from", dest="from_")
    ap.add_argument("--to")
    a = ap.parse_args(argv)
    today = datetime.now(JST).date()
    if a.mode == "register":
        if not a.start:
            raise SystemExit("--start YYYY-MM-DD が要る")
        reg = register(a.start)
        print(json.dumps({"start": reg["spec"]["start"], "end": reg["spec"]["end"], "looks": reg["spec"]["looks"], "head": reg["head"][:12]}, ensure_ascii=False))
    elif a.mode == "verify":
        bad = verify()
        print("ok" if not bad else f"変わっている: {bad}")
        return 1 if bad else 0
    elif a.mode == "counts":
        out = run_counts((a.from_ or CALIB_FROM, a.to or (today - timedelta(days=1)).isoformat()))
        print(json.dumps({k: out[k] for k in ("period", "ok", "excluded", "reasons", "by_month")}, ensure_ascii=False))
    elif a.mode == "calib-m0":
        out = run_calib_m0(a.to or (today - timedelta(days=1)).isoformat())
        print(json.dumps({"races": out["races"], "excluded": out["excluded"], "pass": out["calibration_win_m0"]["pass"],
                          "ratios": [round(g["ratio"], 3) if g["ratio"] is not None else None for g in out["calibration_win_m0"]["groups"]]}, ensure_ascii=False))
    else:
        out = run_look(a.k)
        print(json.dumps({"k": out["k"], "races": out["races"], "excluded_share": round(out["excluded_share"], 3), "D": out["D"], "boundary": out["boundary"],
                          "conditional_power": out["conditional_power"], "decision": out["decision"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
