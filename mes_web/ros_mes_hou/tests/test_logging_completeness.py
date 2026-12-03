import logging
import unittest

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.logging_setup import LOG_DATE_FORMAT, LOG_FORMAT, REQUEST_KIND, RouterFormatter
from app.core.request_log import RequestLogMiddleware
from app.db import models
from app.db.database import Base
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
                db, module_id=17, seg=0, unit_ids=[1], device_id=17, x=1, y=1, connection_revision=5,
            )
            manager.append(
                db, created["id"], module_id=18, seg=1, unit_ids=[2], device_id=18, x=1, y=2, current_revision=5,
            )
            manager.close(db, created["id"])

        joined = "\n".join(logs.output)
        self.assertIn("会话已创建", joined)
        self.assertIn(created["id"], joined)
        self.assertIn("会话追加绑定", joined)
        self.assertIn("模块17(SEG0,unit=[1])", joined)
        self.assertIn("模块18(SEG1,unit=[2])", joined)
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

    def test_quiet_polling_prefixes_stay_debug_by_default(self):
        middleware = RequestLogMiddleware(app=None)
        with self.assertLogs("app.core.request_log", level="DEBUG") as logs:
            middleware._emit("GET", "/api/control/emergency_stop/status", 200, 5.0, True, "11112222")
        self.assertEqual(1, len(logs.records))
        self.assertEqual(logging.DEBUG, logs.records[0].levelno)


if __name__ == "__main__":
    unittest.main()
