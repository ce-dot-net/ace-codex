import pytest


@pytest.fixture(autouse=True)
def _codex_home_outside_project(tmp_path_factory, monkeypatch):
    """Plugin state goes to CODEX_HOME; keep it out of every test's project folder."""
    monkeypatch.setenv("CODEX_HOME", str(tmp_path_factory.mktemp("codex-home")))
