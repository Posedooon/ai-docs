"""読みのボタン(phase154)。自分の発走前の読みの記録と、結果からの自動の答え合わせ。純粋な部品: 入力の検査・追記だけのファイル・判定・集計。

記録は data/reads/reads.jsonl(1 行 = 1 回の記録。追記だけ、消さない)。同じレースは発走前の最後の 1 行が有効で、全部が空の行は読みの取り消し。
読みは 3 種類だけ(自由なメモは無い): 馬ごとの「来る / 飛ぶ」、レースの形「前残り / 差し」、荒れ具合「荒れる / 固い」。
答え合わせは記述だけ(α なし、台帳の仮説ではない)。予想・買い目・凍結・Forward・keiba.db には触らない(reports/phase154_reads_button_design.md)。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from keiba_ai import results_rules, user_bets
from keiba_ai.user_bets import JST, BetError

SHAPES = ("前残り", "差し")
UPSETS = ("荒れる", "固い")
HORSE_READS = ("来る", "飛ぶ")
READ_KEYS = HORSE_READS + SHAPES + UPSETS
MAX_NUM = 18
FEW = 30  # 各 30 件未満の間は「まだ少ない」と添える(設計 5 章)


class ReadError(BetError):
    """入力の誤り(メッセージは画面に出す)。閲覧サーバーは購入の記録と同じに 400 で返す。"""


def _word(v, words: tuple[str, ...], name: str) -> str | None:
    if v in (None, ""):
        return None
    if v not in words:
        raise ReadError(f"{name}が不正")
    return v


def validate(payload: dict, now: datetime | None = None) -> dict:
    """フォームの JSON を検査して記録の 1 行にする。決まった語だけ、馬番は 1〜18。余計な項目は捨てる。
    発走時刻は受け取らない(発走の後かはサーバーの記録で決める。site_server.mark_late)。"""
    if not isinstance(payload, dict):
        raise ReadError("JSON がオブジェクトでない")
    now = now or datetime.now(JST)
    rid = payload.get("rid")
    if not isinstance(rid, str) or not re.fullmatch(r"[0-9]{12}", rid):
        raise ReadError("race_id が不正")
    kind = payload.get("kind")
    if kind not in user_bets.KINDS:
        raise ReadError("中央・地方の区別が不正")
    if (rid[4:6] in user_bets.JRA_TRACKS) != (kind == "jra"):
        raise ReadError("中央・地方の区別と race_id が合わない")
    try:
        day = user_bets._day(payload.get("date"))
    except BetError as exc:
        raise ReadError(str(exc)) from None
    horses = payload.get("horses") or {}
    if not isinstance(horses, dict) or len(horses) > MAX_NUM:
        raise ReadError("馬ごとの読みが不正")
    marks = {}
    for k, v in horses.items():
        if not isinstance(k, str) or not re.fullmatch(r"[1-9][0-9]?", k) or int(k) > MAX_NUM:
            raise ReadError(f"馬番は 1〜{MAX_NUM}")
        w = _word(v, HORSE_READS, "馬ごとの読み")
        if w:
            marks[k] = w
    return {"id": uuid.uuid4().hex[:12], "ts": now.strftime("%Y-%m-%d %H:%M:%S"), "rid": rid, "kind": kind, "date": day,
            "shape": _word(payload.get("shape"), SHAPES, "レースの形"), "upset": _word(payload.get("upset"), UPSETS, "荒れ具合"),
            "horses": dict(sorted(marks.items(), key=lambda kv: int(kv[0])))}


def is_empty(rec: dict) -> bool:
    """全部が空の行 = そのレースの読みの取り消し。"""
    return not rec.get("shape") and not rec.get("upset") and not rec.get("horses")


# ---- 見返しのタグ(phase159) ----
REVIEW_HORSE = ("持ったまま",)


def validate_review(payload: dict, now: datetime | None = None) -> dict:
    """結果の後のタグ(phase159): shape(見た形、前残り / 差し / null)と horses({馬番: 持ったまま})。決まった語だけ、余計な項目は捨てる。
    late は付けない(結果の後に付けるのが前提)。"""
    if not isinstance(payload, dict):
        raise ReadError("JSON がオブジェクトでない")
    base = validate({**payload, "upset": None, "horses": {}}, now)  # rid・kind・date の検査は読みと同じ
    horses = payload.get("horses") or {}
    if not isinstance(horses, dict) or len(horses) > MAX_NUM:
        raise ReadError("馬ごとのタグが不正")
    marks = {}
    for k, v in horses.items():
        if not isinstance(k, str) or not re.fullmatch(r"[1-9][0-9]?", k) or int(k) > MAX_NUM:
            raise ReadError(f"馬番は 1〜{MAX_NUM}")
        w = _word(v, REVIEW_HORSE, "馬ごとのタグ")
        if w:
            marks[k] = w
    return {"id": base["id"], "ts": base["ts"], "rid": base["rid"], "kind": base["kind"], "date": base["date"], "shape": base["shape"],
            "horses": dict(sorted(marks.items(), key=lambda kv: int(kv[0])))}


def is_empty_review(rec: dict) -> bool:
    return not rec.get("shape") and not rec.get("horses")


def last_reviews(reviews: list[dict]) -> dict[str, dict]:
    """レースごとの最後の 1 行(取り消しの行は除く)。"""
    last: dict[str, dict] = {}
    for r in reviews:
        if is_empty_review(r):
            last.pop(r["rid"], None)
        else:
            last[r["rid"]] = r
    return last


def review_summary(reviews: list[dict], reads_settled: dict | None) -> dict:
    """見返しのタグの集計(phase159 1 章): 中央・地方ごとに、レース数・前残り / 差しの数・持ったままの頭数、
    見た形と自動の判定(reads の settled の shape.actual)の一致、見た形と事前の読み(shape.read)の一致。"""
    races = (reads_settled or {}).get("races") or {}
    out: dict[str, dict] = {}
    for rid, r in last_reviews(reviews).items():
        k = out.setdefault(r.get("kind") or "?", {"races": 0, "shape": {s: 0 for s in SHAPES}, "held": 0,
                                                   "auto": {"n": 0, "agree": 0}, "pre": {"n": 0, "agree": 0}})
        k["races"] += 1
        k["held"] += len(r.get("horses") or {})
        seen = r.get("shape")
        if not seen:
            continue
        k["shape"][seen] += 1
        sh = (races.get(rid) or {}).get("shape") or {}
        if sh.get("actual"):
            k["auto"]["n"] += 1
            k["auto"]["agree"] += sh["actual"] == seen
        if sh.get("read"):
            k["pre"]["n"] += 1
            k["pre"]["agree"] += sh["read"] == seen
    return out


append = user_bets.append  # 書き方は購入の記録と同じ(先に 1 行を作ってから追記)


def load(path: Path, rid: str | None = None) -> list[dict]:
    """記録の行(ファイルの順 = 記録の順)。rid を渡すとそのレースだけ。壊れた行は飛ばす。"""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("id") and isinstance(d.get("rid"), str):
            out.append(d)
    return [r for r in out if r["rid"] == rid] if rid else out


def last(path: Path, rid: str) -> dict | None:
    """そのレースの最後の記録(カードを開いたときに出す。発走の後の行でもそのまま返し、late は画面が伝える)。"""
    recs = load(path, rid)
    return recs[-1] if recs else None


# ---- 答え合わせ(設計 4 章) ----
def last_corner(passing) -> int | None:
    """通過順の最後(horse_aptitude.last_corner と同じ読み方)。"""
    if not passing:
        return None
    parts = [p for p in str(passing).replace(" ", "").split("-") if p.isdigit()]
    return int(parts[-1]) if parts else None


def market_top3(odds: dict[int, float]) -> dict[int, float]:
    """確定の単勝から λ = 1 の Harville の 3着内(参考の見込み)。"""
    from keiba_ai.probabilities import compute_finish_probabilities
    inv = {n: 1.0 / o for n, o in odds.items() if o and o > 0}
    total = sum(inv.values())
    if not total:
        return {}
    fp = compute_finish_probabilities({str(n): v / total for n, v in inv.items()})
    if fp.top3 is None:
        return {n: 1.0 for n in inv}  # 2 頭以下は全頭が 3着内
    return {n: fp.top3[str(n)] for n in inv}


def race_facts(rows) -> dict:
    """rows = [(馬番, 着順, 確定の単勝, 通過順)](entries の 1 レース分)。単勝の無い馬(取消・除外)は出走していないものとして外す。
    front_bias は horse_aptitude.finish_race と同じ: 3着内の馬の 4 角の位置(通過順の最後 ÷ 頭数)の平均 − 全馬の平均。
    3着内の馬の 4 角が 1 頭でも欠ける・0 なら None。1 番人気は results_rules.popularity(同じオッズは同じ順位)で、2 頭以上なら None。"""
    runners = {}
    for num, fin, odds, passing in rows:
        if not num or odds is None or odds <= 0:
            continue
        runners[int(num)] = (int(fin) if fin is not None else None, float(odds), last_corner(passing))
    n = len(runners)
    corner = {k: (c / n if c else None) for k, (_f, _o, c) in runners.items()}
    top3 = {k for k, (f, _o, _c) in runners.items() if f is not None and f <= 3}
    pos = [c for c in corner.values() if c is not None]
    fb = None
    if len(top3) >= 3 and all(corner[k] is not None for k in top3) and pos:
        fb = sum(corner[k] for k in top3) / len(top3) - sum(pos) / len(pos)
    odds = {k: o for k, (_f, o, _c) in runners.items()}
    favs = [k for k, p in results_rules.popularity(odds).items() if p == 1]
    return {"runners": sorted(runners), "top3": sorted(top3), "p3": market_top3(odds), "front_bias": fb,
            "favorite": favs[0] if len(favs) == 1 else None}


def judge(rec: dict, facts: dict | None) -> dict:
    """1 つの有効な読みの答え合わせ。facts = race_facts の結果(結果の確定の前は None → 未確定)。
    来る / 飛ぶ = 3着内か(取消・除外の馬の読みは外す)。前残り / 差し = front_bias の負 / 正(0・判定なしは hit=None)。
    荒れる / 固い = 確定の 1 番人気が 3着外 / 3着内(同じオッズの 1 番人気が 2 頭以上なら hit=None)。"""
    if facts is None:
        return {"settled": False}
    top3, p3, runners = set(facts["top3"]), facts["p3"], set(facts["runners"])
    horses = []
    for k, v in (rec.get("horses") or {}).items():
        n = int(k)
        if n not in runners:
            continue
        came = n in top3
        horses.append({"num": n, "read": v, "top3": came, "hit": came == (v == "来る"), "p3": round(p3.get(n, 0.0), 4)})
    shape = None
    if rec.get("shape"):
        fb = facts["front_bias"]
        actual = None if fb is None or fb == 0 else ("前残り" if fb < 0 else "差し")
        shape = {"read": rec["shape"], "actual": actual, "front_bias": None if fb is None else round(fb, 4),
                 "hit": None if actual is None else actual == rec["shape"]}
    upset = None
    if rec.get("upset"):
        fav = facts["favorite"]
        if fav is None:
            upset = {"read": rec["upset"], "fav": None, "hit": None}
        else:
            ft = fav in top3
            upset = {"read": rec["upset"], "fav": fav, "fav_top3": ft, "p3": round(p3.get(fav, 0.0), 4), "hit": ft == (rec["upset"] == "固い")}
    return {"settled": True, "horses": horses, "shape": shape, "upset": upset}


# ---- 集計(設計 5 章) ----
def week_of(d: str) -> str:
    """月曜はじまりの週の初日(読めなければ "?")。"""
    try:
        dt = datetime.strptime(d, "%Y-%m-%d")
    except (TypeError, ValueError):
        return "?"
    return (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")


def _blank() -> dict:
    return {k: {"n": 0, "hit": 0, "exp": 0.0, "fav_top3": 0, "none": 0} for k in READ_KEYS}


def _add(agg: dict, res: dict) -> None:
    """exp: 来る = 見込みの 3着内の頭数、飛ぶ = 見込みの 3着外の頭数、荒れる・固い = 1 番人気の 3着内の見込みの合計。"""
    for h in res.get("horses") or []:
        a = agg[h["read"]]
        a["n"] += 1
        a["hit"] += h["hit"]
        a["exp"] += h["p3"] if h["read"] == "来る" else 1 - h["p3"]
    for part in (res.get("shape"), res.get("upset")):
        if not part:
            continue
        a = agg[part["read"]]
        if part["hit"] is None:
            a["none"] += 1
            continue
        a["n"] += 1
        a["hit"] += part["hit"]
        if "fav_top3" in part:
            a["fav_top3"] += part["fav_top3"]
            a["exp"] += part["p3"]


def summarize(settled: dict) -> dict:
    """bets_settle が書く答え合わせ(data/reads/settled.json)を、中央・地方ごとに通算と週(月曜はじまり)で数える。
    結果待ちのレースと、発走の後の記録(答え合わせに入れない)は件数だけ。"""
    out: dict[str, dict] = {}

    def _kind(k: str) -> dict:
        return out.setdefault(k, {"all": _blank(), "weeks": {}, "races": 0, "pending": 0, "late": 0})

    for res in (settled.get("races") or {}).values():
        k = _kind(res.get("kind") or "?")
        if not res.get("settled"):
            k["pending"] += 1
            continue
        k["races"] += 1
        _add(k["all"], res)
        _add(k["weeks"].setdefault(week_of(res.get("date") or ""), _blank()), res)
    for kind, n in (settled.get("late") or {}).items():
        _kind(kind)["late"] += n
    return out
