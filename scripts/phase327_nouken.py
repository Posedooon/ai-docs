"""phase327 能力検査のタイムと門別の 2 歳の初出走(記述 A2。設計 `reports/phase327_nouken_design.md` 1・3 章)。

  uv run python scripts/phase327_nouken.py parse    # PDF → data/raw/nouken/rows.json(馬主・生産者は読まない)
  uv run python scripts/phase327_nouken.py counts   # 件数と門 G0〜G3(着順・オッズ・払戻は読まない)→ reports/phase327_logs/counts.json
  uv run python scripts/phase327_nouken.py run      # 1 回だけ → reports/phase327_logs/run.json・tables.md
  uv run python scripts/phase327_nouken.py all      # parse → counts → run(11/25 02:00 の 1 回だけのタスク)

counts と run は、22:30〜翌 6:00 で地方と中央の DB の書き手がいない時だけ動く。run は台帳 6 章に開始の行(この道具の
sha256 の頭 12 字)があり、出力が無く、counts の門を全部通った時だけ結果を読む。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

THIS = Path(__file__).resolve()
RAW = ROOT / "data" / "raw" / "nouken"
PDF_DIR = RAW / "hokkaido"
ROWS = RAW / "rows.json"
LOGS = ROOT / "reports" / "phase327_logs"
PARSE_COUNTS, COUNTS, OUT, TABLES_MD, LOG = (LOGS / "parse_counts.json", LOGS / "counts.json", LOGS / "run.json",
                                              LOGS / "tables.md", LOGS / "run.log")
LEDGER = ROOT / "reports" / "oos_ledger.md"
DEPS = ("scripts/phase327_nouken_fetch.py", "scripts/phase309_leading_jockey_switch.py", "scripts/phase274_trainer_jockey.py",
        "scripts/phase214_sale_price.py", "scripts/nar_jockey_track.py", "scripts/db_window_nar.py", "scripts/db_window.py")
RACE_WINDOW = ("2024-04-01", "2026-06-30")  # レース(門別の 2 歳の初出走)
NAR_LOAD = ("2023-10-01", "2026-06-30")     # 初出走を決める読み(地方の DB の最初の日から)
CENTRAL = ("2024-06-01", "2026-06-30")      # 中央で走った記録の有無だけ(horse_id と date)
SESSION_LAST = "20260630"                   # 使う能検の回の終わり(7/13〜10/19 は保存だけ)
# 2026 年度の 6/30 までの回(11/22 に成績のページの一覧で見た 15 回)。1 回でも欠けたら G0 で止める(reviewer 4 回目)
EXPECTED_2026 = ("20260312", "20260313", "20260319", "20260320", "20260326", "20260402", "20260409", "20260421", "20260428",
                 "20260504", "20260512", "20260519", "20260602", "20260616", "20260629")
MONBETSU = "30"
MIN_RUNNERS = 5
MIN_DAY = 9          # 同じ日・同じ距離の 2 歳の合格がこれ未満なら帯なし
G1_MIN, G2_MIN, G3_MAX = 0.95, 0.90, 0.05
N_BOOT, SEED = 2000, 0
JOURNALS = ("keiba_nar.db-journal", "keiba.db-journal")
WAIT_SEC, WAIT_MAX = 60, 60
MIN_FREE_GB = 3.0
COUNTS_TABLES = {"races": "race_id, date, track_code, head_count",
                 "entries": "race_id, horse_id, horse_name, sex_age, trainer_name"}
FORBIDDEN = {"finish_position", "time", "margin", "win_odds", "popularity", "passing_order", "final_3f",
             "combination", "payout_yen", "body_weight", "body_weight_diff"}
FAIL_WORDS = ("不合格", "タイムオーバー", "不良", "失格", "取消", "中止", "落馬", "除外")
SEX = {"牡", "牝", "セ", "セン", "騸"}
VARIANTS = str.maketrans({"髙": "高", "﨑": "崎", "檜": "桧", "邊": "辺", "邉": "辺", "齋": "斎", "齊": "斉", "濵": "浜",
                          "濱": "浜", "德": "徳", "櫻": "桜", "澤": "沢", "廣": "広", "嶋": "島", "槇": "槙"})
_TIME = re.compile(r"^(?:(\d)\.)?(\d{1,2})\.(\d)$")


class PageError(ValueError):
    """PDF の形が思っていた物と違う。"""


# ---- 文字 ----------------------------------------------------------------------------------------------------
def norm(s: str | None) -> str:
    """NFKC(全角の数字・英字を半角に)と空白の除き。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def norm_trainer(s: str | None) -> str:
    return norm(s).translate(VARIANTS)


def _subseq(a: str, b: str) -> bool:
    it = iter(b)
    return all(ch in it for ch in a)


def trainer_ok(pdf_name: str | None, db_name: str | None) -> bool:
    """略した名(例「五十冬」)の文字が、DB の名(例「五十嵐冬」「五十嵐冬樹」)に順に含まれるか(逆向きも見る)。"""
    a, b = norm_trainer(pdf_name), norm_trainer(db_name)
    return bool(a and b) and (_subseq(a, b) or _subseq(b, a))


def read_time(t: str) -> float | None:
    """「52.7」→ 52.7、「1.04.1」→ 64.1。読めなければ None(0 と読まない)。"""
    m = _TIME.match(norm(t))
    if not m:
        return None
    return (int(m.group(1)) * 60 if m.group(1) else 0) + int(m.group(2)) + int(m.group(3)) / 10


