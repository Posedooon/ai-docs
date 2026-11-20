"""記録の無い札の数え直し 3 回目(2026-12-27 に 1 回だけ。2 回目 tag_peek_2026-11-13.py の写しに 4 点を足した)。
設計 reports/drafts/p161_recount_exclusions.md 7 章。決め = reports/drafts/open_questions_1120.md 0 章の 15(案 B、ユーザー 11/20)。

使い方(12/27 の手順は設計 7.2):
  uv run python reports/phase49_logs/tag_peek_2026-12-27.py --check
      結果の前の確かめ。窓のレースの着順・払戻・確定オッズと見込みの直しの参照を読まず、ファイルを書かない。
      道具の sha256・指紋・未取り込みの日ごとの数・記録の当たり(records_hit)と記録だけにある数・群ごとの全体と外した数を出す。
  uv run python reports/phase49_logs/tag_peek_2026-12-27.py
      1 回だけ。出力か始めた印(.started)があれば止まる。台帳の開始の行(道具の sha256 と指紋)が先。

足した 4 点:
1. 期間を 12-26 まで伸ばし、中央も回す(2 回目は 1 回目の json の中央の数字を写した)。見込みの直しは地方・中央とも作り、無ければ止まる。
2. 走っている記録の母集団を全部の群から外し、群ごとに外した頭数・レース数を出す(窓の全日に同じ決まり)。外す集合 = 決まりで作った物 ∪ 記録の行の印:
   - 未勝利(中央、レースごと): 条件か名前に「未勝利」、どちらにも「新馬」なし(surface は問わない。H113・phase233 の is_maiden を含む)
     ∪ 中央の「固い」(H113)の固めた記録の rid ∪ 来にくい人気薄の札(phase233)の記録の race_id。条件と名前が両方空なら「クラス不明」で外す。
     中央の見込みの直しの参照(2024 年)も同じ決まりで除く。
   - 勘①(地方、レースごと): k1_forward.snapshot_race の写しで k1_forward.s3_of が 1 頭以上 ∪ 勘①(K1)の固めた記録の rid。
     S3 の判定は K1 と同じく前走(そのレースより前の走)の着順・着差を読む。
   - ◎(地方、馬ごと): 予想の行(ok・ok_stale の全部)のどれかでサイトと同じ変換の ◎ ∪ 地方の ◎ の複勝(phase183)の記録の ◎。
   記録の行から使うのは race_id(rid)・日付・◎ の馬番だけ(どの記録も結果は持たない)。
   外すのは群に足す所だけ。見込み(Harville と人気の帯)はレースの全馬で作る。丸ごと外すレースと未取り込み(races の行なし)のレースは
   着順・払戻・確定オッズを読まない(未取り込みは結果なしに数える)。地方 v4・中央 v3 は外す群なし(全馬は件数だけ)。
3. 比べの群 4 つと、人気ほど来ない(地方・中央)・中央 2014〜19年で来にくいは件数だけ(HELD)。
4. 守り: 道具に未コミットの変更があるか、HEAD の台帳に「道具の名前・sha256 の頭 12 文字・指紋の頭 12 文字」を全部含む行が無ければ、
   結果を読む前に止まる。指紋 = 結果の前の状態(レースごとの未取り込み・丸ごと外す理由、馬ごとの群と外す理由)の sha256(--check と同じ)。
   窓の結果を読む直前に始めた印を書く。群ごとに 全体 = 外した + 結果なし + 数えた が合わなければ出力を書かずに止まる(印は残る)。

以下は 2 回目の説明のまま(2 回目は 1 回目 tag_peek_2026-11-09.py の写し)。
- 成績を出すのは 6 つの札だけ(地方 上がり好走・転入・騎手 ±・距離、中央 上がり好走)。
- 目安との比べで 4 つに分ける(結果の前に固定、ユーザー 11/13「進める」): classify()。
- 地方: site_nar._load → attach_formation → site_signals.nar → site_fade.nar、騎手 site_nar_jockey.lookup、距離 site_nar_distgate.pick。
- 中央: data/signals の発走前の最後の行(表示の時点の人気・予想の前後)+ A1 の確率 → site_fade.central。
- 見込み = 確定の単勝オッズを合計 1 にそろえ Harville で 3着内 × 確定の人気の帯(1〜11・12 以下)の直し。直しは参照の期間
  (地方 2025 年・中央 2024 年のレース)の 実際 ÷ Harville。区間 = ±1.96 × √Σp(1−p) / n(見込みを固定とみた目安)。
  回収率の区間 = ±1.96 × 馬ごとの戻りの標準偏差 / √n。
- 出し始めの日(START)は、札を足した日の翌日(中央は翌日以後の最初の開催日)から。
- 記録は書かない(記録を書く関数を無効にする)。DB はすべて読み取り専用。
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(r"C:\Users\kudou\競馬AI")
TOOL = Path(__file__).resolve()
OUT = TOOL.with_suffix(".json")
STARTED = TOOL.with_suffix(".started")  # 窓の結果を読む直前に書く。あれば 2 回目は止まる
LEDGER_REL = "reports/oos_ledger.md"

NAR_FROM, NAR_UNTIL = "2026-10-29", "2026-12-26"
JRA_FROM, JRA_UNTIL = "2026-10-31", "2026-12-26"
HELD = {"地方 人気ほど来ない", "地方 全馬", "地方 1〜3番人気(表示の時点)", "中央 全馬", "中央 1〜3番人気(表示の時点)",
        "中央 人気ほど来ない", "中央 2014〜19年で来にくい"}  # 件数だけ(成績を出さない)
# 目安(3着内の 実際 − 見込み、ポイント): (下, 上, 向き)。サイトの札の説明の数字(site_fade・site_nar_jockey・site_nar_distgate)
TARGETS = {"地方 上がり好走": (3.0, 4.0, 1), "地方 人気ほど走らない(転入)": (3.0, 3.0, -1),
           "地方 人気以上に来る騎手(この場)": (1.0, 1.0, 1), "地方 人気ほど来ない騎手(この場)": (1.0, 1.0, -1),
           "地方 距離を大きく縮めて外枠": (2.0, 2.0, 1), "中央 上がり好走": (3.0, 4.0, 1)}
START = {"fade": "2026-10-29", "up": "2026-10-29", "transfer": "2026-11-02", "jockey+": "2026-11-04", "jockey-": "2026-11-04",
         "distgate": "2026-11-08", "jra_fade": "2026-10-31", "jra_up": "2026-10-31", "jra_checked": "2026-10-31"}
WHY = ("未勝利", "クラス不明", "勘①", "◎")  # 外す理由。重なる馬はこの順の最初の理由で 1 回だけ数える
WHOLE = {"未勝利", "クラス不明", "勘①"}  # レースを丸ごと外す理由
UNLOADED = "未取り込み"  # races の行が無いレース(結果を読まず、結果なしに数える)
# 走っている記録の発走前の行(どれも結果は持たない): 名前 → (置き場所, ファイル, レースの鍵)
RECORDS = {"k1": (ROOT / "reports" / "phase150_logs", "records_*.jsonl", "rid"),
           "h113": (ROOT / "reports" / "phase160_logs", "records_*.jsonl", "rid"),
           "p183": (ROOT / "data" / "place_trial", "*.jsonl", "race_id"),
           "p233": (ROOT / "data" / "unwon_fade", "*.jsonl", "race_id")}
MODULES = ("scripts/site_nar.py", "scripts/site_signals.py", "scripts/site_fade.py", "scripts/site_nar_jockey.py",
           "scripts/site_nar_distgate.py", "scripts/graded_trends.py", "scripts/k1_forward.py", "scripts/nar_v4_forward.py",
           "scripts/nar_predict.py", "src/keiba_ai/nar_display.py", "src/keiba_ai/nar_lore_adj.py",
           "config/nar_top3_display.json", "config/nar_lore_adj.json")


def classify(diff: float, half: float, target: tuple) -> tuple[str, str]:
    """(分け, 寄り)。札の向きにそろえた e = diff × 向き と 95% の幅 [e − half, e + half] を目安 [下, 上] と比べる。
    幅の全体が上より大きい → 強い、全体が下に届かない → 弱い(逆向きを含む)、残りで幅が 0 を含まない → 目安どおり、それ以外 → まだ分からない。"""
    lo_t, hi_t, sign = target
    e = diff * sign
    lo, hi = e - half, e + half
    lean = "目安より大きい側" if e > hi_t else "目安の範囲" if e >= lo_t else "目安と 0 の間" if e >= 0 else "逆向き"
    if lo > hi_t:
        return "目安より効果がある", lean
    if hi < lo_t:
        return "目安より効果がない", lean
    if lo > 0:
        return "目安どおり", lean
    return "まだ分からない", lean


# ---- 数え(外した・結果なし・数えた。テストあり) ------------------------------------------------------
class Acc:
    def __init__(self):
        self.n = self.hit = 0
        self.exp = self.var = 0.0
        self.pn = self.pay = 0
        self.pay2 = 0.0
        self.days, self.races = set(), set()

    def add(self, top3: bool, e3: float, pay: int | None, day: str, rid: str):
        self.n += 1
        self.hit += int(top3)
        self.exp += e3
        self.var += e3 * (1 - e3)
        if pay is not None:
            self.pn += 1
            self.pay += pay
            self.pay2 += (pay / 100.0) ** 2
        self.days.add(day)
        self.races.add(rid)

    def out(self) -> dict:
        if not self.n:
            return {"n": 0}
        half = 1.96 * math.sqrt(self.var) / self.n
        roi_half = None
        if self.pn > 1:
            m = self.pay / (100.0 * self.pn)
            sd = math.sqrt(max(0.0, self.pay2 / self.pn - m * m) * self.pn / (self.pn - 1))
            roi_half = round(100 * 1.96 * sd / math.sqrt(self.pn), 1)
        return {"roi_half95": roi_half,"n": self.n, "races": len(self.races), "days": len(self.days), "actual_top3": round(100 * self.hit / self.n, 1),
                "exp_top3": round(100 * self.exp / self.n, 1), "diff_pt": round(100 * (self.hit - self.exp) / self.n, 1),
                "half95_pt": round(100 * half, 1), "place_n": self.pn,
                "place_roi": round(self.pay / (100 * self.pn) * 100, 1) if self.pn else None}


class Book:
    """群ごとの 全体・外した(理由ごと、丸ごと・一部のレース)・結果なし。数えた馬は Acc。全体 = 外した + 結果なし + 数えた。"""

    def __init__(self):
        self.seen: dict[str, int] = defaultdict(int)
        self.gone: dict[str, int] = defaultdict(int)
        self.by: dict[str, Counter] = defaultdict(Counter)
        self.whole: dict[str, set] = defaultdict(set)
        self.part: dict[str, set] = defaultdict(set)
        self.nores: dict[str, int] = defaultdict(int)

    def out(self, g: str) -> dict:
        return {"all": self.seen.get(g, 0), "excluded": self.gone.get(g, 0), "excluded_by": dict(self.by.get(g, {})),
                "excluded_races_whole": len(self.whole.get(g, set())),
                "excluded_races_part": len(self.part.get(g, set()) - self.whole.get(g, set())), "no_result": self.nores.get(g, 0)}


def route(book: Book, acc: dict, groups: list[str], why: set[str], rid: str, day: str, res: tuple | None = None, pay: int | None = None) -> None:
    """1 頭を群ごとに振り分ける。why = 外す理由(空なら外さない)、res = (着順, 確定の単勝, 3着内の見込み) か None(結果なし)。"""
    if not set(why) <= set(WHY):
        raise ValueError(f"知らない外す理由: {sorted(set(why) - set(WHY))}")
    reason = next((w for w in WHY if w in why), None)
    for g in groups:
        book.seen[g] += 1
        if reason is not None:
            book.gone[g] += 1
            book.by[g][reason] += 1
            (book.whole if reason in WHOLE else book.part)[g].add(rid)
        elif res is None:
            book.nores[g] += 1
        else:
            fin, _o, e3 = res
            acc[g].add(fin is not None and fin <= 3, e3, pay, day, rid)


def balance(book: Book, acc: dict) -> list[str]:
    """全体 = 外した + 結果なし + 数えた が合わない群(空なら全部合う)。"""
    names = set(book.seen) | set(book.gone) | set(book.nores) | set(acc)
    return sorted(g for g in names
                  if book.seen.get(g, 0) != book.gone.get(g, 0) + book.nores.get(g, 0) + (acc[g].n if g in acc else 0))


def maiden_reason(conditions: str | None, race_name: str | None) -> str | None:
    """中央のレースを丸ごと外す理由(races の行があるとき)。h113_forward.is_maiden・site_unwon.is_maiden(芝・ダートに絞る)を含む広い側。"""
    c, n = conditions or "", race_name or ""
    if not c and not n:
        return "クラス不明"
    if ("未勝利" in c or "未勝利" in n) and "新馬" not in c and "新馬" not in n:
        return "未勝利"
    return None


def fingerprint(items: list[dict]) -> str:
    """結果の前の状態の sha256(レースごとの未取り込み・丸ごと外す理由、馬ごとの群と外す理由)。--check と本番で同じなら外す集合も群も同じ。"""
    canon = sorted([it["region"], it["rid"], it["day"], it["state"] or "", it["whole"] or "",
                    sorted([str(k), sorted(g), sorted(w)] for k, _n, g, w in it["horses"])] for it in items)
    return hashlib.sha256(json.dumps(canon, ensure_ascii=False).encode("utf-8")).hexdigest()


# ---- 見込み(2 回目と同じ。中央の参照は未勝利・クラス不明を除く) ------------------------------------------
def ro(name: str):
    return sqlite3.connect(f"file:{(ROOT / name).as_posix()}?mode=ro", uri=True)


def harville_top3(p: dict) -> dict:
    keys = list(p)
    out = {k: p[k] for k in keys}
    for j in keys:
        pj = p[j]
        if pj >= 1:
            continue
        for i in keys:
            if i != j:
                out[i] += pj * p[i] / (1 - pj)
        for k in keys:
            if k == j:
                continue
            pk = p[k]
            q = pj * pk / (1 - pj)
            rest = 1 - pj - pk
            if rest <= 0:
                continue
            for i in keys:
                if i != j and i != k:
                    out[i] += q * p[i] / rest
    return out


RANK_CAP = 12  # 12 番人気以下は 1 つの帯
CAL: dict[str, dict[int, float]] = {}  # 地域 → {確定の人気の帯: 実際 ÷ Harville}(参照の期間で作る)
REF = {"nar": (("keiba_nar.db",), "2025-01-01", "2025-12-31"), "jra": (("keiba.db", "keiba_hist.db"), "2024-01-01", "2024-12-31")}


def _rank_of(rows) -> dict:
    """確定の単勝の昇順の人気(同じオッズは鍵の順)。"""
    order = sorted(rows, key=lambda x: (x[2], str(x[0])))
    return {k: min(i, RANK_CAP) for i, (k, _f, _o) in enumerate(order, 1)}


def _e3_of(rows) -> dict:
    inv = {k: 1 / o for k, _f, o in rows}
    s = sum(inv.values())
    return harville_top3({k: v / s for k, v in inv.items()})


def build_cal(region: str) -> dict:
    """参照の期間のレースで、確定の人気の帯ごとの 実際の3着内 ÷ Harville の見込み。中央は群と同じ決まりで未勝利・クラス不明のレースを除く。"""
    dbs, d0, d1 = REF[region]
    by: dict[str, list] = defaultdict(list)
    dropped: set[str] = set()
    if region == "nar":
        q = ("SELECT e.race_id, e.horse_id, e.finish_position, e.win_odds, NULL, NULL FROM entries e JOIN races r USING(race_id)"
             " WHERE r.date BETWEEN ? AND ? AND e.win_odds > 0 AND r.track_code != '65'")
    else:
        q = ("SELECT e.race_id, e.horse_id, e.finish_position, e.win_odds, r.conditions, r.race_name FROM entries e JOIN races r USING(race_id)"
             " WHERE r.date BETWEEN ? AND ? AND e.win_odds > 0")
    for db in dbs:
        c = ro(db)
        seen = set(by) | dropped
        for rid, hid, fin, o, cond, name in c.execute(q, (d0, d1)):
            if rid in seen:  # 同じレースは先の DB の分だけ
                continue
            if region == "jra" and maiden_reason(cond, name):
                dropped.add(rid)
                continue
            by[rid].append((hid, fin, o))
        c.close()
    act, exp, nr = defaultdict(float), defaultdict(float), 0
    for rid, rows in by.items():
        if len(rows) < 5 or all(f is None for _k, f, _o in rows):
            continue
        nr += 1
        rk, e3 = _rank_of(rows), _e3_of(rows)
        for k, f, _o in rows:
            act[rk[k]] += 1.0 if (f is not None and f <= 3) else 0.0
            exp[rk[k]] += e3[k]
    CAL[region] = {r: act[r] / exp[r] for r in exp if exp[r] > 0}
    return {"races": nr, "dropped_races": len(dropped), "ratio": {r: round(v, 3) for r, v in sorted(CAL[region].items())}}


def race_results(conn, rid: str, by: str, region: str) -> dict:
    """{鍵: (着順, 確定の単勝, 3着内の見込み)}。見込みは Harville × 人気の帯の直し(CAL)。出走して単勝のある馬だけ。直しが無ければ止まる。"""
    cal = CAL.get(region)
    if not cal:
        raise SystemExit(f"見込みの直し({region})が無い(build_cal の前に結果を読もうとした)")
    rows = conn.execute(f"SELECT {by}, finish_position, win_odds FROM entries WHERE race_id=?", (rid,)).fetchall()
    rows = [(k, f, o) for k, f, o in rows if k is not None and o and o > 0]
    if not rows or all(f is None for _k, f, _o in rows):
        return {}
    rk, e3 = _rank_of(rows), _e3_of(rows)
    return {k: (f, o, min(0.99, e3[k] * cal.get(rk[k], 1.0))) for k, f, o in rows}


def place_pays(conn, rid: str) -> dict | None:
    rows = conn.execute("SELECT combination, payout_yen FROM payouts WHERE race_id=? AND bet_type='複勝'", (rid,)).fetchall()
    if not rows:
        return None
    out = {}
    for comb, yen in rows:
        try:
            out[int(str(comb).strip())] = int(yen or 0)
        except ValueError:
            continue
    return out


# ---- 外す集合(結果の前の入力だけ) -------------------------------------------------------------------
def recorded() -> tuple[dict, dict]:
    """走っている記録の発走前の行から母集団の印だけを使う: 勘①・中央の「固い」は固めた記録の rid、来にくい人気薄の札は race_id、
    地方の ◎ の複勝は race_id と ◎ の馬番(どの記録も結果は持たない)。窓の外の日は使わず、読めない行は数える。"""
    out: dict = {"k1": set(), "h113": set(), "p233": set(), "p183": defaultdict(set)}
    bad = Counter()
    for name, (d, pat, key) in RECORDS.items():
        lo, hi = (NAR_FROM, NAR_UNTIL) if name in ("k1", "p183") else (JRA_FROM, JRA_UNTIL)
        for f in sorted(d.glob(pat)):
            with f.open(encoding="utf-8") as fh:
                for line in fh:
                    try:
                        x = json.loads(line)
                        rid, day = str(x[key]), str(x["date"])
                        hon = int(x["honmei"]) if name == "p183" else None
                    except (ValueError, KeyError, TypeError):
                        bad[name] += 1
                        continue
                    if not (lo <= day <= hi):
                        continue
                    if name == "p183":
                        out["p183"][rid].add(hon)
                    else:
                        out[name].add(rid)
    return out, dict(bad)


def k1_races(conn, rows: list[dict]) -> tuple[set[str], dict]:
    """勘①(K1)の道具の関数で S3 が 1 頭以上いるレース(丸ごと外す)。写しが無い・読めないレースは K1 も記録しないので残し、理由ごとに数える。"""
    import k1_forward as k1
    import nar_v4_forward as fw
    pts = fw.post_times(conn, (NAR_FROM, NAR_UNTIL))
    out: set[str] = set()
    kept = Counter()
    for r in rows:
        rid, day = r["race_id"], r["race_date"]
        if rid not in pts:
            kept["no_post_time"] += 1
            continue
        snap, why = k1.snapshot_race(conn, rid, pts[rid][1])
        if why:
            kept[why.split(":")[0]] += 1
            continue
        if k1.s3_of(conn, snap["runners"], day):
            out.add(rid)
    return out, {"races": len(out), "kept_unreadable": dict(kept)}


def honmei_set(conn) -> tuple[dict[str, set[int]], dict]:
    """{race_id: ◎ の馬番}。予想の行(ok・ok_stale の全部、発走後の行も)ごとにサイトと同じ変換で ◎ を出す
    (site_nar._load の display_horses → lore_adj.apply、site_nar.record_place_trial と同じ nar_display.marks の先頭)。"""
    from keiba_ai import nar_display as nd
    from keiba_ai import nar_lore_adj as lore_adj
    out: dict[str, set[int]] = defaultdict(set)
    n_rows = 0
    for rid, day, hj in conn.execute("SELECT race_id, race_date, horses_json FROM nar_predictions WHERE race_date BETWEEN ? AND ? "
                                     "AND status IN ('ok', 'ok_stale') AND horses_json IS NOT NULL", (NAR_FROM, NAR_UNTIL)):
        n_rows += 1
        ms = nd.marks(lore_adj.apply(nd.display_horses(json.loads(hj), day), day))
        if ms and ms[0][1].get("horse_number") is not None:
            out[rid].add(int(ms[0][1]["horse_number"]))
    return out, {"rows": n_rows, "races": len(out), "races_split": sum(len(v) > 1 for v in out.values())}


# ---- 地方・中央の結果の前の状態 -------------------------------------------------------------------------
def nar_pre(rec: dict) -> tuple[list[dict], dict]:
    """地方のレースごとの {"region", "rid", "day", "state", "whole", "horses": [(鍵, 馬番, 群, 外す理由)]}(結果を読まない)。"""
    import site_nar
    import site_nar_distgate
    import site_nar_jockey
    import site_signals
    rows, conn = site_nar._load(ROOT / "keiba_nar.db")
    rows = [r for r in rows if NAR_FROM <= r["race_date"] <= NAR_UNTIL and r["status"] in ("ok", "ok_stale")
            and str(r["race_id"])[4:6] != "65"]
    xc = ro("keiba_nar.db")  # 外す集合と取り込みの有無(行の形を変えない別の接続)
    k1_set, k1_meta = k1_races(xc, rows)
    hon, hon_meta = honmei_set(xc)
    loaded = {rid for (rid,) in xc.execute("SELECT race_id FROM races WHERE date BETWEEN ? AND ?", (NAR_FROM, NAR_UNTIL))}
    xc.close()
    ids = {r["race_id"] for r in rows}
    k1_meta["records_hit"] = len(rec["k1"] & ids)  # 記録のうち窓の行と当たったレース(鍵の形が違えば 0 になる)
    k1_meta["records_only"] = len((rec["k1"] & ids) - k1_set)  # 記録にあって決まりで作った集合に無いレース(窓の行の中)
    hon_meta["records_hit"] = sum(1 for rid in rec["p183"] if rid in ids)
    hon_meta["records_only"] = sum(1 for rid, ns in rec["p183"].items() if rid in ids for n in ns if n not in hon.get(rid, set()))
    k1_all = k1_set | rec["k1"]
    site_nar.attach_formation(rows, conn)
    jra_runs = site_signals.load_jra_runs(rows)
    err = defaultdict(int)
    for r in rows:
        try:
            r["signals"] = site_signals.nar(r, conn, jra_runs)
        except Exception as exc:  # noqa: BLE001
            r["signals"] = None
            err[f"signals {type(exc).__name__}"] += 1
    site_nar.attach_fade(rows, conn)
    conn.close()
    jcfg = site_nar_jockey.load()
    items, no_sig, unloaded = [], 0, Counter()
    for r in rows:
        rid, day = r["race_id"], r["race_date"]
        whole = "勘①" if rid in k1_all else None
        state = None if rid in loaded else UNLOADED
        if state:
            unloaded[day] += 1
        if not r.get("signals"):
            no_sig += 1
        info = (r.get("signals") or {}).get("info") or {}
        fade = r.get("fade") or {}
        try:
            dg = site_nar_distgate.pick(r)  # features_json と距離だけを読む(DB は読まない)
        except Exception as exc:  # noqa: BLE001
            dg = set()
            err[f"distgate {type(exc).__name__}"] += 1
        tc = (r.get("race") or {}).get("track_code") or str(rid)[4:6]
        horses = []
        for h in r["horses"]:
            num = h.get("horse_number")
            if not num or h.get("scratched"):
                continue
            num = int(num)
            pop = (info.get(num) or {}).get("pop")
            groups = ["地方 全馬"]
            if pop is not None and pop <= 3:
                groups.append("地方 1〜3番人気(表示の時点)")
            en = fade.get(num) or {}
            if en.get("fade") and day >= START["fade"]:
                groups.append("地方 人気ほど来ない")
            if en.get("up") and day >= START["up"]:
                groups.append("地方 上がり好走")
            if en.get("transfer") and day >= START["transfer"]:
                groups.append("地方 人気ほど走らない(転入)")
            j = site_nar_jockey.lookup(tc, h.get("jockey_id"), jcfg)
            if j and day >= START["jockey+"]:
                groups.append("地方 人気以上に来る騎手(この場)" if j["sign"] > 0 else "地方 人気ほど来ない騎手(この場)")
            if num in dg and day >= START["distgate"]:
                groups.append("地方 距離を大きく縮めて外枠")
            why = {whole} if whole else set()
            if num in hon.get(rid, ()) or num in rec["p183"].get(rid, ()):
                why.add("◎")
            horses.append((num, num, groups, sorted(why)))
        items.append({"region": "nar", "rid": rid, "day": day, "state": state, "whole": whole, "horses": horses})
    return items, {"rows": len(rows), "no_signals": no_sig, "errors": dict(err), "k1": k1_meta, "honmei": hon_meta,
                   "unloaded_by_day": dict(sorted(unloaded.items()))}


def jra_pre(rec: dict) -> tuple[list[dict], dict]:
    """中央のレースごとの結果の前の状態(nar_pre と同じ形。鍵は horse_id)。"""
    import graded_trends
    import site_fade
    recs: dict[str, dict] = {}
    for f in sorted((ROOT / "data" / "signals").glob("2026-1*.jsonl")):
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                x = json.loads(line)
                if x.get("kind") == "jra" and JRA_FROM <= x["date"] <= JRA_UNTIL:
                    recs[x["race_id"]] = x  # 追記の順なので最後の行が残る
    main, hist = ro("keiba.db"), ro("keiba_hist.db")
    extra, gconn = ro("keiba_extra.db"), ro("keiba_graded.db")
    grades = json.loads((ROOT / "data" / "graded_races.json").read_text(encoding="utf-8"))
    gidx = graded_trends.Index([main, hist], extra, grades, gconn)
    items, no_prob, rec_only = [], 0, 0
    whole_n, unloaded = Counter(), Counter()
    hits = {"h113": len(rec["h113"] & set(recs)), "p233": len(rec["p233"] & set(recs))}  # 記録のうち窓の行と当たったレース
    for rid, x in recs.items():
        day = x["date"]
        cr = main.execute("SELECT conditions, race_name FROM races WHERE race_id=?", (rid,)).fetchone()
        rule = maiden_reason(*cr) if cr is not None else None
        in_rec = rid in rec["h113"] or rid in rec["p233"]
        if in_rec and rule is None:
            rec_only += 1  # 記録にあって決まりで外れないレース
        whole = rule or ("未勝利" if in_rec else None)
        state = None if cr is not None else UNLOADED
        if whole:
            whole_n[whole] += 1
        if state:
            unloaded[day] += 1
        pr = main.execute("SELECT probs_json FROM predictions WHERE race_id=? AND predicted_at=? AND model_kind='a1:general'",
                          (rid, x["predicted_at"])).fetchone()
        if not pr:
            no_prob += 1
        row = {"a1": ({"probs_json": pr[0] if pr else None}, "pre"), "date": day}
        fade = site_fade.central(row, gidx, {"info": x["horses"]}, conns=[main, hist]) or {}
        horses = []
        for k, info in x["horses"].items():
            pop = info.get("pop")
            groups = ["中央 全馬"]
            if pop is not None and pop <= 3:
                groups.append("中央 1〜3番人気(表示の時点)")
            en = fade.get(k) or {}
            if en.get("fade") and day >= START["jra_fade"]:
                groups.append("中央 人気ほど来ない")
            if en.get("checked") and day >= START["jra_checked"]:
                groups.append("中央 2014〜19年で来にくい")
            if en.get("up") and day >= START["jra_up"]:
                groups.append("中央 上がり好走")
            horses.append((k, info.get("num"), groups, [whole] if whole else []))
        items.append({"region": "jra", "rid": rid, "day": day, "state": state, "whole": whole, "horses": horses})
    for c in (main, hist, extra, gconn):
        c.close()
    return items, {"races": len(recs), "no_probs": no_prob, "excluded_races": dict(whole_n), "records_hit": hits, "records_only": rec_only,
                   "unloaded_by_day": dict(sorted(unloaded.items()))}


def post(items: list[dict], acc: dict, book: Book, read: bool) -> dict:
    """群へ振り分ける。read=False(--check)なら窓の結果を読まず、外さない馬は全部「結果なし」(読んでいない残り)に入る。
    丸ごと外すレースと未取り込みのレースは read=True でも読まない。"""
    conns = {"nar": ro("keiba_nar.db"), "jra": ro("keiba.db")} if read else {}
    no_res = Counter()
    for it in items:
        res = pays = None
        if read and it["whole"] is None and it["state"] is None:
            c = conns[it["region"]]
            res = race_results(c, it["rid"], "horse_number" if it["region"] == "nar" else "horse_id", it["region"])
            if res:
                pays = place_pays(c, it["rid"])
            else:
                no_res[it["region"]] += 1
        for key, num, groups, why in it["horses"]:
            rr = res.get(key) if res else None
            pay = None if pays is None or num is None else pays.get(int(num), 0)
            route(book, acc, groups, set(why), it["rid"], it["day"], rr, pay)
    for c in conns.values():
        c.close()
    return dict(no_res)


# ---- 守りと本体 ---------------------------------------------------------------------------------------
def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def committed() -> bool:
    """道具がコミット済みで、未コミットの変更が無いか。"""
    st = subprocess.run(["git", "status", "--porcelain", "--", TOOL.relative_to(ROOT).as_posix()], cwd=ROOT, capture_output=True)
    return st.returncode == 0 and not st.stdout.strip()


def need_start_line(tool_sha: str, fp: str) -> None:
    """結果を読む前の守り: HEAD の台帳に、道具の名前・sha256 の頭 12 文字・指紋の頭 12 文字を全部含む行がある。"""
    led = subprocess.run(["git", "show", f"HEAD:{LEDGER_REL}"], cwd=ROOT, capture_output=True)
    text = led.stdout.decode("utf-8", "replace") if led.returncode == 0 else ""
    marks = (TOOL.name, f"sha256 {tool_sha[:12]}", f"指紋 {fp[:12]}")
    if not any(all(m in ln for m in marks) for ln in text.splitlines()):
        raise SystemExit(f"HEAD の台帳に開始の行が無い(1 行に「{' / '.join(marks)}」の全部)。結果はまだ読んでいない。"
                         "--check の値で開始の行を書いてコミットしてから")


def load_site() -> None:
    """サイトの部品の置き場所を通し、記録を書く関数を無効にする(2 回目の 2 つに 3 つを足した。道具の経路からは呼ばれないが念のため)。"""
    for p in (ROOT / "src", ROOT / "scripts"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import site_signals
    site_signals.record = lambda *a, **k: False
    for name, attr, stub in (("record_errors", "note", None), ("site_place_trial", "record", False),
                             ("site_nar_value", "record", False), ("site_unwon", "record", False)):
        try:
            mod = __import__(name)
        except Exception:  # noqa: BLE001
            continue
        setattr(mod, attr, lambda *a, _r=stub, **k: _r)


def main(argv: list[str]) -> None:
    check = "--check" in argv[1:]
    tool_sha = sha_file(TOOL)
    meta: dict = {"tool_sha256": tool_sha, "tool_committed": committed(), "check": check,
                  "period": {"nar": [NAR_FROM, NAR_UNTIL], "jra": [JRA_FROM, JRA_UNTIL]}, "start": START, "why_order": list(WHY),
                  "modules": {m: sha_file(ROOT / m)[:12] for m in MODULES}}
    if not check:
        for p in (OUT, STARTED):
            if p.exists():
                raise SystemExit(f"{p.name} がもうある(1 回だけ。始めた印だけなら、前の回が窓の結果を読んだ後で止まった。直さずにユーザーに聞く)")
        if not meta["tool_committed"]:
            raise SystemExit(f"{TOOL.name} がコミットされていないか、未コミットの変更がある(台帳の sha と合わなくなる)")
    load_site()
    rec, rec_bad = recorded()
    meta["records"] = {"k1": len(rec["k1"]), "h113": len(rec["h113"]), "p233": len(rec["p233"]),
                       "p183": sum(len(v) for v in rec["p183"].values()), "unreadable_lines": rec_bad}
    nar_items, meta["nar"] = nar_pre(rec)
    jra_items, meta["jra"] = jra_pre(rec)
    items = nar_items + jra_items
    fp = meta["fingerprint"] = fingerprint(items)
    acc: dict[str, Acc] = defaultdict(Acc)
    book = Book()
    if check:
        post(items, acc, book, read=False)
        bad = balance(book, acc)
        groups = {}
        for g in sorted(book.seen):
            o = book.out(g)
            o["rest_unread"] = o.pop("no_result")  # 窓の結果を読んでいないので、外さない馬は全部ここ
            groups[g] = o
        print(json.dumps({"meta": meta, "balance_bad": bad, "groups": groups}, ensure_ascii=False, indent=1))
        print(f"開始の行に写す: sha256 {tool_sha[:12]}…・指紋 {fp[:12]}…(道具のコミット: {'済み' if meta['tool_committed'] else 'まだ'})")
        return
    need_start_line(tool_sha, fp)
    meta["cal"] = {"nar": build_cal("nar"), "jra": build_cal("jra")}
    STARTED.write_text(json.dumps({"tool_sha256": tool_sha, "fingerprint": fp,
                                   "started_at": datetime.now().astimezone().isoformat(timespec="seconds")}, ensure_ascii=False), encoding="utf-8")
    meta["no_result_races"] = post(items, acc, book, read=True)
    bad = balance(book, acc)
    if bad:
        raise SystemExit(f"全体 = 外した + 結果なし + 数えた が合わない群がある: {bad}(出力は書かない。始めた印は残る)")
    groups = {}
    for g in sorted(set(book.seen) | {g for g, a in acc.items() if a.n}):
        o = acc[g].out()
        base = {"n": o["n"], "races": o.get("races"), "days": o.get("days"), "held": "件数だけ"} if g in HELD else o
        groups[g] = {**base, **book.out(g)}
    verdict = {}
    for g, t in TARGETS.items():
        o = groups.get(g) or {}
        if not o.get("n") or o.get("diff_pt") is None:
            verdict[g] = {"class": "数がない", "n": o.get("n", 0)}
            continue
        c, lean = classify(o["diff_pt"], o["half95_pt"], t)
        verdict[g] = {"class": c, "lean": lean, "target": t[:2], "sign": t[2], "n": o["n"], "diff_pt": o["diff_pt"], "half95_pt": o["half95_pt"],
                      "place_roi": o.get("place_roi"), "roi_half95": o.get("roi_half95")}
    OUT.write_text(json.dumps({"meta": meta, "groups": groups, "verdict": verdict}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{OUT.name} sha256 {sha_file(OUT)}")


if __name__ == "__main__":
    main(sys.argv)
