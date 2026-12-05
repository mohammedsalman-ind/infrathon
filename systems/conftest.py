import json

import pytest

from systems.seed import seed_all


@pytest.fixture
def seeded(monkeypatch, tmp_path):
    monkeypatch.setenv("EXITGUARD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DEMO_TODAY", "2031-01-02")
    monkeypatch.delenv("HRMS_DB_PATH", raising=False)
    monkeypatch.delenv("ITDESK_DB_PATH", raising=False)
    seed_all()
    return json.loads((tmp_path / "seed_cases.json").read_text(encoding="utf-8"))