# ---- PDF → 位置つきの文字 → 組と馬 ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Cell:
    x: float
    y: float
    t: str


def _mul(m1, m2):
    """PDF の行列の積 m1 × m2([a b c d e f])。"""
    a, b, c, d, e, f = m1
    A, B, C, D, E, F = m2
    return [a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F]


def _hexstr(h: str) -> str:
    return bytes.fromhex(h).decode("utf-16-be", errors="replace")


def _to_unicode(font) -> tuple[dict[int, str], int] | None:
    """フォントの ToUnicode の表 → ({符号: 文字}, 符号のバイト数)。無ければ None。"""
    tu = font.get("/ToUnicode")
    if tu is None:
        return None
    data = tu.get_object().get_data().decode("latin-1")
    m: dict[int, str] = {}
    nb = 2
    for blk in re.findall(r"beginbfchar(.*?)endbfchar", data, re.S):
        for a, b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            m[int(a, 16)], nb = _hexstr(b), max(1, len(a) // 2)
    for blk in re.findall(r"beginbfrange(.*?)endbfrange", data, re.S):
        for a, b, arr in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]", blk, re.S):
            for i, h in enumerate(re.findall(r"<([0-9A-Fa-f]+)>", arr)):
                m[int(a, 16) + i] = _hexstr(h)
        for a, b, c in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
            lo, hi, base = int(a, 16), int(b, 16), _hexstr(c)
            nb = max(1, len(a) // 2)
            for k in range(lo, min(hi, lo + 65535) + 1):
                m[k] = base[:-1] + chr(ord(base[-1]) + k - lo) if base else ""
    return m, nb


def _codes(s, umap) -> list[tuple[int, str]]:
    """文字列の命令の中身 → [(符号, 文字)]。"""
    raw = getattr(s, "original_bytes", None)
    if raw is None:
        raw = bytes(s) if isinstance(s, (bytes, bytearray)) else str(s).encode("latin-1", errors="replace")
    if umap is None:
        return [(b, chr(b)) for b in raw]
    m, nb = umap
    return [(c, m.get(c, "?")) for c in (int.from_bytes(raw[i:i + nb], "big") for i in range(0, len(raw) - nb + 1, nb))]


def _decode(s, umap) -> str:
    return "".join(t for _, t in _codes(s, umap))


def _widths(font) -> tuple[dict[int, float], float]:
    """字の幅(1/1000 em)の表と既定の幅。CID の字体は /W と /DW、単純な字体は /FirstChar と /Widths。"""
    def obj(v):
        return v.get_object() if hasattr(v, "get_object") else v
    m: dict[int, float] = {}
    if font.get("/Subtype") == "/Type0" and "/DescendantFonts" in font:
        d = obj(obj(font["/DescendantFonts"])[0])
        dw = float(d.get("/DW", 1000))
        w = obj(d.get("/W")) or []
        i = 0
        while i < len(w):
            c, nxt = int(w[i]), obj(w[i + 1])
            if isinstance(nxt, list):
                for k, v in enumerate(nxt):
                    m[c + k] = float(v)
                i += 2
            else:
                for k in range(c, int(nxt) + 1):
                    m[k] = float(w[i + 2])
                i += 3
        return m, dw
    first = int(font.get("/FirstChar", 0))
    for k, v in enumerate(obj(font.get("/Widths")) or []):
        m[first + k] = float(v)
    return m, 500.0


TJ_GAP = 300  # TJ の中の、これより大きいすき間(1/1000 em)で欄を分ける(つながった欄は -1000〜-14000、字の間は -30 まで)


def extract_cells(pdf_bytes: bytes) -> list[list[Cell]]:
    """ページごとの (x, y, 文字)。文字を出す命令(Tj・TJ)を 1 つずつ読み、その時の文字の行列 × 描画の行列で位置を出す
    (pypdf の文字の取り出しは隣の欄をつなげることがあるので使わない。11/22 の 8/10・6/16 の PDF)。y は下から上へ増える。"""
    from pypdf import PdfReader
    from pypdf.generic import ContentStream
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page in reader.pages:
        res = page.get("/Resources")
        res = res.get_object() if res is not None else {}
        fonts = res.get("/Font", {})
        fonts = fonts.get_object() if hasattr(fonts, "get_object") else fonts
        umaps = {str(k): _to_unicode(v.get_object()) for k, v in fonts.items()}
        widths = {str(k): _widths(v.get_object()) for k, v in fonts.items()}
        cells: list[Cell] = []
        ctm, stack = [1, 0, 0, 1, 0, 0], []
        tm = tlm = [1, 0, 0, 1, 0, 0]
        umap, wmap, fsize, tc, th, leading = None, ({}, 1000.0), 0.0, 0.0, 1.0, 0.0

        def emit(txt: str, tx: float = 0.0) -> None:
            """文字の空間の (tx, 0) から始まる欄を 1 つ置く。"""
            t = norm(txt)
            if t:
                x, y = tx * tm[0] + tm[4], tx * tm[1] + tm[5]
                cells.append(Cell(ctm[0] * x + ctm[2] * y + ctm[4], ctm[1] * x + ctm[3] * y + ctm[5], t))

        def show_tj(items) -> None:
            """TJ の中を、大きなすき間で欄に分けて置く(字の幅とすき間を足して、分けた欄の始まりの位置を出す)。"""
            tx, start, buf = 0.0, 0.0, []
            for it in items:
                if isinstance(it, (int, float)):
                    if -float(it) >= TJ_GAP:
                        emit("".join(buf), start)
                        buf = []
                        tx += -float(it) / 1000 * fsize * th
                        start = tx
                    else:
                        tx += -float(it) / 1000 * fsize * th
                    continue
                for code, ch in _codes(it, umap):
                    buf.append(ch)
                    tx += (wmap[0].get(code, wmap[1]) / 1000 * fsize + tc) * th
            emit("".join(buf), start)

        for operands, op in ContentStream(page.get_contents(), reader).operations:
            o = op.decode() if isinstance(op, bytes) else str(op)
            if o == "q":
                stack.append(ctm)
            elif o == "Q":
                ctm = stack.pop() if stack else [1, 0, 0, 1, 0, 0]
            elif o == "cm":
                ctm = _mul([float(v) for v in operands], ctm)
            elif o == "BT":
                tm = tlm = [1, 0, 0, 1, 0, 0]
            elif o == "Tf":
                umap, wmap, fsize = umaps.get(str(operands[0])), widths.get(str(operands[0]), ({}, 1000.0)), float(operands[1])
            elif o == "Tc":
                tc = float(operands[0])
            elif o == "Tz":
                th = float(operands[0]) / 100
            elif o == "TL":
                leading = float(operands[0])
            elif o == "Tm":
                tm = tlm = [float(v) for v in operands]
            elif o in ("Td", "TD"):
                if o == "TD":
                    leading = -float(operands[1])
                tm = tlm = _mul([1, 0, 0, 1, float(operands[0]), float(operands[1])], tlm)
            elif o == "T*":
                tm = tlm = _mul([1, 0, 0, 1, 0, -leading], tlm)
            elif o == "Tj":
                emit(_decode(operands[0], umap))
            elif o == "TJ":
                show_tj(operands[0])
            elif o in ("'", '"'):
                tm = tlm = _mul([1, 0, 0, 1, 0, -leading], tlm)
                emit(_decode(operands[-1], umap))
        pages.append(cells)
    return pages


def _pick(cells, bx, ay, lo, hi, dylo, dyhi, pred=None):
    hits = [c for c in cells if lo <= c.x - bx <= hi and dylo <= c.y - ay <= dyhi and (pred is None or pred(c.t))]
    return min(hits, key=lambda c: (abs(c.y - ay - (dylo + dyhi) / 2), c.x)) if hits else None


def _isnum(t: str) -> bool:
    return t.isdigit()


HEAD_REL = {"品種": 114, "血統": 203, "騎手": 300, "調教師": 388}  # 2026-03-12 の形で、見出し「番」から各見出しまでの x の差


def block_scale(cells: list[Cell], b: Cell) -> float | None:
    """組の表の大きさ(2026-03-12 の形を 1 とした倍率)。日によって 1・0.85・0.64 倍などに縮む(11/22 の 25 本)。
    列の見出しが 1 つも見つからなければ None。"""
    rs = []
    for name, rel in HEAD_REL.items():
        hs = [c for c in cells if c.t == name and abs(c.y - b.y) <= 6 and 0 < c.x - b.x <= rel * 1.3]
        if hs:
            rs.append((min(hs, key=lambda c: c.x - b.x).x - b.x) / rel)
    return sorted(rs)[len(rs) // 2] if rs else None


def parse_page(cells: list[Cell]) -> list[dict]:
    """1 ページ → 組(左右 × 上下)。列は見出し「番」の位置からの x の差を表の倍率 s で直した物、馬は馬番の行を中心に
    上下の文字を集める(差は 2026-03-12 の形で測った値 × s)。組の入っていない空の枠は飛ばす。"""
    blocks = []
    for b in (c for c in cells if c.t == "番"):
        s = block_scale(cells, b)
        if s is None:
            raise PageError(f"列の見出しが無い(番 {b.x:.0f},{b.y:.0f})")
        labels = [c for c in cells if re.fullmatch(r"\d+R", c.t) and b.x - 12 * s <= c.x <= b.x + 6 * s and b.y < c.y <= b.y + 45 * s]
        if not labels:
            names = [c for c in cells if 10 * s <= c.x - b.x <= 105 * s and b.y - 60 * s < c.y < b.y - 20 * s and not _isnum(c.t)]
            if names:
                raise PageError(f"組の見出しが無い(番 {b.x:.0f},{b.y:.0f})")
            continue  # 組の入っていない空の枠
        blocks.append((b, min(labels, key=lambda c: c.y - b.y), s))
    heats = []
    for b, lab, s in blocks:
        yh = lab.y
        lower = max([l2.y for b2, l2, _ in blocks if abs(b2.x - b.x) < 50 * s and l2.y < yh], default=0.0)
        dist = _pick(cells, b.x, yh, 400 * s, 560 * s, -3 * s, 3 * s, lambda t: re.fullmatch(r"\d+m", t) is not None)
        od = _pick(cells, b.x, yh, 150 * s, 420 * s, -3 * s, 3 * s, lambda t: "." in t)
        otext = od.t if od else ""
        if dist is not None:
            distance = int(dist.t[:-1])
        else:  # 着順の並びと距離が 1 つの文字の命令に入っている日がある(例「...2.1.5.4.3800m」、6/16 など)
            m = re.fullmatch(r"(.*?)(1000|1200|800)m", otext)
            if not m:
                raise PageError(f"{lab.t} の距離が無い")
            otext, distance = m.group(1), int(m.group(2))
        order = [int(d) for d in re.findall(r"\d+", otext)]
        side = [c for c in cells if b.x - 45 * s <= c.x <= b.x + 565 * s and lower + 1 < c.y < b.y - 4 * s]
        anchors = sorted((c for c in side if re.fullmatch(r"\d{1,2}", c.t) and b.x - 4 * s <= c.x <= b.x + 9 * s), key=lambda c: -c.y)
        horses = []
        for a in anchors:
            def g(lo, hi, dl, dh, p=None, a=a):
                return _pick(side, b.x, a.y, lo * s, hi * s, dl * s, dh * s, p)
            name = g(10, 105, -2.6, 2.6, lambda t: not _isnum(t))
            if name is None:
                continue  # 空きの馬番
            tm = g(330, 380, -3.6, 3.6, lambda t: read_time(t) is not None)
            remark = " ".join(c.t for c in sorted(side, key=lambda c: -c.y)
                              if 480 * s <= c.x - b.x <= 550 * s and abs(c.y - a.y) <= 9 * s and c.t not in ("×", "✕", "✖"))
            fail_mark = any(c.t in ("×", "✕", "✖") and -45 * s <= c.x - b.x <= -5 * s and abs(c.y - a.y) <= 6 * s for c in side)
            age = g(134, 152, 4, 14, _isnum)
            sex = g(130, 152, -14, -4, lambda t: t in SEX)
            color = "".join(c.t for c in sorted(side, key=lambda c: -c.y)
                            if 152 * s <= c.x - b.x <= 168 * s and abs(c.y - a.y) <= 11 * s)
            sire = g(185, 300, 4, 14, lambda t: not _isnum(t) and t != "サラ")
            dam = g(185, 300, -14, -4, lambda t: not _isnum(t) and t != "サラ")
            time_s = read_time(tm.t) if tm else None
            if fail_mark or any(w in remark for w in FAIL_WORDS):
                status = "fail"
            elif time_s is None:
                status = "unknown"
            else:
                status = "pass"
            horses.append({"no": int(a.t), "name": name.t, "sex": sex.t if sex else None, "age": int(age.t) if age else None,
                           "color": color or None, "sire": sire.t if sire else None, "dam": dam.t if dam else None,
                           "weight": _val(g(266, 294, -2.6, 2.6, _isnum)), "jockey": _txt(g(292, 336, -2.6, 2.6, lambda t: not _isnum(t))),
                           "trainer": _txt(g(376, 406, -2.6, 2.6, lambda t: not _isnum(t))), "time_s": time_s,
                           "body": _val(g(418, 446, -2.6, 2.6, _isnum)), "remark": remark or None, "status": status})
        heats.append({"race_no": int(lab.t[:-1]), "distance": distance, "order": order, "horses": horses})
    return heats


def _val(c):
    return int(c.t) if c else None


def _txt(c):
    return c.t if c else None


def heat_agrees(heat: dict) -> bool | None:
    """着順の馬番の並びに沿って、合格の馬のタイムが遅くならないか(同タイムは可)。比べる馬が 2 頭未満なら None。"""
    t = {h["no"]: h["time_s"] for h in heat["horses"] if h["status"] == "pass"}
    seq = [t[n] for n in heat["order"] if n in t]
    if len(t) < 2:
        return None
    if len(seq) < len(t):
        return False  # 並びに無い合格の馬がいる
    return all(a <= b for a, b in zip(seq, seq[1:]))


def parse_pdf(pdf_bytes: bytes, day: str) -> dict:
    """1 日の全 R の成績表 → 組の並び。日付・組の番号が思っていた物と違えば PageError。"""
    pages = extract_cells(pdf_bytes)
    if not pages:
        raise PageError("ページが無い")
    got = None
    for c in pages[0]:
        m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", c.t)
        if m:
            got = f"{int(m.group(1)):04d}{int(m.group(2)):02d}{int(m.group(3)):02d}"
            break
    if got != day:
        raise PageError(f"PDF の日付 {got} がファイルの日 {day} と違う")
    wx = next((c.t for c in pages[0] if re.fullmatch(r"〔.+〕", c.t)), None)
    heats = [h for cells in pages for h in parse_page(cells)]
    nos = [h["race_no"] for h in heats]
    if not heats or len(set(nos)) != len(nos):
        raise PageError(f"組の番号が足りない・重なる: {sorted(nos)}")
    return {"day": day, "weather_going": wx, "heats": sorted(heats, key=lambda h: h["race_no"])}


def do_parse() -> dict:
    """保存済みの PDF を全部読み、馬の行(data/raw/nouken/rows.json)と件数(parse_counts.json、名前なし)を書く。"""
    rows, pdfs, bad, agree = [], {}, {}, Counter()
    for p in sorted(PDF_DIR.glob("*-00.pdf")):
        day = p.name[:8]
        body = p.read_bytes()
        pdfs[p.name] = hashlib.sha256(body).hexdigest()
        try:
            doc = parse_pdf(body, day)
        except PageError as exc:
            bad[p.name] = str(exc)
            continue
        for h in doc["heats"]:
            a = heat_agrees(h)
            agree["none" if a is None else str(a)] += 1
            rank = {n: i + 1 for i, n in enumerate(h["order"])}
            for x in h["horses"]:
                rows.append({"day": day, "race_no": h["race_no"], "distance": h["distance"], "heat_rank": rank.get(x["no"]),
                             "heat_agrees": a, **x})
    RAW.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"rows": rows, "pdfs": pdfs}, ensure_ascii=False).encode("utf-8")
    ROWS.write_bytes(data)
    out = {"pdfs": len(pdfs), "pdf_sha256": pdfs, "bad": bad, "rows": len(rows), "rows_sha256": hashlib.sha256(data).hexdigest(),
           "status": dict(Counter(r["status"] for r in rows)), "age2": sum(1 for r in rows if r["age"] == 2),
           "heats": dict(agree)}
    LOGS.mkdir(parents=True, exist_ok=True)
    PARSE_COUNTS.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---- counts(着順・オッズ・払戻は読まない) ----------------------------------------------------------------------
