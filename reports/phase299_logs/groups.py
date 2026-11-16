"""phase299 場のカルテ 3.7: 父・調教師・騎手の「この場だけの得意」は、窓の前半と後半で続くか(2026-11-16、記述・α なし)。

設計書: reports/phase299_venue_profile_design.md(v1.1)の 1 章・2 章・3.7。ユーザー「競馬場ごとに特化した予想を作りたい」の 1 段目。
問い: ある父の産駒・ある厩舎・ある騎手が、ほかの場よりこの場で市場の見込みを越えて来る、という差は、前半と後半で続くか
(続くなら、コース巧者の血統・厩舎・騎手として使える)。

結果を読む前に固定した物(この docstring を書いてコミットしてから counts → run を 1 回)。

[設計書 2 章の写し(この道具で使う物)]
- 場: 東京(中央 05)・盛岡(35)・水沢(36)・園田(50)。ほかの場 = 同じ地域の全場(中央 10 場・地方 14 場)のうち、この場以外。
- 窓: 中央 2021-01-01〜2024-12-31(class_front.load("jra") = keiba_jv.db の research)、
      地方 2023-10-01〜2026-06-30(class_front.load("nar") = db_window_nar)。
  レースの DB を直に開かない(古い年・2025 以降の中央・取り置き・前向きを読まない)。
  父だけは ha.load_sires()(keiba_extra.db。馬のマスタで、レースの行ではない)。
- レース: class_front.base_races の集合(障害・新馬・直線・帯広・地方の芝・レベルを読めない・5 頭未満・
  通過順のある馬が 8 割未満を除く)と horse_aptitude.load_races の両方にあるレース。
  走 = そのレースの単勝オッズのある馬(load_races と同じ: 単勝オッズ > 0・horse_id・馬番)。
  load_races の出走馬が base と違うレース、base にあって load_races に無いレースが 1 つでもあれば止まる。
- 市場の見込み: class_front と同じ。中央 = phase37 の固定 tb._market(tb.P37_MARKET, "market")、
  地方 = ダート・帯広除きの後に ha.market(fit_period=le.NAR_FIT)(load_races の全レースで出してから base で絞る)。
  量 = 3着内 − exp3(ポイント)。
- 半分: 中央 2021-01〜2022-12 / 2023-01〜2024-12、地方 2023-10〜2025-02 / 2025-03〜2026-06。
- 試した本数 n = 出した区間の数(主と副。数だけの物は数えない)。区間が 0 より上の物には「n 本の中の 1 本」を添える。
- 言葉: 区間が 0 をまたげば「差を確認できない」。「確認」「有意」と書かない。
- 中央の守り(11/16): data/raw/jravan/keiba_jv.lock があるか、keiba_jv.db の更新時刻が 2026-11-16 21:00 より後でなければ、
  中央は読まずに止まる(os.stat だけで見る。DB は開かない)。counts・run とも中央を読む前に見る。
- 2 章のうち、この道具で使わない物: 群(1/3 ずつ)・開催日ブロックの区間・コース別の範囲・副の「勝ち − expw」
  (3.7 が主・副・区間・範囲を決めているため)。

[設計書 3.7 の写し]
- キー: 父 = ha.load_sires()(sire_id)、調教師 = entries.trainer_name、騎手 = entries.jockey_id(無ければ jockey_name)。
  父の付いた馬が 8 割未満の地域は、父を数だけにする。
- この場だけの得意 = キーごとの (3着内 − exp3) の、この場(同じ芝ダ)の平均 − ほかの場(同じ地域・同じ芝ダ)の平均。
- 主: 前半・後半の両方で、この場に 30 走以上・ほかの場に 30 走以上あるキーについて、この場だけの得意の前半と後半の相関
  (走の数で重み)。区間はキーを引き直すブートストラップ 95%。正で区間が 0 より上 = この場だけの得意が続く。
- 副: この場の平均そのものの前半・後半の相関。
- 範囲: 東京の芝・東京のダート・盛岡・水沢・園田。キーごとの値は json に入れ、md は主の区間が 0 より上のときだけ上位 5・下位 5 を出す。

[依頼の時に足した決め(本体の指示)]
- ほかの場 = 同じ地域・同じ芝ダの、この場以外の全場(地方はダートだけ。岩手のキーなら盛岡に対して主に水沢になる。それでよい)。
- 重み = そのキーの前半と後半の、この場の走の数の調和平均。
- 区間 = キーを引き直すブートストラップ(2,000 回・seed 固定。重みつきの相関を毎回出す)の 2.5%・97.5% 点。主と副は同じ引き直しで出す。
- 30 走の条件 = 4 つのマス(この場・ほか × 前半・後半)のすべてで 30 走以上。
- 父の付いた割合を地域ごとに counts で出し、8 割未満なら父はその地域で数だけ。
- キーごとの値(この場の平均・ほかの平均・走の数、前半・後半)は json に入れる。

[道具が足した細かい決め(設計書に無い。counts の後・run の前に本体が確かめる)]
- 父の付いた割合の単位 = 走(対象のレースの出走の行)。馬(horse_id の数)の割合も並べて出すが、判定には使わない。
- 区間を出すのは、条件を満たすキーが 10 以上の範囲だけ(10 未満は数だけ、n に数えない)。
  引き直しで分散が 0 になった回は除いて点を取り、除いた回数を json に出す。点推定が出せなければ「計算できない」。
- 騎手のキー = "id:" + jockey_id、jockey_id が空なら "nm:" + jockey_name(同じ騎手が 2 つに分かれることがある)。
  表示は id ごとに一番多い名前。調教師は名前の前後の空白を取っただけ。キーが空の走は、そのキーの種類では数えない(数は counts に出す)。
- json のキーごとの値は、条件を満たしたキーだけ。並びは前半・後半を合わせた差(この場の全走の平均 − ほかの全走の平均)の大きい順。
  md の上位 5・下位 5 もこの差で選ぶ。父は番号(sire_id)で出す(load_sires に名前は無い)。
- 中央の守りに掛かったら、counts --region both でも何も書かずに止まる(地方だけ先に数えるなら --region nar)。
- 単位: json の平均・差は pt(× 100、小数 2 桁)、相関はそのまま(小数 3 桁)。
- テスト(pytest)は書かない(設計書 1 章。1 回だけの記述。守りは件数の一致・窓・出力があれば止まる)。動きの確かめは selftest。

[全場版(設計書 6 章、v1.2・2026-11-16 夜。ユーザー「この競馬場カルテを全部の競馬場分作ってほしい」)]
- counts・run に --scope all を足した。既定(--scope 4)は今の 4 場のままで、動き・出力の場所・n は変えない。
- 範囲 = 中央 10 場 × 芝・ダート(20)と地方 14 場 × ダート(14)の 34(場の並びは class_front の JRA_NAME・NAR_NAME の順)。
  帯広と地方の芝(盛岡の芝)は base_races で除かれるので範囲に無い。ほかの場(同じ地域・同じ芝ダのこの場以外)・30 走の条件・
  地方の父は数だけ(父の付いた割合で決まる)・条件を満たすキーが 10 未満の範囲は数だけ、は既定と同じ。
- 出力 = all/groups_counts.json・all/groups.json・all/groups.md(フォルダが無ければ作る)。run は all/groups.json があれば止まり、
  all/groups_counts.json と件数・窓(地域の欄と 34 範囲の数え)が合わなければ止まる。
- 範囲の名前(json のキー)と json の形は既定と同じ(「場 芝ダ」、例 "東京 芝"・"盛岡 ダート")。md の表示の名前は
  中央 =「場の芝」「場のダート」、地方 = 場の名前だけ(既定の 5 つと同じ規則。selftest で一字も違わないことを見る)。
- seed は範囲に結び付ける: 既定の 5 範囲は既定と同じ番号(SEED + 10 × 番号 + キーの種類)、新しい範囲はその後ろの番号。
  → 4 場の 5 範囲は、区間まで既定の run と同じ数字になる(設計書 6 章「4 場の数字は同じになる」)。
- 前半か後半にこの場の走が 0 の範囲(京都は 2023-04 の再開で中央の前半が 0)は、30 走の条件でキーが 0 になり
  「数だけ(キーが 10 未満)」になる(新しい mode の文字列は作らない)。md にはその範囲を 1 行で書く。
- 全場の守り: 地域ごとに、範囲のこの場の走の和(前半・後半)= 地域の走の数(範囲に無い場が無い)。合わなければ止まる。
- 試した本数 n は全場版の中で数える(既定の 24 本とは別の数)。

使い方(本体が 1 つずつ動かす。RAM 16GB):
  uv run python reports/phase299_logs/groups.py counts [--region nar|jra|both] [--scope 4|all]
      着順を読まない。何度でも。groups_counts.json(all は all/groups_counts.json)の地域の節を書き換える(ほかの地域の節は残す)。
  uv run python reports/phase299_logs/groups.py run [--scope 4|all]
      1 回だけ。groups.json(all は all/groups.json)があれば止まる。counts の両地域の節と件数・窓が合わなければ止まる。
      → groups.json・groups.md(all は all/ の下)
  uv run python reports/phase299_logs/groups.py selftest
      DB を使わない作り物のデータで、植えた差が出るか・重み・区間・30 走の条件・全場の形を確かめる。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "reports" / "class_front_2026-11-16_logs"))

import class_front as cf  # noqa: E402  (ROOT/src・scripts を sys.path に足す)
import horse_aptitude as ha  # noqa: E402
import phase83_lore_explore as le  # noqa: E402
import track_bias_check as tb  # noqa: E402
from db_window import describe  # noqa: E402

OUT, REPORT, COUNTS = HERE / "groups.json", HERE / "groups.md", HERE / "groups_counts.json"
ALL_DIR = HERE / "all"
PERIOD = cf.PERIOD
HALVES = {"jra": (("2021-01-01", "2022-12-31"), ("2023-01-01", "2024-12-31")),
          "nar": (("2023-10-01", "2025-02-28"), ("2025-03-01", "2026-06-30"))}
REGIONS = ("jra", "nar")  # 中央を先に(守りを見た直後に読む)
SCOPES = (("jra", "東京", "芝"), ("jra", "東京", "ダート"), ("nar", "盛岡", "ダート"), ("nar", "水沢", "ダート"),
          ("nar", "園田", "ダート"))
SCOPE_LABEL = {"東京 芝": "東京の芝", "東京 ダート": "東京のダート", "盛岡 ダート": "盛岡", "水沢 ダート": "水沢",
               "園田 ダート": "園田"}  # 既定の表示の名前(report は scope_label の規則を使い、selftest でこれと突き合わせる)
# 全場版(設計書 6 章): 中央 10 場 × 芝ダ、地方 14 場 × ダート。帯広・地方の芝は base_races で除かれる
ALL_SCOPES = tuple([("jra", v, s) for v in cf.JRA_NAME.values() for s in ("芝", "ダート")]
                   + [("nar", v, "ダート") for v in cf.NAR_NAME.values()])
# seed の番号を範囲に結び付ける: 既定の 5 範囲は既定の並びの番号のまま(4 場の区間が全場版でも同じになる)、新しい範囲はその後ろ
SEED_IDX = {x: i for i, x in enumerate(SCOPES + tuple(x for x in ALL_SCOPES if x not in SCOPES))}
KINDS = ("sire", "trainer", "jockey")
KIND_JA = {"sire": "父", "trainer": "調教師", "jockey": "騎手"}
MIN_RUNS, MIN_SIRE_COV, MIN_KEYS, TOP = 30, 0.8, 10, 5
N_BOOT, SEED = 2000, 2990307
JV_LOCK = ROOT / "data" / "raw" / "jravan" / "keiba_jv.lock"
JV_AFTER = datetime(2026, 11, 16, 21, 0)
SUMMED = "集計"
SIRE_FEW = "数だけ(父の付いた出走が 8 割未満)"
KEYS_FEW = f"数だけ(キーが {MIN_KEYS} 未満)"


@dataclass(frozen=True)
class Scope:
    """範囲の組と出力の場所。既定 = 4 場、all = 全場版(設計書 6 章)。数え・集計・表の関数には必ず渡す(既定値を持たせない)。"""
    name: str
    scopes: tuple
    out: Path
    report: Path
    counts: Path
    whole: bool  # True = 地域の全場(範囲の走の和 = 地域の走の数を確かめる)


DEFAULT = Scope("4", SCOPES, OUT, REPORT, COUNTS, False)
ALL = Scope("all", ALL_SCOPES, ALL_DIR / "groups.json", ALL_DIR / "groups.md", ALL_DIR / "groups_counts.json", True)
SCOPE_SETS = {"4": DEFAULT, "all": ALL}


# ---- 部品 ------------------------------------------------------------------------------------
def jv_stop_reason(lock_exists: bool, mtime: datetime) -> str | None:
    """中央を読む前の守り(設計書 2 章「今夜の守り」)。止める理由、通るなら None。"""
    if lock_exists:
        return "keiba_jv.lock がある(keiba_jv.db の週次の更新の途中)"
    if mtime <= JV_AFTER:
        return f"keiba_jv.db の更新時刻 {mtime:%Y-%m-%d %H:%M} が 2026-11-16 21:00 より後でない(週次の更新が終わってから)"
    return None


def jv_guard() -> dict:
    """os.stat と lock の有無だけで見る(DB は開かない)。止めるときは SystemExit。"""
    mtime = datetime.fromtimestamp(os.stat(cf.sources.JV_DB).st_mtime)
    reason = jv_stop_reason(JV_LOCK.exists(), mtime)
    if reason:
        raise SystemExit(f"中央は止める: {reason}")
    return {"lock": False, "jv_mtime": mtime.isoformat(timespec="seconds")}


def half_of(region: str, d: str) -> int:
    """0 = 前半、1 = 後半。どちらにも入らない日は止める。"""
    for h, (a, b) in enumerate(HALVES[region]):
        if a <= d <= b:
            return h
    raise SystemExit(f"{region}: 前半・後半のどちらにも入らない日 {d}")


def trainer_key(name) -> str | None:
    t = (name or "").strip()
    return t or None


def jockey_key(jid, jname) -> str | None:
    """騎手 = jockey_id、無ければ jockey_name。どちらも空なら None。"""
    j = str(jid).strip() if jid is not None else ""
    if j:
        return "id:" + j
    n = (jname or "").strip()
    return "nm:" + n if n else None


def sire_mode(rate: float) -> str:
    """父の付いた走の割合が 8 割未満なら、その地域の父は数だけ。"""
    return SUMMED if rate >= MIN_SIRE_COV else "数だけ"


def kind_mode(sire_m: str, kind: str, k_elig: int) -> str:
    if kind == "sire" and sire_m != SUMMED:
        return SIRE_FEW
    if k_elig < MIN_KEYS:
        return KEYS_FEW
    return SUMMED


def harmonic(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """重み = 前半と後半のこの場の走の数の調和平均。"""
    return 2.0 * a * b / (a + b)


def wcorr(x: np.ndarray, y: np.ndarray, W: np.ndarray) -> np.ndarray:
    """重みつきの Pearson 相関。W は [K](1 本)か [B, K](B 本まとめて)。分散が 0 の行は nan。"""
    W = np.atleast_2d(np.asarray(W, dtype=float))
    sw = W.sum(axis=1, keepdims=True)
    mx = (W * x).sum(axis=1, keepdims=True) / sw
    my = (W * y).sum(axis=1, keepdims=True) / sw
    dx, dy = x - mx, y - my
    with np.errstate(invalid="ignore", divide="ignore"):
        return (W * dx * dy).sum(axis=1) / np.sqrt((W * dx * dx).sum(axis=1) * (W * dy * dy).sum(axis=1))


def rnd(x, k: int = 3):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def pt(x) -> float | None:
    return rnd(float(x) * 100, 2)


def word(r: float, lo: float, hi: float) -> str:
    if not (np.isfinite(r) and np.isfinite(lo) and np.isfinite(hi)):
        return "計算できない"
    if lo > 0:
        return "続く向き"
    if hi < 0:
        return "逆向き"
    return "差を確認できない"


def jsonable(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


def scope_label(name: str, region: str) -> str:
    """表示の名前: 中央 =「場の芝」「場のダート」、地方 = 場の名前だけ(既定の SCOPE_LABEL と同じ規則)。"""
    venue, surf = name.split(" ")
    return venue if region == "nar" else f"{venue}の{surf}"


def rel(p: Path) -> str:
    """出力の場所を phase299_logs からの相対で(既定は "groups.json"、全場版は "all/groups.json")。"""
    return p.relative_to(HERE).as_posix()


# ---- 走の行 ----------------------------------------------------------------------------------
class Runs:
    """1 地域の走の行(1 頭 1 行)。キーは整数の番号にする(-1 = 無い)。量は run だけ(counts では None)。"""

    def __init__(self, region: str, rows: list[tuple]):
        """rows = [(場, 芝ダ, 半分 0/1, horse_id, 父, 調教師, 騎手のキー, 騎手の名前, 量 or None)]。"""
        self.region = region
        venue, surface, half, horse, sire, trainer, jockey, jname, resid = (zip(*rows) if rows else [()] * 9)
        self.venue = np.array(venue, dtype=object)
        self.surface = np.array(surface, dtype=object)
        self.half = np.array(half, dtype=np.int64)
        self.horse = horse
        self.resid = np.array(resid, dtype=float) if rows and resid[0] is not None else None
        self.codes: dict = {}
        self.names: dict = {}
        for kind, vals in (("sire", sire), ("trainer", trainer), ("jockey", jockey)):
            uniq = sorted({v for v in vals if v is not None})
            pos = {v: i for i, v in enumerate(uniq)}
            self.codes[kind] = np.array([-1 if v is None else pos[v] for v in vals], dtype=np.int64)
            self.names[kind] = uniq
        cnt: dict = defaultdict(Counter)
        for k, nm in zip(jockey, jname):
            if k is not None and k.startswith("id:") and nm:
                cnt[k][nm] += 1
        self.jockey_name = {k: c.most_common(1)[0][0] for k, c in cnt.items()}

    def label(self, kind: str, key: str) -> str:
        if kind == "jockey":
            return self.jockey_name.get(key, key[3:])
        return key


def tally(R: Runs, venue: str, surface: str, kind: str) -> tuple[np.ndarray, np.ndarray | None]:
    """キーごとの走の数 n と量の和 s。形は [キー, この場/ほか 2, 前半/後半 2]。芝ダの違う走・キーの無い走は入れない。"""
    codes = R.codes[kind]
    nk = len(R.names[kind])
    ok = (R.surface == surface) & (codes >= 0)
    sides = (ok & (R.venue == venue), ok & (R.venue != venue))
    n = np.zeros((nk, 2, 2))
    s = None if R.resid is None else np.zeros((nk, 2, 2))
    for si, m in enumerate(sides):
        for h in (0, 1):
            mm = m & (R.half == h)
            n[:, si, h] = np.bincount(codes[mm], minlength=nk)
            if s is not None:
                s[:, si, h] = np.bincount(codes[mm], weights=R.resid[mm], minlength=nk)
    return n, s


def eligible(n: np.ndarray) -> np.ndarray:
    """4 つのマス(この場・ほか × 前半・後半)のすべてで 30 走以上。"""
    return (n >= MIN_RUNS).all(axis=(1, 2))


# ---- 数え(結果を読まない。counts と run で同じ物) ----------------------------------------------
def sire_cov(R: Runs) -> dict:
    has = R.codes["sire"] >= 0
    runs, with_s = int(len(has)), int(has.sum())
    horses = set(R.horse)
    horses_s = {h for h, x in zip(R.horse, has) if x}
    rate = with_s / runs if runs else 0.0
    return {"runs": runs, "runs_with_sire": with_s, "rate_runs": round(rate, 4), "horses": len(horses),
            "horses_with_sire": len(horses_s), "rate_horses": round(len(horses_s) / len(horses), 4) if horses else 0.0,
            "mode": sire_mode(rate)}


def scope_counts(R: Runs, venue: str, surface: str) -> dict:
    at = (R.venue == venue) & (R.surface == surface)
    oth = (R.venue != venue) & (R.surface == surface)
    out = {"this_runs": [int((at & (R.half == h)).sum()) for h in (0, 1)],
           "other_runs": [int((oth & (R.half == h)).sum()) for h in (0, 1)], "kinds": {}}
    for kind in KINDS:
        n, _ = tally(R, venue, surface, kind)
        el = eligible(n)
        has_this = n[:, 0, :].sum(axis=1) > 0
        with_key = int(n[:, 0, :].sum())
        out["kinds"][kind] = {
            "keys_eligible": int(el.sum()), "keys_at_venue": int(has_this.sum()),
            "keys_excluded": int(has_this.sum() - el.sum()),
            "this_runs_with_key": [int(n[:, 0, h].sum()) for h in (0, 1)],
            "this_runs_no_key": [int((at & (R.half == h) & (R.codes[kind] < 0)).sum()) for h in (0, 1)],
            "key_rate_this": round(with_key / sum(out["this_runs"]), 4) if sum(out["this_runs"]) else 0.0,
            "this_runs_eligible": [int(n[el, 0, h].sum()) for h in (0, 1)],
            "other_runs_eligible": [int(n[el, 1, h].sum()) for h in (0, 1)]}
    return out


def region_counts(R: Runs, base: dict, skip0, win: dict, cfg: Scope) -> dict:
    cov = sire_cov(R)
    scopes = {}
    for rg, venue, surf in cfg.scopes:
        if rg != R.region:
            continue
        sc = scope_counts(R, venue, surf)
        if sum(sc["this_runs"]) == 0:
            raise SystemExit(f"{R.region}: {venue} {surf} に走が無い(場の名前を確かめる)")
        for kind in KINDS:
            sc["kinds"][kind]["mode"] = kind_mode(cov["mode"], kind, sc["kinds"][kind]["keys_eligible"])
        scopes[f"{venue} {surf}"] = sc
    if cfg.whole:  # 全場版: 範囲に無い場の走が無いこと(1 走は 1 つの範囲にだけ入る)
        tot = [sum(sc["this_runs"][h] for sc in scopes.values()) for h in (0, 1)]
        runs = [int((R.half == h).sum()) for h in (0, 1)]
        if tot != runs:
            raise SystemExit(f"{R.region}: 全場の範囲の走の和 {tot} が地域の走の数 {runs} と合わない(範囲に無い場がある)")
    return {"window": win, "base_races": len(base),
            "base_sha256": hashlib.sha256("\n".join(sorted(base)).encode()).hexdigest(),
            "skip_base": dict(sorted(dict(skip0).items())), "runs": [int((R.half == h).sum()) for h in (0, 1)],
            "runs_no_key": {k: int((R.codes[k] < 0).sum()) for k in KINDS}, "sire_cov": cov, "scopes": scopes}


# ---- 読み込み(窓の行だけ。レースの DB は class_front.load だけ) ----------------------------------
def entries_keys(conn, base: dict) -> dict:
    """(race_id, horse_id) → (馬番, 調教師, 騎手の id, 騎手の名前)。走の条件は load_races と同じ。"""
    out = {}
    for rid, hid, num, odds, tn, jid, jn in conn.execute(
            "SELECT race_id, horse_id, horse_number, win_odds, trainer_name, jockey_id, jockey_name FROM entries"):
        if rid in base and odds and odds > 0 and hid and num:
            out[(rid, hid)] = (int(num), tn, jid, jn)
    return out


def row_of(b: dict, h: int, hid: str, sires: dict, e: tuple, resid: float | None) -> tuple:
    _, tn, jid, jn = e
    s = sires.get(hid)
    return (b["venue"], b["surface"], h, hid, str(s) if s else None, trainer_key(tn), jockey_key(jid, jn),
            (jn or "").strip(), resid)


def count_rows(region: str, base: dict, ent: dict, sires: dict) -> list[tuple]:
    hb = {rid: half_of(region, b["date"]) for rid, b in base.items()}
    per = Counter(rid for rid, _ in ent)
    bad = sum(1 for rid, b in base.items() if per.get(rid, 0) != b["n"])
    if bad:
        raise SystemExit(f"{region}: entries の走の数が base と合わないレースが {bad}")
    return [row_of(base[rid], hb[rid], hid, sires, e, None) for (rid, hid), e in ent.items()]


def run_rows(region: str, races: list, base: dict, ent: dict, sires: dict) -> tuple[list[tuple], Counter]:
    hb = {rid: half_of(region, b["date"]) for rid, b in base.items()}
    rows, skip, seen = [], Counter(), set()
    for r in races:
        b = base.get(r.race_id)
        if b is None:
            continue
        seen.add(r.race_id)
        if sorted(x.number for x in r.runners) != b["numbers"]:
            skip["出走馬が counts と違う"] += 1
            continue
        for x in r.runners:
            e = ent.get((r.race_id, x.horse_id))
            if e is None:
                skip["entries に無い馬"] += 1
                continue
            rows.append(row_of(b, hb[r.race_id], x.horse_id, sires, e, float(x.top3) - x.exp3))
        skip["使ったレース"] += 1
    skip["counts にあり load_races に無い"] = len(set(base) - seen)
    return rows, skip


def open_region(region: str):
    """守り(中央だけ)→ class_front.load → base・窓・走のキー。返す conn は呼んだ側が閉じる。"""
    guard = jv_guard() if region == "jra" else None
    conn, src = cf.load(region)
    base, skip0 = cf.base_races(conn, region)
    return conn, src, guard, base, skip0, describe(conn, *PERIOD[region]), entries_keys(conn, base)


def count_region(region: str, sires: dict, cfg: Scope) -> dict:
    conn, src, guard, base, skip0, win, ent = open_region(region)
    conn.close()
    R = Runs(region, count_rows(region, base, ent, sires))
    return {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "source": src,
            "jv_guard": guard, "period": PERIOD[region], "halves": HALVES[region],
            **region_counts(R, base, skip0, win, cfg)}


def run_counts(regions: tuple[str, ...], cfg: Scope) -> dict:
    if "jra" in regions:
        jv_guard()  # 先に見る(地方だけ書いて中央で止まることを避ける)
    old = json.loads(cfg.counts.read_text(encoding="utf-8")) if cfg.counts.exists() else {}
    sires = ha.load_sires()
    cfg.counts.parent.mkdir(parents=True, exist_ok=True)  # 全場版の all/(ほかの道具も同じフォルダを作る)
    for region in regions:
        old[region] = count_region(region, sires, cfg)
        cfg.counts.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    return old


def load_run(region: str, cnt_sec: dict, sires: dict, cfg: Scope) -> tuple[Runs, dict, dict]:
    conn, src, guard, base, skip0, win, ent = open_region(region)
    try:
        rc0 = jsonable(region_counts(Runs(region, count_rows(region, base, ent, sires)), base, skip0, win, cfg))
        if rc0 != {k: cnt_sec.get(k) for k in rc0}:
            raise SystemExit(f"{region}: counts と件数・窓が合わない(counts を作り直してから)")
        races = ha.load_races(conn, end=PERIOD[region][1])
    finally:
        conn.close()
    if region == "jra":
        mk = ha.market(races, fixed=tb._market(tb.P37_MARKET, "market"))
    else:
        races = [r for r in races if r.surface == "ダート" and r.track != "65"]
        mk = ha.market(races, fit_period=le.NAR_FIT)
    rows, skip = run_rows(region, races, base, ent, sires)
    del races
    bad = {k: skip[k] for k in ("出走馬が counts と違う", "entries に無い馬", "counts にあり load_races に無い") if skip[k]}
    if bad:
        raise SystemExit(f"{region}: load_races と counts の食い違い {bad}")
    R = Runs(region, rows)
    rc = jsonable(region_counts(R, base, skip0, win, cfg))
    if rc != rc0:
        raise SystemExit(f"{region}: 量を付けた走の数が counts と合わない")
    meta = {"source": src, "jv_guard": guard, "market": mk, "window": win, "skip_base": rc["skip_base"],
            "skip_run": dict(skip), "runs": rc["runs"], "runs_no_key": rc["runs_no_key"], "sire_cov": rc["sire_cov"]}
    return R, rc, meta


# ---- 集計 ------------------------------------------------------------------------------------
def analyze(n: np.ndarray, s: np.ndarray, names: list[str], label, seed: int) -> dict:
    """条件を満たすキーの主・副の相関と区間、キーごとの値。n・s は tally の形 [キー, この場/ほか, 前半/後半]。"""
    idx = np.flatnonzero(eligible(n))
    nn, ss = n[idx], s[idx]
    m = ss / nn
    diff = m[:, 0, :] - m[:, 1, :]  # この場だけの得意 [キー, 前半/後半]
    w = harmonic(nn[:, 0, 0], nn[:, 0, 1])
    k = len(idx)
    C = np.random.default_rng(seed).multinomial(k, np.full(k, 1.0 / k), size=N_BOOT).astype(float)
    out: dict = {"keys": k, "seed": seed}
    for part, x, y in (("main", diff[:, 0], diff[:, 1]), ("sub", m[:, 0, 0], m[:, 0, 1])):
        r = float(wcorr(x, y, w)[0])
        rb = wcorr(x, y, C * w)
        fin = rb[np.isfinite(rb)]
        lo, hi = (float(v) for v in np.percentile(fin, [2.5, 97.5])) if len(fin) else (np.nan, np.nan)
        out[part] = {"r": rnd(r), "lo": rnd(lo), "hi": rnd(hi), "word": word(r, lo, hi), "nan_draws": int(len(rb) - len(fin))}
    pooled = ss.sum(axis=2) / nn.sum(axis=2)  # 前半・後半を合わせた平均 [キー, この場/ほか]
    d_all = pooled[:, 0] - pooled[:, 1]
    out["per_key"] = [{"key": names[idx[j]], "label": label(names[idx[j]]), "weight": round(float(w[j]), 1),
                       "this_n": [int(nn[j, 0, 0]), int(nn[j, 0, 1])], "other_n": [int(nn[j, 1, 0]), int(nn[j, 1, 1])],
                       "this_mean": [pt(m[j, 0, 0]), pt(m[j, 0, 1])], "other_mean": [pt(m[j, 1, 0]), pt(m[j, 1, 1])],
                       "diff": [pt(diff[j, 0]), pt(diff[j, 1])], "diff_all": pt(d_all[j]), "this_all": pt(pooled[j, 0])}
                      for j in np.argsort(-d_all, kind="stable")]
    return out


def analyze_region(R: Runs, rc: dict, cfg: Scope) -> dict:
    out = {}
    for rg, venue, surf in cfg.scopes:
        if rg != R.region:
            continue
        si = SEED_IDX[(rg, venue, surf)]  # 範囲に結び付けた番号(既定の 5 範囲は既定の並びの番号のまま)
        name = f"{venue} {surf}"
        sc = rc["scopes"][name]
        kinds = {}
        for ki, kind in enumerate(KINDS):
            kc = sc["kinds"][kind]
            rec = {"mode": kc["mode"], "counts": kc}
            if kc["mode"] == SUMMED:
                n, s = tally(R, venue, surf, kind)
                rec.update(analyze(n, s, R.names[kind], lambda key, k=kind: R.label(k, key), SEED + 10 * si + ki))
            kinds[kind] = rec
        out[name] = {"region": R.region, "this_runs": sc["this_runs"], "other_runs": sc["other_runs"], "kinds": kinds}
    return out


def n_tried(scopes: dict) -> int:
    return sum(1 for sc in scopes.values() for rec in sc["kinds"].values() if rec["mode"] == SUMMED
               for part in ("main", "sub") if rec[part]["lo"] is not None)


def new_meta(cfg: Scope) -> dict:
    return {"commit": cf.git_head(), "made_at": datetime.now().isoformat(timespec="seconds"), "periods": PERIOD,
            "halves": HALVES, "scopes": [list(x) for x in cfg.scopes], "min_runs": MIN_RUNS, "min_keys": MIN_KEYS,
            "min_sire_cov": MIN_SIRE_COV, "n_boot": N_BOOT, "seed": SEED, "regions": {}}


def dump(res: dict, cfg: Scope) -> tuple[str, str]:
    """json と md の文字列を両方作る(書くのは両方そろってから)。"""
    res["meta"]["n_tried"] = n_tried(res["scopes"])
    return json.dumps(res, ensure_ascii=False, indent=1), report(res, cfg)


def run(cfg: Scope) -> dict:
    if cfg.out.exists():
        raise SystemExit(f"{rel(cfg.out)} があるので止める(1 回だけ)")
    if not cfg.counts.exists():
        raise SystemExit(f"{rel(cfg.counts)} が無い(先に counts)")
    cnt = json.loads(cfg.counts.read_text(encoding="utf-8"))
    lack = [r for r in REGIONS if r not in cnt]
    if lack:
        raise SystemExit(f"{rel(cfg.counts)} に {lack} の節が無い(counts --region で数えてから)")
    jv_guard()  # 最初にも見る(地方まで読んでから止まらないように)
    sires = ha.load_sires()
    res: dict = {"meta": new_meta(cfg), "scopes": {}}
    for region in REGIONS:
        R, rc, meta = load_run(region, cnt[region], sires, cfg)
        res["meta"]["regions"][region] = meta
        res["scopes"].update(analyze_region(R, rc, cfg))
        del R
    text, md = dump(res, cfg)
    cfg.out.parent.mkdir(parents=True, exist_ok=True)
    cfg.out.write_text(text, encoding="utf-8")
    cfg.report.write_text(md, encoding="utf-8")
    print(rel(cfg.out), "sha256", hashlib.sha256(cfg.out.read_bytes()).hexdigest()[:12], "n_tried", res["meta"]["n_tried"])
    return res


# ---- 報告の表 ---------------------------------------------------------------------------------
def fmt(rec: dict, n: int) -> str:
    if rec["word"] == "計算できない":
        return "計算できない"
    s = f"{rec['r']:+.2f} [{rec['lo']:+.2f}, {rec['hi']:+.2f}] {rec['word']}"
    return s + (f"・{n} 本の中の 1 本" if rec["word"] == "続く向き" else "")


def report(res: dict, cfg: Scope) -> str:
    m = res["meta"]
    n = m["n_tried"]
    cov = "・".join(f"{'中央' if rg == 'jra' else '地方'} {x['sire_cov']['rate_runs']:.1%}"
                   for rg, x in m["regions"].items() if x.get("sire_cov"))
    lab = {name: scope_label(name, sc["region"]) for name, sc in res["scopes"].items()}
    empty = [lab[name] for name, sc in res["scopes"].items() if min(sc["this_runs"]) == 0]
    L = [f"# 父・調教師・騎手のこの場だけの得意(phase299 3.7{'・全場版' if cfg.whole else ''})", "",
         f"中央 {PERIOD['jra'][0]}〜{PERIOD['jra'][1]}(前半 2021〜22・後半 2023〜24)、地方 {PERIOD['nar'][0]}〜{PERIOD['nar'][1]}"
         f"(前半 〜2025-02・後半 2025-03〜)。記述で、同じ窓で見た {n} 本の中の数字。", "",
         "- この場だけの得意 = キーの (3着内 − 市場の見込み) の、この場の平均 − ほかの場(同じ地域・同じ芝ダ)の平均。",
         "- 主 = 前半と後半のこの場だけの得意の相関。副 = この場の平均そのものの相関。重み = この場の走の数(前半・後半の調和平均)。",
         f"- 使ったキー = 前半・後半とも この場 {MIN_RUNS} 走以上・ほかの場 {MIN_RUNS} 走以上。[ ] はキーを引き直した 95% 区間。",
         f"- 父の付いた出走: {cov}(8 割未満の地域は父を数だけ)。"]
    if empty:  # 全場版の京都(中央の前半に走が無い)など。既定の 4 場では出ない
        L.append(f"- 前半か後半にこの場の走が無い範囲: {'・'.join(empty)}(30 走の条件でキーが 0。続くかは判定しない)。")
    L += ["", "| 範囲 | キー | キーの数 | 主 | 副 |", "|---|---|---|---|---|"]
    for name, sc in res["scopes"].items():
        for kind in KINDS:
            rec = sc["kinds"][kind]
            k = rec["counts"]["keys_eligible"]
            if rec["mode"] != SUMMED:
                L.append(f"| {lab[name]} | {KIND_JA[kind]} | {k} | {rec['mode']} | |")
            else:
                L.append(f"| {lab[name]} | {KIND_JA[kind]} | {k} | {fmt(rec['main'], n)} | {fmt(rec['sub'], n)} |")
    L.append("")
    for name, sc in res["scopes"].items():
        for kind in KINDS:
            rec = sc["kinds"][kind]
            if rec["mode"] != SUMMED or rec["main"]["word"] != "続く向き":
                continue
            pk = rec["per_key"]
            L += [f"## {lab[name]} の{KIND_JA[kind]} 上位 {TOP}・下位 {TOP}", "",
                  "差 = この場の平均 − ほかの場の平均(pt)。前半と後半を合わせた差の順。走の数は 前半/後半。", "",
                  "| | キー | 差 | 前半 | 後半 | この場の走 | ほかの走 |", "|---|---|---|---|---|---|---|"]
            for tag, part in (("上位", pk[:TOP]), ("下位", pk[::-1][:TOP])):
                for i, e in enumerate(part, 1):
                    L.append(f"| {tag} {i} | {e['label']} | {e['diff_all']:+.1f} | {e['diff'][0]:+.1f} | {e['diff'][1]:+.1f} | "
                             f"{e['this_n'][0]}/{e['this_n'][1]} | {e['other_n'][0]}/{e['other_n'][1]} |")
            L.append("")
    return "\n".join(L) + "\n"


def print_counts(region: str, sec: dict) -> None:
    c = sec["sire_cov"]
    print(f"{region}: races {sec['base_races']} runs {sec['runs']} no_key {sec['runs_no_key']} "
          f"sire runs {c['rate_runs']:.3f} horses {c['rate_horses']:.3f} -> {c['mode']}")
    for name, sc in sec["scopes"].items():
        ks = " / ".join(f"{KIND_JA[k]} {v['keys_eligible']} of {v['keys_at_venue']} {v['mode']}" for k, v in sc["kinds"].items())
        print(f"  {name}: this {sc['this_runs']} other {sc['other_runs']} | {ks}")


# ---- selftest(DB を使わない) ------------------------------------------------------------------
def synth_rows(seed: int, plant: str | None, n_keys: int = 150, sire_missing: float = 0.0) -> list[tuple]:
    """作り物の中央の走の行。キーの 1/3 に植える: "venue" = 東京の芝だけ +8pt(前半・後半とも)、"all" = 全部の場・芝ダで +8pt、
    None = 植えない。父・調教師・騎手は同じ番号のキー。sire_missing の割合の走は父を空にする。"""
    rng = np.random.default_rng(seed)
    others = [v for v in cf.JRA_NAME.values() if v != "東京"]
    rows = []
    for k in range(n_keys):
        good, key = k % 3 == 0, f"k{k:03d}"
        for h in (0, 1):
            for surf in ("芝", "ダート"):
                for at_tokyo in (True, False):
                    cnt = int(rng.integers(60, 150) if at_tokyo else rng.integers(100, 300))
                    eff = 0.08 if good and (plant == "all" or (plant == "venue" and at_tokyo and surf == "芝")) else 0.0
                    e3 = rng.uniform(0.05, 0.6, cnt)
                    top3 = rng.random(cnt) < np.clip(e3 + eff, 0.0, 1.0)
                    vs = ["東京"] * cnt if at_tokyo else [str(v) for v in rng.choice(others, cnt)]
                    miss = rng.random(cnt) < sire_missing
                    for v, t, e, ms in zip(vs, top3, e3, miss):
                        rows.append((v, surf, h, f"h{k:03d}", None if ms else key, key, "id:" + key, f"騎手{k:03d}",
                                     float(t) - float(e)))
    return rows


def synth_all(seed: int) -> tuple[list[tuple], list[tuple]]:
    """全場版の作り物(中央・地方の走の行)。中央: 90 キーが 10 場 × 芝ダ × 前半・後半で 40〜99 走。京都は前半に走が無い
    (2023-04 の再開と同じ形)。キーの 1/3 に阪神の芝だけ +12pt(前半・後半とも)。地方: 40 キーが 14 場のダートで 35〜69 走、
    父は半分の走で空(父の付いた割合が 8 割未満 → 地方の父は数だけ)。"""
    rng = np.random.default_rng(seed)
    jra, nar = [], []
    for k in range(90):
        key = f"a{k:03d}"
        for v in cf.JRA_NAME.values():
            for surf in ("芝", "ダート"):
                for h in (0, 1):
                    if v == "京都" and h == 0:
                        continue
                    cnt = int(rng.integers(40, 100))
                    eff = 0.12 if k % 3 == 0 and v == "阪神" and surf == "芝" else 0.0
                    e3 = rng.uniform(0.05, 0.6, cnt)
                    top3 = rng.random(cnt) < np.clip(e3 + eff, 0.0, 1.0)
                    jra.extend((v, surf, h, f"h{key}", key, key, "id:" + key, f"騎手{key}", float(t) - float(e))
                               for t, e in zip(top3, e3))
    for k in range(40):
        key = f"n{k:03d}"
        for v in cf.NAR_NAME.values():
            for h in (0, 1):
                cnt = int(rng.integers(35, 70))
                e3 = rng.uniform(0.05, 0.6, cnt)
                top3 = rng.random(cnt) < e3
                miss = rng.random(cnt) < 0.5
                nar.extend((v, "ダート", h, f"h{key}", None if ms else key, key, "id:" + key, f"騎手{key}",
                            float(t) - float(e)) for t, e, ms in zip(top3, e3, miss))
    return jra, nar


def pipeline(regions: dict, cfg: Scope) -> tuple[dict, str, str]:
    """run と同じ部品(region_counts → analyze_region → dump)を作り物の走で通す。regions = {地域: 走の行}。"""
    res = {"meta": new_meta(cfg), "scopes": {}}
    for region, rows in regions.items():
        R = Runs(region, rows)
        rc = jsonable(region_counts(R, {}, Counter(), {"synthetic": True}, cfg))
        res["scopes"].update(analyze_region(R, rc, cfg))
        res["meta"]["regions"][region] = {"sire_cov": rc["sire_cov"]}
    text, md = dump(res, cfg)
    return res, text, md


def selftest() -> None:
    fails: list[str] = []

    def check(ok: bool, msg: str) -> None:
        print(("OK  " if ok else "NG  ") + msg)
        if not ok:
            fails.append(msg)

    def stop_msg(f, *a) -> str | None:
        """止まったら SystemExit の文、止まらなければ None。"""
        try:
            f(*a)
        except SystemExit as e:
            return str(e)
        return None

    def stops(f, *a) -> bool:
        return stop_msg(f, *a) is not None

    # 1. 窓の半分・中央の守り・キー・父の割合の境目
    check(half_of("jra", "2022-12-31") == 0 and half_of("jra", "2023-01-01") == 1, "中央の半分の境目 2022-12-31 / 2023-01-01")
    check(half_of("nar", "2025-02-28") == 0 and half_of("nar", "2025-03-01") == 1, "地方の半分の境目 2025-02-28 / 2025-03-01")
    check(stops(half_of, "nar", "2026-07-01") and stops(half_of, "jra", "2020-12-31"), "窓の外の日は止まる")
    check(jv_stop_reason(True, JV_AFTER + timedelta(hours=1)) is not None, "keiba_jv.lock があれば中央は止まる")
    check(jv_stop_reason(False, JV_AFTER) is not None and jv_stop_reason(False, JV_AFTER + timedelta(seconds=1)) is None,
          "keiba_jv.db の更新時刻が 21:00 ちょうどなら止まり、その後なら通る")
    check(jockey_key("05339", "x") == "id:05339" and jockey_key(None, " 武豊 ") == "nm:武豊" and jockey_key(" ", "") is None,
          "騎手のキー: id、無ければ名前、どちらも空なら無し")
    check(trainer_key(" 国枝栄 ") == "国枝栄" and trainer_key("") is None and trainer_key(None) is None, "調教師のキー")
    check(sire_mode(0.8) == SUMMED and sire_mode(0.7999) == "数だけ", "父の割合 8 割ちょうどは集計、未満は数だけ")

    # 2. 重みと重みつき相関(別の計算と突き合わせる)
    check(harmonic(np.array([30.0, 50.0]), np.array([60.0, 50.0])).tolist() == [40.0, 50.0], "重み = 調和平均(30・60 → 40)")
    x = np.array([0.10, -0.30, 0.25, 0.00, 0.40])
    y = np.array([0.20, -0.10, 0.05, -0.20, 0.30])
    w = np.array([1, 2, 3, 1, 2])
    rep = np.repeat(np.arange(5), w)
    check(abs(wcorr(x, y, np.ones(5))[0] - np.corrcoef(x, y)[0, 1]) < 1e-12, "重み 1 の相関 = np.corrcoef")
    check(abs(wcorr(x, y, w)[0] - np.corrcoef(x[rep], y[rep])[0, 1]) < 1e-12, "整数の重みの相関 = 行を重みの数だけ並べた相関")

    # 3. 30 走の条件(4 つのマスのどれか 1 つが 29 で外れる)・芝ダの違う走とキーの無い走が入らない・ほか = 全部のほかの場
    rows = []

    def put(key, venue, surf, h, cnt, val):
        rows.extend((venue, surf, h, f"h_{key}", key, key, None if key is None else "id:" + key, "", val) for _ in range(cnt))

    cells = {"A": (30, 30, 30, 30), "B": (29, 30, 30, 30), "C": (30, 29, 30, 30), "D": (30, 30, 29, 30), "E": (30, 30, 30, 29)}
    for key, (t0, t1, o0, o1) in cells.items():
        put(key, "東京", "芝", 0, t0, 0.10)
        put(key, "東京", "芝", 1, t1, 0.20)
        put(key, "中山", "芝", 0, o0 - 10, -0.05)
        put(key, "阪神", "芝", 0, 10, -0.05)
        put(key, "中山", "芝", 1, o1, 0.00)
    put("A", "東京", "ダート", 0, 40, 1.0)  # 芝の数えに入ってはいけない
    put("A", "中山", "ダート", 1, 40, 1.0)
    put(None, "東京", "芝", 0, 7, 1.0)  # キーの無い走
    R = Runs("jra", rows)
    n, s = tally(R, "東京", "芝", "trainer")
    ia = R.names["trainer"].index("A")
    check(n[ia].tolist() == [[30, 30], [30, 30]], "A の走の数 [この場, ほか] × [前半, 後半] = 30(芝ダの違う走は入らない)")
    check(np.allclose(s[ia] / n[ia], [[0.10, 0.20], [-0.05, 0.00]]), "A の平均(ほか = 中山と阪神を合わせた物)")
    el = eligible(n)
    check([R.names["trainer"][i] for i in np.flatnonzero(el)] == ["A"], "30 走の条件: 4 つのマスのどれかが 29 のキーは外れる")
    sc = scope_counts(R, "東京", "芝")["kinds"]["trainer"]
    check(sc["keys_eligible"] == 1 and sc["keys_at_venue"] == 5 and sc["keys_excluded"] == 4 and sc["this_runs_no_key"] == [7, 0],
          "数え: 条件を満たす 1・この場に走のある 5・除いた 4・キーの無い走 7")
    check(kind_mode(SUMMED, "trainer", 1) == KEYS_FEW and kind_mode("数だけ", "sire", 50) == SIRE_FEW, "数だけになる 2 つの枝")

    # 4. 主・副の点推定を別の計算(Python で平均 → np.cov の aweights)と突き合わせる・同じ seed で同じ区間
    rng = np.random.default_rng(11)
    rows, truth = [], {}
    for j in range(12):
        key = f"t{j:02d}"
        cnts = {("東京", 0): 30 + j, ("東京", 1): 40 + 2 * j, ("中山", 0): 35, ("中山", 1): 50 + j}
        means = {}
        for (v, h), c in cnts.items():
            vals = rng.normal(0.03 * (j % 4), 0.4, c)
            rows.extend(("東京" if v == "東京" else "京都", "芝", h, f"h{j}", key, key, "id:" + key, "", float(z)) for z in vals)
            means[(v, h)] = float(np.mean(vals))
        truth[key] = (means, cnts)
    R = Runs("jra", rows)
    n, s = tally(R, "東京", "芝", "sire")
    out = analyze(n, s, R.names["sire"], lambda k: k, 5)
    keys = R.names["sire"]
    dx = np.array([truth[k][0][("東京", 0)] - truth[k][0][("中山", 0)] for k in keys])
    dy = np.array([truth[k][0][("東京", 1)] - truth[k][0][("中山", 1)] for k in keys])
    ww = np.array([2 * truth[k][1][("東京", 0)] * truth[k][1][("東京", 1)] / (truth[k][1][("東京", 0)] + truth[k][1][("東京", 1)])
                   for k in keys])
    cv = np.cov(np.vstack([dx, dy]), aweights=ww)
    tx = np.array([truth[k][0][("東京", 0)] for k in keys])
    ty = np.array([truth[k][0][("東京", 1)] for k in keys])
    cs = np.cov(np.vstack([tx, ty]), aweights=ww)
    check(out["keys"] == 12 and abs(out["main"]["r"] - cv[0, 1] / np.sqrt(cv[0, 0] * cv[1, 1])) < 1e-3,
          "主の相関 = 別の計算(差の重みつき相関)")
    check(abs(out["sub"]["r"] - cs[0, 1] / np.sqrt(cs[0, 0] * cs[1, 1])) < 1e-3, "副の相関 = 別の計算(この場の平均の重みつき相関)")
    pk = {e["key"]: e for e in out["per_key"]}
    check(pk["t03"]["this_n"] == [33, 46] and pk["t03"]["other_n"] == [35, 53] and pk["t03"]["weight"] == round(2 * 33 * 46 / 79, 1),
          "キーごとの走の数と重み(t03: 33/46・35/53)")
    check(out == analyze(n, s, R.names["sire"], lambda k: k, 5), "同じ seed なら同じ区間")
    check(out["main"]["lo"] <= out["main"]["r"] <= out["main"]["hi"] and out["main"]["nan_draws"] == 0, "区間が点推定を含み、計算できない回が無い")

    # 5. 植えた差: この場だけ +8pt → 主が正で区間が 0 より上。東京のダートは植えていない → 0 をまたぐ。md に上位・下位の節
    res, text, md = pipeline({"jra": synth_rows(1, "venue")}, DEFAULT)
    tr = res["scopes"]["東京 芝"]["kinds"]["trainer"]
    print(f"    植えた(この場だけ): 主 {tr['main']}  副 {tr['sub']}  キー {tr['keys']}")
    check(tr["mode"] == SUMMED and tr["main"]["word"] == "続く向き" and tr["main"]["r"] > 0.1, "この場だけ +8pt: 主の区間が 0 より上")
    check(tr["sub"]["r"] > 0, "この場だけ +8pt: 副も正")
    top = [e["key"] for e in tr["per_key"][:TOP]]
    bottom = [e["key"] for e in tr["per_key"][-TOP:]]
    check(sum(int(k[1:]) % 3 == 0 for k in top) >= 4 and sum(int(k[1:]) % 3 != 0 for k in bottom) >= 4,
          "上位 5 は植えたキー、下位 5 は植えないキーがほとんど")
    da = res["scopes"]["東京 ダート"]["kinds"]["trainer"]
    print(f"    東京のダート(植えない): 主 {da['main']}")
    check(da["main"]["lo"] < 0 < da["main"]["hi"], "植えていない範囲(東京のダート): 主の区間が 0 をまたぐ")
    check("## 東京の芝 の調教師 上位 5" in md and "## 東京のダート の" not in md and "差を確認できない" in md,
          "md: 主が 0 より上の範囲だけ上位・下位を出し、またぐ範囲は「差を確認できない」")
    check(res["meta"]["n_tried"] == 12 and "12 本の中の" in md and json.loads(text)["meta"]["n_tried"] == 12,
          "試した本数 n = 2 範囲 × 3 キー × 主・副 = 12、json と md に出る")
    check(len(tr["per_key"]) == tr["keys"] == 150 and set(tr["per_key"][0]) >= {"this_mean", "other_mean", "this_n", "other_n", "diff"},
          "json にキーごとの値(この場・ほかの平均と走の数、前半・後半)")

    # 6. 全部の場で +8pt(この場だけではない)→ 主は 0 付近、副は正
    res, _, _ = pipeline({"jra": synth_rows(2, "all")}, DEFAULT)
    tr = res["scopes"]["東京 芝"]["kinds"]["trainer"]
    print(f"    全部の場で +8pt: 主 {tr['main']}  副 {tr['sub']}")
    check(abs(tr["main"]["r"]) < 0.2 and tr["main"]["lo"] < 0 < tr["main"]["hi"], "全部の場で +8pt: 主は 0 付近(区間が 0 をまたぐ)")
    check(tr["sub"]["word"] == "続く向き", "全部の場で +8pt: 副は区間が 0 より上(この場の平均には力の差が入る)")

    # 7. 何も植えない → 主・副とも 0 をまたぐ
    res, _, md = pipeline({"jra": synth_rows(3, None)}, DEFAULT)
    tr = res["scopes"]["東京 芝"]["kinds"]["trainer"]
    print(f"    植えない: 主 {tr['main']}  副 {tr['sub']}")
    check(tr["main"]["lo"] < 0 < tr["main"]["hi"] and tr["sub"]["lo"] < 0 < tr["sub"]["hi"], "植えない: 主・副とも区間が 0 をまたぐ")
    check("上位 5" not in md, "植えない: md に上位・下位の節が無い")

    # 8. 父の付いた走が 8 割未満 → 父は数だけ(区間もキーごとの値も出さない)、ほかのキーは集計
    res, text, md = pipeline({"jra": synth_rows(4, "venue", sire_missing=0.3)}, DEFAULT)
    sr = res["scopes"]["東京 芝"]["kinds"]["sire"]
    check(sr["mode"] == SIRE_FEW and "per_key" not in sr and "main" not in sr
          and res["scopes"]["東京 芝"]["kinds"]["jockey"]["mode"] == SUMMED, "父の割合 7 割: 父は数だけ、騎手は集計")
    check(f"| 東京の芝 | 父 | {sr['counts']['keys_eligible']} | {SIRE_FEW} |" in md and res["meta"]["n_tried"] == 8,
          "md の父の行は数だけ、n は 2 範囲 × 2 キー × 2 = 8")

    # 9. 全場版(設計書 6 章): 範囲が 34・京都は前半に走が無い・阪神の芝だけに植える・地方 14 場は父が欠ける
    check([SEED_IDX[x] for x in SCOPES] == list(range(len(SCOPES))) and len(ALL_SCOPES) == 34
          and set(SCOPES) <= set(ALL_SCOPES) and sorted(SEED_IDX.values()) == list(range(len(ALL_SCOPES))),
          "seed の番号: 既定の 5 範囲は既定の並びの番号のまま、34 範囲で重ならない")
    check(all(scope_label(f"{v} {s}", rg) == SCOPE_LABEL[f"{v} {s}"] for rg, v, s in SCOPES),
          "表示の名前の規則が既定の 5 つ(東京の芝・東京のダート・盛岡・水沢・園田)と一字も違わない")
    check((DEFAULT.out, DEFAULT.report, DEFAULT.counts) == (HERE / "groups.json", HERE / "groups.md", HERE / "groups_counts.json")
          and (ALL.out, ALL.report, ALL.counts) == (HERE / "all" / "groups.json", HERE / "all" / "groups.md",
                                                    HERE / "all" / "groups_counts.json") and not DEFAULT.whole and ALL.whole,
          "出力の場所: 既定は今の 3 つ、全場版は all/ の 3 つ")
    rows_j, rows_n = synth_all(5)
    res4, _, _ = pipeline({"jra": rows_j}, DEFAULT)
    resA, textA, mdA = pipeline({"jra": rows_j, "nar": rows_n}, ALL)
    names = [f"{v} {s}" for _, v, s in ALL_SCOPES]
    check(list(resA["scopes"]) == names and list(json.loads(textA)["scopes"]) == names
          and resA["meta"]["scopes"] == [list(x) for x in ALL_SCOPES], "全場の範囲の名前は「場 芝ダ」の 34 で、json に全部出る")
    kyo = [resA["scopes"][f"京都 {s}"] for s in ("芝", "ダート")]
    check(all(sc["this_runs"][0] == 0 and sc["this_runs"][1] > 0 and all(
        r["mode"] == KEYS_FEW and r["counts"]["keys_eligible"] == 0 and "main" not in r for r in sc["kinds"].values()) for sc in kyo),
          "京都(前半に走が無い): 落ちずにキー 0 で数だけ")
    check(all(resA["scopes"][x] == res4["scopes"][x] for x in ("東京 芝", "東京 ダート")),
          "東京の 2 範囲は既定と全場版で同じ結果(区間まで。seed が範囲に結び付いている)")
    han = resA["scopes"]["阪神 芝"]["kinds"]["trainer"]
    print(f"    全場版 阪神の芝(植えた): 主 {han.get('main')}")
    check(han["mode"] == SUMMED and han["main"]["word"] == "続く向き", "阪神の芝だけ +12pt: 新しい範囲でも主の区間が 0 より上")
    nk = resA["scopes"]["盛岡 ダート"]["kinds"]
    check(resA["meta"]["regions"]["nar"]["sire_cov"]["mode"] == "数だけ" and nk["sire"]["mode"] == SIRE_FEW
          and nk["trainer"]["mode"] == SUMMED, "地方: 父は数だけ、調教師は集計")
    check(resA["meta"]["n_tried"] == 2 * (18 * 3 + 14 * 2) and f"{2 * (18 * 3 + 14 * 2)} 本の中の" in mdA,
          "全場版の n = 2 ×(中央 18 範囲 × 3 キー + 地方 14 範囲 × 2 キー)= 164(京都と地方の父は数えない)")
    check(f"| 京都の芝 | 父 | 0 | {KEYS_FEW} | |" in mdA and "| 門別 | 調教師 |" in mdA and "| 佐賀 | 父 |" in mdA
          and "## 阪神の芝 の調教師 上位 5" in mdA and "走が無い範囲: 京都の芝・京都のダート" in mdA and "全場版" in mdA,
          "全場版の md: 34 範囲の表示の名前・京都の数だけ・前半か後半に走が無い範囲の 1 行・植えた範囲の上位と下位")
    _, _, md4 = pipeline({"jra": synth_rows(3, None)}, DEFAULT)
    check("走が無い範囲" not in md4 and "全場版" not in md4, "既定の md には全場版の行が出ない")
    Rx = Runs("jra", rows_j + [("大井", "ダート", 0, "hx", "kx", "kx", "id:kx", "", 0.0)])
    msg = stop_msg(region_counts, Rx, {}, Counter(), {}, ALL)
    check(msg is not None and "範囲に無い場" in msg and not stops(region_counts, Rx, {}, Counter(), {}, DEFAULT),
          "全場の守り: 範囲に無い場の走があれば全場版は止まる(既定は 4 場だけなので止まらない)")

    print("selftest:", "全部通った" if not fails else f"{len(fails)} 件落ちた")
    if fails:
        raise SystemExit(1)


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="phase299 3.7 父・調教師・騎手のこの場だけの得意")
    sub = ap.add_subparsers(dest="mode", required=True)
    scope_help = "4 = 東京・盛岡・水沢・園田(既定)、all = 中央 10 場・地方 14 場(設計書 6 章、出力は all/)"
    c = sub.add_parser("counts", help="着順を読まずに数える(何度でも)")
    c.add_argument("--region", choices=("nar", "jra", "both"), default="both")
    c.add_argument("--scope", choices=tuple(SCOPE_SETS), default="4", help=scope_help)
    r = sub.add_parser("run", help="1 回だけ")
    r.add_argument("--scope", choices=tuple(SCOPE_SETS), default="4", help=scope_help)
    sub.add_parser("selftest", help="DB を使わない作り物のデータで確かめる")
    a = ap.parse_args()
    if a.mode == "counts":
        regions = REGIONS if a.region == "both" else (a.region,)
        out = run_counts(regions, SCOPE_SETS[a.scope])
        for region in regions:
            print_counts(region, out[region])
    elif a.mode == "run":
        run(SCOPE_SETS[a.scope])
    else:
        selftest()


if __name__ == "__main__":
    main()
