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
import osmnx as ox
import pandas as pd
import requests
from shapely.geometry import box, mapping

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


def download_osm_layers(cfg: Dict[str, Any], raw_dir: Path, use_corridor: bool = False) -> None:
    """Download OSM roads, buildings, hospitals/clinics, and proxy shelters (schools/community halls)."""
    aoi_poly = get_aoi_polygon(cfg, use_corridor=use_corridor)
    minx, miny, maxx, maxy = aoi_poly.bounds
    bbox_tuple = (minx, miny, maxx, maxy)  # osmnx 2.0 uses (left, bottom, right, top)

    ox.settings.use_cache = True
    ox.settings.log_console = False
    ox.settings.requests_timeout = 180

    def _features_tiled(tags: Dict[str, Any], nx: int = 2, ny: int = 2) -> gpd.GeoDataFrame:
        xs = [minx + (maxx - minx) * i / nx for i in range(nx + 1)]
        ys = [miny + (maxy - miny) * j / ny for j in range(ny + 1)]
        parts = []
        for i in range(nx):
            for j in range(ny):
                tb = (xs[i], ys[j], xs[i + 1], ys[j + 1])
                try:
                    gdf_part = ox.features_from_bbox(bbox=tb, tags=tags)
                    if not gdf_part.empty:
                        parts.append(gdf_part.reset_index())
                except Exception as sub_exc:
                    if "InsufficientResponseError" not in str(type(sub_exc)):
                        print(f"[OSM] Tile ({i},{j}) note: {sub_exc}")
        if not parts:
            return gpd.GeoDataFrame()
        combined = pd.concat(parts, ignore_index=True)
        if "osmid" in combined.columns:
            combined = combined.drop_duplicates(subset=["osmid"])
        return gpd.GeoDataFrame(combined, geometry="geometry", crs="EPSG:4326")

    roads_out = raw_dir / "osm_roads.geojson"
    if roads_out.exists():
        print(f"[OSM] Skipping roads (already exists: {roads_out.name})")
    else:
        print(f"[OSM] Fetching road network for bbox {bbox_tuple}...")
        try:
            G = ox.graph_from_bbox(bbox=bbox_tuple, network_type="drive", simplify=True)
            _, edges = ox.graph_to_gdfs(G)
            edges = edges.reset_index()
            keep_cols = [c for c in ["u", "v", "key", "osmid", "name", "highway", "length", "geometry"] if c in edges.columns]
            edges = edges[keep_cols].to_crs("EPSG:4326")
            for col in edges.columns:
                if col != "geometry":
                    edges[col] = edges[col].apply(lambda v: ", ".join(map(str, v)) if isinstance(v, list) else v)
            edges.to_file(roads_out, driver="GeoJSON")
            print(f"[OSM] Saved {len(edges)} road segments -> data/raw/osm_roads.geojson")
        except Exception as exc:
            print(f"[OSM] Warning: road download failed ({exc})")

    print("[OSM] Fetching hospitals, clinics, schools, and community halls (proxy shelters)...")
    facility_tags = {
        "amenity": ["hospital", "clinic", "doctors", "school", "college", "community_centre", "townhall"],
        "healthcare": True,
        "social_facility": ["shelter"],
    }
    try:
        fac = _features_tiled(facility_tags, nx=2, ny=2)
        if fac.empty:
            raise ValueError("No facilities returned.")
        # Convert polygons to centroids for clean point layer while keeping name & type
        fac_crs = fac.to_crs("EPSG:32643")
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
        fac.to_file(raw_dir / "osm_facilities.geojson", driver="GeoJSON")
        print(f"[OSM] Saved {len(fac)} facilities -> data/raw/osm_facilities.geojson")
    except Exception as exc:
        print(f"[OSM] Warning: facilities download failed ({exc})")

    print("[OSM] Fetching OSM building footprints (noting rural completeness gaps)...")
    try:
        bld = _features_tiled({"building": True}, nx=2, ny=2)
        if bld.empty:
            raise ValueError("No buildings returned.")
        bld = bld[bld.geometry.type.isin(["Polygon", "MultiPolygon"])].copy()
        bld["source"] = "osm"
        keep = [c for c in ["osmid", "building", "name", "source", "geometry"] if c in bld.columns]
        bld = bld[keep].to_crs("EPSG:4326")
        bld.to_file(raw_dir / "osm_buildings.geojson", driver="GeoJSON")
        print(f"[OSM] Saved {len(bld)} OSM buildings -> data/raw/osm_buildings.geojson")
    except Exception as exc:
        print(f"[OSM] Warning: OSM buildings download failed ({exc})")

    print("[OSM] Fetching taluk/admin boundaries for Chikodi, Athani, Raibag...")
    try:
        places = [
            "Chikodi, Belagavi, Karnataka, India",
            "Athani, Belagavi, Karnataka, India",
            "Raibag, Belagavi, Karnataka, India",
        ]
        gdfs = []
        for p in places:
            try:
                g = ox.geocode_to_gdf(p)
                g["taluk_query"] = p.split(",")[0]
                gdfs.append(g)
            except Exception:
                pass
        if gdfs:
            taluks = pd.concat(gdfs, ignore_index=True)
            taluks = gpd.GeoDataFrame(taluks, geometry="geometry", crs="EPSG:4326")
            taluks.to_file(raw_dir / "taluks.geojson", driver="GeoJSON")
            print(f"[OSM] Saved {len(taluks)} taluk boundaries -> data/raw/taluks.geojson")
    except Exception as exc:
        print(f"[OSM] Warning: taluk boundary fetch failed ({exc})")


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


