import unittest

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.endpoints import device_api, model_api
from app.db import models
from app.db.database import Base
from app.schemas import device as device_schemas
from app.schemas import model as model_schemas


class LegacyModelDeviceApiMapsToNewSchemaTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        self.db = TestingSession()
        self.db.add(models.User(User_ID=1, Username="admin", Password="x", Type_ID=1, Creator_ID=1))
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def test_model_api_uses_type_table(self):
        created = model_api.create_model(
            model_schemas.ModelCreate(Modelname="type one", Modeldescripte="desc"),
            self.db,
        )

        self.assertEqual(created["data"]["Model_ID"], created["data"]["Type_ID"])
        self.assertEqual(created["data"]["Modelname"], "type one")
        self.assertEqual(self.db.query(models.Type).count(), 1)

    def test_device_api_uses_module_table(self):
        self.db.add(models.Type(Type_ID=1, Typename="type one", creater_id=1))
        self.db.commit()

        created = device_api.create_device(
            device_schemas.DeviceCreate(Module_id=0, Model_ID=1, DeviceAddress=17, Devicedescript="module one"),
            self.db,
        )

        self.assertEqual(created["data"]["Device_ID"], created["data"]["Module_ID"])
        self.assertEqual(created["data"]["Module_ID"], 0)
        self.assertEqual(created["data"]["Model_ID"], 1)
        self.assertEqual(created["data"]["DeviceAddress"], 17)
        self.assertEqual(created["data"]["ModuleAddress"], "17")
        self.assertEqual(self.db.query(models.Module).count(), 1)

    def test_device_module_id_0_to_14_validation_and_crud_preserve_device_address(self):
        self.db.add(models.Type(Type_ID=1, Typename="type one", creater_id=1))
        self.db.commit()

        # SEG 0 and SEG 14 are both valid
        mod0 = device_api.create_device(
            device_schemas.DeviceCreate(Module_id=0, Model_ID=1, DeviceAddress=17, Devicedescript="SEG0"),
            self.db,
        )["data"]
        mod14 = device_api.create_device(
            device_schemas.DeviceCreate(Module_id=14, Model_ID=1, DeviceAddress=18, Devicedescript="SEG14"),
            self.db,
        )["data"]
        self.assertEqual(mod0["Module_ID"], 0)
        self.assertEqual(mod0["Device_ID"], 0)
        self.assertEqual(mod0["DeviceAddress"], 17)
        self.assertEqual(mod14["Module_ID"], 14)
        self.assertEqual(mod14["DeviceAddress"], 18)

        # GET and PUT work for SEG 0 without falsy bug and keep DeviceAddress intact
        fetched0 = device_api.get_device(0, self.db)["data"]
        self.assertEqual(fetched0["Module_ID"], 0)
        self.assertEqual(fetched0["DeviceAddress"], 17)

        updated0 = device_api.update_device(
            0,
            device_schemas.DeviceUpdate(DeviceAddress=34, Devicedescript="SEG0-updated"),
            self.db,
        )["data"]
        self.assertEqual(updated0["Module_ID"], 0)
        self.assertEqual(updated0["Device_ID"], 0)
        self.assertEqual(updated0["DeviceAddress"], 34)
        self.assertEqual(updated0["ModuleAddress"], "34")

        # Duplicate Module_id rejected with 409
        with self.assertRaises(HTTPException) as dup_seg:
            device_api.create_device(
                device_schemas.DeviceCreate(Module_id=0, Model_ID=1, DeviceAddress=35, Devicedescript="dup"),
                self.db,
            )
        self.assertEqual(dup_seg.exception.status_code, 409)

        # Duplicate (Model_ID, DeviceAddress) rejected with 409
        with self.assertRaises(HTTPException) as dup_addr:
            device_api.create_device(
                device_schemas.DeviceCreate(Module_id=1, Model_ID=1, DeviceAddress=34, Devicedescript="dup-coord"),
                self.db,
            )
        self.assertEqual(dup_addr.exception.status_code, 409)

        # Out-of-range or missing Module_id rejected by schema (FastAPI 422)
        for bad_seg in (-1, 15):
            with self.assertRaises(ValidationError):
                device_schemas.DeviceCreate(Module_id=bad_seg, Model_ID=1, DeviceAddress=36)
        with self.assertRaises(ValidationError):
            device_schemas.DeviceCreate(Model_ID=1, DeviceAddress=36)


if __name__ == "__main__":
    unittest.main()
