"""phase299 場のカルテのページを、7 本の道具の json から作る(設計書 6.1)。

使い方:
    uv run python reports/phase299_logs/karte_page.py --in reports/phase299_logs/all --out <html のパス>

- 読むのは --in の json 7 本(gate・position・tough・market・experience・meet・groups)と、騎手の札の設定 2 本
  (config/central_jockey_track.json・config/nar_jockey_track.json)だけ。DB は開かない。標準ライブラリだけ。
- 数字はすべて json から取る。言葉は下の表(WORDS など)から作る。手で数字を書かない。

線の当て方(設計書 6.1 の字面どおり):
- その場だけの特徴 = 場の区間が 0 をまたがない・場 − 基準の区間も 0 をまたがない・場の前半と後半の点推定が
  全体と同じ向き・場の量の絶対値が 1 ポイント以上。基準の無い量(東西)は場 − 基準を見ない。
- まとめ方: 同じ量・同じ向きで線を通った範囲は 1 行にまとめる。行の数字はいちばん広い範囲(全体 → 芝/ダート →
  コース)、狭い範囲は「芝 1400m は +4.5」と添える(2 つまで)。逆向きは別の行。行は絶対値の大きい順に 6 つまで。
  地域に共通の欄(基準の範囲。区間が 0 をまたがず前後半がそろい 1 ポイント以上)も同じ規則。
- 拾う量: 枠は 外 − 内 の 3着内、位置は発走前の 前 − 後ろ、人気は帯ごとの 3着内、タフさは馬場で分けた主、
  経験は 巧者 − 初めて(「初めての馬」の言い方にするため符号を逆にする)、転入は 他地区から・過去走なし − 地元、
  東西は 関西 − 関東、開催の進みは 枠の 最後 − 開幕。経験の副(経験だけ − 初めて)は「初めての馬」と同じ話なので拾わない。
- 前半か後半が空の範囲(京都は 2023-04 の再開で中央の前半が 0): 前後半の条件だけを外し、ほかの 3 つで載せる。
  載せた行には「2023〜2024 年だけで数えた」(窓と境は各 json の meta から。読めなければ「期間の片方だけで数えた」)を
  小さく添える(本体の決め 11/16)。「半分が空」は half(first/second・前半/後半)の片方が null かで見る。
  remain・word(null・「計算できない」)には頼らない。区間そのものが無い(lo が null)は「読めない」。
- 場の状態(差なしの行に使う): S1 = 線を通った(S1h = 前後半の片方が空で、ほかの 3 つを通った)/S2 = 場は
  0 をまたがないが場 − 基準はまたぐ(地域と同じ。差なしに入れない)/S3 = 場が 0 をまたぐ・1 ポイント未満・
  前後半が割れる(差なし)/S? = 数字が読めない(数えていない扱いにして標準エラーに出す)。
- 前残り・差し: 位置のレース後の 前 − 後ろ で、場 − 基準の区間が 0 をまたがないコースを絶対値の大きい順に 2 つ。
- 回収率: 人気の帯の単勝・複勝で、場 − 基準の区間が 0 をまたがない物だけ。同じ帯・券種・向きはいちばん広い範囲だけ、3 つまで。
- 読み取りの数(道具 × 場の範囲の数と状態)を標準エラーに出す。キーが合わずに全部「特徴なし」になるのを見落とさないため。
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import re
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

# ============================================================
# 表(場・言葉)。言葉を変えるときはここだけを直す。
# ============================================================

JRA_NAME = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都",
            "09": "阪神", "10": "小倉"}
NAR_NAME = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
            "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}
CODE_OF = {name: code for code, name in {**JRA_NAME, **NAR_NAME}.items()}
REGION_OF = {**{n: "jra" for n in JRA_NAME.values()}, **{n: "nar" for n in NAR_NAME.values()}}
REGION_JP = {"jra": "中央", "nar": "地方"}
JP_REGION = {"中央": "jra", "地方": "nar"}
BASE_NAMES = ("全場", "中央全場", "地方全場", "基準")
SURFS = ("芝", "ダート")
TOOLS = ("gate", "position", "tough", "market", "experience", "meet", "groups")
TOOL_JP = {"gate": "枠", "position": "位置", "tough": "タフさ", "market": "人気", "experience": "経験",
           "meet": "開催の進み", "groups": "父と調教師と騎手"}

MIN_PT = 1.0          # 量の絶対値の線(phase276 と同じ 1 ポイント)
MAX_LINES = 6         # 場のカード・共通の欄の行の数
MAX_NOTES = 2         # 1 行に添える狭い範囲の数
MAX_POST = 2          # 前残り・差しのコースの数
MAX_ROI = 3           # 回収率の行に並べる数
MIN_MONTH_RACES = 30  # 時計の月を比べるときのレースの数
TOP_NAMES = 3         # 父・調教師・騎手の名前の数
MINUS = "−"

BANDS = {"1番人気": "1 番人気", "2〜3番人気": "2〜3 番人気", "4〜6番人気": "4〜6 番人気", "7番人気以下": "7 番人気以下"}
TOUGH_CUT = {"a": ("重い馬", "軽い馬と比べて"),
             "b": ("長い距離で好走したことのある馬", "無い馬と比べて"),
             "c": ("時計のかかったレースで好走したことのある馬", "無い馬と比べて")}

# 量ごとの言葉。
#   view = 差なしの行で使う見方の名前(VIEW_WORD のキー)
#   flip = None: そのまま/"neg": 負なら言い換えて正の数で出す/"always": 符号を逆にして出す
#   line = カードの行の言葉、head = 見出しの 1 文と共通の欄の言葉({1: 正のとき, -1: 負のとき} か 1 つの文字列)
#   置き換え: {s_no} =「芝の」「820m の」、{s_de} =「芝で」「1400m で」、{vs} =「東京」「東京のダート」(共通の欄は「その場」)、
#            {surf} =「芝」「ダート」、{dir} = 出す数字が正なら「来る」・負なら「来ない」
WORDS = {
    "gate": {"view": "gate", "flip": "neg",
             "line": {1: "{s_no}外枠(内枠と比べて)", -1: "{s_no}内枠(外枠と比べて)"},
             "head": {1: "{s_no}外枠が見込みより来る", -1: "{s_no}内枠が見込みより来る"}},
    "pos": {"view": "pos", "flip": None,
            "line": "{s_de}前に行きそうな馬(後ろの馬と比べて)",
            "head": "{s_de}前に行きそうな馬が見込みより{dir}"},
    **{f"market:{b}": {"view": "market", "flip": None,
                       "line": "{s_no}" + jp,
                       "head": "{s_no}" + jp + "が見込みより{dir}"} for b, jp in BANDS.items()},
    **{f"tough:{c}": {"view": "tough", "flip": None,
                      "line": "{s_no}" + subj + "(" + cmp + ")。時計のかかる馬場では、かからない馬場より{dir}",
                      "head": "{s_no}" + subj + "は、時計のかかる馬場ではかからない馬場より{dir}"}
       for c, (subj, cmp) in TOUGH_CUT.items()},
    "exp": {"view": "exp", "flip": "always",
            "line": "{vs}が初めての馬({vs}で 3着内に来たことのある馬と比べて)",
            "head": "{vs}が初めての馬は見込みより{dir}"},
    "tr_other": {"view": "tr_other", "flip": None,
                 "line": "ほかの地区から来た馬(地元の馬と比べて)",
                 "head": "ほかの地区から来た馬は見込みより{dir}"},
    "tr_none": {"view": "tr_none", "flip": None,
                "line": "地方での前走が無い馬(地元の馬と比べて)",
                "head": "地方での前走が無い馬は見込みより{dir}"},
    "ew": {"view": "ew", "flip": "neg",
           "line": {1: "関西の馬(関東の馬と比べて)", -1: "関東の馬(関西の馬と比べて)"},
           "head": {1: "関西の馬が見込みより来る", -1: "関東の馬が見込みより来る"}},
    "meet": {"view": "meet", "flip": "neg",
             "line": {1: "開催の最後の 2 日は、{surf}の外枠が(開幕の 2 日と比べて)",
                      -1: "開催の最後の 2 日は、{surf}の内枠が(開幕の 2 日と比べて)"},
             "head": {1: "開催の最後の 2 日は、{surf}の外枠が開幕の 2 日より来る",
                      -1: "開催の最後の 2 日は、{surf}の内枠が開幕の 2 日より来る"}},
}
# 差なしの行の見方の名前と並び
VIEW_WORD = {"gate": "枠", "pos": "前に行きそうな馬", "market": "人気の帯", "tough": "時計のかかる日にだけ来る馬",
             "exp": "この場の経験", "tr_other": "ほかの地区から来た馬", "tr_none": "地方での前走が無い馬",
             "ew": "関西と関東の馬", "meet": "開幕と最後の 2 日の違い"}
KIND_JP = {"sire": "父", "trainer": "調教師", "jockey": "騎手"}

TEXT = {
    "title": "競馬場カルテ",
    "lead": ("競馬場ごとの「どんな馬がオッズの見込みより来るか」。数字は 3着内に入る割合の、オッズから見込んだ割合との差"
             "(ポイント)で、場のカードにはその場だけの特徴(同じ地域のほかの場とも差がある物)だけを載せました。"),
    "none": "{v}だけの特徴は、はっきりした物が無い。",
    "one_half": "{span}だけで数えた",
    "one_half_any": "期間の片方だけで数えた",
    "top_h": "全部の場で強い特徴",
    "top_note": "その場だけの特徴を、偶然では出にくい順に 10 個。",
    "common_h": "{r}のどの場でも同じ傾向",
    "common_note": "場の違いではないので、場のカードには載せていません。",
    "common_none": "はっきりした物は無い。",
    "post_up": "{c} は前残りが強い(前にいた馬の 3着内 {f}%・後ろ {b}%)。レース後の位置なので、オッズとは比べていない。",
    "post_down": "{c} は差しが届く(前にいた馬の 3着内 {f}%・後ろ {b}%)。レース後の位置なので、オッズとは比べていない。",
    "meet_line": "{surf}の外枠(内枠と比べて)は、開幕の 2 日 {o}・最後の 2 日 {l}",
    "roi_foot": "回収率は人気の帯ごとにしか数えていない。",
}


# ============================================================
# 読みそろえ: 7 本の json を 1 つの形(Rec)にする
# ============================================================

@dataclass
class IV:
    """区間 1 つ。無い・NaN は None。"""
    est: float
    lo: float | None
    hi: float | None
    h1: float | None
    h2: float | None


@dataclass
class Rec:
    """場(か基準)の範囲 1 つの量 1 つ。"""
    tool: str
    measure: str          # WORDS のキー
    region: str           # jra / nar
    venue: str            # 場の名前。基準は「全場」
    level: int            # 0 = 全体・1 = 芝/ダート・2 = コース
    surf: str | None
    dist: str | None
    v: IV | None          # 場(基準)の量
    d: IV | None          # 場 − 基準
    has_base: bool        # 場 − 基準を見る量か
    base_word: str        # 「ほかの場」「ほかの芝」
    raw: dict | None = None
    state: str = ""


def num(x):
    """数に直す。None・NaN・無限・数でない物は None。"""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    x = float(x)
    return None if math.isnan(x) or math.isinf(x) else x


def to_iv(d) -> IV | None:
    """区間の dict を IV にそろえる。前後半は half・first/second・前半/後半 のどれでも読む。"""
    if not isinstance(d, dict):
        return None
    est = num(d.get("est"))
    if est is None:
        return None
    h = d.get("half")
    if isinstance(h, (list, tuple)) and len(h) == 2:
        h1, h2 = num(h[0]), num(h[1])
    else:
        h1 = num(d["first"] if "first" in d else d.get("前半"))
        h2 = num(d["second"] if "second" in d else d.get("後半"))
    return IV(est, num(d.get("lo")), num(d.get("hi")), h1, h2)


def parse_rest(rest: list[str]):
    """[場, (全体), (芝|ダート), (距離)] を (場, 段, 芝ダ, 距離) に。読めなければ None(馬場で分けた範囲など)。"""
    if not rest:
        return None
    venue = "全場" if rest[0] in BASE_NAMES else rest[0]
    tail = [t for t in rest[1:] if t != "全体"]
    if not tail:
        return venue, 0, None, None
    if tail[0] not in SURFS:
        return None
    if len(tail) == 1:
        return venue, 1, tail[0], None
    if len(tail) == 2:
        dist = tail[1][:-1] if tail[1].endswith("m") else tail[1]
        return (venue, 2, tail[0], dist) if dist.isdigit() else None
    return None


_ID = re.compile(r"^[0-9A-Za-z:_-]+$")  # 名前でなく番号だけのラベル(父は 2010105827 のような番号)


def base_word_of(region: str, level: int, surf: str | None, base) -> str:
    """場 − 基準の基準の言葉。json の base があればそれから、無ければ中央の芝/ダートとコースは同じ芝ダ。"""
    if isinstance(base, str):
        for s in SURFS:
            if s in base:
                return f"ほかの{s}"
        return "ほかの場"
    if region == "jra" and level >= 1 and surf:
        return f"ほかの{surf}"
    return "ほかの場"


class Reader:
    """7 本の json を Rec と付けたりの材料に読みそろえる。"""

    def __init__(self, raw: dict, warn, names: dict | None = None):
        self.raw = raw
        self.warn = warn
        self.names = names or {}            # 番号 → 名前(--names。父は json に番号しか無い)
        self.id_only: list = []             # 名前が分からず載せなかった (場, 芝ダ, 種類, [番号])
        self.recs: list[Rec] = []
        self.post: list[dict] = []          # 前残り・差し(位置のコース)
        self.time: dict = {}                # (region, venue) → {surf: {"side": .., "month": ..}}
        self.groups: dict = {}              # venue → {"counted": set, "passed": [(surf, kind, names)]}
        self.skipped: dict = {}             # 道具 → 読めなかった範囲の名前
        self.going_skipped = 0              # 馬場で分けた範囲(良・稍重以上)の数
        self.spans: dict = {}               # (道具, 地域) → (期間の始め, 後半の始め, 期間の終わり)

    def _read_spans(self):
        """道具 × 地域の窓と前後半の境を meta から読む(前半か後半が空の範囲に添える言葉に使う)。"""
        def nxt(s):
            try:
                return (dt.date.fromisoformat(str(s)) + dt.timedelta(days=1)).isoformat()
            except ValueError:
                return None

        for tool, data in self.raw.items():
            if not isinstance(data, dict):
                continue
            m = data.get("meta") or {}
            for reg in ("jra", "nar"):
                per = hs = None
                if tool in ("gate", "market", "tough", "groups"):
                    per = (m.get("periods") or {}).get(reg)
                elif tool == "experience":
                    per = (m.get("eval") or {}).get(reg)
                elif tool == "position":
                    R = (data.get("regions") or {}).get(reg) or {}
                    per, hs = R.get("period"), R.get("split")
                elif tool == "meet" and reg == "jra":
                    per, hs = m.get("period"), m.get("half_start")
                if hs is None and isinstance(m.get("half_start"), dict):
                    hs = m["half_start"].get(reg)
                if hs is None and isinstance(m.get("half_end"), dict) and m["half_end"].get(reg):
                    hs = nxt(m["half_end"][reg])
                if hs is None and tool == "groups":
                    x = (m.get("halves") or {}).get(reg)
                    if isinstance(x, list) and len(x) == 2 and isinstance(x[1], list) and x[1]:
                        hs = x[1][0]
                if isinstance(per, list) and len(per) == 2 and isinstance(hs, str):
                    self.spans[(tool, reg)] = (str(per[0]), hs, str(per[1]))

    def half_text(self, r: "Rec") -> str:
        """前半か後半が空の範囲に添える言葉。"""
        sp = self.spans.get((r.tool, r.region))
        span = None
        try:
            if sp and r.v.h1 is None and r.v.h2 is not None:
                span = fmt_period((sp[1], sp[2]))
            elif sp and r.v.h2 is None and r.v.h1 is not None:
                end = (dt.date.fromisoformat(sp[1]) - dt.timedelta(days=1)).isoformat()
                span = fmt_period((sp[0], end))
        except ValueError:
            span = None
        return TEXT["one_half"].format(span=span) if span else TEXT["one_half_any"]

    def _venue_ok(self, tool: str, region: str | None, venue: str) -> bool:
        if venue == "全場":
            return True
        if venue not in REGION_OF:
            self.warn(f"{tool}: 表に無い場の名前 {venue!r} を飛ばした")
            return False
        if region and REGION_OF[venue] != region:
            self.warn(f"{tool}: {venue} の地域が {region} になっている(表は {REGION_OF[venue]})。表の地域で読む")
        return True

    def _add(self, tool, measure, region, p, v, d, base, raw=None):
        venue, level, surf, dist = p
        region = REGION_OF.get(venue, region)
        self.recs.append(Rec(tool, measure, region, venue, level, surf, dist, v, d,
                             has_base=(venue != "全場" and base is not False),
                             base_word=base_word_of(region, level, surf, base if base is not False else None),
                             raw=raw))

    def _skip(self, tool, name):
        if str(name).split()[-1:] in (["良"], ["稍重以上"]):
            self.going_skipped += 1  # 馬場で分けた範囲(枠の副)は場の特徴に使わない(決めどおり)
            return
        self.skipped.setdefault(tool, []).append(name)

    def run(self):
        self._read_spans()
        for tool in TOOLS:
            data = self.raw.get(tool)
            if data is None:
                continue
            try:
                getattr(self, f"read_{tool}")(data)
            except Exception:  # 1 本の作りが違っても、ほかの道具でページを作る
                self.warn(f"{tool}: 読み取りで止まった。この道具は数えていない扱いにする\n" + traceback.format_exc())
                self.recs = [r for r in self.recs if r.tool != tool]
        return self

    # ---- 枠 ----
    def read_gate(self, data):
        for name, sc in (data.get("scopes") or {}).items():
            if not isinstance(sc, dict) or sc.get("shown") is False:
                continue
            parts = name.split()
            region = JP_REGION.get(parts[0]) if parts else None
            p = parse_rest(parts[1:]) if region else None
            if p is None:
                self._skip("gate", name)
                continue
            if not self._venue_ok("gate", region, p[0]):
                continue
            self._add("gate", "gate", region, p, to_iv(sc.get("gap_top3")), to_iv(sc.get("diff_top3")),
                      sc.get("base"), raw=sc)

    # ---- 位置 ----
    def read_position(self, data):
        for reg, R in (data.get("regions") or {}).items():
            for key, sc in ((R or {}).get("scopes") or {}).items():
                if not isinstance(sc, dict):
                    continue
                parts = key.split("|")
                region = JP_REGION.get(parts[0], reg)
                p = parse_rest(parts[1:])
                if p is None:
                    self._skip("position", key)
                    continue
                if not self._venue_ok("position", region, p[0]):
                    continue
                self._add("position", "pos", region, p, to_iv(sc.get("main")), to_iv(sc.get("main_vs_base")),
                          sc.get("base"), raw=sc)
                if p[1] == 2 and p[0] != "全場":
                    rate = sc.get("post_rate") or {}
                    self.post.append({"region": REGION_OF.get(p[0], region), "venue": p[0], "surf": p[2],
                                      "dist": p[3], "d": to_iv(sc.get("post_vs_base")),
                                      "front": num((rate.get("front") or {}).get("top3")),
                                      "back": num((rate.get("back") or {}).get("top3"))})

    # ---- タフさ ----
    def read_tough(self, data):
        for reg, scopes in (data.get("scopes") or {}).items():
            for key, sc in (scopes or {}).items():
                if not isinstance(sc, dict):
                    continue
                p = parse_rest(key.split("|"))
                if p is None:
                    self._skip("tough", key)
                    continue
                if not self._venue_ok("tough", reg, p[0]):
                    continue
                for cut in TOUGH_CUT:
                    c = sc.get(cut)
                    if not isinstance(c, dict):
                        continue
                    m = c.get("main")
                    if isinstance(m, dict) and m.get("shown") is False:
                        continue
                    self._add("tough", f"tough:{cut}", reg, p, to_iv(m), to_iv(c.get("vs_base")), None, raw=c)
        # 時計(時計のかかる馬場と月)
        sides, karte = data.get("tough_side") or {}, data.get("karte") or {}
        for reg in set(sides) | set(karte):
            for key in set((sides.get(reg) or {})) | set((karte.get(reg) or {})):
                parts = key.split("|")
                if len(parts) != 2 or parts[0] in BASE_NAMES or parts[1] not in SURFS:
                    continue
                venue, surf = parts
                if venue not in REGION_OF:
                    continue
                slot = self.time.setdefault(venue, {}).setdefault(surf, {})
                side = (sides.get(reg) or {}).get(key) or {}
                slot["side"] = side.get("side")
                k = (karte.get(reg) or {}).get(key) or {}
                slot["month"] = k.get("month") or {}

    # ---- 人気の信頼度 ----
    def read_market(self, data):
        for name, sc in (data.get("scopes") or {}).items():
            if not isinstance(sc, dict) or sc.get("shown") is False:
                continue
            parts = name.split()
            region = JP_REGION.get(parts[0]) if parts else None
            p = parse_rest(parts[1:]) if region else None
            if p is None:
                self._skip("market", name)
                continue
            if not self._venue_ok("market", region, p[0]):
                continue
            for band, g in (sc.get("groups") or {}).items():
                if band not in BANDS or not isinstance(g, dict):
                    self.warn(f"market: 表に無い人気の帯 {band!r} を飛ばした")
                    continue
                self._add("market", f"market:{band}", region, p, to_iv(g.get("top3")), to_iv(g.get("diff_top3")),
                          sc.get("base"), raw=g)

    # ---- この場の経験・転入・東西 ----
    @staticmethod
    def _exp_measure(cname: str):
        if "巧者" in cname:
            return "exp"
        if "他地区" in cname:
            return "tr_other"
        if "過去走なし" in cname:
            return "tr_none"
        if "関西" in cname:
            return "ew"
        return None  # 経験だけ − 初めて(初めての馬と同じ話なので拾わない)

    def read_experience(self, data):
        for reg in ("jra", "nar"):
            for lst in (data.get(reg) or {}).values():
                if not isinstance(lst, list):
                    continue
                for item in lst:
                    if not isinstance(item, dict):
                        continue
                    parts = str(item.get("scope") or "").split()
                    p = parse_rest(parts)
                    codes = item.get("codes") or []
                    if p is not None and p[0] not in REGION_OF and p[0] != "全場" and len(codes) == 1:
                        name = {**JRA_NAME, **NAR_NAME}.get(str(codes[0]))
                        p = (name, *p[1:]) if name else p
                    if p is None:
                        self._skip("experience", item.get("scope"))
                        continue
                    if not self._venue_ok("experience", reg, p[0]):
                        continue
                    base = item.get("base")
                    vsb = item.get("vs_base") or {}
                    for cname, cmp in (item.get("cmp") or {}).items():
                        m = self._exp_measure(cname)
                        if m is None or not isinstance(cmp, dict):
                            continue
                        dd = (vsb.get(cname) or {}).get("top3") if isinstance(vsb.get(cname), dict) else None
                        self._add("experience", m, reg, p, to_iv(cmp.get("top3")), to_iv(dd),
                                  base if base is not None else False, raw=cmp)

    # ---- 開催の進み(中央だけ) ----
    @staticmethod
    def _meet_diff(data: dict, venue: str, surf: str):
        """場 − 基準 の gate3。全場版は "場-基準": {"札幌|芝": {gate3, pos, gatew}}、
        4 場版は "東京-基準": {gate3, ...}(= 全場版の "場-基準"["東京|芝"])。"""
        x = (data.get("場-基準") or {}).get(f"{venue}|{surf}")
        if isinstance(x, dict):
            return x.get("gate3")
        x = data.get(f"{venue}-基準")
        if isinstance(x, dict) and surf == "芝":
            return x.get("gate3")
        return None

    def read_meet(self, data):
        for key, sc in (data.get("scopes") or {}).items():
            if not isinstance(sc, dict):
                continue
            p = parse_rest(key.split("|"))
            if p is None or p[1] != 1:
                self._skip("meet", key)
                continue
            if not self._venue_ok("meet", "jra", p[0]):
                continue
            q = ((sc.get("q") or {}).get("gate3") or {}).get("最後-開幕")
            d = None if p[0] == "全場" else self._meet_diff(data, p[0], p[2])
            self._add("meet", "meet", "jra", p, to_iv(q), to_iv(d), None, raw=sc)

    # ---- 父・調教師・騎手 ----
    def read_groups(self, data):
        for key, sc in (data.get("scopes") or {}).items():
            if not isinstance(sc, dict):
                continue
            p = parse_rest(key.split())
            if p is None or p[0] == "全場":
                self._skip("groups", key)
                continue
            if not self._venue_ok("groups", sc.get("region"), p[0]):
                continue
            slot = self.groups.setdefault(p[0], {"counted": set(), "passed": []})
            for kind in KIND_JP:
                k = (sc.get("kinds") or {}).get(kind) or {}
                main = k.get("main")
                if not isinstance(main, dict) or num(main.get("lo")) is None:
                    continue  # 数だけ(地方の父など)
                slot["counted"].add(kind)
                if num(main["lo"]) > 0:
                    per = [x for x in (k.get("per_key") or []) if isinstance(x, dict) and num(x.get("diff_all")) is not None]
                    per.sort(key=lambda x: -num(x["diff_all"]))
                    names, ids = [], []
                    for x in per[:TOP_NAMES]:
                        key, lab = str(x.get("key")), str(x.get("label") or x.get("key"))
                        nm = self.names.get(key) or self.names.get(lab) or (None if _ID.match(lab) else lab)
                        (names.append(nm) if nm else ids.append(lab))
                    # 番号しか無い物はページに出さない(名前を作らない)。通ったことは差なしに入れない
                    slot["passed"].append((p[2], kind, names if not ids else []))
                    if ids:
                        self.id_only.append((p[0], p[2], kind, ids))


# ============================================================
# 線を当てて、ページの中身を組む
# ============================================================

def excl0(iv: IV | None) -> bool:
    return iv is not None and iv.lo is not None and iv.hi is not None and (iv.lo > 0 or iv.hi < 0)


def sgn(x: float) -> int:
    return 1 if x > 0 else (-1 if x < 0 else 0)


def halves_same(iv: IV):
    """前半と後半が全体と同じ向きか。どちらかが空なら None(確かめられない)。"""
    if iv.h1 is None or iv.h2 is None:
        return None
    s = sgn(iv.est)
    return sgn(iv.h1) == s and sgn(iv.h2) == s


def judge(r: Rec) -> str:
    """場の範囲の状態(上の docstring の S1・S1h・S2・S3・S?)。"""
    if r.v is None or r.v.lo is None or r.v.hi is None:
        return "S?"
    if not excl0(r.v):
        return "S3"
    if r.has_base:
        if r.d is None or r.d.lo is None or r.d.hi is None:
            return "S?"
        if not excl0(r.d):
            return "S2"
    if abs(r.v.est) < MIN_PT:
        return "S3"
    h = halves_same(r.v)
    if h is None:
        return "S1h"  # 前半か後半が空: 前後半の条件を外して載せる(本体の決め)
    return "S1" if h else "S3"


def judge_base(r: Rec) -> str:
    """基準の範囲の状態(共通の欄)。"""
    if r.v is None or r.v.lo is None or r.v.hi is None:
        return "S?"
    if not excl0(r.v) or abs(r.v.est) < MIN_PT:
        return "S3"
    h = halves_same(r.v)
    if h is None:
        return "S1h"
    return "S1" if h else "S3"


SHOWN = ("S1", "S1h")


def pct(x: float) -> int:
    """割合(%)を整数に。0.5 は上に丸める。"""
    return int(math.floor(x + 0.5))


def fmt(v: float) -> str:
    r = round(v, 1)
    if r > 0:
        return f"+{r:.1f}"
    if r < 0:
        return f"{MINUS}{abs(r):.1f}"
    return "±0.0"


def mult(measure: str, orient: int) -> int:
    f = WORDS[measure]["flip"]
    if f == "always" or (f == "neg" and orient < 0):
        return -1
    return 1


def scope_label(r) -> str:
    if r.level == 0:
        return "全体"
    if r.level == 1:
        return r.surf
    return f"{r.surf} {r.dist}m" if r.region == "jra" else f"{r.dist}m"


def bits(r: Rec) -> dict:
    lab = scope_label(r)
    who = "その場" if r.venue == "全場" else r.venue
    if r.level == 0:
        s_no, s_de, note = "", "", "全体では"
    elif r.level == 1:
        s_no, s_de, note = f"{r.surf}の", f"{r.surf}で", f"{r.surf}は"
    else:
        s_no, s_de, note = f"{lab} の", f"{lab} で", f"{lab} は"
    vs = who if r.level == 0 or not r.surf else f"{who}の{r.surf}"
    return {"s_no": s_no, "s_de": s_de, "vs": vs, "surf": r.surf or "", "note": note, "label": lab}


_SPACE = re.compile(r"([぀-ヿ一-鿿々])(\d)")


def fill(tpl, orient: int, disp: float, b: dict) -> str:
    t = tpl[orient] if isinstance(tpl, dict) else tpl
    s = t.format(dir="来る" if disp > 0 else "来ない", **b)
    return _SPACE.sub(r"\1 \2", s)  # 「芝の1 番人気」→「芝の 1 番人気」


def zval(iv: IV | None) -> float | None:
    """推定 ÷ (95% 区間の半幅 ÷ 1.96)。区間が無ければ None。"""
    if iv is None or iv.lo is None or iv.hi is None or iv.hi <= iv.lo:
        return None
    return abs(iv.est) / ((iv.hi - iv.lo) / 2 / 1.96)


def strength(r: Rec) -> float:
    """並べる強さ = 偶然では出にくい度合い。場の z と 場 − 基準 の z の小さい方。
    本体の決め 11/16(全場版の結果を見た後、表示の並べ方だけ。線は変えない): 場の範囲 700 のうち線を通った 72 には
    偶然でも 20 ほど入る見込みなので、偶然では出にくい物を先に出し、行の数字もその範囲にする。"""
    zs = [zval(r.v)] + ([zval(r.d)] if r.has_base else [])
    zs = [z for z in zs if z is not None]
    return min(zs) if zs else 0.0


def group_lines(recs: list[Rec]) -> list[dict]:
    """同じ量・同じ向きを 1 行にまとめる。行の数字はいちばん広い範囲、狭い範囲は添える。"""
    groups: dict = {}
    for r in recs:
        groups.setdefault((r.measure, sgn(r.v.est)), []).append(r)
    lines = []
    for (m, o), rs in groups.items():
        rs.sort(key=lambda r: (-strength(r), r.level))  # 行の数字は偶然では出にくい範囲、ほかは添える
        notes = rs[1:1 + MAX_NOTES]
        k = mult(m, o)
        lines.append({"measure": m, "orient": o, "k": k, "head": rs[0], "notes": notes, "disp": rs[0].v.est * k,
                      "s": strength(rs[0])})
    lines.sort(key=lambda L: -L["s"])
    return lines[:MAX_LINES]


def build_line(L: dict, rd: "Reader") -> dict:
    """カードの 1 行(数字の札・言葉・添える範囲・場 − 基準・片方だけで数えた断り)。"""
    h, k, m = L["head"], L["k"], L["measure"]
    if m == "meet":
        # 本体の直し 11/16: 開催の進みの数は「最後 − 開幕」の変わり幅で、見込みとの差ではない。
        # 開幕・最後それぞれの 外 − 内 を書き、灰色の札にする(見出し・上位 10 には出さない)。
        q = (((h.raw or {}).get("q") or {}).get("gate3") or {})
        o, la = to_iv(q.get("開幕")), to_iv(q.get("最後"))
        if o is not None and la is not None:
            text = TEXT["meet_line"].format(surf=h.surf or "", o=fmt(o.est), l=fmt(la.est))
            return {"cls": "flat", "val": "開催", "text": text, "notes": [], "vs": None, "s": L["s"], "measure": m}
    text = fill(WORDS[m]["line"], L["orient"], L["disp"], bits(h))
    notes = [(bits(n)["note"], fmt(n.v.est * k)) for n in L["notes"]]
    small = []
    if h.has_base and h.d is not None:
        small.append(f"{REGION_JP[h.region]}の{h.base_word}より {fmt(h.d.est * k)}")
    halves = sorted({rd.half_text(x) for x in [h] + L["notes"] if x.state == "S1h"})
    small += halves
    return {"cls": "up" if L["disp"] > 0 else "down", "val": fmt(L["disp"]), "text": text, "notes": notes,
            "vs": "。".join(small) if small else None, "s": L["s"], "measure": m}


def head_sentence(L: dict) -> str:
    return fill(WORDS[L["measure"]]["head"], L["orient"], L["disp"], bits(L["head"]))


def post_lines(post: list[dict], venue: str) -> list[dict]:
    items = [x for x in post if x["venue"] == venue and excl0(x["d"]) and x["front"] is not None and x["back"] is not None]
    items.sort(key=lambda x: -abs(x["d"].est))
    out = []
    for x in items[:MAX_POST]:
        lab = f"{x['surf']} {x['dist']}m" if x["region"] == "jra" else f"{x['dist']}m"
        up = x["d"].est > 0
        out.append({"chip": "前残り" if up else "差し",
                    "text": TEXT["post_up" if up else "post_down"].format(c=lab, f=pct(x["front"]), b=pct(x["back"]))})
    return out


def time_line(slot: dict | None, region: str) -> str | None:
    """時計のかかる馬場(良/稍重以上)と、レースが 30 以上の月の中で時計差のいちばん遅い月・速い月。地方はダートだけ。"""
    if not slot:
        return None
    surfs = [s for s in SURFS if s in slot and (region == "jra" or s == "ダート")]
    sides, months = {}, {}
    for s in surfs:
        if slot[s].get("side") in ("良", "稍重以上"):
            sides[s] = slot[s]["side"]
        ms = []
        for mm, c in (slot[s].get("month") or {}).items():
            races, td = num((c or {}).get("races")), num((c or {}).get("tdiff"))
            if races is not None and races >= MIN_MONTH_RACES and td is not None and str(mm).isdigit():
                ms.append((td, int(mm)))
        if len(ms) >= 2:
            ms.sort()
            months[s] = (ms[-1][1], ms[0][1])  # (遅い月, 速い月)
    parts = []
    if sides:
        if len(sides) == 1:
            parts.append(f"{next(iter(sides.values()))}の馬場のほうが時計がかかる。")
        elif len(set(sides.values())) == 1:
            parts.append(f"芝もダートも{sides['芝']}の馬場のほうが時計がかかる。")
        else:
            parts.append(f"芝は{sides['芝']}、ダートは{sides['ダート']}の馬場のほうが時計がかかる。")
    if months:
        if len(months) == 1:
            slow, fast = next(iter(months.values()))
            parts.append(f"月では {slow} 月が遅く、{fast} 月が速い。")
        else:
            parts.append("月では" + "、".join(f"{s}は {months[s][0]} 月が遅く {months[s][1]} 月が速い"
                                            for s in SURFS if s in months) + "。")
    return "".join(parts) or None


def roi_line(recs: list[Rec], region: str) -> str | None:
    """人気の帯の単勝・複勝の回収率で、場 − 基準の区間が 0 をまたがない物だけ。"""
    items = []
    for r in recs:
        if not r.measure.startswith("market:") or r.raw is None:
            continue
        band = BANDS[r.measure.split(":", 1)[1]]
        for bt, k, dk in (("単勝", "win_roi", "diff_win_roi"), ("複勝", "place_roi", "diff_place_roi")):
            roi, d = to_iv(r.raw.get(k)), to_iv(r.raw.get(dk))
            if roi is None or not excl0(d):
                continue
            items.append({"r": r, "band": band, "bt": bt, "roi": roi.est, "d": d.est})
    if not items:
        return None
    best: dict = {}
    for it in items:  # 同じ帯・券種・向きはいちばん広い範囲だけ
        key = (it["band"], it["bt"], sgn(it["d"]))
        cur = best.get(key)
        if cur is None or (it["r"].level, -abs(it["d"])) < (cur["r"].level, -abs(cur["d"])):
            best[key] = it
    comb: dict = {}
    for it in best.values():  # 範囲・帯・向きが同じなら券種を並べる
        comb.setdefault((it["r"].level, it["r"].surf, it["band"], sgn(it["d"])), []).append(it)
    entries = sorted(comb.values(), key=lambda g: -max(abs(i["d"]) for i in g))[:MAX_ROI]
    by_dir: dict = {}
    for g in entries:
        g.sort(key=lambda i: i["bt"] != "単勝")
        b = bits(g[0]["r"])
        txt = fill("{s_no}" + g[0]["band"], 1, 1, b) + "の" + "・".join(f"{i['bt']} {pct(i['roi'])}%" for i in g)
        by_dir.setdefault(sgn(g[0]["d"]), []).append(txt)
    order = [s for s in (sgn(entries[0][0]["d"]), -sgn(entries[0][0]["d"])) if s in by_dir]
    out = []
    for i, s in enumerate(order):
        word = "高い" if s > 0 else "低い"
        tail = f" は、{REGION_JP[region]}のほかの場より{word}。" if i == 0 else f" は{word}。"
        out.append("、".join(by_dir[s]) + tail)
    return "".join(out)


def tag_line(cfg: dict, code: str, key: str) -> str | None:
    """騎手の札(人気以上に来る/人気ほど来ない)。強い順に、4 人までは全員、5 人以上は 3 人と「ほか」。"""
    tags = (cfg.get("tags") or {}).get(code) or {}
    plus, minus = [], []
    for t in tags.values():
        if not isinstance(t, dict) or not t.get("name"):
            continue
        s = num(t.get(key))
        (plus if t.get("sign") == 1 else minus if t.get("sign") == -1 else []).append((-abs(s or 0.0), t["name"]))

    def names(xs):
        xs = [n for _, n in sorted(xs)]
        return "・".join(xs) if len(xs) <= 4 else "・".join(xs[:3]) + " ほか"

    parts = []
    if plus:
        parts.append(f"人気以上に来る: {names(plus)}")
    if minus:
        parts.append(f"人気ほど来ない: {names(minus)}")
    return "/".join(parts) or None


def groups_line(slot: dict | None, region: str) -> str | None:
    if not slot or not slot["passed"]:
        return None
    out = []
    for surf, kind, names in sorted(slot["passed"], key=lambda x: (SURFS.index(x[0]) if x[0] in SURFS else 9,
                                                                    list(KIND_JP).index(x[1]))):
        if not names:
            continue  # 名前が分からない(番号だけ)
        pre = f"{surf}の" if region == "jra" and surf else ""
        out.append(f"{pre}{KIND_JP[kind]}: {'・'.join(names)}")
    return "/".join(out) or None


def build(rd: Reader, tags_cfg: dict, meta: dict, warn) -> dict:
    # カードを出す場 = 枠・位置・人気・タフさ・経験と転入・父と調教師と騎手のどれかに範囲がある場。
    # 時計の表・東西・開催の進みだけにある場(4 場版の全場の時計、東西の参考の中山)は出さない。
    core = {r.venue for r in rd.recs if r.venue != "全場" and r.measure not in ("ew", "meet")} | set(rd.groups)
    venues = sorted((v for v in core if v in CODE_OF), key=lambda v: CODE_OF[v])
    cards = []
    top = []
    for v in venues:
        recs = [r for r in rd.recs if r.venue == v]
        for r in recs:
            r.state = judge(r)
        region, code = REGION_OF[v], CODE_OF[v]
        lines = group_lines([r for r in recs if r.state in SHOWN])
        views: dict = {}
        for r in recs:
            if r.state != "S?":
                views.setdefault(WORDS[r.measure]["view"], set()).add("S1" if r.state in SHOWN else r.state)
        nodiff = [VIEW_WORD[x] for x in VIEW_WORD if x in views and not (views[x] & {"S1", "S2"})]
        g = rd.groups.get(v)
        if g:  # 数えたが、どの芝ダでも通らなかった種類(地方の父のように数だけの種類は入れない)
            miss = [k for k in KIND_JP if k in g["counted"] and not any(p[1] == k for p in g["passed"])]
            if miss:
                nodiff.append("この場だけ得意な" + "・".join(KIND_JP[k] for k in miss))
        odds_lines = [L for L in lines if L["measure"] != "meet"]  # 見出しは見込みとの差の行から(開催の進みは変わり幅)
        head = head_sentence(odds_lines[0]) + "。" if odds_lines else TEXT["none"].format(v=v)
        lines = odds_lines + [L for L in lines if L["measure"] == "meet"]  # 開催の進みの行はカードの後ろに
        surfs = sorted({r.surf for r in recs if r.surf} | {s for s in (rd.time.get(v) or {})},
                       key=lambda s: SURFS.index(s) if s in SURFS else 9)
        if region == "nar":
            surfs = [s for s in surfs if s == "ダート"] or ["ダート"]
        cfg = tags_cfg.get(region) or {}
        cards.append({
            "code": code, "name": v, "region": region, "surfs": surfs, "head": head,
            "lines": [build_line(L, rd) for L in lines],
            "post": post_lines(rd.post, v),
            "time": time_line(rd.time.get(v), region),
            "roi": roi_line(recs, region),
            "nodiff": "・".join(nodiff) + "。" if nodiff else None,
            "groups": groups_line(g, region),
            "tags": tag_line(cfg, code, "eb_pt" if region == "jra" else "shrunk") if cfg else None,
        })
        top += [{"code": code, "name": v, "cls": bl["cls"], "val": bl["val"], "text": bl["text"], "s": bl["s"]}
                for bl in cards[-1]["lines"] if bl.get("measure") != "meet"]
    top.sort(key=lambda x: -x["s"])
    commons = {}
    for region in ("jra", "nar"):
        base = [r for r in rd.recs if r.venue == "全場" and r.region == region]
        if not base:
            continue
        for r in base:
            r.state = judge_base(r)
        items = []
        for L in group_lines([r for r in base if r.state in SHOWN]):
            h, k = L["head"], L["k"]
            first = f"{REGION_JP[region]}全体 {fmt(L['disp'])}" if h.level == 0 else f"{REGION_JP[region]}の{scope_label(h)} {fmt(L['disp'])}"
            rest = "・".join(f"{scope_label(n)} {fmt(n.v.est * k)}" for n in L["notes"])
            halves = sorted({rd.half_text(x) for x in [h] + L["notes"] if x.state == "S1h"})
            tail = "".join(f"。{x}" for x in [rest] + halves if x)
            items.append(head_sentence(L) + f"({first}{tail})")
        commons[region] = items
    regions = [r for r in ("jra", "nar") if any(c["region"] == r for c in cards) or r in commons]
    return {"cards": cards, "commons": commons, "regions": regions, "meta": meta, "top": top[:10]}


# ============================================================
# html
# ============================================================

CSS = """
/* 1 列の読み物。場ごとに 1 枚、数字はオッズの見込みとの差(ポイント)を色で(来る = 緑、来ない = 赤) */
:root {
  --bg: #f6f7f5;
  --paper: #ffffff;
  --ink: #1d2320;
  --sub: #5d6862;
  --line: #dfe4e0;
  --turf: #2f7d4f;
  --dirt: #9a6a3a;
  --up: #1f7a4a;
  --up-bg: #e3f3ea;
  --down: #b23a3a;
  --down-bg: #f8e6e6;
  --flat: #6b7470;
  --flat-bg: #eef0ee;
  --bar: #c9d3cd;
  --bar-hi: #2f7d4f;
  --font-body: "Noto Sans JP", "Hiragino Sans", "Yu Gothic UI", "Meiryo", sans-serif;
  --font-head: "Zen Kaku Gothic New", "Noto Sans JP", "Hiragino Sans", sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #121614; --paper: #1a201d; --ink: #e8ece9; --sub: #a3aea8; --line: #2c3430;
    --turf: #6cc28f; --dirt: #d9a46e; --up: #7fd6a4; --up-bg: #1d3328; --down: #f09a9a; --down-bg: #3a2222;
    --flat: #a3aea8; --flat-bg: #242b27; --bar: #3a4540; --bar-hi: #6cc28f; color-scheme: dark;
  }
}
:root[data-theme="dark"] {
  --bg: #121614; --paper: #1a201d; --ink: #e8ece9; --sub: #a3aea8; --line: #2c3430;
  --turf: #6cc28f; --dirt: #d9a46e; --up: #7fd6a4; --up-bg: #1d3328; --down: #f09a9a; --down-bg: #3a2222;
  --flat: #a3aea8; --flat-bg: #242b27; --bar: #3a4540; --bar-hi: #6cc28f; color-scheme: dark;
}
* { box-sizing: border-box; }
[hidden] { display: none !important; }
body {
  background: var(--bg); color: var(--ink); font-family: var(--font-body); font-size: 15px; line-height: 1.7;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  padding-block: 20px 40px;
}
main { max-width: 680px; margin: 0 auto; display: grid; gap: 22px; }
h1, h2, h3 { font-family: var(--font-head); text-wrap: balance; margin: 0; line-height: 1.35; }
h1 { font-size: 26px; font-weight: 900; letter-spacing: 0.02em; }
.lead { color: var(--sub); margin: 6px 0 0; font-size: 14px; }
.legend { display: flex; flex-wrap: wrap; gap: 8px 14px; font-size: 13px; color: var(--sub); margin-top: 10px; }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.jump { display: grid; gap: 8px; margin-top: 14px; }
.seg { display: inline-flex; justify-self: start; gap: 4px; padding: 3px; border: 1px solid var(--line); border-radius: 999px; background: var(--paper); }
.seg button { font: inherit; font-size: 14px; font-weight: 700; color: var(--sub); background: transparent; border: 0; border-radius: 999px; padding: 3px 18px; cursor: pointer; }
.seg button[aria-pressed="true"] { background: var(--turf); color: var(--paper); }
.venues { display: flex; flex-wrap: wrap; gap: 4px 12px; margin: 0; font-size: 14px; }
.venues .rg { color: var(--sub); font-weight: 700; }
.venues a { color: var(--ink); text-decoration: underline; text-decoration-color: var(--line); text-underline-offset: 3px; }
.venue, .common, .summary { background: var(--paper); border: 1px solid var(--line); border-radius: 14px; padding: 18px 16px 14px; display: grid; gap: 12px; min-width: 0; scroll-margin-top: 12px; }
.venue-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.venue-head h2 { font-size: 22px; font-weight: 900; }
.common h2, .summary h2 { font-size: 19px; font-weight: 900; }
.tag { font-size: 12px; font-weight: 700; padding: 1px 8px; border-radius: 999px; border: 1px solid currentColor; }
.tag.turf { color: var(--turf); }
.tag.dirt { color: var(--dirt); }
.one { font-weight: 700; margin: 0; }
ul.facts { list-style: none; padding: 0; margin: 0; display: grid; gap: 8px; }
ul.facts li { display: grid; grid-template-columns: 4.6em 1fr; gap: 10px; align-items: start; }
ul.facts li > div { min-width: 0; }
.pt { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 14px; text-align: center; border-radius: 8px; padding: 2px 0; }
.pt.up { color: var(--up); background: var(--up-bg); }
.pt.down { color: var(--down); background: var(--down-bg); }
.pt.flat { color: var(--flat); background: var(--flat-bg); font-weight: 500; font-size: 12px; }
.vs { color: var(--sub); font-size: 13px; }
.note { color: var(--sub); font-size: 13px; margin: 0; }
.jockeys { font-size: 13px; color: var(--sub); border-top: 1px dashed var(--line); padding-top: 10px; margin: 0; }
.jockeys + .jockeys { border-top: 0; padding-top: 0; }
.jockeys b { color: var(--ink); font-weight: 500; }
.common ul { margin: 0; padding-left: 1.2em; display: grid; gap: 6px; }
.foot { color: var(--sub); font-size: 12px; text-align: center; margin: 0; }
"""

JS = """
(function () {
  var seg = document.querySelector('.seg');
  if (!seg) return;
  var btns = seg.querySelectorAll('button[data-show]');
  var parts = document.querySelectorAll('[data-region]');
  function show(reg) {
    for (var i = 0; i < parts.length; i++) parts[i].hidden = parts[i].getAttribute('data-region') !== reg;
    for (var j = 0; j < btns.length; j++) btns[j].setAttribute('aria-pressed', String(btns[j].getAttribute('data-show') === reg));
  }
  function fromHash() {
    var id = decodeURIComponent(location.hash.slice(1));
    var el = id ? document.getElementById(id) : null;
    if (el && el.getAttribute('data-region')) { show(el.getAttribute('data-region')); el.scrollIntoView(); return true; }
    return false;
  }
  for (var k = 0; k < btns.length; k++) btns[k].addEventListener('click', function () { show(this.getAttribute('data-show')); });
  seg.hidden = false;
  if (!fromHash()) show(btns[0].getAttribute('data-show'));
  window.addEventListener('hashchange', fromHash);
})();
"""


def e(s) -> str:
    return html.escape(str(s), quote=True)


def render(model: dict) -> str:
    meta = model["meta"]
    out = [f"<title>{e(TEXT['title'])}</title>",
           '<meta name="claude:viewport-fit-sides" content="cover">',
           '<link rel="preconnect" href="https://fonts.googleapis.com">',
           '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
           '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400;500;700'
           '&family=Zen+Kaku+Gothic+New:wght@700;900&display=swap">',
           f"<style>{CSS}</style>", "", "<main>", "  <header>",
           f"    <h1>{e(TEXT['title'])}</h1>",
           f'    <p class="lead">{e(TEXT["lead"])}</p>',
           '    <div class="legend">',
           '      <span><b class="pt up">&nbsp;+3.0&nbsp;</b>見込みより来る</span>',
           f'      <span><b class="pt down">&nbsp;{MINUS}3.0&nbsp;</b>見込みより来ない</span>',
           '      <span><b class="pt flat">&nbsp;差なし&nbsp;</b>はっきりした差は無い</span>',
           "    </div>",
           '    <nav class="jump" aria-label="場の一覧">']
    regions = model["regions"]
    if len(regions) > 1:
        out.append('      <div class="seg" role="group" aria-label="地域" hidden>')
        for i, r in enumerate(regions):
            out.append(f'        <button type="button" data-show="{r}" aria-pressed="{"true" if i == 0 else "false"}">'
                       f'{REGION_JP[r]}</button>')
        out.append("      </div>")
    for r in regions:
        links = " ".join(f'<a href="#v-{c["code"]}">{e(c["name"])}</a>' for c in model["cards"] if c["region"] == r)
        out.append(f'      <p class="venues" data-region="{r}"><span class="rg">{REGION_JP[r]}</span> {links}</p>')
    out += ["    </nav>", "  </header>", ""]
    if model.get("top"):  # 地域の切り替えに関わらず出す(data-region を付けない)
        out += ['  <section class="venue" aria-labelledby="s-top">',
                f'    <div class="venue-head"><h2 id="s-top">{e(TEXT["top_h"])}</h2></div>',
                f'    <p class="one">{e(TEXT["top_note"])}</p>',
                '    <ul class="facts">']
        for t in model["top"]:
            out.append(f'      <li><span class="pt {t["cls"]}">{e(t["val"])}</span>'
                       f'<div><a href="#v-{t["code"]}">{e(t["name"])}</a> {e(t["text"])}。</div></li>')
        out += ["    </ul>", "  </section>", ""]

    def flat(chip, text):
        return f'      <li><span class="pt flat">{e(chip)}</span><div>{e(text)}</div></li>'

    for r in regions:
        for c in (x for x in model["cards"] if x["region"] == r):
            tags = "".join(f'<span class="tag {"turf" if s == "芝" else "dirt"}">{e(s)}</span>' for s in c["surfs"])
            out += [f'  <section class="venue" id="v-{c["code"]}" data-region="{r}" aria-labelledby="h-{c["code"]}">',
                    f'    <div class="venue-head"><h2 id="h-{c["code"]}">{e(c["name"])}</h2>{tags}</div>',
                    f'    <p class="one">{e(c["head"])}</p>',
                    '    <ul class="facts">']
            for L in c["lines"]:
                body = e(L["text"]) + "。"
                if L["notes"]:
                    body += "・".join(f"{e(p)} <b>{e(v)}</b>" for p, v in L["notes"]) + "。"
                if L["vs"]:
                    body += f'<span class="vs">{e(L["vs"])}</span>'
                out.append(f'      <li><span class="pt {L["cls"]}">{e(L["val"])}</span><div>{body}</div></li>')
            for p in c["post"]:
                out.append(flat(p["chip"], p["text"]))
            if c["time"]:
                out.append(flat("時計", c["time"]))
            if c["roi"]:
                out.append(flat("回収率", c["roi"]))
            if c["nodiff"]:
                out.append(flat("差なし", c["nodiff"]))
            out.append("    </ul>")
            if c["groups"]:
                out.append(f'    <p class="jockeys"><b>この場だけ得意</b> {e(c["groups"])}</p>')
            if c["tags"]:
                out.append(f'    <p class="jockeys"><b>騎手</b>(今の札){e(c["tags"])}</p>')
            out += ["  </section>", ""]
        if r in model["commons"]:
            items = model["commons"][r] or [TEXT["common_none"]]
            out += [f'  <section class="common" data-region="{r}" aria-labelledby="s-common-{r}">',
                    f'    <h2 id="s-common-{r}">{e(TEXT["common_h"].format(r=REGION_JP[r]))}</h2>',
                    f'    <p class="note">{e(TEXT["common_note"])}</p>',
                    "    <ul>"] + [f"      <li>{e(x)}</li>" for x in items] + ["    </ul>", "  </section>", ""]
    foot = TEXT["roi_foot"]
    if meta.get("window"):
        foot += meta["window"]
    out.append(f'  <p class="foot">{e(foot)}</p>')
    if meta.get("detail"):
        out.append(f'  <p class="foot">{e(meta["detail"])}</p>')
    out += ["</main>", f"<script>{JS}</script>", ""]
    return "\n".join(out)


# ============================================================
# 入口
# ============================================================

def fmt_period(p) -> str | None:
    try:
        s, t = str(p[0]), str(p[1])
        ys, ms, ye, me = int(s[:4]), int(s[5:7]), int(t[:4]), int(t[5:7])
    except (TypeError, ValueError, IndexError):
        return None
    return f"{ys}〜{ye} 年" if ms == 1 and me == 12 else f"{ys} 年 {ms} 月〜{ye} 年 {me} 月"


def page_meta(raw: dict) -> dict:
    """窓と試した本数をフッターの言葉に(どれも json から)。"""
    periods = None
    for t in ("gate", "market", "tough", "groups"):
        p = ((raw.get(t) or {}).get("meta") or {}).get("periods")
        if isinstance(p, dict):
            periods = p
            break
    meta = {}
    if periods:
        w = [f"{REGION_JP[r]} {fmt_period(periods[r])}" for r in ("jra", "nar") if r in periods and fmt_period(periods[r])]
        if w:
            meta["window"] = "・".join(w) + "のレースで数えた数字。"
    detail = []
    ev = ((raw.get("experience") or {}).get("meta") or {}).get("eval")
    if isinstance(ev, dict):
        w = [f"{REGION_JP[r]} {fmt_period(ev[r])}" for r in ("jra", "nar") if r in ev and fmt_period(ev[r])]
        if w:
            detail.append("この場の経験・転入は " + "・".join(w) + "。")
    n = []
    for t in TOOLS:
        d = raw.get(t)
        if not isinstance(d, dict):
            continue
        x = (d.get("meta") or {}).get("n_tried", d.get("n_tried"))
        if isinstance(x, int):
            n.append(f"{TOOL_JP[t]} {x}")
    if n:
        detail.append("数えた数字の本数: " + "・".join(n) + "(どの数字もこの中の 1 本)。")
    meta["detail"] = "".join(detail)
    return meta


def load(in_dir: Path, warn) -> dict:
    raw = {}
    for t in TOOLS:
        p = in_dir / f"{t}.json"
        if not p.exists():
            warn(f"{p} が無い。{TOOL_JP[t]}は数えていない扱いにする")
            continue
        try:
            raw[t] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as ex:
            warn(f"{p} を読めない({ex})。{TOOL_JP[t]}は数えていない扱いにする")
    return raw


def load_tags(config_dir: Path, warn) -> dict:
    out = {}
    for region, name in (("jra", "central_jockey_track.json"), ("nar", "nar_jockey_track.json")):
        p = config_dir / name
        try:
            out[region] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as ex:
            warn(f"騎手の札 {p} を読めない({ex})。札の行を出さない")
    return out


def diagnose(rd: Reader, warn) -> None:
    """道具 × 場ごとの読めた範囲の数と状態を出す(全部 0 なら作りが合っていない)。"""
    rows: dict = {}
    for r in rd.recs:
        key = (r.tool, r.venue)
        rows.setdefault(key, {"n": 0})
        rows[key]["n"] += 1
        st = r.state or "カードなし"  # カードを出さない場(東西の参考の中山など)は線を当てない
        rows[key][st] = rows[key].get(st, 0) + 1
    print("[karte_page] 道具 × 場: 範囲の数(S1 線を通った・S1h 片方だけで通った・S2 地域と同じ・S3 差なし・S? 読めない)",
          file=sys.stderr)
    for tool in TOOLS:
        if tool == "groups":
            continue  # 父・調教師・騎手は下に別の行で出す
        vs = sorted({v for (t, v) in rows if t == tool}, key=lambda v: CODE_OF.get(v, "00"))
        if not vs:
            print(f"  {tool}: 0 件", file=sys.stderr)
            continue
        cells = []
        for v in vs:
            c = rows[(tool, v)]
            st = " ".join(f"{s}={c[s]}" for s in ("S1", "S1h", "S2", "S3", "S?", "カードなし") if c.get(s))
            cells.append(f"{v} {c['n']}({st})")
        print(f"  {tool}: " + "/".join(cells), file=sys.stderr)
    if rd.groups:
        cells = [f"{v} 数えた{len(g['counted'])}・通った{len(g['passed'])}"
                 for v, g in sorted(rd.groups.items(), key=lambda kv: CODE_OF.get(kv[0], "00"))]
        print("  groups(父・調教師・騎手の種類): " + "/".join(cells), file=sys.stderr)
    if rd.time:
        print(f"  時計の表: {len(rd.time)} 場(月の表あり {sum(1 for s in rd.time.values() for x in s.values() if x.get('month'))} 芝ダ)",
              file=sys.stderr)
    if rd.going_skipped:
        print(f"  枠の馬場で分けた範囲(良・稍重以上)は使わない: {rd.going_skipped} 件", file=sys.stderr)
    for tool, names in rd.skipped.items():
        warn(f"{tool}: 範囲の名前を読めずに飛ばした {len(names)} 件(例 {names[:3]})")
    for v, surf, kind, ids in rd.id_only:
        warn(f"{v} {surf}の{KIND_JP[kind]}はこの場だけの得意が続く向きだが、json に名前が無く番号だけ {ids}。"
             f"ページに載せていない(--names で番号 → 名前の表を渡すと載る)")
    q = [r for r in rd.recs if r.state == "S?" and r.venue != "全場"]
    if q:
        ex = sorted({f"{r.tool}:{r.venue}:{scope_label(r)}" for r in q})[:6]
        warn(f"場 − 基準などが読めずに数えていない扱いにした範囲 {len(q)} 件(例 {ex})")


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    here = Path(__file__).resolve()
    ap = argparse.ArgumentParser(description="phase299 場のカルテのページを json から作る")
    ap.add_argument("--in", dest="in_dir", required=True, help="7 本の json のフォルダ")
    ap.add_argument("--out", dest="out", required=True, help="書き出す html のパス")
    ap.add_argument("--config", dest="config", default=str(here.parents[2] / "config"),
                    help="騎手の札の設定のフォルダ(既定はこのリポジトリの config)")
    ap.add_argument("--names", dest="names", default=None,
                    help="番号 → 名前 の json({\"2010105827\": \"名前\", ...})。父は json に番号しか無いので、渡したときだけ載せる")
    a = ap.parse_args(argv)

    def warn(msg):
        print(f"[karte_page] 注意: {msg}", file=sys.stderr)

    raw = load(Path(a.in_dir), warn)
    if not raw:
        warn("json が 1 本も無いので作らない")
        return 1
    names = {}
    if a.names:
        try:
            names = {str(k): str(v) for k, v in json.loads(Path(a.names).read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError) as ex:
            warn(f"--names の {a.names} を読めない({ex})。番号だけの物は載せない")
    rd = Reader(raw, warn, names).run()
    model = build(rd, load_tags(Path(a.config), warn), page_meta(raw), warn)
    diagnose(rd, warn)
    out = Path(a.out)
    out.write_text(render(model), encoding="utf-8")
    n_feat = sum(len(c["lines"]) for c in model["cards"])
    print(f"[karte_page] {out} に書いた: 場 {len(model['cards'])}・特徴の行 {n_feat}・"
          f"共通の欄 {', '.join(f'{REGION_JP[r]} {len(v)}' for r, v in model['commons'].items())}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
