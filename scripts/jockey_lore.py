"""騎手の経験則(49項目)の検証(reports/phase24_jockey_lore_design.md v2)。

- 騎手は jockey_id で固定。人気(確定単勝オッズの順位)は条件の判定に使い、採点は「オッズから見た見込み」との差。
- 判定は「対象騎手の超過 − 同じ条件の他の騎手全員の超過」。開催日ブロックのブートストラップ(対象と対照を同時に引く)。
- 多重比較は Benjamini-Hochberg(偽発見率 10%)。障害(C29〜C31)は参考。
- DB は読み取り専用。結果は reports/phase24_logs/result.json。

使い方: python scripts/jockey_lore.py
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from keiba_ai.probabilities import compute_finish_probabilities, fit_place_lambdas  # noqa: E402
from undervalued_factors import apply_logistic, bootstrap, fit_logistic  # noqa: E402

WARMUP_END = "2023-12-30"
CALIB = ("2023-12-31", "2025-11-01")
END = "2026-09-27"
RECENT_FROM = "2025-09-28"
MIN_N, MIN_EXPECTED = 50, 10
FDR = 0.10
N_BOOT = 10_000
OUT_DIR = ROOT / "reports" / "phase24_logs"
HIRABA = re.compile(r"^\d歳(以上)?(未勝利|新馬|\d勝クラス)$")
J = {"吉村": "01216", "岩田康": "05203", "岩田望": "01174", "原": "01184", "西村淳": "01171", "上里": "01217", "石川": "01150",
     "木幡巧": "01162", "木幡初": "01153", "木幡育": "01167", "酒井": "01034", "菅原明": "01179", "角田和": "01186", "田山": "01220",
     "丸田": "01117", "黛": "01109", "三浦": "01122", "ルメール": "05339", "川田": "01088", "松山": "01126", "丹内": "01091",
     "北村友": "01102", "高杉": "01213", "池添": "01032", "荻野極": "01160", "中村": "01101", "高田": "01046", "小牧加": "01196",
     "坂井": "01163", "武豊": "00666", "横山典": "00660", "浜中": "01115", "松若": "01154", "鮫島駿": "01157", "横山武": "01170",
     "横山和": "01140"}
TRACK = {"函館": "02", "新潟": "04", "東京": "05", "中山": "06", "中京": "07", "京都": "08", "阪神": "09"}


@dataclass
class Row:
    race_id: str
    date: str
    jockey: str | None
    pop: int
    odds: float
    waku: int | None
    surface: str | None  # None = 障害
    track: str
    distance: int | None
    light: bool  # 斤量有利(レース平均より 2kg 以上軽い)
    style: str | None  # 前走 'nige' / 'senko' / 'sashi' / None('senko' は逃げを含まない区分。先行の判定は nige or senko)
    tennori: bool | None  # DB でデビューした馬のみ判定、それ以外 None
    form: str | None  # 'hot' / 'cold' / None
    debut: bool
    hiraba: bool
    win: int
    top3: int
    place_pay: float
    q: float  # 市場の勝率
    h3: float  # Harville の3着内率(補正前)
    exp_win: float = 0.0
    exp_top3: float = 0.0
    horse_id: str | None = None  # phase29 の v3 で、経験則の当てはまりを馬ごとに結びつけるため

    @property
    def ana(self):
        return self.pop >= 6

    @property
    def ninki(self):
        return self.pop <= 3

    @property
    def nukete(self):
        return self.pop == 1 and self.odds <= 2.0

    @property
    def strong(self):
        return self.pop <= 2

    @property
    def senko(self):
        return self.style in ("nige", "senko")


def style_of(passing: str | None, head_count: int) -> str | None:
    if not passing:
        return None
    try:
        vals = [int(x) for x in str(passing).split("-") if x.strip()]
    except ValueError:
        return None
    if len(vals) < 2:
        return None
    first = vals[0]
    if first == 1:
        return "nige"
    if first <= head_count / 3:
        return "senko"
    if first > head_count / 2:
        return "sashi"
    return "middle"


def load(conn) -> tuple[list[Row], list]:
    races = conn.execute("SELECT race_id, date, track_code, surface, distance_m, race_name, conditions FROM races "
                         "WHERE date <= ? ORDER BY date, race_id", (END,)).fetchall()
    pays = defaultdict(dict)
    for rid, comb, yen in conn.execute("SELECT race_id, combination, payout_yen FROM payouts WHERE bet_type='複勝'"):
        pays[rid][comb] = yen
    horse_prev: dict[str, tuple] = {}  # horse -> (passing, head_count)
    horse_debut_known: dict[str, bool] = {}
    horse_jockeys: dict[str, set] = defaultdict(set)
    jockey_wins: dict[str, list[int]] = defaultdict(list)  # 前日までの騎乗の勝ち(0/1)
    day_buffer: list[tuple[str, int]] = []
    cur_date = None
    rows, lam_races = [], []
    for rid, d, tc, surface, dist, rname, conds in races:
        if d != cur_date:  # 日が変わったら前日の騎乗を反映(同じ日の騎乗は好調・不調に使わない)
            for jid, w in day_buffer:
                jockey_wins[jid].append(w)
            day_buffer, cur_date = [], d
        ents = conn.execute("SELECT horse_id, horse_number, post_position, jockey_id, weight_carried, finish_position, "
                            "passing_order, win_odds, popularity FROM entries WHERE race_id=?", (rid,)).fetchall()
        runners = [e for e in ents if e[7] and e[0]]
        if len(runners) < 2:
            continue
        hc = len(runners)
        debut = "新馬" in (rname or "") or "新馬" in (conds or "")
        weights = [e[4] for e in runners if e[4] is not None]
        mean_w = sum(weights) / len(weights) if weights else None
        inv = {e[0]: 1.0 / e[7] for e in runners}
        s = sum(inv.values())
        q = {k: v / s for k, v in inv.items()}
        fp = compute_finish_probabilities(q)
        h3 = fp.top3 if fp.top3 is not None else fp.top2
        ranked = sorted(runners, key=lambda e: e[7])
        pop_by_odds = {e[0]: i + 1 for i, e in enumerate(ranked)}
        order = [e[0] for e in sorted(runners, key=lambda e: e[5] or 99) if e[5]]
        if surface and CALIB[0] <= d <= CALIB[1] and len(order) >= 3:
            lam_races.append((q, order[:3]))
        for e in runners:
            hid, num, waku, jid, w, fin, passing, odds, pop = e
            prev = horse_prev.get(hid)
            known = horse_debut_known.get(hid)
            tennori = None
            if prev is not None and known and jid:
                tennori = jid not in horse_jockeys[hid]
            hist = jockey_wins.get(jid, []) if jid else []
            form = None
            if len(hist) >= 10:
                wins = sum(hist[-10:])
                form = "hot" if wins >= 2 else "cold" if wins == 0 else None
            if d > WARMUP_END:
                rows.append(Row(
                    rid, d, jid, pop or pop_by_odds[hid], odds, waku, surface, tc, dist,
                    bool(mean_w is not None and w is not None and w <= mean_w - 2), style_of(*prev) if prev else None,
                    tennori, form, debut, bool(HIRABA.match(rname or "")),
                    int(fin == 1), int(bool(fin) and fin <= 3),
                    (pays[rid].get(str(num), 0) or 0) / 100.0 if rid in pays else float("nan"), q[hid], h3[hid],
                    horse_id=hid))
        for e in runners:
            hid, num, waku, jid, w, fin, passing, odds, pop = e
            if hid not in horse_debut_known:
                horse_debut_known[hid] = debut
            horse_prev[hid] = (passing, hc)
            if jid:
                horse_jockeys[hid].add(jid)
                day_buffer.append((jid, int(fin == 1)))
    return rows, lam_races


def ids(*names):
    return {J[n] for n in names}


def claims() -> list[dict]:
    """(ID, 経験則, 対象騎手, 条件(騎手以外), 指標, 向き, 参考か)。指標: top3 / win / winshare(3着内に来たとき勝つ割合)。"""
    T = TRACK
    c = [
        ("C01", "吉村は中京で穴馬は全部入れる", ids("吉村"), lambda r: r.track == T["中京"] and r.ana, "top3", +1),
        ("C02", "岩田康は1人気でも軸にしない", ids("岩田康"), lambda r: r.pop == 1, "top3", -1),
        ("C03", "岩田康は1〜2枠の穴馬なら抑える", ids("岩田康"), lambda r: r.waku in (1, 2) and r.ana, "top3", +1),
        ("C04", "岩田望は人気なら今は軸(阪神・京都・中京)", ids("岩田望"),
         lambda r: r.ninki and r.track in (T["阪神"], T["京都"], T["中京"]) and r.date >= RECENT_FROM, "top3", +1),
        ("C05", "原は穴馬はダート", ids("原"), lambda r: r.surface == "ダート" and r.ana, "top3", +1),
        ("C06", "西村は京都芝なら買う", ids("西村淳"), lambda r: r.track == T["京都"] and r.surface == "芝", "top3", +1),
        ("C07", "斤量有利の上里は穴馬で抑える", ids("上里"), lambda r: r.light and r.ana, "top3", +1),
        ("C08", "石川は芝は中山", ids("石川"), lambda r: r.track == T["中山"] and r.surface == "芝", "top3", +1),
        ("C09", "ダート穴馬の木幡兄弟は抑える", ids("木幡巧", "木幡初", "木幡育"), lambda r: r.surface == "ダート" and r.ana, "top3", +1),
        ("C10", "斤量有利で逃げの酒井は抑える", ids("酒井"), lambda r: r.light and r.style == "nige", "top3", +1),
        ("C11", "菅原は中山は買わない", ids("菅原明"), lambda r: r.track == T["中山"], "top3", -1),
        ("C12", "菅原は東京・京都で買う", ids("菅原明"), lambda r: r.track in (T["東京"], T["京都"]), "top3", +1),
        ("C13", "角田はダートで軸", ids("角田和"), lambda r: r.surface == "ダート", "top3", +1),
        ("C14", "田山は人気馬でも軸", ids("田山"), lambda r: r.ninki, "top3", +1),
        ("C15", "丸田はいたら抑える", ids("丸田"), lambda r: r.surface is not None, "top3", +1),
        ("C16", "黛はいたら抑える", ids("黛"), lambda r: r.surface is not None, "top3", +1),
        ("C17", "三浦は芝は2・3着固定", ids("三浦"), lambda r: r.surface == "芝", "winshare", -1),
        ("C18", "三浦はダートは人気馬でも買える", ids("三浦"), lambda r: r.surface == "ダート" and r.ninki, "top3", +1),
        ("C19", "芝でルメールが強い馬なら頭固定", ids("ルメール"), lambda r: r.surface == "芝" and r.strong, "win", +1),
        ("C20", "最近の川田は抜けて強い馬以外は2・3着固定", ids("川田"),
         lambda r: r.surface is not None and not r.nukete and r.date >= RECENT_FROM, "winshare", -1),
        ("C21", "1人気の松山は新馬以外は買わない", ids("松山"), lambda r: r.surface is not None and r.pop == 1 and not r.debut, "top3", -1),
        ("C22", "1人気の丹内は2・3着固定", ids("丹内"), lambda r: r.surface is not None and r.pop == 1, "winshare", -1),
        ("C23a", "新馬の北村は単複(単勝)", ids("北村友"), lambda r: r.debut, "win", +1),
        ("C23b", "新馬の北村は単複(複勝)", ids("北村友"), lambda r: r.debut, "top3", +1),
        ("C24", "高杉は平場ではいたら全部入れる", ids("高杉"), lambda r: r.hiraba and r.surface is not None, "top3", +1),
        ("C25", "池添は勝ちが続いている時は買う", ids("池添"), lambda r: r.surface is not None and r.form == "hot", "top3", +1),
        ("C26", "池添は勝てていない時は買わない", ids("池添"), lambda r: r.surface is not None and r.form == "cold", "top3", -1),
        ("C27", "荻野は新潟・中山は買う", ids("荻野極"), lambda r: r.track in (T["新潟"], T["中山"]) and r.surface is not None, "top3", +1),
        ("C28", "荻野は東京の1枠は軸にしない", ids("荻野極"), lambda r: r.track == T["東京"] and r.waku == 1 and r.surface is not None, "top3", -1),
        ("C29", "障害の中村は1人気なら買わない", ids("中村"), lambda r: r.surface is None and r.pop == 1, "top3", -1, True),
        ("C30", "障害の高田は軸にしやすい", ids("高田"), lambda r: r.surface is None, "top3", +1, True),
        ("C31", "障害の小牧は軸にしやすい", ids("小牧加"), lambda r: r.surface is None, "top3", +1, True),
        ("C32", "前走逃げ・先行の坂井は買う", ids("坂井"), lambda r: r.surface is not None and r.senko, "top3", +1),
        ("C33", "差し馬のテンノリの坂井は買わない", ids("坂井"), lambda r: r.surface is not None and r.style == "sashi" and r.tennori, "top3", -1),
        ("C34", "ダートの穴馬の坂井は抑える", ids("坂井"), lambda r: r.surface == "ダート" and r.ana, "top3", +1),
        ("C35", "武豊は1200m", ids("武豊"), lambda r: r.surface is not None and r.distance == 1200, "top3", +1),
        ("C36", "武豊は特に函館の1200m", ids("武豊"), lambda r: r.surface is not None and r.distance == 1200 and r.track == T["函館"], "top3", +1),
        ("C37", "武豊は芝中長距離の強い馬なら買う", ids("武豊"), lambda r: r.surface == "芝" and (r.distance or 0) >= 1800 and r.strong, "top3", +1),
        ("C38", "武豊はダートで強くない馬は買わない", ids("武豊"), lambda r: r.surface == "ダート" and r.pop >= 3, "top3", -1),
        ("C39", "武豊のテンノリは買わない", ids("武豊"), lambda r: r.surface is not None and r.tennori, "top3", -1),
        ("C40", "横山典は基本抑え", ids("横山典"), lambda r: r.surface is not None, "top3", +1),
        ("C41", "抜けて強い馬でない浜中は軸にしない", ids("浜中"), lambda r: r.surface is not None and not r.nukete, "top3", -1),
        ("C42", "8枠の穴馬の松若は全部買う", ids("松若"), lambda r: r.surface is not None and r.waku == 8 and r.ana, "top3", +1),
        ("C43", "鮫島は抜けて強い馬以外はヒモ", ids("鮫島駿"), lambda r: r.surface is not None and not r.nukete, "winshare", -1),
        ("C44", "横山武は先行できる馬で中山なら買う", ids("横山武"), lambda r: r.track == T["中山"] and r.surface is not None and r.senko, "top3", +1),
        ("C45", "横山武は差し馬で抜けていなければ軸にしない", ids("横山武"),
         lambda r: r.surface is not None and r.style == "sashi" and not r.nukete, "top3", -1),
        ("C46", "横山和はダートなら全部買う", ids("横山和"), lambda r: r.surface == "ダート", "top3", +1),
        ("C47", "横山和は函館も買う", ids("横山和"), lambda r: r.track == T["函館"] and r.surface is not None, "top3", +1),
        ("C48", "吉村は芝ダート問わずヒモ", ids("吉村"), lambda r: r.surface is not None, "winshare", -1),
        ("C49", "岩田康はインなら買い", ids("岩田康"), lambda r: r.surface is not None and r.waku in (1, 2), "top3", +1),
    ]
    return [{"id": x[0], "label": x[1], "jockeys": x[2], "cond": x[3], "metric": x[4], "dir": x[5],
             "ref": len(x) > 6 and x[6]} for x in c]


def metric_arrays(rows: list[Row], metric: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(使う行のマスク, 実際, 見込み)。winshare は3着内に来た行だけ、見込み = P(勝ち|3着内) = 勝率/3着内率。"""
    win = np.array([r.win for r in rows], float)
    top3 = np.array([r.top3 for r in rows], float)
    ew = np.array([r.exp_win for r in rows])
    e3 = np.array([r.exp_top3 for r in rows])
    if metric == "win":
        return np.ones(len(rows), bool), win, ew
    if metric == "top3":
        return np.ones(len(rows), bool), top3, e3
    return top3 == 1, win, np.clip(ew / np.maximum(e3, 1e-9), 0, 1)


