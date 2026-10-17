"""取得の停止の診断(phase76、ユーザーの方針 2026-10-17 の 3)。網羅の規則とは別の診断の情報で、NULL を除いたり主の判定の対象を
変えたりしない。取得のログ(fetch_log.jsonl)を読むだけ。

- 枠ごと・種類(SLOP = 坂路 HC、WOOD = ウッド WC)ごとの状態: 取得の回の「終了」の行(その枠の時刻から 90 分の内に始まった回)の分類
  (ok・no_data・temp・perm)、または枠の行の結果(missed・skipped_*・temp_streak_*)、どちらも無ければ no_record。
- no_record は「記録が無い」という事実だけで、原因(起動の仕組みの停止・PC の停止など)は推測しない(原因不明)。
- 停止の区間 = 種類ごとに、時刻の順で続けて ok・no_data 以外だった枠のまとまり。
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

SLOTS = ("08:00", "11:00", "14:00", "18:00", "23:30")      # trial_launcher.SLOTS と同じ(phase50 4.4)
SLOT_WINDOW_MIN = 90
SPEC_OF_KIND = {"HC": "SLOP", "WC": "WOOD"}
SUCCESS = ("ok", "no_data")
JST = timezone(timedelta(hours=9))


def slot_times(d0: date, d1: date, now: datetime) -> list[datetime]:
    out = []
    d = d0
    while d <= d1:
        for s in SLOTS:
            hh, mm = map(int, s.split(":"))
            t = datetime.combine(d, time(hh, mm), tzinfo=JST)
            if t <= now:
                out.append(t)
        d += timedelta(days=1)
    return out


def slot_status(log: list[dict], d0: date, d1: date, now: datetime) -> dict:
    """{(枠の時刻, 種類の spec): 状態}。"""
    ends = [(datetime.fromisoformat(r["started"]), r["spec"], r["class"]) for r in log
            if r.get("type") == "end" and r.get("started") and r.get("spec")]
    slot_rows = {}
    for r in log:
        if r.get("type") == "slot" and r.get("slot"):
            slot_rows.setdefault(datetime.fromisoformat(r["slot"]), r.get("result"))
    out = {}
    for t in slot_times(d0, d1, now):
        for spec in ("SLOP", "WOOD"):
            hit = [c for s, sp, c in ends if sp == spec and t <= s < t + timedelta(minutes=SLOT_WINDOW_MIN)]
            if hit:
                out[(t, spec)] = "ok" if "ok" in hit else hit[0]
            elif t in slot_rows:
                out[(t, spec)] = slot_rows[t] or "slot_unknown"
            else:
                out[(t, spec)] = "no_record"
    return out


def stop_intervals(status: dict) -> list[dict]:
    """種類ごとに、続けて ok・no_data 以外だった枠のまとまり。原因は記録の種類だけを書き、no_record を含めば「原因不明」。"""
    out = []
    for spec in ("SLOP", "WOOD"):
        cur = None
        for t in sorted(t for t, sp in status if sp == spec):
            st = status[(t, spec)]
            if st in SUCCESS:
                if cur:
                    out.append(cur)
                    cur = None
                continue
            if cur is None:
                cur = {"spec": spec, "from": t, "to": t, "slots": 0, "statuses": Counter()}
            cur["to"] = t
            cur["slots"] += 1
            cur["statuses"][st] += 1
        if cur:
            out.append(cur)
    for iv in out:
        iv["cause"] = "原因不明(記録なし)" if "no_record" in iv["statuses"] else "記録あり: " + "・".join(sorted(iv["statuses"]))
    return out


def diagnose_null(D: date, reason: str, intervals: list[dict], status: dict) -> str:
    """NULL のレース(日 D、理由 not_covered:HC0 など)の診断。D−1 の 00:00〜D の 00:00 のその種類の枠がすべて ok・no_data 以外なら
    「取得の停止と重なる」(区間の原因を付ける)。成功した枠があるのに記録が無ければ「取得はあったが記録なし(確認不能)」。
    gap の理由や枠の記録が読めない場合は「原因不明」。判定には使わない。"""
    kind = reason.split(":")[1][:2] if ":" in reason else None
    spec = SPEC_OF_KIND.get(kind)
    if not reason.startswith("not_covered") or spec is None:
        return "原因不明"
    s0 = datetime.combine(D - timedelta(days=1), time(), tzinfo=JST)
    s1 = datetime.combine(D, time(), tzinfo=JST)
    sts = [st for (t, sp), st in status.items() if sp == spec and s0 <= t < s1]
    if not sts:
        return "原因不明"
    if all(st not in SUCCESS for st in sts):
        causes = sorted({iv["cause"] for iv in intervals if iv["spec"] == spec and iv["from"] < s1 and iv["to"] >= s0})
        return "取得の停止と重なる(" + "/".join(causes or ["原因不明"]) + ")"
    return "取得はあったが記録なし(確認不能)"


def summary(intervals: list[dict]) -> list[dict]:
    return [{"spec": iv["spec"], "from": iv["from"].isoformat(), "to": iv["to"].isoformat(), "slots": iv["slots"],
             "statuses": dict(iv["statuses"]), "cause": iv["cause"]} for iv in intervals]
