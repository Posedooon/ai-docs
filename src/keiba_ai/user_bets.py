"""自分の馬券の記録(phase126)。純粋な部品: 入力の検査・組の展開・払戻との照合・追記だけのファイル。

記録は data/bets/bets.jsonl(1 行 = 1 つの買い目。追記だけ、消さない)。取り消しは void_of の行を足す。
払戻(payouts)の combination の書式: 単勝・複勝 "5"、馬連・ワイド・枠連・3連複 は小さい順 "3-4-9"、馬単・3連単 は着順 "4-9-3"。
予想・買い目・凍結・Forward・keiba.db には触らない。検定には使わない(ユーザーの判断の記録)。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from pathlib import Path

JST = timezone(timedelta(hours=9))
BET_TYPES = ("単勝", "複勝", "枠連", "馬連", "ワイド", "馬単", "3連複", "3連単")
N_OF = {"単勝": 1, "複勝": 1, "枠連": 2, "馬連": 2, "ワイド": 2, "馬単": 2, "3連複": 3, "3連単": 3}
ORDERED = {"馬単", "3連単"}
METHODS = ("通常", "ボックス", "流し")
TAGS = ("判定を信じた", "印", "展開・逃げ候補", "当日の偏り", "オッズが割安", "直感")
MAX_NOTE = 2000
MAX_UNIT_YEN = 100_000
MAX_POINTS = 200
KINDS = ("jra", "nar")


class BetError(ValueError):
    """入力の誤り(メッセージは画面に出す)。"""


def _nums(xs, name: str, lo: int = 1, hi: int = 18) -> list[int]:
    if not isinstance(xs, list):
        raise BetError(f"{name}が一覧でない")
    out = []
    for x in xs:
        if not isinstance(x, int) or isinstance(x, bool) or not lo <= x <= hi:
            raise BetError(f"{name}に 1〜{hi} 以外の値がある")
        if x in out:
            raise BetError(f"{name}に同じ番号が 2 回ある")
        out.append(x)
    return out


def expand(bet_type: str, method: str, nums: list[int], axis: list[int] | None = None) -> list[tuple[int, ...]]:
    """買い目を組の一覧に展開する。通常 = nums をそのまま 1 組(馬単・3連単は押した順)。
    ボックス = nums から N 頭の組(馬単・3連単は順列)。流し = axis(1 頭、3連系は 1〜2 頭)を固定して nums から残りを選ぶ(順序のある券種は軸が先頭から)。"""
    if bet_type not in N_OF:
        raise BetError("券種が不正")
    n = N_OF[bet_type]
    hi = 8 if bet_type == "枠連" else 18
    nums = _nums(nums, "馬番", hi=hi)
    axis = _nums(axis or [], "軸", hi=hi)
    if set(nums) & set(axis):
        raise BetError("軸と相手に同じ番号がある")
    if method == "通常":
        if axis:
            raise BetError("通常の方式に軸は要らない")
        if len(nums) != n:
            raise BetError(f"{bet_type}は {n} 頭を選ぶ")
        combo = tuple(nums) if bet_type in ORDERED else tuple(sorted(nums))
        return [combo]
    if method == "ボックス":
        if axis:
            raise BetError("ボックスに軸は要らない")
        if n == 1:
            raise BetError("単勝・複勝にボックスは無い")
        if len(nums) < n:
            raise BetError(f"ボックスは {n} 頭以上を選ぶ")
        it = permutations(nums, n) if bet_type in ORDERED else combinations(sorted(nums), n)
        return [tuple(c) for c in it]
    if method == "流し":
        if n == 1:
            raise BetError("単勝・複勝に流しは無い")
        if not 1 <= len(axis) <= n - 1:
            raise BetError(f"{bet_type}の流しの軸は 1〜{n - 1} 頭")
        k = n - len(axis)
        if len(nums) < k:
            raise BetError(f"相手は {k} 頭以上を選ぶ")
        out = []
        for rest in (permutations(nums, k) if bet_type in ORDERED else combinations(sorted(nums), k)):
            out.append(tuple(axis) + tuple(rest) if bet_type in ORDERED else tuple(sorted(axis + list(rest))))
        return out
    raise BetError("方式が不正")


def combo_key(combo: tuple[int, ...]) -> str:
    return "-".join(str(x) for x in combo)


def validate(payload: dict, now: datetime | None = None) -> dict:
    """フォームの JSON を検査して記録の 1 行にする。自動の項目(id・時刻・発走までの分)を足す。"""
    if not isinstance(payload, dict):
        raise BetError("JSON がオブジェクトでない")
    now = now or datetime.now(JST)
    rid = payload.get("rid")
    if not isinstance(rid, str) or not rid.isdigit() or len(rid) != 12:
        raise BetError("race_id が不正")
    kind = payload.get("kind")
    if kind not in KINDS:
        raise BetError("中央・地方の区別が不正")
    bt, method = payload.get("bet_type"), payload.get("method", "通常")
    if method not in METHODS:
        raise BetError("方式が不正")
    combos = expand(bt, method, payload.get("nums") or [], payload.get("axis") or [])
    if len(combos) > MAX_POINTS:
        raise BetError(f"点数が {MAX_POINTS} を超える")
    unit = payload.get("unit_yen")
    if not isinstance(unit, int) or isinstance(unit, bool) or unit < 100 or unit % 100 or unit > MAX_UNIT_YEN:
        raise BetError("1 点の金額は 100 円単位(100〜100,000)")
    tags = payload.get("tags") or []
    if not isinstance(tags, list) or any(t not in TAGS for t in tags):
        raise BetError("理由タグが不正")
    note = payload.get("note") or ""
    if not isinstance(note, str) or len(note) > MAX_NOTE:
        raise BetError(f"考察は {MAX_NOTE} 文字まで")
    post = payload.get("post_time")  # "YYYY-MM-DD HH:MM"(無ければ None)
    minutes = None
    if isinstance(post, str) and len(post) >= 16:
        try:
            pt = datetime.strptime(post[:16], "%Y-%m-%d %H:%M").replace(tzinfo=JST)
            minutes = round((pt - now).total_seconds() / 60)
        except ValueError:
            post = None
    else:
        post = None
    ctx = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    ctx = {k: ctx[k] for k in ("verdict", "pick", "pick_num", "pop", "odds_time") if k in ctx and isinstance(ctx[k], (str, int, float, type(None)))}
    rec = {"id": uuid.uuid4().hex[:12], "ts": now.strftime("%Y-%m-%d %H:%M:%S"), "rid": rid, "kind": kind,
           "date": str(payload.get("date") or ""), "track": str(payload.get("track") or ""), "r": payload.get("r"),
           "bet_type": bt, "method": method, "axis": list(payload.get("axis") or []), "nums": list(payload.get("nums") or []),
           "points": len(combos), "unit_yen": unit, "total_yen": unit * len(combos), "tags": tags, "note": note,
           "post_time": post, "minutes_to_post": minutes, "context": ctx}
    return rec


def void_record(bet_id: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(JST)
    if not isinstance(bet_id, str) or not bet_id.isalnum() or len(bet_id) > 16:
        raise BetError("id が不正")
    return {"id": uuid.uuid4().hex[:12], "ts": now.strftime("%Y-%m-%d %H:%M:%S"), "void_of": bet_id}


def append(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def load(path: Path, rid: str | None = None) -> list[dict]:
    """有効な行(取り消された物を除く)。rid を渡すとそのレースだけ。壊れた行は飛ばす。"""
    if not path.exists():
        return []
    recs, voided = [], set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("void_of"):
            voided.add(d["void_of"])
        elif d.get("id"):
            recs.append(d)
    out = [r for r in recs if r["id"] not in voided]
    return [r for r in out if r.get("rid") == rid] if rid else out


def settle(rec: dict, payouts: list[tuple[str, str, int]], scratched: set[int] | frozenset[int] = frozenset()) -> dict:
    """payouts = [(bet_type, combination, payout_yen)](100 円あたり)。scratched = 取消・除外の馬番(着順なし・単勝オッズなし)。
    結果: hit(的中の組の数)・payout_yen(払戻の合計)・cost(購入額)・profit・refund_yen(返還)。
    payouts が空なら settled=False(未確定)。取消・除外の馬を含む組は返還(購入額から除き、払戻にも数えない。phase132 O-6)。
    その券種の払戻の行が 1 つも無いレース(発売なし・特払いなど)は settled=False と理由(不的中に数えない)。枠連は枠番なので返還は判定しない。"""
    combos = expand(rec["bet_type"], rec["method"], rec["nums"], rec.get("axis") or [])
    unit = rec["unit_yen"]
    if not payouts:
        return {"settled": False, "hit": 0, "payout_yen": 0, "cost": rec["total_yen"], "profit": None, "hits": [], "refund_yen": 0}
    table: dict[str, int] = {}
    for bt, comb, yen in payouts:
        if bt == rec["bet_type"] and yen:
            table[comb] = max(table.get(comb, 0), int(yen))
    if not table:
        return {"settled": False, "hit": 0, "payout_yen": 0, "cost": rec["total_yen"], "profit": None, "hits": [], "refund_yen": 0,
                "reason": f"{rec['bet_type']} の払戻の行が無い(発売なし・特払いなど。確かめてから手で扱う)"}
    sc = set() if rec["bet_type"] == "枠連" else set(scratched or ())
    live = [c for c in combos if not (set(c) & sc)]
    refund = (len(combos) - len(live)) * unit
    hits = [(combo_key(c), table[combo_key(c)]) for c in live if combo_key(c) in table]
    pay = sum(y * unit // 100 for _, y in hits)
    cost = len(live) * unit
    return {"settled": True, "hit": len(hits), "payout_yen": pay, "cost": cost, "profit": pay - cost,
            "hits": [k for k, _ in hits], "refund_yen": refund}


def summarize(recs: list[dict], settled: dict) -> dict:
    """週・券種・理由タグ・中央/地方ごとの購入・払戻・回収率。settled = {id: settle の結果}。未精算は件数だけ数える。
    発走の後に記録した行(late、phase132 O-6)は回収率に入れず件数だけ数える(発走前の判断の記録ではないため)。"""
    def _agg(rows):
        late = [r for r in rows if r.get("late")]
        rows = [r for r in rows if not r.get("late")]
        done = [r for r in rows if settled.get(r["id"], {}).get("settled")]
        cost = sum(settled[r["id"]].get("cost", r["total_yen"]) for r in done)
        pay = sum(settled[r["id"]]["payout_yen"] for r in done)
        hit = sum(1 for r in done if settled[r["id"]]["hit"])
        return {"n": len(rows), "settled": len(done), "cost": cost, "payout": pay, "profit": pay - cost,
                "roi": (pay / cost) if cost else None, "hit": hit, "hit_rate": (hit / len(done)) if done else None, "late": len(late)}

    def _week(d: str) -> str:
        try:
            dt = datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            return "?"
        return (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")

    groups = {"week": {}, "bet_type": {}, "tag": {}, "kind": {}}
    for r in recs:
        groups["week"].setdefault(_week(r.get("date") or ""), []).append(r)
        groups["bet_type"].setdefault(r["bet_type"], []).append(r)
        groups["kind"].setdefault(r.get("kind", "?"), []).append(r)
        for t in r.get("tags") or ["(タグなし)"]:
            groups["tag"].setdefault(t, []).append(r)
    return {"all": _agg(recs), **{g: {k: _agg(v) for k, v in sorted(rows.items())} for g, rows in groups.items()}}
