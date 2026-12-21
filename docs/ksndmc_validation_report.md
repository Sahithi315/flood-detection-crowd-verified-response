# KSNDMC Flood Extent & Exposure Validation Report

> **WARNING: PLACEHOLDER TEST DATA USED** — Replace `data/validation/placeholder_ksndmc_2019.csv` with real KSNDMC records for empirical validation.


- **Validation File**: `placeholder_ksndmc_2019.csv`
- **Villages Evaluated**: 10
- **Village-level IoU**: `0.143`
- **Precision**: `1.000` | **Recall**: `0.143` | **F1**: `0.250`
- **Confusion Matrix**: TP=1, FP=0, FN=6, TN=3
- **Spearman Rank Correlation (Exposure Score vs. Reported Affected Pop)**: `-0.1038`

## Mismatch Table (False Positives & False Negatives)

| village_name | taluk | ksndmc_flooded | sar_flooded | sar_confidence | model_exposure_score |
| --- | --- | --- | --- | --- | --- |
| Kallol | Chikodi | 1 | 0 | 0.0 | 0.0 |
| Yadur | Chikodi | 1 | 0 | 0.0 | 0.0 |
| Ankali | Chikodi | 1 | 0 | 0.0 | 0.0 |
| Kudachi | Raibag | 1 | 0 | 0.0 | 0.0 |
| Ugar_Khurd | Athani | 1 | 0 | 0.0 | 0.0 |
| Satti | Athani | 1 | 0 | 0.0 | 0.073 |

