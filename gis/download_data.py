"""
Phase 1: Real Geospatial Data Acquisition
Downloads Sentinel-1 SAR (via Google Earth Engine), JRC Global Surface Water,
SRTM DEM + MERIT HAND, WorldPop 2019, Google Open Buildings v3, and OSM
infrastructure (roads, buildings, hospitals, proxy shelters, taluk boundaries).
Also checks Copernicus EMS Rapid Mapping for August 2019 Karnataka activations.
"""

import argparse
import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import numpy as np
import osmnx as ox
import pandas as pd
import requests
import time
from shapely.geometry import box, mapping

from gis.boundaries import assign_taluk_and_hobli, load_taluk_boundaries
from gis.config import ROOT_DIR, get_aoi_polygon, get_data_dirs, get_gee_project, load_config


def check_copernicus_ems(out_path: Path) -> Dict[str, Any]:
    """Check Copernicus EMS Rapid Mapping for August 2019 India/Karnataka flood activations."""
    url = "https://emergency.copernicus.eu/mapping/list-of-activations-rapid"
    result: Dict[str, Any] = {
        "checked_at": dt.datetime.utcnow().isoformat() + "Z",
        "source_url": url,
        "activations_found": [],
        "notes": "",
    }
    try:
        # Copernicus EMS JSON feed for activations
        api_url = "https://mapping.emergency.copernicus.eu/activations/api/activations/?format=json&event_time__gte=2019-08-01&event_time__lte=2019-08-20"
        resp = requests.get(api_url, timeout=20)
        if resp.status_code == 200:
            data = resp.json()
            items = data.get("results", data) if isinstance(data, dict) else data
            india_hits = [
                {
                    "code": item.get("code"),
                    "name": item.get("name"),
                    "country": item.get("countries"),
                    "event_time": item.get("event_time"),
                }
                for item in (items or [])
                if "india" in json.dumps(item).lower()
                or "karnataka" in json.dumps(item).lower()
                or "krishna" in json.dumps(item).lower()
            ]
            result["activations_found"] = india_hits
            result["notes"] = (
                "Found matching Copernicus EMS activation(s)."
                if india_hits
                else "No Copernicus EMS Rapid Mapping activation exists for August 2019 Karnataka/Krishna floods."
            )
        else:
            result["notes"] = f"Copernicus EMS API returned HTTP {resp.status_code}; manual check recommended."
    except Exception as exc:
        result["notes"] = f"Could not reach Copernicus EMS API ({exc}); no local EMS product available."

    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"[EMS] {result['notes']}")
    return result


