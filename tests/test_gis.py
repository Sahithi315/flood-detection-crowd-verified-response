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
