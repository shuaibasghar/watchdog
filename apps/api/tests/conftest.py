import sys
from pathlib import Path

# The evaluation harness lives in the repo root (eval/), next to apps/. Tests for it import it as `eval`.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