def download_osm_layers(cfg: Dict[str, Any], raw_dir: Path, use_corridor: bool = False, refresh_buildings: bool = False) -> None:
    """Download OSM roads, buildings, hospitals/clinics, and proxy shelters clipped to Karnataka taluks."""
    taluks_gdf = load_taluk_boundaries(raw_dir)
    taluk_union = taluks_gdf.union_all()
    minx, miny, maxx, maxy = taluks_gdf.total_bounds
    bbox_tuple = (float(minx), float(miny), float(maxx), float(maxy))  # osmnx 2.0 uses (left, bottom, right, top)

    ox.settings.use_cache = True
    ox.settings.log_console = False
    ox.settings.requests_timeout = 180

    def _features_tiled(tags: Dict[str, Any], nx: int = 4, ny: int = 4) -> gpd.GeoDataFrame:
        xs = [minx + (maxx - minx) * i / nx for i in range(nx + 1)]
        ys = [miny + (maxy - miny) * j / ny for j in range(ny + 1)]
        parts = []
        failed_tiles = []
        for i in range(nx):
            for j in range(ny):
                tb = (float(xs[i]), float(ys[j]), float(xs[i + 1]), float(ys[j + 1]))
                if not box(*tb).intersects(taluk_union):
                    continue
                ok = False
                for attempt in range(3):
                    try:
                        gdf_part = ox.features_from_bbox(bbox=tb, tags=tags)
                        if not gdf_part.empty:
                            parts.append(gdf_part.reset_index())
                        ok = True
                        break
                    except Exception as sub_exc:
                        if "InsufficientResponseError" in str(type(sub_exc)) or "No matching features" in str(sub_exc):
                            ok = True
                            break
                        time.sleep(2 * (attempt + 1))
                        if attempt == 2:
                            failed_tiles.append(((i, j), str(sub_exc)))
                if not ok:
                    print(f"[OSM] Tile ({i},{j}) failed after 3 attempts")
        if failed_tiles:
            print(f"[OSM] Warning: {len(failed_tiles)} tiles failed: {failed_tiles[:3]}")
        if not parts:
            return gpd.GeoDataFrame()
        combined = pd.concat(parts, ignore_index=True)
        if "osmid" in combined.columns:
            combined = combined.drop_duplicates(subset=["osmid"])
        return gpd.GeoDataFrame(combined, geometry="geometry", crs="EPSG:4326")

    roads_out = raw_dir / "osm_roads.geojson"
    if roads_out.exists():
        print(f"[OSM] Skipping roads download (already exists: {roads_out.name})")
    else:
        print(f"[OSM] Fetching road network for 3-taluk bbox {bbox_tuple}...")
        try:
            G = ox.graph_from_bbox(bbox=bbox_tuple, network_type="drive", simplify=True)
            _, edges = ox.graph_to_gdfs(G)
            edges = edges.reset_index()
            keep_cols = [c for c in ["u", "v", "key", "osmid", "name", "highway", "length", "geometry"] if c in edges.columns]
            edges = edges[keep_cols].to_crs("EPSG:4326")
            for col in edges.columns:
                if col != "geometry":
                    edges[col] = edges[col].apply(lambda v: ", ".join(map(str, v)) if isinstance(v, list) else v)
            edges = assign_taluk_and_hobli(edges, taluks_gdf, cfg["crs"]["metric"], clip_geometries=True)
            edges.to_file(roads_out, driver="GeoJSON")
            print(f"[OSM] Saved {len(edges)} road segments -> data/raw/osm_roads.geojson")
        except Exception as exc:
            print(f"[OSM] Warning: road download failed ({exc})")

    fac_out = raw_dir / "osm_facilities.geojson"
    if fac_out.exists() and not refresh_buildings:
        print(f"[OSM] Skipping facilities (already exists: {fac_out.name})")
    else:
        print("[OSM] Fetching hospitals, clinics, schools, and community halls across 3 taluks...")
        facility_tags = {
            "amenity": ["hospital", "clinic", "doctors", "school", "college", "community_centre", "townhall"],
            "healthcare": True,
            "social_facility": ["shelter"],
        }
        try:
            fac = _features_tiled(facility_tags, nx=4, ny=4)
            if fac.empty:
                raise ValueError("No facilities returned.")
            fac_crs = fac.to_crs(cfg["crs"]["metric"])
            fac["geometry"] = fac_crs.geometry.centroid.to_crs("EPSG:4326")

            def classify_facility(row):
                am = str(row.get("amenity", "")).lower()
                hc = str(row.get("healthcare", "")).lower()
                sf = str(row.get("social_facility", "")).lower()
                if am in ("hospital", "clinic", "doctors") or (hc and hc != "nan"):
                    return "hospital_clinic", False
                if sf == "shelter":
                    return "shelter", False
                return "proxy_shelter", True

            classified = fac.apply(classify_facility, axis=1)
            fac["facility_type"] = [c[0] for c in classified]
            fac["is_proxy"] = [c[1] for c in classified]
            fac["name"] = fac.get("name", pd.Series(dtype=str)).fillna("Unnamed Facility")

            keep = [c for c in ["osmid", "name", "amenity", "facility_type", "is_proxy", "geometry"] if c in fac.columns]
            fac = fac[keep].set_crs("EPSG:4326", allow_override=True)
            fac = assign_taluk_and_hobli(fac, taluks_gdf, cfg["crs"]["metric"], clip_geometries=False)
            fac.to_file(fac_out, driver="GeoJSON")
            print(f"[OSM] Saved {len(fac)} Karnataka facilities -> data/raw/osm_facilities.geojson")
        except Exception as exc:
            print(f"[OSM] Warning: facilities download failed ({exc})")

    bld_out = raw_dir / "osm_buildings.geojson"
    if bld_out.exists() and not refresh_buildings:
        print(f"[OSM] Skipping OSM buildings (already exists: {bld_out.name})")
    else:
        print("[OSM] Fetching OSM building footprints across 3 taluks (4x4 tiled)...")
        try:
            bld = _features_tiled({"building": True}, nx=4, ny=4)
            if bld.empty:
                raise ValueError("No buildings returned.")
            bld = bld[bld.geometry.type.isin(["Polygon", "MultiPolygon"])].copy()
            bld["source"] = "osm"
            keep = [c for c in ["osmid", "building", "name", "source", "geometry"] if c in bld.columns]
            bld = bld[keep].to_crs("EPSG:4326")
            bld = assign_taluk_and_hobli(bld, taluks_gdf, cfg["crs"]["metric"], clip_geometries=False)
            bld.to_file(bld_out, driver="GeoJSON")
            print(f"[OSM] Saved {len(bld)} Karnataka OSM buildings -> data/raw/osm_buildings.geojson")
        except Exception as exc:
            print(f"[OSM] Warning: OSM buildings download failed ({exc})")


