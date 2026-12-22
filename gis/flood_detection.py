"""
Phase 1: Sentinel-1 SAR Flood Detection & Confidence Mapping
Implements UN-SPIDER-aligned change detection (speckle filtering, pre/during dB difference,
Otsu thresholding, JRC permanent water masking, SRTM slope & MERIT HAND masking)
with continuous per-pixel/per-polygon flood confidence (0.0 - 1.0).
"""

import json
from pathlib import Path
from typing import Any, Dict, Tuple

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.features import geometry_mask, shapes
from rasterio.warp import Resampling, reproject
from scipy.ndimage import distance_transform_edt, label, median_filter
from shapely.geometry import shape
from skimage.filters import threshold_otsu

from gis.boundaries import assign_taluk_and_hobli, load_taluk_boundaries
from gis.config import get_data_dirs, load_config


def _reproject_to_match(src_path: Path, dst_meta: Dict[str, Any], band: int = 1) -> np.ndarray:
    """Reproject a single raster band to match destination grid."""
    with rasterio.open(src_path) as src:
        dst_arr = np.zeros((dst_meta["height"], dst_meta["width"]), dtype=np.float32)
        reproject(
            source=rasterio.band(src, band),
            destination=dst_arr,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=dst_meta["transform"],
            dst_crs=dst_meta["crs"],
            resampling=Resampling.bilinear,
        )
    return dst_arr


def compute_flood_confidence(
    vv_diff: np.ndarray,
    vh_diff: np.ndarray,
    slope: np.ndarray,
    hand: np.ndarray,
    perm_water: np.ndarray,
    vv_thresh: float,
    vh_thresh: float,
    max_slope_deg: float = 5.0,
) -> np.ndarray:
    """
    Compute continuous flood confidence [0, 1] per pixel.
    Combines:
      1. Backscatter drop magnitude in VV & VH (0.45)
      2. VV + VH agreement (0.25)
      3. Terrain plausibility: low slope & low HAND (0.15)
      4. Proximity to permanent water / drainage (0.15)
    """
    # 1. Magnitude score: how far below threshold (saturates at 4 dB deeper than threshold)
    vv_mag = np.clip((vv_thresh - vv_diff) / 4.0, 0.0, 1.0)
    vh_mag = np.clip((vh_thresh - vh_diff) / 4.0, 0.0, 1.0)
    mag_score = 0.5 * vv_mag + 0.5 * vh_mag

    # 2. Polarization agreement
    vv_hit = vv_diff < vv_thresh
    vh_hit = vh_diff < vh_thresh
    agree_score = np.where(vv_hit & vh_hit, 1.0, np.where(vv_hit | vh_hit, 0.45, 0.0))

    # 3. Terrain plausibility (low slope + low HAND)
    slope_score = np.clip(1.0 - (slope / max(max_slope_deg, 1.0)), 0.0, 1.0)
    hand_score = np.clip(1.0 - (hand / 15.0), 0.0, 1.0)
    terrain_score = 0.5 * slope_score + 0.5 * hand_score

    # 4. Proximity to permanent water (within ~150 pixels ~ 4.5 km at 30m)
    if np.any(perm_water):
        dist_px = distance_transform_edt(~perm_water)
        prox_score = np.clip(1.0 - (dist_px / 150.0), 0.1, 1.0)
    else:
        prox_score = np.ones_like(vv_diff, dtype=np.float32) * 0.5

    conf = 0.45 * mag_score + 0.25 * agree_score + 0.15 * terrain_score + 0.15 * prox_score

    # Hard mask exclusions: permanent water, steep slopes, no SAR drop at all
    valid = (~perm_water) & (slope <= max_slope_deg) & (vv_hit | vh_hit) & np.isfinite(vv_diff) & np.isfinite(vh_diff)
    conf = np.where(valid, np.clip(conf, 0.0, 1.0), 0.0).astype(np.float32)
    return conf


def _safe_otsu(diff_arr: np.ndarray, fallback: float) -> float:
    """Compute Otsu threshold on negative backscatter changes, bounded for stability."""
    vals = diff_arr[np.isfinite(diff_arr)]
    vals = vals[(vals > -15.0) & (vals < -0.5)]
    if vals.size < 100:
        return fallback
    try:
        otsu_t = float(threshold_otsu(vals))
        # Clamp to sensible SAR flood drop range [-4.0, -1.5] dB
        return float(np.clip(otsu_t, -4.0, -1.5))
    except Exception:
        return fallback


def clean_binary_mask(mask: np.ndarray, pixel_area_m2: float, min_mapping_unit_m2: float) -> np.ndarray:
    """Remove isolated speckle patches smaller than the minimum mapping unit without eroding narrow river channels."""
    labeled, num_features = label(mask)
    if num_features == 0:
        return mask.astype(np.uint8)
    min_pixels = max(1, int(np.ceil(min_mapping_unit_m2 / pixel_area_m2)))
    counts = np.bincount(labeled.ravel())
    keep = counts >= min_pixels
    keep[0] = False
    return keep[labeled].astype(np.uint8)


