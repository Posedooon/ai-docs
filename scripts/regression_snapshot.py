"""本命の予想の回帰確認(phase13 5.6)。保存済みの出馬表で predict_race を実行し、A1・v2 の勝率・連対率・3着内率、
推奨買い目(A)、見送り判断を JSON に保存する。変更の前後で出力が完全に一致することを確かめる。DB は読み取りのみ・ネットワークなし。

使い方: python scripts/regression_snapshot.py 出力.json [比較元.json]
"""
import json
import sqlite3
import sys
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keiba_ai import cli  # noqa: E402
from keiba_ai.cache import TwoStageCache  # noqa: E402
from keiba_ai.model_v2 import load_artifact  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "regression"
CASES = [("202605021211", "2026-05-31")]  # 2026 日本ダービー(保存済みの出馬表)


class _Fetcher:
    def __init__(self, html: str):
        self.html = html

    def get(self, url):
        return type("R", (), {"text": self.html})()


def _plain(obj):
    if is_dataclass(obj):
        return _plain(asdict(obj))
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def snapshot() -> dict:
    conn = sqlite3.connect(f"file:{(ROOT / 'keiba.db').as_posix()}?mode=ro", uri=True)
    art = load_artifact()
    out = {}
    for rid, as_of in CASES:
        html = (FIXTURES / f"shutuba_{rid}.html").read_text(encoding="utf-8")
        for label, model in (("a1", art), ("v2", replace(art, adopted=True))):
            _res, pred = cli.predict_race(rid, _Fetcher(html), TwoStageCache(sqlite3.connect(":memory:")), conn,
                                          auto_fetch_odds=False, as_of=as_of, model_v2=model)
            fp = pred.finish
            out[f"{rid}/{label}"] = {"win": fp.win, "top2": fp.top2, "top3": fp.top3,
                                     "plan_a": _plain(pred.plan_a), "skip": _plain(pred.skip_decision)}
    return out


def main() -> None:
    snap = snapshot()
    Path(sys.argv[1]).write_text(json.dumps(snap, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    if len(sys.argv) > 2:
        before = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        same = json.loads(json.dumps(snap, ensure_ascii=False, sort_keys=True)) == before
        print("一致" if same else "不一致")
        sys.exit(0 if same else 1)
    print("保存しました")


if __name__ == "__main__":
    main()
