"""phase293 ★超危険馬(中央のレース詳細の馬の行。表示と発走前の記録、設計 reports/phase293_super_danger_tag_design.md)。

- マイナスの札の説明にある「3着内が見込みより○ポイント少ない」を馬ごとに足し、合計が config の line(−5)以下なら、
  当たった札を馬の行から外して「★超危険馬」1 つにまとめる。押すと札の言葉と数字・合計が出る。
- 足すのは config の parts の 5 つだけ(中央で測った数字。1 つの札に数字は 1 つ)。数字の無い札・地方の数字の札・
  勝ちや割合の数字の札・レース全体の条件・プラスの札は足さない。押したときの説明は「札の説明の数字を足すと −14」
  の形で、足した数を 3着内の差として測った値とは書かない(重なりを数えていない目安)。
- まとめは HTML に書く最後の段だけ(元の札の記録・計画は変えない)。材料が欠けた札は 0 と同じに足されるので、記録の
  materials に札ごとの欠けを残す。正の行 = そのレースの発走前の最後の行。
- 来にくい人気薄(回収率だけの札)は roi_only の回収率が roi_line 未満なら色だけ濃く(site_unwon.py は固定なので呼ぶ側で包む)。
- config の start の日より前のレースでは何もしない(前の日のページは変えない)。enabled が false でも何もしない。
- 記録: data/super_danger/YYYY-MM.jsonl に追記だけ(発走前の pre・auto だけ、内容が前の行と違うときだけ)。結果は書かない。
- 予想・判定・買い目・本命の入れ替え(R4)には使わない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "super_danger.json"
LOG_DIR = ROOT / "data" / "super_danger"
STRONG_WRAP = "sd-strong"  # 回収率の低い札を包む span の class(build_site の CSS と同じ名前)
_CFG: tuple | None = None
_LAST: dict = {}


def load_config(path: Path = CONFIG) -> dict:
    global _CFG
    if _CFG is None or _CFG[0] != path:
        raw = path.read_bytes()
        cfg = json.loads(raw.decode("utf-8"))
        cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
        _CFG = (path, cfg)
    return _CFG[1]


def active(row: dict, cfg: dict) -> bool:
    """このレースで ★ と色を出すか(enabled で、レースの日が start 以降)。"""
    d = str(row.get("date") or "")
    return bool(cfg.get("enabled")) and len(d) == 10 and d >= str(cfg["start"])


def _fmt(x: float) -> str:
    return f"{x:g}".replace("-", "−")


def _by_key(res) -> dict:
    return (res or {}).get("by_key") or {}


# ---- 当て方(テストあり) ------------------------------------------------------------------------
def parts_of(row: dict, key: str, cfg: dict) -> list[dict]:
    """この馬に当たった数字の札 [{"id", "pt", "label"}](数字の大きい順)。1 つの札に数字は 1 つ。"""
    pt = cfg["parts"]
    out = []
    hu = _by_key(row.get("handicap_up")).get(key)
    if hu and hu.get("show"):
        out.append({"id": "handicap_up", "pt": pt["handicap_up"], "label": hu.get("label") or "ハンデ増の人気馬"})
    fd = (row.get("fade") or {}).get(key)
    if fd and fd.get("fade") and fd.get("checked"):  # 2014〜19 年の形(H116)だけ。1 番人気・形 3 つ以上の −6 は地方の数字なので足さない
        import site_fade
        out.append({"id": "fade_checked", "pt": pt["fade_checked"], "label": site_fade.fade_label(fd)})
    rl = _by_key(row.get("race_level")).get(key)
    if rl and rl.get("show") and rl.get("tag") == "weak_win":
        out.append({"id": "weak_win", "pt": pt["weak_win"], "label": rl.get("label") or "前走は弱い相手に勝っただけ"})
    tk = _by_key(row.get("train_kind")).get(key)
    if tk and tk.get("show"):
        out.append({"id": "train_kind", "pt": pt["train_kind"], "label": tk.get("label") or "調教が片方だけ"})
    if key in (row.get("danger") or {}):
        out.append({"id": "danger", "pt": pt["danger"], "label": "危険な人気馬"})
    return sorted(out, key=lambda p: p["pt"])


def judge(row: dict, key: str, cfg: dict) -> dict | None:
    """{"sum", "parts", "star"}。数字の札が 1 つも当たらなければ None。"""
    parts = parts_of(row, key, cfg)
    if not parts:
        return None
    s = round(sum(float(p["pt"]) for p in parts), 1)
    return {"sum": s, "parts": parts, "star": s <= float(cfg["line"])}


def central(row: dict, cfg: dict | None = None) -> dict | None:
    """{"by_key": {馬キー: judge}, "info", "config_sha", "unwon_strong"}。start の前・enabled でなければ None。"""
    cfg = cfg or load_config()
    if not active(row, cfg):
        return None
    keys = set(row.get("fade") or {}) | set(row.get("danger") or {})
    for name in ("handicap_up", "race_level", "train_kind"):
        keys |= set(_by_key(row.get(name)))
    out = {}
    for k in sorted(keys, key=str):
        j = judge(row, k, cfg)
        if j:
            out[k] = j
    return {"by_key": out, "info": ((row.get("signals") or {}).get("info") or {}), "config_sha": cfg["_sha256"],
            "unwon_strong": float(cfg["roi_only"]["unwon"]) < float(cfg["roi_line"])}


# ---- 表示 ----------------------------------------------------------------------------------------
def star_html(en: dict | None, esc, cfg: dict | None = None) -> str:
    if not en or not en.get("star"):
        return ""
    cfg = cfg or load_config()
    body = "・".join(f"{p['label']} {_fmt(p['pt'])}" for p in en["parts"])
    tip = cfg["tip"].format(parts=body, total=_fmt(en["sum"]))
    return f"<span class='tag warn strong' title='{esc(tip)}'>{esc(cfg['label'])}</span>"


def dropped(en: dict | None) -> set:
    """まとめて馬の行から外す札の id(★ のときだけ)。"""
    return {p["id"] for p in en["parts"]} if en and en.get("star") else set()


# ---- 記録(発走前だけ・結果なし) ------------------------------------------------------------------
def materials(row: dict) -> dict:
    """札ごとの材料の有無(欠けた札は 0 と同じに足されるので記録で見分ける)。
    res = 札の結果があるか(ハンデ戦でない・作れなかったは False)、unknown = 守りが unknown の馬の数、
    no_weight = ハンデ戦で 1〜3 番人気なのに今回の斤量が無い馬の数。"""
    def unknown(res) -> int:
        return sum(1 for v in _by_key(res).values() if (v or {}).get("guard") == "unknown")
    hu = row.get("handicap_up")
    no_w = sum(1 for v in _by_key(hu).values() if isinstance((v or {}).get("pop"), int) and v["pop"] <= 3 and v.get("w_now") is None)
    return {"handicap_up": {"res": hu is not None, "no_weight": no_w},
            "race_level": {"res": row.get("race_level") is not None, "unknown": unknown(row.get("race_level"))},
            "train_kind": {"res": row.get("train_kind") is not None, "unknown": unknown(row.get("train_kind"))},
            "fade": {"res": row.get("fade") is not None}, "danger": {"res": row.get("danger") is not None}}


def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def _last_hashes(path: Path) -> dict:
    if path not in _LAST:
        last: dict = {}
        if path.exists():
            with path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        x = json.loads(line)
                    except ValueError:
                        continue
                    last[x.get("race_id")] = x.get("hash")
        _LAST[path] = last
    return _LAST[path]


def record(row: dict, res: dict | None, now: datetime | None = None, log_dir: Path = LOG_DIR) -> bool:
    """発走前の pre・auto の予想のときだけ 1 レース 1 行を追記(数字の当たる馬が 0 頭でも書く。前の行と同じ中身なら書かない)。"""
    if not res or row.get("post_hoc") or not row.get("post_time"):
        return False
    a1 = row.get("a1")
    if not a1 or a1[1] not in ("pre", "auto"):
        return False
    now = now or datetime.now().astimezone()
    try:
        post = datetime.fromisoformat(row["post_time"])
    except (TypeError, ValueError):
        return False
    if post.tzinfo is None:
        post = post.replace(tzinfo=now.tzinfo)
    if now >= post:
        return False
    info = res.get("info") or {}
    src = {n: (row.get(n) or {}).get("config_sha") for n in ("handicap_up", "race_level", "train_kind")}
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"], "src": a1[1], "predicted_at": _field(a1[0], "predicted_at"),
            "odds_as_of": _field(a1[0], "odds_as_of"), "config_sha": res.get("config_sha"), "src_sha": src, "materials": materials(row),
            "horses": {k: {"num": (info.get(k) or {}).get("num"), "pop": (info.get(k) or {}).get("pop"), "sum": v["sum"],
                           "parts": [p["id"] for p in v["parts"]], "star": v["star"]} for k, v in sorted(res["by_key"].items())}}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = Path(log_dir) / f"{row['date'][:7]}.jsonl"
    last = _last_hashes(path)
    if last.get(row["rid"]) == h:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[row["rid"]] = h
    return True
