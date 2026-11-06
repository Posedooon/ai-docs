"""地方の騎手の札(phase189、設計 reports/phase189_nar_jockey_tag_design.md)。表示だけ。

- 値は config/nar_jockey_track.json(scripts/nar_jockey_track.py が書く)。場 × 騎手で縮めた3着内の超過が ±1pt を越える組だけ。
- 予想の確率・判定・買い目には使わない。札に数字は出さない(縮めた値は後半の実際の約 6 割だったため、設計 2 章)。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "nar_jockey_track.json"
LABEL = {1: "人気以上に来る騎手(この場)", -1: "人気ほど来ない騎手(この場)"}
CLASS = {1: "blue", -1: "warn"}


@lru_cache(maxsize=4)
def load(path: Path = CONFIG) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無ければ札を出さない
        return {}


def lookup(track_code, jockey_id, cfg: dict | None = None) -> dict | None:
    if not track_code or not jockey_id:
        return None
    cfg = load() if cfg is None else cfg
    return ((cfg.get("tags") or {}).get(str(track_code)) or {}).get(str(jockey_id))


def note(en: dict, cfg: dict) -> str:
    """押したときの説明(phase228 で 1〜2 文に短くした)。"""
    if en["sign"] > 0:
        return "この場で、人気以上に3着に来ている騎手。3着内はオッズの見込みより約1ポイント多い。"
    return "この場で、人気ほど3着に来ていない騎手。3着内はオッズの見込みより約1ポイント少ない。"


def tag_html(track_code, jockey_id, esc, cfg: dict | None = None) -> str:
    cfg = load() if cfg is None else cfg
    en = lookup(track_code, jockey_id, cfg)
    if not en:
        return ""
    return f"<span class='tag {CLASS[en['sign']]}' title='{esc(note(en, cfg))}'>{LABEL[en['sign']]}</span>"
