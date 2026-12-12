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
        expected_bindings = [
            {
                "module_id": 0,
                "module_row_id": None,
                "device_id": None,
                "x": 0,
                "y": 0,
                "seg": 0,
                "arm_ids": [21],
                "unit_ids": [21],
            },
            {
                "module_id": 3,
                "module_row_id": None,
                "device_id": None,
                "x": 0,
                "y": 3,
                "seg": 3,
                "arm_ids": [22],
                "unit_ids": [22],
            },
        ]
        self.assertEqual(expected_bindings, response["data"]["bindings"])
        self.assertEqual(expected_bindings, ros_payload["business"]["bindings"])
        self.assertIsNone(response["data"]["unit_row_id"])
        self.assertIsNone(ros_payload["business"]["unit_row_id"])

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

    def test_job_drawing_rejects_corrupted_or_empty_bindings_json_before_dispatch(self):
        for bad_json in ("{not-valid-json", "[]", '[{"module_id": 0, "arm_ids": []}]'):
            with self.subTest(bad_json=bad_json):
                session_id = self._session_with_two_modules()
                dispatcher = DummyDispatcher()
                with self.Session() as db:
                    row = db.get(models.ControlSession, session_id)
                    row.Bindings_json = bad_json
                    db.commit()
                    with self.assertRaises(HTTPException) as error:
                        send_coordination(
                            {"session_id": session_id, "drawing_source": "builtin_mock"},
                            db=db,
                            dispatcher=dispatcher,
                        )

                self.assertEqual(409, error.exception.status_code)
                self.assertEqual([], dispatcher.calls)

    def test_single_module_drawing_requires_unit_row_id(self):
        dispatcher = DummyDispatcher()
        with self.Session() as db:
            with self.assertRaises(HTTPException) as error:
                send_coordination(
                    {
                        "device_id": 1,
                        "module_id": 0,
                        "unit_id": 21,
                        "drawing_source": "builtin_mock",
                    },
                    db=db,
                    dispatcher=dispatcher,
                )

        self.assertEqual(422, error.exception.status_code)
        self.assertIn("unit_row_id", str(error.exception.detail))
        self.assertEqual([], dispatcher.calls)

    def test_session_drawing_accepts_unit_ids_compat_key_in_bindings(self):
        dispatcher = DummyDispatcher()
        fake_session = {
            "id": "compat-session",
            "bindings": [
                {"module_id": 0, "device_id": 11, "x": 0, "y": 0, "unit_ids": [21, 22]},
            ],
        }
        with self.Session() as db, patch(
            "app.api.endpoints.coordination.session_manager.read",
            return_value=fake_session,
        ):
            response = send_coordination(
                {"session_id": "compat-session", "drawing_source": "builtin_mock"},
                db=db,
                dispatcher=dispatcher,
            )

        self.assertEqual(200, response["code"])
        self.assertEqual(1, len(dispatcher.calls))
        expected = [{
            "module_id": 0,
            "module_row_id": 11,
            "device_id": 11,
            "x": 0,
            "y": 0,
            "seg": 0,
            "arm_ids": [21, 22],
            "unit_ids": [21, 22],
        }]
        self.assertEqual(expected, response["data"]["bindings"])
        self.assertEqual(expected, dispatcher.calls[0][1]["business"]["bindings"])
        self.assertIsNone(response["data"]["unit_row_id"])


if __name__ == "__main__":
    unittest.main()