def evaluate(rows: list[Row], spec: dict, cache: dict, rng) -> dict:
    cond = np.array([bool(spec["cond"](r)) and (spec["ref"] or r.surface is not None) for r in rows], dtype=bool)  # 障害は参考の項目だけ
    target = cond & np.array([r.jockey in spec["jockeys"] for r in rows])
    control = cond & ~target & np.array([r.jockey is not None for r in rows])
    use, actual, expected = cache[spec["metric"]]
    t, c = target & use, control & use
    out = {"id": spec["id"], "label": spec["label"], "metric": spec["metric"], "dir": spec["dir"], "n": int(t.sum()),
           "n_rides": int(target.sum()), "expected_events": float(expected[t].sum()), "n_control": int(c.sum())}
    if out["n"] == 0:
        return out
    out.update(actual_rate=float(actual[t].mean()), expected_rate=float(expected[t].mean()),
               excess=float((actual[t] - expected[t]).mean()))
    if c.sum():
        out["control_excess"] = float((actual[c] - expected[c]).mean())
        out["diff"] = out["excess"] - out["control_excess"]
    # 参考の回収率(対象騎手の全騎乗、1点100円)
    odds = np.array([r.odds for r in rows])
    pay = np.array([r.place_pay for r in rows])
    win = np.array([r.win for r in rows], float)
    out["win_roi"] = float((win[target] * odds[target]).mean())
    pv = pay[target][~np.isnan(pay[target])]
    out["place_roi"] = float(pv.mean()) if pv.size else None
    eligible = not spec["ref"] and out["n"] >= MIN_N and out["expected_events"] >= MIN_EXPECTED and c.sum() >= MIN_N
    out["eligible"] = bool(eligible)
    if not eligible:
        return out
    blk = cache["blk"]
    nb = cache["nb"]
    resid = actual - expected
    pb = np.zeros((nb, 4))
    np.add.at(pb, blk[t], np.column_stack([resid[t], np.ones(t.sum()), np.zeros(t.sum()), np.zeros(t.sum())]))
    np.add.at(pb, blk[c], np.column_stack([np.zeros(c.sum()), np.zeros(c.sum()), resid[c], np.ones(c.sum())]))
    boot = bootstrap(pb, rng, N_BOOT)
    d = boot[:, 0] / np.maximum(boot[:, 1], 1) - boot[:, 2] / np.maximum(boot[:, 3], 1)
    out["diff_ci95"] = [float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))]
    out["p_two_sided"] = float(min(1.0, 2 * min((d <= 0).mean(), (d >= 0).mean())))
    out["half_width"] = (out["diff_ci95"][1] - out["diff_ci95"][0]) / 2
    return out


