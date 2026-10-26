"""v3 の凍結と Forward の検証(reports/phase104_v3_forward_design.md、phase115 の追加)。v3 は config/model_v3.json の係数のまま(学習し直さない)。

- 期間 2026-10-31〜2027-03-31(延長しない)。判定は 1 回、途中で見ない。主 θ = v2 − v3 の勝ち馬の対数損失(τ の後)。
  採用 = 区間の下側 > 0 かつ 点推定 ≥ M(0.03)。除いたレースが対象の 20% を超えたら判定しない。
- 経験則の人気とオッズ(そのレースの値)は H1 = jra_live の発走前の予想に使ったオッズ(K1)。過去の走の値は確定のまま。
  副(判定に使わない): S-c 経験則の人気を確定オッズで作った版、S-u v2 の行を結合 DB で作った版、S-m 市場 + モデル(phase115 B・J)。

使い方:
  python scripts/v3_forward.py register     … 登録のファイル reports/v3_forward_registration.json を作る(1 回だけ)
  python scripts/v3_forward.py verify       … 登録と今のファイルの照合だけ(成績は出さない)
  python scripts/v3_forward.py fingerprint  … 段1 の前(血統の取得の前)に DB の指紋を記録する(成績は出さない)
  python scripts/v3_forward.py counts       … 段1(2027-04-01 以降): 件数・欠け・指紋の照合・血統の割合・ハッシュ(成績は出さない)
  python scripts/v3_forward.py run          … 段2(段1 の後・台帳に開始の行の後): 1 回だけ。途中で落ちたときだけ --retry で 1 回。
                                              段1 の指紋に不一致があれば止まる(台帳に受け入れの行を書いて --accept-digest で 1 回)
"""
from __future__ import annotations

import hashlib
import json
import pickle
import platform
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import hist_recheck  # noqa: E402
import phase104_odds_digest as od  # noqa: E402
import train_v3 as t3  # noqa: E402
import v3_features as v3f  # noqa: E402
import v3_final as vf  # noqa: E402
from keiba_ai import model_v2 as m2  # noqa: E402
from keiba_ai.model import HorseRaceAdvisor  # noqa: E402
from keiba_ai.probabilities import apply_temperature  # noqa: E402

