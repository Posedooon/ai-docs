"""phase314 予想1 を直した別の版の部品(設計 reports/phase314_a1_fixed_shadow_design.md 2 章)。画面には出さない。

腕は 3 つ。どれも本番の cli.predict_race を朝の予想(T3)と同じ引数で呼ぶ(scripts/oddscap/morning.py:155-156)。
  current: 今の決まり(凍結の線と温度・前処理なし)。作りの対照として T3 の行と毎レース照らす。
  fixed:   直した版。直しの 1 = 渡す履歴の写しで取消を外し中止を最下位(時計は空)、直しの 2 = 当て直した線と温度を rules で渡す、
           直しの 3 = このプロセスの中だけ FeatureHistory.get_features の騎手名を DB の書き方にそろえる。
  window:  窓の対照(候補に数えない)。前処理と騎手名は今のまま、線と温度だけ凍結を作った手順で同じ窓に当て直した物。
cli.py と凍結のファイルは変えない。1 つのプロセスで動かす腕は 1 つ(a1_fixed_shadow.py が腕ごとに子のプロセスを起こす)。
結果(着順・払戻)を読むのは settle_win だけで、判断の時に 1 回呼ぶ(数えの道具は呼ばない)。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import zlib
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "a1_fixed_shadow.json"
REFIT = ROOT / "config" / "phase314_refit.json"
REG = ROOT / "reports" / "phase314_logs" / "registration.json"
ARMS = ("current", "fixed", "window")
REFIT_ARMS = ("fixed", "window")
PROB_TOL = 1e-9
RULES_DROPPED = "用のため"  # cli.py:251 の notice(rules の weights が合わず捨てられた)
JST = timezone(timedelta(hours=9))
_VERDICT = re.compile(r"verdict='([^']*)'")
# 版の印に入れる自分の部品(設計 2 章「記録」)。cli.py 全体は入れない(予想1 と関係の無い直しで全部外れるため)
OWN_FILES = ("scripts/a1_fixed_parts.py", "scripts/a1_fixed_shadow.py", "scripts/phase314_refit.py", "config/a1_fixed_shadow.json",
             "config/phase314_refit.json", "src/keiba_ai/results_rules.py", "src/keiba_ai/jockey_names.py")


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def own_shas(root: Path = ROOT) -> dict:
    return {f: sha_file(root / f) for f in OWN_FILES}


class _Replay:
    """保存済みの出馬表の本文を返す取り手(外へ取りに行かない)。"""

    def __init__(self, text: str):
        self.text = text

    def get(self, url):
        return type("R", (), {"text": self.text})()


# ---- 直しの 1: 取消・中止を馬ごとに(写しの前処理) ----------------------------------------------
def preprocess_history(conn: sqlite3.Connection) -> dict:
    """履歴の写しを書き換える(元の keiba.db には触らない。渡すのはメモリの写し)。順は崩さない:
    1. 着順が全頭空のレース(取り込み前)はそのまま(build_feature_history が丸ごと飛ばす。欠けを最下位にしない)。
    2. 残りのレースで取消・除外(results_rules.is_scratched = 着順もオッズも空)の行を消す → 頭数から外れる。
    3. 着順が空の残りの行(競走中止。失格もここに入る見込み)は着順 = 残りの頭数(最下位、phase311 と同じ)・時計を空にする。
       通過順はそのまま(phase311 と同じ。予想1 の重みに脚質は無いので ◎ と判定には効かない)。"""
    from keiba_ai.results_rules import is_scratched

    with_result = {r[0] for r in conn.execute("SELECT DISTINCT race_id FROM entries WHERE finish_position IS NOT NULL")}
    stats = {"scratched_rows": 0, "stopped_rows": 0, "stopped_with_time": 0, "races": 0, "all_empty_rows": 0}
    stopped: dict[str, list[int]] = {}
    touched: set[str] = set()
    rows = conn.execute("SELECT rowid, race_id, finish_position, win_odds, time FROM entries WHERE finish_position IS NULL").fetchall()
    for rowid, rid, fin, odds, t in rows:
        if rid not in with_result:
            stats["all_empty_rows"] += 1
            continue
        touched.add(rid)
        if is_scratched(fin, odds):
            conn.execute("DELETE FROM entries WHERE rowid=?", (rowid,))
            stats["scratched_rows"] += 1
        else:
            stopped.setdefault(rid, []).append(rowid)
            stats["stopped_rows"] += 1
            stats["stopped_with_time"] += t is not None
    for rid, rowids in stopped.items():
        n = conn.execute("SELECT COUNT(*) FROM entries WHERE race_id=?", (rid,)).fetchone()[0]
        conn.executemany("UPDATE entries SET finish_position=?, time=NULL WHERE rowid=?", [(n, r) for r in rowids])
    stats["races"] = len(touched)
    conn.commit()
    return stats


# ---- 直しの 3: 騎手名の鍵(このプロセスの中だけ) --------------------------------------------------
@contextmanager
def jockey_key_patch():
    """予想1 の材料を引くときだけ、出馬表の騎手名を DB の書き方(phase265 の db_jockey_name)にそろえる。
    model_v2 なし・scenarios なし・simulate なしの呼び方では、get_features を呼ぶのは cli.py:381 だけ。抜けるときに必ず戻す。"""
    from keiba_ai.features import FeatureHistory
    from keiba_ai.jockey_names import db_jockey_name

    orig = FeatureHistory.get_features

    def get_features(self, horse_id, jockey_name, *args, **kwargs):
        return orig(self, horse_id, db_jockey_name(jockey_name), *args, **kwargs)

    FeatureHistory.get_features = get_features
    try:
        yield
    finally:
        FeatureHistory.get_features = orig


# ---- 直しの 2: 線と温度 -----------------------------------------------------------------------------
def load_refit(path: Path = REFIT) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def refit_rules(arm: str, refit: dict):
    """当て直しの出力から BettingRules。β は rules.beta に入れる(cli.py:256-259 で calibration より先に使われる)。"""
    from keiba_ai.recommend import BettingRules

    a = refit["arms"][arm]
    return BettingRules(skip_cutoff=a["skip_cutoff"], grade_cutoffs=list(a["grade_cutoffs"]), beta=a["beta"], weights="general",
                        train_period=tuple(a["period"]), notes=[f"phase314 当て直し({arm})"])


def arm_rules(arm: str, refit: dict | None):
    """腕ごとの (rules, calibration)。current は T3 と同じく凍結の設定を読む(T3 は既定値で同じ物を読む)。"""
    if arm == "current":
        from keiba_ai.calibration import load_calibration, model_key_for
        from keiba_ai.recommend import load_rules, rules_path

        return load_rules(rules_path("general")), load_calibration(model_key_for("a1", "general"))
    if refit is None:
        raise ValueError(f"{arm}: 当て直しの出力 {REFIT.name} が無い")
    return refit_rules(arm, refit), None


def rules_view(rules, calibration) -> dict:
    """実際に渡した線と温度(行に残す。返り値からは β が読めないため)。"""
    beta = rules.beta if rules is not None and rules.beta is not None else (calibration.beta if calibration is not None else 1.0)
    return {"beta": beta, "skip_cutoff": getattr(rules, "skip_cutoff", None), "grade_cutoffs": getattr(rules, "grade_cutoffs", None),
            "weights": getattr(rules, "weights", None), "train_period": list(rules.train_period) if rules is not None and rules.train_period else None}


# ---- 腕 ----------------------------------------------------------------------------------------------
def _key(e: dict) -> str | None:
    return e.get("horse_id") or (str(e["horse_number"]) if e.get("horse_number") is not None else None)


def summarize(result: dict, pred) -> dict:
    if pred.finish is None or not pred.horse_scores:
        return {"status": "no_prediction", "notices": list(pred.notices or [])[:5]}
    sd, plan = pred.skip_decision, pred.plan_a
    ents = result["entries"]
    return {
        "status": "ok",
        "win": dict(pred.finish.win), "top3": dict(pred.finish.top3 or {}),
        "honmei": pred.horse_scores[0]["name"],
        "verdict": sd.verdict, "grade": sd.grade, "confidence": sd.confidence_score, "reasons": list(sd.reasons),
        "plan": None if plan is None else {"rule": plan.rule_key, "bets": [{"type": b.bet_type, "horses": list(b.horses)} for b in plan.bets]},
        "numbers": {_key(e): e.get("horse_number") for e in ents if _key(e)},
        "jockeys": {_key(e): e.get("jockey_name") for e in ents if _key(e)},
        "conditions": result["race"].get("conditions"),
        "rules_dropped": any(RULES_DROPPED in n for n in (pred.notices or [])),
    }


def predict_one(race_id: str, html: str, conn: sqlite3.Connection, day: str, *, rules, calibration, artifact) -> dict:
    """T3 と同じ呼び方(auto_fetch_odds=False・as_of・batch_race_date・model_v2 は採用しない印の物)+ rules と calibration を明示。"""
    from keiba_ai import cli
    from keiba_ai.cache import TwoStageCache

    result, pred = cli.predict_race(race_id, _Replay(html), TwoStageCache(sqlite3.connect(":memory:")), conn,
                                    auto_fetch_odds=False, as_of=day, model_v2=artifact, batch_race_date=day,
                                    rules=rules, calibration=calibration)
    return summarize(result, pred)


def run_arm(arm: str, conn: sqlite3.Connection, day: str, races: list[tuple[str, str]], *, rules, calibration, artifact) -> tuple[dict, dict | None]:
    """1 つの腕でその日のレースを予想する。conn はこの腕だけの写し(fixed はこの中で書き換える)。"""
    if arm not in ARMS:
        raise ValueError(arm)
    prep = preprocess_history(conn) if arm == "fixed" else None
    out: dict[str, dict] = {}
    with jockey_key_patch() if arm == "fixed" else nullcontext():
        for rid, html in races:
            try:
                out[rid] = predict_one(rid, html, conn, day, rules=rules, calibration=calibration, artifact=artifact)
            except Exception as exc:  # noqa: BLE001 - そのレースは欠け(理由を残して続ける)
                out[rid] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
            out[rid]["computed_at"] = now_iso()
    return out, prep


# ---- 朝の予想(T3)の行 -------------------------------------------------------------------------------
T3_COLS = ("morning_prediction_id", "race_id", "predicted_at", "shutuba_fetched_at", "shutuba_sha256", "post_time",
           "history_snapshot_sha256", "module_digest", "probs_json", "verdict", "status", "recompute_ok", "reason")


def t3_rows(odds: sqlite3.Connection, day: str) -> dict[str, dict]:
    """その日の T3 の行。レースごとに最初の ok の行(status=ok かつ recompute_ok=true、predicted_at の早い順。設計 2 章)。
    ok の行が無いレースは {"status": "no_ok_row", "reason": 最後の理由}。"""
    out: dict[str, dict] = {}
    q = f"SELECT {', '.join(T3_COLS)} FROM morning_predictions WHERE as_of=? ORDER BY predicted_at, morning_prediction_id"
    for row in odds.execute(q, (day,)).fetchall():
        r = dict(zip(T3_COLS, row))
        ok = r["status"] == "ok" and r["recompute_ok"] == "true"
        cur = out.get(r["race_id"])
        if cur is None or (cur.get("status") != "ok" and ok):
            out[r["race_id"]] = r if ok else {"race_id": r["race_id"], "status": "no_ok_row", "reason": r["reason"]}
        elif cur.get("status") != "ok":
            cur["reason"] = r["reason"]
    return out


def t3_body(odds: sqlite3.Connection, row: dict) -> str | None:
    """T3 が保存した出馬表の本文。sha が行と合わなければ None。"""
    got = odds.execute("SELECT body, sha256 FROM morning_shutuba WHERE race_id=? AND fetched_at=?",
                       (row["race_id"], row["shutuba_fetched_at"])).fetchone()
    if not got:
        return None
    html = zlib.decompress(got[0]).decode("utf-8")
    ok = hashlib.sha256(html.encode("utf-8")).hexdigest() == row["shutuba_sha256"] == got[1]
    return html if ok else None


def t3_view(row: dict) -> dict:
    """T3 の行から勝率・◎(勝率 1 位。同じ値は並びの順 = pipeline.build_race_prediction と同じ)・判定の言葉。"""
    win = json.loads(row["probs_json"])["win"]
    m = _VERDICT.search(row.get("verdict") or "")
    return {"win": win, "honmei": sorted(win, key=lambda k: win[k], reverse=True)[0] if win else None,
            "verdict": m.group(1) if m else None}


def compare_t3(cur: dict, t3: dict | None) -> str | None:
    """作りの対照(設計 2 章「比べる相手」)。合えば None、合わなければ理由。"""
    if t3 is None:
        return "no_t3"
    if cur.get("status") != "ok":
        return "no_prediction"
    if set(cur["win"]) != set(t3["win"]):
        return "keys"
    if cur["honmei"] != t3["honmei"]:
        return "honmei"
    if cur["verdict"] != t3["verdict"]:
        return "verdict"
    if max(abs(cur["win"][k] - t3["win"][k]) for k in cur["win"]) > PROB_TOL:
        return "prob"
    return None


# ---- 版の印: 小さな固定の出馬表で出した今の決まりの腕の出力のハッシュ -----------------------------------
PROBE_DAY = "2026-10-04"
PROBE_RACE = "202605040211"
J_LONG = ("ルメール", "▲今村聖奈", "Ｃデムーロ", "武豊", "川田将雅")


def probe_html() -> str:
    rows = "".join(f"""
    <tr class="HorseList">
      <td class="Waku Txt_C">{i}</td><td class="Umaban Txt_C">{i}</td>
      <td class="HorseInfo"><a href="https://db.netkeiba.com/horse/20230000{i:02d}">馬{chr(64 + i)}</a></td>
      <td class="Barei Txt_C">牡3</td><td class="Txt_C">55.0</td>
      <td class="Jockey"><a href="https://db.netkeiba.com/jockey/result/recent/0000{i}/">{J_LONG[i - 1]}</a></td>
      <td class="Trainer"><span class="Label2">栗東</span><a href="x">調教師</a></td>
      <td class="Weight"></td><td class="Txt_R Popular">---.-</td><td class="Popular Popular_Ninki Txt_C">**</td>
    </tr>""" for i in range(1, 6))
    return f"""<html><head><title>テスト特別 出馬表 | 2026年10月4日 東京11R</title></head><body>
  <div class="RaceName">テスト特別</div>
  <div class="RaceData01">15:45発走 / 芝1600m (左 A) / 天候:晴 / 馬場:良</div>
  <div class="RaceData02">4回 東京 2日目 サラ系３歳以上 オープン 5頭</div>
  <table class="Shutuba_Table">{rows}</table></body></html>"""


def probe_db() -> sqlite3.Connection:
    """合成の履歴(実データではない)。2 レース目に取消 1 頭(着順・オッズ空)と中止 1 頭(着順空・オッズあり・時計あり)、
    最後に着順が全頭空のレース(取り込み前)。騎手名は DB の書き方(印 + 3 文字まで)。"""
    from keiba_ai import storage
    from keiba_ai.jockey_names import db_jockey_name

    conn = sqlite3.connect(":memory:")
    storage.init_db(conn)
    days = ["2026-09-05", "2026-09-06", "2026-09-12", "2026-09-13", "2026-09-19", "2026-09-20", "2026-09-27"]
    for r, d in enumerate(days):
        rid = f"20260501{r + 1:02d}01"
        conn.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, direction, track_condition, conditions) "
                     "VALUES (?, ?, '05', '芝', 1600, '左', '良', 'オープン')", (rid, d))
        horses = [1, 2, 3, 4, 6] if r == 1 else [1, 2, 3, 4, 5]
        for slot, h in enumerate(horses):
            fin, odds, t = ((slot + r) % 5) + 1, 2.0 + slot, 95.0 + 0.3 * (((slot + r) % 5))
            if r == 1 and h == 3:
                fin, odds, t = None, None, None      # 取消
            if r == 1 and h == 6:
                fin, odds, t = None, 20.0, 99.9      # 中止(失格のように時計が残る形)
            conn.execute("INSERT INTO entries (race_id, horse_id, post_position, horse_number, horse_name, jockey_name, weight_carried, "
                         "finish_position, time, passing_order, win_odds) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (rid, f"20230000{h:02d}", slot + 1, slot + 1, f"馬{h}", db_jockey_name(J_LONG[(h + r) % 5]), 55.0,
                          fin, t, f"{slot + 1}-{slot + 1}", odds))
    conn.execute("INSERT INTO races (race_id, date, track_code, surface, distance_m, direction, track_condition, conditions) "
                 "VALUES ('202605010901', '2026-09-28', '05', '芝', 1600, '左', '良', 'オープン')")
    for slot in range(3):
        conn.execute("INSERT INTO entries (race_id, horse_id, horse_number, jockey_name, finish_position, win_odds) VALUES (?,?,?,?,?,?)",
                     ("202605010901", f"20230000{slot + 1:02d}", slot + 1, "武豊", None, 3.0 + slot))
    conn.commit()
    return conn


def probe_rules():
    from keiba_ai.recommend import BettingRules

    return BettingRules(skip_cutoff=0.30, grade_cutoffs=[0.6, 0.5, 0.4, 0.3], beta=3.0, weights="general")


def probe_digest() -> str:
    """今の決まりの腕を合成の入力で 1 回動かした出力のハッシュ。予想1 の経路(parser・features・model・betting・recommend・cli)
    のどこかが替われば変わる。設定のファイルは読まない(rules・calibration・model_v2 を明示)。"""
    out, _ = run_arm("current", probe_db(), PROBE_DAY, [(PROBE_RACE, probe_html())], rules=probe_rules(), calibration=None, artifact=None)
    o = out[PROBE_RACE]
    body = [o.get("status"), sorted((k, round(v, 12)) for k, v in o.get("win", {}).items()), o.get("honmei"), o.get("verdict"),
            o.get("grade"), o.get("plan")]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


# ---- 精算(判断の時に 1 回。設計 2 章「精算・区間」・3 章 Q6 = 確定の払戻) --------------------------------
def settle_win(honmei_number: int | None, entries: list[tuple], win_payouts: list[tuple]) -> dict:
    """◎ の単勝 100 円の精算。entries = [(馬番, 着順, 単勝オッズ)]、win_payouts = [(組, 払戻円/100円)](単勝の行だけ)。
    外す: 結果なし(行が無い・全頭の着順が空 = レースの中止を含む)・払戻の行なし・返還(◎ の取消・除外か出走表に無い)。
    ◎ の競走中止(着順空・オッズあり。失格も)は外れで 0 円。同着は足す。"""
    from keiba_ai.results_rules import is_scratched

    if not entries or all(f is None for _, f, _ in entries):
        return {"status": "excluded", "reason": "no_result"}
    if not win_payouts:
        return {"status": "excluded", "reason": "no_payout"}
    row = next((r for r in entries if r[0] == honmei_number), None) if honmei_number is not None else None
    if row is None or is_scratched(row[1], row[2]):
        return {"status": "excluded", "reason": "refund"}
    if row[1] is None:
        return {"status": "ok", "stake": 100, "ret": 0}
    return {"status": "ok", "stake": 100, "ret": sum(int(y) for c, y in win_payouts if str(c) == str(honmei_number))}


# ---- 数えに入れるか(判断の時と counts で同じ物を使う) ---------------------------------------------------
def is_jump(conditions: str | None) -> bool:
    from keiba_ai.model_v2 import is_jump_race

    return is_jump_race(conditions)


def countable(lines: dict[str, dict], reg: dict | None, own: dict | None = None) -> tuple[bool, str | None]:
    """1 レースの腕ごとの行 → 数えるか。数えるのは「count の期間・平地・今の決まりの腕が T3 と合う・直した腕が ok・
    両方とも発走前に計算・rules が捨てられていない・版の印が登録と合う」レースだけ。理由は数えの道具が件数で出す。"""
    cur, fix = lines.get("current"), lines.get("fixed")
    if cur is None or cur.get("status") == "no_t3":
        return False, "no_t3"
    if cur.get("phase") != "count":
        return False, f"phase_{cur.get('phase')}"
    if cur.get("match_t3") is not None:
        return False, f"current_{cur.get('match_t3')}"
    if fix is None or fix.get("out", {}).get("status") != "ok":
        return False, "fixed_missing" if fix is None else f"fixed_{fix.get('out', {}).get('status')}"
    if is_jump(cur["out"].get("conditions")):
        return False, "jump"
    if (cur.get("snapshot") or {}).get("sha256") != (fix.get("snapshot") or {}).get("sha256"):
        return False, "snapshot_mixed"     # 足りない腕を後の走りで足したとき、組の履歴の写しが違う回の物
    for ln in (cur, fix):
        if ln["out"].get("rules_dropped"):
            return False, "rules_dropped"
        if not ln.get("post_time") or not ln["out"].get("computed_at"):
            return False, "no_post_time"   # 発走前に計算したかを確かめられない
        if ln["out"]["computed_at"] >= ln["post_time"]:
            return False, "late"
    if reg is None:
        return False, "no_registration"   # 数えの期間なのに登録が無い・読めない
    for ln in (cur, fix):
        v = ln.get("version", {})
        if v.get("own") != reg.get("own_sha256") or v.get("probe") != reg.get("probe"):
            return False, "version"
    return True, None
