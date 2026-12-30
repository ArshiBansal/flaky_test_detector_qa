import hashlib
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

from flaky_test_detector.pytest_plugin import pytest_runtest_setup


class PytestPluginTests(unittest.TestCase):
    def test_seeds_numpy_random_for_each_test_when_numpy_is_available(self):
        numpy_random = types.SimpleNamespace(seed=Mock())
        numpy = types.SimpleNamespace(random=numpy_random)
        item = types.SimpleNamespace(nodeid="suite/test_example.py::test_case")
        seed_text = "23:{}".format(item.nodeid).encode("utf-8")
        expected_seed = int.from_bytes(hashlib.sha256(seed_text).digest()[:8], "big")

        with patch.dict(os.environ, {"FLAKY_TEST_SEED": "23"}), patch.dict(
            sys.modules, {"numpy": numpy}
        ), patch("flaky_test_detector.pytest_plugin.random.seed") as random_seed:
            pytest_runtest_setup(item)

        random_seed.assert_called_once_with(expected_seed)
        numpy_random.seed.assert_called_once_with(expected_seed % (2**32))


if __name__ == "__main__":
    unittest.main()
