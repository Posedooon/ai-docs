"""自分の馬券の記録(phase126)。純粋な部品: 入力の検査・組の展開・払戻との照合・追記だけのファイル。

記録は data/bets/bets.jsonl(1 行 = 1 つの買い目。追記だけ、消さない)。取り消しは void_of の行を足す。
払戻(payouts)の combination の書式: 単勝・複勝 "5"、馬連・ワイド・枠連・3連複 は小さい順 "3-4-9"、馬単・3連単 は着順 "4-9-3"。
予想・買い目・凍結・Forward・keiba.db には触らない。検定には使わない(ユーザーの判断の記録)。
"""
from __future__ import annotations

import json
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from pathlib import Path

JST = timezone(timedelta(hours=9))
BET_TYPES = ("単勝", "複勝", "枠連", "馬連", "ワイド", "馬単", "3連複", "3連単")
N_OF = {"単勝": 1, "複勝": 1, "枠連": 2, "馬連": 2, "ワイド": 2, "馬単": 2, "3連複": 3, "3連単": 3}
ORDERED = {"馬単", "3連単"}
METHODS = ("通常", "ボックス", "流し")
TAGS = ("判定を信じた", "印", "展開・逃げ候補", "当日の偏り", "オッズが割安", "騎手", "直感")  # 騎手は 10/29 ユーザーの要望で追加
WALLETS = ("paper", "real")  # phase158: 仮想(確かめ用)・実際に買った。無い行は「区別なし」
WALLET_LABEL = {"paper": "仮想", "real": "実際に買った", None: "区別なし"}
VERIFY_TYPES = ("複勝", "ワイド")  # 確かめに使う券種(phase156: 多点で SE が小さい)
TARGET_SE = 0.0275  # 89% と 100% の差 11pt を 4σ で見分ける SE(phase158 1 章)
MAX_NOTE = 2000
MAX_UNIT_YEN = 100_000
MAX_POINTS = 200
KINDS = ("jra", "nar")
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}  # race_id の 5〜6 桁目(中央の場)。地方はそれ以外
MAX_TRACK = 16
MAX_CTX_STR = 64
# 改行・タブ以外の制御文字、単独のサロゲート、表示の向きを変える文字(phase149: 一覧の偽装と保存の失敗を防ぐ)
_BAD_CHARS = re.compile("[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff‎‏‪-‮⁦-⁩]")


class BetError(ValueError):
    """入力の誤り(メッセージは画面に出す)。"""


def _text(s, limit: int) -> str:
    """文字列だけを受け、まずい文字を除いて limit 文字に切る(文字列でなければ空)。"""
    return _BAD_CHARS.sub("", s)[:limit] if isinstance(s, str) else ""


