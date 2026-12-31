import json
import sqlite3
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.db.connection import get_connection
from app.db.migrations import initialize_database
from app.models.contracts import (
    DemWeatherSnapshotContract,
    DispatchAuditLogContract,
    ForestSectorContract,
    PatrolMissionContract,
    TelemetryEventContract,
)


def make_connection(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}")
    connection = get_connection(settings)
    initialize_database(connection)
    return connection


def test_database_initializes_six_tables_and_indexes(tmp_path) -> None:
    with make_connection(tmp_path) as connection:
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
    assert names == {
        "forest_sectors",
        "dem_weather_snapshots",
        "patrol_missions",
        "telemetry_events",
        "fire_incidents",
        "dispatch_audit_logs",
        "system_settings",
        "patrol_route_presets",
        "imagery_files",
        "risk_layer_versions",
        "agent_call_logs",
    }
    assert "idx_audit_incident_signed" in indexes


def test_database_initialization_migrates_patrol_mode_without_inference() -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("""
        CREATE TABLE patrol_missions (
            id TEXT PRIMARY KEY, sector_id TEXT NOT NULL, snapshot_id TEXT, mode TEXT,
            uav_count INTEGER NOT NULL, relay_json TEXT, routes_3d_json TEXT,
            metrics_json TEXT, status TEXT, created_at TEXT
        )
    """)
    connection.execute(
        "INSERT INTO patrol_missions (id, sector_id, mode, uav_count) VALUES (?, ?, ?, ?)",
        ("legacy-mission", "legacy-sector", "risk_weighted_multi", 1),
    )

    initialize_database(connection)

    row = connection.execute("SELECT mode, mission_mode, planner FROM patrol_missions WHERE id = ?", ("legacy-mission",)).fetchone()
    assert tuple(row) == ("risk_weighted_multi", None, None)
    connection.close()


def test_database_initialization_migrates_snapshot_source_mode_without_data_loss() -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("""
        CREATE TABLE forest_sectors (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, bbox_json TEXT NOT NULL,
            dem_source TEXT NOT NULL, osm_roads_json TEXT, water_points_json TEXT, captured_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE dem_weather_snapshots (
            id TEXT PRIMARY KEY,
            sector_id TEXT NOT NULL REFERENCES forest_sectors(id) ON DELETE RESTRICT,
            source_mode TEXT NOT NULL CHECK (source_mode IN ('snapshot', 'online')),
            dem_grid_json TEXT NOT NULL,
            firms_hotspots_json TEXT,
            weather_json TEXT NOT NULL,
            fwi_level INTEGER CHECK (fwi_level BETWEEN 1 AND 5),
            source_metadata_json TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            checksum TEXT NOT NULL
        )
    """)
    connection.execute("INSERT INTO forest_sectors VALUES (?, ?, ?, ?, ?, ?, ?)", ("s1", "样区", "{}", "source", None, None, "captured"))
    connection.execute(
        "INSERT INTO dem_weather_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("snap1", "s1", "online", "{\"dem\":1}", "[]", "{\"weather\":2}", 3, "{\"sources\":{\"weather\":{\"source_mode\":\"online\"}},\"custom\":\"kept\"}", "fetched", "checksum"),
    )

    initialize_database(connection)

    columns = {row[1] for row in connection.execute("PRAGMA table_info(dem_weather_snapshots)")}
    assert "source_mode" not in columns
    row = connection.execute("SELECT * FROM dem_weather_snapshots WHERE id = 'snap1'").fetchone()
    metadata = json.loads(row["source_metadata_json"])
    assert metadata["custom"] == "kept"
    assert metadata["sources"]["weather"]["source_mode"] == "online"
    assert metadata["sources"]["legacy_snapshot"]["source_mode"] == "online"
    assert metadata["sources"]["legacy_snapshot"]["status"] == "migrated_snapshot_level_mode"
    assert (row["dem_grid_json"], row["firms_hotspots_json"], row["weather_json"], row["fwi_level"], row["fetched_at"], row["checksum"]) == (
        "{\"dem\":1}", "[]", "{\"weather\":2}", 3, "fetched", "checksum"
    )
    initialize_database(connection)
    assert connection.execute("SELECT COUNT(*) FROM dem_weather_snapshots").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0] == 11
    connection.close()


