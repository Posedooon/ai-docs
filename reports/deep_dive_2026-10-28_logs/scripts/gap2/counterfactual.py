"""phase132 の規則(nar_pre は通信の不調 10 分で終了コード 28 → その日だけ停止)を 10/25・10/27 の実際の不調の時刻に当てはめたとき、
その日の nar_pre の行(朝の予想のあるレース)のうち、停止の時刻より後に処理された(=止まっていれば取れなかった)件数。
読むだけ。jsonl の at(処理の時刻)と race_id だけ使う。"""
import json
from pathlib import Path

D = Path(r"C:/Users/kudou/競馬AI/logs/nar_pre")
cases = {
    # 日: (nar_pre が止まると見込む時刻, 根拠)
    "2026-10-25": ("13:25:45", "nar_bias 13:15:45 開始で ConnectionError(NameResolution)。phase132 なら 2 回の再試行(各 300 秒)で 13:25 頃に 28、次の nar_pre(13:20 の刻み)が対象を持てば 13:36 頃に 28"),
    "2026-10-27": ("13:10:32", "nar_bias 13:00:32 開始で ConnectionError、13:55 頃まで。phase132 なら 13:10 頃に 28、次の nar_pre(13:10 の刻み)が対象を持てば 13:21 頃に 28"),
}
for day, (t, why) in cases.items():
    rows = [json.loads(x) for x in (D / f"{day}.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rids = {}
    for r in rows:
        rids.setdefault(r["race_id"], r["at"][11:19])  # 最初の行の時刻
    total = len(rids)
    after = sorted((v, k) for k, v in rids.items() if v >= t)
    before = total - len(after)
    print(f"{day}: 朝の予想のあるレース {total}、停止の見込み {t} より前に処理 {before}、後 {len(after)}({len(after)/total:.0%})")
    print(f"   後の最初 {after[0] if after else None} 最後 {after[-1] if after else None}")
    print(f"   根拠: {why}")
    # 停止の後、最初の nar_pre の刻みに対象があったか(=止まる条件)
    first_after = after[0][0] if after else None
    print(f"   停止の見込みの後で最初に処理されたレースの時刻 {first_after}")
