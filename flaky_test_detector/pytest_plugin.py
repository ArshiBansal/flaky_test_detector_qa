"""Pytest hooks for deterministic, seed-specific test ordering and random behavior."""

import hashlib
import os
import random


def _seed() -> int:
    try:
        return int(os.environ.get("FLAKY_TEST_SEED", "0"))
    except ValueError:
        return 0


def pytest_collection_modifyitems(session, config, items):
    random.Random(_seed()).shuffle(items)


def pytest_runtest_setup(item):
    seed_text = "{}:{}".format(_seed(), item.nodeid).encode("utf-8")
    test_seed = int.from_bytes(hashlib.sha256(seed_text).digest()[:8], "big")
    random.seed(test_seed)
