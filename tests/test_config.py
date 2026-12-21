"""app/config.py 测试（对应旧 test_config.py）。

注意：项目 .env 覆盖了全部配置项，conftest 又用 setdefault 预设了部分环境变量，
因此不能断言「无环境变量时的默认值」，只能断言加载后的值合法。
"""

import importlib

import pytest


@pytest.fixture
def config_module(monkeypatch):
    """以当前环境（含 conftest 预设与 .env）加载后的 app.config。"""
    import app.config as cfg
    importlib.reload(cfg)
    yield cfg
    importlib.reload(cfg)  # 还原，避免污染其他测试


def test_config_values_valid(config_module):
    """验证加载后的配置值存在且格式合法。"""
    cfg = config_module
    assert cfg.SQLITE_PATH
    assert cfg.DATABASE_URL.startswith("sqlite:///")
    assert cfg.DATABASE_URL == f"sqlite:///{cfg.SQLITE_PATH}"
    assert cfg.DEEPSEEK_BASE_URL.startswith("https://")
    assert cfg.DEEPSEEK_MODEL
    assert isinstance(cfg.TRAIN_WINDOW_DAYS, int)
    assert isinstance(cfg.MIN_TRAIN_SAMPLES, int)
    assert isinstance(cfg.EARLY_STOPPING_ROUNDS, int)
    assert isinstance(cfg.SCHEDULE_TIME, str)
    assert ":" in cfg.SCHEDULE_TIME


def test_directories_exist(config_module):
    """验证数据和模型目录已被创建。"""
    assert config_module.MODEL_DIR.exists()
    assert config_module.DATA_DIR.exists()


def test_env_override(monkeypatch, config_module):
    """验证环境变量能够覆盖配置值。"""
    import app.config as cfg
    monkeypatch.setenv("TRAIN_WINDOW_DAYS", "90")
    importlib.reload(cfg)
    assert cfg.TRAIN_WINDOW_DAYS == 90


def test_is_llm_available_boundary(monkeypatch, config_module):
    """验证 is_llm_available 对占位/空 key 返回 False。"""
    import app.config as cfg

    monkeypatch.setattr(cfg, "DEEPSEEK_API_KEY", "")
    assert cfg.is_llm_available() is False

    monkeypatch.setattr(cfg, "DEEPSEEK_API_KEY", "your_deepseek_api_key_here")
    assert cfg.is_llm_available() is False

    monkeypatch.setattr(cfg, "DEEPSEEK_API_KEY", "sk-real-key")
    assert cfg.is_llm_available() is True


def test_limit_up_thresholds_defaults_and_env_override(monkeypatch):
    """验证涨停阈值表默认字段齐全且支持环境变量覆盖。"""
    import app.config as cfg
    importlib.reload(cfg)
    assert set(cfg.LIMIT_UP_THRESHOLDS) == {"st", "star_chinext", "bse", "main"}
    assert all(isinstance(v, float) for v in cfg.LIMIT_UP_THRESHOLDS.values())

    try:
        with monkeypatch.context() as m:
            m.setenv("LIMIT_UP_THRESHOLD_ST", "5.0")
            m.setenv("LIMIT_UP_THRESHOLD_STAR_CHINEXT", "20.5")
            m.setenv("LIMIT_UP_THRESHOLD_BSE", "30.5")
            m.setenv("LIMIT_UP_THRESHOLD_MAIN", "11.2")
            importlib.reload(cfg)
            assert cfg.LIMIT_UP_THRESHOLDS == {
                "st": 5.0,
                "star_chinext": 20.5,
                "bse": 30.5,
                "main": 11.2,
            }
    finally:
        importlib.reload(cfg)
