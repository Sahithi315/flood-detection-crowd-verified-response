"""
Administrative boundary utilities for Chikodi, Athani, and Raibag taluks (Belagavi, Karnataka).
Uses GADM v4.1 Level 3 (IND_3) taluk polygons and assigns hoblis via nearest-HQ
Voronoi approximation within each taluk until official KGIS hobli polygons are supplied.
"""

import io
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from shapely.geometry import Point

GADM_IND3_URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_IND_3.json.zip"

TARGET_TALUKS_GADM = {
    "Chikodi": "Chikodi",
    "Athni": "Athani",
    "Raybag": "Raibag",
}

# Official Belagavi district hoblis in Chikodi, Athani, and Raibag with HQ (lat, lon)
HOBLI_HQS: Dict[str, List[Tuple[str, float, float]]] = {
    "Chikodi": [
        ("Chikodi", 16.430, 74.585),
        ("Nipani", 16.397, 74.381),
        ("Sadalga", 16.556, 74.539),
        ("Nagarmanoli", 16.495, 74.715),
    ],
    "Athani": [
        ("Athani", 16.729, 75.066),
        ("Kagwad", 16.693, 74.725),
        ("Anantpur", 16.827, 74.888),
        ("Telsang", 16.742, 75.280),
    ],
    "Raibag": [
        ("Raibag", 16.490, 74.775),
        ("Kudachi", 16.630, 74.855),
    ],
}


def fetch_gadm_taluks(out_path: Path) -> gpd.GeoDataFrame:
    """Download GADM v4.1 IND_3 and extract Chikodi, Athani, and Raibag taluks."""
    resp = requests.get(GADM_IND3_URL, timeout=90)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        json_name = zf.namelist()[0]
        with zf.open(json_name) as f:
            gdf = gpd.read_file(f)

    sel = gdf[
        (gdf["NAME_1"] == "Karnataka")
        & (gdf["NAME_2"] == "Belgaum")
        & (gdf["NAME_3"].isin(list(TARGET_TALUKS_GADM.keys())))
    ].copy()
    if len(sel) != 3:
        raise RuntimeError(f"Expected 3 taluks from GADM v4.1, got {len(sel)}")

    sel["taluk"] = sel["NAME_3"].map(TARGET_TALUKS_GADM)
    sel["source"] = "GADM v4.1 (IND_3)"
    sel = sel[["taluk", "NAME_1", "NAME_2", "NAME_3", "GID_3", "source", "geometry"]]
    sel = sel.set_crs("EPSG:4326", allow_override=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sel.to_file(out_path, driver="GeoJSON")
    return sel


def load_taluk_boundaries(raw_dir: Path) -> gpd.GeoDataFrame:
    """Load the 3 Karnataka taluk polygons, fetching from GADM v4.1 if missing/incomplete."""
    taluk_path = raw_dir / "taluks.geojson"
    if taluk_path.exists():
        gdf = gpd.read_file(taluk_path)
        if "taluk" in gdf.columns and len(gdf) == 3:
            return gdf.set_crs("EPSG:4326", allow_override=True)
    return fetch_gadm_taluks(taluk_path)


def _nearest_hobli(taluk: str, x_utm: float, y_utm: float, hq_utm: Dict[str, List[Tuple[str, float, float]]]) -> str:
    candidates = hq_utm.get(taluk)
    if not candidates:
        return "Unknown"
    best_name = candidates[0][0]
    best_d2 = float("inf")
    for name, hx, hy in candidates:
        d2 = (x_utm - hx) ** 2 + (y_utm - hy) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_name = name
    return best_name


def assign_taluk_and_hobli(
    gdf: gpd.GeoDataFrame,
    taluks_gdf: gpd.GeoDataFrame,
    metric_crs: str = "EPSG:32643",
    clip_geometries: bool = False,
) -> gpd.GeoDataFrame:
    """
    Filter features to the 3 Karnataka taluks and attach `taluk` and `hobli` columns.
    If `clip_geometries=True`, polygons/lines are geometrically clipped to each taluk.
    Otherwise, features whose centroid (or geometry) falls inside a taluk are retained.
    """
    if gdf.empty:
        out = gdf.copy()
        out["taluk"] = pd.Series(dtype="object")
        out["hobli"] = pd.Series(dtype="object")
        return out

    orig_crs = gdf.crs or "EPSG:4326"
    work = gdf.to_crs(metric_crs).copy()
    taluks_utm = taluks_gdf[["taluk", "geometry"]].to_crs(metric_crs)

    if clip_geometries:
        work = gpd.overlay(work, taluks_utm, how="intersection", keep_geom_type=False)
        work = work[~work.geometry.is_empty].copy()
    else:
        # Spatial join by centroid for polygons/lines, or direct point-in-polygon
        pts = work[["geometry"]].copy()
        pts["geometry"] = pts.geometry.centroid
        joined = gpd.sjoin(pts, taluks_utm, how="inner", predicate="within")
        # Deduplicate if a centroid sits on a boundary
        joined = joined[~joined.index.duplicated(keep="first")]
        work = work.loc[joined.index].copy()
        work["taluk"] = joined["taluk"].values

    if work.empty:
        work["taluk"] = pd.Series(dtype="object")
        work["hobli"] = pd.Series(dtype="object")
        return work.to_crs(orig_crs)

    # Pre-project hobli HQs to metric_crs
    hq_rows = []
    for t_name, hlist in HOBLI_HQS.items():
        for h_name, lat, lon in hlist:
            hq_rows.append({"taluk": t_name, "hobli": h_name, "geometry": Point(lon, lat)})
    hq_gdf = gpd.GeoDataFrame(hq_rows, crs="EPSG:4326").to_crs(metric_crs)
    hq_utm: Dict[str, List[Tuple[str, float, float]]] = {}
    for _, r in hq_gdf.iterrows():
        hq_utm.setdefault(r["taluk"], []).append((r["hobli"], r.geometry.x, r.geometry.y))

    centroids = work.geometry.centroid
    work["hobli"] = [
        _nearest_hobli(t, c.x, c.y, hq_utm)
        for t, c in zip(work["taluk"], centroids)
    ]

    return work.to_crs(orig_crs)
