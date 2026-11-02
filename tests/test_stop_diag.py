"""stop_diag のテスト(手で作ったログだけ)。"""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from training import stop_diag as sd  # noqa: E402

JST = timezone(timedelta(hours=9))


def _end(t, spec, cls):
    return {"type": "end", "spec": spec, "class": cls, "started": t}


def _log():
    log = []
    for d in ("2026-10-13", "2026-10-15"):                                  # 10/14 は記録が無い(起動の仕組みの停止など、原因は分からない)
        for s in sd.SLOTS:
            for spec in ("SLOP", "WOOD"):
                log.append(_end(f"{d}T{s}:10+09:00", spec, "ok" if s == "11:00" else "no_data"))
    log.append({"type": "slot", "slot": "2026-10-16T08:00:00+09:00", "result": "skipped_target_running"})
    for s in sd.SLOTS[1:]:
        for spec in ("SLOP", "WOOD"):
            log.append(_end(f"2026-10-16T{s}:10+09:00", spec, "temp" if (spec == "WOOD" and s == "11:00") else "ok"))
    return log


def test_status_and_intervals():
    now = datetime(2026, 10, 17, tzinfo=JST)
    st = sd.slot_status(_log(), date(2026, 10, 13), date(2026, 10, 16), now)
    assert st[(datetime(2026, 10, 14, 8, tzinfo=JST), "SLOP")] == "no_record"
    assert st[(datetime(2026, 10, 16, 8, tzinfo=JST), "WOOD")] == "skipped_target_running"
    assert st[(datetime(2026, 10, 16, 11, tzinfo=JST), "WOOD")] == "temp"
    iv = sd.stop_intervals(st)
    slop = [x for x in iv if x["spec"] == "SLOP"]
    assert slop[0]["slots"] == 5 and slop[0]["cause"] == "原因不明(記録なし)"       # 10/14 の 5 枠
    wood = [x for x in iv if x["spec"] == "WOOD"]
    assert wood[-1]["statuses"] == {"skipped_target_running": 1, "temp": 1} and wood[-1]["cause"].startswith("記録あり")
    assert sd.diagnose_null(date(2026, 10, 15), "not_covered:HC0", iv, st).startswith("取得の停止と重なる(原因不明")
    assert sd.diagnose_null(date(2026, 10, 16), "not_covered:WC1", iv, st) == "取得はあったが記録なし(確認不能)"
    assert sd.diagnose_null(date(2026, 10, 16), "gap:WC1", iv, st) == "原因不明"
    assert sd.diagnose_null(date(2026, 10, 30), "not_covered:WC1", iv, st) == "原因不明"   # 枠の情報が無い
