from datetime import datetime, timezone

import pytest

from app.scheduler import (
    SOURCE_CATALOG_SEEDS,
    next_scheduled_at,
    retry_delay_seconds,
)


def test_daily_and_weekly_schedules_advance_from_the_previous_run():
    current = datetime(2026, 12, 21, 8, 30, tzinfo=timezone.utc)
    assert next_scheduled_at(current, "daily") == datetime(
        2026, 12, 22, 8, 30, tzinfo=timezone.utc
    )
    assert next_scheduled_at(current, "weekly") == datetime(
        2026, 12, 28, 8, 30, tzinfo=timezone.utc
    )


def test_monthly_schedule_clamps_to_last_day_and_handles_leap_year():
    january_31 = datetime(2027, 1, 31, 9, 0, tzinfo=timezone.utc)
    february_28 = datetime(2027, 2, 28, 9, 0, tzinfo=timezone.utc)
    leap_january_31 = datetime(2028, 1, 31, 9, 0, tzinfo=timezone.utc)
    assert next_scheduled_at(january_31, "monthly") == february_28
    assert next_scheduled_at(leap_january_31, "monthly") == datetime(
        2028, 2, 29, 9, 0, tzinfo=timezone.utc
    )


def test_manual_sources_are_not_automatically_scheduled():
    current = datetime(2026, 12, 21, tzinfo=timezone.utc)
    assert next_scheduled_at(current, "manual") is None
    with pytest.raises(ValueError, match="Unsupported"):
        next_scheduled_at(current, "quarterly")


def test_retry_backoff_is_exponential_and_capped():
    assert retry_delay_seconds(1) == 60
    assert retry_delay_seconds(2) == 120
    assert retry_delay_seconds(3) == 240
    assert retry_delay_seconds(20) == 3600


def test_source_catalog_keeps_unverified_sources_disabled():
    assert {item["code"] for item in SOURCE_CATALOG_SEEDS} == {
        "companies_house_search",
        "companies_house_bulk_snapshot",
        "gleif_lei_search",
    }
    assert all(item["schedule_kind"] in {"manual", "daily", "weekly", "monthly"} for item in SOURCE_CATALOG_SEEDS)
    assert next(
        item for item in SOURCE_CATALOG_SEEDS
        if item["code"] == "companies_house_bulk_snapshot"
    )["schedule_kind"] == "monthly"
