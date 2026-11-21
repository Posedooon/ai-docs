"""予想サイトの「騎手の傾向(探索・参考)」のタグ(phase78、reports/phase78_jockey_trial_plan.md 8.8)。

- 候補と条件は scripts/phase78_jockey_trial.py の CANDIDATES・conditions() をそのまま使う(騎手全体 A は連続の量なのでタグにしない)。
- 表示だけ。予想の確率・本命・買い目・見送り・今の騎手補正(jockey_adj)は変えない。成績(当たり外れ)は出さない
  (段 B の期間 2026-10-19〜2027-03-10 の結果を途中で見ないため)。
- 人気: 発走前・自動の予想はその予想のオッズ、一括の予想は確定オッズ(危険な人気馬と同じ決まり)。
- 騎手: 出馬表の保存(meta)の jockey_id(予測の時点)。無ければ結果の DB の jockey_id(「結果の騎手」と印)。
- 画面に出すのは仮の量が 1 ポイント以上の候補だけ(phase276。KEEP_UNDER は除く)。判定と記録は全部の候補のまま。
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import jockey_lore as jl  # noqa: E402
from keiba_ai.results_rules import popularity as _popularity  # noqa: E402  phase135
import phase78_jockey_trial as tr  # noqa: E402

# 表示の短い名前(騎手・条件・向き)
LABELS = {
    "R1": "三浦・ダートの人気馬 +", "R2": "北村友・新馬の勝ち +", "R3": "岩田望・人気馬×阪神京都中京 +",
    "C06": "西村淳・京都芝 +", "C41": "浜中・抜けた馬以外 +", "C17": "三浦・芝の勝ち切り −", "C44": "横山武・中山の前走先行 −",
    "C45": "横山武・前走差し −", "C27": "荻野極・新潟/中山 +", "C24": "高杉・平場 +", "C08": "石川・中山芝 +",
    "C07": "上里・斤量有利の穴馬 +", "C19": "ルメール・芝の1〜2番人気の勝ち −", "C22": "丹内・1番人気の勝ち切り −",
    "C43": "鮫島駿・抜けた馬以外の勝ち切り −", "C20": "川田・抜けた馬以外の勝ち切り −",
    "H-a": "ルメール・芝2000m以上(試験)", "H-b": "三浦・ダート(試験)", "H-c": "川田・1801m以上 −(試験)",
}


def _kawada_long(r) -> bool:
    """サイトの表示だけの定義(ユーザーの指示 2026-10-18): 川田・芝ダを問わず 1801m 以上・障害と新馬は除く。"""
    return r.surface in ("芝", "ダート") and not r.debut and (r.distance or 0) >= 1801


# サイトの表示だけで実験の定義と変える候補(段 B の固定・評価は phase78_jockey_trial の定義のまま)
SITE_OVERRIDES = {"H-c": {"size": -0.03, "cond": _kawada_long,
                          "note": "サイトの表示だけの定義(ユーザーの意図: 1801m 以上はマイナス)。段 B の記録は元の定義(1600m 以上・+3pt)のまま"}}
GROUP = {"core+": "中心", "core-": "中心", "ext": "拡張(弱い・不安定)", "v1": "外から与えた仮説(過去の効果は未確認)"}
# 段 A(開発 2021〜2024、在標本。trial_a_fix.json)で予測が悪くなる向きだった候補(計画書 8.2・8.3)
STAGE_A_WARN = {"R3": "開発期間でも予測が悪くなる向き", "C41": "開発期間でも予測が悪くなる向き",
                "C43": "開発期間でも予測が悪くなる向き", "H-a": "開発期間では逆向き(実際は比べる基準より −0.8pt)"}
NOTE = "過去の兆候から選んだ候補。予想の確率・本命・買い目・見送りには使っていない"  # 検証の状態の断りは外した(11/14 ユーザー)。「探索の」も外した(11/16)
HIRABA = jl.HIRABA
# 画面に出す仮の量の下限(phase276、2026-11-13 ユーザーの決定「1ポイント未満の指標は出さない」)。絶対値がこれ未満の候補は
# 画面(馬の行の札・騎手の傾向の欄・「印」の数・直前の画面)に出さない。ちょうど 1.0 ポイントは出す。
# 表示だけ: 判定(trial_hits)・印の重なりの記録(data/signals)・段 B の記録は今までどおり全部の候補で数える
MIN_SHOW = 0.01
KEEP_UNDER = {"C24"}  # 1 ポイント未満でも出す(ユーザーの決定 2026-11-13「高杉平場だけ残したい」)


@dataclass
class Horse:
    key: str
    name: str
    num: int | None
    jockey_id: str | None
    jockey_src: str  # "meta"(予測の時点)/ "db"(結果の記録)/ ""(不明)
    weight: float | None
    waku: int | None


class PrevStyleIndex:
    """前走の脚質(jockey_lore.style_of と同じ: 1角の通過順位と頭数)。keiba.db・keiba_hist.db を読み取り専用で。同じ日の走は前走にしない。"""

    def __init__(self, conns):
        hc, by_horse = {}, {}
        for conn in conns:
            dates = {rid: d for rid, d in conn.execute("select race_id, date from races")}
            rows = conn.execute("select race_id, horse_id, passing_order, win_odds from entries").fetchall()
            for rid, hid, _p, odds in rows:
                if odds:
                    hc[rid] = hc.get(rid, 0) + 1
            for rid, hid, passing, odds in rows:
                if hid and odds and rid in dates and dates[rid]:
                    by_horse.setdefault(hid, []).append((dates[rid], passing, rid))
        self.by_horse = {h: sorted(v) for h, v in by_horse.items()}
        self.hc = hc

    def prev_style(self, horse_id: str, date: str) -> str | None:
        prev = None
        for d, passing, rid in self.by_horse.get(horse_id, []):
            if d >= date:
                break
            prev = (passing, self.hc.get(rid, 0))
        return jl.style_of(*prev) if prev else None


def horses_of(row, probs: dict, meta_file: Path | None) -> list[Horse]:
    """予想の馬(probs のキー = horse_id)に、馬番・騎手(meta の jockey_id、無ければ DB)・斤量・枠を付ける。"""
    mf = {}
    if meta_file is not None and meta_file.exists():
        try:
            d = json.loads(meta_file.read_text(encoding="utf-8"))
            mf = {h.get("name"): h for h in d.get("horses") or []}
        except (OSError, ValueError):
            mf = {}
    m, by_name = row["meta"], row["res"]["by_name"]
    out = []
    for k, v in probs.items():
        name = v.get("name")
        h = mf.get(name) or {}
        hm = m["horses"].get(name, {})
        db = by_name.get(name, {})
        jid, src = (h.get("jockey_id"), "meta") if h.get("jockey_id") else ((row.get("db_jockeys") or {}).get(k), "db")
        out.append(Horse(k, name, hm.get("num") or db.get("num"), jid, src if jid else "",
                         h.get("weight") if h.get("weight") is not None else hm.get("weight"), hm.get("frame") or db.get("frame")))
    return out


def trial_hits(row, idx: PrevStyleIndex | None, meta_dir: Path) -> dict:
    """{"hits": {key: [候補…]}, "src": "pre"/"final", "reason": 判定できない理由 or None, "db_jockey": 結果の騎手を使った頭数}。"""
    if not row.get("a1"):
        return {"hits": {}, "src": None, "reason": "A1 の予想がない"}
    p, src = row["a1"]
    probs = json.loads(p["probs_json"]) if p["probs_json"] else {}
    if row.get("surface") not in ("芝", "ダート"):
        return {"hits": {}, "src": None, "reason": "芝・ダートの平地のレースではない"}
    if src in ("pre", "auto"):
        odds, osrc = (json.loads(p["odds_json"]) if p["odds_json"] else {}), "pre"
    else:
        odds, osrc = {v["name"]: v["odds"] for v in row["res"]["by_name"].values() if v["odds"]}, "final"
    if not odds:
        return {"hits": {}, "src": None, "reason": "発走前のオッズがない" if osrc == "pre" else "確定オッズがない"}
    pop = _popularity(odds)
    horses = horses_of(row, probs, meta_dir / f"{row['rid']}.json")
    if not horses or all(h.jockey_id is None for h in horses):
        return {"hits": {}, "src": osrc, "reason": "騎手を確認できない"}
    weights = [h.weight for h in horses if h.weight is not None]
    mean_w = sum(weights) / len(weights) if weights else None
    m = row["meta"]
    name, conds = m.get("name") or "", m.get("conditions") or ""
    debut = "新馬" in name or "新馬" in conds
    dist = row.get("distance")
    conds_map = site_conditions()
    out, n_db = {}, 0
    for h in horses:
        if h.jockey_id is None or h.name not in pop:
            continue
        n_db += h.jockey_src == "db"
        r = jl.Row(row["rid"], row["date"], h.jockey_id, pop[h.name], float(odds[h.name]), h.waku, row["surface"], row["tcode"], dist,
                   bool(mean_w is not None and h.weight is not None and h.weight <= mean_w - 2),
                   idx.prev_style(h.key, row["date"]) if idx else None, None, None, debut, bool(HIRABA.match(name)),
                   0, 0, 0.0, 0.0, 0.0, horse_id=h.key)
        hit = [c for c, ok in tr.hits_for(r, conds_map, list(tr.CANDIDATES)).items() if ok and c in LABELS]
        if hit:
            out[h.key] = hit
    return {"hits": out, "src": osrc, "reason": None, "db_jockey": n_db}


def site_conditions() -> dict:
    conds = dict(tr.conditions())
    for cid, ov in SITE_OVERRIDES.items():
        conds[cid] = (conds[cid][0], ov["cond"])
    return conds


def site_spec(cid: str) -> dict:
    spec = dict(tr.CANDIDATES[cid])
    if cid in SITE_OVERRIDES:
        spec["size"] = SITE_OVERRIDES[cid]["size"]
    return spec


def shown(cid: str) -> bool:
    """画面に出す候補か(phase276)。仮の量の絶対値が MIN_SHOW 未満なら出さない。KEEP_UNDER は出す。"""
    return cid in KEEP_UNDER or abs(site_spec(cid)["size"]) >= MIN_SHOW


def shown_hits(trial: dict | None) -> dict:
    """{馬キー: [画面に出す候補]}。出す候補の無い馬は入れない。trial["hits"](印の重なりの記録に回る)は変えない。"""
    out = {}
    for k, cs in ((trial or {}).get("hits") or {}).items():
        keep = [c for c in cs if shown(c)]
        if keep:
            out[k] = keep
    return out


def tag_html(cid: str, esc) -> str:
    spec = site_spec(cid)
    sign = "minus" if spec["size"] < 0 else "plus"
    kind = "3着内率" if spec["kind"] == "top3" else ("勝率" if spec["kind"] == "win" else "勝ちの割合")
    # ⚠ と「2021〜24 年では予測が悪くなる向き」の注記はマイナスの札だけに出す(2026-11-21 ユーザー
    # 「プラスの要件なら ⚠ を出す必要がない」。⚠ はこのサイトでは危険な人気馬の印)
    stage_a = STAGE_A_WARN.get(cid) if sign == "minus" else None
    # 押したときの説明は 1〜2 文(phase228)。区分・段 A の詳しい注記は書かない
    title = (f"過去の兆候から選んだ騎手の傾向。{kind}を{spec['size'] * 100:+.1f}ポイントと仮に見ている。"
             + (stage_a.split("(")[0] + "。" if stage_a else ""))
    warn = " ⚠" if stage_a else ""
    cls = "warn" if sign == "minus" else "blue"
    return f"<span class='tag {cls}' title='{esc(title)}'>{esc(LABELS[cid])}{warn}</span>"


def section_html(trial: dict | None, probs: dict, esc) -> str:
    """分析マークの欄に入れる「騎手の傾向(探索・参考)」。1 ポイント未満の候補は出さない(phase276)。"""
    if not trial:
        return ""
    head = "<h3 style='margin-top:14px'>騎手の傾向</h3>"  # 「(探索・参考)」は外した(11/16 ユーザー「探索…意味わからん」)
    if trial.get("reason"):
        return head + f"<p>判定できない({esc(trial['reason'])})</p>"
    hits = shown_hits(trial)
    if not hits:
        return head + "<p><b>該当なし</b></p>"
    lines = "".join(f"<div>{esc(probs.get(k, {}).get('name', k))} {' '.join(tag_html(c, esc) for c in cs)}</div>"
                    for k, cs in hits.items())
    notes = []
    if trial.get("src") == "final":
        notes.append("一括の予想のため人気は確定オッズ")
    if trial.get("db_jockey"):
        notes.append("騎手は結果の記録(予測の時点の記録が無い)")
    extra = f"<p class='note'>{esc('・'.join(notes))}</p>" if notes else ""
    return head + lines + extra + f"<p class='note ex'>{esc(NOTE)}</p>"
