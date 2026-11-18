"""phase266: 中央の画面の目安の記録(data/central_gauge)の件数だけを数える(設計 reports/phase266_central_screen_gauge_design.md 6 章)。

  uv run python scripts/central_gauge.py counts [--from 2026-11-14] [--to 2026-12-31]

- 読むのは記録のファイルだけ。結果・払戻・着順の DB は開かない(このファイルは sqlite3 を import しない。テストで固定)。
- 出すのは件数だけ: レース数、予想1・予想2 の出どころ、目安 1 の当たった数、1〜3 番人気の根拠の数(0・1・2 個以上)の頭数、
  未勝利戦の 8 番人気以下で数えた頭数、予想1 の発走前の予想が無かったレースの数(札の記録が黙って途切れるのに気づくため)。
- 成績の表は 2027-04 の半年の見直しで 1 回(別の道具)。それまで開かない。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "data" / "central_gauge"


def last_rows(log_dir: Path = LOG_DIR, lo: str = "0000-00-00", hi: str = "9999-99-99") -> dict[str, dict]:
    """レースごとの発走前の最後の行(built_at が最大)。lo ≤ 日付 ≤ hi。"""
    out: dict[str, dict] = {}
    for path in sorted(Path(log_dir).glob("*.jsonl")):
        if not (lo[:7] <= path.stem <= hi[:7]):
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                d = x.get("date") or ""
                if not (lo <= d <= hi) or not x.get("race_id"):
                    continue
                cur = out.get(x["race_id"])
                if cur is None or (x.get("built_at") or "") >= (cur.get("built_at") or ""):
                    out[x["race_id"]] = x
    return out


def counts(log_dir: Path = LOG_DIR, lo: str = "0000-00-00", hi: str = "9999-99-99") -> dict:
    rows = last_rows(log_dir, lo, hi)
    out = {"races": len(rows), "days": len({r["date"] for r in rows.values()}), "a1_src": Counter(), "v2_src": Counter(),
           "no_a1_pre": 0, "horse_not_ok": 0, "race_hits": Counter(), "race_unknown": Counter(),
           "pop1_3": Counter(), "longshot_counted": 0, "longshot_hit": 0}
    for r in rows.values():
        out["a1_src"][r.get("a1_src")] += 1
        out["v2_src"][r.get("v2_src")] += 1
        out["no_a1_pre"] += r.get("a1_src") not in ("pre", "auto")
        out["horse_not_ok"] += not r.get("horse_ok")
        for k, v in ((r.get("race") or {}).get("hits") or {}).items():
            if v is True:
                out["race_hits"][k] += 1
            elif v is None:
                out["race_unknown"][k] += 1
        for h in (r.get("horses") or {}).values():
            c, pop = h.get("count"), h.get("pop")
            if c is None:
                continue
            if isinstance(pop, int) and pop <= 3:
                out["pop1_3"]["2+" if c >= 2 else str(c)] += 1
            else:
                out["longshot_counted"] += 1
                out["longshot_hit"] += c >= 1
    for k in ("a1_src", "v2_src", "race_hits", "race_unknown", "pop1_3"):
        out[k] = dict(sorted(out[k].items(), key=lambda x: str(x[0])))
    out["gauge_buy"] = gauge_buy_counts(rows)
    return out


def gauge_buy_counts(rows: dict[str, dict]) -> dict:
    """「目安の買い」の札(phase279)の件数だけ: 始める日以降の記録の最後の行に決まりを当てたレース数と馬の数。
    決まりの版と sha256 が台帳(oos_ledger)の行に書いた値と同じかも出す(決まりが黙って変わったのに気づくため)。
    版 2: 材料が取れなかった札で外した馬の数(札ごと・欄の無い行)と、札の馬のうち待ちの札があった馬の数(日ごと全部欠ける日に気づくため)。
    版 3: 見分けの版が古い行(unk_ver が config の unk_ver_min より古い・欄なし)のレース数。外した馬は unk_by_tag の「版違い」。"""
    import site_gauge_buy as gb
    cfg = gb.load_config()
    out = {"version": cfg.get("version"), "start": cfg.get("start"), "sha256": cfg["_sha256"], "sha_in_ledger": None,
           "races": 0, "tag_races": 0, "tag_horses": 0, "unk_horses": 0, "unk_by_tag": Counter(), "wait_horses": 0,
           "old_ver_races": 0}
    ledger = ROOT / "reports" / "oos_ledger.md"
    if ledger.exists():
        out["sha_in_ledger"] = cfg["_sha256"] in ledger.read_text(encoding="utf-8", errors="replace")
    try:  # 版 3 の待ちと材料なしの境(1時間で急に売れたの札の部品の設定。台帳の版 3 の行に書いた値と同じかを目で見る)
        import site_hour_move as shm
        d = shm.load_config()
        out["hm_line"] = {k: d.get(k) for k in ("enabled", "missing_from", "missing_after_sec")}
    except Exception as exc:  # noqa: BLE001
        out["hm_line"] = f"読めない: {exc}"
    cfg1 = {**cfg, "version": 1}  # 材料の見分けの前の候補
    for r in rows.values():
        if (r.get("date") or "") < cfg["start"]:
            continue
        nums = gb.from_record(r, cfg)
        old = int(cfg.get("version") or 1) >= 3 and not gb.unk_ver_ok(r.get("unk_ver"), cfg)
        out["races"] += 1
        out["tag_races"] += bool(nums)
        out["tag_horses"] += len(nums)
        out["old_ver_races"] += old
        by_num = {h.get("num"): h for h in (r.get("horses") or {}).values()}
        for n in gb.from_record(r, cfg1):
            h = by_num.get(n) or {}
            if n in nums:
                out["wait_horses"] += bool(h.get("wait"))
            else:
                out["unk_horses"] += 1
                for t in (["版違い"] if old else (h.get("unk") if isinstance(h.get("unk"), list) else ["欄なし"])):
                    out["unk_by_tag"][t] += 1
    out["unk_by_tag"] = dict(sorted(out["unk_by_tag"].items()))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="中央の画面の目安の記録の件数(結果は見ない)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("counts")
    c.add_argument("--from", dest="frm", default="0000-00-00")
    c.add_argument("--to", default="9999-99-99")
    a = ap.parse_args(argv)
    print(json.dumps(counts(LOG_DIR, a.frm, a.to), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
