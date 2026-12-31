import json
import sqlite3

SCHEMA_SQL = """

CREATE TABLE IF NOT EXISTS agent_call_logs (
    id TEXT PRIMARY KEY,
    sector_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    previous_digest TEXT,
    sha256_digest TEXT NOT NULL,
    signed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_scope ON agent_call_logs(sector_id,snapshot_id);
CREATE TRIGGER IF NOT EXISTS prevent_agent_call_update BEFORE UPDATE ON agent_call_logs
BEGIN SELECT RAISE(ABORT, 'agent audit is append only'); END;
CREATE TRIGGER IF NOT EXISTS prevent_agent_call_delete BEFORE DELETE ON agent_call_logs
BEGIN SELECT RAISE(ABORT, 'agent audit is append only'); END;

CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patrol_route_presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    waypoints_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imagery_files (
    id TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    storage_name TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS forest_sectors (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    bbox_json TEXT NOT NULL,
    dem_source TEXT NOT NULL,
    osm_roads_json TEXT,
    water_points_json TEXT,
    captured_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dem_weather_snapshots (
    id TEXT PRIMARY KEY,
    sector_id TEXT NOT NULL REFERENCES forest_sectors(id) ON DELETE RESTRICT,
    dem_grid_json TEXT NOT NULL,
    firms_hotspots_json TEXT,
    weather_json TEXT NOT NULL,
    fwi_level INTEGER CHECK (fwi_level BETWEEN 1 AND 5),
    source_metadata_json TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    checksum TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS risk_layer_versions (
    sector_id TEXT NOT NULL REFERENCES forest_sectors(id) ON DELETE RESTRICT,
    snapshot_id TEXT NOT NULL REFERENCES dem_weather_snapshots(id) ON DELETE RESTRICT,
    revision INTEGER NOT NULL CHECK (revision > 0),
    cells_json TEXT NOT NULL,
    operator TEXT NOT NULL,
    reason TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (sector_id, snapshot_id, revision)
);

CREATE TABLE IF NOT EXISTS patrol_missions (
    id TEXT PRIMARY KEY,
    sector_id TEXT NOT NULL REFERENCES forest_sectors(id) ON DELETE RESTRICT,
    snapshot_id TEXT REFERENCES dem_weather_snapshots(id) ON DELETE RESTRICT,
    mode TEXT,
    mission_mode TEXT,
    planner TEXT,
    uav_count INTEGER NOT NULL CHECK (uav_count > 0),
    relay_json TEXT,
    routes_3d_json TEXT,
    metrics_json TEXT,
    status TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS telemetry_events (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL REFERENCES patrol_missions(id) ON DELETE RESTRICT,
    uav_id TEXT NOT NULL,
    sequence INTEGER NOT NULL CHECK (sequence >= 0),
    xyz_json TEXT NOT NULL,
    agl_m REAL CHECK (agl_m >= 0),
    gsd_m_px REAL CHECK (gsd_m_px >= 0),
    los_margin_m REAL,
    battery_wh REAL CHECK (battery_wh >= 0 AND battery_wh <= 600),
    event_type TEXT NOT NULL,
    ts TEXT NOT NULL,
    UNIQUE(mission_id, uav_id, sequence)
);

CREATE TABLE IF NOT EXISTS fire_incidents (
    id TEXT PRIMARY KEY,
    sector_id TEXT NOT NULL REFERENCES forest_sectors(id) ON DELETE RESTRICT,
    snapshot_id TEXT REFERENCES dem_weather_snapshots(id) ON DELETE RESTRICT,
    delta_t_c REAL,
    smoke_conf REAL CHECK (smoke_conf >= 0 AND smoke_conf <= 1),
    verdict TEXT,
    evidence_json TEXT,
    spread_geojson TEXT,
    route_json TEXT,
    state TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS dispatch_audit_logs (
    id TEXT PRIMARY KEY,
    incident_id TEXT REFERENCES fire_incidents(id) ON DELETE RESTRICT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    guard_events_json TEXT,
    payload_json TEXT NOT NULL,
    canonical_version TEXT NOT NULL,
    previous_digest TEXT,
    sha256_digest TEXT NOT NULL,
    signed_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS prevent_dispatch_audit_update
BEFORE UPDATE ON dispatch_audit_logs
BEGIN
    SELECT RAISE(ABORT, 'dispatch_audit_logs is append-only');
END;

CREATE TRIGGER IF NOT EXISTS prevent_dispatch_audit_delete
BEFORE DELETE ON dispatch_audit_logs
BEGIN
    SELECT RAISE(ABORT, 'dispatch_audit_logs is append-only');
END;

CREATE INDEX IF NOT EXISTS idx_snapshots_sector_fetched
    ON dem_weather_snapshots (sector_id, fetched_at);
CREATE INDEX IF NOT EXISTS idx_missions_sector_created
    ON patrol_missions (sector_id, created_at);
CREATE INDEX IF NOT EXISTS idx_telemetry_mission_sequence
    ON telemetry_events (mission_id, uav_id, sequence);
CREATE INDEX IF NOT EXISTS idx_incidents_sector_created
    ON fire_incidents (sector_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_incident_signed
    ON dispatch_audit_logs (incident_id, signed_at);
"""



