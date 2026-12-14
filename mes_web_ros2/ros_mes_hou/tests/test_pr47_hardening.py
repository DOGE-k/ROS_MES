"""PR #47 审核遗留缺陷的回归测试。

覆盖：
1. sqlite_create_v2.py 的 ROS_VERSION 锁 + V2 臂号断言；
2. --force 的临时库/原子替换/文件名校验；
3. 管理员口令不回显；
4. 连接池只对文件型 SQLite 用 NullPool（内存库不再被套）；
5. check_schema_drift 只读，不改 journal_mode / 文件哈希；
6. 认证上下文下沉到 app.core，app.core 不再反向依赖 app.api；
7. 端点字段名统一为 V2，日志对 query 和配置做摘要化。
"""
import ast
import asyncio
import contextlib
import hashlib
import importlib.util
import io
import os
import shutil
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import inspect
from sqlalchemy.pool import NullPool

from app.core.auth_context import resolve_operator_from_authorization
from app.core.request_log import RequestLogMiddleware, sanitize_query
from app.db import models  # noqa: F401  确保所有表注册到 Base.metadata
from app.db.database import Base, _make_engine, is_file_sqlite_url

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_ROOT = os.path.dirname(TESTS_DIR)
REPO_ROOT = os.path.dirname(os.path.dirname(BACKEND_ROOT))
SCRIPT_PATH = os.path.join(REPO_ROOT, "sqlite_create_v2.py")
DRIFT_TOOL_PATH = os.path.join(BACKEND_ROOT, "tools", "check_schema_drift.py")

LEGACY_USER_KWARGS = {"Username", "Type_ID", "Creator_ID", "User_ID"}
V2_USER_KWARGS = {"User_name", "Type_id", "Creator_id", "User_id"}
V2_CONFIG_ATTRS = {
    "Fine_tuning_config_id", "Module_id", "Unit_id", "Sensor_id",
    "Config_json", "Creator_id", "Create_time", "Notes", "Del_flag",
}


def load_module(path: str, prefix: str):
    name = f"{prefix}_{uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_tmpdir(testcase) -> str:
    # 放在 tests/ 下，沙箱与 CI 都可写；测试结束自动清理。
    # 不用 tempfile.mkdtemp：它会建 0o700 目录，在本机沙箱下往这种目录里
    # mkstemp 会卡在文件系统过滤层（普通 os.makedirs 创建的目录没问题）。
    path = os.path.join(TESTS_DIR, f".tmp_pr47_{uuid4().hex}")
    os.makedirs(path)
    testcase.addCleanup(shutil.rmtree, path, True)
    return path


def sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def arm_ids(path: str):
    connection = sqlite3.connect(path)
    try:
        return [row[0] for row in connection.execute("SELECT Arm_id FROM Unit ORDER BY Arm_id")]
    finally:
        connection.close()


