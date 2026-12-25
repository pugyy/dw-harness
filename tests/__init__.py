import os
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def set_test_env(case, key, value):
    """Change one key only. On Windows clearing environ loses empty Git settings."""
    old = os.environ.get(key)
    if old is None:
        case.addCleanup(os.environ.pop, key, None)
    else:
        case.addCleanup(os.environ.__setitem__, key, old)
    os.environ[key] = value
