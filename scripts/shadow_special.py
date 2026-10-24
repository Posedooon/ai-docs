"""phase107 H068 の合わせ方を中央の平場に広げて影で記録(reports/phase107_shadow_special_design.md)。

- 中央の平地で重賞でないレースの、発走前の A1 の予想(pre / auto)の時点の値だけを data/shadow_special/YYYY-MM.jsonl に追記する。
- 量は phase96 の固定(graded_special.AMOUNTS)。M1(重賞の候補)は使わない(cands を空で adjust を呼ぶ)。
- サイトには何も出さない。結果は書かない。評価は scripts/phase107_evaluate.py(2027-05-07 以降に 1 回)。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import graded_special as gs
import site_signals

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "data" / "shadow_special"
LOGS = ROOT / "reports" / "phase107_logs"
FIXED = LOGS / "fixed.json"
KIND = "jra_shadow"
DROPS = ("M2", "M3", "M4", "M5")  # 1 つ抜いた版(M1 は使わない)

_ok: bool | None = None


def fixed_ok() -> bool:
    """phase107 の固定と phase96 の graded_special.py のハッシュが今のファイルと一致するか(プロセスで 1 回だけ確かめる)。"""
    global _ok
    if _ok is None:
        try:
            d = json.loads(FIXED.read_text(encoding="utf-8"))
            _ok = all(gs.sha256_file(ROOT / p) == h for p, h in d["hashes"].items())
        except (OSError, ValueError, KeyError):
            _ok = False
    return _ok


def period() -> tuple[str, str] | None:
    try:
        d = json.loads(FIXED.read_text(encoding="utf-8"))
        return d["start"], d["end"]
    except (OSError, ValueError, KeyError):
        return None


def horses(info: dict, front_win: dict, bias: dict) -> dict:
    """{馬キー: {num, pop, pos, top3, front_win, bias_side, bias_delta, adj, why, sp}}。A1 の top3 が無い馬は入れない。"""
    out = {}
    for k, v in info.items():
        if v.get("top3") is None:
            continue
        b = bias.get(v.get("num"))
        adj, why = gs.adjust([], {}, front_win.get(k, False), b, v.get("grp"))
        out[k] = {"num": v.get("num"), "pop": v.get("pop"), "pos": v.get("grp"), "top3": v["top3"],
                  "front_win": front_win.get(k, False), "bias_side": b[0] if b else None, "bias_delta": b[1] if b else None,
                  "adj": round(adj, 6), "why": why, "sp": min(0.99, max(0.01, v["top3"] + adj))}
    return out


def bias_meta(rec: dict | None) -> dict:
    """M3 の出どころ(track_bias_live の記録)。後の情報が入っていないかを後で確かめるために写す。"""
    if not rec:
        return {"bias_rec": None}
    return {"bias_rec": {"computed_at": rec.get("computed_at"), "post_time": rec.get("post_time"), "b_day": rec.get("b_day"),
                         "n_prior": rec.get("n_prior"), "prior_race_ids": rec.get("prior_race_ids"),
                         "excluded": rec.get("excluded")}}


def _before(ts: str | None, now: datetime | None) -> bool:
    if not ts:
        return False
    try:
        t = datetime.fromisoformat(ts)
    except ValueError:
        return False
    now = now or datetime.now().astimezone()
    if t.tzinfo is None:
        t = t.replace(tzinfo=now.tzinfo)
    return t <= now


def target(row: dict) -> bool:
    """中央の平地で重賞でない・期間の中・発走前の A1 の予想がある。重賞かどうか分からない(索引が無い)ときは書かない。"""
    per = period()
    if per is None or not (per[0] <= row.get("date", "") <= per[1]):
        return False
    if row.get("surface") not in ("芝", "ダート") or row.get("graded_known") is not True or row.get("graded") is not None:
        return False
    a1 = row.get("a1")
    return bool(a1 and a1[1] in ("pre", "auto") and not row.get("post_hoc"))


def record_row(row: dict, sig: dict, gidx, bias_rec: dict | None, now=None, log_dir: Path = LOG_DIR) -> bool:
    """build_site の central_signals から呼ぶ。書いたら True。固定と食い違うときは書かない。"""
    if not target(row) or not fixed_ok():
        return False
    if bias_rec and not _before(bias_rec.get("computed_at"), now):
        bias_rec = None  # 記録の時刻より後に計算した偏りは使わない(レビュー 重大2)
    bias = gs.bias_deltas(bias_rec)
    fw = {k: gs.prev_front_win(gidx, k, row["date"]) for k in sig["info"]}
    hs = horses(sig["info"], fw, bias)
    if not hs:
        return False
    return site_signals.record(KIND, row["rid"], row["date"], row.get("post_time"), row["a1"][0]["predicted_at"], hs, {},
                               now=now, log_dir=log_dir, extra={**bias_meta(bias_rec), "has_bias": bool(bias)})
