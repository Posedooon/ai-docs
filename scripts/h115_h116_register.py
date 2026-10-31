"""phase163 過去ブロック(中央 2014-06-07〜2019-12-28)の H115・H116 の登録(1 回。設計 v1.3 §9)。

ユーザーの承認「登録する」の後だけ:
  python scripts/h115_h116_register.py --version t10 --confirm 登録する

登録の中身(retro_common.register): HEAD・モジュールの sha・混入の一覧(race_id の sha)・JV-Link の保存先の一覧・この spec
(H115/H116 の SPEC、rules.py の sha、見込みの n、版の規則、経路)→ registration.json。その直後に TARGET の 2012〜2019 の
SR/SU/SH(SE_DATA)と LR/LU/FS(ES_DATA)をバイトのまま写し(data/raw/jravan/target_snapshot)、sha256 とサイズだけを登録に書く。
守り(retro_common.register): registration.json・keiba_jv_hist.db・写しの置き場が既にあれば止まる、固定するファイルに未コミットの変更があれば止まる。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from jvhist import retro_common as rc  # noqa: E402

import h115_s1_floor as h115  # noqa: E402
import h116_danger_retro as h116  # noqa: E402

CONFIRM = "登録する"


def build_spec() -> dict:
    return {"design": "reports/phase163_past_block_design.md v1.3 §9", "H115": h115.SPEC, "H116": h116.SPEC,
            "rules_sha": rc.sha(ROOT / "scripts/jvhist/rules.py"), "n_expected": {"H115": 700, "H116": 650},
            "version_rule": "T−10 版(0B41 の as_of)が主。backfill の後の counts で T−10 の欠けが 5% を超えれば確定版(SE の確定単勝)に替える(D14)",
            "block_source": "TARGET の手元 C:\\TFJV\\SE_DATA(RA・SE・HR 成績版)と ES_DATA(地方・海外の走)の写し target_snapshot から。JV-Link option 4 は予備",
            "families": {"H115": "(a) 片側 0.025", "H116": "(a) 片側 0.025"}}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", choices=rc.VERSIONS, default="t10")
    ap.add_argument("--confirm", default="")
    a = ap.parse_args(argv)
    if a.confirm != CONFIRM:
        raise SystemExit(f"承認の言葉が無い(--confirm {CONFIRM})。登録はユーザーの承認の後だけ")
    reg = rc.register(a.version, build_spec())
    out = {k: v for k, v in reg.items() if k not in ("spec", "mix", "jv_cache", "target_snapshot")}
    out["mix_n"] = reg["mix"]["n"]
    out["snapshot_files"] = reg["target_snapshot"]["n_files"]
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