JST = timezone(timedelta(hours=9))
SPEC = {
    "period": ["2026-10-31", "2027-03-31"], "m": 0.03, "exclude_cap": 0.20, "n_boot": vf.N_BOOT, "seed": vf.SEED,
    "block": "開催日", "interval": "分位点の両側 95%", "variant": "full",
    "decision": "採用 = θ の区間の下側 > 0 かつ 点推定 ≥ m。除外の割合 > exclude_cap なら判定しない",
    "target": "中央の平地(build_dataset の対象)で v3・v2 の両方にあり馬の集合が一致し、H1 の人気が全頭で作れるレース",
    "h1": "predictions の is_primary = 1・pre_race_flag = 'auto'・odds_source = 'netkeiba'・odds_json あり・odds_status ≠ final の行のうち "
          "(odds_as_of, predicted_at, prediction_id) が最大の行。馬名は同じ行の probs_json で horse_id に直す。人気は単勝オッズの昇順、同じなら馬番の小さい順",
    "h1_guards": "採った行は (1) logs/jra_live/<開催日>.jsonl の同じ prediction_id の最初の行(予想のときに書いた行)の post_time より "
                 "5 分以上前に predicted_at があること、(2) その prediction_id が reports/phase104_odds_digest.jsonl のその日の recorded の行に含まれること。"
                 "時刻はタイムゾーン付きで比べ、無ければ止める(除外しない)",
    "exclusion": "1 レース 1 理由(h1_no_row → h1_incomplete → h1_no_post_time → h1_after_cutoff → h1_not_in_digest の順)。"
                 "分母は期間全体の対象(v3・v2 の両方にあり馬の集合が一致するレース)。指紋の無い開催日のレースも h1_not_in_digest で除外し上限に入れる",
    "secondary": "判定に使わない。S-c 経験則の人気を確定オッズで作った v3 − v2(同じレース)。"
                 "S-u v2 の行を結合 DB(keiba_hist 2020-01〜2023-09 + keiba 2023-10〜)で作った版(係数は同じ)に対する θ(v2_union − v3)と、"
                 "v2_union − v2(履歴の深さの目安。主の v2 は keiba.db だけ = 本番の影と同じ条件)。"
                 "S-m 市場 + モデル(段2 の S3 と同じ、開催日の連続 5 ブロックの交差当てはめ p ∝ q^a·p^b)の mix_v2 − mix_v3。市場 = H1 の発走前の単勝オッズ(主)と確定オッズ(参考)",
    "power": "段2(2,519R)の区間 +0.0099〜+0.0260 から SE ≈ 0.0041。使える件数 1,300R で SE ≈ 0.0057。真の差 0.018(段2 と同じ)なら採用 約 2%・L > 0 約 90%、"
             "真の差 0.030 なら採用 約 50%、採用 80% には真の差 0.035、L > 0 を 80% で検出できる最小の差 0.016(phase115 C。M は変えない)",
    "wording_not_adopted": "採用の基準を満たさない。軸1(0 との関係)・軸2(M との関係)は区間から書く。真の差が段2 と同じ 0.018 のときに採用に至る確率は約 2% なので、"
                           "この結果を『v3 に上積みなし』とは読まない",
    "adoption_meaning": "採用 = 2027-04 以降に v3 を影(v2 の代わり)に昇格する。本命の切り替えは Stage 3 の別の登録。本番で v3 を使うには結合 DB を読む実装が要る",
    "ped_coverage": "段1 の前に DB の指紋(fingerprint)を記録してから backfill_pedigree を 1 回。段1 で対象の馬の血統の割合を出す。割合で分岐しない(値を結果に写す)",
    "digest_accept": "段1 の指紋の不一致(mismatch_days・changed_marks)が空でなければ段2 は止まる。続けるには台帳に『phase104 指紋の不一致の受け入れ』の行を書き、"
                     "--accept-digest を付けて 1 回",
}
JRA_LIVE_LOG = ROOT / "logs" / "jra_live"
CUTOFF = timedelta(minutes=5)  # 発走の 5 分前より前に記録した行だけ(設計 4 章 H1)
OUT_DIR = ROOT / "reports" / "phase104_logs"
REG_PATH = ROOT / "reports" / "v3_forward_registration.json"
COUNTS_PATH = OUT_DIR / "forward_counts.json"
RESULT_PATH = OUT_DIR / "forward.json"
STARTED_PATH = OUT_DIR / "forward_started.json"
PRE_BACKFILL_PATH = OUT_DIR / "pre_backfill.json"
LEDGER_MARK = "phase104 Forward 段2 の開始の行"
ACCEPT_MARK = "phase104 指紋の不一致の受け入れ"
FIXED_FILES = ("config/model_v3.json", "config/model_v2.json", "config/betting_rules.json", "reports/phase29_logs/tune_v2.json",
               "uv.lock")


# ---- 登録 ---------------------------------------------------------------------------------------------
def project_modules() -> list[Path]:
    """読み込んだプロジェクトの中のモジュールのファイル(.venv は除く)。"""
    out = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if not f:
            continue
        p = Path(f).resolve()
        if p.suffix == ".py" and ROOT in p.parents and ".venv" not in p.parts and "tests" not in p.parts:
            out.add(p)
    return sorted(out)


def _rel(p) -> str:
    p = Path(p)
    return (p if p.is_absolute() else ROOT / p).resolve().relative_to(ROOT).as_posix()


def file_hashes(paths) -> dict[str, str | None]:
    """相対パス → sha256(改行コードをそろえる)。"""
    return {_rel(p): t3._sha(ROOT / _rel(p)) for p in paths}


def current_state() -> dict:
    mods = file_hashes(project_modules())
    return {"modules": mods, "fixed_files": file_hashes(FIXED_FILES), "python": platform.python_version(), "spec": SPEC}


def head() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def dirty(paths) -> list[str]:
    out = subprocess.run(["git", "status", "--porcelain", "--", *paths], cwd=ROOT, capture_output=True, text=True).stdout
    return [x for x in out.split("\n") if x.strip()]


def warm_up() -> None:
    """段1・段2 の計算の経路を一度通して、途中で読み込むモジュールも登録に入れる(期間の前なので対象は 0 件、成績は無い)。"""
    _prepare()
    load_v3()
    m2.load_artifact()
    digest_check()
    vf.boot_ratio([0.0, 0.0], [1, 1], ["a", "b"], n_boot=10)
    lq = np.log(np.array([0.5, 0.5]))
    vf.crossfit_mix([(lq, lq, 0)] * 5, ["d1", "d2", "d3", "d4", "d5"])


