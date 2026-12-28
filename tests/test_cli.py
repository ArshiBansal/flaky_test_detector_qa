import argparse
import sqlite3
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from flaky_test_detector.cli import _positive_float, main


class PositiveFloatTests(unittest.TestCase):
    def test_accepts_positive_finite_values(self):
        self.assertEqual(_positive_float("0.5"), 0.5)

    def test_rejects_non_finite_and_non_positive_values(self):
        for value in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    _positive_float(value)


class CliErrorHandlingTests(unittest.TestCase):
    def test_sqlite_errors_use_flaky_error_response(self):
        stderr = StringIO()
        with patch(
            "flaky_test_detector.cli.run_detection",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with redirect_stderr(stderr):
                result = main(["run", "tests"])

        self.assertEqual(result, 2)
        self.assertEqual(stderr.getvalue(), "flaky: database is locked\n")


if __name__ == "__main__":
    unittest.main()
