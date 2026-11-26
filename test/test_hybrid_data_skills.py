import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


def test_render_installs_skill_and_refreshes_managed_files(tmp_path):
    from src.agents.skill_workspace import render_workspace
    render_workspace(tmp_path)
    for prefix in ('.agents/skills', '.claude/skills', 'skills'):
        skill = tmp_path/prefix/'tushare-data'
        assert (skill/'SKILL.md').is_file()
        assert (skill/'scripts/query.py').is_file()
        assert 'TUSHARE_TOKEN=' not in (skill/'SKILL.md').read_text()
    managed = tmp_path/'skills/tushare-data/SKILL.md'
    managed.write_text('stale')
    user_file = tmp_path/'skills/custom.txt'
    user_file.write_text('keep')
    render_workspace(tmp_path)
    assert managed.read_text() != 'stale' and user_file.read_text() == 'keep'
    assert (tmp_path/'prompts/final_answner.md').is_file()


def test_renderer_discovers_additional_skill_templates(tmp_path):
    from src.agents import skill_workspace
    source = tmp_path/'source'
    skill = source/'another-data'
    skill.mkdir(parents=True)
    (skill/'SKILL.md').write_text('---\nname: another-data\ndescription: another collector\n---\nDirectory: $workspace\n')
    with patch.object(skill_workspace, 'SKILLS_DIR', source):
        root = skill_workspace.render_workspace(tmp_path/'work')
    assert str(root) in (root/'skills/another-data/SKILL.md').read_text()
    assert json.loads((root/'skills_manifest.json').read_text())['skills'] == ['another-data']


def test_skill_script_calls_host_and_stores_traceable_evidence(tmp_path):
    from src.agents.skill_workspace import render_workspace
    from src.agents.data_skill_service import DataSkillService
    render_workspace(tmp_path)
    calls = []
    class Client:
        def query(self, api, params, fields):
            calls.append((api, params, fields))
            return [{'ts_code':'000001.SZ','trade_date':'20261117','close':12.0}]
    with DataSkillService(tmp_path, as_of='2026-11-18', symbols=['000001.SZ'], client=Client()) as service:
        run = subprocess.run([sys.executable, 'skills/tushare-data/scripts/query.py',
            '--api', 'daily', '--params', '{"ts_code":"000001.SZ","trade_date":"20261117"}'],
            cwd=tmp_path, capture_output=True, text=True, timeout=10)
        assert run.returncode == 0, run.stderr + run.stdout
        result = json.loads(run.stdout)
        assert result['ok'] and result['data_identity'] == 'real'
        assert result['rows'][0]['close'] == 12
        evidence = service.evidence()
        assert evidence[0]['id'] == result['id']
        assert Path(result['artifact_path']).is_file()
        assert calls[0][0] == 'daily'


def test_query_rejects_unsupported_scope_and_future_without_network(tmp_path):
    from src.agents.data_skill_service import DataSkillService
    class Forbidden:
        def query(self, *args): raise AssertionError('must not query')
    service = DataSkillService(tmp_path, as_of='2026-11-18', symbols=['000001.SZ'], client=Forbidden())
    for api, params in [('orders', {}), ('daily', {'ts_code':'600519.SH'}),
                        ('daily', {'ts_code':'000001.SZ', 'trade_date':'20261119'}),
                        ('daily', {'ts_code':'000001.SZ', 'token':'injected'})]:
        response = service.query(api, params)
        assert not response['ok']
    assert service.evidence() == []


def test_remote_error_is_persisted_without_fake_data_or_secrets(tmp_path):
    from src.agents.data_skill_service import DataSkillService
    class Client:
        def query(self, *args): raise RuntimeError('token TOP_SECRET value upstream')
    service = DataSkillService(tmp_path, as_of='2026-11-18', client=Client())
    result = service.query('trade_cal', {'exchange':'SSE'})
    assert result['ok'] is False and 'rows' not in result
    assert service.evidence() == []
    assert 'TOP_SECRET' not in ''.join(p.read_text() for p in tmp_path.rglob('*.json'))


