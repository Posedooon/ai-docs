"""H014-T6 の Forward の判定(phase76 設計 v1.1 の 2・6・7 章、登録の下書き reports/proposals/prereg_h014_t6_draft.md)。

使い方(どれも登録の完了の後。今は実行しない):
  python scripts/h014_t6_forward.py --set-period YYYY-MM-DD      期間のファイルを作る(1 回だけ)
  python scripts/h014_t6_forward.py --truncate YYYY-MM-DD 理由    成績を計算する前に打ち切りを記録する(1 回だけ)
  python scripts/h014_t6_forward.py --forward                    END + 21 日以降に 1 回だけ判定する

- 値は config/h014_t6_fixed.json からだけ読む。期待する sha256(固定の値のファイル・スクリプト一式)は oos_ledger の
  印 `h014_t6_fixed_sha256=` と `h014_t6_code_sha256=` から読み、違えば止まる。調教の無い日の規則が「暫定」なら止まる(7 章 Q5)。
- `--forward` は、oos_ledger に開始の印 `h014_t6_forward_started=<END>` が先に書いてあることを確かめてから動く(6 章 重大3)。
- T6 は判定の時点の版の表(trial_report.visible・snapshot)から数える。成績は T6・群の作りに使わない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h009_escape_pressure as hp  # noqa: E402
import h011_class_change as h11  # noqa: E402
from training import trial_report as tr  # noqa: E402

FIXED = ROOT / "config" / "h014_t6_fixed.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
OUT_DIR = ROOT / "reports" / "h014_logs"
PERIOD_FILE = OUT_DIR / "forward_period.json"
TRUNC_FILE = OUT_DIR / "forward_truncated.json"
STARTED_FILE = OUT_DIR / "forward_started.json"
RESULT_FILE = OUT_DIR / "forward.json"
CODE_FILES = (Path(__file__).resolve(), ROOT / "scripts" / "training" / "trial_report.py", ROOT / "scripts" / "training" / "jvdata.py",
              ROOT / "scripts" / "h011_class_change.py", ROOT / "scripts" / "h009_escape_pressure.py")
WINDOWS = {"D-14..D-1": (14, 1), "D-15..D-2": (15, 2)}
CANDS = ("i", "ii", "iii")
KINDS = (("HC", 0), ("HC", 1), ("WC", 0), ("WC", 1))
GAP_DAYS = 4                  # データの無い期間: データのある日の間が 4 日を超えてあいた区間(登録案 2 章)
LOOKBACK_DAYS = 30            # 窓の前のデータのある日を探す範囲
DATA_LAG_DAYS = 21            # END + 21 日以降に判定(h003 と同じ)
N_BOOT = 10_000
NO_TRAINING_RULES = ("later_day_arrived",)
REQUIRED = ("cand", "window", "a", "b", "dec_edges", "M_pt", "alpha", "min_frac", "expected_pairs", "no_training_rule",
            "ref_model_sha256", "ref_a1_model_sha256", "sub_model_sha256", "p37_sha256")
FAR = datetime.max.replace(tzinfo=timezone.utc)
JST = timezone(timedelta(hours=9))


class StopError(RuntimeError):
    pass


# ---- ハッシュと固定の値(6 章 重大3)----------------------------------------------------------
def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def code_sha(files=CODE_FILES) -> str:
    """スクリプト一式の sha256(各ファイルの sha256 を順に連ねた文字列の sha256。改行コードはファイルのまま)。"""
    return hashlib.sha256("".join(sha256_file(f) for f in files).encode()).hexdigest()


def ledger_marks(text: str) -> dict:
    """oos_ledger の本文から `name=値` の印を読む(同じ名前は最後の物)。"""
    out = {}
    for name, val in re.findall(r"(h014_t6_[a-z0-9_]+)=([0-9A-Za-z\-:]+)", text):
        out[name] = val
    return out


def load_fixed(path: Path = FIXED, ledger: Path = LEDGER, files=CODE_FILES, require_final: bool = True) -> dict:
    if not Path(path).exists():
        raise StopError("固定の値のファイルが無い")
    marks = ledger_marks(Path(ledger).read_text(encoding="utf-8")) if Path(ledger).exists() else {}
    if marks.get("h014_t6_fixed_sha256") != sha256_file(path):
        raise StopError("固定の値のファイルの sha256 が oos_ledger の印と違う")
    if marks.get("h014_t6_code_sha256") != code_sha(files):
        raise StopError("スクリプト一式の sha256 が oos_ledger の印と違う")
    fx = json.loads(Path(path).read_text(encoding="utf-8"))
    miss = [k for k in REQUIRED if k not in fx]
    if miss:
        raise StopError(f"固定の値に無い項目: {miss}")
    if fx["cand"] not in CANDS or fx["window"] not in WINDOWS or not (fx["a"] > fx["b"]):
        raise StopError("版の条件・窓・a > b のどれかが規定と違う")
    rule = fx["no_training_rule"]
    if rule.get("name") not in NO_TRAINING_RULES:
        raise StopError("調教の無い日の規則の名前が規定と違う")
    if require_final and rule.get("status") != "fixed":
        raise StopError("調教の無い日の規則が暫定のまま(11/21 の集計の後に固定する。phase76 7 章 Q5)")
    return fx


# ---- 版の表と T6(2 章)---------------------------------------------------------------------
def by_day(vers: dict) -> dict:
    """{調教日: [キーの版の列]}。"""
    out = defaultdict(list)
    for vs in vers.values():
        out[vs[0].tdate].append(vs)
    return out


def table_at(vday: dict, cand: str, D: date, back: int) -> list:
    """D の判定の時点の版の表(調教日 D−back〜D−1、区分 0 を除く最後の版)。"""
    out = []
    for off in range(1, back + 1):
        for vs in vday.get((D - timedelta(days=off)).isoformat(), []):
            v = tr.snapshot(vs, cand, D, FAR)
            if v is not None:
                out.append(v)
    return out


def window_days(D: date, window: str) -> tuple[date, date]:
    a, b = WINDOWS[window]
    return D - timedelta(days=a), D - timedelta(days=b)


def null_reason(table: list, D: date, window: str, rule: str = "later_day_arrived") -> str | None:
    """レースの T6 を NULL にする理由(無ければ None)。4 種類それぞれで、窓の各日が
    データのある日 / 調教の無い日(後の日の記録が届いている)なら良い。データのある日の間が GAP_DAYS を超えれば「gap」、
    後の日の記録がまだ無ければ「not_covered」(未着。0 本と数えない)。"""
    if rule not in NO_TRAINING_RULES:
        raise StopError(rule)
    w0, w1 = window_days(D, window)
    present = defaultdict(set)
    for v in table:
        present[(v.kind, v.center)].add(date.fromisoformat(v.tdate))
    for g in KINDS:
        days = sorted(present.get(g, ()))
        for k in range((w1 - w0).days + 1):
            t = w0 + timedelta(days=k)
            if t in present.get(g, ()):
                continue
            prev = [x for x in days if x < t]
            nxt = [x for x in days if x > t]
            if not nxt:
                return f"not_covered:{g[0]}{g[1]}"
            if not prev or (nxt[0] - prev[-1]).days > GAP_DAYS:
                return f"gap:{g[0]}{g[1]}"
    return None


def t6_of(table: list, D: date, window: str) -> dict:
    """馬ごとの T6(窓の中の坂路・ウッドの f4 が NULL でない記録の数、トレセンは問わない)。記録のある馬だけ。"""
    w0, w1 = window_days(D, window)
    out = defaultdict(int)
    for v in table:
        if w0.isoformat() <= v.tdate <= w1.isoformat():
            out[v.horse] += int(v.f4 is not None)
    return dict(out)


def race_t6(vday: dict, cand: str, D: date, window: str, horses: list[str], rule: str) -> tuple[list, str | None]:
    """レースの各馬の T6(未出現・記録なしは 0)。NULL のレースは ([None, ...], 理由)。"""
    tab = table_at(vday, cand, D, WINDOWS[window][0] + LOOKBACK_DAYS)
    why = null_reason(tab, D, window, rule)
    if why:
        return [None] * len(horses), why
    t6 = t6_of(tab, D, window)
    return [t6.get(h, 0) for h in horses], None


def group_flags(t6: list, a: int, b: int) -> list:
    """上の群 True(T6 ≥ a)・下の群 False(T6 ≤ b)・中間と NULL は None。"""
    return [None if x is None else True if x >= a else False if x <= b else None for x in t6]


# ---- θ と判定(3.4・3.5)---------------------------------------------------------------------
def theta(dates: list[str], flags: list, e: np.ndarray, exp3: np.ndarray, dec_edges, n_boot: int = N_BOOT, seed: int = 0) -> dict:
    sel = [j for j, f in enumerate(flags) if f is not None]
    if not sel:
        return {"n_up": 0, "n_low": 0, "theta_pt": None}
    flag = np.array([flags[j] for j in sel], dtype=bool)
    v = np.asarray(e, float)[sel]
    edges = np.asarray(dec_edges, float)
    st = np.searchsorted(edges, np.asarray(exp3, float)[sel])
    ns = len(edges) + 1
    bk, nb = hp.day_blocks([dates[j] for j in sel])
    arr = h11.strat_sums(flag, v, st, bk, nb, ns)
    est = float(h11.strat_diff(arr.sum(0), ns)[0])
    out = {"n_up": int(flag.sum()), "n_low": int((~flag).sum()), "theta_pt": est * 100, "days": int(nb)}
    if n_boot:
        rng = np.random.default_rng(seed)
        bs = np.concatenate([h11.strat_diff(c @ arr, ns) for c in hp.boot_counts(nb, rng, n_boot)])
        bs = bs[~np.isnan(bs)]
        out.update({"ci95_pt": [float(np.quantile(bs, 0.025) * 100), float(np.quantile(bs, 0.975) * 100)],
                    "p_one_sided": float((bs <= 0).mean()), "se_pt": float(np.std(bs) * 100)})
    return out


def verdict(t: dict, M_pt: float, alpha: float) -> dict:
    """採用 = 下端 L > 0 かつ 点推定 ≥ M(段 3-2)。2 軸の書き方(3.4)。境界はどちらも「区別できない」。"""
    if t.get("theta_pt") is None or "ci95_pt" not in t:
        return {"result": "判定できない(群が空)"}
    L, U = t["ci95_pt"]
    axis1 = "0 より良いと区別できる" if L > 0 else "0 と区別できない"
    axis2 = "M 以上を確認" if L > M_pt else "M 以上を排除" if U < M_pt else "M と区別できない"
    adopt = L > 0 and t["theta_pt"] >= M_pt
    return {"adopt": bool(adopt), "reject_h0": bool(t["p_one_sided"] < alpha), "axis1": axis1, "axis2": axis2,
            "result": "採用" if adopt else "採用しない"}


def truncation_ok(n_pairs: int, expected_pairs: float, min_frac: float = 0.5) -> bool:
    """打ち切りのとき、上下の群の頭数の合計が予定の見込みの min_frac 以上なら判定する(4.3)。"""
    return n_pairs >= min_frac * expected_pairs


# ---- 期間と 1 回だけの守り --------------------------------------------------------------------
def end_of(start: str) -> str:
    s = date.fromisoformat(start)
    try:
        e = s.replace(year=s.year + 1)
    except ValueError:                      # 2/29
        e = s.replace(year=s.year + 1, day=28)
    return (e - timedelta(days=1)).isoformat()


def set_period(start: str, start_ok: bool, path: Path = PERIOD_FILE, now: datetime | None = None) -> dict:
    """start_ok: start の窓の 14 日分の版つきの調教がある(呼ぶ側で確かめる)。"""
    if Path(path).exists():
        raise StopError("期間のファイルが既にある(1 回だけ)")
    if not start_ok:
        raise StopError("開始の条件(start の窓の 14 日分の版つきの調教)を満たさない")
    rec = {"start": start, "end": end_of(start), "at": (now or datetime.now(JST)).isoformat(timespec="seconds")}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def read_period(path: Path = PERIOD_FILE) -> tuple[str, str]:
    if not Path(path).exists():
        raise StopError("期間のファイルが無い")
    rec = json.loads(Path(path).read_text(encoding="utf-8"))
    if rec["end"] != end_of(rec["start"]):
        raise StopError("期間のファイルの終了日が規則と違う")
    return rec["start"], rec["end"]


def record_truncation(day: str, reason: str, period: tuple[str, str], path: Path = TRUNC_FILE, started: Path = STARTED_FILE,
                      now: datetime | None = None) -> dict:
    """成績を計算する前に、打ち切りの日(網羅の条件を最後に満たした開催日)と理由を記録する(1 回だけ、4.3)。"""
    if Path(path).exists():
        raise StopError("打ち切りは既に記録されている(再開しない)")
    if Path(started).exists():
        raise StopError("判定が始まった後は打ち切りを記録しない")
    if not (period[0] <= day <= period[1]) or not reason.strip():
        raise StopError("打ち切りの日が期間の外か、理由が空")
    rec = {"truncated_at": day, "reason": reason, "at": (now or datetime.now(JST)).isoformat(timespec="seconds")}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def effective_end(period: tuple[str, str], trunc: Path = TRUNC_FILE) -> tuple[str, bool]:
    if Path(trunc).exists():
        return json.loads(Path(trunc).read_text(encoding="utf-8"))["truncated_at"], True
    return period[1], False


def guard_forward(period: tuple[str, str], today: date, ledger: Path = LEDGER, started: Path = STARTED_FILE,
                  result: Path = RESULT_FILE, trunc: Path = TRUNC_FILE) -> str:
    """--forward の前の守り。戻り値は計算に使う最後の日。"""
    if Path(started).exists() or Path(result).exists():
        raise StopError("forward_started.json か forward.json が既にある(1 回だけ)")
    last, _ = effective_end(period, trunc)
    if today < date.fromisoformat(last) + timedelta(days=DATA_LAG_DAYS):
        raise StopError(f"データの確定の前({last} + {DATA_LAG_DAYS} 日の後に実行する)")
    marks = ledger_marks(Path(ledger).read_text(encoding="utf-8")) if Path(ledger).exists() else {}
    if marks.get("h014_t6_forward_started") != period[1]:
        raise StopError("oos_ledger に開始の印(h014_t6_forward_started=<END>)が無い")
    return last


# ---- 実行(登録の後。実データの読み込みはここだけ)-------------------------------------------------
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--set-period", metavar="YYYY-MM-DD")
    g.add_argument("--truncate", nargs=2, metavar=("YYYY-MM-DD", "REASON"))
    g.add_argument("--forward", action="store_true")
    a = ap.parse_args(argv)
    load_fixed()                                   # どのコマンドでも、固定の値と台帳の印の照合を先に通す
    if a.set_period:
        raise StopError("開始の条件の確かめ(版つきの調教の 14 日分)と開催日の確認は、登録の後に実装を足してから行う")
    if a.truncate:
        print(json.dumps(record_truncation(a.truncate[0], a.truncate[1], read_period()), ensure_ascii=False))
        return 0
    raise StopError("--forward の本体(Forward のレースの行の作りと補助の分析)は、登録の前の確認(builder の照合)の後に足す")


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except StopError as exc:
        print(f"止めた: {exc}", file=sys.stderr)
        raise SystemExit(2)