def register(path: Path = REG_PATH, now=lambda: datetime.now(JST)) -> dict:
    if path.exists():
        raise SystemExit(f"{path.name} があるので止める(登録は 1 回)")
    if now().date() >= date.fromisoformat(SPEC["period"][0]):
        raise SystemExit("開始日の当日以降は登録しない(開始日を書き直してから)")
    warm_up()
    st = current_state()
    d = dirty(list(st["modules"]) + list(FIXED_FILES))
    if d:
        raise SystemExit(f"登録の対象に未コミットの変更がある: {d}")
    reg = {"note": "phase104 v3 の Forward の登録。この後に変えない(変えるなら 3.2 の変更としてユーザーの承認)",
           "registered_at": now().isoformat(timespec="seconds"), "head": head(), **st}
    path.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


def verify(path: Path = REG_PATH, state: dict | None = None, hash_fn=None) -> list[str]:
    """登録と違う項目(空なら一致)。HEAD は指紋の自動のコミットで進むので比べない。
    登録の一覧のモジュールは、読み込んでいなくても今のファイルをハッシュして比べる(hash_fn は相対パス → sha256、既定は今のファイル)。"""
    if not path.exists():
        return ["登録のファイルが無い"]
    reg = json.loads(path.read_text(encoding="utf-8"))
    st = state or current_state()
    hash_fn = hash_fn or (lambda k: t3._sha(ROOT / k))
    bad = []
    for k in ("fixed_files", "python", "spec"):
        if reg[k] != json.loads(json.dumps(st[k])):
            bad.append(k)
    extra = sorted(set(st["modules"]) - set(reg["modules"]))
    if extra:
        bad.append(f"登録に無いモジュール: {extra}")
    changed = sorted(k for k, h in reg["modules"].items() if hash_fn(k) != h)
    if changed:
        bad.append(f"変わったモジュール: {changed}")
    return bad


# ---- H1 の人気 ----------------------------------------------------------------------------------------
def h1_rows(conn: sqlite3.Connection, race_ids: list[str]) -> dict[str, dict]:
    """race_id → 採った予想の行 {prediction_id, odds_as_of, odds: {horse_id: オッズ}}。"""
    out: dict[str, dict] = {}
    for i in range(0, len(race_ids), 500):
        part = race_ids[i:i + 500]
        q = (f"SELECT race_id, prediction_id, predicted_at, odds_as_of, odds_json, probs_json FROM predictions "
             f"WHERE race_id IN ({','.join('?' * len(part))}) AND is_primary = 1 AND pre_race_flag = 'auto' "
             "AND odds_source = 'netkeiba' AND odds_json IS NOT NULL AND COALESCE(odds_status, '') != 'final'")
        for rid, pid, pat, asof, oj, pj in conn.execute(q, part):
            key = (asof or "", pat or "", pid)
            if rid in out and out[rid]["key"] >= key:
                continue
            by_name = json.loads(oj)
            names = {v.get("name"): hid for hid, v in json.loads(pj or "{}").items() if isinstance(v, dict)}
            odds = {names[n]: float(o) for n, o in by_name.items() if n in names and o is not None}
            out[rid] = {"key": key, "prediction_id": pid, "odds_as_of": asof, "predicted_at": pat, "odds": odds}
    return out


def _ts(s: str | None, what: str) -> datetime:
    """タイムゾーン付きの時刻。無い・読めない時は止める(黙って除外しない。レビュー 4)。"""
    try:
        t = datetime.fromisoformat(s or "")
    except ValueError as exc:
        raise SystemExit(f"{what} の時刻が読めない: {s!r}") from exc
    if t.tzinfo is None:
        raise SystemExit(f"{what} の時刻にタイムゾーンが無い: {s!r}")
    return t


def journal_post_times(days, log_dir: Path = JRA_LIVE_LOG) -> dict[int, str]:
    """prediction_id → post_time。jra_live が予想のときに書いた記録の行(同じ prediction_id は最初の行)。"""
    out: dict[int, str] = {}
    for day in sorted(set(days)):
        p = log_dir / f"{day}.jsonl"
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            pid = r.get("prediction_id")
            if pid is not None and r.get("post_time") and pid not in out:
                out[pid] = r["post_time"]
    return out


def digest_ids(path: Path = od.OUT) -> dict[str, set[int]]:
    """開催日 → 指紋(recorded の行)に入っている prediction_id の集合。"""
    out: dict[str, set[int]] = {}
    for x in od.read_lines(path):
        if x["status"] == "recorded":
            out.setdefault(x["date"], set()).update(r[0] for r in x["rows"])
    return out


