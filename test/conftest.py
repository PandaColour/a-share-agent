"""Keep generated Agent staging artifacts out of the user's project temp directory."""
import pytest


@pytest.fixture(autouse=True)
def isolated_agent_staging(tmp_path, monkeypatch):
    from src.agents import skill_workspace
    monkeypatch.setattr(skill_workspace, 'STAGING_ROOT', tmp_path/'project/temp')
