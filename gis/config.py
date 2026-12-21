"""Configuration loader for GIS and Backend modules."""

from pathlib import Path
from typing import Any, Dict
import os
import yaml
from dotenv import load_dotenv
from shapely.geometry import box

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


def load_config(config_path: Path | None = None) -> Dict[str, Any]:
    """Load YAML configuration from project root."""
    path = config_path or (ROOT_DIR / "config.yaml")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def get_aoi_polygon(cfg: Dict[str, Any], use_corridor: bool = False):
    """Return Shapely Polygon for the configured AOI bounding box."""
    key = "corridor_bbox" if use_corridor else "bbox"
    b = cfg["aoi"][key]
    return box(b["min_lon"], b["min_lat"], b["max_lon"], b["max_lat"])


def get_data_dirs() -> Dict[str, Path]:
    """Return standard data directories, ensuring they exist."""
    dirs = {
        "raw": ROOT_DIR / "data" / "raw",
        "processed": ROOT_DIR / "data" / "processed",
        "validation": ROOT_DIR / "data" / "validation",
        "docs": ROOT_DIR / "docs",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def get_gee_project() -> str | None:
    """Return GEE Cloud Project ID from environment if set."""
    val = os.getenv("GEE_PROJECT_ID", "").strip()
    if not val or val == "your-gcp-project-id":
        return None
    return val