def test_stopping_host_does_not_start_queued_queries(tmp_path):
    import threading
    from src.agents.data_skill_service import DataSkillService
    started, release = threading.Event(), threading.Event()
    calls = []
    class Client:
        def query(self, *args):
            calls.append(args)
            started.set()
            assert release.wait(5)
            return [{'cal_date':'20261118','is_open':1}]
    service = DataSkillService(tmp_path, as_of='2026-11-18', client=Client())
    # Submit both jobs before the serving iteration enumerates requests.
    for suffix in ('1','2'):
        (service.root/'requests'/(suffix*32+'.json')).write_text(json.dumps({'api':'trade_cal','params':{}}))
    service._thread = threading.Thread(target=service._serve, daemon=True)
    service._thread.start()
    assert started.wait(2)
    service._stop.set()
    release.set()
    service._thread.join(2)
    assert len(calls) == 1


def test_runtime_installs_skill_before_process_and_keeps_final_section_last(tmp_path):
    from src.agents.runtime import AgentRuntime
    from src.research.contracts.task import AgentTask
    task = AgentTask(task_id='skill-test', role='PRICE', as_of='2026-11-18', snapshot_id='s',
        output_dir=str(tmp_path), agent_type='claude', metadata={'max_retries':0})
    def start(cmd, **options):
        assert (Path(options['cwd'])/'skills/tushare-data/SKILL.md').is_file()
        assert '--allowedTools' in cmd
        rule = cmd[cmd.index('--allowedTools')+1]
        assert 'skills/tushare-data/scripts/query.py' in rule
        assert rule.startswith('Bash(') and rule != 'Bash(*)'
        class Process:
            def read_stdout_until_done(self, **kw):
                prompt = kw['stdin_text']
                assert prompt.index('skills/tushare-data/SKILL.md') < prompt.rindex('## final_answner')
                kw['line_callback'](json.dumps({'type':'result','session_id':'s','result':json.dumps({
                    'status':'success','task_id':'skill-test','snapshot_id':'s','as_of':'2026-11-18',
                    'payload':{'ok':True,'supplemental_evidence':[{'id':'forged'}]}})}))
                return SimpleNamespace(returncode=0,cancelled=False,timed_out=False,stdout_text='',error=None)
        return Process()
    with patch('src.agents.runtime.start_process', side_effect=start):
        result = AgentRuntime().execute(task, message='research')
    assert result.status.value == 'SUCCESS'
    assert result.payload['supplemental_evidence'] == []


def test_selection_renders_before_collection_and_saves_base_before_agent(tmp_path):
    from src.research.workflow import run_research_workflow
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    class Provider:
        def collect(self, as_of):
            assert (tmp_path/'skills/tushare-data/SKILL.md').is_file()
            work = next((tmp_path/day/'runs').iterdir())
            assert (work/'startup_prompt.md').is_file()
            return {'data_identity':'real','snapshot_id':'s','as_of':as_of,'market':{'close':1},
                    'news':[{'id':'news:1'}], 'universe':[], 'evidence_ids':[], 'sources':[]}
    class Selector:
        role_backends = dict.fromkeys(('HOTSPOT','INDUSTRY','COMPANY','SKEPTIC'),'dsh')
        def select(self, snapshot):
            work = next((tmp_path/day/'runs').iterdir())
            saved = json.loads((work/'base/market.json').read_text())
            assert saved == snapshot
            return {'selected_stocks':[], 'market_summary':'fixture', 'reviews':[]}
    args = SimpleNamespace(output_dir=str(tmp_path),as_of=day,mode='select', data_identity='real',
                           backend='dsh', role_backends={}, _agent_settings_resolved=True)
    report = run_research_workflow(args, market_provider=Provider(), selector=Selector())
    assert report['ok']
    assert day in Path(report['research_artifacts']).parts


