"""V2 Excel contract and writes with SQLite foreign-key enforcement enabled."""
import json
import asyncio
import re
import runpy
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.device_catalog import get_device_config
from app.crud.finetuning import save_fine_tuning_config
from app.db import models
from app.db.database import Base
from app.db.schema import ensure_schema, inspect_schema
from app.ros.rosbridge import build_fine_tuning_publish_payload, resolve_module_seg
from app.schemas.finetuning import FineTuningConfigCreate


class V2ContractTest(unittest.TestCase):
    def test_every_excel_field_matches_name_type_null_key_and_default(self):
        contract = json.loads((Path(__file__).parent / 'fixtures/v2_schema_contract.json').read_text(encoding='utf-8'))
        tables = contract['tables']
        self.assertEqual(set(tables), set(Base.metadata.tables))
        self.assertEqual(230, sum(len(fields) for fields in tables.values()))
        for name, fields in tables.items():
            table = Base.metadata.tables[name]
            self.assertEqual([f[0] for f in fields], list(table.columns.keys()))
            for field, sql_type, nullable, key, default, row in fields:
                with self.subTest(table=name, field=field, excel_row=row):
                    column = table.c[field]
                    expected = {'int': 'INTEGER', 'bool': 'BOOLEAN'}.get(sql_type.lower(), sql_type.upper())
                    self.assertEqual(expected, str(column.type))
                    # 保留原 Excel 快照，单独验证获批的可空性变化。
                    if (name, field) == ("Tasks_tracing", "Workflow_id"):
                        self.assertEqual((row, nullable), (70, False))
                        self.assertTrue(column.nullable)
                        self.assertIsNone(column.default)
                        self.assertEqual([fk.target_fullname for fk in column.foreign_keys],
                                         ["Workflows.Workflow_id"])
                    elif (name, field) == ("Fine_tuning_config", "Sensor_id"):
                        self.assertEqual((row, nullable), (242, False))
                        self.assertTrue(column.nullable)
                        self.assertIsNone(column.default)
                        self.assertEqual([fk.target_fullname for fk in column.foreign_keys],
                                         ["Sensors.Sensor_id"])
                    else:
                        self.assertEqual(nullable, column.nullable)
                    self.assertEqual('主键' in key, column.primary_key)
                    if '外键' in key:
                        self.assertTrue(column.foreign_keys)
                    if '自增' in str(default) or '自增' in key:
                        self.assertTrue(column.autoincrement)
                    if default is None or default == '自增':
                        self.assertIsNone(column.server_default)
                    else:
                        actual = str(column.server_default.arg).lower()
                        expected = str(default).lower()
                        if expected == '当前时间':
                            self.assertIn(actual, ('now()', 'current_timestamp'))
                        elif isinstance(default, bool):
                            self.assertEqual(expected, actual)
                        else:
                            self.assertEqual(expected, actual.strip("'"))

    def test_ros2_seg_zero_and_v2_hardware_catalog(self):
        with patch.dict('os.environ', {'ROS_VERSION': '2'}):
            self.assertEqual(0, resolve_module_seg(0))
            payload = build_fine_tuning_publish_payload('rotation', 1, 0, 1)
            self.assertEqual(0, payload['message']['module_id'])
            config = get_device_config()
            self.assertEqual([21, 22, 23, 24, 25], [a['value'] for a in config['arms']])
            types = {t['label']: t['sensor_ids'] for t in config['sensor_types']}
            self.assertEqual(31, types['压力传感器']['21'])
            self.assertEqual(40, types['陀螺仪传感器']['25'])
            self.assertEqual(15, types['伸缩电机']['25'])


