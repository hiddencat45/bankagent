"""Ordinary regression must never inherit a user's live ledger or model credentials."""
import os
import pytest


@pytest.fixture
def original_wealth_catalog(monkeypatch):
    """Replay the recorded ten-share conversations against their original inputs."""
    from bankagent.banking import wealth
    from bankagent.banking.wealth_contracts import CATALOG_ADDITIONS
    from bankagent.agent.scenarios import wealth as wealth_scenario
    original = tuple(p for p in wealth.PRODUCTS if p['code'] not in CATALOG_ADDITIONS)
    assert len(original) == 10
    monkeypatch.setattr(wealth, 'PRODUCTS', original)
    monkeypatch.setattr(wealth_scenario, 'PRODUCTS', original)
    for code in CATALOG_ADDITIONS:
        monkeypatch.delitem(wealth.PRODUCT_BY_CODE, code)


@pytest.fixture(autouse=True)
def isolate_application_environment(monkeypatch):
    # Ordinary tests must not load/download real RAG models or read the user's index.
    monkeypatch.setenv('BANKAGENT_RAG_ENABLED', '0')
    for name in tuple(os.environ):
        if name.startswith('BANKAGENT_MODEL_') or name in {
                'BANKAGENT_DB_PATH', 'BANKAGENT_LOCAL_LOGIN', 'BANKAGENT_DEMO_ALLOW_LAN'}:
            monkeypatch.delenv(name, raising=False)
