"""phase201 段 3b: 2024 年の 1 年分の対象・関節・数値・済んだ動画を消す段(設計 reports/phase201_stage3b_design.md 3・4 章)。

  uv run python scripts/paddock/stage3b.py targets    対象を reports/phase201_logs/targets_3b.json に(本体の環境。
                                                       手元の DB の race_id・日付・場・馬の ID・馬番だけ読む)
  uv run python scripts/paddock/stage3b.py mark       D の目印のファイル(ボリュームの番号)を作る(1 回)
  uv run python scripts/paddock/stage3b.py backlog    数値まで済んでいない動画の本数(取得を休むかの判断)
  uv run python scripts/paddock/stage3b.py prune      数値まで済んだ 2024 年の動画を消す(4 章の守り)
  <paddock の環境> scripts/paddock/stage3b.py pose    関節の推定(GPU の lock、日の順は対象の seed で混ぜる、時間帯を見る)
  <paddock の環境> scripts/paddock/stage3b.py feat    段 3a の 7 つ → features/3b.jsonl、3a2 の歩き方 → features/3b_gait.jsonl
  <paddock の環境> scripts/paddock/stage3b.py looks   見た目 → looks/3b.jsonl(spec の looks のときだけ。関節の済んだ動画に、
                                                       サムネイルなし。GPU の lock、時間帯を見る)

着順・オッズ・払戻・人気は読まない(読むのは repro3b.py run の 1 回だけ)。
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import random
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from paddock import guard  # noqa: E402

DATA = ROOT / "data" / "paddock"
SPEC = ROOT / "config" / "paddock_stage3b.json"
TARGETS = ROOT / "reports" / "phase201_logs" / "targets_3b.json"
FEAT = DATA / "features" / "3b.jsonl"
GAIT = DATA / "features" / "3b_gait.jsonl"
LOOKS = DATA / "looks" / "3b.jsonl"
PRUNE_LOG = DATA / "prune_3b.jsonl"
MARK = ".volume_id"
H5_GLOB = "{}_*fasterrcnn_resnet50_fpn_v2.h5"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def spec() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def load_targets(p: Path = TARGETS) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def by_date(clips: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for t in clips:
        out.setdefault(t["pid"][:8], []).append(f"{t['pid']}_{t['nn']}")
    return out


def day_order(days, seed: int | None) -> list[str]:
    """fetch.day_order と同じ(paddock の環境で fetch を読み込まないための写し)。"""
    out = sorted(days)
    if seed is not None:
        random.Random(seed).shuffle(out)
    return out


def read_rows(p: Path) -> dict[str, dict]:
    if not p.exists():
        return {}
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["clip"]] = r
    return out


def read_manifest(data: Path = DATA) -> dict[str, dict]:
    """取得の台帳(fetch.load_manifest と同じ中身)を clip の名前で。"""
    out = {}
    p = data / "manifest.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                out[f"{r['race_id']}_{r['horse_number']}"] = r
    return out


# ---- 対象(本体の環境) ----

def build_targets(db: Path, period: list[str], seed: int) -> dict:
    """期間の平地の出馬表の全頭。読むのは race_id・日付・場・馬の ID・馬番だけ。"""
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = c.execute(
            "SELECT r.race_id, r.date, r.track_code, e.horse_id, e.horse_number FROM entries e JOIN races r USING(race_id) "
            "WHERE r.date BETWEEN ? AND ? AND r.surface IN ('芝', 'ダート') ORDER BY r.date, r.race_id, e.horse_number",
            period).fetchall()
    finally:
        c.close()
    clips = [{"pid": d.replace("-", "") + tc + rid[-2:], "nn": f"{int(n):02d}", "horse_id": hid}
             for rid, d, tc, hid, n in rows if n is not None and hid is not None]
    return {"period": period, "db": db.name, "surface": ["芝", "ダート"], "order_seed": seed, "clips": clips}


def cmd_targets(_args) -> int:
    from keiba_ai.sources import central_db

    s = spec()
    db = central_db("research", until=s["period"][1]).path
    t = build_targets(db, s["period"], s["order_seed"])
    TARGETS.parent.mkdir(parents=True, exist_ok=True)
    TARGETS.write_text(json.dumps(t, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")  # 約 4.6 万本なので詰めて書く
    print(f"{len({c['pid'] for c in t['clips']})} レース・{len(t['clips'])} 本 → {TARGETS.relative_to(ROOT)}")
    return 0


# ---- D の目印(USB が外れて別のドライブが D: になったときに消さない) ----

def volume_serial(root: str) -> int | None:
    try:
        k = ctypes.windll.kernel32
    except AttributeError:
        return None
    serial = ctypes.c_ulong(0)
    ok = k.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, ctypes.byref(serial), None, None, None, 0)
    return int(serial.value) if ok else None


def cmd_mark(_args) -> int:
    bulk = Path(guard.ops()["bulk_dir"])
    serial = volume_serial(bulk.anchor)
    if serial is None or not bulk.exists():
        raise SystemExit(f"{bulk} が無いかボリュームの番号が読めない")
    p = bulk / MARK
    if p.exists() and p.read_text(encoding="utf-8").strip() != str(serial):
        raise SystemExit(f"{p} の番号が今のボリュームと違う(別のドライブ?)。確かめてから手で直す")
    p.write_text(str(serial), encoding="utf-8")
    print(json.dumps({"mark": str(p), "serial": serial}, ensure_ascii=False))
    return 0


def marker_ok(bulk: Path, serial_fn=volume_serial) -> str | None:
    """消してよいドライブか。だめなら理由。"""
    p = bulk / MARK
    if not p.exists():
        return f"{p} が無い(stage3b.py mark を先に)"
    cur = serial_fn(bulk.anchor)
    if cur is None or p.read_text(encoding="utf-8").strip() != str(cur):
        return "D の目印のボリュームの番号が今と違う(別のドライブの恐れ)"
    return None


# ---- 済んだ動画を消す ----

def prune_plan(clips: list[dict], manifest: dict, feat: dict, gait: dict, raw_of, pose_of, bulk: Path, rule: dict,
               looks: dict | None = None) -> tuple[list[tuple[str, Path, dict]], dict]:
    """消してよい動画の一覧と、質の点検の結果。消すのは 2024 年の日の D の動画で、台帳が ok、関節・段 3a の数値・
    3a2 の歩き方(見た目を使うならその行も)がそろった物だけ。"""
    ok = [c for c in (f"{t['pid']}_{t['nn']}" for t in clips) if manifest.get(c, {}).get("status") == "ok"]
    done = [c for c in ok if c in feat and c in gait and (looks is None or c in looks)]
    cad = sum("cadence" in feat[c] for c in done) / len(done) if done else 0.0
    gok = sum("fail" not in gait[c] for c in done) / len(done) if done else 0.0
    q = {"ok": len(ok), "processed": len(done), "cadence_rate": round(cad, 3), "gait_rate": round(gok, 3)}
    q["gate"] = len(done) >= rule["min_processed"] and cad >= rule["min_rate"] and gok >= rule["min_rate"]
    if not q["gate"]:
        return [], q
    raw_root = (bulk / "raw").resolve()
    out = []
    for c in done:
        d = c[:8]
        if not d.startswith(rule["year"]):
            continue
        mp4 = raw_of(d) / f"{c}.mp4"
        if not mp4.exists() or mp4.resolve().parent.parent != raw_root:
            continue
        if not any(pose_of(d).glob(H5_GLOB.format(c))):
            continue
        out.append((c, mp4, manifest[c]))
    return out, q


def cmd_prune(_args) -> int:
    ops = guard.ops()
    bulk = Path(ops["bulk_dir"])
    why = marker_ok(bulk)
    if why:
        print(f"消さない: {why}", flush=True)
        return 0
    s = spec()
    rule = {**s["prune"], "year": s["period"][0][:4]}
    looks = read_rows(LOOKS) if s.get("looks") else None
    plan, q = prune_plan(load_targets()["clips"], read_manifest(), read_rows(FEAT), read_rows(GAIT),
                         lambda d: guard.day_dir("raw", d, ops), lambda d: guard.day_dir("pose", d, ops), bulk, rule, looks)
    if not q["gate"]:
        print(json.dumps({"prune": "質の点検の前なので消さない", **q}, ensure_ascii=False), flush=True)
        return 0
    removed, mismatch, freed = 0, 0, 0
    PRUNE_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(PRUNE_LOG, "a", encoding="utf-8") as fh:
        for c, mp4, m in plan:
            size, sha = mp4.stat().st_size, sha256(mp4)
            if sha != m.get("sha256"):
                mismatch += 1  # 台帳と中身が違う物は消さない
                continue
            mp4.unlink()
            removed += 1
            freed += size
            fh.write(json.dumps({"clip": c, "bytes": size, "sha256": sha, "at": datetime.now().isoformat(timespec="seconds")},
                                ensure_ascii=False) + "\n")
    print(json.dumps({"prune": removed, "sha_mismatch": mismatch, "freed_gb": round(freed / 1024**3, 2), **q},
                     ensure_ascii=False), flush=True)
    return 0


def backlog_count(clips: list[dict], feat: dict, gait: dict, raw_of, looks: dict | None = None) -> int:
    """D に動画があるのに、数値(見た目を使うならその行も)が済んでいない本数。"""
    n = 0
    for d, stems in by_date(clips).items():
        raw = raw_of(d)
        n += sum(1 for s in stems if (s not in feat or s not in gait or (looks is not None and s not in looks))
                 and (raw / f"{s}.mp4").exists())
    return n


def cmd_backlog(_args) -> int:
    ops = guard.ops()
    looks = read_rows(LOOKS) if spec().get("looks") else None
    print(backlog_count(load_targets()["clips"], read_rows(FEAT), read_rows(GAIT), lambda d: guard.day_dir("raw", d, ops),
                        looks))
    return 0


# ---- 関節と数値(paddock の環境) ----

def cmd_pose(_args) -> int:
    import time

    import deeplabcut
    from paddock import features as F

    ops = guard.ops()
    guard.lower_priority()
    t = load_targets()
    groups = by_date(t["clips"])
    jobs = []
    for d in day_order(groups, t.get("order_seed")):
        raw, out = guard.day_dir("raw", d, ops), guard.day_dir("pose", d, ops)
        jobs += [(raw / f"{s}.mp4", out) for s in groups[d]
                 if (raw / f"{s}.mp4").exists() and not any(out.glob(H5_GLOB.format(s)))]
    if not jobs:
        print("関節の位置を出す動画は無い", flush=True)
        return 0
    t0, done = time.monotonic(), 0
    try:
        with guard.gpu_lock():
            pose_ckpt, det_ckpt = F.checkpoints()
            for out in dict.fromkeys(o for _, o in jobs):
                todo = [f for f, o in jobs if o == out]
                out.mkdir(parents=True, exist_ok=True)
                for i in range(0, len(todo), 20):
                    guard.check(ops)  # 夜だけ(時間帯を見る)・STOP・空き・確約
                    chunk = todo[i:i + 20]
                    deeplabcut.video_inference_superanimal(
                        [str(f) for f in chunk], "superanimal_quadruped", model_name="hrnet_w32",
                        detector_name="fasterrcnn_resnet50_fpn_v2", dest_folder=str(out), max_individuals=3,
                        customized_pose_checkpoint=str(pose_ckpt), customized_detector_checkpoint=str(det_ckpt),
                        batch_size=16, detector_batch_size=8, create_labeled_video=False, plot_bboxes=False)
                    done += len(chunk)
                    print(f"{done}/{len(jobs)} {time.monotonic() - t0:.0f}s 確約の残り {guard.commit_free_gb():.1f}GB", flush=True)
    except guard.Stop as e:
        print(f"止めた: {e}({done}/{len(jobs)} 本済み)", flush=True)
    return 0


def cmd_feat(_args) -> int:
    from paddock import features as F
    from paddock import gait as G

    ops = guard.ops()
    guard.lower_priority()
    gcfg = G.gait_cfg()
    fsha, gsha = sha256(Path(F.__file__)), G.code_sha()
    have_f, have_g = set(read_rows(FEAT)), set(read_rows(GAIT))
    FEAT.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    try:
        with open(FEAT, "a", encoding="utf-8") as ff, open(GAIT, "a", encoding="utf-8") as fg:
            for d, stems in sorted(by_date(load_targets()["clips"]).items()):
                raw, pose = guard.day_dir("raw", d, ops), guard.day_dir("pose", d, ops)
                for s in stems:
                    need_f, need_g = s not in have_f, s not in have_g
                    if not (need_f or need_g):
                        continue
                    h5 = next(pose.glob(H5_GLOB.format(s)), None)
                    mp4 = raw / f"{s}.mp4"
                    if h5 is None or not mp4.exists():
                        continue  # 関節がまだ(動画は数値の前には消さない)
                    if n % 200 == 0:
                        guard.check(ops, window=False)  # 手元の計算なので時間帯は見ない
                    fps, dur = F._fps_dur(mp4)
                    if need_f:
                        ff.write(json.dumps({"clip": s, "code": fsha, "dur_s": round(dur, 2), "short": dur < 5,
                                             **F.clip_features(h5, fps)}, ensure_ascii=False) + "\n")
                    if need_g:
                        r = G.load_run(h5, fps)
                        row = {"clip": s, "code": gsha}
                        if "fail" in r:
                            row.update(fail=r["fail"], run_s=r.get("run_s"))
                        else:
                            row.update(fps=round(fps, 2), run_s=r["run_s"], **G.gait_values(r["seg"], fps, r["cad"], r["pts"], gcfg))
                        fg.write(json.dumps(row, ensure_ascii=False) + "\n")
                    ff.flush()
                    fg.flush()
                    n += 1
    except guard.Stop as e:
        print(f"止めた: {e}", flush=True)
    print(json.dumps({"added": n}, ensure_ascii=False), flush=True)
    return 0


def looks_jobs(groups: dict[str, list[str]], order: list[str], raw_of, pose_of, done: set) -> list[tuple[Path, Path, str]]:
    """見た目を出す動画: 動画と関節の h5 があり、まだ行が無い物(関節がまだの物に「関節の続きが無い」と書かない)。"""
    jobs = []
    for d in order:
        raw, pose = raw_of(d), pose_of(d)
        jobs += [(raw / f"{s}.mp4", pose, d) for s in groups[d]
                 if s not in done and (raw / f"{s}.mp4").exists() and any(pose.glob(H5_GLOB.format(s)))]
    return jobs


def cmd_looks(_args) -> int:
    import time

    import torch
    from paddock import looks as L

    if not spec().get("looks"):
        print("見た目は使わない(spec の looks が false)", flush=True)
        return 0
    ops = guard.ops()
    guard.lower_priority()
    t = load_targets()
    groups = by_date(t["clips"])
    jobs = looks_jobs(groups, day_order(groups, t.get("order_seed")), lambda d: guard.day_dir("raw", d, ops),
                      lambda d: guard.day_dir("pose", d, ops), set(read_rows(LOOKS)))
    if not jobs:
        print("見た目を出す動画は無い", flush=True)
        return 0
    sha, device = sha256(Path(L.__file__)), ("cuda" if torch.cuda.is_available() else "cpu")
    LOOKS.parent.mkdir(parents=True, exist_ok=True)
    t0, n, errors = time.monotonic(), 0, 0
    try:
        with guard.gpu_lock():
            model, cats = L._mask_model(device)
            for f, pose, _d in jobs:
                if n % 20 == 0:
                    guard.check(ops)  # 夜だけ(時間帯を見る)・STOP・空き・確約
                try:
                    row = L.clip_row(f, pose, model, cats, device, None, sha)
                except Exception as e:  # 壊れた h5 など。行は書かず、次の晩にもう一度
                    errors += 1
                    print(f"{f.stem} 例外 {type(e).__name__}: {e}", flush=True)
                    if errors >= 10:
                        raise guard.Stop("見た目の例外が 10 本(今夜はやめる)") from e
                    continue
                with open(LOOKS, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                n += 1
                if n % 100 == 0:
                    print(f"見た目 {n}/{len(jobs)} {time.monotonic() - t0:.0f}s 確約の残り {guard.commit_free_gb():.1f}GB",
                          flush=True)
    except guard.Stop as e:
        print(f"止めた: {e}({n}/{len(jobs)} 本済み)", flush=True)
    print(json.dumps({"looks_added": n, "left": len(jobs) - n, "errors": errors}, ensure_ascii=False), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("targets", "mark", "backlog", "prune", "pose", "feat", "looks"):
        sub.add_parser(name)
    a = ap.parse_args(argv)
    return {"targets": cmd_targets, "mark": cmd_mark, "backlog": cmd_backlog, "prune": cmd_prune, "pose": cmd_pose,
            "feat": cmd_feat, "looks": cmd_looks}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
