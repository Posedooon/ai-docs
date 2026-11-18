"""地方の「今日の馬場での実績」の足し引き(phase313)の前向きの読み。設計 reports/phase313_nar_going_record_shift_design.md 4 章。

コマンド:
  register   登録(錨)を 1 回だけ書く(reports/phase313_logs/registration.json)。from は登録する日の翌日以降。
             phase305 の登録の版(規則と b)と scripts/site_nar_venue.py の sha256 を写す(「前」はいつもその版で作る)。
  counts     件数だけ(レース数・頭数・側ごと・発走前の馬場が無くて数えなかったレース数・次の look までの残り)。
             閉じた月ごとに、数えた馬の一覧(レース・馬番・側だけ。結果は入れない)を months/<月>.json に 1 回だけ残し、
             頭数とハッシュを counts.jsonl に足す(2 回目からは今の一覧のハッシュと比べ、違えば知らせる。一覧は書き換えない)。
             3着内・z は出さない・計算もしない。
  report mid|final  中間(30,000 頭に届いた開催日の終わりまで)・最後(2027-11-30 まで、または --closed --until)。各 1 回だけ。
             閉じた月は残した一覧を正とする(DB の後埋めで群が動いても数える馬は替わらない)。
  p305-stop  phase305 が途中で外れたときに、phase305 を掛けた最後の日を 1 回だけ残す(その日までのレースにだけ登録の版を掛ける)。
  selftest   作り物の行で符号・切り方・読みの線・seed・ハッシュの守り・残した一覧の扱いを確かめる(DB を使わない)。

数える馬: site_nar._load の行(画面と同じ補正の後)のうち、開催日が from 〜 (--until か昨日)、status が ok・ok_stale、post_hoc でない、
正式の結果(entries)があるレースで、phase289 の記録に発走前の馬場がある(ダートの)レース。登録の版で付けた r["going"] に入った馬
(前日までの過去走で作った g_own が側に入る馬。画面に出たかでは分けない)で、正式の結果で取消・除外でない馬。
着順が無く取消でない馬(競走中止)は 3着内でない(0)。正式の結果に行が無い馬は数えない(確認できない)。
量: s = 良い側 +1・悪い側 −1、前 p0 = phase313 を入れる前の画面の数字(phase305 の登録の版が当たる馬はその後)、
後 p1 = σ(logit(元の数字) + b_305 + b_313)、z0 = s×(y−p0)、z1 = s×(y−p1)。ブロックは場 × 開催日。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import site_nar_going as sg  # noqa: E402

JST = timezone(timedelta(hours=9))
LOG_DIR = ROOT / "reports" / "phase313_logs"
CONFIG = ROOT / "config" / "nar_going_shift.json"
MODULE = ROOT / "scripts" / "site_nar_going.py"
TOOL = Path(__file__).resolve()
P305_REG = ROOT / "reports" / "phase305_logs" / "registration.json"
P305_MODULE = ROOT / "scripts" / "site_nar_venue.py"
NAR_DB = ROOT / "keiba_nar.db"
LOOK183 = ROOT / "reports" / "phase183_logs" / "look.json"
MID_HEADS = 30000
FINAL_DATE = "2027-11-30"
N_BOOT = 2000
SEED = 20261119
BLOCK = "場 × 開催日"
SIGN = {"良い側": 1, "悪い側": -1}
BANDS = (("15% 未満", 0.0, 0.15), ("15% 以上 40% 未満", 0.15, 0.40), ("40% 以上", 0.40, 1.01))


class Stop(Exception):
    """道具を止める理由(普通の日本語)。"""


def sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def today_jst() -> str:
    return datetime.now(JST).date().isoformat()


def yesterday(today: str) -> str:
    return (date.fromisoformat(today) - timedelta(days=1)).isoformat()


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def git_head() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        return out.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def _rel(p: Path) -> str:
    try:
        return Path(p).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


# ---- 登録 -------------------------------------------------------------------------------------------
def register(reg_path: Path, config_path: Path, today: str, p305_reg: Path = P305_REG, p305_module: Path = P305_MODULE) -> dict:
    if reg_path.exists():
        raise Stop(f"登録はもうあります({reg_path})。書き直しません。")
    vers = json.loads(Path(config_path).read_text(encoding="utf-8")).get("versions") or []
    if len(vers) != 1:
        raise Stop(f"config の版が 1 つではありません({len(vers)} 個)。どの版を登録するか決められません。")
    v = vers[0]
    frm = v.get("from") or ""
    if frm.startswith("2099"):
        raise Stop("from が 2099 年のままです(足し引きを始めていない)。始める日を from に入れてから登録します。")
    if frm <= today:
        raise Stop(f"from({frm})が今日({today})以前です。from は登録する日の翌日以降にします。")
    r305 = json.loads(Path(p305_reg).read_text(encoding="utf-8"))
    if r305.get("module_sha256") != sha_file(p305_module):
        raise Stop("phase305 の部品 site_nar_venue.py が phase305 の登録と違います。「前」を登録の版で作れないので止めます。")
    reg = {"phase": 313, "from": frm, "registered_at": now_iso(), "version": v,
           "config_sha256": sha_file(config_path), "module_sha256": sha_file(MODULE), "tool_sha256": sha_file(TOOL),
           "p305": {"registration": _rel(p305_reg), "registration_sha256": sha_file(p305_reg), "from": r305.get("from"),
                    "version": r305.get("version"), "module": _rel(p305_module), "module_sha256": sha_file(p305_module)},
           # 固定の見張り(scripts/pin_guard.py)が読む形: 部品と道具 = modules、設定 = fixed_files(生のバイトの sha256)
           "modules": {_rel(MODULE): sha_file(MODULE), _rel(TOOL): sha_file(TOOL), _rel(p305_module): sha_file(p305_module)},
           "fixed_files": {_rel(config_path): sha_file(config_path)},
           "block": BLOCK, "seed": SEED, "n_boot": N_BOOT, "mid_heads": MID_HEADS, "final_date": FINAL_DATE,
           "git_head": git_head()}
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return reg


def load_reg(reg_path: Path, module_path: Path = MODULE, tool_path: Path = TOOL, p305_module: Path = P305_MODULE) -> dict:
    """登録を読み、部品・道具・phase305 の部品の sha256 を今のファイルと比べる。違えば止める。"""
    if not reg_path.exists():
        raise Stop(f"登録がありません({reg_path})。先に register を動かします。")
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    bad = []
    for name, want, path in (("足し引きの部品", reg.get("module_sha256"), module_path), ("この道具", reg.get("tool_sha256"), tool_path),
                             ("phase305 の部品(「前」を作る)", (reg.get("p305") or {}).get("module_sha256"), p305_module)):
        now = sha_file(path)
        if want != now:
            bad.append(f"{name} {Path(path).name}(登録 {str(want)[:12]} / 今 {now[:12]})")
    if bad:
        raise Stop("登録の後にファイルが変わっています: " + "、".join(bad) + "。登録の版で数えられないので止めます。")
    return reg


def check_until(reg: dict, config_path: Path, until: str | None) -> None:
    """今の config の版が登録の版と違うときは --until(足し引きを止めた前の日)が要る。"""
    try:
        vers = json.loads(Path(config_path).read_text(encoding="utf-8")).get("versions") or []
    except (OSError, ValueError):
        vers = None
    if not (vers is not None and len(vers) == 1 and vers[0] == reg["version"]) and not until:
        raise Stop("今の config の版が登録の版と違います(足し引きを止めた・替えた)。"
                   "--until YYYY-MM-DD(足し引きを止めた前の日)を付けて動かします。")


def p305_stop(path: Path, last_day: str) -> dict:
    """phase305 を掛けた最後の日を 1 回だけ残す(追記のみ。書き直さない)。"""
    if path.exists():
        raise Stop(f"phase305 の止めた日はもう残っています({path})。書き直しません。")
    date.fromisoformat(last_day)
    obj = {"phase305_last_day": last_day, "written_at": now_iso()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return obj


def p305_last_day(path: Path) -> str | None:
    return json.loads(path.read_text(encoding="utf-8"))["phase305_last_day"] if path.exists() else None


# ---- 数える馬 ------------------------------------------------------------------------------------------
def code_of(r: dict) -> str:
    return str((r.get("race") or {}).get("track_code") or r["race_id"][4:6])


def in_range(r: dict, frm: str, until: str) -> bool:
    return frm <= (r.get("race_date") or "") <= until and r.get("status") in ("ok", "ok_stale") and not r.get("post_hoc")


def current_items(rows: list[dict], result_of, groups_of, frm: str, until: str) -> tuple[list[tuple], dict]:
    """登録の版で付けた r["going"] から数える馬の一覧 [(race_id, 馬番, 側)] と、除いた物の件数。結果の 3着内は読まない。"""
    items: list[tuple] = []
    info = {"rows_in_range": 0, "no_going_by_month": {}, "turf": 0, "no_official": 0, "no_result_row": 0, "scratched": 0}
    for r in rows:
        if not in_range(r, frm, until):
            continue
        info["rows_in_range"] += 1
        t = groups_of(r["race_date"]).get(str(r["race_id"])) or {}
        if t.get("surface") not in (None, sg.DIRT):
            info["turf"] += 1
            continue
        if not t.get("grp"):
            ym = r["race_date"][:7]
            info["no_going_by_month"][ym] = info["no_going_by_month"].get(ym, 0) + 1
            continue
        going = r.get("going")
        if not going:
            continue
        res = result_of(r)
        if not res or res.get("source") != "official" or not res.get("full") or res.get("cancelled"):
            info["no_official"] += 1
            continue
        fin, scr = res.get("finish") or {}, res.get("scratched") or set()
        for num, v in going.items():
            n = int(num)
            if n in scr:
                info["scratched"] += 1
            elif n not in fin:
                info["no_result_row"] += 1
            else:
                items.append((r["race_id"], n, v["side"]))
    return sorted(items), info


def make_recs(items: list[tuple], row_of: dict, result_of, version: dict, with_outcome: bool) -> tuple[list[dict], dict]:
    """一覧の馬ごとに p0・p1(と y)を作る。p0 = 行の r["venue"](phase305 の登録の版)があればその値、無ければ元の数字。
    p1 = σ(logit(元の数字) + b_305 + b_313)(側の b は登録の版)。"""
    recs, miss = [], {"no_row": 0, "no_horse": 0, "no_result": 0}
    bs = version.get("b") or {}
    for rid, n, side in items:
        r = row_of.get(rid)
        if r is None:
            miss["no_row"] += 1
            continue
        h = next((x for x in r.get("horses") or [] if x.get("horse_number") is not None and int(x["horse_number"]) == n), None)
        if h is None or h.get("top3") is None:
            miss["no_horse"] += 1
            continue
        ven = (r.get("venue") or {}).get(n)
        p0 = float(ven["top3"]) if ven else float(h["top3"])
        p1 = sg.values(h, (float(ven["b"]) if ven else 0.0) + float(bs[side]))["top3"]
        rec = {"race_id": rid, "date": r["race_date"], "code": code_of(r), "num": n, "side": side, "s": SIGN[side],
               "p0": p0, "p1": float(p1)}
        if with_outcome:
            res = result_of(r)
            fin = (res or {}).get("finish") or {}
            if not res or res.get("source") != "official" or n not in fin or n in (res.get("scratched") or set()):
                miss["no_result"] += 1
                continue
            f = fin[n]
            rec["y"] = 1 if (f is not None and 1 <= int(f) <= 3) else 0  # 着順なし・取消でない = 競走中止 = 0
        recs.append(rec)
    return recs, miss


def gather(reg: dict, until: str, nar_db: Path = NAR_DB, stop_path: Path | None = None) -> dict:
    """実物の行を読み、phase305 の登録の版(止めた日まで)と phase313 の登録の版を一時ファイルの config にして足し引きを付ける。
    記録は書かない。返す物: rows・row_of・result_of・groups_of・info。"""
    import site_nar
    import site_nar_venue as snv
    rows, conn = site_nar._load(nar_db)
    if conn is None:
        raise Stop(f"地方の DB を開けません({nar_db})。")
    frm = reg["from"]
    rows = [r for r in rows if frm <= (r.get("race_date") or "") <= until]
    last305 = p305_last_day(stop_path or LOG_DIR / "p305_stop.json")
    with tempfile.TemporaryDirectory() as td:
        c305, c313 = Path(td) / "p305.json", Path(td) / "p313.json"
        c305.write_text(json.dumps({"versions": [reg["p305"]["version"]]}, ensure_ascii=False), encoding="utf-8")
        c313.write_text(json.dumps({"versions": [reg["version"]]}, ensure_ascii=False), encoding="utf-8")
        on305 = [r for r in rows if last305 is None or r["race_date"] <= last305]
        for r in rows:
            r.pop("venue", None)
        cnt305 = snv.attach(on305, conn, config_path=c305)
        cnt = sg.attach(rows, conn, config_path=c313)
    today = today_jst()
    memo: dict = {}

    def result_of(r):
        if r["race_id"] not in memo:
            memo[r["race_id"]] = site_nar.race_result(conn, r["race_id"], r["race_date"], today)
        return memo[r["race_id"]]
    gmemo: dict = {}

    def groups_of(d):
        if d not in gmemo:
            gmemo[d] = sg.today_groups(d)
        return gmemo[d]
    for r in rows:  # 結果を先に読んでから閉じる(数えるのは呼び手)
        if in_range(r, frm, until):
            result_of(r)
    conn.close()
    return {"rows": rows, "row_of": {r["race_id"]: r for r in rows}, "result_of": lambda r: memo.get(r["race_id"]),
            "groups_of": groups_of, "info": {"attach": cnt, "attach_p305": cnt305, "p305_last_day": last305}}


# ---- 閉じた月の一覧 --------------------------------------------------------------------------------------
def list_hash(items) -> str:
    return hashlib.sha256(json.dumps(sorted([list(x) for x in items]), ensure_ascii=False).encode("utf-8")).hexdigest()


def month_end(ym: str) -> date:
    y, m = int(ym[:4]), int(ym[5:7])
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def closed_months(frm: str, until: str, today: str) -> list[str]:
    """閉じた月(月末の 3 日後を過ぎた月)で、from 〜 until にかかる月。"""
    out, ym = [], frm[:7]
    while ym <= until[:7]:
        if date.fromisoformat(today) > month_end(ym) + timedelta(days=3):
            out.append(ym)
        y, m = int(ym[:4]), int(ym[5:7])
        ym = f"{y + (m == 12):04d}-{m % 12 + 1:02d}"
    return out


def saved_list(out_dir: Path, ym: str) -> list[tuple] | None:
    p = out_dir / "months" / f"{ym}.json"
    if not p.exists():
        return None
    return [tuple(x) for x in json.loads(p.read_text(encoding="utf-8"))["items"]]


def update_months(out_dir: Path, items: list[tuple], months: list[str], no_going: dict) -> list[str]:
    """閉じた月ごとに: 一覧が無ければ months/<月>.json に 1 回だけ書き、counts.jsonl に 1 行。あればハッシュを比べ、
    違えば changed: true の行(前の値も)を足して知らせる(一覧は書き換えない = 残した一覧が正)。返す物は知らせの文。"""
    msgs = []
    lines = out_dir / "counts.jsonl"
    for ym in months:
        part = sorted(x[:3] for x in items if x[3] == ym)  # items は (race_id, 馬番, 側, 年月)
        h = list_hash(part)
        row = {"month": ym, "heads": len(part), "races": len({x[0] for x in part}), "hash": h,
               "no_going_races": int(no_going.get(ym, 0)), "written_at": now_iso(), "changed": False}
        old = saved_list(out_dir, ym)
        if old is None:
            p = out_dir / "months" / f"{ym}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({"month": ym, "hash": h, "heads": len(part), "items": [list(x) for x in part]},
                                    ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
            msgs.append(f"{ym}: 一覧を残した(頭数 {len(part)}・レース {row['races']}・発走前の馬場が無くて数えなかったレース "
                        f"{row['no_going_races']})")
        else:
            oh = list_hash(old)
            if oh == h:
                msgs.append(f"{ym}: 残した一覧と同じ(足さない)")
                continue
            row.update(changed=True, saved_hash=oh, saved_heads=len(old))
            msgs.append("!" * 40 + f"\n!! {ym} の今の一覧が残した一覧と違います(頭数 残した {len(old)} → 今 {len(part)})。"
                        "DB の後埋め等を確かめる。数えるのは残した一覧のまま。\n" + "!" * 40)
        lines.parent.mkdir(parents=True, exist_ok=True)
        with lines.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return msgs


def with_month(items: list[tuple], row_of: dict) -> list[tuple]:
    return [(rid, n, side, row_of[rid]["race_date"][:7]) for rid, n, side in items]


def final_items(cur: list[tuple], row_of: dict, out_dir: Path, months: list[str]) -> list[tuple]:
    """閉じた月は残した一覧、ほかは今の一覧。"""
    keep = [x for x in cur if row_of[x[0]]["race_date"][:7] not in months]
    for ym in months:
        keep += saved_list(out_dir, ym) or []
    return sorted(keep)


# ---- 量・区間・読み ---------------------------------------------------------------------------------
def z_values(recs: list[dict], key: str) -> list[float]:
    p = "p0" if key == "z0" else "p1"
    return [x["s"] * (x["y"] - x[p]) for x in recs]


def block_ci(recs: list[dict], key: str = "z0", n_boot: int = N_BOOT, seed: int = SEED) -> tuple[float, float, float]:
    """平均と、開催日(場 × 日)ブロックのブートストラップの 95%。返す物はポイント(×100)。"""
    import numpy as np
    z = z_values(recs, key)
    blocks: dict[tuple, list[float]] = {}
    for x, v in zip(recs, z):
        blocks.setdefault((x["code"], x["date"]), []).append(v)
    keys = sorted(blocks)
    sums = np.array([sum(blocks[k]) for k in keys])
    ns = np.array([len(blocks[k]) for k in keys])
    idx = np.random.default_rng(seed).integers(0, len(keys), size=(n_boot, len(keys)))
    means = sums[idx].sum(axis=1) / ns[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(sum(z) / len(z) * 100), float(lo * 100), float(hi * 100)


def mean_pt(recs: list[dict], key: str) -> float | None:
    z = z_values(recs, key)
    return float(sum(z) / len(z) * 100) if z else None


def cut_at_heads(recs: list[dict], heads: int) -> tuple[list[dict], str | None]:
    """開催日の順に足して、合計が初めて heads に届いた開催日の終わりまで(その日は丸ごと)。届かなければ (全部, None)。"""
    per: dict[str, int] = {}
    for x in recs:
        per[x["date"]] = per.get(x["date"], 0) + 1
    total = 0
    for d in sorted(per):
        total += per[d]
        if total >= heads:
            return [x for x in recs if x["date"] <= d], d
    return recs, None


def read_mid(lo: float, hi: float) -> str:
    return "外す" if hi <= 0 else "続ける"


def read_final(lo: float, hi: float) -> str:
    return "束は通る" if lo > 0 else "全部外す"


def read_side(mean: float) -> str:
    return "外す" if mean <= 0 else "残す"


def n_blocks(recs: list[dict]) -> int:
    return len({(x["code"], x["date"]) for x in recs})


def tally(items: list[tuple], row_of: dict) -> dict:
    by = {s: sum(1 for x in items if x[2] == s) for s in sg.SIDES}
    last = max((row_of[x[0]]["race_date"] for x in items), default=None)
    return {"heads": len(items), "races": len({x[0] for x in items}), "by_side": by, "last_date": last}


# ---- コマンド ---------------------------------------------------------------------------------------
def cmd_counts(reg_path: Path, out_dir: Path, until: str | None, today: str, config_path: Path = CONFIG,
               gather_fn=gather) -> dict:
    reg = load_reg(reg_path)
    check_until(reg, config_path, until)
    end = until or yesterday(today)
    g = gather_fn(reg, end)
    items, info = current_items(g["rows"], g["result_of"], g["groups_of"], reg["from"], end)
    t = tally(items, g["row_of"])
    months = closed_months(reg["from"], end, today)
    msgs = update_months(out_dir, with_month(items, g["row_of"]), months, info["no_going_by_month"])
    print("## 今日の馬場での実績の足し引きの前向きの記録の件数(phase313)")
    print(f"始めた日(from): {reg['from']} / 数えた範囲の終わり: {end} / 数えた最後の開催日: {t['last_date']}")
    print(f"レース数 {t['races']}・頭数 {t['heads']}(良い側 {t['by_side']['良い側']}・悪い側 {t['by_side']['悪い側']})")
    print(f"中間の読みまで残り {max(0, MID_HEADS - t['heads'])} 頭(30,000 頭。閉じた月の残した一覧と今の一覧で数え直すと少し違うことがある)"
          f" / 最後の読みは {FINAL_DATE} の後")
    print("発走前の馬場が無くて数えなかったレース(月ごと): "
          + ("、".join(f"{k} {v}" for k, v in sorted(info["no_going_by_month"].items())) or "なし")
          + f" / 芝で数えなかったレース {info['turf']}")
    a = g["info"]["attach"]
    print(f"登録との照合: 部品・道具・phase305 の部品の sha256 は一致。数えた版 = 登録の版(from {reg['from']})"
          + ("" if until is None else f"。--until {until}") + f"。phase305 を掛けた最後の日: {g['info']['p305_last_day'] or '止めていない'}")
    print(f"範囲の行 {info['rows_in_range']}・足し引きが付いたレース {a.get('races')}・掛からなかった行 {a.get('skipped')}・"
          f"部品のエラー {a.get('errors')}・正式の結果が無いレース {info['no_official']}・"
          f"取消で除いた馬 {info['scratched']}・結果に行が無い馬 {info['no_result_row']}")
    for m in msgs:
        print(m)
    return {"tally": t, "months": msgs, "info": info}


def _excluded(info: dict, miss: dict) -> dict:
    return {**{k: info.get(k, 0) for k in ("no_official", "scratched", "no_result_row", "turf")},
            "no_going": sum(info.get("no_going_by_month", {}).values()), **miss}


def _write_report(out_dir: Path, name: str, obj: dict, md: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    (out_dir / f"{name}.md").write_text(md, encoding="utf-8", newline="\n")


def cmd_report(which: str, reg_path: Path, out_dir: Path, until: str | None, closed: bool, today: str,
               config_path: Path = CONFIG, gather_fn=gather, look_path: Path = LOOK183) -> dict:
    reg = load_reg(reg_path)
    check_until(reg, config_path, until)
    name = "forward_mid" if which == "mid" else "forward_final"
    if (out_dir / f"{name}.json").exists():
        raise Stop(f"{'中間' if which == 'mid' else '最後'}の読みはもうあります({name}.json)。1 回だけです。")
    if which == "mid":
        if not look_path.exists():
            raise Stop(f"地方の ◎ の複勝(phase183)の読み({look_path})がまだありません。その後に開きます。")
        end = until or yesterday(today)
    elif closed:
        if not until:
            raise Stop("--closed には --until(足し引きを止めた前の日)が要ります。")
        end = min(FINAL_DATE, until)
    elif today > FINAL_DATE:
        end = min(FINAL_DATE, until) if until else FINAL_DATE
    else:
        raise Stop(f"最後の読みは {FINAL_DATE} の後か、--closed --until <日>(足し引きを止めたとき)だけです。")
    g = gather_fn(reg, end)
    cur, info = current_items(g["rows"], g["result_of"], g["groups_of"], reg["from"], end)
    months = closed_months(reg["from"], end, today)
    msgs = update_months(out_dir, with_month(cur, g["row_of"]), months, info["no_going_by_month"])
    items = final_items(cur, g["row_of"], out_dir, months)
    recs, miss = make_recs(items, g["row_of"], g["result_of"], reg["version"], True)
    if not recs:
        raise Stop("数える馬が 0 頭です。")
    head = {"phase": 313, "from": reg["from"], "n_boot": N_BOOT, "seed": SEED, "block": BLOCK,
            "excluded": _excluded(info, miss), "closed_months_from_saved_list": months, "month_msgs": msgs,
            "written_at": now_iso()}
    if which == "mid":
        part, cut = cut_at_heads(recs, MID_HEADS)
        if cut is None:
            raise Stop(f"合計がまだ {len(recs)} 頭で 30,000 頭に届いていません。")
        m, lo, hi = block_ci(part, "z0")
        verdict = read_mid(lo, hi)
        obj = {**head, "kind": "mid", "cut_date": cut, "heads": len(part), "races": len({x["race_id"] for x in part}),
               "blocks": n_blocks(part), "z0_mean_pt": round(m, 3), "ci95_pt": [round(lo, 3), round(hi, 3)], "verdict": verdict}
        md = (f"# phase313 今日の馬場での実績の足し引きの前向きの読み(中間)\n\n"
              f"- 範囲: {reg['from']} 〜 {cut}(合計が初めて 30,000 頭に届いた開催日の終わりまで)\n"
              f"- 頭数 {obj['heads']}・レース {obj['races']}・ブロック({BLOCK}){obj['blocks']}\n"
              f"- 入れる前の数字との差(向きをそろえた平均): {m:+.2f} ポイント、95% の幅 {lo:+.2f} 〜 {hi:+.2f}"
              f"(ブロックの引き直し {N_BOOT} 回・seed {SEED})\n"
              f"- 読み: **{verdict}**(幅が丸ごと 0 以下なら外す、それ以外は続ける)\n"
              f"- 除いた物(件数だけ): {obj['excluded']}\n"
              f"- 確認ではない(同じ窓で選んだ量の前向きの読み)。側ごとの値と入れた後の差は出さない。\n")
        _write_report(out_dir, name, obj, md)
        print(md)
        return obj
    m, lo, hi = block_ci(recs, "z0")
    verdict = read_final(lo, hi)
    obj = {**head, "kind": "final", "until": end, "heads": len(recs), "races": len({x["race_id"] for x in recs}),
           "blocks": n_blocks(recs), "z0_mean_pt": round(m, 3), "ci95_pt": [round(lo, 3), round(hi, 3)], "verdict": verdict,
           "z1_mean_pt": round(mean_pt(recs, "z1"), 3), "intervals": 1}
    lines = ["# phase313 今日の馬場での実績の足し引きの前向きの読み(最後)\n", f"- 範囲: {reg['from']} 〜 {end}",
             f"- 頭数 {obj['heads']}・レース {obj['races']}・ブロック({BLOCK}){obj['blocks']}",
             f"- 入れる前の数字との差(向きをそろえた平均): {m:+.2f} ポイント、95% の幅 {lo:+.2f} 〜 {hi:+.2f}"
             f"(ブロックの引き直し {N_BOOT} 回・seed {SEED})",
             f"- 読み: **{verdict}**(幅が丸ごと 0 より上なら束は通る、それ以外は全部外す)"]
    by = {}
    for s in sg.SIDES:
        part = [x for x in recs if x["side"] == s]
        if part:
            mz = mean_pt(part, "z0")
            by[s] = {"heads": len(part), "z0_mean_pt": round(mz, 3), "z1_mean_pt": round(mean_pt(part, "z1"), 3),
                     "verdict": read_side(mz) if verdict == "束は通る" else "外す"}
    obj["by_side"] = by
    if verdict == "束は通る":
        lines.append("- 側ごと(入れる前の数字との差の平均が 0 以下の側は外す):")
    else:
        lines.append("- 束が通らないので両方の側を外す(差を確認できない場合も外す)。側ごとは参考:")
    for s, v in by.items():
        lines.append(f"  - {s}: {v['heads']} 頭・前との差 {v['z0_mean_pt']:+.2f}・後との差(参考){v['z1_mean_pt']:+.2f}・**{v['verdict']}**")
    bands = {}
    for nm_, a, b in BANDS:
        part = [x for x in recs if a <= x["p0"] < b]
        bands[nm_] = {"heads": len(part), "z0_mean_pt": None if not part else round(mean_pt(part, "z0"), 3),
                      "z1_mean_pt": None if not part else round(mean_pt(part, "z1"), 3)}
    obj["bands"] = bands
    lines.append(f"- 参考: 束の入れた後との差 {obj['z1_mean_pt']:+.2f} ポイント")
    lines.append("- 参考: 入れる前の数字の帯ごと(形の確かめ):")
    for nm_, v in bands.items():
        z0 = "—" if v["z0_mean_pt"] is None else f"{v['z0_mean_pt']:+.2f}"
        z1 = "—" if v["z1_mean_pt"] is None else f"{v['z1_mean_pt']:+.2f}"
        lines.append(f"  - {nm_}: {v['heads']} 頭・前との差 {z0}・後との差 {z1}")
    lines.append("- 出した区間の本数: 1(束の前との差だけ)")
    lines.append(f"- 除いた物(件数だけ): {obj['excluded']}")
    lines.append("- 確認ではない(同じ窓で選んだ量の前向きの読み)。幅が 0 をまたぐときは「差を確認できない」。")
    md = "\n".join(lines) + "\n"
    _write_report(out_dir, name, obj, md)
    print(md)
    return obj


# ---- selftest(作り物のデータ。DB を使わない)------------------------------------------------------
def selftest() -> None:
    import random
    ok = []
    ver = {"from": "2026-12-01", "thresholds": {"lo": -0.02, "hi": 0.02}, "b": {"良い側": 0.2, "悪い側": -0.2}}

    def row(rid, d, n=3, venue=None):
        return {"race_id": rid, "race_date": d, "status": "ok", "post_hoc": 0, "race": {"track_code": rid[4:6]},
                "horses": [{"horse_number": i, "top3": 0.1 * i, "win": 0.02 * i, "top2": 0.05 * i} for i in range(1, n + 1)],
                "venue": venue or {}}

    # ① 符号・取消・競走中止・発走前の馬場の無いレース・counts は 3着内を作らない
    r1 = row("202650120101", "2026-12-01", venue={1: {"top3": 0.12, "b": 0.3}})
    r1["going"] = {1: {"side": "悪い側"}, 2: {"side": "良い側"}, 3: {"side": "良い側"}}
    r2 = row("202650120102", "2026-12-01")
    r2["going"] = {1: {"side": "良い側"}}
    res = {"source": "official", "full": True, "cancelled": False, "finish": {1: 5, 2: 1, 3: None}, "scratched": {3}}
    grp = {"2026-12-01": {"202650120101": {"grp": "稍重", "surface": "ダ"}, "202650120102": {"grp": None, "surface": "ダ"}}}
    items, info = current_items([r1, r2], lambda r: res, lambda d: grp[d], "2026-12-01", "2026-12-31")
    assert items == [("202650120101", 1, "悪い側"), ("202650120101", 2, "良い側")] and info["scratched"] == 1, items
    assert info["no_going_by_month"] == {"2026-12": 1}, "発走前の馬場の無いレースを数えなかった数が違う"
    recs, _ = make_recs(items, {"202650120101": r1}, lambda r: res, ver, True)
    a = next(x for x in recs if x["num"] == 1)
    assert a["s"] == -1 and a["y"] == 0 and z_values([a], "z0")[0] > 0, "悪い側で来なかった馬の z0 が正でない"
    assert abs(a["p0"] - 0.12) < 1e-12, "「前」に phase305 の数字を使っていない"
    assert abs(a["p1"] - sg.shift(0.1, 0.3 - 0.2)) < 1e-12, "「後」が b の和になっていない"
    res2 = dict(res, scratched=set())
    recs2, _ = make_recs([("202650120101", 3, "良い側")], {"202650120101": r1}, lambda r: res2, ver, True)
    assert recs2[0]["y"] == 0, "競走中止が 3着内でない(0)にならない"
    recs3, _ = make_recs(items, {"202650120101": r1}, lambda r: res, ver, False)
    assert all("y" not in x for x in recs3), "counts で 3着内を計算した"
    ok.append("① 符号・取消を除く・競走中止は 0・発走前の馬場の無いレースは数えず月ごとに数える・前は phase305 の後・後は b の和")

    # ② 30,000 頭に届いた開催日で切る
    def mk(d, n):
        return [{"race_id": f"{d}r", "date": d, "code": "50", "num": i, "side": "良い側", "s": 1, "p0": 0.3, "p1": 0.31, "y": 0}
                for i in range(n)]
    recs = mk("2027-03-01", 15000) + mk("2027-03-02", 14999) + mk("2027-03-03", 10) + mk("2027-03-04", 7)
    part, cut = cut_at_heads(recs, MID_HEADS)
    assert cut == "2027-03-03" and len(part) == 30009, "30,000 頭の切り方"
    assert cut_at_heads(recs[:29999], MID_HEADS)[1] is None, "届かないのに切った"
    ok.append("② 30,000 頭に届いた開催日は丸ごと入り、次の日は入らない")

    # ③ 読みの線と ④ seed
    assert read_mid(-2.0, 0.0) == "外す" and read_mid(-2.0, 0.01) == "続ける"
    assert read_final(0.01, 2.0) == "束は通る" and read_final(0.0, 2.0) == "全部外す"
    assert read_side(0.0) == "外す" and read_side(0.01) == "残す"
    rnd = random.Random(1)
    rr = [{"race_id": f"r{d}", "date": f"2027-01-{d % 28 + 1:02d}", "code": str(45 + d % 3), "num": i, "side": "良い側",
           "s": rnd.choice([1, -1]), "p0": (p := rnd.uniform(0.05, 0.6)), "p1": p, "y": int(rnd.random() < p)}
          for d in range(40) for i in range(30)]
    assert block_ci(rr) == block_ci(rr) and block_ci(rr, seed=SEED + 1)[1:] != block_ci(rr)[1:], "seed"
    ok.append("③ 読みの線(中間: 上端 0 以下で外す/最後: 下端 0 より上で束は通る/側: 平均 0 以下で外す)・④ 同じ seed で同じ区間")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # ⑤ 登録と sha の守り
        cfg = td / "cfg.json"
        cfg.write_text(json.dumps({"versions": [ver]}), encoding="utf-8")
        p305m = P305_MODULE  # 読むだけ(sha を写す)
        p305r = td / "p305.json"
        p305r.write_text(json.dumps({"from": "2026-11-18", "version": {"from": "2026-11-18", "rules": []},
                                     "module_sha256": sha_file(p305m)}), encoding="utf-8")
        reg_path = td / "registration.json"
        reg = register(reg_path, cfg, "2026-11-25", p305r, p305m)
        assert reg["p305"]["version"]["from"] == "2026-11-18" and reg["seed"] == SEED and reg["block"] == BLOCK
        for bad_args, msg in (((reg_path, cfg, "2026-11-25", p305r, p305m), "2 回目"),):
            try:
                register(*bad_args)
                raise AssertionError(f"登録を {msg} 書けた")
            except Stop:
                pass
        c2 = td / "c2.json"
        c2.write_text(json.dumps({"versions": [dict(ver, **{"from": "2099-01-01"})]}), encoding="utf-8")
        try:
            register(td / "r2.json", c2, "2026-11-25", p305r, p305m)
            raise AssertionError("from 2099 で登録できた")
        except Stop:
            pass
        called = []

        def fake(*_a):
            called.append(1)
            return {}
        try:
            load_reg(reg_path, p305_module=td / "cfg.json")
            raise AssertionError("phase305 の部品が違うのに止まらない")
        except Stop as e:
            assert "phase305" in str(e)
        r_bad = json.loads(reg_path.read_text(encoding="utf-8"))
        r_bad["module_sha256"] = "0" * 64
        bad = td / "bad.json"
        bad.write_text(json.dumps(r_bad), encoding="utf-8")
        for fn in (lambda: cmd_counts(bad, td, None, "2027-01-10", cfg, fake),
                   lambda: cmd_report("final", bad, td, "2026-12-20", True, "2027-01-10", cfg, fake)):
            try:
                fn()
                raise AssertionError("部品のハッシュが違うのに止まらない")
            except Stop as e:
                assert "site_nar_going.py" in str(e)
        assert not called, "止まる前に数えた"
        ok.append("⑤ 登録(phase305 の版の写し・seed・ブロック)・2 回目と from 2099 は止まる・部品と phase305 の部品の sha が違えば止まる")

        # ⑥ 閉じた月は残した一覧が正(今の一覧が替わっても数える馬は替わらない)
        out = td / "o"
        rowmap = {f"20265012{d:02d}01": row(f"20265012{d:02d}01", f"2026-12-{d:02d}", n=6) for d in range(1, 29)}
        rowmap.update({f"20265001{d:02d}01": row(f"20265001{d:02d}01", f"2027-01-{d:02d}", n=6) for d in range(1, 29)})
        cur = sorted((rid, n, "良い側" if n % 2 else "悪い側") for rid in rowmap for n in (1, 2, 3))
        msgs = update_months(out, with_month(cur, rowmap), ["2026-12"], {"2026-12": 2})
        assert "一覧を残した" in msgs[0] and saved_list(out, "2026-12") is not None
        cur2 = [x for x in cur if x[1] != 3]  # 後埋めで 3 番の馬が側から外れた
        msgs2 = update_months(out, with_month(cur2, rowmap), ["2026-12"], {})
        assert "違います" in msgs2[0], "一覧が替わったのに知らせない"
        fi = final_items(cur2, rowmap, out, ["2026-12"])
        dec = [x for x in fi if x[0].startswith("20265012")]
        assert len(dec) == 28 * 3 and len([x for x in fi if x[0].startswith("20265001")]) == 28 * 2, "残した一覧を正にしていない"
        jl = [json.loads(s) for s in (out / "counts.jsonl").read_text(encoding="utf-8").splitlines()]
        assert jl[0]["no_going_races"] == 2 and jl[1]["changed"] and jl[1]["saved_heads"] == 84
        ok.append("⑥ 閉じた月の一覧は 1 回だけ残し、今の一覧が替われば知らせ、数えるのは残した一覧(数えなかったレース数も残す)")

        # ⑦ report の本体: 中間の門・最後の側ごと
        rnd = random.Random(2)
        pos = []
        for k in range(60):
            d = (date(2027, 1, 1) + timedelta(days=k)).isoformat()
            for i in range(520):
                side = "良い側" if i % 2 else "悪い側"
                p0 = rnd.choice([0.1, 0.3, 0.5])
                y = int(rnd.random() < (p0 + 0.2 if side == "良い側" else p0 + 0.05))  # 悪い側は見込みより来る = 外す側
                pos.append({"race_id": f"{d}{i // 10}", "date": d, "code": ("45", "50", "51")[i // 10 % 3], "num": i % 10,
                            "side": side, "s": SIGN[side], "p0": p0, "p1": p0, "y": y})
        rows_all = {x["race_id"]: {"race_id": x["race_id"], "race_date": x["date"]} for x in pos}

        def fake_gather(*_a):
            return {"rows": [], "row_of": rows_all, "result_of": lambda r: None, "groups_of": lambda d: {}, "info": {}}
        import nar_going_shift as me
        real_cur, real_make = me.current_items, me.make_recs
        try:
            me.current_items = lambda *a: ([], {"no_going_by_month": {}})
            me.make_recs = lambda *a: (pos, {})
            out1 = td / "o1"
            try:
                me.cmd_report("mid", reg_path, out1, "2027-03-31", False, "2027-04-01", cfg, fake_gather, td / "look.json")
                raise AssertionError("phase183 の look の前に中間を開いた")
            except me.Stop:
                pass
            (td / "look.json").write_text("{}", encoding="utf-8")
            mid = me.cmd_report("mid", reg_path, out1, "2027-03-31", False, "2027-04-01", cfg, fake_gather, td / "look.json")
            assert mid["heads"] >= MID_HEADS and mid["verdict"] == "続ける" and "by_side" not in mid
            try:
                me.cmd_report("final", reg_path, out1, "2027-03-31", False, "2027-04-01", cfg, fake_gather)
                raise AssertionError("--closed なしで期日前に最後を開いた")
            except me.Stop:
                pass
            fin = me.cmd_report("final", reg_path, out1, "2027-03-31", True, "2027-04-01", cfg, fake_gather)
            assert fin["verdict"] == "束は通る" and fin["by_side"]["良い側"]["verdict"] == "残す"
            assert fin["by_side"]["悪い側"]["verdict"] == "外す", fin["by_side"]
        finally:
            me.current_items, me.make_recs = real_cur, real_make
        ok.append("⑦ report: 中間は phase183 の look の前は止まり側ごとを出さない、最後は束が通れば点推定 0 以下の側を外す")
    for line in ok:
        print("通った:", line)
    print("selftest: 全部通った")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="phase313 今日の馬場での実績の足し引きの前向きの読み")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("register", "counts", "report", "p305-stop", "selftest"):
        p = sub.add_parser(name)
        if name == "selftest":
            continue
        p.add_argument("--reg", type=Path, default=LOG_DIR / "registration.json", help="登録のパス(試し用)")
        p.add_argument("--out-dir", type=Path, default=LOG_DIR, help="出力の場所(試し用)")
        if name == "register":
            p.add_argument("--config", type=Path, default=CONFIG, help="config のパス(試し用)")
            p.add_argument("--today", help="今日の日付 YYYY-MM-DD(試し用)")
        elif name == "p305-stop":
            p.add_argument("last_day", help="phase305 を掛けた最後の日 YYYY-MM-DD")
        else:
            p.add_argument("--until", help="足し引きを止めた前の日 YYYY-MM-DD")
        if name == "counts":
            p.add_argument("--today", help="今日の日付 YYYY-MM-DD(試し用。閉じた月の決めに使う)")
        if name == "report":
            p.add_argument("which", choices=("mid", "final"))
            p.add_argument("--closed", action="store_true", help="足し引きを止めたので最後の読みを開く(--until と一緒に)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "register":
            reg = register(a.reg, a.config, a.today or today_jst())
            print(f"登録した: {a.reg}(from {reg['from']}・config {reg['config_sha256'][:12]}・部品 {reg['module_sha256'][:12]}・"
                  f"道具 {reg['tool_sha256'][:12]}・phase305 の部品 {reg['p305']['module_sha256'][:12]}・HEAD {str(reg['git_head'])[:12]})")
        elif a.cmd == "p305-stop":
            print("残した:", p305_stop(a.out_dir / "p305_stop.json", a.last_day))
        elif a.cmd == "counts":
            cmd_counts(a.reg, a.out_dir, a.until, a.today or today_jst())
        elif a.cmd == "report":
            cmd_report(a.which, a.reg, a.out_dir, a.until, a.closed, today_jst())
    except Stop as e:
        print("止めた:", e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
