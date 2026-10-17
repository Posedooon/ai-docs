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
from collections import Counter, defaultdict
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
              ROOT / "scripts" / "h011_class_change.py", ROOT / "scripts" / "h009_escape_pressure.py",
              ROOT / "scripts" / "h010_jockey_condition.py", ROOT / "scripts" / "horse_aptitude.py", ROOT / "scripts" / "db_window.py",
              ROOT / "scripts" / "h014_t6_fit_ref.py", ROOT / "scripts" / "training" / "stop_diag.py")            # build_rows・比べる相手の学習が頼るファイルも含める(コードのレビュー 重大4)
START_DEADLINE = "2027-03-31"   # α を最初の期間ブロックから配る前提(登録案 0 章)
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
    if fx["alpha"] != 0.025 or fx["M_pt"] != 1.0 or fx["min_frac"] != 0.5 or list(fx["dec_edges"]) != list(h11.DEC_EDGES):
        raise StopError("α・M・最低の件数の割合・DEC_EDGES が登録案の判断(段 3-2・3-3b・U3、3.5)と違う(区間は 95% に固定)")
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
    """D の判定の時点の版の表(調教日 D−back〜D−1、区分 0 を除く最後の版)。どの版の条件でも、その版が D の 00:00 より前に
    手元にあったこと(取得の時刻 < D の 00:00、登録案 8.1 の 2)を加える(コードのレビュー 重大1: (ii) で遅れて届いた版を数えない)。
    (ii) のデータ作成年月日が 8 桁の数字でない版は見えない扱い。"""
    out = []
    cut = tr.midnight(D)
    for off in range(1, back + 1):
        for vs in vday.get((D - timedelta(days=off)).isoformat(), []):
            if cand == "ii":
                vs = [x for x in vs if re.fullmatch(r"\d{8}", x.made or "")]
            v = tr.snapshot(vs, cand, D, cut)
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
        if bs.size == 0:
            out["ci95_pt"] = None
            return out
        out.update({"ci95_pt": [float(np.quantile(bs, 0.025) * 100), float(np.quantile(bs, 0.975) * 100)],
                    "p_one_sided": float((bs <= 0).mean()), "se_pt": float(np.std(bs) * 100)})
    return out


def verdict(t: dict, M_pt: float, alpha: float) -> dict:
    """採用 = 下端 L > 0 かつ 点推定 ≥ M(段 3-2)。2 軸の書き方(3.4)。境界はどちらも「区別できない」。"""
    if t.get("theta_pt") is None or not t.get("ci95_pt"):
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


def _marks(ledger: Path) -> dict:
    return ledger_marks(Path(ledger).read_text(encoding="utf-8")) if Path(ledger).exists() else {}


def set_period(start: str, start_ok: bool, path: Path = PERIOD_FILE, now: datetime | None = None) -> dict:
    """start_ok: start_condition を満たす(呼ぶ側で確かめる)。開始は START_DEADLINE まで(α の配分の前提)。
    作った後に oos_ledger へ `h014_t6_start=<START>` を書く(read_period がそれと照合する。コードのレビュー 重大3)。"""
    if Path(path).exists():
        raise StopError("期間のファイルが既にある(1 回だけ)")
    if not start_ok:
        raise StopError("開始の条件(start の窓の 14 日分の版つきの調教)を満たさない")
    if start > START_DEADLINE:
        raise StopError(f"開始日が {START_DEADLINE} より後(最初の期間ブロックの α を使えない)")
    rec = {"start": start, "end": end_of(start), "at": (now or datetime.now(JST)).isoformat(timespec="seconds")}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def read_period(path: Path = PERIOD_FILE, ledger: Path = LEDGER) -> tuple[str, str]:
    if not Path(path).exists():
        raise StopError("期間のファイルが無い")
    rec = json.loads(Path(path).read_text(encoding="utf-8"))
    if rec["end"] != end_of(rec["start"]):
        raise StopError("期間のファイルの終了日が規則と違う")
    if _marks(ledger).get("h014_t6_start") != rec["start"]:
        raise StopError("期間のファイルの開始日が oos_ledger の印(h014_t6_start=)と違う")
    return rec["start"], rec["end"]


