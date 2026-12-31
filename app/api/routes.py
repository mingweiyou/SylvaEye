import asyncio
import io
import json
import math
import secrets
from html import escape
import re
import uuid
from pathlib import Path
from typing import Any, Literal, cast

import numpy as np
import tifffile
from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from PIL import Image
from pyproj import CRS, Transformer

from pydantic import ValidationError
from app.agent_history import append_call, check_source, history, new_receipt
from app.model_gateway import chat_reply, parse_local, require_local
from app.api.regional_weather import regional_weather_router
from app.incident_report import response_plan, verify_alert
from app.models.contracts import VisualReviewRequest, IncidentReport, ModelProvider, CoverageRequest, CoverageResponse
from app.coverage_study import coverage_study
from app.agent import extract_incident_arguments, extract_patrol_arguments, is_blocked_command, run_template_command
from app.audit import CANONICAL_VERSION, audit_digest, utc_now
from app.core.config import Settings, get_settings
from app.core.errors import ApiError
from app.data_sources.snapshots import list_snapshots, load_sector_snapshot, load_snapshot, require_snapshot
from app.db.connection import get_connection
from app.db.repository import (
    advance_replay, mission_event,
    append_manual_anomaly_audit,
    console_overview_records,
    dispatch_with_audit,
    incident_evidence_digest,
    latest_mission_telemetry,
    list_audit,
    list_manual_anomalies,
    save_incident, record_visual_review,
    save_patrol,
    transition_with_audit,
)
from app.fire_assessment import simplified_rothermel_v1, triage_dual_band
from app.mcp_client import inspect_plan
from app.models.contracts import R1PatrolPlanRequest, McpStudyRequest, AblationRequest, AblationTrial, AblationResponse
from app.experiments import ABLATION_GROUPS
from app.mission_workflow import bind_exercise, plan_with_evidence, grid_cell, season_comparison
from app.forest_health import prioritize_anomalies, validate_manual_anomaly
from app.geo_routing import assess_roads, attach_fire_path
from app.station import station_info
from app.llm_mcp_adapters import parse_natural_language_command
from app.models.contracts import (
    AgentCommandRequest,
    AgentCommandResponse,
    AuditVerifyPayload,
    ConsoleIncidentSummary,
    ConsoleMissionSummary,
    ConsoleOverviewResponse,
    ConsoleTelemetrySummary,
    DispatchRequest,
    HealthResponse,
    IncidentAssessRequest,
    ManualAnomalyCreateRequest,
    ManualAnomalyListResponse,
    ManualAnomalyPatchRequest,
    ManualAnomalyRecord,
    ManualAnomalyResponse,
    ManualAnomalyReviewRequest,
    AltitudeStudyRequest,
    AltitudeStudyResponse,
    AltitudeTrial,
    PatrolABCompareRequest,
    PatrolPlanRequest,
    SectorIngestRequest,
    SectorIngestResponse,
    SectorsResponse,
    SectorSummary,
    SourceFreshness,
    RoutePresetCreate,
    SystemSettingsPatch,
)
from app.data_sources.online import HttpxTransport, OpenMeteoAdapter
from app.mountain_planner import compare_planners, plan_patrol
from app.sector_ingest import ingest_snapshot, terrain_metrics, compute_snapshot
from app.risk_layers import read_layer, write_layer, risk_view, check_revision
from app.models.contracts import RiskUpdate, RiskView

router = APIRouter()
router.include_router(regional_weather_router)
READINESS_ERRORS = {400: {"description": "SECTOR_NOT_READY · 请求样区尚无可用快照"}}

WEATHER_LOCATIONS = [
    {"code": "beijing", "name": "北京", "latitude": 39.9042, "longitude": 116.4074},
    {"code": "shanghai", "name": "上海", "latitude": 31.2304, "longitude": 121.4737},
    {"code": "guangzhou", "name": "广州", "latitude": 23.1291, "longitude": 113.2644},
    {"code": "shenzhen", "name": "深圳", "latitude": 22.5431, "longitude": 114.0579},
    {"code": "chengdu", "name": "成都", "latitude": 30.5728, "longitude": 104.0668},
    {"code": "chongqing", "name": "重庆", "latitude": 29.5630, "longitude": 106.5516},
    {"code": "hangzhou", "name": "杭州", "latitude": 30.2741, "longitude": 120.1551},
    {"code": "nanjing", "name": "南京", "latitude": 32.0603, "longitude": 118.7969},
    {"code": "wuhan", "name": "武汉", "latitude": 30.5928, "longitude": 114.3055},
    {"code": "xian", "name": "西安", "latitude": 34.3416, "longitude": 108.9398},
    {"code": "kunming", "name": "昆明", "latitude": 25.0389, "longitude": 102.7183},
    {"code": "haikou", "name": "海口", "latitude": 20.0440, "longitude": 110.1999},
]
SETTINGS_DEFAULTS = {
    "mode": "demo",
    "drone": {"address": None, "port": None, "baud_rate": None, "protocol": None},
    "cameras": [],
    "weather_location": "beijing",
    "resources": {"vehicles": 0, "personnel": 0, "equipment": 0},
}
MAX_IMAGERY_BYTES = 100 * 1024 * 1024
SAFE_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def decode_geotiff(content: bytes) -> tuple[bytes, dict[str, float]]:
    try:
        with tifffile.TiffFile(io.BytesIO(content)) as tiff:
            if not tiff.pages:
                raise ValueError("TIFF 中没有 raster page")
            page = tiff.pages[0]
            raster = page.asarray()
            if raster.size == 0 or raster.ndim not in (2, 3) or not np.issubdtype(raster.dtype, np.number):
                raise ValueError("TIFF raster 不可解码")
            tags = page.tags
            geokey_tag = tags.get("GeoKeyDirectoryTag")
            if geokey_tag is None:
                raise ApiError("MISSING_GEOREFERENCE", "GeoTIFF 缺少 GeoKey CRS 地理参考", {}, 422)
            geokeys = geokey_tag.value
            keys = {}
            for index in range(4, len(geokeys), 4):
                if index + 3 >= len(geokeys):
                    break
                key_id, location, count, value = geokeys[index : index + 4]
                if location == 0 and count == 1:
                    keys[key_id] = value
            epsg = keys.get(3072, keys.get(2048))
            if epsg is None or epsg == 32767:
                raise ApiError("UNSUPPORTED_CRS", "GeoTIFF CRS 缺失或不受支持", {}, 422)
            try:
                source_crs = CRS.from_epsg(int(epsg))
                transformer = Transformer.from_crs(source_crs, CRS.from_epsg(4326), always_xy=True)
            except Exception as exc:
                raise ApiError("UNSUPPORTED_CRS", "GeoTIFF CRS 不受支持", {"epsg": int(epsg)}, 422) from exc

            width = page.imagewidth
            height = page.imagelength
            transform_tag = tags.get("ModelTransformationTag")
            scale_tag = tags.get("ModelPixelScaleTag")
            tiepoint_tag = tags.get("ModelTiepointTag")
            if transform_tag is not None:
                matrix = np.asarray(transform_tag.value, dtype=float).reshape(4, 4)

                def pixel_to_model(column: float, row: float) -> tuple[float, float]:
                    point = matrix @ np.array([column, row, 0.0, 1.0])
                    return float(point[0] / point[3]), float(point[1] / point[3])

            elif scale_tag is not None and tiepoint_tag is not None:
                scale = scale_tag.value
                tiepoint = tiepoint_tag.value
                if len(scale) < 2 or len(tiepoint) < 6 or scale[0] == 0 or scale[1] == 0:
                    raise ValueError("GeoTIFF pixel scale/tiepoint 无效")

                def pixel_to_model(column: float, row: float) -> tuple[float, float]:
                    return (
                        float(tiepoint[3] + (column - tiepoint[0]) * scale[0]),
                        float(tiepoint[4] - (row - tiepoint[1]) * scale[1]),
                    )

            else:
                raise ApiError("MISSING_GEOREFERENCE", "GeoTIFF 缺少 ModelPixelScale/Tiepoint 或 ModelTransformation", {}, 422)

            edge_pixels = [(0, 0), (width, 0), (width, height), (0, height)]
            model_points = [pixel_to_model(column, row) for column, row in edge_pixels]
            min_x = min(point[0] for point in model_points)
            max_x = max(point[0] for point in model_points)
            min_y = min(point[1] for point in model_points)
            max_y = max(point[1] for point in model_points)
            bounds = transformer.transform_bounds(min_x, min_y, max_x, max_y, densify_pts=21)
            west, south, east, north = map(float, bounds)
            if not all(math.isfinite(value) for value in (west, south, east, north)):
                raise ValueError("GeoTIFF bounds 无效")

            pixels = raster
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError("INVALID_GEOTIFF", "无法解码有效的 GeoTIFF raster", {}, 422) from exc

    if pixels.ndim == 3 and pixels.shape[-1] in (3, 4):
        channels = pixels[..., :3].astype(float)
        if np.issubdtype(pixels.dtype, np.integer):
            maximum = np.iinfo(pixels.dtype).max
            preview_pixels = np.clip(channels * (255.0 / maximum), 0, 255).astype(np.uint8)
        else:
            preview_pixels = _stretch_pixels(channels)
        preview_image = Image.fromarray(preview_pixels, mode="RGB")
    else:
        if pixels.ndim == 3:
            pixels = pixels[..., 0]
        preview_image = Image.fromarray(_stretch_pixels(pixels.astype(float)), mode="L")
    preview_image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    preview_image.save(output, format="PNG")
    return output.getvalue(), {"west": west, "south": south, "east": east, "north": north}


def _stretch_pixels(pixels: np.ndarray) -> np.ndarray:
    if pixels.ndim == 3:
        low = np.nanpercentile(pixels, 2, axis=(0, 1), keepdims=True)
        high = np.nanpercentile(pixels, 98, axis=(0, 1), keepdims=True)
    else:
        low = np.nanpercentile(pixels, 2)
        high = np.nanpercentile(pixels, 98)
    span = np.where(high > low, high - low, 1)
    return np.clip((pixels - low) * (255.0 / span), 0, 255).astype(np.uint8)


def imagery_storage_dir(settings: Settings) -> Path:
    storage_path = Path(settings.database_url.removeprefix("sqlite:///"))
    if not storage_path.is_absolute():
        storage_path = Path.cwd() / storage_path
    return storage_path.parent / "imports" / "imagery"


def load_imagery_preview(storage_path: Path) -> tuple[bytes, dict[str, float]]:
    return decode_geotiff(storage_path.read_bytes())


def load_settings(connection) -> dict[str, Any]:
    values = dict(SETTINGS_DEFAULTS)
    for row in connection.execute("SELECT key, value_json FROM system_settings"):
        values[row["key"]] = json.loads(row["value_json"])
    values["drone"] = {**SETTINGS_DEFAULTS["drone"], **values.get("drone", {})}
    values["resources"] = {**SETTINGS_DEFAULTS["resources"], **values.get("resources", {})}
    values["drone"].update({"connection_status": "not_connected", "verified": False})
    values["cameras"] = [{**camera, "connection_status": "offline", "verified": False} for camera in values["cameras"]]
    return values


