"""phase288 当日の中央の天候・馬場(設計 reports/phase288_weather_live_design.md 5 章)。1・2 本目(WE の読みとたたみ方)・
試しの開催日の守り・3 本目(取れた時刻の写しの選び方)・4 本目(守る窓)。JV-Link は呼ばない。"""
from __future__ import annotations

from datetime import datetime, timedelta

import weather_live as wl
import weather_live_run as wr

D = "2026-11-15"


def we(jyo: str, hhmm: str | None, kind: str, w: str, t: str, d: str, pw: str = "0", pt: str = "0", pd: str = "0",
       kubun: str = "1", day: str = "20261115", order: int = 0, made: str | None = None) -> dict:
    """仕様 102 の並びで WE の 1 行(40 バイト)を作って読む。hhmm が None = 発表時刻 00000000(初めの状態。実データでは前の日の作成)。"""
    ann = "00000000" if hhmm is None else f"{day[4:]}{hhmm}"
    rec = f"WE{kubun}{made or day}{day[:4]}{day[4:]}{jyo}0504{ann}{kind}{w}{t}{d}{pw}{pt}{pd}".encode("ascii")
    assert len(rec) == 40
    return wl.parse_we(rec, order)


def test_change_rows_do_not_erase_and_fold_by_announced_time():
    """変更識別 2 の行(馬場 0)で芝・ダートの今の値を消したら、または発表時刻でなく行の順でたたんだら落ちる。"""
    rows = [we("03", None, "1", "1", "1", "1", order=0, made="20261114"),  # 初め(前の日の作成・時刻なし): 晴・芝 良・ダ 良
            we("03", "1130", "2", "2", "0", "0", "3", order=1),            # 11:30 天候の変更: 雨 → 曇(馬場は 0)
            we("03", "1015", "2", "3", "0", "0", "1", order=2),            # 10:15 天候の変更: 晴 → 雨。応答の中では後ろ
            we("03", "1210", "3", "0", "2", "2", "0", "1", "1", order=3)]  # 12:10 馬場の変更: 稍重・稍重(天候は 0)
    st, flags = wl.fold(rows, D)
    assert flags == []
    assert (st["03"]["weather"]["value"], st["03"]["turf"]["value"], st["03"]["dirt"]["value"]) == ("曇", "稍重", "稍重")
    mid, _ = wl.fold(rows, D, until=datetime.fromisoformat(f"{D}T11:00:00+09:00"))
    assert (mid["03"]["weather"]["value"], mid["03"]["turf"]["value"]) == ("雨", "良")


def test_probe_not_before_last_race_plus_30_min():
    """開催日に最後のレースの発走 + 30 分より前に呼べてしまったら(開催日の他の係を待たせる)、または開催日でない日に呼べなかったら落ちる。"""
    posts = {"202605050412": f"{D}T16:25:00+09:00", "202603030401": f"{D}T09:50:00+09:00"}
    pt = lambda day: posts if day == D else {}  # noqa: E731
    assert wl.race_day_busy(D, datetime.fromisoformat(f"{D}T16:54:00+09:00"), pt) is not None
    assert wl.race_day_busy(D, datetime.fromisoformat(f"{D}T16:55:00+09:00"), pt) is None
    assert wl.race_day_busy("2026-11-16", datetime.fromisoformat("2026-11-16T12:30:00+09:00"), pt) is None


def test_zero_codes_stay_unknown_and_bad_rows_are_flagged():
    """コード 0 の項目を晴・良として出したら、またはデータ区分が 1 でない行・別の日の行を読んだら落ちる(確認できない)。"""
    rows = [we("05", "0900", "2", "1", "0", "0", order=0),                    # 天候だけ分かる(馬場は 0)
            we("08", "0900", "1", "2", "3", "3", kubun="0", order=1),         # データ区分 0
            we("08", "0905", "1", "2", "3", "3", day="20261114", order=2)]    # 別の日
    st, flags = wl.fold(rows, D)
    assert st["05"]["weather"]["value"] == "晴"
    assert st["05"]["turf"] is None and st["05"]["dirt"] is None
    assert "08" not in st and len(flags) == 2


