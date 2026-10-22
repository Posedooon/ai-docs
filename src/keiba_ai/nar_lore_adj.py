"""地方の予想の経験則の補正(reports/phase84_weight_silverstate_design.md 7 章、ユーザーの判断 2026-10-22)。

- H044: 中央から地方へ転入したシルバーステート産駒(そのレースより前に中央の出走がある馬)の 3着内率を −2pt。
  勝率・連対率は 3着内率と同じ割合で縮める(勝率 ≤ 連対率 ≤ 3着内率を保つ)。
- 表示と判定のときにだけ掛ける。記録済みの予想(nar_predictions の horses_json)は変えない。補正前の値は *_pre_adj に残す。
- 開始日(config/nar_lore_adj.json の from)より前の開催日には掛けない(過去の的中・回収率の記録を変えない)。
- 探索の結果(phase84 6.2、95% −3.60〜−0.32pt)に基づき、前向きの検証の前に使い始めた補正。効果は確認されていない。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "nar_lore_adj.json"
EXTRA_DB = ROOT / "keiba_extra.db"
JRA_DBS = (ROOT / "keiba_hist.db", ROOT / "keiba.db")
T3_MIN = 0.001


def load_rules(race_date: str, path: Path | None = None) -> list[dict]:
    """その開催日に使う補正の一覧(from ≤ 開催日の最後の版)。無ければ []。"""
    try:
        data = json.loads((path or CONFIG_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    vers = [v for v in data.get("versions", []) if v.get("from") and v["from"] <= race_date]
    return max(vers, key=lambda v: v["from"]).get("rules", []) if vers else []


def load_sire_jra_first(sires: tuple[str, ...], extra_db: Path = EXTRA_DB, jra_dbs=JRA_DBS) -> dict[str, dict[str, str]]:
    """父ごとに {horse_id: 中央の最初の出走日}。中央の走が無い馬は入らない。DB が無ければ空。読み取りのみ。"""
    out: dict[str, dict[str, str]] = {s: {} for s in sires}
    try:
        ex = sqlite3.connect(f"file:{Path(extra_db).as_posix()}?mode=ro", uri=True)
        ids = {s: [h for (h,) in ex.execute("SELECT horse_id FROM pedigree WHERE sire_name = ?", (s,))] for s in sires}
        ex.close()
    except sqlite3.Error:
        return out
    for s, hs in ids.items():
        for db in jra_dbs:
            if not Path(db).exists() or not hs:
                continue
            c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
            for i in range(0, len(hs), 500):
                part = hs[i:i + 500]
                q = (f"SELECT e.horse_id, min(r.date) FROM entries e JOIN races r USING(race_id) WHERE e.win_odds IS NOT NULL "
                     f"AND e.horse_id IN ({','.join('?' * len(part))}) GROUP BY e.horse_id")
                for h, d in c.execute(q, part):
                    if d and (h not in out[s] or d < out[s][h]):
                        out[s][h] = d
            c.close()
    return out


_CACHE: dict = {}


def info_for(rules: list[dict]) -> dict[str, dict[str, str]]:
    sires = tuple(sorted({r["sire"] for r in rules if r.get("sire")}))
    if sires not in _CACHE:
        _CACHE[sires] = load_sire_jra_first(sires)
    return _CACHE[sires]


def hits(horse: dict, race_date: str, rules: list[dict], info: dict[str, dict[str, str]]) -> list[dict]:
    """その馬に当たる補正。転入 = そのレースより前に中央の出走がある。"""
    hid = horse.get("horse_id")
    out = []
    for r in rules:
        first = info.get(r.get("sire"), {}).get(hid) if hid else None
        if first is not None and (not r.get("require_jra_before") or first < race_date):
            out.append(r)
    return out


def apply(horses: list[dict], race_date: str, rules: list[dict] | None = None, info: dict | None = None) -> list[dict]:
    """補正を掛けた写し(当たる馬が無ければ元のまま)。◎(top3_max)を選び直す。"""
    rules = load_rules(race_date) if rules is None else rules
    if not rules:
        return horses
    info = info_for(rules) if info is None else info
    out = [dict(h) for h in horses]
    changed = False
    for h in out:
        if h.get("scratched") or h.get("top3") is None or h.get("win") is None:
            continue
        hs = hits(h, race_date, rules, info)
        if not hs:
            continue
        d = sum(float(r["d_top3"]) for r in hs)
        t = float(h["top3"])
        t_new = max(T3_MIN, t + d)
        k = t_new / t if t > 0 else 1.0
        h.update(win_pre_adj=h["win"], top2_pre_adj=h.get("top2"), top3_pre_adj=t,
                 win=float(h["win"]) * k, top2=(float(h["top2"]) * k if h.get("top2") is not None else None), top3=t_new,
                 lore_adj=[{"id": r["id"], "label": r.get("label", r["id"]), "d_top3": float(r["d_top3"])} for r in hs])
        changed = True
    if not changed:
        return horses
    act = [h for h in out if not h.get("scratched") and h.get("top3") is not None]
    for h in out:
        h["top3_max"] = False
    if act:
        best = max(act, key=lambda h: (h["top3"], h.get("win") or 0))
        best["top3_max"] = True
    return out