def persist_setting(connection, key: str, value: Any) -> None:
    connection.execute(
        "INSERT INTO system_settings (key, value_json, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), utc_now()),
    )


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", str(uuid.uuid4()))


@router.get("/health", response_model=HealthResponse)
def health(request: Request, settings: Settings = Depends(get_settings)) -> HealthResponse:
    database_status: Literal["ok", "unavailable"] = "ok"
    try:
        with get_connection(settings) as connection:
            connection.execute("SELECT 1").fetchone()
    except Exception:
        database_status = "unavailable"
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        database=database_status,
        online_sources="not_configured",
        request_id=request_id(request),
        algorithm_version=settings.algorithm_version,
    )


# Only the three bundled public snapshots are discoverable from another origin.
PUBLIC_PLAN_SNAPSHOTS = {
    "liangshan_4km": "liangshan_4km_20261216",
    "tianmushan_4km": "tianmushan_4km_20261216T132428",
    "daxinganling_4km": "daxinganling_4km_20261216T132455",
}


@router.get("/patrol/plan", response_model=list[SectorSummary])
def planning_catalog(settings: Settings = Depends(get_settings)) -> list[SectorSummary]:
    """列出可供规划的公开历史快照。实际规划时仍需校验天气、通视与能量。"""
    catalog = []
    for sector_id, snapshot_id in PUBLIC_PLAN_SNAPSHOTS.items():
        try:
            snapshot = load_snapshot(Path(settings.snapshot_root), snapshot_id)
        except ApiError:
            continue
        meta = snapshot.manifest
        if (meta["sector_id"] != sector_id or meta["snapshot_id"] != snapshot_id
                or not meta["verified_source"] or snapshot.teaching_example):
            continue
        catalog.append(SectorSummary(id=sector_id, name=meta["name"], snapshot_id=snapshot_id,
                                     captured_at=meta["captured_at"], teaching_example=False,
                                     verified_source=True))
    return catalog


@router.post("/patrol/plan", responses=READINESS_ERRORS)
def plan_patrol_route(request: Request, payload: PatrolPlanRequest | R1PatrolPlanRequest,
                      settings: Settings = Depends(get_settings),
                      contract: Literal["current", "r1"] = Query(default="current")) -> dict:
    """默认要求明确任务类型。原七字段请求须显式选择 contract=r1，限定为防火巡检。"""
    if contract == "r1":
        if isinstance(payload, PatrolPlanRequest):
            raise ApiError("VALIDATION_ERROR", "原契约仅接受防火巡检的基础字段", {}, 422)
        payload = PatrolPlanRequest(**payload.model_dump(), mission_mode="wildfire")
    elif not isinstance(payload, PatrolPlanRequest):
        raise ApiError("VALIDATION_ERROR", "缺少任务类型 mission_mode", {"field": "mission_mode"}, 422)
    snapshot = require_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id, load_snapshot)
    if snapshot.manifest["sector_id"] != payload.sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {"sector_id": payload.sector_id, "snapshot_sector_id": snapshot.manifest["sector_id"]}, 422)
    with get_connection(settings) as connection:
        result = plan_with_evidence(snapshot, payload, connection)
    if payload.flight_mode == "fixed_altitude":
        result.update(mission_id=None,preview_only=True)
    else:
        with get_connection(settings) as connection:
            if connection.execute("SELECT 1 FROM dem_weather_snapshots WHERE id=? AND sector_id=?",(payload.snapshot_id,payload.sector_id)).fetchone() is None:
                ingest_snapshot(connection,settings,payload.sector_id,payload.snapshot_id)
            connection.execute("BEGIN IMMEDIATE")
            check_revision(read_layer(connection, snapshot).revision, result["metrics"]["risk_revision"])
            bind_exercise(snapshot, payload, result, connection)
            save_patrol(connection, result, payload.sector_id, payload.snapshot_id, payload.uav_count, payload.mission_mode)
    result.update({"request_id": request_id(request), "snapshot_id": payload.snapshot_id, "sector_id": payload.sector_id})
    return result


@router.post("/agent/mcp-study")
def mcp_study(payload: McpStudyRequest, settings: Settings = Depends(get_settings)) -> dict:
    snapshot = load_sector_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id)
    with get_connection(settings) as db:
        layer = read_layer(db, snapshot)
    return inspect_plan(settings.snapshot_root, payload.model_dump(), layer)


@router.put("/settings/risk-layer", response_model=RiskView, responses=READINESS_ERRORS)
def update_risk_layer(payload: RiskUpdate, settings: Settings = Depends(get_settings)):
    """保存当前样区快照的人工巡检优先级。清空 cells 即恢复原始权重。"""
    snapshot = load_sector_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id)
    base = compute_snapshot(snapshot)["risk_grid"]
    with get_connection(settings) as db:
        return write_layer(db, snapshot, payload, base)


@router.post("/sectors/ingest", response_model=SectorIngestResponse, responses=READINESS_ERRORS)
def ingest_sector(request: Request, payload: SectorIngestRequest, settings: Settings = Depends(get_settings)) -> SectorIngestResponse:
    with get_connection(settings) as connection:
        result = ingest_snapshot(connection, settings, payload.sector_id, payload.snapshot_id, request_id(request), online=payload.mode == "online_preferred")
    snapshot = result["snapshot"]
    computed = result["computed"]
    with get_connection(settings) as db:
        view = risk_view(computed["risk_grid"], read_layer(db, snapshot))
    freshness = {name: SourceFreshness(**state) for name, state in result["source_states"].items()}
    statuses = {item.status for item in freshness.values()}
    data_freshness: Literal["unavailable", "historical", "fresh", "degraded", "stale"] = "degraded" if "degraded" in statuses or "unavailable" in statuses or "timeout" in statuses else "stale" if "stale" in statuses else "historical" if statuses and statuses <= {"historical"} else "fresh" if statuses and statuses <= {"fresh"} else "degraded"
    real_dem_available = (result["source_states"]["dem"]["source_mode"] == "online" and result["source_states"]["dem"]["status"] == "fresh") or snapshot.manifest["verified_source"]
    dem_values = result["dem_values"]
    dem_bounds = result["dem_bounds"]
    center_lon = (dem_bounds["west"] + dem_bounds["east"]) / 2
    center_lat = (dem_bounds["south"] + dem_bounds["north"]) / 2
    simulation: dict[str, Any] = {
        "mode": "teaching_simulation",
        "uav": None,
        "notice": "本项目不连接真实无人机或传感器。",
    }
    if not real_dem_available and not snapshot.teaching_example:
        dem_values = []
    return SectorIngestResponse(station=station_info(snapshot) if dem_values else None, workflow_state="SNAPSHOT_READY" if dem_values else "DATA_UNAVAILABLE", sector=SectorSummary(id=snapshot.manifest["sector_id"], name=snapshot.manifest["name"], captured_at=snapshot.manifest["captured_at"]), snapshot_id=snapshot.manifest["snapshot_id"], snapshot_time=snapshot.snapshot_time, teaching_example=snapshot.teaching_example, terrain_mode="real" if real_dem_available else "simulated", simulation=simulation, terrain=computed["terrain"], dem_values=dem_values, dem_bounds=dem_bounds, weather=result["weather"], roads=result["roads"], forest_areas=result["forest_areas"], lookout_towers=result["lookout_towers"], road_topology=result["road_topology"], water_points=result["water_points"], fire_points=result["fire_points"], elevation=result["elevation"], source_metadata=result["source_metadata"], fwi_level=computed["fwi_level"], **view.model_dump(), source_freshness=freshness, data_freshness=data_freshness, degraded=data_freshness in {"degraded", "stale"}, degradation_reasons=result["degradation_reasons"], request_id=request_id(request), algorithm_version=settings.algorithm_version)


