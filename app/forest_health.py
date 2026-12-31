from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from app.core.errors import ApiError

ALGORITHM_VERSION = "0.1.0-forest-health-rules"
SEVERITY_PRIORITY = {"critical": "P1", "high": "P2", "medium": "P3", "low": "P4"}
_PRIORITY_ORDER = {priority: index for index, priority in enumerate(("P1", "P2", "P3", "P4"))}
CLASSIFICATION_NOTICE = "疑似异常，仅供人工核验；未进行自动识别或诊断。"


def _validation_error(field: str, message: str) -> ApiError:
    return ApiError("VALIDATION_ERROR", message, {"field": field}, 422)


def _finite_number(value: float, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise _validation_error(field, f"{field} 必须是有限数值") from error
    if not math.isfinite(number):
        raise _validation_error(field, f"{field} 必须是有限数值")
    return number


def validate_manual_anomaly(
    location: Sequence[float],
    severity: str,
    uncertainty: float,
    evidence: Sequence[str],
    notes: str = "",
) -> dict[str, Any]:
    """Validate and normalize a manually entered suspected forest-health anomaly."""
    if isinstance(location, (str, bytes)) or not isinstance(location, Sequence) or len(location) != 2:
        raise _validation_error("location", "location 必须是 [longitude, latitude] WGS84 坐标")
    longitude = _finite_number(location[0], "location")
    latitude = _finite_number(location[1], "location")
    if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
        raise _validation_error("location", "location 超出 WGS84 坐标范围")

    if not isinstance(severity, str) or severity not in SEVERITY_PRIORITY:
        raise _validation_error("severity", "severity 必须是 low、medium、high 或 critical")

    uncertainty_value = _finite_number(uncertainty, "uncertainty")
    if not 0 <= uncertainty_value <= 1:
        raise _validation_error("uncertainty", "uncertainty 必须在 0 到 1 之间")

    if isinstance(evidence, (str, bytes)) or not isinstance(evidence, Sequence):
        raise _validation_error("evidence", "evidence 必须是字符串列表")
    normalized_evidence = []
    for item in evidence:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > 500:
            raise _validation_error("evidence", "每条 evidence 必须是 1 到 500 个字符的非空文本")
        normalized_evidence.append(item.strip())
    if len(normalized_evidence) > 20:
        raise _validation_error("evidence", "evidence 最多允许 20 条")

    if not isinstance(notes, str) or len(notes) > 2000:
        raise _validation_error("notes", "notes 必须是字符串且不超过 2000 个字符")
    normalized_notes = notes.strip()
    if not normalized_evidence and not normalized_notes:
        raise _validation_error("evidence", "至少提供一条 evidence 或 notes 作为人工核验依据")

    return {
        "location": [longitude, latitude],
        "severity": severity,
        "uncertainty": uncertainty_value,
        "evidence": normalized_evidence,
        "notes": normalized_notes,
        "priority": SEVERITY_PRIORITY[severity],
        "annotation_status": "pending_review",
        "assessment_type": "suspected_anomaly_manual_review",
        "classification_notice": CLASSIFICATION_NOTICE,
        "algorithm_version": ALGORITHM_VERSION,
    }


def prioritize_anomalies(anomalies: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return validated manual anomaly records in a stable, rule-based priority order."""
    records = [
        validate_manual_anomaly(
            anomaly["location"],
            anomaly["severity"],
            anomaly["uncertainty"],
            anomaly["evidence"],
            anomaly.get("notes", ""),
        )
        for anomaly in anomalies
    ]
    return sorted(
        records,
        key=lambda item: (
            _PRIORITY_ORDER[item["priority"]],
            item["uncertainty"],
            -len(item["evidence"]),
            item["location"][0],
            item["location"][1],
            item["notes"],
            tuple(item["evidence"]),
        ),
    )
