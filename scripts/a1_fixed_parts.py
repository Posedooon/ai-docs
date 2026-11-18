"""修正版の予想1(phase314)を計算するためのモジュール。画面には出さない。設計は reports/phase314_a1_fixed_shadow_design.md 2 章。
ファイル名の a1 は予想1、fixed は修正版、shadow は画面に出さずに裏で並べて記録すること。
予想1(今の中央の本命の予想。コードと設定は凍結中)を、同じレースで 3 つの方式で計算するための関数を集めた。
「本命の予想」は、中央競馬の検定と記録で使う予想のこと(predictions の is_primary が予想1)。「本命」は ◎ の馬の意味ではない。
中央の画面の印は、11/14 から予想2 が出している。
「凍結中」は reports/model_freeze.json の対象で、承認なしにはコードも設定も変えないこと。
  current = 現行方式(今の予想1 をそのまま計算)。
  fixed   = 修正方式(3 つの直しを入れた予想1)。
  window  = 比較方式(今と同じ手順のまま、基準値と係数 β だけを同じ過去の期間(修正方式と同じ 2021-01〜2023-12)で
            作り直した物。合否には使わない)。
並べる理由: 今使っている(凍結中の)基準値と係数 β は、4 場だけの keiba.db で作った。期間・場・履歴の深さが違うので、
  凍結中の値と比べても直しの効き目は分からない。そのため、直しを入れずに同じ期間で作り直した比較方式を並べて見る(設計 6 章)。
開催日ごとの記録のスクリプト(a1_fixed_shadow.py)と、基準値と係数の作り直しのスクリプト(phase314_refit.py)が使う。

言葉:
  見送りの基準値 = 自信スコアがこれ未満なら「見送り」にする値。
  自信スコア = 複勝に入る確率がいちばん高い馬の、その確率(7 頭以下は 2 着内に入る確率。recommend.confidence_score)。
  係数 β = 勝率の差の付き方を決める値(大きいほど上位の馬に確率が集まる)。
  買い・少額・見送りの区分 = 予想1 がレースごとに出す「買い」「少額」「見送り」の言葉(SkipDecision の verdict。設計書では「買い判定」)。
  最後の判定(合否) = 判定の対象のレースで、修正方式と現行方式の ◎ の単勝(全平地。確定の払戻)を比べ、
    修正版に入れ替える案を出すかを決めること(設計 1 章 Q3・Q4、3 章 Q6)。このモジュールの「判定」はこの意味だけ。
  判定の対象 = 最後の判定に使うレース(countable が決める)。
どの方式も、本番の cli.predict_race を、毎朝の本番の予想の記録(T3。7 時ごろに keiba_odds.db に出馬表のページと予想を保存)と
同じ引数で呼ぶ(scripts/oddscap/morning.py:155-156)。過去の成績は keiba.db のコピー(その開催日より前の行だけ。T3 と同じ作り方)で渡す。
  現行方式: 今使っている(凍結中の)見送りの基準値と係数 β を使う。コピーの書き換えはしない。
           本番との一致確認(現行方式の計算結果が T3 の記録と同じかを毎レース確かめる)に使う。
  修正方式: 直し 1 = 今は、着順の空いた馬が 1 頭でもいるレースを、過去の成績から丸ごと除いている。これをやめる。
                    渡すコピーで取消の馬だけを外し、中止の馬は最下位(時計は空)にして残す。
           直し 2 = 今使っている見送りの基準値と係数 β は、4 場だけの keiba.db で作った値(設計 6 章)。
                    直し 1 で過去の成績の扱いが変わるので、基準値と係数 β も同じ扱いで作り直す。そうしないと、
                    予想の計算と基準値を作ったときとで扱いが食い違う(設計 1 章 Q4)。作り直した値は rules で渡す。
           直し 3 = 今は出馬表の騎手名(例「ルメール」)のまま騎手の成績を引く。DB の書き方(減量の印 ▲ など + 3 文字まで。
                    例「ルメー」)と合わないので、名前の長い騎手の成績が引けていない。修正方式のプログラムの中だけ、
                    FeatureHistory.get_features に渡す騎手名を DB の書き方にそろえる。
  比較方式: コピーの書き換えはせず、騎手名も今のまま。基準値と係数 β だけを、凍結中の値を作ったときの手順で、
           修正方式と同じ期間から作り直す。
cli.py と凍結中のファイルは変えない。1 つのプログラムで動かす方式は 1 つ。a1_fixed_shadow.py が自分自身を arm サブコマンドで
方式ごとに別のプロセスとして起動する(これを「方式ごとに別々に起動するプログラム」と呼ぶ)。
結果(着順・払戻)を読むのは settle_win と、2 つの方式をまとめる settle_race だけ。最後の判定の時に 1 回だけ呼ぶ
(件数の集計 counts からは呼ばない)。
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
# cli.py:251 の知らせ「見送り・信頼度の基準は「{weights}」用のため、「{profile}」では使えません(確認できない)。」の一部。
# 渡した rules が別の種類の予想用(rules.weights が今の計算の種類と違う)だと、cli.py はその rules を捨てて計算する。
# そうなった行を見分けるのに使う。
RULES_DROPPED = "用のため"
JST = timezone(timedelta(hours=9))
_VERDICT = re.compile(r"verdict='([^']*)'")
# 修正版のファイルの sha(own_shas。版の確認用の値の 1 つ)に入れるファイル(設計 2 章「記録」)。
# cli.py 全体は入れない(予想1 と関係の無い修正でも値が変わり、全部の行が判定の対象から外れるため)
OWN_FILES = ("scripts/a1_fixed_parts.py", "scripts/a1_fixed_shadow.py", "scripts/phase314_refit.py", "config/a1_fixed_shadow.json",
             "config/phase314_refit.json", "src/keiba_ai/results_rules.py", "src/keiba_ai/jockey_names.py")


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def own_shas(root: Path = ROOT) -> dict:
    return {f: sha_file(root / f) for f in OWN_FILES}


class _Replay:
    """cli.predict_race に渡す、ページを返す部品。保存済みの出馬表のページの中身(HTML)を返し、外のサイトへは取りに行かない。"""

    def __init__(self, text: str):
        self.text = text

    def get(self, url):
        return type("R", (), {"text": self.text})()


# ---- 直し 1: 取消・中止を馬ごとに扱う(コピーの書き換え) ----------------------------------------------
def preprocess_history(conn: sqlite3.Connection) -> dict:
    """過去の成績のコピーを書き換える(元の keiba.db には触らない。渡すのはメモリ上のコピー)。次の順で行い、順を入れ替えない。
    1. 着順が全頭空のレース(結果の取り込み前)はそのまま残す。build_feature_history がレースごと除くので、空の着順を最下位にしない。
    2. 残りのレースで、取消・除外の行(results_rules.is_scratched = 着順もオッズも空)を消す。これで頭数から外れる。
    3. 着順が空の残りの行(競走中止。失格もここに入る見込み)は、次のとおりにする。
       ・着順 = 残りの頭数(最下位。予想1 の取消・中止の扱いの比べ(phase311)と同じ)
       ・時計 = 空
       ・通過順 = そのまま(phase311 と同じ)。予想1 の点数の重み(model.py の汎用の重み)に脚質の項目は無いので、
         通過順を直さなくても ◎ と買い・少額・見送りの区分は変わらない。"""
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


# ---- 直し 3: 騎手の成績を引くときの名前の書き方(修正方式のプログラムの中だけ) --------------------------
@contextmanager
def jockey_key_patch():
    """予想1 の予想の入力(特徴量)を引くときだけ、出馬表の騎手名(例「ルメール」)を DB の書き方
    (減量の印 ▲ など + 3 文字まで。例「ルメー」)にそろえる。そろえないと、名前の長い騎手の成績が引けない。
    騎手名の食い違いの直し(phase265)の db_jockey_name を使う。
    確率モデル v2 も追加の計算(scenarios・simulate)も使わない呼び方では、get_features を呼ぶのは cli.py:381 だけ。
    抜けるときに必ず元に戻す。"""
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


# ---- 直し 2: 見送りの基準値と係数 β ---------------------------------------------------------------------
def load_refit(path: Path = REFIT) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def refit_rules(arm: str, refit: dict):
    """基準値と係数の作り直しの出力から BettingRules を作る。係数 β は rules.beta に入れる(cli.py:256-259 で calibration より先に使われる)。"""
    from keiba_ai.recommend import BettingRules

    a = refit["arms"][arm]
    return BettingRules(skip_cutoff=a["skip_cutoff"], grade_cutoffs=list(a["grade_cutoffs"]), beta=a["beta"], weights="general",
                        train_period=tuple(a["period"]), notes=[f"phase314 基準値と係数の作り直し({arm})"])


def arm_rules(arm: str, refit: dict | None):
    """方式ごとの (rules, calibration) を返す。現行方式(current)は T3 と同じく凍結中の設定を読む(T3 は既定値で同じ物を読む)。"""
    if arm == "current":
        from keiba_ai.calibration import load_calibration, model_key_for
        from keiba_ai.recommend import load_rules, rules_path

        return load_rules(rules_path("general")), load_calibration(model_key_for("a1", "general"))
    if refit is None:
        raise ValueError(f"{arm}: 基準値と係数の作り直しの出力 {REFIT.name} が無い")
    return refit_rules(arm, refit), None


def rules_view(rules, calibration) -> dict:
    """実際に渡した見送りの基準値と係数 β を返す。記録の行に残す(予想の返り値からは β が読めないため)。"""
    beta = rules.beta if rules is not None and rules.beta is not None else (calibration.beta if calibration is not None else 1.0)
    return {"beta": beta, "skip_cutoff": getattr(rules, "skip_cutoff", None), "grade_cutoffs": getattr(rules, "grade_cutoffs", None),
            "weights": getattr(rules, "weights", None), "train_period": list(rules.train_period) if rules is not None and rules.train_period else None}


# ---- 方式ごとの計算 --------------------------------------------------------------------------------------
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
    """1 レースを予想する。呼び方は T3 と同じ(auto_fetch_odds=False・as_of・batch_race_date)。
    model_v2 には、確率モデル v2(model_v2.py)を adopted=False にして渡す(T3 と同じ)。
    adopted=False だと cli.py:241 で v2 は使われず、予想1 だけで計算する。
    そのうえで rules と calibration を明示して渡す。"""
    from keiba_ai import cli
    from keiba_ai.cache import TwoStageCache

    result, pred = cli.predict_race(race_id, _Replay(html), TwoStageCache(sqlite3.connect(":memory:")), conn,
                                    auto_fetch_odds=False, as_of=day, model_v2=artifact, batch_race_date=day,
                                    rules=rules, calibration=calibration)
    return summarize(result, pred)


def run_arm(arm: str, conn: sqlite3.Connection, day: str, races: list[tuple[str, str]], *, rules, calibration, artifact) -> tuple[dict, dict | None]:
    """1 つの方式で、その日のレースを予想する。conn はこの方式だけが使う keiba.db のコピー(修正方式はこの中で書き換える)。"""
    if arm not in ARMS:
        raise ValueError(arm)
    prep = preprocess_history(conn) if arm == "fixed" else None
    out: dict[str, dict] = {}
    with jockey_key_patch() if arm == "fixed" else nullcontext():
        for rid, html in races:
            try:
                out[rid] = predict_one(rid, html, conn, day, rules=rules, calibration=calibration, artifact=artifact)
            except Exception as exc:  # noqa: BLE001 - そのレースは計算できなかった扱い(理由を残して続ける)
                out[rid] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}
            out[rid]["computed_at"] = now_iso()
    return out, prep


# ---- 毎朝の本番の予想の記録(T3)の行 ----------------------------------------------------------------------
T3_COLS = ("morning_prediction_id", "race_id", "predicted_at", "shutuba_fetched_at", "shutuba_sha256", "post_time",
           "history_snapshot_sha256", "module_digest", "probs_json", "verdict", "status", "recompute_ok", "reason")


def t3_rows(odds: sqlite3.Connection, day: str) -> dict[str, dict]:
    """その日の T3 の記録の行を、レースごとに 1 行返す。使うのは最初の ok の行
    (status=ok かつ recompute_ok=true。predicted_at の早い順。設計 2 章)。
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
    """T3 が保存した出馬表の HTML を返す。sha が T3 の記録の行と合わなければ None。"""
    got = odds.execute("SELECT body, sha256 FROM morning_shutuba WHERE race_id=? AND fetched_at=?",
                       (row["race_id"], row["shutuba_fetched_at"])).fetchone()
    if not got:
        return None
    html = zlib.decompress(got[0]).decode("utf-8")
    ok = hashlib.sha256(html.encode("utf-8")).hexdigest() == row["shutuba_sha256"] == got[1]
    return html if ok else None


