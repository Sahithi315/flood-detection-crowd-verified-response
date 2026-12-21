"""
Phase 2: KSNDMC Validation Module
Compares satellite-derived flood extent and exposure scores against a user-supplied
KSNDMC CSV or GeoJSON in data/validation/. Computes village-level IoU, precision, recall,
F1, Spearman rank correlation, and outputs a mismatch table + Markdown report.
"""

import argparse
from pathlib import Path
from typing import Any, Dict

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from shapely.geometry import Point

from gis.config import get_data_dirs, load_config


def run_validation(val_file: Path | None = None, buffer_m: float = 1500.0) -> Dict[str, Any]:
    cfg = load_config()
    dirs = get_data_dirs()
    val_dir = dirs["validation"]
    proc_dir = dirs["processed"]
    docs_dir = dirs["docs"]

    if val_file is None:
        # Prefer any non-placeholder CSV/GeoJSON in data/validation/
        candidates = [
            p for p in val_dir.glob("*")
            if p.suffix.lower() in (".csv", ".geojson") and "placeholder" not in p.name.lower()
        ]
        val_file = candidates[0] if candidates else (val_dir / "placeholder_ksndmc_2019.csv")

    is_placeholder = "placeholder" in val_file.name.lower()
    if not val_file.exists():
        raise FileNotFoundError(f"Validation file not found: {val_file}")

    if val_file.suffix.lower() == ".geojson":
        val_gdf = gpd.read_file(val_file).to_crs(cfg["crs"]["metric"])
    else:
        df = pd.read_csv(val_file)
        geom = [Point(xy) for xy in zip(df["lon"], df["lat"])]
        val_gdf = gpd.GeoDataFrame(df, geometry=geom, crs="EPSG:4326").to_crs(cfg["crs"]["metric"])
        val_gdf["geometry"] = val_gdf.geometry.buffer(buffer_m)

    flood_path = proc_dir / "flood_extent.geojson"
    exp_path = proc_dir / "exposure_grid.geojson"
    if not flood_path.exists():
        raise FileNotFoundError("flood_extent.geojson not found. Run flood detection first.")

    flood_utm = gpd.read_file(flood_path).to_crs(cfg["crs"]["metric"])
    exp_utm = gpd.read_file(exp_path).to_crs(cfg["crs"]["metric"]) if exp_path.exists() else gpd.GeoDataFrame()

    # Check intersection with SAR flood mask
    sar_flooded = []
    sar_conf = []
    exp_scores = []
    for _, row in val_gdf.iterrows():
        hits = flood_utm[flood_utm.intersects(row.geometry)]
        is_hit = int(len(hits) > 0)
        sar_flooded.append(is_hit)
        sar_conf.append(round(float(hits["confidence_mean"].mean()), 3) if is_hit else 0.0)

        if not exp_utm.empty:
            ehits = exp_utm[exp_utm.intersects(row.geometry)]
            exp_scores.append(round(float(ehits["exposure_score"].max()), 4) if len(ehits) > 0 else 0.0)
        else:
            exp_scores.append(0.0)

    val_gdf["sar_flooded"] = sar_flooded
    val_gdf["sar_confidence"] = sar_conf
    val_gdf["model_exposure_score"] = exp_scores

    y_true = val_gdf["ksndmc_flooded"].astype(int).values
    y_pred = val_gdf["sar_flooded"].astype(int).values

    tp = int(np.sum((y_true == 1) & (y_pred == 1)))
    fp = int(np.sum((y_true == 0) & (y_pred == 1)))
    fn = int(np.sum((y_true == 1) & (y_pred == 0)))
    tn = int(np.sum((y_true == 0) & (y_pred == 0)))

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    iou = tp / (tp + fp + fn) if (tp + fp + fn) > 0 else 0.0

    corr_val = None
    if "reported_affected_pop" in val_gdf.columns and val_gdf["reported_affected_pop"].nunique() > 1:
        rho, _ = spearmanr(val_gdf["model_exposure_score"], val_gdf["reported_affected_pop"])
        corr_val = round(float(rho), 4) if np.isfinite(rho) else None

    mismatches = val_gdf[val_gdf["ksndmc_flooded"].astype(int) != val_gdf["sar_flooded"].astype(int)].copy()

    banner = (
        "> **WARNING: PLACEHOLDER TEST DATA USED** — Replace `data/validation/placeholder_ksndmc_2019.csv` "
        "with real KSNDMC records for empirical validation.\n\n"
        if is_placeholder
        else ""
    )

    md_lines = [
        "# KSNDMC Flood Extent & Exposure Validation Report\n",
        banner,
        f"- **Validation File**: `{val_file.name}`",
        f"- **Villages Evaluated**: {len(val_gdf)}",
        f"- **Village-level IoU**: `{iou:.3f}`",
        f"- **Precision**: `{precision:.3f}` | **Recall**: `{recall:.3f}` | **F1**: `{f1:.3f}`",
        f"- **Confusion Matrix**: TP={tp}, FP={fp}, FN={fn}, TN={tn}",
        f"- **Spearman Rank Correlation (Exposure Score vs. Reported Affected Pop)**: `{corr_val}`\n",
        "## Mismatch Table (False Positives & False Negatives)\n",
    ]
    if mismatches.empty:
        md_lines.append("No village-level classification mismatches found.\n")
    else:
        cols = [c for c in ["village_name", "taluk", "ksndmc_flooded", "sar_flooded", "sar_confidence", "model_exposure_score"] if c in mismatches.columns]
        md_lines.append("| " + " | ".join(cols) + " |")
        md_lines.append("| " + " | ".join(["---"] * len(cols)) + " |")
        for _, r in mismatches[cols].iterrows():
            md_lines.append("| " + " | ".join(str(r[c]) for c in cols) + " |")
        md_lines.append("\n")

    report_path = docs_dir / "ksndmc_validation_report.md"
    report_path.write_text("\n".join(md_lines), encoding="utf-8")
    print(f"[VALIDATE] IoU={iou:.3f}, Precision={precision:.3f}, Recall={recall:.3f}, Spearman={corr_val} -> {report_path}")

    return {
        "is_placeholder": is_placeholder,
        "villages": int(len(val_gdf)),
        "iou": round(iou, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "spearman_rho": corr_val,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate SAR flood & exposure against KSNDMC records.")
    parser.add_argument("--file", type=Path, default=None, help="Path to KSNDMC CSV or GeoJSON.")
    args = parser.parse_args()
    run_validation(args.file)
