import asyncio
import logging
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from fastapi import HTTPException

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.logging_setup import LOG_DATE_FORMAT, LOG_FORMAT, REQUEST_KIND, RouterFormatter
from app.core.request_log import RequestLogMiddleware
from app.db.database import Base
from app.api.endpoints import module, coordination, control
from app.ros.base import RosbridgeError
from app.ros.control_session import ControlSessionManager
from app.ros.finetuning_batch import BatchManager


class LoggingCompletenessTest(unittest.TestCase):
    def test_router_formatter_preserves_full_uuid_and_query_string(self):
        formatter = RouterFormatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT, color=False)
        target = "/api/control/session/64ae1577-e6c9-41d2-8308-f27bfdc49cbc/resume?ttl_seconds=1800"
        record = logging.LogRecord(
            name="app.core.request_log",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="request",
            args=(),
            exc_info=None,
        )
        record.kind = REQUEST_KIND
        record.status = 200
        record.method = "POST"
        record.target = target
        record.elapsed_ms = 12.3
        record.request_id = "abcd1234"
        record.note = ""

        rendered = formatter.format(record)
        self.assertIn(target, rendered)
        self.assertNotIn("…", rendered)
        self.assertIn("rid=abcd1234", rendered)

    @patch.dict("os.environ", {"ROS_VERSION": "2"})
    def test_control_session_emits_lifecycle_logs(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        sessions = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        manager = ControlSessionManager()

        with sessions() as db, self.assertLogs("app.ros.control_session", level="INFO") as logs:
            created = manager.create(
                db, module_id=0, seg=0, unit_ids=[21], device_id=17, x=1, y=1, connection_revision=5,
            )
            manager.append(
                db, created["id"], module_id=1, seg=1, unit_ids=[22], device_id=18, x=1, y=2, current_revision=5,
            )
            manager.close(db, created["id"])

        joined = "\n".join(logs.output)
        self.assertIn("会话已创建", joined)
        self.assertIn(created["id"][:8], joined)
        self.assertNotIn(created["id"], joined)
        self.assertIn("会话追加绑定", joined)
        self.assertIn("module=0 seg=0 arms=[21]", joined)
        self.assertIn("module=1 seg=1 arms=[22]", joined)
        self.assertIn("会话已失效", joined)
        engine.dispose()

    def test_batch_assert_available_logs_block_reason(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        sessions = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        manager = BatchManager(sessions=sessions)
        manager.set_safety("stop_sent", mode="real")

        with sessions() as db, self.assertLogs("app.ros.finetuning_batch", level="WARNING") as logs:
            with self.assertRaises(HTTPException) as ctx:
                manager.assert_available(db, 17, 1, mode="real")
        self.assertEqual(409, ctx.exception.status_code)
        joined = "\n".join(logs.output)
        self.assertIn("批次下发被拦截", joined)
        self.assertIn("模块=17 unit=1", joined)
        self.assertIn("急停联锁尚未解除", joined)
        engine.dispose()

    @patch.dict("os.environ", {"ROS_VERSION": "2"})
    def test_partial_binding_and_job_logs_hide_payload(self):
        dispatcher = Mock(revision=2, connection_settings={"drawing_mode": "mock"})
        dispatcher.dispatch.side_effect = [{"confirmed": True}, RosbridgeError("private-value")]
        with self.assertLogs(module.logger) as logs, self.assertRaises(HTTPException) as err:
            module.lock_and_dispatch_module(dict(x=0, y=0, module_id=0, unit_ids=[21, 22, 23],
                                                  secret="private-value"), dispatcher=dispatcher)
        self.assertEqual(err.exception.status_code, 502)
        self.assertEqual([r.levelname for r in logs.records], ["INFO", "WARNING"])
        self.assertIn("confirmed=[21] pending=[22, 23]", logs.output[-1])
        self.assertNotIn("private-value", str(logs.output))
        dispatcher.dispatch.side_effect = None
        dispatcher.dispatch.return_value = {"simulated": True}
        dispatcher.operation.return_value = nullcontext()
        job = {"session_id": "private-value", "bindings": [{"seg": 0, "arm_ids": [21, 22]}]}
        with patch.object(coordination, "_drawing_targets", return_value=({"module_id": 0, "unit_id": 21}, job)), \
                self.assertLogs(coordination.logger) as logs:
            coordination.send_coordination({"drawing_source": "builtin_mock"}, dispatcher=dispatcher)
        self.assertIn("seg_arms=[(0, [21, 22])]", logs.output[0])
        self.assertNotIn("private-value", str(logs.output))

    def test_job_failure_and_timeout_keep_original_status(self):
        dispatcher = Mock(revision=2, connection_settings={"drawing_mode": "mock"})
        dispatcher.operation.side_effect = nullcontext
        dispatcher.dispatch.side_effect = [RosbridgeError("private-value"), {"simulated": False}]
        payload = dict(drawing_source="builtin_mock", module_id=0, unit_id=21, unit_row_id=1, device_id=1)
        for status, result in ((502, "dispatch_failed"), (504, "views_timeout")):
            with self.assertLogs(coordination.logger, level="WARNING") as logs, self.assertRaises(HTTPException) as err:
                coordination.send_coordination(payload, dispatcher=dispatcher, wait_for_views=lambda: False)
            self.assertEqual(err.exception.status_code, status)
            self.assertIn(result, logs.output[0])
            self.assertNotIn("private-value", str(logs.output))

    def test_resume_and_close_logs(self):
        with patch.object(control, "get_ros_dispatcher", return_value=Mock(revision=2)), \
                patch.object(control, "session_manager") as manager, self.assertLogs(control.logger) as logs:
            manager.resume.side_effect = [dict(valid=True, reason=None), dict(valid=False, reason="expired")]
            for _ in range(2):
                control.resume_control_session("private-value", ttl_seconds=5)
            control.close_control_session("private-value")
        self.assertEqual([r.levelname for r in logs.records], ["INFO", "WARNING", "INFO"])
        self.assertNotIn("private-value", str(logs.output))

    def test_quiet_polling_prefixes_stay_debug_by_default(self):
        async def send(message):
            pass

        async def run(path, status):
            async def respond(scope, receive, emit):
                await emit({"type": "http.response.start", "status": status})
            await RequestLogMiddleware(respond)({"type": "http", "method": "GET", "path": path}, None, send)

        for path in ("/api/control/emergency_stop/status", "/api/control/session",
                     "/api/control/finetuning/batches/active", "/api/control/finetuning/batches/example"):
            for status, slow, level in ((200, False, logging.DEBUG), (200, True, logging.WARNING),
                                        (401, False, logging.INFO), (500, False, logging.ERROR)):
                with self.subTest(path=path, status=status, slow=slow), \
                        patch("app.core.request_log._polling_visible", return_value=False), \
                        patch("app.core.request_log._slow_threshold_ms", return_value=0 if slow else 10000), \
                        self.assertLogs("app.core.request_log", level="DEBUG") as logs:
                    asyncio.run(run(path, status))
                    self.assertEqual([r.levelno for r in logs.records], [level])


if __name__ == "__main__":
    unittest.main()
