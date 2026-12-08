# app/db/database.py
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import NullPool

from app.core.config import settings

# 创建数据库引擎
# connect_args={"check_same_thread": False} 是 SQLite 特有的配置，允许多线程访问
_connect_args = {
    # timeout：多个 ROS 节点与本服务共用同一个 SQLite 文件（WAL 模式），
    # 写锁竞争时最多等待 30s 再报 "database is locked"
    "check_same_thread": False,
    "timeout": 30,
}

_engine_kwargs = {"connect_args": _connect_args}

# 文件型 SQLite 用 NullPool：每次取连接时新建、用完即关，池子不长期攥着文件句柄。
# 用默认连接池时，后端运行中替换 .db 文件，池里仍是旧 inode，
# 表现为 200/404 来回闪、Could not refresh / ObjectDeletedError。
if ":memory:" not in settings.DATABASE_URL:
    _engine_kwargs["poolclass"] = NullPool

engine = create_engine(settings.DATABASE_URL, **_engine_kwargs)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record):
    """每个新连接都开启 WAL，读写互不阻塞；busy_timeout 兜住短时写锁竞争。"""
    if ":memory:" in settings.DATABASE_URL:
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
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
