# GIS Pipeline Audit Report (Phase 1: Diagnosis)

**Date**: 2026-12-22  
**Event**: August 2019 Krishna Basin Floods (Chikodi, Athani, Raibag taluks, Belagavi, Karnataka)  
**Baseline Output Audited**: Flooded area `13.217 km2`, exposed population `25,894.6`, affected buildings `4`, blocked roads `458` (`258.442 km`).

---

## Executive Summary: 3 Most Likely Root Causes

1. **Severely Truncated & Disjoint Building Datasets (Explains `4` affected buildings vs. `25,894.6` exposed people)**  
   - `gis/download_data.py` caps Google Open Buildings v3 at `.limit(15000)` (returning only **1.09%** of the **1,375,674** `conf >= 0.70` buildings in the AOI, all clustered in a 4.9 km strip along the southern edge `lat 16.32–16.364`).  
   - OSM buildings were fetched via a 2×2 tile loop where **3 of 4 tiles silently failed**, leaving only the top-left Maharashtra tile (`lon 74.35–74.85, lat 16.61–16.90`).  
   - Meanwhile, the detected flood (`lon >= 74.9186`) and WorldPop 2019 raster (`25,894.6` exposed people) lie in the eastern half where building coverage is ~99.9% missing.

2. **Sentinel-1 Swath Coverage Gap, Post-Peak Timing, and Aggressive Post-Filtering (Explains `13.217 km2` flood extent)**  
   - The selected `DESCENDING rel=63` pair (`2019-07-28` vs. `2019-08-21`) is **10–15 days post-peak** (recession) and covers only **39.48%** (`2,704.8 km2` of `6,872.18 km2`) of the AOI (eastern side only; Chikodi and western Raibag have **0%** coverage).  
   - Inside `gis/flood_detection.py`, `compute_flood_confidence >= 0.35` drops the masked change area from **`318.517 km2` to `47.294 km2` (-85.2%)**, and `3×3 binary_opening` at 43×45 m pixel size cuts it further to **`13.111 km2` (-72.3%)** by erasing narrow riverine floodplains.

3. **Rectangular AOI & Broken Taluk Boundaries (Explains out-of-state data in Maharashtra & Jamkhandi/Tikota)**  
   - All layers are clipped to a rectangular bounding box (`[74.35, 16.32, 75.35, 16.90]`, `6,872.18 km2`), not Karnataka taluk polygons.  
   - `data/raw/taluks.geojson` contains **only 1 polygon (`Chikodi`)** because `Athani` and `Raibag` failed Nominatim geocoding silently (`except Exception: pass`). As a result, `0.000 km2` of the current flood and `0` of `638` exposure cells fall inside `taluks.geojson`, while out-of-state infrastructure in Maharashtra (Kolhapur/Sangli) and neighbouring Bagalkot/Vijayapura (Jamkhandi/Tikota) is included.

---

## 1. Buildings Audit

### Counts & Sources in AOI
| Source | Local Count | GEE Total in AOI | CRS | Bounding Box (`EPSG:4326`) | Overlap with 500 m Exposure Grid |
|---|---:|---:|---|---|---:|
| **OSM (`osm_buildings.geojson`)** | 25,487 | N/A | `EPSG:4326` | `[74.3501, 16.6099, 74.8495, 16.8998]` | **0** |
| **Google Open Buildings v3 (`google_open_buildings.geojson`)** | 15,000 | 1,375,674 (`conf >= 0.70`) / 1,622,352 (all) | `EPSG:4326` | `[74.3774, 16.3199, 74.9678, 16.3642]` | **35** (4 affected) |
| **Microsoft Buildings** | 0 (not implemented) | — | — | — | — |
| **Merged (`merge_buildings`)** | **40,487** | — | `EPSG:32643` | Disjoint (0 duplicates removed) | **35** (4 affected) |

### Diagnostic Checks
- **Truncation**:
  - **Google Open Buildings**: Severely truncated by `.limit(15000)` in `gis/download_data.py` (line 358). Only 15,000 of 1,375,674 high-confidence buildings (1.09%) were exported, all in a narrow southern strip (`lat 16.320–16.364`).
  - **OSM Buildings**: `_features_tiled({"building": True}, nx=2, ny=2)` in `gis/download_data.py` silently swallowed errors on 3 of 4 tiles, saving only the northwest tile (`lon 74.35–74.85, lat 16.61–16.90`, predominantly Maharashtra).
