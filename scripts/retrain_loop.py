import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: list[str]) -> int:
    print("->", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(ROOT))
    return proc.returncode


def main() -> int:
    py = sys.executable
    steps = [
        [py, "scripts/prepare_ml_data.py"],
        [py, "scripts/train_ml_model.py"],
        [py, "-m", "unittest", "discover", "-s", "tests", "-v"],
    ]
    for cmd in steps:
        code = _run(cmd)
        if code != 0:
            print(f"Retrain loop stopped because command failed with code {code}: {' '.join(cmd)}")
            return code
    print("ML retrain & verification loop completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