def last_covered_day(vday: dict, fx: dict, race_days: list[str]) -> str | None:
    """網羅の条件を最後に満たした開催日(race_days は期間の中で今日までの開催日)。成績は使わない。"""
    rule = fx["no_training_rule"]["name"]
    last = None
    for d in sorted(race_days):
        D = date.fromisoformat(d)
        if null_reason(table_at(vday, fx["cand"], D, WINDOWS[fx["window"]][0] + LOOKBACK_DAYS), D, fx["window"], rule) is None:
            last = d
    return last


def record_truncation(day: str, reason: str, period: tuple[str, str], computed_last: str | None, today: date,
                      path: Path = TRUNC_FILE, started: Path = STARTED_FILE, now: datetime | None = None) -> dict:
    """成績を計算する前に、打ち切りの日と理由を記録する(1 回だけ、4.3)。打ち切りの日は「網羅の条件を最後に満たした
    開催日」(last_covered_day で機械的に求めた値)と一致すること、記録はその日 + 21 日より前に限る(コードのレビュー 重大2)。
    記録の後に oos_ledger へ `h014_t6_truncated=<日>` を書く(guard_forward が照合する)。"""
    if Path(path).exists():
        raise StopError("打ち切りは既に記録されている(再開しない)")
    if Path(started).exists():
        raise StopError("判定が始まった後は打ち切りを記録しない")
    if not (period[0] <= day <= period[1]) or not reason.strip():
        raise StopError("打ち切りの日が期間の外か、理由が空")
    if computed_last != day:
        raise StopError(f"打ち切りの日が網羅の条件を最後に満たした開催日({computed_last})と違う")
    if today >= date.fromisoformat(day) + timedelta(days=DATA_LAG_DAYS):
        raise StopError("打ち切りの日 + 21 日を過ぎてからは記録しない")
    rec = {"truncated_at": day, "reason": reason, "at": (now or datetime.now(JST)).isoformat(timespec="seconds")}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def effective_end(period: tuple[str, str], trunc: Path = TRUNC_FILE, ledger: Path = LEDGER) -> tuple[str, bool]:
    mark = _marks(ledger).get("h014_t6_truncated")
    if Path(trunc).exists():
        day = json.loads(Path(trunc).read_text(encoding="utf-8"))["truncated_at"]
        if mark != day:
            raise StopError("打ち切りのファイルと oos_ledger の印(h014_t6_truncated=)が合わない")
        return day, True
    if mark:
        raise StopError("oos_ledger に打ち切りの印があるのに、打ち切りのファイルが無い")
    return period[1], False


def guard_forward(period: tuple[str, str], today: date, ledger: Path = LEDGER, started: Path = STARTED_FILE,
                  result: Path = RESULT_FILE, trunc: Path = TRUNC_FILE) -> str:
    """--forward の前の守り。戻り値は計算に使う最後の日。ファイルを消しても、台帳の完了の印があれば止まる。"""
    if Path(started).exists() or Path(result).exists():
        raise StopError("forward_started.json か forward.json が既にある(1 回だけ)")
    marks = _marks(ledger)
    if "h014_t6_forward_done" in marks:
        raise StopError("oos_ledger に判定の完了の印がある(1 回だけ)")
    last, _ = effective_end(period, trunc, ledger)
    if today < date.fromisoformat(last) + timedelta(days=DATA_LAG_DAYS):
        raise StopError(f"データの確定の前({last} + {DATA_LAG_DAYS} 日の後に実行する)")
    if marks.get("h014_t6_forward_started") != period[1]:
        raise StopError("oos_ledger に開始の印(h014_t6_forward_started=<END>)が無い")
    return last

# ---- Forward のレースの行(h010.build と同じ作り。騎手の部分を除く)-------------------------------------
HIST_FROM = "1990-01-01"      # 過去走の履歴は DB の最初から(h010.build の materialize と同じ範囲)
REF_MODEL = OUT_DIR / "ref_model.json"
BUILDER_CHECK = OUT_DIR / "builder_check.json"


