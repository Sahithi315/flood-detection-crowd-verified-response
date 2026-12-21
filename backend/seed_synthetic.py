"""
Synthetic 2019 Citizen Report Generator (is_synthetic=True everywhere)
Generates realistic, noisy multilingual (Kannada + English) reports across
Chikodi, Athani, and Raibag to demonstrate and test classification,
deduplication, verification, and priority ranking.
"""

import datetime as dt
import json
import random
import uuid
from typing import Dict, List, Tuple

import geopandas as gpd

from backend.classifier import ReportClassifier
from backend.database import CitizenReport, ReportCluster, SessionLocal, init_db
from backend.intelligence import GISContext, ingest_report
from gis.config import get_data_dirs

SEED = 42

# Real village coordinates along Krishna & tributaries in Chikodi, Raibag, Athani
FLOOD_CORRIDOR_ANCHORS: List[Tuple[str, float, float]] = [
    ("Kallol", 16.498, 74.668),
    ("Yadur", 16.535, 74.712),
    ("Ankali", 16.462, 74.645),
    ("Kudachi", 16.630, 74.855),
    ("Ugar_Khurd", 16.665, 74.835),
    ("Satti", 16.695, 75.015),
    ("Darur", 16.660, 74.980),
    ("Ingali", 16.515, 74.690),
    ("Manjari", 16.555, 74.735),
]

DRY_UPLAND_ANCHORS: List[Tuple[str, float, float]] = [
    ("Chikodi_Town", 16.430, 74.585),
    ("Raibag_Town", 16.490, 74.775),
    ("Athani_Town", 16.730, 75.065),
]

TEMPLATES: Dict[str, List[str]] = {
    "rescue": [
        "Family trapped on roof near river, need boat rescue immediately",
        "ಪ್ರವಾಹ ನೀರಿನಲ್ಲಿ ಸಿಲುಕಿದ್ದೇವೆ, ದೋಣಿ ರಕ್ಷಣೆ ಬೇಕು",
        "Water entered house, 6 people stranded on terrace",
        "ಮನೆ ಮುಳುಗಿದೆ, ಮೇಲ್ಛಾವಣಿ ಮೇಲೆ ಸಿಲುಕಿದ್ದೇವೆ ಕಾಪಾಡಿ",
    ],
    "medical": [
        "Elderly person with high fever needs ambulance and medicine",
        "ಗರ್ಭಿಣಿ ಮಹಿಳೆಗೆ ತಕ್ಷಣ ವೈದ್ಯಕೀಯ ಸಹಾಯ ಮತ್ತು ಆಂಬ್ಯುಲೆನ್ಸ್ ಬೇಕು",
        "Child injured during evacuation, need doctor urgently",
        "ಆಸ್ಪತ್ರೆಗೆ ಹೋಗಲು ಸಾಧ್ಯವಾಗುತ್ತಿಲ್ಲ, ಔಷಧಿ ಬೇಕು",
    ],
    "food_water": [
        "No drinking water or food packets for 20 people since morning",
        "ಕುಡಿಯುವ ನೀರು ಮತ್ತು ಆಹಾರ ಬೇಕಾಗಿದೆ, ಮಕ್ಕಳು ಹಸಿವಿನಿಂದ ಇದ್ದಾರೆ",
        "Need clean drinking water and milk for infants",
        "ಪರಿಹಾರ ಕೇಂದ್ರದಲ್ಲಿ ಊಟ ಮತ್ತು ಕುಡಿಯುವ ನೀರು ಇಲ್ಲ",
    ],
    "shelter": [
        "House damaged by floodwater, family needs shelter camp",
        "ಮನೆ ಬಿದ್ದಿದೆ, ಶಾಲೆಯಲ್ಲಿ ತಾತ್ಕಾಲಿಕ ಆಶ್ರಯ ಬೇಕು",
        "25 displaced villagers waiting near school for relief camp",
        "ತಂಗಲು ಸುರಕ್ಷಿತ ಶಿಬಿರ ಮತ್ತು ಟೆಂಟ್ ಬೇಕು",
    ],
    "road_block": [
        "Main bridge submerged and road completely blocked",
        "ಮುಖ್ಯ ರಸ್ತೆ ಮತ್ತು ಸೇತುವೆ ನೀರಿನಲ್ಲಿ ಮುಳುಗಿ ಬಂದ್ ಆಗಿದೆ",
        "Approach road washed out, ambulance cannot pass",
        "ಗ್ರಾಮದ ಸಂಪರ್ಕ ರಸ್ತೆ ಕಡಿತಗೊಂಡಿದೆ",
    ],
}


