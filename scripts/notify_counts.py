"""phase307 朝のまとめの「数えている記録」の数え(設計 reports/phase307_digest_counts_design.md)。

  uv run python scripts/notify_counts.py      数えて data/notify/counts_latest.json を書き直す(タスク keiba-notify-counts、毎日 06:00)

- 各記録の道具の、何も書かない関数だけを呼ぶ。書くのは counts_latest.json(git の対象外)の 1 つだけ。DB は mode=ro。
  作業ツリーのファイルを書くと朝の予想が止まるので、counts が記録を書く道具(地方の ◎ の複勝・来にくい人気薄・
  場の特徴の足し引き・勘①・初出走が多い未勝利戦)の counts は呼ばない。勘①は締めた月の合計に、まだ締めていない日〜昨日を
  道具の collect(書かない)で数えて足す(v1.1)。
- 分子は各道具が目安と比べる数と同じ(結果つきの物は払戻の行の有無だけを見る。着順・払戻の額は出さない)。目安も道具から読む。
- 1 つずつ数え、落ちた物は error を書いて次へ。名前・単位・並びは config/notify_counts.json(朝のまとめが読む)。
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

OUT = ROOT / "data" / "notify" / "counts_latest.json"
KEIBA_DB = ROOT / "keiba.db"
H113_MANIFEST = ROOT / "reports" / "phase160_logs" / "records_manifest.json"
BANEI_SALE_HOURS = (14, 21)  # ばんえいの発売中は、売れた馬の記録の DB を開かない(status_checks 3 章)
JST = timezone(timedelta(hours=9))


def _paid(rids: list[str], db: Path = KEIBA_DB) -> set[str]:
    """払戻の行のあるレース。締切前の最後のオッズ・1時間で急に売れた馬の report と同じ問い(結果の有無だけ)。"""
    if not rids or not db.exists():
        return set()
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        q = ",".join("?" * len(rids))
        return {r[0] for r in c.execute(f"SELECT DISTINCT race_id FROM payouts WHERE race_id IN ({q})", rids)}
    finally:
        c.close()


def manifest_total(path: Path, field: str) -> tuple[int, str | None]:
    """固めた月の manifest の field の合計と、固めた最後の月(勘①は heavy_cands、初出走が多い未勝利戦は high_marks)。"""
    months = (json.loads(path.read_text(encoding="utf-8")).get("months") or {})
    return sum(int(v.get(field) or 0) for v in months.values()), (max(months) if months else None)


# ---- 記録ごとの数え(返り値: parts = 分けた数、targets = 目安の小さい順、through = 固めた最後の月)-------------
def late_odds(today: date) -> dict:
    import late_odds as m
    cfg = m.load_config()
    hs = m.horses(m.race_view(m.all_rows(m.BASE, cfg), cfg), cfg)
    paid = _paid(sorted({h["race_id"] for h in hs}))
    return {"parts": {"big": sum(1 for h in hs if h["big"] and h["race_id"] in paid)}, "targets": sorted(cfg["looks"])}


def hour_move(today: date) -> dict:
    import hour_move as m
    cfg = m.load_config()
    view = m.race_view(m.all_rows(m.BASE, cfg))
    hs = m.horses(view, m._surfaces(sorted(view), KEIBA_DB), cfg)
    paid = _paid(sorted({h["race_id"] for h in hs}))
    return {"parts": {"show": sum(1 for h in hs if h["show"] and h["race_id"] in paid)}, "targets": sorted(cfg["looks"])}


def late_drop(today: date) -> dict:
    import late_drop_table as m
    rows, _shas = m.decision_rows(m.BASE)
    chosen = m.points(rows, "chosen")
    kinds, finished, gone = m.race_state(sorted({p["race_id"] for p in chosen}), m.DB)
    ok, _refund = m.usable(chosen, kinds, finished, gone)  # 返還を除いた結果つき
    return {"parts": {t: sum(1 for p in ok if p["type"] == t) for t in m.TYPES}, "targets": sorted(m.LOOKS)}


def train_kind(today: date) -> dict:
    import train_kind as m
    c = m.counts()
    n = sum(v for mo in c["months"].values() for k, v in (mo.get("kinds") or {}).items() if k in m.stk.KINDS)
    return {"parts": {"n": n}, "targets": [c["n_interim"], c["n_final"]]}


def race_level(today: date) -> dict:
    import race_level_tag as m
    c = m.counts()
    return {"parts": {k: c["total"][k] for k in ("weak_win", "strong_opp")}, "targets": [c["n_interim"], c["n_final"]]}


def unwon_fade(today: date) -> dict:
    import phase233_unwon_fade as m
    c = m.run_counts(write=False)
    return {"parts": {"n": c["tagged_total"]}, "targets": [c["n_target"]]}


def h113(today: date) -> dict:
    import h113_forward as m
    n, through = manifest_total(H113_MANIFEST, "high_marks")
    return {"parts": {"n": n}, "targets": [m.SPEC["n_target"]], "through": through}


def place_trial(today: date) -> dict:
    import nar_place_trial as m
    reg = m.load_reg()
    conn = sqlite3.connect(f"file:{m.NAR_DB.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        rows, _st, _why = m.settled(reg, conn, today.isoformat())
    finally:
        conn.close()
    return {"parts": {"n": len(m.target_rows(rows))}, "targets": [reg["n_target"]]}


def nar_venue(today: date) -> dict:
    import nar_venue_shift as m
    reg = m.load_reg(m.LOG_DIR / "registration.json")
    m.check_until(reg, m.CONFIG, None)
    end = m.yesterday(today.isoformat())
    if end < reg["from"]:
        return {"parts": {"n": 0}, "targets": [m.MID_HEADS]}
    recs, _info = m.gather(reg, end, False)
    return {"parts": {"n": m.tally(recs)["heads"]}, "targets": [m.MID_HEADS]}


def nar_going(today: date) -> dict:
    """phase313。読むだけ(cmd_counts は閉じた月の一覧を書くので呼ばない)。"""
    import nar_going_shift as m
    reg = m.load_reg(m.LOG_DIR / "registration.json")
    m.check_until(reg, m.CONFIG, None)
    end = m.yesterday(today.isoformat())
    if end < reg["from"]:
        return {"parts": {"n": 0}, "targets": [m.MID_HEADS]}
    g = m.gather(reg, end)
    items, _info = m.current_items(g["rows"], g["result_of"], g["groups_of"], reg["from"], end)
    return {"parts": {"n": len(items)}, "targets": [m.MID_HEADS]}


def k1_open_period(man: dict, spec: dict, today: date) -> tuple[str, str] | None:
    """勘①のまだ締めていない期間 = 締めた最後の月の末日の翌日(無ければ記録の始まり)〜昨日(記録の最長の終わりまで)。記録が終わっていれば None。"""
    if man.get("end"):
        return None
    months = man.get("months") or {}
    lo = (date.fromisoformat(max(v["period"][1] for v in months.values())) + timedelta(days=1)).isoformat() if months else spec["start"]
    hi = min((today - timedelta(days=1)).isoformat(), spec["max_end"])
    return (lo, hi) if lo <= hi else None


def k1(today: date) -> dict:
    """勘①。締めた月の合計 + まだ締めていない日〜昨日を道具の collect で数えた分(ユーザー 11/19「毎日数えて欲しい」)。
    件数だけ・ファイルは書かない。終わりの判定は道具の月の counts のまま。固定の対象が変わっていれば _load が止める(その行は「確認できない」)。"""
    import k1_forward as m
    reg = m._load()
    man = m._manifest()
    n = sum(int(v.get("heavy_cands") or 0) for v in (man.get("months") or {}).values())
    period = k1_open_period(man, reg["spec"], today)
    if period:
        conn = m.fw._conn()
        try:
            recs, reasons = m.collect(conn, period, m.hana.load_config(), m._models())
        finally:
            conn.close()
        n += m.tally(recs, reasons)["heavy_cands"]
    return {"parts": {"n": n}, "targets": [m.SPEC["n_target"]]}


def banei_sold(today: date) -> dict:
    import banei_sold as m
    g = m.guard_status()
    if not g["ok"]:  # phase316: 設定と DB を読む前に照らし、登録の版と合わない日は跡を残してこの行を「確認できない」にする
        m.note_guard_miss(g)
        raise RuntimeError("ばんえいの記録の版が登録と合わない: "
                           + (", ".join(d["path"] for d in g["diff"]) or str(g["why"])))
    c = m.counts(guard=g)
    return {"parts": {"sold": c["sold_with_results"], "keep": c["keep_with_results"]}, "targets": sorted(c["looks"])}


def banei_passing(today: date) -> dict:
    import phase210_banei_style as m
    c = m.fwd_count(today=today.isoformat())
    return {"parts": {"races": c["races"]}, "targets": sorted(n for n, _z in m.LOOKS.values())}


COUNTERS = {"late_odds": late_odds, "late_drop": late_drop, "hour_move": hour_move, "train_kind": train_kind,
            "race_level": race_level, "unwon_fade": unwon_fade, "h113": h113, "place_trial": place_trial,
            "nar_venue": nar_venue, "nar_going": nar_going, "k1": k1, "banei_sold": banei_sold, "banei_passing": banei_passing}
BANEI_ODDS = {"banei_sold"}


def run(now: datetime | None = None, out: Path = OUT, counters: dict = COUNTERS) -> dict:
    now = now or datetime.now(JST)
    items: dict[str, dict] = {}
    for key, fn in counters.items():
        t0 = time.monotonic()
        if key in BANEI_ODDS and BANEI_SALE_HOURS[0] <= now.hour < BANEI_SALE_HOURS[1]:
            items[key] = {"error": "ばんえいの発売中は数えない"}
            continue
        try:
            items[key] = fn(now.date())
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # noqa: BLE001 道具の SystemExit も含め、1 つの記録の不具合でほかを止めない
            items[key] = {"error": f"{type(e).__name__}: {e}"[:300]}
        items[key]["sec"] = round(time.monotonic() - t0, 1)
    res = {"made_at": now.isoformat(timespec="seconds"), "items": items}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    return res


def main() -> int:
    res = run()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window  # 毎日のタスクから pythonw で起こす入口(tests/test_no_window.py)
    no_window.install()
    sys.exit(main())
