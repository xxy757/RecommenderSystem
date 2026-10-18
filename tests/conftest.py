"""
所有测试模块共享的测试夹具（fixtures）。
测试基于新分层架构（app/ 包）：真实内存 SQLite + 真实 Service/Repository，
仅将 session_scope 重定向到测试会话。
"""

import os
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

# 确保项目根目录在 sys.path 上
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

# 在任何模块导入之前强制设置测试模式的环境变量
# （app.config 的 load_dotenv 不覆盖已存在的环境变量）
os.environ.setdefault("SQLITE_PATH", str(_PROJECT_ROOT / "data" / "test_stock_advisor.db"))
os.environ.setdefault("DEEPSEEK_API_KEY", "test-key-not-real")
os.environ.setdefault("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
os.environ.setdefault("DEEPSEEK_MODEL", "deepseek-chat")
os.environ.setdefault("LOG_LEVEL", "DEBUG")
os.environ.setdefault("LOG_FILE", str(_PROJECT_ROOT / "data" / "test.log"))

# 触发 app 包标记为可导入（tests 目录自身无包依赖）
if str(_PROJECT_ROOT / "app") not in sys.path:
    pass  # app 作为顶层包从项目根导入


@pytest.fixture(scope="session")
def project_root():
    """返回项目根目录路径。"""
    return _PROJECT_ROOT


@pytest.fixture(scope="session")
def test_db_path():
    """返回测试数据库文件路径。"""
    return _PROJECT_ROOT / "data" / "test_stock_advisor.db"


@pytest.fixture(scope="module")
def test_engine():
    """为每个测试模块创建一个全新的内存 SQLite 引擎，并建全部表。"""
    from sqlalchemy import create_engine
    from app.models.orm import Base

    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(test_engine):
    """提供事务性会话，测试后自动回滚。"""
    from sqlalchemy.orm import Session

    conn = test_engine.connect()
    trans = conn.begin()
    s = Session(bind=conn)

    yield s

    s.close()
    trans.rollback()
    conn.close()


@pytest.fixture
def fake_scope(session):
    """
    返回一个可注入的 session_scope 替身（上下文管理器工厂）。
    用法: monkeypatch.setattr("app.services.xxx_service.session_scope", fake_scope)
    """
    @contextmanager
    def _scope():
        yield session

    return _scope


@pytest.fixture(autouse=True)
def reset_db_engine():
    """在每个测试后清理全局数据库引擎连接。"""
    yield
    try:
        from app.models.database import engine
        engine.dispose()
    except Exception:
        pass