def popularity(odds: dict[str, float], numbers: dict[str, int]) -> dict[str, tuple[int, float]]:
    ranked = sorted(odds, key=lambda k: (odds[k], numbers.get(k, 99)))
    return {k: (i + 1, odds[k]) for i, k in enumerate(ranked)}


def h1_override(rows2: list, h1: dict[str, dict], post_of: dict[int, str] | None = None,
                digest: dict[str, set[int]] | None = None) -> tuple[dict, dict[str, str]]:
    """(race_id, horse_id) → (人気, オッズ) と、作れなかったレースの理由(SPEC の exclusion の順で 1 つ)。
    対象の馬は v2 の行の出走馬(取消を除く)。post_of・digest を渡すと SPEC の h1_guards も確かめる(段1・段2 は必ず渡す)。"""
    over, why = {}, {}
    for r in rows2:
        got = h1.get(r.race_id)
        if got is None:
            why[r.race_id] = "h1_no_row"
            continue
        odds = {k: got["odds"].get(k) for k in r.keys}
        if any(o is None or o <= 0 for o in odds.values()):
            why[r.race_id] = "h1_incomplete"
            continue
        pid = got["prediction_id"]
        if post_of is not None:
            pt = post_of.get(pid)
            if not pt:
                why[r.race_id] = "h1_no_post_time"
                continue
            if _ts(got["predicted_at"], f"predictions {pid} の predicted_at") > _ts(pt, f"jra_live {pid} の post_time") - CUTOFF:
                why[r.race_id] = "h1_after_cutoff"
                continue
        if digest is not None and pid not in digest.get(r.date, set()):
            why[r.race_id] = "h1_not_in_digest"
            continue
        for k, v in popularity(odds, r.horse_numbers).items():
            over[(r.race_id, k)] = v
    return over, why


# ---- 行 ------------------------------------------------------------------------------------------------
ENTRIES_SQL = "FROM entries WHERE race_id=?"  # jockey_lore.load がそのレースの出走馬を読む問い合わせ(phase78 の固定のファイルなので変えない)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class OverrideConn:
    """jockey_lore.load の entries の行の win_odds(7 番目)・popularity(8 番目)を (race_id, horse_id) ごとに置き換える。
    jockey_lore.py は phase78 段B の固定のハッシュに入るので変えず、読む側で差し替える(phase104 K1)。"""

    def __init__(self, conn, override: dict):
        self.conn, self.override = conn, override

    def execute(self, sql, args=()):
        cur = self.conn.execute(sql, args)
        if ENTRIES_SQL not in sql or "popularity" not in sql:
            return cur
        rid = args[0]
        out = []
        for e in cur.fetchall():
            v = self.override.get((rid, e[0]))
            out.append(e if v is None else (*e[:7], v[1], v[0]))
        return _Rows(out)


def lore_with(conn, end: str, override: dict) -> dict:
    """経験則の当てはまり。override(空なら確定オッズ)をそのレースの人気・オッズに使う。"""
    return v3f.lore_flags(OverrideConn(conn, override) if override else conn, end)


def attach(rows: list, lore: dict, ped: dict) -> list:
    """v2 の 41 個の後ろに経験則・血統・馬場の群(full では使わないので既定の値)を足した行の写し。"""
    nl, npd = len(v3f.LORE_FEATURES), len(v3f.PED_FEATURES)
    fields = m2.RaceRow.__dataclass_fields__
    out = []
    for r in rows:
        c = m2.RaceRow(**{k: v for k, v in r.__dict__.items() if k in fields})
        extra = [np.concatenate([lore.get((r.race_id, k), np.zeros(nl)), ped.get((r.race_id, k), np.r_[np.zeros(npd - 1), 1.0]),
                                 v3f.GOING_DEFAULT]) for k in r.keys]
        c.X = np.hstack([r.X, np.array(extra)])
        out.append(c)
    return out


def v3_rows(override: dict) -> tuple[list, list, dict]:
    """期間の中の v3 の行 (H1 の人気の版, 確定オッズの人気の版, 血統の表 {horse_id: (父, 母父)})。"""
    start, end = SPEC["period"]
    conn = hist_recheck.union_connection()
    base = [r for r in m2.build_dataset(conn, HorseRaceAdvisor().score) if start <= r.date <= end]
    pedigree = v3f.load_pedigree()
    ped = v3f.pedigree_features(conn, end, pedigree)
    return attach(base, lore_with(conn, end, override), ped), attach(base, lore_with(conn, end, {}), ped), pedigree