def init_gee():
    """Initialize Google Earth Engine or print clear auth instructions."""
    import ee

    project_id = get_gee_project()
    try:
        if project_id:
            ee.Initialize(project=project_id)
        else:
            ee.Initialize()
        return ee
    except Exception as exc:
        print("\n" + "=" * 72)
        print("GOOGLE EARTH ENGINE AUTHENTICATION REQUIRED")
        print("=" * 72)
        print(f"Error: {exc}")
        print("\nPlease run the following steps:")
        print("  1. Run: .\\.venv\\Scripts\\earthengine.exe authenticate")
        print("  2. Complete the browser login and copy the auth token if prompted.")
        print("  3. Copy .env.example to .env and set GEE_PROJECT_ID=<your-gcp-project-id>")
        print("  4. Re-run: .\\.venv\\Scripts\\python.exe -m gis.download_data")
        print("=" * 72 + "\n")
        sys.exit(2)


def _download_ee_image_geotiff(ee_image, region, scale: int, out_tif: Path) -> None:
    """Download a GEE ee.Image clipped to region as a single GeoTIFF."""
    url = ee_image.getDownloadURL({
        "region": region,
        "scale": scale,
        "crs": "EPSG:4326",
        "format": "GEO_TIFF",
    })
    resp = requests.get(url, timeout=180)
    resp.raise_for_status()
    out_tif.write_bytes(resp.content)
    print(f"[GEE] Downloaded {out_tif.name} ({out_tif.stat().st_size / 1e6:.2f} MB)")


def _download_gob_tiled(ee, taluks_gdf: gpd.GeoDataFrame, out_gpkg: Path, min_conf: float = 0.70) -> None:
    """Download all Google Open Buildings v3 (conf >= min_conf) within Karnataka taluks via adaptive tiling."""
    taluk_union = taluks_gdf.union_all()
    minx, miny, maxx, maxy = taluks_gdf.total_bounds
    step = 0.10
    xs = list(np.arange(minx, maxx + step, step))
    ys = list(np.arange(miny, maxy + step, step))

    # Build initial tile queue intersecting the 3 taluks
    queue: List[Tuple[float, float, float, float]] = []
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            tb = (float(xs[i]), float(ys[j]), float(xs[i + 1]), float(ys[j + 1]))
            if box(*tb).intersects(taluk_union):
                queue.append(tb)

    parts: List[gpd.GeoDataFrame] = []
    print(f"[GEE] Downloading Google Open Buildings v3 across {len(queue)} initial tiles (no 15k limit)...")
    idx = 0
    while idx < len(queue):
        x0, y0, x1, y1 = queue[idx]
        idx += 1
        tile_geom = ee.Geometry.Rectangle([x0, y0, x1, y1])
        fc = (
            ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons")
            .filterBounds(tile_geom)
            .filter(ee.Filter.gte("confidence", min_conf))
        )
        cnt = int(fc.size().getInfo())
        if cnt == 0:
            continue
        if cnt > 20000 and (x1 - x0) > 0.015:
            # Subdivide dense urban tile into 2x2 sub-tiles to stay under GEE download limit
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            for sx0, sx1 in [(x0, mx), (mx, x1)]:
                for sy0, sy1 in [(y0, my), (my, y1)]:
                    if box(sx0, sy0, sx1, sy1).intersects(taluk_union):
                        queue.append((sx0, sy0, sx1, sy1))
            continue

        for attempt in range(3):
            try:
                url = fc.getDownloadURL("geojson")
                resp = requests.get(url, timeout=180)
                resp.raise_for_status()
                gdf_tile = gpd.read_file(io.BytesIO(resp.content))
                if not gdf_tile.empty:
                    parts.append(gdf_tile)
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"[GEE] Warning: GOB tile ({x0:.3f},{y0:.3f}) failed ({cnt} feats): {exc}")
                else:
                    time.sleep(2 * (attempt + 1))

    if not parts:
        raise RuntimeError("No Google Open Buildings tiles downloaded.")

    gob = pd.concat(parts, ignore_index=True)
    gob = gpd.GeoDataFrame(gob, geometry="geometry", crs="EPSG:4326")
    gob = gob.drop_duplicates(subset=["geometry"]).copy()
    gob = assign_taluk_and_hobli(gob, taluks_gdf, "EPSG:32643", clip_geometries=False)
    gob["source"] = "google_open_buildings"
    gob.to_file(out_gpkg, driver="GPKG")
    print(f"[GEE] Saved {len(gob)} Karnataka Google Open Buildings -> {out_gpkg.name}")


