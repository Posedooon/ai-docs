"""phase120 重賞の「消し条件」(0-0-0-N の掛け合わせ)の表示(reports/phase120_graded_fade_display_design.md)。

- 記述の表示だけ。検定なし・記録なし。予想の確率・本命・買い目・見送りは変えない。
- 過去の回は phase81 の主の回と同じ(同じレース名・場・面・距離・月 ±1、2000〜2025、その日より前)。
- 条件は graded_elim.conds(発走前に分かる物だけ)+ コースの出走歴・キャリア・休み明け何戦目・父/母父サンデー系。
- 消し条件 = 単独か 2 条件の組で 3着内 0 頭 かつ 出走 MIN_N 頭以上。単独で満たす物を含む組は出さない。出走の多い順に TOP 行。
"""
from __future__ import annotations

import re
from collections import defaultdict
from itertools import combinations

import graded_elim as ge
import graded_master as gm
import graded_trends as gt

MIN_N, TOP = 25, 10
SUNDAY = "サンデーサイレンス"
NOTE = ("消し条件(参考): 同じ条件の過去の回で 3着内が無かった条件の組(出走 25 頭以上)。数千の組から後で選んだ数字で、"
        "人気を考えると同じ人気の馬との差は小さい(探索: 1〜4pt)。予想の確率・本命・買い目・見送りには使っていない")  # 画面に phase の番号を出さない(2026-11-03)

_wc_cache: dict = {}


def wc_map(idx: gt.Index) -> dict:
    """{(horse_id, race_id): 斤量}。索引の出走の列と、2019 以前の馬の成績(keiba_graded.db)から。プロセスで 1 回だけ作る。"""
    key = id(idx)
    if key in _wc_cache:
        return _wc_cache[key]
    out = {}
    for rid, rows in idx.entries.items():
        for hid, *_x, num in rows:
            d = idx.detail.get((rid, num))
            if hid and d and d[2]:
                out[(hid, rid)] = d[2]
    try:
        g = ge.ro("keiba_graded.db")
        for hid, rid, wc in g.execute("select horse_id, race_id, weight_carried from horse_runs_ext where weight_carried is not null"):
            out.setdefault((hid, rid), wc)
        g.close()
    except Exception:  # noqa: BLE001 - 無ければ索引の分だけ
        pass
    _wc_cache[key] = out
    return out


def extra_conds(idx: gt.Index, hid: str | None, date_: str, tcode: str | None, surface, distance) -> list[str]:
    """コースの出走歴・キャリア・休み明け何戦目・父/母父サンデー系。"""
    out = []
    if not hid:
        return out
    prior = idx.prior(hid, date_)
    if prior:
        out.append(f"N:{gt._career(len(prior))}")
        out.append(f"L:{gt._layoff([d for d, _r, _f in prior], date_)}")
        if tcode and surface and distance:
            same = [rid for _d, rid, _f in prior if rid[4:6] == tcode and idx._course_of(rid)[1:] == (surface, distance)]
            out.append("O:同じコースに出走歴あり" if same else "O:同じコースは初出走")
    s, ds, ss = idx.ped.get(hid, (None, None, None))
    if s or ss:
        out.append("B:父サンデー系" if SUNDAY in (s, ss) else "B:父サンデー系以外")
    if ds:
        out.append("G:母父サンデー系" if ds == SUNDAY else "G:母父サンデー系以外")
    return out


def horse_conds(idx: gt.Index, wc_of: dict, hid, date_, grade, tcode, surface, distance, frame, jid, *, sex, age, wc, aff,
                mixed_age, mixed_sex) -> set[str]:
    prev = idx.prev_of(hid, date_) if hid else None
    c = ge.conds(idx, hid, date_, grade, surface, distance, frame, jid, sex=sex, age=age, wc=wc, aff=aff, mixed_age=mixed_age,
                 mixed_sex=mixed_sex, prev_wc=wc_of.get((hid, prev[1])) if prev and hid else None)
    return set(c) | set(extra_conds(idx, hid, date_, tcode, surface, distance))


def main_runs(idx: gt.Index, name: str | None, date_: str, tcode, surface, distance) -> list:
    """phase81 の主の回 [(Race, rows)]。rows は着順のある出走。"""
    name = gt.canon(name)
    out = []
    for r in sorted(idx.by_name.get(name or "", []), key=lambda x: x.date or ""):
        if not r.date or r.date >= date_ or not (gt.FIRST <= r.date <= gt.LAST) or idx.grades.get(r.rid) not in gm.GRADED:
            continue
        if (r.tcode, r.surface, r.distance) != (tcode, surface, distance) or not gt._month_near(r.date, date_):
            continue
        rows = [x for x in idx.entries.get(r.rid, []) if x[3]]
        if rows:
            out.append((r, rows))
    return out


def past_rows(idx: gt.Index, wc_of: dict, runs: list) -> list[tuple[set, bool]]:
    """過去の回の馬ごとの (条件の集合, 3着内)。"""
    out = []
    for r, rows in runs:
        details = {num: idx.detail.get((r.rid, num)) for *_x, num in rows}
        ages = [d[1] for d in details.values() if d and d[1]]
        sexes = [d[0] for d in details.values() if d and d[0]]
        mixed_age, mixed_sex = any(a >= 4 for a in ages), any(s in ("牡", "セ") for s in sexes)
        grade = idx.grades.get(r.rid)
        for hid, pp, jid, fin, _pop, num in rows:
            d = details.get(num) or (None,) * 6
            c = horse_conds(idx, wc_of, hid, r.date, grade, r.tcode, r.surface, r.distance, pp, jid, sex=d[0], age=d[1], wc=d[2],
                            aff=d[3], mixed_age=mixed_age, mixed_sex=mixed_sex)
            out.append((c, fin <= 3))
    return out


