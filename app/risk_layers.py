"""Per-snapshot teaching priorities. Never change the underlying observations."""
import json
import math
from datetime import UTC, datetime

from app.core.errors import ApiError
from app.models.contracts import RiskLayer, RiskUpdate, RiskView


def high_threshold(grid):
    ranked = sorted((v for row in grid for v in row), reverse=True)
    return ranked[math.ceil(len(ranked) * 0.2) - 1]


def adjusted_grid(base, layer):
    grid = [row[:] for row in base]
    seen = set()
    for cell in layer.cells:
        r, c = cell.row, cell.col
        if r >= len(base) or c >= len(base[r]) or (r, c) in seen:
            raise ApiError("INVALID_RISK_CELL", "坐标重复或超出当前网格", {"row": r, "col": c}, 422)
        seen.add((r, c))
        # Reduce planning priority only. A low value cannot certify safety.
        grid[r][c] = 1.0 if cell.level == "high" else 0.0
    return grid


def risk_view(base, layer):
    grid = adjusted_grid(base, layer)
    threshold = high_threshold(base)
    count = sum(value >= threshold and value > 0 for row in grid for value in row)
    return RiskView(risk_layer=layer, base_risk_grid=base, risk_grid=grid,
                    high_risk_threshold=threshold, high_risk_count=count)


def read_layer(db, snapshot):
    meta = snapshot.manifest
    row = db.execute(
        "SELECT revision, cells_json, operator, reason, updated_at FROM risk_layer_versions "
        "WHERE sector_id=? AND snapshot_id=? ORDER BY revision DESC LIMIT 1",
        (meta["sector_id"], meta["snapshot_id"]),
    ).fetchone()
    if not row:
        return RiskLayer()
    return RiskLayer(revision=row[0], cells=json.loads(row[1]), operator=row[2], reason=row[3], updated_at=row[4])


def check_revision(actual, expected):
    if expected is not None and actual != expected:
        raise ApiError("RISK_REVISION_CONFLICT", "风险区已在其他窗口更新，请重新载入样区后重试",
                       {"current_revision": actual}, 409)


def write_layer(db, snapshot, update: RiskUpdate, base):
    if snapshot.manifest["files"]["firms"].get("status") in {"missing", "unavailable"}:
        raise ApiError("RISK_UNAVAILABLE", "FIRMS 缺失，暂停编辑风险区", {}, 422)
    db.execute("BEGIN IMMEDIATE")
    ids = (update.sector_id, update.snapshot_id)
    if not db.execute("SELECT 1 FROM dem_weather_snapshots WHERE sector_id=? AND id=?", ids).fetchone():
        raise ApiError("SNAPSHOT_NOT_LOADED", "请先载入当前样区快照", {}, 409)
    current = read_layer(db, snapshot)
    check_revision(current.revision, update.revision)
    cells = sorted(update.cells, key=lambda x: (x.row, x.col))
    if cells == current.cells:
        return risk_view(base, current)
    layer = RiskLayer(revision=current.revision + 1, cells=cells, operator=update.operator,
                      reason=update.reason, updated_at=datetime.now(UTC))
    view = risk_view(base, layer)
    db.execute(
        "INSERT INTO risk_layer_versions (sector_id,snapshot_id,revision,cells_json,operator,reason,updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (*ids, layer.revision, json.dumps(layer.model_dump()["cells"]), layer.operator, layer.reason,
         layer.updated_at.isoformat()),
    )
    return view
