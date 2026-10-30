"""H115・H116 の counts / run の入出力と守り(H114 と同じ: counts は 1 回・records の sha・台帳の開始の行・未コミット・登録の sha)。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from jvhist import retro_common as rc


class Paths:
    def __init__(self, name: str, dry: bool = False):
        d = rc.LOG / name
        self.name, self.dry, self.dir = name, dry, d
        suffix = "_dry" if dry else ""
        self.records = d / f"records{suffix}.jsonl"
        self.counts = d / f"counts{suffix}.json"
        self.run = d / f"run{suffix}.json"
        self.ledger_mark = f"phase163 {name} run の開始の行"


def open_inputs(dry: bool, version: str):
    """(hist の接続, jv_odds の接続 or None, 期間)。dry は dev DB・開発期間、本番はブロック。t10 版は 0B41 の取得中は開かない。"""
    db = rc.DEV_DB if dry else rc.HIST_DB
    if not db.exists():
        raise SystemExit(f"{db.name} が無い")
    jv = None
    if version == "t10":
        import h113_forward as h
        h.check_jv_free()
        from jvodds.db import connect_ro
        jv = connect_ro(rc.JV_ODDS_DB)
    return rc.ro(db), jv, (rc.DEV if dry else rc.BLOCK)


def write_counts(p: Paths, recs: list[dict], out: dict, version: str, period, now=lambda: datetime.now(rc.JST)) -> dict:
    if p.records.exists() or p.counts.exists():
        raise SystemExit(f"{p.records.name} か {p.counts.name} があるので止める(counts は 1 回)")
    b = rc.dumps_records(recs)
    full = {"made_at": now().isoformat(timespec="seconds"), "head": rc.head(), "version": version, "period": list(period), "dry": p.dry,
            "records_sha": rc.sha_bytes(b), **out, "note": "件数だけ。着順・払戻は読んでいない"}
    if not p.dry:
        reg = rc.load_registration()
        bad = rc.verify_pins(reg)
        if bad:
            raise SystemExit(f"登録の sha と違う: {bad}")
        if reg["version"] != version:
            raise SystemExit(f"登録の版 {reg['version']} と違う: {version}")
        full["registration_head"] = reg["head"]
    p.dir.mkdir(parents=True, exist_ok=True)
    p.records.write_bytes(b)
    p.counts.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    return full


def check_run(p: Paths, gate_key: str = "gate") -> tuple[dict, list[dict]]:
    """run の前の守り。(counts, records) を返す。"""
    if p.run.exists():
        raise SystemExit(f"{p.run.name} があるので止める(run は 1 回)")
    if not p.counts.exists() or not p.records.exists():
        raise SystemExit("counts を先に")
    c = json.loads(p.counts.read_text(encoding="utf-8"))
    if gate_key in c and not c[gate_key].get("pass"):
        raise SystemExit(f"counts の門を通っていない: {c[gate_key]}。判定しない")
    b = p.records.read_bytes()
    if rc.sha_bytes(b) != c["records_sha"]:
        raise SystemExit("records の sha が counts と違う(止める)")
    if not p.dry:
        if not rc.ledger_has(p.ledger_mark):
            raise SystemExit(f"台帳に「{p.ledger_mark}」が無い")
        d = rc.dirty(list(rc.MODULES) + list(rc.FIXED_FILES))
        if d:
            raise SystemExit(f"未コミットの変更がある: {d}")
        bad = rc.verify_pins(rc.load_registration())
        if bad:
            raise SystemExit(f"登録の sha と違う: {bad}")
    recs = [json.loads(x) for x in b.decode("utf-8").splitlines() if x.strip()]
    return c, recs


def write_run(p: Paths, out: dict, c: dict, now=lambda: datetime.now(rc.JST)) -> dict:
    full = {"made_at": now().isoformat(timespec="seconds"), "head": rc.head(), "records_sha": c["records_sha"], "version": c["version"],
            "period": c["period"], "dry": p.dry, **out}
    p.dir.mkdir(parents=True, exist_ok=True)
    p.run.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    return full


def mix_ids() -> set[str]:
    f = rc.LOG / "mix_race_ids.txt"
    return {ln.strip() for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()} if f.exists() else set()


def strip_secondary(out: dict) -> dict:
    return {k: v for k, v in out.items() if k != "secondary"}


def print_json(d: dict) -> None:
    print(json.dumps(d, ensure_ascii=False, indent=1))


def ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)
