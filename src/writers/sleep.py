from datetime import datetime, timezone

from influxdb_client_3 import Point

from src.schemas import SleepDataPoint


def sleep_point(name: str, point: SleepDataPoint) -> Point:
    # Treat offset-free export timestamps as UTC, independent of host timezone.
    def parse_sleep_ts(value: str) -> datetime:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    sleep_start = parse_sleep_ts(point.sleepStart)
    sleep_end = parse_sleep_ts(point.sleepEnd)
    duration_hours = (sleep_end - sleep_start).total_seconds() / 3600
    return (
        Point(name)
        .field("duration_hours", round(duration_hours, 4))
        .field("sleep_end_ts", int(sleep_end.timestamp()))
        .field("total_sleep", point.totalSleep)
        .field("in_bed", point.inBed)
        .field("core", point.core)
        .field("deep", point.deep)
        .field("rem", point.rem)
        .field("awake", point.awake)
        .field("asleep", point.asleep)
        .time(sleep_start)
    )