def g0_ok(pdf_names, bad_names) -> bool:
    """2026 の 6/30 までの 15 回の PDF が全部そろい、どれも読めたか(取得が途中で止まった・時間切れのときに run を使わない)。"""
    have = {p[:8] for p in pdf_names if p[:8] <= SESSION_LAST and p.startswith("2026")}
    bad = {p[:8] for p in bad_names if p.startswith("2026")}
    return have == set(EXPECTED_2026) and not (bad & set(EXPECTED_2026))


def check_tables(tables: dict[str, str]) -> None:
    """counts の読みに、結果の表・列が入っていたら止める(reviewer 3)。"""
    if "payouts" in tables:
        raise SystemExit("counts に payouts を渡さない")
    bad = sorted({c.strip() for cols in tables.values() for c in cols.split(",")} & FORBIDDEN)
    if bad:
        raise SystemExit(f"counts に結果の列を渡さない: {bad}")


@dataclass
class Cand:
    horse_id: str
    name: str
    date: str       # デビューの日 YYYY-MM-DD
    race_id: str
    trainer: str


def _age(sex_age: str | None) -> int | None:
    m = re.search(r"\d+", sex_age or "")
    return int(m.group()) if m else None


def debut_candidates(ents: list[tuple]) -> dict[str, Cand]:
    """ents = (race_id, date, track_code, head_count, horse_id, horse_name, sex_age, trainer_name)。
    地方で初めて走ったのが門別・窓の中・2 歳・5 頭以上の馬。窓の外の日のデビューは入れない。"""
    first: dict[str, tuple] = {}
    for e in ents:
        hid = (e[4] or "").strip()
        if hid and (hid not in first or (e[1], e[0]) < (first[hid][1], first[hid][0])):
            first[hid] = e
    out = {}
    for hid, e in first.items():
        if (str(e[2]) == MONBETSU and RACE_WINDOW[0] <= e[1] <= RACE_WINDOW[1] and _age(e[6]) == 2
                and (e[3] or 0) >= MIN_RUNNERS):
            out[hid] = Cand(hid, norm(e[5]), e[1], e[0], e[7] or "")
    return out


