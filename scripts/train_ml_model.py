import argparse
import json
from pathlib import Path

import sys
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from typing import Any, Dict, List, Tuple

from src.ml.intent_model import IntentClassifier


def _load_examples(path: Path) -> List[Tuple[str, str]]:
    if not path.exists():
        return []
    examples: List[Tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row: Dict[str, Any] = json.loads(line)
        text = (row.get("text") or "").strip()
        label = (row.get("intent") or "").strip()
        if text and label:
            examples.append((text, label))
    return examples


def main() -> int:
    parser = argparse.ArgumentParser(description="Train and evaluate MalifePay ML intent classifier.")
    parser.add_argument("--train-file", default="data/train.jsonl")
    parser.add_argument("--val-file", default="data/val.jsonl")
    parser.add_argument("--model-out", default="models/intent_model_v1.json")
    args = parser.parse_args()

    train_examples = _load_examples(Path(args.train_file))
    val_examples = _load_examples(Path(args.val_file))

    if not train_examples:
        print(f"No training examples found in {args.train_file}. Run CLI/tests and prepare_ml_data.py first.")
        return 1

    clf = IntentClassifier().fit(train_examples)
    clf.save(args.model_out)

    correct = 0
    for text, expected in val_examples:
        pred = clf.predict(text)
        if pred.intent == expected:
            correct += 1

    val_acc = (correct / len(val_examples)) if val_examples else 1.0
    print(
        f"Trained ML intent model on {len(train_examples)} examples -> {args.model_out} | "
        f"val_accuracy={val_acc:.2f} ({correct}/{len(val_examples)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
