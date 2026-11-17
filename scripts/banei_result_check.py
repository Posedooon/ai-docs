"""ばんえい(帯広)の当日の結果(phase304)の初日の確かめ。設計 reports/phase304_banei_result_live_design.md 5 章の 4。

  uv run python scripts/banei_result_check.py --date 2026-11-21

読むだけ: 取得しない・DB とログに書かない。keiba_nar.db は読み取り専用で開き、要る行を全部読んで閉じてから読み解く
(journal_mode=delete。開いたままにすると本番の書き手 nar_bias_live を待たせる)。
- 夜(その日の最後の刻み 22:00 の後): 刻みと終了コード・帯広の要約・レースごとの発走から保存までの分と回数・1 日の枠・
  偏りの記録と地方の天候の記録への混入。
- 翌朝(翌日の朝の予想 nar_predict が前日の結果を取り込んだ後。済んだかは時刻でなく launcher の記録で見る):
  速報(画面と同じ読み方)と正式な取り込みの着順・払戻・人気の突き合わせ。
分からない物は「問題なし」に数えず、最後の「問題なしに数えない物」に並べる。画面のカードと詳細は目で見る。
10 分を延ばすか・start を戻すかは会話で決める(この道具は決めない)。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import zlib
from collections import Counter
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import banei_result_live as brl  # noqa: E402  計画の読み・場コード・1 日の上限は本番と同じ物を使う
from keiba_ai import nar  # noqa: E402
from keiba_ai.payouts import parse_payouts  # noqa: E402

NAR_DB = ROOT / "keiba_nar.db"
LAUNCH_DIR = ROOT / "logs" / "live_launcher"
BIAS_DIR = ROOT / "logs" / "nar_bias_live"  # 1 日の枠 budget_<日>.json と帯広の回数 banei_<日>.json(nar_bias_live の置き場)
WEATHER_DIR = ROOT / "data" / "weather_live"
OPEN_TIMEOUT_SEC = 10
MANY_TRIES = 4  # 1 レースでこの回数以上なら印(設計 5 章の 4「1 レース 3 回を越えるなら 10 分を延ばす」)
VERDICTS = ("合う", "合わない", "人気だけ違う", "中止で一致", "まだ", "正式に無い", "読めない")
_END = re.compile(r"終了 nar_bias\((\d\d:\d\d)\): 終了コード (-?\d+)")
_IMPORT_END = re.compile(r"終了 nar_predict\(once\): 終了コード (-?\d+)")
_QUIET = {"tried", "saved", "pages_day"}  # これだけで tried 0 なら「取る物なし」(発走 10 分前・保存済みだけ)
_KNOWN = _QUIET | {"cap", "wait", "why", "skip", "stop", "error"}


def _r(rid) -> str:
    return f"{int(rid[10:12])}R" if isinstance(rid, str) and len(rid) == 12 and rid.isdigit() else str(rid)


def _few(items: list[str], k: int = 3) -> str:
    return "・".join(items[:k]) + (f" ほか {len(items) - k}" if len(items) > k else "")


def _json(path: Path) -> tuple[dict | None, str | None]:
    """(値, 読めない理由)。ファイルが無ければ (None, None)。"""
    if not path.exists():
        return None, None
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        return (v, None) if isinstance(v, dict) else (None, "形が違う")
    except (OSError, ValueError) as exc:
        return None, type(exc).__name__


def read_db(db: Path, day: str) -> dict:
    """控えの帯広の行・その正式な取り込み(entries・payouts)・偏りの記録の帯広の行数。全部読んでから閉じる。"""
    conn = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True, timeout=OPEN_TIMEOUT_SEC)
    try:
        live = conn.execute("SELECT race_id, fetched_at, status, html_zlib FROM nar_live_results WHERE date=? AND substr(race_id, 5, 2)=? "
                            "ORDER BY race_id", (day, brl.TRACK)).fetchall()
        rids = [r[0] for r in live]
        marks = ",".join("?" * len(rids))
        ents = conn.execute(f"SELECT race_id, horse_number, finish_position FROM entries WHERE race_id IN ({marks})",
                            rids).fetchall() if rids else []
        pays = conn.execute(f"SELECT race_id, bet_type, combination, payout_yen, popularity_rank FROM payouts WHERE race_id IN ({marks})",
                            rids).fetchall() if rids else []
        try:
            bias = conn.execute("SELECT count(*) FROM nar_bias_live WHERE date=? AND (track=? OR substr(race_id, 5, 2)=?)",
                                (day, brl.TRACK, brl.TRACK)).fetchone()[0]
        except sqlite3.OperationalError:
            bias = None  # 表が無い = 分からない
    finally:
        conn.close()
    off: dict[str, dict] = {}
    for rid, num, fin in ents:  # 着順の行がある = 正式な取り込み済み(画面の site_nar.results と同じ決め)
        off.setdefault(rid, {"finish": {}, "pays": []})["finish"][num] = fin
    for rid, bet, comb, yen, pop in pays:
        if rid in off:
            off[rid]["pays"].append((bet, comb, yen, pop))
    return {"live": live, "official": off, "bias_rows": bias}


def live_view(status: str, blob: bytes | None, rid: str) -> dict:
    """控えの 1 行 → 画面と同じ読み方の速報(site_nar._race_result の当日の結果ページの枝と同じ関数・同じ選び方)。読めなければ例外。"""
    if status == "cancelled":
        return {"cancelled": True, "finish": {}, "pays": []}
    html = zlib.decompress(blob).decode("utf-8")
    res = nar.parse_nar_race_result(html, rid)
    ents = [e for e in res["entries"] if e.get("horse_number")]
    pays = [(p["bet_type"], p["combination"], p["payout_yen"], p["popularity_rank"]) for p in parse_payouts(html, rid)] if ents else []
    return {"cancelled": False, "finish": {int(e["horse_number"]): e.get("finish_position") for e in ents}, "pays": pays}


def _pos(finish: dict, n) -> str:
    if n not in finish:
        return "無し"
    return "着なし" if finish[n] is None else f"{finish[n]}着"


def compare(live: dict, off: dict | None, imported: bool) -> tuple[str, list[str]]:
    """速報と正式の突き合わせ → (判定, 違い)。合わない = 着順か払戻(組番・金額)が違う。人気だけの違いは別に分ける。
    正式な取り込みが無いレースは「合う」に数えない(取り込みの前は「まだ」、後は「正式に無い」。速報も中止なら「中止で一致」)。"""
    if off is None:
        if not imported:
            return "まだ", []
        return ("中止で一致", []) if live["cancelled"] else ("正式に無い", [])
    if live["cancelled"]:
        return "合わない", ["速報は中止・正式は結果あり"]
    diff = []
    lf, of = live["finish"], off["finish"]
    bad = [n for n in sorted(set(lf) | set(of), key=str) if _pos(lf, n) != _pos(of, n)]
    if bad:
        diff.append("着順 " + _few([f"{n}番 速報 {_pos(lf, n)}・正式 {_pos(of, n)}" for n in bad]))
    la, oa = (Counter((b, c, y) for b, c, y, _p in x["pays"]) for x in (live, off))
    if la != oa:
        diff.append("払戻 " + _few([f"速報だけ {b} {c} {y}円" for b, c, y in (la - oa).elements()]
                                   + [f"正式だけ {b} {c} {y}円" for b, c, y in (oa - la).elements()]))
    if diff:
        return "合わない", diff
    lp, op = (Counter((b, c, p) for b, c, _y, p in x["pays"]) for x in (live, off))
    if lp != op:
        return "人気だけ違う", ["人気 " + _few([f"{b} {c} 速報 {p}" for b, c, p in (lp - op).elements()]
                                               + [f"{b} {c} 正式 {p}" for b, c, p in (op - lp).elements()])]
    return "合う", []


def import_state(day: str) -> tuple[bool, str]:
    """翌日の朝の予想(nar_predict。前日の結果を取り込む)が終了コード 0 で終わったか。launcher の記録で見る(時刻では見ない)。"""
    nxt = (_date.fromisoformat(day) + timedelta(days=1)).isoformat()
    path = LAUNCH_DIR / f"{nxt}.log"
    codes = [int(m.group(1)) for m in _IMPORT_END.finditer(path.read_text(encoding="utf-8", errors="replace"))] if path.exists() else []
    if not codes:
        return False, f"まだ({nxt} の朝の予想 nar_predict の終了が launcher の記録に無い)"
    return codes[-1] == 0, f"{nxt} の朝の予想 nar_predict の終了コード {codes[-1]}"


def ticks(day: str) -> dict | None:
    """launcher の記録の nar_bias の行 → {"start": 開始の数, "ends": [(刻み, 終了コード)], "other": [ほかの行]}。"""
    path = LAUNCH_DIR / f"{day}.log"
    if not path.exists():
        return None
    out: dict = {"start": 0, "ends": [], "other": []}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "nar_bias(" not in line:
            continue
        m = _END.search(line)
        if m:
            out["ends"].append((m.group(1), int(m.group(2))))
        elif "開始 nar_bias(" in line:
            out["start"] += 1
        else:
            out["other"].append(line.strip())
    return out


def summaries(day: str) -> list[dict] | None:
    """nar_bias_<日>.log の刻みごとの要約 → [{"at", "out": dict か None(読めない), "head": 最初の行}]。
    要約は行頭の { から最後の行頭の } まで(nar_bias_live.main の json.dumps(indent=1))。"""
    path = LAUNCH_DIR / f"nar_bias_{day}.log"
    if not path.exists():
        return None
    blocks: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("===== "):
            head = line[6:].split()
            blocks.append({"at": head[0][11:19] if head else "?", "lines": []})
        elif blocks:
            blocks[-1]["lines"].append(line)
    out = []
    for b in blocks:
        ls = b["lines"]
        try:
            i, j = ls.index("{"), len(ls) - 1 - ls[::-1].index("}")
            o = json.loads("\n".join(ls[i:j + 1]))
        except ValueError:
            o = None
        out.append({"at": b["at"], "out": o if isinstance(o, dict) else None, "head": next((x.strip() for x in ls if x.strip()), "(空)")})
    return out


def describe(b: dict) -> str:
    """何かあった刻みの帯広の要約を 1 行に。知らない項目もそのまま出す。"""
    if "stop" in b or ("error" in b and "tried" not in b):
        parts = [f"停止 {b['stop']}"] if "stop" in b else []
        parts.append(f"エラー {str(b.get('error'))[:80]}")
    else:
        parts = [f"取った {b.get('tried', 0)}・保存 {b.get('saved', 0)}"]
        if "pages_day" in b:
            parts.append(f"その日 {b['pages_day']} ページ")
        for k, label in (("cap", "上限"), ("why", "理由"), ("skip", "取らない理由"), ("error", "エラー")):
            if b.get(k):
                parts.append(f"{label} {str(b[k])[:80]}")
        if b.get("wait"):
            parts.append(f"待ち {_r(b['wait'])}")
    parts += [f"知らない項目 {k}={json.dumps(v, ensure_ascii=False)}" for k, v in b.items() if k not in _KNOWN]
    return "・".join(parts)


def night(day: str, rows: dict, flags: list[str]) -> list[str]:
    L: list[str] = []
    t, sums = ticks(day), summaries(day)
    if t is None:
        flags.append(f"launcher の記録 {day}.log が無い")
    else:
        bad = [f"{s} → {c}" for s, c in t["ends"] if c != 0]
        L.append(f"刻み: 開始 {t['start']}・終了 {len(t['ends'])}・終了コード 0 以外 {len(bad)}" + (f"({_few(bad, 5)})" if bad else ""))
        if bad:
            flags.append(f"終了コード 0 以外の刻み {len(bad)}")
        if t["other"]:
            flags.append(f"launcher の nar_bias のほかの行 {len(t['other'])}: {_few(t['other'], 2)}")
    if sums is None:
        flags.append(f"nar_bias_{day}.log が無い")
    else:
        if t is not None and len(sums) != len(t["ends"]):
            flags.append(f"刻みの数が合わない(要約 {len(sums)}・launcher の終了 {len(t['ends'])})")
        quiet, acts, noread, nocall = Counter(), [], [], Counter()
        for s in sums:
            o = s["out"]
            b = None if o is None else o.get("banei")
            if o is None:
                noread.append(f"{s['at']}({s['head'][:30]})")
            elif b is None:
                nocall[str(o.get("note") or o.get("error") or "要約に帯広が無い")[:60]] += 1  # 長いエラー文はスマホで読めるように切る
            elif isinstance(b, dict) and set(b) == {"skip"}:
                quiet[str(b["skip"])] += 1
            elif isinstance(b, dict) and set(b) <= _QUIET and not b.get("tried"):
                quiet["取る物なし"] += 1
            else:
                acts.append(f"  {s['at'][:5]} " + (describe(b) if isinstance(b, dict) else f"形が違う {b!r}"))
        L.append("帯広の要約: " + (_few([f"{k} ×{v}" for k, v in quiet.most_common()], 6) or "取らない刻み 0")
                 + f"・何かあった刻み {len(acts)}")
        L += acts
        if noread:
            flags.append(f"要約が読めない刻み {len(noread)}: {_few(noread)}")
        if nocall:
            flags.append("帯広を呼ばなかった刻み " + _few([f"{k} ×{v}" for k, v in nocall.most_common()]))
    plan_path = brl.PLAN_DIR / f"plan_{day}.json"
    plan = brl.plan_races(plan_path, day) if plan_path.exists() else None
    if plan is None:  # 計画の係(banei_odds.py plan)は開催の無い日も毎日 10 時ごろに 0 レースの計画を置く。無い = まだか止まった
        flags.append(f"計画 plan_{day}.json が" + ("読めない" if plan_path.exists()
                                                  else "無い(ばんえいの計画の係がまだか止まった。開催の有無は分からない)"))
    counts, bad_counts = _json(BIAS_DIR / f"banei_{day}.json")
    races = (counts or {}).get("races") or {}
    if bad_counts or (counts is not None and not isinstance(races, dict)):
        flags.append(f"回数の記録 banei_{day}.json が読めない({bad_counts or '形が違う'})")
        races = {}
    elif counts is None and plan:
        flags.append(f"回数の記録 banei_{day}.json が無い(1 ページも取っていない)")
    live = {rid: (fa or "", st) for rid, fa, st, _b in rows["live"]}
    L.append("レース: 計画が分からない" if plan is None else f"レース: 計画 {len(plan)}" + ("" if plan else "(帯広の開催なし)"))
    plan = plan or []
    missing, many = [], []
    for x in plan:
        rid, post = x["race_id"], x["post"]
        c = races.get(rid) if isinstance(races.get(rid), dict) else {}
        tries = c.get("tries", 0)
        if rid in live:
            fa, st = live[rid]
            try:
                mins = f"{round((datetime.fromisoformat(fa) - post).total_seconds() / 60)} 分"
            except (TypeError, ValueError):
                mins = "? 分"
            saved = f"保存 {fa[11:16]}({mins}){st}"
        else:
            saved = "控えに無い"
            missing.append(_r(rid))
        if tries >= MANY_TRIES:
            many.append(f"{_r(rid)} {tries} 回")
        L.append(f" {'◆' if tries >= MANY_TRIES else ' '}{x['R']:>2}R 発走 {post.strftime('%H:%M') if post else '—'} {saved}・回数 {tries}"
                 + (f"・最後 {c['result']}" if c.get("result") else "") + (f"・{c['why']}" if c.get("why") else ""))
    extra = [_r(rid) for rid in live if rid not in {x["race_id"] for x in plan}]
    st_count = Counter(st for _fa, st in live.values())
    L.append("控えの内訳: " + ("・".join(f"{k} {v}" for k, v in st_count.most_common()) or "0 行"))
    if missing:
        flags.append(f"計画にあって控えに無いレース {len(missing)}: {_few(missing, 6)}")
    if extra:
        flags.append(f"計画に無い控えの帯広の行 {len(extra)}: {_few(extra)}")
    if st_count.get("partial"):
        flags.append(f"partial {st_count['partial']}(発走から 60 分たっても確定にならなかった)")
    if many:
        flags.append(f"{MANY_TRIES} 回以上のレース {len(many)}: {_few(many)}(10 分を延ばす目安)")
    budget, bad_budget = _json(BIAS_DIR / f"budget_{day}.json")
    pages = (counts or {}).get("pages", 0)
    L.append(f"ページ: 帯広 {pages}(1 日 {brl.DAILY} まで)・地方の 1 日の枠の合計 "
             + (str(budget.get("pages")) if budget else "?"))
    if budget is None:
        flags.append(f"1 日の枠の記録 budget_{day}.json が{'読めない' if bad_budget else '無い'}")
    bias = rows["bias_rows"]
    weather, bad_weather = _json(WEATHER_DIR / f"nar_{day}.json")
    w65 = None if weather is None else (sum(1 for k in (weather.get("tracks") or {}) if k == brl.TRACK)
                                        + sum(1 for k in (weather.get("races") or {}) if str(k)[4:6] == brl.TRACK))
    L.append(f"混入: 偏りの記録の帯広の行 {'?' if bias is None else bias}・地方の天候の記録の帯広 {'?' if w65 is None else w65}")
    if bias is None:
        flags.append("偏りの記録の表が読めない")
    elif bias:
        flags.append(f"偏りの記録に帯広の行 {bias}")
    if w65 is None:
        flags.append(f"地方の天候の記録 nar_{day}.json が{'読めない' if bad_weather else '無い'}")
    elif w65:
        flags.append(f"地方の天候の記録に帯広 {w65}")
    return L


def morning(day: str, rows: dict, flags: list[str]) -> list[str]:
    imported, how = import_state(day)
    verdicts, lines = Counter(), []
    for rid, _fa, st, blob in rows["live"]:
        try:
            v, diff = compare(live_view(st, blob, rid), rows["official"].get(rid), imported)
        except Exception as exc:  # noqa: BLE001 - 1 枚の読めないページで残りの突き合わせを止めない
            v, diff = "読めない", [type(exc).__name__]
        verdicts[v] += 1
        if v != "合う":
            lines.append(f"  {_r(rid)} {v}" + (": " + " / ".join(diff) if diff else ""))
    L = [f"朝の取り込み: {how}", "突き合わせ: " + "・".join(f"{k} {verdicts.get(k, 0)}" for k in VERDICTS)] + lines
    for k in ("合わない", "人気だけ違う", "まだ", "正式に無い", "読めない"):
        if verdicts.get(k):
            flags.append(f"突き合わせ {k} {verdicts[k]}")
    return L


def report(day: str, db: Path = NAR_DB) -> list[str]:
    rows = read_db(db, day)
    flags: list[str] = []
    out = [f"ばんえいの当日の結果(phase304)の確かめ {day}", "[夜]"] + night(day, rows, flags)
    out += ["[翌朝]"] + morning(day, rows, flags)
    out.append(f"画面: http://127.0.0.1:8765/banei_day_{day.replace('-', '')}.html(カードと詳細は目で見る)")
    return out + ["[問題なしに数えない物]"] + ([f"  - {f}" for f in flags] or ["  なし"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ばんえいの当日の結果(phase304)の初日の確かめ(読むだけ)")
    ap.add_argument("--date", default=None, help="開催日 YYYY-MM-DD(既定は今日。翌朝に見るときは開催日を渡す)")
    ap.add_argument("--db", default=str(NAR_DB), help="keiba_nar.db(確かめ用に差し替えられる。読み取り専用で開く)")
    a = ap.parse_args(argv)
    day = _date.fromisoformat(a.date).isoformat() if a.date else datetime.now(brl.JST).date().isoformat()
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(report(day, Path(a.db))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