def _day(s) -> str:
    """YYYY-MM-DD の実在の日付だけを返す(空はそのまま空)。それ以外は BetError(phase149: 日付はファイルのパスに入るため)。"""
    if s in (None, ""):
        return ""
    if not isinstance(s, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        raise BetError("日付が不正")
    try:
        datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        raise BetError("日付が不正") from None
    return s


def parse_time(s) -> datetime | None:
    """発走時刻の文字列を JST の時刻に。"YYYY-MM-DD HH:MM"(地方のカード)と ISO の "2026-10-25T09:40:00+09:00"(中央の記録)の両方。
    ISO として読めなければ先頭 16 文字だけを読む(末尾の余計な文字は捨てる。phase149)。時刻の無い物・読めない物は None
    (phase154 7 章: 中央の記録の post_time・minutes_to_post が空になっていた)。"""
    if not isinstance(s, str) or len(s.strip()) < 16:
        return None
    s = s.strip()
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        try:
            t = datetime.strptime(s[:16].replace("T", " "), "%Y-%m-%d %H:%M")
        except ValueError:
            return None
    return t.replace(tzinfo=JST) if t.tzinfo is None else t.astimezone(JST)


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


def expand(bet_type: str, method: str, nums: list[int], axis: list[int] | None = None, multi: bool = False) -> list[tuple[int, ...]]:
    """買い目を組の一覧に展開する。通常 = nums をそのまま 1 組(馬単・3連単は押した順)。
    ボックス = nums から N 頭の組(馬単・3連単は順列)。流し = axis(1 頭、3連系は 1〜2 頭)を固定して nums から残りを選ぶ(順序のある券種は軸が先頭から)。
    multi(phase161、流し × 馬単・3連単だけ)= 軸と相手の組の全部の並び(点数 = C(相手, k) × n!)。"""
    if bet_type not in N_OF:
        raise BetError("券種が不正")
    if multi and (method != "流し" or bet_type not in ORDERED):
        raise BetError("マルチは馬単・3連単の流しだけ")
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
        if multi:
            for rest in combinations(sorted(nums), k):
                out.extend(permutations(tuple(axis) + rest, n))
            return [tuple(c) for c in out]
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
    if not isinstance(rid, str) or not re.fullmatch(r"[0-9]{12}", rid):
        raise BetError("race_id が不正")
    kind = payload.get("kind")
    if kind not in KINDS:
        raise BetError("中央・地方の区別が不正")
    if (rid[4:6] in JRA_TRACKS) != (kind == "jra"):
        raise BetError("中央・地方の区別と race_id が合わない")
    day = _day(payload.get("date"))
    bt, method = payload.get("bet_type"), payload.get("method", "通常")
    if method not in METHODS:
        raise BetError("方式が不正")
    multi = payload.get("multi", False)
    if not isinstance(multi, bool):
        raise BetError("マルチの指定が不正")
    combos = expand(bt, method, payload.get("nums") or [], payload.get("axis") or [], multi)
    if len(combos) > MAX_POINTS:
        raise BetError(f"点数が {MAX_POINTS} を超える")
    unit = payload.get("unit_yen")
    if not isinstance(unit, int) or isinstance(unit, bool) or unit < 100 or unit % 100 or unit > MAX_UNIT_YEN:
        raise BetError("1 点の金額は 100 円単位(100〜100,000)")
    tags = payload.get("tags") or []
    if not isinstance(tags, list) or any(t not in TAGS for t in tags):
        raise BetError("理由タグが不正")
    tags = list(dict.fromkeys(tags))  # 同じタグを重ねてタグごとの集計を水増しさせない(phase149)
    note = payload.get("note") or ""
    if not isinstance(note, str) or len(note) > MAX_NOTE:
        raise BetError(f"考察は {MAX_NOTE} 文字まで")
    note = _text(note, MAX_NOTE)
    pt = parse_time(payload.get("post_time"))  # 地方は "YYYY-MM-DD HH:MM"、中央は ISO(無ければ None)
    post = pt.strftime("%Y-%m-%d %H:%M") if pt else None
    minutes = round((pt - now).total_seconds() / 60) if pt else None
    ctx = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    ctx = {k: _ctx_value(ctx[k]) for k in ("verdict", "pick", "pick_num", "pop", "odds_time") if k in ctx}
    wallet = payload.get("wallet")
    if wallet is not None and wallet not in WALLETS:
        raise BetError("財布(仮想・実際)が不正")
    rec = {"id": uuid.uuid4().hex[:12], "ts": now.strftime("%Y-%m-%d %H:%M:%S"), "rid": rid, "kind": kind,
           "date": day, "track": _text(payload.get("track"), MAX_TRACK), "r": int(rid[10:12]),  # レースの番号は race_id から(送られた値は使わない)
           "bet_type": bt, "method": method, "axis": list(payload.get("axis") or []), "nums": list(payload.get("nums") or []),
           "points": len(combos), "unit_yen": unit, "total_yen": unit * len(combos), "tags": tags, "note": note,
           "post_time": post, "minutes_to_post": minutes, "context": ctx}
    if multi:
        rec["multi"] = True  # phase161。無い行は今まで通り(マルチではない)
    if wallet is not None:
        rec["wallet"] = wallet  # 無い行(古い JS)は鍵を付けない(集計では「区別なし」)
    try:
        _dumps(rec).encode("utf-8")
    except (ValueError, UnicodeEncodeError):
        raise BetError("記録にできない値がある") from None
    return rec


def _ctx_value(v):
    """文脈の値は短い文字列・整数・有限の小数・None だけ(NaN・Infinity は応答の JSON を壊すので落とす)。"""
    if isinstance(v, str):
        return _text(v, MAX_CTX_STR)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _dumps(rec: dict) -> str:
    return json.dumps(rec, ensure_ascii=False, allow_nan=False)


def void_record(bet_id: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(JST)
    if not isinstance(bet_id, str) or not re.fullmatch(r"[0-9a-f]{12}", bet_id):  # id は uuid4().hex[:12] の形だけ
        raise BetError("id が不正")
    return {"id": uuid.uuid4().hex[:12], "ts": now.strftime("%Y-%m-%d %H:%M:%S"), "void_of": bet_id}


def append(path: Path, rec: dict) -> None:
    line = _dumps(rec) + "\n"  # 先に作る(書けない値で行が途中まで書かれない)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(line)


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
    combos = expand(rec["bet_type"], rec["method"], rec["nums"], rec.get("axis") or [], bool(rec.get("multi")))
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
    発走の後に記録した行(late、phase132 O-6)は回収率に入れず件数だけ数える(発走前の判断の記録ではないため)。
    精算の時にサーバーの記録で発走の後と分かった行(settled の late_server、phase149)も同じに扱う。"""
    def _agg(rows):
        late = [r for r in rows if is_late(r, settled)]
        rows = [r for r in rows if not is_late(r, settled)]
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

    groups = {"week": {}, "bet_type": {}, "tag": {}, "kind": {}, "wallet": {}}
    for r in recs:
        groups["week"].setdefault(_week(r.get("date") or ""), []).append(r)
        groups["bet_type"].setdefault(r["bet_type"], []).append(r)
        groups["kind"].setdefault(r.get("kind", "?"), []).append(r)
        groups["wallet"].setdefault(WALLET_LABEL.get(r.get("wallet"), "区別なし"), []).append(r)
        for t in r.get("tags") or ["(タグなし)"]:
            groups["tag"].setdefault(t, []).append(r)
    return {"all": _agg(recs), **{g: {k: _agg(v) for k, v in sorted(rows.items())} for g, rows in groups.items()}}


def is_late(rec: dict, settled: dict) -> bool:
    """発走の後の記録か(記録の時の late か、精算でサーバーの記録から後と分かった late_server)。"""
    return bool(rec.get("late")) or settled.get(rec["id"], {}).get("late_server") is True


def verify_stats(recs: list[dict], settled: dict, wallet: str = "paper", bet_types: tuple[str, ...] = VERIFY_TYPES,
                 target_se: float = TARGET_SE) -> dict:
    """確かめ(phase158): wallet の財布の bet_types の記録を券種ごとに、件数・点数・購入・払戻・回収率・標準誤差(SE)。
    1 件 = 1 枚の記録、重み = 購入額の比の推定: ROI = Σ払戻 ÷ Σ購入、SE = √Σ(購入_i² (R_i − ROI)²) ÷ Σ購入。
    確定で発走前の記録だけ。need_points = 観測の 1 点の SD(SE × √点数)から target_se に要る点数(30 件未満は None)。"""
    out = {}
    for bt in bet_types:
        rows = [r for r in recs if r.get("wallet") == wallet and r["bet_type"] == bt and not is_late(r, settled)]
        done = [(r, settled[r["id"]]) for r in rows if settled.get(r["id"], {}).get("settled") and settled[r["id"]].get("cost", 0) > 0]
        cost = sum(s["cost"] for _, s in done)
        pay = sum(s["payout_yen"] for _, s in done)
        points = sum(s["cost"] // max(r.get("unit_yen") or 100, 100) for r, s in done)
        roi = se = sd_point = need = None
        if cost:
            roi = pay / cost
            se = math.sqrt(sum(s["cost"] ** 2 * (s["payout_yen"] / s["cost"] - roi) ** 2 for _, s in done)) / cost
            if len(done) >= 30 and points:
                sd_point = se * math.sqrt(points)
                need = math.ceil((sd_point / target_se) ** 2) if sd_point > 0 else 0
        out[bt] = {"n": len(rows), "settled": len(done), "points": points, "cost": cost, "payout": pay, "roi": roi, "se": se,
                   "sd_point": sd_point, "need_points": need, "hit": sum(1 for _, s in done if s["hit"])}
    return out
