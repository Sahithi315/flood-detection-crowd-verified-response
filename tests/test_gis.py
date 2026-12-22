"""Unit tests for SAR flood confidence and mask cleaning."""

import numpy as np
from gis.flood_detection import clean_binary_mask, compute_flood_confidence


def test_flood_confidence_and_masks():
    vv_diff = np.array([
        [-5.0, -4.5, -0.2],
        [-4.0, -3.5, 0.5],
        [-4.8, -3.8, -4.5],
    ], dtype=np.float32)
    vh_diff = np.array([
        [-4.5, -4.0, 0.1],
        [-3.8, -3.2, 0.2],
        [-4.2, -3.5, -4.0],
    ], dtype=np.float32)
    slope = np.array([
        [1.0, 1.5, 1.0],
        [1.0, 12.0, 1.0],  # center pixel steep slope (>5 deg) -> masked out
        [1.0, 1.0, 1.0],
    ], dtype=np.float32)
    hand = np.ones((3, 3), dtype=np.float32) * 1.5
    perm_water = np.zeros((3, 3), dtype=bool)
    perm_water[2, 2] = True  # bottom-right permanent water -> masked out

    conf = compute_flood_confidence(vv_diff, vh_diff, slope, hand, perm_water, vv_thresh=-2.0, vh_thresh=-2.0, max_slope_deg=5.0)
    assert conf[0, 0] > 0.6  # strong VV+VH drop, flat, low HAND
    assert conf[0, 2] == 0.0  # no drop
    assert conf[1, 1] == 0.0  # steep slope masked
    assert conf[2, 2] == 0.0  # permanent water masked


def test_clean_binary_mask_removes_small_speckle():
    mask = np.zeros((20, 20), dtype=bool)
    # 1 isolated 3x3 patch (9 px = 8100 m2 at 30m) < 10000 m2 -> removed if min_mapping_unit=10000?
    # Wait: 3x3 opening keeps 3x3, then MMU = 10000 m2 -> min_pixels = 12 -> 9 px removed!
    mask[2:5, 2:5] = True
    # Large 5x5 patch (25 px = 22500 m2) -> kept!
    mask[10:15, 10:15] = True

    cleaned = clean_binary_mask(mask, pixel_area_m2=900.0, min_mapping_unit_m2=10000.0)
    assert cleaned[3, 3] == 0
    assert cleaned[12, 12] == 1


def test_clean_binary_mask_preserves_narrow_river_channel():
    """Narrow 2-px wide riverine strip >= 10,000 m2 should NOT be eroded away."""
    mask = np.zeros((20, 20), dtype=bool)
    mask[2:12, 5:7] = True  # 2x10 = 20 px = 18,000 m2 at 900 m2/px
    cleaned = clean_binary_mask(mask, pixel_area_m2=900.0, min_mapping_unit_m2=10000.0)
    assert int(cleaned.sum()) == 20


def test_taluk_clipping_and_hobli_assignment():
    import geopandas as gpd
    from shapely.geometry import Point, box
    from gis.boundaries import assign_taluk_and_hobli

    taluks = gpd.GeoDataFrame(
        [
            {"taluk": "Chikodi", "geometry": box(74.40, 16.35, 74.75, 16.60)},
            {"taluk": "Athani", "geometry": box(74.75, 16.60, 75.35, 16.90)},
        ],
        crs="EPSG:4326",
    )
    pts = gpd.GeoDataFrame(
        [
            {"name": "inside_chikodi", "geometry": Point(74.58, 16.43)},
            {"name": "inside_telsang", "geometry": Point(75.27, 16.74)},
            {"name": "outside_maharashtra", "geometry": Point(74.20, 16.85)},
        ],
        crs="EPSG:4326",
    )
    res = assign_taluk_and_hobli(pts, taluks, metric_crs="EPSG:32643", clip_geometries=False)
    assert len(res) == 2
    assert set(res["name"]) == {"inside_chikodi", "inside_telsang"}
    assert res.loc[res["name"] == "inside_chikodi", "taluk"].iloc[0] == "Chikodi"
    assert res.loc[res["name"] == "inside_chikodi", "hobli"].iloc[0] == "Chikodi"
    assert res.loc[res["name"] == "inside_telsang", "hobli"].iloc[0] == "Telsang"


def test_merge_buildings_deduplicates_overlapping(tmp_path):
    import geopandas as gpd
    from shapely.geometry import box
    from gis.overlay_exposure import merge_buildings

    osm_p = tmp_path / "osm.geojson"
    gob_p = tmp_path / "gob.geojson"
    gpd.GeoDataFrame([{"geometry": box(74.50, 16.50, 74.5002, 16.5002)}], crs="EPSG:4326").to_file(osm_p, driver="GeoJSON")
    gpd.GeoDataFrame(
        [
            {"geometry": box(74.5001, 16.5001, 74.5003, 16.5003)},  # overlaps OSM -> dropped
            {"geometry": box(74.60, 16.60, 74.6002, 16.6002)},      # distinct -> kept
        ],
        crs="EPSG:4326",
    ).to_file(gob_p, driver="GeoJSON")

    merged = merge_buildings(osm_p, gob_p, "EPSG:32643")
    assert len(merged) == 2
    assert set(merged["source"]) == {"osm", "google_open_buildings"}
