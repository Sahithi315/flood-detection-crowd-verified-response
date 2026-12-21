"""
Crowd-Intelligence Engine:
1. Spatial-temporal-textual deduplication (clustering nearby reports without dropping counts)
2. Multi-factor verification (satellite flood confidence, neighbor corroboration, terrain, completeness)
3. Configurable urgency/priority scoring combining satellite exposure + crowd intelligence
"""

import datetime as dt
import json
import math
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
from shapely.geometry import Point
from shapely.strtree import STRtree
from sqlalchemy.orm import Session

from backend.classifier import ReportClassifier
from backend.database import CitizenReport, ReportCluster
from gis.config import get_data_dirs, load_config


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two WGS84 points."""
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def text_similarity(a: str, b: str) -> float:
    """Normalized token + sequence similarity in [0, 1]."""
    a_clean, b_clean = a.strip().lower(), b.strip().lower()
    if not a_clean or not b_clean:
        return 0.0
    seq = SequenceMatcher(None, a_clean, b_clean).ratio()
    ta, tb = set(a_clean.split()), set(b_clean.split())
    jacc = len(ta & tb) / max(1, len(ta | tb))
    return 0.6 * seq + 0.4 * jacc


class GISContext:
    """Cached spatial lookup against processed GIS layers for fast report enrichment."""

    def __init__(self) -> None:
        self.cfg = load_config()
        self.proc_dir = get_data_dirs()["processed"]
        self.metric_crs = self.cfg["crs"]["metric"]
        self.flood_gdf: Optional[gpd.GeoDataFrame] = None
        self.exp_gdf: Optional[gpd.GeoDataFrame] = None
        self.fac_gdf: Optional[gpd.GeoDataFrame] = None
        self.blk_gdf: Optional[gpd.GeoDataFrame] = None
        self._loaded = False

    def load(self) -> None:
        if self._loaded:
            return
        for attr, fname in [
            ("flood_gdf", "flood_extent.geojson"),
            ("exp_gdf", "exposure_grid.geojson"),
            ("fac_gdf", "facilities_status.geojson"),
            ("blk_gdf", "blocked_roads.geojson"),
        ]:
            p = self.proc_dir / fname
            if p.exists():
                try:
                    gdf = gpd.read_file(p)
                    if not gdf.empty:
                        setattr(self, attr, gdf.to_crs(self.metric_crs))
                except Exception:
                    pass
        self._loaded = True

    def query_point(self, lat: float, lon: float) -> Dict[str, Any]:
        """Return satellite flood confidence, exposure score, nearest accessible facility, and road block flag."""
        self.load()
        pt_utm = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").to_crs(self.metric_crs).iloc[0]

        flood_conf = 0.0
        flood_dist_m = 99999.0
        if self.flood_gdf is not None and not self.flood_gdf.empty:
            dists = self.flood_gdf.geometry.distance(pt_utm)
            idx = int(dists.idxmin())
            flood_dist_m = float(dists.loc[idx])
            if flood_dist_m <= 500.0:
                raw_conf = float(self.flood_gdf.loc[idx, "confidence_mean"])
                # Decay confidence smoothly if outside polygon up to 500m
                flood_conf = raw_conf if flood_dist_m == 0.0 else round(raw_conf * max(0.2, 1.0 - flood_dist_m / 600.0), 3)

        exposure_score = 0.0
        if self.exp_gdf is not None and not self.exp_gdf.empty:
            dists = self.exp_gdf.geometry.distance(pt_utm)
            idx = int(dists.idxmin())
            if float(dists.loc[idx]) <= 750.0:
                exposure_score = float(self.exp_gdf.loc[idx, "exposure_score"])

        nearest_fac_km = 5.0
        if self.fac_gdf is not None and not self.fac_gdf.empty:
            acc = self.fac_gdf[self.fac_gdf["accessible"] == True]
            if not acc.empty:
                nearest_fac_km = round(float(acc.geometry.distance(pt_utm).min() / 1000.0), 2)

        road_blocked_nearby = False
        if self.blk_gdf is not None and not self.blk_gdf.empty:
            road_blocked_nearby = bool(self.blk_gdf.geometry.distance(pt_utm).min() <= 300.0)

        return {
            "flood_confidence": round(flood_conf, 3),
            "flood_dist_m": round(flood_dist_m, 1),
            "exposure_score": round(exposure_score, 4),
            "nearest_facility_km": nearest_fac_km,
            "road_blocked_nearby": road_blocked_nearby,
        }


def verify_report(
    flood_confidence: float,
    flood_dist_m: float,
    neighbor_count: int,
    text: str,
    people_count: int,
    lat: float,
    lon: float,
    cfg: Dict[str, Any],
) -> Tuple[float, str, List[str]]:
    """
    Compute explainable reliability score [0, 1] and verification status:
    verified / pending / unverified / rejected.
    """
    v_cfg = cfg["crowd_intelligence"]["verification"]
    reasons: List[str] = []

    # Check AOI bounds (reject clearly out-of-bounds spam)
    b = cfg["aoi"]["bbox"]
    in_aoi = (b["min_lat"] - 0.1 <= lat <= b["max_lat"] + 0.1) and (b["min_lon"] - 0.1 <= lon <= b["max_lon"] + 0.1)
    if not in_aoi:
        return 0.05, "rejected", ["Coordinates outside Belagavi study area AOI."]

    # 1. Satellite flood evidence (0.45)
    if flood_dist_m == 0.0 and flood_confidence >= 0.50:
        sat_score = 1.0
        reasons.append(f"Inside SAR flood mask (confidence {flood_confidence:.2f}).")
    elif flood_dist_m <= float(v_cfg["flood_proximity_m"]) and flood_confidence > 0.0:
        sat_score = 0.65
        reasons.append(f"Near SAR flood edge ({flood_dist_m:.0f}m away, confidence {flood_confidence:.2f}).")
    else:
        sat_score = 0.15
        reasons.append("Outside SAR flood mask (>500m from detected floodwater).")

    # 2. Neighbor corroboration (0.30)
    if neighbor_count >= 2:
        corr_score = 1.0
        reasons.append(f"Corroborated by {neighbor_count} nearby independent reports.")
    elif neighbor_count == 1:
        corr_score = 0.70
        reasons.append("Corroborated by 1 nearby report.")
    else:
        corr_score = 0.20
        reasons.append("No nearby corroborating reports yet.")

    # 3. Completeness & plausibility (0.25)
    has_text = len(text.strip()) >= 8
    has_people = 1 <= people_count <= 500
    comp_score = (0.6 if has_text else 0.2) + (0.4 if has_people else 0.0)
    if has_text:
        reasons.append("Descriptive text provided.")
    else:
        reasons.append("Minimal or missing description.")

    reliability = round(0.45 * sat_score + 0.30 * corr_score + 0.25 * comp_score, 3)

    if reliability >= float(v_cfg["min_verified_score"]):
        status = "verified"
    elif reliability >= float(v_cfg["min_pending_score"]):
        status = "pending"
    else:
        status = "unverified"

    return reliability, status, reasons


def compute_priority_score(
    category: str,
    total_people: int,
    report_count: int,
    reliability_score: float,
    flood_confidence: float,
    exposure_score: float,
    nearest_facility_km: float,
    road_blocked_nearby: bool,
    age_hours: float,
    cfg: Dict[str, Any],
) -> float:
    """Compute urgency/priority score in [0, 1] using configurable weights."""
    ci = cfg["crowd_intelligence"]
    w = ci["priority_weights"]
    sev_map = ci["category_severity"]

    cat_sev = float(sev_map.get(category, 0.5))
    # Saturate people_count at 30 + small boost for cluster corroboration count
    people_norm = min(1.0, (total_people / 30.0) + 0.08 * max(0, report_count - 1))
    vuln_norm = min(1.0, (nearest_facility_km / 10.0) * 0.6 + (0.4 if road_blocked_nearby else 0.0))
    age_norm = max(0.2, 1.0 - (age_hours / 72.0))

    score = (
        float(w["category_severity"]) * cat_sev
        + float(w["people_count"]) * people_norm
        + float(w["reliability"]) * reliability_score
        + float(w["flood_confidence"]) * flood_confidence
        + float(w["exposure_score"]) * exposure_score
        + float(w["vulnerability"]) * vuln_norm
        + float(w["age_recency"]) * age_norm
    )
    return round(min(1.0, max(0.0, score)), 4)


def ingest_report(
    db: Session,
    classifier: ReportClassifier,
    gis_ctx: GISContext,
    payload: Dict[str, Any],
    cfg: Optional[Dict[str, Any]] = None,
) -> Tuple[CitizenReport, ReportCluster, bool]:
    """
    Idempotent report ingestion:
    - Deduplicates on client_id UUID
    - Classifies text (Kannada + English)
    - Clusters nearby reports (raising priority when multiple reports arrive)
    - Runs verification & priority scoring
    Returns (report, cluster, was_duplicate_client_id)
    """
    cfg = cfg or load_config()
    existing = db.query(CitizenReport).filter(CitizenReport.client_id == payload["client_id"]).first()
    if existing:
        cluster = db.query(ReportCluster).filter(ReportCluster.id == existing.cluster_id).first()
        return existing, cluster, True

    text = payload.get("text", "") or ""
    reported_type = payload.get("type", "rescue")
    classified_type, cls_source = classifier.predict(text, reported_type)

    lat = float(payload["lat"])
    lon = float(payload["lon"])
    people_count = max(1, int(payload.get("people_count", 1)))
    offline_ts = payload["offline_created_at"]
    if isinstance(offline_ts, str):
        offline_ts = dt.datetime.fromisoformat(offline_ts.replace("Z", "+00:00")).replace(tzinfo=None)

    dedup_cfg = cfg["crowd_intelligence"]["dedup"]
    max_dist_m = float(dedup_cfg["spatial_radius_m"])
    max_hours = float(dedup_cfg["temporal_window_hours"])
    sim_thresh = float(dedup_cfg["text_similarity_threshold"])

    # Look for an existing cluster within spatial & temporal window
    candidates = db.query(ReportCluster).filter(ReportCluster.category == classified_type).all()
    matched_cluster: Optional[ReportCluster] = None
    for c in candidates:
        dist = haversine_m(lat, lon, c.lat, c.lon)
        hours = abs((offline_ts - c.created_at).total_seconds()) / 3600.0
        if dist <= max_dist_m and hours <= max_hours:
            # Check text similarity against first report in cluster (or accept same-spot same-category)
            first_rep = c.reports[0] if c.reports else None
            sim = text_similarity(text, first_rep.text) if first_rep else 1.0
            if sim >= sim_thresh or dist <= 50.0:
                matched_cluster = c
                break

    spatial_info = gis_ctx.query_point(lat, lon)

    # Count nearby independent reports (within corroboration_radius_m)
    corr_radius = float(cfg["crowd_intelligence"]["verification"]["corroboration_radius_m"])
    all_clusters = db.query(ReportCluster).all()
    neighbor_count = sum(
        c.report_count for c in all_clusters
        if haversine_m(lat, lon, c.lat, c.lon) <= corr_radius
    )

    if matched_cluster is None:
        rel_score, ver_status, reasons = verify_report(
            flood_confidence=spatial_info["flood_confidence"],
            flood_dist_m=spatial_info["flood_dist_m"],
            neighbor_count=neighbor_count,
            text=text,
            people_count=people_count,
            lat=lat,
            lon=lon,
            cfg=cfg,
        )
        prio = compute_priority_score(
            category=classified_type,
            total_people=people_count,
            report_count=1,
            reliability_score=rel_score,
            flood_confidence=spatial_info["flood_confidence"],
            exposure_score=spatial_info["exposure_score"],
            nearest_facility_km=spatial_info["nearest_facility_km"],
            road_blocked_nearby=spatial_info["road_blocked_nearby"],
            age_hours=0.0,
            cfg=cfg,
        )
        matched_cluster = ReportCluster(
            category=classified_type,
            lat=lat,
            lon=lon,
            report_count=1,
            total_people=people_count,
            reliability_score=rel_score,
            verification_status=ver_status,
            verification_reasons=json.dumps(reasons),
            flood_confidence=spatial_info["flood_confidence"],
            exposure_score=spatial_info["exposure_score"],
            nearest_facility_km=spatial_info["nearest_facility_km"],
            road_blocked_nearby=spatial_info["road_blocked_nearby"],
            priority_score=prio,
            is_synthetic=bool(payload.get("is_synthetic", False)),
            created_at=offline_ts,
        )
        db.add(matched_cluster)
        db.flush()
    else:
        matched_cluster.report_count += 1
        matched_cluster.total_people += people_count
        # Corroboration increases reliability & priority
        rel_score, ver_status, reasons = verify_report(
            flood_confidence=matched_cluster.flood_confidence,
            flood_dist_m=spatial_info["flood_dist_m"],
            neighbor_count=max(neighbor_count, matched_cluster.report_count - 1),
            text=text,
            people_count=matched_cluster.total_people,
            lat=matched_cluster.lat,
            lon=matched_cluster.lon,
            cfg=cfg,
        )
        matched_cluster.reliability_score = rel_score
        matched_cluster.verification_status = ver_status
        matched_cluster.verification_reasons = json.dumps(reasons)
        matched_cluster.priority_score = compute_priority_score(
            category=matched_cluster.category,
            total_people=matched_cluster.total_people,
            report_count=matched_cluster.report_count,
            reliability_score=rel_score,
            flood_confidence=matched_cluster.flood_confidence,
            exposure_score=matched_cluster.exposure_score,
            nearest_facility_km=matched_cluster.nearest_facility_km,
            road_blocked_nearby=matched_cluster.road_blocked_nearby,
            age_hours=0.0,
            cfg=cfg,
        )

    report = CitizenReport(
        client_id=payload["client_id"],
        cluster_id=matched_cluster.id,
        reported_type=reported_type,
        classified_type=classified_type,
        classification_source=cls_source,
        lat=lat,
        lon=lon,
        text=text,
        people_count=people_count,
        contact=payload.get("contact"),
        offline_created_at=offline_ts,
        is_synthetic=bool(payload.get("is_synthetic", False)),
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    db.refresh(matched_cluster)
    return report, matched_cluster, False
