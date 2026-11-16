"""phase278 線 A・B・C の判定(設計 6 章)。本体の環境で動く(cv2 は使わない。読みの形の確かめは wide.py の関数)。

  uv run python scripts/banei_video/wide_judge.py a --race 11R   主の読み data/banei_video/read_a_<名前>.json の線 A
  uv run python scripts/banei_video/wide_judge.py copy           2 人の読みを reports/phase278_logs/ へ写す
                                                                  (どちらの sha256 も reports/phase278_history.md にあること)
  uv run python scripts/banei_video/wide_judge.py ab             写した 2 人の読みで線 A・B → reports/phase278_logs/judge_ab.json
  uv run python scripts/banei_video/wide_judge.py c              公式の数との突き合わせ(1 回だけ)→ reports/phase278_logs/judge_c.json

線 C の決め(コードで固定。設計 5 章・6 章):
- 公式の数は D:/keiba_banei/banei_db.db の pass 表(phase210 の取得)。頂上を越えた順位 = pass3、
  頂上を越えた時刻 = time_s − agari(走破タイム − 上り)。手前に着いた順位(pass2)は読まない。
- 主の比 = 順位の差が 1 以内の馬 ÷ pass3 がある馬の全部(読めなかった馬は外れ)。順位は「主の読みで特定が高・
  越えた時刻あり・pass3 あり」の馬の中で付け直す(読みは越えた時刻の早い順、公式は pass3 の小さい順。
  同じ値は上の順位にそろえる)。
- 副の比(報告だけ)= 「読みの時刻 − (time_s − agari)」から、その中央値を引いた残りが 3 秒以内の馬の割合。
  分母は 主の読みで特定が高・越えた時刻あり・time_s と agari の両方がある馬。
- 出すのは馬ごとの順位の差と、中央値を引いた後の秒の差だけ。着順・タイム・上り・pass3・中央値(ずれ)は出さない・書かない。
- 開けるのは 1 回だけ: 守り(道具がコミット済み・2 人の読みがコミット済み・台帳 6 章に開始の行がちょうど 1 行で
  この道具の sha256 の頭 12 桁つき・judge_c.json が無い)を通ってから、先に judge_c.json に「開けた」を書き、
  その後で DB を読む。途中で落ちても judge_c.json が残り、2 回目は動かない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from wide import FIELDS, RACES, validate_read  # noqa: E402

DATA = ROOT / "data" / "banei_video"
LOGS_REL = Path("reports") / "phase278_logs"
HISTORY_REL = Path("reports") / "phase278_history.md"
LEDGER_REL = Path("reports") / "oos_ledger.md"
PASS_DB = Path(r"D:\keiba_banei\banei_db.db")
RACE_IDS = {"11R": "202565101911", "1R": "202565101901"}
DESIGN_OFFICIAL_N = {"11R": 10, "1R": 9}  # 設計 5 章で件数だけ確かめた数(どの列で数えたかは書かれていない → 違っても止めずに印)
READERS = ("a", "b")  # a = 主、b = 副
LEDGER_CH6 = "## 6. 表示が登録"
LEDGER_MARK = "phase278 線 C の開始の行"

LINE_A_MIN = 8
LINE_B_MIN = 8
LINE_B_SEC = 2.0
LINE_B_SHARE = 0.8
LINE_C_RANK = 1
LINE_C_SHARE = 0.8
LINE_C_SUB_SEC = 3.0


class Stop(Exception):
    pass


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def read_name(reader: str, race: str) -> str:
    return f"read_{reader}_{RACES[race]['stem']}.json"


def load_read(path: Path, race: str, reader: str) -> dict:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    bad = validate_read(obj, race=race, reader=reader)
    if bad:
        raise Stop(f"{Path(path).name} の形が違う: {bad[:3]}")
    return obj


# ---- 線(テストの対象) -----------------------------------------------------------------------------------------------
def readable(h: dict) -> bool:
    """数える馬 = 特定が高・馬番あり・4 つとも読めた。"""
    return h.get("ident") == "高" and h.get("horse_number") is not None and all(h.get(f) is not None for f in FIELDS)


def line_a(read: dict) -> dict:
    n = sum(readable(h) for h in read["horses"])
    return {"n": n, "ok": n >= LINE_A_MIN}


def line_b(ra: dict, rb: dict) -> dict:
    A = {h["horse_number"]: h for h in ra["horses"] if readable(h)}
    B = {h["horse_number"]: h for h in rb["horses"] if readable(h)}
    base = sorted(set(A) & set(B))
    per, hit = {}, {"wait": 0, "climb": 0, "stops": 0, "over": 0}
    for n in base:
        a, b = A[n], B[n]
        d = {"wait": abs((a["climb_start"] - a["arrive"]) - (b["climb_start"] - b["arrive"])),
             "climb": abs((a["over"] - a["climb_start"]) - (b["over"] - b["climb_start"])),
             "over": abs(a["over"] - b["over"])}
        ok = {"wait": d["wait"] <= LINE_B_SEC, "climb": d["climb"] <= LINE_B_SEC, "stops": a["stops"] == b["stops"],
              "over": d["over"] <= LINE_B_SEC}
        for k, v in ok.items():
            hit[k] += v
        per[str(n)] = {**d, "stops_same": ok["stops"]}
    share = {k: (v / len(base) if base else None) for k, v in hit.items()}
    items = {k: bool(base) and len(base) >= LINE_B_MIN and share[k] >= LINE_B_SHARE for k in hit}
    return {"n": len(base), "n_ok": len(base) >= LINE_B_MIN, "share": share, "items_ok": items, "per_horse": per}


def rank_min(values: dict[int, float]) -> dict[int, int]:
    """小さい順の順位。同じ値は上の順位にそろえる(1, 2, 2, 4)。"""
    return {k: 1 + sum(1 for w in values.values() if w < v) for k, v in values.items()}


def line_c(ra: dict, official: dict[int, dict]) -> dict:
    """主の読み × 公式の数。official = {馬番: {"pass3", "time_s", "agari"}}。返すのは差と比だけ。"""
    over = {h["horse_number"]: h["over"] for h in ra["horses"]
            if h.get("ident") == "高" and h.get("horse_number") is not None and h.get("over") is not None}
    denom = sorted(n for n, o in official.items() if o.get("pass3") is not None)
    comp = [n for n in denom if n in over]
    rr = rank_min({n: over[n] for n in comp})
    ro = rank_min({n: official[n]["pass3"] for n in comp})
    rank_diff = {str(n): rr[n] - ro[n] for n in comp}
    hits = sum(abs(v) <= LINE_C_RANK for v in rank_diff.values())
    share = hits / len(denom) if denom else None
    sub_set = sorted(n for n, o in official.items()
                     if n in over and o.get("time_s") is not None and o.get("agari") is not None)
    d = {n: over[n] - (official[n]["time_s"] - official[n]["agari"]) for n in sub_set}
    med = statistics.median(d.values()) if d else None
    resid = {str(n): round(v - med, 2) for n, v in d.items()} if d else {}
    within = sum(abs(v) <= LINE_C_SUB_SEC for v in resid.values())
    return {"official_n": len(denom), "compared_n": len(comp), "missed": [n for n in denom if n not in over],
            "rank_diff": rank_diff, "hits": hits, "share": share, "ok": share is not None and share >= LINE_C_SHARE,
            "sub": {"n": len(sub_set), "within": within, "share": (within / len(sub_set)) if sub_set else None,
                    "resid": resid}}


# ---- 道具 ------------------------------------------------------------------------------------------------------
def cmd_a(a) -> int:
    p = Path(a.file) if a.file else DATA / read_name("a", a.race)
    r = line_a(load_read(p, a.race, "a"))
    print(json.dumps({"race": a.race, "file": p.name, "sha256": sha_bytes(p.read_bytes()), **r}, ensure_ascii=False))
    return 0


def cmd_copy(_a) -> int:
    hist = (ROOT / HISTORY_REL).read_text(encoding="utf-8")
    plan = []
    for race in RACES:
        for rd in READERS:
            src = DATA / read_name(rd, race)
            if not src.is_file():
                raise Stop(f"{src.name} が無い")
            b = src.read_bytes()
            load_read(src, race, rd)
            h = sha_bytes(b)
            if h not in hist:
                raise Stop(f"{src.name} の sha256 {h[:12]}… が {HISTORY_REL.name} に無い(先に履歴に書いてコミット)")
            dst = ROOT / LOGS_REL / src.name
            if dst.exists() and dst.read_bytes() != b:
                raise Stop(f"{dst.name} がすでにあり、中身が違う")
            plan.append((src, dst, b, h))
    (ROOT / LOGS_REL).mkdir(parents=True, exist_ok=True)
    for _src, dst, b, _h in plan:
        dst.write_bytes(b)
    print(json.dumps({dst.name: h for _s, dst, _b, h in plan}, ensure_ascii=False, indent=1))
    return 0


def cmd_ab(_a) -> int:
    res = {"phase": "phase278", "step": "線 A・B", "created_at": datetime.now().isoformat(timespec="seconds"),
           "judge_sha256": sha_bytes(Path(__file__).read_bytes()), "races": {}}
    for race in RACES:
        rs = {rd: load_read(ROOT / LOGS_REL / read_name(rd, race), race, rd) for rd in READERS}
        res["races"][race] = {"A": line_a(rs["a"]), "B": line_b(rs["a"], rs["b"]),
                              "read_sha256": {rd: sha_bytes((ROOT / LOGS_REL / read_name(rd, race)).read_bytes())
                                              for rd in READERS}}
    out = ROOT / LOGS_REL / "judge_ab.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({r: {"A": v["A"], "B": {k: v["B"][k] for k in ("n", "n_ok", "share", "items_ok")}}
                      for r, v in res["races"].items()}, ensure_ascii=False, indent=1))
    return 0


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def committed_clean(root: Path, rels: list[str]) -> list[str]:
    bad = [r for r in rels if _git(root, "ls-files", "--error-unmatch", "--", r).returncode != 0]
    dirty = _git(root, "status", "--porcelain", "--", *rels).stdout.strip()
    return bad + ([dirty] if dirty else [])


def ledger_problem(text: str, sha_head: str) -> str | None:
    at6 = text.find(LEDGER_CH6)
    lines = [ln for ln in text.splitlines() if LEDGER_MARK in ln]
    n6 = text[at6:].count(LEDGER_MARK) if at6 >= 0 else 0
    if len(lines) != 1 or n6 != 1:
        return f"台帳 6 章に「{LEDGER_MARK}」の行がちょうど 1 行でない(6 章 {n6}・全体 {len(lines)})"
    if sha_head not in lines[0]:
        return "開始の行に wide_judge.py の sha256 の頭 12 桁が無い"
    return None


def c_guards(root: Path) -> None:
    tools = [Path(__file__).relative_to(ROOT).as_posix(), (HERE / "wide.py").relative_to(ROOT).as_posix()]
    bad = committed_clean(ROOT, tools)
    if bad:
        raise Stop(f"道具にコミットしていない変更がある: {bad}")
    reads = [(LOGS_REL / read_name(rd, race)).as_posix() for race in RACES for rd in READERS]
    missing = [r for r in reads if not (root / r).is_file()]
    if missing:
        raise Stop(f"2 人の読みが写されていない: {missing}")
    bad = committed_clean(root, reads)
    if bad:
        raise Stop(f"2 人の読みがコミットされていない: {bad}")
    for race in RACES:
        for rd in READERS:
            load_read(root / LOGS_REL / read_name(rd, race), race, rd)
    prob = ledger_problem((root / LEDGER_REL).read_text(encoding="utf-8"), sha_bytes(Path(__file__).read_bytes())[:12])
    if prob:
        raise Stop(prob)
    if (root / LOGS_REL / "judge_c.json").exists():
        raise Stop("judge_c.json がある。公式の数を開けるのは 1 回だけ")


def read_official(db: Path) -> dict[str, dict[int, dict]]:
    c = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True, timeout=30)
    try:
        return {race: {hn: {"pass3": p3, "time_s": ts, "agari": ag}
                       for hn, p3, ts, ag in c.execute(
                           "SELECT horse_number, pass3, time_s, agari FROM pass WHERE race_id = ?", (rid,))}
                for race, rid in RACE_IDS.items()}
    finally:
        c.close()


def cmd_c(a) -> int:
    root = Path(a.root).resolve() if a.root else ROOT
    if root != ROOT and a.db is None:
        raise Stop("--root を付けるときは --db も付ける(試しで本物の DB を開かない)")
    if root == ROOT and a.db is not None and Path(a.db).resolve() != PASS_DB.resolve():
        raise Stop("本物の置き場では --db を変えない(1 回だけの印を試しで使わない)")
    db = Path(a.db) if a.db else PASS_DB
    c_guards(root)
    out = root / LOGS_REL / "judge_c.json"
    judge_sha = sha_bytes(Path(__file__).read_bytes())
    head = {"phase": "phase278", "step": "線 C", "judge_sha256": judge_sha,
            "opened_at": datetime.now().isoformat(timespec="seconds")}
    out.write_text(json.dumps({**head, "status": "opening"}, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        off = read_official(db)
        empty = [race for race, rows in off.items() if not rows]
        if empty:
            out.write_text(json.dumps({**head, "status": f"止めた: 行が無いレース {empty}"}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            print(json.dumps({"stop": f"行が無いレース {empty}(何も比べていない)"}, ensure_ascii=False))
            return 1
        res = {}
        for race in RACES:
            ra = load_read(root / LOGS_REL / read_name("a", race), race, "a")
            r = line_c(ra, off[race])
            r["official_n_design"] = DESIGN_OFFICIAL_N[race]
            r["official_n_differs"] = r["official_n"] != DESIGN_OFFICIAL_N[race]
            r["read_a_sha256"] = sha_bytes((root / LOGS_REL / read_name("a", race)).read_bytes())
            res[race] = r
        del off
    except Exception as ex:  # 値を含みうる文は出さない(型の名前だけ)
        out.write_text(json.dumps({**head, "status": f"落ちた: {type(ex).__name__}"}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print(json.dumps({"stop": f"落ちた: {type(ex).__name__}(judge_c.json は残した。2 回目は動かない)"},
                         ensure_ascii=False))
        return 1
    final = {**head, "status": "ok", "line": {"rank": LINE_C_RANK, "share": LINE_C_SHARE, "sub_sec": LINE_C_SUB_SEC},
             "races": res}
    out.write_text(json.dumps(final, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({race: {k: r[k] for k in ("official_n", "official_n_differs", "compared_n", "hits", "share", "ok")}
                      | {"sub_share": r["sub"]["share"]} for race, r in res.items()}, ensure_ascii=False, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="phase278 線 A・B・C(設計 6 章)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("a")
    p.add_argument("--race", required=True, choices=list(RACES))
    p.add_argument("--file", default=None)
    sub.add_parser("copy")
    sub.add_parser("ab")
    p = sub.add_parser("c")
    p.add_argument("--db", default=None)  # 試しだけ(--root と組で)。本番は付けない
    p.add_argument("--root", default=None)  # 試し(作った DB と作った git の置き場)だけ。本番は付けない
    a = ap.parse_args(argv)
    try:
        return {"a": cmd_a, "copy": cmd_copy, "ab": cmd_ab, "c": cmd_c}[a.cmd](a)
    except Stop as ex:
        print(json.dumps({"stop": str(ex)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
