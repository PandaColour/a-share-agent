import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from src.research.wechat_article import collect_article_inputs, validate_article_text, run_article

DAY = '2026-11-25'
STAMP = DAY+'T09:00:00+08:00'


def save(root, name, data):
    p = root/name; p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False))


def _written_payload(text, *, include_empty=False):
    text = dict(text, layout='hotspot-cards', deck='订单增长，利润兑现待观察',
                design=dict(background='#102A32',ink='#F7F1E7',accent='#F0C578',style='editorial'),
                hotspots=[dict(id='hotspot-1',headline='算力订单增长',tension='订单增长，利润兑现待观察',
                    evidence_note='依据当日研究资料',metrics=[],image_query='',
                    business_model=dict(payer='云厂商',product='服务器',revenue='设备销售',bottleneck='交付回款'),
                    production='温控设备配套',consumption='云厂商采购',next_step='关注配套订单')])
    if include_empty:
        from copy import deepcopy
        text['hotspots'].append(dict(deepcopy(text['hotspots'][0]), id='hotspot-2', headline='待研究热点'))
    text.pop('logic',None)
    text['new_stocks'] = [dict(r,side='PRODUCTION',hotspot_id='hotspot-1') for r in text['new_stocks']]
    return {'text':text}


def fixture_reports(root, *, empty=False):
    new = {'symbol':'002837.SZ','name':'英维克','buy_flag':'watch','first_selected_at':STAMP,
           'hotspot_roles':[{'hotspot_id':'h1','side':'PRODUCTION'}]}
    old = {'symbol':'000977.SZ','name':'浪潮信息','buy_flag':'buy','first_selected_at':'2026-11-23T09:00:00+08:00'}
    rows = [] if empty else [new, old]
    base = dict(ok=True,data_identity='real',generated_at=STAMP,as_of=DAY,errors=[])
    save(root, 'hold_stock.json', {'hold_stocks':rows})
    save(root, '大盘/'+DAY+'.json', dict(base,task_id='selection-today',report_kind='selection',stocks=rows,
        hotspots=[] if empty else [dict(id='h1',name='算力交付',heat_reason='真实新闻',business_model=dict(production='服务器',upstream='芯片',downstream='云客户',profit_model='销售'),evidence_ids=[],selected_symbols=[r['symbol'] for r in rows]),dict(id='h0',name='无股票热点',heat_reason='待核实',business_model=dict(production='设备',upstream='原料',downstream='客户',profit_model='销售'),evidence_ids=[],selected_symbols=[])]))
    for row in rows:
        # Source boundary validator is tested independently by existing contract suites.
        save(root,row['symbol']+'/'+DAY+'.json',dict(base,task_id='holding-today',report_kind='prediction',selection_task_id='selection-today',stocks=[dict(row,holding_analysis={'final_conclusion':{'label':'上升买入','reason':'量价改善'}})]))
    return rows


@pytest.fixture
def reports(tmp_path, monkeypatch):
    monkeypatch.setattr('src.research.wechat_article.validate_report', lambda r: r if r['ok'] and r['data_identity']=='real' else (_ for _ in ()).throw(ValueError('invalid')))
    fixture_reports(tmp_path)
    return tmp_path


def test_keeps_empty_hotspots_and_deduplicates_new_first(reports):
    data=collect_article_inputs(reports, DAY)
    assert [h['id'] for h in data['hotspots']]==['h1','h0']
    assert [s['symbol'] for s in data['new_stocks']]==['002837.SZ']
    assert [s['symbol'] for s in data['tracking_signals']]==['000977.SZ']


def test_empty_pool_needs_no_holding_report(reports):
    fixture_reports(reports, empty=True)
    data=collect_article_inputs(reports, DAY)
    assert data['new_stocks']==data['tracking_signals']==[]


