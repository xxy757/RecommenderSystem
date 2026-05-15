"""
所有测试模块共享的测试夹具（fixtures）。
"""

import os
import sys
import pytest
from pathlib import Path

# 确保项目根目录在 sys.path 上
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

# 在任何模块导入之前强制设置测试模式的环境变量
os.environ.setdefault("SQLITE_PATH", str(_PROJECT_ROOT / "data" / "test_stock_advisor.db"))
os.environ.setdefault("DEEPSEEK_API_KEY", "test-key-not-real")
os.environ.setdefault("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
os.environ.setdefault("DEEPSEEK_MODEL", "deepseek-chat")
os.environ.setdefault("LOG_LEVEL", "DEBUG")
os.environ.setdefault("LOG_FILE", str(_PROJECT_ROOT / "data" / "test.log"))


@pytest.fixture(scope="session")
def project_root():
    """返回项目根目录路径。"""
    return _PROJECT_ROOT


@pytest.fixture(scope="session")
def test_db_path():
    """返回测试数据库文件路径。"""
    return _PROJECT_ROOT / "data" / "test_stock_advisor.db"


@pytest.fixture(autouse=True)
def reset_db_engine():
    """在每个测试后清理数据库引擎连接。"""
    yield
    # 如果引擎已导入，则销毁它
    try:
        from db import engine
        engine.dispose()
    except Exception:
        pass
