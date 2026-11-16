"""phase303 1 段目: 場の特徴を予想はもう拾えているか(数え直し、2026-11-17、記述・α なし)。

設計書: reports/phase303_venue_model_gap_design.md v1.0 の 1〜5 章。決めは変えない(下は設計書の写し)。

1 章 対象(読む前に固定。reports/phase303_logs/targets.json。変えない):
- 地方 9: 枠 = 園田 820m・名古屋 920m・門別 1200m・川崎 全体・金沢 全体・姫路 全体・佐賀 1400m、この場の経験 = 園田・高知。
  中央 6: 位置 = 東京 芝・札幌 全体、枠 = 中京 全体・阪神 芝・阪神 ダート、東西 = 京都。
- 側(A − B): 枠 = 外 − 内(中は足し引きしない)、位置 = 前 − 後ろ、経験 = 巧者 − 初めて、東西 = 関西 − 関東。
  群の定義は phase299 の道具(reports/phase299_logs/ の gate・position・experience)の関数をそのまま呼ぶ(書き直さない)。
2 章 予想の見込み(今の画面の数字と同じ作り):
- 中央 = 凍結の予想2(config/model_v2.json の重み・τ・λ2・λ3。読むだけ)の 3着内の見込み。phase286 の frozen_v2・v2_probs と
  m003 の load_races を使う。数えるのは 2021-01-01〜2024-03-29(= phase286 の MAIN1。重みの当てはめ 2024-03-30〜 より前。
  そうでなければ frozen_v2 が止まる)。
- 地方 = 今の地方の予想(config/nar_model.json)→ 温度 → 2・3着内 → 3着内の表示の補正(config/nar_top3_display.json の
  一番新しい版を、レースの日付に関係なく当てる)。作りは scripts/nar_top3_display_fit.py の evaluate_quarter と同じ 3 段。
  数えるのは 2024-01-01〜2026-06-30(経験は phase299 と同じ 2024-07〜)。この期間は重みを当てた期間そのもの。
  経験則の補正(nar_lore_adj)は掛けない。行は 2026-06-30 まで(build_dataset の end)。取り置き・前向きは読まない。
- 突き合わせ: 群は phase299 の窓の全体で作り、頭数が reports/phase299_logs/all/*_counts.json と合わなければ止まる。
  予想の見込みを (race_id, 馬番) で結ぶ。数える期間の中で結べた馬が 9 割未満の範囲があれば止まる。
  量は結べた馬だけで出す(市場との差も同じ馬で出し直す)。
3 章 量(1 頭 = 3着内(0/1)− 見込み、ポイント):
- 側ごとに m = 3着内 − 市場の exp3(phase299 と同じ)/g = 3着内 − 予想の 3着内/d = g −(基準の同じ側の g)。
  基準は phase299 と同じ(地方全場・中央全場・中央全場の同じ芝ダ。東西は中央全場)。
- 主 D = d_A − d_B。副 G = g_A − g_B(場だけ)、M = m_A − m_B(同じ馬での市場版)。
- 区間: 開催日(場 × 日)ブロックのブートストラップ 95%・2,000 回・seed 固定(場と基準は同じ引き直しの中)。
  前半・後半は phase299 の境(枠 = gate.HALF_START・位置 = position.REG の split・経験と東西 = experience.HALF_END 以前が前半)。
4 章 読み方(先に固定):
- まだ拾えていない = D の区間が 0 をまたがず、向きがカルテ(targets.json の contrast_299 の符号)と同じで、前半・後半の D も同じ向き。
- もう拾えている = D の区間が 0 をまたぐ。行き過ぎ = またがず向きがカルテと逆。判定できない = 前半か後半が無い・区間が出ない。
- 量の候補(側ごと)a = 0.5 × d。全部の対象で出し、「まだ拾えていない」でない物は参考と書く。
- 門: 前半と後半の D が同じ向きで、前半の |D| が後半の |D| の 4 倍より小さい(前半の量を後半に当てると後半の |D| が小さくなる)。
- 替わるレースの数: 範囲の数える期間のレースで、側の馬の 3着内の見込みに a を足し(0.1%〜99.9% に収め、勝つ見込みは同じ割合で
  動かす)、3着内の見込みが一番高い馬(同じなら勝つ見込みの高い方、次に馬番の小さい方)が替わったレースの数と全レース数。
- 試した本数 n = 出した区間の数。「確認」と書かない。カルテで特徴を選んだのと同じ窓の読みで、地方は重みを当てた期間。

この道具で決めた細部(設計書に無い所。値を見る前に固定。報告で聞く。DECISIONS にも同じ物):
1. 区間の振り: 場ごとにその場の開催日の数だけ開催日を引き直す(gate.Venue.boot と同じ形)。seed = SEED + gate.ALL_VENUES の
   場の番号(対象によらず同じ場は同じ seed)。範囲の和は場の振りの物、基準は全場の振りの和(場と基準は同じ引き直し)。
   引き直しで頭数が 0 になる回は区間から外して nan_reps に出す。区間はパーセンタイル(2.5%・97.5%)。
2. 区間を出す量は対象ごとに 9: D・G・M と側ごとの m・g・d。頭数 0 で出せない物は数えない。n は counts で決まり(n_planned)、
   run で出した数と合わなければ書かずに止まる。基準の g は点推定だけ(数えない)。
3. 読み方の順(丸める前の値で判定): 区間が出ない・前半か後半が出ない → 判定できない/区間が 0 を含む(lo ≤ 0 ≤ hi。
   ちょうど 0 も含む)→ もう拾えている/向きがカルテと逆 → 行き過ぎ/前半・後半の D がどちらもカルテと同じ向き → まだ拾えていない/
   区間は 0 をまたがずカルテと同じ向きだが前半・後半がそろわない → 判定できない(注記「前半・後半で向きがそろわない」)。
4. 門: 前半・後半の D がどちらも 0 でなく同じ符号で |前半| < 4 × |後半|(4 倍ちょうどは通らない)。前半か後半が出なければ空。
5. 量の候補 a = 0.5 × d(数える期間の全体の点推定)。替わるレース: ◎ は予想の行の全頭(予想のある馬)から選ぶ。足すのは phase299 の
   行で側 A・B に入り予想と結べた馬だけ(中・ほかの群・phase299 の行に無い馬は動かさない)。勝つ見込みは 3着内の見込みの比で動かす
   (足す前の 3着内の見込みが 0 の馬は勝つ見込みを動かさない)。数えるのは範囲の数える期間のレースのうち予想の行があるレース。
6. 結びの率: 範囲(場・基準)ごとに、数える期間の出走馬の全頭(群を問わない)と側 A・B のそれぞれで、予想と結べた割合。
   どれかが 9 割未満なら counts・run とも書かずに止まる(9 割ちょうどは通る)。数える期間に 0 頭の範囲・側も止まる。
7. 中央の予想の行は m003 の load_races(全馬に確定単勝オッズがあるレースだけ)なので、そこで落ちたレースの馬は結べない側に入る。
8. 地方の見込み: finish_probs に X を渡さない(evaluate_quarter と同じ。今の calib は方法 2 で X は要らない)。iso は from が
   一番新しい版(nd.load_top3_display("9999-12-31"))。その版の model_sha256 と今の nar_model.json の sha256 が合うかを counts に
   出す(合わなくても止めない。本番も確かめずに当てている)。
9. 量・区間・前半/後半は数える期間のレースだけ。頭数の照合は phase299 の窓の全体。市場の exp3 は phase299 と同じく窓の全レースに
   掛けてから期間に絞る(地方は ダート・帯広除きの後に ha.market(fit_period=le.NAR_FIT)、中央は phase37 の固定)。
10. 守り: DB を読む前に夜の守り(本体の決め 11/17 で phase286 の resource_guard から替えた): --off-hours なしは phase283 の
    guard_resources(now)(土日・21:30〜07:30・確約の残り 6GB 未満で止まる)。--off-hours あり(ユーザーの指示のとき)は土日と夜の
    止めを外し、パドックの STOP は求めない(置くとその晩の 0:30 の映像の取得が丸ごと休みになる)。確約の残りが 6GB 未満なら止まる。
    出力の guard に off_hours・night・weekend・paddock_stop(有無の記録だけ)・commit_free_gb・checked_at を残す。凍結のハッシュ(m003 の freeze_mismatches)が違えば止まる。
    中央は gate.jra_guard()(keiba_jv.lock がある、または keiba_jv.db が 11/16 21:00 より古ければ止まる)。
    run は venue_gap.json があれば止まる。counts と件数(対象ごとの件数・照合・結びの率・窓・予想の行の数)が合わなければ止まる。
    json と md を作り終えてから書く。

使い方(本体のフォルダで。どれも -B を付ける):
  uv run python -B reports/phase303_logs/venue_gap.py counts [--off-hours]
      成績を出さない(範囲ごとのレース数・側の頭数・結べた割合・期間・phase299 との照合・HEAD)→ venue_gap_counts.json。何度でも。
  uv run python -B reports/phase303_logs/venue_gap.py run [--off-hours]
      1 回だけ → venue_gap.json・venue_gap.md(venue_gap.json があれば止まる)
  uv run python -B reports/phase303_logs/venue_gap.py selftest
      DB を使わない作り物で、読み方・門・量の候補・替わるレース・結びの率・区間・拾えている/いない作り物を確かめる(標準出力だけ)
  --off-hours はユーザーの指示のときだけ(土日と夜の止めを外す。パドックの STOP は求めない・置かない)。
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # import する元の道具・class_front・scripts のフォルダに __pycache__ を作らない

import argparse  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
from collections import Counter  # noqa: E402
from datetime import date as _date, datetime, time as dt_time, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent  # reports/phase303_logs
ROOT = HERE.parents[1]
P299 = ROOT / "reports" / "phase299_logs"
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))
sys.path.insert(0, str(P299))  # 元の道具(gate・position・experience・market)

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402

import experience  # noqa: E402
import gate  # noqa: E402
import market  # noqa: E402
import position  # noqa: E402

TARGETS = HERE / "targets.json"
PADDOCK_STOP = ROOT / "data" / "paddock" / "STOP"  # 有無を記録するだけ(求めない・置かない)
OUT, REPORT, COUNTS = HERE / "venue_gap.json", HERE / "venue_gap.md", HERE / "venue_gap_counts.json"
SRC_COUNTS = {"gate": P299 / "all" / "gate_counts.json", "position": P299 / "all" / "position_counts.json",
              "exp": P299 / "all" / "experience_counts.json", "ew": P299 / "all" / "experience_counts.json"}
DESIGN = "reports/phase303_venue_model_gap_design.md v1.0 1〜5章"
PERIOD = {"jra": ("2021-01-01", "2024-03-29"), "nar": ("2024-01-01", "2026-06-30")}  # 数える期間(2 章)
REGION_ORDER = ("jra", "nar")  # 読む順(中央の守りで止まるなら重い地方を読む前に止まる)
TAG = {"jra": "中央", "nar": "地方"}
N_BOOT, SEED = 2000, 3030300
LINK_MIN = 0.9
SHRINK = 0.5
P3_LO, P3_HI = 0.001, 0.999
GATE_RATIO = 4.0
SIDE_CODE = {"gate": {2: 0, 0: 1}, "position": {0: 0, 2: 1}, "exp": {0: 0, 2: 1}, "ew": {0: 0, 1: 1}}  # 元の群 → 側(0 = A・1 = B)
KIND_JP = {"gate": "枠", "position": "位置", "exp": "この場の経験", "ew": "東西"}
IV_KEYS = ("M", "G", "D", "m_A", "m_B", "g_A", "g_B", "d_A", "d_B")
R_YET, R_DONE, R_OVER, R_NA = "まだ拾えていない", "もう拾えている", "行き過ぎ", "判定できない"
NOTE_HALF = "前半・後半で向きがそろわない"
HEAD_LINE = "カルテで特徴を選んだのと同じ窓の読みで確かめではない・地方は予想の重みを当てた期間なので残りは小さめに出る"
SKIP_KEYS = ("commit", "made_at", "guard", "source")  # run で counts と比べないキー
NAN = float("nan")
DECISIONS = [
    "区間の振り: 場ごとに開催日を引き直す(gate と同じ形)、seed = SEED + gate.ALL_VENUES の場の番号。基準は全場の振りの和。"
    "頭数 0 の回は外して nan_reps に出す",
    "区間を出す量は対象ごとに D・G・M と側ごとの m・g・d の 9(頭数 0 の物を除く)。基準の g は点推定だけ",
    "読み方の順: 区間か前半・後半が出ない → 判定できない/lo ≤ 0 ≤ hi → もう拾えている/カルテと逆 → 行き過ぎ/"
    "前半・後半とも同じ向き → まだ拾えていない/前半・後半がそろわない → 判定できない(注記)。丸める前の値で判定",
    "門: 前半・後半の D が 0 でなく同じ符号で |前半| < 4 × |後半|(4 倍ちょうどは通らない)",
    "替わるレース: ◎ は予想のある全頭から選ぶ。足すのは側 A・B で予想と結べた馬だけ。勝つ見込みは 3着内の見込みの比で動かす。"
    "数えるのは範囲の数える期間のレースのうち予想の行があるレース",
    "結びの率: 範囲(場・基準)ごとに全頭と側 A・B で、9 割未満なら止まる(9 割ちょうどは通る)",
    "中央の予想の行は m003 の load_races(全馬に確定単勝オッズがあるレース)。地方は finish_probs に X を渡さない。"
    "iso は from が一番新しい版で、model_sha256 が今のモデルと合うかを counts に出す(止めない)",
]


# ---- 部品 ------------------------------------------------------------------------------------
def _jd(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(f"JSON にできない: {type(o)}")


def _norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=_jd))


def pt(x) -> float | None:
    if x is None:
        return None
    x = float(x)
    return round(x * 100, 2) if np.isfinite(x) else None


def ratio(num, den):
    num, den = np.asarray(num, dtype=float), np.asarray(den, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)


def load_targets() -> dict:
    data = json.loads(TARGETS.read_text(encoding="utf-8"))
    names = {"gate": (gate.GROUPS[2], gate.GROUPS[0]), "position": ("前", "後ろ"),
             "exp": (experience.EXP_G[0], experience.EXP_G[2]), "ew": (experience.EW_G[0], experience.EW_G[1])}
    for k, v in data["sides"].items():
        if tuple(v) != names[k]:
            raise SystemExit(f"targets.json の側 {k} {v} が元の道具の群 {names[k]} と違う")
    if len(data["targets"]) != 15:
        raise SystemExit(f"対象が 15 でない: {len(data['targets'])}")
    return data


def scope_names(t: dict) -> tuple[str, str]:
    """(phase299 の範囲の名前, 基準の名前)。道具ごとの名前の作りに訳す(無ければ後で止まる)。"""
    if "_names" in t:  # selftest の作り物だけ
        return tuple(t["_names"])
    tag, v, s, d = TAG[t["region"]], t["venue"], t["surface"], t["dist"]
    k = t["kind"]
    if k == "gate":
        name = f"{tag} {v} {s} {d}m" if d else (f"{tag} {v} {s}" if s else f"{tag} {v} 全体")
        base = f"{tag} 全場" if t["region"] == "nar" else (f"中央 全場 {s}" if s else "中央 全場")
        return name, base
    if k == "position":
        if d:
            raise SystemExit(f"{t['id']}: 位置のコースは対象に無い")
        return (f"中央|{v}|{s}" if s else f"中央|{v}"), (f"中央|全場|{s}" if s else "中央|全場")
    if s or d:
        raise SystemExit(f"{t['id']}: 経験・東西は場の全体だけ")
    if k == "exp":
        return v, ("地方全場" if t["region"] == "nar" else "中央全場")
    if k == "ew":
        return v, "中央全場"  # 東西は元の道具に基準が無い。設計書 3 章のとおり中央全場(経験の道具の同じ名前の範囲)
    raise SystemExit(f"知らない見方 {k}")


def period_of(t: dict) -> tuple[str, str]:
    s, e = PERIOD[t["region"]]
    if t["kind"] in ("exp", "ew"):
        a, b = experience.EVAL[t["region"]]
        s, e = max(s, a), min(e, b)
    return s, e


def half_first(t: dict, d: str) -> bool:
    """前半か(phase299 の境)。"""
    if t["kind"] in ("exp", "ew"):
        return d <= experience.HALF_END[t["region"]]
    if t["kind"] == "position":
        return d < position.REG[t["region"]]["split"]
    return d < gate.HALF_START[t["region"]]


def half_text(t: dict) -> str:
    if t["kind"] in ("exp", "ew"):
        return f"{experience.HALF_END[t['region']]} までが前半"
    if t["kind"] == "position":
        return f"{position.REG[t['region']]['split']} から後半"
    return f"{gate.HALF_START[t['region']]} から後半"


# ---- 1 地域 × 1 見方の行(phase299 の群 + 市場の exp3 + 予想の見込み) --------------------------------
class Frame:
    """レースの表(race_id・場・日・使うか)と 1 頭 1 行の配列、範囲の名前 → レースの印。"""

    def __init__(self, kind: str, races: list[tuple], rows: list[tuple], masks: dict):
        self.kind = kind
        self.rid = [r[0] for r in races]
        self.venue = np.array([r[1] for r in races], dtype=object)
        self.date = np.array([r[2] for r in races], dtype="U10")
        self.used = np.array([bool(r[3]) for r in races], dtype=bool)
        A = np.array(rows, dtype=float).reshape(-1, 7)  # (ri, 馬番, 群, 3着内, exp3, p3, pw)
        self.ri = A[:, 0].astype(np.int64)
        self.num = A[:, 1].astype(np.int64)
        self.grp = A[:, 2].astype(np.int64)
        self.top3, self.exp3, self.p3, self.pw = A[:, 3], A[:, 4], A[:, 5], A[:, 6]
        self.masks = {k: np.asarray(v, dtype=bool) for k, v in masks.items()}
        order = np.argsort(self.ri, kind="stable")
        self._order = order
        self._start = np.searchsorted(self.ri[order], np.arange(len(races) + 1))

    def horses_of(self, i: int) -> np.ndarray:
        return self._order[self._start[i]:self._start[i + 1]]


def _link(preds: dict, rid: str, num: int) -> tuple[float, float]:
    p = preds.get(rid)
    if p is None or num not in p[0]:
        return NAN, NAN
    j = p[0][num]
    return float(p[1][j]), float(p[2][j])


def build_gate_frame(sel: list, tc: dict, scopes: dict, names: set, preds: dict) -> Frame:
    """枠: gate.gate_groups の 0 = 内・1 = 中・2 = 外。範囲は gate の Scope.has(roi.py の gate_rows と同じ呼び方)。"""
    miss = names - set(scopes)
    if miss:
        raise SystemExit(f"gate の範囲に無い名前 {sorted(miss)}")
    races, rows, masks = [], [], {n: [] for n in names}
    for r, b in sel:
        ri = len(races)
        races.append((r.race_id, b["venue"], b["date"], True))
        c = gate.cond_class(tc.get(r.race_id))
        for n in names:
            masks[n].append(scopes[n].has(b["venue"], b["surface"], b["distance"], c))
        g = gate.gate_groups([x.number for x in r.runners])
        for x in r.runners:
            num = int(x.number)
            rows.append((ri, num, g[x.number], float(x.top3), float(x.exp3), *_link(preds, r.race_id, num)))
    return Frame("gate", races, rows, masks)


def build_position_frame(sel: list, pre: dict, names: set, preds: dict) -> Frame:
    """位置: position.collect の pre(発走前の位置)。7 割で除いたレース(used でない)は行を作らない(印は残す)。"""
    rc = position.regs("all")["jra"]
    races, rows, masks = [], [], {n: [] for n in names}
    for r, b in sel:
        ri = len(races)
        p = pre[r.race_id]
        races.append((r.race_id, b["venue"], b["date"], p["used"]))
        keys = set(position.scope_keys(rc, b["venue"], b["surface"], b["distance"]))
        for n in names:
            masks[n].append(n in keys)
        if not p["used"]:
            continue
        for x in r.runners:
            num = int(x.number)
            rows.append((ri, num, p["groups"][x.number], float(x.top3), float(x.exp3), *_link(preds, r.race_id, num)))
    for n in names:
        if not any(masks[n]):
            raise SystemExit(f"position の範囲 {n} にレースが無い")
    return Frame("position", races, rows, masks)


def build_exp_frame(region: str, kind: str, sel: list, prep: dict, names: set, preds: dict) -> Frame:
    """経験(feats[...][0]: 0 巧者・2 初めて)と東西(feats[...][2]: 0 関西・1 関東)。評価のレースだけ(roi.py の experience_rows と同じ)。"""
    ent = {n: (codes, surfs) for n, codes, surfs in experience.unique_scopes(region, "all")}
    miss = names - set(ent)
    if miss:
        raise SystemExit(f"experience の範囲に無い名前 {sorted(miss)}")
    fi = 0 if kind == "exp" else 2
    ev, feats = prep["ev"], prep["feats"]
    races, rows, masks, seen = [], [], {n: [] for n in names}, set()
    for r, _ in sel:
        m = ev.get(r.race_id)
        if m is None:
            continue
        if r.track != m["tc"] or r.date != m["date"] or r.surface != m["surface"]:
            raise SystemExit(f"load_races と experience の場・日・芝ダが違う {r.race_id}")
        seen.add(r.race_id)
        ri = len(races)
        races.append((r.race_id, m["venue"], m["date"], True))
        for n in names:
            codes, surfs = ent[n]
            masks[n].append(m["tc"] in codes and m["surface"] in surfs)
        for x in r.runners:
            f = feats.get((r.race_id, x.horse_id))
            if f is None:
                raise SystemExit(f"群の無い馬 {r.race_id} {x.horse_id}")
            num = int(x.number)
            rows.append((ri, num, f[fi], float(x.top3), float(x.exp3), *_link(preds, r.race_id, num)))
    if seen != set(ev):
        raise SystemExit(f"{region}: 評価のレースのうち load_races に無い物 {len(set(ev) - seen)}")
    return Frame(kind, races, rows, masks)


# ---- phase299 の counts との照合(窓の全体。成績を使わない) --------------------------------------------
def orig_counts(t: dict, fr: Frame, name: str) -> dict:
    m = fr.masks[name]
    region, k = t["region"], fr.kind
    hm = m[fr.ri] & fr.used[fr.ri]
    g = Counter(fr.grp[hm].tolist())
    if k == "gate":
        hs = gate.HALF_START[region]
        return {"races": int(m.sum()), "half_races": [int((m & (fr.date < hs)).sum()), int((m & (fr.date >= hs)).sum())],
                "blocks": len(set(zip(fr.venue[m].tolist(), fr.date[m].tolist()))),
                "horses": {x: g.get(i, 0) for i, x in enumerate(gate.GROUPS)}}
    if k == "position":
        u = m & fr.used
        sp = position.REG[region]["split"]
        return {"races": int(m.sum()), "used": int(u.sum()), "前半 used": int((u & (fr.date < sp)).sum()),
                "後半 used": int((u & (fr.date >= sp)).sum()),
                "heads_used": {"front": g.get(0, 0), "mid": g.get(1, 0), "back": g.get(2, 0), "unknown": g.get(-1, 0)}}
    he = experience.HALF_END[region]
    out = {"races": int(m.sum()), "races_half": [int((m & (fr.date <= he)).sum()), int((m & (fr.date > he)).sum())],
           "runners": int(hm.sum())}
    if k == "exp":
        out["経験"] = {experience.EXP_G[i]: c for i, c in sorted(g.items()) if c}
    else:
        out["東西"] = {experience.EW_LABEL[i]: c for i, c in sorted(g.items()) if c}
    return out


def stored_counts(t: dict, kind: str, src: dict, name: str) -> dict:
    s = src[t["region"]]
    if kind == "gate":
        x = s["scopes"][name]
        return {"races": x["races"], "half_races": x["half_races"], "blocks": x["blocks"], "horses": x["horses"]}
    if kind == "position":
        x = s["scopes"][name]
        return {"races": x["races"], "used": x["used"], "前半 used": x["前半"]["used"], "後半 used": x["後半"]["used"],
                "heads_used": x["heads_used"]}
    x = s["check"]["scopes"][name]
    key = "経験" if kind == "exp" else "東西"
    return {"races": x["races"], "races_half": x["races_half"], "runners": x["runners"], key: x.get(key, {})}


# ---- 対象 1 つの件数・行(counts と run で同じ物) ----------------------------------------------------
def target_part(t: dict, fr: Frame, preds: dict, src: dict | None = None, window: dict | None = None) -> tuple[dict, dict, list]:
    """(counts の中身(成績を使わない), 量に使う行, 替わるレースの材料)。"""
    tname, bname = scope_names(t)
    for n in (tname, bname):
        if n not in fr.masks:
            raise SystemExit(f"{t['id']}: 範囲 {n} の印が無い")
    s, e = period_of(t)
    rin = (fr.date >= s) & (fr.date <= e) & fr.used
    rt, rb = fr.masks[tname] & rin, fr.masks[bname] & rin
    smap = SIDE_CODE[fr.kind]
    side = np.array([smap.get(int(x), -1) for x in fr.grp], dtype=np.int64)
    linked = np.isfinite(fr.p3) & np.isfinite(fr.pw)
    ht, hb = rt[fr.ri], rb[fr.ri]
    part = {"id": t["id"], "region": t["region"], "kind": t["kind"], "venue": t["venue"],
            "scope_299": tname, "base_299": bname, "contrast_299": t["contrast_299"], "period": [s, e],
            "half_split": half_text(t)}
    if src is not None:
        src_kind = src[fr.kind]  # src は見方(gate・position・exp・ew)ごとの counts の中身(本体の直し 11/17: 地域で引いて落ちていた)
        orig = {}
        for role, n in (("target", tname), ("base", bname)):
            mine, st = _norm(orig_counts(t, fr, n)), _norm(stored_counts(t, fr.kind, src_kind, n))
            orig[role] = {"name": n, "mine": mine, "stored": st, "same": mine == st}
        orig["window_same"] = _norm(src_kind[t["region"]]["window"]) == _norm(window)
        part["orig_299"] = orig
    hf = np.array([half_first(t, d) for d in fr.date.tolist()], dtype=bool)
    part["races"] = {"target": int(rt.sum()), "base": int(rb.sum())}
    part["races_half"] = {"target": [int((rt & hf).sum()), int((rt & ~hf).sum())],
                          "base": [int((rb & hf).sum()), int((rb & ~hf).sum())]}
    part["blocks"] = {"target": len(set(zip(fr.venue[rt].tolist(), fr.date[rt].tolist()))),
                      "base": len(set(zip(fr.venue[rb].tolist(), fr.date[rb].tolist())))}
    heads, link = {}, {}
    for role, hm in (("target", ht), ("base", hb)):
        heads[role], link[role] = {}, {}
        for lab, sm in (("全頭", np.ones(len(side), dtype=bool)), ("A", side == 0), ("B", side == 1)):
            n = int((hm & sm).sum())
            k = int((hm & sm & linked).sum())
            heads[role][lab] = n
            link[role][lab] = {"linked": k, "horses": n, "share": round(k / n, 4) if n else None}
    part["horses"] = heads
    part["linked"] = link
    shares = [v["share"] for r in link.values() for v in r.values()]
    part["linked_share_min"] = None if any(x is None for x in shares) else min(shares)
    lk = {(role, lab): link[role][lab]["linked"] for role in link for lab in ("A", "B")}
    a_t, b_t, a_b, b_b = lk[("target", "A")] > 0, lk[("target", "B")] > 0, lk[("base", "A")] > 0, lk[("base", "B")] > 0
    part["n_planned"] = int(2 * a_t + 2 * b_t + (a_t and a_b) + (b_t and b_b) + 2 * (a_t and b_t) + (a_t and b_t and a_b and b_b))
    # 量に使う行(数える期間・結べた馬・側 A/B・場か基準)
    m = (ht | hb) & linked & (side >= 0)
    H = {"venue": fr.venue[fr.ri[m]], "date": fr.date[fr.ri[m]], "side": side[m], "tgt": ht[m], "base": hb[m],
         "top3": fr.top3[m], "exp3": fr.exp3[m], "p3": fr.p3[m]}
    # 替わるレースの材料: 範囲の数える期間のレースのうち予想の行があるレース
    swaps = []
    for i in np.flatnonzero(rt):
        p = preds.get(fr.rid[i])
        if p is None:
            continue
        nums, p3, pw = p[3], p[1], p[2]
        sd = np.full(len(nums), -1, dtype=np.int64)
        for h in fr.horses_of(int(i)):
            if side[h] >= 0 and linked[h]:
                sd[p[0][int(fr.num[h])]] = side[h]
        swaps.append((nums, p3, pw, sd))
    part["swap_races"] = {"target_races": int(rt.sum()), "with_pred": len(swaps)}
    return part, H, swaps


def link_guard(parts: dict) -> None:
    """結べた馬が 9 割未満(または 0 頭)の範囲・側があれば止まる。"""
    bad = []
    for tid, p in parts.items():
        for role, r in p["linked"].items():
            for lab, v in r.items():
                if v["horses"] == 0:
                    bad.append(f"{tid} {role} {lab} 0 頭")
                elif v["linked"] < LINK_MIN * v["horses"]:
                    bad.append(f"{tid} {role} {lab} {v['linked']}/{v['horses']}")
    if bad:
        raise SystemExit("予想と結べた馬が 9 割未満(または 0 頭)の範囲がある: " + "; ".join(bad))


def orig_guard(parts: dict) -> None:
    bad = [f"{tid} {role}" for tid, p in parts.items() for role in ("target", "base")
           if not p.get("orig_299", {}).get(role, {}).get("same", False)]
    bad += [f"{tid} 窓" for tid, p in parts.items() if not p.get("orig_299", {}).get("window_same", False)]
    if bad:
        raise SystemExit(f"phase299 の all/*_counts.json と頭数・窓が合わない: {bad}")


# ---- 量と区間(純粋。run と selftest で同じ物) ----------------------------------------------------
def cube(H: dict, t: dict, order: tuple, want_w: bool = False):
    """場ごとに [開催日, 場/基準 2, 側 2, (頭数・3着内・exp3・p3)] を作り、全体・前半・後半の和と 2,000 回の引き直しの和を返す。"""
    tot = np.zeros((3, 2, 2, 4))
    Bt, Bb = np.zeros((N_BOOT, 2, 4)), np.zeros((N_BOOT, 2, 4))
    ws = {}
    present = set(H["venue"].tolist())
    unknown = present - set(order)
    if unknown:
        raise SystemExit(f"{t['id']}: 知らない場 {sorted(unknown)}")
    for v in [x for x in order if x in present]:
        idx = H["venue"] == v
        ud, bi = np.unique(H["date"][idx], return_inverse=True)
        nb = len(ud)
        X = np.zeros((nb, 2, 2, 4))
        vals = np.stack([np.ones(int(idx.sum())), H["top3"][idx], H["exp3"][idx], H["p3"][idx]], axis=1)
        sd, tg, bs = H["side"][idx], H["tgt"][idx], H["base"][idx]
        np.add.at(X, (bi[tg], 0, sd[tg]), vals[tg])
        np.add.at(X, (bi[bs], 1, sd[bs]), vals[bs])
        first = np.array([half_first(t, d) for d in ud.tolist()], dtype=bool)
        tot[0] += X.sum(axis=0)
        tot[1] += X[first].sum(axis=0)
        tot[2] += X[~first].sum(axis=0)
        rng = np.random.default_rng(SEED + order.index(v))
        W = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=N_BOOT).astype(float)
        B = (W @ X.reshape(nb, -1)).reshape(N_BOOT, 2, 2, 4)
        Bt += B[:, 0]
        Bb += B[:, 1]
        if want_w:
            ws[v] = (W, ud)
    return tot, Bt, Bb, ws


def measures(St: np.ndarray, Sb: np.ndarray) -> dict:
    """St・Sb [..., 側 2, 4] → 割合の量(pt は ×100)。"""
    m = ratio(St[..., 1] - St[..., 2], St[..., 0])
    g = ratio(St[..., 1] - St[..., 3], St[..., 0])
    gb = ratio(Sb[..., 1] - Sb[..., 3], Sb[..., 0])
    d = g - gb
    return {"M": m[..., 0] - m[..., 1], "G": g[..., 0] - g[..., 1], "D": d[..., 0] - d[..., 1],
            "m_A": m[..., 0], "m_B": m[..., 1], "g_A": g[..., 0], "g_B": g[..., 1], "d_A": d[..., 0], "d_B": d[..., 1],
            "gb_A": gb[..., 0], "gb_B": gb[..., 1]}


def interval(est, halves, reps: np.ndarray) -> dict:
    """点推定・区間・前半/後半(丸める前の値も raw に持つ。json に出す前に外す)。"""
    est = float(est)
    h = [float(x) for x in halves]
    ok = np.isfinite(reps)
    lo = hi = None
    if np.isfinite(est) and ok.any():
        lo, hi = (float(x) for x in np.percentile(reps[ok], [2.5, 97.5]))
    return {"est": pt(est), "lo": pt(lo), "hi": pt(hi), "half": [pt(x) for x in h], "nan_reps": int((~ok).sum()),
            "raw": (est, lo, hi, h[0], h[1])}


def reading(raw: tuple, sign: int) -> tuple[str, str | None]:
    """4 章の読み方(DECISIONS 3 の順)。raw = (est, lo, hi, 前半, 後半)、sign = カルテの A − B の符号。"""
    est, lo, hi, h1, h2 = raw
    if lo is None or hi is None or not np.isfinite(est):
        return R_NA, "区間が出ない"
    if not (np.isfinite(h1) and np.isfinite(h2)):
        return R_NA, "前半か後半が無い"
    if lo <= 0 <= hi:
        return R_DONE, None
    s = 1 if lo > 0 else -1
    if s != sign:
        return R_OVER, None
    if h1 * s > 0 and h2 * s > 0:
        return R_YET, None
    return R_NA, NOTE_HALF


def gate_pass(h1: float, h2: float) -> bool | None:
    """門: 前半と後半の D が同じ向き(どちらも 0 でない)で、|前半| < 4 × |後半|。出なければ None。"""
    if not (np.isfinite(h1) and np.isfinite(h2)):
        return None
    return bool(h1 * h2 > 0 and abs(h1) < GATE_RATIO * abs(h2))


def pick(p3: np.ndarray, pw: np.ndarray, nums: np.ndarray) -> int:
    """3着内の見込みが一番高い馬(同じなら勝つ見込みの高い方、次に馬番の小さい方)の位置(phase286 の pick_honmei と同じ規則)。"""
    return min(range(len(p3)), key=lambda i: (-p3[i], -pw[i], nums[i]))


def adjust(p3: np.ndarray, pw: np.ndarray, sd: np.ndarray, a: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """側 A(0)・B(1)の馬の 3着内の見込みに a を足して 0.1%〜99.9% に収め、勝つ見込みを同じ割合で動かす。"""
    p3n, pwn = p3.astype(float).copy(), pw.astype(float).copy()
    for s in (0, 1):
        m = sd == s
        if m.any():
            p3n[m] = np.clip(p3[m] + a[s], P3_LO, P3_HI)
            pwn[m] = np.where(p3[m] > 0, pw[m] * p3n[m] / np.where(p3[m] > 0, p3[m], 1.0), pw[m])
    return p3n, pwn


def swap_count(swaps: list, a: tuple[float, float]) -> dict:
    changed = 0
    for nums, p3, pw, sd in swaps:
        i0 = pick(p3, pw, nums)
        p3n, pwn = adjust(p3, pw, sd, a)
        changed += int(nums[pick(p3n, pwn, nums)] != nums[i0])
    return {"changed": changed, "races": len(swaps)}


def analyze_target(t: dict, part: dict, H: dict, swaps: list, order: tuple = tuple(gate.ALL_VENUES)) -> dict:
    tot, Bt, Bb, _ = cube(H, t, order)
    Q, Q1, Q2, QB = measures(tot[0, 0], tot[0, 1]), measures(tot[1, 0], tot[1, 1]), measures(tot[2, 0], tot[2, 1]), measures(Bt, Bb)
    ivs = {k: interval(Q[k], (Q1[k], Q2[k]), QB[k]) for k in IV_KEYS}
    sign = 1 if t["contrast_299"] > 0 else -1
    word, note = reading(ivs["D"]["raw"], sign)
    D1, D2 = ivs["D"]["raw"][3], ivs["D"]["raw"][4]
    a = (SHRINK * float(Q["d_A"]), SHRINK * float(Q["d_B"]))
    a_ok = all(np.isfinite(x) for x in a)
    rec = {"id": t["id"], "region": t["region"], "kind": t["kind"], "venue": t["venue"], "scope_299": part["scope_299"],
           "base_299": part["base_299"], "contrast_299": t["contrast_299"], "period": part["period"],
           "half_split": part["half_split"],
           "heads": {"target": {"A": int(tot[0, 0, 0, 0]), "B": int(tot[0, 0, 1, 0])},
                     "base": {"A": int(tot[0, 1, 0, 0]), "B": int(tot[0, 1, 1, 0])}},
           "base_g": {"A": pt(Q["gb_A"]), "B": pt(Q["gb_B"])},
           "values": {k: {x: v for x, v in iv.items() if x != "raw"} for k, iv in ivs.items()},
           "reading": word, "reading_note": note, "gate": gate_pass(D1, D2),
           "a_pt": {"A": pt(a[0]) if a_ok else None, "B": pt(a[1]) if a_ok else None},
           "a_role": "候補" if word == R_YET else "参考",
           "swap": swap_count(swaps, a) if a_ok else None}
    rec["n_intervals"] = sum(1 for iv in rec["values"].values() if iv["lo"] is not None)
    return rec


# ---- 読み込み(DB はここだけ。counts・run の中だけで呼ぶ) -------------------------------------------
def guard_check(off_hours: bool, now: datetime, free_gb: float | None, paddock_stop: bool,
                quiet: tuple[dt_time, dt_time] = (dt_time(7, 30), dt_time(21, 30)), min_gb: float = 6.0) -> dict:
    """夜の守りの判定(純粋。時刻・確約の残り・STOP の有無を引数で受ける)。
    off_hours なし = phase283 の guard_resources と同じ規則(土日・21:30〜07:30・確約の残り 6GB 未満で止まる)。
    off_hours あり(ユーザーの指示のとき)= 土日と夜の止めを外す。パドックの STOP は求めない(置くとその晩の 0:30 の映像の取得が
    丸ごと休みになるため。本体の決め 11/17)。有無は記録するだけ。確約の残りが 6GB 未満なら止まる。"""
    night = not (quiet[0] <= now.time() < quiet[1])
    weekend = now.weekday() >= 5
    if not off_hours:
        if weekend:
            raise SystemExit("土日(開催日)は動かさない")
        if night:
            raise SystemExit("21:30〜07:30 はパドックの夜の処理の時間なので動かさない")
    if free_gb is not None and free_gb < min_gb:
        raise SystemExit(f"確約の残りが {free_gb}GB(< {min_gb}GB)。他の重い処理が終わってから")
    out = {"checked_at": now.isoformat(timespec="seconds"), "commit_free_gb": free_gb}
    if off_hours:
        out.update({"off_hours": True, "night": night, "weekend": weekend, "paddock_stop": bool(paddock_stop)})
    return out


def resource_guard(off_hours: bool) -> dict:
    """DB を読む前の夜の守り。off_hours なしは今までどおり phase283 の guard_resources(now)。
    off_hours ありは guard_check(phase283 の時間帯と 6GB の値・commit_free_gb を渡す。STOP は求めない)。"""
    import phase283_web_ideas as g283  # noqa: E402  (selftest では import しない)
    now = datetime.now(g283.p.JST)
    if not off_hours:
        return g283.guard_resources(now)
    return guard_check(True, now, g283.commit_free_gb(), PADDOCK_STOP.exists(), (g283.QUIET_FROM, g283.QUIET_TO),
                       g283.MIN_COMMIT_GB)


def guards(off_hours: bool) -> dict:
    """夜の守り(DB を読む前)と凍結のハッシュ。"""
    g = resource_guard(off_hours)
    import phase286_going as pg  # noqa: E402  (selftest では import しない)
    bad = pg.mg.freeze_mismatches()
    if bad:
        raise SystemExit(f"凍結のハッシュが違う: {bad}")
    return _norm(g)


def load_preds(region: str) -> tuple[dict, dict]:
    """予想の見込み {race_id: ({馬番: 位置}, p3, pw, 馬番の並び)}(数える期間だけ)と、出どころの記録。"""
    s, e = PERIOD[region]
    preds: dict = {}

    def put(rid, nums, p3, pw):
        nums = np.array([int(x) for x in nums], dtype=np.int64)
        if len(set(nums.tolist())) != len(nums):
            raise SystemExit(f"予想の行の馬番が重複している {rid}")
        if rid in preds:
            raise SystemExit(f"予想の行の race_id が重複している {rid}")
        preds[rid] = ({int(n): j for j, n in enumerate(nums)}, np.asarray(p3, dtype=float), np.asarray(pw, dtype=float), nums)

    if region == "jra":
        import phase286_going as pg  # noqa: E402
        if tuple(pg.MAIN1) != PERIOD["jra"]:
            raise SystemExit(f"中央の数える期間 {PERIOD['jra']} が phase286 の MAIN1 {pg.MAIN1} と違う")
        model, idx, cal, art = pg.frozen_v2()  # 重みの当てはめの始めが期間の終わりより後でなければ止まる
        races, info = pg.mg.load_races()
        n_all = len(races)
        for r in races:
            if s <= r["date"] <= e:
                pw, p3 = pg.v2_probs(r, model, idx, cal)
                row = r["row"]
                put(row.race_id, [row.horse_numbers[k] for k in row.keys], p3, pw)
        del races
        gc.collect()
        meta = {"model": "凍結の予想2(config/model_v2.json)", "train_period": art["train_period"], "fitted_at": art["fitted_at"],
                "calibration": cal, "load": info, "rows_all": n_all, "races_in_period": len(preds), "period": [s, e]}
        return preds, _norm(meta)
    from keiba_ai import nar_display as nd  # noqa: E402
    from keiba_ai import nar_model as nm  # noqa: E402
    from keiba_ai.model_v2 import ConditionalLogit  # noqa: E402
    art = nm.load_artifact()
    if art is None:
        raise SystemExit("config/nar_model.json を読めない")
    model = ConditionalLogit(**art.model)
    vers = [v for v in json.loads(nd.TOP3_DISPLAY_PATH.read_text(encoding="utf-8")).get("versions", []) if v.get("from")]
    iso = nd.load_top3_display("9999-12-31")  # 一番新しい版をレースの日付に関係なく当てる(2 章)
    if iso is None or not vers:
        raise SystemExit("config/nar_top3_display.json に版が無い")
    latest = max(vers, key=lambda v: v["from"])
    model_sha = hashlib.sha256(nm.MODEL_PATH.read_bytes()).hexdigest()
    tau = art.calibration.get("tau", 1.0)
    cal = {k: v for k, v in art.calibration.items() if k != "tau"}
    rows = nm.subset(nm.build_dataset(end=e, rows_from=s), nm.FEATURES)
    if rows and max(r.date for r in rows) > e:
        raise SystemExit("地方の行に 2026-06-30 より後がある")
    n_all = len(rows)
    for r in rows:
        if s <= r.date <= e:
            win = nm.apply_tau(model.win_probabilities(r.X), tau)
            t2, t3 = nm.finish_probs(win, cal)
            n2, n3 = nd.apply_top3_display(win, t2, t3, iso)
            put(r.race_id, [r.horse_numbers[k] for k in r.keys], n3, win)
    del rows
    gc.collect()
    meta = {"model": f"config/nar_model.json({art.kind})", "model_sha256": model_sha, "fitted_at": art.fitted_at,
            "calibration": dict(art.calibration), "iso_from": latest["from"], "iso_model_sha256": latest.get("model_sha256"),
            "iso_model_same": latest.get("model_sha256") == model_sha, "rows_all": n_all, "races_in_period": len(preds),
            "period": [s, e]}
    return preds, _norm(meta)


def region_pass(region: str, targets: list, stored: dict | None, analyze: bool) -> tuple[dict, dict, dict]:
    """1 地域: 予想 → phase299 の窓 → 対象ごとの件数(→ counts と照合 → 結びの率 → 量)。(地域の記録, 件数, 結果)。"""
    tg = [t for t in targets if t["region"] == region]
    if region == "jra":
        why = gate.jra_guard()
        if why:
            raise SystemExit(f"中央を読まないので止める: {why}")
    preds, pmeta = load_preds(region)
    conn, src, base, skip0, window, prep = experience.read_region(region, "all")
    try:
        pre = None
        if region == "jra":
            col = position.collect(conn, region)
            pre = col["pre"]
            if set(col["base"]) != set(base):
                raise SystemExit("position と experience の base が違う")
            del col
        tc = dict(conn.execute("SELECT race_id, track_condition FROM races"))
        races = ha.load_races(conn, end=cf.PERIOD[region][1])
    finally:
        conn.close()
    if region == "jra":
        mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    else:
        races = [r for r in races if r.surface == "ダート" and r.track != "65"]
        mk = ha.market(races, fit_period=le.NAR_FIT)
    sel, skip_sel = market.select(races, base)
    del races
    gc.collect()
    if skip_sel["出走馬が base と違う"] or skip_sel["base にあり load_races に無い"]:
        raise SystemExit(f"{region}: base と load_races の食い違い {dict(skip_sel)}")
    src_counts = {k: json.loads(p.read_text(encoding="utf-8")) for k, p in SRC_COUNTS.items()}
    frames = {}
    for kind in sorted({t["kind"] for t in tg}):
        names = {n for t in tg if t["kind"] == kind for n in scope_names(t)}
        if kind == "gate":
            scopes = {s_.name: s_ for s_ in gate.make_scopes(region, gate.infos_from_base(base, tc), "all")}
            frames[kind] = build_gate_frame(sel, tc, scopes, names, preds)
        elif kind == "position":
            frames[kind] = build_position_frame(sel, pre, names, preds)
        else:
            frames[kind] = build_exp_frame(region, kind, sel, prep, names, preds)
    del sel, prep, pre, tc
    gc.collect()
    meta = {"source": src, "window": window, "base_races": len(base), "skip_base": dict(skip0), "select": dict(skip_sel),
            "market": mk, "pred": pmeta}
    parts, H_all, sw_all = {}, {}, {}
    for t in tg:
        parts[t["id"]], H_all[t["id"]], sw_all[t["id"]] = target_part(t, frames[t["kind"]], preds, src_counts, window)
    del frames, preds
    gc.collect()
    meta, parts = _norm(meta), _norm(parts)
    if stored is not None:
        sm = {k: v for k, v in stored["regions"][region].items() if k not in SKIP_KEYS}
        if {k: v for k, v in meta.items() if k not in SKIP_KEYS} != sm:
            raise SystemExit(f"{region}: counts と地域の記録(窓・予想の行・市場)が合わない(counts を作り直してから)")
        bad = [tid for tid in parts if parts[tid] != stored["targets"].get(tid)]
        if bad:
            raise SystemExit(f"{region}: counts と件数が合わない {bad}(counts を作り直してから)")
    results = {}
    if analyze:
        orig_guard(parts)
        link_guard(parts)
        for t in tg:
            results[t["id"]] = analyze_target(t, parts[t["id"]], H_all.pop(t["id"]), sw_all.pop(t["id"]))
    return meta, parts, results


# ---- counts と run ---------------------------------------------------------------------------------
def counts(off_hours: bool) -> None:
    g = guards(off_hours)
    data = load_targets()
    out = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "guard": g, "design": DESIGN,
           "periods": PERIOD, "regions": {}, "targets": {}}
    for region in REGION_ORDER:
        meta, parts, _ = region_pass(region, data["targets"], None, analyze=False)
        out["regions"][region] = meta
        out["targets"].update(parts)
        gc.collect()
    out["targets"] = {t["id"]: out["targets"][t["id"]] for t in data["targets"]}  # targets.json の順
    out["n_planned"] = sum(p["n_planned"] for p in out["targets"].values())
    print_counts(out)
    orig_guard(out["targets"])  # 照合が合わなければ書かずに止まる
    link_guard(out["targets"])
    COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=_jd), encoding="utf-8")
    print(f"{COUNTS.name} を書いた。n_planned {out['n_planned']}")


def print_counts(c: dict) -> None:
    for region, m in c["regions"].items():
        w = m["window"]
        print(f"[{region}] 窓 {w['min_date']}〜{w['max_date']} base {m['base_races']} 予想の行(期間の中) {m['pred']['races_in_period']}")
    for tid, p in c["targets"].items():
        o = p.get("orig_299", {})
        print(f"  {tid} {p['scope_299']} / {p['base_299']} 期間 {p['period'][0]}〜{p['period'][1]} "
              f"レース {p['races']} 前後半 {p['races_half']['target']} 頭 {p['horses']['target']} "
              f"結び最小 {p['linked_share_min']} 照合 {o.get('target', {}).get('same')}/{o.get('base', {}).get('same')}/"
              f"{o.get('window_same')} 替わるの母数 {p['swap_races']} n {p['n_planned']}")


def run(off_hours: bool) -> dict:
    if OUT.exists():
        raise SystemExit(f"{OUT.name} があるので止める(1 回だけ)")
    if not COUNTS.exists():
        raise SystemExit(f"{COUNTS.name} が無い(先に counts)")
    stored = json.loads(COUNTS.read_text(encoding="utf-8"))
    g = guards(off_hours)
    data = load_targets()
    res = {"meta": {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "guard": g,
                    "design": DESIGN, "head_line": HEAD_LINE, "periods": PERIOD, "n_boot": N_BOOT, "seed": SEED,
                    "link_min": LINK_MIN, "shrink": SHRINK, "gate_ratio": GATE_RATIO, "decisions": DECISIONS,
                    "counts_commit": stored.get("commit"), "regions": {}},
           "targets": {}}
    for region in REGION_ORDER:
        meta, _, results = region_pass(region, data["targets"], stored, analyze=True)
        res["meta"]["regions"][region] = meta
        res["targets"].update(results)
        gc.collect()
    return finish(res, data["targets"], stored["n_planned"])


def finish(res: dict, targets: list, n_planned: int | None, write: bool = True) -> dict:
    res["targets"] = {t["id"]: res["targets"][t["id"]] for t in targets}
    n = sum(r["n_intervals"] for r in res["targets"].values())
    res["meta"]["n_tried"] = n
    if n_planned is not None and n != n_planned:
        raise SystemExit(f"出した区間の数 {n} が counts の n {n_planned} と合わない")
    text = json.dumps(res, ensure_ascii=False, indent=1, default=_jd)
    md = report(res)  # 書く前に md まで作る(md で落ちても 1 回を使い切らない)
    res["_md"] = md
    if not write:
        return res
    if OUT.exists():
        raise SystemExit(f"{OUT.name} があるので止める(1 回だけ)")
    OUT.write_text(text, encoding="utf-8")
    REPORT.write_text(md, encoding="utf-8")
    print(f"{OUT.name} sha256 {hashlib.sha256(OUT.read_bytes()).hexdigest()[:12]} n {n}")
    return res


# ---- md ---------------------------------------------------------------------------------------------
def f1(v, signed: bool = True) -> str:
    if v is None:
        return "—"
    return f"{v:+.1f}" if signed else f"{v:.1f}"


def f_iv(x: dict) -> str:
    if x["lo"] is None:
        return f"{f1(x['est'])}(区間が出ない)"
    return f"{f1(x['est'])} [{f1(x['lo'])}, {f1(x['hi'])}]"


def f_half(x: dict) -> str:
    return f"{f1(x['half'][0])} / {f1(x['half'][1])}"


def label(r: dict) -> str:
    sc = r["scope_299"].replace("|", " ")
    return f"{TAG[r['region']]} {KIND_JP[r['kind']]} {sc}"


def report(res: dict) -> str:
    m = res["meta"]
    side_names = {"gate": ("外", "内"), "position": ("前", "後ろ"), "exp": ("巧者", "初めて"), "ew": ("関西", "関東")}
    L = ["# phase303 場の特徴を予想はもう拾えているか(数え直し)", "",
         f"**{HEAD_LINE}**", "",
         f"- 設計書: {m['design']}。数える期間: 中央 {m['periods']['jra'][0]}〜{m['periods']['jra'][1]}・"
         f"地方 {m['periods']['nar'][0]}〜{m['periods']['nar'][1]}(経験・東西は phase299 の評価の期間との重なり)。",
         f"- 量はポイント。M = 市場との差(3着内 − 市場の見込み)の A − B、G = 予想との差(3着内 − 予想の 3着内の見込み)の A − B、"
         f"D = 場 − 基準(側ごとの予想との差から基準の同じ側を引いた d の A − B)。量は予想と結べた馬だけ。",
         f"- 区間: 開催日(場 × 日)のブロックのブートストラップ 95%・{m['n_boot']} 回・seed {m['seed']}。"
         f"試した本数 n = {m['n_tried']}(出した区間の数)。",
         f"- 量の候補 = {m['shrink']} × d(側ごと)。「まだ拾えていない」でない対象の量は参考。"
         f"門 = 前半と後半の D が同じ向きで、前半の |D| が後半の |D| の {m['gate_ratio']:.0f} 倍より小さい。",
         "", "## 対象ごと", "",
         "| ID | 範囲 | A − B | カルテ | 市場との差 M | 予想との差 G | 場 − 基準 D | D 前半 / 後半 | 読み方 | 門 | 量の候補 A 側 / B 側 | 替わるレース |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for tid, r in res["targets"].items():
        v = r["values"]
        a, b = side_names[r["kind"]]
        word = r["reading"] + (f"({r['reading_note']})" if r["reading_note"] else "")
        gt = "—" if r["gate"] is None else ("通る" if r["gate"] else "通らない")
        amt = f"{f1(r['a_pt']['A'])} / {f1(r['a_pt']['B'])}" + ("" if r["a_role"] == "候補" else "(参考)")
        sw = "—" if r["swap"] is None else f"{r['swap']['changed']} / {r['swap']['races']}"
        L.append(f"| {tid} | {label(r)} | {a} − {b} | {f1(r['contrast_299'])} | {f_iv(v['M'])} | {f_iv(v['G'])} | "
                 f"{f_iv(v['D'])} | {f_half(v['D'])} | {word} | {gt} | {amt} | {sw} |")
    L += ["", "替わるレース = 範囲の数える期間のレース(予想の行があるもの)のうち、量の候補を足すと 3着内の見込みが一番高い馬が替わる数 / 全レース数。",
          "", "## 側ごと", "",
          "| ID | 側 | 頭数(場 / 基準) | 市場との差 m | 予想との差 g | 基準の g | 場 − 基準 d | d 前半 / 後半 |",
          "|---|---|---|---|---|---|---|---|"]
    for tid, r in res["targets"].items():
        v = r["values"]
        for s, nm_ in zip(("A", "B"), side_names[r["kind"]]):
            L.append(f"| {tid} | {nm_} | {r['heads']['target'][s]} / {r['heads']['base'][s]} | {f_iv(v['m_' + s])} | "
                     f"{f_iv(v['g_' + s])} | {f1(r['base_g'][s])} | {f_iv(v['d_' + s])} | {f_half(v['d_' + s])} |")
    L += ["", "## 件数", "",
          "| ID | phase299 の範囲 / 基準 | 期間 | 前後半の境 | 引き直しで頭数 0 の回(D) |", "|---|---|---|---|---|"]
    for tid, r in res["targets"].items():
        L.append(f"| {tid} | {r['scope_299']} / {r['base_299']} | {r['period'][0]}〜{r['period'][1]} | {r['half_split']} | "
                 f"{r['values']['D']['nan_reps']} |")
    for region, x in m.get("regions", {}).items():
        p = x.get("pred", {})
        L.append(f"- {TAG[region]}: 予想 {p.get('model')}、期間の中の予想の行 {p.get('races_in_period')} レース。"
                 + (f"表示の補正は from {p.get('iso_from')} の版(今のモデルと同じか: {p.get('iso_model_same')})。" if region == "nar" else ""))
    L += ["", "## この道具で決めた細部(設計書に無い所)", ""] + [f"- {x}" for x in m.get("decisions", [])]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) ---------------------------------------------------------------------------
def synth(seed: int, plant: float, caught: bool, drop: float = 0.03, days: int = 400,
          venues: tuple = ("甲", "乙", "丙")) -> tuple[Frame, dict, dict]:
    """作り物: 場 甲 だけ外枠が +plant・内枠が −plant 来る(市場の見込みは知らない)。caught = 予想の見込みにその差が入っている。
    drop の割合の馬は予想と結べない。"""
    rng = np.random.default_rng(seed)
    races, rows, preds = [], [], {}
    d0 = _date(2024, 1, 2)
    for vi, v in enumerate(venues):
        for k in range(days):
            d = (d0 + timedelta(days=2 * k + vi % 2)).isoformat()
            for rr in range(8):
                rid = f"{v}{d}{rr:02d}"
                ri = len(races)
                races.append((rid, v, d, True))
                nums = list(range(1, 13))
                g = gate.gate_groups(nums)
                q = np.full(12, 0.25)
                eff = np.array([(plant if g[n] == 2 else -plant if g[n] == 0 else 0.0) if v == venues[0] else 0.0 for n in nums])
                p = q + eff
                top3 = (rng.random(12) < p).astype(float)
                p3 = p if caught else q
                pw = p3 / 3.0
                keep = rng.random(12) >= drop
                kn = [n for n, kk in zip(nums, keep) if kk]
                preds[rid] = ({n: j for j, n in enumerate(kn)}, p3[keep], pw[keep], np.array(kn, dtype=np.int64))
                for j, n in enumerate(nums):
                    lp = (p3[j], pw[j]) if keep[j] else (NAN, NAN)
                    rows.append((ri, n, g[n], top3[j], q[j], *lp))
    venue = np.array([r[1] for r in races], dtype=object)
    fr = Frame("gate", races, rows, {"甲 全体": venue == venues[0], "全場": np.ones(len(races), dtype=bool)})
    t = {"id": "S1", "region": "nar", "kind": "gate", "venue": venues[0], "surface": None, "dist": None,
         "contrast_299": 5.0, "_names": ("甲 全体", "全場")}
    return fr, preds, t


def _check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"selftest 失敗: {msg}")
    print(f"  ok {msg}")


def selftest() -> None:
    nan = NAN
    print("[読み方の 4 通りと境目]")
    _check(reading((0.03, 0.01, 0.05, 0.02, 0.04), 1) == (R_YET, None), "区間が 0 の上・カルテと同じ・前後半も同じ → まだ拾えていない")
    _check(reading((0.03, 0.0, 0.05, 0.02, 0.04), 1)[0] == R_DONE, "lo がちょうど 0 → もう拾えている(0 を含む)")
    _check(reading((-0.03, -0.05, 0.0, -0.02, -0.04), -1)[0] == R_DONE, "hi がちょうど 0 → もう拾えている")
    _check(reading((0.03, -0.01, 0.05, 0.02, 0.04), 1)[0] == R_DONE, "区間が 0 をまたぐ → もう拾えている")
    _check(reading((0.03, 0.01, 0.05, 0.02, 0.04), -1)[0] == R_OVER, "区間が 0 の上・カルテが負 → 行き過ぎ")
    _check(reading((0.03, 0.01, 0.05, nan, 0.04), 1) == (R_NA, "前半か後半が無い"), "前半が無い → 判定できない")
    _check(reading((0.03, None, None, 0.02, 0.04), 1) == (R_NA, "区間が出ない"), "区間が出ない → 判定できない")
    _check(reading((0.03, 0.01, 0.05, -0.01, 0.04), 1) == (R_NA, NOTE_HALF), "前後半がそろわない → 判定できない(注記)")
    _check(reading((0.03, 0.01, 0.05, 0.0, 0.04), 1) == (R_NA, NOTE_HALF), "前半がちょうど 0 → 同じ向きに数えない")
    print("[夜の守り]")
    night, day = datetime(2026, 11, 17, 23, 0), datetime(2026, 11, 17, 10, 0)  # 火曜
    try:
        guard_check(False, night, 10.0, False)
    except SystemExit:
        print("  ok --off-hours なしは夜に止まる")
    else:
        raise SystemExit("selftest 失敗: --off-hours なしで夜に止まらない")
    _check(guard_check(False, day, 10.0, False)["commit_free_gb"] == 10.0, "--off-hours なしは平日の昼に通る")
    g = guard_check(True, night, 10.0, False)
    _check(g["off_hours"] and g["night"] and g["paddock_stop"] is False, "--off-hours ありは夜でも STOP 無しで通り、有無を記録する")
    try:
        guard_check(True, night, 5.9, True)
    except SystemExit:
        print("  ok --off-hours ありでも確約の残り 6GB 未満は止まる")
    else:
        raise SystemExit("selftest 失敗: 確約の残りが少なくても止まらない")
    print("[門]")
    _check(gate_pass(0.039, 0.01) is True, "前半 3.9 × 後半 → 通る")
    _check(gate_pass(0.04, 0.01) is False, "前半がちょうど 4 倍 → 通らない")
    _check(gate_pass(-0.01, 0.01) is False, "逆向き → 通らない")
    _check(gate_pass(0.01, 0.0) is False, "後半 0 → 通らない")
    _check(gate_pass(nan, 0.01) is None, "前半が無い → 空")
    _check(gate_pass(-0.02, -0.01) is True, "負の向きでも同じ規則")
    h1, h2 = 0.03, 0.01
    _check((abs(h2 - SHRINK * h1) < abs(h2)) == gate_pass(h1, h2), "門 = 前半の量を後半に当てると後半の |D| が小さくなる(3 倍)")
    h1 = 0.05
    _check((abs(h2 - SHRINK * h1) < abs(h2)) == gate_pass(h1, h2), "同じ(5 倍で通らない)")
    print("[替わるレースの数え方]")
    nums = np.array([1, 2, 3])
    sw = [(nums, np.array([0.50, 0.45, 0.20]), np.array([0.30, 0.25, 0.10]), np.array([1, 0, -1]))]
    _check(swap_count(sw, (0.06, -0.02)) == {"changed": 1, "races": 1}, "A 側 +6pt・B 側 −2pt で ◎ が 1 → 2 に替わる")
    _check(swap_count(sw, (0.04, 0.0)) == {"changed": 0, "races": 1}, "+4pt では 0.49 < 0.50 で替わらない")
    sw2 = [(np.array([1, 2]), np.array([0.40, 0.45]), np.array([0.20, 0.30]), np.array([0, -1]))]
    _check(swap_count(sw2, (0.05, 0.0))["changed"] == 0, "3着内が同じ 0.45 → 勝つ見込み(0.2 × 0.45/0.4 = 0.225 < 0.3)で 2 のまま")
    sw3 = [(np.array([1, 2]), np.array([0.40, 0.45]), np.array([0.29, 0.30]), np.array([0, -1]))]
    _check(swap_count(sw3, (0.05, 0.0))["changed"] == 1, "勝つ見込みが同じ割合で 0.326 > 0.3 に動き 1 に替わる")
    sw5 = [(np.array([3, 5]), np.array([0.5, 0.25]), np.array([0.4, 0.2]), np.array([-1, 0]))]
    p3n, pwn = adjust(sw5[0][1], sw5[0][2], sw5[0][3], (0.25, 0.0))
    _check(p3n[1] == 0.5 and pwn[1] == 0.4, "足した後に 3着内・勝つ見込みとも同じ(作り)")
    _check(sw5[0][0][pick(p3n, pwn, sw5[0][0])] == 3, "同じなら馬番の小さい方")
    p3n, pwn = adjust(np.array([0.995, 0.002]), np.array([0.5, 0.001]), np.array([0, 1]), (0.01, -0.05))
    _check(np.isclose(p3n[0], P3_HI) and np.isclose(p3n[1], P3_LO), "0.1%〜99.9% に収める")
    _check(np.isclose(pwn[0], 0.5 * P3_HI / 0.995) and np.isclose(pwn[1], 0.001 * P3_LO / 0.002), "勝つ見込みは 3着内の比で動く")
    p3n, _ = adjust(np.array([0.3, 0.3, 0.3]), np.array([0.1, 0.1, 0.1]), np.array([-1, 0, 1]), (0.02, -0.02))
    _check(np.isclose(p3n[0], 0.3), "中・ほかの群は動かさない")
    print("[量の候補]")
    fr, preds, t = synth(11, 0.06, caught=False)
    part, H, swaps = target_part(t, fr, preds)
    rec = analyze_target(t, part, H, swaps, order=("甲", "乙", "丙"))
    tot, Bt, Bb, ws = cube(H, t, ("甲", "乙", "丙"), want_w=True)
    Q = measures(tot[0, 0], tot[0, 1])
    _check(rec["a_pt"]["A"] == pt(SHRINK * Q["d_A"]) and rec["a_pt"]["B"] == pt(SHRINK * Q["d_B"]), "a = 0.5 × d(側ごと)")
    print("[結びの率で止まる]")
    _check(part["linked_share_min"] >= LINK_MIN, f"3% 落とした作り物は通る(最小 {part['linked_share_min']})")
    link_guard({"S1": part})
    ok90 = {"X": {"linked": {"target": {"全頭": {"linked": 90, "horses": 100}}}}}
    link_guard(ok90)
    print("  ok 9 割ちょうどは通る")
    for bad, why in (({"X": {"linked": {"target": {"全頭": {"linked": 89, "horses": 100}}}}}, "9 割未満"),
                     ({"X": {"linked": {"base": {"A": {"linked": 0, "horses": 0}}}}}, "0 頭")):
        try:
            link_guard(bad)
        except SystemExit:
            print(f"  ok {why}で止まる")
        else:
            raise SystemExit(f"selftest 失敗: {why}で止まらない")
    fr15, preds15, t15 = synth(12, 0.06, caught=False, drop=0.15, days=40)
    p15, _, _ = target_part(t15, fr15, preds15)
    try:
        link_guard({"S": p15})
    except SystemExit:
        print(f"  ok 15% 落とした作り物は止まる(最小 {p15['linked_share_min']})")
    else:
        raise SystemExit("selftest 失敗: 15% 落としても止まらない")
    print("[区間が 1 頭ずつ足した値と合う]")
    vi = {v: i for i, v in enumerate(("甲", "乙", "丙"))}
    for k in (0, 7, 1999):
        St, Sb = np.zeros((2, 4)), np.zeros((2, 4))
        St0, Sb0 = np.zeros((2, 4)), np.zeros((2, 4))
        for j in range(len(H["side"])):
            W, ud = ws[H["venue"][j]]
            w = W[k, np.searchsorted(ud, H["date"][j])]
            val = np.array([1.0, H["top3"][j], H["exp3"][j], H["p3"][j]])
            s = H["side"][j]
            if H["tgt"][j]:
                St[s] += w * val
                St0[s] += val
            if H["base"][j]:
                Sb[s] += w * val
                Sb0[s] += val
        q1, q2 = measures(St, Sb), measures(Bt[k], Bb[k])
        _check(all(np.isclose(q1[x], q2[x]) for x in IV_KEYS), f"引き直し {k} 回目の 9 つの量が 1 頭ずつ足した値と同じ")
    q0 = measures(St0, Sb0)
    _check(all(np.isclose(q0[x], Q[x]) for x in IV_KEYS), "点推定が 1 頭ずつ足した値と同じ")
    _check(len(vi) == 3 and Bt.shape == (N_BOOT, 2, 4), "引き直しは 2,000 回")
    rec2 = analyze_target(t, part, H, swaps, order=("甲", "乙", "丙"))
    _check(rec2["values"] == rec["values"], "seed 固定で同じ区間")
    print("[拾えていない作り物: D が植えた大きさで出る]")
    plant = 0.06
    want_D = 2 * plant * (1 - 1 / 3) * 100  # 基準に場 甲 が 1/3 入るので 4δ/3
    D, M, G = rec["values"]["D"], rec["values"]["M"], rec["values"]["G"]
    print(f"  D {D}  M {M['est']}  G {G['est']}  読み方 {rec['reading']}  門 {rec['gate']}  替わる {rec['swap']}")
    _check(abs(D["est"] - want_D) < 1.5, f"D ≈ 4δ/3 = {want_D:.1f}pt")
    _check(abs(M["est"] - 2 * plant * 100) < 1.5 and abs(G["est"] - 2 * plant * 100) < 1.5, "M・G ≈ 2δ = 12pt")
    _check(rec["reading"] == R_YET and rec["gate"] is True, "まだ拾えていない・門を通る")
    _check(rec["swap"]["changed"] == rec["swap"]["races"] == part["swap_races"]["with_pred"] > 0,
           "見込みが全頭同じなので、外枠に足すと全レースで ◎ が替わる")
    print("[拾えている作り物: D が 0 付近]")
    frc, predc, tc_ = synth(11, 0.06, caught=True)
    pc, Hc, swc = target_part(tc_, frc, predc)
    rc = analyze_target(tc_, pc, Hc, swc, order=("甲", "乙", "丙"))
    print(f"  D {rc['values']['D']}  M {rc['values']['M']['est']}  G {rc['values']['G']['est']}  読み方 {rc['reading']}  替わる {rc['swap']}")
    _check(abs(rc["values"]["D"]["est"]) < 1.5 and abs(rc["values"]["G"]["est"]) < 1.5, "D・G ≈ 0")
    _check(abs(rc["values"]["M"]["est"] - 2 * plant * 100) < 1.5, "市場との差 M は植えた 12pt のまま(市場は知らない)")
    _check(rc["reading"] != R_YET, "まだ拾えていないにならない")
    _check(rc["swap"]["changed"] == 0, "量が小さく ◎ は替わらない")
    print("[md・json の言葉]")
    res = {"meta": {"design": DESIGN, "periods": PERIOD, "n_boot": N_BOOT, "seed": SEED, "shrink": SHRINK,
                    "gate_ratio": GATE_RATIO, "decisions": DECISIONS, "regions": {}},
           "targets": {"S1": rec, "S2": {**rc, "id": "S2"}}}
    out = finish(res, [{"id": "S1"}, {"id": "S2"}], rec["n_intervals"] + rc["n_intervals"], write=False)
    md = out["_md"]
    _check(out["meta"]["n_tried"] == 18, "n = 9 × 2 対象")
    _check("有意" not in md and "確認" not in md.replace("差を確認できない", ""), "md に「有意」「確認」を書かない")
    _check(HEAD_LINE in md, "md の頭の 1 行")
    try:
        finish(res, [{"id": "S1"}, {"id": "S2"}], 17, write=False)
    except SystemExit:
        print("  ok n が counts と合わなければ止まる")
    else:
        raise SystemExit("selftest 失敗: n の食い違いで止まらない")
    print("selftest 通過")


# ---- 入口 -----------------------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description="phase303 場の特徴を予想はもう拾えているか(数え直し)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("counts", "run"):
        p = sub.add_parser(name)
        p.add_argument("--off-hours", action="store_true", help="ユーザーの指示のときだけ(土日と夜の止めを外す。STOP は求めない)")
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "counts":
        counts(a.off_hours)
    else:
        run(a.off_hours)


if __name__ == "__main__":
    main()