def v2_rows() -> list:
    """主の v2 の行: 運用・学習と同じく keiba.db だけで作る(本番の影と同じ条件)。"""
    start, end = SPEC["period"]
    conn = sqlite3.connect(f"file:{hist_recheck.MAIN_DB.as_posix()}?mode=ro", uri=True)
    return [r for r in m2.build_dataset(conn, HorseRaceAdvisor().score) if start <= r.date <= end]


def v2_rows_union() -> list:
    """副 S-u の v2 の行: v3 と同じ結合 DB で作る(係数は同じ。履歴の深さだけが違う)。"""
    start, end = SPEC["period"]
    conn = hist_recheck.union_connection()
    return [r for r in m2.build_dataset(conn, HorseRaceAdvisor().score) if start <= r.date <= end]


def union_pairs(pairs: list, rows_union: list) -> tuple[dict, dict]:
    """race_id → 結合 DB の v2 の行(主の対の v3 の行と馬の集合が一致する物だけ)と、件数。"""
    by = {r.race_id: r for r in rows_union}
    got, mismatch, missing = {}, 0, 0
    for a, _ in pairs:
        u = by.get(a.race_id)
        if u is None:
            missing += 1
        elif set(u.keys) != set(a.keys):
            mismatch += 1
        else:
            got[a.race_id] = u
    return got, {"paired": len(got), "keys_mismatch": mismatch, "missing": missing}


def ped_coverage(pairs: list, pedigree: dict) -> dict:
    """対象の馬のうち血統の表(status = ok)にある割合。"""
    horses = {(a.race_id, k) for a, _ in pairs for k in a.keys}
    n = len(horses)
    have = sum(1 for _, k in horses if k in pedigree)
    return {"horses": n, "with_pedigree": have, "share": (have / n) if n else None}


def load_v3() -> tuple[m2.ConditionalLogit, dict]:
    d = json.loads((ROOT / "config" / "model_v3.json").read_text(encoding="utf-8"))
    return m2.ConditionalLogit(**d["model"]), d["calibration"]


def digest_check(path: Path = od.OUT, db: Path = od.KEIBA_DB) -> dict:
    """期間の中の各開催日の指紋を作り直して照合する(記録した prediction_id の行だけ)。"""
    start, end = SPEC["period"]
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    days, bad, changed = 0, [], []
    for x in od.read_lines(path):
        if not (start <= x["date"] <= end):
            continue
        if x["status"] == "changed":
            changed.append(x["date"])
            continue
        days += 1
        if od.digest(od.rows_for(conn, x["date"], [r[0] for r in x["rows"]])) != x["digest"]:
            bad.append(x["date"])
    return {"days_recorded": days, "mismatch_days": bad, "changed_marks": changed}


def _prepare() -> dict:
    """段1・段2 で共通: 行・対象・除外。成績は使わない。"""
    r2 = v2_rows()
    main = sqlite3.connect(f"file:{hist_recheck.MAIN_DB.as_posix()}?mode=ro", uri=True)
    h1 = h1_rows(main, [r.race_id for r in r2])
    dig = digest_ids()
    over, why = h1_override(r2, h1, journal_post_times({r.date for r in r2}), dig)
    r3_h1, r3_conf, pedigree = v3_rows(over)
    pairs, match = t3.pair_rows(r3_h1, r2)
    conf_by = {r.race_id: r for r in r3_conf}
    excluded = {a.race_id: why[a.race_id] for a, _ in pairs if a.race_id in why}
    usable = [(a, b) for a, b in pairs if a.race_id not in excluded]
    no_conf = [a.race_id for a, _ in usable if a.race_id not in conf_by or set(conf_by[a.race_id].keys) != set(a.keys)]
    if no_conf:
        raise SystemExit(f"確定オッズの人気の版の行が主と合わないレースがある: {no_conf[:20]}")
    union_by, union_counts = union_pairs(usable, v2_rows_union())
    h1_odds: dict[str, dict[str, float]] = {}
    for (rid, k), v in over.items():
        h1_odds.setdefault(rid, {})[k] = v[1]
    return {"pairs": usable, "conf": conf_by, "match": match, "excluded": excluded, "n_target": len(pairs),
            "h1_ids": {rid: h1[rid]["prediction_id"] for rid in h1}, "h1_odds": h1_odds,
            "days_without_digest": sorted({a.date for a, _ in pairs} - set(dig)),
            "union": union_by, "union_counts": union_counts, "ped_coverage": ped_coverage(usable, pedigree)}


