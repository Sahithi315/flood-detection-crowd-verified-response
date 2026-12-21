# An Integrated Geospatial and Crowd-Intelligence Framework for Post-Flood Impact Assessment and Emergency Response Coordination

**Case Study:** August 2019 Krishna Basin Floods — Chikodi, Athani, and Raibag taluks (Belagavi, Karnataka, India).

> **Important Honesty Note:** Satellite, terrain, OSM, and WorldPop layers are **real data**. Citizen reports are **synthetic (`is_synthetic=true`)** because real 2019 crowd reports do not exist; evaluation metrics demonstrate pipeline behavior, not real-world accuracy.

---

## Repository Structure
- `/gis` — Configuration, data acquisition (`download_data.py`), Sentinel-1 flood confidence (`flood_detection.py`), exposure overlay (`overlay_exposure.py`), and KSNDMC validation (`validate.py`).
- `/backend` — FastAPI server (`main.py`), SQLite+SQLAlchemy models (`database.py`), Kannada+English classifier (`classifier.py`), deduplication/verification/priority engine (`intelligence.py`), accessible routing (`routing.py`), and synthetic seeder (`seed_synthetic.py`).
- `/frontend` — React + Vite + Leaflet + `react-i18next` (Kannada & English) Responder Dashboard & offline-tolerant Community PWA (Service Worker + IndexedDB + Lite Mode).
- `/data` — `raw/`, `processed/`, `validation/` (with `placeholder_ksndmc_2019.csv`).
- `/notebooks` — Prioritization & ablation evaluation (`evaluate_prioritization.py`).
- `/docs` — `ARCHITECTURE.md`, `METHODOLOGY.md`, evaluation outputs, and validation reports.

---

## Quick Setup & Run (Windows PowerShell)

1. **Create & activate environment + install dependencies**:
   ```powershell
   .\run.ps1 install
   ```
2. **Authenticate Google Earth Engine** (required once for Sentinel-1, JRC, DEM, WorldPop, Open Buildings):
   ```powershell
   .\.venv\Scripts\earthengine.exe authenticate
   Copy-Item .env.example .env
   # Edit .env and set GEE_PROJECT_ID=<your-gcp-project-id>
   ```
3. **Run the pipeline stages**:
   ```powershell
   .\run.ps1 data      # Download Sentinel-1, JRC, SRTM/HAND, WorldPop, Open Buildings, OSM
   .\run.ps1 flood     # Run SAR flood detection & confidence mapping
   .\run.ps1 overlay   # Compute affected buildings, blocked roads, exposure grid
   .\run.ps1 seed      # Seed 80+ synthetic Kannada/English reports (is_synthetic=true)
   .\run.ps1 eval      # Run Satellite-only vs Crowd-only vs Fused evaluation
   .\run.ps1 validate  # Run KSNDMC validation (uses placeholder until real CSV is added)
   ```
4. **Run tests**:
   ```powershell
   .\run.ps1 test
   ```
5. **Start Backend & Frontend**:
   ```powershell
   .\run.ps1 run
   ```
   - Responder & Community UI: `http://localhost:5173`
   - FastAPI Swagger Docs: `http://localhost:8000/docs`

---

## Demo Script (Viva / Walkthrough)
1. **Responder Dashboard**: Open `http://localhost:5173`. Show the `SYNTHETIC DEMO DATA` banner, flood confidence shading (red/orange/amber), blocked roads, hospitals vs. proxy shelters, and the ranked **Priority Relief Locations** panel. Click **Accessible Route** on a report to compute a road path avoiding flooded segments, or **Assign Team / Mark Resolved**.
2. **Kannada + Lite Mode**: Click **ಕನ್ನಡ** in the top bar to switch the entire UI to Kannada (`Noto Sans Kannada`). Toggle **Lite Mode** to strip basemap tiles and fetch simplified `_lite.geojson` payloads.
3. **Offline Community PWA Test**:
   - Switch to **Community Help (PWA)** tab.
   - Open Chrome DevTools → **Network** → set throttling to **Offline**.
   - Tap a category icon (e.g. *Rescue*), keep/adjust GPS coordinates, and tap **Send Help Request**.
   - Observe the report is stored in **IndexedDB** with status **`Saved Offline`**.
   - Switch Network back to **No throttling / Online** → the queue auto-syncs to `POST /api/reports` idempotently and updates to **`Sent to Responders`**.

---

## Manual Steps Still Required From You
1. **Google Earth Engine Authentication**: Run `.\.venv\Scripts\earthengine.exe authenticate` and set `GEE_PROJECT_ID` in `.env`, then run `.\run.ps1 data`, `.\run.ps1 flood`, `.\run.ps1 overlay`.
2. **Real KSNDMC Validation Data**: Place your August 2019 KSNDMC CSV/GeoJSON in `data/validation/` (following `data/validation/README.md`) and run `.\.venv\Scripts\python.exe -m gis.validate --file data/validation/<your_file>.csv`.