def build_rows(conn, start: str, end: str) -> list:
    """start〜end のレース(h010.build と同じ対象・同じ列: keys・finish・horse_numbers・X(v2 の 41)・a1・exp3・qwin・top3)。
    conn は end までの全期間(過去走の履歴を含む)。h010.build と違い、年の上限の守りは持たない(Forward の判定の時だけ呼ぶ)。"""
    import h010_jockey_condition as hj
    import horse_aptitude as ha
    from keiba_ai import model_v2 as m2
    from keiba_ai.model import HorseRaceAdvisor
    hr = ha.load_races(conn, end=end)
    ha.market(hr, fit_period=hj.DEV, fixed=json.loads(hj.P37.read_text(encoding="utf-8"))["market"])
    mk = {r.race_id: {x.horse_id: (x.exp3, x.q) for x in r.runners} for r in hr}
    meta = {rid: (sf, dist, conds, name) for rid, sf, dist, conds, name in conn.execute(
        "SELECT race_id, surface, distance_m, conditions, race_name FROM races")}
    score = HorseRaceAdvisor().score
    hist = m2.HorseHistoryV2()
    out = []
    for d, race_ids in m2._races_by_date(conn):
        loaded = []
        for rid in race_ids:
            race = m2.storage.get_race(conn, rid) or {}
            entries = m2.storage.get_entries_for_race(conn, rid)
            keys = [e.get("horse_id") or str(e.get("horse_number")) for e in entries]
            loaded.append((rid, race, entries, keys))
            sf, dist, conds, name = meta[rid]
            if d < start or d > end:
                continue
            if m2.is_jump_race(conds) or m2.is_debut_race(conds) or "新馬" in (name or "") or sf not in ("芝", "ダート"):
                continue
            runners, _ = m2.split_runners(entries)
            rkeys = [k for k, e in zip(keys, entries) if e in runners]
            m = mk.get(rid)
            if m is None or set(m) != set(rkeys) or len(rkeys) < 5 or len(set(rkeys)) != len(rkeys) \
                    or not all(e.get("horse_number") for e in runners):
                continue
            finish = [e.get("finish_position") or m2.DNF_POSITION for e in runners]
            if finish.count(1) != 1:
                continue
            feats = hist.features_for_race(race, runners, rkeys)
            r = hj.Race()
            r.race_id, r.date, r.keys = rid, d, rkeys
            r.finish = dict(zip(rkeys, finish))
            r.horse_numbers = {k: e["horse_number"] for k, e in zip(rkeys, runners)}
            r.X = np.array([[f[nm] for nm in hp.V2N] for f in feats], dtype=float)
            r.a1 = np.array([score({n: f[n] for n in m2.A1_FEATURES}) for f in feats])
            r.exp3 = np.array([m[k][0] for k in rkeys])
            r.qwin = np.array([m[k][1] for k in rkeys])
            r.top3 = np.array([1.0 if f <= 3 else 0.0 for f in finish])
            r.surface, r.distance = sf, dist
            out.append(r)
        hist.update_day([(race, entries, keys) for _rid, race, entries, keys in loaded])
    return out


def compare_rows(mine: list, ref: list) -> dict:
    """同じ期間の 2 つの行の列が完全に同じか(レースの並び・馬・各列)。値は書かず、件数と一致だけ。"""
    a = {r.race_id: r for r in mine}
    b = {r.race_id: r for r in ref}
    res = {"races_mine": len(a), "races_ref": len(b), "only_mine": len(set(a) - set(b)), "only_ref": len(set(b) - set(a))}
    bad = Counter()
    for rid in set(a) & set(b):
        x, y = a[rid], b[rid]
        if x.keys != y.keys or x.date != y.date or x.horse_numbers != y.horse_numbers or x.finish != y.finish:
            bad["keys_or_meta"] += 1
            continue
        for col in ("X", "a1", "exp3", "qwin", "top3"):
            if not np.array_equal(np.asarray(getattr(x, col)), np.asarray(getattr(y, col))):
                bad[col] += 1
    res["mismatch"] = dict(bad)
    res["ok"] = bool(res["races_mine"] > 0 and not res["only_mine"] and not res["only_ref"] and not bad)
    return res


