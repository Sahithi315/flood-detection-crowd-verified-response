# Data Sources & Provenance Log

> Every dataset used in this project is real and documented below with its source URL, license, download date, and processing applied. Synthetic data is used **only** for demo citizen reports (`is_synthetic=true`) and clearly labelled placeholder validation files.

| Dataset | Source / Collection | URL | License | Download Date | Processing Applied |
|---|---|---|---|---|---|
| Sentinel-1 SAR GRD (IW, VV/VH) | Google Earth Engine `COPERNICUS/S1_GRD` | https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S1_GRD | Copernicus Sentinel Data (Free, full, open) | 2026-12-20 | Orbit-matched `DESCENDING rel=63` pair (`2019-07-28` pre + `2019-08-21` post-peak, 45m export), median speckle filter, VV/VH diff, Otsu threshold, confidence `[0,1]` |
| JRC Global Surface Water | Google Earth Engine `JRC/GSW1_4/GlobalSurfaceWater` | https://global-surface-water.appspot.com/ | European Commission JRC (Open) | 2026-12-20 | Occurrence ≥ 80% used to mask permanent water bodies |
| SRTM / MERIT Hydro HAND | `USGS/SRTMGL1_003` + `MERIT/Hydro/v1_0_1` | https://developers.google.com/earth-engine/datasets/catalog/USGS_SRTMGL1_003 | Public Domain / Copernicus | 2026-12-20 | Clipped to AOI (50m); slope (< 5°) and HAND masking |
| Copernicus EMS Rapid Mapping (Cross-check) | Copernicus EMS API | https://emergency.copernicus.eu/mapping/list-of-activations-rapid | Copernicus Open | 2026-12-20 | Queried for Aug 2019 India/Karnataka; confirmed no activation exists |
| Building Footprints | Google Open Buildings v3 + OSM | https://sites.research.google/open-buildings/ | CC BY 4.0 / ODbL | 2026-12-20 | 40,487 merged buildings (25,487 OSM + Google Open Buildings `conf >= 0.70`); rural gaps noted |
| Roads, Hospitals, Schools, Community Halls | OpenStreetMap (Overpass API / OSMnx) | https://www.openstreetmap.org/ | ODbL 1.0 | 2026-12-20 | 131,836 road segments; 110 facilities (schools/halls tagged `proxy_shelter`) |
| Population (~100 m) | WorldPop India 2019 (`WorldPop/GP/100m/pop`) | https://www.worldpop.org/ | CC BY 4.0 | 2026-12-20 | Clipped to AOI, zonal sum per 500 m cell weighted by flood confidence |
| Admin Boundaries (Taluk) | OpenStreetMap / Nominatim | https://www.openstreetmap.org/ | ODbL 1.0 | 2026-12-20 | Belagavi taluk query clipped to AOI |
| KSNDMC Validation (User-Supplied) | KSNDMC (user-provided) / Placeholder | N/A | User-supplied | N/A | Placeholder CSV provided in `data/validation/` for testing `validate.py` |
