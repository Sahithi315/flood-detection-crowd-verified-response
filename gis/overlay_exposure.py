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

from gis.boundaries import assign_taluk_and_hobli, load_taluk_boundaries
from gis.config import get_aoi_polygon, get_data_dirs, load_config


def merge_buildings(
    osm_path: Path,
    google_path: Path,
    metric_crs: str,
    bbox_4326: Optional[tuple] = None,
) -> gpd.GeoDataFrame:
    """Merge OSM buildings and Google Open Buildings, removing spatial duplicates."""
    frames = []
    if osm_path.exists():
        osm_b = gpd.read_file(osm_path, bbox=bbox_4326) if bbox_4326 else gpd.read_file(osm_path)
        if not osm_b.empty:
            osm_b["source"] = "osm"
            keep = [c for c in ["source", "taluk", "hobli", "geometry"] if c in osm_b.columns]
            frames.append(osm_b[keep].to_crs(metric_crs))

    if google_path.exists():
        gob = gpd.read_file(google_path, bbox=bbox_4326) if bbox_4326 else gpd.read_file(google_path)
        if not gob.empty:
            gob["source"] = "google_open_buildings"
            keep = [c for c in ["source", "taluk", "hobli", "geometry"] if c in gob.columns]
            gob = gob[keep].to_crs(metric_crs)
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

    taluks_gdf = load_taluk_boundaries(raw_dir)
    if "taluk" not in flood_gdf.columns or "hobli" not in flood_gdf.columns:
        flood_gdf = assign_taluk_and_hobli(flood_gdf, taluks_gdf, metric_crs, clip_geometries=True)
    flood_utm = flood_gdf.to_crs(metric_crs)

    # 1. Buildings overlay (prefer full tiled GeoPackage if present)
    print("[OVERLAY] Merging OSM + Google Open Buildings & intersecting with Karnataka flood...")
    gob_path = raw_dir / "google_open_buildings.gpkg"
    if not gob_path.exists():
        gob_path = raw_dir / "google_open_buildings.geojson"
    osm_b_path = raw_dir / "osm_buildings.geojson"

    # Count total Karnataka buildings across sources using bbox of taluks
    taluk_bbox = tuple(float(v) for v in taluks_gdf.total_bounds)
    flood_bbox_buf = tuple(
        float(v)
        for v in flood_utm.buffer(float(exp_cfg["building_buffer_m"]) + 50.0).to_crs("EPSG:4326").total_bounds
    )
    buildings_near_flood = merge_buildings(osm_b_path, gob_path, metric_crs, bbox_4326=flood_bbox_buf)
    buildings_near_flood = assign_taluk_and_hobli(buildings_near_flood, taluks_gdf, metric_crs, clip_geometries=False)

    if not buildings_near_flood.empty:
        bld_buf = flood_utm.copy()
        bld_buf["geometry"] = bld_buf.geometry.buffer(float(exp_cfg["building_buffer_m"]))
        aff_bld = gpd.sjoin(
            buildings_near_flood,
            bld_buf[["confidence_mean", "uncertainty_class", "geometry"]],
            how="inner",
            predicate="intersects",
        )
        aff_bld = aff_bld.drop(columns=["index_right"]).drop_duplicates(subset=["geometry"])
    else:
        aff_bld = gpd.GeoDataFrame(
            columns=["source", "taluk", "hobli", "confidence_mean", "uncertainty_class", "geometry"],
            crs=metric_crs,
        )
    _export_with_lite(aff_bld, proc_dir / "affected_buildings.geojson", tol_deg)

    # Count total buildings in Karnataka (without loading full geometries into spatial join)
    import pyogrio
    total_osm_ka = int(pyogrio.read_info(osm_b_path)["features"]) if osm_b_path.exists() else 0
    total_gob_ka = int(pyogrio.read_info(gob_path)["features"]) if gob_path.exists() else 0

    # 2. Roads overlay (clipped to Karnataka taluks)
    print("[OVERLAY] Identifying potentially blocked/flooded Karnataka road segments...")
    roads_path = raw_dir / "osm_roads.geojson"
    if roads_path.exists():
        roads_utm = gpd.read_file(roads_path, bbox=taluk_bbox).to_crs(metric_crs)
        roads_utm = assign_taluk_and_hobli(roads_utm, taluks_gdf, metric_crs, clip_geometries=True)
        rd_buf = flood_utm.copy()
        rd_buf["geometry"] = rd_buf.geometry.buffer(float(exp_cfg["road_buffer_m"]))
        blk_roads = gpd.sjoin(
            roads_utm,
            rd_buf[["confidence_mean", "uncertainty_class", "geometry"]],
            how="inner",
            predicate="intersects",
        )
        blk_roads = blk_roads.drop(columns=["index_right"]).drop_duplicates(subset=["geometry"])
        blk_roads["length_km"] = (blk_roads.geometry.length / 1000.0).round(4)
        blk_roads["is_blocked"] = True
    else:
        blk_roads = gpd.GeoDataFrame(
            columns=["name", "highway", "taluk", "hobli", "length_km", "confidence_mean", "is_blocked", "geometry"],
            crs=metric_crs,
        )
    _export_with_lite(blk_roads, proc_dir / "blocked_roads.geojson", tol_deg)

    # 3. Facilities (Hospitals + Proxy Shelters, Karnataka only)
    print("[OVERLAY] Evaluating Karnataka hospital & proxy-shelter accessibility...")
    fac_path = raw_dir / "osm_facilities.geojson"
    if fac_path.exists():
        fac_utm = gpd.read_file(fac_path, bbox=taluk_bbox).to_crs(metric_crs)
        fac_utm = assign_taluk_and_hobli(fac_utm, taluks_gdf, metric_crs, clip_geometries=False)
        fac_join = gpd.sjoin(fac_utm, flood_utm[["confidence_mean", "geometry"]], how="left", predicate="intersects")
        fac_join = fac_join.groupby(fac_join.index).first()
        fac_utm["flood_confidence"] = fac_join["confidence_mean"].fillna(0.0)
        fac_utm["flood_affected"] = fac_utm["flood_confidence"] > 0.0
        fac_utm["accessible"] = ~fac_utm["flood_affected"]
    else:
        fac_utm = gpd.GeoDataFrame(
            columns=["name", "facility_type", "is_proxy", "taluk", "hobli", "flood_confidence", "flood_affected", "accessible", "geometry"],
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

    # Keep only cells intersecting the flood extent and inside Karnataka taluks
    grid_flood = gpd.sjoin(grid_utm, flood_utm[["confidence_mean", "geometry"]], how="inner", predicate="intersects")
    grid_agg = grid_flood.groupby("cell_id").agg({"confidence_mean": "mean"}).reset_index()
    grid_utm = grid_utm.merge(grid_agg, on="cell_id", how="inner").rename(columns={"confidence_mean": "flood_confidence"})
    grid_utm = assign_taluk_and_hobli(grid_utm, taluks_gdf, metric_crs, clip_geometries=False)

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

    # 5. Per-Taluk Summary Table (CSV + JSON)
    taluk_rows = []
    for t_name in ["Chikodi", "Athani", "Raibag"]:
        t_flood = flood_utm[flood_utm["taluk"] == t_name] if "taluk" in flood_utm.columns else flood_utm.iloc[0:0]
        t_bld = aff_bld[aff_bld["taluk"] == t_name] if "taluk" in aff_bld.columns else aff_bld.iloc[0:0]
        t_rds = blk_roads[blk_roads["taluk"] == t_name] if "taluk" in blk_roads.columns else blk_roads.iloc[0:0]
        t_grid = grid_utm[grid_utm["taluk"] == t_name] if "taluk" in grid_utm.columns else grid_utm.iloc[0:0]
        t_fac = fac_utm[fac_utm["taluk"] == t_name] if "taluk" in fac_utm.columns else fac_utm.iloc[0:0]

        hosp_flood = int(((t_fac["flood_affected"]) & (t_fac["facility_type"] == "hospital_clinic")).sum()) if not t_fac.empty else 0
        shel_flood = int(((t_fac["flood_affected"]) & (t_fac["facility_type"].isin(["shelter", "proxy_shelter"]))).sum()) if not t_fac.empty else 0
        taluk_rows.append({
            "taluk": t_name,
            "flooded_area_km2": round(float(t_flood.geometry.area.sum() / 1e6), 3) if not t_flood.empty else 0.0,
            "affected_buildings": int(len(t_bld)),
            "blocked_roads_count": int(len(t_rds)),
            "flooded_road_km": round(float(t_rds["length_km"].sum()), 3) if not t_rds.empty and "length_km" in t_rds.columns else 0.0,
            "exposed_population": round(float(t_grid["exposed_pop"].sum()), 1) if not t_grid.empty else 0.0,
            "hospitals_in_flood_zone": hosp_flood,
            "shelters_in_flood_zone": shel_flood,
            "facilities_total": int(len(t_fac)),
        })

    taluk_df = pd.DataFrame(taluk_rows)
    taluk_df.to_csv(proc_dir / "taluk_summary.csv", index=False)

    total_road_km = round(float(blk_roads["length_km"].sum()), 3) if not blk_roads.empty and "length_km" in blk_roads.columns else 0.0
    summary = {
        "aoi_source": "GADM v4.1 taluks (Chikodi, Athani, Raibag)",
        "total_osm_buildings_ka": total_osm_ka,
        "total_gob_buildings_ka": total_gob_ka,
        "total_buildings_merged": int(total_osm_ka + total_gob_ka),
        "affected_buildings": int(len(aff_bld)),
        "blocked_roads": int(len(blk_roads)),
        "blocked_roads_km": total_road_km,
        "facilities_total": int(len(fac_utm)),
        "facilities_accessible": int(fac_utm["accessible"].sum()) if not fac_utm.empty else 0,
        "exposure_cells": int(len(grid_utm)),
        "estimated_exposed_population": round(float(grid_utm["exposed_pop"].sum()), 1) if not grid_utm.empty else 0.0,
        "taluk_summary": taluk_rows,
    }
    (proc_dir / "overlay_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[OVERLAY] Summary: {summary}")
    return summary


if __name__ == "__main__":
    run_overlay_exposure()
