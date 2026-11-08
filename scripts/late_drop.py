"""phase242: 締切直前の急落に乗る自動投票の仕組み(設計 reports/phase242_late_drop_bet_design.md)。既定は買わない。

  python scripts/late_drop.py run [--date D]         常駐(タスク keiba-late-drop が 09:00〜16:30 の 30 分おきに起こす)。中央の全レースで
                                                     0B31・0B32・0B34 を発走 10 分前ごろ(T10)と締切の 45〜40 秒前(TL)に呼び、
                                                     10 分前から 2/3 以下に下がった馬・組を選んで送る(印が無ければ dry の行だけ)
  python scripts/late_drop.py arm --date D --cap N  この戦い方の印(ユーザーが自分の PowerShell で打つ。設定のハッシュを書く)
  python scripts/late_drop.py disarm --date D
  python scripts/late_drop.py counts [--date D]     呼び出し・決めた数・選んだ点と送る点の数(結果は読まない)

本番は IPAT の印(data/ipat/armed_<日>.json)とこの印の両方があり、STOP が無く、Claude Code の環境でないときだけ。
送るのは ipat_buy.place() に 1 点ずつ(守りは変えない)。本番の初期値は 1 レース単勝 1 点(config の live)。
phase240(late_odds.py)は変えず値も使わない。その呼び出しの記録を読んで順を譲る(TL はそのレースの T2 の 1 回目が ok の後だけ、
呼ぶ間に phase240 の他の回の窓にかからない)。1 本だけ(data/late_drop/run.lock)。Claude は arm・本物の run を起こさない。
記録は data/late_drop/calls_<日>.jsonl(1 回に開始と結果の 2 行)・decisions_<日>.jsonl・raw/<日>/(git の外)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import ipat_buy as ipat  # noqa: E402  phase186 の守り(変えない)
import jvlink_lock  # noqa: E402
import jvlink_slots  # noqa: E402
import late_odds as lo  # noqa: E402  phase240(読むだけ: 発走時刻・呼び出しの記録)
from jvodds import fetch as jf  # noqa: E402
from jvodds import o1, o2, o4  # noqa: E402

CONFIG = ROOT / "config" / "late_drop.json"
BASE = ROOT / "data" / "late_drop"
PS_MULTI = ROOT / "scripts" / "jvodds" / "jv_rt_multi.ps1"
WHO = "late_drop(phase242)"
STRATEGY = "late_drop"
TYPES = ("TANSYO", "UMAREN", "UMATAN")
SPEC_OF = {"TANSYO": "0B31", "UMAREN": "0B32", "UMATAN": "0B34"}
JST = jf.JST
CLOSE_BEFORE = timedelta(minutes=1)  # 即PAT の締切は発走 1 分前
SCRATCHED = ("scratched_before", "scratched_after")
AGENT_ENV = "CLAUDECODE"  # Claude Code のシェルに付く(phase241)。あれば run・arm は動かず、送りも dry


def sec(x: float) -> timedelta:
    return timedelta(seconds=x)


# ---- 設定・記録 -------------------------------------------------------------------------------
def load_config(path: Path = CONFIG) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def config_sha(path: Path = CONFIG) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def calls_path(day: str, base: Path = BASE) -> Path:
    return base / f"calls_{day}.jsonl"


def decisions_path(day: str, base: Path = BASE) -> Path:
    return base / f"decisions_{day}.jsonl"


def arm_path(day: str, base: Path = BASE) -> Path:
    return base / f"arm_{day}.json"


def status_path(base: Path = BASE) -> Path:
    return base / "status.json"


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


def append_jsonl(p: Path, row: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _at(r: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(r.get("at")))
    except ValueError:
        return None


# ---- phase240 の記録(読むだけ)--------------------------------------------------------------------
def late_state(day: str) -> tuple[list[dict], bool]:
    """(phase240 の呼び出しの記録, その日 phase240 が動いていないか = STOP・stopped・その日の行が無い)。値は使わない。"""
    rows = lo.read_rows(day)
    inactive = (lo.BASE / "STOP").exists() or bool(lo.stopped_today(day)) or not rows
    return rows, inactive


def late_index(lrows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    """phase240 の結果の行 {(race_id, "T10"/"T2"): [行(書かれた順)]}。"""
    out: dict = {}
    for r in lrows:
        if r.get("kind") == "result":
            out.setdefault((str(r.get("race_id")), str(r.get("slot"))), []).append(r)
    return out


# ---- 予定 -----------------------------------------------------------------------------------
def my_results(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    out: dict = {}
    for r in rows:
        if r.get("kind") == "result":
            out.setdefault((r["race_id"], r["slot"]), []).append(r)
    return out


def t10_ok(res: list[dict]) -> dict | None:
    """使える T10 の結果の行(ok か partial の最後)。"""
    good = [r for r in res if r.get("class") in ("ok", "partial")]
    return good[-1] if good else None


def plan_actions(posts: dict[str, datetime], rows: list[dict], late: tuple[list[dict], bool], decided: set[str], cfg: dict,
                 now: datetime) -> tuple[list[dict], list[str], list[str]]:
    """(まだの回, T10 が取れずに決められないレース, phase240 の T2 の取り直しに譲るレース)。
    回は始められる最後の時刻の早い順。TL の start が None = phase240 の T2 の 1 回目の行を待っている。"""
    done = my_results(rows)
    lrows, inactive = late
    lidx = late_index(lrows)
    c10, ctl = cfg["t10"], cfg["tl"]
    out, no_t10, yield_tl = [], [], []
    for rid, post in posts.items():
        if rid in decided:
            continue
        res10 = done.get((rid, "T10"), [])
        ok10 = t10_ok(res10)
        until10 = post + sec(c10["until_sec"])
        if ok10 is None:
            if len(res10) >= c10["tries"] or (res10 and now > until10):
                no_t10.append(rid)
                continue
            start = post + sec(c10["start_sec"])
            l10 = lidx.get((rid, "T10"))
            if l10 and _at(l10[0]) is not None:
                start = min(start, max(_at(l10[0]), post + sec(c10["after_late_odds_from_sec"])))
            out.append({"race_id": rid, "slot": "T10", "attempt": len(res10) + 1, "post": post, "start": start, "until": until10,
                        "missed": now > until10})
            continue
        if done.get((rid, "TL")):
            continue  # TL は 1 回だけ(決めは run が続きから)
        until = post + sec(ctl["until_sec"])
        if inactive:
            start = post + sec(ctl["start_sec"])
        else:
            l2 = lidx.get((rid, "T2"))
            if not l2:
                start = None  # phase240 の T2 の 1 回目の行を待つ
            elif l2[0].get("class") == "ok" and _at(l2[0]) is not None:
                start = max(_at(l2[0]), post + sec(ctl["after_late_odds_from_sec"]))
            else:
                yield_tl.append(rid)  # 1 回目が ok でない → phase240 は [−95, −80] に取り直す。潰さない
                continue
        out.append({"race_id": rid, "slot": "TL", "attempt": 1, "post": post, "start": start, "until": until, "missed": now > until})
    out.sort(key=lambda a: (a["until"], a["start"] or a["until"]))
    return out, no_t10, yield_tl


def windows(posts: dict[str, datetime], late: tuple[list[dict], bool], decided: set[str], cfg: dict, me: str,
            slot: str) -> list[tuple[datetime, datetime, str]]:
    """lock を持ってはいけない窓。phase240 の各回の 1 回目(その行が出たら外す)と取り直し(1 回目が ok でなく 2 回目がまだのとき)、
    T10 の呼び出しのときは、この仕組みの他のレースの TL と送り(決め終えたレースは外す)。"""
    g = cfg["guard"]
    lrows, inactive = late
    lidx = late_index(lrows)
    out = []
    for rid, post in posts.items():
        if not inactive:
            for name, s240 in (("late_t10", "T10"), ("late_t2", "T2")):
                res = lidx.get((rid, s240), [])
                if not res:
                    lo_s, hi_s, what = *g[name], "1 回目"
                elif res[0].get("class") != "ok" and len(res) < 2:
                    lo_s, hi_s, what = *g[name + "_retry"], "取り直し"
                else:
                    continue
                out.append((post + sec(lo_s), post + sec(hi_s), f"{rid} の phase240 {s240} の{what}"))
        if slot == "T10" and rid != me and rid not in decided:
            lo_s, hi_s = g["own_tl"]
            out.append((post + sec(lo_s), post + sec(hi_s), f"{rid} のこの仕組みの TL と送り"))
    return out


def conflict(t: datetime, wins: list[tuple[datetime, datetime, str]], cfg: dict) -> str | None:
    """今始めた呼び出しが最長(worst_call_sec)続いたとき、どれかの窓にかかるか。"""
    end = t + sec(cfg["worst_call_sec"])
    for a, b, why in wins:
        if t < b and end > a:
            return why
    return None


def make_blocked(day: str, a: dict, posts: dict[str, datetime], decided: set[str], cfg: dict, now, late=late_state,
                 short=jvlink_slots.blocked_short):
    """jvlink_lock.hold に渡す判定。lock を待つ 1 秒ごとに、時間割と守る窓を見直す(reviewer 2)。"""
    def blocked(t_local):
        why = short(t_local)
        if why:
            return why
        w = conflict(now(), windows(posts, late(day), decided, cfg, a["race_id"], a["slot"]), cfg)
        return f"守る窓: {w}" if w else None
    return blocked


# ---- 1 回の呼び出し(3 券種)---------------------------------------------------------------------
def classify_spec(s: dict, ss: dict) -> str:
    if s.get("exception") or s.get("init_rc") != 0 or ss.get("exception"):
        return "perm"
    rc = ss.get("open_rc")
    if rc == 0:
        return "ok"
    if rc is None or rc in jf.OPEN_TEMP or rc in jf.NO_DATA:
        return "temp"
    return "perm"


def overall_class(s: dict, specs: dict[str, dict]) -> str:
    if s.get("exception") or s.get("init_rc") != 0:
        return "perm"
    cs = [v["class"] for v in specs.values()]
    if all(c == "ok" for c in cs):
        return "ok"
    if any(c == "ok" for c in cs):
        return "partial"
    if any(c == "temp" for c in cs):
        return "temp"
    return "perm"


PARSERS = {"0B31": o1.parse_o1, "0B32": o2.parse_o2, "0B34": o4.parse_o4}


def parse_spec(spec: str, raw: Path, post: datetime) -> dict:
    """最新の中間の発表(区分 1)。odds は普通の値だけ(上限・無投票・取消を除く)。読めなければ空。"""
    if not raw.exists():
        return {}
    best = None
    for line in raw.read_text(encoding="cp932", errors="replace").splitlines():
        if "\t" not in line:
            continue
        try:
            r = PARSERS[spec](line.split("\t", 1)[1])
        except o1.ParseError:
            continue
        if r.data_kind == "1" and r.announced_at and (best is None or r.announced_at > best.announced_at):
            best = r
    if best is None:
        return {}
    if spec == "0B31":
        items = [(str(n), v) for n, v, _p in best.win]
        sale, sold = best.win_sale, best.win_sold
    else:
        items = [(k, v) for k, v, _p in best.pairs]
        sale, sold = best.sale_flag, best.sold
    return {"latest": best.announced_at,
            "latest_minus_post_min": round((datetime.fromisoformat(best.announced_at) - post).total_seconds() / 60, 1),
            "n_runners": best.n_runners, "sale": sale, "sold": sold,
            "odds": {k: v.value for k, v in items if v.flag == "ok"},
            "scratched": sorted(k for k, v in items if v.flag in SCRATCHED)}


def popen_multi(key: str, prefix: Path, summary: Path, specs: list[str]):
    return subprocess.Popen([jf.PS32, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(PS_MULTI),
                             "-Key", key, "-RawPrefix", str(prefix), "-SummaryPath", str(summary), "-Specs", ",".join(specs)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def poll_sleep(cfg: dict, sleep=time.sleep):
    """jvlink_lock.hold の待ちを cfg の秒(1 秒)刻みにする(hold は min(30, 残り) を渡してくる)。"""
    step = float(cfg["lock_poll_sec"])
    return lambda s: sleep(max(0.0, min(step, s)))


def call_once(day: str, a: dict, cfg: dict, base: Path = BASE, now=lambda: datetime.now(JST), popen=popen_multi,
              hold=jvlink_lock.hold, blocked=jvlink_slots.blocked_short, target=None, sleep=time.sleep) -> dict:
    """1 回分。開始の行 → (TARGET・lock・時間割と守る窓)→ 0B31・0B32・0B34 → 結果の行。結果の行を返す。"""
    if target is None:
        from jvhist.target_src import target_running as target
    rid, slot, post = a["race_id"], a["slot"], a["post"]
    key = o1.rt_key(rid, day)
    base_row = {"race_id": rid, "slot": slot, "attempt": a["attempt"], "post": post.isoformat()}
    append_jsonl(calls_path(day, base), {"kind": "start", **base_row, "at": _iso(now())})

    def result(cls: str, why: str | None = None, **kw) -> dict:
        row = {"kind": "result", **base_row, "at": _iso(now()), "class": cls, "why": why, "called": False, **kw}
        append_jsonl(calls_path(day, base), row)
        return row
    tr = target()
    if tr is None or tr:
        return result("skipped", "TARGET が動いている" if tr else "TARGET が動いているか確かめられない")
    t0 = now()
    stem = f"{rid}_{slot}_{a['attempt']}_{t0:%H%M%S}"
    folder = base / "raw" / day
    prefix, summ = folder / stem, folder / f"{stem}.summary.json"
    folder.mkdir(parents=True, exist_ok=True)
    specs = [SPEC_OF[t] for t in TYPES]
    try:
        with hold(WHO, until=lo._local_naive(a["until"]), blocked=blocked, sleep=poll_sleep(cfg, sleep)) as h:
            called_at = now()
            if called_at > a["until"]:
                return result("skipped", "lock を待つ間に始められる時刻を過ぎた")
            p = popen(key, prefix, summ, specs)
            try:
                h.note_child(p.pid)
            except Exception:  # noqa: BLE001 - pid を書けなくても呼び出しは続ける
                pass
            try:
                p.wait(timeout=cfg["call_timeout_sec"])
            except subprocess.TimeoutExpired:
                p.kill()
                return result("timeout", f"{cfg['call_timeout_sec']} 秒で終わらない", called=True, called_at=_iso(called_at))
    except jvlink_lock.LockBusy as exc:
        return result("skipped", str(exc)[:200])
    ended = now()
    s = json.loads(summ.read_text(encoding="utf-8")) if summ.exists() else {"exception": "summary が無い(PowerShell が落ちた)"}
    out = {}
    for spec in specs:
        ss = (s.get("specs") or {}).get(spec) or {}
        cls = classify_spec(s, ss)
        parsed = parse_spec(spec, Path(f"{prefix}_{spec}.txt"), post) if cls == "ok" else {}
        why = None
        if cls == "ok" and not parsed:
            cls, why = "temp", "中間の発表のレコードが無い"
        out[spec] = {"class": cls, "why": why, "open_rc": ss.get("open_rc"), "read_rc": ss.get("read_rc"), **parsed}
    return result(overall_class(s, out), None, called=True, called_at=_iso(called_at),
                  sec_to_close=round((post - CLOSE_BEFORE - called_at).total_seconds()),
                  sec_to_close_end=round((post - CLOSE_BEFORE - ended).total_seconds()),
                  init_rc=s.get("init_rc"), exception=s.get("exception"), raw=prefix.relative_to(base).as_posix(), specs=out)


# ---- 急落の見つけ方 -------------------------------------------------------------------------------
def _tenth(x: float) -> int:
    return int(round(x * 10))


def detect(t10: dict, tl: dict, cfg: dict) -> dict:
    """券種ごとに {why, n, cands(上位 10), chosen}。why があればその券種は決めない。"""
    out = {}
    lo_m, hi_m = cfg["valid"]["t10_announced_min"]
    num, den = cfg["drop"]["num"], cfg["drop"]["den"]
    for t in TYPES:
        spec = SPEC_OF[t]
        a = (t10.get("specs") or {}).get(spec) or {}
        b = (tl.get("specs") or {}).get(spec) or {}
        why = None
        if a.get("class") != "ok" or b.get("class") != "ok":
            why = "取れていない"
        elif not lo_m <= a["latest_minus_post_min"] <= hi_m:
            why = "10 分前の発表が範囲の外"
        elif b["latest_minus_post_min"] < cfg["valid"]["tl_announced_min_from"]:
            why = "締切前の発表が古い"
        elif a.get("n_runners") != b.get("n_runners"):
            why = "出走頭数が変わった"
        elif a.get("scratched") != b.get("scratched"):
            why = "取消の印が変わった"
        elif b.get("sale") != "7":
            why = "発売の印が 7 でない"
        cands = []
        if why is None:
            top = cfg["max_t10_odds"][t]
            for k, v10 in a["odds"].items():
                vl = b["odds"].get(k)
                if vl is None or v10 > top:
                    continue
                if _tenth(vl) * den <= _tenth(v10) * num:
                    cands.append({"key": k, "t10": v10, "tl": vl, "ratio": round(vl / v10, 4)})
            cands.sort(key=lambda c: (c["ratio"], c["tl"], c["key"]))
        out[t] = {"why": why, "n": len(cands), "cands": cands[:10], "chosen": cands[:cfg["per_race"][t]]}
    return out


def to_bets(day: str, rid: str, post: datetime, det: dict, cfg: dict) -> list[ipat.Bet]:
    out = []
    for t in TYPES:
        for c in det[t]["chosen"]:
            nums = (int(c["key"]),) if t == "TANSYO" else tuple(int(x) for x in c["key"].split("-"))
            out.append(ipat.Bet(day, rid, t, nums, int(cfg["amount"]), STRATEGY, post.isoformat()))
    return out


def live_bets(bets: list[ipat.Bet], cfg: dict) -> list[ipat.Bet]:
    """本番で送る点(券種は live.types、1 レース live.max_points_per_race 点まで。券種の並びは TYPES の順)。"""
    lv = cfg["live"]
    return [b for b in bets if b.bet_type in lv["types"]][: int(lv["max_points_per_race"])]


def bet_view(b: ipat.Bet) -> dict:
    return {"type": b.bet_type, "nums": list(b.numbers), "amount": b.amount, "key": b.key()}


# ---- 送り方 ---------------------------------------------------------------------------------------
def read_arm(day: str, base: Path = BASE) -> dict | None:
    p = arm_path(day, base)
    if not p.exists():
        return None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return obj if isinstance(obj, dict) and obj.get("date") == day else None


def live_state(day: str, base: Path = BASE, cfg_path: Path = CONFIG, env=None) -> tuple[bool, str | None, int | None]:
    """(本番か、dry の理由、この戦い方の 1 日の上限)。どれかが欠ければ dry(place を呼ばない)。"""
    env = os.environ if env is None else env
    if env.get(AGENT_ENV):
        return False, "Claude Code の環境(送らない)", None
    if (base / "STOP").exists():
        return False, "late_drop の STOP がある", None
    if ipat.STOP.exists():
        return False, "IPAT の STOP がある", None
    icfg = ipat.load_config()
    if ipat.armed_cap(day, icfg) is None:
        return False, "IPAT の印が無い", None
    arm = read_arm(day, base)
    if arm is None:
        return False, "この戦い方の印が無い", None
    if arm.get("config_sha256") != config_sha(cfg_path):
        return False, "印の後に設定が変わった", None
    cap = arm.get("cap")
    if not (isinstance(cap, int) and not isinstance(cap, bool) and 100 <= cap <= icfg["day_max"]):
        return False, "この戦い方の印の上限が読めない", None
    return True, None, cap


def strategy_spent(day: str, ledger=None) -> int:
    rows = (ledger or ipat.read_ledger)(day)
    return sum(int(r.get("amount") or 0) for r in rows
               if r.get("kind") == "intent" and r.get("live") is True and r.get("strategy") == STRATEGY)


def decide(day: str, rid: str, post: datetime, t10_row: dict, tl_row: dict, cfg: dict, base: Path = BASE,
           now=lambda: datetime.now(JST), place=None, cred=None, sleep=time.sleep, cfg_path: Path = CONFIG, ledger=None,
           env=None) -> dict:
    """決めの行を先に書き(1 レース 1 回)、本番なら 1 点ずつ place に渡して、送った結果の行を書く。決めの行を返す。"""
    t = now()
    det = detect(t10_row, tl_row, cfg)
    chosen = to_bets(day, rid, post, det, cfg)
    send = live_bets(chosen, cfg)
    row = {"kind": "decision", "race_id": rid, "post": post.isoformat(), "at": _iso(t),
           "tl_sec_to_close": tl_row.get("sec_to_close"), "tl_sec_to_close_end": tl_row.get("sec_to_close_end"), "types": det,
           "chosen": [bet_view(b) for b in chosen], "send": [bet_view(b) for b in send]}
    send_by = post + sec(cfg["send_by_sec"])
    if not send:
        row.update(mode="none", why="急落なし" if not chosen else "送る券種の点が無い")
    else:
        live, why, cap = live_state(day, base, cfg_path, env)
        if not live:
            row.update(mode="dry", why=why)
        elif t > send_by:
            row.update(mode="late", why="送る時刻を過ぎた")
        else:
            row.update(mode="live", why=None, cap=cap)
    append_jsonl(decisions_path(day, base), row)
    if row["mode"] != "live":
        return row
    left = row["cap"] - strategy_spent(day, ledger)
    keep = []
    for b in send:
        if b.amount <= left:
            keep.append(b)
            left -= b.amount
    results: list[dict] = []
    if keep:
        if cred is None:
            import ipat_auto  # 本番のときだけ(DPAPI の認証)
            cred = ipat_auto.load_cred
        e = {**(os.environ if env is None else env), **(cred() or {})}  # プロセスの環境には出さない。place → ipatgo の引数にするだけ
        put = place or ipat.place
        gap = float(ipat.load_config()["gap_sec"])
        for i, b in enumerate(keep):
            if i:
                sleep(gap)  # 続けて送るときは 1 秒あける(IPATGO の説明書、place の gap と同じ)
            res = None
            while now() <= send_by:  # 各点の前に打ち切りを見る(reviewer 1)
                res = put([b], env=e)
                if res and res[0].get("kind") == "refused" and res[0].get("reason") == "lock":
                    sleep(1.0)  # 他の送り手が ipat.lock を持っている(place は台帳に書かずに返す)
                    res = None
                    continue
                break
            if res is None:
                results += [{"key": x.key(), "kind": "skipped", "reason": "送る時刻を過ぎた"} for x in keep[i:]]
                break
            results += res
            if ipat.STOP.exists():
                break  # 買えたか分からない → place が STOP を書いた。残りは送らない
    append_jsonl(decisions_path(day, base), {
        "kind": "sent", "race_id": rid, "at": _iso(now()), "sent": len(keep), "over_cap": len(send) - len(keep),
        "results": [{k: x.get(k) for k in ("key", "kind", "status", "reason", "rc", "sec", "sec_to_deadline")} for x in results]})
    return row


# ---- 常駐 -----------------------------------------------------------------------------------------
def stopped_today(day: str, base: Path = BASE) -> str | None:
    p = status_path(base)
    if not p.exists():
        return None
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    return s.get("why") if s.get("day") == day and s.get("state") == "stopped" else None


def stop_day(day: str, why: str, base: Path = BASE, now=lambda: datetime.now(JST)) -> None:
    base.mkdir(parents=True, exist_ok=True)
    status_path(base).write_text(json.dumps({"day": day, "state": "stopped", "why": why, "at": _iso(now())}, ensure_ascii=False),
                                 encoding="utf-8")


def _none_row(day: str, rid: str, post: datetime, why: str, base: Path, t: datetime) -> None:
    append_jsonl(decisions_path(day, base), {"kind": "decision", "race_id": rid, "post": post.isoformat(), "at": _iso(t),
                                             "mode": "none", "why": why, "chosen": [], "send": []})


def run(day: str, cfg: dict | None = None, base: Path = BASE, now=lambda: datetime.now(JST), sleep=time.sleep,
        post_times=None, call=call_once, decide_fn=decide, late=late_state, max_loops: int | None = None) -> dict:
    cfg = cfg or load_config()
    summary = {"day": day, "calls": 0, "decisions": 0, "end": None}
    hh, mm = map(int, cfg["wait_posts_until"].split(":"))
    loops = 0
    last_end: datetime | None = None
    while True:
        loops += 1
        if max_loops is not None and loops > max_loops:
            summary["end"] = "max_loops"
            return summary
        if (base / "STOP").exists():
            summary["end"] = "STOP"
            return summary
        why = stopped_today(day, base)
        if why:
            summary["end"] = f"その日は止めた: {why}"
            return summary
        posts = lo.jra_posts(day, post_times)
        t = now()
        if not posts:
            if t >= t.replace(hour=hh, minute=mm, second=0, microsecond=0):
                summary["end"] = "中央の開催が無い(発走時刻の記録が無い)"
                return summary
            sleep(300)
            continue
        rows = read_jsonl(calls_path(day, base))
        lstate = late(day)
        decided = {r["race_id"] for r in read_jsonl(decisions_path(day, base)) if r.get("kind") == "decision"}
        mine = my_results(rows)
        for rid, post in posts.items():  # TL は済んだが決めの行が無い(決める前に落ちた)→ 続きから決める
            tl = mine.get((rid, "TL"))
            if rid in decided or not tl:
                continue
            t10 = t10_ok(mine.get((rid, "T10"), []))
            if t10 is not None and tl[-1].get("class") in ("ok", "partial"):
                decide_fn(day, rid, post, t10, tl[-1], cfg, base=base, now=now)
            else:
                _none_row(day, rid, post, "締切前が取れなかった", base, t)
            decided.add(rid)
            summary["decisions"] += 1
        todo, no_t10, yield_tl = plan_actions(posts, rows, lstate, decided, cfg, t)
        for rid, why in [(r, "10 分前が取れなかった") for r in no_t10] + [(r, "phase240 の T2 の取り直しに譲った") for r in yield_tl]:
            _none_row(day, rid, posts[rid], why, base, t)
            decided.add(rid)
            summary["decisions"] += 1
        for a in [a for a in todo if a["missed"]]:
            append_jsonl(calls_path(day, base), {"kind": "result", "race_id": a["race_id"], "slot": a["slot"], "attempt": a["attempt"],
                                                 "post": a["post"].isoformat(), "at": _iso(t), "class": "skipped",
                                                 "why": "始められる時刻を過ぎた", "called": False})
            if a["slot"] == "TL":
                _none_row(day, a["race_id"], a["post"], "締切前を始められる時刻を過ぎた" if a["start"] else
                          "phase240 の T2 の行を待つ間に始められる時刻を過ぎた", base, t)
                decided.add(a["race_id"])
        todo = [a for a in todo if not a["missed"]]
        if not todo:
            if not [rid for rid in posts if rid not in decided]:
                summary["end"] = "その日のレースは全部済み"
                return summary
            sleep(1.0)
            continue
        if sum(1 for r in rows if r.get("kind") == "result" and r.get("called")) >= cfg["day_cap"]:
            summary["end"] = f"1 日 {cfg['day_cap']} 回の上限"
            return summary
        due = [a for a in todo if a["start"] is not None and a["start"] <= t]
        a = min((x for x in due if x["slot"] == "TL"), key=lambda x: x["until"], default=None)
        if a is None:
            c10 = [x for x in due if x["slot"] == "T10"]
            gap_ok = last_end is None or (t - last_end).total_seconds() >= cfg["min_gap_sec"]
            if c10 and gap_ok:
                first = min(c10, key=lambda x: x["until"])
                if conflict(t, windows(posts, lstate, decided, cfg, first["race_id"], "T10"), cfg) is None:
                    a = first
        if a is None:
            early = [x["post"] + sec(cfg["tl"]["after_late_odds_from_sec"]) for x in todo if x["slot"] == "TL"]
            near = any(e <= t for e in early)  # phase240 の T2 の行で TL が始まりうる間は 1 秒ごとに見る
            nxt = min([x["start"] for x in todo if x["start"] is not None] + [e for e in early if e > t] + [t + sec(cfg["idle_sleep_sec"])])
            wait = 1.0 if (near or due) else max(1.0, min((nxt - t).total_seconds(), cfg["idle_sleep_sec"]))
            sleep(wait)
            continue
        blk = make_blocked(day, a, posts, decided, cfg, now, late=late)
        row = call(day, a, cfg, base=base, now=now, blocked=blk)
        last_end = now()
        summary["calls"] += bool(row.get("called"))
        if a["slot"] == "TL":
            t10 = t10_ok(my_results(read_jsonl(calls_path(day, base))).get((a["race_id"], "T10"), []))
            if row["class"] in ("ok", "partial") and t10 is not None:
                decide_fn(day, a["race_id"], a["post"], t10, row, cfg, base=base, now=now)
            else:
                _none_row(day, a["race_id"], a["post"], "締切前が取れなかった", base, now())
            summary["decisions"] += 1
        if row["class"] == "perm":
            stop_day(day, f"恒久的な失敗(init {row.get('init_rc')}・{row.get('exception')})", base, now)
        elif row["class"] == "timeout":
            called = [r for r in read_jsonl(calls_path(day, base)) if r.get("kind") == "result" and r.get("called")]
            k = cfg["timeouts_to_stop"]
            if len(called) >= k and all(r["class"] == "timeout" for r in called[-k:]):
                stop_day(day, f"時間切れが {k} 回続いた", base, now)


def run_main(day: str, base: Path = BASE, env=None, runner=run, out=print) -> int:
    """run の入口: Claude Code の環境では動かない。1 本だけ(run.lock、ipat_auto.acquire と同じ作り、reviewer 5)。"""
    env = os.environ if env is None else env
    if env.get(AGENT_ENV):
        out("Claude Code のシェルからは動かさない(タスク keiba-late-drop が起こす)。何もしなかった。")
        return 1
    import ipat_auto
    h = ipat_auto.acquire(base / "run.lock")
    if h is None:
        out("もう 1 本動いている(data/late_drop/run.lock)。何もしなかった。")
        return 0
    try:
        out(json.dumps(runner(day), ensure_ascii=False))
    finally:
        ipat_auto.release(h)
    return 0


# ---- 印(ユーザー)・数える ----------------------------------------------------------------------------
def arm(day: str, cap: int, base: Path = BASE, now=lambda: datetime.now(JST), cfg_path: Path = CONFIG) -> dict:
    ipat.ymd(day)
    icfg = ipat.load_config()
    if not 100 <= cap <= icfg["day_max"] or cap % 100:
        raise ValueError(f"上限は 100〜{icfg['day_max']} 円の 100 円単位")
    obj = {"date": day, "cap": int(cap), "config_sha256": config_sha(cfg_path), "at": _iso(now())}
    base.mkdir(parents=True, exist_ok=True)
    arm_path(day, base).write_text(json.dumps(obj), encoding="utf-8")
    return obj


def disarm(day: str, base: Path = BASE) -> bool:
    p = arm_path(day, base)
    if p.exists():
        p.unlink()
        return True
    return False


def counts(base: Path = BASE, day: str | None = None) -> dict:
    days = [day] if day else sorted(p.stem.split("_", 1)[1] for p in base.glob("calls_*.jsonl"))
    out = {}
    for d in days:
        rows = [r for r in read_jsonl(calls_path(d, base)) if r.get("kind") == "result"]
        by: dict = {}
        for r in rows:
            k = f"{r.get('slot')}:{r.get('class')}"
            by[k] = by.get(k, 0) + 1
        spec_ok = {s: sum(1 for r in rows if ((r.get("specs") or {}).get(s) or {}).get("class") == "ok") for s in SPEC_OF.values()}
        tl = sorted(r["sec_to_close_end"] for r in rows if r.get("slot") == "TL" and r.get("sec_to_close_end") is not None)
        modes: dict = {}
        points: dict = {}
        for r in read_jsonl(decisions_path(d, base)):
            if r.get("kind") != "decision":
                continue
            modes[r.get("mode")] = modes.get(r.get("mode"), 0) + 1
            for part in ("chosen", "send"):
                for b in r.get(part) or []:
                    k = f"{part}:{b['type']}"
                    points[k] = points.get(k, 0) + 1
        out[d] = {"results": by, "spec_ok": spec_ok, "tl_sec_to_close_end_min": tl[0] if tl else None,
                  "tl_sec_to_close_end_median": tl[len(tl) // 2] if tl else None, "decisions": modes, "points": points}
    return out


def main(argv: list[str] | None = None, env=None) -> int:
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--date")
    a = sub.add_parser("arm")
    a.add_argument("--date", required=True)
    a.add_argument("--cap", type=int, required=True)
    d = sub.add_parser("disarm")
    d.add_argument("--date", required=True)
    c = sub.add_parser("counts")
    c.add_argument("--date")
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return run_main(args.date or datetime.now(JST).date().isoformat(), env=env)
    if args.cmd == "arm":
        if env.get(AGENT_ENV):
            print("印はユーザーが自分の PowerShell の窓か端末パネルで打つ(Claude Code のシェルからは作らない)。何もしなかった。")
            return 1
        print(json.dumps(arm(args.date, args.cap), ensure_ascii=False))
        return 0
    if args.cmd == "disarm":
        print("消した" if disarm(args.date) else "印は無かった")
        return 0
    print(json.dumps(counts(day=args.date), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    import no_window  # 子の PowerShell に黒い画面を出さない(11/08)
    no_window.install()
    sys.exit(main())
