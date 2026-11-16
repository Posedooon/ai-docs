"""レースのレベルが低いほど、前の馬がバテて差しが届くか — 場ごと(2026-11-16、ユーザーの問い。記述・α なし)。

ユーザーの見立て(11/16)「地方・中央問わず、レベルの低いレースほど先行馬がバテて差しが届く」→「場所ごとに分けて集計してみて」。

結果を読む前に固定した物(この docstring を書いてコミットしてから counts → run を 1 回):
- 期間: 中央 2021-01-01〜2024-12-31(sources.central_db("research") = keiba_jv.db。窓の行だけをメモリに写す。取り置きの行が無いことを確かめる)。
        地方 2023-10-01〜2026-06-30(db_window_nar を通す。取り置き 2026-07〜09・前向きは読まない)。
  除く: 障害・新馬・単勝オッズのある馬が 5 頭未満(ha.load_races の規則)、帯広・地方の芝、直線のコース(direction = 直)、
        レベルを読めないレース、通過順のある馬が出走馬の 8 割未満のレース、3着内の馬に通過順の無いレース(どれも件数を出す)。
- 位置(1 頭ずつ、通過順の数字): 最初のコーナー(最初の数字)=「前に行った馬がバテるか」、最後のコーナー(最後の数字)=「後ろの馬が届くか」。
  前 = 順位 ≤ 頭数/3、後ろ = 順位 > 頭数×2/3(頭数 = 出走馬。同じ順位の並びはそのまま)。
- 量: 3着内の倍率 A/E = 3着内の数 ÷ 期待の数。D = A/E(前)− A/E(後ろ)(前の馬の有利さ。大きいほど前残り)。
  主: 期待 = 3/頭数 × コースの普段の倍率(同じ場×芝ダ×距離×位置の群の、窓の全レースの A/E)= コースの普段と比べた D。
      クラスで距離の混ざり方が違う分を消すため。
  副 1: 期待 = 市場の見込み exp3 × コースの普段の倍率(能力の見込みをそろえた D。中央は phase37 の固定、地方は phase52 = NAR_FIT の推定)。
  副 2: コースで直さない D と、素の 3着内率(表だけ。距離の混ざり方の違いが入る)。
- レベル: 中央 = 未勝利 / 1勝 / 2勝 / 3勝 / OP(L を含む)/ 重賞(races_jv の cond_code・grade_code、phase222 と同じ)。
  地方 = 条件の欄のクラスの文字 C / B / A / 重賞・OP(重賞・交流と、文字の無い 一般・3上・4上・オー・3歳以上・4歳以上)。
  2歳・3歳だけのレース(サラ系２歳・３歳、または組の名に 2歳・3歳)と、文字が 2 種類の組(B3C1・A2B1・AB など)、
  その他の読めた組は別の行で、梯子に入れない(コースの普段の倍率には入れる)。賞金はレベルに使わない(2歳の認定戦が B2 より高い)。
  counts の段で見つけて直した(結果を読む前): 条件の欄にクラスの文字が無いレース 523(佐賀・高知・盛岡・水沢・名古屋など。
  1 着賞金の中央値が場の A より高い。佐賀 220 万円 対 A 88 万円・名古屋 900 対 120)は 重賞・OP、年齢だけの組(サラ系２歳・３歳)は 2・3歳。
- 場ごとのまとめ: 低い − 高い の D(主・副 1、位置 2 つ)と、その差の開催日ブロック(場 × 日)のブートストラップ 95%(2,000 回、
  コースの普段の倍率は固定して数える)。低い = 中央 未勝利・地方 C。高い = 中央 2勝以上・地方 B以上。
  低い・高いの両方が 100 レース以上の場だけ数字を出す(表のクラスの行も 100 レース未満は数を出さない)。
  まとめの範囲: 中央 10 場・地方 14 場(場は条件の欄の名前、場の番号と 1 対 1 を確かめる)、中央の芝・ダ別(場ごと・全場)、中央の全場、地方の全場。
- ユーザーの見立ての向き: 低い − 高い の D は負(低いほど前の倍率が下がり、後ろが上がる)。逆向きの場もそのまま出す。
- 試した本数 n = 出した差の区間の数(上の範囲 × 位置 2 × 主・副 1 の 2。100 レース未満で出さない物は数えない)。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」とは書かない。同じ窓で見た n 本の中の数字。
- 使い方: uv run python reports/class_front_2026-11-16_logs/class_front.py counts(着順を読まない。何度でも)→ counts.json
          uv run python reports/class_front_2026-11-16_logs/class_front.py run(1 回だけ。class_front.json があれば止まる。
          counts と件数が合わなければ止まる)→ class_front.json・class_front.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import _COND, TABLES, _year_bounds, check_window, describe  # noqa: E402
from db_window_nar import load_window_nar  # noqa: E402
from keiba_ai import sources  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT, COUNTS, REPORT = HERE / "class_front.json", HERE / "counts.json", HERE / "class_front.md"
PERIOD = {"jra": ("2021-01-01", "2024-12-31"), "nar": ("2023-10-01", "2026-06-30")}
LADDER = {"jra": ("未勝利", "1勝", "2勝", "3勝", "OP", "重賞"), "nar": ("C", "B", "A", "重賞・OP")}
EXTRA = {"jra": (), "nar": ("2・3歳", "混合", "その他")}
LOW = {"jra": ("未勝利",), "nar": ("C",)}
HIGH = {"jra": ("2勝", "3勝", "OP", "重賞"), "nar": ("B", "A", "重賞・OP")}
MIN_RACES, MIN_PASS, N_BOOT, SEED = 100, 0.8, 2000, 20261116
GRADED = {"A", "B", "C", "D", "F", "G", "H"}  # G1〜G3・グレード無し重賞・障害の重賞(phase222)
COND = {"701": "新馬", "702": "未勝利", "703": "未勝利", "005": "1勝", "010": "2勝", "016": "3勝", "999": "OP"}
JRA_NAME = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都",
            "09": "阪神", "10": "小倉"}
NAR_NAME = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
            "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}
COND_RE = re.compile(r"(\S+)\s+\d+日目\s+(\S+)\s+(?:(.+?)\s+)?\d+頭")
OP_TOKENS = {"一般", "3上", "4上", "オー", "3歳以上", "4歳以上"}
POS = ("first", "last")
VALS = ("A", "cnt", "E0", "Em", "E0a", "Ema")  # 3着内の数・頭数・期待(3/頭数)・期待(市場)・同(コースで直す)・同
KINDS = {"raw": 2, "mkt": 3, "adj": 4, "mkt_adj": 5}


# ---- 部品 ------------------------------------------------------------------------------------
def nar_level(conditions: str | None) -> tuple[str | None, str | None]:
    """(場の名前, レベル)。条件の欄を読めなければ (None, None)。"""
    m = COND_RE.search(conditions or "")
    if not m:
        return None, None
    place, kind, tok = m.group(1), m.group(2), (m.group(3) or "").strip()
    if kind in ("サラ系２歳", "サラ系３歳") or re.search(r"[23]歳(?!以上)", tok):
        return place, "2・3歳"
    if not tok or "重賞" in tok or "交流" in tok or tok in OP_TOKENS:
        return place, "重賞・OP"
    letters = set(re.findall(r"[ABC]", tok))
    if len(letters) == 1:
        return place, letters.pop()
    return place, ("混合" if letters else "その他")


def jra_level(cond_code: str | None, grade_code: str | None) -> str | None:
    if (grade_code or "").strip() in GRADED:
        return "重賞"
    lv = COND.get((cond_code or "").strip())
    return None if lv in (None, "新馬") else lv


def corner_pos(passing: str | None) -> tuple[int | None, int | None]:
    parts = [int(p) for p in str(passing or "").replace(" ", "").split("-") if p.isdigit()]
    return (parts[0], parts[-1]) if parts else (None, None)


def group(pos: int | None, n: int) -> int:
    """0 = 前(順位 ≤ 頭数/3)、1 = 中、2 = 後ろ(順位 > 頭数×2/3)、-1 = 通過順なし。"""
    if pos is None:
        return -1
    if pos <= n / 3:
        return 0
    return 2 if pos > n * 2 / 3 else 1


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


# ---- 読み込み(窓の行だけ) -------------------------------------------------------------------
def load_jra() -> tuple[sqlite3.Connection, dict]:
    start, end = PERIOD["jra"]
    ch = sources.central_db("research", until=end)
    y0, y1 = _year_bounds(start, end)
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{ch.path.as_posix()}?mode=ro' AS j")
    conn.execute("CREATE TEMP TABLE _win (race_id TEXT PRIMARY KEY)")
    conn.execute(f"INSERT INTO _win SELECT race_id FROM j.races WHERE {_COND}", {"y0": y0, "y1": y1, "s": start, "e": end})
    for t, cols in TABLES.items():
        conn.execute(f"CREATE TABLE {t} AS SELECT {cols} FROM j.{t} WHERE race_id IN (SELECT race_id FROM _win) ORDER BY rowid")
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.execute("CREATE TABLE races_jv AS SELECT race_id, cond_code, grade_code, holdout FROM j.races_jv "
                 "WHERE race_id IN (SELECT race_id FROM _win)")
    conn.commit()
    conn.execute("DETACH DATABASE j")
    conn.execute("DROP TABLE _win")
    check_window(conn, start, end, TABLES)
    hold = conn.execute("SELECT count(*) FROM races_jv WHERE holdout != 0").fetchone()[0]
    if hold:
        raise SystemExit(f"中央の窓に取り置きの行が {hold} ある")
    return conn, ch.record()


def load(region: str) -> tuple[sqlite3.Connection, dict]:
    if region == "jra":
        return load_jra()
    return load_window_nar(*PERIOD["nar"]), {"path": "keiba_nar.db", "via": "db_window_nar.load_window_nar"}


def base_races(conn: sqlite3.Connection, region: str) -> tuple[dict, Counter]:
    """着順を読まずに対象のレースを決める(場・日・芝ダ・距離・レベル・出走馬の馬番)。counts と run で同じ物。"""
    skip: Counter = Counter()
    lv_jv = {}
    if region == "jra":
        lv_jv = {rid: jra_level(c, g) for rid, c, g in conn.execute("SELECT race_id, cond_code, grade_code FROM races_jv")}
    meta = {}
    for rid, d, tc, surf, dist, direc, conds, name in conn.execute(
            "SELECT race_id, date, track_code, surface, distance_m, direction, conditions, race_name FROM races"):
        if surf not in ("芝", "ダート") or "新馬" in (conds or "") or "新馬" in (name or ""):
            skip["障害・新馬・芝ダの無い(帯広)"] += 1
            continue
        if region == "nar" and (surf != "ダート" or tc == "65"):
            skip["地方の芝"] += 1
            continue
        if direc == "直":
            skip["直線のコース"] += 1
            continue
        if region == "jra":
            venue, lev = JRA_NAME.get(tc), lv_jv.get(rid)
        else:
            venue, lev = nar_level(conds)
            if venue is not None and NAR_NAME.get(tc) != venue:
                raise SystemExit(f"場の名前と番号が合わない: {rid} {tc} {venue}")
        if venue is None or lev is None:
            skip["レベルを読めない"] += 1
            continue
        meta[rid] = {"venue": venue, "date": d, "surface": surf, "distance": dist, "level": lev}
    runners = defaultdict(list)
    for rid, hid, num, odds, pas in conn.execute("SELECT race_id, horse_id, horse_number, win_odds, passing_order FROM entries"):
        if rid in meta and odds and odds > 0 and hid and num:
            runners[rid].append((hid, int(num), corner_pos(pas)[0] is not None))
    out = {}
    for rid, m in meta.items():
        rs = runners.get(rid, [])
        ids = [h for h, _, _ in rs]
        if len(rs) < 5 or len(set(ids)) != len(ids):
            skip["5 頭未満・馬の重複"] += 1
            continue
        if sum(1 for _, _, ok in rs if ok) < MIN_PASS * len(rs):
            skip["通過順のある馬が 8 割未満"] += 1
            continue
        out[rid] = {**m, "n": len(rs), "numbers": sorted(nu for _, nu, _ in rs)}
    return out, skip


def count_table(base: dict) -> dict:
    t: dict = defaultdict(Counter)
    for m in base.values():
        t[m["venue"]][m["level"]] += 1
    return {v: dict(sorted(c.items())) for v, c in sorted(t.items())}


def run_counts() -> dict:
    out = {"commit": git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "periods": PERIOD}
    for region in ("jra", "nar"):
        conn, src = load(region)
        base, skip = base_races(conn, region)
        tab = count_table(base)
        lowhigh = {v: {"low": sum(c.get(x, 0) for x in LOW[region]), "high": sum(c.get(x, 0) for x in HIGH[region])}
                   for v, c in tab.items()}
        out[region] = {"source": src, "window": describe(conn, *PERIOD[region]), "races": len(base), "skip": dict(skip),
                       "by_venue_level": tab, "low_high": lowhigh,
                       "venues_shown": sorted(v for v, x in lowhigh.items() if min(x.values()) >= MIN_RACES)}
        conn.close()
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- 集計 ------------------------------------------------------------------------------------
class Rows:
    """1 頭 1 行(最初のコーナーで通過順のある馬だけ)の配列。"""

    def __init__(self, region: str, rows: list[tuple]):
        self.region = region
        levels = LADDER[region] + EXTRA[region]
        self.levels = levels
        cols = list(zip(*rows))
        venue, date, surf, dist, lev, rid, g1, gL, top3, e0, em = cols
        self.venue = np.array(venue, dtype=object)
        self.surface = np.array(surf, dtype=object)
        self.blk = np.unique(np.array([f"{v}|{d}" for v, d in zip(venue, date)], dtype=object), return_inverse=True)[1]
        self.course = np.unique(np.array([f"{v}|{s}|{x}" for v, s, x in zip(venue, surf, dist)], dtype=object),
                                return_inverse=True)[1]
        self.lev = np.array([levels.index(x) for x in lev], dtype=np.int64)
        self.race = np.unique(np.array(rid, dtype=object), return_inverse=True)[1]
        self.g = {"first": np.array(g1, dtype=np.int64), "last": np.array(gL, dtype=np.int64)}
        self.top3, self.e0, self.em = (np.array(x, dtype=float) for x in (top3, e0, em))
        self.base: dict = {}
        self.ea: dict = {}
        nk = int(self.course.max()) + 1
        for p in POS:
            g = self.g[p]
            r0 = np.ones((nk, 3))
            rm = np.ones((nk, 3))
            for gv in (0, 1, 2):
                s = g == gv
                a = np.bincount(self.course[s], weights=self.top3[s], minlength=nk)
                b0 = np.bincount(self.course[s], weights=self.e0[s], minlength=nk)
                bm = np.bincount(self.course[s], weights=self.em[s], minlength=nk)
                r0[:, gv] = np.where(b0 > 0, a / np.where(b0 > 0, b0, 1), 1.0)
                rm[:, gv] = np.where(bm > 0, a / np.where(bm > 0, bm, 1), 1.0)
            gi = np.clip(g, 0, 2)
            self.ea[p] = (self.e0 * r0[self.course, gi], self.em * rm[self.course, gi])
            self.base[p] = {"courses": nk}

    def cube(self, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """[開催日ブロック, レベル, 位置 2, 前・後ろ 2, VALS 6] とレベルごとのレース数。"""
        nl = len(self.levels)
        ub, binv = np.unique(self.blk[mask], return_inverse=True)
        nb = len(ub)
        out = np.zeros((nb, nl, 2, 2, len(VALS)))
        lev = self.lev[mask]
        for pi, p in enumerate(POS):
            g = self.g[p][mask]
            e0a, ema = (x[mask] for x in self.ea[p])
            vals = (self.top3[mask], np.ones(int(mask.sum())), self.e0[mask], self.em[mask], e0a, ema)
            for gi, gv in enumerate((0, 2)):
                s = g == gv
                idx = binv[s] * nl + lev[s]
                for vi, v in enumerate(vals):
                    out[:, :, pi, gi, vi] = np.bincount(idx, weights=v[s], minlength=nb * nl).reshape(nb, nl)
        races = np.zeros(nl, dtype=np.int64)
        for li in range(nl):
            races[li] = len(np.unique(self.race[mask & (self.lev == li)]))
        return out, races


def d_of(S: np.ndarray, kind: str) -> np.ndarray:
    """S [..., 位置 2, 前・後ろ 2, VALS] → D [..., 位置 2]。"""
    ei = KINDS[kind]
    with np.errstate(divide="ignore", invalid="ignore"):
        return S[..., 0, 0] / S[..., 0, ei] - S[..., 1, 0] / S[..., 1, ei]


def rnd(x, k: int = 3):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def scope(R: Rows, mask: np.ndarray, seed: int) -> dict:
    region = R.region
    cube, races = R.cube(mask)
    tot = cube.sum(axis=0)  # [レベル, 位置, 前後, VALS]
    lv = {}
    for li, name in enumerate(R.levels):
        if races[li] == 0:
            continue
        rec: dict = {"races": int(races[li]), "shown": bool(races[li] >= MIN_RACES)}
        if rec["shown"]:
            S = tot[li]
            for pi, p in enumerate(POS):
                rec[p] = {"front_top3": rnd(S[pi, 0, 0] / S[pi, 0, 1]), "back_top3": rnd(S[pi, 1, 0] / S[pi, 1, 1]),
                          "front_ae_adj": rnd(S[pi, 0, 0] / S[pi, 0, 4]), "back_ae_adj": rnd(S[pi, 1, 0] / S[pi, 1, 4]),
                          **{f"D_{k}": rnd(d_of(S, k)[pi]) for k in KINDS}}
        lv[name] = rec
    li_low = [R.levels.index(x) for x in LOW[region]]
    li_high = [R.levels.index(x) for x in HIGH[region]]
    n_low, n_high = int(races[li_low].sum()), int(races[li_high].sum())
    out = {"races": int(races.sum()), "levels": lv, "low_races": n_low, "high_races": n_high,
           "shown": bool(min(n_low, n_high) >= MIN_RACES), "blocks": int(cube.shape[0])}
    if not out["shown"]:
        return out
    nb = cube.shape[0]
    X = cube.reshape(nb, -1)
    rng = np.random.default_rng(seed)
    W = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=N_BOOT).astype(float)
    B = (W @ X).reshape((N_BOOT,) + cube.shape[1:])
    gap = {}
    for k in ("adj", "mkt_adj", "raw"):
        est = d_of(tot[li_low].sum(axis=0), k) - d_of(tot[li_high].sum(axis=0), k)
        bt = d_of(B[:, li_low].sum(axis=1), k) - d_of(B[:, li_high].sum(axis=1), k)
        for pi, p in enumerate(POS):
            lo, hi = np.nanpercentile(bt[:, pi], [2.5, 97.5])
            gap.setdefault(p, {})[k] = {"est": rnd(est[pi]), "lo": rnd(lo), "hi": rnd(hi),
                                        "low_D": rnd(d_of(tot[li_low].sum(axis=0), k)[pi]),
                                        "high_D": rnd(d_of(tot[li_high].sum(axis=0), k)[pi])}
    out["gap"] = gap
    return out


def build_rows(region: str, races: list, base: dict, pas: dict) -> tuple[list[tuple], Counter]:
    rows, skip = [], Counter()
    seen = set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        if sorted(x.number for x in r.runners) != b["numbers"]:
            skip["出走馬が counts と違う"] += 1
            continue
        n = len(r.runners)
        pos = [corner_pos(pas.get((r.race_id, x.number))) for x in r.runners]
        tops = [p for x, p in zip(r.runners, pos) if x.top3]
        if len(tops) < 3 or any(p[0] is None for p in tops):
            skip["3着内の馬に通過順が無い"] += 1
            continue
        skip["使ったレース"] += 1
        for x, (p1, pL) in zip(r.runners, pos):
            if p1 is None:
                continue
            rows.append((b["venue"], b["date"], b["surface"], b["distance"], b["level"], r.race_id,
                         group(p1, n), group(pL, n), float(x.top3), 3.0 / n, float(x.exp3)))
    skip["counts にあり load_races に無い"] = len(set(base) - seen)
    return rows, skip


def run() -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} があるので止める(1 回だけ)")
    cnt = json.loads(COUNTS.read_text(encoding="utf-8"))
    res: dict = {"meta": {"commit": git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "periods": PERIOD,
                          "ladder": LADDER, "low": LOW, "high": HIGH, "min_races": MIN_RACES, "n_boot": N_BOOT},
                 "scopes": {}}
    k = 0
    for region in ("jra", "nar"):
        conn, src = load(region)
        base, skip0 = base_races(conn, region)
        if count_table(base) != cnt[region]["by_venue_level"] or describe(conn, *PERIOD[region]) != cnt[region]["window"]:
            raise SystemExit(f"{region}: counts と件数・窓が合わない(counts を作り直してから)")
        races = ha.load_races(conn, end=PERIOD[region][1])
        if region == "jra":
            mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
        else:
            races = [r for r in races if r.surface == "ダート" and r.track != "65"]
            mk = ha.market(races, fit_period=le.NAR_FIT)
        pas = {(rid, int(n)): p for rid, n, p in conn.execute(
            "SELECT race_id, horse_number, passing_order FROM entries WHERE horse_number IS NOT NULL")}
        conn.close()
        rows, skip = build_rows(region, races, base, pas)
        if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
            raise SystemExit(f"{region}: load_races と counts の食い違い {dict(skip)}")
        R = Rows(region, rows)
        res["meta"][region] = {"source": src, "window": cnt[region]["window"], "market": mk, "skip_base": dict(skip0),
                               "skip_run": dict(skip), "horse_rows": len(rows)}
        venues = sorted(set(R.venue.tolist()), key=lambda v: list((JRA_NAME if region == "jra" else NAR_NAME).values()).index(v))
        scopes = [(f"{region}|全場", np.ones(len(rows), dtype=bool))]
        if region == "jra":
            scopes += [(f"jra|全場|{s}", R.surface == s) for s in ("芝", "ダート")]
        for v in venues:
            scopes.append((f"{region}|{v}", R.venue == v))
            if region == "jra":
                scopes += [(f"jra|{v}|{s}", (R.venue == v) & (R.surface == s)) for s in ("芝", "ダート")]
        for name, mask in scopes:
            k += 1
            res["scopes"][name] = scope(R, mask, SEED + k)
    shown = [s for s in res["scopes"].values() if s.get("gap")]
    res["meta"]["n_tried"] = len(shown) * len(POS) * 2  # 主(adj)・副 1(mkt_adj)。副 2(raw)は参考で数えない
    text = json.dumps(res, ensure_ascii=False, indent=1)
    OUT.write_text(text, encoding="utf-8")
    REPORT.write_text(report(res), encoding="utf-8")
    print("class_front.json sha256", hashlib.sha256(OUT.read_bytes()).hexdigest()[:12])
    return res


# ---- 報告の表 ---------------------------------------------------------------------------------
def word(g: dict) -> str:
    if g["hi"] is not None and g["hi"] < 0:
        return "見立てどおり"
    if g["lo"] is not None and g["lo"] > 0:
        return "逆"
    return "差を確認できない"


def fmt_gap(g: dict) -> str:
    if None in (g["est"], g["lo"], g["hi"]):
        return "計算できない"
    return f"{g['est']:+.2f} [{g['lo']:+.2f}, {g['hi']:+.2f}] {word(g)}"


def label(name: str) -> str:
    region, rest = name.split("|", 1)
    return f"{'中央' if region == 'jra' else '地方'} {rest.replace('|', ' ')}"


def report(res: dict) -> str:
    L = ["# クラスが低いほど前がバテて差しが届くか(場ごと、2026-11-16)", "",
         f"中央 {PERIOD['jra'][0]}〜{PERIOD['jra'][1]}・地方 {PERIOD['nar'][0]}〜{PERIOD['nar'][1]}(帯広・地方の芝・障害・新馬・直線を除く)。"
         "記述で、同じ窓で見た " + str(res["meta"]["n_tried"]) + " 本の中の数字。",
         "", "- 前 = コーナーで前から 1/3 以内、後ろ = 後ろ 1/3。倍率 = 3着内の数 ÷ 期待(頭数とコースの普段で決まる数)。",
         "- 差 D = 前の倍率 − 後ろの倍率(大きいほど前残り)。「低 − 高」が負 = 低いクラスほど前が残りにくい(見立てどおり)。",
         "- 低 = 中央 未勝利・地方 C、高 = 中央 2勝以上・地方 B以上。[ ] は開催日で振った 95% 区間。", "",
         "## まとめ(低 − 高 の差)", "",
         "| 場 | レース 低/高 | 最初のコーナー(前に行った馬) | 4角(差しの届き) | 能力をそろえた版(最初のコーナー) |",
         "|---|---|---|---|---|"]
    for name, s in res["scopes"].items():
        if not s.get("gap"):
            L.append(f"| {label(name)} | {s['low_races']}/{s['high_races']} | 件数が少ない | | |")
            continue
        g = s["gap"]
        L.append(f"| {label(name)} | {s['low_races']}/{s['high_races']} | {fmt_gap(g['first']['adj'])} | "
                 f"{fmt_gap(g['last']['adj'])} | {fmt_gap(g['first']['mkt_adj'])} |")
    L += ["", "## クラスごと", "",
          "最初のコーナーの前・後ろの素の 3着内率と、普段比(同じ場×芝ダ×距離の全クラスの同じ位置の馬と比べて何倍 3着内に来たか)。"
          "最後の列は 4角で後ろ 1/3 にいた馬の普段比(差しの届き)。", ""]
    for name, s in res["scopes"].items():
        if name.count("|") > 1:
            continue
        L += [f"### {label(name)}", "", "| クラス | レース | 前の3着内率 | 後ろの3着内率 | 前 普段比 | 後ろ 普段比 | 4角で後ろ 普段比 |",
              "|---|---|---|---|---|---|---|"]
        for lv, rec in s["levels"].items():
            if not rec["shown"]:
                L.append(f"| {lv} | {rec['races']} | — | — | — | — | — |")
                continue
            f, la = rec["first"], rec["last"]
            L.append(f"| {lv} | {rec['races']} | {f['front_top3']:.1%} | {f['back_top3']:.1%} | {f['front_ae_adj']:.2f} | "
                     f"{f['back_ae_adj']:.2f} | {la['back_ae_adj']:.2f} |")
        L.append("")
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("counts", "run"))
    a = ap.parse_args()
    if a.mode == "counts":
        c = run_counts()
        for region in ("jra", "nar"):
            x = c[region]
            print(region, "races", x["races"], "skip", x["skip"])
            print("  shown", x["venues_shown"])
            print("  low/high", x["low_high"])
    else:
        run()


if __name__ == "__main__":
    main()
