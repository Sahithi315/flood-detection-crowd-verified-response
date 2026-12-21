# Project Plan: Integrated Geospatial & Crowd-Intelligence Framework for Post-Flood Impact Assessment and Emergency Response Coordination

## 1. Research Contribution & Core Design
This project bridges satellite-derived flood mapping and ground-level crowd intelligence for the **August 2019 Krishna basin floods** across **Chikodi, Athani, and Raibag taluks (Belagavi district, Karnataka, India)**, addressing four key limitations in existing post-flood systems:
1. **Unreliable crowd input** → Automated report verification combining satellite flood-confidence evidence, spatial-temporal-textual deduplication/corroboration, terrain consistency, and report completeness, with explainable reliability scores.
2. **Binary flood masks hiding uncertainty** → Per-pixel/per-polygon flood-confidence scoring (backscatter change magnitude, VV+VH agreement, distance to permanent water, slope/HAND) carried through exposure analysis and UI shading.
3. **Internet dependency in disaster zones** → Mobile-first PWA with Service Worker caching, IndexedDB offline report queue with idempotent UUID sync, gzipped/simplified GeoJSON, and a "Lite Mode" (vector-only, no basemap tiles).
4. **Accessibility barriers** → Bilingual **Kannada + English** interface (`react-i18next` + Noto Sans Kannada), 3-tap reporting with large touch targets, low-literacy-friendly icons, and extensible i18n structure.

---

## 2. Repository Structure
```text
/gis          # Config, AOI, data download, S1 flood detection, overlay/exposure, KSNDMC validation, GeoJSON export
/backend      # FastAPI app, SQLite+SQLAlchemy models, classifier, dedup, verification, priority scoring, API routes
/frontend     # React + Vite + Leaflet + i18next + PWA (Service Worker + IndexedDB): Responder Dashboard & Community PWA
/data         # raw/, processed/, validation/ (large files gitignored; small samples & placeholder validation file kept)
/notebooks    # Exploration & evaluation scripts/notebooks
/docs         # Architecture diagram (Mermaid), methodology write-up, evaluation tables/figures
README.md
DATA_SOURCES.md
PLAN.md
.env.example
Makefile / run scripts (Windows-friendly PowerShell/bat + Makefile)
```

---

## 3. Phased Implementation Plan

### Phase 0: Scaffolding, Configuration & Auth Setup (Current Gate)
- **Tasks**:
  - Initialize repo structure, `.gitignore`, `.env.example`, `config.yaml` (AOI bounding box for Chikodi/Athani/Raibag, target dates, CRS `EPSG:4326` & `EPSG:32643`, configurable thresholds and priority weights), and `DATA_SOURCES.md` template.
  - Set up Python virtual environment and verify dependencies (`earthengine-api`, `rasterio`, `geopandas`, `osmnx`, `fastapi`, `scikit-learn`, etc.).
  - Verify Google Earth Engine (GEE) authentication (or CDSE fallback credentials).
- **Gate**: `PLAN.md` approved by user; GEE authentication confirmed before heavy downloads.

### Phase 1: Geospatial Data Acquisition & Sentinel-1 Flood Detection (`/gis`)
- **Tasks**:
  - Query actual Sentinel-1 GRD (`COPERNICUS/S1_GRD`, IW, VV+VH) acquisitions over the AOI for July 2019 (pre-flood) and 5–12 August 2019 (during-flood), selecting scenes with the **same orbit direction and relative orbit**; log exact scene IDs and selection rationale.
  - Implement UN-SPIDER-aligned SAR flood detection: speckle filtering, pre/during log-ratio/difference, Otsu/adaptive thresholding, masking permanent water (JRC Global Surface Water) and steep slopes (SRTM/Copernicus DEM + optional HAND).
  - Compute per-pixel/per-polygon **flood confidence** (0–1) and clean mask (minimum mapping unit, morphological cleanup). Export GeoTIFF, PNG preview, and simplified/full GeoJSON.
  - Check Copernicus EMS Rapid Mapping / public flood products for August 2019 Belagavi/Krishna floods for cross-checking (document if none exists).
  - Download & clip infrastructure and population layers to AOI: Google Open Buildings / Microsoft Building Footprints + OSM buildings, OSM roads/hospitals/schools/community centres (labelled as `proxy_shelter`), WorldPop (~100 m India) / GHSL, GADM/DataMeet admin boundaries.
- **Tests & Gate**: Unit tests for flood confidence & raster/vector utilities; inspect logged Sentinel-1 scene IDs, flooded area ($km^2$), and `DATA_SOURCES.md` entries.

### Phase 2: Exposure Analysis, Graph Routing & KSNDMC Validation (`/gis`)
- **Tasks**:
  - Reproject to `EPSG:32643` (UTM 43N) for area/distance math and `EPSG:4326` for storage/API.
  - Overlay flood extent + confidence with buildings, roads, facilities, and population:
    - Affected buildings count/list, potentially blocked road segments, flooded vs. accessible hospitals/proxy shelters, nearest functioning facility per affected village, exposed population per village/grid cell, and composite **Exposure Score**.
  - Build road-network graph helper for suggesting accessible routes around blocked road segments.
  - Build `/gis/validate.py` to compare flood extent & exposure against user-supplied KSNDMC CSV/GeoJSON in `/data/validation/` (village-level IoU, precision, recall, Spearman/Kendall rank correlation, mismatch table, Markdown report), tested with a clearly-labelled placeholder file.
