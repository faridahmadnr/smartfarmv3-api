"""
Comprehensive tests for Step 9:
- Dynamic calculation of 'Hari ke-' on daily logs (Asia/Jakarta timezone conversion before .date(), null if start date empty).
- CSV export for daily logs with 'Hari Ke' column.
- CSV export for sensor data with exact 13 columns:
  [Tanggal, Jam, Hari Ke, Suhu, Kelembaban, Amoniak, Pakan, Minum, Bobot, Populasi, Kematian, Luas Kandang, Class].
- Class mapping ('ml' prioritized over 'dl', Normal/Abnormal mapped explicitly, empty if none).
- Bulk export with 2,000+ rows.
- Cross-tenant isolation and empty data handling.
"""
import uuid
import csv
import io
import zoneinfo
from datetime import datetime, date, timezone, timedelta
import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.models.user import User, UserRole
from app.models.kandang import Kandang
from app.models.daily_log import DailyLog
from app.models.sensor_data import SensorData
from app.models.prediction import Prediction
from app.services.daily_log_service import calculate_hari_ke_daily_log
from app.services.sensor_data_service import map_classification_class


# ==============================================================================
# Unit Tests for Helper Functions
# ==============================================================================

def test_calculate_hari_ke_timezone_conversion():
    """
    Test 1: Chick-in 2026-11-19 22:00 UTC (= 20 Nov 05:00 WIB)
    dan log tanggal 20 Nov -> hari_ke = 1.
    """
    chick_in_utc = datetime(2026, 11, 19, 22, 0, 0, tzinfo=timezone.utc)
    
    # Same day (Day 1)
    assert calculate_hari_ke_daily_log(date(2026, 11, 20), chick_in_utc) == 1
    # Next day (Day 2)
    assert calculate_hari_ke_daily_log(date(2026, 11, 21), chick_in_utc) == 2
    # Day 6
    assert calculate_hari_ke_daily_log(date(2026, 11, 25), chick_in_utc) == 6
    # Log before chick-in -> max(1, negative+1) = 1
    assert calculate_hari_ke_daily_log(date(2026, 11, 19), chick_in_utc) == 1


def test_calculate_hari_ke_naive_timestamp_treated_as_utc():
    """
    Test timestamp without tzinfo is treated as UTC.
    """
    naive_chick_in = datetime(2026, 11, 19, 22, 0, 0)  # naive
    # 22:00 naive treated as UTC = 05:00 WIB next day (Nov 20)
    assert calculate_hari_ke_daily_log(date(2026, 11, 20), naive_chick_in) == 1


def test_calculate_hari_ke_empty_start_date_returns_none():
    """
    Test if tanggal_mulai_siklus is None -> returns None.
    """
    assert calculate_hari_ke_daily_log(date(2026, 11, 20), None) is None
    assert calculate_hari_ke_daily_log(None, datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)) is None


def test_map_classification_class():
    """
    Test explicit mapping of classification:
    - Normal -> Normal
    - Abnormal -> Abnormal
    - Unknown/None -> ""
    """
    assert map_classification_class("Normal") == "Normal"
    assert map_classification_class("normal") == "Normal"
    assert map_classification_class(" NORMAL ") == "Normal"
    assert map_classification_class("Abnormal") == "Abnormal"
    assert map_classification_class("abnormal") == "Abnormal"
    assert map_classification_class(" ABNORMAL ") == "Abnormal"
    assert map_classification_class(None) == ""
    assert map_classification_class("") == ""
    assert map_classification_class("Risk") == ""
    assert map_classification_class("Unknown") == ""


# ==============================================================================
# Integration Test Fixtures
# ==============================================================================

