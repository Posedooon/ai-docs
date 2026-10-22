"""phase89 モデルの 3着内率は、隊列の予想で前の馬で高すぎないか(記述の点検、α なし)。読み取りのみ・ネットワークなし。

- 2026-10-23 ユーザーの指示(A)。H045・H056 は「市場に対して」前の人気馬が買いかぶられている結果。予想に組み込む前に、
  うちのモデルの確率でも同じ偏りがあるかを見る。学習に使っていない予想は前向きの記録だけなので、件数は少ない。
- 対象: 中央 = predictions の自動の発走前の予想(a1:general・v2、レースごとに最新)、地方 = サイトに出している値(nar_display の補正・経験則の補正の後)。
  結果のある出走馬だけ。隊列の予想は phase85(地方)・phase87(中央、同じ部品)と同じで、前 = 予想の3角の順位の上位 1/3。
- 量: ずれ = 実際の 3着内 − モデルの 3着内率。「前のずれ − 中・後のずれ」とレース単位の復元抽出の区間。人気ごと(1〜3 / 4 以下)の記述。
- 市場の見込みとの比較(H045・H056 の再現)は計算しない(前向きの登録の期間を先に覗かないため)。
- 使い方: python scripts/phase89_model_front_check.py → reports/phase89_logs/check.json
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase86_formation_market as p86  # noqa: E402
from keiba_ai import nar_formation as nf  # noqa: E402

OUT = ROOT / "reports" / "phase89_logs" / "check.json"
N_BOOT = 5_000


def summarize(rows: list[dict], rng) -> dict:
    """rows: {race_id, grp, model, actual, pop}。前 − 中・後 のずれの差と、レース単位の復元抽出の区間。"""
    rows = [r for r in rows if r["grp"] is not None]
    if not rows:
        return {"n": 0}
    races = sorted({r["race_id"] for r in rows})
    pos = {k: i for i, k in enumerate(races)}
    arr = np.zeros((len(races), 4))  # 前の数・前のずれの和・中後の数・中後のずれの和
    for r in rows:
        j = 0 if r["grp"] == "前" else 2
        arr[pos[r["race_id"]], j] += 1
        arr[pos[r["race_id"]], j + 1] += r["actual"] - r["model"]
    t = arr.sum(0)
    stat = lambda a: a[..., 1] / np.maximum(a[..., 0], 1) - a[..., 3] / np.maximum(a[..., 2], 1)  # noqa: E731
    cnt = rng.multinomial(len(races), np.full(len(races), 1 / len(races)), size=N_BOOT).astype(float)
    b = stat(cnt @ arr)
    out = {"races": len(races), "n_front": int(t[0]), "n_back": int(t[2]),
           "bias_front": float(t[1] / t[0]), "bias_back": float(t[3] / t[2]), "diff": float(stat(t)),
           "ci95": [float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))],
           "model_front": float(np.mean([r["model"] for r in rows if r["grp"] == "前"])),
           "actual_front": float(np.mean([r["actual"] for r in rows if r["grp"] == "前"]))}
    for name, cond in (("pop1-3", lambda r: r["pop"] and r["pop"] <= 3), ("pop4+", lambda r: not r["pop"] or r["pop"] > 3)):
        acc = defaultdict(lambda: [0, 0.0])
        for r in rows:
            if cond(r):
                acc[r["grp"] == "前"][0] += 1
                acc[r["grp"] == "前"][1] += r["actual"] - r["model"]
        out[name] = {("前" if k else "中後"): {"n": n, "bias": s / n} for k, (n, s) in acc.items() if n}
    return out


def jra_rows(model_kind: str) -> list[dict]:
    c = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    preds = {}
    for rid, d, pj in c.execute("SELECT race_id, race_date, probs_json FROM predictions WHERE model_kind=? AND pre_race_flag='auto' "
                                "ORDER BY predicted_at", (model_kind,)):
        preds[rid] = (d, json.loads(pj))  # レースごとに最新
    res = defaultdict(dict)
    for rid, hid, fin, odds, pop in c.execute("SELECT race_id, horse_id, finish_position, win_odds, popularity FROM entries"):
        if rid in preds:
            res[rid][hid] = (fin, odds, pop)
    c.close()
    until = max(d for d, _p in preds.values()) if preds else None
    days = {}
    for db, start, end in (("keiba_hist.db", "2020-01-01", "2023-10-01"), ("keiba.db", "2023-10-01", until)):
        cc = sqlite3.connect(f"file:{(ROOT / db).as_posix()}?mode=ro", uri=True)
        part = nf.load_days(cc, start, end, jra=True)
        cc.close()
        days.update(part)
    eng = nf.Engine(days)
    by_date = defaultdict(list)
    for rid, (d, p) in preds.items():
        by_date[d].append(rid)
    rows = []
    for d in sorted(set(days) | set(by_date)):
        for rid in by_date.get(d, []):
            ent = res.get(rid) or {}
            st = [h for h, (fin, odds, _pop) in ent.items() if odds and h in preds[rid][1]]
            if len(st) < 3 or not any(ent[h][0] for h in st):
                continue  # 結果が無い
            race = next((r for r, _e, _p in days.get(d, []) if r["race_id"] == rid), None)
            if race is None:
                continue
            exp = eng.expect(race, [{"horse_id": h, "horse_number": None, "jockey_name": None} for h in st], d, use_jra=True)
            form = p86.race_formation(exp.adj_pos3, exp.has_history, st)
            for h in st:
                fin, _o, pop = ent[h]
                rows.append({"race_id": rid, "grp": form[h]["grp"], "model": preds[rid][1][h]["top3"],
                             "actual": 1.0 if fin and fin <= 3 else 0.0, "pop": pop})
        eng.update_day(d)
    return rows


def nar_rows() -> list[dict]:
    import site_nar
    rows_s, conn = site_nar._load(ROOT / "keiba_nar.db")
    rows_s = [r for r in rows_s if r["status"] in ("ok", "ok_stale") and not r.get("post_hoc")]
    targets = [{"race_id": r["race_id"], "date": r["race_date"], "track_code": r["race"].get("track_code") or r["race_id"][4:6],
                "distance_m": r["race"].get("distance_m"), "horses": [h for h in r["horses"] if not h.get("scratched") and h.get("horse_number")]}
               for r in rows_s]
    form = nf.predict_targets(targets, conn)
    out = []
    for r in rows_s:
        fin = dict(conn.execute("SELECT horse_number, finish_position FROM entries WHERE race_id=?", (r["race_id"],)).fetchall())
        pop = dict(conn.execute("SELECT horse_number, popularity FROM entries WHERE race_id=?", (r["race_id"],)).fetchall())
        rank = (form.get(r["race_id"]) or {}).get("rank3") or {}
        if not fin or not any(fin.values()) or not rank:
            continue
        n = len(rank)
        for h in r["horses"]:
            num = h.get("horse_number")
            if h.get("scratched") or not num or num not in fin or h.get("top3") is None:
                continue
            if fin[num] is None and not pop.get(num):
                continue  # 取消
            g = p86.pos_group(rank[num], n) if num in rank else None
            out.append({"race_id": r["race_id"], "grp": g, "model": h["top3"], "actual": 1.0 if fin[num] and fin[num] <= 3 else 0.0,
                        "pop": pop.get(num)})
    return out


def run() -> dict:
    rng = lambda: np.random.default_rng(0)  # noqa: E731
    jr_a1, jr_v2, nr = jra_rows("a1:general"), jra_rows("v2"), nar_rows()
    span = lambda rows: [min(r["race_id"] for r in rows), max(r["race_id"] for r in rows)] if rows else None  # noqa: E731
    out = {"note": "記述の点検(α なし)。ずれ = 実際の 3着内 − モデルの 3着内率。diff = 前のずれ − 中・後のずれ(負 = 前の馬でモデルが高すぎる)",
           "jra_a1": summarize(jr_a1, rng()), "jra_v2": summarize(jr_v2, rng()), "nar": summarize(nr, rng()),
           "race_id_span": {"jra": span(jr_a1), "nar": span(nr)}}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
