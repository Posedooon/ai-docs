"""phase183 地方の「◎ の複勝 1 点」と買い目A の前向きの比べ(R4 の候補)の記録と清算(reports/phase183_nar_place_trial_design.md)。

- record: サイトを作るたびに(site_nar.build_nar)、発走前なら判定・◎・買い目A・人気を 1 行(同じレースで内容が前の行と同じなら書かない)。
- load_records: 同じ hash の行は 1 つ、壊れた行は数えて外す。各レースは built_at ≤ 発走 − 10 分(T−10)の最後の行。
- settle: 正式な取り込み(keiba_nar.db の entries・payouts)だけで清算。外す理由を返す。
- paired_diff: 同じレースの回収率の差(開催日のまとまり、デルタ法)。
予想・判定・買い目A・表示は変えない(記録と集計だけ)。
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import NormalDist

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import results_rules as rr  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402

LOG_DIR = ROOT / "data" / "place_trial"
T_MINUS = timedelta(minutes=10)
VERDICTS = ("買い", "少額")
UNIT = 100
_LAST: dict[Path, dict] = {}


def _last_hashes(path: Path) -> dict:
    if path not in _LAST:
        last = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    x = json.loads(line)
                    last[x["race_id"]] = x["hash"]
                except (ValueError, KeyError, TypeError):
                    continue
        _LAST[path] = last
    return _LAST[path]


def record(race_id: str, date: str, post_time: str | None, predicted_at: str | None, verdict: str | None, honmei,
           bets: list[dict], rule: str | None, pop: dict, now: datetime | None = None, log_dir: Path = LOG_DIR) -> bool:
    """発走前なら 1 行を追記(同じレースで内容が前の行と同じなら書かない)。書いたら True。bets = [{"type", "nums"}]。"""
    now = now or datetime.now().astimezone()
    if not post_time or honmei is None:
        return False
    try:
        post = datetime.fromisoformat(post_time)
    except ValueError:
        return False
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    if now >= post:
        return False
    body = {"race_id": race_id, "date": date, "post_time": post_time, "predicted_at": predicted_at, "verdict": verdict,
            "honmei": int(honmei), "bets": [{"type": b["type"], "nums": [int(n) for n in b["nums"]]} for b in bets],
            "rule": rule, "pop": {str(k): int(v) for k, v in pop.items()}}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = log_dir / f"{date[:7]}.jsonl"
    last = _last_hashes(path)
    if last.get(race_id) == h:
        return False
    log_dir.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[race_id] = h
    return True


def load_records(start: str, end: str | None = None, log_dir: Path = LOG_DIR) -> tuple[dict[str, dict], dict]:
    """start〜end の各レースの T−10 の行。返り値 ({race_id: 行}, {"lines", "broken", "duplicate", "races", "no_t10"})。"""
    rows: dict[str, list[dict]] = defaultdict(list)
    seen = set()
    st = {"lines": 0, "broken": 0, "duplicate": 0}
    for path in sorted(log_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            st["lines"] += 1
            try:
                x = json.loads(line)
                key = (x["race_id"], x["hash"], x["built_at"])
                d = x["date"]
                datetime.fromisoformat(x["built_at"]), datetime.fromisoformat(x["post_time"])
            except (ValueError, KeyError, TypeError):
                st["broken"] += 1
                continue
            if key in seen:
                st["duplicate"] += 1
                continue
            seen.add(key)
            if d >= start and (end is None or d <= end):
                rows[x["race_id"]].append(x)
    out = {}
    for rid, xs in rows.items():
        ok = [x for x in xs if datetime.fromisoformat(x["built_at"]) <= datetime.fromisoformat(x["post_time"]) - T_MINUS]
        if ok:
            out[rid] = max(ok, key=lambda x: x["built_at"])
    return out, {**st, "races": len(rows), "no_t10": len(rows) - len(out)}


def settle(conn, rec: dict) -> dict:
    """1 レースの清算(正式な取り込みだけ)。{"status": "ok" か外す理由, "plan": [賭け金, 払戻], "place": [..], "fav": [..] か None}。"""
    ent = {n: (f, o) for n, f, o in conn.execute(
        "SELECT horse_number, finish_position, win_odds FROM entries WHERE race_id=?", (rec["race_id"],))}
    if not ent or all(f is None for f, _o in ent.values()):
        return {"status": "結果なし"}
    pay: dict = defaultdict(dict)
    for bt, comb, yen in conn.execute("SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id=?", (rec["race_id"],)):
        pay[bt][comb] = pay[bt].get(comb, 0) + (yen or 0)  # 同着は足す
    if "複勝" not in pay:
        return {"status": "複勝の払戻の行なし"}
    horses = {rec["honmei"]} | {n for b in rec["bets"] for n in b["nums"]}
    if any(n not in ent or rr.is_scratched(*ent[n]) for n in horses):
        return {"status": "取消・除外"}
    if not rec["bets"]:
        return {"status": "買い目A なし"}
    if any(b["type"] not in pay for b in rec["bets"]):
        return {"status": "払戻の行なし"}
    plan = sum(pay[b["type"]].get(combination_key(b["nums"], b["type"]), 0) for b in rec["bets"])
    place = pay["複勝"].get(str(rec["honmei"]), 0)
    favs = sorted(int(k) for k, v in (rec.get("pop") or {}).items() if v == 1)
    fav = None
    if favs and favs[0] in ent and not rr.is_scratched(*ent[favs[0]]):
        fav = [UNIT, pay["複勝"].get(str(favs[0]), 0)]
    return {"status": "ok", "plan": [UNIT * len(rec["bets"]), plan], "place": [UNIT, place], "fav": fav}


def order_key(rec: dict) -> tuple:
    return rec["date"], rec["post_time"], rec["race_id"]


def paired_diff(rows: list[tuple[str, list, list]], level: float) -> dict:
    """rows = [(日付, [賭け金a, 払戻a], [賭け金b, 払戻b])]。回収率 a、b と差 a − b の両側 level の区間(開催日のまとまり、デルタ法)。"""
    day = defaultdict(lambda: [0, 0, 0, 0])
    for d, a, b in rows:
        v = day[d]
        v[0] += a[0]
        v[1] += a[1]
        v[2] += b[0]
        v[3] += b[1]
    Sa, Pa, Sb, Pb = (sum(v[i] for v in day.values()) for i in range(4))
    k = len(day)
    if not (Sa and Sb) or k < 2:
        return {"races": len(rows), "days": k, "roi_a": None, "roi_b": None, "diff": None, "lo": None, "hi": None}
    ra, rb = Pa / Sa, Pb / Sb
    z = [(v[1] - ra * v[0]) / Sa - (v[3] - rb * v[2]) / Sb for v in day.values()]
    se = math.sqrt(sum(x * x for x in z) * k / (k - 1))
    q = NormalDist().inv_cdf(1 - (1 - level) / 2)
    return {"races": len(rows), "days": k, "level": level, "roi_a": round(ra, 4), "roi_b": round(rb, 4), "diff": round(ra - rb, 4),
            "lo": round(ra - rb - q * se, 4), "hi": round(ra - rb + q * se, 4)}