class V2ForeignKeyWritesTest(unittest.TestCase):
    def setUp(self):
        # 批次读写会切至工作线程，所有会话必须看到同一个隔离库及外键约束。
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        @event.listens_for(self.engine, 'connect')
        def enable_fk(connection, _):
            connection.execute('PRAGMA foreign_keys=ON')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.user = models.User.__table__
        self.module = models.Module.__table__
        self.unit = models.Unit.__table__
        self.sensor = models.Sensor.__table__
        with self.engine.begin() as c:
            c.execute(self.user.insert().values(User_id=1, User_name='admin', Password='hash', Creator_id=1))
            c.execute(models.Type.__table__.insert().values(Type_id=1, Type_name='type', Creator_id=1))
            c.execute(self.module.insert().values(Module_row_id=100, Module_id=0, Type_id=1, Module_address='17', Creator_id=1))
            c.execute(self.unit.insert().values(Unit_id=200, Module_id=0, Arm_id=21, Creator_id=1))
            c.execute(self.sensor.insert().values(Sensor_id=300, Module_id=0, Arm_id=21, Device_id=31,
                                               Is_read=1, Unit_address=0, Creator_id=1))
            c.execute(models.Work.__table__.insert().values(Work_id=1, Work_name='work', Creator_id=1))

    def test_v2_database_startup_alignment_preserves_rows(self):
        ensure_schema(self.engine)
        ensure_schema(self.engine)
        self.assertEqual({'missing_tables': [], 'tables': []}, inspect_schema(self.engine))
        with self.engine.connect() as c:
            self.assertEqual(0, c.scalar(select(self.module.c.Module_id)))
            self.assertEqual([], c.exec_driver_sql('PRAGMA foreign_key_check').all())

    def test_pressure_fk_migration_preserves_snapshots_keys_and_sequence(self):
        # 只取脚本的建表 DDL，在内存中复现原表。保留旧数据，含已删除的最高主键。
        script = Path(__file__).resolve().parents[3] / "sqlite_create_ros2.py"
        ddl = dict(runpy.run_path(str(script))["TABLES"])["Fine_tuning_config"]
        old_ddl, count = re.subn(r"\bSensor_id\s+INTEGER,", "Sensor_id INTEGER NOT NULL,", ddl)
        self.assertEqual(1, count)
        table = models.FineTuningConfig.__table__
        with self.engine.begin() as c:
            table.drop(c)
            c.exec_driver_sql(old_ddl)
            for key in (7, 12):
                c.execute(table.insert().values(Fine_tuning_config_id=key, Module_id=0, Unit_id=200,
                          Sensor_id=300, Config_json='{"sensor_id":31}', Notes="原记录", Creator_id=1))
            c.execute(table.delete().where(table.c.Fine_tuning_config_id == 12))
            before = c.execute(select(table)).all()
            self.assertFalse(next(col["nullable"] for col in inspect(c).get_columns(table.name)
                                  if col["name"] == "Sensor_id"))
        for _ in range(2):
            self.assertEqual({"missing_tables": [], "tables": []}, ensure_schema(self.engine))
        with self.engine.begin() as c:
            self.assertEqual(before, c.execute(select(table)).all())
            fks = {(fk["constrained_columns"][0], fk["referred_table"], fk["referred_columns"][0])
                   for fk in inspect(c).get_foreign_keys(table.name)}
            self.assertEqual({("Module_id", "Module", "Module_id"), ("Unit_id", "Unit", "Unit_id"),
                              ("Sensor_id", "Sensors", "Sensor_id"), ("Creator_id", "Users", "User_id")}, fks)
            self.assertEqual({i.name for i in table.indexes},
                             {i["name"] for i in inspect(c).get_indexes(table.name)})
            insert = table.insert().values(Module_id=0, Unit_id=200, Config_json="{}", Creator_id=1)
            saved = c.execute(insert.values(Sensor_id=None))
            self.assertGreater(saved.inserted_primary_key[0], 12)
            with self.assertRaises(IntegrityError):
                c.execute(insert.values(Sensor_id=999))
            self.assertEqual([], c.exec_driver_sql("PRAGMA foreign_key_check").all())

    def test_config_uses_database_row_ids_and_keeps_request_hardware_identity(self):
        config = FineTuningConfigCreate(module_id=0, unit_id=21, sensor_id=31, device_id=1, devices=[])
        with Session(self.engine) as db:
            record = save_fine_tuning_config(db, config)
            self.assertEqual((0, 200, 300), (record.Module_id, record.Unit_id, record.Sensor_id))
            snapshot = json.loads(record.Config_json)
            self.assertEqual((21, 31), (snapshot['unit_id'], snapshot['sensor_id']))

    def test_invalid_config_is_rejected_before_zeroing_command(self):
        from fastapi import HTTPException
        from app.api.endpoints.finetuning import save_config
        config = FineTuningConfigCreate(module_id=0, unit_id=21, sensor_id=999,
                                       device_id=1, devices=[], calibrated=True)
        with Session(self.engine) as db, patch('app.api.endpoints.finetuning.get_ros_dispatcher') as dispatcher:
            with patch('app.ros.runtime_settings.runtime_settings.snapshot',
                       return_value={'revision': 0, 'drawing_mode': 'real'}):
                with self.assertRaises(HTTPException) as caught:
                    save_config(config, db)
            self.assertEqual(422, caught.exception.status_code)
            dispatcher.assert_not_called()

    def test_duplicate_arm_sensor_and_unknown_arm_are_rejected(self):
        attempts = [self.module.insert().values(Module_id=0, Type_id=1, Module_address='18', Creator_id=1),
                    self.unit.insert().values(Module_id=0, Arm_id=21, Creator_id=1),
                    self.sensor.insert().values(Module_id=0, Arm_id=21, Device_id=31, Is_read=1, Unit_address=0, Creator_id=1),
                    self.sensor.insert().values(Module_id=0, Arm_id=22, Device_id=32, Is_read=1, Unit_address=0, Creator_id=1)]
        for statement in attempts:
            with self.subTest(statement=str(statement)), self.assertRaises(IntegrityError):
                with self.engine.begin() as c:
                    c.execute(statement)

    def test_session_resolves_module_row_id_instead_of_using_address(self):
        from app.ros.control_session import ControlSessionManager
        with Session(self.engine) as db, patch.dict('os.environ', {'ROS_VERSION': '2'}):
            result = ControlSessionManager().create(db, module_id=0, seg=0,
                                                   unit_ids=[21], device_id=17)
            self.assertEqual((0, 0, 100), (result['module_id'], result['seg'], result['device_id']))

    def test_drawing_latest_version_must_belong_to_same_drawing(self):
        drawing = models.Drawing.__table__
        version = models.DrawingVersion.__table__
        with self.engine.begin() as c:
            c.execute(drawing.insert(), [dict(Drawing_id=i, Drawing_name=str(i), Drawing_descript='drawing', Drawing_file_address='a', Creator_id=1) for i in (1, 2)])
            c.execute(version.insert().values(Drawings_version_id=1, Drawing_id=1, Drawing_file_address='v1', Creator_id=1, Modify_id=1))
            c.execute(drawing.update().where(drawing.c.Drawing_id == 1).values(New_version_id=1))
        with self.assertRaises(IntegrityError), self.engine.begin() as c:
            c.execute(drawing.update().where(drawing.c.Drawing_id == 2).values(New_version_id=1))

    def test_archive_timestamps_can_repeat_with_distinct_auto_ids(self):
        now = datetime(2026, 12, 3)
        rows = [(models.SensorLog.__table__, dict(Sensor_id=300, Work_id=1, Is_read=1, Data='{}')),
                (models.Calculation.__table__, dict(Work_id=1, Is_read=1)),
                (models.PointData.__table__, dict(Point='[]', Arms_address='[]'))]
        with self.engine.begin() as c:
            for table, values in rows:
                first = c.execute(table.insert().values(**values, Create_time=now, Creator_id=1)).inserted_primary_key
                second = c.execute(table.insert().values(**values, Create_time=now, Creator_id=1)).inserted_primary_key
                self.assertNotEqual(first, second)
        indexes = inspect(self.engine).get_indexes('Sensor_logs')
        self.assertTrue(any(i['column_names'] == ['Sensor_id', 'Create_time'] and not i['unique'] for i in indexes))


