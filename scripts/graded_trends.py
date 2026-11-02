"""重賞の傾向メモ(phase81、reports/phase81_graded_race_trends_design.md)。記述の集計だけ・検定なし・表示だけ。

- 対象: 格付けが G1〜G3 の平地のレース(格付けは graded_master の表。今週のレースは同じ名前の過去の回の格付けで判定)。
- 過去の回: 同じレース名・格付けが G1〜G3・2020〜2025 だけ(2026-01〜09 は取り置き、2026-10 以降は進行中の
  Forward の期間なので入れない。レビュー 2026-10-22)・対象のレースの日付より前だけ。
- 主の集計は今年と同じ場・面・距離で、月が ±1 以内の回。違う回は件数だけ別に出す。
- レース名は config/graded_aliases.json で今の名前にそろえる(冠名・正式名・改称)。
- 予想の確率・本命・買い目・見送りは変えない。
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from dataclasses import dataclass, field
from datetime import date as _date

import graded_master as gm

FIRST, LAST = "2000-01-01", "2025-12-31"  # 集計に入れる期間(両端を含む)。2019 以前は keiba_graded.db(phase82)
FIRST_EXISTING = "2020-01-01"  # 既存の DB(keiba_hist・keiba)の始まり
RECENT = 6  # 「直近」の回数
ALIASES = Path(__file__).resolve().parents[1] / "config" / "graded_aliases.json"


def load_aliases(path: Path = ALIASES) -> dict[str, str]:
    """昔の名前・表記ゆれ -> 今の名前(config/graded_aliases.json)。"""
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {v: k for k, vs in d.items() if not k.startswith("_") for v in vs}


_CANON = load_aliases()


def canon(name: str | None) -> str | None:
    return _CANON.get(name, name) if name else name


def _month_near(d1: str, d2: str) -> bool:
    """月の差が ±1 以内(12 月と 1 月は隣)。同じ名前でも時期が変わった回(府中牝馬S など)を分ける。"""
    a, b = int(d1[5:7]), int(d2[5:7])
    return min(abs(a - b), 12 - abs(a - b)) <= 1


FACTORS = [("pop", "人気"), ("waku", "枠"), ("umaban", "馬番"), ("prev_class", "前走の格"), ("prev_race", "前走のレース"),
           ("prev_finish", "前走の着順"), ("surface_change", "芝ダ"), ("dist_change", "距離"), ("interval", "間隔"),
           ("layoff", "休み明け"), ("career", "キャリア"), ("repeat", "このレースの経験"), ("course", "同じコースの経験"),
           ("sire", "父"), ("sire_line", "父の父"), ("dam_sire", "母父"), ("jockey", "騎手"),
           # 取り直しの列(phase82 5.4、2019 以前の重賞だけ。事後の確認用)
           ("sex", "性"), ("age", "年齢"), ("weight", "斤量"), ("affiliation", "東西"), ("body_weight", "馬体重"),
           ("bw_diff", "馬体重の増減"), ("prev_style", "前走の脚質"), ("prev_margin", "前走の着差"),
           ("prev_pop_gap", "前走の人気と着順"), ("jockey_change", "乗り替わり")]
NAME_FACTORS = ("sire", "sire_line", "dam_sire", "jockey")
LAYOFF_DAYS = 71  # 中10週以上を休み明けとする(間隔の区分と同じ)
# サイトに出す項目(phase81 の 10 項目、父・母父・騎手は ↑ だけ)。phase82 5.3 で足した項目は事後の確認だけに使う(ユーザー 2026-10-23「表示は今のまま」)
SITE_FACTORS = ("waku", "prev_class", "prev_race", "prev_finish", "surface_change", "dist_change", "interval", "sire", "dam_sire", "jockey")


def site_visible(t) -> bool:
    return t.factor in SITE_FACTORS and not (t.factor in NAME_FACTORS and t.kind == "少")
NOTE = ("同じレース名の過去の回(2000〜2025、同じ場・面・距離で同じ時期の回だけ)の記述の集計。検定はしていない。回数が少ないので偶然の偏りを含む。"
        "古い回はコースの改修などで今と条件が違うことがある。2026 年の回は入れていない。馬の印は全期間と直近の傾向(同じ区分は全期間を優先)。"
        "予想の確率・本命・買い目・見送りには使っていない。"
        "過去の確認(2006〜2019、phase82 5.2)では、人気を考えると差は小さい(タグの馬の 3 着内率は同じ人気の帯より ±1〜2pt 程度)")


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
    name: str | None = None  # 名前(対応表でそろえた物)
    tcode: str | None = None
    trends: list = field(default_factory=list)  # 全期間
    recent: list | None = None  # 直近 RECENT 回(回数が RECENT 以下なら None = 全期間と同じ)
    hits: dict = field(default_factory=dict)  # horse_id -> [Trend](全期間の傾向)
    cands: dict = field(default_factory=dict)  # horse_id -> [重賞の候補の ID](phase95、サイトの印)


def _waku(frame) -> str | None:
    if not frame:
        return None
    f = int(frame)
    return "1〜3枠" if f <= 3 else ("4〜6枠" if f <= 6 else "7〜8枠")


def _finish_band(fin) -> str:
    if not fin:
        return "不明"
    return "1〜3着" if fin <= 3 else ("4〜9着" if fin <= 9 else "10着以下")


def _secs(t: str | None) -> float | None:
    """走破時計 '1:33.5' / '58.2' / 93.5(数で保存されている物)→ 秒。"""
    if isinstance(t, (int, float)):
        return float(t)
    m = re.match(r"^(?:(\d+):)?(\d+(?:\.\d+)?)$", (t or "").strip())
    return (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else None


def _days(d1: str, d0: str) -> int:
    return (_date.fromisoformat(d1) - _date.fromisoformat(d0)).days


def _interval(d1: str, d0: str) -> str:
    days = _days(d1, d0)
    return "中3週以内" if days <= 28 else ("中4〜9週" if days <= 70 else "中10週以上")


def pop_band(pop) -> str | None:
    if not pop:
        return None
    return "1番人気" if pop == 1 else "2〜3番人気" if pop <= 3 else "4〜6番人気" if pop <= 6 else "7〜9番人気" if pop <= 9 else "10番人気以下"


def _career(k: int) -> str:
    return "キャリア1〜5戦" if k <= 5 else "キャリア6〜10戦" if k <= 10 else "キャリア11〜20戦" if k <= 20 else "キャリア21戦以上"


def _layoff(dates: list[str], date: str) -> str:
    """休み明け(中10週以上)から何戦目か。dates は前の出走の日付(古い順)。"""
    seq = dates + [date]
    k = 1
    for i in range(len(seq) - 1, 0, -1):
        if _days(seq[i], seq[i - 1]) >= LAYOFF_DAYS:
            break
        k += 1
    else:
        return "休み明け3戦目以降" if k >= 3 else f"休み明け{'初戦' if k == 1 else '2戦目'}"
    return "休み明け初戦" if k == 1 else "休み明け2戦目" if k == 2 else "休み明け3戦目以降"


class Index:
    """races・entries(keiba_hist.db・keiba.db)と血統(keiba_extra.db)を読み取り専用で読み込む。"""

    def __init__(self, conns, extra=None, grades: dict | None = None, graded=None):
        """graded は keiba_graded.db(phase82、2000〜2019 の重賞と出走馬の成績・血統)。無くてもよい。"""
        self.races: dict[str, Race] = {}
        self.entries: dict[str, list] = defaultdict(list)
        self.by_horse: dict[str, list] = defaultdict(list)
        self.jname: dict[str, str] = {}
        self.grades = dict(grades or {})
        self.ext: dict[str, tuple] = {}  # 前走だけに使う過去の出走(phase82 の馬の成績): rid -> (名前, 格, 面, 距離)
        self.detail: dict[tuple, tuple] = {}  # (rid, 馬番) -> (性, 年齢, 斤量, 東西, 馬体重, 増減)
        self.prun: dict[tuple, tuple] = {}  # (horse_id, rid) -> (騎手, 通過, 頭数, 人気, 着差(秒))
        self.wc_by_rid: dict[str, list] = defaultdict(list)
        self.trainer: dict[tuple, str] = {}  # (rid, 馬番) -> 調教師名(既存の DB は短い名前、取り直しの列は正式名)
        for conn in conns:
            for rid, d, name, s, dist, cond in conn.execute("select race_id, date, race_name, surface, distance_m, conditions from races"):
                self.races[rid] = Race(rid, d, canon(name), s, dist, cond)
            for rid, hid, pp, jid, jn, fin, pop, num in conn.execute(
                    "select race_id, horse_id, post_position, jockey_id, jockey_name, finish_position, popularity, horse_number from entries"):
                self.entries[rid].append((hid, pp, jid, fin, pop, num))
                if jid and jn:
                    self.jname[jid] = jn
            self._load_existing_detail(conn)
        runs: dict[str, dict] = defaultdict(dict)  # horse_id -> {rid: (date, fin)}
        self.ped: dict[str, tuple] = {}
        tables = {n for (n,) in graded.execute("select name from sqlite_master where type='table'")} if graded is not None else set()
        if {"graded_races", "graded_entries", "horse_runs", "pedigree"} <= tables:  # 取得の前・途中でも動く
            loaded = set()
            for rid, d, name, grade, surface, dist in graded.execute(
                    "select race_id, date, race_name, grade, surface, distance_m from graded_races where status='ok' and date < ?", (FIRST_EXISTING,)):
                if rid not in self.races:  # 2019 以前だけ。2020 以降は既存の DB(重ねない)
                    self.races[rid] = Race(rid, d, canon(name), surface, dist, None)
                    self.grades[rid] = grade
                    loaded.add(rid)
            for rid, hid, pp, jid, jn, fin, pop, num in graded.execute(
                    "select race_id, horse_id, post_position, jockey_id, jockey_name, finish_position, popularity, horse_number from graded_entries"):
                if rid not in loaded:
                    continue
                self.entries[rid].append((hid, pp, jid, fin, pop, num))
                if jid and jn and jid not in self.jname:
                    self.jname[jid] = jn
            for hid, d, rid, name, cls, surface, dist, fin in graded.execute(
                    "select horse_id, date, race_id, race_name, cls, surface, distance_m, finish_position from horse_runs"):
                if d and fin:
                    runs[hid][rid] = (d, fin)
                    if rid not in self.races:
                        self.ext[rid] = (canon(name), cls, surface, dist)
            for hid, s, ds, ss in graded.execute("select horse_id, sire_name, dam_sire_name, sire_sire_name from pedigree"):
                self.ped[hid] = (s, ds, ss)
            if {"graded_entries_ext", "horse_runs_ext"} <= tables:  # 取り直しの列(phase82 5.4)
                for rid, num, sex, age, wc, aff, bw, bwd, tn in graded.execute(
                        "select race_id, horse_number, sex, age, weight_carried, affiliation, body_weight, body_weight_diff, trainer_name "
                        "from graded_entries_ext"):
                    if rid in loaded:
                        self.detail[(rid, num)] = (sex, age, wc, aff, bw, bwd)
                        self.trainer[(rid, num)] = tn
                        if wc:
                            self.wc_by_rid[rid].append(wc)
                for hid, rid, jid, passing, hc, pop, margin in graded.execute(
                        "select horse_id, race_id, jockey_id, passing, head_count, popularity, margin from horse_runs_ext"):
                    self.prun[(hid, rid)] = (jid, passing, hc, pop, margin)
        for rid, rows in self.entries.items():
            race = self.races.get(rid)
            if race is None or not race.date:
                continue
            for hid, _pp, _j, fin, *_ in rows:
                if hid and fin:  # 取消・除外・中止は前走にしない
                    runs[hid][rid] = (race.date, fin)
        for hid, v in runs.items():
            self.by_horse[hid] = sorted((d, rid, fin) for rid, (d, fin) in v.items())
        if extra is not None:
            for hid, s, ds, ss in extra.execute("select horse_id, sire_name, dam_sire_name, sire_sire_name from pedigree"):
                self.ped[hid] = (s, ds, ss)
        self.by_name: dict[str, list] = defaultdict(list)
        for r in self.races.values():
            if r.name:
                self.by_name[r.name].append(r)

    def _load_existing_detail(self, conn) -> None:
        """既存の DB(2020〜)の詳しい列を、取り直しの列と同じ形にそろえる(phase95)。
        東西は調教師名の「美浦」の前置き / affiliation の栗東から。前走の着差は走破時計の勝ち馬との差(秒)。"""
        cols = {r[1] for r in conn.execute("pragma table_info(entries)")}
        need = {"sex_age", "weight_carried", "trainer_name", "affiliation", "body_weight", "body_weight_diff", "time", "passing_order"}
        if not need <= cols:
            return
        rows = conn.execute("select race_id, horse_id, horse_number, jockey_id, sex_age, weight_carried, trainer_name, affiliation, "
                            "body_weight, body_weight_diff, time, passing_order, popularity, finish_position from entries").fetchall()
        secs: dict[str, dict] = defaultdict(dict)
        for rid, hid, num, *_r, t, _p, _pop, fin in rows:
            s = _secs(t)
            if s is not None:
                secs[rid][num] = (s, fin)
        win = {rid: min((s for s, f in v.values() if f == 1), default=None) for rid, v in secs.items()}
        hc = defaultdict(int)
        for rid, *_ in rows:
            hc[rid] += 1
        for rid, hid, num, jid, sa, wc, tn, aff, bw, bwd, t, passing, pop, fin in rows:
            m = re.match(r"(牡|牝|セ)(\d+)", sa or "")
            tn = tn or ""
            aff2 = "美浦" if tn.startswith("美浦") else ("栗東" if aff == "栗東" or tn.startswith("栗東") else None)
            self.detail[(rid, num)] = (m.group(1) if m else None, int(m.group(2)) if m else None, wc, aff2, bw, bwd)
            self.trainer[(rid, num)] = re.sub(r"^(美浦|栗東)", "", tn) or None
            if wc:
                self.wc_by_rid[rid].append(wc)
            s, w = secs.get(rid, {}).get(num, (None, None))[0], win.get(rid)
            margin = f"{s - w:.1f}" if s is not None and w is not None else None
            if hid:
                self.prun[(hid, rid)] = (jid, passing, hc[rid], pop, margin)

    def grade_for(self, name: str | None, date: str) -> str | None:
        """同じ名前の回の格付け(その日以前で最も新しい、格付けを確認できる回)。G1〜G3 でなければ None。"""
        known = sorted((r.date, self.grades[r.rid]) for r in self.by_name.get(name or "", [])
                       if r.rid in self.grades and r.date and r.date <= date)
        return known[-1][1] if known and known[-1][1] in gm.GRADED else None

    def prior(self, hid: str, date: str) -> list:
        """その日より厳密に前の中央の出走 [(日付, race_id, 着順)](古い順)。"""
        return [x for x in self.by_horse.get(hid, []) if x[0] < date]

    def prev_of(self, hid: str, date: str):
        p = self.prior(hid, date)
        return p[-1] if p else None

    def _course_of(self, rid: str) -> tuple:
        r = self.races.get(rid)
        if r is not None:
            return r.name, r.surface, r.distance
        name, _cls, s, d = self.ext.get(rid, (None, None, None, None))
        return name, s, d

    def factors(self, hid: str | None, date: str, surface: str | None, distance: int | None, frame, jockey_id,
                *, name: str | None = None, tcode: str | None = None, num=None, n: int | None = None, pop=None,
                rid: str | None = None, mean_wc: float | None = None) -> dict:
        """馬の区分。name・tcode・num(馬番)・n(頭数)・pop(人気)は無ければその項目を作らない。"""
        f = {"waku": _waku(frame), "pop": pop_band(pop)}
        if num and n and n >= 8:
            f["umaban"] = "馬番1〜2番" if num <= 2 else ("大外2頭" if num >= n - 1 else None)
        prior = self.prior(hid, date) if hid else []
        prev = prior[-1] if prior else None
        if prior:
            f["career"] = _career(len(prior))
            f["layoff"] = _layoff([d for d, _r, _f in prior], date)
            if name:
                same = [fin for _d, rid, fin in prior if self._course_of(rid)[0] == name]
                f["repeat"] = ("このレースで3着内あり" if any(x <= 3 for x in same) else "このレースに出走あり(3着内なし)") if same else "このレースは初めて"
            if tcode and surface and distance:
                cs = [fin for _d, rid, fin in prior if rid[4:6] == tcode and self._course_of(rid)[1:] == (surface, distance)]
                f["course"] = ("同じコースで勝ちあり" if 1 in cs else "同じコースに出走あり(勝ちなし)") if cs else "同じコースは初めて"
        if prev:
            d0, rid0, fin0 = prev
            r0 = self.races.get(rid0)
            if r0 is not None:
                name0, cls, surf0, dist0 = r0.name, gm.class_of(self.grades.get(rid0), r0.conditions), r0.surface, r0.distance
            else:
                name0, cls, surf0, dist0 = self.ext[rid0]
            f["prev_class"] = cls
            f["prev_race"] = name0 if cls in ("G1", "G2", "G3", "L・OP") else None
            f["prev_finish"] = _finish_band(fin0)
            if surf0 in ("芝", "ダート") and surface:
                f["surface_change"] = "芝ダ替わり" if surf0 != surface else "前走と同じ面"
            if dist0 and distance:
                dd = distance - dist0
                f["dist_change"] = "延長" if dd >= 200 else ("短縮" if dd <= -200 else "前走と同程度")
            f["interval"] = _interval(date, d0)
        s, ds, ss = self.ped.get(hid, (None, None, None)) if hid else (None, None, None)
        f["sire"], f["dam_sire"], f["sire_line"] = s, ds, ss
        f["jockey"] = self.jname.get(jockey_id) if jockey_id else None
        if rid is not None:
            f.update(self._detail_factors(hid, rid, num, prev, jockey_id, mean_wc))
        return {k: v for k, v in f.items() if v and v != "不明"}

    def _detail_factors(self, hid, rid, num, prev, jockey_id, mean_wc) -> dict:
        """取り直しの列からの区分。対象の出走の列(性齢・斤量・東西・馬体重)と前走の列(脚質・着差・人気・騎手)。"""
        f = {}
        d = self.detail.get((rid, num))
        if d:
            sex, age, wc, aff, bw, bwd = d
            f["sex"] = "牝馬" if sex == "牝" else ("牡・セン" if sex else None)
            f["age"] = None if not age else ("6歳以上" if age >= 6 else f"{age}歳")
            if wc and mean_wc:
                f["weight"] = "斤量が重い(平均+1.5kg以上)" if wc >= mean_wc + 1.5 else ("斤量が軽い(平均−1.5kg以下)" if wc <= mean_wc - 1.5 else None)
            f["affiliation"] = aff
            if bw:
                f["body_weight"] = "馬体重480kg以上" if bw >= 480 else ("馬体重440kg未満" if bw < 440 else None)
            if bwd is not None:
                f["bw_diff"] = "馬体重+10kg以上" if bwd >= 10 else ("馬体重−10kg以下" if bwd <= -10 else None)
        p = self.prun.get((hid, prev[1])) if prev else None
        if p:
            pj, passing, hc, ppop, margin = p
            first = next((int(x) for x in (passing or "").split("-") if x.isdigit()), None)
            if first and hc:
                f["prev_style"] = ("前走 逃げ" if first == 1 else "前走 先行" if first / hc <= 0.33 else
                                   "前走 中団" if first / hc <= 0.66 else "前走 後方")
            fin0 = prev[2]
            try:
                m = float(margin) if margin else None
            except ValueError:
                m = None
            if fin0 and fin0 > 3 and m is not None:
                f["prev_margin"] = "前走 0.5秒差以内の負け" if m <= 0.5 else ("前走 1秒以上の負け" if m >= 1.0 else None)
            if ppop and fin0:
                f["prev_pop_gap"] = ("前走 人気より3着以上よい" if fin0 <= ppop - 3 else "前走 人気より3着以上悪い" if fin0 >= ppop + 3 else None)
            if pj and jockey_id:
                f["jockey_change"] = "乗り替わり" if pj != jockey_id else "前走と同じ騎手"
        return f

    def info(self, name: str | None, date: str, tcode: str | None, surface: str | None, distance: int | None) -> Info | None:
        """tcode は場のコード(race_id の 5〜6 桁目)。"""
        if surface not in ("芝", "ダート"):
            return None
        name = canon(name)
        grade = self.grade_for(name, date)
        if grade is None:
            return None
        out = Info(grade, name=name, tcode=tcode)
        main = []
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
            same = (r.tcode, r.surface, r.distance) == (tcode, surface, distance) and _month_near(r.date, date)
            (out.runs if same else out.other).append(summary)
            if same:
                main.append((r, rows))
        out.trends = self._trends(main, name)
        out.recent = self._trends(main[-RECENT:], name) if len(main) > RECENT else None
        return out

    def _trends(self, main: list, name: str | None) -> list:
        counts: dict = defaultdict(lambda: [0, 0])
        top3_by = defaultdict(set)
        K = N = 0
        for r, rows in main:
            wcs = self.wc_by_rid.get(r.rid, [])
            mean_wc = sum(wcs) / len(wcs) if wcs else None
            for hid, pp, jid, fin, pop, num in rows:
                f = self.factors(hid, r.date, r.surface, r.distance, pp, jid, name=name, tcode=r.tcode, num=num, n=len(rows), pop=pop,
                                 rid=r.rid, mean_wc=mean_wc)
                N += 1
                K += fin <= 3
                for fac, cat in f.items():
                    c = counts[(fac, cat)]
                    c[0] += fin <= 3
                    c[1] += 1
                    if fin <= 3:
                        top3_by[(fac, cat)].add(hid)
        trends = []
        for (fac, cat), (k, n) in counts.items():
            t = Trend(fac, cat, "", k, n, K, N)
            if fac in NAME_FACTORS:
                need = 2 if len(main) <= RECENT else 3  # 回が多いときは 3 頭以上(引退した種牡馬・騎手が並ぶのを抑える)
                ok = k >= need and k >= 1.5 * t.expected and (fac == "jockey" or len(top3_by[(fac, cat)]) >= need)
                t.kind = "多" if ok else ("少" if t.expected >= 3 and k <= 0.5 * t.expected else "")  # 成績が悪い側も出す
            elif k >= 3 and k >= 1.5 * t.expected:
                t.kind = "多"
            elif t.expected >= 3 and k <= 0.5 * t.expected:
                t.kind = "少"
            if t.kind:
                trends.append(t)
        order = [f for f, _ in FACTORS]
        trends.sort(key=lambda t: (order.index(t.factor), t.kind, -t.k))
        return trends

    def hits(self, info: Info, horses: list, date: str, surface: str | None, distance: int | None, rid: str | None = None) -> dict:
        """今回の馬 (horse_id, 枠, jockey_id[, 馬番, 人気]) のうち、表示する傾向に当たる物。
        rid は取り直しの列があるレース(事後の確認)のときだけ渡す。"""
        out = {}
        wcs = self.wc_by_rid.get(rid, []) if rid else []
        mean_wc = sum(wcs) / len(wcs) if wcs else None
        for h in horses:
            hid, frame, jid = h[:3]
            num, pop = (h[3], h[4]) if len(h) >= 5 else (None, None)
            f = self.factors(hid, date, surface, distance, frame, jid, name=info.name, tcode=info.tcode, num=num, n=len(horses), pop=pop,
                             rid=rid, mean_wc=mean_wc)
            hit = [t for t in info.trends + (info.recent or []) if f.get(t.factor) == t.cat]
            hit = list({(t.factor, t.cat): t for t in reversed(hit)}.values())[::-1]  # 全期間を優先して 1 つに
            if hit:
                out[hid] = hit
        return out


def label(t: Trend) -> str:
    pre = {"prev_class": "前走", "prev_race": "前走 ", "prev_finish": "前走", "dist_change": "距離",
           "sire": "父 ", "dam_sire": "母父 ", "sire_line": "父の父 "}.get(t.factor, "")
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
    foot = f"<p class='note ex'>{esc(NOTE)}</p></section>"
    if not info.runs:
        extra = f"(場・面・距離の違う回 {len(info.other)} 回)" if info.other else ""
        return head + f"<p>今年と同じ条件の過去の回がない{esc(extra)}</p>" + foot
    span = f"{info.runs[0][0]}〜{info.runs[-1][0]}" if len(info.runs) > 1 else info.runs[0][0]
    parts = [f"<p>同じ場・距離の過去の回: {span} の {len(info.runs)} 回"
             + (f"(ほかに条件の違う回 {len(info.other)} 回は数えていない)" if info.other else "")
             + (f"(格付けを確認できない回 {info.n_unknown} 回)" if info.n_unknown else "") + "</p>"]
    runs = " / ".join(f"{y}: 1番人気 {str(fav) + '着' if fav else '—'}・3着内の最低 {str(low) + '番人気' if low else '—'}"
                      for y, _tr, _sd, fav, low, _n in info.runs[-RECENT:])
    parts.append(f"<p class='note'>直近: {esc(runs)}</p>")
    shown = [t for t in info.trends if site_visible(t)]
    blocks = [(f"全期間({len(info.runs)} 回)" if info.recent is not None else "", shown, True)]
    if info.recent is not None:
        blocks.append((f"直近 {RECENT} 回", [t for t in info.recent if site_visible(t)], True))
    for title, trends, with_names in blocks:
        if title:
            parts.append(f"<p style='margin-top:8px'><b>{esc(title)}</b></p>")
        if not trends:
            parts.append("<p>目立つ偏りなし(表示の基準に当たる物がない)</p>")
            continue
        lines, hidden = [], 0
        for t in trends:
            matched = [h for h, ts in info.hits.items() if any((x.factor, x.cat) == (t.factor, t.cat) for x in ts)]
            if t.factor in NAME_FACTORS and not matched:  # 血統・騎手は今回の馬に当たる物だけ出す
                hidden += 1
                continue
            who = [names.get(h, h) for h in matched] if with_names else []
            lines.append(f"<div>{tag_html(t, esc)} {esc(detail(t))}"
                         + (f" ・今回: {esc('、'.join(who))}" if who else "") + "</div>")
        if hidden:
            lines.append(f"<p class='note'>ほかに今回の出走馬に当たらない父・母父・騎手の偏り {hidden} 件(表示していない)</p>")
        parts.append("".join(lines) or "<p>目立つ偏りなし(表示の基準に当たる物がない)</p>")
    if info.cands:  # 重賞の候補(試験、phase95)
        import graded_candidates as gc
        parts.append("<p style='margin-top:8px'><b>重賞の候補(試験)</b></p>" + "".join(
            f"<div>{esc(names.get(h, h))} {' '.join(gc.tag_html(c, esc) for c in cs)}</div>" for h, cs in info.cands.items())
            + f"<p class='note ex'>{esc(gc.CAND_NOTE)}。2027-03 に前向きの記録をまとめて見る</p>")
    return head + "".join(parts) + foot