def t3_view(row: dict) -> dict:
    """T3 の記録の行から、勝率・◎・買い・少額・見送りの区分の言葉を取り出す。
    ◎ は勝率 1 位(同じ値なら並びの順。pipeline.build_race_prediction と同じ)。"""
    win = json.loads(row["probs_json"])["win"]
    m = _VERDICT.search(row.get("verdict") or "")
    return {"win": win, "honmei": sorted(win, key=lambda k: win[k], reverse=True)[0] if win else None,
            "verdict": m.group(1) if m else None}


def compare_t3(cur: dict, t3: dict | None) -> str | None:
    """本番との一致確認(設計 2 章「比べる相手」)。現行方式の結果が T3 の記録と合えば None、合わなければ理由を返す。"""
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


# ---- 見本テストの値(probe): 小さな作り物の出馬表で現行方式を動かした結果のハッシュ ---------------------------
# tests/ の pytest のテストではない。記録のたびに計算し、予想1 の計算のコードが変わっていないかの目印にする(版の確認用の値の 1 つ)。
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
    """見本テストの値を作るための作り物の過去の成績(実データではない)。2 レース目に取消 1 頭(着順・オッズが空)と
    中止 1 頭(着順は空・オッズと時計はある)。最後に着順が全頭空のレース(結果の取り込み前)。
    騎手名は DB の書き方(減量の印 ▲ など + 3 文字まで)。"""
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
    """見本テストの値を返す。作り物の入力で現行方式を 1 回動かした結果のハッシュ。
    予想1 の計算のコード(parser・features・model・betting・recommend・cli)のどこかが変われば、この値も変わる。
    設定のファイルは読まない(rules・calibration・model_v2 を明示して渡す)。"""
    out, _ = run_arm("current", probe_db(), PROBE_DAY, [(PROBE_RACE, probe_html())], rules=probe_rules(), calibration=None, artifact=None)
    o = out[PROBE_RACE]
    body = [o.get("status"), sorted((k, round(v, 12)) for k, v in o.get("win", {}).items()), o.get("honmei"), o.get("verdict"),
            o.get("grade"), o.get("plan")]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


