"""Isolated teaching cases. This module never issues a dispatch token."""

from app.fire_assessment import triage_dual_band


def comparison():
    rows = []
    for name, temp, smoke, registered, truth in [
        ("初起明火", 185, 0.91, None, True),
        ("夏季裸岩", 19, 0.04, None, False),
        ("高温反光面", 92, 0.06, None, False),
        ("报备烧除", 108, 0.84, "DEMO-BURN", False),
        ("待复拍", 52, 0.42, None, None),
    ]:
        verdict = triage_dual_band(temp, smoke, (0, 0), 0, 0, 0, registered)["verdict"]
        rows.append(dict(name=name, temp=temp, smoke=smoke, label=truth, thermal=temp >= 80, dual=verdict))

    def stats(key):
        def alert(row):
            return row[key] is True if key == "thermal" else row[key] == "CONFIRMED_WILDFIRE"

        return dict(
            false_alarms=sum(r["label"] is False and alert(r) for r in rows),
            misses=sum(r["label"] is True and not alert(r) for r in rows),
            negatives=sum(r["label"] is False for r in rows),
            positives=sum(r["label"] is True for r in rows),
            review=sum(r[key] in ("RECHECK_NEEDED", "REGISTERED_BURN_MATCH") for r in rows),
        )

    return dict(samples=rows, thermal=stats("thermal"), dual=stats("dual"), teaching_only=True)


# Used by the reproducible offline benchmark and the interactive comparison alike.
ABLATION_GROUPS = (
    ("uniform_single", 1, False),
    ("uniform_single", 2, False),
    ("risk_weighted_multi", 1, False),
    ("risk_weighted_multi", 2, False),
    ("risk_weighted_multi", 2, True),
)
