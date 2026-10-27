"""地方の表示を中央にそろえる部品(reports/phase68_nar_display_parity_design.md v2)。表示のためで、検定ではない。

- 判定・信頼度・買い目A は、中央の recommend.decide_skip・build_plan_a(凍結、呼ぶだけ)に、地方の確率と地方用の基準を渡して作る。
- 印・自信スコア・複勝の軸は、表示と同じ勝率・連対率・3着内率(nar_predictions の horses_json)で決める(phase68 11章 重大1)。
  馬単・馬連・3連複の組の確率だけは、勝率から compute_finish_probabilities(地方モデルの λ2・λ3)で作る。
- 入力は発走前に記録した予想の行と、基準のファイルの版だけ(結果の後に作り直しても同じ買い目になる、重大3)。
- nar.py・nar_model.py・nar_predict.py(地方の予想の CODE_FILES)は変えない。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from keiba_ai.payouts import combination_key
from keiba_ai.probabilities import compute_finish_probabilities
from keiba_ai.recommend import BettingRules, build_plan_a, decide_skip

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "config" / "nar_betting_rules.json"
MODEL_PATH = ROOT / "config" / "nar_model.json"
TOP3_DISPLAY_PATH = ROOT / "config" / "nar_top3_display.json"
TOP3_CAP = 0.999
MARKS = ("◎", "○", "▲", "△", "☆")


def load_rules(race_date: str, path: Path | None = None) -> tuple[BettingRules | None, str | None]:
    """その開催日に使う基準の版(from ≤ 開催日の最後の版)と、ファイルの sha256 の先頭 12 文字。無ければ (None, None)。"""
    path = path or RULES_PATH
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError):
        return None, None
    vers = [v for v in data.get("versions", []) if v["from"] <= race_date]
    if not vers:
        return None, None
    v = max(vers, key=lambda x: x["from"])
    rules = BettingRules(skip_cutoff=v["skip_cutoff"], grade_cutoffs=v["grade_cutoffs"], train_period=tuple(v.get("train_period") or ()) or None,
                         fitted_at=v.get("fitted_at"), notes=v.get("notes", []), weights="nar", disabled_rules=[])
    return rules, hashlib.sha256(raw).hexdigest()[:12]


def model_lambdas(path: Path = MODEL_PATH) -> tuple[float, float]:
    try:
        cal = json.loads(path.read_text(encoding="utf-8"))["calibration"]
        return float(cal["lam2"]), float(cal["lam3"])
    except (OSError, ValueError, KeyError):
        return 1.0, 1.0


def load_top3_display(race_date: str, path: Path | None = None) -> dict | None:
    """その開催日に使う3着内率の表示の補正 g(phase73。from ≤ 開催日の最後の版の iso)。無ければ None(補正なし)。"""
    path = path or TOP3_DISPLAY_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vers = [v for v in data.get("versions", []) if v.get("from") and v["from"] <= race_date]
    return max(vers, key=lambda x: x["from"])["iso"] if vers else None


def apply_top3_display(win, top2, top3, iso: dict):
    """phase73 2.1: 3着内率 = min(max(g(p3), 勝率), 0.999)、連対率 = max(勝率, min(連対率, 3着内率))。3 頭以下はそのまま。"""
    win, top2, top3 = (np.asarray(x, dtype=float) for x in (win, top2, top3))
    if len(win) <= 3:
        return top2, top3
    t3 = np.minimum(np.maximum(np.interp(top3, np.array(iso["x"]), np.array(iso["y"])), win), TOP3_CAP)
    return np.maximum(win, np.minimum(top2, t3)), t3


def display_horses(horses: list[dict], race_date: str, path: Path | None = None) -> list[dict]:
    """記録済みの予想の馬(horses_json)に表示の補正をかけた写し。元の値は top2_raw・top3_raw に残す。記録(DB)は変えない。"""
    iso = load_top3_display(race_date, path)
    act = [i for i, h in enumerate(horses) if not h.get("scratched") and None not in (h.get("win"), h.get("top2"), h.get("top3"))]
    if iso is None or len(act) <= 3:
        return horses
    t2, t3 = apply_top3_display([horses[i]["win"] for i in act], [horses[i]["top2"] for i in act], [horses[i]["top3"] for i in act], iso)
    out = [dict(h) for h in horses]
    for j, i in enumerate(act):
        out[i].update(top2_raw=horses[i]["top2"], top3_raw=horses[i]["top3"], top2=float(t2[j]), top3=float(t3[j]), top3_display=True)
        out[i]["top3_max"] = False
    best = max(act, key=lambda i: (out[i]["top3"], out[i]["win"]))  # 同じ値は勝率の高い馬(nar_model.honmei_index と同じ決まり)
    out[best]["top3_max"] = True
    return out


ADJACENT_PATH = ROOT / "config" / "nar_adjacent_adj.json"
PLAN_TRIAL_PATH = ROOT / "config" / "nar_plan_trial.json"


def load_plan_trial(race_date: str, path: Path | None = None) -> tuple[str, ...]:
    """その開催日に止める買い目A の規則(phase94 のお試し。from ≤ 開催日 ≤ to の版)。無ければ空。"""
    try:
        data = json.loads((path or PLAN_TRIAL_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    for v in data.get("versions", []):
        if v["from"] <= race_date <= v.get("to", "9999-12-31"):
            return tuple(v.get("disabled_rules") or ())
    return ()


def load_adjacent_factor(race_date: str, path: Path | None = None) -> float | None:
    """その開催日に使う連番の補正の倍率(phase93。from ≤ 開催日の最後の版)。無ければ None(補正なし)。
    倍率 1.0 の版も None(2026-10-29 から外した。計算を通さず「補正なし」と同じ経路にする)。"""
    try:
        data = json.loads((path or ADJACENT_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vers = [v for v in data.get("versions", []) if v["from"] <= race_date]
    if not vers:
        return None
    factor = float(max(vers, key=lambda x: x["from"])["factor"])
    return None if factor == 1.0 else factor


def apply_adjacent(fp, factor: float | None):
    """連番の補正(phase93、ユーザーの判断 2026-10-23): 3着までの並びの確率で、馬番の順で隣の組を含むものに組ごとに倍率を掛け、
    1着の馬ごとに合計を元に戻す(勝率は変えない)。馬単・馬連(pair)は補正後の並びから作り直す。複勝の 3着内率は変えない。"""
    if not factor or fp is None or fp.triple is None or len(fp.keys) < 3:
        return fp
    nums = [int(k) for k in fp.keys]
    order = {n: i for i, n in enumerate(sorted(nums))}
    pos = np.array([order[n] for n in nums])
    a = np.where(np.abs(pos[:, None] - pos[None, :]) == 1, factor, 1.0)
    t = fp.triple * a[:, :, None] * a[:, None, :] * a[None, :, :]
    s0, s1 = fp.triple.sum(axis=(1, 2)), t.sum(axis=(1, 2))
    t = t * (s0 / np.where(s1 > 0, s1, 1.0))[:, None, None]
    return replace(fp, triple=t, pair=t.sum(axis=2))


def finish_probs(horses: list[dict], lam2: float, lam3: float):
    """表示と同じ win・top2・top3 を入れた FinishProbabilities(キー = 馬番の文字列)。取消・確率の無い馬は除く。頭数 3 未満は None。"""
    act = [h for h in horses if not h.get("scratched") and h.get("win") is not None and h.get("horse_number")]
    if len(act) < 3:
        return None
    win = {str(h["horse_number"]): float(h["win"]) for h in act}
    s = sum(win.values())
    win = {k: v / s for k, v in win.items()}
    base = compute_finish_probabilities(win, lam2, lam3)  # pair・triple(組の確率)だけに使う
    top2 = {str(h["horse_number"]): float(h["top2"]) for h in act}
    top3 = {str(h["horse_number"]): float(h["top3"]) for h in act} if all(h.get("top3") is not None for h in act) else base.top3
    return replace(base, top2=top2, top3=top3)


def marks(horses: list[dict]) -> list[tuple[str, dict, bool]]:
    """3着内率の順に ◎○▲△☆(同じ値は「同率」の印を付ける)。[(印, 馬, 同率か)]。"""
    act = sorted((h for h in horses if not h.get("scratched") and h.get("top3") is not None),
                 key=lambda h: (-h["top3"], -(h.get("win") or 0), h.get("horse_number") or 99))
    out = []
    for i, h in enumerate(act[:len(MARKS)]):
        tie = any(j != i and x["top3"] == h["top3"] for j, x in enumerate(act))
        out.append((MARKS[i], h, tie))
    return out


def no_history_share(row: dict) -> float | None:
    try:
        f = json.loads(row.get("features_json") or "")
        i = f["names"].index("no_history")
        xs = [x[i] for x in f["X"]]
        return sum(xs) / len(xs) if xs else None
    except (ValueError, KeyError, TypeError):
        return None


def evaluate(row: dict) -> dict | None:
    """発走前の予想の行 → 判定・信頼度・買い目A。予想が無い・頭数不足は None。"""
    if row.get("status") not in ("ok", "ok_stale") or not row.get("horses"):
        return None
    lam2, lam3 = model_lambdas()
    fp = finish_probs(row["horses"], lam2, lam3)
    if fp is None:
        return None
    fp = apply_adjacent(fp, load_adjacent_factor(row["race_date"]))  # 連番の補正(phase93、2026-10-24 から)
    rules, rules_sha = load_rules(row["race_date"])
    race = row.get("race") or {}
    dec = decide_skip(fp, conditions=race.get("conditions"), race_name=race.get("race_name"), race_date_known=True,
                      missing_id_rows=0, no_history_share=no_history_share(row), rules=rules)
    plan = build_plan_a(fp, load_plan_trial(row["race_date"]))  # お試しで止める規則(phase94、10/24〜10/28)
    bets = [{"type": b.bet_type, "nums": [int(x) for x in b.horses], "p": b.model_probability} for b in plan.bets] if plan else []
    return {"verdict": dec.verdict, "grade": dec.grade, "score": dec.confidence_score, "reasons": dec.reasons,
            "rule": plan.rule if plan else None, "rule_key": getattr(plan, "rule_key", None) if plan else None,
            "hit_probability": plan.hit_probability if plan else None, "bets": bets,
            "rules_sha": rules_sha, "has_rules": rules is not None}


def judge_bet(bet: dict, res: dict | None) -> dict:
    """1点の答え合わせ。res は site_nar.race_result(正式・全頭の速報だけを使う)。外れと決められないときは unknown。"""
    out = {"hit": None, "yen": None, "refund": False, "unknown": False}
    if res is None or res.get("cancelled") or not res.get("full"):
        out["unknown"] = res is not None  # 結果なしは「結果待ち」(unknown ではない)
        return out
    fin, scr, dnf = res["finish"], res.get("scratched"), res.get("started_dnf") or set()
    if any(n not in fin for n in bet["nums"]):
        out["unknown"] = True  # 結果の表で照合できない
        return out
    none = [n for n in bet["nums"] if fin[n] is None]
    if none:
        if scr is not None and any(n in scr for n in none) and all(n in scr or n in dnf for n in none):
            out["refund"] = True  # 取消・除外を含む点は返還
        elif all(n in dnf for n in none):
            out["hit"] = False  # 発走した馬の競走中止・失格(返還なし)を含む点は外れ(2026-10-22 浦和8R)
        else:
            out["unknown"] = True  # 着順なしが取消か中止か確かめられない
        return out
    kinds = {p[0] for p in res["pays"]}
    if bet["type"] not in kinds:
        out["unknown"] = True  # その券種の払戻の行が無い(発売なし・特払いを含む)→ 外れと決めない
        return out
    key = combination_key(bet["nums"], bet["type"])
    yen = sum(p[2] for p in res["pays"] if p[0] == bet["type"] and p[1] == key)  # 同着は足す
    out["hit"], out["yen"] = yen > 0, (yen or None)
    return out
