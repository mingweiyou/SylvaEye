from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import SecretStr, BaseModel, ConfigDict, Field, field_validator, model_validator

JsonObject = dict[str, Any]


class SourceMode(StrEnum):
    snapshot = "snapshot"
    online = "online"


def require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() != UTC.utcoffset(value):
        raise ValueError("时间必须包含 UTC 时区")
    return value.astimezone(UTC)


class WGS84Coordinate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


class BoundingBox(BaseModel):
    model_config = ConfigDict(extra="forbid")

    west: float = Field(ge=-180, le=180)
    south: float = Field(ge=-90, le=90)
    east: float = Field(ge=-180, le=180)
    north: float = Field(ge=-90, le=90)

    @field_validator("east")
    @classmethod
    def east_not_before_west(cls, value: float, info: Any) -> float:
        west = info.data.get("west")
        if west is not None and value < west:
            raise ValueError("east 不能小于 west")
        return value

    @field_validator("north")
    @classmethod
    def north_not_before_south(cls, value: float, info: Any) -> float:
        south = info.data.get("south")
        if south is not None and value < south:
            raise ValueError("north 不能小于 south")
        return value


class DroneSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    address: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    baud_rate: int | None = Field(default=None, ge=300, le=921600)
    protocol: str | None = Field(default=None, max_length=40)


class CameraSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2048)


class FireResourceCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicles: int = Field(default=0, ge=0)
    personnel: int = Field(default=0, ge=0)
    equipment: int = Field(default=0, ge=0)


class SystemSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["demo", "real"] | None = None
    drone: DroneSettings | None = None
    cameras: list[CameraSettings] | None = None
    weather_location: str | None = Field(default=None, min_length=1, max_length=32)
    resources: FireResourceCounts | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_null_updates(cls, value: Any) -> Any:
        def contains_null(item: Any) -> bool:
            if item is None:
                return True
            if isinstance(item, dict):
                return any(contains_null(nested) for nested in item.values())
            if isinstance(item, list):
                return any(contains_null(nested) for nested in item)
            return False

        if isinstance(value, dict) and contains_null(value):
            raise ValueError("设置字段不能为 null")
        return value


class RouteWaypoint(WGS84Coordinate):
    pass


class RoutePresetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    waypoints: list[RouteWaypoint] = Field(min_length=1, max_length=1000)


class WeatherLocation(BaseModel):
    code: str
    name: str
    latitude: float
    longitude: float


