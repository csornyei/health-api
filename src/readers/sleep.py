from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from statistics import mean

from influxdb_client_3 import InfluxDBClient3

from src.readers.common import query
from src.summary_schemas import SleepNight, SleepSummary


REPORTING_TZ = ZoneInfo("Europe/Budapest")


def read_sleep(
    client: InfluxDBClient3,
    period_start: date,
    period_end: date,
) -> tuple[list[SleepNight], SleepSummary]:
    # Influx time is the session start, while sleep_end_ts is Unix seconds.
    # There is no maximum session duration, so a lower time bound would silently
    # discard long sessions. The upper bound can still prune future partitions.
    start = datetime.combine(period_start, time.min, REPORTING_TZ).astimezone(
        timezone.utc
    )
    end = datetime.combine(
        period_end + timedelta(days=1), time.min, REPORTING_TZ
    ).astimezone(timezone.utc)
    rows = query(
        client,
        """
        SELECT *
        FROM "sleep_analysis"
        WHERE time < $end AND sleep_end_ts >= $wake_start
          AND sleep_end_ts < $wake_end
        ORDER BY time
        """,
        {
            "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "wake_start": int(start.timestamp()),
            "wake_end": int(end.timestamp()),
        },
    )

    nights: list[SleepNight] = []
    for row in rows:
        start_ts = row.get("time")
        end_ts_raw = row.get("sleep_end_ts")
        # A session without both endpoints cannot be assigned a wake-up date.
        if start_ts is None or end_ts_raw is None:
            continue
        if not isinstance(start_ts, datetime):
            start_ts = datetime.fromisoformat(str(start_ts))
        # Arrow can return naive timestamps; InfluxDB stores time in UTC.
        if start_ts.tzinfo is None:
            start_ts = start_ts.replace(tzinfo=timezone.utc)
        start_ts = start_ts.astimezone(REPORTING_TZ)
        end_dt = datetime.fromtimestamp(int(end_ts_raw), tz=timezone.utc).astimezone(
            REPORTING_TZ
        )
        if (
            not period_start <= end_dt.date() <= period_end
            or end_dt.timestamp() < start_ts.timestamp()
        ):
            continue

        total = float(row.get("total_sleep") or 0)
        deep = float(row.get("deep") or 0)
        rem = float(row.get("rem") or 0)
        core = float(row.get("core") or 0)
        awake = float(row.get("awake") or 0)
        # In-bed time is a separate HealthKit sample, not the sum of stages.
        # Historical points lack it; invalid or missing values have no efficiency.
        in_bed = row.get("in_bed")
        total_raw = row.get("total_sleep")
        efficiency = None
        if in_bed is not None and total_raw is not None:
            in_bed = float(in_bed)
            if in_bed > 0 and 0 <= total <= in_bed:
                efficiency = round(total / in_bed * 100, 1)

        nights.append(
            SleepNight(
                date=end_dt.date().isoformat(),
                total_h=round(total, 2),
                deep_h=round(deep, 2),
                rem_h=round(rem, 2),
                core_h=round(core, 2),
                awake_h=round(awake, 2),
                efficiency_pct=efficiency,
                sleep_start=start_ts.strftime("%H:%M"),
                sleep_end=end_dt.strftime("%H:%M"),
            )
        )

    def _safe_avg(vals: list[float | None]) -> float | None:
        populated = [v for v in vals if v is not None]
        return round(mean(populated), 2) if populated else None

    summary = SleepSummary(
        avg_total_h=_safe_avg([n.total_h for n in nights]),
        avg_deep_h=_safe_avg([n.deep_h for n in nights]),
        avg_rem_h=_safe_avg([n.rem_h for n in nights]),
        avg_efficiency_pct=_safe_avg([n.efficiency_pct for n in nights]),
    )
    return nights, summary
