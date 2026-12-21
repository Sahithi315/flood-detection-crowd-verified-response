# KSNDMC Validation Data Format

Place your real KSNDMC (Karnataka State Natural Disaster Monitoring Centre) August 2019 validation file in this directory (`data/validation/`), e.g., `ksndmc_belagavi_2019.csv` or `.geojson`.

## Expected CSV Columns
- `village_name` (string): Village or town name
- `taluk` (string): `Chikodi`, `Athani`, or `Raibag`
- `lat` (float): Village centroid latitude (WGS84 / EPSG:4326)
- `lon` (float): Village centroid longitude (WGS84 / EPSG:4326)
- `ksndmc_flooded` (0 or 1): Whether KSNDMC / revenue records list the village as inundated
- `rainfall_mm` (float, optional): Cumulative rainfall (mm) during 1–12 Aug 2019
- `reported_affected_pop` (int/float, optional): Official affected population count
- `damage_notes` (string, optional): Notes on house/crop/road damage

Run validation:
```powershell
.\.venv\Scripts\python.exe -m gis.validate --file data/validation/your_file.csv
```
If no custom file is passed, `validate.py` uses `placeholder_ksndmc_2019.csv` (clearly marked as a placeholder for testing).
