"""phase255 確かめ 3(reviewer 3): 前走の相手のその後の札の有り無しでサイトを作り比べる(設計 reports/phase255_race_level_tags_design.md 3 章)。

- 同じ版のコードで build_site.build を 3 回(A = 札なし、B = 札あり、A2 = A をもう 1 回)、同じ now で。出力は viz/site_new_phase255_<名前>
  (build_site が消してよい名前。終わったら消す)。DB は build_site と同じく読むだけ。
- 札ありは config をこのプロセスの中だけで書き換える(start を 11/01 に)。11/07・11/08 の levels はこの道具の中で作って site_race_level の
  キャッシュに入れる(ファイルには書かない)。
- 比べる: 出力の全ファイル。A と A2 で違う物は「時刻に頼る」として除く。B と A の違いが、新しい札の span(2 つの札の言葉)を除いて同じか。
- 記録: 札の対象は終わったレースで発走の後なので、どの記録も書かれない(record は発走前だけ)。今日の地方のレースの記録は普段の作り直しと同じ。
- 結果は logs/phase255_compare.json。

使い方: uv run python scripts/tools/race_level_compare.py [--keep]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import build_site  # noqa: E402
import site_race_level as srl  # noqa: E402
from site_base import e  # noqa: E402

VIZ = ROOT / "viz"
RESULT = ROOT / "logs" / "phase255_compare.json"
DATES = ("2026-11-07", "2026-11-08")
EMPTY_WRAP = "<div class='hl-tags'></div>"


def spans(cfg: dict) -> dict[str, str]:
    """build_site が足す札の文字列(race_level_tags の " " + tag_html と同じ)。"""
    return {t: " " + srl.tag_html({"show": True, "tag": t, "label": cfg["labels"][t], "note": cfg["notes"][t]}, e) for t in srl.TAGS}


def files(d: Path) -> dict[str, bytes]:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}


def first_diff(a: str, b: str, width: int = 120) -> dict:
    i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return {"at": i, "a": a[max(0, i - width): i + width], "b": b[max(0, i - width): i + width]}


def run(keep: bool = False) -> dict:
    raw = srl.CONFIG.read_bytes()
    cfg = json.loads(raw.decode("utf-8"))
    cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
    levels, info = {}, {}
    for D in DATES:
        lo = (_date.fromisoformat(D) - timedelta(days=int(cfg["max_days"]))).isoformat()
        t0 = time.perf_counter()
        rows = srl.fetch_rows(D, lo)
        lv = srl.compute(D, rows, cfg)
        lv.update({"_sha256": "compare", "computed_at": "compare"})
        levels[D] = lv
        info[D] = {"rows": lv["rows"], "open_sec": lv["open_sec"], "total_sec": round(time.perf_counter() - t0, 3), "day_guard": lv["day_guard"],
                   "horses": len(lv["horses"]), "levels": {g: sum(1 for v in lv["horses"].values() if v["level"] == g) for g in (*srl.LEVELS, srl.NA)}}
    now = datetime.now(srl.JST)
    variants = {"A": {**cfg, "enabled": False}, "B": {**cfg, "start": "2026-11-01"}, "A2": {**cfg, "enabled": False}}
    outs, stats = {}, {}
    for name, cv in variants.items():
        srl._CFG = (srl.CONFIG, cv)
        srl._LEVELS.clear()
        srl._LEVELS.update(levels)
        srl._LAST.clear()
        out = VIZ / f"site_new_phase255_{name}"
        t0 = time.perf_counter()
        stats[name] = {"build": build_site.build(ROOT / "keiba.db", out, VIZ, nar_db=ROOT / "keiba_nar.db", status_html="", now=now, banei_db=None),
                       "sec": round(time.perf_counter() - t0, 1)}
        outs[name] = out
    fa, fb, fa2 = (files(outs[k]) for k in ("A", "B", "A2"))
    timey = sorted(k for k in set(fa) | set(fa2) if fa.get(k) != fa2.get(k))
    sp = spans(cfg)
    res = {"same": 0, "tags_only": [], "other": [], "only_a": [], "only_b": [], "tag_counts": {t: 0 for t in srl.TAGS}}
    for k in sorted(set(fa) | set(fb)):
        if k in timey:
            continue
        if k not in fb:
            res["only_a"].append(k)
            continue
        if k not in fa:
            res["only_b"].append(k)
            continue
        if fa[k] == fb[k]:
            res["same"] += 1
            continue
        a, b = fa[k].decode("utf-8", "replace"), fb[k].decode("utf-8", "replace")
        for t, s in sp.items():
            res["tag_counts"][t] += b.count(s)
            b = b.replace(s, "")
        # 札がこれだけの馬は札の枠ごと増える(site_html.hl_row は tags.strip() が空なら枠を作らない)ので、空になった枠も除く
        b = b.replace(EMPTY_WRAP, "")
        if a == b:
            res["tags_only"].append(k)
        else:
            res["other"].append({"file": k, **first_diff(a, b)})
    out = {"at": now.isoformat(timespec="seconds"), "config_sha": cfg["_sha256"], "levels": info, "builds": {k: v["sec"] for k, v in stats.items()},
           "timey": timey, "same": res["same"], "tags_only": res["tags_only"], "other": res["other"][:10], "other_n": len(res["other"]),
           "only_a": res["only_a"], "only_b": res["only_b"], "tag_counts": res["tag_counts"],
           "ok": not res["other"] and not res["only_a"] and not res["only_b"]}
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    if not keep:
        for d in outs.values():
            shutil.rmtree(d, ignore_errors=True)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase255 札の有り無しでサイトを作り比べる")
    ap.add_argument("--keep", action="store_true", help="出力を消さずに残す")
    a = ap.parse_args(argv)
    res = run(a.keep)
    print(json.dumps({k: res[k] for k in ("ok", "levels", "builds", "same", "tags_only", "other_n", "only_a", "only_b", "tag_counts")}
                     | {"timey_n": len(res["timey"]), "other": res["other"][:3]}, ensure_ascii=False, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