# ---- 払戻の計算(最後の判定の時に 1 回。設計 2 章「払戻の計算・信頼区間」・3 章 Q6 = 確定の払戻) ---------------
SETTLE_ARMS = ("current", "fixed")   # 最後の判定は同じレースの 修正方式 − 現行方式。比較方式は入れない


def _num(x) -> int | None:
    """馬番・組番を数にそろえる("5"・"05"・5 → 5)。数でなければ None。"""
    s = str(x).strip() if x is not None else ""
    return int(s) if s.isdigit() else None


def settle_win(honmei_number: int | None, entries: list[tuple], win_payouts: list[tuple]) -> dict:
    """◎ の単勝 100 円の払戻の計算。entries = [(馬番, 着順, 単勝オッズ)](結果の表)、win_payouts = [(組番, 払戻円/100円)]
    (単勝の行だけ)。計算から外す(status = excluded)のは次の 5 つ(かっこは理由)。
    ・結果なし(no_result): 行が無い・全頭の着順が空 = レースの中止を含む
    ・払戻の行なし(no_payout)
    ・◎ の馬番の行なし(no_honmei_row): ◎ が無いか、結果の表に ◎ の馬番の行が無い。出馬表と結果の表の食い違いで、返還とは別に数える
    ・返還(refund): ◎ が取消・除外
    ・払戻の行が合わない(payout_mismatch): ◎ が 1 着なのに組番の合う単勝の行が無いか、1 着でないのに合う行がある
    ◎ の競走中止(着順は空・オッズあり。失格も)は外れとして 0 円。同着は払戻を足す。"""
    from keiba_ai.results_rules import is_scratched

    if not entries or all(f is None for _, f, _ in entries):
        return {"status": "excluded", "reason": "no_result"}
    if not win_payouts:
        return {"status": "excluded", "reason": "no_payout"}
    h = _num(honmei_number)
    row = next((r for r in entries if _num(r[0]) == h), None) if h is not None else None
    if row is None:
        return {"status": "excluded", "reason": "no_honmei_row"}
    if is_scratched(row[1], row[2]):
        return {"status": "excluded", "reason": "refund"}
    paid = [int(y) for c, y in win_payouts if _num(c) == h]
    if (row[1] == 1) != bool(paid):
        return {"status": "excluded", "reason": "payout_mismatch"}
    return {"status": "ok", "stake": 100, "ret": sum(paid)}


