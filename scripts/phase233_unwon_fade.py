"""phase233 未勝利の人気薄の「来にくい」札の前向きの確かめ(設計 reports/phase233_unwon_fade_tag_design.md 1.2)。読むだけ・ネットワークなし。

使い方:
  uv run python scripts/phase233_unwon_fade.py config            境を作って config/unwon_fade.json に固定(1 回。phase231 の HS と三分位)
  uv run python scripts/phase233_unwon_fade.py sample --date D   その日の未勝利戦を確定の人気で判定して札の数だけ(件数だけ。記録は書かない)
  uv run python scripts/phase233_unwon_fade.py register          登録(1 回)。config と読み込むモジュールの sha256 を固定
  uv run python scripts/phase233_unwon_fade.py verify            固定の対象が今と同じか
  uv run python scripts/phase233_unwon_fade.py counts            発走前の記録の件数(月ごと、札あり・なし、欠け)。着順・払戻は読まない
  uv run python scripts/phase233_unwon_fade.py look              確かめ(1 回)。札の馬が 3,000 頭に届いた後、台帳に開始の行があるとき
  uv run python scripts/phase233_unwon_fade.py html              look.json から look.html

- 主: 発走前の記録(data/unwon_fade/、レースごとの最後の行)で、表示の人気が 8 番人気以下かつ 2024 年生まれ以前の馬のうち、
  札を出した馬(来ない 1 個以上)の複勝の回収率 − 札を出さなかった馬(来ない 0 個)の回収率。開催日のまとまりのブートストラップ 両側 95%。
- 読み方: 上限 < 0 → 残す。0 を含む → 今回のデータからは差を確認できない。下限 > 0 → 札を外す。
- 副(記述): DB から作り直した値との一致率(出走はレース日より前・坂路は前日 23:30 までに取れた行)、0B41 の T−10 の人気で切り直した版、
  3着内の率とオッズの見込み(M-a)とのずれ、来ないの数ごと、情報ごと、4〜7・1〜3 番人気、2025 年生まれ。副から判定しない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import h113_forward as h113  # noqa: E402  払戻・T−10・開催日のブートストラップ・固定の部品
import phase214_sale_price as s14  # noqa: E402
import site_unwon as su  # noqa: E402

JST = timezone(timedelta(hours=9))
LOG = ROOT / "reports" / "phase233_logs"
REG_PATH, COUNTS, LOOK, HTML, MANIFEST = LOG / "registration.json", LOG / "counts.json", LOG / "look.json", LOG / "look.html", LOG / "records_manifest.json"
P231_COUNTS = ROOT / "reports" / "phase231_logs" / "counts.json"
LEDGER = ROOT / "reports" / "oos_ledger.md"
LEDGER_MARK = "phase233 look の開始の行"
MODULES = ("scripts/site_unwon.py", "scripts/phase233_unwon_fade.py", "scripts/phase214_sale_price.py", "scripts/h014_training_explore.py",
           "scripts/training/jvdata.py", "scripts/h113_forward.py")
CONFIG_REL = "config/unwon_fade.json"
SPEC = {"start": "2026-11-08", "n_target": 3000, "deadline": "2027-12-31", "min_pop": 8, "max_birth_year": 2024,
        "max_missing_share": 0.05, "max_no_payout_share": 0.01, "n_boot": 10_000, "seed": 0, "unit_yen": 100, "t1_cutoff_time": "23:30:00",
        "main": "記録の行で表示の人気 8 以下・2024 年生まれ以前の、札あり(来ない ≥ 1)の複勝の回収率 − 札なし(来ない 0)の回収率。開催日のブロックのブートストラップ 両側 95%",
        "reading": {"keep": "差の 97.5% 点 < 0 → 残す(札を続け、買い方への組み込みを R4 の候補として設計)",
                    "unclear": "区間が 0 を含む → 今回のデータからは差を確認できない(札は 2027-10 の棚卸しまで続け、そこで決める。R4 の候補にしない)",
                    "drop": "差の 2.5% 点 > 0 → 札を外す(台帳に A4 の行)"},
        "count_rule": "札あり(主の対象)が n_target に届いた開催日まで。deadline までに届かなければ判断しない。延長なし・1 回"}


def now_jst() -> datetime:
    return datetime.now(JST)


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


# ---- config(境の固定、1 回) ------------------------------------------------------------------------
def make_config(now=now_jst) -> dict:
    if su.CONFIG.exists():
        raise SystemExit(f"{su.CONFIG} があるので止める(境は 1 回だけ固定。足すときは設計の変更として台帳に 1 行)")
    p231 = json.loads(P231_COUNTS.read_text(encoding="utf-8"))
    sales, meta = s14.load_hs()
    if meta["files_sha256"] != p231["sales"]["files_sha256"]:
        raise SystemExit(f"HS のファイルが phase231 のときと違う({meta['files_sha256'][:12]} != {p231['sales']['files_sha256'][:12]})。境を同じにできない")
    th_all = s14.crop_thresholds(sales)
    th = {str(y): [float(v) for v in th_all[y]] for y in sorted(th_all) if y <= SPEC["max_birth_year"]}
    edges = [float(v) for v in p231["training"]["t1_tertiles"]]
    cfg = {"phase": 233, "made_at": now().isoformat(timespec="seconds"), "head": h113.head(), "label": su.HEAD, "words": su.WORDS, "note": su.NOTE,
           "min_pop": SPEC["min_pop"],
           "sale": {"rule": "その日より前の最後の取引(HS)を、同じ生年の全取引(価格 > 0)の 20・40・60・80% 点で Q1〜Q5 に。Q1〜Q3(low・mid)が来ない。取引なし・外国産・境の無い生年は中立",
                    "files_sha256": meta["files_sha256"], "files": meta["files"], "rows": meta["rows"], "bad": list(su.SALE_BAD),
                    "max_birth_year": SPEC["max_birth_year"], "years": sorted(th), "years_left_out": [y for y in sorted(th_all) if y > SPEC["max_birth_year"]],
                    "add_rule": "2025 年生まれ以降は HS を更新して 50 件以上になった後に同じ作り方で 1 回作って足す(台帳に 1 行。足した日より後の表示から)",
                    "thresholds": th},
           "t1": {"rule": "直前週 D−7〜D−1 の坂路の最速 4F の z(同じ日・同じトレセンの中央値と MAD)。2/3 点より大きければ遅い(来ない)。記録が無ければ中立",
                  "edges": edges, "slow_if_above": edges[1], "source": "reports/phase231_logs/counts.json training.t1_tertiles(2020〜24 の未勝利の行の三分位)"},
           "first": {"rule": "中央の DB に、その日より前の from 以降の芝・ダートの出走(取消・競走除外・発走除外を除く)が無ければ初出走(来ない)",
                     "from": "2020-01-01", "surfaces": list(su.SURFACES), "not_started": list(su.NOT_STARTED)}}
    su.CONFIG.parent.mkdir(parents=True, exist_ok=True)
    su.CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return cfg


# ---- sample(件数だけ) ------------------------------------------------------------------------------
def run_sample(day: str) -> dict:
    """その日の中央の未勝利戦を、確定の人気を表示の人気の代わりにして判定し、札の数だけ数える(着順・払戻は読まない。記録は書かない)。"""
    cfg = su.load_config()
    nk = su.ro(su.NK_DB)
    races = h113.maiden_races(nk, day, day)
    pops: dict[str, dict[str, int | None]] = {}
    for rid in races:
        pops[rid] = {hid: (int(p) if p is not None else None) for hid, p in nk.execute("SELECT horse_id, popularity FROM entries WHERE race_id=?", (rid,)) if hid}
    nk.close()
    conns = su.open_conns()
    sales_by = su.sales_by_horse()[0]
    D = _date.fromisoformat(day)
    train = su.training_for(D)
    out = {"date": day, "races": len(races), "horses": 0, "pop_known": 0, "pop8": 0, "pop8_by": 0, "tagged": 0, "by_n_bad": {str(i): 0 for i in range(4)},
           "by_info": {k: 0 for k in su.KEYS}, "sale": {}, "t1": {}, "per_race": {}}
    try:
        for rid in sorted(races):
            hids = [h for h in races[rid]["runners"].values() if h]
            started = su.prior_starts(hids, day, conns, cfg["first"]["from"])
            origins = su.horse_origins(hids, conns)
            tagged = []
            for num, hid in sorted(races[rid]["runners"].items()):
                if not hid:
                    continue
                pop = pops.get(rid, {}).get(hid)
                sale = su.sale_tier(hid, day, origins.get(hid), sales_by, cfg["sale"]["thresholds"])
                band = su.t1_band(su.t1_of(train.get(hid, []), D), cfg["t1"]["edges"])
                j = su.judge(sale, hid not in started, band, pop, int(cfg["min_pop"]))
                by = su.birth_year(hid)
                out["horses"] += 1
                out["pop_known"] += pop is not None
                out["sale"][sale] = out["sale"].get(sale, 0) + 1
                out["t1"][band] = out["t1"].get(band, 0) + 1
                if pop is not None and pop >= int(cfg["min_pop"]):
                    out["pop8"] += 1
                    if by is not None and by <= SPEC["max_birth_year"]:
                        out["pop8_by"] += 1
                        out["by_n_bad"][str(j["n_bad"])] += 1
                        for k in su.KEYS:
                            out["by_info"][k] += j["bad"][k]
                if j["show"]:
                    out["tagged"] += 1
                    tagged.append({"num": num, "pop": pop, "words": j["words"]})
            out["per_race"][rid] = tagged
    finally:
        su.close_conns(conns)
    return out


# ---- 登録(1 回)・verify --------------------------------------------------------------------------------
def pins() -> dict:
    return {**{m: h113.sha(ROOT / m) for m in MODULES}, CONFIG_REL: sha_file(ROOT / CONFIG_REL)}


def register(now=now_jst) -> dict:
    if REG_PATH.exists():
        raise SystemExit(f"{REG_PATH.name} があるので止める(登録は 1 回)")
    if not su.CONFIG.exists():
        raise SystemExit("config が無い(config を先に)")
    d = h113.dirty(list(MODULES) + [CONFIG_REL])
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")
    reg = {"note": "phase233 来にくい人気薄の札の前向きの確かめの登録。この後に変えない(変えるなら設計の変更としてユーザーの承認と台帳の行)",
           "registered_at": now().isoformat(timespec="seconds"), "head": h113.head(), "python": platform.python_version(),
           "modules": pins(), "spec": dict(SPEC)}
    LOG.mkdir(parents=True, exist_ok=True)
    REG_PATH.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def load_reg() -> dict:
    if not REG_PATH.exists():
        raise SystemExit("登録が無い(register を先に)")
    return json.loads(REG_PATH.read_text(encoding="utf-8"))


def verify() -> list[str]:
    reg = load_reg()
    cur = pins()
    bad = [m for m, h in reg["modules"].items() if cur.get(m) != h]
    if platform.python_version() != reg["python"]:
        bad.append(f"python {platform.python_version()} != {reg['python']}")
    return bad


# ---- counts(件数だけ) ------------------------------------------------------------------------------
def maiden_dates(conn, lo: str, hi: str) -> dict[str, str]:
    """中央の平地の未勝利戦(新馬を除く)の race_id → 日付。着順・オッズは読まない。"""
    out = {}
    for rid, d, surf, name, cond in conn.execute("SELECT race_id, date, surface, race_name, conditions FROM races WHERE date BETWEEN ? AND ?", (lo, hi)):
        if len(rid) == 12 and rid[4:6] in su.JRA_TRACKS and su.is_maiden(cond, name, surf):
            out[rid] = d
    return out


def eligible(h: dict, spec: dict) -> bool:
    """主の対象: 表示の人気が min_pop 以上(8 番人気以下)で、生年が max_birth_year 以前。"""
    return h.get("pop") is not None and h["pop"] >= spec["min_pop"] and h.get("by") is not None and h["by"] <= spec["max_birth_year"]


def _new_month() -> dict:
    return {"races": 0, "with_record": 0, "missing": [], "horses": 0, "pop8": 0, "main_pool": 0, "tagged": 0, "untagged": 0,
            "by_n_bad": {str(i): 0 for i in range(4)}, "by_info": {k: 0 for k in su.KEYS}, "t1_none": 0, "sale_none": 0}


def tally(rows: dict[str, dict], maiden: dict[str, str], spec: dict) -> tuple[dict, str | None, int]:
    """月ごとの件数と、札ありの累計が n_target に届いた最初の開催日。"""
    months: dict[str, dict] = {}
    for rid, d in maiden.items():
        m = months.setdefault(d[:7], _new_month())
        m["races"] += 1
        if rid in rows:
            m["with_record"] += 1
        else:
            m["missing"].append(rid)
    per_day: dict[str, int] = {}
    for rid, x in rows.items():
        d = x["date"]
        m = months.setdefault(d[:7], _new_month())
        for h in (x.get("horses") or {}).values():
            m["horses"] += 1
            m["pop8"] += h.get("pop") is not None and h["pop"] >= spec["min_pop"]
            m["t1_none"] += h.get("t1") == "なし"
            m["sale_none"] += h.get("sale") in ("none", "foreign")
            if not eligible(h, spec):
                continue
            m["main_pool"] += 1
            m["by_n_bad"][str(min(int(h.get("n_bad") or 0), 3))] += 1
            if h.get("show"):
                m["tagged"] += 1
                per_day[d] = per_day.get(d, 0) + 1
            elif int(h.get("n_bad") or 0) == 0:
                m["untagged"] += 1
    for m in months.values():
        m["missing_share"] = round(len(m["missing"]) / m["races"], 4) if m["races"] else None
        m["missing"] = m["missing"][:20]
    cum, reached = 0, None
    for d in sorted(per_day):
        cum += per_day[d]
        if cum >= spec["n_target"]:
            reached = d
            break
    return months, reached, sum(per_day.values())


def run_counts(now=now_jst, write: bool = True) -> dict:
    reg = json.loads(REG_PATH.read_text(encoding="utf-8")) if REG_PATH.exists() else None
    spec = reg["spec"] if reg else SPEC
    today = now().date()
    through = (today - timedelta(days=1)).isoformat()  # 終わった日まで
    rows = su.read_last_rows(su.LOG_DIR, spec["start"], through)
    nk = su.ro(su.NK_DB)
    try:
        maiden = maiden_dates(nk, spec["start"], through)
    finally:
        nk.close()
    months, reached, n_tagged = tally(rows, maiden, spec)
    man = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {"months": {}}
    cur_m = today.isoformat()[:7]
    for m in sorted(months):
        p = su.LOG_DIR / f"{m}.jsonl"
        if m >= cur_m or not p.exists():
            continue
        s = sha_file(p)
        if m in man["months"] and man["months"][m] != s:
            raise SystemExit(f"終わった月の記録 {p.name} の sha が manifest と違う(止める。手で確かめる)")
        man["months"][m] = s
    out = {"made_at": now().isoformat(timespec="seconds"), "head": h113.head(), "registered": reg is not None, "start": spec["start"], "through": through,
           "n_target": spec["n_target"], "tagged_total": n_tagged, "reached_date": reached, "months": months, "note": "件数だけ(着順・払戻は読んでいない)"}
    if write:
        LOG.mkdir(parents=True, exist_ok=True)
        COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        MANIFEST.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- look(1 回) ------------------------------------------------------------------------------------
def _recs(rows: dict[str, dict], pick, spec: dict) -> list[dict]:
    """h113.payout_rows の形(rid・date・marks・ranks)。pick(h) が真の馬が marks。"""
    out = []
    for rid, x in sorted(rows.items()):
        hs = x.get("horses") or {}
        marks = sorted(int(h["num"]) for h in hs.values() if h.get("num") and pick(h))
        ranks = {str(int(h["num"])): h.get("pop") for h in hs.values() if h.get("num")}
        out.append({"rid": rid, "date": x["date"], "marks": marks, "ranks": ranks, "horses": hs})
    return out


def reading_of(main: dict, spec: dict) -> str:
    q = main.get("diff_q")
    if not q:
        return "今回のデータからは差を確認できない(差が作れない)"
    lower, upper = q[0], q[4]
    if upper < 0:
        return "残す"
    if lower > 0:
        return "札を外す"
    return "今回のデータからは差を確認できない"


def main_stats(rows: dict[str, dict], spec: dict, n_boot: int | None = None, seed: int | None = None) -> dict:
    """主: 札あり − 札なし の複勝の回収率の差(開催日のブロックのブートストラップ)。払戻は h113.payout_rows(keiba.db)。"""
    nb, sd = n_boot or spec["n_boot"], spec["seed"] if seed is None else seed
    tag = _recs(rows, lambda h: eligible(h, spec) and h.get("show"), spec)
    un = _recs(rows, lambda h: eligible(h, spec) and not h.get("show") and int(h.get("n_bad") or 0) == 0, spec)
    t_rows, t_status = h113.payout_rows(tag)
    u_rows, u_status = h113.payout_rows(un)
    for name, st in (("札あり", t_status), ("札なし", u_status)):
        n = st["bets"] + st["no_payout_row"] + st["no_result"]
        if n and (st["no_payout_row"] + st["no_result"]) / n > spec["max_no_payout_share"]:
            raise SystemExit(f"{name}: 走ったのに複勝の払戻の行が無い(か結果が無い)頭が {st} で上限 {spec['max_no_payout_share']} を超える。取り込みを確かめてから")
    out = h113.roi_stats(t_rows, u_rows, nb, sd)
    out["status"] = {"tag": t_status, "untag": u_status}
    out["reading"] = reading_of(out, spec)
    return out


def top3_rows(recs: list[dict], fixed: dict | None) -> tuple[list, list]:
    """(開催日, 人気, 1, 3着内) と (開催日, 人気, 1, 3着内 − M-a の見込み)。M-a は記録の表示のオッズから(無い馬は後者に入れない)。"""
    main = h113.ro(h113.MAIN_DB)
    rate, dev = [], []
    try:
        for r in recs:
            if not r["marks"]:
                continue
            fin = {int(n): f for n, f in main.execute("SELECT horse_number, finish_position FROM entries WHERE race_id=?", (r["rid"],)) if n}
            odds = {int(h["num"]): float(h["odds"]) for h in r["horses"].values() if h.get("num") and h.get("odds")}
            mk = s14.market_probs(odds, fixed) if fixed and len(odds) >= 2 else {}
            for n in r["marks"]:
                if n not in fin or fin[n] is None:
                    continue
                t3 = 1.0 if int(fin[n]) <= 3 else 0.0
                rate.append((r["date"], r["ranks"].get(str(n)), 1.0, t3))
                if n in mk:
                    dev.append((r["date"], r["ranks"].get(str(n)), 1.0, t3 - mk[n][2]))
    finally:
        main.close()
    return rate, dev


def rebuild_check(rows: dict[str, dict], cfg: dict, spec: dict) -> dict:
    """副 (a): 3 つを DB から作り直して表示と比べる。出走はレース日より前だけ、坂路は前日 23:30 までに取れた版だけ。"""
    conns = su.open_conns()
    sales_by = su.sales_by_horse()[0]
    agree = {k: [0, 0] for k in ("sale", "first", "t1", "n_bad")}
    cache: dict[str, dict] = {}
    try:
        for rid, x in sorted(rows.items(), key=lambda kv: kv[1]["date"]):
            d = x["date"]
            D = _date.fromisoformat(d)
            if d not in cache:
                cutoff = f"{(D - timedelta(days=1)).isoformat()}T{spec['t1_cutoff_time']}+09:00"  # first_fetched_at は +09:00 付きの ISO(文字列で比べる)
                cache = {d: su.load_training((D - timedelta(days=90)).isoformat(), (D - timedelta(days=1)).isoformat(), cutoff=cutoff)}
            train = cache[d]
            hs = x.get("horses") or {}
            started = su.prior_starts(list(hs), d, conns, cfg["first"]["from"])
            origins = su.horse_origins(list(hs), conns)
            for hid, h in hs.items():
                if not eligible(h, spec):
                    continue
                sale = su.sale_tier(hid, d, origins.get(hid), sales_by, cfg["sale"]["thresholds"])
                first = hid not in started
                band = su.t1_band(su.t1_of(train.get(hid, []), D), cfg["t1"]["edges"])
                j = su.judge(sale, first, band, h.get("pop"), spec["min_pop"])
                for k, same in (("sale", sale == h.get("sale")), ("first", first == bool(h.get("first"))), ("t1", band == h.get("t1")),
                                ("n_bad", j["n_bad"] == int(h.get("n_bad") or 0))):
                    agree[k][0] += same
                    agree[k][1] += 1
    finally:
        su.close_conns(conns)
    return {k: {"same": a, "n": n, "share": round(a / n, 4) if n else None} for k, (a, n) in agree.items()}


def t10_version(rows: dict[str, dict], spec: dict, nb: int, sd: int) -> dict:
    """副 (b): 0B41 の T−10 の人気(馬番で順位を分ける)で 8 以下を切り直す。取得中なら読まない。"""
    try:
        h113.check_jv_free()
    except SystemExit as exc:
        return {"skipped": str(exc)}
    jv = h113.jdb.connect_ro()
    t10: dict[str, dict[int, int]] = {}
    missing = 0
    try:
        for rid, x in rows.items():
            try:
                post = datetime.fromisoformat(x["post_time"])
            except (TypeError, ValueError):
                missing += 1
                continue
            if post.tzinfo is None:
                post = post.replace(tzinfo=JST)
            t = post - timedelta(minutes=h113.SPEC["t_minus"])
            snap = h113.jdb.as_of(jv, rid, t.isoformat(timespec="seconds"))
            if snap is None or datetime.fromisoformat(snap[0]) < t - timedelta(minutes=h113.SPEC["window_minutes"]):
                missing += 1
                continue
            t10[rid] = h113.ranks_of(h113.alive_odds(snap[1]))
    finally:
        jv.close()
    sub = {rid: {**x, "horses": {k: {**h, "pop": t10[rid].get(int(h["num"])) if h.get("num") else None,
                                     "show": bool(h.get("n_bad")) and (t10[rid].get(int(h["num"])) or 0) >= spec["min_pop"]}
                                 for k, h in (x.get("horses") or {}).items()}}
           for rid, x in rows.items() if rid in t10}
    out = main_stats(sub, spec, nb, sd + 1) if sub else {}
    out["races_with_t10"] = len(sub)
    out["races_missing_t10"] = missing
    return out


def run_look(now=now_jst) -> dict:
    reg = load_reg()
    bad = verify()
    if bad:
        raise SystemExit(f"固定の対象が変わっている: {bad}(rebase の仕組みは無い。設計の変更として相談)")
    if LOOK.exists():
        raise SystemExit(f"{LOOK.name} があるので止める(1 回)")
    if LEDGER_MARK not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に「{LEDGER_MARK}」が無い")
    spec = reg["spec"]
    cnt = run_counts(now)
    reached = cnt["reached_date"]
    today = now().date().isoformat()
    if not reached:
        if today > spec["deadline"]:
            raise SystemExit(f"期限 {spec['deadline']} までに札あり {spec['n_target']} 頭に届かなかった({cnt['tagged_total']} 頭)。判断しない")
        raise SystemExit(f"まだ届かない(札あり {cnt['tagged_total']} / {spec['n_target']})")
    over = {m: v["missing_share"] for m, v in cnt["months"].items() if m <= reached[:7] and v["missing_share"] is not None and v["missing_share"] > spec["max_missing_share"]}
    if over:
        raise SystemExit(f"記録の無い未勝利戦が月の {spec['max_missing_share']} を超える月がある: {over}。手で確かめてから")
    rows = su.read_last_rows(su.LOG_DIR, spec["start"], reached)
    cfg = su.load_config()
    nb, sd = spec["n_boot"], spec["seed"]
    main = main_stats(rows, spec, nb, sd)
    fixed = json.loads(s14.P37_MARKET.read_text(encoding="utf-8"))["market"] if s14.P37_MARKET.exists() else None
    tag = _recs(rows, lambda h: eligible(h, spec) and h.get("show"), spec)
    un = _recs(rows, lambda h: eligible(h, spec) and not h.get("show") and int(h.get("n_bad") or 0) == 0, spec)
    t_rate, t_dev = top3_rows(tag, fixed)
    u_rate, u_dev = top3_rows(un, fixed)
    sec = {"rebuild_agreement": rebuild_check(rows, cfg, spec),
           "t10": t10_version(rows, spec, nb, sd),
           "top3_rate": h113.roi_stats(t_rate, u_rate, nb, sd + 2),
           "top3_minus_market": h113.roi_stats(t_dev, u_dev, nb, sd + 3) if fixed else {"skipped": "市場の固定値が無い"},
           "by_n_bad": {str(i): h113.roi_stats(h113.payout_rows(_recs(rows, lambda h, i=i: eligible(h, spec) and int(h.get("n_bad") or 0) == i, spec))[0],
                                                h113.payout_rows(un)[0], nb, sd + 10 + i) for i in (1, 2, 3)},
           "by_info_only": {k: h113.roi_stats(h113.payout_rows(_recs(rows, lambda h, k=k: eligible(h, spec) and int(h.get("n_bad") or 0) == 1 and _bad_of(h, k), spec))[0],
                                              h113.payout_rows(un)[0], nb, sd + 20 + i) for i, k in enumerate(su.KEYS)},
           "pop_4_7": _pop_band(rows, spec, 4, 7, nb, sd + 30), "pop_1_3": _pop_band(rows, spec, 1, 3, nb, sd + 31),
           "born_2025": main_stats({rid: {**x, "horses": {k: h for k, h in (x.get("horses") or {}).items() if h.get("by") == 2025}} for rid, x in rows.items()},
                                   {**spec, "max_birth_year": 2025}, nb, sd + 40)}
    out = {"made_at": now().isoformat(timespec="seconds"), "head": h113.head(), "start": spec["start"], "through": reached, "races": len(rows),
           "main": main, "reading": main["reading"], "spec": spec, "secondary": sec, "counts": {k: cnt[k] for k in ("tagged_total", "reached_date")}}
    LOG.mkdir(parents=True, exist_ok=True)
    LOOK.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _bad_of(h: dict, k: str) -> bool:
    if k == "sale":
        return h.get("sale") in su.SALE_BAD
    if k == "first":
        return bool(h.get("first"))
    return h.get("t1") == "遅い"


def _pop_band(rows: dict, spec: dict, lo: int, hi: int, nb: int, sd: int) -> dict:
    """4〜7・1〜3 番人気(記述): 来ない 1 個以上 − 0 個(その人気帯の中)。"""
    def pick(h, want):
        p = h.get("pop")
        return p is not None and lo <= p <= hi and h.get("by") is not None and h["by"] <= spec["max_birth_year"] and ((int(h.get("n_bad") or 0) >= 1) == want)
    a = h113.payout_rows(_recs(rows, lambda h: pick(h, True), spec))[0]
    b = h113.payout_rows(_recs(rows, lambda h: pick(h, False), spec))[0]
    return h113.roi_stats(a, b, nb, sd)


# ---- html ----------------------------------------------------------------------------------------------
def _fmt(st: dict) -> str:
    if not st or "roi_mark" not in st:
        return "—"
    d = st.get("diff_q")
    return (f"札あり {st['n_mark']} 頭 {st['roi_mark'] * 100:.1f}% / 札なし {st.get('n_ctrl', 0)} 頭 "
            f"{(st.get('roi_ctrl') or 0) * 100:.1f}% / 差 {(st.get('diff') or 0) * 100:+.1f}pt [{d[0] * 100:+.1f}, {d[4] * 100:+.1f}]" if d else "—")


def build_html(res: dict) -> str:
    sec = res.get("secondary", {})
    rows = [("主(複勝の回収率)", _fmt(res["main"])), ("3着内の率", _fmt(sec.get("top3_rate", {}))), ("3着内 − 市場の見込み(M-a)", _fmt(sec.get("top3_minus_market", {}))),
            ("T−10 の人気で切り直し", _fmt(sec.get("t10", {}))), ("4〜7 番人気", _fmt(sec.get("pop_4_7", {}))), ("1〜3 番人気", _fmt(sec.get("pop_1_3", {}))),
            ("2025 年生まれ", _fmt(sec.get("born_2025", {})))]
    rows += [(f"来ない {i} 個", _fmt(sec.get("by_n_bad", {}).get(str(i), {}))) for i in (1, 2, 3)]
    rows += [(f"{su.WORDS[k]} だけ", _fmt(sec.get("by_info_only", {}).get(k, {}))) for k in su.KEYS]
    ag = sec.get("rebuild_agreement", {})
    trs = "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in rows)
    ag_s = "、".join(f"{k} {v['share']}" for k, v in ag.items() if v.get("share") is not None)
    return (f"<!doctype html><html lang='ja'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>phase233 来にくい人気薄の確かめ</title><style>body{{font-family:sans-serif;margin:16px;max-width:720px}}td{{padding:4px 8px;border-bottom:1px solid #ccc}}</style></head>"
            f"<body><h1>来にくい人気薄の札の確かめ</h1><p>{res['start']}〜{res['through']}、{res['races']} レース。読み: <b>{res['reading']}</b></p>"
            f"<table>{trs}</table><p>作り直しとの一致率: {ag_s}</p><p>{res['made_at']}</p></body></html>")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("config", "sample", "register", "verify", "counts", "look", "html"))
    ap.add_argument("--date")
    a = ap.parse_args(argv)
    if a.mode == "config":
        cfg = make_config()
        print(json.dumps({"years": cfg["sale"]["years"], "years_left_out": cfg["sale"]["years_left_out"], "edges": cfg["t1"]["edges"], "sha256": sha_file(su.CONFIG)}, ensure_ascii=False))
    elif a.mode == "sample":
        if not a.date:
            raise SystemExit("--date が要る")
        res = run_sample(a.date)
        LOG.mkdir(parents=True, exist_ok=True)
        (LOG / f"sample_{a.date}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in res.items() if k != "per_race"}, ensure_ascii=False))
    elif a.mode == "register":
        print(json.dumps({k: register()[k] for k in ("registered_at", "head")}, ensure_ascii=False))
    elif a.mode == "verify":
        bad = verify()
        print("固定の対象は今と同じ" if not bad else f"違う: {bad}")
        return 1 if bad else 0
    elif a.mode == "counts":
        res = run_counts()
        print(json.dumps({k: res[k] for k in ("through", "tagged_total", "reached_date")} | {m: {k: v[k] for k in ("races", "with_record", "tagged", "untagged", "missing_share")} for m, v in res["months"].items()}, ensure_ascii=False))
    elif a.mode == "look":
        res = run_look()
        HTML.write_text(build_html(res), encoding="utf-8")
        print(json.dumps({"reading": res["reading"], "main": {k: res["main"].get(k) for k in ("n_mark", "n_ctrl", "roi_mark", "roi_ctrl", "diff", "diff_q")}}, ensure_ascii=False))
    elif a.mode == "html":
        HTML.write_text(build_html(json.loads(LOOK.read_text(encoding="utf-8"))), encoding="utf-8")
        print(HTML)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
