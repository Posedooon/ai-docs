"""当日の内外の偏りを発走直前に表示する(reports/phase39_track_bias_live_design.md v2、6〜8章を優先)。

**表示だけ(参考・未確認)**。本命の予想(A1)・印・買い目・見送り・v2・凍結の main 区分は変えない。自動の購入はしない。

使い方:
  python scripts/track_bias_live.py --build-config            γ・「強」の境目を 2021〜2025 で計算して config/track_bias_live.json に固定(1回だけ)
  python scripts/track_bias_live.py --date 2026-10-11 --fetch 終わったレースの結果を取り込み、各場・芝ダの当日の偏りと次のレースの有利な側を表示
  python scripts/track_bias_live.py --date 2026-10-11         取り込みなしで、DB にある結果だけで計算

- 普段の差: 同じ場×芝ダ×距離の、前日までの全レース(2021-01-01〜)の r の平均(30 件未満のコースは 0)。
- 取り込み: 各場で、DB で確定していないレースを R の小さい順に結果のページ(キャッシュなし)で確かめ、確定していれば保存、
  確定していなければそのレースを「次のレース」として出馬表を1ページ取る。間隔3秒、1回の実行で各場 結果4+出馬表1 ページ、1日200 ページ。
  実行中は logs/weekend_batch.lock を作り(あれば終了)、地方の取得を一時停止する。Bot 対策・403 は待たずに停止。
- 計算した値は keiba_extra.db の track_bias_live に計算した時刻つきで追記する。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import horse_aptitude as ha  # noqa: E402
import track_bias_check as tb  # noqa: E402

JST = timezone(timedelta(hours=9))
CONFIG = ROOT / "config" / "track_bias_live.json"
CACHE_DIR = ROOT / "logs" / "track_bias_live"
LOCK = ROOT / "logs" / "weekend_batch.lock"
NAR_PAUSE = ROOT / "logs" / "backfill_nar.pause"
EXTRA_DB = ROOT / "keiba_extra.db"
P37_MARKET = ROOT / "reports" / "phase37_logs" / "dev.json"
HIST_FROM = "2021-01-01"
MIN_COURSE_N = 30
K = 2.0
PER_TRACK_RESULT_PAGES = 4
DAILY_PAGES = 200
INTERVAL = 3.0
DEF_VERSION = "phase39-v3"
_POST = re.compile(r"(\d{1,2}):(\d{2})発走")


# ---- 計算の部品(テストあり) ---------------------------------------------------------
def course_key(r) -> tuple:
    return (r.track, r.surface, r.distance)


def is_straight(direction: str | None, track: str | None, surface: str | None, distance: int | None) -> bool:
    """直線のコース。direction が空でも新潟の芝 1000m は直線として扱う(6章 軽微)。"""
    return direction == "直" or (track == "04" and surface == "芝" and distance == 1000)


def race_r(r, straight: bool) -> float | None:
    """1レースの偏り r(3着内がちょうど3頭、直線でないレースだけ)。"""
    if straight or sum(1 for x in r.runners if x.finish is not None and x.finish <= 3) != 3:
        return None
    c = tb.positions([x.number for x in r.runners])
    e = np.array([float(x.top3) - x.exp3 for x in r.runners])
    return tb.race_slope(e, c)


class PastBaseline:
    """前日までの普段の差(コースごとの r の合計と件数)を、日付順に足していく。"""

    def __init__(self):
        self.sum, self.n = defaultdict(float), defaultdict(int)

    def base(self, key) -> float:
        n = self.n[key]
        return self.sum[key] / n if n >= MIN_COURSE_N else 0.0

    def add(self, key, r: float) -> None:
        self.sum[key] += r
        self.n[key] += 1


def b_day(prior: list[tuple[float, float]]) -> float | None:
    """prior = [(r, 普段の差)](同じ日・場・芝ダで今回より前の、確定したレース)。"""
    if not prior:
        return None
    return sum(r - b for r, b in prior) / (len(prior) + K)


def sides(numbers: list[int], b: float, gamma: float) -> list[dict]:
    """馬ごとの位置 c、有利な側か、Δ(超過3着内の見込みの変化、pt)。b < 0 = 内が来ている。"""
    c = tb.positions(numbers)
    out = []
    for num, ci in zip(numbers, c):
        inner, outer = ci <= -1 / 6 + 1e-9, ci >= 1 / 6 - 1e-9
        fav = (inner if b < 0 else outer) if b != 0 else False
        unf = (outer if b < 0 else inner) if b != 0 else False
        out.append({"number": int(num), "c": float(ci), "side": "有利" if fav else ("不利" if unf else "中"),
                    "delta_pt": float(gamma * b * ci * 100)})  # b < 0(内)× c < 0(内の馬)→ プラス
    return out


def eligible_target(name: str | None, conditions: str | None, n: int, straight: bool, surface: str | None) -> str | None:
    """対象外の理由(None なら対象)。新馬・5頭未満・直線・障害は検定していない。"""
    if surface not in ("芝", "ダート"):
        return "障害など(検定していない)"
    if "新馬" in (name or "") or "新馬" in (conditions or ""):
        return "新馬(検定していない)"
    if n < 5:
        return "5頭未満(検定していない)"
    if straight:
        return "直線のコース(検定していない)"
    return None


# ---- 履歴(前日まで)の読み込み ---------------------------------------------------------
def _market() -> dict:
    return json.loads(P37_MARKET.read_text(encoding="utf-8"))["market"]


def history(end: str):
    """2021-01-01〜end の対象レース(市場の期待つき)と直線の情報。2026 も読む(運用のため。検定の守りとは別)。"""
    from fade_check import materialize

    conn = materialize(end=end)
    races = [r for r in ha.load_races(conn, end=end) if r.date >= "2020-01-01"]
    ha.market(races, fixed=_market())
    meta = {rid: (d, co, nm) for rid, d, co, nm in conn.execute("SELECT race_id, direction, conditions, race_name FROM races")}
    return races, meta


def baseline_until(races, meta, day: str) -> tuple[PastBaseline, list[dict]]:
    """day より前の全レースで普段の差を作る。あわせて各レースの(普段の差を引く前の)r と、その日の時点の普段の差を返す。"""
    pb = PastBaseline()
    rows = []
    cur, buf = None, []
    for r in sorted(races, key=lambda r: (r.date, r.race_id)):
        if r.date >= day:
            break
        if r.date != cur:
            for k, v in buf:
                pb.add(k, v)
            buf, cur = [], r.date
        if r.date < HIST_FROM:
            continue
        d = meta.get(r.race_id, (None, None, None))[0]
        rr = race_r(r, is_straight(d, r.track, r.surface, r.distance))
        if rr is not None:
            rows.append({"race": r, "r": rr, "base": pb.base(course_key(r))})
            buf.append((course_key(r), rr))
    for k, v in buf:
        pb.add(k, v)
    return pb, rows


def run_build_config() -> dict:
    """γ(2021〜2025 をまとめた値、普段の差は過去だけ)と「強」の境目(|b_day| の上位 25%)を固定する。1回だけ。"""
    if CONFIG.exists():
        raise RuntimeError(f"{CONFIG} が既にあります(固定の値は1回だけ作る)")
    races, meta = history("2025-12-31")
    _, rows = baseline_until(races, meta, "2026-01-01")
    by_day = defaultdict(list)
    for x in rows:
        r = x["race"]
        by_day[(r.date, r.track, r.surface)].append(x)
    num = den = 0.0
    bs = []
    for v in by_day.values():
        v.sort(key=lambda x: tb.rnum(x["race"].race_id))
        for i, x in enumerate(v):
            b = b_day([(y["r"], y["base"]) for y in v[:i]])
            if b is None:
                continue
            bs.append(abs(b))
            r = x["race"]
            c = tb.positions([z.number for z in r.runners])
            e = np.array([float(z.top3) - z.exp3 for z in r.runners])
            y = e - x["base"] * c
            num += float((b * c * y).sum())
            den += float(((b * c) ** 2).sum())
    cfg = {"version": DEF_VERSION, "gamma": num / den, "strong_abs_b": float(np.quantile(bs, 0.75)), "n_b": len(bs),
           "period": [HIST_FROM, "2025-12-31"], "market": _market(), "k": K, "min_course_n": MIN_COURSE_N,
           "note": "表示の目安の固定の値。前向きの判定(2026-10-10〜12-28)には使わない(判定は track_bias_check --forward)",
           "made_at": datetime.now(JST).isoformat(timespec="seconds")}
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return cfg


# ---- 取り込み -----------------------------------------------------------------------
def page_is_confirmed(html: str, race_id: str) -> bool:
    from keiba_ai import parser
    from keiba_ai.payouts import parse_payouts

    res = parser.parse_race_result(html, race_id=race_id)
    n_fin = sum(1 for e in res["entries"] if e.get("finish_position") is not None)
    kinds = {p["bet_type"] if isinstance(p, dict) else p[1] for p in parse_payouts(html, race_id)}
    return n_fin >= 3 and {"単勝", "複勝"} <= kinds


class Budget:
    def __init__(self, path: Path):
        self.path = path
        self.used = json.loads(path.read_text(encoding="utf-8")).get("pages", 0) if path.exists() else 0

    def take(self) -> None:
        if self.used >= DAILY_PAGES:
            raise RuntimeError(f"1日の取得の上限({DAILY_PAGES} ページ)に達しました")
        self.used += 1
        self.path.write_text(json.dumps({"pages": self.used}), encoding="utf-8")


def fetch_day(conn, iso: str, memo: dict, budget: Budget, fetcher=None) -> dict:
    """各場で確定済みのレースを取り込み、次のレースの出馬表(馬番・発走時刻)を memo に入れる。"""
    from keiba_ai import cli, parser
    from keiba_ai.cache import TwoStageCache
    from keiba_ai.jra_odds import JRA_TRACK_CODES

    fetcher = fetcher or cli.build_default_fetcher(min_interval_seconds=INTERVAL, max_requests_per_day=DAILY_PAGES)
    cache = TwoStageCache(conn)
    if "race_ids" not in memo:
        budget.take()
        memo["race_ids"] = cli.discover_race_ids_for_date(iso.replace("-", ""), fetcher, track_codes=JRA_TRACK_CODES)
    by_track = defaultdict(list)
    for rid in memo["race_ids"]:
        by_track[rid[4:6]].append(rid)
    log = {}
    for track, rids in by_track.items():
        rids.sort(key=tb.rnum)
        used = 0
        nxt = None
        for rid in rids:
            if conn.execute("select 1 from races where race_id=? and date=?", (rid, iso)).fetchone() and _confirmed(conn, rid):
                continue
            if used >= PER_TRACK_RESULT_PAGES:
                break
            budget.take()
            used += 1
            url = cli.NETKEIBA_RESULT_URL.format(race_id=rid)
            html = fetcher.get(url).text
            if page_is_confirmed(html, rid):
                if cache.get(url) is None:
                    cache.put_provisional(url, html)
                cache.confirm(url, html)
                cli.fetch_and_store_race_result(rid, fetcher, cache, conn, known_date=iso)
                conn.commit()
                continue
            nxt = rid
            break
        if nxt and nxt not in memo.setdefault("shutuba", {}):
            budget.take()
            html = fetcher.get(cli.NETKEIBA_SHUTUBA_URL.format(race_id=nxt)).text
            sh = parser.parse_shutuba(html, nxt)
            m = _POST.search(html)
            memo["shutuba"][nxt] = {"numbers": sorted(int(e["horse_number"]) for e in sh["entries"] if e.get("horse_number")),
                                    "post_time": f"{iso}T{int(m.group(1)):02d}:{m.group(2)}:00+09:00" if m else None,
                                    "name": sh["race"].get("race_name"), "surface": sh["race"].get("surface"),
                                    "distance": sh["race"].get("distance_m"), "direction": sh["race"].get("direction"),
                                    "conditions": sh["race"].get("conditions")}
        log[track] = {"result_pages": used, "next": nxt}
    memo["next"] = {t: v["next"] for t, v in log.items()}
    return log


def _confirmed(conn, rid) -> bool:
    n_fin = conn.execute("select count(*) from entries where race_id=? and finish_position is not null", (rid,)).fetchone()[0]
    kinds = {r[0] for r in conn.execute("select distinct bet_type from payouts where race_id=?", (rid,))}
    return n_fin >= 3 and {"単勝", "複勝"} <= kinds


# ---- 当日の計算と表示 -------------------------------------------------------------------
def today_bias(iso: str, memo: dict, cfg: dict) -> list[dict]:
    yesterday = (_date.fromisoformat(iso) - timedelta(days=1)).isoformat()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    base_file = CACHE_DIR / f"baseline_{iso}.json"
    if base_file.exists():
        bf = json.loads(base_file.read_text(encoding="utf-8"))
        pb = PastBaseline()
        for k, (s, n) in bf.items():
            key = tuple(json.loads(k))
            pb.sum[key], pb.n[key] = s, n
    else:
        races, meta = history(yesterday)
        pb, _ = baseline_until(races, meta, iso)
        base_file.write_text(json.dumps({json.dumps(list(k)): [pb.sum[k], pb.n[k]] for k in pb.n}, ensure_ascii=False), encoding="utf-8")
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True, timeout=30)
    races = [r for r in ha.load_races(conn, end=iso) if r.date == iso]
    ha.market(races, fixed=cfg["market"])
    meta = {rid: (d, co, nm) for rid, d, co, nm in conn.execute("SELECT race_id, direction, conditions, race_name FROM races WHERE date=?", (iso,))}
    groups = defaultdict(list)
    for r in races:
        d = meta.get(r.race_id, (None,))[0]
        rr = race_r(r, is_straight(d, r.track, r.surface, r.distance))
        if rr is not None:
            groups[(r.track, r.surface)].append((tb.rnum(r.race_id), rr, pb.base(course_key(r)), r.race_id))
    out = []
    for track, nxt in (memo.get("next") or {}).items():
        if not nxt:
            continue
        sh = memo.get("shutuba", {}).get(nxt, {})
        surface = sh.get("surface")
        straight = is_straight(sh.get("direction"), track, surface, sh.get("distance"))
        reason = eligible_target(sh.get("name"), sh.get("conditions"), len(sh.get("numbers") or []), straight, surface)
        prior = sorted(g for g in groups.get((track, surface), []) if g[0] < tb.rnum(nxt))
        b = b_day([(g[1], g[2]) for g in prior])
        row = {"date": iso, "track": track, "surface": surface, "race_id": nxt, "post_time": sh.get("post_time"),
               "b_day": b, "n_prior": len(prior), "prior_race_ids": [g[3] for g in prior], "excluded": reason,
               "strong": (abs(b) >= cfg["strong_abs_b"]) if b is not None else None,
               "favored": (None if b is None or b == 0 else ("内" if b < 0 else "外")),
               "horses": (sides(sh.get("numbers") or [], b, cfg["gamma"]) if (b is not None and not reason) else [])}
        out.append(row)
    return out


def record(rows: list[dict], cfg: dict, commit: str | None) -> None:
    c = sqlite3.connect(EXTRA_DB, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS track_bias_live (race_id TEXT, computed_at TEXT, date TEXT, track TEXT, surface TEXT, "
              "post_time TEXT, b_day REAL, n_prior INTEGER, prior_race_ids TEXT, strong INTEGER, favored TEXT, excluded TEXT, "
              "horses_json TEXT, gamma REAL, def_version TEXT, code_commit TEXT, PRIMARY KEY (race_id, computed_at))")
    now = datetime.now(JST).isoformat(timespec="seconds")
    for r in rows:
        c.execute("INSERT OR REPLACE INTO track_bias_live VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (r["race_id"], now, r["date"], r["track"], r["surface"], r["post_time"], r["b_day"], r["n_prior"],
                   json.dumps(r["prior_race_ids"]), None if r["strong"] is None else int(r["strong"]), r["favored"], r["excluded"],
                   json.dumps(r["horses"], ensure_ascii=False), cfg["gamma"], DEF_VERSION, commit))
    c.commit()


TRACKS = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}


def show(rows: list[dict]) -> None:
    print("当日の内外の偏り(参考・未確認。判定は 2026-12-28 の後。A1 の確率・買い目には使っていない)")
    for r in rows:
        head = f"{TRACKS.get(r['track'], r['track'])} {tb.rnum(r['race_id'])}R({r['surface'] or '?'}"
        head += f"、発走 {r['post_time'][11:16]})" if r["post_time"] else ")"
        if r["excluded"]:
            print(f"- {head}: 対象外 — {r['excluded']}")
            continue
        if r["b_day"] is None:
            print(f"- {head}: 同じ日・同じ芝ダの確定したレースがまだ無い")
            continue
        fav = [h["number"] for h in r["horses"] if h["side"] == "有利"]
        d = max((abs(h["delta_pt"]) for h in r["horses"]), default=0)
        print(f"- {head}: {r['favored']}が来ている{'(強)' if r['strong'] else ''}・前の {r['n_prior']} レースから。"
              f"有利な側の馬番 {fav}(市場の見込みに対して最大で約 {d:+.1f}pt。A1 の確率には足さない)")


def main(argv: list[str]) -> int:
    if "--build-config" in argv:
        print(json.dumps(run_build_config(), ensure_ascii=False, indent=1))
        return 0
    if "--date" not in argv:
        print(__doc__)
        return 1
    iso = argv[argv.index("--date") + 1]
    _date.fromisoformat(iso)
    if not CONFIG.exists():
        print("先に --build-config を実行してください")
        return 1
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    memo_path = CACHE_DIR / f"memo_{iso}.json"
    memo = json.loads(memo_path.read_text(encoding="utf-8")) if memo_path.exists() else {}
    if "--fetch" in argv:
        from keiba_ai.fetcher import BotBlockedError

        try:
            LOCK.open("x").close()
        except FileExistsError:
            print(f"一括処理か別の取り込みが実行中です({LOCK})。終わってから実行してください")
            return 1
        paused = False
        try:
            if not NAR_PAUSE.exists():
                NAR_PAUSE.write_text("track_bias_live", encoding="utf-8")
                paused = True
                time.sleep(30)
            conn = sqlite3.connect(ROOT / "keiba.db", timeout=30)
            fetch_day(conn, iso, memo, Budget(CACHE_DIR / f"budget_{iso}.json"))
            conn.close()
        except BotBlockedError:
            print("Bot 対策・403 を検知したため停止しました(待たずに終了)")
            return 2
        finally:
            memo_path.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
            if paused and NAR_PAUSE.exists():
                NAR_PAUSE.unlink()
            if LOCK.exists():
                LOCK.unlink()
    rows = today_bias(iso, memo, cfg)
    from market_lore_check import git_head

    record(rows, cfg, git_head())
    show(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