def settle_race(honmei: dict[str, int | None], entries: list[tuple], win_payouts: list[tuple]) -> dict:
    """1 レースの現行方式と修正方式の ◎ の払戻を、同じ結果の表と払戻の行でまとめて計算する(最後の判定で使う)。
    honmei = {方式: ◎ の馬番}。最後の判定は同じレースでの差なので、どちらかの方式が外れたら、レースごと外す
    (◎ が片方の方式だけ返還のときも。設計 2 章「払戻の計算・信頼区間」)。外したレースの払戻の値は返さない。
    外した理由は、両方が同じ理由ならその理由(例 refund)、違えば「方式_理由」を + でつなぐ(例 fixed_refund)。"""
    per = {arm: settle_win(honmei.get(arm), entries, win_payouts) for arm in SETTLE_ARMS}
    bad = {arm: r["reason"] for arm, r in per.items() if r["status"] != "ok"}
    if not bad:
        return {"status": "ok", "arms": per}
    if len(bad) == len(per) and len(set(bad.values())) == 1:
        return {"status": "excluded", "reason": next(iter(bad.values()))}
    return {"status": "excluded", "reason": "+".join(f"{arm}_{why}" for arm, why in bad.items())}


# ---- 判定の対象に入れるか(最後の判定と件数の集計 counts で同じ物を使う) ------------------------------------
def is_jump(conditions: str | None) -> bool:
    from keiba_ai.model_v2 import is_jump_race

    return is_jump_race(conditions)