- **CRS Mismatch**: **None.** Both building files and `flood_extent.geojson` are stored in `EPSG:4326` and projected to `EPSG:32643` (UTM Zone 43N) in `gis/overlay_exposure.py` before spatial joins.
- **Overlay Using Only OSM?**: **No.** `merge_buildings()` merges both OSM (25,487) and Google Open Buildings (15,000). All 4 affected buildings actually come from `google_open_buildings` (with `confidence_mean = 0.436`), while 0 come from OSM because OSM's 1 surviving tile is completely west of the flood (`max_lon = 74.8495` vs. flood `min_lon = 74.9186`).
- **Reconciling `4` Affected Buildings vs. `25,894.6` Exposed People**:  
  WorldPop 2019 (`worldpop_2019_100m.tif`) was exported without row limits or tile failures and covers the entire AOI. Thus, the 638 flooded 500 m grid cells accumulate `25,894.6` confidence-weighted people from WorldPop, whereas the building layer has virtually no footprints in those same eastern cells.

---

## 2. Flood Extent Audit

### Sentinel-1 Scenes Used (`data/processed/s1_scene_selection.json`)
- **Collection**: `COPERNICUS/S1_GRD`, `IW` mode, `VV` + `VH`, `DESCENDING`, relative orbit `63`.
- **Pre-flood candidates (July 2019)**: 10 scenes (all `DESCENDING rel=63`, 2 slices per pass on July 4, 10, 16, 22, 28).
  - **Selected pre-flood (`2019-07-28`, 2 scenes)**:  
    - `S1A_IW_GRDH_1SDV_20190728T004703_20190728T004728_028310_0332D8_39A0`  
    - `S1A_IW_GRDH_1SDV_20190728T004728_20190728T004753_028310_0332D8_B993`
- **During-flood candidates (Aug 1–22, 2019)**: 4 scenes (`2019-08-03` `rel=63`, `2019-08-14` `rel=136`, `2019-08-21` `rel=63` ×2).
  - **Selected during-flood (`2019-08-21`, 2 scenes)**:  
    - `S1A_IW_GRDH_1SDV_20190821T004714_20190821T004739_028660_033E51_9478`  
    - `S1A_IW_GRDH_1SDV_20190821T004739_20190821T004804_028660_033E51_1969`
- **Spatial Coverage**: `rel=63` covers only **39.48%** (`2,704.8 km2` of `6,872.18 km2`) of the rectangular AOI (`lon >= 74.9186`). The western 60.5% (including Chikodi taluk) has **no data** in `s1_pre_flood.tif` / `s1_during_flood.tif`.

### Processing Step Area Breakdown (`1,438 × 2,475` grid, `43.12 m × 44.71 m` = `1,928.1 m2/px`)
| Processing Step | Pixel Count | Area (`km2`) | % Change from Prev |
|---|---:|---:|---:|
| 1. Raw change-detection (`VV < -1.0` or `VH < -1.0`, unfiltered) | 570,081 | **1,099.156** | — |
| 2. After 5×5 median speckle filter | 172,005 | **331.638** | -69.8% |
| 3. After JRC permanent water mask (`occurrence >= 80%`) | 171,216 | **330.116** | -0.5% |
| 4. After SRTM slope mask (`slope <= 5.0°`) | 165,200 | **318.517** | -3.5% |
| 5. After `compute_flood_confidence >= 0.35` (HAND + JRC prox + VV/VH agree) | 24,529 | **47.294** | **-85.2%** |
| 6. After 3×3 `binary_opening` | 6,800 | **13.111** | **-72.3%** |
| 7. After 3×3 `binary_closing` | 6,853 | **13.213** | +0.8% |
| 8. After MMU (`>= 10,000 m2`, ≥6 px) | 6,853 | **13.213** | 0.0% |

*(Vectorized `flood_extent.geojson` total = `13.217 km2` across 325 polygons.)*

**Where most flooding is removed**:
- **Step 5 (`confidence >= 0.35`)** removes **85.2%** (`318.5 -> 47.3 km2`): of the `165,200` pixels where `VV` or `VH < -1.0 dB`, only `16,031` (`9.7%`) pass *both* VV and VH. Single-polarization hits receive `agree_score = 0.45` (`0.1125` contribution), pushing most of them below `0.35`.
- **Step 6 (`3×3 binary_opening`)** removes **72.3%** of the remainder (`47.3 -> 13.1 km2`): at ~44 m pixel spacing, a 3×3 structuring element requires a ~132 m wide contiguous block, erasing narrow riverine floodplains.

### Timing & All Available Passes (Aug 1–25, 2019; Focus: Aug 5–16, 2019)
An unfiltered query of `COPERNICUS/S1_GRD` (all modes, polarizations, and orbit directions) confirms **only 4 scenes** exist over the AOI in Aug 1–25, 2019, and **only 1 pass** in Aug 5–16, 2019:

