"""中央の DB の選び方(reports/phase200_data_architecture_design.md A2・A2a)。

新しい物だけが使う。固定・登録・記録中の物(v3・H113・A1・build_site・予想の経路)は keiba.db を直接読むまま(A2a)。
- frozen:   keiba.db(netkeiba)
- research: keiba_jv.db。要る期間の終わり until が keiba_jv.db の最新日より後なら止める(StaleSourceError)
- display:  keiba_jv.db。keiba.db に keiba_jv.db の最新日より後の確定のレースがあれば keiba.db に戻してログに出す
表の形と番号は同じ(storage.init_db、phase197 で番号が全件一致)なので、どちらを返しても呼び手はそのまま読める。
呼び手は Choice.record() を出力に残す(どちらの DB を使ったか)。
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NK_DB = ROOT / "keiba.db"
JV_DB = ROOT / "keiba_jv.db"
PURPOSES = ("frozen", "research", "display")
log = logging.getLogger(__name__)


class StaleSourceError(RuntimeError):
    """keiba_jv.db が要る期間まで入っていない(research は戻さずに止める)。"""


@dataclass(frozen=True)
class Choice:
    path: Path
    purpose: str
    source: str  # "keiba.db" / "keiba_jv.db"
    jv_max_date: str | None
    nk_max_result_date: str | None
    reason: str

    def record(self) -> dict:
        d = asdict(self)
        d["path"] = self.path.name
        return d


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)


def jv_max_date(p: Path = JV_DB) -> str | None:
    if not p.exists():
        return None
    c = _ro(p)
    try:
        return c.execute("SELECT max(date) FROM races").fetchone()[0]
    finally:
        c.close()


def nk_max_result_date(p: Path = NK_DB, today: str | None = None) -> str | None:
    """keiba.db の、今日までで着順の入ったレースの最新日(出馬表だけの先のレースは数えない)。"""
    if not p.exists():
        return None
    c = _ro(p)
    try:
        return c.execute("SELECT max(r.date) FROM races r WHERE r.date <= ? AND EXISTS "
                         "(SELECT 1 FROM entries e WHERE e.race_id = r.race_id AND e.finish_position IS NOT NULL)",
                         (today or date.today().isoformat(),)).fetchone()[0]
    finally:
        c.close()


def central_db(purpose: str, until: str | None = None, *, jv: Path = JV_DB, nk: Path = NK_DB, today: str | None = None) -> Choice:
    if purpose not in PURPOSES:
        raise ValueError(f"purpose は {PURPOSES} のどれか: {purpose!r}")
    if purpose == "frozen":
        return Choice(nk, purpose, "keiba.db", None, None, "frozen は keiba.db")
    jmax = jv_max_date(jv)
    if purpose == "research":
        if until is None:
            raise ValueError("research は until(要る期間の終わり YYYY-MM-DD)が要る")
        if jmax is None or until > jmax:
            raise StaleSourceError(f"keiba_jv.db の最新日 {jmax} が要る期間の終わり {until} に届かない(週次の更新を待つか取り込む)")
        return Choice(jv, purpose, "keiba_jv.db", jmax, None, "ok")
    nmax = nk_max_result_date(nk, today)
    if jmax is None or (nmax is not None and nmax > jmax):
        reason = f"keiba.db に keiba_jv.db({jmax})より新しい確定のレース({nmax})がある"
        log.warning("表示は keiba.db に戻す: %s", reason)
        return Choice(nk, purpose, "keiba.db", jmax, nmax, reason)
    return Choice(jv, purpose, "keiba_jv.db", jmax, nmax, "ok")
