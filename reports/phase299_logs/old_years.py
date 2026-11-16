"""phase299 中央の特徴 33 個を古い年で読み直す(2026-11-16 深夜、記述・α なし。設計書 8 章 v1.4)。

ユーザー(11/16 深夜)「1,2」の 2 =「別の期間でも同じか、古い年で読み直して」(古い年を読む許可あり)。
設計書: reports/phase299_venue_profile_design.md の 2 章・3 章・8 章。8 章の決めは変えない。

8 章の決め(結果を読む前に固定。設計書の写し):
- 対象: 全場版のページの線を通った中央の範囲 33 個(all/old_targets.json。古い年を読む前に karte_page の判定から機械で作って固定)。
- 窓: 2014-06-07〜2019-12-28(keiba_jv_old.db、phase296 と同じ)。2013-06-07〜2014-06-06 は過去走の材料だけ。
  2020 以降・発走前のオッズの DB は読まない。確定のオッズと払戻。半分は 2014-06〜2016 / 2017〜2019。
- 量: 元の道具と同じ定義・同じ市場の見込み(phase37 の固定)で、範囲の量と場 − 基準。群の定義は元の道具の関数を使う。
  タフさの「かかる側」は新しい窓の決め(all/tough.json)をそのまま使い、遅い 1/3 の境は古い窓で出し直す。
  枠・位置・経験の範囲は単勝・複勝の回収率の群の差も出す。
- 読み方(先に固定): 「別の期間でも同じ向き」= 古い窓の区間が 0 をまたがず新しい窓と同じ向き、前後半もそろう/
  「向きは同じ」= 点推定が同じ向き(区間は 0 をまたぐか前後半がそろわない)/「逆向き」= 点推定が逆。場 − 基準は並べるだけ。
- 出力 all/old_years.json・all/old_years.md(md の頭に「古い窓での読み直しで確認ではない・確定の払戻」)。
  読む前に台帳 6 章に用途の行、終わりに結果の行(本体が書く)。確認ではない(古い年も phase163 などで使われた窓)。

元の道具の関数の使い方(群の定義と量の計算は書き直さない。DB を開く読み込みの関数 cf.load・*.load_region・
experience.read_region・meet.open_window は呼ばない = 新しい窓の keiba_jv.db を開かない):
- 枠: gate.infos_from_base・make_scopes(全場版)・scope_counts・make_rows・analyze・gap・interval。
  主 = 外 − 内 の (3着内 − exp3)、場 − 基準 = 同じ振りの中の差(全体 → 中央全場、芝/ダ・コース → 中央全場の同じ芝ダ)。
- 位置: position.positions(過去 5 走の最初のコーナー)・scope_counts・build_rows・analyze の main・main_vs_base。
- 経験: experience.prepare・count_check・ew_readable・build_rows・analyze の「主 巧者 − 初めて」「関西 − 関東」の top3。
- 人気: market.select・make_scopes・scope_counts・make_rows・analyze・qty・interval の群ごとの top3 と場 − 基準。
- タフさ: tough.prepare(遅い 1/3 の境は古い窓のもとで決め直す)・count_table・arrays・boot・summarize の main・vs_base。
  かかる側(sides)は all/tough.json の tough_side.jra をそのまま渡す(tough.tough_sides は呼ばない)。
- 開催の進み: meet.meet_keys(race_id の形を古い DB でも確かめ、合わなければ止まる)・day_groups・count_table・build_rows・
  analyze の 外 − 内(3着内 − exp3)の 最後 − 開幕 と 場 − 基準。
- 期間と前後半の境は、元の道具がモジュールの値を呼ぶたびに読む(gate・market・meet の HALF_START、tough・experience の
  HALF_END、experience の EVAL)。この道具の中でだけ古い窓の値に置き換えて呼び、終われば元に戻す(old_consts。ファイルは変えない)。
  位置は地域の決め(rc)の split と period を古い窓の物にして渡す。

この道具で決めた細部(設計書に無い所。値を見る前に固定。報告で聞く):
1. 読み込み: keiba_jv_old.db を読み取り専用で ATTACH し、race_id の年が 2013〜2019 で日付が 2013-06-07〜2019-12-28 の行だけを
   メモリの DB に写す(class_front.load_jra と同じ形。races・entries・payouts と races_jv の race_id・cond_code・grade_code・holdout)。
   写したら DETACH する。どの DB にも書かない。発走前のオッズの DB(keiba_jv_odds.db など)は開かない。
2. 成績の範囲(以下「古い窓のレース」)= class_front.base_races(写した全体で作る)のうち 2014-06-07 以降。
   過去走(位置・経験・タフさ)・タフさのコースの中央値と遅い 1/3 の境・開催の回の最大の日目のもとは、写した全体(2013-06-07〜)。
   新しい窓は過去走が窓の中だけ(0〜4 年)、古い窓は 1〜6.5 年あるので、巧者/初めての割合・位置の 7 割で除く数は新しい窓と違う。
3. 新しい窓の 100 レースの線(数だけのコース)は対象を選ぶための物なので、古い窓では件数によらず計算する
   (位置は表に出す印 shown を「7 割を満たして使ったレース > 0」にして渡す)。件数は counts と md に出す。
4. 読み方は json の値(小数 2 桁、元の道具と同じ丸め)で判定する。点推定が 0.00 は同じ向きでないので「逆向き」に入れる。
   区間が出ない・前半か後半の点推定が出ないときは「別の期間でも同じ向き」にせず「向きは同じ」まで。点推定が出なければ「計算できない」。
5. 回収率の群の差: 主の量と同じ向き(枠 外 − 内・位置 前 − 後ろ・経験 巧者 − 初めて・東西 関西 − 関東)。東西(京都)も経験の
   道具の対象なので入れる。レースの集合は主の量と同じ(位置は 7 割を満たすレース、経験は古い窓の評価のレース)。
   払戻の作りは market.make_rows と同じ(払戻 ÷ 100、外れは 0、記録の無いレースはその券種の分母からだけ外す)。
   区間は対象ごとに 1 組の重み(開催日を振る、seed = SEED_ROI + 対象の番号)。群ごとの回収率と全馬は点推定と前半・後半だけ。
6. 区間・seed は元の道具の物(gate・market・meet・tough は場ごとの seed、position・experience は地域の seed)。2,000 回。
7. 試した本数 n = 出した区間の数(主・場 − 基準・回収率の差。新しい窓の n とは別)。「別の期間でも同じ向き」の行と、
   0 をまたがない回収率の差に「n 本の中の 1 本」を添える。n は run で数え、counts には上限(n_max)だけを出す(止めない)。
8. 照合(どれも違えば止まる): counts と run で、対象ごとの範囲の名前と量の取り出し方を新しい窓の all/*.json に当て、
   old_targets.json の new_window・new_vs_base(est・lo・hi)と一致するか(new_check)/run で作り直した counts の中身が
   all/old_years_counts.json と同じか(commit・made_at・source は比べない)/元の道具の run と同じ食い違いの守り
   (base と load_races の出走馬、行から数えた範囲の件数、位置の使ったレース、開催の進みの表)。

使い方(本体のフォルダで):
  uv run python reports/phase299_logs/old_years.py counts
      成績を出さない(対象ごとのレース数・群の頭数・古い窓の範囲・除いた数・表の有無・新しい窓との照合)。何度でも。
      → all/old_years_counts.json。古い DB に元の道具が要る表・列が無ければ書かずに止まる。
  uv run python reports/phase299_logs/old_years.py run        1 回だけ → all/old_years.json・all/old_years.md
      (all/old_years.json があれば止まる。counts と件数が合わなければ止まる)
  uv run python reports/phase299_logs/old_years.py selftest   DB を使わない作り物で run と同じ道を通す(標準出力だけ)
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # import する元の道具・class_front・scripts のフォルダに __pycache__ を作らない

import argparse  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from collections import Counter  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from datetime import date as _date, datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import NamedTuple  # noqa: E402

import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))
sys.path.insert(0, str(HERE))  # 元の道具(gate・position・experience・market・tough・meet)

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import TABLES, _COND, _year_bounds, check_window, describe  # noqa: E402

import experience  # noqa: E402
import gate  # noqa: E402
import market  # noqa: E402
import meet  # noqa: E402
import position  # noqa: E402
import tough  # noqa: E402

ALL_DIR = HERE / "all"
OUT, REPORT, COUNTS = ALL_DIR / "old_years.json", ALL_DIR / "old_years.md", ALL_DIR / "old_years_counts.json"
TARGETS = ALL_DIR / "old_targets.json"
TOUGH_JSON = ALL_DIR / "tough.json"
TOOLS = ("gate", "position", "experience", "market", "tough", "meet")
NEW_JSON = {t: ALL_DIR / f"{t}.json" for t in TOOLS}  # 新しい窓の出力(照合に読むだけ)
OLD_DB = ROOT / "keiba_jv_old.db"
LOAD_FROM = "2013-06-07"  # 過去走の材料の始め(成績は集計しない)
EVAL = ("2014-06-07", "2019-12-28")  # 古い窓(成績を集計するレース)
NEVER_FROM = "2020-01-01"  # これ以降の行を読んだら止まる
SPLIT = "2017-01-01"  # 後半の最初の日(前半 = 2014-06〜2016、後半 = 2017〜2019)
FIRST_END = "2016-12-31"  # 前半の終わり(この日を含む)
N_TARGETS, N_BOOT, SEED_ROI = 33, 2000, 2990800
NEED = {**TABLES, "races_jv": "race_id, cond_code, grade_code, holdout"}  # 元の道具が読む表と列(class_front.load_jra と同じ)
DESIGN = "reports/phase299_venue_profile_design.md v1.4 2章・3章・8章"
HEAD_LINE = "古い窓での読み直しで確認ではない・確定の払戻"
R_SAME2, R_SAME, R_REV, R_NA = "別の期間でも同じ向き", "向きは同じ", "逆向き", "計算できない"
READINGS = (R_SAME2, R_SAME, R_REV, R_NA)
NO_DIFF = "差を確認できない"
ROI_GROUPS = {"gate": ("外", "内"), "pos": ("前", "後ろ"), "exp": ("巧者", "初めて"), "ew": ("関西", "関東")}
KINDS = ("win", "place")
KIND_JP = {"win": "単勝", "place": "複勝"}
SKIP_KEYS = ("commit", "made_at", "source")  # run で counts と比べないキー
MEASURE_JP = {"gate": "外枠 − 内枠", "pos": "前に行きそうな馬 − 後ろ", "exp": "巧者 − 初めて", "ew": "関西 − 関東",
              "meet": "最後の 2 日 − 開幕の 2 日 の 外枠 − 内枠"}
DECISIONS = [
    "成績の範囲 = class_front.base_races(写した 2013-06-07〜2019-12-28 の全体で作る)のうち 2014-06-07 以降。"
    "過去走・タフさのコースの中央値と遅い 1/3 の境・開催の回の最大の日目のもとは写した全体",
    "新しい窓の 100 レースの線は使わず、対象は件数によらず計算する(位置は shown を「使ったレース > 0」にして渡す)",
    "読み方は json の値(小数 2 桁)で判定。点推定 0.00 は逆向き、区間か前半・後半が出ないときは「向きは同じ」まで",
    "回収率の群の差は主の量と同じ向き(外 − 内・前 − 後ろ・巧者 − 初めて・関西 − 関東)。東西(京都)も入れる。"
    "レースの集合は主の量と同じ。対象ごとに 1 組の重み(seed = SEED_ROI + 対象の番号)",
    "区間・seed は元の道具の物(期間と前後半の境だけを古い窓の値に置き換えて呼ぶ)",
    "n = 出した区間の数(主・場 − 基準・回収率の差)",
]
NAN = float("nan")


# ---- 部品 ------------------------------------------------------------------------------------
def _jd(o):
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"JSON にできない: {type(o)}")


def _norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=_jd))


def pct(x) -> float | None:
    x = float(x)
    return round(x * 100, 2) if np.isfinite(x) else None


def rel(p: Path) -> str:
    return p.relative_to(HERE).as_posix()


def check_dates(lo: str | None, hi: str | None) -> None:
    """写した日付が LOAD_FROM〜EVAL の終わりの中か。2020 以降が 1 つでもあれば止まる。"""
    if lo is None or hi is None:
        raise SystemExit("写した窓にレースが無い")
    if lo < LOAD_FROM or hi > EVAL[1] or hi >= NEVER_FROM:
        raise SystemExit(f"窓の外の日付を読んだ({lo}〜{hi})")


@contextmanager
def old_consts():
    """元の道具の期間と前後半の境(モジュールの値)を、この中でだけ古い窓の値にする。抜けるとき(例外でも)元に戻す。"""
    saved = (gate.HALF_START, market.HALF_START, meet.HALF_START, tough.HALF_END, experience.HALF_END, experience.EVAL)
    gate.HALF_START = {**gate.HALF_START, "jra": SPLIT}
    market.HALF_START = {**market.HALF_START, "jra": SPLIT}
    meet.HALF_START = SPLIT
    tough.HALF_END = {**tough.HALF_END, "jra": FIRST_END}
    experience.HALF_END = {**experience.HALF_END, "jra": FIRST_END}
    experience.EVAL = {**experience.EVAL, "jra": EVAL}
    try:
        yield
    finally:
        (gate.HALF_START, market.HALF_START, meet.HALF_START, tough.HALF_END, experience.HALF_END, experience.EVAL) = saved


def pos_rc() -> dict:
    """位置の地域の決め(全場版の中央)を古い窓の期間と境にした物。"""
    return {**position.regs("all")["jra"], "split": SPLIT, "period": EVAL}


def eval_base(base_all: dict) -> dict:
    """base_races(写した全体)のうち、成績を集計する古い窓のレース(2014-06-07 以降)。"""
    return {rid: b for rid, b in base_all.items() if EVAL[0] <= b["date"] <= EVAL[1]}


# ---- 対象と照合 --------------------------------------------------------------------------------
def keys_of(t: dict) -> dict:
    """対象 → 元の道具の範囲の名前・基準の名前・量の取り出し方(新しい窓の all/*.json と同じキー)。"""
    tool, m, v, lv, s, d = t["tool"], t["measure"], t["venue"], t["level"], t["surf"], t["dist"]
    bad = SystemExit(f"対象の範囲が読めない: {t}")
    if lv not in (0, 1, 2) or (lv >= 1 and s not in ("芝", "ダート")) or (lv == 2 and not str(d).isdigit()):
        raise bad
    if v not in cf.JRA_NAME.values():
        raise bad
    if tool in ("gate", "market"):
        name = f"中央 {v} 全体" if lv == 0 else (f"中央 {v} {s}" if lv == 1 else f"中央 {v} {s} {d}m")
        k = {"name": name, "base": "中央 全場" if lv == 0 else f"中央 全場 {s}"}
        if tool == "gate" and m == "gate":
            return k
        if tool == "market" and lv < 2 and m.startswith("market:") and m.split(":", 1)[1] in market.GROUPS:
            return {**k, "band": m.split(":", 1)[1]}
        raise bad
    if tool == "position" and m == "pos":
        key = "|".join(["中央", v] + ([s] if lv >= 1 else []) + ([str(d)] if lv == 2 else []))
        return {"name": key, "base": position.base_of(position.REG["jra"], key)}
    if tool == "experience" and lv < 2 and (m == "exp" or (m == "ew" and lv == 0)):
        return {"name": v if lv == 0 else f"{v} {s}", "base": None if m == "ew" else ("中央全場" if lv == 0 else f"中央全場 {s}"),
                "fam": m, "label": experience.FAMILY[m]["cmp"][0][0]}
    if tool == "tough" and lv < 2 and m.startswith("tough:") and m.split(":", 1)[1] in tough.ANGLES:
        return {"name": v if lv == 0 else f"{v}|{s}", "base": "全場" if lv == 0 else f"全場|{s}",
                "angle": m.split(":", 1)[1], "venue": v, "surf": s if lv == 1 else None}
    if tool == "meet" and m == "meet" and lv == 1:
        return {"name": f"{v}|{s}", "base": f"基準|{s}"}
    raise bad


def read_targets() -> tuple[list[dict], str]:
    """all/old_targets.json(コミット済みで固定。変えない)を読み、番号(T01〜)と元の道具のキーを付ける。"""
    raw = TARGETS.read_bytes()
    data = json.loads(raw)
    ts = data.get("targets") or []
    if data.get("n") != N_TARGETS or len(ts) != N_TARGETS:
        raise SystemExit(f"old_targets.json の対象が {N_TARGETS} 個でない(n {data.get('n')}・{len(ts)} 個)")
    out = []
    for i, t in enumerate(ts, 1):
        ne = (t.get("new_window") or {}).get("est")
        if t.get("tool") not in TOOLS or not isinstance(ne, (int, float)) or ne == 0:
            raise SystemExit(f"old_targets.json の {i} 番目が読めない: {t}")
        out.append({**t, "id": f"T{i:02d}", "no": i, "keys": keys_of(t)})
    return out, hashlib.sha256(raw).hexdigest()


def read_sides() -> tuple[dict, str]:
    """新しい窓のかかる側(all/tough.json の tough_side.jra)。tough.side_of が読む形 {場|芝ダ: {"side": ...}}。"""
    raw = TOUGH_JSON.read_bytes()
    sides = json.loads(raw)["tough_side"]["jra"]
    want = {f"{v}|{s}" for v in cf.JRA_NAME.values() for s in tough.SURFS}
    if set(sides) != want or any(x.get("side") not in ("良", "稍重以上", None) for x in sides.values()):
        raise SystemExit("all/tough.json の tough_side.jra が中央 10 場 × 芝ダの形でない")
    return {k: {"side": x["side"]} for k, x in sides.items()}, hashlib.sha256(raw).hexdigest()


def new_ivs(t: dict, data: dict) -> tuple[dict | None, dict | None]:
    """新しい窓の all/*.json から、この道具と同じキーで (範囲の量, 場 − 基準) を取り出す(照合用)。"""
    k, tool = t["keys"], t["tool"]
    if tool == "gate":
        sc = data["gate"]["scopes"].get(k["name"]) or {}
        return sc.get("gap_top3"), sc.get("diff_top3")
    if tool == "position":
        sc = data["position"]["regions"]["jra"]["scopes"].get(k["name"]) or {}
        return sc.get("main"), sc.get("main_vs_base")
    if tool == "experience":
        item = next((x for x in data["experience"]["jra"][k["fam"]] if x.get("scope") == k["name"]), None) or {}
        cmp = ((item.get("cmp") or {}).get(k["label"]) or {}).get("top3")
        vsb = ((item.get("vs_base") or {}).get(k["label"]) or {}).get("top3")
        return cmp, vsb
    if tool == "market":
        g = ((data["market"]["scopes"].get(k["name"]) or {}).get("groups") or {}).get(k["band"]) or {}
        return g.get("top3"), g.get("diff_top3")
    if tool == "tough":
        c = (data["tough"]["scopes"]["jra"].get(k["name"]) or {}).get(k["angle"]) or {}
        return c.get("main"), c.get("vs_base")
    sc = data["meet"]["scopes"].get(k["name"]) or {}
    return (((sc.get("q") or {}).get("gate3") or {}).get(meet.DELTA),
            ((data["meet"].get(meet.DIFF_ALL) or {}).get(k["name"]) or {}).get("gate3"))


def same_iv(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return all(isinstance(a.get(x), (int, float)) and isinstance(b.get(x), (int, float)) and abs(a[x] - b[x]) < 1e-6
               for x in ("est", "lo", "hi"))


def check_new(targets: list[dict]) -> dict:
    """範囲の名前と量の取り出し方が、新しい窓で線を通した値(old_targets.json)を再現するか(決め 8)。"""
    data = {tool: json.loads(NEW_JSON[tool].read_text(encoding="utf-8")) for tool in TOOLS}
    bad = []
    for t in targets:
        m, b = new_ivs(t, data)
        if not same_iv(m, t["new_window"]):
            bad.append(f"{t['id']} 範囲の量 {t['keys']['name']}")
        if not same_iv(b, t["new_vs_base"]):
            bad.append(f"{t['id']} 場 − 基準 {t['keys']['name']}")
    return {"all_same": not bad, "bad": bad, "files": [rel(NEW_JSON[x]) for x in TOOLS]}


def inputs() -> tuple[list[dict], dict, dict]:
    """対象・かかる側・照合(counts・run・selftest で同じ物)。照合が合わなければ止まる。"""
    targets, tsha = read_targets()
    sides, ssha = read_sides()
    chk = check_new(targets)
    if not chk["all_same"]:
        raise SystemExit(f"新しい窓の all/*.json と対象の値が合わない(範囲の名前か量の取り出し方が違う) {chk['bad']}")
    files = {"old_targets": {"path": rel(TARGETS), "sha256": tsha},
             "tough_side": {"path": rel(TOUGH_JSON), "sha256": ssha, "jra": {k: v["side"] for k, v in sides.items()}},
             "new_check": chk}
    return targets, sides, files


def label(t: dict) -> str:
    v, lv, s, d, m = t["venue"], t["level"], t["surf"], t["dist"], t["measure"]
    scope = v + (" 全体" if lv == 0 else f" {s}") + (f" {d}m" if lv == 2 else "")
    if m.startswith("market:"):
        return f"{scope} {m.split(':', 1)[1]}"
    if m.startswith("tough:"):
        return f"{scope} {tough.ANGLE_NAME[m.split(':', 1)[1]]}(かかる − かからない)"
    return f"{scope} {MEASURE_JP[m]}"


# ---- 古い DB の読み込み(ここだけが DB に触る。読み取り専用) ---------------------------------------
class Ctx(NamedTuple):
    """写した窓(2013-06-07〜2019-12-28)から読んだ物。selftest は作り物で同じ形を作る。"""
    window: dict
    source: dict
    base_all: dict  # class_front.base_races(写した全体)
    skip_base: dict
    tc: dict  # race_id → track_condition
    race_rows: list  # (race_id, date, track_code, surface, direction)
    entry_rows: list  # (race_id, horse_id, horse_number, win_odds, passing_order)
    runs: list  # experience.SQL_RUNS の行
    ev_entries: list  # experience.SQL_EVAL の行
    bw: dict  # (race_id, 馬番) → 馬体重
    pas: dict  # (race_id, 馬番) → 通過順
    meet_window: list  # (race_id, date, track_code)
    races: list  # ha.load_races(写した全体)


def table_check(path: Path) -> dict:
    """古い DB に元の道具が要る表・列があるか(表ごとに present と足りない列)。"""
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        out = {}
        for t, cols in NEED.items():
            have = {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
            want = [x.strip() for x in cols.split(",")]
            out[t] = {"present": bool(have), "missing": [x for x in want if x not in have]}
    finally:
        c.close()
    return out


def load_old() -> tuple[sqlite3.Connection, dict]:
    """keiba_jv_old.db の 2013-06-07〜2019-12-28 の行だけをメモリの DB に写す(class_front.load_jra と同じ形)。"""
    if not OLD_DB.exists():
        raise SystemExit(f"{OLD_DB.name} が無い")
    tabs = table_check(OLD_DB)
    bad = {t: x for t, x in tabs.items() if not x["present"] or x["missing"]}
    if bad:
        raise SystemExit(f"{OLD_DB.name} に元の道具が要る表・列が無い {bad}(作り替えずに止める)")
    y0, y1 = _year_bounds(LOAD_FROM, EVAL[1])
    conn = sqlite3.connect(":memory:", uri=True)
    conn.execute(f"ATTACH DATABASE 'file:{OLD_DB.as_posix()}?mode=ro' AS j")
    conn.execute("CREATE TEMP TABLE _win (race_id TEXT PRIMARY KEY)")
    conn.execute(f"INSERT INTO _win SELECT race_id FROM j.races WHERE {_COND}", {"y0": y0, "y1": y1, "s": LOAD_FROM, "e": EVAL[1]})
    for t, cols in TABLES.items():
        conn.execute(f"CREATE TABLE {t} AS SELECT {cols} FROM j.{t} WHERE race_id IN (SELECT race_id FROM _win) ORDER BY rowid")
        conn.execute(f"CREATE INDEX idx_{t} ON {t}(race_id)")
    conn.execute(f"CREATE TABLE races_jv AS SELECT {NEED['races_jv']} FROM j.races_jv WHERE race_id IN (SELECT race_id FROM _win)")
    conn.commit()
    conn.execute("DETACH DATABASE j")
    conn.execute("DROP TABLE _win")
    check_window(conn, LOAD_FROM, EVAL[1], TABLES)
    check_dates(*conn.execute("SELECT min(date), max(date) FROM races").fetchone())
    late = conn.execute("SELECT count(*) FROM races WHERE race_id >= ? OR date >= ?", (NEVER_FROM[:4], NEVER_FROM)).fetchone()[0]
    hold = conn.execute("SELECT count(*) FROM races_jv WHERE holdout != 0").fetchone()[0]
    if late or hold:
        conn.close()
        raise SystemExit(f"写した窓に 2020 以降の行 {late}・取り置きの行 {hold} がある")
    mt = datetime.fromtimestamp(OLD_DB.stat().st_mtime).isoformat(timespec="seconds")
    return conn, {"path": OLD_DB.name, "via": "old_years.load_old(class_front.load_jra と同じ形・読み取り専用)", "mtime": mt,
                  "tables": tabs}


def read_ctx() -> Ctx:
    conn, src = load_old()
    try:
        window = describe(conn, LOAD_FROM, EVAL[1])
        base_all, skip0 = cf.base_races(conn, "jra")
        tc = dict(conn.execute("SELECT race_id, track_condition FROM races"))
        race_rows = conn.execute("SELECT race_id, date, track_code, surface, direction FROM races").fetchall()
        entry_rows = conn.execute("SELECT race_id, horse_id, horse_number, win_odds, passing_order FROM entries").fetchall()
        runs = conn.execute(experience.SQL_RUNS).fetchall()
        ev_entries = conn.execute(experience.SQL_EVAL).fetchall()
        bw = {(rid, int(n)): w for rid, n, w in conn.execute(
            "SELECT race_id, horse_number, body_weight FROM entries WHERE horse_number IS NOT NULL")}
        pas = {(rid, int(n)): p for rid, n, p in conn.execute(
            "SELECT race_id, horse_number, passing_order FROM entries WHERE horse_number IS NOT NULL")}
        meet_window = conn.execute("SELECT race_id, date, track_code FROM races").fetchall()
        races = ha.load_races(conn, end=EVAL[1])
    finally:
        conn.close()
    return Ctx(window, src, base_all, dict(skip0), tc, race_rows, entry_rows, runs, ev_entries, bw, pas, meet_window, races)


# ---- 件数(古い窓のレースの着順・払戻の額・市場の見込みを使わない。counts と run で同じ物) -------------------
def _slot(g: int, a: int, b: int) -> int:
    """元の道具の群 → 0 = 群 A(量の向きの前の群)・1 = 群 B・2 = ほか。"""
    return 0 if g == a else (1 if g == b else 2)


def roi_races(t: dict, aux: dict) -> list[tuple]:
    """回収率を数えるレース [(RaceRec, 日付, {馬番: 0 = A・1 = B・2 = ほか})]。レースの集合と群は主の量と同じ(決め 5)。"""
    k, m = t["keys"], t["measure"]
    out = []
    if m == "gate":
        sc = aux["g_scopes"].get(k["name"])
        if sc is None:
            return out
        for r, b in aux["sel"]:
            if sc.has(b["venue"], b["surface"], b["distance"], gate.cond_class(r.condition)):
                g = gate.gate_groups([x.number for x in r.runners])
                out.append((r, b["date"], {n: _slot(gv, 2, 0) for n, gv in g.items()}))
        return out
    if m == "pos":
        rc, pre = aux["rc"], aux["pre"]
        for r, b in aux["sel"]:
            p = pre[r.race_id]
            if p["used"] and k["name"] in position.scope_keys(rc, b["venue"], b["surface"], b["distance"]):
                out.append((r, b["date"], {n: _slot(gv, 0, 2) for n, gv in p["groups"].items()}))
        return out
    ent = {name: (codes, surfs) for name, codes, surfs, _ in experience.scopes("jra", "all")[k["fam"]]}
    codes, surfs = ent[k["name"]]
    ev, feats = aux["prep"]["ev"], aux["prep"]["feats"]
    fi, (a, bg) = (0, (0, 2)) if m == "exp" else (2, (0, 1))  # 経験: 巧者 0・初めて 2/東西: 関西 0・関東 1
    for r, _ in aux["sel"]:
        e = ev.get(r.race_id)
        if e is None or e["tc"] not in codes or e["surface"] not in surfs:
            continue
        slots = {}
        for x in r.runners:
            f = feats.get((r.race_id, x.horse_id))
            if f is None:
                raise SystemExit(f"{t['id']}: 群の無い馬 {r.race_id} {x.horse_id}")
            slots[int(x.number)] = _slot(f[fi], a, bg)
        out.append((r, e["date"], slots))
    return out


def roi_presence(t: dict, rl: list[tuple]) -> dict:
    """回収率のレース・群の頭数・払戻の記録の有無(額は見ない)。"""
    names = ROI_GROUPS[t["measure"]] + ("ほか",)
    heads, wh, ph = Counter(), Counter(), Counter()
    wr = pr = 0
    for r, _, slots in rl:
        wr += bool(r.has_win_pay)
        pr += bool(r.has_place_pay)
        for x in r.runners:
            s = names[slots[int(x.number)]]
            heads[s] += 1
            wh[s] += bool(r.has_win_pay)
            ph[s] += bool(r.has_place_pay)
    return {"races": len(rl), "blocks": len({d for _, d, _ in rl}), "win_pay_races": wr, "place_pay_races": pr,
            "no_win_pay_races": len(rl) - wr, "no_place_pay_races": len(rl) - pr,
            "heads": {s: heads[s] for s in names}, "win_pay_heads": {s: wh[s] for s in names},
            "place_pay_heads": {s: ph[s] for s in names}}


def side_heads(P, k: dict, sides: dict) -> dict:
    """タフさ: 範囲のレースのかかる側ごとのレース数と、切り口の当たる・相手の頭数(着順を見ない)。"""
    ai = tough.ANGLES.index(k["angle"])
    races, c = Counter(), {g: Counter() for g in tough.GROUPS}
    for m, gs in zip(P.meta, P.groups):
        if not tough.in_scope(m, k["venue"], k["surf"]):
            continue
        sd = tough.SIDES[tough.side_of(m, sides)]
        races[sd] += 1
        for g in gs:
            if g[ai] in (0, 1):
                c[tough.GROUPS[g[ai]]][sd] += 1
    return {"races": {s: races[s] for s in tough.SIDES}, "heads": {g: {s: c[g][s] for s in tough.SIDES} for g in tough.GROUPS}}


def target_counts(t: dict, aux: dict, sides: dict) -> dict:
    """対象 1 つの件数(範囲のレース数・前半/後半・群の頭数・基準のレース数・回収率の払戻の記録)。"""
    k, tool = t["keys"], t["tool"]
    out: dict = {"scope": k["name"], "base_scope": k["base"]}
    if tool == "gate":
        x, b = aux["g_sc"].get(k["name"]), aux["g_sc"][k["base"]]
        out.update({"races": x["races"], "half_races": x["half_races"], "blocks": x["blocks"], "horses": x["horses"]}
                   if x else {"races": 0})
        out["base_races"] = b["races"]
    elif tool == "position":
        x, b = aux["p_sc"].get(k["name"]), aux["p_sc"].get(k["base"]) or {}
        out.update({key: x[key] for key in ("races", "used", "excluded", "前半", "後半", "heads_used", "pos_share")}
                   if x else {"races": 0, "used": 0})
        out.update({"base_races": b.get("races", 0), "base_used": b.get("used", 0)})
    elif tool == "experience":
        sc = aux["chk"]["scopes"]
        x = sc.get(k["name"]) or {}
        out.update({"races": x.get("races", 0), "races_half": x.get("races_half"), "runners": x.get("runners", 0),
                    "groups": x.get("経験" if k["fam"] == "exp" else "東西", {})})
        # 材料の期間(2013-06-07〜2014-06-06)のこの場・同じ芝ダのレース数(件数だけ。札幌は 2013 年に開催が無い)
        code = {v: c for c, v in cf.JRA_NAME.items()}[t["venue"]]
        surfs = ("芝", "ダート") if t["level"] == 0 else (t["surf"],)
        out["material_races_here"] = sum(1 for _, d, tc, s, _ in aux["race_rows"] if tc == code and s in surfs and d < EVAL[0])
        if k["base"]:
            out["base_races"] = (sc.get(k["base"]) or {}).get("races", 0)
        else:
            out["east_west_readable"] = aux["ew_ok"]
    elif tool == "market":
        x, b = aux["m_sc"][k["name"]], aux["m_sc"][k["base"]]
        out.update({key: x[key] for key in ("races", "half_races", "blocks", "horses", "win_pay_races", "place_pay_races",
                                            "no_win_pay_races", "no_place_pay_races")})
        out["base_races"] = b["races"]
    elif tool == "tough":
        x = aux["t_tab"]["scopes"][k["name"]]
        out.update({"races": x["races"], "half": x["half"], "going": x["going"], "with_win_time": x["with_win_time"],
                    "heads_by_going": x["heads"][k["angle"]], "by_side": side_heads(aux["P"], k, sides)})
        out["base_races"] = aux["t_tab"]["scopes"][k["base"]]["races"]
    else:
        tab = aux["k_tab"]
        out.update({"by_day_group": tab["scopes"][k["name"]], "halves": tab["halves"][k["name"]],
                    "races": sum(x["races"] for x in tab["scopes"][k["name"]].values())})
        out["base_by_day_group"] = {g: tab["scopes"][k["base"]][g]["races"] for g in meet.DAY_GROUPS}
    if t["measure"] in ROI_GROUPS:
        out["roi_presence"] = roi_presence(t, roi_races(t, aux))
    return out


def n_max(targets: list[dict]) -> dict:
    main = len(targets)
    base = sum(1 for t in targets if t["keys"]["base"])
    roi = 2 * sum(1 for t in targets if t["measure"] in ROI_GROUPS)
    return {"n": main + base + roi, "主": main, "場 − 基準": base, "回収率の差": roi}


def count_core(ctx: Ctx, targets: list[dict], sides: dict, files: dict) -> tuple[dict, dict]:
    """counts と run で同じ件数の部分(古い窓の今回のレースの着順・払戻の額・市場の見込みを使わない。
    過去走の着順は元の道具と同じく群分けにだけ使う)。aux は run が使う中間の物。"""
    with old_consts():
        base = eval_base(ctx.base_all)
        if not base:
            raise SystemExit("古い窓のレースが 0")
        keys = meet.meet_keys(ctx.meet_window)  # 開催の進み: race_id の形が 1 行でも合わなければ止まる(先に確かめる)
        grp, _ = meet.day_groups(keys)
        sel, skip_sel = market.select(ctx.races, base)
        if skip_sel["出走馬が base と違う"] or skip_sel["base にあり load_races に無い"]:
            raise SystemExit(f"base と load_races の食い違い {dict(skip_sel)}")
        infos = gate.infos_from_base(base, ctx.tc)
        g_scopes = {s.name: s for s in gate.make_scopes("jra", infos, "all")}
        g_sc = gate.scope_counts("jra", list(g_scopes.values()), infos)
        rc = pos_rc()
        pre, past = position.positions(base, ctx.race_rows, ctx.entry_rows, set(rc["codes"]))
        p_sc = position.scope_counts(rc, base, pre)
        prep = experience.prepare("jra", base, ctx.runs, ctx.ev_entries, "all")
        chk = experience.count_check("jra", prep, "all")
        ew_ok = experience.ew_readable(chk, "all")
        m_scopes = {s.name: s for s in market.make_scopes("jra", "all")}
        m_sc = market.scope_counts("jra", list(m_scopes.values()), market.infos_from_sel(sel))
        P = tough.prepare("jra", ctx.races, ctx.races, base, ctx.bw)
        if P.skip["出走馬が base と違う"] or P.skip["base にあり load_races に無い"]:
            raise SystemExit(f"タフさ: load_races と base の食い違い {dict(P.skip)}")
        t_tab = tough.count_table(P, "all")
        k_tab = meet.count_table(base, grp, meet.ALL)
        msum = meet.meet_summary(keys, {rid: d for rid, d, _ in ctx.meet_window}, meet.ALL)
        aux = {"base": base, "sel": sel, "g_scopes": g_scopes, "g_sc": g_sc, "rc": rc, "pre": pre, "p_sc": p_sc,
               "prep": prep, "chk": chk, "ew_ok": ew_ok, "m_scopes": m_scopes, "m_sc": m_sc, "P": P, "t_tab": t_tab,
               "grp": grp, "k_tab": k_tab, "race_rows": ctx.race_rows}
        tparts = {t["id"]: target_counts(t, aux, sides) for t in targets}
    dates = sorted(b["date"] for b in base.values())
    first = sum(1 for d in dates if d < SPLIT)
    part = {"design": DESIGN,
            "periods": {"load_from": LOAD_FROM, "eval": list(EVAL), "split": SPLIT, "first_end": FIRST_END,
                        "never_from": NEVER_FROM},
            "window": ctx.window, "files": files,
            "base": {"loaded": len(ctx.base_all), "eval": len(base), "before_eval": len(ctx.base_all) - len(base),
                     "eval_half": [first, len(base) - first], "eval_dates": [dates[0], dates[-1]],
                     "eval_by_venue": dict(sorted(Counter(b["venue"] for b in base.values()).items())),
                     "skip_base_loaded_window": ctx.skip_base, "select": dict(skip_sel)},
            "position_past": past,
            "experience": {"eval_races": chk["eval_races"], "eval_runners": chk["eval_runners"],
                           "past_runs": dict(prep["past_stats"]), "excluded_eval": prep["excluded_eval"],
                           "east_west_readable": ew_ok},
            "tough": {"pool": P.pool_info, "skip": dict(sorted(P.skip.items())), "analysis_races": len(P.meta)},
            "meet": {"race_id": {"window_races": len(ctx.meet_window), "bad": 0,
                                 "checked": "長さ 12・数字・年 = 日付の年・場 = track_code・回 >= 1・日目 1-12・R 1-12"},
                     "summary": {v: msum[v] for v in ("札幌", "全場")}},
            "targets": tparts, "n_max": n_max(targets)}
    return _norm(part), aux


def counts_diff(part: dict, stored: dict) -> list[str]:
    """作り直した counts の中身と all/old_years_counts.json の違うキー(commit・made_at・source は比べない)。"""
    a = _norm(part)
    b = {k: v for k, v in stored.items() if k not in SKIP_KEYS}
    bad = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    if "targets" in bad:
        bad.remove("targets")
        ta, tb_ = a.get("targets") or {}, b.get("targets") or {}
        bad += [f"targets.{k}" for k in sorted(set(ta) | set(tb_)) if ta.get(k) != tb_.get(k)]
    return bad


# ---- 集計(run だけ。元の道具の関数で量と区間を出す) -----------------------------------------------
def norm_iv(d: dict | None) -> dict | None:
    """元の道具の区間の dict を {est, lo, hi, half, nan_reps} にそろえる(値はポイント・小数 2 桁のまま)。"""
    if not d or d.get("est") is None:
        return None
    if "half" in d:
        h = list(d["half"])
    elif "first" in d:
        h = [d.get("first"), d.get("second")]
    else:
        h = [d.get("前半"), d.get("後半")]
    lo, hi = d.get("lo"), d.get("hi")
    if lo is None or hi is None:
        lo = hi = None
    return {"est": d["est"], "lo": lo, "hi": hi, "half": h, "nan_reps": d.get("nan_reps", d.get("boot_nan"))}


def run_gate(ctx: Ctx, ts: list[dict], aux: dict, res: dict) -> dict:
    rows, skip = gate.make_rows(ctx.races, aux["base"])
    if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
        raise SystemExit(f"枠: load_races と counts の食い違い {dict(skip)}")
    names = sorted({x for t in ts for x in (t["keys"]["name"], t["keys"]["base"]) if x in aux["g_scopes"]})
    scopes = [aux["g_scopes"][n] for n in names]
    if _norm(gate.scope_counts("jra", scopes, gate.infos_from_rows(rows))) != _norm({n: aux["g_sc"][n] for n in names}):
        raise SystemExit("枠: 行から数えた範囲の件数が counts と合わない")
    tot, acc, seeds = gate.analyze("jra", rows, scopes)

    def three(n: str):
        return gate.gap(tot[n][0], "top3"), gate.gap(tot[n][1:], "top3"), gate.gap(acc[n], "top3")

    for t in ts:
        k = t["keys"]
        if k["name"] not in tot:
            res[t["id"]].update(old=None, old_vs_base=None)
            continue
        e, h, r = three(k["name"])
        be, bh, br = three(k["base"])
        res[t["id"]]["old"] = norm_iv(gate.interval(e, h, r, gate.WORDS["gap_top3"])) if np.isfinite(e) else None
        res[t["id"]]["old_vs_base"] = (norm_iv(gate.interval(e - be, h - bh, r - br, gate.WORDS["diff"]))
                                       if np.isfinite(e - be) else None)
    return {"seeds": seeds, "horse_rows": len(rows), "skip_run": dict(skip)}


def run_position(ctx: Ctx, ts: list[dict], aux: dict, res: dict) -> dict:
    rc, p_sc = aux["rc"], aux["p_sc"]
    rows, skip = position.build_rows(aux["base"], aux["pre"], ctx.races, ctx.pas)
    if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
        raise SystemExit(f"位置: load_races と counts の食い違い {dict(skip)}")
    if skip["使ったレース"] != p_sc[f"{rc['tag']}|全場"]["used"]:
        raise SystemExit(f"位置: 使ったレースの数が counts と違う {dict(skip)}")
    keys = {x for t in ts for x in (t["keys"]["name"], t["keys"]["base"])}
    scnt = {k: {**p_sc[k], "shown": p_sc[k]["used"] > 0} for k in keys if k in p_sc}  # 決め 3(100 レースの線を使わない)
    out = position.analyze(rc, rows, scnt, position.SEED["jra"])
    for t in ts:
        r = out.get(t["keys"]["name"]) or {}
        res[t["id"]].update(old=norm_iv(r.get("main")), old_vs_base=norm_iv(r.get("main_vs_base")))
    return {"seed": position.SEED["jra"], "horse_rows": len(rows), "skip_run": dict(skip)}


def run_experience(ctx: Ctx, ts: list[dict], aux: dict, res: dict) -> dict:
    rows = experience.build_rows("jra", ctx.races, aux["prep"])
    seed = experience.region_seed("jra")
    out = experience.analyze("jra", rows, aux["ew_ok"], seed, "all")
    for t in ts:
        k = t["keys"]
        item = next((x for x in out[k["fam"]] if x["scope"] == k["name"]), None) or {}
        cmp = (item.get("cmp") or {}).get(k["label"]) or {}
        vsb = (item.get("vs_base") or {}).get(k["label"]) or {}
        res[t["id"]].update(old=norm_iv(cmp.get("top3")), old_vs_base=norm_iv(vsb.get("top3")) if k["base"] else None)
    return {"seed": seed, "horse_rows": len(rows), "east_west_readable": aux["ew_ok"]}


def run_market(ts: list[dict], aux: dict, res: dict) -> dict:
    rows = market.make_rows(aux["sel"])
    names = sorted({x for t in ts for x in (t["keys"]["name"], t["keys"]["base"])})
    scopes = [aux["m_scopes"][n] for n in names]
    if _norm(market.scope_counts("jra", scopes, market.infos_from_rows(rows))) != _norm({n: aux["m_sc"][n] for n in names}):
        raise SystemExit("人気: 行から数えた範囲の件数が counts と合わない")
    tot, acc, seeds = market.analyze("jra", rows, scopes)
    for t in ts:
        k = t["keys"]
        gi = market.GROUPS.index(k["band"])

        def three(n: str):
            return (market.qty(tot[n][0], "top3")[gi], market.qty(tot[n][1:], "top3")[:, gi],
                    market.qty(acc[n], "top3")[:, gi])

        e, h, r = three(k["name"])
        be, bh, br = three(k["base"])
        res[t["id"]]["old"] = norm_iv(market.interval(e, h, r, market.WORDS["top3"])) if np.isfinite(e) else None
        res[t["id"]]["old_vs_base"] = (norm_iv(market.interval(e - be, h - bh, r - br, market.WORDS["diff_top3"]))
                                       if np.isfinite(e - be) else None)
    return {"seeds": seeds, "horse_rows": len(rows)}


def run_tough(ts: list[dict], aux: dict, sides: dict, res: dict) -> dict:
    P = aux["P"]
    arrs = tough.arrays(P, sides)
    seeds = {v: tough.seed_of("jra", v) for v in arrs}
    boots = {v: tough.boot(X, seeds[v]) for v, (_, X) in arrs.items()}
    out = tough.summarize("jra", P, arrs, boots, sides, "all")
    for t in ts:
        c = (out.get(t["keys"]["name"]) or {}).get(t["keys"]["angle"]) or {}
        res[t["id"]].update(old=norm_iv(c.get("main")), old_vs_base=norm_iv(c.get("vs_base")))
    return {"seeds": seeds}


def run_meet(ctx: Ctx, ts: list[dict], aux: dict, res: dict) -> dict:
    rows, skip = meet.build_rows(ctx.races, aux["base"], ctx.pas, aux["grp"], meet.ALL)
    if skip["出走馬が counts と違う"] or skip["counts にあり load_races に無い"]:
        raise SystemExit(f"開催の進み: load_races と counts の食い違い {dict(skip)}")
    if meet.rows_table(rows, meet.ALL) != aux["k_tab"]:
        raise SystemExit("開催の進み: 1 頭 1 行の表が counts の表と合わない")
    core, _ = meet.analyze(rows, aux["k_tab"], meet.ALL)
    for t in ts:
        k = t["keys"]
        q = core["scopes"][k["name"]]["q"]["gate3"][meet.DELTA]
        d = core[meet.DIFF_ALL][k["name"]]["gate3"]
        res[t["id"]].update(old=norm_iv(q), old_vs_base=norm_iv(d))
    return {"seeds": core["seeds"], "blocks": core["blocks"], "horse_rows": len(rows), "skip_run": dict(skip)}


# ---- 回収率の群の差(決め 5) --------------------------------------------------------------------
def roi_cube(rl: list[tuple]) -> tuple[list[str], np.ndarray]:
    """[(RaceRec, 日付, slots)] → (開催日の並び, X [開催日, 群 3, (頭数・単勝の記録・単勝の払戻 ÷ 100・複勝の記録・複勝の払戻 ÷ 100)])。"""
    dates = sorted({d for _, d, _ in rl})
    di = {d: i for i, d in enumerate(dates)}
    X = np.zeros((len(dates), 3, 5))
    for r, d, slots in rl:
        wc, pc = (1.0 if r.has_win_pay else 0.0), (1.0 if r.has_place_pay else 0.0)
        for x in r.runners:
            num = int(x.number)
            X[di[d], slots[num]] += (1.0, wc, (r.win_pay.get(num, 0) or 0) / 100.0 * wc,
                                     pc, (r.place_pay.get(num, 0) or 0) / 100.0 * pc)
    return dates, X


def roi_of(S: np.ndarray, slot: int | None, kind: str) -> np.ndarray:
    """S [..., 群 3, 5] → 回収率(割合)。slot None = 全馬。分母 0 は nan。"""
    ci, ri = (1, 2) if kind == "win" else (3, 4)
    T = S.sum(axis=-2) if slot is None else S[..., slot, :]
    num, den = T[..., ri], T[..., ci]
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)


def roi_interval(est, halves, reps: np.ndarray, words: tuple[str, str]) -> dict:
    """差の点推定・95% 区間(有限の回だけのパーセンタイル)・前半 / 後半(%・ポイント)。"""
    reps = np.asarray(reps, dtype=float)
    ok = np.isfinite(reps)
    lo, hi = (float(v) for v in np.percentile(reps[ok], [2.5, 97.5])) if ok.any() else (NAN, NAN)
    rec = {"est": pct(est), "lo": pct(lo), "hi": pct(hi), "half": [pct(v) for v in halves], "nan_reps": int((~ok).sum())}
    if rec["lo"] is None or rec["hi"] is None:
        rec["lo"] = rec["hi"] = None
        rec["word"] = R_NA
    else:
        rec["word"] = words[0] if rec["lo"] > 0 else (words[1] if rec["hi"] < 0 else NO_DIFF)
    return rec


def roi_analyze(t: dict, rl: list[tuple]) -> dict | None:
    """対象 1 つの単勝・複勝の回収率の 群 A − 群 B(区間・前半 / 後半)と、群ごと・全馬の回収率(点推定と前半 / 後半)。"""
    if not rl:
        return None
    a, b = ROI_GROUPS[t["measure"]]
    dates, X = roi_cube(rl)
    nb = len(dates)
    seed = SEED_ROI + t["no"]
    W = np.random.default_rng(seed).multinomial(nb, np.full(nb, 1.0 / nb), size=N_BOOT).astype(float)
    B = (W @ X.reshape(nb, -1)).reshape((N_BOOT,) + X.shape[1:])
    half = np.array([0 if d < SPLIT else 1 for d in dates], dtype=np.int64)
    T, H = X.sum(axis=0), np.stack([X[half == h].sum(axis=0) for h in (0, 1)])
    out: dict = {"groups": [a, b], "seed": seed, "blocks": nb,
                 "heads": {name: {"horses": int(round(T[s, 0])), "win_horses": int(round(T[s, 1])),
                                  "place_horses": int(round(T[s, 3]))} for s, name in ((0, a), (1, b))}}
    for kind in KINDS:
        e = roi_of(T, 0, kind) - roi_of(T, 1, kind)
        h = roi_of(H, 0, kind) - roi_of(H, 1, kind)
        r = roi_of(B, 0, kind) - roi_of(B, 1, kind)
        lv = {name: {"est": pct(roi_of(T, s, kind)), "half": [pct(v) for v in roi_of(H, s, kind)]}
              for s, name in ((0, a), (1, b), (None, "全馬"))}
        out[kind] = {"diff": roi_interval(e, h, r, (f"{a}の方が高い", f"{a}の方が低い")) if np.isfinite(e) else None,
                     "levels": lv}
    return out


def run_roi(ts: list[dict], aux: dict, res: dict) -> dict:
    for t in ts:
        res[t["id"]]["roi"] = roi_analyze(t, roi_races(t, aux))
    return {"seed_roi": SEED_ROI, "seeds": {t["id"]: SEED_ROI + t["no"] for t in ts}}


# ---- 読み方(8 章) -----------------------------------------------------------------------------
def reading(new_est: float, old: dict | None) -> str:
    """古い窓の範囲の量を、新しい窓の向きと比べて 4 通りに読む(json の値で。決め 4)。"""
    if old is None or old.get("est") is None:
        return R_NA
    s = 1.0 if new_est > 0 else -1.0
    if old["est"] * s <= 0:
        return R_REV
    lo, hi = old.get("lo"), old.get("hi")
    strong = lo is not None and hi is not None and (lo > 0 if s > 0 else hi < 0)
    halves = old.get("half") or [None, None]
    both = len(halves) == 2 and all(h is not None and h * s > 0 for h in halves)
    return R_SAME2 if (strong and both) else R_SAME


def count_n(recs: list[dict]) -> dict:
    """出した区間の数(lo のある物)。"""
    def has(x):
        return bool(x) and x.get("lo") is not None
    main = sum(1 for x in recs if has(x["old"]))
    base = sum(1 for x in recs if has(x["old_vs_base"]))
    roi = sum(1 for x in recs if x["roi"] for k in KINDS if has(x["roi"][k]["diff"]))
    return {"n": main + base + roi, "主": main, "場 − 基準": base, "回収率の差": roi}


def run_core(ctx: Ctx, targets: list[dict], sides: dict, files: dict, stored: dict, meta: dict) -> tuple[dict, str, str]:
    """counts の作り直しと突き合わせ → 6 つの道具の量と区間 → 回収率の差 → 読み方 → json と md の文字列(書かない)。
    run と selftest で同じ物。ctx.races には市場の見込み(exp3・expw)が付いていること。"""
    part, aux = count_core(ctx, targets, sides, files)
    diff = counts_diff(part, stored)
    if diff:
        raise SystemExit(f"all/old_years_counts.json と合わない {diff}(counts を作り直してから)")
    res = {t["id"]: {} for t in targets}
    by = {tool: [t for t in targets if t["tool"] == tool] for tool in TOOLS}
    tools: dict = {}
    with old_consts():
        tools["market_clipped_races"] = market.check_market("jra", aux["sel"])  # 見込みが付いていなければ止まる
        tools["gate"] = run_gate(ctx, by["gate"], aux, res)
        gc.collect()
        tools["position"] = run_position(ctx, by["position"], aux, res)
        gc.collect()
        tools["experience"] = run_experience(ctx, by["experience"], aux, res)
        gc.collect()
        tools["market"] = run_market(by["market"], aux, res)
        gc.collect()
        tools["tough"] = run_tough(by["tough"], aux, sides, res)
        gc.collect()
        tools["meet"] = run_meet(ctx, by["meet"], aux, res)
        gc.collect()
        tools["roi"] = run_roi([t for t in targets if t["measure"] in ROI_GROUPS], aux, res)
    recs = []
    for t in targets:
        r = res[t["id"]]
        old = r.get("old")
        recs.append({"id": t["id"], "tool": t["tool"], "measure": t["measure"], "venue": t["venue"], "level": t["level"],
                     "surf": t["surf"], "dist": t["dist"], "label": label(t), "keys": t["keys"],
                     "new": t["new_window"], "new_vs_base": t["new_vs_base"], "old": old, "old_vs_base": r.get("old_vs_base"),
                     "reading": reading(t["new_window"]["est"], old), "roi": r.get("roi"),
                     "counts": part["targets"][t["id"]]})
    n = count_n(recs)
    out = {"meta": {**meta, "design": DESIGN, "head_line": HEAD_LINE,
                    "periods": part["periods"], "window": part["window"], "files": part["files"], "base": part["base"],
                    "n_boot": N_BOOT, "seed_roi": SEED_ROI, "decisions": DECISIONS, "tools": tools,
                    "n_tried": n["n"], "n_main": n["主"], "n_base": n["場 − 基準"], "n_roi": n["回収率の差"],
                    "n_max": part["n_max"], "readings": {x: sum(1 for r in recs if r["reading"] == x) for x in READINGS}},
           "targets": recs}
    text = json.dumps(out, ensure_ascii=False, indent=1, allow_nan=False, default=_jd)
    return out, text, report(out)


# ---- counts と run -----------------------------------------------------------------------------
def print_counts(p: dict) -> None:
    w, b = p["window"], p["base"]
    print(f"窓 {w.get('min_date')}〜{w.get('max_date')} 行 {w.get('rows')} sha {str(w.get('race_id_sha256'))[:12]}")
    print(f"base_races 写した全体 {b['loaded']}・古い窓 {b['eval']}(前半 {b['eval_half'][0]}・後半 {b['eval_half'][1]})"
          f"・材料だけ {b['before_eval']}・除いた(写した全体) {b['skip_base_loaded_window']}・突き合わせ {b['select']}")
    print(f"場ごとの古い窓のレース {b['eval_by_venue']}")
    print(f"新しい窓との照合 {p['files']['new_check']['all_same']}・old_targets sha {p['files']['old_targets']['sha256'][:12]}"
          f"・tough.json sha {p['files']['tough_side']['sha256'][:12]}")
    print(f"位置の過去走 {p['position_past']}")
    print(f"経験 {p['experience']['eval_races']} レース・過去走 {p['experience']['past_runs']}・東西を数えられるか "
          f"{p['experience']['east_west_readable']}")
    print(f"タフさ 過去走のもと {p['tough']['pool']}・除いた数 {p['tough']['skip']}")
    print(f"開催の進み race_id {p['meet']['race_id']['window_races']} 行は形どおり・札幌 {p['meet']['summary']['札幌']}")
    for tid, c in p["targets"].items():
        extra = {k: c[k] for k in ("half_races", "races_half", "half", "halves", "used", "excluded", "material_races_here")
                 if k in c}
        print(f"  {tid} {c['scope']}: レース {c.get('races')} {extra} 基準 {c['base_scope']}")
        for k in ("horses", "heads_used", "groups", "by_side", "by_day_group"):
            if k in c:
                print(f"      {k} {c[k]}")
        if "roi_presence" in c:
            q = c["roi_presence"]
            print(f"      回収率: レース {q['races']}(単勝の記録の無い {q['no_win_pay_races']}・複勝 {q['no_place_pay_races']})"
                  f" 頭 {q['heads']}")
    print(f"n_max {p['n_max']}")


def counts() -> int:
    targets, sides, files = inputs()
    ctx = read_ctx()
    part, _ = count_core(ctx, targets, sides, files)
    rec = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "source": ctx.source, **part}
    COUNTS.write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=_jd), encoding="utf-8")
    print_counts(rec)
    print(f"→ {rel(COUNTS)} を書いた")
    return 0


def run() -> dict:
    if OUT.exists():
        raise SystemExit(f"{rel(OUT)} があるので止める(1 回だけ)")
    if not COUNTS.exists():
        raise SystemExit(f"{rel(COUNTS)} が無い(先に counts)")
    stored = json.loads(COUNTS.read_text(encoding="utf-8"))
    targets, sides, files = inputs()
    ctx = read_ctx()
    mk = ha.market(ctx.races, fixed=tb._market(tb.P37_MARKET, "market"))  # 新しい窓と同じ phase37 の固定(確定オッズ)
    meta = {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "source": ctx.source,
            "counts_commit": stored.get("commit"), "market": mk}
    res, text, md = run_core(ctx, targets, sides, files, stored, meta)
    if OUT.exists():
        raise SystemExit(f"{rel(OUT)} があるので止める(1 回だけ)")
    OUT.write_text(text, encoding="utf-8")
    REPORT.write_text(md, encoding="utf-8")
    m = res["meta"]
    print(f"{rel(OUT)} sha256 {hashlib.sha256(OUT.read_bytes()).hexdigest()[:12]} n {m['n_tried']} 読み方 {m['readings']}")
    return res


# ---- 報告の表 ----------------------------------------------------------------------------------
def f2(v, signed: bool = True) -> str:
    if v is None:
        return "—"
    return f"{v:+.2f}" if signed else f"{v:.2f}"


def f1(v, signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v:+.1f}" if signed else f"{v:.1f}"


def f_iv(x: dict | None) -> str:
    if not x or x.get("est") is None:
        return R_NA
    if x.get("lo") is None or x.get("hi") is None:
        return f"{f2(x['est'])}(区間なし)"
    return f"{f2(x['est'])} [{f2(x['lo'])}, {f2(x['hi'])}]"


def f_half(x: dict | None) -> str:
    if not x or not x.get("half"):
        return "—"
    return " / ".join(f2(v) for v in x["half"])


def f_read(x: dict, n: int) -> str:
    return f"{x['reading']}・{n} 本の中の 1 本" if x["reading"] == R_SAME2 else x["reading"]


def f_races(x: dict) -> str:
    c, tool = x["counts"], x["tool"]
    if tool == "position":
        return f"{c.get('used', 0):,}(窓 {c.get('races', 0):,})"
    if tool == "tough":
        s = c["by_side"]["races"]
        return f"{c['races']:,}(かかる {s['かかる']:,}・かからない {s['かからない']:,})"
    if tool == "meet":
        g = c["by_day_group"]
        return f"開幕 {g['開幕']['races']:,}・最後 {g['最後']['races']:,}"
    return f"{c.get('races', 0):,}"


def f_halfraces(x: dict) -> str:
    c, tool = x["counts"], x["tool"]
    if tool == "position":
        return f"{c['前半']['used']:,} / {c['後半']['used']:,}" if "前半" in c else "—"
    if tool == "experience":
        h = c.get("races_half")
    elif tool in ("tough", "meet"):
        h = c.get("half") or c.get("halves") or {}
        h = [h.get("前半", 0), h.get("後半", 0)]
    else:
        h = c.get("half_races")
    return f"{h[0]:,} / {h[1]:,}" if h else "—"


def f_heads(x: dict) -> str:
    c, tool = x["counts"], x["tool"]
    if tool == "gate":
        h = c.get("horses") or {}
        return "・".join(f"{g} {h.get(g, 0):,}" for g in gate.GROUPS)
    if tool == "position":
        h = c.get("heads_used") or {}
        return "・".join(f"{name} {h.get(key, 0):,}" for key, name in
                        (("front", "前"), ("mid", "中"), ("back", "後ろ"), ("unknown", "位置なし")))
    if tool == "experience":
        return "・".join(f"{g} {v:,}" for g, v in (c.get("groups") or {}).items()) or "—"
    if tool == "market":
        band = x["keys"]["band"]
        return f"{band} {c['horses'][band]:,}"
    if tool == "tough":
        h = c["by_side"]["heads"]
        return "・".join(f"{g}・{s} {h[g][s]:,}" for g in tough.GROUPS for s in ("かかる", "かからない"))
    g = c["by_day_group"]
    return "・".join(f"{d} 内 {g[d]['内']:,} 外 {g[d]['外']:,}" for d in ("開幕", "最後"))


def f_roi_diff(x: dict | None, n: int) -> str:
    if not x:
        return R_NA
    s = f"{f1(x['est'], True)} [{f1(x['lo'], True)}, {f1(x['hi'], True)}]" if x.get("lo") is not None else f1(x["est"], True)
    w = x.get("word")
    if w and w not in (NO_DIFF, R_NA):
        w = f"{w}・{n} 本の中の 1 本"
    return f"{s} {w}" if w else s


def f_levels(lv: dict) -> str:
    return " / ".join(f1(v["est"]) for v in lv.values())


def report(res: dict) -> str:
    m, ts = res["meta"], res["targets"]
    n = m["n_tried"]
    before = (_date.fromisoformat(EVAL[0]) - timedelta(days=1)).isoformat()
    L = ["# phase299 中央の特徴 33 個を古い年(2014〜2019)で読み直す(設計書 8 章)", "", HEAD_LINE, "",
         f"- 古い窓: {EVAL[0]}〜{EVAL[1]}(keiba_jv_old.db)。{LOAD_FROM}〜{before} は過去走の材料だけ。"
         "2020 以降の行・発走前のオッズの DB は読んでいない。",
         "- 新しい窓: 中央 2021〜2024(経験は 2022〜2024)。量・群・市場の見込み(phase37 の固定)は新しい窓と同じ定義。"
         "タフさの「かかる側」は新しい窓の決めのまま、遅い 1/3 の境は古い窓で出し直した。",
         "- 量はポイント(3着内 − 市場の見込み。開催の進みは 最後 − 開幕 の変わり幅)。[ ] は開催日で振った 95% 区間(2,000 回)。"
         "前半 / 後半 = 2014-06〜2016 / 2017〜2019 の点推定。",
         f"- 読み方: {R_SAME2} = 古い窓の区間が 0 をまたがず新しい窓と同じ向きで、前半・後半も同じ向き/{R_SAME} = 点推定が"
         f"同じ向き(区間が 0 をまたぐか、前半・後半がそろわない)/{R_REV} = 点推定が逆/{R_NA} = 古い窓で値が出ない。",
         "- 古い年も phase163 などで使った窓なので、確かめではない。場 − 基準は並べるだけ。"
         "回収率は確定の払戻で、発走前のオッズではない。お金の判断(R4)には使わない。",
         f"- 出した区間は {n} 本(主 {m['n_main']}・場 − 基準 {m['n_base']}・回収率の差 {m['n_roi']})。",
         "- 読み方の数: " + "・".join(f"{r} {m['readings'][r]}" for r in READINGS) + "。"]
    thin = [x for x in ts if x["measure"] == "exp" and x["counts"].get("material_races_here") == 0]
    if thin:
        L.append(f"- 材料の期間({LOAD_FROM}〜{before})にこの場・同じ芝ダのレースが 0 の対象: "
                 + "・".join(f"{x['id']}({x['venue']})" for x in thin)
                 + "。古い窓の最初の開催では、その開催の中で走った分しかこの場の経験(巧者・経験だけ)に入らない。")
    L += ["",
         "## 範囲の量", "",
         "| 対象 | 新しい窓 [95%] | 古い窓 [95%] | 古い窓 前半 / 後半 | 読み方 | 古い窓のレース |",
         "|---|---|---|---|---|---|"]
    for x in ts:
        L.append(f"| {x['id']} {x['label']} | {f_iv(x['new'])} | {f_iv(x['old'])} | {f_half(x['old'])} | {f_read(x, n)} | "
                 f"{f_races(x)} |")
    L += ["", "## 場 − 基準(並べるだけ)", "",
          "基準は、場の全体 → 中央全場、芝/ダ・コース → 中央全場の同じ芝ダ(開催の進みは中央全場のダートの 最後 − 開幕)。"
          "東西(関西 − 関東)は基準なし。", "",
          "| 対象 | 新しい窓 [95%] | 古い窓 [95%] | 古い窓 前半 / 後半 |", "|---|---|---|---|"]
    for x in ts:
        if not x["keys"]["base"]:
            continue
        L.append(f"| {x['id']} {x['label']} | {f_iv(x['new_vs_base'])} | {f_iv(x['old_vs_base'])} | {f_half(x['old_vs_base'])} |")
    L += ["", "## 回収率の群の差(枠・位置・経験、古い窓)", "",
          "100 円ずつ買ったときの払戻の平均(%)の 群 A − 群 B(ポイント)。群の向きは範囲の量と同じ。払戻の記録の無いレースは"
          "その券種の分母から外した。群ごとの回収率は A / B / 全馬 の点推定。", "",
          "| 対象 | 群 A / B | 単勝 差 [95%] | 前半 / 後半 | 複勝 差 [95%] | 前半 / 後半 | 単勝 A / B / 全馬 | 複勝 A / B / 全馬 |",
          "|---|---|---|---|---|---|---|---|"]
    for x in ts:
        r = x["roi"]
        if x["measure"] not in ROI_GROUPS:
            continue
        if not r:
            L.append(f"| {x['id']} {x['label']} | {' / '.join(ROI_GROUPS[x['measure']])} | {R_NA} | | | | | |")
            continue
        w, p = r["win"], r["place"]
        L.append(f"| {x['id']} {x['label']} | {' / '.join(r['groups'])} | {f_roi_diff(w['diff'], n)} | "
                 f"{' / '.join(f1(v, True) for v in (w['diff'] or {}).get('half', [None, None]))} | {f_roi_diff(p['diff'], n)} | "
                 f"{' / '.join(f1(v, True) for v in (p['diff'] or {}).get('half', [None, None]))} | "
                 f"{f_levels(w['levels'])} | {f_levels(p['levels'])} |")
    L += ["", "## 件数(古い窓)", "",
          "位置のレースは 7 割を満たして使ったレース(窓 = 範囲の全部)。タフさはかかる側ごと、開催の進みは開幕・最後の 2 日の群。", "",
          "| 対象 | レース | 前半 / 後半 | 群の頭数 | 基準の範囲 |", "|---|---|---|---|---|"]
    for x in ts:
        bname = (x["keys"]["base"] or "—").replace("|", " ")  # 位置・タフさ・開催の進みの名前の縦棒は表の列を崩すので空白に
        L.append(f"| {x['id']} {x['label']} | {f_races(x)} | {f_halfraces(x)} | {f_heads(x)} | {bname} |")
    b = m["base"]
    L += ["", "## 窓と決めた細部", "",
          f"- 古い窓のレース {b['eval']:,}(前半 {b['eval_half'][0]:,}・後半 {b['eval_half'][1]:,})。"
          f"写した全体の base_races {b['loaded']:,} のうち {b['before_eval']:,} は過去走の材料だけ。",
          f"- 新しい窓との照合(範囲の名前と量の取り出し方で、新しい窓の値を再現する): {m['files']['new_check']['all_same']}。"]
    L += [f"- {d}。" for d in DECISIONS]
    return "\n".join(L) + "\n"


# ---- selftest(DB を使わない) -------------------------------------------------------------------
FAKE_PROGRAM = (("芝", 1400), ("芝", 1600), ("芝", 1800), ("ダート", 1200), ("ダート", 1400), ("ダート", 1700))
FAKE_CONDS = ("良",) * 7 + ("稍重", "重", "不良")


def _meet_days(y: int, month: int) -> list[str]:
    d = _date(y, month, 1)
    while d.weekday() != 5:
        d += timedelta(days=1)
    return [(d + timedelta(days=7 * w + k)).isoformat() for w in range(4) for k in (0, 1)]


def fake_ctx(seed: int, plant: float) -> Ctx:
    """作り物の中央 10 場(2013-06〜2019-11)。各場 年 2 回 × 8 日 × 6 レース、馬 2,400 頭が繰り返し走る。
    中京の芝と東京(芝ダとも)の内枠だけ着順の点数に plant を足す(中京の芝は新しい窓と同じ向き、東京は逆向きになる)。
    見込みは exp3 = 3/n・expw = 1/n。単勝・複勝の払戻はレースの 3% で記録なし。"""
    rng = np.random.default_rng(seed)
    hids = [f"h{i:05d}" for i in range(2400)]
    aff = {h: ("栗東" if rng.random() < 0.5 else "美浦") for h in hids}
    style = {h: float(rng.random()) for h in hids}
    weight = {h: float(rng.uniform(420.0, 520.0)) for h in hids}
    sched: dict = {}
    for y in range(2013, 2020):
        for i, vc in enumerate(sorted(cf.JRA_NAME)):
            for kai in (1, 2):
                days = _meet_days(y, (i + 5 * (kai - 1)) % 11 + 1)
                if days[0] < LOAD_FROM:
                    continue
                for di, d in enumerate(days, 1):
                    sched.setdefault(d, []).append((vc, kai, di))
    base_all, tc, bw, pas = {}, {}, {}, {}
    race_rows, entry_rows, runs, ev_entries, meet_window, races = [], [], [], [], [], []
    for d in sorted(sched):
        avail = [hids[j] for j in rng.permutation(len(hids))]
        for vc, kai, di in sched[d]:
            venue = cf.JRA_NAME[vc]
            for R, (surf, dist) in enumerate(FAKE_PROGRAM, 1):
                n = int(rng.integers(8, 15))
                hs, avail = avail[:n], avail[n:]
                rid = f"{d[:4]}{vc}{kai:02d}{di:02d}{R:02d}"
                nums = list(range(1, n + 1))
                g = gate.gate_groups(nums)
                hot = venue == "東京" or (venue == "中京" and surf == "芝")
                score = rng.random(n) + np.array([plant if hot and g[k] == 0 else 0.0 for k in nums])
                fin = np.empty(n, dtype=int)
                fin[np.argsort(-score)] = np.arange(1, n + 1)
                odds = np.round(rng.uniform(1.5, 60.0, n), 1)
                pos = np.empty(n, dtype=int)
                pos[np.argsort(np.array([style[h] for h in hs]) + rng.normal(0.0, 0.2, n))] = np.arange(1, n + 1)
                wt = dist / 1000 * 61.0 + float(rng.normal(0.0, 1.0))
                cond = FAKE_CONDS[int(rng.integers(len(FAKE_CONDS)))]
                runners = []
                for j, (h, num) in enumerate(zip(hs, nums)):
                    f, p, o = int(fin[j]), int(pos[j]), float(odds[j])
                    ps = f"{p}-{p}"
                    runners.append(ha.Runner(h, num, f, round(wt + 0.2 * (f - 1), 1),
                                             round(float(np.clip(35.0 + rng.normal(0.0, 1.0), 31.0, 45.0)), 1), p, o))
                    entry_rows.append((rid, h, num, o, ps))
                    runs.append((rid, h, d, vc, surf, f, o))
                    ev_entries.append((rid, h, num, o, aff[h]))
                    bw[(rid, num)] = round(weight[h] + float(rng.normal(0.0, 4.0)))
                    pas[(rid, num)] = ps
                r = ha.RaceRec(rid, d, vc, surf, dist, cond, runners)
                ha.finish_race(r)
                for x in runners:
                    x.exp3, x.expw = 3.0 / n, 1.0 / n
                if rng.random() >= 0.03:
                    w = next(x for x in runners if x.finish == 1)
                    r.win_pay = {w.number: int(round(w.odds * 100))}
                    r.place_pay = {x.number: int(max(100, round(x.odds * 25))) for x in runners if x.top3}
                    r.has_win_pay = r.has_place_pay = True
                races.append(r)
                base_all[rid] = {"venue": venue, "date": d, "surface": surf, "distance": dist, "level": "1勝", "n": n,
                                 "numbers": nums}
                tc[rid] = cond
                race_rows.append((rid, d, vc, surf, "右"))
                meet_window.append((rid, d, vc))
    races.sort(key=lambda r: (r.date, r.race_id))
    window = {"fake": True, "races": len(races), "min_date": races[0].date, "max_date": races[-1].date}
    return Ctx(window, {"fake": True}, base_all, {}, tc, race_rows, entry_rows, runs, ev_entries, bw, pas, meet_window, races)


def _brute_gate(ctx: Ctx, venue: str, surf: str) -> tuple[float, list[float]]:
    """1 頭ずつ足す 外 − 内 の (3着内 − exp3)(古い窓・前半 / 後半を SPLIT で分ける)。"""
    acc = np.zeros((3, 3, 2))  # [全体・前半・後半, 群, (和, 頭数)]
    base = eval_base(ctx.base_all)
    for r in ctx.races:
        b = base.get(r.race_id)
        if b is None or b["venue"] != venue or b["surface"] != surf:
            continue
        g = gate.gate_groups([x.number for x in r.runners])
        h = 1 if b["date"] < SPLIT else 2
        for x in r.runners:
            for k in (0, h):
                acc[k, g[x.number]] += (float(x.top3) - x.exp3, 1.0)
    d = [acc[k, 2, 0] / acc[k, 2, 1] - acc[k, 0, 0] / acc[k, 0, 1] for k in range(3)]
    return d[0], d[1:]


def _brute_market(ctx: Ctx, venue: str, surf: str, band: str) -> tuple[float, list[float]]:
    gi = market.GROUPS.index(band)
    acc = np.zeros((3, 2))
    base = eval_base(ctx.base_all)
    for r in ctx.races:
        b = base.get(r.race_id)
        if b is None or b["venue"] != venue or b["surface"] != surf:
            continue
        g = market.pop_groups(r.runners)
        h = 1 if b["date"] < SPLIT else 2
        for x in r.runners:
            if g[int(x.number)] == gi:
                for k in (0, h):
                    acc[k] += (float(x.top3) - x.exp3, 1.0)
    v = [acc[k, 0] / acc[k, 1] for k in range(3)]
    return v[0], v[1:]


def _brute_roi(ctx: Ctx, venue: str, surf: str, kind: str) -> tuple[float, list[float]]:
    """1 頭ずつ足す 外 − 内 の回収率(記録の無いレースは分母に入れない)。"""
    acc = np.zeros((3, 3, 2))
    base = eval_base(ctx.base_all)
    for r in ctx.races:
        b = base.get(r.race_id)
        if b is None or b["venue"] != venue or b["surface"] != surf:
            continue
        has = r.has_win_pay if kind == "win" else r.has_place_pay
        if not has:
            continue
        pay = r.win_pay if kind == "win" else r.place_pay
        g = gate.gate_groups([x.number for x in r.runners])
        h = 1 if b["date"] < SPLIT else 2
        for x in r.runners:
            for k in (0, h):
                acc[k, g[x.number]] += (pay.get(x.number, 0) / 100.0, 1.0)
    d = [acc[k, 2, 0] / acc[k, 2, 1] - acc[k, 0, 0] / acc[k, 0, 1] for k in range(3)]
    return d[0], d[1:]


def selftest() -> None:
    fails: list[str] = []

    def check(ok: bool, msg: str) -> None:
        print(("OK  " if ok else "NG  ") + msg)
        if not ok:
            fails.append(msg)

    def stops(fn) -> bool:
        try:
            fn()
        except SystemExit:
            return True
        return False

    def near(a, b, tol: float = 0.006) -> bool:
        return a is not None and b is not None and abs(a - b) < tol

    # 1. 読み方の 4 通り(新しい窓が負の向きと正の向き)
    iv = lambda est, lo, hi, h1, h2: {"est": est, "lo": lo, "hi": hi, "half": [h1, h2]}  # noqa: E731
    check(reading(-5.0, iv(-3.0, -5.0, -1.0, -2.0, -4.0)) == R_SAME2, "負の向き: 区間が 0 より下・前後半とも負 → 別の期間でも同じ向き")
    check(reading(2.0, iv(1.5, 0.2, 2.8, 1.0, 2.0)) == R_SAME2, "正の向き: 区間が 0 より上・前後半とも正 → 別の期間でも同じ向き")
    check(reading(-5.0, iv(-1.0, -3.0, 1.0, -1.0, -1.0)) == R_SAME, "区間が 0 をまたぐ → 向きは同じ")
    check(reading(-5.0, iv(-3.0, -5.0, -1.0, -4.0, 0.5)) == R_SAME, "区間は 0 より下でも後半が逆 → 向きは同じ")
    check(reading(-5.0, iv(-3.0, -5.0, -1.0, -4.0, None)) == R_SAME, "後半の値が出ない → 向きは同じ(別の期間でも同じ向きにしない)")
    check(reading(-5.0, iv(-3.0, None, None, -4.0, -2.0)) == R_SAME, "区間が出ない → 向きは同じ")
    check(reading(2.0, iv(-0.5, -2.0, 1.0, -1.0, 0.5)) == R_REV, "点推定が逆 → 逆向き")
    check(reading(2.0, iv(-2.0, -3.0, -1.0, -2.0, -2.0)) == R_REV, "区間ごと逆 → 逆向き")
    check(reading(-5.0, iv(0.0, -1.0, 1.0, 0.0, 0.0)) == R_REV, "点推定 0.00 → 逆向き(同じ向きでない)")
    check(reading(-5.0, None) == R_NA and reading(-5.0, {"est": None}) == R_NA, "値が出ない → 計算できない")

    # 2. 窓の守り
    check(not stops(lambda: check_dates(LOAD_FROM, EVAL[1])), "2013-06-07〜2019-12-28 は通る")
    check(stops(lambda: check_dates(LOAD_FROM, "2020-01-05")), "2020 以降の日付があれば止まる")
    check(stops(lambda: check_dates("2013-06-06", EVAL[1])), "2013-06-07 より前の日付があれば止まる")

    # 3. 対象と新しい窓の照合(コミット済みの json を読むだけ。DB は使わない)
    targets, sides, files = inputs()
    check(len(targets) == N_TARGETS and files["new_check"]["all_same"],
          f"対象 {len(targets)} 個の範囲の名前と量の取り出し方が新しい窓の値を再現する")
    t_bad = [dict(t) for t in targets]
    t_bad[0] = {**t_bad[0], "new_window": {**t_bad[0]["new_window"], "est": t_bad[0]["new_window"]["est"] + 0.01}}
    check(not check_new(t_bad)["all_same"], "新しい窓の値と 0.01 違えば照合で止まる")
    check(set(Counter(t["tool"] for t in targets)) == set(TOOLS), f"道具ごとの対象の数 {dict(Counter(t['tool'] for t in targets))}")

    # 4. 期間と前後半の境の置き換えと戻し
    orig = (gate.HALF_START["jra"], market.HALF_START["jra"], meet.HALF_START, tough.HALF_END["jra"],
            experience.HALF_END["jra"], experience.EVAL["jra"])
    with old_consts():
        inside = (gate.HALF_START["jra"], market.HALF_START["jra"], meet.HALF_START, tough.HALF_END["jra"],
                  experience.HALF_END["jra"], experience.EVAL["jra"])
    check(inside == (SPLIT, SPLIT, SPLIT, FIRST_END, FIRST_END, EVAL), f"old_consts の中は古い窓の境 {inside}")
    try:
        with old_consts():
            raise RuntimeError("試し")
    except RuntimeError:
        pass
    now = (gate.HALF_START["jra"], market.HALF_START["jra"], meet.HALF_START, tough.HALF_END["jra"],
           experience.HALF_END["jra"], experience.EVAL["jra"])
    check(now == orig and orig[0] == "2023-01-01", f"抜けた後(例外でも)元に戻る {now}")

    # 5. 作り物の古い窓で counts → run と同じ道
    ctx = fake_ctx(seed=2990801, plant=0.6)
    part, _ = count_core(ctx, targets, sides, files)
    base = eval_base(ctx.base_all)
    check(part["base"]["before_eval"] > 0 and part["base"]["eval_dates"][0] >= EVAL[0] and part["base"]["eval"] == len(base),
          f"成績の範囲は 2014-06-07 以降だけ(材料だけ {part['base']['before_eval']}・古い窓 {part['base']['eval']})")
    check(part["position_past"]["races"] == len(ctx.races), "位置の過去走は写した全体(2013-06-07〜)から作る")
    h = part["base"]["eval_half"]
    check(h == [sum(1 for b in base.values() if b["date"] < SPLIT), sum(1 for b in base.values() if b["date"] >= SPLIT)]
          and min(h) > 0, f"前半 / 後半のレース数 {h}(境 {SPLIT})")
    t04 = next(t for t in targets if t["measure"] == "exp" and t["venue"] == "札幌" and t["level"] == 0)
    want_m = sum(1 for _, d, tc, _, _ in ctx.race_rows if tc == "01" and d < EVAL[0])
    check(part["targets"][t04["id"]]["material_races_here"] == want_m > 0,
          f"{t04['id']} 札幌 の材料の期間のレース数 {want_m} を数える")
    t01 = next(t for t in targets if t["tool"] == "gate" and t["venue"] == "中京" and t["level"] == 1)
    want = sum(1 for b in base.values() if b["venue"] == "中京" and b["surface"] == "芝")
    check(part["targets"][t01["id"]]["races"] == want and sum(part["targets"][t01["id"]]["half_races"]) == want,
          f"{t01['id']} 中京 芝 の古い窓のレース {want}")
    stored = _norm({"commit": "x", "made_at": "y", "source": {"fake": True}, **part})
    bad = json.loads(json.dumps(stored))
    bad["targets"][t01["id"]]["races"] += 1
    check(counts_diff(part, stored) == [] and counts_diff(part, bad) == [f"targets.{t01['id']}"],
          "counts と同じなら通り、1 対象の件数が 1 違えばそのキーで止まる")
    check(stops(lambda: run_core(ctx, targets, sides, files, bad, {})), "run は counts と合わなければ止まる")
    ctx_bad = ctx._replace(meet_window=ctx.meet_window + [("2015XX010101", "2015-01-03", "05")])
    check(stops(lambda: count_core(ctx_bad, targets, sides, files)), "race_id の形が合わない行があれば止まる(開催の進み)")
    res, text, md = run_core(ctx, targets, sides, files, stored, {"fake": True})
    now = (gate.HALF_START["jra"], market.HALF_START["jra"], meet.HALF_START, tough.HALF_END["jra"],
           experience.HALF_END["jra"], experience.EVAL["jra"])
    check(now == orig, "run の後も元の道具の境は元のまま")
    recs = {x["id"]: x for x in res["targets"]}
    got = [x for x in recs.values() if x["old"]]
    check(len(got) == N_TARGETS and all(None not in x["old"]["half"] for x in got),
          f"33 個とも古い窓の値が出て、前半・後半とも点推定がある({len(got)} 個)")
    check(all(x["old"]["lo"] is None or x["old"]["lo"] <= x["old"]["est"] <= x["old"]["hi"] for x in got),
          "範囲の量の区間が点推定を含む")
    # 1 頭ずつ足した値と一致(枠・人気・回収率)
    o = recs[t01["id"]]["old"]
    e, hh = _brute_gate(ctx, "中京", "芝")
    check(near(o["est"], e * 100) and near(o["half"][0], hh[0] * 100) and near(o["half"][1], hh[1] * 100),
          f"{t01['id']} 中京 芝 外 − 内 {o['est']:+.2f}・前半 {o['half'][0]:+.2f}・後半 {o['half'][1]:+.2f} が 1 頭ずつの足し算と一致")
    tm = next(t for t in targets if t["tool"] == "market" and t["venue"] == "中山")
    om = recs[tm["id"]]["old"]
    e, hh = _brute_market(ctx, "中山", "芝", tm["keys"]["band"])
    check(near(om["est"], e * 100) and near(om["half"][0], hh[0] * 100) and near(om["half"][1], hh[1] * 100),
          f"{tm['id']} 中山 芝 {tm['keys']['band']} {om['est']:+.2f} が 1 頭ずつの足し算と一致")
    for kind in KINDS:
        rd = recs[t01["id"]]["roi"][kind]["diff"]
        e, hh = _brute_roi(ctx, "中京", "芝", kind)
        check(near(rd["est"], e * 100) and near(rd["half"][0], hh[0] * 100) and near(rd["half"][1], hh[1] * 100)
              and rd["lo"] <= rd["est"] <= rd["hi"],
              f"{t01['id']} {KIND_JP[kind]}の回収率 外 − 内 {rd['est']:+.2f} [{rd['lo']:+.2f}, {rd['hi']:+.2f}] が"
              f" 1 頭ずつの足し算と一致・区間が点推定を含む")
    again = roi_analyze(t01, roi_races(t01, count_core(ctx, targets, sides, files)[1]))
    check(again["win"]["diff"] == recs[t01["id"]]["roi"]["win"]["diff"], "回収率の区間は同じ seed で同じ")
    pres = part["targets"][t01["id"]]["roi_presence"]
    check(pres["no_win_pay_races"] > 0 and pres["races"] == want, f"払戻の記録の無いレース {pres['no_win_pay_races']} を数える")
    # 植えた向き: 中京の芝の内枠(新しい窓と同じ向き)・東京の内枠(新しい窓と逆)
    same = [x for x in recs.values() if x["tool"] == "gate" and x["venue"] == "中京" and x["surf"] == "芝"]
    rev = [x for x in recs.values() if x["tool"] == "gate" and x["venue"] == "東京"]
    check(same and all(x["reading"] == R_SAME2 for x in same), f"中京の芝の枠 {len(same)} 個は {R_SAME2}")
    check(rev and all(x["reading"] == R_REV for x in rev), f"東京の枠 {len(rev)} 個は {R_REV}")
    ew = next(x for x in recs.values() if x["measure"] == "ew")
    check(ew["old_vs_base"] is None and ew["roi"] is not None and ew["counts"]["east_west_readable"],
          "東西(京都)は基準なしで、回収率の差を出す")
    n = res["meta"]["n_tried"]
    check(n == count_n(res["targets"])["n"] <= res["meta"]["n_max"]["n"], f"n = 出した区間の数 {n}(上限 {res['meta']['n_max']['n']})")
    check(json.loads(text)["meta"]["n_tried"] == n, "json にできる(nan なし)")
    check(md.startswith("# ") and md.splitlines()[2] == HEAD_LINE, "md の頭に「古い窓での読み直しで確認ではない・確定の払戻」")
    rest = md.replace(HEAD_LINE, "").replace(NO_DIFF, "")
    check("有意" not in md and "確認" not in rest, "md に「有意」が無く、「確認」は頭の行と「差を確認できない」の中だけ")
    res2 = json.loads(text)
    for x in res2["targets"]:
        if x["id"] == t04["id"]:
            x["counts"]["material_races_here"] = 0
    check("材料の期間" in report(res2) and "材料の期間" not in md, "材料の期間にこの場のレースが 0 の対象のときだけ md に一行出す")
    cols = {line.count("|") for line in md.splitlines() if line.startswith("| T")}
    heads = {line.count("|") for line in md.splitlines() if line.startswith("| 対象")}
    check(cols <= heads, f"md の表の行の縦棒の数が見出しの列と合う(行 {sorted(cols)}・見出し {sorted(heads)})")
    print(f"     読み方の数 {res['meta']['readings']}")
    for line in md.splitlines():
        if line.startswith(f"| {t01['id']} ") or line.startswith(f"| {rev[0]['id']} "):
            print("     " + line)
    if fails:
        raise SystemExit(f"selftest NG {len(fails)} 件")
    print("selftest OK")


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")  # cp932 で出せない文字(− 〜 など)で落ちないように
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="phase299 中央の特徴 33 個を古い年で読み直す(設計書 8 章)")
    ap.add_argument("mode", choices=("counts", "run", "selftest"))
    a = ap.parse_args()
    if a.mode == "counts":
        sys.exit(counts())
    if a.mode == "run":
        run()
        return
    selftest()


if __name__ == "__main__":
    main()
