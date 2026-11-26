"""phase329 入れる前の再生(設計 reports/phase329_weather_slot_design.md 3 章、確認役の指摘 2)。JV-Link は呼ばない。

他の係(phase240・242・246)の記録の行の時刻と、jra_live の発走時刻だけを読み、天候の係の 1 日を秒の刻みで回す。
守る窓・かかるか・待たせ方の分け方は本物の関数(weather_live_run.guard_windows・conflict、hour_move_run.waited_on_me)、
時間割は jvlink_slots.blocked_short(調教の記録は読ませない = 長い方の守り)。他の係は始まりの行から結果の行まで鍵を使うとみる。

  uv run --no-sync python reports/phase329_logs/replay.py   → reports/phase329_logs/replay.json と replay.md
"""
from __future__ import annotations

import bisect
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import hour_move_run as hmr  # noqa: E402
import jvlink_slots  # noqa: E402
import late_odds as lo  # noqa: E402
import weather_live_run as wr  # noqa: E402

DAYS = ("2026-11-14", "2026-11-15", "2026-11-21", "2026-11-22")
FIRST_MINUTES = [f"07:{m:02d}" for m in range(40, 55)]
DURATIONS = (1, 3, 20)
CODES = {"今のコード": {"second": 1, "start_rows": False}, "直したコード": {"second": None, "start_rows": True}}
NO_LOG = ROOT / "reports" / "phase329_logs" / "_no_training_log.jsonl"  # 無いファイル = 調教の記録が読めないときの長い方の守り
OUT = ROOT / "reports" / "phase329_logs"
EVERY = 15  # 分。`--every 10` で 10 分おき(11/28 からの間隔の前の試し、11/26)。出力は replay_10min.json・md、日に 11/23 を足す
if "--every" in sys.argv:
    EVERY = int(sys.argv[sys.argv.index("--every") + 1])
    DAYS = DAYS + ("2026-11-23",)
SUFFIX = "" if EVERY == 15 else f"_{EVERY}min"


def rows_of(path: Path) -> list[dict]:
    rows = [r for r in hmr.hm.read_jsonl(path) if wr._dt(r.get("at")) is not None]
    return sorted(rows, key=lambda r: wr._dt(r["at"]))


def busy_spans(rows: list[dict]) -> list[tuple[datetime, datetime]]:
    """始まりの行から、同じレース・回の次の結果の行まで(結果が無ければ 35 秒)。"""
    open_: dict = {}
    out = []
    for r in rows:
        key = (r.get("race_id"), r.get("slot"), r.get("attempt"))
        t = wr._dt(r["at"])
        if r.get("kind") == "start":
            open_[key] = t
        elif r.get("kind") == "result" and key in open_:
            out.append((open_.pop(key), t))
    out += [(t, t + timedelta(seconds=35)) for t in open_.values()]
    return sorted(out)


class Day:
    def __init__(self, day: str):
        self.day = day
        self.posts = lo.jra_posts(day)
        self.r240 = rows_of(ROOT / "data" / "late_odds" / f"calls_{day}.jsonl")
        self.r242 = rows_of(ROOT / "data" / "late_drop" / f"calls_{day}.jsonl")
        self.r246 = rows_of(ROOT / "data" / "hour_move" / f"calls_{day}.jsonl")
        self.t240 = [wr._dt(r["at"]) for r in self.r240]
        self.t242 = [wr._dt(r["at"]) for r in self.r242]
        self.t246 = [wr._dt(r["at"]) for r in self.r246]
        self.spans = sorted(busy_spans(self.r240) + busy_spans(self.r242) + busy_spans(self.r246))

    def seen(self, tt: datetime):
        f = lambda rows, ts: rows[:bisect.bisect_right(ts, tt)]  # noqa: E731
        return f(self.r240, self.t240), f(self.r242, self.t242), f(self.r246, self.t246)

    def lock_busy(self, tt: datetime) -> bool:
        for a, b in self.spans:
            if a > tt:
                return False
            if a <= tt < b:
                return True
        return False


