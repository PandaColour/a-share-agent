"""Project DSH launches must not wait for a disabled startup provider."""
from pathlib import Path
import pytest
from src.agents.permissions import AgentPermissionConfig, build_permission_profile, build_v2_command


@pytest.mark.parametrize('session', [None, 'session-existing'])
def test_every_dsh_launch_installs_independent_workspace_policy(session):
    command = build_v2_command(build_permission_profile('dsh', config=AgentPermissionConfig()), session_id=session)
    assert '--patch' in command
    path = Path(command[command.index('--patch') + 1])
    assert path.is_absolute() and path.is_file()
    patch = path.read_text()
    assert '- id: headless-startup\n  disabled: false' in patch
    assert '- id: headless-runner\n  disabled: false' in patch
    assert '- id: cmd-startup\n  disabled: true' in patch
    assert '- id: cmd-runner\n  disabled: true' in patch
    assert 'danger-full-access' not in patch
    if session:
        assert command[command.index('--session-id') + 1] == session