class V2BatchWriteTest(unittest.IsolatedAsyncioTestCase):
    async def test_seg_zero_batch_completes_with_v2_ids_and_foreign_keys(self):
        from test_finetuning_record_semantics import RecordingClient
        from app.ros.finetuning_batch import BatchManager
        from app.ros.profile import ROS2_PROFILE
        from app.schemas.finetuning import FineTuningBatchCreate
        fixture = V2ForeignKeyWritesTest()
        fixture.setUp()
        try:
            sessions = sessionmaker(bind=fixture.engine, expire_on_commit=False)
            manager = BatchManager(sessions, state_timeout=0.2, motion_timeout=0.5)
            client = RecordingClient(positions={1: 10})
            client.profile = ROS2_PROFILE
            request = FineTuningBatchCreate(request_id='v2_seg_0', module_id=0, unit_id=21,
                                           adjustments=[{'parameter_name': 'rotation', 'position': 2}])
            with patch.dict('os.environ', {'ROS_VERSION': '2'}):
                job = await manager.start(request, client, 1)
                await asyncio.wait_for(manager.tasks[job['id']], 3)
                result = manager.get(job['id'])
            self.assertEqual('completed', result['status'])
            self.assertEqual((0, 21), (result['module_id'], result['unit_id']))
            with sessions() as db:
                record = db.query(models.FineTuning).one()
                self.assertEqual((0, 21, 12), (record.Module_id, record.Arm_id, record.Expected_value))
        finally:
            fixture.doCleanups()
