"""מבחנים לא-מקוונים ל-SIDE-STOCKS-FETCH-002 (16 השורות הייחודיות של PR6).

מיועד ל-PR האימוץ על main: deadline כולל 60 שניות + קבלת ספר ביזפורטל
כש-last חסר אך יש bids/asks. בלי רשת: כל המשיכות והשעון מוחלפים במוקים.
הרצה מתיקיית המאגר: python3 -m unittest discover -s tests -p 'test_side_stocks_fetch_002.py'
"""
import importlib.util
import inspect
import pathlib
import time
import unittest
from unittest import mock

_CANDIDATES = [
    pathlib.Path("checker/checker.py"),
    pathlib.Path(__file__).resolve().parents[1] / "checker" / "checker.py",
]
_PATH = next((p for p in _CANDIDATES if p.exists()), _CANDIDATES[0])
_spec = importlib.util.spec_from_file_location("checker_under_test", _PATH)
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)


class FakeTime:
    """שעון מדומה שמוחלף בשם time בתוך checker בלבד, לא במודול time העולמי."""

    def __init__(self, now=1000.0):
        self.now = now
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def time(self):
        return self.now


def _resp(html="<html></html>"):
    m = mock.MagicMock()
    m.__enter__.return_value.read.return_value = html.encode("utf-8")
    return m


class DeadlineTests(unittest.TestCase):
    def test_default_total_deadline_is_60(self):
        sig = inspect.signature(checker.fetch_book)
        self.assertEqual(sig.parameters["total_deadline"].default, 60)

    def test_globes_receives_deadline_start_plus_60(self):
        clock = FakeTime(1000.0)
        book = {"last": 1.0, "bids": [(1.0, 1)], "asks": []}
        with mock.patch.object(checker, "time", clock), \
             mock.patch.object(checker, "fetch_globes", return_value=book) as fg:
            self.assertEqual(checker.fetch_book("123"), book)
        self.assertEqual(fg.call_args.kwargs["deadline"], 1060.0)

    def test_deadline_exceeded_before_backup_raises_without_network(self):
        clock = FakeTime(1000.0)

        def slow_globes(sec_id, timeout=12, deadline=None):
            clock.now = 1061.0  # עבר הדדליין הכולל
            raise RuntimeError("globes down")

        with mock.patch.object(checker, "time", clock), \
             mock.patch.object(checker, "fetch_globes", side_effect=slow_globes), \
             mock.patch.object(checker.urllib.request, "urlopen") as urlopen:
            with self.assertRaises(TimeoutError):
                checker.fetch_book("123")
        urlopen.assert_not_called()

    def test_backup_route_timeout_capped_by_remaining_deadline(self):
        clock = FakeTime(1000.0)

        def slow_globes(sec_id, timeout=12, deadline=None):
            clock.now = 1057.0  # נשארו 3 שניות מהדדליין
            raise RuntimeError("globes down")

        book = {"last": 2.0, "bids": [], "asks": []}
        with mock.patch.object(checker, "time", clock), \
             mock.patch.object(checker, "fetch_globes", side_effect=slow_globes), \
             mock.patch.object(checker, "parse_bizportal", return_value=book), \
             mock.patch.object(checker.urllib.request, "urlopen",
                               return_value=_resp()) as urlopen:
            self.assertEqual(checker.fetch_book("123"), book)
        # המסלול הראשון מוגבל ל-6 שניות אך נחתך ל-3 הנותרות
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 3.0)

    def test_globes_deadline_exceeded_before_network(self):
        clock = FakeTime(1000.0)
        with mock.patch.object(checker, "time", clock), \
             mock.patch.object(checker, "_read") as read:
            with self.assertRaises(TimeoutError):
                checker.fetch_globes("123", deadline=999.0)
        read.assert_not_called()

    def test_globes_timeout_and_wait_capped_by_remaining_deadline(self):
        clock = FakeTime(1058.0)  # נשארו 2 שניות
        seen = []

        def fake_read(opener, req, timeout):
            seen.append(timeout)
            raise RuntimeError("globes down")

        with mock.patch.object(checker, "time", clock), \
             mock.patch.object(checker, "_GLOBES_OPENER", object()), \
             mock.patch.object(checker, "_read", side_effect=fake_read):
            with self.assertRaises(RuntimeError):
                checker.fetch_globes("123", deadline=1060.0)
        self.assertEqual(seen, [2.0, 2.0, 2.0])
        # ההמתנה 0.8/1.6/2.4 נחתכת לזמן הנותר (2.0 בשנייה השלישית)
        self.assertEqual(clock.sleeps, [0.8, 1.6, 2.0])

    def test_time_patch_is_scoped_to_checker_module(self):
        clock = FakeTime(1000.0)
        real_monotonic = time.monotonic
        with mock.patch.object(checker, "time", clock):
            self.assertIs(checker.time, clock)
            self.assertIs(time.monotonic, real_monotonic)
        self.assertIs(checker.time, time)


class BizportalBookTests(unittest.TestCase):
    def _fetch_with_book(self, book):
        clock = FakeTime(1000.0)
        with mock.patch.object(checker, "time", clock), \
             mock.patch.object(checker, "fetch_globes",
                               side_effect=RuntimeError("globes down")), \
             mock.patch.object(checker, "parse_bizportal", return_value=book), \
             mock.patch.object(checker.urllib.request, "urlopen",
                               return_value=_resp()):
            return checker.fetch_book("123")

    def test_last_missing_with_bids_accepted(self):
        book = {"last": None, "bids": [(10.0, 5)], "asks": []}
        self.assertEqual(self._fetch_with_book(book), book)

    def test_last_missing_with_asks_accepted(self):
        book = {"last": None, "bids": [], "asks": [(11.0, 5)]}
        self.assertEqual(self._fetch_with_book(book), book)

    def test_last_missing_without_bids_asks_rejected(self):
        book = {"last": None, "bids": [], "asks": []}
        with self.assertRaises(Exception):
            self._fetch_with_book(book)

    def test_last_present_still_accepted(self):
        book = {"last": 10.5, "bids": [], "asks": []}
        self.assertEqual(self._fetch_with_book(book), book)


if __name__ == "__main__":
    unittest.main()
