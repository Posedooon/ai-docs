"""phase313 5 章: site_nar.py への差し込みの確かめ(2026-11-19)。記録は書かない。

- 前の版 = 本体の scripts/site_nar.py、後の版 = worktree の scripts/site_nar.py(--wt)。同じ 1 回の読み込みの行で両方の画面の
  文字を作って比べる(_build_nar は呼ばない。記録を書く関数 site_signals.record・site_nar_value.record・
  site_place_trial.record・record_errors.note・site_nar_bancho.ensure は呼ばれたら数えるだけの物に替える。
  site_corner の作り置きを書く attach_corner は両方で飛ばす)。
- A 切った状態(本物の config = from 2099): 全部のレースのレース詳細・一覧のカード(直前の画面の材料を含む)・日のページ・
  一覧のページが前の版と同じ。
- B 試しの設定(from を 2026-10-11 に置いた写し。本物は 2099 のまま): 後の版で全部の行を 4 か所(レース詳細の全頭の一覧・
  印のカード・一覧のカードの ◎・直前の画面の ◎)に通し、例外 0・r["horses"] と r["venue"] が変わらない・判定と買い目A・
  印(と HTML に描いた印の並び)が前の版と同じ。発走前の馬場の記録(phase289)は 11/15 から。それより前の日は
  **確かめのためだけの代わり**(DB の正式の馬場)を一時の置き場に作って使う(画面の本番の材料ではない)。
  足し引きを付ける時間(全部の日をまとめて 1 回)を測る。
- 見本: 本物の記録の日のレースから、phase313 だけが当たるレースと phase305 と重なるレースを 1 つずつ、後の版のページを書く。

使い方(本体のフォルダで): uv run python -B reports/phase313_logs/check_insert.py --wt <worktree> --sample-dir <置き場>
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import copy  # noqa: E402
import importlib.util  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

TODAY = "2026-11-19"
TRIAL_FROM = "2026-10-11"
REAL_WX_FROM = "2026-11-15"
MARK_RE = re.compile(r"<b class='mark'>(.)</b>\s*<span class='waku[^']*'[^>]*>(\d+)</span>")
SNAP = ("data/place_trial", "data/nar_value", "data/signals", "data/bancho", "logs")


def snapshot() -> dict:
    out = {}
    for rel in SNAP:
        p = ROOT / rel
        files = [p] if p.is_file() else (sorted(p.glob("*")) if p.exists() else [])
        for f in files:
            if f.is_file() and (rel != "logs" or f.name.startswith("record_errors")):
                st = f.stat()
                out[str(f.relative_to(ROOT))] = (st.st_size, st.st_mtime_ns)
    return out


def load_new(wt: Path, old):
    saved = list(sys.path)
    spec = importlib.util.spec_from_file_location("site_nar_wt", wt / "scripts" / "site_nar.py")
    new = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(new)
    sys.path[:] = saved  # worktree の src を後ろの import に使わない
    new.NAR_PRE_DIR, new.FORMATION_ACC_FILE = old.NAR_PRE_DIR, old.FORMATION_ACC_FILE
    new.pre_check.__defaults__ = old.pre_check.__defaults__
    new.formation_acc.__defaults__ = old.formation_acc.__defaults__
    return new


def by_date(rows):
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["race_date"], []).append(r)
    return out


def render(mod, rows, conn) -> dict:
    """_build_nar と同じ順で、ページの文字とカードを作る(書かない・記録しない)。例外は数えて続ける。"""
    mod._RESULT_MEMO = {}
    pages, cards, errs = {}, {}, []
    bd = by_date(rows)
    for d, rs in bd.items():
        rs_sorted = sorted(rs, key=lambda x: (x["track"], x["race_number"] or 0))
        for i, r in enumerate(rs_sorted):
            prev_r = rs_sorted[i - 1] if i > 0 and rs_sorted[i - 1]["track"] == r["track"] else None
            next_r = rs_sorted[i + 1] if i + 1 < len(rs_sorted) and rs_sorted[i + 1]["track"] == r["track"] else None
            try:
                pages[f"nar_race_{r['race_id']}.html"] = mod.race_page(r, conn, prev_r, next_r, TODAY)
                cards[r["race_id"]] = repr(mod.card(r, conn, TODAY))
            except Exception as exc:  # noqa: BLE001
                errs.append(f"{r['race_id']}: {type(exc).__name__}: {exc}")
        try:
            pages[f"nar_day_{d.replace('-', '')}.html"] = mod.day_page(d, rs, conn)
        except Exception as exc:  # noqa: BLE001
            errs.append(f"day {d}: {type(exc).__name__}: {exc}")
    pages["nar_index.html"] = mod.index_page(bd)
    mod._RESULT_MEMO = None
    return {"pages": pages, "cards": cards, "errors": errs}


def standin_weather(rows, conn, base: Path) -> dict:
    """発走前の馬場の記録の置き場(一時)。11/15 からは本物の記録を写し、それより前の日は確かめのためだけの代わり
    (DB の races の正式の馬場と芝ダ)を作る。"""
    import site_nar_going as sg
    real = sg.weather_dir()
    base.mkdir(parents=True, exist_ok=True)
    info = {"real_days": [], "standin_days": [], "standin_races": 0}
    surf = {"ダート": "ダ", "芝": "芝"}
    for d, rs in sorted(by_date(rows).items()):
        src = real / f"nar_{d}.json"
        if d >= REAL_WX_FROM and src.exists():
            shutil.copyfile(src, base / src.name)
            info["real_days"].append(d)
            continue
        races = {}
        for r in rs:
            row = conn.execute("SELECT track_condition, surface FROM races WHERE race_id=?", (r["race_id"],)).fetchone()
            if row and row[0]:
                races[r["race_id"]] = {"surface": surf.get(row[1]), "before_post": {"going": {"value": row[0]}},
                                       "standin": "確かめのためだけの代わり(DB の正式の馬場)"}
        (base / f"nar_{d}.json").write_text(json.dumps({"day": d, "races": races}, ensure_ascii=False), encoding="utf-8")
        info["standin_days"].append(d)
        info["standin_races"] += len(races)
    return info


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wt", type=Path, required=True)
    ap.add_argument("--sample-dir", type=Path, required=True)
    a = ap.parse_args()

    import site_nar as old
    import site_nar_going as sg
    from keiba_ai import nar_display as nd
    calls: list = []
    import record_errors
    import site_nar_bancho
    import site_nar_value
    import site_place_trial
    import site_signals
    site_signals.record = lambda *x, **k: calls.append("site_signals.record")
    site_nar_value.record = lambda *x, **k: calls.append("site_nar_value.record")
    site_place_trial.record = lambda *x, **k: calls.append("site_place_trial.record")
    record_errors.note = lambda kind, *x, **k: calls.append(f"record_errors.note:{kind}")
    site_nar_bancho.ensure = lambda *x, **k: calls.append("site_nar_bancho.ensure") or False
    new = load_new(a.wt, old)
    snap0 = snapshot()
    res: dict = {"today": TODAY}

    rows, conn = old._load(ROOT / "keiba_nar.db")
    t0 = time.monotonic()
    old.attach_formation(rows, conn)
    old.attach_hana(rows, conn, TODAY)
    old.attach_signals(rows, conn)
    old.attach_fade(rows, conn)
    old.attach_value(rows)
    old.attach_venue(rows, conn)
    res["rows"] = len(rows)
    res["days"] = len(by_date(rows))
    res["venue_races"] = sum(1 for r in rows if r.get("venue"))
    res["attach_sec_before_going"] = round(time.monotonic() - t0, 1)
    base = copy.deepcopy(rows)

    # A 切った状態(本物の config)
    ro, rn = copy.deepcopy(base), copy.deepcopy(base)
    new.attach_going(rn, conn)
    a_going = sum(1 for r in rn if r.get("going"))
    po, pn = render(old, ro, conn), render(new, rn, conn)
    diff_pages = sorted(k for k in set(po["pages"]) | set(pn["pages"]) if po["pages"].get(k) != pn["pages"].get(k))
    diff_cards = sorted(k for k in set(po["cards"]) | set(pn["cards"]) if po["cards"].get(k) != pn["cards"].get(k))
    res["A_off"] = {"pages": len(po["pages"]), "cards": len(po["cards"]), "going_races": a_going,
                    "diff_pages": diff_pages[:20], "n_diff_pages": len(diff_pages), "n_diff_cards": len(diff_cards),
                    "errors_old": po["errors"][:10], "errors_new": pn["errors"][:10]}
    res["A_ok"] = a_going == 0 and not diff_pages and not diff_cards and not po["errors"] and not pn["errors"]
    print("A:", json.dumps(res["A_off"], ensure_ascii=False))

    # B 試しの設定(後の版で全部の行を通す)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = json.loads(sg.CONFIG.read_text(encoding="utf-8"))
        cfg["versions"][0]["from"] = TRIAL_FROM
        tcfg = td / "trial_config.json"
        tcfg.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        wx = standin_weather(base, conn, td / "wx")
        real_cfg, real_wx = sg.CONFIG, sg.weather_dir
        sg.CONFIG, sg.weather_dir = tcfg, (lambda: td / "wx")
        try:
            rt = copy.deepcopy(base)
            n_calls = len(calls)
            t1 = time.monotonic()
            new.attach_going(rt, conn)
            sec = time.monotonic() - t1
            cnt = sg.attach(copy.deepcopy(base), conn)  # 件数だけもう一度(同じ値)
            pt = render(new, rt, conn)
        finally:
            sg.CONFIG, sg.weather_dir = real_cfg, real_wx
        res["B_weather"] = {"real_days": wx["real_days"], "standin_days": len(wx["standin_days"]), "standin_races": wx["standin_races"]}
        res["B_attach"] = cnt
        res["B_attach_sec_all_days"] = round(sec, 2)
        res["B_attach_sec_per_day"] = round(sec / max(1, res["days"]), 3)
        bad = {"horses_changed": 0, "venue_changed": 0, "judgement_diff": 0, "marks_diff": 0, "marks_html_diff": 0,
               "shown_mismatch": 0}
        stats = {"going_races": 0, "going_horses": 0, "both_races": 0, "top_not_max": 0, "top5_order_diff": 0,
                 "note_changed": 0, "by_side": {"良い側": 0, "悪い側": 0}, "max_move_pt": 0.0, "ge_1pt": 0}
        for r0, r1 in zip(base, rt):
            if r0["horses"] != r1["horses"]:
                bad["horses_changed"] += 1
            if r0.get("venue") != r1.get("venue"):
                bad["venue_changed"] += 1
            j0, j1 = old.judgement(r0), new.judgement(r1)
            if (j0 or {}).get("verdict") != (j1 or {}).get("verdict") or (j0 or {}).get("bets") != (j1 or {}).get("bets"):
                bad["judgement_diff"] += 1
            if nd.marks(r0["horses"]) != nd.marks(r1["horses"]):
                bad["marks_diff"] += 1
            if MARK_RE.findall(old.marks_card(r0)) != MARK_RE.findall(new.marks_card(r1)):
                bad["marks_html_diff"] += 1
            g = r1.get("going")
            if not g:
                continue
            stats["going_races"] += 1
            stats["going_horses"] += len(g)
            stats["both_races"] += int(bool(r1.get("venue")))
            for num, x in g.items():
                stats["by_side"][x["side"]] += 1
                h = next(h for h in r1["horses"] if h.get("horse_number") == num)
                for k in ("top3", "win", "top2"):
                    if new.shown(r1, h, k) != x[k]:
                        bad["shown_mismatch"] += 1
                before = old.shown(r0, h)
                mv = abs(x["top3"] - before) * 100
                stats["max_move_pt"] = max(stats["max_move_pt"], mv)
                stats["ge_1pt"] += int(mv >= 1.0)
            act = [h for h in r1["horses"] if not h.get("scratched") and h.get("top3") is not None]
            ms = nd.marks(r1["horses"])
            if ms and not all(new.shown(r1, x) <= new.shown(r1, ms[0][1]) for x in act):
                stats["top_not_max"] += 1
            order = [h["horse_number"] for h in sorted(act, key=lambda h: -(new.shown(r1, h) or 0))][:5]
            if order != [h["horse_number"] for _m, h, _t in ms][:5]:
                stats["top5_order_diff"] += 1
            if old.venue_note(r0) != new.venue_note(r1):
                stats["note_changed"] += 1
        res["B_bad"] = bad
        res["B_stats"] = stats
        res["B_errors"] = pt["errors"][:10]
        res["B_record_calls"] = calls[n_calls:]
        res["B_ok"] = (not pt["errors"] and not any(bad.values()) and cnt["errors"] == 0
                       and not any("phase313" in c for c in calls))
        print("B:", json.dumps({k: res[k] for k in ("B_weather", "B_attach", "B_attach_sec_all_days", "B_bad", "B_stats", "B_errors")},
                               ensure_ascii=False))

        # 見本(本物の記録の日だけ)
        a.sample_dir.mkdir(parents=True, exist_ok=True)
        real_days = set(wx["real_days"])
        only = [r for r in rt if r["race_date"] in real_days and r.get("going") and not r.get("venue")]
        both = [r for r in rt if r["race_date"] in real_days and r.get("going") and r.get("venue")]
        pick = []
        for lst in (only, both):
            if lst:  # 当たった頭数の多いレース
                pick.append(max(lst, key=lambda r: (len(r["going"]), r["race_id"])))
        res["sample"] = []
        for r in pick:
            name = f"nar_race_{r['race_id']}.html"
            (a.sample_dir / name).write_text(pt["pages"][name], encoding="utf-8")
            r0 = next(x for x in base if x["race_id"] == r["race_id"])
            (a.sample_dir / f"before_{name}").write_text(po["pages"][name], encoding="utf-8")
            res["sample"].append({"race_id": r["race_id"], "date": r["race_date"], "track": r["track"], "R": r["race_number"],
                                  "going_horses": len(r["going"]), "venue_horses": len(r.get("venue") or {}),
                                  "rows": [{"num": h["horse_number"], "name": h.get("horse_name"),
                                            "before": round(old.shown(r0, h) * 100, 1),
                                            "after": round(new.shown(r, h) * 100, 1),
                                            "side": (r["going"].get(h["horse_number"]) or {}).get("side")}
                                           for h in sorted(r["horses"], key=lambda h: -(new.shown(r, h) or 0))
                                           if not h.get("scratched") and h.get("top3") is not None]})
    conn.close()
    snap1 = snapshot()
    res["record_calls_total"] = sorted(set(calls))
    res["files_changed_during_check"] = sorted(k for k in set(snap0) | set(snap1) if snap0.get(k) != snap1.get(k))
    (HERE / "check_insert.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("A_ok", res["A_ok"], "B_ok", res["B_ok"], "files_changed", res["files_changed_during_check"])


if __name__ == "__main__":
    main()
