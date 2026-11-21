"""個人用の予想サイト(静的)を viz/site/ に生成する(reports/phase20_site_design.md v3)。

- 個人用。公開しない(ブラウザでファイルを開いて見る)。サーバの起動・アップロードはしない。リンクはすべて相対。
- DB(keiba.db)は読み取り専用で開く。ネットワークにはアクセスしない。予想・モデル・判定の規則は変えない(表示だけ)。
- 表示する予想: 発走前の予想(select_predictions "pre_race")、なければ一括の予想("batch")。
- 成績・日別の的中数は、確認期間の判定と同じ規則(主指標 = 一括の予想)で数える。回収率・期待値は出さない。

使い方: python scripts/build_site.py  → viz/site/index.html をブラウザで開く

置き場所(phase251、2026-11-09 に機械で分けた。中身は変えず移しただけ)。新しく足す物は下の所へ:
- 札(central_*・*_tags)とレース詳細の部品 → site_race.py
- 展開の図・隊列・ペース・坂 → site_shape.py
- 的中・校正・回収率の表 → site_results.py
- 日・トップ・直前のカードと行 → site_day.py
- 案内・偏りの部品 → site_trends.py
- 小さな HTML の部品 → site_html.py、共有の定数と小さな関数 → site_base.py
- このファイルに残す物: build()・main()・page() と、page() を呼ぶページ(race_page・day_page・index_page 等)、
  先頭の try の import(site_bets 等)の名前や、テストが差し替える名前(JRA_LIVE_DIR・LAUNCHER_DIR・PREV)を使う物。
- site_*.py に関数を足したら、下の from site_* import (...) にも名前を足す(build_site.<名前> の呼び方と race_page などから使うため)。
  site_*.py から build_site を import しない(読み込みの輪になる)。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
from datetime import date as _date
from datetime import datetime, timedelta, timezone
from pathlib import Path

# phase251: 下の名前は site_*.py に移した(中身は変えず移しただけ)。build_site.<名前> の呼び方を残すため全部読み込み直す
from site_base import (  # noqa: F401
    ROOT,
    CONFIRM_FROM,
    CONFIRM_WEEKS,
    KINDS,
    TRACKS,
    WAKU_COLORS,
    MIN_HEAD_COUNT,
    _DATA,
    JST,
    e,
    SORT_JS,
    HL_SORT,
    NAV_ITEMS,
    BOTTOM_NAV,
    MINE_PAGES,
    NAR_PAGES,
    BUILT_JS,
    PREV,
    NAV_CENTRAL,
    BUILT,
    NETKEIBA_JRA,
    NETKEIBA_NAR,
    MARKS,
    nfkc,
    results,
    X1Index,
    course_distance,
    popularity,
    danger_horses,
    danger_check,
    DANGER_TITLE,
    honmei,
    finish_of,
    horse_num,
    num_frame,
    pre_race_history,
    _read_json,
    _after,
    is_recommended,
    main_v2,
    main_pred,
    pick_shown,
    STATS_SOURCES,
    BIAS_FROM,
    EXTRA_DB,
)
from site_html import (  # noqa: F401
    bottom_nav_item,
    NEXT_JS,
    heading,
    stat,
    panel,
    pct,
    waku,
    num_chip,
    fin_badge,
    hl_row,
    combo_html,
    verdict_tag,
    grade_class,
    skip_reasons,
    reason_text,
    short_reason,
    src_mark,
    src_note,
    odds_time,
    bet_lines,
    annotate_bet,
    plan_b_section,
    hit_tag,
    _st,
    state_tag,
    jra_state,
    honmei_result,
)
from site_shape import (  # noqa: F401
    PACE_ACC_FILE,
    POS_GROUPS,
    SIDE_LABEL,
    _pace_acc,
    replay_horses,
    replay_race,
    pos_group,
    LANE_FILL,
    LANE_FILL_DIRT,
    LANE_PLAIN,
    LANE_INK,
    LANE_RAIL,
    LANE_RAIL_INK,
    LANE_ORDER,
    course_direction,
    lane_c,
    bias_diagram,
    HANA_DAYS,
    hana_line,
    pace_line,
    favor_table,
    favor_lines,
    fprob_text,
    flow_short,
    flow_nums,
    flow_lines,
    shape_notes,
    formation_groups,
    anim_html,
    anim_details,
    ADJ_PAST_CHECK,
    jockey_adj_section,
)
from site_race import (  # noqa: F401
    a1_signal,
    netkeiba_link,
    race_nav,
    hm_label,
    ordered_probs,
    tie_flags,
    signal_tag,
    num_box,
    _who,
    pick_card,
    reference_empty,
    reference_card,
    trial_section,
    _graded_special,
    graded_section,
    graded_tags,
    trial_tags,
    central_signals,
    _record_error,
    signal_tags,
    central_fade,
    fade_tags,
    central_unwon,
    unwon_tags,
    central_handicap,
    handicap_tags,
    central_hour_move,
    hour_move_tags,
    central_slope_fast,
    slope_fast_tags,
    central_train_kind,
    train_kind_tags,
    central_race_level,
    race_level_tags,
    central_gauge,
    gauge_buy_html,
    gauge_html,
    gauge_card_tags,
    central_yosou3,
    yosou3_panes,
    central_three_views,
    three_views_tags,
    central_jockey_track,
    jockey_track_tags,
    central_first_blinker,
    first_blinker_tags,
    central_wet_sire,
    wet_sire_ext,
    central_super_danger,
    super_danger_fold,
    hour_move_missing,
    jump_tags,
    main_bets_panel,
    history_info,
    info_note,
    mark_bets_section,
    review_info,
    MODEL_LABELS,
    MODEL_JS,
    model_compare_line,
    _card_horses,
    load_bias_live,
    central_bias_strong,
)
from site_results import (  # noqa: F401
    GRADE_ORDER,
    plan_status,
    grade_key,
    plan_records,
    RULE_LABEL,
    calib_table,
    AREA_JS,
    area_block,
    plan_calib_panel,
    grade_hit_table,
    grade_hit_panel,
    stats_records,
    weekly_html,
    nar_roi_section,
    ROI_SCOPES,
    ROI_JS,
    _roi_rows,
    _sub_table,
    roi_views,
    roi_section,
    ci_words,
)
from site_day import (  # noqa: F401
    today_day,
    TOP_SUMMARY_ROI,
    top_summary,
    top_summary_nar,
    SOON_HELPERS,
    soon_helpers,
    STATE_FILTER,
    TOP_JS,
    _sort_key,
    _adj,
    upset_tag,
    race_card,
    bias_strong_tag,
    lean_strong_tag,
    race_row,
    hon_finish_text,
    result_parts,
    result_line,
    alert_item,
    nar_row,
    feature_card,
    recent_review,
    prev_day_links,
    next_day_links,
)
from site_trends import (  # noqa: F401
    GUIDE_JS,
    guide_cards_html,
    BIAS_DAYS,
    bias_rows,
)

sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import results_rules as rr  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.plan_b import BET_TYPES as PLAN_B_TYPES  # noqa: E402
from keiba_ai.plan_b import FORM_LABELS  # noqa: E402
from keiba_ai.plan_b import FORMS as PLAN_B_FORMS  # noqa: E402
from keiba_ai.tracking import AUTO_FLAG, PRE_RACE_FLAGS, evaluate_predictions, honmei_agreement, select_predictions  # noqa: E402

# 見た目はモック(ai-docs の main の reports/visualization_ui_mock_v1.html)に準拠する(phase62 10章)。
# 前半はモックの CSS をそのまま写し、後半はモックに無い部品(仕様・これまでの決定で要るもの)を同じ色・形で足す
CSS = """
:root{color-scheme:dark;--bg:#0b1117;--panel:#141f29;--line:#2a3945;--txt:#edf3f6;--muted:#a9b6c0;--lime:#c5f36b;--amber:#ffcc75;--red:#ff858a;--blue:#83c9ff}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(ellipse at 80% 0,#24372b,transparent 38%),var(--bg);color:var(--txt);font:15px/1.55 system-ui,-apple-system,"Noto Sans JP",sans-serif}
.wrap{max-width:1280px;margin:auto;padding:0 24px 36px}
.top{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;min-height:76px;border-bottom:1px solid #ffffff14}
.brand{display:flex;align-items:center;gap:10px;font-weight:900;letter-spacing:.1em;color:var(--txt);text-decoration:none}
.logo{display:grid;place-items:center;width:36px;height:36px;border-radius:10px;background:var(--lime);color:#17210c;font-size:20px}
.brand small{display:block;color:var(--muted);font-size:10px}
.nav{display:flex;gap:4px;flex-wrap:wrap}
.nav a,.filter{border:1px solid transparent;border-radius:9px;padding:8px 11px;background:transparent;color:var(--muted);font:inherit;font-size:12px;font-weight:800;cursor:pointer;text-decoration:none}
.nav a.active,.filter.active{color:var(--lime);background:#c5f36b19;border-color:#c5f36b42}
.mock{font-size:10px;font-weight:900;letter-spacing:.07em;color:#c2cdd4;border:1px solid #72808b66;border-radius:7px;padding:5px 8px;white-space:nowrap}
.page{padding-top:27px}
.eyebrow{color:var(--lime);font-size:10px;font-weight:900;letter-spacing:.16em}
.heading{display:flex;justify-content:space-between;align-items:end;gap:14px;margin:7px 0 20px}
.heading h1{font-size:clamp(25px,3vw,35px);line-height:1.2;letter-spacing:-.04em;margin:5px 0}
.muted{color:var(--muted)}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:11px;margin-bottom:17px}
.stat,.panel,.feature,.info{background:linear-gradient(145deg,#18242e,#111922);border:1px solid var(--line);border-radius:15px}
.stat{padding:15px}
.stat label,.stat small{display:block;color:var(--muted);font-size:11px}
.stat strong{display:block;font-size:26px;color:var(--lime);margin:4px 0}.stat strong.plain{color:var(--txt)}.stat strong.neg{color:var(--red)}
.grid{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(260px,.9fr);gap:15px;align-items:start}
.panel{overflow:hidden}
.ph{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:15px 17px;border-bottom:1px solid #ffffff12}
.ph h2{font-size:15px;margin:0}
.ph p{font-size:11px;color:var(--muted);margin:3px 0 0}
.filters{display:flex;gap:4px;flex-wrap:wrap;padding:9px 13px;border-bottom:1px solid #ffffff0c}
.filter{padding:6px 10px;border-color:#ffffff12}
.races{padding:0 12px}
.race{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-areas:"top sig" "name name" "pick pick" "res res" "meta meta";gap:3px 10px;align-items:center;padding:12px 4px;border-bottom:1px solid #ffffff0c;cursor:pointer;color:var(--txt);text-decoration:none}
.race:last-child{border:0}
.time{text-align:center;color:var(--muted);font-size:10px}
.tag{display:inline-block;padding:3px 6px;border-radius:5px;background:#293642;color:#d8e1e6;font-size:10px;font-weight:900}
.tag.nar{background:#293b2a;color:#d0f79b}
.race b{font-size:12px}
.race small{display:block;color:var(--muted);font-size:10px;margin-top:3px}
.signal{display:inline-block;padding:5px 7px;border-radius:6px;font-size:10px;font-weight:900;white-space:nowrap}
.buy{background:#c5f36b19;color:var(--lime)}
.watch{background:#ffcc7519;color:var(--amber)}
.skip{background:#ffffff0b;color:#aab5bd}
.pct{text-align:right;font-weight:900}
.pct small{display:block;color:var(--muted);font-weight:500}
.feature{padding:18px;background:radial-gradient(ellipse at 100% 0,#35472c,transparent 44%),linear-gradient(140deg,#18242a,#111920);border-color:#40543a}
.feature h2{font-size:21px;line-height:1.3;margin:13px 0 4px}
.horse{display:flex;align-items:center;gap:10px;padding:12px;margin:16px 0 10px;border-radius:12px;background:#09120b80;border:1px solid #c5f36b2b}
.horse .num,.num.w{display:grid;place-items:center;width:38px;height:38px;border-radius:8px;background:#f0f0e9;color:#222;font-size:18px;font-weight:950}
.horse b{display:block;font-size:12px}
.horse small{display:block;font-size:10px;color:var(--muted)}
.rate{margin-left:auto;text-align:right;color:var(--lime);font-weight:900;font-size:20px}
.rate small{display:block}
.btn{display:block;width:100%;margin-top:12px;padding:10px;border:0;border-radius:9px;background:var(--lime);color:#17210c;font-weight:900;cursor:pointer;text-align:center;text-decoration:none}
.callout{padding:16px 18px;margin-top:14px}
.callout h3{font-size:13px;margin:0}
.callout p,.info p{font-size:11px;color:var(--muted);margin:9px 0 0}
.golinks{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px;margin-top:12px}
.callout .golinks a{display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:46px;padding:10px 14px;border:1px solid var(--line);border-radius:10px;background:#ffffff0a;color:var(--txt);font-size:14px;font-weight:800;text-decoration:none}
.callout .golinks a span{color:var(--blue)}.golinks a:last-child:nth-child(odd){grid-column:1/-1}.callout .golinks a:hover{border-color:var(--blue);text-decoration:none}
.tablewrap{overflow:auto}
table{border-collapse:collapse;width:100%;min-width:570px}
th,td{text-align:right;padding:12px 14px;border-bottom:1px solid #ffffff0c;font-size:12px;white-space:nowrap}
th{font-size:10px;color:var(--muted)}
th:first-child,td:first-child{text-align:left}
.hi{color:var(--lime);font-weight:900}
.hero{display:grid;grid-template-columns:1.5fr 1fr;gap:14px;margin-bottom:14px}
.info{padding:18px}
.info h2,.info h3{margin:5px 0 8px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}
@media(max-width:800px){.wrap{padding:0 12px 24px}.top{padding:10px 0}.nav{order:3;width:100%;overflow:auto;flex-wrap:nowrap}.nav a{flex:0 0 auto}
.heading{align-items:flex-start;flex-direction:column}.stats{grid-template-columns:repeat(2,1fr)}.grid,.hero,.two{grid-template-columns:minmax(0,1fr)}
.feature{padding:15px}}
/* ここから下はモックに無い部品(仕様・これまでの決定で要るもの)。色・形はモックに合わせる */
a{color:var(--blue)}.info a,.callout a{color:var(--blue)}
.card{background:linear-gradient(145deg,#18242e,#111922);border:1px solid var(--line);border-radius:15px;padding:16px 18px;margin:0 0 14px}
.card>b:first-child,.card summary{font-size:13px}
.panel .body{padding:12px 17px}.panel+.panel,.panel+.card,.card+.panel,.two+.panel,.panel+.two{margin-top:14px}
td.l,th.l{text-align:left;white-space:normal}table.wide td.l{white-space:nowrap}td.num{font-variant-numeric:tabular-nums}.panel .tablewrap table:not(.wide){min-width:0}
.scroll{overflow-x:auto}.scroll table{min-width:0}.tablewrap table.wide{min-width:760px}
th.sort{cursor:pointer}th.sort::after{content:" ↕";opacity:.4}
.rnav{display:grid;grid-template-columns:1fr auto 1fr;gap:8px;max-width:560px;margin:0 auto 6px}
.rnav>*{display:flex;align-items:center;justify-content:center;min-height:44px;padding:6px 12px;border:1px solid #ffffff1f;border-radius:10px;font-size:13px;font-weight:800;color:var(--txt);text-decoration:none;white-space:nowrap}
.rnav .off{border-color:#ffffff0a;color:#5f6d78;font-weight:600}
.info .tablewrap,details.card .tablewrap,details.card .scroll{margin:0 -14px}summary{font-size:13px}
.links a{text-decoration:none;border:1px solid #ffffff12;border-radius:9px;padding:5px 10px;font-weight:800;font-size:12px;color:var(--muted)}
.stat a,.callout a,.info a,.ph a,.panel .body a{color:var(--blue);text-decoration:none;font-weight:700}.stat a:hover,.callout a:hover,.info a:hover,.ph a:hover,.panel .body a:hover{text-decoration:underline}
details{margin:4px 0}summary{cursor:pointer;color:var(--blue);font-weight:700}
.tag.hit{background:#c5f36b19;color:var(--lime)}.tag.miss{background:#ffffff0b;color:#aab5bd}.tag.small{background:#ffcc7519;color:var(--amber)}
.tag.warn{background:#ff858a1a;color:var(--red)}.tag.blue{background:#83c9ff1b;color:var(--blue)}
.tag.warn.strong,.sd-strong>.tag.warn{background:var(--red);color:#2b0a0d}/* phase293: ‼超危険馬と回収率 60% 未満の札は明るい赤の塗りつぶし */
.mark{font-weight:900}.bar{height:4px;background:var(--lime);border-radius:3px;opacity:.7;margin-left:auto}
.waku{display:inline-grid;place-items:center;width:26px;height:22px;border-radius:5px;border:1px solid #ffffff88;font-weight:900;font-size:12px;font-variant-numeric:tabular-nums;vertical-align:middle;flex:0 0 auto}
.waku.nofr{background:#293642;color:var(--txt);border-color:#ffffff33}.combo{white-space:nowrap}
.num.w{border:1px solid #ffffff88}
.note{font-size:11px;color:var(--muted)}.warn{color:var(--red)}.dim{opacity:.6}.sub{color:var(--muted);font-size:12px}
.links{display:flex;gap:10px;flex-wrap:wrap;align-items:center;font-size:12px;margin:-8px 0 16px}
.st{display:inline-block;padding:3px 6px;border-radius:5px;font-size:10px;font-weight:900;white-space:nowrap;background:#ffffff0b;color:#aab5bd}
.st-hit{background:#c5f36b19;color:var(--lime)}.st-wait{background:#83c9ff1b;color:var(--blue)}.st-warn{background:#ff858a1a;color:var(--red)}.st-miss{background:#ffffff0b;color:#aab5bd}
.filters select,.filters label{background:transparent;color:var(--muted);border:1px solid #ffffff12;border-radius:9px;padding:5px 8px;font:inherit;font-size:12px;font-weight:800;max-width:100%}
.ph select{background:var(--panel);color:var(--txt);border:1px solid var(--line);border-radius:7px;padding:5px 8px;font:inherit;font-size:12px;max-width:100%}
.empty{color:var(--muted);font-size:12px;margin:0;padding:13px 4px;border-bottom:1px solid #ffffff0c}
.race .marks{display:block;margin-top:3px;font-size:10px}.race .marks .warn{color:var(--red)}.race .marks .blue{color:var(--blue)}
.race-note{background:#ffcc7512;color:var(--amber);border-radius:6px;margin:8px 0;padding:6px 8px;font-size:10px;font-weight:700}
@media(max-width:800px){.ph{flex-wrap:wrap}.ph select{width:100%}}
.picklist div{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;font-size:12px;padding:4px 0;white-space:nowrap}/* 馬名・3着内率・札を途中で折らない。入らない札は丸ごと次の行へ(2026-11-21) */
.card h2{font-size:15px}.card h3{font-size:13px}
.card.scroll th,.card.scroll td{text-align:left;white-space:normal}.card.scroll td.num{text-align:right}
td:first-child:not(.l),td.num,.card.scroll td.num{white-space:nowrap}/* 券種・払戻・人気を縦に折り返さない(phase74) */
/* phase74: 一覧のカード・切り替え・折りたたみ・下部ナビ */
.rc-top{grid-area:top;display:flex;align-items:baseline;gap:8px;min-width:0}.rc-top .rno{font-weight:900;font-size:15px}.rc-top .rtime{color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
.race>.signal{grid-area:sig;justify-self:end;font-size:12px;padding:6px 10px}.rc-name{grid-area:name;font-size:13px;overflow-wrap:anywhere}
.rc-pick{grid-area:pick;display:flex;align-items:center;gap:6px;font-size:13px;min-width:0}.rc-pick .note{margin-left:auto;white-space:nowrap}
.rc-meta{grid-area:meta;color:var(--muted);font-size:11px;display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center}
.seg{display:flex;gap:4px;padding:10px 13px 0}.seg .filter{flex:1;text-align:center;min-height:40px;font-size:13px}
.chips{display:flex;gap:6px;overflow-x:auto;padding:10px 13px;scrollbar-width:none}.chips .filter{flex:0 0 auto;min-height:36px}
.sec{font-size:13px;margin:14px 4px 2px;color:var(--lime)}.sec.plain{color:var(--txt)}
details.more{margin:8px 0 4px}details.more>summary{padding:12px 4px;min-height:44px;color:var(--muted);font-weight:800;list-style:none}details.more>summary::before{content:"▸ ";color:var(--muted)}details.more[open]>summary::before{content:"▾ "}
.alert{display:flex;gap:8px;align-items:center;padding:10px 4px;border-bottom:1px solid #ffffff0c;color:var(--txt);text-decoration:none;font-size:12px;flex-wrap:wrap}
.hl-row{display:grid;grid-template-columns:20px 28px minmax(0,1fr) auto;grid-template-areas:"mark chip name val" "tags tags tags tags" ". . ext ext";gap:2px 8px;align-items:center;padding:10px 4px;border-bottom:1px solid #ffffff0c}
.hl-tags{grid-area:tags;display:flex;flex-wrap:wrap;gap:4px;min-width:0;margin:2px 0}/* 2026-11-03: 札は馬名の横の細い列でなく横幅いっぱいの行に(スマホで 1 頭が画面の半分になっていた) */
.hl-row:last-child{border:0}.hl-row>.mark{grid-area:mark;text-align:center}.hl-chip{grid-area:chip}.hl-name{grid-area:name;min-width:0;overflow-wrap:anywhere}
.hl-name small{display:block;color:var(--muted);font-size:11px;font-weight:500}.hl-val{grid-area:val;text-align:right;font-weight:900;white-space:nowrap}
.hl-val small{display:block;color:var(--muted);font-size:10px;font-weight:500}.hl-ext{grid-area:ext;color:var(--muted);font-size:11px;display:flex;flex-wrap:wrap;gap:2px 10px}
.hl-row.top .hl-val{color:var(--lime)}.hl-row.off{opacity:.55}.pb h4{font-size:12px;margin:12px 0 4px;color:var(--muted)}.pb .grp{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:12px;margin:4px 0}
.pb .grp b{min-width:3.5em}.shape-ex{margin:4px 0 0}.shape-ex>summary{padding:8px 0;min-height:36px;font-size:12px}.shape-ex p.note{margin:4px 0}
/* 2026-10-18: 着順のバッジ(1 着 金・2 着 銀・3 着 銅・ほか 灰)、一覧のカードの結果の行、印の買い目のカード */
.fin{font-size:12px;font-weight:700;color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}.fin.f3{color:var(--txt);font-weight:900}.fin.fx{color:var(--muted)}
.hl-row.hasfin{grid-template-columns:34px 20px 28px minmax(0,1fr) auto;grid-template-areas:"fin mark chip name val" ". tags tags tags tags" ". . . ext ext"}.hl-fin{grid-area:fin;text-align:center}
.rc-res{grid-area:res;display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;font-size:12px}.rc-res .lbl{color:var(--muted)}.rc-res .pl{display:inline-flex;align-items:center;gap:3px}
/* 2026-10-22(Issue #18・#20): ◎の着順を目立たせる。荒れ・大荒れのタグ(◎の3着内率の目安) */
.rc-res .hon{display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border-radius:6px;background:#c5f36b12;border:1px solid #c5f36b33}.rc-res .hon .fin{font-size:14px}
.tag.upset{background:#ffcc7519;color:var(--amber)}.tag.upset.big{background:#ff858a1a;color:var(--red)}
.betcard{padding:10px 2px;border-bottom:1px solid #ffffff0c}.betcard:last-child{border:0}.bc-h{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px;margin-bottom:6px}.bc-h b{font-size:14px}
.bk{display:inline-block;white-space:nowrap;border:1px solid var(--line);border-radius:6px;padding:2px 7px;margin:2px 4px 2px 0;font-size:12px;font-variant-numeric:tabular-nums}.bk.hit{border-color:var(--lime);color:var(--lime);font-weight:800}
.bnav{display:none}
.mine-sw{display:inline-flex;gap:4px;padding:3px;border:1px solid var(--line);border-radius:10px;background:var(--panel)}
.links .mine-sw a{padding:8px 16px;margin:0;border:0;border-radius:7px;background:none;color:var(--muted);font-weight:800;text-decoration:none;min-height:36px;display:inline-flex;align-items:center}
.links .mine-sw a.on{background:var(--lime);color:#17210c}
@media(max-width:800px){.top .nav{display:none}.top{min-height:58px}.page{padding-top:14px}.heading{margin:4px 0 12px}.heading h1{font-size:22px}
.stats{gap:8px}.stat{padding:10px 12px}.stat strong{font-size:20px;margin:2px 0}.stat small{font-size:10px}body{padding-bottom:calc(68px + env(safe-area-inset-bottom))}
.bnav{display:grid;grid-template-columns:repeat(3,2fr) 76px repeat(2,3fr);position:fixed;left:0;right:0;bottom:0;z-index:20;background:#0b1117f0;backdrop-filter:blur(8px);border-top:1px solid var(--line);padding:4px 4px calc(4px + env(safe-area-inset-bottom))}
.bnav a{display:flex;align-items:center;justify-content:center;min-height:48px;border-radius:9px;color:var(--muted);font-size:11px;font-weight:800;text-decoration:none;text-align:center}
.bnav a.active{color:var(--lime);background:#c5f36b14}}
.tag[title],.fin[title]{cursor:pointer}
.hl-tags .tag[title]::after{content:" ▾";opacity:.7}/* phase228: 馬の行の札は押すと説明が出ると分かるように */
.tip{position:absolute;z-index:40;max-width:min(340px,calc(100vw - 16px));background:#1d2a34;color:var(--txt);border:1px solid var(--line);border-radius:10px;padding:8px 11px;font-size:12.5px;font-weight:500;line-height:1.55;box-shadow:0 8px 24px #0009;white-space:normal}
/* 2026-10-26: 見た目の統一(余白・判定の位置・右の列・絞り込みの行・文字の大きさ) */
.mt{margin-top:14px}.eyebrow.ref{color:var(--red)}
.mpick .stats{grid-template-columns:repeat(2,minmax(0,180px));margin:14px 0 6px}
.ref-line{margin:12px 0 0;padding-top:10px;border-top:1px solid #ffffff12}.ref-line .eyebrow{margin-right:6px}
.hero.solo{grid-template-columns:minmax(0,1fr)}
.cmpline{padding:12px 16px}.cmp-row{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;padding:5px 0}.cmp-row+.cmp-row{border-top:1px solid #ffffff12}
.cmp-marks{display:flex;flex-wrap:wrap;gap:2px 10px}
.hero.solo .mpick{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:4px 32px;align-items:center}
.signal.adj{background:#83c9ff1b;color:var(--blue)}.signal.danger{background:#ff858a1a;color:var(--red)}
.fbar{display:flex;gap:6px;align-items:center;overflow-x:auto;padding:10px 13px;scrollbar-width:none}
.fbar .seg,.fbar .chips{padding:0;overflow:visible;flex:0 0 auto}.fbar .seg .filter{flex:0 0 auto;min-width:60px;min-height:36px;font-size:12px}
.fbar .sep{flex:0 0 1px;align-self:stretch;background:#ffffff1a;margin:4px 2px}
.rlink,.panel .body a.rlink{color:var(--txt);font-weight:900;font-size:14px;text-decoration:none}.rlink:hover{text-decoration:underline}
.betline{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;font-size:12px;padding:3px 0}
@media(min-width:801px){.grid>aside.pick{position:sticky;top:16px;max-height:calc(100vh - 32px);overflow:auto}}
@media(max-width:800px){.hero.solo .mpick{grid-template-columns:minmax(0,1fr)}
.tag,.st,.signal,.race small,.race .marks,.hl-val small,.stat small,th,.race-note,.time{font-size:11px}}
/* 2026-10-26 改善(モック viz/mock/improve_*): 小さい文字を 12px に、PC でも上のメニューを固定、左の線で結果、◎の着順は枠なし */
.race small,.tag,.st,.signal,.note,.rc-meta,.ph p,.time,.hl-ext,.hl-name small,.hl-val small,.stat label,.stat small,.callout p,.info p,.race-note{font-size:12px}
.rc-top .rno{font-size:16px}.rc-pick{font-size:14px}.race b{font-size:13px}.rc-res{font-size:13px}
.top{position:sticky;top:0;z-index:30;background:#0b1117f0;backdrop-filter:blur(8px)}
@media(min-width:801px){.grid>aside.pick{top:92px}}
@media(max-width:800px){.grid>aside.pick{order:-1}.stats .stat strong{font-size:22px}
summary{padding:10px 0}}/* 2026-11-03: 折りたたみの見出しが高さ 20px で押しにくかった(.more・.shape-ex は自分の余白のまま) */
.race[data-rec="1"]{border-left:4px solid transparent;padding-left:10px}
.race[data-rec="1"][data-state="的中"]{border-left-color:var(--lime)}.race[data-rec="1"][data-state="不的中"]{border-left-color:#4a5864}
.race[data-rec="1"][data-state="結果待ち"]{border-left-color:var(--blue)}
.rc-res .hon{background:none;border:0;padding:0}.rc-res .hon .fin{font-size:14px;color:var(--txt)}.rc-res .hon .fin.f3{color:var(--lime)}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center;padding:8px 13px 10px;border-bottom:1px solid #ffffff0c;color:var(--muted);font-size:12px}
.legend i{display:inline-block;width:4px;height:14px;border-radius:2px;vertical-align:middle;margin-right:4px}
.filter:disabled{opacity:.35;cursor:not-allowed}.filter .cnt{opacity:.7;margin-left:4px;font-weight:600}
.cd{display:inline-block;padding:3px 10px;border-radius:999px;background:#83c9ff1b;color:var(--blue);font-weight:900;font-size:12px}
.prog{height:8px;border-radius:4px;background:#ffffff14;overflow:hidden;margin-top:6px}.prog i{display:block;height:100%;background:var(--lime)}
.progline{display:flex;justify-content:flex-end;margin:0 0 12px}.progline .mock{min-width:150px}
.sortbar{display:flex;gap:4px}.sortbar .filter{min-height:32px}
.plain-line{margin-top:6px;color:var(--txt);font-size:12px}
/* phase129 1a: 買いの判定の S/A/B/C は緑の濃さの段(文字の色と背景の濃さ)。少額・見送りは変えない */
.buy.g-S{color:var(--lime);background:#c5f36b2e}.buy.g-A{color:#b4e05f;background:#c5f36b1f}.buy.g-B{color:#9cc24f;background:#c5f36b14}.buy.g-C{color:#86a84b;background:#c5f36b0c}
/* phase129 1c: レース詳細の 3 行サマリ(割安 / 危ない人気馬 / 展開) */
.glance{padding:12px 16px;margin:-6px 0 14px}.glance-row{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;font-size:13px;padding:4px 0}
.glance-row .lbl{flex:0 0 7em;color:var(--muted);font-size:12px;font-weight:800}.glance .ratio{font-weight:900;color:var(--lime)}.glance .note{margin:6px 0 0}
/* phase129 1b: スマホの下ナビの真ん中は「次」の丸いボタン(直前のページへ)。800px 以下だけ */
@media(max-width:800px){.bnav a.bn-next{flex-direction:column;gap:0;color:var(--lime);transform:translateY(-10px);background:none}
.bnav a.bn-next i{display:grid;place-items:center;width:50px;height:50px;border-radius:50%;background:var(--lime);color:#17210c;font-style:normal;font-weight:900;font-size:13px;line-height:1.1;text-align:center;box-shadow:0 4px 16px #c5f36b44}
.bnav a.bn-next i small{display:block;font-size:9px;font-weight:800;min-height:10px}.bnav a.bn-next b{font-size:10px;margin-top:2px}}
[hidden]{display:none!important}
"""
try:  # 自分の馬券(phase126)。読めなくてもサイトは作る
    import site_bets
    CSS += site_bets.CSS
    BET_JS = site_bets.BET_JS
except Exception:  # noqa: BLE001
    site_bets, BET_JS = None, ""
try:  # 読みのボタン(phase154)。読めなくてもサイトは作る
    import site_reads
    CSS += site_reads.CSS
    READ_JS = site_reads.READ_JS
except Exception:  # noqa: BLE001
    site_reads, READ_JS = None, ""
try:  # 直前の 1 画面(phase128)。読めなくてもサイトは作る
    import site_soon
    CSS += site_soon.CSS
except Exception:  # noqa: BLE001
    site_soon = None
try:  # ばんえい(帯広、phase229。予想なし)。読めなくてもサイトは作る
    import site_banei
    CSS += site_banei.CSS
except Exception:  # noqa: BLE001
    site_banei = None
try:  # 開発の記録(phase ごとのまとめ、phase219)。読めなくてもサイトは作る
    import site_phases
    CSS += site_phases.CSS
except Exception:  # noqa: BLE001
    site_phases = None
try:  # 的中率・期待値(phase234、表示だけ)。読めなくてもサイトは作る
    import site_ev
    CSS += site_ev.CSS
except Exception:  # noqa: BLE001
    site_ev = None
try:  # 記録を開ける順番(phase271、状態だけ。CSS はそのページの本文の中なので全体の CSS は変えない)。読めなくてもサイトは作る
    import site_eval_order
except Exception:  # noqa: BLE001
    site_eval_order = None
# phase161: 説明文は隠す(.ex とパネルの見出しの下の説明。戻すときはこの 1 行を消す)。偏りの札(内有利・外有利)
CSS += """
.ex{display:none!important}.ph>div>p{display:none}
.bb{display:inline-flex;align-items:center;gap:5px;padding:2px 9px 2px 6px;border-radius:999px;font-size:12px;font-weight:900;line-height:18px;vertical-align:middle;border:1px solid currentColor;white-space:nowrap}
.bb svg{flex:0 0 auto}.bb small{font-size:10px;font-weight:700;opacity:.75;margin-left:2px}.bb b{font-size:10px;margin-left:1px}
.bb.in{color:#5ec8ff;background:#5ec8ff1a}.bb.out{color:#ffb547;background:#ffb5471a}.bb.strong{box-shadow:0 0 0 1px currentColor inset}
.bb.in.strong{background:#5ec8ff40}.bb.out.strong{background:#ffb54740}.bb.none{color:var(--muted);border-color:#ffffff22;font-weight:700}
.bb.front{color:#7ee0a1;background:#7ee0a11a}.bb.back{color:#ffcf4a;background:#ffcf4a1a}.bb.front.strong{background:#7ee0a140}.bb.back.strong{background:#ffcf4a40}
"""
# phase216 D2: CSS は 1 ファイル(build が書く)にして各ページは link で読む。生成の時刻は built.json から JS で入れる(ページの中身を
# 作り直しのたびに変えない)。前の版と同じ中身のページは書かずにハードリンクで指す(write_page)
CSS_FILE = f"style-{hashlib.sha256(CSS.encode('utf-8')).hexdigest()[:10]}.css"


def bias_badge(side, strong: bool = False, n=None) -> str:
    """偏りの札(phase161、site_soon.bias_badge)。site_soon を読めなければ文字だけ。"""
    if site_soon is not None:
        return site_soon.bias_badge(side, strong, n)
    return e(f"{side}有利" if side in ("内", "外") else "偏り —")


def _bancho_mine() -> tuple:
    """「自分用」の切り替えに足す番長の一覧(phase302。page_start の日から)。出せなければ空(切り替えは今のまま)。"""
    try:
        import site_nar_bancho
        return tuple(site_nar_bancho.mine_item())
    except Exception:  # noqa: BLE001 - 参考の表示
        return ()


def page(title: str, body: str, freshness: str = "", nav: str | None = None, active: str = "home") -> str:
    """モックの枠(ヘッダーのロゴ・タブ)。freshness は使わない(ページ下の注記・取得時刻はユーザー指示で削除、phase34。
    モックにあるページ下の注記も同じ理由で置かない)。nav を渡すとヘッダーの下に1行のリンクを出す(地方のページ)。"""
    active = "jra" if active == "detail" else active  # 中央のレース詳細は「中央」の扱い
    mine = MINE_PAGES + _bancho_mine()  # 番長の一覧(phase302)は「自分用」の中(ユーザー 2026-11-17)
    for keys, group, items, tab in ((tuple(k for k, _t, _h in mine), "自分用", mine, "mine"),  # 成績・自分の馬券・的中率・期待値(・番長)はタブ「自分用」の中
                                    (("nar", "banei"), "地方", NAR_PAGES, "nar")):  # 地方とばんえいはタブ「地方」の中(phase229)
        if active in keys:  # 上に切り替えを出す
            nav = (f"<span class='mine-sw' role='group' aria-label='{group}'>"
                   + "".join(f"<a href='{h}' class='{'on' if k == active else ''}'{' aria-current=page' if k == active else ''}>{e(t)}</a>"
                             for k, t, h in items) + "</span>" + (nav or ""))
            active = tab
    tabs ="".join(f"<a href='{href}'{' class=active' if key == active else ''}>{e(label)}</a>" for key, label, href in NAV_ITEMS)
    built = "<span class='mock' id='built'></span>"  # 生成の時刻は built.json から JS で入れる(phase216 D2)
    sub = f"<div class='links' style='margin:10px 0 0'>{nav}</div>" if nav else ""  # 地方のページの地方用のリンク(phase51 12章 中8d)
    bnav = "".join(bottom_nav_item(key, label, href, key == active) for key, label, href in BOTTOM_NAV)
    bet_js = BET_JS if "data-bet=" in body else ""  # 自分の馬券のフォームがあるページだけ(phase126)
    read_js = READ_JS if "data-read=" in body else ""  # 読みのカードがあるページだけ(phase154)
    read_js += (site_reads.REVIEW_JS if site_reads is not None and "data-review=" in body else "")  # 見返しのカード(phase159)
    next_js = NEXT_JS if ("data-post=" in body or "class='rtime'" in body) else ""  # 一覧のページだけ「あと n 分」(phase129 1b)
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow"><title>{e(title)}</title><link rel="stylesheet" href="{CSS_FILE}"></head><body><div class="wrap">
<header class="top"><a class="brand" href="index.html"><span class="logo">K</span><span>KEIBA LAB<small>RACE ANALYSIS CONSOLE</small></span></a>
<nav class="nav">{tabs}</nav>{built}</header>{sub}
<main class="page">{body}</main></div><nav class="bnav" aria-label="ページ">{bnav}</nav>{SORT_JS}{bet_js}{read_js}{next_js}{BUILT_JS}</body></html>"""


# --- データの読み取り ---------------------------------------------------------------------------


def race_meta(conn, rid: str, viz: Path, meta_dir: Path | None = None) -> dict:
    """DATA(展開アニメーション)からはレース名・コース・条件・頭数・馬番・枠・騎手(と古さの確認用の3着内率)だけを読む。
    なければ races テーブル。馬番・枠・騎手は entries からも補う(事実データ)。"""
    meta = {"name": None, "course": None, "conditions": None, "head_count": None, "horses": {}, "replay": None,
            "replay_html": None, "data_top3": {}, "course_variant": None}
    f = viz / f"predict_{rid}.html"
    if f.exists():
        text = f.read_text(encoding="utf-8")
        m = _DATA.search(text)
        if m:
            try:
                d = json.loads(m.group(1))
                r = d.get("race", {})
                rc = r.get("course") if re.search(r"\d", r.get("course") or "") else None  # 距離の無い "m" は欠け(10/31 の表記の変更)
                meta.update(name=r.get("name"), course=(rc + (f"({r['direction']})" if r.get("direction") else "")) if rc else None,
                            conditions=r.get("conditions"), head_count=r.get("head_count"), replay=f"../{f.name}", replay_html=text,
                            course_variant=(d.get("course") or {}).get("variant"))  # 内回り/外回り(コース図の判定、起伏の表示に使う)
                for h in d.get("horses", []):
                    meta["horses"][h.get("name")] = {"num": h.get("num"), "frame": h.get("frame"), "jockey": h.get("jockey")}
                    meta["data_top3"][h.get("name")] = h.get("top3")
            except (ValueError, TypeError):
                pass
    # 展開のアニメーションを作れないレース(障害など)は、自動の予想が残した出馬表の事実(jra_live.write_meta)から(phase74)
    mf = (meta_dir or JRA_LIVE_DIR / "meta") / f"{rid}.json"
    if (meta["name"] is None or not meta["horses"]) and mf.exists():
        try:
            d = json.loads(mf.read_text(encoding="utf-8"))
            r = d.get("race") or {}
            course = f"{r.get('surface') or ''}{r['distance_m']}m" if r.get("distance_m") else None
            meta.update(name=meta["name"] or r.get("race_name"),
                        course=meta["course"] or (course and course + (f"({r['direction']})" if r.get("direction") else "")),
                        conditions=meta["conditions"] or r.get("conditions"), head_count=meta["head_count"] or r.get("head_count"))
            for h in d.get("horses") or []:
                if h.get("name") and h["name"] not in meta["horses"]:
                    meta["horses"][h["name"]] = {k: h.get(k) for k in ("num", "frame", "jockey", "sex_age", "weight")}
        except (OSError, ValueError, TypeError, KeyError):
            pass
    row = conn.execute("select race_name, surface, distance_m, head_count, conditions from races where race_id=?", (rid,)).fetchone()
    if row:
        if meta["name"] is None:
            meta["name"] = row[0]
        if not meta["course"]:
            meta["course"] = f"{row[1] or ''}{row[2]}m" if row[2] else None
        meta["head_count"] = meta["head_count"] or row[3]
        meta["conditions"] = meta["conditions"] or row[4]
    if not meta["course"] and "障害" in nfkc(meta["conditions"]):
        meta["course"] = "障害"
    for name, num, frame, jockey, sex_age, weight in conn.execute(
            "select horse_name, horse_number, post_position, jockey_name, sex_age, weight_carried from entries where race_id=?", (rid,)):
        h = meta["horses"].setdefault(name, {})
        h.setdefault("num", num)
        h["num"] = h.get("num") or num
        h["frame"] = h.get("frame") or frame
        h["jockey"] = h.get("jockey") or jockey
        h["sex_age"], h["weight"] = sex_age, weight  # 性齢・斤量(事実データ。レース詳細の本命のカード)
    return meta


# --- ページ -------------------------------------------------------------------------------------


OUT_NAMES = ("site", "site_new")
JRA_LIVE_DIR = ROOT / "logs" / "jra_live"
LAUNCHER_DIR = ROOT / "logs" / "live_launcher"


def load_post_times(day: str, d: Path | None = None) -> dict[str, str]:
    """中央の発走時刻(jra_live.post_times と同じ順: posts_<日>.json → <日>.jsonl の後の記録)。
    書き込み中に読むことがあるので、壊れた行・空の値は飛ばす。"""
    d = d or JRA_LIVE_DIR
    posts = _read_json(d / f"posts_{day}.json")
    out = {k: v for k, v in (posts if isinstance(posts, dict) else {}).items() if isinstance(v, str) and len(v) >= 16}
    try:
        lines = (d / f"{day}.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for x in lines:
        try:
            r = json.loads(x)
        except ValueError:
            continue
        pt = r.get("post_time") if isinstance(r, dict) else None
        if isinstance(pt, str) and len(pt) >= 16 and r.get("race_id"):
            out[r["race_id"]] = pt
    return out


def jra_schedule(day: str, d: Path | None = None) -> int | None:
    """live_launcher が確かめた中央の開催(None = 確認できない / 0 = 開催なし / n = レース数)。"""
    st = _read_json((d or LAUNCHER_DIR) / f"state_{day}.json")
    n = st.get("jra_races") if isinstance(st, dict) else None
    return n if isinstance(n, int) and not isinstance(n, bool) else None


def write_ev_pages(out: Path, rows_all: list, today_rows: list, nar_ev: dict, odds_db: Path | None, now: datetime | None = None) -> None:
    """的中率(hit.html)・期待値(ev.html)。phase234、表示だけ。作れなければその旨のページを置く。
    期待値は 11/08 の決定 案 1: 過去の答え合わせ(戻りの帯ごとの過去の実際)を並べ、発走済みのレースは出さない。"""
    pg = page
    if any(r.get("main_v2") for r in rows_all):  # phase266: 中央の確率は予想1 のまま(画面の印との違いを 1 行)
        note = f"<p class='note'>{e('中央の確率は予想1 の記録(2026-11-14 からの画面の印は予想2)。')}</p>"
        pg = lambda title, body, *a, **k: page(title, note + body, *a, **k)  # noqa: E731
    try:
        cfg = site_ev.load_config()
        jra_recs, jra_n = site_ev.jra_records(rows_all)
        tables = site_ev.hit_tables(jra_recs + list(nar_ev.get("records") or []), cfg)
        write_page(out, "hit.html", site_ev.hit_page(pg, tables, cfg, {"jra": jra_n, "nar": nar_ev.get("n", 0)}))
        factors = site_ev.calib_factors(tables, cfg)
        t10 = site_ev.odds_reader(odds_db)  # 中央の 10 分前の JRA 公式(単勝・複勝の下限)
        past = site_ev.past_table(site_ev.jra_past(rows_all, t10, cfg) + list(nar_ev.get("past") or []), factors, cfg)
        races = site_ev.upcoming(site_ev.jra_today(today_rows, t10, cfg) + list(nar_ev.get("today") or []), now)
        write_page(out, "ev.html", site_ev.ev_page(pg, races, factors, cfg, past))
    except Exception as exc:  # noqa: BLE001
        for name, title, key in (("hit.html", "的中率", "hit"), ("ev.html", "期待値", "ev")):
            (out / name).write_text(page(title, f"<div class='card warn'>作れませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>", active=key),
                                    encoding="utf-8")


def write_page(out: Path, name: str, html: str) -> None:
    """ページを out に置く。前の版(PREV["dir"] = viz/site)に同じ中身のファイルがあれば書かずにハードリンクで指す(phase216 D2)。
    write_text と同じバイト列(改行は OS の物)にして比べる。リンクできなければ書く。"""
    data = html.replace("\n", os.linesep).encode("utf-8")
    dst, prev = out / name, (PREV["dir"] / name if PREV["dir"] is not None else None)
    if prev is not None:
        try:
            if prev.is_file() and prev.stat().st_size == len(data) and prev.read_bytes() == data:
                os.link(prev, dst)
                PREV["linked"] += 1
                return
        except OSError:
            pass
    dst.write_bytes(data)
    PREV["written"] += 1


def build(db_path: Path, out: Path, viz: Path, nar_db: Path | None = None, status_html: str = "",
          now: datetime | None = None, banei_db: Path | None = None) -> dict:
    """banei_db: ばんえいのオッズの記録(phase229)。None ならばんえいのページは作らない(テストで本物の記録を読まない)。"""
    now = now or datetime.now(JST)
    today = now.date().isoformat()
    BUILT["label"] = now.strftime("%m/%d %H:%M")
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    shown, batch = {}, {}
    for kind, _ in KINDS:
        pre = {r["race_id"]: r for r in select_predictions(conn, kind, None, "pre_race")}
        auto = {r["race_id"]: r for r in select_predictions(conn, kind, None, "auto")}
        bat = {r["race_id"]: r for r in select_predictions(conn, kind, None, "batch")}
        batch[kind] = bat
        shown[kind] = {rid: pick_shown(pre.get(rid), auto.get(rid), bat.get(rid)) for rid in set(pre) | set(auto) | set(bat)}
    rids = sorted(set(shown["a1:general"]) | set(shown["v2"]), key=lambda r: (r[:4], r[6:10], r[4:6], r[10:]))
    if out.exists():
        name = out.resolve().name
        if name not in OUT_NAMES and not name.startswith("site_new_"):  # 消すのは「site」「site_new」「site_new_<pid>」という名前のフォルダだけ
            raise RuntimeError(f"出力先が想定外です: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    prev = viz / "site"
    PREV.update(dir=prev if prev.is_dir() and prev.resolve() != out.resolve() else None, linked=0, written=0)
    (out / CSS_FILE).write_text(CSS, encoding="utf-8")
    (out / "built.json").write_text(json.dumps({"label": BUILT["label"]}, ensure_ascii=False), encoding="utf-8")
    rules = {}
    for prof, fn in (("A1", "betting_rules.json"), ("v2", "betting_rules_v2.json")):
        try:
            rules[prof] = json.loads((ROOT / "config" / fn).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rules[prof] = None
    latest = conn.execute("select max(predicted_at) from predictions").fetchone()[0]
    hist_path = db_path.parent / "keiba_hist.db"
    idx_conns = [conn] + ([sqlite3.connect(f"file:{hist_path.as_posix()}?mode=ro", uri=True)] if hist_path.exists() else [])
    x1 = X1Index(idx_conns)
    try:  # 騎手の傾向(探索・参考、phase78 8.8)。作れなくてもサイトは作る
        import site_jockey_trial
        pidx = site_jockey_trial.PrevStyleIndex(idx_conns)
    except Exception:  # noqa: BLE001
        site_jockey_trial, pidx = None, None
    try:  # 障害帰り・芝(試験、phase101)。作れなくてもサイトは作る
        import site_jump_return
        jidx = site_jump_return.JumpIndex(idx_conns)
    except Exception:  # noqa: BLE001
        site_jump_return, jidx = None, None
    try:  # 重賞の傾向(参考、phase81)。作れなくてもサイトは作る
        import graded_master
        import graded_trends
        extra_path = db_path.parent / "keiba_extra.db"
        extra = sqlite3.connect(f"file:{extra_path.as_posix()}?mode=ro", uri=True) if extra_path.exists() else None
        gpath = db_path.parent / "keiba_graded.db"  # 2000〜2019 の重賞(phase82)
        gconn = sqlite3.connect(f"file:{gpath.as_posix()}?mode=ro", uri=True) if gpath.exists() else None
        gidx = graded_trends.Index(idx_conns, extra, graded_master.update(idx_conns, db_path.parent / "data" / "graded_races.json"), gconn)
    except Exception:  # noqa: BLE001
        gidx = None
    try:  # 重賞の候補(試験、phase95)。固定の前・読めないときは印を出さない
        import graded_candidates
        gfixed = graded_candidates.load_fixed(check=False) if graded_candidates.FIXED.exists() else None
    except Exception:  # noqa: BLE001
        gfixed = None
    hist = pre_race_history(conn, "a1:general")
    if site_bets is not None:  # 自分の馬券(phase126)の記録と精算を 1 回だけ読む
        try:
            site_bets.CACHE = site_bets.load_all()
        except Exception:  # noqa: BLE001
            site_bets.CACHE = ([], {})
    if site_reads is not None:  # 読みの答え合わせ(phase154)を 1 回だけ読む
        site_reads.CACHE = site_reads.load_settled()
    posts: dict[str, dict] = {}
    rows_all = []
    for rid in rids:
        a1, v2 = shown["a1:general"].get(rid), shown["v2"].get(rid)
        base = a1 or v2
        meta = race_meta(conn, rid, viz)
        rr = conn.execute("select surface, conditions, race_name, distance_m, direction from races where race_id=?", (rid,)).fetchone()
        surface = rr[0] if rr and rr[0] else next((s for s in ("芝", "ダート") if (meta["course"] or "").startswith(s)), None)
        eligible = "新馬" not in nfkc(meta["conditions"]) and "新馬" not in nfkc(meta["name"])
        row = {"rid": rid, "date": base[0]["race_date"] or "日付不明", "track": TRACKS.get(rid[4:6], rid[4:6]),
               "tcode": rid[4:6], "r": int(rid[10:12]), "meta": meta, "res": results(conn, rid), "a1": a1, "v2": v2,
               "batch_a1": batch["a1:general"].get(rid), "surface": surface, "eligible": eligible,
               "direction": course_direction(meta["course"]) or (rr[4] if rr and rr[4] in ("左", "右", "直") else None),
               "distance": (rr[3] if rr and rr[3] else course_distance(meta["course"]))}
        row["danger"], row["danger_src"], row["danger_reason"], row["danger_unknown"] = danger_check(row, x1)
        row["trial"] = None
        if site_jockey_trial is not None:
            try:
                row["db_jockeys"] = dict(conn.execute("select horse_id, jockey_id from entries where race_id=?", (rid,)).fetchall())
                row["trial"] = site_jockey_trial.trial_hits(row, pidx, JRA_LIVE_DIR / "meta")
            except Exception:  # noqa: BLE001 - 参考の表示
                row["trial"] = None
        try:
            row["jump"] = site_jump_return.hits(row, jidx) if site_jump_return is not None else set()
        except Exception:  # noqa: BLE001 - 参考の表示
            row["jump"] = set()
        row["graded"], row["graded_known"] = None, False  # graded_known = 重賞かどうかを確かめられた(phase107)
        if gidx is not None and site_jockey_trial is not None:
            try:
                row["graded"] = graded_info(gidx, row, (rr[2] if rr else None) or meta["name"], site_jockey_trial, gfixed)
                row["graded_known"] = True
            except Exception:  # noqa: BLE001 - 参考の表示
                row["graded"] = None
        h = hist.get(rid, [])
        row["first"], row["final"] = (h[0], h[-1]) if h else (None, None)
        if row["date"] not in posts:
            posts[row["date"]] = load_post_times(row["date"]) if row["date"] != "日付不明" else {}
        row["post_time"] = posts[row["date"]].get(rid)
        row["post_hoc"] = bool(a1 and a1[1] in ("pre", "auto") and _after(a1[0]["predicted_at"], row["post_time"]))
        row["main_v2"] = main_v2(row)  # phase266: 替えの日からの中央は画面の印を予想2 に(判定・買い目A は出さない)
        row["state"] = jra_state(row, today)
        row["stats"] = stats_records(row, today)
        row["signals"] = central_signals(row, gidx)  # 印の重なり(試験、phase105)。表示と記録だけ
        row["fade"] = central_fade(row, gidx)  # 消し候補(表示だけ、phase117)
        row["unwon"] = central_unwon(row)  # 来にくい人気薄(未勝利戦の 8 番人気以下。表示と発走前の記録だけ、phase233)
        row["handicap_up"] = central_handicap(row)  # ハンデを重くされた人気馬(ハンデ戦の 1〜3 番人気。表示と発走前の記録だけ、phase238)
        row["hour_move"] = central_hour_move(row)  # 1 時間で急に売れた馬(当日の 0B41 の記録を読むだけ。表示だけ、phase246)
        row["slope_fast"] = central_slope_fast(row)  # 坂路で11秒台(7 日前〜前日の坂路のラスト1F が 12 秒未満。表示と発走前の記録だけ、phase248)
        row["train_kind"] = central_train_kind(row)  # 調教が坂路だけ・ウッドだけ(芝 1500〜2200 の 1〜3 番人気。表示と発走前の記録だけ、phase252)
        row["race_level"] = central_race_level(row)  # 前走の相手のその後の札 2 つ(s は日ごとに 1 回計算して保存。表示と発走前の記録だけ、phase255)
        row["gauge"] = central_gauge(row)  # 目安 2 つ(レースの堅さ・来にくい根拠の数)。替えの日からの中央だけ、表示と発走前の記録(phase266)
        row["yosou3"] = central_yosou3(row)  # 予想3(人気との差のモデル)。config/yosou3.json の始める日から、表示と発走前の記録(phase268)
        row["three_views"] = central_three_views(row)  # 「3 つの見方がそろう」札(config/three_views.json の始める日から。表示と発走前の記録、phase277)
        row["jockey_track"] = central_jockey_track(row, JRA_LIVE_DIR / "meta")  # 騎手の札「人気以上に来る/人気ほど来ない騎手(この場)」(config/central_jockey_track.json の始める日から。表示だけ、phase281)
        row["first_blinker"] = central_first_blinker(row)  # 初ブリンカー(当日の 0B15 の写しから blinker_today.py が判定したファイルを読むだけ。config/first_blinker.json の始める日から、表示だけ、phase287)
        row["wet_sire"] = central_wet_sire(row)  # 道悪ダートの父(中央のダートで当日の馬場が重・不良のときだけ。config/wet_dirt_sire.json の始める日から、表示だけ、phase323d)
        row["super_danger"] = central_super_danger(row)  # ‼超危険馬(上の札の数字を足して −5 以下。config/super_danger.json の始める日から、表示と発走前の記録、phase293)
        row["plan"] = plan_records(row, today)  # 判定ごとの的中率(2026-10-23)
        rows_all.append(row)
    central_hana(conn, rows_all, today)  # ハナの見込み(phase137、表示だけ)
    central_corner(conn, rows_all, today)  # 上がりやすい馬の矢印と今日のここまでの前残り・差し(phase256 6 章、表示だけ)
    central_bias_strong(rows_all)  # 一覧のカードの「内有利 強」「外有利 強」の札(当日の内外の偏りが強のレースだけ。phase263、表示だけ)
    by_date: dict[str, list] = {}
    for row in rows_all:
        by_date.setdefault(row["date"], []).append(row)
    done = sum(1 for r in rows_all if r["res"]["done"])
    fresh = f"最新の予想: {(latest or '')[:16].replace('T', ' ')} / 結果の取り込み済み: {done}/{len(rows_all)}レース"
    for date, rows in by_date.items():
        rows.sort(key=lambda x: (x["tcode"], x["r"]))
        for i, row in enumerate(rows):
            prev_r = rows[i - 1] if i > 0 and rows[i - 1]["tcode"] == row["tcode"] else None
            next_r = rows[i + 1] if i + 1 < len(rows) and rows[i + 1]["tcode"] == row["tcode"] else None
            write_page(out, f"race_{row['rid']}.html", race_page(row, rules, prev_r, next_r, fresh))
        write_page(out, f"day_{date.replace('-', '')}.html", day_page(date, rows, rules, fresh))
    # 地方(phase51 6章): 例外は受け止めて中央の生成は続ける(地方の一覧ページにエラーを出す)。トップの地方の一覧のため先に作る
    try:
        import site_nar
        nar_stats = site_nar.build_nar(nar_db, out, today=today)
    except Exception as exc:  # noqa: BLE001
        nar_stats = {"error": f"{type(exc).__name__}: {exc}"}
        (out / "nar_index.html").write_text(page("地方の予想", f"<h1>地方の予想</h1><div class='card warn'>地方のページを作れませんでした: "
                                                 f"{e(nar_stats['error'])}</div>"), encoding="utf-8")
    nar_cards = nar_stats.pop("cards", [])
    nar_roi = nar_stats.pop("roi_records", [])
    nar_ev = nar_stats.pop("ev", None) or {"records": [], "n": 0, "today": []}
    banei_stats = {"cards": []}
    if site_banei is not None and banei_db is not None:  # ばんえい(phase229)。例外は受け止めて他は続ける
        try:
            banei_stats = site_banei.build_banei(out, today=today, odds_db=banei_db, nar_db=nar_db)
        except Exception as exc:  # noqa: BLE001
            banei_stats = {"cards": [], "error": f"{type(exc).__name__}: {exc}"}
            write_page(out, "banei_today.html", page("ばんえい", f"<div class='card warn'>ばんえいのページを作れませんでした: {e(banei_stats['error'])}</div>",
                                                     active="banei"))
    banei_cards = banei_stats.pop("cards", [])
    write_page(out, "index.html", index_page(by_date, fresh, status_html, nar_cards=nar_cards, nar_error=nar_stats.get("error"), now=now,
                                             banei_cards=banei_cards))
    write_page(out, "results.html", results_page(conn, fresh, rows_all, nar_roi, rules))
    write_page(out, "archive.html", archive_page(by_date, nar_cards, fresh, top_summary(rows_all) + top_summary_nar(nar_roi)))
    write_page(out, "guide.html", guide_page(rules, fresh))
    if site_soon is not None:  # 直前の 1 画面(phase128)
        write_page(out, "soon.html", soon_page_html(by_date.get(today, []), nar_cards, now))
    if site_bets is not None:  # 自分の馬券(phase126)
        try:
            reads = site_reads.section_html() if site_reads is not None else ""  # 読みの答え合わせ(phase154)
            write_page(out, "mybets.html", site_bets.mybets_page(page, *site_bets.CACHE, reads=reads))
        except Exception as exc:  # noqa: BLE001
            (out / "mybets.html").write_text(page("自分の馬券", f"<div class='card warn'>作れませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>",
                                                 active="bets"), encoding="utf-8")
    if site_ev is not None:  # 的中率・期待値(phase234、表示だけ)
        write_ev_pages(out, rows_all, by_date.get(today, []), nar_ev, db_path.parent / "keiba_odds.db", now)
    if site_phases is not None:  # 開発の記録(phase219)。壊れても他のページは作る
        try:
            site_phases.write(out, page, write_page)
        except Exception as exc:  # noqa: BLE001
            (out / "phases.html").write_text(page("開発の記録", f"<div class='card warn'>作れませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>",
                                                  active="phases"), encoding="utf-8")
    if site_eval_order is not None:  # 記録を開ける順番(phase271、状態だけ)。壊れても他のページは作る
        try:
            site_eval_order.write(out, page, write_page)
        except Exception as exc:  # noqa: BLE001
            (out / site_eval_order.NAME).write_text(page(site_eval_order.TITLE, f"<div class='card warn'>作れませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>",
                                                         active="phases"), encoding="utf-8")
    # トラックバイアスのページ(trends_page)は作らない(phase106 11、ユーザーの決定 2026-10-25)。レースごとの図はレース詳細に残す
    write_today_pages(out, [d for d in by_date if d != "日付不明"], sorted({c["date"] for c in nar_cards}), today,
                      nar_error=nar_stats.get("error"), fresh=fresh)
    return {"races": len(rows_all), "pages": len(list(out.glob("*.html"))), "days": len(by_date), "nar": nar_stats, "banei": banei_stats,
            "linked": PREV["linked"], "written": PREV["written"]}  # 前の版と同じでリンクした数・書いた数(phase216)


def write_today_pages(out: Path, jra_dates, nar_dates, today: str, nar_error: str | None = None, fresh: str = "") -> None:
    """jra_today.html・nar_today.html(その日の場ごとの一覧 = 日別のページの写し)。予想が1日も無ければ案内だけ。"""
    for name, dates, prefix, label, active in (("jra_today.html", jra_dates, "day_", "中央", "jra"),
                                               ("nar_today.html", nar_dates, "nar_day_", "地方", "nar")):
        d = today_day(dates, today)
        src = out / f"{prefix}{d.replace('-', '')}.html" if d else None
        if name == "nar_today.html" and nar_error:
            src = out / "nar_index.html"  # 地方のページを作れなかったときはエラーの出ている一覧
        if src is not None and src.exists():
            shutil.copyfile(src, out / name)
        else:
            body = heading("RACE DAY", f"{label}の予想", "") + f"<p class='note'>{label}の予想はまだない。<a href='archive.html'>過去予想 →</a></p>"
            (out / name).write_text(page(f"{label}の予想", body, fresh, active=active), encoding="utf-8")


def day_page(date: str, rows: list, rules, fresh) -> str:
    new = any(r.get("main_v2") for r in rows)  # phase266: 替えの日からは印が予想2・判定のまとめは出さない(同じ日のレースはどれも同じ形)
    if new:
        body = [heading("RACE DAY", f"{e(date)} の予想", "印は予想2。予想1(前の本命)と買い目A はレース詳細の 2 つ目のタブ。"
                        "カードの札は、人気馬が来やすい・来にくい条件(過去5年の目安。100円に届く条件ではない)。")]
    else:
        body = [heading("RACE DAY", f"{e(date)} の予想", "本命の予想は予想1 = A1(予想2 = v2 は比較用。レース詳細で切り替え)。判定は記録された値をそのまま表示(<a href='results.html#guide'>見方</a>)。")]
    # この日の買い・少額のまとめ
    buys = [r for r in rows if r["a1"] and r["a1"][0]["verdict"] in ("買い", "少額")] if not new else []
    if new:
        pass
    elif buys:
        items = []
        for r in buys:
            p = r["a1"][0]
            probs = json.loads(p["probs_json"])
            lines = "".join(f"<div class='betline'><b>{e(b['type'])}</b> {b['html']} <span class='note'>推定 {pct(b['p'])}</span> {hit_tag(b)}</div>"
                            for b in bet_lines(p, probs, r["meta"], r["res"]))
            # 1 つのパネルに買い目のカードを並べる(下の場ごとの一覧と同じ見た目に。2026-10-26)
            items.append(f"<div class='betcard'><div class='bc-h'><a class='rlink' href='race_{r['rid']}.html'>{e(r['track'])} {r['r']}R</a>"
                         f"<span class='note'>{e(r['meta']['name'] or '')}</span>{verdict_tag(p)} {src_mark(r['a1'])} {honmei_result(r)}</div>{lines}</div>")
        body.append(panel("この日の「買い」「少額」", "本線の買い目(買い目A)。レース名を押すと詳細へ", "",
                          f"<div class='body' style='padding:4px 13px'>{''.join(items)}</div>"))
    else:
        body.append("<p class='note'>この日は A1 の「買い」「少額」のレースはありません。</p>")
    summ = next((r.get("lean_day") for r in rows if r.get("lean_day")), None)  # 場ごとの前残り・差し(phase256 6 章)
    for tcode in sorted({r["tcode"] for r in rows}):
        try:
            import site_corner
            lean_html = site_corner.day_lines_html(summ, tcode, "jra", e)
        except Exception:  # noqa: BLE001 - 参考の表示
            lean_html = ""
        cards = []
        for r in (x for x in rows if x["tcode"] == tcode):
            m = r["meta"]
            a1p = r["a1"][0] if r["a1"] else None
            v2h = honmei(json.loads(r["v2"][0]["probs_json"]))[1]["name"] if r["v2"] else None
            # 2026-10-18: 「本命が違う」のタグと、カードの結果の行と重なる ◎の着順(honmei_result)は出さない
            if new:  # phase266: 判定の理由は出さず、予想1 の本命を添える
                a1h = honmei(json.loads(a1p["probs_json"]))[1]["name"] if a1p else None
                extra = [f"<span class='note'>予想1 の本命 {e(a1h or '—')}</span>"]
            else:
                extra = [f"<span class='note'>{e(short_reason(a1p, m, rules.get('A1')))}</span>" if a1p else "",
                         f"<span class='note'>予想2(v2)の本命 {e(v2h or '—')}</span>"]
            cards.append(race_row(r, "", extra))  # 表をやめてカード(phase74 3章 2)
        import site_weather  # phase288: 当日の天候・馬場(start より前の日は出さない)
        wx = site_weather.head_html(site_weather.central_track(date, tcode))
        body.append(f"<h2>{e(TRACKS.get(tcode, tcode))}{wx}</h2>{lean_html}<div class='card' style='padding:0 12px'><div class='races' style='padding:0'>"
                    f"{''.join(cards)}</div></div>")
    # 日別の的中数(一括の予想で数える = 成績と同じ規則)
    h = f = n = 0
    for r in rows:
        b = r["batch_a1"]
        if b is None or not r["res"]["done"]:
            continue
        k, hv = honmei(json.loads(b["probs_json"]))
        v = finish_of(r["res"], k, hv["name"])
        if v is None or v["finish"] is None:
            continue
        n += 1
        h += str(v["num"]) in r["res"]["place"]
        fav = r["res"]["fav"]
        f += bool(fav) and str(fav["num"]) in r["res"]["place"]
    if n:
        body.append(f"<p class='note'>この日の複勝の的中(一括の予想、全{n}レース): {'予想1 の' if new else ''}本命 {h}/{n}、1番人気 {f}/{n}</p>")
    return page(f"{date} の予想", "".join(body), fresh, active="jra")


def graded_info(gidx, row, name, sjt, gfixed=None):
    """重賞の傾向(参考、phase81)。重賞でなければ None。今回の馬(馬番・枠・予測の時点の騎手)の当たりを付ける。
    gfixed があれば重賞の候補(試験、phase95)の印も付ける(調教師は結果の取り込みの後だけ分かる)。"""
    if row["date"] == "日付不明":
        return None
    info = gidx.info(name, row["date"], row["tcode"], row["surface"], row["distance"])
    base = row["a1"] or row["v2"]
    if info is None or base is None or not base[0]["probs_json"]:
        return info
    hs = sjt.horses_of(row, json.loads(base[0]["probs_json"]), JRA_LIVE_DIR / "meta" / f"{row['rid']}.json")
    p, src = base
    if src in ("pre", "auto") and p["odds_json"]:  # 人気は騎手の傾向のタグと同じ決まり(発走前は予想のオッズ、一括は確定オッズ)
        odds = json.loads(p["odds_json"])
    else:
        odds = {v["name"]: v["odds"] for v in row["res"]["by_name"].values() if v.get("odds")}
    pop = sjt._popularity(odds) if odds else {}
    info.hits = gidx.hits(info, [(h.key, h.waku, h.jockey_id, h.num, pop.get(h.name)) for h in hs],
                          row["date"], row["surface"], row["distance"])
    if gfixed is not None:
        import graded_candidates
        horses = [(h.key, h.waku, h.jockey_id, h.num, pop.get(h.name), gidx.trainer.get((row["rid"], h.num))) for h in hs]
        info.cands = graded_candidates.race_hits(gidx, gfixed, info, row["rid"], row["date"], row["surface"], row["distance"],
                                                 horses, site=True)
        if row["a1"] is not None:  # 重賞特化予想(試験、phase96)。A1 の予想があるときだけ
            info.special = _graded_special(gidx, info, row, base, hs)
    try:  # 消し条件(参考、phase120)。表示だけ。失敗しても欄は出す
        import graded_fade
        info.fade = graded_fade.build(gidx, info.name, row["date"], info.grade, row["tcode"], row["surface"], row["distance"],
                                      graded_fade.horses_from_row(row, hs))
    except Exception:  # noqa: BLE001
        info.fade = None
    return info


def race_page(row, rules, prev_r, next_r, fresh) -> str:
    """レースのページ(モックの「レース詳細」に準拠。phase62 10章)。並びは UI 仕様 4.1 の順:
    本命・注目馬 / 分析マーク → 本線の買い目 → 押さえ・穴目 → 予想の根拠 / 結果 → 全頭の一覧(オッズ)→ 補足 / 予想の履歴。"""
    m, res = row["meta"], row["res"]
    a1, v2 = row["a1"], row["v2"]
    new = bool(row.get("main_v2"))  # phase266: 替えの後は印を予想2 に、判定の札・買い目A は予想1 のタブの中だけ
    p1 = json.loads(a1[0]["probs_json"]) if a1 else {}
    p2 = json.loads(v2[0]["probs_json"]) if v2 else {}
    odds = json.loads(a1[0]["odds_json"]) if a1 and a1[0]["odds_json"] else {}
    if new and not odds and v2 and v2[0]["odds_json"]:
        odds = json.loads(v2[0]["odds_json"])
    post = f"{e(row['post_time'][11:16])} 発走" if row.get("post_time") else ""
    import site_weather  # phase288: 当日の天候・馬場(start より前の日は出さない)
    sub = " · ".join(x for x in (e(m["course"] or ""), e(str(m["head_count"]) + "頭") if m["head_count"] else "", post,
                                 site_weather.central_race(row)) if x)  # 条件の全文は補足へ(phase106 4)
    nav = race_nav(prev_r, next_r, f"day_{row['date'].replace('-', '')}.html", row["date"])
    # 判定は見出しの右ではなく状態の行の先頭に(スマホで判定だけの行ができないように、2026-10-26)
    sig_head = a1_signal(row) if new else "" if str(row['state'].get('label', '')).endswith('見送り') else signal_tag(a1[0] if a1 else None)
    body = [nav, heading("RACE DETAIL", f"{e(row['track'])} {row['r']}R　{e(m['name'] or row['rid'])}", sub),
            # 見送りのレースは判定の札と結果の札の両方に「見送り」が出ていたので、結果の札だけにする(2026-11-03 の点検)
            f"<div class='links'>{sig_head}"
            f"{state_tag(row['state'])}{src_mark(main_pred(row) if new else a1)}{netkeiba_link(row['rid'], res['done'])}</div>",
            glance_html(row)]  # 3 行サマリ(phase129 1c)
    adj = json.loads(a1[0]["jockey_adj_json"]) if a1 and "jockey_adj_json" in a1[0].keys() and a1[0]["jockey_adj_json"] else None
    adj_keys = {x["horse"] for x in adj["applied"]} if adj else set()
    ref_line = reference_empty(row, adj)
    heroes = {"a1": (f"<div class='hero solo'>{pick_card(row, p1, adj_keys, ref_line)}</div>" if ref_line
                     else f"<div class='hero'>{pick_card(row, p1, adj_keys)}{reference_card(row, p1, adj)}</div>"),
              "v2": f"<div class='hero solo'>{pick_card(row, p2, set())}</div>"}  # 分析マーク・騎手補正は A1 の側だけ
    # 予想1(A1)・予想2(v2)の切り替え(2026-10-31、表示だけ)。中身の並びは今までと同じ:
    # 買い目を見出しのすぐ下に、本命・注目馬はその後(2026-10-26)→ 予想の根拠
    panes = {}
    for key, prof, rec, probs in (("a1", "A1", a1, p1), ("v2", "v2", v2, p2)):
        if not rec and key == "v2":
            continue
        part = []
        if new and key == "v2":  # phase266: 予想2 のタブ = 目安 2 つ → 本命・注目馬(判定・買い目は出さない)
            panes[key] = gauge_html("race", row) + gauge_buy_html(row) + gauge_html("pop", row) + f"<div style='margin-top:14px'>{heroes[key]}</div>"
            continue
        if rec:
            p = rec[0]
            part.append(main_bets_panel(p, probs, m, res))
            raw_b = p["plan_b_json"] if "plan_b_json" in p.keys() else None
            planb = plan_b_section(p, probs, m, res)
            inner = planb.replace("<div class='card ", "<div style='margin-top:10px' class='", 1)
            part.append(f"<details class='card' style='margin-top:14px'><summary>押さえ・穴目(買い目B・参考)</summary>{inner}</details>"
                        if raw_b else f"<div style='margin-top:14px'>{planb}</div>")
        part.append(f"<div style='margin-top:14px'>{heroes[key]}</div>")
        why = (f"<p><b>判定({prof})</b> {verdict_tag(rec[0])} {e(reason_text(rec[0], m, rules.get(prof)))}</p>" if rec
               else "<p>A1 の予想なし</p>")
        part.append(f"<section class='info' style='margin-top:14px'><h3>予想の根拠</h3>{why}</section>")  # 理由と詳しい分析
        panes[key] = "".join(part)
    y3 = yosou3_panes(row) if new and "v2" in panes else None  # phase268: 予想3 のタブ(始める日からだけ。無ければ今までと同じ)
    if y3:
        body.append(model_compare_line(row))
        body.append("<div class='seg' role='group' aria-label='予想2・予想1・予想3' style='padding:14px 0 0'>"
                    "<button class='filter active' data-model-tab='v2'>予想2(印)</button>"
                    "<button class='filter' data-model-tab='a1'>予想1(前の本命・買い目A)</button>"
                    f"<button class='filter' data-model-tab='p3'>{e(y3[0])}</button></div>"
                    f"<div data-model='v2' style='margin-top:10px'>{panes['v2']}</div>"
                    f"<div data-model='a1' style='margin-top:10px'>{panes['a1']}</div>"
                    f"<div data-model='p3' style='margin-top:10px'>{y3[1]}</div>")
    elif "v2" in panes and new:  # phase266: 予想2 のタブを先に(既定)、予想1 は今の中身のまま 2 つ目(買い目A・B も残す、ユーザー 11/11)
        body.append(model_compare_line(row))
        body.append("<div class='seg' role='group' aria-label='予想2・予想1' style='padding:14px 0 0'>"
                    "<button class='filter active' data-model-tab='v2'>予想2(印)</button>"
                    "<button class='filter' data-model-tab='a1'>予想1(前の本命・買い目A)</button></div>"
                    f"<div data-model='v2' style='margin-top:10px'>{panes['v2']}</div>"
                    f"<div data-model='a1' style='margin-top:10px'>{panes['a1']}</div>")
    elif "v2" in panes:
        body.append(model_compare_line(row))
        body.append("<div class='seg' role='group' aria-label='予想1・予想2' style='padding:14px 0 0'>"
                    "<button class='filter active' data-model-tab='a1'>予想1 A1(本命)</button>"
                    "<button class='filter' data-model-tab='v2'>予想2 v2(比較用)</button></div>"
                    f"<div data-model='a1' style='margin-top:10px'>{panes['a1']}</div>"
                    f"<div data-model='v2' style='margin-top:10px'>{panes['v2']}</div>")
    elif new:  # 予想2 が無い: 予想1 を出し、その旨と目安を先に
        body.append("<p class='warn' style='margin-top:14px'>予想2 の予想が無いので、予想1 の印を出しています。</p>"
                    + gauge_html("race", row) + gauge_buy_html(row) + gauge_html("pop", row) + panes["a1"])
    else:
        body.append(panes["a1"])
    pm = (p2 or p1) if new else (p1 or p2)  # 展開・重賞の印に使う予想(替えの後は予想2)
    body.append(pace_bias_section(row, pm, load_bias_live(row["rid"])))  # 展開とバイアス(phase74 4章 段階 A)
    body.append(graded_section(row.get("graded"), pm or {}))  # 重賞の傾向(参考、phase81)・重賞特化予想(試験、phase96)
    # 全頭の一覧(確率・オッズ・人気・着順)。スマホ向けの2段の行と、並べ替えできる表(折りたたみ)
    odds_rank = popularity(odds)  # 同じオッズは同じ順位(危険な人気馬の判定と合わせる)
    danger = row.get("danger") or {}

    def all_horses(probs, other, no, other_no, marked, adj_on):
        """全頭の予測一覧を 1 つの予想の順で作る。other はもう片方の予想(2段目と表の列に 3着内率と印、2026-10-31)。"""
        other_rank = {v["name"]: j for j, (_, v) in enumerate(ordered_probs(other))}
        name_other = {v["name"]: v for v in other.values()}
        trs, rows_hl = [], []
        for i, (k, v) in enumerate(ordered_probs(probs)):
            num, frame = num_frame(m, res, k, v["name"])
            fin = finish_of(res, k, v["name"]) if res["done"] else None
            q, j = name_other.get(v["name"]), other_rank.get(v["name"])
            q_mark = (MARKS[j] if j < len(MARKS) else f"{j + 1}位") if j is not None else ""
            sd = row.get("super_danger")
            star, drop = super_danger_fold(sd, k)  # phase293: マイナスの札の数字を足して −5 以下なら ‼超危険馬 1 つにまとめる
            t_head = " <span class='tag blue'>騎手補正</span>" if adj_on and k in adj_keys else ""
            t_danger = f" <span class='tag warn' title='{e(DANGER_TITLE)}'>危険な人気馬</span>" if k in danger else ""
            t_mid1 = (trial_tags(row.get("trial"), k) + graded_tags(row.get("graded"), k) + jump_tags(row.get("jump"), k)
                      + signal_tags(row.get("signals"), k))
            t_unwon = unwon_tags(row.get("unwon"), k, strong=bool((sd or {}).get("unwon_strong")))
            t_hu, t_mid2 = handicap_tags(row.get("handicap_up"), k), hour_move_tags(row.get("hour_move"), num) + slope_fast_tags(row.get("slope_fast"), k)
            t_tk, t_rl = train_kind_tags(row.get("train_kind"), k), race_level_tags(row.get("race_level"), k)
            base = t_head + t_danger + t_mid1 + fade_tags(row.get("fade"), k) + t_unwon + t_hu + t_mid2 + t_tk + t_rl  # まとめる前の列(並びは今までと同じ)
            tags = base if not drop else (star + t_head + ("" if "danger" in drop else t_danger) + t_mid1
                                          + fade_tags(row.get("fade"), k, drop_fade="fade_checked" in drop) + t_unwon
                                          + ("" if "handicap_up" in drop else t_hu) + t_mid2
                                          + ("" if "train_kind" in drop else t_tk) + ("" if "weak_win" in drop else t_rl))
            # 1 頭 5 つまで(A3)の後ろの札は、まとめる前の列で数えて決める(まとめて空いた枠に札を足さない、phase293)
            more = three_views_tags(row.get("three_views"), num, base)  # phase277: 1 頭 5 つまでの中で一番後ろ
            more += jockey_track_tags(row.get("jockey_track"), k, base + more)  # phase281: 騎手の札はその後ろ(5 つあれば出さない)
            more += first_blinker_tags(row.get("first_blinker"), num, base + more)  # phase287: 初ブリンカーは一番後ろ(空きがあるときだけ)
            tags += more
            ext = [f"勝率 {pct(v.get('win'))}", f"連対 {pct(v.get('top2'))}", f"{other_no} {q_mark} {pct(q['top3'])}" if q else "",
                   e(f"{odds_rank[v['name']]}番人気({odds[v['name']]:.1f})") if v["name"] in odds else "",
                   wet_sire_ext(row.get("wet_sire"), k)]  # phase323d: 道悪ダートの父(出さないときは空で並ばない)
            rows_hl.append(hl_row(MARKS[i] if i < len(MARKS) and marked else "", num, frame, f"<b>{e(v['name'])}</b>",
                                  m["horses"].get(v["name"], {}).get("jockey") or "", pct(v.get("top3")), "推定3着内率", ext,
                                  "top" if i == 0 and marked else "", fin=fin_badge(fin["finish"]) if fin else "", tags=tags))  # 着順は左端のバッジ(2026-10-18)
            # 並べ替えできる表(今までと同じ列。枠は表の列、馬番は数字)
            hm = m["horses"].get(v["name"], {})
            num = horse_num(m, res, k, v["name"])
            fin_txt, fin_v = ("—", 99) if fin is None else (("取消など", 98) if fin["finish"] is None else (f"{fin['finish']}着", fin["finish"]))
            pop = f"{odds_rank[v['name']]}番人気({odds[v['name']]:.1f})" if v["name"] in odds else "—"
            frame = hm.get("frame")
            trs.append(f"<tr><td class='mark' data-v='{i}'>{MARKS[i] if i < len(MARKS) and marked else ''}</td>"
                       f"<td data-v='{frame or 99}'>{waku(frame) or '—'}</td>"
                       f"<td class='l{' hi' if i == 0 and marked else ''}' data-v='{num or 99}'><b>{e(str(num or '—'))}</b> {e(v['name'])}"
                       f"{' <span class=\"tag blue\" title=\"騎手補正の対象(参考)\">騎手補正</span>' if adj_on and k in adj_keys else ''}"
                       f"{' <span class=\"tag warn\" title=\"' + e(DANGER_TITLE) + '\">危険な人気馬</span>' if k in danger else ''}</td>"
                       f"<td>{e(hm.get('jockey') or '')}</td>"
                       f"<td data-v='{-(v.get('win') or 0)}'>{pct(v.get('win'))}</td>"
                       f"<td data-v='{-(v.get('top2') or 0)}'>{pct(v.get('top2'))}</td>"
                       f"<td data-v='{-(v.get('top3') or 0)}'><b>{pct(v.get('top3'))}</b><div class='bar' style='width:{min(100, (v.get('top3') or 0) * 100):.0f}%'></div></td>"
                       f"<td data-v='{-(q['top3'] if q else 0)}'>{(q_mark + ' ') if q else ''}{pct(q['top3']) if q else '—'}</td>"
                       f"<td data-v='{odds_rank.get(v['name'], 99)}'>{e(pop)}</td><td data-v='{fin_v}'>{e(fin_txt)}</td></tr>")
        table = ("<div class='tablewrap'><table class='wide' data-sortable><tr><th data-k='0'>印</th><th data-k='1'>枠</th>"
                 "<th class='l' data-k='2'>馬番 / 馬名</th><th>騎手</th><th data-k='4'>推定勝率</th><th data-k='5'>連対率</th>"
                 f"<th data-k='6'>推定3着内率</th><th data-k='7'>{other_no} 3着内率</th>"
                 f"<th data-k='8'>人気{'(' + e(odds_time(a1[0], row['date'])) + ')' if odds else ''}</th><th data-k='9'>着順</th></tr>"
                 f"{''.join(trs)}</table></div>")
        hl = f"<div class='body' style='padding:4px 13px'>{hour_move_missing(row.get('hour_move'))}{''.join(rows_hl)}</div>"
        return panel("全頭の予測一覧", f"推定3着内率({no})の順。左端は着順。2段目は勝率・連対率・{other_no}の印と 3着内率・人気", HL_SORT,
                     hl + f"<details class='more' style='margin:0 13px'><summary>表で見る(見出しを押すと並べ替え)</summary>{table}</details>",
                     " style='margin-top:14px'")

    if "v2" in panes and p1 and new:  # phase266: 予想2 の一覧が先(スクリプトが無いときも上に出る)
        body.append(f"<div data-model='v2'>{all_horses(p2, p1, '予想2', '予想1', True, False)}</div>"
                    f"<div data-model='a1'>{all_horses(p1, p2, '予想1', '予想2', True, True)}</div>")
    elif "v2" in panes and p1:  # 上の予想1・予想2 のタブで入れ替える(2026-10-31。騎手補正の印は A1 の側だけ)
        body.append(f"<div data-model='a1'>{all_horses(p1, p2, '予想1', '予想2', True, True)}</div>"
                    f"<div data-model='v2'>{all_horses(p2, p1, '予想2', '予想1(A1)', True, False)}</div>")
    else:
        body.append(all_horses(p1 or p2, p2 if p1 else {}, "予想1" if p1 else "予想2", "予想2", bool(p1), True))
    if y3:  # phase268: 予想3 の全頭の一覧(予想3 のタブのときだけ見える)
        body.append(f"<div data-model='p3'>{y3[2]}</div>")
    if "v2" in panes:
        # タブのスクリプトは一覧の後(上の買い目と下の一覧の両方を入れ替える)。替えの後は予想2 を既定に
        body.append(MODEL_JS.replace("show('a1')", "show('v2')") if new else MODEL_JS)
    # 自分の馬券・読みは予想(全頭の一覧・展開)を見てから書くので、その下に(phase161)
    body.append(user_bet_card(row, pm, odds))  # 自分の馬券(phase126)
    body.append(user_read_card(row))  # 読み(phase154)
    body.append(f"<div style='margin-top:14px'>{review_info(row)}</div>")  # 結果(確定後。前は「確定後に表示」)
    body.append(f"<div class='two'>{info_note(row, odds)}{history_info(row)}</div>")
    title = f"{row['track']}{row['r']}R {m['name'] or ''}"
    return page(title, "".join(body), fresh, active="detail")


def user_bet_card(row, probs: dict, odds: dict) -> str:
    """自分の馬券のカード(phase126)。発走前(結果の取り込み前)はフォーム、後は記録だけ。作れなければ空。"""
    if site_bets is None:
        return ""
    try:
        m, res = row["meta"], row["res"]
        horses = _card_horses(row)
        a1 = row["a1"][0] if row.get("a1") else None
        order = ordered_probs(probs) if probs else []
        pick = order[0][1]["name"] if order else None
        ctx = {"rid": row["rid"], "kind": "jra", "date": row["date"], "track": row["track"], "r": row["r"], "post_time": row.get("post_time"),
               "context": {"verdict": a1["verdict"] if a1 else None, "pick": pick,
                           "pick_num": m["horses"].get(pick, {}).get("num") if pick else None,
                           "odds_time": odds_time(a1, row["date"]) if a1 and odds else None}}
        return site_bets.card_for(ctx, horses, open_form=not res["done"])
    except Exception:  # noqa: BLE001 - 参考の表示でサイトを止めない
        return ""


def user_read_card(row) -> str:
    """読みのカード(phase154)。結果の取り込みの前だけ出す。作れなければ空。"""
    if site_reads is None:
        return ""
    try:
        ctx = {"rid": row["rid"], "kind": "jra", "date": row["date"], "post_time": row.get("post_time")}
        return site_reads.card_for(ctx, _card_horses(row), open_form=not row["res"]["done"])
    except Exception:  # noqa: BLE001 - 参考の表示でサイトを止めない
        return ""


def bias_live_section(rec: dict | None, race_date: str) -> str:
    """当日の内外の偏り(参考・未確認、phase39)。前向きの判定の期間より前のレース・表が無いときは出さない。"""
    if rec is None or race_date < BIAS_FROM:
        return ""
    title = "<b>当日の内外の偏り</b>"  # 説明は外し、文は札に(phase161)
    none = bias_badge(None)
    if not rec:
        return f"<div class='card'>{title}<div>{none} <span class='note'>発走前の記録なし</span></div></div>"
    if rec["excluded"]:
        return f"<div class='card'>{title}<div>{none} <span class='note'>対象外: {e(rec['excluded'])}</span></div></div>"
    if rec["b_day"] is None:
        return f"<div class='card'>{title}<div>{none} <span class='note'>確定がまだ無い</span></div></div>"
    # 有利な側の馬番は上の図にあるので出さない・計算の時刻も外した(11/14 ユーザー「要点に絞って」)
    badge = bias_badge(rec["favored"], bool(rec["strong"]), rec["n_prior"])
    return f"<div class='card'>{title}<div>{badge}</div></div>"


def pre_race_horses(row, meta_dir: Path | None = None) -> list[dict]:
    """結果の取り込みの前(中央の entries はまだ空)の走る馬(phase180)。馬の ID は表示する予想の probs のキー、
    馬番・騎手は自動の予想が残した出馬表の事実(jra_live.write_meta)から名前で突き合わせる。展開予想にいない馬は除く。
    meta が無い、または名前の合わない馬がいれば空(全頭そろわない材料では出さない)。"""
    p = (row.get("a1") or row.get("v2") or (None,))[0]
    mf = (meta_dir or JRA_LIVE_DIR / "meta") / f"{row['rid']}.json"
    if not p or not p["probs_json"] or not mf.exists():
        return []
    try:
        by_name = {h.get("name"): h for h in json.loads(mf.read_text(encoding="utf-8")).get("horses") or []}
        probs = json.loads(p["probs_json"])
    except (OSError, ValueError):
        return []
    shown = set(row["meta"].get("horses") or {})  # 展開予想・出馬表の馬名
    out = []
    for k, v in probs.items():
        if shown and v.get("name") not in shown:
            continue
        h = by_name.get(v.get("name")) or {}
        if not h.get("num"):
            return []
        out.append({"horse_number": int(h["num"]), "horse_id": k, "jockey_id": h.get("jockey_id")})
    return out


def central_hana(conn, rows_all: list, today: str) -> None:
    """中央のハナの見込み(phase137、表示だけ)を row["hana"] = {馬番: 確率} に。障害は出さない。
    走る馬 = 結果があれば着順のある馬、無ければ展開予想の馬(取消を除く)。DB は開催日ごとに 1 回だけ読む。
    結果の取り込みの前は entries に馬がいないので、予想と出馬表の事実から(pre_race_horses、phase180)。
    馬場・レース名・条件も races に無ければ展開予想のページの出馬表の値。"""
    for row in rows_all:
        row["hana"] = {}
    try:
        from keiba_ai import hana
        cfg = hana.load_config()
        lo = (_date.fromisoformat(today) - timedelta(days=HANA_DAYS)).isoformat()
        by_date: dict[str, dict] = {}
        by_id = {}
        for row in rows_all:
            if row["date"] == "日付不明" or row["date"] < lo or row.get("surface") not in ("芝", "ダート"):
                continue
            nums = {int(h["num"]) for h in (row["meta"].get("horses") or {}).values() if h.get("num")}
            ents = conn.execute("select horse_number, horse_id, jockey_id, finish_position from entries where race_id=?",
                                (row["rid"],)).fetchall()
            done = any(x[3] is not None for x in ents)
            hs = [{"horse_number": int(n), "horse_id": h, "jockey_id": j} for n, h, j, f in ents
                  if n and ((f is not None) if done else (not nums or int(n) in nums))] if ents else pre_race_horses(row)
            cond = conn.execute("select track_condition, race_name, conditions from races where race_id=?", (row["rid"],)).fetchone()
            if not cond:
                cond = (replay_race(row["meta"]).get("going"), row["meta"].get("name"), row["meta"].get("conditions"))
            by_date.setdefault(row["date"], {})[row["rid"]] = {
                "horses": hs, "dist": row.get("distance"), "track_code": row["rid"][4:6], "surface": row.get("surface"),
                "going": cond[0], "race_name": cond[1], "conditions": cond[2]}
            by_id[row["rid"]] = row
        from keiba_ai import formation_prob, pace_prob
        fcfg = formation_prob.load_config()
        pcfg = pace_prob.load_config()
        for d, races in by_date.items():
            try:  # ペースの見込み(phase173、表示だけ。show=false なら空)
                for rid, p in pace_prob.day_probs(conn, races, d, pcfg, cfg).items():
                    by_id[rid]["pace"] = p
            except (sqlite3.Error, ValueError, KeyError, TypeError):
                pass
            simp: dict = {}  # 展開のシミュレーションの材料(phase172)
            for rid, p in formation_prob.day_probs(conn, races, d, False, fcfg, cfg, params_out=simp).items():  # ハナと位置の流れ(phase168)を同時に
                by_id[rid]["hana"] = p["hana"]
                by_id[rid]["fprob"] = {k: v for k, v in p.items() if k != "hana"}
                by_id[rid]["simp"] = simp.get(rid)
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        return


def central_corner(conn, rows_all: list, today: str) -> None:
    """row["up_arrows"](馬番 → ›››の段)と row["lean"](今日のここまでの前残り・差し)。phase256 6 章、表示だけ。
    走る馬はハナの見込みと同じ(結果があれば単勝オッズのある馬、無ければ展開予想の馬、DB に無ければ予想の馬)。"""
    def get(row):
        if row.get("surface") not in ("芝", "ダート"):
            return None
        nums = {int(h["num"]) for h in (row["meta"].get("horses") or {}).values() if h.get("num")}
        ents = conn.execute("select horse_number, horse_id, finish_position, win_odds from entries where race_id=?", (row["rid"],)).fetchall()
        done = any(x[2] is not None for x in ents)
        if ents:
            hs = [(int(n), h) for n, h, _f, o in ents if n and ((o is not None and o > 0) if done else (not nums or int(n) in nums))]
        else:
            hs = [(int(x["horse_number"]), x["horse_id"]) for x in pre_race_horses(row)]
        return {"date": row["date"], "track": row["tcode"], "surface": row["surface"], "R": row["r"], "horses": hs, "race_id": row["rid"]}
    try:
        import site_corner
        site_corner.attach(rows_all, conn, "jra", today, get)
    except Exception:  # noqa: BLE001 - 参考の表示。作れなくてもサイトは作る
        for row in rows_all:
            row.setdefault("up_arrows", None)
            row.setdefault("lean", None)
            row.setdefault("lean_day", None)
            row.setdefault("result_shape", None)


def pace_bias_section(row, probs: dict, bias: dict | None) -> str:
    """展開とバイアス(phase74 4章 段階 A)。既存の値を並べるだけ: 展開予想の隊列(予想の3角の順位・脚質)と
    当日の内外の偏り(phase39 の記録)。合わせた有利・不利の判定はしない(未検証、9.2 Q3)。ペースは出さない(phase8 3.2)。"""
    m = row["meta"]
    acc = _pace_acc()
    hs = [h for h in replay_horses(m) if h.get("num")]
    known = [h for h in hs if h.get("corners") and not h.get("no_position")]
    n = len(hs)
    # ペース・逃げの数・隊列の精度の注記は折りたたみの中(phase106 4)。図と当日の偏りの要約は外に出す
    if row.get("pace"):  # phase173 のペースの見込み(基準を満たした系だけ)は図の下の「ペース」の行
        from keiba_ai import pace_prob
        notes = [f"<p><b>想定ペース</b>: 図の下の「ペース」の行。{e(pace_prob.note())}</p>"]
    else:
        notes = [f"<p><b>想定ペース</b>: 確認できない(自動の予想は実際のペースとの相関 {acc['pace_corr']:.2f} で精度が足りないため出さない)</p>"
                 if acc else "<p><b>想定ペース</b>: 確認できない</p>"]
    parts = []
    frames = {h["num"]: h.get("frame") for h in hs}
    names = {h["num"]: h.get("name") or "" for h in hs}
    groups = ""
    if known:
        rank = {h["num"]: h["corners"][0] for h in known}
        top_name = honmei(probs)[1]["name"] if probs else None  # ◎ は流れの行に必ず出す(phase168)
        focus = [h["num"] for h in hs if top_name and h.get("name") == top_name]
        groups = formation_groups(rank, n, frames, [h["num"] for h in hs if h not in known],
                                  hana_p=row.get("hana"), fprob=row.get("fprob"), focus=focus,
                                  pace_p=row.get("pace"), surface=row.get("surface"))  # 図の下に置く
        nige = sum(1 for h in known if h.get("style") == "逃げ")
        notes.append(f"<p class='note ex'>脚質が「逃げ」の予想 {nige}頭。前・中・後は予想の3角の順位を頭数で3等分した区分。</p>")
        if acc:
            notes.append(f"<p class='note ex'>隊列の予想の精度(実測): 3角の順位相関 {acc['rho3']:.2f}、4角 {acc['rho4']:.2f}、"
                         f"先頭の的中 {acc['lead']:.0%}。順位相関は1が完全一致、0が無関係。</p>")
    else:
        parts.append("<h4>予想の隊列</h4><p>データなし(このレースの展開予想のページが無い、または位置のデータが無い)</p>")
    # 当日の内外の偏り(phase39 の記録をそのまま。記録の対象の前のレースは「データなし」)
    side, bhs = {}, []
    if bias and not bias.get("excluded") and bias.get("b_day") is not None:
        bhs = json.loads(bias.get("horses_json") or "[]")
        side = {h["number"]: h["side"] for h in bhs}
    # 図(2026-10-22): 予想の隊列 × 内・中・外の帯(当日の偏りの色)。馬番は展開予想 → 偏りの記録 → 出馬表の順に集める
    nums = sorted(set(frames) | set(side)) or sorted({h["num"] for h in (m.get("horses") or {}).values() if h.get("num")})
    fr_all = {**{h["num"]: h.get("frame") for h in (m.get("horses") or {}).values() if h.get("num")}, **{k: v for k, v in frames.items() if v}}
    try:  # 上がりやすい馬の矢印と今日のここまでの前残り・差し(phase256 6 章)
        import site_corner
        header = site_corner.banner_html(row.get("lean"), "jra", row["date"] == datetime.now(JST).date().isoformat(), e)
        groups = site_corner.arrows_line(row.get("up_arrows"), fr_all, num_chip) + groups  # 図のすぐ下に
    except Exception:  # noqa: BLE001
        header = ""
    diagram = bias_diagram(nums, fr_all, {h["num"]: h["corners"][0] for h in known}, n or len(nums), bhs,
                           bias.get("favored") if side else None, bool(bias.get("strong")) if side else False,
                           surface=row.get("surface"), footer=groups, arrows=row.get("up_arrows"), header=header)
    if diagram:
        parts.insert(0, diagram)
    try:  # 結果の後の 3角 → 4角 → ゴール(phase256 6.1)
        import site_corner
        rs_html = site_corner.result_html(row.get("result_shape"), num_chip, e)
    except Exception:  # noqa: BLE001
        rs_html = ""
    if rs_html:
        parts.insert(1 if diagram else 0, rs_html)
    # コースの起伏の文は 11/14 に外した(ユーザー「起伏の説明がそもそもいりません」)
    bsec = bias_live_section(bias, row["date"])
    parts.append(bsec or "<h4>当日の内外の偏り</h4><p>データなし(当日の偏りの記録が無い)</p>")
    parts.append("<details class='more'><summary>ペースと隊列の予想の注記</summary>" + "".join(notes) + "</details>")
    # 馬ごとに並べる(判定はしない)
    fprob = row.get("fprob") or {}
    if known or side or fprob:
        rows = []
        for num in sorted(set(frames) | set(side)):
            h = next((x for x in hs if x["num"] == num), {})
            pos = (f"{pos_group(h['corners'][0], n)}(3角 {h['corners'][0]}番手)" if h in known else "位置データなし") if h else "—"
            ft = fprob_text(fprob, num)
            rows.append(f"<div class='grp'>{num_chip(num, frames.get(num))}<span>{e(names.get(num, ''))}</span>"
                        f"<span class='note'>予想位置 {e(pos)}{' · ' + e(h['style']) if h.get('style') else ''}"
                        f"{' · 当日の偏りで' + e(SIDE_LABEL.get(side[num], side[num])) if num in side else ''}"
                        f"{' · ' + e(ft) if ft else ''}</span></div>")
        parts.append("<details class='more'><summary>馬ごとに並べる</summary>" + "".join(rows)
                     + "<p class='note ex'>位置の予想と内外の偏りを並べただけ。合わせた有利・不利は判定していない(未検証)。"
                     "内が有利でも外の枠から内に入れるとは限らない。"
                     + ("前・中・後の割合は位置の流れの見込み。材料は直近 5 走(365 日)の位置で、予想の隊列の順位"
                        "(騎手・枠の補正つき)とは少し違うことがある。" if fprob else "") + "</p></details>")
    stale = ""
    # 展開のアニメーションの数字は凍結の本予想(予想1)が書く。画面の替えの後(phase266)も予想1 の ◎ と照らす
    # (画面の主の予想2 と照らすと、アニメーションのあるページすべてに出ていた。11/14 は 35/35・11/15 は 34/34。11/16 に直した)
    a1 = row.get("a1") if row.get("main_v2") else None
    cp = json.loads(a1[0]["probs_json"]) if a1 and a1[0]["probs_json"] else probs
    if m["data_top3"] and cp:
        _k, top = honmei(cp)
        d = m["data_top3"].get(top["name"])
        if d is None or abs(d - top["top3"]) > 0.005:
            stale = " <span class='tag warn'>別の時点の予想</span>"
    if m["replay"] and m["replay_html"]:
        try:
            row["anim_html"] = anim_html(row)
        except (ValueError, TypeError, KeyError, OSError):  # 材料の形が想定外なら今までのページのまま(サイト全体は止めない)
            row["anim_html"] = None
        title = "展開のシミュレーション(1 回ごとに変わる)" if row["anim_html"] else "展開予想のアニメーション(試作)"
        parts.append(anim_details(title + stale, row["anim_html"] or m["replay_html"]))
    return (f"<section class='info pb' style='margin-top:14px'><h3>展開とバイアス(参考)</h3>{''.join(parts)}"
            "<p class='note ex'>A1 の確率・判定・買い目には使っていない。</p></section>")


def archive_page(by_date: dict, nar_cards: list, fresh, summary_html: str = "") -> str:
    """過去予想(phase74 3章 6)。開催日の新しい順に、中央・地方の日別のページへ。日別のページで場・レースを選ぶ。
    ホームから移した過去成績のタイルと直近の振り返りを先頭に置く(Issue #17)。"""
    nar_by: dict[str, list] = {}
    for c in nar_cards:
        nar_by.setdefault(c["date"], []).append(c)
    items = []
    for d in sorted(set(by_date) | set(nar_by), reverse=True):
        rs, cs = by_date.get(d, []), nar_by.get(d, [])
        parts = []
        if rs:
            tr = "・".join(dict.fromkeys(r["track"] for r in sorted(rs, key=lambda x: x["tcode"])))
            buy = sum(1 for r in rs if r["a1"] and r["a1"][0]["verdict"] in ("買い", "少額"))
            done = sum(1 for r in rs if r["res"]["done"])
            parts.append(f"<a href='day_{d.replace('-', '')}.html'><span class='tag'>中央</span> {e(tr)} {len(rs)}R</a>"
                         f"<span class='note'>買い・少額 {buy} · 結果 {done}/{len(rs)}</span>")
        if cs:
            tr = "・".join(dict.fromkeys(c["track"] for c in sorted(cs, key=lambda x: x["rid"])))
            buy = sum(1 for c in cs if c.get("rec"))
            parts.append(f"<a href='nar_day_{d.replace('-', '')}.html'><span class='tag nar'>地方</span> {e(tr)} {len(cs)}R</a>"
                         f"<span class='note'>買い判定 {buy}</span>")
        items.append(f"<div class='alert' style='display:block'><b>{e(d)}</b>"
                     + "".join(f"<div class='grp' style='margin-top:6px'>{p}</div>" for p in parts) + "</div>")
    body = (heading("ARCHIVE", "過去予想", "開催日を選ぶと、その日の中央・地方の一覧へ。そこから場・レースを選ぶ。")
            + (f"<div class='stats'>{summary_html}</div>" if summary_html else "") + recent_review(by_date)
            + "<section class='panel'><div class='body' style='padding:4px 13px'>"
            + ("".join(items) or "<p class='empty'>予想の記録なし</p>") + "</div></section>"
            + "<p class='note ex' style='margin-top:12px'>レースの予想は発走前(なければ一括の予想)の記録のまま表示し、結果は確定後に別の欄に出す。"
              "どの時点の予想かはレース詳細の「予想の履歴」に。中央の買い・少額は表示している予想の判定、地方は暫定の基準の判定。</p>")
    return page("過去予想", body, fresh, active="past")


def glance_html(row) -> str:
    """レース詳細の 3 行サマリ(phase129 1c)。材料は直前の 1 画面と同じ jra_item。一括の予想だけ(post_hoc)のレースは
    確定オッズの人気で土台を出さない(「人気を確認できない」、phase145)。作れなければ出さない(サイトは止めない)。"""
    if site_soon is None:
        return ""
    try:
        import site_glance
        it = site_soon.jra_item({**row, "post_hoc": False}, load_bias_live(row["rid"]), replay_horses(row["meta"]), soon_helpers())
        if it and row.get("post_hoc"):
            it = {**it, "top": {**it["top"], "pop": None}, "pop_at": None, "mb": None}  # 万馬券の見込みも出さない(phase179)
        return site_glance.glance_card(it, soon_helpers())
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def soon_page_html(jra_rows: list, nar_cards: list, now: datetime) -> str:
    """直前の 1 画面(phase128)。1 レースの材料が作れなくてもそのレースを飛ばす。全体が作れなければ案内だけ。"""
    today = now.date().isoformat()
    try:
        h = soon_helpers()
        items = []
        for row in jra_rows:
            try:
                items.append(site_soon.jra_item(row, load_bias_live(row["rid"]), replay_horses(row["meta"]), h))
            except Exception:  # noqa: BLE001
                continue
        items += [c.get("soon") for c in nar_cards if c.get("date") == today and c.get("soon")]
        return site_soon.soon_page(page, items, now, h)
    except Exception as exc:  # noqa: BLE001
        return page("直前", f"<div class='card warn'>作れませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>", active="soon")


def empty_messages(d: str, jra_rows: list, nar_cards: list, today: str, nar_error: str | None) -> dict:
    """日ごとの空の状態の文言(UI 仕様 3.3、phase62 1章)。「開催なし」「予想なし」「取得失敗」を混ぜない。"""
    msgs = {}
    if not jra_rows and not nar_cards:
        msgs["all"] = "本日の予想なし" if d == today else "この日の予想なし"
    if not jra_rows:
        n = jra_schedule(d)
        msgs["jra"] = ("この日は中央の開催なし" if n == 0 else f"中央は開催あり({n}レース)・予想なし" if n
                       else "中央の予想なし(開催の有無は確認できない)")
    if nar_error:
        msgs["nar"] = f"地方のデータを読めない(取得失敗): {nar_error}"
    elif not nar_cards:
        msgs["nar"] = "地方の予想なし"
    if not any(is_recommended(r) for r in jra_rows):
        msgs["rec"] = "おすすめ(発走前の予想で「買い」「少額」)はない"
    return msgs


def index_page(by_date: dict, fresh, status_html: str = "", nar_cards: list | None = None, nar_error: str | None = None,
               now: datetime | None = None, banei_cards: list | None = None) -> str:
    """トップ(モックの「予想ホーム」に準拠。phase62 10章)。今日だけ(Issue #17): 左に今日のレース一覧(おすすめを先に、
    残りは発走時刻順。中央 → 地方)、右に次に発走するおすすめと次の開催日 → 過去予想・成績のページへのリンク。
    集計のタイル(対象レース・買い判定・結果確定)は置かない。過去成績と直近の振り返りは過去予想のページへ移した。
    外部の URL は置かない。絞り込みはページ内のスクリプトで出し入れするだけ(計算しない)。"""
    now = now or datetime.now(JST)
    today = now.date().isoformat()
    nar_cards = nar_cards or []
    banei_cards = banei_cards or []  # ばんえい(phase229): 予想なし。自分の欄に発走の順で置き、買い判定・集計には入れない
    banei_html: list[str] = []
    dates = [today]  # ホームは今日だけ。過去の日は過去予想(archive.html)、次の開催日はリンクで(Issue #17)
    rec_html, other_html, alerts, feats, msgs = [], [], [], [], []
    jra_new_html: list[str] = []  # phase266: 替えの後の中央のレース(判定が無いので、買い判定の欄と分けて発走の順に全部)
    for d in dates:
        hide = "" if d == today else " hidden"
        rows = sorted(by_date.get(d, []), key=_sort_key)
        recs = [r for r in rows if is_recommended(r)]
        ncs = sorted((c for c in nar_cards if c["date"] == d), key=lambda c: (0 if c["post_time"] else 1, c["post_time"] or "", c["track"], c["r"]))
        jra_new_html += [race_row(r, hide) for r in rows if r.get("main_v2")]
        # 中央と地方を発走時刻の順に混ぜ、買い判定のレースを先に・残り(見送りなど)は折りたたみの中へ(phase74 3章 1)
        items = ([((r["post_time"] or "")[11:16] or "99:99", r["track"], r["r"], is_recommended(r), race_row(r, hide)) for r in rows
                  if not r.get("main_v2")]
                 + [(c["post_time"] or "99:99", c["track"], c["r"], bool(c.get("rec")), nar_row(c, hide)) for c in ncs])
        for t, _tr, _r, rec, h in sorted(items, key=lambda x: x[:3]):
            (rec_html if rec else other_html).append(h)
        banei_html += [race_card(c, hide) for c in sorted((c for c in banei_cards if c["date"] == d), key=lambda c: (c["post_time"] or "99:99", c["r"]))]
        alerts += [a for a in (alert_item(r, hide) for r in rows) if a]
        upcoming = [r for r in recs if not r.get("post_time") or r["post_time"][:16] > now.isoformat()[:16]] if d == today else recs
        default = upcoming[0]["rid"] if d == today and upcoming else None
        feats += [feature_card(r, "" if r["rid"] == default else " hidden") for r in recs]
        for sec, msg in empty_messages(d, rows, ncs, today, nar_error).items():
            if sec == "rec":
                continue  # 買い判定の欄の「なし」は rec-none(絞り込みに合わせてページ内で出す)
            show = d == today and sec in ("all", "jra", "nar")
            link = prev_day_links(by_date, nar_cards, d) if sec == "all" else ""  # 空のときは前の開催日へ(phase106 2)
            msgs.append(f"<p class='empty' data-date='{e(d)}' data-sec='{sec}'{'' if show else ' hidden'}>{e(msg)}{link}</p>")
    has_default = any(" hidden" not in f.split(">", 1)[0] for f in feats)
    jra_today = by_date.get(today, [])
    nar_today = [c for c in nar_cards if c["date"] == today]
    banei_today = [c for c in banei_cards if c["date"] == today]
    tracks = list(dict.fromkeys(sorted({r["track"] for d in dates for r in by_date.get(d, [])})
                                + sorted({c["track"] for c in nar_cards + banei_cards if c["date"] in dates})))
    # 件数を添え、0 件の中央・地方は押せない(2026-10-26)。ばんえいは 0 件なら出さない(phase229)
    n_kind = {"all": len(jra_today) + len(nar_today) + len(banei_today), "jra": len(jra_today), "nar": len(nar_today), "banei": len(banei_today)}
    n_track = {t: sum(1 for r in jra_today if r["track"] == t) + sum(1 for c in nar_today + banei_today if c["track"] == t) for t in tracks}
    kinds = (("all", "すべて"), ("jra", "中央"), ("nar", "地方")) + ((("banei", "ばんえい"),) if n_kind["banei"] else ())
    cnt = lambda n: f"<span class='cnt'>{n}</span>"
    # 中央・地方と場の切り替えは 1 行にまとめる(スマホで一覧が下に押し出されないように、2026-10-26)
    filters = ("<div class='fbar'><div class='seg' role='group' aria-label='中央・地方'>"
               + "".join(f"<button class='filter{' active' if k == 'all' else ''}' data-filter='{k}'{' disabled' if not n_kind[k] else ''}>{t}{cnt(n_kind[k])}</button>"
                         for k, t in kinds)
               + f"</div><span class='sep'></span><div class='chips' role='group' aria-label='競馬場'><button class='filter active' data-track=''>すべての場{cnt(n_kind['all'])}</button>"
               + "".join(f"<button class='filter' data-track='{e(t)}'>{e(t)}{cnt(n_track[t])}</button>" for t in tracks) + "</div></div>"
               "<div class='legend'><span>左の線: <i style='background:var(--lime)'></i>的中 <i style='background:#4a5864'></i>不的中 "
               "<i style='background:var(--blue)'></i>結果待ち</span><span>馬番の色 = 枠の色</span>"
               "<span>地方の判定 S → C は自信スコアの高い順。中央の判定は "
               "<a href='results.html#guide'>見方</a></span></div>"
               "<details class='more' style='margin:0 13px'><summary>そのほかの絞り込み(R・結果状態)</summary><div class='filters' style='border:0;padding:0 0 8px'>"
               "<select id='f-r' aria-label='レース番号'><option value=''>すべてのR</option>"
               + "".join(f"<option value='{i}'>{i}R</option>" for i in range(1, 13)) + "</select>"
               "<select id='f-state' aria-label='結果状態'><option value=''>すべての結果状態</option>"
               + "".join(f"<option>{s}</option>" for s in STATE_FILTER) + "</select></div></details>")
    jra_new = (f"<div id='jra-sec'><h3 class='sec' id='jra-h'>中央のレース(発走の順・印は予想2)</h3><div id='jra-list'>{''.join(jra_new_html)}</div>"
               "<details class='more' id='jra-done' hidden><summary id='jra-done-sum'>中央 結果の出たレース</summary><div id='jra-done-list'></div></details></div>"
               if jra_new_html else "")  # phase266
    races = (f"<div class='races'>{''.join(msgs)}<p class='empty' id='nofit' hidden>条件に合うレースなし</p>"
             f"<p class='empty' id='nodata' hidden>この日の情報はまだない</p>"
             + jra_new +
             # これからの買い判定を上に、結果の出たものは折りたたみへ(ページ内のスクリプトが振り分ける。2026-10-26)
             f"<h3 class='sec' id='up-h'>買い判定のレース</h3><div id='rec-list'>{''.join(rec_html)}"
             "<p class='empty' id='rec-none' hidden>この条件の買い判定(発走前の予想で「買い」「少額」)のレースはない</p></div>"
             "<details class='more' id='done' hidden><summary id='done-sum'>結果の出た買い判定</summary><div id='done-list'></div></details>"
             f"<h3 class='sec plain'>危険な人気馬・騎手補正(中央・参考)</h3><div id='alert-list'>{''.join(alerts)}"
             "<p class='empty' id='alert-none' hidden>該当なし</p></div>"
             f"<details class='more' id='more'><summary>そのほかのレース(見送りなど) <span id='more-n'></span></summary>{''.join(other_html)}</details>"
             + (f"<div id='banei-sec'><h3 class='sec plain' style='color:var(--amber)'>ばんえい(予想なし・参考)</h3>{''.join(banei_html)}</div>"
                if banei_html else "")
             + "</div>")  # 地方の注意の折りたたみは中身が隠れて空に見えたので消した(11/21 ユーザー「消していい」)
    listing = panel("今日のレース一覧", ("中央は発走の順に全部(印は予想2。予想1 が買い・少額としたレースに札)。地方は買い判定のレースを先に、見送りなどは下の折りたたみの中"
                                    if jra_new_html else "買い判定のレースを先に。見送りなどは下の折りたたみの中。どれも発走時刻の順"),
                    f"<span class='tag' id='day-tag'>{e(today)}(今日)</span>", filters + races, " id='races'")
    none_msg = "今日のおすすめ(発走前の予想で「買い」「少額」)はない"
    pick_none = (f"<section class='feature' id='pick-none'{' hidden' if has_default else ''}><div class='eyebrow'>NEXT PICK</div>"
                 f"<p class='muted'>{none_msg}</p></section>")
    aside = (f"<aside class='pick'>{''.join(feats)}{pick_none}{next_day_links(by_date, nar_cards, today)}"
             f"{status_html.replace(chr(39) + 'card' + chr(39), chr(39) + 'panel callout' + chr(39))}</aside>")
    # 過去の開催日・振り返り・成績の集計はホームに置かず、過去予想・成績のページへ(Issue #17・#19)
    # 文の中のリンクは見えにくい(11/21 ユーザー)ので、ページごとのボタンを並べる
    go = [("archive.html", "過去の予想"), ("nar_index.html", "地方の予想"), ("results.html", "成績"),
          ("phases.html", "開発の記録")]  # phase219
    if site_eval_order is not None:
        go.append(("eval_order.html", "記録を開ける順番"))  # phase271
    days = ("<section class='panel callout' id='days' style='margin-top:14px'><h3>過去の予想</h3><div class='golinks'>"
            + "".join(f"<a href='{h}'>{t}<span>→</span></a>" for h, t in go) + "</div></section>")
    # 閲覧の日が生成の日より後なら、空にせず生成の日の一覧を出す(phase106 2。TOP_JS)
    body = (f"<div id='top-meta' data-built='{today}' data-now='{now.isoformat()[:16]}' data-at='{now.strftime('%m/%d %H:%M')}' hidden></div>"
            + "<div id='stale' class='card warn' hidden></div><div class='stats' id='today-stats'></div>"  # 今日の集計は TOP_JS が出す
            + f"<div class='grid'>{listing}{aside}</div>{days}{TOP_JS}" + (JRA_NEW_JS if jra_new_html else ""))
    return page("KEIBA LAB 予想ホーム", body, fresh, active="home")


# phase266: 中央の欄(替えの後)を「これから」と「結果の出た物(折りたたみ)」に分ける。TOP_JS の絞り込みの後に動く
JRA_NEW_JS = """<script>
(function(){var $=function(id){return document.getElementById(id)};if(!$('jra-sec'))return;
var all=function(q){return Array.prototype.slice.call(document.querySelectorAll(q))};
function run(){var up=$('jra-list'),dl=$('jra-done-list');
var cs=all('#jra-list .race,#jra-done-list .race').sort(function(a,b){return a.querySelector('.rtime').textContent<b.querySelector('.rtime').textContent?-1:1});
cs.forEach(function(x){if(x.dataset.state==='結果待ち')up.appendChild(x)});
cs.slice().reverse().forEach(function(x){if(x.dataset.state!=='結果待ち')dl.appendChild(x)});
var vis=function(q){return all(q).filter(function(x){return !x.hidden}).length},w=vis('#jra-list .race'),n=vis('#jra-done-list .race');
$('jra-h').textContent='中央 これからのレース '+w+'レース(印は予想2)';$('jra-h').hidden=!w;
$('jra-done-sum').textContent='中央 結果の出たレース '+n+'レース';$('jra-done').hidden=!n;$('jra-done').open=!w;
$('jra-sec').hidden=!w&&!n;
// 上の集計と「この日の結果」は地方の買い判定だけになるので、言葉を地方に(中央は判定を出さない)
all('#today-stats .stat label').forEach(function(l){if(l.textContent==='買い判定')l.textContent='地方の買い判定';if(l.textContent==='的中(買い目A)')l.textContent='地方の的中'});
var pn=$('pick-none');if(pn&&pn.innerHTML.indexOf('(買い目A)')>=0)pn.innerHTML=pn.innerHTML.replace('買い判定は全部終わった','地方の買い判定は全部終わった').replace('(買い目A)','(地方の買い判定)')}
run();all('.filter[data-filter],.chips .filter').forEach(function(b){b.addEventListener('click',run)});
['f-r','f-state'].forEach(function(id){var x=$(id);if(x)x.addEventListener('change',run)})})();
</script>"""


def results_page(conn, fresh, rows_all: list | None = None, nar_roi: list | None = None, rules: dict | None = None) -> str:
    """成績(モックの「成績・検証」に準拠。phase62 10章)。タイル(確認期間の主指標)→ 回収率の説明 → 中央・地方の切り替え →
    5.4 の回収率・的中率 → 折りたたみの「詳しい検証」(評価テーブル・判定ごと・確認期間の途中経過)→ 折りたたみの「見方」(旧 guide.html)。"""
    def ci(c, days):
        if c is None:
            return "開催日が少ないため未計算" if days is not None and days < 2 else "—"
        return f"{c[0] * 100:+.1f}% 〜 {c[1] * 100:+.1f}%"
    weeks = max(0, (datetime.now(JST).date() - _date.fromisoformat(CONFIRM_FROM)).days // 7 + 1)
    main = evaluate_predictions(conn, "a1:general", CONFIRM_FROM, source="batch")
    c = main["paired_diff_ci95"]
    tiles = (stat("評価対象レース", str(main["races_evaluated"]), f"確定結果のみ・A1 の一括の予想・{CONFIRM_FROM}〜")
             + stat("本命馬の複勝率", pct(main["honmei_place_rate"]), "既存集計値(主指標)")
             + stat("1番人気の複勝率", pct(main["favorite_place_rate"]), "比較指標", "plain")
             + stat("信頼区間", "—" if c is None else f"<span style='font-size:18px'>{c[0] * 100:+.1f}〜<wbr>{c[1] * 100:+.1f}</span>"
                    "<span style='font-size:12px'> pt</span>", "本命 − 1番人気の差の95%区間" + ci_words(c),
                    "" if c is not None and c[0] > 0 else "neg" if c is not None and c[1] < 0 else "plain"))  # 区間が0より下なら赤、0をまたげば白
    erows = [f"<tr><td>全体</td><td>{main['races_evaluated']}</td><td>{pct(main['honmei_place_rate'])}</td>"
             f"<td>{pct(main['favorite_place_rate'])}</td><td>{pct(main['plan_hit_rate'])}</td></tr>"]
    for v in ("買い", "少額", "見送り"):
        x = (main["by_verdict"] or {}).get(v)
        if x:
            erows.append(f"<tr><td>{e(v)}</td><td>{x['races']}</td><td>{pct(x['honmei_place_hits'] / x['races'] if x['races'] else None)}</td>"
                         f"<td>—</td><td>{pct(x['plan_hits'] / x['races'] if x['races'] else None)}</td></tr>")
    etable = panel("評価テーブル", "本命馬と比較対象の成績を比較(A1・一括の予想。判定別の1番人気は未集計)", "",
                   "<div class='tablewrap'><table><tr><th>評価区分</th><th>対象数</th><th>本命馬の複勝率</th><th>1番人気の複勝率</th>"
                   f"<th>買い目Aの的中率</th></tr>{''.join(erows)}</table></div>")
    callout = ("<aside class='panel callout'><h3>回収率について</h3><p>回収率・的中率は、印の買い目の固定ルール(1点100円)と、"
               "買い目A の規則・判定ごとの内訳(2026-10-23〜)でだけ下に出す(参考)。"
               "期待値は算出の根拠を確認できないため出さない。</p><p>地方は「地方の集計」で参考として出す(中央と合計しない)。確認期間の判定は主指標(本命の複勝 − 1番人気の複勝)で行う。</p></aside>")
    blocks = []
    for kind, label in KINDS:
        trs, verdicts = [], ""
        for source, name in (("batch", "主指標(一括)"), ("pre_race", "副指標(発走前)"), ("auto", "参考(自動の発走前、判定には使わない)")):
            r = evaluate_predictions(conn, kind, CONFIRM_FROM, source=source)
            d = r["paired_diff_honmei_minus_favorite"]
            trs.append(f"<tr><td class='l'>{name}</td><td class='num'><b>{r['races_evaluated']}</b>({r['race_days']}日)</td>"
                       f"<td class='num'>{pct(r['honmei_place_rate'])}</td><td class='num'>{pct(r['favorite_place_rate'])}</td>"
                       f"<td class='num'>{'—' if d is None else f'{d * 100:+.1f}%'}</td><td>{ci(r['paired_diff_ci95'], None)}</td>"
                       f"<td>{ci(r['paired_diff_ci95_day_block(参考)'], r['race_days'])}</td><td class='num'>{pct(r['plan_hit_rate'])}</td>"
                       f"<td class='num'>{r['pending']}</td><td class='num'>{r['honmei_scratched_excluded']}</td></tr>")
            if source == "batch" and r["by_verdict"]:
                verdicts = "、".join(f"{e(v)} {x['races']}R(本命の複勝 {pct(x['honmei_place_hits'] / x['races'] if x['races'] else None)}・"
                                     f"買い目A {pct(x['plan_hits'] / x['races'] if x['races'] else None)})" for v, x in r["by_verdict"].items())
        ag = honmei_agreement(conn, kind, CONFIRM_FROM)
        ag_auto = honmei_agreement(conn, kind, CONFIRM_FROM, source="auto")
        blocks.append(f"<div class='body'><h3>{label}</h3></div><div class='tablewrap'><table class='wide'><tr><th></th><th>レース</th><th>本命の複勝率</th>"
                      "<th>1番人気の複勝率</th><th>差</th><th>95%区間</th><th>95%区間(開催日ブロック)</th><th>買い目Aの的中率</th><th>結果待ち</th>"
                      f"<th>本命取消で除外</th></tr>{''.join(trs)}</table></div><div class='body'>"
                      f"<p class='note'>判定ごとの内訳(一括): {verdicts or '—'}</p>"
                      f"<p class='note'>発走前と一括の両方があるレース: {ag['races_with_both']}R、本命が一致 {pct(ag['share'])}</p>"
                      f"<p class='note'>自動の発走前と一括の両方があるレース(参考): {ag_auto['races_with_both']}R、本命が一致 {pct(ag_auto['share'])}</p></div>")
    detail = panel("確認期間の途中経過(判定前)", f"進み具合 {min(weeks, CONFIRM_WEEKS)}/{CONFIRM_WEEKS}週目。判定は11月28日ごろ。"
                   "主指標 = 一括の予想の本命の複勝的中 − 1番人気の複勝的中", f"<span class='mock'>{min(weeks, CONFIRM_WEEKS)}/{CONFIRM_WEEKS}週目</span>",
                   "".join(blocks), " style='margin-top:14px'")
    nar_plans = [r["plan"] for r in (nar_roi or []) if r.get("plan")]
    # 検証寄りの表は「詳しい検証」に折りたたむ(中央・地方の切り替えは中にも効く)
    verify = ("<details class='more'><summary>詳しい検証(評価テーブル・判定ごとの的中率・確認期間の途中経過)</summary>"
              + f"<div data-area='jra'>{etable}</div>"
              + (grade_hit_panel(rows_all, nar_plans) if rows_all is not None else "")
              + (plan_calib_panel(rows_all, nar_plans) if rows_all is not None else "")
              + f"<div data-area='jra'>{detail}</div></details>")
    # キャッチフレーズの見出しはやめ、確認期間の進み具合だけ右上に(2026-10-26)
    wk = min(weeks, CONFIRM_WEEKS)
    body = (f"<div class='progline'><span class='mock'>確認期間 {wk}/{CONFIRM_WEEKS}週目"
            f"<div class='prog'><i style='width:{100 * wk / CONFIRM_WEEKS:.0f}%'></i></div></span></div>"
            + f"<div class='stats'>{tiles}</div>{callout}"
            # 集計は中央・地方の切り替え(phase106 6。スクリプトが無ければ全部出る)
            + "<div class='seg' role='group' aria-label='中央・地方' style='padding:18px 0 0'>"
              "<button class='filter active' data-area-tab='jra'>中央の集計</button><button class='filter' data-area-tab='nar'>地方の集計</button></div>"
            + (f"<div data-area='jra'>{roi_section(rows_all)}</div>" if rows_all is not None else "")
            + (f"<div data-area='nar'>{nar_roi_section(nar_roi)}</div>" if nar_roi is not None else "")
            + verify
            + (f"<details class='more' id='guide'><summary>見方(判定・印・買い目・集計の決まり)</summary>{guide_cards_html(rules)}</details>"
               if rules is not None else "")
            + AREA_JS + GUIDE_JS)
    if rows_all and any(r.get("main_v2") for r in rows_all):  # phase266: 数え方は変えない。画面の印との違いを 1 行
        body = f"<p class='note'>{e(MAIN_V2_NOTE)}</p>" + body
    return page("成績", body, fresh, active="results")


MAIN_V2_NOTE = "中央は 2026-11-14 から画面の印が予想2。このページの判定・買い目A・印の集計は、今まで通り予想1 の記録で数えている(画面の印とは別)。"


def guide_page(rules: dict, fresh) -> str:
    """旧「予想の見方」。中身は成績ページの下の「見方」に移した(古いリンクのための案内だけ)。"""
    body = (heading("HOW TO READ", "予想の見方", "見方は成績ページの下に移しました。")
            + "<p><a href='results.html#guide'>成績ページの「見方」へ →</a></p>")
    return page("予想の見方", body, fresh, active="results")


def bias_line(r: dict) -> str:
    """1つの場・芝ダの行。値は記録のまま(内・外、強、使ったレースの数、計算の時刻)。記録が無い状態はその旨を書く。"""
    tag = "<span class='tag'>中央</span>" if r["region"] == "jra" else "<span class='tag nar'>地方</span>"
    head = f"{tag}<b>{e(r['name'])} {e(r['surface'] or '')}</b>"
    when = f"<span class='note'>計算 {e((r['computed_at'] or '')[11:16])}</span>"
    if r["excluded"]:
        body = f"<span class='note'>対象外: {e(r['excluded'])}</span>"
    elif r["b_day"] is None:
        body = "<span class='note'>確定したレースがまだ無かった</span>"
    else:
        body = bias_badge(r["lean"], bool(r["strong"]), r["n_prior"])  # 文と値は札に(phase161)
    return f"<div class='alert'>{head}{body}{when}</div>"


def trends_page(fresh, nar_db: Path | None = None, nar_names: dict | None = None, extra_db: Path = EXTRA_DB) -> str:
    """トラックバイアス(phase74 9.1 Q4。前の「傾向分析」の枠の代わり)。当日の内外の偏りを場・芝ダごとに、記録のままで並べる。
    前後(前残り・差し)の偏りは定義・検証が無いので出さない。コース図は塗る根拠が無いので描かない。"""
    rows = bias_rows(extra_db, nar_db, nar_names)
    dates = sorted({r["date"] for r in rows}, reverse=True)[:BIAS_DAYS]
    blocks = []
    for d in dates:
        items = "".join(bias_line(r) for r in rows if r["date"] == d)
        blocks.append(panel(e(d), "場・芝ダごとの、その日の最後の記録", "", f"<div class='body' style='padding:4px 13px'>{items}</div>",
                            " style='margin-top:14px'"))
    if not blocks:
        blocks.append("<div class='card'>データなし(当日の偏りの記録がまだ無い)</div>")
    expl = ("<section class='info'><h3>見方</h3>"
            "<p>当日の内外の偏り = その日・その場・その芝ダで確定したレースで、3着内の馬が市場(オッズ)の見込みより内(外)の馬番に寄っていたか。"
            "内・外は出走馬の馬番の順位で分けた区分(実際に通った進路ではない)。「強」は過去の分布の上位 25% の大きさ。</p>"
            # 「前向きの判定は〜」「検証中〜」の断りは外した(11/14 ユーザー「成績は〜・検証中〜はいらない」)
            "<p>中央: 普段の差は過去(2021年〜前日)から作る。中央も地方も、予想の確率・判定・買い目には使っていない。</p>"
            "<p>前残り・差しなど前後の偏りは定義も検証も無いので出さない。レース詳細の「展開とバイアス」に、予想の隊列と内・中・外の帯の図を出す"
            "(帯は馬番の順の区分で、実際の進路ではない)。</p></section>")
    body = (heading("TRACK BIAS", "トラックバイアス", "当日の内外の偏り(参考)。レースごとの図はレース詳細の「展開とバイアス」に。") + "".join(blocks)
            + expl.replace("<section class='info'>", "<section class='info' style='margin-top:14px'>", 1))
    return page("トラックバイアス", body, fresh, active="trends")


STATUS_FILE = ROOT / "logs" / "live_launcher_status.json"


JOB_LABEL = {"jra_races": "中央のレース一覧の取得", "jra_morning": "中央の朝の予想", "jra_pre": "中央の発走前の予想",
             "jra_bias": "中央の内外の偏りの取得", "nar_predict": "地方の予想", "nar_pre": "地方の30分前の確かめ",
             "nar_bias": "地方の内外の偏りの取得", "weekend_batch": "週末の一括処理"}  # live_launcher の処理の名前


# 急ぎ(通知の critical: N2・N5・N7・N13)に当たる launcher の警告の頭。先頭に並べ、🔴・太字・赤い枠にする(phase280 E)
CRITICAL_WARN_HEADS = ("残っている lock: odds_capture.lock", "T3(odds_capture)が終了コード", "全体を止めている",
                       "影の記録が 0 件", "記録の書き込みに失敗したレース")
_WARN_TIME = re.compile(r"^\d{1,2}:\d{2}\s+")
_JRA_DAY_STOP = re.compile(r"^jra_\w+ をその日は止めた")
CRIT_BOX = "border:2px solid #ff5c5c;border-radius:8px;padding:6px 8px;margin:6px 0"


def critical_warning(w: str) -> bool:
    t = _WARN_TIME.sub("", str(w).strip())
    return t.startswith(CRITICAL_WARN_HEADS) or _JRA_DAY_STOP.match(t) is not None


def plain_warning(w: str) -> str:
    """live_launcher の警告の文の、処理の名前を日本語に置き換える(例: jra_races → 中央のレース一覧の取得)。"""
    for k, v in JOB_LABEL.items():
        w = re.sub(rf"\b{k}\b", v, w)
    return w


JV_UPDATE_DIR = ROOT / "logs" / "jvrace"  # phase200 の週次の更新の記録(update_YYYYMMDDHHMMSS.json)


def _jv_when(p: Path) -> str:
    s = p.stem.removeprefix("update_")
    return f"{s[4:6]}/{s[6:8]} {s[8:10]}:{s[10:12]}" if len(s) >= 12 else "時刻不明"


def jv_update_row(d: Path = JV_UPDATE_DIR) -> str:
    """JRA-VAN の週次の更新(phase200)の最後の結果を「自動の更新」の表の 1 行に(ユーザーの許可 11/03)。記録が無ければ出さない。"""
    recs = []
    for p in sorted(d.glob("update_*.json"), reverse=True)[:20]:
        try:
            recs.append((p, json.loads(p.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    if not recs:
        return ""
    last_ok = next((p for p, r in recs if r.get("ok")), None)
    p, r = recs[0]
    if r.get("ok"):
        upto = r.get("max_race_date") or ""
        par = r.get("parity")
        if par:
            n = (par["races"].get("only_jv", 0) + par["races"].get("only_nk", 0) + sum(par.get("entries_only") or [])
                 + (par.get("payouts_amount_diff") or 0) + sum(v["n"] - v["ok"] for v in (par.get("rare") or {}).values()))
            check = "netkeiba と一致" if n == 0 else f"netkeiba と {n} 件ずれ"
        else:
            check = "新しいレースなし" if not r.get("counts") else "取り込み済み"
        result = f"{upto[5:7]}/{upto[8:10]} のレースまで · {check}" if upto else check
    else:
        result = f"{_jv_when(p)} に失敗(次の回で同じ所から取り直す)"
    return (f"<tr><td>JRA-VAN の週次の更新</td><td>{e(_jv_when(last_ok) if last_ok else '—')}</td>"
            f"<td>{e(result)}</td></tr>")


def status_section(path: Path = STATUS_FILE, jv_dir: Path = JV_UPDATE_DIR) -> str:
    """自動の運用の状態(phase59 7章)。live_launcher が書く。無ければ何も出さない。"""
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    rows = "".join(f"<tr><td>{e(k)}</td><td>{e(v.get('last_ok') or '—')}</td><td>{e(v.get('last_result') or '')}</td></tr>"
                   for k, v in sorted((st.get("jobs") or {}).items()))
    rows += jv_update_row(jv_dir)
    warns = sorted(st.get("warnings") or [], key=lambda w: not critical_warning(w))  # 急ぎを先頭に(順は保つ)
    warn = "".join(f"<div class='warn' style='{CRIT_BOX}'>🔴 <b>{e(w)}</b></div>" if critical_warning(w)
                   else f"<div class='warn'>{e(w)}</div>" for w in warns)
    t = st.get("updated_at") or ""
    when = f"{t[5:7]}/{t[8:10]} {t[11:16]}" if len(t) >= 16 else "時刻不明"
    # 折りたたみ(phase63 2.3)。閉じたまま、警告は 1 件目を処理の日本語の名前で見出しに出す(2026-10-26。元の文は中に)
    if warns:
        more = f"(ほか {len(warns) - 1} 件)" if len(warns) > 1 else ""
        mark = "🔴" if critical_warning(warns[0]) else "⚠"
        title = f"<b class='warn'>{mark} {e(plain_warning(warns[0]))}{more}</b>"
    else:
        title = "<b>自動の更新</b> <span class='note'>警告なし</span>"
    return (f"<div class='card'><details><summary>{title}<div class='note'>{e(when)} 時点 · 詳しく</div></summary>{warn}"
            f"<div class='tablewrap' style='overflow-x:auto;max-width:100%'><table style='min-width:0'><tr><th>処理</th><th>最後の成功</th>"
            f"<th>最後の結果</th></tr>{rows}</table></div>"
            f"<div class='note'>{e(st.get('budgets') or '')}</div></details></div>")


def swap_in(new: Path, out: Path, tries: int = 3, sleep=time.sleep) -> bool:
    """site_new を site と入れ替える(書きかけのページを見せない、phase59 7章)。失敗したら前の版を残す。"""
    old = out.parent / f"site_old_{os.getpid()}"  # プロセスごとに分ける(同時の作り直しで消し合わない、2026-10-23)
    for i in range(tries):
        try:
            if old.exists():
                shutil.rmtree(old)
            if out.exists():
                out.rename(old)
            new.rename(out)
            shutil.rmtree(old, ignore_errors=True)
            return True
        except OSError:
            if not out.exists() and old.exists():
                old.rename(out)  # 前の版に戻す
            sleep(2 * (i + 1))
    return False


def main() -> int:
    viz = ROOT / "viz"
    # 自動起動の作り直しと手で走らせた作り直しが同時に動くと、同じ site_new を消し合って止まった(2026-10-22・23)。プロセスごとに分ける
    new = viz / f"site_new_{os.getpid()}"
    try:
        stats = build(ROOT / "keiba.db", new, viz, nar_db=ROOT / "keiba_nar.db", status_html=status_section(),
                      banei_db=site_banei.ODDS_DB if site_banei is not None else None)
        ok = swap_in(new, viz / "site")
    finally:
        if new.exists():
            shutil.rmtree(new, ignore_errors=True)  # 失敗・入れ替えできなかったときの書きかけを残さない
    print(json.dumps({**stats, "swapped": ok}, ensure_ascii=False), "→", viz / "site" / "index.html")
    return 0 if ok else 1


if __name__ == "__main__":
    # スクリプトとして走らせても、読み込まれた側の build_site(site_nar が import する物)で動かす。
    # 2 つの写しに分かれると PREV(前の版の場所・数)と BUILT が別になり、地方のページがリンクされない(phase216、11/05 の 1 回目で確認)
    import build_site as _mod

    raise SystemExit(_mod.main())
