"""Project temp files are the source of installed skills and actual CLI inputs."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.agents import skill_workspace


def test_render_stages_everything_before_installing_and_overwrites_managed_files(tmp_path):
    root = tmp_path/'output'
    root.mkdir()
    (root/'prompt.md').write_text('old prompt')
    original_install = skill_workspace._install_workspace
    observed = []
    def install(prepared):
        assert (prepared.prompt_dir/'prompt.md').read_text() == 'rendered prompt'
        skill = prepared.skills_dir/'tushare-data/SKILL.md'
        assert skill.is_file() and str(root) in (prepared.prompt_dir/'workspace.md').read_text()
        assert '$python' not in skill.read_text()
        assert (root/'prompt.md').read_text() == 'old prompt'
        skill.write_text(skill.read_text()+'\nSTAGED SKILL SOURCE\n')
        observed.append(prepared)
        original_install(prepared)
    with patch.object(skill_workspace, '_install_workspace', side_effect=install):
        prepared = skill_workspace.prepare_workspace(root, prompt='rendered prompt')
    assert observed == [prepared]
    assert prepared.prompt_dir.is_relative_to(skill_workspace.STAGING_ROOT/'prompt')
    assert prepared.skills_dir.is_relative_to(skill_workspace.STAGING_ROOT/'skills')
    assert (root/'prompt.md').read_text() == 'rendered prompt'
    for prefix in ['skills', '.agents/skills', '.claude/skills']:
        assert 'STAGED SKILL SOURCE' in (root/prefix/'tushare-data/SKILL.md').read_text()
    manifest = json.loads((root/'skills_manifest.json').read_text())
    assert manifest['staging_prompt_dir'] == str(prepared.prompt_dir)
    assert manifest['staging_skills_dir'] == str(prepared.skills_dir)


def test_parallel_roles_and_repeated_renders_have_independent_inputs(tmp_path):
    workspaces = [tmp_path/'run1/price', tmp_path/'run2/price']
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda p: skill_workspace.prepare_workspace(p, prompt=str(p)), workspaces))
    again = skill_workspace.prepare_workspace(workspaces[0], prompt='new turn')
    assert len({p.prompt_dir for p in [*results, again]}) == 3
    for workspace, prepared in zip(workspaces, results):
        assert (prepared.prompt_dir/'prompt.md').read_text() == str(workspace)
        assert str(workspace) in (prepared.prompt_dir/'workspace.md').read_text()
    assert (again.prompt_dir/'prompt.md').read_text() == 'new turn'


def test_template_changes_refresh_installation_without_overwriting_prior_batch(tmp_path, monkeypatch):
    skill = tmp_path/'source/example'
    skill.mkdir(parents=True)
    source = skill/'SKILL.md'
    source.write_text('First $workspace')
    monkeypatch.setattr(skill_workspace, 'SKILLS_DIR', skill.parent)
    root = tmp_path/'output'
    first = skill_workspace.prepare_workspace(root, prompt='first')
    custom = root/'skills/custom.txt'
    custom.write_text('user content')
    source.write_text('Second $workspace')
    second = skill_workspace.prepare_workspace(root, prompt='second')
    assert (first.skills_dir/'example/SKILL.md').read_text() == f'First {root}'
    assert (second.skills_dir/'example/SKILL.md').read_text() == f'Second {root}'
    assert (root/'skills/example/SKILL.md').read_text() == f'Second {root}'
    assert custom.read_text() == 'user content'


def test_startup_prompt_is_staged_before_collection(tmp_path):
    from src.research.run_workspace import create_run_workspace
    work = create_run_workspace(tmp_path/'outputs', 'selection-test', as_of='2026-11-19', mode='select')
    manifest = json.loads((work/'skills_manifest.json').read_text())
    source = Path(manifest['staging_prompt_dir'])/'startup_prompt.md'
    assert source.read_text() == (work/'startup_prompt.md').read_text()


def test_failed_render_leaves_installed_prompt_untouched(tmp_path, monkeypatch):
    root = tmp_path/'output'
    root.mkdir()
    (root/'prompt.md').write_text('previous')
    monkeypatch.setattr(skill_workspace, 'WORKSPACE_TEMPLATE', tmp_path/'missing.md')
    with pytest.raises(FileNotFoundError):
        skill_workspace.prepare_workspace(root, prompt='new')
    assert (root/'prompt.md').read_text() == 'previous'


def cli_events(backend, text):
    if backend == 'codex':
        return [{'type':'thread.started','thread_id':'session'},
                {'type':'item.completed','item':{'type':'agent_message','text':text}}]
    if backend == 'claude':
        return [{'type':'result','session_id':'session','result':text}]
    return [{'type':'final','sessionId':'session','text':text}]


@pytest.mark.parametrize('backend', ['codex', 'claude', 'dsh'])
def test_cli_reads_staged_prompt_and_system_prompt_each_turn(tmp_path, backend):
    from src.agents.runtime import AgentRuntime
    from src.research.contracts.task import AgentTask
    task = AgentTask(task_id='staging-test', role='PRICE', as_of='2026-11-19',
        snapshot_id='snapshot', output_dir=str(tmp_path/'output'), agent_type=backend)
    prepared_turns, commands = [], []
    prepare = skill_workspace.prepare_workspace
    def stage(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        # Prove CLI input is read from disk, rather than reusing the rendered string.
        path = prepared.prompt_dir/'prompt.md'
        path.write_text('READ FROM TEMP\n'+path.read_text())
        (prepared.prompt_dir/'system_prompt.md').write_text('SYSTEM FROM TEMP')
        prepared_turns.append(prepared)
        return prepared
    def start(cmd, **options):
        index = len(commands)
        commands.append(cmd)
        prepared = prepared_turns[index]
        expected = (prepared.prompt_dir/'prompt.md').read_text()
        assert Path(options['cwd']) == tmp_path/'output'
        assert (Path(options['cwd'])/'skills/tushare-data/SKILL.md').is_file()
        if backend == 'claude':
            assert cmd[cmd.index('--append-system-prompt')+1] == 'SYSTEM FROM TEMP'
        if backend == 'dsh':
            assert cmd[-1] == expected
        class Process:
            def read_stdout_until_done(self, **kw):
                if backend != 'dsh':
                    assert kw['stdin_text'] == expected
                assert expected.startswith('READ FROM TEMP')
                assert expected.rsplit('## ', 1)[1].startswith('final_answner')
                assert kw['timeout_seconds'] is None
                payload = {'status':'processing'} if index == 0 else {
                    'status':'success', 'task_id':task.task_id, 'snapshot_id':task.snapshot_id,
                    'as_of':task.as_of, 'payload':{'ok':True}}
                for event in cli_events(backend, json.dumps(payload)):
                    kw['line_callback'](json.dumps(event))
                return SimpleNamespace(returncode=0, cancelled=False, timed_out=False, error=None)
        return Process()
    with patch('src.agents.runtime.prepare_workspace', side_effect=stage), \
         patch('src.agents.runtime.start_process', side_effect=start):
        result = AgentRuntime().execute(task, message='research', system_prompt='original system')
    assert result.status.value == 'SUCCESS'
    assert len(prepared_turns) == 2 and prepared_turns[0].prompt_dir != prepared_turns[1].prompt_dir
    assert 'session' in commands[1]
    for i, prepared in enumerate(prepared_turns, 1):
        turn = tmp_path/'output/turns'/f'{i:04d}'
        assert (turn/'prompt.md').read_text() == (prepared.prompt_dir/'prompt.md').read_text()
        meta = json.loads((turn/'meta.json').read_text())
        assert meta['prompt_path'] == str(prepared.prompt_dir/'prompt.md')
        assert meta['skills_staging_dir'] == str(prepared.skills_dir)


def test_staging_failure_never_launches_agent(tmp_path):
    from src.agents.runtime import AgentRuntime
    from src.research.contracts.task import AgentTask
    task = AgentTask(task_id='bad-render',role='PRICE',as_of='2026-11-19',
        snapshot_id='snapshot',output_dir=str(tmp_path/'output'),agent_type='dsh')
    with patch('src.agents.runtime.prepare_workspace', side_effect=OSError('render failed')), \
         patch('src.agents.runtime.start_process') as start:
        with pytest.raises(OSError, match='render failed'):
            AgentRuntime().execute(task,message='research')
        start.assert_not_called()


def test_large_dsh_prompt_keeps_exact_staged_text_and_uses_small_file_instruction(tmp_path):
    from src.agents.runtime import AgentRuntime
    from src.research.contracts.task import AgentTask
    task = AgentTask(task_id='large-history',role='EVENT',as_of='2026-11-26',
        snapshot_id='snapshot',output_dir=str(tmp_path/'output'),agent_type='dsh')
    message = '完整历史分析，不可丢弃。' * 40000
    observed = []
    def start(cmd, **options):
        assert len(cmd[-1].encode()) < 12000
        turn = Path(options['cwd'])/'turns/0001'
        launch = (turn/'launch_prompt.md').read_text()
        assert cmd[-1] == launch
        meta_stage = json.loads((Path(options['cwd'])/'skills_manifest.json').read_text())
        staged = Path(meta_stage['staging_prompt_dir'])/'prompt.md'
        assert staged.read_text().startswith(message)
        assert (turn/'prompt.md').read_text() == staged.read_text()
        assert 'turns/0001/prompt.md' in launch
        assert launch.rsplit('## ',1)[-1].startswith('final_answner')
        observed.append(True)
        class Process:
            def read_stdout_until_done(self, **kw):
                payload={'status':'success','task_id':task.task_id,'snapshot_id':task.snapshot_id,
                    'as_of':task.as_of,'payload':{'ok':True}}
                for event in cli_events('dsh',json.dumps(payload)):kw['line_callback'](json.dumps(event))
                return SimpleNamespace(returncode=0,cancelled=False,timed_out=False,error=None)
        return Process()
    with patch('src.agents.runtime.start_process',side_effect=start):
        result = AgentRuntime().execute(task,message=message)
    assert observed and result.status.value == 'SUCCESS'
