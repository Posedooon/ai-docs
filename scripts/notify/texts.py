"""処理と警告の名前 → 通知に載せる普通の言葉(設計 3 章)。

出どころは logs/live_launcher_status.json の jobs のキーと warnings の頭の言葉
(scripts/live_launcher.py の warn と OPERATIONS_LIVE.md の 1・3 章から集めた)。
表に無い警告は plain が None を返す。呼び手は文を流さず「そのほかの警告 n 件」と件数だけ書く。
ここの文にはパス・URL・処理の内部の記号を入れない。
"""

from __future__ import annotations

import re

# 処理の名前(launcher の子の名前と、status の jobs のキー)
JOBS = {
    "jra_races": "中央の開催の確認",
    "jra_morning": "中央の朝の版",
    "jra_pre": "中央の30分前の版",
    "jra_bias": "中央の当日の偏り",
    "nar_predict": "地方の朝の予想",
    "nar_pre": "地方の30分前の確かめ",
    "nar_bias": "地方の当日の偏り",
    "weekend_batch": "中央の夜の一括処理",
    "batch_catchup": "逃した夜の一括処理の取り戻し",
    "odds_digest": "発走前のオッズの指紋",
    "odds_eval": "中央のオッズの記録の事後の区分",
    "bets_settle": "自分の馬券の精算",
    "banei_plan": "ばんえいの記録の予定",
    "banei_snap": "ばんえいのオッズの記録",
    "banei_db": "ばんえいの通過順位の取得",
    "T3 odds_capture": "中央のオッズの記録",
    "odds_capture": "中央のオッズの記録",
    "build_site": "サイトの作り直し",
    "サイトの作り直し": "サイトの作り直し",
    "調教の取得": "調教の取得",
    "server": "閲覧のサーバー",
}

# 警告の頭の言葉(先頭の「HH:MM 」を外して前方一致。長い・細かい物を先に)
WARNINGS = (
    ("全体を止めている", "自動運用の全体が止まっています。原因を確かめてから止めの印を消し、起動し直してください。"),
    ("地方の取得が 2 開催日続けて通信の不調", "地方の取得が 2 開催日続けて通信の不調です。地方のページが開けるか確かめてください。"),
    ("固定が合わない", "固定のハッシュが合いません。記録と予想が黙って止まります。"),
    ("影の記録が 0 件", "発走前の記録が 0 件です。記録は後から作れません。"),
    ("記録の書き込みに失敗したレース", "記録の書き込みに失敗したレースがあります。"),
    ("地方 DB にレースの無い日", "地方の DB にレースの無い日があります。"),
    ("次の T3 の朝の予想が止まる未コミットの変更", "未コミットの変更があり、次の中央の朝の予想が止まります。"),
    ("T3 の朝の予想を止める変更があるかを確かめられなかった", "中央の朝の予想を止める変更があるかを確かめられませんでした。"),
    ("T3 が朝の予想を出さなかった", "中央のオッズの記録が朝の予想を出さなかったので、朝の版を代わりに始めました。"),
    ("T3 の朝の予想が30分で終わらない", "中央のオッズの記録の朝の予想が 30 分で終わらないので、朝の版を代わりに始めました。"),
    ("T3(odds_capture)が終了コード", "中央のオッズの記録が失敗で終わりました。"),
    ("T3 は今日すでに起動されている", "中央のオッズの記録は今日すでに起動されています(自動では起動し直しません)。"),
    ("残っている lock", "途中で終わった処理の lock が残っています(自動では消しません)。"),
    ("ほかの処理: 0B41 の取得が止めの印", "時系列のオッズ(単勝・複勝)の取得が止めの印で止まっています。"),
    ("ほかの処理: 0B42 の取得が止めの印", "時系列のオッズ(馬連)の取得が止めの印で止まっています。"),
    ("ほかの処理: 自動購入が止めの印", "中央の自動購入が止めの印で止まっています。"),
    ("ほかの処理: ディスクの空き", "ディスクの空きが少なくなっています。"),
    ("調教の取得が stopped", "調教の取得が止まっています(再開はユーザーの判断)。"),
    ("調教の取得の trial_start がログに無い", "調教の取得を起動できませんでした。"),
)

# 頭に処理の名前が付く警告({job} は JOBS で直す。表に無い処理なら None)
JOB_WARNINGS = (
    (re.compile(r"^(?P<job>.+?) は通信の不調で刻みを飛ばした"), "{job}が通信の不調で 1 回飛ばしました(次の回で取り直します)。"),
    (re.compile(r"^(?P<job>.+?) をその日は止めた"), "{job}を今日は止めました(明日は自動で再開します)。"),
    (re.compile(r"^(?P<job>.+?) が 10 分を超えて動いている"), "{job}が 10 分を超えて動いています。"),
)

_TIME = re.compile(r"^\d{1,2}:\d{2}\s+")
_DIGITS = re.compile(r"\d+")


def _strip(text: str) -> str:
    return _TIME.sub("", (text or "").strip())


def _match(text: str) -> tuple[str, str] | None:
    """(区別の鍵, 普通の言葉)。表に無ければ None。"""
    t = _strip(text)
    if t in JOBS:
        return f"job:{t}", JOBS[t]
    for i, (head, plain_text) in enumerate(WARNINGS):
        if t.startswith(head):
            return f"w:{i}", plain_text
    for i, (pat, tmpl) in enumerate(JOB_WARNINGS):
        m = pat.match(t)
        if m and m.group("job") in JOBS:
            return f"j:{i}:{m.group('job')}", tmpl.format(job=JOBS[m.group("job")])
    return None


def plain(name: str) -> str | None:
    """処理の名前か警告の文 → 普通の言葉。表に無ければ None(文を流さない)。"""
    m = _match(name)
    return m[1] if m else None


def head(text: str) -> str:
    """警告の同じ物を見分ける鍵(時刻と数字を外した頭の言葉。表にあれば表の行)。"""
    m = _match(text)
    if m:
        return m[0]
    t = _DIGITS.sub("", _strip(text))
    for sep in ("(", "(", ":", ":", "。"):
        t = t.split(sep, 1)[0]
    return "x:" + t.strip()[:40]
