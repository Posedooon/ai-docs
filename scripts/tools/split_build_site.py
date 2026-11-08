"""phase251 split_build_site: scripts/build_site.py を機械で分ける(reports/phase251_build_site_split_design.md)。

- AST で最上位の文を順に切る。各文の範囲は「前の文の終わりの次の行から、この文の end_lineno まで」(前にある空行・
  コメント・節の見出し・デコレーターも一緒に運ぶ)。切った文字列を全部つなぐと元と 1 バイトも違わないことを確かめる。
- 行き先の表(DEST)にある名前の def・class・代入だけを、元の文字列のまま site_*.py に移す。表に無い名前と、import・
  try・if などの文は build_site に残す(後から足された札は安全側)。build_site は移した名前を全部読み込み直す
  (テスト・site_nar・site_banei の build_site.page などの呼び方を残す)。
- 移す文が使う最上位の名前を数え(最上位は AST、入れ子の関数・クラスは symtable。型の注釈は数えない)、出どころが
  (a) build_site の頭の import なら同じ import を行き先の頭に、(b) 別の行き先なら from site_xxx import、
  (c) build_site に残る物なら作るのをやめる、(d) 組み込みなら何もしない。逆向き(上の行き先から下へ)も止める。
- ほかに止める物: 同じ名前を行き先の違う文が束ねる、移す関数の global(同じ行き先に一緒に移り他から使われないときだけ可)、
  tests/ が build_site で差し替える名前を移す文が使う。
- 書き出しの後に各ファイルを compile し、子のプロセスで書き出し先の build_site を import して元と名前・型・関数の
  バイトコードが同じことを確かめる。

使い方(本体の scripts/ には書かない。入れ替えは設計 5 の手順で別に行う):
  uv run python scripts/tools/split_build_site.py --src scripts/build_site.py --check
  uv run python scripts/tools/split_build_site.py --src scripts/build_site.py --out logs/phase251_split
"""

from __future__ import annotations

import argparse
import ast
import builtins
import copy
import json
import os
import re
import subprocess
import symtable
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MARKER = "phase251 split_build_site"  # 道具が書いたファイルの印(書き出し先で上書きしてよいかの判定)
KEEP = "build_site"
ORDER = ("site_base", "site_html", "site_shape", "site_race", "site_results", "site_day", "site_trends", KEEP)  # 下ほど上に頼る
ROLES = {
    "site_base": "複数の行き先が使う定数と共有の物(パス・時刻・表示の定数・データの読み出し)",
    "site_html": "HTML の部品(見出し・数字・枠・馬番・着順の札・買い目の行など)",
    "site_shape": "展開の図・隊列・ペース・ハナ・坂・動き",
    "site_race": "レース詳細の部品と札(central_*・*_tags。坂路の札もここ)",
    "site_results": "的中・校正・回収率",
    "site_day": "日・トップ・過去・直前",
    "site_trends": "案内・偏り",
}

