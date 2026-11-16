"""地方の札「番長」と番長の一覧のページ(phase302、設計 reports/phase302_bancho_tag_design.md)。表示だけ。

- 番長 = その場のそのランクでだけ好走する馬(決めと数え方は scripts/nar_bancho.py、調べは phase300)。
- 札: レースの日より前の走だけで番長と決まった馬が、そのマス(場 × ランク)のレースに出ているときに付ける。
  state(data/bancho/state.json)の「レースの日より前の最後の並び」を引くので、前の日のページは後から変わらない。
- start(config/nar_bancho.json)より前の日のレースには出さない。state が無い・条件の欄を読めない・馬の id が無いときは出さない。
  一覧のページは page_start の日から、「自分用」の切り替えの中に出す(成績・自分の馬券・的中率・期待値・番長。
  置き場所はユーザーの決め 2026-11-17「3だな」。札と別に始められる)。
- 「オッズより来る」札ではない(番長がそのランクに出たときの 3 着内 38.5%・見込み 38.2%、差は確認できない。phase300)。
  成績の事実を出す札。
- 言葉はユーザーの決め(2026-11-16「細かい説明はいらない。表示:⭐︎番長、説明:当該場・クラスで非常に良い成績を残している
  くらいでいい。実情にそぐわない等あれば表現は適宜修正して」)。説明に数字は出さない。「ほかの条件では来ていない」だけ足した
  (番長の決めの半分なので)。画面の言葉は「ランク」でなく「クラス」。
- 予想の確率・判定・買い目・記録には使わない。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date as _date
from functools import lru_cache
from pathlib import Path

import nar_bancho as nb

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "nar_bancho.json"
STATE = nb.STATE
LABEL = "⭐︎番長"  # ユーザーが打った字のまま(星 U+2B50 + 文字の形の指定 U+FE0E)
NOTE = "この場・このクラスで非常に良い成績を残している。ほかの条件では来ていない。"  # 札を押したとき・直前の画面の行の説明
VENUES = ("30", "35", "36", "42", "43", "44", "45", "46", "47", "48", "50", "51", "54", "55")  # 北から
NOW_WORD = {nb.R_IN: "このクラス", nb.R_UP: "上のクラス", nb.R_DOWN: "下のクラス", nb.R_OTHER: "別の条件"}
_STATE_MEMO: dict = {}


@lru_cache(maxsize=4)
def load_cfg(path: Path = CONFIG) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 無ければ出さない
        return {}


def active(day, cfg: dict) -> bool:
    start = cfg.get("start")
    return bool(start and day and str(day)[:10] >= start)


def page_active(day, cfg: dict) -> bool:
    """一覧のページと「自分用」の切り替えの「番長」を出す日か(page_start。無ければ出さない)。"""
    start = cfg.get("page_start")
    return bool(start and day and str(day)[:10] >= start)


def load_state(path: Path = STATE) -> dict | None:
    """state を読む(ファイルが変わるまで覚える)。無い・壊れているなら None。"""
    try:
        p = Path(path)
        key = (str(p), p.stat().st_mtime_ns)
        if key not in _STATE_MEMO:
            _STATE_MEMO.clear()
            _STATE_MEMO[key] = json.loads(p.read_text(encoding="utf-8"))
        return _STATE_MEMO[key]
    except Exception:  # noqa: BLE001
        return None


def ensure(nar_db, path: Path = STATE) -> bool:
    """結果の取り込みで量が変わっていたら state を作り直す(約 4 秒)。作れなければ前の state のまま(無ければ札なし)。"""
    try:
        conn = sqlite3.connect(f"file:{Path(nar_db).as_posix()}?mode=ro", uri=True)
        try:
            need = nb.stale(conn, path)
        finally:
            conn.close()
        if need:
            nb.write_state(nb.build_state(Path(nar_db)), path)
        return need
    except Exception:  # noqa: BLE001 - 参考の表示
        return False


def pick(r: dict, cfg: dict | None = None, state: dict | None = None) -> dict[int, list]:
    """レース r の札の馬番 → [場, ランク, 内の走, 内の 3 着内, 外の走, 外の 3 着内]。出せないときは空。"""
    cfg = load_cfg() if cfg is None else cfg
    try:
        day = str(r.get("race_date") or "")[:10]
        if not active(day, cfg):
            return {}
        st = load_state() if state is None else state
        if not st:
            return {}
        race = r.get("race") or {}
        tc = str(race.get("track_code") or str(r.get("race_id") or "")[4:6])
        cls = nb.parse_rank(race.get("conditions"))[1]
        if tc == nb.EXCL_TRACK or cls.kind != "single":
            return {}
        out = {}
        for h in r.get("horses") or []:
            num, hid = h.get("horse_number"), h.get("horse_id")
            if not num or not hid or h.get("scratched"):
                continue
            for c in nb.cells_as_of(st["horses"].get(str(hid)) or [], day):
                if c[0] == tc and c[1] == cls.rank:
                    out[int(num)] = c
        return out
    except Exception:  # noqa: BLE001 - 参考の表示
        return {}


def tag_html(picked: dict, num, esc) -> str:
    if num is None or int(num) not in picked:
        return ""
    return f"<span class='tag' title='{esc(NOTE)}'>{LABEL}</span>"


def soon_block(r: dict, picked: dict) -> dict | None:
    """直前の画面の「番長」の行の材料(該当がある時だけ)。言葉もここから渡す(site_soon はこのファイルを読み込まない)。"""
    rows = [(int(h["horse_number"]), h.get("post_position"), h.get("horse_name") or "")
            for h in sorted(r.get("horses") or [], key=lambda h: h.get("horse_number") or 99)
            if h.get("horse_number") and not h.get("scratched") and int(h["horse_number"]) in picked]
    return {"label": LABEL, "note": NOTE, "rows": rows} if rows else None


def mine_item(today: str | None = None, cfg: dict | None = None) -> tuple:
    """「自分用」の切り替えに足す 1 つ(鍵・名前・ページ)。page_start の前は空。
    置き場所はユーザーの決め(2026-11-17「3だな」= 自分用の中。地方の切り替えに足す案は「リンクごとの関連が意味不明」で無し)。"""
    cfg = load_cfg() if cfg is None else cfg
    return (("bancho", "番長", "nar_bancho.html"),) if page_active(today or _date.today().isoformat(), cfg) else ()


# ---- 一覧のページ --------------------------------------------------------------------------------
PAGE_CSS = """<style>
.bn-rule{display:grid;gap:4px;font-size:13px;margin:8px 0 0}.bn-rule b{color:var(--lime)}
.bn-up{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:6px}
.bn-up a{display:block;text-decoration:none;color:var(--txt);border:1px solid var(--line);border-radius:10px;padding:8px 10px}
.bn-up .sub{margin-left:6px}
.bn-rank{margin:14px 0 6px;font-size:13px;font-weight:900}.bn-rank span{background:var(--lime);color:#17210c;border-radius:6px;padding:1px 8px;margin-right:6px}
.bn-h{border-top:1px solid var(--line);padding:9px 0;display:grid;gap:4px}
.bn-top{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}.bn-top b{font-size:14px}
.bn-rec{font-size:13px}.bn-rec b{color:var(--lime)}
.bn-trail{display:flex;gap:4px;flex-wrap:wrap;font-size:10px}
.bn-trail span{border:1px solid var(--line);border-radius:5px;padding:1px 5px;color:var(--muted);white-space:nowrap}
.bn-trail span.in{border-color:var(--lime);color:var(--lime)}.bn-trail span.hit{background:#c5f36b19;font-weight:900;color:var(--txt)}
details.bn-v>summary{font-size:15px;font-weight:900;color:var(--txt);min-height:36px;display:flex;align-items:center;gap:8px}
details.bn-v>summary .sub{font-weight:500}
details.bn-idle{margin-top:10px}details.bn-idle>summary{color:var(--muted);font-size:12px}
</style>"""


def _row(h: dict, e) -> str:
    i, o = h["in"], h["out"]
    names = (("up", "上のクラス"), ("elsewhere", "別の場"), ("down", "下のクラス"), ("other", "年齢限定など"))
    parts = "・".join(f"{nm} {h['out_parts'][k][0]}走{h['out_parts'][k][1]}回" for k, nm in names if h["out_parts"][k][0])
    chips = []
    for d, venue, label, fin in h["trail"]:
        cl = " ".join(c for c, ok in (("in", venue == h["venue"] and label == h["rank"]), ("hit", fin is not None and fin <= 3)) if ok)
        text = f"{'' if venue == h['venue'] else venue + ' '}{label} {'中止' if fin is None else str(fin) + '着'}"
        chips.append(f"<span{' class=' + chr(39) + cl + chr(39) if cl else ''}>{e(text)}</span>")
    now = NOW_WORD.get(h.get("now"), h["trail"][-1][1])
    when = f"最後に走った日 {h['last']}" + ("" if h["last_in"] == h["last"] else f"・このクラスでは {h['last_in']}")
    return (f"<div class='bn-h'><div class='bn-top'><b>{e(h['name'])}</b><span class='sub'>{e(h['sex_age'])}</span>"
            f"<span class='tag'>最後の走は{e(now)}</span></div>"
            f"<div class='bn-rec'>このクラス <b>{i['n']}走{i['k']}回</b> ・ ほか <b>{o['n']}走{o['k']}回</b>"
            f"<span class='note'> {e(parts)}</span></div>"
            f"<div class='bn-trail'>{''.join(chips)}</div><div class='note'>{e(when)}</div></div>")


def upcoming(rows: list[dict], today: str, cfg: dict, state: dict) -> list[tuple]:
    """今日からのレースで、番長がそのランクに出る物。[(日, 場, R, 発走, race_id, 馬番, 枠, 馬名, 成績)]。"""
    out = []
    for r in rows:
        if str(r.get("race_date") or "") < today or r.get("status") not in ("ok", "ok_stale"):
            continue
        picked = pick(r, cfg, state)
        for h in r.get("horses") or []:
            n = h.get("horse_number")
            if n and int(n) in picked:
                out.append((r["race_date"], r.get("track") or "", r.get("race_number") or 0,
                            (r.get("race") or {}).get("post_time_text") or "", r["race_id"], int(n), h.get("post_position"),
                            h.get("horse_name") or "", picked[int(n)]))
    return sorted(out, key=lambda x: (x[0], x[3], x[1], x[2], x[5]))


def page_body(rows: list[dict], today: str, bs, cfg: dict | None = None, state: dict | None = None) -> str:
    """番長の一覧のページの中身。載せる率は phase300 の決まった数字だけ(7 月以降の結果から計算し直さない)。"""
    e = bs.e
    cfg = load_cfg() if cfg is None else cfg
    st = load_state() if state is None else state
    head = bs.heading("BANCHO · 地方", "番長の一覧", f"成績は {e(st['through'])} まで" if st else "")
    about = ("<div class='card'><b>番長 = その場のそのクラスでだけ好走する馬</b>"
             "<div class='bn-rule'><div><b>このクラス</b> 5走以上して、3着内が6割以上</div>"
             "<div><b>ほか</b> 上下のクラスや別の場で3走以上して、3着内が2割以下</div></div>"
             "<p class='note' style='margin:10px 0 0'>番長と分かった後の走では、そのクラスの3着内は 38.5%、ほかでは 21.7%"
             "(2024年7月〜2026年6月)。オッズの見込みとの差は確認できず、回収率は単勝 77.5%・複勝 72.9%。"
             "成績は2023年10月からの走で数え、毎日の結果の取り込みの後に作り直します。</p></div>")
    if not st:
        return PAGE_CSS + head + about + "<div class='card'>番長の一覧はまだありません(確認できない)。</div>"
    up = upcoming(rows, today, cfg, st)
    if up:
        items = "".join(
            f"<li><a href='nar_race_{e(rid)}.html'><b>{e(d[5:].replace('-', '/'))} {e(track)} {rn}R</b>"
            f"<span class='sub'>{e(post)}</span><br>{bs.num_chip(num, frame)} {e(name)}"
            f"<span class='sub'>このクラス {c[2]}走{c[3]}回・ほか {c[4]}走{c[5]}回</span></a></li>"
            for d, track, rn, post, rid, num, frame, name, c in up)
        up_html = f"<div class='card'><b>これから出走する番長</b><ul class='bn-up'>{items}</ul></div>"
    else:
        up_html = "<div class='card'><b>これから出走する番長</b><p class='note' style='margin:8px 0 0'>予想のあるレースには、いまのところいません。</p></div>"
    by_v: dict = {}
    for h in st["list"]:
        by_v.setdefault(h["tc"], []).append(h)
    blocks = []
    for tc in VENUES:
        hs = by_v.get(tc) or []
        live = [h for h in hs if not h.get("idle")]
        idle = [h for h in hs if h.get("idle")]
        body = []
        for rk in sorted({h["rank"] for h in live}, key=nb.rkey):
            rs = sorted((h for h in live if h["rank"] == rk), key=lambda h: (h.get("now") != nb.R_IN, -h["in"]["k"] / h["in"]["n"], -h["in"]["n"], h["name"]))
            body.append(f"<div class='bn-rank'><span>{e(rk)}</span>{len(rs)}頭</div>" + "".join(_row(h, e) for h in rs))
        if idle:
            rows_i = "".join(f"<div class='bn-rank'><span>{e(h['rank'])}</span></div>" + _row(h, e)
                             for h in sorted(idle, key=lambda h: (nb.rkey(h["rank"]), h["name"])))
            body.append(f"<details class='bn-idle'><summary>しばらく出ていない馬 {len(idle)}頭</summary>{rows_i}</details>")
        if not hs:
            body.append("<p class='note'>番長はいません。</p>")
        blocks.append(f"<details class='card bn-v'><summary>{e(nb.NAR_NAME[tc])}<span class='sub'>{len(live)}頭</span></summary>{''.join(body)}</details>")
    legend = ("<p class='note' style='margin:0 0 10px'>場の名前を押すと開きます。近走の見方: "
              "<span class='bn-trail' style='display:inline-flex'><span class='in'>このクラス</span><span class='hit'>3着内</span></span></p>")
    return PAGE_CSS + head + about + up_html + legend + "".join(blocks)
