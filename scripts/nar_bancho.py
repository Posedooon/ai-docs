"""番長(その場のそのランクでだけ好走する馬、地方)の今の状態を作る・前向きに数える(phase302。定義は phase300 と同じ)。

設計 reports/phase302_bancho_tag_design.md。表示だけ(予想の確率・判定・買い目・記録には使わない)。
- 番長 = ある日の時点で、その日より前の走だけで決める。内(その場 × そのランク)で 5 走以上・3 着内 6 割以上、
  外(それ以外の全部の走)で 3 走以上・3 着内 2 割以下。帯広(65)は除く。
  走 = 馬の id があり、単勝オッズ > 0 か着順がある行(同じレース・同じ馬は 1 走)。好走 = 3 着内。
- ランクは条件の欄の組の文字から読む(1 つのランクだけのレースがマス。年齢限定・混合・OP・重賞はマスにならず外の走)。
  読み方は reports/phase300_logs/bancho.py と同じ(テストで一致を確かめる。調べの道具は import しない)。
- build: keiba_nar.db の全部の走(2023-10-01〜)から data/bancho/state.json を作る。取り置き 2026-07〜09 と前向きの期間の走も
  「馬の過去の成績」として読む(ユーザー 11/16「する」)。結果の集計はしない。
  state = 馬ごとの「その走の日の後の番長のマスと成績」の並び(札はレースの日より前の最後の並びを引く)と、今の番長の一覧。
- counts / report: 札の前向きの数え。前の走は札を決めるためだけに読み、結果の集計は start(config/nar_bancho.json)以降の
  レースだけ。counts = 件数だけ。report = 番長・内が 300 走で中間・600 走で最後(それぞれ 1 回)。量 = 3着内の 実際 − 見込み
  (市場は reports/phase300_logs/bancho.json の推定値で固定、ダートだけ = 調べと同じ)、馬ごとのブロックの 95%。
使い方: uv run python scripts/nar_bancho.py build | status | counts | report
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date as _date, datetime, timedelta
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAR_DB = ROOT / "keiba_nar.db"
STATE = ROOT / "data" / "bancho" / "state.json"
CONFIG = ROOT / "config" / "nar_bancho.json"
MARKET = ROOT / "reports" / "phase300_logs" / "bancho.json"
OUT_DIR = ROOT / "reports" / "phase302_logs"
VERSION = 1
N_IN, P_IN, N_OUT, P_OUT = 5, Fraction(3, 5), 3, Fraction(1, 5)  # phase300 の主の決め
EXCL_TRACK = "65"  # 帯広
FLOOR = "2026-11-17"  # 前向きの結果の集計はこれより前を読まない(札を出す前の日は数えない)
IDLE_DAYS = 180  # 最後に走った日がこれより前なら「しばらく出ていない」
MID, FINAL = 300, 600
N_BOOT = 10_000

NAR_NAME = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
            "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}
DISTRICT = {"35": "岩手", "36": "岩手", "50": "兵庫", "51": "兵庫", "42": "南関東", "43": "南関東", "44": "南関東", "45": "南関東"}
COND_RE = re.compile(r"(\S+)\s+\d+日目\s+(\S+)\s+(?:(.+?)\s+)?\d+頭")
OP_TOKENS = {"一般", "3上", "4上", "オー", "3歳以上", "4歳以上", "3歳上"}
YOUNG_KIND = ("サラ系２歳", "サラ系３歳")
YOUNG_RE = re.compile(r"[234]歳(?!以上|上)")
CLS_RE = re.compile(r"[ABC][1-4]?")
SINGLE_RE = re.compile(r"[ABC][1-4]?(?:[一二三四五六七八九十]+|\d{1,2})?(?:特別)?")
SAME_LETTER_RE = re.compile(r"([ABC])\1+")
OPEN_KEY = (-1, 0)
R_IN, R_UP, R_DOWN, R_SIB_SAME, R_SIB_ELSE, R_FAR, R_OTHER = -1, 0, 1, 2, 3, 4, 5


# ---- ランクの読み方(phase300 と同じ) ----------------------------------------------------------
@dataclass(frozen=True)
class Cls:
    kind: str  # single(1 つのランク)/ young(年齢限定)/ mixed(混合)/ open(OP・重賞)/ other / unread
    label: str
    rank: str | None = None
    top: tuple | None = None  # 一番上のランクの順位(小さいほど上)
    bottom: tuple | None = None


def rkey(rank: str) -> tuple[int, int]:
    return "ABC".index(rank[0]), int(rank[1]) if len(rank) > 1 else 0


def parse_rank(conditions: str | None) -> tuple[str | None, Cls]:
    """(場の名前, レースのランクの種類)。条件の欄を読めなければ (None, unread)。"""
    m = COND_RE.search(conditions or "")
    if not m:
        return None, Cls("unread", "読めない")
    place, kind, tok = m.group(1), m.group(2), (m.group(3) or "").strip()
    if kind in YOUNG_KIND or YOUNG_RE.search(tok):
        return place, Cls("young", "年齢限定")
    if not tok or "重賞" in tok or "交流" in tok or tok in OP_TOKENS:
        return place, Cls("open", "OP・重賞", top=OPEN_KEY, bottom=OPEN_KEY)
    found = CLS_RE.findall(tok)
    if not found:
        return place, Cls("other", tok)
    keys = sorted({rkey(x) for x in found})
    if "以下" in tok or "級" in tok or len(keys) > 1:
        return place, Cls("mixed", tok, top=keys[0], bottom=keys[-1])
    if SINGLE_RE.fullmatch(tok) or SAME_LETTER_RE.fullmatch(tok):
        return place, Cls("single", found[0], rank=found[0], top=keys[0], bottom=keys[0])
    return place, Cls("other", tok)


def relation(cell: tuple[str, str], tc: str, cls: Cls) -> int:
    """番長のマス(場, ランク)から見た、あるレースの位置。"""
    v, r = cell
    if tc == v:
        if cls.kind == "single" and cls.rank == r:
            return R_IN
        if cls.kind in ("single", "mixed", "open"):
            return R_UP if cls.top < rkey(r) else R_DOWN
        return R_OTHER
    if DISTRICT.get(tc) is not None and DISTRICT.get(tc) == DISTRICT.get(v):
        return R_SIB_SAME if (cls.kind == "single" and cls.rank == r) else R_SIB_ELSE
    return R_FAR


# ---- 走と番長 ------------------------------------------------------------------------------------
@dataclass
class Run:
    date: str
    rid: str
    hid: str
    tc: str
    cls: Cls
    dist: int
    top3: bool
    win: bool
    fin: int | None
    jkey: str
    jname: str
    name: str
    sex_age: str


class CellStat:
    __slots__ = ("n", "k", "w", "dist", "jock", "last_date")

    def __init__(self) -> None:
        self.n = self.k = self.w = 0
        self.dist: dict = {}
        self.jock: dict = {}
        self.last_date = ""

    def add(self, run: Run) -> None:
        self.n += 1
        self.k += run.top3
        self.w += run.win
        d = self.dist.setdefault(run.dist, [0, 0])
        d[0] += 1
        d[1] += run.top3
        j = self.jock.setdefault(run.jkey, [0, 0, run.jname])
        j[0] += 1
        j[1] += run.top3
        j[2] = run.jname or j[2]
        self.last_date = run.date

    def best_dist(self) -> tuple[int, int, int]:
        d, (n, k) = max(self.dist.items(), key=lambda kv: (kv[1][1], kv[1][0], -kv[0]))
        return d, n, k

    def best_jockey(self) -> tuple[str, int, int]:
        _key, (n, k, name) = min(self.jock.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[1][2] or "", kv[0]))
        return name, n, k


def is_bancho(s: CellStat, N: int, K: int) -> bool:
    n_out, k_out = N - s.n, K - s.k
    return (s.n >= N_IN and s.k * P_IN.denominator >= P_IN.numerator * s.n
            and n_out >= N_OUT and k_out * P_OUT.denominator <= P_OUT.numerator * n_out)


def timeline(runs: list[Run]) -> tuple[list, dict, int, int]:
    """1 頭の走(日付・race_id の順)→ (並び, マスの成績, 全部の走の数, 3 着内の数)。
    並び = [走の日, [[場, ランク, 内の走, 内の 3 着内, 外の走, 外の 3 着内], …]]。その日の走を全部足した後の番長のマス。
    番長になったことの無い間は書かない。番長でなくなった日は空の並びを 1 つ書く(それより後は札が付かない)。"""
    N = K = 0
    cells: dict = {}
    snaps: list = []
    i = 0
    while i < len(runs):
        j = i
        while j < len(runs) and runs[j].date == runs[i].date:
            j += 1
        for run in runs[i:j]:
            N += 1
            K += run.top3
            if run.cls.kind == "single":
                cells.setdefault((run.tc, run.cls.rank), CellStat()).add(run)
        now = sorted([c[0], c[1], s.n, s.k, N - s.n, K - s.k] for c, s in cells.items() if is_bancho(s, N, K))
        if now or (snaps and snaps[-1][1]):
            snaps.append([runs[i].date, now])
        i = j
    return snaps, cells, N, K


def cells_as_of(snaps: list, day: str) -> list:
    """day より前の最後の並び(その日の走・後の走は読まない)。無ければ空。"""
    k = bisect_left([s[0] for s in snaps], day)
    return snaps[k - 1][1] if k else []


# ---- 読み込みと state ----------------------------------------------------------------------------
def read_runs(nar_db: Path = NAR_DB) -> tuple[dict, dict]:
    """keiba_nar.db → (馬ごとの走, 読んだ量の印)。読み取り専用。結果の集計はしない。"""
    conn = sqlite3.connect(f"file:{Path(nar_db).as_posix()}?mode=ro", uri=True)
    try:
        sig = signature(conn)
        races = {}
        for rid, d, tc, dist, conds in conn.execute("SELECT race_id, date, track_code, distance_m, conditions FROM races"):
            if tc != EXCL_TRACK and d is not None:
                races[rid] = (d, tc, int(dist or 0), parse_rank(conds)[1])
        by_horse: dict = defaultdict(list)
        seen = set()
        for rid, hid, name, sex_age, jname, jid, fin, odds in conn.execute(
                "SELECT race_id, horse_id, horse_name, sex_age, jockey_name, jockey_id, finish_position, win_odds FROM entries "
                "ORDER BY rowid"):
            r = races.get(rid)
            if r is None or not hid or (not (odds and odds > 0) and fin is None) or (rid, hid) in seen:
                continue
            seen.add((rid, hid))
            fin = int(fin) if fin is not None else None
            by_horse[hid].append(Run(r[0], rid, hid, r[1], r[3], r[2], fin is not None and fin <= 3, fin == 1, fin,
                                     str(jid or jname or ""), str(jname or ""), str(name or ""), str(sex_age or "")))
    finally:
        conn.close()
    for runs in by_horse.values():
        runs.sort(key=lambda x: (x.date, x.rid))
    return by_horse, sig


def signature(conn) -> dict:
    """結果の取り込みで変わる量(作り直すかの判定に使う)。レースの数・出走の行の数・最後の日。"""
    n_r, last = conn.execute("SELECT count(*), max(date) FROM races").fetchone()
    return {"races": n_r, "entries": conn.execute("SELECT count(*) FROM entries").fetchone()[0], "last_date": last}


def listing(by_horse: dict, as_of: str | None = None) -> list[dict]:
    """as_of より前の走で決めた番長の一覧(as_of が無ければ全部の走)。phase300 の一覧と同じ中身。"""
    out = []
    for runs in by_horse.values():
        used = [r for r in runs if as_of is None or r.date < as_of]
        if not used:
            continue
        _snaps, cells, N, K = timeline(used)
        for cell, s in cells.items():
            if not is_bancho(s, N, K):
                continue
            parts = {"up": [0, 0], "down": [0, 0], "elsewhere": [0, 0], "other": [0, 0]}
            for r in used:
                rel = relation(cell, r.tc, r.cls)
                if rel == R_IN:
                    continue
                p = parts["up" if rel == R_UP else "down" if rel == R_DOWN else "other" if rel == R_OTHER else "elsewhere"]
                p[0] += 1
                p[1] += r.top3
            bd, bj, last = s.best_dist(), s.best_jockey(), used[-1]
            out.append({"horse_id": last.hid, "name": last.name, "sex_age": last.sex_age, "venue": NAR_NAME.get(cell[0], cell[0]),
                        "tc": cell[0], "rank": cell[1], "in": {"n": s.n, "k": s.k, "w": s.w}, "out": {"n": N - s.n, "k": K - s.k},
                        "out_parts": parts, "dist": {"m": bd[0], "n": bd[1], "k": bd[2]},
                        "jockey": {"name": bj[0], "n": bj[1], "k": bj[2]}, "last": last.date, "last_in": s.last_date,
                        "now": relation(cell, last.tc, last.cls),
                        "trail": [[r.date, NAR_NAME.get(r.tc, r.tc), r.cls.label, r.fin] for r in used[-6:]]})
    out.sort(key=lambda x: (x["tc"], rkey(x["rank"]), -x["in"]["k"] / x["in"]["n"], -x["in"]["n"], x["name"]))
    return out


def build_state(nar_db: Path = NAR_DB) -> dict:
    by_horse, sig = read_runs(nar_db)
    horses = {}
    for hid, runs in by_horse.items():
        snaps = timeline(runs)[0]
        if snaps:
            horses[hid] = snaps
    through = max((runs[-1].date for runs in by_horse.values()), default=None)
    lst = listing(by_horse)
    if through:
        idle_before = (_date.fromisoformat(through) - timedelta(days=IDLE_DAYS)).isoformat()
        for x in lst:
            x["idle"] = x["last"] < idle_before
    return {"version": VERSION, "def": {"n_in": N_IN, "p_in": str(P_IN), "n_out": N_OUT, "p_out": str(P_OUT)},
            "made_at": datetime.now().isoformat(timespec="seconds"), "through": through, "signature": sig,
            "horses": horses, "list": lst}


def write_state(state: dict, path: Path = STATE) -> None:
    """一時ファイルに書いてから置き換える(読む側が書きかけを見ない)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def stale(conn, path: Path = STATE) -> bool:
    """state が無い・版が違う・結果の取り込みで量が変わっていれば True。"""
    try:
        st = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無い・壊れているなら作り直す
        return True
    return st.get("version") != VERSION or st.get("signature") != signature(conn)


