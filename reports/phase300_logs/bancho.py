"""phase300 番長(その場のそのランクでだけ好走する馬)— 地方(2026-11-16、記述・α なし)。

ユーザー(11/16)「特定の競馬場の特定のランクの場合のみ、好走する馬を見つけたい。仮に「番長」と名付けます。
各地方競馬場の各ランクで「番長」にあたる馬を発見して。この時、好走する条件もあれば見つけて」。

決めは reports/phase300_bancho_design.md の 2 章(結果を読む前に固定。この docstring と設計書をコミットしてから
counts → コミット → run を 1 回)。ここには道具の補足だけを書く。
- 窓: 地方 2023-10-01〜2026-06-30(db_window_nar.load_window_nar。取り置き・前向きは読まない)。帯広(65)は除く。
- 札(番長)は「その日より前の走」だけで決める。同じ日の走は入れない。
- 評価の走: 2024-07-01〜2026-06-30 の、horse_aptitude.load_races に入るダートのレース。市場の見込みは
  ダート・帯広除きの後に ha.market(fit_period=le.NAR_FIT)(phase299 と同じ)。
- 区間: 馬ごとのブロックのブートストラップ 95%・2,000 回・seed 固定(区間を出す群に 1 走でもある馬だけ)。
  引き直しで群が空になる回があれば区間は出さない(計算できない)。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。同じ窓の n 本の中の数字。

道具を作るときに固定した補足(設計書の文から読みが割れる所):
1. 評価のレースの集合は、この道具が ha.load_races と同じ規則で数え(counts は ha を読まない)、run で ha.load_races の
   集合と一致を確かめる(違えば止まる)。
2. 人気 = そのレースの単勝オッズのある馬の中の、オッズの小さい順(同じオッズは同じ人気)。頭数も同じ馬の数。
3. 騎手は jockey_id(無ければ名前)で同じかを見る。距離が空の走は距離 0 として数える。
4. 1 頭に番長のマスが 2 つ以上あるとき、今回のレースがそのどれかなら「番長・内」。
5. 「上のランクから戻った」= 前走が同じ場の上のランク(上を含む混合・OP・重賞も)。同じ地区の別の場の上のランクは
   「その他」に入る。

使い方:
  uv run python -B reports/phase300_logs/bancho.py selftest
      DB を使わない作り物の走で、札が先の走を読まないこと・組の文字の読み方・内と外の数え方を確かめる。
  uv run python reports/phase300_logs/bancho.py counts
      評価の結果を集計しない(窓・組の文字 → ランクの表・候補の決めごとの群の大きさ・群ごとの走の数)。何度でも。→ counts.json
  uv run python reports/phase300_logs/bancho.py run
      1 回だけ。bancho.json があれば止まる。counts と件数・窓が合わなければ止まる。
      → bancho.json(群・区間)・bancho.md(表)・bancho_list.json(2026-06-30 の時点の番長の一覧)
  uv run python reports/phase300_logs/bancho.py after
      run の結果を見た後に足した確かめ(設計書 5 章。休み明けは番長に限るか)。1 回だけ。→ bancho_after.json・bancho_after.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date as _date, datetime
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

OUT, REPORT, COUNTS, LIST = HERE / "bancho.json", HERE / "bancho.md", HERE / "counts.json", HERE / "bancho_list.json"
WINDOW = ("2023-10-01", "2026-06-30")
EVAL = ("2024-07-01", "2026-06-30")
HALF_END = "2025-06-30"  # この日までが前半
LIST_AS_OF = "2026-07-01"  # 一覧の札の時点(窓の最後の日までの全走)
IDLE_BEFORE = "2026-01-01"  # 最後に走った日がこれより前なら「しばらく出ていない」
EXCL_TRACK = "65"  # 帯広
N_BOOT, SEED = 2000, 20261416
MIN_G1 = 800  # 「番長・内」の評価の走がこれに満たなければ候補から選び直す(設計書 2.3)
MIN_VENUE = 100  # 場ごとの番長・内の区間を出す走の数


@dataclass(frozen=True)
class Th:
    """番長の決め(内 n_in 走以上・3着内 p_in 以上、外 n_out 走以上・3着内 p_out 以下)。"""
    n_in: int
    p_in: Fraction
    n_out: int
    p_out: Fraction

    def label(self) -> str:
        return f"内{self.n_in}走・{float(self.p_in):.2f}以上/外{self.n_out}走・{float(self.p_out):.2f}以下"


MAIN = Th(5, Fraction(3, 5), 3, Fraction(1, 5))
GRID = [Th(a, b, c, d) for a in (6, 5, 4) for b in (Fraction(3, 5), Fraction(1, 2)) for c in (5, 3)
        for d in (Fraction(1, 5), Fraction(1, 4))]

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

G = ("番長・内", "番長・外", "ほかでも来る", "外の走が少ない", "その他")
SUB = ("同じ場の上のランク", "同じ場の下のランク", "同じ地区の別の場・同じランク", "同じ地区の別の場・ほか", "別の地区", "その他")
R_IN, R_UP, R_DOWN, R_SIB_SAME, R_SIB_ELSE, R_FAR, R_OTHER = -1, 0, 1, 2, 3, 4, 5
VALS = ("cnt", "top3", "exp3", "win", "expw", "wret", "wn", "pret", "pn")
CNT, TOP3, EXP3, WIN, EXPW, WRET, WN, PRET, PN = range(len(VALS))


def cond_table(th: Th) -> list[tuple[str, tuple[str, ...]]]:
    """好走する条件 12 個(設計書 2.6)。比べはいつも 0 番 − 1 番。"""
    lo = f"{round(float(th.p_in) * 10)}〜7割台"
    return [("前走", ("上のランクから戻った", "前走も内", "その他")),
            ("距離", ("得意の距離と同じ", "違う")),
            ("騎手", ("得意の騎手と同じ", "違う")),
            ("間隔", ("36日以上", "35日以内")),
            ("内の3着内率", ("8割以上", lo)),
            ("内の走った数", ("8走以上", f"{th.n_in}〜7走")),
            ("内の前回", ("3着内", "着外")),
            ("年齢", ("7歳以上", "6歳以下")),
            ("馬場", ("重・不良", "良・稍重")),
            ("頭数", ("9頭以下", "10頭以上")),
            ("枠", ("内", "外", "中")),
            ("人気", ("4番人気以下", "1番人気", "2〜3番人気"))]


RAW_SKIP = {"人気"}  # 素の 3着内率の差を出さない条件(人気は当たり前に差が出る)


# ---- ランクの読み方 ------------------------------------------------------------------------------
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


# ---- 走と札 --------------------------------------------------------------------------------------
@dataclass
class Race:
    date: str
    tc: str
    surface: str | None
    dist: int
    going: str | None
    cls: Cls
    n: int = 0  # 単勝オッズのある馬の数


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
    num: int | None
    name: str
    sex_age: str
    has_odds: bool
    pop: int = 0


class CellStat:
    __slots__ = ("n", "k", "w", "dist", "jock", "last_date", "last_top3")

    def __init__(self) -> None:
        self.n = self.k = self.w = 0
        self.dist: dict = {}
        self.jock: dict = {}
        self.last_date = ""
        self.last_top3 = False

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
        self.last_date, self.last_top3 = run.date, run.top3

    def best_dist(self) -> tuple[int, int, int]:
        """内で 3 着内が一番多い距離(同数なら走った数が多い方 → 短い方)。(距離, 走, 3着内)"""
        d, (n, k) = max(self.dist.items(), key=lambda kv: (kv[1][1], kv[1][0], -kv[0]))
        return d, n, k

    def best_jockey(self) -> tuple[str, str, int, int]:
        """内で 3 着内が一番多い騎手(同数なら乗った数が多い方 → 名前の順)。(鍵, 名前, 走, 3着内)"""
        key, (n, k, name) = min(self.jock.items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[1][2] or "", kv[0]))
        return key, name, n, k


def in_bar(s: CellStat, th: Th) -> bool:
    return s.n >= th.n_in and s.k * th.p_in.denominator >= th.p_in.numerator * s.n


def out_bar(s: CellStat, N: int, K: int, th: Th) -> bool:
    n_out, k_out = N - s.n, K - s.k
    return n_out >= th.n_out and k_out * th.p_out.denominator <= th.p_out.numerator * n_out


def bancho_cells(cells: dict, N: int, K: int, th: Th) -> list[tuple[str, str]]:
    return [c for c, s in cells.items() if in_bar(s, th) and out_bar(s, N, K, th)]


def main_cell(ban: list, cells: dict) -> tuple[str, str]:
    """番長のマスが 2 つ以上あるときの主のマス(内の走が多い方 → 内の最後の走が新しい方 → 名前の順)。"""
    return max(ban, key=lambda c: (cells[c].n, cells[c].last_date, c))


def _days(d: str) -> int:
    return _date.fromisoformat(d).toordinal()


def age_of(sex_age: str | None) -> int | None:
    m = re.search(r"\d+", sex_age or "")
    return int(m.group()) if m else None


def cond_levels(s: CellStat, cell: tuple[str, str], run: Run, race: Race, prev: Run | None) -> tuple[int, ...]:
    """番長・内の走の条件 12 個の水準(-1 = 分からない)。どれも今回より前の走と、走る前に分かる物だけ。"""
    rel = relation(cell, prev.tc, prev.cls) if prev is not None else None
    c1 = 0 if rel == R_UP else (1 if rel == R_IN else 2)
    c2 = 0 if race.dist == s.best_dist()[0] else 1
    c3 = 0 if run.jkey == s.best_jockey()[0] else 1
    c4 = -1 if prev is None else (0 if _days(run.date) - _days(prev.date) >= 36 else 1)
    c5 = 0 if s.k * 5 >= 4 * s.n else 1
    c6 = 0 if s.n >= 8 else 1
    c7 = 0 if s.last_top3 else 1
    age = age_of(run.sex_age)
    c8 = -1 if age is None else (0 if age >= 7 else 1)
    c9 = 0 if race.going in ("重", "不良") else (1 if race.going in ("良", "稍重", "稍") else -1)
    c10 = 0 if race.n <= 9 else 1
    c11 = -1 if not run.num or not race.n else (0 if run.num <= race.n / 3 else (1 if run.num > race.n * 2 / 3 else 2))
    c12 = -1 if not run.pop else (0 if run.pop >= 4 else (1 if run.pop == 1 else 2))
    return c1, c2, c3, c4, c5, c6, c7, c8, c9, c10, c11, c12


def horse_pass(runs: list[Run], races: dict, th: Th, ev: set, feats: dict | None = None, grid: Counter | None = None,
               as_of: str = LIST_AS_OF) -> list[dict]:
    """1 頭の走(日付・race_id の順)をたどる。評価のレースの走に群を付け(feats)、最後に as_of の時点の番長を返す。
    札はその日より前の走だけで決める(同じ日の走は、その日の札を全部付けてから足す)。
    grid を渡すと「番長・内」の走の数だけを数える(候補の決めの大きさを見るため。feats は作らない)。"""
    N = K = 0
    cells: dict = {}
    prev: Run | None = None
    i = 0
    while i < len(runs):
        j = i
        while j < len(runs) and runs[j].date == runs[i].date:
            j += 1
        if runs[i].date >= as_of:
            break
        today = [r for r in runs[i:j] if r.rid in ev and r.has_odds and r.num]
        if today:
            ban = bancho_cells(cells, N, K, th)
            for run in today:
                cell = (run.tc, run.cls.rank) if run.cls.kind == "single" else None
                if grid is not None:
                    grid["g1"] += cell in ban
                    continue
                if cell in ban:
                    feat = (0, -1, cell, cond_levels(cells[cell], cell, run, races[run.rid], prev))
                elif ban:
                    mc = main_cell(ban, cells)
                    feat = (1, relation(mc, run.tc, run.cls), mc, None)
                elif cell is not None and cell in cells and in_bar(cells[cell], th):
                    feat = (2 if N - cells[cell].n >= th.n_out else 3, -1, cell, None)
                else:
                    feat = (4, -1, None, None)
                feats[(run.rid, run.hid)] = feat
        for run in runs[i:j]:
            N += 1
            K += run.top3
            if run.cls.kind == "single":
                cells.setdefault((run.tc, run.cls.rank), CellStat()).add(run)
            prev = run
        i = j
    ban = bancho_cells(cells, N, K, th)
    if grid is not None:
        grid["pairs"] += len(ban)
        grid["horses"] += bool(ban)
        return []
    out = []
    used = [r for r in runs if r.date < as_of]
    for cell in ban:
        s = cells[cell]
        parts = {"up": [0, 0], "down": [0, 0], "elsewhere": [0, 0], "other": [0, 0]}
        for r in used:
            rel = relation(cell, r.tc, r.cls)
            if rel == R_IN:
                continue
            p = parts["up" if rel == R_UP else "down" if rel == R_DOWN else "other" if rel == R_OTHER else "elsewhere"]
            p[0] += 1
            p[1] += r.top3
        bd, bj, last = s.best_dist(), s.best_jockey(), used[-1]
        out.append({
            "horse_id": last.hid, "name": last.name, "sex_age": last.sex_age, "venue": NAR_NAME.get(cell[0], cell[0]),
            "tc": cell[0], "rank": cell[1], "in": {"n": s.n, "k": s.k, "w": s.w}, "out": {"n": N - s.n, "k": K - s.k},
            "out_parts": parts, "dist": {"m": bd[0], "n": bd[1], "k": bd[2]}, "jockey": {"name": bj[1], "n": bj[2], "k": bj[3]},
            "last": last.date, "last_in": s.last_date, "idle": last.date < IDLE_BEFORE,
            "trail": [[r.date, NAR_NAME.get(r.tc, r.tc), r.cls.label, r.fin] for r in used[-6:]],
        })
    return out


# ---- 読み込み(ここだけが DB に触る) ------------------------------------------------------------
def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


def load() -> dict:
    """窓の DB → レース・馬ごとの走・評価のレースの集合・組の文字の表。conn は開いたまま返す(run が ha.load_races を読む)。"""
    from db_window import describe
    from db_window_nar import load_window_nar

    conn = load_window_nar(*WINDOW)
    window = describe(conn, *WINDOW)
    races: dict = {}
    tokens: dict = defaultdict(Counter)
    new_horse = set()
    skip: Counter = Counter()
    for rid, d, tc, surf, dist, going, conds, name in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, track_condition, conditions, race_name FROM races"):
        if tc == EXCL_TRACK or d is None:
            skip["帯広・日付なし"] += 1
            continue
        place, cls = parse_rank(conds)
        if place is not None and NAR_NAME.get(tc) != place:
            raise SystemExit(f"場の名前と番号が合わない: {rid} {tc} {place}")
        m = COND_RE.search(conds or "")
        tokens[NAR_NAME.get(tc, tc)][(m.group(2) if m else "", (m.group(3) or "").strip() if m else "", cls.kind, cls.rank or "")] += 1
        races[rid] = Race(d, tc, surf, int(dist or 0), going, cls)
        if "新馬" in (conds or "") or "新馬" in (name or ""):
            new_horse.add(rid)
    by_horse: dict = defaultdict(list)
    field: dict = defaultdict(list)
    seen, dup = set(), set()
    for rid, hid, num, name, sex_age, jname, jid, fin, odds in conn.execute(
            "SELECT race_id, horse_id, horse_number, horse_name, sex_age, jockey_name, jockey_id, finish_position, win_odds "
            "FROM entries"):
        r = races.get(rid)
        if r is None or not hid:
            continue
        has_odds = bool(odds and odds > 0)
        if not has_odds and fin is None:
            skip["オッズも着順も無い行"] += 1
            continue
        if (rid, hid) in seen:
            dup.add(rid)
            continue
        seen.add((rid, hid))
        fin = int(fin) if fin is not None else None
        run = Run(r.date, rid, hid, r.tc, r.cls, r.dist, fin is not None and fin <= 3, fin == 1, fin,
                  str(jid or jname or ""), str(jname or ""), int(num) if num else None, str(name or ""), str(sex_age or ""),
                  has_odds)
        by_horse[hid].append(run)
        if has_odds and num:
            field[rid].append((float(odds), run))
    ev = set()
    for rid, fs in field.items():
        r = races[rid]
        r.n = len(fs)
        od = sorted(o for o, _ in fs)
        for o, run in fs:
            run.pop = 1 + sum(1 for x in od if x < o)
        if r.surface == "ダート" and rid not in new_horse and len(fs) >= 5 and rid not in dup and EVAL[0] <= r.date <= EVAL[1]:
            ev.add(rid)
    for runs in by_horse.values():
        runs.sort(key=lambda x: (x.date, x.rid))
    return {"conn": conn, "window": window, "races": races, "by_horse": by_horse, "ev": ev, "tokens": tokens, "skip": skip}


# ---- 群の大きさ(結果を集計しない) --------------------------------------------------------------
def slot_names(th: Th) -> list[str]:
    names = [f"g:{x}" for x in G] + [f"sub:{x}" for x in SUB] + ["3地区:番長・内"]
    names += [f"場:{NAR_NAME[c]}" for c in sorted(NAR_NAME)]
    for cname, levels in cond_table(th):
        names += [f"c:{cname}:{lv}" for lv in levels]
    return names


def slots_of(feat: tuple, tc: str, th: Th, idx: dict) -> list[int]:
    g, sub, cell, cl = feat
    out = [idx[f"g:{G[g]}"]]
    if g == 1:
        out.append(idx[f"sub:{SUB[sub]}"])
    if g == 0:
        if DISTRICT.get(cell[0]) is not None:
            out.append(idx["3地区:番長・内"])
        out.append(idx[f"場:{NAR_NAME[tc]}"])
        for (cname, levels), lv in zip(cond_table(th), cl):
            if lv >= 0:
                out.append(idx[f"c:{cname}:{levels[lv]}"])
    return out


def label_all(data: dict, th: Th) -> tuple[dict, list[dict]]:
    feats: dict = {}
    listing: list[dict] = []
    for runs in data["by_horse"].values():
        listing += horse_pass(runs, data["races"], th, data["ev"], feats)
    return feats, listing


def sizes(data: dict, feats: dict, th: Th) -> dict:
    """群ごとの走の数(前半・後半)と馬の数。結果の列は使わない。"""
    names = slot_names(th)
    idx = {n: i for i, n in enumerate(names)}
    n = np.zeros((len(names), 2), dtype=np.int64)
    horses: dict = defaultdict(set)
    for (rid, hid), feat in feats.items():
        r = data["races"][rid]
        h = 0 if r.date <= HALF_END else 1
        for s in slots_of(feat, r.tc, th, idx):
            n[s, h] += 1
            horses[s].add(hid)
    return {name: {"n": [int(n[i, 0]), int(n[i, 1])], "horses": len(horses[i])} for i, name in enumerate(names)}


def feats_sha(feats: dict) -> str:
    h = hashlib.sha256()
    for k in sorted(feats):
        h.update(repr((k, feats[k])).encode())
    return h.hexdigest()


def pick_threshold(grid: dict) -> Th:
    """主の決めの「番長・内」が MIN_G1 に満たなければ、候補のきつい順(GRID の順)で MIN_G1 を越える最初の物。"""
    if grid[MAIN.label()]["g1"] >= MIN_G1:
        return MAIN
    for th in GRID:
        if grid[th.label()]["g1"] >= MIN_G1:
            return th
    raise SystemExit("候補のどれも「番長・内」の走が足りない")


def run_counts() -> dict:
    data = load()
    data["conn"].close()
    grid = {}
    for th in GRID:
        c: Counter = Counter()
        for runs in data["by_horse"].values():
            horse_pass(runs, data["races"], th, data["ev"], grid=c)
        grid[th.label()] = {"g1": c["g1"], "pairs_at_end": c["pairs"], "horses_at_end": c["horses"]}
    th = pick_threshold(grid)
    feats, listing = label_all(data, th)
    cells = Counter((x["venue"], x["rank"]) for x in listing)
    out = {"commit": git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "window": data["window"],
           "window_period": list(WINDOW), "eval_period": list(EVAL), "half_end": HALF_END, "skip": dict(data["skip"]),
           "races": len(data["races"]), "horses": len(data["by_horse"]), "runs": sum(len(v) for v in data["by_horse"].values()),
           "eval_races": len(data["ev"]), "eval_runs": len(feats), "grid": grid, "threshold": th.label(),
           "sizes": sizes(data, feats, th), "feats_sha256": feats_sha(feats),
           "list": {"pairs": len(listing), "horses": len({x["horse_id"] for x in listing}),
                    "idle": sum(1 for x in listing if x["idle"]),
                    "by_cell": {f"{v} {r}": n for (v, r), n in sorted(cells.items())}},
           "race_kinds": {v: dict(Counter(k[2] for k in t.elements())) for v, t in sorted(data["tokens"].items())},
           "tokens": {v: [[k[0], k[1], k[2], k[3], n] for k, n in t.most_common()] for v, t in sorted(data["tokens"].items())}}
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def show_counts(c: dict) -> None:
    print("窓", c["window"]["min_date"], "〜", c["window"]["max_date"], "レース", c["races"], "馬", c["horses"], "走", c["runs"])
    print("評価のレース", c["eval_races"], "評価の走", c["eval_runs"])
    print("候補の決めごとの大きさ(番長・内の評価の走/窓の最後の時点の番長の 馬×マス/馬)")
    for k, v in c["grid"].items():
        print("  ", k, v["g1"], v["pairs_at_end"], v["horses_at_end"])
    print("選んだ決め:", c["threshold"])
    for name, v in c["sizes"].items():
        print("  ", name, v["n"], "馬", v["horses"])
    print("一覧: 馬×マス", c["list"]["pairs"], "馬", c["list"]["horses"], "しばらく出ていない", c["list"]["idle"])
    for v, kinds in c["race_kinds"].items():
        print("  ", v, kinds)


# ---- 集計(run) -----------------------------------------------------------------------------------
def rnd(x, k: int = 2):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def _div(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b > 0, a / np.where(b > 0, b, 1.0), np.nan)


def f_raw(T, s):
    return _div(T[..., s, TOP3], T[..., s, CNT]) * 100.0


def f_d3(T, s):
    return _div(T[..., s, TOP3] - T[..., s, EXP3], T[..., s, CNT]) * 100.0


def f_dw(T, s):
    return _div(T[..., s, WIN] - T[..., s, EXPW], T[..., s, CNT]) * 100.0


def f_roi_w(T, s):
    return _div(T[..., s, WRET], T[..., s, WN]) * 100.0 - 100.0


def f_roi_p(T, s):
    return _div(T[..., s, PRET], T[..., s, PN]) * 100.0 - 100.0


def interval(name: str, fn, P: np.ndarray, B: np.ndarray) -> dict:
    """P [前半・後半, 群, 値]、B [N_BOOT, 群, 値]。点推定・前半・後半・区間・言葉・「残る」。"""
    est, first, second = float(fn(P.sum(axis=0))), float(fn(P[0])), float(fn(P[1]))
    reps = fn(B)
    r = {"name": name, "est": rnd(est), "lo": None, "hi": None, "first": rnd(first), "second": rnd(second)}
    if not np.isfinite(est) or not np.all(np.isfinite(reps)):
        r["word"], r["remains"] = "計算できない", None
        return r
    lo, hi = (float(x) for x in np.percentile(reps, [2.5, 97.5]))
    r["lo"], r["hi"] = rnd(lo), rnd(hi)
    sign = 1 if lo > 0 else (-1 if hi < 0 else 0)
    r["word"] = {1: "0 より上", -1: "0 より下", 0: "差を確認できない"}[sign]
    if not (np.isfinite(first) and np.isfinite(second)):
        r["remains"] = None
    else:
        r["remains"] = bool(sign != 0 and first * sign > 0 and second * sign > 0)
    return r


def analyze(rows: list[tuple], th: Th, seed: int = SEED, n_boot: int = N_BOOT) -> dict:
    """rows = (馬, 前半 0・後半 1, 群の番号の並び, 値 9 個)。群の表と区間。run と selftest で同じ物。"""
    names = slot_names(th)
    idx = {n: i for i, n in enumerate(names)}
    other = idx["g:その他"]
    blocks = sorted({r[0] for r in rows if other not in r[2]})
    bi = {h: i for i, h in enumerate(blocks)}
    P = np.zeros((2, len(names), len(VALS)))
    M = np.zeros((len(blocks), len(names), len(VALS)))
    horses: dict = defaultdict(set)
    for hid, half, slots, vals in rows:
        v = np.asarray(vals, dtype=float)
        for s in slots:
            P[half, s] += v
            horses[s].add(hid)
            if hid in bi:
                M[bi[hid], s] += v
    rng = np.random.default_rng(seed)
    nb = len(blocks)
    W = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=n_boot).astype(float)
    B = (W @ M.reshape(nb, -1)).reshape((n_boot, len(names), len(VALS)))
    T = P.sum(axis=0)
    groups = {}
    for i, name in enumerate(names):
        cnt = T[i, CNT]
        groups[name] = {"n": int(round(cnt)), "n_half": [int(round(P[0, i, CNT])), int(round(P[1, i, CNT]))],
                        "horses": len(horses[i]), "top3_rate": rnd(f_raw(T, i)), "exp3_rate": rnd(_div(T[i, EXP3], cnt) * 100),
                        "d3": rnd(f_d3(T, i)), "win_rate": rnd(_div(T[i, WIN], cnt) * 100), "dw": rnd(f_dw(T, i)),
                        "win_roi": rnd(f_roi_w(T, i) + 100), "place_roi": rnd(f_roi_p(T, i) + 100),
                        "n_win_pay": int(round(T[i, WN])), "n_place_pay": int(round(T[i, PN]))}
    g = {x: idx[f"g:{x}"] for x in G}
    sub = {x: idx[f"sub:{x}"] for x in SUB}
    iv = []

    def add(name: str, fn) -> None:
        iv.append(interval(name, fn, P, B))

    for x in G[:4]:
        add(f"{x}: 3着内 − 見込み", lambda t, s=g[x]: f_d3(t, s))
    for x in G[:2]:
        add(f"{x}: 勝ち − 見込み", lambda t, s=g[x]: f_dw(t, s))
    a, b, c = g["番長・内"], g["番長・外"], g["ほかでも来る"]
    add("番長・内 − 番長・外: 素の 3着内率", lambda t: f_raw(t, a) - f_raw(t, b))
    add("番長・内 − ほかでも来る: 素の 3着内率", lambda t: f_raw(t, a) - f_raw(t, c))
    add("番長・内 − ほかでも来る: 3着内 − 見込み", lambda t: f_d3(t, a) - f_d3(t, c))
    for x in SUB:
        add(f"番長・外({x}): 3着内 − 見込み", lambda t, s=sub[x]: f_d3(t, s))
    d3in, sib = idx["3地区:番長・内"], sub["同じ地区の別の場・同じランク"]
    add("3地区: 内 − 別の場の同じランク: 素の 3着内率", lambda t: f_raw(t, d3in) - f_raw(t, sib))
    add("3地区: 内 − 別の場の同じランク: 3着内 − 見込み", lambda t: f_d3(t, d3in) - f_d3(t, sib))
    for label, s in (("番長・内", a), ("番長・外", b), ("番長・外(同じ場の上のランク)", sub["同じ場の上のランク"])):
        add(f"{label}: 単勝の回収率 − 100", lambda t, s=s: f_roi_w(t, s))
        add(f"{label}: 複勝の回収率 − 100", lambda t, s=s: f_roi_p(t, s))
    for code in sorted(NAR_NAME):
        s = idx[f"場:{NAR_NAME[code]}"]
        if T[s, CNT] >= MIN_VENUE:
            add(f"場ごとの番長・内({NAR_NAME[code]}): 3着内 − 見込み", lambda t, s=s: f_d3(t, s))
    for cname, levels in cond_table(th):
        s0, s1 = idx[f"c:{cname}:{levels[0]}"], idx[f"c:{cname}:{levels[1]}"]
        tag = f"条件 {cname}({levels[0]} − {levels[1]})"
        if cname not in RAW_SKIP:
            add(f"{tag}: 素の 3着内率", lambda t, s0=s0, s1=s1: f_raw(t, s0) - f_raw(t, s1))
        add(f"{tag}: 3着内 − 見込み", lambda t, s0=s0, s1=s1: f_d3(t, s0) - f_d3(t, s1))
    return {"groups": groups, "intervals": iv, "n_tried": len(iv), "blocks": nb}


def build_rows(data: dict, feats: dict, th: Th, ha_races: list) -> list[tuple]:
    idx = {n: i for i, n in enumerate(slot_names(th))}
    rows, seen = [], set()
    for r in ha_races:
        if not (EVAL[0] <= r.date <= EVAL[1]):
            continue
        if r.race_id not in data["ev"]:
            raise SystemExit(f"ha.load_races にあり、この道具の評価の集合に無いレース {r.race_id}")
        seen.add(r.race_id)
        half = 0 if r.date <= HALF_END else 1
        for x in r.runners:
            feat = feats.get((r.race_id, x.horse_id))
            if feat is None:
                raise SystemExit(f"群の無い走 {r.race_id} {x.horse_id}")
            wn, pn = float(r.has_win_pay), float(r.has_place_pay)
            vals = (1.0, float(x.top3), float(x.exp3), float(x.win), float(x.expw),
                    r.win_pay.get(x.number, 0) / 100.0 if wn else 0.0, wn,
                    r.place_pay.get(x.number, 0) / 100.0 if pn else 0.0, pn)
            rows.append((x.horse_id, half, slots_of(feat, r.track, th, idx), vals))
    if len(seen) != len(data["ev"]):
        raise SystemExit(f"この道具の評価の集合にあり ha.load_races に無いレース {len(data['ev']) - len(seen)}")
    if len(rows) != len(feats):
        raise SystemExit(f"走の数 {len(rows)} が群の数 {len(feats)} と違う")
    return rows


def norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


def run() -> dict:
    import horse_aptitude as ha
    import phase83_lore_explore as le

    if OUT.exists():
        raise SystemExit("bancho.json があるので止める(1 回だけ)")
    if not COUNTS.exists():
        raise SystemExit("counts.json が無い(counts を先に)")
    cnt = json.loads(COUNTS.read_text(encoding="utf-8"))
    th = next(t for t in GRID if t.label() == cnt["threshold"])
    data = load()
    try:
        feats, listing = label_all(data, th)
        if (norm(data["window"]) != norm(cnt["window"]) or norm(sizes(data, feats, th)) != norm(cnt["sizes"])
                or feats_sha(feats) != cnt["feats_sha256"]):
            raise SystemExit("counts と件数・窓が合わない(counts を作り直してから)")
        races = ha.load_races(data["conn"], end=WINDOW[1])
    finally:
        data["conn"].close()
    races = [r for r in races if r.surface == "ダート" and r.track != EXCL_TRACK]
    mk = ha.market(races, fit_period=le.NAR_FIT)
    rows = build_rows(data, feats, th, races)
    res = analyze(rows, th)
    res["meta"] = {"commit": git_head(), "counts_commit": cnt.get("commit"), "made_at": datetime.now().isoformat(timespec="seconds"),
                   "window": data["window"], "eval": list(EVAL), "half_end": HALF_END, "threshold": th.label(),
                   "n_boot": N_BOOT, "seed": SEED, "market": mk, "eval_races": len(data["ev"]), "eval_runs": len(rows),
                   "list_as_of": LIST_AS_OF, "list_pairs": len(listing)}
    listing.sort(key=lambda x: (x["tc"], rkey(x["rank"]), x["idle"], -x["in"]["k"] / x["in"]["n"], -x["in"]["n"], x["name"]))
    LIST.write_text(json.dumps({"as_of": LIST_AS_OF, "window": list(WINDOW), "threshold": th.label(), "idle_before": IDLE_BEFORE,
                                "horses": listing}, ensure_ascii=False, indent=1), encoding="utf-8")
    text = json.dumps(res, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    REPORT.write_text(report(res, th), encoding="utf-8")
    print("bancho.json sha256", hashlib.sha256(OUT.read_bytes()).hexdigest()[:12], "n_tried", res["n_tried"],
          "list sha256", hashlib.sha256(LIST.read_bytes()).hexdigest()[:12])
    return res


# ---- 報告の表 -------------------------------------------------------------------------------------
def _f(x, unit: str = "") -> str:
    return "—" if x is None else f"{x:+.1f}{unit}" if unit == "pt" else f"{x:.1f}{unit}"


def _grow(name: str, g: dict) -> str:
    return (f"| {name} | {g['n']} | {g['horses']} | {_f(g['top3_rate'], '%')} | {_f(g['exp3_rate'], '%')} | {_f(g['d3'], 'pt')} "
            f"| {_f(g['win_roi'], '%')} | {_f(g['place_roi'], '%')} |")


def report(res: dict, th: Th) -> str:
    gr, m = res["groups"], res["meta"]
    head = "| 群 | 走 | 馬 | 3着内 | 市場の見込み | 差 | 単勝の回収率 | 複勝の回収率 |\n|---|---|---|---|---|---|---|---|"
    out = ["# phase300 番長 — 結果(地方、記述・α なし)", "",
           f"- 窓 {WINDOW[0]}〜{WINDOW[1]}、評価の走 {EVAL[0]}〜{EVAL[1]}({m['eval_races']} レース・{m['eval_runs']} 走)。"
           f"番長の決め: {m['threshold']}。区間は馬ごとの引き直し {m['n_boot']} 回。",
           f"- 出した区間は {res['n_tried']} 本(同じ窓の中の数字。確認ではない)。回収率は確定の払戻。", "",
           "## 1. 群", "", head]
    out += [_grow(x, gr[f"g:{x}"]) for x in G]
    out += ["", "## 2. 番長・外の中身", "", head] + [_grow(x, gr[f"sub:{x}"]) for x in SUB]
    out += ["", "## 3. 場ごとの番長・内", "", head]
    out += [_grow(NAR_NAME[c], gr[f"場:{NAR_NAME[c]}"]) for c in sorted(NAR_NAME)]
    out += [_grow("3地区(岩手・兵庫・南関東)", gr["3地区:番長・内"])]
    out += ["", "## 4. 好走する条件(番長・内の走だけ)", "", head]
    for cname, levels in cond_table(th):
        out += [_grow(f"{cname}: {lv}", gr[f"c:{cname}:{lv}"]) for lv in levels]
    out += ["", "## 5. 区間", "", "| 比べ | 値 | 95% の区間 | 前半 | 後半 | 言葉 | 残る |", "|---|---|---|---|---|---|---|"]
    for r in res["intervals"]:
        ci = "—" if r["lo"] is None else f"{r['lo']:+.1f} 〜 {r['hi']:+.1f}"
        rem = "—" if r["remains"] is None else ("残る" if r["remains"] else "")
        out.append(f"| {r['name']} | {_f(r['est'], 'pt')} | {ci} | {_f(r['first'], 'pt')} | {_f(r['second'], 'pt')} | {r['word']} | {rem} |")
    return "\n".join(out) + "\n"


# ---- 結果の後に足した確かめ(設計書 5 章、v1.1。後付け) --------------------------------------------
AFTER, AFTER_MD = HERE / "bancho_after.json", HERE / "bancho_after.md"
AFTER_G = {0: "番長・内", 2: "ほかでも来る", 4: "その他の馬"}
GAP_LV = ("36日以上", "35日以内")


def gap_levels(data: dict) -> dict:
    """評価の走ごとの間隔(0 = 前走から 36 日以上、1 = 35 日以内、-1 = 窓の中に前の走が無い)。同じ日の走は前走にしない。"""
    out = {}
    for runs in data["by_horse"].values():
        prev_date = None
        i = 0
        while i < len(runs):
            j = i
            while j < len(runs) and runs[j].date == runs[i].date:
                j += 1
            for r in runs[i:j]:
                if r.rid in data["ev"] and r.has_odds and r.num:
                    out[(r.rid, r.hid)] = -1 if prev_date is None else (0 if _days(r.date) - _days(prev_date) >= 36 else 1)
            prev_date = runs[i].date
            i = j
    return out


def boot_totals(M: np.ndarray, n_boot: int, seed: int, chunk: int = 100) -> np.ndarray:
    """馬ごとの和 M [馬, 群, 値] を馬で引き直した和 [n_boot, 群, 値](馬が多いので小分けにして掛ける)。"""
    nb = M.shape[0]
    X = M.reshape(nb, -1)
    rng = np.random.default_rng(seed)
    p = np.full(nb, 1.0 / nb)
    out = np.empty((n_boot, X.shape[1]))
    for a in range(0, n_boot, chunk):
        W = rng.multinomial(nb, p, size=min(chunk, n_boot - a)).astype(float)
        out[a:a + W.shape[0]] = W @ X
    return out.reshape((n_boot,) + M.shape[1:])


def run_after() -> dict:
    import horse_aptitude as ha
    import phase83_lore_explore as le

    if AFTER.exists():
        raise SystemExit("bancho_after.json があるので止める(1 回だけ)")
    if not OUT.exists() or not COUNTS.exists():
        raise SystemExit("run の結果が無い(run を先に)")
    main = json.loads(OUT.read_text(encoding="utf-8"))
    cnt = json.loads(COUNTS.read_text(encoding="utf-8"))
    th = next(t for t in GRID if t.label() == cnt["threshold"])
    data = load()
    try:
        feats, _ = label_all(data, th)
        if feats_sha(feats) != cnt["feats_sha256"]:
            raise SystemExit("counts と群が合わない")
        races = ha.load_races(data["conn"], end=WINDOW[1])
    finally:
        data["conn"].close()
    races = [r for r in races if r.surface == "ダート" and r.track != EXCL_TRACK]
    ha.market(races, fit_period=le.NAR_FIT)
    gaps = gap_levels(data)
    names = [f"{g}:{lv}" for g in AFTER_G.values() for lv in GAP_LV]
    idx = {n: i for i, n in enumerate(names)}
    per: dict = defaultdict(lambda: np.zeros((2, len(names), len(VALS))))
    for r in races:
        if not (EVAL[0] <= r.date <= EVAL[1]):
            continue
        half = 0 if r.date <= HALF_END else 1
        for x in r.runners:
            g, lv = feats[(r.race_id, x.horse_id)][0], gaps[(r.race_id, x.horse_id)]
            if g not in AFTER_G or lv < 0:
                continue
            per[x.horse_id][half, idx[f"{AFTER_G[g]}:{GAP_LV[lv]}"]] += (1.0, float(x.top3), float(x.exp3), float(x.win),
                                                                        float(x.expw), 0.0, 0.0, 0.0, 0.0)
    horses = sorted(per)
    A = np.stack([per[h] for h in horses])  # [馬, 前半・後半, 群, 値]
    P = A.sum(axis=0)
    B = boot_totals(A.sum(axis=1), N_BOOT, SEED + 1)

    def diff(t, g: str):
        return f_d3(t, idx[f"{g}:{GAP_LV[0]}"]) - f_d3(t, idx[f"{g}:{GAP_LV[1]}"])

    iv = [interval(f"{g}: 36日以上 − 35日以内(3着内 − 見込み)", lambda t, g=g: diff(t, g), P, B) for g in AFTER_G.values()]
    iv += [interval(f"番長・内の差 − {g}の差", lambda t, g=g: diff(t, "番長・内") - diff(t, g), P, B)
           for g in ("その他の馬", "ほかでも来る")]
    want = next(r["est"] for r in main["intervals"] if r["name"].startswith("条件 間隔") and r["name"].endswith("3着内 − 見込み"))
    if abs(iv[0]["est"] - want) > 0.011:
        raise SystemExit(f"番長・内の差が run の数字と違う: {iv[0]['est']} / {want}")
    T = P.sum(axis=0)
    groups = {n: {"n": int(round(T[i, CNT])), "top3_rate": rnd(f_raw(T, i)), "exp3_rate": rnd(_div(T[i, EXP3], T[i, CNT]) * 100),
                  "d3": rnd(f_d3(T, i))} for i, n in enumerate(names)}
    res = {"meta": {"commit": git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "blocks": len(horses),
                    "n_boot": N_BOOT, "seed": SEED + 1, "note": "run の結果を見た後に足した確かめ(後付け)。番長・内の 1 本は run と同じ量"},
           "groups": groups, "intervals": iv, "n_added": 4}
    AFTER.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# phase300 番長 — 結果の後に足した確かめ(休み明けは番長に限るか。後付け)", "",
          "| 群 | 走 | 3着内 | 市場の見込み | 差 |", "|---|---|---|---|---|"]
    md += [f"| {n} | {g['n']} | {_f(g['top3_rate'], '%')} | {_f(g['exp3_rate'], '%')} | {_f(g['d3'], 'pt')} |" for n, g in groups.items()]
    md += ["", "| 比べ | 値 | 95% の区間 | 前半 | 後半 | 言葉 | 残る |", "|---|---|---|---|---|---|---|"]
    for r in iv:
        ci = "—" if r["lo"] is None else f"{r['lo']:+.1f} 〜 {r['hi']:+.1f}"
        rem = "—" if r["remains"] is None else ("残る" if r["remains"] else "")
        md.append(f"| {r['name']} | {_f(r['est'], 'pt')} | {ci} | {_f(r['first'], 'pt')} | {_f(r['second'], 'pt')} | {r['word']} | {rem} |")
    AFTER_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("bancho_after.json sha256", hashlib.sha256(AFTER.read_bytes()).hexdigest()[:12])
    return res


# ---- selftest(DB を使わない) ---------------------------------------------------------------------
def _run(d: str, rid: str, tc: str, cond: str, fin: int | None, hid: str = "h1", num: int = 1) -> Run:
    cls = parse_rank(cond)[1]
    return Run(d, rid, hid, tc, cls, 1400, fin is not None and fin <= 3, fin == 1, fin, "j1", "騎手", num, "馬", "牡5", True, 1)


def _cond(place: str, tok: str, kind: str = "サラ系一般") -> str:
    return f"1回 {place} 1日目 {kind} {tok} 10頭 本賞金:50.0万円".replace("  ", " ")


def selftest() -> None:
    fails = []

    def check(ok: bool, msg: str) -> None:
        print(("ok   " if ok else "FAIL ") + msg)
        if not ok:
            fails.append(msg)

    # 1. 札は後の走・同じ日の走を読まない(読むと、当日の勝ちで札が付いてしまう)。
    c1, b3 = _cond("川崎", "C1"), _cond("川崎", "B3")
    base = [_run(f"2025-01-{i + 1:02d}", f"r{i}", "45", c1, 1 if i < 3 else 9) for i in range(4)]
    base += [_run(f"2025-02-{i + 1:02d}", f"u{i}", "45", b3, 9) for i in range(3)]
    target = _run("2025-03-01", "t", "45", c1, 1)
    races = {r.rid: Race(r.date, r.tc, "ダート", 1400, "良", r.cls, 10) for r in base + [target]}
    f0: dict = {}
    horse_pass(base + [target], races, MAIN, {"t"}, f0)
    later = [_run("2025-03-01", "t2", "45", c1, 1), _run("2025-04-01", "t3", "45", c1, 1)]
    races.update({r.rid: Race(r.date, r.tc, "ダート", 1400, "良", r.cls, 10) for r in later})
    f1: dict = {}
    horse_pass(sorted(base + [target] + later, key=lambda x: (x.date, x.rid)), races, MAIN, {"t"}, f1)
    check(f0[("t", "h1")][0] == 4 and f1[("t", "h1")] == f0[("t", "h1")],
          "内 4 走(3 回 3着内)の馬は、当日と後の内の勝ちを足しても、その日の札は番長にならない")

    # 2. 変わった組の文字を決めどおりに読む(読み違えるとマスが混ざる)。
    want = {"C211": ("single", "C2"), "C2十": ("single", "C2"), "C2特別": ("single", "C2"), "CC": ("single", "C"),
            "B2B3": ("mixed", None), "C2以下": ("mixed", None), "A級": ("mixed", None), "A14歳": ("young", None),
            "重賞": ("open", None), "": ("open", None), "3歳C1": ("young", None), "4上": ("open", None), "BC1": ("mixed", None)}
    got = {t: (lambda c: (c.kind, c.rank))(parse_rank(_cond("大井", t))[1]) for t in want}
    got3 = parse_rank(_cond("園田", "C1", kind="サラ系３歳"))[1].kind
    check(got == want and got3 == "young", f"組の文字の読み方 {[(t, got[t]) for t in want if got[t] != want[t]]} 園田の3歳C1={got3}")

    # 3. 内と外の数え方と境目(下のランク・ほかの場・年齢限定は外。内 5 走 6 割・外 3 走 2 割)。
    def label(ins: list[int], outs: list[tuple[str, str, int]]) -> int:
        rs = [_run(f"2025-01-{i + 1:02d}", f"i{i}", "45", c1, f) for i, f in enumerate(ins)]
        rs += [_run(f"2025-02-{i + 1:02d}", f"o{i}", tc, cd, f) for i, (tc, cd, f) in enumerate(outs)]
        t = _run("2025-03-01", "t", "45", c1, 5)
        rc = {r.rid: Race(r.date, r.tc, "ダート", 1400, "良", r.cls, 10) for r in rs + [t]}
        f: dict = {}
        horse_pass(rs + [t], rc, MAIN, {"t"}, f)
        return f[("t", "h1")][0]

    c2, oi, y3 = _cond("川崎", "C2"), _cond("大井", "C1"), _cond("川崎", "3歳", kind="サラ系３歳")
    lose3 = [("45", c2, 9), ("44", oi, 9), ("45", y3, 9)]
    check(label([1, 2, 3, 9, 9], lose3) == 0, "内 5 走 3 回・外 3 走 0 回(下のランク・ほかの場・年齢限定)は番長")
    check(label([1, 2, 9, 9, 9], lose3) == 4, "内 5 走 2 回(4 割)は番長でも比べる相手でもない")
    check(label([1, 2, 3, 9, 9], lose3[:2]) == 3, "外が 2 走だけなら「外の走が少ない」")
    check(label([1, 2, 3, 9, 9], [("45", c2, 1), ("44", oi, 9), ("45", y3, 9)]) == 2, "外 3 走 1 回(3 割 3 分)は「ほかでも来る」")
    check(label([1, 2, 3, 9, 9], lose3 + [("45", c2, 9), ("45", c2, 1)]) == 0, "外 5 走 1 回(2 割ちょうど)は番長")
    if fails:
        raise SystemExit(f"selftest: {len(fails)} 件の失敗")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("selftest", "counts", "run", "after"))
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "counts":
        show_counts(run_counts())
    elif a.cmd == "after":
        run_after()
    else:
        run()


if __name__ == "__main__":
    main()
