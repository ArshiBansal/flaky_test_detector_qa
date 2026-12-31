"""JUnit XML parsing for pytest execution results."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List

from .models import TestResult


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_junit(xml_path: Path) -> List[TestResult]:
    """Parse pytest's JUnit XML output into normalized per-test observations."""
    root = ET.parse(str(xml_path)).getroot()
    results: List[TestResult] = []
    results_by_id: dict[str, TestResult] = {}
    for element in root.iter():
        if _local_name(element.tag) != "testcase":
            continue
        classname = element.attrib.get("classname", "")
        name = element.attrib.get("name", "<unnamed>")
        test_id = "{}::{}".format(classname, name) if classname else name
        children = {_local_name(child.tag): child for child in element}
        failure = children.get("failure")
        if failure is None:
            failure = children.get("error")
        skipped = children.get("skipped")
        if failure is not None:
            outcome = "failed"
            message = failure.attrib.get("message", "").strip()
            traceback = (failure.text or "").strip()
            if traceback and traceback not in message:
                message = "{}\n{}".format(message, traceback) if message else traceback
        elif skipped is not None:
            outcome = "skipped"
            message = skipped.attrib.get("message", "") or (skipped.text or "")
        else:
            outcome = "passed"
            message = ""
        properties = children.get("properties")
        node_id = ""
        if properties is not None:
            node_id = next(
                (
                    prop.attrib.get("value", "")
                    for prop in properties
                    if _local_name(prop.tag) == "property"
                    and prop.attrib.get("name") == "flaky_test_node_id"
                ),
                "",
            )
        try:
            parsed_duration = float(element.attrib.get("time", "0"))
            duration = (
                max(0.0, parsed_duration) if math.isfinite(parsed_duration) else 0.0
            )
        except ValueError:
            duration = 0.0
        result = TestResult(
            test_id, classname, name, outcome, duration, message.strip(), node_id
        )
        existing = results_by_id.get(test_id)
        if existing is None:
            results_by_id[test_id] = result
        else:
            outcome_priority = {"skipped": 0, "passed": 1, "failed": 2}
            if outcome_priority[result.outcome] > outcome_priority[existing.outcome]:
                results_by_id[test_id] = TestResult(
                    test_id,
                    existing.classname,
                    existing.name,
                    result.outcome,
                    existing.duration + result.duration,
                    result.message,
                    result.node_id,
                )
            else:
                results_by_id[test_id] = TestResult(
                    test_id,
                    existing.classname,
                    existing.name,
                    existing.outcome,
                    existing.duration + result.duration,
                    existing.message,
                    existing.node_id,
                )
    results = list(results_by_id.values())
    return results