def test_tracking_performance_uses_report_snapshot_and_freezes_its_source(reports):
    path=reports/'hold_stock.json'
    pool=json.loads(path.read_text())
    pool['hold_stocks'][1]['analysis_tracking_started_at']='2026-11-23T09:00:00+08:00'
    path.write_text(json.dumps(pool))
    path=reports/'000977.SZ'/f'{DAY}.json'
    report=json.loads(path.read_text())
    workspace=reports/'research-run'
    report.update(snapshot_id='snapshot-1',research_artifacts=str(workspace))
    report['stocks'][0]['holding_analysis']['forecast_reference']={'date':'2026-11-24','price':11}
    path.write_text(json.dumps(report))
    save(workspace, 'base/snapshot.json', {'snapshot_id':'snapshot-1','data_identity':'real',
        'bars':{'000977.SZ':{'symbol':'000977.SZ','dates':['2026-11-20','2026-11-23','2026-11-24'],
                            'close':[10,12,11]}}})
    context=collect_article_inputs(reports,DAY)
    metrics=context['tracking_signals'][0]['tracking_performance']
    assert metrics['start_date']=='2026-11-23' and metrics['return_pct']==pytest.approx(10)
    assert any(s['path']==str(workspace/'base/snapshot.json') and s['sha256'] for s in context['sources'])


def test_missing_or_stale_holding_is_rejected(reports):
    p=reports/'002837.SZ'/f'{DAY}.json'; d=json.loads(p.read_text());d['generated_at']='2026-11-24T09:00:00+08:00';p.write_text(json.dumps(d))
    with pytest.raises(ValueError,match='当天'):collect_article_inputs(reports,DAY)
    p.unlink()
    with pytest.raises(ValueError,match='持股'):collect_article_inputs(reports,DAY)


def test_holding_before_latest_selection_rejected(reports):
    p=reports/'002837.SZ'/f'{DAY}.json'; d=json.loads(p.read_text());d['generated_at']=DAY+'T08:00:00+08:00';p.write_text(json.dumps(d))
    with pytest.raises(ValueError,match='选股'):collect_article_inputs(reports,DAY)


def test_agent_cannot_add_duplicate_or_other_stock(reports):
    context=collect_article_inputs(reports,DAY)
    text={'title':'今日研究','hotspots':'算力新闻'*20,'logic':'生产与消费传导'*16,'new_stocks':[{'symbol':'002837.SZ','reason':'温控需求'}], 'tracking_signals':[{'symbol':'002837.SZ','reason':'重复'}]}
    with pytest.raises(ValueError,match='股票'):validate_article_text(text,context)


def test_failed_agent_preserves_existing_article(reports, monkeypatch):
    monkeypatch.setattr('src.research.wechat_article.today',lambda:DAY)
    target=reports/'自媒体'/f'{DAY}.docx';target.parent.mkdir();target.write_bytes(b'old-document')
    monkeypatch.setattr('src.research.wechat_article.create_run_workspace',lambda *a,**kw:reports/'run')
    class Failed:
        def execute(self,*a,**kw): raise RuntimeError('backend failed')
    args=SimpleNamespace(output_dir=str(reports),backend='dsh',role_backends={})
    with pytest.raises(RuntimeError):run_article(args,runtime=Failed())
    assert target.read_bytes()==b'old-document'


def test_old_failed_batch_does_not_block_newer_success(reports):
    save(reports,'holding_progress.json',dict(ok=False,report_kind='prediction',started_at=DAY+'T08:00:00+08:00',generated_at=DAY+'T08:30:00+08:00',requested_symbols=['002837.SZ'],status='FAILED'))
    assert collect_article_inputs(reports,DAY)['holding_count']==2
    p=reports/'holding_progress.json';d=json.loads(p.read_text());d['generated_at']=DAY+'T10:00:00+08:00';p.write_text(json.dumps(d))
    with pytest.raises(ValueError,match='持股尝试'):collect_article_inputs(reports,DAY)


def test_tracking_changes_require_fresh_report(reports):
    p=reports/'hold_stock.json';d=json.loads(p.read_text());d['hold_stocks'][0]['tracking_status_updated_at']=DAY+'T10:00:00+08:00';p.write_text(json.dumps(d))
    with pytest.raises(ValueError,match='跟踪状态'):collect_article_inputs(reports,DAY)


