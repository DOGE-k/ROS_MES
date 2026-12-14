import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import task as task_api
from app.api.endpoints import workflow as workflow_api
from app.db import models
from app.db.database import Base


class TaskLifecycleTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        self.db = TestingSession()
        self.user = models.User(
            User_id=1,
            User_name="admin",
            Password="x",
            Type_id=1,
            Creator_id=1,
        )
        self.operator = models.User(
            User_id=2,
            User_name="op1",
            Password="x",
            Type_id=2,
            Creator_id=1,
        )
        self.workflow = models.Workflow(
            Workflow_id=10,
            Workflow_name="主流程",
            Creator_id=1,
        )
        self.db.add_all([self.user, self.operator, self.workflow])
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def _create_task(self, name="任务A", assignee_id=None, workflow_id=10):
        res = task_api.create_task(
            task_api.TaskCreate(
                Taskname=name,
                Workflow_ID=workflow_id,
                TaskAssignment_id=assignee_id,
            ),
            db=self.db,
            current_user=self.user,
        )
        return res["data"]

    def test_unbound_trace_snapshot_survives_bind_and_unbind(self):
        self.db.execute(text("PRAGMA foreign_keys=ON"))
        self.assertEqual(self.db.scalar(text("PRAGMA foreign_keys")), 1)
        tid = self._create_task(workflow_id=None)["Task_ID"]
        task_api.start_task(tid, self.db, self.user)
        progress = task_api.add_task_progress(
            tid, task_api.ProgressCreate(Notes="工件一"), self.db, self.user
        )
        self.assertIsNone(progress["data"]["Workflow_ID"])
        task_api.pause_task(tid, self.db, self.user)
        task_api.update_task(tid, task_api.TaskUpdate(Workflow_ID=10), self.db, self.user)
        task_api.resume_task(tid, self.db, self.user)
        task_api.finish_task(tid, self.db, self.user)
        task_api.update_task(tid, task_api.TaskUpdate(Workflow_ID=None), self.db, self.user)
        history = task_api.get_task_tracing(tid, self.db, self.user)["data"]
        history.sort(key=lambda row: row["TasksTracing_ID"])
        self.assertEqual([r["Workflow_ID"] for r in history],
                         [None, None, None, 10, 10, 10, None])
        self.assertTrue(all(r["operater_ID"] == 1 and r["operate_time"] for r in history))
        task_api.delete_task(tid, self.db, self.user)
        self.assertEqual(self.db.query(models.TasksTracing).count(), 8)
        self.assertIsNone(self.db.query(models.TasksTracing).filter_by(Operate_type=6).one().Workflow_id)
        self.assertFalse(self.db.execute(text("PRAGMA foreign_key_check")).all())

    def test_dispatch_mixed_workflows_with_foreign_keys_and_rollback(self):
        from sqlalchemy.exc import IntegrityError

        self.db.execute(text("PRAGMA foreign_keys=ON"))
        ids = [self._create_task(name, workflow_id=wid)["Task_ID"]
               for name, wid in zip("ABC", [None, 10, None])]
        for tid in ids[:2]:
            task_api.start_task(tid, self.db, self.user)
        self.db.execute(text("""
            CREATE TRIGGER reject_dispatch BEFORE INSERT ON Tasks_tracing
            WHEN NEW.Operate_type = 5 BEGIN SELECT RAISE(ABORT, 'test'); END
        """))
        self.db.commit()
        with self.assertRaises(IntegrityError):
            task_api.dispatch_task(ids[2], self.db, self.user)
        self.assertEqual(self.db.execute(text("SELECT Status FROM Tasks ORDER BY Task_id")).scalars().all(),
                         [2, 2, 0])
        self.assertEqual(self.db.query(models.TasksTracing).count(), 2)
        self.db.execute(text("DROP TRIGGER reject_dispatch"))
        task_api.dispatch_task(ids[2], self.db, self.user)
        self.assertEqual(self.db.execute(text(
            "SELECT Task_id, Operate_type, Workflow_id FROM Tasks_tracing "
            "WHERE Operate_type IN (1,5) ORDER BY Task_id"
        )).all(), [(ids[0], 1, None), (ids[1], 1, 10), (ids[2], 5, None)])
        self.assertFalse(self.db.execute(text("PRAGMA foreign_key_check")).all())

    def test_invalid_workflow_is_not_an_unbound_task(self):
        self.workflow.Del_flag = True
        self.db.commit()
        for invalid in (0, 10, 999):
            with self.assertRaises(HTTPException) as err:
                self._create_task(workflow_id=invalid)
            self.assertEqual(err.exception.status_code, 409)
        tid = self._create_task(workflow_id=None)["Task_ID"]
        with self.assertRaises(HTTPException) as err:
            task_api.update_task(tid, task_api.TaskUpdate(Workflow_ID=999), self.db, self.user)
        self.assertEqual(err.exception.status_code, 409)
        self.db.rollback()
        self.assertIsNone(self.db.get(models.Task, tid).Workflow_id)
        self.assertEqual(self.db.query(models.TasksTracing).count(), 0)

    def test_legacy_trace_table_is_reported_but_not_auto_rebuilt(self):
        from app.db.schema import ensure_schema
        engine = self.db.get_bind()
        with engine.begin() as conn:
            ddl = conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='Tasks_tracing'").scalar_one()
            self.assertIn('"Workflow_id" INTEGER,', ddl)
            conn.exec_driver_sql("DROP TABLE Tasks_tracing")
            conn.exec_driver_sql(ddl.replace('"Workflow_id" INTEGER,', '"Workflow_id" INTEGER NOT NULL,'))
            conn.exec_driver_sql("INSERT INTO Tasks_tracing (Task_id, Operate_type, Workflow_id, Operator_id) "
                                 "VALUES (1, 0, 0, 1)")
        self.assertEqual(ensure_schema(engine, dry_run=True)["tables"][0]["relax"], ["Workflow_id"])
        with self.assertRaisesRegex(RuntimeError, "未自动迁移"):
            ensure_schema(engine)
        self.assertEqual(self.db.scalar(text("SELECT Workflow_id FROM Tasks_tracing")), 0)
        self.assertEqual(self.db.scalar(text(
            """SELECT "notnull" FROM pragma_table_info('Tasks_tracing') WHERE name='Workflow_id'"""
        )), 1)

    def test_dispatch_all_running_and_rollback_on_trace_failure(self):
        from sqlalchemy.exc import IntegrityError

        ids = [self._create_task(name)["Task_ID"] for name in "ABC"]
        assigned = self._create_task("D", assignee_id=2)["Task_ID"]
        for task_id in ids[:2]:
            task_api.start_task(task_id, self.db, self.user)

        def states():
            return self.db.execute(text("SELECT Status FROM Tasks ORDER BY Task_id")).scalars().all()

        def traces():
            return self.db.execute(text(
                "SELECT Task_id, Operate_type FROM Tasks_tracing ORDER BY Tasks_tracing_id"
            )).all()

        self.db.execute(text("""
            CREATE TRIGGER fail_dispatch BEFORE INSERT ON Tasks_tracing
            WHEN NEW.Operate_type = 5 BEGIN SELECT RAISE(ABORT, 'test'); END
        """))
        self.db.commit()
        with self.assertRaises(IntegrityError):
            task_api.dispatch_task(ids[2], self.db, self.user)
        self.assertEqual(states(), [2, 2, 0, 1])
        self.assertEqual(traces(), [(ids[0], 0), (ids[1], 0)])
        self.db.execute(text("DROP TRIGGER fail_dispatch"))
        task_api.dispatch_task(ids[2], self.db, self.user)
        self.assertEqual(states(), [4, 4, 2, 1])
        self.assertEqual(traces()[2:], [(ids[0], 1), (ids[1], 1), (ids[2], 5)])
        self.assertEqual(task_api.get_task(assigned, self.db, self.user)["data"]["Status"], 1)
        self.assertFalse(self.db.execute(text("PRAGMA foreign_key_check")).all())

    def test_text_storage_keeps_v2_semantics(self):
        for name in "ABC":
            self._create_task(name)
        # 仅内存夹具使用 TEXT 亲和性，避免 INTEGER 自动转换掩盖问题。
        ddl = self.db.scalar(text("SELECT sql FROM sqlite_master WHERE name='Tasks'"))
        self.db.execute(text(ddl.replace('"Tasks"', '"TextTasks"', 1).replace('"Status" INTEGER', '"Status" TEXT')))
        self.db.execute(text('INSERT INTO TextTasks SELECT * FROM Tasks'))
        self.db.execute(text('DROP TABLE Tasks'))
        self.db.execute(text('ALTER TABLE TextTasks RENAME TO Tasks'))
        self.db.execute(text("UPDATE Tasks SET Status = Task_id % 3"))
        self.db.commit()
        self.assertEqual(self.db.scalar(text("SELECT typeof(Status) FROM Tasks")), "text")
        task_api.dispatch_task(3, self.db, self.user)
        self.assertEqual(self.db.execute(text("SELECT Status FROM Tasks ORDER BY Task_id")).scalars().all(),
                         ["1", "4", "2"])

    def test_create_and_update_assignment_transitions_between_0_and_1_with_edit_tracing(self):
        unassigned = self._create_task(name="待分配任务", assignee_id=None)
        self.assertEqual(unassigned["Status"], 0)
        self.assertIsInstance(unassigned["Status"], int)

        assigned_at_create = self._create_task(name="直接分配任务", assignee_id=2)
        self.assertEqual(assigned_at_create["Status"], 1)

        # 0 -> 1 via update_task setting TaskAssignment_id
        updated = task_api.update_task(
            unassigned["Task_ID"],
            task_api.TaskUpdate(TaskAssignment_id=2),
            db=self.db,
            current_user=self.user,
        )["data"]
        self.assertEqual(updated["Status"], 1)
        self.assertEqual(updated["TaskAssignment_id"], 2)

        # 1 -> 0 via update_task clearing TaskAssignment_id
        reverted = task_api.update_task(
            unassigned["Task_ID"],
            task_api.TaskUpdate(TaskAssignment_id=None),
            db=self.db,
            current_user=self.user,
        )["data"]
        self.assertEqual(reverted["Status"], 0)
        self.assertIsNone(reverted["TaskAssignment_id"])

        # Both edits wrote Operate_type=4 (编辑)
        tracings = task_api.get_task_tracing(
            unassigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual([t["operate_type"] for t in tracings], [4, 4])

    def test_full_five_state_transitions_and_tracing_codes_0_to_6(self):
        t_unassigned = self._create_task(name="未分配启动", assignee_id=None)
        t_assigned = self._create_task(name="已分配启动", assignee_id=2)

        # Cannot pause, resume, or finish unstarted tasks (0 / 1)
        for tid in (t_unassigned["Task_ID"], t_assigned["Task_ID"]):
            with self.assertRaises(HTTPException) as ctx:
                task_api.pause_task(tid, db=self.db, current_user=self.user)
            self.assertEqual(ctx.exception.status_code, 400)
            with self.assertRaises(HTTPException) as ctx:
                task_api.resume_task(tid, db=self.db, current_user=self.user)
            self.assertEqual(ctx.exception.status_code, 400)
            with self.assertRaises(HTTPException) as ctx:
                task_api.finish_task(tid, db=self.db, current_user=self.user)
            self.assertEqual(ctx.exception.status_code, 400)

        # 0 -> 2 (start, operate_type=0)
        started0 = task_api.start_task(
            t_unassigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(started0["Status"], 2)

        # Running task (2) cannot be deleted or started or resumed
        with self.assertRaises(HTTPException) as ctx:
            task_api.delete_task(t_unassigned["Task_ID"], db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(HTTPException) as ctx:
            task_api.start_task(t_unassigned["Task_ID"], db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 400)
        with self.assertRaises(HTTPException) as ctx:
            task_api.resume_task(t_unassigned["Task_ID"], db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 400)

        # 2 -> 4 (pause, operate_type=1)
        paused = task_api.pause_task(
            t_unassigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(paused["Status"], 4)

        # 4 -> 2 (resume, operate_type=2)
        resumed = task_api.resume_task(
            t_unassigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(resumed["Status"], 2)

        # 2 -> 3 (finish, operate_type=3)
        finished_from_running = task_api.finish_task(
            t_unassigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(finished_from_running["Status"], 3)

        # Finished task (3) cannot be started, paused, resumed, finished again, or dispatched
        for fn in (
            task_api.start_task,
            task_api.pause_task,
            task_api.resume_task,
            task_api.finish_task,
            task_api.dispatch_task,
        ):
            with self.assertRaises(HTTPException) as ctx:
                fn(t_unassigned["Task_ID"], db=self.db, current_user=self.user)
            self.assertEqual(ctx.exception.status_code, 400)

        # Progress record (operate_type=4) and delete (operate_type=6)
        task_api.add_task_progress(
            t_unassigned["Task_ID"],
            task_api.ProgressCreate(Notes='{"piece_code":"P001"}'),
            db=self.db,
            current_user=self.user,
        )
        task_api.delete_task(
            t_unassigned["Task_ID"], db=self.db, current_user=self.user
        )

        # Verify operate_type sequence on t_unassigned in DB: 0, 1, 2, 3, 4, 6
        rows = (
            self.db.query(models.TasksTracing)
            .filter(models.TasksTracing.Task_id == t_unassigned["Task_ID"])
            .order_by(models.TasksTracing.Tasks_tracing_id.asc())
            .all()
        )
        self.assertEqual([r.Operate_type for r in rows], [0, 1, 2, 3, 4, 6])

        # Also test 1 -> 2 -> 4 -> 3 (finish from paused)
        started1 = task_api.start_task(
            t_assigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(started1["Status"], 2)
        paused1 = task_api.pause_task(
            t_assigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(paused1["Status"], 4)
        finished_from_paused = task_api.finish_task(
            t_assigned["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(finished_from_paused["Status"], 3)

    def test_dispatch_preempts_running_task_and_writes_operate_type_5_and_1(self):
        t1 = self._create_task(name="运行任务", assignee_id=2)
        t2 = self._create_task(name="待调度任务", assignee_id=None)

        task_api.start_task(t1["Task_ID"], db=self.db, current_user=self.user)

        # Dispatch t2 (0 -> 2) preempts t1 (2 -> 4)
        dispatched = task_api.dispatch_task(
            t2["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(dispatched["Status"], 2)

        t1_after = task_api.get_task(
            t1["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(t1_after["Status"], 4)

        # Dispatch paused t1 (4 -> 2) preempts t2 (2 -> 4)
        dispatched_back = task_api.dispatch_task(
            t1["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(dispatched_back["Status"], 2)

        t2_after = task_api.get_task(
            t2["Task_ID"], db=self.db, current_user=self.user
        )["data"]
        self.assertEqual(t2_after["Status"], 4)

        # Running task cannot be dispatched again
        with self.assertRaises(HTTPException) as ctx:
            task_api.dispatch_task(t1["Task_ID"], db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 400)

        t2_ops = [
            r.Operate_type
            for r in self.db.query(models.TasksTracing)
            .filter(models.TasksTracing.Task_id == t2["Task_ID"])
            .order_by(models.TasksTracing.Tasks_tracing_id.asc())
            .all()
        ]
        self.assertEqual(t2_ops, [5, 1])

    def test_status_filter_and_legacy_string_status_compatibility(self):
        t0 = self._create_task(name="状态0", assignee_id=None)
        t1 = self._create_task(name="状态1", assignee_id=2)
        t2 = self._create_task(name="状态2", assignee_id=2)
        task_api.start_task(t2["Task_ID"], db=self.db, current_user=self.user)

        # Insert legacy string status '3' directly via raw SQLite SQL
        self.db.execute(
            text(
                "INSERT INTO Tasks (Task_name, Creator_id, Status, Del_flag) "
                "VALUES ('遗留字符串完成态', 1, '3', 0)"
            )
        )
        self.db.commit()

        for expected_status, expected_names in (
            (0, ["状态0"]),
            (1, ["状态1"]),
            (2, ["状态2"]),
            (3, ["遗留字符串完成态"]),
            (4, []),
        ):
            items = task_api.list_tasks(
                status=expected_status, db=self.db, current_user=self.user
            )["data"]
            self.assertEqual([i["Taskname"] for i in items], expected_names)
            for item in items:
                self.assertIsInstance(item["Status"], int)
                self.assertEqual(item["Status"], expected_status)

        # Out-of-range status returns 422
        with self.assertRaises(HTTPException) as ctx:
            task_api.list_tasks(status=9, db=self.db, current_user=self.user)
        self.assertEqual(ctx.exception.status_code, 422)

    def test_soft_deleted_workflow_keeps_bound_task_lifecycle_and_original_ids(self):
        self.db.execute(text("PRAGMA foreign_keys=ON"))
        self.assertEqual(self.db.scalar(text("PRAGMA foreign_keys")), 1)
        self.db.add(models.Workflow(Workflow_id=11, Workflow_name="副流程", Creator_id=1))
        self.db.commit()

        task_a = self._create_task("任务A", workflow_id=10)["Task_ID"]
        task_b = self._create_task("任务B", workflow_id=11)["Task_ID"]
        task_c = self._create_task("任务C", workflow_id=10)["Task_ID"]

        task_api.start_task(task_a, self.db, self.user)
        # 模拟存量数据：工作流已被软删，但任务仍保留原外键编号。
        self.workflow.Del_flag = True
        self.db.commit()

        # 已绑定任务的启动/暂停/恢复/调度抢占/结束都必须照常成功。
        self.assertEqual(
            task_api.start_task(task_c, self.db, self.user)["data"]["Status"], 2
        )
        self.assertEqual(
            task_api.pause_task(task_a, self.db, self.user)["data"]["Status"], 4
        )
        self.assertEqual(
            task_api.resume_task(task_a, self.db, self.user)["data"]["Status"], 2
        )
        self.assertEqual(
            task_api.dispatch_task(task_b, self.db, self.user)["data"]["Status"], 2
        )
        self.assertEqual(task_api.get_task(task_a, self.db, self.user)["data"]["Status"], 4)
        self.assertEqual(
            task_api.finish_task(task_a, self.db, self.user)["data"]["Status"], 3
        )
        task_api.finish_task(task_c, self.db, self.user)

        rows = self.db.execute(text(
            "SELECT Task_id, Operate_type, Workflow_id FROM Tasks_tracing "
            "ORDER BY Tasks_tracing_id"
        )).all()
        by_task = {}
        for task_id, operate_type, workflow_id in rows:
            by_task.setdefault(task_id, []).append((operate_type, workflow_id))
        self.assertEqual(by_task[task_a], [(0, 10), (1, 10), (2, 10), (1, 10), (3, 10)])
        self.assertEqual(by_task[task_b], [(5, 11)])
        self.assertEqual(by_task[task_c], [(0, 10), (1, 10), (3, 10)])
        self.assertTrue(all(wid == 10 for _, wid in by_task[task_a]))
        self.assertTrue(all(wid is not None and wid != 0 for _, _, wid in rows))
        self.assertFalse(self.db.execute(text("PRAGMA foreign_key_check")).all())

    def test_delete_workflow_rejected_while_active_task_references_it(self):
        self.db.execute(text("PRAGMA foreign_keys=ON"))
        self.db.add(models.Workflow(Workflow_id=11, Workflow_name="副流程", Creator_id=1))
        self.db.commit()

        task_a = self._create_task("占用任务A", workflow_id=10)["Task_ID"]

        def assert_delete_blocked(workflow_id):
            with self.assertRaises(HTTPException) as ctx:
                workflow_api.delete_workflow(workflow_id, self.db, self.user)
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertIn("该工作流仍被任务", ctx.exception.detail)
            self.assertTrue(self.db.get(models.Workflow, workflow_id).Del_flag is False)

        # 0 待分配 / 1 已分配 / 2 进行中 / 4 已暂停 都视为活跃引用。
        assert_delete_blocked(10)
        task_api.update_task(
            task_a, task_api.TaskUpdate(TaskAssignment_id=2), self.db, self.user
        )
        assert_delete_blocked(10)
        task_api.start_task(task_a, self.db, self.user)
        assert_delete_blocked(10)
        task_api.pause_task(task_a, self.db, self.user)
        assert_delete_blocked(10)

        with self.assertRaises(HTTPException) as ctx:
            workflow_api.delete_workflow(10, self.db, self.user)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("占用任务A", ctx.exception.detail)

        # 完成后不再阻断删除。
        task_api.finish_task(task_a, self.db, self.user)
        deleted = workflow_api.delete_workflow(10, self.db, self.user)
        self.assertEqual(deleted["data"]["Workflow_ID"], 10)
        self.assertTrue(self.db.get(models.Workflow, 10).Del_flag)

        # 解绑后也不再阻断删除。
        task_b = self._create_task("占用任务B", workflow_id=11)["Task_ID"]
        assert_delete_blocked(11)
        task_api.update_task(
            task_b, task_api.TaskUpdate(Workflow_ID=None), self.db, self.user
        )
        deleted_b = workflow_api.delete_workflow(11, self.db, self.user)
        self.assertEqual(deleted_b["data"]["Workflow_ID"], 11)
        self.assertTrue(self.db.get(models.Workflow, 11).Del_flag)

        # 已被软删的工作流走既有 404 路径，不会被新拦截永久卡住。
        with self.assertRaises(HTTPException) as ctx:
            workflow_api.delete_workflow(10, self.db, self.user)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_binding_or_rebinding_to_soft_deleted_workflow_rejected(self):
        self.db.add(models.Workflow(Workflow_id=11, Workflow_name="副流程", Creator_id=1))
        self.db.commit()
        self.workflow.Del_flag = True
        self.db.commit()

        with self.assertRaises(HTTPException) as ctx:
            self._create_task("新建绑定软删工作流", workflow_id=10)
        self.assertEqual(ctx.exception.status_code, 409)

        bound = self._create_task("已绑任务", workflow_id=11)["Task_ID"]
        with self.assertRaises(HTTPException) as ctx:
            task_api.update_task(
                bound, task_api.TaskUpdate(Workflow_ID=10), self.db, self.user
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.db.rollback()
        self.assertEqual(self.db.get(models.Task, bound).Workflow_id, 11)

        unbound = self._create_task("未绑任务", workflow_id=None)["Task_ID"]
        with self.assertRaises(HTTPException) as ctx:
            task_api.update_task(
                unbound, task_api.TaskUpdate(Workflow_ID=10), self.db, self.user
            )
        self.assertEqual(ctx.exception.status_code, 409)
        self.db.rollback()
        self.assertIsNone(self.db.get(models.Task, unbound).Workflow_id)
        self.assertEqual(self.db.query(models.TasksTracing).count(), 0)

    def test_dangling_workflow_reference_still_rejected_on_task_operations(self):
        self.db.execute(text("PRAGMA foreign_keys=OFF"))
        self.db.execute(text(
            "INSERT INTO Tasks (Task_name, Workflow_id, Creator_id, Status, Del_flag) "
            "VALUES ('悬空任务', 999, 1, 0, 0)"
        ))
        self.db.commit()
        task_id = self.db.scalar(text("SELECT Task_id FROM Tasks WHERE Task_name='悬空任务'"))
        self.db.execute(text("PRAGMA foreign_keys=ON"))
        self.assertEqual(self.db.scalar(text("PRAGMA foreign_keys")), 1)

        for call in (
            lambda: task_api.start_task(task_id, self.db, self.user),
            lambda: task_api.add_task_progress(
                task_id, task_api.ProgressCreate(Notes="进度"), self.db, self.user
            ),
        ):
            with self.assertRaises(HTTPException) as ctx:
                call()
            self.assertEqual(ctx.exception.status_code, 409)
            self.db.rollback()
            self.assertEqual(self.db.get(models.Task, task_id).Status, 0)
            self.assertEqual(self.db.query(models.TasksTracing).count(), 0)

        # 改绑到活跃工作流后即可正常启动并写入原编号。
        dangling = self.db.get(models.Task, task_id)
        dangling.Workflow_id = 10
        self.db.commit()
        self.assertEqual(task_api.start_task(task_id, self.db, self.user)["data"]["Status"], 2)
        self.assertEqual(
            self.db.scalar(text("SELECT Workflow_id FROM Tasks_tracing WHERE Task_id=:id"),
                            {"id": task_id}),
            10,
        )


if __name__ == "__main__":
    unittest.main()