class RegionalWeather(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    sector_id: str
    snapshot_id: str
    source: Literal["Open-Meteo"] = "Open-Meteo"
    model_time: datetime
    fetched_at: datetime
    expires_at: datetime
    interval_seconds: int = Field(gt=0, strict=True)
    temperature_c: float
    relative_humidity_pct: float = Field(ge=0, le=100)
    wind_speed_mps: float = Field(ge=0)
    gust_mps: float | None = Field(ge=0)
    wind_direction_deg: float = Field(ge=0, le=360)
    precipitation_mm: float = Field(ge=0)


class ImageryMetadata(BaseModel):
    id: str
    filename: str
    size_bytes: int
    uploaded_at: str


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    service: str
    version: str
    database: Literal["ok", "unavailable"]
    online_sources: Literal["not_configured", "available"]
    request_id: str
    algorithm_version: str


class SectorSummary(BaseModel):
    id: str
    name: str
    captured_at: str | None = None
    snapshot_id: str | None = None
    available: bool = True
    teaching_example: bool | None = None
    verified_source: bool | None = None
    status: Literal["available", "not_available"] = "available"


class SectorsResponse(BaseModel):
    sectors: list[SectorSummary]
    request_id: str
    algorithm_version: str
    data_freshness: Literal["unavailable", "historical", "fresh", "degraded", "stale"]


class SectorIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector_id: str = Field(min_length=1)
    mode: Literal["snapshot_only", "online_preferred"] = "snapshot_only"
    snapshot_id: str | None = None


class SourceFreshness(BaseModel):
    origin_snapshot_id: str | None = None
    source_name: str | None = None
    license_attribution: str | None = None
    source_mode: Literal["snapshot", "online", "none"]
    status: Literal["fresh", "historical", "stale", "degraded", "unavailable", "timeout"]
    source_time: datetime | None = None
    snapshot_time: datetime | None = None
    fallback_reason: str | None = None

    _utc_source_time = field_validator("source_time", "snapshot_time")(lambda value: require_utc(value) if value is not None else value)


class RiskCell(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    row: int = Field(ge=0)
    col: int = Field(ge=0)
    level: Literal["high", "low"]


class RiskLayer(BaseModel):
    revision: int = Field(default=0, ge=0, strict=True)
    cells: list[RiskCell] = Field(default_factory=list, max_length=4096)
    operator: str | None = None
    reason: str | None = None
    updated_at: datetime | None = None


class RiskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    sector_id: str = Field(min_length=1, max_length=128)
    snapshot_id: str = Field(min_length=1, max_length=160)
    revision: int = Field(ge=0)
    cells: list[RiskCell] = Field(max_length=4096)
    operator: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=1, max_length=160)


class RiskView(BaseModel):
    risk_layer: RiskLayer
    base_risk_grid: list[list[float]]
    risk_grid: list[list[float]]
    high_risk_count: int
    high_risk_threshold: float


class Station(BaseModel):
    location: tuple[float, float]
    xyz: tuple[float, float, float]
    simulated: Literal[True]


class SectorIngestResponse(RiskView):
    station: Station | None = None
    workflow_state: Literal["SNAPSHOT_READY", "DATA_UNAVAILABLE"]
    sector: SectorSummary
    snapshot_id: str
    snapshot_time: datetime
    teaching_example: bool
    terrain_mode: Literal["real", "simulated"]
    simulation: JsonObject
    terrain: dict[str, Any]
    dem_values: list[list[float]]
    elevation: JsonObject
    dem_bounds: BoundingBox
    weather: JsonObject | None = None
    roads: JsonObject
    forest_areas: JsonObject = Field(default_factory=dict)
    lookout_towers: JsonObject = Field(default_factory=dict)
    road_topology: list[JsonObject] = Field(default_factory=list)
    water_points: JsonObject
    fire_points: JsonObject
    source_metadata: JsonObject = Field(default_factory=dict)
    fwi_level: int
    source_freshness: dict[str, SourceFreshness]
    data_freshness: Literal["unavailable", "historical", "fresh", "degraded", "stale"]
    degraded: bool
    degradation_reasons: list[str]
    request_id: str
    algorithm_version: str


class ConsoleTelemetrySummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uav_id: str
    sequence: int
    position: list[float]
    agl_m: float | None = None
    gsd_m_px: float | None = None
    los_margin_m: float | None = None
    battery_wh: float | None = None
    event_type: str
    ts: str


class ConsoleMissionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mission_mode: Literal["wildfire", "forest_health"] | None = None
    planner: str | None = None

    mission_id: str
    status: str | None = None
    uav_count: int
    created_at: str | None = None
    metrics: JsonObject | list[Any] | None = None
    routes: JsonObject | list[Any] | None = None
    latest_telemetry: list[ConsoleTelemetrySummary]


class ConsoleIncidentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str
    verdict: str | None = None
    state: str | None = None
    created_at: str | None = None
    route_status: str | None = None
    location: list[float] | None = None


class ConsoleOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector_id: str
    snapshot_id: str | None = None
    missions: list[ConsoleMissionSummary]
    incidents: list[ConsoleIncidentSummary]
    request_id: str
    algorithm_version: str


class ForestSectorContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    bbox: BoundingBox
    dem_source: str = Field(min_length=1)
    osm_roads: JsonObject | list[Any] | None = None
    water_points: JsonObject | list[Any] | None = None
    captured_at: datetime

    _utc_captured_at = field_validator("captured_at")(require_utc)


class DemWeatherSnapshotContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    sector_id: str = Field(min_length=1)
    dem_grid: JsonObject | list[Any]
    firms_hotspots: JsonObject | list[Any] | None = None
    weather: JsonObject
    fwi_level: int | None = Field(default=None, ge=1, le=5)
    source_metadata: JsonObject
    fetched_at: datetime
    checksum: str = Field(min_length=1)

    _utc_fetched_at = field_validator("fetched_at")(require_utc)


class PatrolMissionContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    sector_id: str = Field(min_length=1)
    snapshot_id: str | None = None
    mode: str | None = None
    mission_mode: Literal["wildfire", "forest_health"] | None = None
    planner: Literal["risk_weighted_multi", "uniform_single"] | None = None
    uav_count: int = Field(gt=0)
    relay: JsonObject | list[Any] | None = None
    routes_3d: JsonObject | list[Any] | None = None
    metrics: JsonObject | None = None
    status: str | None = None
    created_at: datetime | None = None

    _utc_created_at = field_validator("created_at")(require_utc)


class TelemetryEventContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    mission_id: str = Field(min_length=1)
    uav_id: str = Field(min_length=1)
    sequence: int = Field(ge=0)
    xyz: list[float] = Field(min_length=3, max_length=3)
    agl_m: float | None = Field(default=None, ge=0)
    gsd_m_px: float | None = Field(default=None, ge=0)
    los_margin_m: float | None = None
    battery_wh: float | None = Field(default=None, ge=0, le=600)
    event_type: str = Field(min_length=1)
    ts: datetime

    _utc_ts = field_validator("ts")(require_utc)


class R1PatrolPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    agl_m: float = Field(gt=0)
    uav_count: int = Field(gt=0)
    enable_relay: bool = False
    planner: Literal["risk_weighted_multi", "uniform_single"] = "risk_weighted_multi"
    flight_mode: Literal["terrain_following", "fixed_altitude"] = "terrain_following"


class PatrolPlanRequest(R1PatrolPlanRequest):
    risk_revision: int | None = Field(default=None, ge=0, strict=True)
    mission_mode: Literal["wildfire", "forest_health"]
    thermal_case: Literal["none", "rock", "smoke", "recheck"] = "none"
    exercise_position: Literal["random", "preset"] = "random"
    replan_of: str | None = Field(default=None, min_length=1)


class CoverageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    mission_id: str = Field(min_length=1)


class SortieRoute(BaseModel):
    uav_id: str
    waypoints: list[list[float]]
    profile: list[JsonObject]
    energy_wh: float
    return_wh: float
    return_reserve_wh: float
    distance_m: float


class CoverageRound(BaseModel):
    routes: list[SortieRoute]
    relay: JsonObject
    visited_count: int
    covered_count: int
    high_risk_visited: int
    sortie_limit_m: int
    fleet_energy_wh: float
    min_remaining_wh: float


class CoverageResponse(BaseModel):
    mission_id: str
    simulated: Literal[True]
    preview_only: Literal[True]
    planner: Literal["uniform_single", "risk_weighted_multi"]
    high_risk_count: int
    risk_revision: int
    uav_count: int
    total_cells: int
    rounds: list[CoverageRound]
    complete: bool
    stop_reason: str | None
    remaining_cells: list[tuple[int, int]]


class McpStudyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    agl_m: float = Field(gt=0, allow_inf_nan=False)
    uav_count: int = Field(ge=1, le=3)


class AltitudeStudyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    uav_count: int = Field(ge=1, le=3)


class AltitudeTrial(BaseModel):
    agl_m: int
    usable: bool
    status: str
    high_risk_coverage: float | None = None
    los_occluded_links: int | None = None
    fleet_energy_wh: float | None = None
    min_remaining_wh: float | None = None
    gsd_m_px: float | None = None


class AltitudeStudyResponse(AltitudeStudyRequest):
    request_id: str
    simulated: Literal[True] = True
    preview_only: Literal[True] = True
    risk_revision: int = 0
    trials: list[AltitudeTrial]


class AblationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    agl_m: float = Field(gt=0, allow_inf_nan=False)


class AblationTrial(BaseModel):
    planner: Literal["uniform_single", "risk_weighted_multi"]
    uav_count: int
    enable_relay: bool
    usable: bool
    status: str
    high_risk_coverage: float | None = None
    geometric_coverage_rate: float | None = None
    los_pass_rate: float | None = None
    fleet_energy_wh: float | None = None
    min_remaining_wh: float | None = None
    relay_hover_wh: float | None = None


class AblationResponse(AblationRequest):
    request_id: str
    simulated: Literal[True] = True
    preview_only: Literal[True] = True
    risk_revision: int = 0
    trials: list[AblationTrial]


class PatrolABCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    agl_m: float = Field(gt=0)
    uav_count: int = Field(gt=0)


class TelemetryRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    uav_id: str = Field(min_length=1, max_length=64)
    sequence: int = Field(ge=0, strict=True)


class ResponsePlan(BaseModel):
    simulated: Literal[True] = True
    status: Literal["REVIEW_ONLY", "NO_RESPONSE", "NO_ROUTE", "BLOCKED", "UNREGISTERED",
                    "SHORTAGE", "REVIEW_READY"]
    conclusion: str
    teams_required: int = 0
    teams_available: int | None = None
    teams_proposed: int = 0
    required: FireResourceCounts | None = None
    proposed: FireResourceCounts | None = None
    shortfall: FireResourceCounts | None = None
    steps: list[str]
    assumption: str
    route_review_only: bool = True


class FirePathGeometry(BaseModel):
    type: Literal["LineString"]
    coordinates: list[tuple[float, float]]


class FirePathProperties(BaseModel):
    road_end_index: int = Field(ge=0)
    terrain_m: float = Field(ge=0)
    total_m: float = Field(ge=0)
    simulated: Literal[True]
    approvable: Literal[False]


class FirePath(BaseModel):
    type: Literal["Feature"]
    geometry: FirePathGeometry
    properties: FirePathProperties


class IncidentRouting(BaseModel):
    fire_path: FirePath | None = None
    station: Station | None = None
    station_gap_m: float | None = None
    perimeter_gap_m: float | None = None
    entry_location: tuple[float, float] | None = None
    model_config = ConfigDict(extra="allow")
    status: str
    response_plan: ResponsePlan
    route_id: str | None
    confirmation_token: str | None
    resource_review: JsonObject


class VisualReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)
    decision: Literal["fire", "false_alarm", "recheck"]
    media_type: Literal["local_image", "local_video"]
    frame_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    manual_confirmed: bool = Field(strict=True)


class IncidentReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    incident_id: str
    sector_id: str
    snapshot_id: str
    simulated: Literal[True]
    triage: JsonObject
    spread: JsonObject
    routing: IncidentRouting


class IncidentAssessRequest(BaseModel):
    telemetry_ref: TelemetryRef | None = None
    agent_call_id: str | None = Field(default=None, min_length=1, max_length=64)
    model_config = ConfigDict(extra="forbid")

    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    delta_t_c: float
    smoke_conf: float = Field(ge=0, le=1)
    location: list[float] = Field(min_length=2, max_length=2)
    wind_ms: float | None = Field(default=None, ge=0, le=60, description="旧客户端兼容字段；计算使用快照天气")
    wind_dir_deg: float | None = Field(default=None, ge=0, le=359, description="旧客户端兼容字段；计算使用快照天气")
    slope_deg: float | None = Field(default=None, ge=0, le=90, description="旧客户端兼容字段；计算使用快照 DEM")
    registered_burn_id: str | None = None
    mission_id: str | None = Field(default=None, min_length=1)

    @field_validator("location")
    @classmethod
    def validate_location(cls, value: list[float]) -> list[float]:
        WGS84Coordinate(longitude=value[0], latitude=value[1])
        return value


class ManualAnomalyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    location: list[float] = Field(min_length=2, max_length=2)
    severity: Literal["low", "medium", "high", "critical"]
    uncertainty: float
    evidence: list[str] = Field(max_length=20)
    notes: str = Field(default="", max_length=2000)
    actor: str = Field(default="教学模拟标注员", min_length=1, max_length=100)


class ManualAnomalyPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: list[float] | None = Field(default=None, min_length=2, max_length=2)
    severity: Literal["low", "medium", "high", "critical"] | None = None
    uncertainty: float | None = None
    evidence: list[str] | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)
    annotation_status: Literal["pending_review", "confirmed", "rejected"] | None = None
    actor: str = Field(default="教学模拟标注员", min_length=1, max_length=100)


class ManualAnomalyReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    annotation_status: Literal["pending_review", "confirmed", "rejected"]
    actor: str = Field(default="教学模拟核验员", min_length=1, max_length=100)


class ManualAnomalyRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anomaly_id: str
    sector_id: str
    snapshot_id: str
    location: list[float]
    severity: Literal["low", "medium", "high", "critical"]
    uncertainty: float
    evidence: list[str]
    notes: str
    priority: Literal["P1", "P2", "P3", "P4"]
    annotation_status: Literal["pending_review", "confirmed", "rejected"]
    assessment_type: Literal["suspected_anomaly_manual_review"]
    classification_notice: str
    algorithm_version: str
    actor: str
    updated_at: str


class SeasonCell(BaseModel):
    row: int
    col: int
    previous: str | None
    current: str | None
    anomaly_id: str


class SeasonComparison(BaseModel):
    earlier: str
    later: str
    cells: list[SeasonCell]


