"""案内・偏り(phase251 で build_site.py から分けた)。

元は scripts/build_site.py。中身は変えず、最上位の文を元の順のまま移しただけ(phase251 split_build_site が作る)。
build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from site_base import (
    TRACKS,
    e,
    DANGER_TITLE,
    EXTRA_DB,
)
from site_html import (
    pct,
)


GUIDE_JS = """<script>
(function(){function op(){if(location.hash==='#guide'){var g=document.getElementById('guide');if(g){g.open=true;g.scrollIntoView()}}}
window.addEventListener('hashchange',op);op()})();
</script>"""


def guide_cards_html(rules: dict) -> str:
    """見方の説明のカード(2列。旧 guide.html の中身)。"""
    def cut(prof):
        r = rules.get(prof)
        if not r:
            return "確認できない"
        g = r.get("grade_cutoffs") or []
        return (f"見送りの基準 {pct(r.get('skip_cutoff'))} / 信頼度の下限 " + " ".join(f"{s} {pct(c)}" for s, c in zip("SABC", g)))
    cards = [
        ("判定(買い/少額/見送り)と信頼度",
         "1. 次のどれかなら「見送り」(信頼度D): 2歳戦・新馬戦、情報不足(開催日・馬番が不明、5頭未満)、自信スコアが基準未満。<br>"
         "2. 過去の成績がない馬が半分以上なら「少額」。<br>3. どれにも当たらなければ「買い」。自信スコアで信頼度 S〜C。<br>"
         f"自信スコア = 本命が複勝に入る確率(8頭以上は3着内率、7頭以下は連対率)。<br>A1: {e(cut('A1'))}<br>v2: {e(cut('v2'))}<br>"
         "基準は過去のレースの自信スコアの分布から事前に決めた値。既存の判定条件・しきい値をそのまま使い、表示の作業で変えない。"
         "オッズ(人気とのズレ・期待値)は判定に使わない。見送りのレースの買い目は参考。"),
        ("騎手補正マーク", "既存の記録が示す補正を馬名の近くに「騎手補正(参考)」と出す。対象の騎手がいないレースと計算できなかったレースは記録で区別できないため、"
                    "どちらも「該当なし(または計算できず)」。買い目・判定には使っていない。"),
        ("危険な人気馬", f"{e(DANGER_TITLE)}前走は芝・ダートの平地のレース(新馬戦を除く、5頭以上)の直近の1走。人気は発走前のオッズ"
                   "(一括の予想は確定オッズ、発走前でオッズが無い予想は判定しない)。参考情報で、既存の買い判定を自動で否定する用途にはしない"
                   "。印の付く馬がいなければ「該当なし」、判定の条件に当たらなければ「判定できない(理由)」。"),
        ("結果・評価期間", "予想時点と結果確定後を分ける。回収率の表は発走前に出した予想で数えるのが既定で、一括の予想にも切り替えられる。対象数・指標の定義を明記する。"
                    "結果状態(上から順に最初に当たったもの): 結果待ち / 結果未取得 / 見送り / 買い目A 的中 / ◎取消 / 返還 / 払戻を確認できない / 買い目A 不的中。"
                    "取消・除外 = 着順も単勝オッズも無い馬(競走中止は含めない)。結果の無いレースを不的中にはしない。地方は「結果あり」「中止」だけ。"),
        ("3着内率と印", "3着内率: このレースを100回走ったら何回3着以内に入るか、というモデルの推定。勝率 ≦ 連対率 ≦ 3着内率で、全馬の合計はそれぞれ1・2・3。"
                   "◎○▲△☆ は3着内率の順の1〜5位(人気順ではない)。隣の馬と同じ値なら「同率」と添える(並びは決め直さない)。"
                   "中央の画面の印は 2026-11-14 から予想2(それより前は予想1)。判定・買い目A・成績の集計は予想1。"),
        ("枠と馬番", "枠は JRA の枠色と数字で出し、馬番とは別の列にする。馬番の箱の背景は枠色。枠が分からないときは「—」(馬番から計算しない)。"),
        ("おすすめと次に発走するおすすめ", "中央の発走前の予想(手・自動)で、A1 の判定が「買い」「少額」のレース。一括の予想(レース後に作成)と、発走時刻より後に作った予想は入れない。"
                           "トップの右の欄は、今日なら次に発走するおすすめ、ほかの日は最初のおすすめ(新しく1頭を選ぶことはしない)。"),
        ("買い目A(本線)と買い目B(押さえ・穴目)", "買い目A は的中率を優先した少ない点数の組み合わせ。推定的中率はモデルの値で、保証ではありません。"
                                    "結果が出たら各点に「的中/外れ/返還」。点数と購入想定額(1点100円)を出す(見送りのレースは参考なので出さない)。"
                                    "期待値は算出の根拠を確認できないため出さない。買い目B は参考で、折りたたんである。"),
        ("回収率・的中率(印の買い目の固定ルール・参考)",
         "印 ◎○▲△☆ から次の買い目を作り、1点100円で買ったとして数える(実際の購入とは関係ない)。"
         "単勝 ◎・○(2点)/ 複勝 ◎(1点)/ 馬連 ◎○ から ◎○▲△☆(7点)/ 3連複 ◎ から ○▲△☆ の2頭(6点)/ 3連単 ◎○ を軸に ▲ または △ との3頭の並べ替え(12点)。"
         "3着内率が同じ値の馬(「同率」)は、表示している印の並びのまま数える。"
         "回収率 = 払戻額 ÷ 購入想定額、的中率 = 的中レース ÷ 対象レース(同じレースで複数の点が当たっても1)。総合 = 単勝・複勝・馬連の3つとも数えられるレースだけで、"
         "払戻と購入想定額を足して割る(券種の回収率の平均ではない)。3連複・3連単は総合に入れない。<br>"
         "集計から外すもの(件数を出す): 指数を確認できない(3着内率の無い馬がいる)/ 組めない(頭数が足りない)/ 結果待ち / 結果未取得 / "
         "払戻の行なし(発売なし・取り込みの欠け)/ 照合できない(買い目の馬が結果の表に無い)/ ◎取消 / 返還(一部返還を含む。返還の点だけを除く計算はまだ決めていない)。"
         "予想は「表示した予想(発走前)」と「一括の予想(レース後に作成)」を選べる(既定は表示した予想)。範囲の既定は判定が買い・少額のレース。確認期間の事前登録の主指標ではない。"
         "地方は同じ規則で別の欄に参考として出す(馬連は ◎ から ○▲△ の3点。中央と合計しない。モデルの合否には使わない)。"),
        ("予想の履歴と表示している予想", "発走前の予想の最初と最終(表示中)を並べる。予想の記録は追記だけで、後から上書きしない。"
                           "「発走前」= 発走前に作った予想。「自動」= 自動で作った発走前の予想(朝の版と発走30分前の版。オッズは netkeiba。成績の判定には使わない)。"
                           "「一括」= 結果の取り込み後に作った予想(レース前には見られなかった)。人気は中間オッズの時点の単勝オッズの順で、前日のオッズなら「前日」と表示する。"),
        ("展開予想", "過去の位置取りから並べた隊列。3角の順位相関は約0.46、先頭の的中は約26%。ペースはほぼ予想できないため、自動では予想しない。"),
        ("netkeiba と地方", "レースのページから netkeiba のそのレースのページ(結果の前は出馬表、後は結果)を開ける。このサイトを作るときにはネットワークを使わない。"
                         "地方は暫定版(未承認モデル)で、判定・買い目は地方の暫定の基準で出す(中央とは別。<a href='nar_guide.html'>地方の見方</a>)。"),
    ]
    return "<div class='two'>" + "".join(f"<section class='info'><h3>{e(t)}</h3><p>{h}</p></section>" for t, h in cards) + "</div>"


BIAS_DAYS = 7  # トラックバイアスのページに出す直近の開催日の数


def bias_rows(extra_db: Path = EXTRA_DB, nar_db: Path | None = None, nar_names: dict | None = None) -> list[dict]:
    """場・芝ダごとの当日の内外の偏りの、その日の最後の記録(中央 track_bias_live・地方 nar_bias_live。読むだけ)。
    地方の「表示しない」段階(phase52 6章 中2 の hidden)の行は使わない。"""
    out = []
    for region, path, table, lean in (("jra", extra_db, "track_bias_live", "favored"), ("nar", nar_db, "nar_bias_live", "lean")):
        if path is None or not Path(path).exists():
            continue
        try:
            c = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=30)
            c.row_factory = sqlite3.Row
            hidden = " AND stage != 'hidden'" if region == "nar" else ""
            q = (f"SELECT t.date, t.track, t.surface, t.computed_at, t.{lean} AS lean, t.strong, t.n_prior, t.b_day, t.excluded FROM {table} t "
                 f"JOIN (SELECT date, track, surface, MAX(computed_at) AS m FROM {table} WHERE 1=1{hidden} GROUP BY date, track, surface) x "
                 f"ON t.date = x.date AND t.track = x.track AND t.surface = x.surface AND t.computed_at = x.m")
            rows = [dict(r) for r in c.execute(q)]
            c.close()
        except sqlite3.OperationalError:
            continue  # 表がまだ無い
        for r in rows:
            name = TRACKS.get(r["track"], r["track"]) if region == "jra" else (nar_names or {}).get(r["track"], f"場{r['track']}")
            out.append({**r, "region": region, "name": name})
    seen = {}
    for r in out:  # 同じ場・芝ダ・時刻の重なり(同じ計算の複数の行)は1つに
        seen[(r["date"], r["region"], r["name"], r["surface"])] = r
    return sorted(seen.values(), key=lambda r: (r["date"], r["region"], r["name"], r["surface"]), reverse=True)