def test_database_initialization_migrates_nullable_guard_audit_incident_id() -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    initialize_database(connection)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.executescript("""
        DROP TRIGGER prevent_dispatch_audit_update;
        DROP TRIGGER prevent_dispatch_audit_delete;
        ALTER TABLE dispatch_audit_logs RENAME TO dispatch_audit_logs_current;
        CREATE TABLE dispatch_audit_logs (
            id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES fire_incidents(id),
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            guard_events_json TEXT,
            payload_json TEXT NOT NULL,
            canonical_version TEXT NOT NULL,
            previous_digest TEXT,
            sha256_digest TEXT NOT NULL,
            signed_at TEXT NOT NULL
        );
        DROP TABLE dispatch_audit_logs_current;
    """)
    connection.execute("PRAGMA foreign_keys = ON")

    initialize_database(connection)

    incident_column = next(row for row in connection.execute("PRAGMA table_info(dispatch_audit_logs)") if row[1] == "incident_id")
    assert incident_column[3] == 0
    connection.execute(
        "INSERT INTO dispatch_audit_logs VALUES (?, NULL, ?, ?, ?, ?, ?, NULL, ?, ?)",
        ("guard-1", "agent_guard", "GUARD_BLOCKED", "[]", "{}", "json-sort-compact-utf8-v1", "a" * 64, "2026-01-01T00:00:00Z"),
    )
    assert connection.execute("SELECT incident_id FROM dispatch_audit_logs WHERE id = 'guard-1'").fetchone()[0] is None
    connection.close()


def test_foreign_keys_are_enabled_and_restrict_parent_delete(tmp_path) -> None:
    with make_connection(tmp_path) as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        connection.execute(
            "INSERT INTO forest_sectors VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s1", "样区", "{}", "snapshot", None, None, "2026-01-01T00:00:00Z"),
        )
        connection.execute(
            "INSERT INTO dem_weather_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("snap1", "s1", "{}", None, "{}", 3, "{}", "2026-01-01T00:00:00Z", "abc"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM forest_sectors WHERE id = 's1'")


def test_check_constraints_reject_invalid_values(tmp_path) -> None:
    with make_connection(tmp_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO dem_weather_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("snap1", "missing", "{}", None, "{}", 6, "{}", "2026-01-01T00:00:00Z", "abc"),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO patrol_missions (id, sector_id, uav_count) VALUES (?, ?, ?)",
                ("m1", "missing", 0),
            )


def test_pydantic_contracts_validate_units_coordinates_and_utc() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    sector = ForestSectorContract(
        id="s1",
        name="样区",
        bbox={"west": 102, "south": 27, "east": 103, "north": 28},
        dem_source="teaching_example",
        captured_at=now,
    )
    assert sector.bbox.west == 102
    snapshot = DemWeatherSnapshotContract(
        id="snap1",
        sector_id="s1",
        dem_grid={"rows": 10, "cols": 10},
        weather={"mode": "historical"},
        source_metadata={"sources": {"weather": {"source_mode": "snapshot"}}, "teaching_example": True},
        fetched_at=now,
        checksum="abc",
    )
    telemetry = TelemetryEventContract(
        id="event1",
        mission_id="m1",
        uav_id="uav1",
        sequence=0,
        xyz=[102.0, 27.0, 100.0],
        battery_wh=600,
        event_type="telemetry",
        ts=now,
    )
    assert snapshot.source_metadata["sources"]["weather"]["source_mode"] == "snapshot"
    assert telemetry.xyz == [102.0, 27.0, 100.0]


def test_pydantic_contracts_reject_invalid_values() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValidationError):
        ForestSectorContract(
            id="s1",
            name="样区",
            bbox={"west": 181, "south": 27, "east": 182, "north": 28},
            dem_source="example",
            captured_at=now,
        )
    with pytest.raises(ValidationError):
        PatrolMissionContract(id="m1", sector_id="s1", uav_count=0)
    with pytest.raises(ValidationError):
        TelemetryEventContract(
            id="event1", mission_id="m1", uav_id="uav1", sequence=-1,
            xyz=[102, 27, 100], event_type="telemetry", ts=now,
        )
    with pytest.raises(ValidationError):
        DemWeatherSnapshotContract(
            id="snap1", sector_id="s1", dem_grid={},
            weather={}, source_metadata={}, fetched_at=datetime(2026, 1, 1), checksum="abc",
        )


def test_audit_contract_and_repository_are_append_only(tmp_path) -> None:
    with make_connection(tmp_path) as connection:
        connection.execute(
            "INSERT INTO forest_sectors VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("s1", "样区", "{}", "snapshot", None, None, "2026-01-01T00:00:00Z"),
        )
        connection.execute(
            "INSERT INTO fire_incidents (id, sector_id) VALUES (?, ?)", ("i1", "s1")
        )
        audit = DispatchAuditLogContract(
            id="a1", incident_id="i1", actor="演示署名", action="created",
            payload={"state": "PENDING_APPROVAL"}, canonical_version="v1",
            sha256_digest="a" * 64, signed_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        from app.db.repository import AuditRepository

        AuditRepository().append(connection, audit)
        assert connection.execute("SELECT COUNT(*) FROM dispatch_audit_logs").fetchone()[0] == 1
        assert not hasattr(AuditRepository, "update")
        assert not hasattr(AuditRepository, "delete")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE dispatch_audit_logs SET actor = 'tampered' WHERE id = 'a1'")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM dispatch_audit_logs WHERE id = 'a1'")
