"""phase239: 上がり好走の札の馬のワイドを自動投票の計画に書く係(中央)。
◎(朝の予想の本命)が札なら ◎ → 他の札の馬への流し(札 2 頭以上、strategy up_axis)、◎ が札でなければ札 3 頭ちょうどの BOX 3 点(up_wide3)。
1 点 100 円、発走順に 1 日 12 レースまで。
設計 reports/phase239_up_wide_plan_design.md。送り手(ipat_auto.py run)と守り(phase186・218)は変えない。印(arm)はユーザー。

  uv run python scripts/plan_up_wide.py plan [--date 2026-11-08] [--dry] [--max-races 12]
  uv run python scripts/plan_up_wide.py report --from 2026-11-08 --to 2026-11-30

読む物: logs/jra_live/races_<日>.json(レース一覧)、jra_live.post_times(発走)、keiba.db の predictions(最新の primary: 馬 ID・名前・取消)、
logs/jra_live/meta/<race_id>.json(名前 → 馬番)、keiba.db・keiba_hist.db の entries(前走と上がりの順位、読み取り専用)。
書く物: data/ipat/plan_<日>.jsonl(ipat_auto.add_plan / drop_plan 経由だけ)、data/ipat/up_wide_<日>.json(件数だけ)。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ipat_auto as auto  # noqa: E402  計画の読み書き(守りは中)
import jra_live  # noqa: E402  レース一覧・発走・meta の置き場
import site_fade  # noqa: E402  札「上がり好走」の判定(up_good・l3f_rank_map)

JST = auto.JST
STRATEGY = "up_wide3"  # 札 3 頭ちょうどの BOX(◎ が札でないレース)
AXIS_STRATEGY = "up_axis"  # ◎(朝の予想の本命)が札のとき、◎ → 他の札の馬への流し(札の頭数は問わない。読み B、11/08 ユーザー)
STRATEGIES = (STRATEGY, AXIS_STRATEGY)
BET_TYPE = "WIDE"
AMOUNT = 100
HORSES = 3
MAX_TAGGED = 5  # 札がこれより多いレースは買わない(2歳 1勝クラスなど全馬に札が付くと情報が無い。11/08 ユーザー「札 5 頭までに絞る」)
MAX_RACES = 12
AXIS_V2_FROM = "2026-11-14"  # phase267: この日からの ◎ は予想2(model_kind='v2')の朝の版。前の日は予想1(is_primary=1)のまま
DBS =[ROOT / "keiba.db", ROOT / "keiba_hist.db"]  # テストは差し替える
PRED_DB = ROOT / "keiba.db"


def _conns(paths=None):
    out = []
    for p in (paths or DBS):
        if Path(p).exists():
            out.append(sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True))
    return out


# ---- 読む -----------------------------------------------------------------------------------------
def race_ids(day: str, log_dir: Path | None = None) -> list[str]:
    p = (log_dir or jra_live.LOG_DIR) / f"races_{day}.json"
    if not p.exists():
        return []
    try:
        ids = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return []
    return [str(x) for x in ids] if isinstance(ids, list) else []


def latest_predictions(conn, day: str) -> dict[str, tuple[dict, set]]:
    """{race_id: (probs, 取消の名前の集合)}。その日の primary の予想のうち最新(prediction_id が大きい物)。"""
    out: dict[str, tuple[dict, set]] = {}
    rows = conn.execute("select race_id, probs_json, scratched_json from predictions where race_date=? and is_primary=1 "
                        "order by prediction_id", (day,)).fetchall()
    for rid, pj, sj in rows:
        try:
            probs = json.loads(pj) if pj else {}
            scr = json.loads(sj) if sj else []
        except ValueError:
            continue
        names = {str(s).split("(")[0] for s in scr if s}
        out[rid] = (probs if isinstance(probs, dict) else {}, names)
    return out


def axis_model(day: str) -> str:
    """◎ を読む予想の種類(phase267)。AXIS_V2_FROM からは予想2、前は予想1。"""
    return "v2" if day >= AXIS_V2_FROM else "a1:general"


def morning_top(conn, day: str) -> dict[str, str]:
    """{race_id: ◎ の馬 ID}。その日の**最初**の予想(朝の版)で win が一意の最大の馬。後の予想で変わっても動かさない
    (印の後に足した行は送られないので、買い目を動かすと買えなくなる)。最大が並べば ◎ なし。
    読む予想は axis_model: 予想2 は model_kind だけで引く(is_primary は見ない、phase267 レビュー 1)。予想1 は今までどおり primary。"""
    out: dict[str, str] = {}
    seen = set()
    if axis_model(day) == "v2":
        q = "select race_id, probs_json from predictions where race_date=? and model_kind='v2' order by prediction_id"
    else:
        q = "select race_id, probs_json from predictions where race_date=? and is_primary=1 order by prediction_id"
    for rid, pj in conn.execute(q, (day,)):
        if rid in seen:
            continue
        seen.add(rid)
        try:
            probs = json.loads(pj) if pj else {}
        except ValueError:
            continue
        if not isinstance(probs, dict) or not probs:
            continue
        wins = sorted(((float((v or {}).get("win") or 0), h) for h, v in probs.items()), reverse=True)
        if len(wins) >= 2 and wins[0][0] == wins[1][0]:
            continue
        out[rid] = str(wins[0][1])
    return out


def horses_of(rid: str, probs: dict, scratched: set, meta_dir: Path | None = None) -> list[tuple[int, str]] | None:
    """[(馬番, 馬 ID)](取消を除く)。馬番の出どころは meta だけなので(レビュー 2)、名前の完全一致で全馬が見つかり、
    馬番が 1〜頭数で重ならず、meta の頭数と合うときだけ返す。外れれば None(書かない)。"""
    p = (meta_dir or jra_live.META_DIR) / f"{rid}.json"
    if not p.exists():
        return None
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    mh = [h for h in (meta.get("horses") or []) if h.get("name")]
    by_name = {h["name"]: h.get("num") for h in mh}
    if len(by_name) != len(mh):
        return None  # 同じ名前が 2 頭
    head = (meta.get("race") or {}).get("head_count") or len(mh)
    out = []
    for hid, v in probs.items():
        name = (v or {}).get("name")
        if name in scratched:
            continue
        num = by_name.get(name)
        if not isinstance(num, int) or not 1 <= num <= head:
            return None
        out.append((num, str(hid)))
    nums = [n for n, _ in out]
    if len(set(nums)) != len(nums) or len(mh) != head:
        return None
    return sorted(out)


def prev_runs(conns, hids: list[str], day: str) -> dict[str, tuple[str, int]]:
    """{馬 ID: (前走の race_id, 着順)}。当日より厳密に前で着順のある直前の中央の走(graded_trends.Index.prior と同じ条件)。"""
    out: dict[str, tuple[str, str, int]] = {}
    hids = [h for h in set(hids) if h]
    if not hids:
        return {}
    q = ",".join("?" * len(hids))
    for c in conns:
        try:
            rows = c.execute(f"select e.horse_id, r.date, e.race_id, e.finish_position from entries e join races r on r.race_id = e.race_id "
                             f"where e.horse_id in ({q}) and r.date < ? and e.finish_position is not null", (*hids, day)).fetchall()
        except sqlite3.Error:
            continue
        for hid, d, rid, fin in rows:
            if site_fade.p109.fin_band(fin) is None:
                continue
            cur = out.get(hid)
            if cur is None or (d, rid) > (cur[0], cur[1]):
                out[hid] = (d, rid, int(fin))
    return {h: (rid, fin) for h, (_d, rid, fin) in out.items()}


def up_numbers(conns, horses: list[tuple[int, str]], day: str) -> list[int]:
    """札「上がり好走」(site_fade.up_good)の馬番。"""
    prev = prev_runs(conns, [h for _, h in horses], day)
    ranks = site_fade.l3f_rank_map(conns, [rid for rid, _ in prev.values()])
    out = []
    for num, hid in horses:
        p = prev.get(hid)
        if p and site_fade.up_good(p[1], ranks.get(p[0], {}).get(hid)):
            out.append(num)
    return sorted(out)


def pairs(nums: list[int]) -> list[tuple[int, int]]:
    s = sorted(nums)
    return [(s[i], s[j]) for i in range(len(s)) for j in range(i + 1, len(s))]


# ---- 選ぶ -----------------------------------------------------------------------------------------
def my_rows(day: str) -> list[dict]:
    live, _ = auto.read_plan(day)
    return [r for r in live if r.get("strategy") in STRATEGIES]


def bets_for(ups: list[int], axis: int | None) -> tuple[str, list[tuple[int, int]]] | None:
    """(戦略, 組の並び)。◎ が札なら ◎ → 他の札(2 頭以上)、◎ が札でなければ札 3 頭ちょうどの BOX。どちらでもなければ None。
    札が MAX_TAGGED 頭より多いレースは None。"""
    if len(ups) > MAX_TAGGED:
        return None
    if axis is not None and axis in ups and len(ups) >= 2:
        return AXIS_STRATEGY, [(min(axis, o), max(axis, o)) for o in ups if o != axis]
    if len(ups) == HORSES:
        return STRATEGY, pairs(ups)
    return None


def _past(post: str | None, now: datetime | None, extra_sec: int = 0) -> bool:
    """発走が分かっていて、送る時刻(発走 − send_before_sec)+ extra_sec を過ぎたレース(終わったレースも)。係はそのレースを条件から外す。"""
    if not post or now is None:
        return False
    try:
        t = datetime.fromisoformat(post)
    except ValueError:
        return False
    return t - timedelta(seconds=auto.auto_config()["send_before_sec"]) + timedelta(seconds=extra_sec) <= now


def _in_send_window(post: str | None, now: datetime | None) -> bool:
    """送る窓(送る時刻から late_sec)の中。係はこのレースの自分の行を消さない(11/21 京都 2R: 係が送る 1 秒前に消して 2 点が送られなかった)。"""
    return _past(post, now) and not _past(post, now, auto.auto_config()["late_sec"])


def select_races(day: str, max_races: int = MAX_RACES, conns=None, log_dir: Path | None = None, meta_dir: Path | None = None,
                 pred_conn=None, now: datetime | None = None) -> dict:
    """{"seen", "eligible": {rid: (戦略, 組の並び)}, "chosen": [rid …], "no_numbers", "other_rows"}。
    chosen = 既に計画にある自分のレースで今も条件に入る物(先)+ 新しく条件に入ったレース(発走順、分からない物は後ろ)、max_races まで。
    送る時刻を過ぎたレース(終わったレースも)は条件から外す(計画にあれば drop される)。"""
    rids = race_ids(day, log_dir)
    own = conns is None
    conns = _conns() if own else conns
    own_p = pred_conn is None
    pred_conn = sqlite3.connect(f"file:{PRED_DB.as_posix()}?mode=ro", uri=True) if own_p else pred_conn
    try:
        preds = latest_predictions(pred_conn, day) if rids else {}
        tops = morning_top(pred_conn, day) if rids else {}
        posts = jra_live.post_times(day, log_dir) if log_dir else jra_live.post_times(day)
        eligible: dict[str, tuple[str, list[tuple[int, int]]]] = {}
        no_numbers = no_axis = 0
        for rid in rids:
            pr = preds.get(rid)
            if not pr or _past(posts.get(rid), now):
                continue
            horses = horses_of(rid, pr[0], pr[1], meta_dir)
            if horses is None:
                no_numbers += 1
                continue
            ups = up_numbers(conns, horses, day)
            axis = next((n for n, h in horses if h == tops.get(rid)), None)  # 取消なら horses に無いので None
            no_axis += axis is None  # ◎ が決まらない(予想が無い・並んだ・取消・予想1 の一覧に無い)。phase267 の見張り
            b = bets_for(ups, axis)
            if b:
                eligible[rid] = b
    finally:
        if own:
            for c in conns:
                c.close()
        if own_p:
            pred_conn.close()
    mine = my_rows(day)
    keep = sorted({r["race_id"] for r in mine if r["race_id"] in eligible})
    rest = sorted((posts.get(rid) is None, posts.get(rid) or "", rid) for rid in eligible if rid not in keep)
    chosen = (keep + [rid for _, _, rid in rest])[:max_races]
    live, _ = auto.read_plan(day)
    other = sum(1 for r in live if r.get("strategy") not in STRATEGIES)
    hold = {rid for rid in rids if _in_send_window(posts.get(rid), now)}
    return {"seen": len(rids), "eligible": eligible, "chosen": chosen, "no_numbers": no_numbers, "other_rows": other, "posts": posts,
            "no_axis": no_axis, "axis_model": axis_model(day), "hold": hold}


# ---- 書く -----------------------------------------------------------------------------------------
def counts_path(day: str) -> Path:
    return auto._dir() / f"up_wide_{auto.ipat.ymd(day)}.json"


LOCK_WAIT_SEC = 15  # 係の鍵が取れなければ 1 秒おきにこの秒数まで待ち、だめならその回は書かない(phase244)


def _writer_lock(sleep=time.sleep):
    for i in range(LOCK_WAIT_SEC + 1):
        h = auto.acquire(auto.writer_lock_path())
        if h is not None:
            return h
        if i < LOCK_WAIT_SEC:
            sleep(1.0)
    return None


def plan(day: str, dry: bool = False, max_races: int = MAX_RACES, now=lambda: datetime.now(JST), sleep=time.sleep,
         **kw) -> dict:
    """計画を書く(dry は書かない)。書く間は係の鍵を持つ(phase244 の封が書きかけの計画を読まないように)。"""
    if dry:
        return _plan(day, dry, max_races, now, **kw)
    h = _writer_lock(sleep)
    if h is None:
        return {"at": now().isoformat(timespec="seconds"), "date": day, "dry": dry, "skipped": "lock"}
    try:
        return _plan(day, dry, max_races, now, **kw)
    finally:
        auto.release(h)


def _plan(day: str, dry: bool, max_races: int, now, **kw) -> dict:
    sel = select_races(day, max_races, now=now(), **kw)
    want = {(rid, p, sel["eligible"][rid][0]) for rid in sel["chosen"] for p in sel["eligible"][rid][1]}
    written = skipped = dropped = 0
    for r in my_rows(day):
        try:
            key = (r["race_id"], tuple(sorted(int(x) for x in r["numbers"])), r.get("strategy"))
        except (KeyError, TypeError, ValueError):
            key = None
        if key not in want and r.get("race_id") not in sel["hold"]:
            if not dry:
                auto.drop_plan(day, r["id"], now=now)
            dropped += 1
    for rid, (a, b), strategy in sorted(want):
        post = sel["posts"].get(rid)
        hhmm = post[11:16] if post and len(post) >= 16 else None
        if dry:
            written += 1
            continue
        try:
            auto.add_plan(day, rid, BET_TYPE, [a, b], AMOUNT, strategy=strategy, post=hhmm, now=now)
            written += 1
        except ValueError as e:  # PlanError(重複など)・券種の形
            if "同じ買い目" in str(e):
                skipped += 1
            else:
                raise
    out = {"at": now().isoformat(timespec="seconds"), "date": day, "dry": dry, "seen": sel["seen"], "eligible": len(sel["eligible"]),
           "chosen": len(sel["chosen"]), "axis_races": sum(1 for rid in sel["chosen"] if sel["eligible"][rid][0] == AXIS_STRATEGY),
           "written": written, "skipped": skipped, "dropped": dropped, "no_numbers": sel["no_numbers"], "other_rows": sel["other_rows"],
           "axis_model": sel["axis_model"], "no_axis": sel["no_axis"]}  # phase267: ◎ を読んだ予想と、◎ が決まらなかったレースの数
    if not dry:
        p = counts_path(day)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


# ---- 数える(記述) ---------------------------------------------------------------------------------
def _days(frm: str, to: str):
    d, e = _date.fromisoformat(frm), _date.fromisoformat(to)
    while d <= e:
        yield d.isoformat()
        d += timedelta(days=1)


def report(frm: str, to: str, conns=None) -> dict:
    """分母 = 送って受け付けられた額(result ok・live の intent の額)、分子 = ワイドの払戻 + 返還(結果のあるレースで着順の無い馬を含む組)。
    送らなかった分(自分の戦略の refused)と条件に入ったのに送らなかったレースは別の列。
    買えたか分からない本番の点(result unknown)は分母に入れず、件数と額を別の列に出す(phase243、止めなくなったので)。"""
    own = conns is None
    conns = _conns() if own else conns
    cost = ret = points = hits = refunds = refused = unknown = unknown_cost = 0
    races: set[str] = set()
    eligible = chosen = 0
    by: dict[str, dict] = {s: {"points": 0, "cost": 0, "return": 0, "hits": 0, "unknown": 0} for s in STRATEGIES}
    try:
        for day in _days(frm, to):
            rows = auto.ipat.read_ledger(day)
            amount = {r["key"]: r.get("amount") for r in rows if r.get("kind") == "intent" and r.get("strategy") in STRATEGIES}
            for r in rows:
                s = r.get("strategy")
                if s not in STRATEGIES:
                    continue
                if r.get("kind") == "refused":
                    refused += 1
                if r.get("kind") == "result" and r.get("live") and r.get("status") == "unknown":
                    unknown += 1
                    unknown_cost += int(amount.get(r.get("key")) or 0)
                    by[s]["unknown"] += 1
                if r.get("kind") != "result" or r.get("status") != "ok" or not r.get("live"):
                    continue
                key = r["key"]
                amt = int(amount.get(key) or 0)
                _d, rid, _t, combo, _s = key.split("|")
                a, b = (int(x) for x in combo.split("-"))
                points += 1
                cost += amt
                races.add(rid)
                by[s]["points"] += 1
                by[s]["cost"] += amt
                pay, refund = _payout(conns, rid, a, b)
                got = 0
                if pay:
                    hits += 1
                    by[s]["hits"] += 1
                    got = pay * amt // 100
                elif refund:
                    refunds += 1
                    got = amt
                ret += got
                by[s]["return"] += got
            cp = counts_path(day)
            if cp.exists():
                try:
                    c = json.loads(cp.read_text(encoding="utf-8"))
                    eligible += int(c.get("eligible") or 0)
                    chosen += int(c.get("chosen") or 0)
                except ValueError:
                    pass
    finally:
        if own:
            for c in conns:
                c.close()
    return {"from": frm, "to": to, "races": len(races), "points": points, "cost": cost, "return": ret,
            "roi_pct": round(ret / cost * 100, 1) if cost else None, "hits": hits, "refunds": refunds,
            "refused": refused, "unknown": unknown, "unknown_cost": unknown_cost,
            "eligible": eligible, "chosen": chosen, "not_sent": max(eligible - len(races), 0),
            "by_strategy": {s: {**v, "roi_pct": round(v["return"] / v["cost"] * 100, 1) if v["cost"] else None} for s, v in by.items()}}


def _payout(conns, rid: str, a: int, b: int) -> tuple[int, bool]:
    """(ワイドの払戻(100 円あたり)か 0, 返還か)。結果が無ければ (0, False)。"""
    for c in conns:
        try:
            y = c.execute("select payout_yen from payouts where race_id=? and bet_type='ワイド' and combination=?", (rid, f"{a}-{b}")).fetchone()
            if y and y[0]:
                return int(y[0]), False
            fins = dict(c.execute("select horse_number, finish_position from entries where race_id=?", (rid,)).fetchall())
            if fins and any(f is not None for f in fins.values()):
                return 0, fins.get(a) is None or fins.get(b) is None
        except sqlite3.Error:
            continue
    return 0, False


# ---- 入口 -----------------------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--date", default=datetime.now(JST).date().isoformat())
    p.add_argument("--dry", action="store_true", help="書かない(件数だけ出す)")
    p.add_argument("--max-races", type=int, default=MAX_RACES)
    r = sub.add_parser("report")
    r.add_argument("--from", dest="frm", required=True)
    r.add_argument("--to", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        out = plan(args.date, dry=args.dry, max_races=args.max_races)
        if out["other_rows"]:
            print(f"注意: 当日の計画に他の戦略の行が {out['other_rows']} 件ある。印(arm)の額は全部の合計で決める", file=sys.stderr)
        print(json.dumps(out, ensure_ascii=False))
        return 0
    print(json.dumps(report(args.frm, args.to), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    import no_window  # 画面なし(pythonw)のこのプロセスから起こす子に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