def _common_guards(today: date | None = None) -> None:
    if (today or datetime.now(JST).date()) <= date.fromisoformat(SPEC["period"][1]):
        raise SystemExit("期間の終わり(2027-03-31)の前は動かさない(途中で見ない)")
    bad = verify()
    if bad:
        raise SystemExit(f"登録と違う: {bad}")
    reg = json.loads(REG_PATH.read_text(encoding="utf-8"))
    d = dirty(list(reg["modules"]) + list(FIXED_FILES))
    if d:
        raise SystemExit(f"未コミットの変更がある: {d}")


def fingerprint(path: Path = PRE_BACKFILL_PATH) -> dict:
    """段1 の前(血統の取得の前)に DB の指紋を記録する(成績は出さない。1 回だけ)。"""
    if path.exists():
        raise SystemExit(f"{path.name} があるので止める(1 回だけ)")
    out = {"note": "phase115 E。backfill_pedigree の前の DB の指紋(段1 の指紋と並べて記録する)",
           "created_at": datetime.now(JST).isoformat(timespec="seconds"), "head": head(), "db": t3.db_fingerprint()}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def counts() -> dict:
    if COUNTS_PATH.exists():
        raise SystemExit(f"{COUNTS_PATH.name} があるので止める(段1 は 1 回)")
    _common_guards()
    p = _prepare()
    reasons: dict[str, int] = {}
    for v in p["excluded"].values():
        reasons[v] = reasons.get(v, 0) + 1
    pre = json.loads(PRE_BACKFILL_PATH.read_text(encoding="utf-8"))["db"] if PRE_BACKFILL_PATH.exists() else None
    out = {"note": "phase104 段1。件数・欠け・照合だけ(成績は出さない)", "created_at": datetime.now(JST).isoformat(timespec="seconds"),
           "head": head(), "match": p["match"], "target": p["n_target"], "usable": len(p["pairs"]), "excluded": reasons,
           "exclude_share": (len(p["excluded"]) / p["n_target"]) if p["n_target"] else None,
           "days": len({a.date for a, _ in p["pairs"]}), "digest": digest_check(), "days_without_digest": p["days_without_digest"],
           "union_v2": p["union_counts"], "ped_coverage": p["ped_coverage"],
           "state": current_state(),
           "db": t3.db_fingerprint(), "db_before_backfill": pre}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    COUNTS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def judge(theta: dict, exclude_share: float | None) -> str:
    if exclude_share is None or exclude_share > SPEC["exclude_cap"]:
        return "判定できない(除外の割合が上限を超えた・対象が無い)"
    if theta["lo"] > 0 and theta["point"] >= SPEC["m"]:
        return "採用の基準を満たす"
    return "採用の基準を満たさない(A1 を続ける)"


def digest_block(counts_doc: dict, accept: bool, ledger_text: str) -> list[str]:
    """段1 の指紋に不一致があれば、その日の一覧(空なら続けてよい)。受け入れは台帳の行と --accept-digest の両方が要る。"""
    dig = counts_doc.get("digest") or {}
    bad = sorted(set(dig.get("mismatch_days") or []) | set(dig.get("changed_marks") or []))
    if not bad:
        return []
    if not accept:
        raise SystemExit(f"段1 の指紋に不一致がある: {bad}(台帳に『{ACCEPT_MARK}』の行を書いてから --accept-digest で 1 回)")
    if ACCEPT_MARK not in ledger_text:
        raise SystemExit(f"台帳に受け入れの行({ACCEPT_MARK})が無い")
    return bad