def bh(pvals: dict[str, float], q: float = FDR) -> dict[str, bool]:
    keys = sorted(pvals, key=pvals.get)
    m = len(keys)
    k_max = 0
    for i, k in enumerate(keys, start=1):
        if pvals[k] <= q * i / m:
            k_max = i
    return {k: i < k_max for i, k in enumerate(keys)}


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{ROOT / 'keiba.db'}?mode=ro", uri=True)
    rows, lam_races = load(conn)
    lam = fit_place_lambdas(lam_races)
    # λ を入れて3着内率を作り直す(レースごと)
    by_race = defaultdict(list)
    for r in rows:
        by_race[r.race_id].append(r)
    for rid, rs in by_race.items():
        fp = compute_finish_probabilities({i: r.q for i, r in enumerate(rs)}, *lam)
        top = fp.top3 if fp.top3 is not None else fp.top2
        for i, r in enumerate(rs):
            r.h3 = top[i]
    calib = [r for r in rows if r.surface is not None and CALIB[0] <= r.date <= CALIB[1]]
    ab_w = fit_logistic(np.array([r.q for r in calib]), np.array([r.win for r in calib], float))
    ab_3 = fit_logistic(np.array([r.h3 for r in calib]), np.array([r.top3 for r in calib], float))
    ew = apply_logistic(np.array([r.q for r in rows]), ab_w)
    e3 = apply_logistic(np.array([r.h3 for r in rows]), ab_3)
    for r, a, b in zip(rows, ew, e3):
        r.exp_win, r.exp_top3 = float(a), float(max(b, a))
    dates = sorted({r.date for r in rows})
    pos = {d: i for i, d in enumerate(dates)}
    cache = {m: metric_arrays(rows, m) for m in ("win", "top3", "winshare")}
    cache["blk"], cache["nb"] = np.array([pos[r.date] for r in rows]), len(dates)
    rng = np.random.default_rng(0)
    results = [evaluate(rows, s, cache, rng) for s in claims()]
    tested = {r["id"]: r["p_two_sided"] for r in results if r.get("eligible")}
    sig = bh(tested)
    for r in results:
        if r.get("ref"):
            pass
        if not r.get("eligible"):
            r["verdict"] = "参考(障害)" if r["id"] in ("C29", "C30", "C31") else "件数不足"
        elif not sig[r["id"]]:
            r["verdict"] = "差なし"
        else:
            r["verdict"] = "支持(暫定)" if np.sign(r["diff"]) == r["dir"] else "逆"
    # C23 は単勝・複勝の両方が支持で「支持」
    meta = {"lam": list(lam), "calib_win": list(ab_w), "calib_top3": list(ab_3), "rows": len(rows),
            "check": {"mean_exp_win": float(ew.mean()), "mean_win": float(np.mean([r.win for r in rows])),
                      "mean_exp_top3": float(e3.mean()), "mean_top3": float(np.mean([r.top3 for r in rows]))}}
    (OUT_DIR / "result.json").write_text(json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(meta["check"], ensure_ascii=False))
    print("| ID | 経験則 | 指標 | 件数 | 実際 | 見込み | 超過 | 他騎手の超過 | 差(95%区間) | p | 単勝回収 | 複勝回収 | 判定 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    mname = {"top3": "3着内", "win": "勝率", "winshare": "勝ち切り"}
    for r in results:
        if not r["n"]:
            print(f"| {r['id']} | {r['label']} | {mname[r['metric']]} | 0 | | | | | | | | | {r['verdict']} |")
            continue
        ci = f"{r['diff']:+.1%} ({r['diff_ci95'][0]:+.1%}〜{r['diff_ci95'][1]:+.1%})" if "diff_ci95" in r else (f"{r['diff']:+.1%}" if "diff" in r else "")
        p = f"{r['p_two_sided']:.3f}" if "p_two_sided" in r else ""
        pr = f"{r['place_roi']:.0%}" if r.get("place_roi") is not None else ""
        print(f"| {r['id']} | {r['label']} | {mname[r['metric']]} | {r['n']} | {r['actual_rate']:.1%} | {r['expected_rate']:.1%} | "
              f"{r['excess']:+.1%} | {r.get('control_excess', 0):+.1%} | {ci} | {p} | {r['win_roi']:.0%} | {pr} | {r['verdict']} |")


if __name__ == "__main__":
    main()
