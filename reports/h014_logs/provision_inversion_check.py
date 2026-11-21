"""phase76 提供の順序の逆転の中身の確かめ(2026-11-21、1 回だけ。ユーザー「先に調べる」)。

6 週分の提供の記述(provision_desc_6w.json、commit baf93c62)で栗東の坂路に 1 回あった「後の調教日が前の調教日より先に提供された」組について、
「網羅の規則 (a)(後の日の記録が届いていれば、記録の無い日は調教なし)で、届いていない日を 0 本と数える時があったか」を確かめる。

- 読むのは keiba_training.db の training_versions の kind・center・date・time・horse_id・div・jv_file・first_fetched_at だけ(mode=ro、
  provision_desc.load と同じ)。成績・出走表・主の判定は読まない。出力は日付・時刻・件数・ファイルの区分の文字だけ(記録の値は書かない)。
- 締めは版の条件 (i)(取得の終了の時刻 < D の 00:00)。窓は D−14〜D−1(前日まで)と D−15〜D−2(前々日まで、試行の集計で選ばれた方)の両方で数える。

使い方: python reports/h014_logs/provision_inversion_check.py   (出力 reports/h014_logs/provision_inversion_check.json。既にあれば止まる)
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "training"))

from training import daily  # noqa: E402
import provision_desc as pd  # noqa: E402

OUT = ROOT / "reports" / "h014_logs" / "provision_inversion_check.json"
WINDOWS = {"D-14..D-1": (14, 1), "D-15..D-2": (15, 2)}


def midnight(d: date) -> datetime:
    return datetime.combine(d, datetime.min.time()).replace(tzinfo=pd.JST)


def day_info(g: dict) -> dict:
    files = sorted(g["files"].items(), key=lambda kv: kv[1]["fetched"])
    out = []
    for name, f in files:
        p = pd.parse_file(name)
        out.append({"letters": (p["c2"] + p["c3"]) if p else "?", "file_date": p["date"] if p else None,
                    "provided": p["provided"].isoformat() if p else None, "first_fetched": f["fetched"].isoformat(),
                    "rows": f["rows"], "keys": len(f["keys"])})
    return {"records": len(g["keys"]), "files": out,
            "first_provided": min((x["provided"] for x in out if x["provided"]), default=None),
            "first_fetched": files[0][1]["fetched"].isoformat()}


def main() -> int:
    if OUT.exists():
        raise SystemExit(f"{OUT} が既にある(1 回だけ)")
    conn = sqlite3.connect(f"file:{daily.DB.as_posix()}?mode=ro", uri=True)
    days = pd.load(conn)
    conn.close()
    pairs = []
    for (kind, ce), kname in pd.KIND_NAMES.items():
        firsts = []
        for (d, k, c), g in days.items():
            if (k, c) != (kind, ce):
                continue
            ts = [p["provided"] for p in (pd.parse_file(f) for f in g["files"]) if p]
            if ts:
                firsts.append((d, min(ts)))
        firsts.sort()
        for (d1, t1), (d2, t2) in zip(firsts, firsts[1:]):
            if t2 >= t1:
                continue
            i1, i2 = day_info(days[(d1, kind, ce)]), day_info(days[(d2, kind, ce)])
            f1, f2 = datetime.fromisoformat(i1["first_fetched"]), datetime.fromisoformat(i2["first_fetched"])
            # 規則 (a) で d1 を「調教なし」と誤って数えうるのは、d2 が手元にあり d1 がまだ無い間(f2 ≤ 締め < f1)の締め
            gap = {"later_day_in_hand_first": f2 < f1, "from": i2["first_fetched"], "until": i1["first_fetched"]}
            affected = {}
            for wname, (a, b) in WINDOWS.items():
                ds = []
                D = date.fromisoformat(d1) + timedelta(days=b)
                while D <= date.fromisoformat(d1) + timedelta(days=a):
                    cut = midnight(D)
                    if f2 < cut <= f1:
                        ds.append(D.isoformat())
                    D += timedelta(days=1)
                affected[wname] = ds
            pairs.append({"kind": kname, "earlier_day": d1, "earlier_weekday": pd.WD[date.fromisoformat(d1).weekday()],
                          "later_day": d2, "later_weekday": pd.WD[date.fromisoformat(d2).weekday()],
                          "earlier": i1, "later": i2, "gap": gap, "race_days_counted_as_zero_by_rule_a": affected})
    res = {"what": "提供の順序の逆転の中身(網羅の規則 (a) で届いていない日を 0 本と数える締めがあったか)。成績は読まない",
           "source": "provision_desc_6w.json(baf93c62)の provision_order と同じ数え方", "pairs": pairs,
           "at": datetime.now(pd.JST).isoformat(timespec="seconds")}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(len(pairs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
