"""phase150 地方 重・不良ダート × 抜けた馬(S3)の前向きの記録(H106、reports/phase150_k1_forward_design.md v2)。読み取りのみ・ネットワークなし。

使い方:
  python scripts/k1_forward.py register   登録(1 回)。翌日から。試しの期間(ANCHOR)の記録の sha と、読み込んだモジュールの sha256 を固定
  python scripts/k1_forward.py verify     固定の対象が今と同じか(主・副)
  python scripts/k1_forward.py counts     終わった月の発走前の記録を月ごとのファイルに固める(1 回ずつ)+ 件数だけ(着順・払戻・オッズの値は出さない)
  python scripts/k1_forward.py dry-counts --from D --to D   登録の前の試し(件数だけ、登録の期間に重ならない過去の日、ファイルは書かない)
  python scripts/k1_forward.py rebase     共有のコードが変わったとき: ANCHOR と最後の月を今のコードで作り直し、完全に一致すれば新しいハッシュで続ける
  python scripts/k1_forward.py look       確認(1 回)。終わりの日の後、かつ台帳に開始の行があるとき

- 発走前 = nar_shutuba の写しのうち発走の 35〜15 分前の最後の 1 枚(nar_v4_forward と同じ)。馬場・出走馬・騎手・オッズはその HTML から読む。
- S3 = 写しの単勝 < 1.5 かつ前走(keiba_nar.db の中のその日より前の直前の出走)が 1 着(同着なし)で 2 着と 3 馬身以上。ちょうど 1 頭のレースだけ。
- 候補 = S3 以外でハナの確率(hana.py)の上位 2 頭(同じ確率は馬番の小さい方)。見込み = M0 の勝率 → λ(config/h106_m0_calib.json)で 3着内。
- 終わり = 重・不良の候補が n_target 頭に達した月の末日(結果を見ない件数で決まる)。最長 max_months か月。
- 主 = 重・不良の候補の(3着内の実際 − 写しの見込み)の平均。副 = 良・稍重と差・確定オッズの見込み・S3 の 1 着・仮想の買い目(記述)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from datetime import date as _date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import nar_v4_forward as fw  # noqa: E402
import train_nar_market as tm  # noqa: E402
from keiba_ai import hana, nar  # noqa: E402
from keiba_ai import nar_model as nm  # noqa: E402
from keiba_ai import nar_v4 as v4  # noqa: E402
from keiba_ai.replay import margin_to_lengths  # noqa: E402

JST = fw.JST
LOG = ROOT / "reports" / "phase150_logs"
REG_PATH = ROOT / "reports" / "h106_registration.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase150 H106 look の開始の行"
CALIB_PATH = ROOT / "config" / "h106_m0_calib.json"
ANCHOR = ("2026-10-16", "2026-10-28")  # 登録の前の試しの期間(rebase の照合に使う。件数だけ)
SUB_MODULES = ("src/keiba_ai/user_bets.py",)  # 副(仮想の買い目)だけ。合わなければ副を出さない。rebase しない
FIXED_FILES = ("config/nar_v4_model.json", "config/hana_model.json", "config/h106_m0_calib.json", "uv.lock")
HEAVY, LIGHT = ("重", "不良"), ("良", "稍重")
INGEST_LAG_DAYS = 3
SPEC = {"odds_max": 1.5, "margin_min": 3.0, "k": 2, "window_minutes": (35, 15), "n_target": 600, "max_months": 18,
        "n_boot": 10_000, "seed": 0, "quantiles": (1, 2.5, 5, 10, 50, 90, 95, 97.5, 99), "bets": ("ワイド", "馬連"), "unit_yen": 100,
        "main": "重・不良の候補の(3着内の実際 − 写しの見込み)の平均。日のブロックのブートストラップ。仮説の向きは正(片側)",
        "reading": "重・不良に限ると言うのは heavy − light の差も正のときだけ。割安と言うのは確定オッズの見込みに対しても正のときだけ。"
                   "届かなければ「今回のデータからは差を確認できない」",
        "alpha": "未定(地方の α は 2027-04 のブロックで相談。look はその後、終わりの日の後に 1 回)"}


# ---- 部品(テストあり) ---------------------------------------------------------------------
def lengths(text: str | None) -> float | None:
    """着差の表記 → 馬身。「大差」など「大」で始まる表記は 10。"""
    t = (text or "").strip()
    return 10.0 if t.startswith("大") else margin_to_lengths(t)


def prev_big_win(conn, horse_id: str | None, day: str, margin_min: float = SPEC["margin_min"]) -> bool:
    """その日より前の直前の出走(着順あり)が 1 着(同着なし)で、2 着の着差 ≥ margin_min 馬身か。"""
    if not horse_id:
        return False
    row = conn.execute("SELECT e.race_id, e.finish_position FROM entries e JOIN races r USING(race_id) WHERE e.horse_id = ? AND r.date < ? "
                       "AND e.finish_position IS NOT NULL ORDER BY r.date DESC, e.race_id DESC LIMIT 1", (horse_id, day)).fetchone()
    if row is None or row[1] != 1:
        return False
    if conn.execute("SELECT count(*) FROM entries WHERE race_id = ? AND finish_position = 1", (row[0],)).fetchone()[0] != 1:
        return False
    mg = conn.execute("SELECT margin FROM entries WHERE race_id = ? AND finish_position = 2 ORDER BY horse_number LIMIT 1", (row[0],)).fetchone()
    return mg is not None and (lengths(mg[0]) or 0.0) >= margin_min


def s3_of(conn, runners: list[dict], day: str, odds_max: float = SPEC["odds_max"]) -> list[dict]:
    """写しの単勝 < odds_max かつ前走の大差勝ちの馬(0〜1 頭のはず。オッズの低い馬だけ前走を引く)。"""
    return [r for r in runners if r["odds"] is not None and r["odds"] < odds_max and prev_big_win(conn, r["horse_id"], day)]


def pick_candidates(probs: dict[int, float], runners: list[dict], s3_number: int, k: int = SPEC["k"]) -> list[int] | None:
    """S3 以外でハナの確率の上位 k 頭(同じ確率は馬番の小さい方)。確率の欠けた馬がいれば None。"""
    nums = [r["horse_number"] for r in runners if r["horse_number"] != s3_number]
    if any(n not in probs for n in nums) or len(nums) < k:
        return None
    return [n for n in sorted(nums, key=lambda n: (-probs[n], n))[:k]]


def group_of(cond: str | None) -> str | None:
    return "heavy" if cond in HEAVY else "light" if cond in LIGHT else None


def market_probs(runners: list[dict], rid: str, day: str, m0, knots, calib) -> tuple[dict[str, float], dict[str, float]] | None:
    """{horse_id: M0 の勝率}, {horse_id: 3着内の見込み}。オッズが欠けていれば None。"""
    row = fw.to_row({"rid": rid, "date": day, "runners": runners})
    q = v4.market_q(row)
    if q is None:
        return None
    p0 = m0.win_probabilities(tm.market_cols(np.log(q), knots))
    t3 = nm.top3_from_win(p0, calib)
    return dict(zip(row.keys, map(float, p0))), dict(zip(row.keys, map(float, t3)))


def paper_bets(s3_number: int, cands: list[int], unit: int = SPEC["unit_yen"]) -> dict[str, list[dict]]:
    """仮想の買い目(user_bets の記録の形): ワイド・馬連は軸 S3・相手 候補の流し、複勝は候補ごと。"""
    out = {bt: [{"bet_type": bt, "method": "流し", "axis": [s3_number], "nums": list(cands), "unit_yen": unit, "total_yen": unit * len(cands)}]
           for bt in SPEC["bets"]}
    out["複勝"] = [{"bet_type": "複勝", "method": "通常", "nums": [n], "unit_yen": unit, "total_yen": unit} for n in cands]
    return out


def month_periods(start: str, end: str) -> list[tuple[str, tuple[str, str]]]:
    """[start, end] を月ごとに区切る([("YYYY-MM", (始め, 終わり))])。"""
    out, d, last = [], _date.fromisoformat(start), _date.fromisoformat(end)
    while d <= last:
        nxt = fw.add_months(d.replace(day=1), 1)
        hi = min(nxt - timedelta(days=1), last)
        out.append((d.strftime("%Y-%m"), (d.isoformat(), hi.isoformat())))
        d = nxt
    return out


def dumps_records(recs: list[dict]) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in recs).encode("utf-8")


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---- 発走前の写しからの記録 -------------------------------------------------------------------
def snapshot_race(conn, rid: str, post_time: str) -> tuple[dict | None, str | None]:
    """写しから {fetched_at, sha, race, runners, horses}。horses は hana に渡す形(走る馬だけ、騎手つき)。"""
    row = fw.snapshot_for(conn, rid, post_time, SPEC["window_minutes"])
    if row is None:
        return None, "no_snapshot_in_window"
    html = fw._html(row[2])
    runners, why = fw.runners_from_html(html, rid)
    if why:
        return None, why
    try:
        parsed = nar.parse_nar_shutuba(html, rid)
    except Exception as exc:  # noqa: BLE001
        return None, f"parse_fail:{type(exc).__name__}"
    jockey = {int(e["horse_number"]): e.get("jockey_id") for e in parsed["entries"] if e.get("horse_number")}
    horses = [{"horse_number": r["horse_number"], "horse_id": r["horse_id"], "jockey_id": jockey.get(r["horse_number"])} for r in runners]
    return {"fetched_at": row[0], "sha": row[1], "race": parsed["race"], "runners": runners, "horses": horses}, None


def collect(conn, period: tuple[str, str], cfg: dict, models: tuple) -> tuple[list[dict], dict]:
    """期間のレースごとに対象の記録(発走前の情報だけ)と、除外・対象外の理由。レースは races と nar_predictions の和(結果の取り込み前でも記録できる)。"""
    m0, knots, calib = models
    pts = {rid: v for rid, v in fw.post_times(conn, period).items() if rid[4:6] != nm.BANEI}
    races = {rid: d for rid, d in conn.execute("SELECT race_id, date FROM races WHERE date BETWEEN ? AND ? AND substr(race_id,5,2) <> ?",
                                               (*period, nm.BANEI))}
    races.update({rid: d for rid, (d, _pt) in pts.items() if rid not in races})
    recs, reasons, pending = [], {}, {}
    for rid, d in sorted(races.items(), key=lambda x: (x[1], x[0])):
        if rid not in pts:
            reasons[rid] = "no_post_time"
            continue
        snap, why = snapshot_race(conn, rid, pts[rid][1])
        if why:
            reasons[rid] = why
            continue
        if snap["race"].get("surface") != "ダート":
            reasons[rid] = "not_dirt"
            continue
        group = group_of(snap["race"].get("track_condition"))
        if group is None:
            reasons[rid] = "no_condition"
            continue
        s3 = s3_of(conn, snap["runners"], d)
        if len(s3) != 1:
            reasons[rid] = "not_target" if not s3 else "s3_multi"
            continue
        pending.setdefault(d, {})[rid] = (snap, s3[0], group)
    for d, todo in pending.items():
        hp = hana.day_probs(conn, {rid: {"horses": s["horses"], "dist": s["race"].get("distance_m")} for rid, (s, _x, _g) in todo.items()},
                            d, True, cfg)
        for rid, (snap, s3, group) in todo.items():
            cands = pick_candidates(hp.get(rid, {}), snap["runners"], s3["horse_number"])
            if cands is None:
                reasons[rid] = "no_hana"
                continue
            mk = market_probs(snap["runners"], rid, d, m0, knots, calib)
            if mk is None:
                reasons[rid] = "odds_missing"
                continue
            win, t3 = mk
            hid = {r["horse_number"]: r["horse_id"] for r in snap["runners"]}
            recs.append({"rid": rid, "date": d, "post_time": pts[rid][1], "fetched_at": snap["fetched_at"], "sha": snap["sha"],
                         "group": group, "cond": snap["race"].get("track_condition"), "runners": len(snap["runners"]),
                         "s3": {"number": s3["horse_number"], "horse_id": s3["horse_id"], "p_win": win[s3["horse_id"]]},
                         "cands": [{"number": n, "horse_id": hid[n], "hana": hp[rid][n], "p_top3": t3[hid[n]]} for n in cands]})
    recs.sort(key=lambda r: (r["date"], r["rid"]))
    return recs, reasons


def tally(recs: list[dict], reasons: dict) -> dict:
    """件数だけ(着順・払戻・オッズの値は含めない)。"""
    return {"heavy_races": sum(r["group"] == "heavy" for r in recs), "light_races": sum(r["group"] == "light" for r in recs),
            "heavy_cands": sum(len(r["cands"]) for r in recs if r["group"] == "heavy"),
            "light_cands": sum(len(r["cands"]) for r in recs if r["group"] == "light"),
            "reasons": {w: sum(1 for x in reasons.values() if x == w) for w in sorted(set(reasons.values()))}}


# ---- 結果(look だけ) --------------------------------------------------------------------------
def outcomes(conn, rid: str) -> tuple[dict[str, int | None], set[int]]:
    """{horse_id: 着順}, 取消・除外の馬番(着順なし・単勝オッズなし)。"""
    fin, scr = {}, set()
    for hid, num, pos, odds in conn.execute("SELECT horse_id, horse_number, finish_position, win_odds FROM entries WHERE race_id = ?", (rid,)):
        fin[hid] = pos
        if pos is None and odds is None and num is not None:
            scr.add(int(num))
    return fin, scr


def final_top3(conn, rec: dict, models: tuple) -> dict[str, float] | None:
    """確定の単勝 → M0 → 3着内の見込み(副)。確定の単勝のある馬が 3 頭未満なら None。"""
    runners = [{"horse_id": h, "horse_number": n, "odds": o} for h, n, o in
               conn.execute("SELECT horse_id, horse_number, win_odds FROM entries WHERE race_id = ? AND win_odds IS NOT NULL", (rec["rid"],))]
    if len(runners) < 3:
        return None
    mk = market_probs(runners, rec["rid"], rec["date"], *models)
    return None if mk is None else mk[1]


def score(recs: list[dict], conn, models: tuple | None = None) -> tuple[list[dict], list[dict], dict]:
    """候補ごとの (group, date, y, e) を写しの見込み・確定の見込みの 2 通りで。S3 が取消ならレースごと外す。候補の取消はその馬だけ外す。"""
    rows, rows_final, status = [], [], {}

    def bump(k):
        status[k] = status.get(k, 0) + 1

    for r in recs:
        fin, scr = outcomes(conn, r["rid"])
        if not fin or all(v is None for v in fin.values()):
            bump("pending")
            continue
        if r["s3"]["number"] in scr:
            bump("s3_scratched")
            continue
        r["_fin"], r["_scr"] = fin, scr
        ef = final_top3(conn, r, models) if models else None
        if models and ef is None:
            bump("final_odds_missing")
        for c in r["cands"]:
            if c["number"] in scr:
                bump("cand_scratched")
                continue
            pos = fin.get(c["horse_id"])
            y = 1.0 if pos is not None and pos <= 3 else 0.0
            rows.append({"group": r["group"], "date": r["date"], "y": y, "e": c["p_top3"]})
            if ef is not None and c["horse_id"] in ef:
                rows_final.append({"group": r["group"], "date": r["date"], "y": y, "e": ef[c["horse_id"]]})
    return rows, rows_final, status


def boot_stats(rows: list[dict], n_boot: int, seed: int, qs=SPEC["quantiles"]) -> dict:
    """重・不良・良・稍重の (y − e) の平均(pt)と、その差。日のブロックのブートストラップ(同じ重みで両方)。p = ブートストラップの平均 ≤ 0 の割合(片側)。"""
    days = sorted({r["date"] for r in rows})
    pos = {d: i for i, d in enumerate(days)}
    s, c = {g: np.zeros(len(days)) for g in ("heavy", "light")}, {g: np.zeros(len(days)) for g in ("heavy", "light")}
    for r in rows:
        s[r["group"]][pos[r["date"]]] += r["y"] - r["e"]
        c[r["group"]][pos[r["date"]]] += 1
    w = np.random.default_rng(seed).multinomial(len(days), np.full(len(days), 1 / len(days)), size=n_boot).astype(float) if days else None

    def summ(point, bs, n):
        bs = 100 * bs[np.isfinite(bs)]
        return {"n": n, "mean_pt": 100 * point, "p_le0": float(np.mean(bs <= 0)), "q_pt": {str(q): float(np.percentile(bs, q)) for q in qs}}

    out, boot = {}, {}
    with np.errstate(invalid="ignore", divide="ignore"):
        for g in ("heavy", "light"):
            n = int(c[g].sum())
            if n:
                boot[g] = (w @ s[g]) / (w @ c[g])
                out[g] = summ(s[g].sum() / n, boot[g], n)
            else:
                out[g] = {"n": 0}
        if "heavy" in boot and "light" in boot:
            out["heavy_minus_light"] = summ(s["heavy"].sum() / c["heavy"].sum() - s["light"].sum() / c["light"].sum(),
                                            boot["heavy"] - boot["light"], None)
    return out


def secondary(recs: list[dict], conn) -> dict:
    """S3 の 1 着の超過と、仮想の買い目の回収率(score の後。取消は返還、未確定は件数だけ)。"""
    from keiba_ai import user_bets as ub

    out = {}
    for g in ("heavy", "light"):
        rs = [r for r in recs if r["group"] == g and "_fin" in r]
        win = [(1.0 if r["_fin"].get(r["s3"]["horse_id"]) == 1 else 0.0) - r["s3"]["p_win"] for r in rs]
        bets = {}
        for bt in (*SPEC["bets"], "複勝"):
            cost = pay = unsettled = hits = 0
            for r in rs:
                pays = payouts_of(conn, r["rid"])
                for b in paper_bets(r["s3"]["number"], [c["number"] for c in r["cands"]])[bt]:
                    st = ub.settle(b, pays, r["_scr"])
                    if not st["settled"]:
                        unsettled += 1
                        continue
                    cost, pay, hits = cost + st["cost"], pay + st["payout_yen"], hits + bool(st["hit"])
            bets[bt] = {"tickets_unsettled": unsettled, "hit_tickets": hits, "cost": cost, "payout": pay, "roi": pay / cost if cost else None}
        out[g] = {"races": len(rs), "s3_win_excess_pt": 100 * float(np.mean(win)) if win else None, "paper": bets}
    return out


def payouts_of(conn, rid: str) -> list[tuple[str, str, int]]:
    return [(bt, comb, yen) for bt, comb, yen in conn.execute("SELECT bet_type, combination, payout_yen FROM payouts WHERE race_id = ?", (rid,))]


# ---- 固定・照合 --------------------------------------------------------------------------------
def pins() -> dict[str, str]:
    """今読み込まれている keiba_ai・scripts の全ファイルの sha256(副の modules を除く)。lazy な import を拾うため、試しの実行の後に呼ぶ。"""
    out = {}
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if not f:
            continue
        try:
            rel = Path(f).resolve().relative_to(ROOT).as_posix()
        except ValueError:
            continue
        if rel.endswith(".py") and rel.startswith(("src/keiba_ai/", "scripts/")) and rel not in SUB_MODULES:
            out[rel] = fw.sha(ROOT / rel)
    return dict(sorted(out.items()))


def _rebases() -> list[Path]:
    return sorted(REG_PATH.parent.glob("h106_rebase_*.json"), key=lambda p: int(p.stem.rsplit("_", 1)[1]))


def current_pins() -> dict:
    """登録か、最後の rebase の固定(modules・fixed_files・python)。副の modules は登録のまま。"""
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    rb = _rebases()
    cur = json.loads(rb[-1].read_text(encoding="utf-8")) if rb else reg
    return {"modules": cur["modules"], "fixed_files": cur["fixed_files"], "python": cur["python"], "sub_modules": reg["sub_modules"]}


def verify() -> tuple[list[str], list[str]]:
    """(主の食い違い, 副の食い違い)。主が空でなければ counts・look は止める(rebase で続けられるかを確かめる)。"""
    p = current_pins()
    main = [m for m, h in p["modules"].items() if fw.sha(ROOT / m) != h] + [f for f, h in p["fixed_files"].items() if fw.sha(ROOT / f) != h]
    if platform.python_version() != p["python"]:
        main.append(f"python {platform.python_version()} != {p['python']}")
    sub = [m for m, h in p["sub_modules"].items() if fw.sha(ROOT / m) != h]
    return main, sub


def _models() -> tuple:
    art = json.loads(fw.MODEL_PATH.read_text(encoding="utf-8"))
    m0, _mv4, knots, _g = fw.load_models(art)
    return m0, knots, json.loads(CALIB_PATH.read_text(encoding="utf-8"))["calib"]


def _record(conn, period) -> tuple[list[dict], dict, str]:
    recs, reasons = collect(conn, period, hana.load_config(), _models())
    return recs, reasons, sha_bytes(dumps_records(recs))


def register(now=lambda: datetime.now(JST)) -> dict:
    if REG_PATH.exists():
        raise SystemExit(f"{REG_PATH.name} があるので止める(登録は 1 回)")
    if not CALIB_PATH.exists():
        raise SystemExit(f"{CALIB_PATH.name} が無い(h106_fit_m0_calib.py を先に)")
    conn = fw._conn()
    recs, reasons, anchor_sha = _record(conn, ANCHOR)
    conn.close()
    mods = pins()
    d = fw.dirty(list(mods) + list(SUB_MODULES) + list(FIXED_FILES))
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    start = now().date() + timedelta(days=1)
    reg = {"note": "phase150 H106 の前向きの記録の登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
           "registered_at": now().isoformat(timespec="seconds"), "head": fw.head(), "python": platform.python_version(),
           "modules": mods, "sub_modules": {m: fw.sha(ROOT / m) for m in SUB_MODULES}, "fixed_files": {f: fw.sha(ROOT / f) for f in FIXED_FILES},
           "anchor": {"period": list(ANCHOR), "sha": anchor_sha, **tally(recs, reasons)},
           "spec": {**SPEC, "start": start.isoformat(), "max_end": (fw.add_months(start, SPEC["max_months"]) - timedelta(days=1)).isoformat()}}
    REG_PATH.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def _load() -> dict:
    if not REG_PATH.exists():
        raise SystemExit("登録が無い(register を先に)")
    main, _sub = verify()
    if main:
        raise SystemExit(f"固定の対象が変わっている(止める。rebase で続けられるか確かめる): {main}")
    return json.loads(REG_PATH.read_text(encoding="utf-8"))


def _manifest() -> dict:
    p = LOG / "records_manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"months": {}, "end": None}


def _save_manifest(man: dict) -> None:
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / "records_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")


def _read_month(m: str, man: dict) -> list[dict]:
    b = (LOG / f"records_{m}.jsonl").read_bytes()
    if sha_bytes(b) != man["months"][m]["sha"]:
        raise SystemExit(f"records_{m}.jsonl の sha が manifest と違う(止める)")
    return [json.loads(x) for x in b.decode("utf-8").splitlines() if x.strip()]


def run_counts(dry: tuple[str, str] | None = None, now=lambda: datetime.now(JST)) -> dict:
    """終わった月を 1 回ずつ固めて、件数だけを出す。dry = 登録の前の試し(登録の期間に重ならない過去の日だけ。ファイルは書かない)。"""
    today = now().date()
    if dry:
        if dry[1] >= today.isoformat():
            raise SystemExit("試しは昨日までの日だけ")
        if REG_PATH.exists() and dry[1] >= json.loads(REG_PATH.read_text(encoding="utf-8"))["spec"]["start"]:
            raise SystemExit("試しの期間が登録の期間に重なる")
        conn = fw._conn()
        recs, reasons, sha = _record(conn, dry)
        conn.close()
        return {"period": list(dry), "dry": True, "records_sha": sha, **tally(recs, reasons), "note": "件数だけ(登録の前の試し)"}
    reg = _load()
    man = _manifest()
    conn = fw._conn()
    ingested = conn.execute("SELECT max(date) FROM races").fetchone()[0] or ""
    made = []
    for m in man["months"]:
        _read_month(m, man)  # 固めた月の sha を毎回確かめる
    cum = sum(v["heavy_cands"] for v in man["months"].values())
    for m, (lo, hi) in month_periods(reg["spec"]["start"], reg["spec"]["max_end"]):
        if man.get("end"):
            break
        if m in man["months"]:
            continue
        if (LOG / f"records_{m}.jsonl").exists():
            raise SystemExit(f"records_{m}.jsonl が manifest に無い(止める。手で確かめる)")
        if _date.fromisoformat(hi) + timedelta(days=INGEST_LAG_DAYS) > today or ingested < hi:
            break
        recs, reasons, sha = _record(conn, (lo, hi))
        LOG.mkdir(parents=True, exist_ok=True)
        (LOG / f"records_{m}.jsonl").write_bytes(dumps_records(recs))
        man["months"][m] = {"period": [lo, hi], "sha": sha, "made_at": now().isoformat(timespec="seconds"), "head": fw.head(), **tally(recs, reasons)}
        cum += man["months"][m]["heavy_cands"]
        if cum >= SPEC["n_target"] or hi == reg["spec"]["max_end"]:
            man["end"] = hi
        _save_manifest(man)
        made.append(m)
    conn.close()
    out = {"made_at": now().isoformat(timespec="seconds"), "recorded_now": made, "heavy_cands_total": cum, "n_target": SPEC["n_target"],
           "end": man.get("end"), "months": {m: {k: v[k] for k in ("sha", "heavy_races", "light_races", "heavy_cands", "light_cands", "reasons")}
                                             for m, v in man["months"].items()},
           "note": "件数だけ。着順・払戻・オッズの値は出していない"}
    LOG.mkdir(parents=True, exist_ok=True)
    (LOG / f"counts_{now():%Y%m%d}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def rebase(now=lambda: datetime.now(JST)) -> dict:
    """主の食い違いがあるとき: ANCHOR と最後に固めた月を今のコードで作り直し、sha が完全に一致すれば新しい固定を書く。結果は読まない。"""
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    main, _sub = verify()
    if not main:
        raise SystemExit("主の食い違いが無い")
    if fw.dirty([m for m in main if not m.startswith("python ")]):
        raise SystemExit("未コミットの変更がある")
    man = _manifest()
    conn = fw._conn()
    checks = {"anchor": (tuple(reg["anchor"]["period"]), reg["anchor"]["sha"])}
    if man["months"]:
        last = sorted(man["months"])[-1]
        checks[last] = (tuple(man["months"][last]["period"]), man["months"][last]["sha"])
    got = {k: _record(conn, period)[2] for k, (period, _sha) in checks.items()}
    conn.close()
    bad = [k for k, (_p, s) in checks.items() if got[k] != s]
    if bad:
        raise SystemExit(f"作り直した記録が一致しない: {bad}(止まったまま。設計の変更として扱う)")
    n = len(_rebases()) + 1
    out = {"rebased_at": now().isoformat(timespec="seconds"), "head": fw.head(), "python": platform.python_version(), "reason": main,
           "checked": {k: s for k, (_p, s) in checks.items()}, "modules": pins(), "fixed_files": {f: fw.sha(ROOT / f) for f in FIXED_FILES}}
    (REG_PATH.parent / f"h106_rebase_{n}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def run_look(now=lambda: datetime.now(JST)) -> dict:
    _load()
    man = _manifest()
    if not man.get("end") or now().date().isoformat() <= man["end"]:
        raise SystemExit(f"終わりの日の後だけ見る(終わり: {man.get('end')})")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に「{LEDGER_MARK}」が無い")
    outp = LOG / "look.json"
    if outp.exists():
        raise SystemExit(f"{outp.name} があるので止める(1 回)")
    _main, sub = verify()
    recs = [r for m in sorted(man["months"]) for r in _read_month(m, man)]
    models = _models()
    conn = fw._conn()
    rows, rows_final, status = score(recs, conn, models)
    sec = None if sub else secondary(recs, conn)
    conn.close()
    out = {"made_at": now().isoformat(timespec="seconds"), "head": fw.head(), "end": man["end"], "target_races": len(recs), "status": status,
           "main": boot_stats(rows, SPEC["n_boot"], SPEC["seed"]), "final_odds": boot_stats(rows_final, SPEC["n_boot"], SPEC["seed"]),
           "secondary": sec, "secondary_note": f"副の modules が変わったので出さない: {sub}" if sub else None, "reading": SPEC["reading"]}
    LOG.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("register", "verify", "counts", "dry-counts", "rebase", "look"))
    ap.add_argument("--from", dest="frm")
    ap.add_argument("--to")
    a = ap.parse_args(argv)
    if a.mode == "register":
        out = register()
    elif a.mode == "verify":
        main_bad, sub_bad = verify()
        out = {"main": main_bad, "sub": sub_bad}
    elif a.mode == "counts":
        out = run_counts()
    elif a.mode == "dry-counts":
        if not (a.frm and a.to):
            raise SystemExit("dry-counts は --from と --to が要る")
        out = run_counts(dry=(a.frm, a.to))
    elif a.mode == "rebase":
        out = rebase()
    else:
        out = run_look()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