def jra_prior(rows: list[tuple], cands: dict[str, Cand]) -> set[str]:
    """rows = (horse_id, date) の中央の出走。2026-06-30 まで・デビューより前の物がある馬(転入として除く)。"""
    out = set()
    for hid, d in rows:
        c = cands.get(hid)
        if c and CENTRAL[0] <= d <= CENTRAL[1] and d < c.date:
            out.add(hid)
    return out


def load_central(cands: dict[str, Cand]) -> set[str]:
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        rows = conn.execute("SELECT e.horse_id, r.date FROM entries e JOIN races r ON r.race_id = e.race_id "
                            "WHERE r.date BETWEEN ? AND ? AND r.track_code BETWEEN '01' AND '10'", CENTRAL).fetchall()
    finally:
        conn.close()
    return jra_prior(rows, cands)


def used_rows(rows: list[dict]) -> list[dict]:
    """この run で使う能検の行: 2 歳・2026-06-30 までの回(7/13 以降の回は保存だけ)。"""
    return [r for r in rows if r.get("age") == 2 and r["day"] <= SESSION_LAST]


def match(cands: dict[str, Cand], rows: list[dict]) -> dict[str, tuple[str, dict | None]]:
    """馬ごとに (理由, 照らした行)。理由 = matched・行なし・同名 2 頭以上・不合格だけ・合否が読めない・調教師が合わない。"""
    by_name: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_name[norm(r["name"])].append(r)
    same = Counter((c.name, c.date[:4]) for c in cands.values())  # 同じ年にデビューした同名の馬
    out = {}
    for hid, c in cands.items():
        d8 = c.date.replace("-", "")
        rs = [r for r in by_name.get(c.name, []) if r["day"] < d8 and r["day"][:4] == d8[:4]]
        if not rs:
            out[hid] = ("行なし", None)
        elif same[(c.name, c.date[:4])] >= 2:
            out[hid] = ("同名 2 頭以上", None)
        else:
            ps = [r for r in rs if r["status"] == "pass"]
            if not ps:
                out[hid] = ("不合格だけ" if any(r["status"] == "fail" for r in rs) else "合否が読めない", None)
            else:
                last = max(ps, key=lambda r: (r["day"], r["race_no"]))
                out[hid] = ("matched", last) if trainer_ok(last.get("trainer"), c.trainer) else ("調教師が合わない", None)
    return out


