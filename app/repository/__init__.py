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

    函数作用:
        提供一个事务性的数据库会话上下文，自动管理事务的提交和回滚。

    入参:
        无直接入参，使用全局 get_session() 创建会话。

    返回值:
        Generator[SASession, None, None]: SQLAlchemy会话生成器，可在 with 语句中使用。
        正常退出时自动提交事务，异常时自动回滚并抛出异常。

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
