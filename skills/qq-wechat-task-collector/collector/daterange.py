from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from .util import parse_date, tzinfo

MAX_RANGE_DAYS = 3660


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date
    label: str = "custom"

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError("结束日期不能早于开始日期")
        if (self.end - self.start).days + 1 > MAX_RANGE_DAYS:
            raise ValueError(f"日期范围不能超过 {MAX_RANGE_DAYS} 天")

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def start_dt(self, tz_name: str = "Asia/Shanghai") -> datetime:
        return datetime.combine(self.start, time.min, tzinfo=tzinfo(tz_name))

    def end_exclusive_dt(self, tz_name: str = "Asia/Shanghai") -> datetime:
        return datetime.combine(self.end + timedelta(days=1), time.min, tzinfo=tzinfo(tz_name))

    def unix_bounds(self, tz_name: str = "Asia/Shanghai") -> tuple[int, int]:
        return int(self.start_dt(tz_name).timestamp()), int(self.end_exclusive_dt(tz_name).timestamp())

    def contains_iso(self, value: str, tz_name: str = "Asia/Shanghai") -> bool:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=tzinfo(tz_name))
        return self.start_dt(tz_name) <= stamp < self.end_exclusive_dt(tz_name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "days": self.days,
            "inclusive_end": True,
            "label": self.label,
        }


def _month_start(value: date) -> date:
    return value.replace(day=1)


def resolve_date_range(
    *,
    from_value: Any = None,
    to_value: Any = None,
    range_name: str | None = None,
    days: int | None = None,
    today: date | None = None,
) -> DateRange:
    current = today or date.today()
    start = parse_date(from_value) if from_value else None
    end = parse_date(to_value) if to_value else None
    if from_value and not start:
        raise ValueError("--from 必须是 YYYY-MM-DD")
    if to_value and not end:
        raise ValueError("--to 必须是 YYYY-MM-DD")
    if start or end:
        if start and not end:
            end = current
        elif end and not start:
            start = end - timedelta(days=29)
        return DateRange(start, end, "custom")

    if days is not None:
        if days < 1 or days > MAX_RANGE_DAYS:
            raise ValueError(f"--days 必须在 1..{MAX_RANGE_DAYS}")
        return DateRange(current - timedelta(days=days - 1), current, f"last{days}d")

    name = (range_name or "last30d").strip().casefold()
    if name in ("last7d", "7d"):
        return DateRange(current - timedelta(days=6), current, "last7d")
    if name in ("last30d", "30d", "default"):
        return DateRange(current - timedelta(days=29), current, "last30d")
    if name in ("today", "day"):
        return DateRange(current, current, "today")
    if name in ("this-week", "week"):
        return DateRange(current - timedelta(days=current.weekday()), current, "this-week")
    if name in ("this-month", "month"):
        return DateRange(_month_start(current), current, "this-month")
    if name in ("last-month", "previous-month"):
        end = _month_start(current) - timedelta(days=1)
        return DateRange(_month_start(end), end, "last-month")
    import re

    match = re.fullmatch(r"last(\d{1,4})d", name)
    if match:
        count = int(match.group(1))
        if 1 <= count <= MAX_RANGE_DAYS:
            return DateRange(current - timedelta(days=count - 1), current, f"last{count}d")
    raise ValueError("未知日期范围；支持 today、last7d、last30d、this-week、this-month、last-month、lastNd")
