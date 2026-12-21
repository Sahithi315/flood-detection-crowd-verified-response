"""Unit tests for crowd classification, deduplication, verification, and priority scoring."""

import datetime as dt
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.classifier import ReportClassifier
from backend.database import Base
from backend.intelligence import GISContext, compute_priority_score, ingest_report, verify_report
from gis.config import load_config


class MockGISContext(GISContext):
    """Deterministic spatial mock for unit testing without external GeoJSON files."""

    def __init__(self, flood_conf=0.82, flood_dist=0.0, exposure=0.75):
        super().__init__()
        self._mock_conf = flood_conf
        self._mock_dist = flood_dist
        self._mock_exp = exposure

    def query_point(self, lat: float, lon: float):
        return {
            "flood_confidence": self._mock_conf,
            "flood_dist_m": self._mock_dist,
            "exposure_score": self._mock_exp,
            "nearest_facility_km": 3.5,
            "road_blocked_nearby": True,
        }


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def test_classifier_english_and_kannada():
    clf = ReportClassifier()
    cat1, src1 = clf.predict("Family trapped on roof, need boat rescue!", "food_water")
    assert cat1 == "rescue" and src1 == "rule"

    cat2, src2 = clf.predict("ಕುಡಿಯುವ ನೀರು ಮತ್ತು ಆಹಾರ ಬೇಕಾಗಿದೆ", "rescue")
    assert cat2 == "food_water" and src2 == "rule"

    cat3, src3 = clf.predict("ರಸ್ತೆ ಸಂಪೂರ್ಣ ಮುಚ್ಚಿದೆ bridge submerged", "rescue")
    assert cat3 == "road_block" and src3 == "rule"


def test_verification_statuses():
    cfg = load_config()
    # Inside flood + corroborated -> verified
    score, status, reasons = verify_report(0.85, 0.0, 2, "Stranded near Krishna river", 5, 16.50, 74.67, cfg)
    assert status == "verified"
    assert score >= 0.65
    assert len(reasons) >= 3

    # Dry area + no neighbors + minimal text -> unverified
    score2, status2, _ = verify_report(0.0, 2500.0, 0, "ok", 1, 16.50, 74.67, cfg)
    assert status2 == "unverified"
    assert score2 < 0.35

    # Out of AOI -> rejected
    _, status3, _ = verify_report(0.0, 99999.0, 0, "Fake", 1, 28.61, 77.20, cfg)
    assert status3 == "rejected"


def test_dedup_and_idempotency(db_session):
    clf = ReportClassifier()
    gis_ctx = MockGISContext()
    cid = str(uuid.uuid4())
    now = dt.datetime.utcnow()

    payload1 = {
        "client_id": cid,
        "type": "rescue",
        "lat": 16.5000,
        "lon": 74.6700,
        "text": "People trapped on roof near Kallol",
        "people_count": 4,
        "offline_created_at": now,
        "is_synthetic": True,
    }
    _, cluster1, dup1 = ingest_report(db_session, clf, gis_ctx, payload1)
    assert not dup1
    assert cluster1.report_count == 1
    p1 = cluster1.priority_score

    # Retry same client_id -> idempotent, no duplicate
    _, cluster1_retry, dup_retry = ingest_report(db_session, clf, gis_ctx, payload1)
    assert dup_retry
    assert cluster1_retry.id == cluster1.id
    assert cluster1_retry.report_count == 1

    # Second independent report within 30m -> merges into cluster & raises priority
    payload2 = {
        "client_id": str(uuid.uuid4()),
        "type": "rescue",
        "lat": 16.5002,
        "lon": 74.6701,
        "text": "Trapped on roof at Kallol village, need boat",
        "people_count": 6,
        "offline_created_at": now + dt.timedelta(minutes=15),
        "is_synthetic": True,
    }
    _, cluster2, dup2 = ingest_report(db_session, clf, gis_ctx, payload2)
    assert not dup2
    assert cluster2.id == cluster1.id
    assert cluster2.report_count == 2
    assert cluster2.total_people == 10
    assert cluster2.priority_score > p1


def test_priority_scoring_ordering():
    cfg = load_config()
    high = compute_priority_score("rescue", 15, 3, 0.9, 0.85, 0.8, 6.0, True, 1.0, cfg)
    low = compute_priority_score("road_block", 1, 1, 0.3, 0.1, 0.1, 1.0, False, 24.0, cfg)
    assert high > low