def generate_synthetic_dataset(n_reports: int = 80) -> List[Dict]:
    rng = random.Random(SEED)
    dirs = get_data_dirs()
    flood_path = dirs["processed"] / "flood_extent.geojson"
    flood_pts: List[Tuple[float, float]] = []
    if flood_path.exists():
        try:
            fgdf = gpd.read_file(flood_path)
            if not fgdf.empty:
                cents = fgdf.to_crs("EPSG:32643").geometry.centroid.to_crs("EPSG:4326")
                flood_pts = [(float(p.y), float(p.x)) for p in cents[:30]]
        except Exception:
            pass

    base_time = dt.datetime(2019, 8, 9, 8, 0, 0)
    records: List[Dict] = []

    for i in range(n_reports):
        is_noise_dry = (i % 7 == 0)
        is_duplicate = (i > 5 and i % 5 == 0)
        is_miscat = (i % 9 == 0)
        is_vague = (i % 11 == 0)

        true_cat = rng.choice(list(TEMPLATES.keys()))
        text = rng.choice(TEMPLATES[true_cat])
        if is_vague:
            text = rng.choice(["help", "urgent", "ಸಹಾಯ", "please"])

        reported_cat = rng.choice(list(TEMPLATES.keys())) if is_miscat else true_cat

        if is_duplicate and records:
            prev = records[-1]
            lat = prev["lat"] + rng.uniform(-0.0004, 0.0004)
            lon = prev["lon"] + rng.uniform(-0.0004, 0.0004)
            true_cat = prev["true_category"]
            reported_cat = prev["type"]
            text = prev["text"]
        elif is_noise_dry:
            _, blat, blon = rng.choice(DRY_UPLAND_ANCHORS)
            lat = blat + rng.uniform(-0.005, 0.005)
            lon = blon + rng.uniform(-0.005, 0.005)
        elif flood_pts and i % 2 == 0:
            blat, blon = rng.choice(flood_pts)
            lat = blat + rng.uniform(-0.003, 0.003)
            lon = blon + rng.uniform(-0.003, 0.003)
        else:
            _, blat, blon = rng.choice(FLOOD_CORRIDOR_ANCHORS)
            lat = blat + rng.uniform(-0.006, 0.006)
            lon = blon + rng.uniform(-0.006, 0.006)

        records.append({
            "client_id": str(uuid.uuid4()),
            "type": reported_cat,
            "true_category": true_cat,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "text": text,
            "people_count": rng.randint(1, 20) if not is_noise_dry else 1,
            "offline_created_at": base_time + dt.timedelta(minutes=i * 12),
            "is_synthetic": True,
            "ground_truth_urgent": (not is_noise_dry) and (true_cat in ("rescue", "medical")),
        })

    # Add 2 out-of-AOI spam records to verify rejection
    records.append({
        "client_id": str(uuid.uuid4()),
        "type": "rescue",
        "true_category": "rescue",
        "lat": 19.076,
        "lon": 72.877,
        "text": "Spam test outside Belagavi AOI",
        "people_count": 5,
        "offline_created_at": base_time,
        "is_synthetic": True,
        "ground_truth_urgent": False,
    })
    return records


def seed_database(n_reports: int = 80) -> Dict[str, object]:
    init_db()
    db = SessionLocal()
    # Clear existing synthetic records so seed is repeatable
    db.query(CitizenReport).filter(CitizenReport.is_synthetic == True).delete()
    db.query(ReportCluster).filter(ReportCluster.is_synthetic == True).delete()
    db.commit()

    records = generate_synthetic_dataset(n_reports)
    clf = ReportClassifier()
    # Train fallback ML model on synthetic texts and record honest metrics
    cls_report = clf.fit_fallback([r["text"] for r in records], [r["true_category"] for r in records])

    gis_ctx = GISContext()
    for rec in records:
        ingest_report(db, clf, gis_ctx, rec)

    total_clusters = db.query(ReportCluster).filter(ReportCluster.is_synthetic == True).count()
    db.close()

    out_dir = get_data_dirs()["docs"]
    (out_dir / "classifier_metrics_synthetic.json").write_text(json.dumps(cls_report, indent=2), encoding="utf-8")
    print(f"[SEED] Seeded {len(records)} synthetic reports -> {total_clusters} deduplicated clusters (is_synthetic=True).")
    return {"reports": len(records), "clusters": total_clusters}


if __name__ == "__main__":
    seed_database()
