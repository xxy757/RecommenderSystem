"""
数据库引擎与会话管理模块。
提供 SQLAlchemy 引擎初始化、自动建表和 upsert 工具。
"""

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.config import DATABASE_URL

# ---------------------------------------------------------------------------
# 数据库引擎（单例）
# ---------------------------------------------------------------------------
engine = create_engine(DATABASE_URL, echo=False, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    """连接时启用 WAL 模式和 NORMAL 同步级别，提升并发写入性能。"""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


# ---------------------------------------------------------------------------
# 公共接口
# ---------------------------------------------------------------------------

def init_db() -> None:
    """初始化数据库：创建所有数据表（如果不存在）。"""
    from app.models.orm import Base  # 延迟导入避免循环依赖
    Base.metadata.create_all(engine)


def get_session() -> Session:
    """
    返回一个新的 SQLAlchemy 会话，调用方负责关闭会话。
    设置 expire_on_commit=False 避免 commit 后 ORM 对象属性被清空，
    确保在 session 外部仍可安全访问已加载的对象属性。
    """
    return Session(engine, expire_on_commit=False)


def upsert(session: Session, model, values: dict, unique_cols: list) -> None:
    """
    幂等写入：INSERT ... ON CONFLICT DO UPDATE。
    
    参数:
        session: SQLAlchemy 会话
        model: ORM 模型类
        values: 待写入的字段-值字典
        unique_cols: 唯一约束列名列表，如 ["trade_date", "stock_code"]
    """
    stmt = sqlite_insert(model).values(**values)
    update_cols = {k: stmt.excluded[k] for k in values if k not in unique_cols}
    stmt = stmt.on_conflict_do_update(index_elements=unique_cols, set_=update_cols)
    session.execute(stmt)