@pytest_asyncio.fixture
async def setup_step9_testbed(db_session: AsyncSession):
    """
    Testbed with:
    - Pemilik A with Kandang A (with tanggal_mulai_siklus & luas = 120.5)
    - Pemilik B with Kandang B (tanggal_mulai_siklus = None, luas = None)
    """
    chick_in_utc = datetime(2026, 11, 19, 22, 0, 0, tzinfo=timezone.utc)

    # Pemilik A
    pemilik_a = User(
        id=uuid.uuid4(),
        email="pemilik_a_step9@example.com",
        username="pemilikastep9",
        full_name="Pemilik A Step 9",
        hashed_password=get_password_hash("password123"),
        role=UserRole.PEMILIK,
        is_active=True,
    )
    db_session.add(pemilik_a)
    await db_session.flush()

    kandang_a = Kandang(
        id=uuid.uuid4(),
        nama="Kandang A Step 9",
        kode="KD-S9-A",
        pemilik_id=pemilik_a.id,
        is_active=True,
        luas=120.5,
        tipe_kandang="Closed House",
        tanggal_mulai_siklus=chick_in_utc,
    )
    db_session.add(kandang_a)

    # Pemilik B
    pemilik_b = User(
        id=uuid.uuid4(),
        email="pemilik_b_step9@example.com",
        username="pemilikbstep9",
        full_name="Pemilik B Step 9",
        hashed_password=get_password_hash("password123"),
        role=UserRole.PEMILIK,
        is_active=True,
    )
    db_session.add(pemilik_b)
    await db_session.flush()

    kandang_b = Kandang(
        id=uuid.uuid4(),
        nama="Kandang B Step 9",
        kode="KD-S9-B",
        pemilik_id=pemilik_b.id,
        is_active=True,
        luas=None,
        tipe_kandang="Open House",
        tanggal_mulai_siklus=None,
    )
    db_session.add(kandang_b)
    await db_session.commit()

    return {
        "pemilik_a": pemilik_a,
        "kandang_a": kandang_a,
        "pemilik_b": pemilik_b,
        "kandang_b": kandang_b,
    }


async def get_token_for_user(client: AsyncClient, username: str) -> str:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": "password123"},
    )
    assert res.status_code == 200, f"Login failed for {username}: {res.text}"
    return res.json()["data"]["access_token"]


# ==============================================================================
# Endpoint Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_daily_log_endpoints_return_hari_ke(client: AsyncClient, setup_step9_testbed, db_session: AsyncSession):
    data = setup_step9_testbed
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # 1. Create Daily Log for Nov 20 (Day 1 since chick-in was Nov 20 WIB)
    post_res = await client.post(
        f"/api/v1/daily-logs?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
        json={"date": "2026-11-20", "pakan": 50.0, "minum": 100.0, "populasi": 5000},
    )
    assert post_res.status_code == 200
    res_json = post_res.json()["data"]
    assert res_json["hari_ke"] == 1
    log_id = res_json["id"]

    # 2. Update Daily Log
    put_res = await client.put(
        f"/api/v1/daily-logs/{log_id}?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
        json={"date": "2026-11-20", "pakan": 55.0},
    )
    assert put_res.status_code == 200
    assert put_res.json()["data"]["hari_ke"] == 1

    # 3. Create another log for Nov 23 (Day 4)
    await client.post(
        f"/api/v1/daily-logs?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
        json={"date": "2026-11-23", "pakan": 70.0, "minum": 120.0, "populasi": 4990},
    )

    # 4. List Daily Logs
    list_res = await client.get(
        f"/api/v1/daily-logs?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
    )
    assert list_res.status_code == 200
    items = list_res.json()["data"]["items"]
    assert len(items) == 2
    # Verify both have appropriate hari_ke
    date_to_hari = {it["date"]: it["hari_ke"] for it in items}
    assert date_to_hari["2026-11-20"] == 1
    assert date_to_hari["2026-11-23"] == 4

    # 5. Kandang B with no tanggal_mulai_siklus -> hari_ke must be None
    token_b = await get_token_for_user(client, data["pemilik_b"].username)
    headers_b = {"Authorization": f"Bearer {token_b}"}
    post_b_res = await client.post(
        f"/api/v1/daily-logs?kandang_id={data['kandang_b'].id}",
        headers=headers_b,
        json={"date": "2026-11-20", "pakan": 30.0},
    )
    assert post_b_res.status_code == 200
    assert post_b_res.json()["data"]["hari_ke"] is None


