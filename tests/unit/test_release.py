from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.verify_release import verify_probe


def test_external_receipt_integrity():
    report = json.loads(Path("spec/course-check.json").read_text(encoding="utf-8-sig"))
    assert 0 <= verify_probe(report) < 30
    for key, value in [("group", "other"), ("source", "脚本自检"), ("method", "OPTIONS"),
                       ("status", 200), ("code", "INVALID"), ("request_body", None),
                       ("time", "2026-12-18T12:07:23+08:00")]:
        wrong = deepcopy(report)
        wrong["records"][-1][key] = value
        with pytest.raises(ValueError):
            verify_probe(wrong)
    report["result"] = []
    with pytest.raises(ValueError):
        verify_probe(report)