def market_theta(cases3: list, cases2: list, dates: list) -> dict:
    """市場 + モデルの交差当てはめ(段2 の S3 と同じ)。θ = mix_v2 − mix_v3(正 = v3 が良い)。"""
    if len(set(dates)) < vf.N_FOLDS:
        return {"races": len(cases3), "note": "開催日が折の数より少ないので計算しない"}
    mix3, prm3 = vf.crossfit_mix(cases3, dates)
    mix2, prm2 = vf.crossfit_mix(cases2, dates)
    lm3 = np.array([vf.win_ll(p, c[2]) for p, c in zip(mix3, cases3)])
    lm2 = np.array([vf.win_ll(p, c[2]) for p, c in zip(mix2, cases2)])
    lq = np.array([vf.win_ll(np.exp(c[0]), c[2]) for c in cases3])
    r = vf.negate(vf.boot_ratio(lm3 - lm2, np.ones(len(lm3)), dates))
    return {"races": len(cases3), "params_v3(a,b)_by_fold": prm3, "params_v2(a,b)_by_fold": prm2,
            "mean_logloss_market": float(lq.mean()), "mean_logloss_mix_v3": float(lm3.mean()), "mean_logloss_mix_v2": float(lm2.mean()),
            "θ 勝ち(mix_v2 − mix_v3)": {**r, "axis1": vf.axis1(r)}}