class SqliteCreateV2Test(unittest.TestCase):
    def setUp(self):
        self.tmp = make_tmpdir(self)

    def load_script(self):
        """在测试内按需加载脚本；脚本模块级会强制 ROS_VERSION=2，测试结束恢复环境。"""
        prior = os.environ.get("ROS_VERSION")

        def restore():
            if prior is None:
                os.environ.pop("ROS_VERSION", None)
            else:
                os.environ["ROS_VERSION"] = prior

        self.addCleanup(restore)
        return load_module(SCRIPT_PATH, "sqlite_create_v2")

    def test_ros_version_is_forced_even_when_ambient_is_1(self):
        os.environ["ROS_VERSION"] = "1"
        module = self.load_script()
        # setdefault 会被继承的 ROS_VERSION=1 顶掉；强制赋值才是对的
        self.assertEqual("2", os.environ["ROS_VERSION"])

        target = os.path.join(self.tmp, "forced_v2.db")
        result = module.build_database(target)
        self.assertEqual(23, result["table_count"])
        self.assertEqual([21, 22, 23, 24, 25], arm_ids(target))

    def test_seed_assertion_rejects_ros1_arm_ids(self):
        module = self.load_script()
        engine = _make_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        from sqlalchemy.orm import Session

        with Session(engine) as db:
            for arm_id in (32, 64, 96, 128, 160):
                db.add(models.Unit(Arm_id=arm_id, Module_id=0, Creator_id=1))
            db.commit()
            with self.assertRaises(module.BuildError):
                module.assert_v2_arm_ids(db)

    def test_rejects_ros1_database_and_non_v2_filename(self):
        module = self.load_script()
        guarded = os.path.join(self.tmp, "ros_database.db")
        with self.assertRaises(module.BuildError):
            module.build_database(guarded, force=True)
        self.assertFalse(os.path.exists(guarded))

        other = os.path.join(self.tmp, "random.db")
        with self.assertRaises(module.BuildError):
            module.build_database(other, force=True)
        self.assertFalse(os.path.exists(other))

    def test_force_build_failure_keeps_old_database(self):
        module = self.load_script()
        target = os.path.join(self.tmp, "keep_v2.db")
        with open(target, "wb") as fh:
            fh.write(b"ORIGINAL-DB")

        def boom(_db):
            raise RuntimeError("seed failed")

        with patch.object(module, "seed", boom):
            with self.assertRaises(module.BuildError):
                module.build_database(target, force=True)

        with open(target, "rb") as fh:
            self.assertEqual(b"ORIGINAL-DB", fh.read())
        leftovers = [name for name in os.listdir(self.tmp) if name.startswith(".keep_v2.db.")]
        self.assertEqual([], leftovers, f"临时文件未清理：{leftovers}")

    def test_force_replaces_database_and_removes_stale_sidecars(self):
        module = self.load_script()
        target = os.path.join(self.tmp, "replace_v2.db")
        with open(target, "wb") as fh:
            fh.write(b"OLD-DB")
        with open(target + "-wal", "wb") as fh:
            fh.write(b"STALE-WAL")
        with open(target + "-shm", "wb") as fh:
            fh.write(b"STALE-SHM")

        result = module.build_database(target, force=True)

        self.assertEqual(23, result["table_count"])
        self.assertEqual([21, 22, 23, 24, 25], arm_ids(target))
        self.assertFalse(os.path.exists(target + "-wal"))
        self.assertFalse(os.path.exists(target + "-shm"))
        self.assertFalse(os.path.exists(target + "-wal.bak"))
        self.assertFalse(os.path.exists(target + "-shm.bak"))

    def test_main_does_not_print_admin_password(self):
        module = self.load_script()
        target = os.path.join(self.tmp, "stdout_v2.db")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.main(["--db", target])

        self.assertEqual(0, code)
        text = output.getvalue()
        self.assertNotIn(module.ADMIN_PASSWORD, text)
        self.assertNotIn(module._DEFAULT_ADMIN_PASSWORD, text)
        self.assertIn("MES_ADMIN_PASSWORD", text)
        self.assertIn("不回显", text)

    def test_admin_password_default_and_env_override_reach_stored_hash(self):
        from app.core.security import verify_password

        prior = os.environ.pop("MES_ADMIN_PASSWORD", None)

        def restore_password_env():
            if prior is None:
                os.environ.pop("MES_ADMIN_PASSWORD", None)
            else:
                os.environ["MES_ADMIN_PASSWORD"] = prior

        self.addCleanup(restore_password_env)

        # 不设 MES_ADMIN_PASSWORD：默认口令仍是 123456，且写进库的是它的 hash
        module = self.load_script()
        self.assertTrue(module.ADMIN_PASSWORD_IS_DEFAULT)
        self.assertEqual("123456", module.ADMIN_PASSWORD)
        default_db = os.path.join(self.tmp, "default_pwd_v2.db")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(0, module.main(["--db", default_db]))
        self.assertTrue(verify_password("123456", self._stored_admin_password(default_db)))

        # 设了 MES_ADMIN_PASSWORD：建库后用新口令能校验通过，旧默认口令不通过
        override = "env-override-strong-pwd"
        with patch.dict(os.environ, {"MES_ADMIN_PASSWORD": override}, clear=False):
            overridden = self.load_script()
            self.assertFalse(overridden.ADMIN_PASSWORD_IS_DEFAULT)
            self.assertEqual(override, overridden.ADMIN_PASSWORD)
            env_db = os.path.join(self.tmp, "env_over_pwd_v2.db")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, overridden.main(["--db", env_db]))

        stored = self._stored_admin_password(env_db)
        self.assertTrue(verify_password(override, stored))
        self.assertFalse(verify_password("123456", stored))

    def _stored_admin_password(self, db_path: str) -> str:
        connection = sqlite3.connect(db_path)
        try:
            row = connection.execute(
                "SELECT Password FROM Users WHERE User_name = 'admin'"
            ).fetchone()
        finally:
            connection.close()
        self.assertIsNotNone(row, "Users 表里没有默认管理员 admin")
        return row[0]

    def test_admin_password_env_override_used_and_not_printed(self):
        override = "s3cret-override-value"
        os.environ["MES_ADMIN_PASSWORD"] = override
        self.addCleanup(os.environ.pop, "MES_ADMIN_PASSWORD", None)
        module = self.load_script()

        self.assertEqual(override, module.ADMIN_PASSWORD)
        self.assertFalse(module.ADMIN_PASSWORD_IS_DEFAULT)

        target = os.path.join(self.tmp, "env_pwd_v2.db")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.main(["--db", target])

        self.assertEqual(0, code)
        text = output.getvalue()
        self.assertNotIn(override, text)
        self.assertIn("MES_ADMIN_PASSWORD", text)


class DatabasePoolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = make_tmpdir(self)

    def test_file_sqlite_url_detection(self):
        cases = {
            "sqlite:///./data.db": True,
            "sqlite:///" + os.path.join(self.tmp, "file.db").replace(os.sep, "/"): True,
            "sqlite://": False,
            "sqlite:///:memory:": False,
            "sqlite:///file:memdb1?mode=memory&cache=shared&uri=true": False,
            "postgresql://user:pass@localhost/db": False,
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertIs(expected, is_file_sqlite_url(url))

    def test_file_sqlite_engine_uses_nullpool_and_wal(self):
        target = os.path.join(self.tmp, "pool.db")
        engine = _make_engine("sqlite:///" + target.replace(os.sep, "/"))
        self.addCleanup(engine.dispose)
        self.assertIsInstance(engine.pool, NullPool)
        with engine.connect() as conn:
            self.assertEqual("wal", conn.exec_driver_sql("PRAGMA journal_mode").scalar())

    def test_memory_urls_keep_tables_after_connection_returns(self):
        urls = (
            "sqlite://",
            "sqlite:///:memory:",
            f"sqlite:///file:memdb_{uuid4().hex}?mode=memory&cache=shared&uri=true",
        )
        for url in urls:
            with self.subTest(url=url):
                engine = _make_engine(url)
                try:
                    # 修之前这些 URL 不含 ":memory:"，被套上 NullPool：连接一归还表就没了
                    self.assertNotIsInstance(engine.pool, NullPool)
                    Base.metadata.create_all(engine)
                    with engine.connect() as conn:
                        self.assertEqual(len(Base.metadata.tables), len(inspect(conn).get_table_names()))
                finally:
                    engine.dispose()


class CheckSchemaDriftReadOnlyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = make_tmpdir(self)

    def build_database(self) -> str:
        path = os.path.join(self.tmp, "drift.db")
        # 普通引擎（不挂 WAL 钩子），模拟「全新库还是 delete 模式」的场景
        from sqlalchemy import create_engine
        engine = create_engine("sqlite:///" + path.replace(os.sep, "/"),
                               connect_args={"check_same_thread": False})
        try:
            Base.metadata.create_all(engine)
        finally:
            engine.dispose()
        return path

    def test_readonly_check_does_not_switch_journal_mode_or_hash(self):
        path = self.build_database()
        connection = sqlite3.connect(path)
        try:
            before_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual("delete", before_mode)
        before_hash = sha256(path)

        tool = load_module(DRIFT_TOOL_PATH, "check_schema_drift")
        self.assertEqual(0, tool.check("sqlite:///" + path.replace(os.sep, "/"), quiet=True))

        connection = sqlite3.connect(path)
        try:
            after_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual("delete", after_mode)
        self.assertEqual(before_hash, sha256(path))

    def test_missing_database_is_reported_without_creating_file(self):
        missing = os.path.join(self.tmp, "missing.db")
        tool = load_module(DRIFT_TOOL_PATH, "check_schema_drift")
        self.assertEqual(2, tool.check("sqlite:///" + missing.replace(os.sep, "/")))
        self.assertFalse(os.path.exists(missing))


class LayeringTest(unittest.TestCase):
    def test_auth_context_is_the_single_source(self):
        from app.api import deps
        from app.core import auth_context

        self.assertIs(deps.resolve_operator_from_authorization, auth_context.resolve_operator_from_authorization)
        import app.core.request_log as request_log
        self.assertIs(
            request_log.resolve_operator_from_authorization,
            auth_context.resolve_operator_from_authorization,
        )

    def test_operator_resolution_behavior_unchanged(self):
        from app.core.security import create_access_token

        token = create_access_token({"sub": "operator-a"})
        self.assertEqual("operator-a", resolve_operator_from_authorization(f"Bearer {token}"))
        self.assertEqual("anonymous", resolve_operator_from_authorization(None))
        self.assertEqual("anonymous", resolve_operator_from_authorization("Basic xyz"))
        self.assertEqual("anonymous", resolve_operator_from_authorization("Bearer not-a-token"))


class EndpointFieldNamesTest(unittest.TestCase):
    def _module_kwargs(self, path: str, call_name: str) -> list[set[str]]:
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        tree = ast.parse(source)
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == call_name:
                found.append({kw.arg for kw in node.keywords if kw.arg})
        return found

    def test_user_creation_uses_v2_column_names(self):
        for rel in ("app/api/endpoints/register.py", "app/api/endpoints/user.py"):
            path = os.path.join(BACKEND_ROOT, rel)
            calls = self._module_kwargs(path, "User")
            self.assertTrue(calls, f"{rel} 里没有 models.User(...) 调用")
            for kwargs in calls:
                with self.subTest(file=rel, kwargs=kwargs):
                    self.assertFalse(kwargs & LEGACY_USER_KWARGS, f"{rel} 仍在使用旧列名 {kwargs & LEGACY_USER_KWARGS}")
                    self.assertTrue(kwargs & V2_USER_KWARGS, f"{rel} 未使用 V2 列名")

    def test_finetuning_config_uses_v2_attributes(self):
        path = os.path.join(BACKEND_ROOT, "app/api/endpoints/finetuning.py")
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id == "db_config"):
                with self.subTest(attr=node.attr):
                    self.assertIn(node.attr, V2_CONFIG_ATTRS)


