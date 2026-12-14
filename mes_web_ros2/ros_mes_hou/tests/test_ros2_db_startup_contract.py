"""ROS2 默认库路径、启动防呆与 sqlite_create_ros2.py 跨组建库契约测试。"""
import hashlib
import importlib.util
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core import config as app_config
from app.core.security import verify_password
from app.db import models
from app.db.database import Base, _make_engine
from app.db.schema import (
    _V1_ONLY_TABLES,
    _V2_REQUIRED_COLUMNS,
    check_startup_database,
    check_trace_workflow_schema,
    ensure_schema,
)

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
BACKEND_ROOT = os.path.dirname(TESTS_DIR)
REPO_ROOT = os.path.dirname(os.path.dirname(BACKEND_ROOT))
CONFIG_PATH = os.path.join(BACKEND_ROOT, "app", "core", "config.py")
CREATE_SCRIPT_PATH = os.path.join(REPO_ROOT, "sqlite_create_ros2.py")
DRIFT_TOOL_PATH = os.path.join(BACKEND_ROOT, "tools", "check_schema_drift.py")


def load_module(path: str, prefix: str):
    name = f"{prefix}_{uuid4().hex}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def readonly_query(path: str, sql: str):
    uri_path = quote(path.replace(os.sep, "/"), safe="/:")
    connection = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def readonly_journal_mode(path: str) -> str:
    return readonly_query(path, "PRAGMA journal_mode")[0][0]


def readonly_tables(path: str) -> list[str]:
    rows = readonly_query(
        path,
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name",
    )
    return [row[0] for row in rows]


class ConfigDatabasePathTest(unittest.TestCase):
    def setUp(self):
        self._saved_env = {
            key: os.environ.get(key) for key in ("PROJECT_ROOT", "DATABASE_URL")
        }
        for key in ("PROJECT_ROOT", "DATABASE_URL"):
            os.environ.pop(key, None)

        def restore_env():
            for key, value in self._saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        self.addCleanup(restore_env)

    def test_default_database_url_is_repo_root_ros_database_v2_db(self):
        module = load_module(CONFIG_PATH, "config_default")
        self.assertEqual(REPO_ROOT, module.Settings.PROJECT_ROOT)
        self.assertEqual(
            "sqlite:///" + os.path.join(REPO_ROOT, "ros_database_v2.db"),
            module.Settings.DATABASE_URL,
        )
        self.assertNotIn("ros_database.db", module.Settings.DATABASE_URL)

    def test_find_project_root_hits_each_root_marker(self):
        markers = (
            ("ros2_robot_control_backend", "dir"),
            ("mes_web_ros2", "dir"),
            ("robot_control_backend", "dir"),
            ("sqlite_create_ros2.py", "file"),
            (".git", "dir"),
            (".git", "file"),
        )
        for marker, kind in markers:
            with self.subTest(marker=marker, kind=kind), tempfile.TemporaryDirectory() as td:
                root = os.path.abspath(td)
                marker_path = os.path.join(root, marker)
                if kind == "file":
                    with open(marker_path, "w", encoding="utf-8") as fh:
                        fh.write("# marker\n")
                else:
                    os.makedirs(marker_path)
                start = os.path.join(root, "some_work", "backend")
                os.makedirs(start, exist_ok=True)
                self.assertEqual(root, app_config._find_project_root(start))

    def test_find_project_root_fallback_never_reaches_drive_root(self):
        with tempfile.TemporaryDirectory() as td:
            root = os.path.abspath(td)
            start = os.path.join(root, "some_work", "backend")
            os.makedirs(start)
            result = app_config._find_project_root(start)
            expected = os.path.abspath(os.path.join(start, "..", ".."))
            self.assertEqual(expected, result)
            self.assertEqual(root, result)
            self.assertNotEqual(os.path.dirname(result), result)

    def test_project_root_and_database_url_env_overrides(self):
        with tempfile.TemporaryDirectory() as td:
            root = os.path.abspath(td)
            os.environ["PROJECT_ROOT"] = root
            module = load_module(CONFIG_PATH, "config_project_root")
            self.assertEqual(root, module.Settings.PROJECT_ROOT)
            self.assertEqual(
                "sqlite:///" + os.path.join(root, "ros_database_v2.db"),
                module.Settings.DATABASE_URL,
            )

            custom_db = os.path.join(root, "custom.db")
            os.environ["DATABASE_URL"] = "sqlite:///" + custom_db
            module = load_module(CONFIG_PATH, "config_database_url")
            self.assertEqual(root, module.Settings.PROJECT_ROOT)
            self.assertEqual("sqlite:///" + custom_db, module.Settings.DATABASE_URL)


class StartupDatabaseGuardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def url(self, name: str = "ros_database_v2.db") -> str:
        return "sqlite:///" + os.path.join(self.tmp, name).replace(os.sep, "/")

    def test_v1_legacy_database_named_v2_rejected_without_any_modification(self):
        path = os.path.join(self.tmp, "ros_database_v2.db")
        connection = sqlite3.connect(path)
        try:
            connection.executescript(
                """
                CREATE TABLE sensor_log (id INTEGER PRIMARY KEY, msg TEXT);
                CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);
                INSERT INTO sensor_log (msg) VALUES ('old');
                """
            )
            connection.commit()
        finally:
            connection.close()

        before_hash = sha256(path)
        before_mode = readonly_journal_mode(path)
        before_tables = readonly_tables(path)
        before_files = sorted(os.listdir(self.tmp))

        with self.assertRaises(RuntimeError) as caught:
            check_startup_database(self.url(), require_initialized=True)

        message = str(caught.exception)
        self.assertIn("ROS1(V1)", message)
        self.assertIn("备份或删除", message)
        self.assertIn("python sqlite_create_ros2.py", message)
        self.assertEqual(before_hash, sha256(path))
        self.assertEqual(before_mode, readonly_journal_mode(path))
        self.assertEqual(before_tables, readonly_tables(path))
        self.assertEqual(before_files, sorted(os.listdir(self.tmp)))

    def test_v1_sensors_missing_v2_columns_rejected(self):
        path = os.path.join(self.tmp, "v1_sensors.db")
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "CREATE TABLE Sensors (Sensor_id INTEGER PRIMARY KEY, Device_id INTEGER)"
            )
            connection.commit()
        finally:
            connection.close()

        before_hash = sha256(path)
        with self.assertRaises(RuntimeError) as caught:
            check_startup_database(self.url("v1_sensors.db"), require_initialized=False)

        self.assertIn("Arm_id", str(caught.exception))
        self.assertEqual(before_hash, sha256(path))

    def test_missing_database_raises_and_does_not_create_file(self):
        path = os.path.join(self.tmp, "missing.db")
        self.assertFalse(os.path.exists(path))
        with self.assertRaises(RuntimeError) as caught:
            check_startup_database(self.url("missing.db"), require_initialized=True)
        self.assertIn("不存在或未初始化", str(caught.exception))
        self.assertIn("python sqlite_create_ros2.py", str(caught.exception))
        self.assertFalse(os.path.exists(path))
        self.assertEqual([], [name for name in os.listdir(self.tmp) if name.endswith(".db")])

    def test_zero_byte_database_raises_and_stays_empty(self):
        path = os.path.join(self.tmp, "empty.db")
        with open(path, "wb"):
            pass
        before_hash = sha256(path)
        with self.assertRaises(RuntimeError):
            check_startup_database(self.url("empty.db"), require_initialized=True)
        self.assertEqual(0, os.path.getsize(path))
        self.assertEqual(before_hash, sha256(path))

    def test_database_without_business_tables_raises(self):
        path = os.path.join(self.tmp, "no_tables.db")
        connection = sqlite3.connect(path)
        try:
            connection.execute("CREATE TABLE temporary_only (id INTEGER)")
            connection.execute("DROP TABLE temporary_only")
            connection.commit()
        finally:
            connection.close()
        self.assertEqual([], readonly_tables(path))
        before_hash = sha256(path)
        with self.assertRaises(RuntimeError) as caught:
            check_startup_database(self.url("no_tables.db"), require_initialized=True)
        self.assertIn("不存在或未初始化", str(caught.exception))
        self.assertEqual(before_hash, sha256(path))

    def test_memory_and_non_file_urls_are_skipped(self):
        urls = (
            "sqlite://",
            "sqlite:///:memory:",
            "sqlite:///file:memdb_contract?mode=memory&cache=shared&uri=true",
            "postgresql://user:pass@localhost/db",
        )
        for url in urls:
            with self.subTest(url=url):
                self.assertIsNone(
                    check_startup_database(url, require_initialized=True)
                )

    def test_normal_v2_database_passes_guard(self):
        engine = _make_engine(self.url())
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)

        self.assertIsNone(
            check_startup_database(self.url(), require_initialized=True)
        )
        self.assertEqual(
            23,
            len(readonly_tables(os.path.join(self.tmp, "ros_database_v2.db"))),
        )

    def test_test_runtime_missing_database_allowed_without_creating_file(self):
        path = os.path.join(self.tmp, "test_missing.db")
        with patch("app.db.schema._running_under_tests", return_value=True):
            self.assertIsNone(check_startup_database(self.url("test_missing.db")))
        self.assertFalse(os.path.exists(path))

        with patch("app.db.schema._running_under_tests", return_value=False):
            with self.assertRaises(RuntimeError):
                check_startup_database(self.url("test_missing.db"))
        self.assertFalse(os.path.exists(path))

    def test_explicit_require_initialized_false_allows_missing_without_creating(self):
        path = os.path.join(self.tmp, "explicit_missing.db")
        self.assertIsNone(
            check_startup_database(self.url("explicit_missing.db"), require_initialized=False)
        )
        self.assertFalse(os.path.exists(path))


