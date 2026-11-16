"""地方の場の特徴の足し引き(phase305)の前向きの読み。設計 reports/phase305_nar_venue_shift_design.md 5 章。

コマンド:
  register  登録(錨)を 1 回だけ書く(reports/phase305_logs/registration.json)。from は登録する日の翌日以降。
  counts    件数だけ(レース数・頭数・id ごと・次の look までの残り)。閉じた月ごとに頭数と一覧のハッシュを counts.jsonl に足す。
            3着内・z は出さない・計算もしない。
  report mid|final  中間(3,000 頭に届いた開催日の終わりまで)・最後(2027-11-30 まで、または --closed --until)。各 1 回だけ。
  selftest  作り物の行で符号・切り方・読みの線・seed・部品のハッシュの守りを確かめる(DB を使わない)。

数える馬: site_nar._load の行(画面と同じ補正の後)のうち、開催日が from 〜 (--until か昨日)、status が ok・ok_stale、
post_hoc でない、正式の結果(entries)があるレース。その中の r["venue"] に入った馬で、正式の結果で取消・除外でない馬。
着順が無く取消でない馬(競走中止)は 3着内でない(0)。正式の結果に行が無い馬は数えない(確認できない)。
量: s = b の合計の符号、p0 = 足し引き前の 3着内率(r["horses"])、p1 = 足し引き後、z0 = s×(y−p0)、z1 = s×(y−p1)。
数えるのは登録の版(registration.json の version)で、今の config ではない。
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

import site_nar_venue as snv  # noqa: E402

JST = timezone(timedelta(hours=9))
LOG_DIR = ROOT / "reports" / "phase305_logs"
CONFIG = ROOT / "config" / "nar_venue_shift.json"
MODULE = ROOT / "scripts" / "site_nar_venue.py"
TOOL = Path(__file__).resolve()
NAR_DB = ROOT / "keiba_nar.db"
LOOK183 = ROOT / "reports" / "phase183_logs" / "look.json"
MID_HEADS = 3000
FINAL_DATE = "2027-11-30"
N_BOOT = 2000
SEED = 20261117
FIRST_IDS = ("N08", "N09")
ID_GROUPS = ("N01", "N02", "N03", "N04", "N06", "初めて")
BANDS = (("15% 未満", 0.0, 0.15), ("15% 以上 40% 未満", 0.15, 0.40), ("40% 以上", 0.40, 1.01))


class Stop(Exception):
    """道具を止める理由(普通の日本語)。"""


def sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def today_jst() -> str:
    return datetime.now(JST).date().isoformat()


def yesterday(today: str) -> str:
    return (date.fromisoformat(today) - timedelta(days=1)).isoformat()


def git_head() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        return out.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


# ---- 登録 -------------------------------------------------------------------------------------------
def register(reg_path: Path, config_path: Path, today: str) -> dict:
    if reg_path.exists():
        raise Stop(f"登録はもうあります({reg_path})。書き直しません。")
    data = json.loads(Path(config_path).read_text(encoding="utf-8"))
    vers = data.get("versions") or []
    if len(vers) != 1:
        raise Stop(f"config の版が 1 つではありません({len(vers)} 個)。どの版を登録するか決められません。")
    v = vers[0]
    frm = v.get("from") or ""
    if frm.startswith("2099"):
        raise Stop("from が 2099 年のままです(足し引きを始めていない)。始める日を from に入れてから登録します。")
    if frm <= today:
        raise Stop(f"from({frm})が今日({today})以前です。from は登録する日の翌日以降にします。")
    def rel(p: Path) -> str:  # 固定の見張り(pin_guard)が読む名前。フォルダの外(試しの設定)はそのままの文字
        try:
            return Path(p).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            return str(p)
    reg = {"phase": 305, "from": frm, "registered_at": datetime.now(JST).isoformat(timespec="seconds"),
           "version": v, "config_sha256": sha_file(config_path), "module_sha256": sha_file(MODULE),
           "tool_sha256": sha_file(TOOL),
           # 固定の見張り(scripts/pin_guard.py の phase305)が読む形: 部品と道具 = modules、設定 = fixed_files(生のバイトの sha256)
           "modules": {rel(MODULE): sha_file(MODULE), rel(TOOL): sha_file(TOOL)},
           "fixed_files": {rel(config_path): sha_file(config_path)},
           "mid_heads": MID_HEADS, "final_date": FINAL_DATE, "git_head": git_head()}
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    reg_path.write_text(json.dumps(reg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return reg


def load_reg(reg_path: Path, module_path: Path = MODULE, tool_path: Path = TOOL) -> dict:
    """登録を読み、部品と道具の sha256 を今のファイルと比べる。違えば止める。"""
    if not reg_path.exists():
        raise Stop(f"登録がありません({reg_path})。先に register を動かします。")
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    bad = []
    if reg.get("module_sha256") != sha_file(module_path):
        bad.append(f"足し引きの部品 {module_path.name}(登録 {str(reg.get('module_sha256'))[:12]} / 今 {sha_file(module_path)[:12]})")
    if reg.get("tool_sha256") != sha_file(tool_path):
        bad.append(f"この道具 {tool_path.name}(登録 {str(reg.get('tool_sha256'))[:12]} / 今 {sha_file(tool_path)[:12]})")
    if bad:
        raise Stop("登録の後にファイルが変わっています: " + "、".join(bad) + "。登録の版で数えられないので止めます。")
    return reg


def check_until(reg: dict, config_path: Path, until: str | None) -> None:
    """今の config の版が登録の版と違うときは --until(足し引きを止めた前の日)が要る。"""
    try:
        vers = json.loads(Path(config_path).read_text(encoding="utf-8")).get("versions") or []
    except (OSError, ValueError):
        vers = None
    same = vers is not None and len(vers) == 1 and vers[0] == reg["version"]
    if not same and not until:
        raise Stop("今の config の版が登録の版と違います(足し引きを止めた・替えた)。"
                   "--until YYYY-MM-DD(足し引きを止めた前の日)を付けて動かします。")


# ---- 数える馬を集める --------------------------------------------------------------------------------
def horse_records(rows: list[dict], result_of, frm: str, until: str, with_outcome: bool) -> tuple[list[dict], dict]:
    """r["venue"] が付いた行から数える馬の一覧。result_of(row) は正式の結果の dict か None。
    with_outcome=False のときは y を作らない(counts は 3着内を計算しない)。"""
    recs: list[dict] = []
    info = {"rows_in_range": 0, "no_official": 0, "no_result_row": 0, "scratched": 0}
    for r in rows:
        d = r.get("race_date") or ""
        if not (frm <= d <= until) or r.get("status") not in ("ok", "ok_stale") or r.get("post_hoc"):
            continue
        info["rows_in_range"] += 1
        venue = r.get("venue")
        if not venue:
            continue
        res = result_of(r)
        if not res or res.get("source") != "official" or not res.get("full") or res.get("cancelled"):
            info["no_official"] += 1
            continue
        fin = res.get("finish") or {}
        scr = res.get("scratched") or set()
        p0_of = {int(h["horse_number"]): h.get("top3") for h in r.get("horses") or [] if h.get("horse_number") is not None}
        code = snv.race_key(r)[0]
        for num, v in venue.items():
            n = int(num)
            if n in scr:
                info["scratched"] += 1
                continue
            if n not in fin:
                info["no_result_row"] += 1
                continue
            p0 = p0_of.get(n)
            if p0 is None:
                continue
            rec = {"race_id": r["race_id"], "date": d, "code": code, "num": n, "ids": list(v["ids"]),
                   "s": 1 if v["b"] > 0 else -1, "p0": float(p0), "p1": float(v["top3"])}
            if with_outcome:
                f = fin[n]
                rec["y"] = 1 if (f is not None and 1 <= int(f) <= 3) else 0  # 着順なし・取消でない = 競走中止 = 0
            recs.append(rec)
    return recs, info


def gather(reg: dict, until: str, with_outcome: bool, nar_db: Path = NAR_DB) -> tuple[list[dict], dict]:
    """実物の行を読み、登録の版を一時ファイルの config にして足し引きを付け、数える馬を集める。記録は書かない。"""
    import site_nar
    rows, conn = site_nar._load(nar_db)
    if conn is None:
        raise Stop(f"地方の DB を開けません({nar_db})。")
    frm = reg["from"]
    rows = [r for r in rows if frm <= (r.get("race_date") or "") <= until]
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / "registered_version.json"
        cfg.write_text(json.dumps({"versions": [reg["version"]]}, ensure_ascii=False), encoding="utf-8")
        cnt = snv.attach(rows, conn, config_path=cfg)
    today = today_jst()
    recs, info = horse_records(rows, lambda r: site_nar.race_result(conn, r["race_id"], r["race_date"], today),
                               frm, until, with_outcome)
    info["attach"] = cnt
    conn.close()
    return recs, info


# ---- 数え・切り方・ハッシュ ---------------------------------------------------------------------------
def id_groups(ids) -> set[str]:
    return {("初めて" if i in FIRST_IDS else i) for i in ids}


def tally(recs: list[dict]) -> dict:
    by_id: dict[str, int] = {}
    for x in recs:
        for i in x["ids"]:
            by_id[i] = by_id.get(i, 0) + 1
    first = sum(1 for x in recs if any(i in FIRST_IDS for i in x["ids"]))
    return {"heads": len(recs), "races": len({x["race_id"] for x in recs}), "by_id": dict(sorted(by_id.items())),
            "first_merged": first, "last_date": max((x["date"] for x in recs), default=None)}


def list_hash(recs: list[dict]) -> str:
    items = sorted((x["race_id"], x["num"], "+".join(x["ids"]), f"{x['p0']:.6f}", f"{x['p1']:.6f}") for x in recs)
    return hashlib.sha256(json.dumps(items, ensure_ascii=False).encode("utf-8")).hexdigest()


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


def month_end(ym: str) -> date:
    y, m = int(ym[:4]), int(ym[5:7])
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return nxt - timedelta(days=1)


def closed_months(frm: str, until: str, today: str) -> list[str]:
    """閉じた月(月末の 3 日後を過ぎた月)で、from 〜 until にかかる月。"""
    out = []
    ym = frm[:7]
    while ym <= until[:7]:
        if date.fromisoformat(today) > month_end(ym) + timedelta(days=3):
            out.append(ym)
        y, m = int(ym[:4]), int(ym[5:7])
        ym = f"{y + (m == 12):04d}-{m % 12 + 1:02d}"
    return out


def update_month_lines(path: Path, recs: list[dict], months: list[str]) -> list[str]:
    """閉じた月ごとに 1 行。もう行がある月はハッシュを比べ、違えば changed: true の行を足す。返す物は知らせの文。"""
    last: dict[str, dict] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                o = json.loads(line)
                last[o["month"]] = o
    msgs, new = [], []
    for ym in months:
        part = [x for x in recs if x["date"][:7] == ym]
        t = tally(part)
        row = {"month": ym, "heads": t["heads"], "races": t["races"], "hash": list_hash(part),
               "written_at": datetime.now(JST).isoformat(timespec="seconds"), "changed": False}
        old = last.get(ym)
        if old is None:
            new.append(row)
            msgs.append(f"{ym}: 新しく行を足した(頭数 {t['heads']}・レース {t['races']})")
        elif old["hash"] != row["hash"]:
            row["changed"] = True
            new.append(row)
            msgs.append("!" * 40 + f"\n!! {ym} の一覧が前と違います(頭数 前 {old['heads']} → 今 {t['heads']}、"
                        f"レース 前 {old['races']} → 今 {t['races']})。DB の後埋め等を確かめる。\n" + "!" * 40)
        else:
            msgs.append(f"{ym}: 前と同じ(足さない)")
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as f:
            for row in new:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return msgs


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
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(keys), size=(n_boot, len(keys)))
    means = sums[idx].sum(axis=1) / ns[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(sum(z) / len(z) * 100), float(lo * 100), float(hi * 100)


def mean_pt(recs: list[dict], key: str) -> float | None:
    z = z_values(recs, key)
    return float(sum(z) / len(z) * 100) if z else None


def read_mid(lo: float, hi: float) -> str:
    return "外す" if hi <= 0 else "続ける"


def read_final(lo: float, hi: float) -> str:
    return "束は通る" if lo > 0 else "全部外す"


def read_id(mean: float) -> str:
    return "外す" if mean <= 0 else "残す"


def n_blocks(recs: list[dict]) -> int:
    return len({(x["code"], x["date"]) for x in recs})


# ---- コマンド ---------------------------------------------------------------------------------------
def cmd_counts(reg_path: Path, out_dir: Path, until: str | None, today: str, config_path: Path = CONFIG,
               gather_fn=gather) -> dict:
    reg = load_reg(reg_path)
    check_until(reg, config_path, until)
    end = until or yesterday(today)
    recs, info = gather_fn(reg, end, False)
    assert all("y" not in x for x in recs)
    t = tally(recs)
    for rule in reg["version"].get("rules") or []:  # 当たりが 0 頭の id も出す
        t["by_id"].setdefault(rule["id"], 0)
    t["by_id"] = dict(sorted(t["by_id"].items()))
    months = closed_months(reg["from"], end, today)
    msgs = update_month_lines(out_dir / "counts.jsonl", recs, months)
    print("## 足し引きの前向きの記録の件数(phase305)")
    print(f"始めた日(from): {reg['from']} / 数えた範囲の終わり: {end} / 数えた最後の開催日: {t['last_date']}")
    print(f"レース数 {t['races']}・頭数 {t['heads']}")
    print("id ごとの頭数: " + "、".join(f"{k} {v}" for k, v in t["by_id"].items())
          + f"(初めて = N08・N09 を合わせて {t['first_merged']})")
    print(f"中間の読みまで残り {max(0, MID_HEADS - t['heads'])} 頭(3,000 頭)/ 最後の読みは {FINAL_DATE} の後")
    print(f"登録との照合: 部品・道具の sha256 は一致。数えた版 = 登録の版(from {reg['from']})"
          + ("" if until is None else f"。--until {until}"))
    a = info.get("attach") or {}
    print(f"範囲の行 {info['rows_in_range']}・足し引きが付いたレース {a.get('races')}・掛からなかった行 {a.get('skipped')}・"
          f"部品のエラー {a.get('errors')}・正式の結果が無いレース {info['no_official']}・"
          f"取消で除いた馬 {info['scratched']}・結果に行が無い馬 {info['no_result_row']}")
    for m in msgs:
        print(m)
    return {"tally": t, "months": msgs, "info": info}


def _excluded(info: dict) -> dict:
    return {k: info.get(k, 0) for k in ("no_official", "scratched", "no_result_row")}


def _excluded_md(info: dict) -> str:
    e = _excluded(info)
    return (f"- 除いた物(件数だけ): 正式の結果が無いレース {e['no_official']}・取消で除いた馬 {e['scratched']}・"
            f"結果に行が無い馬 {e['no_result_row']}\n")


def _write_report(out_dir: Path, name: str, obj: dict, md: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    (out_dir / f"{name}.md").write_text(md, encoding="utf-8", newline="\n")


def cmd_report(which: str, reg_path: Path, out_dir: Path, until: str | None, closed: bool, today: str,
               config_path: Path = CONFIG, gather_fn=gather, look_path: Path = LOOK183) -> dict:
    reg = load_reg(reg_path)
    check_until(reg, config_path, until)
    if which == "mid":
        if (out_dir / "forward_mid.json").exists():
            raise Stop("中間の読みはもうあります(forward_mid.json)。1 回だけです。")
        if not look_path.exists():
            raise Stop(f"地方の ◎ の複勝(phase183)の読み({look_path})がまだありません。その後に開きます。")
        recs, info = gather_fn(reg, until or yesterday(today), True)
        part, cut = cut_at_heads(recs, MID_HEADS)
        if cut is None:
            raise Stop(f"合計がまだ {len(recs)} 頭で 3,000 頭に届いていません。")
        m, lo, hi = block_ci(part, "z0")
        verdict = read_mid(lo, hi)
        obj = {"phase": 305, "kind": "mid", "from": reg["from"], "cut_date": cut, "heads": len(part),
               "races": len({x["race_id"] for x in part}), "blocks": n_blocks(part), "z0_mean_pt": round(m, 3),
               "ci95_pt": [round(lo, 3), round(hi, 3)], "n_boot": N_BOOT, "seed": SEED, "verdict": verdict,
               "excluded": _excluded(info), "written_at": datetime.now(JST).isoformat(timespec="seconds")}
        md = (f"# phase305 足し引きの前向きの読み(中間)\n\n"
              f"- 範囲: {reg['from']} 〜 {cut}(合計が初めて 3,000 頭に届いた開催日の終わりまで)\n"
              f"- 頭数 {obj['heads']}・レース {obj['races']}・ブロック(場 × 日){obj['blocks']}\n"
              f"- 足し引き前の見込みとの差(向きをそろえた平均): {m:+.2f} ポイント、95% の幅 {lo:+.2f} 〜 {hi:+.2f}"
              f"(ブロックの引き直し {N_BOOT} 回・seed {SEED})\n"
              f"- 読み: **{verdict}**(幅が丸ごと 0 以下なら外す、それ以外は続ける)\n"
              + _excluded_md(info) +
              f"- 確認ではない(同じ窓で選んだ量の前向きの読み)。id ごとの値と足し引き後の差は出さない。\n")
        _write_report(out_dir, "forward_mid", obj, md)
        print(md)
        return obj
    # final
    if (out_dir / "forward_final.json").exists():
        raise Stop("最後の読みはもうあります(forward_final.json)。1 回だけです。")
    if closed:
        if not until:
            raise Stop("--closed には --until(足し引きを止めた前の日)が要ります。")
        end = min(FINAL_DATE, until)
    elif today > FINAL_DATE:
        end = min(FINAL_DATE, until) if until else FINAL_DATE
    else:
        raise Stop(f"最後の読みは {FINAL_DATE} の後か、--closed --until <日>(足し引きを止めたとき)だけです。")
    recs, info = gather_fn(reg, end, True)
    if not recs:
        raise Stop("数える馬が 0 頭です。")
    m, lo, hi = block_ci(recs, "z0")
    verdict = read_final(lo, hi)
    obj = {"phase": 305, "kind": "final", "from": reg["from"], "until": end, "heads": len(recs),
           "races": len({x["race_id"] for x in recs}), "blocks": n_blocks(recs), "z0_mean_pt": round(m, 3),
           "ci95_pt": [round(lo, 3), round(hi, 3)], "n_boot": N_BOOT, "seed": SEED, "verdict": verdict,
           "z1_mean_pt": round(mean_pt(recs, "z1"), 3), "intervals": 1, "excluded": _excluded(info),
           "written_at": datetime.now(JST).isoformat(timespec="seconds")}
    lines = [f"# phase305 足し引きの前向きの読み(最後)\n",
             f"- 範囲: {reg['from']} 〜 {end}",
             f"- 頭数 {obj['heads']}・レース {obj['races']}・ブロック(場 × 日){obj['blocks']}",
             f"- 足し引き前の見込みとの差(向きをそろえた平均): {m:+.2f} ポイント、95% の幅 {lo:+.2f} 〜 {hi:+.2f}"
             f"(ブロックの引き直し {N_BOOT} 回・seed {SEED})",
             f"- 読み: **{verdict}**(幅が丸ごと 0 より上なら束は通る、それ以外は全部外す)"]
    if verdict == "束は通る":
        by = {}
        for g in ID_GROUPS:
            part = [x for x in recs if g in id_groups(x["ids"])]
            if part:
                mz = mean_pt(part, "z0")
                by[g] = {"heads": len(part), "z0_mean_pt": round(mz, 3), "z1_mean_pt": round(mean_pt(part, "z1"), 3),
                         "verdict": read_id(mz)}
        obj["by_id"] = by
        lines.append("- id ごと(初めて = N08・N09 を合わせて 1 つ。2 つ当たった馬はそれぞれに数える。平均が 0 以下の id は外す):")
        for g, v in by.items():
            lines.append(f"  - {g}: {v['heads']} 頭・前との差 {v['z0_mean_pt']:+.2f}・後との差(参考){v['z1_mean_pt']:+.2f}・**{v['verdict']}**")
    else:
        lines.append("- 束が通らないので id ごとは見ない(差を確認できない場合も外す)。")
    bands = {}
    for name, a, b in BANDS:
        part = [x for x in recs if a <= x["p0"] < b]
        bands[name] = {"heads": len(part), "z0_mean_pt": None if not part else round(mean_pt(part, "z0"), 3),
                       "z1_mean_pt": None if not part else round(mean_pt(part, "z1"), 3)}
    obj["bands"] = bands
    lines.append(f"- 参考: 束の足し引き後との差 {obj['z1_mean_pt']:+.2f} ポイント")
    lines.append("- 参考: 足し引き前の見込みの帯ごと(形の確かめ):")
    for name, v in bands.items():
        z0 = "—" if v["z0_mean_pt"] is None else f"{v['z0_mean_pt']:+.2f}"
        z1 = "—" if v["z1_mean_pt"] is None else f"{v['z1_mean_pt']:+.2f}"
        lines.append(f"  - {name}: {v['heads']} 頭・前との差 {z0}・後との差 {z1}")
    lines.append("- 出した区間の本数: 1(束の前との差だけ)")
    lines.append(_excluded_md(info).rstrip("\n"))
    lines.append("- 確認ではない(同じ窓で選んだ量の前向きの読み)。幅が 0 をまたぐときは「差を確認できない」。")
    md = "\n".join(lines) + "\n"
    _write_report(out_dir, "forward_final", obj, md)
    print(md)
    return obj


# ---- selftest(作り物のデータ。DB を使わない)------------------------------------------------------
def selftest() -> None:
    import random
    ok = []

    # ① 下げる側(s = −1)で来なかった馬の z0 が正
    rows = [{"race_id": "2026111750010101", "race_date": "2026-11-20", "status": "ok", "post_hoc": 0,
             "race": {"track_code": "50"},
             "horses": [{"horse_number": 1, "top3": 0.30}, {"horse_number": 2, "top3": 0.20}, {"horse_number": 3, "top3": 0.10}],
             "venue": {1: {"top3": 0.26, "ids": ["N01"], "b": -0.21}, 2: {"top3": 0.23, "ids": ["N01"], "b": 0.20},
                       3: {"top3": 0.09, "ids": ["N08"], "b": -0.16}}}]
    res = {"source": "official", "full": True, "cancelled": False, "finish": {1: 5, 2: 1, 3: None}, "scratched": {3}}
    recs, info = horse_records(rows, lambda r: res, "2026-11-18", "2026-11-30", True)
    r1 = next(x for x in recs if x["num"] == 1)
    assert r1["s"] == -1 and r1["y"] == 0 and z_values([r1], "z0")[0] > 0, "下げる側で来なかった馬の z0 が正でない"
    assert {x["num"] for x in recs} == {1, 2} and info["scratched"] == 1, "取消の馬を数えた"
    res2 = dict(res, scratched=set())
    recs2, _ = horse_records(rows, lambda r: res2, "2026-11-18", "2026-11-30", True)
    assert next(x for x in recs2 if x["num"] == 3)["y"] == 0, "競走中止が 3着内でない(0)にならない"
    recs3, _ = horse_records(rows, lambda r: res, "2026-11-18", "2026-11-30", False)
    assert all("y" not in x for x in recs3), "counts で 3着内を計算した"
    ok.append("① 符号(下げる側で来なかった馬の z0 は正)・取消を除く・競走中止は 0・counts は 3着内を作らない")

    # ② 3,000 頭に届いた開催日で切る
    def mk(d, n, code="50"):
        return [{"race_id": f"{d}{code}{i}", "date": d, "code": code, "num": i, "ids": ["N01"], "s": 1, "p0": 0.3, "p1": 0.32, "y": 0}
                for i in range(n)]
    recs = mk("2027-02-01", 1500) + mk("2027-02-02", 1499) + mk("2027-02-03", 10) + mk("2027-02-04", 7)
    part, cut = cut_at_heads(recs, MID_HEADS)
    assert cut == "2027-02-03" and len(part) == 3009 and not any(x["date"] == "2027-02-04" for x in part), "3,000 頭の切り方"
    _, none = cut_at_heads(recs[:2999], MID_HEADS)
    assert none is None, "届かないのに切った"
    ok.append("② 3,000 頭に届いた開催日は丸ごと入り、次の日は入らない")

    # ③ 読みの線
    assert read_mid(-2.0, 0.0) == "外す" and read_mid(-2.0, 0.01) == "続ける"
    assert read_final(0.01, 2.0) == "束は通る" and read_final(0.0, 2.0) == "全部外す" and read_final(-1.0, 2.0) == "全部外す"
    assert read_id(0.0) == "外す" and read_id(0.01) == "残す"
    ok.append("③ 読みの線(中間: 上端 0 以下で外す/最後: 下端 0 より上で束は通る/id: 平均 0 以下で外す)")

    # ④ 同じ seed で区間が同じ
    rnd = random.Random(1)
    recs = []
    for d in range(40):
        for i in range(30):
            p = rnd.uniform(0.05, 0.6)
            recs.append({"race_id": f"r{d}", "date": f"2027-01-{d % 28 + 1:02d}", "code": str(45 + d % 3), "num": i,
                         "ids": ["N04"], "s": rnd.choice([1, -1]), "p0": p, "p1": p, "y": int(rnd.random() < p)})
    a, b = block_ci(recs), block_ci(recs)
    assert a == b, "同じ seed で区間が違う"
    assert block_ci(recs, seed=SEED + 1)[1:] != a[1:], "seed が効いていない"
    ok.append("④ 同じ seed で区間が同じ")

    # ⑤ 部品のハッシュが登録と違えば counts・report が止まる
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        cfg = td / "cfg.json"
        cfg.write_text(json.dumps({"versions": [{"from": "2026-12-01", "rules": []}]}), encoding="utf-8")
        reg_path = td / "registration.json"
        register(reg_path, cfg, "2026-11-17")
        try:
            register(reg_path, cfg, "2026-11-17")
            raise AssertionError("登録を 2 回書けた")
        except Stop:
            pass
        for frm, msg in (("2026-11-17", "from が今日"), ("2099-01-01", "from が 2099")):
            c2 = td / "c2.json"
            c2.write_text(json.dumps({"versions": [{"from": frm}]}), encoding="utf-8")
            try:
                register(td / "r2.json", c2, "2026-11-17")
                raise AssertionError(f"{msg} で登録できた")
            except Stop:
                pass
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        reg["module_sha256"] = "0" * 64
        bad = td / "bad.json"
        bad.write_text(json.dumps(reg), encoding="utf-8")
        called = []

        def fake_gather(*_a):
            called.append(1)
            return [], {}
        for fn in (lambda: cmd_counts(bad, td, None, "2026-12-10", cfg, fake_gather),
                   lambda: cmd_report("mid", bad, td, None, False, "2026-12-10", cfg, fake_gather, td / "look.json"),
                   lambda: cmd_report("final", bad, td, "2026-12-05", True, "2026-12-10", cfg, fake_gather)):
            try:
                fn()
                raise AssertionError("部品のハッシュが違うのに止まらない")
            except Stop as e:
                assert "site_nar_venue.py" in str(e), "何が違うかを言っていない"
        assert not called, "止まる前に数えた"
        # 今の config の版が登録の版と違えば --until が要る
        cfg.write_text(json.dumps({"versions": [{"from": "2099-01-01", "rules": []}]}), encoding="utf-8")
        try:
            cmd_counts(reg_path, td, None, "2026-12-10", cfg, fake_gather)
            raise AssertionError("版が違うのに --until なしで数えた")
        except Stop:
            pass
        assert not called
        ok.append("⑤ 部品のハッシュが違えば counts・report は数える前に止まる(登録の 2 回目・from の断りも)")

        # ⑥ report の本体(中間・最後の通る側・通らない側・断り)を作り物で通す
        def rec(d, code, num, ids, s, p0, y):
            return {"race_id": f"{d}{code}", "date": d, "code": code, "num": num, "ids": ids, "s": s, "p0": p0,
                    "p1": p0 + 0.01 * s, "y": y}
        rnd = random.Random(2)
        days = [f"2027-01-{i:02d}" for i in range(1, 29)] + [f"2027-02-{i:02d}" for i in range(1, 29)]
        pos = []  # 束ははっきり正、N02 だけ平均が負、N08・N09 は「初めて」1 つに
        for k, d in enumerate(days):
            for i in range(60):
                code = ("45", "50", "51")[i % 3]
                ids = ["N04"] if i < 50 else (["N02"] if i < 54 else (["N08"] if i < 57 else ["N09", "N01"]))
                y = 0 if ids == ["N02"] else int(rnd.random() < 0.6)
                pos.append(rec(d, code, i, ids, 1, rnd.choice([0.10, 0.25, 0.50]), y))
        neg = [dict(x, y=int(rnd.random() < x["p0"])) for x in pos]  # 前の見込みどおりに来る = 差なし
        info0 = {"no_official": 1, "scratched": 2, "no_result_row": 0}
        look = td / "look.json"
        out1 = td / "o1"
        try:
            cmd_report("mid", reg_path, out1, "2027-03-01", False, "2027-03-02", cfg, lambda *_a: (pos, info0), look)
            raise AssertionError("phase183 の look の前に中間を開いた")
        except Stop:
            pass
        look.write_text("{}", encoding="utf-8")
        try:
            cmd_report("mid", reg_path, out1, "2027-03-01", False, "2027-03-02", cfg, lambda *_a: (pos[:2999], info0), look)
            raise AssertionError("3,000 頭未満で中間を開いた")
        except Stop:
            pass
        mid = cmd_report("mid", reg_path, out1, "2027-03-01", False, "2027-03-02", cfg, lambda *_a: (pos, info0), look)
        assert mid["heads"] >= MID_HEADS and mid["verdict"] == "続ける" and mid["excluded"]["scratched"] == 2
        assert (out1 / "forward_mid.json").exists() and (out1 / "forward_mid.md").exists()
        assert "N04" not in (out1 / "forward_mid.md").read_text(encoding="utf-8"), "中間に id ごとを出した"
        try:
            cmd_report("mid", reg_path, out1, "2027-03-01", False, "2027-03-02", cfg, lambda *_a: (pos, info0), look)
            raise AssertionError("中間を 2 回書けた")
        except Stop:
            pass
        try:
            cmd_report("final", reg_path, out1, "2027-03-01", False, "2027-03-02", cfg, lambda *_a: (pos, info0))
            raise AssertionError("--closed なしで 2027-11-30 より前に最後を開いた")
        except Stop:
            pass
        fin = cmd_report("final", reg_path, out1, "2027-03-01", True, "2027-03-02", cfg, lambda *_a: (pos, info0))
        assert fin["verdict"] == "束は通る", fin
        by = fin["by_id"]
        assert by["N02"]["verdict"] == "外す" and by["N04"]["verdict"] == "残す", by
        assert "N08" not in by and "N09" not in by and by["初めて"]["heads"] == 28 * 2 * 3 + 28 * 2 * 3, by
        assert by["N01"]["heads"] == 28 * 2 * 3, "2 つ当たった馬をそれぞれの id に数えていない"
        assert sum(v["heads"] for v in fin["bands"].values()) == fin["heads"]
        try:
            cmd_report("final", reg_path, out1, "2027-03-01", True, "2027-03-02", cfg, lambda *_a: (pos, info0))
            raise AssertionError("最後を 2 回書けた")
        except Stop:
            pass
        out2 = td / "o2"
        fin2 = cmd_report("final", reg_path, out2, "2027-03-01", True, "2027-03-02", cfg, lambda *_a: (neg, info0))
        assert fin2["verdict"] == "全部外す" and "by_id" not in fin2, fin2
    ok.append("⑥ report の本体: 中間(look の前・3,000 頭未満・2 回目は止まる)、最後の通る側(id ごと・初めて 1 つ・"
              "平均 0 以下の id は外す)と通らない側(id ごとを出さない)、--closed なしで期日前は止まる")
    for line in ok:
        print("通った:", line)
    print("selftest: 全部通った")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="phase305 足し引きの前向きの読み")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("register", "counts", "report", "selftest"):
        p = sub.add_parser(name)
        if name == "selftest":
            continue
        p.add_argument("--reg", type=Path, default=LOG_DIR / "registration.json", help="登録のパス(試し用)")
        p.add_argument("--out-dir", type=Path, default=LOG_DIR, help="出力の場所(試し用)")
        if name == "register":
            p.add_argument("--config", type=Path, default=CONFIG, help="config のパス(試し用)")
            p.add_argument("--today", help="今日の日付 YYYY-MM-DD(試し用)")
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
            print(f"登録した: {a.reg}(from {reg['from']}・config {reg['config_sha256'][:12]}・"
                  f"部品 {reg['module_sha256'][:12]}・道具 {reg['tool_sha256'][:12]}・HEAD {str(reg['git_head'])[:12]})")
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
