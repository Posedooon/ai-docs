"""phase272 印の重なりの記録(phase105、data/signals)の突き合わせ(設計 reports/phase272_signal_join_design.md v1.4、ユーザーの承認 2026-11-12)。

使い方(uv run python scripts/signal_join.py …):
  counts       いつでも。月ごとの行・レースと、行ごとの印の馬と比べる馬の頭数(中央は未勝利戦の別)。着順・払戻は読まない
  freeze       2027-04-01 以降に 1 回。窓の 6 か月の記録ファイルの sha256 と、レースごとの最後の行の hash を
               reports/phase272_logs/freeze.json に書く(結果は読まない。あれば止まる)
  run <part>   part(a・b・c・d・m)ごとに 1 回。eval_order.py check p105_<part> → 台帳に開始の行(印「phase272 join <part> の開始」と
               freeze.json の sha256 の頭 12 桁を同じ行に)→ コミット → eval_order.py check p105_<part> --run の後

決め(設計 1 章・6.1。数は config/signal_join.json。結果の DB を読む所は scripts/signal_join_db.py だけ):
- 窓 2026-10-25〜2027-03-31(レースの日)。レースごとに記録の最後の行(記録は発走前にしか書かれない)。帯広は外す。
- part: a = 危険な人気馬 P34・障害帰り H075・騎手の傾向 P78・重賞の候補 H066・転入 × シルバーステート H044 / b = 前走逃げ勝ち H003・
  前に行く人気馬で前走も前 H069・H070・「予想で前」(記録の grp = 前。向き −、phase105 設計 2 章)/ c = 当日の内外の偏り H006 /
  d = 印の数(site_signals.count、同じ系統は 1 つ)/ m = 中央の未勝利戦の馬だけで a・b・c・d の中央の行。中央と地方は別の表。
- 行 = 印の種類 × 向き × 市場。+ と − を両方持つ馬は両方の行。主 = 印の馬 − 比べる馬(その行の印の馬が 1 頭以上いるレースの、その行の
  印が付いていない馬)の 3着内率の差(pt)。人気の帯ごとに比べる馬の率を作り、印の馬の帯の分布で重みづける。比べる馬が 0 頭の帯の
  印の馬・人気の無い馬は主から外して数を出す。区間は開催日のまとまりのブートストラップ(10,000 回・seed 0・両側 95%)。
- 副 = 複勝・単勝の回収率(確定の払戻、100 円あたり)、比べる馬との複勝の回収率の差(pt と区間と頭数。主と同じ馬で、人気の帯でそろえる
  = v1.4)、単勝は一番大きい 1 本を除いた値も。
- 中央の未勝利戦(site_unwon.is_maiden。新馬は残る)の馬は a〜d の印の側と比べる側の両方から外して件数だけ(D10)。
- 取消・除外(着順も単勝も無い)は数えない、競走中止は着外。記録の top3(モデルの見込み)は読まない。a・c は grp・prev4 で分けない。
- 読み(3 章): 主の頭数が 100 未満 → 「件数が足りない」/ 区間が印の向きの側だけ → 「向きどおり」/ 逆の側だけ → 「逆向き」/
  0 をまたぐ → 「今回のデータからは差を確認できない」。「確認」「有意」とは書かない。お金の判断(R4)には使わない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import signal_join_db as sdb  # noqa: E402  結果の DB を読む所(D1)
import site_signals as ss  # noqa: E402  印の数え方 count・Signal(呼ぶだけ)
import site_unwon as su  # noqa: E402  未勝利戦の判定 is_maiden(呼ぶだけ)
from keiba_ai.results_rules import is_scratched  # noqa: E402  取消・除外 = 着順も単勝も無い

JST = timezone(timedelta(hours=9))
TOOL_FILES = ("scripts/signal_join.py", "scripts/signal_join_db.py")
CFG_REL = "config/signal_join.json"
MARK = "phase272 join {part} の開始"
PARTS = ("a", "b", "c", "d", "m")
MARKET_JA = {"jra": "中央", "nar": "地方"}
BANEI = "65"
PLUS, MINUS = "+", "−"
# part の振り分け(D3・D12。順番の表と両方で確かめる)
FAMILIES = {"a": {"jra": ("P34", "H075", "P78", "H066"), "nar": ("H044",)},
            "b": {"jra": ("H003", "H069"), "nar": ("H070",)},
            "c": {"jra": ("H006",), "nar": ()}}
EXPECTED = {("jra", "P34"): (MINUS,), ("jra", "H075"): (PLUS,), ("jra", "P78"): (PLUS, MINUS), ("jra", "H066"): (PLUS, MINUS),
            ("nar", "H044"): (MINUS,), ("jra", "H003"): (MINUS,), ("jra", "H069"): (MINUS,), ("nar", "H070"): (MINUS,),
            ("jra", "H006"): (PLUS, MINUS)}  # 出ると決まっている行(ほかの向きが記録に出たら別の行を足す、D4)
GRP_FRONT, GRP_OTHER = "前", ("中", "後")
D_ROWS = (("−1", "− の数 1", MINUS), ("−2+", "− の数 2 以上", MINUS), ("+1+", "+ の数 1 以上", PLUS))
PART_MARKETS = {"a": ("jra", "nar"), "b": ("jra", "nar"), "c": ("jra",), "d": ("jra", "nar"), "m": ("jra",)}
# 前提(D12・6.1。道具の定数。順番の表 p105_<part> の needs とは別に、この道具でも確かめる)
PART_FILES = {"a": ("reports/phase78_logs/stage_b.json", "reports/phase95_logs/evaluated.json"),
              "b": ("reports/h003_logs/forward.json", "reports/h009b_logs/forward.json"),
              "c": (),
              "d": tuple(f"reports/phase272_logs/join_{p}.json" for p in "abc"),
              "m": tuple(f"reports/phase272_logs/join_{p}.json" for p in "abcd") + ("reports/phase160_logs/look.json",
                                                                                    "reports/phase233_logs/look.json")}
PART_H006 = ("c",)
PART_FROM = {"a": "2027-04-01", "c": "2027-04-01"}
H006_FIRST, H006_SECOND = "reports/phase38_logs/forward.json", "reports/phase38_logs/forward2.json"
DETAIL = ("P78", "H066")  # 1 本ずつは頭数と 3着内率だけ(D11)
PLANNED_ROWS = {"a": 7, "b": 5, "c": 2, "d": 6, "m": 14}
NOTES = ["物差しは人気の帯の率(研究方針 14.6 の M-e)。記録に入っているのが人気だけなので M-a・M-c は作れない。この pt は H003 など別の物差しの pt と横に並べない",
         "同じレースの中で比べるので、印の馬が来ない分はほかの馬が来る。差は少し大きめに出る(頭数 10 なら 1 割ほど)",
         "使い道は 4 月・10 月の札の棚卸しの材料。残す・外す・数え方を変えるはユーザーが決め、道具は何も変えない。お金の判断(R4)には使わない。"
         "「確認」「有意」とは書かない",
         "頭数が 100 未満の行は「件数が足りない」(表は出すが読まない)。細かいコードの 1 本ずつは頭数と 3着内率だけ(区間なし・読まない)",
         "比べる馬との複勝の回収率の差は、主と同じ馬(差の頭数 = 主の頭数)で人気の帯でそろえた値なので、印の馬全部の複勝の回収率と"
         "比べる馬の回収率の引き算とは合わない"]
NOTE_B = "b は、H003 の結果ごとの印の扱い(台帳の「読み方の固定」2026-10-27、phase134 G3)が正。この設計は新しい「外す」決まりを足さない"


# ---- 置き場・設定・登録 ------------------------------------------------------------------------------
@dataclass(frozen=True)
class Paths:
    root: Path = ROOT

    @property
    def logs(self) -> Path:
        return self.root / "reports" / "phase272_logs"

    @property
    def cfg(self) -> Path:
        return self.root / CFG_REL

    @property
    def ledger(self) -> Path:
        return self.root / "reports" / "oos_ledger.md"

    @property
    def reg(self) -> Path:
        return self.logs / "registration.json"

    @property
    def freeze(self) -> Path:
        return self.logs / "freeze.json"

    @property
    def signals(self) -> Path:
        return self.root / "data" / "signals"


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def _head(root: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()


def _now() -> datetime:
    return datetime.now(JST)


def load_cfg(paths: Paths) -> dict:
    return json.loads(paths.cfg.read_text(encoding="utf-8"))


def registration_dict(paths: Paths, head: str, at: str) -> dict:
    return {"note": "phase272 印の重なりの記録の突き合わせの登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
            "registered_at": at, "head": head, "modules": {f: sha_file(paths.root / f) for f in TOOL_FILES},
            "fixed_files": {CFG_REL: sha_file(paths.root / CFG_REL)}}


def write_registration(paths: Paths = Paths(), now=_now) -> dict:
    """道具のコミットの後に 1 回(設計 D12)。未コミットの変更があれば止まる。"""
    if paths.reg.exists():
        raise SystemExit(f"{paths.reg.name} があるので止める(登録は 1 回)")
    rels = TOOL_FILES + (CFG_REL,)
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *rels], cwd=paths.root, capture_output=True, text=True).stdout.strip()
    if dirty:
        raise SystemExit(f"未コミットの変更がある: {dirty}")
    reg = registration_dict(paths, _head(paths.root), now().isoformat(timespec="seconds"))
    paths.logs.mkdir(parents=True, exist_ok=True)
    paths.reg.write_text(json.dumps(reg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return reg


def reg_problems(paths: Paths) -> list[str]:
    if not paths.reg.is_file():
        return ["登録 registration.json が無い"]
    reg = json.loads(paths.reg.read_text(encoding="utf-8"))
    pins = {**(reg.get("modules") or {}), **(reg.get("fixed_files") or {})}
    bad = [f"登録と違う: {rel}" for rel, h in sorted(pins.items()) if sha_file(paths.root / rel) != h]
    return bad + [f"登録に無い: {rel}" for rel in TOOL_FILES + (CFG_REL,) if rel not in pins]


# ---- 記録(発走前の印の重なり) ----------------------------------------------------------------------------
def months(window) -> list[str]:
    y, m = int(window[0][:4]), int(window[0][5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= window[1][:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def record_files(paths: Paths, window) -> list[Path]:
    return [paths.signals / f"{m}.jsonl" for m in months(window)]


def load_last(paths: Paths, window, upto: str | None = None) -> tuple[dict, dict]:
    """(kind, race_id) → 窓(と upto)の中のレースの記録の最後の行。kind は jra・nar だけ。stats = 行の数など(件数だけ)。"""
    last: dict = {}
    st = {"lines": 0, "bad_lines": 0, "other_kinds": 0, "lines_built_after_post": 0, "lines_by_month": {}}
    hi = min(window[1], upto) if upto else window[1]
    for p in record_files(paths, window):
        if not p.is_file():
            continue
        with p.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    st["bad_lines"] += 1
                    continue
                if x.get("kind") not in MARKET_JA:
                    st["other_kinds"] += 1
                    continue
                d = str(x.get("date") or "")
                if not (window[0] <= d <= hi):
                    continue
                st["lines"] += 1
                st["lines_by_month"][d[:7]] = st["lines_by_month"].get(d[:7], 0) + 1
                if x.get("built_at") and x.get("post_time") and str(x["built_at"]) >= str(x["post_time"]):
                    st["lines_built_after_post"] += 1
                last[(x["kind"], x["race_id"])] = x
    return last, st


def by_market(last: dict, markets) -> dict[str, list[dict]]:
    """市場ごとのレースの最後の行(帯広は外す)。"""
    return {mk: [x for (k, rid), x in sorted(last.items()) if k == mk and not (mk == "nar" and rid[4:6] == BANEI)] for mk in markets}


def horse_rows(rec: dict) -> list[dict]:
    """記録の 1 レースの馬(人気・予想の位置・印)。記録の top3(モデルの見込み)は読まない(D8)。"""
    out = []
    for h in (rec.get("horses") or {}).values():
        sigs = h.get("signals") or []
        plus, minus = ss.count([ss.Signal(s.get("code"), s.get("label"), s.get("sign"), s.get("family")) for s in sigs])
        num = h.get("num")
        out.append({"rid": rec["race_id"], "date": rec["date"], "num": int(num) if num is not None else None, "pop": h.get("pop"),
                    "grp": h.get("grp"), "fams": {(str(s.get("code") or "").split(":")[0], s.get("sign")) for s in sigs},
                    "codes": {(str(s.get("code") or ""), s.get("sign")) for s in sigs}, "plus": plus, "minus": minus})
    return out


# ---- 行の決まり -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Row:
    part: str    # 行の元の part(a・b・c・d。m の行もこの元を持つ)
    market: str  # jra / nar
    kind: str    # fam = 印の系統の向き / grp = 予想で前 / d = 印の数
    key: str
    sign: str

    @property
    def name(self) -> str:
        if self.kind == "fam":
            return f"{self.key} {self.sign}"
        if self.kind == "grp":
            return f"予想で前 {self.sign}"
        return dict((k, n) for k, n, _s in D_ROWS)[self.key]


def is_sig(row: Row, h: dict) -> bool:
    if row.kind == "fam":
        return (row.key, row.sign) in h["fams"]
    if row.kind == "grp":
        return h["grp"] == GRP_FRONT
    return {"−1": h["minus"] == 1, "−2+": h["minus"] >= 2, "+1+": h["plus"] >= 1}[row.key]


def is_comp(row: Row, h: dict) -> bool:
    """比べる側に入れる馬(その行の印が付いていない馬。予想で前は grp が 中・後、印の数は − の数 0 か + の数 0)。"""
    if row.kind == "fam":
        return (row.key, row.sign) not in h["fams"]
    if row.kind == "grp":
        return h["grp"] in GRP_OTHER
    return h["minus"] == 0 if row.sign == MINUS else h["plus"] == 0


def rows_for(part: str, horses: dict[str, list[dict]]) -> list[Row]:
    """part の行(決まっている行 + 記録に出たほかの向きの行)。m は中央の a・b・c・d の行。"""
    base = ("a", "b", "c", "d") if part == "m" else (part,)
    out: list[Row] = []
    for bp in base:
        for mk in (("jra",) if part == "m" else PART_MARKETS[bp]):
            if bp == "d":
                out += [Row("d", mk, "d", k, s) for k, _n, s in D_ROWS]
                continue
            for fam in FAMILIES[bp][mk]:
                signs = list(EXPECTED.get((mk, fam), ()))
                seen = {s for h in horses.get(mk, []) for f, s in h["fams"] if f == fam}
                signs += [s for s in (PLUS, MINUS) if s in seen and s not in signs]
                out += [Row(bp, mk, "fam", fam, s) for s in signs]
            if bp == "b":
                out.append(Row("b", mk, "grp", GRP_FRONT, MINUS))
    return out


def unknown_codes(horses: dict[str, list[dict]]) -> dict:
    known = {f for p in FAMILIES.values() for fams in p.values() for f in fams}
    c = Counter(f"{MARKET_JA[mk]}:{f} {s}" for mk, hs in horses.items() for h in hs for f, s in h["fams"] if f not in known)
    return dict(sorted(c.items()))


# ---- 量 -----------------------------------------------------------------------------------------------------
def band_of(pop, bands) -> int | None:
    if pop is None:
        return None
    for i, (lo, hi) in enumerate(bands):
        if lo <= int(pop) <= hi:
            return i
    return None


def _ci(v: np.ndarray, level: float) -> list[float | None]:
    v = v[np.isfinite(v)]
    a = (100.0 - level) / 2
    return [round(float(x), 2) for x in np.percentile(v, [a, 100.0 - a])] if v.size else [None, None]


def reading(n_main: int, ci: list, sign: str, min_n: int) -> str:
    if n_main < min_n or ci[0] is None:
        return "件数が足りない"
    lo, hi = ci
    if (sign == PLUS and lo > 0) or (sign == MINUS and hi < 0):
        return "向きどおり"
    if (sign == PLUS and hi < 0) or (sign == MINUS and lo > 0):
        return "逆向き"
    return "今回のデータからは差を確認できない"


def row_table(row: Row, horses: list[dict], maiden: list[dict], cfg: dict) -> dict:
    """1 行の表(設計 2 章の 1 行)。horses = 使う馬(結果つき)、maiden = 未勝利戦で外した馬(件数だけ)。"""
    bands = [tuple(b) for b in cfg["pop_bands"]]
    sig = [h for h in horses if is_sig(row, h)]
    rids = {h["rid"] for h in sig}
    comp = [h for h in horses if h["rid"] in rids and not is_sig(row, h) and is_comp(row, h)]
    n = len(sig)
    out: dict = {"row": row.name, "market": MARKET_JA[row.market], "sign": row.sign, "horses": n, "races": len(rids),
                 "days": len({h["date"] for h in sig}), "comparison_horses": len(comp)}
    if row.kind == "grp":
        out["no_grp"] = sum(1 for h in horses if h["rid"] in rids and h["grp"] not in (GRP_FRONT,) + GRP_OTHER)
    if maiden:
        ms = [h for h in maiden if is_sig(row, h)]
        mr = {h["rid"] for h in ms}
        out["maiden_excluded"] = {"signal": len(ms), "comparison": sum(1 for h in maiden if h["rid"] in mr and not is_sig(row, h) and is_comp(row, h))}
    if not n:
        return {**out, "main": {"pt": None, "ci95": [None, None], "horses": 0}, "reading": "件数が足りない"}
    days = sorted({h["date"] for h in sig + comp})
    idx = {d: i for i, d in enumerate(days)}
    k, B = len(days), len(bands)
    C = np.random.default_rng(int(cfg["seed"])).multinomial(k, np.full(k, 1.0 / k), size=int(cfg["n_boot"])).astype(float)
    ns, ts, nc, tc, ps, pc = (np.zeros((B, k)) for _ in range(6))
    for h in sig:
        b = band_of(h["pop"], bands)
        if b is not None:
            ns[b, idx[h["date"]]] += 1
            ts[b, idx[h["date"]]] += h["t3"]
            ps[b, idx[h["date"]]] += h["pp"]
    for h in comp:
        b = band_of(h["pop"], bands)
        if b is not None:
            nc[b, idx[h["date"]]] += 1
            tc[b, idx[h["date"]]] += h["t3"]
            pc[b, idx[h["date"]]] += h["pp"]

    def est(W: np.ndarray) -> np.ndarray:
        """帯ごとの (印の 3着内 − 印の数 × 比べる馬の率) の合計 ÷ 印の数(比べる馬が 0 の帯は外す)× 100。"""
        NS, TS, NC, TC = W @ ns.T, W @ ts.T, W @ nc.T, W @ tc.T
        ok = NC > 0
        rate = np.where(ok, TC / np.where(ok, NC, 1.0), 0.0)
        num, den = np.where(ok, TS - NS * rate, 0.0).sum(axis=1), np.where(ok, NS, 0.0).sum(axis=1)
        return np.where(den > 0, 100.0 * num / np.where(den > 0, den, 1.0), np.nan)

    def est_place(W: np.ndarray) -> np.ndarray:
        """副の複勝の回収率の差(v1.4。est と同じ形で、点と区間をここから出す): 帯ごとの (印の複勝の払戻の和 − 印の数 × 比べる馬の帯の
        平均の払戻) の合計 ÷ 印の数(比べる馬が 0 の帯は外す。払戻は 100 円あたりなので ×100 はしない)。"""
        NS, PS, NC, PC = W @ ns.T, W @ ps.T, W @ nc.T, W @ pc.T
        ok = NC > 0
        mean = np.where(ok, PC / np.where(ok, NC, 1.0), 0.0)
        num, den = np.where(ok, PS - NS * mean, 0.0).sum(axis=1), np.where(ok, NS, 0.0).sum(axis=1)
        return np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)

    one = np.ones((1, k))
    pt = float(est(one)[0])
    no_comp_bands = nc.sum(axis=1) == 0
    n_main = int(ns[~no_comp_bands].sum())
    ci = _ci(est(C), float(cfg["level"]))
    ppt = float(est_place(one)[0])
    wps = [h["wp"] for h in sig]
    roi_s = sum(h["pp"] for h in sig) / n
    out.update({
        "win_rate": round(100.0 * sum(h["win"] for h in sig) / n, 2), "top3_rate": round(100.0 * sum(h["t3"] for h in sig) / n, 2),
        "main": {"pt": round(pt, 2) if np.isfinite(pt) else None, "ci95": ci, "horses": n_main},
        "reading": reading(n_main, ci, row.sign, int(cfg["min_horses"])),
        "place_roi": round(roi_s, 1), "win_roi": round(sum(wps) / n, 1),
        "win_roi_without_top": round((sum(wps) - max(wps)) / n, 1),
        "place_roi_diff": {"pt": round(ppt, 1) if np.isfinite(ppt) else None, "ci95": _ci(est_place(C), 95.0), "horses": n_main},
        "main_excluded": {"no_pop": sum(1 for h in sig if band_of(h["pop"], bands) is None), "no_comparison": int(ns[no_comp_bands].sum())},
        "comparison_no_pop": sum(1 for h in comp if band_of(h["pop"], bands) is None)})
    if row.kind == "fam" and row.key in DETAIL:
        det = Counter(c for h in sig for c, s in h["codes"] if s == row.sign and c.split(":")[0] == row.key)
        out["detail_codes"] = {c: {"horses": m, "top3_rate": round(100.0 * sum(h["t3"] for h in sig if (c, row.sign) in h["codes"]) / m, 2)}
                               for c, m in sorted(det.items())}
    return out


def attach(recs: list[dict], res: dict, maiden: dict, market: str, part: str) -> tuple[list, list, dict]:
    """(使う馬, 未勝利戦で外した馬, 外した数)。結果の値を馬に付ける(取消・除外は数えない、中止は着外)。"""
    use, mai, ex = [], [], Counter()
    for rec in recs:
        rid = rec["race_id"]
        r = res.get(rid)
        if not r or not r["fin"] or all(f is None for f, _o in r["fin"].values()):
            ex["races_without_results"] += 1
            continue
        mf = maiden.get(rid) if market == "jra" else False
        if mf is None:
            ex["races_without_conditions"] += 1  # 未勝利戦か分からない中央のレースは、どの part にも入れない
            continue
        if part == "m" and not mf:
            continue
        for h in horse_rows(rec):
            if h["num"] is None or h["num"] not in r["fin"]:
                ex["horses_not_in_results"] += 1
                continue
            f, o = r["fin"][h["num"]]
            if is_scratched(f, o):
                ex["horses_scratched"] += 1
                continue
            fi = int(f) if f is not None else None
            fin = fi if fi is not None and fi >= 1 else None
            h.update(t3=fin is not None and fin <= 3, win=fin == 1,
                     wp=float(r["pay"].get(("単勝", h["num"]), 0)) if fin == 1 else 0.0,
                     pp=float(r["pay"].get(("複勝", h["num"]), 0)) if fin is not None and fin <= 3 else 0.0)
            (mai if (mf and part != "m") else use).append(h)
        ex["races_used"] += 1
    return use, mai, dict(ex)


def maiden_map(paths: Paths, recs: list[dict]) -> dict[str, bool | None]:
    """中央の race_id → 未勝利戦か(site_unwon.is_maiden。races に行が無ければ None = 分からない)。"""
    meta = sdb.race_meta(paths.root, "jra", [r["race_id"] for r in recs])
    return {r["race_id"]: (su.is_maiden(meta[r["race_id"]]["conditions"], meta[r["race_id"]]["race_name"], meta[r["race_id"]]["surface"])
                           if r["race_id"] in meta else None) for r in recs}


# ---- 前提・開始の行 -----------------------------------------------------------------------------------------
def h006_closed(root: Path) -> bool:
    """H006 の終わり(順番の表と同じ: 1 回目の判定の語が「合格」「逆向き」で始まる、または 2 回目の出力がある)。語そのものは出さない。"""
    import eval_order as eo
    return eo._h006_word_state(root / H006_FIRST) == "closed" or (root / H006_SECOND).is_file()


def table_problems(paths: Paths, part: str, today: _date) -> list[str]:
    """順番の表(phase271)の p105_<part> の前提。台帳の印は start_line で別に確かめる。"""
    try:
        import eval_order as eo
        res = eo.check(f"p105_{part}", root=paths.root, today=today)
    except Exception as exc:  # noqa: BLE001  表が読めなければ止まる側
        return [f"順番の表が読めない: {type(exc).__name__}: {exc}"]
    if res.get("error"):
        return [res["error"]]
    return [f"{x['need']}({x['text']})" for x in res["needs"] if not x["ok"]]


def own_problems(paths: Paths, part: str, today: _date) -> list[str]:
    """道具の定数の前提(D12・6.1)。順番の表を直しても、ここは変わらない。"""
    out = []
    if part in PART_FROM and today.isoformat() < PART_FROM[part]:
        out.append(f"早くても {PART_FROM[part]}")
    out += [f"先に {rel}" for rel in PART_FILES[part] if not (paths.root / rel).is_file()]
    if part in PART_H006 and not h006_closed(paths.root):
        out.append("H006 の終わりの前")
    return out


def start_line(ledger: str, mark: str, sha_head: str) -> str | None:
    """台帳の開始の行(印と freeze の sha256 の頭 12 桁が同じ行に 1 行だけ)。問題があればその文。"""
    hits = [ln for ln in ledger.splitlines() if mark in ln]
    if len(hits) != 1:
        return f"台帳に「{mark}」の行が {len(hits)} 行(1 行のはず)"
    if sha_head not in hits[0]:
        return "開始の行に freeze の sha256 の頭 12 桁が無い"
    return None


def freeze_problems(paths: Paths, cfg: dict) -> tuple[dict | None, list[str]]:
    if not paths.freeze.is_file():
        return None, ["freeze.json が無い(先に freeze)"]
    fz = json.loads(paths.freeze.read_text(encoding="utf-8"))
    bad = [f"記録のファイルが freeze と違う: {rel}" for rel, h in sorted(fz["files"].items()) if sha_file(paths.root / rel) != h]
    last, _ = load_last(paths, cfg["window"])
    if {f"{k}|{rid}": x.get("hash") for (k, rid), x in last.items()} != fz["races"]:
        bad.append("レースごとの最後の行が freeze と違う")
    return fz, bad


def missing_check(paths: Paths, cfg: dict, recs: dict[str, list[dict]]) -> tuple[dict, list[str]]:
    """記録のレースのうち結果と払戻の行が無いレース(行の有無だけ、市場ごと)。上限を越えたら止める文。"""
    cancelled = set(cfg.get("cancelled_races") or [])
    stats, bad = {}, []
    for mk, rs in recs.items():
        rids = [r["race_id"] for r in rs if r["race_id"] not in cancelled]
        have = sdb.result_rows(paths.root, mk, rids) if rids else {}
        miss = [r for r in rs if r["race_id"] in have and not have[r["race_id"]]]
        share = len(miss) / len(rids) if rids else 0.0
        by_day = dict(sorted(Counter(r["date"] for r in miss).items()))
        stats[mk] = {"races": len(rids), "missing": len(miss), "share": share, "by_day": by_day,
                     "cancelled_in_config": sum(1 for r in rs if r["race_id"] in cancelled)}
        if share > float(cfg["missing_cap"]):
            bad.append(f"{MARKET_JA[mk]}: 記録のレース {len(rids)} のうち結果と払戻の行が無いレースが {len(miss)}({share:.1%}、上限 "
                       f"{float(cfg['missing_cap']):.0%})。日ごと: " + "、".join(f"{d} {n}" for d, n in by_day.items()))
    return stats, bad


# ---- モード ---------------------------------------------------------------------------------------------------
def counts(paths: Paths = Paths(), today: _date | None = None, write: bool = True) -> dict:
    """件数だけ(着順・払戻は読まない。取消はまだ分からないので数えたまま)。"""
    cfg = load_cfg(paths)
    today = today or _now().date()
    upto = min(cfg["window"][1], (today - timedelta(days=1)).isoformat())
    last, st = load_last(paths, cfg["window"], upto)
    recs = by_market(last, ("jra", "nar"))
    mm = maiden_map(paths, recs["jra"]) if recs["jra"] and (paths.root / sdb.DBS["jra"]).is_file() else {}
    horses = {mk: [h for rec in rs for h in horse_rows(rec)] for mk, rs in recs.items()}
    split = {"jra": {"未勝利": [], "それ以外": [], "不明": []}}
    for h in horses["jra"]:
        split["jra"]["未勝利" if mm.get(h["rid"]) else ("不明" if mm.get(h["rid"]) is None else "それ以外")].append(h)
    tables = {}
    for part in PARTS:
        rows = []
        for row in rows_for(part, {"jra": split["jra"]["未勝利"]} if part == "m" else horses):
            groups = ({"未勝利": split["jra"]["未勝利"]} if part == "m" else split["jra"]) if row.market == "jra" else {"全部": horses["nar"]}
            cnt = {}
            for g, hs in groups.items():
                sig = [h for h in hs if is_sig(row, h)]
                rids = {h["rid"] for h in sig}
                cnt[g] = {"signal": len(sig), "comparison": sum(1 for h in hs if h["rid"] in rids and not is_sig(row, h) and is_comp(row, h))}
            rows.append({"row": row.name, "market": MARKET_JA[row.market], "counts": cnt})
        tables[part] = rows
    races_by_month = Counter(r["date"][:7] for rs in recs.values() for r in rs)
    out = {"made_at": _now().isoformat(timespec="seconds"), "period": [cfg["window"][0], upto],
           "lines_by_month": dict(sorted(st["lines_by_month"].items())), "races_by_month": dict(sorted(races_by_month.items())),
           "races": {mk: len(rs) for mk, rs in recs.items()}, "jra_conditions_missing": sum(1 for v in mm.values() if v is None),
           "stats": {k: v for k, v in st.items() if k != "lines_by_month"}, "unknown_codes": unknown_codes(horses), "tables": tables,
           "note": "件数だけ(着順・払戻は読まない。取消・除外はまだ外していない)。中央の未勝利戦は site_unwon.is_maiden(races に行が無いレースは不明)"}
    if write:
        paths.logs.mkdir(parents=True, exist_ok=True)
        (paths.logs / f"counts_{today:%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def freeze(paths: Paths = Paths(), today: _date | None = None, now=_now) -> dict:
    cfg = load_cfg(paths)
    today = today or now().date()
    if today.isoformat() < cfg["freeze_from"]:
        raise SystemExit(f"freeze は {cfg['freeze_from']} 以降")
    if paths.freeze.exists():
        raise SystemExit("freeze.json がすでにある(freeze は 1 回)")
    bad = reg_problems(paths)
    if bad:
        raise SystemExit("登録の対象が変わっている: " + "; ".join(bad))
    files = record_files(paths, cfg["window"])
    miss = [p.relative_to(paths.root).as_posix() for p in files if not p.is_file()]
    if miss:
        raise SystemExit(f"窓の記録のファイルが無い: {miss}")
    last, st = load_last(paths, cfg["window"])
    fz = {"made_at": now().isoformat(timespec="seconds"), "head": _head(paths.root), "window": cfg["window"],
          "files": {p.relative_to(paths.root).as_posix(): sha_file(p) for p in files},
          "races": {f"{k}|{rid}": x.get("hash") for (k, rid), x in sorted(last.items())},
          "counts": {"jra": sum(1 for k, _r in last if k == "jra"), "nar": sum(1 for k, _r in last if k == "nar"), "lines": st["lines"]},
          "stats": st, "registration_sha256": sha_file(paths.reg),
          "note": "窓の記録のファイルとレースごとの最後の行の hash(結果は読んでいない)。run はこれと今の記録が同じときだけ動く"}
    paths.logs.mkdir(parents=True, exist_ok=True)
    paths.freeze.write_text(json.dumps(fz, ensure_ascii=False, indent=1), encoding="utf-8")
    return fz


def tables(part: str, recs: dict[str, list[dict]], res: dict[str, dict], maiden: dict, cfg: dict) -> tuple[dict, dict, list[Row]]:
    """part の表(市場ごと)と外した数。"""
    use, mai, ex = {}, {}, {}
    for mk, rs in recs.items():
        use[mk], mai[mk], ex[mk] = attach(rs, res.get(mk, {}), maiden, mk, part)
    rows = rows_for(part, use)
    out: dict[str, list] = {}
    for row in rows:
        out.setdefault(MARKET_JA[row.market], []).append(row_table(row, use.get(row.market, []), mai.get(row.market) or [], cfg))
    return out, ex, rows


def run(part: str, paths: Paths = Paths(), today: _date | None = None, now=_now) -> dict:
    """1 回だけ。成績の値を読む前に止まる: 出力か開始のファイルあり・登録や freeze の sha 違い・開始の行に sha なし・前提が NG・結果の欠け 1% 超。"""
    if part not in PARTS:
        raise SystemExit(f"part は {PARTS} のどれか")
    cfg = load_cfg(paths)
    today = today or now().date()
    out_p, st_p = paths.logs / f"join_{part}.json", paths.logs / f"join_{part}.started.json"
    if out_p.exists() or st_p.exists():
        raise SystemExit(f"run {part} はすでに始めている(1 回。やり直すならユーザーの承認と台帳の行)")
    bad = reg_problems(paths)
    if bad:
        raise SystemExit("登録の対象が変わっている: " + "; ".join(bad))
    fz, badf = freeze_problems(paths, cfg)
    if badf:
        raise SystemExit("; ".join(badf))
    pre = table_problems(paths, part, today) + own_problems(paths, part, today)
    if pre:
        raise SystemExit("前提が NG: " + "; ".join(pre))
    fz_sha = sha_file(paths.freeze)
    why = start_line(paths.ledger.read_text(encoding="utf-8") if paths.ledger.is_file() else "", MARK.format(part=part), fz_sha[:12])
    if why:
        raise SystemExit(why)
    last, st = load_last(paths, cfg["window"])
    recs = by_market(last, PART_MARKETS[part])
    cancelled = set(cfg.get("cancelled_races") or [])
    miss, badm = missing_check(paths, cfg, recs)
    if badm:
        raise SystemExit("結果の取り込みを待つか、中止のレースとして設定に書くか(台帳に 1 行)をユーザーが決める: " + "; ".join(badm))
    recs = {mk: [r for r in rs if r["race_id"] not in cancelled] for mk, rs in recs.items()}
    maiden = maiden_map(paths, recs["jra"]) if "jra" in recs else {}
    paths.logs.mkdir(parents=True, exist_ok=True)
    st_p.write_text(json.dumps({"at": now().isoformat(timespec="seconds"), "head": _head(paths.root), "part": part,
                                "freeze_sha256": fz_sha}, ensure_ascii=False), encoding="utf-8")  # 成績の値を読む直前(読んだ後に落ちても 1 回)
    res = {mk: sdb.results(paths.root, mk, [r["race_id"] for r in rs]) for mk, rs in recs.items()}
    tbl, ex, rows = tables(part, recs, res, maiden, cfg)
    before = {}
    for p in PARTS:
        f = paths.logs / f"join_{p}.json"
        if p != part and f.is_file():
            before[p] = json.loads(f.read_text(encoding="utf-8")).get("n_rows")
    horses = {mk: [h for rec in rs for h in horse_rows(rec)] for mk, rs in recs.items()}
    out = {"part": part, "made_at": now().isoformat(timespec="seconds"), "head": _head(paths.root),
           "registration": {"path": paths.reg.relative_to(paths.root).as_posix(), "sha256": sha_file(paths.reg)},
           "freeze": {"sha256": fz_sha, "races": fz["counts"]}, "db": {mk: sdb.db_info(paths.root, mk) for mk in recs},
           "window": cfg["window"], "level": cfg["level"], "min_horses": cfg["min_horses"], "cancelled_races": sorted(cancelled),
           "missing_results": miss, "excluded": ex, "maiden_races": sum(1 for v in maiden.values() if v), "tables": tbl,
           "n_rows": len(rows), "rows_seen_in_window": {"this_part": len(rows), "before": before, "planned": PLANNED_ROWS},
           "unknown_codes": unknown_codes(horses), "notes": NOTES + ([NOTE_B] if part == "b" else [])}
    out_p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 画面 ----------------------------------------------------------------------------------------------------
def _fmt_counts(o: dict) -> str:
    lines = [f"phase272 counts {o['period'][0]}〜{o['period'][1]}: レース 中央 {o['races']['jra']}・地方 {o['races']['nar']}"
             f"(中央で条件の分からないレース {o['jra_conditions_missing']})",
             "  月ごとの記録の行: " + "、".join(f"{m} {n}" for m, n in o["lines_by_month"].items()),
             "  月ごとのレース: " + "、".join(f"{m} {n}" for m, n in o["races_by_month"].items())]
    for part, rows in o["tables"].items():
        lines.append(f"  part {part}:")
        for r in rows:
            lines.append(f"    {r['market']} {r['row']}: " + " / ".join(f"{g} 印 {c['signal']}・比べる {c['comparison']}" for g, c in r["counts"].items()))
    if o["unknown_codes"]:
        lines.append("  ※ どの part にも入らない印: " + "、".join(f"{k} {v}" for k, v in o["unknown_codes"].items()))
    if o["stats"]["lines_built_after_post"]:
        lines.append(f"  ※ 発走の後に作った行が {o['stats']['lines_built_after_post']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("counts", "freeze", "run"))
    ap.add_argument("part", nargs="?")
    a = ap.parse_args(argv)
    if a.mode == "counts":
        print(_fmt_counts(counts()))
    elif a.mode == "freeze":
        fz = freeze()
        print(json.dumps(fz["counts"], ensure_ascii=False))
        print(f"freeze.json sha256 {sha_file(Paths().freeze)[:12]}…(台帳の開始の行にこの頭 12 桁を書く)")
    else:
        if not a.part:
            raise SystemExit("run には part(a・b・c・d・m)が要る")
        out = run(a.part)
        for mkt, rows in out["tables"].items():
            for r in rows:
                print(f"{mkt} {r['row']}: 頭数 {r['horses']}・主 {r['main']['pt']} {r['main']['ci95']} → {r['reading']}")
        print(f"同じ窓で見た行の数: この part {out['n_rows']}、前の part {out['rows_seen_in_window']['before']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
