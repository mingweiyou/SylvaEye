from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NoReturn

from app.core.errors import ApiError


@dataclass(frozen=True)
class SnapshotData:
    manifest: dict[str, Any]
    dem: dict[str, Any]
    weather: dict[str, Any]
    firms: list[dict[str, Any]]
    osm: dict[str, Any]
    snapshot_time: datetime
    teaching_example: bool


def _fail(code: str, message: str, details: dict[str, Any] | None = None) -> NoReturn:
    raise ApiError(code, message, details or {}, 422)


def _read_json(path: Path, code: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _fail(code, "快照 JSON 无法读取", {"path": str(path), "reason": str(exc)})
    if not isinstance(value, dict):
        _fail(code, "快照 JSON 必须是对象", {"path": str(path)})
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _fail("INVALID_MANIFEST", "时间不是有效 ISO-8601", {"field": field})
    if parsed.tzinfo is None:
        _fail("INVALID_MANIFEST", "时间必须包含 UTC 时区", {"field": field})
    return parsed.astimezone(UTC)


def _snapshot_path(root: Path, snapshot_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", snapshot_id):
        _fail("INVALID_MANIFEST", "快照标识格式无效", {"snapshot_id": snapshot_id})
    return root / snapshot_id


_VERSION_PREFIX = "online_"
_SOURCE_PATHS = {"dem": "dem.json", "weather": "weather.json", "firms": "firms.csv", "osm": "osm.geojson"}
_FIRMS_COLUMNS = ("latitude", "longitude", "acq_datetime", "confidence", "frp")


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _version_id(manifest: dict[str, Any], payloads: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    digest.update(_canonical_json({key: value for key, value in manifest.items() if key != "snapshot_id"}))
    for filename in _SOURCE_PATHS.values():
        digest.update(filename.encode("utf-8"))
        digest.update(payloads[filename])
    return _VERSION_PREFIX + digest.hexdigest()


def encode_firms_csv(rows: list[dict[str, Any]]) -> bytes:
    stream = io.StringIO(newline="")
    columns = (set().union(*(row.keys() for row in rows)) if rows else set()) - set(_FIRMS_COLUMNS)
    writer = csv.DictWriter(stream, fieldnames=[*_FIRMS_COLUMNS, *sorted(columns)], lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def persist_online_snapshot(
    root: Path,
    base: SnapshotData,
    manifest_updates: dict[str, Any],
    replacements: dict[str, Any],
    provenance: dict[str, dict[str, Any]],
) -> SnapshotData:
    base_dir = _snapshot_path(root, base.manifest["snapshot_id"])
    payloads, files = {}, {}
    try:
        for source, filename in _SOURCE_PATHS.items():
            if source in replacements:
                value = replacements[source]
                content = encode_firms_csv(value) if source == "firms" else _canonical_json(value)
                entry = provenance[source]
            else:
                entry = base.manifest["files"][source]
                content = (base_dir / entry["path"]).read_bytes()
                if hashlib.sha256(content).hexdigest() != entry["sha256"].lower():
                    _fail("INVALID_MANIFEST", "源快照文件校验和不匹配", {"source": source})
            payloads[filename] = content
            files[source] = {**entry, "path": filename, "sha256": hashlib.sha256(content).hexdigest()}
        manifest = {**base.manifest, **manifest_updates, "files": files, "verified_source": False, "teaching_example": True, "historical_replay": False}
        snapshot_id = _version_id(manifest, payloads)
        manifest["snapshot_id"] = snapshot_id
        target = _snapshot_path(root, snapshot_id)
        if not target.exists():
            # Stage on the same filesystem, outside the visible */manifest.json layout.
            with TemporaryDirectory(prefix=".snapshot-", dir=root) as staging:
                staging_root = Path(staging)
                staged = staging_root / snapshot_id
                staged.mkdir()
                for filename, content in payloads.items():
                    (staged / filename).write_bytes(content)
                (staged / "manifest.json").write_bytes(_canonical_json(manifest))
                load_snapshot(staging_root, snapshot_id)
                try:
                    if not target.exists():
                        staged.replace(target)
                except OSError:
                    # Another publisher may have won the race with the same ID.
                    if not target.is_dir():
                        raise
        return load_snapshot(root, snapshot_id)
    except OSError as exc:
        raise ApiError("SNAPSHOT_WRITE_FAILED", "无法保存在线快照", {}, 500) from exc


def load_snapshot(root: Path, snapshot_id: str) -> SnapshotData:
    snapshot_dir = _snapshot_path(root, snapshot_id)
    manifest_path = snapshot_dir / "manifest.json"
    if not manifest_path.is_file():
        _fail("INVALID_MANIFEST", "找不到离线快照 manifest", {"snapshot_id": snapshot_id})
    manifest = _read_json(manifest_path, "INVALID_MANIFEST")
    required = {"snapshot_id", "sector_id", "name", "bbox", "crs", "grid_spacing_m", "captured_at", "files", "license", "attribution", "teaching_example", "verified_source"}
    missing = sorted(required - manifest.keys())
    if missing:
        _fail("INVALID_MANIFEST", "manifest 缺少必要字段", {"missing": missing})
    if manifest["snapshot_id"] != snapshot_id or manifest["teaching_example"] == manifest["verified_source"]:
        _fail("INVALID_MANIFEST", "manifest 标识或来源状态无效")
    if not isinstance(manifest["grid_spacing_m"], (int, float)) or not math.isfinite(manifest["grid_spacing_m"]) or manifest["grid_spacing_m"] <= 0:
        _fail("INVALID_MANIFEST", "网格间距必须为正数")
    bbox = manifest["bbox"]
    if not isinstance(bbox, dict) or not all(key in bbox for key in ("west", "south", "east", "north")):
        _fail("INVALID_MANIFEST", "manifest 缺少有效样区边界")
    if manifest["crs"] != "EPSG:4326":
        _fail("INVALID_MANIFEST", "当前仅支持 WGS84 EPSG:4326")
    history = manifest.get("fallback_sources", {})
    if not isinstance(history, dict) or any(k not in _SOURCE_PATHS for k in history):
        _fail("INVALID_MANIFEST", "降级来源清单无效")
    for detail in history.values():
        if not isinstance(detail, dict) or not all(isinstance(detail.get(k), str) and detail[k]
                for k in ("origin_snapshot_id", "snapshot_time", "fallback_reason")):
            _fail("INVALID_MANIFEST", "降级快照信息不完整")
        _utc(detail["snapshot_time"], "snapshot_time")
    captured_at = _utc(manifest["captured_at"], "captured_at")
    files = manifest["files"]
    for source in ("dem", "weather", "firms", "osm"):
        entry = files.get(source) if isinstance(files, dict) else None
        if not isinstance(entry, dict) or not all(key in entry for key in ("path", "sha256", "source_url", "collected_at", "license", "attribution")):
            _fail("INVALID_MANIFEST", "manifest 文件来源字段不完整", {"source": source})
        if source in {"dem", "weather"} and entry.get("status") in {"missing", "unavailable"}:
            _fail("DEM_UNAVAILABLE" if source == "dem" else "WEATHER_UNAVAILABLE",
                  "快照清单标记基础数据缺失，不能使用占位文件规划", {"source": source})
        if manifest.get("historical_replay") and not str(entry["source_url"]).startswith("https://"):
            _fail("INVALID_MANIFEST","实景样区缺少公开来源 URL")
        relative_path = Path(entry["path"])
        if relative_path.is_absolute() or ".." in relative_path.parts:
            _fail("INVALID_MANIFEST", "快照文件路径必须位于快照目录内", {"source": source})
        path = (snapshot_dir / relative_path).resolve()
        if not path.is_relative_to(snapshot_dir.resolve()):
            _fail("INVALID_MANIFEST", "快照文件路径必须位于快照目录内", {"source": source})
        if source == "dem" and not path.is_file():
            _fail("DEM_UNAVAILABLE", "样区缺少地形文件，无法建立仿地基准", {"source": source})
        if not path.is_file() or _sha256(path).lower() != str(entry["sha256"]).lower():
            _fail("INVALID_MANIFEST", "快照文件校验和不匹配", {"source": source})
        _utc(entry["collected_at"], f"files.{source}.collected_at")
    if snapshot_id.startswith(_VERSION_PREFIX):
        payloads = {filename: (snapshot_dir / files[source]["path"]).read_bytes() for source, filename in _SOURCE_PATHS.items()}
        if _version_id(manifest, payloads) != snapshot_id:
            _fail("INVALID_MANIFEST", "在线快照内容标识不匹配", {"snapshot_id": snapshot_id})
    dem = _read_json(snapshot_dir / files["dem"]["path"], "INVALID_DEM")
    normalized_dem, _ = validate_dem(dem)
    if dem.get("grid_spacing_m") is not None and not math.isclose(float(dem["grid_spacing_m"]), float(manifest["grid_spacing_m"]), rel_tol=0.01):
        _fail("INVALID_DEM", "DEM 网格间距与 manifest 不一致")
    if dem.get("rows") != len(normalized_dem) or dem.get("cols") != len(normalized_dem[0]):
        _fail("INVALID_DEM", "DEM 行列声明不匹配")
    if manifest.get("historical_replay"):
        if not manifest["verified_source"] or any(abs((dem[k]-1)*manifest["grid_spacing_m"]-4000)>1 for k in ("rows","cols")):
            _fail("INVALID_DEM","历史样区网格与四公里范围不一致")
    weather = _read_json(snapshot_dir / files["weather"]["path"], "INVALID_WEATHER")
    if "observed_at" in weather:
        _utc(weather["observed_at"], "weather.observed_at")
    osm = _read_json(snapshot_dir / files["osm"]["path"], "INVALID_OSM")
    firms_path = snapshot_dir / files["firms"]["path"]
    firms: list[dict[str, Any]] = []
    try:
        with firms_path.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            required_columns = {"latitude", "longitude", "acq_datetime", "confidence", "frp"}
            if not required_columns.issubset(reader.fieldnames or []):
                _fail("INVALID_FIRMS", "FIRMS CSV 缺少必要字段", {"missing": sorted(required_columns - set(reader.fieldnames or []))})
            for row_number, row in enumerate(reader, start=2):
                try:
                    latitude = float(row["latitude"])
                    longitude = float(row["longitude"])
                    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                        raise ValueError("坐标越界")
                    _utc(row["acq_datetime"], f"firms.row.{row_number}.acq_datetime")
                    firms.append({**row, "latitude": latitude, "longitude": longitude, "confidence": float(row["confidence"]), "frp": float(row["frp"])})
                except (TypeError, ValueError) as exc:
                    _fail("INVALID_FIRMS", "FIRMS CSV 存在无效行", {"row": row_number, "reason": str(exc)})
    except OSError as exc:
        _fail("INVALID_FIRMS", "FIRMS CSV 无法读取", {"reason": str(exc)})
    if osm.get("type") != "FeatureCollection" or not isinstance(osm.get("features"), list):
        _fail("INVALID_OSM", "OSM 必须是 GeoJSON FeatureCollection")
    # A packaged placeholder marked missing cannot provide evidence for routing or risk.
    if files["firms"].get("status") in {"missing", "unavailable"}:
        firms = []
    if files["osm"].get("status") in {"missing", "unavailable"}:
        osm = {"type": "FeatureCollection", "features": []}
    return SnapshotData(manifest, dem, weather, firms, osm, captured_at, bool(manifest["teaching_example"]))


def list_snapshots(root: Path) -> list[SnapshotData]:
    if not root.is_dir():
        return []
    snapshots: list[SnapshotData] = []
    for manifest_path in sorted(root.glob("*/manifest.json")):
        snapshot_id = manifest_path.parent.name
        try:
            snapshot = load_snapshot(root, snapshot_id)
        except ApiError:
            continue
        snapshots.append(snapshot)
    return snapshots


def not_ready(sector_id: str, snapshot_id: str | None) -> NoReturn:
    raise ApiError("SECTOR_NOT_READY", "该样区或指定版本暂无可用快照，请检查样区与离线包。",
                   {"sector_id": sector_id, "snapshot_id": snapshot_id}, 400)


def require_snapshot(root: Path, sector_id: str, snapshot_id: str, loader=load_snapshot) -> SnapshotData:
    # Preserve 422 for malformed IDs, tampering and cross-sector references.
    if not (_snapshot_path(root, snapshot_id) / "manifest.json").is_file():
        not_ready(sector_id, snapshot_id)
    return loader(root, snapshot_id)


def load_sector_snapshot(root: Path, sector_id: str, snapshot_id: str | None = None) -> SnapshotData:
    if snapshot_id is not None:
        snapshot = require_snapshot(root, sector_id, snapshot_id)
        if snapshot.manifest["sector_id"] != sector_id:
            _fail("SNAPSHOT_SECTOR_MISMATCH", "快照不属于请求样区", {"sector_id": sector_id, "snapshot_sector_id": snapshot.manifest["sector_id"]})
        return snapshot
    for snapshot in list_snapshots(root):
        if snapshot.manifest["sector_id"] == sector_id:
            return snapshot
    if sector_id in {"tianmushan", "daxinganling"}:
        raise ApiError("SECTOR_NOT_AVAILABLE", "该样区暂无已提供的 manifest 快照", {"sector_id": sector_id}, 404)
    raise ApiError("SECTOR_NOT_AVAILABLE", "找不到该样区的有效 manifest 快照", {"sector_id": sector_id}, 404)


def validate_dem(dem: dict[str, Any]) -> tuple[list[list[float]], float]:
    values = dem.get("values")
    rows = dem.get("rows")
    cols = dem.get("cols")
    if not isinstance(values, list) or not isinstance(rows, int) or not isinstance(cols, int) or rows < 10 or cols < 10 or len(values) != rows:
        _fail("INVALID_DEM", "DEM 至少需要 10×10 且行列声明必须匹配")
    normalized: list[list[float]] = []
    for row in values:
        if not isinstance(row, list) or len(row) != cols:
            _fail("INVALID_DEM", "DEM 行列尺寸不匹配")
        numbers = [float(value) for value in row]
        if any(not math.isfinite(value) for value in numbers):
            _fail("INVALID_DEM", "DEM 含非有限数值")
        normalized.append(numbers)
    relief = max(max(row) for row in normalized) - min(min(row) for row in normalized)
    if relief < 20:
        _fail("INVALID_DEM", "DEM 地形起伏不足 20m", {"relief_m": relief})
    return normalized, relief