def check_builder(d0: str = "2024-10-01", d1: str = "2024-12-31", out: Path = BUILDER_CHECK) -> dict:
    """Dev の期間で build_rows が h010.build と同じ行を作るかの確かめ(Dev は使用済みの期間。件数と一致だけを書く)。"""
    import db_window as dw
    import h010_jockey_condition as hj
    if Path(out).exists():
        raise StopError("builder_check.json が既にある")
    ref = [r for r in hj.build("2024-12-31")[0] if d0 <= r.date <= d1]
    conn = dw.load_window(HIST_FROM, d1)
    mine = build_rows(conn, d0, d1)
    conn.close()
    res = {"what": "build_rows と h010.build の行の一致(Dev 2024-10〜12)", "range": [d0, d1], **compare_rows(mine, ref),
           "at": datetime.now(JST).isoformat(timespec="seconds")}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


# ---- 開始の条件(登録案 4.1・8.3)------------------------------------------------------------------
def start_condition(vday: dict, fx: dict, start: str, race_days: list[str], registered: str) -> tuple[bool, str]:
    """start が「登録の完了の日より後の最初の開催日で、その日の窓の 14 日分の版つきの調教がそろう日」か。
    race_days: registered の翌日〜start の開催日(昇順)。そろわない開催日は飛ばす(その日より前のレースは使わない)。"""
    if start <= registered:
        return False, "開始日が登録の完了の日より前"
    if start not in race_days:
        return False, "開始日が開催日ではない"
    rule = fx["no_training_rule"]["name"]
    for d in race_days:
        if d <= registered:
            continue
        D = date.fromisoformat(d)
        ok = null_reason(table_at(vday, fx["cand"], D, WINDOWS[fx["window"]][0] + LOOKBACK_DAYS), D, fx["window"], rule) is None
        if d == start:
            return (True, "") if ok else (False, "開始日の窓の版つきの調教がそろわない")
        if ok:
            return False, f"それより前に条件を満たす開催日 {d} がある"
    return False, "開始日に届かない"


# ---- 判定の本体 -------------------------------------------------------------------------------
def model_probs(model: dict, races: list, kind: str) -> np.ndarray:
    m = {"coef": np.array(model["coef"]), "mean": np.array(model["mean"]), "std": np.array(model["std"])}
    Xs = [np.hstack([hp.mkt_cols(r), r.X if kind == "v2" else r.a1[:, None]]) for r in races]
    return np.concatenate(hp.top3_probs(m, Xs)) if races else np.zeros(0)


def analyse(races: list, vday: dict, fx: dict, ref: dict, n_boot: int = N_BOOT, stops=None) -> dict:
    """行と版の表から主の θ・判定と補助の分析。成績(top3)は e と結果にだけ使い、T6・群には使わない。
    stops = (停止の区間, 枠の状態)(stop_diag)を渡すと、NULL のレースごとに取得の停止の診断を数える。診断だけで、NULL を除いたり
    判定の対象を変えたりしない(ユーザーの方針 2026-10-17)。"""
    rule = fx["no_training_rule"]["name"]
    rows, nulls = [], Counter()
    by_wd = defaultdict(lambda: {"races": 0, "null_races": 0, "reasons": Counter(), "diagnosis": Counter()})
    for r in races:
        t6, why = race_t6(vday, fx["cand"], date.fromisoformat(r.date), fx["window"], r.keys, rule)
        wd = by_wd["月火水木金土日"[date.fromisoformat(r.date).weekday()]]
        wd["races"] += 1
        if why:
            nulls[why.split(":")[0]] += 1
            wd["null_races"] += 1
            wd["reasons"][why] += 1
            if stops:
                from training import stop_diag
                wd["diagnosis"][stop_diag.diagnose_null(date.fromisoformat(r.date), why, *stops)] += 1
        for i, k in enumerate(r.keys):
            rows.append({"date": r.date, "t6": t6[i], "track": r.race_id[4:6]})
    flags = group_flags([rw["t6"] for rw in rows], fx["a"], fx["b"])
    dates = [rw["date"] for rw in rows]
    y = np.concatenate([r.top3 for r in races]) if races else np.zeros(0)
    exp3 = np.concatenate([r.exp3 for r in races]) if races else np.zeros(0)
    e_main = y - model_probs(ref["main_v2"], races, "v2")
    main = theta(dates, flags, e_main, exp3, fx["dec_edges"], n_boot)
    n_null = sum(v["null_races"] for v in by_wd.values())
    out = {"main": main, "verdict": verdict(main, fx["M_pt"], fx["alpha"]), "null_races": dict(nulls), "races": len(races),
           "n_pairs": main.get("n_up", 0) + main.get("n_low", 0),
           # 判定の対象の偏りの確かめ(指摘 5): 曜日ごとのレース数・NULL のレース数・理由(種類・トレセン)。判定には使わない
           "coverage": {"null_rate": n_null / len(races) if races else None,
                        "by_weekday": {k: {"races": v["races"], "null_races": v["null_races"],
                                           "null_rate": v["null_races"] / v["races"] if v["races"] else None,
                                           "reasons": dict(v["reasons"]), "diagnosis": dict(v["diagnosis"])}
                                       for k, v in sorted(by_wd.items())},
                        "group_share": {"up": main.get("n_up", 0) / len(rows) if rows else None,
                                        "low": main.get("n_low", 0) / len(rows) if rows else None}}}

    def sub(fl, e, nb=1000):
        return theta(dates, fl, e, exp3, fx["dec_edges"], nb)
    aux = {"1_market": sub(flags, y - exp3),
           "10_A1(参考。判定・継続の判断に使わない)": sub(flags, y - model_probs(ref["aux_a1"], races, "a1"))}
    aux["3_by_half"] = {h: sub([f if (dates[j][5:7] <= "06") == (h == "1-6月") else None for j, f in enumerate(flags)], e_main, 0)
                        for h in ("1-6月", "7-12月")}
    aux["4_T7=0 だけ"] = sub([f if rows[j]["t6"] not in (None, 0) else None for j, f in enumerate(flags)], e_main)
    venue = lambda t: "北海道" if t in ("01", "02") else "小倉" if t == "10" else "その他"  # noqa: E731
    aux["6_venue"] = {v: sub([f if venue(rows[j]["track"]) == v else None for j, f in enumerate(flags)], e_main, 0)
                      for v in ("北海道", "小倉", "その他")}
    out["aux"] = aux
    out["aux_not_implemented"] = ["2 対数損失の差(副指標のモデルは a・b の後)", "5 未出現の馬を除いた版", "7 調教師のブロック", "8 馬のブロック",
                                  "9 最終の版での差"]
    return out