def run_flood_detection() -> Dict[str, Any]:
    cfg = load_config()
    dirs = get_data_dirs()
    raw_dir = dirs["raw"]
    proc_dir = dirs["processed"]
    docs_dir = dirs["docs"]

    pre_path = raw_dir / "s1_pre_flood.tif"
    dur_path = raw_dir / "s1_during_flood.tif"
    jrc_path = raw_dir / "jrc_gsw_occurrence.tif"
    ter_path = raw_dir / "terrain_dem_slope_hand.tif"

    if not pre_path.exists() or not dur_path.exists():
        raise FileNotFoundError("Sentinel-1 GeoTIFFs not found in data/raw/. Run `python -m gis.download_data` first.")

    s1_cfg = cfg["sentinel1"]
    ksize = int(s1_cfg["speckle_filter_radius_px"]) * 2 + 1

    with rasterio.open(pre_path) as pre_src:
        meta = pre_src.meta.copy()
        pre_vv = median_filter(pre_src.read(1).astype(np.float32), size=ksize)
        pre_vh = median_filter(pre_src.read(2).astype(np.float32), size=ksize)

    dur_vv = median_filter(_reproject_to_match(dur_path, meta, band=1), size=ksize)
    dur_vh = median_filter(_reproject_to_match(dur_path, meta, band=2), size=ksize)

    jrc_occ = _reproject_to_match(jrc_path, meta, band=1) if jrc_path.exists() else np.zeros((meta["height"], meta["width"]), dtype=np.float32)
    slope = _reproject_to_match(ter_path, meta, band=2) if ter_path.exists() else np.zeros((meta["height"], meta["width"]), dtype=np.float32)
    hand = _reproject_to_match(ter_path, meta, band=3) if ter_path.exists() else np.zeros((meta["height"], meta["width"]), dtype=np.float32)

    vv_diff = dur_vv - pre_vv
    vh_diff = dur_vh - pre_vh

    if s1_cfg.get("use_otsu", True):
        vv_thresh = _safe_otsu(vv_diff, float(s1_cfg["fallback_vv_diff_db"]))
        vh_thresh = _safe_otsu(vh_diff, float(s1_cfg["fallback_vh_diff_db"]))
    else:
        vv_thresh = float(s1_cfg["fallback_vv_diff_db"])
        vh_thresh = float(s1_cfg["fallback_vh_diff_db"])

    perm_water = jrc_occ >= float(s1_cfg["jrc_permanent_water_occurrence_pct"])
    conf = compute_flood_confidence(
        vv_diff=vv_diff,
        vh_diff=vh_diff,
        slope=slope,
        hand=hand,
        perm_water=perm_water,
        vv_thresh=vv_thresh,
        vh_thresh=vh_thresh,
        max_slope_deg=float(s1_cfg["max_slope_deg"]),
    )

    # Multi-pass composite: include rel=136 (2019-06-03 vs 2019-08-14) for western Chikodi coverage
    pre_136_path = raw_dir / "s1_pre_flood_rel136.tif"
    dur_136_path = raw_dir / "s1_during_flood_rel136.tif"
    passes_used = ["rel=63 (2019-07-28 vs 2019-08-21)"]
    if pre_136_path.exists() and dur_136_path.exists():
        pre136_vv = median_filter(_reproject_to_match(pre_136_path, meta, band=1), size=ksize)
        pre136_vh = median_filter(_reproject_to_match(pre_136_path, meta, band=2), size=ksize)
        dur136_vv = median_filter(_reproject_to_match(dur_136_path, meta, band=1), size=ksize)
        dur136_vh = median_filter(_reproject_to_match(dur_136_path, meta, band=2), size=ksize)
        conf_136 = compute_flood_confidence(
            vv_diff=dur136_vv - pre136_vv,
            vh_diff=dur136_vh - pre136_vh,
            slope=slope,
            hand=hand,
            perm_water=perm_water,
            vv_thresh=vv_thresh,
            vh_thresh=vh_thresh,
            max_slope_deg=float(s1_cfg["max_slope_deg"]),
        )
        conf = np.fmax(conf, conf_136)
        passes_used.append("rel=136 (2019-06-03 vs 2019-08-14)")

    # Clip to Karnataka taluk polygons (Chikodi, Athani, Raibag)
    taluks_gdf = load_taluk_boundaries(raw_dir)
    inside_taluks = geometry_mask(
        taluks_gdf.to_crs(meta["crs"]).geometry,
        out_shape=(meta["height"], meta["width"]),
        transform=meta["transform"],
        invert=True,
    )
    conf = np.where(inside_taluks, conf, 0.0).astype(np.float32)

    # Approximate pixel area at 16.6 deg N
    deg_to_m = 111320.0 * np.cos(np.deg2rad(16.6))
    px_w_m = abs(meta["transform"].a) * deg_to_m
    px_h_m = abs(meta["transform"].e) * 110600.0
    pixel_area_m2 = px_w_m * px_h_m

    raw_mask = conf >= 0.35
    clean_mask = clean_binary_mask(raw_mask, pixel_area_m2, float(s1_cfg["min_mapping_unit_m2"]))
    conf_clean = np.where(clean_mask == 1, conf, 0.0).astype(np.float32)

    # Save GeoTIFFs
    out_meta = meta.copy()
    out_meta.update(count=1, dtype="float32", nodata=0.0, compress="lzw")
    with rasterio.open(proc_dir / "flood_confidence.tif", "w", **out_meta) as dst:
        dst.write(conf_clean, 1)

    mask_meta = meta.copy()
    mask_meta.update(count=1, dtype="uint8", nodata=0, compress="lzw")
    with rasterio.open(proc_dir / "flood_mask.tif", "w", **mask_meta) as dst:
        dst.write(clean_mask, 1)

    # Vectorize polygons with mean & max confidence
    polys = []
    for geom_dict, val in shapes(clean_mask, mask=(clean_mask == 1), transform=meta["transform"]):
        if int(val) == 1:
            geom = shape(geom_dict)
            if geom.is_valid and not geom.is_empty:
                polys.append(geom)

    if polys:
        gdf = gpd.GeoDataFrame({"geometry": polys}, crs="EPSG:4326")
        gdf = assign_taluk_and_hobli(gdf, taluks_gdf, cfg["crs"]["metric"], clip_geometries=True)
        gdf_utm = gdf.to_crs(cfg["crs"]["metric"])
        gdf["area_km2"] = gdf_utm.geometry.area / 1e6

        # Sample raster confidence per polygon using rasterstats
        from rasterstats import zonal_stats

        stats = zonal_stats(gdf, str(proc_dir / "flood_confidence.tif"), stats=["mean", "max"], nodata=0.0)
        gdf["confidence_mean"] = [round(float(s["mean"] or 0.4), 3) for s in stats]
        gdf["confidence_max"] = [round(float(s["max"] or 0.5), 3) for s in stats]
        gdf["uncertainty_class"] = gdf["confidence_mean"].apply(
            lambda c: "high_confidence" if c >= 0.70 else ("medium_confidence" if c >= 0.50 else "low_confidence")
        )
    else:
        gdf = gpd.GeoDataFrame(
            columns=["geometry", "taluk", "hobli", "area_km2", "confidence_mean", "confidence_max", "uncertainty_class"],
            crs="EPSG:4326",
        )

    gdf.to_file(proc_dir / "flood_extent.geojson", driver="GeoJSON")

    # Lite GeoJSON for low-bandwidth clients
    gdf_lite = gdf.copy()
    if not gdf_lite.empty:
        gdf_lite["geometry"] = gdf_lite.geometry.simplify(float(s1_cfg["simplify_tolerance_deg"]), preserve_topology=True)
    gdf_lite.to_file(proc_dir / "flood_extent_lite.geojson", driver="GeoJSON")

    total_area_km2 = float(gdf["area_km2"].sum()) if not gdf.empty else 0.0
    summary = {
        "aoi_source": "GADM v4.1 taluks (Chikodi, Athani, Raibag)",
        "passes_used": passes_used,
        "vv_threshold_db": round(vv_thresh, 3),
        "vh_threshold_db": round(vh_thresh, 3),
        "speckle_kernel_px": ksize,
        "jrc_permanent_water_pct": s1_cfg["jrc_permanent_water_occurrence_pct"],
        "max_slope_deg": s1_cfg["max_slope_deg"],
        "min_mapping_unit_m2": s1_cfg["min_mapping_unit_m2"],
        "flood_polygon_count": int(len(gdf)),
        "total_flooded_area_km2": round(total_area_km2, 3),
        "mean_confidence": round(float(gdf["confidence_mean"].mean()), 3) if not gdf.empty else 0.0,
    }
    (proc_dir / "flood_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Save map preview PNG
    fig, ax = plt.subplots(figsize=(10, 6), dpi=150)
    ax.imshow(np.where(perm_water, 1.0, np.nan), cmap="Blues", vmin=0, vmax=1.5, alpha=0.6)
    im = ax.imshow(np.where(conf_clean > 0, conf_clean, np.nan), cmap="YlOrRd", vmin=0.3, vmax=1.0)
    plt.colorbar(im, ax=ax, label="Flood Confidence (0 - 1)")
    ax.set_title(f"Sentinel-1 Flood Confidence (Aug 2019 Krishna Basin) | Area: {total_area_km2:.2f} km2")
    ax.axis("off")
    plt.tight_layout()
    plt.savefig(docs_dir / "flood_extent_map.png", dpi=150)
    plt.close(fig)

    print(f"[FLOOD] Detected {len(gdf)} polygons, total area = {total_area_km2:.2f} km2 (VV={vv_thresh:.2f} dB, VH={vh_thresh:.2f} dB)")
    return summary


if __name__ == "__main__":
    run_flood_detection()