def test_earlier_same_day_admission_kept_in_third_section(reports):
    p=reports/'hold_stock.json';d=json.loads(p.read_text());first=d['hold_stocks'][0]
    first.update(selection_reason='上午选入温控环节',entry_origin={'hotspot_context':[{'id':'early','name':'液冷','heat_reason':'早间新闻','selected_symbols':[first['symbol']]}]})
    p.write_text(json.dumps(d));p=reports/'大盘'/f'{DAY}.json';d=json.loads(p.read_text());d['stocks']=d['stocks'][1:];p.write_text(json.dumps(d))
    c=collect_article_inputs(reports,DAY)
    assert [r['symbol'] for r in c['new_stocks']]==['002837.SZ']
    assert [r['symbol'] for r in c['tracking_signals']]==['000977.SZ']
    assert any(h['name']=='液冷' for h in c['hotspots'])


def test_no_watch_buy_but_new_stock_requires_holding(reports):
    p=reports/'hold_stock.json';d=json.loads(p.read_text());d['hold_stocks']=[d['hold_stocks'][0]];d['hold_stocks'][0]['buy_flag']='';p.write_text(json.dumps(d))
    assert collect_article_inputs(reports,DAY)['tracking_count']==0
    (reports/'002837.SZ'/f'{DAY}.json').unlink()
    with pytest.raises(ValueError,match='持股'):collect_article_inputs(reports,DAY)


def test_no_eligible_pool_skips_holding_without_agents(tmp_path):
    from src.research.live_analysis import run_live_analysis
    save(tmp_path,'hold_stock.json',{'hold_stocks':[{'symbol':'002837.SZ','buy_flag':'','first_selected_at':'2026-11-24'}]})
    result=run_live_analysis(SimpleNamespace(output_dir=str(tmp_path),as_of=DAY,mode='hold',backend='dsh',role_backends={}))
    assert result['ok'] and result['holding_skipped'] and result['stocks']==[]


def test_writer_uses_media_backend_and_preserves_analysis_summary(reports,monkeypatch):
    monkeypatch.setattr('src.research.wechat_article.today',lambda:DAY)
    monkeypatch.setattr('src.research.wechat_article.create_run_workspace',lambda *a,**kw:reports/'run')
    tasks=[]
    class Writer:
        def execute(self,task,**kw):
            tasks.append(task)
            return SimpleNamespace(status='SUCCESS',payload=_written_payload({'title':'今日研究','hotspots':'算力新闻'*20,'logic':'生产与消费传导'*16,
                'new_stocks':[{'symbol':'002837.SZ','reason':'温控需求，仍待验证。'}], 'tracking_signals':[{'symbol':'000977.SZ','reason':'量价改善。'}]}, include_empty=True))
    args=SimpleNamespace(output_dir=str(reports),as_of=DAY,backend='dsh',role_backends={'MEDIA':'claude'})
    r=run_article(args,runtime=Writer())
    assert tasks[0].role=='MEDIA' and tasks[0].agent_type=='claude' and tasks[0].timeout_seconds is None
    assert r['ok']
    from src.research.wechat_docx import read_article_docx
    assert read_article_docx(reports/'自媒体'/f'{DAY}.docx')['text']==r['text']
    assert not (reports/'run').exists()
    assert not (reports/'full_analysis.json').exists()
    assert [p.suffix for p in (reports/'自媒体').iterdir()]==['.docx']


def test_writing_rejects_inputs_changed_mid_run(reports,monkeypatch):
    monkeypatch.setattr('src.research.wechat_article.today',lambda:DAY)
    monkeypatch.setattr('src.research.wechat_article.create_run_workspace',lambda *a,**kw:reports/'run')
    class Writer:
        def execute(self,task,**kw):
            with (reports/'hold_stock.json').open('a') as f:f.write('\n')
            return SimpleNamespace(status='SUCCESS',payload=_written_payload({'title':'今日研究','hotspots':'算力新闻'*20,'logic':'生产与消费传导'*16,
                'new_stocks':[{'symbol':'002837.SZ','reason':'温控需求'}], 'tracking_signals':[{'symbol':'000977.SZ','reason':'量价改善'}]}, include_empty=True))
    with pytest.raises(ValueError,match='已更新'):
        run_article(SimpleNamespace(output_dir=str(reports),backend='dsh',role_backends={}),runtime=Writer())
    assert not (reports/'自媒体'/f'{DAY}.docx').exists()


