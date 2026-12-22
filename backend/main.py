"""
FastAPI Backend for Post-Flood Impact Assessment & Crowd-Intelligence Coordination.
Serves gzipped GeoJSON GIS layers (with bbox & lite mode), idempotent crowd reports,
deduplication, verification, priority ranking, accessible routing, and bilingual alerts.
"""

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import geopandas as gpd
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field
from shapely.geometry import box
from sqlalchemy.orm import Session

from backend.classifier import ReportClassifier
from backend.database import Alert, CitizenReport, ReportCluster, get_db, init_db
from backend.intelligence import GISContext, haversine_m, ingest_report
from backend.routing import AccessibleRouter
from gis.config import get_data_dirs, load_config

app = FastAPI(
    title="Krishna Basin Post-Flood Response & Crowd-Intelligence API",
    version="1.0.0",
)

app.add_middleware(GZipMiddleware, minimum_size=500)
cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

classifier = ReportClassifier()
gis_ctx = GISContext()
router_engine = AccessibleRouter()


@app.on_event("startup")
def on_startup() -> None:
    init_db()


# ---------- Pydantic Schemas ----------

class ReportCreate(BaseModel):
    client_id: str = Field(..., min_length=4, max_length=64)
    type: str = Field("rescue", description="rescue, medical, food_water, shelter, road_block")
    lat: float
    lon: float
    text: str = ""
    people_count: int = Field(1, ge=1, le=1000)
    contact: Optional[str] = None
    offline_created_at: Optional[dt.datetime] = None
    is_synthetic: bool = False


class StatusPatch(BaseModel):
    responder_status: str = Field(..., pattern="^(open|assigned|resolved)$")


class AlertCreate(BaseModel):
    title_en: str
    title_kn: str
    message_en: str
    message_kn: str
    severity: str = Field("warning", pattern="^(info|warning|critical)$")
    center_lat: float
    center_lon: float
    radius_m: float = Field(5000.0, ge=100.0, le=50000.0)


# ---------- GIS Layer Helpers ----------

def _load_geojson_layer(filename: str, lite: bool, bbox: Optional[str]) -> Dict[str, Any]:
    proc_dir = get_data_dirs()["processed"]
    stem = Path(filename).stem
    target = proc_dir / (f"{stem}_lite.geojson" if lite else filename)
    if not target.exists():
        target = proc_dir / filename
    if not target.exists():
        return {"type": "FeatureCollection", "features": [], "notice": f"{filename} not yet generated"}

    if bbox:
        try:
            minx, miny, maxx, maxy = [float(x) for x in bbox.split(",")]
            gdf = gpd.read_file(target, bbox=(minx, miny, maxx, maxy))
            return json.loads(gdf.to_json())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid bbox parameter: {exc}")

    return json.loads(target.read_text(encoding="utf-8"))


# ---------- Health & Summary ----------

@app.get("/api/health")
def health() -> Dict[str, str]:
    return {"status": "ok", "event": "August 2019 Krishna Basin Floods (Belagavi)"}


@app.get("/api/summary")
def get_summary(db: Session = Depends(get_db)) -> Dict[str, Any]:
    proc_dir = get_data_dirs()["processed"]
    flood_sum = json.loads((proc_dir / "flood_summary.json").read_text()) if (proc_dir / "flood_summary.json").exists() else {}
    overlay_sum = json.loads((proc_dir / "overlay_summary.json").read_text()) if (proc_dir / "overlay_summary.json").exists() else {}
    s1_info = json.loads((proc_dir / "s1_scene_selection.json").read_text()) if (proc_dir / "s1_scene_selection.json").exists() else {}

    total_clusters = db.query(ReportCluster).count()
    verified_clusters = db.query(ReportCluster).filter(ReportCluster.verification_status == "verified").count()
    synthetic_count = db.query(CitizenReport).filter(CitizenReport.is_synthetic == True).count()

    return {
        "flood": flood_sum,
        "overlay": overlay_sum,
        "taluk_summary": overlay_sum.get("taluk_summary", []),
        "sentinel1": s1_info.get("selected", {}),
        "reports": {
            "total_clusters": total_clusters,
            "verified_clusters": verified_clusters,
            "synthetic_reports": synthetic_count,
        },
    }


# ---------- GIS Layer Endpoints ----------

@app.get("/api/layers/flood")
def layer_flood(lite: bool = False, bbox: Optional[str] = None) -> Dict[str, Any]:
    return _load_geojson_layer("flood_extent.geojson", lite=lite, bbox=bbox)


@app.get("/api/layers/buildings/affected")
def layer_buildings_affected(lite: bool = False, bbox: Optional[str] = None) -> Dict[str, Any]:
    return _load_geojson_layer("affected_buildings.geojson", lite=lite, bbox=bbox)


@app.get("/api/layers/roads/blocked")
def layer_roads_blocked(lite: bool = False, bbox: Optional[str] = None) -> Dict[str, Any]:
    return _load_geojson_layer("blocked_roads.geojson", lite=lite, bbox=bbox)


@app.get("/api/layers/facilities")
def layer_facilities(lite: bool = False, bbox: Optional[str] = None) -> Dict[str, Any]:
    return _load_geojson_layer("facilities_status.geojson", lite=lite, bbox=bbox)


@app.get("/api/layers/population")
@app.get("/api/layers/exposure")
def layer_exposure(lite: bool = False, bbox: Optional[str] = None) -> Dict[str, Any]:
    return _load_geojson_layer("exposure_grid.geojson", lite=lite, bbox=bbox)