class LogRedactionTest(unittest.TestCase):
    def test_query_sensitive_values_are_masked(self):
        query = "password=123456&token=abc123&module_id=0&note=" + "x" * 200
        sanitized = sanitize_query(query)
        self.assertNotIn("123456", sanitized)
        self.assertNotIn("abc123", sanitized)
        self.assertIn("password=***", sanitized)
        self.assertIn("token=***", sanitized)
        self.assertIn("module_id=0", sanitized)
        self.assertIn("…", sanitized)
        self.assertEqual("", sanitize_query(""))

    def test_middleware_never_logs_password_query(self):
        async def stub_app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        middleware = RequestLogMiddleware(stub_app)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/login",
            "query_string": b"password=super-secret&token=secret-token",
            "headers": [],
        }

        async def receive():
            return {"type": "http.request", "body": b""}

        with self.assertLogs("app.core.request_log", level="INFO") as logs:
            asyncio.run(middleware(scope, receive, lambda message: asyncio.sleep(0)))
        rendered = "\n".join(logs.output)
        self.assertNotIn("super-secret", rendered)
        self.assertNotIn("secret-token", rendered)

    def test_save_config_logs_summary_not_full_config(self):
        from app.api.endpoints import finetuning

        secret = "SECRET-FEEDBACK-STATE"
        config = finetuning.schemas.FineTuningConfigCreate(
            module_id=0, unit_id=21, sensor_id=31,
            feedback_state={"token": secret},
        )
        summary = finetuning._config_log_summary(config)
        self.assertNotIn(secret, summary)
        self.assertIn("module_id=0", summary)
        self.assertIn("devices=", summary)

        fake_db_config = SimpleNamespace(
            Fine_tuning_config_id=1, Module_id=0, Unit_id=200, Sensor_id=300,
            Creator_id=1, Create_time="2026-01-01", Notes="", Del_flag=False,
        )
        with patch("app.ros.runtime_settings.runtime_settings.snapshot",
                   return_value={"revision": 0, "drawing_mode": "real"}), \
                patch.object(finetuning.crud, "resolve_config_targets"), \
                patch.object(finetuning.crud, "save_fine_tuning_config", return_value=fake_db_config), \
                patch.object(finetuning.crud, "parse_config", return_value={"feedback_state": {"token": secret}}):
            with self.assertLogs("app.api.endpoints.finetuning", level="INFO") as logs:
                result = finetuning.save_config(config, db=None)

        rendered = "\n".join(logs.output)
        self.assertNotIn(secret, rendered)
        # 返回值仍带完整配置，行为不变
        self.assertEqual(secret, result["data"]["config"]["feedback_state"]["token"])


if __name__ == "__main__":
    unittest.main()
