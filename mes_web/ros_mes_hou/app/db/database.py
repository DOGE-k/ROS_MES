# app/db/database.py
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import NullPool
from app.core.config import settings

# 创建数据库引擎
# connect_args={"check_same_thread": False} 是 SQLite 特有的配置，允许多线程访问
_is_sqlite_file = settings.DATABASE_URL.startswith("sqlite") and ":memory:" not in settings.DATABASE_URL
_engine_kwargs = {
    # timeout：多个 ROS 节点与本服务共用同一个 SQLite 文件（WAL 模式），
    # 写锁竞争时最多等待 30s 再报 "database is locked"
    "connect_args": {"check_same_thread": False, "timeout": 30},
}
# 文件型 SQLite 使用 NullPool：每次会话结束即关闭底层文件句柄，
# 避免外部替换/重建 ros_database.db 后连接池内新旧 inode 混用（200/404 闪烁、Refresh/ObjectDeleted 报错）。
# 内存库 (:memory:) 不能使用 NullPool，否则关闭连接会丢失库内容。
if _is_sqlite_file:
    _engine_kwargs["poolclass"] = NullPool

engine = create_engine(settings.DATABASE_URL, **_engine_kwargs)

if _is_sqlite_file:
    @event.listens_for(engine, "connect")
    def _configure_sqlite_connection(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

# 创建会话工厂，用于后续在接口中获取数据库连接
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# 定义所有模型类的基类
Base = declarative_base()

# 获取数据库会话的依赖函数
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()