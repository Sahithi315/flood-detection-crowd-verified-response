"""
Phase 2: Infrastructure Overlay & Exposure Scoring
Merges Google Open Buildings + OSM buildings, overlays flood extent & confidence
with buildings, roads, hospitals/proxy-shelters, and WorldPop 2019 population,
computes nearest accessible facilities, and outputs a 500m exposure grid + GeoJSONs.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterstats import zonal_stats
from shapely.geometry import box
from shapely.strtree import STRtree

from gis.config import get_aoi_polygon, get_data_dirs, load_config


def merge_buildings(osm_path: Path, google_path: Path, metric_crs: str) -> gpd.GeoDataFrame:
    """Merge OSM buildings and Google Open Buildings, removing spatial duplicates."""
    frames = []
    if osm_path.exists():
        osm_b = gpd.read_file(osm_path)
        if not osm_b.empty:
            osm_b["source"] = "osm"
            frames.append(osm_b[["source", "geometry"]].to_crs(metric_crs))

    if google_path.exists():
        gob = gpd.read_file(google_path)
        if not gob.empty:
            gob["source"] = "google_open_buildings"
            gob = gob[["source", "geometry"]].to_crs(metric_crs)
            if frames:
                # Remove Google buildings that overlap existing OSM buildings
                osm_union = frames[0]
                joined = gpd.sjoin(gob, osm_union[["geometry"]], how="left", predicate="intersects")
                gob = gob.loc[joined["index_right"].isna()].copy()
            frames.append(gob)

    if not frames:
        return gpd.GeoDataFrame(columns=["source", "geometry"], crs=metric_crs)
    merged = pd.concat(frames, ignore_index=True)
    return gpd.GeoDataFrame(merged, geometry="geometry", crs=metric_crs)


def _export_with_lite(gdf: gpd.GeoDataFrame, out_path: Path, tol_deg: float) -> None:
    """Save full EPSG:4326 GeoJSON and simplified _lite.geojson."""
    gdf_4326 = gdf.to_crs("EPSG:4326") if not gdf.empty else gdf
    gdf_4326.to_file(out_path, driver="GeoJSON")

    lite_path = out_path.with_name(out_path.stem + "_lite.geojson")
    gdf_lite = gdf_4326.copy()
    if not gdf_lite.empty:
        gdf_lite["geometry"] = gdf_lite.geometry.simplify(tol_deg, preserve_topology=True)
    gdf_lite.to_file(lite_path, driver="GeoJSON")


def run_overlay_exposure() -> Dict[str, Any]:
    cfg = load_config()
    dirs = get_data_dirs()
    raw_dir = dirs["raw"]
    proc_dir = dirs["processed"]

    metric_crs = cfg["crs"]["metric"]
    exp_cfg = cfg["exposure"]
    tol_deg = float(cfg["sentinel1"]["simplify_tolerance_deg"])

    flood_path = proc_dir / "flood_extent.geojson"
    if not flood_path.exists():
        raise FileNotFoundError("flood_extent.geojson not found. Run `python -m gis.flood_detection` first.")

    flood_gdf = gpd.read_file(flood_path)
    if flood_gdf.empty:
        print("[OVERLAY] Warning: Flood extent is empty.")
        return {"affected_buildings": 0, "blocked_roads": 0, "exposure_cells": 0}

    flood_utm = flood_gdf.to_crs(metric_crs)

    # 1. Buildings overlay
    print("[OVERLAY] Merging OSM + Google Open Buildings & intersecting with flood...")
    buildings_utm = merge_buildings(raw_dir / "osm_buildings.geojson", raw_dir / "google_open_buildings.geojson", metric_crs)
    if not buildings_utm.empty:
        bld_buf = flood_utm.copy()
        bld_buf["geometry"] = bld_buf.geometry.buffer(float(exp_cfg["building_buffer_m"]))
        aff_bld = gpd.sjoin(buildings_utm, bld_buf[["confidence_mean", "uncertainty_class", "geometry"]], how="inner", predicate="intersects")
        aff_bld = aff_bld.drop(columns=["index_right"]).drop_duplicates(subset=["geometry"])
    else:
        aff_bld = gpd.GeoDataFrame(columns=["source", "confidence_mean", "uncertainty_class", "geometry"], crs=metric_crs)
    _export_with_lite(aff_bld, proc_dir / "affected_buildings.geojson", tol_deg)

    # 2. Roads overlay
    print("[OVERLAY] Identifying potentially blocked/flooded road segments...")
    roads_path = raw_dir / "osm_roads.geojson"
    if roads_path.exists():
        roads_utm = gpd.read_file(roads_path).to_crs(metric_crs)
        rd_buf = flood_utm.copy()
        rd_buf["geometry"] = rd_buf.geometry.buffer(float(exp_cfg["road_buffer_m"]))
        blk_roads = gpd.sjoin(roads_utm, rd_buf[["confidence_mean", "uncertainty_class", "geometry"]], how="inner", predicate="intersects")
        blk_roads = blk_roads.drop(columns=["index_right"]).drop_duplicates(subset=["geometry"])
        blk_roads["is_blocked"] = True
    else:
        blk_roads = gpd.GeoDataFrame(columns=["name", "highway", "confidence_mean", "is_blocked", "geometry"], crs=metric_crs)
    _export_with_lite(blk_roads, proc_dir / "blocked_roads.geojson", tol_deg)

    # 3. Facilities (Hospitals + Proxy Shelters)
    print("[OVERLAY] Evaluating hospital & proxy-shelter accessibility...")
    fac_path = raw_dir / "osm_facilities.geojson"
    if fac_path.exists():
        fac_utm = gpd.read_file(fac_path).to_crs(metric_crs)
        fac_join = gpd.sjoin(fac_utm, flood_utm[["confidence_mean", "geometry"]], how="left", predicate="intersects")
        fac_join = fac_join.groupby(fac_join.index).first()
        fac_utm["flood_confidence"] = fac_join["confidence_mean"].fillna(0.0)
        fac_utm["flood_affected"] = fac_utm["flood_confidence"] > 0.0
        fac_utm["accessible"] = ~fac_utm["flood_affected"]
    else:
        fac_utm = gpd.GeoDataFrame(
            columns=["name", "facility_type", "is_proxy", "flood_confidence", "flood_affected", "accessible", "geometry"],
            crs=metric_crs,
        )
    _export_with_lite(fac_utm, proc_dir / "facilities_status.geojson", tol_deg)

    # 4. 500m Exposure Grid & Population Zonal Stats
    print("[OVERLAY] Building 500m exposure grid & computing composite Exposure Score...")
    cell_size = float(exp_cfg["grid_cell_size_m"])
    minx, miny, maxx, maxy = flood_utm.total_bounds
    xs = np.arange(minx, maxx + cell_size, cell_size)
    ys = np.arange(miny, maxy + cell_size, cell_size)
    grid_polys = [box(x, y, x + cell_size, y + cell_size) for x in xs[:-1] for y in ys[:-1]]
    grid_utm = gpd.GeoDataFrame({"cell_id": range(len(grid_polys)), "geometry": grid_polys}, crs=metric_crs)

    # Keep only cells intersecting the flood extent
    grid_flood = gpd.sjoin(grid_utm, flood_utm[["confidence_mean", "geometry"]], how="inner", predicate="intersects")
    grid_agg = grid_flood.groupby("cell_id").agg({"confidence_mean": "mean"}).reset_index()
    grid_utm = grid_utm.merge(grid_agg, on="cell_id", how="inner").rename(columns={"confidence_mean": "flood_confidence"})

    # Population per cell
    wp_path = raw_dir / "worldpop_2019_100m.tif"
    if wp_path.exists() and not grid_utm.empty:
        grid_4326 = grid_utm.to_crs("EPSG:4326")
        with rasterio.open(wp_path) as wp_src:
            wp_arr = wp_src.read(1).astype(np.float32)
            wp_arr = np.where(np.isfinite(wp_arr) & (wp_arr > 0), wp_arr, 0.0)
            pop_stats = zonal_stats(grid_4326, wp_arr, affine=wp_src.transform, stats=["sum"], nodata=0.0)
        grid_utm["total_pop"] = [round(float(s["sum"] or 0.0), 1) for s in pop_stats]
        # Exposed population scaled by flood confidence as uncertainty-aware estimate
        grid_utm["exposed_pop"] = (grid_utm["total_pop"] * grid_utm["flood_confidence"]).round(1)
    else:
        grid_utm["total_pop"] = 0.0
        grid_utm["exposed_pop"] = 0.0

    # Affected buildings count per cell
    if not aff_bld.empty and not grid_utm.empty:
        bld_pts = aff_bld.copy()
        bld_pts["geometry"] = bld_pts.geometry.centroid
        b_join = gpd.sjoin(grid_utm[["cell_id", "geometry"]], bld_pts[["geometry"]], how="left", predicate="contains")
        b_counts = b_join.groupby("cell_id")["index_right"].count().rename("affected_buildings")
        grid_utm = grid_utm.merge(b_counts, on="cell_id", how="left")
        grid_utm["affected_buildings"] = grid_utm["affected_buildings"].fillna(0).astype(int)
    else:
        grid_utm["affected_buildings"] = 0

    # Blocked roads count per cell
    if not blk_roads.empty and not grid_utm.empty:
        r_join = gpd.sjoin(grid_utm[["cell_id", "geometry"]], blk_roads[["geometry"]], how="left", predicate="intersects")
        r_counts = r_join.groupby("cell_id")["index_right"].count().rename("blocked_roads")
        grid_utm = grid_utm.merge(r_counts, on="cell_id", how="left")
        grid_utm["blocked_roads"] = grid_utm["blocked_roads"].fillna(0).astype(int)
    else:
        grid_utm["blocked_roads"] = 0

    # Nearest accessible hospital & shelter distance (km)
    acc_hosp = fac_utm[(fac_utm["accessible"]) & (fac_utm["facility_type"] == "hospital_clinic")]
    acc_shel = fac_utm[(fac_utm["accessible"]) & (fac_utm["facility_type"].isin(["shelter", "proxy_shelter"]))]

    def _nearest_dist_km(pts_gdf: gpd.GeoDataFrame, targets_gdf: gpd.GeoDataFrame) -> List[float]:
        if targets_gdf.empty or pts_gdf.empty:
            return [99.9] * len(pts_gdf)
        tree = STRtree(targets_gdf.geometry.values)
        dists = []
        for geom in pts_gdf.geometry.centroid:
            idx = tree.nearest(geom)
            d_m = geom.distance(targets_gdf.geometry.values[idx])
            dists.append(round(float(d_m / 1000.0), 2))
        return dists

    grid_utm["nearest_hospital_km"] = _nearest_dist_km(grid_utm, acc_hosp)
    grid_utm["nearest_shelter_km"] = _nearest_dist_km(grid_utm, acc_shel)

    # Composite Exposure Score (0 - 1)
    w = exp_cfg["weights"]
    def _norm(series: pd.Series) -> pd.Series:
        mx = float(series.max()) if len(series) else 0.0
        return series / mx if mx > 0 else series * 0.0

    grid_utm["exposure_score"] = (
        float(w["population"]) * _norm(grid_utm["exposed_pop"])
        + float(w["buildings"]) * _norm(grid_utm["affected_buildings"])
        + float(w["critical_infra"]) * _norm(grid_utm["blocked_roads"])
        + float(w["flood_confidence"]) * grid_utm["flood_confidence"].clip(0, 1)
    ).round(4)

    _export_with_lite(grid_utm, proc_dir / "exposure_grid.geojson", tol_deg)

    summary = {
        "total_buildings_merged": int(len(buildings_utm)),
        "affected_buildings": int(len(aff_bld)),
        "blocked_roads": int(len(blk_roads)),
        "facilities_total": int(len(fac_utm)),
        "facilities_accessible": int(fac_utm["accessible"].sum()) if not fac_utm.empty else 0,
        "exposure_cells": int(len(grid_utm)),
        "estimated_exposed_population": round(float(grid_utm["exposed_pop"].sum()), 1) if not grid_utm.empty else 0.0,
    }
    (proc_dir / "overlay_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[OVERLAY] Summary: {summary}")
    return summary


if __name__ == "__main__":
    run_overlay_exposure()
