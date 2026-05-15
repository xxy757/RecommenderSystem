"""config.py 测试。"""

import os


def test_default_values():
    """验证无环境变量时所有配置常量都有默认值。"""
    # 重新加载 config 以使用测试环境变量
    from config import (
        SQLITE_PATH, DATABASE_URL, DEEPSEEK_BASE_URL,
        DEEPSEEK_MODEL, TRAIN_WINDOW_DAYS, MIN_TRAIN_SAMPLES,
        EARLY_STOPPING_ROUNDS, SCHEDULE_TIME, LOG_LEVEL,
        MODEL_DIR, DATA_DIR,
    )

    assert SQLITE_PATH is not None
    assert "sqlite" in DATABASE_URL
    assert DEEPSEEK_BASE_URL.startswith("https://")
    assert DEEPSEEK_MODEL == "deepseek-chat"
    assert TRAIN_WINDOW_DAYS == 180
    assert MIN_TRAIN_SAMPLES == 10
    assert EARLY_STOPPING_ROUNDS == 50
    assert SCHEDULE_TIME == "15:45"


def test_directories_exist():
    """验证数据和模型目录已被创建。"""
    from config import MODEL_DIR, DATA_DIR

    assert MODEL_DIR.exists()
    assert DATA_DIR.exists()


def test_env_override(monkeypatch):
    """验证环境变量能够覆盖默认值。"""
    monkeypatch.setenv("TRAIN_WINDOW_DAYS", "90")

    import importlib
    import config
    importlib.reload(config)

    assert config.TRAIN_WINDOW_DAYS == 90
    assert config.MIN_TRAIN_SAMPLES == 10  # 未修改


def test_database_url_format():
    """验证 DATABASE_URL 格式符合预期。"""
    from config import DATABASE_URL
    assert DATABASE_URL.startswith("sqlite:///")
