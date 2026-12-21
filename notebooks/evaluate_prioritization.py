"""
Phase 4: Prioritization Evaluation & Factor Ablation
Compares:
  1. Satellite-only prioritization (flood_confidence + exposure_score)
  2. Crowd-only prioritization (category_severity + people_count + report_count)
  3. Fused prioritization (full multi-factor model)
Plus ablation of individual factors, outputting tables & figures to /docs.
Note: Evaluated on SYNTHETIC crowd reports (demonstrates pipeline, not real-world accuracy).
"""

import json
from pathlib import Path
from typing import Dict, List

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from backend.classifier import ReportClassifier
from backend.intelligence import GISContext, compute_priority_score, verify_report
from backend.seed_synthetic import generate_synthetic_dataset
from gis.config import get_data_dirs, load_config


def precision_at_k(y_true_sorted: List[int], k: int) -> float:
    if k <= 0 or not y_true_sorted:
        return 0.0
    return float(sum(y_true_sorted[:k])) / float(min(k, len(y_true_sorted)))


def ndcg_at_k(y_true_sorted: List[int], k: int) -> float:
    k = min(k, len(y_true_sorted))
    if k == 0:
        return 0.0
    dcg = sum((y_true_sorted[i]) / np.log2(i + 2) for i in range(k))
    ideal = sorted(y_true_sorted, reverse=True)
    idcg = sum((ideal[i]) / np.log2(i + 2) for i in range(k))
    return float(dcg / idcg) if idcg > 0 else 0.0


def run_evaluation() -> Dict[str, object]:
    cfg = load_config()
    docs_dir = get_data_dirs()["docs"]
    records = generate_synthetic_dataset(80)
    clf = ReportClassifier()
    gis_ctx = GISContext()

    rows = []
    for i, rec in enumerate(records):
        cat, _ = clf.predict(rec["text"], rec["type"])
        sp = gis_ctx.query_point(rec["lat"], rec["lon"])
        # Approximate neighbor count from nearby synthetic records
        neighbors = sum(
            1 for j, other in enumerate(records)
            if i != j and abs(rec["lat"] - other["lat"]) < 0.0045 and abs(rec["lon"] - other["lon"]) < 0.0045
        )
        rel, status, _ = verify_report(
            sp["flood_confidence"], sp["flood_dist_m"], neighbors,
            rec["text"], rec["people_count"], rec["lat"], rec["lon"], cfg
        )
        gt = int(rec["ground_truth_urgent"])
        sev = float(cfg["crowd_intelligence"]["category_severity"].get(cat, 0.5))
        ppl = min(1.0, rec["people_count"] / 30.0)

        sat_only = 0.5 * sp["flood_confidence"] + 0.5 * sp["exposure_score"]
        crowd_only = 0.65 * sev + 0.35 * ppl
        fused = compute_priority_score(
            cat, rec["people_count"], 1 + min(neighbors, 3), rel,
            sp["flood_confidence"], sp["exposure_score"],
            sp["nearest_facility_km"], sp["road_blocked_nearby"], 2.0, cfg
        )
        no_rel = compute_priority_score(
            cat, rec["people_count"], 1, 0.5,
            sp["flood_confidence"], sp["exposure_score"],
            sp["nearest_facility_km"], sp["road_blocked_nearby"], 2.0, cfg
        )
        no_vuln = compute_priority_score(
            cat, rec["people_count"], 1 + min(neighbors, 3), rel,
            sp["flood_confidence"], sp["exposure_score"],
            0.0, False, 2.0, cfg
        )

        rows.append({
            "gt_urgent": gt,
            "sat_only": sat_only,
            "crowd_only": crowd_only,
            "fused": fused,
            "ablation_no_reliability": no_rel,
            "ablation_no_vulnerability": no_vuln,
        })

    df = pd.DataFrame(rows)
    strategies = [
        ("Satellite-only", "sat_only"),
        ("Crowd-only", "crowd_only"),
        ("Fused (Full)", "fused"),
        ("Ablation: No Reliability", "ablation_no_reliability"),
        ("Ablation: No Vulnerability", "ablation_no_vulnerability"),
    ]

    summary_rows = []
    for name, col in strategies:
        ordered = df.sort_values(col, ascending=False)["gt_urgent"].tolist()
        summary_rows.append({
            "strategy": name,
            "P@5": round(precision_at_k(ordered, 5), 3),
            "P@10": round(precision_at_k(ordered, 10), 3),
            "P@20": round(precision_at_k(ordered, 20), 3),
            "NDCG@10": round(ndcg_at_k(ordered, 10), 3),
        })

    res_df = pd.DataFrame(summary_rows)
    res_df.to_csv(docs_dir / "evaluation_comparison.csv", index=False)

    # Bar chart
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=150)
    core = res_df.iloc[:3]
    x = np.arange(len(core))
    w = 0.25
    ax.bar(x - w, core["P@10"], width=w, label="Precision@10", color="#0f4c81")
    ax.bar(x, core["P@20"], width=w, label="Precision@20", color="#0284c7")
    ax.bar(x + w, core["NDCG@10"], width=w, label="NDCG@10", color="#16a34a")
    ax.set_xticks(x)
    ax.set_xticklabels(core["strategy"])
    ax.set_ylim(0, 1.05)
    ax.set_title("Prioritization Benchmark (Synthetic 2019 Reports)")
    ax.legend()
    plt.tight_layout()
    plt.savefig(docs_dir / "evaluation_chart.png", dpi=150)
    plt.close(fig)

    print("[EVAL] Results:\n" + res_df.to_string(index=False))
    return {"table": summary_rows}


if __name__ == "__main__":
    run_evaluation()