def band_of_rows(rows: list[dict]) -> dict[tuple, str | None]:
    """(日, 組, 馬番) → 速い・中・遅い・None(帯なし)。同じ日・同じ距離の 2 歳の合格のタイムの順位(同タイムは平均の順位)。"""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        if r["status"] == "pass" and r["time_s"] is not None:
            groups[(r["day"], r["distance"])].append(r)
    out = {}
    for g in groups.values():
        n = len(g)
        ts = sorted(r["time_s"] for r in g)
        for r in g:
            lo, hi = ts.index(r["time_s"]), n - 1 - ts[::-1].index(r["time_s"])
            p = ((lo + hi) / 2 + 0.5) / n
            out[(r["day"], r["race_no"], r["no"])] = None if n < MIN_DAY else ("速い" if p < 1 / 3 else "遅い" if p >= 2 / 3 else "中")
    return out


def group_of(day: str) -> str:
    return {"2024": "2024 初日", "2025": "2025 初日"}.get(day[:4], "2026")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git_head() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def do_counts() -> tuple[dict, dict]:
    """件数と門。戻りは (counts, 中身) で、中身は run が使う(名前は counts.json に書かない)。"""
    from db_window_nar import load_window_nar
    check_tables(COUNTS_TABLES)
    pc = json.loads(PARSE_COUNTS.read_text(encoding="utf-8"))
    data = json.loads(ROWS.read_bytes())
    rows = used_rows(data["rows"])
    conn = load_window_nar(*NAR_LOAD, tables=COUNTS_TABLES)
    try:
        ents = conn.execute("SELECT e.race_id, r.date, r.track_code, r.head_count, e.horse_id, e.horse_name, e.sex_age, "
                            "e.trainer_name FROM entries e JOIN races r ON r.race_id = e.race_id").fetchall()
    finally:
        conn.close()
    cands = debut_candidates(ents)
    jra = load_central(cands)
    cands = {k: v for k, v in cands.items() if k not in jra}
    m = match(cands, rows)
    bands = band_of_rows(rows)
    reason = Counter(r for r, _ in m.values())
    used_pdfs = sorted(n for n in pc["pdf_sha256"] if n[:8] <= SESSION_LAST)
    bad_used = sorted(n for n in pc["bad"] if n[:8] <= SESSION_LAST)
    bad_2026 = [n for n in bad_used if n.startswith("2026")]
    heats = [r for r in rows]  # 組ごとの一致は行に写してある
    hk = {(r["day"], r["race_no"]): r["heat_agrees"] for r in heats}
    g1_n = [v for v in hk.values() if v is not None]
    g1 = sum(1 for v in g1_n if v) / len(g1_n) if g1_n else 0.0
    c26 = [hid for hid, c in cands.items() if "2026-04-01" <= c.date <= "2026-06-30"]
    g2 = sum(1 for hid in c26 if m[hid][0] != "行なし") / len(c26) if c26 else 0.0
    with_rows = [hid for hid in cands if m[hid][0] != "行なし"]
    g3 = sum(1 for hid in with_rows if m[hid][0] in ("同名 2 頭以上", "調教師が合わない")) / len(with_rows) if with_rows else 1.0
    matched = {hid: row for hid, (r, row) in m.items() if r == "matched"}
    band_n = Counter((group_of(row["day"]), bands.get((row["day"], row["race_no"], row["no"])) or "帯なし") for row in matched.values())
    gates = {"G0 2026 の 6/30 までの 15 回の PDF がそろい全部読めた": g0_ok(pc["pdf_sha256"], pc["bad"]) and not bad_2026,
             f"G1 組の並びとタイムの順 ≥ {G1_MIN}": g1 >= G1_MIN,
             f"G2 2026-04〜06 の初出走に能検の行 ≥ {G2_MIN}": g2 >= G2_MIN, f"G3 調教師が合わない・同名 ≤ {G3_MAX}": g3 <= G3_MAX}
    counts = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "git_head": git_head(), "tool_sha256": sha(THIS),
              "deps_sha256": {d: sha(ROOT / d) for d in DEPS}, "rows_sha256": pc["rows_sha256"],
              "pdfs_used": len(used_pdfs), "pdfs_used_by_year": dict(Counter(p[:4] for p in used_pdfs)),
              "pdfs_unreadable": pc["bad"], "rows_used_age2": len(rows),
              "rows_status": dict(Counter(r["status"] for r in rows)),
              "g1_heats": len(g1_n), "g1": round(g1, 4), "candidates": len(cands), "jra_excluded": len(jra),
              "candidates_by_year": dict(Counter(c.date[:4] for c in cands.values())),
              "c2026_apr_jun": len(c26), "g2": round(g2, 4), "with_rows": len(with_rows), "g3": round(g3, 4),
              "reasons": dict(reason), "matched_by_group_band": {f"{g}|{b}": n for (g, b), n in sorted(band_n.items())},
              "gates": gates, "all_gates": all(gates.values())}
    LOGS.mkdir(parents=True, exist_ok=True)
    COUNTS.write_text(json.dumps(counts, ensure_ascii=False, indent=1), encoding="utf-8")
    return counts, {"cands": cands, "match": m, "bands": bands}