def _migrate_snapshot_source_mode(connection: sqlite3.Connection) -> None:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(dem_weather_snapshots)")}
    if "source_mode" not in columns:
        return

    connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""
            CREATE TABLE dem_weather_snapshots_new (
                id TEXT PRIMARY KEY,
                sector_id TEXT NOT NULL REFERENCES forest_sectors(id) ON DELETE RESTRICT,
                dem_grid_json TEXT NOT NULL,
                firms_hotspots_json TEXT,
                weather_json TEXT NOT NULL,
                fwi_level INTEGER CHECK (fwi_level BETWEEN 1 AND 5),
                source_metadata_json TEXT NOT NULL,
                fetched_at TEXT NOT NULL,
                checksum TEXT NOT NULL
            )
        """)
        cursor = connection.execute(
            "SELECT id, sector_id, source_mode, dem_grid_json, firms_hotspots_json, "
            "weather_json, fwi_level, source_metadata_json, fetched_at, checksum "
            "FROM dem_weather_snapshots"
        )
        column_names = tuple(col[0] for col in cursor.description)
        rows = cursor.fetchall()
        for values in rows:
            row = dict(zip(column_names, values))
            try:
                metadata = json.loads(row["source_metadata_json"])
            except json.JSONDecodeError:
                metadata = {"legacy_source_metadata_json": row["source_metadata_json"]}
            if not isinstance(metadata, dict):
                metadata = {"legacy_source_metadata": metadata}
            sources = metadata.setdefault("sources", {})
            if not isinstance(sources, dict):
                metadata["legacy_sources"] = sources
                sources = {}
                metadata["sources"] = sources
            legacy_key = "legacy_snapshot"
            suffix = 2
            while legacy_key in sources:
                legacy_key = f"legacy_snapshot_{suffix}"
                suffix += 1
            sources[legacy_key] = {
                "source_mode": row["source_mode"],
                "status": "migrated_snapshot_level_mode",
            }
            connection.execute(
                "INSERT INTO dem_weather_snapshots_new "
                "(id, sector_id, dem_grid_json, firms_hotspots_json, weather_json, fwi_level, source_metadata_json, fetched_at, checksum) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], row["sector_id"], row["dem_grid_json"], row["firms_hotspots_json"],
                    row["weather_json"], row["fwi_level"], json.dumps(metadata, ensure_ascii=False),
                    row["fetched_at"], row["checksum"],
                ),
            )
        connection.execute("DROP TABLE dem_weather_snapshots")
        connection.execute("ALTER TABLE dem_weather_snapshots_new RENAME TO dem_weather_snapshots")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def initialize_database(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    audit_table = connection.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'dispatch_audit_logs'").fetchone()
    if audit_table is not None:
        incident_column = next(row for row in connection.execute("PRAGMA table_info(dispatch_audit_logs)") if row[1] == "incident_id")
        if incident_column[3]:
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.executescript("""
                DROP TRIGGER IF EXISTS prevent_dispatch_audit_update;
                DROP TRIGGER IF EXISTS prevent_dispatch_audit_delete;
                DROP INDEX IF EXISTS idx_audit_incident_signed;
                ALTER TABLE dispatch_audit_logs RENAME TO dispatch_audit_logs_legacy;
                CREATE TABLE dispatch_audit_logs (
                    id TEXT PRIMARY KEY,
                    incident_id TEXT REFERENCES fire_incidents(id) ON DELETE RESTRICT,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    guard_events_json TEXT,
                    payload_json TEXT NOT NULL,
                    canonical_version TEXT NOT NULL,
                    previous_digest TEXT,
                    sha256_digest TEXT NOT NULL,
                    signed_at TEXT NOT NULL
                );
                INSERT INTO dispatch_audit_logs SELECT * FROM dispatch_audit_logs_legacy;
                DROP TABLE dispatch_audit_logs_legacy;
            """)
            connection.execute("PRAGMA foreign_keys = ON")
    _migrate_snapshot_source_mode(connection)
    mission_columns = {row[1] for row in connection.execute("PRAGMA table_info(patrol_missions)")}
    if mission_columns:
        if "mission_mode" not in mission_columns:
            connection.execute("ALTER TABLE patrol_missions ADD COLUMN mission_mode TEXT")
        if "planner" not in mission_columns:
            connection.execute("ALTER TABLE patrol_missions ADD COLUMN planner TEXT")
    connection.executescript(SCHEMA_SQL)
    connection.commit()
