import pytest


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