def download_gee_layers(cfg: Dict[str, Any], raw_dir: Path, processed_dir: Path, use_corridor: bool = False) -> None:
    """Query Sentinel-1 scenes, match orbit, and download S1 + JRC + DEM + WorldPop + Open Buildings."""
    ee = init_gee()
    aoi_poly = get_aoi_polygon(cfg, use_corridor=use_corridor)
    minx, miny, maxx, maxy = aoi_poly.bounds
    ee_aoi = ee.Geometry.Rectangle([minx, miny, maxx, maxy])

    s1_cfg = cfg["sentinel1"]
    pre_start, pre_end = s1_cfg["pre_flood_window"]["start"], s1_cfg["pre_flood_window"]["end"]
    dur_start, dur_end = s1_cfg["during_flood_window"]["start"], s1_cfg["during_flood_window"]["end"]

    def query_s1(start: str, end: str) -> List[Dict[str, Any]]:
        col = (
            ee.ImageCollection(s1_cfg["collection"])
            .filterBounds(ee_aoi)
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

    print("[GEE] Querying Sentinel-1 GRD acquisitions (pre-flood & during-flood)...")
    pre_scenes = query_s1(pre_start, pre_end)
    dur_scenes = query_s1(dur_start, dur_end)

    # Find matching (orbit_pass, relative_orbit) pairs
    matched_pairs = []
    for d in dur_scenes:
        for p in pre_scenes:
            if d["orbit_pass"] == p["orbit_pass"] and d["relative_orbit"] == p["relative_orbit"]:
                matched_pairs.append((p, d))

    if not matched_pairs:
        raise RuntimeError(
            f"No orbit-matched Sentinel-1 pairs found! Pre={len(pre_scenes)}, During={len(dur_scenes)}"
        )

    # Prefer DESCENDING/ASCENDING pair closest to peak flood (Aug 8-10) and latest July pre-flood
    # Also group scenes by (date_day, orbit) if multiple slices along the same orbit cover the AOI
    matched_pairs.sort(key=lambda pair: (pair[1]["time_start_ms"], pair[0]["time_start_ms"]), reverse=True)
    best_pre, best_dur = matched_pairs[0]
    chosen_orbit_pass = best_dur["orbit_pass"]
    chosen_rel_orbit = best_dur["relative_orbit"]

    # Collect all scenes on the chosen date & orbit (in case AOI spans two consecutive S1 frames)
    pre_day = best_pre["date"][:10]
    dur_day = best_dur["date"][:10]
    pre_ids = [s["id"] for s in pre_scenes if s["date"][:10] == pre_day and s["orbit_pass"] == chosen_orbit_pass and s["relative_orbit"] == chosen_rel_orbit]
    dur_ids = [s["id"] for s in dur_scenes if s["date"][:10] == dur_day and s["orbit_pass"] == chosen_orbit_pass and s["relative_orbit"] == chosen_rel_orbit]

    selection_log = {
        "aoi_bbox": [minx, miny, maxx, maxy],
        "use_corridor": use_corridor,
        "pre_candidates": pre_scenes,
        "during_candidates": dur_scenes,
        "selected": {
            "orbit_pass": chosen_orbit_pass,
            "relative_orbit": chosen_rel_orbit,
            "pre_flood_date": pre_day,
            "pre_flood_scene_ids": pre_ids,
            "during_flood_date": dur_day,
            "during_flood_scene_ids": dur_ids,
            "rationale": (
                f"Selected {chosen_orbit_pass} relative orbit {chosen_rel_orbit} because both "
                f"pre-flood ({pre_day}) and peak-flood ({dur_day}) acquisitions share identical "
                f"viewing geometry (same orbit direction & relative orbit), minimizing incidence-angle bias."
            ),
        },
    }
    (processed_dir / "s1_scene_selection.json").write_text(json.dumps(selection_log, indent=2), encoding="utf-8")
    print(f"[GEE] Selected S1 pair: pre={pre_ids} ({pre_day}), during={dur_ids} ({dur_day}), orbit={chosen_orbit_pass} #{chosen_rel_orbit}")

    pre_img = ee.ImageCollection([ee.Image(sid) for sid in pre_ids]).mosaic().select(["VV", "VH"]).clip(ee_aoi)
    dur_img = ee.ImageCollection([ee.Image(sid) for sid in dur_ids]).mosaic().select(["VV", "VH"]).clip(ee_aoi)

    # Download at 45m scale (50m for 3-band terrain) to stay under GEE 50MB direct download limit for full 3-taluk AOI
    s1_scale = 45
    _download_ee_image_geotiff(pre_img.toFloat(), ee_aoi, s1_scale, raw_dir / "s1_pre_flood.tif")
    _download_ee_image_geotiff(dur_img.toFloat(), ee_aoi, s1_scale, raw_dir / "s1_during_flood.tif")

    # JRC Global Surface Water (occurrence)
    jrc = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0).clip(ee_aoi).toFloat()
    _download_ee_image_geotiff(jrc, ee_aoi, s1_scale, raw_dir / "jrc_gsw_occurrence.tif")

    # SRTM DEM + Slope + MERIT Hydro HAND
    srtm = ee.Image("USGS/SRTMGL1_003").select("elevation").clip(ee_aoi)
    slope = ee.Terrain.slope(srtm).rename("slope")
    merit_hand = ee.Image("MERIT/Hydro/v1_0_1").select("hnd").unmask(0).rename("hand").clip(ee_aoi)
    terrain = srtm.addBands(slope).addBands(merit_hand).toFloat()
    _download_ee_image_geotiff(terrain, ee_aoi, 50, raw_dir / "terrain_dem_slope_hand.tif")

    # WorldPop 2019 India (100m)
    worldpop = (
        ee.ImageCollection("WorldPop/GP/100m/pop")
        .filter(ee.Filter.eq("country", "IND"))
        .filter(ee.Filter.eq("year", 2019))
        .mosaic()
        .unmask(0)
        .clip(ee_aoi)
        .toFloat()
    )
    _download_ee_image_geotiff(worldpop, ee_aoi, 100, raw_dir / "worldpop_2019_100m.tif")

    # Google Open Buildings v3 (high-confidence >= 0.70, capped safely for local GeoJSON)
    print("[GEE] Exporting Google Open Buildings v3 sample/subset for AOI...")
    try:
        ob = (
            ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons")
            .filterBounds(ee_aoi)
            .filter(ee.Filter.gte("confidence", 0.70))
            .limit(15000)
        )
        ob_url = ob.getDownloadURL("geojson")
        resp = requests.get(ob_url, timeout=180)
        resp.raise_for_status()
        (raw_dir / "google_open_buildings.geojson").write_bytes(resp.content)
        print("[GEE] Saved Google Open Buildings -> data/raw/google_open_buildings.geojson")
    except Exception as exc:
        print(f"[GEE] Warning: Google Open Buildings export failed ({exc}); will rely on OSM buildings.")


def main():
    parser = argparse.ArgumentParser(description="Download real geospatial datasets for Krishna 2019 flood AOI.")
    parser.add_argument("--corridor", action="store_true", help="Use smaller river corridor bbox if full AOI is too large.")
    parser.add_argument("--skip-gee", action="store_true", help="Skip GEE downloads and only fetch OSM + EMS check.")
    args = parser.parse_args()

    cfg = load_config()
    dirs = get_data_dirs()
    check_copernicus_ems(dirs["raw"] / "copernicus_ems_check.json")
    download_osm_layers(cfg, dirs["raw"], use_corridor=args.corridor)
    if not args.skip_gee:
        download_gee_layers(cfg, dirs["raw"], dirs["processed"], use_corridor=args.corridor)


if __name__ == "__main__":
    main()
