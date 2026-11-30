import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple


def load_clean_records(interactions_path: Path) -> List[Dict[str, Any]]:
    if not interactions_path.exists():
        return []

    seen_texts = set()
    cleaned_rows: List[Dict[str, Any]] = []

    for line in interactions_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        status = row.get("outcome_status")
        norm_text = (row.get("normalized_text") or "").strip()
        if not norm_text or status in {"error", None}:
            continue
        if norm_text in seen_texts:
            continue
        seen_texts.add(norm_text)

        cleaned_rows.append(
            {
                "text": norm_text,
                "intent": row.get("extracted_intent") or "unknown",
                "outcome_status": status,
                "recipient_type": row.get("extracted_recipient_type") or "none",
                "amount": row.get("extracted_amount"),
                "currency": row.get("currency") or "TZS",
            }
        )

    return cleaned_rows


def split_dataset(rows: List[Dict[str, Any]], val_ratio: float = 0.2) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if len(rows) <= 1:
        return rows, []
    val_count = max(1, int(round(len(rows) * val_ratio)))
    if val_count >= len(rows):
        val_count = 1
    return rows[:-val_count], rows[-val_count:]


def write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare clean ML training and validation datasets from MalifePay interactions.")
    parser.add_argument("--input", default="data/interactions.jsonl")
    parser.add_argument("--train-out", default="data/train.jsonl")
    parser.add_argument("--val-out", default="data/val.jsonl")
    parser.add_argument("--val-ratio", type=float, default=0.2)
    args = parser.parse_args()

    rows = load_clean_records(Path(args.input))
    train_rows, val_rows = split_dataset(rows, val_ratio=args.val_ratio)
    write_jsonl(Path(args.train_out), train_rows)
    write_jsonl(Path(args.val_out), val_rows)

    print(
        f"Prepared ML dataset: total_pure={len(rows)}, train={len(train_rows)}, val={len(val_rows)} "
        f"-> ({args.train_out}, {args.val_out})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
