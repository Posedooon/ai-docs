"""phase266: 中央の画面の目安 2 つ(レースの堅さ・来にくい根拠の数)と、その発走前の記録(設計 reports/phase266_central_screen_gauge_design.md)。

- 表示と発走前の記録だけ。予想の確率・本命・買い目・見送り・札の定義と札の記録は変えない。build_site を import しない。
- 目安 1(レースごと、中央の芝・ダート): 未勝利戦・10 頭以下 = 人気馬が来やすい条件、3勝クラス = 人気馬が来にくい条件。
  境は元の調べ(phase222・230)のまま。当たった行を別々に並べる(点数にしない・足さない)。
- 目安 2(馬ごと): 1〜3 番人気に、今出ている来にくい側の札 5 種(消し候補・1時間で急に売れた・前走は弱い相手に勝っただけ・
  調教が片方だけ・ハンデ増)の当たった数。未勝利戦の 8 番人気以下は「来にくい人気薄」の札で 1。新しい条件は作らない。
- 人気と馬番は札と同じ材料(row["signals"]["info"] = 予想1 の予想のオッズ)。それが無ければ目安 2 は「確認できない」。
- 記録 data/central_gauge/<年-月>.jsonl: 発走前で、予想1 か予想2 の発走前の予想があるときだけ 1 レース 1 行(同じ中身なら書かない)。
  結果・払戻・着順は読まない・書かない。成績の表は 2027-04 の半年の見直しで 1 回(それまで件数だけ、central_gauge.py counts)。
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "central_gauge.json"
LOG_DIR = ROOT / "data" / "central_gauge"
SURFACES = ("芝", "ダート")
RACE_KEYS = ("maiden", "small", "class3")
_CFG: dict | None = None
_LAST: dict = {}


def load_config(path: Path | None = None) -> dict:
    """設定(境・言葉・元の値)。sha256 を _sha256 に入れる。既定の場所の物は 1 回だけ読む。"""
    global _CFG
    if path is None and _CFG is not None:
        return _CFG
    raw = Path(path or CONFIG).read_bytes()
    cfg = json.loads(raw.decode("utf-8"))
    cfg["_sha256"] = hashlib.sha256(raw).hexdigest()
    if path is None:
        _CFG = cfg
    return cfg


def nfkc(s) -> str:
    return unicodedata.normalize("NFKC", s or "")


def _field(p, k: str):
    try:
        return p[k]
    except (KeyError, IndexError, TypeError):
        return None


def _src(item) -> str:
    """予想の出どころ: pre・auto・batch、無ければ none。"""
    return item[1] if item else "none"


# ---- 目安 1: レースの堅さ ---------------------------------------------------------------------------
def scratched_names(row: dict) -> set:
    """取消・除外の馬の名前(予想の scratched_json と結果の表の両方)。"""
    out: set = set()
    for key in ("a1", "v2"):
        it = row.get(key)
        sj = _field(it[0], "scratched_json") if it else None
        try:
            out |= {str(s).split("(")[0] for s in json.loads(sj) if s} if sj else set()
        except (TypeError, ValueError):
            pass
    for name, v in ((row.get("res") or {}).get("by_name") or {}).items():
        if (v or {}).get("scratched"):
            out.add(name)
    return out


def field_size(row: dict) -> int | None:
    """出走する頭数(取消・除外を引く)。出馬表の馬が分かればその数、無ければ登録の頭数から引く。分からなければ None。"""
    m = row.get("meta") or {}
    horses = m.get("horses") or {}
    scr = scratched_names(row)
    if horses:
        return sum(1 for name in horses if name not in scr)
    hc = m.get("head_count")
    if isinstance(hc, int) and hc > 0:
        return hc - len(scr)
    return None


def race_gauge(row: dict, cfg: dict | None = None) -> dict | None:
    """{"hits": {maiden・small・class3: True / False / None(確認できない)}, "heads": 頭数, "cls": クラスの言葉}。芝・ダート以外は None。"""
    cfg = cfg or load_config()
    if row.get("surface") not in SURFACES:
        return None
    m = row.get("meta") or {}
    cond_raw = m.get("conditions")
    cond = nfkc(cond_raw)
    hits: dict = {}
    if cond:
        import site_unwon  # 未勝利戦の判定は来にくい人気薄の札と同じ物を呼ぶだけ(固定のファイル。変えない)
        hits["maiden"] = bool(site_unwon.is_maiden(cond_raw, m.get("name"), row.get("surface")))
        hits["class3"] = "3勝クラス" in cond
    else:
        hits["maiden"] = hits["class3"] = None
    heads = field_size(row)
    hits["small"] = (heads <= int(cfg["race"]["small_field_max"])) if heads else None
    cls = next((w for w in ("新馬", "未勝利", "1勝クラス", "2勝クラス", "3勝クラス", "オープン") if w in cond), None) if cond else None
    return {"hits": hits, "heads": heads, "cls": cls}


# ---- 目安 2: 来にくい根拠の数 ----------------------------------------------------------------------
def _tag_hits(row: dict, key: str, num) -> dict:
    """その馬に当たった来にくい側の札(5 種 + 来にくい人気薄)。表示の札と同じ条件(show・fade)。"""
    fade = (row.get("fade") or {}).get(key) or {}
    hm = ((row.get("hour_move") or {}).get("by_num") or {}).get(num) if num is not None else None
    rl = (((row.get("race_level") or {}).get("by_key") or {}).get(key)) or {}
    tk = (((row.get("train_kind") or {}).get("by_key") or {}).get(key)) or {}
    hc = (((row.get("handicap_up") or {}).get("by_key") or {}).get(key)) or {}
    uw = (((row.get("unwon") or {}).get("by_key") or {}).get(key)) or {}
    return {"fade": bool(fade.get("fade")), "hour_move": bool(hm), "weak_win": bool(rl.get("show") and rl.get("tag") == "weak_win"),
            "train_kind": bool(tk.get("show")), "handicap_up": bool(hc.get("show")), "unwon": bool(uw.get("show"))}


# ---- 目安の買い 版 2(phase279 設計 11 章): 札の材料が取れなかったかの見分け ------------------------------
# 目安 2 の数(count)と当たり(hits)は変えない。1〜3 番人気の馬ごとに、材料が取れなかった札(unk)と、まだ来ていない札(wait)を別に持つ。
# 札のモジュールは直さず、今ある値と各札の設定(load_config)を読むだけ。
# UNK_VER = 見分けの版(記録の行の unk_ver)。_hour_move_state・_unknown_ctx・_horse_unknown の見分けを変えたら上げる
# (目安の買いは config/gauge_buy.json の unk_ver_min より古い行から札を作らない)。
# 3 = 版 3(設計 12 章、2026-11-19): 1時間で急に売れたの行が無いまま札の部品の線を過ぎたら材料なし・有効な結果で札の対象なのに当たりが無い馬は材料なし。
UNK_VER = 3
_HM_MIN_ALIVE: int | None = None


def _hm_min_alive() -> int:
    """「1時間で急に売れた」の定義の 60 分前の頭数の線(config/hour_move.json の min_alive)。"""
    global _HM_MIN_ALIVE
    if _HM_MIN_ALIVE is None:
        import hour_move
        _HM_MIN_ALIVE = int(hour_move.load_config()["values"]["min_alive"])
    return _HM_MIN_ALIVE


def _hour_move_state(row: dict) -> tuple[str, dict | None]:
    """("ok", 有効な結果の行) / ("unk", None) 取れなかった / ("wait", None) まだ呼んでいない / ("na", None) 対象外。"""
    import hour_move
    import site_hour_move as shm
    d = shm.load_config()
    rid, day = str(row.get("rid") or ""), str(row.get("date") or "")
    if not d.get("enabled") or len(rid) != 12 or rid[4:6] not in shm.JRA_TRACKS or len(day) != 10 or row.get("surface") not in shm.SURFACES:
        return "na", None
    good, last = (shm.day_rows(day) or {}).get(rid, (None, None))
    if good is not None:
        return "ok", good
    if last is None:
        # 行が無い: 札の部品(site_hour_move.central。build_site で先に row["hour_move"] に入る)が「確認できない」を出す線
        # (config/hour_move_display.json の missing_after_sec)を過ぎたら材料なし = 呼ぶ係が止まった日・1 日の上限・記録のファイルが無い日
        # (版 3、指摘 10)。線の前はまだ呼んでいない(待ち)。8 頭未満のレースは線を過ぎても定義上の対象外
        if (row.get("hour_move") or {}).get("state") != "missing":
            return "wait", None
        heads = field_size(row)
        return ("na", None) if heads is not None and heads < _hm_min_alive() else ("unk", None)
    if hour_move.reason_of(last) == "1時間前の値が少ない":
        heads = field_size(row)
        if heads is not None and heads < _hm_min_alive():
            return "na", None  # 8 頭未満のレースは定義上の対象外
    return "unk", None


def _unknown_ctx(row: dict) -> dict:
    """レースごとの材料の状態(馬ごとの見分けの前にまとめて 1 回)。True = 対象のレースなのにレース全体で札の材料が取れなかった。"""
    import site_handicap as sh
    import site_race_level as srl
    import site_train_kind as stk
    info = (row.get("signals") or {}).get("info") or {}
    date = str(row.get("date") or "")
    fade = row.get("fade")
    fade_unk = fade is None
    if not fade_unk and info and all((v or {}).get("grp") is None for v in info.values()):
        # 隊列の予想が全頭で作れなかった(前走のある馬がいるのに「予想で前」が全頭判定できない)。新馬戦のように前走が誰にも無いときは定義上の None
        fade_unk = any((((fade.get(k) or {}).get("R") or {}).get("R4")) is not None for k in info)
    rlc = srl.load_config()
    rl_unk = bool(rlc.get("enabled")) and date >= str(rlc["start"]) and row.get("race_level") is None
    tkc = stk.load_config()
    tk_scope = bool(tkc.get("enabled")) and row.get("surface") == "芝" and date >= str(tkc["start"])
    if tk_scope:
        try:
            d0, d1 = (int(x) for x in tkc["dist"])
            tk_scope = d0 <= int(row.get("distance")) <= d1
        except (TypeError, ValueError):
            tk_scope = True  # 芝で距離が読めない = 材料が取れなかった(対象かどうか決められない)
    tk_unk = tk_scope and row.get("train_kind") is None
    hcc = sh.load_config()
    hc_unk = (bool(hcc.get("enabled")) and sh.is_handicap((row.get("meta") or {}).get("conditions"), row.get("surface"))
              and row.get("handicap_up") is None)
    hm_state, hm_good = _hour_move_state(row)
    return {"fade": fade_unk, "hour_move": hm_state, "hm_good": hm_good, "weak_win": rl_unk, "train_kind": tk_unk, "handicap_up": hc_unk}


def _horse_unknown(ctx: dict, row: dict, key: str, num) -> tuple[list[str], list[str]]:
    """1〜3 番人気の馬の (材料が取れなかった札, まだ来ていない札)。札の名前は config/central_gauge.json の tags と同じ。"""
    unk: list[str] = []
    wait: list[str] = []
    if ctx["fade"]:
        unk.append("fade")
    if ctx["hour_move"] == "unk":
        unk.append("hour_move")
    elif ctx["hour_move"] == "wait":
        wait.append("hour_move")
    elif ctx["hour_move"] == "ok":
        try:
            h = (ctx["hm_good"].get("horses") or {}).get(str(int(num)))
        except (TypeError, ValueError):
            h = None
        if h is None:
            unk.append("hour_move")  # 有効なレースでも、この馬の 60 分前か 10 分前の値が無い
        elif h.get("show") and not _tag_hits(row, key, num)["hour_move"]:
            # 有効な結果で札の対象なのに当たりが無い(部品の例外・馬の行の読み飛ばし・読みの間に行が足された。版 3、指摘 11)
            unk.append("hour_move")
    rl = (row.get("race_level") or {}).get("by_key")
    if ctx["weak_win"] or (rl is not None and ((rl.get(key) or {}).get("guard") or "unknown") == "unknown"):
        unk.append("weak_win")
    tk = (row.get("train_kind") or {}).get("by_key")
    if ctx["train_kind"] or (tk is not None and ((tk.get(key) or {}).get("guard") or "unknown") == "unknown"):
        unk.append("train_kind")
    hc = (row.get("handicap_up") or {}).get("by_key")
    e = (hc or {}).get(key) or {}
    if ctx["handicap_up"] or (e.get("prev_handicap") is True and (e.get("w_now") is None or e.get("w_prev") is None)):
        unk.append("handicap_up")
    return unk, wait


def _odds_by_name(row: dict) -> dict:
    """札の人気と同じ出どころの単勝オッズ(予想1 の発走前の予想。無ければ予想2 の)。名前がキー。"""
    for key in ("a1", "v2"):
        it = row.get(key)
        if it and it[1] in ("pre", "auto") and _field(it[0], "odds_json"):
            try:
                return {k: float(v) for k, v in json.loads(it[0]["odds_json"]).items() if isinstance(v, (int, float))}
            except (TypeError, ValueError):
                return {}
    return {}


def _names(row: dict) -> dict:
    """{馬キー: 名前}(予想1、無ければ予想2 の確率の記録)。"""
    for key in ("a1", "v2"):
        it = row.get(key)
        pj = _field(it[0], "probs_json") if it else None
        if pj:
            try:
                return {k: (v or {}).get("name") for k, v in json.loads(pj).items()}
            except (TypeError, ValueError):
                return {}
    return {}


def horse_gauge(row: dict, cfg: dict | None = None, race: dict | None = None) -> dict:
    """{"ok": 札の材料があるか, "why": 無いときの理由, "horses": {馬キー: {num, pop, odds, name, hits, count, counted, unk, wait}}}。
    count = 数える馬(1〜3 番人気、未勝利戦の 8 番人気以下)だけ当たった札の数。ほかの馬は None。
    unk・wait = 1〜3 番人気の馬だけ、材料が取れなかった札・まだ来ていない札の名前(目安の買い 版 2 が読む。count は変えない)。
    見分けが作れなければ unk = ["error"](目安の買いを出さない側に倒す)。ほかの馬は None。"""
    cfg = cfg or load_config()
    hc = cfg["horse"]
    sig = row.get("signals") or {}
    info = sig.get("info") or {}
    if not row.get("a1"):
        return {"ok": False, "why": "予想1 の予想が無く、札を作れない", "horses": {}}
    if not info or not any((v or {}).get("pop") for v in info.values()):
        return {"ok": False, "why": "人気を確認できない(発走前のオッズが無い)", "horses": {}}
    maiden = bool(((race or {}).get("hits") or {}).get("maiden"))
    names, odds = _names(row), _odds_by_name(row)
    try:
        ctx = _unknown_ctx(row)
    except Exception:  # noqa: BLE001  見分けが作れなければ目安の買いを出さない側に倒す(目安 2 は変えない)
        ctx = None
    out = {}
    for k, v in info.items():
        num, pop = v.get("num"), v.get("pop")
        hits = _tag_hits(row, k, num)
        unk = wait = None
        if isinstance(pop, int) and pop <= int(hc["pop_max"]):
            count, counted = sum(1 for t in hc["tags"] if hits.get(t)), True
            if ctx is None:
                unk, wait = ["error"], []
            else:
                try:
                    unk, wait = _horse_unknown(ctx, row, k, num)
                except Exception:  # noqa: BLE001
                    unk, wait = ["error"], []
        elif maiden and isinstance(pop, int) and pop >= int(hc["longshot_min_pop"]):
            count, counted = int(hits["unwon"]), True
        else:
            count, counted = None, False
        name = names.get(k)
        out[k] = {"num": num, "pop": pop, "odds": odds.get(name) if name else None, "name": name, "hits": hits,
                  "count": count, "counted": counted, "unk": unk, "wait": wait}
    return {"ok": True, "why": None, "horses": out}


def words_of(en: dict, cfg: dict | None = None) -> list[str]:
    """当たった札の言葉(数える札だけ、設定の順)。"""
    cfg = cfg or load_config()
    hc = cfg["horse"]
    tags = list(hc["tags"]) if (en.get("pop") or 99) <= int(hc["pop_max"]) else ["unwon"]
    return [hc["words"][t] for t in tags if en["hits"].get(t)]


def central(row: dict, cfg: dict | None = None) -> dict | None:
    """レースの目安 2 つ。芝・ダート以外は None。作れなければ呼ぶ側が受け止める(サイトは止めない)。"""
    cfg = cfg or load_config()
    race = race_gauge(row, cfg)
    if race is None:
        return None
    return {"race": race, "horse": horse_gauge(row, cfg, race), "config_sha": cfg["_sha256"], "unk_ver": UNK_VER}


# ---- 表示 ----------------------------------------------------------------------------------------
def race_lines(g: dict | None, cfg: dict | None = None) -> list[tuple[str, str, str]]:
    """[(easy / hard, 見出しの言葉, 説明)]。当たった行だけ、設定の順。"""
    if not g:
        return []
    cfg = cfg or load_config()
    rc = cfg["race"]
    out = []
    for key in rc["order"]:
        if g["race"]["hits"].get(key):
            ln = rc["lines"][key]
            out.append((ln["side"], f"{rc['heads'][ln['side']]}: {ln['word']}", ln["note"]))
    return out


def card_tags(g: dict | None, esc, cfg: dict | None = None) -> list[str]:
    """一覧のカードの札(言葉だけ)。人気馬が来やすい = 青、来にくい = 注意の色。"""
    return [f"<span class='tag {'blue' if side == 'easy' else 'warn'}'>{esc(label.split(': ', 1)[1])}"
            f"{'(人気馬が来やすい)' if side == 'easy' else '(人気馬が来にくい)'}</span>"
            for side, label, _note in race_lines(g, cfg)]


def race_panel(g: dict | None, esc, cfg: dict | None = None) -> str:
    """レース詳細の「このレースの目安」。当たった行が無ければ空(出さない)。"""
    lines = race_lines(g, cfg)
    if not lines:
        return ""
    cfg = cfg or load_config()
    body = "".join(f"<p><span class='tag {'blue' if side == 'easy' else 'warn'}'>{esc(label)}</span> <span class='note'>{esc(note)}</span></p>"
                   for side, label, note in lines)
    return (f"<section class='info gauge' style='margin-top:14px'><h3>このレースの目安</h3>{body}"
            f"<p class='note'>{esc(cfg['race']['common_note'])}</p></section>")


def pop_list_panel(g: dict | None, esc, chip, cfg: dict | None = None) -> str:
    """「外す候補」: 来にくい理由のある馬だけ(2026-11-14 ユーザー「何の意図でこの馬が並んでるのかわからない」で、
    人気順の上位 5 頭を並べるのをやめた)。人気馬は 1 行ずつ理由の言葉、人気薄は馬番だけを 1 行。数える中身と記録は変えない。
    chip(num) = 馬番の箱の HTML(呼ぶ側の部品)。"""
    cfg = cfg or load_config()
    hc = cfg["horse"]
    head = "<section class='info poplist' style='margin-top:14px'><h3>外す候補</h3>"
    if not g:
        return ""
    hg = g["horse"]
    if not hg["ok"]:
        return f"{head}<p>来にくい理由は確認できない({esc(hg['why'])})</p></section>"
    rows = [x for x in sorted(hg["horses"].values(), key=lambda x: (x["pop"] or 99, x["num"] or 99)) if (x["count"] or 0) > 0]
    if not rows:
        return f"{head}<p>外す候補はいません。</p></section>"
    favs = [x for x in rows if x["pop"] <= int(hc["pop_max"])]
    longs = [x for x in rows if x["pop"] > int(hc["pop_max"])]
    items = []
    for x in favs:
        odds = f"{x['odds']:.1f}倍" if isinstance(x.get("odds"), (int, float)) else ""
        items.append(f"<div class='pl-row'><b>{x['pop']}番人気</b> {chip(x['num'])} {esc(x['name'] or '')} "
                     f"<span class='note'>{esc(odds)}</span> <span class='tag warn'>{esc('・'.join(words_of(x, cfg)))}</span></div>")
    if longs:
        items.append("<div class='pl-row'><b>人気薄</b> " + " ".join(chip(x["num"]) for x in longs) + "</div>")
    return f"{head}{''.join(items)}<p class='note'>3着内に来にくい目安。勝ち負けには差を確認できていない。</p></section>"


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


def _top(item) -> str | None:
    """その予想の ◎(3着内率が最大。画面の印と同じ並び)の馬キー。"""
    pj = _field(item[0], "probs_json") if item else None
    if not pj:
        return None
    try:
        probs = json.loads(pj)
    except (TypeError, ValueError):
        return None
    if not probs:
        return None
    return max(probs, key=lambda k: ((probs[k] or {}).get("top3") or (probs[k] or {}).get("top2") or 0))


def record(row: dict, g: dict | None, now: datetime | None = None, log_dir: Path | None = None, switch: str | None = None) -> bool:
    """発走前で、予想1 か予想2 の発走前の予想があるときだけ 1 行を追記(同じ中身なら書かない)。書いたら True。
    switch(画面の替えの日)より前のレースは書かない。"""
    if not g or row.get("post_hoc") or not row.get("post_time"):
        return False
    if switch and (row.get("date") or "") < switch:
        return False
    a1, v2 = row.get("a1"), row.get("v2")
    if not ((a1 and a1[1] in ("pre", "auto")) or (v2 and v2[1] in ("pre", "auto"))):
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
    hg = g["horse"]
    body = {"race_id": row["rid"], "date": row["date"], "post_time": row["post_time"],
            "a1_src": _src(a1), "a1_at": _field(a1[0], "predicted_at") if a1 else None,
            "v2_src": _src(v2), "v2_at": _field(v2[0], "predicted_at") if v2 else None,
            "top_v2": _top(v2), "top_a1": _top(a1), "config_sha": g.get("config_sha"), "unk_ver": g.get("unk_ver"),
            "race": g["race"], "horse_ok": hg["ok"], "horse_why": hg["why"],
            "horses": {k: {f: v.get(f) for f in ("num", "pop", "odds", "hits", "count", "unk", "wait")} for k, v in sorted(hg["horses"].items())}}
    h = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    path = Path(log_dir or LOG_DIR) / f"{row['date'][:7]}.jsonl"
    last = _last_hashes(path)
    if last.get(row["rid"]) == h:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**body, "built_at": now.isoformat(timespec="seconds"), "hash": h}, ensure_ascii=False) + "\n")
    last[row["rid"]] = h
    return True