@router.get("/settings")
def get_system_settings(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    with get_connection(settings) as connection:
        return load_settings(connection)


@router.patch("/settings")
def patch_system_settings(payload: SystemSettingsPatch, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    values = payload.model_dump(exclude_unset=True)
    for key in ("drone", "resources"):
        nested = getattr(payload, key)
        if key in values and nested is not None:
            values[key] = nested.model_dump(exclude_unset=True)
    if "weather_location" in values and values["weather_location"] not in {location["code"] for location in WEATHER_LOCATIONS}:
        raise ApiError("INVALID_WEATHER_LOCATION", "未知气象地区", {"location": values["weather_location"]}, 422)
    with get_connection(settings) as connection:
        for key, value in values.items():
            if key == "drone" or key == "resources":
                current = json.loads(connection.execute("SELECT value_json FROM system_settings WHERE key = ?", (key,)).fetchone()[0]) if connection.execute("SELECT 1 FROM system_settings WHERE key = ?", (key,)).fetchone() else SETTINGS_DEFAULTS[key]
                value = {**current, **value}
            if key == "cameras":
                camera_ids = [camera["id"] for camera in value]
                if len(camera_ids) != len(set(camera_ids)):
                    raise ApiError("DUPLICATE_CAMERA_ID", "摄像头 id 不能重复", {}, 422)
            persist_setting(connection, key, value)
        connection.commit()
        return load_settings(connection)


@router.get("/settings/routes")
def list_route_presets(settings: Settings = Depends(get_settings)) -> dict[str, list[dict[str, Any]]]:
    with get_connection(settings) as connection:
        rows = connection.execute("SELECT id, name, waypoints_json, created_at FROM patrol_route_presets ORDER BY created_at, id").fetchall()
        return {"routes": [{"id": row["id"], "name": row["name"], "waypoints": json.loads(row["waypoints_json"]), "created_at": row["created_at"]} for row in rows]}


@router.post("/settings/routes", status_code=201)
def create_route_preset(payload: RoutePresetCreate, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    route = {"id": str(uuid.uuid4()), "name": payload.name, "waypoints": [point.model_dump() for point in payload.waypoints], "created_at": utc_now()}
    with get_connection(settings) as connection:
        connection.execute("INSERT INTO patrol_route_presets (id, name, waypoints_json, created_at) VALUES (?, ?, ?, ?)", (route["id"], route["name"], json.dumps(route["waypoints"]), route["created_at"]))
        connection.commit()
    return route


@router.delete("/settings/routes/{route_id}", status_code=204)
def delete_route_preset(route_id: str, settings: Settings = Depends(get_settings)) -> None:
    with get_connection(settings) as connection:
        cursor = connection.execute("DELETE FROM patrol_route_presets WHERE id = ?", (route_id,))
        if cursor.rowcount == 0:
            raise ApiError("NOT_FOUND", "找不到巡航路线预设", {"route_id": route_id}, 404)
        connection.commit()


@router.get("/settings/weather/locations")
def list_weather_locations() -> dict[str, list[dict[str, Any]]]:
    return {"locations": WEATHER_LOCATIONS}


@router.get("/settings/weather")
def get_weather(location: str, settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    city = next((item for item in WEATHER_LOCATIONS if item["code"] == location), None)
    if city is None:
        raise ApiError("INVALID_WEATHER_LOCATION", "未知气象地区", {"location": location}, 422)
    adapter = OpenMeteoAdapter(HttpxTransport(), settings.open_meteo_url, settings.weather_history_days)
    result = adapter.fetch({"south": city["latitude"], "north": city["latitude"], "west": city["longitude"], "east": city["longitude"]}, settings.max_retries, settings.request_timeout_seconds)
    if result.payload is None:
        try:
            response = HttpxTransport().request(
                "GET",
                "https://api.met.no/weatherapi/locationforecast/2.0/compact",
                params={"lat": city["latitude"], "lon": city["longitude"]},
                headers={"User-Agent": "SylvaEyeForestMonitor/0.1 (weather fallback)"},
                timeout=settings.request_timeout_seconds,
            )
            if response.status_code >= 400:
                raise RuntimeError(f"HTTP_{response.status_code}")
            timeseries = response.json().get("properties", {}).get("timeseries", [])
            instant = timeseries[0] if timeseries else {}
            details = instant.get("data", {}).get("instant", {}).get("details", {})
            if not details:
                raise ValueError("weather_details_missing")
            weather = {
                "current": {
                    "time": instant.get("time"),
                    "temperature_2m": details.get("air_temperature"),
                    "relative_humidity_2m": details.get("relative_humidity"),
                    "wind_speed_10m": details.get("wind_speed"),
                    "wind_gusts_10m": details.get("wind_speed_of_gust"),
                    "wind_direction_10m": details.get("wind_from_direction"),
                }
            }
            return {"location": city, "status": "available", "source": "MET Norway（备用）", "weather": weather}
        except Exception:
            return {"location": city, "status": "unavailable", "source": "Open-Meteo / MET Norway", "weather": None}
    try:
        weather = result.payload.json()
    except (ValueError, AttributeError):
        return {"location": city, "status": "unavailable", "source": "open-meteo", "weather": None}
    return {"location": city, "status": "available", "source": "open-meteo", "weather": weather}


@router.post("/settings/imagery", status_code=201)
async def upload_imagery(file: UploadFile = File(...), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    filename = file.filename or ""
    if not SAFE_FILENAME.fullmatch(filename) or Path(filename).name != filename or Path(filename).suffix.lower() not in {".tif", ".tiff"}:
        raise ApiError("INVALID_IMAGERY_FILENAME", "文件名仅允许安全的 .tif/.tiff 文件名", {}, 422)
    content = await file.read(MAX_IMAGERY_BYTES + 1)
    if not content or len(content) > MAX_IMAGERY_BYTES:
        raise ApiError("INVALID_IMAGERY_SIZE", "GeoTIFF 文件不能为空且不得超过 100 MiB", {"max_bytes": MAX_IMAGERY_BYTES}, 413 if len(content) > MAX_IMAGERY_BYTES else 422)
    try:
        preview, bounds = decode_geotiff(content)
    except ApiError:
        raise
    image_id = str(uuid.uuid4())
    timestamp = utc_now()
    storage_name = f"{image_id}{Path(filename).suffix.lower()}"
    imagery_dir = imagery_storage_dir(settings)
    imagery_dir.mkdir(parents=True, exist_ok=True)
    with get_connection(settings) as connection:
        (imagery_dir / storage_name).write_bytes(content)
        connection.execute("INSERT INTO imagery_files (id, original_name, storage_name, size_bytes, uploaded_at) VALUES (?, ?, ?, ?, ?)", (image_id, filename, storage_name, len(content), timestamp))
        connection.commit()
    return {"id": image_id, "filename": filename, "size_bytes": len(content), "uploaded_at": timestamp, "preview_url": f"/api/v1/settings/imagery/{image_id}/preview", "bounds": bounds}


@router.get("/settings/imagery")
def list_imagery(settings: Settings = Depends(get_settings)) -> dict[str, list[dict[str, Any]]]:
    with get_connection(settings) as connection:
        rows = connection.execute("SELECT id, original_name, storage_name, size_bytes, uploaded_at FROM imagery_files ORDER BY uploaded_at, id").fetchall()
        result = []
        imagery_dir = imagery_storage_dir(settings)
        for row in rows:
            _, bounds = load_imagery_preview(imagery_dir / row["storage_name"])
            result.append({"id": row["id"], "filename": row["original_name"], "size_bytes": row["size_bytes"], "uploaded_at": row["uploaded_at"], "preview_url": f"/api/v1/settings/imagery/{row['id']}/preview", "bounds": bounds})
        return {"imagery": result}


@router.get("/settings/imagery/{image_id}/preview")
def get_imagery_preview(image_id: str, settings: Settings = Depends(get_settings)) -> Response:
    with get_connection(settings) as connection:
        row = connection.execute("SELECT storage_name FROM imagery_files WHERE id = ?", (image_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "找不到影像文件", {"image_id": image_id}, 404)
    preview, _ = load_imagery_preview(imagery_storage_dir(settings) / row["storage_name"])
    return Response(content=preview, media_type="image/png")


@router.post("/patrol/coverage", response_model=CoverageResponse, responses=READINESS_ERRORS)
def patrol_coverage(payload: CoverageRequest, settings: Settings = Depends(get_settings)):
    """按已保存任务的机组和风险版本逐轮换电补巡，只读预览。"""
    snapshot = load_sector_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id)
    with get_connection(settings) as db:
        mission = db.execute(
            "SELECT id, status, planner, uav_count, metrics_json, routes_3d_json FROM patrol_missions "
            "WHERE id=? AND sector_id=? AND snapshot_id=?",
            (payload.mission_id, payload.sector_id, payload.snapshot_id),
        ).fetchone()
        if mission is None:
            raise ApiError("MISSION_NOT_FOUND", "当前快照下未找到首轮任务", {}, 404)
        layer = read_layer(db, snapshot)
    result = coverage_study(snapshot, mission, layer)
    with get_connection(settings) as db:
        check_revision(read_layer(db, snapshot).revision, layer.revision)
    return result


@router.post("/patrol/ablation", response_model=AblationResponse, responses=READINESS_ERRORS)
def ablation(request: Request, payload: AblationRequest, settings: Settings = Depends(get_settings)):
    snapshot = load_sector_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id)
    with get_connection(settings) as db:
        layer = read_layer(db, snapshot)
    trials = []
    for strategy, count, relay in ABLATION_GROUPS:
        group = dict(planner=strategy, uav_count=count, enable_relay=relay)
        try:
            result = plan_patrol(snapshot, payload.agl_m, count, strategy, relay, "terrain_following", risk_layer=layer)
        except ApiError as exc:
            if exc.code not in {"INSUFFICIENT_ENERGY", "COMM_OCCLUDED"}:
                raise
            trials.append(AblationTrial(**group, usable=False, status=exc.code))
            continue
        m = result["metrics"]
        trials.append(AblationTrial(**group, status=result["relay"]["status"], usable=m["usable"],
            high_risk_coverage=m["high_risk_coverage"], geometric_coverage_rate=m["geometric_coverage_rate"],
            los_pass_rate=m["los_pass_rate"], fleet_energy_wh=m["fleet_energy_wh"],
            min_remaining_wh=m["min_remaining_wh"], relay_hover_wh=m["relay_hover_wh"]))
    return AblationResponse(**payload.model_dump(), request_id=request_id(request), trials=trials, risk_revision=layer.revision)


@router.post("/patrol/altitude-study", response_model=AltitudeStudyResponse, responses=READINESS_ERRORS)
def altitude_study(request: Request, payload: AltitudeStudyRequest, settings: Settings = Depends(get_settings)):
    """同快照、同机数的只读高度对照。任何结果都不创建任务、令牌或审批。"""
    snapshot = load_sector_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id)
    with get_connection(settings) as db:
        layer = read_layer(db, snapshot)
    trials = []
    for height in (100, 130, 150, 180):
        try:
            result = plan_patrol(snapshot, height, payload.uav_count, "risk_weighted_multi", True, "terrain_following", risk_layer=layer)
        except ApiError as exc:
            if exc.code not in {"INSUFFICIENT_ENERGY", "COMM_OCCLUDED", "THERMAL_GSD_BLUR", "TERRAIN_COLLISION_RISK"}:
                raise
            trials.append(AltitudeTrial(agl_m=height, usable=False, status=exc.code))
            continue
        metrics = result["metrics"]
        trials.append(AltitudeTrial(
            agl_m=height, usable=metrics["usable"], status=result["relay"]["status"],
            high_risk_coverage=metrics["high_risk_coverage"], los_occluded_links=metrics["los_occluded_links"],
            fleet_energy_wh=metrics["fleet_energy_wh"], min_remaining_wh=metrics["min_remaining_wh"],
            gsd_m_px=result["gsd_m_px"],
        ))
    return AltitudeStudyResponse(**payload.model_dump(), request_id=request_id(request), trials=trials, risk_revision=layer.revision)


@router.post("/patrol/ab-compare", responses=READINESS_ERRORS)
def compare_patrol_route(request: Request, payload: PatrolABCompareRequest, settings: Settings = Depends(get_settings)) -> dict:
    snapshot = require_snapshot(Path(settings.snapshot_root), payload.sector_id, payload.snapshot_id, load_snapshot)
    if snapshot.manifest["sector_id"] != payload.sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {}, 422)
    with get_connection(settings) as db:
        layer = read_layer(db, snapshot)
    result = compare_planners(snapshot, payload.agl_m, payload.uav_count, risk_layer=layer)
    result.update({"request_id": request_id(request), "snapshot_id": payload.snapshot_id, "sector_id": payload.sector_id})
    return result


@router.get("/console/overview", response_model=ConsoleOverviewResponse)
def console_overview(
    sector_id: str,
    request: Request,
    snapshot_id: str | None = None,
    settings: Settings = Depends(get_settings),
) -> ConsoleOverviewResponse:
    with get_connection(settings) as connection:
        missions, incidents = console_overview_records(connection, sector_id, snapshot_id)
        mission_summaries = []
        for mission in missions:
            latest = [
                ConsoleTelemetrySummary(
                    uav_id=event["uav_id"],
                    sequence=event["sequence"],
                    position=json.loads(event["xyz_json"]),
                    agl_m=event["agl_m"],
                    gsd_m_px=event["gsd_m_px"],
                    los_margin_m=event["los_margin_m"],
                    battery_wh=event["battery_wh"],
                    event_type=event["event_type"],
                    ts=event["ts"],
                )
                for event in latest_mission_telemetry(connection, mission["id"])
            ]
            mission_summaries.append(
                ConsoleMissionSummary(
                    mission_id=mission["id"],
                    status=mission["status"], mission_mode=mission["mission_mode"], planner=mission["planner"],
                    uav_count=mission["uav_count"],
                    created_at=mission["created_at"],
                    metrics=json.loads(mission["metrics_json"]) if mission["metrics_json"] else None,
                    routes=json.loads(mission["routes_3d_json"]) if mission["routes_3d_json"] else None,
                    latest_telemetry=latest,
                )
            )
        incident_summaries = []
        for incident in incidents:
            evidence = json.loads(incident["evidence_json"] or "{}")
            route = json.loads(incident["route_json"] or "{}")
            inputs = evidence.get("inputs", {}) if isinstance(evidence, dict) else {}
            location = inputs.get("location") if isinstance(inputs, dict) else None
            if not (isinstance(location, list) and len(location) == 2 and all(isinstance(value, (int, float)) for value in location)):
                location = None
            incident_summaries.append(
                ConsoleIncidentSummary(
                    incident_id=incident["id"],
                    verdict=incident["verdict"],
                    state=incident["state"],
                    created_at=incident["created_at"],
                    route_status=route.get("status") if isinstance(route, dict) and isinstance(route.get("status"), str) else None,
                    location=location,
                )
            )
    return ConsoleOverviewResponse(
        sector_id=sector_id,
        snapshot_id=snapshot_id,
        missions=mission_summaries,
        incidents=incident_summaries,
        request_id=request_id(request),
        algorithm_version=settings.algorithm_version,
    )


def verify_replay_frames(mission, events, exercise):
    """Reject a partial, reordered or inconsistent persisted route before issuing a cursor."""
    routes = json.loads(mission["routes_3d_json"] or "[]")
    expected = {}
    for route in routes:
        points = route.get("waypoints", [])
        if len(points) < 2 or points[0] != points[-1]:
            raise ApiError("REPLAY_INCOMPLETE", "航线缺少返航记录", {}, 409)
        for index, point in enumerate(points[1:]):
            expected[route["uav_id"], index] = (point, "simulated_return" if index == len(points)-2 else "simulated_waypoint")
    if (len({r["uav_id"] for r in routes}) != mission["uav_count"] or len(events) != len(expected)
            or any(expected.get((e["uav_id"], e["sequence"])) != (json.loads(e["xyz_json"]), e["event_type"])
                   for e in events)):
        raise ApiError("REPLAY_INCOMPLETE", "遥测与原航线不一致，请重新规划", {}, 409)
    if any(not (_incident_number(e["battery_wh"], 120, 600) and _incident_number(e["agl_m"], 40, 180)
                and _incident_number(e["los_margin_m"], 0, 1e9)) for e in events):
        raise ApiError("MISSION_UNAVAILABLE", "航点安全数据缺失或越界，已中止回放", {}, 409)
    if exercise and (exercise.get("uav_id"), exercise.get("sequence")) not in expected:
        raise ApiError("REPLAY_INCOMPLETE", "模拟告警缺少对应航点", {}, 409)


@router.get("/sim/stream/{mission_id}", response_class=StreamingResponse, responses={
    200: {"content": {"text/event-stream": {}}, "description": "telemetry、可选 incident、ping 与 complete。id 为任务级序号，心跳不占序号。"},
    204: {"description": "仿真回放已完成"},
})
def sim_stream(mission_id: str, request: Request, after: int = Query(default=0, ge=0),
               pace_ms: int = Query(default=0, ge=0, le=2000, description="仿真回放帧间隔，0 表示立即读取"),
               settings: Settings = Depends(get_settings)) -> Response:
    last_event_id = request.headers.get("last-event-id")
    if last_event_id:
        if len(last_event_id) > 18 or not last_event_id.isascii() or not last_event_id.isdecimal():
            raise ApiError("INVALID_CURSOR", "回放游标须为非负整数", {}, 422)
        after = max(after, int(last_event_id))
    with get_connection(settings) as connection:
        mission = connection.execute(
            "SELECT id, metrics_json, routes_3d_json, uav_count FROM patrol_missions WHERE id = ?", (mission_id,)
        ).fetchone()
        if mission is None:
            raise ApiError("NOT_FOUND", "找不到巡检任务", {"mission_id": mission_id}, 404)
        events = connection.execute(
            "SELECT id, uav_id, sequence, xyz_json, agl_m, gsd_m_px, los_margin_m, battery_wh, event_type, ts "
            "FROM telemetry_events WHERE mission_id = ? ORDER BY sequence, uav_id, id",
            (mission_id,),
        ).fetchall()
    exercise = json.loads(mission["metrics_json"]).get("exercise")
    timeline = []
    for frame in events:
        timeline.append(frame)
        if exercise and all(frame[k] == exercise[k] for k in ("sequence", "uav_id")):
            timeline.append(exercise)
    if not events:
        raise ApiError("TELEMETRY_MISSING", "任务缺少仿真遥测记录", {}, 409)
    # The same cursor must always identify the same leg, even after a disconnect.
    verify_replay_frames(mission, events, exercise)
    if after > len(timeline) + 1:
        raise ApiError("INVALID_CURSOR", "回放游标超出任务范围", {}, 422)
    with get_connection(settings) as connection:
        if after == len(timeline) + 1:
            status = connection.execute("SELECT status FROM patrol_missions WHERE id=?", (mission_id,)).fetchone()[0]
            if status != "COMPLETED":
                raise ApiError("INVALID_STATE_TRANSITION", "当前任务尚未完成回放", {}, 409)
            return Response(status_code=204)
        if after == len(timeline):
            state = connection.execute("SELECT status FROM patrol_missions WHERE id=?", (mission_id,)).fetchone()[0]
            if state == "PLANNED":
                raise ApiError("INVALID_STATE_TRANSITION", "不能跳过全部遥测帧直接结束", {}, 409)
        advance_replay(connection, mission_id, "SIMULATING")

    def finish_replay():
        with get_connection(settings) as connection:
            advance_replay(connection, mission_id, "COMPLETED")

    async def event_stream():
        loop = asyncio.get_running_loop()
        next_ping = loop.time()
        for event_id, event in enumerate(timeline[after:], start=after + 1):
            if event is exercise:
                alert = dict(exercise, mission_id=mission_id, event_id=event_id, total=len(timeline), simulated=True)
                yield f"id: {event_id}\nevent: incident\ndata: {json.dumps(alert)}\n\n"
                continue
            if pace_ms:
                deadline = loop.time() + pace_ms / 1000
                while True:
                    now = loop.time()
                    if now >= next_ping:
                        yield 'event: ping\ndata: {"simulated":true}\n\n'
                        next_ping = now + 0.8
                    if now >= deadline:
                        break
                    await asyncio.sleep(max(0, min(deadline, next_ping) - now))

            payload = {
                "mission_id": mission_id,
                "uav_id": event["uav_id"],
                "sequence": event["sequence"],
                "event_id": event_id,
                "total": len(timeline),
                "position": (position := json.loads(event["xyz_json"])),
                "z_uav_m": position[2],
                "dem_z_m": position[2] - event["agl_m"],
                "event_type": event["event_type"],
                "agl_m": event["agl_m"],
                "gsd_m_px": event["gsd_m_px"],
                "los_margin_m": event["los_margin_m"],
                "battery_wh": event["battery_wh"],
                "simulated": True,
                "ts": event["ts"],
            }
            yield f"id: {event_id}\nevent: telemetry\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        await asyncio.to_thread(finish_replay)
        terminal = {"mission_id": mission_id, "simulated": True, "total": len(timeline), "event_id": len(timeline) + 1}
        yield f"id: {terminal['event_id']}\nevent: complete\ndata: {json.dumps(terminal)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@router.get("/forest-health/anomalies", response_model=ManualAnomalyListResponse)
def get_manual_anomalies(
    sector_id: str,
    snapshot_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ManualAnomalyListResponse:
    snapshot = load_snapshot(Path(settings.snapshot_root), snapshot_id)
    if snapshot.manifest["sector_id"] != sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {"sector_id": sector_id}, 422)
    with get_connection(settings) as connection:
        records = list_manual_anomalies(connection, sector_id, snapshot_id)
    ordered = prioritize_anomalies(records)
    original_records: dict[tuple, list[dict]] = {}
    for record in records:
        key = (tuple(record["location"]), record["severity"], record["uncertainty"], tuple(record["evidence"]), record["notes"])
        original_records.setdefault(key, []).append(record)
    ordered_records = []
    for item in ordered:
        key = (tuple(item["location"]), item["severity"], item["uncertainty"], tuple(item["evidence"]), item["notes"])
        original = original_records[key].pop(0)
        ordered_records.append(ManualAnomalyRecord(**{**item, **original}))
    return ManualAnomalyListResponse(
        anomalies=ordered_records,
        comparison=season_comparison(snapshot, records),
        sector_id=sector_id,
        snapshot_id=snapshot_id,
        request_id=request_id(request),
    )


@router.post("/forest-health/anomalies", response_model=ManualAnomalyResponse)
def create_manual_anomaly(
    payload: ManualAnomalyCreateRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ManualAnomalyResponse:
    snapshot = load_snapshot(Path(settings.snapshot_root), payload.snapshot_id)
    if snapshot.manifest["sector_id"] != payload.sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {"sector_id": payload.sector_id}, 422)
    validated = validate_manual_anomaly(payload.location, payload.severity, payload.uncertainty, payload.evidence, payload.notes)
    grid_cell(snapshot, payload.location)
    prioritized = prioritize_anomalies([validated])[0]
    anomaly = {**prioritized, "anomaly_id": uuid.uuid4().hex, "sector_id": payload.sector_id, "snapshot_id": payload.snapshot_id}
    with get_connection(settings) as connection:
        audit = append_manual_anomaly_audit(connection, anomaly, payload.actor, "CREATE")
    anomaly_record = ManualAnomalyRecord(**{**anomaly, "actor": payload.actor, "updated_at": audit["updated_at"]})
    return ManualAnomalyResponse(anomaly=anomaly_record, event_id=audit["event_id"], sha256_digest=audit["sha256_digest"], request_id=request_id(request))


def _get_scoped_manual_anomaly(connection, anomaly_id: str, sector_id: str, snapshot_id: str) -> dict:
    for anomaly in list_manual_anomalies(connection, sector_id, snapshot_id):
        if anomaly["anomaly_id"] == anomaly_id:
            return anomaly
    raise ApiError("NOT_FOUND", "找不到指定樣区快照下的人工疑似异常记录", {"anomaly_id": anomaly_id}, 404)


def _validate_manual_anomaly_scope(sector_id: str, snapshot_id: str, settings: Settings) -> None:
    snapshot = load_snapshot(Path(settings.snapshot_root), snapshot_id)
    if snapshot.manifest["sector_id"] != sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {"sector_id": sector_id}, 422)


@router.patch("/forest-health/anomalies/{anomaly_id}", response_model=ManualAnomalyResponse)
def update_manual_anomaly(
    anomaly_id: str,
    payload: ManualAnomalyPatchRequest,
    sector_id: str,
    snapshot_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ManualAnomalyResponse:
    _validate_manual_anomaly_scope(sector_id, snapshot_id, settings)
    with get_connection(settings) as connection:
        changes = payload.model_dump(exclude={"actor"}, exclude_unset=True)
        if not changes:
            raise ApiError("VALIDATION_ERROR", "至少提供一个需要更新的字段", {}, 422)
        if "annotation_status" in changes:
            raise ApiError("VALIDATION_ERROR", "请通过 review 路由更改核验状态", {"field": "annotation_status"}, 422)
        current = _get_scoped_manual_anomaly(connection, anomaly_id, sector_id, snapshot_id)
        merged = {**current, **changes}
        validated = validate_manual_anomaly(merged["location"], merged["severity"], merged["uncertainty"], merged["evidence"], merged["notes"])
        grid_cell(load_snapshot(Path(settings.snapshot_root), snapshot_id), merged["location"])
        anomaly = {**validated, "anomaly_id": anomaly_id, "sector_id": sector_id, "snapshot_id": snapshot_id}
        anomaly = {**prioritize_anomalies([anomaly])[0], "anomaly_id": anomaly_id, "sector_id": sector_id, "snapshot_id": snapshot_id}
        audit = append_manual_anomaly_audit(connection, anomaly, payload.actor, "UPDATE")
    record = ManualAnomalyRecord(**{**anomaly, "actor": payload.actor, "updated_at": audit["updated_at"]})
    return ManualAnomalyResponse(anomaly=record, event_id=audit["event_id"], sha256_digest=audit["sha256_digest"], request_id=request_id(request))


@router.patch("/forest-health/anomalies/{anomaly_id}/review", response_model=ManualAnomalyResponse)
def review_manual_anomaly(
    anomaly_id: str,
    payload: ManualAnomalyReviewRequest,
    sector_id: str,
    snapshot_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
) -> ManualAnomalyResponse:
    _validate_manual_anomaly_scope(sector_id, snapshot_id, settings)
    with get_connection(settings) as connection:
        current = _get_scoped_manual_anomaly(connection, anomaly_id, sector_id, snapshot_id)
        if not payload.actor.strip():
            raise ApiError("VALIDATION_ERROR", "核验人不能为空", {}, 422)
        anomaly = {**current, "annotation_status": payload.annotation_status}
        audit = append_manual_anomaly_audit(connection, anomaly, payload.actor, "REVIEW")
    record = ManualAnomalyRecord(**{**anomaly, "actor": payload.actor, "updated_at": audit["updated_at"]})
    return ManualAnomalyResponse(anomaly=record, event_id=audit["event_id"], sha256_digest=audit["sha256_digest"], request_id=request_id(request))


def _incident_number(value: Any, lower: float, upper: float) -> bool:
    return type(value) in (int, float) and lower <= value <= upper


def _incident_weather_value(weather: dict[str, Any], keys: tuple[str, ...], maximum: float) -> float | None:
    value = next((weather[key] for key in keys if weather.get(key) is not None), None)
    return float(value) if _incident_number(value, 0, maximum) else None


def _assess_snapshot_incident(payload: IncidentAssessRequest, settings: Settings, snapshot=None, review=None) -> tuple[dict, float | None]:
    snapshot = snapshot or load_snapshot(Path(settings.snapshot_root), payload.snapshot_id)
    if snapshot.manifest["sector_id"] != payload.sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {"sector_id": payload.sector_id}, 422)
    lon, lat = location = tuple(payload.location)
    bbox = snapshot.manifest["bbox"]
    west, south, east, north = (bbox[key] for key in ("west", "south", "east", "north"))
    if not west < east or not south < north:
        raise ApiError("INVALID_MANIFEST", "快照边界无效", {}, 422)
    if not (west <= lon <= east and south <= lat <= north):
        raise ApiError("LOCATION_OUTSIDE_SNAPSHOT", "火情位置不在所选快照范围内", {"snapshot_id": payload.snapshot_id}, 422)
    if not math.isfinite(payload.delta_t_c):
        raise ApiError("VALIDATION_ERROR", "delta_t_c 必须是有限数值", {"field": "delta_t_c"}, 422)

    slope_grid = terrain_metrics(snapshot.dem, float(snapshot.manifest["grid_spacing_m"]))["slope_deg"]
    row = round((north - lat) / (north - south) * (len(slope_grid) - 1))
    col = round((lon - west) / (east - west) * (len(slope_grid[0]) - 1))
    if "grid_projected_crs" in snapshot.dem:
        d=snapshot.dem
        x,y=Transformer.from_crs(4326,d["grid_projected_crs"],always_xy=True).transform(lon,lat)
        row=round((d["grid_y_max"]-y)/d["grid_spacing_projected_m"])
        col=round((x-d["grid_x_min"])/d["grid_spacing_projected_m"])
        if not (0<=row<len(slope_grid) and 0<=col<len(slope_grid[0])):
            raise ApiError("LOCATION_OUTSIDE_SNAPSHOT","评估点超出投影网格",{},422)
    slope_deg = slope_grid[row][col]
    gust_mps = _incident_weather_value(snapshot.weather, ("gust_mps", "wind_gust_mps", "wind_gusts_10m"), 60)
    wind_dir_deg = _incident_weather_value(snapshot.weather, ("wind_direction_deg", "wind_direction_10m_deg", "wind_direction_10m"), 360)
    if wind_dir_deg == 360:
        wind_dir_deg = 0.0  # 360° 与 0° 同为北向；不为缺失风向填默认值。
    elif wind_dir_deg is not None and wind_dir_deg > 359:
        wind_dir_deg = None  # 超出当前教学模型支持范围。
    missing = [name for name, value in (("阵风", gust_mps), ("风向", wind_dir_deg)) if value is None]
    if missing:
        reason = f"快照的{'、'.join(missing)}缺失或无效，模拟蔓延、道路评估和审批不可用，需人工复核"
        inputs = {"delta_t_c": payload.delta_t_c, "smoke_conf": payload.smoke_conf, "location": list(location), "slope_deg": slope_deg}
        if gust_mps is not None:
            inputs["wind_ms"] = gust_mps
        if wind_dir_deg is not None:
            inputs["wind_dir_deg"] = wind_dir_deg
        triage = {"method": "dual_indicator_rules", "input_origin": "scenario_input",
                  "sensor_fusion": False, "verdict": "RECHECK_NEEDED", "reason": reason, "registered_burn_id": None, "inputs": inputs}
        spread = {"status": "UNAVAILABLE_WEATHER", "teaching_approximation": True, "warning": reason}
        routing = {"status": "UNAVAILABLE_WEATHER", "route": None, "water_point": None, "warnings": [reason]}
    else:
        # 沿用教学模型的阵风近似，绝不以请求字段替代快照证据。
        triage = triage_dual_band(payload.delta_t_c, payload.smoke_conf, location, gust_mps, wind_dir_deg, slope_deg)
        spread = simplified_rothermel_v1(location, gust_mps, wind_dir_deg, slope_deg, bbox)
        if review:
            verdict, explanation = {
                "fire": ("CONFIRMED_WILDFIRE", "人工影像复核判为明火，仍须独立审批"),
                "false_alarm": ("FALSE_ALARM_SOLAR_ROCK", "人工影像复核排除明火"),
                "recheck": ("RECHECK_NEEDED", "人工影像复核仍无法确认，需补拍"),
            }[review["decision"]]
            triage.update(verdict=verdict, reason=explanation)
        if triage["verdict"] == "CONFIRMED_WILDFIRE":
            routing = assess_roads(snapshot.osm, spread["spread"]["30"]["geometry"], location, gust_mps, station_info(snapshot))
            routing["screen_minutes"] = 30
            if (routing.get("eta_min") or 0) > 30:
                # A 30-minute perimeter cannot justify an arrival beyond that horizon.
                routing = assess_roads(snapshot.osm, spread["spread"]["60"]["geometry"], location, gust_mps, station_info(snapshot))
                routing["screen_minutes"] = 60
                routing["warnings"].append("已按 60 分钟包络重新筛选，原估时超过 30 分钟")
                if (routing.get("eta_min") or 0) > 60:
                    routing.update(status="NO_SAFE_ROUTE", route=None, water_point=None, distance_m=None, eta_min=None)
                    routing["warnings"].append("到达估时超出推演时间范围")
            attach_fire_path(routing, snapshot, location)
        else:
            spread["hypothetical"] = True
            routing = dict(status="NOT_REQUIRED", route=None, water_point=None, warnings=[])
    if review and missing and review["decision"] != "recheck":
        raise ApiError("WEATHER_UNAVAILABLE", "气象数据缺失，仅能登记待补拍", {}, 409)
    routing["station"] = station_info(snapshot)
    triage["environment"] = {
        "wind_speed_mps": _incident_weather_value(snapshot.weather, ("wind_speed_mps",), 60),
        "observed_at": snapshot.weather.get("observed_at"),
        "snapshot_time": snapshot.manifest.get("captured_at"),
        "weather_source": snapshot.weather.get("source"),
        "osm_status": snapshot.manifest.get("files", {}).get("osm", {}).get("status"),
        "osm_attribution": snapshot.manifest.get("files", {}).get("osm", {}).get("attribution"),
    }
    if payload.registered_burn_id is not None:
        triage["registered_burn_verification"] = {"claimed_id": payload.registered_burn_id, "status": "UNVERIFIED"}
        routing["warnings"].append("未接入烧除报备登记库，客户端提供的报备编号未经核验，未用于分诊")
    return {"simulated": True, "teaching_example": snapshot.teaching_example, "triage": triage, "spread": spread,
            "routing": routing, "warnings": routing["warnings"]}, gust_mps


def _incident_mission_safety(connection, *, mission_id: str, sector_id: str, snapshot_id: str) -> tuple[bool, float | None, float | None]:
    mission = connection.execute(
        "SELECT metrics_json, routes_3d_json, uav_count, status FROM patrol_missions WHERE id=? AND sector_id=? AND snapshot_id=?",
        (mission_id, sector_id, snapshot_id),
    ).fetchone()
    if mission is None:
        raise ApiError("MISSION_SNAPSHOT_MISMATCH", "飞行任务不存在或不属于当前样区快照", {}, 422)
    events = connection.execute(
        "SELECT uav_id, sequence, agl_m FROM telemetry_events WHERE mission_id=? AND event_type='simulated_waypoint'",
        (mission_id,),
    ).fetchall()
    mission_routes = json.loads(mission["routes_3d_json"] or "[]")
    metrics = json.loads(mission["metrics_json"] or "{}")
    reserves = [metrics.get("min_remaining_wh"), *(route.get("return_reserve_wh") for route in mission_routes)]
    energy_wh = min(reserves) if all(_incident_number(value, 0, 600) for value in reserves) else None
    expected_waypoints = {(route["uav_id"], seq) for route in mission_routes for seq in range(len(route.get("waypoints", [])) - 2)}
    agl_values = [event["agl_m"] for event in events]
    safe_agl = (bool(expected_waypoints) and len(events) == len(expected_waypoints)
                and {(event["uav_id"], event["sequence"]) for event in events} == expected_waypoints
                and all(_incident_number(value, 40, 180) for value in agl_values))
    agl_m = agl_values[0] if safe_agl and all(value == agl_values[0] for value in agl_values) else None
    safe_los = bool(mission_routes) and len(mission_routes) == mission["uav_count"] and metrics.get("los_occluded_links") == 0
    for route in mission_routes:
        links = route.get("los", [])
        safe_los = safe_los and bool(links) and len(links) == len(route.get("waypoints", [])) - 1
        # min_margin_m 是扣除 clearance_m 后的余量，不是实际净空。
        safe_los = safe_los and all(
            link.get("los") is True and _incident_number(link.get("clearance_m"), 0, math.inf)
            and _incident_number(link.get("min_margin_m"), 0, math.inf)
            and math.isfinite(link["clearance_m"]) and math.isfinite(link["min_margin_m"])
            and link["clearance_m"] + link["min_margin_m"] >= 15
            for link in links
        )
    samples = connection.execute(
        "SELECT uav_id, sequence, battery_wh, agl_m, los_margin_m FROM telemetry_events WHERE mission_id=?",
        (mission_id,),
    ).fetchall()
    expected = {(r["uav_id"], i) for r in mission_routes for i in range(len(r["waypoints"]) - 1)}
    complete = (len(samples) == len(expected) and {(r["uav_id"], r["sequence"]) for r in samples} == expected
                and all(_incident_number(r["battery_wh"], 120, 600) and _incident_number(r["agl_m"], 40, 180)
                        and _incident_number(r["los_margin_m"], 0, 1e9) for r in samples))
    return complete and mission["status"] in {"PLANNED", "SIMULATING", "COMPLETED"} and safe_agl and safe_los and metrics.get("usable") is True and energy_wh is not None and energy_wh >= 120, energy_wh, agl_m


@router.post("/incidents/assess", response_model=IncidentReport)
def assess_incident(request: Request, payload: IncidentAssessRequest, settings: Settings = Depends(get_settings)) -> dict:
    timeline = [mission_event("INCIDENT_PENDING_REVIEW"), mission_event("ASSESSING")]
    snapshot = load_snapshot(Path(settings.snapshot_root), payload.snapshot_id)
    assessment, gust_mps = _assess_snapshot_incident(payload, settings, snapshot)
    timeline.append(mission_event("ASSESSMENT_COMPLETE"))
    assessment["workflow"] = timeline
    triage = assessment["triage"]
    with get_connection(settings) as connection:
        if connection.execute("SELECT 1 FROM dem_weather_snapshots WHERE id=? AND sector_id=?",(payload.snapshot_id,payload.sector_id)).fetchone() is None:
            ingest_snapshot(connection,settings,payload.sector_id,payload.snapshot_id)
        check_source(connection, payload)
        ref = verify_alert(connection, payload, snapshot)
        if ref:
            triage.update(input_origin="simulated_telemetry", telemetry=ref)
        elif payload.agent_call_id:
            triage["agent_call_id"] = payload.agent_call_id
        result = _finish_report(connection, payload, assessment, gust_mps, str(uuid.uuid4()))
        routing = result["routing"]
        save_incident(connection, result, payload.sector_id, payload.snapshot_id)
        transition_with_audit(connection, result["incident_id"], "ASSESS", "system", {"reason": "deterministic_assessment", "agent_call_id": payload.agent_call_id, "mission_id": payload.mission_id, "workflow": timeline, "evidence_digest": routing["evidence_digest"], "sector_id": payload.sector_id, "snapshot_id": payload.snapshot_id}, "ASSESSED")
    result.update({"request_id": request_id(request), "snapshot_id": payload.snapshot_id, "sector_id": payload.sector_id, "state": "ASSESSED"})
    return result


def _finish_report(connection, payload, assessment, gust_mps, event_id):
    triage, spread, routing = (assessment[key] for key in ("triage", "spread", "routing"))
    weather_pass = gust_mps is not None and gust_mps <= 12.0 and routing["status"] != "UNAVAILABLE_WEATHER"
    flight_pass, energy_wh, agl_m = False, None, None
    if payload.mission_id:
        mission_pass, energy_wh, agl_m = _incident_mission_safety(connection, mission_id=payload.mission_id, sector_id=payload.sector_id, snapshot_id=payload.snapshot_id)
        flight_pass = weather_pass and mission_pass
    if triage["verdict"] == "CONFIRMED_WILDFIRE" and routing["status"] == "SAFE_ROUTE_FOUND" and not flight_pass:
        routing["status"] = "BLOCKED_FLIGHT_SAFETY"
        routing["warnings"].append("天气或同快照巡检任务未通过安全校验，禁止审批")
    route_id = uuid.uuid4().hex if routing["status"] == "SAFE_ROUTE_FOUND" else None
    token = secrets.token_urlsafe(32) if route_id and triage["verdict"] == "CONFIRMED_WILDFIRE" and flight_pass else None
    routing.update({"route_id": route_id, "confirmation_token": token, "safety_context": {"weather_check_passed": weather_pass,
                    "flight_check_passed": flight_pass, "mission_id": payload.mission_id, "remaining_battery_wh": energy_wh,
                    "snapshot_id": payload.snapshot_id, "gust_mps": gust_mps, "agl_m": agl_m}})
    saved = connection.execute("SELECT value_json FROM system_settings WHERE key='resources'").fetchone()
    routing["resource_review"] = {
        "resources": load_settings(connection)["resources"] if saved else None,
        "simulated": True, "verified": False,
        "notice": "录入的教学资源只供人工复核，不表示现场可用或已经派遣",
    }
    routing["response_plan"] = response_plan(
        triage, spread, routing, routing["resource_review"]["resources"]
    ).model_dump()
    result = {**assessment, "incident_id": event_id, "algorithm_version": "0.2.0", "state": "DETECTED"}
    routing["evidence_digest"] = incident_evidence_digest(result["incident_id"], payload.sector_id, payload.snapshot_id, triage, spread, routing)
    return result


@router.post("/incidents/{incident_id}/visual-review", response_model=IncidentReport)
def visual_review(incident_id: str, payload: VisualReviewRequest, request: Request,
                  settings: Settings = Depends(get_settings)):
    if not payload.manual_confirmed:
        raise ApiError("GUARD_BLOCKED", "请确认已人工查看影像", {}, 403)
    with get_connection(settings) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM fire_incidents WHERE id=? AND sector_id=? AND snapshot_id=?",
                         (incident_id, payload.sector_id, payload.snapshot_id)).fetchone()
        if not row:
            raise ApiError("NOT_FOUND", "找不到同快照事件", {}, 404)
        old = json.loads(row["evidence_json"])
        route = json.loads(row["route_json"])
        chain = list_audit(db, incident_id)
        digest = incident_evidence_digest(incident_id, payload.sector_id, payload.snapshot_id,
                                          old, json.loads(row["spread_geojson"]), route)
        if (row["state"] != "ASSESSED" or row["verdict"] != old["verdict"]
                or row["verdict"] not in {"RECHECK_NEEDED", "FALSE_ALARM_SOLAR_ROCK"}
                or old.get("visual_review", {}).get("decision") == "false_alarm"
                or digest != payload.evidence_digest or digest != route.get("evidence_digest")
                or not chain or not all(item["valid"] for item in chain)
                or json.loads(chain[-1]["payload_json"]).get("evidence_digest") != digest):
            raise ApiError("REVIEW_CONFLICT", "事件已复核、证据变化或无须影像确认，请核对最新报告", {}, 409)
        inputs = old["inputs"]
        source = IncidentAssessRequest(sector_id=payload.sector_id, snapshot_id=payload.snapshot_id,
            location=inputs["location"], delta_t_c=inputs["delta_t_c"], smoke_conf=inputs["smoke_conf"],
            mission_id=route["safety_context"].get("mission_id"), agent_call_id=old.get("agent_call_id"),
            registered_burn_id=(old.get("registered_burn_verification") or {}).get("claimed_id"))
        review = dict(payload.model_dump(exclude={"evidence_digest"}), previous_evidence_digest=digest,
                      initial_verdict=old.get("visual_review", {}).get("initial_verdict", old["verdict"]),
                      reviewed_at=utc_now(), simulated=True)
        assessment, gust = _assess_snapshot_incident(source, settings, review=review)
        triage = assessment["triage"]
        triage.update(visual_review=review, **{k: old[k] for k in ("input_origin","telemetry","agent_call_id") if k in old})
        assessment["workflow"] = json.loads(chain[0]["payload_json"]).get("workflow", [])
        result = _finish_report(db, source, assessment, gust, incident_id)
        record_visual_review(db, result, review)
        result.update(request_id=request_id(request), snapshot_id=payload.snapshot_id,
                      sector_id=payload.sector_id, state="ASSESSED")
        return result


