import pytest

from app.core.errors import ApiError
from app.forest_health import (
    CLASSIFICATION_NOTICE,
    prioritize_anomalies,
    validate_manual_anomaly,
)


def anomaly(severity="medium", uncertainty=0.25, longitude=102.1, **overrides):
    values = {
        "location": [longitude, 27.1],
        "severity": severity,
        "uncertainty": uncertainty,
        "evidence": ["冠层疑似变色"],
        "notes": "现场观察",
    }
    values.update(overrides)
    return values


def test_priority_is_rule_based_and_deterministic_regardless_of_input_order():
    candidates = [
        anomaly("low", longitude=102.4),
        anomaly("high", uncertainty=0.6, longitude=102.3),
        anomaly("critical", uncertainty=0.7, longitude=102.2),
        anomaly("high", uncertainty=0.1, longitude=102.1),
    ]

    first = prioritize_anomalies(candidates)
    second = prioritize_anomalies(list(reversed(candidates)))

    assert [item["priority"] for item in first] == ["P1", "P2", "P2", "P4"]
    assert first == second
    assert [item["uncertainty"] for item in first[1:3]] == [0.1, 0.6]


def test_manual_input_is_normalized_and_starts_pending_human_review():
    result = validate_manual_anomaly(
        [102.1, 27.1], "high", 0.4, [" 冠层疑似变色 "], "  林缘位置  "
    )

    assert result["location"] == [102.1, 27.1]
    assert result["evidence"] == ["冠层疑似变色"]
    assert result["notes"] == "林缘位置"
    assert result["priority"] == "P2"
    assert result["annotation_status"] == "pending_review"
    assert result["classification_notice"] == CLASSIFICATION_NOTICE
    assert "疑似" in result["classification_notice"]
    assert "自动识别" in result["classification_notice"]


@pytest.mark.parametrize(
    "changes,field",
    [
        ({"location": [180.01, 0]}, "location"),
        ({"location": [0, -90.01]}, "location"),
        ({"location": [float("nan"), 0]}, "location"),
        ({"severity": "unknown"}, "severity"),
        ({"uncertainty": -0.01}, "uncertainty"),
        ({"uncertainty": 1.01}, "uncertainty"),
        ({"uncertainty": float("inf")}, "uncertainty"),
        ({"evidence": [""]}, "evidence"),
        ({"evidence": "not-a-list"}, "evidence"),
        ({"evidence": [], "notes": " "}, "evidence"),
        ({"notes": "x" * 2001}, "notes"),
    ],
)
def test_invalid_manual_input_is_rejected(changes, field):
    candidate = anomaly(**changes)
    with pytest.raises(ApiError) as error:
        validate_manual_anomaly(
            candidate["location"],
            candidate["severity"],
            candidate["uncertainty"],
            candidate["evidence"],
            candidate["notes"],
        )
    assert error.value.status_code == 422
    assert error.value.details["field"] == field


def test_no_automated_diagnosis_is_claimed():
    output = prioritize_anomalies([anomaly()])[0]

    assert output["assessment_type"] == "suspected_anomaly_manual_review"
    assert "疑似异常" in output["classification_notice"]
    assert "未进行自动识别或诊断" in output["classification_notice"]