# ---- 前向きの数え(結果の集計は start 以降だけ) ------------------------------------------------
def start_date(cfg_path: Path = CONFIG) -> str:
    s = json.loads(Path(cfg_path).read_text(encoding="utf-8"))["start"]
    if s < FLOOR:
        raise SystemExit(f"start {s} は {FLOOR} より前(数えない)")
    return s


def tagged(by_horse: dict, start: str) -> list[Run]:
    """start 以降の「番長・内」の走(札と同じ決め: その日より前の走で番長、今回がそのマス)。着順は読まない。"""
    out = []
    for runs in by_horse.values():
        if runs[-1].date < start:
            continue
        snaps = timeline(runs)[0]
        for r in runs:
            if r.date >= start and r.cls.kind == "single" and any(
                    c[0] == r.tc and c[1] == r.cls.rank for c in cells_as_of(snaps, r.date)):
                out.append(r)
    return out


def counts(by_horse: dict, start: str) -> dict:
    """件数だけ(結果があるかは着順の欄が空かどうかだけで見る)。"""
    tg = tagged(by_horse, start)
    return {"start": start, "tagged_runs": len(tg), "tagged_runs_with_result": sum(1 for r in tg if r.fin is not None),
            "horses": len({r.hid for r in tg}), "races": len({r.rid for r in tg}), "days": len({r.date for r in tg}),
            "by_venue": dict(Counter(NAR_NAME.get(r.tc, r.tc) for r in tg)), "max_date": max((r.date for r in tg), default=None)}


