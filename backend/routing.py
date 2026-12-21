"""
Lightweight Accessible Road Routing
Finds a route from (lat, lon) to the nearest accessible shelter/hospital
while avoiding road segments marked as blocked in data/processed/blocked_roads.geojson.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import geopandas as gpd
import networkx as nx
from shapely.geometry import LineString, Point

from backend.intelligence import haversine_m
from gis.config import get_data_dirs


class AccessibleRouter:
    """Lazy-loaded road graph excluding flooded/blocked segments."""

    def __init__(self) -> None:
        self.proc_dir = get_data_dirs()["processed"]
        self.raw_dir = get_data_dirs()["raw"]
        self.graph: Optional[nx.Graph] = None
        self.nodes_coords: List[Tuple[float, float]] = []

    def build_if_needed(self) -> None:
        if self.graph is not None:
            return
        roads_path = self.raw_dir / "osm_roads.geojson"
        if not roads_path.exists():
            self.graph = nx.Graph()
            return

        roads = gpd.read_file(roads_path)
        blocked_ids = set()
        blk_path = self.proc_dir / "blocked_roads.geojson"
        if blk_path.exists():
            try:
                blk = gpd.read_file(blk_path)
                if "osmid" in blk.columns:
                    blocked_ids = set(blk["osmid"].astype(str).tolist())
            except Exception:
                pass

        G = nx.Graph()
        for _, row in roads.iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                continue
            osmid = str(row.get("osmid", ""))
            if osmid in blocked_ids:
                continue  # Exclude blocked road segments
            coords = list(geom.coords)
            if len(coords) < 2:
                continue
            u = (round(coords[0][1], 5), round(coords[0][0], 5))
            v = (round(coords[-1][1], 5), round(coords[-1][0], 5))
            length_m = float(row.get("length", 0.0) or haversine_m(u[0], u[1], v[0], v[1]))
            G.add_edge(u, v, weight=length_m)

        self.graph = G
        self.nodes_coords = list(G.nodes())

    def _nearest_node(self, lat: float, lon: float) -> Optional[Tuple[float, float]]:
        if not self.nodes_coords:
            return None
        return min(self.nodes_coords, key=lambda n: (n[0] - lat) ** 2 + (n[1] - lon) ** 2)

    def find_route(self, start_lat: float, start_lon: float, end_lat: float, end_lon: float) -> Dict[str, Any]:
        self.build_if_needed()
        if self.graph is None or self.graph.number_of_nodes() == 0:
            return {
                "type": "straight_fallback",
                "coordinates": [[start_lon, start_lat], [end_lon, end_lat]],
                "distance_km": round(haversine_m(start_lat, start_lon, end_lat, end_lon) / 1000.0, 2),
            }

        u = self._nearest_node(start_lat, start_lon)
        v = self._nearest_node(end_lat, end_lon)
        if u is None or v is None:
            return {
                "type": "straight_fallback",
                "coordinates": [[start_lon, start_lat], [end_lon, end_lat]],
                "distance_km": round(haversine_m(start_lat, start_lon, end_lat, end_lon) / 1000.0, 2),
            }

        try:
            path = nx.shortest_path(self.graph, source=u, target=v, weight="weight")
            dist_m = nx.path_weight(self.graph, path, weight="weight")
            coords = [[lon, lat] for lat, lon in path]
            return {
                "type": "accessible_road_route",
                "coordinates": coords,
                "distance_km": round(dist_m / 1000.0, 2),
            }
        except nx.NetworkXNoPath:
            return {
                "type": "no_accessible_road_path",
                "coordinates": [[start_lon, start_lat], [end_lon, end_lat]],
                "distance_km": round(haversine_m(start_lat, start_lon, end_lat, end_lon) / 1000.0, 2),
            }
