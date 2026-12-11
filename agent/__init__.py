"""Restaurant planner agents. The knowledge-base modules live in kb/; make them importable."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "kb", ROOT / "kb" / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
