"""phase279: 中央の「目安の買い」の札(設計 reports/phase279_central_gauge_buy_design.md)。

- 表示だけ。目安 2 つ(phase266、site_gauge)の値をそのまま読み、決まり(版 2)で馬番を選ぶ。数え直さない・境を足さない。
- 決まり: 人気馬が来やすい条件(未勝利戦・10 頭以下)のどれかが True、来にくい条件(3勝クラス)が False(None = 読めない は札なし)、
  馬の札の材料がある、1〜3 番人気で来にくい根拠の数が 0 の馬(人気の順)。券種は複勝。
- 版 2(設計 11 章、2026-11-18): さらに、材料が取れなかった札(unk)が 0 個の馬だけ。unk の欄が無い行(版 1 の形)は「確認できない」で入れない。
  まだ来ていない札(wait)は外さない。版は config の version で決まる(1 なら版 1 の決まり)。
- 版 3(設計 12 章、2026-11-19): 見分け(site_gauge)を直した(待ちのまま線を過ぎた・札の対象なのに当たりが無い = 材料なし)。
  見分けの版(記録の行・目安の unk_ver = site_gauge.UNK_VER)が config の unk_ver_min より古い・欄が無い行は「確認できない」で札なし。
- 発走の前は今の目安から(門は site_gauge.record と同じ = 記録に残る物だけ)、発走の後は記録の発走前の最後の行から作る。
- 結果・払戻・着順は読まない。自動購入・通知はこの部品を読まない(テストで固定)。build_site を import しない。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "gauge_buy.json"
LOG_DIR = ROOT / "data" / "central_gauge"
_CFG: dict | None = None
_ROWS: dict = {}


def load_config(path: Path | None = None) -> dict:
    """設定(版・始める日・言葉)。sha256 を _sha256 に入れる。既定の場所の物は 1 回だけ読む。"""
    global _CFG
    if path is None and _CFG is not None:
        return _CFG
    raw = Path(path or CONFIG).read_bytes()
    cfg = json.loads(raw.decode("utf-8"))
    cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
    if path is None:
        _CFG = cfg
    return cfg


def unk_ver_ok(unk_ver, cfg: dict) -> bool:
    """見分けの版(記録の行・目安の unk_ver)が決まりの受け付ける版(config の unk_ver_min)以上か。"""
    return type(unk_ver) is int and unk_ver >= int(cfg["unk_ver_min"])


def pick(hits: dict, horse_ok, horses: dict, cfg: dict | None = None, unk_ver=None) -> list[int]:
    """決まり(config の版)で選んだ馬番(人気の順)。札を出さないレースは []。今の目安にも記録の行にも同じ関数を使う。
    unk_ver = その目安・行の見分けの版(版 3 から読む)。"""
    cfg = cfg or load_config()
    hits = hits or {}
    if not horse_ok:
        return []
    if not any(hits.get(k) is True for k in cfg["easy"]):
        return []
    if any(hits.get(k) is not False for k in cfg["hard"]):  # None(読めない)は札なし
        return []
    ver = int(cfg.get("version") or 1)
    if ver >= 3 and not unk_ver_ok(unk_ver, cfg):  # 古い見分けの行・欄の無い行 = 確認できない
        return []
    v2 = ver >= 2
    out = []
    for h in (horses or {}).values():
        pop, num, count = h.get("pop"), h.get("num"), h.get("count")
        if isinstance(pop, int) and 1 <= pop <= int(cfg["pop_max"]) and type(count) is int and count == 0 and num is not None:
            if v2 and not (isinstance(h.get("unk"), list) and not h["unk"]):  # 材料が取れなかった札がある・欄が無い = 確認できない
                continue
            out.append((pop, num))
    return [n for _p, n in sorted(out)]


def from_gauge(g: dict | None, cfg: dict | None = None) -> list[int]:
    if not g:
        return []
    return pick(g["race"]["hits"], g["horse"]["ok"], g["horse"]["horses"], cfg, g.get("unk_ver"))


def from_record(x: dict | None, cfg: dict | None = None) -> list[int]:
    if not x:
        return []
    return pick((x.get("race") or {}).get("hits"), x.get("horse_ok"), x.get("horses"), cfg, x.get("unk_ver"))


def last_record(rid: str, date: str, log_dir: Path | None = None) -> dict | None:
    """そのレースの記録の発走前の最後の行(built_at が最大)。月のファイルは 1 回だけ読む。"""
    path = Path(log_dir or LOG_DIR) / f"{date[:7]}.jsonl"
    if path not in _ROWS:
        rows: dict = {}
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        x = json.loads(line)
                    except ValueError:
                        continue
                    cur = rows.get(x.get("race_id"))
                    if cur is None or (x.get("built_at") or "") >= (cur.get("built_at") or ""):
                        rows[x.get("race_id")] = x
        _ROWS[path] = rows
    return _ROWS[path].get(rid)


def shown(row: dict, now: datetime | None = None, cfg: dict | None = None, log_dir: Path | None = None) -> list[int]:
    """画面に出す札の馬番。始める日より前・発走時刻なしは []。発走の前は記録の門と同じ条件で今の目安から、後は記録から。"""
    cfg = cfg or load_config()
    date = row.get("date") or ""
    if not date[:1].isdigit() or date < cfg["start"] or not row.get("post_time"):
        return []
    now = now or datetime.now().astimezone()
    try:
        post = datetime.fromisoformat(row["post_time"])
    except (TypeError, ValueError):
        return []
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    if now >= post:
        return from_record(last_record(row["rid"], date, log_dir), cfg)
    a1, v2 = row.get("a1"), row.get("v2")
    if row.get("post_hoc") or not ((a1 and a1[1] in ("pre", "auto")) or (v2 and v2[1] in ("pre", "auto"))):
        return []
    return from_gauge(row.get("gauge"), cfg)


def card_tag(nums: list[int], esc, cfg: dict | None = None) -> str:
    """一覧のカード・直前の画面の札(言葉と馬番だけ)。"""
    if not nums:
        return ""
    cfg = cfg or load_config()
    return f"<span class='tag buy'>{esc(cfg['label'])} {esc(cfg['bet'])} {esc('・'.join(str(n) for n in nums))}</span>"


def panel(nums: list[int], esc, chip, name_of, cfg: dict | None = None) -> str:
    """レース詳細の 1 行。chip(num) = 馬番の箱の HTML、name_of(num) = 馬名。"""
    if not nums:
        return ""
    cfg = cfg or load_config()
    # 馬番の箱と馬名は 1 かたまりで折り返す(馬名の途中で折らない。2026-11-21)
    horses = " ".join(f"<span style='white-space:nowrap'>{chip(n)} {esc(name_of(n) or '')}</span>" for n in nums)
    return (f"<section class='info gauge' style='margin-top:14px'><p><span class='tag buy'>{esc(cfg['label'])} {esc(cfg['bet'])}</span> "
            f"{horses}</p><p class='note'>{esc(cfg['note'])}</p></section>")
