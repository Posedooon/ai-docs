"""phase246: 1 時間で急に売れた馬の札の定義・数える・表(設計 reports/phase246_hour_move_tag_design.md)。表示だけ。

  python scripts/hour_move.py run [--date D]   常駐(運用は scripts/hour_move_run.py)。その日の中央の全レースで 0B41 を 1 回ずつ呼ぶ。
                                               タスク keiba-hour-move(09:00〜16:30 の 30 分おき)が起こす。呼んだ記録を読んで続きから。
  python scripts/hour_move.py counts           札の頭数・欠けの数を理由ごとに(結果は読まない)
  python scripts/hour_move.py report           結果つきの札の馬が 100 頭・300 頭に届いたときだけ表を作る(実行を report_runs.jsonl に)

定義(11/08 の記述、台帳 6 章 05aec6f と同じ。このファイルと config/hour_move.json の sha を台帳に書く):
60 分前 = 発走 60 分前の時点で最新の中間(区分 1、70 分前より古ければ欠け)、10 分前 = 発走 10 分前の時点で最新の中間(15 分前より古ければ欠け)、
60 分前に 8 頭以上。札 = 10 分前の単勝 × 3 ≤ 60 分前の単勝 × 2(0.1 倍の整数で比べる)。人気 = 10 分前のオッズの順。
運用(呼ぶ時刻・守る窓・上限・呼び直し)は hour_move_run.py と config/hour_move_ops.json。登録し直さずに直してよい(設計 1 章)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from jvodds import o1  # noqa: E402

CONFIG = ROOT / "config" / "hour_move.json"
BASE = ROOT / "data" / "hour_move"
LOGS = ROOT / "reports" / "phase246_logs"
JST = timezone(timedelta(hours=9))
ALIVE = ("ok", "cap")
SURFACES = ("芝", "ダート")


def load_config(path: Path = CONFIG) -> dict:
    raw = path.read_bytes()
    cfg = json.loads(raw.decode("utf-8"))
    cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
    return cfg


# ---- 記録の読み書き -------------------------------------------------------------------------------
def calls_path(day: str, base: Path = BASE) -> Path:
    return base / f"calls_{day}.jsonl"


def read_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for x in p.read_text(encoding="utf-8").splitlines():
        if x.strip():
            try:
                out.append(json.loads(x))
            except ValueError:
                continue  # 落ちた途中の行は読み飛ばす
    return out


def read_rows(day: str, base: Path = BASE) -> list[dict]:
    return read_jsonl(calls_path(day, base))


def append_row(day: str, row: dict, base: Path = BASE) -> None:
    base.mkdir(parents=True, exist_ok=True)
    with open(calls_path(day, base), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


# ---- 定義(テストあり) ----------------------------------------------------------------------------
def snaps_of(lines: list[str]) -> list[tuple[datetime, dict[int, float]]]:
    """生の応答の行(「ファイル名\\tレコード」)→ 中間(区分 1)の発表ごとの {馬番: 単勝}(発表の早い順、同じ発表は最初の 1 つ)。"""
    by_at: dict = {}
    for line in lines:
        if "\t" not in line:
            continue
        try:
            r = o1.parse_o1(line.split("\t", 1)[1])
        except o1.ParseError:
            continue
        if r.data_kind != "1" or not r.announced_at or r.announced_at in by_at:
            continue
        by_at[r.announced_at] = {n: v.value for n, v, _p in r.win if v.flag in ALIVE and v.value and v.value > 0}
    return [(datetime.fromisoformat(k), by_at[k]) for k in sorted(by_at)]


def as_of(snaps, t: datetime, max_age_min: float):
    """t 以前の最新の発表 (at, odds)。発表が t − max_age より古いか無ければ None。"""
    best = None
    for at, odds in snaps:
        if at <= t:
            best = (at, odds)
    if best is None or best[0] < t - timedelta(minutes=max_age_min):
        return None
    return best


def _tenths(x: float) -> int:
    return int(round(float(x) * 10))


def judge(snaps, post: datetime, cfg: dict) -> dict:
    """{"valid", "invalid_why", "t60_at", "t10_at", "horses": {馬番: {"o60", "o10", "rank", "show"}}, "n_show"}。"""
    v = cfg["values"]
    a = as_of(snaps, post + timedelta(minutes=v["t60"]["at_min"]), v["t60"]["max_age_min"])
    b = as_of(snaps, post + timedelta(minutes=v["t10"]["at_min"]), v["t10"]["max_age_min"])
    out = {"valid": False, "invalid_why": None, "t60_at": _iso(a[0]) if a else None, "t10_at": _iso(b[0]) if b else None,
           "horses": {}, "n_show": 0}
    if b is None:
        out["invalid_why"] = "10 分前の発表が無い"
    elif a is None:
        out["invalid_why"] = "60 分前の発表が無い"
    elif len(a[1]) < int(v["min_alive"]):
        out["invalid_why"] = f"60 分前の値が {v['min_alive']} 頭未満"
    elif b[0] <= a[0]:
        out["invalid_why"] = "10 分前の発表が 60 分前より新しくない"
    if out["invalid_why"]:
        return out
    num, den = int(cfg["drop"]["num"]), int(cfg["drop"]["den"])
    o10s = sorted(b[1].values())
    for n in sorted(set(a[1]) & set(b[1])):
        x60, x10 = a[1][n], b[1][n]
        out["horses"][str(n)] = {"o60": x60, "o10": x10, "rank": 1 + sum(1 for y in o10s if y < x10),
                                 "show": den * _tenths(x10) <= num * _tenths(x60)}
    out["valid"] = True
    out["n_show"] = sum(1 for h in out["horses"].values() if h["show"])
    return out


def reason_of(row: dict | None) -> str:
    """有効でない結果の行 → 短い理由(サイトの「確認できない」の説明と counts の欠けの分け)。"""
    if not row:
        return "記録が無い(取得が動いていない)"
    w = str(row.get("invalid_why") or "")
    why = str(row.get("why") or "")
    if row.get("class") == "ok" and w:
        return {"10 分前の発表が無い": "10分前の発表が無かった", "60 分前の発表が無い": "1時間前の発表が無かった"}.get(
            w, "1時間前の値が少ない" if "頭未満" in w else "発表の時刻が合わない")
    if row.get("class") == "skipped":
        if "時間割" in why:
            return "調教の取得の時間と重なった"
        if "守る窓" in why:
            return "ほかの記録の呼び出しと重なった"
        if "TARGET" in why:
            return "TARGET が動いていた"
        return "呼ぶ時刻を過ぎた" if "過ぎた" in why else "呼べなかった"
    return "取得に失敗した"


# ---- 数える・表 -------------------------------------------------------------------------------
def band_of(x: float, bands) -> str | None:
    for lo_, hi in bands:
        if x >= lo_ and (hi is None or x < hi):
            return f"{lo_}倍〜" if hi is None else f"{lo_}〜{hi}倍"
    return None


def all_rows(base: Path, cfg: dict) -> list[dict]:
    rows = []
    for p in sorted(base.glob("calls_*.jsonl")):
        if p.stem.split("_", 1)[1] >= cfg["count_from"]:
            rows += read_jsonl(p)
    return rows


def race_view(rows: list[dict]) -> dict:
    """{race_id: 最後の有効な結果の行、無ければ最後の結果の行}。"""
    out: dict = {}
    for r in rows:
        if r.get("kind") != "result":
            continue
        cur = out.get(r["race_id"])
        if cur is None or r.get("valid") or not cur.get("valid"):
            out[r["race_id"]] = r
    return out


def _surfaces(rids: list[str], db: Path) -> dict[str, str]:
    import sqlite3
    if not rids or not db.exists():
        return {}
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = ",".join("?" * len(rids))
        return {rid: s for rid, s in conn.execute(f"SELECT race_id, surface FROM races WHERE race_id IN ({q})", rids)}
    finally:
        conn.close()


def horses(view: dict, surf: dict[str, str], cfg: dict) -> list[dict]:
    """有効なレース(芝・ダートと分かっている物)の馬ごとの (60 分前, 10 分前, 帯, 札)。"""
    out = []
    for rid, r in view.items():
        if not r.get("valid") or surf.get(rid) not in SURFACES:
            continue
        for n, h in (r.get("horses") or {}).items():
            out.append({"race_id": rid, "num": int(n), "o60": h["o60"], "o10": h["o10"], "band": band_of(h["o10"], cfg["bands"]),
                        "show": bool(h["show"])})
    return out


def counts(base: Path = BASE, cfg: dict | None = None, db: Path = ROOT / "keiba.db", posts=None) -> dict:
    """札の頭数と、欠けの数を理由ごとに(結果は読まない。芝・ダートかは keiba.db の races だけを読む)。
    posts(day → {race_id: 発走})があれば、count_from 以降の日の記録の無いレースも「記録が無い」に数える。"""
    cfg = cfg or load_config()
    view = race_view(all_rows(base, cfg))
    if posts is not None:
        days = sorted({p.stem.split("_", 1)[1] for p in base.glob("calls_*.jsonl")} | set(posts.keys()))
        for day in days:
            if day >= cfg["count_from"]:
                for rid in (posts.get(day) or {}):
                    view.setdefault(rid, None)
    surf = _surfaces(sorted(view), db)
    hs = horses({k: v for k, v in view.items() if v}, surf, cfg)
    why: dict = {}
    for rid, r in view.items():
        if (r is None or not r.get("valid")) and surf.get(rid, "芝") in SURFACES:
            k = reason_of(r)
            why[k] = why.get(k, 0) + 1
    return {"count_from": cfg["count_from"], "races": len(view), "valid_races": sum(1 for r in view.values() if r and r.get("valid")),
            "missing": why, "show": sum(1 for h in hs if h["show"]), "compare": sum(1 for h in hs if not h["show"]),
            "stops": [r for r in all_rows(base, cfg) if r.get("kind") == "interfere"]}


def report(base: Path = BASE, cfg: dict | None = None, db: Path = ROOT / "keiba.db", logs: Path = LOGS,
           now=lambda: datetime.now(JST)) -> dict:
    """結果つきの札の馬が looks(100・300)に届いたときだけ表を作り、実行を記録する。届かなければ頭数だけ。"""
    import sqlite3
    cfg = cfg or load_config()
    view = race_view(all_rows(base, cfg))
    hs = horses(view, _surfaces(sorted(view), db), cfg)
    runs_p = base / "report_runs.jsonl"
    done_looks = {r["look"] for r in read_jsonl(runs_p)}
    rids = sorted({h["race_id"] for h in hs})
    if not rids or not db.exists():
        return {"ran": False, "show_with_results": 0, "looks_done": sorted(done_looks)}
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        q = ",".join("?" * len(rids))
        have = {r[0] for r in conn.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q})", rids)}  # 結果の有無だけ
        n_show = sum(1 for h in hs if h["show"] and h["race_id"] in have)
        look = next((k for k in cfg["looks"] if k not in done_looks and n_show >= k), None)
        if look is None:
            return {"ran": False, "show_with_results": n_show, "looks_done": sorted(done_looks)}
        fin = {(rid, n): (f, o) for rid, n, f, o in conn.execute(
            f"SELECT race_id, horse_number, finish_position, win_odds FROM entries WHERE race_id IN ({q})", rids)}
        pays: dict = {}
        for rid, bt, c, y in conn.execute(f"SELECT race_id, bet_type, combination, payout_yen FROM payouts WHERE race_id IN ({q}) "
                                          "AND bet_type IN ('単勝','複勝')", rids):
            if str(c).strip().isdigit():
                pays[(rid, bt, int(c))] = pays.get((rid, bt, int(c)), 0) + (y or 0)
    finally:
        conn.close()
    table: dict = {}
    for h in hs:
        if h["race_id"] not in have:
            continue
        f, o = fin.get((h["race_id"], h["num"]), (None, None))
        if f is None and o is None:
            continue  # 取消・除外は数えない。競走中止(着順なし・単勝あり)は外れとして数える
        for band in (h["band"], "全体"):
            a = table.setdefault(band, {}).setdefault("show" if h["show"] else "compare",
                                                      {"n": 0, "win": 0, "win_pay": 0, "top3": 0, "place_pay": 0})
            a["n"] += 1
            a["win"] += f == 1
            a["win_pay"] += pays.get((h["race_id"], "単勝", h["num"]), 0) if f == 1 else 0
            a["top3"] += f is not None and f <= 3
            a["place_pay"] += pays.get((h["race_id"], "複勝", h["num"]), 0) if (f is not None and f <= 3) else 0
    out = {"look": look, "at": _iso(now()), "show_with_results": n_show, "config_sha": cfg["_sha256"], "table": table,
           "note": "帯は 10 分前の単勝。比べ = 同じ帯の札なしの馬。配当は確定のオッズ。検定はしない(phase246 設計 1 章)"}
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"report_{look}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    base.mkdir(parents=True, exist_ok=True)
    with open(runs_p, "a", encoding="utf-8") as fp:
        fp.write(json.dumps({"look": look, "at": out["at"], "show_with_results": n_show,
                             "file": f"reports/phase246_logs/report_{look}.json"}, ensure_ascii=False) + "\n")
    return {"ran": True, **out}


def jra_posts_by_day(base: Path = BASE, cfg: dict | None = None) -> dict:
    """count_from 以降で jra_live の発走時刻の記録がある日 → {race_id: 発走}(counts の「記録が無い」の分母)。"""
    import late_odds as lo
    cfg = cfg or load_config()
    out = {}
    for p in sorted((ROOT / "logs" / "jra_live").glob("posts_*.json")):
        day = p.stem.split("_", 1)[1]
        if day >= cfg["count_from"] and day <= datetime.now(JST).date().isoformat():
            out[day] = lo.jra_posts(day)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase246 1 時間で急に売れた馬の札の材料(0B41)")
    ap.add_argument("cmd", choices=("run", "counts", "report"))
    ap.add_argument("--date", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        import hour_move_run
        day = a.date or datetime.now(JST).date().isoformat()
        print(json.dumps(hour_move_run.run(day), ensure_ascii=False, default=str))
    elif a.cmd == "counts":
        print(json.dumps(counts(posts=jra_posts_by_day()), ensure_ascii=False, indent=1, default=str))
    else:
        print(json.dumps(report(), ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    import no_window  # 32 bit PowerShell・tasklist に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
