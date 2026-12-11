from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from tg_drop_bot.services import dates
from tg_drop_bot.services.dates import deadline_example, format_admin_datetime, parse_admin_deadline


@pytest.mark.parametrize("now,expected", [
    (datetime(2026, 12, 11, 6, 12, tzinfo=UTC), "18.12.2026 09:12"),
    (datetime(2026, 12, 31, 22, 30, tzinfo=UTC), "08.01.2027 01:30"),
    (datetime(2028, 2, 25, 9, 5, tzinfo=UTC), "03.03.2028 12:05"),
])
def test_deadline_example_is_seven_days_from_local_today(monkeypatch, now, expected) -> None:
    monkeypatch.setattr(dates, "utc_now", lambda: now)
    assert deadline_example(ZoneInfo("Europe/Moscow")) == expected


def test_parse_admin_deadline_as_timezone_aware_utc() -> None:
    deadline = parse_admin_deadline("25.06.2026 18:30", ZoneInfo("Europe/Moscow"))
    assert deadline.tzinfo == UTC
    assert deadline.hour == 15
    assert deadline.minute == 30


def test_parse_admin_deadline_rejects_bad_value() -> None:
    with pytest.raises(ValueError):
        parse_admin_deadline("06/25/26 18:30", ZoneInfo("Europe/Moscow"))


def test_format_admin_datetime() -> None:
    deadline = parse_admin_deadline("25.06.2026 18:30", ZoneInfo("Europe/Moscow"))
    assert format_admin_datetime(deadline, ZoneInfo("Europe/Moscow")) == "25.06.2026 18:30"
