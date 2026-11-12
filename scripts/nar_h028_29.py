"""phase273 地方の当日の馬場の偏り(H028)・オッズの動き(H029)の記録の分析(設計 reports/phase273_nar_h028_29_design.md v1.3、
ユーザーの承認 2026-11-12)。読み取りのみ(keiba_nar.db は mode=ro)・ネットワークなし。固定の道具は呼ぶだけ(変えない)。

使い方(uv run python scripts/nar_h028_29.py …):
  counts                          いつでも。窓の中の発走前の件数と除外の理由だけ(着順・確定オッズ・払戻は読まない)
  freeze                          2027-01-16 以降に 1 回(races に、窓の終わりの日以降の地方のレースと、窓の中で朝の予想がある最後の日の
                                  地方のレースが入ってから)。発走前の入力を data/nar_h028_29/inputs.json.gz に写し、sha256 と件数を
                                  reports/phase273_logs/freeze.json に書く(結果は読まない。あれば止まる)
  rehearse [--reps N] [--gain G]  写し(無ければ前日までの発走前の入力)に、土台の確率から引いた作り物の勝ち馬を当てて look と
                                  同じ計算を通す(本物の結果は読まない)。--reps N で、読みが出る割合を作り物で数える
  look                            1 回だけ。台帳に開始の行(印「phase273 look の開始」・写しの sha256 の頭 12 桁・level=<数> を同じ行に)
                                  → コミット → eval_order.py check h028_29 --run の後

決め(設計 1 章。数は config/nar_h028_29.json):
- 対象(D2): 窓のレース(帯広を除く)。集め方は nar_v4_forward.collect を呼ぶだけ(発走 35〜15 分前の最後の出馬表で、取消でない馬の
  単勝オッズが全頭そろう)。加えて 5 頭以上・1 着が 1 頭。中止は着外(v4 と同じ)。
- 土台(D3): M0*(config/nar_market_base.json)を発走前のオッズに当てた勝率 p*。副 = 素の 1/オッズ、登録の M0(config/nar_v4_model.json)。
- H028(D4): x = b × c。b = 発走前のオッズの行の時刻より前に記録された偏りの行のうち、前のレースが全部 R − 2 以前で 1 つ以上ある
  最後の行の b_day(記録の値のまま。無ければ 0)。c = track_bias_check.positions(発走前の行の馬番)。
- H029(D5): x = log q(発走前) − log q(朝)。q = 1/オッズを発走前の出走馬の中で合計 1。朝 = その日の最初の出馬表の行(発走の 60 分より前)。
  朝の表示のオッズが全頭にあるレースだけが対象。読みの言葉は「朝の時点の表示からの動き」(市場の動きとは書かない)。
- 当てはめ(D6・D7): 土台 s = τ·log p*、候補 s = τ·log p* + γ·x(レースの中の softmax、最尤、L2 なし)。主 = γ と区間
  (開催日のまとまりで頑健な誤差 = サンドイッチ、まとまりの数の補正 G/(G−1)、正規の分位点)。水準は開始の行の level=<数>、90・95・99 も並べる。
- 大きさ(D8、読みに使わない): 勝ちの対数損失の差 = 窓の中で当てはめた差と、開催日を連続 5 塊に分けて 4 塊で当てはめ残りに当てた差。
  副 = 土台を素・登録の M0 に替えた γ と区間、H029 の記述 2 つ(当てはめなし、開催日のまとまりのブートストラップ)。
- 除外(D9・D10): counts は発走前の理由だけ。記録の欠け(発走時刻なし・発走前の行なし・読めない・オッズ欠け・偏りの記録なし)の割合が 20% を
  越えた仮説は主を「読めない」(数字は参考)。越えても決め(窓・列・除外)は変えない。
- 出さない物(D11): 人気・馬場状態・場・クラスごとの内訳、着順や回収率の表、馬ごとの見込み。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_market_base as nmb  # noqa: E402  M0* と登録の M0 の式(呼ぶだけ)
import nar_v4_forward as fw  # noqa: E402  発走前の出馬表の集め方(呼ぶだけ)
import track_bias_check as tb  # noqa: E402  馬番の位置 c(H026 と同じ関数。呼ぶだけ)
from keiba_ai import nar_shutuba_extra as ex  # noqa: E402  朝の出馬表のオッズ(呼ぶだけ)

JST = timezone(timedelta(hours=9))
MARK = "phase273 look の開始"
EVAL_ID = "h028_29"
TOOL = "scripts/nar_h028_29.py"
CFG_REL = "config/nar_h028_29.json"
FIXED = (CFG_REL, "config/nar_market_base.json", "config/nar_v4_model.json")  # 設計 5.1
HYPS = ("H028", "H029")
EPS = 1e-12
# 記録の欠け(D10)。parse_fail:… も入る(読めない)。発走時刻なしは v1.3 で足した(H028・H029 とも。発走時刻が無いと頭数も朝の表示も
# 分からないので、欠けの割合は多めの見積もり)。頭数は欠けに数えない(対象の定義)
GAP_COMMON = ("no_post_time", "no_snapshot_in_window", "odds_missing", "dup_horse")
GAP_BY_HYP = {"H028": ("no_bias_record",), "H029": ()}
REASON_JA = {"no_post_time": "発走時刻なし", "no_snapshot_in_window": "発走前の行なし", "parse_fail": "読めない", "dup_horse": "読めない(馬の重なり)",
             "odds_missing": "オッズ欠け", "few_runners": "頭数(3 頭未満)", "lt5": "頭数(5 頭未満)", "no_bias_record": "偏りの記録なし",
             "no_morning_row": "朝の行なし(対象の外)", "no_morning_odds": "朝の表示のオッズが全頭にない(対象の外)",
             "pending": "結果待ち", "no_unique_winner": "1 着が 1 頭でない"}
LEVEL_RE = re.compile(r"level=(\d+(?:\.\d+)?)")
NOTE_USE = ("使い道: 地方の次の世代のモデル(v5)の材料に入れるかの判断。お金の判断(R4)には使わない。「確認できない」は v5 の材料から"
            "外す理由にしない。正式な判定と呼ぶか・枠を配るかは 2027-03 の相談。『確認できた』『有意』とは書かない")


# ---- 置き場 ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Paths:
    root: Path = ROOT

    @property
    def db(self) -> Path:
        return self.root / "keiba_nar.db"

    @property
    def cfg(self) -> Path:
        return self.root / CFG_REL

    @property
    def logs(self) -> Path:
        return self.root / "reports" / "phase273_logs"

    @property
    def data(self) -> Path:
        return self.root / "data" / "nar_h028_29"

    @property
    def ledger(self) -> Path:
        return self.root / "reports" / "oos_ledger.md"

    @property
    def reg(self) -> Path:
        return self.logs / "registration.json"

    @property
    def inputs(self) -> Path:
        return self.data / "inputs.json.gz"

    @property
    def freeze(self) -> Path:
        return self.logs / "freeze.json"

    @property
    def look(self) -> Path:
        return self.logs / "look.json"

    @property
    def started(self) -> Path:
        return self.logs / "look.started.json"


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def _head(root: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()


def _ro(db: Path) -> sqlite3.Connection:
    if not db.is_file():
        raise SystemExit(f"{db.name} が無い")
    return sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)


def _now() -> datetime:
    return datetime.now(JST)


# ---- 設定・登録 ----------------------------------------------------------------------------------
def load_cfg(paths: Paths) -> dict:
    cfg = json.loads(paths.cfg.read_text(encoding="utf-8"))
    if tuple(cfg["window_minutes"]) != tuple(fw.SPEC["window_minutes"]):
        raise SystemExit("発走前の出馬表の時間帯が nar_v4_forward と違う(集め方は v4 と同じのはず)")
    return cfg


def load_models(paths: Paths, cfg: dict) -> tuple[dict, dict]:
    """M0* と登録の M0。設定に書いた sha256 と違えば止まる(D3)。"""
    out = []
    for key in ("market_base", "registered_m0"):
        p = paths.root / cfg[key]["path"]
        if sha_file(p) != cfg[key]["sha256"]:
            raise SystemExit(f"{cfg[key]['path']} の sha256 が設定と違う(見立てを見る前に固定した物と違う)")
        out.append(json.loads(p.read_text(encoding="utf-8")))
    return out[0], out[1]


def registration_dict(paths: Paths, head: str, at: str) -> dict:
    return {"note": "phase273 地方の当日の偏り(H028)・オッズの動き(H029)の分析の登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
            "registered_at": at, "head": head, "modules": {TOOL: sha_file(paths.root / TOOL)},
            "fixed_files": {f: sha_file(paths.root / f) for f in FIXED}}


def write_registration(paths: Paths = Paths(), now=_now) -> dict:
    """道具のコミットの後に 1 回(設計 D12)。未コミットの変更があれば止まる。"""
    if paths.reg.exists():
        raise SystemExit(f"{paths.reg.name} があるので止める(登録は 1 回)")
    rels = (TOOL,) + FIXED
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *rels], cwd=paths.root, capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit(f"未コミットの変更がある: {dirty}")
    reg = registration_dict(paths, _head(paths.root), now().isoformat(timespec="seconds"))
    paths.logs.mkdir(parents=True, exist_ok=True)
    paths.reg.write_text(json.dumps(reg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return reg


def reg_problems(paths: Paths) -> list[str]:
    """登録の対象のハッシュが今と同じか(違えば freeze・look が止まる、D12)。"""
    if not paths.reg.is_file():
        return ["登録 registration.json が無い"]
    reg = json.loads(paths.reg.read_text(encoding="utf-8"))
    pins = {**(reg.get("modules") or {}), **(reg.get("fixed_files") or {})}
    bad = [f"登録と違う: {rel}" for rel, h in sorted(pins.items()) if sha_file(paths.root / rel) != h]
    return bad + [f"登録に無い: {rel}" for rel in (TOOL,) + FIXED if rel not in pins]


# ---- 発走前の入力(結果は読まない) -------------------------------------------------------------------
def rnum(rid: str) -> int:
    return int(rid[10:12])


def pick_bias(rows: list[tuple], R: int, odds_at: str, r_gap: int) -> tuple[float | None, str, tuple | None]:
    """偏りの行の選び方(D4・D9)。rows = [(computed_at, b_day, n_prior, prior_race_ids の JSON, def_version)]。
    返す (b, 選び方, 選んだ行)。b = None は除外(偏りの記録なし)。
    - R ≤ r_gap: 前のレースが作れない → b = 0(r_le_gap)
    - オッズの時刻より前の行が 1 つも無い → 除外(no_bias_record。オッズの時刻に記録が見えていなかった)
    - 前のレースが全部 R − r_gap 以前で 1 つ以上ある最後の行の b_day(記録の値のまま)。最後の行がそうなら last_row、前の行に戻ったら went_back
    - そういう行が無い → b = 0(no_qualifying_row)"""
    if R <= r_gap:
        return 0.0, "r_le_gap", None
    vis = sorted((r for r in rows if r[0] < odds_at), key=lambda r: r[0], reverse=True)
    if not vis:
        return None, "no_bias_record", None
    for i, row in enumerate(vis):
        try:
            prior = json.loads(row[3] or "[]")
        except (TypeError, ValueError):
            continue
        if prior and row[1] is not None and all(rnum(p) <= R - r_gap for p in prior):
            return float(row[1]), ("last_row" if i == 0 else "went_back"), row
    return 0.0, "no_qualifying_row", None


def morning(conn, rec: dict, cfg: dict) -> dict:
    """朝の行(その日の最初の出馬表の行で、発走の morning_before_minutes 分より前)と、発走前の出走馬の順のオッズ。"""
    post = datetime.fromisoformat(rec["post_time"])
    hi = (post - timedelta(minutes=cfg["morning_before_minutes"])).isoformat()
    row = conn.execute("SELECT fetched_at, sha256, body FROM nar_shutuba WHERE race_id=? AND fetched_at >= ? AND fetched_at < ? "
                       "ORDER BY fetched_at LIMIT 1", (rec["rid"], f"{rec['date']}T00:00:00+09:00", hi)).fetchone()
    if row is None:
        return {"fetched_at": None, "sha": None, "odds": None, "why": "no_morning_row"}
    parsed = ex.parse(fw._html(row[2]))
    odds = [(parsed.get(int(r["horse_number"])) or {}).get("odds") for r in rec["runners"]]
    if any(o is None for o in odds):
        return {"fetched_at": row[0], "sha": row[1], "odds": None, "why": "no_morning_odds"}
    return {"fetched_at": row[0], "sha": row[1], "odds": [float(o) for o in odds], "why": None}


def gather(conn, period: tuple[str, str], cfg: dict) -> dict:
    """期間のレースの発走前の入力。{"races": [...], "excluded": {race_id: 理由}, "def_versions": {版: 行の数}}。結果は読まない。"""
    recs, reasons = fw.collect(conn, period, with_results=False)
    races, excluded, versions = [], dict(reasons), {}
    for rec in recs:
        rid = rec["rid"]
        if len(rec["runners"]) < cfg["min_runners"]:
            excluded[rid] = "lt5"
            continue
        R = rnum(rid)
        rows = conn.execute("SELECT computed_at, b_day, n_prior, prior_race_ids, def_version FROM nar_bias_live WHERE race_id=?", (rid,)).fetchall()
        for r in rows:
            if r[0] < rec["fetched_at"]:
                versions[str(r[4])] = versions.get(str(r[4]), 0) + 1
        b, how, row = pick_bias(rows, R, rec["fetched_at"], cfg["r_gap"])
        m = morning(conn, rec, cfg)
        races.append({"rid": rid, "date": rec["date"], "post_time": rec["post_time"], "R": R,
                      "pre": {"fetched_at": rec["fetched_at"], "sha": rec["sha"], "runners": rec["runners"]},
                      "morning": m,
                      "bias": {"b": b, "how": how, "computed_at": row[0] if row else None, "b_day": row[1] if row else None,
                               "def_version": row[4] if row else None, "rows_before": sum(1 for r in rows if r[0] < rec["fetched_at"]),
                               "rows_after": sum(1 for r in rows if r[0] >= rec["fetched_at"])},
                      "H028": None if b is not None else "no_bias_record", "H029": m["why"]})
    return {"period": list(period), "races": races, "excluded": excluded, "def_versions": versions}


def missing_in_races(conn, period: tuple[str, str]) -> int:
    """朝の予想(発走時刻つき)にあって races に無いレースの数(collect は races から集めるので、ここに出た物は黙って抜ける)。"""
    return conn.execute("SELECT count(DISTINCT race_id) FROM nar_predictions WHERE race_date BETWEEN ? AND ? AND post_time IS NOT NULL "
                        "AND substr(race_id,5,2) <> ? AND race_id NOT IN (SELECT race_id FROM races)", (*period, fw.nm.BANEI)).fetchone()[0]


def _reason_key(why: str) -> str:
    return "parse_fail" if why.startswith("parse_fail") else why


def is_gap(why: str, hyp: str) -> bool:
    return why in GAP_COMMON or why.startswith("parse_fail") or why in GAP_BY_HYP[hyp]


def gap_table(g: dict, cfg: dict) -> dict:
    """仮説ごとの 対象(発走前)・記録の欠け・欠けの割合 = 欠け ÷(対象 + 欠け)。対象の外(頭数・朝の表示なし)は数えない。
    発走時刻なしは欠けに数える(v1.3。発走時刻が無いと頭数も朝の表示も分からないので、欠けの割合は多めの見積もり)。"""
    out = {}
    for h in HYPS:
        gaps: dict[str, int] = {}
        for why in g["excluded"].values():
            if is_gap(why, h):
                gaps[_reason_key(why)] = gaps.get(_reason_key(why), 0) + 1
        for r in g["races"]:
            if r[h] and is_gap(r[h], h):
                gaps[r[h]] = gaps.get(r[h], 0) + 1
        n_t = sum(1 for r in g["races"] if r[h] is None)
        n_g = sum(gaps.values())
        share = n_g / (n_t + n_g) if n_t + n_g else 1.0
        out[h] = {"targets": n_t, "gaps": gaps, "gap_share": share, "readable": share <= cfg["exclude_cap"]}
    return out


def summarize(g: dict, cfg: dict) -> dict:
    """counts と freeze の件数(発走前だけ)。"""
    pre: dict[str, int] = {}
    for why in g["excluded"].values():
        pre[_reason_key(why)] = pre.get(_reason_key(why), 0) + 1
    gt = gap_table(g, cfg)
    pick: dict[str, int] = {}
    for r in g["races"]:
        pick[r["bias"]["how"]] = pick.get(r["bias"]["how"], 0) + 1
    out29: dict[str, int] = {}
    by_track: dict[str, dict] = {}
    for r in g["races"]:
        if r["H029"]:
            out29[r["H029"]] = out29.get(r["H029"], 0) + 1
            t = by_track.setdefault(r["rid"][4:6], {})
            t[r["H029"]] = t.get(r["H029"], 0) + 1
    by_month: dict[str, dict] = {}
    for r in g["races"]:
        m = by_month.setdefault(r["date"][:7], {"H028": 0, "H029": 0, "excluded": 0})
        for h in HYPS:
            m[h] += r[h] is None
    for rid in g["excluded"]:
        by_month.setdefault(f"{rid[:4]}-{rid[6:8]}", {"H028": 0, "H029": 0, "excluded": 0})["excluded"] += 1
    warns = [f"{h} の記録の欠けが {cfg['warn_share']:.0%} を越えた({gt[h]['gap_share']:.1%})。決め(窓・列・除外)は変えない"
             for h in HYPS if gt[h]["gap_share"] > cfg["warn_share"]]
    if len(g["def_versions"]) >= 2:
        warns.append(f"偏りの記録の定義の版が {len(g['def_versions'])} 種類ある({', '.join(sorted(g['def_versions']))})。決めは変えない")
    return {"period": g["period"], "races_listed": len(g["races"]) + len(g["excluded"]), "pre_excluded": dict(sorted(pre.items())),
            "H028": {**gt["H028"], "bias_pick": dict(sorted(pick.items())),
                     "rows_only_after_odds": sum(1 for r in g["races"] if r["bias"]["how"] == "no_bias_record" and r["bias"]["rows_after"])},
            "H029": {**gt["H029"], "out_of_target": dict(sorted(out29.items())), "out_of_target_by_track": dict(sorted(by_track.items()))},
            "def_versions": g["def_versions"], "by_month": dict(sorted(by_month.items())), "warnings": warns}


def _dump(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def load_freeze(paths: Paths) -> tuple[dict, dict]:
    """写しと freeze.json。無い・sha256 が合わなければ止まる。"""
    if not paths.freeze.is_file() or not paths.inputs.is_file():
        raise SystemExit("写し(freeze.json と inputs.json.gz)が無い。先に freeze")
    fz = json.loads(paths.freeze.read_text(encoding="utf-8"))
    if sha_file(paths.inputs) != fz.get("sha256"):
        raise SystemExit("写し inputs.json.gz の sha256 が freeze.json と違う")
    return fz, json.loads(gzip.decompress(paths.inputs.read_bytes()).decode("utf-8"))


# ---- 当てはめ(レースの中の softmax の最尤) --------------------------------------------------------------
@dataclass
class Stack:
    Z: np.ndarray        # 馬 × 列
    starts: np.ndarray   # レースの先頭の行
    race_of: np.ndarray  # 馬 → レース
    win: np.ndarray      # 勝ち馬の行
    day: np.ndarray      # レース → 開催日の番号
    n_days: int


def stack(items: list[tuple], cols: tuple[int, ...]) -> Stack:
    """items = [(日付, 勝ち馬の位置, [列の配列…])] の cols の列だけを積む。"""
    sizes = np.array([len(it[2][0]) for it in items])
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(int)
    Z = np.vstack([np.column_stack([it[2][c] for c in cols]) for it in items])
    days = sorted({it[0] for it in items})
    pos = {d: i for i, d in enumerate(days)}
    return Stack(Z, starts, np.repeat(np.arange(len(items)), sizes), starts + np.array([it[1] for it in items]),
                 np.array([pos[it[0]] for it in items]), len(days))


def _probs(st: Stack, th: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    s = st.Z @ th
    mx = np.maximum.reduceat(s, st.starts)
    e = np.exp(s - mx[st.race_of])
    den = np.add.reduceat(e, st.starts)
    return e / den[st.race_of], s[st.win] - mx - np.log(den)  # 馬の確率, レースごとの勝ち馬の対数尤度


def _score_info(st: Stack, th: np.ndarray):
    p, ll = _probs(st, th)
    m = np.add.reduceat(p[:, None] * st.Z, st.starts)
    return ll, st.Z[st.win] - m, (st.Z * p[:, None]).T @ st.Z - m.T @ m  # 対数尤度, レースごとの score, 情報行列


def fit(st: Stack, th0, tol: float = 1e-10, max_iter: int = 200) -> dict:
    """ニュートン法(半分ずつ戻す線の探索つき)。情報行列が特異なら converged = False・θ は NaN。"""
    th = np.array(th0, dtype=float)
    try:
        for it in range(max_iter):
            ll, g, info = _score_info(st, th)
            step = np.linalg.solve(info, g.sum(axis=0))
            t, base = 1.0, ll.sum()
            while True:
                new = th + t * step
                if _probs(st, new)[1].sum() >= base - 1e-12 or t < 1e-10:
                    break
                t /= 2
            th = new
            if np.max(np.abs(t * step)) < tol:
                break
        ll, g, info = _score_info(st, th)
        conv = bool(np.max(np.abs(np.linalg.solve(info, g.sum(axis=0)))) < 1e-6)
    except np.linalg.LinAlgError:
        k = st.Z.shape[1]
        return {"theta": np.full(k, np.nan), "ll": np.full(len(st.starts), np.nan), "g": None, "info": None, "converged": False}
    return {"theta": th, "ll": ll, "g": g, "info": info, "converged": conv}


def cluster_se(st: Stack, f: dict) -> np.ndarray:
    """開催日のまとまりで頑健な標準誤差(サンドイッチ、まとまりの数の補正 G/(G−1))。"""
    k = st.Z.shape[1]
    if f["g"] is None or st.n_days < 2:
        return np.full(k, np.nan)
    G = np.zeros((st.n_days, k))
    np.add.at(G, st.day, f["g"])
    inv = np.linalg.inv(f["info"])
    V = inv @ (G.T @ G) @ inv * st.n_days / (st.n_days - 1)
    return np.sqrt(np.maximum(np.diag(V), 0.0))


def interval(gamma: float, se: float, level: float) -> list[float]:
    z = float(norm.ppf(0.5 + level / 200.0))
    return [float(gamma - z * se), float(gamma + z * se)]


def reading(hyp: str, iv: list[float], gamma: float, readable: bool) -> dict:
    """読みの言葉(設計 2 章、先に固定)。"""
    if not readable:
        return {"reading": "読めない", "direction": None}
    lo, hi = iv
    if not (np.isfinite(lo) and np.isfinite(hi)):
        return {"reading": "読めない(当てはめが収まらない)", "direction": None}
    if hyp == "H028":
        w = "上積みが見える" if lo > 0 else ("逆向き" if hi < 0 else "今回のデータからは上積みを確認できない")
        return {"reading": w, "direction": None}
    if lo > 0 or hi < 0:
        d = "朝より売れた馬が発走前のオッズの見込みより来る" if gamma > 0 else "朝より売れた馬が発走前のオッズの見込みより来ない"
        return {"reading": "朝の時点の表示からの動きに情報が見える", "direction": d}
    return {"reading": "今回のデータからは上積みを確認できない", "direction": None}


def gamma_fit(items: list[tuple], levels: list[float]) -> dict:
    """items の列 0 = 土台の log、列 1 = x。候補の当てはめの γ・τ・区間。"""
    st = stack(items, (0, 1))
    fc = fit(st, [1.0, 0.0])
    se = cluster_se(st, fc)
    g, s = float(fc["theta"][1]), float(se[1])
    return {"gamma": g, "se": s, "tau": float(fc["theta"][0]), "converged": fc["converged"],
            "intervals": {f"{lv:g}": interval(g, s, lv) for lv in levels}, "_fit": fc, "_st": st}


def five_blocks(items: list[tuple], blocks: int) -> float | None:
    """開催日を連続 blocks 塊に分け、残りで当てはめて 1 塊に当てた 勝ちの対数損失(土台 − 候補)のレースの平均。"""
    days = sorted({it[0] for it in items})
    if len(days) < blocks:
        return None
    bid = {d: b for b, chunk in enumerate(np.array_split(np.array(days), blocks)) for d in chunk}
    tot, n = 0.0, 0
    for b in range(blocks):
        tr = [it for it in items if bid[it[0]] != b]
        te = [it for it in items if bid[it[0]] == b]
        fb, fc = fit(stack(tr, (0,)), [1.0]), fit(stack(tr, (0, 1)), [1.0, 0.0])
        llb = _probs(stack(te, (0,)), fb["theta"])[1]
        llc = _probs(stack(te, (0, 1)), fc["theta"])[1]
        tot += float((llc - llb).sum())
        n += len(te)
    return tot / n


def hyp_main(items: list[tuple], level: float, levels: list[float], readable: bool, hyp: str, blocks: int) -> dict:
    gf = gamma_fit(items, levels)
    fb = fit(stack(items, (0,)), [1.0])
    R = len(items)
    iv = interval(gf["gamma"], gf["se"], level)
    return {"races": R, "days": gf["_st"].n_days, "gamma": gf["gamma"], "se": gf["se"], "tau": gf["tau"], "tau_base": float(fb["theta"][0]),
            "converged": gf["converged"] and fb["converged"], "level": level, "interval_at_level": iv, "intervals": gf["intervals"],
            **reading(hyp, iv, gf["gamma"], readable),
            "logloss_diff": {"in_window": float((gf["_fit"]["ll"].sum() - fb["ll"].sum()) / R),
                             "five_blocks": five_blocks(items, blocks),
                             "note": "勝ちの対数損失の差(土台 − 候補、正 = 列を足すと良い)。大きさとして並べるだけで読みに使わない。区間は出さない"}}


# ---- 列 ------------------------------------------------------------------------------------------
def _lognorm(odds) -> np.ndarray:
    inv = 1.0 / np.asarray(odds, dtype=float)
    return np.log(inv / inv.sum())


def features(races: list[dict], m0s: dict, art: dict) -> dict[str, dict]:
    """race_id → {lp: log p*(発走前), lq: log q(発走前), lm0: log 登録の M0, x28, x29, lpm: log M0*(朝)}。"""
    qs = [np.exp(_lognorm([r["odds"] for r in x["pre"]["runners"]])) for x in races]
    m0 = nmb.registered_m0_probs([{"q": q} for q in qs], art)[0] if races else []
    out = {}
    for x, q, pm0 in zip(races, qs, m0):
        lq = np.log(q)
        lp = np.log(np.maximum(nmb.race_win_probs(m0s, q), EPS))
        c = tb.positions([int(r["horse_number"]) for r in x["pre"]["runners"]])
        b = x["bias"]["b"]
        f = {"lp": lp, "lq": lq, "lm0": np.log(np.maximum(pm0, EPS)), "x28": (b * c) if b is not None else None, "x29": None, "lpm": None}
        if x["morning"]["odds"] is not None:
            lqm = _lognorm(x["morning"]["odds"])
            f["x29"] = lq - lqm
            f["lpm"] = np.log(np.maximum(nmb.race_win_probs(m0s, np.exp(lqm)), EPS))
        out[x["rid"]] = f
    return out


def analyze(inp: dict, outcomes: dict[str, dict], cfg: dict, m0s: dict, art: dict, level: float) -> dict:
    """look と rehearse の共通の計算。outcomes = race_id → {"w": 勝ち馬の位置(発走前の行の順), "final_odds": [...] or None} か {"why": 理由}。"""
    gt = gap_table(inp, cfg)
    feats = features(inp["races"], m0s, art)
    levels = sorted(set(float(x) for x in cfg["levels"]) | {float(level)})
    res_ex: dict[str, int] = {}
    ok = []
    for r in inp["races"]:
        o = outcomes.get(r["rid"]) or {"why": "pending"}
        if o.get("why"):
            res_ex[o["why"]] = res_ex.get(o["why"], 0) + 1
        else:
            ok.append((r, o))
    hyps, alt = {}, {"raw_q": {}, "registered_m0": {}}
    xkey = {"H028": "x28", "H029": "x29"}
    for h in HYPS:
        sel = [(r, o) for r, o in ok if r[h] is None]
        res_h = {k: sum(1 for r in inp["races"] if r[h] is None and (outcomes.get(r["rid"]) or {"why": "pending"}).get("why") == k)
                 for k in ("pending", "no_unique_winner")}
        base = {"targets_pre": gt[h]["targets"], "gaps": gt[h]["gaps"], "gap_share": gt[h]["gap_share"], "gap_cap": cfg["exclude_cap"],
                "readable": gt[h]["readable"], "results_excluded": res_h}
        if len(sel) < 2:
            hyps[h] = {**base, "races": len(sel), "reading": "読めない(レースが足りない)"}
            continue
        items = [(r["date"], o["w"], [feats[r["rid"]]["lp"], feats[r["rid"]][xkey[h]]]) for r, o in sel]
        hyps[h] = {**base, **hyp_main(items, level, levels, gt[h]["readable"], h, cfg["blocks"])}
        for name, key in (("raw_q", "lq"), ("registered_m0", "lm0")):
            gf = gamma_fit([(r["date"], o["w"], [feats[r["rid"]][key], feats[r["rid"]][xkey[h]]]) for r, o in sel], levels)
            alt[name][h] = {k: gf[k] for k in ("gamma", "se", "tau", "converged", "intervals")}
    # H029 の記述 2 つ(当てはめなし、M0* のまま。開催日のまとまりのブートストラップ)
    sel = [(r, o) for r, o in ok if r["H029"] is None]
    desc = {}
    pf = [(r, o) for r, o in sel if o.get("final_odds") and all(v and v > 0 for v in o["final_odds"])]
    if pf:
        v = [float(-feats[r["rid"]]["lp"][o["w"]] + np.log(max(float(nmb.race_win_probs(m0s, np.exp(_lognorm(o["final_odds"])))[o["w"]]), EPS)))
             for r, o in pf]
        desc["pre_minus_final"] = _desc(v, [r["date"] for r, _ in pf], cfg)
    else:
        desc["pre_minus_final"] = {"races": 0, "note": "確定オッズの全頭そろうレースが無い(rehearse は確定オッズを読まない)"}
    desc["pre_minus_final"]["races_without_final_odds"] = len(sel) - len(pf)
    if sel:
        v = [float(-feats[r["rid"]]["lpm"][o["w"]] + feats[r["rid"]]["lp"][o["w"]]) for r, o in sel]
        desc["morning_minus_pre"] = _desc(v, [r["date"] for r, _ in sel], cfg)
    return {"level": level, "levels": levels, "races_in_inputs": len(inp["races"]), "pre_excluded": _count_reasons(inp["excluded"]),
            "results_excluded": res_ex, "def_versions": inp.get("def_versions", {}), "hypotheses": hyps,
            "secondary": {"alt_base": alt, "H029_desc": desc,
                          "note": "副は読みに使わない。alt_base = 土台を素の 1/オッズ・登録の M0 に替えた γ。H029_desc = 勝ちの対数損失の差"
                                  "(pre_minus_final = M0*(発走前のオッズ)− M0*(確定オッズ)、morning_minus_pre = M0*(朝)− M0*(発走前))"},
            "numbers_seen": "主 2(H028・H029 の γ の区間)・副 10", "note": NOTE_USE}


def _count_reasons(ex_: dict) -> dict:
    out: dict[str, int] = {}
    for why in ex_.values():
        out[_reason_key(why)] = out.get(_reason_key(why), 0) + 1
    return dict(sorted(out.items()))


def _desc(v: list[float], dates: list[str], cfg: dict) -> dict:
    b = fw.block_boot(np.array(v), dates, int(cfg["n_boot"]), int(cfg["seed"]))
    return {"races": len(v), "days": len(set(dates)), "mean": float(np.mean(v)),
            "ci95": [float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))]}


def strip_private(obj):
    """出力に入れない作業用の鍵(_ で始まる)を外す。"""
    if isinstance(obj, dict):
        return {k: strip_private(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [strip_private(v) for v in obj]
    return obj


# ---- 結果(look だけ) ---------------------------------------------------------------------------------
def read_outcomes(conn, races: list[dict]) -> dict[str, dict]:
    """着順と確定オッズ(nar_v4_forward.collect の with_results と同じ読み方: 結果の行が無い・全部空 = 結果待ち、1 着がちょうど 1 頭)。"""
    out = {}
    for r in races:
        ids = [x["horse_id"] for x in r["pre"]["runners"]]
        fin = {h: (f, w) for h, f, w in conn.execute("SELECT horse_id, finish_position, win_odds FROM entries WHERE race_id=?", (r["rid"],))}
        finish = [(fin.get(h) or (None, None))[0] for h in ids]
        if not fin or all(f is None for f in finish):
            out[r["rid"]] = {"why": "pending"}
            continue
        wins = [i for i, f in enumerate(finish) if f == 1]
        if len(wins) != 1:
            out[r["rid"]] = {"why": "no_unique_winner"}
            continue
        out[r["rid"]] = {"w": wins[0], "final_odds": [(fin.get(h) or (None, None))[1] for h in ids]}
    return out


# ---- 前提(look の前) ----------------------------------------------------------------------------------
def prereq_problems(paths: Paths, today: _date) -> list[str]:
    """順番の表(phase271)の前提。ledger の印は start_line で別に確かめる。"""
    try:
        import eval_order as eo
        res = eo.check(EVAL_ID, root=paths.root, today=today)
    except Exception as exc:  # noqa: BLE001  表が読めなければ止まる側
        return [f"順番の表が読めない: {type(exc).__name__}: {exc}"]
    if res.get("error"):
        return [res["error"]]
    return [f"{x['need']}({x['text']})" for x in res["needs"] if not x["ok"]]


def start_line(ledger: str, sha_head: str) -> tuple[float | None, str | None]:
    """台帳の開始の行(印・写しの sha256 の頭 12 桁・level=<数> が同じ行)。(水準, 問題)。"""
    hits = [ln for ln in ledger.splitlines() if MARK in ln]
    if len(hits) != 1:
        return None, f"台帳に「{MARK}」の行が {len(hits)} 行(1 行のはず)"
    if sha_head not in hits[0]:
        return None, "開始の行に写しの sha256 の頭 12 桁が無い"
    lv = LEVEL_RE.findall(hits[0])
    if len(lv) != 1:
        return None, "開始の行に level=<数> が 1 つでない"
    if not 50.0 < float(lv[0]) < 100.0:
        return None, f"level={lv[0]} が 50〜100 の外"
    return float(lv[0]), None


# ---- モード ----------------------------------------------------------------------------------------
def counts(paths: Paths = Paths(), today: _date | None = None, write: bool = True) -> dict:
    cfg = load_cfg(paths)
    today = today or _now().date()
    hi = min(cfg["window"][1], (today - timedelta(days=1)).isoformat())
    period = (cfg["window"][0], hi)
    conn = _ro(paths.db)
    try:
        g = gather(conn, period, cfg)
        miss = missing_in_races(conn, period)
    finally:
        conn.close()
    out = {"made_at": _now().isoformat(timespec="seconds"), **summarize(g, cfg), "missing_in_races": miss,
           "note": "発走前の件数と除外の理由だけ(着順・確定オッズ・払戻は読まない)"}
    if write:
        paths.logs.mkdir(parents=True, exist_ok=True)
        (paths.logs / f"counts_{today:%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def freeze(paths: Paths = Paths(), today: _date | None = None, now=_now) -> dict:
    cfg = load_cfg(paths)
    today = today or now().date()
    if today.isoformat() < cfg["freeze_from"]:
        raise SystemExit(f"freeze は {cfg['freeze_from']} 以降")
    if paths.freeze.exists() or paths.inputs.exists():
        raise SystemExit("写しがすでにある(freeze は 1 回)")
    bad = reg_problems(paths)
    if bad:
        raise SystemExit("登録の対象が変わっている: " + "; ".join(bad))
    load_models(paths, cfg)
    win = tuple(cfg["window"])
    conn = _ro(paths.db)
    try:
        # races の取り込みを待つ(v1.3。どちらも地方・帯広を除く。races は結果のページからだけ入る = nar.py の insert_race):
        # ① 窓の終わりの日以降の日付のレースが 1 つ以上ある(日付の上限なし)、② 窓の中で朝の予想(post_time のある行)がある最後の日 L の
        # レースが 1 つ以上ある。01-15 に開催が無ければ L は 01-14 以前になり、01-16 以降のレースが入れば進む
        n_end = conn.execute("SELECT count(*) FROM races WHERE date >= ? AND substr(race_id,5,2) <> ?", (win[1], fw.nm.BANEI)).fetchone()[0]
        L = conn.execute("SELECT max(race_date) FROM nar_predictions WHERE race_date BETWEEN ? AND ? AND post_time IS NOT NULL "
                         "AND substr(race_id,5,2) <> ?", (*win, fw.nm.BANEI)).fetchone()[0]
        n_L = conn.execute("SELECT count(*) FROM races WHERE date = ? AND substr(race_id,5,2) <> ?", (L, fw.nm.BANEI)).fetchone()[0] if L else 0
        if not n_end or not n_L:
            raise SystemExit(f"races の取り込みを待つ: 窓の終わり {win[1]} 以降のレース {n_end}、朝の予想がある最後の日 {L} のレース {n_L}"
                             f"(その日の朝の予想にあって races に無い {missing_in_races(conn, (L, L)) if L else 0})")
        g = gather(conn, win, cfg)
        miss = missing_in_races(conn, win)
    finally:
        conn.close()
    inp = {"phase": "phase273", "window": list(win), "races": g["races"], "excluded": g["excluded"], "def_versions": g["def_versions"]}
    blob = gzip.compress(_dump(inp), mtime=0)
    paths.data.mkdir(parents=True, exist_ok=True)
    paths.inputs.write_bytes(blob)
    s = summarize(g, cfg)
    fz = {"made_at": now().isoformat(timespec="seconds"), "head": _head(paths.root), "window": list(win),
          "inputs": paths.inputs.relative_to(paths.root).as_posix(), "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob),
          "registration_sha256": sha_file(paths.reg), "config_sha256": sha_file(paths.cfg), "missing_in_races": miss,
          **{k: s[k] for k in ("races_listed", "pre_excluded", "H028", "H029", "def_versions", "warnings")},
          "note": "発走前の入力の写し(着順・確定オッズ・払戻は読んでいない)。look は写しだけを読む"}
    paths.logs.mkdir(parents=True, exist_ok=True)
    paths.freeze.write_text(json.dumps(fz, ensure_ascii=False, indent=1), encoding="utf-8")
    return fz


def draw(items: list[tuple], gamma: float, rng) -> list[tuple]:
    """作り物の勝ち馬: p ∝ exp(log p* + γ·x)(τ = 1)。"""
    out = []
    for d, _w, cols in items:
        s = cols[0] + gamma * cols[1]
        p = np.exp(s - s.max())
        out.append((d, int(rng.choice(len(p), p=p / p.sum())), cols))
    return out


def gamma_for_gain(items: list[tuple], gain: float) -> float:
    """1 レースあたりの対数損失の上積み gain に当たる γ ≈ √(2·gain ÷ Ī)(Ī = レースの中の p* での x の分散の平均)。"""
    if gain <= 0:
        return 0.0
    ivar = []
    for _d, _w, (lp, x) in items:
        p = np.exp(lp - lp.max())
        p /= p.sum()
        ivar.append(float((p * (x - (p * x).sum()) ** 2).sum()))
    ib = float(np.mean(ivar))
    return float(np.sqrt(2 * gain / ib)) if ib > 0 else 0.0


def rates(items: list[tuple], gains: list[float], reps: int, levels: list[float], seed: int) -> dict:
    """作り物の勝ち馬で、γ の区間が 0 より上・下だけに出る割合(片側ずつ。設計 2 章の表と同じ数え方)。"""
    out = {}
    for gi, gain in enumerate(gains):
        gam = gamma_for_gain(items, gain)
        rng = np.random.default_rng(seed + 1000 * gi)
        up = {f"{lv:g}": 0 for lv in levels}
        dn = {f"{lv:g}": 0 for lv in levels}
        for _ in range(reps):
            gf = gamma_fit(draw(items, gam, rng), levels)
            for lv in levels:
                lo, hi = gf["intervals"][f"{lv:g}"]
                up[f"{lv:g}"] += lo > 0
                dn[f"{lv:g}"] += hi < 0
        out[f"gain={gain:g}"] = {"gamma_true": gam, "reps": reps, "above_zero": {k: v / reps for k, v in up.items()},
                                 "below_zero": {k: v / reps for k, v in dn.items()}}
    return out


def rehearse(paths: Paths = Paths(), today: _date | None = None, reps: int = 0, gains=(0.0, 0.0006, 0.0012), write: bool = True) -> dict:
    """本物の結果は読まない。写しがあれば写し、無ければ前日までの発走前の入力。"""
    cfg = load_cfg(paths)
    m0s, art = load_models(paths, cfg)
    today = today or _now().date()
    if paths.freeze.is_file():
        _fz, inp = load_freeze(paths)
        src = "写し"
    else:
        hi = min(cfg["window"][1], (today - timedelta(days=1)).isoformat())
        conn = _ro(paths.db)
        try:
            inp = gather(conn, (cfg["window"][0], hi), cfg)
        finally:
            conn.close()
        src = f"発走前の入力 {cfg['window'][0]}〜{hi}"
    rng = np.random.default_rng(int(cfg["seed"]))
    feats = features(inp["races"], m0s, art)
    outcomes = {}
    for r in inp["races"]:
        p = np.exp(feats[r["rid"]]["lp"])
        outcomes[r["rid"]] = {"w": int(rng.choice(len(p), p=p / p.sum())), "final_odds": None}
    out = {"made_at": _now().isoformat(timespec="seconds"), "source": src, "registration_ok": not reg_problems(paths),
           **strip_private(analyze(inp, outcomes, cfg, m0s, art, 95.0)),
           "rehearse_note": "作り物の勝ち馬(M0* の発走前の確率から引いた。本物の結果ではない)で look と同じ計算を通した。水準は 95 で通す"
                            "(本番の水準は開始の行の level)。確定オッズの記述は作らない(結果なので読まない)"}
    if reps > 0:
        levels = [float(x) for x in cfg["levels"]]
        out["rates"] = {}
        for h, key in (("H028", "x28"), ("H029", "x29")):
            items = [(r["date"], 0, [feats[r["rid"]]["lp"], feats[r["rid"]][key]]) for r in inp["races"] if r[h] is None]
            if len(items) >= 2:
                out["rates"][h] = rates(items, list(gains), reps, levels, int(cfg["seed"]) + 7)
        out["rates_note"] = ("作り物の勝ち馬で、γ の区間が 0 より上だけ・下だけに出た割合(片側ずつ)。gain = 1 レースあたりの勝ちの対数損失の"
                             "本当の上積み(γ は √(2·gain ÷ x の分散の平均) で置いた近似)")
    if write:
        paths.logs.mkdir(parents=True, exist_ok=True)
        (paths.logs / f"rehearse_{today:%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def look(paths: Paths = Paths(), today: _date | None = None, now=_now) -> dict:
    """1 回だけ。結果を読む前に止まる: 出力か開始のファイルあり・登録や写しの sha 違い・前提が NG・開始の行に sha の頭か水準なし。"""
    cfg = load_cfg(paths)
    today = today or now().date()
    if paths.look.exists() or paths.started.exists():
        raise SystemExit("look はすでに始めている(1 回。やり直すならユーザーの承認と台帳の行)")
    bad = reg_problems(paths)
    if bad:
        raise SystemExit("登録の対象が変わっている: " + "; ".join(bad))
    m0s, art = load_models(paths, cfg)
    fz, inp = load_freeze(paths)
    pre = prereq_problems(paths, today)
    if pre:
        raise SystemExit("前提が NG: " + "; ".join(pre))
    level, why = start_line(paths.ledger.read_text(encoding="utf-8") if paths.ledger.is_file() else "", fz["sha256"][:12])
    if why:
        raise SystemExit(why)
    paths.logs.mkdir(parents=True, exist_ok=True)
    paths.started.write_text(json.dumps({"at": now().isoformat(timespec="seconds"), "head": _head(paths.root), "freeze_sha256": fz["sha256"],
                                         "level": level}, ensure_ascii=False), encoding="utf-8")  # 結果を読む直前(読んだ後に落ちても 1 回)
    conn = _ro(paths.db)
    try:
        outcomes = read_outcomes(conn, inp["races"])
        db_bytes = paths.db.stat().st_size
    finally:
        conn.close()
    out = {"made_at": now().isoformat(timespec="seconds"), "head": _head(paths.root),
           "registration": {"path": paths.reg.relative_to(paths.root).as_posix(), "sha256": sha_file(paths.reg)},
           "freeze": {"inputs_sha256": fz["sha256"], "freeze_json_sha256": sha_file(paths.freeze)},
           "models": {k: cfg[k] for k in ("market_base", "registered_m0")}, "window": cfg["window"], "db_bytes": db_bytes,
           **strip_private(analyze(inp, outcomes, cfg, m0s, art, level))}
    paths.look.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 画面 --------------------------------------------------------------------------------------------
def _fmt_counts(o: dict) -> str:
    lines = [f"phase273 counts {o['period'][0]}〜{o['period'][1]}: 一覧のレース {o['races_listed']}(朝の予想にあって races に無い {o['missing_in_races']})",
             "  発走前の除外: " + "、".join(f"{REASON_JA.get(k, k)} {v}" for k, v in o["pre_excluded"].items())]
    for h in HYPS:
        x = o[h]
        lines.append(f"  {h}: 対象 {x['targets']}・記録の欠け {sum(x['gaps'].values())}(" + "、".join(f"{REASON_JA.get(k, k)} {v}" for k, v in x["gaps"].items())
                     + f")・欠けの割合 {x['gap_share']:.1%}")
    lines.append("  H028 の偏りの行の選び方: " + "、".join(f"{k} {v}" for k, v in o["H028"]["bias_pick"].items())
                 + f"(オッズの時刻の後の行だけのレース {o['H028']['rows_only_after_odds']})")
    lines.append("  H029 の対象の外: " + "、".join(f"{REASON_JA.get(k, k)} {v}" for k, v in o["H029"]["out_of_target"].items()))
    lines.append("  偏りの記録の定義の版: " + "、".join(f"{k} {v}" for k, v in o["def_versions"].items()))
    lines += [f"  ※ {w}" for w in o["warnings"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("counts", "freeze", "rehearse", "look"))
    ap.add_argument("--reps", type=int, default=0)
    ap.add_argument("--gain", type=float, action="append")
    a = ap.parse_args(argv)
    if a.mode == "counts":
        print(_fmt_counts(counts()))
    elif a.mode == "freeze":
        fz = freeze()
        print(json.dumps({k: fz[k] for k in ("sha256", "races_listed", "pre_excluded", "warnings")}, ensure_ascii=False))
        print(f"写し {fz['inputs']} sha256 {fz['sha256'][:12]}…(台帳の開始の行にこの頭 12 桁を書く)")
    elif a.mode == "rehearse":
        out = rehearse(reps=a.reps, gains=tuple(a.gain) if a.gain else (0.0, 0.0006, 0.0012))
        brief = {h: {k: out["hypotheses"][h].get(k) for k in ("races", "days", "gamma", "se", "tau", "reading", "gap_share")}
                 for h in HYPS}
        print(json.dumps({"source": out["source"], "hypotheses": brief, "rates": out.get("rates")}, ensure_ascii=False, indent=1))
    else:
        out = look()
        print(json.dumps({h: {k: out["hypotheses"][h].get(k) for k in ("races", "gamma", "interval_at_level", "reading", "direction")}
                          for h in HYPS}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