def test_failed_docx_replace_preserves_previous_document(reports,monkeypatch):
    import src.research.wechat_article as module
    monkeypatch.setattr(module,'today',lambda:DAY)
    monkeypatch.setattr(module,'create_run_workspace',lambda *a,**kw:reports/'run')
    target=reports/'自媒体'/f'{DAY}.docx'
    target.parent.mkdir();target.write_bytes(b'previous-document')
    def fail_replace(*args): raise OSError('disk write failed')
    monkeypatch.setattr(module.os,'replace',fail_replace)
    class Writer:
        def execute(self,task,**kw):
            return SimpleNamespace(status='SUCCESS',payload=_written_payload({'title':'今日研究','hotspots':'热点','logic':'生产消费',
                'new_stocks':[{'symbol':'002837.SZ','reason':'温控需求'}], 'tracking_signals':[{'symbol':'000977.SZ','reason':'量价改善'}]}, include_empty=True))
    # save_base uses os.replace too; write the frozen input before patching failure on the final target.
    from src.utils.hold_stock_io import atomic_write_text
    monkeypatch.setattr(module,'save_base',lambda *args: None)
    with pytest.raises(OSError):run_article(SimpleNamespace(output_dir=str(reports),backend='dsh',role_backends={}),runtime=Writer())
    assert target.read_bytes()==b'previous-document'
    assert list(target.parent.iterdir())==[target]
    assert not (reports/'run').exists()


def test_tracking_includes_waiting_state_and_position_identity(reports):
    path = reports/'000977.SZ'/f'{DAY}.json'
    report = json.loads(path.read_text())
    report['stocks'][0]['holding_analysis']['final_conclusion']['label'] = '下探等待'
    path.write_text(json.dumps(report))
    context = collect_article_inputs(reports, DAY)
    assert [(r['symbol'], r['conclusion']['label'], r['tracking_status'])
            for r in context['tracking_signals']] == [('000977.SZ', '下探等待', 'buy')]
    assert not {r['symbol'] for r in context['tracking_signals']} & {r['symbol'] for r in context['new_stocks']}


@pytest.mark.parametrize('row, expected', [
    ({'first_selected_at':DAY+'T08:00:00+08:00'}, '今天发现'),
    ({'first_selected_at':'2026-11-23', 'tracking_status_updated_at':STAMP}, '历史跟踪'),
    ({'entry_origin':{'entered_at':'2026-11-24T17:00:00Z'}}, '今天发现'),
    ({'analysis_tracking_started_at':'2026-11-23T10:45:14+08:00'}, '历史跟踪'),
    ({'tracking_status_updated_at':STAMP}, '入池日期待补'),
])
def test_discovery_label_uses_admission_not_status_change(row, expected):
    from src.research.wechat_article import discovery_label
    assert discovery_label(row, DAY) == expected


@pytest.mark.parametrize('publish_ok',[True,False])
def test_cleanup_runs_only_after_successful_docx_publish(reports,monkeypatch,publish_ok):
    monkeypatch.setattr('src.research.wechat_article.today',lambda:DAY)
    monkeypatch.setattr('src.research.wechat_article.create_run_workspace',lambda *a,**kw:reports/'run')
    events=[]
    monkeypatch.setattr('src.research.wechat_images.collect_images',lambda *a:{})
    monkeypatch.setattr('src.research.wechat_article.validate_article_text',lambda *a:{'layout':'hotspot-cards','hotspots':[]})
    def publish(*a,**kw):
        events.append('publish')
        if not publish_ok:raise OSError('disk full')
        return {'ok':True}
    def clean(*a,**kw):
        events.append('cleanup');return {'status':'COMPLETE','deleted_count':1,'deleted_bytes':1}
    monkeypatch.setattr('src.research.wechat_article.publish_article',publish)
    monkeypatch.setattr('src.research.process_retention.cleanup_process_files',clean)
    class Writer:
        def execute(self,*a,**kw):return SimpleNamespace(status='SUCCESS',payload={'text':'test'})
    args=SimpleNamespace(output_dir=str(reports),as_of=DAY,backend='dsh',role_backends={},cleanup_after_article=True)
    if publish_ok:assert run_article(args,runtime=Writer())['ok']
    else:
        with pytest.raises(OSError):run_article(args,runtime=Writer())
    assert events==(['publish','cleanup'] if publish_ok else ['publish'])
