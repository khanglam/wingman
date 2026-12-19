import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
for p in (REPO, REPO / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture(autouse=True)
def _privacy_untouched(monkeypatch):
    from eval.kit import privacy

    monkeypatch.setattr(privacy, "_touched", [])
    yield
