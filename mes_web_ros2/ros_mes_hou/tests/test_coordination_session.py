import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints.coordination import send_coordination
from app.db import models
from app.db.database import Base
from app.ros.control_session import ControlSessionManager


class DummyDispatcher:
    revision = 4
    connection_settings = {"drawing_mode": "mock"}

    def __init__(self):
        self.calls = []

    def dispatch(self, action, payload):
        self.calls.append((action, payload))
        return {"action": action, "simulated": True}


class CoordinationSessionTest(unittest.TestCase):
    def setUp(self):
        self.profile = patch.dict("os.environ", {"ROS_VERSION": "2"})
        self.profile.start()
        self.addCleanup(self.profile.stop)
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.manager = ControlSessionManager()
        self.addCleanup(self.engine.dispose)

    def _session_with_two_modules(self):
        with self.Session() as db:
            first = self.manager.create(
                db, module_id=0, seg=0, unit_ids=[21], x=0, y=0,
                connection_revision=4,
            )
            second = self.manager.append(
                db, first["id"], module_id=3, seg=3, unit_ids=[22], x=0, y=3,
                current_revision=4,
            )
        return second["id"]

    def test_job_drawing_dispatch_includes_every_bound_module(self):
        session_id = self._session_with_two_modules()
        dispatcher = DummyDispatcher()

        with self.Session() as db:
            response = send_coordination(
                {"session_id": session_id, "drawing_source": "builtin_mock"},
                db=db,
                dispatcher=dispatcher,
            )

        self.assertEqual(response["code"], 200)
        self.assertTrue(response["simulated"])
        self.assertEqual(1, len(dispatcher.calls))
        action, ros_payload = dispatcher.calls[0]
        self.assertEqual("drawing_path", action)
        self.assertEqual([0, 3], [item["module_id"] for item in ros_payload["business"]["bindings"]])
        self.assertEqual([[21], [22]], [item["arm_ids"] for item in ros_payload["business"]["bindings"]])

    def test_job_drawing_rejects_invalidated_session_before_dispatch(self):
        session_id = self._session_with_two_modules()
        dispatcher = DummyDispatcher()
        with self.Session() as db:
            self.manager.close(db, session_id)
            with self.assertRaises(HTTPException) as error:
                send_coordination(
                    {"session_id": session_id, "drawing_source": "builtin_mock"},
                    db=db,
                    dispatcher=dispatcher,
                )

        self.assertEqual(409, error.exception.status_code)
        self.assertEqual([], dispatcher.calls)


if __name__ == "__main__":
    unittest.main()
