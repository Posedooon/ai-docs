"""phase227 距離の変化 × 枠(内・中・外)のざっくりの記述(検定なし。reports/phase227_dist_gate_tag_design.md)。

ジョッキーの言「距離短縮の馬は外枠、距離延長の馬は内枠を取れると強い」を手元のデータで見る(ユーザー 2026-11-06)。
- 前走 = 同じ horse_id の直前の出走(同じ DB 群の中。中央は keiba_hist.db + keiba.db、地方は keiba_nar.db)。
- 枠 = (馬番 − 0.5) / 頭数 を 3 等分(内・中・外)。8 頭立て以上。
- 取り置き(中央 2026-01〜09・地方 2026-07〜09)は対象から外す(前走としては使う)。ばんえい(65)は除く。
- 「超過」= 3着内の実際 − 同じ人気 × 頭数帯の 3着内率の平均(ざっくりの市場調整)。

使い方: uv run python scripts/phase227_dist_gate.py jra | nar | nar_adj
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BANEI = "65"
NAMES = {"30": "門別", "35": "盛岡", "36": "水沢", "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢",
         "47": "笠松", "48": "名古屋", "50": "園田", "51": "姫路", "54": "高知", "55": "佐賀"}


def load(db_paths) -> pd.DataFrame:
    races, entries = [], []
    for p in db_paths:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        races.append(pd.read_sql("SELECT race_id, date, distance_m, head_count, surface FROM races "
                                 "WHERE date IS NOT NULL AND distance_m IS NOT NULL", con))
        entries.append(pd.read_sql("SELECT race_id, horse_id, horse_number, finish_position, win_odds, popularity FROM entries "
                                   "WHERE horse_id IS NOT NULL AND horse_id != '' AND finish_position IS NOT NULL", con))
        con.close()
    r = pd.concat(races).drop_duplicates("race_id")
    e = pd.concat(entries).drop_duplicates(["race_id", "horse_number"])
    df = e.merge(r, on="race_id", how="inner")
    df["date"] = df["date"].astype(str).str[:10]
    df["tc"] = df["race_id"].astype(str).str[4:6]
    return df


def prep(df: pd.DataFrame, holdout: tuple[str, str]) -> pd.DataFrame:
    df = df.sort_values(["horse_id", "date", "race_id"]).copy()
    df["prev_dist"] = df.groupby("horse_id")["distance_m"].shift(1)
    df = df[df["prev_dist"].notna()]
    hc = df.groupby("race_id")["horse_number"].transform("max")
    df["hc"] = df["head_count"].where(df["head_count"].notna() & (df["head_count"] > 0), hc)
    df = df[(df["hc"] >= 8) & (df["horse_number"] >= 1)]
    rel = (df["horse_number"] - 0.5) / df["hc"]
    df["gate"] = pd.cut(rel, [0, 1 / 3, 2 / 3, 1.0001], labels=["内", "中", "外"]).astype(str)
    diff = df["distance_m"] - df["prev_dist"]
    df["chg"] = pd.cut(diff, [-9999, -1, 0, 9999], labels=["短縮", "同距離", "延長"]).astype(str)
    df["chg_big"] = pd.cut(diff, [-9999, -400, -1, 0, 399, 9999],
                           labels=["短縮400+", "短縮〜399", "同距離", "延長〜399", "延長400+"]).astype(str)
    df["win"] = (df["finish_position"] == 1).astype(int)
    df["place"] = (df["finish_position"] <= 3).astype(int)
    df["win_ret"] = df["win"] * df["win_odds"].fillna(0) * 100
    lo, hi = holdout
    return df[~((df["date"] >= lo) & (df["date"] <= hi))]


def table(df: pd.DataFrame, row: str, title: str) -> None:
    print(f"\n### {title}")
    t = df.groupby([row, "gate"]).agg(n=("win", "size"), 勝率=("win", "mean"), 三着内率=("place", "mean"),
                                       単勝回収=("win_ret", "mean"), 平均人気=("popularity", "mean")).reset_index()
    t["勝率"], t["三着内率"] = (t["勝率"] * 100).round(1), (t["三着内率"] * 100).round(1)
    t["単勝回収"], t["平均人気"] = t["単勝回収"].round(0).astype(int), t["平均人気"].round(2)
    print(t.to_string(index=False))


def basic(df: pd.DataFrame, label: str) -> None:
    print(f"# {label}: 対象 {len(df):,} 頭({df['date'].min()}〜{df['date'].max()}、8 頭以上)")
    table(df, "chg", "距離の変化 × 枠(全体)")
    table(df, "chg_big", "変化の大きさ × 枠")
    for s in sorted(df["surface"].dropna().astype(str).unique()):
        sub = df[df["surface"].astype(str) == s]
        if len(sub) > 20000:
            table(sub, "chg", f"{s} だけ")
    table(df[df["popularity"] <= 5], "chg", "1〜5 番人気だけ")
    table(df[df["popularity"] >= 6], "chg", "6 番人気以下だけ")


def adjusted(df: pd.DataFrame) -> None:
    df = df[df["popularity"].notna()].copy()
    df["hc_band"] = pd.cut(df["hc"], [7, 9, 11, 13, 99], labels=["8-9", "10-11", "12-13", "14+"])
    df["exp"] = df.groupby(["popularity", "hc_band"], observed=True)["place"].transform("mean")
    df["ex"] = (df["place"] - df["exp"]) * 100
    mid = sorted(df["date"])[len(df) // 2]
    df["half"] = (df["date"] > mid).map({False: "前半", True: "後半"})
    df["track_name"] = df["tc"].map(NAMES).fillna(df["tc"])
    df["dist_band"] = pd.cut(df["distance_m"], [0, 1200, 1500, 1800, 9999], labels=["〜1200", "1201〜1500", "1501〜1800", "1801〜"]).astype(str)
    df["pop_band"] = pd.cut(df["popularity"], [0, 3, 6, 99], labels=["1-3人気", "4-6人気", "7人気〜"]).astype(str)
    print(f"前半 〜{mid}、後半 それ以降。対象 {len(df):,}")

    def show(col, title):
        print(f"\n### {title}: 3着内の実際 − 人気からの見込み(pt)")
        t = df.groupby([col, "gate"]).agg(n=("ex", "size"), 超過=("ex", "mean")).reset_index()
        h = df.groupby([col, "gate", "half"])["ex"].mean().unstack("half").reset_index()
        t = t.merge(h, on=[col, "gate"])
        for c in ("超過", "前半", "後半"):
            t[c] = t[c].round(1)
        print(t.to_string(index=False))

    def by(col, mask, title):
        g = df[mask].groupby([col, "gate"])["ex"]
        mean, size = g.mean().unstack("gate"), g.size().unstack("gate").fillna(0)
        out = pd.DataFrame({"内": mean["内"].round(1), "中": mean["中"].round(1), "外": mean["外"].round(1),
                            "外−内": (mean["外"] - mean["内"]).round(1), "n": size.sum(axis=1).astype(int)})
        print(f"\n### {title}(超過 pt)")
        print(out.sort_values("n", ascending=False).to_string())

    show("chg", "距離の変化")
    show("chg_big", "変化の大きさ")
    sub = df[df["chg_big"].isin(["短縮400+", "同距離", "延長400+"])]
    print("\n### 短縮 400m 以上・同距離・延長 400m 以上、人気帯 × 枠(超過 pt、n、単勝回収)")
    t = sub.groupby(["chg_big", "pop_band", "gate"]).agg(n=("ex", "size"), 超過=("ex", "mean"), 単勝回収=("win_ret", "mean")).reset_index()
    t["超過"], t["単勝回収"] = t["超過"].round(1), t["単勝回収"].round(0).astype(int)
    print(t.to_string(index=False))
    by("track_name", df["chg_big"] == "短縮400+", "場ごと: 短縮 400m 以上")
    by("track_name", df["chg"] == "延長", "場ごと: 延長")
    for k in ("短縮400+", "短縮〜399", "延長〜399", "延長400+", "同距離"):
        by("dist_band", df["chg_big"] == k, f"今走の距離帯: {k}")
    m = (df["chg_big"] == "短縮400+") & (df["gate"] == "外")
    print(f"\n短縮 400m 以上 × 外: n={m.sum():,} 超過 {df.loc[m, 'ex'].mean():+.1f}pt 単勝回収 {df.loc[m, 'win_ret'].mean():.0f}%")
    print(df[m].groupby(df.loc[m, "date"].str[:4])["ex"].agg(["mean", "size"]).round(1).to_string())
    m2 = m & (df["distance_m"] <= 1500)
    print(f"短縮 400m 以上 × 外 × 今走 1500m 以下(札の条件): n={m2.sum():,} 超過 {df.loc[m2, 'ex'].mean():+.1f}pt "
          f"単勝回収 {df.loc[m2, 'win_ret'].mean():.0f}% 1〜3 番人気 {df.loc[m2 & (df['popularity'] <= 3), 'ex'].mean():+.1f}pt")


def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "nar"
    if which == "jra":
        basic(prep(load([ROOT / "keiba_hist.db", ROOT / "keiba.db"]), ("2026-01-01", "2026-09-30")), "中央")
        return
    df = load([ROOT / "keiba_nar.db"])
    df = prep(df[df["tc"] != BANEI], ("2026-07-01", "2026-09-30"))
    if which == "nar":
        basic(df, "地方")
    else:
        adjusted(df)


if __name__ == "__main__":
    main()
