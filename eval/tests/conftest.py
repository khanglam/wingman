import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
for p in (REPO, REPO / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture(autouse=True)
def _ledger_in_memory(monkeypatch):
    """Every kit test spends from an empty ledger kept in memory: the owner's <home>/spend.json and config file are
    never read or written. `owner_spend` (the kit's way to the owner's ledger) returns that ledger."""
    from eval.kit import common, privacy
    from wingman.live import spend

    monkeypatch.setattr(spend, "_path_for", lambda home: None)
    spend.use(spend.Spend())
    monkeypatch.setattr(common, "owner_spend", spend.ledger)
    monkeypatch.setattr(privacy, "_touched", [])
    yield
    spend.use(None)
