from __future__ import annotations

import math
from typing import Any

import networkx as nx
from pyproj import Transformer
from shapely.geometry import LineString, Point, shape
from shapely.ops import nearest_points, transform, unary_union
from shapely.prepared import prep


def _projectors(epsg: int):
    return Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True), Transformer.from_crs(
        f"EPSG:{epsg}", "EPSG:4326", always_xy=True
    )


def _nearest_node(graph: nx.Graph, point: Point) -> tuple[float, tuple[float, float]] | None:
    if graph.number_of_nodes() == 0:
        return None
    node = min(graph.nodes, key=lambda item: point.distance(Point(item)))
    return point.distance(Point(node)), node


def _is_road(properties: dict[str, Any]) -> bool:
    highway = str(properties.get("highway", "")).lower()
    if highway in {"track", "path"}:
        return True
    kind = str(properties.get("kind", "")).lower()
    return kind in {"road", "track", "path", "teaching_road"}


def _is_water(properties: dict[str, Any]) -> bool:
    kind = str(properties.get("kind", "")).lower()
    return (
        "water" in kind
        or bool(properties.get("waterway") or properties.get("water"))
        or properties.get("natural") == "water"
        or properties.get("landuse") == "reservoir"
        or properties.get("amenity") == "drinking_water"
    )


def assess_roads(
    osm: dict[str, Any], fire_feature: dict[str, Any], location: tuple[float, float], wind_speed_mps: float = 0.0,
    station: dict | None = None
) -> dict[str, Any]:
    features = osm.get("features", []) if isinstance(osm, dict) else []
    lon, lat = location
    zone = int((lon + 180) // 6) + 1
    epsg = (32600 if lat >= 0 else 32700) + zone
    forward, inverse = _projectors(epsg)
    project = lambda geometry: transform(lambda x, y, z=None: forward.transform(x, y), geometry)
    fire = shape(fire_feature.get("geometry", fire_feature))
    fire_projected = project(fire)
    roads: list[tuple[LineString, dict[str, Any]]] = []
    water_features = []
    for feature in features:
        geometry = feature.get("geometry", {})
        properties = feature.get("properties") or {}
        geometry_type = geometry.get("type")
        if geometry_type in {"LineString", "MultiLineString"} and _is_road(properties):
            projected = project(shape(geometry))
            roads.extend(
                (line, properties)
                for line in (projected.geoms if projected.geom_type == "MultiLineString" else [projected])
            )
        if geometry_type in {
            "Point",
            "MultiPoint",
            "LineString",
            "MultiLineString",
            "Polygon",
            "MultiPolygon",
        } and _is_water(properties):
            water_features.append((project(shape(geometry)), properties))

    # OSM ways share nodes at junctions. Never join unconnected crossings.
    graph = nx.Graph()
    for road, props in roads:
        if (
            props.get("oneway") in {"yes", "1", "-1"}
            or props.get("access") in {"private", "no"}
            or props.get("motor_vehicle") == "no"
            or props.get("highway") in {"path", "footway"}
        ):
            continue
        for a, b in zip(road.coords, list(road.coords)[1:]):
            if a != b:
                graph.add_edge(a, b, weight=Point(a).distance(Point(b)))
    closed = [(a, b) for a, b in graph.edges if LineString([a, b]).intersects(fire_projected)]

    def feature(path):
        return {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [list(inverse.transform(*p)) for p in path]},
        }

    empty_result = dict(
        station=station,
        status="NO_SAFE_ROUTE",
        route=None,
        distance_m=None,
        eta_min=None,
        water_point=None,
        warnings=["NO_SAFE_ROUTE"],
        excluded_road_count=len(closed),
        projection_epsg=epsg,
        road_count=graph.number_of_edges(),
        water_count=len(water_features),
        reservoir_count=sum(props.get("water") == "reservoir" or props.get("landuse") == "reservoir"
                            for _, props in water_features),
        blocked_edges=[feature(edge) for edge in closed],
    )
    if not water_features:
        empty_result["warnings"].append("NO_WATER_POINT")
    available = [p for p in graph if not fire_projected.intersects(Point(p))]
    if len(available) < 2:
        empty_result["warnings"].append("NO_SAFE_ROAD")
        return empty_result
    # Freeze the entry before removing blocked roads. Never jump to another component.
    gap = 0.0
    start = None
    if station:
        start = forward.transform(*station["location"])
        gap, origin = _nearest_node(graph, Point(start))
        access = LineString([start, origin])
        if gap > 150 or access.intersects(fire_projected) or Point(start).intersects(fire_projected):
            empty_result["warnings"].append("基站距路网超过 150 m 或接入段受阻")
            return empty_result
        component = nx.node_connected_component(graph, origin)
        empty_result["station_gap_m"] = gap
        empty_result["entry_location"] = list(inverse.transform(*origin))
    else:
        # Standalone geometry exercises without a sector.
        component = max(nx.connected_components(graph), key=len)
        origin = min((p for p in available if p in component), default=None)
    candidates = [p for p in available if p in component and p != origin]
    if not candidates or origin is None:
        return empty_result
    # Aim for the source itself, restricting the vehicle leg to screened roads.
    target = Point(forward.transform(lon, lat)) if station else fire_projected
    destination = min(candidates, key=lambda p: Point(p).distance(target))
    if not station and water_features and not fire_projected.intersects(Point(forward.transform(lon, lat))):
        destination = min(candidates, key=lambda p: min(g.distance(Point(p)) for g, _ in water_features))
    if station:
        separation = Point(destination).distance(fire_projected)
        empty_result["perimeter_gap_m"] = separation
        if separation > 2000:
            empty_result["warnings"].append("可达林道距包络超过教学上限 2 km")
            return empty_result

    def from_station(nodes):
        line = feature(nodes)
        if station:
            coords = line["geometry"]["coordinates"]
            if gap > 0:
                coords.insert(0, station["location"])
            else:
                coords[0] = station["location"]
        return line

    original = nx.dijkstra_path(graph, origin, destination, weight="weight")
    empty_result.update(
        baseline_route=from_station(original), baseline_distance_m=gap + nx.path_weight(graph, original, "weight")
    )
    graph.remove_edges_from(closed)
    path_lengths, paths = nx.single_source_dijkstra(graph, origin, weight="weight")
    if destination not in paths:
        return empty_result
    path = paths[destination]
    distance_m = gap + path_lengths[destination]
    route = from_station(path)
    if LineString(path).intersects(fire_projected):
        return empty_result
    route["properties"] = {"distance_m": distance_m}
    water = None
    warnings: list[str] = []
    water_candidates = []
    # Rank eligible water access points by network distance from the screened endpoint.
    from_end, water_paths = nx.single_source_dijkstra(graph, destination, weight="weight")
    for geometry, properties in water_features:
        if not path_lengths:
            continue
        reachable_node = min(path_lengths, key=lambda candidate: geometry.distance(Point(candidate)))
        node_distance = geometry.distance(Point(reachable_node))
        water_location = nearest_points(Point(reachable_node), geometry)[1]
        if node_distance > 150 or LineString([reachable_node, water_location.coords[0]]).intersects(fire_projected):
            continue
        water_candidates.append((from_end[reachable_node] + node_distance, water_location, properties,
                                 reachable_node, node_distance))
    if water_candidates:
        _, water_location, properties, access, gap = min(water_candidates, key=lambda item: item[0])
        water = {"location": list(inverse.transform(water_location.x, water_location.y)), "properties": properties,
                 "network_m": from_end[access], "gap_m": gap, "access_location": list(inverse.transform(*access)),
                 "access_route": feature(water_paths[access]) if access != destination else None}
    else:
        warnings.append("NO_WATER_POINT")
    return {
        **empty_result,
        "status": "SAFE_ROUTE_FOUND",
        "route": route,
        "distance_m": distance_m,
        "eta_min": distance_m / 3.0 / 60,
        "water_point": water,
        "warnings": warnings,
        "excluded_road_count": len(closed),
        "projection_epsg": epsg,
    }


