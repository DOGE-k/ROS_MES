import json
import unittest
from unittest.mock import patch
from datetime import timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import models
from app.db.database import Base
from app.api.endpoints.module import lock_and_dispatch_module
from app.ros.control_session import (
    ControlSessionManager,
    REASON_CLOSED,
    REASON_CONNECTION_CHANGED,
    REASON_CORRUPTED,
    REASON_EXPIRED,
    REASON_MISSING,
    REASON_SUPERSEDED,
    SessionBindingsCorruptedError,
    utcnow_naive,
)


class ControlSessionTest(unittest.TestCase):
    """会话记录只做 MES 侧登记与失效判定，不发送任何指令。"""

    def setUp(self):
        profile = patch.dict("os.environ", {"ROS_VERSION": "2"})
        profile.start()
        self.addCleanup(profile.stop)
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.manager = ControlSessionManager()

    def tearDown(self):
        self.engine.dispose()

    def _create(self, **overrides):
        payload = dict(module_id=3, seg=3, unit_ids=[21, 22], device_id=3,
                       x=1, y=2, connection_revision=5)
        payload.update(overrides)
        payload["module_id"] = payload["seg"]
        with self.Session() as db:
            return self.manager.create(db, **payload)

    def test_create_returns_resumable_session_with_bound_units(self):
        record = self._create()

        with self.Session() as db:
            state = self.manager.state(db, ttl_seconds=1800, current_revision=5)

        self.assertEqual(state["reason"], None)
        self.assertEqual(state["session"]["id"], record["id"])
        self.assertEqual(state["session"]["module_id"], 3)
        self.assertEqual(state["session"]["seg"], 3)
        self.assertEqual(state["session"]["unit_ids"], [21, 22])
        self.assertEqual(state["session"]["connection_revision"], 5)

    def test_module_zero_and_second_module_bind_to_one_resumable_session(self):
        class Dispatcher:
            revision = 7

            def dispatch(self, action, payload):
                return {"confirmed": True}

        dispatcher = Dispatcher()
        with self.Session() as db:
            first = lock_and_dispatch_module(
                {"module_id": 0, "x": 0, "y": 0, "unit_ids": [21]},
                db=db,
                dispatcher=dispatcher,
            )["data"]
            second = lock_and_dispatch_module(
                {"module_id": 3, "x": 0, "y": 3, "unit_ids": [22],
                 "session_id": first["session_id"]},
                db=db,
                dispatcher=dispatcher,
            )["data"]

        self.assertEqual(first["session_id"], second["session_id"])
        self.assertEqual([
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
        ], second["session"]["bindings"])

        with self.Session() as db:
            row = db.get(models.ControlSession, first["session_id"])
            self.assertEqual(second["session"]["bindings"], json.loads(row.Bindings_json))
            state = self.manager.state(db, current_revision=7)
            resumed = self.manager.resume(db, first["session_id"], current_revision=7)

        self.assertEqual(second["session"]["bindings"], state["session"]["bindings"])
        self.assertTrue(resumed["valid"])
        self.assertEqual(second["session"]["bindings"], resumed["session"]["bindings"])

    def test_new_handshake_supersedes_previous_session_on_same_seg(self):
        first = self._create()
        second = self._create(unit_ids=[23], device_id=4)

        with self.Session() as db:
            stale = self.manager.resume(db, first["id"], ttl_seconds=1800, current_revision=5)
            fresh = self.manager.resume(db, second["id"], ttl_seconds=1800, current_revision=5)

        self.assertFalse(stale["valid"])
        self.assertEqual(stale["reason"], REASON_SUPERSEDED)
        self.assertTrue(fresh["valid"])

    def test_cross_module_reused_arm_id_does_not_supersede_other_module_session(self):
        first = self._create(seg=0, unit_ids=[21])
        second = self._create(seg=3, unit_ids=[21])

        with self.Session() as db:
            resumed_first = self.manager.resume(db, first["id"], ttl_seconds=1800, current_revision=5)
            resumed_second = self.manager.resume(db, second["id"], ttl_seconds=1800, current_revision=5)

        self.assertTrue(resumed_first["valid"])
        self.assertIsNone(resumed_first["reason"])
        self.assertTrue(resumed_second["valid"])
        self.assertIsNone(resumed_second["reason"])

    def test_same_module_different_arm_new_handshake_still_supersedes(self):
        first = self._create(seg=0, unit_ids=[21])
        second = self._create(seg=0, unit_ids=[22])

        with self.Session() as db:
            stale = self.manager.resume(db, first["id"], ttl_seconds=1800, current_revision=5)
            fresh = self.manager.resume(db, second["id"], ttl_seconds=1800, current_revision=5)

        self.assertFalse(stale["valid"])
        self.assertEqual(stale["reason"], REASON_SUPERSEDED)
        self.assertTrue(fresh["valid"])

    def test_invalidate_without_seg_supersedes_matching_unit_ids(self):
        first = self._create(seg=1, unit_ids=[21])
        second = self._create(seg=9, unit_ids=[21])
        untouched = self._create(seg=2, unit_ids=[22])

        with self.Session() as db:
            count = self.manager.invalidate(db, seg=None, unit_ids=[21])
            stale_first = self.manager.resume(db, first["id"], ttl_seconds=1800, current_revision=5)
            stale_second = self.manager.resume(db, second["id"], ttl_seconds=1800, current_revision=5)
            valid_untouched = self.manager.resume(db, untouched["id"], ttl_seconds=1800, current_revision=5)

        self.assertEqual(count, 2)
        self.assertEqual(stale_first["reason"], REASON_SUPERSEDED)
        self.assertEqual(stale_second["reason"], REASON_SUPERSEDED)
        self.assertTrue(valid_untouched["valid"])

    def test_corrupted_or_empty_bindings_json_is_rejected_not_shrunk(self):
        for bad_json in (
            "{bad-json",
            "[]",
            "{}",
            '[{"arm_ids": [21]}]',
            '[{"module_id": "bad", "arm_ids": [21]}]',
            '[{"module_id": 0, "arm_ids": []}]',
            '[{"module_id": 0, "arm_ids": ["bad"]}]',
            '[{"module_id": 0, "arm_ids": [true]}]',
        ):
            with self.subTest(bad_json=bad_json):
                record = self._create(seg=0, unit_ids=[21])
                with self.Session() as db:
                    row = db.get(models.ControlSession, record["id"])
                    row.Bindings_json = bad_json
                    db.commit()

                    snap = self.manager.snapshot(row)
                    self.assertEqual(snap["bindings"], [])

                    with self.assertRaises(SessionBindingsCorruptedError):
                        self.manager.read(db, record["id"], current_revision=5)

                    resumed = self.manager.resume(db, record["id"], ttl_seconds=1800, current_revision=5)
                    self.assertFalse(resumed["valid"])
                    self.assertEqual(resumed["reason"], REASON_CORRUPTED)

                    state = self.manager.state(db, ttl_seconds=1800, current_revision=5)
                    self.assertIsNone(state["session"])
                    self.assertEqual(state["reason"], REASON_CORRUPTED)
                    self.assertEqual(state["latest"]["bindings"], [])

    def test_null_bindings_json_keeps_legacy_primary_fallback(self):
        record = self._create(seg=0, unit_ids=[21], device_id=10, x=0, y=0)
        with self.Session() as db:
            row = db.get(models.ControlSession, record["id"])
            row.Bindings_json = None
            db.commit()
            loaded = self.manager.read(db, record["id"], current_revision=5)

        self.assertEqual(loaded["bindings"], [{
            "module_id": 0,
            "module_row_id": 10,
            "device_id": 10,
            "x": 0,
            "y": 0,
            "seg": 0,
            "arm_ids": [21],
            "unit_ids": [21],
        }])

    def test_append_preserves_device_id_when_module_row_missing(self):
        first = self._create(seg=0, unit_ids=[21], device_id=10, x=0, y=0)
        with self.Session() as db:
            appended = self.manager.append(
                db, first["id"], module_id=3, seg=3, unit_ids=[22],
                device_id=42, x=0, y=3, current_revision=5,
            )
            reappended = self.manager.append(
                db, first["id"], module_id=3, seg=3, unit_ids=[23],
                device_id=None, x=0, y=3, current_revision=5,
            )

        self.assertEqual(appended["device_id"], 42)
        self.assertEqual(appended["bindings"][1]["module_row_id"], 42)
        self.assertEqual(appended["bindings"][1]["device_id"], 42)
        self.assertEqual(reappended["device_id"], 42)
        self.assertEqual(reappended["bindings"][1]["module_row_id"], 42)
        self.assertEqual(reappended["bindings"][1]["arm_ids"], [22, 23])
        self.assertEqual(reappended["bindings"][1]["unit_ids"], [22, 23])

    def test_connection_revision_change_invalidates_session(self):
        record = self._create(connection_revision=5)

        with self.Session() as db:
            result = self.manager.resume(db, record["id"], ttl_seconds=1800, current_revision=6)

        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], REASON_CONNECTION_CHANGED)

    def test_expired_session_is_finalized_not_silently_reused(self):
        record = self._create()
        with self.Session() as db:
            row = db.get(models.ControlSession, record["id"])
            row.last_active_at = utcnow_naive() - timedelta(seconds=120)
            db.commit()

        with self.Session() as db:
            result = self.manager.resume(db, record["id"], ttl_seconds=60, current_revision=5)
        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], REASON_EXPIRED)

        with self.Session() as db:
            row = db.get(models.ControlSession, record["id"])
            self.assertIsNotNone(row.invalidated_at)
            self.assertEqual(row.invalid_reason, REASON_EXPIRED)

    def test_resume_slides_last_active_time(self):
        record = self._create()
        with self.Session() as db:
            row = db.get(models.ControlSession, record["id"])
            row.last_active_at = utcnow_naive() - timedelta(seconds=50)
            db.commit()
            before = db.get(models.ControlSession, record["id"]).last_active_at

        with self.Session() as db:
            self.assertTrue(self.manager.resume(db, record["id"], ttl_seconds=60, current_revision=5)["valid"])
            after = db.get(models.ControlSession, record["id"]).last_active_at

        self.assertGreater(after, before)
        with self.Session() as db:
            # 滑动后仍在有效期内：原本剩余 10s 不应成为判定依据
            self.assertTrue(self.manager.resume(db, record["id"], ttl_seconds=60, current_revision=5)["valid"])

    def test_unlimited_ttl_never_expires(self):
        record = self._create()
        with self.Session() as db:
            row = db.get(models.ControlSession, record["id"])
            row.last_active_at = utcnow_naive() - timedelta(days=2)
            db.commit()

        with self.Session() as db:
            result = self.manager.resume(db, record["id"], ttl_seconds=None, current_revision=5)

        self.assertTrue(result["valid"])

    def test_closed_session_cannot_be_resumed(self):
        record = self._create()
        with self.Session() as db:
            self.manager.close(db, record["id"])
            result = self.manager.resume(db, record["id"], ttl_seconds=1800, current_revision=5)

        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], REASON_CLOSED)

    def test_unknown_session_reports_missing(self):
        with self.Session() as db:
            result = self.manager.resume(db, "not-a-session", ttl_seconds=1800, current_revision=5)

        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], REASON_MISSING)

    def test_state_without_records_reports_missing(self):
        with self.Session() as db:
            state = self.manager.state(db, ttl_seconds=1800, current_revision=5)

        self.assertIsNone(state["session"])
        self.assertIsNone(state["latest"])
        self.assertEqual(state["reason"], REASON_MISSING)

    def test_invalidate_all_clears_every_active_session(self):
        first = self._create(seg=1, unit_ids=[21])
        second = self._create(seg=2, unit_ids=[22])

        with self.Session() as db:
            self.assertEqual(self.manager.invalidate_all(db, REASON_CONNECTION_CHANGED), 2)
            state = self.manager.state(db, ttl_seconds=1800, current_revision=5)

        self.assertIsNone(state["session"])
        self.assertEqual(state["reason"], REASON_CONNECTION_CHANGED)
        with self.Session() as db:
            for session_id in (first["id"], second["id"]):
                self.assertIsNotNone(db.get(models.ControlSession, session_id).invalidated_at)


if __name__ == "__main__":
    unittest.main()
