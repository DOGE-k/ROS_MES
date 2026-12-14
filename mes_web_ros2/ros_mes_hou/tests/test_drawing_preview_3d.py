import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi import FastAPI
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import drawing
from app.core.config import Settings
from app.core.security import create_access_token
from app.db import models
from app.db.database import Base, get_db
from app.services.drawing_preview import (
    DrawingPreviewError, align_max_face_down, build_drawing_preview, parse_drawing_points_cm,
    select_target, solve_3dof, split_into_modules,
)


class PreviewCalculationTest(unittest.TestCase):
    def setUp(self):
        self.config = Settings()
        # 保留来源算法的基准夹具，另测 V2 默认几何。
        self.config.PREVIEW_ARM_TIP_ZERO_CM = 12.5
        self.config.PREVIEW_WORKPIECE_CLEARANCE_CM = 0

    def test_formats_and_units(self):
        part = {"坐标列表": [{"全局X(mm)": 10, "全局Y(mm)": -30, "全局Z(mm)": 12}]}
        for payload in ({"虚拟部件列表": [part]}, [[10, -30, 12]], {"points": [[10, -30, 12]]},
                        {"points": [[10, -30, 12]], "unit": "mm"},
                        {"points": [[1, -3, 1.2]], "unit": "cm"}):
            np.testing.assert_allclose(parse_drawing_points_cm(payload), [[1, -3, 1.2]])

    def test_invalid_coordinates_and_oversized_grid(self):
        for bad in ([], None, [1], [[1, 2]], [[1, 2, 3, 4]], [[True, 2, 3]], [[None, 1, 2]],
                    [[1, 2, "3"]], [[1, 2, float("nan")]], [[1, 2, float("inf")]],
                    {"虚拟部件列表": [{"坐标列表": [{}]}]}, {"虚拟部件列表": [None]},
                    {"points": [[1, 2, 3]], "unit": "m"}, [[0, 0, 0], [1e20, 1, 1]]):
            with self.subTest(bad=bad), self.assertRaises(DrawingPreviewError):
                build_drawing_preview(bad, self.config)

    def test_pca_and_placement(self):
        corners = np.array([[x, y, z] for x in [-9, 9] for y in [-2, 2] for z in [-1, 1]])
        tilted = corners @ np.array([[0.6, 0.8, 0], [-0.8, 0.6, 0], [0, 0, 1]])
        aligned = align_max_face_down(tilted + [7, 8, 9])
        np.testing.assert_allclose(aligned.mean(axis=0), [7, 8, 9])
        np.testing.assert_allclose(np.ptp(aligned, axis=0), [4, 18, 2])
        result = build_drawing_preview({"points": tilted.tolist(), "unit": "cm"}, self.config)
        self.assertEqual(result["bbox"], {"min": [3, 16, 12.5], "max": [7, 34, 14.5]})

    def test_sparse_grid_and_full_band_score(self):
        modules, _ = split_into_modules(np.array([[0, 0, 13], [30, 150, 13]]), self.config)
        self.assertEqual([m["module_id"] for m in modules], [17, 51])
        points = np.array([[2.1, 0, 12.5], [1.0, 0, 12.5], [0.8, 0, 14.3]])
        arm = select_target(points, [0, 0, 0], self.config)
        self.assertEqual(arm["target_cm"], [1.0, 0, 12.5])
        self.assertEqual(arm["j3_mm"], 0.4)

    def test_invalid_config(self):
        for key, value in [("MODULE_SIZE_X_CM", 0), ("MAX_RENDER_POINTS", 0),
                           ("TELESCOPIC_MIN_MM", 30), ("ARM_TIP_ZERO_CM", float("nan"))]:
            with self.subTest(key=key), patch.object(self.config, "PREVIEW_" + key, value):
                with self.assertRaisesRegex(DrawingPreviewError, "配置"):
                    build_drawing_preview([[1, 2, 3]], self.config)

    def test_single_module_and_null_angles(self):
        result = build_drawing_preview([[100, 20, 70]], self.config)
        self.assertEqual(result["modules"][0]["module_id"], 17)
        self.assertEqual(result["arms"][2]["target_cm"], [5, 25, 12.5])
        self.assertEqual(result["arms"][2]["j3_mm"], 0)
        arm = result["arms"][1]
        self.assertEqual(arm["strategy"], "no_material")
        self.assertFalse(arm["is_reachable"])
        self.assertTrue(all(arm[key] is None for key in ("target_cm", "j1_deg", "j2_deg", "j3_mm")))

    def test_three_by_three_and_boundaries(self):
        points = np.array([[x, y, 12.5] for x in [0, 10, 20, 30] for y in [0, 50, 100, 150]])
        modules, arms = split_into_modules(points, self.config)
        self.assertEqual([m["module_id"] for m in modules], [17, 18, 19, 33, 34, 35, 49, 50, 51])
        self.assertEqual([m["point_count"] for m in modules], [1, 1, 2, 1, 1, 2, 2, 2, 4])
        for module in modules:
            group = [a for a in arms if a["module_id"] == module["module_id"]]
            self.assertEqual([a["unit_id"] for a in group], [32, 64, 96, 128, 160])
            self.assertEqual([a["arm_index"] for a in group], [1, 2, 3, 4, 5])
        _, arms = split_into_modules(np.array([[5, 10, 12.5], [5, 50, 12.5]]), self.config)
        self.assertEqual([a["arm_index"] for a in arms if a["strategy"] != "no_material"], [2, 5])

    def test_reach_limits_and_unreachable_reasons(self):
        for xyz, expected in (([0, 0, 10.5], -20), ([0, 0, 14.5], 20), ([0, 0, 13], 5)):
            arm = select_target(np.array([xyz]), [0, 0, 0], self.config)
            self.assertTrue(arm["is_reachable"])
            self.assertEqual(arm["j3_mm"], expected)
        for point, reason in (([5, 0, 12], "摆动"), ([0, 0, 15], "行程"), ([0, 0, -12], "上方")):
            arm = select_target(np.array([point]), [0, 0, 0], self.config)
            self.assertEqual(arm["strategy"], "unreachable")
            self.assertIn(reason, arm["unreachable_reason"])

    def test_vertical_preference_and_ik(self):
        points = np.array([[0, 0.5, 13.5], [0, -0.5, 13.0], [0, 0.6, 12.5]])
        self.assertEqual(select_target(points, [0, 0, 0], self.config)["target_cm"], points[1].tolist())
        self.assertEqual(solve_3dof([0, -3, 12], self.config), (-90, 14.04, -1.31))
        self.assertEqual(solve_3dof([0, 9, 20], self.config), (90, 20, 20))
        self.config.PREVIEW_ARM_TIP_ZERO_CM = 10
        self.assertEqual(solve_3dof([0, 0, 9.5], self.config), (0, 0, -5))

    def test_ros2_geometry_limits_and_azimuth(self):
        config = Settings()
        for point, angles in (([0, 0, 8], (0, 0, -20)), ([0, 0, 12], (0, 0, 20)),
                              ([0, 2, 10], (90, 11.31, 1.98)), ([-2, 0, 10], (180, 11.31, 1.98))):
            arm = select_target(np.array([point]), [0, 0, 0], config)
            self.assertEqual((arm["j1_deg"], arm["j2_deg"], arm["j3_mm"]), angles)
        config.PREVIEW_ROTATION_MAX_DEG = 45
        self.assertFalse(select_target(np.array([[0, 2, 10]]), [0, 0, 0], config)["is_reachable"])

    def test_sampling_is_stable_and_does_not_affect_ik(self):
        points = np.random.default_rng(10).random((30001, 3)).tolist()
        self.config.PREVIEW_MAX_RENDER_POINTS = 50000
        first = build_drawing_preview(points, self.config)
        self.assertEqual((first["point_count_total"], first["point_count_rendered"]), (30001, 30000))
        self.assertEqual(first["points"], build_drawing_preview(points, self.config)["points"])
        self.config.PREVIEW_MAX_RENDER_POINTS = 3
        second = build_drawing_preview(points, self.config)
        self.assertEqual(len(second["points"]), 3)
        for key in ("bbox", "modules", "arms"):
            self.assertEqual(first[key], second[key])


class PreviewRouteTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        upload = patch.object(drawing, "UPLOAD_DIR", temp.name)
        upload.start()
        self.addCleanup(upload.stop)
        self.path = directory / "part.json"
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        self.sessions = sessions
        with sessions() as db:
            db.add(models.User(User_ID=1, Username="preview", Password="unused", Creator_ID=1))
            for i in (1, 2):
                db.add(models.Drawing(Drawing_ID=i, Drawingname="工件", Drawingdescripte="",
                                      Drawingfile=str(self.path), Creator_ID=1, del_flag=i == 2))
            db.commit()
        self.sql = []
        event.listen(engine, "before_cursor_execute", lambda _c, _x, sql, *_: self.sql.append(sql))

        def test_db():
            with sessions() as session:
                yield session

        self.app = FastAPI()
        self.app.include_router(drawing.router, prefix="/api/drawing")
        self.app.dependency_overrides[get_db] = test_db

    def get(self, drawing_id=1, authenticated=True):
        messages = []
        headers = []
        if authenticated:
            token = create_access_token({"sub": "preview"})
            headers.append((b"authorization", f"Bearer {token}".encode()))

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            messages.append(message)

        path = f"/api/drawing/{drawing_id}/preview-3d"
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
            "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
            "headers": headers, "client": ("test", 1), "server": ("test", 80), "root_path": "",
        }

        async def request():
            # Windows 的事件循环初始化需要 socketpair，在循环启动后才拦截连接。
            with patch("socket.socket.connect", side_effect=AssertionError("离线预览禁止联网")):
                await self.app(scope, receive, send)

        asyncio.run(request())
        return messages[0]["status"], json.loads(messages[1]["body"])

    def test_auth_missing_removed_and_bad_json(self):
        self.assertEqual(self.get(authenticated=False)[0], 401)
        self.assertEqual(self.get()[0], 404)
        self.path.write_text("[[1,2,3]]")
        for drawing_id in (2, 99):
            self.assertEqual(self.get(drawing_id)[0], 404)
        for text in ("[]", "{", "[[1,2,NaN]]", '{"points":[[1,2]]}'):
            self.path.write_text(text)
            status, body = self.get()
            self.assertEqual(status, 422)
            self.assertTrue(body["detail"])

    def test_read_only_response(self):
        data = b'{"points":[[0,0,0]]}'
        self.path.write_bytes(data)
        status, body = self.get()
        self.assertEqual(status, 200)
        self.assertEqual(body["code"], 200)
        self.assertEqual(body["data"]["drawing_id"], 1)
        self.assertIs(body["data"]["is_simulated_preview"], True)
        self.assertEqual(len(body["data"]["arms"]), 5)
        self.assertEqual(body["data"]["points"], [[5, 25, 11]])
        self.assertEqual(body["data"]["arms"][2]["j3_mm"], 10)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual([sql.split()[0] for sql in self.sql], ["SELECT", "SELECT"])

    def test_reject_file_outside_drawing_roots(self):
        self.path.write_text("[[0,0,0]]")
        with patch.object(drawing, "UPLOAD_DIR", str(self.path.parent / "other")):
            self.assertEqual(self.get()[0], 404)

    def test_locked_user_and_invalid_id(self):
        self.assertEqual(self.get(2**63)[0], 404)
        with self.sessions() as db:
            db.get(models.User, 1).Is_lock = True
            db.commit()
        self.assertEqual(self.get()[0], 403)

    def test_legacy_relative_path_and_traversal(self):
        root = self.path.parent
        legacy = root / "Drawing"
        legacy.mkdir()
        (legacy / "legacy.json").write_text("[[0,0,0]]")
        with patch.object(drawing.settings, "PROJECT_ROOT", str(root)), self.sessions() as db:
            for address, status in (("Drawing/legacy.json", 200), ("Drawing/../Drawing/legacy.json", 404),
                                    ("Drawing", 404), ("", 404)):
                db.get(models.Drawing, 1).Drawing_file_address = address
                db.commit()
                self.assertEqual(self.get()[0], status)

    def test_version_ownership_and_consistency(self):
        self.path.write_text("[[0,0,0]]")
        with self.sessions() as db:
            db.get(models.Drawing, 1).New_version_id = 3
            db.commit()
            self.assertEqual(self.get()[0], 404)
            version = models.DrawingVersion(Drawings_version_id=3, Drawing_id=2,
                Drawing_file_address=str(self.path), Creator_id=1, Modify_id=1)
            db.add(version)
            db.commit()
            self.assertEqual(self.get()[0], 404)
            version.Drawing_id = 1
            db.commit()
            self.assertEqual(self.get()[0], 200)
            version.Del_flag = True
            db.commit()
            self.assertEqual(self.get()[0], 404)
            version.Del_flag = False
            version.Drawing_file_address = "wrong.json"
            db.commit()
            self.assertEqual(self.get()[0], 404)
