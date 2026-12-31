"""Build reproducible 4 km course datasets from public endpoints."""

import csv
import hashlib
import io
import json
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

import httpx
from shapely.geometry import LineString, box, mapping
from app.sector_ingest import _open_meteo_weather, _projected_square

SITES = {
    "liangshan": ("凉山 · 泸山", 102.253, 27.833),
    "tianmushan": ("浙江 · 天目山", 119.443, 30.344),
    "daxinganling": ("大兴安岭 · 加格达奇", 124.122, 50.454),
}
ELEV = "https://api.open-meteo.com/v1/elevation"
MET = "https://api.open-meteo.com/v1/forecast"
OSM = "https://api.openstreetmap.org/api/0.6/map"
FIRMS = "https://firms.modaps.eosdis.nasa.gov/data/active_fire/modis-c6.1/csv/MODIS_C6_1_Global_7d.csv"


def now():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def fetch(url, **params):
    for attempt in range(4):
        try:
            resp = httpx.get(url, params=params, timeout=40, follow_redirects=True)
            resp.raise_for_status()
            return resp
        except httpx.HTTPError:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def roads(bounds):
    extent = [bounds[k] for k in ("west", "south", "east", "north")]
    response = fetch(OSM, bbox=",".join(map(str, extent)))
    tree = ET.fromstring(response.content)
    nodes = {n.get("id"): (float(n.get("lon")), float(n.get("lat"))) for n in tree.findall("node")}
    features = []
    for way in tree.findall("way"):
        props = {
            t.get("k"): t.get("v")
            for t in way.findall("tag")
            if t.get("k")
            in {
                "highway",
                "waterway",
                "natural",
                "water",
                "landuse",
                "access",
                "oneway",
                "bridge",
                "tunnel",
                "layer",
                "motor_vehicle",
            }
        }
        if props.get("highway") in {
            "track",
            "service",
            "residential",
            "tertiary",
            "secondary",
            "primary",
            "unclassified",
            "road",
        }:
            props["kind"] = "road"
        elif props.get("natural") != "water" and "waterway" not in props and props.get("landuse") != "forest":
            continue
        line = LineString([nodes[n.get("ref")] for n in way.findall("nd")]).intersection(box(*extent))
        if not line.is_empty and line.geom_type in {"LineString", "MultiLineString"}:
            features.append(dict(type="Feature", id=way.get("id"), properties=props, geometry=mapping(line)))
    return dict(type="FeatureCollection", features=features), str(response.url)


def fire_rows(bounds, raw):
    table = io.StringIO()
    writer = csv.writer(table)
    writer.writerow(["latitude", "longitude", "acq_datetime", "confidence", "frp"])
    dates = []
    for row in csv.DictReader(io.StringIO(raw.decode())):
        dates.append(row["acq_date"])
        if (
            bounds["south"] <= float(row["latitude"]) <= bounds["north"]
            and bounds["west"] <= float(row["longitude"]) <= bounds["east"]
        ):
            t = row["acq_time"].zfill(4)
            writer.writerow(
                [
                    row["latitude"],
                    row["longitude"],
                    row["acq_date"] + "T" + t[:2] + ":" + t[2:] + ":00Z",
                    float(row["confidence"]) / 100,
                    row["frp"],
                ]
            )
    return table.getvalue(), dict(
        window=[min(dates), max(dates)],
        dataset_sha256=hashlib.sha256(raw).hexdigest(),
        status="collected",
        source_url=FIRMS,
        collected_at=now(),
    )