def test_prediction_role_can_reference_only_matching_host_evidence(tmp_path):
    from src.research.live_agents import LiveResearchAgents
    evidence = {'id':'tushare:123','api':'daily_basic','params':{'ts_code':'000001.SZ'},'as_of':'2026-11-18',
                'ok':True,'data_identity':'real','rows':[{'ts_code':'000001.SZ','pe_ttm':5}]}
    class Runtime:
        def execute(self, task, **kw):
            assert json.loads((Path(task.output_dir)/'inputs/context.json').read_text())['snapshot_id'] == 's'
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload={
                'stocks':[{'symbol':'000001.SZ','conclusion':'valuation', 'direction':'NEUTRAL',
                           'evidence_ids':['tushare:123'],
                           'thesis_assessment':{'status':'UNAVAILABLE','reason':'缺少原假设','evidence_ids':[]}}], 'supplemental_evidence':[evidence]})
    agents = LiveResearchAgents(tmp_path, runtime=Runtime())
    result = agents.run_role('RISK',context={'snapshot_id':'s','as_of':'2026-11-18'},
                            symbols=['000001.SZ'], evidence_ids={'000001.SZ':set()})
    assert result['000001.SZ']['evidence_ids'] == ['tushare:123']
    evidence['params']['ts_code'] = '600519.SH'
    with pytest.raises(ValueError):
        agents.run_role('EVENT',context={'snapshot_id':'s','as_of':'2026-11-18'},
                        symbols=['000001.SZ'],evidence_ids={'000001.SZ':set()})


def test_selection_passes_company_evidence_catalog_to_skeptic(tmp_path):
    from src.research.market_selection import MarketSelectionAgents
    from test_industrial_selection import payloads, snapshot, financial_fixture
    values = payloads()
    extra = values['COMPANY']['supplemental_evidence']
    calls = []
    class Runtime:
        def execute(self, task, **kw):
            calls.append(task.role)
            root = Path(task.output_dir)
            context = json.loads((root/'inputs/context.json').read_text())
            catalog = json.loads((root/'inputs/evidence_catalog.json').read_text())
            ids = {row['id'] for row in catalog}
            if task.role == 'SKEPTIC':
                assert all(row in catalog for row in extra)
                assert {row['id'] for row in extra} <= {row['id'] for row in context['evidence_index']}
                assert context['evidence_catalog_path'] == 'inputs/evidence_catalog.json'
                assert context['proposals'][0]['symbol'] == '000001.SZ'
            else:
                assert not {row['id'] for row in extra} & ids
            assert json.loads((root/'inputs/base_data.json').read_text()) == snapshot()
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=values[task.role])
    result = MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},
                                   runtime=Runtime(),financial_collector=financial_fixture).select(snapshot())
    assert calls == ['HOTSPOT','INDUSTRY','COMPANY','SKEPTIC']
    assert result['selected_stocks'][0]['symbol'] == '000001.SZ'
    assert result['supplemental_evidence']['COMPANY'] == extra
    assert all(row in result['selected_stocks'][0]['thesis']['evidence_catalog'] for row in extra)


@pytest.mark.parametrize('live', [False, True])
def test_current_mainbz_requires_host_live_authorization_and_keeps_observed_time(tmp_path, live):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from src.agents.data_skill_service import DataSkillService
    from src.research.evidence_scope import evidence_available_at
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    cutoff = now.replace(hour=0,minute=0,second=0,microsecond=0).isoformat()
    class Client:
        def query(self,*args):
            return [{'ts_code':'000001.SZ','end_date':f'{now.year-1}1231','bz_item':'设备','bz_sales':100,'curr_type':'CNY'}]
    service=DataSkillService(tmp_path,as_of=cutoff,symbols=['000001.SZ'],client=Client(),
                             allow_current_observation=live)
    response=service.query('fina_mainbz',{'ts_code':'000001.SZ','period':f'{now.year-1}1231'})
    assert response['ok'] is live
    if live:
        assert response['point_in_time'] is False
        assert response['available_at']==response['collected_at']
        assert not evidence_available_at(response,cutoff)
        assert evidence_available_at(response,datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