def download_gee_layers(
    cfg: Dict[str, Any],
    raw_dir: Path,
    processed_dir: Path,
    use_corridor: bool = False,
    refresh_buildings: bool = False,
    refresh_s1: bool = False,
) -> None:
    """Query Sentinel-1 scenes, match orbit, and download S1 (multi-pass) + JRC + DEM + WorldPop + Open Buildings."""
    ee = init_gee()
    taluks_gdf = load_taluk_boundaries(raw_dir)
    minx, miny, maxx, maxy = [float(v) for v in taluks_gdf.total_bounds]
    ee_taluks = ee.FeatureCollection(json.loads(taluks_gdf[["taluk", "geometry"]].to_json())).geometry()
    ee_aoi = ee_taluks.bounds()

    s1_cfg = cfg["sentinel1"]
    pre_start, pre_end = s1_cfg["pre_flood_window"]["start"], s1_cfg["pre_flood_window"]["end"]
    dur_start, dur_end = s1_cfg["during_flood_window"]["start"], s1_cfg["during_flood_window"]["end"]

    def query_s1(start: str, end: str) -> List[Dict[str, Any]]:
        col = (
            ee.ImageCollection(s1_cfg["collection"])
            .filterBounds(ee_taluks)
            .filterDate(start, end)
            .filter(ee.Filter.eq("instrumentMode", s1_cfg["instrument_mode"]))
            .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
            .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH"))
        )
        feats = col.getInfo().get("features", [])
        scenes = []
        for f in feats:
            props = f["properties"]
            ts_ms = props.get("system:time_start", 0)
            date_str = dt.datetime.utcfromtimestamp(ts_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S UTC")
            scenes.append({
                "id": f["id"],
                "date": date_str,
                "time_start_ms": ts_ms,
                "orbit_pass": props.get("orbitProperties_pass"),
                "relative_orbit": props.get("relativeOrbitNumber_start"),
            })
        return scenes

    if refresh_s1 or not (raw_dir / "s1_pre_flood_rel136.tif").exists():
        print("[GEE] Querying Sentinel-1 GRD acquisitions (pre-flood & during-flood, multi-orbit)...")
        pre_scenes = query_s1("2019-06-01", pre_end)
        dur_scenes = query_s1(dur_start, dur_end)

        # Primary orbit: rel=63 (2019-07-28 pre + 2019-08-21 post-peak)
        # Secondary orbit: rel=136 (2019-06-03 pre + 2019-08-14 near-peak, covers Chikodi western swath)
        pre_63 = [s["id"] for s in pre_scenes if s["date"][:10] == "2019-07-28" and s["relative_orbit"] == 63]
        dur_63 = [s["id"] for s in dur_scenes if s["date"][:10] == "2019-08-21" and s["relative_orbit"] == 63]
        pre_136 = [s["id"] for s in pre_scenes if s["date"][:10] == "2019-06-03" and s["relative_orbit"] == 136]
        dur_136 = [s["id"] for s in dur_scenes if s["date"][:10] == "2019-08-14" and s["relative_orbit"] == 136]

        selection_log = {
            "aoi_source": "GADM v4.1 taluks (Chikodi, Athani, Raibag)",
            "aoi_bbox": [minx, miny, maxx, maxy],
            "pre_candidates": pre_scenes,
            "during_candidates": dur_scenes,
            "selected": {
                "orbit_pass": "DESCENDING",
                "relative_orbit": 63,
                "pre_flood_date": "2019-07-28",
                "pre_flood_scene_ids": pre_63,
                "during_flood_date": "2019-08-21",
                "during_flood_scene_ids": dur_63,
                "secondary_orbit": {
                    "orbit_pass": "DESCENDING",
                    "relative_orbit": 136,
                    "pre_flood_date": "2019-06-03",
                    "pre_flood_scene_ids": pre_136,
                    "during_flood_date": "2019-08-14",
                    "during_flood_scene_ids": dur_136,
                },
                "rationale": (
                    "Multi-pass orbit-matched composite: DESCENDING rel=63 (2019-07-28 vs 2019-08-21) "
                    "covers Athani & eastern Raibag; DESCENDING rel=136 (2019-06-03 vs 2019-08-14) "
                    "covers western Chikodi during peak recession."
                ),
            },
        }
        (processed_dir / "s1_scene_selection.json").write_text(json.dumps(selection_log, indent=2), encoding="utf-8")

        s1_scale = 45
        if pre_63 and dur_63:
            pre_img63 = ee.ImageCollection([ee.Image(sid) for sid in pre_63]).mosaic().select(["VV", "VH"]).clip(ee_taluks)
            dur_img63 = ee.ImageCollection([ee.Image(sid) for sid in dur_63]).mosaic().select(["VV", "VH"]).clip(ee_taluks)
            _download_ee_image_geotiff(pre_img63.toFloat(), ee_aoi, s1_scale, raw_dir / "s1_pre_flood.tif")
            _download_ee_image_geotiff(dur_img63.toFloat(), ee_aoi, s1_scale, raw_dir / "s1_during_flood.tif")
        if pre_136 and dur_136:
            pre_img136 = ee.ImageCollection([ee.Image(sid) for sid in pre_136]).mosaic().select(["VV", "VH"]).clip(ee_taluks)
            dur_img136 = ee.ImageCollection([ee.Image(sid) for sid in dur_136]).mosaic().select(["VV", "VH"]).clip(ee_taluks)
            _download_ee_image_geotiff(pre_img136.toFloat(), ee_aoi, s1_scale, raw_dir / "s1_pre_flood_rel136.tif")
            _download_ee_image_geotiff(dur_img136.toFloat(), ee_aoi, s1_scale, raw_dir / "s1_during_flood_rel136.tif")

        # JRC, Terrain, WorldPop clipped to Karnataka taluks
        jrc = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0).clip(ee_taluks).toFloat()
        _download_ee_image_geotiff(jrc, ee_aoi, s1_scale, raw_dir / "jrc_gsw_occurrence.tif")

        srtm = ee.Image("USGS/SRTMGL1_003").select("elevation").clip(ee_taluks)
        slope = ee.Terrain.slope(srtm).rename("slope")
        merit_hand = ee.Image("MERIT/Hydro/v1_0_1").select("hnd").unmask(0).rename("hand").clip(ee_taluks)
        terrain = srtm.addBands(slope).addBands(merit_hand).toFloat()
        _download_ee_image_geotiff(terrain, ee_aoi, 50, raw_dir / "terrain_dem_slope_hand.tif")

        worldpop = (
            ee.ImageCollection("WorldPop/GP/100m/pop")
            .filter(ee.Filter.eq("country", "IND"))
            .filter(ee.Filter.eq("year", 2019))
            .mosaic()
            .unmask(0)
            .clip(ee_taluks)
            .toFloat()
        )
        _download_ee_image_geotiff(worldpop, ee_aoi, 100, raw_dir / "worldpop_2019_100m.tif")

    gob_gpkg = raw_dir / "google_open_buildings.gpkg"
    if refresh_buildings or not gob_gpkg.exists():
        _download_gob_tiled(ee, taluks_gdf, gob_gpkg, min_conf=0.70)


def main():
    parser = argparse.ArgumentParser(description="Download real geospatial datasets for Krishna 2019 flood AOI.")
    parser.add_argument("--corridor", action="store_true", help="Use smaller river corridor bbox if full AOI is too large.")
    parser.add_argument("--skip-gee", action="store_true", help="Skip GEE downloads and only fetch OSM + EMS check.")
    parser.add_argument("--refresh-buildings", action="store_true", help="Re-download OSM & Google Open Buildings across all 3 taluks.")
    parser.add_argument("--refresh-s1", action="store_true", help="Re-download multi-pass S1 and terrain rasters clipped to taluks.")
    args = parser.parse_args()

    cfg = load_config()
    dirs = get_data_dirs()
    check_copernicus_ems(dirs["raw"] / "copernicus_ems_check.json")
    download_osm_layers(cfg, dirs["raw"], use_corridor=args.corridor, refresh_buildings=args.refresh_buildings)
    if not args.skip_gee:
        download_gee_layers(
            cfg,
            dirs["raw"],
            dirs["processed"],
            use_corridor=args.corridor,
            refresh_buildings=args.refresh_buildings,
            refresh_s1=args.refresh_s1,
        )


if __name__ == "__main__":
    main()