def run(retry: bool = False, accept_digest: bool = False) -> dict:
    if RESULT_PATH.exists():
        raise SystemExit(f"{RESULT_PATH.name} があるので止める(1 回だけ)")
    if STARTED_PATH.exists():
        st = json.loads(STARTED_PATH.read_text(encoding="utf-8"))
        if not retry or st.get("retries", 0) >= 1:
            raise SystemExit("前の段2 が途中で落ちている。ユーザーの確認の後に --retry で 1 回だけ")
    elif retry:
        raise SystemExit("--retry は段2 が途中で落ちたときだけ")
    if not COUNTS_PATH.exists():
        raise SystemExit("段1(counts)が無い")
    ledger = t3.LEDGER.read_text(encoding="utf-8")
    if LEDGER_MARK not in ledger:
        raise SystemExit(f"台帳に開始の行({LEDGER_MARK})が無い")
    _common_guards()
    c = json.loads(COUNTS_PATH.read_text(encoding="utf-8"))
    accepted = digest_block(c, accept_digest, ledger)
    if json.loads(json.dumps(t3.db_fingerprint())) != c["db"]:
        raise SystemExit("DB が段1 と違う")
    p = _prepare()
    if len(p["pairs"]) != c["usable"]:
        raise SystemExit("対象の件数が段1 と違う")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    STARTED_PATH.write_text(json.dumps({"started_at": datetime.now(JST).isoformat(timespec="seconds"), "retries": int(retry)}),
                            encoding="utf-8")
    v3m, c3 = load_v3()
    art = m2.load_artifact()
    v2m, c2 = m2.model_from_artifact(art), art.calibration
    names = t3.VARIANTS["full"]
    L = {"v3": [], "v2": [], "v3_conf": []}
    dates = []
    for r3, r2 in p["pairs"]:
        keys = r3.keys
        w = next(n for n, k in enumerate(keys) if r3.finish[k] == 1)
        j2 = [r2.keys.index(k) for k in keys]
        rc = p["conf"][r3.race_id]
        jc = [rc.keys.index(k) for k in keys]
        x3 = t3.subset([r3], names)[0].X
        xc = t3.subset([rc], names)[0].X[jc]
        _, p3 = t3._probs(v3m, x3, c3["tau"])
        _, pc = t3._probs(v3m, xc, c3["tau"])
        raw2 = v2m.win_probabilities(r2.X)
        t2 = apply_temperature(dict(enumerate(raw2.tolist())), c2["tau"])
        p2 = np.array([t2[j] for j in j2])
        for k, pr in (("v3", p3), ("v2", p2), ("v3_conf", pc)):
            L[k].append(vf.win_ll(pr, w))
        dates.append(r3.date)
    A = {k: np.array(v) for k, v in L.items()}

    def theta(a, b, dts=dates):
        r = vf.negate(vf.boot_ratio(a - b, np.ones(len(a)), dts))
        return {**r, "axis1": vf.axis1(r)}

    primary = theta(A["v3"], A["v2"])
    # ---- 副(判定に使わない。主の計算の後に、同じ対の行から) ----
    Lu, Lu3, Lu2, du = [], [], [], []           # S-u: 結合 DB の v2 と、同じレースの v3・v2
    m_h1_3, m_h1_2, m_f_3, m_f_2, dm_h1, dm_f = [], [], [], [], [], []  # S-m: 市場 + モデル
    for i, (r3, r2) in enumerate(p["pairs"]):
        keys = r3.keys
        w = next(n for n, k in enumerate(keys) if r3.finish[k] == 1)
        x3 = t3.subset([r3], names)[0].X
        _, p3 = t3._probs(v3m, x3, c3["tau"])
        raw2 = v2m.win_probabilities(r2.X)
        t2 = apply_temperature(dict(enumerate(raw2.tolist())), c2["tau"])
        p2 = np.array([t2[r2.keys.index(k)] for k in keys])
        u = p["union"].get(r3.race_id)
        if u is not None:
            rawu = v2m.win_probabilities(u.X)
            tu = apply_temperature(dict(enumerate(rawu.tolist())), c2["tau"])
            pu = np.array([tu[u.keys.index(k)] for k in keys])
            Lu.append(vf.win_ll(pu, w))
            Lu3.append(A["v3"][i])
            Lu2.append(A["v2"][i])
            du.append(r3.date)
        lp3, lp2 = np.log(np.clip(p3, vf.EPS, 1)), np.log(np.clip(p2, vf.EPS, 1))
        h1o = p["h1_odds"].get(r3.race_id, {})
        oh = [h1o.get(k) for k in keys]
        if all(o and o > 0 for o in oh):
            q = np.array([1.0 / o for o in oh])
            lq = np.log(q / q.sum())
            m_h1_3.append((lq, lp3, w))
            m_h1_2.append((lq, lp2, w))
            dm_h1.append(r3.date)
        of = [r2.win_odds.get(k) for k in keys]
        if all(o and o > 0 for o in of):
            q = np.array([1.0 / o for o in of])
            lq = np.log(q / q.sum())
            m_f_3.append((lq, lp3, w))
            m_f_2.append((lq, lp2, w))
            dm_f.append(r3.date)
    Au, Au3, Au2 = np.array(Lu), np.array(Lu3), np.array(Lu2)
    secondary = {
        "S-c 経験則の人気を確定オッズで作った θ(v2 − v3_conf)": theta(A["v3_conf"], A["v2"]),
        "S-u 結合 DB の v2": ({"races": len(du), "θ(v2_union − v3)": theta(Au3, Au, du), "θ 履歴の深さ(v2_union − v2)": theta(Au, Au2, du),
                                "mean_logloss_win_v2_union": float(Au.mean())} if len(du) else {"races": 0}),
        "S-m 市場 + モデル(市場 = H1 の発走前オッズ)": market_theta(m_h1_3, m_h1_2, dm_h1),
        "S-m 市場 + モデル(市場 = 確定オッズ、参考)": market_theta(m_f_3, m_f_2, dm_f),
    }
    late = verify()  # 計算の途中で登録に無いモジュールを読み込んでいれば、結果を書かずに止める(D20 と同じ考え)
    if late:
        raise SystemExit(f"計算の後に登録と違う: {late}(結果は書いていない)")
    decision = judge(primary, c["exclude_share"])
    out = {"note": "phase104 段2。Forward の判定(1 回)。θ = v2 − v3(正 = v3 が良い)", "created_at": datetime.now(JST).isoformat(timespec="seconds"),
           "head": head(), "retry": retry, "races": len(dates), "days": len(set(dates)), "exclude_share": c["exclude_share"],
           "primary(θ = v2 − v3、H1 の人気)": primary, "decision": decision,
           "wording": SPEC["wording_not_adopted"] if decision.startswith("採用の基準を満たさない") else decision,
           "power": SPEC["power"], "adoption_meaning": SPEC["adoption_meaning"],
           "digest_mismatch_accepted": accepted, "ped_coverage": c.get("ped_coverage"),
           "secondary(判定に使わない)": secondary,
           "mean_logloss_win": {k: float(v.mean()) for k, v in A.items()}, "spec": SPEC}
    RESULT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else ""
    if mode == "register":
        print(json.dumps({k: v for k, v in register().items() if k != "modules"}, ensure_ascii=False, indent=1))
    elif mode == "verify":
        bad = verify()
        print(json.dumps({"ok": not bad, "differences": bad}, ensure_ascii=False))
        return 0 if not bad else 1
    elif mode == "fingerprint":
        print(json.dumps({k: v for k, v in fingerprint().items() if k != "db"}, ensure_ascii=False, indent=1))
    elif mode == "counts":
        print(json.dumps({k: v for k, v in counts().items() if k not in ("state", "db", "db_before_backfill")}, ensure_ascii=False, indent=1))
    elif mode == "run":
        print(json.dumps(run(retry="--retry" in argv, accept_digest="--accept-digest" in argv), ensure_ascii=False, indent=1, default=float))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
