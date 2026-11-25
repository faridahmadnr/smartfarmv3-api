"""
Tests for Manual Sensor Data Input and Isolation (Step 7).
Covers POST /api/v1/sensor-data and PUT /api/v1/sensor-data/{id}/manual
across Admin, Pemilik, Peternak, and Orphan Peternak.
"""
import uuid
from datetime import datetime, timezone
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.models.user import User, UserRole
from app.models.kandang import Kandang
from app.models.sensor_data import SensorData
from app.config import get_settings


@pytest_asyncio.fixture
async def setup_sensor_input_testbed(db_session: AsyncSession, client: AsyncClient):
    """
    Setup testbed with:
    - Admin
    - Pemilik A + Kandang A
    - Peternak A (assigned to Pemilik A)
    - Pemilik B + Kandang B
    - Peternak Orphan (no pemilik_id)
    - Pre-existing sensor_data for Kandang A and Kandang B
    """
    settings = get_settings()

    # Admin
    admin = User(
        id=uuid.uuid4(),
        email="admin_sensor@example.com",
        username="adminsensor",
        full_name="Admin Sensor",
        hashed_password=get_password_hash("password123"),
        role=UserRole.ADMIN,
        is_active=True,
    )
    db_session.add(admin)

    # Pemilik A & Kandang A
    pemilik_a = User(
        id=uuid.uuid4(),
        email="pemilik_a_sensor@example.com",
        username="pemilikasensor",
        full_name="Pemilik A Sensor",
        hashed_password=get_password_hash("password123"),
        role=UserRole.PEMILIK,
        is_active=True,
    )
    db_session.add(pemilik_a)
    await db_session.flush()

    kandang_a = Kandang(
        id=uuid.uuid4(),
        nama="Kandang Sensor A",
        kode="KDG-SNA-001",
        lokasi="Blok A",
        kapasitas=5000,
        tipe_kandang="Closed House",
        is_active=True,
        pemilik_id=pemilik_a.id,
    )
    db_session.add(kandang_a)

    # Peternak A under Pemilik A
    peternak_a = User(
        id=uuid.uuid4(),
        email="peternak_a_sensor@example.com",
        username="peternakasensor",
        full_name="Peternak A Sensor",
        hashed_password=get_password_hash("password123"),
        role=UserRole.PETERNAK,
        pemilik_id=pemilik_a.id,
        is_active=True,
    )
    db_session.add(peternak_a)

    # Pemilik B & Kandang B
    pemilik_b = User(
        id=uuid.uuid4(),
        email="pemilik_b_sensor@example.com",
        username="pemilikbsensor",
        full_name="Pemilik B Sensor",
        hashed_password=get_password_hash("password123"),
        role=UserRole.PEMILIK,
        is_active=True,
    )
    db_session.add(pemilik_b)
    await db_session.flush()

    kandang_b = Kandang(
        id=uuid.uuid4(),
        nama="Kandang Sensor B",
        kode="KDG-SNB-001",
        lokasi="Blok B",
        kapasitas=3000,
        tipe_kandang="Open House",
        is_active=True,
        pemilik_id=pemilik_b.id,
    )
    db_session.add(kandang_b)

    # Peternak Orphan (no pemilik_id)
    peternak_orphan = User(
        id=uuid.uuid4(),
        email="orphan_sensor@example.com",
        username="orphansensor",
        full_name="Orphan Sensor",
        hashed_password=get_password_hash("password123"),
        role=UserRole.PETERNAK,
        pemilik_id=None,
        is_active=True,
    )
    db_session.add(peternak_orphan)

    # Initial sensor data for Kandang A
    sensor_a = SensorData(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        timestamp=datetime.now(timezone.utc),
        hari_ke=5,
        suhu=28.5,
        kelembaban=65.0,
        amoniak=12.0,
        pakan=100.0,
        minum=200.0,
        bobot=250.0,
        populasi=4900,
        death=2,
    )
    db_session.add(sensor_a)

    # Initial sensor data for Kandang B
    sensor_b = SensorData(
        id=uuid.uuid4(),
        kandang_id=kandang_b.id,
        timestamp=datetime.now(timezone.utc),
        hari_ke=8,
        suhu=29.0,
        kelembaban=70.0,
        amoniak=15.0,
        pakan=120.0,
        minum=220.0,
        bobot=350.0,
        populasi=2950,
        death=3,
    )
    db_session.add(sensor_b)

    await db_session.commit()

    async def login(username: str) -> dict:
        res = await client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": "password123"},
        )
        assert res.status_code == 200, f"Login failed for {username}: {res.text}"
        token = res.json()["data"]["access_token"]
        return {"Authorization": f"Bearer {token}"}

    headers_admin = await login("adminsensor")
    headers_pemilik_a = await login("pemilikasensor")
    headers_peternak_a = await login("peternakasensor")
    headers_pemilik_b = await login("pemilikbsensor")
    headers_orphan = await login("orphansensor")

    return {
        "admin": admin,
        "pemilik_a": pemilik_a,
        "kandang_a": kandang_a,
        "peternak_a": peternak_a,
        "pemilik_b": pemilik_b,
        "kandang_b": kandang_b,
        "peternak_orphan": peternak_orphan,
        "sensor_a": sensor_a,
        "sensor_b": sensor_b,
        "headers_admin": headers_admin,
        "headers_pemilik_a": headers_pemilik_a,
        "headers_peternak_a": headers_peternak_a,
        "headers_pemilik_b": headers_pemilik_b,
        "headers_orphan": headers_orphan,
        "iot_headers": {"X-API-Key": settings.iot_api_key},
    }


