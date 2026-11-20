"""予想3 を画面の中心にするかの物差し(11/20 ユーザーの決め = 案 A)の出方だけを数える(総覧 21、reports/drafts/yosou3_center_criteria.md 2 章)。

回し方(11/21・22・23・28 の夜、その日の最終レースの後に。読むだけなので何度回してもよい):
  uv run python scripts/yosou3_center_count.py            # 11/21 からの開催日を日ごとに、最初の 4 開催日の合計と線に届いたか
  uv run python scripts/yosou3_center_count.py --min 20   # 「発走 N 分前まで」の N だけ替えて数える(決めた線は 15。見出しに使った線を出す)

- 線(決め): 最初の 4 開催日で、丸 1 日出ない日が 0、分母のうち発走 15 分前までに予想3 が出た割合が 90% 以上、障害は分母から外す
  (11/20 の案 A の 30 分・95% を、11/21 にユーザー「おすすめで」で決め直した)。
- 分母: その日に予想2 の発走前の予想(手 before・same_day と自動 auto。確定オッズで作った物を除く = 画面に出す物)がある平地のレース。
  障害は予想3 の対象外なので外し、外した数を出す(logs/jra_live/meta の条件に「障害」。meta の無いレースは外さない)。
- 出た時刻: data/yosou3/<年-月>.jsonl のそのレースの最初の行の built_at(記録を書いた時刻。画面に出るのは作り直しの終わり = 数分後)。
  発走時刻は最後の行の post_time。「N 分前まで」は built_at ≤ 発走 − N 分(ちょうどを含む)。
- 開催日: 分母のある日か、launcher が中央の開催を数えた日(logs/live_launcher/state_<日>.json の jra_races > 0)。
  分母のどのレースにも発走前の予想3 が無い開催日を「丸 1 日出ない日」に数える。
- 読まない・出さない: 着順・払戻・回収率と、予想3 の数字(馬ごとの見込み・言葉・印)。記録の行から使うのは race_id・date・built_at・
  post_time だけ。keiba.db は predictions の race_id・日付・種類・印の列だけを読む(書かない)。成績は 2027-04 の表まで使わない。
- 決め直しの理由: 予想3 は 30 分前の予想(発走の 30〜10 分前の窓、jra_live.PRE_WINDOW)のオッズで初めて計算できるので、30 分はほぼ
  届かない。11/14・15 のログでの見込みは 30 分 0〜6%・15 分 91〜96%(30 分前の予想の抜けで、どの分でも 95.7% が上限)。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "data" / "yosou3"
DB = ROOT / "keiba.db"
META_DIR = ROOT / "logs" / "jra_live" / "meta"
STATE_DIR = ROOT / "logs" / "live_launcher"
JST = timezone(timedelta(hours=9))
START, LAST = "2026-11-21", "9999-12-31"
LINE_MIN, LINE_RATE, N_DAYS = 15, 0.90, 4  # 線(11/20 の案 A を 11/21 にユーザー「おすすめで」で決め直した)
V2_FLAGS = ("before", "same_day", "auto")  # keiba_ai.tracking の PRE_RACE_FLAGS と AUTO_FLAG(画面の予想2 = 発走前の手と自動)
BANDS = ((30, None, "30分以上前"), (25, 30, "25〜30"), (20, 25, "20〜25"), (15, 20, "15〜20"), (None, 15, "15分未満"))
NONE_BAND = "出ない"


def _t(s) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(s))
    except (TypeError, ValueError):
        return None
    return t.replace(tzinfo=JST) if t.tzinfo is None else t  # site_yosou3._when と同じ(時差の無い値は日本時間)


def first_seen(log_dir: Path, lo: str, hi: str) -> dict[str, tuple[datetime, datetime]]:
    """race_id → (最初の行の built_at, 最後の行の post_time)。lo ≤ 日付 ≤ hi。"""
    seen: dict[str, list] = {}
    for path in sorted(Path(log_dir).glob("*.jsonl")):
        if not (lo[:7] <= path.stem <= hi[:7]):
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(x, dict):
                    continue
                rid, d, built, post = x.get("race_id"), x.get("date") or "", _t(x.get("built_at")), _t(x.get("post_time"))
                if not rid or not (lo <= d <= hi) or built is None or post is None:
                    continue
                cur = seen.get(rid)
                if cur is None:
                    seen[rid] = [built, built, post]
                    continue
                cur[0] = min(cur[0], built)
                if built >= cur[1]:
                    cur[1], cur[2] = built, post
    return {rid: (v[0], v[2]) for rid, v in seen.items()}


def v2_races(db: Path, lo: str, hi: str) -> dict[str, set[str]]:
    """日付 → 予想2 の発走前の予想があるレース(predictions を読むだけ)。"""
    con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT DISTINCT race_id, race_date FROM predictions WHERE model_kind = 'v2' AND race_date BETWEEN ? AND ? "
            f"AND pre_race_flag IN ({', '.join('?' * len(V2_FLAGS))}) AND COALESCE(odds_status, '') != 'final'",
            (lo, hi, *V2_FLAGS)).fetchall()
    finally:
        con.close()
    out: dict[str, set[str]] = {}
    for rid, d in rows:
        out.setdefault(d, set()).add(rid)
    return out


def is_jump(rid: str, meta_dir: Path) -> bool:
    """jra_live が残した出馬表の事実(meta)の条件・レース名に「障害」があるか。読めなければ False(分母から外さない)。"""
    try:
        race = json.loads((Path(meta_dir) / f"{rid}.json").read_text(encoding="utf-8")).get("race") or {}
        return "障害" in f"{race.get('conditions') or ''}{race.get('race_name') or ''}"
    except (OSError, ValueError, AttributeError):
        return False


def launcher_days(state_dir: Path, lo: str, hi: str) -> set[str]:
    """launcher が中央の開催を 1 レース以上と数えた日(予想2 が丸 1 日無い開催日も開催日に数えるため)。"""
    out = set()
    for path in Path(state_dir).glob("state_*.json"):
        d = path.stem[len("state_"):]
        if not (lo <= d <= hi):
            continue
        try:
            n = json.loads(path.read_text(encoding="utf-8")).get("jra_races")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            out.add(d)
    return out


def _band(lead: timedelta | None) -> str:
    if lead is None:
        return NONE_BAND
    m = lead.total_seconds() / 60.0
    return next(name for lo, hi, name in BANDS if (lo is None or m >= lo) and (hi is None or m < hi))


def count(lo: str = START, hi: str = LAST, minutes: float = LINE_MIN, *, log_dir: Path = LOG_DIR, db: Path = DB,
          meta_dir: Path = META_DIR, state_dir: Path = STATE_DIR) -> dict:
    v2 = v2_races(db, lo, hi)
    seen = first_seen(log_dir, lo, hi)
    line = timedelta(minutes=minutes)
    days, bands = [], {}
    for d in sorted(set(v2) | launcher_days(state_dir, lo, hi)):
        jumps = {rid for rid in v2.get(d, ()) if is_jump(rid, meta_dir)}
        base = sorted(v2.get(d, set()) - jumps)
        lead = {rid: seen[rid][1] - seen[rid][0] for rid in base if rid in seen}
        lead = {rid: x for rid, x in lead.items() if x > timedelta(0)}  # 発走前に出た物だけ
        days.append({"date": d, "races": len(base), "by_line": sum(x >= line for x in lead.values()), "pre": len(lead),
                     "whole_day": not lead, "jump": len(jumps)})
        bands[d] = Counter(_band(lead.get(rid)) for rid in base)
    judged = days[:N_DAYS]
    n, k = sum(x["races"] for x in judged), sum(x["by_line"] for x in judged)
    whole = sum(x["whole_day"] for x in judged)
    rate = k / n if n else None
    ok = None if len(judged) < N_DAYS else (whole == 0 and rate is not None and rate >= LINE_RATE)
    total_bands = sum((bands[x["date"]] for x in judged), Counter())
    return {"line": {"minutes": minutes, "rate": LINE_RATE, "days": N_DAYS, "from": lo}, "days": days,
            "judged": [x["date"] for x in judged],
            "total": {"races": n, "by_line": k, "rate": rate, "whole_days": whole,
                      "bands": {name: total_bands.get(name, 0) for name in [b[2] for b in BANDS] + [NONE_BAND]}},
            "ok": ok}


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def render(r: dict) -> str:
    L, t = r["line"], r["total"]
    m = _num(L["minutes"])
    out = [f"予想3 の出方(線: {L['days']} 開催日で丸 1 日出ない日 0・発走 {m} 分前までに出た割合 {L['rate']:.0%} 以上。数え始め {L['from']})"]
    if L["minutes"] != LINE_MIN:
        out.append(f"※ 決めた線は {LINE_MIN} 分。これは --min {m} で数えた物")
    if not r["days"]:
        return "\n".join(out + ["開催日がまだ無い(予想2 の発走前の予想も launcher の中央の開催の数も無い)"])
    out += ["", f"| 日付 | 分母 | {m}分前まで | 割合 | 発走前に出た | 丸1日出ない | 障害(外した) |", "|---|---|---|---|---|---|---|"]
    for x in r["days"]:
        rate = f"{x['by_line'] / x['races']:.1%}" if x["races"] else "—"
        out.append(f"| {x['date']} | {x['races']} | {x['by_line']} | {rate} | {x['pre']} | {'はい' if x['whole_day'] else ''} | {x['jump']} |")
    rate = f"{t['rate']:.1%}" if t["rate"] is not None else "—"
    if r["ok"] is None:
        verdict = f"判定はまだ(開催日 {len(r['judged'])}/{L['days']})"
    elif r["ok"]:
        verdict = "線に届いた"
    else:
        why = [w for w, bad in (("丸 1 日出ない日がある", t["whole_days"] > 0),
                                (f"割合が {L['rate']:.0%} 未満", t["rate"] is None or t["rate"] < L["rate"])) if bad]
        verdict = f"線に届かない({'・'.join(why)})"
    out += ["", f"合計({'・'.join(r['judged'])}): 分母 {t['races']}・{m} 分前まで {t['by_line']}({rate})・丸 1 日出ない日 {t['whole_days']} → {verdict}",
            "最初に出た時刻(発走の何分前。合計の日): " + "・".join(f"{k} {v}" for k, v in t["bands"].items())]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="予想3 の出た割合と最初に出た時刻を数える(成績は読まない)")
    ap.add_argument("--from", dest="lo", default=START)
    ap.add_argument("--to", dest="hi", default=LAST)
    ap.add_argument("--min", dest="minutes", type=float, default=LINE_MIN, help=f"「発走 N 分前まで」の N(決めた線は {LINE_MIN})")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    print(render(count(a.lo, a.hi, a.minutes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