def load_since(start: str, nar_db: Path = NAR_DB) -> sqlite3.Connection:
    """start 以降のレースの races・entries・payouts だけをメモリの DB に写す(結果の集計に使うのはこれだけ)。"""
    sys.path.insert(0, str(ROOT / "scripts"))
    from hist_recheck import TABLES
    if start < FLOOR:
        raise SystemExit(f"start {start} は {FLOOR} より前(数えない)")
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{Path(nar_db).as_posix()}?mode=ro' AS n")
    conn.execute(f"CREATE TABLE races AS SELECT {TABLES['races']} FROM n.races WHERE date >= ? AND track_code NOT IN ('65')", (start,))
    for t in ("entries", "payouts"):
        conn.execute(f"CREATE TABLE {t} AS SELECT {TABLES[t]} FROM n.{t} WHERE race_id IN (SELECT race_id FROM races)")
    conn.commit()
    conn.execute("DETACH DATABASE n")
    lo = conn.execute("SELECT min(date) FROM races").fetchone()[0]
    if lo is not None and lo < start:
        raise SystemExit(f"start より前の行が写った: {lo}")
    return conn


def roi_block(vals: list[float]) -> dict:
    v = [x for x in vals if not math.isnan(x)]
    if not v:
        return {"n": 0}
    top = max(v)
    return {"n": len(v), "hits": sum(1 for x in v if x > 0), "roi": sum(v) / len(v), "max_single": top,
            "roi_without_max": (sum(v) - top) / (len(v) - 1) if len(v) > 1 else None}


