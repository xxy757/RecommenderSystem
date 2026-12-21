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

def _ensure_sqlite_columns(db_engine, base) -> None:
    """
    为存量 SQLite 表幂等补齐 ORM 已声明但表中缺失的可空列。

    基于 PRAGMA table_info 检查现有列，仅对缺失的 nullable 列执行
    ALTER TABLE ... ADD COLUMN，不删除或重建表，保留全部历史行。
    """
    if db_engine.dialect.name != "sqlite":
        return
    with db_engine.begin() as conn:
        for table_name, table in base.metadata.tables.items():
            rows = conn.exec_driver_sql(f'PRAGMA table_info("{table_name}")').fetchall()
            existing = {row[1] for row in rows}
            for column in table.columns:
                if column.name in existing or not column.nullable:
                    continue
                col_type = column.type.compile(dialect=db_engine.dialect)
                conn.exec_driver_sql(
                    f'ALTER TABLE "{table_name}" ADD COLUMN "{column.name}" {col_type}'
                )


def init_db() -> None:
    """初始化数据库：创建所有数据表（如果不存在），并补齐存量表新增可空列。"""
    from app.models.orm import Base  # 延迟导入避免循环依赖
    Base.metadata.create_all(engine)
    _ensure_sqlite_columns(engine, Base)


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