class ManualAnomalyListResponse(BaseModel):
    comparison: SeasonComparison | None = None
    anomalies: list[ManualAnomalyRecord]
    sector_id: str
    snapshot_id: str
    request_id: str
    identity_note: Literal["未认证模拟身份"] = "未认证模拟身份"


class ManualAnomalyResponse(BaseModel):
    anomaly: ManualAnomalyRecord
    event_id: str
    sha256_digest: str
    request_id: str
    identity_note: Literal["未认证模拟身份"] = "未认证模拟身份"


class ModelProvider(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(min_length=1, max_length=512)
    model: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:/@+-]+$")
    api_key: SecretStr = Field(min_length=1, max_length=4096)


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=1500)
    answer: str = Field(min_length=1, max_length=4000)


class AgentCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1500)
    provider: ModelProvider | None = None
    risk_revision: int | None = Field(default=None, ge=0, strict=True)
    enable_relay: bool = False
    planner: Literal["risk_weighted_multi", "uniform_single"] = "risk_weighted_multi"
    agent_mode: Literal["template", "llm", "chat"] = "template"
    chat_history: list[ChatTurn] = Field(default_factory=list, max_length=4)
    chat_mission_id: str | None = Field(default=None, min_length=1, max_length=128)
    sector_id: str | None = Field(default=None, min_length=1)
    snapshot_id: str | None = Field(default=None, min_length=1)
    mission_mode: Literal["wildfire", "forest_health"] | None = None

    @model_validator(mode="after")
    def validate_chat(self):
        if self.agent_mode == "chat" and not self.text.strip():
            raise ValueError("请输入内容")
        if self.agent_mode != "chat" and (self.chat_history or self.chat_mission_id):
            raise ValueError("仅对话可携带上下文")
        return self


class AgentCommandResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_id: str | None = None
    requested_mode: Literal["template", "llm", "chat"]
    effective_mode: Literal["template", "llm", "chat"]
    fallback_reason: str | None = None
    command: JsonObject | None = None
    tool: str | None = None
    message: str | None = None
    clarification_required: bool = False
    tool_name: str | None = None
    tool_payload: JsonObject | None = None
    tool_result: JsonObject | None = None
    teaching_simulation: bool = True
    mission_mode: Literal["wildfire", "forest_health"] | None = None
    sector_id: str | None = None
    snapshot_id: str | None = None
    request_id: str


class DispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(min_length=1)
    action: Literal["approve", "reject"]
    route_id: str | None = Field(default=None, min_length=1)
    confirmation_token: str | None = Field(default=None, min_length=1)
    commander_name: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=1000)
    manual_confirmed: bool = Field(default=False, strict=True)

    @field_validator("commander_name", "reason")
    @classmethod
    def reject_blank_dispatch_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("字段不可为空白")
        return value


class AuditVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(min_length=1)


class AuditVerifyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(min_length=1)
    event_id: str | None = None


class FireIncidentContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    sector_id: str = Field(min_length=1)
    snapshot_id: str | None = None
    delta_t_c: float | None = None
    smoke_conf: float | None = Field(default=None, ge=0, le=1)
    verdict: str | None = None
    evidence: JsonObject | list[Any] | None = None
    spread_geojson: JsonObject | None = None
    route: JsonObject | list[Any] | None = None
    state: str | None = None
    created_at: datetime | None = None

    _utc_created_at = field_validator("created_at")(require_utc)


class DispatchAuditLogContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    actor: str = Field(min_length=1)
    action: str = Field(min_length=1)
    guard_events: JsonObject | list[Any] | None = None
    payload: JsonObject
    canonical_version: str = Field(min_length=1)
    previous_digest: str | None = None
    sha256_digest: str = Field(min_length=64, max_length=64)
    signed_at: datetime

    _utc_signed_at = field_validator("signed_at")(require_utc)


def to_json_value(model: BaseModel) -> str:
    """Serialize validated contract data for SQLite JSON TEXT columns."""
    return model.model_dump_json()
