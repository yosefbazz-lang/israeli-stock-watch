"""SIDE-STOCKS-FETCH-002: תקציב זמן וניסיונות חוזרים במשיכת ספר פקודות.

שעון מדומה ובקשות מדומות בלבד: בלי רשת, בלי נתונים אמיתיים, בלי התראות.
"""
import sys, pathlib, unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "checker"))
import checker

FULL = {"last": 10.0, "bids": [(9.9, 5)], "asks": [(10.1, 5)]}
PARTIAL = {"last": None, "bids": [(9.9, 5)], "asks": []}
URL = "https://example.invalid/quote/{id}"


class _Resp:
    def __init__(self, text):
        self.text = text

    def read(self):
        return self.text.encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FetchBudget(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.calls = []
        patches = [
            mock.patch.object(checker.time, "monotonic", lambda: self.now),
            mock.patch.object(checker.time, "sleep", self._sleep),
            mock.patch.object(checker.urllib.request, "urlopen", self._urlopen),
            mock.patch.object(checker, "parse_bizportal",
                              lambda html: dict(FULL) if html == "FULL" else dict(PARTIAL)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.behavior = lambda url, timeout: "FULL"

    def _sleep(self, sec):
        self.now += sec

    def _urlopen(self, req, timeout=20):
        self.calls.append((req.full_url, timeout))
        return _Resp(self.behavior(req.full_url, timeout))

    def _hang(self, url, timeout):
        self.now += timeout
        raise TimeoutError("timed out")

    def test_fail_four_times_then_ok(self):
        def beh(url, timeout):
            self.now += 1
            if len(self.calls) <= 4:
                raise OSError("refused")
            return "FULL"
        self.behavior = beh
        book = checker.fetch_book("1", URL)
        self.assertEqual(book["last"], 10.0)
        self.assertEqual(len(self.calls), 5)

    def test_always_fail_raises_after_all_rounds(self):
        def beh(url, timeout):
            self.now += 1
            raise OSError("refused")
        self.behavior = beh
        with self.assertRaises(OSError):
            checker.fetch_book("1", URL)
        self.assertEqual(len(self.calls), 9)  # 3 כתובות בלי כפילות × 3 סבבים
        self.assertEqual(len({u for u, _ in self.calls}), 3)

    def test_hang_stops_within_budget(self):
        self.behavior = self._hang
        with self.assertRaises(TimeoutError):
            checker.fetch_book("1", URL)
        self.assertLessEqual(self.now, checker.FETCH_BUDGET_SEC)
        for _, t in self.calls:
            self.assertGreater(t, 0)

    def test_partial_book_keeps_searching_backups(self):
        def beh(url, timeout):
            self.now += 1
            return "FULL" if "allorigins" in url or "codetabs" in url else "PARTIAL"
        self.behavior = beh
        book = checker.fetch_book("1", URL)
        self.assertEqual(book["last"], 10.0)
        self.assertEqual(len(self.calls), 2)

    def test_partial_only_is_not_success(self):
        def beh(url, timeout):
            self.now += 1
            return "PARTIAL"
        self.behavior = beh
        with self.assertRaises(RuntimeError):
            checker.fetch_book("1", URL)

    def test_fetch_one_single_budget(self):
        """main() משתמש ב-fetch_one: קריאה אחת ל-fetch_book, התקציב הוא התקרה."""
        self.behavior = self._hang
        seen = []
        real = checker.fetch_book

        def counting(*a, **k):
            seen.append(1)
            return real(*a, **k)
        with mock.patch.object(checker, "fetch_book", counting):
            sid, book, exc = checker.fetch_one({"id": 1}, URL)
        self.assertEqual((sid, book), ("1", None))
        self.assertIsInstance(exc, TimeoutError)
        self.assertEqual(len(seen), 1)
        self.assertLessEqual(self.now, checker.FETCH_BUDGET_SEC)

    def test_main_uses_fetch_one(self):
        src = pathlib.Path(checker.__file__).read_text(encoding="utf-8")
        self.assertIn("return fetch_one(stock,", src)


if __name__ == "__main__":
    unittest.main()
