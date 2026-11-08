"""個人用の予想サイト(静的)を viz/site/ に生成する(reports/phase20_site_design.md v3)。

- 個人用。公開しない(ブラウザでファイルを開いて見る)。サーバの起動・アップロードはしない。リンクはすべて相対。
- DB(keiba.db)は読み取り専用で開く。ネットワークにはアクセスしない。予想・モデル・判定の規則は変えない(表示だけ)。
- 表示する予想: 発走前の予想(select_predictions "pre_race")、なければ一括の予想("batch")。
- 成績・日別の的中数は、確認期間の判定と同じ規則(主指標 = 一括の予想)で数える。回収率・期待値は出さない。

使い方: python scripts/build_site.py  → viz/site/index.html をブラウザで開く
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import results_rules as rr  # noqa: E402
from keiba_ai.payouts import combination_key  # noqa: E402
from keiba_ai.plan_b import BET_TYPES as PLAN_B_TYPES  # noqa: E402
from keiba_ai.plan_b import FORM_LABELS  # noqa: E402
from keiba_ai.plan_b import FORMS as PLAN_B_FORMS  # noqa: E402
from keiba_ai.tracking import AUTO_FLAG, PRE_RACE_FLAGS, evaluate_predictions, honmei_agreement, select_predictions  # noqa: E402

CONFIRM_FROM = "2026-10-03"
CONFIRM_WEEKS = 8
KINDS = (("a1:general", "A1"), ("v2", "v2"))
TRACKS = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都",
          "09": "阪神", "10": "小倉"}
WAKU_COLORS = {1: ("#ffffff", "#222"), 2: ("#222222", "#fff"), 3: ("#e60012", "#fff"), 4: ("#0068b7", "#fff"),
               5: ("#f5d000", "#222"), 6: ("#009944", "#fff"), 7: ("#f39800", "#222"), 8: ("#e5609a", "#fff")}
MIN_HEAD_COUNT = 5  # recommend.MIN_HEAD_COUNT と同じ(理由の表示用)
_DATA = re.compile(r"const DATA = (\{.*?\});\s*\n", re.S)
JST = timezone(timedelta(hours=9))
e = html.escape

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
.picklist div{display:flex;gap:8px;align-items:center;font-size:12px;padding:4px 0}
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

SORT_JS = """<script>
document.querySelectorAll('table[data-sortable]').forEach(t=>{t.querySelectorAll('th[data-k]').forEach(th=>{th.classList.add('sort');
th.addEventListener('click',()=>{const k=+th.dataset.k,rows=[...t.querySelectorAll('tr')].slice(1);const asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';
const v=r=>{const c=r.children[k];const s=c?(c.dataset.v??c.textContent):'';const n=parseFloat(s);return isNaN(n)?s:n};
rows.sort((a,b)=>{const x=v(a),y=v(b);return (x>y?1:x<y?-1:0)*(asc?1:-1)});rows.forEach(r=>t.appendChild(r));});});});
document.querySelectorAll('[data-hlsort]').forEach(sb=>{const body=sb.closest('.panel').querySelector('.body');if(!body)return;
const rows=[...body.querySelectorAll(':scope>.hl-row')];rows.forEach((r,i)=>r.dataset.i=i);
const keys=[['予想の順',r=>+r.dataset.i],['馬番',r=>parseInt(r.querySelector('.hl-chip').textContent)||99]];
if(body.querySelector('.hl-fin'))keys.push(['着順',r=>parseInt((r.querySelector('.hl-fin')||{}).textContent)||99]);
keys.forEach(([t,f],j)=>{const b=document.createElement('button');b.className='filter'+(j?'':' active');b.textContent=t;
b.addEventListener('click',()=>{sb.querySelectorAll('.filter').forEach(x=>x.classList.toggle('active',x===b));const tail=body.querySelector(':scope>p');
rows.slice().sort((x,y)=>f(x)-f(y)||x.dataset.i-y.dataset.i).forEach(r=>body.insertBefore(r,tail))});sb.append(b)})});
// 札の説明(title)はスマホでは出ないので、押したら吹き出しで出す。もう一度どこかを押すと消える(2026-11-03 の点検)
(function(){var tip=null;document.addEventListener('click',function(ev){var t=ev.target.closest?ev.target.closest('.tag[title],.fin[title]'):null;
if(tip){tip.remove();tip=null}if(!t||t.closest('a,button,summary,select'))return;
tip=document.createElement('div');tip.className='tip';tip.textContent=t.getAttribute('title');document.body.appendChild(tip);
var r=t.getBoundingClientRect(),w=document.documentElement.clientWidth;tip.style.top=(window.scrollY+r.bottom+6)+'px';
tip.style.left=Math.max(8,Math.min(r.left,w-tip.offsetWidth-8))+window.scrollX+'px'})})();
</script>"""
HL_SORT = "<div class='sortbar' data-hlsort></div>"  # 全頭の一覧の並べ替え(予想の順・馬番・着順。ボタンは SORT_JS が作る)

# ヘッダーのタブとスマホの画面下の固定ナビ(800px 以下では上のタブの代わり)は同じ 5 つ(phase106 1・11)。レース詳細はホームの扱い
# 「中央」「地方」はその日の場ごとの一覧(日別のページの写し jra_today.html・nar_today.html。build の最後に作る)。
# 見方は成績ページの下に移した(guide.html は案内だけ)
# 成績と自分の馬券は自分用なので 1 つのタブ「自分用」にまとめ、空いた下のナビの枠にばんえい(phase229、ユーザー 11/07「おすすめで」)
# 11/07 ユーザー「次が真ん中にない」→ ばんえいは「地方」の中の切り替えへ。下のナビは 6 つで「次」を真ん中(左 3 と右 2 の幅の合計を同じに)
NAV_ITEMS = (("home", "予想ホーム", "index.html"), ("jra", "中央", "jra_today.html"), ("nar", "地方", "nar_today.html"),
             ("soon", "直前", "soon.html"), ("past", "過去予想", "archive.html"),
             ("mine", "自分用", "results.html"), ("phases", "記録", "phases.html"))
BOTTOM_NAV = (("home", "ホーム", "index.html"), ("jra", "中央", "jra_today.html"), ("nar", "地方", "nar_today.html"),
              ("soon", "直前", "soon.html"), ("past", "過去", "archive.html"), ("mine", "自分用", "results.html"))
MINE_PAGES = (("results", "成績", "results.html"), ("bets", "自分の馬券", "mybets.html"),
              ("hit", "的中率", "hit.html"), ("ev", "期待値", "ev.html"))  # 「自分用」の中の切り替え(的中率・期待値は phase234)
NAR_PAGES = (("nar", "地方", "nar_today.html"), ("banei", "ばんえい", "banei_today.html"))  # 「地方」の中の切り替え(phase229)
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
# phase161: 説明文は隠す(.ex とパネルの見出しの下の説明。戻すときはこの 1 行を消す)。偏りの札(内有利・外有利)
CSS += """
.ex{display:none!important}.ph>div>p{display:none}
.bb{display:inline-flex;align-items:center;gap:5px;padding:2px 9px 2px 6px;border-radius:999px;font-size:12px;font-weight:900;line-height:18px;vertical-align:middle;border:1px solid currentColor;white-space:nowrap}
.bb svg{flex:0 0 auto}.bb small{font-size:10px;font-weight:700;opacity:.75;margin-left:2px}.bb b{font-size:10px;margin-left:1px}
.bb.in{color:#5ec8ff;background:#5ec8ff1a}.bb.out{color:#ffb547;background:#ffb5471a}.bb.strong{box-shadow:0 0 0 1px currentColor inset}
.bb.in.strong{background:#5ec8ff40}.bb.out.strong{background:#ffb54740}.bb.none{color:var(--muted);border-color:#ffffff22;font-weight:700}
"""
# phase216 D2: CSS は 1 ファイル(build が書く)にして各ページは link で読む。生成の時刻は built.json から JS で入れる(ページの中身を
# 作り直しのたびに変えない)。前の版と同じ中身のページは書かずにハードリンクで指す(write_page)
CSS_FILE = f"style-{hashlib.sha256(CSS.encode('utf-8')).hexdigest()[:10]}.css"
BUILT_JS = ("<script>fetch('built.json',{cache:'no-store'}).then(function(r){return r.json()}).then(function(j){"
            "var b=document.getElementById('built');if(b&&j.label)b.textContent='生成 '+j.label}).catch(function(){})</script>")
PREV = {"dir": None, "linked": 0, "written": 0}  # 前の版(viz/site)の場所と、今回リンクした/書いた数


def bias_badge(side, strong: bool = False, n=None) -> str:
    """偏りの札(phase161、site_soon.bias_badge)。site_soon を読めなければ文字だけ。"""
    if site_soon is not None:
        return site_soon.bias_badge(side, strong, n)
    return e(f"{side}有利" if side in ("内", "外") else "偏り —")


NAV_CENTRAL = None  # 互換のため残す(page の nav 引数)
BUILT = {"label": ""}  # ヘッダーの右に出す生成の時刻(build で入れる。仕様 9章)
# netkeiba のレースのページ(UI 仕様 4.4)。keiba_ai.cli・keiba_ai.nar の定数の写し(cli を読み込むと重いため。同じことをテストで確かめる)
NETKEIBA_JRA = {"shutuba": "https://race.netkeiba.com/race/shutuba.html?race_id={race_id}",
                "result": "https://race.netkeiba.com/race/result.html?race_id={race_id}"}
NETKEIBA_NAR = {"shutuba": "https://nar.netkeiba.com/race/shutuba.html?race_id={race_id}",
                "result": "https://nar.netkeiba.com/race/result.html?race_id={race_id}"}
MARKS = ("◎", "○", "▲", "△", "☆")  # 3着内率の順の1〜5位(UI 仕様 5.4)


def page(title: str, body: str, freshness: str = "", nav: str | None = None, active: str = "home") -> str:
    """モックの枠(ヘッダーのロゴ・タブ)。freshness は使わない(ページ下の注記・取得時刻はユーザー指示で削除、phase34。
    モックにあるページ下の注記も同じ理由で置かない)。nav を渡すとヘッダーの下に1行のリンクを出す(地方のページ)。"""
    active = "jra" if active == "detail" else active  # 中央のレース詳細は「中央」の扱い
    for keys, group, items, tab in ((("results", "bets", "hit", "ev"), "自分用", MINE_PAGES, "mine"),  # 成績・自分の馬券・的中率・期待値はタブ「自分用」の中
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


def bottom_nav_item(key: str, label: str, href: str, active: bool) -> str:
    """スマホの下ナビの 1 列。「直前」は真ん中の丸いボタン(phase129 1b)。「あと n 分」は NEXT_JS が入れる(一覧のページだけ)。"""
    if key == "soon":
        return f"<a href='{href}' class='bn-next{' active' if active else ''}'><i>次<small id='bn-left'></small></i><b>{e(label)}</b></a>"
    return f"<a href='{href}'{' class=active' if active else ''}>{e(label)}</a>"


# 次に発走するレースまでの分(ホーム・日別・直前のページ。.feature/.soon の data-post と、一覧の .race の .rtime から)。
# 今日のレースだけ。無ければ空のまま
NEXT_JS = """<script>
(function(){var el=document.getElementById('bn-left');if(!el)return;var now=new Date();
var f=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',hour12:false,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
var t=f.format(now).replace(',',''),today=t.slice(0,10),hm=t.slice(11,16),best=null;
var mm=function(s){return +s.slice(0,2)*60+ +s.slice(3,5)};
var take=function(d,h){if(d!==today||!/^\\d\\d:\\d\\d$/.test(h)||h<hm)return;var m=mm(h)-mm(hm);if(best===null||m<best)best=m};
document.querySelectorAll('[data-post]').forEach(function(x){var p=x.dataset.post||'';if(p.length>=16)take(p.slice(0,10),p.slice(11,16))});
document.querySelectorAll('.race[data-date]').forEach(function(x){var r=x.querySelector('.rtime');if(r&&x.dataset.state==='結果待ち')take(x.dataset.date,r.textContent.trim())});
if(best!==null)el.textContent='あと'+best+'分'})();
</script>"""


def heading(eyebrow: str, title: str, sub: str = "", right: str = "") -> str:
    """モックの見出し(小さな見出し・大きな見出し・説明)。title・sub は HTML(呼ぶ側でエスケープ)。
    英字だけの飾りの見出し(RACE DETAIL など)は出さない。「RACE DETAIL · 地方(暫定版)」は「 · 」の後ろだけ出す(2026-10-26)。"""
    label = eyebrow.split(" · ", 1)[1] if " · " in eyebrow else ("" if eyebrow.isascii() else eyebrow)
    return (f"<div class='heading'><div>{f'<div class=eyebrow>{e(label)}</div>' if label else ''}<h1>{title}</h1>"
            + (f"<div class='muted'>{sub}</div>" if sub else "") + f"</div>{right}</div>")


def stat(label: str, value: str, small: str = "", tone: str = "") -> str:
    """数字のタイル。tone: ""(黄緑・主の値)、"plain"(比較用の値は白)、"neg"(悪い向きの値は赤)。2026-10-26"""
    cls = f" class='{tone}'" if tone else ""
    return f"<div class='stat'><label>{label}</label><strong{cls}>{value}</strong><small>{small}</small></div>"


def panel(title: str, sub: str = "", badge: str = "", body: str = "", attrs: str = "") -> str:
    """モックの panel(見出しの行 ph と中身)。"""
    return (f"<section class='panel'{attrs}><div class='ph'><div><h2>{title}</h2>" + (f"<p>{sub}</p>" if sub else "")
            + f"</div>{badge}</div>{body}</section>")


def pct(x, d=1):
    return "—" if x is None else f"{x * 100:.{d}f}%"


def nfkc(s):
    return unicodedata.normalize("NFKC", s or "")


def waku(frame) -> str:
    if not frame:
        return ""
    bg, fg = WAKU_COLORS.get(int(frame), ("#ccc", "#222"))
    return f"<span class='waku' style='background:{bg};color:{fg}' title='{int(frame)}枠'>{int(frame)}</span>"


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


def results(conn, rid: str) -> dict:
    ents = conn.execute("select horse_id, horse_name, horse_number, finish_position, win_odds, post_position from entries where race_id=?",
                        (rid,)).fetchall()
    pays = conn.execute("select bet_type, combination, payout_yen from payouts where race_id=?", (rid,)).fetchall()
    # scratched: 取消・除外 = 着順なし・単勝オッズなし(tracking.evaluate_predictions と同じ)。競走中止(着順なし・オッズあり)は含めない
    # frame: 同じ entries の行の枠(馬番と枠を同じ出どころから取る、phase63 重大1)
    by_name = {n: {"id": h, "num": num, "finish": fp, "odds": o, "name": n, "scratched": rr.is_scratched(fp, o), "frame": pp}
               for h, n, num, fp, o, pp in ents}
    by_id = {v["id"]: v for v in by_name.values() if v["id"]}
    by_num = {v["num"]: v for v in by_name.values() if v["num"]}
    runners = [v for v in by_name.values() if v["odds"]]
    fav = min(runners, key=lambda v: (v["odds"], v["num"] or 99)) if runners else None
    done = bool(pays) and any(v["finish"] for v in by_name.values())
    return {"done": done, "by_name": by_name, "by_id": by_id, "by_num": by_num, "pays": pays, "fav": fav,
            "pay_keys": {(b, c): y for b, c, y in pays}, "place": {c for b, c, y in pays if b == "複勝"}}


class X1Index:
    """危険な人気馬(phase34、定義は phase32 の x1_rows と同じ)の前走の芝・ダ。
    対象条件のレース(芝・ダート、新馬戦を除く、単勝オッズのある馬5頭以上)の、単勝オッズのある走だけを馬ごとに日付順で持つ。
    keiba.db と(あれば)keiba_hist.db を読み取り専用で読む。同じ日の走は前走にしない。"""

    def __init__(self, conns):
        races, runs = {}, {}
        for conn in conns:
            for rid, d, surf, conds, name in conn.execute("select race_id, date, surface, conditions, race_name from races"):
                if d and surf in ("芝", "ダート") and "新馬" not in nfkc(conds) and "新馬" not in nfkc(name):
                    races.setdefault(rid, (d, surf))
            for rid, hid, odds in conn.execute("select race_id, horse_id, win_odds from entries"):
                if rid in races and hid and odds and odds > 0:
                    runs.setdefault(rid, {})[hid] = None
        self.by_horse: dict[str, list[tuple[str, str]]] = {}
        for rid, hs in runs.items():
            if len(hs) < 5:
                continue
            d, surf = races[rid]
            for h in hs:
                self.by_horse.setdefault(h, []).append((d, surf))
        for v in self.by_horse.values():
            v.sort()

    def prev_surface(self, horse_id: str, date: str) -> str | None:
        prev = None
        for d, s in self.by_horse.get(horse_id, []):
            if d >= date:
                break
            prev = s
        return prev


def course_distance(course: str | None) -> int | None:
    """「芝1600m」などから距離(m)。読めなければ None。"""
    mm = re.search(r"(\d{3,4})m", course or "")
    return int(mm.group(1)) if mm else None


popularity = rr.popularity  # 同じオッズは同じ順位(phase32。results_rules、phase135)


def danger_horses(row, idx: X1Index | None) -> tuple[dict, str | None]:
    """{馬キー: (前走の芝ダ, 今回の芝ダ)} と人気の出どころ("pre" / "final")。判定できなければ ({}, None)。
    人気: 発走前の予想で odds_json あり → そのオッズ / 一括の予想 → 確定オッズ / 発走前で odds_json なし → 判定しない。"""
    out, source, _reason, _unknown = danger_check(row, idx)
    return out, source


def danger_check(row, idx: X1Index | None) -> tuple[dict, str | None, str | None, int]:
    """danger_horses の本体。判定できないときの理由(UI 仕様 8.1 の表示用)と、1〜5番人気で前走を確認できない馬の数も返す。
    判定の決まりは phase34 のまま(理由を返すだけ)。"""
    if idx is None:
        return {}, None, "前走の記録を読めない", 0
    if not row["a1"]:
        return {}, None, "A1 の予想がない", 0
    p, src = row["a1"]
    probs = json.loads(p["probs_json"])
    surf, cond_ok = row["surface"], row["eligible"]
    if surf not in ("芝", "ダート"):
        return {}, None, "芝・ダートの平地のレースではない", 0
    if not cond_ok:
        return {}, None, "新馬戦は対象外", 0
    if len(probs) < 5:
        return {}, None, "5頭未満", 0
    if src in ("pre", "auto"):  # 自動の発走前の予想も、その時点のオッズで判定する(確定オッズを使わない)
        odds = json.loads(p["odds_json"]) if p["odds_json"] else {}
        source = "pre"
    else:
        odds = {v["name"]: v["odds"] for v in row["res"]["by_name"].values() if v["odds"]}
        source = "final"
    if not odds:
        return {}, None, ("発走前のオッズがない" if source == "pre" else "確定オッズがない"), 0
    pop = popularity(odds)
    out, unknown = {}, 0
    for k, v in probs.items():
        r = pop.get(v["name"])
        if r is None or r > 5:
            continue
        prev = idx.prev_surface(k, row["date"])
        if prev is None:
            unknown += 1
        elif prev != surf:
            out[k] = (prev, surf)
    return out, source, None, unknown


DANGER_TITLE = "芝とダートを替わる1〜5番人気。オッズの見込みより3着内が約2ポイント少なかった。"  # phase228 で短くした


def honmei(probs: dict):
    k = max(probs, key=lambda k: (probs[k]["top3"] or probs[k]["top2"] or 0))
    return k, probs[k]


def finish_of(res: dict, key: str, name: str):
    return res["by_id"].get(key) or res["by_name"].get(name)


def horse_num(meta: dict, res: dict, key: str, name: str):
    v = finish_of(res, key, name)
    return (v or {}).get("num") or meta["horses"].get(name, {}).get("num")


def num_frame(meta: dict, res: dict, key: str, name: str) -> tuple:
    """(馬番, 枠)。両方を同じ出どころから取る: entries に馬がいれば entries の行、いなければ出馬表(DATA)の行(phase63 重大1)。
    枠は馬番から計算しない。分からなければ None。"""
    v = finish_of(res, key, name)
    if v and v.get("num"):
        return v["num"], v.get("frame")
    h = meta["horses"].get(name, {})
    return h.get("num"), h.get("frame")


def num_chip(num, frame) -> str:
    """馬番の箱。枠が分かれば枠色(色だけに頼らず title に「N枠」)、分からなければ数字だけ。"""
    if not num:
        return "?"
    if not frame:
        return f"<span class='waku nofr'>{int(num)}</span>"  # 枠が分からなくても同じ幅の箱(1桁・2桁で揃える、phase74)
    bg, fg = WAKU_COLORS.get(int(frame), ("#ccc", "#222"))
    return f"<span class='waku' style='background:{bg};color:{fg}' title='{int(frame)}枠'>{int(num)}</span>"


def fin_badge(finish) -> str:
    """着順の表示(2026-10-18)。色の箱にすると馬番の枠色の箱と紛れるので文字だけ。1〜3 着は太字。None は取消・除外・中止など。"""
    if finish is None:
        return "<span class='fin fx' title='取消・除外・中止など'>取消</span>"
    cls = "fin f3" if finish in (1, 2, 3) else "fin"
    return f"<span class='{cls}'>{finish}着</span>"


def hl_row(mark: str, num, frame, name_html: str, sub: str, val: str, val_label: str, ext: list, cls: str = "", fin: str = "",
           tags: str = "") -> str:
    """全馬の一覧の1行(phase74 3章 3。表をやめてスマホで2段)。1段目 印・馬番の箱・馬名・主な値、2段目 補足の値。
    name_html・ext・tags は呼ぶ側でエスケープ済みの HTML、sub・val_label は文字。fin(着順のバッジの HTML)を渡すと左端に出す(2026-10-18)。
    tags(札)は 1 段目と 2 段目の間の横幅いっぱいの行に出す(2026-11-03)。"""
    cls = (cls + " hasfin").strip() if fin else cls
    fin_html = f"<span class='hl-fin'>{fin}</span>" if fin else ""
    return (f"<div class='hl-row{' ' + cls if cls else ''}'>{fin_html}<b class='mark'>{e(mark)}</b><span class='hl-chip'>{num_chip(num, frame)}</span>"
            f"<div class='hl-name'>{name_html}{f'<small>{e(sub)}</small>' if sub else ''}</div>"
            f"<div class='hl-val'>{val}<small>{e(val_label)}</small></div>"
            + (f"<div class='hl-tags'>{tags}</div>" if tags.strip() else "")
            + f"<div class='hl-ext'>{''.join(f'<span>{x}</span>' for x in ext if x)}</div></div>")


def combo_html(items: list, sep: str = " - ") -> str:
    """組み合わせの表示(phase74)。items = [(馬番, 枠, 馬名)]。1頭の券種は馬番の箱と馬名、
    2頭以上は馬番の箱だけ(馬名の重複をなくす。馬名は出走馬の欄で見る)。"""
    if len(items) == 1:
        num, frame, name = items[0]
        return f"{num_chip(num, frame)} {e(name or '')}".strip()
    return f"<span class='combo'>{e(sep).join(num_chip(n, f) for n, f, _ in items)}</span>"


# --- 表示の部品 ---------------------------------------------------------------------------------


def verdict_tag(p) -> str:
    if p is None:
        return '<span class="tag skip">—</span>'
    v, g = p["verdict"] or "—", p["grade"] or ""
    cls = {"買い": "buy", "少額": "small"}.get(v, "skip") + grade_class(v, g)
    return f'<span class="tag {cls}">{e({"買い": "買い判定"}.get(v, v))}{e(" " + g) if g and v != "見送り" else ""}</span>'


def grade_class(verdict, grade) -> str:
    """買いの判定の S/A/B/C を緑の濃さの段で出すためのクラス(phase129 1a、表示だけ)。少額・見送りは付けない。"""
    return f" g-{grade}" if verdict == "買い" and grade in ("S", "A", "B", "C") else ""


def skip_reasons(p, meta: dict, rule) -> tuple[list[str], bool]:
    """見送りの理由(表示用)。記録の判定と合わなければ「確認できない」(サイト側で判定し直さない)。"""
    reasons = []
    cond = nfkc(meta.get("conditions"))
    if "2歳" in cond:
        reasons.append("2歳戦")
    if "新馬" in cond or "新馬" in nfkc(meta.get("name")):
        reasons.append("新馬戦")
    if meta.get("head_count") and meta["head_count"] < MIN_HEAD_COUNT:
        reasons.append(f"{meta['head_count']}頭立て")
    th = (rule or {}).get("skip_cutoff")
    if p["confidence"] is not None and th is not None and p["confidence"] < th:
        reasons.append("自信スコアが基準未満")
    consistent = bool(reasons) == (p["verdict"] == "見送り") or p["verdict"] == "少額"
    return reasons, consistent


def reason_text(p, meta, rule) -> str:
    if p is None:
        return ""
    th = (rule or {}).get("skip_cutoff")
    score = f"自信スコア {pct(p['confidence'])}(見送りの基準 {pct(th)})" if p["confidence"] is not None and th else ""
    reasons, ok = skip_reasons(p, meta, rule)
    if p["verdict"] == "見送り":
        why = "・".join(reasons) if ok else "理由はサイトでは確認できない"
        return f"見送りの理由: {why}" + (f" / {score}" if score else "")
    return score


def short_reason(p, meta, rule) -> str:
    if p is None or p["verdict"] != "見送り":
        return ""
    reasons, ok = skip_reasons(p, meta, rule)
    return ("・".join(r.replace("自信スコアが基準未満", "基準未満") for r in reasons)) if ok else "理由不明"


def src_mark(item) -> str:
    if item is None:
        return ""
    p, src = item
    if src == "batch":
        return "<span class='tag skip' title='結果の取り込み後に作った予想(レース前には見られなかった)'>一括</span>"
    if src == "auto":
        return "<span class='tag' title='自動で作った発走前の予想(朝の版・30分前の版。成績の判定には使わない)'>自動</span>"
    return "<span class='tag' title='発走前に作った予想'>発走前</span>"


def src_note(item) -> str:
    if item is None:
        return ""
    p, src = item
    if src == "batch":
        return "一括(レース後に作成)"
    t = p["predicted_at"] or ""
    label = f"{t[5:7]}/{t[8:10]} {t[11:16]}" if len(t) >= 16 else "時点不明"
    if src == "auto":
        return f"自動の発走前の予想 {label} 時点(発走の5分前より前に作成。最終確定版ではない)"
    return f"発走前 {label}" + ("(同じ日に作成のため発走前か確認できない)" if p["pre_race_flag"] == "same_day" else "")


def odds_time(p, race_date: str) -> str:
    as_of = p["odds_as_of"] or ""
    if len(as_of) < 16:
        return "時点不明"
    label = f"{as_of[5:7]}/{as_of[8:10]} {as_of[11:16]}"
    return label + ("(前日)" if race_date and as_of[:10] < race_date else "")


def bet_lines(p, probs, meta, res) -> list[dict]:
    """買い目A の各点: 表示用の文字列と、結果が出ていれば的中/外れ(evaluate_predictions と同じ combination_key で照合)。"""
    if not p or not p["plan_json"]:
        return []
    return [annotate_bet(b["type"], b["horses"], b["p"], probs, meta, res) for b in json.loads(p["plan_json"])["bets"]]


def annotate_bet(bet_type: str, horses, prob, probs, meta, res) -> dict:
    """1点の表示用の文字列(馬番と馬名)と、結果が出ていれば的中/外れ/払戻額/返還/照合できない。
    照合に使う馬番は entries からだけ取る(展開アニメーションの馬番では照合しない、phase62 1.1)。"""
    labels, chips, found, refund = [], [], [], False
    for h in horses:
        name = probs.get(h, {}).get("name", h)
        num, frame = num_frame(meta, res, h, name)
        labels.append(f"{num or '?'} {name}")
        chips.append((num, frame, name))  # 表示用(馬名は combo_html でエスケープする、phase63 中3)
        v = finish_of(res, h, name)
        found.append(v["num"] if v and v.get("num") else None)
        refund = refund or bool(v and v.get("scratched"))
    hit, yen, unknown, unmatched = None, None, False, False
    if res["done"]:
        if not all(found):
            unmatched = True  # entries に無い馬を含む → 外れと決めない
        elif refund:
            pass  # 取消・除外の馬を含む点は返還
        elif any(bt == bet_type for bt, _ in res["pay_keys"]):
            key = (bet_type, combination_key([int(n) for n in found], bet_type))
            hit, yen = key in res["pay_keys"], res["pay_keys"].get(key)
        else:
            unknown = True  # その券種の払戻が保存されていない(組数の不一致・返還など)→ 外れと決めない
    sep = " → " if bet_type in ("馬単", "3連単") else " - "
    return {"type": bet_type, "text": sep.join(labels), "html": combo_html(chips, sep), "p": prob, "hit": hit, "yen": yen, "unknown": unknown,
            "refund": bool(res["done"] and refund and all(found)), "unmatched": unmatched}


def plan_b_section(p, probs, meta, res) -> str:
    """買い目B(連系・参考、phase21)。要約表(券種×形の点数・的中確率)と、各点は折りたたみ。"""
    raw = p["plan_b_json"] if p is not None and "plan_b_json" in p.keys() else None
    if not raw:
        return "<div class='card'><b>買い目B(連系・参考)</b> <span class='note'>なし</span></div>"
    plan = json.loads(raw)
    forms = {(f["type"], f["form"]): f for f in plan["forms"]}
    head = "".join(f"<th>{e(FORM_LABELS[k])}</th>" for k in PLAN_B_FORMS)
    rows, details = [], []
    for bt in PLAN_B_TYPES:
        cells = []
        for form in PLAN_B_FORMS:
            f = forms.get((bt, form))
            if not f or not f["available"]:
                cells.append("<td class='note'>組めない</td>")
                continue
            lines = [annotate_bet(bt, b["horses"], b["p"], probs, meta, res) for b in f["bets"]]
            hits = [b for b in lines if b["hit"]]
            mark = ""
            if res["done"]:
                mark = (f" <span class='tag hit'>的中あり</span>" if hits else
                        " <span class='tag skip'>払戻を確認できない</span>" if any(b["unknown"] for b in lines) else
                        " <span class='tag miss'>外れ</span>")
            cells.append(f"<td>{len(lines)}点 <span class='note'>{pct(f['hit_probability'])}</span>{mark}</td>")
            body = ("<div class='tablewrap'><table style='min-width:0'><tr><th class='l'>組み合わせ</th><th>推定的中率</th><th>結果</th></tr>"
                    + "".join(f"<tr><td class='l'>{b['html']}</td><td>推定 {pct(b['p'])}</td><td>{hit_tag(b) or '—'}</td></tr>" for b in lines)
                    + "</table></div>")
            details.append(f"<details><summary>{e(bt)} {e(FORM_LABELS[form])}({len(lines)}点・的中確率 {pct(f['hit_probability'])})</summary>{body}</details>")
        rows.append(f"<tr><td>{e(bt)}</td>{''.join(cells)}</tr>")
    skip = p["verdict"] not in ("買い", "少額")
    return (f"<div class='card {'muted' if skip else ''}'><b>買い目B(連系・参考)</b>"
            f"<div class='scroll'><table><tr><th>券種</th>{head}</tr>{''.join(rows)}</table></div>{''.join(details)}</div>")


def hit_tag(b: dict) -> str:
    """的中なら払戻額(100円あたり、payouts の実データ)と倍率。倍率は10円単位の払戻を切り捨てで1桁に。"""
    if b.get("unmatched"):
        return "<span class='tag skip' title='買い目の馬が結果の表に無い'>照合できない</span>"
    if b.get("refund"):
        return "<span class='tag skip' title='取消・除外の馬を含む'>↺ 返還</span>"
    if b.get("unknown"):
        return "<span class='tag skip'>払戻を確認できない</span>"
    if b["hit"] is None:
        return ""
    if not b["hit"]:
        return "<span class='tag miss'>外れ</span>"
    y = b["yen"]
    if not y:
        return "<span class='tag hit'>的中</span>"
    return f"<span class='tag hit'>的中 {y:,}円({y // 100}.{y % 100 // 10}倍)</span>"


# --- ページ -------------------------------------------------------------------------------------


OUT_NAMES = ("site", "site_new")
JRA_LIVE_DIR = ROOT / "logs" / "jra_live"
LAUNCHER_DIR = ROOT / "logs" / "live_launcher"


def pre_race_history(conn, kind: str) -> dict[str, list]:
    """発走前の予想(select_predictions の pre_race・auto と同じ条件)を、レースごとに古い順で全部(phase62 1章 6.1)。
    最初 = 先頭、最終 = 末尾(= pick_shown が選ぶ予想)。記録は追記だけなので、最初の予想も残っている。"""
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM predictions WHERE model_kind=? AND pre_race_flag IN (?, ?, ?) "
                        "AND COALESCE(odds_status, '') != 'final' ORDER BY predicted_at, prediction_id",
                        (kind, *PRE_RACE_FLAGS, AUTO_FLAG)).fetchall()
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r["race_id"], []).append(r)
    return out


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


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


def _after(a: str | None, b: str | None) -> bool:
    """時刻 a が b 以後か(どちらか分からなければ False)。"""
    try:
        return datetime.fromisoformat(a) >= datetime.fromisoformat(b)
    except (TypeError, ValueError):
        return False


def is_recommended(row) -> bool:
    """おすすめ(UI 仕様 3.1): A1 の発走前の予想(手・自動)の判定が「買い」「少額」。一括の予想(レース後に作成)と、
    発走時刻より後に作った予想は入れない(phase62 1章)。"""
    item = row["a1"]
    return bool(item and item[1] in ("pre", "auto") and item[0]["verdict"] in ("買い", "少額") and not row.get("post_hoc"))


def write_ev_pages(out: Path, rows_all: list, today_rows: list, nar_ev: dict, odds_db: Path | None, now: datetime | None = None) -> None:
    """的中率(hit.html)・期待値(ev.html)。phase234、表示だけ。作れなければその旨のページを置く。
    期待値は 11/08 の決定 案 1: 過去の答え合わせ(戻りの帯ごとの過去の実際)を並べ、発走済みのレースは出さない。"""
    try:
        cfg = site_ev.load_config()
        jra_recs, jra_n = site_ev.jra_records(rows_all)
        tables = site_ev.hit_tables(jra_recs + list(nar_ev.get("records") or []), cfg)
        write_page(out, "hit.html", site_ev.hit_page(page, tables, cfg, {"jra": jra_n, "nar": nar_ev.get("n", 0)}))
        factors = site_ev.calib_factors(tables, cfg)
        t10 = site_ev.odds_reader(odds_db)  # 中央の 10 分前の JRA 公式(単勝・複勝の下限)
        past = site_ev.past_table(site_ev.jra_past(rows_all, t10, cfg) + list(nar_ev.get("past") or []), factors, cfg)
        races = site_ev.upcoming(site_ev.jra_today(today_rows, t10, cfg) + list(nar_ev.get("today") or []), now)
        write_page(out, "ev.html", site_ev.ev_page(page, races, factors, cfg, past))
    except Exception as exc:  # noqa: BLE001
        for name, title, key in (("hit.html", "的中率", "hit"), ("ev.html", "期待値", "ev")):
            (out / name).write_text(page(title, f"<div class='card warn'>作れませんでした: {e(f'{type(exc).__name__}: {exc}')}</div>", active=key),
                                    encoding="utf-8")


def pick_shown(pre, auto, bat):
    """表示する予想(phase59 7章): 発走前のもの(手 pre・自動 auto、確定オッズを除く)のうち predicted_at が最新、なければ一括。"""
    cands = [(p["predicted_at"], src, p) for p, src in ((pre, "pre"), (auto, "auto")) if p is not None]
    if cands:
        _t, src, p = max(cands, key=lambda x: x[0])
        return p, src
    return bat, "batch"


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
        row["state"] = jra_state(row, today)
        row["stats"] = stats_records(row, today)
        row["signals"] = central_signals(row, gidx)  # 印の重なり(試験、phase105)。表示と記録だけ
        row["fade"] = central_fade(row, gidx)  # 消し候補(表示だけ、phase117)
        row["unwon"] = central_unwon(row)  # 来にくい人気薄(未勝利戦の 8 番人気以下。表示と発走前の記録だけ、phase233)
        row["handicap_up"] = central_handicap(row)  # ハンデを重くされた人気馬(ハンデ戦の 1〜3 番人気。表示と発走前の記録だけ、phase238)
        row["hour_move"] = central_hour_move(row)  # 1 時間で急に売れた馬(当日の 0B41 の記録を読むだけ。表示だけ、phase246)
        row["slope_fast"] = central_slope_fast(row)  # 坂路で11秒台(7 日前〜前日の坂路のラスト1F が 12 秒未満。表示と発走前の記録だけ、phase248)
        row["train_kind"] = central_train_kind(row)  # 調教が坂路だけ・ウッドだけ(芝 1500〜2200 の 1〜3 番人気。表示と発走前の記録だけ、phase252)
        row["plan"] = plan_records(row, today)  # 判定ごとの的中率(2026-10-23)
        rows_all.append(row)
    central_hana(conn, rows_all, today)  # ハナの見込み(phase137、表示だけ)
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
    # トラックバイアスのページ(trends_page)は作らない(phase106 11、ユーザーの決定 2026-10-25)。レースごとの図はレース詳細に残す
    write_today_pages(out, [d for d in by_date if d != "日付不明"], sorted({c["date"] for c in nar_cards}), today,
                      nar_error=nar_stats.get("error"), fresh=fresh)
    return {"races": len(rows_all), "pages": len(list(out.glob("*.html"))), "days": len(by_date), "nar": nar_stats, "banei": banei_stats,
            "linked": PREV["linked"], "written": PREV["written"]}  # 前の版と同じでリンクした数・書いた数(phase216)


# 先頭が成績の回収率の選択の既定(2026-11-04 ユーザー「そうだね」で発走前に。夜間の総点検 3 章 6)
STATS_SOURCES = {"shown": "表示した予想(発走前・手動と自動の新しい方)",
                 "batch": "一括の予想(レース後に作成。発走前には見られなかった)"}


GRADE_ORDER = ("S", "A", "B", "C", "D")  # D = 見送り


def today_day(dates, today: str) -> str | None:
    """ナビの「中央」「地方」で開く日: 今日に予想があれば今日、無ければ次の開催日、それも無ければ最後の開催日。"""
    ds = sorted(dates)
    return today if today in ds else next((d for d in ds if d > today), ds[-1] if ds else None)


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


def plan_status(bets: list[dict], done: bool, pending: bool) -> str:
    """買い目A の 1 レースの結果(phase80 1.1 の定義): hit / miss / refund(全点返還)/ unknown(払戻・照合できない)/ pending / no_result / no_bets。"""
    if not done:
        return "pending" if pending else "no_result"
    if not bets:
        return "no_bets"
    if any(b.get("hit") for b in bets):
        return "hit"
    if all(b.get("refund") for b in bets):
        return "refund"
    if any(b.get("unknown") or b.get("unmatched") for b in bets):
        return "unknown"
    return "miss"


def grade_key(verdict: str | None, grade: str | None) -> str:
    """表の行: 見送りは D、それ以外は信頼度(S〜C)。不明は「不明」。"""
    if verdict == "見送り":
        return "D"
    return grade if grade in GRADE_ORDER else "不明"


def plan_records(row, today: str) -> dict:
    """判定ごとの買い目A の的中率(2026-10-23 ユーザーの依頼、phase80 1.1)の 1 レース分。一括と表示した予想(発走前)。"""
    res = row["res"]
    pending = row["date"] != "日付不明" and row["date"] >= today
    out = {}
    cands = {"batch": row["batch_a1"],
             "shown": row["a1"][0] if row["a1"] and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc") else None}
    for src, p in cands.items():
        probs = json.loads(p["probs_json"]) if p is not None and p["probs_json"] else {}
        if not probs:
            continue
        bets = bet_lines(p, probs, row["meta"], res) if res["done"] else []
        try:
            plan = json.loads(p["plan_json"]) if p["plan_json"] else {}
        except (ValueError, TypeError):
            plan = {}
        out[src] = {"date": row["date"], "grade": grade_key(p["verdict"], p["grade"]), "verdict": p["verdict"],
                    "status": plan_status(bets, res["done"], pending), "rule": plan.get("rule"), "hit_p": plan.get("hit_probability"),
                    "points": len(plan.get("bets") or []), "yen": sum((b.get("yen") or 0) for b in bets if b.get("hit"))}
    return out


RULE_LABEL = {"exacta": "馬単・馬連(着順が読みやすい)", "quinella": "馬連・ワイド(2頭が抜けている)", "place_wide": "複勝・ワイド(軸が安定)",
              "trio": "3連複(軸1頭+相手)", "default": "ワイド(既定)"}


def calib_table(recs: list[dict], key: str, order: list[str], label=lambda k: k) -> str:
    """見込み(買い目A の的中確率の平均)と実際の的中率、回収率(参考)。判定できたレース(的中・不的中)だけ。"""
    acc: dict = {}
    for r in recs:
        if r["status"] not in ("hit", "miss") or r.get("hit_p") is None:
            continue
        a = acc.setdefault(r.get(key) or "不明", [0, 0, 0.0, 0, 0])  # 件数・的中・見込みの和・点数・払戻
        a[0] += 1
        a[1] += r["status"] == "hit"
        a[2] += r["hit_p"]
        a[3] += r.get("points") or 0
        a[4] += r.get("yen") or 0
    trs = []
    for k in [k for k in order if k in acc] + sorted(k for k in acc if k not in order):
        n, h, sp, pts, yen = acc[k]
        trs.append(f"<tr><td class='l'>{e(label(k))}</td><td class='num'>{n}</td><td class='num'>{pct(sp / n)}</td>"
                   f"<td class='num'><b>{pct(h / n)}</b></td><td class='num'>{(h / n - sp / n) * 100:+.1f}pt</td>"
                   f"<td class='num'>{pct(yen / (pts * 100)) if pts else '—'}</td></tr>")
    if not trs:
        return "<p class='note'>まだ結果の出たレースがありません。</p>"
    return ("<div class='tablewrap'><table><tr><th></th><th>レース</th><th>見込み</th><th>実際</th><th>差</th><th>回収率(参考)</th></tr>"
            + "".join(trs) + "</table></div>")


AREA_JS = """<script>
(function(){var bs=document.querySelectorAll('.filter[data-area-tab]');if(!bs.length)return;
function show(a){bs.forEach(function(b){b.classList.toggle('active',b.dataset.areaTab===a)});
document.querySelectorAll('[data-area]').forEach(function(x){x.hidden=x.dataset.area!==a})}
bs.forEach(function(b){b.addEventListener('click',function(){show(b.dataset.areaTab)})});show('jra')})();
</script>"""


def area_block(name: str, inner: str) -> str:
    """成績ページの中央・地方の切り替え(phase106 6)の単位。中央の「表示した予想(発走前)」は折りたたむ(主は一括)。"""
    area = "nar" if name.startswith("地方") else "jra"
    if "発走前" in name:
        inner = f"<details class='more' style='margin:0 13px'><summary>{e(name)}</summary>{inner}</details>"
    return f"<div data-area='{area}'>{inner}</div>"


def plan_calib_panel(rows_all: list, nar_plans: list) -> str:
    """買い目A の見込みと実際(規則ごと・判定ごと)。2026-10-23 ユーザーの依頼(活かすアイデア 1・2)。"""
    blocks = []
    sets = (("中央・一括の予想(主)", [r["plan"]["batch"] for r in rows_all if "batch" in (r.get("plan") or {})]),
            ("中央・表示した予想(発走前)", [r["plan"]["shown"] for r in rows_all if "shown" in (r.get("plan") or {})]),
            ("地方・表示している判定(暫定版)", nar_plans))
    for name, recs in sets:
        blocks.append(area_block(name, f"<div class='body'><h3>{e(name)}</h3><p class='note'>規則ごと</p></div>"
                                 + calib_table(recs, "rule", list(RULE_LABEL), lambda k: RULE_LABEL.get(k, k))
                                 + "<div class='body'><p class='note'>判定ごと</p></div>"
                                 + calib_table(recs, "grade", list(GRADE_ORDER), lambda k: "見送り(D)" if k == "D" else k)))
    return panel("買い目Aの見込みと実際", "見込み = 予想のときの買い目A のどれかが当たる確率(モデルの値)の平均。実際 = 的中率。差が負なら見込みが楽観的。"
                 "回収率(参考) = 払戻 ÷ 買い目A を 1 点 100 円で買ったときの額(確定の払戻)。件数が少ないうちは値がぶれる。規則・基準の変更には使わない", "",
                 "".join(blocks), " style='margin-top:14px'")


def grade_hit_table(recs: list[dict]) -> str:
    """信頼度ごとの 的中 / 判定できたレース(的中 + 不的中)。返還・照合できない・結果待ちは外して数を添える。"""
    acc = {g: {"hit": 0, "miss": 0, "other": 0} for g in GRADE_ORDER}
    for r in recs:
        a = acc.setdefault(r["grade"], {"hit": 0, "miss": 0, "other": 0})
        if r["status"] in ("hit", "miss"):
            a[r["status"]] += 1
        elif r["status"] in ("refund", "unknown", "no_result", "no_bets"):
            a["other"] += 1
    trs = []
    for g, a in acc.items():
        n = a["hit"] + a["miss"]
        if not n and not a["other"]:
            continue
        label = "見送り(D)" if g == "D" else g
        trs.append(f"<tr><td class='l'>{e(label)}</td><td class='num'>{n}</td><td class='num'>{a['hit']}</td>"
                   f"<td class='num'><b>{pct(a['hit'] / n) if n else '—'}</b></td><td class='num'>{a['other']}</td></tr>")
    if not trs:
        return "<p class='note'>まだ結果の出たレースがありません。</p>"
    return ("<div class='tablewrap'><table><tr><th>判定</th><th>レース</th><th>的中</th><th>的中率</th><th>除外</th></tr>"
            + "".join(trs) + "</table></div>")


def grade_hit_panel(rows_all: list, nar_plans: list) -> str:
    """成績ページの「判定ごとの買い目Aの的中率」(中央 = A1 の一括・表示した予想、地方 = 表示している判定)。"""
    blocks = []
    for src, name in (("batch", "中央・一括の予想(主)"), ("shown", "中央・表示した予想(発走前)")):
        recs = [r["plan"][src] for r in rows_all if src in (r.get("plan") or {})]
        blocks.append(area_block(name, f"<div class='body'><h3>{e(name)}</h3></div>{grade_hit_table(recs)}"))
    name = "地方・表示している判定(暫定版)"
    blocks.append(area_block(name, f"<div class='body'><h3>{e(name)}</h3></div>{grade_hit_table(nar_plans)}"))
    return panel("判定ごとの買い目Aの的中率", "当たり = 買い目A のどれか 1 点が的中。除外 = 全点返還・払戻を照合できない・結果の取り込みなし(分母に入れない)。"
                 "見送り(D)は買わなかったレースの参考の買い目。件数が少ないうちは値がぶれる", "",
                 "".join(blocks), " style='margin-top:14px'")


def stats_records(row, today: str) -> dict:
    """5.4 の印の買い目の判定(site_stats)を、一括の予想と表示した予想(発走前)のそれぞれで。phase62 2章。
    表示した予想は、発走前のもの(手・自動)で発走時刻より後に作っていないものだけ。"""
    import site_stats

    res = row["res"]
    pending = row["date"] != "日付不明" and row["date"] >= today
    out = {}
    cands = {"batch": row["batch_a1"],
             "shown": row["a1"][0] if row["a1"] and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc") else None}
    for src, p in cands.items():
        probs = json.loads(p["probs_json"]) if p is not None else {}
        if not probs:
            continue

        def lookup(k, probs=probs):
            v = finish_of(res, k, probs.get(k, {}).get("name"))
            return {"num": v["num"], "scratched": v["scratched"]} if v else None
        out[src] = {"rid": row["rid"], "date": row["date"], "track": row["track"], "verdict": p["verdict"] or "不明",
                    "types": site_stats.race_record(probs, lookup, res["done"], pending, res["pay_keys"])}
    return out


def _st(key: str, label: str, cls: str = "", note: str = "") -> dict:
    return {"key": key, "label": label, "cls": cls, "note": note}


def state_tag(st: dict, with_note: bool = True) -> str:
    note = f" <span class='note'>{e(st['note'])}</span>" if st.get("note") and with_note else ""
    return f"<span class='st {st['cls']}'>{e(st['label'])}</span>{note}"


def jra_state(row, today: str) -> dict:
    """結果状態(UI 仕様 6.3、phase62 1.1)。上から順に最初に当たったもの。的中・不的中は本線の買い目(買い目A)で決める。"""
    if row["date"] == "日付不明":
        return _st("日付不明", "? 日付不明", "st-warn")
    res = row["res"]
    if not res["done"]:
        if row["date"] >= today:
            return _st("結果待ち", "… 結果待ち", "st-wait")
        return _st("結果未取得", "? 結果未取得", "st-warn")
    item = row["a1"]
    probs = json.loads(item[0]["probs_json"]) if item else {}
    if not probs:
        return _st("結果あり", "■ 結果あり", "", "A1 の予想なし")
    p = item[0]
    k, h = honmei(probs)
    v = finish_of(res, k, h["name"])
    if v is None:
        hon = "◎を結果の表で照合できない"
    elif v["scratched"]:
        hon = "◎取消・除外"
    else:
        hon = f"◎{v['finish']}着" if v["finish"] else "◎着順なし"
    if p["verdict"] == "見送り":
        return _st("見送り", "− 見送り", "st-miss", hon)
    bets = bet_lines(p, probs, row["meta"], res)
    if not bets:
        return _st("結果あり", "■ 結果あり", "", hon + "・買い目A なし")
    if any(b["hit"] for b in bets):
        return _st("的中", "✓ 買い目A 的中", "st-hit", hon)
    if v is not None and v["scratched"]:
        return _st("取消", "⊘ ◎取消", "st-warn", "◎が取消・除外")
    if all(b["refund"] for b in bets):
        return _st("返還", "↺ 返還", "st-miss", hon)
    if any(b["unknown"] or b["unmatched"] for b in bets):
        return _st("結果未取得", "? 払戻を確認できない", "st-warn", hon)
    return _st("不的中", "✗ 買い目A 不的中", "st-miss", hon + ("・一部返還" if any(b["refund"] for b in bets) else ""))


def honmei_result(row) -> str:
    res, item = row["res"], row["a1"]
    if not res["done"] or item is None:
        return '<span class="note">結果待ち</span>'
    k, h = honmei(json.loads(item[0]["probs_json"]))
    v = finish_of(res, k, h["name"])
    if v is None or v["finish"] is None:
        return '<span class="tag miss">取消など</span>'
    return f'<span class="tag {"hit" if str(v["num"]) in res["place"] else "miss"}">◎{v["finish"]}着</span>'


def day_page(date: str, rows: list, rules, fresh) -> str:
    body = [heading("RACE DAY", f"{e(date)} の予想", "本命の予想は予想1 = A1(予想2 = v2 は比較用。レース詳細で切り替え)。判定は記録された値をそのまま表示(<a href='results.html#guide'>見方</a>)。")]
    # この日の買い・少額のまとめ
    buys = [r for r in rows if r["a1"] and r["a1"][0]["verdict"] in ("買い", "少額")]
    if buys:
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
    for tcode in sorted({r["tcode"] for r in rows}):
        cards = []
        for r in (x for x in rows if x["tcode"] == tcode):
            m = r["meta"]
            a1p = r["a1"][0] if r["a1"] else None
            v2h = honmei(json.loads(r["v2"][0]["probs_json"]))[1]["name"] if r["v2"] else None
            # 2026-10-18: 「本命が違う」のタグと、カードの結果の行と重なる ◎の着順(honmei_result)は出さない
            extra = [f"<span class='note'>{e(short_reason(a1p, m, rules.get('A1')))}</span>" if a1p else "",
                     f"<span class='note'>予想2(v2)の本命 {e(v2h or '—')}</span>"]
            cards.append(race_row(r, "", extra))  # 表をやめてカード(phase74 3章 2)
        body.append(f"<h2>{e(TRACKS.get(tcode, tcode))}</h2><div class='card' style='padding:0 12px'><div class='races' style='padding:0'>"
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
        body.append(f"<p class='note'>この日の複勝の的中(一括の予想、全{n}レース): 本命 {h}/{n}、1番人気 {f}/{n}</p>")
    return page(f"{date} の予想", "".join(body), fresh, active="jra")


def netkeiba_link(rid: str, done: bool, nar: bool = False) -> str:
    """netkeiba のレースのページへのリンク(UI 仕様 4.4)。結果の前は出馬表、後は結果のページ。レースのページだけに置く。"""
    urls = NETKEIBA_NAR if nar else NETKEIBA_JRA
    url, label = (urls["result"], "netkeiba の結果") if done else (urls["shutuba"], "netkeiba の出馬表")
    return (f"<a href='{e(url.format(race_id=rid))}' target='_blank' rel='noopener noreferrer' referrerpolicy='no-referrer'>"
            f"{label} ↗</a>")


def race_nav(prev_r, next_r, day_href: str, day_label: str, prefix: str = "race_") -> str:
    """前後のレース(同じ日・同じ場で、予想のページがあるレースだけ)。端では「最初」「最後」。
    ページの先頭に単独の行で置き、真ん中の「一覧」が画面の中央に来る(左右は同じ幅、phase74)。"""
    left = f"<a href='{prefix}{prev_r['rid']}.html'>← {prev_r['r']}R</a>" if prev_r else "<span class='off'>最初</span>"
    right = f"<a href='{prefix}{next_r['rid']}.html'>{next_r['r']}R →</a>" if next_r else "<span class='off'>最後</span>"
    md = f"{day_label[5:7]}/{day_label[8:10]}" if len(day_label) >= 10 else day_label
    return f"<nav class='rnav' aria-label='前後のレース'>{left}<a href='{day_href}'>{e(md)} 一覧</a>{right}</nav>"


def hm_label(t: str | None) -> str:
    return f"{t[5:7]}/{t[8:10]} {t[11:16]}" if t and len(t) >= 16 else "時点不明"


def ordered_probs(probs: dict) -> list:
    """全馬の表・印の並び(3着内率の高い順。今までと同じ)。"""
    return sorted(probs.items(), key=lambda kv: -(kv[1]["top3"] or 0))


def tie_flags(order: list) -> list[bool]:
    """隣の順位と 3着内率が同じ値か(印に「同率」と出す。並びは決め直さない)。"""
    vals = [v.get("top3") for _, v in order]
    return [vals[i] is not None and ((i > 0 and vals[i - 1] == vals[i]) or (i + 1 < len(vals) and vals[i + 1] == vals[i]))
            for i in range(len(vals))]


def signal_tag(p) -> str:
    """判定(モックの signal。色だけでなく文字で出す)。判定の値は記録のまま(買い・少額・見送り)。"""
    if p is None:
        return "<span class='signal skip'>判定なし</span>"
    v, g = p["verdict"] or "—", p["grade"] or ""
    cls = {"買い": "buy", "少額": "watch"}.get(v, "skip") + grade_class(v, g)
    return f"<span class='signal {cls}'>{e({'買い': '買い判定'}.get(v, v))}{e(' ' + g) if g and v != '見送り' else ''}</span>"


def num_box(frame, num) -> str:
    """モックの馬番の箱。背景は枠色(UI 仕様 4.3)、数字は馬番。枠は title にも書く。"""
    bg, fg = WAKU_COLORS.get(int(frame), ("#f0f0e9", "#222")) if frame else ("#f0f0e9", "#222")
    title = f" title='{int(frame)}枠'" if frame else ""
    return f"<span class='num w' style='background:{bg};color:{fg}'{title}>{e(str(num or '?'))}</span>"


def _who(hm: dict) -> str:
    kg = hm.get("weight")
    return " · ".join(x for x in (hm.get("jockey"), hm.get("sex_age"), f"{kg:.1f}kg" if kg else None) if x)


def pick_card(row, p1: dict, adj_keys: set, extra: str = "") -> str:
    """MODEL PICK(モックの左の大きなカード): ◎(3着内率が最大の馬)と ○▲△☆(UI 仕様 4.1 の1番目)。
    extra は ○▲△☆ の下に足す HTML(分析マークが該当なしのときの1行。2026-10-26)。"""
    m, res = row["meta"], row["res"]
    eyebrow = "<div class='eyebrow'>MODEL PICK · 本命・注目馬</div>"
    if not p1:
        return f"<section class='info'>{eyebrow}<p>A1 の予想なし</p>{extra}</section>"
    order = ordered_probs(p1)
    ties = tie_flags(order)
    danger = row.get("danger") or {}

    def tags(k):
        return ((" <span class='tag warn'>⚠ 危険な人気馬(参考)</span>" if k in danger else "")
                + (" <span class='tag blue'>騎手補正(参考)</span>" if k in adj_keys else ""))
    k, v = order[0]
    hm = m["horses"].get(v["name"], {})
    num, frame = num_frame(m, res, k, v["name"])
    rest ="".join(f"<div><b class='mark'>{MARKS[i]}</b>{num_chip(*num_frame(m, res, kk, x['name']))} {e(x['name'])} "
                   f"<span class='note'>3着内率 {pct(x.get('top3'))}{'(同率)' if ties[i] else ''}</span>{tags(kk)}</div>"
                   for i, (kk, x) in enumerate(order[1:len(MARKS)], start=1))
    # pk-main(◎とタイル)と pk-side(○▲△☆)に分ける。右のカードが無いときは横に並べる(.hero.solo、2026-10-26)
    return (f"<section class='info mpick'><div class='pk-main'>{eyebrow}<h2><b class='mark'>◎</b> {num_chip(num, frame)} {e(v['name'])}</h2>"
            f"<p>{e(_who(hm))}{tags(k)}</p>"
            f"<div class='stats'>"
            + stat("推定勝率", pct(v.get("win")), "モデルの推定")
            + stat("推定3着内率", pct(v.get("top3")), "3着内率が最大" + ("(同率あり)" if ties[0] else ""))
            + f"</div></div><div class='pk-side'><div class='picklist'>{rest}</div>{extra}</div></section>")


def reference_empty(row, adj) -> str | None:
    """分析マークがすべて該当なしなら、MODEL PICK のカードに入れる1行(右のカードを出さない。2026-10-26)。そうでなければ None。"""
    trial = row.get("trial")
    if (row.get("danger") or row.get("danger_reason") or row.get("danger_unknown") or row["a1"] is None
            or (adj and (adj.get("applied") or adj.get("skipped"))) or (trial and (trial.get("reason") or trial.get("hits")))):
        return None
    return ("<p class='ref-line'><span class='eyebrow ref'>REFERENCE ONLY · 分析マーク</span> <b>該当なし</b> "
            "<span class='note'>(危険な人気馬・騎手補正" + ("・騎手の傾向" if trial else "") + ")</span></p>")


def reference_card(row, p1: dict, adj) -> str:
    """REFERENCE ONLY(モックの右のカード)= 分析マーク(UI 仕様 4.1 の2番目・8.1): 危険な人気馬・騎手補正。
    無ければ「該当なし」、判定の条件に当たらなければ「判定できない」。"""
    m, res = row["meta"], row["res"]
    danger = row.get("danger") or {}
    if danger:
        items = "、".join(f"{horse_num(m, res, k, p1[k]['name']) or '?'}番 {e(p1[k]['name'])}(前走 {e(a)}→{e(b)})"
                         for k, (a, b) in danger.items() if k in p1)
        fin = "・確定オッズの人気" if row.get("danger_src") == "final" else ""
        dline = f"<p class='warn' title='{e(DANGER_TITLE)}'>危険な人気馬(参考・買い目/判定には使っていない{fin}): {items}</p>"
    elif row.get("danger_reason"):
        dline = f"<p>判定できない({e(row['danger_reason'])})</p>"
    else:
        n = row.get("danger_unknown") or 0
        dline = "<p><b>該当なし</b>" + (f" (1〜5番人気のうち {n}頭は前走を確認できない)" if n else "") + "</p>"
    if row["a1"] is None:
        jline = "<p>A1 の予想なし</p>"
    elif adj and adj.get("applied"):
        jline = jockey_adj_section(adj, p1)
    elif adj and adj.get("skipped"):
        jline = "<p>判定できない(人気を確認できない)</p>"
    else:
        jline = "<p><b>該当なし</b>(または計算できず)</p>"
    tline = trial_section(row.get("trial"), p1)  # 騎手の傾向(探索・参考、phase78 8.8)
    line = reference_empty(row, adj)
    if line:  # すべて該当なしなら 1 行に縮める(phase106 4)。race_page では MODEL PICK のカードの中に入れる
        return f"<section class='info'>{line}</section>"
    return (f"<section class='info'><div class='eyebrow ref'>REFERENCE ONLY · 分析マーク</div>"
            f"<h3>危険な人気馬</h3>{dline}<h3 class='mt'>騎手補正</h3>{jline}{tline}"
            "<p>参考情報。既存の買い／見送りの判定を置き換えない。</p></section>")


def trial_section(trial, probs: dict) -> str:
    if not trial:
        return ""
    try:
        import site_jockey_trial
        return site_jockey_trial.section_html(trial, probs, e)
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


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


def _graded_special(gidx, info, row, base, hs):
    """A1 の 3着内率に重賞の候補・前走逃げ勝ち・当日の偏り・予想の位置を足した参考の並び。失敗しても重賞の傾向の欄は残す。"""
    try:
        import graded_candidates
        import graded_special as gs
        probs = json.loads(base[0]["probs_json"])
        pos = gs.front_set(replay_horses(row["meta"]))
        bias = gs.bias_deltas(load_bias_live(row["rid"]))
        signs = {c: v[0] for c, v in graded_candidates.CANDIDATES.items()}
        a1_marks = {k: MARKS[i] for i, (k, _v) in enumerate(ordered_probs(probs)) if i < len(MARKS)}
        sp = gs.special([{"key": h.key, "name": h.name, "num": h.num, "top3": probs.get(h.key, {}).get("top3"),
                          "cands": info.cands.get(h.key, []), "front_win": gs.prev_front_win(gidx, h.key, row["date"]),
                          "bias": bias.get(h.num), "pos": pos.get(h.num)} for h in hs], signs)
        for x in sp:
            x["a1_mark"] = a1_marks.get(x["key"], "")
        return {"rows": sp, "a1_top": next(iter(a1_marks), None), "has_bias": bool(bias), "has_pos": bool(pos)}
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def graded_section(info, probs: dict) -> str:
    """重賞の傾向・重賞の候補・重賞特化予想の欄(見せ方は graded_display。2026-10-24 にスマホ向けに作り直し)。"""
    if info is None:
        return ""
    try:
        import graded_display
        return graded_display.section(info, {k: v.get("name", k) for k, v in probs.items()}, e, getattr(info, "special", None))
    except Exception:  # noqa: BLE001 - 参考の表示
        return ""


def graded_tags(info, key: str) -> str:
    """全頭の一覧の重賞の印は 1 つの札にまとめる(↑ と ↓ の数。中身は札の説明と「重賞の傾向」の欄の馬ごとの印)。
    1 頭に 10 個を越える札が並び、勝率・人気が画面の下に押し出されていた(2026-11-03 の点検、研究方針 15.3 A3 の 1 頭 5 つ)。"""
    if info is None or (key not in info.hits and key not in info.cands):
        return ""
    try:
        import graded_candidates
        import graded_display
        import graded_trends
        items = [(graded_trends.label(t), t.kind == "多") for t in info.hits.get(key, []) if graded_trends.site_visible(t)]
        items += [(f"★{graded_display.CAND_SHORT.get(c, c)}{'↑' if graded_candidates.CANDIDATES[c][0] == '+' else '↓'}",
                   graded_candidates.CANDIDATES[c][0] == "+") for c in info.cands.get(key, [])]  # 重賞の候補(試験、phase95)
        if not items:
            return ""
        up = sum(1 for _, good in items if good)
        down = len(items) - up
        cls = " blue" if up > down else " warn" if down > up else ""
        title = "同じ重賞の過去の回で当たった傾向: " + "・".join(lb for lb, _ in items)  # 押したときの説明(phase228 で短くした)
        return f" <span class='tag{cls}' title='{e(title)}'>重賞の傾向 ↑{up} ↓{down}</span>"
    except Exception:  # noqa: BLE001
        return ""


def trial_tags(trial, key: str) -> str:
    if not trial or not trial.get("hits") or key not in trial["hits"]:
        return ""
    try:
        import site_jockey_trial
        return " " + " ".join(site_jockey_trial.tag_html(c, e) for c in trial["hits"][key])
    except Exception:  # noqa: BLE001
        return ""


def central_signals(row, gidx) -> dict | None:
    """印の重なり(試験、phase105)。発走前の予想なら記録も 1 行。作れなくてもサイトは作る。"""
    try:
        import graded_special as gs
        import site_signals
        if row["date"] < site_signals.START:
            return None
        bias_rec = load_bias_live(row["rid"])
        sig =site_signals.central(row, gidx, gs.front_set(replay_horses(row["meta"])), gs.bias_deltas(bias_rec))
        if sig["src"] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_signals.record("jra", row["rid"], row["date"], row.get("post_time"), row["a1"][0]["predicted_at"],
                                    sig["info"], sig["by_key"])
            except Exception as exc:  # noqa: BLE001 - 黙って捨てずに数える(2026-11-03)。流れは前と同じ(影の記録と表示はしない)
                _record_error("中央の印", row, exc)
                exc.noted = True
                raise
            try:
                import shadow_special  # H068 の合わせ方の平場の影の記録(phase107)。表示はしない
                shadow_special.record_row(row, sig, gidx, bias_rec)
            except Exception as exc:  # noqa: BLE001 - 記録だけ
                _record_error("平場の影", row, exc)
        return sig
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and not getattr(exc, "noted", False):
            _record_error("中央の印(作れなかった)", row, exc)
        return None


def _record_error(kind: str, row: dict, exc: BaseException) -> None:
    """記録の失敗を数える(record_errors。その日のレースだけ・同じレースは 1 回)。"""
    try:
        import record_errors
        record_errors.note(kind, row.get("rid"), row.get("date"), exc)
    except Exception:  # noqa: BLE001
        pass


def signal_tags(sig, key: str) -> str:
    if not sig:
        return ""
    try:
        import site_signals
        return site_signals.tag_html(sig["by_key"].get(key), e)
    except Exception:  # noqa: BLE001
        return ""


def central_fade(row, gidx) -> dict | None:
    """消し候補(表示だけ、phase117)。1〜3 番人気で危険度 R ≥ 2。作れなくてもサイトは作る。"""
    try:
        import site_fade
        return site_fade.central(row, gidx, row.get("signals"))
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def fade_tags(fade, key: str) -> str:
    if not fade:
        return ""
    try:
        import site_fade
        t = site_fade.tag_html(fade.get(key), e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_unwon(row) -> dict | None:
    """来にくい人気薄(phase233、表示と発走前の記録だけ)。未勝利戦の 8 番人気以下で セリ安い・初出走・坂路遅い の 1 個以上。作れなくてもサイトは作る。"""
    try:
        import site_unwon
        res = site_unwon.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_unwon.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("来にくい人気薄", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("来にくい人気薄(作れなかった)", row, exc)
        return None


def unwon_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_unwon
        t = site_unwon.tag_html(res["by_key"].get(key), e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_handicap(row) -> dict | None:
    """ハンデを重くされた人気馬(phase238、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_handicap
        res = site_handicap.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_handicap.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("ハンデを重くされた人気馬", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("ハンデを重くされた人気馬(作れなかった)", row, exc)
        return None


def handicap_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_handicap
        t = site_handicap.tag_html(res["by_key"].get(key), e, res.get("note") or "")
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_hour_move(row) -> dict | None:
    """1 時間で急に売れた馬(phase246、表示だけ)。材料は hour_move.py が書いた当日の記録。作れなくてもサイトは作る。"""
    try:
        import site_hour_move
        return site_hour_move.central(row)
    except Exception:  # noqa: BLE001 - 参考の表示
        return None


def hour_move_tags(res, num) -> str:
    if not res:
        return ""
    try:
        import site_hour_move
        t = site_hour_move.tag_html(res, num, e)
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_slope_fast(row) -> dict | None:
    """坂路で11秒台(phase248、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_slope_fast
        res = site_slope_fast.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_slope_fast.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("坂路で11秒台", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("坂路で11秒台(作れなかった)", row, exc)
        return None


def slope_fast_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_slope_fast
        t = site_slope_fast.tag_html(res["by_key"].get(key), e, res.get("note") or "")
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def central_train_kind(row) -> dict | None:
    """調教が坂路だけ・ウッドだけ(phase252、表示と発走前の記録だけ)。config で切ってあれば None。作れなくてもサイトは作る。"""
    try:
        import site_train_kind
        res = site_train_kind.central(row)
        if res and row.get("a1") and row["a1"][1] in ("pre", "auto") and not row.get("post_hoc"):
            try:
                site_train_kind.record(row, res)
            except Exception as exc:  # noqa: BLE001 - 記録だけ(黙って捨てずに数える)
                _record_error("調教が坂路だけ・ウッドだけ", row, exc)
        return res
    except Exception as exc:  # noqa: BLE001 - 参考の表示。発走前の予想なら記録も欠けるので数える
        if not row.get("post_hoc") and row.get("a1") and row["a1"][1] in ("pre", "auto"):
            _record_error("調教が坂路だけ・ウッドだけ(作れなかった)", row, exc)
        return None


def train_kind_tags(res, key: str) -> str:
    if not res:
        return ""
    try:
        import site_train_kind
        t = site_train_kind.tag_html(res["by_key"].get(key), e, res.get("note") or "")
        return " " + t if t else ""
    except Exception:  # noqa: BLE001
        return ""


def hour_move_missing(res) -> str:
    """1 時間前と 10 分前の値を取れなかったレースの「1時間の動き: 確認できない」の 1 行(phase246 reviewer 3)。"""
    if not res:
        return ""
    try:
        import site_hour_move
        return site_hour_move.missing_html(res, e)
    except Exception:  # noqa: BLE001
        return ""


def jump_tags(jump, key: str) -> str:
    """障害帰り・芝(試験、phase101)。表示だけ。"""
    if not jump or key not in jump:
        return ""
    try:
        import site_jump_return
        return site_jump_return.tag_html(e)
    except Exception:  # noqa: BLE001
        return ""


def main_bets_panel(p, p1: dict, m: dict, res: dict) -> str:
    """本線の買い目(買い目A)。券種・組み合わせ・点数・購入想定額(1点100円、UI 仕様 4.2)。見送りは金額を付けない。"""
    if p is None:
        return ""
    bets = bet_lines(p, p1, m, res)
    if not bets:
        return panel("本線の買い目(買い目A)", "なし")
    skip = p["verdict"] not in ("買い", "少額")
    trs = "".join(f"<tr><td>{e(b['type'])}</td><td class='l'>{b['html']}</td><td>推定 {pct(b['p'])}</td><td>{hit_tag(b) or '—'}</td></tr>"
                  for b in bets)
    table = ("<div class='tablewrap'><table><tr><th>券種</th><th class='l'>組み合わせ</th><th>推定的中率</th><th>結果</th></tr>"
             f"{trs}</table></div>")
    if skip:
        return ("<div class='dim'>" + panel("本線の買い目(買い目A)", "判定が見送りのため、買い目は参考",
                                            "<span class=\"tag skip\">見送りのため参考(買い目の対象外)</span>", table) + "</div>")
    by_type: dict[str, int] = {}
    for b in bets:
        by_type[b["type"]] = by_type.get(b["type"], 0) + 1
    count = "・".join(f"{e(t)} {n}点" for t, n in by_type.items())
    return panel("本線の買い目(買い目A)", f"{count} / 計 {len(bets)}点・購入想定額 {len(bets) * 100:,}円(1点100円)", signal_tag(p), table)


def history_info(row) -> str:
    """予想の履歴: 最初と最終の予想(UI 仕様 6.1・6.2、phase62 1章)。記録の値をそのまま出す(作り直さない)。"""
    first, final = row.get("first"), row.get("final")
    if final is None:
        return ("<section class='info'><h3>予想の履歴</h3><p>発走前の予想の記録なし"
                + ("(一括の予想だけ。レース後に作成)" if row.get("batch_a1") is not None else "") + "</p></section>")

    def marks(p):
        order = ordered_probs(json.loads(p["probs_json"]))[:3]
        return " ".join(f"{MARKS[i]}{v['name']}" for i, (_, v) in enumerate(order))

    def label(p):
        kind = "自動" if p["pre_race_flag"] == AUTO_FLAG else "発走前"
        return f"{hm_label(p['predicted_at'])}({kind})"
    if first["prediction_id"] == final["prediction_id"]:
        body = f"<div>{e(label(final))}: {e(marks(final))}</div><p>発走前の予想の記録は1件(最初と最終が同じ)</p>"
    else:
        changed = marks(first) != marks(final)
        body = (f"<div>最初 {e(label(first))}: {e(marks(first))}</div><div>最終 {e(label(final))}: {e(marks(final))}</div>"
                f"<p>{'◎○▲が変わった' if changed else '◎○▲は同じ'}</p>")
    warn = "<p class='warn'>最終の予想は発走時刻より後に作った(発走前の予想ではない)</p>" if row.get("post_hoc") else ""
    return f"<section class='info'><h3>予想の履歴</h3>{body}{warn}</section>"


def info_note(row, odds: dict) -> str:
    """補足(UI 仕様 4.1 の7番目・9章): 予想・オッズ・発走の時刻と、確認できない情報。"""
    a1, m = row["a1"], row["meta"]
    items, missing = [], []
    if a1:
        items.append(f"表示している予想: {e(src_note(a1))}")
        if odds:
            items.append(f"オッズの時点: {e(odds_time(a1[0], row['date']))}")
        else:
            missing.append("発走前のオッズ" if a1[1] in ("pre", "auto") else "オッズ")
        scr = json.loads(a1[0]["scratched_json"]) if a1[0]["scratched_json"] else []
        if scr:
            items.append(f"<span class='warn'>取消・除外として予想から外した馬: {e('、'.join(scr))}</span>")
    items.append(f"発走時刻: {e(row['post_time'][11:16])}" if row.get("post_time") else "発走時刻: 確認できない")
    if m.get("conditions"):
        items.append(f"レースの条件: {e(m['conditions'])}")
    if not m["horses"] or not any(h.get("frame") for h in m["horses"].values()):
        missing.append("枠番")
    if not row["res"]["done"]:
        missing.append("結果(" + ("結果待ち" if row["state"]["key"] == "結果待ち" else "未取得") + ")")
    if missing:
        items.append("確認できない情報: " + "、".join(missing))
    return "<section class='info'><h3>補足</h3>" + "".join(f"<p>{x}</p>" for x in items) + "</section>"


def mark_bets_section(row) -> str:
    """印の買い目(仕様 5.4 の集計用の固定ルール)の答え合わせ。推奨ではないので、結果の後の振り返りにだけ出す(phase62 中7)。
    使う予想は成績の「表示した予想」と同じ(発走前の予想が無ければ一括の予想)。"""
    import site_stats

    stats = row.get("stats") or {}
    src = "shown" if "shown" in stats else "batch" if "batch" in stats else None
    if src is None:
        return ""
    cards = []  # 券種ごとのカード(2026-10-18。表だと組が途中で折り返して崩れたため)。組は 1 点ずつ枠で囲み、途中で改行しない
    for bt in site_stats.TYPES:
        x = stats[src]["types"][bt]
        if x["status"] != site_stats.OK:
            cards.append(f"<div class='betcard'><div class='bc-h'><b>{e(bt)}</b><span class='note'>集計から外す({e(x['status'])})</span></div></div>")
            continue
        sep = "→" if bt == "3連単" else "-"
        chips = []
        for b in x["bets"]:
            combo = e(sep.join(map(str, b["nums"])))
            if b["payout"]:
                chips.append(f"<span class='bk hit' title='的中 {b['payout']:,}円'>{combo} ✓</span>")
            else:
                chips.append(f"<span class='bk'>{combo}</span>")
        chips = "".join(chips)
        res_tag = "<span class='tag hit'>的中</span>" if x["hit"] else "<span class='tag miss'>外れ</span>"
        cards.append(f"<div class='betcard'><div class='bc-h'><b>{e(bt)}</b><span class='note'>{x['points']}点・{x['stake']:,}円</span>"
                     f"<span>払戻 {x['payout']:,}円</span>{res_tag}</div><div>{chips}</div></div>")
    lines = ["".join(cards)]
    return (f"<details><summary>印の買い目の答え合わせ(成績の集計用の固定ルール・推奨ではない)</summary>"
            f"<p>{e(STATS_SOURCES[src])}の印 ◎○▲△☆ から作った買い目(1点100円)。成績のページの回収率はこれを足したもの</p>"
            f"{''.join(lines)}</details>")


def review_info(row) -> str:
    """結果・レース後レビュー(モックの右下のカード)。着順・払戻は確定後に出す。予想と確定結果を分ける。"""
    res = row["res"]
    if not res["done"]:
        return (f"<section class='info'><h3>結果・レース後レビュー</h3><p>{state_tag(row['state'])}</p>"
                "<p>着順・払戻は確定後に表示する。</p></section>")
    order_bt = {"単勝": 0, "複勝": 1, "ワイド": 2}
    pays = []
    for b, c, y in sorted((x for x in res["pays"] if x[0] in order_bt), key=lambda x: (order_bt[x[0]], x[1])):
        nums = [int(n) for n in c.split("-") if n.isdigit()]
        # 枠は同じ entries の行(phase63)。馬名は1頭の券種だけ(phase74)
        chips = combo_html([(n, res["by_num"].get(n, {}).get("frame"), res["by_num"].get(n, {}).get("name", "?")) for n in nums])
        pays.append(f"<tr><td>{e(b)}</td><td class='l'>{chips}</td><td>{y:,}円</td></tr>")
    fav = res["fav"]
    return ("<section class='info'><h3>結果・レース後レビュー</h3>"
            f"<p>結果状態: {state_tag(row['state'])}</p>"
            f"<div class='tablewrap'><table style='min-width:0'><tr><th>券種</th><th class='l'>馬番</th><th>払戻</th></tr>"
            f"{''.join(pays)}</table></div>"
            + (f"<p>1番人気(確定): {fav['num']}番 {e(fav['name'])} {str(fav['finish']) + '着' if fav['finish'] else '着順なし'}</p>" if fav else "")
            + mark_bets_section(row) + "</section>")


MODEL_LABELS = (("a1", "予想1", "A1・本命"), ("v2", "予想2", "v2・比較用"))

# レース詳細の予想1・予想2 の切り替え(2026-10-31)。スクリプトが無ければ両方が縦に出る
MODEL_JS = """<script>
(function(){var bs=document.querySelectorAll('.filter[data-model-tab]');if(!bs.length)return;
function show(a){bs.forEach(function(b){b.classList.toggle('active',b.dataset.modelTab===a)});
document.querySelectorAll('[data-model]').forEach(function(x){x.hidden=x.dataset.model!==a})}
bs.forEach(function(b){b.addEventListener('click',function(){show(b.dataset.modelTab)})});show('a1')})();
</script>"""


def model_compare_line(row) -> str:
    """予想1(A1)と予想2(v2)の ◎○▲ と判定を 1 行ずつ並べる(表示だけ)。どちらかが無ければ出さない。"""
    m, res = row["meta"], row["res"]
    if not (row["a1"] and row["v2"]):
        return ""
    lines = []
    for key, no, label in MODEL_LABELS:
        p = row[key][0]
        top = ordered_probs(json.loads(p["probs_json"]))[:3]
        marks = "".join(f"<span><b class='mark'>{MARKS[i]}</b>{num_chip(*num_frame(m, res, k, v['name']))} {e(v['name'])}</span>"
                        for i, (k, v) in enumerate(top))
        lines.append(f"<div class='cmp-row'><b>{no}</b><span class='note'>{label}</span>{signal_tag(p)}"
                     f"<span class='cmp-marks'>{marks}</span></div>")
    return f"<section class='info cmpline' style='margin-top:14px'>{''.join(lines)}</section>"


def race_page(row, rules, prev_r, next_r, fresh) -> str:
    """レースのページ(モックの「レース詳細」に準拠。phase62 10章)。並びは UI 仕様 4.1 の順:
    本命・注目馬 / 分析マーク → 本線の買い目 → 押さえ・穴目 → 予想の根拠 / 結果 → 全頭の一覧(オッズ)→ 補足 / 予想の履歴。"""
    m, res = row["meta"], row["res"]
    a1, v2 = row["a1"], row["v2"]
    p1 = json.loads(a1[0]["probs_json"]) if a1 else {}
    p2 = json.loads(v2[0]["probs_json"]) if v2 else {}
    odds = json.loads(a1[0]["odds_json"]) if a1 and a1[0]["odds_json"] else {}
    post = f"{e(row['post_time'][11:16])} 発走" if row.get("post_time") else ""
    sub = " · ".join(x for x in (e(m["course"] or ""), e(str(m["head_count"]) + "頭") if m["head_count"] else "", post) if x)  # 条件の全文は補足へ(phase106 4)
    nav = race_nav(prev_r, next_r, f"day_{row['date'].replace('-', '')}.html", row["date"])
    # 判定は見出しの右ではなく状態の行の先頭に(スマホで判定だけの行ができないように、2026-10-26)
    body = [nav, heading("RACE DETAIL", f"{e(row['track'])} {row['r']}R　{e(m['name'] or row['rid'])}", sub),
            # 見送りのレースは判定の札と結果の札の両方に「見送り」が出ていたので、結果の札だけにする(2026-11-03 の点検)
            f"<div class='links'>{'' if str(row['state'].get('label', '')).endswith('見送り') else signal_tag(a1[0] if a1 else None)}"
            f"{state_tag(row['state'])}{src_mark(a1)}{netkeiba_link(row['rid'], res['done'])}</div>",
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
    if "v2" in panes:
        body.append(model_compare_line(row))
        body.append("<div class='seg' role='group' aria-label='予想1・予想2' style='padding:14px 0 0'>"
                    "<button class='filter active' data-model-tab='a1'>予想1 A1(本命)</button>"
                    "<button class='filter' data-model-tab='v2'>予想2 v2(比較用)</button></div>"
                    f"<div data-model='a1' style='margin-top:10px'>{panes['a1']}</div>"
                    f"<div data-model='v2' style='margin-top:10px'>{panes['v2']}</div>")
    else:
        body.append(panes["a1"])
    body.append(pace_bias_section(row, p1 or p2, load_bias_live(row["rid"])))  # 展開とバイアス(phase74 4章 段階 A)
    body.append(graded_section(row.get("graded"), p1 or p2 or {}))  # 重賞の傾向(参考、phase81)・重賞特化予想(試験、phase96)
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
            tags = ((" <span class='tag blue'>騎手補正</span>" if adj_on and k in adj_keys else "")
                    + (f" <span class='tag warn' title='{e(DANGER_TITLE)}'>危険な人気馬</span>" if k in danger else "")
                    + trial_tags(row.get("trial"), k) + graded_tags(row.get("graded"), k) + jump_tags(row.get("jump"), k)
                    + signal_tags(row.get("signals"), k) + fade_tags(row.get("fade"), k) + unwon_tags(row.get("unwon"), k)
                    + handicap_tags(row.get("handicap_up"), k) + hour_move_tags(row.get("hour_move"), num)
                    + slope_fast_tags(row.get("slope_fast"), k) + train_kind_tags(row.get("train_kind"), k))
            ext = [f"勝率 {pct(v.get('win'))}", f"連対 {pct(v.get('top2'))}", f"{other_no} {q_mark} {pct(q['top3'])}" if q else "",
                   e(f"{odds_rank[v['name']]}番人気({odds[v['name']]:.1f})") if v["name"] in odds else ""]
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

    if "v2" in panes and p1:  # 上の予想1・予想2 のタブで入れ替える(2026-10-31。騎手補正の印は A1 の側だけ)
        body.append(f"<div data-model='a1'>{all_horses(p1, p2, '予想1', '予想2', True, True)}</div>"
                    f"<div data-model='v2'>{all_horses(p2, p1, '予想2', '予想1(A1)', True, False)}</div>")
    else:
        body.append(all_horses(p1 or p2, p2 if p1 else {}, "予想1" if p1 else "予想2", "予想2", bool(p1), True))
    if "v2" in panes:
        body.append(MODEL_JS)  # タブのスクリプトは一覧の後(上の買い目と下の一覧の両方を入れ替える)
    # 自分の馬券・読みは予想(全頭の一覧・展開)を見てから書くので、その下に(phase161)
    body.append(user_bet_card(row, p1 or p2, odds))  # 自分の馬券(phase126)
    body.append(user_read_card(row))  # 読み(phase154)
    body.append(f"<div style='margin-top:14px'>{review_info(row)}</div>")  # 結果(確定後。前は「確定後に表示」)
    body.append(f"<div class='two'>{info_note(row, odds)}{history_info(row)}</div>")
    title = f"{row['track']}{row['r']}R {m['name'] or ''}"
    return page(title, "".join(body), fresh, active="detail")


BIAS_FROM = "2026-10-10"  # phase39: 前向きの判定の期間の始まり
EXTRA_DB = ROOT / "keiba_extra.db"


def _card_horses(row) -> list[dict]:
    """自分の馬券・読みのカードの出走馬 [{num, frame, name, scratched}](馬番の順)。"""
    m, res = row["meta"], row["res"]
    horses = []
    for name, hm in m["horses"].items():
        v = res["by_name"].get(name)
        num, frame = (v["num"], v.get("frame")) if v and v.get("num") else (hm.get("num"), hm.get("frame"))
        horses.append({"num": num, "frame": frame, "name": name, "scratched": bool(v and v.get("scratched"))})
    horses.sort(key=lambda h: h["num"] or 99)
    return horses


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


def load_bias_live(rid: str, path: Path = EXTRA_DB) -> dict | None:
    """track_bias_live の、発走時刻より前に計算した最後の記録(phase39 6章 中5)。DB・表が無ければ None。"""
    if not path.exists():
        return None
    try:
        c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
        c.row_factory = sqlite3.Row
        row = c.execute("SELECT * FROM track_bias_live WHERE race_id=? AND (post_time IS NULL OR computed_at < post_time) "
                        "ORDER BY computed_at DESC LIMIT 1", (rid,)).fetchone()
        return dict(row) if row else {}
    except sqlite3.OperationalError:
        return None  # 表がまだ無い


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
    horses = json.loads(rec["horses_json"] or "[]")
    fav = [str(h["number"]) for h in horses if h["side"] == "有利"]
    badge = bias_badge(rec["favored"], bool(rec["strong"]), rec["n_prior"])
    return (f"<div class='card'>{title}<div>{badge}"
            + (f" <span class='note'>有利な側の馬番 {e('・'.join(fav))}</span>" if fav and rec["favored"] else "")
            + f" <span class='note'>{e(rec['computed_at'][11:16])} 計算</span></div></div>")


PACE_ACC_FILE = ROOT / "config" / "pace_accuracy.json"  # 隊列の予想の精度の実測(phase6・7。読むだけ)
POS_GROUPS = ("前", "中", "後")
SIDE_LABEL = {"有利": "有利な側(内外)", "不利": "不利な側(内外)"}  # phase39 の記録の「側」(馬番の位置の区分。判定ではない)


def _pace_acc(path: Path = PACE_ACC_FILE) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def replay_horses(m: dict) -> list[dict]:
    """展開予想のページ(predict_*.html)の DATA の馬(脚質・予想の3角/4角の順位・位置データの有無)。無ければ空。"""
    mm = _DATA.search(m.get("replay_html") or "")
    if not mm:
        return []
    try:
        return [h for h in json.loads(mm.group(1)).get("horses", []) if isinstance(h, dict)]
    except (ValueError, TypeError):
        return []


def replay_race(m: dict) -> dict:
    """展開予想のページの DATA の race(出馬表の馬場・天候など)。無ければ空。"""
    mm = _DATA.search(m.get("replay_html") or "")
    try:
        r = json.loads(mm.group(1)).get("race") if mm else None
    except (ValueError, TypeError):
        return {}
    return r if isinstance(r, dict) else {}


def pos_group(rank: int, n: int) -> str:
    """予想の3角の順位を頭数で3等分した前・中・後(表示の区分だけ。予想の値は変えない)。"""
    k = max(1, round(n / 3))
    return POS_GROUPS[0] if rank <= k else POS_GROUPS[2] if rank > n - k else POS_GROUPS[1]


# 帯の色はサイトの暗い配色に合わせる(2026-10-26)。有利ほど色が濃く明るい、不利ほど暗い。芝は緑、ダートは茶のまま
LANE_FILL = {"有利": ("#3f7f2c", "#4f9a36"), "中": ("#2c5223", "#2c5223"), "不利": ("#1c3018", "#192a15")}  # 芝 (普段, 強)
LANE_FILL_DIRT = {"有利": ("#86592e", "#9c6834"), "中": ("#5c4126", "#5c4126"), "不利": ("#3a2a1b", "#332417")}  # ダート
LANE_PLAIN = {"芝": "#25401f", "ダート": "#4a3622"}  # 記録が無い帯
LANE_INK = {"芝": "#dfeccf", "ダート": "#f0e0cc"}
LANE_RAIL, LANE_RAIL_INK = "#1b2a35", "#92a1ad"  # 内ラチ・外の帯と文字
LANE_ORDER = (("内", -0.5, -1 / 6), ("中", -1 / 6, 1 / 6), ("外", 1 / 6, 0.5))


def course_direction(text: str | None) -> str | None:
    """コースの表示(例「芝1600m(右 外)」)から回り。左・右・直のどれか、無ければ None。"""
    for k in ("左", "右", "直"):
        if text and f"({k}" in text:
            return k
    return None


def lane_c(numbers: list[int]) -> dict[int, float]:
    """馬番の順の位置 c(−0.5 = 最内 〜 +0.5 = 大外)。phase39 track_bias_live.sides と同じ作り(記録が無いときに使う)。"""
    ns = sorted(numbers)
    k = len(ns)
    return {n: ((i / (k - 1)) - 0.5 if k > 1 else 0.0) for i, n in enumerate(ns)}


def bias_diagram(nums: list[int], frames: dict, rank: dict, n: int, bias_horses: list[dict], favored: str | None,
                 strong: bool, lane_only: bool = False, surface: str | None = None, footer: str = "") -> str:
    """展開とバイアスの図(2026-10-22、ユーザーの依頼。netkeiba の展開図のように見て分かる形)。
    横 = 予想の3角の位置、縦 = 馬番の順で分けた内・中・外(実際の進路ではない)。帯の色 = 当日の偏りの有利・中・不利。
    内ラチは上。先頭はいつも右(2026-11-01 ユーザーの指示で、回りによる左右の入れ替えと「先頭が右」などの表記をやめた)。
    帯は芝が緑、ダートが茶(不明は緑)。lane_only = True(隊列の予想が無いとき)は、帯の中に馬番の順で横に並べるだけ。
    値は既存の記録を並べるだけで、新しい判定はしない。"""
    if not nums:
        return ""
    dirt = surface == "ダート"
    fills = LANE_FILL_DIRT if dirt else LANE_FILL
    plain, ink = LANE_PLAIN["ダート" if dirt else "芝"], LANE_INK["ダート" if dirt else "芝"]
    W, H, L, R, T = 360, 210, 46, 14, 22
    band_h = (H - T - 18) / 3
    cmap = {h["number"]: h for h in bias_horses}
    c_of = {x: cmap[x]["c"] for x in nums if x in cmap} or {}
    if len(c_of) < len(nums):
        c_of = lane_c(nums)
    lane_side = {}
    for name, lo, hi in LANE_ORDER:
        sides = [cmap[x]["side"] for x in nums if x in cmap and lo - 1e-9 <= c_of[x] <= hi + 1e-9]
        lane_side[name] = max(set(sides), key=sides.count) if sides else None
    # 幅は 640px まで(PC 幅で図が画面を占めないように、2026-10-26)
    out = [f"<svg viewBox='0 0 {W} {H}' role='img' aria-label='展開とバイアスの図' style='width:100%;max-width:640px;height:auto;display:block;"
           f"margin:0 auto;border-radius:8px;background:{LANE_RAIL}'>"]
    out.append(f"<rect x='0' y='0' width='{W}' height='{T}' fill='{LANE_RAIL}'/>"
               f"<line x1='0' y1='{T}' x2='{W}' y2='{T}' stroke='#ffffffaa' stroke-width='3' stroke-dasharray='2 6'/>"
               + (f"<text x='{W - R}' y='{T - 7}' font-size='10' text-anchor='end' fill='{LANE_RAIL_INK}'>横の位置に意味はない</text>"
                  if lane_only else "")
               + f"<text x='6' y='{T - 7}' font-size='10' fill='{LANE_RAIL_INK}'>内ラチ</text>")
    for i, (name, _lo, _hi) in enumerate(LANE_ORDER):
        y0 = T + i * band_h
        side = lane_side.get(name)
        fill = fills.get(side or "中", fills["中"])[1 if (strong and side == "有利") else 0] if side else plain
        label = {"有利": "有利", "不利": "不利", "中": "普通"}.get(side or "", "")  # 記録が無い帯は名前だけ(「—」は出さない)
        ny = y0 + band_h / 2 + (-3 if label else 4)
        out.append(f"<rect x='0' y='{y0:.1f}' width='{W}' height='{band_h:.1f}' fill='{fill}'/>"
                   f"<line x1='0' y1='{y0:.1f}' x2='{W}' y2='{y0:.1f}' stroke='#ffffff22'/>"
                   f"<text x='8' y='{ny:.1f}' font-size='11' font-weight='700' fill='{ink}'>{name}</text>"
                   + (f"<text x='8' y='{y0 + band_h / 2 + 11:.1f}' font-size='10' fill='{ink}'>{label}</text>" if label else ""))
    out.append(f"<rect x='0' y='{T + 3 * band_h:.1f}' width='{W}' height='{H - T - 3 * band_h:.1f}' fill='{LANE_RAIL}'/>"
               f"<text x='6' y='{H - 5}' font-size='10' fill='{LANE_RAIL_INK}'>外</text>")
    x0, x1 = L + 14, W - R - 10
    lane_x = {}
    if lane_only:
        for _name, lo, hi in LANE_ORDER:
            ln = sorted(x for x in nums if lo - 1e-9 <= c_of[x] <= hi + 1e-9 and x not in lane_x)
            for i, x in enumerate(ln):
                lane_x[x] = x0 + (i + 0.5) / max(len(ln), 1) * (x1 - x0)
    xy = {}
    for x in nums:
        cy = T + (c_of[x] + 0.5) * 3 * band_h
        xy[x] = (lane_x[x] if lane_only else (x1 - (rank[x] - 1) / max(n - 1, 1) * (x1 - x0)) if x in rank else L - 2,
                 min(max(cy, T + 10), T + 3 * band_h - 10))
    # 隣の馬番(出走馬の順)で 2 頭とも予想で前の組を線でつなぐ(phase92・93: 隣の組は一緒に 3着内に来やすい。表示だけ)
    if not lane_only:
        srt = sorted(nums)
        for a, b in zip(srt, srt[1:]):
            if a in rank and b in rank and pos_group(rank[a], n) == pos_group(rank[b], n) == POS_GROUPS[0]:
                out.append(f"<line x1='{xy[a][0]:.1f}' y1='{xy[a][1]:.1f}' x2='{xy[b][0]:.1f}' y2='{xy[b][1]:.1f}' "
                           "stroke='#ffffff' stroke-width='3' stroke-linecap='round' opacity='0.9'/>")
    for x in nums:
        cx, cy = xy[x]
        bg, fg = WAKU_COLORS.get(int(frames.get(x) or 0), ("#ffffff", "#222"))
        # 予想で前 × 有利・不利な帯の輪(phase87 H053: 内外の偏りの持ち越しは前の馬ほど強い。記述だけで判定ではない)
        sd = cmap.get(x, {}).get("side") if favored else None
        if x in rank and not lane_only and sd in ("有利", "不利") and pos_group(rank[x], n) == POS_GROUPS[0]:
            out.append(f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='13' fill='none' stroke-width='3' "
                       + ("stroke='#ffd23f'/>" if sd == "有利" else "stroke='#e5484d' stroke-dasharray='3 2'/>"))
        dash = " stroke-dasharray='2 2'" if (x not in rank and not lane_only) else ""
        out.append(f"<g><circle cx='{cx:.1f}' cy='{cy:.1f}' r='9' fill='{bg}' stroke='#ffffff80'{dash}/>"
                   f"<text x='{cx:.1f}' y='{cy + 3.6:.1f}' font-size='10' font-weight='800' text-anchor='middle' fill='{fg}'>{int(x)}</text></g>")
    out.append("</svg>")
    # 図の下は予想の隊列(前・中・後の馬番)だけ(2026-10-22 ユーザーの指示で説明文をやめた)
    return f"<div class='card' style='padding:8px'>{''.join(out)}{footer}</div>"


HANA_DAYS = 7  # ハナの見込みを計算するのは今日の 7 日前より後のレースだけ(phase137)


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


def hana_line(hana_p: dict | None, frames: dict, nar: bool) -> str:
    """「ハナ ③ 34% ⑦ 21%」の行(phase137、表示だけ)。確率の上位 3 頭のうち 5% 以上。"""
    if not hana_p:
        return ""
    from keiba_ai import hana
    top = hana.top_line(hana_p)
    if not top:
        return ""
    chips = "".join(f"{num_chip(n, frames.get(n))}<span class='note'>{p:.0%}</span>" for n, p in top)
    from keiba_ai import formation_prob
    label, _nums = formation_prob.contest_label(hana_p)  # ハナ争い(phase168、15% 以上の頭数)
    return (f"<div class='grp' title='{e(hana.note(nar))}'><b>ハナ</b>{chips}"
            f"<span class='note' title='ハナの確率 {formation_prob.CONTEST_FLOOR:.0%} 以上の頭数で分けた呼び名'>({e(label)})</span></div>")


def pace_line(pace_p: tuple | None) -> str:
    """「ペース 速め 45% · 平均 35% · 遅め 20%」の行(phase173、表示だけ)。何と比べた値かは「数字の見方」へ(phase180)。"""
    if not pace_p:
        return ""
    from keiba_ai import pace_prob
    return (f"<div class='grp' title='{e(pace_prob.note())}'><b>ペース</b>"
            f"<span class='note'>{e(pace_prob.line_text(pace_p))}</span></div>")


def favor_table(surface: str | None) -> tuple[dict, dict, str] | None:
    """向きの表(phase176): (config の jra, その芝ダの表, 「中央のダート 2021〜2024」)。表が無ければ None。"""
    from keiba_ai import flow_favor
    cfg = flow_favor.load_config()
    tab = flow_favor.surface_table(cfg, surface)
    if not tab:
        return None
    part = cfg["jra"]
    fit = part.get("fit") or ["?", "?"]
    return part, tab, f"中央の{flow_favor.SURFACE_LABEL[flow_favor.surface_key(surface)]} {fit[0][:4]}〜{fit[1][:4]}"


def favor_lines(pace_p: tuple | None, fprob: dict | None, surface: str | None, frames: dict) -> str:
    """「向く馬」の行(phase176、表示だけ): 今回の見込みで向く馬(上位 2 頭と値)。ペースの場合ごとの前・後ろの差(過去の実際)は
    「数字の見方」へ(phase180、11/01 ユーザーの指示「文字の説明がごちゃつきすぎ」)。"""
    if not pace_p:
        return ""
    from keiba_ai import flow_favor
    ft = favor_table(surface)
    p4 = (fprob or {}).get("p4") or {}
    if not ft or not ft[0].get("show_favored") or not p4:
        return ""
    part, tab, _where = ft
    mv = part.get("min_v")
    fav = flow_favor.favored(flow_favor.favor(p4, pace_p, tab), None if mv is None else float(mv))
    chips = "".join(num_chip(n, frames.get(n)) + f"<span class='note'>{e(flow_favor.pt(v, 2))}</span>" for n, v in fav)
    return (f"<div class='grp' title='{e(flow_favor.note())}'><b>向く馬</b>"
            + (chips or "<span class='note'>目立って向く馬はいない</span>") + "</div>")


def fprob_text(fprob: dict | None, num: int) -> str:
    """「3角 前62/中30/後8% → 4角 前48/中40/後12%」(phase168、表示だけ)。無ければ空。"""
    from keiba_ai import formation_prob
    parts = []
    for point in formation_prob.POINTS:
        g = (fprob or {}).get(point, {}).get(num)
        if g:
            parts.append(formation_prob.POINT_LABELS[point] + " "
                         + "/".join(f"{n}{p * 100:.0f}" for n, p in zip(formation_prob.GROUPS, g)) + "%")
    return " → ".join(parts)


def flow_short(fprob: dict | None, num: int) -> str:
    """「3角 前84% → 4角 前73%」: 各地点でいちばんありそうな位置とその割合(phase180)。無ければ空。"""
    from keiba_ai import formation_prob
    parts = []
    for point in formation_prob.POINTS:
        g = (fprob or {}).get(point, {}).get(num)
        if g:
            i = max(range(len(g)), key=lambda j: g[j])
            parts.append(f"{formation_prob.POINT_LABELS[point]} {formation_prob.GROUPS[i]}{g[i] * 100:.0f}%")
    return " → ".join(parts)


def flow_nums(hana_p: dict | None, focus: list[int] | None) -> list[int]:
    """流れの行に出す馬: ハナの上位 3 頭と focus(◎)。"""
    from keiba_ai import hana
    nums = [n for n, _p in hana.top_line(hana_p or {})]
    return nums + [n for n in focus or [] if n and n not in nums]


def flow_lines(fprob: dict | None, hana_p: dict | None, frames: dict, focus: list[int] | None, nar: bool) -> str:
    """流れの行: ハナの上位 3 頭と focus(◎)について「③ 3角 前85% → 4角 前70%」(phase168、表示だけ)。
    各地点はいちばんありそうな位置だけ。前・中・後の全部の割合は「数字の見方」へ(phase180)。"""
    if not fprob or not any(fprob.get(p) for p in ("p3", "p4")):
        return ""
    from keiba_ai import formation_prob
    rows = []
    for n in flow_nums(hana_p, focus):
        t = flow_short(fprob, n)
        if t:
            lbl = "" if rows else "流れ"
            rows.append(f"<div class='grp' title='{e(formation_prob.note(nar))}'><b>{lbl}</b>"
                        f"{num_chip(n, frames.get(n))}<span class='note'>{e(t)}</span></div>")
    return "".join(rows)


def shape_notes(hana_p: dict | None, pace_p: tuple | None, fprob: dict | None, surface: str | None,
                frames: dict, focus: list[int] | None) -> str:
    """展開の数字の説明を 1 つの折りたたみに(phase180、11/01 ユーザーの指示「文字の説明がごちゃつきすぎ」)。
    ペースの比べる相手・向きの過去の実際・流れの前・中・後の全部の割合。出す数字が無ければ空。"""
    from keiba_ai import flow_favor
    ps = []
    if hana_p:
        ps.append("ハナ: 最初のコーナーで先頭に立つ確率(上位 3 頭)。")
    if pace_p:
        ps.append("ペース: 前半の速さが、このコース・距離・クラス・馬場のいつもと比べて速め・平均・遅めになる確率。")
        ft = favor_table(surface)
        if ft:
            ps.append(f"向く馬: ペースと位置の見込みから、3着内に来やすくなる差が大きい 2 頭。過去の実際({ft[2]})は "
                      f"{flow_favor.case_text(ft[1])}(見込みより 3着内に来た差)。")
    ps.append("前・中・後: 予想の 3角の順位を頭数で 3 等分。")
    rows = [(n, fprob_text(fprob, n)) for n in flow_nums(hana_p, focus)] if fprob else []
    rows = [(n, t) for n, t in rows if t]
    if rows:
        ps.append("流れ: 3角・4角でいちばんありそうな位置とその割合。前・中・後の全部の割合は次のとおり。")
    if not (hana_p or pace_p or rows):
        return ""
    body = "".join(f"<p class='note'>{e(t)}</p>" for t in ps)
    body += "".join(f"<div class='grp'>{num_chip(n, frames.get(n))}<span class='note'>{e(t)}</span></div>" for n, t in rows)
    return (f"<details class='more shape-ex'><summary>数字の見方</summary>{body}"
            "<p class='note'>どれも見込みで、予想の確率・判定・買い目には入っていない。</p></details>")


def elevation_section(region: str, tcode: str | None, surface: str | None, variant: str | None = None,
                      distance: int | None = None) -> str:
    """コースの起伏(phase167、表示だけ)。公式の表の高低差と本文の坂の区間。データが無い場・障害は出さない。"""
    from keiba_ai import course_elevation
    from keiba_ai.course_map import load_master
    texts = course_elevation.lines(region, tcode, surface, variant, distance, master=load_master())
    if not texts:
        return ""
    src = "JRA のコース紹介" if region == "jra" else "地方競馬情報サイトのコース一覧"
    return ("<h4>コースの起伏</h4>" + "".join(f"<p>{e(t)}</p>" for t in texts)
            + f"<p class='note ex'>{src}の表と説明から(2026-10-31 取得)。区間はゴールから一周する順(スタートの位置からではない)。断面図は使っていないので、"
            "細かな高さの変化は表していない。予想の確率・判定には入っていない。</p>")


def formation_groups(rank: dict, n: int, frames: dict, nopos: list[int], n_front: int | None = None,
                     front_warn: str | None = None, popular: set[int] | None = None,
                     hana_p: dict | None = None, nar: bool = False, fprob: dict | None = None,
                     focus: list[int] | None = None, pace_p: tuple | None = None, surface: str | None = None) -> str:
    """予想の隊列(3コーナー)の前・中・後の馬番の行。図の下に置く(中央・地方で共通)。
    pace_p(速め・平均・遅めの確率、phase173)があればハナの行の次に「ペース」の行、その次に「向く馬」の行(phase176、surface の表)。
    fprob(位置の流れの見込み、phase168)があれば末尾に「流れ」の行。focus は流れに必ず出す馬番(◎)。
    説明の文と細かい割合は最後の「数字の見方」の折りたたみ(phase180)。
    n_front があれば先頭に「逃げ候補 n頭」(地方、phase88 の記述: 多いほど前の馬が来ない傾向。判定ではない)。
    front_warn(注の文)があれば逃げ候補の数を注意の色にし、「前」の行の popular の馬番に「人気」のタグ(phase125、表示だけ)。
    hana_p(馬番: 確率)があれば「ハナ」の行(phase137、表示だけ。逃げ候補の頭数とは別の量)。"""
    if not rank:
        return ""
    lines = []
    if n_front is not None:
        if front_warn:
            lines.append(f"<div class='grp'><b>逃げ候補</b><span class='tag warn' title='{e(front_warn)}'>{n_front}頭</span>"
                         "<span class='note'>前に行く人気馬は来にくい傾向(探索)</span></div>")
        else:
            lines.append(f"<div class='grp'><b>逃げ候補</b><span>{n_front}頭</span></div>")
    hl = hana_line(hana_p, frames, nar)
    if hl:
        lines.append(hl)
    pl = pace_line(pace_p)
    if pl:
        lines.append(pl)
        lines.append(favor_lines(pace_p, fprob, surface, frames))
    pop_tag = f"<span class='tag warn' title='{e(front_warn or '')}'>人気</span>"
    for g in POS_GROUPS:
        nums = sorted((x for x in rank if pos_group(rank[x], n) == g), key=lambda x: rank[x])
        chips = "".join(num_chip(x, frames.get(x)) + (pop_tag if front_warn and g == "前" and x in (popular or ()) else "")
                        for x in nums)
        lines.append(f"<div class='grp'><b>{g}</b>{chips or '—'}</div>")
    if nopos:
        lines.append(f"<div class='grp'><b class='note'>不明</b>{''.join(num_chip(x, frames.get(x)) for x in nopos)}</div>")
    lines.append(flow_lines(fprob, hana_p, frames, focus, nar))
    lines.append(shape_notes(hana_p, pace_p, fprob, surface, frames, focus))  # 説明は折りたたみに(phase180)
    return "<div style='margin:8px 2px 0'>" + "".join(lines) + "</div>"


def anim_html(row) -> str | None:
    """展開予想のページ(predict_*.html)の DATA に、展開のシミュレーションの材料と起伏の帯を足し、今のテンプレートで描き直す
    (phase172、表示だけ)。全頭の材料(ハナ・3 角・4 角の得点)と勝率がそろわなければ None(今までのページのまま)。"""
    from keiba_ai import course_elevation, race_sim, replay
    cfg = (race_sim.load_config() or {}).get("jra")
    simp = row.get("simp") or {}
    mm = _DATA.search(row["meta"].get("replay_html") or "")
    if not cfg or not simp or not mm:
        return None
    try:
        d = json.loads(mm.group(1))
    except (ValueError, TypeError):
        return None
    if d.get("mode") != "prediction":
        return None
    hs = [h for h in d.get("horses") or [] if h.get("finish") is not None or h.get("corners")]
    if len(hs) < 2 or any(h.get("num") not in simp or not h.get("win") for h in hs):
        return None
    d["sim_link"] = {"rho_c": cfg["rho_c"], "rho_f": cfg["rho_f"], "keep_lead": cfg.get("keep_lead", 0.0),
                     "horses": {str(h["num"]): simp[h["num"]] for h in hs}}
    c = d.get("course") or {}
    if c.get("kind") == "loop":
        ents = course_elevation.entries(course_elevation.load(), "jra", row.get("tcode"), row.get("surface"),
                                        c.get("variant"), c.get("distance"))
        if len(ents) == 1:
            ent = ents[0][1]
            d["elevation"] = {"rise_m": ent.get("rise_m"), "flat": bool(ent.get("flat")),
                              "bands": course_elevation.bands(ent, c.get("lap"), c.get("straight"))}
    return replay.render_html(d)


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
    diagram = bias_diagram(nums, fr_all, {h["num"]: h["corners"][0] for h in known}, n or len(nums), bhs,
                           bias.get("favored") if side else None, bool(bias.get("strong")) if side else False,
                           surface=row.get("surface"), footer=groups)
    if diagram:
        parts.insert(0, diagram)
    jump = "障害" in nfkc(m.get("conditions")) or "障" in (m.get("course") or "")[:2]
    parts.append(elevation_section("jra", row.get("tcode"), None if jump else row.get("surface"), m.get("course_variant"),
                                   row.get("distance")))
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
    if m["data_top3"] and probs:
        _k, top = honmei(probs)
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


def anim_details(summary_html: str, page: str) -> str:
    """展開のアニメーションの折りたたみ(iframe の srcdoc)。高さは中身に合わせ続ける: 閉じたまま読み込まれると
    高さ 0 で潰れていた(PC、10/31)。開いたとき・1,000 回の表が出たときも測り直す。"""
    return (f"<details class='more' ontoggle=\"var f=this.querySelector('iframe');if(this.open&&f&&f._fit)f._fit()\">"
            f"<summary>{summary_html}</summary><div class='card' style='padding:0;overflow:hidden'>"
            f"<iframe title='展開予想' srcdoc=\"{html.escape(page, quote=True)}\" "
            "style='width:100%;height:900px;border:0;display:block' loading='lazy' "
            "onload=\"var f=this;f._fit=function(){try{var h=Math.ceil(f.contentDocument.documentElement.getBoundingClientRect().height);"
            "if(h>0)f.style.height=(h+4)+'px'}catch(err){}};f._fit();"
            "try{new f.contentWindow.ResizeObserver(f._fit).observe(f.contentDocument.documentElement)}catch(err){}\"></iframe></div></details>")


# 過去データ(2020-04〜2023-09)での事前に固定した確かめ直しの結果(phase25 D 中8、reports/phase25_logs/hist_recheck.json)
ADJ_PAST_CHECK = {"R1": "過去(2020〜2023)では確認できない: 同じ向き +3.3%、区間が0を含む",
                  "R2": "過去(2020〜2023)では確認できない: 同じ向き +2.2%、区間が0を含む",
                  "R3": "「今は」の規則のため過去では確かめない(前向きの確認のみ)"}


def jockey_adj_section(adj, probs) -> str:
    """騎手補正(参考、phase25 A)。対象の馬が無いレースでは何も出さない。"""
    if not adj:
        return ""
    if not adj["applied"]:
        return ""  # 対象の馬が無い(使わなかった理由の行は出さない、phase34)
    lines = []
    for x in adj["applied"]:
        what = "勝率" if x["metric"] == "win" else "3着内率"
        cap = "(上限)" if x["capped"] else ""
        # phase25 の決まり(過去では確認できないことを表示)は、短いタグで残す。詳しい文は title に
        past = ADJ_PAST_CHECK.get(x["rule"], "")
        ptag = f" <span class='tag skip' title='{e(past)}'>過去では確認できない</span>" if past.startswith("過去") else ""
        lines.append(f"<div>{e(x['name'] or x['horse'])} <span class='note'>{e(x['label'])}</span>: {what} {pct(x['before'])} → <b>{pct(x['after'])}</b>{cap}{ptag}</div>")
    note = ""
    if adj["honmei_after"] != adj["honmei_before"]:
        name = probs.get(adj["honmei_after"], {}).get("name", adj["honmei_after"])
        note = f"<div class='warn'>騎手補正を入れた場合の本命: {e(name)}</div>"
    final = adj.get("odds_note", "") and str(adj["odds_note"]).startswith("final_odds")
    tag = " <span class='tag skip' title='一括の予想のため、人気の区分にレース後の確定オッズを使用'>確定オッズ</span>" if final else ""
    return "<div style='margin-top:6px'><b>騎手補正(参考・買い目/判定には使っていない)</b>" + tag + "".join(lines) + note + "</div>"


# トップの過去成績(タイルの4枚目)に回収率・的中率の数字を出すか(phase62 3章)。一括の予想は確認期間(2026-10-03〜)にしか無く、
# 全期間の回収率は確認期間の途中経過そのものになる。phase62 では False(件数だけ)、phase74 でユーザーが出すと決めた
TOP_SUMMARY_ROI = True  # phase74 9.1 Q2(ユーザーの決定 2026-10-15)で出す


def top_summary(rows_all: list, show_roi: bool | None = None) -> str:
    """過去成績(UI 仕様 3.1 の1番目)をモックのタイルの4枚目に。一括の予想・判定が買い・少額・全期間の総合(単勝・複勝・馬連)。"""
    import site_stats

    show_roi = TOP_SUMMARY_ROI if show_roi is None else show_roi
    recs = [r["stats"]["batch"] for r in rows_all if "batch" in (r.get("stats") or {}) and r["stats"]["batch"]["verdict"] in ("買い", "少額")]
    a = site_stats.aggregate(recs)[site_stats.TOTAL]
    label = "過去成績(中央・参考)"
    if show_roi:  # 値は回収率なので見出しにも書く(2026-10-26)。100% 未満は白(黄緑は 100% 以上だけ)
        return stat("回収率(中央・参考)", pct(a["roi"]), f"的中率 {pct(a['hit_rate'])} · 対象 {a['races']}レース(一括の予想・印の買い目の固定ルール)",
                    "" if (a["roi"] or 0) >= 1 else "plain")
    return stat(label, f"{a['races']}<span style='font-size:14px'> レース</span>", "対象レース数。回収率・的中率は<a href='results.html'>成績</a>で(確認期間の途中のため)")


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


def top_summary_nar(recs: list) -> str:
    """地方の過去成績(参考、phase74 9.2)。地方の判定が買い・少額のレースの総合(単勝・複勝・馬連)。中央と合計しない。"""
    import site_stats

    a = site_stats.aggregate([x for x in recs if x["verdict"] in ("買い", "少額")])[site_stats.TOTAL]
    if not a["races"]:
        return stat("回収率(地方・参考)", "—", "対象のレースはまだない(結果のそろった買い判定のレース)", "plain")
    return stat("回収率(地方・参考)", pct(a["roi"]), f"的中率 {pct(a['hit_rate'])} · 対象 {a['races']}レース(暫定の基準の判定・印の買い目の固定ルール)",
                "" if (a["roi"] or 0) >= 1 else "plain")


SOON_HELPERS = None


def soon_helpers() -> dict:
    global SOON_HELPERS
    if SOON_HELPERS is None:
        import site_signals
        SOON_HELPERS = {"signal_tag": signal_tag, "num_frame": num_frame, "popularity": popularity, "ordered_probs": ordered_probs,
                        "count": site_signals.count, "odds_time": odds_time, "num_chip": num_chip, "pct": pct}
    return SOON_HELPERS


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


def weekly_html(recs: list, market: bool = False) -> str:
    """週ごとの回収率(phase127)。market = 物差しの列(1 番人気の複勝、phase145。地方だけ)。作れなければ空(サイトは止めない)。"""
    try:
        import site_weekly
        return site_weekly.weekly_table(recs, market=market)
    except Exception:  # noqa: BLE001
        return ""


def nar_roi_section(recs: list) -> str:
    """地方の回収率・的中率(参考、phase74 9.2。phase51 12章 中2 を変更)。中央と同じ規則で数え、中央とは別の欄にして合計しない。"""
    import site_stats

    if not recs:
        return panel("地方の回収率・的中率(参考)", "データなし", "", "<div class='body'><p class='note'>地方の予想の記録がない</p></div>",
                     " style='margin-top:14px'")
    rec = [x for x in recs if x["verdict"] in ("買い", "少額")]
    by_track: dict[str, list] = {}
    for x in rec:
        by_track.setdefault(x["track"], []).append(x)
    days = sorted({x["date"] for x in recs})
    note = ("<div class='body'><p class='note ex'><b>参考</b>。地方の判定は暫定の基準(地方S〜C、未承認モデル)。評価の方法を事前に決めていない集計で、"
            "モデルの合否の判定には使わない。数え方は中央と同じ(印 ◎○▲△☆ から決まる買い目を1点100円、馬連は ◎ から ○▲△ の3点)。"
            "結果は正式な取り込みと、全頭そろった当日の速報だけ。速報で着順の無い馬を含む券種は外す。"
            f"期間 {e(days[0])} 〜 {e(days[-1])}。</p></div>")
    return panel("地方の回収率・的中率(参考)", "地方の判定が買い・少額のレース。中央とは合計しない", "",
                 note + f"<div class='tablewrap'>{_roi_rows(site_stats.aggregate(rec))}</div>"
                 f"<div class='body'><h3>競馬場別(総合)</h3></div><div class='tablewrap'>{_sub_table(by_track, '競馬場')}</div>"
                 f"<div class='body'><h3>週ごと(総合・参考)</h3></div><div class='tablewrap'>{weekly_html(rec)}</div>"  # phase127。物差しの列(phase145)は 10/31 にユーザーの指示で外した
                 f"<details class='more' style='margin:0 13px'><summary>全レース(見送りを含む)</summary>"
                 f"<div class='tablewrap'>{_roi_rows(site_stats.aggregate(recs))}</div></details>", " style='margin-top:14px'")


STATE_FILTER = ("結果待ち", "的中", "不的中", "返還", "取消", "結果未取得", "見送り", "結果あり", "中止", "日付不明")

TOP_JS = """<script>
(function(){
var $=function(id){return document.getElementById(id)};var meta=$('top-meta');if(!meta)return;
var built=meta.dataset.built,today=built,nowIso=meta.dataset.now;
try{var d=new Date();today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo'}).format(d);
nowIso=today+'T'+new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',hour:'2-digit',minute:'2-digit',hour12:false}).format(d)}catch(err){}
var sel={value:today},kind='all',all=function(q){return Array.prototype.slice.call(document.querySelectorAll(q))};
if(today>built){var md=function(s){return s.slice(5,7)+'/'+s.slice(8,10)};sel.value=built;var st=$('stale');st.hidden=false;
st.textContent='今日('+md(today)+')の情報はまだない(サイトは '+meta.dataset.at+' の生成)。下は '+md(built)+' の予想と結果';
var tg=$('day-tag');if(tg)tg.textContent=built}
// 同じ日で 10 時より後に 90 分を越えて作り直されていなければ、自動運用が止まっている恐れ(10〜23 時は少なくとも毎時 :20 に作り直す。2026-11-03)
else{var mm=function(s){return +s.slice(11,13)*60+ +s.slice(14,16)},gap=mm(nowIso)-mm(meta.dataset.now);
if(gap>90&&mm(nowIso)>=600){var sg=$('stale');sg.hidden=false;
sg.textContent='サイトが '+gap+' 分作り直されていない(最後 '+meta.dataset.at+')。自動運用(live_launcher)が止まっていないか確かめる'}}
function pick(d){var c=all('.feature[data-date="'+d+'"]'),s=null;
if(d===today){s=c.filter(function(x){return !x.dataset.post||x.dataset.post>nowIso})[0]||null}else{s=c[0]||null}
c.concat(all('.feature[data-date]')).forEach(function(x){x.hidden=x!==s});
var n=$('pick-none');n.hidden=!!s;
if(s){s.querySelector('.eyebrow').textContent=d===today?'NEXT PICK · 次に発走するおすすめ':'PICK · この日の最初のおすすめ';return}
// 中央のおすすめが無ければ、次に発走する地方の買い判定(暫定)。それも無ければその日の結果のまとめ(2026-10-26)
var hm=nowIso.slice(11,16),nx=d===today?all('#rec-list .race[data-region="nar"]').filter(function(x){return !x.hidden&&x.dataset.date===d&&x.dataset.state==='結果待ち'&&x.querySelector('.rtime').textContent>hm})[0]:null;
if(nx){var q=function(s){var x=nx.querySelector(s);return x?x.innerHTML:''},t=nx.querySelector('.rtime').textContent,
mins=(+t.slice(0,2)*60+ +t.slice(3,5))-(+hm.slice(0,2)*60+ +hm.slice(3,5));
n.innerHTML='<div class="eyebrow">NEXT PICK · 次の買い判定(地方・暫定)</div><h2>'+q('.rno')+' <span class="muted" style="font-size:14px">'+t+' 発走 · '+q('.rc-name')+'</span></h2>'
+q('.signal')+' <span class="cd">あと '+mins+'分</span><div class="horse">'+q('.rc-pick')+'</div><a class="btn" href="'+nx.getAttribute('href')+'">買い目とレース詳細へ →</a>';return}
var k=stats(d);n.innerHTML=k.done&&!k.wait?'<div class="eyebrow">TODAY · この日の結果</div><h2>買い判定は全部終わった</h2><p class="muted">'+k.done+'レース: 的中 '+k.hit+' · 不的中 '+k.miss+'(買い目A)</p><a class="btn" href="results.html">成績のページへ →</a>'
:'<div class="eyebrow">NEXT PICK</div><p class="muted">'+(c.length?'今日のおすすめはすべて発走済み':'今日のおすすめ(発走前の予想で「買い」「少額」)はない')+'</p>'}
function stats(d){var cs=all('#rec-list .race,#done-list .race').filter(function(x){return x.dataset.date===d&&!x.hidden}),
k={n:cs.length,wait:0,hit:0,miss:0,done:0};cs.forEach(function(x){var s=x.dataset.state;if(s==='結果待ち')k.wait++;else{k.done++;if(s==='的中')k.hit++;if(s==='不的中')k.miss++}});return k}
// 買い判定を「これから(結果待ち)」と「結果の出た物(新しい順・折りたたみ)」に分け、上に今日の集計を出す
function split(d){var cs=all('#rec-list .race,#done-list .race').sort(function(a,b){return a.querySelector('.rtime').textContent<b.querySelector('.rtime').textContent?-1:1}),
up=$('rec-list'),dl=$('done-list'),none=$('rec-none');
var hm=nowIso.slice(11,16),mm=function(t){return +t.slice(0,2)*60+ +t.slice(3,5)};
cs.forEach(function(x){if(x.dataset.state==='結果待ち'||x.dataset.date!==d)up.insertBefore(x,none);
var t=x.querySelector('.rtime').textContent,o=x.querySelector('.cd2');if(o)o.remove();
if(x.dataset.state==='結果待ち'&&d===today&&/^\\d\\d:\\d\\d$/.test(t)&&t>hm)x.querySelector('.rc-meta').insertAdjacentHTML('afterbegin','<span class="st st-wait cd2">発走まで '+(mm(t)-mm(hm))+'分</span>')});
cs.reverse().forEach(function(x){if(x.dataset.state!=='結果待ち'&&x.dataset.date===d)dl.appendChild(x)});
var k=stats(d),sk=all('#more .race').filter(function(x){return !x.hidden}).length;
$('up-h').textContent='これからの買い判定 '+k.wait+'レース';$('up-h').hidden=!k.wait&&k.done>0;
$('done-sum').textContent='結果の出た買い判定 '+k.done+'レース(的中 '+k.hit+' · 不的中 '+k.miss+')';$('done').hidden=!k.done;$('done').open=!k.wait;
var tile=function(l,v,s,c){return '<div class="stat"><label>'+l+'</label><strong'+(c?' class="'+c+'"':'')+'>'+v+'</strong><small>'+s+'</small></div>'};
$('today-stats').innerHTML=tile('買い判定',k.n,'見送り '+sk+'レース','plain')+tile('的中(買い目A)',k.hit,k.hit+k.miss?'的中率 '+Math.round(100*k.hit/(k.hit+k.miss))+'%':'まだ結果なし','')
+tile('不的中',k.miss,'返還・取消などは数えない','plain')+tile('結果待ち',k.wait,k.wait?'これから走るレースを含む':'全部終了','plain');
$('today-stats').hidden=!k.n&&!sk}  // その日のレースが 1 つも無ければ 0 のタイルを出さない(2026-11-03 の点検)
var trk='';
function apply(){var d=sel.value;
if(trk&&!all('.race').some(function(c){return c.dataset.date===d&&c.dataset.track===trk})){trk='';
all('.chips .filter').forEach(function(x){x.classList.toggle('active',!x.dataset.track)})}
var tr=trk,r=$('f-r').value,st=$('f-state').value,any=false;
var fit=function(x){return x.date===d&&(kind==='all'||kind===x.region)&&(!tr||x.track===tr)&&(!r||x.r===r)&&(!st||x.state===st)};
all('.race').forEach(function(c){var ok=fit(c.dataset);c.hidden=!ok;any=any||ok});
all('.alert').forEach(function(a){a.hidden=!fit(a.dataset)});
var shown=function(q){return all(q).filter(function(c){return !c.hidden}).length};
split(d);$('rec-none').hidden=shown('#rec-list .race,#done-list .race')>0;$('alert-none').hidden=shown('#alert-list .alert')>0;
var mn=shown('#more .race');$('more-n').textContent=mn+'レース';$('more').hidden=mn===0;
if($('banei-sec'))$('banei-sec').hidden=shown('#banei-sec .race')===0;
all('.chips .filter').forEach(function(b){b.hidden=!!b.dataset.track&&!all('.race').some(function(c){return c.dataset.date===d&&c.dataset.track===b.dataset.track})});
var narShown=all('.race[data-region="nar"]').some(function(c){return !c.hidden});
all('.race-note').forEach(function(n){n.hidden=!(n.dataset.date===d&&narShown)});
var total=all('.race').some(function(c){return c.dataset.date===d}),msg=false;
all('.empty[data-date]').forEach(function(p){var s=p.dataset.sec;
p.hidden=!(p.dataset.date===d&&(s==='all'||s===kind||(kind==='all'&&(s==='jra'||s==='nar'))));msg=msg||p.dataset.date===d});
$('nofit').hidden=any||!total;$('nodata').hidden=total||msg;
pick(d)}
all('.filter[data-filter]').forEach(function(b){b.addEventListener('click',function(){kind=b.dataset.filter;
all('.filter[data-filter]').forEach(function(x){x.classList.toggle('active',x===b)});apply()})});
all('.chips .filter').forEach(function(b){b.addEventListener('click',function(){trk=b.dataset.track;
all('.chips .filter').forEach(function(x){x.classList.toggle('active',x===b)});apply()})});
['f-r','f-state'].forEach(function(id){$(id).addEventListener('change',apply)});
apply()})();
</script>"""


def _sort_key(r) -> tuple:
    """発走時刻順(時刻のあるレース → 無いレースを場・R 順)。"""
    return (0 if r.get("post_time") else 1, r.get("post_time") or "", r["tcode"], r["r"])


def _adj(p) -> dict | None:
    return json.loads(p["jockey_adj_json"]) if p is not None and "jockey_adj_json" in p.keys() and p["jockey_adj_json"] else None


def upset_tag(top3) -> str:
    """荒れ・大荒れのタグ(Issue #20)。◎の3着内率を表示と同じ小数1桁の % に丸めて、30.0% 以下は大荒れ、40.0% 以下は荒れ。
    不明は出さない。◎の3着内率の目安で、レースが荒れる確率ではない(判定・買い目・集計には使わない)。"""
    if top3 is None:
        return ""
    try:
        v = round(float(top3) * 100, 1)
    except (TypeError, ValueError):
        return ""
    if v != v:  # NaN
        return ""
    title = "◎の3着内率が{}以下(目安。レースが荒れる確率ではない)"
    if v <= 30.0:
        return f"<span class='tag upset big' title='{title.format('30%')}'>大荒れ</span>"
    if v <= 40.0:
        return f"<span class='tag upset' title='{title.format('40%')}'>荒れ</span>"
    return ""


def race_card(c: dict, hide: str) -> str:
    """一覧のレースのカード(phase74 3章 2。表をやめて縦に積む)。1行目 場・R・発走と判定、2行目 レース名、3行目 ◎と荒れのタグ、
    結果の行(確定後、◎の着順を先に)、4行目 距離・頭数・状態。買い目の点数は出さない(Issue #18)。
    c の値は呼ぶ側で作る(HTML の部品は呼ぶ側でエスケープ済み)。"""
    region = {"jra": "<span class='tag'>中央</span>", "banei": "<span class='tag banei'>ばんえい</span>"}.get(c["region"], "<span class='tag nar'>地方</span>")
    pick = c["pick_html"] if c.get("pick_html") else (f"<b class='mark'>◎</b>{num_chip(c['top_num'], c.get('top_frame'))} <span>{e(c['top_name'] or '')}</span>"
            f"<span class='note'>{upset_tag(c.get('top3'))} 3着内率 {pct(c['top3'])}</span>") if c.get("top_num") or c.get("top_name") else "<span class='note'>予想なし</span>"
    meta = [e(x) for x in (c.get("course"), f"{c['heads']}頭" if c.get("heads") else None) if x]
    meta += [x for x in c.get("marks", []) if x]
    res_html = f"<div class='rc-res'>{c['result']}</div>" if c.get("result") else ""
    return (f"<a class='race' href='{e(c['href'])}' data-date='{e(c['date'])}' data-region='{c['region']}' data-track='{e(c['track'])}' "
            f"data-r='{c['r']}' data-rec='{1 if c.get('rec') else 0}' data-state='{e(c['state_key'])}'{hide}>"
            f"<div class='rc-top'><span class='rno'>{e(c['track'])} {c['r']}R</span><span class='rtime'>{e(c.get('post_time') or '—')}</span>{region}</div>"
            f"{c['signal']}<b class='rc-name'>{e(c['name'] or '')}</b><div class='rc-pick'>{pick}</div>"
            f"{res_html}"
            f"<div class='rc-meta'>{' · '.join(meta[:2])}{' ' if meta[2:] else ''}{' '.join(meta[2:])}</div></a>")


def race_row(r, hide: str, extra: list | None = None) -> str:
    """中央のレースのカード。注目は ◎(3着内率が最大)。危険な人気馬・騎手補正はタグで(参考)。"""
    a1 = r["a1"]
    p = a1[0] if a1 else None
    probs = json.loads(p["probs_json"]) if p else {}
    m, res = r["meta"], r["res"]
    order = ordered_probs(probs)
    num = frame = name = top3 = None
    if order:
        k, v = order[0]
        (num, frame), name, top3 = num_frame(m, res, k, v["name"]), v["name"], v.get("top3")
    danger = r.get("danger") or {}
    adj = _adj(p)
    marks = [state_tag(r["state"], with_note=False), src_mark(a1)]  # ◎の着順は結果の行に出す(2026-10-18)
    if danger:
        marks.append("<span class='tag warn'>⚠ 危険な人気馬(参考) "
                     + "、".join(e(str(horse_num(m, res, k, probs[k]["name"]) or "?")) + " " + e(probs[k]["name"]) for k in danger if k in probs)
                     + "</span>")
    if adj and adj.get("applied"):
        marks.append("<span class='tag blue'>騎手補正(参考) "
                     + "、".join(e(str(horse_num(m, res, x["horse"], x["name"] or "") or "?")) + " " + e(x["name"] or x["horse"])
                                for x in adj["applied"]) + "</span>")
    rec = is_recommended(r)
    return race_card({"href": f"race_{r['rid']}.html", "date": r["date"], "region": "jra", "track": r["track"], "r": r["r"], "rec": rec,
                      "state_key": r["state"]["key"], "post_time": r["post_time"][11:16] if r.get("post_time") else None,
                      "name": m["name"], "course": m["course"], "heads": m["head_count"], "signal": signal_tag(p),
                      "top_num": num, "top_frame": frame, "top_name": name, "top3": top3,
                      "marks": marks + (extra or []), "result": result_line(r, k if order else None, name)}, hide)


def hon_finish_text(finish, scratched: bool | None, found: bool) -> str:
    """◎の着順の文言(Issue #18)。推測で補わない: 結果の行に馬がいなければ「着順を確認できない」。
    着順なしは、取消・除外(単勝オッズなし)と競走中止など(オッズあり)を分け、見分けられなければ「着順なし」。"""
    if not found:
        return "着順を確認できない"
    if finish:
        return f"{finish}着"
    if scratched is True:
        return "取消・除外"
    if scratched is False:
        return "競走中止など"
    return "着順なし"


def result_parts(hon_html: str, top: list[tuple]) -> str:
    """結果の行の中身: ◎の着順(目立たせる)と 1〜3 着の馬番。top は (着順, 馬番, 枠) の並び。"""
    parts = [f"<span class='pl hon'><span class='lbl'>◎</span>{hon_html}</span>"] if hon_html else []
    ties = {f for f in (x[0] for x in top) if sum(1 for y in top if y[0] == f) > 1}  # 同着は「2着(同着)」(2026-10-26)
    parts += [f"<span class='pl'>{fin_badge(f).replace('着<', '着(同着)<') if f in ties else fin_badge(f)}{num_chip(n, fr)}</span>"
              for f, n, fr in top]
    return f"<span class='lbl'>結果</span>{''.join(parts)}" if parts else ""


def result_line(r, hon_key, hon_name) -> str:
    """一覧のカードの結果の行(2026-10-18、Issue #18): ◎の着順と、1〜3 着の馬番。結果が確定していなければ空(状態のタグが結果待ちなどを示す)。"""
    res = r["res"]
    if not res["done"]:
        return ""
    hon = ""
    if hon_name:
        v = finish_of(res, hon_key, hon_name)
        txt = hon_finish_text(v["finish"] if v else None, v.get("scratched") if v else None, v is not None)
        hon = f"<span class='fin{' f3' if v and v['finish'] in (1, 2, 3) else ''}'>{e(txt)}</span>"
    top = sorted((v for v in res["by_num"].values() if v.get("finish") in (1, 2, 3)), key=lambda v: (v["finish"], v.get("num") or 99))
    return result_parts(hon, [(v["finish"], v.get("num"), v.get("frame")) for v in top])


def alert_item(r, hide: str) -> str:
    """ホームの「危険な人気馬・騎手補正」の欄の1行(phase74 3章 1)。中央の、該当の馬がいるレースだけ。無ければ空。"""
    p = r["a1"][0] if r["a1"] else None
    probs = json.loads(p["probs_json"]) if p else {}
    m, res = r["meta"], r["res"]
    danger = r.get("danger") or {}
    adj = _adj(p)
    tags = []
    if danger:
        tags += [f"<span class='tag warn'>⚠ 危険な人気馬</span>{num_chip(*num_frame(m, res, k, probs[k]['name']))} {e(probs[k]['name'])}"
                 for k in danger if k in probs]
    if adj and adj.get("applied"):
        tags += [f"<span class='tag blue'>騎手補正</span>{num_chip(*num_frame(m, res, x['horse'], x['name'] or ''))} {e(x['name'] or x['horse'])}"
                 for x in adj["applied"]]  # 馬番の箱を付ける(2026-10-18)
    if not tags:
        return ""
    t = r["post_time"][11:16] if r.get("post_time") else "—"
    return (f"<a class='alert' href='race_{r['rid']}.html' data-date='{e(r['date'])}' data-region='jra' data-track='{e(r['track'])}' "
            f"data-r='{r['r']}' data-state='{e(r['state']['key'])}'{hide}><b>{e(r['track'])} {r['r']}R</b>"
            f"<span class='note'>{e(t)}</span>{' '.join(tags)}</a>")


def nar_row(c: dict, hide: str) -> str:
    """地方のレースのカード。判定・信頼度は地方の暫定の基準(phase68。「地方S」などと中央と区別する)。"""
    # 予想の状態は、普段どおり(予想あり)でないときだけ出す(phase74。発走後に作成・履歴の欠け・失敗など)
    status = f"<span class='warn'>{e(c['status_label'])}</span>" if c["status_warn"] else ""
    # 結果の行があるときは、状態のタグの注記(◎の着順)を重ねて出さない(中央と同じ。Issue #18)
    return race_card({**c, "region": "nar", "state_key": c["state"]["key"], "heads": c.get("heads"),
                      "signal": c.get("signal") or "<span class='signal skip'>判定なし</span>",
                      "marks": [state_tag(c["state"], with_note=not c.get("result")), status] + c.get("extra", [])}, hide)


def feature_card(r, hide: str) -> str:
    """モックの TODAY'S PICK の場所に、おすすめのレースの ◎ を出す(新しく1頭を選ぶことはしない。ユーザーの決定)。
    どのおすすめを出すかはページ内のスクリプトが決める(今日は次に発走するもの、ほかの日は最初のもの)。"""
    p = r["a1"][0]
    probs = json.loads(p["probs_json"])
    m, res = r["meta"], r["res"]
    k, v = ordered_probs(probs)[0]
    hm = m["horses"].get(v["name"], {})
    adj = _adj(p)
    adj_keys = {x["horse"] for x in adj["applied"]} if adj else set()
    post = r["post_time"][:16] if r.get("post_time") else ""
    sub = " · ".join(x for x in (m["course"], f"{m['head_count']}頭" if m["head_count"] else None,
                                 f"{post[11:16]} 発走" if post else "発走時刻は確認できない") if x)
    danger = r.get("danger") or {}
    dtxt = ("危険な人気馬(参考): " + "、".join(f"{horse_num(m, res, x, probs[x]['name']) or '?'} {probs[x]['name']}" for x in danger if x in probs)
            if danger else f"危険な人気馬: 判定できない({r['danger_reason']})" if r.get("danger_reason") else "危険な人気馬: 該当なし")
    jtxt = ("騎手補正(参考): " + "、".join(x["name"] or x["horse"] for x in adj["applied"]) if adj and adj.get("applied")
            else "騎手補正: 該当なし")
    n = len(bet_lines(p, probs, m, res))
    marks = ([("騎手補正(参考)", "adj")] if k in adj_keys else []) + ([("⚠ 危険な人気馬(参考)", "danger")] if k in danger else [])
    badge = "".join(f" <span class='signal {c}'>{t}</span>" for t, c in marks)
    return (f"<section class='feature' data-date='{e(r['date'])}' data-post='{e(post)}'{hide}>"
            f"<div class='ph' style='padding:0;border:0'><div class='eyebrow'>NEXT PICK · 次に発走するおすすめ</div>"
            f"{signal_tag(p)}</div><h2>{e(r['track'])} {r['r']}R<br>{e(m['name'] or '')}</h2><div class='muted'>{e(sub)}</div>"
            f"<div class='horse'>{num_box(hm.get('frame'), horse_num(m, res, k, v['name']))}<div><b>◎ {e(v['name'])}</b>"
            f"<small>{e(_who(hm))}</small>{badge}</div><div class='rate'>{pct(v.get('win'))}<small>推定勝率</small></div></div>"
            f"<p class='note'>{e(dtxt)} / {e(jtxt)}</p>"
            + (f"<p class='note'>本線の買い目(買い目A) {n}点・購入想定額 {n * 100:,}円</p>" if n else "")
            + f"<a class='btn' href='race_{r['rid']}.html'>予想根拠・全頭評価を見る →</a></section>")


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


def recent_review(by_date: dict) -> str:
    """直近の振り返り(UI 仕様 3.3): 結果のある最後の開催日の、結果状態ごとのレース数。"""
    ds = sorted((d for d, rs in by_date.items() if d != "日付不明" and any(r["res"]["done"] for r in rs)), reverse=True)
    if not ds:
        return "<section class='panel callout'><h3>直近の振り返り(中央)</h3><p>結果のある開催日はまだない</p></section>"
    d = ds[0]
    rs = by_date[d]
    cnt: dict[str, int] = {}
    for r in rs:
        cnt[r["state"]["key"]] = cnt.get(r["state"]["key"], 0) + 1
    parts = "・".join(f"{k} {cnt[k]}" for k in STATE_FILTER if cnt.get(k))
    return (f"<section class='panel callout'><h3>直近の振り返り(中央)</h3><p><a href='day_{d.replace('-', '')}.html'>{e(d)}</a> の "
            f"{len(rs)}レース: {e(parts)}</p><p>的中・不的中は本線の買い目(買い目A)。表示している予想(発走前、なければ一括)で数える</p></section>")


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
    rec_html, other_html, alerts, notes, feats, msgs = [], [], [], [], [], []
    for d in dates:
        hide = "" if d == today else " hidden"
        rows = sorted(by_date.get(d, []), key=_sort_key)
        recs = [r for r in rows if is_recommended(r)]
        ncs = sorted((c for c in nar_cards if c["date"] == d), key=lambda c: (0 if c["post_time"] else 1, c["post_time"] or "", c["track"], c["r"]))
        # 中央と地方を発走時刻の順に混ぜ、買い判定のレースを先に・残り(見送りなど)は折りたたみの中へ(phase74 3章 1)
        items = ([((r["post_time"] or "")[11:16] or "99:99", r["track"], r["r"], is_recommended(r), race_row(r, hide)) for r in rows]
                 + [(c["post_time"] or "99:99", c["track"], c["r"], bool(c.get("rec")), nar_row(c, hide)) for c in ncs])
        for t, _tr, _r, rec, h in sorted(items, key=lambda x: x[:3]):
            (rec_html if rec else other_html).append(h)
        banei_html += [race_card(c, hide) for c in sorted((c for c in banei_cards if c["date"] == d), key=lambda c: (c["post_time"] or "99:99", c["r"]))]
        alerts += [a for a in (alert_item(r, hide) for r in rows) if a]
        if ncs:
            notes.append(f"<details class='more race-note' data-date='{e(d)}'{hide}><summary>地方(暫定版・未承認モデル)について</summary>"
                         "<p class='note ex' style='margin:0 4px 10px'>地方のモデルは合否の判定の前(保留)。判定・信頼度は地方の暫定の基準"
                         "(「地方S」など。中央とは別)。検証期間では◎の3着内率は1番人気より低かった(<a href='nar_guide.html'>地方の見方</a>)</p></details>")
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
    races = (f"<div class='races'>{''.join(msgs)}<p class='empty' id='nofit' hidden>条件に合うレースなし</p>"
             f"<p class='empty' id='nodata' hidden>この日の情報はまだない</p>"
             # これからの買い判定を上に、結果の出たものは折りたたみへ(ページ内のスクリプトが振り分ける。2026-10-26)
             f"<h3 class='sec' id='up-h'>買い判定のレース</h3><div id='rec-list'>{''.join(rec_html)}"
             "<p class='empty' id='rec-none' hidden>この条件の買い判定(発走前の予想で「買い」「少額」)のレースはない</p></div>"
             "<details class='more' id='done' hidden><summary id='done-sum'>結果の出た買い判定</summary><div id='done-list'></div></details>"
             f"<h3 class='sec plain'>危険な人気馬・騎手補正(中央・参考)</h3><div id='alert-list'>{''.join(alerts)}"
             "<p class='empty' id='alert-none' hidden>該当なし</p></div>"
             f"<details class='more' id='more'><summary>そのほかのレース(見送りなど) <span id='more-n'></span></summary>{''.join(other_html)}</details>"
             + (f"<div id='banei-sec'><h3 class='sec plain' style='color:var(--amber)'>ばんえい(予想なし・参考)</h3>{''.join(banei_html)}</div>"
                if banei_html else "")
             + f"{''.join(notes)}</div>")
    listing = panel("今日のレース一覧", "買い判定のレースを先に。見送りなどは下の折りたたみの中。どれも発走時刻の順",
                    f"<span class='tag' id='day-tag'>{e(today)}(今日)</span>", filters + races, " id='races'")
    none_msg = "今日のおすすめ(発走前の予想で「買い」「少額」)はない"
    pick_none = (f"<section class='feature' id='pick-none'{' hidden' if has_default else ''}><div class='eyebrow'>NEXT PICK</div>"
                 f"<p class='muted'>{none_msg}</p></section>")
    aside = (f"<aside class='pick'>{''.join(feats)}{pick_none}{next_day_links(by_date, nar_cards, today)}"
             f"{status_html.replace(chr(39) + 'card' + chr(39), chr(39) + 'panel callout' + chr(39))}</aside>")
    # 過去の開催日・振り返り・成績の集計はホームに置かず、過去予想・成績のページへ(Issue #17・#19)
    days = ("<section class='panel callout' id='days' style='margin-top:14px'><h3>過去の予想</h3>"
            "<p>前の開催日の予想と結果は <a href='archive.html'>過去予想のページ →</a>(中央・地方の開催日の一覧)。"
            "地方だけの一覧は <a href='nar_index.html'>地方の予想 →</a>。"
            "成績の集計は <a href='results.html'>成績のページ →</a>。"
            "開発の経緯(phase ごとの結論と設計書)は <a href='phases.html'>記録のページ →</a></p></section>")  # phase219
    # 閲覧の日が生成の日より後なら、空にせず生成の日の一覧を出す(phase106 2。TOP_JS)
    body = (f"<div id='top-meta' data-built='{today}' data-now='{now.isoformat()[:16]}' data-at='{now.strftime('%m/%d %H:%M')}' hidden></div>"
            + "<div id='stale' class='card warn' hidden></div><div class='stats' id='today-stats'></div>"  # 今日の集計は TOP_JS が出す
            + f"<div class='grid'>{listing}{aside}</div>{days}{TOP_JS}")
    return page("KEIBA LAB 予想ホーム", body, fresh, active="home")


def prev_day_links(by_date: dict, nar_cards: list, day: str) -> str:
    """day より前で予想がある最後の開催日(中央・地方それぞれ)へのリンク。ホームが空のときに出す(phase106 2)。"""
    jra = sorted(d for d in by_date if d != "日付不明" and d < day)
    nar = sorted({c["date"] for c in nar_cards if c["date"] < day})
    links = []
    if jra:
        links.append(f"<a href='day_{jra[-1].replace('-', '')}.html'>中央 {e(jra[-1])} の予想と結果 →</a>")
    if nar:
        links.append(f"<a href='nar_day_{nar[-1].replace('-', '')}.html'>地方 {e(nar[-1])} の予想と結果 →</a>")
    return "".join(f"<br>{x}" for x in links)


def next_day_links(by_date: dict, nar_cards: list, today: str) -> str:
    """中央・地方それぞれの、今日より後で予想がある最初の開催日へのリンク(前日の夜に翌日の予想を見るため。Issue #17)。無ければ空。"""
    jra = sorted(d for d in by_date if d != "日付不明" and d > today)
    nar = sorted({c["date"] for c in nar_cards if c["date"] > today})
    links = []
    if jra:
        links.append(f"<a href='day_{jra[0].replace('-', '')}.html'><span class='tag'>中央</span> {e(jra[0])} の予想 →</a>")
    if nar:
        links.append(f"<a href='nar_day_{nar[0].replace('-', '')}.html'><span class='tag nar'>地方</span> {e(nar[0])} の予想 →</a>")
    if not links:
        return ""
    return "<section class='panel callout'><h3>次の開催日</h3>" + "".join(f"<p>{x}</p>" for x in links) + "</section>"


ROI_SCOPES = {"rec": "判定が買い・少額のレース", "all": "全レース(見送りを含む)"}
ROI_JS = """<script>
(function(){var ids=['r-src','r-scope','r-period'];if(!document.getElementById('r-src'))return;
function apply(){var k=ids.map(function(i){return document.getElementById(i).value}).join('|');
document.querySelectorAll('[data-view]').forEach(function(b){b.hidden=b.dataset.view!==k})}
ids.forEach(function(i){document.getElementById(i).addEventListener('change',apply)});apply()})();
</script>"""


def _roi_rows(agg: dict) -> str:
    import site_stats

    trs = []
    for bt in ("単勝", "複勝", "馬連", site_stats.TOTAL, "3連複", "3連単"):
        a = agg[bt]
        # 結果待ち(まだ走っていない・結果の取り込み前)は「外した」に並べず、表の下に件数だけ(phase74 追記)
        ex = "、".join(f"{k} {a['excluded'][k]}" for k in site_stats.EXCLUDED if a["excluded"].get(k) and k != "結果待ち")
        name = "<b>総合(単勝・複勝・馬連)</b>" if bt == site_stats.TOTAL else e(bt)
        sep = " style='border-top:2px solid var(--line)'" if bt == "3連複" else ""
        trs.append(f"<tr{sep}><td>{name}</td><td class='num'><b>{a['races']}</b></td><td class='num'>{a['points']}</td>"
                   f"<td class='num'>{a['stake']:,}円</td><td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td>"
                   f"<td class='num'>{a['hits']}</td><td class='num'>{pct(a['hit_rate'])}</td><td class='note'>{e(ex or '—')}</td></tr>")
    wait = max((agg[bt]["excluded"].get("結果待ち", 0) for bt in agg), default=0)
    return ("<table style='min-width:760px'><tr><th>券種</th><th>対象レース</th><th>点数</th><th>購入想定額</th><th>払戻額</th><th>回収率</th>"
            "<th>的中レース</th><th>的中率</th><th>集計から外したレース</th></tr>" + "".join(trs) + "</table>"
            + (f"<p class='note' style='margin:6px 14px'>まだ結果の無いレース(今日のこれから走るレースなど){wait}件は含まない。"
               "結果が出たら次のサイトの作り直しで入る。</p>" if wait else ""))


def _sub_table(groups: dict, label: str) -> str:
    """総合(単勝・複勝・馬連)を、競馬場別・判定別などに分けた表。"""
    import site_stats

    trs = []
    for g, recs in groups.items():
        a = site_stats.aggregate(recs)[site_stats.TOTAL]
        trs.append(f"<tr><td>{e(g)}</td><td class='num'><b>{a['races']}</b></td><td class='num'>{a['stake']:,}円</td>"
                   f"<td class='num'>{a['payout']:,}円</td><td class='num'><b>{pct(a['roi'])}</b></td><td class='num'>{a['hits']}</td>"
                   f"<td class='num'>{pct(a['hit_rate'])}</td></tr>")
    return (f"<table style='min-width:560px'><tr><th>{e(label)}</th><th>対象レース</th><th>購入想定額</th><th>払戻額</th><th>回収率</th><th>的中レース</th><th>的中率</th></tr>"
            + ("".join(trs) or "<tr><td colspan='7' class='note'>なし</td></tr>") + "</table>")


def roi_views(rows_all: list) -> dict:
    """(予想の種類, 範囲, 期間) → その条件のレースの記録。期間は全期間・確認期間・月別(Python で前もって分ける。phase62 2章)。"""
    periods = {"all": lambda d: True, "confirm": lambda d: d >= CONFIRM_FROM}
    for mth in sorted({r["date"][:7] for r in rows_all if r["date"] != "日付不明"}, reverse=True):
        periods[mth] = lambda d, mth=mth: d[:7] == mth
    views = {}
    for src in STATS_SOURCES:
        recs = [r["stats"][src] for r in rows_all if src in (r.get("stats") or {})]
        for scope in ROI_SCOPES:
            for pk, ok in periods.items():
                views[(src, scope, pk)] = [x for x in recs if ok(x["date"]) and (scope == "all" or x["verdict"] in ("買い", "少額"))]
    return views, list(periods)


def roi_section(rows_all: list) -> str:
    """回収率・的中率(UI 仕様 5.4 の固定ルール・参考)。中央だけ(地方は nar_roi_section)。モックの panel の形で出す。"""
    import site_stats

    views, periods = roi_views(rows_all)
    plabel = {"all": "全期間", "confirm": f"確認期間({CONFIRM_FROM}〜)"}
    sel = ("<div class='filters'>"
           "<select id='r-src' aria-label='予想の種類'>" + "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in STATS_SOURCES.items()) + "</select>"
           "<select id='r-scope' aria-label='範囲'>" + "".join(f"<option value='{k}'>{e(v)}</option>" for k, v in ROI_SCOPES.items()) + "</select>"
           "<select id='r-period' aria-label='期間'>" + "".join(f"<option value='{k}'>{e(plabel.get(k, k))}</option>" for k in periods) + "</select></div>")
    blocks = []
    for (src, scope, pk), recs in views.items():
        hide = "" if (src, scope, pk) == (next(iter(STATS_SOURCES)), "rec", "all") else " hidden"
        by_track: dict[str, list] = {}
        for x in sorted(recs, key=lambda x: x["rid"][4:6]):
            by_track.setdefault(x["track"], []).append(x)
        by_verdict: dict[str, list] = {}
        for x in views[(src, "all", pk)]:
            by_verdict.setdefault(x["verdict"], []).append(x)
        title = f"{STATS_SOURCES[src]} / {ROI_SCOPES[scope]} / {plabel.get(pk, pk)}"
        blocks.append(f"<div data-view='{src}|{scope}|{pk}'{hide}><div class='body'><p class='sub'>{e(title)}</p></div>"
                      f"<div class='tablewrap'>{_roi_rows(site_stats.aggregate(recs))}</div>"
                      f"<div class='body'><h3>競馬場別(総合)</h3></div><div class='tablewrap'>{_sub_table(by_track, '競馬場')}</div>"
                      f"<div class='body'><h3>判定別(総合・全レース)</h3></div><div class='tablewrap'>{_sub_table(by_verdict, '判定')}</div>"
                      f"<div class='body'><h3>週ごと(総合・参考)</h3></div><div class='tablewrap'>{weekly_html(recs)}</div></div>")  # phase127
    note = ("<div class='body'><p class='note ex'>印 ◎○▲△☆(3着内率の順)から決まった買い目を1点100円で買ったとして数える(実際の購入とは関係ない)。"
            "回収率 = 払戻額 ÷ 購入想定額、的中率 = 的中レース ÷ 対象レース(同じレースで複数の点が当たっても1)。"
            "総合は単勝・複勝・馬連の3つとも数えられるレースだけで、払戻と購入想定額を足して割る。3連複・3連単は別。"
            "結果待ち・結果未取得・返還・取消などは外して件数を出す(不的中にしない)。<b>確認期間の事前登録の主指標ではない</b>。"
            "対象レースが少ないうちは回収率のぶれが大きい。<a href='#guide'>定義</a></p>"
            "<p class='note ex'>中央だけ。地方は「地方の集計」の別の欄(参考)。</p></div>")
    return panel("中央の回収率・的中率(印の買い目の固定ルール・参考)", "予想の種類・範囲・期間を選ぶと表が変わる", "",
                 note + sel + "".join(blocks), " style='margin-top:14px'") + ROI_JS


GUIDE_JS = """<script>
(function(){function op(){if(location.hash==='#guide'){var g=document.getElementById('guide');if(g){g.open=true;g.scrollIntoView()}}}
window.addEventListener('hashchange',op);op()})();
</script>"""


def ci_words(c) -> str:
    """信頼区間のタイルの下に添える一言(2026-10-26)。0 をまたぐときは「差を確認できない」と書く。"""
    if c is None:
        return ""
    lo, hi = c[0] * 100, c[1] * 100
    if hi < 0:
        txt = f"本命の複勝率は1番人気より {-hi:.1f}〜{-lo:.1f}pt 低い"
    elif lo > 0:
        txt = f"本命の複勝率は1番人気より {lo:.1f}〜{hi:.1f}pt 高い"
    else:
        txt = "今のデータからは1番人気との差を確認できない"
    return f"<span class='plain-line' style='display:block'>{txt}</span>"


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
    return page("成績", body, fresh, active="results")


def guide_page(rules: dict, fresh) -> str:
    """旧「予想の見方」。中身は成績ページの下の「見方」に移した(古いリンクのための案内だけ)。"""
    body = (heading("HOW TO READ", "予想の見方", "見方は成績ページの下に移しました。")
            + "<p><a href='results.html#guide'>成績ページの「見方」へ →</a></p>")
    return page("予想の見方", body, fresh, active="results")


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
        ("結果・評価期間", "予想時点と結果確定後を分ける。成績は事前登録どおり一括の予想で数え、評価期間・対象数・指標の定義を明記する。"
                    "結果状態(上から順に最初に当たったもの): 結果待ち / 結果未取得 / 見送り / 買い目A 的中 / ◎取消 / 返還 / 払戻を確認できない / 買い目A 不的中。"
                    "取消・除外 = 着順も単勝オッズも無い馬(競走中止は含めない)。結果の無いレースを不的中にはしない。地方は「結果あり」「中止」だけ。"),
        ("3着内率と印", "3着内率: このレースを100回走ったら何回3着以内に入るか、というモデルの推定。勝率 ≦ 連対率 ≦ 3着内率で、全馬の合計はそれぞれ1・2・3。"
                   "◎○▲△☆ は3着内率の順の1〜5位(人気順ではない)。隣の馬と同じ値なら「同率」と添える(並びは決め直さない)。"
                   "本命の予想は A1、v2 は比較用(確認期間で採用を判定中)。"),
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
            "<p>中央: 普段の差は過去(2021年〜前日)から作る。後のレースに持ち越すかの前向きの判定は 2026-12-28 より後。"
            "地方: 検証中で確認できていない。どちらも予想の確率・判定・買い目には使っていない。</p>"
            "<p>前残り・差しなど前後の偏りは定義も検証も無いので出さない。レース詳細の「展開とバイアス」に、予想の隊列と内・中・外の帯の図を出す"
            "(帯は馬番の順の区分で、実際の進路ではない)。</p></section>")
    body = (heading("TRACK BIAS", "トラックバイアス", "当日の内外の偏り(参考・未確認)。レースごとの図はレース詳細の「展開とバイアス」に。") + "".join(blocks)
            + expl.replace("<section class='info'>", "<section class='info' style='margin-top:14px'>", 1))
    return page("トラックバイアス", body, fresh, active="trends")


STATUS_FILE = ROOT / "logs" / "live_launcher_status.json"


JOB_LABEL = {"jra_races": "中央のレース一覧の取得", "jra_morning": "中央の朝の予想", "jra_pre": "中央の発走前の予想",
             "jra_bias": "中央の内外の偏りの取得", "nar_predict": "地方の予想", "nar_pre": "地方の30分前の確かめ",
             "nar_bias": "地方の内外の偏りの取得", "weekend_batch": "週末の一括処理"}  # live_launcher の処理の名前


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
    warns = st.get("warnings") or []
    warn = "".join(f"<div class='warn'>{e(w)}</div>" for w in warns)
    t = st.get("updated_at") or ""
    when = f"{t[5:7]}/{t[8:10]} {t[11:16]}" if len(t) >= 16 else "時刻不明"
    # 折りたたみ(phase63 2.3)。閉じたまま、警告は 1 件目を処理の日本語の名前で見出しに出す(2026-10-26。元の文は中に)
    if warns:
        more = f"(ほか {len(warns) - 1} 件)" if len(warns) > 1 else ""
        title = f"<b class='warn'>⚠ {e(plain_warning(warns[0]))}{more}</b>"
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
