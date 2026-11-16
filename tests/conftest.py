import itertools
import sqlite3
import sys
from pathlib import Path

import pytest

# scripts/ のモジュールをテストから import できるように、ここで 1 回だけ差し込む(phase213。
# 以前は各テストのファイルの先頭で差し込んでいた。keiba_ai は editable で入っているので src は要らない)
_SCRIPTS = str(Path(__file__).resolve().parents[1] / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)


@pytest.fixture
def conn():
    """init_db 済みのメモリの DB(test_backtest・test_cli・test_optimize・test_storage で共通)。"""
    from keiba_ai import storage

    connection = sqlite3.connect(":memory:")
    storage.init_db(connection)
    yield connection
    connection.close()


@pytest.fixture(autouse=True)
def _no_real_model_files(monkeypatch):
    """テストが実環境の config/model_v2.json・betting_rules.json・calibration.json に左右されないようにする。

    各テストは必要な設定を引数で明示的に渡す。
    """
    import keiba_ai.calibration as calibration
    import keiba_ai.model_v2 as model_v2
    import keiba_ai.recommend as recommend

    monkeypatch.setattr(model_v2, "load_artifact", lambda *a, **k: None)
    real_load_rules = recommend.load_rules
    monkeypatch.setattr(
        recommend, "load_rules", lambda path=None, profile="general": real_load_rules(path, profile) if path else None
    )
    real_load_cal = calibration.load_calibration
    monkeypatch.setattr(
        calibration, "load_calibration", lambda key, path=None: real_load_cal(key, path) if path else None
    )


_BANCHO_SEQ = itertools.count()


@pytest.fixture(autouse=True)
def _no_real_bancho_state(monkeypatch, tmp_path_factory):
    """テストから本物の data/bancho/state.json を書かない・読まない(phase302。2026-11-17 0:05 に、札の始める日を過ぎた
    build_site.build(nar_db=試しの DB) が本物を試しの中身で上書きした)。書き先・読み先をテストごとの一時ファイルへ。
    定数 STATE を替えても def の既定値には効かないので、関数ごと包む(path を明示したテストはそのまま)。"""
    import site_nar_bancho as sb

    tmp = tmp_path_factory.getbasetemp() / f"bancho_state_{next(_BANCHO_SEQ)}.json"
    real_ensure, real_load = sb.ensure, sb.load_state
    monkeypatch.setattr(sb, "ensure", lambda nar_db, path=tmp: real_ensure(nar_db, path))
    monkeypatch.setattr(sb, "load_state", lambda path=tmp: real_load(path))
