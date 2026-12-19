import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import finetuning
from app.db import models
from app.db.database import Base, get_db
from app.ros.base import RosbridgeError
from app.ros.runtime_settings import RuntimeSettings, SettingsChange


class DummyDispatcher:
    def __init__(self):
        self.calls = []
        self.error = None

    def dispatch(self, action, payload):
        self.calls.append((action, payload))
        if self.error is not None:
            raise self.error
        return {"sent": True, "mode": "test", "action": action}


class LocalASGIClient:
    """直接请求 FastAPI 应用，覆盖 HTTP 校验且无需可选 httpx 依赖。"""

    def __init__(self, app):
        self.app = app

    def post(self, path, **kwargs):
        body = json.dumps(kwargs["json"]).encode()
        messages = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            messages.append(message)

        asyncio.run(self.app({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": [(b"content-type", b"application/json")],
            "client": ("test", 1), "server": ("test", 80), "root_path": "",
        }, receive, send))
        status = next(message["status"] for message in messages if message["type"] == "http.response.start")
        content = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
        return SimpleNamespace(status_code=status, text=content.decode(), json=lambda: json.loads(content))


class FineTuningConfigDebugTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        with self.session_factory() as db:
            db.add(models.User(User_ID=1, Username="test", Password="x", Type_ID=1, Creator_ID=1))
            db.commit()
            db.add(models.Type(Type_ID=1, Typename="test", creater_id=1))
            db.commit()
            db.add(models.Module(Module_ID=17, Type_ID=1, ModuleAddress=17, creater_id=1))
            db.commit()
            for unit_id in (32, 64):
                db.add(models.Unit(Module_ID=17, Unit_ID=unit_id, creater_id=1))
            db.commit()
            for unit_id in (32, 64):
                db.add(models.Sensor(
                    Module_ID=17, Unit_ID=unit_id, sensor_ID=unit_id + 17,
                    sensordescript="压力传感器", Unit_address=0, IsRead=True, creater_id=1,
                ))
            db.commit()

        app = FastAPI()
        app.include_router(finetuning.router, prefix="/api/finetuning")

        def isolated_db():
            with self.session_factory() as db:
                yield db

        app.dependency_overrides[get_db] = isolated_db
        self.client = LocalASGIClient(app)
        self.dispatcher = DummyDispatcher()
        dispatcher_patch = patch(
            "app.api.endpoints.finetuning.get_ros_dispatcher", return_value=self.dispatcher,
        )
        dispatcher_patch.start()
        self.addCleanup(dispatcher_patch.stop)

    def tearDown(self):
        self.engine.dispose()

    def payload(self, **overrides):
        return {
            "module_id": 17, "unit_id": 32, "device_id": 17, "sensor_id": 49,
            "devices": [{"device_id": 1, "parameter_name": "rotation", "initial": 3, "adjust": 2, "current": 5}],
            **overrides,
        }

    def prepare_ros2(self):
        version = patch.dict("os.environ", {"ROS_VERSION": "2"})
        version.start()
        self.addCleanup(version.stop)
        with self.session_factory() as db:
            db.add(models.Module(Module_id=0, Type_id=1, Module_address="0", Creator_id=1))
            db.commit()
            for arm in (21, 22):
                db.add(models.Unit(Module_id=0, Arm_id=arm, Creator_id=1))
            db.commit()
            # 臂 1 有压力、轴、陀螺仪三种登记，臂 2 未登记压力。
            for device, address in ((31, 0), (1, 1), (36, 4)):
                db.add(models.Sensor(Module_id=0, Arm_id=21, Device_id=device,
                                     Unit_address=address, Is_read=1, Creator_id=1))
            db.commit()
        runtime = RuntimeSettings(self.session_factory)
        runtime_patch = patch("app.ros.runtime_settings.runtime_settings", runtime)
        runtime_patch.start()
        self.addCleanup(runtime_patch.stop)
        return runtime

    def test_off_and_mock_override_cached_readings_and_never_bind_hardware(self):
        runtime = self.prepare_ros2()
        for revision, (mode, status, value) in enumerate((("off", "off", None), ("mock", "simulated", 0.5))):
            runtime.update(SettingsChange(expected_revision=revision, changes={"pressure_mode": mode}))
            for arm, sensor_id in ((22, None), (21, 31)):
                with self.subTest(mode=mode, arm=arm):
                    response = self.client.post("/api/finetuning/config", json=self.payload(
                        module_id=0, unit_id=arm, device_id=1, sensor_id=sensor_id, is_debug=True,
                        connection_revision=revision + 1, x=6.7,
                        feedback_state={"pressure": {"status": "current", "age_ms": 5},
                                        "rotation": {"status": "current", "age_ms": 11}},
                        devices=[{"device_id": 1, "parameter_name": "rotation", "current": 8.5},
                                 {"device_id": 21 if sensor_id else None, "sensor_id": sensor_id,
                                  "parameter_name": "pressure", "current": 8, "raw_current": 9, "initial": 7}],
                    ))
                    self.assertEqual(200, response.status_code, response.text)
                    saved = response.json()["data"]
                    snapshot = saved["config"]
                    pressure = snapshot["devices"][1]
                    self.assertEqual({"status": status, "age_ms": None}, snapshot["feedback_state"]["pressure"])
                    self.assertEqual(value, pressure["current"])
                    self.assertIsNone(saved["sensor_id"])
                    self.assertIsNone(snapshot["sensor_id"])
                    for key in ("device_id", "sensor_id", "raw_current", "initial"):
                        self.assertIsNone(pressure[key])
                    self.assertEqual(6.7, snapshot["x"])
                    self.assertEqual(8.5, snapshot["devices"][0]["current"])
                    self.assertEqual(11, snapshot["feedback_state"]["rotation"]["age_ms"])
                    with self.session_factory() as db:
                        row = db.get(models.FineTuningConfig, saved["id"])
                        self.assertIsNone(row.Sensor_id)
                        self.assertEqual(snapshot, json.loads(row.Config_json))
        self.assertEqual([], self.dispatcher.calls)

    def test_nonreal_pressure_allows_explicit_calibration_without_registration(self):
        runtime = self.prepare_ros2()
        for revision, mode in enumerate(("off", "mock")):
            runtime.update(SettingsChange(expected_revision=revision, changes={"pressure_mode": mode}))
            payload = {"module_id": 0, "unit_id": 22, "device_id": 4, "calibrated": True,
                       "connection_revision": revision + 1, "devices": [{"device_id": 4}]}
            response = self.client.post("/api/finetuning/config", json=payload)
            self.assertEqual(200, response.status_code, response.text)
            data = response.json()["data"]
            self.assertIsNone(data["sensor_id"])
            self.assertIsNone(data["config"]["devices"][-1]["sensor_id"])
            self.assertEqual(revision + 1, len(self.dispatcher.calls))
            action, command = self.dispatcher.calls[-1]
            self.assertEqual(("axis_zero", 2), (action, command["arm"]))

    def test_real_pressure_distinguishes_waiting_valid_zero_and_historical_values(self):
        self.prepare_ros2()
        for status, sample, expected_status, expected_value in (
            ("waiting", None, "waiting", None), ("current", None, "waiting", None),
            ("current", 0, "current", 0), ("current", 1.5, "current", 1.5),
            ("simulated", 0.5, "waiting", None), ("off", 8, "waiting", None),
            ("stale", 8, "stale", None), ("history", None, "history", None),
        ):
            with self.subTest(status=status, sample=sample):
                response = self.client.post("/api/finetuning/config", json=self.payload(
                    module_id=0, unit_id=21, sensor_id=31, is_debug=True,
                    feedback_state={"pressure": {"status": status, "age_ms": 42}},
                    devices=[{"device_id": 31, "sensor_id": 31, "parameter_name": "pressure",
                              **({"current": sample} if sample is not None else {})}],
                ))
                self.assertEqual(200, response.status_code, response.text)
                saved = response.json()["data"]
                state = saved["config"]["feedback_state"]["pressure"]
                self.assertEqual({"status": expected_status, "age_ms": None if expected_status == "waiting" else 42},
                                 state)
                self.assertEqual(expected_value, saved["config"]["devices"][0]["current"])
                self.assertEqual(31, saved["sensor_id"])
                with self.session_factory() as db:
                    row = db.get(models.FineTuningConfig, saved["id"])
                    self.assertEqual(31, db.get(models.Sensor, row.Sensor_id).Device_id)

    def test_pressure_identity_errors_precede_calibration_in_every_mode(self):
        runtime = self.prepare_ros2()
        for revision, mode in enumerate(("real", "off", "mock")):
            runtime.update(SettingsChange(expected_revision=revision, changes={"pressure_mode": mode}))
            errors = [
                {"sensor_id": 1}, {"sensor_id": 36}, {"sensor_id": 0}, {"sensor_id": 32},
                {"unit_id": 22, "sensor_id": 32}, {"unit_id": 22, "sensor_id": 31},
                {"sensor_id": 31, "devices": [{"parameter_name": "pressure", "sensor_id": 32}]},
                {"sensor_id": 31, "devices": [{"parameter_name": "pressure", "device_id": 22}]},
            ]
            if mode == "real":
                errors.append({"sensor_id": None, "device_id": 31, "devices": [{"device_id": 31}]})
            for changes in errors:
                with self.subTest(mode=mode, changes=changes):
                    payload = self.payload(module_id=0, unit_id=21, calibrated=True)
                    response = self.client.post("/api/finetuning/config", json={**payload, **changes})
                    self.assertEqual(422, response.status_code, response.text)
        self.assertEqual([], self.dispatcher.calls)
        with self.session_factory() as db:
            self.assertEqual(0, db.query(models.FineTuningConfig).count())

    def test_setting_change_blocked_through_zero_and_commit_then_stale_request_rejected(self):
        runtime = self.prepare_ros2()
        change = SettingsChange(expected_revision=0, changes={"pressure_mode": "off"})
        phases = []

        def check_locked(phase):
            with self.assertRaises(HTTPException) as caught:
                runtime.update(change)
            self.assertEqual(409, caught.exception.status_code)
            phases.append(phase)

        def dispatch(action, payload):
            check_locked(action)
            return {"sent": True}

        payload = self.payload(module_id=0, unit_id=21, sensor_id=31, connection_revision=0, calibrated=True)
        def listener(db):
            check_locked("commit")

        event.listen(self.session_factory, "before_commit", listener)
        try:
            with patch.object(self.dispatcher, "dispatch", side_effect=dispatch):
                result = self.client.post("/api/finetuning/config", json=payload)
                self.assertEqual(200, result.status_code, result.text)
        finally:
            event.remove(self.session_factory, "before_commit", listener)
        self.assertEqual(["axis_zero", "commit"], phases)
        runtime.update(change)
        result = self.client.post("/api/finetuning/config", json=payload)
        self.assertEqual(409, result.status_code, result.text)
        self.assertEqual([], self.dispatcher.calls)

    def test_debug_save_persists_without_any_drawing_and_keeps_arm_sensor_identity(self):
        for unit_id, axis in ((32, 1), (64, 4)):
            response = self.client.post("/api/finetuning/config", json=self.payload(
                unit_id=unit_id, sensor_id=unit_id + 17, is_debug=True, drawing_id=None,
                x=1.5, devices=[{"device_id": axis, "current": 6.25}],
            ))
            self.assertEqual(response.status_code, 200, response.text)
            saved = response.json()["data"]
            self.assertEqual(saved["sensor_id"], unit_id + 17)
            self.assertIs(saved["config"]["is_debug"], True)
            self.assertIsNone(saved["config"]["drawing_id"])
            with self.session_factory() as db:
                record = db.get(models.FineTuningConfig, saved["id"])
                config = json.loads(record.config_json)
                self.assertEqual(config, saved["config"])
                self.assertEqual(config["devices"][0]["device_id"], axis)
                self.assertEqual(config["devices"][0]["current"], 6.25)
                self.assertEqual(config["x"], 1.5)

    def test_normal_save_retains_the_drawing_id_in_config_json(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(is_debug=False, drawing_id=12))
        self.assertEqual(response.status_code, 200, response.text)
        config = response.json()["data"]["config"]
        self.assertIs(config["is_debug"], False)
        self.assertEqual(config["drawing_id"], 12)
        with self.session_factory() as db:
            self.assertEqual(json.loads(db.query(models.FineTuningConfig).one().config_json), config)

    def test_legacy_request_without_debug_or_drawing_fields_still_saves(self):
        response = self.client.post("/api/finetuning/config", json=self.payload())
        self.assertEqual(response.status_code, 200, response.text)
        config = response.json()["data"]["config"]
        self.assertIs(config["is_debug"], False)
        self.assertIsNone(config["drawing_id"])
        self.assertEqual("raw", config["devices"][0]["position_mode"])
        self.assertEqual("command_start", config["devices"][0]["reference_source"])
        self.assertNotIn("adjust", config["devices"][0])
        self.assertIsNone(config["devices"][0]["requested_delta"])
        self.assertIsNone(config["devices"][0]["reference_position"])
        self.assertIsNone(config["devices"][0]["raw_current"])

    def test_relative_snapshot_keeps_command_and_measured_values(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(
            is_debug=True,
            devices=[{
                "device_id": 1, "parameter_name": "rotation", "initial": 0,
                "requested_delta": 10, "current": 9.5, "position_mode": "relative",
                "reference_position": 37.25, "raw_current": 46.75,
            }, {
                "device_id": 21, "sensor_id": 49, "parameter_name": "pressure", "current": 1.5,
            }],
        ))
        self.assertEqual(response.status_code, 200, response.text)
        config = response.json()["data"]["config"]
        axis = config["devices"][0]
        self.assertEqual("relative", axis["position_mode"])
        self.assertEqual("command_start", axis["reference_source"])
        self.assertNotIn("adjust", axis)
        self.assertEqual(10, axis["requested_delta"])
        self.assertEqual(9.5, axis["current"])
        self.assertEqual(37.25, axis["reference_position"])
        self.assertEqual(46.75, axis["raw_current"])
        self.assertEqual("raw", config["devices"][1]["position_mode"])
        with self.session_factory() as db:
            self.assertEqual(json.loads(db.query(models.FineTuningConfig).one().config_json), config)

    def test_relative_snapshot_preserves_unavailable_measurements(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(
            is_debug=True,
            devices=[{
                "device_id": 1, "position_mode": "relative", "current": None,
                "reference_position": None, "raw_current": None,
            }],
        ))
        self.assertEqual(response.status_code, 200, response.text)
        axis = response.json()["data"]["config"]["devices"][0]
        self.assertEqual("relative", axis["position_mode"])
        self.assertIsNone(axis["current"])
        self.assertIsNone(axis["reference_position"])
        self.assertIsNone(axis["raw_current"])

    def test_drawing_settled_snapshot_keeps_a_nonzero_fixed_reference_across_adjustments(self):
        for measured_delta, raw_current in ((9.5, 46.75), (20, 57.25)):
            response = self.client.post("/api/finetuning/config", json=self.payload(
                is_debug=False, drawing_id=12,
                devices=[{
                    "device_id": 1, "parameter_name": "rotation", "initial": 37.25,
                    "position_mode": "relative", "reference_source": "drawing_settled",
                    "reference_position": 37.25, "raw_current": raw_current,
                    "current": measured_delta, "requested_delta": 10,
                }],
            ))
            self.assertEqual(response.status_code, 200, response.text)
            saved = response.json()["data"]
            axis = saved["config"]["devices"][0]
            self.assertEqual("drawing_settled", axis["reference_source"])
            self.assertEqual(37.25, axis["initial"])
            self.assertEqual(37.25, axis["reference_position"])
            self.assertEqual(raw_current, axis["raw_current"])
            self.assertEqual(measured_delta, axis["current"])
            self.assertAlmostEqual(raw_current - axis["reference_position"], axis["current"])
            self.assertEqual(10, axis["requested_delta"])
            self.assertNotIn("adjust", axis)
            with self.session_factory() as db:
                record = db.get(models.FineTuningConfig, saved["id"])
                self.assertEqual(saved["config"], json.loads(record.config_json))
        with self.session_factory() as db:
            self.assertEqual(2, db.query(models.FineTuningConfig).count())

    def test_drawing_snapshot_before_reference_lock_preserves_null_reference_values(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(
            is_debug=False, drawing_id=12,
            devices=[{
                "device_id": 1, "parameter_name": "rotation", "initial": None,
                "position_mode": "relative", "reference_source": "drawing_settled",
                "reference_position": None, "raw_current": 37.25,
                "current": None, "requested_delta": 10,
            }],
        ))
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()["data"]
        axis = saved["config"]["devices"][0]
        self.assertEqual("drawing_settled", axis["reference_source"])
        self.assertIsNone(axis["initial"])
        self.assertIsNone(axis["reference_position"])
        self.assertIsNone(axis["current"])
        self.assertEqual(37.25, axis["raw_current"])
        self.assertEqual(10, axis["requested_delta"])
        with self.session_factory() as db:
            self.assertEqual(saved["config"], json.loads(db.get(models.FineTuningConfig, saved["id"]).config_json))

    def test_unknown_reference_sources_are_rejected_without_saving(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(
            devices=[{"device_id": 1, "reference_source": "unknown"}],
        ))
        self.assertEqual(response.status_code, 422)
        with self.session_factory() as db:
            self.assertEqual(0, db.query(models.FineTuningConfig).count())

    def test_snapshot_preserves_unknown_values_and_historical_feedback_state(self):
        feedback_state = {"rotation": {"status": "waiting", "age_ms": None},
                          "pressure": {"status": "stale", "age_ms": 9000}}
        response = self.client.post("/api/finetuning/config", json=self.payload(
            is_debug=True, drawing_id=None, x=None, y=None, z=None,
            feedback_state=feedback_state,
            devices=[{"device_id": 1, "initial": None, "current": None},
                     {"device_id": 21, "sensor_id": 49, "initial": 1.25, "current": 1.5}],
        ))
        self.assertEqual(response.status_code, 200, response.text)
        config = response.json()["data"]["config"]
        self.assertIsNone(config["devices"][0]["initial"])
        self.assertIsNone(config["devices"][0]["current"])
        self.assertIsNone(config["x"])
        self.assertEqual(config["feedback_state"], feedback_state)
        with self.session_factory() as db:
            self.assertEqual(json.loads(db.query(models.FineTuningConfig).one().config_json), config)

    def test_debug_request_cannot_bind_a_drawing(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(is_debug=True, drawing_id=12))
        self.assertEqual(response.status_code, 422)
        with self.session_factory() as db:
            self.assertEqual(db.query(models.FineTuningConfig).count(), 0)

    def test_invalid_drawing_numbers_do_not_create_records(self):
        for drawing_id in (0, -1, "invalid"):
            with self.subTest(drawing_id=drawing_id):
                response = self.client.post("/api/finetuning/config", json=self.payload(drawing_id=drawing_id))
                self.assertEqual(response.status_code, 422)
        with self.session_factory() as db:
            self.assertEqual(db.query(models.FineTuningConfig).count(), 0)

    def test_calibration_save_writes_the_zeroing_remark_into_notes(self):
        note = "校零：机械臂 1，三轴基准初始值 0.00/0.00/0.00（人工下发归位后保存）2026-11-11 20:20"
        response = self.client.post("/api/finetuning/config", json=self.payload(calibrated=True, notes=note))
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()["data"]
        self.assertEqual(saved["notes"], note)
        self.assertIs(saved["config"]["calibrated"], True)
        self.assertTrue(saved["ros_zero"]["sent"])
        self.assertEqual(len(self.dispatcher.calls), 1)
        action, payload = self.dispatcher.calls[0]
        self.assertEqual(action, "axis_zero")
        self.assertEqual(payload["topic"], "/control/axis_zero")
        self.assertEqual(payload["message_type"], "robot_control_backend/IntCmd")
        self.assertEqual(payload["message"]["module_id"], 17)
        self.assertEqual(payload["message"]["device_id"], 0)
        self.assertEqual(payload["message"]["position"], [1])
        with self.session_factory() as db:
            record = db.query(models.FineTuningConfig).one()
            # 备注列落库：翻数据库能直接看出这条是校零值，不是微调值
            self.assertEqual(record.notes, note)
            self.assertIs(json.loads(record.config_json)["calibrated"], True)

    def test_calibration_without_explicit_note_still_gets_a_zeroing_remark(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(calibrated=True))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("校零", response.json()["data"]["notes"])

    def test_drawing_calibration_without_note_uses_actual_fixed_references_and_pending_values(self):
        response = self.client.post("/api/finetuning/config", json=self.payload(
            calibrated=True, is_debug=False, drawing_id=12,
            devices=[{
                "device_id": 1, "parameter_name": "rotation", "initial": 0,
                "reference_source": "drawing_settled", "reference_position": 37.25,
            }, {
                "device_id": 2, "parameter_name": "swing", "initial": None,
                "reference_source": "drawing_settled", "reference_position": None,
            }, {
                "device_id": 3, "parameter_name": "telescopic", "initial": 0,
                "reference_source": "drawing_settled", "reference_position": 7.5,
            }],
        ))
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()["data"]
        note = saved["notes"]
        self.assertIn("校零", note)
        self.assertIn("图纸固定基准", note)
        self.assertIn("旋转 37.25°", note)
        self.assertIn("摆动 待采集", note)
        self.assertIn("伸缩 7.50mm", note)
        self.assertNotIn("按 0 记录", note)
        with self.session_factory() as db:
            self.assertEqual(note, db.get(models.FineTuningConfig, saved["id"]).notes)

    def test_calibration_ros_failure_returns_503_without_saving(self):
        self.dispatcher.error = RosbridgeError("rosbridge unavailable")
        response = self.client.post("/api/finetuning/config", json=self.payload(calibrated=True))
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("配置未保存", response.json()["detail"])
        with self.session_factory() as db:
            self.assertEqual(db.query(models.FineTuningConfig).count(), 0)

    def test_plain_save_leaves_the_notes_column_empty(self):
        response = self.client.post("/api/finetuning/config", json=self.payload())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["data"]["notes"])
        self.assertEqual(self.dispatcher.calls, [])


if __name__ == "__main__":
    unittest.main()