def select(rows: list[tuple[set, bool]], min_n: int = MIN_N, top: int = TOP) -> list[dict]:
    """3着内 0 かつ出走 min_n 以上の単独・組。単独で満たす物を含む組は出さない。出走の多い順に top 行。"""
    n = defaultdict(int)
    k = defaultdict(int)
    for c, top3 in rows:
        for key in ge.keys_of(sorted(c), True):
            n[key] += 1
            k[key] += top3
    zero_single = {key for key in n if "|" not in key and k[key] == 0 and n[key] >= min_n}
    out = []
    for key in n:
        if k[key] or n[key] < min_n:
            continue
        if "|" in key and any(c in zero_single for c in key.split("|")):
            continue
        out.append({"key": key, "label": " × ".join(c.split(":", 1)[1] for c in key.split("|")), "n": n[key]})
    out.sort(key=lambda x: (-x["n"], x["key"]))
    return out[:top]


def build(idx: gt.Index, name: str | None, date_: str, grade: str | None, tcode, surface, distance, horses: list[dict]) -> dict | None:
    """horses: [{hid, name, num, frame, jockey_id, sex, age, wc}](人気・馬体重・着順は受け取らない)。
    → {"runs": 回数, "years": (最初, 最後), "n_horses": 出走の総数, "rules": [...], "hits": [{name, num, labels}]}。"""
    runs = main_runs(idx, name, date_, tcode, surface, distance)
    if not runs:
        return None
    wc_of = wc_map(idx)
    rows = past_rows(idx, wc_of, runs)
    rules = select(rows)
    out = {"runs": len(runs), "years": (runs[0][0].date[:4], runs[-1][0].date[:4]), "n_horses": len(rows), "rules": rules, "hits": []}
    if not rules or not horses:
        return out
    ages = [h.get("age") for h in horses if h.get("age")]
    mixed_age, mixed_sex = any(a >= 4 for a in ages), any(h.get("sex") in ("牡", "セ") for h in horses)
    for h in horses:
        c = horse_conds(idx, wc_of, h.get("hid"), date_, grade, tcode, surface, distance, h.get("frame"), h.get("jockey_id"), sex=h.get("sex"),
                        age=h.get("age"), wc=h.get("wc"), aff=idx.detail.get((h.get("rid"), h.get("num")), (None,) * 6)[3] if h.get("rid") else None,
                        mixed_age=mixed_age, mixed_sex=mixed_sex)
        labels = [r["label"] for r in rules if set(r["key"].split("|")) <= c]
        if labels:
            out["hits"].append({"name": h.get("name"), "num": h.get("num"), "labels": labels})
    out["hits"].sort(key=lambda x: (-len(x["labels"]), x["num"] or 0))
    return out


def horses_from_row(row: dict, hs: list) -> list[dict]:
    """build_site の行(出馬表 meta)と sjt.horses_of の馬から、build() に渡す形を作る。性齢は meta の sex_age。"""
    meta = {h.get("num"): h for h in (row.get("meta") or {}).get("horses") or [] if isinstance(h, dict)}
    out = []
    for h in hs:
        m = meta.get(h.num) or {}
        mm = re.match(r"(牡|牝|セ)(\d+)", m.get("sex_age") or "")
        out.append({"hid": h.key, "name": h.name, "num": h.num, "frame": h.waku, "jockey_id": h.jockey_id, "rid": row.get("rid"),
                    "sex": mm.group(1) if mm else None, "age": int(mm.group(2)) if mm else None, "wc": h.weight})
    return out


def html(fade: dict | None, esc) -> str:
    if not fade or not fade.get("rules"):
        return ""
    y0, y1 = fade["years"]
    head = (f"<h4 style='margin:10px 0 2px'>消し条件(参考)<span class='note'> 過去 {fade['runs']} 回({esc(y0)}〜{esc(y1)}年、"
            f"{fade['n_horses']} 頭)で 3着内なし・出走 {MIN_N} 頭以上</span></h4>")
    rows = "".join(f"<tr><td>{esc(r['label'])}</td><td class='num'>0-0-0-{r['n']}</td>"
                   f"<td class='num'>{r['n'] / fade['n_horses'] * 100:.0f}%</td></tr>" for r in fade["rules"])
    table = (f"<div class='scroll'><table><tr><th style='text-align:left'>条件</th><th>成績</th><th>出走の割合</th></tr>{rows}</table></div>")
    if fade["hits"]:
        def one(h):
            multi = len(h["labels"]) >= 2
            nm = f"{esc(str(h['num'] or ''))} {esc(h['name'] or '')}"
            return (f"<div class='gd-row'>{'<b>' if multi else '<span>'}{nm}{'</b>' if multi else '</span>'}"
                    + (" <span class='tag warn'>2本以上</span>" if multi else "")
                    + f"<span class='gd-why'>{esc('・'.join(h['labels']))}</span></div>")
        hits = "".join(one(h) for h in fade["hits"])
        n_multi = sum(1 for h in fade["hits"] if len(h["labels"]) >= 2)
        hits = (f"<p style='margin:8px 0 2px'><b>消し条件に当たる馬</b>({len(fade['hits'])} 頭、2 本以上 {n_multi} 頭)"
                f"<span class='note'> 太字 = 2 本以上に当たる(過去の検証で同じ人気の馬より −3.5pt。1 本だけは −2.3pt、1〜3 番人気は差なし)</span></p>{hits}")
    else:
        hits = "<p>今回の出走馬に当たる物はない</p>"
    return head + table + hits
