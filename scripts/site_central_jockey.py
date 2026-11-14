"""中央の騎手の札(phase281、設計 reports/phase281_central_jockey_track_design.md)。表示だけ。

- 値は config/central_jockey_track.json(scripts/central_jockey_track.py build が書く)。場 × 騎手の番号で、縮めた 3着内の差が ±1pt を越える組だけ。
- 予想の確率・判定・買い目には使わない。札に数字は出さない。config の start の日のレースから出す。
- 騎手は出馬表の保存(meta)の jockey_id、無ければ結果の DB(row["db_jockeys"])。名前では引かない。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "central_jockey_track.json"
LABEL = {1: "人気以上に来る騎手(この場)", -1: "人気ほど来ない騎手(この場)"}
CLASS = {1: "blue", -1: "warn"}
NOTE = {1: "この場で、同じ人気の馬の平均より3着に多く来ている騎手(2020〜25年)。",
        -1: "この場で、同じ人気の馬の平均より3着に来ていない騎手(2020〜25年)。"}


@lru_cache(maxsize=4)
def load(path: Path = CONFIG) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無ければ札を出さない
        return {}


def central(row: dict, meta_dir: Path | None, cfg: dict | None = None) -> dict | None:
    """{"by_key": {馬の鍵(horse_id): +1 / -1}}。始める日より前・札の馬なしは None。"""
    cfg = load() if cfg is None else cfg
    date = str(row.get("date") or "")
    if not cfg.get("enabled") or not cfg.get("start") or not date[:4].isdigit() or date < str(cfg["start"]):
        return None  # 日付の形でない行(「日付不明」)は文字の比べで start を越えてしまうので、先に落とす
    tags = (cfg.get("tags") or {}).get(str(row.get("tcode") or ""))
    if not tags:
        return None
    by_name = {}
    if meta_dir is not None:
        try:
            d = json.loads((Path(meta_dir) / f"{row['rid']}.json").read_text(encoding="utf-8"))
            by_name = {h.get("name"): h.get("jockey_id") for h in d.get("horses") or []}
        except (OSError, ValueError):
            by_name = {}
    db = row.get("db_jockeys") or {}
    out = {}
    for base in (row.get("a1"), row.get("v2")):  # 予想1・予想2 のどちらの一覧の馬にも付ける(鍵は同じ horse_id)
        probs = json.loads(base[0]["probs_json"]) if base and base[0]["probs_json"] else {}
        for k, v in probs.items():
            en = tags.get(str(by_name.get(v.get("name")) or db.get(k) or ""))
            if en:
                out[k] = en["sign"]
    return {"by_key": out} if out else None


def tag_html(sign, esc) -> str:
    if sign not in LABEL:
        return ""
    return f"<span class='tag {CLASS[sign]}' title='{esc(NOTE[sign])}'>{LABEL[sign]}</span>"
