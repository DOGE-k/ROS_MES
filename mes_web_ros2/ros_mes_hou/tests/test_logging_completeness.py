import logging
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.logging_setup import LOG_DATE_FORMAT, LOG_FORMAT, REQUEST_KIND, RouterFormatter
from app.core.request_log import RequestLogMiddleware
from app.db import models
from app.db.database import Base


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

    # 控制侧日志（会话生命周期 / 批次拦截）等彭思锦合并核心控制后端后再启用，
    # 对应 ROS1 的 test_control_session_emits_lifecycle_logs / test_batch_assert_available_logs_block_reason。

    def test_quiet_polling_prefixes_stay_debug_by_default(self):
        middleware = RequestLogMiddleware(app=None)
        with self.assertLogs("app.core.request_log", level="DEBUG") as logs:
            middleware._emit("GET", "/api/control/emergency_stop/status", 200, 5.0, True, "11112222")
        self.assertEqual(1, len(logs.records))
        self.assertEqual(logging.DEBUG, logs.records[0].levelno)


if __name__ == "__main__":
    unittest.main()