def report(by_horse: dict, start: str, nar_db: Path = NAR_DB, out_dir: Path = OUT_DIR) -> dict:
    import numpy as np

    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "scripts"))
    import horse_aptitude as ha
    import market_lore_check as ml
    mk_text = MARKET.read_text(encoding="utf-8")
    mk = json.loads(mk_text)["meta"]["market"]
    tg = {(r.rid, r.hid) for r in tagged(by_horse, start)}
    races = [r for r in ha.load_races(load_since(start, nar_db), end="9999-12-31") if r.surface == "ダート" and r.track != EXCL_TRACK]
    ha.market(races, fixed=mk)
    sel = [(r, x) for r in races for x in r.runners if (r.race_id, x.horse_id) in tg]
    n = len(sel)
    stage = "final" if n >= FINAL else "mid" if n >= MID else None
    if stage is None:
        raise SystemExit(f"番長・内は {n} 走(中間は {MID} 走から)")
    out = Path(out_dir) / f"report_{stage}.json"
    if out.exists():
        raise SystemExit(f"{out.name} がある(1 回だけ)")
    v = np.array([float(x.top3) - x.exp3 for r, x in sel])
    res = {"stage": stage, "start": start, "n": n, "horses": len({x.horse_id for r, x in sel}),
           "max_date": max(r.date for r, x in sel), "market_sha256": hashlib.sha256(mk_text.encode("utf-8")).hexdigest(),
           "expected_top3": float(np.mean([x.exp3 for r, x in sel])), "actual_top3": float(np.mean([x.top3 for r, x in sel])),
           "excess_top3": ml.block_mean_ci(v, [x.horse_id for r, x in sel], np.random.default_rng(0), N_BOOT),
           "place": roi_block([(r.place_pay.get(x.number, 0) / 100.0) if r.has_place_pay else float("nan") for r, x in sel]),
           "win": roi_block([(r.win_pay.get(x.number, 0) / 100.0) if r.has_win_pay else float("nan") for r, x in sel]),
           "note": "表示だけの札の前向きの記述。区間は馬ごとのブロック。回収率は確定の払戻で参考"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return res


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        t0 = datetime.now()
        st = build_state()
        write_state(st)
        print(json.dumps({"through": st["through"], "signature": st["signature"], "horses_ever": len(st["horses"]),
                          "list": len(st["list"]), "seconds": (datetime.now() - t0).total_seconds(),
                          "bytes": STATE.stat().st_size}, ensure_ascii=False))
    elif cmd == "status":
        st = json.loads(STATE.read_text(encoding="utf-8"))
        print(json.dumps({k: st[k] for k in ("version", "def", "made_at", "through", "signature")} | {
            "horses_ever": len(st["horses"]), "list": len(st["list"])}, ensure_ascii=False, indent=1))
    elif cmd in ("counts", "report"):
        s = start_date()
        bh = read_runs()[0]
        print(json.dumps(counts(bh, s) if cmd == "counts" else report(bh, s), ensure_ascii=False, indent=1, default=float))
    else:
        print(__doc__)
