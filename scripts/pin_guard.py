"""phase188 固定のハッシュの見張り(reports/phase188_pin_guard_design.md)。

  python scripts/pin_guard.py check     今の作業ツリーを、動いている固定と全部比べる(合わなければ終了 1)
  python scripts/pin_guard.py staged    pre-commit から。このコミットで固定と合わなくなるパスがあれば止める(終了 1)

- 固定の元は DISCOVER で自動で集める。SOURCES にも DONE にも無い元は「未知の固定」として止める(新しい登録はここの表に足す)。
- 比べ方は各点検と同じ(raw = 生のバイト、lf = 改行を LF にそろえる)。tests/test_pin_guard.py で各点検の関数と判定が同じことを確かめる。
- staged で通すのは、(a) 固定の元も同じコミットで直されて新しい値と合うとき、(b) KEIBA_PIN_OK=パス,パス で名指ししたとき
  (ユーザーの明示の承認が要る。logs/pin_guard.log に 1 行残す)。前から合っていない固定は止めずに知らせるだけ。
- 標準のライブラリだけを使う(フックから速く呼ぶため)。forward_guard の SPECS だけは作業ツリーの forward_guard.py から読む。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "logs" / "pin_guard.log"
LEDGER = "reports/oos_ledger.md"
OK_ENV = "KEIBA_PIN_OK"

Pins = dict[str, list[tuple[str, str]]]  # パス → 認める (sha, 比べ方) の並び


def sha_raw(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_lf(b: bytes) -> str:
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()


CMP = {"raw": sha_raw, "lf": sha_lf}


def accepts(want: list[tuple[str, str]] | None, b: bytes | None) -> bool:
    return bool(want) and b is not None and any(CMP[how](b) == h for h, how in want)


# ---- 見る場所(作業ツリー・ステージ・HEAD) ------------------------------------------------------
def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True)


def _names(*args: str) -> set[str]:
    r = _git(*args)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} が使えない")
    return {n for n in r.stdout.decode("utf-8").split("\0") if n}


@dataclass
class View:
    names: set[str]
    load: Callable[[str], bytes | None]

    @staticmethod
    def worktree() -> "View":
        def load(rel: str) -> bytes | None:
            p = ROOT / rel
            return p.read_bytes() if p.is_file() else None
        return View(_names("ls-files", "-z", "--cached", "--others", "--exclude-standard"), load)

    @staticmethod
    def git(rev: str) -> "View":
        """rev = "" でステージ(index)、"HEAD" で HEAD。"""
        names = _names("ls-files", "-z", "--cached") if rev == "" else _names("ls-tree", "-r", "-z", "--name-only", rev)

        def load(rel: str) -> bytes | None:
            if rel not in names:
                return None
            r = _git("show", f"{rev}:{rel}")
            return r.stdout if r.returncode == 0 else None
        return View(names, load)

    def json(self, rel: str) -> dict | None:
        b = self.load(rel)
        return None if b is None else json.loads(b.decode("utf-8-sig"))


# ---- 読み方(各点検と同じ) ----------------------------------------------------------------------
def _put(out: Pins, items: dict, how: str, prefix: str = "") -> None:
    for k, h in (items or {}).items():
        out.setdefault(prefix + k, []).append((h, how))


def _freeze(sec: str):
    """model_freeze.json の main・display(weekend_batch.check_freeze・freeze_models.py と同じ生のバイト)。"""
    def read(v: View) -> Pins:
        r = (v.json("reports/model_freeze.json") or {}).get(sec) or {}
        out: Pins = {}
        _put(out, r.get("config_sha256"), "raw", "config/")
        _put(out, r.get("code_sha256"), "raw", "src/keiba_ai/")
        _put(out, r.get("scripts_sha256"), "raw", "scripts/")
        _put(out, r.get("regression_snapshot_sha256"), "raw")
        return out
    return read


def _hashes(rel: str):
    """phase95・96・107 の fixed.json の hashes(graded_candidates・graded_special の sha256_file と同じ LF にそろえる)。"""
    def read(v: View) -> Pins:
        out: Pins = {}
        _put(out, (v.json(rel) or {}).get("hashes"), "lf")
        return out
    return read


def _stage_b(v: View) -> Pins:
    """phase78 段 B の code_sha256(phase78_stage_b.py と同じ LF にそろえる、scripts/ の名前)。"""
    out: Pins = {}
    _put(out, (v.json("reports/phase78_logs/stage_b_fixed.json") or {}).get("code_sha256"), "lf", "scripts/")
    return out


def _registration(rel: str, how: str, keys=("modules", "fixed_files")):
    def read(v: View) -> Pins:
        d = v.json(rel) or {}
        out: Pins = {}
        for k in keys:
            _put(out, d.get(k), how)
        return out
    return read


def _latest(reg: str, prefix: str):
    """登録か、最後の rebase の modules・fixed_files(k1_forward・h113_forward の current_pins と同じ。副は対象外)。"""
    pat = re.compile(rf"reports/{prefix}_rebase_(\d+)\.json")

    def read(v: View) -> Pins:
        rb = sorted((int(m.group(1)), n) for n in v.names if (m := pat.fullmatch(n)))
        d = v.json(rb[-1][1] if rb else reg) or {}
        out: Pins = {}
        _put(out, d.get("modules"), "raw")
        _put(out, d.get("fixed_files"), "raw")
        return out
    return read


def _predict_modules(v: View) -> Pins:
    """T3 の基準(oddscap/modules.py の module_digest と同じ生のバイト)。"""
    out: Pins = {}
    for info in ((v.json("config/predict_modules.json") or {}).get("modules") or {}).values():
        out.setdefault(info["file"], []).append((info["sha256"], "raw"))
    return out


def _forward_guard(name: str):
    """forward_guard.SPECS の code(LF にそろえる)と files(生のバイト)。market_lore_check は phase134 G1 の版も認める。"""
    def read(v: View) -> Pins:
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import forward_guard as fg
        finally:
            sys.path.pop(0)
        spec = fg.SPECS[name]
        out: Pins = {}
        _put(out, spec["code"], "lf")
        _put(out, spec["files"], "raw")
        if fg.MLC in out:
            out[fg.MLC].append((fg.MLC_NOW_SHA, "lf"))
        return out
    return read


@dataclass
class Source:
    name: str
    stops: str  # 合わないと止まる物
    fix: str  # 直し方
    files: str  # 固定の元のファイルの正規表現(パスの全体)
    read: Callable[[View], Pins]


_KEEP = "固定の版に戻す"
SOURCES = [
    Source("凍結 main", "予想(凍結 main、確認期間)", "凍結の対象。戻す(変えるのは freeze_models.py と確認期間の数え直し・ユーザーの承認)",
           r"reports/model_freeze\.json", _freeze("main")),
    Source("凍結 display", "表示の凍結(model_freeze display)", "凍結の対象。戻す(変えるのは freeze_models.py・ユーザーの承認)",
           r"reports/model_freeze\.json", _freeze("display")),
    Source("phase107", "平場の影の記録(H076、data/shadow_special)", _KEEP + "(reports/phase107_logs/fixed.json)",
           r"reports/phase107_logs/fixed\.json", _hashes("reports/phase107_logs/fixed.json")),
    Source("phase96", "phase96 重賞特化の評価", _KEEP + "(reports/phase96_logs/fixed.json)",
           r"reports/phase96_logs/fixed\.json", _hashes("reports/phase96_logs/fixed.json")),
    Source("phase95", "phase95 重賞の候補の評価", _KEEP + "(reports/phase95_logs/fixed.json)",
           r"reports/phase95_logs/fixed\.json", _hashes("reports/phase95_logs/fixed.json")),
    Source("phase78 段 B", "phase78 段 B の判定", _KEEP + "(reports/phase78_logs/stage_b_fixed.json)",
           r"reports/phase78_logs/stage_b_fixed\.json", _stage_b),
    Source("K1(H106)", "K1 の counts・look", "phase150 設計の rebase(k1_forward.py rebase)で rebase_N を作り、同じコミットに入れる",
           r"reports/h106_(registration|rebase_\d+)\.json", _latest("reports/h106_registration.json", "h106")),
    Source("H113", "H113 の counts・look", "phase160 設計の rebase(h113_forward.py)で rebase_N を作り、同じコミットに入れる",
           r"reports/h113_(registration|rebase_\d+)\.json", _latest("reports/h113_registration.json", "h113")),
    Source("地方 v4", "地方 v4 の Forward", _KEEP + "(reports/nar_v4_registration.json)",
           r"reports/nar_v4_registration\.json", _registration("reports/nar_v4_registration.json", "raw")),
    Source("phase183", "地方の ◎ の複勝の前向き(phase183)", _KEEP + "(reports/phase183_logs/registration.json)",
           r"reports/phase183_logs/registration\.json", _registration("reports/phase183_logs/registration.json", "raw", ("modules",))),
    Source("phase193", "地方 v4 の look の副(phase193)", _KEEP + "(reports/phase193_logs/registration.json)",
           r"reports/phase193_logs/registration\.json", _registration("reports/phase193_logs/registration.json", "raw", ("modules",))),
    Source("phase205", "勘①(K1)の look の副(phase205)", _KEEP + "(reports/phase205_logs/registration.json)",
           r"reports/phase205_logs/registration\.json", _registration("reports/phase205_logs/registration.json", "raw", ("modules",))),
    Source("phase233", "来にくい人気薄の札の前向きの確かめ(phase233。config/unwon_fade.json と site_unwon などの sha)", _KEEP + "(reports/phase233_logs/registration.json)",
           r"reports/phase233_logs/registration\.json", _registration("reports/phase233_logs/registration.json", "raw", ("modules",))),
    Source("phase273", "地方の当日の偏り・オッズの動きの分析(phase273。nar_h028_29 の freeze・look。道具・設定と見立て 2 つの sha)",
           _KEEP + "(reports/phase273_logs/registration.json)",
           r"reports/phase273_logs/registration\.json", _registration("reports/phase273_logs/registration.json", "raw")),
    Source("phase272", "印の重なりの記録の突き合わせ(phase272。signal_join の run。道具 2 本と設定の sha)",
           _KEEP + "(reports/phase272_logs/registration.json)",
           r"reports/phase272_logs/registration\.json", _registration("reports/phase272_logs/registration.json", "raw")),
    Source("phase305", "地方の場の特徴の数字の足し引きの前向きの読み(phase305。nar_venue_shift の counts・report。設定 config/nar_venue_shift.json・部品・道具の sha)",
           _KEEP + "(reports/phase305_logs/registration.json。戻すとき = from を 2099-01-01 にするときは、ユーザーの指示で登録を DONE に移し台帳に 1 行)",
           r"reports/phase305_logs/registration\.json", _registration("reports/phase305_logs/registration.json", "raw")),
    Source("phase313", "地方の今日の馬場での実績の数字の足し引きの前向きの読み(phase313。nar_going_shift の counts・report。設定 config/nar_going_shift.json・部品・道具と phase305 の部品の sha)",
           _KEEP + "(reports/phase313_logs/registration.json。戻すとき = from を 2099-01-01 にするときは、ユーザーの指示で登録を DONE に移し台帳に 1 行)",
           r"reports/phase313_logs/registration\.json", _registration("reports/phase313_logs/registration.json", "raw")),
    Source("phase242 表", "直前の急落の表の道具(phase242 の report。道具の sha)", _KEEP + "(reports/phase242_logs/table_registration.json)",
           r"reports/phase242_logs/table_registration\.json", _registration("reports/phase242_logs/table_registration.json", "raw")),
    Source("v3", "中央 v3 の Forward(2027-04)", _KEEP + "(reports/v3_forward_registration.json)",
           r"reports/v3_forward_registration\.json", _registration("reports/v3_forward_registration.json", "lf")),
    Source("T3", "朝の予想の照合(T3)", "許可を取って config/predict_modules.json を作り直す(oddscap/modules.py)",
           r"config/predict_modules\.json", _predict_modules),
    Source("H003", "H003 の Forward(forward_guard)", _KEEP + "(scripts/forward_guard.py の SPECS)",
           r"scripts/forward_guard\.py", _forward_guard("h003")),
    Source("H009b", "H009b の Forward(forward_guard)", _KEEP + "(scripts/forward_guard.py の SPECS)",
           r"scripts/forward_guard\.py", _forward_guard("h009b")),
]
DONE = {  # 集めても止めない元(使い終わった・別の元が固定している)
    "reports/v3_forward_registration_20261025.json": "古い版(10/26 に登録し直した)",
    "reports/v3_forward_registration_20261026.json": "古い版(10/26 に登録し直した)",
    "reports/phase163_logs/registration.json": "11/02 に run 済み(H115・H116 の判定が済んだ)",
    "reports/h009b_logs/fixed_models.json": "モデルのファイル(git の外)の固定。このファイル自体は forward_guard の H009b が固定",
}
DISCOVER = [re.compile(p) for p in (r"reports/(.+/)?[^/]*fixed[^/]*\.json", r"reports/(.+/)?[^/]*registration[^/]*\.json",
                                     r"reports/[^/]*rebase_[^/]*\.json", r"reports/[^/]*model_freeze[^/]*\.json",
                                     r"config/predict_modules\.json")]
LEDGER_MARK = re.compile(r"\b([a-z0-9_]+_sha256)=")
KNOWN_MARKS: dict[str, str] = {}  # 台帳の *_sha256= の印 → 読む Source の名前(H014-T6 は登録の後に足す)


def unknown_sources(v: View) -> list[str]:
    known = [re.compile(s.files) for s in SOURCES]
    out = sorted(n for n in v.names if any(p.fullmatch(n) for p in DISCOVER)
                 and n not in DONE and not any(k.fullmatch(n) for k in known))
    led = v.load(LEDGER)
    if led:
        out += sorted({f"{LEDGER} の印 {m}" for m in LEDGER_MARK.findall(led.decode("utf-8", "replace")) if m not in KNOWN_MARKS})
    return out


# ---- check ------------------------------------------------------------------------------------
def check(v: View | None = None) -> list[dict]:
    """合わない固定の一覧 [{source, stops, fix, path, why}]。空なら全部一致。"""
    v = v or View.worktree()
    out = [{"source": "?", "stops": "(どの点検か決まっていない)", "fix": "pin_guard.py の SOURCES か DONE に足す", "path": n, "why": "未知の固定"}
           for n in unknown_sources(v)]
    for s in SOURCES:
        for p, want in sorted(s.read(v).items()):
            b = v.load(p)
            if not accepts(want, b):
                out.append({"source": s.name, "stops": s.stops, "fix": s.fix, "path": p, "why": "無い" if b is None else "合わない"})
    return out


def check_lines() -> list[str]:
    """live_launcher の警告用の短い行(「止まる物: パス」)。"""
    return [f"{x['stops']}: {x['path']}" for x in check()]


# ---- staged(pre-commit) -----------------------------------------------------------------------
def staged(env=None) -> tuple[int, list[str]]:
    """(終了コード, 出す行)。"""
    env = os.environ if env is None else env
    if _git("rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        return 0, []  # 最初のコミット
    changed = _names("diff", "--cached", "--name-only", "--no-renames", "-z")
    head, idx = View.git("HEAD"), View.git("")
    problems: list[dict] = []
    notes: list[str] = []
    unk_head = set(unknown_sources(head))
    for n in unknown_sources(idx):
        if n not in unk_head or n in changed:  # このコミットで増えた・変わった未知の元だけ止める(前からの物は check が毎日出す)
            problems.append({"stops": "(どの点検か決まっていない)", "fix": "pin_guard.py の SOURCES か DONE に足す", "path": n, "why": "未知の固定"})
    for s in SOURCES:
        ph, pi = s.read(head), s.read(idx)
        src_changed = any(re.fullmatch(s.files, n) for n in changed)
        paths = set(pi) | set(ph) if src_changed else (set(pi) | set(ph)) & changed
        for p in sorted(paths):
            if accepts(pi.get(p), idx.load(p)):
                continue  # ステージで合う(固定の元を同じコミットで直した場合も)
            if not accepts(ph.get(p), head.load(p)):
                notes.append(f"  (前から合っていない: {p} → {s.stops})")
                continue
            problems.append({"stops": s.stops, "fix": s.fix, "path": p, "why": "合わなくなる"})
    lines = []
    if not problems:
        return 0, (["pin_guard: 前から合っていない固定がある(このコミットでは止めない)"] + notes) if notes else []
    allowed = {x.strip() for x in env.get(OK_ENV, "").split(",") if x.strip()}
    named = all(x["path"] in allowed for x in problems)
    lines.append("pin_guard: このコミットで固定と合わなくなるファイルがある(phase188)")
    for x in problems:
        lines.append(f"  - {x['path']}({x['why']})→ 止まる物: {x['stops']}。直し方: {x['fix']}")
    lines += notes
    if named:
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOG.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {OK_ENV} で通した: "
                        f"{', '.join(x['path'] for x in problems)}\n")
        except OSError:
            pass
        lines.append(f"{OK_ENV} で名指しされたので通す(ユーザーの明示の承認が要る変更。logs/pin_guard.log に残した)")
        return 0, lines
    lines.append(f"止めた。通すのは、固定の元を同じコミットで直したときか、ユーザーの明示の承認を得て {OK_ENV}=パス,パス を付けたときだけ")
    return 1, lines


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    cmd = argv[1] if len(argv) > 1 else "check"
    if cmd == "staged":
        rc, lines = staged()
        if lines:
            print("\n".join(lines))
        return rc
    if cmd == "check":
        bad = check()
        for x in bad:
            print(f"{x['why']}: {x['path']} → 止まる物: {x['stops']}。直し方: {x['fix']}")
        print(f"pin_guard check: {'合わない ' + str(len(bad)) + ' 件' if bad else '全部一致'}")
        return 1 if bad else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
