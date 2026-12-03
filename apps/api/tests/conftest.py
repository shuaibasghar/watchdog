import sys
from pathlib import Path

# The evaluation harness lives in the repo root (eval/), next to apps/. Tests for it import it as `eval`.
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

# The collector's code lives in collector/ (the package is collector/collector). It is added last, so that the
# tests package of this folder always wins over collector/tests.
sys.path.append(str(Path(__file__).resolve().parents[3] / "collector"))

# The tests must never reach a real model, whatever the .env file of this machine holds: the keys are blanked (an environment
# variable wins over the file).
import os

os.environ["OPENAI_API_KEY"] = ""
os.environ["ANTHROPIC_API_KEY"] = ""
