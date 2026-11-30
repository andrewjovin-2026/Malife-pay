import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class IntentPrediction:
    intent: str
    confidence: float
    scores: Dict[str, float]


def _tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9*]+", (text or "").lower())


class IntentClassifier:
    """Lightweight Naive Bayes intent classifier trained on MalifePay interaction datasets."""

    def __init__(self, smoothing: float = 0.5) -> None:
        self.smoothing = smoothing
        self.label_counts: Counter[str] = Counter()
        self.token_counts: Dict[str, Counter[str]] = defaultdict(Counter)
        self.label_total_tokens: Counter[str] = Counter()
        self.vocab: set[str] = set()
        self.is_trained: bool = False

    def fit(self, examples: List[Tuple[str, str]]) -> "IntentClassifier":
        self.label_counts.clear()
        self.token_counts.clear()
        self.label_total_tokens.clear()
        self.vocab.clear()

        for text, label in examples:
            clean_label = (label or "unknown").strip()
            tokens = _tokenize(text)
            if not tokens:
                continue
            self.label_counts[clean_label] += 1
            for tok in tokens:
                self.vocab.add(tok)
                self.token_counts[clean_label][tok] += 1
                self.label_total_tokens[clean_label] += 1

        self.is_trained = len(self.label_counts) > 0 and len(self.vocab) > 0
        return self

    def predict(self, text: str) -> IntentPrediction:
        if not self.is_trained:
            return IntentPrediction(intent="unknown", confidence=0.0, scores={})

        tokens = _tokenize(text)
        total_docs = sum(self.label_counts.values())
        vocab_size = max(1, len(self.vocab))

        log_scores: Dict[str, float] = {}
        for label, count in self.label_counts.items():
            prior = math.log(count / total_docs)
            denom = self.label_total_tokens[label] + self.smoothing * vocab_size
            ll = 0.0
            for tok in tokens:
                tok_freq = self.token_counts[label][tok]
                prob = (tok_freq + self.smoothing) / denom
                ll += math.log(prob)
            log_scores[label] = prior + ll

        max_log = max(log_scores.values())
        exp_scores = {k: math.exp(v - max_log) for k, v in log_scores.items()}
        norm_sum = sum(exp_scores.values()) or 1.0
        probs = {k: round(v / norm_sum, 4) for k, v in exp_scores.items()}

        best_intent = max(probs.items(), key=lambda item: item[1])[0]
        return IntentPrediction(
            intent=best_intent,
            confidence=probs[best_intent],
            scores=probs,
        )

    def save(self, model_path: str) -> None:
        path = Path(model_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "smoothing": self.smoothing,
            "label_counts": dict(self.label_counts),
            "token_counts": {k: dict(v) for k, v in self.token_counts.items()},
            "label_total_tokens": dict(self.label_total_tokens),
            "vocab": sorted(self.vocab),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, model_path: str) -> "IntentClassifier":
        data = json.loads(Path(model_path).read_text(encoding="utf-8"))
        clf = cls(smoothing=float(data.get("smoothing", 0.5)))
        clf.label_counts = Counter(data.get("label_counts", {}))
        clf.token_counts = defaultdict(
            Counter,
            {k: Counter(v) for k, v in data.get("token_counts", {}).items()},
        )
        clf.label_total_tokens = Counter(data.get("label_total_tokens", {}))
        clf.vocab = set(data.get("vocab", []))
        clf.is_trained = len(clf.label_counts) > 0 and len(clf.vocab) > 0
        return clf