# ---------- Crowd Reports & Priority Intelligence ----------

def _serialize_cluster(c: ReportCluster) -> Dict[str, Any]:
    return {
        "id": c.id,
        "category": c.category,
        "lat": c.lat,
        "lon": c.lon,
        "report_count": c.report_count,
        "total_people": c.total_people,
        "reliability_score": c.reliability_score,
        "verification_status": c.verification_status,
        "verification_reasons": json.loads(c.verification_reasons or "[]"),
        "flood_confidence": c.flood_confidence,
        "exposure_score": c.exposure_score,
        "nearest_facility_km": c.nearest_facility_km,
        "road_blocked_nearby": c.road_blocked_nearby,
        "priority_score": c.priority_score,
        "responder_status": c.responder_status,
        "is_synthetic": c.is_synthetic,
        "created_at": c.created_at.isoformat() + "Z",
        "sample_texts": [r.text for r in c.reports[:3] if r.text],
    }


@app.post("/api/reports")
def create_report(payload: ReportCreate, db: Session = Depends(get_db)) -> Dict[str, Any]:
    data = payload.model_dump()
    if data["offline_created_at"] is None:
        data["offline_created_at"] = dt.datetime.utcnow()

    report, cluster, was_dup = ingest_report(db, classifier, gis_ctx, data)
    return {
        "id": report.id,
        "client_id": report.client_id,
        "cluster_id": cluster.id,
        "classified_type": report.classified_type,
        "classification_source": report.classification_source,
        "verification_status": cluster.verification_status,
        "reliability_score": cluster.reliability_score,
        "priority_score": cluster.priority_score,
        "deduplicated_retry": was_dup,
        "is_synthetic": report.is_synthetic,
    }


@app.get("/api/reports")
def list_reports(
    category: Optional[str] = None,
    verification_status: Optional[str] = None,
    responder_status: Optional[str] = None,
    min_priority: float = 0.0,
    bbox: Optional[str] = None,
    client_id: Optional[str] = None,
    db: Session = Depends(get_db),
) -> List[Dict[str, Any]]:
    if client_id:
        rep = db.query(CitizenReport).filter(CitizenReport.client_id == client_id).first()
        if not rep or not rep.cluster:
            return []
        return [_serialize_cluster(rep.cluster)]

    q = db.query(ReportCluster).filter(ReportCluster.priority_score >= min_priority)
    if category:
        q = q.filter(ReportCluster.category == category)
    if verification_status:
        q = q.filter(ReportCluster.verification_status == verification_status)
    if responder_status:
        q = q.filter(ReportCluster.responder_status == responder_status)

    clusters = q.order_by(ReportCluster.priority_score.desc()).all()
    if bbox:
        minx, miny, maxx, maxy = [float(x) for x in bbox.split(",")]
        clusters = [c for c in clusters if (minx <= c.lon <= maxx and miny <= c.lat <= maxy)]

    return [_serialize_cluster(c) for c in clusters]


@app.get("/api/priority-locations")
def priority_locations(limit: int = Query(20, ge=1, le=200), db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    clusters = (
        db.query(ReportCluster)
        .filter(ReportCluster.verification_status != "rejected", ReportCluster.responder_status != "resolved")
        .order_by(ReportCluster.priority_score.desc())
        .limit(limit)
        .all()
    )
    return [_serialize_cluster(c) for c in clusters]


@app.patch("/api/reports/{cluster_id}")
def update_cluster_status(cluster_id: int, patch: StatusPatch, db: Session = Depends(get_db)) -> Dict[str, Any]:
    cluster = db.query(ReportCluster).filter(ReportCluster.id == cluster_id).first()
    if not cluster:
        raise HTTPException(status_code=404, detail="Report cluster not found")
    cluster.responder_status = patch.responder_status
    cluster.updated_at = dt.datetime.utcnow()
    db.commit()
    db.refresh(cluster)
    return _serialize_cluster(cluster)


# ---------- Accessible Routing & Nearest Safe Facilities ----------

@app.get("/api/route")
def accessible_route(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
) -> Dict[str, Any]:
    return router_engine.find_route(start_lat, start_lon, end_lat, end_lon)


# ---------- Bilingual Alerts ----------

@app.post("/api/alerts")
def create_alert(payload: AlertCreate, db: Session = Depends(get_db)) -> Dict[str, Any]:
    alert = Alert(**payload.model_dump())
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return {
        "id": alert.id,
        "title_en": alert.title_en,
        "title_kn": alert.title_kn,
        "message_en": alert.message_en,
        "message_kn": alert.message_kn,
        "severity": alert.severity,
        "center_lat": alert.center_lat,
        "center_lon": alert.center_lon,
        "radius_m": alert.radius_m,
        "created_at": alert.created_at.isoformat() + "Z",
    }


@app.get("/api/alerts")
def list_alerts(lat: Optional[float] = None, lon: Optional[float] = None, db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    alerts = db.query(Alert).filter(Alert.active == True).order_by(Alert.created_at.desc()).all()
    results = []
    for a in alerts:
        if lat is not None and lon is not None:
            if haversine_m(lat, lon, a.center_lat, a.center_lon) > a.radius_m:
                continue
        results.append({
            "id": a.id,
            "title_en": a.title_en,
            "title_kn": a.title_kn,
            "message_en": a.message_en,
            "message_kn": a.message_kn,
            "severity": a.severity,
            "center_lat": a.center_lat,
            "center_lon": a.center_lon,
            "radius_m": a.radius_m,
            "created_at": a.created_at.isoformat() + "Z",
        })
    return results
