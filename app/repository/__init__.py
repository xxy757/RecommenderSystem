"""
数据访问层 — 提供统一的数据库会话管理和基础 Repository。
所有数据库操作都必须通过此层的 Repository 进行，禁止在 Service 层直接操作数据库。
"""

from contextlib import contextmanager
from typing import Generator

from sqlalchemy.orm import Session as SASession

from app.models.database import get_session


@contextmanager
def session_scope() -> Generator[SASession, None, None]:
    """
    数据库会话上下文管理器。
    自动处理 commit / rollback / close，确保会话资源正确释放。

    使用方式:
        with session_scope() as session:
            repo = SomeRepository(session)
            repo.do_something()
    """
    session = get_session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
