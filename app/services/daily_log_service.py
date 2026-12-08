import uuid
import zoneinfo
from datetime import datetime, date, timezone
from typing import Optional, List, Dict, Tuple

from sqlalchemy import select, func, desc, asc
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.daily_log import DailyLog
from app.models.death_report import DeathReport
from app.schemas.daily_log import DailyLogCreate

WIB_TZ = zoneinfo.ZoneInfo("Asia/Jakarta")


def calculate_hari_ke_daily_log(
    log_date: Optional[date],
    tanggal_mulai_siklus: Optional[datetime],
) -> Optional[int]:
    """
    Hitung nilai 'Hari ke-' pada daily log berdasarkan tanggal_mulai_siklus.
    Rumus: max(1, (log_date - siklus_date).days + 1)
    - Konversi tanggal_mulai_siklus (UTC) ke Asia/Jakarta SEBELUM .date().
    - Timestamp tanpa tzinfo dianggap UTC.
    - Jika tanggal_mulai_siklus kosong -> return None.
    """
    if tanggal_mulai_siklus is None or log_date is None:
        return None

    if tanggal_mulai_siklus.tzinfo is None:
        siklus_utc = tanggal_mulai_siklus.replace(tzinfo=timezone.utc)
    else:
        siklus_utc = tanggal_mulai_siklus.astimezone(timezone.utc)

    siklus_date = siklus_utc.astimezone(WIB_TZ).date()
    delta_days = (log_date - siklus_date).days
    return max(1, delta_days + 1)


class DailyLogService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_or_update(
        self,
        data: DailyLogCreate,
        kandang_id: uuid.UUID,
        recorded_by: Optional[uuid.UUID] = None,
    ) -> DailyLog:
        log_date = data.date or date.today()

        existing = await self.get_by_date(kandang_id, log_date)
        if existing:
            update_data = data.model_dump(exclude_unset=True, exclude={"date"})
            for field, value in update_data.items():
                if value is not None:
                    setattr(existing, field, value)
            existing.recorded_by = recorded_by
            await self.db.commit()
            await self.db.refresh(existing)
            return existing

        log = DailyLog(
            kandang_id=kandang_id,
            date=log_date,
            pakan=data.pakan,
            minum=data.minum,
            populasi=data.populasi,
            bobot=data.bobot,
            notes=data.notes,
            recorded_by=recorded_by,
        )
        self.db.add(log)
        await self.db.commit()
        await self.db.refresh(log)
        return log

    async def get_by_date(self, kandang_id: uuid.UUID, log_date: date) -> Optional[DailyLog]:
        result = await self.db.execute(
            select(DailyLog).where(
                DailyLog.kandang_id == kandang_id,
                DailyLog.date == log_date,
            )
        )
        return result.scalar_one_or_none()

    async def get_today(self, kandang_id: uuid.UUID) -> Optional[DailyLog]:
        return await self.get_by_date(kandang_id, date.today())

    async def get_by_id(self, log_id: uuid.UUID, kandang_id: uuid.UUID) -> Optional[DailyLog]:
        result = await self.db.execute(
            select(DailyLog).where(DailyLog.id == log_id, DailyLog.kandang_id == kandang_id)
        )
        return result.scalar_one_or_none()

    async def update(self, log_id: uuid.UUID, kandang_id: uuid.UUID, data: "DailyLogCreate") -> Optional[DailyLog]:
        log = await self.get_by_id(log_id, kandang_id)
        if not log:
            return None
        update_fields = data.model_dump(exclude_unset=True)
        for field, value in update_fields.items():
            setattr(log, field, value)
        await self.db.commit()
        await self.db.refresh(log)
        return log

    async def delete(self, log_id: uuid.UUID, kandang_id: uuid.UUID) -> bool:
        log = await self.get_by_id(log_id, kandang_id)
        if not log:
            return False
        await self.db.delete(log)
        await self.db.commit()
        return True

    async def get_list(
        self,
        kandang_id: uuid.UUID,
        page: int = 1,
        per_page: int = 30,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> tuple[List[DailyLog], int]:
        filters = [DailyLog.kandang_id == kandang_id]
        if start_date:
            filters.append(DailyLog.date >= start_date)
        if end_date:
            filters.append(DailyLog.date <= end_date)

        count_result = await self.db.execute(
            select(func.count(DailyLog.id)).where(*filters)
        )
        total = count_result.scalar() or 0

        result = await self.db.execute(
            select(DailyLog)
            .where(*filters)
            .order_by(desc(DailyLog.date))
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
        return list(result.scalars().all()), total

    async def get_all_for_export(
        self,
        kandang_id: uuid.UUID,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> Tuple[List[DailyLog], Dict[date, int]]:
        filters = [DailyLog.kandang_id == kandang_id]
        if start_date:
            filters.append(DailyLog.date >= start_date)
        if end_date:
            filters.append(DailyLog.date <= end_date)

        result = await self.db.execute(
            select(DailyLog)
            .where(*filters)
            .order_by(asc(DailyLog.date))
        )
        logs = list(result.scalars().all())

        death_filters = [DeathReport.kandang_id == kandang_id]
        if start_date:
            death_filters.append(func.date(DeathReport.timestamp) >= start_date)
        if end_date:
            death_filters.append(func.date(DeathReport.timestamp) <= end_date)

        death_result = await self.db.execute(
            select(
                func.date(DeathReport.timestamp).label("death_date"),
                func.sum(DeathReport.count).label("total_deaths"),
            )
            .where(*death_filters)
            .group_by(func.date(DeathReport.timestamp))
        )
        death_map: Dict[date, int] = {}
        for row in death_result.all():
            d_date = row.death_date
            if isinstance(d_date, str):
                d_date = datetime.strptime(d_date, "%Y-%m-%d").date()
            death_map[d_date] = int(row.total_deaths or 0)

        return logs, death_map
