"""One deterministic teaching station per snapshot, shared by air and road plans."""
from pyproj import Transformer


def station_cell(snapshot):
    grid = snapshot.dem["values"]
    if snapshot.manifest.get("historical_replay") and snapshot.manifest["verified_source"]:
        return max(((i, j) for i, row in enumerate(grid) for j in range(len(row))),
                   key=lambda ij: grid[ij[0]][ij[1]])
    return 0, 0


def station_info(snapshot):
    row, col = station_cell(snapshot)
    step = snapshot.manifest["grid_spacing_m"]
    xyz = [col * step, row * step, snapshot.dem["values"][row][col]]
    return dict(xyz=xyz, location=waypoint_location(snapshot, xyz), simulated=True)


def waypoint_location(snapshot, xyz):
    b, d = snapshot.manifest["bbox"], snapshot.dem
    col, row = (round(v / snapshot.manifest["grid_spacing_m"]) for v in xyz[:2])
    if "grid_projected_crs" in d:
        step = d["grid_spacing_projected_m"]
        return list(Transformer.from_crs(d["grid_projected_crs"], 4326, always_xy=True).transform(
            d["grid_x_min"] + col * step, d["grid_y_max"] - row * step))
    return [b["west"] + (b["east"] - b["west"]) * col / (len(d["values"][0]) - 1),
            b["north"] - (b["north"] - b["south"]) * row / (len(d["values"]) - 1)]
