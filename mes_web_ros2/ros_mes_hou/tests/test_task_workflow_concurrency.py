import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_user
from app.api.endpoints import task as task_api
from app.api.endpoints import workflow as workflow_api
from app.db import models
from app.db.database import Base, get_db


class TaskWorkflowConcurrencyTest(unittest.TestCase):
    """文件型 SQLite 下工作流删除与任务绑定/改绑的真实双连接交错测试。"""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory(prefix="mes_pr62_conc_")
        db_path = os.path.join(self._tmpdir.name, "synthetic.db")
        self.engine = create_engine(
            "sqlite:///" + db_path.replace("\\", "/"),
            connect_args={"check_same_thread": False, "timeout": 30},
            poolclass=NullPool,
        )

        @event.listens_for(self.engine, "connect")
        def _on_connect(dbapi_conn, _record):
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=30000")
            finally:
                cursor.close()

        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(
            autocommit=False, autoflush=False, bind=self.engine
        )
        with self.SessionLocal() as db:
            db.add(
                models.User(
                    User_id=1, User_name="admin", Password="x", Type_id=1, Creator_id=1
                )
            )
            db.add_all(
                [
                    models.Workflow(Workflow_id=14, Workflow_name="wf14", Creator_id=1),
                    models.Workflow(Workflow_id=15, Workflow_name="wf15", Creator_id=1),
                ]
            )
            db.commit()

        app = FastAPI()
        app.include_router(task_api.router, prefix="/api/task")
        app.include_router(workflow_api.workflow_router, prefix="/api/workflow")

        def override_get_db():
            db = self.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(User_ID=1)
        self._client_cm = TestClient(app)
        self.client = self._client_cm.__enter__()

    def tearDown(self):
        try:
            self._client_cm.__exit__(None, None, None)
        finally:
            try:
                self.engine.dispose()
            finally:
                self._tmpdir.cleanup()

    def _seed_unbound_task(self, name="待改绑"):
        with self.SessionLocal() as db:
            task = models.Task(
                Task_name=name,
                Workflow_id=None,
                Creator_id=1,
                Status=0,
                Del_flag=False,
            )
            db.add(task)
            db.commit()
            db.refresh(task)
            return task.Task_ID

    def _run_interleaved(self, first_request, second_request, pause_prefixes):
        """让首个请求停在写入前（修复前即校验后写入前的窗口），再放行第二个请求。

        修复后首个请求已持有 SQLite 写锁，第二个请求会停在 BEGIN IMMEDIATE；
        修复前没有写锁，第二个请求会在首个请求暂停期间完成并提交。
        """
        first_paused = threading.Event()
        second_lock_attempted = threading.Event()
        release_first = threading.Event()

        def before_cursor_execute(
            conn, cursor, statement, parameters, context, executemany
        ):
            if not first_paused.is_set():
                if any(statement.startswith(prefix) for prefix in pause_prefixes):
                    first_paused.set()
                    release_first.wait(10)
            elif statement.strip().upper() == "BEGIN IMMEDIATE":
                second_lock_attempted.set()

        event.listen(self.engine, "before_cursor_execute", before_cursor_execute)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first_future = pool.submit(first_request)
                self.assertTrue(
                    first_paused.wait(10),
                    "首个请求未到达校验后写入前的交错点",
                )
                second_future = pool.submit(second_request)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if second_future.done() or second_lock_attempted.is_set():
                        break
                    time.sleep(0.01)
                release_first.set()
                return (
                    first_future.result(timeout=10),
                    second_future.result(timeout=10),
                )
        finally:
            release_first.set()
            event.remove(self.engine, "before_cursor_execute", before_cursor_execute)

    def _assert_no_orphan_task_bound_to_deleted_workflow(self):
        with self.SessionLocal() as db:
            orphan_rows = db.execute(
                text(
                    "SELECT t.Task_id FROM Tasks t "
                    "JOIN Workflows w ON t.Workflow_id = w.Workflow_id "
                    "WHERE t.Status = 0 AND w.Del_flag = 1"
                )
            ).all()
            self.assertEqual(orphan_rows, [])
            self.assertEqual(db.execute(text("PRAGMA foreign_key_check")).all(), [])

    def test_delete_first_then_create_rejects_late_binding(self):
        first, second = self._run_interleaved(
            lambda: self.client.delete("/api/workflow/14"),
            lambda: self.client.post(
                "/api/task/create", json={"Taskname": "bindnew", "Workflow_ID": 14}
            ),
            ('UPDATE "Workflows"',),
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self._assert_no_orphan_task_bound_to_deleted_workflow()
        with self.SessionLocal() as db:
            self.assertTrue(db.get(models.Workflow, 14).Del_flag)
            self.assertEqual(
                db.query(models.Task).filter_by(Task_name="bindnew").count(), 0
            )

    def test_create_first_then_delete_rejects_late_deletion(self):
        first, second = self._run_interleaved(
            lambda: self.client.post(
                "/api/task/create", json={"Taskname": "bindnew", "Workflow_ID": 14}
            ),
            lambda: self.client.delete("/api/workflow/14"),
            ('INSERT INTO "Tasks"',),
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self._assert_no_orphan_task_bound_to_deleted_workflow()
        with self.SessionLocal() as db:
            self.assertFalse(db.get(models.Workflow, 14).Del_flag)
            task = db.query(models.Task).filter_by(Task_name="bindnew").one()
            self.assertEqual(task.Workflow_id, 14)
            self.assertEqual(task.Status, 0)

    def test_delete_first_then_rebind_rejects_late_update(self):
        task_id = self._seed_unbound_task()
        first, second = self._run_interleaved(
            lambda: self.client.delete("/api/workflow/15"),
            lambda: self.client.put(
                f"/api/task/{task_id}", json={"Workflow_ID": 15}
            ),
            ('UPDATE "Workflows"',),
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self._assert_no_orphan_task_bound_to_deleted_workflow()
        with self.SessionLocal() as db:
            self.assertTrue(db.get(models.Workflow, 15).Del_flag)
            self.assertIsNone(db.get(models.Task, task_id).Workflow_id)

    def test_rebind_first_then_delete_rejects_late_deletion(self):
        task_id = self._seed_unbound_task()
        first, second = self._run_interleaved(
            lambda: self.client.put(
                f"/api/task/{task_id}", json={"Workflow_ID": 15}
            ),
            lambda: self.client.delete("/api/workflow/15"),
            ('UPDATE "Tasks"', 'INSERT INTO "Tasks"'),
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 409)
        self._assert_no_orphan_task_bound_to_deleted_workflow()
        with self.SessionLocal() as db:
            self.assertFalse(db.get(models.Workflow, 15).Del_flag)
            task = db.get(models.Task, task_id)
            self.assertEqual(task.Workflow_id, 15)
            self.assertEqual(task.Status, 0)


if __name__ == "__main__":
    unittest.main()