- **Tests & Gate**: Unit tests for overlay math, exposure scoring, and `validate.py` using the placeholder validation file.

### Phase 3: Backend API & Crowd-Intelligence Engine (`/backend`)
- **Tasks**:
  - Set up FastAPI + SQLite + SQLAlchemy (justified over PostGIS for zero-config single-command local/Windows portability, while keeping spatial queries clean via `shapely`/bounding-box indexing).
  - Implement GIS endpoints (`/api/layers/flood`, `/buildings/affected`, `/roads/blocked`, `/facilities`, `/population`, `/exposure`) with `bbox` filtering, gzip compression, and `?lite=true` simplified geometries.
  - Implement `POST /api/reports` (idempotent on `client_id` UUID + `offline_created_at`, `is_synthetic` flag).
  - Build **Classifier**: transparent Kannada + English keyword/rule classifier + TF-IDF + Logistic Regression fallback; report per-class precision/recall.
  - Build **Deduplicator**: spatial (~100 m) + temporal + text similarity clustering that preserves cluster count to boost priority.
  - Build **Verifier**: `verified` / `unverified` / `pending` / `rejected` using flood mask/confidence proximity, neighbor corroboration, terrain consistency, and completeness, storing numeric reliability score + explainable reasons.
  - Build **Priority Scorer**: configurable weighted combination of severity, people count, reliability, flood confidence, exposure score, vulnerability (facility distance, road blockage), and report age; expose `GET /api/priority-locations`, `GET /api/reports`, `PATCH /api/reports/{id}`, and bilingual alert endpoints (`POST /api/alerts`, `GET /api/alerts`).
  - Generate realistic **synthetic** 2019 reports (`is_synthetic=true` everywhere) with deliberate noise (dry-area reports, duplicates, conflicting categories, vague Kannada/English text).
- **Tests & Gate**: Unit tests for classifier, dedup, verification, priority scoring; FastAPI smoke tests (`pytest`).

### Phase 4: Evaluation & Ablation (`/notebooks` & `/docs`)
- **Tasks**:
  - Run evaluation script comparing **Satellite-only** vs. **Crowd-only** vs. **Fused** prioritization against ground-truth simulator labels (Precision@k, NDCG@k) plus factor ablation.
  - Output tables and figures to `/docs`.
- **Tests & Gate**: Reproducible evaluation script passes and generates `/docs` artifacts.

### Phase 5: Frontend — Responder Dashboard & Community PWA (`/frontend`)
- **Tasks**:
  - Build React + Vite + Leaflet + `react-i18next` (Kannada + English, Noto Sans Kannada font, extensible locale JSONs).
  - **Responder Dashboard**: flood confidence shading, affected buildings, blocked roads + suggested accessible routes, hospitals/proxy shelters, report markers (verified vs. unverified styling), priority ranking panel, category/urgency/status/area filters, bilingual alert broadcaster, clear legend, and prominent **"SYNTHETIC DEMO DATA"** banner.
  - **Community PWA**: mobile-first 3-tap reporting (large category icons, auto GPS + manual pin fallback), nearest safe shelter/hospital & blocked-road warnings, own-report status tracker, bilingual alert receiver (polling + Notification API).
  - **Low-bandwidth / Offline**: Service Worker caching, IndexedDB offline queue with auto-sync and visible `saved offline` / `sent` state, Lite Mode toggle (vector outlines only, no basemap tiles).
- **Tests & Gate**: Production build succeeds; offline/throttled network test verified; end-to-end smoke test of dashboard + PWA flows.

### Phase 6: Documentation & Final Packaging (`/docs`, `README.md`)
- **Tasks**:
  - Finalize `README.md` (single-command run instructions, Windows-friendly steps, demo script), `DATA_SOURCES.md`, Mermaid architecture diagram, methodology write-up draft (data, methods, evaluation, limitations, future work), and explicit list of remaining manual steps (e.g., plugging in real KSNDMC data).

---

## 4. Key Assumptions & Risks
- **Python 3.14 on Windows**: The host has Python 3.14.5 installed. Some geospatial wheels (`rasterio`, `geopandas`, `scikit-image`) may require prebuilt wheels or a Python 3.11/3.12 virtual environment if 3.14 wheels are missing for a package; we will test pip installation in Phase 0/1 and note if Python 3.11 is needed.
- **Sentinel-1 SAR Limitations**: SAR struggles with double-bounce in dense built-up areas, flooded vegetation, and radar shadow/layover; we will log uncertainty and carry continuous confidence rather than a binary mask.
- **Infrastructure & Population Gaps**: OSM and Open Buildings have known completeness gaps in rural Karnataka; WorldPop/GHSL are modelled estimates (~100 m), not census counts; schools/community halls are **proxy shelters**, not official disaster shelters.
- **AOI Data Size**: Chikodi + Athani + Raibag taluks cover a substantial stretch of the Krishna basin. If GEE export or OSM/building downloads exceed practical local memory/time limits, we will narrow the AOI to the core Krishna river corridor across the three taluks and notify you.
- **Synthetic Crowd Data**: Since real 2019 citizen reports do not exist, all reports are synthetic (`is_synthetic=true`); evaluation metrics demonstrate pipeline behavior, not real-world accuracy.
