"""phase233 未勝利の人気薄の「来にくい」札(表示だけ)と発走前の記録(設計 reports/phase233_unwon_fade_tag_design.md)。

- 対象: 中央の平地の未勝利戦(新馬を除く)で、表示の時点の人気(印の info の pop = 表示する予想のオッズの人気)が 8 番人気以下、
  かつ「来ない」が 1 個以上の馬。札は当たった物だけ並べる(「来にくい人気薄: セリ安い・初出走・坂路遅い」)。
- 来ない 3 つ(境は config/unwon_fade.json に固定。phase231・232 と同じ定義):
  セリで安い = その日より前の最後の取引(JV-Data HS、phase214 の部品)が同じ生年の 5 分位で Q1〜Q3。取引なし・外国産・境の無い生年は中立。
  初出走 = 中央の DB(keiba_jv.db。補いに keiba.db・keiba_hist.db)に、その日より前の 2020-01-01 以降の芝・ダートの出走(取消・除外を除く)が無い。
  坂路が遅い = 直前週 D−7〜D−1 の坂路の最速 4F の z(同じ日・同じトレセンの中央値と MAD、h014 の部品)が config の境より大きい。記録が無ければ中立。
- 坂路の元は keiba_training.db の training_versions(毎日の取得、HC の行)と training_slope(TARGET。毎日の取得が無い日だけ)。
- 記録: data/unwon_fade/YYYY-MM.jsonl に追記だけ(発走前だけ、内容が前の行と違うときだけ)。結果は書かない。
- 予想・判定・買い目・本命の入れ替え(R4)には使わない。着順・払戻は読まない。作れなければ出さない(サイトは止めない)。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import date as _date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import h014_training_explore as h14  # noqa: E402
import phase214_sale_price as s14  # noqa: E402
from training import jvdata  # noqa: E402

CONFIG = ROOT / "config" / "unwon_fade.json"
LOG_DIR = ROOT / "data" / "unwon_fade"
JV_DB, NK_DB, HIST_DB, TRAIN_DB = ROOT / "keiba_jv.db", ROOT / "keiba.db", ROOT / "keiba_hist.db", ROOT / "keiba_training.db"
HEAD = "来にくい人気薄"
WORDS = {"sale": "セリ安い", "first": "初出走", "t1": "坂路遅い"}
KEYS = ("sale", "first", "t1")
NOTE = ("未勝利戦の8番人気以下で、セリで安かった・初出走・直前の坂路の時計が遅い、のどれかに当てはまる馬。"
        "2021〜24年の中央では複勝の回収率が約50%で、当てはまらない馬の73%より低かった。")
SALE_BAD = ("low", "mid")
SURFACES = ("芝", "ダート")
NOT_STARTED = s14.NOT_STARTED
JRA_TRACKS = {f"{i:02d}" for i in range(1, 11)}
RECORD_FIELDS = ("num", "pop", "odds", "by", "sale", "first", "t1_z", "t1", "n_bad", "show")
_CFG: tuple | None = None
_SALES: tuple | None = None
_TRAIN: dict | None = None
_LAST: dict = {}


# ---- 定義(テストあり) --------------------------------------------------------------------------
def is_maiden(conditions: str | None, race_name: str | None, surface: str | None) -> bool:
    """h113_forward.is_maiden と同じ: 芝・ダートで、条件に「未勝利」があり「新馬」が無い。"""
    c, n = conditions or "", race_name or ""
    return surface in SURFACES and "未勝利" in c and "新馬" not in c and "新馬" not in n


def birth_year(hid: str | None) -> int | None:
    """血統登録番号の先頭 4 桁 = 生年。"""
    if not hid or len(hid) < 4 or not hid[:4].isdigit():
        return None
    y = int(hid[:4])
    return y if 1990 <= y <= 2100 else None


def sale_tier(hid: str | None, date: str, origin: str | None, sales_by: dict, thresholds: dict) -> str:
    """none / low / mid / high / foreign。その日より前の最後の取引を、config の生年ごとの境(文字列の鍵)で 5 分位に。
    境の無い生年(2025 年生まれ以降)は none(中立)。取引なしは産地で none / foreign。"""
    s = s14.last_sale_before(sales_by.get(hid or "", []), date)
    if s is not None:
        th = thresholds.get(str(s.birth_year))
        return s14.TIER[s14.quintile(s.price, th)] if th else "none"
    return "foreign" if s14.is_foreign(origin) else "none"


def t1_band(z: float | None, edges) -> str:
    """phase231 の t1_band と同じ: 速い ≤ 1/3 点 < 中 ≤ 2/3 点 < 遅い。z が無ければ「なし」。"""
    if z is None or not edges:
        return "なし"
    return "速い" if z <= edges[0] else ("中" if z <= edges[1] else "遅い")


def t1_of(recs: list, D: _date) -> float | None:
    """直前週(D−7〜D−1)の坂路の最速 4F の z(h014 の T1)。"""
    return h14.features(recs, D)["T1"] if recs else None


def judge(sale: str, first: bool, band: str, pop: int | None, min_pop: int) -> dict:
    bad = {"sale": sale in SALE_BAD, "first": bool(first), "t1": band == "遅い"}
    n_bad = sum(bad.values())
    return {"bad": bad, "n_bad": n_bad, "show": pop is not None and pop >= min_pop and n_bad >= 1,
            "words": [WORDS[k] for k in KEYS if bad[k]]}


# ---- 読み込み(読むだけ) ------------------------------------------------------------------------
def load_config(path: Path = CONFIG) -> dict:
    global _CFG
    if _CFG is None or _CFG[0] != path:
        raw = path.read_bytes()
        cfg = json.loads(raw.decode("utf-8"))
        cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
        _CFG = (path, cfg)
    return _CFG[1]


def ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=5)


def open_conns(jv: Path = JV_DB, nk: Path = NK_DB, hist: Path = HIST_DB) -> dict:
    return {"jv": ro(jv) if jv.exists() else None, "nk": [ro(p) for p in (nk, hist) if p.exists()]}


def close_conns(conns: dict) -> None:
    for c in [conns.get("jv")] + list(conns.get("nk") or []):
        if c is not None:
            c.close()


def sales_by_horse(bs_dir: Path = s14.BS_DIR) -> tuple[dict[str, list], dict]:
    """HS の全取引を馬ごとに(1 つの process で 1 度だけ読む)。"""
    global _SALES
    if _SALES is None or _SALES[0] != bs_dir:
        sales, meta = s14.load_hs(bs_dir)
        by: dict[str, list] = defaultdict(list)
        for s in sales:
            by[s.hid].append(s)
        _SALES = (bs_dir, dict(by), meta)
    return _SALES[1], _SALES[2]


def _chunks(ids: list[str], n: int = 400):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


def prior_starts(hids, date: str, conns: dict, since: str = "2020-01-01") -> set[str]:
    """その日より前(since 以降)に中央の芝・ダートで出走(取消・競走除外・発走除外でない)した馬。
    keiba_jv.db の entries_jv(abnormal)と、補いに keiba.db・keiba_hist.db(着順か確定単勝のある行)。"""
    out: set[str] = set()
    ids = sorted({h for h in hids if h})
    jv = conns.get("jv")
    if jv is not None and ids:
        ns = ",".join("?" * len(NOT_STARTED))
        for chunk in _chunks(ids):
            q = (f"SELECT DISTINCT j.horse_id FROM entries_jv j JOIN races r ON r.race_id = j.race_id WHERE j.horse_id IN ({','.join('?' * len(chunk))}) "
                 f"AND r.date < ? AND r.date >= ? AND r.surface IN ('芝', 'ダート') AND (j.abnormal IS NULL OR j.abnormal NOT IN ({ns}))")
            out.update(h for (h,) in jv.execute(q, (*chunk, date, since, *NOT_STARTED)))
    for c in conns.get("nk") or []:
        for chunk in _chunks(ids):
            q = (f"SELECT DISTINCT e.horse_id FROM entries e JOIN races r ON r.race_id = e.race_id WHERE e.horse_id IN ({','.join('?' * len(chunk))}) "
                 "AND r.date < ? AND r.date >= ? AND r.surface IN ('芝', 'ダート') AND substr(r.race_id, 5, 2) BETWEEN '01' AND '10' "
                 "AND (e.finish_position IS NOT NULL OR e.win_odds IS NOT NULL)")
            out.update(h for (h,) in c.execute(q, (*chunk, date, since)))
    return out


def horse_origins(hids, conns: dict) -> dict[str, str | None]:
    """産地(外国産の判定にだけ使う)。keiba_jv.db の horses_jv、無ければ keiba.db の horses。"""
    ids = sorted({h for h in hids if h})
    out: dict[str, str | None] = {}
    srcs = ([(conns["jv"], "horses_jv")] if conns.get("jv") is not None else []) + [(c, "horses") for c in (conns.get("nk") or [])]
    for c, table in srcs:
        rest = [h for h in ids if out.get(h) is None]
        if not rest:
            break
        for chunk in _chunks(rest):
            try:
                for h, o in c.execute(f"SELECT horse_id, origin FROM {table} WHERE horse_id IN ({','.join('?' * len(chunk))})", chunk):
                    if o:
                        out[h] = o
            except sqlite3.Error:
                break
    return out


def load_training(lo: str, hi: str, db: Path = TRAIN_DB, cutoff: str | None = None) -> dict[str, list]:
    """馬 → [(日付, 時刻, "S", トレセン, z_f4, z_lap1, f4 があるか)](日付・時刻の順。h014.load_training の坂路の形)。lo〜hi の坂路だけ。
    training_versions(HC、毎日の取得)の同じ鍵は最新の版(made、first_fetched_at)。その日・そのトレセンの行が無いときだけ training_slope(TARGET)。
    cutoff(ISO の日時)を渡すと first_fetched_at がそれ以前の版だけ(look の作り直し)。z はその日・そのトレセンの全頭で作る。"""
    c = ro(db)
    groups: dict[tuple[str, int], dict[tuple[str, str], tuple]] = defaultdict(dict)
    q = "SELECT center, date, time, horse_id, made, first_fetched_at, body FROM training_versions WHERE kind = 'HC' AND date BETWEEN ? AND ?"
    args: list = [lo, hi]
    if cutoff:
        q += " AND first_fetched_at <= ?"
        args.append(cutoff)
    for ce, d, t, h, made, f, body in c.execute(q, args):
        try:
            r = jvdata.parse_hc(body)
        except jvdata.ParseError:
            continue
        g = groups[(d, int(ce))]
        cur = g.get((t, h))
        if cur is None or (made or "", f or "") > (cur[0], cur[1]):
            g[(t, h)] = (made or "", f or "", r["f4"], r["lap1"])
    have = set(groups)
    for ce, d, t, h, f4, l1 in c.execute("SELECT center, date, time, horse_id, f4, lap1 FROM training_slope WHERE date BETWEEN ? AND ?", (lo, hi)):
        if (d, int(ce)) in have:
            continue
        groups[(d, int(ce))][(t, h)] = ("", "", f4, l1)
    c.close()
    by_horse: dict[str, list] = defaultdict(list)
    for (d, ce), rows in groups.items():
        items = sorted(rows.items())
        zf = h14.robust_z([v[2] for _, v in items])
        zl = h14.robust_z([v[3] for _, v in items])
        for ((t, h), v), a, b in zip(items, zf, zl):
            by_horse[h].append((d, t, "S", ce, a, b, v[2] is not None))
    for h in by_horse:
        by_horse[h].sort()
    return dict(by_horse)


def training_for(D: _date, db: Path = TRAIN_DB) -> dict[str, list]:
    """その日の判定に要る坂路(D−90〜D−1)。1 つの process では、要った範囲をまとめて 1 度読んで使い回す。"""
    global _TRAIN
    lo, hi = (D - timedelta(days=90)).isoformat(), (D - timedelta(days=1)).isoformat()
    if _TRAIN is None or _TRAIN["db"] != db or lo < _TRAIN["lo"] or hi > _TRAIN["hi"]:
        lo2 = min(lo, _TRAIN["lo"]) if _TRAIN and _TRAIN["db"] == db else lo
        hi2 = max(hi, _TRAIN["hi"] if _TRAIN and _TRAIN["db"] == db else hi, _date.today().isoformat())
        _TRAIN = {"db": db, "lo": lo2, "hi": hi2, "by_horse": load_training(lo2, hi2, db)}
    return _TRAIN["by_horse"]


# ---- 判定(レースごと) --------------------------------------------------------------------------
def _field(r, k: str):
    try:
        return r[k]
    except (KeyError, IndexError, TypeError):
        return None


def central(row: dict, cfg: dict | None = None, conns: dict | None = None, train: dict | None = None, sales_by: dict | None = None) -> dict | None:
    """{"by_key": {馬キー(horse_id): entry}, "src", "config_sha", "min_pop"}。未勝利戦でなければ None。
    人気は row["signals"](site_signals.central)の info の pop(表示する予想のオッズ、同じオッズは同じ順位)。"""
    m = row.get("meta") or {}
    if not row.get("eligible") or not is_maiden(m.get("conditions"), m.get("name"), row.get("surface")):
        return None
    sig = row.get("signals")
    if not sig or not sig.get("info"):
        return None
    try:
        D = _date.fromisoformat(row["date"])
    except (TypeError, ValueError):
        return None
    cfg = cfg or load_config()
    date = row["date"]
    hids = [k for k in sig["info"] if k]
    own = conns is None
    conns = conns if conns is not None else open_conns()
    try:
        started = prior_starts(hids, date, conns, cfg["first"]["from"])
        origins = horse_origins(hids, conns)
    finally:
        if own:
            close_conns(conns)
    sales_by = sales_by if sales_by is not None else sales_by_horse()[0]
    train = train if train is not None else training_for(D)
    th, edges, min_pop = cfg["sale"]["thresholds"], cfg["t1"]["edges"], int(cfg["min_pop"])
    a1 = row.get("a1")
    p = a1[0] if a1 else None
    try:
        probs = json.loads(_field(p, "probs_json")) if _field(p, "probs_json") else {}
    except (TypeError, ValueError):
        probs = {}
    try:
        odds_by_name = json.loads(_field(p, "odds_json")) if (a1 and a1[1] in ("pre", "auto") and _field(p, "odds_json")) else {}
    except (TypeError, ValueError):
        odds_by_name = {}
    out = {}
    for k, info in sig["info"].items():
        sale = sale_tier(k, date, origins.get(k), sales_by, th)
        first = k not in started
        z = t1_of(train.get(k, []), D)
        band = t1_band(z, edges)
        pop = info.get("pop")
        j = judge(sale, first, band, pop, min_pop)
        name = (probs.get(k) or {}).get("name")
        odds = odds_by_name.get(name) if name else None
        out[k] = {"num": info.get("num"), "pop": pop, "odds": float(odds) if isinstance(odds, (int, float)) else None, "by": birth_year(k),
                  "sale": sale, "first": first, "t1_z": round(z, 4) if z is not None else None, "t1": band, **j}
    return {"by_key": out, "src": sig.get("src"), "config_sha": cfg["_sha256"], "min_pop": min_pop}


# ---- 表示 ----------------------------------------------------------------------------------------
def tag_html(en: dict | None, esc) -> str:
    if not en or not en.get("show"):
        return ""
    label = f"{HEAD}: " + "・".join(en.get("words") or [])
    return f"<span class='tag warn' title='{esc(NOTE)}'>{esc(label)}</span>"


# ---- 記録(発走前だけ・結果なし) ------------------------------------------------------------------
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
    """発走前の pre・auto の予想のときだけ 1 行を追記(同じレースで内容が前の行と同じなら書かない)。書いたら True。結果は書かない。"""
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
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"], "predicted_at": _field(a1[0], "predicted_at"),
            "odds_as_of": _field(a1[0], "odds_as_of"), "src": res.get("src"), "config_sha": res.get("config_sha"), "min_pop": res.get("min_pop"),
            "horses": {k: {f: v.get(f) for f in RECORD_FIELDS} for k, v in sorted(res["by_key"].items())}}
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


def read_last_rows(log_dir: Path = LOG_DIR, lo: str = "0000-00-00", hi: str = "9999-99-99") -> dict[str, dict]:
    """レースごとの発走前の最後の行(built_at が最大)。lo ≤ 日付 ≤ hi。"""
    out: dict[str, dict] = {}
    for path in sorted(Path(log_dir).glob("*.jsonl")):
        if not (lo[:7] <= path.stem <= hi[:7]):
            continue
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    x = json.loads(line)
                except ValueError:
                    continue
                d = x.get("date") or ""
                if not (lo <= d <= hi) or not x.get("race_id"):
                    continue
                cur = out.get(x["race_id"])
                if cur is None or (x.get("built_at") or "") >= (cur.get("built_at") or ""):
                    out[x["race_id"]] = x
    return out