| Pass Date | Orbit / Rel | Slices | AOI Coverage (`km2`, %) | Flood Area at `-2.0 dB` (`km2`) | Flood Area at `-1.5 dB` (`km2`) | Timing Assessment |
|---|---|---:|---:|---:|---:|---|
| **2019-08-03** | DESC `rel=63` | 1 | 2,699.3 (39.3%) | 25.65 | 40.87 | Too early (pre-peak; rainfall peaked Aug 6–11) |
| **2019-08-14** | DESC `rel=136` | 1 | 1,125.0 (16.4%) | 1.74 | 2.80 | Closest to peak, far-west edge only; no July `rel=136` baseline (prior `rel=136` was `2019-06-03`) |
| **2019-08-21** | DESC `rel=63` | 2 | 2,704.8 (39.4%) | 79.06 | 199.16 | Post-peak / recession (10–15 days after peak rain), eastern 39.4% only |
| **Composite (`08-14` + `08-21`)** | Multi-orbit | 3 | ~3,830 (55.7%) | **80.45** | — | Max extent across `08-14` and `08-21` (central corridor remains unmapped in Aug 2019 S1) |

*(Note: GEE pass comparison uses 5×5 focal median, JRC `< 80%`, slope `<= 5°`, without the `conf >= 0.35` and `3×3 opening` filters.)*

### Thresholds & Sensitivity Test
- **How thresholds were chosen**: `_safe_otsu()` computes `threshold_otsu()` over all finite difference pixels in `(-15, 10)` dB. Because >95% of pixels are non-flooded (~0 dB), Otsu selects a threshold near 0 dB and is clamped to the upper bound **`-1.0 dB`** for both VV and VH (`fallback_vv_diff_db = -2.0` was never used).
- **Sensitivity Test** (current `2019-07-28` vs. `2019-08-21` rasters, with `conf >= 0.35` + `clean_binary_mask`):
  - **`-1.0 dB`**: `47.294 km2` (pre-opening) → **`13.213 km2`** (final)
  - **`-2.0 dB`**: `5.474 km2` (pre-opening) → **`1.477 km2`** (final)
  - **`-3.0 dB`**: `1.544 km2` (pre-opening) → **`0.347 km2`** (final)

### Independent Flood Product Comparison
- **Copernicus EMS Rapid Mapping**: Checked via API (`data/raw/copernicus_ems_check.json`) — **no activation exists** for the August 2019 Karnataka/Krishna floods.
- **DFO / Cloud-to-Street Global Flood Database (`GLOBAL_FLOOD_DB/MODIS_EVENTS/V1`)**: Queried in GEE for 2019 — **0 events** (archive ends in 2018).
- **Result**: No independent satellite flood product exists for quantitative agreement; empirical validation must rely on KSNDMC ground/village records.

---

## 3. Roads Audit

Total blocked roads in `data/processed/blocked_roads.geojson`: **458 segments**, **`258.442 km`** (measured in `EPSG:32643`).

| Highway Class | Segment Count | Total Length (`km`) |
|---|---:|---:|
| `residential` | 256 | 28.212 |
| `tertiary` | 94 | 138.162 |
| `unclassified` | 68 | 59.044 |
| `primary` | 26 | 18.707 |
| `secondary` | 8 | 4.955 |
| `road` | 4 | 4.055 |
| `tertiary, road` | 2 | 5.307 |
| `track` | 0 | 0.000 |
| **Total** | **458** | **258.442** |

*(Note: `track` is 0 because `osmnx.graph_from_bbox(..., network_type="drive")` excludes non-drivable `track` ways.)*

---

## 4. Area Clipping Audit

- **AOI Geometry**: Confirmed to be a **rectangular bounding box** (`[74.35, 16.32, 75.35, 16.90]`, `6,872.18 km2`) in `config.yaml`, covering parts of **Maharashtra** (Kolhapur/Sangli to the north/northwest) and **Bagalkot/Vijayapura** (Jamkhandi/Tikota to the east/southeast).
- **Taluk Boundaries (`data/raw/taluks.geojson`)**: Contains **only 1 polygon (`Chikodi taluk`, bounds `74.4018, 16.2833, 74.8042, 16.6113`)**. `Athani` and `Raibag` failed Nominatim geocoding silently in `gis/download_data.py`.
- **Out-of-Bounds Leakage (Measured against `taluks.geojson` = Chikodi only)**:
  - Flood extent: `0.000 km2` inside Chikodi / `13.217 km2` outside.
  - Exposure grid & population: `0` of `638` cells (`0.0` of `25,894.6` exposed people) inside Chikodi.
  - Facilities: `22` of `110` inside Chikodi / `88` outside (`80%` outside Chikodi, including Maharashtra and Jamkhandi/Tikota).
  - Roads: `8,477` of `131,836` segments inside Chikodi / `123,359` outside (`93.6%` outside Chikodi).
- **Hobli & Taluk Attributes**: Neither `taluk` nor `hobli` columns exist on any output layer (`flood_extent`, `affected_buildings`, `blocked_roads`, `facilities_status`, `exposure_grid`).
