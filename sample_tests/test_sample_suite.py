"""Small demonstration suite: one stable test and one seed-sensitive test."""

import os


def test_stable_example():
    assert 2 + 2 == 4


def test_seed_sensitive_example():
    seed = int(os.environ["FLAKY_TEST_SEED"])
    assert seed % 2 == 1, "This example intentionally fails on even run seeds."
