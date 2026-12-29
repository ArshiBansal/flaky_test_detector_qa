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
            message = failure.attrib.get("message", "") or (failure.text or "")
        elif skipped is not None:
            outcome = "skipped"
            message = skipped.attrib.get("message", "") or (skipped.text or "")
        else:
            outcome = "passed"
            message = ""
        try:
            parsed_duration = float(element.attrib.get("time", "0"))
            duration = (
                max(0.0, parsed_duration) if math.isfinite(parsed_duration) else 0.0
            )
        except ValueError:
            duration = 0.0
        results.append(TestResult(test_id, classname, name, outcome, duration, message.strip()))
    return results