class SqliteCreateRos2ContractTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.db_path = os.path.join(self.tmp, "ros_database_v2.db")
        self.url = "sqlite:///" + self.db_path.replace(os.sep, "/")
        self.script = load_module(CREATE_SCRIPT_PATH, "sqlite_create_ros2")
        self.script.create_ros2_database(
            self.db_path, verbose=False, seed=True, force=False
        )

    def test_generated_database_has_23_tables_and_zero_readonly_drift(self):
        self.assertEqual(23, self.script.EXPECTED_TABLE_COUNT)
        self.assertEqual("ros_database_v2.db", self.script.V2_DB_NAME)
        self.assertEqual("ros_database_v2.db", os.path.basename(self.script.DB_PATH))
        tables = readonly_tables(self.db_path)
        self.assertEqual(self.script.EXPECTED_TABLE_COUNT, len(tables))
        self.assertEqual(set(Base.metadata.tables), set(tables))

        before_hash = sha256(self.db_path)
        before_mode = readonly_journal_mode(self.db_path)
        before_tables = readonly_tables(self.db_path)

        tool = load_module(DRIFT_TOOL_PATH, "check_schema_drift")
        self.assertEqual(0, tool.check(self.url, quiet=True))

        self.assertEqual(before_hash, sha256(self.db_path))
        self.assertEqual(before_mode, readonly_journal_mode(self.db_path))
        self.assertEqual(before_tables, readonly_tables(self.db_path))

        # 启动防呆的 V1 判定口径必须与建库脚本 detect_v1_contamination 一致。
        self.assertEqual(tuple(self.script._V1_ONLY_TABLES), tuple(_V1_ONLY_TABLES))
        self.assertEqual(
            {k: tuple(v) for k, v in self.script._V2_REQUIRED_COLUMNS.items()},
            {k: tuple(v) for k, v in _V2_REQUIRED_COLUMNS.items()},
        )

    def test_script_rejects_ros1_main_database_names_without_creating_file(self):
        for name in ("ros_database.db", "ros_database.sqlite", "ros_database.sqlite3"):
            with self.subTest(name=name):
                target = os.path.join(self.tmp, name)
                with self.assertRaises(SystemExit) as caught:
                    self.script.create_ros2_database(
                        target, verbose=False, seed=True, force=False
                    )
                self.assertIn("ROS1", str(caught.exception))
                self.assertFalse(os.path.exists(target))

    def test_startup_guard_and_schema_chain_pass(self):
        self.assertIsNone(
            check_startup_database(self.url, require_initialized=True)
        )

        engine = _make_engine(self.url)
        self.addCleanup(engine.dispose)
        check_trace_workflow_schema(engine)
        report = ensure_schema(engine)
        self.assertEqual({"missing_tables": [], "tables": []}, report)
        self.assertEqual(
            {"missing_tables": [], "tables": []}, ensure_schema(engine)
        )

    def test_seeded_admin_and_v2_devices_match_models(self):
        engine = _make_engine(self.url)
        self.addCleanup(engine.dispose)
        with Session(engine) as session:
            admin = session.query(models.User).filter_by(User_name="admin").one()
            self.assertEqual(1, admin.Type_id)
            self.assertTrue(verify_password("123456", admin.Password))

            module = session.query(models.Module).one()
            self.assertEqual(0, module.Module_id)
            self.assertEqual("0", module.Module_address)
            self.assertIsNotNone(module.Module_row_id)

            units = (
                session.query(models.Unit)
                .filter_by(Module_id=0)
                .order_by(models.Unit.Arm_id)
                .all()
            )
            self.assertEqual([21, 22, 23, 24, 25], [unit.Arm_id for unit in units])
            unit_by_arm = {unit.Arm_id: unit for unit in units}

            sensors = session.query(models.Sensor).filter_by(Module_id=0).all()
            self.assertEqual(25, len(sensors))
            self.assertEqual(
                set(range(1, 16)) | set(range(31, 36)) | set(range(36, 41)),
                {sensor.Device_id for sensor in sensors},
            )
            self.assertTrue(all(sensor.Arm_id in unit_by_arm for sensor in sensors))

            first_axis = (
                session.query(models.Sensor)
                .filter_by(Module_id=0, Device_id=1)
                .one()
            )
            work = session.query(models.Work).filter_by(Work_id=1).one()
            self.assertEqual(0, work.Module_id)
            self.assertEqual(unit_by_arm[21].Unit_id, work.Unit_id)
            self.assertEqual(first_axis.Sensor_id, work.Sensor_id)

            self.assertEqual(
                [1, 2],
                [row[0] for row in session.query(models.ControlSafety.Safety_id)
                 .order_by(models.ControlSafety.Safety_id).all()],
            )
            settings = session.query(models.RosDebugSettings).one()
            self.assertEqual(1, settings.Setting_id)


if __name__ == "__main__":
    unittest.main()
