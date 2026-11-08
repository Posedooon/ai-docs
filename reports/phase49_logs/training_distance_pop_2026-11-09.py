"""調教の速さ・本数・種類 × 芝ダ × 距離と成績を、1〜3 番人気に絞って見る(記述)。読むだけ。

2026-11-09 のユーザーの答え「人気馬で見る」(training_distance_2026-11-09.py の結果で、時計が遅い・本数が少ない側の
複勝の回収率が低めだったので、危ない人気馬の材料になるかを見る)。数え方は回す前に固定(結果を見て足さない):

- 読み込み・距離の帯・速さと本数の段の境・種類・見込み(同じ芝ダ・距離の帯の中の人気の順位ごとの全馬の 3着内率)・
  区間(開催日のまとまりのブートストラップ 2,000 回の 95%、同じ引き直し)は training_distance_2026-11-09.py と同じ
  (その関数をそのまま読む。段の境は全出走馬で作るので前と同じ値)。
- 対象は人気(確定)の 1〜3 番人気だけ。帯ごとに 1〜3 番人気の全体も参考に並べる。
- 群: 坂路のラスト1F・坂路の 4F・ウッドのラスト1F(速い・中・遅い)、本数(記録なし・少ない・中・多い)、
  坂路のラスト1F × 本数の 4 マス(速い×多い・速い×少ない・遅い×多い・遅い×少ない)、種類(坂路だけ・ウッドだけ・両方)。
- 比べ(見込みとの差と複勝の回収率の差): 前と同じ 速い − 遅い(3 つ)・多い − 少ない・遅い×多い − 速い×少ない・
  ウッドだけ − 坂路だけ・両方 − 坂路だけ に、多い − 記録なし と 速い×多い − 遅い×少ない を足す(9 × 帯 7。4 マスは
  坂路のラスト1F だけで、前の坂路の 4F の 4 マスは外した)。
  距離で効き方が違うか(芝 〜1400 − 2300〜、ダ 〜1400 − 1900〜)も同じ 9 で。前半・後半の点推定も前と同じ。
  (説明の比べの数は回した後に 10 → 9 に直した。コードと結果は同じ)

  .venv\\Scripts\\python.exe reports\\phase49_logs\\training_distance_pop_2026-11-09.py <要約の書き出し先>
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("td", HERE / "training_distance_2026-11-09.py")
td = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(td)
OUT = Path(__file__).with_suffix(".json")
POP = (1, 3)


def main(summary_path: str | None) -> None:
    rows = td.load_runners()
    slope, _ss = td.load_training("slope")
    wood, _ws = td.load_training("wood")
    td.attach(rows, slope, wood)
    bt = td.Boot(rows)
    cuts = {m: td.tert_cut([r[m] for r in rows if r[m] is not None]) for m, _l, _s in td.SPEEDS}
    q1, q2 = td.tert_cut([r["n14"] for r in rows if r["load_ok"] and r["n14"] >= 1])
    for r in rows:
        for m, _l, _s in td.SPEEDS:
            v = r[m]
            a, b = cuts[m]
            r["lv_" + m] = None if v is None else ("速い" if v <= a else ("遅い" if v > b else "中"))
        n = r["n14"]
        r["lv_load"] = None if not r["load_ok"] else ("記録なし" if n == 0 else ("少ない" if n <= q1 else ("多い" if n >= q2 else "中")))
        sp, ld = r["lv_l1"], r["lv_load"]
        r["lv_x"] = f"{sp}×{ld}" if sp in ("速い", "遅い") and ld in ("多い", "少ない") else None
    P = [r for r in rows if r["pop"] is not None and POP[0] <= r["pop"] <= POP[1]]

    groupings = [(lab, (lambda m: lambda r: r["lv_" + m])(m), ("速い", "中", "遅い"), src) for m, lab, src in td.SPEEDS]
    groupings += [("本数", lambda r: r["lv_load"], ("記録なし", "少ない", "中", "多い"), "wood"),
                  ("坂路のラスト1F×本数", lambda r: r["lv_x"], ("速い×多い", "速い×少ない", "遅い×多い", "遅い×少ない"), "wood"),
                  ("種類", lambda r: r["kind"], ("坂路だけ", "ウッドだけ", "両方"), "wood")]
    CON = {"坂路のラスト1F": [("速い − 遅い", "速い", "遅い")], "坂路の4F": [("速い − 遅い", "速い", "遅い")],
           "ウッドのラスト1F": [("速い − 遅い", "速い", "遅い")],
           "本数": [("多い − 少ない", "多い", "少ない"), ("多い − 記録なし", "多い", "記録なし")],
           "坂路のラスト1F×本数": [("遅い×多い − 速い×少ない", "遅い×多い", "速い×少ない"), ("速い×多い − 遅い×少ない", "速い×多い", "遅い×少ない")],
           "種類": [("ウッドだけ − 坂路だけ", "ウッドだけ", "坂路だけ"), ("両方 − 坂路だけ", "両方", "坂路だけ")]}

    out: dict = {"window": [td.FROM, td.TO], "pop": list(POP), "runners": len(rows), "pop_runners": len(P),
                 "cuts": {**cuts, "n14": [q1, q2]}, "all_pop": {}, "cells": {}, "contrasts": {}, "dist_diff": {}, "halves": {}}
    txt = [f"runners={len(rows)} 1〜3番人気={len(P)} cuts={out['cuts']}"]
    keys = [(s, bn) for s in td.BANDS for bn, _lo, _hi in td.BANDS[s]]
    sub = {(s, bn): [r for r in P if r["surf"] == s and r["band"] == bn] for s, bn in keys}
    for s, bn in keys:
        c, _rep = bt.cell(sub[(s, bn)])
        out["all_pop"][f"{s} {bn}"] = c
        txt.append(f"1〜3番人気の全体 {s} {bn}: n={c['n']} 勝{c['win']} 複{c['top3']} 見込み差{c['exp_diff']} 単{c['win_roi']} 複回{c['place_roi']}{c['ci']['place_roi']}")
    reps: dict = {}
    n_con = n_d = n_p = 0
    bad_cells = []
    for gname, fn, levels, src in groupings:
        out["cells"][gname] = {}
        for s, bn in keys:
            key = f"{s} {bn}"
            out["cells"][gname][key] = {}
            for lv in levels:
                c, rep = bt.cell([r for r in sub[(s, bn)] if fn(r) == lv])
                out["cells"][gname][key][lv] = c
                reps[(gname, key, lv)] = rep
                ci = c.get("ci", {})
                if ci and ci["exp_diff"][1] is not None and ci["exp_diff"][1] < 0:
                    bad_cells.append(f"{gname} {key} {lv}")
                txt.append(f"{gname} {key} {lv}: n={c['n']} 勝{c.get('win')} 複{c.get('top3')} 見込み差{c.get('exp_diff')}{ci.get('exp_diff', '')} "
                           f"単{c.get('win_roi')}{ci.get('win_roi', '')} 複回{c.get('place_roi')}{ci.get('place_roi', '')}")
        for cname, a, b in CON[gname]:
            ck = f"{gname} {cname}"
            out["contrasts"][ck], out["halves"][ck] = {}, {}
            for s, bn in keys:
                key = f"{s} {bn}"
                con = td.contrast([reps[(gname, key, a)], reps[(gname, key, b)]], [1, -1])
                out["contrasts"][ck][key] = con
                hv = {}
                for hn, h0, h1 in td.HALVES[src]:
                    hs = [r for r in sub[(s, bn)] if h0 <= r["date"] <= h1]
                    pa, pb = bt.point([r for r in hs if fn(r) == a]), bt.point([r for r in hs if fn(r) == b])
                    hv[hn] = (round(pa["exp_diff"] - pb["exp_diff"], 2)
                              if pa.get("exp_diff") is not None and pb.get("exp_diff") is not None else None)
                out["halves"][ck][key] = hv
                if con:
                    n_con += 1
                    n_d += con["d"]["off0"]
                    n_p += con["p"]["off0"]
                    txt.append(f"比べ {ck} {key}: 見込み差 {con['d']['pt']}{con['d']['ci']} 複回 {con['p']['pt']}{con['p']['ci']} 前後半 {hv}")
            for s in td.BANDS:
                sh, lg = td.SHORT_LONG[s]
                dd = td.contrast([reps[(gname, f"{s} {sh}", a)], reps[(gname, f"{s} {sh}", b)],
                                  reps[(gname, f"{s} {lg}", a)], reps[(gname, f"{s} {lg}", b)]], [1, -1, -1, 1])
                out["dist_diff"][f"{ck} {s} {sh} − {lg}"] = dd
                if dd:
                    n_con += 1
                    n_d += dd["d"]["off0"]
                    n_p += dd["p"]["off0"]
                    txt.append(f"距離の差 {ck} {s} {sh} − {lg}: 見込み差 {dd['d']['pt']}{dd['d']['ci']} 複回 {dd['p']['pt']}{dd['p']['ci']}")
    out["n_cells"] = bt.n_cells
    out["n_contrasts"] = n_con
    out["n_off0"] = {"exp_diff": n_d, "place_roi": n_p}
    out["cells_upper_below0"] = bad_cells
    txt.append(f"見込み差の区間の上が 0 未満の群 {len(bad_cells)}: {bad_cells}")
    txt.append(f"セル {bt.n_cells} 比べ {n_con} 区間が 0 を外れた 見込み差 {n_d}・複回 {n_p}(偶然なら {round(0.05 * n_con, 1)} 前後)")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if summary_path:
        Path(summary_path).write_text("\n".join(txt) + "\n", encoding="utf-8")
    print(f"ok cells={bt.n_cells} contrasts={n_con} -> {OUT.name}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