def attach_fire_path(routing, snapshot, location):
    """Build a teaching-only full line. Never extend the approvable vehicle route."""
    road = ((routing.get("route") or {}).get("geometry") or {}).get("coordinates")
    if not road:
        return
    grid = snapshot.dem["values"]
    rows, cols = len(grid), len(grid[0])
    dem = snapshot.dem
    bounds = snapshot.manifest["bbox"]
    project, inverse = _projectors(routing["projection_epsg"])
    if "grid_projected_crs" in dem:
        grid_transform = Transformer.from_crs(dem["grid_projected_crs"], routing["projection_epsg"], always_xy=True)
        step = dem["grid_spacing_projected_m"]

        def xy(i, j):
            return grid_transform.transform(dem["grid_x_min"] + j * step, dem["grid_y_max"] - i * step)
    else:
        def xy(i, j):
            return project.transform(
                bounds["west"] + j * (bounds["east"]-bounds["west"]) / (cols-1),
                bounds["north"] - i * (bounds["north"]-bounds["south"]) / (rows-1))

    # The DEM grid is a cost surface, not evidence of a road. Exclude mapped
    # water crossings, but do not assume that other terrain is passable.
    waters = [transform(project.transform, shape(f["geometry"])) for f in snapshot.osm.get("features", [])
              if f.get("geometry") and _is_water(f.get("properties") or {})]
    water = prep(unary_union(waters)) if waters else None
    points = {(i,j): xy(i,j) for i in range(rows) for j in range(cols)}
    start = project.transform(*road[-1])
    end = project.transform(*location)
    first = min(points, key=lambda k: math.dist(points[k], start))
    last = min(points, key=lambda k: math.dist(points[k], end))
    points[first] = start
    points[last] = end
    graph = nx.Graph()
    graph.add_nodes_from(points)
    for (i,j), here in points.items():
        for di,dj in ((0,1),(1,0),(1,-1),(1,1)):
            other = (i+di, j+dj)
            if other not in points:
                continue
            there = points[other]
            if water and water.intersects(LineString([here, there])):
                continue
            length = math.dist(here, there)
            climb = abs(grid[i][j] - grid[i+di][j+dj])
            graph.add_edge((i,j), other, weight=length + climb)
    try:
        cells = nx.astar_path(graph, first, last, heuristic=lambda u,v: math.dist(points[u],points[v]))
    except nx.NetworkXNoPath:
        cells = []
    if not cells or (first == last and water and water.intersects(LineString([start, end]))):
        routing["warnings"].append("无连续地形推演路径，无法连接火源点")
        return
    middle = [points[k] for k in cells[1:-1]]
    leg_m = LineString([start, *middle, end]).length
    coords = [*road, *(list(inverse.transform(*p)) for p in middle), list(location)]
    routing["fire_path"] = {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": {"road_end_index": len(road)-1, "terrain_m": leg_m,
                       "total_m": routing["distance_m"]+leg_m,
                       "simulated": True, "approvable": False},
    }