def collect(key, provider="copernicus"):
    name, lon, lat = SITES[key]
    epsg, _, reverse, x, y, bounds = _projected_square(lon, lat)
    folder = Path("data") / ".capture" / key
    folder.mkdir(parents=True, exist_ok=True)
    coords = [reverse.transform(x - 2000 + c * 100, y + 2000 - r * 100) for r in range(41) for c in range(41)]
    if provider == "openmeteo":
        elevation_url = ELEV
        heights = []
        for i in range(0, len(coords), 100):
            part = folder / f"dem{i}.json"
            batch = coords[i : i + 100]
            if not part.exists():
                time.sleep(8)
                result = fetch(
                    ELEV,
                    latitude=",".join(f"{b:.6f}" for a, b in batch),
                    longitude=",".join(f"{a:.6f}" for a, b in batch),
                ).json()["elevation"]
                if len(result) != len(batch) or None in result:
                    raise ValueError("DEM incomplete")
                part.write_text(json.dumps(result))
            heights.extend(json.loads(part.read_text()))
    else:
        import math

        tile = f"Copernicus_DSM_COG_10_N{int(lat):02}_00_E{int(lon):03}_00_DEM"
        elevation_url = f"https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com/{tile}/{tile}.tif"
        import tifffile

        def chunk(start, size):
            path = folder / f"{tile}-{start}-{size}.bin"
            if not path.exists():
                for attempt in range(5):
                    try:
                        r = httpx.get(
                            elevation_url, headers={"Range": f"bytes={start}-{start + size - 1}"}, timeout=35
                        )
                        if (
                            r.status_code != 206
                            or len(r.content) != size
                            or not r.headers["content-range"].startswith(f"bytes {start}-")
                        ):
                            raise ValueError("Invalid COG segment")
                        path.write_bytes(r.content)
                        break
                    except (httpx.HTTPError, ValueError):
                        if attempt == 4:
                            raise
                        time.sleep(2**attempt)
            return path.read_bytes()

        with tifffile.TiffFile(io.BytesIO(chunk(0, 16384))) as tif:
            page = tif.pages[0]
            print(page.shape, page.tilewidth, page.compression, page.predictor, flush=True)
            tiles = {}
            heights = []
            for a, b in coords:
                col = round((a - int(lon)) * page.imagewidth)
                row = round((int(lat) + 1 - b) * page.imagelength)
                index = (row // page.tilelength) * math.ceil(page.imagewidth / page.tilewidth) + col // page.tilewidth
                if index not in tiles:
                    blob = chunk(page.dataoffsets[index], page.databytecounts[index])
                    if page.predictor == 3 and page.compression == 8 and page.dtype.name == "float32":
                        import zlib
                        import numpy as np

                        stream = np.frombuffer(zlib.decompress(blob), dtype=np.uint8).reshape(page.tilelength, -1)
                        restored = np.cumsum(stream, axis=1, dtype=np.uint8).reshape(
                            page.tilelength, 4, page.tilewidth
                        )
                        tiles[index] = restored.transpose(0, 2, 1).copy().view(">f4")[:, :, 0]
                    else:
                        tiles[index] = page.decode(blob, index)[0][0, :, :, 0]
                heights.append(float(tiles[index][row % page.tilelength, col % page.tilewidth]))
        if not all(math.isfinite(v) and -500 <= v <= 9000 for v in heights):
            raise ValueError("Invalid DEM")
    dem = dict(
        rows=41,
        cols=41,
        values=[heights[i : i + 41] for i in range(0, 1681, 41)],
        unit="m",
        grid_spacing_m=100,
        grid_projected_crs=f"EPSG:{epsg}",
        grid_x_min=x - 2000,
        grid_y_max=y + 2000,
        grid_spacing_projected_m=100,
        product="Copernicus GLO-30" if provider == "copernicus" else "Open-Meteo Elevation / Copernicus GLO-90",
    )
    print(key, min(heights), max(heights), flush=True)
    osm, url = roads(bounds)
    print("OSM", len(osm["features"]), flush=True)
    resp = fetch(
        MET,
        latitude=lat,
        longitude=lon,
        current="temperature_2m,relative_humidity_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m,precipitation,weather_code",
        daily="precipitation_sum",
        past_days=10,
        forecast_days=1,
        timezone="UTC",
    )
    weather = _open_meteo_weather(resp.json())
    weather["is_thunderstorm"] = resp.json()["current"]["weather_code"] in (95, 96, 99)
    print(weather, flush=True)
    filtered, metadata = fire_rows(bounds, fetch(FIRMS).content)
    captured = now()
    sector = key + "_4km"
    sid = sector + "_" + captured[:19].replace("-", "").replace(":", "")
    dest = Path("data/seeds") / sid
    dest.mkdir(exist_ok=False)
    files = {}
    for src, filename, obj, link, credit, license_name in [
        (
            "dem",
            "dem.json",
            dem,
            elevation_url,
            "Copernicus DEM / ESA" if provider == "copernicus" else "Open-Meteo / Copernicus DEM",
            dem["product"],
        ),
        ("weather", "weather.json", weather, str(resp.url), "Open-Meteo", "CC BY 4.0"),
        ("osm", "osm.geojson", osm, url, "© OpenStreetMap contributors", "ODbL 1.0"),
        ("firms", "firms.csv", filtered, FIRMS, "NASA FIRMS", "NASA Earthdata"),
    ]:
        raw = (obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)).encode()
        (dest / filename).write_bytes(raw)
        files[src] = dict(
            path=filename,
            sha256=hashlib.sha256(raw).hexdigest(),
            source_url=link,
            license=license_name,
            attribution=credit,
            collected_at=captured,
            status="collected",
        )
    files["firms"].update(metadata)
    manifest = dict(
        snapshot_id=sid,
        sector_id=sector,
        name=name,
        bbox=bounds,
        crs="EPSG:4326",
        grid_spacing_m=100,
        captured_at=captured,
        files=files,
        teaching_example=False,
        verified_source=True,
        license="see files",
        attribution="see files",
        historical_replay=True,
    )
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    import sys
    import traceback

    failed = False
    for key in sys.argv[1:] or SITES:
        try:
            collect(key)
        except Exception:
            failed = True
            traceback.print_exc()
    sys.exit(int(failed))