@pytest.mark.asyncio
async def test_daily_logs_csv_export(client: AsyncClient, setup_step9_testbed, db_session: AsyncSession):
    data = setup_step9_testbed
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # Add logs for Kandang A
    await client.post(
        f"/api/v1/daily-logs?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
        json={"date": "2026-11-20", "pakan": 50.0, "minum": 100.0, "populasi": 5000, "notes": "Hari pertama"},
    )
    await client.post(
        f"/api/v1/daily-logs?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
        json={"date": "2026-11-22", "pakan": 60.0, "minum": 110.0, "populasi": 4995, "notes": "Hari ketiga"},
    )

    # Export CSV
    res = await client.get(
        f"/api/v1/daily-logs/export/csv?kandang_id={data['kandang_a'].id}",
        headers=headers_a,
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    content = res.text
    assert content.startswith("\ufeff")  # UTF-8 BOM

    # Parse CSV content
    reader = csv.reader(io.StringIO(content.lstrip("\ufeff")))
    rows = list(reader)
    expected_header = [
        "Tanggal",
        "Hari Ke",
        "Pakan (kg)",
        "Minum (L)",
        "Populasi (ekor)",
        "Bobot Rata-rata (g)",
        "Kematian (ekor)",
        "Catatan",
    ]
    assert rows[0] == expected_header
    assert len(rows) == 3  # header + 2 rows

    row1 = rows[1]
    assert row1[0] == "2026-11-20"
    assert row1[1] == "1"
    assert row1[2] == "50.0"

    row2 = rows[2]
    assert row2[0] == "2026-11-22"
    assert row2[1] == "3"
    assert row2[2] == "60.0"


@pytest.mark.asyncio
async def test_sensor_data_csv_export_format_and_priorities(client: AsyncClient, setup_step9_testbed, db_session: AsyncSession):
    data = setup_step9_testbed
    kandang_a = data["kandang_a"]
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # Create 3 sensor readings with specific dates and predictions
    # Reading 1: Nov 20 03:30:00 UTC -> Nov 20 10:30:00 WIB
    # Has ML prediction = "Normal" AND DL prediction = "Abnormal" -> ML must be prioritized!
    s1 = SensorData(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        timestamp=datetime(2026, 11, 20, 3, 30, 0, tzinfo=timezone.utc),
        hari_ke=1,
        suhu=30.55,
        kelembaban=65.20,
        amoniak=12.10,
        pakan=45.0,
        minum=90.0,
        bobot=150.0,
        populasi=5000,
        death=2,
    )
    db_session.add(s1)

    p1_ml = Prediction(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        sensor_data_id=s1.id,
        type="classification",
        model_type="ml",
        prediction="Normal",
        created_at=datetime(2026, 11, 20, 3, 30, 5, tzinfo=timezone.utc),
    )
    p1_dl = Prediction(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        sensor_data_id=s1.id,
        type="classification",
        model_type="dl",
        prediction="Abnormal",
        created_at=datetime(2026, 11, 20, 3, 30, 10, tzinfo=timezone.utc),
    )
    db_session.add_all([p1_ml, p1_dl])

    # Reading 2: Only DL prediction = "Abnormal"
    s2 = SensorData(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        timestamp=datetime(2026, 11, 20, 4, 0, 0, tzinfo=timezone.utc),
        hari_ke=1,
        suhu=32.0,
        kelembaban=70.0,
        amoniak=15.0,
        death=0,
    )
    db_session.add(s2)

    p2_dl = Prediction(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        sensor_data_id=s2.id,
        type="classification",
        model_type="dl",
        prediction="Abnormal",
        created_at=datetime(2026, 11, 20, 4, 0, 5, tzinfo=timezone.utc),
    )
    db_session.add(p2_dl)

    # Reading 3: No prediction at all -> Class should be empty ""
    s3 = SensorData(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        timestamp=datetime(2026, 11, 20, 5, 0, 0, tzinfo=timezone.utc),
        hari_ke=1,
        suhu=29.0,
        kelembaban=60.0,
        amoniak=10.0,
        death=0,
    )
    db_session.add(s3)
    await db_session.commit()

    # Export Sensor CSV
    res = await client.get(
        f"/api/v1/sensor-data/export/csv?kandang_id={kandang_a.id}",
        headers=headers_a,
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    content = res.text
    assert content.startswith("\ufeff")

    reader = csv.reader(io.StringIO(content.lstrip("\ufeff")))
    rows = list(reader)

    # Target Header verification: exactly 13 columns in order
    expected_header = [
        "Tanggal",
        "Jam",
        "Hari Ke",
        "Suhu",
        "Kelembaban",
        "Amoniak",
        "Pakan",
        "Minum",
        "Bobot",
        "Populasi",
        "Kematian",
        "Luas Kandang",
        "Class",
    ]
    assert rows[0] == expected_header
    assert len(rows) == 4  # Header + 3 data rows

    # Check Row 1 (s1)
    # 03:30:00 UTC = 10:30:00 WIB
    r1 = rows[1]
    assert r1[0] == "2026-11-20"
    assert r1[1] == "10:30:00"
    assert r1[2] == "1"
    assert r1[3] == "30.55"
    assert r1[4] == "65.20"
    assert r1[5] == "12.10"
    assert r1[6] == "45.0"
    assert r1[7] == "90.0"
    assert r1[8] == "150.0"
    assert r1[9] == "5000"
    assert r1[10] == "2"
    assert r1[11] == "120.5"  # Luas Kandang from kandang.luas
    assert r1[12] == "Normal"  # ML prioritized over DL

    # Check Row 2 (s2) - Only DL Abnormal
    # 04:00:00 UTC = 11:00:00 WIB
    r2 = rows[2]
    assert r2[0] == "2026-11-20"
    assert r2[1] == "11:00:00"
    assert r2[11] == "120.5"
    assert r2[12] == "Abnormal"

    # Check Row 3 (s3) - No prediction -> Class is empty ""
    # 05:00:00 UTC = 12:00:00 WIB
    r3 = rows[3]
    assert r3[0] == "2026-11-20"
    assert r3[1] == "12:00:00"
    assert r3[12] == ""


@pytest.mark.asyncio
async def test_bulk_sensor_export_2000_plus_rows(client: AsyncClient, setup_step9_testbed, db_session: AsyncSession):
    """
    Test 2,000+ rows export to verify chunked query (500 items per chunk) works seamlessly without parameter limit errors.
    """
    data = setup_step9_testbed
    kandang_a = data["kandang_a"]
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    base_time = datetime(2026, 11, 20, 0, 0, 0, tzinfo=timezone.utc)
    sensor_batch = []
    pred_batch = []

    # Insert 2050 records
    total_records = 2050
    for i in range(total_records):
        s_id = uuid.uuid4()
        sensor_batch.append(
            SensorData(
                id=s_id,
                kandang_id=kandang_a.id,
                timestamp=base_time + timedelta(minutes=i),
                hari_ke=1 + (i // 1440),
                suhu=30.0 + (i % 5) * 0.1,
                kelembaban=60.0,
                amoniak=10.0,
                death=0,
            )
        )
        # Add predictions to every 5th item
        if i % 5 == 0:
            pred_batch.append(
                Prediction(
                    id=uuid.uuid4(),
                    kandang_id=kandang_a.id,
                    sensor_data_id=s_id,
                    type="classification",
                    model_type="ml",
                    prediction="Normal" if i % 10 == 0 else "Abnormal",
                )
            )

    db_session.add_all(sensor_batch)
    db_session.add_all(pred_batch)
    await db_session.commit()

    res = await client.get(
        f"/api/v1/sensor-data/export/csv?kandang_id={kandang_a.id}",
        headers=headers_a,
    )
    assert res.status_code == 200
    reader = csv.reader(io.StringIO(res.text.lstrip("\ufeff")))
    rows = list(reader)
    # Header + 2050 rows
    assert len(rows) == total_records + 1
    assert rows[0][0] == "Tanggal"
    assert rows[0][12] == "Class"


@pytest.mark.asyncio
async def test_cross_tenant_csv_isolation(client: AsyncClient, setup_step9_testbed):
    """
    Ensure Pemilik A cannot export CSV for Kandang B (owned by Pemilik B).
    """
    data = setup_step9_testbed
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # Daily logs export cross-tenant
    res_daily = await client.get(
        f"/api/v1/daily-logs/export/csv?kandang_id={data['kandang_b'].id}",
        headers=headers_a,
    )
    assert res_daily.status_code in [403, 404]

    # Sensor data export cross-tenant
    res_sensor = await client.get(
        f"/api/v1/sensor-data/export/csv?kandang_id={data['kandang_b'].id}",
        headers=headers_a,
    )
    assert res_sensor.status_code in [403, 404]


@pytest.mark.asyncio
async def test_empty_export_returns_headers_without_error(client: AsyncClient, setup_step9_testbed):
    """
    Ensure exporting from an empty kandang returns 200 with headers only.
    """
    data = setup_step9_testbed
    token_b = await get_token_for_user(client, data["pemilik_b"].username)
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Empty daily logs
    res_daily = await client.get(
        f"/api/v1/daily-logs/export/csv?kandang_id={data['kandang_b'].id}",
        headers=headers_b,
    )
    assert res_daily.status_code == 200
    rows_daily = list(csv.reader(io.StringIO(res_daily.text.lstrip("\ufeff"))))
    assert len(rows_daily) == 1
    assert rows_daily[0][1] == "Hari Ke"

    # Empty sensor data
    res_sensor = await client.get(
        f"/api/v1/sensor-data/export/csv?kandang_id={data['kandang_b'].id}",
        headers=headers_b,
    )
    assert res_sensor.status_code == 200
    rows_sensor = list(csv.reader(io.StringIO(res_sensor.text.lstrip("\ufeff"))))
    assert len(rows_sensor) == 1
    assert rows_sensor[0][0] == "Tanggal"
    assert rows_sensor[0][1] == "Jam"
    assert rows_sensor[0][12] == "Class"


@pytest.mark.asyncio
async def test_sensor_csv_export_auto_lookup_daily_logs(client: AsyncClient, setup_step9_testbed, db_session: AsyncSession):
    """
    Verify sensor CSV export automatically enriches pakan, minum, bobot, populasi, kematian
    from DailyLog and DeathReport when omitted in the sensor record.
    """
    data = setup_step9_testbed
    kandang_a = data["kandang_a"]
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # Add daily log for 2026-11-21
    await client.post(
        f"/api/v1/daily-logs?kandang_id={kandang_a.id}",
        headers=headers_a,
        json={"date": "2026-11-21", "pakan": 75.0, "minum": 150.0, "populasi": 3000, "bobot": 180.0},
    )

    # Add death report for 2026-11-21 (timestamp in UTC corresponding to 2026-11-21 WIB)
    await client.post(
        f"/api/v1/death-reports?kandang_id={kandang_a.id}",
        headers=headers_a,
        json={"count": 5, "timestamp": "2026-11-21T03:00:00Z"},
    )

    # Add sensor reading on 2026-11-21 03:00 UTC (10:00 WIB) with NO operational data
    s = SensorData(
        id=uuid.uuid4(),
        kandang_id=kandang_a.id,
        timestamp=datetime(2026, 11, 21, 3, 0, 0, tzinfo=timezone.utc),
        hari_ke=2,
        suhu=29.5,
        kelembaban=60.0,
        amoniak=5.0,
        death=0,
        pakan=None,
        minum=None,
        bobot=None,
        populasi=None,
    )
    db_session.add(s)
    await db_session.commit()

    # Export sensor CSV
    res = await client.get(
        f"/api/v1/sensor-data/export/csv?kandang_id={kandang_a.id}&start_time=2026-11-21T00:00:00Z",
        headers=headers_a,
    )
    assert res.status_code == 200
    rows = list(csv.reader(io.StringIO(res.text.lstrip("\ufeff"))))
    assert len(rows) == 2  # header + 1 row for 2026-11-21
    r = rows[1]
    assert r[0] == "2026-11-21"
    assert r[6] == "75.0"   # Pakan auto-lookup from daily log
    assert r[7] == "150.0"  # Minum auto-lookup from daily log
    assert r[8] == "180.0"  # Bobot auto-lookup from daily log
    assert r[9] == "2995"   # Populasi auto-lookup (3000 - 5 = 2995)
    assert r[10] == "5"     # Kematian auto-lookup from death reports (5)


@pytest.mark.asyncio
async def test_create_sensor_data_future_timestamp_rejected(client: AsyncClient, setup_step9_testbed):
    """
    Verify manual sensor data submission rejects timestamps in the future (> now + 5 min).
    """
    data = setup_step9_testbed
    kandang_a = data["kandang_a"]
    token_a = await get_token_for_user(client, data["pemilik_a"].username)
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # 1 hour into the future
    future_time = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    res = await client.post(
        f"/api/v1/sensor-data?kandang_id={kandang_a.id}",
        headers=headers_a,
        json={
            "timestamp": future_time,
            "hari_ke": 1,
            "suhu": 28.0,
            "kelembaban": 65.0,
            "amoniak": 2.0,
        },
    )
    assert res.status_code == 400
    assert "tidak boleh melebihi waktu saat ini" in res.json().get("detail", "")


