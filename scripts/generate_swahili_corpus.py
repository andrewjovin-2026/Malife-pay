import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ml.swahili_generator import SwahiliKiuniSynthesizer


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate 30,000+ Swahili & kiuni payment examples, analyze them, and feed ML pipeline."
    )
    parser.add_argument("--count", type=int, default=32000)
    parser.add_argument("--invent-kiuni", type=int, default=15)
    parser.add_argument("--interactions-file", default="data/interactions.jsonl")
    parser.add_argument("--skip-retrain", action="store_true")
    args = parser.parse_args()

    synth = SwahiliKiuniSynthesizer()
    records, report = synth.generate_records(
        total_count=args.count,
        invent_new_kiuni_count=args.invent_kiuni,
    )

    out_path = Path(args.interactions_file)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as fh:
        for row in records:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print("Self-Analysis & Kiuni Expansion Report:")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if not args.skip_retrain:
        py = sys.executable
        for cmd in [
            [py, "scripts/prepare_ml_data.py"],
            [py, "scripts/train_ml_model.py"],
        ]:
            print("->", " ".join(cmd))
            rc = subprocess.run(cmd, cwd=str(ROOT)).returncode
            if rc != 0:
                return rc

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
