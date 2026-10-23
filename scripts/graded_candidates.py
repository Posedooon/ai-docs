"""重賞の候補の仮組み込み(phase95、reports/phase95_graded_candidates_plan.md)。

- 候補は 15 件(1.1 の表)。予想の確率・本命・買い目は変えない。仮の補正量 ±2pt は評価だけに使う。
- 騎手・調教師の評価と人気の帯の率は 2000〜2025 の重賞から作り、`--fix` で reports/phase95_logs/fixed.json に固定する
  (2026-01〜09 の取り置き・2026-10 以降は使わない)。固定のファイルにはコード・設定・計画書・データの要約の sha256 を入れ、
  評価(phase95_evaluate.py)は一致を確かめてから動く。
使い方: python scripts/graded_candidates.py --fix   (1 回だけ。既にあれば止まる)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import graded_master as gm  # noqa: E402
import graded_trends as gt  # noqa: E402

LOGS = ROOT / "reports" / "phase95_logs"
FIXED = LOGS / "fixed.json"
END = "2027-03-10"
EVAL_FROM = "2027-03-31"
ADJ = 0.02  # 仮の補正量(3着内率)
MIN_RIDES, CUT = 50, 0.03  # 騎手・調教師: 重賞 50 回以上・人気の帯との差 ±3pt 以上

# 候補: ID -> (向き, 種類, 項目, 傾向の向き, サイトに出すか)
CANDIDATES = {
    "GJ+": ("+", "person", "jockey", None, True),
    "GT-": ("-", "person", "trainer", None, True),
    "Gcar-": ("-", "trend", "career", "少", True),
    "Gcar+": ("+", "trend", "career", "多", True),
    "Gage-": ("-", "trend", "age", "少", True),
    "Gbw-": ("-", "trend", "body_weight", "少", False),  # 予想の時点に馬体重が無いことがあるので評価だけ(レビュー 4)
    "Gaff-": ("-", "trend", "affiliation", "少", True),
    "Gmar-": ("-", "trend", "prev_margin", "少", True),
    "Gfin-": ("-", "trend", "prev_finish", "少", True),
    "Gss-": ("-", "trend", "sire_line", "少", True),
    "Gds-": ("-", "trend", "dam_sire", "少", True),
    "Gsire+": ("+", "trend", "sire", "多", True),
    "Gint+": ("+", "trend", "interval", "多", True),
    "Gsex+": ("+", "trend", "sex", "多", True),
    "Gup2": ("+", "up2", None, None, True),
}
LABELS = {"GJ+": "重賞で好成績の騎手", "GT-": "重賞で不振の調教師", "Gcar-": "キャリアが不利な傾向", "Gcar+": "キャリアが有利な傾向",
          "Gage-": "年齢が不利な傾向", "Gbw-": "馬体重が不利な傾向", "Gaff-": "東西が不利な傾向", "Gmar-": "前走の着差が不利な傾向",
          "Gfin-": "前走の着順が不利な傾向", "Gss-": "父の父が不利な傾向", "Gds-": "母父が不利な傾向", "Gsire+": "父が有利な傾向",
          "Gint+": "間隔が有利な傾向", "Gsex+": "性が有利な傾向", "Gup2": "有利な傾向が 2 つ以上"}
HASHED = ["scripts/graded_trends.py", "scripts/graded_candidates.py", "scripts/graded_master.py", "config/graded_aliases.json",
          "reports/phase95_graded_candidates_plan.md"]


def sha256_file(p: Path) -> str:
    """改行を LF にそろえてから(git の改行の変換で一致しなくならないように。phase65 と同じ考え方)。"""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def ro(name: str) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{(ROOT / name).as_posix()}?mode=ro", uri=True, timeout=120)


def load_index() -> gt.Index:
    grades = json.loads(gm.OUT.read_text(encoding="utf-8"))
    return gt.Index([ro("keiba_hist.db"), ro("keiba.db")], ro("keiba_extra.db"), grades, ro("keiba_graded.db"))


def graded_runnings(idx: gt.Index) -> list:
    """2000〜2025 の重賞(平地)の [(rid, date)]。"""
    return sorted((r.rid, r.date) for r in idx.races.values()
                  if idx.grades.get(r.rid) in gm.GRADED and r.date and gt.FIRST <= r.date <= gt.LAST and r.surface in ("芝", "ダート"))


def trainer_map(idx: gt.Index) -> dict[str, str]:
    """取り直しの列の正式名(2019 以前)→ 既存の DB の短い名前。同じ馬の 2019 以前と 2020 以降の調教師の組のうち、
    短い名前が正式名の頭と一致し、2 頭以上ある物だけ。照合できない正式名は 2019 以前の成績だけで評価する(今の馬には当たらない)。"""
    by_h: dict[str, dict] = defaultdict(lambda: {"old": Counter(), "new": Counter()})
    for rid, rows in idx.entries.items():
        r = idx.races.get(rid)
        if r is None or not r.date:
            continue
        for hid, *_x, num in rows:
            tn = idx.trainer.get((rid, num))
            if hid and tn:
                by_h[hid]["old" if r.date < gt.FIRST_EXISTING else "new"][tn] += 1
    pairs: dict[str, Counter] = defaultdict(Counter)
    for v in by_h.values():
        if v["old"] and v["new"]:
            pairs[v["old"].most_common(1)[0][0]][v["new"].most_common(1)[0][0]] += 1
    out = {}
    for full, c in pairs.items():
        # 短い名前が正式名の頭と一致する物だけ(引退した調教師の馬の転厩を照合と取り違えない)
        ok = [(abbr, k) for abbr, k in c.most_common() if full.startswith(abbr)]
        if ok and ok[0][1] >= 2:
            out[full] = ok[0][0]
    return out


def trainer_key(idx: gt.Index, rid: str, num, tmap: dict) -> str | None:
    tn = idx.trainer.get((rid, num))
    if not tn:
        return None
    r = idx.races.get(rid)
    return tmap.get(tn) if r is not None and r.date and r.date < gt.FIRST_EXISTING else tn


def build_fixed(idx: gt.Index) -> dict:
    runs = graded_runnings(idx)
    tmap = trainer_map(idx)
    base = defaultdict(lambda: [0, 0])
    rows = []
    for rid, _d in runs:
        for hid, _pp, jid, fin, pop, num in idx.entries.get(rid, []):
            b = gt.pop_band(pop)
            if not fin or not b:
                continue
            base[b][0] += 1
            base[b][1] += fin <= 3
            rows.append((jid, trainer_key(idx, rid, num, tmap), b, fin <= 3))
    rate = {b: v[1] / v[0] for b, v in base.items()}
    person = {"jockey": defaultdict(lambda: [0, 0.0]), "trainer": defaultdict(lambda: [0, 0.0])}
    for jid, tk, b, top3 in rows:
        for kind, key in (("jockey", jid), ("trainer", tk)):
            if key:
                person[kind][key][0] += 1
                person[kind][key][1] += top3 - rate[b]
    good_j = {k: round(v[1] / v[0], 4) for k, v in person["jockey"].items() if v[0] >= MIN_RIDES and v[1] / v[0] >= CUT}
    bad_t = {k: round(v[1] / v[0], 4) for k, v in person["trainer"].items() if v[0] >= MIN_RIDES and v[1] / v[0] <= -CUT}
    digest = hashlib.sha256()
    for rid, d in runs:
        for e in sorted(idx.entries.get(rid, []), key=lambda x: (x[5] or 0)):
            digest.update(json.dumps([rid, d, *e, idx.detail.get((rid, e[5])), idx.ped.get(e[0])], ensure_ascii=False, default=str).encode())
    return {"band_rate": rate, "good_jockeys": {k: [idx.jname.get(k), v] for k, v in sorted(good_j.items())},
            "bad_trainers": dict(sorted(bad_t.items())), "trainer_map": dict(sorted(tmap.items())),
            "n_runnings": len(runs), "data_sha256": digest.hexdigest()}


def race_hits(idx: gt.Index, fixed: dict, info: gt.Info, rid: str | None, date_: str, surface, dist, horses: list,
              site: bool = False) -> dict:
    """horses: [(horse_id, 枠, jockey_id, 馬番, 人気, 調教師の短い名前)] → {horse_id: [候補 ID]}。"""
    th = idx.hits(info, [h[:5] for h in horses], date_, surface, dist, rid=rid) if info else {}
    out = {}
    for hid, _f, jid, _num, _pop, tk in horses:
        ts = th.get(hid, [])
        got = []
        for cid, (_sign, kind, factor, tkind, on_site) in CANDIDATES.items():
            if site and not on_site:
                continue
            if kind == "person":
                ok = (jid in fixed["good_jockeys"]) if factor == "jockey" else (tk in fixed["bad_trainers"])
            elif kind == "trend":
                ok = any(t.factor == factor and t.kind == tkind for t in ts)
            else:
                ok = sum(t.kind == "多" for t in ts) >= 2 and not any(t.kind == "少" for t in ts)
            if ok:
                got.append(cid)
        if got:
            out[hid] = got
    return out


CAND_NOTE = "重賞の候補(試験・phase95): 過去の重賞で見た傾向から選んだ探索の候補。効果は確認されていない。予想の確率・本命・買い目には使っていない"


def tag_html(cid: str, esc) -> str:
    sign = CANDIDATES[cid][0]
    cls = "blue" if sign == "+" else "warn"
    return (f"<span class='tag {cls}' title='{esc(CAND_NOTE)}'>{esc('重賞候補 ' + LABELS[cid] + (' +' if sign == '+' else ' −'))}"
            "</span>")


def load_fixed(check: bool = True) -> dict:
    d = json.loads(FIXED.read_text(encoding="utf-8"))
    if check:
        bad = [p for p, h in d["hashes"].items() if sha256_file(ROOT / p) != h]
        if bad:
            raise SystemExit(f"固定の後に変わったファイルがあります: {bad}")
    return d


def fix() -> int:
    if FIXED.exists():
        print(f"既に固定済みです: {FIXED}")
        return 1
    idx = load_index()
    d = build_fixed(idx)
    today = date.today()
    d.update({"fixed_on": today.isoformat(), "start": (today + timedelta(days=1)).isoformat(), "end": END, "eval_from": EVAL_FROM,
              "adj": ADJ, "candidates": {k: list(v) for k, v in CANDIDATES.items()},
              "hashes": {p: sha256_file(ROOT / p) for p in HASHED}})
    LOGS.mkdir(parents=True, exist_ok=True)
    FIXED.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: d[k] for k in ("fixed_on", "start", "end", "n_runnings", "data_sha256")}, ensure_ascii=False),
          "| 騎手", len(d["good_jockeys"]), "| 調教師", len(d["bad_trainers"]), "| 照合", len(d["trainer_map"]),
          "| fixed.json sha256", sha256_file(FIXED))
    return 0


if __name__ == "__main__":
    if "--fix" in sys.argv:
        raise SystemExit(fix())
    print(__doc__)