def countable(lines: dict[str, dict], reg: dict | None, own: dict | None = None) -> tuple[bool, str | None]:
    """1 レースの方式ごとの行から、判定の対象(最後に成績を判定するときに使うレース)に入れるかを決める。
    次を全部満たすレースだけを入れる(下のコードの順。かっこは満たさないときの理由)。
    ・現行方式の行があり、T3 の記録の行もある(no_t3)
    ・判定の対象の期間(count_from〜count_to。行の phase が "count")に記録した(phase_…)
    ・現行方式の結果が T3 の記録と合う(本番との一致確認。current_…)
    ・修正方式の行があり、計算が ok(fixed_…)
    ・平地(障害は外す。jump)
    ・現行方式と修正方式が、同じ keiba.db のコピーで計算した(snapshot_mixed)
    ・2 つとも rules が捨てられていない(rules_dropped)
    ・2 つとも発走時刻と計算した時刻が分かり(no_post_time)、発走より前に計算した(late)
    ・事前登録がある(no_registration)
    ・2 つとも、修正版のファイルの sha(own)と見本テストの値(probe)が事前登録と合う(version)
    事前登録は、コードと設定をこの形に固定して、判定の対象の記録を始める手続き。
    入れない理由は、件数の集計(counts)が理由ごとの件数で出す。"""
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
        return False, "snapshot_mixed"     # 記録できなかった方式を後の実行で記録したとき、同じレースの現行方式と修正方式の 2 行で keiba.db のコピーが違う
    for ln in (cur, fix):
        if ln["out"].get("rules_dropped"):
            return False, "rules_dropped"
        if not ln.get("post_time") or not ln["out"].get("computed_at"):
            return False, "no_post_time"   # 発走前に計算したかを確かめられない
        if ln["out"]["computed_at"] >= ln["post_time"]:
            return False, "late"
    if reg is None:
        return False, "no_registration"   # 判定の対象の期間なのに、事前登録が無いか読めない
    for ln in (cur, fix):
        v = ln.get("version", {})
        if v.get("own") != reg.get("own_sha256") or v.get("probe") != reg.get("probe"):
            return False, "version"
    return True, None
