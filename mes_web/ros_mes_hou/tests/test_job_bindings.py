import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import coordination, module
from app.core.config import settings
from app.db import models
from app.db.schema import ensure_schema
from app.ros.base import RosbridgeError
from app.ros.control_session import session_manager


class StubDispatcher:
    revision = 7

    def __init__(self):
        self.calls = []
        self.fail_on_call = None

    def dispatch(self, action, payload):
        self.calls.append((action, payload))
        if len(self.calls) == self.fail_on_call:
            raise RosbridgeError("test confirmation failed")
        return {"sent": True, "confirmed": True}


class JobBindingsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        models.Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.dispatcher = StubDispatcher()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)

    def confirm(self, module_id, units, session_id=None):
        x, y = divmod(module_id, 16)
        return module.lock_and_dispatch_module({
            "x": x, "y": y, "module_id": module_id, "device_id": module_id,
            "unit_ids": units, "session_id": session_id,
        }, db=self.db, dispatcher=self.dispatcher)["data"]

    def create_drawing(self):
        self.db.add(models.Drawing(Drawing_ID=5, Drawingname="例图", Drawingdescripte="", Drawingfile="part.json",
                                   Creator_ID=1, NewVersion_ID=1, del_flag=False))
        self.db.commit()

    def send_drawing(self, **job):
        return coordination.send_coordination({"drawing_id": 5, **job}, db=self.db,
                                              dispatcher=self.dispatcher, wait_for_views=lambda: True)

    def test_default_and_overridden_maps_are_returned_to_authenticated_operator(self):
        app = FastAPI()
        app.include_router(module.router, prefix="/api/module")

        async def get_mapping():
            response = []
            path = "/api/module/seg_map"
            scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                     "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
                     "query_string": b"", "headers": [(b"host", b"test")], "server": ("test", 80)}

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(event):
                response.append(event)

            await app(scope, receive, send)
            return response[0]["status"], json.loads(response[1]["body"])

        denied, _ = asyncio.run(get_mapping())
        self.assertEqual(denied, 401)
        app.dependency_overrides[module.get_current_user] = lambda: SimpleNamespace(User_ID=1)
        code, reply = asyncio.run(get_mapping())
        self.assertEqual(code, 200)
        expected = dict(zip(map(str, (*range(17, 25), *range(33, 40))), range(15)))
        self.assertEqual(reply["data"]["mapping"], expected)
        with patch.object(settings, "ROS_MODULE_SEG_MAP", '{"78":14}'):
            code, reply = asyncio.run(get_mapping())
            self.assertEqual(code, 200)
            self.assertEqual(reply["data"]["mapping"], {"78": 14})

    def test_cross_module_append_keeps_one_session_and_deduplicates_units_per_module(self):
        first = self.confirm(17, [32])
        session_id = first["session_id"]
        second = self.confirm(33, [32], session_id)
        current = self.confirm(17, [32, 64], session_id)

        self.assertEqual(session_id, second["session_id"])
        self.assertEqual(session_id, current["session_id"])
        self.assertEqual(33, second["session"]["module_id"])
        self.assertEqual(17, current["session"]["module_id"])
        self.assertEqual([32, 64], current["session"]["unit_ids"])
        self.assertEqual(current["session"]["bindings"], [
            {"module_id": 17, "device_id": 17, "x": 1, "y": 1, "seg": 0, "unit_ids": [32, 64]},
            {"module_id": 33, "device_id": 33, "x": 2, "y": 1, "seg": 8, "unit_ids": [32]},
        ])
        with sessionmaker(bind=self.engine)() as reopened:
            resumed = session_manager.resume(reopened, session_id, current_revision=self.dispatcher.revision)
            self.assertEqual(resumed["session"]["bindings"], current["session"]["bindings"])
        ros_messages = [payload["message"] for _, payload in self.dispatcher.calls]
        self.assertEqual([17, 33, 17, 17], [message["module_id"] for message in ros_messages])
        self.assertEqual([[100, 0, 1], [100, 8, 1], [100, 0, 1], [100, 0, 2]],
                         [message["position"] for message in ros_messages])

    def test_unconfirmed_arms_are_not_appended_on_partial_failure(self):
        session_id = self.confirm(17, [32])["session_id"]
        self.dispatcher.fail_on_call = 3
        with self.assertRaises(HTTPException) as caught:
            self.confirm(33, [32, 64], session_id)

        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(caught.exception.detail["confirmed_unit_ids"], [32])
        self.assertEqual(caught.exception.detail["pending_unit_ids"], [64])
        self.assertEqual(caught.exception.detail["session_id"], session_id)
        record = session_manager.read(self.db, session_id, current_revision=self.dispatcher.revision)
        self.assertEqual([17, 33], [item["module_id"] for item in record["bindings"]])
        self.assertEqual([32], record["unit_ids"])

    def test_failed_single_arm_does_not_unbind_previously_confirmed_arms(self):
        first = self.confirm(17, [32])["session"]
        self.dispatcher.fail_on_call = 2
        with self.assertRaises(HTTPException) as caught:
            self.confirm(33, [64], first["id"])

        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(session_manager.read(self.db, first["id"]), first)

    def test_competing_handshake_is_rejected_before_publish(self):
        with module._handshake_lock:
            with self.assertRaises(HTTPException) as caught:
                self.confirm(17, [32])
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.dispatcher.calls, [])

    def test_old_session_schema_migrates_and_falls_back_to_original_module(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE control_sessions DROP COLUMN bindings_json")
            connection.exec_driver_sql("""
                INSERT INTO control_sessions (id, module_id, device_id, x, y, seg,
                                              unit_ids_json, creator_id, connection_revision)
                VALUES ('legacy', 17, 17, 1, 1, 0, '[32]', 1, 7)
            """)
        ensure_schema(self.engine)

        old = session_manager.read(self.db, "legacy", current_revision=7)
        self.assertEqual(old["bindings"][0]["unit_ids"], [32])
        result = self.confirm(33, [64], "legacy")
        self.assertEqual([17, 33], [binding["module_id"] for binding in result["session"]["bindings"]])

    def test_job_drawing_accepts_each_form_and_keeps_existing_topic_payload(self):
        self.create_drawing()
        session_id = self.confirm(17, [32])["session_id"]
        bindings = self.confirm(33, [64], session_id)["session"]["bindings"]
        self.dispatcher.calls.clear()

        via_session = self.send_drawing(session_id=session_id)
        via_list = self.send_drawing(bindings=bindings)
        self.assertEqual(len(self.dispatcher.calls), 2)
        for result in (via_session, via_list):
            self.assertEqual(result["data"]["bindings"], bindings)
            self.assertEqual(result["data"]["module_id"], 17)
            self.assertEqual(result["data"]["unit_id"], 32)
            self.assertIsNone(result["data"]["unit_row_id"])
            self.assertEqual(set(result["views"]), {"top", "front", "side"})
        for action, payload in self.dispatcher.calls:
            self.assertEqual(action, "drawing_path")
            self.assertEqual(payload["topic"], "/frontend_pointcloud_topic")
            self.assertEqual(list(json.loads(payload["message"]["data"])), ["file_path"])

    def test_stale_session_rejects_append_and_drawing_before_any_dispatch(self):
        session_id = self.confirm(17, [32])["session_id"]
        self.dispatcher.revision += 1
        self.dispatcher.calls.clear()

        for operation in (lambda: self.confirm(33, [64], session_id),
                          lambda: self.send_drawing(session_id=session_id)):
            with self.assertRaises(HTTPException) as caught:
                operation()
            self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.dispatcher.calls, [])


if __name__ == "__main__":
    unittest.main()
