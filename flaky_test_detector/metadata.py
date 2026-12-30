"""Validation helpers for persisted and reported environment metadata."""

from __future__ import annotations


def validate_environment_metadata(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError(
            "expected a JSON object with string keys and string values"
        )

    metadata: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise ValueError(
                "expected a JSON object with string keys and string values"
            )
        metadata[key] = item
    return metadata
