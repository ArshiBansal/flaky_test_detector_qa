"""Pytest hooks for deterministic, seed-specific test ordering and random behavior."""

import hashlib
import importlib.metadata
import json
import os
import platform
import random
import sys
from pathlib import Path


def _seed() -> int:
    try:
        return int(os.environ.get("FLAKY_TEST_SEED", "0"))
    except ValueError:
        return 0


def pytest_collection_modifyitems(session, config, items):
    random.Random(_seed()).shuffle(items)


def pytest_collection_finish(session):
    for item in session.items:
        selectors = item.nodeid.split("::")[1:]
        node_id = str(Path(item.path).resolve())
        if selectors:
            node_id += "::" + "::".join(selectors)
        item.user_properties.append(("flaky_test_node_id", node_id))


def _dependency_versions():
    versions = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata.get("Name")
        if name:
            versions.append("{}=={}".format(name, distribution.version))
    return sorted(set(versions), key=str.casefold)


def pytest_configure(config):
    metadata_path = os.environ.get("FLAKY_TEST_METADATA_FILE")
    if not metadata_path:
        return

    def package_version(name):
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            return "not installed"

    numpy_version = package_version("numpy")
    dependency_manifest = os.environ.get("FLAKY_TEST_DEPENDENCY_MANIFEST")
    if dependency_manifest is None:
        dependency_manifest = json.dumps(
            _dependency_versions(), ensure_ascii=False, separators=(",", ":")
        )
    else:
        try:
            packages = json.loads(dependency_manifest)
        except json.JSONDecodeError as error:
            raise ValueError("Invalid cached dependency manifest JSON") from error
        if not isinstance(packages, list) or not all(
            isinstance(package, str) for package in packages
        ):
            raise ValueError("Invalid cached dependency manifest structure")
    metadata = {
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "pytest_version": package_version("pytest"),
        "numpy_version": numpy_version,
        "seeded_libraries": "random" + (
            ", numpy.random" if numpy_version != "not installed" else ""
        ),
        "dependency_manifest_json": dependency_manifest,
        "dependency_fingerprint": hashlib.sha256(
            dependency_manifest.encode("utf-8")
        ).hexdigest(),
    }
    with open(metadata_path, "w", encoding="utf-8") as metadata_file:
        json.dump(metadata, metadata_file, sort_keys=True)


def pytest_runtest_setup(item):
    seed_text = "{}:{}".format(_seed(), item.nodeid).encode("utf-8")
    test_seed = int.from_bytes(hashlib.sha256(seed_text).digest()[:8], "big")
    random.seed(test_seed)
    try:
        import numpy
    except ImportError:
        return
    numpy.random.seed(test_seed % (2**32))
