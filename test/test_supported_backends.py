import unittest
from src.agents.permissions import resolve_backend, build_permission_profile, build_v2_command, AgentPermissionConfig
from src.agents.runtime import AgentRuntime

class BackendTests(unittest.TestCase):
    def test_only_three_backends(self):
        self.assertEqual(set(AgentRuntime().describe_capabilities()['backends']), {'codex','claude','dsh'})
        for name in ['cursor','deepseek','kimi','opencode']:
            with self.assertRaises(ValueError): resolve_backend(name)

    def test_dsh_headless_safe_command(self):
        profile=build_permission_profile('dsh', config=AgentPermissionConfig())
        cmd=build_v2_command(profile, session_id='known-session')
        self.assertEqual(cmd[1:3], ['--profile','headless'])
        self.assertIn('--json', cmd)
        self.assertIn('known-session', cmd)
        self.assertNotIn('danger-full-access', cmd)

    def test_dsh_environment_is_workspace_only(self):
        from src.agents.workspace import build_task_env
        env=build_task_env({'PATH':'/bin','DSH_PERMISSION_MODE':'danger-full-access'}, backend='dsh')
        self.assertEqual(env['DSH_PERMISSION_MODE'], 'workspace-write')

    def test_claude_can_write_task_result_without_bypassing_permissions(self):
        profile=build_permission_profile('claude', config=AgentPermissionConfig())
        self.assertEqual(profile.permission_mode,'acceptEdits')
        self.assertFalse(profile.elevated)