def run_forward(today: date | None = None, load_races=None, load_vday=None, freeze=None, load_log=None) -> dict:
    """判定の本体。パスは呼んだ時の値(FIXED・LEDGER・PERIOD_FILE・TRUNC_FILE・STARTED_FILE・RESULT_FILE・REF_MODEL)を使う。
    load_races(start, last) と load_vday(s, last) と freeze() は、通しのテストで手で作ったデータに差し替えるための口(既定は実データ)。"""
    fx = load_fixed(FIXED, LEDGER, CODE_FILES)
    period = read_period(PERIOD_FILE, LEDGER)
    last = guard_forward(period, today or datetime.now(JST).date(), LEDGER, STARTED_FILE, RESULT_FILE, TRUNC_FILE)
    if sha256_file(REF_MODEL) != fx["ref_model_sha256"]:
        raise StopError("比べる相手のモデルの sha256 が固定の値と違う")
    import h010_jockey_condition as hj
    if sha256_file(hj.P37) != fx["p37_sha256"]:
        raise StopError("phase37 の物差しの sha256 が固定の値と違う")
    if freeze is None:
        import m003_group_compare as mg
        freeze = mg.freeze_mismatches
    bad = freeze()
    if bad:
        raise StopError(f"model_freeze と違うファイルがある(model_v2・A1 の出どころ): {bad}")
    STARTED_FILE.parent.mkdir(parents=True, exist_ok=True)
    STARTED_FILE.write_text(json.dumps({"at": datetime.now(JST).isoformat(timespec="seconds"), "head": _git_head()}), encoding="utf-8")
    if load_races is None:
        def load_races(s0, s1):
            import db_window as dw
            conn = dw.load_window(HIST_FROM, s1)
            try:
                return build_rows(conn, s0, s1)
            finally:
                conn.close()
    if load_vday is None:
        def load_vday(s0, s1):
            tconn = _training_ro()
            try:
                return by_day(tr.load_versions(tconn, s0, s1))
            finally:
                tconn.close()
    races = load_races(period[0], last)
    if any(not (period[0] <= r.date <= last) for r in races):
        raise StopError("行に期間の外のレースがある")
    vday = load_vday(date.fromisoformat(period[0]) - timedelta(days=WINDOWS[fx["window"]][0] + LOOKBACK_DAYS), date.fromisoformat(last))
    from training import stop_diag
    log = [json.loads(x) for x in (tr.daily.BASE / "fetch_log.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()] \
        if load_log is None else load_log()
    run_day = today or datetime.now(JST).date()
    status = stop_diag.slot_status(log, date.fromisoformat(period[0]) - timedelta(days=1), date.fromisoformat(last),
                                   datetime.combine(run_day, datetime.max.time(), tzinfo=JST))
    res = analyse(races, vday, fx, json.loads(REF_MODEL.read_text(encoding="utf-8")), stops=(stop_diag.stop_intervals(status), status))
    res["stop_intervals"] = stop_diag.summary(stop_diag.stop_intervals(status))
    _, truncated = effective_end(period, TRUNC_FILE, LEDGER)
    if truncated and not truncation_ok(res["n_pairs"], fx["expected_pairs"], fx["min_frac"]):
        res["verdict"] = {"result": "判定しない(打ち切りで上下の群の頭数が予定の見込みの 50% に届かない)"}
    res.update({"period": list(period), "last_day": last, "truncated": truncated, "fixed_sha256": sha256_file(FIXED),
                "code_sha256": code_sha(CODE_FILES), "head": _git_head()})
    RESULT_FILE.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return res

def _training_ro():
    """調教の DB を読み取り専用で開く(daily.connect は書き込みのモードで表を作るので使わない)。"""
    import sqlite3
    return sqlite3.connect(f"file:{tr.daily.DB.as_posix()}?mode=ro", uri=True)


def _git_head() -> str:
    import subprocess
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


# ---- 実行(登録の後。実データの読み込みはここだけ)-------------------------------------------------
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--set-period", metavar="YYYY-MM-DD")
    g.add_argument("--truncate", nargs=2, metavar=("YYYY-MM-DD", "REASON"))
    g.add_argument("--forward", action="store_true")
    g.add_argument("--check-builder", action="store_true", help="Dev 2024-10〜12 で build_rows と h010.build の一致を確かめる(登録の前)")
    a = ap.parse_args(argv)
    if a.check_builder:
        res = check_builder()
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0 if res["ok"] else 1
    fx = load_fixed()                              # ほかのコマンドは、固定の値と台帳の印の照合を先に通す
    if a.set_period:
        marks = ledger_marks(LEDGER.read_text(encoding="utf-8"))
        registered = marks.get("h014_t6_registered")
        if not registered:
            raise StopError("oos_ledger に登録の完了の印(h014_t6_registered=YYYY-MM-DD)が無い")
        start = a.set_period
        days = sorted(tr.race_days(tr.RACE_DB, date.fromisoformat(registered) + timedelta(days=1), date.fromisoformat(start)))
        tconn = _training_ro()
        s = date.fromisoformat(start) - timedelta(days=WINDOWS[fx["window"]][0] + LOOKBACK_DAYS)
        vday = by_day(tr.load_versions(tconn, s, date.fromisoformat(start) - timedelta(days=1)))
        tconn.close()
        ok, why = start_condition(vday, fx, start, days, registered)
        if not ok:
            raise StopError(f"開始の条件を満たさない: {why}")
        print(json.dumps(set_period(start, True), ensure_ascii=False))
        return 0
    if a.truncate:
        period = read_period()
        today = datetime.now(JST).date()
        days = sorted(tr.race_days(tr.RACE_DB, date.fromisoformat(period[0]), min(today, date.fromisoformat(period[1]))))
        tconn = _training_ro()
        s = date.fromisoformat(period[0]) - timedelta(days=WINDOWS[fx["window"]][0] + LOOKBACK_DAYS)
        vday = by_day(tr.load_versions(tconn, s, today))
        tconn.close()
        print(json.dumps(record_truncation(a.truncate[0], a.truncate[1], period, last_covered_day(vday, fx, days), today), ensure_ascii=False))
        return 0
    res = run_forward()
    print(json.dumps({"verdict": res["verdict"], "main": res["main"]}, ensure_ascii=False, indent=1, default=float))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except StopError as exc:
        print(f"止めた: {exc}", file=sys.stderr)
        raise SystemExit(2)