# 行き先の表(名前 → モジュール)。設計 2 章の分け方。表に無い名前は build_site に残る。
# 載せない物(build_site に残す。2026-11-09 の --check で決めた):
# - try の import(site_bets・site_reads・site_soon …)が束ねる名前と、try の中の CSS += で束ね直す CSS・それに頼る CSS_FILE。
#   これらを使う page・bias_badge・user_bet_card・user_read_card・glance_html・soon_page_html、page を呼ぶ
#   race_page・day_page・index_page・archive_page・results_page・guide_page・trends_page、bias_badge を呼ぶ
#   bias_live_section・pace_bias_section・bias_line(--allow-try の案なら動かせる。TRY_DEST)
# - テストが差し替える JRA_LIVE_DIR・LAUNCHER_DIR を使う race_meta・load_post_times・jra_schedule・graded_info・
#   pre_race_horses と、それを呼ぶ central_hana・empty_messages
DEST: dict[str, tuple[str, ...]] = {
    "site_base": (
        "ROOT", "CONFIRM_FROM", "CONFIRM_WEEKS", "KINDS", "TRACKS", "WAKU_COLORS", "MIN_HEAD_COUNT", "_DATA", "JST", "e",
        "SORT_JS", "HL_SORT", "NAV_ITEMS", "BOTTOM_NAV", "MINE_PAGES", "NAR_PAGES", "BUILT_JS", "PREV",
        "NAV_CENTRAL", "BUILT", "NETKEIBA_JRA", "NETKEIBA_NAR", "MARKS",
        "results", "X1Index", "course_distance", "popularity", "danger_horses", "danger_check", "DANGER_TITLE",
        "honmei", "finish_of", "horse_num", "num_frame", "nfkc",
        "pre_race_history", "_read_json", "_after", "is_recommended", "pick_shown",
        "STATS_SOURCES", "BIAS_FROM", "EXTRA_DB",
    ),
    "site_html": (
        "bottom_nav_item", "NEXT_JS", "heading", "stat", "panel", "pct", "waku",
        "num_chip", "fin_badge", "hl_row", "combo_html", "verdict_tag", "grade_class", "skip_reasons", "reason_text",
        "short_reason", "src_mark", "src_note", "odds_time", "bet_lines", "annotate_bet", "plan_b_section", "hit_tag",
        "_st", "state_tag", "jra_state", "honmei_result",
    ),
    "site_shape": (
        "PACE_ACC_FILE", "POS_GROUPS", "SIDE_LABEL", "_pace_acc", "replay_horses", "replay_race", "pos_group",
        "LANE_FILL", "LANE_FILL_DIRT", "LANE_PLAIN", "LANE_INK", "LANE_RAIL", "LANE_RAIL_INK", "LANE_ORDER",
        "course_direction", "lane_c", "bias_diagram",
        "HANA_DAYS", "hana_line", "pace_line", "favor_table", "favor_lines",
        "fprob_text", "flow_short", "flow_nums", "flow_lines", "shape_notes", "elevation_section", "formation_groups",
        "anim_html", "anim_details", "ADJ_PAST_CHECK", "jockey_adj_section",
    ),
    "site_race": (
        "netkeiba_link", "race_nav", "hm_label", "ordered_probs", "tie_flags", "signal_tag", "num_box", "_who",
        "pick_card", "reference_empty", "reference_card", "trial_section", "_graded_special",
        "graded_section", "graded_tags", "trial_tags", "central_signals", "_record_error", "signal_tags",
        "central_fade", "fade_tags", "central_unwon", "unwon_tags", "central_handicap", "handicap_tags",
        "central_hour_move", "hour_move_tags", "central_slope_fast", "slope_fast_tags",
        "central_train_kind", "train_kind_tags",  # 調教の種類の札(11/09 別の会話が足した。坂路の札と同じ形)
        "hour_move_missing", "jump_tags",
        "main_bets_panel", "history_info", "info_note", "mark_bets_section", "review_info",
        "MODEL_LABELS", "MODEL_JS", "model_compare_line",
        "_card_horses", "load_bias_live",
    ),
    "site_results": (
        "GRADE_ORDER", "plan_status", "grade_key", "plan_records", "RULE_LABEL", "calib_table",
        "AREA_JS", "area_block", "plan_calib_panel", "grade_hit_table", "grade_hit_panel", "stats_records",
        "weekly_html", "nar_roi_section",
        "ROI_SCOPES", "ROI_JS", "_roi_rows", "_sub_table", "roi_views", "roi_section", "ci_words",
    ),
    "site_day": (
        "today_day", "TOP_SUMMARY_ROI", "top_summary", "top_summary_nar",
        "SOON_HELPERS", "soon_helpers", "STATE_FILTER", "TOP_JS",
        "_sort_key", "_adj", "upset_tag", "race_card", "race_row", "hon_finish_text", "result_parts", "result_line",
        "alert_item", "nar_row", "feature_card", "recent_review",
        "prev_day_links", "next_day_links",
    ),
    "site_trends": (
        "GUIDE_JS", "guide_cards_html", "BIAS_DAYS", "bias_rows",
    ),
}

# 案(--allow-try のときだけ。既定では使わない): 頭の try の import(site_bets 等)と CSS の連なり(CSS・try の中の CSS +=・
# 説明を隠す CSS +=・CSS_FILE)を文のまま site_base に移すと、page・bias_badge とそれを呼ぶページの関数も動かせる。
# 設計 2 の「先頭の try の import は build_site に残す」を変えるので、ユーザーが決めた後だけ使う。DEST の上に重ねる
TRY_DEST: dict[str, tuple[str, ...]] = {
    "site_base": ("CSS", "site_bets", "BET_JS", "site_reads", "READ_JS", "site_soon", "site_banei", "site_phases", "site_ev",
                  "CSS_FILE"),
    "site_html": ("bias_badge", "page"),
    "site_shape": ("load_bias_live", "bias_live_section", "pace_bias_section"),
    "site_race": ("user_bet_card", "user_read_card", "SOON_HELPERS", "soon_helpers", "glance_html", "race_page"),
    "site_results": ("GUIDE_JS", "guide_cards_html", "results_page"),
    "site_day": ("day_page", "archive_page", "soon_page_html"),
    "site_trends": ("guide_page", "bias_line", "trends_page"),
}

BUILTINS = frozenset(dir(builtins))
OK_DUNDERS = frozenset({"__file__"})  # 行き先も同じ scripts/ にあるので Path(__file__).parents[1] は同じ所を指す


class SplitError(Exception):
    """道具の前提が崩れた(切り方・表・書き出し先)。"""


@dataclass
class Stmt:
    idx: int
    node: ast.stmt
    text: str  # 元の文字列(前の空行・コメント込み、改行も元のまま)
    start: int  # この文字列の最初の行(1 から)
    end: int
    kind: str  # doc・future・import・def・class・assign・other
    binds: frozenset[str]
    uses: frozenset[str]  # 実行時に使う最上位の名前(関数の中で遅れて使う物も)
    globals_: frozenset[str]  # 入れ子の関数の global 文の名前
    top_loads: frozenset[str]  # 最上位で(読み込みのときに)使う名前
    dest: str = KEEP

    @property
    def label(self) -> str:
        names = ", ".join(sorted(self.binds)) or self.kind
        return f"{names}({self.node.lineno} 行)"


@dataclass
class Problem:
    kind: str
    where: str
    name: str
    msg: str
    drop: frozenset[str]  # 表から外すと(build_site に残すと)この理由が消える名前

    def __str__(self) -> str:
        return f"[{self.kind}] {self.where}: {self.name} — {self.msg}"


