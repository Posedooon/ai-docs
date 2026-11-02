"""重賞特化予想(試験)(phase96、reports/phase96_graded_special_plan.md)。A1 とは別の参考の予想。

特化の 3着内率 = A1 の 3着内率 + 材料の量の和(和は ±8pt で頭打ち、0.01〜0.99)。材料:
- M1 重賞の候補(phase95 の 15 件のうち馬体重以外): 候補ごとに ±2pt
- M2 前走逃げ勝ち(H003 の定義: 前走が中央・365 日以内・1 角先頭・1着): −3pt
- M3 当日の内外の偏り(track_bias_live の発走前の最後の記録の馬ごとの delta_pt): その値
- M4 予想の隊列(展開予想の 3 角の順位を頭数で 3 等分)で「前」: −0.7pt
- M5 「前」の馬は M3 を 1.5 倍
A1 の確率・本命・買い目は変えない。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "reports" / "phase96_logs"
FIXED = LOGS / "fixed.json"
END, EVAL_FROM = "2027-03-10", "2027-03-31"
AMOUNTS = {"M1": 0.02, "M2": -0.03, "M4": -0.007, "M5": 1.5, "CAP": 0.08}
MATERIALS = ("M1", "M2", "M3", "M4", "M5")
MARKS = ("◎", "○", "▲", "△", "☆")  # サイトの A1 の印と同じ(3着内率の順の 1〜5 位)
HASHED = ["scripts/graded_special.py", "reports/phase96_graded_special_plan.md", "reports/phase95_logs/fixed.json"]
NOTE = ("重賞特化予想(試験・phase96): 重賞の候補・前走逃げ勝ち・当日の内外の偏り・予想の位置を A1 の 3着内率に足した参考の並び。"
        "材料の効果はどれも確認されていない(量は仮の値)。A1 の予想・買い目には使っていない。2027-03 に前向きの記録をまとめて見る")


def prev_front_win(idx, hid: str | None, date: str) -> bool:
    """H003 の定義(phase37 H8): 前走(中央、365 日以内)の通過順位の最初が 1 で 1着。"""
    if not hid:
        return False
    p = idx.prev_of(hid, date)
    if not p:
        return False
    d0, rid0, fin0 = p
    from graded_trends import _days
    if fin0 != 1 or _days(date, d0) > 365:
        return False
    pr = idx.prun.get((hid, rid0))
    first = next((int(v) for v in ((pr[1] if pr else "") or "").split("-") if v.isdigit()), None)
    return first == 1


def front_set(replay: list[dict]) -> dict:
    """展開予想の馬(num・corners)から {馬番: 前・中・後}。位置の無い馬は入れない。"""
    known = [h for h in replay if h.get("num") and h.get("corners") and not h.get("no_position")]
    n = len([h for h in replay if h.get("num")])
    if not known or not n:
        return {}
    k = max(1, round(n / 3))
    return {h["num"]: ("前" if h["corners"][0] <= k else "後" if h["corners"][0] > n - k else "中") for h in known}


def bias_deltas(rec: dict | None) -> dict:
    """track_bias_live の記録の馬ごとの {馬番: (側, delta_pt)}。対象外・まだ記録が無いときは空。"""
    if not rec or rec.get("excluded") or rec.get("b_day") is None:
        return {}
    try:
        return {h["number"]: (h.get("side"), float(h.get("delta_pt") or 0.0)) for h in json.loads(rec.get("horses_json") or "[]")}
    except (ValueError, TypeError, KeyError):
        return {}


def adjust(cands: list[str], cand_signs: dict, front_win: bool, bias: tuple | None, pos: str | None,
           drop: str | None = None) -> tuple[float, list[str]]:
    """1 頭の量の和と理由。drop は 1 つ抜いた版(評価)の材料。"""
    total, why = 0.0, []
    if drop != "M1":
        from graded_candidates import LABELS
        for c in cands:
            s = 1 if cand_signs[c] == "+" else -1
            total += s * AMOUNTS["M1"]
            why.append(f"{LABELS.get(c, c)}{'+' if s > 0 else '−'}")
    if front_win and drop != "M2":
        total += AMOUNTS["M2"]
        why.append("前走逃げ勝ち−")
    if bias and drop != "M3":
        side, d = bias
        mult = AMOUNTS["M5"] if (pos == "前" and drop != "M5") else 1.0
        total += d / 100 * mult
        if side in ("有利", "不利"):
            why.append(f"当日の偏りで{side}{'(前で強め)' if mult > 1 else ''}")
    if pos == "前" and drop != "M4":
        total += AMOUNTS["M4"]
        why.append("予想で前−")
    return max(-AMOUNTS["CAP"], min(AMOUNTS["CAP"], total)), why


def special(horses: list[dict], cand_signs: dict, drop: str | None = None) -> list[dict]:
    """horses: [{key, name, num, top3(A1), cands, front_win, bias, pos}] → 特化の 3着内率の高い順(印つき)。"""
    out = []
    for h in horses:
        if h.get("top3") is None:
            continue
        adj, why = adjust(h.get("cands") or [], cand_signs, h.get("front_win", False), h.get("bias"), h.get("pos"), drop)
        out.append({**h, "adj": adj, "why": why, "sp": min(0.99, max(0.01, h["top3"] + adj))})
    out.sort(key=lambda x: (-x["sp"], x.get("num") or 99))
    for i, x in enumerate(out):
        x["mark"] = MARKS[i] if i < len(MARKS) else ""
    return out


def section_html(rows: list[dict], a1_top: str | None, esc, has_bias: bool, has_pos: bool) -> str:
    if not rows:
        return ""
    lines = []
    for x in rows[:8]:
        moved = f"(A1 の印 {x['a1_mark']})" if x.get("a1_mark") and x["a1_mark"] != x["mark"] else ""
        lines.append(f"<div><b>{esc(x['mark'] or '・')}</b> {esc(str(x.get('num') or ''))} {esc(x['name'])} "
                     f"{x['sp'] * 100:.1f}%(A1 {x['top3'] * 100:.1f}% {x['adj'] * 100:+.1f}pt){esc(moved)}"
                     + (f" <span class='note'>{esc('・'.join(x['why']))}</span>" if x["why"] else "") + "</div>")
    miss = [s for s, ok in (("当日の偏りの記録", has_bias), ("予想の隊列", has_pos)) if not ok]
    extra = f"<p class='note'>{esc('・'.join(miss))}が無いので、その材料は使っていない</p>" if miss else ""
    same = "(◎ は A1 と同じ)" if a1_top and rows[0]["key"] == a1_top else "(◎ が A1 と違う)"
    return (f"<section class='info' style='margin-top:14px'><h3>重賞特化予想(試験){esc(same)}</h3>{''.join(lines)}{extra}"
            f"<p class='note ex'>{esc(NOTE)}</p></section>")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def fix() -> int:
    from datetime import date, timedelta
    if FIXED.exists():
        print(f"既に固定済みです: {FIXED}")
        return 1
    today = date.today()
    d = {"fixed_on": today.isoformat(), "start": (today + timedelta(days=1)).isoformat(), "end": END, "eval_from": EVAL_FROM,
         "amounts": AMOUNTS, "hashes": {p: sha256_file(ROOT / p) for p in HASHED}}
    LOGS.mkdir(parents=True, exist_ok=True)
    FIXED.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(d, ensure_ascii=False), "| fixed.json sha256", sha256_file(FIXED))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(fix() if "--fix" in sys.argv else print(__doc__))
