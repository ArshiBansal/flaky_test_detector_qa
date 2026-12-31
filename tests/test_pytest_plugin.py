import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from flaky_test_detector.pytest_plugin import (
    pytest_configure,
    pytest_runtest_setup,
)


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

    def test_records_sorted_dependency_manifest_and_fingerprint(self):
        distributions = [
            types.SimpleNamespace(metadata={"Name": "zeta"}, version="3.0"),
            types.SimpleNamespace(metadata={"Name": "alpha"}, version="1.2"),
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            metadata_path = Path(temporary_directory) / "environment.json"
            with patch.dict(
                os.environ, {"FLAKY_TEST_METADATA_FILE": str(metadata_path)}
            ), patch(
                "flaky_test_detector.pytest_plugin.importlib.metadata.distributions",
                return_value=distributions,
            ), patch(
                "flaky_test_detector.pytest_plugin.importlib.metadata.version",
                return_value="9.0",
            ):
                pytest_configure(None)

            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

        manifest = json.dumps(
            ["alpha==1.2", "zeta==3.0"], ensure_ascii=False, separators=(",", ":")
        )
        self.assertEqual(metadata["dependency_manifest_json"], manifest)
        self.assertEqual(
            metadata["dependency_fingerprint"],
            hashlib.sha256(manifest.encode("utf-8")).hexdigest(),
        )

    def test_uses_cached_manifest_without_scanning_distributions(self):
        manifest = '["pytest==9.1.1"]'
        with tempfile.TemporaryDirectory() as temporary_directory:
            metadata_path = Path(temporary_directory) / "environment.json"
            with patch.dict(
                os.environ,
                {
                    "FLAKY_TEST_METADATA_FILE": str(metadata_path),
                    "FLAKY_TEST_DEPENDENCY_MANIFEST": manifest,
                },
            ), patch(
                "flaky_test_detector.pytest_plugin.importlib.metadata.distributions",
                side_effect=AssertionError("distribution scan should be cached"),
            ), patch(
                "flaky_test_detector.pytest_plugin.importlib.metadata.version",
                return_value="9.0",
            ):
                pytest_configure(None)

            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

        self.assertEqual(metadata["dependency_manifest_json"], manifest)
        self.assertEqual(
            metadata["dependency_fingerprint"],
            hashlib.sha256(manifest.encode("utf-8")).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
