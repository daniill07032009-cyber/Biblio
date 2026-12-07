import datetime
import unittest

from server import dnd_session_elapsed_seconds


class DndSessionDurationTests(unittest.TestCase):
    def test_exactly_three_hours(self):
        started = datetime.datetime(2026, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
        now = datetime.datetime(2026, 1, 1, 15, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(dnd_session_elapsed_seconds(started.isoformat(), now), 10800)

    def test_session_under_three_hours(self):
        started = datetime.datetime(2026, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
        now = datetime.datetime(2026, 1, 1, 14, 59, tzinfo=datetime.timezone.utc)
        self.assertEqual(dnd_session_elapsed_seconds(started.isoformat(), now), 10740)

    def test_naive_timestamp_is_treated_as_utc(self):
        started = "2026-01-01T12:00:00"
        now = datetime.datetime(2026, 1, 1, 15, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(dnd_session_elapsed_seconds(started, now), 10800)

    def test_invalid_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            dnd_session_elapsed_seconds("not-a-timestamp")


if __name__ == "__main__":
    unittest.main()