@dataclass
class Plan:
    stmts: list[Stmt]
    tail: str
    nl: str
    table: dict[str, str]
    problems: list[Problem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    need_imports: dict[str, set[str]] = field(default_factory=dict)  # 行き先 → 頭の import から要る名前
    need_site: dict[str, dict[str, set[str]]] = field(default_factory=dict)  # 行き先 → {下の行き先: 名前}
    home: dict[str, str] = field(default_factory=dict)  # 最上位の名前 → それを束ねる文の行き先
    import_names: dict[str, int] = field(default_factory=dict)  # 頭の import が束ねる名前 → 文の番号
    path_idx: int | None = None  # sys.path を足す文の番号(これより後の import は src が要る)

    def moved(self, mod: str | None = None) -> list[Stmt]:
        return [s for s in self.stmts if s.dest != KEEP and (mod is None or s.dest == mod)]


def table_from(dest: dict[str, tuple[str, ...]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for mod, names in dest.items():
        if mod not in ORDER or mod == KEEP:
            raise SplitError(f"表の行き先が分からない: {mod}")
        for n in names:
            if n in out:
                raise SplitError(f"表で {n} が 2 か所にある({out[n]}・{mod})")
            out[n] = mod
    return out


# ---------------------------------------------------------------------------------------------------------------
# 切る・名前を数える


def split_lines(text: str) -> list[str]:
    """\\n で切る(\\r\\n は \\n で終わるのでそのまま)。Python の行番号と同じ数え方。"""
    if re.search(r"\r(?!\n)", text):
        raise SplitError("改行が \\r だけの所がある(行番号が合わない)")
    lines = re.findall(r"[^\n]*\n|[^\n]+\Z", text)
    if "".join(lines) != text:
        raise SplitError("行に切って戻すと元と違う")
    return lines


def _stored(target: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}


def module_binds(node: ast.stmt) -> frozenset[str]:
    """この最上位の文がモジュールの名前空間に束ねる名前(関数・クラス・ラムダ・内包表記の中には入らない)。"""
    out: set[str] = set()

    def walk(n: ast.AST) -> None:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
            return
        if isinstance(n, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            out.update(x.target.id for x in ast.walk(n) if isinstance(x, ast.NamedExpr) and isinstance(x.target, ast.Name))
            return
        if isinstance(n, ast.AnnAssign) and n.value is None:
            return  # 値の無い注釈は束ねない(from __future__ import annotations)
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            out.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                if a.name != "*":
                    out.add(a.asname or a.name.split(".")[0])
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
            out.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            out.add(n.rest)
        for c in ast.iter_child_nodes(n):
            walk(c)

    walk(node)
    return frozenset(out)


def strip_annotations(node: ast.stmt) -> ast.stmt:
    """型の注釈を消した写し(from __future__ import annotations で実行時には評価されないので数えない)。"""
    node = copy.deepcopy(node)
    for n in ast.walk(node):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            n.returns = None
        elif isinstance(n, ast.arg):
            n.annotation = None
        elif isinstance(n, ast.AnnAssign):
            n.annotation = ast.Constant("")
    return node


def top_loads(node: ast.stmt) -> frozenset[str]:
    """最上位(モジュールの読み込みのとき)に読む名前。関数の既定値・デコレーター・基底クラスは含め、本体は含めない。
    内包表記の変数は内包表記の中だけ(3.12 の symtable は内包表記を親に混ぜるので AST で数える)。"""
    out: set[str] = set()

    def walk(n: ast.AST, local: frozenset[str]) -> None:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            if not isinstance(n, ast.Lambda):
                for d in n.decorator_list:
                    walk(d, local)
            for d in [*n.args.defaults, *[x for x in n.args.kw_defaults if x is not None]]:
                walk(d, local)
            return
        if isinstance(n, ast.ClassDef):
            for d in [*n.decorator_list, *n.bases, *[k.value for k in n.keywords]]:
                walk(d, local)
            return
        if isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            inner = set(local)
            for i, g in enumerate(n.generators):
                walk(g.iter, local if i == 0 else frozenset(inner))
                inner |= _stored(g.target)
                for c in g.ifs:
                    walk(c, frozenset(inner))
            for x in ([n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt]):
                walk(x, frozenset(inner))
            return
        if isinstance(n, ast.Name):
            if isinstance(n.ctx, ast.Load) and n.id not in local:
                out.add(n.id)
            return
        for c in ast.iter_child_nodes(n):
            walk(c, local)

    walk(node, frozenset())
    return frozenset(out)


def nested_globals(node: ast.stmt) -> frozenset[str]:
    """入れ子の関数・クラス・ラムダ・生成式の中で、最上位の名前として使う物(symtable の is_global)。"""
    src = ast.unparse(ast.Module(body=[node], type_ignores=[]))
    out: set[str] = set()

    def rec(t: symtable.SymbolTable) -> None:
        for c in t.get_children():
            for s in c.get_symbols():
                if s.is_global() and (s.is_referenced() or s.is_assigned()):
                    out.add(s.get_name())
            rec(c)

    rec(symtable.symtable(src, "<stmt>", "exec"))
    return frozenset(out)


def declared_globals(node: ast.stmt) -> frozenset[str]:
    return frozenset(n for g in ast.walk(node) if isinstance(g, ast.Global) for n in g.names)


def _kind(i: int, node: ast.stmt) -> str:
    if i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
        return "doc"
    if isinstance(node, ast.ImportFrom) and node.module == "__future__":
        return "future"
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return "import"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return "def"
    if isinstance(node, ast.ClassDef):
        return "class"
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if all(isinstance(x, ast.Name) for t in targets for x in ([*t.elts] if isinstance(t, (ast.Tuple, ast.List)) else [t])):
            return "assign"
    return "other"


def cut(text: str) -> tuple[list[Stmt], str, str]:
    """最上位の文に切る。返り値は (文, 最後の文の後ろの文字列, 改行の形)。"""
    lines = split_lines(text)
    tree = ast.parse(text)
    stmts: list[Stmt] = []
    prev_end = 0
    for i, node in enumerate(tree.body):
        first = min([node.lineno, *[d.lineno for d in getattr(node, "decorator_list", [])]])
        if first <= prev_end:
            raise SplitError(f"{node.lineno} 行: 前の文と同じ行に始まる(; でつないだ文は切れない)")
        stripped = strip_annotations(node)
        tl = top_loads(stripped)
        stmts.append(Stmt(idx=i, node=node, text="".join(lines[prev_end:node.end_lineno]), start=prev_end + 1,
                          end=node.end_lineno, kind=_kind(i, node), binds=module_binds(node),
                          uses=tl | nested_globals(stripped), globals_=declared_globals(node), top_loads=tl))
        prev_end = node.end_lineno
    tail = "".join(lines[prev_end:])
    if "".join(s.text for s in stmts) + tail != text:
        raise SplitError("切った文字列をつなぐと元と違う")
    nl = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    return stmts, tail, nl


# ---------------------------------------------------------------------------------------------------------------
# テスト・他のモジュールが build_site をどう使うか


def scan_refs(paths: list[Path], mod: str = KEEP) -> tuple[dict[str, list[str]], set[str]]:
    """(差し替える名前 → 場所, 外から読む名前)。monkeypatch.setattr(bs, "X")・setattr("build_site.X")・
    mock.patch.object(bs, "X")・patch("build_site.X")・bs.X = ... を差し替え、bs.X と from build_site import X を読みとする。"""
    patched: dict[str, list[str]] = {}
    reads: set[str] = set()
    for p in paths:
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
            continue
        aliases = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == mod}
        aliases |= {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                    and isinstance(n.value.func, ast.Attribute) and n.value.func.attr == "import_module"
                    and n.value.args and isinstance(n.value.args[0], ast.Constant) and n.value.args[0].value == mod
                    for t in n.targets if isinstance(t, ast.Name)}

        def add(name: str, node: ast.AST) -> None:
            patched.setdefault(name, []).append(f"{p.name}:{node.lineno}")

        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module == mod:
                reads.update(a.name for a in n.names)
            elif isinstance(n, ast.Call):
                fn = n.func
                fname = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else None
                a0 = n.args[0] if n.args else None
                a1 = n.args[1] if len(n.args) > 1 else None
                if fname in ("setattr", "delattr", "object") and isinstance(a0, ast.Name) and a0.id in aliases \
                        and isinstance(a1, ast.Constant) and isinstance(a1.value, str):
                    add(a1.value, n)
                elif fname in ("setattr", "delattr", "patch") and isinstance(a0, ast.Constant) and isinstance(a0.value, str) \
                        and a0.value.startswith(mod + "."):
                    add(a0.value.split(".")[1], n)
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in aliases:
                if isinstance(n.ctx, (ast.Store, ast.Del)):
                    add(n.attr, n)
                else:
                    reads.add(n.attr)
    return patched, reads


def ref_paths(src: Path, tests: Path | None) -> tuple[list[Path], list[Path]]:
    """(tests の .py, scripts の .py)。tests/fixtures と道具・元の build_site・書き出した site_* は除く。"""
    tpaths = sorted(p for p in tests.rglob("*.py") if "fixtures" not in p.parts) if tests and tests.is_dir() else []
    own = {src.resolve()}
    spaths = sorted(p for p in src.parent.glob("*.py") if p.resolve() not in own and p.stem not in ORDER)
    return tpaths, spaths


# ---------------------------------------------------------------------------------------------------------------
# 行き先を決めて、止める理由を探す


def analyze(stmts: list[Stmt], tail: str, nl: str, table: dict[str, str], patched: dict[str, list[str]],
            ext_reads: set[str], allow_try: bool = False) -> Plan:
    plan = Plan(stmts=stmts, tail=tail, nl=nl, table=table)
    P = plan.problems
    for s in stmts:
        s.dest = KEEP
        if s.kind in ("def", "class", "assign") or (allow_try and isinstance(s.node, ast.Try)):
            dests = {table.get(n, KEEP) for n in s.binds}
            if len(dests) > 1:
                P.append(Problem("文が分かれる", s.label, ", ".join(sorted(s.binds)),
                                 f"1 つの文の名前の行き先が分かれる({', '.join(sorted(dests))})", s.binds & set(table)))
            elif dests:
                s.dest = dests.pop()
        if plan.path_idx is None and s.kind == "other" and "sys.path" in ast.unparse(s.node):
            plan.path_idx = s.idx
    # 名前ごとの出どころ
    binders: dict[str, list[Stmt]] = {}
    for s in stmts:
        for n in s.binds:
            binders.setdefault(n, []).append(s)
    for n, ss in binders.items():
        if all(s.kind in ("import", "future") for s in ss):
            plan.import_names[n] = ss[0].idx
            continue
        dests = {s.dest for s in ss}
        if any(s.kind in ("import", "future") for s in ss):
            dests.add(KEEP)
        if len(dests) > 1:
            other = [s for s in ss if s.dest == KEEP]
            P.append(Problem("束ね直し", other[0].label if other else ss[0].label, n,
                             f"同じ名前を行き先の違う文が束ねる({', '.join(s.label + '→' + s.dest for s in ss)})", frozenset({n})))
            plan.home[n] = KEEP
        else:
            plan.home[n] = dests.pop()
    missing = sorted(set(table) - set(binders))
    if missing:
        plan.notes.append(f"表にあって元に無い名前(無視する): {', '.join(missing)}")
    order = {m: i for i, m in enumerate(ORDER)}
    users: dict[str, set[str]] = {}  # 名前 → それを使う文の行き先
    for s in stmts:
        for n in s.uses:
            users.setdefault(n, set()).add(s.dest)
    for s in plan.moved():
        imp = plan.need_imports.setdefault(s.dest, set())
        site = plan.need_site.setdefault(s.dest, {})
        for n in sorted(s.uses):
            if n in plan.home:
                h = plan.home[n]
                if h == s.dest:
                    pass
                elif h == KEEP:
                    P.append(Problem("上向き", s.label, n, "build_site に残る名前を使う", s.binds))
                elif order[h] < order[s.dest]:
                    site.setdefault(h, set()).add(n)
                else:
                    P.append(Problem("逆向き", s.label, n, f"上の行き先 {h} の名前を使う({s.dest} → {h})", s.binds))
            elif n in plan.import_names:
                imp.add(n)
            elif n in BUILTINS:
                pass
            elif n in OK_DUNDERS:
                plan.notes.append(f"{s.label} は {n} を使う({s.dest}.py も scripts/ に置くので同じ所を指す)")
            else:
                P.append(Problem("出どころ不明", s.label, n, "最上位にも組み込みにも無い名前", s.binds))
            if n in patched:
                P.append(Problem("差し替え", s.label, n, f"テストが build_site.{n} を差し替える({', '.join(patched[n][:3])})", s.binds))
    for s in stmts:
        for g in sorted(s.globals_):
            h = plan.home.get(g, s.dest)
            if s.dest == KEEP:
                if h != KEEP:
                    P.append(Problem("global", s.label, g, f"build_site に残る関数が {h} に移る名前を global で束ね直す", frozenset({g})))
                continue
            others = sorted(users.get(g, set()) - {s.dest})
            if h != s.dest or others or g in ext_reads:
                why = (f"束ねる文の行き先が {h}" if h != s.dest else f"{', '.join(others)} からも使う" if others
                       else "外のモジュール・テストが build_site から読む")
                P.append(Problem("global", s.label, g, f"global で束ね直す名前が一緒に移れない({why})", s.binds))
    moved_names = {n for s in plan.moved() for n in s.binds}
    for s in stmts:
        if s.dest == KEEP and s.kind not in ("doc", "future") and s.top_loads & moved_names:
            plan.notes.append(f"build_site に残る {s.label} は読み込みのときに {', '.join(sorted(s.top_loads & moved_names))} を使う"
                              "(読み込み直しの後に置く)")
    return plan


def suggest(stmts: list[Stmt], tail: str, nl: str, table: dict[str, str], patched: dict[str, list[str]],
            ext_reads: set[str], allow_try: bool = False) -> tuple[list[str], Plan]:
    """止める理由が消えるまで、理由の名前を表から外す(build_site に残す方へ寄せる)。外した名前を返す。"""
    t = dict(table)
    removed: list[str] = []
    for _ in range(len(table) + 1):
        plan = analyze(stmts, tail, nl, t, patched, ext_reads, allow_try)
        drop = sorted({n for p in plan.problems for n in p.drop} & set(t), key=lambda n: ORDER.index(t[n]))
        if not drop:
            return removed, plan
        for n in drop:
            t.pop(n)
            removed.append(n)
    return removed, analyze(stmts, tail, nl, t, patched, ext_reads, allow_try)


# ---------------------------------------------------------------------------------------------------------------
# 書き出す文字列を作る


def _import_lines(plan: Plan, needed: set[str], after_path: bool) -> list[str]:
    lines = []
    for s in plan.stmts:
        late = plan.path_idx is not None and s.idx > plan.path_idx  # sys.path に src を足した後の import
        if s.kind != "import" or late != after_path:
            continue
        node = s.node
        if isinstance(node, ast.ImportFrom):
            al = [a for a in node.names if (a.asname or a.name) in needed]
            if al:
                lines.append(f"from {'.' * node.level}{node.module or ''} import "
                             + ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in al))
        else:
            for a in node.names:
                if (a.asname or a.name.split(".")[0]) in needed:
                    lines.append(f"import {a.name}" + (f" as {a.asname}" if a.asname else ""))
    return lines


def _site_block(plan: Plan, groups: dict[str, set[str]], noqa: bool) -> list[str]:
    pos = {n: s.idx for s in plan.stmts for n in s.binds}
    out = []
    for m in ORDER:
        if groups.get(m):
            out.append(f"from {m} import (" + ("  # noqa: F401" if noqa else ""))
            out += [f"    {n}," for n in sorted(groups[m], key=lambda n: (pos.get(n, 0), n))]
            out.append(")")
    return out


def render(plan: Plan, src_name: str = "scripts/build_site.py") -> dict[str, str]:
    """{モジュール名: 中身}。移した文と残した文は元の文字列のまま、頭だけ道具が書く。"""
    nl = plan.nl
    files: dict[str, str] = {}
    has_future = any(s.kind == "future" for s in plan.stmts)
    for m in ORDER[:-1]:
        body = plan.moved(m)
        if not body:
            continue
        need = set(plan.need_imports.get(m, set()))
        late = _import_lines(plan, need, after_path=True)
        if late:
            need |= {"sys", "Path"}  # src を sys.path に足すため
        early = _import_lines(plan, need, after_path=False)
        if late and not {"sys", "Path"} <= set(plan.import_names):
            raise SplitError("src を sys.path に足すための sys・Path が build_site の頭の import に無い")
        head = [f'"""{ROLES.get(m, m)}(phase251 で build_site.py から分けた)。', "",
                f"元は {src_name}。中身は変えず、最上位の文を元の順のまま移しただけ({MARKER} が作る)。",
                "build_site は移した名前を全部読み込み直すので build_site.<名前> の呼び方もそのまま使える。", '"""', ""]
        if has_future:
            head += ["from __future__ import annotations", ""]
        head += early
        if late:
            head += ["", 'if str(Path(__file__).resolve().parents[1] / "src") not in sys.path:  # build_site と同じ(src の keiba_ai を読む)',
                     '    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))', ""]
            head += [ln + "  # noqa: E402" for ln in late]
        site = _site_block(plan, plan.need_site.get(m, {}), noqa=False)
        if site:
            head += ([""] if early or late else []) + site
        text = nl.join(head) + nl
        if not body[0].text.startswith(("\n", "\r\n")):
            text += nl
        files[m] = text + "".join(s.text for s in body)
    # build_site: 残した文を元の順に、移した名前の読み込み直しを最初に使う所の前に
    kept = [s for s in plan.stmts if s.dest == KEEP]
    groups: dict[str, set[str]] = {}
    for s in plan.moved():
        groups.setdefault(s.dest, set()).update(s.binds)
    moved_names = {n for g in groups.values() for n in g}
    out = []
    placed = not groups
    for s in kept:
        if not placed and s.kind not in ("doc", "future") and (s.kind != "import" or s.uses & moved_names):
            block = ["", "# phase251: 下の名前は site_*.py に移した(中身は変えず移しただけ)。build_site.<名前> の呼び方を残すため全部読み込み直す"]
            out.append(nl.join(block + _site_block(plan, groups, noqa=True)) + nl)
            if not s.text.startswith(("\n", "\r\n")):
                out.append(nl)
            placed = True
        out.append(s.text)
    if not placed:
        raise SplitError("読み込み直しを置く所が無い")
    files[KEEP] = "".join(out) + plan.tail
    return files


def verify_texts(plan: Plan, files: dict[str, str], original: str) -> list[str]:
    """道具の中の確かめ: 抜け・重なり 0、つなぐと元と同じ、各ファイルが compile でき、移した・残した文の AST が元と同じ。"""
    errs = []
    idxs = sorted(s.idx for s in plan.stmts)
    if idxs != list(range(len(plan.stmts))):
        errs.append("文の番号に抜け・重なりがある")
    if "".join(s.text for s in sorted(plan.stmts, key=lambda s: s.idx)) + plan.tail != original:
        errs.append("残した物 + 移した物をつなぐと元と違う")
    for m, text in files.items():
        try:
            compile(text, f"{m}.py", "exec")
            tree = ast.parse(text)
        except SyntaxError as exc:
            errs.append(f"{m}.py を compile できない: {exc}")
            continue
        mine = [s for s in plan.stmts if s.dest == m]
        want = [ast.dump(s.node) for s in mine]
        if m == KEEP:  # 残した文の間に入るのは道具の書いた読み込み直し(from site_xxx import)だけ
            got = [ast.dump(n) for n in tree.body
                   if not (isinstance(n, ast.ImportFrom) and n.module in ORDER[:-1] and n.level == 0)]
        else:  # 道具の書いた頭(説明・import)の後ろは移した文だけ
            got = [ast.dump(n) for n in tree.body[len(tree.body) - len(want):]] if len(tree.body) >= len(want) else []
        if got != want:
            errs.append(f"{m}.py の文の並び・形が元と違う")
        cursor = 0
        for s in mine:
            j = text.find(s.text, cursor)
            if j < 0:
                errs.append(f"{m}.py に {s.label} の元の文字列がそのまま無い")
                break
            cursor = j + len(s.text)
    return errs


# ---------------------------------------------------------------------------------------------------------------
# 書き出し先で import して元と比べる(子のプロセス)

CHILD_CHECK = r'''
import dis, importlib.util, json, re, sys, types
from pathlib import Path, PurePath
out, src, expect = Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3])
sys.path[:0] = [str(out), str(src.parent)]
import build_site as new
spec = importlib.util.spec_from_file_location("_phase251_orig", src)
orig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(orig)
roots = {id(orig): src.resolve().parents[1], id(new): out.resolve().parent}
NULL_ONLY = set()  # 違いが NULL・メソッドの印だけだった関数

def same_code(a, b, top):
    # 命令・名前・定数・例外の表が同じ。LOAD_GLOBAL・LOAD_ATTR は名前だけ比べる(3.12 は import した名前の属性の呼び出しを
    # 「NULL を先に積む」形に組むので、from site_xxx import に変わると印の 1 ビットだけ変わる。呼ぶ物と順は同じ)
    if (a.co_names, a.co_varnames, a.co_freevars, a.co_cellvars, a.co_exceptiontable, a.co_flags, a.co_argcount,
            a.co_kwonlyargcount, a.co_posonlyargcount) != \
       (b.co_names, b.co_varnames, b.co_freevars, b.co_cellvars, b.co_exceptiontable, b.co_flags, b.co_argcount,
            b.co_kwonlyargcount, b.co_posonlyargcount):
        return False
    if len(a.co_consts) != len(b.co_consts):
        return False
    for x, y in zip(a.co_consts, b.co_consts):
        if isinstance(x, types.CodeType):
            if not isinstance(y, types.CodeType) or not same_code(x, y, top):
                return False
        elif type(x) is not type(y) or x != y:
            return False
    ia, ib = list(dis.get_instructions(a)), list(dis.get_instructions(b))
    if len(ia) != len(ib):
        return False
    for x, y in zip(ia, ib):
        if x.opname != y.opname or x.offset != y.offset:
            return False
        if x.opname in ("LOAD_GLOBAL", "LOAD_ATTR"):
            if x.argval != y.argval:
                return False
            if x.arg != y.arg:
                NULL_ONLY.add(top)
        elif isinstance(x.argval, types.CodeType):
            continue  # 上の co_consts で比べた
        elif x.arg != y.arg or type(x.argval) is not type(y.argval) or x.argval != y.argval:
            return False
    return True

def norm(v, root, depth=0):
    if depth > 6:
        return ("deep",)
    if isinstance(v, PurePath):
        try:
            return ("path", Path(v).resolve().relative_to(root).as_posix())
        except ValueError:
            return ("path", str(v))
    if isinstance(v, (list, tuple)):
        return (type(v).__name__, [norm(x, root, depth + 1) for x in v])
    if isinstance(v, (set, frozenset)):
        return (type(v).__name__, sorted(repr(norm(x, root, depth + 1)) for x in v))
    if isinstance(v, dict):
        return ("dict", [(repr(norm(k, root, depth + 1)), norm(x, root, depth + 1)) for k, x in v.items()])
    if isinstance(v, re.Pattern):
        return ("re", v.pattern, v.flags)
    if v is None or isinstance(v, (str, bytes, int, float, bool)):
        return v
    if isinstance(v, types.ModuleType):
        return ("module", v.__name__)
    if isinstance(v, types.FunctionType):
        return ("function", v.__qualname__)
    if callable(v):
        return ("callable", getattr(v, "__qualname__", type(v).__name__))
    return ("repr", type(v).__name__)

def names(m):
    return {k for k in vars(m) if not (k.startswith("__") and k.endswith("__"))}

diffs = []
a, b = names(orig), names(new)
if a - b:
    diffs.append(f"新しい build_site に無い名前: {sorted(a - b)}")
if b - a:
    diffs.append(f"新しい build_site だけにある名前: {sorted(b - a)}")
for k in sorted(a & b):
    x, y = getattr(orig, k), getattr(new, k)
    if type(x) is not type(y):
        diffs.append(f"{k}: 型が違う({type(x).__name__} / {type(y).__name__})")
    elif isinstance(x, types.FunctionType):
        if not same_code(x.__code__, y.__code__, k):
            diffs.append(f"{k}: 関数のバイトコードが違う")
        if norm(x.__defaults__, roots[id(orig)]) != norm(y.__defaults__, roots[id(new)]) or \
           norm(x.__kwdefaults__, roots[id(orig)]) != norm(y.__kwdefaults__, roots[id(new)]):
            diffs.append(f"{k}: 既定値が違う")
    elif isinstance(x, type):
        for mk, mv in vars(x).items():
            nv = vars(y).get(mk)
            if isinstance(mv, types.FunctionType) and not (isinstance(nv, types.FunctionType) and same_code(mv.__code__, nv.__code__, k)):
                diffs.append(f"{k}.{mk}: メソッドのバイトコードが違う")
    elif norm(x, roots[id(orig)]) != norm(y, roots[id(new)]):
        diffs.append(f"{k}: 値が違う")
    if k in expect:
        m = sys.modules.get(expect[k])
        if m is None or vars(m).get(k, object()) is not y:
            diffs.append(f"{k}: {expect[k]} から読み込み直していない")
    if isinstance(x, (types.FunctionType, type)) and x.__module__ == "_phase251_orig" and y.__module__ != expect.get(k, "build_site"):
        diffs.append(f"{k}: {expect.get(k, 'build_site')} にあるはずが {y.__module__} にある")
print(json.dumps({"ok": not diffs, "names": len(a), "moved": len(expect), "diffs": diffs[:50],
                  "null_only": sorted(NULL_ONLY), "build_site": new.__file__}, ensure_ascii=False))
'''


def child_check(out: Path, src: Path, expect: dict[str, str]) -> dict:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", CHILD_CHECK, str(out), str(src), json.dumps(expect, ensure_ascii=False)],
                       capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(out), timeout=300)
    if r.returncode != 0:
        return {"ok": False, "diffs": [f"import できない(終了 {r.returncode}): {(r.stderr or '').strip()[-1500:]}"]}
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "diffs": [f"子の出力を読めない: {r.stdout[-500:]} {r.stderr[-500:]}"]}


