import os
from datetime import date, datetime, timezone
from unittest.mock import patch

import pytest

os.environ.setdefault("INFLUXDB_HOST", "http://localhost:8181")
os.environ.setdefault("INFLUXDB_TOKEN", "test-token")
os.environ.setdefault("INFLUXDB_DATABASE", "test-db")
os.environ.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

from src.readers.sleep import read_sleep  # noqa: E402
from src.schemas import SleepDataPoint  # noqa: E402
from src.writers.sleep import sleep_point  # noqa: E402


def row(start, end, **fields):
    return {
        "time": start,
        "sleep_end_ts": int(datetime.fromisoformat(end).timestamp()) if end else None,
        "total_sleep": 7.0,
        "core": 3.0,
        "deep": 1.0,
        "rem": 1.0,
        "awake": 0.5,
        **fields,
    }


def read(rows, start=date(2026, 1, 5), end=date(2026, 1, 11)):
    with patch("src.readers.sleep.query", return_value=rows) as query:
        nights, summary = read_sleep(None, start, end)
    return nights, summary, query.call_args


def test_wake_dates_period_boundaries_and_same_day_sessions():
    rows = [
        row(datetime(2026, 1, 4, 21), "2026-01-05T06:00:00+00:00"),
        row("2026-01-05T12:00:00Z", "2026-01-05T13:00:00+00:00"),
        row(
            datetime(2026, 1, 11, 22, tzinfo=timezone.utc), "2026-01-12T06:00:00+00:00"
        ),
        row(datetime(2026, 1, 3, 21), "2026-01-04T22:59:59+00:00"),
        row(datetime(2026, 1, 6), None),
        row(None, "2026-01-06T06:00:00+00:00"),
    ]
    nights, summary, call = read(rows)
    assert [
        (
            n.date,
            n.model_dump(mode="json")["sleep_start"],
            n.model_dump(mode="json")["sleep_end"],
        )
        for n in nights
    ] == [
        ("2026-01-05", "2026-01-04T22:00:00+01:00", "2026-01-05T07:00:00+01:00"),
        ("2026-01-05", "2026-01-05T13:00:00+01:00", "2026-01-05T14:00:00+01:00"),
    ]
    assert summary.avg_total_h == 7
    assert call.args[2] == {
        "end": "2026-01-11T23:00:00Z",
        "wake_start": int(
            datetime.fromisoformat("2026-01-04T23:00:00+00:00").timestamp()
        ),
        "wake_end": int(
            datetime.fromisoformat("2026-01-11T23:00:00+00:00").timestamp()
        ),
    }


@pytest.mark.parametrize(
    ("day", "start", "end", "expected", "lower", "upper"),
    [
        (
            date(2026, 3, 29),
            "2026-03-28T22:30:00+00:00",
            "2026-03-29T05:30:00+00:00",
            ("2026-03-28T23:30:00+01:00", "2026-03-29T07:30:00+02:00"),
            "2026-03-28T23:00:00+00:00",
            "2026-03-29T22:00:00+00:00",
        ),
        (
            date(2026, 10, 25),
            "2026-10-24T21:30:00+00:00",
            "2026-10-25T06:30:00+00:00",
            ("2026-10-24T23:30:00+02:00", "2026-10-25T07:30:00+01:00"),
            "2026-10-24T22:00:00+00:00",
            "2026-10-25T23:00:00+00:00",
        ),
    ],
)
def test_dst_boundaries(day, start, end, expected, lower, upper):
    nights, _, call = read([row(start, end)], day, day)
    serialized = nights[0].model_dump(mode="json")
    assert (serialized["sleep_start"], serialized["sleep_end"]) == expected
    assert call.args[2]["wake_start"] == int(datetime.fromisoformat(lower).timestamp())
    assert call.args[2]["wake_end"] == int(datetime.fromisoformat(upper).timestamp())


def test_efficiency_requires_valid_in_bed_and_includes_unclassified_sleep():
    rows = [
        row("2026-01-05T00:00:00Z", "2026-01-05T07:00:00+00:00", in_bed=8),
        row("2026-01-05T00:00:00Z", "2026-01-05T07:00:00+00:00"),
        row("2026-01-05T00:00:00Z", "2026-01-05T07:00:00+00:00", in_bed=6),
        row("2026-01-05T00:00:00Z", "2026-01-05T07:00:00+00:00", in_bed=0),
    ]
    nights, summary, _ = read(rows)
    assert [n.efficiency_pct for n in nights] == [87.5, None, None, None]
    assert summary.avg_efficiency_pct == 87.5


def test_writer_stores_in_bed():
    point = SleepDataPoint(
        source="watch",
        date="2026-01-05",
        sleepStart="2026-01-04T23:00:00+00:00",
        sleepEnd="2026-01-05T07:00:00+00:00",
        inBedStart="2026-01-04T22:30:00+00:00",
        inBedEnd="2026-01-05T07:00:00+00:00",
        totalSleep=7,
        core=3,
        deep=1,
        rem=1,
        awake=0.5,
        inBed=8.5,
        asleep=2,
    )
    assert "in_bed=8.5" in sleep_point("sleep_analysis", point).to_line_protocol()