@pytest.mark.asyncio
class TestManualSensorInput:
    """Test suite for manual sensor input (POST /sensor-data) and manual field updates (PUT /sensor-data/{id}/manual)."""

    async def test_admin_pemilik_peternak_can_input_to_own_kandang(
        self, client: AsyncClient, setup_sensor_input_testbed: dict
    ):
        """1. Admin, Pemilik A, Peternak A berhasil input ke Kandang A."""
        data = setup_sensor_input_testbed
        kandang_a_id = str(data["kandang_a"].id)

        # A. Admin input ke Kandang A
        res_admin = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_a_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 6,
                "suhu": 29.5,
                "kelembaban": 66.0,
                "amoniak": 10.0,
            },
            headers=data["headers_admin"],
        )
        assert res_admin.status_code == 201, f"Admin input failed: {res_admin.text}"
        assert res_admin.json()["data"]["kandang_id"] == kandang_a_id

        # B. Pemilik A input ke Kandang A
        res_pemilik = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_a_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 7,
                "suhu": 30.0,
                "kelembaban": 67.0,
                "amoniak": 11.0,
            },
            headers=data["headers_pemilik_a"],
        )
        assert res_pemilik.status_code == 201, f"Pemilik A input failed: {res_pemilik.text}"
        assert res_pemilik.json()["data"]["kandang_id"] == kandang_a_id

        # C. Peternak A input ke Kandang A (milik pemiliknya)
        res_peternak = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_a_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 8,
                "suhu": 28.0,
                "kelembaban": 65.0,
                "amoniak": 9.0,
            },
            headers=data["headers_peternak_a"],
        )
        assert res_peternak.status_code == 201, f"Peternak A input failed: {res_peternak.text}"
        assert res_peternak.json()["data"]["kandang_id"] == kandang_a_id

    async def test_cross_tenant_manual_input_rejected_403(
        self, client: AsyncClient, setup_sensor_input_testbed: dict
    ):
        """2. Pemilik A dan Peternak A input ke Kandang B (?kandang_id=B) -> ditolak 403 Forbidden."""
        data = setup_sensor_input_testbed
        kandang_b_id = str(data["kandang_b"].id)

        # Pemilik A mencoba input ke Kandang B
        res_pemilik = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_b_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 10,
                "suhu": 29.0,
                "kelembaban": 65.0,
                "amoniak": 12.0,
            },
            headers=data["headers_pemilik_a"],
        )
        assert res_pemilik.status_code == 403, f"Expected 403, got: {res_pemilik.status_code}"

        # Peternak A mencoba input ke Kandang B
        res_peternak = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_b_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 10,
                "suhu": 29.0,
                "kelembaban": 65.0,
                "amoniak": 12.0,
            },
            headers=data["headers_peternak_a"],
        )
        assert res_peternak.status_code == 403, f"Expected 403, got: {res_peternak.status_code}"

    async def test_peternak_without_pemilik_rejected(
        self, client: AsyncClient, setup_sensor_input_testbed: dict
    ):
        """3. Peternak tanpa pemilik_id ditolak saat input manual."""
        data = setup_sensor_input_testbed
        kandang_a_id = str(data["kandang_a"].id)

        # A. Dengan kandang_id eksplisit -> ditolak 403 (tidak punya akses ke kandang mana pun)
        res_with_id = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_a_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 10,
                "suhu": 29.0,
                "kelembaban": 65.0,
                "amoniak": 12.0,
            },
            headers=data["headers_orphan"],
        )
        assert res_with_id.status_code == 403, f"Expected 403, got: {res_with_id.status_code}"

        # B. Tanpa kandang_id -> ditolak 404 (tidak memiliki kandang aktif)
        res_no_id = await client.post(
            "/api/v1/sensor-data",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 10,
                "suhu": 29.0,
                "kelembaban": 65.0,
                "amoniak": 12.0,
            },
            headers=data["headers_orphan"],
        )
        assert res_no_id.status_code in [403, 404], f"Expected 403/404, got: {res_no_id.status_code}"

    async def test_no_kandang_id_falls_back_to_own_kandang(
        self, client: AsyncClient, setup_sensor_input_testbed: dict
    ):
        """4. Tanpa kandang_id: data masuk ke kandang pertama milik user itu sendiri (bukan kandang user lain)."""
        data = setup_sensor_input_testbed
        kandang_a_id = str(data["kandang_a"].id)
        kandang_b_id = str(data["kandang_b"].id)

        # Pemilik A tanpa ?kandang_id
        res_a = await client.post(
            "/api/v1/sensor-data",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 11,
                "suhu": 29.1,
                "kelembaban": 64.0,
                "amoniak": 10.5,
            },
            headers=data["headers_pemilik_a"],
        )
        assert res_a.status_code == 201
        assert res_a.json()["data"]["kandang_id"] == kandang_a_id

        # Pemilik B tanpa ?kandang_id
        res_b = await client.post(
            "/api/v1/sensor-data",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 12,
                "suhu": 28.9,
                "kelembaban": 65.5,
                "amoniak": 11.2,
            },
            headers=data["headers_pemilik_b"],
        )
        assert res_b.status_code == 201
        assert res_b.json()["data"]["kandang_id"] == kandang_b_id

        # Peternak A tanpa ?kandang_id -> masuk ke kandang pemiliknya (Kandang A)
        res_peternak_a = await client.post(
            "/api/v1/sensor-data",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": 13,
                "suhu": 29.3,
                "kelembaban": 63.8,
                "amoniak": 10.1,
            },
            headers=data["headers_peternak_a"],
        )
        assert res_peternak_a.status_code == 201
        assert res_peternak_a.json()["data"]["kandang_id"] == kandang_a_id

    async def test_iot_endpoint_non_regression(
        self, client: AsyncClient, setup_sensor_input_testbed: dict
    ):
        """5. Jalur IoT dengan header X-API-Key tetap berhasil (tidak regresi)."""
        data = setup_sensor_input_testbed
        kandang_a_id = str(data["kandang_a"].id)

        res_iot = await client.post(
            f"/api/v1/sensor-data/iot?kandang_id={kandang_a_id}",
            json={
                "temperature": 30.2,
                "humidity": 68.0,
                "ammonia": 12.5,
            },
            headers=data["iot_headers"],
        )
        assert res_iot.status_code == 201, f"IoT ingestion failed: {res_iot.text}"
        assert res_iot.json()["data"]["kandang_id"] == kandang_a_id

    async def test_payload_validation_still_422(
        self, client: AsyncClient, setup_sensor_input_testbed: dict
    ):
        """6. Validasi payload tidak berubah (nilai di luar rentang tetap 422)."""
        data = setup_sensor_input_testbed
        kandang_a_id = str(data["kandang_a"].id)

        # Suhu negatif di luar batas wajar (validator Pydantic ge=0, le=60)
        res_invalid = await client.post(
            f"/api/v1/sensor-data?kandang_id={kandang_a_id}",
            json={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "hari_ke": -1,  # hari_ke ge=1
                "suhu": 150.0,  # suhu le=60
                "kelembaban": 200.0,  # kelembaban le=100
                "amoniak": -5.0,  # amoniak ge=0
            },
            headers=data["headers_pemilik_a"],
        )
        assert res_invalid.status_code == 422, f"Expected 422, got: {res_invalid.status_code}"

    async def test_put_manual_cross_tenant_isolation_and_integrity(
        self, client: AsyncClient, db_session: AsyncSession, setup_sensor_input_testbed: dict
    ):
        """
        7. PUT manual:
        - Pemilik A / Peternak A ke data Kandang B -> 404
        - Verifikasi data sensor B di DB tidak berubah setelah penolakan
        - Pemilik A / Peternak A ke data Kandang A -> 200
        - Admin ke data Kandang A dan B -> 200
        """
        data = setup_sensor_input_testbed
        sensor_a_id = str(data["sensor_a"].id)
        sensor_b_id = str(data["sensor_b"].id)

        # Record snapshot nilai awal Sensor B di DB
        stmt = select(SensorData).where(SensorData.id == data["sensor_b"].id)
        res_db = await db_session.execute(stmt)
        orig_sensor_b = res_db.scalar_one()
        orig_pakan = orig_sensor_b.pakan
        orig_minum = orig_sensor_b.minum
        orig_death = orig_sensor_b.death

        # A. Pemilik A mencoba PUT data Kandang B -> 404
        res_cross_pemilik = await client.put(
            f"/api/v1/sensor-data/{sensor_b_id}/manual",
            json={"pakan": 999.0, "death": 50},
            headers=data["headers_pemilik_a"],
        )
        assert res_cross_pemilik.status_code == 404, f"Expected 404, got: {res_cross_pemilik.status_code}"

        # B. Peternak A mencoba PUT data Kandang B -> 404
        res_cross_peternak = await client.put(
            f"/api/v1/sensor-data/{sensor_b_id}/manual",
            json={"pakan": 888.0, "death": 40},
            headers=data["headers_peternak_a"],
        )
        assert res_cross_peternak.status_code == 404, f"Expected 404, got: {res_cross_peternak.status_code}"

        # C. Verifikasi data sensor B di DB TIDAK BERUBAH
        await db_session.refresh(orig_sensor_b)
        assert orig_sensor_b.pakan == orig_pakan, "Data pakan di DB berubah setelah penolakan!"
        assert orig_sensor_b.minum == orig_minum, "Data minum di DB berubah setelah penolakan!"
        assert orig_sensor_b.death == orig_death, "Data death di DB berubah setelah penolakan!"

        # D. Pemilik A PUT data Kandang A -> 200
        res_pemilik_ok = await client.put(
            f"/api/v1/sensor-data/{sensor_a_id}/manual",
            json={"pakan": 150.0, "bobot": 300.0, "death": 5},
            headers=data["headers_pemilik_a"],
        )
        assert res_pemilik_ok.status_code == 200, f"Expected 200, got: {res_pemilik_ok.text}"
        assert res_pemilik_ok.json()["data"]["pakan"] == 150.0
        assert res_pemilik_ok.json()["data"]["death"] == 5

        # E. Peternak A PUT data Kandang A -> 200
        res_peternak_ok = await client.put(
            f"/api/v1/sensor-data/{sensor_a_id}/manual",
            json={"minum": 250.0, "populasi": 4850},
            headers=data["headers_peternak_a"],
        )
        assert res_peternak_ok.status_code == 200, f"Expected 200, got: {res_peternak_ok.text}"
        assert res_peternak_ok.json()["data"]["minum"] == 250.0
        assert res_peternak_ok.json()["data"]["populasi"] == 4850

        # F. Admin PUT data Kandang B -> 200 (Admin lolos lewat check_access)
        res_admin_ok = await client.put(
            f"/api/v1/sensor-data/{sensor_b_id}/manual",
            json={"pakan": 135.0, "death": 4},
            headers=data["headers_admin"],
        )
        assert res_admin_ok.status_code == 200, f"Expected 200, got: {res_admin_ok.text}"
        assert res_admin_ok.json()["data"]["pakan"] == 135.0
        assert res_admin_ok.json()["data"]["death"] == 4
