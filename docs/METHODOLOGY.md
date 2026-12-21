# Methodology & Research Write-Up Draft

## 1. Study Area & Event
- **Event**: August 2019 Krishna Basin Floods (peak inundation ~5–12 August 2019).
- **Study Area**: Chikodi, Athani, and Raibag taluks in Belagavi district, Karnataka, India (configured in `config.yaml`).

## 2. Data Sources
All environmental and infrastructure layers are real datasets (see `DATA_SOURCES.md` for URLs, licenses, and acquisition dates):
- **Sentinel-1 GRD (IW, VV/VH)**: Pre-flood (July 2019) and during-flood (5–12 August 2019) acquisitions matched by **identical orbit direction and relative orbit** to eliminate viewing-geometry bias.
- **Masking & Terrain**: JRC Global Surface Water (`occurrence >= 80%`) for permanent water; SRTM DEM (`slope > 5°`) and MERIT Hydro HAND (`hnd`) to suppress terrain/shadow false positives.
- **Exposure & Infrastructure**: Merged Google Open Buildings v3 + OpenStreetMap buildings; OSM drive road network; OSM hospitals/clinics and schools/community halls (labelled **proxy shelters**); WorldPop 2019 (~100 m) population.
- **Crowd Data (Synthetic)**: Real 2019 citizen reports do not exist; synthetic Kannada + English reports (`is_synthetic=true`) with deliberate noise (dry-area reports, duplicates, mislabelled categories, vague text) are generated to validate the intelligence pipeline.

## 3. Methods
1. **Confidence-Aware SAR Flood Mapping**: Instead of a binary mask, each pixel receives a continuous confidence score in `[0, 1]` combining VV/VH backscatter drop magnitude beyond Otsu threshold, VV+VH polarization agreement, low-slope/low-HAND plausibility, and proximity to permanent water.
2. **Exposure & Accessibility Overlay**: All layers are projected to `EPSG:32643` (UTM 43N) for metric area/distance calculations and stored in `EPSG:4326`. Affected buildings, blocked road segments, flood-affected vs. accessible facilities, and a 500 m composite Exposure Score grid are exported in full and simplified (`_lite.geojson`) formats.
3. **Crowd-Intelligence Pipeline**:
   - **Idempotency**: Client-generated `client_id` UUID prevents duplicate creation during offline retries.
   - **Multilingual Classification**: Transparent Kannada + English keyword rules with a script-agnostic TF-IDF (`char_wb` n-grams) + Logistic Regression fallback.
   - **Deduplication**: Spatial (`<= 100 m`), temporal (`<= 12 h`), and text-similarity clustering merges duplicates into a single `ReportCluster` while preserving `report_count` and `total_people` so corroboration *increases* priority.
   - **Explainable Verification**: Combines SAR flood confidence/proximity, neighbor corroboration, AOI bounds, and completeness into `verified`, `pending`, `unverified`, or `rejected` with human-readable reasons.
   - **Fused Prioritization**: Weighted combination of category severity, people count, reliability, flood confidence, exposure score, vulnerability (nearest accessible facility distance + nearby road blockages), and report recency.

## 4. Evaluation & Ablation
`notebooks/evaluate_prioritization.py` compares **Satellite-only**, **Crowd-only**, and **Fused** rankings on the synthetic benchmark (`Precision@5/10/20`, `NDCG@10`), plus ablations removing reliability and vulnerability. Results are saved to `docs/evaluation_comparison.csv` and `docs/evaluation_chart.png`.

## 5. Honest Limitations & Future Work
- **SAR Physics**: C-band Sentinel-1 struggles with double-bounce scattering in dense urban centres, emergent/flooded vegetation, and radar shadow/layover.
- **Rural Data Gaps**: OSM and Google Open Buildings have incomplete coverage in rural Karnataka; WorldPop is a modelled disaggregation, not a census count; schools/community halls are **proxy shelters** and may lack disaster supplies.
- **Synthetic Crowd Evaluation**: Metrics on synthetic reports demonstrate pipeline behavior, not real-world operational accuracy.
- **Future Work**: Incorporate Sentinel-2 optical water indices (NDWI) when cloud-free, real-time KSNDMC telemetric rain/river-gauge feeds, and Marathi/Hindi i18n packs.