def one(d: Day, cfg: dict, hm_ops: dict, sched: dict, first: str, second: int, start_rows: bool, dur: int) -> dict:
    hh, mm = map(int, first.split(":"))
    ready = datetime.fromisoformat(f"{d.day}T{hh:02d}:{mm:02d}:00.500000+09:00")
    t0 = wr.slot0_from(ready, {**cfg, "slot_second": second})
    step = timedelta(minutes=EVERY)  # 15 = 入れた最初の開催日の間隔(first_every_min)。--every 10 で次の開催日からの間隔
    end = max(d.posts.values()) + timedelta(minutes=cfg["after_last_post_min"])
    full = {"late": d.r240, "drop": d.r242}
    n_hard = 0
    out = {"slots": 0, "called": 0, "hard": 0, "soft": 0, "skip_training": 0, "skip_other": 0, "stopped_at": None, "hard_rows": []}
    k = 0
    while t0 + k * step <= end:
        at, until = t0 + k * step, t0 + (k + 1) * step
        out["slots"] += 1
        tt, why = at, None
        while tt < until:
            v240, v242, v246 = d.seen(tt)
            why = jvlink_slots.blocked_short(tt.replace(tzinfo=None), sched, log=NO_LOG)
            if why:
                why = "training"
            else:
                others = {"late": v240, "late_active": True, "drop": v242, "drop_active": True}
                w = wr.conflict(tt, wr.guard_windows(d.posts, others, v246, True, cfg, hm_ops, start_rows=start_rows), cfg)
                why = "guard" if w else ("lock" if d.lock_busy(tt) else None)
            if why is None:
                break
            tt += timedelta(seconds=1)
        if why is not None:
            out["skip_training" if why == "training" else "skip_other"] += 1
            k += 1
            continue
        out["called"] += 1
        hf, ht = tt.replace(microsecond=0), (tt + timedelta(seconds=dur)).replace(microsecond=0)  # 行の時刻は秒まで
        hard, soft = hmr.waited_on_me(full, hf, ht, hm_ops)
        lo_t = hf - wr.sec(hm_ops["interfere_margin_sec"])
        soft += [r for r in d.r246 if r.get("kind") == "start" and lo_t <= wr._dt(r["at"]) <= ht]
        out["soft"] += len(soft)
        if hard:
            n_hard += 1
            out["hard"] += 1
            out["hard_rows"].append({"slot_at": at.isoformat(timespec="seconds"), "held_from": hf.isoformat(timespec="seconds"), "hard": hard})
            if n_hard >= int(cfg["interfere_stop_count"]):
                out["stopped_at"] = hf.isoformat(timespec="seconds")
                break
        k += 1
    return out


def main() -> None:
    cfg = wr.load_config()
    hm_ops = wr.load_hm_ops(cfg)
    sched = jvlink_slots.load()
    days = {d: Day(d) for d in DAYS}
    res: dict = {}
    for code, spec in CODES.items():
        second = spec["second"] if spec["second"] is not None else int(cfg["slot_second"])
        for d in DAYS:
            for first in FIRST_MINUTES:
                for dur in DURATIONS:
                    res[f"{code}|{d}|{first}|{dur}"] = one(days[d], cfg, hm_ops, sched, first, second, spec["start_rows"], dur)
    summary: dict = {}
    for code in CODES:
        rs = {k: v for k, v in res.items() if k.startswith(code + "|")}
        summary[code] = {"組み合わせ": len(rs), "困る待たせ方": sum(v["hard"] for v in rs.values()),
                         "困る待たせ方のある組み合わせ": sum(1 for v in rs.values() if v["hard"]),
                         "止まり": sum(1 for v in rs.values() if v["stopped_at"]),
                         "飛ばし(調教の枠)": sum(v["skip_training"] for v in rs.values()),
                         "飛ばし(ほか)": sum(v["skip_other"] for v in rs.values()),
                         "困らない方の待たせ方": sum(v["soft"] for v in rs.values()),
                         "止まった日": dict(Counter(k.split("|")[1] for k, v in rs.items() if v["stopped_at"]))}
    worse = [k for k, v in res.items() if k.startswith("直したコード|")
             and v["skip_training"] > res[k.replace("直したコード", "今のコード")]["skip_training"]]
    new = summary["直したコード"]
    passed = new["困る待たせ方"] == 0 and new["止まり"] == 0 and new["飛ばし(ほか)"] == 0 and not worse
    out = {"made_at": datetime.now().astimezone().isoformat(timespec="seconds"), "config_sha256": cfg["_sha256"], "days": list(DAYS),
           "posts": {d: len(days[d].posts) for d in DAYS}, "rows": {d: [len(days[d].r240), len(days[d].r242), len(days[d].r246)] for d in DAYS},
           "line": "直したコードで 困る待たせ方 0・止まり 0・飛ばし(ほか)0、調教の枠の飛ばしは今のコードより増えない", "passed": passed,
           "training_worse": worse, "summary": summary, "results": res}
    out["every_min"] = EVERY
    (OUT / f"replay{SUFFIX}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["| | " + " | ".join(CODES) + " |", "|---|" + "---|" * len(CODES)]
    for key in summary["今のコード"]:
        lines.append(f"| {key} | " + " | ".join(str(summary[c][key]) for c in CODES) + " |")
    (OUT / f"replay{SUFFIX}.md").write_text("\n".join(lines) + f"\n\n合格: {passed}\n", encoding="utf-8")
    print(json.dumps({"passed": passed, "posts": out["posts"], "summary": summary, "training_worse": worse[:5]}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
