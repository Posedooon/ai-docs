"""重賞の傾向メモ(phase81、reports/phase81_graded_race_trends_design.md)。記述の集計だけ・検定なし・表示だけ。

- 対象: 格付けが G1〜G3 の平地のレース(格付けは graded_master の表。今週のレースは同じ名前の過去の回の格付けで判定)。
- 過去の回: 同じレース名・格付けが G1〜G3・2020〜2025 だけ(2026-01〜09 は取り置き、2026-10 以降は進行中の
  Forward の期間なので入れない。レビュー 2026-10-22)・対象のレースの日付より前だけ。
- 主の集計は今年と同じ場・面・距離の回。違う回は件数だけ別に出す。
- 予想の確率・本命・買い目・見送りは変えない。
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date as _date

import graded_master as gm

FIRST, LAST = "2020-01-01", "2025-12-31"  # 集計に入れる期間(両端を含む)
FACTORS = [("waku", "枠"), ("prev_class", "前走の格"), ("prev_race", "前走のレース"), ("prev_finish", "前走の着順"),
           ("surface_change", "芝ダ"), ("dist_change", "距離"), ("interval", "間隔"),
           ("sire", "父"), ("dam_sire", "母父"), ("jockey", "騎手")]
NAME_FACTORS = ("sire", "dam_sire", "jockey")
NOTE = ("同じレース名の過去の回(2020〜2025)の記述の集計。検定はしていない。回数が少ないので偶然の偏りを含む。"
        "2026 年の回は入れていない。予想の確率・本命・買い目・見送りには使っていない")


@dataclass
class Race:
    rid: str
    date: str
    name: str | None
    surface: str | None
    distance: int | None
    conditions: str | None

    @property
    def tcode(self) -> str:  # 場は race_id の 5〜6 桁目(races.track_name は空のことがある)
        return self.rid[4:6]


@dataclass
class Trend:
    factor: str
    cat: str
    kind: str  # "多" / "少"
    k: int  # 3 着内の該当
    n: int  # 出走の該当
    K: int  # 3 着内の総数
    N: int  # 出走の総数

    @property
    def expected(self) -> float:
        return self.n * self.K / self.N if self.N else 0.0


@dataclass
class Info:
    grade: str
    runs: list = field(default_factory=list)  # 主の回の要約 [(年, 場, 面距離, 1番人気の着順, 3着内の最低人気, 頭数)]
    other: list = field(default_factory=list)  # 場・面・距離が違う回の要約
    n_unknown: int = 0  # 同じ名前で格付けを確認できない回
    trends: list = field(default_factory=list)
    hits: dict = field(default_factory=dict)  # horse_id -> [Trend]


def _waku(frame) -> str | None:
    if not frame:
        return None
    f = int(frame)
    return "1〜3枠" if f <= 3 else ("4〜6枠" if f <= 6 else "7〜8枠")


def _finish_band(fin) -> str:
    if not fin:
        return "不明"
    return "1〜3着" if fin <= 3 else ("4〜9着" if fin <= 9 else "10着以下")


def _interval(d1: str, d0: str) -> str:
    days = (_date.fromisoformat(d1) - _date.fromisoformat(d0)).days
    return "中3週以内" if days <= 28 else ("中4〜9週" if days <= 70 else "中10週以上")


class Index:
    """races・entries(keiba_hist.db・keiba.db)と血統(keiba_extra.db)を読み取り専用で読み込む。"""

    def __init__(self, conns, extra=None, grades: dict | None = None):
        self.races: dict[str, Race] = {}
        self.entries: dict[str, list] = defaultdict(list)
        self.by_horse: dict[str, list] = defaultdict(list)
        self.jname: dict[str, str] = {}
        for conn in conns:
            for r in conn.execute("select race_id, date, race_name, surface, distance_m, conditions from races"):
                self.races[r[0]] = Race(*r)
            for rid, hid, pp, jid, jn, fin, pop in conn.execute(
                    "select race_id, horse_id, post_position, jockey_id, jockey_name, finish_position, popularity from entries"):
                self.entries[rid].append((hid, pp, jid, fin, pop))
                if jid and jn:
                    self.jname[jid] = jn
        for rid, rows in self.entries.items():
            race = self.races.get(rid)
            if race is None or not race.date:
                continue
            for hid, _pp, _j, fin, _pop in rows:
                if hid and fin:  # 取消・除外・中止は前走にしない
                    self.by_horse[hid].append((race.date, rid, fin))
        for v in self.by_horse.values():
            v.sort()
        self.ped: dict[str, tuple] = {}
        if extra is not None:
            for hid, s, ds in extra.execute("select horse_id, sire_name, dam_sire_name from pedigree"):
                self.ped[hid] = (s, ds)
        self.grades = grades or {}
        self.by_name: dict[str, list] = defaultdict(list)
        for r in self.races.values():
            if r.name:
                self.by_name[r.name].append(r)

    def grade_for(self, name: str | None, date: str) -> str | None:
        """同じ名前の回の格付け(その日以前で最も新しい、格付けを確認できる回)。G1〜G3 でなければ None。"""
        known = sorted((r.date, self.grades[r.rid]) for r in self.by_name.get(name or "", [])
                       if r.rid in self.grades and r.date and r.date <= date)
        return known[-1][1] if known and known[-1][1] in gm.GRADED else None

    def prev_of(self, hid: str, date: str):
        prev = None
        for d, rid, fin in self.by_horse.get(hid, []):
            if d >= date:
                break
            prev = (d, rid, fin)
        return prev

    def factors(self, hid: str | None, date: str, surface: str | None, distance: int | None, frame, jockey_id) -> dict:
        f = {"waku": _waku(frame)}
        prev = self.prev_of(hid, date) if hid else None
        if prev:
            d0, rid0, fin0 = prev
            r0 = self.races[rid0]
            cls = gm.class_of(self.grades.get(rid0), r0.conditions)
            f["prev_class"] = cls
            f["prev_race"] = r0.name if cls in ("G1", "G2", "G3", "L・OP") else None
            f["prev_finish"] = _finish_band(fin0)
            if r0.surface in ("芝", "ダート") and surface:
                f["surface_change"] = "芝ダ替わり" if r0.surface != surface else "前走と同じ面"
            if r0.distance and distance:
                dd = distance - r0.distance
                f["dist_change"] = "延長" if dd >= 200 else ("短縮" if dd <= -200 else "前走と同程度")
            f["interval"] = _interval(date, d0)
        s, ds = self.ped.get(hid, (None, None)) if hid else (None, None)
        f["sire"], f["dam_sire"] = s, ds
        f["jockey"] = self.jname.get(jockey_id) if jockey_id else None
        return {k: v for k, v in f.items() if v and v != "不明"}

    def info(self, name: str | None, date: str, tcode: str | None, surface: str | None, distance: int | None) -> Info | None:
        """tcode は場のコード(race_id の 5〜6 桁目)。"""
        if surface not in ("芝", "ダート"):
            return None
        grade = self.grade_for(name, date)
        if grade is None:
            return None
        out = Info(grade)
        main, top3_by = [], defaultdict(set)
        for r in sorted(self.by_name[name], key=lambda x: x.date or ""):
            if not r.date or r.date >= date or not (FIRST <= r.date <= LAST):
                continue
            if r.rid not in self.grades:
                out.n_unknown += 1
                continue
            if self.grades[r.rid] not in gm.GRADED:
                continue
            rows = [x for x in self.entries.get(r.rid, []) if x[3]]
            if not rows:
                continue
            fav = next((x[3] for x in rows if x[4] == 1), None)
            low = max((x[4] or 0 for x in rows if x[3] <= 3), default=None)
            summary = (r.date[:4], r.tcode, f"{r.surface}{r.distance}m", fav, low, len(rows))
            same = (r.tcode, r.surface, r.distance) == (tcode, surface, distance)
            (out.runs if same else out.other).append(summary)
            if same:
                main.append((r, rows))
        counts: dict = defaultdict(lambda: [0, 0])
        K = N = 0
        for r, rows in main:
            for hid, pp, jid, fin, _pop in rows:
                f = self.factors(hid, r.date, r.surface, r.distance, pp, jid)
                N += 1
                K += fin <= 3
                for fac, cat in f.items():
                    c = counts[(fac, cat)]
                    c[0] += fin <= 3
                    c[1] += 1
                    if fin <= 3:
                        top3_by[(fac, cat)].add(hid)
        for (fac, cat), (k, n) in counts.items():
            t = Trend(fac, cat, "", k, n, K, N)
            if fac in NAME_FACTORS:
                ok = k >= 2 and k >= 1.5 * t.expected and (fac == "jockey" or len(top3_by[(fac, cat)]) >= 2)
                t.kind = "多" if ok else ""
            elif k >= 3 and k >= 1.5 * t.expected:
                t.kind = "多"
            elif t.expected >= 3 and k <= 0.5 * t.expected:
                t.kind = "少"
            if t.kind:
                out.trends.append(t)
        order = [f for f, _ in FACTORS]
        out.trends.sort(key=lambda t: (order.index(t.factor), t.kind, -t.k))
        return out

    def hits(self, info: Info, horses: list, date: str, surface: str | None, distance: int | None) -> dict:
        """今回の馬(horse_id, 枠, jockey_id)のうち、表示する傾向に当たる物。"""
        out = {}
        for hid, frame, jid in horses:
            f = self.factors(hid, date, surface, distance, frame, jid)
            hit = [t for t in info.trends if f.get(t.factor) == t.cat]
            if hit:
                out[hid] = hit
        return out


def label(t: Trend) -> str:
    pre = {"prev_class": "前走", "prev_race": "前走 ", "prev_finish": "前走", "dist_change": "距離",
           "sire": "父 ", "dam_sire": "母父 "}.get(t.factor, "")
    return f"{pre}{t.cat}{'↑' if t.kind == '多' else '↓'}"


def detail(t: Trend) -> str:
    return f"3着内 {t.K}頭中 {t.k}頭(出走 {t.N}頭中 {t.n}頭・割合から見込む数 {t.expected:.1f}頭)"


def tag_html(t: Trend, esc) -> str:
    cls = "blue" if t.kind == "多" else "warn"
    return f"<span class='tag {cls}' title='{esc('重賞の傾向(参考・未検証): ' + detail(t))}'>{esc(label(t))}</span>"


def section_html(info: Info | None, names: dict, esc) -> str:
    """レース詳細の「重賞の傾向(参考)」。names は horse_id -> 馬名。"""
    if info is None:
        return ""
    head = f"<section class='info' style='margin-top:14px'><h3>重賞の傾向(参考・{esc(info.grade)})</h3>"
    foot = f"<p class='note'>{esc(NOTE)}</p></section>"
    if not info.runs:
        extra = f"(場・面・距離の違う回 {len(info.other)} 回)" if info.other else ""
        return head + f"<p>今年と同じ条件の過去の回がない{esc(extra)}</p>" + foot
    span = f"{info.runs[0][0]}〜{info.runs[-1][0]}" if len(info.runs) > 1 else info.runs[0][0]
    parts = [f"<p>同じ場・距離の過去の回: {span} の {len(info.runs)} 回"
             + (f"(ほかに条件の違う回 {len(info.other)} 回は数えていない)" if info.other else "")
             + (f"(格付けを確認できない回 {info.n_unknown} 回)" if info.n_unknown else "") + "</p>"]
    runs = " / ".join(f"{y}: 1番人気 {str(fav) + '着' if fav else '—'}・3着内の最低 {str(low) + '番人気' if low else '—'}"
                      for y, _tr, _sd, fav, low, _n in info.runs)
    parts.append(f"<p class='note'>{esc(runs)}</p>")
    if not info.trends:
        parts.append("<p><b>目立つ偏りなし</b>(表示の基準に当たる物がない)</p>")
    else:
        lines = []
        for t in info.trends:
            who = [names.get(h, h) for h, ts in info.hits.items() if t in ts]
            lines.append(f"<div>{tag_html(t, esc)} {esc(detail(t))}"
                         + (f" ・今回: {esc('、'.join(who))}" if who else "") + "</div>")
        parts.append("".join(lines))
    return head + "".join(parts) + foot
