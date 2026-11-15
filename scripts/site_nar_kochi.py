"""地方の札「人気以上に来る(高知馬)」(phase292、設計 reports/phase292_nar_kochi_kouryu_tag_design.md)。表示だけ。

- 対象: 高知競馬場(54)と帯広(65)以外の地方のレースで、発走前の出馬表(nar_shutuba の最新の写し)の取消を除いた馬の
  所属が 2 種類以上のとき、高知の所属の馬。所属は出馬表の調教師の欄の LabelGray(結果の表の所属と同じ、設計 1 章)。
- start(config/nar_kochi_kouryu.json)より前の日のレースには出さない。出馬表が無い・読めないときは出さない。
- 予想の確率・判定・買い目・記録には使わない。
"""
from __future__ import annotations

import json
import re
import zlib
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "nar_kochi_kouryu.json"
LABEL = "人気以上に来る(高知馬)"
NOTE = "高知所属の馬が、よその場の交流戦に遠征したとき。地方の過去では、オッズの見込みより3着内が約6ポイント多かった。"
SRC = "高知"
SKIP_TRACKS = ("54", "65")  # 高知競馬場(遠征だけの決め)・帯広
_LABEL_RE = re.compile(r'class="LabelGray"[^>]*>\s*([^<\s]+)\s*<')


@lru_cache(maxsize=4)
def load(path: Path = CONFIG) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無ければ札を出さない
        return {}


def active(race_date, cfg: dict) -> bool:
    start = cfg.get("start")
    return bool(start and race_date and str(race_date)[:10] >= start)


def affiliations(html: str, race_id: str) -> dict[int, str | None]:
    """取消を除いた 馬番 → 所属(出馬表の全体を読む)。"""
    from keiba_ai import nar
    p = nar.parse_nar_shutuba(html, race_id)
    return {int(x["horse_number"]): x.get("affiliation") for x in p["entries"] if not x["scratched"] and x.get("horse_number")}


def pick_from_html(html: str, race_id: str) -> set[int]:
    """札の馬番。先に所属の文字だけを拾い、高知があるページだけ全体を読む。"""
    if str(race_id)[4:6] in SKIP_TRACKS or SRC not in _LABEL_RE.findall(html):
        return set()
    aff = affiliations(html, race_id)
    kinds = {a for a in aff.values() if a}
    if len(kinds) < 2 or SRC not in kinds:
        return set()
    return {n for n, a in aff.items() if a == SRC}


def latest_html(conn, race_id: str) -> str | None:
    row = conn.execute("SELECT body FROM nar_shutuba WHERE race_id=? ORDER BY fetched_at DESC LIMIT 1", (race_id,)).fetchone()
    return zlib.decompress(row[0]).decode("utf-8") if row else None


def pick(r: dict, conn, cfg: dict | None = None) -> set[int]:
    """レース r の札の馬番。start の前・DB が無い・出馬表が無い・読めないときは空。"""
    cfg = load() if cfg is None else cfg
    try:
        if conn is None or not active(r.get("race_date"), cfg):
            return set()
        html = latest_html(conn, r["race_id"])
        return pick_from_html(html, r["race_id"]) if html else set()
    except Exception:  # noqa: BLE001 - 参考の表示
        return set()


def tag_html(nums: set[int], num, esc) -> str:
    if num is None or int(num) not in nums:
        return ""
    return f"<span class='tag blue' title='{esc(NOTE)}'>{LABEL}</span>"
