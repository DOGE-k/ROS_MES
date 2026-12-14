"""对比库与 models.py 的差异。

    python tools/check_schema_drift.py            # 只看差异，不改库
    python tools/check_schema_drift.py --quiet    # 无差异时静默（可用于 CI）

真正的对齐由后端启动时的 ensure_schema() 完成；本命令只读，用来在重启前
确认这次改动会影响哪些表。

注意：这里不能复用 app.db.database.engine。那个全局 engine 挂了 connect 钩子
执行 PRAGMA journal_mode=WAL，拿它做「只读」检查会把全新库从 delete 改成 wal、
改写文件哈希。本命令改用独立的只读连接（SQLite 以 mode=ro 打开）。
"""
import argparse
import os
import sqlite3
import sys
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.schema import format_report, inspect_schema  # noqa: E402


def _is_memory_url(parsed) -> bool:
    database = (parsed.database or "").strip()
    if not database or database == ":memory:" or database.startswith("file::memory:"):
        return True
    mode = parsed.query.get("mode") if parsed.query else None
    if isinstance(mode, (list, tuple)):
        mode = mode[-1] if mode else None
    return str(mode or "").strip().lower() == "memory"


def open_readonly_engine(database_url: str):
    """为检查单独建连接，不复用带 WAL 钩子的全局 engine。

    文件型 SQLite 优先用 ``mode=ro`` 打开；WAL 库在极少数只读共享内存
    不可用的环境下退回独立普通连接——仍然不挂任何 PRAGMA 钩子，不会改库。
    """
    parsed = make_url(database_url)
    if parsed.get_backend_name() != "sqlite" or _is_memory_url(parsed):
        # 非 SQLite 或内存库：没有文件哈希/日志模式可被改写
        return create_engine(database_url)

    path = os.path.abspath(parsed.database)
    if not os.path.exists(path):
        raise FileNotFoundError(path)

    uri_path = quote(path.replace(os.sep, "/"), safe="/:")

    def _readonly_connect():
        return sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True)

    def _plain_connect():
        return sqlite3.connect(path)

    engine = create_engine("sqlite://", creator=_readonly_connect)
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT count(*) FROM sqlite_master").scalar()
        return engine
    except Exception:
        engine.dispose()
        return create_engine("sqlite://", creator=_plain_connect)


def check(database_url: str, quiet: bool = False) -> int:
    """跑一次只读漂移检查。返回码：0 对齐 / 1 有差异 / 2 库文件缺失。"""
    try:
        engine = open_readonly_engine(database_url)
    except FileNotFoundError as exc:
        print(f"数据库文件不存在：{exc}", file=sys.stderr)
        return 2

    try:
        report = inspect_schema(engine)
    finally:
        engine.dispose()

    clean = not report["missing_tables"] and not report["tables"]
    if clean and quiet:
        return 0

    print(format_report(report))
    print()
    if clean:
        print("结论：库已与 models.py 对齐，启动时不会改动任何结构。")
    else:
        print("结论：下次后端启动时 ensure_schema() 会按上表对齐。")
        print("     本命令只读；不启动后端就不会改动数据库。")
        print("     例外：Tasks_tracing.Workflow_id 仍为必填的旧库会被拒绝启动，")
        print("     需先备份并核查历史工作流编号；库中存在 ORM 未定义的列时也会")
        print("     拒绝重建并回滚，需人工确认后处理。")
    return 0 if clean else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="对比数据库实际结构与 models.py 定义")
    ap.add_argument("--quiet", action="store_true", help="无差异时不输出，有差异返回码 1")
    args = ap.parse_args(argv)
    return check(settings.DATABASE_URL, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
