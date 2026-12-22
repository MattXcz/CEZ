#!/usr/bin/env python3
"""Offline testy parsování PND portálového JSON fallbacku."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
CEZ_DIR = ROOT / "custom_components" / "cez"
if str(CEZ_DIR) not in sys.path:
    sys.path.insert(0, str(CEZ_DIR))

from pnd_processing import (  # noqa: E402
    aggregate_to_hourly,
    parse_pnd_portal_number,
    parse_pnd_portal_timestamp,
    portal_profile_to_mepas_entries,
    process_pnd_response,
)


def test_number() -> None:
    assert parse_pnd_portal_number("6 419,457") == 6419.457
    assert parse_pnd_portal_number("0,602") == 0.602
    assert parse_pnd_portal_number(" ") is None


def test_timestamp_and_aggregation() -> None:
    tz = ZoneInfo("Europe/Prague")
    end_of_day = parse_pnd_portal_timestamp("28.10.2026 24:00", tz)
    assert end_of_day.astimezone(timezone.utc).isoformat() == "2026-10-28T23:00:00+00:00"
    fixture_path = Path(__file__).parent / "fixtures" / "pnd_profile.json"
    response = json.loads(fixture_path.read_text(encoding="utf-8"))
    entries = portal_profile_to_mepas_entries(response, tz)
    assert len(entries) == 5
    assert float(entries[0]["value"]) == 0.602

    fetch_start = datetime(2026, 10, 27, tzinfo=timezone.utc)
    now = datetime(2026, 10, 30, tzinfo=timezone.utc)
    hourly, trimmed = process_pnd_response(entries, "kW", 15, fetch_start, now)
    assert trimmed == 0
    assert hourly


def test_missing_and_incomplete_hour() -> None:
    tz = ZoneInfo("Europe/Prague")
    now = datetime(2026, 10, 28, 10, tzinfo=tz).astimezone(timezone.utc)
    points = [
        (datetime(2026, 10, 28, 8, 0, tzinfo=tz).astimezone(timezone.utc), 0.25),
        (datetime(2026, 10, 28, 8, 15, tzinfo=tz).astimezone(timezone.utc), 0.25),
    ]
    hourly = aggregate_to_hourly(points, 15, now)
    assert not hourly


def test_dst_fallback_uses_europe_prague() -> None:
    tz = ZoneInfo("Europe/Prague")
    spring = parse_pnd_portal_timestamp("29.03.2026 03:00", tz)
    autumn = parse_pnd_portal_timestamp("25.10.2026 24:00", tz)
    assert spring.astimezone(tz).utcoffset() == timedelta(hours=2)
    assert autumn.astimezone(tz).utcoffset() == timedelta(hours=1)


def test_autumn_repeated_local_times_have_distinct_utc_times() -> None:
    tz = ZoneInfo("Europe/Prague")
    response = {
        "hasData": True,
        "columns": [
            {"id": "1000", "name": "Čas"},
            {"id": "2001", "name": "+A [kW]"},
        ],
        "values": [
            {"1000": {"v": "25.10.2026 02:00"}, "2001": {"v": "1,000", "s": 32}},
            {"1000": {"v": "25.10.2026 02:15"}, "2001": {"v": "1,100", "s": 32}},
            {"1000": {"v": "25.10.2026 02:30"}, "2001": {"v": "1,200", "s": 32}},
            {"1000": {"v": "25.10.2026 02:45"}, "2001": {"v": "1,300", "s": 32}},
            {"1000": {"v": "25.10.2026 02:00"}, "2001": {"v": "1,400", "s": 32}},
            {"1000": {"v": "25.10.2026 02:15"}, "2001": {"v": "1,500", "s": 32}},
            {"1000": {"v": "25.10.2026 02:30"}, "2001": {"v": "1,600", "s": 32}},
            {"1000": {"v": "25.10.2026 02:45"}, "2001": {"v": "1,700", "s": 32}},
        ],
    }

    entries = portal_profile_to_mepas_entries(response, tz)
    times = [entry["time"] for entry in entries]
    assert len(times) == 8
    assert len(set(times)) == 8
    assert times[0] == "2026-10-25T00:00:00.000Z"
    assert times[4] == "2026-10-25T01:00:00.000Z"


def test_two_autumn_clock_changes_reset_fold_disambiguation() -> None:
    tz = ZoneInfo("Europe/Prague")
    response = {
        "hasData": True,
        "columns": [
            {"id": "1000", "name": "Čas"},
            {"id": "2001", "name": "+A [kW]"},
        ],
        "values": [
            {"1000": {"v": "26.10.2025 02:45"}, "2001": {"v": "1,000", "s": 32}},
            {"1000": {"v": "26.10.2025 02:00"}, "2001": {"v": "1,100", "s": 32}},
            {"1000": {"v": "26.10.2025 03:00"}, "2001": {"v": "1,200", "s": 32}},
            {"1000": {"v": "27.10.2025 02:45"}, "2001": {"v": "1,300", "s": 32}},
            {"1000": {"v": "25.10.2026 02:45"}, "2001": {"v": "2,000", "s": 32}},
            {"1000": {"v": "25.10.2026 02:00"}, "2001": {"v": "2,100", "s": 32}},
            {"1000": {"v": "25.10.2026 02:15"}, "2001": {"v": "2,200", "s": 32}},
        ],
    }

    entries = portal_profile_to_mepas_entries(response, tz)
    times = [entry["time"] for entry in entries]
    assert len(times) == len(set(times))
    assert "2025-10-26T00:45:00.000Z" in times
    assert "2025-10-26T01:00:00.000Z" in times
    assert "2026-10-25T00:45:00.000Z" in times
    assert "2026-10-25T01:00:00.000Z" in times


if __name__ == "__main__":
    test_number()
    test_timestamp_and_aggregation()
    test_missing_and_incomplete_hour()
    test_dst_fallback_uses_europe_prague()
    test_autumn_repeated_local_times_have_distinct_utc_times()
    test_two_autumn_clock_changes_reset_fold_disambiguation()
    print("PND portal fallback offline tests OK")