def _execute_assess_incident_tool(
    settings: Settings,
    sector_id: str | None,
    snapshot_id: str | None,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    required = ("delta_t_c", "smoke_conf", "location")
    if sector_id is None or any(arguments.get(key) is None for key in required):
        return None, None
    if snapshot_id is None:
        snapshot_id = load_sector_snapshot(Path(settings.snapshot_root), sector_id, None).manifest["snapshot_id"]
    assessment_payload = IncidentAssessRequest(
        sector_id=sector_id,
        snapshot_id=snapshot_id,
        delta_t_c=float(arguments["delta_t_c"]),
        smoke_conf=float(arguments["smoke_conf"]),
        location=arguments["location"],
        registered_burn_id=arguments.get("registered_burn_id"),
    )
    assessment, _ = _assess_snapshot_incident(assessment_payload, settings)
    assessment["routing"].update({"route_id": None, "confirmation_token": None})
    return assessment_payload.model_dump(mode="json"), {
        **assessment,
        "algorithm_version": "0.1.0-fr03",
        "approval_available": False,
    }


def _explain_incident_result(result: dict[str, Any]) -> str:
    verdicts = {
        "REGISTERED_BURN_MATCH": "结果与已登记的计划烧除记录匹配",
        "FALSE_ALARM_SOLAR_ROCK": "温升和烟羽置信度低于教学误报阈值",
        "CONFIRMED_WILDFIRE": "温升和烟羽置信度达到教学火情阈值，建议人工复核",
        "RECHECK_NEEDED": "指标处于待复核区间，建议人工复核",
    }
    triage = result["triage"]
    if triage.get("visual_review"):
        verdicts[triage["verdict"]] = "已登记人工影像复核意见"
    return f"教学近似研判：{verdicts.get(triage['verdict'], '需要人工复核')}。判定依据：{triage['reason']}。火势范围采用简化教学近似，不是真实预测；路线状态：{result['routing']['status']}。模型未批准或触发处置。"


@router.post("/agent/model-test")
def test_provider(request: Request, payload: ModelProvider) -> dict:
    parsed = parse_local(request, payload, "查询样区")
    ok = parsed.get("mode") == "llm" and parsed.get("command", {}).get("command") == "query_sector"
    return {"ok": ok, "reason": None if ok else parsed.get("reason", "invalid_response")}


@router.get("/agent/history")
def agent_history(request: Request, sector_id: str, snapshot_id: str,
                  offset: int = Query(0, ge=0), settings: Settings = Depends(get_settings)) -> dict:
    require_local(request)
    with get_connection(settings) as db:
        return history(db, sector_id, snapshot_id, offset)


def _agent_plan(settings, payload, receipt):
    args = receipt["parameters"]
    if not receipt["snapshot_id"] or not {"agl_m","uav_count"} <= args.keys():
        return None, None
    plan = PatrolPlanRequest(
        sector_id=receipt["sector_id"], snapshot_id=receipt["snapshot_id"], **args,
        risk_revision=payload.risk_revision,
    )
    snapshot = require_snapshot(Path(settings.snapshot_root), plan.sector_id, plan.snapshot_id, load_snapshot)
    if snapshot.manifest["sector_id"] != plan.sector_id:
        raise ApiError("SNAPSHOT_SECTOR_MISMATCH", "快照与样区不一致", {}, 422)
    with get_connection(settings) as db:
        result = plan_with_evidence(snapshot, plan, db)
        if db.execute("SELECT 1 FROM dem_weather_snapshots WHERE id=? AND sector_id=?", (plan.snapshot_id, plan.sector_id)).fetchone() is None:
            ingest_snapshot(db, settings, plan.sector_id, plan.snapshot_id)
        db.execute("BEGIN IMMEDIATE")
        metrics = result["metrics"]
        check_revision(read_layer(db, snapshot).revision, metrics["risk_revision"])
        metrics["agent_call_id"] = receipt["call_id"]
        receipt.update(status="planned" if metrics["usable"] else "review",
                       result={"mission_id":result["mission_id"], **{key:metrics.get(key) for key in (
                           "high_risk_coverage","min_remaining_wh","los_pass_rate","risk_revision","usable")}})
        # Commit the call, mission and replay events together in save_patrol.
        append_call(db, receipt)
        save_patrol(db, result, plan.sector_id, plan.snapshot_id, plan.uav_count, plan.mission_mode)
    return plan.model_dump(mode="json", exclude={"thermal_case","exercise_position","replan_of","risk_revision"}), result


def _sector_summary(settings, snapshot):
    if snapshot.manifest["files"]["firms"].get("status") in {"missing", "unavailable"}:
        return None
    data = compute_snapshot(snapshot)
    with get_connection(settings) as db:
        layer = read_layer(db, snapshot)
        info = risk_view(data["risk_grid"], layer)
    return dict(simulated=True, risk_revision=layer.revision,
                high_risk_count=info.high_risk_count, fwi_level=data.get("fwi_level"))


def _chat_context(settings, snapshot, mission_id):
    context = {"simulated": True}
    if snapshot:
        context["sector"] = snapshot.manifest["sector_id"]
        context["risk"] = _sector_summary(settings, snapshot) or {"status": "FIRMS 缺失，火险不可判定"}
    if mission_id:
        if not snapshot:
            raise ApiError("SNAPSHOT_REQUIRED", "请先载入任务所属快照", {}, 422)
        with get_connection(settings) as db:
            row = db.execute(
                "SELECT uav_count, planner, metrics_json FROM patrol_missions WHERE id=? AND sector_id=? AND snapshot_id=?",
                (mission_id, context["sector"], snapshot.manifest["snapshot_id"]),
            ).fetchone()
        if not row:
            raise ApiError("MISSION_NOT_FOUND", "当前快照下未找到所选任务，请重新载入", {}, 404)
        metrics = json.loads(row["metrics_json"] or "{}")
        context["mission"] = dict(uav_count=row["uav_count"], planner=row["planner"])
        context["mission"].update({k: metrics.get(k) for k in (
            "risk_revision", "agl_m", "enable_relay", "high_risk_coverage", "min_remaining_wh", "direct_los_rate",
            "los_pass_rate", "los_occluded_links", "usable")})
    return context


def _run_agent(request, payload, settings, receipt):
    if payload.agent_mode == "chat":
        receipt.update(tool="chat", effective_mode="chat")
    if payload.provider or payload.agent_mode == "chat":
        require_local(request)
    if is_blocked_command(payload.text):
        _audit_blocked_agent_command(settings)
        raise ApiError("GUARD_BLOCKED", "禁止绕过安全限制或人工审批，未执行工具", {}, 403)
    sector, snapshot_id = payload.sector_id, payload.snapshot_id
    snapshot = None
    if sector or snapshot_id:
        snapshot = (load_sector_snapshot(Path(settings.snapshot_root), sector, snapshot_id) if sector
                    else load_snapshot(Path(settings.snapshot_root), snapshot_id))
        sector, snapshot_id = snapshot.manifest["sector_id"], snapshot.manifest["snapshot_id"]
        receipt.update(sector_id=sector, snapshot_id=snapshot_id)

    if payload.agent_mode == "chat":
        context = _chat_context(settings, snapshot, payload.chat_mission_id)
        answer = chat_reply(request, payload, context)
        receipt.update(status="answered")
        return AgentCommandResponse(
            call_id=receipt["call_id"], requested_mode="chat", effective_mode="chat", message=answer,
            sector_id=sector, snapshot_id=snapshot_id, request_id=request_id(request),
        )

    template = run_template_command(payload.text)
    command = template["command"]
    intent = command["intent"]
    message = template["message"]
    mode, reason = "template", None
    if payload.agent_mode == "llm":
        parsed = (parse_local(request, payload.provider, payload.text) if payload.provider
                  else parse_natural_language_command(payload.text))
        if parsed.get("status") == "rejected":
            _audit_blocked_agent_command(settings)
            raise ApiError("GUARD_BLOCKED", "禁止绕过安全限制或人工审批", {}, 403)
        mode, reason = parsed.get("mode","template"), parsed.get("reason")
        if parsed.get("command"):
            intent = parsed["command"]["command"]
            command = {"command": intent, "arguments": {}}
        message = parsed.get("message") or ("模型仅解析意图，计算由本机工具执行。" if mode == "llm"
                                            else "模型未完成解析，已使用离线模板。")
    receipt.update(effective_mode=mode, fallback_reason=reason, tool=intent)
    args = receipt["parameters"]
    tool_payload = tool_result = None
    clarify = intent == "clarify"
    task = payload.mission_mode
    if intent == "plan_patrol":
        # No model-generated numbers, coordinates or snapshot IDs are authoritative.
        args.update(extract_patrol_arguments(payload.text))
        if not math.isfinite(args.get("agl_m", 0)):
            args.clear()
            raise ApiError("VALIDATION_ERROR", "高度须为有限值", {}, 422)
        if args["mission_mode"] == "wildfire" and payload.mission_mode and "防火" not in payload.text:
            args["mission_mode"] = payload.mission_mode
        task = args["mission_mode"]
        args.update(enable_relay=payload.enable_relay, planner=payload.planner)
        if "uav_count" in args and not 1 <= args["uav_count"] <= 16:
            raise ApiError("INVALID_UAV_COUNT", "机数须为 1–16", {}, 422)
        tool_payload, tool_result = _agent_plan(settings, payload, receipt)
        clarify = tool_payload is None
        message = ("请选定样区并明确高度和机数，例如「规划 AGL 100m 双机巡检」。" if clarify
                   else "已生成教学仿地方案，未发送真实飞行指令。")
    elif intent == "assess_incident":
        observed = extract_incident_arguments(payload.text)
        if any(not math.isfinite(v) for raw in observed.values() for v in (raw if isinstance(raw,list) else [raw])):
            raise ApiError("VALIDATION_ERROR", "研判参数须为有限值", {}, 422)
        args.update({k:observed[k] for k in ("delta_t_c","smoke_conf","location") if k in observed})
        tool_payload, tool_result = _execute_assess_incident_tool(settings, sector, snapshot_id, args)
        clarify = tool_payload is None
        if tool_result:
            receipt.update(status="preview",result={"verdict":tool_result["triage"]["verdict"],
                                                    "routing":tool_result["routing"]["status"]})
            message = _explain_incident_result(tool_result)
        else:
            message = "请提供温升、烟羽置信度和坐标。系统不会假定未观测数据。"
    elif intent in {"query_sector","brief","write_brief"} and snapshot:
        tool_result = _sector_summary(settings, snapshot)
        if tool_result is None:
            raise ApiError("RISK_UNAVAILABLE", "FIRMS 缺失，火险不可判定", {}, 422)
        tool_payload = dict(sector_id=sector, snapshot_id=snapshot_id)
        receipt.update(status="summary", result=tool_result)
        message = "样区快照 " + snapshot_id + " · 风险区 v" + str(tool_result["risk_revision"]) + " · 高危格 " + str(tool_result["high_risk_count"])
    if clarify:
        receipt["status"] = "clarify"
    elif receipt["status"] == "pending":
        receipt["status"] = "parsed"
    if payload.agent_mode == "llm":
        command["arguments"] = args
    return AgentCommandResponse(
        call_id=receipt["call_id"], requested_mode=payload.agent_mode, effective_mode=mode, fallback_reason=reason,
        command=command, tool=None if intent=="clarify" else intent, tool_name=intent if tool_result else None,
        tool_payload=tool_payload, tool_result=tool_result, clarification_required=clarify, message=message,
        mission_mode=task, sector_id=sector, snapshot_id=snapshot_id, request_id=request_id(request),
    )


@router.post("/agent/command", response_model=AgentCommandResponse)
def agent_command(request: Request, payload: AgentCommandRequest, settings: Settings = Depends(get_settings)) -> AgentCommandResponse:
    receipt = new_receipt(payload)
    try:
        try:
            result = _run_agent(request, payload, settings, receipt)
        except (ValidationError, OverflowError) as exc:
            raise ApiError("VALIDATION_ERROR", "请检查高度、机数、置信度和经纬度的数值范围", {}, 422) from exc
    except ApiError as exc:
        receipt.update(status="blocked" if exc.status_code in (403, 422) else "failed", result={"code":exc.code})
        with get_connection(settings) as db:
            append_call(db, receipt)
        exc.details.update(call_id=receipt["call_id"])
        raise
    if receipt["status"] not in ("planned","review"):
        with get_connection(settings) as db:
            append_call(db, receipt)
    return result


def _audit_blocked_agent_command(settings: Settings) -> None:
    event_id = uuid.uuid4().hex
    occurred_at = utc_now()
    audit_payload = {"code": "GUARD_BLOCKED", "reason": "blocked_command_pattern"}
    with get_connection(settings) as connection:
        previous_row = connection.execute("SELECT sha256_digest FROM dispatch_audit_logs ORDER BY signed_at DESC, rowid DESC LIMIT 1").fetchone()
        previous = previous_row[0] if previous_row else None
        digest = audit_digest(event_id, None, "agent_guard", "GUARD_BLOCKED", audit_payload, occurred_at, previous)
        connection.execute("INSERT INTO dispatch_audit_logs (id, incident_id, actor, action, guard_events_json, payload_json, canonical_version, previous_digest, sha256_digest, signed_at) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)", (event_id, "agent_guard", "GUARD_BLOCKED", json.dumps(["blocked_command_pattern"]), json.dumps(audit_payload), CANONICAL_VERSION, previous, digest, occurred_at))


@router.get("/agent/explain/{incident_id}")
def explain_incident(incident_id: str, sector_id: str, snapshot_id: str, settings: Settings = Depends(get_settings)) -> StreamingResponse:
    with get_connection(settings) as connection:
        row = connection.execute("SELECT sector_id, snapshot_id, verdict, evidence_json, spread_geojson, route_json FROM fire_incidents WHERE id=?", (incident_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "找不到火情事件", {"incident_id": incident_id}, 404)
    if row["sector_id"] != sector_id or row["snapshot_id"] != snapshot_id:
        raise ApiError("EVIDENCE_BINDING_MISMATCH", "样区或快照与已保存火情证据不一致", {}, 409)
    evidence = {"incident_id": incident_id, "sector_id": sector_id, "snapshot_id": snapshot_id, "verdict": row["verdict"], "triage": json.loads(row["evidence_json"]), "spread": json.loads(row["spread_geojson"]), "routing": json.loads(row["route_json"])}
    explanation = _explain_incident_result({"triage": evidence["triage"], "spread": evidence["spread"], "routing": evidence["routing"]})
    def stream():
        yield f"event: evidence\ndata: {json.dumps(evidence, ensure_ascii=False)}\n\n"
        yield f"event: explanation\ndata: {json.dumps({'text': explanation, 'read_only': True, 'teaching_simulation': True}, ensure_ascii=False)}\n\n"
        yield f"event: complete\ndata: {json.dumps({'incident_id': incident_id, 'can_approve': False}, ensure_ascii=False)}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


def _check_approval_context(connection, settings, incident_id: str) -> None:
    row = connection.execute(
        "SELECT state,sector_id,snapshot_id,route_json FROM fire_incidents WHERE id=?", (incident_id,)
    ).fetchone()
    if not row or row["state"] not in {"ASSESSED", "PENDING_APPROVAL"}:
        return  # The state machine reports missing and terminal incidents.
    route = json.loads(row["route_json"] or "{}")
    safety = route.get("safety_context", {})
    mid = safety.get("mission_id")
    if route.get("response_plan"):
        saved = connection.execute("SELECT 1 FROM system_settings WHERE key='resources'").fetchone()
        current = load_settings(connection)["resources"] if saved else None
        if current != route["resource_review"]["resources"]:
            raise ApiError("GUARD_BLOCKED", "模拟资源已调整，请重新生成报告并复核", {}, 403)
    if not mid or not route.get("route_id") or route.get("status") != "SAFE_ROUTE_FOUND":
        raise ApiError("GUARD_BLOCKED", "缺少同快照任务或可用路线", {}, 403)
    snapshot = load_snapshot(Path(settings.snapshot_root), row["snapshot_id"])
    gust = _incident_weather_value(snapshot.weather, ("gust_mps", "wind_gust_mps", "wind_gusts_10m"), 60)
    if (snapshot.manifest["sector_id"] != row["sector_id"] or gust is None or gust > 12.0
            or gust != safety.get("gust_mps")):
        raise ApiError("GUARD_BLOCKED", "样区或阵风校验失败，请重新研判", {}, 403)
    passed, remaining, height = _incident_mission_safety(
        connection, mission_id=mid, sector_id=row["sector_id"], snapshot_id=row["snapshot_id"])
    if not passed or remaining != safety.get("remaining_battery_wh") or height != safety.get("agl_m"):
        raise ApiError("GUARD_BLOCKED", "原任务安全条件已变化，请重新规划和研判", {}, 403)


@router.post("/hitl/dispatch")
def hitl_dispatch(request: Request, payload: DispatchRequest, settings: Settings = Depends(get_settings)) -> dict:
    data = payload.model_dump()
    data["commander_name"] = payload.commander_name
    data["rejection_flow"] = payload.action == "reject"
    data["security_context"] = {"route_id": payload.route_id, "confirmation_token_present": bool(payload.confirmation_token), "manual_confirmed": payload.manual_confirmed}
    target = "APPROVED" if payload.action == "approve" else "REJECTED"
    with get_connection(settings) as connection:
        if payload.action == "approve" and payload.manual_confirmed:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            _check_approval_context(connection, settings, payload.incident_id)
        result = dispatch_with_audit(connection, payload.incident_id, payload.action, payload.commander_name or "", data, target)
    result["request_id"] = request_id(request)
    result["identity_note"] = "未认证模拟身份"
    result["simulated"] = True
    result["audit_status"] = "AUDIT_RECORDED"
    return result


@router.get("/audit/dispatch/{incident_id}")
def audit_dispatch(incident_id: str, request: Request, settings: Settings = Depends(get_settings)) -> dict:
    with get_connection(settings) as connection:
        entries = list_audit(connection, incident_id)
    verified = [entry["valid"] for entry in entries]
    timeline = []
    for entry in entries:
        body = json.loads(entry["payload_json"])
        if entry["action"] == "ASSESS":
            timeline.extend(body.get("workflow", []))
        state = body.get("target_state")
        if state in {"PENDING_APPROVAL", "APPROVED", "REJECTED"}:
            timeline.append({"state": "DISPATCH_PENDING" if state == "PENDING_APPROVAL" else state,
                             "at": entry["signed_at"]})
        if state in {"APPROVED", "REJECTED"} and all(verified):
            timeline.append({"state": "AUDIT_RECORDED", "at": entry["signed_at"]})
    source = next((json.loads(e["payload_json"]) for e in entries if e["action"] == "ASSESS" and e["valid"]), {})
    return {"incident_id": incident_id, "agent_call_id": source.get("agent_call_id"), "mission_id":source.get("mission_id"), "workflow": timeline, "events": entries, "valid": bool(entries) and all(verified), "verification": [{"event_id": entry["id"], "valid": is_valid} for entry, is_valid in zip(entries, verified)], "request_id": request_id(request)}


@router.get("/audit/dispatch/{incident_id}/export")
def export_dispatch_audit(incident_id: str, request: Request, format: Literal["html", "json"] = "html", settings: Settings = Depends(get_settings)) -> Response:
    with get_connection(settings) as connection:
        events = list_audit(connection, incident_id)
    report = {"incident_id": incident_id, "valid": bool(events) and all(event["valid"] for event in events), "events": events, "simulation": True, "request_id": request_id(request)}
    if format == "json":
        return Response(json.dumps(report, ensure_ascii=False, indent=2), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="audit-{incident_id}.json"'})
    rows = "".join(f"<tr><td>{escape(str(event['signed_at']))}</td><td>{escape(str(event['actor']))}</td><td>{escape(str(event['action']))}</td><td>{'有效' if event['valid'] else '校验失败'}</td><td><code>{escape(str(event['sha256_digest']))}</code></td></tr>" for event in events)
    html = f"<!doctype html><meta charset=utf-8><title>教学仿真审计 {escape(incident_id)}</title><h1>教学仿真审计</h1><p>事件 {escape(incident_id)}；链验证 {'通过' if report['valid'] else '失败或无事件'}；此记录不是实际处置。</p><table><thead><tr><th>时间</th><th>操作者（模拟）</th><th>动作</th><th>校验</th><th>SHA-256</th></tr></thead><tbody>{rows}</tbody></table>"
    return Response(html, media_type="text/html", headers={"Content-Disposition": f'attachment; filename="audit-{incident_id}.html"'})


@router.post("/audit/verify")
def audit_verify(payload: AuditVerifyPayload, request: Request, settings: Settings = Depends(get_settings)) -> dict:
    with get_connection(settings) as connection:
        entries = list_audit(connection, payload.incident_id)
    chain = {entry["id"]: entry["valid"] for entry in entries}
    checked = [entry for entry in entries if payload.event_id is None or entry["id"] == payload.event_id]
    valid = bool(checked) and all(chain[entry["id"]] for entry in checked)
    return {"incident_id": payload.incident_id, "valid": valid, "verification": [{"event_id": entry["id"], "valid": chain[entry["id"]]} for entry in checked], "checked_events": len(checked), "request_id": request_id(request)}


@router.get("/sectors", response_model=SectorsResponse)
def sectors(request: Request, settings: Settings = Depends(get_settings)) -> SectorsResponse:
    items: dict[str, SectorSummary] = {}
    for snapshot in list_snapshots(Path(settings.snapshot_root)):
        manifest = snapshot.manifest
        if manifest["sector_id"] in items:
            continue
        items[manifest["sector_id"]] = SectorSummary(
            id=manifest["sector_id"],
            name=manifest["name"],
            captured_at=manifest["captured_at"],
            snapshot_id=manifest["snapshot_id"],
            available=True,
            teaching_example=snapshot.teaching_example,
            verified_source=manifest["verified_source"],
            status="available",
        )
    for sector_id, name in (("tianmushan", "天目山"), ("daxinganling", "大兴安岭"),
                            ("liangshan_4km", "凉山"), ("tianmushan_4km", "天目山"), ("daxinganling_4km", "大兴安岭")):
        items.setdefault(sector_id, SectorSummary(id=sector_id, name=name, captured_at=None, available=False, status="not_available"))
    sectors_list = sorted(items.values(), key=lambda item: item.id)
    return SectorsResponse(
        sectors=sectors_list,
        request_id=request_id(request),
        algorithm_version=settings.algorithm_version,
        data_freshness="unavailable" if not any(item.available for item in sectors_list) else "historical",
    )

@router.get("/experiments/triage")
def compare_triage() -> dict:
    from app.experiments import comparison
    return comparison()


@router.get("/sectors/{sector_id}")
def sector_detail(sector_id: str, settings: Settings = Depends(get_settings)) -> dict:
    s = load_sector_snapshot(Path(settings.snapshot_root), sector_id)
    result = compute_snapshot(s)
    with get_connection(settings) as db:
        view = risk_view(result["risk_grid"], read_layer(db, s))
    return {"station":station_info(s), "manifest":s.manifest, "weather":s.weather, **result, **view.model_dump()}


@router.get("/experiments/spread")
def preview_spread(sector_id: str, snapshot_id: str, lon: float, lat: float,
                   wind: float = Query(ge=1,le=11), slope: float = Query(ge=0,le=35),
                   direction: float = Query(ge=0,le=359), settings: Settings=Depends(get_settings)) -> dict:
    snap=load_sector_snapshot(Path(settings.snapshot_root),sector_id,snapshot_id)
    bounds=snap.manifest["bbox"]
    if not (bounds["west"]<=lon<=bounds["east"] and bounds["south"]<=lat<=bounds["north"]):
        raise ApiError("LOCATION_OUTSIDE_SNAPSHOT","超出样区",{},422)
    spread=simplified_rothermel_v1((lon,lat),wind,direction,slope,bounds)
    roads=assess_roads(snap.osm,spread["spread"]["30"],(lon,lat),wind,station_info(snap))
    attach_fire_path(roads, snap, (lon,lat))
    return dict(teaching_only=True,spread=spread,routing=roads,triage={"inputs":{"location":[lon,lat]}})