def _snap(slot, hm: str, state: dict, ok: bool = True) -> dict:
    return {"kind": "result", "slot": slot, "called": True, "called_at": f"{D}T{hm}:00+09:00", "class": "ok" if ok else "temp",
            "snapshot": ok, "state": state}


def test_state_at_uses_only_last_snapshot_taken_before_t():
    """時刻 t の値に、失敗した回か t の後に取れた回(後から取った写しを含む)の写しを使ったら、または前の回にあって今回に無い行を
    残したら落ちる。"""
    a = {"03": {"weather": {"value": "晴"}}, "05": {"weather": {"value": "晴"}}}
    b = {"05": {"weather": {"value": "曇"}}}  # 03 の行が無い回
    rows = [_snap(0, "10:00", a), _snap(1, "10:10", {"05": {"weather": {"value": "雨"}}}, ok=False),  # 失敗の回
            _snap(2, "10:20", b), _snap("catchup", "18:00", {"05": {"weather": {"value": "雪"}}})]   # 後から取った写し
    t = lambda hm: datetime.fromisoformat(f"{D}T{hm}:00+09:00")  # noqa: E731
    assert wr.state_at(rows, t("10:15"))[0] == a
    assert wr.state_at(rows, t("10:20"))[0] == a  # ちょうど取れた時刻の値はまだ前の写し
    assert wr.state_at(rows, t("10:25"))[0] == b and wr.state_at(rows, t("19:00"))[0] == b
    assert wr.state_at(rows, t("09:59"))[1] is None


def test_lock_not_taken_when_35s_call_hits_guard_windows():
    """phase240 の T10・T2、242 の TL、246 の 1 回目と取り直しの窓に、最長 35 秒の呼び出しがかかる時刻に lock を取りに行ったら落ちる
    (窓の値は hour_move_ops.json のまま。かかるかはこの係の最長の秒で見る)。"""
    cfg = wr.load_config()
    ops = wr.load_hm_ops(cfg)
    rid = "202605050411"
    post = datetime.fromisoformat(f"{D}T15:25:00+09:00")
    w, g = int(cfg["worst_call_sec"]), ops["guard"]

    def busy(s, late=(), late_on=False, drop_on=False, r246=(), on246=False):
        others = {"late": list(late), "late_active": late_on, "drop": [], "drop_active": drop_on}
        t = post + timedelta(seconds=s)
        b = wr.make_blocked(D, {rid: post}, cfg, ops, now=lambda: t, state=lambda d: (others, list(r246), on246), short=lambda x: None)
        return b(None) is not None
    for name in ("late_t10", "late_t2"):  # phase240 の 1 回目
        a = g[name][0]
        assert busy(a - w + 1, late_on=True) and not busy(a - w, late_on=True) and not busy(g[name][1], late_on=True)
    retry = [{"kind": "result", "race_id": rid, "slot": "T10", "class": "temp"}]  # 1 回目が ok でない → 取り直しの窓
    a = g["late_t10_retry"][0]
    assert busy(a - w + 1, late=retry, late_on=True) and not busy(g["late_t10"][0] - w + 1, late=retry, late_on=True)
    a = g["drop_tl"][0]  # phase242 の TL と送り
    assert busy(a - w + 1, drop_on=True) and not busy(a - w, drop_on=True)
    a = cfg["phase246_guard_sec"][0]  # phase246 の 1 回目・取り直し(ok か 2 回で外す)
    one = [{"kind": "result", "race_id": rid, "class": "temp"}]
    assert busy(a - w + 1, on246=True) and busy(a - w + 1, r246=one, on246=True) and not busy(a - w, on246=True)
    assert not busy(a - w + 1, r246=one * 2, on246=True) and not busy(a - w + 1, r246=[{**one[0], "class": "ok"}], on246=True)