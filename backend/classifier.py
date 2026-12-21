"""
Multilingual (Kannada + English) Report Classifier
1. Primary: Transparent rule/keyword classifier covering rescue, medical, food_water, shelter, road_block.
2. Fallback: TF-IDF (char_wb n-grams, script-agnostic) + Logistic Regression trained on synthetic reports.
"""

from typing import Dict, List, Optional, Tuple
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report

CATEGORIES = ["rescue", "medical", "food_water", "shelter", "road_block"]

KEYWORD_RULES: Dict[str, List[str]] = {
    "rescue": [
        "rescue", "trapped", "stranded", "boat", "drown", "drowning", "stuck", "roof", "evacuate", "save",
        "ರಕ್ಷಣೆ", "ಸಿಲುಕಿ", "ದೋಣಿ", "ಮುಳುಗ", "ಕಾಪಾಡಿ", "ಪ್ರವಾಹ", "ಮೇಲ್ಛಾವಣಿ",
    ],
    "medical": [
        "medical", "hospital", "ambulance", "injured", "injury", "fever", "pregnant", "medicine", "doctor", "sick", "bleeding",
        "ವೈದ್ಯಕೀಯ", "ಆಸ್ಪತ್ರೆ", "ಆಂಬ್ಯುಲೆನ್ಸ್", "ಗಾಯ", "ಔಷಧಿ", "ಜ್ವರ", "ವೈದ್ಯ", "ಗರ್ಭಿಣಿ",
    ],
    "food_water": [
        "food", "water", "hungry", "thirsty", "ration", "milk", "drinking", "starving", "packets",
        "ಆಹಾರ", "ನೀರು", "ಕುಡಿಯುವ", "ಹಸಿವು", "ರೇಷನ್", "ಹಾಲು", "ಊಟ",
    ],
    "shelter": [
        "shelter", "camp", "school", "relief", "displaced", "tent", "stay", "homeless",
        "ಆಶ್ರಯ", "ಶಿಬಿರ", "ಶಾಲೆ", "ಪರಿಹಾರ", "ಮನೆ ಇಲ್ಲ", "ತಂಗಲು",
    ],
    "road_block": [
        "road", "bridge", "blocked", "submerged", "collapsed", "cutoff", "cut off", "highway", "washed",
        "ರಸ್ತೆ", "ಸೇತುವೆ", "ಬಂದ್", "ಮುಚ್ಚಿದೆ", "ಕಡಿತ", "ಹಾಳಾಗಿದೆ",
    ],
}


class ReportClassifier:
    """Hybrid rule-based + TF-IDF LogisticRegression classifier for Kannada & English reports."""

    def __init__(self) -> None:
        self.vectorizer: Optional[TfidfVectorizer] = None
        self.model: Optional[LogisticRegression] = None

    def rule_classify(self, text: str) -> Tuple[Optional[str], int]:
        """Return (category, hit_count) using transparent keyword matching."""
        if not text or not text.strip():
            return None, 0
        low = text.lower()
        scores: Dict[str, int] = {}
        for cat, kws in KEYWORD_RULES.items():
            hits = sum(1 for kw in kws if kw in low)
            if hits > 0:
                scores[cat] = hits
        if not scores:
            return None, 0
        best_cat = max(scores, key=lambda k: scores[k])
        return best_cat, scores[best_cat]

    def fit_fallback(self, texts: List[str], labels: List[str]) -> Dict[str, object]:
        """Train TF-IDF char n-gram LogisticRegression fallback and return classification report."""
        self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=1)
        X = self.vectorizer.fit_transform(texts)
        self.model = LogisticRegression(max_iter=500, class_weight="balanced")
        self.model.fit(X, labels)
        preds = self.model.predict(X)
        return classification_report(labels, preds, output_dict=True, zero_division=0)

    def predict(self, text: str, reported_type: str = "rescue") -> Tuple[str, str]:
        """
        Classify report text into one of CATEGORIES.
        Returns (classified_type, source) where source is 'rule', 'ml_fallback', or 'user_selected'.
        """
        rule_cat, hits = self.rule_classify(text)
        if rule_cat is not None and hits >= 1:
            return rule_cat, "rule"

        if self.vectorizer is not None and self.model is not None and text.strip():
            X = self.vectorizer.transform([text])
            probs = self.model.predict_proba(X)[0]
            best_idx = int(np.argmax(probs))
            if probs[best_idx] >= 0.40:
                return str(self.model.classes_[best_idx]), "ml_fallback"

        if reported_type in CATEGORIES:
            return reported_type, "user_selected"
        return "rescue", "user_selected"
