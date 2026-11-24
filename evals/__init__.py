"""Local, opt-in evaluations for CarIQ Lite."""

import sys
from pathlib import Path

backend = str(Path(__file__).resolve().parents[1] / "backend")
if backend not in sys.path:
    sys.path.insert(0, backend)
