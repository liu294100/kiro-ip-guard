from __future__ import annotations

import unittest
from datetime import datetime

from ip_guard.core import GuardConfig
from ip_guard.geoip_db import GeoUpdateSchedule
from ip_guard.settings import config_from_form


def ts(*parts: int) -> float:
    return datetime(*parts).timestamp()


class GeoUpdateScheduleTests(unittest.TestCase):
    def test_default_is_every_two_days(self) -> None:
        config = GuardConfig().normalized()
        self.assertEqual("interval", config.geoip_update_mode)
        self.assertEqual(48, config.geoip_update_interval_hours)
        schedule = config.geoip_update_schedule()
        now = ts(2026, 12, 21, 12, 0)
        self.assertFalse(schedule.is_due(now - 47 * 3600, now))
        self.assertTrue(schedule.is_due(now - 48 * 3600, now))
        self.assertTrue(schedule.is_due(None, now))

    def test_weekly_due_after_scheduled_moment(self) -> None:
        # Friday 04:00. 2026-12-25 is a Friday.
        schedule = GeoUpdateSchedule(mode="weekly", weekday=5, time="04:00")
        file_time = ts(2026, 12, 24, 10, 0)  # Thursday
        self.assertFalse(schedule.is_due(file_time, ts(2026, 12, 25, 3, 59)))
        self.assertTrue(schedule.is_due(file_time, ts(2026, 12, 25, 4, 0)))
        # Updated after Friday 04:00: not due again until next Friday.
        self.assertFalse(schedule.is_due(ts(2026, 12, 25, 4, 1), ts(2026, 12, 31, 23, 0)))
        self.assertEqual(
            datetime(2027, 1, 1, 4, 0),
            schedule.next_due(datetime(2026, 12, 25, 9, 0)),
        )

    def test_missed_weekly_run_happens_on_next_check(self) -> None:
        schedule = GeoUpdateSchedule(mode="weekly", weekday=1, time="09:30")
        # Computer was off on Monday; file is from last week.
        self.assertTrue(schedule.is_due(ts(2026, 12, 10, 12, 0), ts(2026, 12, 23, 8, 0)))

    def test_monthly_nth_weekday(self) -> None:
        # 2nd Wednesday of January 2027 is the 13th.
        schedule = GeoUpdateSchedule(mode="monthly", week_of_month=2, weekday=3, time="03:15")
        self.assertEqual(datetime(2027, 1, 13, 3, 15), schedule.next_due(datetime(2026, 12, 21, 12, 0)))
        self.assertEqual(datetime(2026, 12, 9, 3, 15), schedule.last_due(datetime(2026, 12, 21, 12, 0)))

    def test_monthly_last_weekday(self) -> None:
        # Last Sunday of December 2026 is the 27th.
        schedule = GeoUpdateSchedule(mode="monthly", week_of_month=5, weekday=7, time="22:00")
        self.assertEqual(datetime(2026, 12, 27, 22, 0), schedule.next_due(datetime(2026, 12, 21, 12, 0)))
        self.assertTrue(schedule.is_due(ts(2026, 12, 1), ts(2026, 12, 27, 22, 0)))

    def test_invalid_values_are_rejected(self) -> None:
        for kwargs in (
            {"mode": "daily"},
            {"interval_hours": 0},
            {"weekday": 8},
            {"week_of_month": 6},
            {"time": "25:00"},
            {"time": "4pm"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    GeoUpdateSchedule(**kwargs)

    def test_settings_form_accepts_labels(self) -> None:
        from test_settings import valid_form  # type: ignore[import-not-found]

        values = valid_form()
        values.update(
            geoip_update_mode="monthly",
            geoip_update_interval_hours="48",
            geoip_update_time="4:5",
            geoip_update_weekday="周五",
            geoip_update_week_of_month="最后一个",
        )
        config = config_from_form(values)
        self.assertEqual("monthly", config.geoip_update_mode)
        self.assertEqual(5, config.geoip_update_weekday)
        self.assertEqual(5, config.geoip_update_week_of_month)
        self.assertEqual("04:05", config.geoip_update_time)


if __name__ == "__main__":
    unittest.main()