# ---------------------------------------------------------------------------------------------------------------


def default_table(allow_try: bool = False) -> dict[str, str]:
    t = table_from(DEST)
    if allow_try:
        t.update(table_from(TRY_DEST))
    return t


def make_plan(src: Path, tests: Path | None, table: dict[str, str] | None = None,
              allow_try: bool = False) -> tuple[Plan, str, dict[str, list[str]], set[str]]:
    original = src.read_bytes().decode("utf-8")
    stmts, tail, nl = cut(original)
    tpaths, spaths = ref_paths(src, tests)
    patched, treads = scan_refs(tpaths)
    _, sreads = scan_refs(spaths)
    reads = treads | sreads
    plan = analyze(stmts, tail, nl, default_table(allow_try) if table is None else table, patched, reads, allow_try)
    return plan, original, patched, reads


def guard_out(out: Path, src: Path) -> None:
    real = (ROOT / "scripts").resolve()
    o = out.resolve()
    if o == real or real in o.parents:
        raise SplitError(f"書き出し先が本体の scripts です: {out}(写しの場所か logs/ の下を指定する)")
    if o == src.resolve().parent:
        raise SplitError(f"書き出し先が元の build_site.py と同じフォルダです: {out}(--src は別の所の写しを指す)")


def write(plan: Plan, files: dict[str, str], out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    for m in files:
        p = out / f"{m}.py"
        if m != KEEP and p.exists() and MARKER not in p.read_bytes()[:600].decode("utf-8", "replace"):
            raise SplitError(f"{p} は道具が書いた物でないので上書きしない")
    written = []
    for m, text in files.items():
        p = out / f"{m}.py"
        p.write_bytes(text.encode("utf-8"))
        written.append(p)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, default=ROOT / "scripts" / "build_site.py")
    ap.add_argument("--out", type=Path, help="書き出し先(本体の scripts/ は不可)")
    ap.add_argument("--tests", type=Path, help="差し替えの名前を探す tests/(既定は --src の 2 つ上の tests)")
    ap.add_argument("--check", action="store_true", help="書かずに判定だけ")
    ap.add_argument("--allow-try", action="store_true",
                    help="案: 頭の try の import と CSS の連なりも site_base に移す(TRY_DEST。ユーザーが決めた後だけ)")
    a = ap.parse_args(argv)
    src = a.src.resolve()
    tests = a.tests or src.parents[1] / "tests"
    try:
        if not a.check:
            if a.out is None:
                raise SplitError("--out か --check を指定する")
            guard_out(a.out, src)
        plan, original, patched, reads = make_plan(src, tests, allow_try=a.allow_try)
    except SplitError as exc:
        print(f"止めた: {exc}")
        return 2
    print(f"元: {src}({original.count(chr(10))} 行・最上位の文 {len(plan.stmts)}・改行 {'CRLF' if plan.nl == chr(13) + chr(10) else 'LF'})"
          + ("  [案: --allow-try]" if a.allow_try else ""))
    print(f"テストが差し替える名前: {', '.join(sorted(patched)) or 'なし'}")
    for n in plan.notes:
        print(f"注: {n}")
    if plan.problems:
        print(f"止めた: 理由 {len(plan.problems)} 件(作らない)")
        for p in plan.problems:
            print(f"  {p}")
        removed, _ = suggest(plan.stmts, plan.tail, plan.nl, plan.table, patched, reads, a.allow_try)
        print(f"提案: 次の {len(removed)} 個を表から外す(build_site に残す)と通る: {', '.join(removed)}")
        return 1
    files = render(plan, "scripts/build_site.py")
    errs = verify_texts(plan, files, original)
    total = 0
    for m in ORDER:
        if m in files:
            n = files[m].count("\n")
            total += n
            k = len(plan.moved(m)) if m != KEEP else sum(1 for s in plan.stmts if s.dest == KEEP)
            print(f"  {m + '.py':<16} {n:>5} 行  文 {k:>3}" + ("(移した)" if m != KEEP else "(残した)"))
    print(f"  合計 {total} 行(元 {original.count(chr(10))} 行)")
    if errs:
        print("止めた: 道具の中の確かめで違いがある")
        for x in errs:
            print(f"  {x}")
        return 1
    print("道具の中の確かめ: 抜け・重なり 0、つなぐと元と同じ、全部 compile でき、文の AST が元と同じ")
    if a.check:
        return 0
    try:
        written = write(plan, files, a.out)
    except SplitError as exc:
        print(f"止めた: {exc}")
        return 2
    expect = {n: s.dest for s in plan.moved() for n in s.binds}
    res = child_check(a.out.resolve(), src, expect)
    print(f"書いた: {', '.join(p.name for p in written)} → {a.out}")
    if not res.get("ok"):
        print("子のプロセスの確かめで違いがある:")
        for x in res.get("diffs", []):
            print(f"  {x}")
        return 1
    print(f"子のプロセスの確かめ: import build_site が通り、名前 {res['names']} 個の型・値・関数のバイトコードが元と同じ"
          f"(移した {res['moved']} 個は site_* から読み込み直し)")
    if res.get("null_only"):
        print(f"  うち {len(res['null_only'])} 個の関数は import した名前の属性の呼び出しの組み方(NULL の印)だけ違う: "
              f"{', '.join(res['null_only'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