# ---- run(1 回だけ。結果を読む) ------------------------------------------------------------------------------
def night_ok(now: time.struct_time) -> bool:
    m = now.tm_hour * 60 + now.tm_min
    return m >= 22 * 60 + 30 or m < 6 * 60


def free_gb() -> float:
    if sys.platform != "win32":
        return 99.0
    import ctypes

    class _M(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
    m = _M()
    m.dwLength = ctypes.sizeof(_M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2 ** 30


def busy() -> list[str]:
    why = [f"{j} がある(書き込み中)" for j in JOURNALS if (ROOT / j).exists()]
    g = free_gb()
    return why + ([f"空きメモリ {g:.1f} GB"] if g < MIN_FREE_GB else [])


def log(msg: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def guard_db_time() -> None:
    if not night_ok(time.localtime()):
        raise SystemExit("22:30〜翌 6:00 の外なので DB を読まない(昼は地方の DB に書き手がいる)")
    for i in range(WAIT_MAX + 1):
        why = busy()
        if not why:
            return
        log(f"待ち {i}: {'・'.join(why)}")
        if i == WAIT_MAX:
            raise SystemExit("書き手が止まらないので始めなかった")
        time.sleep(WAIT_SEC)


def block_diff(vals, grp, days, rng, n_boot: int = N_BOOT) -> dict:
    """grp が 1(a)と 0(b)の平均の差 a − b と、開催日の引き直しの 95% の幅。"""
    import numpy as np
    vals, grp = np.asarray(vals, float), np.asarray(grp, int)
    uniq, di = np.unique(np.asarray(days, dtype=object), return_inverse=True)
    a, b = grp == 1, grp == 0
    if a.sum() == 0 or b.sum() == 0:
        return {"n_a": int(a.sum()), "n_b": int(b.sum()), "diff": None}
    est = vals[a].mean() - vals[b].mean()
    out = []
    for _ in range(n_boot):
        w = np.bincount(rng.integers(0, len(uniq), len(uniq)), minlength=len(uniq))[di].astype(float)
        wa, wb = w * a, w * b
        if wa.sum() > 0 and wb.sum() > 0:
            out.append((wa * vals).sum() / wa.sum() - (wb * vals).sum() / wb.sum())
    lo, hi = (np.percentile(out, [2.5, 97.5]) if out else (np.nan, np.nan))
    return {"n_a": int(a.sum()), "n_b": int(b.sum()), "diff": float(est), "lo": float(lo), "hi": float(hi), "days": int(len(uniq))}


def reading(d: dict, a: str, b: str) -> str:
    if d.get("diff") is None:
        return "比べる馬がいない"
    if d["lo"] > 0:
        return f"{a}の方が見込みより 3着内に来る向き(幅が 0 を越えない)"
    if d["hi"] < 0:
        return f"{b}の方が見込みより 3着内に来る向き(幅が 0 を越えない)"
    return "今回のデータからは差を確認できない"


def do_run() -> dict:
    import numpy as np
    if OUT.exists():
        raise SystemExit("run.json がある(1 回だけ)")
    me = sha(THIS)
    if me[:12] not in LEDGER.read_text(encoding="utf-8"):
        raise SystemExit(f"台帳に開始の行が無い(この道具の sha256 {me[:12]}…)")
    guard_db_time()
    counts, inner = do_counts()
    if not counts["all_gates"]:
        log(f"門を通らなかったので run しない: {counts['gates']}")
        raise SystemExit("門を通らなかった(counts.json を見る)")
    log("門を通った。結果を読む")
    import phase309_leading_jockey_switch as p309
    rides, src = p309.load_nar(results=True)
    idx = {(r, h): i for i, (r, h) in enumerate(zip(rides.race, rides.horse))}
    cands, m, bands = inner["cands"], inner["match"], inner["bands"]
    drop = Counter()
    pop = []  # 窓の中の門別の 2 歳の初出走の全頭(人気の帯の平均と基準の行)
    for hid, c in cands.items():
        i = idx.get((c.race_id, hid))
        if i is None:
            drop["初めの出走が取消・除外"] += 1
            continue
        if not rides.big[i] or np.isnan(rides.e3[i]):
            drop["見込みなし"] += 1
            continue
        pop.append((hid, c, i))
    top3 = {hid: float(0 < rides.fin[i] <= 3) for hid, _, i in pop}
    resid = defaultdict(list)
    for hid, _, i in pop:
        resid[int(rides.band[i])].append(top3[hid] - rides.e3[i])
    band_mean = {b: float(np.mean(v)) for b, v in resid.items()}
    rec = []
    for hid, c, i in pop:
        reason, row = m[hid]
        if reason != "matched":
            continue
        b = bands.get((row["day"], row["race_no"], row["no"]))
        rec.append({"date": c.date, "group": group_of(row["day"]), "band": b, "heat1": None if row["heat_rank"] is None else int(row["heat_rank"] == 1),
                    "top3": top3[hid], "e3": float(rides.e3[i]), "ex": top3[hid] - float(rides.e3[i]) - band_mean[int(rides.band[i])],
                    "win": float(rides.fin[i] == 1), "ew": float(rides.ew[i]), "wret": float(rides.wret[i]), "pret": float(rides.pret[i])})
    rng = np.random.default_rng(SEED)

    def diff_of(rs, key_a, key_b, field="band"):
        sel = [r for r in rs if r[field] in (key_a, key_b)]
        return block_diff([r["ex"] for r in sel], [1 if r[field] == key_a else 0 for r in sel], [r["date"] for r in sel], rng)

    def describe(rs):
        if not rs:
            return {"n": 0}
        f = lambda k: [r[k] for r in rs]  # noqa: E731
        w = [x for x in f("wret") if not np.isnan(x)]
        p = [x for x in f("pret") if not np.isnan(x)]
        return {"n": len(rs), "top3": float(np.mean(f("top3"))), "e3": float(np.mean(f("e3"))), "ex_pt": float(np.mean(f("ex")) * 100),
                "win_ratio": float(sum(f("win")) / sum(f("ew"))) if sum(f("ew")) > 0 else None,
                "tan_roi": float(np.mean(w) * 100) if w else None, "fuku_roi": float(np.mean(p) * 100) if p else None}

    main = diff_of(rec, "速い", "遅い")
    res = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"), "counts": counts, "market": src.get("market"), "dropped": dict(drop),
        "population": len(pop), "matched_in_population": len(rec),
        "base_by_popularity": {p309.BAND_NAMES[b]: {"n": len(v), "actual_minus_e3_pt": float(np.mean(v) * 100)} for b, v in sorted(resid.items())},
        "by_band": {b: describe([r for r in rec if (r["band"] or "帯なし") == b]) for b in ("速い", "中", "遅い", "帯なし")},
        "main_fast_minus_slow": main, "main_reading": reading(main, "速い", "遅い"),
        "sub_a_heat1_minus_other": block_diff([r["ex"] for r in rec if r["heat1"] is not None], [r["heat1"] for r in rec if r["heat1"] is not None],
                                              [r["date"] for r in rec if r["heat1"] is not None], rng),
        "sub_b_by_group": {g: diff_of([r for r in rec if r["group"] == g], "速い", "遅い") for g in ("2024 初日", "2025 初日", "2026")},
        "tries": 3,
    }
    res["sub_a_reading"] = reading(res["sub_a_heat1_minus_other"], "組の 1 着", "それ以外")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    TABLES_MD.write_text(tables_md(res), encoding="utf-8")
    log(f"run 済み: 主 {main}")
    return res


def _pt(d: dict) -> str:
    if d.get("diff") is None:
        return f"(比べる馬がいない a {d.get('n_a')}・b {d.get('n_b')})"
    return f"{d['diff'] * 100:+.2f}pt [{d['lo'] * 100:+.2f}, {d['hi'] * 100:+.2f}](a {d['n_a']}・b {d['n_b']}、{d['days']} 日)"


def tables_md(res: dict) -> str:
    L = ["# phase327 能力検査のタイムと門別の 2 歳の初出走(run の表)", "",
         f"- 主(速い − 遅い の 3着内の超過): {_pt(res['main_fast_minus_slow'])} → {res['main_reading']}",
         f"- 副 (a) 組の 1 着 − それ以外: {_pt(res['sub_a_heat1_minus_other'])} → {res['sub_a_reading']}",
         "- 副 (b) 組ごとの 速い − 遅い: " + "・".join(f"{g} {_pt(d)}" for g, d in res["sub_b_by_group"].items()),
         f"- 試した本数 {res['tries']}。対象 {res['population']} 頭のうち照らせた馬 {res['matched_in_population']} 頭。外した理由 {res['dropped']}",
         "", "| 帯 | 頭 | 3着内率 | 見込み | 超過 pt | 勝ち 実際÷見込み | 単勝の回収率 | 複勝の回収率 |", "|---|---|---|---|---|---|---|---|"]
    def fmt(v, spec: str, tail: str = "") -> str:
        return "" if v is None else format(v, spec) + tail

    for b, d in res["by_band"].items():
        if d.get("n"):
            L.append(f"| {b} | {d['n']} | {d['top3']:.3f} | {d['e3']:.3f} | {d['ex_pt']:+.2f} | {fmt(d['win_ratio'], '.2f')} | "
                     f"{fmt(d['tan_roi'], '.1f', '%')} | {fmt(d['fuku_roi'], '.1f', '%')} |")
        else:
            L.append(f"| {b} | 0 | | | | | | |")
    L += ["", "基準の行(門別の 2 歳の初出走の全頭、人気の帯ごとの 実際 − 見込み):", "", "| 人気の帯 | 頭 | 実際 − 見込み pt |", "|---|---|---|"]
    L += [f"| {k} | {v['n']} | {v['actual_minus_e3_pt']:+.2f} |" for k, v in res["base_by_popularity"].items()]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("parse", "counts", "run", "all"))
    a = ap.parse_args(argv)
    if a.cmd in ("parse", "all"):
        pc = do_parse()
        log(f"parse: PDF {pc['pdfs']}・行 {pc['rows']}・読めない {len(pc['bad'])}")
    if a.cmd == "counts":
        guard_db_time()
        c, _ = do_counts()
        log(f"counts: 門 {c['gates']}")
    if a.cmd in ("run", "all"):
        do_run()
    return 0


if __name__ == "__main__":
    import no_window  # タスク(pythonw)から黒い窓を出さない

    no_window.install()
    try:
        sys.exit(main())
    except SystemExit as exc:
        if exc.code not in (0, None):
            log(f"止まった: {exc.code}")
        raise
