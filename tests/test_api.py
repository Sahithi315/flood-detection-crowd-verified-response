"""FastAPI endpoint smoke tests."""

import uuid
from fastapi.testclient import TestClient
from backend.main import app
from backend.database import init_db

init_db()
client = TestClient(app)


def test_health_and_layers():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    for ep in ["/api/layers/flood?lite=true", "/api/layers/facilities", "/api/layers/exposure?lite=true"]:
        resp = client.get(ep)
        assert resp.status_code == 200
        assert resp.json()["type"] == "FeatureCollection"


def test_report_lifecycle_and_alerts():
    cid = str(uuid.uuid4())
    payload = {
        "client_id": cid,
        "type": "medical",
        "lat": 16.535,
        "lon": 74.712,
        "text": "Pregnant woman needs ambulance near Yadur",
        "people_count": 2,
        "is_synthetic": True,
    }
    r1 = client.post("/api/reports", json=payload)
    assert r1.status_code == 200
    data1 = r1.json()
    assert data1["classified_type"] == "medical"
    assert data1["deduplicated_retry"] is False
    cluster_id = data1["cluster_id"]

    # Idempotent retry
    r2 = client.post("/api/reports", json=payload)
    assert r2.status_code == 200
    assert r2.json()["deduplicated_retry"] is True

    # Priority list & responder status patch
    prio = client.get("/api/priority-locations")
    assert prio.status_code == 200

    patch = client.patch(f"/api/reports/{cluster_id}", json={"responder_status": "assigned"})
    assert patch.status_code == 200
    assert patch.json()["responder_status"] == "assigned"

    # Bilingual alert creation & location query
    alert_resp = client.post("/api/alerts", json={
        "title_en": "Evacuate Low-Lying Areas",
        "title_kn": "ತಗ್ಗು ಪ್ರದೇಶಗಳಿಂದ ಸ್ಥಳಾಂತರಿಸಿ",
        "message_en": "Krishna river water rising near Kallol.",
        "message_kn": "ಕಲ್ಲೋಳ ಬಳಿ ಕೃಷ್ಣಾ ನದಿ ನೀರು ಏರುತ್ತಿದೆ.",
        "severity": "critical",
        "center_lat": 16.50,
        "center_lon": 74.67,
        "radius_m": 10000,
    })
    assert alert_resp.status_code == 200

    alerts_near = client.get("/api/alerts?lat=16.51&lon=74.68")
    assert alerts_near.status_code == 200
    assert len(alerts_near.json()) >= 1
