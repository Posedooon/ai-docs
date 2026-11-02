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
    p = cfg.get("period") or ["", ""]
    hc = (cfg.get("half_check") or {}).get("plus" if en["sign"] > 0 else "minus") or {}
    back = (f"前半の値で選んだ騎手は、後半で {hc['actual_second'] * 100:+.1f}pt(選んだときの見込み {hc['shrunk_first'] * 100:+.1f}pt)"
            "だったので、実際の差はこれより小さいと読む。" if hc else "")
    return (f"この場の {p[0][:7]}〜{p[1][:7]}: {en['n']:,} 騎乗・勝率 {en['win'] * 100:.1f}%・"
            f"3着内 {en['top3'] * 100:.1f}%(オッズからの見込み {en['exp_top3'] * 100:.1f}%)。"
            f"同じ場の他の騎手と比べて、オッズの見込みより3着内に{'来る' if en['sign'] > 0 else '来ない'}向き"
            f"(騎乗数で割り引いた差 {en['shrunk'] * 100:+.1f}pt)。{back}予想・判定・買い目には使っていない")


def tag_html(track_code, jockey_id, esc, cfg: dict | None = None) -> str:
    cfg = load() if cfg is None else cfg
    en = lookup(track_code, jockey_id, cfg)
    if not en:
        return ""
    return f"<span class='tag {CLASS[en['sign']]}' title='{esc(note(en, cfg))}'>{LABEL[en['sign']]}</span>"
