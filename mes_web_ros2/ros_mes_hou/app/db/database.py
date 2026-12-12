# app/db/database.py
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import NullPool

from app.core.config import settings


def is_file_sqlite_url(database_url: str) -> bool:
    """判断 URL 是否指向「文件型」SQLite 库。

    只有文件型库才需要 NullPool 和 WAL：
    - ``sqlite://``（无文件名）、``sqlite:///:memory:``、``...?mode=memory``
      都是内存库，连接一归还表就没了，套 NullPool 会直接丢数据；
    - 非 SQLite 后端不做 PRAGMA 设置。
    """
    try:
        url = make_url(database_url)
    except Exception:
        return False
    if url.get_backend_name() != "sqlite":
        return False

    database = (url.database or "").strip()
    if not database or database == ":memory:":
        return False
    if database.startswith("file::memory:"):
        return False
    # 共享内存 URI：sqlite:///file:memdb1?mode=memory&cache=shared
    mode = url.query.get("mode") if url.query else None
    if isinstance(mode, (list, tuple)):  # 同名参数出现多次时 SQLAlchemy 给的是序列
        mode = mode[-1] if mode else None
    if str(mode or "").strip().lower() == "memory":
        return False
    return True


# 创建数据库引擎
# connect_args={"check_same_thread": False} 是 SQLite 特有的配置，允许多线程访问
_connect_args = {
    # timeout：多个 ROS 节点与本服务共用同一个 SQLite 文件（WAL 模式），
    # 写锁竞争时最多等待 30s 再报 "database is locked"
    "check_same_thread": False,
    "timeout": 30,
}


def _set_sqlite_pragma(dbapi_connection, _connection_record):
    """文件型库每个新连接都开启 WAL，读写互不阻塞；busy_timeout 兜住短时写锁竞争。"""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
    finally:
        cursor.close()


def _make_engine(database_url: str):
    """按 URL 类型建引擎：仅文件型 SQLite 用 NullPool + WAL 钩子。"""
    kwargs = {"connect_args": dict(_connect_args)}
    is_file_sqlite = is_file_sqlite_url(database_url)
    if is_file_sqlite:
        # 文件型 SQLite 用 NullPool：每次取连接时新建、用完即关，池子不长期攥着文件句柄。
        # 用默认连接池时，后端运行中替换 .db 文件，池里仍是旧 inode，
        # 表现为 200/404 来回闪、Could not refresh / ObjectDeletedError。
        kwargs["poolclass"] = NullPool

    new_engine = create_engine(database_url, **kwargs)
    if is_file_sqlite:
        event.listen(new_engine, "connect", _set_sqlite_pragma)
    return new_engine


engine = _make_engine(settings.DATABASE_URL)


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
